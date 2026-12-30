"""
index.py — Flask app, route definitions (configured for Vercel)
"""

import logging
import os
import re
import json
import sys
import uuid

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

def normalize_phone(phone):
    phone = "".join(filter(str.isdigit, str(phone)))
    if len(phone) > 10 and phone.startswith("91"):
        phone = phone[-10:]
    return phone

# Inject the api/ directory path into sys.path to resolve serverless imports
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from flask import Flask, request, jsonify, send_from_directory
from ivr_flow import start_call, handle_language_selection, handle_language_selection_twilio, handle_dtmf_input, handle_answer_twilio, get_session, end_session, get_default_ivr_mode
from flask_cors import CORS
import requests
from weather_alert import get_weather_alert
from farmer_profile import create_or_update_profile, get_profile
from feedback import log_feedback
from crop_recommendation import recommend_crops
from satellite_monitoring import get_field_health_report
from extension_office import find_nearest_office
# Deferring asr import to prevent cold start latency
from advisory import generate_advisory
from tts import synthesize_speech, synthesize_speech_data_url, synthesize_speech_payload
from market_price import get_market_price
# Vercel supplies environment variables directly.  Loading a local .env is
# optional so the server still starts when python-dotenv is not installed.
try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".env"))
    load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
except ImportError:
    pass
from sms_gateway import send_sms
from twilio.twiml.voice_response import VoiceResponse
import storage
from admin_auth import authorize_farmer_or_admin, issue_farmer_session_token, require_admin_token
from admin_routes import admin_bp
from context_routes import context_bp
from conversational_ivr_routes import conv_ivr_bp
from crop_advisor_routes import crop_advisor_bp
from proactive_routes import proactive_bp
from twilio_security import require_twilio_signature

app = Flask(__name__, static_folder="static")
CORS(app)
app.register_blueprint(admin_bp)
app.register_blueprint(context_bp)
app.register_blueprint(conv_ivr_bp)
app.register_blueprint(crop_advisor_bp)
app.register_blueprint(proactive_bp)

def get_public_host_url():
    configured = (os.environ.get("PUBLIC_BASE_URL") or os.environ.get("NGROK_PUBLIC_URL") or "").strip()
    if configured:
        return configured.rstrip("/")
    host = request.headers.get("Host", "")
    if "ngrok" in host:
        return f"https://{host}"
    return request.host_url.rstrip("/")

# Configure UPLOAD_DIR (with fallback to /tmp if filesystem is read-only)
try:
    UPLOAD_DIR = os.path.join(os.path.dirname(__file__), "uploads")
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    # test write permission
    test_file = os.path.join(UPLOAD_DIR, ".write_test")
    with open(test_file, "w") as f:
        f.write("test")
    os.remove(test_file)
except OSError:
    UPLOAD_DIR = "/tmp/uploads"
    os.makedirs(UPLOAD_DIR, exist_ok=True)

def _save_upload(file_obj, subdir="") -> str:
    ext = os.path.splitext(file_obj.filename)[1]
    filename = f"{uuid.uuid4().hex}{ext}"
    target_dir = os.path.join(UPLOAD_DIR, subdir)
    os.makedirs(target_dir, exist_ok=True)
    path = os.path.join(target_dir, filename)
    file_obj.save(path)
    return path


@app.route("/api/voice-query", methods=["POST"])
def voice_query():
    if "audio" not in request.files:
        return jsonify({"error": "No audio file provided"}), 400

    audio_path = _save_upload(request.files["audio"], subdir="audio")

    try:
        from asr import transcribe_audio
        asr_result = transcribe_audio(audio_path)
        transcript = asr_result["transcript"]
        lang = request.form.get("lang", "en").strip()

        advisory_result = generate_advisory(transcript=transcript, lang=lang)
        advisory_text = advisory_result["advisory_text"]

        audio_reply_url = _safe_ivr_audio(advisory_text, lang)

        return jsonify({
            "transcript": transcript,
            "language": lang,
            "advisory_text": advisory_text,
            "citations": advisory_result.get("citations", []),
            "source_mode": advisory_result.get("source_mode"),
            "embedding_backend": advisory_result.get("embedding_backend", ""),
            "embedding_warning": advisory_result.get("embedding_warning", ""),
            "audio_reply_url": audio_reply_url,
        })
    finally:
        if os.path.exists(audio_path):
            os.remove(audio_path)


@app.route("/api/asr", methods=["POST"])
def transcribe_uploaded_audio():
    """Transcribe browser-recorded audio clips via Groq Whisper / local ASR fallback."""
    if "audio" not in request.files:
        return jsonify({"error": "No audio file provided", "transcript": ""}), 400

    audio_path = _save_upload(request.files["audio"], subdir="audio")
    try:
        from asr import transcribe_audio
        asr_result = transcribe_audio(audio_path)
        transcript = (asr_result.get("transcript") or "").strip()
        lang = asr_result.get("language") or request.form.get("lang", "en").strip() or "en"
        if not transcript or transcript.startswith("Demo:"):
            return jsonify({
                "transcript": "",
                "language": lang,
                "error": "Transcription returned empty or unavailable — please type your question.",
            }), 200
        return jsonify({"transcript": transcript, "language": lang})
    except Exception as exc:
        logger.warning("/api/asr failed: %s", exc)
        return jsonify({"transcript": "", "error": "Audio transcription unavailable."}), 200
    finally:
        if os.path.exists(audio_path):
            os.remove(audio_path)


@app.route("/api/vit-status", methods=["GET"])
def vit_status():
    from vit_inference import get_vit_status
    return jsonify(get_vit_status())


@app.route("/api/crop-doctor/catalog", methods=["GET"])
def crop_doctor_catalog():
    from vit_inference import get_catalog_payload
    return jsonify(get_catalog_payload())


@app.route("/api/models/cnn_baseline/<path:filename>", methods=["GET"])
@app.route("/models/cnn_baseline/<path:filename>", methods=["GET"])
def serve_cnn_baseline_files(filename):
    cnn_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "models", "cnn_baseline"))
    safe_name = os.path.basename(filename)
    full_path = os.path.join(cnn_dir, safe_name)
    if not safe_name or not os.path.isfile(full_path):
        return jsonify({"error": f"CNN baseline asset not found: {safe_name}"}), 404
    mime = "application/json" if safe_name.endswith(".json") else "application/octet-stream"
    resp = send_from_directory(cnn_dir, safe_name, mimetype=mime)
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp


@app.route("/api/vit-diagnose", methods=["POST"])
def vit_diagnose():
    if "image" not in request.files:
        return jsonify({"error": "No image file provided", "error_code": "MISSING_IMAGE"}), 400

    file_obj = request.files["image"]
    orig_name = (file_obj.filename or "").strip()
    ext = os.path.splitext(orig_name)[1].lower()
    if orig_name and ext not in {".jpg", ".jpeg", ".png", ".webp"}:
        return jsonify({
            "error": f"Unsupported file type '{ext}'. Please upload JPG, JPEG, PNG, or WEBP.",
            "error_code": "UNSUPPORTED_FILE_TYPE",
        }), 400

    file_obj.stream.seek(0, os.SEEK_END)
    byte_len = file_obj.stream.tell()
    file_obj.stream.seek(0)
    if byte_len <= 0:
        return jsonify({"error": "Uploaded image is empty (0 bytes).", "error_code": "EMPTY_FILE"}), 400
    if byte_len > 10 * 1024 * 1024:
        return jsonify({"error": "Image size exceeds 10 MB limit.", "error_code": "FILE_TOO_LARGE"}), 400

    image_path = _save_upload(file_obj, subdir="images")
    lang = request.form.get("lang", "en").strip()
    target_mode = request.form.get("target_mode", "").strip().lower()
    registered_crop = "" if target_mode == "auto" else request.form.get("registered_crop", "").strip()
    if not registered_crop and target_mode != "auto" and request.form.get("profile"):
        try:
            prof = json.loads(request.form.get("profile")) or {}
            registered_crop = prof.get("crop_type", "")
        except Exception:
            pass

    try:
        from vit_inference import diagnose_leaf_vit
        result = diagnose_leaf_vit(
            image_path=image_path,
            lang=lang,
            registered_crop=registered_crop,
            original_filename=orig_name,
            query_text=request.form.get("query", "").strip(),
        )
        return jsonify(result)
    except Exception as error:
        import traceback
        logger.error("ViT diagnosis failed: %s", traceback.format_exc())
        return jsonify({"error": f"ViT diagnosis error: {repr(error)}", "error_code": "INFERENCE_ERROR"}), 500
    finally:
        if os.path.exists(image_path):
            os.remove(image_path)


