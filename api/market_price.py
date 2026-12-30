"""
market_price.py — Official AGMARKNET (data.gov.in) mandi price integration with
SQLite historical persistence, strict fallback chain (Live -> Cached -> Unavailable,
with Demo only under DEMO_MODE=true), pagination, rate-limit backoff, and field-name
normalization.
"""

from __future__ import annotations

import csv
import logging
import math
import os
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import socket
import requests
import urllib3.util.connection as urllib3_cn

import storage

logger = logging.getLogger(__name__)

AGMARKNET_RESOURCE_URL = "https://api.data.gov.in/resource/9ef84268-d588-465a-a308-a864a43d0070"

_COMMODITY_API_CANDIDATES: Dict[str, List[str]] = {
    "rice": ["Paddy(Common)", "Paddy(Dhan)(Common)", "Rice", "Paddy(Dhan)(Basmati)"],
    "paddy": ["Paddy(Common)", "Paddy(Dhan)(Common)", "Rice"],
    "wheat": ["Wheat"],
    "maize": ["Maize"],
    "corn": ["Maize"],
    "groundnut": ["Groundnut"],
    "cotton": ["Cotton"],
    "chilli": ["Chilly", "Dry Chillies", "Green Chilli"],
    "tomato": ["Tomato"],
    "potato": ["Potato"],
    "chickpea": ["Bengal Gram(Gram)(Whole)", "Bengal Gram Dal(Chana Dal)", "Gram"],
    "mustard": ["Mustard"],
}

_INDIAN_STATES = (
    "Andhra Pradesh", "Arunachal Pradesh", "Assam", "Bihar", "Chhattisgarh",
    "Goa", "Gujarat", "Haryana", "Himachal Pradesh", "Jharkhand", "Karnataka",
    "Kerala", "Madhya Pradesh", "Maharashtra", "Manipur", "Meghalaya", "Mizoram",
    "Nagaland", "Odisha", "Punjab", "Rajasthan", "Sikkim", "Tamil Nadu", "Telangana",
    "Tripura", "Uttar Pradesh", "Uttarakhand", "West Bengal",
)

_AP_DISTRICTS_AND_HUBS = {
    "alluri sitharama raju", "anakapalli", "anantapur", "annamayya", "bapatla",
    "chittoor", "dr. b.r. ambedkar konaseema", "east godavari", "eluru", "guntur",
    "kakinada", "krishna", "kurnool", "nandyal", "ntr", "palnadu",
    "parvathipuram manyam", "prakasam", "sps nellore", "nellore", "sri sathya sai",
    "srikakulam", "tirupati", "visakhapatnam", "vizianagaram", "west godavari",
    "ysr kadapa", "kadapa", "kavali", "vijayawada", "ongole", "rajahmundry",
    "adoni", "tenali", "narasaraopet", "madanapalle", "hindupur",
}

_MARKET_TO_DISTRICT = {
    "vijayawada": "Krishna",
    "kavali": "Nellore",
    "anakapalle": "Anakapalli",
    "tenali": "Guntur",
    "rajahmundry": "East Godavari",
}

# Used strictly when DEMO_MODE=true and neither live API nor SQLite cache has data.
_DEMO_PRICES: Dict[str, Dict[str, float]] = {
    "rice": {"min": 2100.0, "max": 2400.0, "modal": 2300.0},
    "wheat": {"min": 2200.0, "max": 2500.0, "modal": 2350.0},
    "maize": {"min": 1950.0, "max": 2200.0, "modal": 2050.0},
    "groundnut": {"min": 6000.0, "max": 6600.0, "modal": 6300.0},
    "cotton": {"min": 6800.0, "max": 7300.0, "modal": 7000.0},
    "chilli": {"min": 14000.0, "max": 16500.0, "modal": 15000.0},
    "tomato": {"min": 850.0, "max": 1100.0, "modal": 1000.0},
    "potato": {"min": 1100.0, "max": 1300.0, "modal": 1200.0},
    "chickpea": {"min": 5000.0, "max": 5600.0, "modal": 5300.0},
    "mustard": {"min": 5200.0, "max": 5700.0, "modal": 5450.0},
}


