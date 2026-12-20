"""AI demand forecasting.

For each facility x product series the forecaster:
1. adjusts months with stock-outs for hidden demand,
2. backtests several candidate models on the last months of history,
3. keeps the model with the lowest error (WAPE), and
4. returns the forecast, an 80% interval from backtest residuals, and an order recommendation.

Every number is explainable: the response includes the method, the adjusted history and the error.
"""
from __future__ import annotations

import math
import warnings
from dataclasses import dataclass

import numpy as np

MIN_HISTORY = 3


@dataclass
class ModelResult:
    method: str
    forecast: list[float]
    wape: float | None
    residual_sd: float


# ---------------------------------------------------------------- candidate models
def moving_average(y: np.ndarray, h: int, window: int = 3) -> np.ndarray:
    w = min(window, len(y))
    return np.repeat(y[-w:].mean(), h)


def holt_linear(y: np.ndarray, h: int) -> np.ndarray:
    """Holt's linear trend with a small grid search over smoothing parameters (damped trend)."""
    best, best_sse = None, math.inf
    for alpha in (0.2, 0.4, 0.6, 0.8):
        for beta in (0.05, 0.1, 0.2, 0.3):
            level, trend, sse = y[0], (y[1] - y[0]) if len(y) > 1 else 0.0, 0.0
            for t in range(1, len(y)):
                pred = level + trend
                sse += (y[t] - pred) ** 2
                new_level = alpha * y[t] + (1 - alpha) * (level + trend)
                trend = beta * (new_level - level) + (1 - beta) * trend
                level = new_level
            if sse < best_sse:
                best_sse, best = sse, (level, trend)
    level, trend = best
    phi = 0.9  # damping keeps long horizons from running away
    return np.array([level + trend * sum(phi ** i for i in range(1, k + 1)) for k in range(1, h + 1)])


def holt_winters(y: np.ndarray, h: int) -> np.ndarray:
    from statsmodels.tsa.holtwinters import ExponentialSmoothing
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        model = ExponentialSmoothing(y, trend="add", damped_trend=True, seasonal="add",
                                     seasonal_periods=12, initialization_method="estimated").fit()
    return np.asarray(model.forecast(h))


def gradient_boosting(y: np.ndarray, h: int, start_month: int) -> np.ndarray:
    """Gradient-boosted trees on lag and calendar features, forecast recursively."""
    from sklearn.ensemble import GradientBoostingRegressor

    lags = 3

    def features(series, idx):
        m = (start_month - 1 + idx) % 12
        return [*series[idx - lags: idx], np.mean(series[idx - lags: idx]), math.sin(2 * math.pi * m / 12),
                math.cos(2 * math.pi * m / 12)]

    X = [features(y, i) for i in range(lags, len(y))]
    target = y[lags:]
    model = GradientBoostingRegressor(n_estimators=150, max_depth=2, learning_rate=0.05, random_state=7)
    model.fit(X, target)
    series = list(y)
    out = []
    for _ in range(h):
        nxt = float(model.predict([features(np.array(series), len(series))])[0])
        out.append(nxt)
        series.append(nxt)
    return np.array(out)


def _candidates(n: int) -> list[str]:
    c = ["moving_average", "holt_linear"]
    if n >= 12:
        c.append("gradient_boosting")
    if n >= 24:
        c.append("holt_winters")
    return c


def _run(method: str, y: np.ndarray, h: int, start_month: int) -> np.ndarray:
    if method == "moving_average":
        return moving_average(y, h)
    if method == "holt_linear":
        return holt_linear(y, h)
    if method == "holt_winters":
        return holt_winters(y, h)
    if method == "gradient_boosting":
        return gradient_boosting(y, h, start_month)
    raise ValueError(method)


# ---------------------------------------------------------------- public API
def adjust_for_stockouts(history: list[dict]) -> list[float]:
    """Consumption / days in stock * days in month. Fully stocked-out months use the prior adjusted value."""
    adjusted: list[float] = []
    for row in history:
        days = row.get("days", 30) or 30
        in_stock = days - row.get("stockout_days", 0)
        if in_stock <= 0:
            adjusted.append(adjusted[-1] if adjusted else float(row["consumption"]))
        elif row.get("stockout_days", 0) > 0:
            adjusted.append(row["consumption"] / in_stock * days)
        else:
            adjusted.append(float(row["consumption"]))
    return adjusted


def forecast_series(history: list[dict], horizon: int = 3, backtest: int = 3) -> dict:
    """history: [{month:'YYYY-MM', consumption, stockout_days, days}, ...] oldest first, complete months only."""
    if len(history) < MIN_HISTORY:
        avg = float(np.mean([r["consumption"] for r in history])) if history else 0.0
        return {"method": "insufficient_history", "forecast": [round(avg, 1)] * horizon, "lower": None,
                "upper": None, "wape": None, "history_months": len(history), "adjusted_history": [],
                "candidates": {}}
    y = np.array(adjust_for_stockouts(history), dtype=float)
    start_month = int(history[0]["month"][5:7])
    bt = min(backtest, max(1, len(y) - MIN_HISTORY))
    train, test = y[:-bt], y[-bt:]
    results: dict[str, ModelResult] = {}
    for method in _candidates(len(train)):
        try:
            pred = np.clip(_run(method, train, bt, start_month), 0, None)
            errors = test - pred
            denom = max(np.abs(test).sum(), 1e-9)
            wape = float(np.abs(errors).sum() / denom)
            results[method] = ModelResult(method, [], wape, float(np.std(errors, ddof=0)) or 0.0)
        except Exception:  # a candidate failing must never break forecasting
            continue
    best = min(results.values(), key=lambda r: r.wape)
    final = np.clip(_run(best.method, y, horizon, start_month), 0, None)
    # 80% interval: +/- 1.2816 sd, widening with horizon
    sd = max(best.residual_sd, 0.1 * float(np.mean(y[-3:])))
    lower = [max(0.0, f - 1.2816 * sd * math.sqrt(k + 1)) for k, f in enumerate(final)]
    upper = [f + 1.2816 * sd * math.sqrt(k + 1) for k, f in enumerate(final)]
    return {
        "method": best.method,
        "forecast": [round(float(v), 1) for v in final],
        "lower": [round(v, 1) for v in lower],
        "upper": [round(v, 1) for v in upper],
        "wape": round(best.wape, 3),
        "history_months": len(y),
        "adjusted_history": [round(float(v), 1) for v in y],
        "candidates": {k: round(v.wape, 3) for k, v in results.items()},
    }


def order_recommendation(monthly_demand: float, stock_on_hand: int, stock_on_order: int = 0,
                         lead_time: float = 1.0, review_period: float = 1.0, safety: float = 1.0,
                         min_months: float = 1.0) -> dict:
    max_stock = monthly_demand * (lead_time + review_period + safety)
    order = max(0, math.ceil(max_stock - stock_on_hand - stock_on_order))
    months_of_stock = (stock_on_hand / monthly_demand) if monthly_demand > 0 else None
    reorder_point = monthly_demand * (lead_time + safety)
    if monthly_demand <= 0:
        risk = "none"
    elif stock_on_hand <= 0:
        risk = "stocked_out"
    elif months_of_stock < min_months:
        risk = "high"
    elif stock_on_hand < reorder_point:
        risk = "medium"
    else:
        risk = "low"
    return {"max_stock": round(max_stock, 1), "reorder_point": round(reorder_point, 1),
            "recommended_order": order,
            "months_of_stock": round(months_of_stock, 2) if months_of_stock is not None else None,
            "stockout_risk": risk}
