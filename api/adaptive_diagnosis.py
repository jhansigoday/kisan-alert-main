"""
adaptive_diagnosis.py — Bayesian Expected Information Gain (EIG) adaptive
keypad symptom interview for Kisan Alert voice/IVR diagnosis.

Maintains a probability distribution over candidate catalog diseases (including
Healthy) for a crop, updates after each keypad answer with configurable
wrong-answer noise, selects the most informative next question via EIG,
stops at a confidence threshold or max questions, and refers uncertain cases
to a local agricultural extension officer.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import math
import os
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_API_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(_API_DIR, ".."))
DEFAULT_SYMPTOM_TABLE_PATH = os.path.join(REPO_ROOT, "data", "symptom_table.csv")
CATALOG_PATH = os.path.join(_API_DIR, "disease_catalog.json")

_TABLE_CACHE: Dict[str, dict] = {}
_CATALOG_CACHE: Optional[dict] = None

CROP_ALIASES = {
    "tomato": "Tomato",
    "potato": "Potato",
    "corn": "Corn",
    "maize": "Corn",
    "grape": "Grape",
    "grapes": "Grape",
    "apple": "Apple",
}


def _load_catalog() -> dict:
    global _CATALOG_CACHE
    if _CATALOG_CACHE is None and os.path.exists(CATALOG_PATH):
        with open(CATALOG_PATH, "r", encoding="utf-8") as f:
            _CATALOG_CACHE = json.load(f)
    return _CATALOG_CACHE or {}


def get_available_crops(csv_path: Optional[str] = None) -> List[str]:
    """Return ordered list of crops that currently have enabled symptom rows."""
    table = load_symptom_table(csv_path=csv_path)
    return [c for c, cd in table.items() if cd.get("diseases") and cd.get("question_order")]


def normalize_crop_name(crop: str) -> Optional[str]:
    key = str(crop or "").strip().lower()
    for alias, canonical in CROP_ALIASES.items():
        if alias in key:
            return canonical
    return None


def load_symptom_table(csv_path: Optional[str] = None, use_cache: bool = True) -> dict:
    """Load P(answer | disease) symptom likelihood table from CSV."""
    path = os.path.abspath(csv_path or DEFAULT_SYMPTOM_TABLE_PATH)
    if use_cache and path in _TABLE_CACHE:
        return _TABLE_CACHE[path]

    if not os.path.exists(path):
        raise FileNotFoundError(f"Symptom table CSV not found: {path}")

    with open(path, "r", encoding="utf-8") as f:
        lines = [line for line in f if line.strip() and not line.lstrip().startswith("#")]

    reader = csv.DictReader(io.StringIO("".join(lines)))
    catalog = _load_catalog()
    by_crop: Dict[str, dict] = {}

    for row in reader:
        enabled_flag = str(row.get("enabled", "true") or "true").strip().lower()
        if enabled_flag in {"false", "0", "no", "disabled"}:
            continue

        crop = row["crop"].strip()
        cid = str(row["catalog_id"]).strip()
        disease = row["disease"].strip()
        qid = row["question_id"].strip()
        ver_status = str(row.get("verification_status", "") or "").strip()

        if catalog and cid not in catalog and "UNVERIFIED" not in ver_status.upper():
            raise ValueError(f"Symptom table row references unknown catalog_id={cid} ({disease})")

        probs = [float(row["p_opt1"]), float(row["p_opt2"]), float(row["p_opt3"])]
        total_p = sum(probs)
        if total_p <= 0:
            raise ValueError(f"Invalid likelihood sum for {(crop, disease, qid)}")
        probs = [p / total_p for p in probs]

        crop_entry = by_crop.setdefault(
            crop,
            {
                "diseases": [],
                "catalog_ids": {},
                "questions": {},
                "question_order": [],
                "likelihoods": {},
            },
        )

        if disease not in crop_entry["diseases"]:
            crop_entry["diseases"].append(disease)
        crop_entry["catalog_ids"][disease] = cid

        if qid not in crop_entry["questions"]:
            crop_entry["questions"][qid] = {
                "question_id": qid,
                "question_en": row["question_en"].strip(),
                "question_te": row["question_te"].strip(),
                "options_en": [row["opt1_en"].strip(), row["opt2_en"].strip(), row["opt3_en"].strip()],
                "options_te": [row["opt1_te"].strip(), row["opt2_te"].strip(), row["opt3_te"].strip()],
            }
            crop_entry["question_order"].append(qid)

        crop_entry["likelihoods"].setdefault(disease, {})[qid] = probs

    if use_cache:
        _TABLE_CACHE[path] = by_crop
    return by_crop


def _noisy_likelihood(raw_probs: List[float], noise_rate: float) -> List[float]:
    k = len(raw_probs)
    eps = max(0.0, min(0.95, float(noise_rate)))
    smoothed = [(1.0 - eps) * float(p) + (eps / k) for p in raw_probs]
    s = sum(smoothed)
    return [p / s for p in smoothed] if s > 0 else [1.0 / k] * k


def _shannon_entropy(probs: Dict[str, float]) -> float:
    h = 0.0
    for p in probs.values():
        if p > 1e-12:
            h -= p * math.log2(p)
    return h


def expected_information_gain(
    posteriors: Dict[str, float],
    crop_data: dict,
    question_id: str,
    noise_rate: float = 0.10,
) -> float:
    """Compute EIG(question) = H(D) - sum_a P(a|q) * H(D | a, q)."""
    current_h = _shannon_entropy(posteriors)
    diseases = list(posteriors.keys())
    if not diseases:
        return 0.0

    k = len(crop_data["questions"][question_id]["options_en"])
    expected_cond_h = 0.0

    for opt_idx in range(k):
        p_ans = 0.0
        unnorm_post: Dict[str, float] = {}
        for d in diseases:
            raw_l = crop_data["likelihoods"].get(d, {}).get(question_id, [1.0 / k] * k)
            noisy_l = _noisy_likelihood(raw_l, noise_rate)
            contrib = posteriors[d] * noisy_l[opt_idx]
            unnorm_post[d] = contrib
            p_ans += contrib

        if p_ans > 1e-12:
            cond_probs = {d: v / p_ans for d, v in unnorm_post.items()}
            expected_cond_h += p_ans * _shannon_entropy(cond_probs)

    return max(0.0, current_h - expected_cond_h)


def select_next_question(state: dict, crop_data: dict) -> Optional[str]:
    """Choose the unasked question with maximum Expected Information Gain."""
    asked = set(state.get("asked_questions", []))
    candidates = [qid for qid in crop_data["question_order"] if qid not in asked]
    if not candidates:
        return None

    noise_rate = float(state.get("noise_rate", 0.10))
    posteriors = state["posteriors"]
    best_qid = None
    best_eig = -1.0
    for qid in candidates:
        eig = expected_information_gain(posteriors, crop_data, qid, noise_rate=noise_rate)
        if eig > best_eig + 1e-12:
            best_eig = eig
            best_qid = qid
    return best_qid


def update_posterior(
    posteriors: Dict[str, float],
    crop_data: dict,
    question_id: str,
    answer_digit: str,
    noise_rate: float = 0.10,
) -> Tuple[Dict[str, float], bool]:
    """
    Update posterior probability distribution after one keypad answer ('1'-'3', or '4' = Don't know).
    Returns (normalized_posteriors, was_informative).
    """
    digit = str(answer_digit or "").strip()
    if digit == "4":
        total = sum(posteriors.values()) or 1.0
        return ({d: p / total for d, p in posteriors.items()}, False)

    opt_idx = int(digit) - 1
    k = len(crop_data["questions"][question_id]["options_en"])
    if not (0 <= opt_idx < k):
        total = sum(posteriors.values()) or 1.0
        return ({d: p / total for d, p in posteriors.items()}, False)

    updated: Dict[str, float] = {}
    for d, prior_p in posteriors.items():
        raw_l = crop_data["likelihoods"].get(d, {}).get(question_id, [1.0 / k] * k)
        noisy_l = _noisy_likelihood(raw_l, noise_rate)
        updated[d] = prior_p * noisy_l[opt_idx]

    total = sum(updated.values())
    if total <= 1e-15:
        n = len(updated) or 1
        return ({d: 1.0 / n for d in updated}, True)
    return ({d: p / total for d, p in updated.items()}, True)


def format_question_prompt(question: dict, lang: str = "en", step_num: int = 1) -> str:
    """Keep spoken keypad prompts short: one question + 4 options (incl. Don't know)."""
    is_te = lang == "te"
    if is_te:
        opts = question["options_te"]
        return (
            f"ప్రశ్న {step_num}: {question['question_te']} "
            f"{opts[0]} కోసం 1, {opts[1]} కోసం 2, {opts[2]} కోసం 3, లేదా తెలియదు కోసం 4 నొక్కండి."
        )
    opts = question["options_en"]
    return (
        f"Question {step_num}: {question['question_en']} "
        f"Press 1 for {opts[0]}, 2 for {opts[1]}, 3 for {opts[2]}, or 4 if you don't know."
    )


def _get_treatment_advice(crop: str, disease: str, catalog_id: str, lang: str = "en") -> Tuple[str, str]:
    """Query RAG first if sources exist; otherwise use clearly marked static catalog fallback."""
    is_te = lang == "te"
    catalog = _load_catalog()
    item = catalog.get(str(catalog_id), {})
    readable_dis = item.get("disease", {}).get("te" if is_te else "en", disease)

    try:
        from rag_engine import enforce_pesticide_guardrails, retrieve_knowledge

        rag_res = retrieve_knowledge(f"{crop} {readable_dis} treatment control", top_k=2, min_similarity=0.25)
        if rag_res.get("found") and rag_res.get("chunks"):
            top = rag_res["chunks"][0]
            excerpt = str(top.get("text", "")).strip()[:180]
            citation = f"{top.get('source', 'knowledge PDF')} (Page {top.get('page', '?')})"
            raw_msg = f"RAG ఆధారం ({citation}): {excerpt}" if is_te else f"According to {citation}: {excerpt}"
            guarded = enforce_pesticide_guardrails(raw_msg, rag_res["chunks"], lang=lang)
            return guarded["text"], f"RAG: {citation}"
    except Exception as exc:
        logger.debug("RAG lookup skipped in adaptive_diagnosis: %s", exc)

    # Static fallback from disease_catalog.json (clearly marked as static estimate fallback)
    if is_te:
        treat = item.get("treatment", {}).get("te") or "సమీప వ్యవసాయ అధికారి సలహా తీసుకోండి."
        return f"స్థానిక క్యాటలాగ్ సలహా (PDF ఆధారం అందుబాటులో లేదు): {treat}", "static_catalog_fallback"
    treat = item.get("treatment", {}).get("en") or "Consult your local extension officer."
    return f"Static reference advice (no indexed PDF source found): {treat}", "static_catalog_fallback"


def _build_officer_referral(lat: Optional[float], lon: Optional[float], lang: str = "en") -> dict:
    officer_phone_env = os.environ.get("OFFICER_PHONE", "").strip()
    lat_v = float(lat) if lat is not None else 17.6868
    lon_v = float(lon) if lon is not None else 83.2185
    try:
        from extension_office import find_nearest_office
        office_res = find_nearest_office(lat_v, lon_v)
        office = office_res.get("nearest_office", {})
    except Exception:
        office = {"name": "Nearest Rythu Seva Kendra (RSK)", "phone": officer_phone_env}

    contact_phone = officer_phone_env or office.get("phone", "")
    office_name = office.get("name", "Rythu Seva Kendra")
    return {
        "office_name": office_name,
        "phone": contact_phone,
        "text_en": f"Please consult an agriculture officer at {office_name}" + (f" ({contact_phone})." if contact_phone else "."),
        "text_te": f"దయచేసి {office_name} వ్యవసాయ అధికారిని సంప్రదించండి" + (f" ({contact_phone})." if contact_phone else "."),
    }


def start_adaptive_interview(
    crop: str,
    *,
    lang: str = "en",
    table_path: Optional[str] = None,
    noise_rate: float = 0.10,
    confidence_threshold: float = 0.78,
    max_questions: int = 5,
    min_questions: int = 2,
) -> Tuple[Optional[dict], str]:
    """Initialize adaptive diagnosis state for a supported crop and return first question prompt."""
    table = load_symptom_table(csv_path=table_path)
    canonical_crop = normalize_crop_name(crop) or (crop if crop in table else None)
    if not canonical_crop or canonical_crop not in table:
        return None, ""

    crop_data = table[canonical_crop]
    diseases = crop_data["diseases"]
    n = len(diseases)
    uniform_prior = {d: 1.0 / n for d in diseases}

    state = {
        "crop": canonical_crop,
        "language": lang,
        "table_path": table_path or DEFAULT_SYMPTOM_TABLE_PATH,
        "noise_rate": float(noise_rate),
        "confidence_threshold": float(confidence_threshold),
        "max_questions": int(max_questions),
        "min_questions": int(min_questions),
        "posteriors": uniform_prior,
        "asked_questions": [],
        "answers_history": [],
        "informative_count": 0,
        "current_question_id": None,
        "completed": False,
    }

    first_qid = select_next_question(state, crop_data)
    state["current_question_id"] = first_qid
    prompt = format_question_prompt(crop_data["questions"][first_qid], lang=lang, step_num=1)
    return state, prompt


def _finalize_interview(state: dict, crop_data: dict, lat: Optional[float], lon: Optional[float]) -> Tuple[str, dict]:
    lang = state.get("language", "en")
    is_te = lang == "te"
    sorted_probs = sorted(state["posteriors"].items(), key=lambda kv: kv[1], reverse=True)
    top_disease, top_prob = sorted_probs[0]
    top_k = [{"disease": d, "catalog_id": crop_data["catalog_ids"][d], "probability": round(p, 4)} for d, p in sorted_probs[:3]]

    enough_info = state.get("informative_count", 0) >= 1 and top_prob >= float(state.get("confidence_threshold", 0.78))
    refer_to_officer = not enough_info
    is_healthy = "healthy" in top_disease.lower()

    catalog = _load_catalog()
    cid = crop_data["catalog_ids"][top_disease]
    cat_entry = catalog.get(str(cid), {})
    disease_disp = cat_entry.get("disease", {}).get("te" if is_te else "en", top_disease)
    crop_disp = cat_entry.get("crop", {}).get("te" if is_te else "en", state["crop"])

    if refer_to_officer:
        referral = _build_officer_referral(lat, lon, lang=lang)
        if is_te:
            spoken = (
                f"గమనిక: ఇది ప్రాథమిక అంచనా మాత్రమే. మీ {crop_disp} పంటకు లక్షణాలు స్పష్టంగా నిర్ధారణ కాలేదు "
                f"(అగ్ర అంచనా: {disease_disp}, {int(round(top_prob * 100))}%). "
                f"{referral['text_te']}"
            )
            sms = (
                f"పంట నిర్ణయ సహాయ అంచనా: {crop_disp} - అనిశ్చిత లక్షణాలు ({disease_disp} {int(round(top_prob * 100))}%). "
                f"{referral['text_te']}"
            )
        else:
            spoken = (
                f"Estimate only: symptoms for your {crop_disp} crop are uncertain "
                f"(closest match: {disease_disp} at {int(round(top_prob * 100))}%). "
                f"{referral['text_en']}"
            )
            sms = (
                f"Crop Decision Support Estimate: {crop_disp} uncertain ({disease_disp} {int(round(top_prob * 100))}%). "
                f"{referral['text_en']}"
            )
        outcome = {
            "status": "refer_to_officer",
            "refer_to_officer": True,
            "is_estimate": True,
            "crop": state["crop"],
            "predicted_disease": top_disease,
            "predicted_catalog_id": cid,
            "top_probability": round(top_prob, 4),
            "top_3": top_k,
            "questions_asked": len(state["asked_questions"]),
            "advice_source": "officer_referral",
            "referral": referral,
            "sms_summary": sms,
        }
        return spoken, outcome

    advice_text, advice_source = _get_treatment_advice(state["crop"], top_disease, cid, lang=lang)
    if is_healthy:
        if is_te:
            spoken = f"ప్రాథమిక అంచనా ({int(round(top_prob * 100))}%): మీ {crop_disp} పంట ఆరోగ్యకరంగా కనిపిస్తోంది ({disease_disp}). {advice_text}"
            sms = f"పంట నిర్ణయ సహాయ అంచనా: {crop_disp} ఆరోగ్యకరం ({int(round(top_prob * 100))}%). {advice_text}"
        else:
            spoken = f"Initial estimate ({int(round(top_prob * 100))}%): your {crop_disp} looks {disease_disp}. {advice_text}"
            sms = f"Crop Decision Support Estimate: {crop_disp} - {disease_disp} ({int(round(top_prob * 100))}%). {advice_text}"
    else:
        if is_te:
            spoken = f"ప్రాథమిక అంచనా మాత్రమే ({int(round(top_prob * 100))}%): మీ {crop_disp} పంటకు {disease_disp} ఉండవచ్చు. {advice_text}"
            sms = f"పంట నిర్ణయ సహాయ అంచనా: {crop_disp} - {disease_disp} ({int(round(top_prob * 100))}%). {advice_text}"
        else:
            spoken = f"Initial estimate only ({int(round(top_prob * 100))}% confidence): likely {disease_disp} on {crop_disp}. {advice_text}"
            sms = f"Crop Decision Support Estimate: {crop_disp} - {disease_disp} ({int(round(top_prob * 100))}%). {advice_text}"

    outcome = {
        "status": "healthy_estimate" if is_healthy else "disease_estimate",
        "refer_to_officer": False,
        "is_estimate": True,
        "crop": state["crop"],
        "predicted_disease": top_disease,
        "predicted_catalog_id": cid,
        "top_probability": round(top_prob, 4),
        "top_3": top_k,
        "questions_asked": len(state["asked_questions"]),
        "advice_source": advice_source,
        "sms_summary": sms,
    }
    return spoken, outcome


def step_adaptive_interview(
    state: dict,
    digit: str,
    *,
    lat: Optional[float] = None,
    lon: Optional[float] = None,
) -> Tuple[dict, str, bool, Optional[dict]]:
    """Advance one turn in the adaptive interview and return (state, prompt_or_summary, is_finished, outcome_dict)."""
    table = load_symptom_table(csv_path=state.get("table_path"))
    crop_data = table[state["crop"]]
    lang = state.get("language", "en")
    qid = state.get("current_question_id")
    cleaned = str(digit or "").strip()

    if cleaned not in {"1", "2", "3", "4"}:
        # Repeat current question concisely once on invalid key
        step_num = len(state["asked_questions"]) + 1
        return state, format_question_prompt(crop_data["questions"][qid], lang=lang, step_num=step_num), False, None

    new_post, was_informative = update_posterior(
        state["posteriors"],
        crop_data,
        qid,
        cleaned,
        noise_rate=float(state.get("noise_rate", 0.10)),
    )
    state["posteriors"] = new_post
    state["asked_questions"].append(qid)
    state["answers_history"].append({"question_id": qid, "digit": cleaned, "informative": was_informative})
    if was_informative:
        state["informative_count"] = int(state.get("informative_count", 0)) + 1

    asked_count = len(state["asked_questions"])
    top_prob = max(state["posteriors"].values()) if state["posteriors"] else 0.0
    next_qid = select_next_question(state, crop_data)

    should_stop = (
        asked_count >= int(state.get("max_questions", 5))
        or next_qid is None
        or (
            asked_count >= int(state.get("min_questions", 2))
            and state.get("informative_count", 0) >= 1
            and top_prob >= float(state.get("confidence_threshold", 0.78))
        )
    )

    if should_stop:
        state["completed"] = True
        state["current_question_id"] = None
        spoken, outcome = _finalize_interview(state, crop_data, lat, lon)
        state["outcome"] = outcome
        return state, spoken, True, outcome

    state["current_question_id"] = next_qid
    prompt = format_question_prompt(crop_data["questions"][next_qid], lang=lang, step_num=asked_count + 1)
    return state, prompt, False, None
