"""AI services: demand forecasting, order recommendations, nearby facility finder, redistribution."""
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import Facility, ForecastRun, Product, Role, User
from ..security import check_facility_access, get_current_user, require_roles
from ..services import forecasting, geo
from ..services import stock as svc

router = APIRouter(prefix="/api/v1", tags=["ai"])


def compute_forecast(db: Session, facility_id: int, product_id: int, horizon: int = 3, save: bool = True) -> dict:
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(404, "Product not found")
    history = svc.monthly_history(db, facility_id, product_id)
    this_month = svc.month_key(date.today())
    complete = [h for h in history if h["month"] != this_month]
    result = forecasting.forecast_series(complete, horizon=horizon)
    soh = svc.stock_on_hand(db, facility_id, product_id)
    demand = result["forecast"][0] if result["forecast"] else 0.0
    rec = forecasting.order_recommendation(
        demand, soh, 0, settings.default_lead_time_months, settings.default_review_period_months,
        settings.default_safety_months, product.min_months)
    months = []
    if complete:
        y, m = map(int, complete[-1]["month"].split("-"))
        for _ in range(horizon):
            m += 1
            if m > 12:
                y, m = y + 1, 1
            months.append(f"{y:04d}-{m:02d}")
    out = {
        "facility_id": facility_id, "product_id": product_id, "product_name": product.name,
        "unit": product.dispensing_unit, "stock_on_hand": soh, "forecast_months": months, **result, **rec,
        "history": [{"month": h["month"], "consumption": h["consumption"], "stockout_days": h["stockout_days"]}
                    for h in complete],
        "explanation": _explain(result, rec, product),
    }
    if save:
        db.add(ForecastRun(facility_id=facility_id, product_id=product_id, method=result["method"],
                           horizon_months=horizon, mape=result["wape"], result=out))
        db.commit()
    return out


def _explain(result: dict, rec: dict, product: Product) -> str:
    if result["method"] == "insufficient_history":
        return f"Fewer than {forecasting.MIN_HISTORY} months of data, so the forecast is the plain average."
    err = f"{round(result['wape'] * 100)}%" if result["wape"] is not None else "n/a"
    return (f"{result['method'].replace('_', ' ').title()} had the lowest backtest error ({err}) of "
            f"{len(result['candidates'])} models on {result['history_months']} months of stock-out-adjusted "
            f"consumption. Next month: about {result['forecast'][0]} {product.dispensing_unit}. "
            f"Order {rec['recommended_order']} to reach the maximum of {rec['max_stock']}.")