@app.route("/static/audio_replies/<filename>")
def serve_audio_reply(filename):
    if os.environ.get("VERCEL"):
        return send_from_directory("/tmp/static/audio_replies", filename)
    else:
        static_dir = os.path.join(os.path.dirname(__file__), "static", "audio_replies")
        return send_from_directory(static_dir, filename)

def _optional_farmer_profile():
    tok = (request.headers.get("X-Farmer-Token") or "").strip()
    if not tok:
        auth = (request.headers.get("Authorization") or "").strip()
        if auth.lower().startswith("bearer "):
            tok = auth[7:].strip()
    if not tok:
        return None
    phone = storage.get_phone_for_farmer_token(tok)
    return storage.get_farmer(phone) if phone else None


@app.route("/api/market-price", methods=["GET"])
def market_price():
    farmer = _optional_farmer_profile()
    crop = request.args.get("crop", "").strip() or (str(farmer.get("crop_type") or "").strip() if farmer else "")
    location = request.args.get("location", "").strip() or (str(farmer.get("location") or "").strip() if farmer else "")
    district = request.args.get("district", "").strip() or (str(farmer.get("district") or "").strip() if farmer else "")
    market = request.args.get("market", "").strip()
    if not crop:
        return jsonify({"error": "Missing 'crop' query parameter"}), 400
    try:
        lat = float(request.args.get("lat"))
        lon = float(request.args.get("lon"))
    except (TypeError, ValueError):
        lat = float(farmer["latitude"]) if farmer and farmer.get("latitude") is not None else 14.4426
        lon = float(farmer["longitude"]) if farmer and farmer.get("longitude") is not None else 79.9865
    return jsonify(
        get_market_price(
            crop,
            lat=lat,
            lon=lon,
            location=location,
            district=district,
            market=market,
        )
    )


@app.route("/api/mandi/import-csv", methods=["POST"])
def mandi_import_csv():
    from market_price import import_mandi_csv_text

    csv_text = ""
    if "file" in request.files and request.files["file"]:
        raw_bytes = request.files["file"].read()
        csv_text = raw_bytes.decode("utf-8-sig", errors="replace")
    else:
        payload = request.get_json(silent=True) or {}
        csv_text = str(payload.get("csv_text") or "")

    res = import_mandi_csv_text(csv_text)
    if res.get("status") != "ok":
        return jsonify(res), 400
    return jsonify(res), 200


@app.route("/api/mandi-forecast", methods=["GET"])
def mandi_forecast():
    from mandi_forecast import get_mandi_forecast
    farmer = _optional_farmer_profile()
    default_crop = str(farmer.get("crop_type") or "").strip() if farmer else ""
    default_market = str(farmer.get("district") or "").strip() if farmer else ""
    crop = request.args.get("crop", "").strip() or default_crop or "Rice"
    market = request.args.get("market", "").strip() or default_market
    lang = request.args.get("lang", "").strip() or (str(farmer.get("preferred_language") or "en") if farmer else "en")
    try:
        days = int(request.args.get("days", 14))
    except (TypeError, ValueError):
        days = 14
    return jsonify(get_mandi_forecast(crop=crop, market=market, horizon=days, lang=lang))


@app.route("/api/analytics", methods=["GET"])
def analytics():    # Day 3 stretch — placeholder for query-logging aggregation
    return jsonify({"message": "Analytics not yet implemented (Day 3 stretch goal)"})

@app.route("/api/weather-alert", methods=["GET"])
def weather_alert():
    try:
        lat = float(request.args.get("lat"))
        lon = float(request.args.get("lon"))
    except (TypeError, ValueError):
        return jsonify({"error": "Missing or invalid 'lat'/'lon' query parameters"}), 400
    lang = request.args.get("lang", "en").strip()
    return jsonify(get_weather_alert(lat, lon, lang))


@app.route("/api/disease-risk-alert", methods=["GET", "POST"])
def disease_risk_alert():
    from disease_risk import evaluate_disease_risk

    if request.method == "POST":
        payload = request.get_json(silent=True) or {}
        lat_raw = payload.get("lat")
        lon_raw = payload.get("lon")
        crop = str(payload.get("crop", "")).strip()
        lang = str(payload.get("lang", "en")).strip()
        phone = normalize_phone(str(payload.get("phone", "")).strip())
        send_sms_flag = bool(payload.get("send_sms", False))
    else:
        lat_raw = request.args.get("lat")
        lon_raw = request.args.get("lon")
        crop = request.args.get("crop", "").strip()
        lang = request.args.get("lang", "en").strip()
        phone = normalize_phone(request.args.get("phone", "").strip())
        send_sms_flag = request.args.get("send_sms", "").lower() in {"1", "true", "yes"}

    try:
        lat = float(lat_raw)
        lon = float(lon_raw)
    except (TypeError, ValueError):
        return jsonify({"error": "Missing or invalid 'lat'/'lon' parameters"}), 400

    return jsonify(
        evaluate_disease_risk(
            latitude=lat,
            longitude=lon,
            crop=crop,
            lang=lang,
            phone=phone,
            send_sms_if_high=send_sms_flag,
        )
    )


@app.route("/api/auth/login-no-otp", methods=["POST"])
def login_no_otp():
    data = request.get_json(force=True) or {}
    phone = normalize_phone(data.get("phone", "").strip())
    if not phone:
        return jsonify({"error": "Missing 'phone' field"}), 400
        
    profile = get_profile(phone)
    if not profile:
        return jsonify({"error": "Account not found. Please Sign Up first."}), 404

    farmer_token = issue_farmer_session_token(phone)
    return jsonify({
        "status": "success",
        "new_user": False,
        "profile": profile,
        "farmer_token": farmer_token,
    })


@app.route("/api/auth/send-otp", methods=["POST"])
def send_otp():
    data = request.get_json(force=True) or {}
    phone = normalize_phone(data.get("phone", "").strip())
    if not phone:
        return jsonify({"error": "Missing 'phone' field"}), 400
        
    import secrets
    otp = f"{secrets.randbelow(900000) + 100000}"
    storage.save_otp(phone, otp, ttl_seconds=300)
    
    # Send actual SMS if twilio is set up
    sms_res = {}
    try:
        from sms_gateway import send_sms
        sms_res = send_sms(phone, f"🌾 Crop Decision Support OTP: {otp}. Use this code to log in securely.")
    except Exception as e:
        logger.warning("Twilio OTP SMS send error for phone=%s: %s", phone, e)
        sms_res = {"status": "failed", "error": str(e)}
        
    logger.info("OTP generated for phone=%s delivery_status=%s", phone, sms_res.get("status", "unknown"))
    return jsonify({
        "status": "sent" if sms_res.get("status") not in {"failed", "demo_skipped"} else "queued_demo",
        "delivery": sms_res.get("status", "unknown"),
    })

@app.route("/api/auth/verify-otp", methods=["POST"])
def verify_otp():
    data = request.get_json(force=True) or {}
    phone = normalize_phone(data.get("phone", "").strip())
    otp = data.get("otp", "").strip()
    if not phone or not otp:
        return jsonify({"error": "Missing 'phone' or 'otp' fields"}), 400
        
    if not storage.verify_and_consume_otp(phone, otp):
        return jsonify({"error": "Invalid or expired OTP code"}), 400
    
    # Check if profile exists
    from farmer_profile import get_profile
    profile = get_profile(phone)
    farmer_token = issue_farmer_session_token(phone)
    if profile:
        return jsonify({
            "status": "success",
            "new_user": False,
            "profile": profile,
            "farmer_token": farmer_token,
        })
    else:
        return jsonify({
            "status": "success",
            "new_user": True,
            "farmer_token": farmer_token,
        })


