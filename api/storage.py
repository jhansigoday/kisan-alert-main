"""Lightweight SQLite storage layer for Kisan Alert (with JSON/memory fallback)."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_API_DIR = Path(__file__).resolve().parent
_DEFAULT_DB_PATH = (
    Path("/tmp/kisan_alert.db")
    if os.environ.get("VERCEL")
    else (_API_DIR / "kisan_alert.db")
)

_CORE_FARMER_COLUMNS = {
    "phone",
    "name",
    "location",
    "district",
    "mandal",
    "latitude",
    "longitude",
    "crop_type",
    "soil_type",
    "soil_ph",
    "water_availability",
    "irrigation_method",
    "season",
    "land_size_acres",
    "preferred_language",
    "consent",
    "opt_in",
    "consent_timestamp",
    "opt_in_timestamp",
    "created_at",
    "updated_at",
}

# In-memory / JSON fallbacks used ONLY when SQLite cannot be opened.
_MEM_SESSIONS: Dict[str, Dict[str, Any]] = {}
_MEM_OTPS: Dict[str, Tuple[str, float]] = {}
_MEM_FARMER_TOKENS: Dict[str, str] = {}
_MEM_RATE_BUCKETS: Dict[str, List[float]] = {}
_MEM_CALL_LOGS: List[Dict[str, Any]] = []
_MEM_FOLLOWUPS: List[Dict[str, Any]] = []
_MEM_QUERY_LOGS: List[Dict[str, Any]] = []
_MEM_WEATHER_CACHE: Dict[str, Dict[str, Any]] = {}
_MEM_MANDI_HISTORY: List[Dict[str, Any]] = []


def normalize_phone(phone: Any) -> str:
    """Normalize a phone string to canonical +91XXXXXXXXXX or last-10 digits."""
    raw = str(phone or "").strip()
    digits = "".join(ch for ch in raw if ch.isdigit())
    if not digits:
        return ""
    if len(digits) >= 10:
        return "+91" + digits[-10:]
    return digits


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_db_path() -> Path:
    """Resolve the active SQLite DB path (checks SQLITE_DB_PATH dynamically)."""
    override = os.environ.get("SQLITE_DB_PATH", "").strip()
    if override:
        return Path(override)
    return _DEFAULT_DB_PATH


def _json_profile_fallback_path() -> Path:
    if os.environ.get("VERCEL") or os.access("/tmp", os.W_OK):
        return Path("/tmp/farmer_profiles.json")
    return _API_DIR / "farmer_profiles.json"


def _json_feedback_fallback_path() -> Path:
    if os.environ.get("VERCEL") or os.access("/tmp", os.W_OK):
        return Path("/tmp/feedback_logs.json")
    return _API_DIR / "feedback_logs.json"


def _ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS farmers (
            phone TEXT PRIMARY KEY,
            name TEXT DEFAULT '',
            location TEXT DEFAULT '',
            district TEXT DEFAULT '',
            mandal TEXT DEFAULT '',
            latitude REAL,
            longitude REAL,
            crop_type TEXT DEFAULT '',
            soil_type TEXT DEFAULT '',
            soil_ph REAL,
            water_availability TEXT DEFAULT '',
            irrigation_method TEXT DEFAULT '',
            season TEXT DEFAULT '',
            land_size_acres REAL,
            preferred_language TEXT DEFAULT 'en',
            consent INTEGER NOT NULL DEFAULT 0,
            opt_in INTEGER NOT NULL DEFAULT 0,
            consent_timestamp TEXT DEFAULT '',
            opt_in_timestamp TEXT DEFAULT '',
            extra_json TEXT DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS call_sessions (
            call_sid TEXT PRIMARY KEY,
            session_type TEXT NOT NULL DEFAULT 'ivr',
            state_json TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS call_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            time TEXT NOT NULL,
            farmer TEXT DEFAULT '',
            type TEXT NOT NULL DEFAULT 'ivr',
            risk TEXT DEFAULT '',
            outcome TEXT DEFAULT '',
            duration REAL DEFAULT 0.0,
            language TEXT DEFAULT 'en',
            latency_json TEXT DEFAULT '{}',
            meta_json TEXT DEFAULT '{}',
            simulated INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            query_id TEXT DEFAULT '',
            farmer_phone TEXT DEFAULT '',
            rating INTEGER,
            comment TEXT DEFAULT '',
            timestamp TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS followups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            farmer_phone TEXT NOT NULL,
            crop TEXT DEFAULT '',
            disease TEXT DEFAULT '',
            advisory_time TEXT NOT NULL,
            followup_time TEXT DEFAULT '',
            improved INTEGER,
            response_text TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            simulated INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS query_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            time TEXT NOT NULL,
            farmer_phone TEXT DEFAULT '',
            channel TEXT NOT NULL DEFAULT 'chat',
            question TEXT DEFAULT '',
            answer_preview TEXT DEFAULT '',
            language TEXT DEFAULT 'en',
            sources_json TEXT DEFAULT '[]'
        );

        CREATE TABLE IF NOT EXISTS active_otps (
            phone TEXT PRIMARY KEY,
            otp TEXT NOT NULL,
            expires_at REAL NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS farmer_sessions (
            token TEXT PRIMARY KEY,
            phone TEXT NOT NULL,
            created_at TEXT NOT NULL,
            expires_at REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS rate_limits (
            bucket_key TEXT PRIMARY KEY,
            timestamps_json TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS weather_cache (
            cache_key TEXT PRIMARY KEY,
            lat REAL NOT NULL,
            lon REAL NOT NULL,
            payload_json TEXT NOT NULL,
            fetched_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS mandi_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            arrival_date TEXT NOT NULL,
            state TEXT NOT NULL DEFAULT '',
            district TEXT NOT NULL DEFAULT '',
            market TEXT NOT NULL DEFAULT '',
            commodity TEXT NOT NULL DEFAULT '',
            variety TEXT DEFAULT '',
            min_price REAL,
            max_price REAL,
            modal_price REAL NOT NULL,
            source TEXT NOT NULL DEFAULT 'AGMARKNET / data.gov.in',
            fetched_at TEXT NOT NULL,
            UNIQUE(arrival_date, state, district, market, commodity, variety)
        );
        CREATE INDEX IF NOT EXISTS idx_mandi_history_lookup
            ON mandi_history(commodity, state, district, arrival_date);
        """
    )
    # Safe column migration for pre-Phase-4 / pre-Phase-5 / pre-dynamic-data SQLite files
    farmer_cols = {row["name"] for row in conn.execute("PRAGMA table_info(farmers)").fetchall()}
    for col, col_def in (
        ("consent_timestamp", "TEXT DEFAULT ''"),
        ("opt_in_timestamp", "TEXT DEFAULT ''"),
        ("district", "TEXT DEFAULT ''"),
        ("mandal", "TEXT DEFAULT ''"),
        ("irrigation_method", "TEXT DEFAULT ''"),
        ("latitude", "REAL"),
        ("longitude", "REAL"),
    ):
        if col not in farmer_cols:
            conn.execute(f"ALTER TABLE farmers ADD COLUMN {col} {col_def}")
    for tbl in ("call_log", "followups"):
        cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({tbl})").fetchall()}
        if "simulated" not in cols:
            conn.execute(f"ALTER TABLE {tbl} ADD COLUMN simulated INTEGER NOT NULL DEFAULT 0")


