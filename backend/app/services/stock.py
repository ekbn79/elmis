"""Stock ledger operations: balances, signed transactions, FEFO allocation and consumption history."""
from collections import defaultdict
from datetime import date

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Product, StockLot, StockTransaction, TxnType
from . import ledger

# Signs enforced per transaction type (adjustment and physical_count may go either way)
INBOUND = {TxnType.receipt, TxnType.transfer_in, TxnType.return_in}
OUTBOUND = {TxnType.issue, TxnType.transfer_out, TxnType.dispense, TxnType.expiry_writeoff}
CONSUMPTION = {TxnType.dispense, TxnType.issue}


def lot_balance(db: Session, lot_id: int) -> int:
    return int(db.scalar(select(func.coalesce(func.sum(StockTransaction.quantity), 0))
                         .where(StockTransaction.lot_id == lot_id)))


def lot_balances(db: Session, facility_id: int, product_id: int | None = None) -> list[dict]:
    q = (select(StockLot, func.coalesce(func.sum(StockTransaction.quantity), 0).label("balance"))
         .outerjoin(StockTransaction, StockTransaction.lot_id == StockLot.id)
         .where(StockLot.facility_id == facility_id)
         .group_by(StockLot.id))
    if product_id:
        q = q.where(StockLot.product_id == product_id)
    rows = []
    for lot, bal in db.execute(q):
        rows.append({"lot_id": lot.id, "product_id": lot.product_id, "batch_number": lot.batch_number,
                     "expiry_date": lot.expiry_date, "balance": int(bal)})
    return rows


def stock_on_hand(db: Session, facility_id: int, product_id: int, usable_only: bool = True,
                  today: date | None = None) -> int:
    today = today or date.today()
    total = 0
    for row in lot_balances(db, facility_id, product_id):
        if usable_only and row["expiry_date"] < today:
            continue
        total += max(row["balance"], 0)
    return total


def get_or_create_lot(db: Session, facility_id: int, product_id: int, batch_number: str, expiry_date: date,
                      manufacturer: str | None = None) -> StockLot:
    lot = db.scalars(select(StockLot).where(StockLot.facility_id == facility_id,
                                            StockLot.product_id == product_id,
                                            StockLot.batch_number == batch_number)).first()
    if lot:
        if lot.expiry_date != expiry_date:
            raise HTTPException(409, f"Batch {batch_number} already recorded with expiry {lot.expiry_date}")
        return lot
    lot = StockLot(facility_id=facility_id, product_id=product_id, batch_number=batch_number,
                   expiry_date=expiry_date, manufacturer=manufacturer)
    db.add(lot)
    db.flush()
    return lot


def record(db: Session, lot: StockLot, txn_type: TxnType, quantity: int, occurred_on: date | None = None,
           user_id: int | None = None, reason: str | None = None, reference: str | None = None,
           counterpart_facility_id: int | None = None, client_uuid: str | None = None,
           write_chain: bool = True) -> StockTransaction:
    """Write one signed stock transaction and its health-chain block. Caller commits."""
    if client_uuid:
        existing = db.scalars(select(StockTransaction).where(StockTransaction.client_uuid == client_uuid)).first()
        if existing:
            return existing  # idempotent replay from an offline client
    if quantity == 0:
        raise HTTPException(422, "Quantity must not be zero")
    if txn_type in INBOUND and quantity < 0 or txn_type in OUTBOUND and quantity > 0:
        raise HTTPException(422, f"Wrong sign for {txn_type.value}: inbound is positive, outbound negative")
    if quantity < 0 and lot_balance(db, lot.id) + quantity < 0:
        raise HTTPException(409, f"Not enough stock in batch {lot.batch_number}")
    txn = StockTransaction(lot_id=lot.id, txn_type=txn_type, quantity=quantity,
                           occurred_on=occurred_on or date.today(), user_id=user_id, reason=reason,
                           reference=reference, counterpart_facility_id=counterpart_facility_id)
    if client_uuid:
        txn.client_uuid = client_uuid
    db.add(txn)
    db.flush()
    if write_chain:
        product = lot.product or db.get(Product, lot.product_id)
        ledger.append_block(db, f"stock.{txn_type.value}", f"TXN-{txn.id}", {
            "transaction_uuid": txn.client_uuid, "facility_id": lot.facility_id, "product_code": product.code,
            "gtin": product.gtin, "batch": lot.batch_number, "expiry": lot.expiry_date.isoformat(),
            "quantity": quantity, "occurred_on": txn.occurred_on.isoformat(),
            "counterpart_facility_id": counterpart_facility_id, "reference": reference,
        }, batch_number=lot.batch_number, gtin=product.gtin)
    return txn


def allocate_fefo(db: Session, facility_id: int, product_id: int, quantity: int,
                  today: date | None = None) -> list[tuple[StockLot, int]]:
    """Pick lots first-expiry-first-out, skipping expired lots. Raises if stock is short."""
    today = today or date.today()
    rows = sorted((r for r in lot_balances(db, facility_id, product_id)
                   if r["balance"] > 0 and r["expiry_date"] >= today), key=lambda r: r["expiry_date"])
    plan, remaining = [], quantity
    for r in rows:
        if remaining <= 0:
            break
        take = min(r["balance"], remaining)
        plan.append((db.get(StockLot, r["lot_id"]), take))
        remaining -= take
    if remaining > 0:
        raise HTTPException(409, f"Short by {remaining} units (usable stock {quantity - remaining})")
    return plan


def month_key(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def monthly_history(db: Session, facility_id: int, product_id: int) -> list[dict]:
    """Monthly consumption, receipts and closing balance, with stock-out days estimated per month.

    Stock-out days are counted as days in the month whose end-of-day balance was zero.
    """
    q = (select(StockTransaction).join(StockLot)
         .where(StockLot.facility_id == facility_id, StockLot.product_id == product_id)
         .order_by(StockTransaction.occurred_on, StockTransaction.id))
    txns = list(db.scalars(q))
    if not txns:
        return []
    daily_delta: dict[date, int] = defaultdict(int)
    consumption: dict[str, int] = defaultdict(int)
    receipts: dict[str, int] = defaultdict(int)
    for t in txns:
        daily_delta[t.occurred_on] += t.quantity
        if t.txn_type in CONSUMPTION:
            consumption[month_key(t.occurred_on)] += -t.quantity
        elif t.txn_type in INBOUND:
            receipts[month_key(t.occurred_on)] += t.quantity
    start = txns[0].occurred_on.replace(day=1)
    end = date.today()
    balance = 0
    stockout_days: dict[str, int] = defaultdict(int)
    days_in: dict[str, int] = defaultdict(int)
    closing: dict[str, int] = {}
    d = start
    from datetime import timedelta
    while d <= end:
        balance += daily_delta.get(d, 0)
        k = month_key(d)
        days_in[k] += 1
        if balance <= 0:
            stockout_days[k] += 1
        closing[k] = balance
        d += timedelta(days=1)
    out = []
    for k in sorted(days_in):
        out.append({"month": k, "consumption": consumption.get(k, 0), "receipts": receipts.get(k, 0),
                    "closing_balance": closing[k], "stockout_days": stockout_days.get(k, 0),
                    "days": days_in[k]})
    return out
