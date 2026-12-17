"""
proactive_call.py — Proactive weather-risk outbound call state machine,
Key 1/2/3/9 handlers, Key 2 AI Q&A (Record -> Twilio Auth download -> ASR -> RAG/LLM -> TTS),
3-day follow-up reply handling, and shared live/simulation call logging.
"""

from __future__ import annotations

import logging
import os
import re
import tempfile
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

import requests
from twilio.twiml.voice_response import Gather, VoiceResponse

import advisory
import asr
import sms_gateway
import storage
import tts

logger = logging.getLogger(__name__)

SESSION_TYPE = "proactive"
MAX_QA_TURNS = 3
KNOWN_CROPS = ("rice", "paddy", "tomato", "potato", "maize", "corn", "groundnut", "cotton", "chilli", "pepper")

_CROP_DISPLAY_TE = {
    "rice": "వరి",
    "paddy": "వరి",
    "tomato": "టొమాటో",
    "potato": "బంగాళాదుంప",
    "maize": "మొక్కజొన్న",
    "cotton": "పత్తి",
    "groundnut": "వేరుశనగ",
    "chilli": "మిరప",
}

_CROP_CONFIRM_KEYMAP = {
    "2": "Rice",
    "3": "Tomato",
    "4": "Cotton",
    "5": "Chilli",
}


def _twilio_lang_voice(lang: str) -> Tuple[str, str]:
    if lang == "te":
        return "te-IN", "Polly.Aditi"
    return "en-IN", "alice"


def _say_safe(node: Any, text: str, lang: str) -> None:
    _, voice = _twilio_lang_voice(lang)
    tw_lang = "en-IN" if lang != "te" else "te-IN"
    try:
        node.say(text, voice=voice, language=tw_lang)
    except Exception:
        node.say(text, language=tw_lang)


def _audio_data_url_safe(text: str, lang: str) -> str:
    try:
        return tts.synthesize_speech_data_url(text, lang)
    except Exception as exc:
        logger.debug("TTS data URL unavailable (%s); browser speech fallback will be used.", exc)
        return ""


def _build_opening_prompt(
    crop: str,
    disease_en: str,
    disease_te: str,
    risk_level: str,
    days: int,
    lang: str,
    simulated: bool = False,
) -> str:
    sim_tag_en = " [Simulation]" if simulated else ""
    sim_tag_te = " [సిమ్యులేషన్]" if simulated else ""
    risk_l = (risk_level or "High").lower()
    if lang == "te":
        crop_te = _CROP_DISPLAY_TE.get(crop.strip().lower(), crop)
        dis_lbl = disease_te or disease_en
        return (
            f"{crop_te} పంట అలర్ట్{sim_tag_te}. వచ్చే {days} రోజుల్లో మీ {crop_te} పంటకు "
            f"{dis_lbl} ({risk_level}) ముప్పు ఉంది. ఇది వాతావరణ పరిస్థితుల ఆధారంగా అంచనా మాత్రమే. "
            f"సలహా కోసం 1 నొక్కండి, ప్రశ్న అడగడానికి 2 నొక్కండి, SMS కోసం 3 నొక్కండి, "
            f"ఈ అలర్ట్లు ఆపడానికి 9 నొక్కండి."
        )
    return (
        f"Kisan Alert{sim_tag_en}. Your {crop} has {risk_l} {disease_en} risk in the next {days} days. "
        f"This is an estimate from weather conditions. "
        f"Press 1 for advice, 2 to ask a question, 3 for an SMS, 9 to stop these alerts."
    )


def _followup_menu_prompt(lang: str) -> str:
    if lang == "te":
        return "మరో ప్రశ్న అడగడానికి 2, SMS కోసం 3, అలర్ట్లు ఆపడానికి 9 నొక్కండి."
    return "Press 2 to ask another question, 3 for an SMS, or 9 to stop these alerts."


