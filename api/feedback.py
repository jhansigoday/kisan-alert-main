"""
feedback.py — feedback logging persisted in SQLite via storage.py (with JSON fallback).
"""

import logging
from datetime import datetime, timezone

import storage

logger = logging.getLogger(__name__)


def log_feedback(query_id: str, rating: int, comment: str = "", farmer_phone: str = "") -> dict:
    """Persist a 1-5 rating feedback record."""
    entry = {
        "query_id": query_id,
        "farmer_phone": farmer_phone,
        "rating": rating,
        "comment": comment,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    return storage.save_feedback(entry)
