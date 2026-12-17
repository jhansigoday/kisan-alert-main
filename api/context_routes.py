"""Flask Blueprint for authoritative /api/me/context and /api/env/context endpoints."""

from __future__ import annotations

import logging
from flask import Blueprint, jsonify, request

import context_service
import storage

logger = logging.getLogger(__name__)

context_bp = Blueprint("context_routes", __name__)


def _extract_farmer_token() -> str:
    tok = (request.headers.get("X-Farmer-Token") or "").strip()
    if tok:
        return tok
    auth = (request.headers.get("Authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return ""


@context_bp.route("/api/me/context", methods=["GET"])
def me_context():
    """Return logged-in farmer context (SQLite profile + geocoded coords + 3h-cached weather)."""
    token = _extract_farmer_token()
    phone = storage.get_phone_for_farmer_token(token) if token else None
    if not phone:
        return jsonify({"error": "Farmer login session required."}), 401

    force_refresh = request.args.get("refresh", "").strip().lower() in ("1", "true", "yes")
    ctx = context_service.build_farmer_context(phone, force_refresh=force_refresh, timeout=8.0)
    if not ctx:
        return jsonify({"error": "Farmer profile not found."}), 404
    return jsonify(ctx)


@context_bp.route("/api/env/context", methods=["GET"])
def env_context():
    """
    Environmental Data Sources endpoint returning explicit states:
    - 'loaded' (with last_updated)
    - 'cached' (3h SQLite cache)
    - 'missing_profile_data' (with missing_fields list)
    - 'failed' (with error_reason)
    """
    token = _extract_farmer_token()
    phone = storage.get_phone_for_farmer_token(token) if token else None
    force_refresh = request.args.get("refresh", "").strip().lower() in ("1", "true", "yes")

    if phone:
        ctx = context_service.build_farmer_context(phone, force_refresh=force_refresh, timeout=8.0)
        if ctx:
            return jsonify(ctx)

    # Unauthenticated / no saved profile -> explicit missing_profile_data state, zero fake values
    return jsonify(
        {
            "profile_complete": False,
            "missing_fields": ["farmer_login", "location", "crop_type", "soil_type", "water_availability", "season", "land_size_acres"],
            "environmental": {
                "state": "missing_profile_data",
                "weather_state": "missing_profile_data",
                "cached": False,
                "last_updated": None,
                "error_reason": "Sign in or complete your farm profile to load local environmental data.",
                "temp_c": None,
                "humidity_pct": None,
                "rainfall_7d_mm": None,
                "source": "Farmer Profile + Open-Meteo",
            },
        }
    )


@context_bp.route("/api/geocode/reverse", methods=["GET"])
def geocode_reverse():
    """Reverse-geocode GPS lat/lon to district/mandal/village/state without unsafe browser headers."""
    try:
        lat = float(request.args.get("lat"))
        lon = float(request.args.get("lon"))
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid or missing 'lat'/'lon' parameters."}), 400
    res = context_service.reverse_geocode_coords(lat, lon, timeout=6.0)
    if not res:
        return jsonify({"error": "Reverse geocoding unavailable"}), 502
    return jsonify(res)
