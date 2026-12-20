"""Dashboards and DHIS2 aggregate export."""
from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import (
    Appointment, ChainBlock, Dispense, Encounter, Facility, Patient, Prescription, PrescriptionStatus, Product, Role, User,
)
from ..security import check_facility_access, get_current_user, require_roles
from ..services import stock as svc
from .stock import stock_on_hand

router = APIRouter(prefix="/api/v1/reports", tags=["reports"])

# Data element UIDs are configured per country in DHIS2; these are placeholders mapped in interop/dhis2/mapping.json
DE = {"opening_balance": "deOpenBal01", "receipts": "deReceipt01", "consumption": "deConsump01",
      "losses_adjustments": "deLossAdj01", "closing_balance": "deClosBal01", "stockout_days": "deStkOut01"}


@router.get("/dashboard/{facility_id}")
def dashboard(facility_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    check_facility_access(user, facility_id)
    soh = stock_on_hand(facility_id, None, db, user)
    today_start = datetime.combine(date.today(), datetime.min.time(), tzinfo=timezone.utc)
    tracer = [r for r in soh if db.get(Product, r["product_id"]).tracer]
    return {
        "facility": db.get(Facility, facility_id).name,
        "products_tracked": len(soh),
        "stocked_out": sum(r["status"] == "stocked_out" for r in soh),
        "low_stock": sum(r["status"] == "low" for r in soh),
        "overstocked": sum(r["status"] == "overstocked" for r in soh),
        "tracer_availability_pct": round(100 * sum(r["status"] != "stocked_out" for r in tracer) / len(tracer), 1)
        if tracer else None,
        "pending_prescriptions": db.scalar(select(func.count(Prescription.id)).where(
            Prescription.facility_id == facility_id,
            Prescription.status.in_([PrescriptionStatus.pending, PrescriptionStatus.partially_dispensed]))),
        "dispenses_today": db.scalar(select(func.count(Dispense.id)).where(
            Dispense.facility_id == facility_id, Dispense.dispensed_at >= today_start)),
        "appointments_today": db.scalar(select(func.count(Appointment.id)).where(
            Appointment.facility_id == facility_id, Appointment.scheduled_at >= today_start)),
        "encounters_today": db.scalar(select(func.count(Encounter.id)).where(
            Encounter.facility_id == facility_id, Encounter.started_at >= today_start)),
        "patients_registered": db.scalar(select(func.count(Patient.id))),
        "chain_blocks": db.scalar(select(func.count(ChainBlock.id))),
        "stock": soh,
    }


@router.get("/dhis2/{facility_id}")
def dhis2_export(facility_id: int, period: str, db: Session = Depends(get_db),
                 user: User = Depends(require_roles(Role.store_officer, Role.district_pharmacist,
                                                    Role.central_pharmacist))):
    """Monthly LMIS aggregates as a DHIS2 dataValueSet (POST it to /api/dataValueSets). period = YYYYMM."""
    check_facility_access(user, facility_id)
    if len(period) != 6 or not period.isdigit():
        raise HTTPException(422, "period must be YYYYMM")
    month = f"{period[:4]}-{period[4:]}"
    facility = db.get(Facility, facility_id)
    values = []
    for pid in sorted({l["product_id"] for l in svc.lot_balances(db, facility_id)}):
        product = db.get(Product, pid)
        hist = svc.monthly_history(db, facility_id, pid)
        row = next((h for h in hist if h["month"] == month), None)
        if not row:
            continue
        prev = next((h["closing_balance"] for h in reversed(hist) if h["month"] < month), 0)
        figures = {"opening_balance": prev, "receipts": row["receipts"], "consumption": row["consumption"],
                   "closing_balance": row["closing_balance"], "stockout_days": row["stockout_days"]}
        figures["losses_adjustments"] = (row["closing_balance"] - prev - row["receipts"] + row["consumption"])
        for key, val in figures.items():
            values.append({"dataElement": DE[key], "categoryOptionCombo": product.code, "value": str(val),
                           "comment": product.name})
    return {"dataSet": "lmisMonthly01", "period": period, "orgUnit": facility.code, "completeDate": date.today().isoformat(),
            "dataValues": values}
