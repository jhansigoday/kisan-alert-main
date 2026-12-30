"""
conversational_ivr.py — Multi-turn Telugu & English conversational speech IVR engine.

Supports:
  1. Twilio recording-based voice loops (Record -> download -> ASR -> RAG/Rule -> TTS -> Play/Say)
  2. Web simulator multi-turn voice/audio/text conversations (/api/conv-ivr/web/*)

Design safeguards:
  - Extracts farmer details (crop, district/location, soil, water, land size, problem) from natural speech
    and asks ONLY for missing details.
  - Explicit retry prompts when speech is empty, unclear, or low-confidence (never guesses).
  - Grounded advice via advisory.generate_advisory (RAG) -> bilingual symptom triage rules ->
    honest "no reliable source" fallback (never invents pesticide doses).
  - Persists session state and call/query logs in SQLite via storage.py.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from dotenv import load_dotenv
from groq import Groq

import advisory
import chat_symptom_rules
import sms_gateway
import storage
import tts
from farmer_profile import create_or_update_profile, get_profile

load_dotenv()

logger = logging.getLogger(__name__)

SESSION_TYPE = "conv_ivr"
MAX_UNCLEAR_RETRIES = 2

_groq_key = os.environ.get("GROQ_API_KEY", "").strip()
_client = Groq(api_key=_groq_key) if _groq_key else None

_CROP_DISPLAY_TE = {
    "Rice": "వరి",
    "Wheat": "గోధుమ",
    "Maize": "మొక్కజొన్న",
    "Groundnut": "వేరుశనగ",
    "Cotton": "పత్తి",
    "Tomato": "టొమాటో",
    "Potato": "బంగాళదుంప",
    "Chilli": "మిరప",
    "Chickpea": "శనగలు",
    "Mustard": "ఆవాలు",
    "Grape": "ద్రాక్ష",
    "Apple": "ఆపిల్",
}

_CROP_PATTERNS: List[Tuple[str, Tuple[str, ...]]] = [
    ("Rice", ("rice", "paddy", "dhan", "vari", "వరి", "ధాన్యం")),
    ("Chilli", ("chilli", "chili", "pepper", "mirapa", "mirchi", "మిరప", "మిర్చి")),
    ("Cotton", ("cotton", "patti", "పత్తి")),
    ("Maize", ("maize", "corn", "mokajonna", "మొక్కజొన్న")),
    ("Groundnut", ("groundnut", "peanut", "verusanaga", "వేరుశనగ", "శనగకాయ")),
    ("Tomato", ("tomato", "tamata", "టొమాటో", "టమాటా")),
    ("Potato", ("potato", "bangaladumpa", "బంగాళదుంప", "ఆలూ")),
    ("Wheat", ("wheat", "godhuma", "గోధుమ")),
    ("Chickpea", ("chickpea", "bengal gram", "sanagalu", "శనగలు")),
    ("Mustard", ("mustard", "avalu", "ఆవాలు")),
    ("Grape", ("grape", "grapes", "draksha", "ద్రాక్ష")),
]

_DISTRICT_PATTERNS: List[Tuple[str, Tuple[str, ...]]] = [
    ("Visakhapatnam", ("visakhapatnam", "vizag", "విశాఖపట్నం", "విశాఖ")),
    ("Anakapalli", ("anakapalli", "అనకాపల్లి")),
    ("Vizianagaram", ("vizianagaram", "విజయనగరం")),
    ("Srikakulam", ("srikakulam", "శ్రీకాకుళం")),
    ("Guntur", ("guntur", "గుంటూరు")),
    ("Krishna", ("krishna", "vijayawada", "కృష్ణా", "విజయవాడ")),
    ("Nellore", ("nellore", "నెల్లూరు")),
    ("Kurnool", ("kurnool", "కర్నూలు")),
    ("Anantapur", ("anantapur", "అనంతపురం")),
    ("Chittoor", ("chittoor", "tirupati", "చిత్తూరు", "తిరుపతి")),
    ("Prakasam", ("prakasam", "ongole", "ప్రకాశం", "ఒంగోలు")),
    ("East Godavari", ("east godavari", "rajahmundry", "తూర్పు గోదావరి", "రాజమండ్రి")),
    ("West Godavari", ("west godavari", "eluru", "పశ్చిమ గోదావరి", "ఏలూరు")),
    ("Kakinada", ("kakinada", "కాకినాడ")),
    ("Kadapa", ("kadapa", "కడప")),
    ("Hyderabad", ("hyderabad", "హైదరాబాద్")),
    ("Warangal", ("warangal", "వరంగల్")),
    ("Nizamabad", ("nizamabad", "నిజామాబాద్")),
    ("Karimnagar", ("karimnagar", "కరీంనగర్")),
    ("Khammam", ("khammam", "ఖమ్మం")),
    ("Nalgonda", ("nalgonda", "నల్గొండ")),
]

_SOIL_PATTERNS: List[Tuple[str, Tuple[str, ...]]] = [
    ("Black", ("black soil", "regur", "nalla", "నల్ల రేగడి", "నల్ల నేల")),
    ("Red", ("red soil", "erra", "ఎర్ర నేల", "ఎర్ర మట్టి")),
    ("Alluvial", ("alluvial", "ondru", "ఒండ్రు")),
    ("Sandy", ("sandy", "isuka", "ఇసుక")),
    ("Laterite", ("laterite", "గరప")),
]

_WATER_PATTERNS: List[Tuple[str, Tuple[str, ...]]] = [
    ("High", ("high water", "canal", "flood", "plenty", "కలువ", "కాలువ", "ఎక్కువ నీరు", "సమృద్ధి")),
    ("Medium", ("medium water", "borewell", "bore", "drip", "బోరు", "మధ్యస్థ")),
    ("Low", ("low water", "rain-fed", "rainfed", "scarcity", "dry", "వర్షాధారం", "తక్కువ నీరు")),
]

_TELUGU_ROMAN_MARKERS = (
    "namaste", "namaskaram", "cheppandi", "cheppu", "nenu", "ma ", "maa ",
    "vari", "mirapa", "patti", "mokajonna", "verusanaga", "akulu", "tegulu",
    "purugulu", "mudutha", "muduta", "pasupu", "nalla", "erra", "ekaram",
    "ekaralu", "mandi", "dharalu", "varsham", "neeru",
)

_GOODBYE_MARKERS = (
    "bye", "goodbye", "thank you", "thanks", "hang up", "stop call", "end call",
    "ధన్యవాదాలు", "చాలు", "ఆపండి", "వెళ్తున్నా", "బై",
)

_MANDI_MARKERS = ("price", "mandi", "rate", "market", "sell", "ధర", "ధరలు", "మార్కెట్", "మండి")
_WEATHER_MARKERS = ("weather", "rain", "forecast", "temperature", "hot", "వర్షం", "వాతావరణం", "ఎండ")
_PROBLEM_MARKERS = (
    "curl", "curling", "curled", "yellow", "spot", "spots", "blight", "wilt", "wilting",
    "powder", "mildew", "pest", "insect", "worm", "aphid", "thrips", "mite", "whitefly",
    "disease", "rot", "drying", "dead", "problem", "issue", "damage", "sick",
    "ముడత", "ముడుచుకు", "పసుపు", "మచ్చ", "మచ్చలు", "తెగులు", "పురుగు", "వడలి",
    "బూడిద", "సమస్య", "రోగం", "కుళ్లి", "నష్టం",
)


def _crop_label(crop: str, lang: str) -> str:
    if lang == "te":
        return _CROP_DISPLAY_TE.get(crop, crop)
    return crop


def _detect_language(text: str, asr_lang: str = "", current_lang: str = "en") -> str:
    cleaned = str(text or "").strip()
    if re.search(r"[\u0C00-\u0C7F]", cleaned):
        return "te"
    low = f" {cleaned.lower()} "
    if any(tok in low for tok in _TELUGU_ROMAN_MARKERS):
        return "te"
    if str(asr_lang or "").strip().lower().startswith("te"):
        return "te"
    if current_lang in ("en", "te"):
        return current_lang
    return "en"


def _is_unclear_speech(text: str, confidence: Optional[float] = None) -> bool:
    t = str(text or "").strip()
    if len(t) < 3:
        return True
    if any(t.startswith(prefix) for prefix in ("[Demo Fallback]", "[ASR Error")):
        return True
    if not re.search(r"[A-Za-z\u0C00-\u0C7F0-9]", t):
        return True
    if confidence is not None:
        try:
            if float(confidence) < 0.30:
                return True
        except (TypeError, ValueError):
            pass
    return False


def _extract_slots_rule_based(text: str) -> Dict[str, str]:
    low = str(text or "").lower()
    extracted: Dict[str, str] = {}

    for canonical, kws in _CROP_PATTERNS:
        if any(k in low for k in kws):
            extracted["crop_type"] = canonical
            break

    for canonical, kws in _DISTRICT_PATTERNS:
        if any(k in low for k in kws):
            extracted["location"] = f"{canonical}, Andhra Pradesh" if canonical not in ("Hyderabad", "Warangal", "Nizamabad", "Karimnagar", "Khammam", "Nalgonda") else f"{canonical}, Telangana"
            extracted["district"] = canonical
            break

    for canonical, kws in _SOIL_PATTERNS:
        if any(k in low for k in kws):
            extracted["soil_type"] = canonical
            break

    for canonical, kws in _WATER_PATTERNS:
        if any(k in low for k in kws):
            extracted["water_availability"] = canonical
            break

    acre_match = re.search(r"(\d+(?:\.\d+)?)\s*(?:acre|acres|ac|ఎకర|ఎకరాలు|ఎకరం)", low)
    if acre_match:
        extracted["land_size"] = f"{acre_match.group(1)} acres"

    if any(k in low for k in _PROBLEM_MARKERS) or len(low.split()) >= 4:
        # Capture problem if symptom keywords appear OR user asked a descriptive question alongside crop
        if any(k in low for k in _PROBLEM_MARKERS):
            extracted["problem"] = str(text).strip()

    return extracted


def _extract_slots_with_llm(text: str) -> Dict[str, str]:
    """Best-effort Groq extraction for free-form Telugu/English farmer speech (merged with rule extraction)."""
    if not _client or len(str(text or "").strip()) < 4:
        return {}
    prompt = (
        "Extract agricultural slots from the farmer's utterance as strict JSON keys only: "
        "crop_type, district, soil_type, water_availability, land_size, problem. "
        "Normalize crop_type in English (Rice, Chilli, Cotton, Maize, Groundnut, Tomato, Potato, Wheat, Chickpea, Mustard) if mentioned, "
        "otherwise empty string. Keep 'problem' concise. Return JSON only."
    )
    try:
        resp = _client.chat.completions.create(
            model="llama-3.1-8b-instant",
            messages=[
                {"role": "system", "content": prompt},
                {"role": "user", "content": text},
            ],
            max_tokens=160,
            temperature=0.0,
            timeout=5.0,
        )
        raw = (resp.choices[0].message.content or "").strip()
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        if not m:
            return {}
        data = json.loads(m.group(0))
        out: Dict[str, str] = {}
        for k in ("crop_type", "district", "soil_type", "water_availability", "land_size", "problem"):
            v = str(data.get(k) or "").strip()
            if v and v.lower() not in ("none", "unknown", "null", "n/a"):
                out[k] = v
        if out.get("district") and not out.get("location"):
            out["location"] = out["district"]
        return out
    except Exception as exc:
        logger.debug("LLM slot extraction skipped/failed: %s", exc)
        return {}


def _shorten_spoken(text: str, max_sentences: int = 3) -> str:
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    clean = clean.replace("**", "").replace("##", "").replace("[Source:", "Source:")
    parts = [p.strip() for p in re.split(r"(?<=[.!?।])\s+", clean) if p.strip()]
    if len(parts) <= max_sentences:
        return clean
    return " ".join(parts[:max_sentences])


def _audio_payload(text: str, lang: str, for_twilio: bool = False) -> str:
    try:
        if for_twilio:
            return tts.synthesize_speech(text, lang)
        return tts.synthesize_speech_data_url(text, lang)
    except Exception as exc:
        logger.debug("TTS generation skipped (%s); browser/Twilio Say fallback will speak.", exc)
        return ""


def _build_welcome_prompt(lang: str, known_name: str = "", known_crop: str = "") -> str:
    if lang == "te":
        greet = f"నమస్కారం {known_name}." if known_name else "నమస్కారం, కిసాన్ అలర్ట్ AI వాయిస్ సహాయకికి స్వాగతం."
        if known_crop:
            return (
                f"{greet} మీ నమోదైన పంట {_crop_label(known_crop, 'te')}. "
                f"మీ పంటలో ఉన్న సమస్య, ప్రాంతం లేదా సందేహం గురించి సహజంగా మాట్లాడండి."
            )
        return (
            f"{greet} మీరు పండిస్తున్న పంట, మీ జిల్లా పేరు మరియు పొలంలో ఉన్న సమస్య గురించి మాట్లాడండి. "
            f"(English కోసం 'Hello' అని చెప్పండి లేదా 1 నొక్కండి)."
        )
    greet = f"Hello {known_name}, welcome back to Kisan Alert AI Voice Helpline." if known_name else "Welcome to Kisan Alert AI Voice Helpline."
    if known_crop:
        return (
            f"{greet} I see your crop is {known_crop}. Please speak naturally about your field issue, weather, or mandi question — "
            f"or speak in Telugu anytime."
        )
    return (
        f"{greet} Please tell me your crop, district, and the farming issue or question you have. "
        f"You can speak in Telugu or English, or press 2 for Telugu prompts."
    )


def start_session(
    session_id: Optional[str] = None,
    phone: str = "",
    lat: Optional[float] = None,
    lon: Optional[float] = None,
    preferred_language: str = "te",
    simulated: bool = True,
) -> Dict[str, Any]:
    sid = session_id or f"CONV_{uuid.uuid4().hex[:10]}"
    existing = get_profile(phone) if phone else None

    lang = "te" if str(preferred_language or "").lower().startswith("te") else "en"
    if existing and existing.get("preferred_language") in ("en", "te"):
        lang = existing["preferred_language"]

    answers: Dict[str, Any] = {}
    if existing:
        for k in ("crop_type", "location", "district", "soil_type", "water_availability"):
            if existing.get(k):
                answers[k] = str(existing[k])
        if existing.get("land_size_acres"):
            answers["land_size"] = f"{existing['land_size_acres']} acres"
        lat = lat if lat is not None else existing.get("latitude")
        lon = lon if lon is not None else existing.get("longitude")

    welcome_text = _build_welcome_prompt(
        lang=lang,
        known_name=(existing or {}).get("name", ""),
        known_crop=answers.get("crop_type", ""),
    )

    session: Dict[str, Any] = {
        "session_sid": sid,
        "session_type": SESSION_TYPE,
        "phone": storage.normalize_phone(phone) if phone else "",
        "language": lang,
        "latitude": lat,
        "longitude": lon,
        "answers": answers,
        "turn_count": 0,
        "unclear_count": 0,
        "history": [],
        "simulated": bool(simulated),
        "outcome": "in_progress",
    }
    storage.save_call_session(sid, session, session_type=SESSION_TYPE)

    return {
        "session_sid": sid,
        "session_id": sid,
        "mode": "conversational_ai",
        "language": lang,
        "text": welcome_text,
        "audio_url": _audio_payload(welcome_text, lang, for_twilio=not simulated),
        "profile": answers,
        "unclear_count": 0,
        "is_finished": False,
    }


def _save_extracted_profile(session: Dict[str, Any]) -> None:
    phone = session.get("phone")
    if not phone:
        return
    answers = session.get("answers") or {}
    payload: Dict[str, Any] = {
        "phone": phone,
        "preferred_language": session.get("language", "en"),
    }
    if answers.get("crop_type"):
        payload["crop_type"] = answers["crop_type"]
    if answers.get("location"):
        payload["location"] = answers["location"]
    if answers.get("district"):
        payload["district"] = answers["district"]
    if answers.get("soil_type"):
        payload["soil_type"] = answers["soil_type"]
    if answers.get("water_availability"):
        payload["water_availability"] = answers["water_availability"]
    if session.get("latitude") is not None:
        payload["latitude"] = session["latitude"]
    if session.get("longitude") is not None:
        payload["longitude"] = session["longitude"]
    if answers.get("land_size"):
        m = re.search(r"(\d+(?:\.\d+)?)", str(answers["land_size"]))
        if m:
            payload["land_size_acres"] = float(m.group(1))
    try:
        create_or_update_profile(phone, payload)
    except Exception as exc:
        logger.warning("Failed to save conversational IVR profile for %s: %s", phone, exc)


def _generate_grounded_spoken_reply(
    session: Dict[str, Any],
    spoken_text: str,
) -> Tuple[str, List[Dict[str, Any]], str]:
    lang = session.get("language", "en")
    answers = session.get("answers") or {}
    crop = answers.get("crop_type", "")
    problem = answers.get("problem") or spoken_text
    low_q = str(spoken_text or "").lower()

    # Check if specifically asking about weather or mandi price
    if any(k in low_q for k in _MANDI_MARKERS) and crop:
        try:
            from market_price import get_market_price
            mres = get_market_price(
                crop=crop,
                location=answers.get("location", ""),
                district=answers.get("district", ""),
            )
            if mres.get("available") and mres.get("modal_price"):
                top_mkt = (mres.get("nearest_markets") or [{}])[0].get("market", "local mandi")
                tag = " (DEMO data)" if mres.get("is_demo") else ""
                txt = (
                    f"{_crop_label(crop, 'te')} తాజా అధికారిక ధర క్వింటాలుకు సుమారు ₹{int(mres['modal_price'])} ({top_mkt}){tag}. మరింత వివరానికి మండి పేజీ చూడండి."
                    if lang == "te" else
                    f"Latest official modal price for {crop} is around ₹{int(mres['modal_price'])} per quintal at {top_mkt}{tag}."
                )
                return txt, [{"source": mres.get("source", "AGMARKNET"), "page": "live"}], "mandi_live"
            txt = (
                f"{_crop_label(crop, 'te')} కోసం ప్రస్తుత అధికారిక మండి ధరలు అందుబాటులో లేవు."
                if lang == "te" else
                f"Official mandi prices for {crop} are temporarily unavailable right now."
            )
            return txt, [], "mandi_unavailable"
        except Exception as exc:
            logger.warning("Conversational IVR mandi lookup failed: %s", exc)

    if any(k in low_q for k in _WEATHER_MARKERS):
        lat = session.get("latitude")
        lon = session.get("longitude")
        if lat is not None and lon is not None:
            try:
                from weather_alert import get_weather_alert
                w = get_weather_alert(float(lat), float(lon), lang)
                curr = w.get("weather") or {}
                if curr and not w.get("unavailable"):
                    txt = (
                        f"ప్రస్తుత ఉష్ణోగ్రత {curr.get('temp_c')} డిగ్రీలు, తేమ {curr.get('humidity')}%, వర్ష సూచన {curr.get('rain_prob')}%. పొలంలో పరిస్థితులను బట్టి నీటి తడులు ఇవ్వండి."
                        if lang == "te" else
                        f"Current weather at your farm is {curr.get('temp_c')}°C with {curr.get('humidity')}% humidity and {curr.get('rain_prob')}% rain probability."
                    )
                    return txt, [{"source": "Open-Meteo", "page": "forecast"}], "weather_live"
            except Exception as exc:
                logger.warning("Conversational IVR weather lookup failed: %s", exc)

    # Primary agricultural Q&A: grounded RAG first
    query = " ".join(p for p in [crop, problem, answers.get("location", ""), answers.get("soil_type", "")] if p).strip()
    adv_res = advisory.generate_advisory(
        transcript=query,
        disease_label="",
        farmer_profile={
            "crop_type": crop,
            "location": answers.get("location", ""),
            "soil_type": answers.get("soil_type", ""),
            "water_availability": answers.get("water_availability", ""),
        },
        lang=lang,
        allow_kb_fallback=False,
    )

    if adv_res.get("rag_used") and adv_res.get("advisory_text"):
        reply = _shorten_spoken(adv_res["advisory_text"], max_sentences=3)
        return reply, adv_res.get("citations") or [], "rag_grounded"

    # Secondary check: specific bilingual symptom triage rules (no fabricated doses)
    sym_match = chat_symptom_rules.match_symptom_rule(problem, lang=lang, crop=crop)
    if sym_match:
        reply = _shorten_spoken(sym_match["text"], max_sentences=3)
        return reply, [{"source": sym_match.get("source_note", "Symptom Triage Rule"), "page": "triage"}], "symptom_rule_triage"

    # Honest admission when neither indexed PDFs nor symptom rules cover the query
    no_src = (
        "క్షమించండి, ఈ ప్రశ్నకు మా సూచిక చేసిన వ్యవసాయ పత్రాలలో ఖచ్చితమైన ఆధారం దొరకలేదు. దయచేసి మీ సమీప రైతు సేవా కేంద్రం (RSK) వ్యవసాయ అధికారిని సంప్రదించండి."
        if lang == "te" else
        "I could not find a verified source in our indexed agricultural documents for this exact issue. Please consult your local Rythu Seva Kendra (RSK) agriculture officer before taking chemical action."
    )
    return no_src, [], "no_reliable_source"


def process_turn(
    session_id: str,
    spoken_text: str = "",
    asr_language: str = "",
    asr_confidence: Optional[float] = None,
    digits: str = "",
    stt_ms: float = 0.0,
) -> Dict[str, Any]:
    session = storage.get_call_session(session_id, session_type=SESSION_TYPE)
    if not session:
        session = start_session(session_id=session_id)
        session = storage.get_call_session(session["session_sid"], session_type=SESSION_TYPE) or session

    lang = session.get("language", "en")
    answers: Dict[str, Any] = dict(session.get("answers") or {})
    digit = str(digits or "").strip()
    text = str(spoken_text or "").strip()

    # Keypad language switch or end shortcut
    if digit == "1" and not text:
        lang = "en"
        session["language"] = "en"
        reply = "Switched to English. Please tell me your crop, location, and farming problem."
        storage.save_call_session(session_id, session, session_type=SESSION_TYPE)
        return {
            "session_sid": session_id,
            "language": lang,
            "transcript": "",
            "text": reply,
            "audio_url": _audio_payload(reply, lang, for_twilio=not session.get("simulated", True)),
            "profile": answers,
            "citations": [],
            "source_mode": "language_switch",
            "unclear_count": int(session.get("unclear_count", 0)),
            "is_finished": False,
        }
    if digit == "2" and not text:
        lang = "te"
        session["language"] = "te"
        reply = "తెలుగు ఎంచుకున్నారు. దయచేసి మీ పంట, జిల్లా మరియు సమస్య గురించి చెప్పండి."
        storage.save_call_session(session_id, session, session_type=SESSION_TYPE)
        return {
            "session_sid": session_id,
            "language": lang,
            "transcript": "",
            "text": reply,
            "audio_url": _audio_payload(reply, lang, for_twilio=not session.get("simulated", True)),
            "profile": answers,
            "citations": [],
            "source_mode": "language_switch",
            "unclear_count": int(session.get("unclear_count", 0)),
            "is_finished": False,
        }

    # Explicit end-of-call handling
    low_t = text.lower()
    if digit == "9" or (text and any(m in low_t for m in _GOODBYE_MARKERS) and len(text.split()) <= 5):
        reply = (
            "కిసాన్ అలర్ట్‌కు కాల్ చేసినందుకు ధన్యవాదాలు. మంచి పంటలు ఆశిస్తున్నాము!"
            if lang == "te" else
            "Thank you for calling Kisan Alert. Wishing you a healthy harvest!"
        )
        session["outcome"] = "completed"
        storage.log_call(
            farmer=session.get("phone") or "conversational_ivr",
            call_type="conversational_ivr",
            outcome="completed",
            language=lang,
            meta={"session_sid": session_id, "profile": answers, "turns": session.get("turn_count", 0)},
        )
        storage.delete_call_session(session_id, session_type=SESSION_TYPE)
        return {
            "session_sid": session_id,
            "language": lang,
            "transcript": text,
            "text": reply,
            "audio_url": _audio_payload(reply, lang, for_twilio=not session.get("simulated", True)),
            "profile": answers,
            "citations": [],
            "source_mode": "ended",
            "unclear_count": 0,
            "is_finished": True,
        }

    # Detect unclear / empty speech and prompt clearly to retry (never guess!)
    if _is_unclear_speech(text, asr_confidence):
        unclear_count = int(session.get("unclear_count", 0)) + 1
        session["unclear_count"] = unclear_count
        if unclear_count >= MAX_UNCLEAR_RETRIES:
            reply = (
                "మీ మాట మళ్లీ స్పష్టంగా వినిపించలేదు. దయచేసి సమీప రైతు సేవా కేంద్రం (RSK) అధికారిని సంప్రదించండి లేదా కీప్యాడ్ ప్రశ్నల మోడ్ ఉపయోగించండి."
                if lang == "te" else
                "Speech is still not clear after two tries. Please contact your local Rythu Seva Kendra (RSK) agriculture officer or switch to Keypad Interview mode."
            )
            session["outcome"] = "unclear_escalated"
            storage.log_call(
                farmer=session.get("phone") or "conversational_ivr",
                call_type="conversational_ivr",
                outcome="unclear_escalated",
                language=lang,
                meta={"session_sid": session_id, "unclear_count": unclear_count},
            )
            storage.save_call_session(session_id, session, session_type=SESSION_TYPE)
            return {
                "session_sid": session_id,
                "language": lang,
                "transcript": text,
                "text": reply,
                "audio_url": _audio_payload(reply, lang, for_twilio=not session.get("simulated", True)),
                "profile": answers,
                "citations": [],
                "source_mode": "unclear_retry_exhausted",
                "unclear_count": unclear_count,
                "is_finished": False,
            }

        retry_prompt = (
            "క్షమించండి, మీ మాట స్పష్టంగా వినిపించలేదు. దయచేసి నెమ్మదిగా మీ పంట పేరు మరియు సమస్యను మళ్లీ చెప్పండి."
            if lang == "te" else
            "Sorry, I could not hear that clearly. Please speak slowly and tell me your crop name and issue again."
        )
        storage.save_call_session(session_id, session, session_type=SESSION_TYPE)
        return {
            "session_sid": session_id,
            "language": lang,
            "transcript": text,
            "text": retry_prompt,
            "audio_url": _audio_payload(retry_prompt, lang, for_twilio=not session.get("simulated", True)),
            "profile": answers,
            "citations": [],
            "source_mode": "unclear_retry",
            "unclear_count": unclear_count,
            "is_finished": False,
        }

    # Clear speech received
    session["unclear_count"] = 0
    session["turn_count"] = int(session.get("turn_count", 0)) + 1
    lang = _detect_language(text, asr_lang=asr_language, current_lang=lang)
    session["language"] = lang

    t_llm_0 = time.monotonic()
    rule_slots = _extract_slots_rule_based(text)
    llm_slots = _extract_slots_with_llm(text)
    merged_new = {**llm_slots, **rule_slots}
    # Prefer user spoken problem if they gave a specific symptom/question on this turn
    if merged_new.get("problem"):
        answers["problem"] = merged_new["problem"]
    for k in ("crop_type", "location", "district", "soil_type", "water_availability", "land_size"):
        if merged_new.get(k):
            answers[k] = merged_new[k]

    session["answers"] = answers
    _save_extracted_profile(session)

    # Decide if we should ask a missing detail or deliver grounded advisory now
    has_crop = bool(answers.get("crop_type"))
    has_question_or_problem = bool(answers.get("problem")) or any(
        m in low_t for m in (_MANDI_MARKERS + _WEATHER_MARKERS + ("what", "how", "which", "advice", "suggest", "ఏమి", "ఎలా", "సలహా", "మందు"))
    )

    citations: List[Dict[str, Any]] = []
    source_mode = "slot_prompt"

    if not has_crop and not has_question_or_problem:
        reply = (
            "అర్థమైంది. మీరు ఏ పంట పండిస్తున్నారు మరియు ఆ పంటలో ఏ సమస్య ఉందో చెప్పండి?"
            if lang == "te" else
            "Got it. Which crop are you growing, and what issue or question do you have?"
        )
    elif has_crop and not has_question_or_problem:
        crop_disp = _crop_label(answers["crop_type"], lang)
        loc_note = (f" ({answers['district']})" if answers.get("district") else "")
        reply = (
            f"సరే, మీ పంట {crop_disp}{loc_note} అని నమోదు చేశాను. ఆ పంటలో ఆకు మచ్చలు, ముడత, పురుగులు లేదా ధర గురించి ఏ సమస్య ఉందో చెప్పండి?"
            if lang == "te" else
            f"Noted {crop_disp}{loc_note}. What problem or question do you have—such as leaf curl, spots, pests, weather, or mandi prices?"
        )
    else:
        advice_body, citations, source_mode = _generate_grounded_spoken_reply(session, text)
        follow_invite = (
            " మీకు ఇంకా ఏమైనా సందేహం ఉంటే మాట్లాడండి లేదా కాల్ ఆపడానికి 9 నొక్కండి."
            if lang == "te" else
            " Ask another question if needed, or say thank you / press 9 to end."
        )
        reply = advice_body.rstrip() + follow_invite
        session["outcome"] = source_mode
        storage.log_query(
            farmer_phone=session.get("phone") or "",
            channel="conv_ivr_sim" if session.get("simulated") else "conv_ivr",
            question=text,
            answer_preview=advice_body,
            language=lang,
            sources=citations,
        )

    llm_ms = round((time.monotonic() - t_llm_0) * 1000.0, 2)
    t_tts_0 = time.monotonic()
    audio_url = _audio_payload(reply, lang, for_twilio=not session.get("simulated", True))
    tts_ms = round((time.monotonic() - t_tts_0) * 1000.0, 2)

    latencies = {
        "stt_ms": round(float(stt_ms), 2),
        "llm_ms": llm_ms,
        "tts_ms": tts_ms,
    }
    session.setdefault("history", []).append({"user": text, "assistant": reply, "source_mode": source_mode})
    storage.save_call_session(session_id, session, session_type=SESSION_TYPE)

    if source_mode not in ("slot_prompt",):
        storage.log_call(
            farmer=session.get("phone") or "conversational_ivr",
            call_type="conversational_ivr",
            outcome=source_mode,
            duration=round((stt_ms + llm_ms + tts_ms) / 1000.0, 2),
            language=lang,
            latency=latencies,
            meta={
                "session_sid": session_id,
                "crop": answers.get("crop_type", ""),
                "citations": citations,
                "simulated": bool(session.get("simulated", True)),
            },
        )

    return {
        "session_sid": session_id,
        "language": lang,
        "transcript": text,
        "text": reply,
        "audio_url": audio_url,
        "profile": answers,
        "citations": citations,
        "source_mode": source_mode,
        "latency_ms": latencies,
        "unclear_count": int(session.get("unclear_count", 0)),
        "is_finished": False,
    }