def is_demo_mode() -> bool:
    """Demo data is allowed ONLY when DEMO_MODE=true."""
    return os.environ.get("DEMO_MODE", "false").strip().lower() in ("1", "true", "yes")


def _get_api_key() -> str:
    return (
        os.environ.get("FREE_DATA_GOV_API_KEY")
        or os.environ.get("DATA_GOV_API_KEY")
        or ""
    ).strip()


def _location_terms(location: str) -> set:
    return {
        part.strip().lower()
        for part in str(location or "").replace(";", ",").split(",")
        if len(part.strip()) >= 3
    }


def _state_from_location(location: str, district: str = "") -> str:
    normalized = f"{location or ''} {district or ''}".lower()
    matched = next((s for s in _INDIAN_STATES if s.lower() in normalized), "")
    if matched:
        return matched
    if any(hub in normalized for hub in _AP_DISTRICTS_AND_HUBS):
        return "Andhra Pradesh"
    # Default regional coverage to Andhra Pradesh when no external state is given.
    return "Andhra Pradesh"


def _extract_district(location: str = "", district: str = "", market: str = "") -> str:
    if district and district.strip().lower() not in ("all", "all markets"):
        cand = district.strip()
        return _MARKET_TO_DISTRICT.get(cand.lower(), cand)
    if market and market.strip().lower() not in ("all", "all markets"):
        cand = market.strip()
        return _MARKET_TO_DISTRICT.get(cand.lower(), cand)
    parts = [p.strip() for p in str(location or "").replace(";", ",").split(",") if p.strip()]
    for part in parts:
        p_low = part.lower()
        if any(s.lower() == p_low for s in _INDIAN_STATES):
            continue
        if p_low == "india":
            continue
        clean = re.sub(r"\b(urban|rural|mandal|district)\b", "", part, flags=re.IGNORECASE).strip()
        if clean:
            return _MARKET_TO_DISTRICT.get(clean.lower(), clean)
    return ""


def _canon_key(key: Any) -> str:
    """Normalize data.gov.in field names (handles spaces, underscores, _x0020_, case)."""
    s = str(key or "").replace("_x0020_", "").replace("x0020", "")
    return re.sub(r"[^a-z0-9]+", "", s.lower())


