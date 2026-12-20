"""Load demonstration data: facilities, products, users, 24 months of stock history, patients and a dispensing queue.

All names, places and people are fictional. Run:  python -m app.seed  (add --reset to start again)
"""
import math
import random
import sys
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select

from .db import Base, SessionLocal, engine
from .models import (
    Appointment, Facility, FacilityLevel, Patient, Prescription, PrescriptionItem, Product, Role, StockLot,
    StockTransaction, TxnType, User,
)
from .security import hash_password
from .services import ledger

rng = random.Random(42)
TODAY = date.today()
DEMO_PASSWORD = "openhealth"

# Reference point for the demo region; facilities are placed around it
LAT0, LON0 = -13.9626, 33.7741

FACILITIES = [
    # code, name, level, parent code, district, dlat, dlon, 24h
    ("CMS", "Central Medical Store", FacilityLevel.central_store, None, "Capital", 0.000, 0.000, False),
    ("DS-N", "North District Store", FacilityLevel.district_store, "CMS", "North", 0.110, 0.020, False),
    ("DS-S", "South District Store", FacilityLevel.district_store, "CMS", "South", -0.140, -0.030, False),
    ("H-N1", "North District Hospital", FacilityLevel.hospital, "DS-N", "North", 0.095, 0.040, True),
    ("HC-N2", "Riverside Health Centre", FacilityLevel.health_centre, "DS-N", "North", 0.060, 0.085, False),
    ("HC-N3", "Hilltop Health Centre", FacilityLevel.health_centre, "DS-N", "North", 0.150, -0.020, False),
    ("HP-N4", "Lakeview Health Post", FacilityLevel.health_post, "DS-N", "North", 0.200, 0.110, False),
    ("H-S1", "South District Hospital", FacilityLevel.hospital, "DS-S", "South", -0.125, -0.050, True),
    ("HC-S2", "Market Square Health Centre", FacilityLevel.health_centre, "DS-S", "South", -0.090, 0.030, False),
    ("PH-S3", "Community Pharmacy South", FacilityLevel.pharmacy, "DS-S", "South", -0.040, -0.010, False),
]
LEVEL_DEMAND = {FacilityLevel.hospital: 1.8, FacilityLevel.health_centre: 1.0, FacilityLevel.health_post: 0.35,
                FacilityLevel.pharmacy: 0.7}


def gtin(base12: str) -> str:
    """Build a valid GTIN-14 (indicator 0) from 12 digits by adding the GS1 check digit."""
    digits = "0" + base12
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(digits))
    return digits + str((10 - total % 10) % 10)


PRODUCTS = [
    # code, name, atc, form, strength, unit, program, monthly base demand, seasonal, tracer
    ("AMX250", "Amoxicillin 250 mg capsules", "J01CA04", "capsule", "250 mg", "capsule", "Essential medicines", 1800, None, True),
    ("PCM500", "Paracetamol 500 mg tablets", "N02BE01", "tablet", "500 mg", "tablet", "Essential medicines", 3200, None, False),
    ("AL2412", "Artemether/Lumefantrine 20/120 mg (6x4)", "P01BF01", "tablet", "20/120 mg", "pack", "Malaria", 260, "rainy", True),
    ("RDTMAL", "Malaria rapid diagnostic test", None, "test kit", "Pf/Pan", "test", "Malaria", 420, "rainy", True),
    ("ORS200", "Oral rehydration salts sachet", "A07CA", "powder", "20.5 g", "sachet", "Essential medicines", 380, "rainy", True),
    ("ZNC20", "Zinc sulfate 20 mg dispersible tablets", "A12CB01", "tablet", "20 mg", "tablet", "Essential medicines", 600, "rainy", False),
    ("TLD30", "Tenofovir/Lamivudine/Dolutegravir 300/300/50 mg (30)", "J05AR27", "tablet", "300/300/50 mg", "bottle", "HIV", 140, None, True),
    ("CTX960", "Cotrimoxazole 960 mg tablets", "J01EE01", "tablet", "960 mg", "tablet", "HIV", 900, None, False),
    ("MET500", "Metformin 500 mg tablets", "A10BA02", "tablet", "500 mg", "tablet", "NCD", 1100, "trend", False),
    ("AML5", "Amlodipine 5 mg tablets", "C08CA01", "tablet", "5 mg", "tablet", "NCD", 800, "trend", False),
    ("OXY10", "Oxytocin 10 IU/ml injection", "H01BB02", "ampoule", "10 IU", "ampoule", "Maternal health", 60, None, True),
    ("FEFOL", "Ferrous sulfate + folic acid tablets", "B03AD", "tablet", "200/0.25 mg", "tablet", "Maternal health", 1300, None, False),
]