@app.route("/api/sos/broadcast", methods=["POST"])
def sos_broadcast():
    data = request.get_json(force=True) or {}
    is_bulk = bool(data.get("all_farmers") or isinstance(data.get("phones"), list))
    phone = normalize_phone(data.get("phone", "").strip())

    denied = authorize_farmer_or_admin(
        request,
        phone,
        action_name="sos_broadcast",
        is_bulk=is_bulk,
        rate_limit=3,
        window_seconds=300,
    )
    if denied:
        return denied

    event_type = data.get("event_type", "General Emergency").strip()
    lat = data.get("latitude", "unknown")
    lon = data.get("longitude", "unknown")
    location = data.get("location", "unknown")
    
    if not phone:
        return jsonify({"error": "Missing 'phone' field"}), 400
        
    broadcast_msg = (
        f"🚨 [SOS Crop Decision Support BROADCAST]\n"
        f"Farmer Mobile: {phone}\n"
        f"Emergency Event: {event_type}\n"
        f"📍 Location: {location}\n"
        f"🌐 GPS Coordinates: {lat}, {lon}\n"
        f"Status: Emergency assistance dispatched."
    )
    
    # Send SMS alert to farmer and regional officer (configured via .env)
    sms_res = {}
    officer_phone = (os.environ.get("OFFICER_PHONE") or os.environ.get("MEO_PHONE") or "").strip()
    try:
        from sms_gateway import send_sms
        sms_res = send_sms(phone, broadcast_msg)
        if officer_phone:
            send_sms(officer_phone, broadcast_msg)
    except Exception as e:
        logger.warning("SOS Broadcast Twilio SMS failure: %s", e)
        sms_res = {"error": str(e)}

    storage.log_call(
        farmer=phone,
        call_type="sos_broadcast",
        risk=event_type,
        outcome=sms_res.get("status", "dispatched"),
    )
    logger.info("SOS BROADCAST dispatched for farmer=%s event=%s", phone, event_type)
    return jsonify({
        "status": "dispatched",
        "message": "SOS broadcast successfully transmitted.",
        "officer_notified": bool(officer_phone),
        "details": sms_res
    })


@app.route("/api/sos/call-farmer", methods=["POST"])
def sos_call_farmer():
    data = request.get_json(force=True) or {}
    phone = normalize_phone(data.get("phone", "").strip())

    denied = authorize_farmer_or_admin(
        request,
        phone,
        action_name="sos_call_farmer",
        is_bulk=False,
        rate_limit=3,
        window_seconds=300,
    )
    if denied:
        return denied

    account_sid = os.environ.get("TWILIO_ACCOUNT_SID")
    auth_token = os.environ.get("TWILIO_AUTH_TOKEN")
    from_number = os.environ.get("TWILIO_PHONE_NUMBER") or os.environ.get("TWILIO_FROM_NUMBER")

    from sms_gateway import send_sms
    send_sms(phone, "🚨 [Crop Decision Support Emergency Call Alert]\nAn emergency voice assistance call has been placed to your number. Please answer immediately.")

    if not account_sid or not auth_token or not from_number:
        storage.log_call(farmer=phone, call_type="sos_call", risk="emergency", outcome="demo_simulator")
        return jsonify({
            "status": "demo",
            "message": "Twilio credentials missing. Running SOS simulator."
        })

    try:
        from twilio.rest import Client
        client = Client(account_sid, auth_token)
        twiml_url = f"{get_public_host_url().rstrip('/')}/api/sos/incoming-call"
        
        call = client.calls.create(
            url=twiml_url,
            to=phone,
            from_=from_number
        )
        storage.log_call(farmer=phone, call_type="sos_call", risk="emergency", outcome="triggered")
        return jsonify({
            "status": "triggered",
            "call_sid": call.sid,
            "message": "Outbound interactive SOS Emergency call placed successfully."
        })
    except Exception as e:
        logger.warning("SOS Twilio Outbound Call trigger failed: %s", e)
        return jsonify({"error": str(e)}), 500


@app.route("/api/sos/incoming-call", methods=["GET", "POST"])
def sos_incoming_call():
    from sos_flow import start_sos_call
    call_sid = request.values.get("CallSid") or "web_sos_session"
    twiml = start_sos_call(call_sid)
    return twiml, 200, {"Content-Type": "text/xml"}


@app.route("/api/sos/language-selected", methods=["GET", "POST"])
def sos_language_selected():
    from sos_flow import handle_sos_language_selection
    call_sid = request.values.get("CallSid") or "web_sos_session"
    digit = request.values.get("Digits", "1")
    phone = request.values.get("From")
    location = request.values.get("FromCity") or request.values.get("FromState") or "unknown"
    twiml = handle_sos_language_selection(call_sid, digit, phone, location)
    return twiml, 200, {"Content-Type": "text/xml"}


@app.route("/api/sos/disaster-selected", methods=["GET", "POST"])
def sos_disaster_selected():
    from sos_flow import handle_sos_disaster_selection
    call_sid = request.values.get("CallSid") or "web_sos_session"
    digit = request.values.get("Digits", "1")
    twiml, advisory_text, audio_url = handle_sos_disaster_selection(call_sid, digit, get_public_host_url())
    return twiml, 200, {"Content-Type": "text/xml"}


@app.route("/api/sos/web/start", methods=["POST"])
def sos_web_start():
    from sos_flow import start_sos_call
    data = request.get_json(silent=True) or {}
    session_id = data.get("session_id") or "web_sos_session"
    start_sos_call(session_id)
    
    welcome_text = "Welcome to the Crop Decision Support Emergency Assistance Portal. Press 1 for English. తెలుగు కోసం 2 నొక్కండి."
    audio_url = _safe_ivr_audio(welcome_text, "en")
    
    return jsonify({
        "session_sid": session_id,
        "text": welcome_text,
        "audio_url": audio_url,
        "language": "en",
        "is_finished": False
    })


@app.route("/api/sos/web/step", methods=["POST"])
def sos_web_step():
    data = request.get_json(force=True) or {}
    session_id = data.get("session_id") or "web_sos_session"
    digit = data.get("digit", "1")
    phone = normalize_phone(data.get("phone", ""))
    
    from sos_flow import get_sos_session, handle_sos_language_selection, handle_sos_disaster_selection
    session = get_sos_session(session_id)
    
    if not session:
        handle_sos_language_selection(session_id, digit, phone=phone)
        session = get_sos_session(session_id)
        lang = session.get("language", "en")
        
        prompt_text = (
            "దయచేసి మీరు ఎదుర్కొంటున్న అత్యవసర పరిస్థితిని ఎంచుకోండి. వరద కోసం 1 నొక్కండి, తుఫాను కోసం 2 నొక్కండి, కరువు కోసం 3 నొక్కండి, భారీ వర్షం కోసం 4 నొక్కండి, వడగాల్పుల కోసం 5 నొక్కండి, తెగుళ్ళ దాడి కోసం 6 నొక్కండి, ఇతర అత్యవసర పరిస్థితుల కోసం 7 నొక్కండి."
            if lang == "te" else
            "Please select the emergency you are facing. Press 1 for Flood, Press 2 for Cyclone, Press 3 for Drought, Press 4 for Heavy Rain, Press 5 for Heat Wave, Press 6 for Pest Attack, Press 7 for Other Emergency."
        )
        audio_url = _safe_ivr_audio(prompt_text, lang)
        
        return jsonify({
            "session_sid": session_id,
            "text": prompt_text,
            "audio_url": audio_url,
            "is_finished": False
        })
    else:
        twiml, advisory_text, audio_url = handle_sos_disaster_selection(session_id, digit, get_public_host_url())
        return jsonify({
            "session_sid": session_id,
            "text": advisory_text,
            "audio_url": audio_url,
            "is_finished": True
        })


