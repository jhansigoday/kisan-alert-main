"""
train_mandi_forecast.py — Train Prophet or PyTorch LSTM on historical AGMARKNET prices,
evaluate against a naive persistence baseline on a chronological time-based split (MAE/MAPE),
and export forecast + metrics JSON for the Flask API and dashboard chart.

Usage:
    python train_mandi_forecast.py --csv_path data/mandi_history.csv --commodity "Paddy(Dhan)(Common)" --model prophet --horizon 14
    python train_mandi_forecast.py --csv_path data/mandi_history.csv --commodity "Tomato" --model lstm --horizon 30
"""

import argparse
import json
import os
import re
from datetime import timedelta

import numpy as np
import pandas as pd

REPO_ROOT = os.path.abspath(os.path.dirname(__file__))
DEFAULT_CSV = os.path.join(REPO_ROOT, "data", "mandi_history.csv")
MODELS_DIR = os.path.join(REPO_ROOT, "models")


def compute_forecast_metrics(y_true: np.ndarray, y_pred: np.ndarray) -> dict:
    y_true = np.asarray(y_true, dtype=np.float64)
    y_pred = np.asarray(y_pred, dtype=np.float64)
    mae = float(np.mean(np.abs(y_true - y_pred)))
    nonzero = np.abs(y_true) > 1e-8
    mape = float(np.mean(np.abs((y_true[nonzero] - y_pred[nonzero]) / y_true[nonzero])) * 100.0) if nonzero.any() else 0.0
    return {"mae": round(mae, 2), "mape_pct": round(mape, 2)}


def naive_persistence_forecast(train_y: np.ndarray, test_y: np.ndarray) -> np.ndarray:
    """One-step-ahead naive persistence baseline: y_hat[t] = y[t-1]."""
    preds = []
    prev = float(train_y[-1])
    for actual in test_y:
        preds.append(prev)
        prev = float(actual)
    return np.asarray(preds, dtype=np.float64)


def run_prophet(train_df: pd.DataFrame, test_len: int, horizon: int) -> tuple:
    from prophet import Prophet

    m = Prophet(daily_seasonality=False, weekly_seasonality=True, yearly_seasonality="auto")
    m.fit(train_df[["ds", "y"]])

    future_eval = m.make_future_dataframe(periods=test_len, freq="D")
    eval_fc = m.predict(future_eval)
    test_preds = eval_fc["yhat"].iloc[-test_len:].to_numpy(dtype=np.float64)

    # Re-fit on full series for future horizon forecast
    return test_preds, m


def fit_prophet_full(full_df: pd.DataFrame, horizon: int) -> pd.DataFrame:
    from prophet import Prophet

    m = Prophet(daily_seasonality=False, weekly_seasonality=True, yearly_seasonality="auto")
    m.fit(full_df[["ds", "y"]])
    future = m.make_future_dataframe(periods=horizon, freq="D")
    fc = m.predict(future).iloc[-horizon:][["ds", "yhat", "yhat_lower", "yhat_upper"]].copy()
    return fc


def run_lstm_series(series: np.ndarray, test_len: int, horizon: int, lookback: int = 7, epochs: int = 80) -> tuple:
    import torch
    import torch.nn as nn

    torch.manual_seed(42)
    train_s = series[:-test_len]
    mean_v = float(train_s.mean())
    std_v = float(train_s.std()) or 1.0

    def _build_windows(arr):
        norm = (arr - mean_v) / std_v
        xs, ys = [], []
        for i in range(lookback, len(norm)):
            xs.append(norm[i - lookback : i])
            ys.append(norm[i])
        return np.asarray(xs, dtype=np.float32), np.asarray(ys, dtype=np.float32)

    class PriceLSTM(nn.Module):
        def __init__(self):
            super().__init__()
            self.lstm = nn.LSTM(1, 32, batch_first=True)
            self.fc = nn.Linear(32, 1)

        def forward(self, x):
            out, _ = self.lstm(x)
            return self.fc(out[:, -1, :]).squeeze(-1)

    def _fit_and_predict_next(train_arr, steps):
        x_np, y_np = _build_windows(train_arr)
        if len(x_np) == 0:
            raise RuntimeError("Insufficient training rows for LSTM lookback window.")
        x_t = torch.from_numpy(x_np).unsqueeze(-1)
        y_t = torch.from_numpy(y_np)
        net = PriceLSTM()
        opt = torch.optim.Adam(net.parameters(), lr=0.01)
        loss_fn = nn.MSELoss()
        net.train()
        for _ in range(epochs):
            opt.zero_grad()
            pred = net(x_t)
            loss = loss_fn(pred, y_t)
            loss.backward()
            opt.step()

        net.eval()
        window = list((train_arr[-lookback:] - mean_v) / std_v)
        preds = []
        with torch.no_grad():
            for _ in range(steps):
                inp = torch.tensor(window[-lookback:], dtype=torch.float32).view(1, lookback, 1)
                nxt = float(net(inp).item())
                window.append(nxt)
                preds.append(nxt * std_v + mean_v)
        return np.asarray(preds, dtype=np.float64)

    test_preds = _fit_and_predict_next(train_s, test_len)
    future_preds = _fit_and_predict_next(series, horizon)
    resid_std = float(np.std(series[-test_len:] - test_preds)) if test_len > 0 else float(std_v * 0.05)
    return test_preds, future_preds, resid_std


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(text or "").lower()).strip("_")


