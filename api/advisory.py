"""
advisory.py — Grounded RAG + LLM agricultural advisory engine (with strict
citations, "no reliable source" honesty, pesticide-dose guardrails, and clearly
labelled last-resort knowledge_base.json fallback).
"""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Optional

from dotenv import load_dotenv
from groq import Groq

from rag_engine import enforce_pesticide_guardrails, retrieve_knowledge

load_dotenv()

logger = logging.getLogger(__name__)

_groq_key = os.environ.get("GROQ_API_KEY", "")
_client = Groq(api_key=_groq_key) if _groq_key else None

KB_PATH = os.path.join(os.path.dirname(__file__), "knowledge_base.json")
with open(KB_PATH, "r", encoding="utf-8") as f:
    _KB = json.load(f).get("issues", [])

NO_SOURCE_MSG_EN = (
    "No reliable source found in indexed agricultural documents for this query. "
    "Please consult your local Rythu Seva Kendra (RSK) agriculture officer."
)
NO_SOURCE_MSG_TE = (
    "ఈ ప్రశ్నకు సూచిక చేసిన వ్యవసాయ పత్రాలలో విశ్వసనీయ ఆధారం దొరకలేదు. "
    "దయచేసి మీ సమీప రైతు సేవా కేంద్రం (RSK) వ్యవసాయ అధికారిని సంప్రదించండి."
)


def _static_kb_last_resort(transcript: str, disease_label: str, top_n: int = 2) -> list:
    """Keyword lookup over local knowledge_base.json — ONLY for last-resort fallback."""
    query_text = f"{transcript or ''} {disease_label or ''}".lower()
    scored = []
    for item in _KB:
        haystack = f"{item.get('crop', '')} {item.get('symptoms', '')} {item.get('cause', '')}".lower()
        score = sum(1 for word in query_text.split() if len(word) > 2 and word in haystack)
        if disease_label and disease_label.lower() in haystack:
            score += 5
        if score > 0:
            scored.append((score, item))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [item for _, item in scored[:top_n]]


