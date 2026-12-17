"""Flask Blueprint for public config, extension-office lookup, and ADMIN_TOKEN-gated bulk/admin routes."""

from __future__ import annotations

import csv
import io
import logging
import os
from collections import Counter

from flask import Blueprint, Response, jsonify, request

from admin_auth import require_admin_token
from extension_office import find_nearest_office
from sms_gateway import dispatch_severe_weather_alert, send_sms
import storage
from weather_alert import get_weather_alert

logger = logging.getLogger(__name__)

admin_bp = Blueprint("admin_routes", __name__)


@admin_bp.route("/api/public-config", methods=["GET"])
def public_config():
    """Return configured helpline and regional contact strings from .env (no hardcoded personal numbers)."""
    return jsonify(
        {
            "helpline_phone": os.environ.get("HELPLINE_PHONE", "").strip(),
            "meo_phone": os.environ.get("MEO_PHONE", "").strip(),
            "lab_phone": os.environ.get("LAB_PHONE", "").strip(),
            "pest_unit_phone": os.environ.get("PEST_UNIT_PHONE", "").strip(),
            "state_relief_phone": os.environ.get("STATE_RELIEF_PHONE", "1070").strip(),
            "officer_phone": os.environ.get("OFFICER_PHONE", "").strip(),
        }
    )


@admin_bp.route("/api/extension-office", methods=["GET"])
def extension_office_lookup():
    """Return nearest RSK / agriculture extension office from extension_office.py."""
    try:
        lat = float(request.args.get("lat", 14.4426))
        lon = float(request.args.get("lon", 79.9865))
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid lat/lon parameters"}), 400
    office = find_nearest_office(lat, lon)
    return jsonify(office)


def _extract_district(location: str) -> str:
    parts = [p.strip() for p in str(location or "").split(",") if p.strip()]
    if len(parts) >= 2:
        return parts[-2]
    return parts[0] if parts else "Unknown"