def _normalize_date(raw_date: Any) -> str:
    text = str(raw_date or "").strip()
    if not text:
        return ""
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d", "%d %b %Y", "%d-%b-%Y"):
        try:
            return datetime.strptime(text[:11].strip(), fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return text[:10] if re.match(r"^\d{4}-\d{2}-\d{2}", text) else ""


def normalize_agmarknet_record(
    record: Dict[str, Any],
    require_valid_date: bool = False,
) -> Optional[Dict[str, Any]]:
    """Normalize and validate varying data.gov.in / AGMARKNET JSON or CSV field names."""
    if not isinstance(record, dict):
        return None
    canon_map = {_canon_key(k): v for k, v in record.items()}

    def _pick(*names: str, default: Any = "") -> Any:
        for name in names:
            ck = _canon_key(name)
            if ck in canon_map and canon_map[ck] not in (None, ""):
                return canon_map[ck]
        return default

    def _to_float(val: Any) -> Optional[float]:
        if val in (None, "", "NA", "N/A", "-"):
            return None
        try:
            cleaned = str(val).replace(",", "").strip()
            v = float(cleaned)
            return v if (math.isfinite(v) and v > 0) else None
        except (TypeError, ValueError):
            return None

    modal = _to_float(_pick("modal_price", "modal_x0020_price", "modal_rs_quintal", "modalprice"))
    if modal is None:
        return None
    min_p = _to_float(_pick("min_price", "min_x0020_price", "min_rs_quintal", "minprice"))
    max_p = _to_float(_pick("max_price", "max_x0020_price", "max_rs_quintal", "maxprice"))
    if min_p is not None and max_p is not None and min_p > max_p:
        min_p, max_p = max_p, min_p

    state = str(_pick("state", "state_name", default="")).strip()
    district = str(_pick("district", "district_name", default="")).strip()
    market = str(_pick("market", "market_name", "market_center", "mandi", default="")).strip()
    commodity = str(_pick("commodity", "commodity_name", default="")).strip()
    variety = str(_pick("variety", "grade", default="")).strip()
    raw_date = _pick("arrival_date", "price_date", "reported_date", "date", default="")
    parsed_date = _normalize_date(raw_date)
    if require_valid_date:
        if not parsed_date or not commodity or not market:
            return None
        try:
            dt_obj = datetime.strptime(parsed_date, "%Y-%m-%d").date()
            if dt_obj > (datetime.now(timezone.utc).date() + timedelta(days=1)):
                return None
        except ValueError:
            return None

    arrival_date = parsed_date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    market = market or "Reported mandi"

    return {
        "market": market,
        "district": district,
        "state": state,
        "commodity": commodity,
        "variety": variety,
        "min_price": min_p,
        "max_price": max_p,
        "modal_price": modal,
        "price": modal,
        "arrival_date": arrival_date,
        "reported_date": arrival_date,
        "source": "data.gov.in / AGMARKNET",
        "distance_km": None,
    }


def _request_with_retry(
    params: Dict[str, Any],
    timeout: int = 8,
    max_retries: int = 2,
) -> Tuple[Optional[Dict[str, Any]], str]:
    """Perform GET request against data.gov.in with IPv4, browser headers, HTTP status/body logging, and rate-limit handling."""
    last_err = ""
    headers = {
        "User-Agent": "Mozilla/5.0",
        "Accept": "application/json",
    }
    for attempt in range(max_retries + 1):
        try:
            orig_gai = getattr(urllib3_cn, "allowed_gai_family", None)
            if orig_gai is not None:
                urllib3_cn.allowed_gai_family = lambda: socket.AF_INET
            try:
                resp = requests.get(AGMARKNET_RESOURCE_URL, params=params, headers=headers, timeout=timeout)
            finally:
                if orig_gai is not None:
                    urllib3_cn.allowed_gai_family = orig_gai
            status = getattr(resp, "status_code", 0)
            body_preview = str(getattr(resp, "text", "") or "")[:500]
            if status == 429 or 500 <= status < 600:
                last_err = f"HTTP {status} from data.gov.in"
                logger.warning(
                    "data.gov.in rate-limited/server error (status=%s, attempt=%s, params=%s): %s",
                    status,
                    attempt + 1,
                    {k: v for k, v in params.items() if k != "api-key"},
                    body_preview,
                )
                if attempt < max_retries:
                    retry_after = getattr(resp, "headers", {}).get("Retry-After")
                    try:
                        delay = min(float(retry_after), 2.0) if retry_after else min(0.4 * (2 ** attempt), 1.6)
                    except (TypeError, ValueError):
                        delay = 0.4 * (2 ** attempt)
                    time.sleep(delay)
                    continue
                return None, last_err

            if status >= 400:
                last_err = f"HTTP {status} from data.gov.in"
                logger.warning(
                    "data.gov.in client/HTTP error (status=%s, params=%s): %s",
                    status,
                    {k: v for k, v in params.items() if k != "api-key"},
                    body_preview,
                )
                return None, last_err

            resp.raise_for_status()
            payload = resp.json()
            if not isinstance(payload, dict):
                logger.warning("data.gov.in returned unexpected non-dict payload: %s", body_preview)
                return None, "Unexpected JSON structure from data.gov.in"
            if payload.get("status") == "error" or payload.get("error"):
                logger.warning("data.gov.in API error payload: %s", body_preview)
                return None, str(payload.get("message") or payload.get("error") or "API error")
            return payload, ""
        except requests.Timeout as exc:
            last_err = "Official mandi API request timed out"
            logger.warning("data.gov.in timeout (attempt=%s): %s", attempt + 1, exc)
            if attempt < max_retries:
                time.sleep(0.25 * (attempt + 1))
                continue
            return None, last_err
        except (requests.RequestException, ValueError, TypeError) as exc:
            last_err = f"Official mandi API request failed: {exc}"
            logger.warning("data.gov.in request error (attempt=%s): %s", attempt + 1, exc)
            if attempt < max_retries and isinstance(exc, requests.ConnectionError):
                time.sleep(0.25 * (attempt + 1))
                continue
            return None, last_err
    return None, last_err


def fetch_agmarknet_paginated(
    api_key: str,
    commodity: str = "",
    state: str = "Andhra Pradesh",
    district: str = "",
    page_size: int = 50,
    max_pages: int = 4,
    timeout: int = 8,
) -> Tuple[List[Dict[str, Any]], str]:
    """Fetch paginated records from data.gov.in, returning normalized records and any error note."""
    all_rows: List[Dict[str, Any]] = []
    offset = 0
    last_err = ""

    for page_idx in range(max_pages):
        params: Dict[str, Any] = {
            "api-key": api_key,
            "format": "json",
            "limit": page_size,
            "offset": offset,
        }
        if state:
            params["filters[state]"] = state
        if commodity and commodity.lower() not in ("all", "all commodities"):
            params["filters[commodity]"] = commodity
        if district:
            params["filters[district]"] = district

        payload, err = _request_with_retry(params, timeout=timeout)
        if err:
            last_err = err
            break

        batch = payload.get("records", []) if payload else []
        if not isinstance(batch, list) or not batch:
            break

        for raw_rec in batch:
            norm = normalize_agmarknet_record(raw_rec)
            if not norm:
                continue
            if state and norm.get("state") and state.lower() not in str(norm["state"]).lower():
                continue
            all_rows.append(norm)

        total_reported = payload.get("total")
        offset += len(batch)
        if len(batch) < page_size:
            break
        if total_reported is not None:
            try:
                if offset >= int(total_reported):
                    break
            except (TypeError, ValueError):
                pass
        if page_idx + 1 < max_pages:
            time.sleep(0.15)

    return all_rows, last_err


def _rank_markets(
    records: List[Dict[str, Any]],
    location_terms: set,
    district: str,
    market: str,
    crop: str = "",
) -> List[Dict[str, Any]]:
    d_low = district.lower().strip()
    m_low = market.lower().strip()
    c_low = crop.lower().strip()

    def _score(rec: Dict[str, Any]) -> Tuple[int, str]:
        rec_dist = str(rec.get("district") or "").lower()
        rec_mkt = str(rec.get("market") or "").lower()
        rec_state = str(rec.get("state") or "").lower()
        rec_comm = str(rec.get("commodity") or "").lower()
        score = 0
        if c_low in {"rice", "paddy"} and "paddy" in rec_comm:
            score += 15
        if m_low and m_low in rec_mkt:
            score += 10
        if d_low and (d_low in rec_dist or d_low in rec_mkt):
            score += 5
        score += sum(
            term in rec_state or term in rec_dist or term in rec_mkt
            for term in location_terms
        )
        return (-score, rec_mkt)

    return sorted(records, key=_score)


def _commodity_candidates_for(crop: str) -> List[str]:
    clean = str(crop or "").strip().lower()
    if not clean or clean in ("all", "all commodities"):
        return [""]
    if clean in _COMMODITY_API_CANDIDATES:
        return _COMMODITY_API_CANDIDATES[clean]
    for k, cands in _COMMODITY_API_CANDIDATES.items():
        if k in clean:
            return cands
    return [crop.strip().title()]


def _format_cached_date(ts: str) -> str:
    if not ts:
        return "unknown date"
    return str(ts)[:10]


def _is_recent_fetch(ts: str, max_age_seconds: int = 3 * 3600) -> bool:
    if not ts or "T" not in str(ts):
        return False
    try:
        parsed = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - parsed).total_seconds() < max_age_seconds
    except ValueError:
        return False