def start_proactive_session(
    phone: str,
    crop: str = "Rice",
    disease_en: str = "Rice Blast",
    disease_te: str = "వరి అగ్గి తెగులు",
    risk_level: str = "High",
    days: int = 7,
    lang: str = "en",
    advice_en: str = "",
    advice_te: str = "",
    source_reference: str = "",
    simulated: bool = True,
    call_sid: Optional[str] = None,
) -> Dict[str, Any]:
    """Create a proactive alert call session in SQLite and return the opening message."""
    farmer = storage.get_farmer(phone) if phone else None
    norm_phone = storage.normalize_phone(phone) if phone else ""
    chosen_lang = lang or (farmer.get("preferred_language") if farmer else "en") or "en"
    chosen_crop = crop or (farmer.get("crop_type") if farmer else "Rice") or "Rice"
    sid = call_sid or f"PRO_{uuid.uuid4().hex[:12]}"

    opening_text = _build_opening_prompt(
        crop=chosen_crop,
        disease_en=disease_en,
        disease_te=disease_te,
        risk_level=risk_level,
        days=days,
        lang=chosen_lang,
        simulated=simulated,
    )

    state = {
        "call_sid": sid,
        "phone": norm_phone,
        "crop": chosen_crop,
        "confirmed_crop": "",
        "disease_en": disease_en,
        "disease_te": disease_te,
        "risk_level": risk_level,
        "days": int(days),
        "language": chosen_lang,
        "advice_en": advice_en,
        "advice_te": advice_te,
        "source_reference": source_reference,
        "simulated": bool(simulated),
        "qa_count": 0,
        "prompt_attempts": 1,
        "awaiting_question": False,
        "awaiting_crop_confirm": False,
        "pending_question": "",
        "started_at": time.monotonic(),
    }
    storage.save_call_session(sid, state, session_type=SESSION_TYPE)

    storage.log_call(
        farmer=norm_phone or "simulator",
        call_type="proactive_alert",
        risk=risk_level,
        outcome="initiated_simulated" if simulated else "initiated_live",
        duration=0.0,
        language=chosen_lang,
        latency={},
        meta={
            "call_sid": sid,
            "crop": chosen_crop,
            "disease": disease_en,
            "disease_te": disease_te,
            "simulated": bool(simulated),
        },
        simulated=bool(simulated),
    )

    return {
        "session_sid": sid,
        "text": opening_text,
        "audio_url": _audio_data_url_safe(opening_text, chosen_lang) if simulated else "",
        "language": chosen_lang,
        "crop": chosen_crop,
        "disease": disease_en,
        "risk_level": risk_level,
        "simulated": bool(simulated),
        "is_finished": False,
        "awaiting_question": False,
        "awaiting_crop_confirm": False,
    }


def _short_2_to_3_sentences(text: str) -> str:
    clean = re.sub(r"\s+", " ", (text or "")).strip()
    if not clean:
        return ""
    parts = re.split(r"(?<=[.!?।])\s+", clean)
    if len(parts) <= 3:
        return clean
    return " ".join(parts[:3]).strip()


def _rag_advice_for_alert(session: Dict[str, Any]) -> Dict[str, Any]:
    lang = session.get("language", "en")
    crop = session.get("crop", "Rice")
    disease_en = session.get("disease_en", "crop disease")
    question = f"{crop} {disease_en} management treatment control precautions"

    res = advisory.generate_advisory(
        transcript=question,
        disease_label=disease_en,
        farmer_profile={"crop_type": crop},
        lang=lang,
    )
    rag_used = bool(res.get("rag_used"))
    citations = res.get("citations") or []
    adv_text = _short_2_to_3_sentences(res.get("advisory_text", ""))

    if not rag_used and session.get("advice_en"):
        rule_adv = session.get("advice_te") if lang == "te" else session.get("advice_en")
        rule_src = session.get("source_reference") or "ICAR/ANGRAU weather rule"
        no_rag_note = (
            "No verified knowledge-base PDF chunk matched; sharing weather-rule estimate."
            if lang != "te"
            else "నాలెడ్జ్ బేస్‌లో తగిన డాక్యుమెంట్ ఆధారం దొరకలేదు; వాతావరణ నియమ అంచనా ఇస్తున్నాము."
        )
        adv_text = f"{no_rag_note} {rule_adv} (Source: {rule_src}, estimate)."
        adv_text = advisory.enforce_pesticide_guardrails(
            adv_text,
            [{"text": rule_adv, "source": rule_src, "page": 1}],
            lang=lang,
        )["text"]

    return {
        "text": adv_text,
        "rag_used": rag_used,
        "citations": citations,
        "source_mode": res.get("source_mode", "no_reliable_source"),
    }