def generate_advisory(
    transcript: str = "",
    disease_label: str = "",
    disease_confidence: Optional[float] = None,
    farmer_profile: Optional[dict] = None,
    lang: str = "en",
    allow_kb_fallback: bool = False,
) -> dict:
    """Generate grounded RAG advisory with citations or explicit 'no reliable source' honesty."""
    is_te = lang == "te"
    query = " ".join(
        p for p in [transcript, disease_label, (farmer_profile or {}).get("crop_type", "")] if p
    ).strip()

    rag_res = retrieve_knowledge(query, top_k=3) if query else {"found": False, "chunks": []}
    chunks = rag_res.get("chunks", []) if rag_res.get("found") else []
    citations = [{"source": c["source"], "page": c["page"], "score": c["score"]} for c in chunks]
    emb_backend = rag_res.get("embedding_backend", "")
    emb_warning = rag_res.get("embedding_warning", "")

    needs_escalation = disease_confidence is not None and disease_confidence < 0.6

    # No grounded source in vector store
    if not chunks:
        if allow_kb_fallback:
            kb_matches = _static_kb_last_resort(transcript, disease_label)
            if kb_matches:
                remedy = kb_matches[0].get("remedy", "")
                msg = (
                    f"చివరి ఆశ్రయ సమాచారం (knowledge_base.json — ధృవీకరించిన PDF ఆధారం లేదు): {remedy}"
                    if is_te else
                    f"LAST-RESORT STATIC FALLBACK (knowledge_base.json — no verified PDF source found): {remedy}"
                )
                return {
                    "advisory_text": msg,
                    "citations": [],
                    "rag_used": False,
                    "source_mode": "last_resort_static_fallback",
                    "embedding_backend": emb_backend,
                    "embedding_warning": emb_warning,
                    "needs_escalation": True,
                }
        return {
            "advisory_text": NO_SOURCE_MSG_TE if is_te else NO_SOURCE_MSG_EN,
            "citations": [],
            "rag_used": False,
            "source_mode": "no_reliable_source",
            "embedding_backend": emb_backend,
            "embedding_warning": emb_warning,
            "needs_escalation": True,
        }

    # Build grounded advisory from retrieved chunks
    rag_context = "\n".join(
        f"[{c['source']}, Page {c['page']}]: {c['text']}" for c in chunks
    )
    lang_name = "Telugu" if is_te else "English"
    profile_context = ""
    if farmer_profile:
        profile_context = (
            f"Crop: {farmer_profile.get('crop_type', 'unknown')}, "
            f"Location: {farmer_profile.get('location', 'unknown')}."
        )

    advisory_text = ""
    if _client:
        try:
            system_prompt = (
                "You are a grounded agricultural assistant. Answer ONLY using the retrieved sources below. "
                "Always cite the document name and page number (e.g., '[doc.pdf, Page 2]'). "
                "NEVER invent pesticide dosages that are not written verbatim in the sources. "
                "Do NOT output thinking tags or internal reasoning. "
                f"Write ONLY in {lang_name}."
            )
            user_prompt = (
                f"Farmer query: {transcript or disease_label}\n"
                f"Farmer context: {profile_context}\n\n"
                f"Retrieved sources:\n{rag_context}\n\n"
                "Provide concise farmer-ready guidance citing the exact source and page."
            )
            res = _client.chat.completions.create(
                model="qwen/qwen3.6-27b",
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                max_tokens=400,
                timeout=8.0,
            )
            advisory_text = re.sub(r"<think>.*?</think>", "", res.choices[0].message.content or "", flags=re.DOTALL).strip()
        except Exception as exc:
            logger.warning("Groq RAG advisory failed; using cited excerpt fallback: %s", exc)

    if not advisory_text:
        top = chunks[0]
        advisory_text = (
            f"ఆధారం ({top['source']}, పేజీ {top['page']}): {top['text']}"
            if is_te else
            f"Source ({top['source']}, Page {top['page']}): {top['text']}"
        )

    guarded = enforce_pesticide_guardrails(advisory_text, chunks, lang=lang)
    advisory_text = guarded["text"]

    if needs_escalation:
        advisory_text += (
            "\nఈ నిర్ధారణపై నమ్మకం తక్కువగా ఉంది. దయచేసి సమీప రైతు సేవా కేంద్రం (RSK) ను సంప్రదించండి."
            if is_te else
            "\nConfidence is low — please confirm with your nearest Rythu Seva Kendra (RSK)."
        )

    return {
        "advisory_text": advisory_text,
        "citations": citations,
        "rag_used": True,
        "source_mode": "rag",
        "guardrail_triggered": guarded["guardrail_triggered"],
        "embedding_backend": emb_backend,
        "embedding_warning": emb_warning,
        "needs_escalation": needs_escalation,
    }


def generate_crop_doctor_report(
    disease_label: str,
    confidence: float,
    lang: str = "en",
    farmer_profile: Optional[dict] = None,
    crop_name: str = "",
    diagnosis_state: str = "high",
) -> dict:
    """Generate grounded advice for an already-validated vision label using rag_engine when sources exist."""
    is_te = lang == "te"
    rag_res = retrieve_knowledge(f"{crop_name} {disease_label} symptoms treatment control", top_k=2)
    chunks = rag_res.get("chunks", []) if rag_res.get("found") else []
    citations = [{"source": c["source"], "page": c["page"], "score": c["score"]} for c in chunks]

    if not chunks:
        msg = NO_SOURCE_MSG_TE if is_te else NO_SOURCE_MSG_EN
        return {
            "crop_name": crop_name,
            "disease_name": disease_label,
            "symptoms": msg,
            "causes": msg,
            "treatment": msg,
            "organic_solution": msg,
            "chemical_solution": msg,
            "preventive_measures": msg,
            "ai_recommendations": msg,
            "spoken_explanation": msg,
            "citations": [],
            "source_mode": "no_reliable_source",
            "confidence": confidence,
        }

    top = chunks[0]
    cite_label = f"{top['source']} (Page {top['page']})"
    raw_advice = f"Source {cite_label}: {top['text']}"
    guarded = enforce_pesticide_guardrails(raw_advice, chunks, lang=lang)
    return {
        "crop_name": crop_name,
        "disease_name": disease_label,
        "symptoms": guarded["text"],
        "causes": f"Cited from {cite_label}",
        "treatment": guarded["text"],
        "organic_solution": f"Check {cite_label} for IPM options.",
        "chemical_solution": guarded["text"],
        "preventive_measures": guarded["text"],
        "ai_recommendations": guarded["text"],
        "spoken_explanation": guarded["text"],
        "citations": citations,
        "source_mode": "rag",
        "confidence": confidence,
    }