_BULK_PREFETCH_TS: Dict[str, float] = {}


def prefetch_state_mandi(
    state: str = "Andhra Pradesh",
    limit: int = 2000,
    timeout: int = 6,
) -> bool:
    """
    Fetch one full state-level AGMARKNET batch and persist it to SQLite mandi_history if
    no recent bulk fetch (<3h) exists. Prevents sequential 10-crop HTTP timeouts in Crop Advisor.
    """
    api_key = _get_api_key()
    if not api_key:
        return False

    db_id = str(getattr(storage, "DB_PATH", "") or getattr(storage, "_DEFAULT_DB_PATH", "default"))
    cache_key = f"{db_id}::{state.strip().lower()}"
    last_bulk = _BULK_PREFETCH_TS.get(cache_key, 0.0)
    if last_bulk and (time.time() - last_bulk) < 3 * 3600:
        return True

    rows, err = fetch_agmarknet_paginated(
        api_key=api_key,
        commodity="",
        state=state,
        district="",
        page_size=limit,
        max_pages=1,
        timeout=timeout,
    )
    if rows:
        now_iso = datetime.now(timezone.utc).isoformat()
        for r in rows:
            r["fetched_at"] = now_iso
        storage.save_mandi_records(rows)
        _BULK_PREFETCH_TS[cache_key] = time.time()
        return True
    if err:
        logger.info("State mandi prefetch skipped/failed (%s): %s", state, err)
    return False


