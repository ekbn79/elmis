"""HL7 FHIR R4 facade. Register /fhir as an OpenHIM channel so EMRs and the shared health record use it.

EMR integration:
  POST /fhir/MedicationRequest  - one prescription line from an EMR, lands in the dispensing queue
  POST /fhir                    - transaction Bundle with Patient + MedicationRequest entries
  GET  /fhir/MedicationDispense - what was handed over (also pushed to EMR_SUBSCRIBER_URL)
"""
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import (
    Appointment, Dispense, Encounter, Facility, Patient, Prescription, PrescriptionItem, PrescriptionStatus, Product,
    Requisition, Role, User,
)
from ..security import audit, get_current_user
from ..services import fhir
from ..services import stock as svc

router = APIRouter(prefix="/fhir", tags=["fhir r4"])
FHIR_JSON = "application/fhir+json"


def ok(resource: dict, status: int = 200) -> JSONResponse:
    return JSONResponse(resource, status_code=status, media_type=FHIR_JSON)


def fail(message: str, status: int = 400) -> JSONResponse:
    return JSONResponse(fhir.operation_outcome(message), status_code=status, media_type=FHIR_JSON)


def integration_user(user: User = Depends(get_current_user)) -> User:
    if user.role in (Role.patient, Role.store_officer):
        raise HTTPException(403, "This account cannot use the FHIR API")
    return user


@router.get("/metadata")
def capability_statement():
    types = ["Patient", "Location", "Medication", "MedicationRequest", "MedicationDispense", "Appointment",
             "Encounter", "InventoryReport", "SupplyRequest"]
    return ok({
        "resourceType": "CapabilityStatement", "status": "active", "date": date.today().isoformat(),
        "kind": "instance", "fhirVersion": "4.0.1", "format": ["json"],
        "software": {"name": settings.app_name, "version": settings.version},
        "rest": [{"mode": "server", "security": {"description": "OAuth2 bearer token (Keycloak) or OpenHIM client"},
                  "interaction": [{"code": "transaction"}],
                  "resource": [{"type": t, "interaction": [{"code": "read"}, {"code": "search-type"}]
                                + ([{"code": "create"}] if t in ("Patient", "MedicationRequest") else [])}
                               for t in types]}],
    })


# ---------------------------------------------------------------- Patient
def _find_patient(db: Session, ref: str | None = None, identifier: str | None = None) -> Patient | None:
    if ref:
        return db.scalars(select(Patient).where(Patient.uuid == ref.split("/")[-1])).first()
    if identifier:
        value = identifier.split("|")[-1]
        return db.scalars(select(Patient).where((Patient.national_id == value) | (Patient.mrn == value))).first()
    return None


@router.get("/Patient")
def search_patient(identifier: str | None = None, name: str | None = None, db: Session = Depends(get_db),
                   _: User = Depends(integration_user)):
    q = select(Patient).limit(50)
    if identifier:
        value = identifier.split("|")[-1]
        q = q.where((Patient.national_id == value) | (Patient.mrn == value))
    if name:
        q = q.where(Patient.family_name.ilike(f"%{name}%") | Patient.given_name.ilike(f"%{name}%"))
    return ok(fhir.bundle([fhir.patient(p) for p in db.scalars(q)]))


@router.get("/Patient/{pid}")
def read_patient(pid: str, db: Session = Depends(get_db), _: User = Depends(integration_user)):
    p = _find_patient(db, ref=pid)
    return ok(fhir.patient(p)) if p else fail("Patient not found", 404)


def _patient_from_fhir(db: Session, res: dict) -> Patient:
    from .patients import PatientIn, create_patient_record
    national_id = next((i["value"] for i in res.get("identifier", []) if "national" in i.get("system", "")), None)
    if national_id:
        existing = db.scalars(select(Patient).where(Patient.national_id == national_id)).first()
        if existing:
            return existing  # match, do not duplicate
    name = (res.get("name") or [{}])[0]
    birth = res.get("birthDate")
    phone = next((t["value"] for t in res.get("telecom", []) if t.get("system") == "phone"), None)
    return create_patient_record(db, PatientIn(
        given_name=(name.get("given") or ["Unknown"])[0], family_name=name.get("family", "Unknown"),
        sex=res.get("gender", "unknown"), birth_date=date.fromisoformat(birth) if birth else None,
        national_id=national_id, phone=phone))


