"""Twilio webhook X-Twilio-Signature validation helper."""

from __future__ import annotations

import logging
import os
from functools import wraps
from typing import Callable

from flask import jsonify, request
from twilio.request_validator import RequestValidator

logger = logging.getLogger(__name__)


def _should_skip_validation() -> bool:
    """Skip signature validation ONLY in simulation mode or when explicitly flagged."""
    explicit_skip = os.environ.get("SKIP_TWILIO_SIGNATURE_VALIDATION", "").strip().lower()
    if explicit_skip in ("1", "true", "yes"):
        return True
    call_mode = (os.environ.get("CALL_MODE", "simulation") or "simulation").strip().lower()
    return call_mode != "live"


def _resolve_webhook_url() -> str:
    """Build external URL using PUBLIC_BASE_URL (ngrok/proxy) + path + query string."""
    public_base = (os.environ.get("PUBLIC_BASE_URL") or os.environ.get("NGROK_PUBLIC_URL") or "").strip().rstrip("/")
    if not public_base:
        return request.url
    full_path = request.full_path
    if full_path.endswith("?") and "?" not in request.url:
        full_path = full_path[:-1]
    return f"{public_base}{full_path}"


def is_valid_twilio_request() -> bool:
    """Validate X-Twilio-Signature header in live mode against TWILIO_AUTH_TOKEN."""
    if _should_skip_validation():
        return True

    auth_token = os.environ.get("TWILIO_AUTH_TOKEN", "").strip()
    signature = request.headers.get("X-Twilio-Signature", "").strip()
    if not auth_token or not signature:
        logger.warning(
            "Rejected Twilio webhook (%s): missing TWILIO_AUTH_TOKEN or X-Twilio-Signature.",
            request.path,
        )
        return False

    validator = RequestValidator(auth_token)
    url = _resolve_webhook_url()
    params = request.form.to_dict() if request.method == "POST" else {}
    ok = bool(validator.validate(url, params, signature))
    if not ok:
        # Also test direct request.url in case proxy URL matches exactly without rewrite
        ok = bool(validator.validate(request.url, params, signature))
    if not ok:
        logger.warning("Invalid X-Twilio-Signature for %s (url=%s).", request.path, url)
    return ok


def require_twilio_signature(fn: Callable) -> Callable:
    """Decorator enforcing X-Twilio-Signature validation with 403 rejection in live mode."""
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not is_valid_twilio_request():
            return jsonify({"error": "Forbidden: invalid Twilio signature"}), 403
        return fn(*args, **kwargs)

    return wrapper