_MANDI_SNAPSHOT_CSV = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "data", "mandi_history.csv")
)


def _history_status_fields(history_series: List[Dict[str, Any]], history_source: str = "") -> Dict[str, Any]:
    cnt = len(history_series)
    if cnt == 0:
        status = "none"
        msg = "No historical data available yet."
    elif cnt == 1:
        status = "insufficient"
        msg = "Not enough history yet (1 real day stored; at least 2 days needed for trend chart)."
    else:
        status = "available"
        msg = ""
    return {
        "history_count": cnt,
        "history_sufficient": cnt >= 2,
        "history_status": status,
        "history_source": history_source,
        "history_message": msg,
    }


def _load_csv_mandi_rows(
    commodity: str = "",
    state: str = "",
    district: str = "",
    market: str = "",
) -> List[Dict[str, Any]]:
    """Read validated AGMARKNET rows from optional data/mandi_history.csv snapshot."""
    if not os.path.exists(_MANDI_SNAPSHOT_CSV):
        return []
    rows: List[Dict[str, Any]] = []
    seen = set()
    try:
        with open(_MANDI_SNAPSHOT_CSV, "r", encoding="utf-8-sig", newline="") as f:
            for raw in csv.DictReader(f):
                norm = normalize_agmarknet_record(raw, require_valid_date=True)
                if not norm:
                    continue
                norm["source"] = str(raw.get("source") or "AGMARKNET CSV Snapshot").strip()
                dedup_key = (
                    norm["arrival_date"],
                    norm["state"].lower(),
                    norm["district"].lower(),
                    norm["market"].lower(),
                    norm["commodity"].lower(),
                    norm["variety"].lower(),
                )
                if dedup_key in seen:
                    continue
                seen.add(dedup_key)
                rows.append(norm)
    except Exception as exc:
        logger.warning("Failed to read %s: %s", _MANDI_SNAPSHOT_CSV, exc)
        return []
    return storage._filter_mandi_rows(
        rows,
        commodity=commodity,
        state=state,
        district=district,
        market=market,
    )


def _merged_mandi_history_series(
    commodity: str,
    state: str,
    district: str = "",
    market: str = "",
    days: int = 30,
) -> Tuple[List[Dict[str, Any]], str]:
    """Merge SQLite mandi_history and optional data/mandi_history.csv snapshot cleanly."""
    db_series = storage.get_mandi_history_series(
        commodity=commodity,
        state=state,
        district=district,
        market=market,
        days=days,
    )
    csv_rows = _load_csv_mandi_rows(
        commodity=commodity,
        state=state,
        district=district,
        market=market,
    )

    if not csv_rows:
        return db_series, ("sqlite" if db_series else "")

    by_date: Dict[str, float] = {r["date"]: float(r["price"]) for r in db_series if r.get("date")}
    csv_grouped: Dict[str, List[float]] = {}
    for row in csv_rows:
        dt = row["arrival_date"]
        csv_grouped.setdefault(dt, []).append(float(row["modal_price"]))
    for dt, vals in csv_grouped.items():
        by_date.setdefault(dt, round(sum(vals) / len(vals), 2))

    ordered_dates = sorted(by_date.keys())[-max(1, int(days or 30)) :]
    merged = [{"date": d, "price": round(float(by_date[d]), 2)} for d in ordered_dates]
    if db_series and csv_grouped:
        src = "sqlite+csv_snapshot"
    elif db_series:
        src = "sqlite"
    else:
        src = "csv_snapshot"
    return merged, src


