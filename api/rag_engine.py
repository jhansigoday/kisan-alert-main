"""
api/rag_engine.py — Local ChromaDB RAG retrieval with multilingual embeddings,
separate PDF + KCC collections, explicit embedding-backend reporting, and
pesticide-dose grounding guardrails.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from typing import Dict, List, Optional

import numpy as np

logger = logging.getLogger(__name__)

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
KNOWLEDGE_DIR = os.path.join(REPO_ROOT, "knowledge")
KCC_DIR = os.path.join(KNOWLEDGE_DIR, "kcc")
VECTOR_STORE_DIR = os.path.join(REPO_ROOT, "vector_store")
COLLECTION_NAME = "krishakseva_knowledge"
COLLECTION_KCC = "krishakseva_kcc"
DEFAULT_MULTILINGUAL_MODEL = "paraphrase-multilingual-MiniLM-L12-v2"
DEFAULT_MIN_SIMILARITY = 0.25
FALLBACK_EMBEDDING_WARNING = "FALLBACK EMBEDDING, not representative"

CONFIRM_OFFICER_LINE_EN = (
    "Confirm pesticide selection and dosage with your local agriculture officer (RSK) before spraying."
)
CONFIRM_OFFICER_LINE_TE = (
    "పిచికారీ చేసే ముందు దయచేసి మీ స్థానిక వ్యవసాయ అధికారి (RSK) తో మందు మరియు మోతాదును తప్పనిసరిగా నిర్ధారించుకోండి."
)

_PESTICIDE_TERMS = (
    "tricyclazole", "mancozeb", "carbendazim", "imidacloprid", "chlorpyrifos",
    "azoxystrobin", "propiconazole", "hexaconazole", "copper oxychloride",
    "copper hydroxide", "chlorothalonil", "metalaxyl", "dimethoate", "fipronil",
    "spinosad", "thiamethoxam", "neem oil", "fungicide", "insecticide",
    "pesticide", "herbicide", "spray", "dose", "dosage",
    "శిలీంద్ర", "పురుగుమందు", "వేప నూనె", "పిచికారీ", "మోతాదు",
)

_DOSE_PATTERN = re.compile(
    r"\b\d+(?:\.\d+)?\s*(?:ml|g|gm|grams|gram|kg|litre|liter|l|ppm|%)\b(?:\s*(?:/|per)\s*(?:l|litre|liter|ha|acre|water))?",
    re.IGNORECASE,
)

_chroma_client = None
_collections: Dict[str, object] = {}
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


def get_embedding_function(model_name: Optional[str] = None, vector_dir: Optional[str] = None):
    """Return multilingual SentenceTransformer embedding function if available, else Chroma default or offline hash fallback."""
    global _embed_fn_cache
    vdir = vector_dir or VECTOR_STORE_DIR
    target_model = model_name or os.environ.get("RAG_EMBEDDING_MODEL", DEFAULT_MULTILINGUAL_MODEL)

    for meta_fname in ("index_meta.json", "kcc_meta.json"):
        meta_path = os.path.join(vdir, meta_fname)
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
                    break
            except Exception:
                pass

    if _embed_fn_cache is not None and model_name is None:
        return _embed_fn_cache

    try:
        from chromadb.utils.embedding_functions import SentenceTransformerEmbeddingFunction
        fn = SentenceTransformerEmbeddingFunction(model_name=target_model)
        fn(["test"])
        _embed_fn_cache = (fn, f"sentence-transformers/{target_model}")
        return _embed_fn_cache
    except Exception:
        pass

    try:
        from chromadb.utils.embedding_functions import DefaultEmbeddingFunction
        fn = DefaultEmbeddingFunction()
        fn(["test"])
        _embed_fn_cache = (fn, "chroma_default (all-MiniLM-L6-v2 ONNX)")
        return _embed_fn_cache
    except Exception:
        _embed_fn_cache = (LocalMultilingualHashEmbeddingFunction(), "local_multilingual_hash (offline)")
        return _embed_fn_cache


def get_active_embedding_info(vector_dir: Optional[str] = None) -> dict:
    """Report which embedding backend is active and whether fallback warning applies."""
    _, label = get_embedding_function(vector_dir=vector_dir)
    if label.startswith("local_multilingual_hash"):
        emb_type = "local_hash"
        is_fallback = True
    elif label.startswith("chroma_default"):
        emb_type = "chroma_default"
        is_fallback = False
    else:
        emb_type = "sentence_transformers"
        is_fallback = False
    return {
        "embedding_backend": label,
        "embedding_type": emb_type,
        "is_fallback_embedding": is_fallback,
        "warning": FALLBACK_EMBEDDING_WARNING if is_fallback else "",
    }


def _get_collection(
    collection_name: str = COLLECTION_NAME,
    *,
    create: bool = False,
    vector_dir: Optional[str] = None,
):
    global _chroma_client, _collections
    vdir = vector_dir or VECTOR_STORE_DIR
    if not os.path.exists(vdir) and not create:
        return None
    cache_key = f"{os.path.abspath(vdir)}::{collection_name}"
    try:
        import chromadb
        if _chroma_client is None or getattr(_chroma_client, "_kisan_path", None) != os.path.abspath(vdir):
            os.makedirs(vdir, exist_ok=True)
            _chroma_client = chromadb.PersistentClient(path=vdir)
            _chroma_client._kisan_path = os.path.abspath(vdir)
            _collections = {}
        embed_fn, _ = get_embedding_function(vector_dir=vdir)
        if create:
            col = _chroma_client.get_or_create_collection(
                name=collection_name,
                embedding_function=embed_fn,
                metadata={"hnsw:space": "cosine"},
            )
            _collections[cache_key] = col
            return col
        existing = [c.name for c in _chroma_client.list_collections()]
        if collection_name not in existing:
            return None
        col = _chroma_client.get_collection(
            name=collection_name,
            embedding_function=embed_fn,
        )
        _collections[cache_key] = col
        return col
    except Exception as exc:
        logger.warning("Chroma collection (%s) unavailable: %s", collection_name, exc)
        return None


def reset_rag_cache():
    global _chroma_client, _collections, _embed_fn_cache
    _chroma_client = None
    _collections = {}
    _embed_fn_cache = None


def get_rag_status() -> dict:
    meta_path = os.path.join(VECTOR_STORE_DIR, "index_meta.json")
    kcc_meta_path = os.path.join(VECTOR_STORE_DIR, "kcc_meta.json")
    meta = {}
    if os.path.exists(meta_path):
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                meta = json.load(f)
        except Exception:
            pass
    kcc_meta = {}
    if os.path.exists(kcc_meta_path):
        try:
            with open(kcc_meta_path, "r", encoding="utf-8") as f:
                kcc_meta = json.load(f)
        except Exception:
            pass

    pdfs = []
    if os.path.isdir(KNOWLEDGE_DIR):
        for root, _, files in os.walk(KNOWLEDGE_DIR):
            for fn in files:
                if fn.lower().endswith(".pdf"):
                    pdfs.append(os.path.relpath(os.path.join(root, fn), KNOWLEDGE_DIR))

    kcc_csvs = []
    if os.path.isdir(KCC_DIR):
        for fn in os.listdir(KCC_DIR):
            if fn.lower().endswith(".csv"):
                kcc_csvs.append(fn)

    store_exists = os.path.exists(VECTOR_STORE_DIR)
    col_pdf = _get_collection(COLLECTION_NAME, create=False) if store_exists else None
    col_kcc = _get_collection(COLLECTION_KCC, create=False) if store_exists else None
    pdf_chunks = col_pdf.count() if col_pdf is not None else 0
    kcc_chunks = col_kcc.count() if col_kcc is not None else 0

    if store_exists:
        emb_info = get_active_embedding_info()
    else:
        emb_info = {"embedding_backend": "not_initialized", "is_fallback_embedding": False, "warning": ""}

    indexed_docs = int(meta.get("pdfs_ingested", 0)) if pdf_chunks > 0 else 0
    if kcc_chunks > 0 and kcc_meta.get("files_ingested"):
        indexed_docs += int(kcc_meta.get("files_ingested", 0))
    status_text = f"indexed documents: {indexed_docs}"
    empty_msg_en = (
        f"{status_text}. Add ICAR or ANGRAU extension PDFs into knowledge/ "
        "(and optional AP/Telangana KCC CSVs into knowledge/kcc/), then run 'python ingest_knowledge.py'."
        if indexed_docs == 0 else ""
    )
    empty_msg_te = (
        f"{status_text}. ICAR లేదా ANGRAU PDFలను knowledge/ ఫోల్డర్‌లో (మరియు AP/తెలంగాణ KCC CSVలను knowledge/kcc/ లో) ఉంచి 'python ingest_knowledge.py' నడపండి."
        if indexed_docs == 0 else ""
    )

    return {
        "vector_store_ready": (pdf_chunks + kcc_chunks) > 0,
        "indexed_documents": indexed_docs,
        "status_text": status_text,
        "empty_message_en": empty_msg_en,
        "empty_message_te": empty_msg_te,
        "chunk_count": pdf_chunks,
        "kcc_chunk_count": kcc_chunks,
        "pdf_count": len(pdfs),
        "kcc_csv_count": len(kcc_csvs),
        "pdfs": sorted(pdfs),
        "kcc_csvs": sorted(kcc_csvs),
        "embedding_model": meta.get("embedding_model") or kcc_meta.get("embedding_model") or emb_info["embedding_backend"],
        "is_fallback_embedding": emb_info["is_fallback_embedding"],
        "embedding_warning": emb_info["warning"],
    }


def _query_one_collection(
    collection,
    query: str,
    top_k: int,
    min_similarity: float,
    col_label: str,
) -> List[dict]:
    if collection is None:
        return []
    total = collection.count()
    if total == 0:
        return []

    n_results = min(top_k, total)
    res = collection.query(
        query_texts=[query],
        n_results=n_results,
        include=["documents", "metadatas", "distances"],
    )
    docs = (res.get("documents") or [[]])[0]
    metas = (res.get("metadatas") or [[]])[0]
    dists = (res.get("distances") or [[]])[0]

    hits: List[dict] = []
    for doc_text, meta, dist in zip(docs, metas, dists):
        similarity = 1.0 - float(dist)
        if similarity < min_similarity:
            continue
        meta = meta or {}
        hits.append(
            {
                "collection": col_label,
                "source": meta.get("source", "unknown"),
                "page": int(meta.get("page", meta.get("row_num", 1))),
                "crop": meta.get("crop", ""),
                "state": meta.get("state", ""),
                "score": round(similarity, 4),
                "text": str(doc_text or "").strip(),
            }
        )
    return hits


def retrieve_knowledge(
    query: str,
    top_k: int = 4,
    min_similarity: float = DEFAULT_MIN_SIMILARITY,
    include_kcc: bool = True,
    vector_dir: Optional[str] = None,
) -> dict:
    """Query ChromaDB PDF & optional KCC collections and return cited chunks."""
    vdir = vector_dir or VECTOR_STORE_DIR
    if not os.path.exists(vdir):
        return {
            "vector_store_ready": False,
            "found": False,
            "chunks": [],
            "embedding_backend": "not_initialized",
            "embedding_warning": "",
        }

    emb_info = get_active_embedding_info(vector_dir=vdir)

    col_pdf = _get_collection(COLLECTION_NAME, create=False, vector_dir=vdir)
    col_kcc = _get_collection(COLLECTION_KCC, create=False, vector_dir=vdir) if include_kcc else None

    total_docs = (col_pdf.count() if col_pdf is not None else 0) + (col_kcc.count() if col_kcc is not None else 0)
    if total_docs == 0:
        return {
            "vector_store_ready": False,
            "found": False,
            "chunks": [],
            "doc_count": 0,
            "embedding_backend": emb_info["embedding_backend"],
            "is_fallback_embedding": emb_info["is_fallback_embedding"],
            "embedding_warning": emb_info["warning"],
        }

    chunks = _query_one_collection(col_pdf, query, top_k, min_similarity, "pdf")
    if col_kcc is not None:
        chunks.extend(_query_one_collection(col_kcc, query, top_k, min_similarity, "kcc"))

    chunks.sort(key=lambda c: c["score"], reverse=True)
    chunks = chunks[:top_k]

    return {
        "vector_store_ready": True,
        "found": len(chunks) > 0,
        "chunks": chunks,
        "doc_count": total_docs,
        "embedding_backend": emb_info["embedding_backend"],
        "is_fallback_embedding": emb_info["is_fallback_embedding"],
        "embedding_warning": emb_info["warning"],
    }


def _normalize_dose(dose_str: str) -> str:
    return " ".join(re.sub(r"[/]+", "/", dose_str.lower()).split())


def enforce_pesticide_guardrails(
    answer_text: str,
    retrieved_chunks: List[dict],
    lang: str = "en",
) -> dict:
    """
    Guardrails for pesticide names and dosages:
    1. Strip/flag any numeric dosage not present verbatim/normalized in retrieved_chunks.
    2. When any pesticide term or grounded dose appears, attach source citation and the
       fixed bilingual instruction to confirm with the local agriculture officer before spraying.
    """
    text = str(answer_text or "").strip()
    lower_text = text.lower()
    source_corpus = _normalize_dose(" ".join(str(c.get("text", "")) for c in (retrieved_chunks or [])))

    unverified_removed = False

    def _check_dose(match):
        nonlocal unverified_removed
        raw_dose = match.group(0)
        norm_dose = _normalize_dose(raw_dose)
        if source_corpus and norm_dose in source_corpus:
            return raw_dose
        unverified_removed = True
        return "[dose not verified in source — confirm with officer]"

    checked_text = _DOSE_PATTERN.sub(_check_dose, text)

    mentions_chemical = unverified_removed or any(term in lower_text for term in _PESTICIDE_TERMS)
    if not mentions_chemical:
        return {
            "text": checked_text,
            "guardrail_triggered": False,
            "unverified_doses_removed": False,
        }

    # Ensure source citation appears when grounded chunks were retrieved
    if retrieved_chunks:
        c0 = retrieved_chunks[0]
        cite_str = f"{c0.get('source', 'source')} (Page {c0.get('page', '?')})"
        if c0.get("source", "") and c0.get("source", "") not in checked_text:
            checked_text = f"{checked_text}\n[Source: {cite_str}]"

    confirm_line = CONFIRM_OFFICER_LINE_TE if lang == "te" else CONFIRM_OFFICER_LINE_EN
    if confirm_line not in checked_text:
        checked_text = f"{checked_text}\n{confirm_line}"

    return {
        "text": checked_text,
        "guardrail_triggered": True,
        "unverified_doses_removed": unverified_removed,
    }


def is_live_weather_or_profile_query(message: str, history: Optional[list] = None) -> bool:
    """Identify queries answered directly from Open-Meteo weather, farmer profile, greetings, or short follow-ups."""
    msg = (message or "").lower().strip()
    if re.match(
        r"^(h+i+|h+e+l+o+|h+l+o+|h+e+y+|namasth?e+|namaska+ram+|vanakkam+|good\s+(morning|afternoon|evening|night)|thanks?|thank\s+you)[\s!.,?]*$",
        msg,
    ):
        return True
    words = set(re.findall(r"[\w\u0c00-\u0c7f]+", msg))
    greetings = {
        "hello", "hi", "hii", "hiii", "hey", "helo", "hlo",
        "namaste", "namasthe", "namaskaram", "namaskaaram", "vanakkam",
        "నమస్కారం", "నమస్తే", "హాయ్", "హలో",
    }
    if words & greetings and len(words) <= 5:
        return True

    weather_terms = (
        "rain", "weather", "forecast", "temperature", "humidity", "today", "tomorrow", "week",
        "varsham", "vaatavaranam", "eroju", "ee roju", "ivaala", "repu",
        "వర్ష", "వాతావరణ", "రేపు", "ఈరోజు",
    )
    if any(t in msg for t in weather_terms):
        return True

    mandi_terms = ("mandi", "market price", "market rate", "crop price", "quintal", "dhara", "ammakam", "మండి", "మార్కెట్", "ధర", "రేటు")
    if any(t in msg for t in mandi_terms):
        return True

    profile_terms = (
        "my land", "my soil", "my farm", "my crop", "fits my land", "for my land",
        "recommend", "which crop", "best crop", "suited", "suitable", "market", "price",
        "mandi", "water", "irrigation", "soil ph", "kharif", "rabi", "zaid", "season",
        "నా భూమి", "నా పొలం", "నా పంట", "ఏ పంట", "మార్కెట్", "ధర", "నీరు",
        "రబీ", "ఖరీఫ్", "జైద్", "సీజన్",
    )
    if any(t in msg for t in profile_terms):
        return True

    # Flexible English & Tanglish crop-advice questions (e.g. "nenu em crop grow chesthe best?")
    crop_farm_words = ("crop", "crops", "land", "soil", "farm", "grow", "sow", "plant", "cultivate", "panta", "bhumi", "polam", "pandinch", "vesukovali", "పంట", "భూమి", "పొలం", "నేల")
    intent_words = ("best", "good", "better", "which", "what", "fit", "fits", "profit", "yield", "suggest", "em", "emi", "enti", "edi", "ela", "chesthe", "manchidi", "labham", "బాగుం", "మంచి", "ఏది", "లాభం")
    if any(cw in msg for cw in crop_farm_words) and any(iw in msg for iw in intent_words):
        return True

    # Follow-up turns (e.g., "its rabi", "2 acres", "yes") within an active weather/profile conversation
    if history and len(words) <= 6:
        for prev in reversed(history[-4:]):
            prev_txt = str((prev or {}).get("content") or "").lower()
            if any(t in prev_txt for t in ("edit profile", "season", "soil", "crop", "weather", "mandi", "kharif", "rabi", "పంట", "వాతావరణ", "సీజన్")):
                return True

    return False
