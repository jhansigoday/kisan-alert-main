"""Admin token & per-farmer self-action authorization helpers."""

from __future__ import annotations

import hmac
import logging
import os
import secrets
from typing import Any, Dict, Optional, Tuple

from flask import jsonify, request

import storage

logger = logging.getLogger(__name__)


def _extract_admin_token(req: Any) -> str:
    header_tok = (req.headers.get("X-Admin-Token") or "").strip()
    if header_tok:
        return header_tok
    auth_header = (req.headers.get("Authorization") or "").strip()
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    return ""


def is_valid_admin_request(req: Any = None) -> bool:
    req = req or request
    configured = os.environ.get("ADMIN_TOKEN", "").strip()
    if not configured:
        return False
    supplied = _extract_admin_token(req)
    if not supplied:
        return False
    return hmac.compare_digest(configured, supplied)


def require_admin_token(req: Any = None):
    """Return None if authorized as admin, or a (response, status_code) tuple."""
    req = req or request
    configured = os.environ.get("ADMIN_TOKEN", "").strip()
    if not configured:
        logger.warning("Admin endpoint called while ADMIN_TOKEN is not configured.")
        return (
            jsonify(
                {
                    "error": "Admin access is not configured on the server (ADMIN_TOKEN missing).",
                    "error_te": "సర్వర్‌లో అడ్మిన్ టోకెన్ సెట్ చేయబడలేదు.",
                }
            ),
            503,
        )

    supplied = _extract_admin_token(req)
    if not supplied or not hmac.compare_digest(configured, supplied):
        logger.warning("Rejected unauthorized admin request to %s", getattr(req, "path", "?"))
        return (
            jsonify(
                {
                    "error": "Valid admin token required.",
                    "error_te": "చెల్లుబాటు అయ్యే అడ్మిన్ టోకెన్ అవసరం.",
                }
            ),
            401,
        )
    return None


def issue_farmer_session_token(phone: str) -> Optional[str]:
    norm = storage.normalize_phone(phone)
    if not norm:
        return None
    token = secrets.token_urlsafe(32)
    storage.save_farmer_session_token(token, norm)
    return token


def authorize_farmer_or_admin(
    req: Any,
    target_phone: str,
    *,
    action_name: str,
    is_bulk: bool = False,
    rate_limit: int = 5,
    window_seconds: int = 300,
) -> Optional[Tuple[Any, int]]:
    """
    Allow bulk/all-farmer actions ONLY for ADMIN_TOKEN.
    Allow single-phone farmer-facing flows for the logged-in farmer's own phone
    (verified via X-Farmer-Token) subject to a per-phone rate limit, OR for admins.
    """
    if is_bulk:
        return require_admin_token(req)

    # Admin token bypasses farmer-session check for single-target operations too
    if _extract_admin_token(req):
        return require_admin_token(req)

    norm_target = storage.normalize_phone(target_phone)
    if not norm_target:
        return jsonify({"error": "Missing or invalid 'phone' field."}), 400

    farmer_token = (req.headers.get("X-Farmer-Token") or "").strip()
    if not farmer_token:
        return (
            jsonify(
                {
                    "error": "Farmer login session required (or supply ADMIN_TOKEN).",
                    "error_te": "దయచేసి మీ రైతు ఖాతాలో లాగిన్ అవ్వండి.",
                }
            ),
            401,
        )

    session_phone = storage.get_phone_for_farmer_token(farmer_token)
    if not session_phone or session_phone != norm_target:
        logger.warning(
            "Forbidden %s attempt: session_phone=%s target_phone=%s",
            action_name,
            session_phone,
            norm_target,
        )
        return (
            jsonify(
                {
                    "error": "Forbidden: you can only trigger this action for your own logged-in phone number.",
                    "error_te": "మీరు లాగిన్ అయిన మీ ఫోన్ నంబర్‌కు మాత్రమే ఈ అభ్యర్థనను పంపగలరు.",
                }
            ),
            403,
        )

    allowed, retry_after = storage.check_rate_limit(
        f"{action_name}:{norm_target}",
        max_requests=rate_limit,
        window_seconds=window_seconds,
    )
    if not allowed:
        logger.info("Rate limited %s for phone %s", action_name, norm_target)
        return (
            jsonify(
                {
                    "error": f"Too many requests. Please wait {retry_after} seconds before retrying.",
                    "error_te": f"చాలా ఎక్కువ అభ్యర్థనలు. దయచేసి {retry_after} సెకన్లు వేచి ఉండండి.",
                    "retry_after_seconds": retry_after,
                }
            ),
            429,
        )

    return None
