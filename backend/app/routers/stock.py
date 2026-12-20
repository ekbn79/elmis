"""Stock management: stock on hand, receipts, issues and transfers, adjustments, counts, alerts, offline sync."""
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Facility, Product, Role, StockLot, StockTransaction, TxnType, User
from ..security import audit, check_facility_access, get_current_user, require_roles
from ..services import gs1
from ..services import stock as svc

router = APIRouter(prefix="/api/v1/stock", tags=["stock"])

STOCK_ROLES = (Role.store_officer, Role.dispenser, Role.district_pharmacist, Role.central_pharmacist)


def average_monthly_consumption(db: Session, facility_id: int, product_id: int, months: int = 3) -> float:
    hist = svc.monthly_history(db, facility_id, product_id)
    this_month = svc.month_key(date.today())
    complete = [h for h in hist if h["month"] != this_month][-months:]
    if not complete:
        return 0.0
    from ..services.forecasting import adjust_for_stockouts
    adj = adjust_for_stockouts(complete)
    return sum(adj) / len(adj)


def stock_status(soh: int, amc: float, product: Product) -> tuple[str, float | None]:
    if soh <= 0:
        return "stocked_out", 0.0
    if amc <= 0:
        return "in_stock", None
    mos = soh / amc
    if mos < product.min_months:
        return "low", round(mos, 2)
    if mos > product.max_months:
        return "overstocked", round(mos, 2)
    return "in_stock", round(mos, 2)


@router.get("/{facility_id}")
def stock_on_hand(facility_id: int, product_id: int | None = None, db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)):
    check_facility_access(user, facility_id)
    today = date.today()
    lots = svc.lot_balances(db, facility_id, product_id)
    # every product ever held is listed, so stock-outs show up; only lots with a balance are shown
    by_product: dict[int, list[dict]] = {}
    for lot in lots:
        by_product.setdefault(lot["product_id"], [])
        if lot["balance"] != 0:
            by_product[lot["product_id"]].append(lot)
    out = []
    for pid, plots in by_product.items():
        product = db.get(Product, pid)
        usable = sum(l["balance"] for l in plots if l["expiry_date"] >= today)
        expired = sum(l["balance"] for l in plots if l["expiry_date"] < today)
        amc = average_monthly_consumption(db, facility_id, pid)
        status, mos = stock_status(usable, amc, product)
        out.append({
            "product_id": pid, "product_code": product.code, "product_name": product.name,
            "unit": product.dispensing_unit, "stock_on_hand": usable, "expired_quantity": expired,
            "amc": round(amc, 1), "months_of_stock": mos, "status": status,
            "lots": sorted(({**l, "expiry_date": l["expiry_date"].isoformat(),
                             "expired": l["expiry_date"] < today} for l in plots),
                           key=lambda x: x["expiry_date"]),
        })
    return sorted(out, key=lambda r: r["product_name"])


class ReceiptIn(BaseModel):
    facility_id: int
    product_id: int | None = None
    gs1_code: str | None = Field(None, description="Scanned GS1 string; fills product, batch and expiry")
    batch_number: str | None = None
    expiry_date: date | None = None
    quantity: int = Field(gt=0)
    supplier_facility_id: int | None = None
    reference: str | None = None
    occurred_on: date | None = None
    client_uuid: str | None = None