@router.post("/Patient")
async def create_patient(request: Request, db: Session = Depends(get_db), user: User = Depends(integration_user)):
    res = await request.json()
    if res.get("resourceType") != "Patient":
        return fail("Body must be a Patient resource")
    p = _patient_from_fhir(db, res)
    audit(db, user, "fhir_create", "patient", p.id)
    db.commit()
    return ok(fhir.patient(p), 201)


# ---------------------------------------------------------------- Location and Medication
@router.get("/Location")
def search_location(name: str | None = None, db: Session = Depends(get_db)):
    q = select(Facility).where(Facility.active.is_(True))
    if name:
        q = q.where(Facility.name.ilike(f"%{name}%"))
    return ok(fhir.bundle([fhir.location(f) for f in db.scalars(q)]))


@router.get("/Location/{fid}")
def read_location(fid: int, db: Session = Depends(get_db)):
    f = db.get(Facility, fid)
    return ok(fhir.location(f)) if f else fail("Location not found", 404)


@router.get("/Medication")
def search_medication(code: str | None = None, db: Session = Depends(get_db)):
    q = select(Product).where(Product.active.is_(True))
    if code:
        value = code.split("|")[-1]
        q = q.where((Product.code == value) | (Product.gtin == value) | (Product.atc_code == value))
    return ok(fhir.bundle([fhir.medication(p) for p in db.scalars(q)]))


@router.get("/Medication/{mid}")
def read_medication(mid: int, db: Session = Depends(get_db)):
    p = db.get(Product, mid)
    return ok(fhir.medication(p)) if p else fail("Medication not found", 404)


# ---------------------------------------------------------------- MedicationRequest (EMR intake)
def _product_from_fhir(db: Session, res: dict) -> Product | None:
    concept = res.get("medicationCodeableConcept") or {}
    for c in concept.get("coding", []):
        p = db.scalars(select(Product).where((Product.code == c.get("code")) | (Product.gtin == c.get("code")))).first()
        if p:
            return p
    ref = (res.get("medicationReference") or {}).get("reference")
    if ref:
        return db.get(Product, int(ref.split("/")[-1]))
    return None


def _facility_from_fhir(db: Session, res: dict, user: User) -> int | None:
    performer = ((res.get("dispenseRequest") or {}).get("performer") or {}).get("reference")
    if performer:
        key = performer.split("/")[-1]
        f = db.get(Facility, int(key)) if key.isdigit() else db.scalars(select(Facility).where(Facility.code == key)).first()
        if f:
            return f.id
    return user.facility_id


def _ingest_requests(db: Session, requests: list[dict], patients_by_url: dict, user: User) -> list[Prescription]:
    """Group MedicationRequests by groupIdentifier (one EMR order = one prescription)."""
    groups: dict[str, list[dict]] = {}
    for r in requests:
        key = (r.get("groupIdentifier") or {}).get("value") or r.get("id") or str(id(r))
        groups.setdefault(key, []).append(r)
    created = []
    for key, lines in groups.items():
        first = lines[0]
        if db.scalars(select(Prescription).where(Prescription.external_id == key)).first():
            continue  # already received: idempotent
        subj = (first.get("subject") or {}).get("reference")
        patient = patients_by_url.get(subj) or _find_patient(db, ref=subj) or _find_patient(
            db, identifier=((first.get("subject") or {}).get("identifier") or {}).get("value"))
        if not patient:
            raise HTTPException(422, f"Unknown patient {subj}: send the Patient in the same Bundle")
        facility_id = _facility_from_fhir(db, first, user)
        if not facility_id:
            raise HTTPException(422, "No dispensing facility: set dispenseRequest.performer")
        rx = Prescription(external_id=key, source="emr", patient_id=patient.id, facility_id=facility_id,
                          prescriber_name=(first.get("requester") or {}).get("display"))
        for line in lines:
            product = _product_from_fhir(db, line)
            if not product:
                raise HTTPException(422, "Medication not in catalogue (use product code or GTIN)")
            dr = line.get("dispenseRequest") or {}
            qty = int((dr.get("quantity") or {}).get("value") or 0)
            if qty <= 0:
                raise HTTPException(422, "dispenseRequest.quantity.value is required")
            days = (dr.get("expectedSupplyDuration") or {}).get("value")
            rx.items.append(PrescriptionItem(
                product_id=product.id, quantity_prescribed=qty,
                dose_instructions=((line.get("dosageInstruction") or [{}])[0].get("text") or "As directed"),
                duration_days=int(days) if days else None,
                refills_allowed=int(dr.get("numberOfRepeatsAllowed") or 0)))
        db.add(rx)
        db.flush()
        created.append(rx)
    return created


