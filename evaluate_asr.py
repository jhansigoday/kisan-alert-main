"""
evaluate_asr.py — Evaluate speech recognition (api/asr.py) Word Error Rate (WER)
and empty/fallback transcript share against a labelled folder of short audio clips.

Requires:
  1. --audio_dir: folder containing audio clips (.wav/.mp3/.ogg/.m4a)
  2. --transcripts_csv: CSV with columns 'filename,transcript' (optional 'language')

If audio_dir or transcripts_csv is missing/empty, exits cleanly with setup instructions.
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

_REPO_ROOT = Path(__file__).resolve().parent
_API_DIR = _REPO_ROOT / "api"
if str(_API_DIR) not in sys.path:
    sys.path.insert(0, str(_API_DIR))

import asr  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("evaluate_asr")


def _normalize_words(text: str) -> List[str]:
    clean = re.sub(r"[^\w\s\u0C00-\u0C7F]", " ", (text or "").lower())
    return [w for w in clean.split() if w]


def compute_wer(reference: str, hypothesis: str) -> float:
    """Compute Word Error Rate (Levenshtein word edits / ref length)."""
    ref_words = _normalize_words(reference)
    hyp_words = _normalize_words(hypothesis)
    if not ref_words:
        return 0.0 if not hyp_words else 1.0

    r_len, h_len = len(ref_words), len(hyp_words)
    dp = [[0] * (h_len + 1) for _ in range(r_len + 1)]
    for i in range(r_len + 1):
        dp[i][0] = i
    for j in range(h_len + 1):
        dp[0][j] = j
    for i in range(1, r_len + 1):
        for j in range(1, h_len + 1):
            cost = 0 if ref_words[i - 1] == hyp_words[j - 1] else 1
            dp[i][j] = min(
                dp[i - 1][j] + 1,      # deletion
                dp[i][j - 1] + 1,      # insertion
                dp[i - 1][j - 1] + cost,  # substitution
            )
    return float(dp[r_len][h_len]) / float(r_len)


def _is_empty_or_fallback(transcript: str) -> bool:
    txt = str(transcript or "").strip()
    if not txt:
        return True
    return txt.startswith("[Demo Fallback]") or txt.startswith("[ASR Error")


def run_asr_evaluation(
    audio_dir: str | Path,
    transcripts_csv: str | Path,
    output_dir: str | Path = _REPO_ROOT / "results",
) -> Dict[str, Any]:
    adir = Path(audio_dir)
    csv_path = Path(transcripts_csv)
    if not adir.exists() or not adir.is_dir():
        raise FileNotFoundError(
            f"Audio directory not found: {adir}. Place short .wav/.mp3 recordings in --audio_dir "
            "and a 'filename,transcript' CSV in --transcripts_csv, then re-run evaluate_asr.py."
        )
    if not csv_path.exists():
        raise FileNotFoundError(
            f"Reference transcripts CSV not found: {csv_path}. Create CSV with header "
            "'filename,transcript,language' and re-run evaluate_asr.py."
        )

    rows_in: List[Dict[str, str]] = []
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            fn = (row.get("filename") or "").strip()
            ref = (row.get("transcript") or "").strip()
            if fn:
                rows_in.append({"filename": fn, "transcript": ref, "language": (row.get("language") or "").strip()})

    if not rows_in:
        raise ValueError(f"No usable rows found in {csv_path} (expected columns: filename, transcript).")

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    per_file: List[Dict[str, Any]] = []
    wers: List[float] = []
    empty_count = 0

    for item in rows_in:
        clip_path = adir / item["filename"]
        if not clip_path.exists():
            raise FileNotFoundError(f"Listed audio file not found: {clip_path}")
        res = asr.transcribe_audio(str(clip_path))
        hyp = str(res.get("transcript", "") or "").strip()
        is_empty = _is_empty_or_fallback(hyp)
        if is_empty:
            empty_count += 1
        wer = 1.0 if is_empty and _normalize_words(item["transcript"]) else compute_wer(item["transcript"], hyp)
        wers.append(wer)
        per_file.append(
            {
                "filename": item["filename"],
                "expected_language": item["language"],
                "detected_language": res.get("language", ""),
                "reference": item["transcript"],
                "hypothesis": hyp,
                "empty_or_fallback": is_empty,
                "wer": round(wer, 4),
            }
        )

    total = len(per_file)
    mean_wer = round(sum(wers) / total, 4) if total else None
    empty_share = round(empty_count / total, 4) if total else None

    csv_out = out_dir / "asr_eval_summary.csv"
    with csv_out.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=["filename", "expected_language", "detected_language", "reference", "hypothesis", "empty_or_fallback", "wer"],
        )
        writer.writeheader()
        writer.writerows(per_file)

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "total_clips": total,
        "mean_wer": mean_wer,
        "empty_or_fallback_count": empty_count,
        "empty_or_fallback_share": empty_share,
        "results": per_file,
    }
    json_out = out_dir / "asr_eval_report.json"
    json_out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate Kisan Alert ASR (WER and empty-transcript share)")
    parser.add_argument("--audio_dir", default="data/asr_eval_audio", help="Folder of short farmer audio clips")
    parser.add_argument("--transcripts_csv", default="data/asr_eval_transcripts.csv", help="CSV with filename,transcript")
    parser.add_argument("--output_dir", default="results", help="Output folder (default: results)")
    args = parser.parse_args(argv)

    try:
        report = run_asr_evaluation(args.audio_dir, args.transcripts_csv, args.output_dir)
    except (FileNotFoundError, ValueError) as exc:
        print(f"ASR evaluation stopped: {exc}", file=sys.stderr)
        return 1

    print(
        f"ASR evaluation complete: clips={report['total_clips']}, "
        f"mean_WER={report['mean_wer']}, empty_share={report['empty_or_fallback_share']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
