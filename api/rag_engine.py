"""
api/rag_engine.py — Local ChromaDB RAG retrieval with multilingual embeddings.
Ingests PDF chunks from /knowledge via ingest_knowledge.py and retrieves
relevant document + page citations for the Kisan Alert chatbot.
"""

import hashlib
import json
import os
import re
from typing import Optional

import numpy as np

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
KNOWLEDGE_DIR = os.path.join(REPO_ROOT, "knowledge")
VECTOR_STORE_DIR = os.path.join(REPO_ROOT, "vector_store")
COLLECTION_NAME = "krishakseva_knowledge"
DEFAULT_MULTILINGUAL_MODEL = "paraphrase-multilingual-MiniLM-L12-v2"
DEFAULT_MIN_SIMILARITY = 0.25

_chroma_client = None
_collection = None
_embed_fn_cache = None


class LocalMultilingualHashEmbeddingFunction:
    """Offline fallback Chroma EmbeddingFunction supporting English & Telugu Unicode n-grams."""

    def __init__(self, dim: int = 384):
        self.dim = dim

    @staticmethod
    def name() -> str:
        return "local_multilingual_hash"

    @staticmethod
    def is_legacy() -> bool:
        return False

    def get_config(self) -> dict:
        return {"dim": self.dim}

    @staticmethod
    def build_from_config(config: dict):
        return LocalMultilingualHashEmbeddingFunction(dim=int(config.get("dim", 384)))

    def embed_query(self, input: list) -> list:
        return self.__call__(input)

    def __call__(self, input: list) -> list:
        vectors = []
        for text in input:
            vec = np.zeros(self.dim, dtype=np.float32)
            cleaned = re.sub(r"\s+", " ", str(text or "").lower()).strip()
            tokens = re.findall(r"[\w\u0c00-\u0c7f]+", cleaned)
            features = list(tokens)
            for tok in tokens:
                if len(tok) >= 3:
                    for i in range(len(tok) - 2):
                        features.append(tok[i : i + 3])
            for feat in features:
                digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
                idx = int.from_bytes(digest[:4], "little") % self.dim
                sign = 1.0 if (digest[4] & 1) == 0 else -1.0
                vec[idx] += sign
            norm = float(np.linalg.norm(vec))
            if norm > 0:
                vec /= norm
            vectors.append(vec.tolist())
        return vectors


def get_embedding_function(model_name: Optional[str] = None):
    """Return multilingual SentenceTransformer embedding function if available, else Chroma default or offline hash fallback."""
    global _embed_fn_cache
    target_model = model_name or os.environ.get("RAG_EMBEDDING_MODEL", DEFAULT_MULTILINGUAL_MODEL)

    # Check index metadata so query embedder always matches indexed vectors
    meta_path = os.path.join(VECTOR_STORE_DIR, "index_meta.json")
    if model_name is None and os.path.exists(meta_path):
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                meta = json.load(f)
            if meta.get("embedding_type") == "local_hash":
                return LocalMultilingualHashEmbeddingFunction(), "local_multilingual_hash (offline)"
            if meta.get("embedding_type") == "chroma_default":
                from chromadb.utils.embedding_functions import DefaultEmbeddingFunction
                return DefaultEmbeddingFunction(), "chroma_default (all-MiniLM-L6-v2 ONNX)"
            if meta.get("embedding_model"):
                target_model = meta["embedding_model"]
        except Exception:
            pass

    try:
        from chromadb.utils.embedding_functions import SentenceTransformerEmbeddingFunction
        fn = SentenceTransformerEmbeddingFunction(model_name=target_model)
        # Verify model loads cleanly
        fn(["test"])
        return fn, f"sentence-transformers/{target_model}"
    except Exception:
        pass

    try:
        from chromadb.utils.embedding_functions import DefaultEmbeddingFunction
        fn = DefaultEmbeddingFunction()
        fn(["test"])
        return fn, "chroma_default (all-MiniLM-L6-v2 ONNX)"
    except Exception:
        return LocalMultilingualHashEmbeddingFunction(), "local_multilingual_hash (offline)"


