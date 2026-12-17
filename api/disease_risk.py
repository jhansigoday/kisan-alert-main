"""
api/disease_risk.py — Weather-based crop disease risk assessment using Open-Meteo
data and documented thresholds in disease_risk_rules.yaml. Dispatches high-risk
alerts via existing Twilio SMS gateway when requested and configured.
"""

import os
import yaml

from weather_alert import get_weather_alert

RULES_PATH = os.path.join(os.path.dirname(__file__), "disease_risk_rules.yaml")

_RISK_RANK = {"Low": 0, "Medium": 1, "High": 2}
_RISK_TE = {"Low": "తక్కువ ముప్పు", "Medium": "మధ్యస్థ ముప్పు", "High": "అధిక ముప్పు"}


def load_disease_risk_rules() -> list:
    with open(RULES_PATH, "r", encoding="utf-8") as f:
        doc = yaml.safe_load(f) or {}
    return doc.get("rules", [])


def _evaluate_rule(rule: dict, temp_c: float, humidity: float, rain_7d_mm: float, wet_days: int, lang: str) -> dict:
    th = rule.get("thresholds", {})
    t_min = float(th.get("temp_min_c", 15))
    t_max = float(th.get("temp_max_c", 35))
    hum_med = float(th.get("humidity_medium_pct", 70))
    hum_high = float(th.get("humidity_high_pct", 82))
    rain_med = float(th.get("rain_7d_medium_mm", 15))
    rain_high = float(th.get("rain_7d_high_mm", 45))
    wet_high = int(th.get("wet_days_high", 3))

    temp_favorable = t_min <= temp_c <= t_max
    hum_is_high = humidity >= hum_high
    hum_is_med = humidity >= hum_med
    rain_is_high = rain_7d_mm >= rain_high or wet_days >= wet_high
    rain_is_med = rain_7d_mm >= rain_med or wet_days >= 1

    factors_en = []
    factors_te = []
    if temp_favorable:
        factors_en.append(f"Temperature {temp_c:.1f}°C is within favorable {t_min:.0f}–{t_max:.0f}°C band")
        factors_te.append(f"ఉష్ణోగ్రత {temp_c:.1f}°C అనుకూలమైన {t_min:.0f}–{t_max:.0f}°C పరిధిలో ఉంది")
    if hum_is_high:
        factors_en.append(f"High humidity ({humidity:.0f}% ≥ {hum_high:.0f}%)")
        factors_te.append(f"అధిక తేమ ({humidity:.0f}% ≥ {hum_high:.0f}%)")
    elif hum_is_med:
        factors_en.append(f"Elevated humidity ({humidity:.0f}% ≥ {hum_med:.0f}%)")
        factors_te.append(f"పెరిగిన తేమ ({humidity:.0f}% ≥ {hum_med:.0f}%)")
    if rain_is_high:
        factors_en.append(f"Heavy 7-day rain forecast ({rain_7d_mm:.1f} mm across {wet_days} wet day(s))")
        factors_te.append(f"7 రోజుల్లో అధిక వర్ష సూచన ({rain_7d_mm:.1f} మి.మీ., {wet_days} రోజులు)")
    elif rain_is_med:
        factors_en.append(f"Rain expected ({rain_7d_mm:.1f} mm across {wet_days} day(s))")
        factors_te.append(f"వర్ష సూచన ({rain_7d_mm:.1f} మి.మీ., {wet_days} రోజులు)")

    if temp_favorable and (hum_is_high or rain_is_high) and (hum_is_med and (rain_is_med or hum_is_high)):
        risk_level = "High"
    elif (temp_favorable and (hum_is_med or rain_is_med)) or (hum_is_high and rain_is_high):
        risk_level = "Medium"
    else:
        risk_level = "Low"
        if not factors_en:
            factors_en.append(f"Weather ({temp_c:.1f}°C, {humidity:.0f}% RH, {rain_7d_mm:.1f} mm/7d) is outside peak infection thresholds")
            factors_te.append(f"ప్రస్తుత వాతావరణం ({temp_c:.1f}°C, {humidity:.0f}% తేమ, {rain_7d_mm:.1f} మి.మీ./7రో) తెగులు వ్యాప్తికి అనుకూలంగా లేదు")

    advice_map = rule.get("advice", {})
    level_advice = advice_map.get(risk_level, {})

    return {
        "rule_id": rule.get("id"),
        "crop": rule.get("crop"),
        "disease_en": rule.get("disease_en"),
        "disease_te": rule.get("disease_te"),
        "disease": rule.get("disease_te") if lang == "te" else rule.get("disease_en"),
        "risk_level": risk_level,
        "risk_level_te": _RISK_TE[risk_level],
        "triggered_factors": factors_te if lang == "te" else factors_en,
        "advice_en": level_advice.get("en", ""),
        "advice_te": level_advice.get("te", ""),
        "advice": level_advice.get("te" if lang == "te" else "en", ""),
        "source_reference": rule.get("source_reference", ""),
    }


