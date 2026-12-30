"""
tts.py — bilingual Telugu/English text-to-speech pipeline.
Detects Telugu Unicode script (including mixed Telugu-English sentences),
normalizes numerals/units/punctuation while preserving Telugu text in full order,
chunks long responses across sentence boundaries, and generates MP3 audio via gTTS.
Supports writing to /tmp when executing inside Vercel's read-only environment.
"""

from __future__ import annotations

import base64
import logging
import os
import re
import uuid
from io import BytesIO
from typing import Dict, List

from gtts import gTTS

logger = logging.getLogger(__name__)

# If running on Vercel (or read-only filesystem), write to /tmp/static/audio_replies
try:
    OUTPUT_DIR = os.path.join(os.path.dirname(__file__), "static", "audio_replies")
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    test_file = os.path.join(OUTPUT_DIR, ".write_test")
    with open(test_file, "w") as f:
        f.write("test")
    os.remove(test_file)
except OSError:
    OUTPUT_DIR = "/tmp/static/audio_replies"
    os.makedirs(OUTPUT_DIR, exist_ok=True)

_LANG_MAP = {
    "te": "te",
    "hi": "hi",
    "en": "en",
}

_TELUGU_CHAR_RE = re.compile(r"[\u0C00-\u0C7F]")
_TELUGU_DIGIT_MAP = str.maketrans("౦౧౨౩౪౫౬౭౮౯", "0123456789")


def detect_tts_language(text: str, preferred: str = "") -> str:
    """Detect whether Telugu or English TTS is required, preserving mixed Telugu-English text under 'te'."""
    raw = str(text or "")
    pref = (preferred or "").strip().lower()
    if pref.startswith("te"):
        return "te"
    if _TELUGU_CHAR_RE.search(raw):
        return "te"
    if pref in _LANG_MAP:
        return _LANG_MAP[pref]
    if pref.startswith("hi"):
        return "hi"
    return "en"


def preprocess_tts_text(text: str, language: str = "en") -> str:
    """Clean Markdown and normalize symbols/units without stripping or transliterating Telugu text."""
    lang = _LANG_MAP.get((language or "en").lower(), "en")
    cleaned = str(text or "").translate(_TELUGU_DIGIT_MAP)
    # Remove markdown formatting & source bracket clutter gently
    cleaned = re.sub(r"\[Source:\s*([^\]]+)\]", r"\1", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"[\*_`#>|•]+", " ", cleaned)
    cleaned = re.sub(r"https?://\S+", "", cleaned)

    if lang == "te":
        cleaned = cleaned.replace("₹", " రూపాయలు ")
        cleaned = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"\1 శాతం", cleaned)
        cleaned = re.sub(r"(\d+(?:\.\d+)?)\s*°\s*[cC]|℃", r"\1 డిగ్రీల సెల్సియస్", cleaned)
        cleaned = re.sub(r"\bpH\b", " పి హెచ్ ", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"(\d+(?:\.\d+)?)\s*mm\b", r"\1 మిల్లీమీటర్లు", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"(\d+(?:\.\d+)?)\s*km\b", r"\1 కిలోమీటర్లు", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"(\d+(?:\.\d+)?)\s*kg\b", r"\1 కిలోలు", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"(\d+(?:\.\d+)?)\s*[-–]\s*(\d+(?:\.\d+)?)", r"\1 నుండి \2", cleaned)
    else:
        cleaned = cleaned.replace("₹", " rupees ")
        cleaned = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"\1 percent", cleaned)
        cleaned = re.sub(r"(\d+(?:\.\d+)?)\s*°\s*[cC]|℃", r"\1 degrees Celsius", cleaned)
        cleaned = re.sub(r"(\d+(?:\.\d+)?)\s*[-–]\s*(\d+(?:\.\d+)?)", r"\1 to \2", cleaned)

    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def chunk_tts_text(text: str, max_chars: int = 220) -> List[str]:
    """Split long TTS text on natural sentence/clause breaks so the entire reply speaks in order."""
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]

    sentences = re.split(r"(?<=[।.!?;\n])\s+", text)
    chunks: List[str] = []
    current = ""
    for sent in sentences:
        sent = sent.strip()
        if not sent:
            continue
        if len(sent) <= max_chars:
            if len(current) + len(sent) + 1 <= max_chars:
                current = f"{current} {sent}".strip()
            else:
                if current:
                    chunks.append(current)
                current = sent
        else:
            # Break overly long clause on commas or spaces
            words = sent.split(" ")
            for w in words:
                if len(current) + len(w) + 1 <= max_chars:
                    current = f"{current} {w}".strip()
                else:
                    if current:
                        chunks.append(current)
                    current = w
    if current:
        chunks.append(current)
    return chunks


def _render_gtts_mp3_bytes(text: str, language: str) -> bytes:
    lang_code = _LANG_MAP.get(language, "en")
    chunks = chunk_tts_text(text, max_chars=220)
    buffer = BytesIO()
    for part in chunks:
        gTTS(text=part, lang=lang_code).write_to_fp(buffer)
    return buffer.getvalue()


def synthesize_speech(text: str, language: str = "auto") -> str:
    """Converts text to speech, saves as MP3, returns the relative URL path."""
    lang_code = detect_tts_language(text, language)
    spoken = preprocess_tts_text(text, lang_code)
    if not spoken:
        raise ValueError("Cannot synthesize empty TTS text")

    filename = f"{uuid.uuid4().hex}.mp3"
    filepath = os.path.join(OUTPUT_DIR, filename)
    audio_bytes = _render_gtts_mp3_bytes(spoken, lang_code)
    with open(filepath, "wb") as fh:
        fh.write(audio_bytes)

    return f"/static/audio_replies/{filename}"


def synthesize_speech_data_url(text: str, language: str = "auto") -> str:
    """Return an MP3 data URL for browser playback in the same request."""
    payload = synthesize_speech_payload(text, language=language)
    return payload["audio_url"]


def synthesize_speech_payload(text: str, language: str = "auto") -> Dict[str, object]:
    """Detect script/language, preprocess text cleanly, synthesize MP3 audio, and return full metadata."""
    lang_code = detect_tts_language(text, language)
    spoken = preprocess_tts_text(text, lang_code)
    if not spoken:
        raise ValueError("Cannot synthesize empty TTS text")
    chunks = chunk_tts_text(spoken, max_chars=220)
    audio_bytes = _render_gtts_mp3_bytes(spoken, lang_code)
    encoded = base64.b64encode(audio_bytes).decode("ascii")
    return {
        "audio_url": f"data:audio/mpeg;base64,{encoded}",
        "language": lang_code,
        "spoken_text": spoken,
        "chunks": len(chunks),
        "provider": "gtts",
    }
