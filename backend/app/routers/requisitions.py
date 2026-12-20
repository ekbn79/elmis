"""Requisitions (report and request) with AI-suggested quantities and an approval workflow."""
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Facility, Product, Requisition, RequisitionLine, RequisitionStatus, Role, TxnType, User
from ..security import audit, check_facility_access, get_current_user, require_roles
from ..services import stock as svc
from .ai import compute_forecast

router = APIRouter(prefix="/api/v1/requisitions", tags=["requisitions"])


class GenerateIn(BaseModel):
    facility_id: int
    period_start: date
    period_end: date
    emergency: bool = False
    product_ids: list[int] | None = None


class LineUpdate(BaseModel):
    line_id: int
    requested_quantity: int = Field(ge=0)
    explanation: str | None = None


class ApproveLine(BaseModel):
    line_id: int
    approved_quantity: int = Field(ge=0)


def _out(r: Requisition) -> dict:
    return {
        "id": r.id, "number": r.number, "facility_id": r.facility_id, "supplying_facility_id": r.supplying_facility_id,
        "period_start": r.period_start, "period_end": r.period_end, "status": r.status.value, "emergency": r.emergency,
        "lines": [{
            "id": l.id, "product_id": l.product_id, "product_name": l.product.name,
            "opening_balance": l.opening_balance, "received": l.received, "consumed": l.consumed,
            "losses_adjustments": l.losses_adjustments, "closing_balance": l.closing_balance,
            "stockout_days": l.stockout_days, "ai_forecast": l.ai_forecast, "calculated_order": l.calculated_order,
            "requested_quantity": l.requested_quantity, "approved_quantity": l.approved_quantity,
            "explanation": l.explanation} for l in r.lines],
    }


@router.post("/generate", status_code=201)
def generate(body: GenerateIn, request: Request, db: Session = Depends(get_db),
             user: User = Depends(require_roles(Role.store_officer, Role.dispenser, Role.district_pharmacist))):
    """Build a requisition from the stock ledger for the period, pre-filling quantities from the AI forecast."""
    check_facility_access(user, body.facility_id)
    facility = db.get(Facility, body.facility_id)
    if not facility:
        raise HTTPException(404, "Facility not found")
    count = len(db.scalars(select(Requisition.id)).all()) + 1
    req = Requisition(number=f"RQ-{facility.code}-{date.today():%Y%m}-{count:04d}", facility_id=facility.id,
                      supplying_facility_id=facility.parent_id, period_start=body.period_start,
                      period_end=body.period_end, emergency=body.emergency, created_by=user.id)
    db.add(req)
    pids = body.product_ids or sorted({l["product_id"] for l in svc.lot_balances(db, facility.id)})
    for pid in pids:
        if not db.get(Product, pid):
            raise HTTPException(404, f"Product {pid} not found")
        txns = [t for t in _period_txns(db, facility.id, pid, body.period_start, body.period_end)]
        before = _balance_before(db, facility.id, pid, body.period_start)
        received = sum(t.quantity for t in txns if t.txn_type in svc.INBOUND)
        consumed = -sum(t.quantity for t in txns if t.txn_type in svc.CONSUMPTION)
        losses = sum(t.quantity for t in txns if t.txn_type in
                     (TxnType.adjustment, TxnType.physical_count, TxnType.expiry_writeoff, TxnType.transfer_out))
        closing = before + received - consumed + losses
        hist = [h for h in svc.monthly_history(db, facility.id, pid)
                if body.period_start.strftime("%Y-%m") <= h["month"] <= body.period_end.strftime("%Y-%m")]
        f = compute_forecast(db, facility.id, pid, 3, save=False)
        req.lines.append(RequisitionLine(
            product_id=pid, opening_balance=before, received=received, consumed=consumed,
            losses_adjustments=losses, closing_balance=closing,
            stockout_days=sum(h["stockout_days"] for h in hist),
            ai_forecast=f["forecast"][0] if f["forecast"] else None,
            calculated_order=f["recommended_order"], requested_quantity=f["recommended_order"],
            explanation=f["explanation"][:300]))
    db.flush()
    audit(db, user, "generate", "requisition", req.id, None, request)
    db.commit()
    db.refresh(req)
    return _out(req)


def _period_txns(db, facility_id, product_id, start, end):
    from ..models import StockLot, StockTransaction
    q = (select(StockTransaction).join(StockLot)
         .where(StockLot.facility_id == facility_id, StockLot.product_id == product_id,
                StockTransaction.occurred_on >= start, StockTransaction.occurred_on <= end))
    return db.scalars(q)


def _balance_before(db, facility_id, product_id, start) -> int:
    from sqlalchemy import func
    from ..models import StockLot, StockTransaction
    q = (select(func.coalesce(func.sum(StockTransaction.quantity), 0)).join(StockLot)
         .where(StockLot.facility_id == facility_id, StockLot.product_id == product_id,
                StockTransaction.occurred_on < start))
    return int(db.scalar(q))


