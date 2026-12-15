"""
collect_mandi_history.py — Collect historical AGMARKNET mandi price records
from data.gov.in (using DATA_GOV_API_KEY in .env) or import a downloaded AGMARKNET CSV,
deduplicate by (date, state, market, commodity), and store in data/mandi_history.csv.

Usage:
    python collect_mandi_history.py --commodity "Paddy(Dhan)(Common)" --state "Andhra Pradesh" --limit 500
    python collect_mandi_history.py --import_csv path/to/agmarknet_download.csv
"""

import argparse
import os
import sys

import pandas as pd
import requests
from dotenv import load_dotenv

REPO_ROOT = os.path.abspath(os.path.dirname(__file__))
load_dotenv(os.path.join(REPO_ROOT, ".env"))

DEFAULT_OUT_CSV = os.path.join(REPO_ROOT, "data", "mandi_history.csv")
AGMARKNET_RESOURCE_URL = "https://api.data.gov.in/resource/9ef84268-d588-465a-a308-a864a43d0070"

STANDARD_COLS = [
    "arrival_date",
    "state",
    "district",
    "market",
    "commodity",
    "variety",
    "min_price",
    "max_price",
    "modal_price",
    "source",
]


def _normalize_records(df: pd.DataFrame, source_label: str) -> pd.DataFrame:
    col_map = {c.lower().strip().replace(" ", "_"): c for c in df.columns}

    def _pick(*candidates):
        for cand in candidates:
            if cand in col_map:
                return df[col_map[cand]]
        return ""

    out = pd.DataFrame()
    raw_dates = _pick("arrival_date", "price_date", "date", "reported_date")
    out["arrival_date"] = pd.to_datetime(raw_dates, dayfirst=True, errors="coerce").dt.strftime("%Y-%m-%d")
    out["state"] = _pick("state").astype(str).str.strip()
    out["district"] = _pick("district").astype(str).str.strip()
    out["market"] = _pick("market", "market_name", "market_center").astype(str).str.strip()
    out["commodity"] = _pick("commodity").astype(str).str.strip()
    out["variety"] = _pick("variety").astype(str).str.strip()
    out["min_price"] = pd.to_numeric(_pick("min_price", "min_rs_quintal"), errors="coerce")
    out["max_price"] = pd.to_numeric(_pick("max_price", "max_rs_quintal"), errors="coerce")
    out["modal_price"] = pd.to_numeric(_pick("modal_price", "modal_rs_quintal"), errors="coerce")
    out["source"] = source_label

    out = out.dropna(subset=["arrival_date", "modal_price"])
    out = out[out["modal_price"] > 0]
    return out[STANDARD_COLS]


def fetch_from_data_gov(commodity: str, state: str = "", limit: int = 500) -> pd.DataFrame:
    api_key = os.environ.get("FREE_DATA_GOV_API_KEY") or os.environ.get("DATA_GOV_API_KEY")
    if not api_key:
        raise RuntimeError(
            "DATA_GOV_API_KEY (or FREE_DATA_GOV_API_KEY) is not set in .env. "
            "Set it or use --import_csv with an official AGMARKNET CSV download."
        )

    all_records = []
    offset = 0
    page_size = min(100, limit)
    while len(all_records) < limit:
        params = {
            "api-key": api_key,
            "format": "json",
            "limit": page_size,
            "offset": offset,
        }
        if commodity:
            params["filters[commodity]"] = commodity
        if state:
            params["filters[state]"] = state

        resp = requests.get(AGMARKNET_RESOURCE_URL, params=params, timeout=20)
        resp.raise_for_status()
        payload = resp.json()
        batch = payload.get("records", []) if isinstance(payload, dict) else []
        if not batch:
            break
        all_records.extend(batch)
        if len(batch) < page_size:
            break
        offset += page_size

    if not all_records:
        return pd.DataFrame(columns=STANDARD_COLS)
    return _normalize_records(pd.DataFrame(all_records), "AGMARKNET / data.gov.in")


def merge_and_save(new_df: pd.DataFrame, out_csv: str = DEFAULT_OUT_CSV) -> int:
    os.makedirs(os.path.dirname(out_csv), exist_ok=True)
    if os.path.exists(out_csv):
        existing = pd.read_csv(out_csv)
        combined = pd.concat([existing, new_df], ignore_index=True)
    else:
        combined = new_df.copy()

    combined = combined.drop_duplicates(subset=["arrival_date", "state", "market", "commodity", "variety"], keep="last")
    combined = combined.sort_values(["arrival_date", "commodity", "market"]).reset_index(drop=True)
    combined.to_csv(out_csv, index=False)
    return len(combined)


def main():
    parser = argparse.ArgumentParser(description="Collect or import historical AGMARKNET mandi prices.")
    parser.add_argument("--commodity", default="", help="AGMARKNET commodity filter, e.g. 'Paddy(Dhan)(Common)' or 'Tomato'.")
    parser.add_argument("--state", default="", help="State filter, e.g. 'Andhra Pradesh'.")
    parser.add_argument("--limit", type=int, default=500, help="Max API records to fetch.")
    parser.add_argument("--import_csv", default=None, help="Import a downloaded AGMARKNET CSV instead of API.")
    parser.add_argument("--out_csv", default=DEFAULT_OUT_CSV, help="Output CSV path.")
    args = parser.parse_args()

    if args.import_csv:
        raw_df = pd.read_csv(args.import_csv)
        norm_df = _normalize_records(raw_df, f"AGMARKNET CSV ({os.path.basename(args.import_csv)})")
    else:
        norm_df = fetch_from_data_gov(args.commodity, args.state, args.limit)

    if norm_df.empty:
        print("No valid records collected.")
        sys.exit(1)

    total = merge_and_save(norm_df, args.out_csv)
    print(f"Saved {len(norm_df)} new/updated rows. Total rows in {args.out_csv}: {total}")


if __name__ == "__main__":
    main()