@router.post("/MedicationRequest")
async def receive_medication_request(request: Request, db: Session = Depends(get_db),
                                     user: User = Depends(integration_user)):
    res = await request.json()
    if res.get("resourceType") != "MedicationRequest":
        return fail("Body must be a MedicationRequest")
    created = _ingest_requests(db, [res], {}, user)
    audit(db, user, "fhir_intake", "prescription", created[0].id if created else None)
    db.commit()
    if not created:
        return ok(fhir.operation_outcome("Already received", "information", "duplicate"), 200)
    return ok(fhir.medication_request(created[0], db)[0], 201)


@router.post("")
async def transaction(request: Request, db: Session = Depends(get_db), user: User = Depends(integration_user)):
    bundle = await request.json()
    if bundle.get("resourceType") != "Bundle" or bundle.get("type") not in ("transaction", "batch"):
        return fail("Expected a transaction or batch Bundle")
    patients_by_url, requests, responses = {}, [], []
    for entry in bundle.get("entry", []):
        res = entry.get("resource", {})
        if res.get("resourceType") == "Patient":
            p = _patient_from_fhir(db, res)
            for key in (entry.get("fullUrl"), f"Patient/{res.get('id')}"):
                if key:
                    patients_by_url[key] = p
            responses.append({"response": {"status": "201 Created", "location": f"Patient/{p.uuid}"}})
        elif res.get("resourceType") == "MedicationRequest":
            requests.append(res)
        else:
            return fail(f"Unsupported resource {res.get('resourceType')} in transaction")
    created = _ingest_requests(db, requests, patients_by_url, user)
    for rx in created:
        for mr in fhir.medication_request(rx, db):
            responses.append({"response": {"status": "201 Created", "location": f"MedicationRequest/{mr['id']}"}})
    audit(db, user, "fhir_transaction", "bundle", None, {"prescriptions": len(created)})
    db.commit()
    return ok({"resourceType": "Bundle", "type": "transaction-response", "entry": responses})


@router.get("/MedicationRequest")
def search_medication_request(patient: str | None = None, status: str | None = None, db: Session = Depends(get_db),
                              _: User = Depends(integration_user)):
    q = select(Prescription).order_by(Prescription.created_at.desc()).limit(100)
    if patient:
        p = _find_patient(db, ref=patient)
        q = q.where(Prescription.patient_id == (p.id if p else -1))
    if status == "active":
        q = q.where(Prescription.status.in_([PrescriptionStatus.pending, PrescriptionStatus.partially_dispensed]))
    resources = [mr for rx in db.scalars(q) for mr in fhir.medication_request(rx, db)]
    return ok(fhir.bundle(resources))


