"""Mapping between internal objects and HL7 FHIR R4 resources."""
from datetime import date, datetime, timezone

from sqlalchemy.orm import Session

from ..models import (
    Appointment, Dispense, Encounter, Facility, Patient, Prescription, Product,
)

SYS = "https://openhealth.example.org/fhir"  # replace with the national identifier namespace
NATIONAL_ID_SYSTEM = f"{SYS}/sid/national-id"
MRN_SYSTEM = f"{SYS}/sid/mrn"
FACILITY_SYSTEM = f"{SYS}/sid/facility-code"
PRODUCT_SYSTEM = f"{SYS}/sid/product-code"
GTIN_SYSTEM = "https://www.gs1.org/gtin"
ATC_SYSTEM = "http://www.whocc.no/atc"
ICD10_SYSTEM = "http://hl7.org/fhir/sid/icd-10"
LOINC = "http://loinc.org"


def _iso(v):
    if v is None:
        return None
    if isinstance(v, datetime):
        return (v if v.tzinfo else v.replace(tzinfo=timezone.utc)).isoformat()
    return v.isoformat() if isinstance(v, date) else v


def patient(p: Patient) -> dict:
    ids = [{"system": MRN_SYSTEM, "value": p.mrn}]
    if p.national_id:
        ids.append({"system": NATIONAL_ID_SYSTEM, "value": p.national_id})
    res = {
        "resourceType": "Patient", "id": p.uuid, "identifier": ids,
        "name": [{"family": p.family_name, "given": [p.given_name]}],
        "gender": p.sex, "birthDate": _iso(p.birth_date),
    }
    if p.phone:
        res["telecom"] = [{"system": "phone", "value": p.phone}]
    if p.address or p.village or p.district:
        res["address"] = [{"text": p.address, "city": p.village, "district": p.district}]
    return {k: v for k, v in res.items() if v is not None}


def location(f: Facility) -> dict:
    res = {
        "resourceType": "Location", "id": str(f.id), "identifier": [{"system": FACILITY_SYSTEM, "value": f.code}],
        "status": "active" if f.active else "inactive", "name": f.name,
        "type": [{"coding": [{"system": f"{SYS}/CodeSystem/facility-level", "code": f.level.value}]}],
        "address": {"district": f.district, "state": f.region},
    }
    if f.latitude is not None:
        res["position"] = {"latitude": f.latitude, "longitude": f.longitude}
    if f.parent_id:
        res["partOf"] = {"reference": f"Location/{f.parent_id}"}
    if f.phone:
        res["telecom"] = [{"system": "phone", "value": f.phone}]
    return res


def medication(p: Product) -> dict:
    coding = [{"system": PRODUCT_SYSTEM, "code": p.code, "display": p.name}]
    if p.gtin:
        coding.append({"system": GTIN_SYSTEM, "code": p.gtin})
    if p.atc_code:
        coding.append({"system": ATC_SYSTEM, "code": p.atc_code})
    res = {"resourceType": "Medication", "id": str(p.id), "code": {"coding": coding, "text": p.name},
           "status": "active" if p.active else "inactive"}
    if p.dosage_form:
        res["form"] = {"text": p.dosage_form}
    return res


def medication_request(rx: Prescription, db: Session) -> list[dict]:
    out = []
    pat = db.get(Patient, rx.patient_id)
    for item in rx.items:
        status = {"pending": "active", "partially_dispensed": "active", "dispensed": "completed",
                  "cancelled": "cancelled"}[rx.status.value]
        out.append({
            "resourceType": "MedicationRequest", "id": f"{rx.uuid}-{item.id}", "status": status, "intent": "order",
            "identifier": [{"system": f"{SYS}/sid/external-rx", "value": rx.external_id}] if rx.external_id else [],
            "medicationReference": {"reference": f"Medication/{item.product_id}", "display": item.product.name},
            "subject": {"reference": f"Patient/{pat.uuid}"},
            "authoredOn": _iso(rx.created_at),
            "requester": {"display": rx.prescriber_name} if rx.prescriber_name else None,
            "dosageInstruction": [{"text": item.dose_instructions}],
            "dispenseRequest": {"quantity": {"value": item.quantity_prescribed},
                                "numberOfRepeatsAllowed": item.refills_allowed},
        })
    return out