def get_market_price(
    crop: str,
    lat: float = 14.4426,
    lon: float = 79.9865,
    location: str = "",
    district: str = "",
    market: str = "",
    allow_live: bool = True,
) -> Dict[str, Any]:
    """
    Fetch official AGMARKNET records through data.gov.in with strict fallback chain:
      1) Live data.gov.in API (persist to SQLite mandi_history)
      2) Last cached real SQLite mandi_history labelled 'last updated <date>'
      3) Demo data ONLY when DEMO_MODE=true
      4) Unavailable state with Retry flag (no fabricated prices)
    """
    crop_clean = str(crop or "").strip() or "All"
    location_terms = _location_terms(location)
    target_district = _extract_district(location=location, district=district, market=market)
    state = _state_from_location(location=location, district=target_district)
    candidates = _commodity_candidates_for(crop_clean)
    api_key = _get_api_key()

    live_records: List[Dict[str, Any]] = []
    live_error = ""

    if api_key and allow_live:
        # 1a. Try state + district + commodity first if a specific district was requested
        for comm_name in candidates:
            if target_district:
                rows, err = fetch_agmarknet_paginated(
                    api_key=api_key,
                    commodity=comm_name,
                    state=state,
                    district=target_district,
                    max_pages=2,
                )
                if err and not live_error:
                    live_error = err
                if rows:
                    live_records.extend(rows)
                    break

        # 1b. If district-level query returned nothing (e.g. sub-market name vs official district),
        # query at state=Andhra Pradesh level and rank nearby/matching markets first.
        if not live_records and not live_error:
            for comm_name in candidates:
                rows, err = fetch_agmarknet_paginated(
                    api_key=api_key,
                    commodity=comm_name,
                    state=state,
                    district="",
                    max_pages=2,
                )
                if err and not live_error:
                    live_error = err
                if rows:
                    live_records.extend(rows)
                    break
    elif not api_key:
        live_error = "DATA_GOV_API_KEY is not configured"
        logger.info("Skipping live data.gov.in call: DATA_GOV_API_KEY missing.")

    if live_records:
        now_iso = datetime.now(timezone.utc).isoformat()
        for r in live_records:
            r["fetched_at"] = now_iso
        storage.save_mandi_records(live_records)

        ranked = _rank_markets(live_records, location_terms, target_district, market, crop=crop_clean)
        selected_markets = ranked[:10]
        prices = [float(m["modal_price"]) for m in selected_markets]
        history_series, history_source = _merged_mandi_history_series(
            commodity=crop_clean,
            state=state,
            district=target_district,
            market=market,
            days=30,
        )
        return {
            "available": True,
            "is_demo": False,
            "data_mode": "live",
            "crop": crop_clean,
            "state": state,
            "district": target_district,
            "min_price": min(prices),
            "max_price": max(prices),
            "modal_price": selected_markets[0]["modal_price"],
            "unit": "per quintal",
            "nearest_markets": selected_markets,
            "price_trend_30d": history_series,
            **_history_status_fields(history_series, history_source),
            "last_updated": now_iso,
            "source": "AGMARKNET / data.gov.in official daily prices",
            "location_filter": location or target_district or state,
        }

    # 2. Fallback to real cached rows in SQLite mandi_history (or optional repo CSV snapshot)
    cached = storage.get_cached_mandi_latest(
        commodity=crop_clean,
        state=state,
        district=target_district,
        market=market,
        limit=10,
    )
    if not cached.get("records"):
        csv_latest_pool = _load_csv_mandi_rows(
            commodity=crop_clean,
            state=state,
            district=target_district,
            market=market,
        )
        if csv_latest_pool:
            latest_arr = max(r["arrival_date"] for r in csv_latest_pool)
            cached = {
                "records": [r for r in csv_latest_pool if r["arrival_date"] == latest_arr][:10],
                "last_updated": latest_arr,
                "latest_arrival_date": latest_arr,
            }

    history_series, history_source = _merged_mandi_history_series(
        commodity=crop_clean,
        state=state,
        district=target_district,
        market=market,
        days=30,
    )
    if cached.get("records"):
        cached_records = _rank_markets(cached["records"], location_terms, target_district, market, crop=crop_clean)
        last_updated = cached.get("last_updated") or cached.get("latest_arrival_date") or ""
        date_label = _format_cached_date(cached.get("latest_arrival_date") or last_updated)
        prices = [float(m["modal_price"]) for m in cached_records]
        formatted_rows = [
            {
                "market": r.get("market", "Reported mandi"),
                "district": r.get("district", ""),
                "state": r.get("state", state),
                "commodity": r.get("commodity", crop_clean),
                "variety": r.get("variety", ""),
                "min_price": r.get("min_price"),
                "max_price": r.get("max_price"),
                "modal_price": float(r["modal_price"]),
                "price": float(r["modal_price"]),
                "reported_date": r.get("arrival_date", ""),
                "source": f"{r.get('source', 'AGMARKNET / data.gov.in')} (last updated {date_label})",
                "distance_km": None,
            }
            for r in cached_records
        ]
        return {
            "available": True,
            "is_demo": False,
            "data_mode": "cached",
            "crop": crop_clean,
            "state": state,
            "district": target_district,
            "min_price": min(prices),
            "max_price": max(prices),
            "modal_price": formatted_rows[0]["modal_price"],
            "unit": "per quintal",
            "nearest_markets": formatted_rows,
            "price_trend_30d": history_series,
            **_history_status_fields(history_series, history_source),
            "last_updated": last_updated,
            "last_updated_label": f"last updated {date_label}",
            "retry_recommended": True,
            "source": f"Cached AGMARKNET / data.gov.in (last updated {date_label})",
            "message": f"Live feed unavailable ({live_error or 'no new arrivals'}). Showing cached real data (last updated {date_label}).",
            "location_filter": location or target_district or state,
        }

    # 3. Demo fallback ONLY when DEMO_MODE=true
    if is_demo_mode():
        crop_key = crop_clean.lower()
        p = next((v for k, v in _DEMO_PRICES.items() if k in crop_key), _DEMO_PRICES["rice"])
        demo_dist = target_district or "Nellore"
        today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        return {
            "available": True,
            "is_demo": True,
            "data_mode": "demo",
            "crop": crop_clean,
            "state": state,
            "district": demo_dist,
            "min_price": p["min"],
            "max_price": p["max"],
            "modal_price": p["modal"],
            "unit": "per quintal",
            "nearest_markets": [
                {
                    "market": f"{demo_dist} (DEMO)",
                    "district": demo_dist,
                    "state": state,
                    "commodity": crop_clean.title(),
                    "min_price": p["min"],
                    "max_price": p["max"],
                    "modal_price": p["modal"],
                    "price": p["modal"],
                    "reported_date": "DEMO",
                    "source": "DEMO DATA (DEMO_MODE=true)",
                    "distance_km": None,
                }
            ],
            "price_trend_30d": [],
            "history_count": 0,
            "history_sufficient": False,
            "history_status": "none",
            "history_source": "demo",
            "history_message": f"DEMO MODE ({today_str}): not real market history.",
            "last_updated": None,
            "retry_recommended": True,
            "source": "DEMO DATA (DEMO_MODE=true)",
            "message": "DEMO MODE active: showing labeled demonstration prices (live API & cache unavailable).",
            "location_filter": location or demo_dist or state,
        }

    # 4. Production unavailable state — zero invented numbers
    if not api_key:
        reason_msg = "Official live mandi prices are not configured (DATA_GOV_API_KEY not set) and no cached records exist yet."
    elif live_error:
        reason_msg = "Official mandi prices are temporarily unavailable. Please retry shortly."
    else:
        reason_msg = f"No official AGMARKNET records found for {crop_clean} in {target_district or state}."

    return {
        "available": False,
        "is_demo": False,
        "data_mode": "unavailable",
        "crop": crop_clean,
        "state": state,
        "district": target_district,
        "nearest_markets": [],
        "price_trend_30d": history_series,
        **_history_status_fields(history_series, history_source),
        "last_updated": None,
        "retry_recommended": True,
        "error_detail": live_error,
        "message": reason_msg,
        "source": "AGMARKNET / data.gov.in unavailable",
        "location_filter": location or target_district or state,
    }