@app.route("/api/farmer-profile", methods=["POST"])
def farmer_profile_create():
    data = request.get_json(silent=True) or {}
    phone = normalize_phone(data.get("phone", ""))
    if not phone:
        return jsonify({"error": "Missing 'phone' field"}), 400
    data["phone"] = phone
    saved = create_or_update_profile(phone, data)
    farmer_token = issue_farmer_session_token(phone)
    return jsonify({**saved, "farmer_token": farmer_token}), 200

@app.route("/api/farmer-profile/<phone>", methods=["GET"])
def farmer_profile_get(phone):
    profile = get_profile(phone)
    if not profile:
        return jsonify({"error": "Profile not found"}), 404
    farmer_token = issue_farmer_session_token(profile.get("phone") or phone)
    return jsonify({**profile, "farmer_token": farmer_token})


@app.route("/api/feedback", methods=["POST"])
def feedback_submit():
    data = request.get_json(force=True)
    query_id = data.get("query_id")
    rating = data.get("rating")
    if not query_id or rating is None:
        return jsonify({"error": "Missing 'query_id' or 'rating' field"}), 400
    entry = log_feedback(query_id, rating, data.get("comment", ""))
    return jsonify(entry)
@app.route("/api/crop-recommendation", methods=["GET"])
def crop_recommendation():
    try:
        lat = float(request.args.get("lat"))
        lon = float(request.args.get("lon"))
    except (TypeError, ValueError):
        return jsonify({"error": "Missing or invalid 'lat'/'lon' query parameters"}), 400
    
    soil_type = request.args.get("soil_type")
    water_availability = request.args.get("water_availability")
    irrigation_source = request.args.get("irrigation_source")
    try:
        soil_ph = float(request.args.get("soil_ph"))
    except (TypeError, ValueError):
        soil_ph = None

    lang = request.args.get("lang", "en").strip()

    return jsonify(recommend_crops(
        latitude=lat,
        longitude=lon,
        soil_type=soil_type,
        water_availability=water_availability,
        irrigation_source=irrigation_source,
        soil_ph=soil_ph,
        language=lang
    ))


@app.route("/api/crop-recommendation/detailed", methods=["POST"])
def crop_recommendation_detailed():
    data = request.get_json(force=True) or {}
    location = data.get("location", "unknown")
    land_size = data.get("land_size", "unknown")
    soil_type = data.get("soil_type", "unknown")
    water_resources = data.get("water_resources", "unknown")
    language = data.get("language", "en")
    selected_crops = data.get("selected_crops", ["Rice", "Groundnut", "Maize"])
    
    try:
        lat = float(data.get("lat", 17.6868))
        from crop_recommendation import _get_real_soil_ph
        soil_ph = _get_real_soil_ph(lat, float(data.get("lon", 83.2185)))
    except Exception:
        soil_ph = 6.5

    lang_label = "Telugu" if language == "te" else "English"

    system_prompt = (
        "You are an expert agricultural scientist advising Indian farmers. "
        f"Analyze and compare ONLY the following selected crops: {', '.join(selected_crops)}.\n"
        "Evaluate them using: soil pH, climate, season, water/irrigation, land size, and local market demand.\n"
        "You MUST return a valid JSON object with exactly three keys:\n"
        "1. \"comparison\": a list of objects, one for each selected crop, containing these exact fields:\n"
        "   - \"crop\": crop name\n"
        "   - \"suitability_score\": score out of 10 (decimal or float)\n"
        "   - \"soil_compatibility\": e.g. 'Highly Compatible' or explanation\n"
        "   - \"water_requirement\": e.g. 'Low' or 'High'\n"
        "   - \"climate_suitability\": e.g. 'Optimal temperature range'\n"
        "   - \"expected_investment\": e.g. '₹18,000/acre'\n"
        "   - \"expected_yield\": e.g. '2.4 tons/acre'\n"
        "   - \"expected_revenue\": e.g. '₹54,000/acre'\n"
        "   - \"expected_profit\": e.g. '₹36,000/acre'\n"
        "   - \"disease_risk\": e.g. 'Blast, Stem Borer'\n"
        "   - \"local_demand\": e.g. 'High' or 'Low'\n"
        "   - \"mandi_price\": e.g. '₹2,250/quintal'\n"
        "2. \"best_crop\": name of the single best crop option\n"
        "3. \"explanation\": a clear paragraph explaining why it is the best choice.\n\n"
        f"Write all text explanations ONLY in {lang_label}. Do NOT use markdown code blocks or formatting. Return ONLY the raw JSON object."
    )

    user_prompt = (
        f"Farmer Profile details:\n"
        f"- Location: {location}\n"
        f"- Land size: {land_size} acres\n"
        f"- Soil type: {soil_type}\n"
        f"- Soil pH (SoilGrids API real data): {soil_ph}\n"
        f"- Water resources: {water_resources}\n"
        f"- Crops to compare: {', '.join(selected_crops)}\n"
    )

    try:
        from groq import Groq
        groq_key = os.environ.get("GROQ_API_KEY", "")
        if groq_key:
            client = Groq(api_key=groq_key)
            res = client.chat.completions.create(
                model="qwen/qwen3.8-27b",
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                max_tokens=1000,
                temperature=0.2
            )
            content = res.choices[0].message.content.strip()
            import re
            content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()
            content = content.replace("```json", "").replace("```", "").strip()
            result = json.loads(content)
            return jsonify(result)
    except Exception as e:
        logger.warning("Groq detailed comparison failed: %s", e)

    # Documented CSV fallback via crop_advisor_service (no fabricated costs or unsuitable crops)
    import crop_advisor_service
    try:
        acres_val = float(land_size) if land_size not in (None, "", "unknown") else None
    except (TypeError, ValueError):
        acres_val = None
    report = crop_advisor_service.evaluate_advisor_crops(
        crops=selected_crops,
        district="",
        location="" if location == "unknown" else str(location),
        soil="" if soil_type == "unknown" else str(soil_type),
        season=str(data.get("season") or ""),
        water="" if water_resources == "unknown" else str(water_resources),
        soil_ph=soil_ph,
        acres=acres_val,
    )
    comparison = []
    for item in report["all_crops"]:
        econ = item["economics"]
        comparison.append({
            "crop": item["crop"],
            "suitability_score": round(item["suitability_score"] / 10.0, 1),
            "suitable": item["suitable"],
            "reason": item["reason"],
            "verification_status": item["verification_status"],
            "soil_compatibility": item["reason"] if item["suitable"] else "Excluded by suitability table",
            "water_requirement": item.get("water_requirement") or "—",
            "climate_suitability": item["zone"] or "—",
            "expected_investment": econ["cost_display"],
            "expected_yield": econ["yield_display"],
            "expected_revenue": econ["revenue_display"],
            "expected_profit": econ["profit_display"],
            "mandi_price": econ["price_display"],
        })
    best_item = report.get("best_crop")
    return jsonify({
        "comparison": comparison,
        "recommended_crops": report["recommended_crops"],
        "excluded_crops": report["excluded_crops"],
        "suitability_verification": report["suitability_verification"],
        "best_crop": best_item["crop"] if best_item else None,
        "explanation": (best_item["reason"] if best_item else "No selected crops match documented zone/season criteria."),
    })


@app.route("/api/field-health", methods=["GET"])
def field_health():
    try:
        lat = float(request.args.get("lat"))
        lon = float(request.args.get("lon"))
    except (TypeError, ValueError):
        return jsonify({"error": "Missing or invalid 'lat'/'lon' query parameters"}), 400
    field_id = request.args.get("field_id", "field_1")
    profile = {
        "crop_type": request.args.get("crop_type", ""),
        "soil_type": request.args.get("soil_type", ""),
        "soil_ph": request.args.get("soil_ph", ""),
        "water_availability": request.args.get("water_availability", ""),
        "irrigation_method": request.args.get("irrigation_method", ""),
        "land_size_acres": request.args.get("land_size_acres", ""),
    }
    return jsonify(get_field_health_report(lat, lon, field_id, profile))


