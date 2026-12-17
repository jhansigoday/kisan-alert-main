"""
ivr_flow.py — Keypad-driven (DTMF) voice conversation for farmers.
Minimizes the survey to exactly 6 necessary inputs: Language, Crop, Land Size, Soil, Water, and Problem.
"""

import logging
import os
import json
import re
import time
import uuid
from groq import Groq
from twilio.twiml.voice_response import VoiceResponse, Gather
from dotenv import load_dotenv

# Import profile helpers
from farmer_profile import create_or_update_profile, get_profile
from flask import request
from tts import synthesize_speech
import storage

load_dotenv()

logger = logging.getLogger(__name__)

# Groq Client setup
_groq_key = os.environ.get("GROQ_API_KEY", "")
_client = Groq(api_key=_groq_key) if _groq_key else None

_CROP_LABELS_TE = {
    "Tomato": "టొమాటో",
    "Potato": "బంగాళదుంప",
    "Corn": "మొక్కజొన్న",
    "Grape": "ద్రాక్ష",
    "Apple": "ఆపిల్",
    "Paddy": "వరి",
    "Groundnut": "వేరుశనగ",
    "Cotton": "పత్తి",
    "Chilli": "మిరప",
}


def get_adaptive_crop_menu() -> dict:
    """Build keypad mapping strictly from crops that have enabled rows in symptom_table.csv."""
    from adaptive_diagnosis import get_available_crops

    crops = get_available_crops()[:9]
    return {str(i + 1): cname for i, cname in enumerate(crops)}


def get_adaptive_crop_prompt(lang: str = "en") -> str:
    menu = get_adaptive_crop_menu()
    if lang == "te":
        parts = [f"{_CROP_LABELS_TE.get(c, c)} కోసం {k}" for k, c in menu.items()]
        return "వ్యాధి పరిశీలన కోసం మీ పంటను ఎంచుకోండి. " + ", ".join(parts) + " నొక్కండి."
    parts = [f"{k} for {'Corn or Maize' if c == 'Corn' else c}" for k, c in menu.items()]
    return "Select your crop for symptom check. Press " + ", ".join(parts) + "."


def get_default_ivr_mode() -> str:
    val = os.environ.get("IVR_MODE", "adaptive").strip().lower()
    return "fixed_baseline" if val in {"fixed", "fixed_baseline", "baseline"} else "adaptive"


# DTMF Choices Mappings (fixed baseline survey)
_CROP_CHOICES = {
    "1": "Rice",
    "2": "Wheat",
    "3": "Maize",
    "4": "Groundnut",
    "5": "Cotton",
    "6": "Other"
}

_LAND_SIZE_CHOICES = {
    "1": "Less than 2 acres",
    "2": "2-5 acres",
    "3": "More than 5 acres"
}

_SOIL_CHOICES = {
    "1": "Black Soil",
    "2": "Red Soil",
    "3": "Alluvial Soil",
    "4": "Sandy Soil",
    "5": "Other"
}

_WATER_CHOICES = {
    "1": "Low",
    "2": "Medium",
    "3": "High"
}

_PROBLEM_CHOICES = {
    "1": "yellow leaves",
    "2": "brown spots",
    "3": "white powder on leaves",
    "4": "insects or pests",
    "5": "wilting plants",
    "6": "general farming advice"
}

