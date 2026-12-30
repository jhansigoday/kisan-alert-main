"""
vit_inference.py — ONNX Runtime inference, image validation/EXIF/alpha preprocessing,
split conformal prediction sets, OOD & ambiguity rejection, supported-crop derivation,
and spatially aligned sensitivity/attention visualization.
"""

from __future__ import annotations

import base64
import json
import logging
import math
import os
from io import BytesIO
from typing import Dict, List, Optional, Tuple

import numpy as np
from PIL import Image, ImageFilter, ImageOps, ImageStat, UnidentifiedImageError

logger = logging.getLogger(__name__)

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DEFAULT_ONNX_PATH = os.path.join(REPO_ROOT, "models", "vit_plant_disease.onnx")
DEFAULT_META_PATH = os.path.join(REPO_ROOT, "models", "vit_metadata.json")
CATALOG_PATH = os.path.join(os.path.dirname(__file__), "disease_catalog.json")
EXTRA_CATALOG_PATH = os.path.join(os.path.dirname(__file__), "vit_extra_catalog.json")
COTTON_HEAD_PATH = os.path.join(REPO_ROOT, "models", "cotton_head.npz")
COTTON_META_PATH = os.path.join(REPO_ROOT, "models", "cotton_metadata.json")
COTTON_CATALOG_PATH = os.path.join(os.path.dirname(__file__), "cotton_catalog.json")

_cotton_assets_cache = None

# Documented thresholds:
# - OOD_MSP_THRESHOLD (0.45): rejects out-of-distribution/non-PlantVillage objects (e.g., cotton bolls).
# - LOW_CONFIDENCE_THRESHOLD (0.55): peak probability below this is marked uncertain rather than confident.
# - AMBIGUITY_MARGIN_THRESHOLD (0.12): top-1 minus top-2 gap below this is flagged ambiguous/uncertain.
# - HIGH_CONFIDENCE_THRESHOLD (0.85): strong in-domain match (with sufficient margin).
DEFAULT_OOD_MSP_THRESHOLD = 0.45
LOW_CONFIDENCE_THRESHOLD = 0.55
AMBIGUITY_MARGIN_THRESHOLD = 0.12
HIGH_CONFIDENCE_THRESHOLD = 0.85

ALLOWED_PIL_FORMATS = {"JPEG", "PNG", "WEBP"}
MAX_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MB

_session = None
_session_path = None
_catalog_cache = None


def _encode_rgb_png_data_url(rgb_arr: np.ndarray) -> str:
    pil_out = Image.fromarray(np.clip(rgb_arr, 0, 255).astype(np.uint8))
    buf = BytesIO()
    pil_out.save(buf, format="PNG")
    encoded = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


def _open_clean_rgb(image_path: str) -> Tuple[Optional[Image.Image], Optional[dict], dict]:
    """Decode JPG/JPEG/PNG/WEBP safely, apply EXIF orientation, and composite transparency."""
    if not os.path.exists(image_path) or os.path.getsize(image_path) <= 0:
        return None, {
            "state": "invalid",
            "error_code": "EMPTY_FILE",
            "message": "Uploaded image file is empty. Please choose a valid JPG, PNG, or WEBP leaf photo.",
            "message_te": "అప్‌లోడ్ చేసిన ఫైల్ ఖాళీగా ఉంది. దయచేసి సరైన JPG, PNG లేదా WEBP ఆకు ఫోటోను ఎంచుకోండి.",
        }, {}

    if os.path.getsize(image_path) > MAX_IMAGE_BYTES:
        return None, {
            "state": "invalid",
            "error_code": "FILE_TOO_LARGE",
            "message": "Image exceeds 10 MB limit. Please upload a smaller leaf photo.",
            "message_te": "చిత్రం పరిమాణం 10 MB కంటే ఎక్కువగా ఉంది. దయచేసి చిన్న ఫోటోను అప్‌లోడ్ చేయండి.",
        }, {}

    try:
        with Image.open(image_path) as raw:
            fmt = (raw.format or "").upper()
            if fmt and fmt not in ALLOWED_PIL_FORMATS:
                return None, {
                    "state": "invalid",
                    "error_code": "UNSUPPORTED_FORMAT",
                    "message": f"Unsupported image format ({fmt}). Please upload a JPG, JPEG, PNG, or WEBP image.",
                    "message_te": f"మద్దతు లేని చిత్ర ఫార్మాట్ ({fmt}). దయచేసి JPG, PNG లేదా WEBP చిత్రాన్ని అప్‌లోడ్ చేయండి.",
                }, {}
            raw.load()
            oriented = ImageOps.exif_transpose(raw)
            if oriented.mode in ("RGBA", "LA") or (oriented.mode == "P" and "transparency" in oriented.info):
                rgba = oriented.convert("RGBA")
                bg = Image.new("RGBA", rgba.size, (245, 245, 245, 255))
                bg.paste(rgba, (0, 0), rgba)
                rgb_img = bg.convert("RGB")
            else:
                rgb_img = oriented.convert("RGB")
            return rgb_img, None, {"width": rgb_img.width, "height": rgb_img.height, "format": fmt or "UNKNOWN"}
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        logger.warning("Failed to decode uploaded image (%s): %s", os.path.basename(image_path), exc)
        return None, {
            "state": "invalid",
            "error_code": "CORRUPT_IMAGE",
            "message": "Could not decode image file. It may be corrupted or not a valid JPG/PNG/WEBP photo.",
            "message_te": "చిత్రాన్ని చదవలేకపోయాము. ఫైల్ పాడైపోయి ఉండవచ్చు; దయచేసి మరో ఫోటోను అప్‌లోడ్ చేయండి.",
        }, {}


def _assess_image_quality(rgb_img: Image.Image, base_info: dict) -> Tuple[Optional[dict], dict]:
    """Validate dimensions, exposure, sharpness, and botanical leaf presence separately from classifier confidence."""
    w, h = rgb_img.size
    quality: dict = {
        "width": w,
        "height": h,
        "format": base_info.get("format", "UNKNOWN"),
        "warnings": [],
        "warnings_te": [],
    }

    if min(w, h) < 96:
        return {
            "state": "invalid",
            "error_code": "IMAGE_TOO_SMALL",
            "message": f"Image resolution ({w}x{h}) is too small. Please upload a clearer leaf photo at least 96x96 pixels.",
            "message_te": f"చిత్రం రిజల్యూషన్ ({w}x{h}) చాలా తక్కువగా ఉంది. కనీసం 96x96 పిక్సెల్స్ ఉన్న స్పష్టమైన ఫోటోను అప్‌లోడ్ చేయండి.",
        }, quality

    if max(w, h) > 8192:
        return {
            "state": "invalid",
            "error_code": "IMAGE_TOO_LARGE",
            "message": "Image resolution exceeds 8192px. Please resize and re-upload.",
            "message_te": "చిత్రం రిజల్యూషన్ చాలా పెద్దదిగా ఉంది. దయచేసి చిన్న పరిమాణంలో అప్‌లోడ్ చేయండి.",
        }, quality

    preview = rgb_img.copy()
    preview.thumbnail((192, 192))
    px_arr = np.asarray(preview, dtype=np.float32).reshape(-1, 3)
    n_px = max(len(px_arr), 1)

    r_ch, g_ch, b_ch = px_arr[:, 0], px_arr[:, 1], px_arr[:, 2]
    green_mask = (g_ch > r_ch * 1.06) & (g_ch > b_ch * 1.02) & (g_ch > 40.0)
    chlorotic_mask = (r_ch > 65.0) & (g_ch > 50.0) & (r_ch > b_ch * 1.15) & (np.abs(r_ch - g_ch) <= 85.0)
    green_ratio = float(np.sum(green_mask)) / n_px
    botanical_ratio = float(np.sum(green_mask | chlorotic_mask)) / n_px

    border = max(2, min(preview.size) // 20)
    centre = preview.crop((border, border, preview.width - border, preview.height - border))
    edge_variance = sum(ImageStat.Stat(centre.filter(ImageFilter.FIND_EDGES)).var) / 3.0
    colour_variance = sum(ImageStat.Stat(centre).var) / 3.0
    mean_brightness = float(sum(ImageStat.Stat(preview).mean) / 3.0)

    quality.update(
        {
            "mean_brightness": round(mean_brightness, 1),
            "edge_sharpness": round(edge_variance, 1),
            "colour_variance": round(colour_variance, 1),
            "green_ratio": round(green_ratio, 4),
            "botanical_ratio": round(botanical_ratio, 4),
        }
    )

    if edge_variance < 2.8 or colour_variance < 3.5:
        return {
            "state": "invalid",
            "error_code": "BLURRY_OR_BLANK",
            "message": "The uploaded image appears blank or severely blurry. Please take a focused close-up of a single leaf.",
            "message_te": "చిత్రం చాలా అస్పష్టంగా లేదా ఖాళీగా ఉంది. దయచేసి స్పష్టమైన ఆకు ఫోటోను తీసి అప్‌లోడ్ చేయండి.",
        }, quality

    if mean_brightness < 22 or mean_brightness > 243:
        return {
            "state": "invalid",
            "error_code": "POOR_LIGHTING",
            "message": "The image is too dark or washed out to inspect leaf symptoms reliably. Please retake in even daylight.",
            "message_te": "వెలుతురు చాలా తక్కువగా లేదా ఎక్కువగా ఉంది. దయచేసి సరైన పగటి వెలుతురులో ఫోటో తీయండి.",
        }, quality

    if botanical_ratio < 0.012:
        return {
            "state": "invalid",
            "error_code": "NO_LEAF_DETECTED",
            "message": "No clear plant leaf foliage detected in this photo. Please upload a close-up of the affected plant leaf.",
            "message_te": "ఈ ఫోటోలో స్పష్టమైన మొక్క ఆకు గుర్తించబడలేదు. దయచేసి వ్యాధి సోకిన ఆకు యొక్క దగ్గరి ఫోటోను అప్‌లోడ్ చేయండి.",
        }, quality

    if min(w, h) < 224:
        quality["warnings"].append(f"Low input resolution ({w}x{h}) may obscure fine leaf lesions.")
        quality["warnings_te"].append(f"తక్కువ రిజల్యూషన్ ({w}x{h}) వల్ల చిన్న మచ్చలు స్పష్టంగా కనిపించకపోవచ్చు.")
    if edge_variance < 18.0:
        quality["warnings"].append("Image appears slightly soft/unsharp; hold camera steady for closer inspection.")
        quality["warnings_te"].append("చిత్రం కొంచెం అస్పష్టంగా ఉంది; స్పష్టమైన ఫోటో మరింత మెరుగైన అంచనా ఇస్తుంది.")
    if mean_brightness < 55 or mean_brightness > 210:
        quality["warnings"].append("Suboptimal lighting (shadows or glare) can shift leaf color tones.")
        quality["warnings_te"].append("వెలుతురు/నీడల వల్ల ఆకు రంగు కొద్దిగా మారవచ్చు.")

    aspect = max(w, h) / max(min(w, h), 1)
    if aspect > 1.35:
        quality["warnings"].append("Non-square framing: center region was cropped to 224x224 for model analysis.")
        quality["warnings_te"].append("చతురస్రాకారంలో లేని చిత్రం: విశ్లేషణ కోసం మధ్య భాగాన్ని 224x224 కు కత్తిరించాము.")

    return None, quality


def _validate_image(image_path: str) -> Optional[dict]:
    """Backwards-compatible validation wrapper returning an error dict if invalid, else None."""
    rgb, decode_err, info = _open_clean_rgb(image_path)
    if decode_err:
        return decode_err
    quality_err, _ = _assess_image_quality(rgb, info)
    return quality_err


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
        "num_classes": 38,
        "image_size": 224,
        "mean": [0.485, 0.456, 0.406],
        "std": [0.229, 0.224, 0.225],
    }


