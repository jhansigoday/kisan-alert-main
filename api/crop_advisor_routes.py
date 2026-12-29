"""Flask Blueprint for documented CSV-driven /api/advisor/compare and /api/advisor/profit."""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from flask import Blueprint, jsonify, request

import context_service
import crop_advisor_service
import storage

logger = logging.getLogger(__name__)

crop_advisor_bp = Blueprint("crop_advisor_routes", __name__)


def _extract_farmer_profile() -> Optional[Dict[str, Any]]:
    tok = (request.headers.get("X-Farmer-Token") or "").strip()
    if not tok:
        auth = (request.headers.get("Authorization") or "").strip()
        if auth.lower().startswith("bearer "):
            tok = auth[7:].strip()
    if not tok:
        return None
    phone = storage.get_phone_for_farmer_token(tok)
    return storage.get_farmer(phone) if phone else None


def _to_float_or_none(val: Any) -> Optional[float]:
    try:
        if val in (None, ""):
            return None
        return float(val)
    except (TypeError, ValueError):
        return None


def _resolve_inputs(payload: Dict[str, Any]) -> Dict[str, Any]:
    farmer = _extract_farmer_profile() or {}
    location = str(payload.get("location") or farmer.get("location") or "").strip()
    district = str(payload.get("district") or farmer.get("district") or "").strip()
    soil = str(payload.get("soil_type") or farmer.get("soil_type") or "").strip()
    water = str(payload.get("water_availability") or farmer.get("water_availability") or "").strip()
    season = str(payload.get("season") or farmer.get("season") or "").strip()
    soil_ph = _to_float_or_none(payload.get("soil_ph") if payload.get("soil_ph") not in (None, "") else farmer.get("soil_ph"))
    acres = _to_float_or_none(payload.get("acres") if payload.get("acres") not in (None, "") else (payload.get("land_size") if payload.get("land_size") not in (None, "") else farmer.get("land_size_acres")))
    lat = _to_float_or_none(payload.get("lat") if payload.get("lat") not in (None, "") else farmer.get("latitude"))
    lon = _to_float_or_none(payload.get("lon") if payload.get("lon") not in (None, "") else farmer.get("longitude"))
    lang = str(payload.get("lang") or payload.get("language") or farmer.get("preferred_language") or "en").strip().lower()
    if lang not in ("en", "te"):
        lang = "en"

    weather_data = None
    if lat is not None and lon is not None:
        try:
            weather_data = context_service.fetch_environmental_weather(lat, lon, timeout=4.0)
        except Exception:
            weather_data = None

    missing_fields = []
    if not (location or district):
        missing_fields.append("location")
    if not soil:
        missing_fields.append("soil_type")
    if not water:
        missing_fields.append("water_availability")
    if not season:
        missing_fields.append("season")
    if acres is None or acres <= 0:
        missing_fields.append("land_size_acres")

    return {
        "farmer_authenticated": bool(farmer),
        "location": location,
        "district": district,
        "soil": soil,
        "water": water,
        "season": season,
        "soil_ph": soil_ph,
        "acres": acres,
        "lat": lat,
        "lon": lon,
        "weather_data": weather_data,
        "lang": lang,
        "missing_fields": missing_fields,
    }