# Keypad prompts
_PROMPTS = {
    "en": {
        "crop_type": "Please select your crop. Press 1 for Rice, 2 for Wheat, 3 for Maize, 4 for Groundnut, 5 for Cotton, or 6 for Other.",
        "land_size": "Select your land size. Press 1 for Less than 2 acres, 2 for 2 to 5 acres, or 3 for More than 5 acres.",
        "soil_type": "Select your soil type. Press 1 for Black soil, 2 for Red soil, 3 for Alluvial soil, 4 for Sandy soil, or 5 for Other.",
        "water_availability": "Select your water availability. Press 1 for Low, 2 for Medium, or 3 for High.",
        "problem": "Please select the problem you are facing. Press 1 for yellow leaves, Press 2 for brown spots, Press 3 for white powder on leaves, Press 4 for insects or pests, Press 5 for wilting plants, or Press 6 for general farming advice."
    },
    "te": {
        "crop_type": "మీ పంటను ఎంచుకోండి. వరి కోసం 1, గోధుమ కోసం 2, మొక్కజొన్న కోసం 3, వేరుశనగ కోసం 4, పత్తి కోసం 5, లేదా ఇతర పంటల కోసం 6 నొక్కండి.",
        "land_size": "మీ భూమి పరిమాణాన్ని ఎంచుకోండి. 2 ఎకరాల కంటే తక్కువ కోసం 1, 2 నుండి 5 ఎకరాల కోసం 2, లేదా 5 ఎకరాల కంటే ఎక్కువ కోసం 3 నొక్కండి.",
        "soil_type": "మీ పొలం మట్టి రకాన్ని ఎంచుకోండి. నల్ల రేగడి నేల కోసం 1, ఎర్ర నేల కోసం 2, ఒండ్రు నేల కోసం 3, ఇసుక నేల కోసం 4, లేదా ఇతర నేలల కోసం 5 నొక్కండి.",
        "water_availability": "మీ నీటి లభ్యతను ఎంచుకోండి. తక్కువ కోసం 1, మధ్యస్థం కోసం 2, లేదా ఎక్కువ కోసం 3 నొక్కండి.",
        "problem": "మీరు ఎదుర్కొంటున్న సమస్యను ఎంచుకోండి. ఆకులు పసుపు రంగులోకి మారడం కోసం 1, గోధుమ రంగు మచ్చల కోసం 2, ఆకులపై తెల్లటి పొడి కోసం 3, పురుగులు లేదా కీటకాల కోసం 4, మొక్కలు వాడిపోవడం కోసం 5, లేదా సాధారణ వ్యవసాయ సలహా కోసం 6 నొక్కండి."
    }
}

def start_call():
    """First response for Twilio: language selection menu (1: English, 2: Telugu)."""
    text = "Welcome to Crop Decision Support Helpline. For English, press 1. For Telugu, press 2."
    try:
        audio_url_path = synthesize_speech(text, "en")
        public_audio_url = f"{request.host_url.rstrip('/')}{audio_url_path}"
    except Exception as e:
        logger.warning("start_call TTS synthesis failed, falling back to Twilio Say: %s", e)
        public_audio_url = None

    response = VoiceResponse()
    gather = Gather(num_digits=1, action="/api/ivr/language-selected", method="POST")
    if public_audio_url:
        gather.play(public_audio_url)
    else:
        gather.say(text, voice="alice", language="en-IN")
    response.append(gather)
    response.say("We did not receive your selection. Goodbye.", voice="alice", language="en-IN")
    return str(response)

def handle_language_selection(call_sid: str, digit: str, phone: str = None, location: str = None, lat: float = None, lon: float = None, mode: str = None) -> str:
    """Initialize session and generate the first crop selection keypad prompt."""
    lang = "te" if str(digit).strip() == "2" else "en"
    selected_mode = (mode or get_default_ivr_mode()).strip().lower()
    if selected_mode not in {"adaptive", "fixed_baseline"}:
        selected_mode = "adaptive"

    # Fetch latitude and longitude from DB if not passed directly
    if phone and (not lat or not lon):
        try:
            profile = get_profile(phone)
            if profile:
                lat = profile.get("latitude")
                lon = profile.get("longitude")
        except Exception:
            pass

    storage.save_call_session(
        call_sid,
        {
            "mode": selected_mode,
            "language": lang,
            "phone": phone,
            "location": location or "unknown",
            "latitude": lat,
            "longitude": lon,
            "current_step": "crop_type",
            "answers": {
                "crop_type": None,
                "land_size": None,
                "soil_type": None,
                "water_availability": None,
                "problem": None
            },
            "adaptive": None,
            "completed": False,
            "started_at": time.time(),
        },
        session_type="ivr",
    )

    welcome_prefix = (
        "నమస్కారం, నేను మీ పంట నిర్ణయ సహాయ వేదిక. మీకు సహాయం చేయడానికి ఇక్కడ ఉన్నాను. "
        if lang == "te" else
        "Hello, welcome to Crop Decision Support Helpline. I am here to help you. "
    )
    first_prompt = get_adaptive_crop_prompt(lang) if selected_mode == "adaptive" else _PROMPTS[lang]["crop_type"]
    return welcome_prefix + first_prompt

