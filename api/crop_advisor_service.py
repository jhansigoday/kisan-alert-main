"""
crop_advisor_service.py — Documented CSV-driven crop suitability & farm economics engine.
Suitability rules come strictly from data/crop_suitability.csv (labelled UNVERIFIED until sourced).
Economics (yield & cultivation cost) come strictly from data/crop_economics.csv (shows 'no cost data'
when a row lacks a source). Mandi prices use live data when available or labelled last-known cached data.
"""

from __future__ import annotations

import csv
from datetime import datetime, timezone
import logging
import os
from typing import Any, Callable, Dict, List, Optional, Tuple

import market_price

logger = logging.getLogger(__name__)

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SUITABILITY_CSV = os.path.join(_REPO_ROOT, "data", "crop_suitability.csv")
ECONOMICS_CSV = os.path.join(_REPO_ROOT, "data", "crop_economics.csv")

CATALOG_CROPS: List[str] = [
    "Rice",
    "Wheat",
    "Maize",
    "Groundnut",
    "Cotton",
    "Tomato",
    "Chilli",
    "Chickpea",
    "Mustard",
    "Potato",
]

_CROP_ICONS: Dict[str, str] = {
    "rice": "🌾",
    "wheat": "🌾",
    "maize": "🌽",
    "groundnut": "🥜",
    "cotton": "☁️",
    "tomato": "🍅",
    "chilli": "🌶️",
    "chickpea": "🫘",
    "mustard": "🌼",
    "potato": "🥔",
}

_DISTRICT_TO_ZONE: Dict[str, str] = {
    "visakhapatnam": "North Coastal AP",
    "anakapalli": "North Coastal AP",
    "srikakulam": "North Coastal AP",
    "vizianagaram": "North Coastal AP",
    "alluri sitharama raju": "North Coastal AP",
    "parvathipuram manyam": "North Coastal AP",
    "nellore": "South Coastal AP",
    "sps nellore": "South Coastal AP",
    "kavali": "South Coastal AP",
    "tirupati": "South Coastal AP",
    "prakasam": "South Coastal AP",
    "ongole": "South Coastal AP",
    "chittoor": "South Coastal AP",
    "guntur": "Krishna-Godavari Coastal AP",
    "vijayawada": "Krishna-Godavari Coastal AP",
    "krishna": "Krishna-Godavari Coastal AP",
    "ntr": "Krishna-Godavari Coastal AP",
    "bapatla": "Krishna-Godavari Coastal AP",
    "palnadu": "Krishna-Godavari Coastal AP",
    "east godavari": "Krishna-Godavari Coastal AP",
    "west godavari": "Krishna-Godavari Coastal AP",
    "kakinada": "Krishna-Godavari Coastal AP",
    "eluru": "Krishna-Godavari Coastal AP",
    "rajahmundry": "Krishna-Godavari Coastal AP",
    "dr. b.r. ambedkar konaseema": "Krishna-Godavari Coastal AP",
    "anantapur": "Rayalaseema",
    "kurnool": "Rayalaseema",
    "nandyal": "Rayalaseema",
    "kadapa": "Rayalaseema",
    "ysr kadapa": "Rayalaseema",
    "annamayya": "Rayalaseema",
    "sri sathya sai": "Rayalaseema",
    "araku": "Agency / Araku",
}


def _get_suitability_path() -> str:
    return os.environ.get("CROP_SUITABILITY_CSV", "").strip() or SUITABILITY_CSV


def _get_economics_path() -> str:
    return os.environ.get("CROP_ECONOMICS_CSV", "").strip() or ECONOMICS_CSV


def _split_tokens(raw: Any) -> List[str]:
    return [t.strip().lower() for t in str(raw or "").replace("|", ";").split(";") if t.strip()]


def _to_float(val: Any) -> Optional[float]:
    try:
        s = str(val or "").strip()
        if not s:
            return None
        return float(s)
    except (TypeError, ValueError):
        return None


def resolve_agro_zone(district: str = "", location: str = "") -> str:
    text = f"{district} {location}".lower()
    for dist_key, zone in _DISTRICT_TO_ZONE.items():
        if dist_key in text:
            return zone
    if "telangana" in text:
        return "Telangana"
    if "andhra pradesh" in text or "ap" in text.split():
        return "All AP"
    return district.strip() or location.strip() or ""


