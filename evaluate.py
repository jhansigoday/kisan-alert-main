"""
evaluate.py — Compare the CNN baseline vs. fine-tuned Vision Transformer (ONNX)
on the exact same unseen test split.

Outputs accuracy, macro/weighted precision, recall, F1, and confusion matrices
to models/evaluation_report.json and models/confusion_matrix_comparison.png.

Usage:
    python evaluate.py --split_manifest models/split_manifest.json --vit_onnx models/vit_plant_disease.onnx --cnn_onnx models/cnn_baseline.onnx
    python evaluate.py --split_manifest models/split_manifest.json --vit_onnx models/vit_plant_disease.onnx --cnn_keras models/cnn_baseline.h5
"""

import argparse
import json
import os
from typing import Callable

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from PIL import Image

REPO_ROOT = os.path.abspath(os.path.dirname(__file__))
MODELS_DIR = os.path.join(REPO_ROOT, "models")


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
        per_class.append({"class_idx": c, "support": sup, "precision": round(prec, 4), "recall": round(rec, 4), "f1": round(f1, 4)})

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


def _make_onnx_predictor(onnx_path: str, image_size: int, mean: list, std: list, nchw: bool = True) -> Callable[[str], int]:
    import onnxruntime as ort

    sess = ort.InferenceSession(onnx_path, providers=["CPUExecutionProvider"])
    input_name = sess.get_inputs()[0].name
    mean_arr = np.asarray(mean, dtype=np.float32).reshape(1, 1, 3)
    std_arr = np.asarray(std, dtype=np.float32).reshape(1, 1, 3)

    def _predict(img_path: str) -> int:
        img = Image.open(img_path).convert("RGB").resize((image_size, image_size), Image.Resampling.BICUBIC)
        arr = np.asarray(img, dtype=np.float32) / 255.0
        normed = (arr - mean_arr) / std_arr
        tensor = np.transpose(normed, (2, 0, 1)) if nchw else normed
        batched = np.expand_dims(tensor, axis=0).astype(np.float32)
        logits = np.asarray(sess.run(None, {input_name: batched})[0]).squeeze()
        return int(np.argmax(logits))

    return _predict


def _make_keras_cnn_predictor(keras_path: str, image_size: int = 224) -> Callable[[str], int]:
    import tensorflow as tf

    model = tf.keras.models.load_model(keras_path)

    def _predict(img_path: str) -> int:
        img = Image.open(img_path).convert("RGB").resize((image_size, image_size), Image.Resampling.BILINEAR)
        # Matches MobileNetV2 preprocessing in script.js: [-1, 1]
        arr = (np.asarray(img, dtype=np.float32) - 127.5) / 127.5
        batched = np.expand_dims(arr, axis=0)
        preds = model.predict(batched, verbose=0)[0]
        return int(np.argmax(preds))

    return _predict


