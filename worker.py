"""
worker.py — Standalone proactive disease-risk alert & 3-day follow-up worker.
Run independently from Flask/Vercel on a persistent host (Render/Railway/VPS/local):
  python worker.py --dry-run --once
  python worker.py --once
  python worker.py
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

# Ensure api/ modules are importable regardless of cwd
_ROOT_DIR = Path(__file__).resolve().parent
_API_DIR = _ROOT_DIR / "api"
if str(_API_DIR) not in sys.path:
    sys.path.insert(0, str(_API_DIR))

import disease_risk  # noqa: E402
import market_price  # noqa: E402
import proactive_call  # noqa: E402
import sms_gateway  # noqa: E402
import storage  # noqa: E402

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("kisan_worker")


def _get_ist_tz():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo("Asia/Kolkata")
    except Exception:
        return timezone(timedelta(hours=5, minutes=30))


def parse_calling_window(window_str: Optional[str] = None) -> Tuple[int, int, int, int]:
    """Parse QUIET_HOURS='08:00-19:00' permitted calling window in Asia/Kolkata."""
    raw = (window_str or os.environ.get("QUIET_HOURS", "08:00-19:00") or "08:00-19:00").strip()
    try:
        start_s, end_s = raw.split("-", 1)
        sh, sm = [int(x) for x in start_s.strip().split(":")]
        eh, em = [int(x) for x in end_s.strip().split(":")]
        return sh, sm, eh, em
    except Exception:
        logger.warning("Invalid QUIET_HOURS=%r; falling back to 08:00-19:00.", raw)
        return 8, 0, 19, 0


def is_within_calling_hours(
    now_dt: Optional[datetime] = None,
    window_str: Optional[str] = None,
) -> bool:
    """Return True only when local Asia/Kolkata time falls inside permitted hours."""
    ist = _get_ist_tz()
    current = (now_dt.astimezone(ist) if (now_dt and now_dt.tzinfo) else (now_dt.replace(tzinfo=ist) if now_dt else datetime.now(ist)))
    sh, sm, eh, em = parse_calling_window(window_str)
    cur_mins = current.hour * 60 + current.minute
    start_mins = sh * 60 + sm
    end_mins = eh * 60 + em
    if start_mins <= end_mins:
        return start_mins <= cur_mins < end_mins
    return cur_mins >= start_mins or cur_mins < end_mins


def get_worker_config() -> Dict[str, Any]:
    return {
        "scheduler_enabled": os.environ.get("SCHEDULER_ENABLED", "true").strip().lower() in ("1", "true", "yes"),
        "call_mode": (os.environ.get("CALL_MODE", "simulation") or "simulation").strip().lower(),
        "quiet_hours": os.environ.get("QUIET_HOURS", "08:00-19:00").strip(),
        "max_alerts_per_day": int(os.environ.get("MAX_ALERTS_PER_FARMER_PER_DAY", "2") or 2),
        "cooldown_days": int(os.environ.get("ALERT_COOLDOWN_DAYS", "7") or 7),
        "public_base_url": (os.environ.get("PUBLIC_BASE_URL") or os.environ.get("NGROK_PUBLIC_URL") or "").strip().rstrip("/"),
    }


def _place_live_twilio_call(
    to_phone: str,
    crop: str,
    disease_en: str,
    lang: str,
    public_base_url: str,
) -> Dict[str, Any]:
    client = sms_gateway._client
    from_number = sms_gateway._FROM_NUMBER
    if not client or not from_number:
        return {"status": "failed", "error": "Twilio credentials or TWILIO_PHONE_NUMBER missing."}
    if not public_base_url:
        return {"status": "failed", "error": "PUBLIC_BASE_URL must be configured for live Twilio callbacks."}

    qs = urlencode({"phone": to_phone, "crop": crop, "disease": disease_en, "risk": "High", "lang": lang})
    webhook_url = f"{public_base_url}/api/proactive/twilio/voice?{qs}"
    try:
        call = client.calls.create(url=webhook_url, to=to_phone, from_=from_number)
        return {"status": str(getattr(call, "status", "queued")), "call_sid": str(getattr(call, "sid", "")), "to": to_phone}
    except Exception as exc:
        logger.warning("Twilio live outbound call failed for %s: %s", to_phone, exc)
        return {"status": "failed", "error": str(exc), "to": to_phone}


def run_daily_alert_job(
    dry_run: bool = False,
    call_mode_override: Optional[str] = None,
    now_dt: Optional[datetime] = None,
    ignore_quiet_hours: bool = False,
) -> Dict[str, Any]:
    """Evaluate disease risk for opted-in farmers and trigger simulated or live calls."""
    cfg = get_worker_config()
    call_mode = (call_mode_override or cfg["call_mode"]).lower()
    if call_mode not in ("simulation", "live"):
        call_mode = "simulation"
    simulated = call_mode != "live"

    if not ignore_quiet_hours and not is_within_calling_hours(now_dt=now_dt, window_str=cfg["quiet_hours"]):
        logger.info("Outside permitted calling hours (%s Asia/Kolkata); skipping outbound alerts.", cfg["quiet_hours"])
        return {
            "status": "skipped_quiet_hours",
            "call_mode": call_mode,
            "quiet_hours": cfg["quiet_hours"],
            "dry_run": bool(dry_run),
            "called": [],
            "skipped": [],
        }

    all_farmers = storage.list_farmers(opted_in_only=False)
    eligible_farmers = [f for f in all_farmers if f.get("opt_in") and f.get("consent")]
    non_consented_count = len(all_farmers) - len(eligible_farmers)
    if non_consented_count:
        logger.info("Excluding %d farmer(s) without opt_in+consent.", non_consented_count)

    called: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []

    for farmer in eligible_farmers:
        phone = farmer.get("phone", "")
        crop = (farmer.get("crop_type") or "").strip()
        lang = (farmer.get("preferred_language") or "en").strip()
        if lang not in ("en", "te"):
            lang = "en"

        if not crop:
            reason = "missing_crop"
            logger.info("Skipping %s: %s", phone, reason)
            skipped.append({"phone": phone, "reason": reason})
            continue

        if storage.count_alert_calls_today(phone) >= cfg["max_alerts_per_day"]:
            reason = "daily_cap_reached"
            logger.info("Skipping %s (%s): %s", phone, crop, reason)
            skipped.append({"phone": phone, "crop": crop, "reason": reason})
            continue

        try:
            lat = float(farmer.get("latitude") or 14.4426)
            lon = float(farmer.get("longitude") or 79.9865)
        except (TypeError, ValueError):
            lat, lon = 14.4426, 79.9865

        risk_report = disease_risk.evaluate_disease_risk(
            latitude=lat,
            longitude=lon,
            crop=crop,
            lang=lang,
            phone=phone,
            send_sms_if_high=False,
        )

        if not risk_report.get("crop_matched_rules"):
            reason = f"no_matching_disease_rule_for_crop:{crop}"
            logger.info("Skipping %s: %s", phone, reason)
            skipped.append({"phone": phone, "crop": crop, "reason": reason})
            continue

        high_alerts = [a for a in risk_report.get("alerts", []) if a.get("risk_level") == "High"]
        if not high_alerts:
            reason = f"risk_level_{risk_report.get('overall_risk', 'Low').lower()}"
            logger.info("Skipping %s (%s): %s", phone, crop, reason)
            skipped.append({"phone": phone, "crop": crop, "reason": reason})
            continue

        top_alert = high_alerts[0]
        disease_en = top_alert.get("disease_en", "Crop Disease")
        disease_te = top_alert.get("disease_te", disease_en)

        if storage.has_recent_crop_disease_alert(phone, crop, disease_en, cooldown_days=cfg["cooldown_days"]):
            reason = "cooldown_active"
            logger.info("Skipping %s (%s / %s): %s", phone, crop, disease_en, reason)
            skipped.append({"phone": phone, "crop": crop, "disease": disease_en, "reason": reason})
            continue

        if dry_run:
            msg = (
                f"[DRY-RUN] WOULD CALL {phone} (mode={call_mode}, lang={lang}) "
                f"crop={crop} disease={disease_en} reason=High risk weather ({risk_report.get('weather_metrics')})"
            )
            logger.info(msg)
            print(msg)
            called.append(
                {
                    "phone": phone,
                    "crop": crop,
                    "disease": disease_en,
                    "language": lang,
                    "mode": call_mode,
                    "dry_run": True,
                    "reason": "high_risk_weather",
                }
            )
            continue

        if simulated:
            opened = proactive_call.start_proactive_session(
                phone=phone,
                crop=crop,
                disease_en=disease_en,
                disease_te=disease_te,
                risk_level="High",
                lang=lang,
                advice_en=top_alert.get("advice_en", ""),
                advice_te=top_alert.get("advice_te", ""),
                source_reference=top_alert.get("source_reference", ""),
                simulated=True,
            )
            called.append(
                {
                    "phone": phone,
                    "crop": crop,
                    "disease": disease_en,
                    "language": lang,
                    "mode": "simulation",
                    "session_sid": opened.get("session_sid"),
                    "simulated": True,
                }
            )
        else:
            live_res = _place_live_twilio_call(phone, crop, disease_en, lang, cfg["public_base_url"])
            storage.log_call(
                farmer=phone,
                call_type="proactive_alert",
                risk="High",
                outcome=f"live_call_{live_res.get('status', 'unknown')}",
                language=lang,
                meta={
                    "crop": crop,
                    "disease": disease_en,
                    "disease_te": disease_te,
                    "call_sid": live_res.get("call_sid", ""),
                    "error": live_res.get("error", ""),
                    "simulated": False,
                },
                simulated=False,
            )
            called.append(
                {
                    "phone": phone,
                    "crop": crop,
                    "disease": disease_en,
                    "language": lang,
                    "mode": "live",
                    "twilio": live_res,
                    "simulated": False,
                }
            )

    return {
        "status": "completed",
        "call_mode": call_mode,
        "dry_run": bool(dry_run),
        "eligible_farmers": len(eligible_farmers),
        "excluded_non_consented": non_consented_count,
        "called_count": len(called),
        "called": called,
        "skipped_count": len(skipped),
        "skipped": skipped,
    }


def run_followup_job(
    dry_run: bool = False,
    call_mode_override: Optional[str] = None,
    min_age_days: int = 3,
) -> Dict[str, Any]:
    """Send 3-day follow-up SMS (or log simulated dispatch) for past alerts/advice without duplicates."""
    cfg = get_worker_config()
    call_mode = (call_mode_override or cfg["call_mode"]).lower()
    if call_mode not in ("simulation", "live"):
        call_mode = "simulation"
    simulated = call_mode != "live"

    due_items = storage.list_due_followup_alerts(min_age_days=min_age_days, lookback_days=14)
    dispatched: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []

    for item in due_items:
        phone = item["farmer_phone"]
        farmer = storage.get_farmer(phone)
        if not farmer or not (farmer.get("opt_in") and farmer.get("consent")):
            skipped.append({"phone": phone, "reason": "opted_out_or_missing_consent"})
            continue

        crop = item.get("crop", "")
        disease = item.get("disease", "")
        if storage.has_followup_for_alert(phone, crop=crop, disease=disease, advisory_time=item.get("advisory_time", "")):
            skipped.append({"phone": phone, "crop": crop, "reason": "duplicate_followup"})
            continue

        lang = farmer.get("preferred_language") or item.get("language", "en")
        sms_msg = (
            f"కిసాన్ అలర్ట్ ఫాలో-అప్: మీ {crop or 'పంట'} ({disease or 'సలహా'}) సమస్యపై మా సలహా ఉపయోగపడిందా? "
            f"1 = అవును, 2 = లేదు అని రిప్లై ఇవ్వండి. అలర్ట్లు ఆపడానికి 9 పంపండి."
            if lang == "te"
            else (
                f"Kisan Alert Follow-up: Did our advice for {crop or 'your crop'} ({disease or 'alert'}) help? "
                f"Reply 1 = Yes, 2 = No. Reply 9 to stop alerts."
            )
        )

        if dry_run:
            msg = f"[DRY-RUN] WOULD SEND FOLLOWUP to {phone} (crop={crop}, disease={disease}, advisory_time={item.get('advisory_time')})"
            logger.info(msg)
            print(msg)
            dispatched.append({"phone": phone, "crop": crop, "disease": disease, "dry_run": True})
            continue

        if not simulated:
            sms_res = sms_gateway.send_sms(phone, sms_msg)
            status_val = "sent" if sms_res.get("status") not in ("failed", "demo_skipped") else "pending"
        else:
            sms_res = {"status": "simulated_followup", "to": phone, "body": sms_msg}
            status_val = "sent"

        row_sim = bool(simulated or item.get("simulated", False))
        fup_row = storage.add_followup(
            farmer_phone=phone,
            crop=crop,
            disease=disease,
            advisory_time=item.get("advisory_time"),
            status=status_val,
            simulated=row_sim,
            response_text="",
        )
        storage.log_call(
            farmer=phone,
            call_type="followup_sms",
            risk="",
            outcome=sms_res.get("status", "sent"),
            language=lang,
            meta={"crop": crop, "disease": disease, "followup_id": fup_row.get("id"), "simulated": row_sim},
            simulated=row_sim,
        )
        dispatched.append({"phone": phone, "crop": crop, "disease": disease, "followup": fup_row, "simulated": row_sim})

    return {
        "status": "completed",
        "call_mode": call_mode,
        "dry_run": bool(dry_run),
        "dispatched_count": len(dispatched),
        "dispatched": dispatched,
        "skipped_count": len(skipped),
        "skipped": skipped,
    }


def run_mandi_fetch_job(dry_run: bool = False) -> Dict[str, Any]:
    """Fetch official daily AGMARKNET mandi prices for saved farmers' crops/districts into mandi_history."""
    try:
        summary = market_price.fetch_and_cache_daily_mandi(dry_run=dry_run)
        if dry_run and summary.get("targets"):
            for target in summary["targets"]:
                msg = (
                    f"[DRY-RUN] WOULD FETCH MANDI: crop={target.get('crop')} "
                    f"district={target.get('district') or 'state-level'} state={target.get('state')}"
                )
                logger.info(msg)
                print(msg)
        return summary
    except Exception as exc:
        logger.warning("Daily mandi fetch job failed: %s", exc)
        return {"status": "failed", "error": str(exc), "fetched": 0, "saved_rows": 0}


