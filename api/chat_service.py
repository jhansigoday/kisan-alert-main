"""
api/chat_service.py — Authoritative SQLite profile injection for /api/chat (no defaults),
real-only mandi question answering, and symptom-aware fallback guidance.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, Optional

import chat_symptom_rules
import context_service
import crop_advisor_service
import market_price
import storage
import weather_alert

logger = logging.getLogger(__name__)

_MANDI_TERMS = (
    "mandi", "market price", "market rate", "crop price", "selling price",
    "quintal", "rate", "price today", "bazaar",
    "మండి", "మార్కెట్", "ధర", "రేటు", "క్వింటాల్",
)


def resolve_authoritative_chat_profile(
    req_data: Dict[str, Any],
    headers: Any = None,
) -> Dict[str, Any]:
    """
    Resolve farmer profile cleanly without inventing default crop/soil/location.
    Prefers logged-in SQLite record (X-Farmer-Token or phone) over stale localStorage.
    """
    phone = ""
    if headers is not None:
        tok = (headers.get("X-Farmer-Token") or "").strip()
        if not tok:
            auth = (headers.get("Authorization") or "").strip()
            if auth.lower().startswith("bearer "):
                tok = auth[7:].strip()
        if tok:
            phone = storage.get_phone_for_farmer_token(tok) or ""

    if not phone:
        raw_phone = str(req_data.get("phone") or (req_data.get("profile") or {}).get("phone") or "").strip()
        if raw_phone:
            phone = storage.normalize_phone(raw_phone)

    sqlite_prof = storage.get_farmer(phone) if phone else None
    client_prof = req_data.get("profile") if isinstance(req_data.get("profile"), dict) else {}

    if sqlite_prof:
        merged = dict(sqlite_prof)
        # Allow transient client fields (like UI-only coordinates if DB lacks them) without
        # overriding real DB crop/soil/location with empty or stale client values.
        for k in ("latitude", "longitude"):
            if merged.get(k) is None and client_prof.get(k) not in (None, ""):
                merged[k] = client_prof.get(k)
        return merged

    return dict(client_prof)


def is_mandi_question(message: str) -> bool:
    msg = (message or "").lower().strip()
    return any(t in msg for t in _MANDI_TERMS)


def build_live_mandi_context(
    crop_name: str,
    location: str,
    lang: str = "en",
) -> Dict[str, Any]:
    """Query mandi price ONLY if crop_name is provided; distinguish live vs historical vs unavailable."""
    crop_clean = str(crop_name or "").strip()
    if not crop_clean or context_service._is_missing_text(crop_clean):
        return {
            "has_live": False,
            "data_mode": "missing_crop",
            "context_line": "Live mandi price unavailable (farmer crop not specified in profile).",
            "direct_reply": (
                "దయచేసి మీ ప్రొఫైల్‌లో పంట పేరు నమోదు చేయండి లేదా పంట పేరు అడగండి, అప్పుడే ప్రత్యక్ష మండి ధరలు చూడగలము."
                if lang == "te" else
                "No crop is saved in your profile yet. Please complete your crop in Edit Profile or mention the crop name to check mandi prices."
            ),
        }

    try:
        mp = market_price.get_market_price(crop_clean, location=str(location or ""))
    except Exception as exc:
        logger.warning("Chat mandi lookup failed for %s: %s", crop_clean, exc)
        mp = {"available": False}

    if mp and mp.get("available") and mp.get("data_mode") == "live":
        mkts = mp.get("nearest_markets") or []
        top_mkt = mkts[0] if mkts else {}
        mkt_name = top_mkt.get("market", "AGMARKNET")
        rep_date = top_mkt.get("reported_date", "latest")
        modal = mp.get("modal_price")
        unit = mp.get("unit", "per quintal")
        ctx_line = (
            f"LIVE AGMARKNET price for {crop_clean}: modal ₹{modal} {unit} at {mkt_name} (date: {rep_date})."
        )
        direct = (
            f"ప్రత్యక్ష AGMARKNET ధర ({crop_clean} - {mkt_name}, తేదీ: {rep_date}): క్వింటాల్ ₹{modal}."
            if lang == "te" else
            f"Live AGMARKNET mandi price for {crop_clean} at {mkt_name} ({rep_date}): ₹{modal} {unit} "
            f"(min ₹{mp.get('min_price')}, max ₹{mp.get('max_price')})."
        )
        return {"has_live": True, "data_mode": "live", "context_line": ctx_line, "direct_reply": direct}

    if mp and mp.get("available") and mp.get("data_mode") == "historical":
        mkts = mp.get("nearest_markets") or []
        top_mkt = mkts[0] if mkts else {}
        rep_date = top_mkt.get("reported_date", "past date")
        modal = mp.get("modal_price")
        mkt_name = top_mkt.get("market", "historical record")
        ctx_line = (
            f"Live mandi feed is UNAVAILABLE. Only dated historical reference exists for {crop_clean}: "
            f"₹{modal}/quintal at {mkt_name} on {rep_date} (NOT live)."
        )
        direct = (
            f"ప్రస్తుతం {crop_clean} ప్రత్యక్ష మండి ధరలు అందుబాటులో లేవు. చివరి చారిత్రక రికార్డు ({mkt_name}, {rep_date}): ₹{modal}/క్వింటాల్ మాత్రమే (లైవ్ ధర కాదు)."
            if lang == "te" else
            f"Live mandi prices for {crop_clean} are currently unavailable (API key offline or feed down). "
            f"The only available reference is a historical record from {mkt_name} on {rep_date}: ₹{modal}/quintal (not a live price)."
        )
        return {"has_live": False, "data_mode": "historical", "context_line": ctx_line, "direct_reply": direct}

    return {
        "has_live": False,
        "data_mode": "unavailable",
        "context_line": f"Live mandi price for {crop_clean} is UNAVAILABLE (data.gov.in key not configured or returned no live records).",
        "direct_reply": (
            f"ప్రస్తుతం {crop_clean} ప్రత్యక్ష మండి ధర సమాచారం అందుబాటులో లేదు (DATA_GOV_API_KEY లేదా ప్రభుత్వ ఫీడ్ అందుబాటులో లేదు)."
            if lang == "te" else
            f"Live mandi price data for {crop_clean} is currently unavailable (official data.gov.in feed not configured or returned no records). I cannot report a live market rate without real data."
        ),
    }


def _profile_field_display(profile: Dict[str, Any], key: str) -> str:
    val = profile.get(key)
    if val is None or context_service._is_missing_text(val):
        return "Not provided"
    return str(val).strip()


def extract_stated_season(message: str, history: Any = None) -> str:
    """Detect Kharif/Rabi/Zaid season explicitly stated in the current message or recent chat history."""
    texts = [str(message or "")]
    if isinstance(history, list):
        for item in reversed(history[-4:]):
            if (item or {}).get("role") == "user":
                texts.append(str((item or {}).get("content") or ""))
    for txt in texts:
        low = txt.lower()
        if "rabi" in low or "రబీ" in low:
            return "Rabi"
        if "kharif" in low or "ఖరీఫ్" in low:
            return "Kharif"
        if "zaid" in low or "జైద్" in low:
            return "Zaid"
    return ""


def _build_zone_suitability_context(profile: Dict[str, Any]) -> str:
    """Summarize documented crop suitability for the farmer's location/soil/season/water without network calls."""
    loc = _profile_field_display(profile, "location")
    dist = _profile_field_display(profile, "district")
    soil = _profile_field_display(profile, "soil_type")
    season = _profile_field_display(profile, "season")
    water = _profile_field_display(profile, "water_availability")
    if loc == "Not provided" and dist == "Not provided":
        return "Zone suitability: Waiting for farm location."
    if soil == "Not provided" and season == "Not provided":
        return "Zone suitability: Waiting for soil type or season."

    try:
        ph_val = float(profile.get("soil_ph")) if profile.get("soil_ph") not in (None, "") else None
    except (TypeError, ValueError):
        ph_val = None

    suit_list, excl_list = [], []
    for crop in crop_advisor_service.CATALOG_CROPS:
        res = crop_advisor_service.evaluate_crop_suitability(
            crop=crop,
            district="" if dist == "Not provided" else dist,
            location="" if loc == "Not provided" else loc,
            soil="" if soil == "Not provided" else soil,
            season="" if season == "Not provided" else season,
            water="" if water == "Not provided" else water,
            soil_ph=ph_val,
        )
        if res.get("suitable"):
            suit_list.append(f"{res['crop']} ({res.get('suitability_score', 0)}%)")
        else:
            excl_list.append(f"{res['crop']} ({res.get('reason', 'unsuitable')})")

    suit_txt = ", ".join(suit_list[:6]) if suit_list else "None matched"
    excl_txt = "; ".join(excl_list[:4]) if excl_list else "None"
    return (
        f"Zone suitability summary ({crop_advisor_service.resolve_agro_zone(district='' if dist == 'Not provided' else dist, location='' if loc == 'Not provided' else loc)}, season={season}): "
        f"Suitable=[{suit_txt}]. Excluded=[{excl_txt}]."
    )