def handle_language_selection_twilio(call_sid: str, digit: str, phone: str = None, location: str = None, mode: str = None) -> str:
    """After language selection via Twilio keypad, return TwiML for first question."""
    welcome_text = handle_language_selection(call_sid, digit, phone, location, mode=mode)
    return get_twilio_response(call_sid, welcome_text, is_finished=False)

def _send_ivr_sms_summary(phone: str, summary_text: str) -> dict:
    if not phone or not summary_text:
        return {"status": "skipped_no_phone"}
    try:
        from sms_gateway import send_sms
        return send_sms(phone, summary_text)
    except Exception as exc:
        logger.warning("IVR SMS summary send failed for phone=%s: %s", phone, exc)
        return {"status": "failed", "error": str(exc)}

def handle_dtmf_input(call_sid: str, digit: str) -> tuple:
    """
    Processes one keypad press and returns (response_text, is_finished).
    Supports both adaptive Bayesian EIG disease interview (default) and
    fixed-order baseline survey (IVR_MODE=fixed_baseline).
    """
    session = storage.get_call_session(call_sid, session_type="ivr")
    if not session:
        return "Session expired. Please start again.", True

    if session["completed"]:
        return "Thank you for calling Crop Decision Support Helpline. Goodbye.", True

    lang = session["language"]
    step = session["current_step"]
    mode = session.get("mode", get_default_ivr_mode())
    digit = str(digit).strip()

    if mode == "adaptive":
        from adaptive_diagnosis import start_adaptive_interview, step_adaptive_interview

        if step == "crop_type":
            crop = get_adaptive_crop_menu().get(digit)
            if not crop:
                return get_adaptive_crop_prompt(lang), False
            adaptive_state, q_prompt = start_adaptive_interview(crop, lang=lang)
            if not adaptive_state:
                return get_adaptive_crop_prompt(lang), False
            session["answers"]["crop_type"] = crop
            session["adaptive"] = adaptive_state
            session["current_step"] = "adaptive_q"
            storage.save_call_session(call_sid, session, session_type="ivr")
            return q_prompt, False

        if step == "adaptive_q" and session.get("adaptive"):
            adaptive_state, text, is_finished, outcome = step_adaptive_interview(
                session["adaptive"],
                digit,
                lat=session.get("latitude"),
                lon=session.get("longitude"),
            )
            session["adaptive"] = adaptive_state
            if not is_finished:
                storage.save_call_session(call_sid, session, session_type="ivr")
                return text, False

            session["current_step"] = "completed"
            session["completed"] = True
            session["answers"]["problem"] = outcome.get("predicted_disease", "")
            session["outcome"] = outcome

            sms_res = _send_ivr_sms_summary(session.get("phone"), outcome.get("sms_summary", ""))
            session["sms_result"] = sms_res
            storage.save_call_session(call_sid, session, session_type="ivr")

            _save_profile_to_db(session)
            duration_sec = max(0.0, round(time.time() - float(session.get("started_at", time.time())), 2))
            storage.log_call(
                farmer=session.get("phone") or "anonymous",
                call_type="ivr_adaptive",
                risk=outcome.get("status", "estimate"),
                outcome=outcome.get("predicted_disease", "uncertain"),
                duration=duration_sec,
                language=lang,
                meta={
                    "crop": outcome.get("crop"),
                    "questions_asked": outcome.get("questions_asked"),
                    "refer_to_officer": outcome.get("refer_to_officer"),
                    "advice_source": outcome.get("advice_source"),
                    "sms_status": sms_res.get("status"),
                },
            )
            goodbye_suffix = (
                " పంట నిర్ణయ సహాయ వేదికకు కాల్ చేసినందుకు ధన్యవాదాలు."
                if lang == "te" else
                " Thank you for calling Crop Decision Support Helpline."
            )
            return text + goodbye_suffix, True

    # Simplified 6-Step Keypad Transitions
    if step == "crop_type":
        val = _CROP_CHOICES.get(digit)
        if not val:
            return _PROMPTS[lang]["crop_type"], False
        session["answers"]["crop_type"] = val
        session["current_step"] = "land_size"
        
    elif step == "land_size":
        val = _LAND_SIZE_CHOICES.get(digit)
        if not val:
            return _PROMPTS[lang]["land_size"], False
        session["answers"]["land_size"] = val
        session["current_step"] = "soil_type"
        
    elif step == "soil_type":
        val = _SOIL_CHOICES.get(digit)
        if not val:
            return _PROMPTS[lang]["soil_type"], False
        session["answers"]["soil_type"] = val
        session["current_step"] = "water_availability"
        
    elif step == "water_availability":
        val = _WATER_CHOICES.get(digit)
        if not val:
            return _PROMPTS[lang]["water_availability"], False
        session["answers"]["water_availability"] = val
        session["current_step"] = "problem"
        
    elif step == "problem":
        val = _PROBLEM_CHOICES.get(digit)
        if not val:
            return _PROMPTS[lang]["problem"], False
        session["answers"]["problem"] = val
        
        # End of questionnaire
        session["current_step"] = "completed"
        session["completed"] = True
        storage.save_call_session(call_sid, session, session_type="ivr")
        
        # Generate final custom remedy from Groq LLM
        remedy = _generate_ai_remedy(session)
        
        # Save profile variables to SQLite/DB
        _save_profile_to_db(session)

        duration_sec = max(0.0, round(time.time() - float(session.get("started_at", time.time())), 2))
        storage.log_call(
            farmer=session.get("phone") or "anonymous",
            call_type="ivr",
            risk=str(val),
            outcome="completed",
            duration=duration_sec,
            language=lang,
            meta={"crop": session["answers"].get("crop_type")},
        )
        
        goodbye_suffix = (
            " పంట నిర్ణయ సహాయ వేదికకు కాల్ చేసినందుకు ధన్యవాదాలు. సెలవు!"
            if lang == "te" else
            " Thank you for calling Crop Decision Support Helpline. Goodbye!"
        )
        return remedy + goodbye_suffix, True

    storage.save_call_session(call_sid, session, session_type="ivr")
    # Advance to prompt next question
    next_step = session["current_step"]
    return _PROMPTS[lang][next_step], False