def _compute_admin_metrics() -> dict:
    farmers = storage.list_farmers()
    farmer_by_phone = {f.get("phone"): f for f in farmers}
    call_logs = storage.list_call_logs(limit=1000)
    feedback_rows = storage.list_feedback(limit=500)
    followups = storage.list_followups(limit=500)
    queries = storage.list_query_logs(limit=500)

    calls_by_mode = {
        "simulated": {"total": 0, "calls": 0, "sms": 0},
        "live": {"total": 0, "calls": 0, "sms": 0},
    }
    outcomes_by_key = {
        "key_1_advice": 0,
        "key_2_qa": 0,
        "key_3_sms": 0,
        "key_9_opt_out": 0,
        "timeout": 0,
        "other": 0,
    }
    high_risk_by_district = Counter()
    high_risk_by_crop = Counter()
    stt_vals, llm_vals, tts_vals = [], [], []

    for row in call_logs:
        mode_key = "simulated" if row.get("simulated") else "live"
        calls_by_mode[mode_key]["total"] += 1
        ctype = str(row.get("type", "") or "").lower()
        outcome = str(row.get("outcome", "") or "").lower()
        if "sms" in ctype or outcome == "sms_sent_key3":
            calls_by_mode[mode_key]["sms"] += 1
        else:
            calls_by_mode[mode_key]["calls"] += 1

        if outcome == "advice_key1":
            outcomes_by_key["key_1_advice"] += 1
        elif outcome.startswith("qa_") or outcome == "asr_empty_or_low_confidence" or ctype == "proactive_alert_qa":
            outcomes_by_key["key_2_qa"] += 1
        elif outcome == "sms_sent_key3":
            outcomes_by_key["key_3_sms"] += 1
        elif outcome == "opt_out_key9":
            outcomes_by_key["key_9_opt_out"] += 1
        elif outcome == "no_input_timeout":
            outcomes_by_key["timeout"] += 1
        else:
            outcomes_by_key["other"] += 1

        if str(row.get("risk", "")).lower() == "high" and ctype in ("proactive_alert", "proactive_alert_call"):
            meta = row.get("meta") or {}
            crop_name = str(meta.get("crop") or "Unknown").strip() or "Unknown"
            high_risk_by_crop[crop_name] += 1
            f_prof = farmer_by_phone.get(row.get("farmer", ""), {})
            dist = _extract_district(f_prof.get("location", ""))
            high_risk_by_district[dist] += 1

        lat = row.get("latency") or {}
        if isinstance(lat, dict):
            if "stt_ms" in lat and lat["stt_ms"] is not None:
                stt_vals.append(float(lat["stt_ms"]))
            if "llm_ms" in lat and lat["llm_ms"] is not None:
                llm_vals.append(float(lat["llm_ms"]))
            if "tts_ms" in lat and lat["tts_ms"] is not None:
                tts_vals.append(float(lat["tts_ms"]))

    followups_summary = {
        "total": len(followups),
        "pending": sum(1 for f in followups if f.get("status") == "pending"),
        "sent": sum(1 for f in followups if f.get("status") == "sent"),
        "answered": sum(1 for f in followups if f.get("status") == "answered"),
        "improved_yes": sum(1 for f in followups if f.get("improved") is True),
        "improved_no": sum(1 for f in followups if f.get("improved") is False),
        "recent": followups[:20],
    }

    key2_questions = [
        q.get("question", "").strip()
        for q in queries
        if q.get("channel") in ("proactive_voice", "proactive_voice_sim") and q.get("question", "").strip()
    ]
    top_key2_questions = [
        {"question": q_txt, "count": cnt}
        for q_txt, cnt in Counter(key2_questions).most_common(10)
    ]

    avg_latency_ms = {
        "samples": max(len(stt_vals), len(llm_vals), len(tts_vals)),
        "stt_ms": round(sum(stt_vals) / len(stt_vals), 2) if stt_vals else None,
        "llm_ms": round(sum(llm_vals) / len(llm_vals), 2) if llm_vals else None,
        "tts_ms": round(sum(tts_vals) / len(tts_vals), 2) if tts_vals else None,
    }

    return {
        "has_data": bool(farmers or call_logs or followups or queries),
        "farmers_count": len(farmers),
        "opted_in_count": sum(1 for f in farmers if f.get("opt_in") and f.get("consent")),
        "opt_out_count": sum(1 for f in farmers if not f.get("opt_in")),
        "calls_count": len(call_logs),
        "feedback_count": len(feedback_rows),
        "followups_count": len(followups),
        "queries_count": len(queries),
        "calls_by_mode": calls_by_mode,
        "outcomes_by_key": outcomes_by_key,
        "followups_summary": followups_summary,
        "top_key2_questions": top_key2_questions,
        "high_risk_by_district": [{"district": k, "count": v} for k, v in high_risk_by_district.most_common()],
        "high_risk_by_crop": [{"crop": k, "count": v} for k, v in high_risk_by_crop.most_common()],
        "avg_latency_ms": avg_latency_ms,
        "recent_calls": call_logs[:25],
        "recent_queries": queries[:20],
    }


@admin_bp.route("/api/admin/summary", methods=["GET"])
def admin_summary():
    """Real SQLite-backed summary endpoint (requires ADMIN_TOKEN)."""
    denied = require_admin_token(request)
    if denied:
        return denied
    return jsonify(_compute_admin_metrics())


