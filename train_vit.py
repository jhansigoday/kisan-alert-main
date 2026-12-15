"""
train_vit.py — Fine-tune a Vision Transformer (DeiT-Tiny or MobileViT) on
PlantVillage (plus optional PlantDoc) and export to ONNX with attention weights.

Usage:
    python train_vit.py --data_dir ./datasets/PlantVillage --arch deit_tiny --epochs 10
    python train_vit.py --data_dir ./datasets/PlantVillage --plantdoc_dir ./datasets/PlantDoc --arch mobilevit --epochs 10
"""

import argparse
import json
import os
import random
import re
from collections import defaultdict

import numpy as np
from PIL import Image

REPO_ROOT = os.path.abspath(os.path.dirname(__file__))
CATALOG_PATH = os.path.join(REPO_ROOT, "api", "disease_catalog.json")
MODELS_DIR = os.path.join(REPO_ROOT, "models")

ARCH_MAP = {
    "deit_tiny": "facebook/deit-tiny-patch16-224",
    "mobilevit": "apple/mobilevit-small",
}


def _norm_label(name: str) -> str:
    s = str(name or "").lower().replace("___", " ").replace("_", " ")
    s = re.sub(r"\([^)]*\)", "", s)
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s).split())


def _load_catalog_lookup() -> dict:
    """Map normalized class names to disease_catalog.json index keys."""
    if not os.path.exists(CATALOG_PATH):
        return {}
    with open(CATALOG_PATH, "r", encoding="utf-8") as f:
        catalog = json.load(f)
    lookup = {}
    for k, item in catalog.items():
        disease_norm = _norm_label(item["disease"]["en"])
        crop_norm = _norm_label(item["crop"]["en"])
        lookup[disease_norm] = k
        if not disease_norm.startswith(crop_norm):
            lookup[f"{crop_norm} {disease_norm}"] = k
    return lookup


def collect_samples(data_dir: str, plantdoc_dir: str = None) -> tuple:
    """Collect (image_path, class_name) pairs from PlantVillage and optional PlantDoc."""
    valid_ext = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
    samples_by_class = defaultdict(list)

    def _scan_root(root_dir: str, restrict_to_existing: bool = False):
        if not root_dir or not os.path.isdir(root_dir):
            return
        for entry in sorted(os.listdir(root_dir)):
            class_dir = os.path.join(root_dir, entry)
            if not os.path.isdir(class_dir):
                continue
            norm_entry = _norm_label(entry)
            if restrict_to_existing and norm_entry not in {_norm_label(c) for c in samples_by_class}:
                continue
            target_key = entry
            if restrict_to_existing:
                for existing in samples_by_class:
                    if _norm_label(existing) == norm_entry:
                        target_key = existing
                        break
            for root, _, files in os.walk(class_dir):
                for fname in sorted(files):
                    if os.path.splitext(fname)[1].lower() in valid_ext:
                        samples_by_class[target_key].append(os.path.join(root, fname))

    _scan_root(data_dir, restrict_to_existing=False)
    if plantdoc_dir:
        _scan_root(plantdoc_dir, restrict_to_existing=True)

    class_names = sorted(samples_by_class.keys())
    if not class_names:
        raise RuntimeError(f"No class image folders found in {data_dir}")

    return class_names, samples_by_class


def stratified_split(class_names: list, samples_by_class: dict, seed: int = 42) -> dict:
    """Create deterministic 70/15/15 stratified train/val/test splits."""
    rng = random.Random(seed)
    splits = {"train": [], "val": [], "test": []}
    for label_idx, cname in enumerate(class_names):
        paths = list(samples_by_class[cname])
        rng.shuffle(paths)
        n = len(paths)
        n_train = max(1, int(round(n * 0.70)))
        n_val = max(1, int(round(n * 0.15))) if n >= 3 else 0
        if n_train + n_val >= n and n >= 2:
            n_train = max(1, n - 2)
            n_val = 1 if n >= 3 else 0
        train_p = paths[:n_train]
        val_p = paths[n_train : n_train + n_val]
        test_p = paths[n_train + n_val :]
        for p in train_p:
            splits["train"].append({"path": p, "label_idx": label_idx, "class_name": cname})
        for p in val_p:
            splits["val"].append({"path": p, "label_idx": label_idx, "class_name": cname})
        for p in test_p:
            splits["test"].append({"path": p, "label_idx": label_idx, "class_name": cname})
    return splits