@crop_advisor_bp.route("/api/advisor/compare", methods=["POST", "GET"])
def advisor_compare():
    payload = request.get_json(silent=True) or {}
    if request.method == "GET":
        payload = {**dict(request.args), **payload}
    inputs = _resolve_inputs(payload)

    selected_crops = payload.get("selected_crops") or payload.get("crops")
    if isinstance(selected_crops, str):
        selected_crops = [c.strip() for c in selected_crops.split(",") if c.strip()]
    if not isinstance(selected_crops, list) or not selected_crops:
        selected_crops = list(crop_advisor_service.CATALOG_CROPS)

    report = crop_advisor_service.evaluate_advisor_crops(
        crops=selected_crops,
        district=inputs["district"],
        location=inputs["location"],
        soil=inputs["soil"],
        season=inputs["season"],
        water=inputs["water"],
        soil_ph=inputs["soil_ph"],
        acres=inputs["acres"],
        custom_cost_per_acre=_to_float_or_none(payload.get("custom_cost_per_acre")),
        custom_yield_qtl_per_acre=_to_float_or_none(payload.get("custom_yield_qtl_per_acre")),
        custom_price_per_qtl=_to_float_or_none(payload.get("custom_price_per_qtl")),
        custom_output_qtl=_to_float_or_none(payload.get("custom_output_qtl")),
        weather_data=inputs.get("weather_data"),
    )
    report["missing_fields"] = inputs["missing_fields"]
    report["weather_context"] = (
        {
            "temp_c": inputs["weather_data"].get("temp_c"),
            "rainfall_7d_mm": inputs["weather_data"].get("rainfall_7d_mm"),
            "condition": inputs["weather_data"].get("condition"),
            "source": inputs["weather_data"].get("source", "Open-Meteo"),
        }
        if isinstance(inputs.get("weather_data"), dict) and inputs["weather_data"].get("state") in ("loaded", "cached")
        else None
    )
    report["lang"] = inputs["lang"]

    is_te = inputs["lang"] == "te"
    if report["suitability_verification"] == "UNVERIFIED":
        report["unverified_notice"] = (
            "UNVERIFIED: crop_suitability.csv లోని నియమాలు ఇంకా అధికారిక ANGRAU/ICAR ఆధారాలతో ధృవీకరించబడలేదు."
            if is_te else
            "UNVERIFIED: Suitability entries in data/crop_suitability.csv need regional source verification."
        )
    else:
        report["unverified_notice"] = ""

    if report["economics_source_missing"]:
        report["economics_notice"] = (
            "data/crop_economics.csv లో ఆధారం (source) లేని పంటలకు 'no cost data' చూపబడుతోంది."
            if is_te else
            "Crops missing a documented source in data/crop_economics.csv show 'no cost data' instead of invented figures."
        )
    else:
        report["economics_notice"] = ""

    return jsonify(report)


@crop_advisor_bp.route("/api/advisor/profit", methods=["POST", "GET"])
def advisor_profit():
    payload = request.get_json(silent=True) or {}
    if request.method == "GET":
        payload = {**dict(request.args), **payload}
    inputs = _resolve_inputs(payload)

    selected_crops = payload.get("crops")
    if isinstance(selected_crops, str):
        selected_crops = [c.strip() for c in selected_crops.split(",") if c.strip()]
    if not isinstance(selected_crops, list) or not selected_crops:
        selected_crops = list(crop_advisor_service.CATALOG_CROPS)

    report = crop_advisor_service.evaluate_advisor_crops(
        crops=selected_crops,
        district=inputs["district"],
        location=inputs["location"],
        soil=inputs["soil"],
        season=inputs["season"],
        water=inputs["water"],
        soil_ph=inputs["soil_ph"],
        acres=inputs["acres"],
        custom_cost_per_acre=_to_float_or_none(payload.get("custom_cost_per_acre")),
        custom_yield_qtl_per_acre=_to_float_or_none(payload.get("custom_yield_qtl_per_acre")),
        custom_price_per_qtl=_to_float_or_none(payload.get("custom_price_per_qtl")),
        custom_output_qtl=_to_float_or_none(payload.get("custom_output_qtl")),
        weather_data=inputs.get("weather_data"),
    )
    report["missing_fields"] = inputs["missing_fields"]
    report["weather_context"] = (
        {
            "temp_c": inputs["weather_data"].get("temp_c"),
            "rainfall_7d_mm": inputs["weather_data"].get("rainfall_7d_mm"),
            "condition": inputs["weather_data"].get("condition"),
            "source": inputs["weather_data"].get("source", "Open-Meteo"),
        }
        if isinstance(inputs.get("weather_data"), dict) and inputs["weather_data"].get("state") in ("loaded", "cached")
        else None
    )
    report["lang"] = inputs["lang"]
    return jsonify(report)


@crop_advisor_bp.route("/api/advisor/verify-from-docs", methods=["POST", "GET"])
def advisor_verify_from_docs():
    """Verify crop_suitability.csv against real PDF/TXT documents present in knowledge/."""
    import doc_verifier

    dry_run = str(request.args.get("dry_run", "")).strip().lower() in ("1", "true", "yes")
    if request.method == "GET":
        dry_run = True
    res = doc_verifier.verify_suitability_csv_from_docs(dry_run=dry_run)
    return jsonify(res), (200 if res.get("ok") else 400)