def main():
    parser = argparse.ArgumentParser(description="Train Prophet or LSTM mandi price forecaster and compare vs naive baseline.")
    parser.add_argument("--csv_path", default=DEFAULT_CSV, help="Historical AGMARKNET CSV path.")
    parser.add_argument("--commodity", required=True, help="Commodity name to filter (case-insensitive substring).")
    parser.add_argument("--market", default="", help="Optional market name filter.")
    parser.add_argument("--model", choices=["prophet", "lstm"], default="prophet", help="Forecasting architecture.")
    parser.add_argument("--horizon", type=int, default=14, help="Forecast horizon in days (7-30).")
    parser.add_argument("--test_ratio", type=float, default=0.2, help="Chronological hold-out fraction.")
    parser.add_argument("--output_dir", default=MODELS_DIR, help="Output directory for saved forecast artifact.")
    args = parser.parse_args()

    horizon = max(7, min(30, args.horizon))
    if not os.path.exists(args.csv_path):
        raise FileNotFoundError(f"Historical CSV not found: {args.csv_path}. Run collect_mandi_history.py first.")

    df = pd.read_csv(args.csv_path)
    df = df[df["commodity"].astype(str).str.lower().str.contains(args.commodity.lower(), regex=False)]
    if args.market:
        df = df[df["market"].astype(str).str.lower().str.contains(args.market.lower(), regex=False)]
    if df.empty:
        raise RuntimeError(f"No rows matched commodity='{args.commodity}', market='{args.market}' in {args.csv_path}")

    df["ds"] = pd.to_datetime(df["arrival_date"], errors="coerce")
    df["y"] = pd.to_numeric(df["modal_price"], errors="coerce")
    df = df.dropna(subset=["ds", "y"])

    daily = df.groupby("ds", as_index=False)["y"].mean().sort_values("ds").reset_index(drop=True)
    # Reindex to continuous daily frequency via forward-fill for time-series modeling
    full_idx = pd.date_range(daily["ds"].min(), daily["ds"].max(), freq="D")
    daily = daily.set_index("ds").reindex(full_idx).ffill().reset_index().rename(columns={"index": "ds"})

    if len(daily) < 15:
        raise RuntimeError(f"Need at least 15 daily observations for time-based split + forecasting; found {len(daily)}.")

    test_len = max(3, int(round(len(daily) * args.test_ratio)))
    train_df = daily.iloc[:-test_len].copy()
    test_df = daily.iloc[-test_len:].copy()

    y_test = test_df["y"].to_numpy(dtype=np.float64)
    naive_preds = naive_persistence_forecast(train_df["y"].to_numpy(dtype=np.float64), y_test)
    naive_metrics = compute_forecast_metrics(y_test, naive_preds)

    if args.model == "prophet":
        test_preds, _ = run_prophet(train_df, test_len, horizon)
        fc_df = fit_prophet_full(daily, horizon)
        forecast_rows = [
            {
                "date": row["ds"].strftime("%Y-%m-%d"),
                "yhat": round(float(row["yhat"]), 2),
                "yhat_lower": round(float(row["yhat_lower"]), 2),
                "yhat_upper": round(float(row["yhat_upper"]), 2),
            }
            for _, row in fc_df.iterrows()
        ]
    else:
        test_preds, future_preds, resid_std = run_lstm_series(daily["y"].to_numpy(dtype=np.float64), test_len, horizon)
        last_date = daily["ds"].max()
        forecast_rows = []
        for step in range(1, horizon + 1):
            d_str = (last_date + timedelta(days=step)).strftime("%Y-%m-%d")
            yh = float(future_preds[step - 1])
            forecast_rows.append({
                "date": d_str,
                "yhat": round(yh, 2),
                "yhat_lower": round(max(0.0, yh - 1.64 * resid_std), 2),
                "yhat_upper": round(yh + 1.64 * resid_std, 2),
            })

    model_metrics = compute_forecast_metrics(y_test, test_preds)

    best_row = max(forecast_rows, key=lambda r: r["yhat"])
    latest_actual = float(daily["y"].iloc[-1])
    gain = round(best_row["yhat"] - latest_actual, 2)

    artifact = {
        "commodity": args.commodity,
        "market": args.market or "All Markets",
        "model_type": "Prophet" if args.model == "prophet" else "LSTM (PyTorch)",
        "data_source": os.path.relpath(args.csv_path, REPO_ROOT),
        "train_rows": len(train_df),
        "test_rows": len(test_df),
        "split_method": "chronological_holdout",
        "horizon_days": horizon,
        "metrics": {
            "model": model_metrics,
            "naive_baseline": naive_metrics,
        },
        "history": [
            {"date": r["ds"].strftime("%Y-%m-%d"), "price": round(float(r["y"]), 2)}
            for _, r in daily.tail(60).iterrows()
        ],
        "forecast": forecast_rows,
        "best_sell_estimate": {
            "date": best_row["date"],
            "estimated_price": best_row["yhat"],
            "latest_price": round(latest_actual, 2),
            "estimated_delta": gain,
            "is_estimate": True,
        },
    }

    os.makedirs(args.output_dir, exist_ok=True)
    out_path = os.path.join(args.output_dir, f"mandi_forecast_{_slug(args.commodity)}.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(artifact, f, indent=2)

    print(f"=== Mandi Forecast Backtest ({artifact['model_type']} on {args.commodity}) ===")
    print(f"Split: {len(train_df)} train days -> {len(test_df)} unseen test days")
    print(f"Model         | MAE: {model_metrics['mae']:.2f} | MAPE: {model_metrics['mape_pct']:.2f}%")
    print(f"Naive Baseline| MAE: {naive_metrics['mae']:.2f} | MAPE: {naive_metrics['mape_pct']:.2f}%")
    print(f"Best Time to Sell (Estimate): {best_row['date']} @ ₹{best_row['yhat']}/qtl (vs latest ₹{latest_actual:.2f})")
    print(f"Saved forecast artifact: {out_path}")


if __name__ == "__main__":
    main()
