"""
api/doc_verifier.py — Automatically verify rows in data/crop_suitability.csv against
real agronomy documents (PDF/TXT) placed inside knowledge/ (never fabricates sources).
"""

from __future__ import annotations

import csv
import logging
import os
import re
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_API_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.abspath(os.path.join(_API_DIR, ".."))
DEFAULT_KNOWLEDGE_DIR = os.path.join(_REPO_ROOT, "knowledge")
DEFAULT_SUITABILITY_CSV = os.path.join(_REPO_ROOT, "data", "crop_suitability.csv")

_CROP_ALIASES: Dict[str, Tuple[str, ...]] = {
    "rice": ("rice", "paddy", "oryza"),
    "maize": ("maize", "corn"),
    "groundnut": ("groundnut", "peanut"),
    "cotton": ("cotton", "kapas"),
    "chilli": ("chilli", "chillies", "chili", "chillis"),
    "tomato": ("tomato",),
    "wheat": ("wheat",),
    "chickpea": ("chickpea", "bengal gram", "bengalgram", "gram"),
    "mustard": ("mustard", "rapeseed"),
    "potato": ("potato",),
}

_NEGATIVE_CUES = (
    "unsuitable", "not suitable", "avoid", "poor", "too warm", "humid",
    "percolation", "flower drop", "degrades", "off-season", "strictly",
    "limited", "stress", "not recommended",
)