def handle_answer_twilio(call_sid: str, digit: str) -> str:
    """Processes farmer keypad input from Twilio, returns TwiML response."""
    ai_text, is_finished = handle_dtmf_input(call_sid, digit)
    return get_twilio_response(call_sid, ai_text, is_finished)

def get_twilio_response(call_sid: str, text_to_say: str, is_finished: bool = False) -> str:
    """Renders final TwiML responses with speech synthesis and keypad gather."""
    session = storage.get_call_session(call_sid, session_type="ivr") or {}
    lang = session.get("language", "en")
    
    # Pre-synthesize text to high-quality natural MP3 using local TTS engine
    try:
        audio_url_path = synthesize_speech(text_to_say, lang)
        public_audio_url = f"{request.host_url.rstrip('/')}{audio_url_path}"
    except Exception as e:
        logger.warning("TTS synthesis failed, falling back to Twilio Say: %s", e)
        public_audio_url = None
        
    response = VoiceResponse()
    if is_finished:
        if public_audio_url:
            response.play(public_audio_url)
        else:
            voice, lang_code = ("alice", "te-IN") if lang == "te" else ("alice", "en-IN")
            response.say(text_to_say, voice=voice, language=lang_code)
        response.pause(length=3)
        response.hangup()
        end_session(call_sid)
    else:
        voice, lang_code = ("alice", "te-IN") if lang == "te" else ("alice", "en-IN")
        # Read question and options once; repeat once if no key is pressed
        for _attempt in range(2):
            gather = Gather(num_digits=1, timeout=6, action="/api/ivr/answer-received", method="POST")
            if public_audio_url:
                gather.play(public_audio_url)
            else:
                gather.say(text_to_say, voice=voice, language=lang_code)
            response.append(gather)
        
        # Safe timeout prompt after repeat
        response.say(
            "మేము ఎటువంటి ఇన్‌పుట్ స్వీకరించలేదు. ధన్యవాదాలు." if lang == "te" else "We did not receive any input. Goodbye.",
            voice="alice",
            language=lang_code,
        )
        
    return str(response)