def fetch_and_cache_daily_mandi(
    targets: Optional[List[Dict[str, str]]] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """
    Daily worker helper: fetch official data.gov.in AGMARKNET prices for registered farmers'
    (crop, state, district) combinations and persist real rows into mandi_history.
    """
    api_key = _get_api_key()
    if targets is None:
        farmers = storage.list_farmers(opted_in_only=False)
        seen = set()
        targets = []
        for f in farmers:
            crop = str(f.get("crop_type") or "").strip()
            loc = str(f.get("location") or "").strip()
            dist = _extract_district(location=loc, district=str(f.get("district") or ""))
            state = _state_from_location(location=loc, district=dist)
            if not crop:
                continue
            key = (crop.lower(), state.lower(), dist.lower())
            if key not in seen:
                seen.add(key)
                targets.append({"crop": crop, "state": state, "district": dist, "location": loc})

    if not targets:
        return {"status": "skipped_no_targets", "fetched": 0, "saved_rows": 0, "targets": []}

    if dry_run:
        return {"status": "dry_run", "fetched": 0, "saved_rows": 0, "targets": targets}

    if not api_key:
        logger.info("Daily mandi fetch skipped: DATA_GOV_API_KEY not configured.")
        return {"status": "skipped_no_api_key", "fetched": 0, "saved_rows": 0, "targets": targets}

    total_saved = 0
    results: List[Dict[str, Any]] = []
    for t in targets:
        res = get_market_price(
            crop=t["crop"],
            location=t.get("location", ""),
            district=t.get("district", ""),
        )
        count = len(res.get("nearest_markets") or []) if res.get("data_mode") == "live" else 0
        total_saved += count
        results.append({
            "crop": t["crop"],
            "district": t.get("district", ""),
            "state": t.get("state", ""),
            "data_mode": res.get("data_mode"),
            "rows": count,
        })

    return {
        "status": "completed",
        "fetched": len(targets),
        "saved_rows": total_saved,
        "results": results,
    }


def import_mandi_csv_text(csv_text: str) -> Dict[str, Any]:
    """
    Parse an official AGMARKNET / data.gov.in CSV export and persist normalized
    price records into SQLite mandi_history (no API key required).
    """
    import csv
    import io

    text = str(csv_text or "").strip()
    if not text:
        return {"status": "error", "error": "CSV file is empty", "imported_count": 0}

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        return {"status": "error", "error": "CSV headers could not be parsed", "imported_count": 0}

    now_iso = datetime.now(timezone.utc).isoformat()
    records: List[Dict[str, Any]] = []
    commodities = set()
    dates = set()
    seen_keys = set()
    rejected_count = 0

    for raw_row in reader:
        norm = normalize_agmarknet_record(raw_row, require_valid_date=True)
        if not norm:
            rejected_count += 1
            continue
        dedup_key = (
            norm["arrival_date"],
            norm["state"].lower(),
            norm["district"].lower(),
            norm["market"].lower(),
            norm["commodity"].lower(),
            norm["variety"].lower(),
        )
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)
        norm["source"] = "AGMARKNET / Official CSV Import"
        norm["fetched_at"] = now_iso
        records.append(norm)
        if norm.get("commodity"):
            commodities.add(norm["commodity"])
        if norm.get("arrival_date"):
            dates.add(norm["arrival_date"])

    if not records:
        return {
            "status": "error",
            "error": "No valid price rows found. Expected AGMARKNET columns such as Market, Commodity, Modal Price, and Arrival Date.",
            "imported_count": 0,
            "rejected_count": rejected_count,
        }

    storage.save_mandi_records(records)
    sorted_dates = sorted(dates)
    return {
        "status": "ok",
        "imported_count": len(records),
        "rejected_count": rejected_count,
        "distinct_dates": len(sorted_dates),
        "date_range": f"{sorted_dates[0]} to {sorted_dates[-1]}" if sorted_dates else "",
        "commodities": sorted(commodities),
        "latest_date": sorted_dates[-1] if sorted_dates else "",
    }
