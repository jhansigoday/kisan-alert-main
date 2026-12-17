"""Flask Blueprint for Phase 4 Proactive Alert Calls, Twilio webhooks, Follow-ups, and Web Simulator."""

from __future__ import annotations

import logging
import os
import tempfile
import uuid
from typing import Any, Dict

from flask import Blueprint, Response, jsonify, request
from twilio.twiml.voice_response import Gather, VoiceResponse

import disease_risk
import proactive_call
import storage
from twilio_security import require_twilio_signature

logger = logging.getLogger(__name__)

proactive_bp = Blueprint("proactive_routes", __name__)


def _public_base_url() -> str:
    configured = (os.environ.get("PUBLIC_BASE_URL") or os.environ.get("NGROK_PUBLIC_URL") or "").strip()
    if configured:
        return configured.rstrip("/")
    return request.host_url.rstrip("/")


def _twiml_response(xml_str: str) -> Response:
    return Response(xml_str, mimetype="text/xml")


def _resolve_rule_defaults(crop: str, disease: str = "") -> Dict[str, str]:
    rules = disease_risk.load_disease_risk_rules()
    crop_l = (crop or "").strip().lower()
    dis_l = (disease or "").strip().lower()
    chosen = None
    for rule in rules:
        aliases = [str(a).lower() for a in rule.get("aliases", [rule.get("crop", "")])]
        if crop_l and any(crop_l in a or a in crop_l for a in aliases):
            if not dis_l or dis_l in str(rule.get("disease_en", "")).lower():
                chosen = rule
                break
            if chosen is None:
                chosen = rule
    if not chosen and rules:
        chosen = rules[0]
    if not chosen:
        return {
            "crop": crop or "Rice",
            "disease_en": disease or "Crop Disease",
            "disease_te": disease or "పంట తెగులు",
            "advice_en": "",
            "advice_te": "",
            "source_reference": "",
        }
    high_adv = (chosen.get("advice") or {}).get("High") or {}
    return {
        "crop": chosen.get("crop") or crop or "Rice",
        "disease_en": disease or chosen.get("disease_en") or "Disease",
        "disease_te": chosen.get("disease_te") or disease or "తెగులు",
        "advice_en": high_adv.get("en", ""),
        "advice_te": high_adv.get("te", ""),
        "source_reference": chosen.get("source_reference", ""),
    }


@proactive_bp.route("/api/proactive/twilio/voice", methods=["POST", "GET"])
@require_twilio_signature
def twilio_proactive_voice():
    """Initial Twilio webhook for outbound proactive risk alert call."""
    call_sid = request.values.get("CallSid") or request.args.get("session_sid") or f"TW_{uuid.uuid4().hex[:10]}"
    phone = request.values.get("To") or request.values.get("From") or request.args.get("phone") or ""
    crop = request.args.get("crop") or "Rice"
    disease = request.args.get("disease") or ""
    risk_level = request.args.get("risk") or "High"
    lang = request.args.get("lang") or "en"

    session = storage.get_call_session(call_sid, session_type=proactive_call.SESSION_TYPE)
    if not session:
        defaults = _resolve_rule_defaults(crop, disease)
        opened = proactive_call.start_proactive_session(
            phone=phone,
            crop=defaults["crop"],
            disease_en=defaults["disease_en"],
            disease_te=defaults["disease_te"],
            risk_level=risk_level,
            lang=lang,
            advice_en=defaults["advice_en"],
            advice_te=defaults["advice_te"],
            source_reference=defaults["source_reference"],
            simulated=False,
            call_sid=call_sid,
        )
        prompt_text = opened["text"]
    else:
        prompt_text = proactive_call._build_opening_prompt(
            crop=session.get("crop", "Rice"),
            disease_en=session.get("disease_en", "Disease"),
            disease_te=session.get("disease_te", "తెగులు"),
            risk_level=session.get("risk_level", "High"),
            days=int(session.get("days", 7)),
            lang=session.get("language", lang),
            simulated=False,
        )

    base = _public_base_url()
    action_url = f"{base}/api/proactive/twilio/gather?session_sid={call_sid}"
    timeout_url = f"{base}/api/proactive/twilio/gather?session_sid={call_sid}&timeout=1"
    twiml = proactive_call.build_twilio_gather_twiml(call_sid, prompt_text, lang, action_url, timeout_url)
    return _twiml_response(twiml)


