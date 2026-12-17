"""
api/mandi_forecast.py — Serves trained Prophet/LSTM mandi price forecasts (with MAE/MAPE
vs. naive baseline) when available, or live/historical AGMARKNET trend estimation,
falling back transparently to labeled demo reference series when offline.
"""

import json
import os
import re
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
MODELS_DIR = os.path.join(REPO_ROOT, "models")
HISTORY_CSV = os.path.join(REPO_ROOT, "data", "mandi_history.csv")


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(text or "").lower()).strip("_")


def _find_trained_artifact(crop: str) -> dict:
    if not os.path.isdir(MODELS_DIR):
        return None
    target_slug = _slug(crop)
    candidates = [
        os.path.join(MODELS_DIR, f"mandi_forecast_{target_slug}.json"),
    ]
    if target_slug in {"rice", "paddy"}:
        candidates.append(os.path.join(MODELS_DIR, "mandi_forecast_paddy_dhan_common.json"))
    for fname in sorted(os.listdir(MODELS_DIR)):
        if fname.startswith("mandi_forecast_") and fname.endswith(".json") and target_slug and target_slug in fname:
            candidates.append(os.path.join(MODELS_DIR, fname))

    for p in candidates:
        if os.path.exists(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
    return None


def _build_sell_suggestion(crop: str, forecast_rows: list, latest_price: float, is_estimate: bool, lang: str) -> dict:
    best = max(forecast_rows, key=lambda r: r["yhat"])
    delta = round(best["yhat"] - latest_price, 2)
    pct = round((delta / latest_price) * 100.0, 1) if latest_price > 0 else 0.0
    sign = "+" if delta >= 0 else ""

    if delta > 0:
        msg_en = (
            f"Best Time to Sell (Estimate): Around {best['date']} at ~₹{best['yhat']:.0f}/quintal "
            f"({sign}₹{delta:.0f}, {sign}{pct}% vs latest ₹{latest_price:.0f}). Actual mandi rates vary with arrivals."
        )
        msg_te = (
            f"అమ్మడానికి ఉత్తమ సమయం (అంచనా మాత్రమే): సుమారు {best['date']} నాడు క్వింటాలుకు ~₹{best['yhat']:.0f} "
            f"({sign}₹{delta:.0f}, {sign}{pct}%). వాస్తవ మండి ధరలు మార్కెట్ రాకపై ఆధారపడి ఉంటాయి."
        )
    else:
        msg_en = (
            f"Best Time to Sell (Estimate): Near-term selling around {best['date']} (~₹{best['yhat']:.0f}/quintal) "
            f"is estimated to preserve value as prices are projected flat/soft."
        )
        msg_te = (
            f"అమ్మడానికి ఉత్తమ సమయం (అంచనా మాత్రమే): ధరలు స్థిరంగా/తగ్గుముఖంగా అంచనా వేయబడినందున {best['date']} సమీపంలో (~₹{best['yhat']:.0f}/క్వింటాల్) అమ్మడం మేలు."
        )

    return {
        "best_date": best["date"],
        "estimated_price": round(float(best["yhat"]), 2),
        "latest_price": round(float(latest_price), 2),
        "estimated_delta": delta,
        "estimated_pct": pct,
        "is_estimate": is_estimate,
        "message": msg_te if lang == "te" else msg_en,
    }


def _linear_trend_backtest(dates: list, prices: np.ndarray, horizon: int) -> dict:
    """Fast chronological-split damped trend forecast when >=10 historical CSV points exist without a saved Prophet/LSTM artifact."""
    test_len = max(3, int(round(len(prices) * 0.2)))
    train_y = prices[:-test_len]
    test_y = prices[-test_len:]

    # Naive persistence
    naive_preds = np.concatenate([[train_y[-1]], test_y[:-1]])
    naive_mae = float(np.mean(np.abs(test_y - naive_preds)))
    nz = np.abs(test_y) > 1e-8
    naive_mape = float(np.mean(np.abs((test_y[nz] - naive_preds[nz]) / test_y[nz])) * 100.0) if nz.any() else 0.0

    # Linear regression on train window
    x_tr = np.arange(len(train_y), dtype=np.float64)
    slope, intercept = np.polyfit(x_tr, train_y, 1)
    x_te = np.arange(len(train_y), len(prices), dtype=np.float64)
    model_preds = intercept + slope * x_te
    model_mae = float(np.mean(np.abs(test_y - model_preds)))
    model_mape = float(np.mean(np.abs((test_y[nz] - model_preds[nz]) / test_y[nz])) * 100.0) if nz.any() else 0.0

    # Fit on full history for future horizon
    x_full = np.arange(len(prices), dtype=np.float64)
    s_full, i_full = np.polyfit(x_full, prices, 1)
    resid_std = float(np.std(test_y - model_preds))
    last_dt = datetime.strptime(dates[-1], "%Y-%m-%d")

    fc_rows = []
    for k in range(1, horizon + 1):
        dt = (last_dt + timedelta(days=k)).strftime("%Y-%m-%d")
        yh = max(100.0, float(i_full + s_full * (len(prices) - 1 + k)))
        fc_rows.append({
            "date": dt,
            "yhat": round(yh, 2),
            "yhat_lower": round(max(50.0, yh - 1.64 * resid_std), 2),
            "yhat_upper": round(yh + 1.64 * resid_std, 2),
        })

    return {
        "metrics": {
            "model": {"mae": round(model_mae, 2), "mape_pct": round(model_mape, 2)},
            "naive_baseline": {"mae": round(naive_mae, 2), "mape_pct": round(naive_mape, 2)},
        },
        "forecast": fc_rows,
    }


def get_mandi_forecast(crop: str = "Rice", market: str = "", horizon: int = 14, lang: str = "en") -> dict:
    horizon = max(7, min(30, int(horizon or 14)))
    crop_clean = (crop or "Rice").strip()

    # 1. Serve trained Prophet/LSTM artifact if available
    artifact = _find_trained_artifact(crop_clean)
    if artifact and artifact.get("forecast"):
        fc_rows = artifact["forecast"][:horizon]
        hist_rows = artifact.get("history", [])
        latest_p = hist_rows[-1]["price"] if hist_rows else fc_rows[0]["yhat"]
        sell = _build_sell_suggestion(crop_clean, fc_rows, latest_p, True, lang)
        return {
            "crop": crop_clean,
            "market": artifact.get("market", market or "AGMARKNET"),
            "data_mode": "trained_model",
            "model_type": artifact.get("model_type", "Prophet/LSTM"),
            "source_label": (
                f"శిక్షణ పొందిన {artifact.get('model_type')} మోడల్ ({artifact.get('data_source')})"
                if lang == "te" else
                f"Trained {artifact.get('model_type')} ({artifact.get('data_source')})"
            ),
            "cutoff_date": artifact.get("cutoff_date") or (hist_rows[-1]["date"] if hist_rows else None),
            "metrics_available": True,
            "metrics": artifact.get("metrics"),
            "history": hist_rows,
            "forecast": fc_rows,
            "best_sell_estimate": sell,
        }

    # 2. Check data/mandi_history.csv if >=10 historical dates exist for this crop
    if os.path.exists(HISTORY_CSV):
        try:
            df = pd.read_csv(HISTORY_CSV)
            sub = df[df["commodity"].astype(str).str.lower().str.contains(crop_clean.lower(), regex=False)]
            if not sub.empty:
                sub = sub.copy()
                sub["ds"] = pd.to_datetime(sub["arrival_date"], errors="coerce")
                sub["y"] = pd.to_numeric(sub["modal_price"], errors="coerce")
                daily = sub.dropna(subset=["ds", "y"]).groupby("ds", as_index=False)["y"].mean().sort_values("ds")
                if len(daily) >= 10:
                    dates = daily["ds"].dt.strftime("%Y-%m-%d").tolist()
                    prices = daily["y"].to_numpy(dtype=np.float64)
                    res = _linear_trend_backtest(dates, prices, horizon)
                    hist_rows = [{"date": d, "price": round(float(p), 2)} for d, p in zip(dates[-30:], prices[-30:])]
                    sell = _build_sell_suggestion(crop_clean, res["forecast"], float(prices[-1]), True, lang)
                    return {
                        "crop": crop_clean,
                        "market": market or "AGMARKNET CSV",
                        "data_mode": "historical_csv_baseline",
                        "model_type": "Linear Trend Baseline (run train_mandi_forecast.py for Prophet/LSTM)",
                        "source_label": (
                            "AGMARKNET చారిత్రక CSV (సరళ ధోరణి బేస్‌లైన్)"
                            if lang == "te" else
                            "AGMARKNET Historical CSV (Linear Trend Baseline)"
                        ),
                        "cutoff_date": dates[-1] if dates else None,
                        "metrics_available": True,
                        "metrics": res["metrics"],
                        "history": hist_rows,
                        "forecast": res["forecast"],
                        "best_sell_estimate": sell,
                    }
        except Exception as e:
            print("Error reading mandi_history.csv for forecast:", e)

    # 3. Demo/Reference fallback (clearly marked, zero invented evaluation metrics)
    base_prices = {
        "rice": 2250.0,
        "paddy": 2250.0,
        "wheat": 2350.0,
        "maize": 2050.0,
        "groundnut": 6200.0,
        "cotton": 7000.0,
        "chilli": 15000.0,
        "tomato": 1100.0,
        "potato": 1200.0,
        "chickpea": 5200.0,
        "mustard": 5450.0,
    }
    base = next((v for k, v in base_prices.items() if k in crop_clean.lower()), 2300.0)
    today = datetime.utcnow().date()

    history_rows = []
    for i in range(14, 0, -1):
        d = (today - timedelta(days=i)).strftime("%Y-%m-%d")
        val = round(base * (1.0 + 0.015 * np.sin(i * 0.6)), 2)
        history_rows.append({"date": d, "price": val})

    latest_p = history_rows[-1]["price"]
    forecast_rows = []
    for k in range(1, horizon + 1):
        d = (today + timedelta(days=k)).strftime("%Y-%m-%d")
        yh = round(latest_p * (1.0 + 0.002 * k + 0.012 * np.sin(k * 0.5)), 2)
        forecast_rows.append({
            "date": d,
            "yhat": yh,
            "yhat_lower": round(yh * 0.95, 2),
            "yhat_upper": round(yh * 1.05, 2),
        })

    sell = {
        "is_estimate": True,
        "is_demo": True,
        "message": (
            f"డెమో డేటా మాత్రమే (అంచనా కాదు): {crop_clean} కు నిజమైన చారిత్రక AGMARKNET డేటా లేదు. ముందు collect_mandi_history.py + train_mandi_forecast.py నడపండి."
            if lang == "te" else
            f"DEMO DATA ONLY (not a forecast): No real AGMARKNET price history available for {crop_clean}. Set DATA_GOV_API_KEY and run collect_mandi_history.py + train_mandi_forecast.py."
        ),
    }
    return {
        "crop": crop_clean,
        "market": market or "Demo Reference",
        "data_mode": "demo_fallback",
        "model_type": "DEMO DATA (Not a forecast)",
        "source_label": (
            "డెమో డేటా — ఇది అసలు అంచనా కాదు (collect_mandi_history.py + train_mandi_forecast.py నడపండి)"
            if lang == "te" else
            "DEMO DATA — Not an actual forecast (run collect_mandi_history.py + train_mandi_forecast.py)"
        ),
        "cutoff_date": None,
        "metrics_available": False,
        "metrics": None,
        "history": history_rows,
        "forecast": forecast_rows,
        "best_sell_estimate": sell,
    }
