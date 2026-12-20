"""Dispensing module: prescription queue, FEFO dispensing, returns, daily register, EMR push-back."""
import logging
from datetime import date, datetime, timedelta, timezone

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import SessionLocal, get_db
from ..models import (
    Dispense, Patient, Prescription, PrescriptionItem, PrescriptionStatus, Role, StockLot, TxnType, User,
)
from ..security import audit, check_facility_access, get_current_user, require_roles
from ..services import fhir, ledger
from ..services import stock as svc
from .patients import RxItemIn

router = APIRouter(prefix="/api/v1", tags=["dispensing"])
log = logging.getLogger("openhealth.dispensing")


class PrescriptionIn(BaseModel):
    patient_id: int
    facility_id: int
    prescriber_name: str | None = None
    items: list[RxItemIn]


def _rx_out(db: Session, rx: Prescription) -> dict:
    p = rx.patient
    return {
        "id": rx.id, "uuid": rx.uuid, "source": rx.source, "external_id": rx.external_id, "status": rx.status.value,
        "created_at": rx.created_at, "prescriber_name": rx.prescriber_name,
        "patient": {"id": p.id, "mrn": p.mrn, "name": f"{p.given_name} {p.family_name}", "sex": p.sex,
                    "birth_date": p.birth_date, "allergies": p.allergies},
        "items": [{
            "id": i.id, "product_id": i.product_id, "product_name": i.product.name, "unit": i.product.dispensing_unit,
            "dose_instructions": i.dose_instructions, "duration_days": i.duration_days,
            "quantity_prescribed": i.quantity_prescribed, "quantity_dispensed": i.quantity_dispensed,
            "quantity_remaining": i.quantity_prescribed - i.quantity_dispensed,
            "stock_available": svc.stock_on_hand(db, rx.facility_id, i.product_id),
        } for i in rx.items],
    }


@router.post("/prescriptions", status_code=201)
def create_prescription(body: PrescriptionIn, db: Session = Depends(get_db),
                        user: User = Depends(require_roles(Role.clinician))):
    check_facility_access(user, body.facility_id)
    if not db.get(Patient, body.patient_id):
        raise HTTPException(404, "Patient not found")
    rx = Prescription(patient_id=body.patient_id, facility_id=body.facility_id,
                      prescriber_name=body.prescriber_name or user.full_name)
    rx.items = [PrescriptionItem(**i.model_dump()) for i in body.items]
    db.add(rx)
    db.commit()
    return _rx_out(db, rx)


@router.get("/dispensing/queue")
def queue(facility_id: int, db: Session = Depends(get_db),
          user: User = Depends(require_roles(Role.dispenser, Role.clinician))):
    check_facility_access(user, facility_id)
    q = (select(Prescription).where(Prescription.facility_id == facility_id,
                                    Prescription.status.in_([PrescriptionStatus.pending,
                                                             PrescriptionStatus.partially_dispensed]))
         .order_by(Prescription.created_at))
    return [_rx_out(db, rx) for rx in db.scalars(q)]


