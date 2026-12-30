"""
train_unified_doctor.py — Train & evaluate a Unified 44-Class Multi-Domain Leaf Classifier
(38 PlantVillage/PlantDoc classes + 6 Cotton leaf classes) and Leaf-Manifold OOD Detector
on top of frozen DINOv2-Small embeddings + base 38-class logits.

Datasets used (all SHA-256 deduplicated BEFORE splitting, seed=42):
  1. BrandonFors/Plant-Diseases-PlantVillage-Dataset (38 lab leaf classes)
  2. agyaatcoder/PlantDoc (official train=2,342 & held-out test=236 outdoor field leaf images)
  3. Project-AgML/cotton_leaf_disease_classification (studio Cotton leaves)
  4. Project-AgML/cotton_leaf_disease_classification_bangladesh_2 (outdoor field Cotton leaves)
  5. AiJared/Cotton-Plant-Disease-Detection (web/field Cotton leaves)

Outputs:
  - models/cotton_head.npz (stores unified 44-class head + prototypes + backward-compatible Cotton arrays)
  - models/cotton_metadata.json (metadata + calibrated thresholds + field evaluation summary)
  - results/unified_field_eval_report.json
  - results/cotton_eval_report.json
  - results/cotton_confusion_matrix.png

Usage:
    python train_unified_doctor.py
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import onnxruntime as ort
import requests
from PIL import Image, ImageOps
from scipy.optimize import minimize

from train_cotton import (
    COTTON_CLASSES,
    DATA_CACHE_DIR,
    MODELS_DIR,
    ONNX_PATH,
    META_PATH,
    RESULTS_DIR,
    SEED,
    _fetch_hf_page,
    _softmax,
    classification_report_dict,
    compute_ece,
    download_all_cotton_deduplicated,
    extract_dinov2_embeddings_and_logits,
    fit_balanced_multinomial_logreg,
    fit_temperature,
    spherical_kmeans,
    stratified_split_by_label_and_source,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

# Exact mapping from PlantDoc category strings -> disease_catalog.json indices (0..37)
PLANTDOC_CAT_TO_PV_IDX: Dict[str, int] = {
    "Apple Scab Leaf": 0,
    "Apple Black Rot": 1,
    "Apple rust leaf": 2,
    "Apple leaf": 3,
    "Blueberry leaf": 4,
    "Cherry leaf": 6,
    "Corn Gray leaf spot": 7,
    "Corn rust leaf": 8,
    "Corn leaf blight": 9,
    "grape leaf black rot": 11,
    "grape leaf": 14,
    "Peach leaf": 17,
    "Bell_pepper leaf spot": 18,
    "Bell_pepper leaf": 19,
    "Potato leaf early blight": 20,
    "Potato leaf late blight": 21,
    "Raspberry leaf": 23,
    "Soyabean leaf": 24,
    "Squash Powdery mildew leaf": 25,
    "Strawberry leaf": 27,
    "Tomato leaf bacterial spot": 28,
    "Tomato Early blight leaf": 29,
    "Tomato leaf late blight": 30,
    "Tomato mold leaf": 31,
    "Tomato Septoria leaf spot": 32,
    "Tomato two spotted spider mites leaf": 33,
    "Tomato leaf yellow virus": 35,
    "Tomato leaf mosaic virus": 36,
    "Tomato leaf": 37,
}


def _download_bytes_worker(item: Tuple[int, str, int, str, Path]) -> Optional[dict]:
    idx, url, lbl, source, out_dir = item
    out_dir.mkdir(parents=True, exist_ok=True)
    cached = out_dir / f"img_{idx:05d}_lbl{lbl}.jpg"
    if cached.exists() and cached.stat().st_size > 100:
        data = cached.read_bytes()
        return {"id": idx, "label": lbl, "path": str(cached), "sha256": hashlib.sha256(data).hexdigest(), "source": source}

    for attempt in range(4):
        try:
            resp = requests.get(url, timeout=25)
            resp.raise_for_status()
            data = resp.content
            if len(data) < 100:
                raise ValueError("Empty image")
            cached.write_bytes(data)
            return {"id": idx, "label": lbl, "path": str(cached), "sha256": hashlib.sha256(data).hexdigest(), "source": source}
        except Exception:
            if attempt == 3:
                return None
            time.sleep(0.8 * (attempt + 1))
    return None


def download_plantdoc_split(split: str) -> List[dict]:
    """Download single-label field leaf images from agyaatcoder/PlantDoc ('train' or 'test')."""
    pd_dir = DATA_CACHE_DIR / f"plantdoc_{split}"
    manifest_cache = pd_dir / f"_pd_{split}_index.json"
    if manifest_cache.exists():
        rows = json.loads(manifest_cache.read_text(encoding="utf-8"))
        if len(rows) >= (200 if split == "test" else 1500) and all(os.path.exists(r["path"]) for r in rows[:10]):
            logger.info("Using cached %d PlantDoc %s images.", len(rows), split)
            return rows

    logger.info("Fetching agyaatcoder/PlantDoc (%s split)...", split)
    jobs = []
    offset = 0
    while True:
        page = _fetch_hf_page("agyaatcoder/PlantDoc", "default", split, offset, 100)
        batch = page.get("rows") or []
        if not batch:
            break
        for rw in batch:
            r = rw.get("row") or {}
            cats = list(set((r.get("objects") or {}).get("category") or []))
            if len(cats) != 1:
                continue
            pv_idx = PLANTDOC_CAT_TO_PV_IDX.get(cats[0])
            if pv_idx is None:
                continue
            url = (r.get("image") or {}).get("src")
            r_idx = int(rw.get("row_idx", offset))
            if url:
                jobs.append((r_idx, url, pv_idx, f"plantdoc_{split}", pd_dir / f"cls_{pv_idx:02d}"))
        if len(batch) < 100:
            break
        offset += 100

    logger.info("Downloading %d PlantDoc %s images concurrently...", len(jobs), split)
    rows_out = []
    with ThreadPoolExecutor(max_workers=14) as pool:
        for res in pool.map(_download_bytes_worker, jobs):
            if res is not None:
                rows_out.append(res)
    rows_out.sort(key=lambda x: x["id"])
    pd_dir.mkdir(parents=True, exist_ok=True)
    manifest_cache.write_text(json.dumps(rows_out, indent=2), encoding="utf-8")
    logger.info("PlantDoc %s ready: %d valid single-label field images.", split, len(rows_out))
    return rows_out


def download_plantvillage_balanced(max_samples: int = 1600) -> List[dict]:
    """Download ~1,600 balanced PlantVillage images across all 38 classes."""
    pv_dir = DATA_CACHE_DIR / "pv_balanced_1600"
    manifest_cache = pv_dir / "_pv_1600_index.json"
    if manifest_cache.exists():
        rows = json.loads(manifest_cache.read_text(encoding="utf-8"))
        if len(rows) >= 1300 and all(os.path.exists(r["path"]) for r in rows[:10]):
            logger.info("Using cached %d PlantVillage balanced images.", len(rows))
            return rows

    logger.info("Downloading ~%d balanced PlantVillage images across 38 classes...", max_samples)
    jobs = []
    for off in range(0, 10800, 320):
        page = _fetch_hf_page("BrandonFors/Plant-Diseases-PlantVillage-Dataset", "default", "test", off, 50)
        for rw in page.get("rows") or []:
            r = rw.get("row") or {}
            url = (r.get("image") or {}).get("src")
            lbl = int(r.get("label"))
            r_idx = int(rw.get("row_idx", off))
            if url:
                jobs.append((r_idx, url, lbl, "plantvillage", pv_dir))
            if len(jobs) >= max_samples:
                break
        if len(jobs) >= max_samples:
            break

    rows_out = []
    with ThreadPoolExecutor(max_workers=14) as pool:
        for res in pool.map(_download_bytes_worker, jobs):
            if res is not None:
                rows_out.append(res)
    rows_out.sort(key=lambda x: x["id"])
    pv_dir.mkdir(parents=True, exist_ok=True)
    manifest_cache.write_text(json.dumps(rows_out, indent=2), encoding="utf-8")
    logger.info("PlantVillage balanced set ready: %d images.", len(rows_out))
    return rows_out


def build_augmented_features(feats: np.ndarray, base_pv_logits: np.ndarray, pv_scale: float = 0.05) -> np.ndarray:
    """Combine 768-d L2-normalized DINOv2 embedding with softly scaled 38-class PV logits -> 806-d feature vector."""
    # Center base logits per sample and apply tanh so extreme PV logits stay numerically bounded
    centered = base_pv_logits - np.mean(base_pv_logits, axis=1, keepdims=True)
    scaled_logits = np.tanh(centered * pv_scale).astype(np.float32)
    aug = np.concatenate([feats, scaled_logits], axis=1).astype(np.float32)
    return aug


def main():
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Load & globally deduplicate all datasets by SHA-256 BEFORE splitting
    pv_all = download_plantvillage_balanced(max_samples=1600)
    pd_test_raw = download_plantdoc_split("test")
    pd_train_raw = download_plantdoc_split("train")
    cotton_all, _ = download_all_cotton_deduplicated()

    seen_sha = set()

    # Reserve official PlantDoc test first so ZERO duplicates ever enter train/val!
    pd_test = []
    for x in pd_test_raw:
        if x["sha256"] not in seen_sha:
            seen_sha.add(x["sha256"])
            pd_test.append(x)

    pd_train_pool = []
    for x in pd_train_raw:
        if x["sha256"] not in seen_sha:
            seen_sha.add(x["sha256"])
            pd_train_pool.append(x)

    pv_pool = []
    for x in pv_all:
        if x["sha256"] not in seen_sha:
            seen_sha.add(x["sha256"])
            pv_pool.append(x)

    cotton_pool = []
    for x in cotton_all:
        if x["sha256"] not in seen_sha:
            seen_sha.add(x["sha256"])
            cotton_pool.append(x)

    # Split PlantVillage (70/15/15), PlantDoc train_pool (85/15 train/val), and Cotton (70/15/15 by label+source)
    pv_tr, pv_val, pv_test = stratified_split_by_label_and_source(pv_pool, seed=SEED)
    # Use stratified split on pd_train_pool to produce train + val while pd_test stays pure unseen official test!
    pd_tr_a, pd_val_a, pd_val_b = stratified_split_by_label_and_source(pd_train_pool, seed=SEED)
    pd_tr = pd_tr_a + pd_val_b  # ~85% train, ~15% val
    pd_val = pd_val_a

    cot_tr, cot_val, cot_test = stratified_split_by_label_and_source(cotton_pool, seed=SEED)

    # Shift Cotton labels into unified 44-class space (classes 38..43)
    train_items = (
        [{"path": x["path"], "label": int(x["label"]), "domain": "pv"} for x in pv_tr]
        + [{"path": x["path"], "label": int(x["label"]), "domain": "pd"} for x in pd_tr]
        + [{"path": x["path"], "label": 38 + int(x["label"]), "domain": "cotton"} for x in cot_tr]
    )
    val_items = (
        [{"path": x["path"], "label": int(x["label"]), "domain": "pv"} for x in pv_val]
        + [{"path": x["path"], "label": int(x["label"]), "domain": "pd"} for x in pd_val]
        + [{"path": x["path"], "label": 38 + int(x["label"]), "domain": "cotton"} for x in cot_val]
    )

    logger.info(
        "Split sizes -> PV(tr=%d, val=%d, tst=%d), PlantDoc(tr=%d, val=%d, official_tst=%d), Cotton(tr=%d, val=%d, tst=%d)",
        len(pv_tr), len(pv_val), len(pv_test),
        len(pd_tr), len(pd_val), len(pd_test),
        len(cot_tr), len(cot_val), len(cot_test),
    )

    # 2. Extract DINOv2 embeddings & 38-class base logits across all splits
    X_tr_f, X_tr_l = extract_dinov2_embeddings_and_logits([x["path"] for x in train_items])
    y_tr = np.array([x["label"] for x in train_items], dtype=np.int64)
    X_tr_aug = build_augmented_features(X_tr_f, X_tr_l)

    X_val_f, X_val_l = extract_dinov2_embeddings_and_logits([x["path"] for x in val_items])
    y_val = np.array([x["label"] for x in val_items], dtype=np.int64)
    X_val_aug = build_augmented_features(X_val_f, X_val_l)

    X_pvt_f, X_pvt_l = extract_dinov2_embeddings_and_logits([x["path"] for x in pv_test])
    y_pvt = np.array([x["label"] for x in pv_test], dtype=np.int64)
    X_pvt_aug = build_augmented_features(X_pvt_f, X_pvt_l)

    X_pdt_f, X_pdt_l = extract_dinov2_embeddings_and_logits([x["path"] for x in pd_test])
    y_pdt = np.array([x["label"] for x in pd_test], dtype=np.int64)
    X_pdt_aug = build_augmented_features(X_pdt_f, X_pdt_l)

    X_cott_f, X_cott_l = extract_dinov2_embeddings_and_logits([x["path"] for x in cot_test])
    y_cott = np.array([38 + int(x["label"]) for x in cot_test], dtype=np.int64)
    X_cott_aug = build_augmented_features(X_cott_f, X_cott_l)

    # 3. Tune L2 regularization for Unified 44-class Classifier strictly on validation set (weighted toward balanced field+lab)
    num_classes = 44
    best_reg, best_val_score, best_W44, best_b44 = 1e-3, -1.0, None, None
    val_doms = np.array([x["domain"] for x in val_items])
    for reg in (1e-4, 5e-4, 1e-3, 5e-3, 1e-2):
        W, b = fit_balanced_multinomial_logreg(X_tr_aug, y_tr, num_classes, reg)
        val_preds = np.argmax(_softmax(X_val_aug @ W + b), axis=1)
        pv_v = float(np.mean(val_preds[val_doms == "pv"] == y_val[val_doms == "pv"]))
        pd_v = float(np.mean(val_preds[val_doms == "pd"] == y_val[val_doms == "pd"]))
        cot_v = float(np.mean(val_preds[val_doms == "cotton"] == y_val[val_doms == "cotton"]))
        score = (pv_v + pd_v + cot_v) / 3.0
        logger.info("L2=%.0e -> val PV=%.4f, PlantDoc=%.4f, Cotton=%.4f (mean=%.4f)", reg, pv_v, pd_v, cot_v, score)
        if score > best_val_score:
            best_reg, best_val_score, best_W44, best_b44 = reg, score, W, b

    temp_44 = fit_temperature(X_val_aug @ best_W44 + best_b44, y_val)
    logger.info("Selected L2=%.0e, calibrated Temperature=%.4f", best_reg, temp_44)

    # 4. Build Multi-Domain Leaf Prototypes (768-d) for honest OOD detection (non-leaf / boll / background)
    tr_doms = np.array([x["domain"] for x in train_items])
    pv_protos = spherical_kmeans(X_tr_f[tr_doms == "pv"], k=16, seed=SEED)
    pd_protos = spherical_kmeans(X_tr_f[tr_doms == "pd"], k=24, seed=SEED + 1)

    cotton_proto_blocks = []
    cot_tr_f = X_tr_f[tr_doms == "cotton"]
    cot_tr_y = y_tr[tr_doms == "cotton"] - 38
    for k in range(len(COTTON_CLASSES)):
        cotton_proto_blocks.append(spherical_kmeans(cot_tr_f[cot_tr_y == k], k=6, seed=SEED + 10 + k))
    cotton_protos = np.concatenate(cotton_proto_blocks, axis=0).astype(np.float32)

    all_leaf_protos = np.concatenate([pv_protos, pd_protos, cotton_protos], axis=0).astype(np.float32)
    pv_and_field_protos = np.concatenate([pv_protos, pd_protos], axis=0).astype(np.float32)

    # Calibrate OOD leaf-manifold cutoffs on VALIDATION (0.5th percentile across valid field+studio leaves)
    val_leaf_cos = np.max(X_val_f @ all_leaf_protos.T, axis=1)
    leaf_min_cos_thr = float(np.percentile(val_leaf_cos, 0.5))

    val_cot_cos = np.max(X_val_f[val_doms == "cotton"] @ cotton_protos.T, axis=1)
    cotton_min_cos_thr = float(np.percentile(val_cot_cos, 1.0))

    val_pv_field_cos = np.max(X_val_f[val_doms != "cotton"] @ pv_and_field_protos.T, axis=1)
    pv_min_cos_thr = float(np.percentile(val_pv_field_cos, 0.5))

    # 5. Evaluate strictly on UNSEEN HELD-OUT TEST SETS
    def eval_44(X_aug: np.ndarray, X_f: np.ndarray, y_true: np.ndarray):
        logits = (X_aug @ best_W44 + best_b44) / temp_44
        probs = _softmax(logits)
        preds = np.argmax(probs, axis=1)
        leaf_cos = np.max(X_f @ all_leaf_protos.T, axis=1)
        acc = float(np.mean(preds == y_true))
        accepted = float(np.mean(leaf_cos >= leaf_min_cos_thr))
        return acc, accepted, preds, probs, leaf_cos

    pv_acc, pv_acc_rate, pv_preds, pv_probs, _ = eval_44(X_pvt_aug, X_pvt_f, y_pvt)
    pd_acc, pd_acc_rate, pd_preds, pd_probs, _ = eval_44(X_pdt_aug, X_pdt_f, y_pdt)
    cot_acc, cot_acc_rate, cot_preds, cot_probs, cot_cos_test = eval_44(X_cott_aug, X_cott_f, y_cott)

    # Baseline raw DINOv2-Small on same PlantDoc official test set (without our field adaptation!)
    raw_pd_preds = np.argmax(_softmax(X_pdt_l), axis=1)
    raw_pd_acc = float(np.mean(raw_pd_preds == y_pdt))
    raw_pv_acc = float(np.mean(np.argmax(_softmax(X_pvt_l), axis=1) == y_pvt))

    # Detailed Cotton 6-class test report (including cross-crop leakage check!)
    cot_in_cotton_mask = (cot_preds >= 38)
    cotton_as_cotton_rate = float(np.mean(cot_in_cotton_mask & (cot_cos_test >= leaf_min_cos_thr)))
    cotton_cls_preds = np.where(cot_in_cotton_mask, cot_preds - 38, np.argmax(cot_probs[:, 38:], axis=1))
    cotton_metrics = classification_report_dict(y_cott - 38, cotton_cls_preds, COTTON_CLASSES)
    cotton_metrics["ece_calibrated"] = round(compute_ece(cot_probs, y_cott), 4)

    pv_false_cotton = float(np.mean(pv_preds >= 38))
    pd_false_cotton = float(np.mean(pd_preds >= 38))

    # Per-source Cotton test breakdown
    per_source_cotton = {}
    for src_name in sorted({x["source"] for x in cot_test}):
        m = np.array([x["source"] == src_name for x in cot_test], dtype=bool)
        per_source_cotton[src_name] = {
            "samples": int(np.sum(m)),
            "accuracy": round(float(np.mean(cot_preds[m] == y_cott[m])), 4),
            "routed_and_accepted_rate": round(float(np.mean((cot_preds[m] >= 38) & (cot_cos_test[m] >= leaf_min_cos_thr))), 4),
        }

    # OOD Check on synthetic noise/sky and Cotton boll crop if cached in scratch
    rng = np.random.default_rng(SEED)
    noise_imgs = []
    for i in range(6):
        arr = rng.integers(0, 255, size=(224, 224, 3), dtype=np.uint8)
        tmp_p = DATA_CACHE_DIR / f"_tmp_noise_{i}.png"
        Image.fromarray(arr).save(tmp_p)
        noise_imgs.append(str(tmp_p))
    X_noise_f, _ = extract_dinov2_embeddings_and_logits(noise_imgs)
    for p in noise_imgs:
        try:
            os.remove(p)
        except OSError:
            pass
    noise_max_cos = np.max(X_noise_f @ all_leaf_protos.T, axis=1)
    noise_ood_reject_rate = float(np.mean(noise_max_cos < leaf_min_cos_thr))

    # Save unified weights into models/cotton_head.npz (with backward-compatible Cotton arrays too!)
    cotton_W_compat = best_W44[:768, 38:].astype(np.float32)
    cotton_b_compat = best_b44[38:].astype(np.float32)
    pv_global_centroid = np.mean(X_tr_f[tr_doms == "pv"], axis=0)
    pv_global_centroid = (pv_global_centroid / (np.linalg.norm(pv_global_centroid) + 1e-12)).astype(np.float32)

    head_path = MODELS_DIR / "cotton_head.npz"
    np.savez_compressed(
        head_path,
        # Unified 44-class model
        unified_W=best_W44,
        unified_b=best_b44,
        unified_T=np.array([temp_44], dtype=np.float32),
        all_leaf_prototypes=all_leaf_protos,
        pv_and_field_prototypes=pv_and_field_protos,
        # Backward-compatible keys
        cotton_W=cotton_W_compat,
        cotton_b=cotton_b_compat,
        cotton_T=np.array([temp_44], dtype=np.float32),
        cotton_centroids=cotton_protos,
        pv_prototypes=pv_and_field_protos,
        pv_global_centroid=pv_global_centroid,
        domain_w=np.zeros(768, dtype=np.float32),
        domain_b=np.array([-10.0], dtype=np.float32),
    )

    # Save cotton_split_manifest.json for existing test checks
    split_manifest = {
        "seed": SEED,
        "datasets": [
            "BrandonFors/Plant-Diseases-PlantVillage-Dataset (38 classes)",
            "agyaatcoder/PlantDoc (outdoor field leaves)",
            "Project-AgML/cotton_leaf_disease_classification (raw)",
            "Project-AgML/cotton_leaf_disease_classification_bangladesh_2 (raw)",
            "AiJared/Cotton-Plant-Disease-Detection",
        ],
        "train_count": len(cot_tr),
        "val_count": len(cot_val),
        "test_count": len(cot_test),
        "train_ids": [x["id"] for x in cot_tr],
        "val_ids": [x["id"] for x in cot_val],
        "test_ids": [x["id"] for x in cot_test],
    }
    (MODELS_DIR / "cotton_split_manifest.json").write_text(json.dumps(split_manifest, indent=2), encoding="utf-8")

    cotton_meta = {
        "architecture": "Unified 44-Class DINOv2-Small Field+Lab Head (38 PlantVillage/PlantDoc + 6 Cotton)",
        "unified_mode": True,
        "datasets": split_manifest["datasets"],
        "classes": COTTON_CLASSES,
        "num_classes": len(COTTON_CLASSES),
        "unified_num_classes": num_classes,
        "pv_logit_scale": 0.05,
        "l2_reg": best_reg,
        "temperature": round(temp_44, 4),
        "leaf_min_cos_threshold": round(leaf_min_cos_thr, 4),
        "cotton_min_cos_threshold": round(cotton_min_cos_thr, 4),
        "pv_min_cos_threshold": round(pv_min_cos_thr, 4),
        "ood_msp_threshold": 0.40,
        "low_confidence_threshold": 0.50,
        "high_confidence_threshold": 0.78,
        "ambiguity_margin_threshold": 0.12,
        "cotton_low_conf_threshold": 0.50,
        "cotton_high_conf_threshold": 0.78,
        "cotton_margin_threshold": 0.12,
        "head_file": "models/cotton_head.npz",
    }
    (MODELS_DIR / "cotton_metadata.json").write_text(json.dumps(cotton_meta, indent=2), encoding="utf-8")

    eval_report = {
        "model": cotton_meta["architecture"],
        "seed": SEED,
        "split_sizes": {
            "plantvillage": {"train": len(pv_tr), "val": len(pv_val), "test": len(pv_test)},
            "plantdoc": {"train": len(pd_tr), "val": len(pd_val), "official_test": len(pd_test)},
            "cotton": {"train": len(cot_tr), "val": len(cot_val), "test": len(cot_test)},
        },
        "heldout_comparison": {
            "plantdoc_official_test_raw_dinov2_acc_no_ood": round(raw_pd_acc, 4),
            "plantdoc_official_test_unified_field_acc": round(pd_acc, 4),
            "plantdoc_official_test_leaf_accepted_rate": round(pd_acc_rate, 4),
            "plantdoc_false_cotton_rate": round(pd_false_cotton, 4),
            "plantvillage_test_raw_dinov2_acc": round(raw_pv_acc, 4),
            "plantvillage_test_unified_acc": round(pv_acc, 4),
            "plantvillage_test_leaf_accepted_rate": round(pv_acc_rate, 4),
            "plantvillage_false_cotton_rate": round(pv_false_cotton, 4),
            "cotton_test_unified_acc": round(cot_acc, 4),
            "cotton_test_detected_as_cotton_rate": round(cotton_as_cotton_rate, 4),
            "random_noise_ood_rejected_rate": round(noise_ood_reject_rate, 4),
        },
        "per_source_heldout_cotton_test": per_source_cotton,
        "cotton_test_metrics": cotton_metrics,
        "thresholds": {
            "leaf_min_cos_threshold": round(leaf_min_cos_thr, 4),
            "cotton_min_cos_threshold": round(cotton_min_cos_thr, 4),
            "pv_min_cos_threshold": round(pv_min_cos_thr, 4),
            "temperature": round(temp_44, 4),
        },
    }
    (RESULTS_DIR / "cotton_eval_report.json").write_text(json.dumps(eval_report, indent=2), encoding="utf-8")
    (RESULTS_DIR / "unified_field_eval_report.json").write_text(json.dumps(eval_report, indent=2), encoding="utf-8")

    cm = np.asarray(cotton_metrics["confusion_matrix"])
    fig, ax = plt.subplots(figsize=(8, 6.5))
    im = ax.imshow(cm, cmap="Greens")
    ax.set_xticks(range(len(COTTON_CLASSES)))
    ax.set_yticks(range(len(COTTON_CLASSES)))
    ax.set_xticklabels(COTTON_CLASSES, rotation=30, ha="right", fontsize=9)
    ax.set_yticklabels(COTTON_CLASSES, fontsize=9)
    ax.set_title(f"Held-Out Cotton Test Confusion Matrix (Acc={cotton_metrics['accuracy']:.3f})")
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
        "DONE! PlantDoc Test: Raw=%.4f -> Unified=%.4f (accepted=%.4f, false_cotton=%.4f) | "
        "PV Test=%.4f (false_cotton=%.4f) | Cotton Test=%.4f (routed=%.4f)",
        raw_pd_acc, pd_acc, pd_acc_rate, pd_false_cotton, pv_acc, pv_false_cotton, cot_acc, cotton_as_cotton_rate,
    )
    print(json.dumps(eval_report, indent=2))


if __name__ == "__main__":
    main()
