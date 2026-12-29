"""
CLI script to auto-verify data/crop_suitability.csv rows against official
ANGRAU/ICAR PDF or text documents placed inside knowledge/.
"""

import argparse
import json
import os
import sys

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
API_DIR = os.path.join(REPO_ROOT, "api")
if API_DIR not in sys.path:
    sys.path.insert(0, API_DIR)

from doc_verifier import verify_suitability_csv_from_docs  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="Auto-verify crop_suitability.csv from real PDFs in knowledge/.")
    parser.add_argument("--csv", default="", help="Optional path to crop_suitability.csv")
    parser.add_argument("--knowledge-dir", default="", help="Optional path to knowledge/ directory")
    parser.add_argument("--dry-run", action="store_true", help="Report matches without modifying CSV")
    args = parser.parse_args()

    report = verify_suitability_csv_from_docs(
        csv_path=args.csv or None,
        knowledge_dir=args.knowledge_dir or None,
        dry_run=args.dry_run,
    )
    print(json.dumps({k: v for k, v in report.items() if k != "details"}, indent=2, ensure_ascii=False))
    if report.get("docs_scanned", 0) == 0:
        print("\nNext step: Copy official ANGRAU / ICAR district crop calendar PDFs into knowledge/ and re-run:")
        print("  python scripts/verify_suitability_from_docs.py")


if __name__ == "__main__":
    main()
