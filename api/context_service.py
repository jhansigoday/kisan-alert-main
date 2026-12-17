"""
api/context_service.py — Authoritative SQLite farmer context, one-time location geocoding
(Open-Meteo primary -> Nominatim fallback with User-Agent & 1 req/s rate limit), and
3-hour SQLite-cached Open-Meteo environmental weather fetcher.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from typing import Any, Dict, List, Optional

import requests

import storage
import weather_alert

logger = logging.getLogger(__name__)

OPEN_METEO_GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
NOMINATIM_SEARCH_URL = "https://nominatim.openstreetmap.org/search"
NOMINATIM_USER_AGENT = "KisanAlert-CropDecisionSupport/1.0 (https://github.com/jhansigoday/kisan-alert-main)"

_NOMINATIM_LOCK = threading.Lock()
_LAST_NOMINATIM_TS = 0.0

_PLACEHOLDER_VALUES = {"", "unknown", "unspecified", "not provided", "none", "null"}


def _is_missing_text(val: Any) -> bool:
    s = str(val or "").strip().lower()
    if s in _PLACEHOLDER_VALUES:
        return True
    # Treat comma-only/punctuation-only strings like ", , " as missing
    return not bool(re.sub(r"[\s,;._-]+", "", s))


def extract_district_mandal(profile: Dict[str, Any]) -> Dict[str, str]:
    district = str(profile.get("district") or "").strip()
    mandal = str(profile.get("mandal") or "").strip()
    location = str(profile.get("location") or "").strip()
    parts = [p.strip() for p in location.split(",") if not _is_missing_text(p)]
    if not district and len(parts) >= 2:
        district = parts[-2]
    elif not district and len(parts) == 1:
        district = parts[0]
    if not mandal and len(parts) >= 3:
        mandal = parts[-3]
    return {"district": district, "mandal": mandal}


def compute_missing_profile_fields(profile: Dict[str, Any]) -> List[str]:
    """Identify required farmer profile fields that are missing (no silent defaults)."""
    missing: List[str] = []
    if _is_missing_text(profile.get("name")):
        missing.append("name")
    if _is_missing_text(profile.get("location")):
        missing.append("location")
    if _is_missing_text(profile.get("crop_type")):
        missing.append("crop_type")
    if _is_missing_text(profile.get("soil_type")):
        missing.append("soil_type")
    if _is_missing_text(profile.get("water_availability")):
        missing.append("water_availability")
    if _is_missing_text(profile.get("season")):
        missing.append("season")

    land = profile.get("land_size_acres")
    try:
        if land is None or float(land) <= 0:
            missing.append("land_size_acres")
    except (TypeError, ValueError):
        missing.append("land_size_acres")

    return missing


def _nominatim_throttle() -> None:
    global _LAST_NOMINATIM_TS
    with _NOMINATIM_LOCK:
        now = time.monotonic()
        elapsed = now - _LAST_NOMINATIM_TS
        if _LAST_NOMINATIM_TS > 0 and elapsed < 1.0:
            time.sleep(1.0 - elapsed)
        _LAST_NOMINATIM_TS = time.monotonic()


def _geocode_queries_from_location(location: str) -> List[str]:
    parts = [p.strip() for p in str(location or "").split(",") if not _is_missing_text(p)]
    if not parts:
        return []
    candidates: List[str] = [", ".join(parts)]
    if len(parts) >= 2:
        candidates.append(", ".join(parts[-2:]))
    if len(parts) >= 1 and parts[0] not in candidates:
        candidates.append(parts[0])
    # Also try stripping admin suffixes like "Urban Mandal" / "Rural Mandal" / "Mandal" / "District"
    # only when parts[0] actually contains one of those suffixes (keeps query list compact).
    cleaned_first = re.sub(r"\b(urban\s+mandal|rural\s+mandal|mandal|district)\b", "", parts[0], flags=re.IGNORECASE).strip()
    if cleaned_first and cleaned_first.lower() != parts[0].lower():
        if len(parts) >= 2:
            candidates.append(f"{cleaned_first}, {parts[-1]}")
        candidates.append(cleaned_first)
    # Deduplicate preserving order
    seen = set()
    out = []
    for c in candidates:
        low = c.lower()
        if low not in seen:
            seen.add(low)
            out.append(c)
    return out


def reverse_geocode_coords(lat: float, lon: float, timeout: float = 6.0) -> Optional[Dict[str, str]]:
    """Reverse-geocode GPS coordinates via Nominatim (server-side User-Agent + 1 req/s throttle)."""
    try:
        _nominatim_throttle()
        resp = requests.get(
            "https://nominatim.openstreetmap.org/reverse",
            params={"lat": float(lat), "lon": float(lon), "format": "json", "accept-language": "en"},
            headers={"User-Agent": NOMINATIM_USER_AGENT},
            timeout=timeout,
        )
        if resp.status_code != 200:
            logger.warning("Nominatim reverse HTTP %s for (%s,%s): %s", resp.status_code, lat, lon, resp.text[:250])
            return None
        data = resp.json() or {}
        addr = data.get("address") or {}
        state = str(addr.get("state") or "").strip()
        raw_district = str(addr.get("state_district") or addr.get("county") or addr.get("district") or addr.get("city") or "").strip()
        district = re.sub(r"\s+district$", "", raw_district, flags=re.IGNORECASE).strip()
        mandal = str(addr.get("suburb") or addr.get("city_district") or addr.get("municipality") or "").strip()
        village = str(addr.get("village") or addr.get("town") or addr.get("city") or addr.get("suburb") or "").strip()
        pin = str(addr.get("postcode") or "").strip()
        parts = []
        for piece in (village or mandal, district, state):
            if piece and not any(piece.lower() == p.lower() for p in parts):
                parts.append(piece)
        return {
            "state": state,
            "district": district,
            "mandal": mandal,
            "village": village,
            "pin": pin,
            "location": ", ".join(parts),
        }
    except (requests.RequestException, ValueError, TypeError) as exc:
        logger.warning("Reverse geocoding error for (%s,%s): %s", lat, lon, exc)
        return None


def geocode_location(location: str, timeout: float = 8.0) -> Optional[Dict[str, Any]]:
    """
    Geocode a location string once using Open-Meteo Geocoding API,
    falling back to Nominatim (User-Agent + 1 req/s rate limit).
    """
    queries = _geocode_queries_from_location(location)
    if not queries:
        return None

    # 1. Primary: Open-Meteo Geocoding API
    for q in queries:
        try:
            resp = requests.get(
                OPEN_METEO_GEOCODE_URL,
                params={"name": q, "count": 1, "language": "en", "format": "json"},
                timeout=timeout,
            )
            if resp.status_code != 200:
                logger.warning(
                    "Open-Meteo geocoding HTTP %s for %r: %s",
                    resp.status_code,
                    q,
                    resp.text[:250],
                )
                continue
            data = resp.json() or {}
            results = (data.get("results") or []) if isinstance(data, dict) else []
            if results:
                hit = results[0]
                return {
                    "latitude": float(hit["latitude"]),
                    "longitude": float(hit["longitude"]),
                    "district": str(hit.get("admin2") or hit.get("name") or "").strip(),
                    "provider": "open_meteo_geocoding",
                }
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            logger.warning("Open-Meteo geocoding error for %r: %s", q, exc)

    # 2. Fallback: Nominatim with User-Agent & 1 req/sec throttle
    for q in queries:
        try:
            _nominatim_throttle()
            resp = requests.get(
                NOMINATIM_SEARCH_URL,
                params={"q": q, "format": "json", "limit": 1},
                headers={"User-Agent": NOMINATIM_USER_AGENT},
                timeout=timeout,
            )
            if resp.status_code != 200:
                logger.warning(
                    "Nominatim geocoding HTTP %s for %r: %s",
                    resp.status_code,
                    q,
                    resp.text[:250],
                )
                continue
            items = resp.json() or []
            if isinstance(items, list) and items:
                hit = items[0]
                return {
                    "latitude": float(hit["lat"]),
                    "longitude": float(hit["lon"]),
                    "district": "",
                    "provider": "nominatim",
                }
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            logger.warning("Nominatim geocoding error for %r: %s", q, exc)

    return None


def fetch_environmental_weather(
    lat: float,
    lon: float,
    lang: str = "en",
    *,
    force_refresh: bool = False,
    timeout: float = 8.0,
) -> Dict[str, Any]:
    """
    Return real Open-Meteo rainfall & temperature for farmer coords,
    using the 3-hour SQLite cache when available. Never invents numbers on failure.
    """
    if not force_refresh:
        cached = storage.get_cached_weather(lat, lon, max_age_hours=3.0)
        if cached and isinstance(cached.get("payload"), dict):
            payload = cached["payload"]
            return {
                "state": "cached",
                "cached": True,
                "last_updated": cached["fetched_at"],
                "age_minutes": cached.get("age_minutes"),
                "source": "Open-Meteo (cached)",
                "temp_c": payload.get("temp_c"),
                "humidity_pct": payload.get("humidity_pct"),
                "rainfall_7d_mm": payload.get("rainfall_7d_mm"),
                "condition": payload.get("condition", ""),
                "forecast": payload.get("forecast", []),
            }

    try:
        resp = requests.get(
            weather_alert.OPEN_METEO_URL,
            params={
                "latitude": float(lat),
                "longitude": float(lon),
                "current": "temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m,wind_direction_10m,pressure_msl,visibility",
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,sunrise,sunset,uv_index_max,precipitation_sum,precipitation_probability_max",
                "timezone": "auto",
            },
            timeout=timeout,
        )
        if resp.status_code != 200:
            body_preview = (resp.text or "")[:250]
            logger.warning("Open-Meteo HTTP %s (%s,%s): %s", resp.status_code, lat, lon, body_preview)
            return {
                "state": "failed",
                "cached": False,
                "last_updated": None,
                "error_reason": f"Open-Meteo HTTP {resp.status_code}",
                "temp_c": None,
                "humidity_pct": None,
                "rainfall_7d_mm": None,
                "forecast": [],
            }

        raw = resp.json() or {}
        current = raw.get("current") or {}
        daily = raw.get("daily") or {}
        dates = daily.get("time") or []
        rain_sums = daily.get("precipitation_sum") or []
        rain_probs = daily.get("precipitation_probability_max") or []
        t_maxs = daily.get("temperature_2m_max") or []
        t_mins = daily.get("temperature_2m_min") or []

        forecast: List[Dict[str, Any]] = []
        for idx, d in enumerate(dates[:7]):
            forecast.append(
                {
                    "date": d,
                    "rain_mm": float(rain_sums[idx]) if idx < len(rain_sums) and rain_sums[idx] is not None else 0.0,
                    "rain_prob": float(rain_probs[idx]) if idx < len(rain_probs) and rain_probs[idx] is not None else 0.0,
                    "temp_max_c": float(t_maxs[idx]) if idx < len(t_maxs) and t_maxs[idx] is not None else None,
                    "temp_min_c": float(t_mins[idx]) if idx < len(t_mins) and t_mins[idx] is not None else None,
                }
            )

        temp_c = float(current["temperature_2m"]) if current.get("temperature_2m") is not None else None
        humidity_pct = float(current["relative_humidity_2m"]) if current.get("relative_humidity_2m") is not None else None
        rain_7d_mm = round(sum(float(d.get("rain_mm") or 0.0) for d in forecast), 1) if forecast else None
        cond_info = weather_alert.wmo_to_condition_info(current.get("weather_code"))
        cond_name = cond_info["name"]

        cache_payload = {
            "temp_c": temp_c,
            "humidity_pct": humidity_pct,
            "rainfall_7d_mm": rain_7d_mm,
            "condition": cond_name,
            "forecast": forecast,
        }
        saved_at = storage.save_cached_weather(lat, lon, cache_payload)
        return {
            "state": "loaded",
            "cached": False,
            "last_updated": saved_at,
            "source": "Open-Meteo (live)",
            "temp_c": temp_c,
            "humidity_pct": humidity_pct,
            "rainfall_7d_mm": rain_7d_mm,
            "condition": cond_name,
            "forecast": forecast,
        }
    except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
        logger.warning("Open-Meteo weather fetch failed for (%s, %s): %s", lat, lon, exc)
        return {
            "state": "failed",
            "cached": False,
            "last_updated": None,
            "error_reason": str(exc),
            "temp_c": None,
            "humidity_pct": None,
            "rainfall_7d_mm": None,
            "forecast": [],
        }


def build_farmer_context(
    phone: str,
    *,
    force_refresh: bool = False,
    timeout: float = 8.0,
) -> Optional[Dict[str, Any]]:
    """Build full authoritative farmer context from SQLite, geocoding once if coords absent."""
    profile = storage.get_farmer(phone)
    if not profile:
        return None

    lat = profile.get("latitude")
    lon = profile.get("longitude")
    has_coords = lat is not None and lon is not None

    # Geocode once if coords are missing and a real location name exists
    if not has_coords and not _is_missing_text(profile.get("location")):
        geo = geocode_location(str(profile["location"]), timeout=timeout)
        if geo:
            update_fields: Dict[str, Any] = {
                "latitude": geo["latitude"],
                "longitude": geo["longitude"],
            }
            if geo.get("district") and _is_missing_text(profile.get("district")):
                update_fields["district"] = geo["district"]
            profile = storage.upsert_farmer(profile["phone"], update_fields)
            lat = profile.get("latitude")
            lon = profile.get("longitude")
            has_coords = lat is not None and lon is not None

    admin_loc = extract_district_mandal(profile)
    missing_fields = compute_missing_profile_fields(profile)
    if not has_coords and "location" not in missing_fields:
        missing_fields.append("coordinates")

    crop_str = str(profile.get("crop_type") or "").strip()
    crops_list = [crop_str] if not _is_missing_text(crop_str) else []

    if not has_coords:
        weather_info: Dict[str, Any] = {
            "state": "missing_profile_data",
            "cached": False,
            "last_updated": None,
            "error_reason": "Location coordinates unavailable.",
            "temp_c": None,
            "humidity_pct": None,
            "rainfall_7d_mm": None,
            "forecast": [],
        }
    else:
        weather_info = fetch_environmental_weather(
            float(lat),
            float(lon),
            lang=str(profile.get("preferred_language") or "en"),
            force_refresh=force_refresh,
            timeout=timeout,
        )

    if missing_fields:
        env_state = "missing_profile_data"
    else:
        env_state = weather_info["state"]

    return {
        "phone": profile["phone"],
        "name": profile.get("name", ""),
        "location": profile.get("location", ""),
        "district": admin_loc["district"],
        "mandal": admin_loc["mandal"],
        "lat": float(lat) if has_coords else None,
        "lon": float(lon) if has_coords else None,
        "soil": {
            "type": profile.get("soil_type", ""),
            "ph": profile.get("soil_ph"),
        },
        "water_source": {
            "availability": profile.get("water_availability", ""),
            "method": profile.get("irrigation_method", ""),
        },
        "season": profile.get("season", ""),
        "acreage": profile.get("land_size_acres"),
        "crops": crops_list,
        "crop_type": crop_str,
        "language": profile.get("preferred_language", "en") or "en",
        "consent": bool(profile.get("consent")),
        "opt_in": bool(profile.get("opt_in")),
        "missing_fields": missing_fields,
        "profile_complete": len(missing_fields) == 0,
        "environmental": {
            "state": env_state,
            "weather_state": weather_info.get("state"),
            "cached": bool(weather_info.get("cached")),
            "last_updated": weather_info.get("last_updated"),
            "error_reason": weather_info.get("error_reason"),
            "temp_c": weather_info.get("temp_c"),
            "humidity_pct": weather_info.get("humidity_pct"),
            "rainfall_7d_mm": weather_info.get("rainfall_7d_mm"),
            "condition": weather_info.get("condition", ""),
            "source": weather_info.get("source", "Open-Meteo"),
        },
        "weather": weather_info,
    }