def get_local_fallback_response(message, profile=None, lang="en", mandi_info=None):
    if not profile:
        profile = {}
    msg = message.lower().strip()
    response_language = "te" if lang == "te" or any("\u0c00" <= char <= "\u0c7f" for char in message) else "en"
    soil = str(profile.get("soil_type") or "").lower().strip()
    crop = str(profile.get("crop_type") or "").strip()

    def localized(english, telugu):
        return telugu if response_language == "te" else english

    def live_weather_answer():
        """Answer weather questions strictly from the farmer's saved coordinates or weather cache."""
        try:
            lat = profile.get("latitude")
            lon = profile.get("longitude")
            if lat is None or lon is None:
                return localized(
                    "Your farm location coordinates are not set yet. Please update your location in Edit Profile to get local weather.",
                    "మీ పొలం లొకేషన్ కోఆర్డినేట్లు ఇంకా నమోదు కాలేదు. స్థానిక వాతావరణం కోసం దయచేసి Edit Profile లో మీ గ్రామం/జిల్లా వివరాలు నమోదు చేయండి."
                )
            lat = float(lat)
            lon = float(lon)
            weather_data = get_weather_alert(lat, lon)
            if weather_data.get("error"):
                raise RuntimeError(weather_data["error"])

            forecast = weather_data.get("forecast", [])
            if not forecast:
                raise RuntimeError("No forecast returned")

            if "tomorrow" in msg:
                if len(forecast) > 1:
                    day = forecast[1]
                    probability = day.get("rain_prob", 0)
                    rainfall = day.get("rain_mm", 0)
                    if probability >= 60 or rainfall >= 5:
                        return localized(
                            f"Tomorrow has a {probability}% chance of rain, with about {rainfall} mm forecast. Avoid spraying pesticides if rain arrives.",
                            f"రేపు వర్షం పడే అవకాశం {probability}%; సుమారు {rainfall} మి.మీ. వర్షం అంచనా ఉంది. వర్షం వచ్చే అవకాశం ఉంటే పురుగుమందులు పిచికారీ చేయవద్దు."
                        )
                    return localized(
                        f"Tomorrow has only a {probability}% chance of rain, with about {rainfall} mm forecast. Irrigate only if your field needs it.",
                        f"రేపు వర్షం పడే అవకాశం కేవలం {probability}%; సుమారు {rainfall} మి.మీ. వర్షం అంచనా ఉంది. అవసరమైతేనే నీరు పెట్టండి."
                    )

            if "today" in msg or "ఇవాళ" in msg or "ఈరోజు" in msg:
                day = forecast[0]
                probability = day.get("rain_prob", 0)
                rainfall = day.get("rain_mm", 0)
                if probability >= 60 or rainfall >= 5:
                    return localized(
                        f"Today has a {probability}% chance of rain, with about {rainfall} mm forecast. Keep post-harvest crops in a dry place.",
                        f"ఈ రోజు వర్షం పడే అవకాశం {probability}%; సుమారు {rainfall} మి.మీ. వర్షం అంచనా ఉంది. కోత కోసిన పంటను పొడి ప్రదేశంలో ఉంచండి."
                    )
                return localized(
                    f"Today has only a {probability}% chance of rain, with about {rainfall} mm forecast. Suitable for field work.",
                    f"ఈ రోజు వర్షం పడే అవకాశం కేవలం {probability}%; సుమారు {rainfall} మి.మీ. వర్షం అంచనా ఉంది. పొలం పనులకు అనుకూలం."
                )

            total_rain = round(sum(day.get("rain_mm", 0) for day in forecast[:7]), 1)
            wet_days = sum(1 for day in forecast[:7] if day.get("rain_prob", 0) >= 50)
            current = weather_data.get("weather", {})
            recommendation = (
                "Postpone spraying if rain is expected, and schedule irrigation accordingly."
                if wet_days > 0 else
                "Weather is mostly dry. Irrigate as needed."
            )
            recommendation_te = (
                "వర్షాలు కురిసే అవకాశం ఉన్నందున మందుల పిచికారీని వాయిదా వేయండి మరియు తదనుగుణంగా నీటి పారుదల ప్రణాళిక చేయండి."
                if wet_days > 0 else
                "వాతావరణం ఎక్కువగా పొడిగా ఉంటుంది. అవసరాన్ని బట్టి నీరు పెట్టండి."
            )
            return localized(
                f"For your farm, it is currently {current.get('condition', 'unknown')} at "
                f"{current.get('temp_c', 'unknown')}°C. The next 7 days show about {total_rain} mm "
                f"of rain across {wet_days} likely rainy day(s). Recommendation: {recommendation}",
                f"మీ పొలం వద్ద ప్రస్తుతం {current.get('condition', 'తెలియదు')}, ఉష్ణోగ్రత "
                f"{current.get('temp_c', 'తెలియదు')}°C ఉంది. రాబోయే 7 రోజుల్లో సుమారు {total_rain} మి.మీ. "
                f"వర్షం, {wet_days} వర్షపు రోజులు ఉండే అవకాశం ఉంది. సూచన: {recommendation_te}"
            )
        except (TypeError, ValueError, RuntimeError):
            return localized(
                "The weather forecast is temporarily unavailable. Please try again shortly.",
                "వాతావరణ సూచన తాత్కాలికంగా అందుబాటులో లేదు. దయచేసి కొద్దిసేపటి తర్వాత మళ్లీ ప్రయత్నించండి."
            )

    import chat_service
    import chat_symptom_rules

    # 1. Live mandi questions (answer from real mandi data only, else state unavailable)
    if chat_service.is_mandi_question(msg):
        if mandi_info and mandi_info.get("direct_reply"):
            return mandi_info["direct_reply"]
        return chat_service.build_live_mandi_context(
            crop, str(profile.get("location") or ""), response_language
        )["direct_reply"]

    # 2. Prioritized symptom table (leaf curl vs blight spots vs wilting vs yellowing)
    symptom_hit = chat_symptom_rules.match_symptom_rule(message, crop=crop, lang=response_language)
    if symptom_hit:
        return symptom_hit["text"]

    # 3. Fertilizer questions
    if any(term in msg for term in ("fertilizer", "fertiliser", "urea", "ఎరువు", "ఎరువులు", "యూరియా")):
        return localized(
            "Apply fertiliser according to your soil-test result and crop stage; avoid applying it immediately before heavy rain. Confirm exact dosage with your local RSK / agriculture officer.",
            "నేల పరీక్ష ఫలితం మరియు పంట దశను బట్టి ఎరువులు వేయండి; భారీ వర్షానికి ముందు వేయవద్దు. ఖచ్చితమైన మోతాదుకు మీ స్థానిక RSK / వ్యవసాయ అధికారి సలహా తీసుకోండి."
        )

    # 4. Limited water recommendation (only mention farmer's soil if actually known)
    if "water" in msg and ("limited" in msg or "low" in msg or "scarce" in msg or "shortage" in msg):
        soil_clause = f" for your {soil} soil" if soil else ""
        return localized(
            f"With limited water, lower-water crops such as pulses, millets, or groundnut are generally safer options{soil_clause}. Check suitability for your district with your local RSK officer.",
            f"నీటి వసతి తక్కువగా ఉన్నప్పుడు పప్పుధాన్యాలు, చిరుధాన్యాలు లేదా వేరుశనగ తక్కువ నీటితో పండే ఎంపికలు. మీ జిల్లా అనుకూలత కోసం RSK అధికారిని సంప్రదించండి."
        )

    # 5. Weather/Rain questions use live Open-Meteo data for the saved farm location.
    if any(term in msg for term in ("rain", "weather", "forecast", "temperature", "humidity", "varsham", "vaatavaranam", "repu", "eroju", "వర్ష", "వాతావరణ", "రేపు", "ఈరోజు")):
        return live_weather_answer()

    # 6. Crop recommendation / sowing / cultivation questions (English + Tanglish + Telugu)
    if (
        (
            any(w in msg for w in ("crop", "land", "soil", "grow", "sow", "plant", "cultivat", "panta", "bhumi", "polam", "pandinch", "saagu", "పంట", "నేల", "భూమి", "పండించ", "పండిస్త", "వెయ్యాలి", "సాగు", "విత్త"))
            and any(w in msg for w in ("grow", "sow", "plant", "cultivat", "profit", "better", "recommend", "labham", "best", "suitable", "suit", "fits", "good", "which", "what", "when", "em", "enti", "edi", "chesthe", "manchidi", "epudu", "eppudu", "ఏది", "మంచి", "సరిపోత", "ఎప్పుడు", "పండించాలి", "పండిస్తే", "వెయ్యాలి"))
        )
        or any(tok in msg for tok in ("rabi", "kharif", "zaid", "రబీ", "ఖరీఫ్", "జైద్", "పండించాలి"))
    ):
        return chat_service.profile_aware_crop_recommendation_fallback(profile, response_language)

    # 7. Greetings
    if re.match(r"^(h+i+|h+e+l+o+|h+l+o+|h+e+y+|namasth?e+|namaska+ram+|vanakkam+|good\s+(morning|afternoon|evening|night))[\s!.,?]*$", msg) or any(
        w in {"helo", "hello", "hlo", "hi", "hii", "hey", "namaste", "namasthe", "namaskaram", "namaskaaram", "నమస్కారం", "నమస్తే", "హాయ్", "హలో"}
        for w in re.findall(r"[\w\u0c00-\u0c7f]+", msg)
    ):
        return localized(
            "Hello! I am your AI Assistant for A Multi-Factor Decision Support Framework for Optimizing Crop Selection and Farm Productivity. How can I help you today with your farming questions?",
            "నమస్కారం! నేను పంట ఎంపిక మరియు వ్యవసాయ ఉత్పాదకత నిర్ణయ సహాయ AIని. మీ వ్యవసాయ ప్రశ్నలకు ఎలా సహాయం చేయగలను?"
        )

    # 8. Truncated 1-word voice fragment guard (e.g. "when", "what", "ఎప్పుడు")
    clean_tokens = re.findall(r"[\w\u0c00-\u0c7f]+", msg)
    if len(clean_tokens) == 1 and clean_tokens[0] in {"when", "what", "where", "why", "how", "which", "who", "can", "should", "tell", "is", "ఎప్పుడు", "ఏది", "ఎలా", "ఎక్కడ", "ఎందుకు"}:
        crop_hint = crop or ("పత్తి / వరి" if response_language == "te" else "Cotton / Paddy")
        return localized(
            f"It looks like only '{message}' was captured. Please ask your full question — for example: 'When should I sow {crop_hint}?', 'Why are leaves curling?', or 'Today weather and spray advice'.",
            f"మీరు చెప్పిన '{message}' ఒక్క పదమే నమోదైంది. దయచేసి పూర్తి ప్రశ్న అడగండి — ఉదాహరణకు: '{crop_hint} ఎప్పుడు విత్తాలి?', 'ఆకులు ఎందుకు ముడుచుకుంటున్నాయి?', లేదా 'ఈరోజు వాతావరణం ఎలా ఉంది?'"
        )

    return localized(
        "Please ask a full question about your crop, sowing time, leaf symptoms (spots, curl, wilt), weather, or mandi prices — for example: 'Which crop suits my soil in Rabi?' or 'How do I treat Bacterial Blight?'.",
        "దయచేసి మీ పంట, విత్తే సమయం, ఆకు లక్షణాలు (మచ్చలు, ముడుత, వడలు), వాతావరణం లేదా మార్కెట్ ధరల గురించి పూర్తి ప్రశ్న అడగండి."
    )