@proactive_bp.route("/api/proactive/twilio/gather", methods=["POST"])
@require_twilio_signature
def twilio_proactive_gather():
    """Handle Twilio DTMF 1/2/3/9 or no-input timeout on proactive alert calls."""
    call_sid = request.args.get("session_sid") or request.values.get("CallSid") or ""
    is_timeout = request.args.get("timeout") == "1"
    digits = "" if is_timeout else str(request.values.get("Digits", "")).strip()

    session = storage.get_call_session(call_sid, session_type=proactive_call.SESSION_TYPE)
    if not session:
        resp = VoiceResponse()
        proactive_call._say_safe(resp, "Session expired. Goodbye.", "en")
        resp.hangup()
        return _twiml_response(str(resp))

    lang = session.get("language", "en")
    result = proactive_call.process_proactive_step(call_sid, digit=digits)

    resp = VoiceResponse()
    if result.get("awaiting_question"):
        base = _public_base_url()
        wait_msg = "One moment please. Please ask your farming question after the beep, then press pound."
        if lang == "te":
            wait_msg = "దయచేసి ఒక్క క్షణం ఆగండి. బీప్ తర్వాత మీ వ్యవసాయ ప్రశ్న అడిగి హాష్ నొక్కండి."
        proactive_call._say_safe(resp, wait_msg, lang)
        resp.record(
            action=f"{base}/api/proactive/twilio/recording?session_sid={call_sid}",
            method="POST",
            max_length=15,
            timeout=5,
            finish_on_key="#",
        )
        return _twiml_response(str(resp))

    if result.get("is_finished"):
        proactive_call._say_safe(resp, result.get("text", "Goodbye."), lang)
        resp.hangup()
        return _twiml_response(str(resp))

    base = _public_base_url()
    action_url = f"{base}/api/proactive/twilio/gather?session_sid={call_sid}"
    timeout_url = f"{base}/api/proactive/twilio/gather?session_sid={call_sid}&timeout=1"
    twiml = proactive_call.build_twilio_gather_twiml(
        call_sid, result.get("text", ""), lang, action_url, timeout_url
    )
    return _twiml_response(twiml)


@proactive_bp.route("/api/proactive/twilio/recording", methods=["POST"])
@require_twilio_signature
def twilio_proactive_recording():
    """Download Twilio <Record> audio with Basic Auth, transcribe via ASR, answer via RAG+LLM, play TTS."""
    call_sid = request.args.get("session_sid") or request.values.get("CallSid") or ""
    recording_url = str(request.values.get("RecordingUrl", "") or "").strip()
    session = storage.get_call_session(call_sid, session_type=proactive_call.SESSION_TYPE)
    if not session:
        resp = VoiceResponse()
        proactive_call._say_safe(resp, "Session not found. Goodbye.", "en")
        resp.hangup()
        return _twiml_response(str(resp))

    lang = session.get("language", "en")
    tmp_path = ""
    try:
        if recording_url:
            tmp_path = proactive_call.download_twilio_recording(recording_url, timeout=8.0)
        result = proactive_call.process_proactive_step(
            call_sid,
            audio_path=tmp_path,
            question_text="" if tmp_path else str(request.values.get("TranscriptionText", "") or ""),
        )
    except Exception as exc:
        logger.warning("Twilio recording download/ASR failed for %s: %s", call_sid, exc)
        session["awaiting_question"] = False
        storage.save_call_session(call_sid, session, session_type=proactive_call.SESSION_TYPE)
        result = {
            "text": (
                "Could not process audio clearly. Press 1 for advice, 3 for SMS, or 9 to stop alerts."
                if lang != "te"
                else "ఆడియో స్పష్టంగా అందలేదు. సలహాకు 1, SMSకు 3, అలర్ట్లు ఆపడానికి 9 నొక్కండి."
            ),
            "is_finished": False,
        }
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass

    base = _public_base_url()
    action_url = f"{base}/api/proactive/twilio/gather?session_sid={call_sid}"
    timeout_url = f"{base}/api/proactive/twilio/gather?session_sid={call_sid}&timeout=1"
    twiml = proactive_call.build_twilio_gather_twiml(
        call_sid, result.get("text", ""), lang, action_url, timeout_url
    )
    return _twiml_response(twiml)