@contextmanager
def _connect():
    db_path = get_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        _ensure_schema(conn)
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> bool:
    """Initialize SQLite schema; returns False only if SQLite is unavailable."""
    try:
        with _connect():
            return True
    except (sqlite3.Error, OSError) as exc:
        logger.warning("SQLite unavailable (%s); falling back to JSON/memory.", exc)
        return False


def _row_to_farmer_dict(row: sqlite3.Row) -> Dict[str, Any]:
    data: Dict[str, Any] = {}
    try:
        extra = json.loads(row["extra_json"] or "{}")
        if isinstance(extra, dict):
            data.update(extra)
    except (json.JSONDecodeError, TypeError):
        pass

    r_keys = set(row.keys())
    data.update(
        {
            "phone": row["phone"],
            "name": row["name"] or "",
            "location": row["location"] or "",
            "district": (row["district"] if "district" in r_keys else data.get("district", "")) or "",
            "mandal": (row["mandal"] if "mandal" in r_keys else data.get("mandal", "")) or "",
            "latitude": row["latitude"] if "latitude" in r_keys and row["latitude"] is not None else data.get("latitude"),
            "longitude": row["longitude"] if "longitude" in r_keys and row["longitude"] is not None else data.get("longitude"),
            "crop_type": row["crop_type"] or "",
            "soil_type": row["soil_type"] or "",
            "soil_ph": row["soil_ph"],
            "water_availability": row["water_availability"] or "",
            "irrigation_method": (row["irrigation_method"] if "irrigation_method" in r_keys else data.get("irrigation_method", "")) or "",
            "season": row["season"] or "",
            "land_size_acres": row["land_size_acres"],
            "preferred_language": row["preferred_language"] or "en",
            "consent": bool(row["consent"]),
            "opt_in": bool(row["opt_in"]),
            "consent_timestamp": row["consent_timestamp"] if "consent_timestamp" in row.keys() else "",
            "opt_in_timestamp": row["opt_in_timestamp"] if "opt_in_timestamp" in row.keys() else "",
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
    )
    return data


def _load_json_profiles() -> Dict[str, Dict[str, Any]]:
    path = _json_profile_fallback_path()
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            out: Dict[str, Dict[str, Any]] = {}
            for item in raw:
                if isinstance(item, dict) and item.get("phone"):
                    out[normalize_phone(item["phone"])] = item
            return out
        if isinstance(raw, dict):
            return raw
    except Exception as exc:
        logger.warning("Failed reading JSON fallback profiles: %s", exc)
    return {}


def _save_json_profiles(profiles: Dict[str, Dict[str, Any]]) -> None:
    path = _json_profile_fallback_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(profiles, indent=2, ensure_ascii=False), encoding="utf-8")


# ---------------------------------------------------------------------------
# Farmers
# ---------------------------------------------------------------------------