def _generate_ai_remedy(session: dict) -> str:
    """Queries Llama 3.1 on Groq to generate a customized structured remedy statement."""
    lang = session["language"]
    answers = session["answers"]
    lang_name = "Telugu" if lang == "te" else "English"
    
    lat = session.get("latitude")
    lon = session.get("longitude")
    
    if not lat or not lon:
        lat, lon = 14.4426, 79.9865
        
    weather_summary = "Weather data unavailable"
    forecast_summary = "Forecast data unavailable"
    try:
        from weather_alert import get_weather_alert
        weather = get_weather_alert(lat, lon, lang)
        curr = weather.get("weather", {})
        weather_summary = f"{curr.get('temp_c')}C, {curr.get('condition')}, Humidity: {curr.get('humidity')}%"
        forecast_list = [f"{day['date']}: {day['condition']} ({day['temp_max_c']}C/{day['temp_min_c']}C)" for day in weather.get("forecast", [])[:5]]
        forecast_summary = ", ".join(forecast_list)
    except Exception:
        pass
        
    mandi_context = "Mandi price data unavailable"
    try:
        from market_price import get_market_price
        mandi_res = get_market_price(answers.get("crop_type", "Rice"), lat, lon)
        if mandi_res and mandi_res.get("available"):
            markets = mandi_res.get("nearest_markets") or []
            top_market_name = "reported local mandi"
            if markets:
                best_m = max(markets, key=lambda m: float(m.get("price") or 0.0))
                top_market_name = best_m.get("market") or top_market_name
            mode_tag = " (demo data)" if mandi_res.get("data_mode") != "live" else ""
            mandi_context = (
                f"Crop Modal Price: Rs {mandi_res.get('modal_price')} per quintal{mode_tag}. "
                f"Highest paying mandi: {top_market_name}."
            )
    except Exception as exc:
        logger.warning("IVR mandi price lookup failed: %s", exc)

    system_prompt = (
        "You are an expert agricultural scientist advising Indian farmers via an interactive voice system. "
        "Recommend a concise, highly tailored agricultural advice package using the farmer's specific environment details. "
        "You MUST structure your spoken advice to cover the following topics in order:\n"
        "1. Diagnosis of the problem / general advice\n"
        "2. Irrigation recommendations based on water availability and local weather\n"
        "3. Fertilizer or nutrient advice\n"
        "4. Pest or disease management advice\n"
        "5. Weather precautions using the 5-day forecast\n"
        "6. One critical recommendation based on current soil or weather conditions\n\n"
        "Keep your response concise and direct (approximately 20-40 seconds of reading time, under 4 sentences total). "
        f"Write your response ONLY in {lang_name}. Do NOT use markdown bold formatting (**), lists, bullets, or code blocks. Write as a single spoken paragraph."
    )
    
    user_prompt = (
        f"Farmer Profile & Inputs:\n"
        f"- Selected Crop: {answers['crop_type']}\n"
        f"- Land Size: {answers['land_size']}\n"
        f"- Soil Type: {answers['soil_type']} soil\n"
        f"- Water Availability: {answers['water_availability']}\n"
        f"- Farmer Problem: {answers['problem']}\n"
        f"- Current Weather: {weather_summary}\n"
        f"- 5-day Forecast: {forecast_summary}\n"
        f"- Live Mandi prices context: {mandi_context}\n"
        f"- Location coordinates: {lat}, {lon}\n"
    )
    
    try:
        if _client:
            res = _client.chat.completions.create(
                model="qwen/qwen3.8-27b",
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                max_tokens=400,
                temperature=0.3,
                timeout=8.0,
            )
            return res.choices[0].message.content.strip()
    except Exception as e:
        logger.warning("Groq simplified remedy generator failed: %s", e)
        
    crop = answers["crop_type"]
    prob = answers["problem"]
    
    if lang == "te":
        if "insects" in prob or "pest" in prob:
            return "పంటకు కీటకాల నివారణకు లీటరు నీటికి 5 మిల్లీలీటర్ల వేప నూనె కలిపి ఆకులపై పిచికారీ చేయండి. వాతావరణం పొడిగా ఉండటంతో తెల్లవారుజామున నీటి తడులు ఇవ్వండి. స్థానిక మార్కెట్లో ధరలు అనుకూలంగా ఉన్నాయి."
        else:
            return f"మీరు ఎంచుకున్న {crop} పంటకు సంబంధించి, భూమి తేమను కాపాడటానికి మట్టి పరీక్షల ఆధారంగా నత్రజని ఎరువులు వేయండి. రాబోయే రోజుల్లో తేలికపాటి వర్ష సూచన ఉన్నందున అదనపు నీటి తడులు నిలిపివేయండి."
    else:
        if "insects" in prob or "pest" in prob:
            return "To control pests, spray neem oil at 5ml per liter of water under the leaves. Due to current dry weather, irrigate early in the morning. Market prices are favorable."
        else:
            return f"For your {crop} crop, apply nitrogen fertilizer to boost growth. Since rain is expected in the forecast, delay irrigation and clean drainage channels to protect roots."

