"""
api/kcc_loader.py — Loader for Kisan Call Centre (data.gov.in) CSV files placed
in knowledge/kcc/. Filters to Andhra Pradesh and Telangana when state metadata is
present and indexes rows into a dedicated ChromaDB collection (krishakseva_kcc).

Adjust DEFAULT_KCC_COLUMN_MAP below if your CSV uses custom header names.
"""

from __future__ import annotations

import csv
import json
import logging
import os
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

import rag_engine

logger = logging.getLogger(__name__)

# Configurable column aliases (canonical field -> list of accepted CSV header names)
DEFAULT_KCC_COLUMN_MAP: Dict[str, List[str]] = {
    "question": ["QueryText", "Question", "Query", "question", "query_text", "Problem"],
    "answer": ["KccAns", "Answer", "Advice", "answer", "kcc_ans", "Solution"],
    "crop": ["Crop", "crop", "Commodity"],
    "state": ["StateName", "State", "state", "state_name"],
    "district": ["DistrictName", "District", "district", "district_name"],
    "category": ["Category", "QueryType", "category", "Sector"],
    "year": ["Year", "CreatedOn", "year", "Date"],
}

DEFAULT_ALLOWED_STATES: Tuple[str, ...] = ("andhra pradesh", "telangana")


def _resolve_header(fieldnames: Sequence[str], candidates: Sequence[str]) -> Optional[str]:
    lower_map = {h.strip().lower(): h for h in (fieldnames or []) if h}
    for cand in candidates:
        if cand in (fieldnames or []):
            return cand
        if cand.lower() in lower_map:
            return lower_map[cand.lower()]
    return None


def _is_target_state(state_val: str, allowed_states: Tuple[str, ...]) -> bool:
    s = str(state_val or "").strip().lower()
    if not s:
        return False
    return any(st in s for st in allowed_states) or ("andhra" in s) or ("telangana" in s)


def load_kcc_rows(
    kcc_dir: str = rag_engine.KCC_DIR,
    *,
    column_map: Optional[Dict[str, List[str]]] = None,
    allowed_states: Optional[Tuple[str, ...]] = DEFAULT_ALLOWED_STATES,
) -> dict:
    """
    Parse CSV files in kcc_dir using configurable column mapping.
    When a state column exists and allowed_states is set, keep only AP & Telangana rows.
    """
    col_map = column_map or DEFAULT_KCC_COLUMN_MAP
    if not os.path.isdir(kcc_dir):
        return {"files_scanned": 0, "total_rows": 0, "filtered_out": 0, "rows": []}

    csv_files = sorted(
        os.path.join(root, fn)
        for root, _, files in os.walk(kcc_dir)
        for fn in files
        if fn.lower().endswith(".csv")
    )
    if not csv_files:
        return {"files_scanned": 0, "total_rows": 0, "filtered_out": 0, "rows": []}

    rows: List[dict] = []
    filtered_out = 0
    total_seen = 0

    for csv_path in csv_files:
        rel_name = os.path.relpath(csv_path, rag_engine.KNOWLEDGE_DIR if kcc_dir.startswith(rag_engine.KNOWLEDGE_DIR) else kcc_dir).replace("\\", "/")
        with open(csv_path, "r", encoding="utf-8-sig", errors="replace") as f:
            reader = csv.DictReader(f)
            headers = reader.fieldnames or []
            q_col = _resolve_header(headers, col_map["question"])
            a_col = _resolve_header(headers, col_map["answer"])
            crop_col = _resolve_header(headers, col_map["crop"])
            state_col = _resolve_header(headers, col_map["state"])
            dist_col = _resolve_header(headers, col_map["district"])

            if not q_col or not a_col:
                logger.warning("Skipping KCC CSV %s: could not match question/answer columns in %s", rel_name, headers)
                continue

            for idx, rec in enumerate(reader, start=1):
                total_seen += 1
                state_val = str(rec.get(state_col, "") if state_col else "").strip()
                if state_col and allowed_states and not _is_target_state(state_val, allowed_states):
                    filtered_out += 1
                    continue

                q_text = " ".join(str(rec.get(q_col, "") or "").split())
                a_text = " ".join(str(rec.get(a_col, "") or "").split())
                if not q_text or not a_text:
                    filtered_out += 1
                    continue

                crop_val = str(rec.get(crop_col, "") if crop_col else "").strip() or "General"
                dist_val = str(rec.get(dist_col, "") if dist_col else "").strip()
                row_id = f"kcc::{rel_name}::row{idx}"
                doc_text = f"Crop: {crop_val} | Question: {q_text} | Expert Answer: {a_text}"
                if state_val:
                    doc_text += f" | State: {state_val}"

                rows.append(
                    {
                        "row_id": row_id,
                        "source": rel_name,
                        "row_num": idx,
                        "question": q_text,
                        "answer": a_text,
                        "crop": crop_val,
                        "state": state_val,
                        "district": dist_val,
                        "document_text": doc_text,
                    }
                )

    return {
        "files_scanned": len(csv_files),
        "total_rows": total_seen,
        "filtered_out": filtered_out,
        "rows": rows,
    }