def main():
    parser = argparse.ArgumentParser(description="Fine-tune DeiT-Tiny or MobileViT on PlantVillage/PlantDoc and export ONNX.")
    parser.add_argument("--data_dir", required=True, help="Path to PlantVillage root directory (class subfolders).")
    parser.add_argument("--plantdoc_dir", default=None, help="Optional path to PlantDoc root directory.")
    parser.add_argument("--arch", choices=["deit_tiny", "mobilevit"], default="deit_tiny", help="Backbone architecture.")
    parser.add_argument("--epochs", type=int, default=10, help="Number of fine-tuning epochs.")
    parser.add_argument("--batch_size", type=int, default=32, help="Mini-batch size.")
    parser.add_argument("--lr", type=float, default=3e-4, help="Initial learning rate.")
    parser.add_argument("--seed", type=int, default=42, help="Random seed for split & training.")
    parser.add_argument("--output_dir", default=MODELS_DIR, help="Directory for checkpoints, ONNX, and manifest.")
    args = parser.parse_args()

    import torch
    import torch.nn as nn
    from torch.utils.data import DataLoader, Dataset
    from torchvision import transforms
    from transformers import AutoConfig, AutoImageProcessor, AutoModelForImageClassification

    torch.manual_seed(args.seed)
    np.random.seed(args.seed)
    os.makedirs(args.output_dir, exist_ok=True)

    class_names, samples_by_class = collect_samples(args.data_dir, args.plantdoc_dir)
    splits = stratified_split(class_names, samples_by_class, seed=args.seed)
    print(f"Found {len(class_names)} classes | Train={len(splits['train'])} Val={len(splits['val'])} Test={len(splits['test'])}")

    catalog_lookup = _load_catalog_lookup()
    idx_to_catalog_id = {}
    for idx, cname in enumerate(class_names):
        norm = _norm_label(cname)
        if norm in catalog_lookup:
            idx_to_catalog_id[str(idx)] = catalog_lookup[norm]

    split_manifest_path = os.path.join(args.output_dir, "split_manifest.json")
    with open(split_manifest_path, "w", encoding="utf-8") as f:
        json.dump({"class_names": class_names, "splits": splits}, f, indent=2)

    hf_model_id = ARCH_MAP[args.arch]
    processor = AutoImageProcessor.from_pretrained(hf_model_id)
    image_size = int(getattr(processor, "size", {}).get("height", 224) if isinstance(getattr(processor, "size", None), dict) else 224)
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

    train_loader = DataLoader(LeafDataset(splits["train"], train_tf), batch_size=args.batch_size, shuffle=True, num_workers=2)
    val_loader = DataLoader(LeafDataset(splits["val"], eval_tf), batch_size=args.batch_size, shuffle=False, num_workers=2)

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
        print(f"Epoch {epoch}/{args.epochs} | train_loss={history[-1]['train_loss']:.4f} train_acc={tr_acc:.4f} val_acc={val_acc:.4f}")

        if val_acc >= best_val_acc:
            best_val_acc = val_acc
            torch.save(model.state_dict(), best_ckpt)

    # Load best checkpoint and export dual-output ONNX (logits + last-layer attention)
    model.load_state_dict(torch.load(best_ckpt, map_location="cpu"))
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
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump({
            "architecture": hf_model_id,
            "arch_key": args.arch,
            "num_classes": len(class_names),
            "class_names": class_names,
            "idx_to_catalog_id": idx_to_catalog_id,
            "image_size": image_size,
            "mean": mean,
            "std": std,
            "best_val_acc": round(best_val_acc, 4),
            "epochs": args.epochs,
            "history": history,
        }, f, indent=2)

    print(f"Saved ONNX ViT model to {onnx_path}")
    print(f"Saved split manifest to {split_manifest_path}")


if __name__ == "__main__":
    main()
