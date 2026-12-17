"""
scripts/download_models.py — Download local CNN Baseline (TF.js MobileNetV2, 38 PlantVillage
classes) and pre-exported DINOv2-Small ViT ONNX (rodynaemad/plant-disease-dinov2-small,
all 38 PlantVillage classes matching api/disease_catalog.json 0..37) so both Crop Doctor
pipelines run locally offline.
"""

from __future__ import annotations

import json
import os
import shutil
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CNN_DIR = REPO_ROOT / "models" / "cnn_baseline"
MODELS_DIR = REPO_ROOT / "models"

CNN_BASE_URL = (
    "https://raw.githubusercontent.com/rexsimiloluwah/"
    "PLANT-DISEASE-CLASSIFIER-WEB-APP-TENSORFLOWJS/master/tensorflowjs-model"
)
VIT_HF_REPO = "rodynaemad/plant-disease-dinov2-small"
VIT_ONNX_FILENAME = "onnx/model_with_features_quantized.onnx"


def download_cnn_baseline() -> None:
    CNN_DIR.mkdir(parents=True, exist_ok=True)
    model_json_path = CNN_DIR / "model.json"
    print(f"Downloading {CNN_BASE_URL}/model.json ...")
    urllib.request.urlretrieve(f"{CNN_BASE_URL}/model.json", model_json_path)
    manifest = json.loads(model_json_path.read_text(encoding="utf-8")).get("weightsManifest", [])
    for group in manifest:
        for rel_path in group.get("paths", []):
            out_file = CNN_DIR / rel_path
            out_file.parent.mkdir(parents=True, exist_ok=True)
            print(f"  -> {rel_path}")
            urllib.request.urlretrieve(f"{CNN_BASE_URL}/{rel_path}", out_file)
    print(f"CNN baseline ready at {CNN_DIR}")


def download_vit_onnx() -> None:
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    from huggingface_hub import hf_hub_download

    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    cached_onnx = hf_hub_download(repo_id=VIT_HF_REPO, filename=VIT_ONNX_FILENAME)
    dest_onnx = MODELS_DIR / "vit_plant_disease.onnx"
    shutil.copy2(cached_onnx, dest_onnx)

    pre = json.loads(Path(hf_hub_download(repo_id=VIT_HF_REPO, filename="preprocessor_config.json")).read_text(encoding="utf-8"))
    crop_cfg = pre.get("crop_size") or {}
    size_cfg = pre.get("size") or {}
    metadata = {
        "architecture": "DINOv2-Small (PlantVillage 38-class ONNX)",
        "source_repo": VIT_HF_REPO,
        "source_file": VIT_ONNX_FILENAME,
        "num_classes": 38,
        "image_size": int(crop_cfg.get("height") or 224),
        "resize_shortest_edge": int(size_cfg.get("shortest_edge") or 256),
        "mean": pre.get("image_mean", [0.485, 0.456, 0.406]),
        "std": pre.get("image_std", [0.229, 0.224, 0.225]),
        "ood_msp_threshold": 0.45,
        "idx_to_catalog_id": {str(i): str(i) for i in range(38)},
        "note": "Exact 38 PlantVillage classes matching api/disease_catalog.json indices 0..37.",
    }
    dest_meta = MODELS_DIR / "vit_metadata.json"
    dest_meta.write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"ViT ONNX ready at {dest_onnx} and metadata at {dest_meta}")


if __name__ == "__main__":
    download_cnn_baseline()
    download_vit_onnx()
