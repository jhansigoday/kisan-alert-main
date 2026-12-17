"""
evaluate.py — Compare the CNN baseline vs. fine-tuned Vision Transformer (ONNX)
on the exact same unseen test splits, reporting PlantVillage-test and PlantDoc-test
separately alongside conformal coverage and OOD rejection metrics.

Outputs under /results:
  - results/vit_vs_cnn.csv
  - results/evaluation_report.json
  - results/coverage_report.json
  - results/confusion_matrix_plantvillage.png
  - results/confusion_matrix_comparison.png
  - results/confusion_matrix_plantdoc.png (when PlantDoc-test samples exist)

Usage:
    python evaluate.py --split_manifest models/split_manifest.json --vit_onnx models/vit_plant_disease.onnx --cnn_tfjs models/cnn_baseline/model.json
    python evaluate.py --split_manifest models/split_manifest.json --vit_onnx models/vit_plant_disease.onnx --cnn_keras models/cnn_baseline/cnn_baseline.h5
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import sys
from typing import Callable, Dict, List, Optional, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from PIL import Image

REPO_ROOT = os.path.abspath(os.path.dirname(__file__))
API_DIR = os.path.join(REPO_ROOT, "api")
if API_DIR not in sys.path:
    sys.path.insert(0, API_DIR)

from label_mapping import verify_class_order_alignment  # noqa: E402
from train_vit import compute_energy_score  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

MODELS_DIR = os.path.join(REPO_ROOT, "models")
RESULTS_DIR = os.path.join(REPO_ROOT, "results")


def _softmax_batch(logits: np.ndarray) -> np.ndarray:
    z = np.asarray(logits, dtype=np.float64)
    shifted = z - np.max(z, axis=-1, keepdims=True)
    exps = np.exp(shifted)
    return exps / np.sum(exps, axis=-1, keepdims=True)


def compute_classification_metrics(y_true: list, y_pred: list, num_classes: int) -> dict:
    """Compute confusion matrix, accuracy, macro/weighted precision, recall, and F1."""
    cm = np.zeros((num_classes, num_classes), dtype=np.int64)
    for t, p in zip(y_true, y_pred):
        if 0 <= t < num_classes and 0 <= p < num_classes:
            cm[t, p] += 1

    total = int(cm.sum())
    accuracy = float(np.trace(cm) / total) if total > 0 else 0.0

    precisions, recalls, f1s, supports = [], [], [], []
    per_class = []
    for c in range(num_classes):
        tp = int(cm[c, c])
        fp = int(cm[:, c].sum() - tp)
        fn = int(cm[c, :].sum() - tp)
        sup = int(cm[c, :].sum())
        prec = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        rec = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
        precisions.append(prec)
        recalls.append(rec)
        f1s.append(f1)
        supports.append(sup)
        per_class.append(
            {
                "class_idx": c,
                "support": sup,
                "precision": round(prec, 4),
                "recall": round(rec, 4),
                "f1": round(f1, 4),
            }
        )

    sup_arr = np.asarray(supports, dtype=np.float64)
    active = sup_arr > 0
    macro_p = float(np.mean(np.asarray(precisions)[active])) if active.any() else 0.0
    macro_r = float(np.mean(np.asarray(recalls)[active])) if active.any() else 0.0
    macro_f1 = float(np.mean(np.asarray(f1s)[active])) if active.any() else 0.0

    weights = sup_arr / sup_arr.sum() if sup_arr.sum() > 0 else np.zeros_like(sup_arr)
    weighted_p = float(np.sum(np.asarray(precisions) * weights))
    weighted_r = float(np.sum(np.asarray(recalls) * weights))
    weighted_f1 = float(np.sum(np.asarray(f1s) * weights))

    return {
        "total_samples": total,
        "accuracy": round(accuracy, 4),
        "macro_precision": round(macro_p, 4),
        "macro_recall": round(macro_r, 4),
        "macro_f1": round(macro_f1, 4),
        "weighted_precision": round(weighted_p, 4),
        "weighted_recall": round(weighted_r, 4),
        "weighted_f1": round(weighted_f1, 4),
        "per_class": per_class,
        "confusion_matrix": cm.tolist(),
    }


def evaluate_conformal_metrics(
    probs: np.ndarray,
    y_true: List[int],
    prob_threshold: Optional[float],
    target_coverage: Optional[float] = 0.90,
) -> Optional[dict]:
    """Compute empirical conformal coverage and average prediction set size on a test split."""
    if prob_threshold is None or len(y_true) == 0:
        return None
    probs = np.asarray(probs, dtype=np.float64)
    covered = 0
    set_sizes: List[int] = []
    singleton_count = 0

    for i, label in enumerate(y_true):
        pred_set = [int(k) for k in range(probs.shape[1]) if probs[i, k] >= float(prob_threshold)]
        if not pred_set:
            pred_set = [int(np.argmax(probs[i]))]
        if int(label) in pred_set:
            covered += 1
        set_sizes.append(len(pred_set))
        if len(pred_set) == 1:
            singleton_count += 1

    n = len(y_true)
    return {
        "target_coverage": target_coverage,
        "prob_threshold": round(float(prob_threshold), 6),
        "num_samples": n,
        "empirical_coverage": round(covered / n, 4),
        "avg_set_size": round(float(np.mean(set_sizes)), 4),
        "median_set_size": round(float(np.median(set_sizes)), 4),
        "singleton_fraction": round(singleton_count / n, 4),
    }


def evaluate_ood_metrics(
    seen_logits: np.ndarray,
    seen_probs: np.ndarray,
    ood_logits: np.ndarray,
    ood_probs: np.ndarray,
    msp_threshold: Optional[float],
    energy_threshold: Optional[float],
) -> Optional[dict]:
    """Compute unseen OOD rejection rate vs. seen false-rejection rate."""
    if len(seen_probs) == 0 or len(ood_probs) == 0:
        return None
    if msp_threshold is None and energy_threshold is None:
        return None

    def _is_rejected(logits_arr: np.ndarray, probs_arr: np.ndarray) -> np.ndarray:
        msp = np.max(probs_arr, axis=1)
        energy = compute_energy_score(logits_arr)
        rejected = np.zeros(len(probs_arr), dtype=bool)
        if msp_threshold is not None:
            rejected |= msp < float(msp_threshold)
        if energy_threshold is not None:
            rejected |= energy > float(energy_threshold)
        return rejected

    seen_rej = _is_rejected(seen_logits, seen_probs)
    ood_rej = _is_rejected(ood_logits, ood_probs)

    return {
        "seen_samples": int(len(seen_probs)),
        "ood_unseen_samples": int(len(ood_probs)),
        "ood_msp_threshold": msp_threshold,
        "ood_energy_threshold": energy_threshold,
        "ood_rejection_rate": round(float(np.mean(ood_rej)), 4),
        "seen_false_rejection_rate": round(float(np.mean(seen_rej)), 4),
    }


def _make_onnx_logits_predictor(
    onnx_path: str, image_size: int, mean: list, std: list, nchw: bool = True
) -> Callable[[str], np.ndarray]:
    import onnxruntime as ort

    sess = ort.InferenceSession(onnx_path, providers=["CPUExecutionProvider"])
    input_name = sess.get_inputs()[0].name
    mean_arr = np.asarray(mean, dtype=np.float32).reshape(1, 1, 3)
    std_arr = np.asarray(std, dtype=np.float32).reshape(1, 1, 3)

    def _predict_logits(img_path: str) -> np.ndarray:
        img = Image.open(img_path).convert("RGB").resize((image_size, image_size), Image.Resampling.BICUBIC)
        arr = np.asarray(img, dtype=np.float32) / 255.0
        normed = (arr - mean_arr) / std_arr
        tensor = np.transpose(normed, (2, 0, 1)) if nchw else normed
        batched = np.expand_dims(tensor, axis=0).astype(np.float32)
        logits = np.asarray(sess.run(None, {input_name: batched})[0]).squeeze()
        return logits.reshape(-1)

    return _predict_logits


def _make_keras_cnn_predictor(keras_path: str, image_size: int = 224) -> Callable[[str], np.ndarray]:
    import tensorflow as tf

    model = tf.keras.models.load_model(keras_path)

    def _predict_logits(img_path: str) -> np.ndarray:
        img = Image.open(img_path).convert("RGB").resize((image_size, image_size), Image.Resampling.BILINEAR)
        arr = (np.asarray(img, dtype=np.float32) - 127.5) / 127.5
        batched = np.expand_dims(arr, axis=0)
        preds = model.predict(batched, verbose=0)[0]
        return np.asarray(preds, dtype=np.float64).reshape(-1)

    return _predict_logits


def _make_tfjs_cnn_predictor(tfjs_model_json: str, image_size: int = 224) -> Callable[[str], np.ndarray]:
    import tensorflowjs as tfjs

    model = tfjs.converters.load_keras_model(tfjs_model_json)

    def _predict_logits(img_path: str) -> np.ndarray:
        img = Image.open(img_path).convert("RGB").resize((image_size, image_size), Image.Resampling.BILINEAR)
        arr = (np.asarray(img, dtype=np.float32) - 127.5) / 127.5
        batched = np.expand_dims(arr, axis=0)
        preds = model.predict(batched, verbose=0)[0]
        return np.asarray(preds, dtype=np.float64).reshape(-1)

    return _predict_logits


def _plot_confusion_matrices(
    vit_cm: np.ndarray,
    cnn_cm: Optional[np.ndarray],
    out_path: str,
    dataset_label: str = "PlantVillage-test",
    smoke_banner: str = "",
):
    fig, axes = plt.subplots(1, 2 if cnn_cm is not None else 1, figsize=(14 if cnn_cm is not None else 7, 6))
    if cnn_cm is None:
        axes = [axes]

    prefix = f"[{smoke_banner}] " if smoke_banner else ""
    im0 = axes[0].imshow(vit_cm, interpolation="nearest", cmap="Blues")
    axes[0].set_title(f"{prefix}ViT (ONNX) — {dataset_label}")
    axes[0].set_xlabel("Predicted Class")
    axes[0].set_ylabel("True Class")
    fig.colorbar(im0, ax=axes[0], fraction=0.046, pad=0.04)

    if cnn_cm is not None:
        im1 = axes[1].imshow(cnn_cm, interpolation="nearest", cmap="Greens")
        axes[1].set_title(f"{prefix}CNN Baseline (MobileNetV2) — {dataset_label}")
        axes[1].set_xlabel("Predicted Class")
        axes[1].set_ylabel("True Class")
        fig.colorbar(im1, ax=axes[1], fraction=0.046, pad=0.04)

    plt.tight_layout()
    plt.savefig(out_path, dpi=150)
    plt.close(fig)


def _evaluate_split_predictions(
    items: List[dict],
    vit_predict_fn: Callable[[str], np.ndarray],
    cnn_predict_fn: Optional[Callable[[str], np.ndarray]],
    num_classes: int,
    catalog_id_to_seen_idx: Optional[Dict[int, int]] = None,
    conformal_prob_thr: Optional[float] = None,
    target_coverage: Optional[float] = 0.90,
) -> dict:
    y_true = [int(item["label_idx"]) for item in items]
    vit_logits = np.stack([vit_predict_fn(item["path"]) for item in items], axis=0)
    vit_probs = _softmax_batch(vit_logits)
    vit_preds = [int(np.argmax(p)) for p in vit_probs]
    vit_metrics = compute_classification_metrics(y_true, vit_preds, num_classes)
    conformal = evaluate_conformal_metrics(vit_probs, y_true, conformal_prob_thr, target_coverage)

    cnn_metrics = None
    if cnn_predict_fn is not None:
        raw_cnn_outputs = [cnn_predict_fn(item["path"]) for item in items]
        cnn_preds: List[int] = []
        for out in raw_cnn_outputs:
            raw_idx = int(np.argmax(out))
            # If ViT trained on a subset with catalog_id_to_seen_idx, map CNN's 38-class index back cleanly
            if catalog_id_to_seen_idx and raw_idx in catalog_id_to_seen_idx:
                cnn_preds.append(catalog_id_to_seen_idx[raw_idx])
            else:
                cnn_preds.append(raw_idx)
        cnn_metrics = compute_classification_metrics(y_true, cnn_preds, num_classes)

    return {
        "y_true": y_true,
        "vit_logits": vit_logits,
        "vit_probs": vit_probs,
        "vit_metrics": vit_metrics,
        "cnn_metrics": cnn_metrics,
        "conformal": conformal,
    }


def _resolve_default_cnn(args) -> Tuple[Optional[Callable[[str], np.ndarray]], Optional[str]]:
    if args.cnn_onnx and os.path.exists(args.cnn_onnx):
        return (
            _make_onnx_logits_predictor(args.cnn_onnx, image_size=224, mean=[0.5, 0.5, 0.5], std=[0.5, 0.5, 0.5], nchw=False),
            os.path.basename(args.cnn_onnx),
        )
    if args.cnn_keras and os.path.exists(args.cnn_keras):
        return _make_keras_cnn_predictor(args.cnn_keras, image_size=224), os.path.basename(args.cnn_keras)
    if args.cnn_tfjs and os.path.exists(args.cnn_tfjs):
        return _make_tfjs_cnn_predictor(args.cnn_tfjs, image_size=224), os.path.basename(args.cnn_tfjs)

    default_h5 = os.path.join(MODELS_DIR, "cnn_baseline", "cnn_baseline.h5")
    default_onnx = os.path.join(MODELS_DIR, "cnn_baseline", "cnn_baseline.onnx")
    default_tfjs = os.path.join(MODELS_DIR, "cnn_baseline", "model.json")
    if os.path.exists(default_onnx):
        return (
            _make_onnx_logits_predictor(default_onnx, image_size=224, mean=[0.5, 0.5, 0.5], std=[0.5, 0.5, 0.5], nchw=False),
            "cnn_baseline.onnx",
        )
    if os.path.exists(default_h5):
        return _make_keras_cnn_predictor(default_h5, image_size=224), "cnn_baseline.h5"
    if os.path.exists(default_tfjs):
        try:
            return _make_tfjs_cnn_predictor(default_tfjs, image_size=224), "cnn_baseline/model.json"
        except Exception as exc:
            logger.warning("Found models/cnn_baseline/model.json but could not load via tensorflowjs: %s", exc)
    return None, None


def run_evaluation(
    split_manifest_path: str,
    vit_onnx_path: str,
    vit_meta_path: str,
    output_dir: str = RESULTS_DIR,
    cnn_predict: Optional[Callable[[str], np.ndarray]] = None,
    cnn_name: Optional[str] = None,
    vit_predict: Optional[Callable[[str], np.ndarray]] = None,
    smoke_test: bool = False,
) -> dict:
    if not os.path.exists(split_manifest_path):
        raise FileNotFoundError(f"Split manifest not found: {split_manifest_path}. Run train_vit.py first.")
    if vit_predict is None and not os.path.exists(vit_onnx_path):
        raise FileNotFoundError(f"ViT ONNX model not found: {vit_onnx_path}. Run train_vit.py first.")

    with open(split_manifest_path, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    class_names = manifest["class_names"]
    pv_test_items = manifest["splits"]["test"]
    if not pv_test_items:
        raise RuntimeError("PlantVillage test split in split_manifest.json is empty.")

    pd_test_items = manifest.get("plantdoc_test", [])
    ood_items = manifest.get("ood_unseen", [])

    vit_meta = {}
    if vit_meta_path and os.path.exists(vit_meta_path):
        with open(vit_meta_path, "r", encoding="utf-8") as f:
            vit_meta = json.load(f)

    if vit_predict is None:
        vit_predict = _make_onnx_logits_predictor(
            vit_onnx_path,
            image_size=int(vit_meta.get("image_size", 224)),
            mean=vit_meta.get("mean", [0.485, 0.456, 0.406]),
            std=vit_meta.get("std", [0.229, 0.224, 0.225]),
            nchw=True,
        )

    idx_to_cat = vit_meta.get("idx_to_catalog_id") or manifest.get("idx_to_catalog_id") or {}
    catalog_id_to_seen_idx = {int(v): int(k) for k, v in idx_to_cat.items()} if idx_to_cat else None

    alignment_report = None
    if len(class_names) == 38:
        script_js_path = os.path.join(REPO_ROOT, "script.js")
        alignment_report = verify_class_order_alignment(
            vit_class_names=class_names,
            script_js_path=script_js_path if os.path.exists(script_js_path) else None,
        )

    is_smoke = bool(smoke_test or manifest.get("is_smoke_test") or vit_meta.get("is_smoke_test"))
    smoke_label = "SMOKE TEST, NOT RESULTS" if is_smoke else ""

    conformal_thr = vit_meta.get("conformal_prob_threshold")
    target_cov = vit_meta.get("target_coverage", 0.90)

    # 1. Separate evaluation on PlantVillage-test
    pv_eval = _evaluate_split_predictions(
        pv_test_items,
        vit_predict,
        cnn_predict,
        len(class_names),
        catalog_id_to_seen_idx=catalog_id_to_seen_idx,
        conformal_prob_thr=conformal_thr,
        target_coverage=target_cov,
    )

    # 2. Separate evaluation on PlantDoc-test (if present)
    pd_eval = None
    lab_vs_field_gap = None
    if pd_test_items:
        pd_eval = _evaluate_split_predictions(
            pd_test_items,
            vit_predict,
            cnn_predict,
            len(class_names),
            catalog_id_to_seen_idx=catalog_id_to_seen_idx,
            conformal_prob_thr=conformal_thr,
            target_coverage=target_cov,
        )
        lab_vs_field_gap = {
            "vit_accuracy_drop": round(pv_eval["vit_metrics"]["accuracy"] - pd_eval["vit_metrics"]["accuracy"], 4),
            "vit_macro_f1_drop": round(pv_eval["vit_metrics"]["macro_f1"] - pd_eval["vit_metrics"]["macro_f1"], 4),
        }
        if pv_eval["cnn_metrics"] and pd_eval["cnn_metrics"]:
            lab_vs_field_gap["cnn_accuracy_drop"] = round(
                pv_eval["cnn_metrics"]["accuracy"] - pd_eval["cnn_metrics"]["accuracy"], 4
            )
            lab_vs_field_gap["cnn_macro_f1_drop"] = round(
                pv_eval["cnn_metrics"]["macro_f1"] - pd_eval["cnn_metrics"]["macro_f1"], 4
            )

    # 3. OOD evaluation if holdout unseen classes are present
    ood_report = None
    if ood_items:
        ood_logits = np.stack([vit_predict(item["path"]) for item in ood_items], axis=0)
        ood_probs = _softmax_batch(ood_logits)
        ood_report = evaluate_ood_metrics(
            seen_logits=pv_eval["vit_logits"],
            seen_probs=pv_eval["vit_probs"],
            ood_logits=ood_logits,
            ood_probs=ood_probs,
            msp_threshold=vit_meta.get("ood_msp_threshold"),
            energy_threshold=vit_meta.get("ood_energy_threshold"),
        )

    os.makedirs(output_dir, exist_ok=True)

    # Write results/vit_vs_cnn.csv
    csv_path = os.path.join(output_dir, "vit_vs_cnn.csv")
    csv_rows = []
    for ds_name, ev in [("PlantVillage-test", pv_eval), ("PlantDoc-test", pd_eval)]:
        if ev is None:
            continue
        vm = ev["vit_metrics"]
        conf = ev["conformal"] or {}
        csv_rows.append(
            {
                "status": smoke_label or "real_evaluation",
                "dataset": ds_name,
                "model": vit_meta.get("architecture", "ViT (ONNX)"),
                "samples": vm["total_samples"],
                "accuracy": vm["accuracy"],
                "macro_precision": vm["macro_precision"],
                "macro_recall": vm["macro_recall"],
                "macro_f1": vm["macro_f1"],
                "weighted_f1": vm["weighted_f1"],
                "conformal_empirical_coverage": conf.get("empirical_coverage", ""),
                "conformal_avg_set_size": conf.get("avg_set_size", ""),
            }
        )
        if ev["cnn_metrics"] is not None:
            cm = ev["cnn_metrics"]
            csv_rows.append(
                {
                    "status": smoke_label or "real_evaluation",
                    "dataset": ds_name,
                    "model": f"CNN Baseline ({cnn_name or 'MobileNetV2'})",
                    "samples": cm["total_samples"],
                    "accuracy": cm["accuracy"],
                    "macro_precision": cm["macro_precision"],
                    "macro_recall": cm["macro_recall"],
                    "macro_f1": cm["macro_f1"],
                    "weighted_f1": cm["weighted_f1"],
                    "conformal_empirical_coverage": "",
                    "conformal_avg_set_size": "",
                }
            )

    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(csv_rows[0].keys()))
        writer.writeheader()
        writer.writerows(csv_rows)

    # Save confusion matrix plots
    pv_cnn_cm = np.asarray(pv_eval["cnn_metrics"]["confusion_matrix"]) if pv_eval["cnn_metrics"] else None
    pv_cm_path = os.path.join(output_dir, "confusion_matrix_plantvillage.png")
    _plot_confusion_matrices(
        np.asarray(pv_eval["vit_metrics"]["confusion_matrix"]),
        pv_cnn_cm,
        pv_cm_path,
        dataset_label="PlantVillage-test",
        smoke_banner=smoke_label,
    )
    cmp_cm_path = os.path.join(output_dir, "confusion_matrix_comparison.png")
    _plot_confusion_matrices(
        np.asarray(pv_eval["vit_metrics"]["confusion_matrix"]),
        pv_cnn_cm,
        cmp_cm_path,
        dataset_label="PlantVillage-test",
        smoke_banner=smoke_label,
    )

    pd_cm_path = None
    if pd_eval is not None:
        pd_cnn_cm = np.asarray(pd_eval["cnn_metrics"]["confusion_matrix"]) if pd_eval["cnn_metrics"] else None
        pd_cm_path = os.path.join(output_dir, "confusion_matrix_plantdoc.png")
        _plot_confusion_matrices(
            np.asarray(pd_eval["vit_metrics"]["confusion_matrix"]),
            pd_cnn_cm,
            pd_cm_path,
            dataset_label="PlantDoc-test (Overlapping Classes)",
            smoke_banner=smoke_label,
        )

    # Save coverage & OOD report
    coverage_report = {
        "note": smoke_label or "Empirical split conformal coverage & OOD evaluation",
        "plantvillage_test_conformal": pv_eval["conformal"],
        "plantdoc_test_conformal": pd_eval["conformal"] if pd_eval else None,
        "ood_evaluation": ood_report,
        "lab_vs_field_gap": lab_vs_field_gap,
    }
    coverage_path = os.path.join(output_dir, "coverage_report.json")
    with open(coverage_path, "w", encoding="utf-8") as f:
        json.dump(coverage_report, f, indent=2)

    report = {
        "status": smoke_label or "real_evaluation",
        "seed": manifest.get("seed"),
        "num_classes": len(class_names),
        "class_names": class_names,
        "class_order_alignment": alignment_report,
        "plantvillage_test": {
            "samples": len(pv_test_items),
            "vit": {"model": vit_meta.get("architecture", "ViT (ONNX)"), **pv_eval["vit_metrics"]},
            "cnn_baseline": {"model": cnn_name, **pv_eval["cnn_metrics"]} if pv_eval["cnn_metrics"] else None,
            "conformal": pv_eval["conformal"],
        },
        "plantdoc_test": (
            {
                "samples": len(pd_test_items),
                "vit": {"model": vit_meta.get("architecture", "ViT (ONNX)"), **pd_eval["vit_metrics"]},
                "cnn_baseline": {"model": cnn_name, **pd_eval["cnn_metrics"]} if pd_eval["cnn_metrics"] else None,
                "conformal": pd_eval["conformal"],
            }
            if pd_eval else None
        ),
        "lab_vs_field_gap": lab_vs_field_gap,
        "ood_evaluation": ood_report,
        "artifacts": {
            "vit_vs_cnn_csv": csv_path,
            "coverage_report_json": coverage_path,
            "confusion_matrix_plantvillage_png": pv_cm_path,
            "confusion_matrix_plantdoc_png": pd_cm_path,
        },
    }
    report_path = os.path.join(output_dir, "evaluation_report.json")
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    logger.info("Saved CSV table to %s", csv_path)
    logger.info("Saved coverage report to %s", coverage_path)
    logger.info("Saved full evaluation report to %s", report_path)
    return report


def main():
    parser = argparse.ArgumentParser(description="Evaluate CNN vs ViT separately on PlantVillage-test and PlantDoc-test.")
    parser.add_argument("--split_manifest", default=os.path.join(MODELS_DIR, "split_manifest.json"), help="Path to split_manifest.json from train_vit.py.")
    parser.add_argument("--vit_onnx", default=os.path.join(MODELS_DIR, "vit_plant_disease.onnx"), help="Path to ViT ONNX model.")
    parser.add_argument("--vit_meta", default=os.path.join(MODELS_DIR, "vit_metadata.json"), help="Path to ViT metadata JSON.")
    parser.add_argument("--cnn_onnx", default=None, help="Optional path to CNN baseline ONNX model.")
    parser.add_argument("--cnn_keras", default=None, help="Optional path to CNN baseline Keras .h5 / SavedModel.")
    parser.add_argument("--cnn_tfjs", default=None, help="Optional path to CNN TF.js model.json.")
    parser.add_argument("--output_dir", default=RESULTS_DIR, help="Output directory (default: results/).")
    parser.add_argument("--smoke_test", action="store_true", help="Mark outputs explicitly as a smoke test, not real results.")
    args = parser.parse_args()

    cnn_predict, cnn_name = _resolve_default_cnn(args)
    if cnn_predict is None:
        logger.warning("CNN baseline weights not found in models/cnn_baseline/; evaluating ViT only.")

    run_evaluation(
        split_manifest_path=args.split_manifest,
        vit_onnx_path=args.vit_onnx,
        vit_meta_path=args.vit_meta,
        output_dir=args.output_dir,
        cnn_predict=cnn_predict,
        cnn_name=cnn_name,
        smoke_test=args.smoke_test,
    )


if __name__ == "__main__":
    main()