@app.route("/api/rag-status", methods=["GET"])
def rag_status():
    from rag_engine import get_rag_status
    return jsonify(get_rag_status())


@app.route("/api/chat", methods=["POST"])
def chat_query():
    import re
    import chat_service
    import chat_symptom_rules
    from rag_engine import get_rag_status, is_live_weather_or_profile_query, retrieve_knowledge

    data = request.get_json(force=True) or {}
    message = data.get("message", "").strip()
    history = data.get("history", [])
    requested_language = data.get("lang", "en").lower()
    if requested_language not in {"en", "te"}:
        requested_language = "en"
    if any("\u0c00" <= char <= "\u0c7f" for char in message):
        requested_language = "te"

    if not message:
        return jsonify({"error": "Missing 'message' field"}), 400

    # Resolve authoritative farmer profile from SQLite (or logged-in session token); no silent defaults
    profile = chat_service.resolve_authoritative_chat_profile(data, request.headers)
    effective_profile = dict(profile)
    if not str(effective_profile.get("season") or "").strip():
        stated_season = chat_service.extract_stated_season(message, history)
        if stated_season:
            effective_profile["season"] = stated_season

    weather_summary = "Live weather unavailable for this request."
    forecast_summary = "Forecast data unavailable."
    try:
        lat_raw = profile.get("latitude")
        lon_raw = profile.get("longitude")
        if lat_raw is not None and lon_raw is not None:
            lat, lon = float(lat_raw), float(lon_raw)
            weather_data = get_weather_alert(lat, lon)
            if not weather_data.get("error"):
                current_weather = weather_data.get("weather", {})
                weather_summary = (
                    f"{current_weather.get('condition', 'Unknown')}, "
                    f"{current_weather.get('temp_c', 'unknown')}°C, "
                    f"humidity {current_weather.get('humidity', 'unknown')}%."
                )
                forecast = weather_data.get("forecast", [])
                if forecast:
                    forecast_lines = []
                    for idx, day in enumerate(forecast[:7]):
                        day_name = "Today" if idx == 0 else ("Tomorrow" if idx == 1 else day.get("date", f"Day {idx}"))
                        forecast_lines.append(
                            f"- {day_name}: Temp {day.get('temp_min_c', 'unknown')}-{day.get('temp_max_c', 'unknown')}°C, "
                            f"Rain Prob {day.get('rain_prob', 0)}%, Rain {day.get('rain_mm', 0)} mm."
                        )
                    forecast_summary = "\n".join(forecast_lines)
    except (TypeError, ValueError):
        pass

    crop_name = str(profile.get("crop_type") or "").strip()
    loc_name = str(profile.get("location") or "").strip()
    mandi_info = chat_service.build_live_mandi_context(crop_name, loc_name, requested_language)
    mandi_context = mandi_info["context_line"]

    rag_stat = get_rag_status()
    rag_res = retrieve_knowledge(message, top_k=4)
    chunks = rag_res.get("chunks", [])
    live_query = is_live_weather_or_profile_query(message, history=history)
    symptom_hit = chat_symptom_rules.match_symptom_rule(message, crop=crop_name, lang=requested_language)
    citations = [
        {"source": c["source"], "page": c["page"], "score": c["score"], "excerpt": c["text"][:160]}
        for c in chunks
    ]

    # Answer live mandi questions strictly from real live data (or state unavailable) without fabricating prices
    if chat_service.is_mandi_question(message) and not mandi_info["has_live"]:
        return jsonify({
            "reply": mandi_info["direct_reply"],
            "citations": [],
            "rag_used": False,
            "source_mode": "mandi_unavailable",
            "rag_status_text": rag_stat["status_text"],
            "indexed_documents": rag_stat["indexed_documents"],
        })

    # If a 1-word truncated voice fragment (e.g. "When") arrived without any matchable topic/symptom/greeting,
    # clarify gently instead of dumping developer "indexed documents: 0" setup text.
    msg_tokens = re.findall(r"[\w\u0c00-\u0c7f]+", message.lower())
    ambig_single_words = {"when", "what", "where", "why", "how", "which", "who", "can", "should", "tell", "is", "ఎప్పుడు", "ఏది", "ఎలా", "ఎక్కడ", "ఎందుకు"}
    if len(msg_tokens) == 1 and msg_tokens[0] in ambig_single_words and not chunks and not live_query and not symptom_hit:
        clarify = get_local_fallback_response(message, effective_profile, requested_language, mandi_info=mandi_info)
        return jsonify({
            "reply": clarify,
            "citations": [],
            "rag_used": False,
            "source_mode": "clarify_short_query",
            "rag_status_text": rag_stat["status_text"],
            "indexed_documents": rag_stat["indexed_documents"],
        })

    rag_section = ""
    if chunks:
        formatted = [f"[{idx}] (Source: {c['source']}, Page {c['page']}): {c['text']}" for idx, c in enumerate(chunks, 1)]
        rag_section = (
            "RETRIEVED ICAR / ANGRAU KNOWLEDGE EXCERPTS:\n"
            + "\n".join(formatted)
            + "\n\nRAG CITATION RULES:\n"
            "- Answer using ONLY the retrieved excerpts above (and farmer profile/weather if applicable).\n"
            "- Always include exact citations as [Source: filename.pdf, Page N].\n\n"
        )
    elif symptom_hit:
        rag_section = (
            f"MATCHED SYMPTOM REFERENCE RULE ({symptom_hit['rule_name']}):\n"
            f"{symptom_hit['text']}\n"
            "- Do NOT invent chemical dosages not present in retrieved sources.\n\n"
        )
    else:
        rag_section = (
            "KNOWLEDGE BASE NOTE:\n"
            "- No local ICAR/ANGRAU PDF chunks matched this query; answer helpfully using the farmer's SQLite profile, zone suitability summary, Open-Meteo weather/forecast, and sound agronomy.\n"
            "- NEVER mention 'indexed documents: 0', internal file paths, or developer setup commands to the farmer.\n"
            "- NEVER invent pesticide dosages; advise confirming chemical doses with the local RSK officer.\n\n"
        )

    system_prompt = chat_service.build_chat_system_prompt(
        profile=effective_profile,
        requested_language=requested_language,
        rag_section=rag_section,
        weather_summary=weather_summary,
        forecast_summary=forecast_summary,
        mandi_context=mandi_context,
    )

    messages = [{"role": "system", "content": system_prompt}]
    for msg in history:
        messages.append({"role": msg.get("role"), "content": msg.get("content")})
    messages.append({"role": "user", "content": message})

    source_mode = "rag" if chunks else ("symptom_rule" if symptom_hit else "live_weather_profile")
    try:
        from groq import Groq
        groq_key = os.environ.get("GROQ_API_KEY", "")
        if groq_key:
            client = Groq(api_key=groq_key)
            reply = ""
            last_llm_err = None
            for model_id in ("qwen/qwen3.8-27b", "llama-3.3-70b-versatile", "llama-3.1-8b-instant"):
                try:
                    res = client.chat.completions.create(
                        model=model_id,
                        messages=messages,
                        max_tokens=500,
                        temperature=0.2,
                        timeout=8.0,
                    )
                    candidate = (res.choices[0].message.content or "").strip()
                    candidate = re.sub(r"<think>.*?</think>", "", candidate, flags=re.DOTALL)
                    candidate = re.sub(r"&lt;think&gt;.*?&lt;/think&gt;", "", candidate, flags=re.DOTALL)
                    candidate = re.sub(r"(?i)^(thinking process|thought process|here's a thinking process|reasoning|analysis|thought):?.*?(?=\b[A-Za-z0-9]|$)", "", candidate, flags=re.DOTALL)
                    candidate = re.sub(r"<think>|&lt;think&gt;|</think>|&lt;/think&gt;", "", candidate).strip()
                    if candidate:
                        reply = candidate
                        break
                except Exception as inner_exc:
                    last_llm_err = inner_exc
            if not reply:
                raise last_llm_err or Exception("Empty response returned from model")
        else:
            raise Exception("Missing Groq API Key")
    except Exception as e:
        logger.warning("Chatbot query failed, using fallback: %s", e)
        if chunks:
            top_c = chunks[0]
            reply = (
                f"ఆధారంగా ({top_c['source']}, పేజీ {top_c['page']}): {top_c['text']}"
                if requested_language == "te" else
                f"From {top_c['source']} (Page {top_c['page']}): {top_c['text']}"
            )
            source_mode = "rag_excerpt_fallback"
        elif symptom_hit:
            reply = symptom_hit["text"]
            source_mode = "symptom_rule_fallback"
        else:
            reply = get_local_fallback_response(message, effective_profile, requested_language, mandi_info=mandi_info)
            source_mode = "rule_based_fallback"

    reply = re.sub(r"<think>.*?</think>", "", reply, flags=re.DOTALL)
    reply = re.sub(r"&lt;think&gt;.*?&lt;/think&gt;", "", reply, flags=re.DOTALL)
    reply = re.sub(r"<think>|&lt;think&gt;|</think>|&lt;/think&gt;", "", reply)
    reply = reply.strip()

    from rag_engine import enforce_pesticide_guardrails
    guard_res = enforce_pesticide_guardrails(reply, chunks, lang=requested_language)
    reply = guard_res["text"]
    emb_info = {
        "embedding_backend": rag_res.get("embedding_backend", "not_initialized"),
        "warning": rag_res.get("embedding_warning", ""),
    }

    try:
        storage.log_query(
            farmer_phone=str((profile or {}).get("phone") or ""),
            channel="chat",
            question=message,
            answer_preview=reply[:300],
            language=requested_language,
            sources=citations if chunks else [],
        )
    except Exception as log_exc:
        logger.warning("Failed to log chat query: %s", log_exc)

    return jsonify({
        "reply": reply,
        "citations": citations if chunks else [],
        "rag_used": bool(chunks),
        "source_mode": source_mode,
        "rag_status_text": rag_stat["status_text"],
        "indexed_documents": rag_stat["indexed_documents"],
        "guardrail_triggered": guard_res["guardrail_triggered"],
        "embedding_backend": emb_info["embedding_backend"],
        "embedding_warning": emb_info["warning"],
    })