def build_chat_system_prompt(
    *,
    profile: Dict[str, Any],
    requested_language: str,
    rag_section: str,
    weather_summary: str,
    forecast_summary: str,
    mandi_context: str,
) -> str:
    """Construct LLM system prompt using ONLY actual profile values (zero silent defaults)."""
    crop_disp = _profile_field_display(profile, "crop_type")
    soil_disp = _profile_field_display(profile, "soil_type")
    ph_disp = _profile_field_display(profile, "soil_ph")
    water_disp = _profile_field_display(profile, "water_availability")
    irrig_disp = _profile_field_display(profile, "irrigation_method")
    season_disp = _profile_field_display(profile, "season")
    acres_disp = _profile_field_display(profile, "land_size_acres")
    loc_disp = _profile_field_display(profile, "location")
    name_disp = _profile_field_display(profile, "name")
    missing = context_service.compute_missing_profile_fields(profile)
    zone_suit = _build_zone_suitability_context(profile)

    return (
        "You are an expert agricultural scientist AI for A Multi-Factor Decision Support Framework for Optimizing Crop Selection and Farm Productivity.\n"
        f"Reply in {'Telugu' if requested_language == 'te' else 'English'}. The farmer may mix Telugu and English; reply in {'Telugu' if requested_language == 'te' else 'English'}.\n"
        "CRITICAL: Answer directly and concisely (under 4 sentences). Do NOT output greetings unless greeted, and NEVER emit <think> tags, reasoning, or system text.\n"
        "CRITICAL STRICT DATA RULE: Use ONLY the farmer profile values below. NEVER assume, guess, or invent a crop (never say 'your wheat crop' or 'rice' if Crop is 'Not provided' or another crop). "
        "If the farmer states a season or detail in conversation (e.g. 'its rabi'), answer immediately using that stated season and their profile instead of telling them to fill Edit Profile first.\n"
        "CRITICAL CITATION & DOSE RULE: When retrieved excerpts exist, cite [Source: document, Page N]. NEVER invent pesticide dosages not written in retrieved sources.\n\n"
        f"{rag_section}"
        "LOGGED-IN FARMER PROFILE (AUTHORITATIVE SQLITE CONTEXT):\n"
        f"- Name: {name_disp}\n"
        f"- Crop grown: {crop_disp}\n"
        f"- Soil Type: {soil_disp}\n"
        f"- Soil pH: {ph_disp}\n"
        f"- Water Availability: {water_disp}\n"
        f"- Water Source / Irrigation: {irrig_disp}\n"
        f"- Season: {season_disp}\n"
        f"- Land Size (acres): {acres_disp}\n"
        f"- Location: {loc_disp}\n"
        f"- Missing profile fields: {', '.join(missing) if missing else 'None'}\n"
        f"- {zone_suit}\n"
        f"- Current Weather: {weather_summary}\n"
        f"- 7-Day Forecast:\n{forecast_summary}\n"
        f"- Mandi context: {mandi_context}\n\n"
        "INSTRUCTIONS FOR MANDI QUESTIONS:\n"
        "- Only quote a live market price if Mandi context says 'LIVE AGMARKNET price'. Otherwise state clearly that live mandi pricing is currently unavailable.\n"
        "INSTRUCTIONS FOR CROP RECOMMENDATION QUESTIONS:\n"
        "- Compare suitable vs excluded crops from the Zone suitability summary above along with the farmer's actual soil, pH, water, season, and acreage. If their currently saved crop is listed in Excluded, politely note why and recommend the top 1-2 suitable crops instead.\n"
    )