# ---------------------------------------------------------------- MedicationDispense, Appointment, Encounter
@router.get("/MedicationDispense")
def search_dispense(patient: str | None = None, location: str | None = None, db: Session = Depends(get_db),
                    _: User = Depends(integration_user)):
    q = select(Dispense).order_by(Dispense.dispensed_at.desc()).limit(200)
    if patient:
        p = _find_patient(db, ref=patient)
        q = q.where(Dispense.patient_id == (p.id if p else -1))
    if location:
        q = q.where(Dispense.facility_id == int(location.split("/")[-1]))
    return ok(fhir.bundle([fhir.medication_dispense(d, db) for d in db.scalars(q)]))


@router.get("/MedicationDispense/{uuid}")
def read_dispense(uuid: str, db: Session = Depends(get_db), _: User = Depends(integration_user)):
    d = db.scalars(select(Dispense).where(Dispense.uuid == uuid)).first()
    return ok(fhir.medication_dispense(d, db)) if d else fail("MedicationDispense not found", 404)


@router.get("/Appointment")
def search_appointment(patient: str | None = None, db: Session = Depends(get_db), _: User = Depends(integration_user)):
    q = select(Appointment).limit(200)
    if patient:
        p = _find_patient(db, ref=patient)
        q = q.where(Appointment.patient_id == (p.id if p else -1))
    return ok(fhir.bundle([fhir.appointment(a, db) for a in db.scalars(q)]))


@router.get("/Encounter")
def search_encounter(patient: str | None = None, db: Session = Depends(get_db), _: User = Depends(integration_user)):
    q = select(Encounter).limit(100)
    if patient:
        p = _find_patient(db, ref=patient)
        q = q.where(Encounter.patient_id == (p.id if p else -1))
    return ok(fhir.bundle([r for e in db.scalars(q) for r in fhir.encounter(e, db)]))


# ---------------------------------------------------------------- supply resources
@router.get("/InventoryReport")
def inventory_report(location: str, db: Session = Depends(get_db), _: User = Depends(integration_user)):
    """R5 InventoryReport shape (usable from R4 clients as a Basic-style JSON document)."""
    fid = int(location.split("/")[-1])
    f = db.get(Facility, fid)
    if not f:
        return fail("Location not found", 404)
    items = []
    for lot in svc.lot_balances(db, fid):
        if lot["balance"] <= 0:
            continue
        p = db.get(Product, lot["product_id"])
        items.append({"item": {"concept": {"coding": [{"system": fhir.PRODUCT_SYSTEM, "code": p.code},
                                                        *([{"system": fhir.GTIN_SYSTEM, "code": p.gtin}] if p.gtin else [])]}},
                      "quantity": {"value": lot["balance"], "unit": p.dispensing_unit},
                      "lot": lot["batch_number"], "expiry": lot["expiry_date"].isoformat()})
    return ok({"resourceType": "InventoryReport", "id": f"{fid}-{date.today().isoformat()}", "status": "active",
               "countType": "snapshot", "reportedDateTime": date.today().isoformat(),
               "inventoryListing": [{"location": {"reference": f"Location/{fid}"}, "item": items}]})


@router.get("/SupplyRequest")
def supply_request(location: str | None = None, db: Session = Depends(get_db), _: User = Depends(integration_user)):
    q = select(Requisition).order_by(Requisition.id.desc()).limit(50)
    if location:
        q = q.where(Requisition.facility_id == int(location.split("/")[-1]))
    status_map = {"draft": "draft", "submitted": "active", "approved": "active", "rejected": "cancelled",
                  "issued": "active", "received": "completed"}
    resources = []
    for r in db.scalars(q):
        for l in r.lines:
            resources.append({
                "resourceType": "SupplyRequest", "id": f"{r.number}-{l.id}", "status": status_map[r.status.value],
                "identifier": [{"value": r.number}], "priority": "urgent" if r.emergency else "routine",
                "itemReference": {"reference": f"Medication/{l.product_id}"},
                "quantity": {"value": l.approved_quantity if l.approved_quantity is not None else l.requested_quantity},
                "deliverTo": {"reference": f"Location/{r.facility_id}"},
                "deliverFrom": {"reference": f"Location/{r.supplying_facility_id}"} if r.supplying_facility_id else None,
            })
    return ok(fhir.bundle(resources))