def upsert_farmer(phone: str, data: Dict[str, Any]) -> Dict[str, Any]:
    norm = normalize_phone(phone or data.get("phone", ""))
    if not norm:
        raise ValueError("Valid phone number is required.")

    now = _utc_now_iso()
    existing = get_farmer(norm) or {}
    merged = {**existing, **data}

    consent_raw = data.get("consent") if "consent" in data else existing.get("consent")
    opt_in_raw = data.get("opt_in") if "opt_in" in data else existing.get("opt_in")
    consent_val = bool(consent_raw) if consent_raw is not None else False
    opt_in_val = bool(opt_in_raw) if opt_in_raw is not None else False

    prev_consent = existing.get("consent")
    prev_opt_in = existing.get("opt_in")
    consent_ts = str(merged.get("consent_timestamp") or existing.get("consent_timestamp") or "")
    opt_in_ts = str(merged.get("opt_in_timestamp") or existing.get("opt_in_timestamp") or "")
    if "consent" in data and (not existing or bool(prev_consent) != consent_val or (consent_val and not consent_ts)):
        consent_ts = now
    if "opt_in" in data and (not existing or bool(prev_opt_in) != opt_in_val or (opt_in_val and not opt_in_ts)):
        opt_in_ts = now

    soil_ph = merged.get("soil_ph", merged.get("soil_pH"))
    try:
        soil_ph_val = float(soil_ph) if soil_ph not in (None, "") else None
    except (TypeError, ValueError):
        soil_ph_val = None

    land_raw = merged.get("land_size_acres")
    try:
        land_val = float(land_raw) if land_raw not in (None, "") else None
    except (TypeError, ValueError):
        land_val = None

    def _float_or_none(val: Any) -> Optional[float]:
        try:
            return float(val) if val not in (None, "") else None
        except (TypeError, ValueError):
            return None

    lat_val = _float_or_none(merged.get("latitude", merged.get("lat")))
    lon_val = _float_or_none(merged.get("longitude", merged.get("lon")))

    created_at = existing.get("created_at") or merged.get("created_at") or now
    extra = {
        k: v
        for k, v in merged.items()
        if k not in _CORE_FARMER_COLUMNS and k not in ("soil_pH", "lat", "lon")
    }

    profile_record: Dict[str, Any] = {
        **extra,
        "phone": norm,
        "name": str(merged.get("name", "") or "").strip(),
        "location": str(merged.get("location", "") or "").strip(),
        "district": str(merged.get("district", "") or "").strip(),
        "mandal": str(merged.get("mandal", "") or "").strip(),
        "latitude": lat_val,
        "longitude": lon_val,
        "crop_type": str(merged.get("crop_type", "") or "").strip(),
        "soil_type": str(merged.get("soil_type", "") or "").strip(),
        "soil_ph": soil_ph_val,
        "water_availability": str(merged.get("water_availability", "") or "").strip(),
        "irrigation_method": str(merged.get("irrigation_method", "") or "").strip(),
        "season": str(merged.get("season", "") or "").strip(),
        "land_size_acres": land_val,
        "preferred_language": str(merged.get("preferred_language", "en") or "en").strip(),
        "consent": bool(consent_val),
        "opt_in": bool(opt_in_val),
        "consent_timestamp": consent_ts,
        "opt_in_timestamp": opt_in_ts,
        "created_at": created_at,
        "updated_at": now,
    }

    try:
        with _connect() as conn:
            conn.execute(
                """
                INSERT INTO farmers (
                    phone, name, location, district, mandal, latitude, longitude,
                    crop_type, soil_type, soil_ph, water_availability, irrigation_method,
                    season, land_size_acres, preferred_language,
                    consent, opt_in, consent_timestamp, opt_in_timestamp,
                    extra_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(phone) DO UPDATE SET
                    name = excluded.name,
                    location = excluded.location,
                    district = excluded.district,
                    mandal = excluded.mandal,
                    latitude = excluded.latitude,
                    longitude = excluded.longitude,
                    crop_type = excluded.crop_type,
                    soil_type = excluded.soil_type,
                    soil_ph = excluded.soil_ph,
                    water_availability = excluded.water_availability,
                    irrigation_method = excluded.irrigation_method,
                    season = excluded.season,
                    land_size_acres = excluded.land_size_acres,
                    preferred_language = excluded.preferred_language,
                    consent = excluded.consent,
                    opt_in = excluded.opt_in,
                    consent_timestamp = excluded.consent_timestamp,
                    opt_in_timestamp = excluded.opt_in_timestamp,
                    extra_json = excluded.extra_json,
                    updated_at = excluded.updated_at
                """,
                (
                    profile_record["phone"],
                    profile_record["name"],
                    profile_record["location"],
                    profile_record["district"],
                    profile_record["mandal"],
                    profile_record["latitude"],
                    profile_record["longitude"],
                    profile_record["crop_type"],
                    profile_record["soil_type"],
                    profile_record["soil_ph"],
                    profile_record["water_availability"],
                    profile_record["irrigation_method"],
                    profile_record["season"],
                    profile_record["land_size_acres"],
                    profile_record["preferred_language"],
                    1 if profile_record["consent"] else 0,
                    1 if profile_record["opt_in"] else 0,
                    profile_record["consent_timestamp"],
                    profile_record["opt_in_timestamp"],
                    json.dumps(extra, ensure_ascii=False),
                    created_at,
                    now,
                ),
            )
        return profile_record
    except (sqlite3.Error, OSError) as exc:
        logger.warning("SQLite error on upsert_farmer (%s); using JSON fallback.", exc)
        profiles = _load_json_profiles()
        profiles[norm] = profile_record
        _save_json_profiles(profiles)
        return profile_record


def get_farmer(phone: str) -> Optional[Dict[str, Any]]:
    norm = normalize_phone(phone)
    if not norm:
        return None
    try:
        with _connect() as conn:
            row = conn.execute(
                "SELECT * FROM farmers WHERE phone = ?", (norm,)
            ).fetchone()
            return _row_to_farmer_dict(row) if row else None
    except (sqlite3.Error, OSError) as exc:
        logger.warning("SQLite error on get_farmer (%s); using JSON fallback.", exc)
        profiles = _load_json_profiles()
        return profiles.get(norm) or profiles.get(str(phone).strip())


def delete_farmer(phone: str) -> bool:
    norm = normalize_phone(phone)
    if not norm:
        return False
    try:
        with _connect() as conn:
            cur = conn.execute("DELETE FROM farmers WHERE phone = ?", (norm,))
            return cur.rowcount > 0
    except (sqlite3.Error, OSError) as exc:
        logger.warning("SQLite error on delete_farmer (%s); using JSON fallback.", exc)
        profiles = _load_json_profiles()
        if norm in profiles:
            del profiles[norm]
            _save_json_profiles(profiles)
            return True
        return False


def list_farmers(opted_in_only: bool = False) -> List[Dict[str, Any]]:
    try:
        with _connect() as conn:
            sql = "SELECT * FROM farmers"
            if opted_in_only:
                sql += " WHERE opt_in = 1 AND consent = 1"
            sql += " ORDER BY updated_at DESC"
            rows = conn.execute(sql).fetchall()
            return [_row_to_farmer_dict(r) for r in rows]
    except (sqlite3.Error, OSError) as exc:
        logger.warning("SQLite error on list_farmers (%s); using JSON fallback.", exc)
        profiles = list(_load_json_profiles().values())
        if opted_in_only:
            profiles = [p for p in profiles if p.get("opt_in") and p.get("consent")]
        return profiles


def get_latest_farmer_phone() -> Optional[str]:
    try:
        with _connect() as conn:
            row = conn.execute(
                "SELECT phone FROM farmers ORDER BY updated_at DESC LIMIT 1"
            ).fetchone()
            return row["phone"] if row else None
    except (sqlite3.Error, OSError) as exc:
        logger.warning("SQLite error on get_latest_farmer_phone (%s).", exc)
        profiles = _load_json_profiles()
        if not profiles:
            return None
        return next(reversed(profiles.keys()))


# ---------------------------------------------------------------------------
# Call Sessions & Call Log
# ---------------------------------------------------------------------------

def save_call_session(
    call_sid: str, state: Dict[str, Any], session_type: str = "ivr"
) -> None:
    now = _utc_now_iso()
    try:
        with _connect() as conn:
            conn.execute(
                """
                INSERT INTO call_sessions (call_sid, session_type, state_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(call_sid) DO UPDATE SET
                    session_type = excluded.session_type,
                    state_json = excluded.state_json,
                    updated_at = excluded.updated_at
                """,
                (call_sid, session_type, json.dumps(state, ensure_ascii=False), now),
            )
    except (sqlite3.Error, OSError) as exc:
        logger.warning("SQLite error saving call session (%s); using memory.", exc)
        _MEM_SESSIONS[f"{session_type}:{call_sid}"] = dict(state)