@router.get("/prescriptions/{rx_id}")
def get_prescription(rx_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rx = db.get(Prescription, rx_id)
    if not rx:
        raise HTTPException(404, "Prescription not found")
    if user.role == Role.patient and user.patient_id != rx.patient_id:
        raise HTTPException(403, "Not your prescription")
    return _rx_out(db, rx)


class DispenseIn(BaseModel):
    prescription_item_id: int
    quantity: int = Field(gt=0)
    lot_id: int | None = Field(None, description="Leave empty to pick batches first-expiry-first-out")
    counselling_notes: str | None = None
    client_uuid: str | None = None


def _push_to_emr(dispense_ids: list[int]) -> None:
    """Best-effort push of MedicationDispense resources to the EMR or OpenHIM channel."""
    if not settings.emr_subscriber_url:
        return
    db = SessionLocal()
    try:
        resources = [fhir.medication_dispense(db.get(Dispense, i), db) for i in dispense_ids]
        payload = fhir.bundle(resources, "transaction")
        for e in payload["entry"]:
            e["request"] = {"method": "PUT", "url": e["fullUrl"]}
        httpx.post(settings.emr_subscriber_url, json=payload, timeout=10,
                   headers={"Content-Type": "application/fhir+json"})
    except Exception as exc:  # the dispense is already saved; a failed push is retried by the sync job
        log.warning("EMR push failed: %s", exc)
    finally:
        db.close()


@router.post("/dispensing/dispense", status_code=201)
def dispense(body: DispenseIn, request: Request, background: BackgroundTasks, db: Session = Depends(get_db),
             user: User = Depends(require_roles(Role.dispenser))):
    item = db.get(PrescriptionItem, body.prescription_item_id)
    if not item:
        raise HTTPException(404, "Prescription item not found")
    rx = item.prescription
    check_facility_access(user, rx.facility_id)
    if rx.status in (PrescriptionStatus.dispensed, PrescriptionStatus.cancelled):
        raise HTTPException(409, f"Prescription is {rx.status.value}")
    remaining = item.quantity_prescribed - item.quantity_dispensed
    if body.quantity > remaining:
        raise HTTPException(409, f"Only {remaining} left to dispense on this item")
    if body.client_uuid and db.scalars(select(Dispense).where(Dispense.uuid == body.client_uuid)).first():
        return {"duplicate": True}

    if body.lot_id:
        lot = db.get(StockLot, body.lot_id)
        if not lot or lot.facility_id != rx.facility_id or lot.product_id != item.product_id:
            raise HTTPException(422, "Lot does not match this facility and product")
        if lot.expiry_date < date.today():
            raise HTTPException(409, f"Batch {lot.batch_number} has expired and must not be dispensed")
        plan = [(lot, body.quantity)]
    else:
        plan = svc.allocate_fefo(db, rx.facility_id, item.product_id, body.quantity)

    patient = db.get(Patient, rx.patient_id)
    next_refill = None
    if item.duration_days and item.refills_allowed:
        days = round(item.duration_days * (item.quantity_dispensed + body.quantity) / item.quantity_prescribed)
        next_refill = date.today() + timedelta(days=max(days - 2, 1))
    created = []
    for i, (lot, qty) in enumerate(plan):
        d = Dispense(prescription_item_id=item.id, patient_id=patient.id, facility_id=rx.facility_id,
                     product_id=item.product_id, lot_id=lot.id, quantity=qty,
                     counselling_notes=body.counselling_notes, dispenser_id=user.id, next_refill_date=next_refill)
        if body.client_uuid and i == 0:
            d.uuid = body.client_uuid
        db.add(d)
        db.flush()
        svc.record(db, lot, TxnType.dispense, -qty, None, user.id, "dispense", f"DSP-{d.id}", write_chain=False)
        ledger.append_block(db, "dispense", f"DSP-{d.id}", {
            "dispense_uuid": d.uuid, "facility_id": rx.facility_id, "product_code": item.product.code,
            "gtin": item.product.gtin, "batch": lot.batch_number, "expiry": lot.expiry_date.isoformat(),
            "quantity": qty, "patient_ref": ledger.patient_pseudonym(patient.uuid),
            "prescription_uuid": rx.uuid, "at": datetime.now(timezone.utc).isoformat(),
        }, batch_number=lot.batch_number, gtin=item.product.gtin)
        created.append(d)

    item.quantity_dispensed += body.quantity
    rx.status = (PrescriptionStatus.dispensed if all(i.quantity_dispensed >= i.quantity_prescribed for i in rx.items)
                 else PrescriptionStatus.partially_dispensed)
    audit(db, user, "dispense", "prescription_item", item.id, {"qty": body.quantity}, request)
    db.commit()
    background.add_task(_push_to_emr, [d.id for d in created])
    return {
        "prescription_status": rx.status.value,
        "dispenses": [{"id": d.id, "uuid": d.uuid, "batch_number": d.lot.batch_number,
                       "expiry_date": d.lot.expiry_date, "quantity": d.quantity} for d in created],
        "next_refill_date": next_refill,
        "fhir": [fhir.medication_dispense(d, db) for d in created],
    }


class ReturnIn(BaseModel):
    dispense_id: int
    quantity: int = Field(gt=0)
    reason: str


@router.post("/dispensing/returns", status_code=201)
def patient_return(body: ReturnIn, db: Session = Depends(get_db), user: User = Depends(require_roles(Role.dispenser))):
    """Patient brings medicine back unused and intact: stock goes back into the same batch."""
    d = db.get(Dispense, body.dispense_id)
    if not d:
        raise HTTPException(404, "Dispense not found")
    check_facility_access(user, d.facility_id)
    if body.quantity > d.quantity:
        raise HTTPException(422, "Cannot return more than was dispensed")
    svc.record(db, d.lot, TxnType.return_in, body.quantity, None, user.id, body.reason, f"DSP-{d.id}")
    audit(db, user, "return", "dispense", d.id, {"qty": body.quantity})
    db.commit()
    return {"lot_balance": svc.lot_balance(db, d.lot_id)}


@router.get("/dispensing/register")
def register(facility_id: int, day: date | None = None, db: Session = Depends(get_db),
             user: User = Depends(require_roles(Role.dispenser, Role.district_pharmacist, Role.auditor))):
    """Daily dispensing register."""
    check_facility_access(user, facility_id)
    day = day or date.today()
    start = datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc)
    q = (select(Dispense).where(Dispense.facility_id == facility_id, Dispense.dispensed_at >= start,
                                Dispense.dispensed_at < start + timedelta(days=1)).order_by(Dispense.dispensed_at))
    rows = []
    for d in db.scalars(q):
        p = db.get(Patient, d.patient_id) if d.patient_id else None
        rows.append({"time": d.dispensed_at, "patient_mrn": p.mrn if p else None,
                     "patient_name": f"{p.given_name} {p.family_name}" if p else None,
                     "product": d.product.name, "batch": d.lot.batch_number, "quantity": d.quantity})
    return {"facility_id": facility_id, "day": day, "count": len(rows),
            "total_units": sum(r["quantity"] for r in rows), "rows": rows}