def _plot_confusion_matrices(vit_cm: np.ndarray, cnn_cm: np.ndarray, out_path: str):
    fig, axes = plt.subplots(1, 2 if cnn_cm is not None else 1, figsize=(14 if cnn_cm is not None else 7, 6))
    if cnn_cm is None:
        axes = [axes]

    im0 = axes[0].imshow(vit_cm, interpolation="nearest", cmap="Blues")
    axes[0].set_title("Vision Transformer (ONNX) Confusion Matrix")
    axes[0].set_xlabel("Predicted Class")
    axes[0].set_ylabel("True Class")
    fig.colorbar(im0, ax=axes[0], fraction=0.046, pad=0.04)

    if cnn_cm is not None:
        im1 = axes[1].imshow(cnn_cm, interpolation="nearest", cmap="Greens")
        axes[1].set_title("CNN Baseline (MobileNetV2) Confusion Matrix")
        axes[1].set_xlabel("Predicted Class")
        axes[1].set_ylabel("True Class")
        fig.colorbar(im1, ax=axes[1], fraction=0.046, pad=0.04)

    plt.tight_layout()
    plt.savefig(out_path, dpi=150)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description="Evaluate CNN vs ViT on the same unseen test split.")
    parser.add_argument("--split_manifest", default=os.path.join(MODELS_DIR, "split_manifest.json"), help="Path to split_manifest.json from train_vit.py.")
    parser.add_argument("--vit_onnx", default=os.path.join(MODELS_DIR, "vit_plant_disease.onnx"), help="Path to ViT ONNX model.")
    parser.add_argument("--vit_meta", default=os.path.join(MODELS_DIR, "vit_metadata.json"), help="Path to ViT metadata JSON.")
    parser.add_argument("--cnn_onnx", default=None, help="Optional path to CNN baseline ONNX model.")
    parser.add_argument("--cnn_keras", default=None, help="Optional path to CNN baseline Keras .h5 / SavedModel.")
    parser.add_argument("--output_dir", default=MODELS_DIR, help="Output directory for evaluation report.")
    args = parser.parse_args()

    if not os.path.exists(args.split_manifest):
        raise FileNotFoundError(f"Test split manifest not found: {args.split_manifest}. Run train_vit.py first.")
    if not os.path.exists(args.vit_onnx):
        raise FileNotFoundError(f"ViT ONNX model not found: {args.vit_onnx}. Run train_vit.py first.")

    with open(args.split_manifest, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    class_names = manifest["class_names"]
    test_items = manifest["splits"]["test"]
    if not test_items:
        raise RuntimeError("Test split in split_manifest.json is empty.")

    vit_meta = {}
    if os.path.exists(args.vit_meta):
        with open(args.vit_meta, "r", encoding="utf-8") as f:
            vit_meta = json.load(f)

    vit_predict = _make_onnx_predictor(
        args.vit_onnx,
        image_size=int(vit_meta.get("image_size", 224)),
        mean=vit_meta.get("mean", [0.485, 0.456, 0.406]),
        std=vit_meta.get("std", [0.229, 0.224, 0.225]),
        nchw=True,
    )

    cnn_predict = None
    cnn_name = None
    if args.cnn_onnx and os.path.exists(args.cnn_onnx):
        cnn_predict = _make_onnx_predictor(args.cnn_onnx, image_size=224, mean=[0.5, 0.5, 0.5], std=[0.5, 0.5, 0.5], nchw=False)
        cnn_name = os.path.basename(args.cnn_onnx)
    elif args.cnn_keras and os.path.exists(args.cnn_keras):
        cnn_predict = _make_keras_cnn_predictor(args.cnn_keras, image_size=224)
        cnn_name = os.path.basename(args.cnn_keras)

    y_true = [int(item["label_idx"]) for item in test_items]
    vit_preds = [vit_predict(item["path"]) for item in test_items]
    vit_metrics = compute_classification_metrics(y_true, vit_preds, len(class_names))

    report = {
        "test_samples": len(test_items),
        "num_classes": len(class_names),
        "class_names": class_names,
        "vit": {"model": vit_meta.get("architecture", "ViT ONNX"), **vit_metrics},
        "cnn_baseline": None,
    }

    print(f"\n=== Evaluation on Unseen Test Set ({len(test_items)} images, {len(class_names)} classes) ===")
    print(f"ViT  | Acc: {vit_metrics['accuracy']:.4f} | Macro-P: {vit_metrics['macro_precision']:.4f} | Macro-R: {vit_metrics['macro_recall']:.4f} | Macro-F1: {vit_metrics['macro_f1']:.4f}")

    cnn_cm = None
    if cnn_predict is not None:
        cnn_preds = [cnn_predict(item["path"]) for item in test_items]
        cnn_metrics = compute_classification_metrics(y_true, cnn_preds, len(class_names))
        report["cnn_baseline"] = {"model": cnn_name, **cnn_metrics}
        cnn_cm = np.asarray(cnn_metrics["confusion_matrix"])
        print(f"CNN  | Acc: {cnn_metrics['accuracy']:.4f} | Macro-P: {cnn_metrics['macro_precision']:.4f} | Macro-R: {cnn_metrics['macro_recall']:.4f} | Macro-F1: {cnn_metrics['macro_f1']:.4f}")
    else:
        print("CNN  | Not evaluated (pass --cnn_onnx or --cnn_keras to evaluate CNN on the same split).")

    os.makedirs(args.output_dir, exist_ok=True)
    report_path = os.path.join(args.output_dir, "evaluation_report.json")
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    cm_path = os.path.join(args.output_dir, "confusion_matrix_comparison.png")
    _plot_confusion_matrices(np.asarray(vit_metrics["confusion_matrix"]), cnn_cm, cm_path)
    print(f"Saved report: {report_path}")
    print(f"Saved confusion matrix plot: {cm_path}")


if __name__ == "__main__":
    main()