@router.post("/receipts", status_code=201)
def receive(body: ReceiptIn, request: Request, db: Session = Depends(get_db),
            user: User = Depends(require_roles(*STOCK_ROLES))):
    check_facility_access(user, body.facility_id)
    product_id, batch, expiry = body.product_id, body.batch_number, body.expiry_date
    if body.gs1_code:
        parsed = gs1.parse(body.gs1_code)
        if "gtin" in parsed:
            p = db.scalars(select(Product).where(Product.gtin == parsed["gtin"])).first()
            if not p:
                raise HTTPException(404, f"No product with GTIN {parsed['gtin']}")
            product_id = p.id
        batch = parsed.get("batch_number", batch)
        expiry = parsed.get("expiry_date", expiry)
    if not (product_id and batch and expiry):
        raise HTTPException(422, "product, batch_number and expiry_date are required (or a GS1 code)")
    if expiry < (body.occurred_on or date.today()):
        raise HTTPException(422, "Cannot receive stock that has already expired")
    lot = svc.get_or_create_lot(db, body.facility_id, product_id, batch, expiry)
    txn = svc.record(db, lot, TxnType.receipt, body.quantity, body.occurred_on, user.id, "receipt",
                     body.reference, body.supplier_facility_id, body.client_uuid)
    audit(db, user, "receipt", "stock_transaction", txn.id, {"qty": body.quantity}, request)
    db.commit()
    return {"transaction_id": txn.id, "lot_id": lot.id, "batch_number": batch, "expiry_date": expiry,
            "balance": svc.stock_on_hand(db, body.facility_id, product_id)}


class IssueIn(BaseModel):
    from_facility_id: int
    to_facility_id: int
    product_id: int
    quantity: int = Field(gt=0)
    reference: str | None = None
    occurred_on: date | None = None


@router.post("/issues", status_code=201)
def issue(body: IssueIn, request: Request, db: Session = Depends(get_db),
          user: User = Depends(require_roles(*STOCK_ROLES))):
    """Issue / transfer to another facility. Lots are picked FEFO and recreated at the destination."""
    check_facility_access(user, body.from_facility_id)
    if not db.get(Facility, body.to_facility_id):
        raise HTTPException(404, "Destination facility not found")
    plan = svc.allocate_fefo(db, body.from_facility_id, body.product_id, body.quantity)
    moved = []
    for lot, qty in plan:
        svc.record(db, lot, TxnType.transfer_out, -qty, body.occurred_on, user.id, "issue", body.reference,
                   body.to_facility_id)
        dest = svc.get_or_create_lot(db, body.to_facility_id, lot.product_id, lot.batch_number, lot.expiry_date)
        svc.record(db, dest, TxnType.transfer_in, qty, body.occurred_on, user.id, "issue", body.reference,
                   body.from_facility_id)
        moved.append({"batch_number": lot.batch_number, "expiry_date": lot.expiry_date, "quantity": qty})
    audit(db, user, "issue", "product", body.product_id, {"qty": body.quantity, "to": body.to_facility_id}, request)
    db.commit()
    return {"moved": moved}


class AdjustmentIn(BaseModel):
    lot_id: int
    quantity: int = Field(description="Signed: positive adds stock, negative removes it")
    reason: str = Field(min_length=3, description="Damaged, expired, theft, found, correction ...")
    occurred_on: date | None = None
    client_uuid: str | None = None


@router.post("/adjustments", status_code=201)
def adjust(body: AdjustmentIn, request: Request, db: Session = Depends(get_db),
           user: User = Depends(require_roles(*STOCK_ROLES))):
    lot = db.get(StockLot, body.lot_id)
    if not lot:
        raise HTTPException(404, "Lot not found")
    check_facility_access(user, lot.facility_id)
    txn_type = TxnType.expiry_writeoff if "expir" in body.reason.lower() and body.quantity < 0 else TxnType.adjustment
    txn = svc.record(db, lot, txn_type, body.quantity, body.occurred_on, user.id, body.reason,
                     client_uuid=body.client_uuid)
    audit(db, user, "adjustment", "stock_transaction", txn.id, {"qty": body.quantity, "reason": body.reason}, request)
    db.commit()
    return {"transaction_id": txn.id, "lot_balance": svc.lot_balance(db, lot.id)}


class CountLine(BaseModel):
    lot_id: int
    counted_quantity: int = Field(ge=0)


class CountIn(BaseModel):
    facility_id: int
    lines: list[CountLine]
    occurred_on: date | None = None


