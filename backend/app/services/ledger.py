"""Health chain: an append-only, hash-linked ledger of stock and dispensing events.

Each block hashes (index, timestamp, event_type, reference, payload_hash, previous_hash).
Changing any past payload or block breaks verification from that block onward.
Patient identifiers are never stored; dispense events carry a salted hash instead.
The event schema matches the chaincode planned for Hyperledger Fabric (phase 2), so the
same events can be mirrored to Fabric peers without changing callers.
"""
import hashlib
import json
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import ChainBlock

GENESIS_HASH = "0" * 64


def _canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def patient_pseudonym(patient_uuid: str) -> str:
    return sha256(settings.chain_salt + ":" + patient_uuid)


def block_hash(index: int, timestamp: str, event_type: str, reference: str, payload_hash: str,
               previous_hash: str) -> str:
    return sha256(_canonical([index, timestamp, event_type, reference, payload_hash, previous_hash]))


def append_block(db: Session, event_type: str, reference: str, payload: dict,
                 batch_number: str | None = None, gtin: str | None = None) -> ChainBlock:
    """Append a block. Caller commits (so the block and the business write share one transaction)."""
    last = db.scalars(select(ChainBlock).order_by(ChainBlock.index.desc()).limit(1).with_for_update()).first()
    index = (last.index + 1) if last else 0
    previous = last.hash if last else GENESIS_HASH
    ts = datetime.now(timezone.utc).isoformat()
    p_hash = sha256(_canonical(payload))
    block = ChainBlock(
        index=index, event_type=event_type, reference=reference, batch_number=batch_number, gtin=gtin,
        payload=payload, payload_hash=p_hash, previous_hash=previous, timestamp=ts,
        hash=block_hash(index, ts, event_type, reference, p_hash, previous),
    )
    db.add(block)
    db.flush()
    return block


def verify_chain(db: Session) -> dict:
    previous = GENESIS_HASH
    count = 0
    for block in db.scalars(select(ChainBlock).order_by(ChainBlock.index)):
        expected_payload = sha256(_canonical(block.payload))
        if expected_payload != block.payload_hash:
            return {"valid": False, "blocks_checked": count, "broken_at": block.index,
                    "reason": "payload was changed after it was recorded"}
        if block.previous_hash != previous:
            return {"valid": False, "blocks_checked": count, "broken_at": block.index,
                    "reason": "link to previous block is broken"}
        expected = block_hash(block.index, block.timestamp, block.event_type, block.reference,
                              block.payload_hash, block.previous_hash)
        if expected != block.hash:
            return {"valid": False, "blocks_checked": count, "broken_at": block.index,
                    "reason": "block hash does not match its contents"}
        previous = block.hash
        count += 1
    return {"valid": True, "blocks_checked": count, "head_hash": previous}
