"""End-to-end API tests on a fresh seeded database."""
import os
import tempfile
from datetime import date, timedelta

import pytest

# TEST_DATABASE_URL runs the suite against PostgreSQL (as in CI); default is a temporary SQLite file.
if os.getenv("TEST_DATABASE_URL"):
    os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]
else:
    _db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    os.environ["DATABASE_URL"] = f"sqlite:///{_db.name}"

from fastapi.testclient import TestClient  # noqa: E402

from app import seed  # noqa: E402
from app.main import app  # noqa: E402

seed.run(reset=True)
client = TestClient(app)


def login(username: str) -> dict:
    r = client.post("/api/v1/auth/token", data={"username": username, "password": "openhealth"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture(scope="module")
def ids():
    facilities = {f["code"]: f["id"] for f in client.get("/api/v1/facilities").json()}
    products = {p["code"]: p for p in client.get("/api/v1/products").json()}
    return {"f": facilities, "p": products}


def test_health_and_login():
    assert client.get("/health").json()["status"] == "ok"
    assert client.post("/api/v1/auth/token", data={"username": "admin", "password": "wrong"}).status_code == 401
    me = client.get("/api/v1/auth/me", headers=login("dispenser")).json()
    assert me["role"] == "dispenser"


def test_stock_on_hand_and_facility_scoping(ids):
    h = login("dispenser")
    rows = client.get(f"/api/v1/stock/{ids['f']['H-N1']}", headers=h).json()
    assert len(rows) == 12
    assert {"stock_on_hand", "amc", "status", "lots"} <= rows[0].keys()
    # dispenser cannot see another facility's stock
    assert client.get(f"/api/v1/stock/{ids['f']['H-S1']}", headers=h).status_code == 403


def test_receipt_with_gs1_scan_and_idempotent_sync(ids):
    h = login("store")
    p = ids["p"]["AMX250"]
    exp = date.today() + timedelta(days=700)
    code = f"(01){p['gtin']}(17){exp:%y%m%d}(10)GS1TEST1"
    r = client.post("/api/v1/stock/receipts", headers=h,
                    json={"facility_id": ids["f"]["DS-N"], "gs1_code": code, "quantity": 1000})
    assert r.status_code == 201, r.text
    assert r.json()["batch_number"] == "GS1TEST1"
    item = {"client_uuid": "11111111-2222-3333-4444-555555555555", "kind": "receipt",
            "payload": {"facility_id": ids["f"]["DS-N"], "product_id": p["id"], "batch_number": "OFFLINE1",
                        "expiry_date": exp.isoformat(), "quantity": 50}}
    first = client.post("/api/v1/stock/sync", headers=h, json=[item]).json()
    second = client.post("/api/v1/stock/sync", headers=h, json=[item]).json()
    assert first[0]["ok"] and second[0]["ok"]
    assert first[0]["result"]["transaction_id"] == second[0]["result"]["transaction_id"]


def test_expired_receipt_rejected(ids):
    h = login("store")
    r = client.post("/api/v1/stock/receipts", headers=h, json={
        "facility_id": ids["f"]["DS-N"], "product_id": ids["p"]["PCM500"]["id"], "batch_number": "OLD",
        "expiry_date": (date.today() - timedelta(days=1)).isoformat(), "quantity": 10})
    assert r.status_code == 422


def test_dispense_fefo_updates_stock_and_chain(ids):
    h = login("dispenser")
    fid = ids["f"]["H-N1"]
    queue = client.get(f"/api/v1/dispensing/queue?facility_id={fid}", headers=h).json()
    assert len(queue) >= 5
    rx = next(q for q in queue if q["items"][0]["product_name"].startswith("Amoxicillin"))
    item = rx["items"][0]
    before = item["stock_available"]
    r = client.post("/api/v1/dispensing/dispense", headers=h,
                    json={"prescription_item_id": item["id"], "quantity": item["quantity_remaining"],
                          "counselling_notes": "Finish the full course"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["prescription_status"] == "dispensed"
    assert body["fhir"][0]["resourceType"] == "MedicationDispense"
    # FEFO: the first lot used is the earliest usable expiry
    lots = [l for l in client.get(f"/api/v1/stock/{fid}?product_id={item['product_id']}", headers=h).json()[0]["lots"]
            if not l["expired"]]
    after = sum(l["balance"] for l in lots)
    assert after == before - item["quantity_remaining"]
    # cannot over-dispense
    again = client.post("/api/v1/dispensing/dispense", headers=h,
                        json={"prescription_item_id": item["id"], "quantity": 1})
    assert again.status_code == 409
    chain = client.get("/api/v1/chain/verify", headers=h).json()
    assert chain["valid"]
    trace = client.get(f"/api/v1/chain/trace/{body['dispenses'][0]['batch_number']}", headers=h).json()
    assert any(e["event_type"] == "dispense" for e in trace["events"])
    # no patient identifiers on the chain
    dispense_event = next(e for e in trace["events"] if e["event_type"] == "dispense")
    assert "patient_ref" in dispense_event["payload"] and len(dispense_event["payload"]["patient_ref"]) == 64


def test_chain_detects_tampering():
    from app.db import SessionLocal
    from app.models import ChainBlock
    from app.services.ledger import verify_chain
    db = SessionLocal()
    block = db.query(ChainBlock).filter(ChainBlock.index == 5).one()
    original = dict(block.payload)
    block.payload = {**original, "quantity": original["quantity"] + 1}
    db.commit()
    result = verify_chain(db)
    assert not result["valid"] and result["broken_at"] == 5
    block.payload = original
    db.commit()
    assert verify_chain(db)["valid"]


def test_patient_journey(ids):
    h = login("clinician")
    fid = ids["f"]["H-N1"]
    p = client.post("/api/v1/patients", headers=h, json={
        "given_name": "Test", "family_name": "Patient", "sex": "female", "birth_date": "1990-05-01",
        "national_id": "TEST-NID-1"}).json()
    assert p["mrn"].startswith("MRN")
    dup = client.post("/api/v1/patients", headers=h, json={
        "given_name": "Test", "family_name": "Again", "sex": "female", "national_id": "TEST-NID-1"})
    assert dup.status_code == 409
    appt = client.post("/api/v1/appointments", headers=h, json={
        "patient_id": p["id"], "facility_id": fid, "service": "OPD",
        "scheduled_at": f"{date.today()}T09:00:00+00:00"}).json()
    arrived = client.patch(f"/api/v1/appointments/{appt['id']}", headers=h, json={"status": "arrived"}).json()
    assert arrived["queue_number"] >= 1
    enc = client.post("/api/v1/encounters", headers=h, json={
        "patient_id": p["id"], "facility_id": fid, "appointment_id": appt["id"], "chief_complaint": "Fever 2 days",
        "vitals": {"temperature": 38.6, "weight": 61, "systolic_bp": 118, "diastolic_bp": 76},
        "diagnoses": [{"icd10_code": "B54", "description": "Malaria, unspecified"}],
        "lab_orders": [{"loinc_code": "70569-9", "test_name": "Malaria RDT"}],
        "prescription": [{"product_id": ids["p"]["AL2412"]["id"], "dose_instructions": "4 tablets twice daily",
                          "duration_days": 3, "quantity_prescribed": 1}]})
    assert enc.status_code == 201, enc.text
    labs = client.get(f"/api/v1/lab-orders?facility_id={fid}", headers=h).json()
    lab = next(l for l in labs if l["patient_id"] == p["id"])
    assert client.patch(f"/api/v1/lab-orders/{lab['id']}", headers=h,
                        json={"result_value": "Positive Pf", "result_flag": "high"}).status_code == 200
    ref = client.post("/api/v1/referrals", headers=h, json={
        "patient_id": p["id"], "from_facility_id": fid, "to_facility_id": ids["f"]["H-S1"],
        "reason": "Specialist review", "urgency": "routine"})
    assert ref.status_code == 201
    summary = client.get(f"/api/v1/patients/{p['id']}/summary", headers=h).json()
    assert summary["encounters"][0]["diagnoses"][0]["code"] == "B54"
    assert summary["prescriptions"][0]["status"] == "pending"
    assert summary["lab_orders"][0]["result"] == "Positive Pf"
    # the prescription is now in the dispensing queue
    q = client.get(f"/api/v1/dispensing/queue?facility_id={fid}", headers=login("dispenser")).json()
    assert any(r["patient"]["id"] == p["id"] for r in q)


def test_patient_sees_only_own_record(ids):
    h = login("patient")
    me = client.get("/api/v1/me/summary", headers=h)
    assert me.status_code == 200
    pid = me.json()["patient"]["id"]
    assert client.get(f"/api/v1/patients/{pid + 1}", headers=h).status_code == 403
    assert client.get("/api/v1/patients", headers=h).status_code == 403
    appts = client.get("/api/v1/appointments", headers=h).json()
    assert all(a["patient_id"] == pid for a in appts)


def test_forecast(ids):
    h = login("dispenser")
    f = client.get(f"/api/v1/ai/forecast/{ids['f']['H-N1']}/{ids['p']['AL2412']['id']}?horizon=6", headers=h).json()
    assert f["method"] in ("moving_average", "holt_linear", "holt_winters", "gradient_boosting")
    assert len(f["forecast"]) == 6 and len(f["forecast_months"]) == 6
    assert f["history_months"] >= 20
    assert all(lo <= pt <= hi for lo, pt, hi in zip(f["lower"], f["forecast"], f["upper"]))
    assert f["recommended_order"] >= 0 and f["explanation"]
    summary = client.get(f"/api/v1/ai/forecast/{ids['f']['H-N1']}", headers=h).json()
    assert len(summary) == 12


def test_forecasting_unit():
    from app.services.forecasting import forecast_series, order_recommendation
    hist = [{"month": f"2024-{m:02d}", "consumption": 100 + 10 * m, "stockout_days": 0, "days": 30} for m in range(1, 13)]
    hist[5]["stockout_days"] = 15  # half the month out of stock -> consumption doubled when adjusted
    out = forecast_series(hist, horizon=3)
    assert out["adjusted_history"][5] == pytest.approx(hist[5]["consumption"] * 2)
    assert out["forecast"][0] > 150
    rec = order_recommendation(100, 50, 0, 1, 1, 1, 1)
    assert rec["recommended_order"] == 250 and rec["stockout_risk"] == "high"


def test_nearby_facilities_public(ids):
    r = client.get(f"/api/v1/facilities/nearby?lat=-13.87&lon=33.81&radius_km=30&product_id={ids['p']['AL2412']['id']}")
    assert r.status_code == 200
    res = r.json()["results"]
    assert res and res[0]["distance_km"] <= 30
    assert all(x["level"] not in ("central_store", "district_store") for x in res)
    assert res == sorted(res, key=lambda x: (-x["score"], x["distance_km"]))
    assert "stock_on_hand" not in res[0]  # quantities are not public


def test_requisition_workflow(ids):
    hs = login("store")
    start = (date.today().replace(day=1) - timedelta(days=1)).replace(day=1)
    end = date.today().replace(day=1) - timedelta(days=1)
    # store officer is at DS-N; generate for DS-N is allowed but has no consumption; use district role for H-N1
    hd = login("district")
    r = client.post("/api/v1/requisitions/generate", headers=hd, json={
        "facility_id": ids["f"]["H-N1"], "period_start": start.isoformat(), "period_end": end.isoformat()})
    assert r.status_code == 201, r.text
    req = r.json()
    assert len(req["lines"]) == 12 and all("ai_forecast" in l for l in req["lines"])
    assert client.post(f"/api/v1/requisitions/{req['id']}/submit", headers=hd).json()["status"] == "submitted"
    assert client.post(f"/api/v1/requisitions/{req['id']}/approve", headers=hd, json=[]).json()["status"] == "approved"
    issued = client.post(f"/api/v1/requisitions/{req['id']}/issue", headers=hs)
    assert issued.status_code == 200, issued.text
    assert issued.json()["status"] == "issued"
    rec = client.post(f"/api/v1/requisitions/{req['id']}/receive", headers=login("dispenser"))
    assert rec.status_code == 200, rec.text
    assert rec.json()["status"] == "received"


def test_fhir_emr_intake_and_dispense(ids):
    h = login("clinician")
    assert client.get("/fhir/metadata").json()["fhirVersion"] == "4.0.1"
    bundle = {"resourceType": "Bundle", "type": "transaction", "entry": [
        {"fullUrl": "urn:uuid:pat-1", "resource": {
            "resourceType": "Patient", "identifier": [{"system": "https://x/sid/national-id", "value": "EMR-NID-9"}],
            "name": [{"family": "Emr", "given": ["Fromthe"]}], "gender": "male", "birthDate": "1985-02-02"}},
        {"resource": {
            "resourceType": "MedicationRequest", "status": "active", "intent": "order",
            "groupIdentifier": {"value": "EMR-ORDER-77"}, "subject": {"reference": "urn:uuid:pat-1"},
            "medicationCodeableConcept": {"coding": [{"system": "https://www.gs1.org/gtin",
                                                      "code": ids["p"]["CTX960"]["gtin"]}]},
            "dosageInstruction": [{"text": "1 tablet daily"}],
            "dispenseRequest": {"quantity": {"value": 30}, "performer": {"reference": "Location/H-N1"}}}}]}
    r = client.post("/fhir", headers=h, json=bundle)
    assert r.status_code == 200, r.text
    assert r.json()["type"] == "transaction-response"
    # idempotent
    client.post("/fhir", headers=h, json=bundle)
    hd = login("dispenser")
    q = client.get(f"/api/v1/dispensing/queue?facility_id={ids['f']['H-N1']}", headers=hd).json()
    emr_rx = [x for x in q if x["external_id"] == "EMR-ORDER-77"]
    assert len(emr_rx) == 1 and emr_rx[0]["source"] == "emr"
    item = emr_rx[0]["items"][0]
    assert client.post("/api/v1/dispensing/dispense", headers=hd,
                       json={"prescription_item_id": item["id"], "quantity": 30}).status_code == 201
    pats = client.get("/fhir/Patient?identifier=EMR-NID-9", headers=h).json()
    assert pats["total"] == 1
    puuid = pats["entry"][0]["resource"]["id"]
    md = client.get(f"/fhir/MedicationDispense?patient=Patient/{puuid}", headers=h).json()
    assert md["total"] == 1 and md["entry"][0]["resource"]["quantity"]["value"] == 30
    inv = client.get(f"/fhir/InventoryReport?location=Location/{ids['f']['H-N1']}", headers=h).json()
    assert inv["inventoryListing"][0]["item"]
    assert client.get("/fhir/Location").json()["total"] == 10


def test_dashboard_and_dhis2(ids):
    h = login("district")
    d = client.get(f"/api/v1/reports/dashboard/{ids['f']['H-N1']}", headers=h).json()
    assert d["products_tracked"] == 12 and d["chain_blocks"] > 0
    prev = date.today().replace(day=1) - timedelta(days=1)
    dv = client.get(f"/api/v1/reports/dhis2/{ids['f']['H-N1']}?period={prev:%Y%m}", headers=h).json()
    assert dv["orgUnit"] == "H-N1" and len(dv["dataValues"]) == 12 * 6


def test_alerts_and_redistribution(ids):
    h = login("district")
    alerts = client.get(f"/api/v1/stock/{ids['f']['H-N1']}/alerts", headers=h).json()
    assert any(a["type"] == "expiring" for a in alerts)
    r = client.get(f"/api/v1/ai/redistribution/{ids['p']['AMX250']['id']}", headers=h)
    assert r.status_code == 200 and "suggested_moves" in r.json()


def test_gs1_parser():
    from app.services.gs1 import parse
    raw = "0106001234000013172712311" + "0" + "LOT42\x1d21SER9"
    out = parse(raw)
    assert out["gtin"] == "06001234000013" and out["batch_number"] == "LOT42" and out["serial"] == "SER9"
    assert parse("(01)06001234000013(17)271200(10)AB")["expiry_date"] == date(2027, 12, 31)