@admin_bp.route("/api/admin/export-call-log.csv", methods=["GET"])
def admin_export_call_log_csv():
    """Export real call_log rows as CSV (requires ADMIN_TOKEN)."""
    denied = require_admin_token(request)
    if denied:
        return denied

    rows = storage.list_call_logs(limit=2000)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        ["id", "time", "farmer", "type", "risk", "outcome", "duration", "language", "simulated", "stt_ms", "llm_ms", "tts_ms", "crop", "disease"]
    )
    for r in rows:
        lat = r.get("latency") or {}
        meta = r.get("meta") or {}
        writer.writerow(
            [
                r.get("id", ""),
                r.get("time", ""),
                r.get("farmer", ""),
                r.get("type", ""),
                r.get("risk", ""),
                r.get("outcome", ""),
                r.get("duration", 0.0),
                r.get("language", ""),
                bool(r.get("simulated", False)),
                lat.get("stt_ms", ""),
                lat.get("llm_ms", ""),
                lat.get("tts_ms", ""),
                meta.get("crop", ""),
                meta.get("disease", ""),
            ]
        )
    return Response(
        buf.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=kisan_alert_call_log.csv"},
    )


@admin_bp.route("/api/admin/trigger-alerts", methods=["POST"])
def admin_bulk_trigger_alerts():
    """Admin-only bulk weather alert dispatch across opted-in or listed farmers."""
    denied = require_admin_token(request)
    if denied:
        return denied

    data = request.get_json(silent=True) or {}
    phones = data.get("phones") or []
    all_farmers = bool(data.get("all_farmers"))

    targets = []
    if all_farmers:
        targets = storage.list_farmers(opted_in_only=True)
    elif isinstance(phones, list):
        for p in phones:
            prof = storage.get_farmer(str(p))
            if prof:
                targets.append(prof)

    results = []
    for prof in targets:
        try:
            lat = float(prof.get("latitude") or 14.4426)
            lon = float(prof.get("longitude") or 79.9865)
        except (TypeError, ValueError):
            lat, lon = 14.4426, 79.9865
        lang = prof.get("preferred_language", "en")
        weather_data = get_weather_alert(lat, lon, lang)
        res = dispatch_severe_weather_alert(
            phone=prof["phone"],
            crop=prof.get("crop_type", "Rice"),
            location=prof.get("location", "farm"),
            weather_data=weather_data,
        )
        storage.log_call(
            farmer=prof["phone"],
            call_type="bulk_weather_alert",
            risk=res.get("alert_type", ""),
            outcome=res.get("status", ""),
            language=lang,
        )
        results.append(res)

    return jsonify({"status": "completed", "processed": len(results), "results": results})


@admin_bp.route("/api/admin/sos/broadcast", methods=["POST"])
def admin_bulk_sos_broadcast():
    """Admin-only bulk SOS broadcast to listed/opted-in farmers."""
    denied = require_admin_token(request)
    if denied:
        return denied

    data = request.get_json(silent=True) or {}
    message = str(data.get("message", "")).strip()
    if not message:
        return jsonify({"error": "Missing 'message' field"}), 400

    targets = (
        [f["phone"] for f in storage.list_farmers(opted_in_only=True)]
        if data.get("all_farmers")
        else [storage.normalize_phone(p) for p in (data.get("phones") or []) if storage.normalize_phone(p)]
    )

    sent = [send_sms(phone, message) for phone in targets]
    officer_phone = os.environ.get("OFFICER_PHONE", "").strip()
    if officer_phone:
        send_sms(officer_phone, message)

    return jsonify({"status": "dispatched", "count": len(sent), "results": sent})


@admin_bp.route("/api/admin/run-alerts", methods=["POST"])
def admin_run_proactive_alerts():
    """Admin-only on-demand trigger for Phase 4 daily proactive alert & followup jobs."""
    denied = require_admin_token(request)
    if denied:
        return denied

    data = request.get_json(silent=True) or {}
    dry_run = bool(data.get("dry_run", False))
    mode = data.get("mode")
    ignore_quiet = bool(data.get("ignore_quiet_hours", True))

    import sys
    from pathlib import Path
    root_dir = str(Path(__file__).resolve().parent.parent)
    if root_dir not in sys.path:
        sys.path.insert(0, root_dir)
    import worker

    result = worker.run_worker_cycle(
        dry_run=dry_run,
        call_mode_override=mode,
        ignore_quiet_hours=ignore_quiet,
    )
    return jsonify(result)