def load_suitability_rows() -> List[Dict[str, str]]:
    path = _get_suitability_path()
    if not os.path.exists(path):
        logger.warning("Suitability table missing at %s", path)
        return []
    with open(path, "r", encoding="utf-8", newline="") as fh:
        return [dict(r) for r in csv.DictReader(fh)]


def load_economics_rows() -> List[Dict[str, str]]:
    path = _get_economics_path()
    if not os.path.exists(path):
        logger.warning("Economics table missing at %s", path)
        return []
    with open(path, "r", encoding="utf-8", newline="") as fh:
        return [dict(r) for r in csv.DictReader(fh)]


def _zone_matches(rule_zones: List[str], district: str, zone: str) -> Tuple[bool, int]:
    """Return (matched, specificity_score). Higher score beats broad wildcards."""
    if not rule_zones:
        return True, 0
    d_low = district.lower().strip()
    z_low = zone.lower().strip()
    for rz in rule_zones:
        if d_low and d_low == rz:
            return True, 4
        if z_low and z_low == rz:
            return True, 3
        if d_low and d_low in rz:
            return True, 2
        if rz in ("all ap", "andhra pradesh", "all"):
            return True, 1
    return False, 0


def evaluate_crop_suitability(
    crop: str,
    district: str = "",
    location: str = "",
    soil: str = "",
    season: str = "",
    water: str = "",
    soil_ph: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Evaluate suitability strictly against data/crop_suitability.csv.
    Crops unsuitable for zone, season, soil, water, or pH return suitable=False + reason.
    """
    rows = load_suitability_rows()
    crop_clean = str(crop or "").strip()
    crop_low = crop_clean.lower()
    zone = resolve_agro_zone(district=district, location=location)
    soil_low = str(soil or "").strip().lower()
    season_low = str(season or "").strip().lower()
    water_low = str(water or "").strip().lower()

    if not rows:
        return {
            "crop": crop_clean,
            "icon": _CROP_ICONS.get(crop_low, "🌱"),
            "zone": zone,
            "suitable": False,
            "recommended": False,
            "suitability_score": 0,
            "reason": "Suitability table missing (data/crop_suitability.csv)",
            "source_note": "UNVERIFIED - data source needed",
            "verification_status": "UNVERIFIED - data source needed",
        }

    crop_rows = [r for r in rows if str(r.get("crop") or "").strip().lower() == crop_low]
    if not crop_rows:
        return {
            "crop": crop_clean,
            "icon": _CROP_ICONS.get(crop_low, "🌱"),
            "zone": zone,
            "suitable": False,
            "recommended": False,
            "suitability_score": 0,
            "reason": f"{crop_clean} has no documented rule in data/crop_suitability.csv for {zone or 'your zone'}.",
            "source_note": "UNVERIFIED - data source needed",
            "verification_status": "UNVERIFIED",
        }

    # 1. Check explicit negative / unsuitable rules first (most specific zone rule wins)
    negative_hits: List[Tuple[int, Dict[str, str]]] = []
    for r in crop_rows:
        if str(r.get("suitable") or "").strip().lower() != "no":
            continue
        z_ok, z_spec = _zone_matches(_split_tokens(r.get("district_zone")), district, zone)
        if not z_ok:
            continue
        s_toks = _split_tokens(r.get("season"))
        so_toks = _split_tokens(r.get("soil"))
        w_toks = _split_tokens(r.get("water"))
        if season_low and s_toks and season_low not in s_toks:
            continue
        if soil_low and so_toks and soil_low not in so_toks:
            continue
        if water_low and w_toks and water_low not in w_toks:
            continue
        negative_hits.append((z_spec, r))

    if negative_hits:
        negative_hits.sort(key=lambda item: item[0], reverse=True)
        hit = negative_hits[0][1]
        v_status = str(hit.get("verification_status") or "UNVERIFIED").strip() or "UNVERIFIED"
        return {
            "crop": crop_clean,
            "icon": _CROP_ICONS.get(crop_low, "🌱"),
            "zone": zone,
            "suitable": False,
            "recommended": False,
            "suitability_score": 15,
            "reason": str(hit.get("reason_unsuitable") or f"{crop_clean} is marked unsuitable for {zone or 'your area'}/{season or 'season'}."),
            "source_note": str(hit.get("source_note") or "UNVERIFIED"),
            "verification_status": v_status,
        }

    # 2. Check positive suitability rules
    positive_rows = [r for r in crop_rows if str(r.get("suitable") or "").strip().lower() == "yes"]
    best_match = None
    best_spec = -1
    failure_reasons: List[str] = []

    for r in positive_rows:
        z_ok, z_spec = _zone_matches(_split_tokens(r.get("district_zone")), district, zone)
        if not z_ok:
            failure_reasons.append(f"Zone '{zone or district or 'unspecified'}' is not listed as suitable for {crop_clean} ({r.get('district_zone')}).")
            continue
        s_toks = _split_tokens(r.get("season"))
        if season_low and s_toks and season_low not in s_toks:
            failure_reasons.append(f"Season '{season}' is outside {crop_clean}'s documented season(s): {r.get('season')}.")
            continue
        so_toks = _split_tokens(r.get("soil"))
        if soil_low and so_toks and soil_low not in so_toks:
            failure_reasons.append(f"Soil type '{soil}' does not match documented suitable soils ({r.get('soil')}).")
            continue
        w_toks = _split_tokens(r.get("water"))
        if water_low and w_toks and water_low not in w_toks:
            failure_reasons.append(f"Water availability '{water}' does not match crop requirement ({r.get('water')}).")
            continue

        ph_min = _to_float(r.get("ph_min"))
        ph_max = _to_float(r.get("ph_max"))
        if soil_ph is not None and ph_min is not None and ph_max is not None:
            if soil_ph < ph_min or soil_ph > ph_max:
                failure_reasons.append(f"Soil pH {soil_ph:.1f} is outside {crop_clean}'s suitable range ({ph_min:.1f}–{ph_max:.1f}).")
                continue

        if z_spec > best_spec:
            best_spec = z_spec
            best_match = r

    if best_match:
        # Transparent rule-based score strictly reflecting documented criteria alignment
        score = 65 + min(15, best_spec * 5)
        if soil_low:
            score += 7
        if season_low:
            score += 6
        if water_low:
            score += 7
        score = min(100, score)
        v_status = str(best_match.get("verification_status") or "UNVERIFIED").strip() or "UNVERIFIED"
        return {
            "crop": crop_clean,
            "icon": _CROP_ICONS.get(crop_low, "🌱"),
            "zone": zone,
            "suitable": True,
            "recommended": True,
            "suitability_score": score,
            "water_requirement": str(best_match.get("water") or ""),
            "suitable_seasons": str(best_match.get("season") or ""),
            "suitable_soils": str(best_match.get("soil") or ""),
            "reason": f"Matches documented criteria for {zone or 'your region'} ({season or 'season'}, {soil or 'soil'}, {water or 'water'}).",
            "source_note": str(best_match.get("source_note") or "UNVERIFIED"),
            "verification_status": v_status,
        }

    # Not matched by any positive rule -> exclude with clear reason
    ref_row = positive_rows[0] if positive_rows else crop_rows[0]
    v_status = str(ref_row.get("verification_status") or "UNVERIFIED").strip() or "UNVERIFIED"
    reason = failure_reasons[0] if failure_reasons else f"{crop_clean} is not suitable for {zone or 'your zone'} under current farm conditions."
    return {
        "crop": crop_clean,
        "icon": _CROP_ICONS.get(crop_low, "🌱"),
        "zone": zone,
        "suitable": False,
        "recommended": False,
        "suitability_score": 25,
        "reason": reason,
        "source_note": str(ref_row.get("source_note") or "UNVERIFIED"),
        "verification_status": v_status,
    }


def _resolve_mandi_price(
    crop: str,
    district: str = "",
    location: str = "",
    mandi_lookup_fn: Optional[Callable[..., Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    fn = mandi_lookup_fn or market_price.get_market_price
    try:
        res = fn(crop=crop, location=location, district=district)
    except TypeError:
        res = fn(crop, location=location)
    except Exception as exc:
        logger.warning("Mandi lookup failed during economics calc for %s: %s", crop, exc)
        return {"price": None, "mode": "unavailable", "label": "Mandi price unavailable", "source": ""}

    if not res or not res.get("available"):
        return {"price": None, "mode": "unavailable", "label": "Mandi price unavailable", "source": res.get("source", "") if res else ""}

    # Prevent fresh Green Chilli vegetable price (~₹3,500/qtl) from multiplying Dry Red Chilli yields (12-22 Qtl/acre)
    mkts = res.get("nearest_markets") or []
    selected_mkt = mkts[0] if mkts else {}
    if str(crop or "").strip().lower() == "chilli" and mkts:
        non_green = [m for m in mkts if "green" not in str(m.get("commodity") or "").lower()]
        if not non_green:
            return {"price": None, "mode": "unavailable", "label": "Green Chilli excluded (Dry Chilli economics)", "source": ""}
        selected_mkt = non_green[0]

    modal = _to_float(selected_mkt.get("modal_price") if selected_mkt else res.get("modal_price"))
    mode = str(res.get("data_mode") or "unavailable")
    mkt_name = str(selected_mkt.get("market") or "").strip()
    mkt_dist = str(selected_mkt.get("district") or "").strip()
    mkt_date = str(selected_mkt.get("arrival_date") or selected_mkt.get("reported_date") or "").strip()
    where_lbl = ", ".join(p for p in (mkt_name, mkt_dist) if p) or str(res.get("location_filter") or "AGMARKNET")
    today_iso = datetime.now(timezone.utc).date().isoformat()

    if mode == "live" or (mode == "cached" and mkt_date == today_iso):
        date_tag = mkt_date or today_iso
        return {
            "price": modal,
            "mode": "live",
            "label": f"₹{modal:,.0f}/qtl (Live)" if modal else "Mandi price unavailable",
            "source": f"{where_lbl} ({date_tag})",
            "market_name": mkt_name or where_lbl,
            "market_district": mkt_dist,
            "price_date": date_tag,
            "last_updated": str(res.get("last_updated") or date_tag),
        }
    if mode == "cached":
        lu = str(res.get("last_updated_label") or f"last updated {mkt_date or str(res.get('last_updated') or '')[:10]}").strip()
        return {
            "price": modal,
            "mode": "last_known",
            "label": f"₹{modal:,.0f}/qtl (Last-known: {lu})" if modal else "Mandi price unavailable",
            "source": f"{where_lbl} ({lu})",
            "market_name": mkt_name or where_lbl,
            "market_district": mkt_dist,
            "price_date": mkt_date or str(res.get("last_updated") or "")[:10],
            "last_updated": str(res.get("last_updated") or ""),
        }
    if mode == "demo" and res.get("is_demo"):
        return {
            "price": modal,
            "mode": "demo",
            "label": f"₹{modal:,.0f}/qtl (DEMO)" if modal else "DEMO price",
            "source": str(res.get("source") or "DEMO DATA"),
            "market_name": "DEMO",
            "market_district": "",
            "price_date": "",
            "last_updated": "",
        }
    return {"price": None, "mode": "unavailable", "label": "Mandi price unavailable", "source": "", "market_name": "", "market_district": "", "price_date": ""}


def _compute_dynamic_yield_factor(
    crop: str,
    soil_ph: Optional[float] = None,
    water: str = "",
    weather_data: Optional[Dict[str, Any]] = None,
) -> Tuple[float, List[str]]:
    """
    Compute dynamic multiplier from live Open-Meteo weather, water availability, and soil pH.
    Stays 1.00 when weather is omitted and soil/water are baseline neutral.
    """
    factor = 1.0
    notes: List[str] = []
    crop_low = str(crop or "").strip().lower()
    water_low = str(water or "").strip().lower()

    if "low" in water_low and crop_low in {"rice", "tomato", "chilli", "maize", "cotton"}:
        factor -= 0.10
        notes.append("Low water availability (-10% yield)")
    elif "high" in water_low and crop_low in {"rice", "tomato", "chilli", "maize"}:
        factor += 0.04
        notes.append("High assured irrigation (+4% yield)")

    if soil_ph is not None:
        if soil_ph < 5.5 or soil_ph > 7.8:
            factor -= 0.08
            notes.append(f"Soil pH {soil_ph:.1f} outside ideal range (-8%)")
        elif weather_data and 6.0 <= soil_ph <= 7.2:
            factor += 0.02
            notes.append(f"Optimal soil pH {soil_ph:.1f} (+2%)")

    if isinstance(weather_data, dict) and weather_data.get("state") in ("loaded", "cached"):
        temp_c = _to_float(weather_data.get("temp_c"))
        rain_7d = _to_float(weather_data.get("rainfall_7d_mm"))
        if temp_c is not None:
            if temp_c >= 37.0:
                factor -= 0.07
                notes.append(f"Heat stress {temp_c:.0f}°C (-7%)")
            elif 20.0 <= temp_c <= 32.0:
                factor += 0.02
                notes.append(f"Favorable temp {temp_c:.0f}°C (+2%)")
        if rain_7d is not None:
            if rain_7d >= 120.0:
                factor -= 0.06
                notes.append(f"Heavy 7-day rain {rain_7d:.0f}mm (-6%)")
            elif rain_7d <= 1.5 and "high" not in water_low:
                factor -= 0.04
                notes.append(f"Dry 7-day outlook {rain_7d:.1f}mm (-4%)")
            elif 5.0 <= rain_7d <= 60.0:
                factor += 0.03
                notes.append(f"Balanced 7-day rainfall {rain_7d:.1f}mm (+3%)")

    factor = round(max(0.75, min(1.10, factor)), 3)
    return factor, notes


def evaluate_crop_economics(
    crop: str,
    acres: Optional[float],
    district: str = "",
    location: str = "",
    season: str = "",
    mandi_lookup_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    custom_cost_per_acre: Optional[float] = None,
    custom_yield_qtl_per_acre: Optional[float] = None,
    custom_price_per_qtl: Optional[float] = None,
    custom_output_qtl: Optional[float] = None,
    soil_ph: Optional[float] = None,
    water: str = "",
    weather_data: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Compute crop economics strictly from data/crop_economics.csv (or explicit farmer-entered
    calculator inputs) + profile acres + live/last-known mandi price (or farmer price input).
    If a row lacks a documented source (or numeric cost/yield), returns 'no cost data'.
    """
    crop_clean = str(crop or "").strip()
    crop_low = crop_clean.lower()
    zone = resolve_agro_zone(district=district, location=location)
    season_low = str(season or "").strip().lower()
    econ_rows = load_economics_rows()

    if custom_price_per_qtl is not None and custom_price_per_qtl > 0:
        price_info = {
            "price": float(custom_price_per_qtl),
            "mode": "user_input",
            "label": f"₹{float(custom_price_per_qtl):,.0f}/qtl (Farmer Input)",
            "source": "Farmer Calculator Input",
            "last_updated": "",
        }
    else:
        price_info = _resolve_mandi_price(
            crop=crop_clean,
            district=district,
            location=location,
            mandi_lookup_fn=mandi_lookup_fn,
        )

    matching = [r for r in econ_rows if str(r.get("crop") or "").strip().lower() == crop_low]
    selected_row = None
    best_score = -1
    for r in matching:
        z_ok, z_spec = _zone_matches(_split_tokens(r.get("district_zone")), district, zone)
        if not z_ok:
            continue
        r_season = str(r.get("season") or "").strip().lower()
        s_bonus = 2 if (season_low and r_season == season_low) else (1 if not r_season or r_season == "all" else 0)
        has_src = 10 if str(r.get("source") or "").strip() else 0
        sc = has_src + z_spec + s_bonus
        if sc > best_score:
            best_score = sc
            selected_row = r
    if selected_row is None and matching:
        selected_row = matching[0]

    source = str((selected_row or {}).get("source") or "").strip()
    year = str((selected_row or {}).get("year") or "").strip()
    cost_per_acre = _to_float((selected_row or {}).get("cost_per_acre_inr"))
    y_min_acre = _to_float((selected_row or {}).get("yield_qtl_per_acre_min"))
    y_max_acre = _to_float((selected_row or {}).get("yield_qtl_per_acre_max"))
    ref_price_csv = _to_float((selected_row or {}).get("ref_price_inr_per_qtl"))
    v_status = str((selected_row or {}).get("verification_status") or "").strip()

    if custom_cost_per_acre is not None and custom_cost_per_acre > 0:
        cost_per_acre = float(custom_cost_per_acre)
        source = source or "Farmer Calculator Input"
        year = year or "User Estimate"
        v_status = "FARMER INPUT" if not v_status else v_status
    if custom_yield_qtl_per_acre is not None and custom_yield_qtl_per_acre > 0:
        y_min_acre = round(float(custom_yield_qtl_per_acre) * 0.9, 2)
        y_max_acre = round(float(custom_yield_qtl_per_acre) * 1.1, 2)
        source = source or "Farmer Calculator Input"
        year = year or "User Estimate"
        v_status = "FARMER INPUT" if not v_status else v_status

    # Fall back to documented CSV reference price (e.g., Govt MSP / NHB / APMC) ONLY when live/cached mandi is unavailable and source exists
    if price_info.get("price") is None and source and ref_price_csv is not None and ref_price_csv > 0:
        price_info = {
            "price": ref_price_csv,
            "mode": "published_reference",
            "label": f"₹{ref_price_csv:,.0f}/qtl (Ref: {year or 'Govt/APMC'})",
            "source": f"{source} ({year or 'n/a'})",
            "last_updated": "",
        }

    has_cost_data = bool(
        source
        and cost_per_acre is not None
        and cost_per_acre > 0
        and y_min_acre is not None
        and y_min_acre > 0
        and y_max_acre is not None
        and y_max_acre >= y_min_acre
        and (selected_row or source == "Farmer Calculator Input")
    )

    if not has_cost_data:
        return {
            "crop": crop_clean,
            "has_cost_data": False,
            "acres": acres,
            "source": source,
            "year": year,
            "verification_status": v_status or "UNVERIFIED - data source needed",
            "cost_per_acre": None,
            "total_cost": None,
            "cost_display": "no cost data",
            "yield_display": "no cost data",
            "revenue_display": "no cost data",
            "profit_display": "no cost data",
            "profit_range_display": "no cost data",
            "margin_display": "no cost data",
            "price_mode": price_info["mode"],
            "price_value": price_info["price"],
            "price_display": price_info["label"],
            "price_source": price_info["source"],
            "assumptions": [
                "No sourced cost/yield data available in data/crop_economics.csv — showing 'no cost data'.",
                f"Mandi price lookup: {price_info['label']}.",
            ],
        }

    acres_val = _to_float(acres)
    if acres_val is None or acres_val <= 0:
        return {
            "crop": crop_clean,
            "has_cost_data": True,
            "acreage_missing": True,
            "acres": None,
            "source": source,
            "year": year,
            "verification_status": v_status or "VERIFIED",
            "cost_per_acre": cost_per_acre,
            "total_cost": None,
            "cost_display": f"₹{cost_per_acre:,.0f}/acre (set profile acres)",
            "yield_display": f"{y_min_acre:g}–{y_max_acre:g} Qtl/acre",
            "revenue_display": "Profile land size needed",
            "profit_display": "Profile land size needed",
            "profit_range_display": "Profile land size needed",
            "margin_display": "—",
            "price_mode": price_info["mode"],
            "price_value": price_info["price"],
            "price_display": price_info["label"],
            "price_source": price_info["source"],
            "assumptions": [
                f"Cost per acre ₹{cost_per_acre:,.0f} and yield {y_min_acre:g}–{y_max_acre:g} Qtl/acre from {source} ({year or 'n/a'}).",
                "Acreage missing from profile.",
            ],
        }

    total_cost = round(cost_per_acre * acres_val, 2)
    is_custom_yield = bool(custom_yield_qtl_per_acre is not None and custom_yield_qtl_per_acre > 0)
    is_custom_output = bool(custom_output_qtl is not None and custom_output_qtl > 0)

    if is_custom_output:
        yield_factor = 1.0
        factor_notes = [f"Exact output produced entered by farmer: {float(custom_output_qtl):g} Qtl."]
        yield_min_total = round(float(custom_output_qtl), 2)
        yield_max_total = round(float(custom_output_qtl), 2)
        yield_disp_text = f"{yield_min_total:g} Quintals (Exact)"
    elif is_custom_yield:
        yield_factor = 1.0
        factor_notes = [f"Custom yield/acre entered: {float(custom_yield_qtl_per_acre):g} Qtl/acre × {acres_val:g} acres."]
        yield_min_total = round(y_min_acre * acres_val, 2)
        yield_max_total = round(y_max_acre * acres_val, 2)
        yield_disp_text = f"{yield_min_total:g}–{yield_max_total:g} Quintals"
    else:
        yield_factor, factor_notes = _compute_dynamic_yield_factor(
            crop=crop_clean,
            soil_ph=soil_ph,
            water=water,
            weather_data=weather_data,
        )
        yield_min_total = round(y_min_acre * yield_factor * acres_val, 2)
        yield_max_total = round(y_max_acre * yield_factor * acres_val, 2)
        factor_tag = f" ({yield_factor:.2f}×)" if yield_factor != 1.0 else ""
        yield_disp_text = f"{yield_min_total:g}–{yield_max_total:g} Quintals{factor_tag}"

    price = price_info["price"]
    if price is None or price <= 0:
        return {
            "crop": crop_clean,
            "has_cost_data": True,
            "acres": acres_val,
            "source": source,
            "year": year,
            "verification_status": v_status or "VERIFIED",
            "cost_per_acre": cost_per_acre,
            "total_cost": total_cost,
            "cost_display": f"₹{total_cost:,.0f}",
            "yield_factor": yield_factor,
            "yield_min": yield_min_total,
            "yield_max": yield_max_total,
            "yield_display": yield_disp_text,
            "revenue_display": "Unavailable (no mandi price)",
            "profit_display": "Unavailable (no mandi price)",
            "profit_range_display": "Unavailable (no mandi price)",
            "margin_display": "—",
            "price_mode": "unavailable",
            "price_value": None,
            "price_display": price_info["label"],
            "price_source": price_info["source"],
            "market_name": price_info.get("market_name", ""),
            "price_date": price_info.get("price_date", ""),
            "assumptions": [
                f"Land area: {acres_val:g} acre(s) from profile.",
                f"Yield ({y_min_acre:g}–{y_max_acre:g} Qtl/acre) & cost (₹{cost_per_acre:,.0f}/acre) from {source} ({year or 'n/a'}).",
                *factor_notes,
                "Live/last-known mandi price unavailable, so revenue & profit are omitted.",
            ],
        }

    revenue_min = round(yield_min_total * price, 2)
    revenue_max = round(yield_max_total * price, 2)
    profit_min = round(revenue_min - total_cost, 2)
    profit_max = round(revenue_max - total_cost, 2)

    # Uncertainty bounds: ±10% yield (or exact if custom output), ±5% price, ±5% cultivation cost
    low_y = yield_min_total if is_custom_output else (yield_min_total * 0.90)
    high_y = yield_max_total if is_custom_output else (yield_max_total * 1.10)
    low_rev = low_y * (price * 0.95)
    high_rev = high_y * (price * 1.05)
    low_cost = total_cost * 0.95
    high_cost = total_cost * 1.05
    range_min = round(low_rev - high_cost, 2)
    range_max = round(high_rev - low_cost, 2)

    margin_min = round((profit_min / revenue_min) * 100.0, 1) if revenue_min > 0 else 0.0
    margin_max = round((profit_max / revenue_max) * 100.0, 1) if revenue_max > 0 else 0.0

    rev_disp = f"₹{revenue_min:,.0f}" if revenue_min == revenue_max else f"₹{revenue_min:,.0f}–₹{revenue_max:,.0f}"
    prof_disp = f"₹{profit_min:,.0f}" if profit_min == profit_max else f"₹{profit_min:,.0f}–₹{profit_max:,.0f}"
    marg_disp = f"{margin_min:g}%" if margin_min == margin_max else f"{margin_min:g}%–{margin_max:g}%"

    return {
        "crop": crop_clean,
        "has_cost_data": True,
        "acres": acres_val,
        "source": source,
        "year": year,
        "verification_status": v_status or "VERIFIED",
        "cost_per_acre": cost_per_acre,
        "total_cost": total_cost,
        "cost_display": f"₹{total_cost:,.0f}",
        "yield_factor": yield_factor,
        "yield_min": yield_min_total,
        "yield_max": yield_max_total,
        "yield_display": yield_disp_text,
        "revenue_min": revenue_min,
        "revenue_max": revenue_max,
        "revenue_display": rev_disp,
        "profit_min": profit_min,
        "profit_max": profit_max,
        "profit_display": prof_disp,
        "profit_range_min": range_min,
        "profit_range_max": range_max,
        "profit_range_display": f"₹{range_min:,.0f} – ₹{range_max:,.0f}",
        "margin_min": margin_min,
        "margin_max": margin_max,
        "margin_display": marg_disp,
        "price_mode": price_info["mode"],
        "price_value": price,
        "price_display": price_info["label"],
        "price_source": price_info["source"],
        "market_name": price_info.get("market_name", ""),
        "price_date": price_info.get("price_date", ""),
        "assumptions": [
            f"Acreage: {acres_val:g} acre(s).",
            f"Cost ₹{cost_per_acre:,.0f}/acre & baseline yield {y_min_acre:g}–{y_max_acre:g} Qtl/acre ({source}, {year or 'n/a'}).",
            *factor_notes,
            f"Price: {price_info['label']} ({price_info['source']}).",
            "Profit range applies ±10% yield variance, ±5% price variance, ±5% input cost variance.",
        ],
    }


def evaluate_advisor_crops(
    crops: Optional[List[str]] = None,
    district: str = "",
    location: str = "",
    soil: str = "",
    season: str = "",
    water: str = "",
    soil_ph: Optional[float] = None,
    acres: Optional[float] = None,
    mandi_lookup_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    custom_cost_per_acre: Optional[float] = None,
    custom_yield_qtl_per_acre: Optional[float] = None,
    custom_price_per_qtl: Optional[float] = None,
    custom_output_qtl: Optional[float] = None,
    weather_data: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Evaluate suitability & economics across requested (or all 10 catalog) crops."""
    target_crops = crops or list(CATALOG_CROPS)
    recommended_crops: List[Dict[str, Any]] = []
    excluded_crops: List[Dict[str, Any]] = []
    all_rows: List[Dict[str, Any]] = []

    any_unverified = False
    any_missing_cost = False

    effective_lookup = mandi_lookup_fn
    if effective_lookup is None:
        state_name = market_price._state_from_location(location=location, district=district)
        market_price.prefetch_state_mandi(state=state_name)
        effective_lookup = lambda **kw: market_price.get_market_price(allow_live=False, **kw)

    for crop_name in target_crops:
        suit = evaluate_crop_suitability(
            crop=crop_name,
            district=district,
            location=location,
            soil=soil,
            season=season,
            water=water,
            soil_ph=soil_ph,
        )
        econ = evaluate_crop_economics(
            crop=crop_name,
            acres=acres,
            district=district,
            location=location,
            season=season,
            mandi_lookup_fn=effective_lookup,
            custom_cost_per_acre=custom_cost_per_acre,
            custom_yield_qtl_per_acre=custom_yield_qtl_per_acre,
            custom_price_per_qtl=custom_price_per_qtl,
            custom_output_qtl=custom_output_qtl,
            soil_ph=soil_ph,
            water=water,
            weather_data=weather_data,
        )

        if not suit.get("suitable") and not (custom_yield_qtl_per_acre is not None and custom_yield_qtl_per_acre > 0):
            # Never show inflated ideal-zone profits on crops unsuitable for this farm's climate/soil/season
            if econ.get("has_cost_data"):
                econ["yield_min"] = None
                econ["yield_max"] = None
                econ["yield_display"] = "N/A (Not suitable)"
                econ["revenue_min"] = None
                econ["revenue_max"] = None
                econ["revenue_display"] = "N/A (Not suitable)"
                econ["profit_min"] = None
                econ["profit_max"] = None
                econ["profit_display"] = "N/A (Not viable in zone)"
                econ["profit_range_min"] = None
                econ["profit_range_max"] = None
                econ["profit_range_display"] = "—"
                econ["margin_min"] = None
                econ["margin_max"] = None
                econ["margin_display"] = "—"
                econ["assumptions"] = [
                    suit.get("reason") or f"{crop_name} is not suitable for your zone/season.",
                    "Yield, revenue, and profit are omitted so unsuitable crops are not falsely ranked as profitable.",
                ]

        if "UNVERIFIED" in str(suit.get("verification_status", "")).upper():
            any_unverified = True
        if not econ.get("has_cost_data"):
            any_missing_cost = True

        combined = {
            **suit,
            "economics": econ,
        }
        all_rows.append(combined)
        if suit.get("suitable"):
            recommended_crops.append(combined)
        else:
            excluded_crops.append(combined)

    recommended_crops.sort(
        key=lambda r: (
            r.get("suitability_score", 0),
            r.get("economics", {}).get("profit_max") or -10**9,
        ),
        reverse=True,
    )

    best_crop = recommended_crops[0] if recommended_crops else None

    return {
        "zone": resolve_agro_zone(district=district, location=location),
        "district": district,
        "soil": soil,
        "season": season,
        "water": water,
        "soil_ph": soil_ph,
        "acres": acres,
        "suitability_verification": "UNVERIFIED" if any_unverified else "VERIFIED",
        "economics_source_missing": any_missing_cost,
        "recommended_crops": recommended_crops,
        "excluded_crops": excluded_crops,
        "all_crops": all_rows,
        "best_crop": best_crop,
        "data_sources": {
            "suitability_table": "data/crop_suitability.csv",
            "economics_table": "data/crop_economics.csv",
        },
    }
