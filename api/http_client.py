"""
http_client.py — Shared HTTP client helper with retries, exponential backoff,
and structured logging (status codes + truncated error bodies).
"""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, Optional, Tuple

import requests

logger = logging.getLogger(__name__)


def get_json_with_retry(
    url: str,
    params: Optional[Dict[str, Any]] = None,
    timeout: float = 8.0,
    retries: int = 2,
    backoff_base: float = 0.35,
    headers: Optional[Dict[str, str]] = None,
    log_label: str = "external_api",
) -> Tuple[Optional[Dict[str, Any]], str]:
    """
    Execute HTTP GET expecting JSON with exponential backoff on Timeout, ConnectionError,
    HTTP 429, and HTTP 5xx. Logs real status code and truncated response body on failure.
    Returns (payload_or_none, error_reason_or_empty).
    """
    last_err = ""
    for attempt in range(max(0, int(retries)) + 1):
        try:
            resp = requests.get(url, params=params, headers=headers, timeout=timeout)
            status = int(getattr(resp, "status_code", 0) or 0)
            body_preview = str(getattr(resp, "text", "") or "")[:400]

            if status == 429 or 500 <= status < 600:
                last_err = f"HTTP {status} from {log_label}"
                logger.warning(
                    "%s transient error (status=%s, attempt=%s/%s): %s",
                    log_label,
                    status,
                    attempt + 1,
                    retries + 1,
                    body_preview,
                )
                if attempt < retries:
                    retry_after = (getattr(resp, "headers", {}) or {}).get("Retry-After")
                    try:
                        delay = min(float(retry_after), 2.0) if retry_after else min(backoff_base * (2 ** attempt), 2.0)
                    except (TypeError, ValueError):
                        delay = min(backoff_base * (2 ** attempt), 2.0)
                    time.sleep(delay)
                    continue
                return None, last_err

            if status >= 400:
                last_err = f"HTTP {status} from {log_label}"
                logger.warning(
                    "%s HTTP error (status=%s): %s",
                    log_label,
                    status,
                    body_preview,
                )
                return None, last_err

            resp.raise_for_status()
            payload = resp.json()
            if not isinstance(payload, (dict, list)):
                last_err = f"Unexpected JSON type from {log_label}"
                logger.warning("%s unexpected JSON type: %s", log_label, type(payload).__name__)
                return None, last_err
            return payload, ""
        except requests.Timeout as exc:
            last_err = f"{log_label} timed out"
            logger.warning("%s timeout (attempt=%s/%s): %s", log_label, attempt + 1, retries + 1, exc)
            if attempt < retries:
                time.sleep(min(backoff_base * (2 ** attempt), 2.0))
                continue
            return None, last_err
        except requests.ConnectionError as exc:
            last_err = f"{log_label} connection error"
            logger.warning("%s connection error (attempt=%s/%s): %s", log_label, attempt + 1, retries + 1, exc)
            if attempt < retries:
                time.sleep(min(backoff_base * (2 ** attempt), 2.0))
                continue
            return None, last_err
        except (requests.RequestException, ValueError, TypeError) as exc:
            last_err = f"{log_label} request failed: {exc}"
            logger.warning("%s request failed: %s", log_label, exc)
            return None, last_err
    return None, last_err