@app.route("/api/trigger-alerts", methods=["POST"])
def trigger_alerts():
    data = request.get_json(force=True) or {}
    is_bulk = bool(data.get("all_farmers") or isinstance(data.get("phones"), list))
    phone = normalize_phone(data.get("phone", "").strip())

    denied = authorize_farmer_or_admin(
        request,
        phone,
        action_name="trigger_alerts",
        is_bulk=is_bulk,
        rate_limit=5,
        window_seconds=300,
    )
    if denied:
        return denied

    if is_bulk:
        return jsonify({"error": "Use /api/admin/trigger-alerts with ADMIN_TOKEN for bulk alerts."}), 400
    if not phone:
        return jsonify({"error": "Missing 'phone' parameter"}), 400
        
    profile = get_profile(phone)
    if not profile:
        return jsonify({"error": "Farmer profile not found"}), 404
        
    try:
        lat = float(profile.get("latitude", 14.4426))
        lon = float(profile.get("longitude", 79.9865))
    except (TypeError, ValueError):
        lat, lon = 14.4426, 79.9865
    lang = profile.get("preferred_language", "en")
    weather_data = get_weather_alert(lat, lon, lang)
    
    from sms_gateway import dispatch_severe_weather_alert
    result = dispatch_severe_weather_alert(
        phone=phone,
        crop=profile.get("crop_type", "Rice"),
        location=profile.get("location", "farm"),
        weather_data=weather_data
    )
    storage.log_call(
        farmer=phone,
        call_type="weather_alert",
        risk=result.get("alert_type", ""),
        outcome=result.get("status", ""),
        language=lang,
    )
    return jsonify(result)


@app.route("/api/send-sms-advisory", methods=["POST"])
def send_sms_advisory():
    denied = require_admin_token(request)
    if denied:
        return denied
    data = request.get_json(force=True)
    phone = data.get("phone")
    message = data.get("message")
    if not phone or not message:
        return jsonify({"error": "Missing 'phone' or 'message' field"}), 400
    try:
        result = send_sms(phone, message)
        return jsonify(result)
    except Exception as e:
        logger.warning("send-sms-advisory failed: %s", e)
        return jsonify({"error": str(e)}), 500
@app.route("/api/voice-advisory", methods=["POST"])
def voice_advisory():
    """
    Twilio calls this when placing an outbound advisory call.
    Speaks the advisory message and then hangs up cleanly.
    """
    response = VoiceResponse()
    response.say(
        "Welcome to Crop Decision Support Helpline. Your latest crop advisory is: "
        "apply copper based fungicide for early blight, and avoid overhead watering.",
        voice="alice",
        language="en-IN",
    )
    response.hangup()
    return str(response), 200, {"Content-Type": "text/xml"}