def _save_profile_to_db(session: dict):
    """Saves the DTMF gathered details into SQLite storage."""
    answers = session.get("answers", {})
    raw_phone = session.get("phone")
    if not raw_phone:
        logger.info("Skipping IVR profile save: no phone attached to session.")
        return
    try:
        land_size_str = answers.get("land_size", "2-5 acres") or "2-5 acres"
        land_size_val = 1.0
        if "2-5" in land_size_str:
            land_size_val = 3.0
        elif "More than 5" in land_size_str:
            land_size_val = 6.0

        create_or_update_profile(
            raw_phone,
            {
                "phone": raw_phone,
                "location": session.get("location", "unknown"),
                "land_size_acres": land_size_val,
                "crop_type": answers.get("crop_type", ""),
                "soil_type": answers.get("soil_type", ""),
                "water_availability": answers.get("water_availability", ""),
                "preferred_language": session.get("language", "en"),
                "latitude": session.get("latitude"),
                "longitude": session.get("longitude"),
            },
        )
    except Exception as e:
        logger.error("Error saving farmer profile from IVR: %s", e)

def get_session(call_sid: str) -> dict:
    return storage.get_call_session(call_sid, session_type="ivr") or {}

def end_session(call_sid: str):
    storage.delete_call_session(call_sid, session_type="ivr")