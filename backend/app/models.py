"""SQLAlchemy data model.

Stock on hand is never stored directly: it is always the sum of signed quantities in
stock_transaction for a lot. Every write that moves stock or dispenses medicine also
appends a block to chain_block (see services/ledger.py).
"""
from __future__ import annotations

import enum
import uuid
from datetime import date, datetime, timezone

from sqlalchemy import (
    JSON, Boolean, Date, DateTime, Enum, Float, ForeignKey, Integer, String, Text, UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_uuid() -> str:
    return str(uuid.uuid4())


# ---------------------------------------------------------------- enums
class Role(str, enum.Enum):
    patient = "patient"
    chw = "chw"
    clinician = "clinician"
    dispenser = "dispenser"
    store_officer = "store_officer"
    district_pharmacist = "district_pharmacist"
    central_pharmacist = "central_pharmacist"
    auditor = "auditor"
    admin = "admin"


class FacilityLevel(str, enum.Enum):
    central_store = "central_store"
    regional_store = "regional_store"
    district_store = "district_store"
    hospital = "hospital"
    health_centre = "health_centre"
    health_post = "health_post"
    pharmacy = "pharmacy"


class TxnType(str, enum.Enum):
    receipt = "receipt"
    issue = "issue"
    transfer_in = "transfer_in"
    transfer_out = "transfer_out"
    dispense = "dispense"
    adjustment = "adjustment"
    physical_count = "physical_count"
    expiry_writeoff = "expiry_writeoff"
    return_in = "return_in"


class RequisitionStatus(str, enum.Enum):
    draft = "draft"
    submitted = "submitted"
    approved = "approved"
    rejected = "rejected"
    issued = "issued"
    received = "received"


class PrescriptionStatus(str, enum.Enum):
    pending = "pending"
    partially_dispensed = "partially_dispensed"
    dispensed = "dispensed"
    cancelled = "cancelled"


class AppointmentStatus(str, enum.Enum):
    booked = "booked"
    arrived = "arrived"
    in_progress = "in_progress"
    completed = "completed"
    cancelled = "cancelled"
    no_show = "no_show"


# ---------------------------------------------------------------- reference data
class Facility(Base):
    __tablename__ = "facility"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    level: Mapped[FacilityLevel] = mapped_column(Enum(FacilityLevel))
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("facility.id"))
    district: Mapped[str | None] = mapped_column(String(100))
    region: Mapped[str | None] = mapped_column(String(100))
    latitude: Mapped[float | None] = mapped_column(Float)
    longitude: Mapped[float | None] = mapped_column(Float)
    phone: Mapped[str | None] = mapped_column(String(40))
    opening_hours: Mapped[str | None] = mapped_column(String(100))  # e.g. "Mon-Fri 07:30-17:00"
    open_24h: Mapped[bool] = mapped_column(Boolean, default=False)
    dispenses: Mapped[bool] = mapped_column(Boolean, default=True)  # has a dispensing point
    active: Mapped[bool] = mapped_column(Boolean, default=True)

    parent: Mapped[Facility | None] = relationship(remote_side=[id])


class Product(Base):
    __tablename__ = "product"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    gtin: Mapped[str | None] = mapped_column(String(14), index=True)
    name: Mapped[str] = mapped_column(String(200))
    atc_code: Mapped[str | None] = mapped_column(String(10))
    dosage_form: Mapped[str | None] = mapped_column(String(60))
    strength: Mapped[str | None] = mapped_column(String(60))
    dispensing_unit: Mapped[str] = mapped_column(String(30), default="each")
    pack_size: Mapped[int] = mapped_column(Integer, default=1)
    program: Mapped[str | None] = mapped_column(String(60))  # e.g. Essential medicines, HIV, Malaria
    min_months: Mapped[float] = mapped_column(Float, default=1.0)
    max_months: Mapped[float] = mapped_column(Float, default=3.0)
    tracer: Mapped[bool] = mapped_column(Boolean, default=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class User(Base):
    __tablename__ = "app_user"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(200))
    password_hash: Mapped[str] = mapped_column(String(200))
    role: Mapped[Role] = mapped_column(Enum(Role))
    facility_id: Mapped[int | None] = mapped_column(ForeignKey("facility.id"))
    patient_id: Mapped[int | None] = mapped_column(ForeignKey("patient.id"))
    active: Mapped[bool] = mapped_column(Boolean, default=True)

    facility: Mapped[Facility | None] = relationship()