@router.get("/ai/forecast/{facility_id}/{product_id}")
def forecast(facility_id: int, product_id: int, horizon: int = Query(3, ge=1, le=12),
             db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    check_facility_access(user, facility_id)
    return compute_forecast(db, facility_id, product_id, horizon)


@router.get("/ai/forecast/{facility_id}")
def forecast_facility(facility_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Forecast and order recommendation for every product the facility has handled, riskiest first."""
    check_facility_access(user, facility_id)
    pids = {l["product_id"] for l in svc.lot_balances(db, facility_id)}
    rows = []
    for pid in pids:
        f = compute_forecast(db, facility_id, pid, 3, save=False)
        rows.append({k: f[k] for k in ("product_id", "product_name", "unit", "stock_on_hand", "method", "wape",
                                       "forecast", "months_of_stock", "recommended_order", "stockout_risk")})
    rank = {"stocked_out": 0, "high": 1, "medium": 2, "low": 3, "none": 4}
    return sorted(rows, key=lambda r: (rank[r["stockout_risk"]], r["product_name"]))


def _stock_status_at(db: Session, facility: Facility, product: Product) -> tuple[str, int, str]:
    soh = svc.stock_on_hand(db, facility.id, product.id)
    if soh <= 0:
        return "stocked_out", 0, "none"
    hist = [h for h in svc.monthly_history(db, facility.id, product.id) if h["month"] != svc.month_key(date.today())]
    amc = sum(forecasting.adjust_for_stockouts(hist[-3:])) / len(hist[-3:]) if hist else 0
    rec = forecasting.order_recommendation(amc, soh, min_months=product.min_months)
    status = "low" if rec["stockout_risk"] in ("high",) else "in_stock"
    return status, soh, rec["stockout_risk"]


@router.get("/facilities/nearby")
def nearby(lat: float = Query(..., ge=-90, le=90), lon: float = Query(..., ge=-180, le=180),
           product_id: int | None = None, radius_km: float = Query(25, gt=0, le=300), limit: int = 10,
           include_stores: bool = False, db: Session = Depends(get_db)):
    """Find the best nearby facilities. Public so patients can use it from the mobile app.

    With product_id, each facility shows whether the medicine is in stock and ranking favours facilities
    that have it. Stock quantities are not exposed publicly, only a status.
    """
    product = db.get(Product, product_id) if product_id else None
    if product_id and not product:
        raise HTTPException(404, "Product not found")
    lat_min, lat_max, lon_min, lon_max = geo.bounding_box(lat, lon, radius_km)
    q = select(Facility).where(Facility.active.is_(True), Facility.latitude.between(lat_min, lat_max),
                               Facility.longitude.between(lon_min, lon_max))
    results = []
    for f in db.scalars(q):
        if not include_stores and f.level.value.endswith("store"):
            continue
        d = geo.haversine_km(lat, lon, f.latitude, f.longitude)
        if d > radius_km:
            continue
        status, risk = None, None
        if product:
            status, _, risk = _stock_status_at(db, f, product)
        results.append({
            "facility_id": f.id, "code": f.code, "name": f.name, "level": f.level.value, "district": f.district,
            "latitude": f.latitude, "longitude": f.longitude, "phone": f.phone, "opening_hours": f.opening_hours,
            "open_24h": f.open_24h, "distance_km": round(d, 2), "stock_status": status, "stockout_risk": risk,
            "score": geo.score(d, radius_km, f.level.value, status, f.open_24h),
        })
    results.sort(key=lambda r: (-r["score"], r["distance_km"]))
    return {"query": {"lat": lat, "lon": lon, "radius_km": radius_km,
                      "product": product.name if product else None}, "results": results[:limit]}


@router.get("/ai/redistribution/{product_id}")
def redistribution(product_id: int, district: str | None = None, max_km: float = 50,
                   db: Session = Depends(get_db),
                   user: User = Depends(require_roles(Role.district_pharmacist, Role.central_pharmacist))):
    """Suggest moves from overstocked to at-risk facilities within max_km of each other."""
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(404, "Product not found")
    q = select(Facility).where(Facility.active.is_(True), Facility.dispenses.is_(True))
    if district:
        q = q.where(Facility.district == district)
    surplus, shortage = [], []
    for f in db.scalars(q):
        hist = [h for h in svc.monthly_history(db, f.id, product_id) if h["month"] != svc.month_key(date.today())]
        if not hist:
            continue
        amc = sum(forecasting.adjust_for_stockouts(hist[-3:])) / len(hist[-3:])
        if amc <= 0:
            continue
        soh = svc.stock_on_hand(db, f.id, product_id)
        mos = soh / amc
        if mos > product.max_months:
            surplus.append((f, soh - int(product.max_months * amc)))
        elif mos < product.min_months:
            shortage.append((f, int((product.min_months + 1) * amc) - soh))
    moves = []
    for need_f, need in sorted(shortage, key=lambda x: -x[1]):
        for i, (have_f, spare) in enumerate(surplus):
            if spare <= 0 or need <= 0:
                continue
            d = geo.haversine_km(need_f.latitude, need_f.longitude, have_f.latitude, have_f.longitude)
            if d > max_km:
                continue
            qty = min(spare, need)
            moves.append({"from_facility": have_f.name, "from_facility_id": have_f.id, "to_facility": need_f.name,
                          "to_facility_id": need_f.id, "quantity": qty, "distance_km": round(d, 1)})
            surplus[i] = (have_f, spare - qty)
            need -= qty
    return {"product": product.name, "suggested_moves": moves}
