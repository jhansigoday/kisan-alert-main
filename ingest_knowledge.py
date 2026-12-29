"""
ingest_knowledge.py — Ingest ICAR / ANGRAU agricultural PDFs from /knowledge
and optional Kisan Call Centre (data.gov.in) CSVs from /knowledge/kcc into a
persistent local ChromaDB vector store with source + page metadata.

Usage:
    python ingest_knowledge.py
    python ingest_knowledge.py --knowledge_dir ./knowledge --kcc_dir ./knowledge/kcc --chunk_size 500 --overlap 80
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys

import fitz  # PyMuPDF

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "api"))
from rag_engine import (  # noqa: E402
    COLLECTION_NAME,
    KCC_DIR,
    KNOWLEDGE_DIR,
    VECTOR_STORE_DIR,
    get_active_embedding_info,
    get_embedding_function,
    reset_rag_cache,
)
from kcc_loader import ingest_kcc_directory  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def chunk_text(text: str, chunk_size: int = 500, overlap: int = 80) -> list:
    cleaned = " ".join((text or "").split())
    if not cleaned:
        return []
    chunks = []
    start = 0
    step = max(1, chunk_size - overlap)
    while start < len(cleaned):
        end = start + chunk_size
        piece = cleaned[start:end].strip()
        if len(piece) >= 30:
            chunks.append(piece)
        if end >= len(cleaned):
            break
        start += step
    return chunks


def ingest_pdfs(
    knowledge_dir: str = KNOWLEDGE_DIR,
    vector_dir: str = VECTOR_STORE_DIR,
    chunk_size: int = 500,
    overlap: int = 80,
) -> dict:
    import chromadb

    os.makedirs(knowledge_dir, exist_ok=True)
    pdf_paths = []
    for root, _, files in os.walk(knowledge_dir):
        for fn in sorted(files):
            if fn.lower().endswith(".pdf"):
                pdf_paths.append(os.path.join(root, fn))

    emb_info = get_active_embedding_info(vector_dir=vector_dir)
    if not pdf_paths:
        return {
            "status": "empty",
            "pdfs_ingested": 0,
            "chunks_indexed": 0,
            "embedding_model": emb_info["embedding_backend"],
            "is_fallback_embedding": emb_info["is_fallback_embedding"],
            "warning": emb_info["warning"],
            "message": f"No PDF files found in {knowledge_dir}.",
        }

    embed_fn, embed_label = get_embedding_function(vector_dir=vector_dir)
    if embed_label.startswith("local_multilingual_hash"):
        embed_type = "local_hash"
    elif embed_label.startswith("chroma_default"):
        embed_type = "chroma_default"
    else:
        embed_type = "sentence_transformers"

    os.makedirs(vector_dir, exist_ok=True)
    client = chromadb.PersistentClient(path=vector_dir)
    existing = [c.name for c in client.list_collections()]
    if COLLECTION_NAME in existing:
        client.delete_collection(name=COLLECTION_NAME)
    collection = client.create_collection(
        name=COLLECTION_NAME,
        embedding_function=embed_fn,
        metadata={"hnsw:space": "cosine"},
    )

    all_ids, all_docs, all_metas = [], [], []
    for pdf_path in pdf_paths:
        rel_name = os.path.relpath(pdf_path, knowledge_dir).replace("\\", "/")
        doc = fitz.open(pdf_path)
        for page_idx in range(len(doc)):
            page_num = page_idx + 1
            page_text = doc[page_idx].get_text("text") or ""
            for chunk_idx, chunk in enumerate(chunk_text(page_text, chunk_size=chunk_size, overlap=overlap)):
                cid = f"{rel_name}::p{page_num}::c{chunk_idx}"
                all_ids.append(cid)
                all_docs.append(chunk)
                all_metas.append({"source": rel_name, "page": page_num})
        doc.close()

    if not all_docs:
        return {
            "status": "no_text",
            "pdfs_ingested": len(pdf_paths),
            "chunks_indexed": 0,
            "embedding_model": embed_label,
            "message": "PDFs contained no extractable text.",
        }

    batch_size = 100
    for i in range(0, len(all_docs), batch_size):
        collection.add(
            ids=all_ids[i : i + batch_size],
            documents=all_docs[i : i + batch_size],
            metadatas=all_metas[i : i + batch_size],
        )

    meta_path = os.path.join(vector_dir, "index_meta.json")
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "embedding_type": embed_type,
                "embedding_model": embed_label,
                "is_fallback_embedding": emb_info["is_fallback_embedding"],
                "warning": emb_info["warning"],
                "pdfs_ingested": len(pdf_paths),
                "chunks_indexed": len(all_docs),
                "chunk_size": chunk_size,
                "overlap": overlap,
            },
            f,
            indent=2,
        )

    reset_rag_cache()
    return {
        "status": "ok",
        "pdfs_ingested": len(pdf_paths),
        "chunks_indexed": len(all_docs),
        "embedding_model": embed_label,
        "is_fallback_embedding": emb_info["is_fallback_embedding"],
        "warning": emb_info["warning"],
        "vector_store_dir": vector_dir,
    }


def main():
    parser = argparse.ArgumentParser(description="Ingest ICAR/ANGRAU PDFs and KCC CSVs into ChromaDB.")
    parser.add_argument("--knowledge_dir", default=KNOWLEDGE_DIR, help="Folder containing agricultural PDFs.")
    parser.add_argument("--kcc_dir", default=KCC_DIR, help="Folder containing KCC CSV files.")
    parser.add_argument("--vector_dir", default=VECTOR_STORE_DIR, help="Output ChromaDB persistence folder.")
    parser.add_argument("--chunk_size", type=int, default=500, help="Characters per chunk.")
    parser.add_argument("--overlap", type=int, default=80, help="Character overlap between chunks.")
    parser.add_argument("--status", action="store_true", help="Print 'indexed documents: N' status and exit.")
    args = parser.parse_args()

    if args.status:
        from rag_engine import get_rag_status
        st = get_rag_status()
        print(st["status_text"])
        if st["indexed_documents"] == 0:
            print(st["empty_message_en"])
        print(json.dumps(st, indent=2, ensure_ascii=False))
        return

    pdf_res = ingest_pdfs(
        knowledge_dir=args.knowledge_dir,
        vector_dir=args.vector_dir,
        chunk_size=args.chunk_size,
        overlap=args.overlap,
    )
    kcc_res = ingest_kcc_directory(kcc_dir=args.kcc_dir, vector_dir=args.vector_dir)
    out = {"pdfs": pdf_res, "kcc": kcc_res}
    if pdf_res.get("pdfs_ingested", 0) > 0:
        from doc_verifier import verify_suitability_csv_from_docs
        out["suitability_verification"] = verify_suitability_csv_from_docs(knowledge_dir=args.knowledge_dir)
    if pdf_res.get("warning") or kcc_res.get("warning"):
        logger.warning(pdf_res.get("warning") or kcc_res.get("warning"))
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