def months_back(n: int) -> list[date]:
    first = TODAY.replace(day=1)
    out = []
    y, m = first.year, first.month
    for _ in range(n):
        out.append(date(y, m, 1))
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return out[::-1]


def seasonal_factor(kind: str | None, month_index: int, month: int) -> float:
    if kind == "rainy":  # peak around Jan-Mar (southern hemisphere rainy season)
        return 1 + 0.55 * math.cos(2 * math.pi * (month - 2) / 12)
    if kind == "trend":  # chronic disease programmes growing ~2% a month
        return 0.75 * (1.02 ** month_index)
    return 1.0


def run(reset: bool = False) -> None:
    if reset:
        Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    db = SessionLocal()
    if db.scalars(select(Facility)).first():
        print("Database already has data; use --reset to reload.")
        return

    # facilities
    fac: dict[str, Facility] = {}
    for code, name, level, parent, district, dlat, dlon, h24 in FACILITIES:
        f = Facility(code=code, name=name, level=level, parent_id=fac[parent].id if parent else None,
                     district=district, region="Demo Region", latitude=round(LAT0 + dlat, 5),
                     longitude=round(LON0 + dlon, 5), phone=f"+000 {rng.randint(100000, 999999)}",
                     opening_hours="24 hours" if h24 else "Mon-Fri 07:30-17:00, Sat 08:00-12:00", open_24h=h24,
                     dispenses=not level.value.endswith("store"))
        db.add(f)
        db.flush()
        fac[code] = f

    # products
    prod: dict[str, Product] = {}
    for i, (code, name, atc, form, strength, unit, program, _, _, tracer) in enumerate(PRODUCTS):
        p = Product(code=code, name=name, gtin=gtin(f"6001234{i:05d}"), atc_code=atc, dosage_form=form,
                    strength=strength, dispensing_unit=unit, program=program, tracer=tracer,
                    min_months=1.0 if "HIV" not in program else 2.0, max_months=3.0 if "HIV" not in program else 4.0)
        db.add(p)
        prod[code] = p
    db.flush()

    # users (password for all demo users: openhealth)
    def user(username, name, role, facility=None, patient=None):
        db.add(User(username=username, full_name=name, password_hash=hash_password(DEMO_PASSWORD), role=role,
                    facility_id=fac[facility].id if facility else None, patient_id=patient))

    user("admin", "System Administrator", Role.admin)
    user("central", "Central Pharmacist", Role.central_pharmacist, "CMS")
    user("district", "District Pharmacist North", Role.district_pharmacist, "DS-N")
    user("store", "Store Officer North", Role.store_officer, "DS-N")
    user("dispenser", "Dispenser, North Hospital", Role.dispenser, "H-N1")
    user("clinician", "Clinician, North Hospital", Role.clinician, "H-N1")
    user("chw", "Community Health Worker North", Role.chw, "HC-N2")
    user("auditor", "Auditor", Role.auditor)
    db.flush()

    # stock history: 24 months, weekly consumption, monthly order-up-to resupply with occasional supply failures
    months = months_back(25)  # 24 complete months + the current month
    txns: list[StockTransaction] = []
    lot_seq = 0
    for f in fac.values():
        if f.level not in LEVEL_DEMAND:
            continue
        for code, *_rest in PRODUCTS:
            p = prod[code]
            base, season = _rest[6], _rest[7]
            scale = LEVEL_DEMAND[f.level] * rng.uniform(0.7, 1.3)
            lots: list[dict] = []  # {lot, balance}
            history: list[int] = []
            for mi, mstart in enumerate(months):
                # resupply at the start of the month
                avg = (sum(history[-3:]) / len(history[-3:])) if history and sum(history[-3:]) > 0 else base * scale
                soh = sum(l["balance"] for l in lots if l["lot"].expiry_date > mstart)
                order = max(0, int(avg * 3 - soh))
                if mi == 0:
                    order = int(base * scale * 2)
                if order > 0 and rng.random() > 0.12:  # 12% of resupplies fail -> stock-outs
                    lot_seq += 1
                    received = int(order * rng.uniform(0.75, 1.05))
                    lot = StockLot(facility_id=f.id, product_id=p.id, batch_number=f"B{mstart:%y%m}{lot_seq:05d}",
                                   expiry_date=mstart + timedelta(days=rng.randint(420, 900)),
                                   manufacturer="Demo Pharma Ltd")
                    db.add(lot)
                    db.flush()
                    day = mstart + timedelta(days=rng.randint(0, 4))
                    if day <= TODAY:
                        txns.append(StockTransaction(lot_id=lot.id, txn_type=TxnType.receipt, quantity=received,
                                                     occurred_on=day, reason="seed receipt",
                                                     reference=f"GRN-{lot_seq}", counterpart_facility_id=f.parent_id))
                        ledger.append_block(db, "stock.receipt", f"GRN-{lot_seq}", {
                            "facility_id": f.id, "product_code": p.code, "gtin": p.gtin, "batch": lot.batch_number,
                            "expiry": lot.expiry_date.isoformat(), "quantity": received, "occurred_on": day.isoformat()},
                            batch_number=lot.batch_number, gtin=p.gtin)
                        lots.append({"lot": lot, "balance": received})
                # weekly consumption, first-expiry-first-out, limited by available stock
                demand_month = base * scale * seasonal_factor(season, mi, mstart.month)
                consumed_month = 0
                for week in range(4):
                    day = mstart + timedelta(days=7 * week + 6)
                    if day > TODAY:
                        break
                    want = max(0, int(rng.gauss(demand_month / 4, demand_month / 4 * 0.15)))
                    for l in sorted(lots, key=lambda x: x["lot"].expiry_date):
                        if want <= 0:
                            break
                        if l["balance"] <= 0 or l["lot"].expiry_date < day:
                            continue
                        take = min(want, l["balance"])
                        l["balance"] -= take
                        want -= take
                        consumed_month += take
                        txns.append(StockTransaction(lot_id=l["lot"].id, txn_type=TxnType.dispense, quantity=-take,
                                                     occurred_on=day, reason="migrated consumption history"))
                if mstart.month != TODAY.month or mstart.year != TODAY.year:
                    history.append(consumed_month)
    db.add_all(txns)
    db.flush()

    # district and central stores: enough stock to fill requisitions
    for code in ("CMS", "DS-N", "DS-S"):
        f = fac[code]
        mult = 30 if code == "CMS" else 8
        for pcode, p in prod.items():
            base = next(x[7] for x in PRODUCTS if x[0] == pcode)
            lot_seq += 1
            lot = StockLot(facility_id=f.id, product_id=p.id, batch_number=f"S{TODAY:%y%m}{lot_seq:05d}",
                           expiry_date=TODAY + timedelta(days=rng.randint(500, 900)), manufacturer="Demo Pharma Ltd")
            db.add(lot)
            db.flush()
            qty = int(base * mult)
            db.add(StockTransaction(lot_id=lot.id, txn_type=TxnType.receipt, quantity=qty,
                                    occurred_on=TODAY - timedelta(days=20), reason="seed receipt",
                                    reference=f"GRN-{lot_seq}", counterpart_facility_id=f.parent_id))
            ledger.append_block(db, "stock.receipt", f"GRN-{lot_seq}", {
                "facility_id": f.id, "product_code": p.code, "gtin": p.gtin, "batch": lot.batch_number,
                "expiry": lot.expiry_date.isoformat(), "quantity": qty}, batch_number=lot.batch_number, gtin=p.gtin)

    # an expiring batch at the north hospital to show expiry alerts
    lot_seq += 1
    lot = StockLot(facility_id=fac["H-N1"].id, product_id=prod["PCM500"].id, batch_number=f"X{lot_seq:05d}",
                   expiry_date=TODAY + timedelta(days=40), manufacturer="Demo Pharma Ltd")
    db.add(lot)
    db.flush()
    db.add(StockTransaction(lot_id=lot.id, txn_type=TxnType.receipt, quantity=500, occurred_on=TODAY - timedelta(days=60),
                            reason="seed receipt", reference=f"GRN-{lot_seq}"))

    # patients, today's appointments and a dispensing queue at North District Hospital
    given = ["Chikondi", "Thandiwe", "Kondwani", "Mphatso", "Tamanda", "Limbani", "Chisomo", "Takondwa", "Yamikani",
             "Dalitso", "Madalitso", "Tiyamike", "Kettie", "Blessings", "Grace", "Joseph", "Mary", "Peter", "Ruth", "John"]
    family = ["Banda", "Phiri", "Mwale", "Tembo", "Chirwa", "Kumwenda", "Nyirenda", "Gondwe", "Zulu", "Mbewe"]
    patients = []
    for i in range(20):
        p = Patient(mrn=f"MRN{TODAY:%y}{i + 1:06d}", national_id=f"DEMO{100000 + i}", given_name=given[i],
                    family_name=rng.choice(family), sex="female" if i % 2 else "male",
                    birth_date=date(rng.randint(1950, 2020), rng.randint(1, 12), rng.randint(1, 28)),
                    phone=f"+000 {rng.randint(1000000, 9999999)}", village=f"Village {rng.randint(1, 30)}",
                    district=rng.choice(["North", "South"]), home_facility_id=fac["H-N1"].id)
        db.add(p)
        patients.append(p)
    db.flush()
    user("patient", f"{patients[0].given_name} {patients[0].family_name}", Role.patient, patient=patients[0].id)

    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    services = ["OPD", "ART refill", "ANC", "NCD clinic", "Under-five clinic"]
    for i, p in enumerate(patients[:10]):
        db.add(Appointment(patient_id=p.id, facility_id=fac["H-N1"].id, service=services[i % len(services)],
                           scheduled_at=now.replace(hour=8) + timedelta(minutes=20 * i)))
    db.add(Appointment(patient_id=patients[0].id, facility_id=fac["H-N1"].id, service="ART refill",
                       scheduled_at=now + timedelta(days=28)))

    queue = [
        (patients[1], [("AMX250", "2 capsules three times daily for 5 days", 5, 30)]),
        (patients[2], [("AL2412", "4 tablets twice daily for 3 days", 3, 1), ("PCM500", "2 tablets three times daily", 3, 18)]),
        (patients[3], [("TLD30", "1 tablet once daily", 30, 1), ("CTX960", "1 tablet once daily", 30, 30)]),
        (patients[4], [("MET500", "1 tablet twice daily", 30, 60), ("AML5", "1 tablet once daily", 30, 30)]),
        (patients[5], [("ORS200", "1 sachet in 1 litre after each loose stool", 5, 10), ("ZNC20", "1 tablet daily for 10 days", 10, 10)]),
    ]
    for patient, items in queue:
        rx = Prescription(patient_id=patient.id, facility_id=fac["H-N1"].id, prescriber_name="Clinician, North Hospital")
        for code, dose, days, qty in items:
            rx.items.append(PrescriptionItem(product_id=prod[code].id, dose_instructions=dose, duration_days=days,
                                             quantity_prescribed=qty, refills_allowed=5 if days >= 30 else 0))
        db.add(rx)
    db.commit()
    print(f"Seeded {len(fac)} facilities, {len(prod)} products, {len(txns)} history transactions, "
          f"{len(patients)} patients. Users: admin, central, district, store, dispenser, clinician, chw, auditor, "
          f"patient (password '{DEMO_PASSWORD}').")


if __name__ == "__main__":
    run(reset="--reset" in sys.argv)