@app.route("/api/ivr/trigger-outbound", methods=["POST"])
def ivr_trigger_outbound():
    data = request.get_json(force=True) or {}
    is_bulk = bool(data.get("all_farmers") or isinstance(data.get("phones"), list))
    phone = normalize_phone(data.get("phone", "").strip())

    denied = authorize_farmer_or_admin(
        request,
        phone,
        action_name="ivr_trigger_outbound",
        is_bulk=is_bulk,
        rate_limit=3,
        window_seconds=300,
    )
    if denied:
        return denied

    if not phone:
        return jsonify({"error": "Missing 'phone' field"}), 400
        
    try:
        from twilio.rest import Client
        account_sid = os.environ.get("TWILIO_ACCOUNT_SID")
        auth_token = os.environ.get("TWILIO_AUTH_TOKEN")
        from_number = os.environ.get("TWILIO_FROM_NUMBER") or os.environ.get("TWILIO_PHONE_NUMBER")
        
        if not account_sid or not auth_token or not from_number:
            storage.log_call(farmer=phone, call_type="ivr_outbound", outcome="demo_simulator")
            return jsonify({"status": "demo", "message": "Twilio credentials missing. Running simulator."})
            
        client = Client(account_sid, auth_token)
        twiml_url = f"{get_public_host_url().rstrip('/')}/api/ivr/incoming-call"
        
        call = client.calls.create(
            url=twiml_url,
            to=phone,
            from_=from_number
        )
        storage.log_call(farmer=phone, call_type="ivr_outbound", outcome="triggered")
        return jsonify({
            "status": "triggered",
            "call_sid": call.sid,
            "message": "Outbound interactive IVR call queued successfully."
        })
    except Exception as e:
        logger.warning("Outbound IVR trigger failed: %s", e)
        return jsonify({"error": str(e)}), 500


@app.route("/api/ivr/incoming-call", methods=["GET", "POST"])
@require_twilio_signature
def ivr_incoming_call():
    twiml = start_call()
    return twiml, 200, {"Content-Type": "text/xml"}


@app.route("/api/ivr/language-selected", methods=["GET", "POST"])
@require_twilio_signature
def ivr_language_selected():
    call_sid = request.values.get("CallSid")
    digit = request.values.get("Digits", "1")
    phone = request.values.get("From")
    location = request.values.get("FromCity") or request.values.get("FromState") or "unknown"
    twiml = handle_language_selection_twilio(call_sid, digit, phone, location)
    return twiml, 200, {"Content-Type": "text/xml"}


@app.route("/api/ivr/answer-received", methods=["GET", "POST"])
@require_twilio_signature
def ivr_answer_received():
    call_sid = request.values.get("CallSid")
    digit = request.values.get("Digits")
    twiml = handle_answer_twilio(call_sid, digit)
    return twiml, 200, {"Content-Type": "text/xml"}


# Web-based Call Simulator Endpoints
def _safe_ivr_audio(text, language):
    """Keep the IVR transcript usable even if the TTS provider is unavailable."""
    try:
        return synthesize_speech_data_url(text, language)
    except Exception as error:
        logger.warning("IVR TTS generation failed: %s", error)
        return None


@app.route("/api/tts", methods=["POST"])
def text_to_speech_endpoint():
    """Synthesize genuine Telugu or English speech via gTTS without skipping non-ASCII script."""
    data = request.get_json(force=True, silent=True) or {}
    text = str(data.get("text") or "").strip()
    preferred_lang = str(data.get("lang") or "auto").strip().lower()
    if not text:
        return jsonify({"error": "No text provided for speech synthesis.", "audio_url": None}), 400
    try:
        payload = synthesize_speech_payload(text, language=preferred_lang)
        return jsonify({
            "audio_url": payload["audio_url"],
            "language": payload["language"],
            "spoken_text": payload["spoken_text"],
            "chunks": payload["chunks"],
            "provider": payload["provider"],
        })
    except Exception as exc:
        logger.warning("/api/tts generation failed: %s", exc)
        from tts import detect_tts_language, preprocess_tts_text
        det_lang = detect_tts_language(text, preferred_lang)
        return jsonify({
            "audio_url": None,
            "language": det_lang,
            "spoken_text": preprocess_tts_text(text, det_lang),
            "provider": "unavailable",
            "fallback": "browser_or_text",
            "error": str(exc),
        })


@app.route("/api/ivr/web/start", methods=["POST"])
def ivr_web_start():
    try:
        data = request.get_json(force=True) or {}
    except Exception:
        data = {}
    session_id = data.get("session_id") or data.get("session_sid") or uuid.uuid4().hex
    mode = data.get("mode") or get_default_ivr_mode()
    
    welcome_text = "Welcome to Crop Decision Support Helpline. For English, press 1. For Telugu, press 2."
    audio_url = _safe_ivr_audio(welcome_text, "en")
    
    return jsonify({
        "session_sid": session_id,
        "session_id": session_id,
        "mode": mode,
        "text": welcome_text,
        "audio_url": audio_url,
        "language": "en",
        "profile": {},
        "is_finished": False
    })


@app.route("/api/ivr/web/step", methods=["POST"])
def ivr_web_step():
    # Support both JSON payloads and URL-encoded forms
    if request.is_json or request.content_type == "application/json":
        try:
            data = request.get_json(force=True) or {}
        except Exception:
            data = {}
    else:
        data = request.form or {}
        
    session_id = data.get("session_sid") or data.get("session_id") or request.form.get("session_id")
    digit = data.get("digit") or data.get("Digits") or request.form.get("digit")
    
    if not session_id:
        return jsonify({"error": "Missing 'session_id' or 'session_sid'"}), 400

    session = get_session(session_id)
    if not session:
        # Initial language selection
        phone = data.get("phone") or request.form.get("phone")
        lat = data.get("lat") or request.form.get("lat")
        lon = data.get("lon") or request.form.get("lon")
        mode = data.get("mode") or request.form.get("mode")
        try:
            lat = float(lat) if lat else None
            lon = float(lon) if lon else None
        except Exception:
            lat, lon = None, None
            
        welcome_text = handle_language_selection(session_id, digit, phone=phone, lat=lat, lon=lon, mode=mode)
        session = get_session(session_id)
        audio_url = _safe_ivr_audio(welcome_text, session.get("language", "en"))
        return jsonify({
            "session_sid": session_id,
            "session_id": session_id,
            "mode": session.get("mode", "adaptive"),
            "text": welcome_text,
            "audio_url": audio_url,
            "language": session.get("language", "en"),
            "profile": session.get("answers", {}),
            "is_finished": False
        })
        
    if digit:
        response_text, is_finished = handle_dtmf_input(session_id, digit)
        session = get_session(session_id)
        audio_url = _safe_ivr_audio(response_text, session.get("language", "en"))
        adaptive_state = session.get("adaptive") or {}
        return jsonify({
            "session_sid": session_id,
            "session_id": session_id,
            "mode": session.get("mode", "adaptive"),
            "text": response_text,
            "audio_url": audio_url,
            "language": session.get("language", "en"),
            "profile": session.get("answers", {}),
            "adaptive": {
                "crop": adaptive_state.get("crop"),
                "questions_asked": len(adaptive_state.get("asked_questions", [])),
                "posteriors": adaptive_state.get("posteriors"),
                "outcome": session.get("outcome"),
            } if session.get("mode") == "adaptive" else None,
            "sms_result": session.get("sms_result"),
            "is_finished": is_finished
        })
        
# Host Frontend Static Files directly from Flask
@app.route("/")
def serve_frontend_index():
    root_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    return send_from_directory(root_dir, "index.html")


@app.route("/<path:path>")
def serve_frontend_files(path):
    root_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    # Check if the file exists in the root folder
    if os.path.exists(os.path.join(root_dir, path)):
        return send_from_directory(root_dir, path)
    
    # Fallback to static folder
    static_dir = os.path.join(os.path.dirname(__file__), "static")
    if os.path.exists(os.path.join(static_dir, path)):
        return send_from_directory(static_dir, path)
        
    return "Not Found", 404


if __name__ == "__main__":
    app.run(debug=False, port=5000)
