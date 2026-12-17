"""One-time migration script to import api/farmer_profiles.json into SQLite farmers table."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path
from typing import Tuple

REPO_ROOT = Path(__file__).resolve().parent
API_DIR = REPO_ROOT / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

import storage  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def migrate_profiles(json_path: Path, db_path: Path | None = None) -> Tuple[int, int]:
    """Import farmers from json_path into SQLite with consent=False and opt_in=False."""
    if db_path is not None:
        os.environ["SQLITE_DB_PATH"] = str(db_path)

    if not json_path.exists():
        logger.warning("Source JSON file not found: %s", json_path)
        return 0, 0

    raw = json.loads(json_path.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        records = list(raw.values())
    elif isinstance(raw, list):
        records = [r for r in raw if isinstance(r, dict)]
    else:
        raise ValueError(f"Unsupported JSON format in {json_path}")

    if not storage.init_db():
        raise RuntimeError("SQLite database could not be initialized.")

    imported = 0
    skipped = 0
    for rec in records:
        if not isinstance(rec, dict):
            skipped += 1
            continue
        raw_phone = str(rec.get("phone", "") or "").strip()
        norm_phone = storage.normalize_phone(raw_phone)
        if not norm_phone:
            skipped += 1
            continue

        payload = dict(rec)
        # Enforce opt-out default on all legacy imported profiles.
        payload["consent"] = False
        payload["opt_in"] = False
        payload.setdefault("preferred_language", "en")

        storage.upsert_farmer(norm_phone, payload)
        imported += 1

    logger.info(
        "Migration finished cleanly: imported=%d skipped=%d db=%s (source JSON preserved at %s)",
        imported,
        skipped,
        storage.get_db_path(),
        json_path,
    )
    return imported, skipped


def main() -> int:
    parser = argparse.ArgumentParser(description="Import farmer_profiles.json into SQLite.")
    parser.add_argument(
        "--json_path",
        default=str(API_DIR / "farmer_profiles.json"),
        help="Path to legacy farmer_profiles.json file (default: api/farmer_profiles.json)",
    )
    parser.add_argument(
        "--db_path",
        default="",
        help="Optional SQLite DB output path (overrides SQLITE_DB_PATH).",
    )
    args = parser.parse_args()

    db_override = Path(args.db_path) if args.db_path.strip() else None
    migrate_profiles(Path(args.json_path), db_path=db_override)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