def get_call_session(
    call_sid: str, session_type: str = "ivr"
) -> Optional[Dict[str, Any]]:
    try:
        with _connect() as conn:
            row = conn.execute(
                "SELECT state_json FROM call_sessions WHERE call_sid = ? AND session_type = ?",
                (call_sid, session_type),
            ).fetchone()
            if row:
                return json.loads(row["state_json"])
            return None
    except (sqlite3.Error, OSError) as exc:
        logger.warning("SQLite error reading call session (%s); using memory.", exc)
        return _MEM_SESSIONS.get(f"{session_type}:{call_sid}")


def delete_call_session(call_sid: str, session_type: str = "ivr") -> None:
    try:
        with _connect() as conn:
            conn.execute(
                "DELETE FROM call_sessions WHERE call_sid = ? AND session_type = ?",
                (call_sid, session_type),
            )
    except (sqlite3.Error, OSError) as exc:
        logger.warning("SQLite error deleting call session (%s).", exc)
        _MEM_SESSIONS.pop(f"{session_type}:{call_sid}", None)


def log_call(
    farmer: str,
    call_type: str,
    risk: str = "",
    outcome: str = "",
    duration: float = 0.0,
    language: str = "en",
    latency: Optional[Dict[str, Any]] = None,
    meta: Optional[Dict[str, Any]] = None,
    simulated: Optional[bool] = None,
    time_iso: Optional[str] = None,
) -> Dict[str, Any]:
    now = time_iso or _utc_now_iso()
    norm_farmer = normalize_phone(farmer) if any(ch.isdigit() for ch in str(farmer)) else str(farmer or "")
    meta_dict = dict(meta or {})
    if simulated is None:
        sim_flag = bool(meta_dict.get("simulated", False))
    else:
        sim_flag = bool(simulated)
    meta_dict["simulated"] = sim_flag
    entry = {
        "time": now,
        "farmer": norm_farmer,
        "type": call_type,
        "risk": risk,
        "outcome": outcome,
        "duration": float(duration or 0.0),
        "language": language,
        "latency": latency or {},
        "meta": meta_dict,
        "simulated": sim_flag,
    }
    try:
        with _connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO call_log (
                    time, farmer, type, risk, outcome, duration, language, latency_json, meta_json, simulated
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    now,
                    norm_farmer,
                    call_type,
                    risk,
                    outcome,
                    float(duration or 0.0),
                    language,
                    json.dumps(latency or {}, ensure_ascii=False),
                    json.dumps(meta_dict, ensure_ascii=False),
                    1 if sim_flag else 0,
                ),
            )
            entry["id"] = cur.lastrowid
        return entry
    except (sqlite3.Error, OSError) as exc:
        logger.warning("SQLite error logging call (%s); using memory.", exc)
        _MEM_CALL_LOGS.append(entry)
        return entry


def list_call_logs(limit: int = 100) -> List[Dict[str, Any]]:
    try:
        with _connect() as conn:
            rows = conn.execute(
                "SELECT * FROM call_log ORDER BY id DESC LIMIT ?", (int(limit),)
            ).fetchall()
            out = []
            for row in rows:
                meta = json.loads(row["meta_json"] or "{}")
                sim_col = bool(row["simulated"]) if "simulated" in row.keys() else bool(meta.get("simulated", False))
                out.append(
                    {
                        "id": row["id"],
                        "time": row["time"],
                        "farmer": row["farmer"],
                        "type": row["type"],
                        "risk": row["risk"],
                        "outcome": row["outcome"],
                        "duration": row["duration"],
                        "language": row["language"],
                        "latency": json.loads(row["latency_json"] or "{}"),
                        "meta": meta,
                        "simulated": sim_col,
                    }
                )
            return out
    except (sqlite3.Error, OSError) as exc:
        logger.warning("SQLite error listing call logs (%s).", exc)
        return list(reversed(_MEM_CALL_LOGS[-limit:]))


def _parse_iso_dt(raw: str) -> Optional[datetime]:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def count_alert_calls_today(farmer_phone: str, tz_name: str = "Asia/Kolkata") -> int:
    """Count proactive alert calls logged today (in local tz) for a farmer."""
    norm = normalize_phone(farmer_phone)
    if not norm:
        return 0
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo(tz_name)
    except Exception:
        from datetime import timedelta
        tz = timezone(timedelta(hours=5, minutes=30))
    today_local = datetime.now(tz).date()
    logs = list_call_logs(limit=500)
    count = 0
    for row in logs:
        if row.get("farmer") != norm:
            continue
        if row.get("type") not in ("proactive_alert", "proactive_alert_call"):
            continue
        dt = _parse_iso_dt(row.get("time", ""))
        if dt and dt.astimezone(tz).date() == today_local:
            count += 1
    return count


def has_recent_crop_disease_alert(
    farmer_phone: str,
    crop: str,
    disease: str,
    cooldown_days: int = 7,
) -> bool:
    """Return True if an alert call for (farmer, crop, disease) occurred within cooldown_days."""
    norm = normalize_phone(farmer_phone)
    if not norm:
        return False
    crop_l = (crop or "").strip().lower()
    dis_l = (disease or "").strip().lower()
    now_dt = datetime.now(timezone.utc)
    cutoff_sec = max(0, int(cooldown_days)) * 86400
    for row in list_call_logs(limit=500):
        if row.get("farmer") != norm:
            continue
        if row.get("type") not in ("proactive_alert", "proactive_alert_call"):
            continue
        meta = row.get("meta") or {}
        row_crop = str(meta.get("crop", "")).strip().lower()
        row_dis = str(meta.get("disease", "") or meta.get("disease_en", "")).strip().lower()
        if crop_l and row_crop != crop_l:
            continue
        if dis_l and row_dis != dis_l:
            continue
        dt = _parse_iso_dt(row.get("time", ""))
        if dt and (now_dt - dt).total_seconds() <= cutoff_sec:
            return True
    return False


# ---------------------------------------------------------------------------
# Feedback, Followups, Query Log
# ---------------------------------------------------------------------------