@proactive_bp.route("/api/proactive/twilio/sms-reply", methods=["POST"])
@require_twilio_signature
def twilio_followup_sms_reply():
    """Handle inbound SMS replies for 3-day followups (1=yes, 2=no) or 9=stop alerts."""
    from_phone = str(request.values.get("From", "") or "").strip()
    body = str(request.values.get("Body", "") or "").strip()
    if body in ("9", "STOP", "stop", "Stop") and from_phone:
        storage.upsert_farmer(from_phone, {"opt_in": False})
        return _twiml_response(
            "<Response><Message>You have unsubscribed from Kisan Alert notifications.</Message></Response>"
        )

    improved = proactive_call.parse_followup_reply_text(body)
    if improved is None or not from_phone:
        return _twiml_response(
            "<Response><Message>Please reply 1 for Yes (improved) or 2 for No. Reply STOP to unsubscribe.</Message></Response>"
        )

    storage.record_followup_response(
        farmer_phone=from_phone,
        improved=improved,
        response_text=body,
        simulated=False,
    )
    ack = (
        "Thank you! Recorded: condition improved. "
        if improved
        else "Thank you! Recorded: no improvement yet. Please contact your local RSK / Agriculture Officer."
    )
    return _twiml_response(f"<Response><Message>{ack}</Message></Response>")


@proactive_bp.route("/api/proactive/followup-reply", methods=["POST"])
def api_followup_reply():
    """JSON endpoint to record a farmer followup reply (1=yes, 2=no) in live or simulation mode."""
    data = request.get_json(silent=True) or {}
    phone = str(data.get("phone", "") or "").strip()
    reply_raw = str(data.get("reply", data.get("digit", "")) or "").strip()
    crop = str(data.get("crop", "") or "").strip()
    disease = str(data.get("disease", "") or "").strip()
    simulated = bool(data.get("simulated", True))

    improved = proactive_call.parse_followup_reply_text(reply_raw)
    if not phone or improved is None:
        return jsonify({"error": "Provide 'phone' and valid reply ('1'/'yes' or '2'/'no')."}), 400

    record = storage.record_followup_response(
        farmer_phone=phone,
        improved=improved,
        response_text=reply_raw,
        crop=crop,
        disease=disease,
        simulated=simulated,
    )
    return jsonify({"status": "recorded", "followup": record})


@proactive_bp.route("/api/proactive/web/start", methods=["POST"])
def web_proactive_start():
    """Web Simulator: start a simulated proactive alert call for a chosen farmer, crop & forced risk."""
    data = request.get_json(silent=True) or {}
    phone = str(data.get("phone", "") or "").strip()
    farmer = storage.get_farmer(phone) if phone else None
    crop = str(data.get("crop") or (farmer.get("crop_type") if farmer else "") or "Rice").strip()
    disease = str(data.get("disease", "") or "").strip()
    risk_level = str(data.get("risk_level") or "High").strip().title()
    if risk_level not in ("Low", "Medium", "High"):
        risk_level = "High"
    lang = str(data.get("language") or (farmer.get("preferred_language") if farmer else "") or "en").strip()
    if lang not in ("en", "te"):
        lang = "en"

    defaults = _resolve_rule_defaults(crop, disease)
    opened = proactive_call.start_proactive_session(
        phone=phone,
        crop=defaults["crop"],
        disease_en=defaults["disease_en"],
        disease_te=defaults["disease_te"],
        risk_level=risk_level,
        days=int(data.get("days", 7) or 7),
        lang=lang,
        advice_en=defaults["advice_en"],
        advice_te=defaults["advice_te"],
        source_reference=defaults["source_reference"],
        simulated=True,
    )
    return jsonify(opened)


@proactive_bp.route("/api/proactive/web/step", methods=["POST"])
def web_proactive_step():
    """Web Simulator: handle keypad digit 1/2/3/9, timeout, typed question, or uploaded audio."""
    tmp_audio_path = ""
    if request.content_type and "multipart/form-data" in request.content_type:
        session_sid = str(request.form.get("session_sid", "")).strip()
        digit = str(request.form.get("digit", "")).strip()
        question_text = str(request.form.get("question_text", "")).strip()
        if "audio" in request.files and request.files["audio"].filename:
            fd, tmp_audio_path = tempfile.mkstemp(
                suffix=os.path.splitext(request.files["audio"].filename)[1] or ".wav"
            )
            os.close(fd)
            request.files["audio"].save(tmp_audio_path)
    else:
        data: Dict[str, Any] = request.get_json(silent=True) or {}
        session_sid = str(data.get("session_sid", "")).strip()
        digit = str(data.get("digit", "")).strip()
        question_text = str(data.get("question_text", "")).strip()

    try:
        res = proactive_call.process_proactive_step(
            session_sid=session_sid,
            digit=digit,
            question_text=question_text,
            audio_path=tmp_audio_path,
        )
        status_code = int(res.pop("status_code", 200))
        return jsonify(res), status_code
    finally:
        if tmp_audio_path and os.path.exists(tmp_audio_path):
            try:
                os.remove(tmp_audio_path)
            except OSError:
                pass