def run_worker_cycle(
    dry_run: bool = False,
    call_mode_override: Optional[str] = None,
    ignore_quiet_hours: bool = False,
) -> Dict[str, Any]:
    mandi = run_mandi_fetch_job(dry_run=dry_run)
    alerts = run_daily_alert_job(
        dry_run=dry_run,
        call_mode_override=call_mode_override,
        ignore_quiet_hours=ignore_quiet_hours,
    )
    followups = run_followup_job(dry_run=dry_run, call_mode_override=call_mode_override)
    return {"mandi": mandi, "alerts": alerts, "followups": followups}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Kisan Alert standalone proactive call & follow-up worker")
    parser.add_argument("--once", action="store_true", help="Run one cycle and exit")
    parser.add_argument("--dry-run", action="store_true", help="Print who would be called without writing to DB")
    parser.add_argument("--followups-only", action="store_true", help="Run only the 3-day follow-up check")
    parser.add_argument("--mandi-only", action="store_true", help="Run only the daily official mandi price fetch")
    parser.add_argument("--mode", choices=["simulation", "live"], default=None, help="Override CALL_MODE")
    parser.add_argument("--ignore-quiet-hours", action="store_true", help="Run even outside QUIET_HOURS window (for testing/demos)")
    parser.add_argument("--interval-hours", type=float, default=24.0, help="Daemon interval in hours (default 24)")
    args = parser.parse_args(argv)

    cfg = get_worker_config()
    if args.once or args.dry_run:
        if args.mandi_only:
            res = run_mandi_fetch_job(dry_run=args.dry_run)
        elif args.followups_only:
            res = run_followup_job(dry_run=args.dry_run, call_mode_override=args.mode)
        else:
            res = run_worker_cycle(
                dry_run=args.dry_run,
                call_mode_override=args.mode,
                ignore_quiet_hours=args.ignore_quiet_hours,
            )
        logger.info("Worker run summary: %s", res)
        return 0

    if not cfg["scheduler_enabled"]:
        logger.info("SCHEDULER_ENABLED is false; exiting worker.")
        return 0

    try:
        from apscheduler.schedulers.blocking import BlockingScheduler  # type: ignore
        scheduler = BlockingScheduler(timezone="Asia/Kolkata")
        scheduler.add_job(
            lambda: run_worker_cycle(call_mode_override=args.mode, ignore_quiet_hours=args.ignore_quiet_hours),
            "interval",
            hours=args.interval_hours,
            next_run_time=datetime.now(_get_ist_tz()),
        )
        logger.info("Starting APScheduler worker (interval=%.1fh, mode=%s)", args.interval_hours, args.mode or cfg["call_mode"])
        scheduler.start()
    except ImportError:
        interval_sec = max(60.0, float(args.interval_hours) * 3600.0)
        logger.info("Starting loop worker (APScheduler optional; interval=%.1fh, mode=%s)", args.interval_hours, args.mode or cfg["call_mode"])
        while True:
            try:
                run_worker_cycle(call_mode_override=args.mode, ignore_quiet_hours=args.ignore_quiet_hours)
            except Exception as exc:
                logger.exception("Worker cycle failed: %s", exc)
            time.sleep(interval_sec)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