def save_feedback(entry: Dict[str, Any]) -> Dict[str, Any]:
    now = entry.get("timestamp") or _utc_now_iso()
    record = {
        "query_id": str(entry.get("query_id", "") or ""),
        "farmer_phone": normalize_phone(entry.get("farmer_phone", "")) or "",
        "rating": entry.get("rating"),
        "comment": str(entry.get("comment", "") or ""),
        "timestamp": now,
    }
    try:
        with _connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO feedback (query_id, farmer_phone, rating, comment, timestamp)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    record["query_id"],
                    record["farmer_phone"],
                    record["rating"],
                    record["comment"],
                    record["timestamp"],
                ),
            )
            record["id"] = cur.lastrowid
        return record
    except (sqlite3.Error, OSError) as exc:
        logger.warning("SQLite error saving feedback (%s); using JSON fallback.", exc)
        path = _json_feedback_fallback_path()
        items: List[Dict[str, Any]] = []
        if path.exists():
            try:
                items = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                items = []
        items.append(record)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")
        return record


def list_feedback(limit: int = 100) -> List[Dict[str, Any]]:
    try:
        with _connect() as conn:
            rows = conn.execute(
                "SELECT * FROM feedback ORDER BY id DESC LIMIT ?", (int(limit),)
            ).fetchall()
            return [dict(r) for r in rows]
    except (sqlite3.Error, OSError) as exc:
        logger.warning("SQLite error listing feedback (%s).", exc)
        path = _json_feedback_fallback_path()
        if path.exists():
            try:
                return json.loads(path.read_text(encoding="utf-8"))[-limit:]
            except Exception:
                return []
        return []


def add_followup(
    farmer_phone: str,
    crop: str = "",
    disease: str = "",
    advisory_time: Optional[str] = None,
    status: str = "pending",
    simulated: bool = False,
    followup_time: str = "",
    improved: Optional[bool] = None,
    response_text: str = "",
) -> Dict[str, Any]:
    now = advisory_time or _utc_now_iso()
    norm = normalize_phone(farmer_phone)
    sim_flag = bool(simulated)
    imp_val = None if improved is None else (1 if improved else 0)
    entry = {
        "farmer_phone": norm,
        "crop": crop,
        "disease": disease,
        "advisory_time": now,
        "followup_time": followup_time or "",
        "improved": improved,
        "response_text": response_text or "",
        "status": status or "pending",
        "simulated": sim_flag,
    }
    try:
        with _connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO followups (
                    farmer_phone, crop, disease, advisory_time,
                    followup_time, improved, response_text, status, simulated
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    norm,
                    crop,
                    disease,
                    now,
                    entry["followup_time"],
                    imp_val,
                    entry["response_text"],
                    entry["status"],
                    1 if sim_flag else 0,
                ),
            )
            entry["id"] = cur.lastrowid
        return entry
    except (sqlite3.Error, OSError) as exc:
        logger.warning("SQLite error adding followup (%s).", exc)
        _MEM_FOLLOWUPS.append(entry)
        return entry


def list_followups(limit: int = 100) -> List[Dict[str, Any]]:
    try:
        with _connect() as conn:
            rows = conn.execute(
                "SELECT * FROM followups ORDER BY id DESC LIMIT ?", (int(limit),)
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["simulated"] = bool(d.get("simulated", 0))
                if d.get("improved") is not None:
                    d["improved"] = bool(d["improved"])
                out.append(d)
            return out
    except (sqlite3.Error, OSError) as exc:
        logger.warning("SQLite error listing followups (%s).", exc)
        return list(reversed(_MEM_FOLLOWUPS[-limit:]))


def has_followup_for_alert(
    farmer_phone: str,
    crop: str = "",
    disease: str = "",
    advisory_time: str = "",
    cooldown_days: int = 14,
) -> bool:
    """Return True if a follow-up already exists for this farmer + crop + disease (or advisory_time)."""
    norm = normalize_phone(farmer_phone)
    if not norm:
        return False
    crop_l = (crop or "").strip().lower()
    dis_l = (disease or "").strip().lower()
    now_dt = datetime.now(timezone.utc)
    for row in list_followups(limit=500):
        if normalize_phone(row.get("farmer_phone", "")) != norm:
            continue
        if advisory_time and row.get("advisory_time") == advisory_time:
            return True
        if crop_l and str(row.get("crop", "")).strip().lower() != crop_l:
            continue
        if dis_l and str(row.get("disease", "")).strip().lower() != dis_l:
            continue
        dt = _parse_iso_dt(row.get("advisory_time", ""))
        if dt and (now_dt - dt).total_seconds() <= max(1, int(cooldown_days)) * 86400:
            return True
    return False


def list_due_followup_alerts(min_age_days: int = 3, lookback_days: int = 14) -> List[Dict[str, Any]]:
    """Find alert/advice call_log entries older than min_age_days with no followup sent yet."""
    now_dt = datetime.now(timezone.utc)
    min_sec = max(0, int(min_age_days)) * 86400
    max_sec = max(min_age_days + 1, int(lookback_days)) * 86400
    due: List[Dict[str, Any]] = []
    seen_keys = set()
    for row in list_call_logs(limit=500):
        if row.get("type") not in ("proactive_alert", "proactive_alert_call", "ivr_adaptive_diagnosis"):
            continue
        outcome = str(row.get("outcome", "")).lower()
        if "opt_out" in outcome:
            continue
        farmer = normalize_phone(row.get("farmer", ""))
        if not farmer:
            continue
        meta = row.get("meta") or {}
        crop = str(meta.get("crop", "")).strip()
        disease = str(meta.get("disease", "") or meta.get("disease_en", "")).strip()
        dt = _parse_iso_dt(row.get("time", ""))
        if not dt:
            continue
        age_sec = (now_dt - dt).total_seconds()
        if not (min_sec <= age_sec <= max_sec):
            continue
        key = (farmer, crop.lower(), disease.lower())
        if key in seen_keys:
            continue
        if has_followup_for_alert(farmer, crop=crop, disease=disease, advisory_time=row.get("time", ""), cooldown_days=lookback_days):
            continue
        seen_keys.add(key)
        due.append(
            {
                "farmer_phone": farmer,
                "crop": crop,
                "disease": disease,
                "advisory_time": row.get("time", ""),
                "language": row.get("language", "en"),
                "simulated": bool(row.get("simulated", False)),
            }
        )
    return due


def record_followup_response(
    farmer_phone: str,
    improved: bool,
    response_text: str = "",
    crop: str = "",
    disease: str = "",
    simulated: bool = False,
) -> Dict[str, Any]:
    """Update latest open followup for farmer or create an answered record."""
    norm = normalize_phone(farmer_phone)
    now = _utc_now_iso()
    try:
        with _connect() as conn:
            rows = conn.execute(
                "SELECT * FROM followups WHERE farmer_phone = ? ORDER BY id DESC",
                (norm,),
            ).fetchall()
            target_id = None
            for r in rows:
                if r["status"] in ("pending", "sent"):
                    target_id = r["id"]
                    break
            if target_id is not None:
                conn.execute(
                    """
                    UPDATE followups
                    SET followup_time = ?, improved = ?, response_text = ?, status = 'answered',
                        simulated = CASE WHEN simulated = 1 THEN 1 ELSE ? END
                    WHERE id = ?
                    """,
                    (now, 1 if improved else 0, response_text, 1 if simulated else 0, target_id),
                )
                row = conn.execute("SELECT * FROM followups WHERE id = ?", (target_id,)).fetchone()
                out = dict(row)
                out["simulated"] = bool(out.get("simulated", 0))
                out["improved"] = bool(out["improved"]) if out.get("improved") is not None else None
                return out
    except (sqlite3.Error, OSError) as exc:
        logger.warning("SQLite error updating followup (%s).", exc)
    return add_followup(
        farmer_phone=norm,
        crop=crop,
        disease=disease,
        advisory_time=now,
        status="answered",
        simulated=simulated,
        followup_time=now,
        improved=improved,
        response_text=response_text,
    )


def log_query(
    farmer_phone: str,
    channel: str,
    question: str,
    answer_preview: str = "",
    language: str = "en",
    sources: Optional[List[Any]] = None,
) -> Dict[str, Any]:
    now = _utc_now_iso()
    norm = normalize_phone(farmer_phone) if farmer_phone else ""
    entry = {
        "time": now,
        "farmer_phone": norm,
        "channel": channel,
        "question": str(question or "")[:1000],
        "answer_preview": str(answer_preview or "")[:500],
        "language": language,
        "sources": sources or [],
    }
    try:
        with _connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO query_log (
                    time, farmer_phone, channel, question, answer_preview, language, sources_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    now,
                    norm,
                    channel,
                    entry["question"],
                    entry["answer_preview"],
                    language,
                    json.dumps(sources or [], ensure_ascii=False),
                ),
            )
            entry["id"] = cur.lastrowid
        return entry
    except (sqlite3.Error, OSError) as exc:
        logger.warning("SQLite error logging query (%s).", exc)
        _MEM_QUERY_LOGS.append(entry)
        return entry


