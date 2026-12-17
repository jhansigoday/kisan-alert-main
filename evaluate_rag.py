"""
evaluate_rag.py — Evaluate RAG retrieval & answer grounding on a seeded,
held-out split of Kisan Call Centre (KCC) Q&A pairs plus out-of-domain queries.

Held-out pairs are strictly excluded from the evaluation index. Every output
records the exact embedding backend used and flags hash fallback results as
"FALLBACK EMBEDDING, not representative".

Usage:
    python evaluate_rag.py
    python evaluate_rag.py --kcc_dir ./knowledge/kcc --seed 42 --holdout_fraction 0.2
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import random
import re
import sys
import tempfile
from typing import Dict, List, Optional, Set, Tuple

REPO_ROOT = os.path.abspath(os.path.dirname(__file__))
API_DIR = os.path.join(REPO_ROOT, "api")
if API_DIR not in sys.path:
    sys.path.insert(0, API_DIR)

import rag_engine  # noqa: E402
from kcc_loader import ingest_kcc_rows, load_kcc_rows  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

RESULTS_DIR = os.path.join(REPO_ROOT, "results")

_STOPWORDS = {
    "this", "that", "with", "from", "your", "have", "what", "which", "crop",
    "farm", "plant", "apply", "spray", "expert", "answer", "question", "state",
    "andhra", "pradesh", "telangana", "please", "use", "for", "and", "the", "are",
}

DEFAULT_OOD_QUERIES = [
    "How to repair a cracked smartphone OLED display?",
    "Explain quantum entanglement in superconducting qubits.",
    "Best cryptocurrency trading indicators for intraday futures.",
    "Who won the last Formula 1 Grand Prix qualifying round?",
    "How do I configure a Kubernetes ingress TLS secret?",
    "Recipe for chocolate croissant pastry lamination at home.",
    "Why is the Andromeda galaxy approaching the Milky Way?",
    "Compare Python asyncio event loops with Rust tokio.",
]


def _content_tokens(text: str) -> Set[str]:
    toks = re.findall(r"[\w\u0c00-\u0c7f]+", str(text or "").lower())
    return {t for t in toks if len(t) >= 4 and t not in _STOPWORDS}


def _keyword_f1(pred_text: str, ref_text: str) -> float:
    p_toks = _content_tokens(pred_text)
    r_toks = _content_tokens(ref_text)
    if not p_toks or not r_toks:
        return 0.0
    overlap = len(p_toks & r_toks)
    if overlap == 0:
        return 0.0
    prec = overlap / len(p_toks)
    rec = overlap / len(r_toks)
    return 2.0 * prec * rec / (prec + rec)


def _is_chunk_match(chunk: dict, heldout_row: dict) -> bool:
    """Match if chunk shares the target crop (when specific) or meaningful answer topic tokens."""
    target_crop = str(heldout_row.get("crop", "")).strip().lower()
    chunk_crop = str(chunk.get("crop", "")).strip().lower()
    chunk_text = str(chunk.get("text", "")).lower()

    crop_hit = bool(target_crop and target_crop != "general" and (target_crop in chunk_crop or target_crop in chunk_text))
    ref_toks = _content_tokens(heldout_row.get("answer", ""))
    chk_toks = _content_tokens(chunk_text)
    topic_overlap = len(ref_toks & chk_toks) >= 2
    return crop_hit or topic_overlap


def split_kcc_holdout(
    rows: List[dict],
    *,
    seed: int = 42,
    holdout_fraction: float = 0.20,
    max_holdout: Optional[int] = None,
) -> Tuple[List[dict], List[dict]]:
    """Deterministic seeded holdout split guaranteeing disjoint row_ids."""
    if len(rows) < 2:
        raise ValueError("Need at least 2 KCC rows to create a held-out evaluation split.")
    shuffled = list(rows)
    random.Random(seed).shuffle(shuffled)
    n_hold = max(1, int(round(len(shuffled) * holdout_fraction)))
    if max_holdout is not None:
        n_hold = min(n_hold, max_holdout)
    n_hold = min(n_hold, len(shuffled) - 1)
    heldout = shuffled[:n_hold]
    indexed = shuffled[n_hold:]
    return indexed, heldout


def run_rag_evaluation(
    *,
    kcc_dir: str = rag_engine.KCC_DIR,
    seed: int = 42,
    holdout_fraction: float = 0.20,
    max_holdout: Optional[int] = 200,
    min_similarity: float = rag_engine.DEFAULT_MIN_SIMILARITY,
    ood_queries: Optional[List[str]] = None,
    output_dir: str = RESULTS_DIR,
) -> dict:
    parsed = load_kcc_rows(kcc_dir)
    rows = parsed["rows"]
    if len(rows) < 2:
        raise FileNotFoundError(
            f"Need at least 2 AP/Telangana KCC rows in {kcc_dir} to evaluate RAG "
            f"(found {len(rows)}). Download data.gov.in Kisan Call Centre CSV into knowledge/kcc/ first."
        )

    index_rows, heldout_rows = split_kcc_holdout(
        rows, seed=seed, holdout_fraction=holdout_fraction, max_holdout=max_holdout
    )
    heldout_ids = {r["row_id"] for r in heldout_rows}
    index_ids = {r["row_id"] for r in index_rows}
    assert heldout_ids.isdisjoint(index_ids)

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as eval_vec_dir:
        ingest_res = ingest_kcc_rows(
            rows,
            vector_dir=eval_vec_dir,
            collection_name=rag_engine.COLLECTION_KCC,
            exclude_ids=heldout_ids,
            recreate=True,
        )

        emb_info = rag_engine.get_active_embedding_info(vector_dir=eval_vec_dir)
        status_note = emb_info["warning"] or "Real embedding model active"

        hit1, hit3, hit5 = 0, 0, 0
        kw_f1s: List[float] = []

        for qrow in heldout_rows:
            res = rag_engine.retrieve_knowledge(
                qrow["question"],
                top_k=5,
                min_similarity=min_similarity,
                include_kcc=True,
                vector_dir=eval_vec_dir,
            )
            chunks = res.get("chunks", [])
            if any(_is_chunk_match(c, qrow) for c in chunks[:1]):
                hit1 += 1
            if any(_is_chunk_match(c, qrow) for c in chunks[:3]):
                hit3 += 1
            if any(_is_chunk_match(c, qrow) for c in chunks[:5]):
                hit5 += 1

            top_text = chunks[0]["text"] if chunks else ""
            kw_f1s.append(_keyword_f1(top_text, qrow["answer"]))

        ood_list = ood_queries or DEFAULT_OOD_QUERIES
        ood_rejected = 0
        for ood_q in ood_list:
            ores = rag_engine.retrieve_knowledge(
                ood_q,
                top_k=3,
                min_similarity=max(min_similarity, 0.35),
                include_kcc=True,
                vector_dir=eval_vec_dir,
            )
            if not ores.get("found"):
                ood_rejected += 1
        rag_engine.reset_rag_cache()

    n_h = len(heldout_rows)
    n_ood = len(ood_list)
    report = {
        "status": status_note,
        "embedding_backend": emb_info["embedding_backend"],
        "is_fallback_embedding": emb_info["is_fallback_embedding"],
        "embedding_warning": emb_info["warning"],
        "seed": seed,
        "kcc_files_scanned": parsed["files_scanned"],
        "indexed_pairs_count": ingest_res["rows_indexed"],
        "held_out_pairs_count": n_h,
        "overlap_between_index_and_holdout": len(heldout_ids & index_ids),
        "min_similarity": min_similarity,
        "hit_at_1": round(hit1 / n_h, 4),
        "hit_at_3": round(hit3 / n_h, 4),
        "hit_at_5": round(hit5 / n_h, 4),
        "avg_answer_keyword_f1": round(sum(kw_f1s) / n_h, 4),
        "metric_limitations": (
            "Keyword F1 measures token overlap with the held-out expert answer; it under-scores paraphrases "
            "and cross-lingual Telugu/English equivalents. When is_fallback_embedding is true, scores use "
            "lexical hash buckets (FALLBACK EMBEDDING, not representative)."
        ),
        "ood_samples_count": n_ood,
        "ood_no_source_rate": round(ood_rejected / max(n_ood, 1), 4),
    }

    os.makedirs(output_dir, exist_ok=True)
    json_path = os.path.join(output_dir, "rag_eval_report.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    csv_path = os.path.join(output_dir, "rag_eval_summary.csv")
    csv_fields = [
        "status", "embedding_backend", "is_fallback_embedding", "seed",
        "indexed_pairs_count", "held_out_pairs_count",
        "hit_at_1", "hit_at_3", "hit_at_5", "avg_answer_keyword_f1",
        "ood_samples_count", "ood_no_source_rate",
    ]
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        if emb_info["is_fallback_embedding"]:
            f.write(f"# {rag_engine.FALLBACK_EMBEDDING_WARNING} | backend={emb_info['embedding_backend']}\n")
        else:
            f.write(f"# embedding_backend={emb_info['embedding_backend']}\n")
        writer = csv.DictWriter(f, fieldnames=csv_fields)
        writer.writeheader()
        writer.writerow({k: report[k] for k in csv_fields})

    logger.info("Saved RAG evaluation JSON to %s", json_path)
    logger.info("Saved RAG evaluation CSV to %s", csv_path)
    return report


def main():
    parser = argparse.ArgumentParser(description="Evaluate KCC retrieval + OOD rejection with strict held-out split.")
    parser.add_argument("--kcc_dir", default=rag_engine.KCC_DIR, help="Directory with KCC CSV files.")
    parser.add_argument("--seed", type=int, default=42, help="Random seed for holdout split.")
    parser.add_argument("--holdout_fraction", type=float, default=0.20, help="Fraction of KCC rows held out.")
    parser.add_argument("--max_holdout", type=int, default=200, help="Cap held-out query count for runtime.")
    parser.add_argument("--min_similarity", type=float, default=rag_engine.DEFAULT_MIN_SIMILARITY, help="Cosine similarity threshold.")
    parser.add_argument("--output_dir", default=RESULTS_DIR, help="Output folder (default: results/).")
    args = parser.parse_args()

    try:
        report = run_rag_evaluation(
            kcc_dir=args.kcc_dir,
            seed=args.seed,
            holdout_fraction=args.holdout_fraction,
            max_holdout=args.max_holdout,
            min_similarity=args.min_similarity,
            output_dir=args.output_dir,
        )
        print(json.dumps(report, indent=2))
    except FileNotFoundError as exc:
        logger.error("%s", exc)
        sys.exit(1)


if __name__ == "__main__":
    main()
