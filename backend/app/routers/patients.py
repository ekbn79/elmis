"""Patient health service unit: registry, appointments and queue, encounters, labs, referrals, patient history."""
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import (
    Appointment, AppointmentStatus, Diagnosis, Dispense, Encounter, Facility, LabOrder, Observation, Patient,
    Prescription, PrescriptionItem, Product, Referral, Role, User,
)
from ..security import audit, check_facility_access, get_current_user, require_roles

router = APIRouter(prefix="/api/v1", tags=["patient services"])

CLINICAL = (Role.clinician, Role.chw, Role.dispenser)

# LOINC codes for common vitals
VITALS = {
    "temperature": ("8310-5", "Body temperature", "Cel"),
    "weight": ("29463-7", "Body weight", "kg"),
    "height": ("8302-2", "Body height", "cm"),
    "systolic_bp": ("8480-6", "Systolic blood pressure", "mm[Hg]"),
    "diastolic_bp": ("8462-4", "Diastolic blood pressure", "mm[Hg]"),
    "pulse": ("8867-4", "Heart rate", "/min"),
    "respiratory_rate": ("9279-1", "Respiratory rate", "/min"),
    "spo2": ("59408-5", "Oxygen saturation", "%"),
    "muac": ("56072-2", "Mid-upper arm circumference", "cm"),
}


# ---------------------------------------------------------------- patients
class PatientIn(BaseModel):
    given_name: str
    family_name: str
    sex: str = Field(pattern="^(male|female|other|unknown)$")
    birth_date: date | None = None
    national_id: str | None = None
    phone: str | None = None
    address: str | None = None
    village: str | None = None
    district: str | None = None
    home_facility_id: int | None = None
    allergies: str | None = None
    consent_data_sharing: bool = True


class PatientOut(PatientIn):
    id: int
    uuid: str
    mrn: str
    model_config = {"from_attributes": True}


def assert_patient_access(user: User, patient_id: int) -> None:
    if user.role == Role.patient and user.patient_id != patient_id:
        raise HTTPException(403, "Patients may only see their own record")
    if user.role == Role.store_officer:
        raise HTTPException(403, "Store officers have no access to patient records")


def create_patient_record(db: Session, body: PatientIn) -> Patient:
    if body.national_id:
        existing = db.scalars(select(Patient).where(Patient.national_id == body.national_id)).first()
        if existing:
            raise HTTPException(409, f"Patient with this national ID exists (MRN {existing.mrn})")
    seq = (db.scalar(select(func.max(Patient.id))) or 0) + 1
    p = Patient(mrn=f"MRN{date.today():%y}{seq:06d}", **body.model_dump())
    db.add(p)
    db.flush()
    return p


@router.post("/patients", response_model=PatientOut, status_code=201)
def register(body: PatientIn, request: Request, db: Session = Depends(get_db),
             user: User = Depends(require_roles(*CLINICAL))):
    p = create_patient_record(db, body)
    audit(db, user, "create", "patient", p.id, None, request)
    db.commit()
    return p


@router.get("/patients", response_model=list[PatientOut])
def search(q: str = "", limit: int = 25, db: Session = Depends(get_db),
           user: User = Depends(require_roles(*CLINICAL))):
    stmt = select(Patient).order_by(Patient.family_name, Patient.given_name).limit(limit)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(Patient.given_name.ilike(like), Patient.family_name.ilike(like),
                              Patient.mrn == q, Patient.national_id == q, Patient.phone == q))
    return list(db.scalars(stmt))


