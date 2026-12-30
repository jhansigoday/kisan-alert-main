"""Flask Blueprint for Multi-Turn Conversational Telugu/English Voice IVR (Twilio & Web Simulator)."""

from __future__ import annotations

import logging
import os
import tempfile
import time
import uuid

from flask import Blueprint, Response, jsonify, request
from twilio.twiml.voice_response import VoiceResponse

import asr
import conversational_ivr
import proactive_call
from twilio_security import require_twilio_signature

logger = logging.getLogger(__name__)

conv_ivr_bp = Blueprint("conv_ivr_routes", __name__)


def _public_base_url() -> str:
    configured = (os.environ.get("PUBLIC_BASE_URL") or os.environ.get("NGROK_PUBLIC_URL") or "").strip()
    if configured:
        return configured.rstrip("/")
    return request.host_url.rstrip("/")


def _twiml(xml_str: str) -> Response:
    return Response(xml_str, mimetype="text/xml")


def _say_or_play(node: VoiceResponse, text: str, audio_rel_url: str, lang: str) -> None:
    if audio_rel_url:
        full_url = audio_rel_url if audio_rel_url.startswith("http") else f"{_public_base_url()}{audio_rel_url}"
        node.play(full_url)
        return
    tw_lang = "te-IN" if lang == "te" else "en-IN"
    voice = "Polly.Aditi" if lang == "te" else "alice"
    try:
        node.say(text, voice=voice, language=tw_lang)
    except Exception:
        node.say(text, language=tw_lang)


def _append_record_prompt(resp: VoiceResponse, call_sid: str) -> None:
    base = _public_base_url()
    rec_url = f"{base}/api/conv-ivr/twilio/recording?session_sid={call_sid}"
    resp.record(
        max_length=15,
        timeout=4,
        play_beep=True,
        finish_on_key="#9",
        action=rec_url,
        method="POST",
    )


@conv_ivr_bp.route("/api/conv-ivr/twilio/voice", methods=["POST", "GET"])
@require_twilio_signature
def twilio_conv_voice():
    """Inbound Twilio voice webhook for multi-turn conversational Telugu/English helpline."""
    call_sid = request.values.get("CallSid") or request.args.get("session_sid") or f"CONV_{uuid.uuid4().hex[:10]}"
    from_phone = request.values.get("From") or request.args.get("phone") or ""
    pref_lang = request.args.get("lang") or "te"

    started = conversational_ivr.start_session(
        session_id=call_sid,
        phone=from_phone,
        preferred_language=pref_lang,
        simulated=False,
    )

    resp = VoiceResponse()
    _say_or_play(resp, started["text"], started.get("audio_url", ""), started.get("language", "te"))
    _append_record_prompt(resp, call_sid)
    return _twiml(str(resp))


@conv_ivr_bp.route("/api/conv-ivr/twilio/recording", methods=["POST"])
@require_twilio_signature
def twilio_conv_recording():
    """Download Twilio recording -> ASR -> conversational slot/RAG turn -> TTS playback."""
    call_sid = request.args.get("session_sid") or request.values.get("CallSid") or ""
    digits = str(request.values.get("Digits", "") or "").strip()
    recording_url = str(request.values.get("RecordingUrl", "") or "").strip()
    speech_result = str(request.values.get("SpeechResult", "") or "").strip()

    transcript = speech_result
    asr_lang = ""
    asr_conf = None
    stt_ms = 0.0
    tmp_path = ""

    try:
        if recording_url and not digits == "9":
            t0 = time.monotonic()
            tmp_path = proactive_call.download_twilio_recording(recording_url, timeout=8.0)
            asr_res = asr.transcribe_audio(tmp_path)
            stt_ms = round((time.monotonic() - t0) * 1000.0, 2)
            transcript = str(asr_res.get("transcript", "") or "").strip()
            asr_lang = str(asr_res.get("language", "") or "")
            asr_conf = asr_res.get("confidence")
    except Exception as exc:
        logger.warning("Conversational Twilio recording/ASR failed (%s): %s", call_sid, exc)
        transcript = ""
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass

    result = conversational_ivr.process_turn(
        session_id=call_sid,
        spoken_text=transcript,
        asr_language=asr_lang,
        asr_confidence=asr_conf,
        digits=digits,
        stt_ms=stt_ms,
    )

    resp = VoiceResponse()
    _say_or_play(resp, result["text"], result.get("audio_url", ""), result.get("language", "te"))
    if result.get("is_finished"):
        resp.hangup()
    else:
        _append_record_prompt(resp, call_sid)
    return _twiml(str(resp))


@conv_ivr_bp.route("/api/conv-ivr/web/start", methods=["POST"])
def web_conv_start():
    data = request.get_json(silent=True) or {}
    lat = data.get("lat")
    lon = data.get("lon")
    try:
        lat = float(lat) if lat not in (None, "") else None
        lon = float(lon) if lon not in (None, "") else None
    except (TypeError, ValueError):
        lat, lon = None, None

    started = conversational_ivr.start_session(
        session_id=data.get("session_sid") or data.get("session_id"),
        phone=str(data.get("phone") or "").strip(),
        lat=lat,
        lon=lon,
        preferred_language=str(data.get("language") or "te"),
        simulated=True,
    )
    return jsonify(started)


@conv_ivr_bp.route("/api/conv-ivr/web/turn", methods=["POST"])
def web_conv_turn():
    """Accept spoken audio upload (or text/digits) in simulator mode and return grounded reply + audio."""
    tmp_path = ""
    stt_ms = 0.0
    asr_lang = ""
    asr_conf = None

    if request.files and "audio" in request.files:
        session_sid = (request.form.get("session_sid") or request.form.get("session_id") or "").strip()
        lang_hint = (request.form.get("language") or "").strip()
        digits = (request.form.get("digit") or "").strip()
        fobj = request.files["audio"]
        suffix = os.path.splitext(fobj.filename or "voice.wav")[1] or ".wav"
        fd, tmp_path = tempfile.mkstemp(prefix="conv_sim_", suffix=suffix)
        os.close(fd)
        try:
            fobj.save(tmp_path)
            t0 = time.monotonic()
            asr_res = asr.transcribe_audio(tmp_path)
            stt_ms = round((time.monotonic() - t0) * 1000.0, 2)
            spoken_text = str(asr_res.get("transcript", "") or "").strip()
            asr_lang = str(asr_res.get("language", "") or lang_hint)
            asr_conf = asr_res.get("confidence")
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
    else:
        data = request.get_json(silent=True) or {}
        session_sid = str(data.get("session_sid") or data.get("session_id") or "").strip()
        spoken_text = str(data.get("text") or data.get("question_text") or "").strip()
        asr_lang = str(data.get("language") or "").strip()
        digits = str(data.get("digit") or data.get("Digits") or "").strip()

    if not session_sid:
        return jsonify({"error": "Missing 'session_sid'"}), 400

    result = conversational_ivr.process_turn(
        session_id=session_sid,
        spoken_text=spoken_text,
        asr_language=asr_lang,
        asr_confidence=asr_conf,
        digits=digits,
        stt_ms=stt_ms,
    )
    return jsonify(result)