def ingest_kcc_rows(
    rows: Sequence[dict],
    *,
    vector_dir: str = rag_engine.VECTOR_STORE_DIR,
    collection_name: str = rag_engine.COLLECTION_KCC,
    exclude_ids: Optional[Set[str]] = None,
    recreate: bool = True,
) -> dict:
    """Index parsed KCC rows into ChromaDB separate collection with source metadata."""
    import chromadb

    excluded = exclude_ids or set()
    kept_rows = [r for r in rows if r["row_id"] not in excluded]
    if not kept_rows:
        return {"status": "empty", "rows_indexed": 0, "excluded_rows": len(rows) - len(kept_rows)}

    emb_fn, emb_label = rag_engine.get_embedding_function(vector_dir=vector_dir)
    emb_info = rag_engine.get_active_embedding_info(vector_dir=vector_dir)

    os.makedirs(vector_dir, exist_ok=True)
    client = chromadb.PersistentClient(path=vector_dir)
    existing = [c.name for c in client.list_collections()]
    if recreate and collection_name in existing:
        client.delete_collection(name=collection_name)

    collection = client.get_or_create_collection(
        name=collection_name,
        embedding_function=emb_fn,
        metadata={"hnsw:space": "cosine"},
    )

    ids = [r["row_id"] for r in kept_rows]
    docs = [r["document_text"] for r in kept_rows]
    metas = [
        {
            "source": r["source"],
            "page": int(r["row_num"]),
            "row_num": int(r["row_num"]),
            "crop": r["crop"],
            "state": r["state"],
            "district": r["district"],
            "collection": "kcc",
        }
        for r in kept_rows
    ]

    batch_size = 100
    for i in range(0, len(docs), batch_size):
        collection.add(
            ids=ids[i : i + batch_size],
            documents=docs[i : i + batch_size],
            metadatas=metas[i : i + batch_size],
        )

    meta_path = os.path.join(vector_dir, "kcc_meta.json")
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "collection": collection_name,
                "rows_indexed": len(kept_rows),
                "excluded_rows": len(rows) - len(kept_rows),
                "embedding_type": emb_info["embedding_type"],
                "embedding_model": emb_label,
                "is_fallback_embedding": emb_info["is_fallback_embedding"],
                "warning": emb_info["warning"],
            },
            f,
            indent=2,
        )

    rag_engine.reset_rag_cache()
    return {
        "status": "ok",
        "rows_indexed": len(kept_rows),
        "excluded_rows": len(rows) - len(kept_rows),
        "embedding_model": emb_label,
        "is_fallback_embedding": emb_info["is_fallback_embedding"],
        "warning": emb_info["warning"],
    }


def ingest_kcc_directory(
    kcc_dir: str = rag_engine.KCC_DIR,
    vector_dir: str = rag_engine.VECTOR_STORE_DIR,
) -> dict:
    parsed = load_kcc_rows(kcc_dir)
    if not parsed["rows"]:
        return {"status": "empty", "files_scanned": parsed["files_scanned"], "rows_indexed": 0}
    res = ingest_kcc_rows(parsed["rows"], vector_dir=vector_dir)
    return {**parsed, "rows": None, **res}