@router.get("/patients/{patient_id}", response_model=PatientOut)
def get_patient(patient_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    assert_patient_access(user, patient_id)
    p = db.get(Patient, patient_id)
    if not p:
        raise HTTPException(404, "Patient not found")
    return p


@router.put("/patients/{patient_id}", response_model=PatientOut)
def update_patient(patient_id: int, body: PatientIn, request: Request, db: Session = Depends(get_db),
                   user: User = Depends(require_roles(*CLINICAL))):
    p = db.get(Patient, patient_id)
    if not p:
        raise HTTPException(404, "Patient not found")
    for k, v in body.model_dump().items():
        setattr(p, k, v)
    audit(db, user, "update", "patient", p.id, None, request)
    db.commit()
    return p


@router.get("/patients/{patient_id}/summary")
def patient_summary(patient_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Longitudinal record: visits with vitals and diagnoses, prescriptions, dispenses, labs, referrals, appointments."""
    assert_patient_access(user, patient_id)
    p = db.get(Patient, patient_id)
    if not p:
        raise HTTPException(404, "Patient not found")
    encounters = db.scalars(select(Encounter).where(Encounter.patient_id == p.id)
                            .order_by(Encounter.started_at.desc())).all()
    prescriptions = db.scalars(select(Prescription).where(Prescription.patient_id == p.id)
                               .order_by(Prescription.created_at.desc())).all()
    dispenses = db.scalars(select(Dispense).where(Dispense.patient_id == p.id)
                           .order_by(Dispense.dispensed_at.desc())).all()
    labs = db.scalars(select(LabOrder).where(LabOrder.patient_id == p.id).order_by(LabOrder.ordered_at.desc())).all()
    referrals = db.scalars(select(Referral).where(Referral.patient_id == p.id)).all()
    appts = db.scalars(select(Appointment).where(Appointment.patient_id == p.id)
                       .order_by(Appointment.scheduled_at.desc())).all()
    fac = lambda fid: (db.get(Facility, fid).name if fid else None)  # noqa: E731
    return {
        "patient": PatientOut.model_validate(p).model_dump(),
        "encounters": [{
            "id": e.id, "facility": fac(e.facility_id), "type": e.encounter_type, "started_at": e.started_at,
            "chief_complaint": e.chief_complaint,
            "vitals": [{"name": o.name, "value": o.value if o.value is not None else o.value_text, "unit": o.unit}
                       for o in e.observations],
            "diagnoses": [{"code": d.icd10_code, "description": d.description, "certainty": d.certainty}
                          for d in e.diagnoses]} for e in encounters],
        "prescriptions": [{
            "id": rx.id, "status": rx.status.value, "created_at": rx.created_at, "facility": fac(rx.facility_id),
            "items": [{"product": i.product.name, "dose": i.dose_instructions, "prescribed": i.quantity_prescribed,
                       "dispensed": i.quantity_dispensed} for i in rx.items]} for rx in prescriptions],
        "dispenses": [{"product": d.product.name, "quantity": d.quantity, "batch": d.lot.batch_number,
                       "dispensed_at": d.dispensed_at, "next_refill_date": d.next_refill_date} for d in dispenses],
        "lab_orders": [{"id": l.id, "test": l.test_name, "status": l.status, "result": l.result_value,
                        "unit": l.result_unit, "flag": l.result_flag} for l in labs],
        "referrals": [{"id": r.id, "to": fac(r.to_facility_id), "reason": r.reason, "urgency": r.urgency,
                       "status": r.status} for r in referrals],
        "appointments": [{"id": a.id, "facility": fac(a.facility_id), "service": a.service,
                          "scheduled_at": a.scheduled_at, "status": a.status.value} for a in appts],
    }


@router.get("/me/summary")
def my_record(db: Session = Depends(get_db), user: User = Depends(require_roles(Role.patient))):
    if not user.patient_id:
        raise HTTPException(404, "No patient record linked to this account")
    return patient_summary(user.patient_id, db, user)


# ---------------------------------------------------------------- appointments and queue
class AppointmentIn(BaseModel):
    patient_id: int
    facility_id: int
    service: str
    scheduled_at: datetime
    notes: str | None = None


class AppointmentStatusIn(BaseModel):
    status: AppointmentStatus


def _appt_out(a: Appointment) -> dict:
    return {"id": a.id, "patient_id": a.patient_id, "patient_name": f"{a.patient.given_name} {a.patient.family_name}",
            "facility_id": a.facility_id, "service": a.service, "scheduled_at": a.scheduled_at,
            "status": a.status.value, "queue_number": a.queue_number, "notes": a.notes}


@router.post("/appointments", status_code=201)
def book(body: AppointmentIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if user.role == Role.patient and user.patient_id != body.patient_id:
        raise HTTPException(403, "Patients may only book for themselves")
    if not db.get(Patient, body.patient_id) or not db.get(Facility, body.facility_id):
        raise HTTPException(404, "Patient or facility not found")
    a = Appointment(**body.model_dump())
    db.add(a)
    db.commit()
    return _appt_out(a)


@router.get("/appointments")
def list_appointments(facility_id: int | None = None, day: date | None = None, patient_id: int | None = None,
                      db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    q = select(Appointment).order_by(Appointment.scheduled_at)
    if user.role == Role.patient:
        q = q.where(Appointment.patient_id == user.patient_id)
    else:
        if facility_id:
            check_facility_access(user, facility_id)
            q = q.where(Appointment.facility_id == facility_id)
        if patient_id:
            q = q.where(Appointment.patient_id == patient_id)
    if day:
        start = datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc)
        q = q.where(Appointment.scheduled_at >= start, Appointment.scheduled_at < start + timedelta(days=1))
    return [_appt_out(a) for a in db.scalars(q)]


@router.patch("/appointments/{appt_id}")
def set_status(appt_id: int, body: AppointmentStatusIn, db: Session = Depends(get_db),
               user: User = Depends(get_current_user)):
    a = db.get(Appointment, appt_id)
    if not a:
        raise HTTPException(404, "Appointment not found")
    if user.role == Role.patient:
        if a.patient_id != user.patient_id or body.status != AppointmentStatus.cancelled:
            raise HTTPException(403, "Patients may only cancel their own appointments")
    else:
        check_facility_access(user, a.facility_id)
    if body.status == AppointmentStatus.arrived and a.queue_number is None:
        day_start = datetime.combine(date.today(), datetime.min.time(), tzinfo=timezone.utc)
        n = db.scalar(select(func.max(Appointment.queue_number)).where(
            Appointment.facility_id == a.facility_id, Appointment.scheduled_at >= day_start)) or 0
        a.queue_number = n + 1
    a.status = body.status
    db.commit()
    return _appt_out(a)


# ---------------------------------------------------------------- encounters
class DiagnosisIn(BaseModel):
    icd10_code: str
    description: str
    certainty: str = "confirmed"


class RxItemIn(BaseModel):
    product_id: int
    dose_instructions: str
    duration_days: int | None = None
    quantity_prescribed: int = Field(gt=0)
    refills_allowed: int = 0


class LabIn(BaseModel):
    loinc_code: str
    test_name: str


class EncounterIn(BaseModel):
    patient_id: int
    facility_id: int
    appointment_id: int | None = None
    encounter_type: str = "outpatient"
    chief_complaint: str | None = None
    clinical_notes: str | None = None
    vitals: dict[str, float] = Field(default_factory=dict, description=f"keys: {', '.join(VITALS)}")
    diagnoses: list[DiagnosisIn] = Field(default_factory=list)
    prescription: list[RxItemIn] = Field(default_factory=list)
    lab_orders: list[LabIn] = Field(default_factory=list)
    payment_status: str = "exempt"


@router.post("/encounters", status_code=201)
def record_encounter(body: EncounterIn, request: Request, db: Session = Depends(get_db),
                     user: User = Depends(require_roles(Role.clinician, Role.chw))):
    """One call records a visit: vitals, diagnoses, lab orders and a prescription that lands in the dispensing queue."""
    check_facility_access(user, body.facility_id)
    patient = db.get(Patient, body.patient_id)
    if not patient:
        raise HTTPException(404, "Patient not found")
    e = Encounter(patient_id=patient.id, facility_id=body.facility_id, clinician_id=user.id,
                  appointment_id=body.appointment_id, encounter_type=body.encounter_type,
                  chief_complaint=body.chief_complaint, clinical_notes=body.clinical_notes,
                  payment_status=body.payment_status, ended_at=datetime.now(timezone.utc))
    for key, value in body.vitals.items():
        if key not in VITALS:
            raise HTTPException(422, f"Unknown vital {key}")
        code, name, unit = VITALS[key]
        e.observations.append(Observation(loinc_code=code, name=name, value=value, unit=unit))
    for d in body.diagnoses:
        e.diagnoses.append(Diagnosis(**d.model_dump()))
    db.add(e)
    db.flush()
    for lab in body.lab_orders:
        db.add(LabOrder(encounter_id=e.id, patient_id=patient.id, **lab.model_dump()))
    rx_id = None
    if body.prescription:
        rx = Prescription(patient_id=patient.id, facility_id=body.facility_id, encounter_id=e.id,
                          prescriber_name=user.full_name)
        for item in body.prescription:
            if not db.get(Product, item.product_id):
                raise HTTPException(404, f"Product {item.product_id} not found")
            rx.items.append(PrescriptionItem(**item.model_dump()))
        db.add(rx)
        db.flush()
        rx_id = rx.id
    if body.appointment_id:
        a = db.get(Appointment, body.appointment_id)
        if a:
            a.status = AppointmentStatus.completed
    audit(db, user, "create", "encounter", e.id, None, request)
    db.commit()
    return {"encounter_id": e.id, "prescription_id": rx_id, "lab_orders": len(body.lab_orders)}


class LabResultIn(BaseModel):
    result_value: str
    result_unit: str | None = None
    result_flag: str | None = Field(None, pattern="^(normal|high|low|critical)$")


@router.get("/lab-orders")
def lab_worklist(facility_id: int, status: str = "ordered", db: Session = Depends(get_db),
                 user: User = Depends(require_roles(Role.clinician))):
    check_facility_access(user, facility_id)
    q = (select(LabOrder, Encounter).join(Encounter, LabOrder.encounter_id == Encounter.id)
         .where(Encounter.facility_id == facility_id, LabOrder.status == status))
    return [{"id": l.id, "patient_id": l.patient_id, "test": l.test_name, "loinc": l.loinc_code,
             "ordered_at": l.ordered_at, "status": l.status} for l, _ in db.execute(q)]


@router.patch("/lab-orders/{order_id}")
def record_result(order_id: int, body: LabResultIn, db: Session = Depends(get_db),
                  user: User = Depends(require_roles(Role.clinician))):
    lab = db.get(LabOrder, order_id)
    if not lab:
        raise HTTPException(404, "Lab order not found")
    lab.result_value, lab.result_unit, lab.result_flag = body.result_value, body.result_unit, body.result_flag
    lab.status, lab.resulted_at = "resulted", datetime.now(timezone.utc)
    audit(db, user, "result", "lab_order", lab.id)
    db.commit()
    return {"id": lab.id, "status": lab.status}


# ---------------------------------------------------------------- referrals
class ReferralIn(BaseModel):
    patient_id: int
    from_facility_id: int
    to_facility_id: int
    reason: str
    urgency: str = Field("routine", pattern="^(routine|urgent|emergency)$")
    encounter_id: int | None = None


@router.post("/referrals", status_code=201)
def refer(body: ReferralIn, db: Session = Depends(get_db), user: User = Depends(require_roles(Role.clinician, Role.chw))):
    check_facility_access(user, body.from_facility_id)
    r = Referral(**body.model_dump())
    db.add(r)
    audit(db, user, "create", "referral", None, {"to": body.to_facility_id})
    db.commit()
    return {"id": r.id, "status": r.status}


@router.get("/referrals")
def list_referrals(facility_id: int, direction: str = "incoming", db: Session = Depends(get_db),
                   user: User = Depends(require_roles(Role.clinician))):
    check_facility_access(user, facility_id)
    col = Referral.to_facility_id if direction == "incoming" else Referral.from_facility_id
    return [{"id": r.id, "patient_id": r.patient_id, "from_facility_id": r.from_facility_id,
             "to_facility_id": r.to_facility_id, "reason": r.reason, "urgency": r.urgency, "status": r.status,
             "created_at": r.created_at} for r in db.scalars(select(Referral).where(col == facility_id))]


@router.patch("/referrals/{ref_id}")
def update_referral(ref_id: int, status: str, db: Session = Depends(get_db),
                    user: User = Depends(require_roles(Role.clinician))):
    r = db.get(Referral, ref_id)
    if not r:
        raise HTTPException(404, "Referral not found")
    check_facility_access(user, r.to_facility_id)
    if status not in ("received", "completed"):
        raise HTTPException(422, "Status must be received or completed")
    r.status = status
    db.commit()
    return {"id": r.id, "status": r.status}