@router.post("/counts", status_code=201)
def physical_count(body: CountIn, request: Request, db: Session = Depends(get_db),
                   user: User = Depends(require_roles(*STOCK_ROLES))):
    """Record a physical count; differences post as physical_count transactions."""
    check_facility_access(user, body.facility_id)
    results = []
    for line in body.lines:
        lot = db.get(StockLot, line.lot_id)
        if not lot or lot.facility_id != body.facility_id:
            raise HTTPException(404, f"Lot {line.lot_id} not at this facility")
        diff = line.counted_quantity - svc.lot_balance(db, lot.id)
        if diff != 0:
            svc.record(db, lot, TxnType.physical_count, diff, body.occurred_on, user.id, "physical count")
        results.append({"lot_id": lot.id, "batch_number": lot.batch_number, "difference": diff})
    audit(db, user, "count", "facility", body.facility_id, {"lines": len(body.lines)}, request)
    db.commit()
    return {"lines": results}


@router.get("/{facility_id}/transactions")
def transactions(facility_id: int, product_id: int | None = None, limit: int = 100,
                 db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Stock card: transactions with running balance per product."""
    check_facility_access(user, facility_id)
    q = (select(StockTransaction, StockLot).join(StockLot)
         .where(StockLot.facility_id == facility_id).order_by(StockTransaction.occurred_on, StockTransaction.id))
    if product_id:
        q = q.where(StockLot.product_id == product_id)
    running: dict[int, int] = {}
    rows = []
    for t, lot in db.execute(q):
        running[lot.product_id] = running.get(lot.product_id, 0) + t.quantity
        rows.append({"id": t.id, "date": t.occurred_on, "type": t.txn_type.value, "product_id": lot.product_id,
                     "batch_number": lot.batch_number, "quantity": t.quantity, "balance": running[lot.product_id],
                     "reference": t.reference, "reason": t.reason})
    return rows[-limit:][::-1]


@router.get("/{facility_id}/alerts")
def alerts(facility_id: int, expiry_days: int = 90, db: Session = Depends(get_db),
           user: User = Depends(get_current_user)):
    check_facility_access(user, facility_id)
    today = date.today()
    soon = today + timedelta(days=expiry_days)
    out = []
    for row in stock_on_hand(facility_id, None, db, user):
        if row["status"] in ("stocked_out", "low"):
            out.append({"type": row["status"], "severity": "high" if row["status"] == "stocked_out" else "medium",
                        "product_id": row["product_id"], "product_name": row["product_name"],
                        "message": f"{row['product_name']}: {row['stock_on_hand']} {row['unit']} "
                                   f"({row['months_of_stock']} months of stock)"})
        for lot in row["lots"]:
            exp = date.fromisoformat(lot["expiry_date"])
            if lot["balance"] > 0 and exp < today:
                out.append({"type": "expired", "severity": "high", "product_id": row["product_id"],
                            "product_name": row["product_name"], "lot_id": lot["lot_id"],
                            "message": f"Batch {lot['batch_number']} expired on {exp}: {lot['balance']} to write off"})
            elif lot["balance"] > 0 and exp <= soon:
                out.append({"type": "expiring", "severity": "medium", "product_id": row["product_id"],
                            "product_name": row["product_name"], "lot_id": lot["lot_id"],
                            "message": f"Batch {lot['batch_number']} expires {exp}: {lot['balance']} left"})
    return out


class SyncItem(BaseModel):
    client_uuid: str
    kind: str = Field(description="receipt or adjustment")
    payload: dict


@router.post("/sync")
def offline_sync(items: list[SyncItem], request: Request, db: Session = Depends(get_db),
                 user: User = Depends(require_roles(*STOCK_ROLES))):
    """Replay a queue of offline transactions. Each item is idempotent by client_uuid."""
    results = []
    for item in items:
        try:
            if item.kind == "receipt":
                r = receive(ReceiptIn(**item.payload, client_uuid=item.client_uuid), request, db, user)
            elif item.kind == "adjustment":
                r = adjust(AdjustmentIn(**item.payload, client_uuid=item.client_uuid), request, db, user)
            else:
                raise HTTPException(422, f"Unknown kind {item.kind}")
            results.append({"client_uuid": item.client_uuid, "ok": True, "result": r})
        except HTTPException as e:
            db.rollback()
            results.append({"client_uuid": item.client_uuid, "ok": False, "error": e.detail})
    return results