def medication_dispense(d: Dispense, db: Session) -> dict:
    pat = db.get(Patient, d.patient_id) if d.patient_id else None
    res = {
        "resourceType": "MedicationDispense", "id": d.uuid, "status": "completed",
        "medicationReference": {"reference": f"Medication/{d.product_id}", "display": d.product.name},
        "quantity": {"value": d.quantity, "unit": d.product.dispensing_unit},
        "whenHandedOver": _iso(d.dispensed_at),
        "location": {"reference": f"Location/{d.facility_id}"},
        "extension": [{"url": f"{SYS}/StructureDefinition/batch",
                       "valueString": d.lot.batch_number},
                      {"url": f"{SYS}/StructureDefinition/expiry", "valueDate": _iso(d.lot.expiry_date)}],
    }
    if pat:
        res["subject"] = {"reference": f"Patient/{pat.uuid}"}
    if d.prescription_item_id:
        from ..models import PrescriptionItem
        item = db.get(PrescriptionItem, d.prescription_item_id)
        res["authorizingPrescription"] = [{"reference": f"MedicationRequest/{item.prescription.uuid}-{item.id}"}]
        if item.prescription.external_id:
            res["authorizingPrescription"].append({"identifier": {"value": item.prescription.external_id}})
    if d.counselling_notes:
        res["note"] = [{"text": d.counselling_notes}]
    return res


def appointment(a: Appointment, db: Session) -> dict:
    pat = db.get(Patient, a.patient_id)
    status = {"booked": "booked", "arrived": "arrived", "in_progress": "checked-in", "completed": "fulfilled",
              "cancelled": "cancelled", "no_show": "noshow"}[a.status.value]
    return {"resourceType": "Appointment", "id": str(a.id), "status": status,
            "serviceType": [{"text": a.service}], "start": _iso(a.scheduled_at),
            "participant": [{"actor": {"reference": f"Patient/{pat.uuid}"}, "status": "accepted"},
                            {"actor": {"reference": f"Location/{a.facility_id}"}, "status": "accepted"}]}


def encounter(e: Encounter, db: Session) -> list[dict]:
    pat = db.get(Patient, e.patient_id)
    enc = {"resourceType": "Encounter", "id": str(e.id), "status": "finished",
           "class": {"system": "http://terminology.hl7.org/CodeSystem/v3-ActCode", "code": "AMB"},
           "type": [{"text": e.encounter_type}], "subject": {"reference": f"Patient/{pat.uuid}"},
           "period": {"start": _iso(e.started_at), "end": _iso(e.ended_at)},
           "location": [{"location": {"reference": f"Location/{e.facility_id}"}}],
           "diagnosis": [{"condition": {"display": f"{d.icd10_code} {d.description}"}} for d in e.diagnoses]}
    obs = [{"resourceType": "Observation", "id": f"{e.id}-{o.id}", "status": "final",
            "category": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/observation-category",
                                      "code": "vital-signs"}]}],
            "code": {"coding": [{"system": LOINC, "code": o.loinc_code, "display": o.name}]},
            "subject": {"reference": f"Patient/{pat.uuid}"}, "encounter": {"reference": f"Encounter/{e.id}"},
            "effectiveDateTime": _iso(o.recorded_at),
            "valueQuantity": {"value": o.value, "unit": o.unit, "system": "http://unitsofmeasure.org", "code": o.unit}}
           for o in e.observations]
    return [enc, *obs]


def bundle(resources: list[dict], kind: str = "searchset") -> dict:
    return {"resourceType": "Bundle", "type": kind, "total": len(resources),
            "entry": [{"fullUrl": f"{r['resourceType']}/{r['id']}", "resource": r} for r in resources]}


def operation_outcome(message: str, severity: str = "error", code: str = "processing") -> dict:
    return {"resourceType": "OperationOutcome",
            "issue": [{"severity": severity, "code": code, "diagnostics": message}]}
