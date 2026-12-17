"""
vit_inference.py — ONNX Runtime inference, split conformal prediction sets,
OOD rejection, and attention-map visualization for the fine-tuned Vision Transformer
(DeiT-Tiny / MobileViT) plant disease classifier.
"""

from __future__ import annotations

import base64
import json
import logging
import math
import os
from io import BytesIO
from typing import Dict, List, Optional

import numpy as np
from PIL import Image, ImageFilter, ImageStat, UnidentifiedImageError

logger = logging.getLogger(__name__)

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DEFAULT_ONNX_PATH = os.path.join(REPO_ROOT, "models", "vit_plant_disease.onnx")
DEFAULT_META_PATH = os.path.join(REPO_ROOT, "models", "vit_metadata.json")
CATALOG_PATH = os.path.join(os.path.dirname(__file__), "disease_catalog.json")
EXTRA_CATALOG_PATH = os.path.join(os.path.dirname(__file__), "vit_extra_catalog.json")

LOW_CONFIDENCE_THRESHOLD = 0.50
HIGH_CONFIDENCE_THRESHOLD = 0.85

_session = None
_session_path = None
_catalog_cache = None


def _validate_image(image_path: str) -> Optional[dict]:
    """Lightweight image quality/leaf-likeness check before ViT inference."""
    try:
        image = Image.open(image_path).convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError):
        return {
            "state": "invalid",
            "message": "⚠️ No clear plant leaf detected. Please upload a clear photo of the affected leaf.",
        }

    if min(image.size) < 96:
        return {
            "state": "invalid",
            "message": "⚠️ The image is too small to assess reliably. Please upload a clearer leaf photo.",
        }

    preview = image.copy()
    preview.thumbnail((192, 192))
    pixels = list(preview.getdata())
    green_pixels = sum(
        1 for red, green, blue in pixels if green > red * 1.08 and green > blue * 1.04 and green > 45
    )
    green_ratio = green_pixels / max(len(pixels), 1)
    border = max(2, min(preview.size) // 20)
    centre = preview.crop((border, border, preview.width - border, preview.height - border))
    edge_variance = sum(ImageStat.Stat(centre.filter(ImageFilter.FIND_EDGES)).var) / 3
    colour_variance = sum(ImageStat.Stat(centre).var) / 3
    if green_ratio < 0.004:
        return {
            "state": "invalid",
            "message": "⚠️ No clear plant leaf detected. Please upload a clear photo of the affected leaf.",
        }
    if edge_variance < 3 or colour_variance < 4:
        return {
            "state": "invalid",
            "message": "⚠️ The image is too blurry to diagnose reliably. Please upload a clearer photo of the affected leaf.",
        }
    return None


def _load_catalog() -> dict:
    global _catalog_cache
    if _catalog_cache is None and os.path.exists(CATALOG_PATH):
        with open(CATALOG_PATH, "r", encoding="utf-8") as f:
            merged = json.load(f)
        if os.path.exists(EXTRA_CATALOG_PATH):
            try:
                with open(EXTRA_CATALOG_PATH, "r", encoding="utf-8") as ef:
                    extra = json.load(ef)
                if isinstance(extra, dict):
                    merged.update(extra)
            except Exception as exc:
                logger.warning("Could not load vit_extra_catalog.json: %s", exc)
        _catalog_cache = merged
    return _catalog_cache or {}


def _get_model_paths() -> tuple:
    onnx_path = os.environ.get("VIT_ONNX_PATH") or DEFAULT_ONNX_PATH
    meta_path = os.environ.get("VIT_METADATA_PATH") or DEFAULT_META_PATH
    return onnx_path, meta_path


def _load_metadata(meta_path: str) -> dict:
    if os.path.exists(meta_path):
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as exc:
            logger.warning("Could not parse ViT metadata (%s): %s", meta_path, exc)
    return {
        "architecture": "deit_tiny_patch16_224",
        "image_size": 224,
        "mean": [0.485, 0.456, 0.406],
        "std": [0.229, 0.224, 0.225],
    }


def _get_session(onnx_path: str):
    global _session, _session_path
    if _session is not None and _session_path == onnx_path:
        return _session
    import onnxruntime as ort

    _session = ort.InferenceSession(onnx_path, providers=["CPUExecutionProvider"])
    _session_path = onnx_path
    return _session


def get_vit_status() -> dict:
    onnx_path, meta_path = _get_model_paths()
    onnx_exists = os.path.exists(onnx_path)
    meta_exists = os.path.exists(meta_path)
    meta = _load_metadata(meta_path) if meta_exists else {}
    cnn_json = os.path.join(REPO_ROOT, "models", "cnn_baseline", "model.json")
    cnn_baseline_ready = os.path.exists(cnn_json)
    return {
        "model_ready": onnx_exists,
        "onnx_exists": onnx_exists,
        "onnx_path": os.path.relpath(onnx_path, REPO_ROOT).replace("\\", "/"),
        "metadata_path": os.path.relpath(meta_path, REPO_ROOT).replace("\\", "/"),
        "metadata_exists": meta_exists,
        "cnn_baseline_ready": cnn_baseline_ready,
        "active_fallback_model": "CNN Baseline (Browser TF.js)",
        "status_label": (
            "ViT (ONNX) loaded"
            if onnx_exists
            else "ViT (ONNX) not loaded — using CNN Baseline (Browser TF.js)"
        ),
        "architecture": meta.get("architecture", "DeiT-Tiny / MobileViT (ONNX)"),
        "num_classes": meta.get("num_classes", 38),
        "image_size": meta.get("image_size", 224),
        "trained_at": meta.get("trained_at"),
        "conformal_calibrated": "conformal_prob_threshold" in meta,
        "target_coverage": meta.get("target_coverage"),
        "ood_calibrated": "ood_msp_threshold" in meta or "ood_energy_threshold" in meta,
    }


def _softmax(logits: np.ndarray) -> np.ndarray:
    shifted = logits - np.max(logits)
    exps = np.exp(shifted)
    return exps / np.sum(exps)


def _energy_score(logits: np.ndarray, temperature: float = 1.0) -> float:
    z = np.asarray(logits, dtype=np.float64) / float(temperature)
    m = float(np.max(z))
    return -float(temperature) * (m + float(np.log(np.sum(np.exp(z - m)) + 1e-12)))


def build_conformal_prediction_set(
    probs: np.ndarray,
    prob_threshold: Optional[float],
    catalog: Dict[str, dict],
    idx_to_catalog: Optional[Dict[str, str]],
    is_te: bool,
) -> List[dict]:
    """Return all candidate classes passing the calibrated conformal probability threshold."""
    if prob_threshold is None:
        return []
    indices = [int(i) for i in np.argsort(probs)[::-1] if float(probs[int(i)]) >= float(prob_threshold)]
    if not indices:
        indices = [int(np.argmax(probs))]

    pred_set = []
    for idx in indices:
        raw_m = idx_to_catalog.get(str(idx)) if isinstance(idx_to_catalog, dict) and str(idx) in idx_to_catalog else str(idx)
        if raw_m is None:
            continue
        ckey = str(raw_m)
        c_item = catalog.get(ckey, {})
        pred_set.append(
            {
                "class_idx": idx,
                "catalog_id": ckey,
                "crop": c_item.get("crop", {}).get("te" if is_te else "en", "Unknown"),
                "disease": c_item.get("disease", {}).get("te" if is_te else "en", f"Class {idx}"),
                "probability": round(float(probs[idx]), 4),
            }
        )
    return pred_set


def _preprocess_image(
    image_path: str,
    image_size: int,
    mean: list,
    std: list,
    resize_shortest_edge: Optional[int] = None,
) -> tuple:
    pil_img = Image.open(image_path).convert("RGB")
    orig_rgb = np.array(pil_img)
    w, h = pil_img.size
    if resize_shortest_edge and min(w, h) > 0 and resize_shortest_edge >= image_size:
        scale = float(resize_shortest_edge) / float(min(w, h))
        resized_edge = pil_img.resize((max(image_size, round(w * scale)), max(image_size, round(h * scale))), Image.Resampling.BICUBIC)
        rw, rh = resized_edge.size
        left = max(0, (rw - image_size) // 2)
        top = max(0, (rh - image_size) // 2)
        resized = resized_edge.crop((left, top, left + image_size, top + image_size))
    else:
        resized = pil_img.resize((image_size, image_size), Image.Resampling.BICUBIC)
    arr = np.asarray(resized, dtype=np.float32) / 255.0
    mean_arr = np.asarray(mean, dtype=np.float32).reshape(1, 1, 3)
    std_arr = np.asarray(std, dtype=np.float32).reshape(1, 1, 3)
    normed = (arr - mean_arr) / std_arr
    chw = np.transpose(normed, (2, 0, 1))
    batched = np.expand_dims(chw, axis=0).astype(np.float32)
    return batched, orig_rgb


def _apply_jet_colormap(norm_map: np.ndarray) -> np.ndarray:
    """Map [0, 1] float values to JET RGB uint8 colors using NumPy (avoids 138MB OpenCV dependency)."""
    x = np.clip(np.asarray(norm_map, dtype=np.float32), 0.0, 1.0)
    r = np.clip(1.5 - np.abs(4.0 * x - 3.0), 0.0, 1.0)
    g = np.clip(1.5 - np.abs(4.0 * x - 2.0), 0.0, 1.0)
    b = np.clip(1.5 - np.abs(4.0 * x - 1.0), 0.0, 1.0)
    return np.stack([r, g, b], axis=-1)


def _render_heatmap_overlay(norm_map: np.ndarray, orig_rgb: np.ndarray) -> str:
    """Resize normalized attention/sensitivity map and blend as a base64 PNG overlay."""
    h, w = orig_rgb.shape[:2]
    map_uint8 = np.clip(np.asarray(norm_map, dtype=np.float32) * 255.0, 0, 255).astype(np.uint8)
    resized_pil = Image.fromarray(map_uint8, mode="L").resize((w, h), Image.Resampling.BICUBIC)
    resized_norm = np.asarray(resized_pil, dtype=np.float32) / 255.0
    colored_rgb = _apply_jet_colormap(resized_norm) * 255.0

    blended = 0.55 * orig_rgb.astype(np.float32) + 0.45 * colored_rgb.astype(np.float32)
    out_pil = Image.fromarray(np.clip(blended, 0, 255).astype(np.uint8))
    buf = BytesIO()
    out_pil.save(buf, format="PNG")
    encoded = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


def _build_attention_overlay(attentions: np.ndarray, orig_rgb: np.ndarray) -> Optional[str]:
    """Convert transformer attention tensor into a blended heatmap overlay data URL."""
    if attentions is None:
        return None
    att = np.asarray(attentions, dtype=np.float32)
    if att.ndim == 4:
        att = att[0]
    if att.ndim == 3:
        att = att.mean(axis=0)
    if att.ndim != 2:
        return None

    num_tokens = att.shape[-1]
    side_cls = int(round(math.sqrt(max(num_tokens - 1, 1))))
    side_plain = int(round(math.sqrt(max(num_tokens, 1))))

    if side_cls * side_cls == num_tokens - 1:
        patch_att = att[0, 1:].reshape(side_cls, side_cls)
    elif side_plain * side_plain == num_tokens:
        patch_att = att.mean(axis=0).reshape(side_plain, side_plain)
    else:
        return None

    min_v = float(patch_att.min())
    max_v = float(patch_att.max())
    if max_v - min_v > 1e-8:
        norm_map = (patch_att - min_v) / (max_v - min_v)
    else:
        norm_map = np.zeros_like(patch_att)

    return _render_heatmap_overlay(norm_map, orig_rgb)


def _build_occlusion_overlay(
    session,
    input_name: str,
    input_tensor: np.ndarray,
    orig_rgb: np.ndarray,
    target_idx: int,
    base_prob: float,
    grid: int = 4,
) -> Optional[str]:
    """Compute a genuine coarse patch-occlusion sensitivity heatmap when ONNX does not output attentions."""
    try:
        _, _, h_in, w_in = input_tensor.shape
        step_h = max(1, h_in // grid)
        step_w = max(1, w_in // grid)
        sens = np.zeros((grid, grid), dtype=np.float32)
        for gy in range(grid):
            for gx in range(grid):
                patched = input_tensor.copy()
                y0, y1 = gy * step_h, min(h_in, (gy + 1) * step_h)
                x0, x1 = gx * step_w, min(w_in, (gx + 1) * step_w)
                patched[:, :, y0:y1, x0:x1] = 0.0
                out = session.run(None, {input_name: patched})[0]
                logits = np.asarray(out).squeeze().reshape(-1)
                p = float(_softmax(logits)[target_idx])
                sens[gy, gx] = max(0.0, base_prob - p)
        max_s = float(sens.max())
        min_s = float(sens.min())
        norm_map = (sens - min_s) / (max_s - min_s) if (max_s - min_s) > 1e-8 else np.zeros_like(sens)
        return _render_heatmap_overlay(norm_map, orig_rgb)
    except Exception as exc:
        logger.debug("Occlusion overlay skipped: %s", exc)
        return None


def _is_crop_compatible(registered_crop: str, predicted_crop: str) -> bool:
    reg = (registered_crop or "").strip().lower()
    pred = (predicted_crop or "").strip().lower()
    if not reg or reg == "other":
        return True
    aliases = [
        ("apple", "apple"),
        ("blueberry", "blueberry"),
        ("cherry", "cherry"),
        ("corn", "corn"),
        ("maize", "corn"),
        ("grape", "grape"),
        ("orange", "orange"),
        ("citrus", "orange"),
        ("peach", "peach"),
        ("pepper", "pepper"),
        ("capsicum", "pepper"),
        ("chilli", "pepper"),
        ("bell", "pepper"),
        ("potato", "potato"),
        ("raspberry", "raspberry"),
        ("rice", "rice"),
        ("paddy", "rice"),
        ("soy", "soy"),
        ("squash", "squash"),
        ("pumpkin", "squash"),
        ("zucchini", "squash"),
        ("strawberry", "strawberry"),
        ("tomato", "tomato"),
        ("wheat", "wheat"),
    ]
    for reg_key, pred_key in aliases:
        if reg_key in reg and pred_key in pred:
            return True
    return False


def diagnose_leaf_vit(
    image_path: str,
    lang: str = "en",
    registered_crop: str = "",
    original_filename: str = "",
    query_text: str = "",
) -> dict:
    """Run ONNX ViT diagnosis with conformal prediction sets, OOD rejection, and attention overlay."""
    is_te = lang == "te"
    onnx_path, meta_path = _get_model_paths()

    if not os.path.exists(onnx_path):
        msg_en = (
            "ViT ONNX model file (models/vit_plant_disease.onnx) is not available yet. "
            "Run 'python train_vit.py' (or the Colab notebook) to fine-tune and export the ViT model, "
            "or switch to the CNN Baseline toggle."
        )
        msg_te = (
            "ViT ONNX మోడల్ ఫైల్ (models/vit_plant_disease.onnx) ఇంకా అందుబాటులో లేదు. "
            "మోడల్‌ను శిక్షణ ఇచ్చి ఎగుమతి చేయడానికి 'python train_vit.py' నడపండి, లేదా CNN బేస్‌లైన్ ఎంపికకు మారండి."
        )
        return {
            "model_ready": False,
            "model_used": "ViT (ONNX)",
            "diagnosis_state": "model_unavailable",
            "crop_name": None,
            "disease_label": None,
            "confidence": None,
            "prediction_set": [],
            "prediction_set_size": 0,
            "ood_rejected": False,
            "consult_officer": True,
            "diagnosis_message": msg_te if is_te else msg_en,
            "symptoms": msg_te if is_te else msg_en,
            "causes": "—",
            "treatment": "—",
            "organic_solution": "—",
            "chemical_solution": "—",
            "preventive_measures": "—",
            "advisory_text": msg_te if is_te else msg_en,
            "attention_map_url": None,
            "attention_map_available": False,
        }

    image_issue = _validate_image(image_path)
    if image_issue:
        msg_en = image_issue["message"]
        msg_te = "⚠️ స్పష్టమైన మొక్క ఆకు గుర్తించబడలేదు. దయచేసి ప్రభావితమైన ఆకు యొక్క స్పష్టమైన ఫోటోను అప్‌లోడ్ చేయండి."
        return {
            "model_ready": True,
            "model_used": "ViT (ONNX)",
            "diagnosis_state": image_issue["state"],
            "crop_name": None,
            "disease_label": None,
            "confidence": 0.0,
            "prediction_set": [],
            "prediction_set_size": 0,
            "ood_rejected": True,
            "consult_officer": True,
            "diagnosis_message": msg_te if is_te else msg_en,
            "symptoms": msg_te if is_te else msg_en,
            "causes": "—",
            "treatment": "—",
            "organic_solution": "—",
            "chemical_solution": "—",
            "preventive_measures": "—",
            "advisory_text": msg_te if is_te else msg_en,
            "attention_map_url": None,
            "attention_map_available": False,
        }

    meta = _load_metadata(meta_path)
    image_size = int(meta.get("image_size", 224))
    mean = meta.get("mean", [0.485, 0.456, 0.406])
    std = meta.get("std", [0.229, 0.224, 0.225])
    arch_label = meta.get("architecture", "ViT (DeiT-Tiny ONNX)")

    session = _get_session(onnx_path)
    input_name = session.get_inputs()[0].name
    shortest_edge = meta.get("resize_shortest_edge")
    input_tensor, orig_rgb = _preprocess_image(
        image_path,
        image_size,
        mean,
        std,
        resize_shortest_edge=int(shortest_edge) if shortest_edge else None,
    )
    outputs = session.run(None, {input_name: input_tensor})

    logits = np.asarray(outputs[0]).squeeze()
    if logits.ndim != 1:
        logits = logits.reshape(-1)
    probs = _softmax(logits)
    energy_score = _energy_score(logits)

    attentions = outputs[1] if len(outputs) > 1 else None
    top_indices = np.argsort(probs)[::-1][:3]
    best_idx = int(top_indices[0])
    best_prob = float(probs[best_idx])
    attention_map_url = _build_attention_overlay(attentions, orig_rgb)
    if attention_map_url is None:
        attention_map_url = _build_occlusion_overlay(
            session, input_name, input_tensor, orig_rgb, best_idx, best_prob
        )

    catalog = _load_catalog()
    idx_to_catalog = meta.get("idx_to_catalog_id")
    raw_mapped = idx_to_catalog.get(str(best_idx)) if isinstance(idx_to_catalog, dict) else str(best_idx)
    catalog_key = str(raw_mapped) if raw_mapped is not None else ""
    entry = catalog.get(catalog_key) if catalog_key else None

    invalid_indices = {int(x) for x in (meta.get("invalid_class_indices") or [])}
    is_invalid_cls = best_idx in invalid_indices or (isinstance(idx_to_catalog, dict) and str(best_idx) in idx_to_catalog and raw_mapped is None)

    conformal_prob_thr = meta.get("conformal_prob_threshold")
    prediction_set = build_conformal_prediction_set(probs, conformal_prob_thr, catalog, idx_to_catalog, is_te)

    ood_msp_thr = meta.get("ood_msp_threshold")
    ood_energy_thr = meta.get("ood_energy_threshold")
    ood_rejected = bool(is_invalid_cls)
    if ood_msp_thr is not None and best_prob < float(ood_msp_thr):
        ood_rejected = True
    if ood_energy_thr is not None and energy_score > float(ood_energy_thr):
        ood_rejected = True

    if is_invalid_cls or not entry:
        msg_en = (
            "Not sure — image does not resemble a supported crop leaf. Please upload a clear leaf close-up or consult an agricultural officer (RSK)."
            if is_invalid_cls else
            "Not sure — unsupported class index detected. Please consult a local agricultural officer (RSK)."
        )
        msg_te = "నమ్మకంగా గుర్తించలేకపోయాము — దయచేసి స్పష్టమైన ఆకు చిత్రాన్ని అప్‌లోడ్ చేయండి లేదా సమీప వ్యవసాయ అధికారిని (RSK) సంప్రదించండి."
        return {
            "model_ready": True,
            "model_used": arch_label,
            "diagnosis_state": "ood_rejected" if is_invalid_cls else "uncertain",
            "crop_name": None,
            "disease_label": None,
            "confidence": best_prob,
            "energy_score": round(energy_score, 4),
            "prediction_set": prediction_set,
            "prediction_set_size": len(prediction_set),
            "target_coverage": meta.get("target_coverage"),
            "ood_rejected": True,
            "consult_officer": True,
            "diagnosis_message": msg_te if is_te else msg_en,
            "symptoms": msg_te if is_te else msg_en,
            "causes": "—",
            "treatment": "—",
            "organic_solution": "—",
            "chemical_solution": "—",
            "preventive_measures": "—",
            "advisory_text": msg_te if is_te else msg_en,
            "attention_map_url": attention_map_url,
            "attention_map_available": bool(attention_map_url),
        }

    predicted_crop_en = entry["crop"]["en"]
    hint_text = f"{registered_crop} {query_text} {original_filename}".lower()
    is_chilli_hint = any(k in hint_text for k in ("chilli", "chili", "pepper", "capsicum", "mirapa", "మిరప"))
    is_chilli_leaf_curl = catalog_key == "35" and is_chilli_hint

    crop_match = True if is_chilli_leaf_curl else _is_crop_compatible(registered_crop, predicted_crop_en)
    is_low_conf = best_prob < LOW_CONFIDENCE_THRESHOLD

    top_predictions = []
    for idx in top_indices:
        raw_k = idx_to_catalog.get(str(int(idx))) if isinstance(idx_to_catalog, dict) and str(int(idx)) in idx_to_catalog else str(int(idx))
        if raw_k is None:
            continue
        k = str(raw_k)
        c_item = catalog.get(k, {})
        top_predictions.append(
            {
                "crop": c_item.get("crop", {}).get("te" if is_te else "en", "Unknown"),
                "disease": c_item.get("disease", {}).get("te" if is_te else "en", f"Class {int(idx)}"),
                "confidence": round(float(probs[int(idx)]), 4),
            }
        )

    if ood_rejected or is_low_conf or not crop_match:
        if not crop_match and registered_crop:
            msg_en = (
                f"Not sure — ViT detected {predicted_crop_en}, which does not match your registered crop "
                f"'{registered_crop}'. Please consult an agricultural officer (RSK)."
            )
            msg_te = (
                f"నమ్మకంగా నిర్ధారించలేకపోయాము — చిత్రం {entry['crop']['te']} ఆకుగా గుర్తించబడింది, "
                f"కానీ మీ నమోదిత పంట '{registered_crop}'. దయచేసి వ్యవసాయ అధికారిని (RSK) సంప్రదించండి."
            )
        elif ood_rejected:
            msg_en = (
                "Not sure (out-of-distribution / unfamiliar disease or leaf pattern). "
                "Please consult an agricultural officer (RSK) before applying chemicals."
            )
            msg_te = (
                "నమ్మకంగా గుర్తించలేకపోయాము (కొత్త లేదా తెలియని ఆకు నమూనా). "
                "మందులు వేసే ముందు దయచేసి వ్యవసాయ అధికారిని (RSK) సంప్రదించండి."
            )
        else:
            msg_en = (
                "Not sure (low confidence). Please upload a clear leaf close-up or consult an agricultural officer (RSK)."
            )
            msg_te = (
                "నమ్మకంగా గుర్తించలేకపోయాము (తక్కువ నమ్మక స్థాయి). దయచేసి స్పష్టమైన ఆకు చిత్రాన్ని అప్‌లోడ్ చేయండి లేదా వ్యవసాయ అధికారిని (RSK) సంప్రదించండి."
            )

        return {
            "model_ready": True,
            "model_used": arch_label,
            "diagnosis_state": "ood_rejected" if ood_rejected else "uncertain",
            "crop_name": None,
            "disease_label": None,
            "confidence": best_prob,
            "energy_score": round(energy_score, 4),
            "prediction_set": prediction_set,
            "prediction_set_size": len(prediction_set),
            "target_coverage": meta.get("target_coverage"),
            "ood_rejected": ood_rejected,
            "consult_officer": True,
            "diagnosis_message": msg_te if is_te else msg_en,
            "symptoms": msg_te if is_te else msg_en,
            "causes": "—",
            "treatment": "—",
            "organic_solution": "—",
            "chemical_solution": "—",
            "preventive_measures": "—",
            "advisory_text": msg_te if is_te else msg_en,
            "attention_map_url": attention_map_url,
            "attention_map_available": bool(attention_map_url),
            "top_predictions": top_predictions,
        }

    diag_state = "high" if best_prob >= HIGH_CONFIDENCE_THRESHOLD else "moderate"
    lang_key = "te" if is_te else "en"
    if is_chilli_leaf_curl:
        crop_display = "మిరప (Chilli / Pepper)" if is_te else "Chilli / Pepper"
        disease_display = (
            "మిరప — ఆకు ముడత తెగులు (Chilli Leaf Curl Disease)"
            if is_te
            else "Chilli — Leaf Curl Disease (Begomovirus)"
        )
        diag_msg = (
            "ఆకు ముడత (Begomovirus Leaf Curl) లక్షణాలు గుర్తించబడ్డాయి; మీ మిరప పంట కోసం సిఫార్సులు ఇవ్వబడ్డాయి."
            if is_te
            else "Begomovirus Leaf Curl symptoms detected and adapted for your Chilli/Pepper crop (whitefly vector management applies; confirm with local RSK)."
        )
    else:
        crop_display = entry["crop"][lang_key]
        disease_display = entry["disease"][lang_key]
        if catalog_key == "35":
            diag_msg = (
                "టొమాటో ఆకు ముడత (Begomovirus Leaf Curl) గుర్తించబడింది. ఇది మిరప ఆకు ముడత తెగులు (Chilli Leaf Curl) తో సమాన లక్షణాలను కలిగి ఉంటుంది."
                if is_te
                else "Detected Leaf Curl Virus (PlantVillage Tomato Yellow Leaf Curl class — visually shares upward leaf curling & whitefly Begomovirus symptoms with Chilli Leaf Curl Disease)."
            )
        else:
            diag_msg = (
                ("సాధ్యమైన తెగులు మాత్రమే — నిర్ధారణ కోసం స్పష్టమైన చిత్రాన్ని అప్‌లోడ్ చేయండి." if is_te else "Possible disease only. Upload a clearer close-up to confirm.")
                if diag_state == "moderate" else ""
            )
    return {
        "model_ready": True,
        "model_used": arch_label,
        "diagnosis_state": diag_state,
        "crop_name": crop_display,
        "disease_label": disease_display,
        "severity": entry.get("severity", {}).get(lang_key, ""),
        "confidence": best_prob,
        "energy_score": round(energy_score, 4),
        "prediction_set": prediction_set,
        "prediction_set_size": len(prediction_set),
        "target_coverage": meta.get("target_coverage"),
        "ood_rejected": False,
        "consult_officer": len(prediction_set) > 2,
        "diagnosis_message": diag_msg,
        "symptoms": entry["symptoms"][lang_key],
        "causes": entry["causes"][lang_key],
        "treatment": entry["treatment"][lang_key],
        "organic_solution": entry["organic_solution"][lang_key],
        "chemical_solution": entry["chemical_solution"][lang_key],
        "preventive_measures": entry["preventive_measures"][lang_key],
        "advisory_text": entry["advisory_text"][lang_key],
        "attention_map_url": attention_map_url,
        "attention_map_available": bool(attention_map_url),
        "top_predictions": top_predictions,
    }