def _build_sms_body(session: Dict[str, Any], advice_snippet: str = "") -> str:
    crop = session.get("crop", "Crop")
    disease_en = session.get("disease_en", "Disease")
    disease_te = session.get("disease_te", disease_en)
    risk = session.get("risk_level", "High")
    days = session.get("days", 7)
    simulated = bool(session.get("simulated", False))
    sim_label = " [SIMULATED DEMO]" if simulated else ""
    adv = advice_snippet or (
        session.get("advice_te") if session.get("language") == "te" else session.get("advice_en")
    )
    if not adv:
        adv = "Monitor field closely and consult local Agriculture Officer / RSK before spraying."
    return (
        f"Kisan Alert{sim_label}: {crop} has {risk} {disease_en} ({disease_te}) risk over next {days} days "
        f"(weather estimate). Advice: {adv[:180]}. Reply 9 to STOP alerts."
    )


def _needs_crop_confirmation(question: str, session: Dict[str, Any]) -> bool:
    if session.get("confirmed_crop"):
        return False
    q_low = (question or "").lower()
    if any(c in q_low for c in KNOWN_CROPS):
        return False
    crop_dep_markers = ("spray", "dose", "medicine", "pesticide", "fungicide", "spot", "blight", "leaf", "pest", "మందు", "ఆకు", "తెగులు", "పిచికారీ")
    return any(m in q_low for m in crop_dep_markers)


def _empty_or_low_confidence(asr_res: Dict[str, Any]) -> bool:
    transcript = str(asr_res.get("transcript", "") or "").strip()
    if not transcript or len(transcript) < 3:
        return True
    low_markers = ("[Demo Fallback]", "[ASR Error")
    if any(transcript.startswith(m) for m in low_markers):
        return True
    conf = asr_res.get("confidence")
    if conf is not None:
        try:
            if float(conf) < 0.35:
                return True
        except (TypeError, ValueError):
            pass
    return False


def _run_question_pipeline(
    session: Dict[str, Any],
    question_text: str,
    stt_ms: float = 0.0,
) -> Tuple[str, Dict[str, float], Dict[str, Any]]:
    lang = session.get("language", "en")
    crop = session.get("confirmed_crop") or session.get("crop", "Rice")

    t_llm_0 = time.monotonic()
    adv_res = advisory.generate_advisory(
        transcript=question_text,
        disease_label=session.get("disease_en", ""),
        farmer_profile={"crop_type": crop},
        lang=lang,
    )
    llm_ms = round((time.monotonic() - t_llm_0) * 1000.0, 2)

    answer_short = _short_2_to_3_sentences(adv_res.get("advisory_text", ""))
    if not answer_short:
        answer_short = (
            "No reliable verified source was found for that question. Please consult your local agriculture officer."
            if lang != "te"
            else "ఈ ప్రశ్నకు ధృవీకరించిన ఆధారం దొరకలేదు. దయచేసి మీ స్థానిక వ్యవసాయ అధికారిని సంప్రదించండి."
        )

    t_tts_0 = time.monotonic()
    tts_url = ""
    if session.get("simulated", False):
        tts_url = _audio_data_url_safe(answer_short, lang)
    else:
        try:
            tts_url = tts.synthesize_speech(answer_short, lang)
        except Exception as exc:
            logger.warning("TTS synthesis failed during live Q&A: %s", exc)
    tts_ms = round((time.monotonic() - t_tts_0) * 1000.0, 2)

    latencies = {
        "stt_ms": round(float(stt_ms), 2),
        "llm_ms": llm_ms,
        "tts_ms": tts_ms,
    }
    session["qa_count"] = int(session.get("qa_count", 0)) + 1

    storage.log_query(
        farmer_phone=session.get("phone", ""),
        channel="proactive_voice_sim" if session.get("simulated") else "proactive_voice",
        question=question_text,
        answer_preview=answer_short,
        language=lang,
        sources=adv_res.get("citations") or [],
    )
    storage.log_call(
        farmer=session.get("phone") or "simulator",
        call_type="proactive_alert_qa",
        risk=session.get("risk_level", "High"),
        outcome="qa_answered" if adv_res.get("rag_used") else "qa_no_reliable_source",
        duration=round((stt_ms + llm_ms + tts_ms) / 1000.0, 2),
        language=lang,
        latency=latencies,
        meta={
            "call_sid": session.get("call_sid"),
            "crop": crop,
            "disease": session.get("disease_en"),
            "qa_turn": session["qa_count"],
            "citations": adv_res.get("citations") or [],
            "rag_used": bool(adv_res.get("rag_used")),
            "simulated": bool(session.get("simulated", False)),
        },
        simulated=bool(session.get("simulated", False)),
    )
    return answer_short, latencies, {"audio_url": tts_url, "citations": adv_res.get("citations") or []}


