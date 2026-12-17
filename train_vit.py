"""
train_vit.py — Fine-tune a Vision Transformer (DeiT-Tiny or MobileViT) on
PlantVillage (plus optional PlantDoc), calibrate split conformal prediction and
OOD rejection thresholds, and export dual-output ONNX + split_manifest.json.

Usage:
    python train_vit.py --data_dir ./datasets/PlantVillage --arch deit_tiny --epochs 10
    python train_vit.py --data_dir ./datasets/PlantVillage --plantdoc_dir ./datasets/PlantDoc --arch mobilevit --epochs 10
    python train_vit.py --data_dir ./datasets/PlantVillage --holdout_classes "Grape___Black_rot,Potato___Late_blight" --output_dir ./models_ood
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import random
import sys
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

import numpy as np
from PIL import Image

REPO_ROOT = os.path.abspath(os.path.dirname(__file__))
API_DIR = os.path.join(REPO_ROOT, "api")
if API_DIR not in sys.path:
    sys.path.insert(0, API_DIR)

from label_mapping import (  # noqa: E402
    CANONICAL_PLANTVILLAGE_CLASSES,
    resolve_plantdoc_class_id,
    resolve_plantvillage_class_id,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

MODELS_DIR = os.path.join(REPO_ROOT, "models")

ARCH_MAP = {
    "deit_tiny": "facebook/deit-tiny-patch16-224",
    "mobilevit": "apple/mobilevit-small",
}

VALID_IMAGE_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def _walk_class_images(class_dir: str) -> List[str]:
    paths: List[str] = []
    for root, _, files in os.walk(class_dir):
        for fname in sorted(files):
            if os.path.splitext(fname)[1].lower() in VALID_IMAGE_EXT:
                paths.append(os.path.join(root, fname))
    return sorted(paths)


def _canonical_folder_name(catalog_id: int) -> str:
    return CANONICAL_PLANTVILLAGE_CLASSES[catalog_id][1]


def collect_samples(
    data_dir: str,
    plantdoc_dir: Optional[str] = None,
    holdout_classes: Optional[List[str]] = None,
) -> dict:
    """
    Collect PlantVillage samples mapped onto canonical 0..37 IDs, separate any
    explicit holdout OOD classes, and collect overlapping PlantDoc test samples.
    """
    if not data_dir or not os.path.isdir(data_dir):
        raise RuntimeError(f"PlantVillage data directory not found: {data_dir}")

    holdout_ids = set()
    for raw_h in holdout_classes or []:
        raw_h = str(raw_h).strip()
        if not raw_h:
            continue
        if raw_h.isdigit() and 0 <= int(raw_h) < len(CANONICAL_PLANTVILLAGE_CLASSES):
            holdout_ids.add(int(raw_h))
        else:
            cid = resolve_plantvillage_class_id(raw_h)
            if cid is not None:
                holdout_ids.add(cid)

    seen_by_cid: Dict[int, List[str]] = defaultdict(list)
    ood_by_cid: Dict[int, List[str]] = defaultdict(list)
    unmapped_pv: List[str] = []

    for entry in sorted(os.listdir(data_dir)):
        cdir = os.path.join(data_dir, entry)
        if not os.path.isdir(cdir):
            continue
        cid = resolve_plantvillage_class_id(entry)
        if cid is None:
            unmapped_pv.append(entry)
            continue
        imgs = _walk_class_images(cdir)
        if not imgs:
            continue
        if cid in holdout_ids:
            ood_by_cid[cid].extend(imgs)
        else:
            seen_by_cid[cid].extend(imgs)

    if unmapped_pv:
        logger.warning("Skipped unmapped PlantVillage folders: %s", unmapped_pv)

    if not seen_by_cid:
        raise RuntimeError(f"No recognized PlantVillage class folders found in {data_dir}")

    # Deterministic canonical ascending catalog ID ordering
    seen_cids = sorted(seen_by_cid.keys())
    class_names = [_canonical_folder_name(cid) for cid in seen_cids]
    idx_to_catalog_id = {str(idx): str(cid) for idx, cid in enumerate(seen_cids)}
    catalog_id_to_idx = {cid: idx for idx, cid in enumerate(seen_cids)}
    samples_by_class = {_canonical_folder_name(cid): sorted(seen_by_cid[cid]) for cid in seen_cids}

    ood_unseen = []
    for cid in sorted(ood_by_cid.keys()):
        cname = _canonical_folder_name(cid)
        for p in sorted(ood_by_cid[cid]):
            ood_unseen.append({"path": p, "catalog_id": cid, "class_name": cname})

    # Optional PlantDoc collection (overlapping seen classes only, kept separate for lab-vs-field eval)
    plantdoc_test = []
    plantdoc_skipped = []
    if plantdoc_dir:
        if not os.path.isdir(plantdoc_dir):
            raise RuntimeError(f"PlantDoc directory not found: {plantdoc_dir}")
        for entry in sorted(os.listdir(plantdoc_dir)):
            cdir = os.path.join(plantdoc_dir, entry)
            if not os.path.isdir(cdir):
                continue
            cid = resolve_plantdoc_class_id(entry)
            if cid is None or cid not in catalog_id_to_idx:
                plantdoc_skipped.append(entry)
                continue
            label_idx = catalog_id_to_idx[cid]
            cname = _canonical_folder_name(cid)
            for p in _walk_class_images(cdir):
                plantdoc_test.append(
                    {
                        "path": p,
                        "label_idx": label_idx,
                        "catalog_id": cid,
                        "class_name": cname,
                        "plantdoc_folder": entry,
                    }
                )
        if plantdoc_skipped:
            logger.info("PlantDoc folders excluded (non-overlapping or held out): %s", plantdoc_skipped)

    return {
        "class_names": class_names,
        "seen_catalog_ids": seen_cids,
        "idx_to_catalog_id": idx_to_catalog_id,
        "samples_by_class": samples_by_class,
        "plantdoc_test": plantdoc_test,
        "plantdoc_skipped": plantdoc_skipped,
        "ood_unseen": ood_unseen,
    }


def stratified_split(
    class_names: List[str],
    samples_by_class: Dict[str, List[str]],
    seed: int = 42,
    seen_catalog_ids: Optional[List[int]] = None,
    ratios: Tuple[float, float, float, float] = (0.60, 0.15, 0.10, 0.15),
) -> dict:
    """
    Create deterministic, strictly disjoint 4-way stratified splits:
    train / val / calibration / test.
    """
    train_r, val_r, cal_r, _test_r = ratios
    rng = random.Random(seed)
    splits: Dict[str, List[dict]] = {"train": [], "val": [], "calibration": [], "test": []}

    for label_idx, cname in enumerate(class_names):
        paths = list(samples_by_class[cname])
        rng.shuffle(paths)
        n = len(paths)
        cid = seen_catalog_ids[label_idx] if seen_catalog_ids else resolve_plantvillage_class_id(cname)

        if n >= 4:
            n_val = max(1, int(round(n * val_r)))
            n_cal = max(1, int(round(n * cal_r)))
            n_test = max(1, int(round(n * (1.0 - train_r - val_r - cal_r))))
            n_train = n - (n_val + n_cal + n_test)
            if n_train < 1:
                n_train = 1
                excess = (n_train + n_val + n_cal + n_test) - n
                while excess > 0 and n_test > 1:
                    n_test -= 1
                    excess -= 1
                while excess > 0 and n_val > 1:
                    n_val -= 1
                    excess -= 1
                while excess > 0 and n_cal > 1:
                    n_cal -= 1
                    excess -= 1
        elif n == 3:
            n_train, n_val, n_cal, n_test = 1, 1, 0, 1
        elif n == 2:
            n_train, n_val, n_cal, n_test = 1, 0, 0, 1
        else:
            n_train, n_val, n_cal, n_test = n, 0, 0, 0

        i1 = n_train
        i2 = i1 + n_val
        i3 = i2 + n_cal
        split_slices = {
            "train": paths[:i1],
            "val": paths[i1:i2],
            "calibration": paths[i2:i3],
            "test": paths[i3:],
        }
        for sname, plist in split_slices.items():
            for p in plist:
                splits[sname].append(
                    {
                        "path": p,
                        "label_idx": label_idx,
                        "catalog_id": cid,
                        "class_name": cname,
                    }
                )

    return splits


def calibrate_conformal_prediction(
    cal_probs: np.ndarray,
    cal_labels: np.ndarray,
    alpha: float = 0.10,
) -> dict:
    """Compute split conformal quantile qhat for target coverage (1 - alpha)."""
    cal_probs = np.asarray(cal_probs, dtype=np.float64)
    cal_labels = np.asarray(cal_labels, dtype=np.int64)
    n = len(cal_labels)
    if n == 0:
        raise ValueError("Calibration split is empty; cannot compute conformal quantile.")

    true_probs = cal_probs[np.arange(n), cal_labels]
    nonconformity_scores = 1.0 - true_probs
    q_level = min(1.0, float(np.ceil((n + 1) * (1.0 - alpha)) / n))
    q_hat = float(np.quantile(nonconformity_scores, q_level, method="higher"))
    prob_threshold = max(0.0, float(1.0 - q_hat))

    return {
        "conformal_alpha": round(float(alpha), 4),
        "target_coverage": round(float(1.0 - alpha), 4),
        "num_calibration_samples": int(n),
        "conformal_qhat": round(q_hat, 6),
        "conformal_prob_threshold": round(prob_threshold, 6),
    }


def compute_energy_score(logits: np.ndarray, temperature: float = 1.0) -> np.ndarray:
    """Compute Helmholtz free-energy score E(x) = -T * log sum_k exp(z_k / T)."""
    z = np.asarray(logits, dtype=np.float64) / float(temperature)
    max_z = np.max(z, axis=-1, keepdims=True)
    lse = max_z.squeeze(-1) + np.log(np.sum(np.exp(z - max_z), axis=-1) + 1e-12)
    return -float(temperature) * lse


def calibrate_ood_thresholds(
    val_logits: np.ndarray,
    val_probs: np.ndarray,
    false_reject_rate: float = 0.05,
) -> dict:
    """Select MSP and energy OOD rejection thresholds on validation data at target FPR."""
    val_logits = np.asarray(val_logits, dtype=np.float64)
    val_probs = np.asarray(val_probs, dtype=np.float64)
    if len(val_probs) == 0:
        raise ValueError("Validation split is empty; cannot calibrate OOD thresholds.")

    msp = np.max(val_probs, axis=1)
    energy = compute_energy_score(val_logits)

    msp_thr = float(np.quantile(msp, false_reject_rate))
    energy_thr = float(np.quantile(energy, 1.0 - false_reject_rate))

    return {
        "ood_method": "energy_or_msp",
        "ood_target_val_fpr": round(float(false_reject_rate), 4),
        "ood_msp_threshold": round(msp_thr, 6),
        "ood_energy_threshold": round(energy_thr, 6),
    }


def _collect_logits_probs(model, loader, device) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    import torch

    model.eval()
    logits_list, probs_list, labels_list = [], [], []
    with torch.no_grad():
        for x, y in loader:
            x = x.to(device)
            out = model(pixel_values=x)
            logits = out.logits.cpu().numpy()
            shifted = logits - np.max(logits, axis=1, keepdims=True)
            exps = np.exp(shifted)
            probs = exps / np.sum(exps, axis=1, keepdims=True)
            logits_list.append(logits)
            probs_list.append(probs)
            labels_list.append(y.numpy())

    return (
        np.concatenate(logits_list, axis=0),
        np.concatenate(probs_list, axis=0),
        np.concatenate(labels_list, axis=0),
    )


def main():
    parser = argparse.ArgumentParser(
        description="Fine-tune DeiT-Tiny or MobileViT on PlantVillage/PlantDoc, calibrate conformal & OOD thresholds, and export ONNX."
    )
    parser.add_argument("--data_dir", required=True, help="Path to PlantVillage root directory (class subfolders).")
    parser.add_argument("--plantdoc_dir", default=None, help="Optional path to PlantDoc root directory (overlapping classes evaluated separately).")
    parser.add_argument("--arch", choices=["deit_tiny", "mobilevit"], default="deit_tiny", help="Backbone architecture.")
    parser.add_argument("--epochs", type=int, default=10, help="Number of fine-tuning epochs.")
    parser.add_argument("--batch_size", type=int, default=32, help="Mini-batch size.")
    parser.add_argument("--lr", type=float, default=3e-4, help="Initial learning rate.")
    parser.add_argument("--seed", type=int, default=42, help="Random seed for split & training.")
    parser.add_argument("--alpha", type=float, default=0.10, help="Conformal prediction miscoverage alpha (default 0.10 -> 90%% coverage).")
    parser.add_argument("--ood_fpr", type=float, default=0.05, help="Target validation false-rejection rate for OOD threshold.")
    parser.add_argument("--holdout_classes", default="", help="Comma-separated PlantVillage classes/IDs to hold out for OOD evaluation.")
    parser.add_argument("--output_dir", default=MODELS_DIR, help="Directory for checkpoints, ONNX, metadata, and manifest.")
    args = parser.parse_args()

    import torch
    import torch.nn as nn
    from torch.utils.data import DataLoader, Dataset
    from torchvision import transforms
    from transformers import AutoConfig, AutoImageProcessor, AutoModelForImageClassification

    torch.manual_seed(args.seed)
    np.random.seed(args.seed)
    os.makedirs(args.output_dir, exist_ok=True)

    holdout_list = [h.strip() for h in args.holdout_classes.split(",") if h.strip()] if args.holdout_classes else []
    collected = collect_samples(args.data_dir, plantdoc_dir=args.plantdoc_dir, holdout_classes=holdout_list)
    class_names = collected["class_names"]
    seen_cids = collected["seen_catalog_ids"]
    idx_to_catalog_id = collected["idx_to_catalog_id"]
    samples_by_class = collected["samples_by_class"]

    splits = stratified_split(
        class_names,
        samples_by_class,
        seed=args.seed,
        seen_catalog_ids=seen_cids,
    )
    logger.info(
        "Collected %d seen classes | Train=%d Val=%d Cal=%d Test=%d | PlantDoc-test=%d | OOD-unseen=%d",
        len(class_names),
        len(splits["train"]),
        len(splits["val"]),
        len(splits["calibration"]),
        len(splits["test"]),
        len(collected["plantdoc_test"]),
        len(collected["ood_unseen"]),
    )

    split_manifest_path = os.path.join(args.output_dir, "split_manifest.json")
    manifest_payload = {
        "seed": args.seed,
        "split_ratios": {"train": 0.60, "val": 0.15, "calibration": 0.10, "test": 0.15},
        "class_names": class_names,
        "seen_catalog_ids": seen_cids,
        "idx_to_catalog_id": idx_to_catalog_id,
        "holdout_classes": holdout_list,
        "splits": splits,
        "plantdoc_test": collected["plantdoc_test"],
        "plantdoc_skipped": collected["plantdoc_skipped"],
        "ood_unseen": collected["ood_unseen"],
    }
    with open(split_manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest_payload, f, indent=2)

    hf_model_id = ARCH_MAP[args.arch]
    processor = AutoImageProcessor.from_pretrained(hf_model_id)
    proc_size = getattr(processor, "size", None)
    image_size = int(proc_size.get("height", 224) if isinstance(proc_size, dict) else 224)
    mean = list(getattr(processor, "image_mean", [0.485, 0.456, 0.406]))
    std = list(getattr(processor, "image_std", [0.229, 0.224, 0.225]))

    train_tf = transforms.Compose([
        transforms.RandomResizedCrop(image_size, scale=(0.8, 1.0)),
        transforms.RandomHorizontalFlip(),
        transforms.RandomRotation(15),
        transforms.ColorJitter(brightness=0.15, contrast=0.15, saturation=0.15),
        transforms.ToTensor(),
        transforms.Normalize(mean=mean, std=std),
    ])
    eval_tf = transforms.Compose([
        transforms.Resize((image_size, image_size)),
        transforms.ToTensor(),
        transforms.Normalize(mean=mean, std=std),
    ])

    class LeafDataset(Dataset):
        def __init__(self, items, transform):
            self.items = items
            self.transform = transform

        def __len__(self):
            return len(self.items)

        def __getitem__(self, i):
            rec = self.items[i]
            img = Image.open(rec["path"]).convert("RGB")
            return self.transform(img), rec["label_idx"]

    num_workers = 2 if os.name != "nt" else 0
    train_loader = DataLoader(LeafDataset(splits["train"], train_tf), batch_size=args.batch_size, shuffle=True, num_workers=num_workers)
    val_loader = DataLoader(LeafDataset(splits["val"], eval_tf), batch_size=args.batch_size, shuffle=False, num_workers=num_workers)
    cal_loader = DataLoader(LeafDataset(splits["calibration"], eval_tf), batch_size=args.batch_size, shuffle=False, num_workers=num_workers)

    id2label = {i: c for i, c in enumerate(class_names)}
    label2id = {c: i for i, c in enumerate(class_names)}
    config = AutoConfig.from_pretrained(
        hf_model_id,
        num_labels=len(class_names),
        id2label=id2label,
        label2id=label2id,
        output_attentions=True,
    )
    model = AutoModelForImageClassification.from_pretrained(hf_model_id, config=config, ignore_mismatched_sizes=True)

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model.to(device)

    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=1e-4)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=max(1, args.epochs))
    criterion = nn.CrossEntropyLoss()

    best_val_acc = -1.0
    best_ckpt = os.path.join(args.output_dir, "vit_best.pt")
    history = []

    for epoch in range(1, args.epochs + 1):
        model.train()
        train_loss, train_correct, train_total = 0.0, 0, 0
        for x, y in train_loader:
            x, y = x.to(device), y.to(device)
            optimizer.zero_grad()
            out = model(pixel_values=x)
            loss = criterion(out.logits, y)
            loss.backward()
            optimizer.step()
            train_loss += loss.item() * y.size(0)
            train_correct += (out.logits.argmax(dim=1) == y).sum().item()
            train_total += y.size(0)
        scheduler.step()

        model.eval()
        val_correct, val_total = 0, 0
        with torch.no_grad():
            for x, y in val_loader:
                x, y = x.to(device), y.to(device)
                out = model(pixel_values=x)
                val_correct += (out.logits.argmax(dim=1) == y).sum().item()
                val_total += y.size(0)

        tr_acc = train_correct / max(train_total, 1)
        val_acc = val_correct / max(val_total, 1)
        history.append({"epoch": epoch, "train_loss": round(train_loss / max(train_total, 1), 4), "train_acc": round(tr_acc, 4), "val_acc": round(val_acc, 4)})
        logger.info("Epoch %d/%d | train_loss=%.4f train_acc=%.4f val_acc=%.4f", epoch, args.epochs, history[-1]["train_loss"], tr_acc, val_acc)

        if val_acc >= best_val_acc:
            best_val_acc = val_acc
            torch.save(model.state_dict(), best_ckpt)

    # Restore best checkpoint for calibration & ONNX export
    model.load_state_dict(torch.load(best_ckpt, map_location=device))

    conformal_cfg = {}
    if splits["calibration"]:
        _, cal_probs, cal_labels = _collect_logits_probs(model, cal_loader, device)
        conformal_cfg = calibrate_conformal_prediction(cal_probs, cal_labels, alpha=args.alpha)
        logger.info("Calibrated split conformal threshold: qhat=%.4f prob_thr=%.4f", conformal_cfg["conformal_qhat"], conformal_cfg["conformal_prob_threshold"])

    ood_cfg = {}
    if splits["val"]:
        val_logits, val_probs, _ = _collect_logits_probs(model, val_loader, device)
        ood_cfg = calibrate_ood_thresholds(val_logits, val_probs, false_reject_rate=args.ood_fpr)
        logger.info("Calibrated OOD thresholds: msp_thr=%.4f energy_thr=%.4f", ood_cfg["ood_msp_threshold"], ood_cfg["ood_energy_threshold"])

    model.to("cpu").eval()

    class ViTOnnxWrapper(nn.Module):
        def __init__(self, inner):
            super().__init__()
            self.inner = inner

        def forward(self, pixel_values):
            out = self.inner(pixel_values=pixel_values, output_attentions=True)
            last_att = out.attentions[-1] if out.attentions else torch.zeros((pixel_values.shape[0], 1, 1, 1))
            return out.logits, last_att

    wrapper = ViTOnnxWrapper(model).eval()
    dummy_input = torch.randn(1, 3, image_size, image_size)
    onnx_path = os.path.join(args.output_dir, "vit_plant_disease.onnx")
    torch.onnx.export(
        wrapper,
        dummy_input,
        onnx_path,
        input_names=["pixel_values"],
        output_names=["logits", "attentions"],
        dynamic_axes={"pixel_values": {0: "batch"}, "logits": {0: "batch"}, "attentions": {0: "batch"}},
        opset_version=14,
    )

    meta_path = os.path.join(args.output_dir, "vit_metadata.json")
    metadata = {
        "architecture": hf_model_id,
        "arch_key": args.arch,
        "seed": args.seed,
        "num_classes": len(class_names),
        "class_names": class_names,
        "seen_catalog_ids": seen_cids,
        "idx_to_catalog_id": idx_to_catalog_id,
        "image_size": image_size,
        "mean": mean,
        "std": std,
        "best_val_acc": round(best_val_acc, 4),
        "epochs": args.epochs,
        "history": history,
        **conformal_cfg,
        **ood_cfg,
    }
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(metadata, f, indent=2)

    logger.info("Saved ONNX ViT model to %s", onnx_path)
    logger.info("Saved ViT metadata to %s", meta_path)
    logger.info("Saved split manifest to %s", split_manifest_path)


if __name__ == "__main__":
    main()