def evaluate_disease_risk(
    latitude: float,
    longitude: float,
    crop: str = "",
    lang: str = "en",
    phone: str = "",
    send_sms_if_high: bool = False,
) -> dict:
    """Evaluate documented weather-disease risk rules against Open-Meteo data."""
    weather_data = get_weather_alert(latitude, longitude, lang=lang)
    curr = weather_data.get("weather") or {}
    if weather_data.get("unavailable") or not curr:
        return {
            "crop": crop or "General",
            "crop_matched_rules": False,
            "weather_mode": "unavailable",
            "weather_source": "Open-Meteo unavailable",
            "weather_metrics": {},
            "overall_risk": "Unavailable",
            "overall_risk_te": "అందుబాటులో లేదు",
            "alerts": [],
            "sms_dispatch": None,
            "error": weather_data.get("error", "Weather feed temporarily unavailable"),
        }

    is_live = not bool(weather_data.get("error"))
    forecast = weather_data.get("forecast", [])

    temp_c = float(curr.get("temp_c", 29.0))
    humidity = float(curr.get("humidity", 65.0))
    rain_7d_mm = float(sum(float(d.get("rain_mm", 0) or 0) for d in forecast[:7]))
    wet_days = int(sum(1 for d in forecast[:7] if float(d.get("rain_mm", 0) or 0) >= 2.0 or float(d.get("rain_prob", 0) or 0) >= 60))

    rules = load_disease_risk_rules()
    crop_norm = (crop or "").strip().lower()
    matched_rules = [
        r for r in rules
        if crop_norm and any(alias in crop_norm or crop_norm in alias for alias in r.get("aliases", [r.get("crop", "").lower()]))
    ]
    crop_matched = bool(matched_rules)
    target_rules = matched_rules if matched_rules else rules[:4]

    alerts = [
        _evaluate_rule(r, temp_c, humidity, rain_7d_mm, wet_days, lang)
        for r in target_rules
    ]
    alerts.sort(key=lambda a: _RISK_RANK.get(a["risk_level"], 0), reverse=True)
    overall_risk = alerts[0]["risk_level"] if alerts else "Low"

    sms_dispatch = None
    high_alerts = [a for a in alerts if a["risk_level"] == "High"]
    if send_sms_if_high and high_alerts and phone:
        top = high_alerts[0]
        sms_body = (
            f"🌾 Crop Decision Support HIGH Disease Risk Alert ({top['crop']} - {top['disease_en']} / {top['disease_te']}):\n"
            f"Weather: {temp_c:.1f}C, {humidity:.0f}% RH, {rain_7d_mm:.1f}mm/7d.\n"
            f"Advice (EN): {top['advice_en']}\n"
            f"సలహా (TE): {top['advice_te']}"
        )
        from sms_gateway import _client as twilio_client, send_sms
        if twilio_client is None:
            sms_dispatch = {
                "attempted": False,
                "status": "twilio_not_configured",
                "message": "High-risk SMS ready, but TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN are not configured in .env.",
                "preview": sms_body,
            }
        else:
            res = send_sms(phone, sms_body)
            sms_dispatch = {"attempted": True, **res}

    return {
        "crop": crop or "General",
        "crop_matched_rules": crop_matched,
        "weather_mode": "live" if is_live else "fallback",
        "weather_source": weather_data.get("source", "Open-Meteo fallback"),
        "weather_metrics": {
            "temp_c": round(temp_c, 1),
            "humidity_pct": round(humidity, 1),
            "rain_7d_mm": round(rain_7d_mm, 1),
            "wet_days_7d": wet_days,
        },
        "overall_risk": overall_risk,
        "overall_risk_te": _RISK_TE[overall_risk],
        "alerts": alerts,
        "sms_dispatch": sms_dispatch,
    }