def list_query_logs(limit: int = 100) -> List[Dict[str, Any]]:
    try:
        with _connect() as conn:
            rows = conn.execute(
                "SELECT * FROM query_log ORDER BY id DESC LIMIT ?", (int(limit),)
            ).fetchall()
            return [
                {
                    "id": r["id"],
                    "time": r["time"],
                    "farmer_phone": r["farmer_phone"],
                    "channel": r["channel"],
                    "question": r["question"],
                    "answer_preview": r["answer_preview"],
                    "language": r["language"],
                    "sources": json.loads(r["sources_json"] or "[]"),
                }
                for r in rows
            ]
    except (sqlite3.Error, OSError) as exc:
        logger.warning("SQLite error listing query logs (%s).", exc)
        return list(reversed(_MEM_QUERY_LOGS[-limit:]))


# ---------------------------------------------------------------------------
# OTPs, Farmer Session Tokens, and Rate Limits
# ---------------------------------------------------------------------------

def save_otp(phone: str, otp: str, ttl_seconds: int = 300) -> None:
    norm = normalize_phone(phone)
    expires_at = time.time() + ttl_seconds
    now = _utc_now_iso()
    try:
        with _connect() as conn:
            conn.execute(
                """
                INSERT INTO active_otps (phone, otp, expires_at, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(phone) DO UPDATE SET
                    otp = excluded.otp,
                    expires_at = excluded.expires_at,
                    created_at = excluded.created_at
                """,
                (norm, otp, expires_at, now),
            )
    except (sqlite3.Error, OSError) as exc:
        logger.warning("SQLite error saving OTP (%s); using memory.", exc)
        _MEM_OTPS[norm] = (otp, expires_at)


def verify_and_consume_otp(phone: str, otp: str) -> bool:
    norm = normalize_phone(phone)
    now = time.time()
    try:
        with _connect() as conn:
            row = conn.execute(
                "SELECT otp, expires_at FROM active_otps WHERE phone = ?", (norm,)
            ).fetchone()
            if not row:
                return False
            if row["expires_at"] < now or row["otp"] != str(otp).strip():
                return False
            conn.execute("DELETE FROM active_otps WHERE phone = ?", (norm,))
            return True
    except (sqlite3.Error, OSError) as exc:
        logger.warning("SQLite error verifying OTP (%s); using memory.", exc)
        item = _MEM_OTPS.get(norm)
        if not item or item[1] < now or item[0] != str(otp).strip():
            return False
        _MEM_OTPS.pop(norm, None)
        return True


def save_farmer_session_token(
    token: str, phone: str, ttl_seconds: int = 7 * 24 * 3600
) -> None:
    norm = normalize_phone(phone)
    now_iso = _utc_now_iso()
    expires_at = time.time() + ttl_seconds
    try:
        with _connect() as conn:
            conn.execute(
                """
                INSERT INTO farmer_sessions (token, phone, created_at, expires_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(token) DO UPDATE SET
                    phone = excluded.phone,
                    expires_at = excluded.expires_at
                """,
                (token, norm, now_iso, expires_at),
            )
    except (sqlite3.Error, OSError) as exc:
        logger.warning("SQLite error saving farmer session (%s); using memory.", exc)
        _MEM_FARMER_TOKENS[token] = norm


def get_phone_for_farmer_token(token: str) -> Optional[str]:
    if not token:
        return None
    now = time.time()
    try:
        with _connect() as conn:
            row = conn.execute(
                "SELECT phone, expires_at FROM farmer_sessions WHERE token = ?",
                (token,),
            ).fetchone()
            if not row:
                return None
            if row["expires_at"] < now:
                conn.execute("DELETE FROM farmer_sessions WHERE token = ?", (token,))
                return None
            return row["phone"]
    except (sqlite3.Error, OSError) as exc:
        logger.warning("SQLite error verifying farmer session (%s); using memory.", exc)
        return _MEM_FARMER_TOKENS.get(token)