def _load_cotton_assets() -> Optional[dict]:
    global _cotton_assets_cache
    if _cotton_assets_cache is not None:
        return _cotton_assets_cache if _cotton_assets_cache else None
    if not (os.path.exists(COTTON_HEAD_PATH) and os.path.exists(COTTON_META_PATH) and os.path.exists(COTTON_CATALOG_PATH)):
        _cotton_assets_cache = {}
        return None
    try:
        npz = np.load(COTTON_HEAD_PATH)
        with open(COTTON_META_PATH, "r", encoding="utf-8") as mf:
            c_meta = json.load(mf)
        with open(COTTON_CATALOG_PATH, "r", encoding="utf-8") as cf:
            c_cat = json.load(cf)
        pv_global = np.asarray(npz["pv_global_centroid"], dtype=np.float32)
        pv_protos = np.asarray(npz["pv_prototypes"], dtype=np.float32) if "pv_prototypes" in npz else pv_global[None, :]
        unified_w = np.asarray(npz["unified_W"], dtype=np.float32) if "unified_W" in npz else None
        unified_b = np.asarray(npz["unified_b"], dtype=np.float32) if "unified_b" in npz else None
        unified_t = float(np.asarray(npz["unified_T"]).reshape(-1)[0]) if "unified_T" in npz else 1.0
        all_leaf_protos = np.asarray(npz["all_leaf_prototypes"], dtype=np.float32) if "all_leaf_prototypes" in npz else np.concatenate([pv_protos, np.asarray(npz["cotton_centroids"], dtype=np.float32)], axis=0)
        pv_field_protos = np.asarray(npz["pv_and_field_prototypes"], dtype=np.float32) if "pv_and_field_prototypes" in npz else pv_protos
        _cotton_assets_cache = {
            "cotton_W": np.asarray(npz["cotton_W"], dtype=np.float32),
            "cotton_b": np.asarray(npz["cotton_b"], dtype=np.float32),
            "cotton_T": float(np.asarray(npz["cotton_T"]).reshape(-1)[0]),
            "cotton_centroids": np.asarray(npz["cotton_centroids"], dtype=np.float32),
            "pv_global_centroid": pv_global,
            "pv_prototypes": pv_protos,
            "pv_and_field_prototypes": pv_field_protos,
            "all_leaf_prototypes": all_leaf_protos,
            "unified_W": unified_w,
            "unified_b": unified_b,
            "unified_T": unified_t,
            "domain_w": np.asarray(npz["domain_w"], dtype=np.float32),
            "domain_b": float(np.asarray(npz["domain_b"]).reshape(-1)[0]),
            "meta": c_meta,
            "catalog": c_cat,
        }
        return _cotton_assets_cache
    except Exception as exc:
        logger.warning("Could not load Cotton head assets: %s", exc)
        _cotton_assets_cache = {}
        return None


def get_supported_crops_summary(meta: Optional[dict] = None, catalog: Optional[dict] = None) -> List[dict]:
    """Derive exact supported crops and disease counts strictly from active model metadata + catalog."""
    if meta is None:
        _, meta_path = _get_model_paths()
        meta = _load_metadata(meta_path)
    if catalog is None:
        catalog = _load_catalog()

    num_classes = int(meta.get("num_classes") or len(meta.get("idx_to_catalog_id") or {}) or 38)
    idx_to_catalog = meta.get("idx_to_catalog_id")
    invalid_set = {int(x) for x in (meta.get("invalid_class_indices") or [])}

    grouped: Dict[str, dict] = {}
    for idx in range(num_classes):
        if idx in invalid_set:
            continue
        raw_cid = idx_to_catalog.get(str(idx)) if isinstance(idx_to_catalog, dict) else str(idx)
        if raw_cid is None:
            continue
        entry = catalog.get(str(raw_cid))
        if not entry:
            continue
        crop_en = entry["crop"]["en"]
        crop_te = entry["crop"]["te"]
        dis_en = entry["disease"]["en"]
        item = grouped.setdefault(
            crop_en,
            {"crop": crop_en, "crop_te": crop_te, "diseases": [], "has_healthy_class": False},
        )
        item["diseases"].append(dis_en)
        if "healthy" in dis_en.lower():
            item["has_healthy_class"] = True

    onnx_path, _ = _get_model_paths()
    if os.path.abspath(onnx_path) == os.path.abspath(DEFAULT_ONNX_PATH) and num_classes == 38:
        cotton = _load_cotton_assets()
        if cotton:
            c_cat = cotton["catalog"]
            ordered_cids = sorted(c_cat.keys(), key=lambda k: int(k) if str(k).isdigit() else 999)
            grouped["Cotton"] = {
                "crop": "Cotton",
                "crop_te": "పత్తి",
                "diseases": [c_cat[cid]["disease"]["en"] for cid in ordered_cids if "disease" in c_cat[cid]],
                "has_healthy_class": True,
            }

    return sorted(grouped.values(), key=lambda x: x["crop"])