def profile_aware_crop_recommendation_fallback(
    profile: Dict[str, Any],
    lang: str = "en",
) -> str:
    """Recommend crops strictly from real saved profile attributes without defaulting missing fields."""
    soil = _profile_field_display(profile, "soil_type").lower()
    loc = _profile_field_display(profile, "location")
    water = _profile_field_display(profile, "water_availability").lower()
    season = _profile_field_display(profile, "season").lower()
    ph = profile.get("soil_ph")
    acres = profile.get("land_size_acres")

    missing = [
        f for f, v in (
            ("location", loc),
            ("soil_type", soil),
            ("water_availability", water),
        )
        if v == "Not provided"
    ]
    if missing:
        if lang == "te":
            return f"మీ భూమికి సరైన పంట సూచన కోసం దయచేసి Edit Profile లో {', '.join(missing)} వివరాలు పూర్తి చేయండి."
        return f"To recommend crops accurately for your land, please complete {', '.join(missing)} in Edit Profile first."

    ph_txt = f"pH {ph}" if ph not in (None, "") else "soil pH not recorded"
    acres_txt = f"{acres} acres" if acres not in (None, "") else "land size not recorded"
    season_txt = season if season != "not provided" else "current season"

    dist = _profile_field_display(profile, "district")
    try:
        ph_val = float(ph) if ph not in (None, "") else None
    except (TypeError, ValueError):
        ph_val = None

    suitable_crops = []
    for crop in crop_advisor_service.CATALOG_CROPS:
        res = crop_advisor_service.evaluate_crop_suitability(
            crop=crop,
            district="" if dist == "Not provided" else dist,
            location=loc,
            soil=soil,
            season="" if season == "not provided" else season,
            water=water,
            soil_ph=ph_val,
        )
        if res.get("suitable"):
            suitable_crops.append(res)
    suitable_crops.sort(key=lambda r: r.get("suitability_score", 0), reverse=True)

    if suitable_crops:
        top_names = [r["crop"] for r in suitable_crops[:3]]
        c_list = ", ".join(top_names)
        if lang == "te":
            return (
                f"మీ {loc} ప్రాంతంలోని {soil} నేల ({ph_txt}), {water} నీటి వసతి, {season_txt} ({acres_txt}) ఆధారంగా "
                f"{c_list} పంటలు అనుకూలంగా ఉంటాయి. మీ జిల్లాకు తగిన విత్తన రకం కోసం స్థానిక RSK అధికారితో ధృవీకరించుకోండి."
            )
        return (
            f"For your {loc} farm ({soil} soil, {ph_txt}, {water} water availability, {season_txt}, {acres_txt}), "
            f"strong documented options are {c_list}. Confirm the best variety for your mandal with your local RSK officer."
        )

    if "alluvial" in soil or "loamy" in soil or "clay" in soil:
        if "low" in water:
            c1, c2 = ("Groundnut", "Greengram (Mung)"), ("వేరుశనగ", "పెసలు")
        elif "high" in water:
            c1, c2 = ("Paddy (Rice)", "Maize"), ("వరి", "మొక్కజొన్న")
        else:
            c1, c2 = ("Maize", "Groundnut"), ("మొక్కజొన్న", "వేరుశనగ")
    elif "black" in soil:
        c1, c2 = ("Cotton", "Sorghum / Chickpea"), ("పత్తి", "జొన్న / శనగ")
    elif "red" in soil or "sandy" in soil:
        c1, c2 = ("Groundnut", "Pearl Millet (Bajra)"), ("వేరుశనగ", "సజ్జలు")
    else:
        c1, c2 = ("Maize", "Pulses"), ("మొక్కజొన్న", "పప్పుధాన్యాలు")

    if lang == "te":
        return (
            f"మీ {loc} ప్రాంతంలోని {soil} నేల ({ph_txt}), {water} నీటి వసతి, {season_txt}, {acres_txt} వివరాల ఆధారంగా "
            f"{c1[1]} లేదా {c2[1]} సరిపోతాయి. (గమనిక: ఇది ప్రాథమిక అంచనా — మీ జిల్లా జోన్ డేటా కోసం స్థానిక RSK ను సంప్రదించండి.)"
        )
    return (
        f"Based on your {loc} location, {soil} soil ({ph_txt}), {water} water availability, {season_txt} ({acres_txt}), "
        f"{c1[0]} or {c2[0]} are reasonable candidates to check with your local RSK officer. (UNVERIFIED rule fallback until zone suitability CSV is supplied.)"
    )