def check_rate_limit(
    bucket_key: str, max_requests: int = 5, window_seconds: int = 300
) -> Tuple[bool, int]:
    """Sliding-window rate limiter backed by SQLite (memory fallback)."""
    now = time.time()
    cutoff = now - window_seconds
    try:
        with _connect() as conn:
            row = conn.execute(
                "SELECT timestamps_json FROM rate_limits WHERE bucket_key = ?",
                (bucket_key,),
            ).fetchone()
            stamps = json.loads(row["timestamps_json"]) if row else []
            recent = [float(t) for t in stamps if float(t) > cutoff]
            if len(recent) >= max_requests:
                retry_after = max(1, int(window_seconds - (now - min(recent))))
                return False, retry_after
            recent.append(now)
            conn.execute(
                """
                INSERT INTO rate_limits (bucket_key, timestamps_json)
                VALUES (?, ?)
                ON CONFLICT(bucket_key) DO UPDATE SET
                    timestamps_json = excluded.timestamps_json
                """,
                (bucket_key, json.dumps(recent)),
            )
            return True, 0
    except (sqlite3.Error, OSError) as exc:
        logger.warning("SQLite error checking rate limit (%s); using memory.", exc)
        stamps = _MEM_RATE_BUCKETS.get(bucket_key, [])
        recent = [t for t in stamps if t > cutoff]
        if len(recent) >= max_requests:
            retry_after = max(1, int(window_seconds - (now - min(recent))))
            return False, retry_after
        recent.append(now)
        _MEM_RATE_BUCKETS[bucket_key] = recent
        return True, 0


# ---------------------------------------------------------------------------
# Weather Cache (SQLite, 3-hour TTL)
# ---------------------------------------------------------------------------

def _weather_cache_key(lat: float, lon: float) -> str:
    return f"{round(float(lat), 2):.2f},{round(float(lon), 2):.2f}"


def get_cached_weather(
    lat: float, lon: float, max_age_hours: float = 3.0
) -> Optional[Dict[str, Any]]:
    key = _weather_cache_key(lat, lon)
    max_age_sec = max(0.0, float(max_age_hours)) * 3600.0
    now_dt = datetime.now(timezone.utc)
    try:
        with _connect() as conn:
            row = conn.execute(
                "SELECT payload_json, fetched_at FROM weather_cache WHERE cache_key = ?",
                (key,),
            ).fetchone()
            if not row:
                return None
            fetched_dt = _parse_iso_dt(row["fetched_at"])
            if not fetched_dt:
                return None
            age_sec = (now_dt - fetched_dt).total_seconds()
            if age_sec > max_age_sec:
                return None
            return {
                "payload": json.loads(row["payload_json"]),
                "fetched_at": row["fetched_at"],
                "age_minutes": round(age_sec / 60.0, 1),
            }
    except (sqlite3.Error, OSError, json.JSONDecodeError) as exc:
        logger.warning("SQLite error reading weather_cache (%s); checking memory.", exc)
        item = _MEM_WEATHER_CACHE.get(key)
        if not item:
            return None
        fetched_dt = _parse_iso_dt(item.get("fetched_at", ""))
        if not fetched_dt or (now_dt - fetched_dt).total_seconds() > max_age_sec:
            return None
        return item


def save_cached_weather(lat: float, lon: float, payload: Dict[str, Any]) -> str:
    key = _weather_cache_key(lat, lon)
    now_iso = _utc_now_iso()
    try:
        with _connect() as conn:
            conn.execute(
                """
                INSERT INTO weather_cache (cache_key, lat, lon, payload_json, fetched_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    lat = excluded.lat,
                    lon = excluded.lon,
                    payload_json = excluded.payload_json,
                    fetched_at = excluded.fetched_at
                """,
                (key, float(lat), float(lon), json.dumps(payload, ensure_ascii=False), now_iso),
            )
    except (sqlite3.Error, OSError) as exc:
        logger.warning("SQLite error writing weather_cache (%s); using memory.", exc)
        _MEM_WEATHER_CACHE[key] = {
            "payload": payload,
            "fetched_at": now_iso,
            "age_minutes": 0.0,
        }
    return now_iso


# ---------------------------------------------------------------------------
# Mandi History Cache (SQLite, persistent real AGMARKNET fetches only)
# ---------------------------------------------------------------------------

_COMMODITY_MATCH_ALIASES: Dict[str, Tuple[str, ...]] = {
    "rice": ("rice", "paddy", "dhan"),
    "paddy": ("paddy", "rice", "dhan"),
    "maize": ("maize", "corn"),
    "corn": ("maize", "corn"),
    "groundnut": ("groundnut",),
    "cotton": ("cotton",),
    "chilli": ("chilli", "chilly", "chillies"),
    "tomato": ("tomato",),
    "potato": ("potato",),
    "wheat": ("wheat",),
    "chickpea": ("chickpea", "gram", "bengal gram"),
    "mustard": ("mustard",),
}


def _commodity_terms(commodity: str) -> Tuple[str, ...]:
    c = str(commodity or "").strip().lower()
    if not c or c in ("all", "all commodities"):
        return ()
    for key, aliases in _COMMODITY_MATCH_ALIASES.items():
        if key in c or any(a in c for a in aliases):
            return aliases
    return (c,)


def _normalize_mandi_record_for_db(rec: Dict[str, Any], default_fetched_at: str) -> Optional[Dict[str, Any]]:
    arrival_date = str(rec.get("arrival_date") or rec.get("reported_date") or "").strip()
    if not arrival_date:
        return None
    try:
        modal = float(rec.get("modal_price") if rec.get("modal_price") is not None else rec.get("price"))
    except (TypeError, ValueError):
        return None
    if modal <= 0:
        return None

    def _opt_float(val: Any) -> Optional[float]:
        try:
            v = float(val)
            return v if v >= 0 else None
        except (TypeError, ValueError):
            return None

    return {
        "arrival_date": arrival_date[:10],
        "state": str(rec.get("state") or "").strip(),
        "district": str(rec.get("district") or "").strip(),
        "market": str(rec.get("market") or "").strip(),
        "commodity": str(rec.get("commodity") or "").strip(),
        "variety": str(rec.get("variety") or "").strip(),
        "min_price": _opt_float(rec.get("min_price")),
        "max_price": _opt_float(rec.get("max_price")),
        "modal_price": modal,
        "source": str(rec.get("source") or "AGMARKNET / data.gov.in").strip(),
        "fetched_at": str(rec.get("fetched_at") or default_fetched_at).strip(),
    }