def _get_collection(create: bool = False):
    global _chroma_client, _collection
    if not os.path.exists(VECTOR_STORE_DIR) and not create:
        return None
    try:
        import chromadb
        if _chroma_client is None:
            os.makedirs(VECTOR_STORE_DIR, exist_ok=True)
            _chroma_client = chromadb.PersistentClient(path=VECTOR_STORE_DIR)
        embed_fn, _ = get_embedding_function()
        if create:
            _collection = _chroma_client.get_or_create_collection(
                name=COLLECTION_NAME,
                embedding_function=embed_fn,
                metadata={"hnsw:space": "cosine"},
            )
        else:
            existing = [c.name for c in _chroma_client.list_collections()]
            if COLLECTION_NAME not in existing:
                return None
            _collection = _chroma_client.get_collection(
                name=COLLECTION_NAME,
                embedding_function=embed_fn,
            )
        return _collection
    except Exception as e:
        print("Chroma collection unavailable:", e)
        return None


def reset_rag_cache():
    global _chroma_client, _collection, _embed_fn_cache
    _chroma_client = None
    _collection = None
    _embed_fn_cache = None


def get_rag_status() -> dict:
    meta_path = os.path.join(VECTOR_STORE_DIR, "index_meta.json")
    meta = {}
    if os.path.exists(meta_path):
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                meta = json.load(f)
        except Exception:
            pass

    pdfs = []
    if os.path.isdir(KNOWLEDGE_DIR):
        for root, _, files in os.walk(KNOWLEDGE_DIR):
            for fn in files:
                if fn.lower().endswith(".pdf"):
                    pdfs.append(os.path.relpath(os.path.join(root, fn), KNOWLEDGE_DIR))

    col = _get_collection(create=False)
    chunk_count = col.count() if col is not None else 0
    return {
        "vector_store_ready": col is not None and chunk_count > 0,
        "chunk_count": chunk_count,
        "pdf_count": len(pdfs),
        "pdfs": sorted(pdfs),
        "embedding_model": meta.get("embedding_model", "not indexed"),
    }


def retrieve_knowledge(query: str, top_k: int = 4, min_similarity: float = DEFAULT_MIN_SIMILARITY) -> dict:
    """Query local ChromaDB vector store and return matching chunks with document + page citations."""
    col = _get_collection(create=False)
    if col is None:
        return {"vector_store_ready": False, "found": False, "chunks": [], "doc_count": 0}

    total_chunks = col.count()
    if total_chunks == 0:
        return {"vector_store_ready": False, "found": False, "chunks": [], "doc_count": 0}

    n_results = min(top_k, total_chunks)
    res = col.query(
        query_texts=[query],
        n_results=n_results,
        include=["documents", "metadatas", "distances"],
    )

    docs = (res.get("documents") or [[]])[0]
    metas = (res.get("metadatas") or [[]])[0]
    dists = (res.get("distances") or [[]])[0]

    chunks = []
    for doc_text, meta, dist in zip(docs, metas, dists):
        similarity = 1.0 - float(dist)
        if similarity < min_similarity:
            continue
        meta = meta or {}
        chunks.append({
            "source": meta.get("source", "unknown.pdf"),
            "page": int(meta.get("page", 1)),
            "score": round(similarity, 4),
            "text": doc_text.strip(),
        })

    return {
        "vector_store_ready": True,
        "found": len(chunks) > 0,
        "chunks": chunks,
        "doc_count": total_chunks,
    }


def is_live_weather_or_profile_query(message: str) -> bool:
    """Identify queries answered directly from Open-Meteo weather, farmer profile, or greetings."""
    msg = (message or "").lower().strip()
    words = set(msg.split())
    greetings = {"hello", "hi", "hey", "helo", "namaskaram", "నమస్కారం", "హాయ్"}
    if words & greetings and len(words) <= 4:
        return True

    weather_terms = ("rain", "weather", "forecast", "temperature", "humidity", "today", "tomorrow", "week", "వర్ష", "వాతావరణ", "రేపు", "ఈరోజు")
    if any(t in msg for t in weather_terms):
        return True

    profile_terms = ("my land", "my soil", "my farm", "fits my land", "for my land", "నా భూమి", "నా పొలం")
    if any(t in msg for t in profile_terms):
        return True

    return False
