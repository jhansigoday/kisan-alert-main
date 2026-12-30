"""
train_cotton.py — Multi-Domain Cotton Leaf Disease Classifier & OOD/Router Trainer
on top of frozen DINOv2-Small embeddings (models/vit_plant_disease.onnx -> 768-d features).

Combines 3 verified open-access labeled Cotton leaf datasets (studio + outdoor/field + web field):
  1. Project-AgML/cotton_leaf_disease_classification (config='raw'):
     Alternaria_Leaf, Bacterial_Blight, Fusarium_Wilt, Healthy_Leaf, Verticillium_Wilt
  2. Project-AgML/cotton_leaf_disease_classification_bangladesh_2 (config='raw'):
     Bacterial Blight -> Bacterial_Blight, Healthy Leaf -> Healthy_Leaf, Curl Virus -> Curl_Virus
  3. AiJared/Cotton-Plant-Disease-Detection (GitHub cotton-plant-disease-data):
     Bacterial Blight -> Bacterial_Blight, Healthy leaf -> Healthy_Leaf
  4. BrandonFors/Plant-Diseases-PlantVillage-Dataset (38-class held-out test sample):
     Used to train and evaluate the Cotton-vs-PlantVillage domain router & OOD cutoffs.

Leakage prevention:
  - Global exact image bytes SHA-256 deduplication across ALL sources BEFORE stratified
    70/15/15 train/val/test split grouped by (label, source) with fixed seed=42.
  - Test split is completely held out from fitting, temperature scaling, prototype clustering,
    and threshold calibration.

Usage:
    python train_cotton.py
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Dict, List, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import onnxruntime as ort
import requests
from PIL import Image, ImageOps
from scipy.optimize import minimize

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parent
MODELS_DIR = REPO_ROOT / "models"
RESULTS_DIR = REPO_ROOT / "results"
DATA_CACHE_DIR = REPO_ROOT / "datasets" / "cotton_hf_cache"
ONNX_PATH = MODELS_DIR / "vit_plant_disease.onnx"
META_PATH = MODELS_DIR / "vit_metadata.json"

SEED = 42
# Keep 0..4 indices backward-compatible with cotton_catalog.json and append 5=Curl_Virus
COTTON_CLASSES = [
    "Alternaria_Leaf",
    "Bacterial_Blight",
    "Fusarium_Wilt",
    "Healthy_Leaf",
    "Verticillium_Wilt",
    "Curl_Virus",
]

HF_ROWS_URL = "https://datasets-server.huggingface.co/rows"


def _fetch_hf_page(dataset: str, config: str, split: str, offset: int, length: int = 100) -> dict:
    for attempt in range(4):
        try:
            r = requests.get(
                HF_ROWS_URL,
                params={"dataset": dataset, "config": config, "split": split, "offset": offset, "length": length},
                timeout=30,
            )
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(1.5 * (attempt + 1))
                continue
            r.raise_for_status()
            return r.json()
        except Exception as exc:
            if attempt == 3:
                raise RuntimeError(f"HF rows API failed at offset={offset}: {exc}") from exc
            time.sleep(1.5 * (attempt + 1))
    return {"rows": []}


def _download_image_bytes(item: Tuple[int, str, int, Path]) -> Tuple[int, int, str, str]:
    idx, url, label, out_dir = item
    out_dir.mkdir(parents=True, exist_ok=True)
    cached = out_dir / f"img_{idx:05d}_lbl{label}.jpg"
    if cached.exists() and cached.stat().st_size > 0:
        data = cached.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        return idx, label, str(cached), sha

    for attempt in range(4):
        try:
            resp = requests.get(url, timeout=25)
            resp.raise_for_status()
            data = resp.content
            if len(data) < 100:
                raise ValueError("Empty image response")
            cached.write_bytes(data)
            sha = hashlib.sha256(data).hexdigest()
            return idx, label, str(cached), sha
        except Exception:
            if attempt == 3:
                raise
            time.sleep(0.8 * (attempt + 1))
    raise RuntimeError(f"Failed downloading {url}")


def download_agml_studio_cotton() -> List[dict]:
    cotton_dir = DATA_CACHE_DIR / "cotton_raw"
    manifest_cache = cotton_dir / "_raw_index.json"
    if manifest_cache.exists():
        rows = json.loads(manifest_cache.read_text(encoding="utf-8"))
        if len(rows) >= 1000 and all(os.path.exists(r["path"]) for r in rows[:10]):
            for r in rows:
                r["source"] = "agml_studio"
            logger.info("Using cached %d AgML studio cotton images.", len(rows))
            return rows

    logger.info("Downloading AgML studio cotton dataset (Project-AgML/cotton_leaf_disease_classification)...")
    jobs = []
    offset = 0
    while True:
        page = _fetch_hf_page("Project-AgML/cotton_leaf_disease_classification", "raw", "train", offset, 100)
        batch = page.get("rows") or []
        if not batch:
            break
        for row_wrap in batch:
            r = row_wrap.get("row") or {}
            url = (r.get("image") or {}).get("src")
            lbl = int(r.get("label"))
            r_idx = int(row_wrap.get("row_idx", offset))
            if url:
                jobs.append((r_idx, url, lbl, cotton_dir / COTTON_CLASSES[lbl]))
        if len(batch) < 100:
            break
        offset += 100

    results = []
    with ThreadPoolExecutor(max_workers=12) as pool:
        for fut in as_completed([pool.submit(_download_image_bytes, j) for j in jobs]):
            idx, lbl, p, sha = fut.result()
            results.append({"id": idx, "label": lbl, "label_name": COTTON_CLASSES[lbl], "path": p, "sha256": sha, "source": "agml_studio"})

    results.sort(key=lambda x: x["id"])
    cotton_dir.mkdir(parents=True, exist_ok=True)
    manifest_cache.write_text(json.dumps(results, indent=2), encoding="utf-8")
    return results


def download_agml_bangladesh_field_cotton() -> List[dict]:
    """Download field-photographed Bacterial Blight, Curl Virus, and Healthy Leaf from AgML Bangladesh-2."""
    bd_dir = DATA_CACHE_DIR / "cotton_bangladesh_field"
    manifest_cache = bd_dir / "_bd_index.json"
    if manifest_cache.exists():
        rows = json.loads(manifest_cache.read_text(encoding="utf-8"))
        if len(rows) >= 850 and all(os.path.exists(r["path"]) for r in rows[:10]):
            logger.info("Using cached %d AgML Bangladesh field cotton images.", len(rows))
            return rows

    # Bangladesh-2 label indices: 0=Bacterial Blight, 1=Curl Virus, 2=Healthy Leaf
    lbl_map = {0: 1, 1: 5, 2: 3}
    logger.info("Scanning & downloading Project-AgML/cotton_leaf_disease_classification_bangladesh_2 (raw)...")
    jobs = []
    offset = 0
    while True:
        page = _fetch_hf_page("Project-AgML/cotton_leaf_disease_classification_bangladesh_2", "raw", "train", offset, 100)
        batch = page.get("rows") or []
        if not batch:
            break
        for row_wrap in batch:
            r = row_wrap.get("row") or {}
            src_lbl = int(r.get("label"))
            if src_lbl not in lbl_map:
                continue
            target_lbl = lbl_map[src_lbl]
            url = (r.get("image") or {}).get("src")
            r_idx = int(row_wrap.get("row_idx", offset))
            if url:
                jobs.append((r_idx, url, target_lbl, bd_dir / COTTON_CLASSES[target_lbl]))
        if len(batch) < 100:
            break
        offset += 100

    logger.info("Fetching %d Bangladesh field cotton images concurrently...", len(jobs))
    results = []
    with ThreadPoolExecutor(max_workers=12) as pool:
        for fut in as_completed([pool.submit(_download_image_bytes, j) for j in jobs]):
            idx, lbl, p, sha = fut.result()
            results.append({
                "id": 100000 + idx,
                "label": lbl,
                "label_name": COTTON_CLASSES[lbl],
                "path": p,
                "sha256": sha,
                "source": "agml_bangladesh_field",
            })
    results.sort(key=lambda x: x["id"])
    bd_dir.mkdir(parents=True, exist_ok=True)
    manifest_cache.write_text(json.dumps(results, indent=2), encoding="utf-8")
    return results


def download_aijared_web_field_cotton() -> List[dict]:
    """Download web/field Cotton Bacterial Blight & Healthy leaf images from AiJared repo."""
    web_dir = DATA_CACHE_DIR / "cotton_web_field"
    manifest_cache = web_dir / "_web_index.json"
    if manifest_cache.exists():
        rows = json.loads(manifest_cache.read_text(encoding="utf-8"))
        if len(rows) >= 70 and all(os.path.exists(r["path"]) for r in rows[:10]):
            logger.info("Using cached %d web/field cotton images.", len(rows))
            return rows

    logger.info("Downloading web/field Cotton images from AiJared/Cotton-Plant-Disease-Detection...")
    jobs = []
    src_folders = [("Bacterial Blight", 1), ("Healthy leaf", 3)]
    seq = 0
    for folder, target_lbl in src_folders:
        resp = requests.get(
            f"https://api.github.com/repos/AiJared/Cotton-Plant-Disease-Detection/contents/cotton-plant-disease-data/{folder}",
            timeout=20,
        )
        resp.raise_for_status()
        for item in resp.json():
            if item.get("download_url"):
                jobs.append((seq, item["download_url"], target_lbl, web_dir / COTTON_CLASSES[target_lbl]))
                seq += 1

    results = []
    with ThreadPoolExecutor(max_workers=10) as pool:
        for fut in as_completed([pool.submit(_download_image_bytes, j) for j in jobs]):
            idx, lbl, p, sha = fut.result()
            results.append({
                "id": 200000 + idx,
                "label": lbl,
                "label_name": COTTON_CLASSES[lbl],
                "path": p,
                "sha256": sha,
                "source": "web_field_aijared",
            })
    results.sort(key=lambda x: x["id"])
    web_dir.mkdir(parents=True, exist_ok=True)
    manifest_cache.write_text(json.dumps(results, indent=2), encoding="utf-8")
    return results


def download_all_cotton_deduplicated() -> Tuple[List[dict], int]:
    all_raw = (
        download_agml_studio_cotton()
        + download_agml_bangladesh_field_cotton()
        + download_aijared_web_field_cotton()
    )
    unique = []
    seen_sha = set()
    dup_count = 0
    for row in all_raw:
        sha = row["sha256"]
        if sha in seen_sha:
            dup_count += 1
            continue
        seen_sha.add(sha)
        unique.append(row)
    logger.info("Combined Cotton pool: %d unique images across 3 sources (%d global SHA-256 duplicates removed).", len(unique), dup_count)
    return unique, dup_count


def download_plantvillage_test_sample(max_samples: int = 900) -> List[dict]:
    pv_dir = DATA_CACHE_DIR / "pv_test_sample_900"
    manifest_cache = pv_dir / "_pv_index.json"
    if manifest_cache.exists():
        rows = json.loads(manifest_cache.read_text(encoding="utf-8"))
        if len(rows) >= 750 and all(os.path.exists(r["path"]) for r in rows[:10]):
            logger.info("Using cached %d PlantVillage test images from %s", len(rows), pv_dir)
            return rows

    logger.info("Downloading 900 balanced PlantVillage images across 38 classes (BrandonFors/Plant-Diseases-PlantVillage-Dataset)...")
    jobs = []
    # 18 evenly spaced windows across the 10,849-row test split -> ~50 rows per window
    for off in range(0, 10800, 600):
        page = _fetch_hf_page("BrandonFors/Plant-Diseases-PlantVillage-Dataset", "default", "test", off, 50)
        for row_wrap in page.get("rows") or []:
            r = row_wrap.get("row") or {}
            url = (r.get("image") or {}).get("src")
            lbl = int(r.get("label"))
            r_idx = int(row_wrap.get("row_idx", off))
            if url:
                jobs.append((r_idx, url, lbl, pv_dir))
            if len(jobs) >= max_samples:
                break
        if len(jobs) >= max_samples:
            break

    results = []
    seen_sha = set()
    with ThreadPoolExecutor(max_workers=12) as pool:
        for fut in as_completed([pool.submit(_download_image_bytes, j) for j in jobs]):
            idx, lbl, p, sha = fut.result()
            if sha in seen_sha:
                continue
            seen_sha.add(sha)
            results.append({"id": idx, "label": lbl, "path": p, "sha256": sha})

    results.sort(key=lambda x: x["id"])
    pv_dir.mkdir(parents=True, exist_ok=True)
    manifest_cache.write_text(json.dumps(results, indent=2), encoding="utf-8")
    logger.info("PlantVillage sample ready: %d unique images.", len(results))
    return results


def _preprocess_batch(paths: List[str], image_size: int, shortest_edge: int, mean: np.ndarray, std: np.ndarray) -> np.ndarray:
    tensors = []
    for p in paths:
        with Image.open(p) as raw:
            oriented = ImageOps.exif_transpose(raw)
            if oriented.mode in ("RGBA", "LA"):
                bg = Image.new("RGBA", oriented.size, (245, 245, 245, 255))
                bg.paste(oriented, (0, 0), oriented)
                rgb = bg.convert("RGB")
            else:
                rgb = oriented.convert("RGB")
            w, h = rgb.size
            scale = float(shortest_edge) / float(max(min(w, h), 1))
            re_img = rgb.resize((max(image_size, round(w * scale)), max(image_size, round(h * scale))), Image.Resampling.BICUBIC)
            rw, rh = re_img.size
            left, top = max(0, (rw - image_size) // 2), max(0, (rh - image_size) // 2)
            crop = re_img.crop((left, top, left + image_size, top + image_size))
            arr = np.asarray(crop, dtype=np.float32) / 255.0
            normed = (arr - mean) / std
            tensors.append(np.transpose(normed, (2, 0, 1)))
    return np.stack(tensors, axis=0).astype(np.float32)


def extract_dinov2_embeddings_and_logits(paths: List[str], batch_size: int = 32) -> Tuple[np.ndarray, np.ndarray]:
    meta = json.loads(META_PATH.read_text(encoding="utf-8"))
    img_sz = int(meta.get("image_size", 224))
    edge = int(meta.get("resize_shortest_edge", 256))
    mean = np.asarray(meta.get("mean", [0.485, 0.456, 0.406]), dtype=np.float32).reshape(1, 1, 3)
    std = np.asarray(meta.get("std", [0.229, 0.224, 0.225]), dtype=np.float32).reshape(1, 1, 3)

    sess = ort.InferenceSession(str(ONNX_PATH), providers=["CPUExecutionProvider"])
    in_name = sess.get_inputs()[0].name

    all_feats, all_logits = [], []
    for i in range(0, len(paths), batch_size):
        chunk = paths[i : i + batch_size]
        x = _preprocess_batch(chunk, img_sz, edge, mean, std)
        logits, feats = sess.run(None, {in_name: x})
        feats_norm = feats / (np.linalg.norm(feats, axis=1, keepdims=True) + 1e-12)
        all_feats.append(feats_norm.astype(np.float32))
        all_logits.append(logits.astype(np.float32))
        if (i // batch_size) % 15 == 0:
            logger.info("Extracted DINOv2 embeddings: %d / %d", min(i + batch_size, len(paths)), len(paths))
    return np.concatenate(all_feats, axis=0), np.concatenate(all_logits, axis=0)


def stratified_split_by_label_and_source(items: List[dict], seed: int = SEED) -> Tuple[List[dict], List[dict], List[dict]]:
    rng = np.random.default_rng(seed)
    groups: Dict[Tuple[int, str], List[dict]] = {}
    for it in items:
        groups.setdefault((int(it["label"]), str(it.get("source", "default"))), []).append(it)

    train, val, test = [], [], []
    for key in sorted(groups.keys()):
        group = list(groups[key])
        perm = rng.permutation(len(group))
        shuffled = [group[i] for i in perm]
        n = len(shuffled)
        n_tr = max(1, int(round(0.70 * n)))
        n_val = max(1, int(round(0.15 * n)))
        train.extend(shuffled[:n_tr])
        val.extend(shuffled[n_tr : n_tr + n_val])
        test.extend(shuffled[n_tr + n_val :])
    return train, val, test


def _softmax(z: np.ndarray) -> np.ndarray:
    s = z - np.max(z, axis=1, keepdims=True)
    e = np.exp(s)
    return e / np.sum(e, axis=1, keepdims=True)


def spherical_kmeans(X: np.ndarray, k: int, seed: int = SEED, iters: int = 25) -> np.ndarray:
    """Cluster L2-normalized vectors into k unit prototypes so multi-domain classes stay tight."""
    n = X.shape[0]
    if n <= k:
        return X.copy()
    rng = np.random.default_rng(seed)
    # Deterministic k-means++ style init on cosine distance
    chosen = [int(rng.integers(n))]
    while len(chosen) < k:
        sims = np.max(X @ X[chosen].T, axis=1)
        dists = np.maximum(1.0 - sims, 1e-6)
        probs = dists / np.sum(dists)
        chosen.append(int(rng.choice(n, p=probs)))
    centers = X[chosen].copy()
    for _ in range(iters):
        assign = np.argmax(X @ centers.T, axis=1)
        new_centers = []
        for j in range(k):
            mask = assign == j
            c = np.mean(X[mask], axis=0) if np.any(mask) else centers[j]
            new_centers.append(c / (np.linalg.norm(c) + 1e-12))
        centers = np.stack(new_centers, axis=0)
    return centers.astype(np.float32)


def fit_balanced_multinomial_logreg(X: np.ndarray, y: np.ndarray, num_classes: int, l2_reg: float) -> Tuple[np.ndarray, np.ndarray]:
    N, D = X.shape
    counts = np.bincount(y, minlength=num_classes).astype(np.float64)
    sample_w = N / (num_classes * np.maximum(counts[y], 1.0))

    def loss_and_grad(params):
        W = params[: D * num_classes].reshape(D, num_classes)
        b = params[D * num_classes :]
        logits = X @ W + b
        probs = _softmax(logits)
        log_p = np.log(np.clip(probs[np.arange(N), y], 1e-12, 1.0))
        nll = -np.mean(sample_w * log_p)
        reg = 0.5 * l2_reg * float(np.sum(W * W))

        diff = probs.copy()
        diff[np.arange(N), y] -= 1.0
        diff *= sample_w[:, None] / N
        gW = X.T @ diff + l2_reg * W
        gb = np.sum(diff, axis=0)
        return nll + reg, np.concatenate([gW.ravel(), gb])

    init = np.zeros(D * num_classes + num_classes, dtype=np.float64)
    res = minimize(loss_and_grad, init, jac=True, method="L-BFGS-B", options={"maxiter": 400, "ftol": 1e-9})
    W_opt = res.x[: D * num_classes].reshape(D, num_classes).astype(np.float32)
    b_opt = res.x[D * num_classes :].astype(np.float32)
    return W_opt, b_opt


def fit_temperature(logits: np.ndarray, y: np.ndarray) -> float:
    def nll_t(t_arr):
        t = max(float(t_arr[0]), 0.05)
        probs = _softmax(logits / t)
        return -float(np.mean(np.log(np.clip(probs[np.arange(len(y)), y], 1e-12, 1.0))))
    res = minimize(nll_t, np.array([1.0]), bounds=[(0.1, 10.0)], method="L-BFGS-B")
    return float(res.x[0])


def compute_ece(probs: np.ndarray, y: np.ndarray, n_bins: int = 10) -> float:
    conf = np.max(probs, axis=1)
    preds = np.argmax(probs, axis=1)
    acc = (preds == y).astype(np.float64)
    bins = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0
    for i in range(n_bins):
        mask = (conf >= bins[i]) & (conf <= bins[i + 1] if i == n_bins - 1 else conf < bins[i + 1])
        if mask.any():
            ece += (np.sum(mask) / len(y)) * abs(float(np.mean(acc[mask])) - float(np.mean(conf[mask])))
    return float(ece)


def fit_binary_domain_router(X_cotton: np.ndarray, X_pv: np.ndarray, l2_reg: float = 1e-3) -> Tuple[np.ndarray, float]:
    X = np.concatenate([X_cotton, X_pv], axis=0)
    y = np.concatenate([np.ones(len(X_cotton)), np.zeros(len(X_pv))], axis=0)
    N, D = X.shape
    w_pos = N / (2.0 * max(len(X_cotton), 1))
    w_neg = N / (2.0 * max(len(X_pv), 1))
    sw = np.where(y == 1, w_pos, w_neg)

    def loss_grad(params):
        w, b = params[:-1], params[-1]
        z = np.clip(X @ w + b, -30.0, 30.0)
        p = 1.0 / (1.0 + np.exp(-z))
        bce = -np.mean(sw * (y * np.log(np.clip(p, 1e-12, 1.0)) + (1 - y) * np.log(np.clip(1 - p, 1e-12, 1.0))))
        reg = 0.5 * l2_reg * float(np.sum(w * w))
        diff = sw * (p - y) / N
        return bce + reg, np.append(X.T @ diff + l2_reg * w, np.sum(diff))

    res = minimize(loss_grad, np.zeros(D + 1, dtype=np.float64), jac=True, method="L-BFGS-B", options={"maxiter": 400})
    return res.x[:-1].astype(np.float32), float(res.x[-1])


def classification_report_dict(y_true: np.ndarray, y_pred: np.ndarray, names: List[str]) -> dict:
    K = len(names)
    cm = np.zeros((K, K), dtype=np.int64)
    for t, p in zip(y_true, y_pred):
        cm[int(t), int(p)] += 1
    per_class = {}
    precs, recs, f1s = [], [], []
    for k in range(K):
        tp = int(cm[k, k])
        fp = int(cm[:, k].sum() - tp)
        fn = int(cm[k, :].sum() - tp)
        sup = int(cm[k, :].sum())
        pr = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        rc = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        f1 = (2 * pr * rc / (pr + rc)) if (pr + rc) > 0 else 0.0
        precs.append(pr)
        recs.append(rc)
        f1s.append(f1)
        per_class[names[k]] = {"support": sup, "precision": round(pr, 4), "recall": round(rc, 4), "f1": round(f1, 4)}
    acc = float(np.trace(cm) / max(cm.sum(), 1))
    return {
        "total_samples": int(cm.sum()),
        "accuracy": round(acc, 4),
        "macro_precision": round(float(np.mean(precs)), 4),
        "macro_recall": round(float(np.mean(recs)), 4),
        "macro_f1": round(float(np.mean(f1s)), 4),
        "per_class": per_class,
        "confusion_matrix": cm.tolist(),
    }


def main():
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)

    cotton_items, dup_removed = download_all_cotton_deduplicated()
    c_train, c_val, c_test = stratified_split_by_label_and_source(cotton_items, seed=SEED)

    pv_items = download_plantvillage_test_sample(max_samples=900)
    rng = np.random.default_rng(SEED)
    pv_perm = rng.permutation(len(pv_items))
    pv_shuffled = [pv_items[i] for i in pv_perm]
    n_pv_tr = int(0.6 * len(pv_shuffled))
    n_pv_val = int(0.2 * len(pv_shuffled))
    pv_train = pv_shuffled[:n_pv_tr]
    pv_val = pv_shuffled[n_pv_tr : n_pv_tr + n_pv_val]
    pv_test = pv_shuffled[n_pv_tr + n_pv_val :]

    logger.info("Extracting DINOv2 embeddings for multi-domain Cotton train(%d)/val(%d)/test(%d)...", len(c_train), len(c_val), len(c_test))
    X_ctr, _ = extract_dinov2_embeddings_and_logits([x["path"] for x in c_train])
    y_ctr = np.array([x["label"] for x in c_train], dtype=np.int64)
    X_cval, _ = extract_dinov2_embeddings_and_logits([x["path"] for x in c_val])
    y_cval = np.array([x["label"] for x in c_val], dtype=np.int64)
    X_ctst, _ = extract_dinov2_embeddings_and_logits([x["path"] for x in c_test])
    y_ctst = np.array([x["label"] for x in c_test], dtype=np.int64)

    logger.info("Extracting DINOv2 embeddings for PlantVillage train(%d)/val(%d)/test(%d)...", len(pv_train), len(pv_val), len(pv_test))
    X_pv_tr, _ = extract_dinov2_embeddings_and_logits([x["path"] for x in pv_train])
    X_pv_val, _ = extract_dinov2_embeddings_and_logits([x["path"] for x in pv_val])
    X_pv_tst, pv_logits_on_pv_test = extract_dinov2_embeddings_and_logits([x["path"] for x in pv_test])
    y_pv_tst = np.array([x["label"] for x in pv_test], dtype=np.int64)

    # Tune L2 regularization strictly on validation split
    best_reg, best_val_acc, best_W, best_b = 1e-3, -1.0, None, None
    for reg in (1e-4, 5e-4, 1e-3, 5e-3, 1e-2):
        W, b = fit_balanced_multinomial_logreg(X_ctr, y_ctr, len(COTTON_CLASSES), reg)
        val_preds = np.argmax(_softmax(X_cval @ W + b), axis=1)
        val_acc = float(np.mean(val_preds == y_cval))
        logger.info("Cotton val accuracy (l2=%.0e): %.4f", reg, val_acc)
        if val_acc > best_val_acc:
            best_reg, best_val_acc, best_W, best_b = reg, val_acc, W, b

    val_logits = X_cval @ best_W + best_b
    temp_T = fit_temperature(val_logits, y_cval)

    # Multi-prototype class sub-centroids (k=6 per Cotton class -> covers studio + field domains)
    cotton_proto_blocks = []
    for k in range(len(COTTON_CLASSES)):
        cls_feats = X_ctr[y_ctr == k]
        cotton_proto_blocks.append(spherical_kmeans(cls_feats, k=6, seed=SEED + k))
    cotton_centroids = np.concatenate(cotton_proto_blocks, axis=0).astype(np.float32)

    pv_prototypes = spherical_kmeans(X_pv_tr, k=16, seed=SEED)
    pv_global_centroid = np.mean(X_pv_tr, axis=0)
    pv_global_centroid = (pv_global_centroid / (np.linalg.norm(pv_global_centroid) + 1e-12)).astype(np.float32)

    # Calibrate OOD prototype cosine thresholds on held-out validation splits
    cval_max_cos = np.max(X_cval @ cotton_centroids.T, axis=1)
    pvval_cotton_cos = np.max(X_pv_val @ cotton_centroids.T, axis=1)
    cotton_min_cos_thr = float(np.percentile(cval_max_cos, 2.0))

    pvval_pv_cos = np.max(X_pv_val @ pv_prototypes.T, axis=1)
    pv_min_cos_thr = float(np.percentile(pvval_pv_cos, 1.0))

    # Train Binary Crop-Domain Router (multi-domain Cotton vs 38-class PlantVillage)
    domain_w, domain_b = fit_binary_domain_router(X_ctr, X_pv_tr, l2_reg=1e-3)

    # Evaluate strictly on HELD-OUT test splits
    test_logits = (X_ctst @ best_W + best_b) / temp_T
    test_probs = _softmax(test_logits)
    test_probs_uncal = _softmax(X_ctst @ best_W + best_b)
    test_preds = np.argmax(test_probs, axis=1)
    cotton_metrics = classification_report_dict(y_ctst, test_preds, COTTON_CLASSES)
    cotton_metrics["ece_uncalibrated"] = round(compute_ece(test_probs_uncal, y_ctst), 4)
    cotton_metrics["ece_calibrated"] = round(compute_ece(test_probs, y_ctst), 4)

    # Held-out per-domain breakdown (studio vs Bangladesh field vs web/AiJared field)
    p_cot_on_cot_test = 1.0 / (1.0 + np.exp(-np.clip(X_ctst @ domain_w + domain_b, -30, 30)))
    p_cot_on_pv_test = 1.0 / (1.0 + np.exp(-np.clip(X_pv_tst @ domain_w + domain_b, -30, 30)))
    cot_max_cos_test = np.max(X_ctst @ cotton_centroids.T, axis=1)

    domain_thr = 0.50
    cotton_routed_correctly = float(np.mean((p_cot_on_cot_test >= domain_thr) & (cot_max_cos_test >= cotton_min_cos_thr)))
    pv_false_routed_to_cotton = float(np.mean(p_cot_on_pv_test >= domain_thr))
    pv_baseline_acc = float(np.mean(np.argmax(pv_logits_on_pv_test, axis=1) == y_pv_tst))

    per_source_test = {}
    for src_name in sorted({x["source"] for x in c_test}):
        idx_mask = np.array([x["source"] == src_name for x in c_test], dtype=bool)
        s_acc = float(np.mean(test_preds[idx_mask] == y_ctst[idx_mask]))
        s_routed = float(np.mean((p_cot_on_cot_test[idx_mask] >= domain_thr) & (cot_max_cos_test[idx_mask] >= cotton_min_cos_thr)))
        per_source_test[src_name] = {
            "samples": int(np.sum(idx_mask)),
            "disease_accuracy": round(s_acc, 4),
            "routed_and_accepted_rate": round(s_routed, 4),
        }

    # Save weights & manifest
    head_path = MODELS_DIR / "cotton_head.npz"
    np.savez_compressed(
        head_path,
        cotton_W=best_W,
        cotton_b=best_b,
        cotton_T=np.array([temp_T], dtype=np.float32),
        cotton_centroids=cotton_centroids,
        pv_global_centroid=pv_global_centroid,
        pv_prototypes=pv_prototypes,
        domain_w=domain_w,
        domain_b=np.array([domain_b], dtype=np.float32),
    )

    split_manifest = {
        "seed": SEED,
        "datasets": [
            "Project-AgML/cotton_leaf_disease_classification (raw)",
            "Project-AgML/cotton_leaf_disease_classification_bangladesh_2 (raw: Bacterial Blight, Curl Virus, Healthy Leaf)",
            "AiJared/Cotton-Plant-Disease-Detection (Bacterial Blight, Healthy leaf)",
        ],
        "global_sha256_duplicates_removed": dup_removed,
        "train_count": len(c_train),
        "val_count": len(c_val),
        "test_count": len(c_test),
        "train_ids": [x["id"] for x in c_train],
        "val_ids": [x["id"] for x in c_val],
        "test_ids": [x["id"] for x in c_test],
    }
    (MODELS_DIR / "cotton_split_manifest.json").write_text(json.dumps(split_manifest, indent=2), encoding="utf-8")

    cotton_meta = {
        "architecture": "DINOv2-Small frozen embeddings + L2 Multinomial Logistic Head (Multi-Domain Cotton + Multi-Prototype OOD)",
        "datasets": split_manifest["datasets"],
        "license": "cc-by-nc-4.0 / open educational research datasets",
        "classes": COTTON_CLASSES,
        "num_classes": len(COTTON_CLASSES),
        "l2_reg": best_reg,
        "temperature": round(temp_T, 4),
        "domain_prob_threshold": domain_thr,
        "cotton_min_cos_threshold": round(cotton_min_cos_thr, 4),
        "pv_min_cos_threshold": round(pv_min_cos_thr, 4),
        "cotton_low_conf_threshold": 0.55,
        "cotton_high_conf_threshold": 0.80,
        "cotton_margin_threshold": 0.12,
        "head_file": "models/cotton_head.npz",
    }
    (MODELS_DIR / "cotton_metadata.json").write_text(json.dumps(cotton_meta, indent=2), encoding="utf-8")

    eval_report = {
        "dataset": "Combined multi-domain Cotton Leaf datasets (held-out 15% stratified test split after global SHA-256 dedup)",
        "comparison_dataset": "BrandonFors/Plant-Diseases-PlantVillage-Dataset (held-out test subset)",
        "seed": SEED,
        "cotton_split_sizes": {"train": len(c_train), "val": len(c_val), "test": len(c_test)},
        "cotton_test_metrics": cotton_metrics,
        "per_source_heldout_test": per_source_test,
        "domain_routing_metrics": {
            "cotton_test_detected_as_cotton_rate": round(cotton_routed_correctly, 4),
            "plantvillage_test_false_cotton_rate": round(pv_false_routed_to_cotton, 4),
            "cotton_min_cos_threshold": round(cotton_min_cos_thr, 4),
            "pv_min_cos_threshold": round(pv_min_cos_thr, 4),
            "plantvillage_38class_sample_accuracy": round(pv_baseline_acc, 4),
            "plantvillage_sample_size": int(len(pv_test)),
        },
        "thresholds_calibrated_on_val": {
            "cotton_val_acc": round(best_val_acc, 4),
            "temperature": round(temp_T, 4),
            "cval_2nd_pct_proto_cos": round(cotton_min_cos_thr, 4),
            "pvval_98th_pct_cotton_cos": round(float(np.percentile(pvval_cotton_cos, 98.0)), 4),
        },
    }
    (RESULTS_DIR / "cotton_eval_report.json").write_text(json.dumps(eval_report, indent=2), encoding="utf-8")

    cm = np.asarray(cotton_metrics["confusion_matrix"])
    fig, ax = plt.subplots(figsize=(8, 6.5))
    im = ax.imshow(cm, cmap="Greens")
    ax.set_xticks(range(len(COTTON_CLASSES)))
    ax.set_yticks(range(len(COTTON_CLASSES)))
    ax.set_xticklabels(COTTON_CLASSES, rotation=30, ha="right", fontsize=9)
    ax.set_yticklabels(COTTON_CLASSES, fontsize=9)
    ax.set_title(f"Held-Out Multi-Domain Cotton Test Confusion Matrix (Acc={cotton_metrics['accuracy']:.3f})")
    ax.set_xlabel("Predicted")
    ax.set_ylabel("True")
    for r in range(cm.shape[0]):
        for c_i in range(cm.shape[1]):
            ax.text(c_i, r, str(cm[r, c_i]), ha="center", va="center", color="white" if cm[r, c_i] > cm.max() / 2 else "black")
    fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04)
    plt.tight_layout()
    plt.savefig(RESULTS_DIR / "cotton_confusion_matrix.png", dpi=150)
    plt.close(fig)

    logger.info(
        "DONE! Multi-Domain Cotton Test Acc=%.4f, Macro-F1=%.4f, Cotton Routed=%.4f, PV False-Cotton=%.4f, PV-38 Acc=%.4f",
        cotton_metrics["accuracy"], cotton_metrics["macro_f1"], cotton_routed_correctly, pv_false_routed_to_cotton, pv_baseline_acc,
    )
    print(json.dumps(eval_report, indent=2))


if __name__ == "__main__":
    main()