def save_mandi_records(records: List[Dict[str, Any]]) -> int:
    """Persist verified real AGMARKNET rows in mandi_history. Returns number of stored rows."""
    if not records:
        return 0
    now_iso = _utc_now_iso()
    cleaned: List[Dict[str, Any]] = []
    for rec in records:
        if isinstance(rec, dict):
            norm = _normalize_mandi_record_for_db(rec, now_iso)
            if norm:
                cleaned.append(norm)
    if not cleaned:
        return 0

    try:
        with _connect() as conn:
            for item in cleaned:
                conn.execute(
                    """
                    INSERT INTO mandi_history (
                        arrival_date, state, district, market, commodity, variety,
                        min_price, max_price, modal_price, source, fetched_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(arrival_date, state, district, market, commodity, variety)
                    DO UPDATE SET
                        min_price = COALESCE(excluded.min_price, mandi_history.min_price),
                        max_price = COALESCE(excluded.max_price, mandi_history.max_price),
                        modal_price = excluded.modal_price,
                        source = excluded.source,
                        fetched_at = excluded.fetched_at
                    """,
                    (
                        item["arrival_date"],
                        item["state"],
                        item["district"],
                        item["market"],
                        item["commodity"],
                        item["variety"],
                        item["min_price"],
                        item["max_price"],
                        item["modal_price"],
                        item["source"],
                        item["fetched_at"],
                    ),
                )
        return len(cleaned)
    except (sqlite3.Error, OSError) as exc:
        logger.warning("SQLite error writing mandi_history (%s); using memory.", exc)
        for item in cleaned:
            key = (
                item["arrival_date"],
                item["state"].lower(),
                item["district"].lower(),
                item["market"].lower(),
                item["commodity"].lower(),
                item["variety"].lower(),
            )
            idx = next(
                (
                    i
                    for i, row in enumerate(_MEM_MANDI_HISTORY)
                    if (
                        row["arrival_date"],
                        row["state"].lower(),
                        row["district"].lower(),
                        row["market"].lower(),
                        row["commodity"].lower(),
                        row["variety"].lower(),
                    )
                    == key
                ),
                None,
            )
            if idx is None:
                _MEM_MANDI_HISTORY.append(item)
            else:
                _MEM_MANDI_HISTORY[idx] = item
        return len(cleaned)


def _filter_mandi_rows(
    rows: List[Dict[str, Any]],
    commodity: str = "",
    state: str = "",
    district: str = "",
    market: str = "",
) -> List[Dict[str, Any]]:
    terms = _commodity_terms(commodity)
    state_low = str(state or "").strip().lower()
    district_low = str(district or "").strip().lower()
    market_low = str(market or "").strip().lower()
    if market_low == "all":
        market_low = ""

    matched_comm = [
        r
        for r in rows
        if not terms or any(t in str(r.get("commodity") or "").lower() for t in terms)
    ]
    if not matched_comm:
        return []

    if state_low:
        state_rows = [
            r for r in matched_comm if state_low in str(r.get("state") or "").lower()
        ]
        if state_rows:
            matched_comm = state_rows

    if market_low:
        mkt_rows = [
            r
            for r in matched_comm
            if market_low in str(r.get("market") or "").lower()
            or market_low in str(r.get("district") or "").lower()
        ]
        if mkt_rows:
            return mkt_rows

    if district_low:
        dist_rows = [
            r
            for r in matched_comm
            if district_low in str(r.get("district") or "").lower()
            or district_low in str(r.get("market") or "").lower()
        ]
        if dist_rows:
            return dist_rows

    return matched_comm


def _load_all_mandi_history() -> List[Dict[str, Any]]:
    try:
        with _connect() as conn:
            cur = conn.execute(
                """
                SELECT arrival_date, state, district, market, commodity, variety,
                       min_price, max_price, modal_price, source, fetched_at
                FROM mandi_history
                ORDER BY arrival_date DESC, fetched_at DESC
                """
            )
            return [dict(r) for r in cur.fetchall()]
    except (sqlite3.Error, OSError) as exc:
        logger.warning("SQLite error reading mandi_history (%s); checking memory.", exc)
        return list(
            sorted(
                _MEM_MANDI_HISTORY,
                key=lambda r: (r.get("arrival_date", ""), r.get("fetched_at", "")),
                reverse=True,
            )
        )


def get_cached_mandi_latest(
    commodity: str = "",
    state: str = "",
    district: str = "",
    market: str = "",
    limit: int = 10,
) -> Dict[str, Any]:
    """Return latest real cached mandi records and last_updated date/timestamp."""
    all_rows = _load_all_mandi_history()
    filtered = _filter_mandi_rows(all_rows, commodity=commodity, state=state, district=district, market=market)
    if not filtered:
        return {"records": [], "last_updated": "", "latest_arrival_date": ""}
    latest_arrival = max(str(r.get("arrival_date") or "") for r in filtered)
    latest_fetched = max(str(r.get("fetched_at") or "") for r in filtered)
    latest_rows = [r for r in filtered if r.get("arrival_date") == latest_arrival]
    return {
        "records": latest_rows[:limit] if latest_rows else filtered[:limit],
        "last_updated": latest_fetched or latest_arrival,
        "latest_arrival_date": latest_arrival,
    }


def get_mandi_history_series(
    commodity: str = "",
    state: str = "",
    district: str = "",
    market: str = "",
    days: int = 30,
) -> List[Dict[str, Any]]:
    """Return chronological daily average series from real mandi_history rows."""
    all_rows = _load_all_mandi_history()
    filtered = _filter_mandi_rows(all_rows, commodity=commodity, state=state, district=district, market=market)
    if not filtered:
        return []
    by_date: Dict[str, List[float]] = {}
    for row in filtered:
        dt = str(row.get("arrival_date") or "").strip()[:10]
        if not dt:
            continue
        try:
            price = float(row["modal_price"])
        except (KeyError, TypeError, ValueError):
            continue
        by_date.setdefault(dt, []).append(price)
    ordered_dates = sorted(by_date.keys())[-max(1, int(days or 30)) :]
    return [
        {"date": dt, "price": round(sum(by_date[dt]) / len(by_date[dt]), 2)}
        for dt in ordered_dates
    ]