def _build_diagnosis_reasoning(
    entry: Optional[dict],
    top_predictions: List[dict],
    confidence: Optional[float],
    margin: Optional[float],
    is_te: bool,
    is_uncertain: bool = False,
) -> Dict[str, str]:
    """Generate transparent observed-vs-inferred reasoning and escalation criteria."""
    if is_uncertain or not entry:
        alt_txt = ""
        if top_predictions:
            alt_parts = [f"{p.get('disease', '')} ({float(p.get('probability', p.get('confidence', 0)))*100:.1f}%)" for p in top_predictions[:2]]
            alt_txt = ", ".join(alt_parts)
        if is_te:
            reasoning_te = (
                "గమనించిన అంశాలు vs అంచనా: చిత్రంలో కనిపించిన ఆకు/భాగం నమూనా మోడల్ ధృవీకరించిన వ్యాధి తరగతులతో సరిపోలలేదు. "
                + (f"అగ్ర అంచనాలు ({alt_txt}) మధ్య వ్యత్యాసం తక్కువగా లేదా OOD పరిమితి దాటకపోవడంతో ఏ ఒక్క వ్యాధినీ ఖచ్చితంగా నిర్ధారించలేదు." if alt_txt else "దయచేసి స్పష్టమైన సింగిల్ ఆకు ఫోటోను పగటి వెలుతురులో అప్‌లోడ్ చేయండి.")
            )
            help_te = "స్పష్టమైన ఆకు ముందు/వెనుక ఫోటోలతో సమీప రైతు సేవా కేంద్రం (RSK) లేదా వ్యవసాయ అధికారిని సంప్రదించండి; నిర్ధారణ లేకుండా రసాయనాలు పిచికారీ చేయవద్దు."
            return {"reasoning": reasoning_te, "when_to_seek_help": help_te}
        reasoning_en = (
            "Observed vs. inferred gap: Visual features did not cleanly match a single validated disease leaf cluster. "
            + (f"Top model alternatives ({alt_txt}) remained unconfirmed due to low margin or out-of-distribution feature distance, so no pathogen cause is assumed." if alt_txt else "Please upload a clearer single-leaf daylight close-up.")
        )
        help_en = "Inspect upper and lower leaf surfaces directly and consult your nearest Rythu Seva Kendra (RSK) / Agricultural Officer before applying chemicals."
        return {"reasoning": reasoning_en, "when_to_seek_help": help_en}

    lang_key = "te" if is_te else "en"
    dis_name = entry["disease"][lang_key]
    sym_txt = entry.get("symptoms", {}).get(lang_key, "")
    cause_txt = entry.get("causes", {}).get(lang_key, "")
    conf_pct = f"{float(confidence or 0.0) * 100:.1f}%"
    alt_clause = ""
    if len(top_predictions) >= 2:
        alt = top_predictions[1]
        alt_pct = f"{float(alt.get('probability', alt.get('confidence', 0.0))) * 100:.1f}%"
        alt_name = alt.get("disease", "")
        alt_clause = (
            f" ప్రత్యామ్నాయ అంచనా '{alt_name}' ({alt_pct}) కంటే ఈ లక్షణాలు స్పష్టంగా వేరుగా ఉన్నాయి (వ్యత్యాసం {(margin or 0)*100:.1f}%)."
            if is_te else
            f" It separated from alternative '{alt_name}' ({alt_pct}) by a margin of {(margin or 0)*100:.1f}% because lesion texture and discoloration matched '{dis_name}' more strongly."
        )

    if is_te:
        reasoning_te = (
            f"గమనించిన లక్షణాలు vs అంచనా ({conf_pct}): {sym_txt} — ఈ దృశ్య నమూనా '{dis_name}' తో సరిపోలింది.{alt_clause} "
            f"(అంచనా వేసిన కారకం: {cause_txt} — ప్రయోగశాల పరీక్ష లేకుండా కేవలం ఫోటో ద్వారా సూచించబడింది)."
        )
        help_te = (
            "లక్షణాలు వేగంగా ఇతర మొక్కలకు వ్యాపిస్తుంటే, పంట రకం ఈ మోడల్‌లో లేకుంటే, లేదా ఏదైనా రసాయన మందు మోతాదు నిర్ణయించే ముందు సమీప RSK / వ్యవసాయ అధికారిని కలవండి."
        )
        return {"reasoning": reasoning_te, "when_to_seek_help": help_te}

    reasoning_en = (
        f"Observed vs. inferred reasoning ({conf_pct} model score): Observed foliage features align with '{dis_name}' ({sym_txt}).{alt_clause} "
        f"Inferred likely cause: {cause_txt} (note: visual image inference cannot substitute for lab confirmation)."
    )
    help_en = (
        "Consult a local RSK / Agricultural Officer immediately if symptoms are spreading rapidly across rows, affect bolls/stems/roots rather than leaves alone, or before choosing any chemical pesticide dosage."
    )
    return {"reasoning": reasoning_en, "when_to_seek_help": help_en}