def download_twilio_recording(recording_url: str, timeout: float = 8.0) -> str:
    """Download Twilio recording audio using Basic Auth into a temporary file."""
    sid = os.environ.get("TWILIO_ACCOUNT_SID", "").strip()
    token = os.environ.get("TWILIO_AUTH_TOKEN", "").strip()
    auth = (sid, token) if (sid and token) else None
    target_url = recording_url if recording_url.endswith((".wav", ".mp3")) else f"{recording_url}.wav"
    resp = requests.get(target_url, auth=auth, timeout=timeout)
    resp.raise_for_status()
    fd, tmp_path = tempfile.mkstemp(suffix=".wav")
    with os.fdopen(fd, "wb") as f:
        f.write(resp.content)
    return tmp_path


def process_proactive_step(
    session_sid: str,
    digit: str = "",
    question_text: str = "",
    audio_path: str = "",
) -> Dict[str, Any]:
    """Process one keypad digit, timeout (''), or Key 2 question input for simulator/API."""
    session = storage.get_call_session(session_sid, session_type=SESSION_TYPE)
    if not session:
        return {"error": "Session not found", "is_finished": True, "status_code": 404}

    lang = session.get("language", "en")
    simulated = bool(session.get("simulated", False))
    phone = session.get("phone", "")
    crop = session.get("crop", "Rice")
    disease_en = session.get("disease_en", "Rice Blast")
    clean_digit = str(digit or "").strip()

    # Case A: awaiting crop confirmation via keypad before answering pending question
    if session.get("awaiting_crop_confirm") and clean_digit:
        if clean_digit == "1":
            session["confirmed_crop"] = session.get("crop", "Rice")
        elif clean_digit in _CROP_CONFIRM_KEYMAP:
            session["confirmed_crop"] = _CROP_CONFIRM_KEYMAP[clean_digit]
        else:
            session["confirmed_crop"] = session.get("crop", "Rice")
        session["awaiting_crop_confirm"] = False
        pending_q = session.pop("pending_question", "") or question_text
        answer_text, latencies, extra = _run_question_pipeline(session, pending_q, stt_ms=0.0)
        storage.save_call_session(session_sid, session, session_type=SESSION_TYPE)
        combined = f"{answer_text} {_followup_menu_prompt(lang)}"
        return {
            "session_sid": session_sid,
            "text": combined,
            "audio_url": extra.get("audio_url") or (_audio_data_url_safe(combined, lang) if simulated else ""),
            "latency": latencies,
            "citations": extra.get("citations", []),
            "simulated": simulated,
            "is_finished": False,
            "awaiting_question": False,
            "awaiting_crop_confirm": False,
        }

    # Case B: Key 2 audio or text question submission
    if audio_path or (question_text and session.get("awaiting_question")):
        stt_ms = 0.0
        transcript = str(question_text or "").strip()
        if audio_path:
            t0 = time.monotonic()
            asr_res = asr.transcribe_audio(audio_path)
            stt_ms = round((time.monotonic() - t0) * 1000.0, 2)
            if _empty_or_low_confidence(asr_res):
                session["awaiting_question"] = False
                storage.save_call_session(session_sid, session, session_type=SESSION_TYPE)
                storage.log_call(
                    farmer=phone or "simulator",
                    call_type="proactive_alert_qa",
                    risk=session.get("risk_level", "High"),
                    outcome="asr_empty_or_low_confidence",
                    language=lang,
                    latency={"stt_ms": stt_ms, "llm_ms": 0.0, "tts_ms": 0.0},
                    meta={"call_sid": session_sid, "crop": crop, "disease": disease_en, "simulated": simulated},
                    simulated=simulated,
                )
                msg = (
                    "I could not hear your question clearly. Press 1 for advice, 3 for an SMS summary, or 9 to stop alerts."
                    if lang != "te"
                    else "మీ ప్రశ్న స్పష్టంగా వినిపించలేదు. సలహా కోసం 1, SMS కోసం 3, అలర్ట్లు ఆపడానికి 9 నొక్కండి."
                )
                return {
                    "session_sid": session_sid,
                    "text": msg,
                    "audio_url": _audio_data_url_safe(msg, lang) if simulated else "",
                    "latency": {"stt_ms": stt_ms, "llm_ms": 0.0, "tts_ms": 0.0},
                    "asr_failed": True,
                    "simulated": simulated,
                    "is_finished": False,
                    "awaiting_question": False,
                }
            transcript = str(asr_res.get("transcript", "")).strip()
        elif len(transcript) < 3:
            session["awaiting_question"] = False
            storage.save_call_session(session_sid, session, session_type=SESSION_TYPE)
            msg = (
                "Question was too short. Press 1 for advice, 3 for an SMS summary, or 9 to stop alerts."
                if lang != "te"
                else "ప్రశ్న స్పష్టంగా లేదు. సలహా కోసం 1, SMS కోసం 3, అలర్ట్లు ఆపడానికి 9 నొక్కండి."
            )
            return {
                "session_sid": session_sid,
                "text": msg,
                "audio_url": _audio_data_url_safe(msg, lang) if simulated else "",
                "simulated": simulated,
                "is_finished": False,
                "awaiting_question": False,
            }

        session["awaiting_question"] = False
        if _needs_crop_confirmation(transcript, session):
            session["awaiting_crop_confirm"] = True
            session["pending_question"] = transcript
            storage.save_call_session(session_sid, session, session_type=SESSION_TYPE)
            prompt = (
                f"Which crop is your question about? Press 1 for {crop}, 2 for Rice, 3 for Tomato, 4 for Cotton, or 5 for Chilli."
                if lang != "te"
                else f"మీ ప్రశ్న ఏ పంట గురించి? {crop} కోసం 1, వరి కోసం 2, టొమాటో కోసం 3, పత్తి కోసం 4, మిరప కోసం 5 నొక్కండి."
            )
            return {
                "session_sid": session_sid,
                "text": prompt,
                "audio_url": _audio_data_url_safe(prompt, lang) if simulated else "",
                "simulated": simulated,
                "is_finished": False,
                "awaiting_question": False,
                "awaiting_crop_confirm": True,
            }

        answer_text, latencies, extra = _run_question_pipeline(session, transcript, stt_ms=stt_ms)
        storage.save_call_session(session_sid, session, session_type=SESSION_TYPE)
        combined = f"{answer_text} {_followup_menu_prompt(lang)}"
        return {
            "session_sid": session_sid,
            "text": combined,
            "audio_url": extra.get("audio_url") or (_audio_data_url_safe(combined, lang) if simulated else ""),
            "latency": latencies,
            "citations": extra.get("citations", []),
            "qa_count": session["qa_count"],
            "simulated": simulated,
            "is_finished": False,
            "awaiting_question": False,
        }

    # Case C: Empty digit -> repeat once, then end politely
    if not clean_digit:
        attempts = int(session.get("prompt_attempts", 1))
        if attempts < 2:
            session["prompt_attempts"] = attempts + 1
            storage.save_call_session(session_sid, session, session_type=SESSION_TYPE)
            repeat_msg = _build_opening_prompt(
                crop=crop,
                disease_en=disease_en,
                disease_te=session.get("disease_te", disease_en),
                risk_level=session.get("risk_level", "High"),
                days=int(session.get("days", 7)),
                lang=lang,
                simulated=simulated,
            )
            return {
                "session_sid": session_sid,
                "text": repeat_msg,
                "audio_url": _audio_data_url_safe(repeat_msg, lang) if simulated else "",
                "simulated": simulated,
                "is_finished": False,
            }
        storage.log_call(
            farmer=phone or "simulator",
            call_type="proactive_alert",
            risk=session.get("risk_level", "High"),
            outcome="no_input_timeout",
            duration=round(time.monotonic() - float(session.get("started_at", time.monotonic())), 2),
            language=lang,
            meta={"call_sid": session_sid, "crop": crop, "disease": disease_en, "simulated": simulated},
            simulated=simulated,
        )
        storage.delete_call_session(session_sid, session_type=SESSION_TYPE)
        bye_msg = (
            "No input received. Thank you for using Kisan Alert. Take care of your field."
            if lang != "te"
            else "ఎటువంటి సమాధానం రాలేదు. కిసాన్ అలర్ట్ ఉపయోగించినందుకు ధన్యవాదాలు."
        )
        return {
            "session_sid": session_sid,
            "text": bye_msg,
            "audio_url": _audio_data_url_safe(bye_msg, lang) if simulated else "",
            "simulated": simulated,
            "is_finished": True,
        }

    # Key 1: Speak grounded RAG advice
    if clean_digit == "1":
        adv_info = _rag_advice_for_alert(session)
        reply = f"{adv_info['text']} {_followup_menu_prompt(lang)}"
        storage.log_call(
            farmer=phone or "simulator",
            call_type="proactive_alert",
            risk=session.get("risk_level", "High"),
            outcome="advice_key1",
            language=lang,
            meta={
                "call_sid": session_sid,
                "crop": crop,
                "disease": disease_en,
                "rag_used": adv_info["rag_used"],
                "citations": adv_info["citations"],
                "simulated": simulated,
            },
            simulated=simulated,
        )
        storage.save_call_session(session_sid, session, session_type=SESSION_TYPE)
        return {
            "session_sid": session_sid,
            "text": reply,
            "audio_url": _audio_data_url_safe(reply, lang) if simulated else "",
            "citations": adv_info["citations"],
            "rag_used": adv_info["rag_used"],
            "simulated": simulated,
            "is_finished": False,
        }

    # Key 2: Ask AI question (max 3 per call)
    if clean_digit == "2":
        if int(session.get("qa_count", 0)) >= MAX_QA_TURNS:
            limit_msg = (
                "You have reached the limit of 3 questions for this call. Press 1 for advice, 3 for SMS, or 9 to stop alerts."
                if lang != "te"
                else "ఈ కాల్‌లో గరిష్టంగా 3 ప్రశ్నలు పూర్తయ్యాయి. సలహా కోసం 1, SMS కోసం 3, అలర్ట్లు ఆపడానికి 9 నొక్కండి."
            )
            return {
                "session_sid": session_sid,
                "text": limit_msg,
                "audio_url": _audio_data_url_safe(limit_msg, lang) if simulated else "",
                "simulated": simulated,
                "is_finished": False,
                "awaiting_question": False,
            }
        session["awaiting_question"] = True
        storage.save_call_session(session_sid, session, session_type=SESSION_TYPE)
        prompt_q = (
            "Please wait one moment. Type your farming question or upload an audio clip below."
            if (lang != "te" and simulated)
            else (
                "దయచేసి ఒక్క క్షణం ఆగండి. కింద మీ వ్యవసాయ ప్రశ్నను టైప్ చేయండి లేదా ఆడియో అప్‌లోడ్ చేయండి."
                if simulated
                else (
                    "Please ask your farming question after the beep, then press pound."
                    if lang != "te"
                    else "బీప్ తర్వాత మీ వ్యవసాయ ప్రశ్నను అడగండి, తర్వాత హాష్ నొక్కండి."
                )
            )
        )
        return {
            "session_sid": session_sid,
            "text": prompt_q,
            "audio_url": _audio_data_url_safe(prompt_q, lang) if simulated else "",
            "simulated": simulated,
            "is_finished": False,
            "awaiting_question": True,
        }

    # Key 3: Send SMS summary
    if clean_digit == "3":
        adv_info = _rag_advice_for_alert(session)
        sms_body = _build_sms_body(session, advice_snippet=adv_info["text"])
        sms_res = sms_gateway.send_sms(phone, sms_body) if phone else {"status": "demo_skipped", "to": "simulator", "body": sms_body}
        storage.log_call(
            farmer=phone or "simulator",
            call_type="proactive_alert",
            risk=session.get("risk_level", "High"),
            outcome="sms_sent_key3",
            language=lang,
            meta={
                "call_sid": session_sid,
                "crop": crop,
                "disease": disease_en,
                "sms_status": sms_res.get("status"),
                "simulated": simulated,
            },
            simulated=simulated,
        )
        reply = (
            f"An SMS alert with estimated advice has been sent to {phone or 'your registered phone'}. "
            f"{_followup_menu_prompt(lang)}"
            if lang != "te"
            else f"మీ ఫోన్‌కు ({phone or 'నమోదైన నంబర్'}) అంచనా సలహా SMS పంపబడింది. {_followup_menu_prompt(lang)}"
        )
        return {
            "session_sid": session_sid,
            "text": reply,
            "audio_url": _audio_data_url_safe(reply, lang) if simulated else "",
            "sms_result": sms_res,
            "simulated": simulated,
            "is_finished": False,
        }

    # Key 9: Immediate opt-out
    if clean_digit == "9":
        if phone:
            storage.upsert_farmer(phone, {"opt_in": False})
        storage.log_call(
            farmer=phone or "simulator",
            call_type="proactive_alert",
            risk=session.get("risk_level", "High"),
            outcome="opt_out_key9",
            duration=round(time.monotonic() - float(session.get("started_at", time.monotonic())), 2),
            language=lang,
            meta={"call_sid": session_sid, "crop": crop, "disease": disease_en, "opt_in": False, "simulated": simulated},
            simulated=simulated,
        )
        storage.delete_call_session(session_sid, session_type=SESSION_TYPE)
        bye = (
            "You have opted out. Proactive disease risk alerts are now stopped. You can re-enable them in your profile anytime."
            if lang != "te"
            else "మీ అలర్ట్లు వెంటనే నిలిపివేయబడ్డాయి. మీ ప్రొఫైల్‌లో ఎప్పుడైనా మళ్లీ ప్రారంభించవచ్చు."
        )
        return {
            "session_sid": session_sid,
            "text": bye,
            "audio_url": _audio_data_url_safe(bye, lang) if simulated else "",
            "opted_out": True,
            "simulated": simulated,
            "is_finished": True,
        }

    invalid = (
        "Invalid choice. Press 1 for advice, 2 to ask a question, 3 for SMS, or 9 to stop alerts."
        if lang != "te"
        else "తప్పు ఎంపిక. సలహాకు 1, ప్రశ్నకు 2, SMSకు 3, అలర్ట్లు ఆపడానికి 9 నొక్కండి."
    )
    return {
        "session_sid": session_sid,
        "text": invalid,
        "audio_url": _audio_data_url_safe(invalid, lang) if simulated else "",
        "simulated": simulated,
        "is_finished": False,
    }


def build_twilio_gather_twiml(
    session_sid: str,
    prompt_text: str,
    lang: str,
    action_url: str,
    timeout_url: str,
) -> str:
    """Return TwiML containing a <Gather numDigits=1> and a timeout fallback redirect."""
    resp = VoiceResponse()
    gather = Gather(num_digits=1, action=action_url, method="POST", timeout=7)
    _say_safe(gather, prompt_text, lang)
    resp.append(gather)
    resp.redirect(timeout_url, method="POST")
    return str(resp)


def parse_followup_reply_text(body: str) -> Optional[bool]:
    """Parse farmer SMS/keypad reply ('1'/'yes' -> True, '2'/'no' -> False)."""
    cleaned = str(body or "").strip().lower()
    if cleaned in ("1", "yes", "y", "improved", "better", "అవును"):
        return True
    if cleaned in ("2", "no", "n", "not improved", "worse", "లేదు"):
        return False
    if cleaned.startswith("1"):
        return True
    if cleaned.startswith("2"):
        return False
    return None