# ---------------------------------------------------------------- stock
class StockLot(Base):
    __tablename__ = "stock_lot"
    __table_args__ = (UniqueConstraint("facility_id", "product_id", "batch_number", name="uq_lot"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    facility_id: Mapped[int] = mapped_column(ForeignKey("facility.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("product.id"), index=True)
    batch_number: Mapped[str] = mapped_column(String(60))
    expiry_date: Mapped[date] = mapped_column(Date)
    manufacturer: Mapped[str | None] = mapped_column(String(120))

    product: Mapped[Product] = relationship()
    facility: Mapped[Facility] = relationship()


class StockTransaction(Base):
    __tablename__ = "stock_transaction"
    id: Mapped[int] = mapped_column(primary_key=True)
    client_uuid: Mapped[str] = mapped_column(String(36), unique=True, default=new_uuid)  # idempotency for offline sync
    lot_id: Mapped[int] = mapped_column(ForeignKey("stock_lot.id"), index=True)
    txn_type: Mapped[TxnType] = mapped_column(Enum(TxnType))
    quantity: Mapped[int] = mapped_column(Integer)  # signed: + into the facility, - out of it
    occurred_on: Mapped[date] = mapped_column(Date, index=True)
    reason: Mapped[str | None] = mapped_column(String(200))
    reference: Mapped[str | None] = mapped_column(String(80))  # requisition, dispense or document number
    counterpart_facility_id: Mapped[int | None] = mapped_column(ForeignKey("facility.id"))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    lot: Mapped[StockLot] = relationship()


class Requisition(Base):
    __tablename__ = "requisition"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(40), unique=True)
    facility_id: Mapped[int] = mapped_column(ForeignKey("facility.id"))
    supplying_facility_id: Mapped[int | None] = mapped_column(ForeignKey("facility.id"))
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    status: Mapped[RequisitionStatus] = mapped_column(Enum(RequisitionStatus), default=RequisitionStatus.draft)
    emergency: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"))
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    lines: Mapped[list[RequisitionLine]] = relationship(back_populates="requisition", cascade="all, delete-orphan")


class RequisitionLine(Base):
    __tablename__ = "requisition_line"
    id: Mapped[int] = mapped_column(primary_key=True)
    requisition_id: Mapped[int] = mapped_column(ForeignKey("requisition.id"))
    product_id: Mapped[int] = mapped_column(ForeignKey("product.id"))
    opening_balance: Mapped[int] = mapped_column(Integer, default=0)
    received: Mapped[int] = mapped_column(Integer, default=0)
    consumed: Mapped[int] = mapped_column(Integer, default=0)
    losses_adjustments: Mapped[int] = mapped_column(Integer, default=0)
    closing_balance: Mapped[int] = mapped_column(Integer, default=0)
    stockout_days: Mapped[int] = mapped_column(Integer, default=0)
    ai_forecast: Mapped[float | None] = mapped_column(Float)
    calculated_order: Mapped[int] = mapped_column(Integer, default=0)
    requested_quantity: Mapped[int] = mapped_column(Integer, default=0)
    approved_quantity: Mapped[int | None] = mapped_column(Integer)
    explanation: Mapped[str | None] = mapped_column(String(300))

    requisition: Mapped[Requisition] = relationship(back_populates="lines")
    product: Mapped[Product] = relationship()


# ---------------------------------------------------------------- patient health service unit
class Patient(Base):
    __tablename__ = "patient"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[str] = mapped_column(String(36), unique=True, default=new_uuid)
    mrn: Mapped[str] = mapped_column(String(40), unique=True, index=True)  # local medical record number
    national_id: Mapped[str | None] = mapped_column(String(40), index=True)
    given_name: Mapped[str] = mapped_column(String(100))
    family_name: Mapped[str] = mapped_column(String(100))
    sex: Mapped[str] = mapped_column(String(10))  # male, female, other, unknown (FHIR gender)
    birth_date: Mapped[date | None] = mapped_column(Date)
    phone: Mapped[str | None] = mapped_column(String(40))
    address: Mapped[str | None] = mapped_column(String(200))
    village: Mapped[str | None] = mapped_column(String(100))
    district: Mapped[str | None] = mapped_column(String(100))
    home_facility_id: Mapped[int | None] = mapped_column(ForeignKey("facility.id"))
    allergies: Mapped[str | None] = mapped_column(String(300))
    consent_data_sharing: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Appointment(Base):
    __tablename__ = "appointment"
    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patient.id"), index=True)
    facility_id: Mapped[int] = mapped_column(ForeignKey("facility.id"), index=True)
    service: Mapped[str] = mapped_column(String(80))  # OPD, ANC, ART, Immunisation, Refill ...
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[AppointmentStatus] = mapped_column(Enum(AppointmentStatus), default=AppointmentStatus.booked)
    queue_number: Mapped[int | None] = mapped_column(Integer)
    notes: Mapped[str | None] = mapped_column(String(300))

    patient: Mapped[Patient] = relationship()


class Encounter(Base):
    __tablename__ = "encounter"
    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patient.id"), index=True)
    facility_id: Mapped[int] = mapped_column(ForeignKey("facility.id"))
    clinician_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"))
    appointment_id: Mapped[int | None] = mapped_column(ForeignKey("appointment.id"))
    encounter_type: Mapped[str] = mapped_column(String(60), default="outpatient")
    chief_complaint: Mapped[str | None] = mapped_column(Text)
    clinical_notes: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    payment_status: Mapped[str] = mapped_column(String(20), default="exempt")  # exempt, paid, pending

    observations: Mapped[list[Observation]] = relationship(cascade="all, delete-orphan")
    diagnoses: Mapped[list[Diagnosis]] = relationship(cascade="all, delete-orphan")


class Observation(Base):
    __tablename__ = "observation"
    id: Mapped[int] = mapped_column(primary_key=True)
    encounter_id: Mapped[int] = mapped_column(ForeignKey("encounter.id"), index=True)
    loinc_code: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(80))
    value: Mapped[float | None] = mapped_column(Float)
    value_text: Mapped[str | None] = mapped_column(String(120))
    unit: Mapped[str | None] = mapped_column(String(20))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Diagnosis(Base):
    __tablename__ = "diagnosis"
    id: Mapped[int] = mapped_column(primary_key=True)
    encounter_id: Mapped[int] = mapped_column(ForeignKey("encounter.id"), index=True)
    icd10_code: Mapped[str] = mapped_column(String(10))
    description: Mapped[str] = mapped_column(String(200))
    certainty: Mapped[str] = mapped_column(String(20), default="confirmed")  # confirmed, provisional


class LabOrder(Base):
    __tablename__ = "lab_order"
    id: Mapped[int] = mapped_column(primary_key=True)
    encounter_id: Mapped[int] = mapped_column(ForeignKey("encounter.id"), index=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patient.id"), index=True)
    loinc_code: Mapped[str] = mapped_column(String(20))
    test_name: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(20), default="ordered")  # ordered, collected, resulted, cancelled
    result_value: Mapped[str | None] = mapped_column(String(120))
    result_unit: Mapped[str | None] = mapped_column(String(20))
    result_flag: Mapped[str | None] = mapped_column(String(10))  # normal, high, low, critical
    ordered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    resulted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Referral(Base):
    __tablename__ = "referral"
    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patient.id"), index=True)
    from_facility_id: Mapped[int] = mapped_column(ForeignKey("facility.id"))
    to_facility_id: Mapped[int] = mapped_column(ForeignKey("facility.id"))
    encounter_id: Mapped[int | None] = mapped_column(ForeignKey("encounter.id"))
    reason: Mapped[str] = mapped_column(String(300))
    urgency: Mapped[str] = mapped_column(String(20), default="routine")  # routine, urgent, emergency
    status: Mapped[str] = mapped_column(String(20), default="sent")  # sent, received, completed
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ---------------------------------------------------------------- prescriptions and dispensing
class Prescription(Base):
    __tablename__ = "prescription"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[str] = mapped_column(String(36), unique=True, default=new_uuid)
    external_id: Mapped[str | None] = mapped_column(String(80), index=True)  # MedicationRequest id from an EMR
    source: Mapped[str] = mapped_column(String(20), default="local")  # local or emr
    patient_id: Mapped[int] = mapped_column(ForeignKey("patient.id"), index=True)
    facility_id: Mapped[int] = mapped_column(ForeignKey("facility.id"), index=True)
    encounter_id: Mapped[int | None] = mapped_column(ForeignKey("encounter.id"))
    prescriber_name: Mapped[str | None] = mapped_column(String(120))
    status: Mapped[PrescriptionStatus] = mapped_column(Enum(PrescriptionStatus), default=PrescriptionStatus.pending)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    patient: Mapped[Patient] = relationship()
    items: Mapped[list[PrescriptionItem]] = relationship(back_populates="prescription", cascade="all, delete-orphan")


class PrescriptionItem(Base):
    __tablename__ = "prescription_item"
    id: Mapped[int] = mapped_column(primary_key=True)
    prescription_id: Mapped[int] = mapped_column(ForeignKey("prescription.id"))
    product_id: Mapped[int] = mapped_column(ForeignKey("product.id"))
    dose_instructions: Mapped[str] = mapped_column(String(200))  # e.g. "1 tablet twice daily"
    duration_days: Mapped[int | None] = mapped_column(Integer)
    quantity_prescribed: Mapped[int] = mapped_column(Integer)
    quantity_dispensed: Mapped[int] = mapped_column(Integer, default=0)
    refills_allowed: Mapped[int] = mapped_column(Integer, default=0)

    prescription: Mapped[Prescription] = relationship(back_populates="items")
    product: Mapped[Product] = relationship()


class Dispense(Base):
    __tablename__ = "dispense"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[str] = mapped_column(String(36), unique=True, default=new_uuid)
    prescription_item_id: Mapped[int | None] = mapped_column(ForeignKey("prescription_item.id"))
    patient_id: Mapped[int | None] = mapped_column(ForeignKey("patient.id"), index=True)
    facility_id: Mapped[int] = mapped_column(ForeignKey("facility.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("product.id"))
    lot_id: Mapped[int] = mapped_column(ForeignKey("stock_lot.id"))
    quantity: Mapped[int] = mapped_column(Integer)
    counselling_notes: Mapped[str | None] = mapped_column(String(300))
    dispenser_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"))
    next_refill_date: Mapped[date | None] = mapped_column(Date)
    dispensed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    lot: Mapped[StockLot] = relationship()
    product: Mapped[Product] = relationship()


# ---------------------------------------------------------------- health chain, AI, audit
class ChainBlock(Base):
    __tablename__ = "chain_block"
    id: Mapped[int] = mapped_column(primary_key=True)
    index: Mapped[int] = mapped_column(Integer, unique=True)
    event_type: Mapped[str] = mapped_column(String(40))
    reference: Mapped[str] = mapped_column(String(80), index=True)
    batch_number: Mapped[str | None] = mapped_column(String(60), index=True)
    gtin: Mapped[str | None] = mapped_column(String(14))
    payload: Mapped[dict] = mapped_column(JSON)
    payload_hash: Mapped[str] = mapped_column(String(64))
    previous_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64), unique=True)
    timestamp: Mapped[str] = mapped_column(String(40))  # ISO string, part of the hashed content


class ForecastRun(Base):
    __tablename__ = "forecast_run"
    id: Mapped[int] = mapped_column(primary_key=True)
    facility_id: Mapped[int] = mapped_column(ForeignKey("facility.id"))
    product_id: Mapped[int] = mapped_column(ForeignKey("product.id"))
    method: Mapped[str] = mapped_column(String(40))
    horizon_months: Mapped[int] = mapped_column(Integer)
    mape: Mapped[float | None] = mapped_column(Float)
    result: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"))
    action: Mapped[str] = mapped_column(String(40))
    entity: Mapped[str] = mapped_column(String(40))
    entity_id: Mapped[str | None] = mapped_column(String(40))
    detail: Mapped[dict | None] = mapped_column(JSON)
    client: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
