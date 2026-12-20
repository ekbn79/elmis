"""Health chain endpoints: verify integrity, list blocks, trace a batch."""
from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import ChainBlock, Role, User
from ..security import get_current_user, require_roles
from ..services import ledger

router = APIRouter(prefix="/api/v1/chain", tags=["health chain"])


def _block(b: ChainBlock) -> dict:
    return {"index": b.index, "event_type": b.event_type, "reference": b.reference, "batch_number": b.batch_number,
            "gtin": b.gtin, "payload": b.payload, "payload_hash": b.payload_hash, "previous_hash": b.previous_hash,
            "hash": b.hash, "timestamp": b.timestamp}


@router.get("/verify")
def verify(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    return ledger.verify_chain(db)


@router.get("/head")
def head(db: Session = Depends(get_db)):
    """Public: the latest hash, to be anchored daily with an external party (regulator, timestamp service)."""
    b = db.scalars(select(ChainBlock).order_by(ChainBlock.index.desc()).limit(1)).first()
    return {"index": b.index, "hash": b.hash, "timestamp": b.timestamp} if b else {"index": None, "hash": ledger.GENESIS_HASH}


@router.get("/blocks")
def blocks(offset: int = 0, limit: int = 50, db: Session = Depends(get_db),
           _: User = Depends(require_roles(Role.auditor, Role.central_pharmacist, Role.district_pharmacist))):
    q = select(ChainBlock).order_by(ChainBlock.index.desc()).offset(offset).limit(min(limit, 500))
    return [_block(b) for b in db.scalars(q)]


@router.get("/trace/{batch_number}")
def trace(batch_number: str, gtin: str | None = None, db: Session = Depends(get_db),
          _: User = Depends(get_current_user)):
    """Every recorded event for a batch, oldest first: receipt, transfers, dispenses (patients pseudonymised)."""
    q = select(ChainBlock).where(ChainBlock.batch_number == batch_number).order_by(ChainBlock.index)
    if gtin:
        q = q.where(ChainBlock.gtin == gtin)
    events = [_block(b) for b in db.scalars(q)]
    dispensed = sum(e["payload"]["quantity"] for e in events if e["event_type"] == "dispense")
    return {"batch_number": batch_number, "events": events, "event_count": len(events),
            "units_dispensed_to_patients": dispensed,
            "facilities": sorted({e["payload"].get("facility_id") for e in events if e["payload"].get("facility_id")})}