def _extract_document_pages(knowledge_dir: str) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Extract lowercase text per page from real PDF/TXT docs in knowledge/ (skips READMEs & kcc/)."""
    pages: List[Dict[str, Any]] = []
    scanned_files: List[str] = []
    if not os.path.isdir(knowledge_dir):
        return pages, scanned_files

    pdf_files: List[str] = []
    txt_files: List[str] = []
    for root, dirs, files in os.walk(knowledge_dir):
        # Skip raw Q&A directory (not suitability calendars)
        dirs[:] = [d for d in dirs if d.lower() != "kcc"]
        for fn in sorted(files):
            low = fn.lower()
            if low == "readme.md":
                continue
            full = os.path.join(root, fn)
            if low.endswith(".pdf"):
                pdf_files.append(full)
            elif low.endswith((".txt", ".md")):
                txt_files.append(full)

    if pdf_files:
        try:
            import fitz  # PyMuPDF (kept optional for serverless deploys)
        except ImportError:
            logger.warning("PyMuPDF (fitz) is not installed; skipping %d PDF file(s).", len(pdf_files))
            fitz = None

        if fitz is not None:
            for path in pdf_files:
                rel = os.path.relpath(path, knowledge_dir).replace("\\", "/")
                try:
                    doc = fitz.open(path)
                    scanned_files.append(rel)
                    for idx, page in enumerate(doc, start=1):
                        txt = re.sub(r"\s+", " ", page.get_text("text") or "").strip().lower()
                        if txt:
                            pages.append({"source": rel, "page": idx, "text": txt})
                    doc.close()
                except Exception as exc:
                    logger.warning("Failed reading knowledge PDF %s: %s", rel, exc)

    for path in txt_files:
        rel = os.path.relpath(path, knowledge_dir).replace("\\", "/")
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                txt = re.sub(r"\s+", " ", f.read() or "").strip().lower()
            scanned_files.append(rel)
            if txt:
                pages.append({"source": rel, "page": 1, "text": txt})
        except Exception as exc:
            logger.warning("Failed reading knowledge text %s: %s", rel, exc)

    return pages, scanned_files


def _match_row_against_page(row: Dict[str, str], page_text: str) -> int:
    """Return confidence score (>0) if page_text genuinely supports the row, else 0."""
    crop = str(row.get("crop") or "").strip().lower()
    aliases = _CROP_ALIASES.get(crop, (crop,))
    if not any(re.search(rf"\b{re.escape(a)}\b", page_text) for a in aliases if a):
        return 0

    signals = 0

    seasons = [s.strip().lower() for s in str(row.get("season") or "").split(";") if s.strip()]
    if any(re.search(rf"\b{re.escape(s)}\b", page_text) for s in seasons):
        signals += 1

    soils = [s.strip().lower() for s in str(row.get("soil") or "").split(";") if s.strip()]
    if any(re.search(rf"\b{re.escape(s)}\b", page_text) for s in soils):
        signals += 1

    zones_raw = str(row.get("district_zone") or "").lower()
    zone_tokens = set()
    for part in zones_raw.replace(";", " ").replace("-", " ").split():
        if len(part) >= 4 and part not in {"ap", "all"}:
            zone_tokens.add(part)
    if any(z in page_text for z in zone_tokens) or "andhra pradesh" in page_text:
        signals += 1

    ph_min = str(row.get("ph_min") or "").strip()
    ph_max = str(row.get("ph_max") or "").strip()
    if ph_min and ph_max and ("ph" in page_text and (ph_min in page_text or ph_max in page_text)):
        signals += 1

    is_suitable = str(row.get("suitable") or "").strip().lower() == "yes"
    if not is_suitable:
        reason = str(row.get("reason_unsuitable") or "").lower()
        reason_words = [w for w in re.findall(r"[a-z]{4,}", reason) if w not in {"coastal", "andhra", "pradesh", "crop", "outside"}]
        has_neg_cue = any(cue in page_text for cue in _NEGATIVE_CUES)
        has_reason_hit = sum(1 for w in reason_words if w in page_text) >= 2
        if not (has_neg_cue or has_reason_hit):
            return 0
        signals += 1

    return signals if signals >= 2 else 0


def verify_suitability_csv_from_docs(
    csv_path: Optional[str] = None,
    knowledge_dir: Optional[str] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """
    Scan documents in knowledge/ and update data/crop_suitability.csv rows with exact
    <document> (Page N) citations and VERIFIED status ONLY when supported by real pages.
    """
    target_csv = os.path.abspath(csv_path or os.environ.get("CROP_SUITABILITY_CSV", "").strip() or DEFAULT_SUITABILITY_CSV)
    target_kdir = os.path.abspath(knowledge_dir or DEFAULT_KNOWLEDGE_DIR)

    if not os.path.exists(target_csv):
        return {
            "ok": False,
            "error": f"Suitability CSV not found: {target_csv}",
            "docs_scanned": 0,
            "total_rows": 0,
            "verified_rows": 0,
            "unverified_rows": 0,
        }

    pages, scanned_files = _extract_document_pages(target_kdir)

    with open(target_csv, "r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        fieldnames = list(reader.fieldnames or [])
        rows = list(reader)

    verified_count = 0
    unverified_count = 0
    details: List[Dict[str, Any]] = []

    for row in rows:
        best_score = 0
        best_page: Optional[Dict[str, Any]] = None
        for pg in pages:
            sc = _match_row_against_page(row, pg["text"])
            if sc > best_score:
                best_score = sc
                best_page = pg

        if best_page is not None:
            cite = f"{best_page['source']} (Page {best_page['page']})"
            row["source_note"] = cite
            row["verification_status"] = "VERIFIED"
            verified_count += 1
            details.append({
                "crop": row.get("crop", ""),
                "district_zone": row.get("district_zone", ""),
                "status": "VERIFIED",
                "citation": cite,
            })
        else:
            existing_status = str(row.get("verification_status") or "").strip().upper()
            if existing_status == "VERIFIED" and not pages:
                # Preserve already manually-verified rows if no local docs scanned
                verified_count += 1
                details.append({
                    "crop": row.get("crop", ""),
                    "district_zone": row.get("district_zone", ""),
                    "status": "VERIFIED",
                    "citation": row.get("source_note", ""),
                })
            else:
                row["verification_status"] = "UNVERIFIED"
                if not str(row.get("source_note") or "").strip():
                    row["source_note"] = "UNVERIFIED - data source needed (supply ANGRAU/ICAR district crop calendar)"
                unverified_count += 1
                details.append({
                    "crop": row.get("crop", ""),
                    "district_zone": row.get("district_zone", ""),
                    "status": "UNVERIFIED",
                    "citation": "",
                })

    if not dry_run and pages:
        with open(target_csv, "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)

    return {
        "ok": True,
        "csv_path": target_csv,
        "knowledge_dir": target_kdir,
        "docs_scanned": len(scanned_files),
        "scanned_files": scanned_files,
        "pages_indexed": len(pages),
        "total_rows": len(rows),
        "verified_rows": verified_count,
        "unverified_rows": unverified_count,
        "updated_csv": bool(not dry_run and pages),
        "message": (
            f"Verified {verified_count}/{len(rows)} rows from {len(scanned_files)} document(s)."
            if scanned_files else
            "No agronomy PDF/TXT documents found in knowledge/. Rows remain UNVERIFIED until official ANGRAU/ICAR PDFs are added."
        ),
        "details": details,
    }