@router.get("")
def list_requisitions(facility_id: int | None = None, status: RequisitionStatus | None = None,
                      db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    q = select(Requisition).order_by(Requisition.id.desc())
    if facility_id:
        check_facility_access(user, facility_id)
        q = q.where(Requisition.facility_id == facility_id)
    elif user.role not in (Role.district_pharmacist, Role.central_pharmacist, Role.admin, Role.auditor):
        q = q.where(Requisition.facility_id == user.facility_id)
    if status:
        q = q.where(Requisition.status == status)
    return [_out(r) for r in db.scalars(q)]


@router.get("/{req_id}")
def get_requisition(req_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    r = db.get(Requisition, req_id)
    if not r:
        raise HTTPException(404, "Requisition not found")
    check_facility_access(user, r.facility_id)
    return _out(r)


@router.put("/{req_id}/lines")
def update_lines(req_id: int, lines: list[LineUpdate], db: Session = Depends(get_db),
                 user: User = Depends(require_roles(Role.store_officer, Role.dispenser, Role.district_pharmacist))):
    r = _editable(db, req_id, user, {RequisitionStatus.draft})
    by_id = {l.id: l for l in r.lines}
    for u in lines:
        line = by_id.get(u.line_id)
        if not line:
            raise HTTPException(404, f"Line {u.line_id} not in requisition")
        if u.requested_quantity != line.calculated_order and not (u.explanation or line.explanation):
            raise HTTPException(422, "Explain why the requested quantity differs from the calculated order")
        line.requested_quantity = u.requested_quantity
        if u.explanation:
            line.explanation = u.explanation
    db.commit()
    return _out(r)


def _editable(db, req_id, user, allowed):
    r = db.get(Requisition, req_id)
    if not r:
        raise HTTPException(404, "Requisition not found")
    if r.status not in allowed:
        raise HTTPException(409, f"Requisition is {r.status.value}")
    return r


@router.post("/{req_id}/submit")
def submit(req_id: int, request: Request, db: Session = Depends(get_db),
           user: User = Depends(require_roles(Role.store_officer, Role.dispenser, Role.district_pharmacist))):
    r = _editable(db, req_id, user, {RequisitionStatus.draft})
    check_facility_access(user, r.facility_id)
    r.status = RequisitionStatus.submitted
    audit(db, user, "submit", "requisition", r.id, None, request)
    db.commit()
    return _out(r)


@router.post("/{req_id}/approve")
def approve(req_id: int, request: Request, lines: list[ApproveLine] | None = None,
            db: Session = Depends(get_db),
            user: User = Depends(require_roles(Role.district_pharmacist, Role.central_pharmacist))):
    r = _editable(db, req_id, user, {RequisitionStatus.submitted})
    overrides = {a.line_id: a.approved_quantity for a in (lines or [])}
    for l in r.lines:
        l.approved_quantity = overrides.get(l.id, l.requested_quantity)
    r.status = RequisitionStatus.approved
    r.approved_by = user.id
    audit(db, user, "approve", "requisition", r.id, None, request)
    db.commit()
    return _out(r)


@router.post("/{req_id}/reject")
def reject(req_id: int, db: Session = Depends(get_db),
           user: User = Depends(require_roles(Role.district_pharmacist, Role.central_pharmacist))):
    r = _editable(db, req_id, user, {RequisitionStatus.submitted})
    r.status = RequisitionStatus.draft  # back to the facility for correction
    audit(db, user, "reject", "requisition", r.id)
    db.commit()
    return _out(r)


@router.post("/{req_id}/issue")
def issue_requisition(req_id: int, request: Request, db: Session = Depends(get_db),
                      user: User = Depends(require_roles(Role.store_officer, Role.district_pharmacist,
                                                         Role.central_pharmacist))):
    """Supplying store issues the approved quantities (FEFO). Short lines issue what is available."""
    r = _editable(db, req_id, user, {RequisitionStatus.approved})
    if not r.supplying_facility_id:
        raise HTTPException(409, "Requisition has no supplying facility")
    check_facility_access(user, r.supplying_facility_id)
    issued = []
    for l in r.lines:
        qty = l.approved_quantity or 0
        available = svc.stock_on_hand(db, r.supplying_facility_id, l.product_id)
        qty = min(qty, available)
        if qty <= 0:
            continue
        for lot, take in svc.allocate_fefo(db, r.supplying_facility_id, l.product_id, qty):
            svc.record(db, lot, TxnType.issue, -take, None, user.id, "requisition issue", r.number, r.facility_id)
            issued.append({"product_id": l.product_id, "batch_number": lot.batch_number,
                           "expiry_date": lot.expiry_date.isoformat(), "quantity": take})
    r.status = RequisitionStatus.issued
    audit(db, user, "issue", "requisition", r.id, {"lines": len(issued)}, request)
    db.commit()
    return {**_out(r), "issued": issued}


@router.post("/{req_id}/receive")
def receive_requisition(req_id: int, request: Request, db: Session = Depends(get_db),
                        user: User = Depends(require_roles(Role.store_officer, Role.dispenser))):
    """Receiving facility confirms the shipment: the issued batches are received into its stock."""
    from ..models import StockLot, StockTransaction
    r = _editable(db, req_id, user, {RequisitionStatus.issued})
    check_facility_access(user, r.facility_id)
    q = (select(StockTransaction, StockLot).join(StockLot)
         .where(StockTransaction.reference == r.number, StockTransaction.txn_type == TxnType.issue))
    received = []
    for t, lot in db.execute(q):
        dest = svc.get_or_create_lot(db, r.facility_id, lot.product_id, lot.batch_number, lot.expiry_date)
        svc.record(db, dest, TxnType.receipt, -t.quantity, None, user.id, "requisition receipt", r.number,
                   r.supplying_facility_id)
        received.append({"product_id": lot.product_id, "batch_number": lot.batch_number, "quantity": -t.quantity})
    r.status = RequisitionStatus.received
    audit(db, user, "receive", "requisition", r.id, None, request)
    db.commit()
    return {**_out(r), "received": received}
