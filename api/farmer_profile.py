import logging
import os

import storage

logger = logging.getLogger(__name__)


def _normalize_phone_backend(phone):
    phone = "".join(filter(str.isdigit, str(phone or "")))
    if len(phone) > 10 and phone.startswith("91"):
        phone = phone[-10:]
    return phone


def get_profile(phone):
    if not phone:
        return None
    return storage.get_farmer(phone)


def create_or_update_profile(phone, data):
    if not phone:
        return {}
    return storage.upsert_farmer(phone, data or {})


def delete_profile(phone):
    if not phone:
        return False
    return storage.delete_farmer(phone)


def get_latest_phone_number():
    """Return the most recently updated farmer phone number, if any."""
    return storage.get_latest_farmer_phone() or os.environ.get("TEST_PHONE_NUMBER", "")
