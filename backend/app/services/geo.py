"""Nearby facility detection: distance, live stock and stock-out risk combined into one score."""
import math

EARTH_RADIUS_KM = 6371.0088

LEVEL_WEIGHT = {
    "hospital": 1.0, "health_centre": 0.9, "pharmacy": 0.9, "health_post": 0.7,
    "district_store": 0.3, "regional_store": 0.2, "central_store": 0.1,
}


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def bounding_box(lat: float, lon: float, radius_km: float) -> tuple[float, float, float, float]:
    dlat = radius_km / 111.32
    dlon = radius_km / (111.32 * max(math.cos(math.radians(lat)), 1e-6))
    return lat - dlat, lat + dlat, lon - dlon, lon + dlon


def score(distance_km: float, radius_km: float, level: str, stock_status: str | None, open_24h: bool) -> float:
    """0-100. Distance dominates; stock availability and facility type adjust the ranking."""
    proximity = max(0.0, 1 - distance_km / radius_km)  # 1 next door, 0 at the radius edge
    stock_factor = {"in_stock": 1.0, "low": 0.6, "stocked_out": 0.0, None: 0.8}.get(stock_status, 0.8)
    level_factor = LEVEL_WEIGHT.get(level, 0.5)
    hours_factor = 1.0 if open_24h else 0.9
    return round(100 * (0.55 * proximity + 0.30 * stock_factor + 0.15 * level_factor) * hours_factor, 1)