def get_catalog_payload() -> dict:
    """Expose verified catalog entries and model-supported crop list for ViT & CNN parity."""
    _, meta_path = _get_model_paths()
    meta = _load_metadata(meta_path)
    catalog = _load_catalog()
    supported = get_supported_crops_summary(meta, catalog)
    idx_to_catalog = meta.get("idx_to_catalog_id") or {str(i): str(i) for i in range(38)}
    return {
        "num_classes": int(meta.get("num_classes", 38)),
        "idx_to_catalog_id": idx_to_catalog,
        "supported_crops": supported,
        "unsupported_indian_crops_note": (
            "Current PlantVillage weights (38 classes) cover 14 crops (including Tomato, Potato, Corn/Maize, "
            "Bell Pepper, Apple, Grape). Crops such as Cotton, Rice, Wheat, Groundnut, and Chilli Leaf Curl Virus "
            "are NOT in this trained label set."
        ),
        "entries": {str(i): catalog.get(str(i)) for i in range(38) if str(i) in catalog},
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
    cotton_ready = _load_cotton_assets() is not None
    supported_crops = get_supported_crops_summary(meta, _load_catalog())
    return {
        "model_ready": onnx_exists,
        "onnx_exists": onnx_exists,
        "onnx_path": os.path.relpath(onnx_path, REPO_ROOT).replace("\\", "/"),
        "metadata_path": os.path.relpath(meta_path, REPO_ROOT).replace("\\", "/"),
        "metadata_exists": meta_exists,
        "cnn_baseline_ready": cnn_baseline_ready,
        "cotton_model_ready": cotton_ready,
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
        "thresholds": {
            "ood_msp": float(meta.get("ood_msp_threshold", DEFAULT_OOD_MSP_THRESHOLD)),
            "low_confidence": float(meta.get("low_confidence_threshold", LOW_CONFIDENCE_THRESHOLD)),
            "ambiguity_margin": float(meta.get("ambiguity_margin_threshold", AMBIGUITY_MARGIN_THRESHOLD)),
            "high_confidence": float(meta.get("high_confidence_threshold", HIGH_CONFIDENCE_THRESHOLD)),
        },
        "supported_crops": supported_crops,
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


def _preprocess_pil(
    rgb_img: Image.Image,
    image_size: int,
    mean: list,
    std: list,
    resize_shortest_edge: Optional[int] = None,
) -> tuple:
    """Resize/crop EXIF-corrected RGB leaf image and return normalized NCHW float32 tensor + exact cropped RGB."""
    w, h = rgb_img.size
    if resize_shortest_edge and min(w, h) > 0 and resize_shortest_edge >= image_size:
        scale = float(resize_shortest_edge) / float(min(w, h))
        resized_edge = rgb_img.resize(
            (max(image_size, round(w * scale)), max(image_size, round(h * scale))),
            Image.Resampling.BICUBIC,
        )
        rw, rh = resized_edge.size
        left = max(0, (rw - image_size) // 2)
        top = max(0, (rh - image_size) // 2)
        analyzed_pil = resized_edge.crop((left, top, left + image_size, top + image_size))
    else:
        analyzed_pil = rgb_img.resize((image_size, image_size), Image.Resampling.BICUBIC)

    analyzed_rgb = np.asarray(analyzed_pil, dtype=np.uint8)
    arr = np.asarray(analyzed_pil, dtype=np.float32) / 255.0
    mean_arr = np.asarray(mean, dtype=np.float32).reshape(1, 1, 3)
    std_arr = np.asarray(std, dtype=np.float32).reshape(1, 1, 3)
    normed = (arr - mean_arr) / std_arr
    chw = np.transpose(normed, (2, 0, 1))
    batched = np.expand_dims(chw, axis=0).astype(np.float32)
    return batched, analyzed_rgb


def _preprocess_image(
    image_path: str,
    image_size: int,
    mean: list,
    std: list,
    resize_shortest_edge: Optional[int] = None,
) -> tuple:
    rgb_img, decode_err, _ = _open_clean_rgb(image_path)
    if rgb_img is None:
        raise ValueError((decode_err or {}).get("message", "Could not open image"))
    return _preprocess_pil(rgb_img, image_size, mean, std, resize_shortest_edge)


def _apply_jet_colormap(norm_map: np.ndarray) -> np.ndarray:
    """Map [0, 1] float values to JET RGB colors in NumPy."""
    x = np.clip(np.asarray(norm_map, dtype=np.float32), 0.0, 1.0)
    r = np.clip(1.5 - np.abs(4.0 * x - 3.0), 0.0, 1.0)
    g = np.clip(1.5 - np.abs(4.0 * x - 2.0), 0.0, 1.0)
    b = np.clip(1.5 - np.abs(4.0 * x - 1.0), 0.0, 1.0)
    return np.stack([r, g, b], axis=-1)


def _render_heatmap_overlay(norm_map: np.ndarray, target_rgb: np.ndarray) -> str:
    """Resize normalized map to exact target_rgb dimensions and blend as base64 PNG."""
    h, w = target_rgb.shape[:2]
    map_uint8 = np.clip(np.asarray(norm_map, dtype=np.float32) * 255.0, 0, 255).astype(np.uint8)
    resized_pil = Image.fromarray(map_uint8, mode="L").resize((w, h), Image.Resampling.BICUBIC)
    resized_norm = np.asarray(resized_pil, dtype=np.float32) / 255.0
    colored_rgb = _apply_jet_colormap(resized_norm) * 255.0

    blended = 0.56 * target_rgb.astype(np.float32) + 0.44 * colored_rgb.astype(np.float32)
    return _encode_rgb_png_data_url(blended)


def _build_attention_overlay(attentions: Optional[np.ndarray], target_rgb: np.ndarray) -> Optional[str]:
    """Convert transformer self-attention tensor (3D/4D token map) into a spatially aligned overlay."""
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

    return _render_heatmap_overlay(norm_map, target_rgb)


def _compute_unified_44_probs(feat_norm: np.ndarray, base_logits: np.ndarray, cotton_assets: dict) -> tuple:
    """Evaluate unified 44-class head over normalized 768-d embedding + softly scaled 38-class PV logits."""
    scale = float(cotton_assets["meta"].get("pv_logit_scale", 0.05))
    centered = base_logits - np.mean(base_logits)
    scaled_l = np.tanh(centered * scale).astype(np.float32)
    aug = np.concatenate([feat_norm, scaled_l], axis=-1).astype(np.float32)
    logits_44 = (aug @ cotton_assets["unified_W"] + cotton_assets["unified_b"]) / max(cotton_assets["unified_T"], 0.05)
    return _softmax(logits_44), logits_44


def _build_occlusion_overlay(
    session,
    input_name: str,
    input_tensor: np.ndarray,
    analyzed_rgb: np.ndarray,
    target_idx: int,
    base_prob: float,
    grid: int = 6,
    cotton_assets: Optional[dict] = None,
    unified_target_idx: Optional[int] = None,
) -> Optional[str]:
    """Compute a batched, spatially aligned 6x6 patch-occlusion sensitivity map on the exact 224x224 input."""
    try:
        _, _, h_in, w_in = input_tensor.shape
        step_h = max(1, h_in // grid)
        step_w = max(1, w_in // grid)
        patches = []
        coords = []
        for gy in range(grid):
            for gx in range(grid):
                patched = input_tensor[0].copy()
                y0, y1 = gy * step_h, (h_in if gy == grid - 1 else (gy + 1) * step_h)
                x0, x1 = gx * step_w, (w_in if gx == grid - 1 else (gx + 1) * step_w)
                patched[:, y0:y1, x0:x1] = 0.0
                patches.append(patched)
                coords.append((gy, gx))

        batch_arr = np.stack(patches, axis=0).astype(np.float32)
        run_outs = session.run(None, {input_name: batch_arr})
        logits_batch = np.asarray(run_outs[0])
        if logits_batch.ndim == 1 or logits_batch.shape[0] != len(patches):
            # Fallback for fixed batch-1 mock sessions in tests
            rows_l, rows_f = [], []
            for p in patches:
                o = session.run(None, {input_name: np.expand_dims(p, axis=0)})
                rows_l.append(np.asarray(o[0]).squeeze().reshape(-1))
                if len(o) > 1:
                    rows_f.append(np.asarray(o[1]).squeeze().reshape(-1))
            logits_batch = np.stack(rows_l, axis=0)
            feats_batch = np.stack(rows_f, axis=0) if rows_f else None
        else:
            feats_batch = np.asarray(run_outs[1]) if len(run_outs) > 1 else None

        sens = np.zeros((grid, grid), dtype=np.float32)
        if unified_target_idx is not None and cotton_assets is not None and cotton_assets.get("unified_W") is not None and feats_batch is not None and feats_batch.shape[-1] == 768:
            fn = feats_batch / (np.linalg.norm(feats_batch, axis=1, keepdims=True) + 1e-12)
            scale = float(cotton_assets["meta"].get("pv_logit_scale", 0.05))
            centered_b = logits_batch - np.mean(logits_batch, axis=1, keepdims=True)
            aug_b = np.concatenate([fn, np.tanh(centered_b * scale).astype(np.float32)], axis=1)
            u_logits_b = (aug_b @ cotton_assets["unified_W"] + cotton_assets["unified_b"]) / max(cotton_assets["unified_T"], 0.05)
            for idx, (gy, gx) in enumerate(coords):
                p_occ = float(_softmax(u_logits_b[idx].reshape(-1))[unified_target_idx])
                sens[gy, gx] = max(0.0, base_prob - p_occ)
        elif cotton_assets is not None and feats_batch is not None and feats_batch.shape[-1] == 768:
            fn = feats_batch / (np.linalg.norm(feats_batch, axis=1, keepdims=True) + 1e-12)
            c_logits_b = (fn @ cotton_assets["cotton_W"] + cotton_assets["cotton_b"]) / max(cotton_assets["cotton_T"], 0.05)
            for idx, (gy, gx) in enumerate(coords):
                p_occ = float(_softmax(c_logits_b[idx].reshape(-1))[target_idx])
                sens[gy, gx] = max(0.0, base_prob - p_occ)
        else:
            for idx, (gy, gx) in enumerate(coords):
                p_occluded = float(_softmax(logits_batch[idx].reshape(-1))[target_idx])
                sens[gy, gx] = max(0.0, base_prob - p_occluded)

        max_s = float(sens.max())
        min_s = float(sens.min())
        norm_map = (sens - min_s) / (max_s - min_s) if (max_s - min_s) > 1e-8 else np.zeros_like(sens)
        return _render_heatmap_overlay(norm_map, analyzed_rgb)
    except Exception as exc:
        logger.debug("Occlusion overlay skipped: %s", exc)
        return None


def _is_crop_compatible(registered_crop: str, predicted_crop: str) -> bool:
    reg = (registered_crop or "").strip().lower()
    pred = (predicted_crop or "").strip().lower()
    if not reg or reg in ("other", "auto"):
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
        ("bell pepper", "pepper"),
        ("bell_pepper", "pepper"),
        ("pepper,_bell", "pepper"),
        ("pepper_bell", "pepper"),
        ("capsicum", "pepper"),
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


def _is_unsupported_explicit_crop(registered_crop: str, supported_crops: List[dict]) -> bool:
    reg = (registered_crop or "").strip().lower()
    if not reg or reg in ("other", "auto"):
        return False
    supported_names = {c["crop"].lower() for c in supported_crops}
    if any(name in reg or name.split("_")[0] in reg for name in supported_names):
        return False
    if "maize" in reg and "corn" in supported_names:
        return False
    if ("bell pepper" in reg or "bell_pepper" in reg or "capsicum" in reg) and "pepper_bell" in supported_names:
        return False
    return True


def _run_cotton_branch(
    session,
    input_name: str,
    input_tensor: np.ndarray,
    analyzed_rgb: np.ndarray,
    analyzed_image_url: str,
    quality_info: dict,
    supported_crops: List[dict],
    cotton_assets: dict,
    feat_norm: np.ndarray,
    registered_crop: str,
    is_te: bool,
    force_cotton_requested: bool,
    p_cotton: float,
    pv_cos: float,
    unified_probs_44: Optional[np.ndarray] = None,
    leaf_cos: Optional[float] = None,
) -> dict:
    lang_key = "te" if is_te else "en"
    c_meta = cotton_assets["meta"]
    c_cat = cotton_assets["catalog"]

    cotton_cos_vec = feat_norm @ cotton_assets["cotton_centroids"].T
    max_cotton_cos = float(np.max(cotton_cos_vec))
    if unified_probs_44 is not None:
        c_probs_raw = np.asarray(unified_probs_44[38:], dtype=np.float64)
        c_probs_norm = c_probs_raw / max(float(np.sum(c_probs_raw)), 1e-12)
        c_probs = c_probs_norm if force_cotton_requested else c_probs_raw
    else:
        c_logits = (feat_norm @ cotton_assets["cotton_W"] + cotton_assets["cotton_b"]) / max(cotton_assets["cotton_T"], 0.05)
        c_probs = _softmax(c_logits)
    c_top = np.argsort(c_probs)[::-1][:3]
    best_c_idx = int(c_top[0])
    best_c_prob = float(c_probs[best_c_idx])
    second_c_prob = float(c_probs[int(c_top[1])]) if len(c_top) > 1 else 0.0
    c_margin = best_c_prob - second_c_prob
    c_entropy = float(-np.sum(c_probs * np.log(np.clip(c_probs, 1e-12, 1.0))) / math.log(max(len(c_probs), 2)))

    cotton_min_cos = float(c_meta.get("cotton_min_cos_threshold", 0.7229))
    low_thr = float(c_meta.get("cotton_low_conf_threshold", 0.50))
    margin_thr = float(c_meta.get("cotton_margin_threshold", 0.12))
    high_thr = float(c_meta.get("cotton_high_conf_threshold", 0.78))

    top_preds = []
    for idx in c_top:
        item = c_cat.get(str(int(idx)), {})
        top_preds.append(
            {
                "class_idx": int(idx),
                "catalog_id": f"cotton_{int(idx)}",
                "crop": item.get("crop", {}).get(lang_key, "Cotton"),
                "crop_en": "Cotton",
                "disease": item.get("disease", {}).get(lang_key, str(idx)),
                "probability": round(float(c_probs[int(idx)]), 4),
                "confidence": round(float(c_probs[int(idx)]), 4),
            }
        )

    confidence_metrics = {
        "softmax_probability": round(best_c_prob, 4),
        "margin": round(c_margin, 4),
        "normalized_entropy": round(c_entropy, 4),
        "domain_cotton_prob": round(p_cotton, 4),
        "cotton_cosine_similarity": round(max_cotton_cos, 4),
        "leaf_cosine_similarity": round(float(leaf_cos if leaf_cos is not None else max_cotton_cos), 4),
        "calibrated": bool("conformal_prob_threshold" in c_meta),
        "thresholds": {
            "cotton_min_cosine": cotton_min_cos,
            "low_confidence": low_thr,
            "ambiguity_margin": margin_thr,
            "high_confidence": high_thr,
        },
        "note": (
            "Raw softmax / temperature-scaled model score over Cotton classes (not conformal calibrated)."
            if not is_te else
            "పత్తి వ్యాధుల మోడల్ సాఫ్ట్‌మ్యాక్స్ స్కోరు (కన్ఫార్మల్ కాలిబ్రేషన్ కాదు)."
        ),
    }

    is_ood_cotton = max_cotton_cos < cotton_min_cos
    is_low = best_c_prob < 0.45
    # Show best-supported diagnosis with qualification ('moderate') when in-domain >= 0.45 unless nearly tied (< 0.50 & < 0.08 margin)
    is_deadlocked = best_c_prob < low_thr and c_margin < 0.08
    reg_low = (registered_crop or "").strip().lower()
    crop_mismatch = bool(reg_low and "cotton" not in reg_low and reg_low not in ("auto", "other"))

    if is_ood_cotton or is_low or is_deadlocked or crop_mismatch:
        reasons = []
        if crop_mismatch:
            reasons.append(
                f"Detected Cotton leaf pattern, which does not match your selected crop '{registered_crop}'."
                if not is_te else
                f"చిత్రం పత్తి ఆకుగా గుర్తించబడింది, కానీ మీరు ఎంచుకున్న పంట '{registered_crop}'."
            )
        if is_ood_cotton:
            reasons.append(
                f"Image does not resemble a single validated Cotton leaf (feature similarity {max_cotton_cos:.2f} < {cotton_min_cos:.2f}; may be a cotton boll, stem, background, or another crop). Upload a clear close-up of a single Cotton leaf."
                if not is_te else
                f"చిత్రం పత్తి ఆకుతో సరిపోలలేదు (సారూప్యత {max_cotton_cos:.2f} < {cotton_min_cos:.2f}; ఇది పత్తి కాయ, కాండం లేదా వేరే పంట కావచ్చు). దయచేసి ఒకే పత్తి ఆకు ఫోటోను అప్‌లోడ్ చేయండి."
            )
        elif is_low:
            reasons.append(
                f"Cotton disease score ({best_c_prob*100:.1f}%) is below the reliable minimum (45%)."
                if not is_te else
                f"పత్తి వ్యాధి సంభావ్యత ({best_c_prob*100:.1f}%) కనీస పరిమితి (45%) కంటే తక్కువ."
            )
        if is_deadlocked and len(top_preds) >= 2:
            reasons.append(
                f"Top Cotton candidates are too close ({top_preds[0]['disease']} vs {top_preds[1]['disease']})."
                if not is_te else
                f"మొదటి రెండు పత్తి వ్యాధి అంచనాలు చాలా దగ్గరగా ఉన్నాయి."
            )
        consult_suffix = (
            " దయచేసి సమీప వ్యవసాయ అధికారిని (RSK) సంప్రదించండి."
            if is_te else
            " Please consult an agricultural officer (RSK)."
        )
        return {
            "model_ready": True,
            "model_used": c_meta.get("architecture", "DINOv2-Small Cotton Head"),
            "diagnosis_state": "ood_rejected" if is_ood_cotton else "uncertain",
            "crop_name": None,
            "disease_label": None,
            "confidence": best_c_prob,
            "confidence_metrics": confidence_metrics,
            "image_quality": quality_info,
            "supported_crops": supported_crops,
            "prediction_set": [],
            "prediction_set_size": 0,
            "ood_rejected": is_ood_cotton,
            "crop_mismatch": crop_mismatch,
            "consult_officer": True,
            "diagnosis_message": (" ".join(reasons) + consult_suffix).strip(),
            "uncertainty_reasons": reasons,
            **_build_diagnosis_reasoning(None, top_preds, best_c_prob, c_margin, is_te, is_uncertain=True),
            "symptoms": "—", "causes": "—", "favorable_conditions": "—", "immediate_actions": "—",
            "treatment": "—", "organic_solution": "—", "chemical_solution": "—", "preventive_measures": "—",
            "advisory_text": (
                "No chemical or biological treatment is recommended when identification is uncertain. Please consult your local RSK Agricultural Officer."
                if not is_te else
                "నిర్ధారణ ఖచ్చితంగా లేనందున మందుల సిఫార్సు ఇవ్వబడలేదు. దయచేసి సమీప RSK అధికారిని సంప్రదించండి."
            ),
            "attention_map_url": None,
            "analyzed_image_url": analyzed_image_url,
            "attention_map_available": False,
            "explanation_method": "suppressed_ood" if is_ood_cotton else "suppressed_uncertain",
            "explanation_note": (
                "Sensitivity overlay is hidden when identification is uncertain or out-of-distribution."
                if not is_te else
                "అనిశ్చిత లేదా OOD చిత్రానికి హీట్‌మ్యాప్ చూపబడదు."
            ),
            "top_predictions": top_preds,
        }

    entry = c_cat[str(best_c_idx)]
    sens_url = _build_occlusion_overlay(
        session,
        input_name,
        input_tensor,
        analyzed_rgb,
        best_c_idx,
        best_c_prob,
        grid=6,
        cotton_assets=cotton_assets,
        unified_target_idx=(38 + best_c_idx) if unified_probs_44 is not None else None,
    )
    diag_state = "high" if (best_c_prob >= high_thr and c_margin >= margin_thr) else "moderate"
    diag_msg = (
        (
            "మధ్యస్థ నమ్మకం మాత్రమే — రసాయన మందులు వాడే ముందు RSK అధికారి నిర్ధారణ తీసుకోండి."
            if is_te else
            "Moderate confidence match only — confirm symptoms closely or verify with your local RSK officer."
        )
        if diag_state == "moderate" else ""
    )
    return {
        "model_ready": True,
        "model_used": c_meta.get("architecture", "DINOv2-Small Cotton Head"),
        "diagnosis_state": diag_state,
        "crop_name": entry["crop"][lang_key],
        "disease_label": entry["disease"][lang_key],
        "is_healthy": bool(entry.get("is_healthy", False)),
        "severity": entry.get("severity", {}).get(lang_key, ""),
        "confidence": best_c_prob,
        "confidence_metrics": confidence_metrics,
        "image_quality": quality_info,
        "supported_crops": supported_crops,
        "prediction_set": [],
        "prediction_set_size": 0,
        "ood_rejected": False,
        "crop_mismatch": False,
        "consult_officer": diag_state == "moderate",
        "diagnosis_message": diag_msg,
        "uncertainty_reasons": [diag_msg] if diag_msg else [],
        **_build_diagnosis_reasoning(entry, top_preds, best_c_prob, c_margin, is_te, is_uncertain=False),
        "symptoms": entry["symptoms"][lang_key],
        "causes": entry["causes"][lang_key],
        "favorable_conditions": (entry.get("favorable_conditions") or {}).get(lang_key, "—"),
        "immediate_actions": (entry.get("immediate_actions") or {}).get(lang_key, "—"),
        "treatment": entry["treatment"][lang_key],
        "organic_solution": entry["organic_solution"][lang_key],
        "chemical_solution": entry["chemical_solution"][lang_key],
        "preventive_measures": entry["preventive_measures"][lang_key],
        "advisory_text": entry["advisory_text"][lang_key],
        "treatment_source": entry.get("treatment_source", "Cotton Leaf Disease (Project-AgML)"),
        "attention_map_url": sens_url,
        "analyzed_image_url": analyzed_image_url,
        "attention_map_available": bool(sens_url),
        "explanation_method": "patch_occlusion_sensitivity" if sens_url else "none",
        "explanation_note": (
            "6x6 patch occlusion sensitivity map over the 224x224 Cotton crop showing regions affecting Cotton disease score (explanatory aid only)."
            if not is_te else
            "పత్తి వ్యాధి స్కోరుపై ఎక్కువ ప్రభావం చూపిన 224x224 ఆకు భాగాలను చూపే 6x6 ప్యాచ్ సెన్సిటివిటీ మ్యాప్ (సహాయక దృశ్యం మాత్రమే)."
        ),
        "top_predictions": top_preds,
    }


def diagnose_leaf_vit(
    image_path: str,
    lang: str = "en",
    registered_crop: str = "",
    original_filename: str = "",
    query_text: str = "",
) -> dict:
    """Run ONNX ViT diagnosis with EXIF/alpha preprocessing, OOD + margin checks, and aligned sensitivity map."""
    is_te = lang == "te"
    lang_key = "te" if is_te else "en"
    onnx_path, meta_path = _get_model_paths()
    meta = _load_metadata(meta_path)
    catalog = _load_catalog()
    supported_crops = get_supported_crops_summary(meta, catalog)

    if not os.path.exists(onnx_path):
        msg_en = (
            "ViT ONNX model file (models/vit_plant_disease.onnx) is not available yet. "
            "Run 'python train_vit.py' (or the Colab notebook) to fine-tune and export the ViT model, "
            "or switch to the CNN Baseline toggle."
        )
        msg_te = (
            "ViT ONNX మోడల్ ఫైల్ (models/vit_plant_disease.onnx) ఇంకా అందుబాటులో లేదు. "
            "మోడల్‌ను ఎగుమతి చేయడానికి 'python train_vit.py' నడపండి, లేదా CNN బేస్‌లైన్ ఎంపికకు మారండి."
        )
        return {
            "model_ready": False,
            "model_used": "ViT (ONNX)",
            "diagnosis_state": "model_unavailable",
            "crop_name": None,
            "disease_label": None,
            "confidence": None,
            "confidence_metrics": None,
            "image_quality": None,
            "supported_crops": supported_crops,
            "top_predictions": [],
            "prediction_set": [],
            "prediction_set_size": 0,
            "ood_rejected": False,
            "consult_officer": True,
            "diagnosis_message": msg_te if is_te else msg_en,
            "uncertainty_reasons": [msg_te if is_te else msg_en],
            "symptoms": "—",
            "causes": "—",
            "favorable_conditions": "—",
            "immediate_actions": "—",
            "treatment": "—",
            "organic_solution": "—",
            "chemical_solution": "—",
            "preventive_measures": "—",
            "advisory_text": msg_te if is_te else msg_en,
            "attention_map_url": None,
            "analyzed_image_url": None,
            "attention_map_available": False,
            "explanation_method": "none",
            "explanation_note": "",
        }

    rgb_img, decode_err, base_info = _open_clean_rgb(image_path)
    if decode_err:
        return {
            "model_ready": True,
            "model_used": meta.get("architecture", "ViT (ONNX)"),
            "diagnosis_state": "invalid",
            "error_code": decode_err.get("error_code", "INVALID_IMAGE"),
            "crop_name": None,
            "disease_label": None,
            "confidence": None,
            "confidence_metrics": None,
            "image_quality": base_info,
            "supported_crops": supported_crops,
            "top_predictions": [],
            "prediction_set": [],
            "prediction_set_size": 0,
            "ood_rejected": True,
            "consult_officer": True,
            "diagnosis_message": decode_err.get("message_te" if is_te else "message"),
            "uncertainty_reasons": [decode_err.get("message_te" if is_te else "message")],
            "symptoms": "—",
            "causes": "—",
            "favorable_conditions": "—",
            "immediate_actions": "—",
            "treatment": "—",
            "organic_solution": "—",
            "chemical_solution": "—",
            "preventive_measures": "—",
            "advisory_text": decode_err.get("message_te" if is_te else "message"),
            "attention_map_url": None,
            "analyzed_image_url": None,
            "attention_map_available": False,
            "explanation_method": "none",
            "explanation_note": "",
        }

    quality_err, quality_info = _assess_image_quality(rgb_img, base_info)
    if quality_err:
        msg = quality_err.get("message_te" if is_te else "message")
        return {
            "model_ready": True,
            "model_used": meta.get("architecture", "ViT (ONNX)"),
            "diagnosis_state": "invalid",
            "error_code": quality_err.get("error_code", "QUALITY_REJECTED"),
            "crop_name": None,
            "disease_label": None,
            "confidence": None,
            "confidence_metrics": None,
            "image_quality": quality_info,
            "supported_crops": supported_crops,
            "top_predictions": [],
            "prediction_set": [],
            "prediction_set_size": 0,
            "ood_rejected": True,
            "consult_officer": True,
            "diagnosis_message": msg,
            "uncertainty_reasons": [msg],
            "symptoms": "—",
            "causes": "—",
            "favorable_conditions": "—",
            "immediate_actions": "—",
            "treatment": "—",
            "organic_solution": "—",
            "chemical_solution": "—",
            "preventive_measures": "—",
            "advisory_text": msg,
            "attention_map_url": None,
            "analyzed_image_url": None,
            "attention_map_available": False,
            "explanation_method": "none",
            "explanation_note": "",
        }

    image_size = int(meta.get("image_size", 224))
    mean = meta.get("mean", [0.485, 0.456, 0.406])
    std = meta.get("std", [0.229, 0.224, 0.225])
    arch_label = meta.get("architecture", "ViT (DeiT-Tiny ONNX)")
    shortest_edge = meta.get("resize_shortest_edge")

    session = _get_session(onnx_path)
    input_name = session.get_inputs()[0].name
    input_tensor, analyzed_rgb = _preprocess_pil(
        rgb_img,
        image_size,
        mean,
        std,
        resize_shortest_edge=int(shortest_edge) if shortest_edge else None,
    )
    analyzed_image_url = _encode_rgb_png_data_url(analyzed_rgb)

    if _is_unsupported_explicit_crop(registered_crop, supported_crops):
        sup_list = ", ".join(c["crop_te"] if is_te else c["crop"] for c in supported_crops)
        msg_en = (
            f"Crop '{registered_crop}' is not supported by the current trained models. "
            f"Supported crops are: {sup_list}. Never forcing an unrelated disease prediction — please consult an agricultural officer (RSK)."
        )
        msg_te = (
            f"'{registered_crop}' పంటకు ప్రస్తుత శిక్షణ పొందిన మోడళ్లలో మద్దతు లేదు. "
            f"మద్దతు ఉన్న పంటలు: {sup_list}. తప్పు అంచనాలు ఇవ్వకుండా నిలిపివేయబడింది — దయచేసి RSK అధికారిని సంప్రదించండి."
        )
        return {
            "model_ready": True,
            "model_used": arch_label,
            "diagnosis_state": "unsupported_crop",
            "crop_name": None,
            "disease_label": None,
            "confidence": None,
            "confidence_metrics": None,
            "image_quality": quality_info,
            "supported_crops": supported_crops,
            "top_predictions": [],
            "prediction_set": [],
            "prediction_set_size": 0,
            "ood_rejected": True,
            "crop_mismatch": True,
            "consult_officer": True,
            "diagnosis_message": msg_te if is_te else msg_en,
            "uncertainty_reasons": [msg_te if is_te else msg_en],
            "symptoms": "—", "causes": "—", "favorable_conditions": "—", "immediate_actions": "—",
            "treatment": "—", "organic_solution": "—", "chemical_solution": "—", "preventive_measures": "—",
            "advisory_text": msg_te if is_te else msg_en,
            "attention_map_url": None,
            "analyzed_image_url": analyzed_image_url,
            "attention_map_available": False,
            "explanation_method": "suppressed_unsupported",
            "explanation_note": "",
        }

    outputs = session.run(None, {input_name: input_tensor})

    logits = np.asarray(outputs[0]).squeeze()
    if logits.ndim != 1:
        logits = logits.reshape(-1)
    probs = _softmax(logits)
    energy_score = _energy_score(logits)

    # Check Unified 44-class Field+Lab model or fallback Cotton router when default ONNX emitted 768-d features
    feat_vec = np.asarray(outputs[1]).squeeze() if len(outputs) > 1 else None
    cotton_assets = _load_cotton_assets() if os.path.abspath(onnx_path) == os.path.abspath(DEFAULT_ONNX_PATH) else None
    pv_feature_ood = False
    pv_cos_val = None
    leaf_cos_val = None
    unified_mode = False
    unified_target_idx = None
    if (
        cotton_assets is not None
        and feat_vec is not None
        and feat_vec.ndim == 1
        and feat_vec.shape[0] == 768
        and float(np.linalg.norm(feat_vec)) > 1e-6
    ):
        feat_norm = (feat_vec / float(np.linalg.norm(feat_vec))).astype(np.float32)
        c_meta = cotton_assets["meta"]
        force_cotton = "cotton" in (registered_crop or "").strip().lower()

        if cotton_assets.get("unified_W") is not None:
            unified_mode = True
            probs_44, logits_44 = _compute_unified_44_probs(feat_norm, logits, cotton_assets)
            leaf_cos_val = float(np.max(feat_norm @ cotton_assets["all_leaf_prototypes"].T))
            pv_cos_val = float(np.max(feat_norm @ cotton_assets["pv_and_field_prototypes"].T))
            best_44_idx = int(np.argmax(probs_44))
            p_cotton_sum = float(np.sum(probs_44[38:]))

            if force_cotton or best_44_idx >= 38:
                return _run_cotton_branch(
                    session=session,
                    input_name=input_name,
                    input_tensor=input_tensor,
                    analyzed_rgb=analyzed_rgb,
                    analyzed_image_url=analyzed_image_url,
                    quality_info=quality_info,
                    supported_crops=supported_crops,
                    cotton_assets=cotton_assets,
                    feat_norm=feat_norm,
                    registered_crop=registered_crop,
                    is_te=is_te,
                    force_cotton_requested=force_cotton,
                    p_cotton=p_cotton_sum,
                    pv_cos=pv_cos_val,
                    unified_probs_44=probs_44,
                    leaf_cos=leaf_cos_val,
                )

            # Use calibrated 44-class slice for PlantVillage/PlantDoc field robustness
            probs_38 = np.asarray(probs_44[:38], dtype=np.float64)
            probs = probs_38 / max(float(np.sum(probs_38)), 1e-12)
            logits = np.asarray(logits_44[:38], dtype=np.float32)
            energy_score = _energy_score(logits)
            leaf_min_cos = float(c_meta.get("leaf_min_cos_threshold", 0.5142))
            pv_min_cos = float(c_meta.get("pv_min_cos_threshold", 0.4956))
            if leaf_cos_val < leaf_min_cos and pv_cos_val < pv_min_cos:
                pv_feature_ood = True
        else:
            z_dom = float(feat_norm @ cotton_assets["domain_w"] + cotton_assets["domain_b"])
            p_cotton = 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, z_dom))))
            pv_cos_val = float(np.max(feat_norm @ cotton_assets["pv_prototypes"].T))
            domain_thr = float(c_meta.get("domain_prob_threshold", 0.50))
            pv_min_cos = float(c_meta.get("pv_min_cos_threshold", 0.6792))
            if force_cotton or p_cotton >= domain_thr:
                return _run_cotton_branch(
                    session=session,
                    input_name=input_name,
                    input_tensor=input_tensor,
                    analyzed_rgb=analyzed_rgb,
                    analyzed_image_url=analyzed_image_url,
                    quality_info=quality_info,
                    supported_crops=supported_crops,
                    cotton_assets=cotton_assets,
                    feat_norm=feat_norm,
                    registered_crop=registered_crop,
                    is_te=is_te,
                    force_cotton_requested=force_cotton,
                    p_cotton=p_cotton,
                    pv_cos=pv_cos_val,
                )
            if pv_cos_val < pv_min_cos:
                pv_feature_ood = True

    num_cls = max(len(probs), 2)
    norm_entropy = float(-np.sum(probs * np.log(np.clip(probs, 1e-12, 1.0))) / math.log(num_cls))

    attentions = outputs[1] if len(outputs) > 1 else None
    top_indices = np.argsort(probs)[::-1][:3]
    best_idx = int(top_indices[0])
    best_prob = float(probs[best_idx])
    second_prob = float(probs[int(top_indices[1])]) if len(top_indices) > 1 else 0.0
    margin = best_prob - second_prob

    idx_to_catalog = meta.get("idx_to_catalog_id")
    raw_mapped = idx_to_catalog.get(str(best_idx)) if isinstance(idx_to_catalog, dict) else str(best_idx)
    catalog_key = str(raw_mapped) if raw_mapped is not None else ""
    entry = catalog.get(catalog_key) if catalog_key else None

    invalid_indices = {int(x) for x in (meta.get("invalid_class_indices") or [])}
    is_invalid_cls = best_idx in invalid_indices or (
        isinstance(idx_to_catalog, dict) and str(best_idx) in idx_to_catalog and raw_mapped is None
    )

    conformal_prob_thr = meta.get("conformal_prob_threshold")
    prediction_set = build_conformal_prediction_set(probs, conformal_prob_thr, catalog, idx_to_catalog, is_te)

    ood_msp_thr = float((cotton_assets["meta"].get("ood_msp_threshold") if unified_mode and cotton_assets else None) or meta.get("ood_msp_threshold", DEFAULT_OOD_MSP_THRESHOLD))
    low_conf_thr = float((cotton_assets["meta"].get("low_confidence_threshold") if unified_mode and cotton_assets else None) or meta.get("low_confidence_threshold", LOW_CONFIDENCE_THRESHOLD))
    margin_thr = float((cotton_assets["meta"].get("ambiguity_margin_threshold") if unified_mode and cotton_assets else None) or meta.get("ambiguity_margin_threshold", AMBIGUITY_MARGIN_THRESHOLD))
    high_conf_thr = float((cotton_assets["meta"].get("high_confidence_threshold") if unified_mode and cotton_assets else None) or meta.get("high_confidence_threshold", HIGH_CONFIDENCE_THRESHOLD))
    ood_energy_thr = meta.get("ood_energy_threshold")

    ood_rejected = bool(is_invalid_cls or pv_feature_ood)
    if best_prob < ood_msp_thr:
        ood_rejected = True
    if ood_energy_thr is not None and energy_score > float(ood_energy_thr):
        ood_rejected = True

    top_predictions = []
    for idx in top_indices:
        raw_k = idx_to_catalog.get(str(int(idx))) if isinstance(idx_to_catalog, dict) and str(int(idx)) in idx_to_catalog else str(int(idx))
        if raw_k is None:
            continue
        k = str(raw_k)
        c_item = catalog.get(k, {})
        top_predictions.append(
            {
                "class_idx": int(idx),
                "catalog_id": k,
                "crop": c_item.get("crop", {}).get(lang_key, "Unknown"),
                "crop_en": c_item.get("crop", {}).get("en", "Unknown"),
                "disease": c_item.get("disease", {}).get(lang_key, f"Class {int(idx)}"),
                "probability": round(float(probs[int(idx)]), 4),
                "confidence": round(float(probs[int(idx)]), 4),
            }
        )

    confidence_metrics = {
        "softmax_probability": round(best_prob, 4),
        "margin": round(margin, 4),
        "normalized_entropy": round(norm_entropy, 4),
        "energy_score": round(energy_score, 4),
        "calibrated": bool(conformal_prob_thr is not None),
        "thresholds": {
            "ood_msp": ood_msp_thr,
            "low_confidence": low_conf_thr,
            "ambiguity_margin": margin_thr,
            "high_confidence": high_conf_thr,
        },
        "note": (
            "Softmax probability is a relative model score, not a calibrated real-world diagnostic guarantee."
            if not is_te else
            "సాఫ్ట్‌మ్యాక్స్ సంభావ్యత మోడల్ స్కోరు మాత్రమే — ఇది ఖచ్చితమైన నిజ జీవిత హామీ కాదు."
        ),
    }

    analyzed_image_url = _encode_rgb_png_data_url(analyzed_rgb)

    if is_invalid_cls or not entry:
        msg_en = (
            "Not sure — image could not be matched to any supported PlantVillage crop leaf class. "
            "Please check if the crop is among the 14 supported crops or consult an agricultural officer (RSK)."
        )
        msg_te = (
            "నమ్మకంగా గుర్తించలేకపోయాము — చిత్రం మద్దతు ఉన్న 14 PlantVillage పంట తరగతులలో దేనికీ సరిపోలలేదు. "
            "దయచేసి సమీప వ్యవసాయ అధికారిని (RSK) సంప్రదించండి."
        )
        return {
            "model_ready": True,
            "model_used": arch_label,
            "diagnosis_state": "ood_rejected" if is_invalid_cls else "uncertain",
            "crop_name": None,
            "disease_label": None,
            "confidence": best_prob,
            "confidence_metrics": confidence_metrics,
            "image_quality": quality_info,
            "supported_crops": supported_crops,
            "energy_score": round(energy_score, 4),
            "prediction_set": prediction_set,
            "prediction_set_size": len(prediction_set),
            "target_coverage": meta.get("target_coverage"),
            "ood_rejected": True,
            "consult_officer": True,
            "diagnosis_message": msg_te if is_te else msg_en,
            "uncertainty_reasons": [msg_te if is_te else msg_en],
            "symptoms": "—",
            "causes": "—",
            "favorable_conditions": "—",
            "immediate_actions": "—",
            "treatment": "—",
            "organic_solution": "—",
            "chemical_solution": "—",
            "preventive_measures": "—",
            "advisory_text": msg_te if is_te else msg_en,
            "attention_map_url": None,
            "analyzed_image_url": analyzed_image_url,
            "attention_map_available": False,
            "explanation_method": "suppressed_ood",
            "explanation_note": (
                "Visual attribution overlay is suppressed because this image was rejected as out-of-distribution."
                if not is_te else
                "ఈ చిత్రం OOD గా తిరస్కరించబడినందున విజువల్ మ్యాప్ చూపబడలేదు."
            ),
            "top_predictions": top_predictions,
        }

    predicted_crop_en = entry["crop"]["en"]
    crop_match = _is_crop_compatible(registered_crop, predicted_crop_en)
    # In unified field+lab mode, show plausible leaf diagnoses (>= 0.45 and in-domain) with qualification unless nearly deadlocked
    is_low_conf = (best_prob < 0.45) if unified_mode else (best_prob < low_conf_thr)
    is_ambiguous = ((best_prob < low_conf_thr) and (margin < 0.08)) if unified_mode else ((margin < margin_thr) and (best_prob < high_conf_thr))

    uncertainty_reasons: List[str] = []
    if ood_rejected:
        if pv_feature_ood and best_prob >= ood_msp_thr:
            pv_min = float((cotton_assets or {}).get("meta", {}).get("leaf_min_cos_threshold", 0.51))
            pv_sim = float(leaf_cos_val if leaf_cos_val is not None else (pv_cos_val or 0.0))
            uncertainty_reasons.append(
                f"Image feature similarity ({pv_sim:.2f}) is below validated leaf clusters ({pv_min:.2f}), suggesting an unfamiliar crop, non-leaf part (e.g., cotton boll/stem), or unsupported pattern."
                if not is_te else
                f"చిత్రం ఫీచర్ సారూప్యత ({pv_sim:.2f}) శిక్షణ ఆకు సమూహాల పరిమితి ({pv_min:.2f}) కంటే తక్కువగా ఉంది — ఇది తెలియని పంట లేదా ఆకు కాని భాగం కావచ్చు."
            )
        else:
            uncertainty_reasons.append(
                f"Peak probability ({best_prob*100:.1f}%) is below the out-of-distribution cutoff ({ood_msp_thr*100:.0f}%), suggesting an unfamiliar crop/plant part (e.g. Rice, Chilli, or non-leaf object)."
                if not is_te else
                f"గరిష్ట సంభావ్యత ({best_prob*100:.1f}%) OOD పరిమితి ({ood_msp_thr*100:.0f}%) కంటే తక్కువగా ఉంది — ఇది శిక్షణ పొందిన పంట లేదా ఆకు నమూనా కాకపోవచ్చు."
            )
    elif is_low_conf:
        uncertainty_reasons.append(
            f"Model probability ({best_prob*100:.1f}%) is below the diagnostic threshold ({low_conf_thr*100:.0f}%)."
            if not is_te else
            f"మోడల్ సంభావ్యత ({best_prob*100:.1f}%) కనీస నిర్ధారణ పరిమితి ({low_conf_thr*100:.0f}%) కంటే తక్కువగా ఉంది."
        )
    if is_ambiguous and top_predictions and len(top_predictions) >= 2:
        uncertainty_reasons.append(
            f"Top candidates are too close ({top_predictions[0]['disease']} vs {top_predictions[1]['disease']}, margin {margin*100:.1f}% < {margin_thr*100:.0f}%)."
            if not is_te else
            f"మొదటి రెండు అంచనాలు చాలా దగ్గరగా ఉన్నాయి (వ్యత్యాసం {margin*100:.1f}% < {margin_thr*100:.0f}%)."
        )
    if not crop_match and registered_crop:
        uncertainty_reasons.append(
            f"Model predicted {predicted_crop_en}, which does not match your selected/registered crop '{registered_crop}'. Note: PlantVillage Bell Pepper classes do NOT cover Chilli Leaf Curl Virus."
            if not is_te else
            f"మోడల్ అంచనా ({entry['crop']['te']}) మీరు ఎంచుకున్న పంట '{registered_crop}' తో సరిపోలలేదు."
        )

    if ood_rejected or is_low_conf or is_ambiguous or not crop_match:
        consult_suffix = (
            " దయచేసి సమీప వ్యవసాయ అధికారిని (RSK) సంప్రదించండి."
            if is_te else
            " Please consult an agricultural officer (RSK)."
        )
        return {
            "model_ready": True,
            "model_used": arch_label,
            "diagnosis_state": "ood_rejected" if ood_rejected else "uncertain",
            "crop_name": None,
            "disease_label": None,
            "confidence": best_prob,
            "confidence_metrics": confidence_metrics,
            "image_quality": quality_info,
            "supported_crops": supported_crops,
            "energy_score": round(energy_score, 4),
            "prediction_set": prediction_set,
            "prediction_set_size": len(prediction_set),
            "target_coverage": meta.get("target_coverage"),
            "ood_rejected": ood_rejected,
            "crop_mismatch": not crop_match,
            "consult_officer": True,
            "diagnosis_message": (" ".join(uncertainty_reasons) + consult_suffix).strip(),
            "uncertainty_reasons": uncertainty_reasons,
            **_build_diagnosis_reasoning(None, top_predictions, best_prob, margin, is_te, is_uncertain=True),
            "symptoms": "—",
            "causes": "—",
            "favorable_conditions": "—",
            "immediate_actions": "—",
            "treatment": "—",
            "organic_solution": "—",
            "chemical_solution": "—",
            "preventive_measures": "—",
            "advisory_text": (
                "No chemical or biological treatment is recommended when identification is uncertain. Please consult your local Rythu Seva Kendra (RSK) / Agricultural Officer with a clear leaf photo."
                if not is_te else
                "వ్యాధి నిర్ధారణ ఖచ్చితంగా లేనందున ఎటువంటి మందుల సిఫార్సు ఇవ్వబడలేదు. దయచేసి స్పష్టమైన ఆకు ఫోటోతో మీ సమీప రైతు సేవా కేంద్రం (RSK) అధికారిని సంప్రదించండి."
            ),
            "attention_map_url": None,
            "analyzed_image_url": analyzed_image_url,
            "attention_map_available": False,
            "explanation_method": "suppressed_uncertain",
            "explanation_note": (
                "Sensitivity overlay is hidden when identification is uncertain or out-of-distribution to avoid misleading lesion highlights."
                if not is_te else
                "అంచనా అనిశ్చితంగా లేదా OOD గా ఉన్నప్పుడు తప్పుదారి పట్టించకుండా హీట్‌మ్యాప్ నిలిపివేయబడింది."
            ),
            "top_predictions": top_predictions,
        }

    # Confident or Moderate in-domain prediction -> compute aligned visualization
    attention_map_url = _build_attention_overlay(attentions, analyzed_rgb)
    explanation_method = "self_attention"
    if attention_map_url is None:
        attention_map_url = _build_occlusion_overlay(
            session,
            input_name,
            input_tensor,
            analyzed_rgb,
            best_idx,
            best_prob,
            grid=6,
            cotton_assets=cotton_assets if unified_mode else None,
            unified_target_idx=best_idx if unified_mode else None,
        )
        explanation_method = "patch_occlusion_sensitivity" if attention_map_url else "none"

    explanation_note = (
        (
            "Self-attention map from the ViT layer (explanatory aid only — does not prove causal diagnosis)."
            if explanation_method == "self_attention" else
            "6x6 patch occlusion sensitivity map showing regions of the 224x224 crop that altered the model's score most (explanatory aid only — not proof of causal diagnosis)."
        )
        if not is_te else
        (
            "ViT అటెన్షన్ మ్యాప్ (అవగాహన సహాయం మాత్రమే — ఖచ్చితమైన వ్యాధి నిర్ధారణకు రుజువు కాదు)."
            if explanation_method == "self_attention" else
            "224x224 చిత్రంలో మోడల్ స్కోరుపై ఎక్కువ ప్రభావం చూపిన భాగాలను చూపే 6x6 ప్యాచ్ సెన్సిటివిటీ మ్యాప్ (సహాయం మాత్రమే)."
        )
    )

    diag_state = "high" if (best_prob >= high_conf_thr and margin >= margin_thr) else "moderate"
    diag_msg = (
        (
            "శాతం మధ్యస్థంగా ఉన్నందున సాధ్యమైన తెగులుగా భావించండి. రసాయన మందులు వాడే ముందు స్పష్టమైన ఫోటో లేదా RSK అధికారి నిర్ధారణ తీసుకోండి."
            if is_te else
            "Moderate confidence match only — confirm symptoms closely or check with a local RSK officer before applying treatments."
        )
        if diag_state == "moderate" else ""
    )

    return {
        "model_ready": True,
        "model_used": arch_label,
        "diagnosis_state": diag_state,
        "crop_name": entry["crop"][lang_key],
        "disease_label": entry["disease"][lang_key],
        "is_healthy": bool(entry.get("is_healthy", "healthy" in entry["disease"]["en"].lower())),
        "severity": entry.get("severity", {}).get(lang_key, ""),
        "confidence": best_prob,
        "confidence_metrics": confidence_metrics,
        "image_quality": quality_info,
        "supported_crops": supported_crops,
        "energy_score": round(energy_score, 4),
        "prediction_set": prediction_set,
        "prediction_set_size": len(prediction_set),
        "target_coverage": meta.get("target_coverage"),
        "ood_rejected": False,
        "crop_mismatch": False,
        "consult_officer": diag_state == "moderate" or len(prediction_set) > 2,
        "diagnosis_message": diag_msg,
        "uncertainty_reasons": [diag_msg] if diag_msg else [],
        **_build_diagnosis_reasoning(entry, top_predictions, best_prob, margin, is_te, is_uncertain=False),
        "symptoms": entry["symptoms"][lang_key],
        "causes": entry["causes"][lang_key],
        "favorable_conditions": (entry.get("favorable_conditions") or {}).get(lang_key, "—"),
        "immediate_actions": (entry.get("immediate_actions") or {}).get(lang_key, "—"),
        "treatment": entry["treatment"][lang_key],
        "organic_solution": entry["organic_solution"][lang_key],
        "chemical_solution": entry["chemical_solution"][lang_key],
        "preventive_measures": entry["preventive_measures"][lang_key],
        "advisory_text": entry["advisory_text"][lang_key],
        "treatment_source": entry.get("treatment_source", "PlantVillage extension template"),
        "attention_map_url": attention_map_url,
        "analyzed_image_url": analyzed_image_url,
        "attention_map_available": bool(attention_map_url),
        "explanation_method": explanation_method,
        "explanation_note": explanation_note,
        "top_predictions": top_predictions,
    }
