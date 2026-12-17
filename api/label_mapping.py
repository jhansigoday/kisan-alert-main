"""Canonical 38-class PlantVillage mapping, explicit PlantDoc overlap map, and CNN/ViT alignment checks."""

from __future__ import annotations

import json
import os
import re
from typing import Dict, List, Optional, Tuple

_API_DIR = os.path.dirname(os.path.abspath(__file__))
CATALOG_PATH = os.path.join(_API_DIR, "disease_catalog.json")

# Canonical 38-class PlantVillage ordering (0..37) matching:
# - api/disease_catalog.json keys "0".."37"
# - script.js CROP_DISEASE_DB keys 0..37
CANONICAL_PLANTVILLAGE_CLASSES: List[Tuple[int, str, str, str]] = [
    (0, "Apple___Apple_scab", "Apple", "Apple Scab"),
    (1, "Apple___Black_rot", "Apple", "Apple Black Rot"),
    (2, "Apple___Cedar_apple_rust", "Apple", "Apple Cedar Apple Rust"),
    (3, "Apple___healthy", "Apple", "Apple Healthy"),
    (4, "Blueberry___healthy", "Blueberry", "Blueberry Healthy"),
    (5, "Cherry_(including_sour)___Powdery_mildew", "Cherry", "Cherry Powdery Mildew"),
    (6, "Cherry_(including_sour)___healthy", "Cherry", "Cherry Healthy"),
    (7, "Corn_(maize)___Cercospora_leaf_spot Gray_leaf_spot", "Corn", "Corn Gray Leaf Spot"),
    (8, "Corn_(maize)___Common_rust_", "Corn", "Corn Common Rust"),
    (9, "Corn_(maize)___Northern_Leaf_Blight", "Corn", "Corn Northern Leaf Blight"),
    (10, "Corn_(maize)___healthy", "Corn", "Corn Healthy"),
    (11, "Grape___Black_rot", "Grape", "Grape Black Rot"),
    (12, "Grape___Esca_(Black_Measles)", "Grape", "Grape Esca_Black_Measles"),
    (13, "Grape___Leaf_blight_(Isariopsis_Leaf_Spot)", "Grape", "Grape Leaf_blight_Isariopsis_Leaf_Spot"),
    (14, "Grape___healthy", "Grape", "Grape Healthy"),
    (15, "Orange___Haunglongbing_(Citrus_greening)", "Orange", "Orange___Haunglongbing_Citrus_greening"),
    (16, "Peach___Bacterial_spot", "Peach", "Peach___Bacterial_spot"),
    (17, "Peach___healthy", "Peach", "Peach___healthy"),
    (18, "Pepper,_bell___Bacterial_spot", "Pepper_bell", "Pepper_bell___Bacterial_spot"),
    (19, "Pepper,_bell___healthy", "Pepper_bell", "Pepper_bell___healthy"),
    (20, "Potato___Early_blight", "Potato", "Potato___Early_blight"),
    (21, "Potato___Late_blight", "Potato", "Potato___Late_blight"),
    (22, "Potato___healthy", "Potato", "Potato___healthy"),
    (23, "Raspberry___healthy", "Raspberry", "Raspberry___healthy"),
    (24, "Soybean___healthy", "Soybean", "Soybean___healthy"),
    (25, "Squash___Powdery_mildew", "Squash", "Squash___Powdery_mildew"),
    (26, "Strawberry___Leaf_scorch", "Strawberry", "Strawberry___Leaf_scorch"),
    (27, "Strawberry___healthy", "Strawberry", "Strawberry___healthy"),
    (28, "Tomato___Bacterial_spot", "Tomato", "Tomato___Bacterial_spot"),
    (29, "Tomato___Early_blight", "Tomato", "Tomato___Early_blight"),
    (30, "Tomato___Late_blight", "Tomato", "Tomato___Late_blight"),
    (31, "Tomato___Leaf_Mold", "Tomato", "Tomato___Leaf_Mold"),
    (32, "Tomato___Septoria_leaf_spot", "Tomato", "Tomato___Septoria_leaf_spot"),
    (33, "Tomato___Spider_mites Two-spotted_spider_mite", "Tomato", "Tomato___Spider_mites Two_spotted_spider_mite"),
    (34, "Tomato___Target_Spot", "Tomato", "Tomato___Target_Spot"),
    (35, "Tomato___Tomato_Yellow_Leaf_Curl_Virus", "Tomato", "Tomato___Tomato_Yellow_Leaf_Curl_Virus"),
    (36, "Tomato___Tomato_mosaic_virus", "Tomato", "Tomato___Tomato_mosaic_virus"),
    (37, "Tomato___healthy", "Tomato", "Tomato___healthy"),
]


def normalize_label_text(name: str) -> str:
    """Normalize folder/class names consistently (strip parenthetical notes, punctuation -> spaces)."""
    s = str(name or "").lower().replace("___", " ").replace("_", " ").replace(",", " ")
    s = re.sub(r"\([^)]*\)", " ", s)
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s).split())


# Normalized PlantVillage aliases -> canonical catalog ID 0..37
_PV_NORM_TO_ID: Dict[str, int] = {}
for cid, pv_folder, crop_disp, dis_disp in CANONICAL_PLANTVILLAGE_CLASSES:
    _PV_NORM_TO_ID[normalize_label_text(pv_folder)] = cid
    _PV_NORM_TO_ID[normalize_label_text(dis_disp)] = cid
    _PV_NORM_TO_ID[normalize_label_text(f"{crop_disp} {dis_disp}")] = cid

# Common dataset folder name variations (e.g. without "(including_sour)", "(maize)", "(Citrus_greening)")
_PV_EXTRA_ALIASES = {
    "cherry powdery mildew": 5,
    "cherry healthy": 6,
    "corn cercospora leaf spot gray leaf spot": 7,
    "corn gray leaf spot": 7,
    "corn common rust": 8,
    "corn northern leaf blight": 9,
    "corn healthy": 10,
    "grape esca black measles": 12,
    "grape leaf blight isariopsis leaf spot": 13,
    "grape leaf blight": 13,
    "orange haunglongbing citrus greening": 15,
    "orange huanglongbing citrus greening": 15,
    "orange citrus greening": 15,
    "pepper bell bacterial spot": 18,
    "pepper bell healthy": 19,
    "tomato two spotted spider mite": 33,
    "tomato spider mites two spotted spider mite": 33,
    "tomato yellow leaf curl virus": 35,
    "tomato tomato yellow leaf curl virus": 35,
    "tomato mosaic virus": 36,
    "tomato tomato mosaic virus": 36,
}
_PV_NORM_TO_ID.update(_PV_EXTRA_ALIASES)

# Explicit PlantDoc -> PlantVillage canonical ID (overlapping classes only).
# Non-overlapping PlantDoc classes (or ambiguous folders not matching PlantVillage) are excluded.
PLANTDOC_TO_PLANTVILLAGE_ID: Dict[str, int] = {
    "apple scab leaf": 0,
    "apple rust leaf": 2,
    "apple leaf": 3,
    "blueberry leaf": 4,
    "cherry leaf": 6,
    "corn gray leaf spot": 7,
    "corn rust leaf": 8,
    "corn leaf blight": 9,
    "grape leaf black rot": 11,
    "grape leaf": 14,
    "peach leaf": 17,
    "bell pepper leaf spot": 18,
    "bell pepper leaf": 19,
    "potato leaf early blight": 20,
    "potato leaf late blight": 21,
    "potato leaf": 22,
    "raspberry leaf": 23,
    "soyabean leaf": 24,
    "soybean leaf": 24,
    "squash powdery mildew leaf": 25,
    "strawberry leaf": 27,
    "tomato leaf bacterial spot": 28,
    "tomato early blight leaf": 29,
    "tomato leaf late blight": 30,
    "tomato mold leaf": 31,
    "tomato septoria leaf spot": 32,
    "tomato two spotted spider mites leaf": 33,
    "tomato leaf yellow virus": 35,
    "tomato leaf mosaic virus": 36,
    "tomato leaf": 37,
}


def resolve_plantvillage_class_id(folder_name: str) -> Optional[int]:
    """Resolve a PlantVillage folder/class string to canonical catalog ID (0..37), or None."""
    norm = normalize_label_text(folder_name)
    if norm in _PV_NORM_TO_ID:
        return _PV_NORM_TO_ID[norm]
    # Also match without parenthetical stripping in case Citrus_greening/Black_Measles was only inside parens
    alt = " ".join(re.sub(r"[^a-z0-9]+", " ", str(folder_name or "").lower()).split())
    return _PV_NORM_TO_ID.get(alt)


def resolve_plantdoc_class_id(folder_name: str) -> Optional[int]:
    """Resolve a PlantDoc folder name to its overlapping PlantVillage ID (0..37), or None if non-overlapping."""
    norm = normalize_label_text(folder_name)
    return PLANTDOC_TO_PLANTVILLAGE_ID.get(norm)


def load_catalog(catalog_path: str = CATALOG_PATH) -> Dict[str, dict]:
    with open(catalog_path, "r", encoding="utf-8") as f:
        return json.load(f)


def extract_script_js_classes(script_js_path: str) -> List[Tuple[int, str, str]]:
    """Parse CROP_DISEASE_DB from script.js to verify CNN output index alignment."""
    with open(script_js_path, "r", encoding="utf-8") as f:
        txt = f.read()
    blk = txt.split("const CROP_DISEASE_DB = {")[1].split("let localDiseaseModel")[0]
    matches = re.findall(
        r'(\d+):\s*\{\s*crop:\s*\{\s*en:\s*"([^"]+)"[^}]*\},\s*disease:\s*\{\s*en:\s*"([^"]+)"',
        blk,
        re.S,
    )
    return [(int(idx), crop, dis) for idx, crop, dis in matches]


def verify_class_order_alignment(
    catalog: Optional[Dict[str, dict]] = None,
    vit_class_names: Optional[List[str]] = None,
    cnn_classes: Optional[List[str]] = None,
    script_js_path: Optional[str] = None,
) -> Dict[str, object]:
    """Verify disease_catalog.json, CNN output classes, and ViT class order share the 0..37 order."""
    if catalog is None:
        catalog = load_catalog()

    errors: List[str] = []
    if len(catalog) != len(CANONICAL_PLANTVILLAGE_CLASSES):
        errors.append(f"Expected 38 catalog entries, got {len(catalog)}")

    for cid, pv_folder, exp_crop, exp_dis in CANONICAL_PLANTVILLAGE_CLASSES:
        item = catalog.get(str(cid))
        if not item:
            errors.append(f"Missing catalog ID {cid} ({pv_folder})")
            continue
        if item["crop"]["en"] != exp_crop or item["disease"]["en"] != exp_dis:
            errors.append(
                f"Catalog index {cid} mismatch: got ({item['crop']['en']}, {item['disease']['en']}), "
                f"expected ({exp_crop}, {exp_dis})"
            )

    if script_js_path and os.path.exists(script_js_path):
        js_classes = extract_script_js_classes(script_js_path)
        if len(js_classes) != len(CANONICAL_PLANTVILLAGE_CLASSES):
            errors.append(f"script.js CROP_DISEASE_DB has {len(js_classes)} entries instead of 38")
        for idx, crop, dis in js_classes:
            item = catalog.get(str(idx), {})
            if item.get("crop", {}).get("en") != crop or item.get("disease", {}).get("en") != dis:
                errors.append(f"script.js CNN DB mismatch at {idx}: {(crop, dis)}")

    if vit_class_names is not None:
        if len(vit_class_names) != len(CANONICAL_PLANTVILLAGE_CLASSES):
            errors.append(f"ViT class_names has {len(vit_class_names)} classes instead of 38")
        for idx, cname in enumerate(vit_class_names):
            resolved = resolve_plantvillage_class_id(cname)
            if resolved != idx:
                errors.append(f"ViT index {idx} ('{cname}') resolved to catalog ID {resolved}, expected {idx}")

    if cnn_classes is not None:
        if len(cnn_classes) != len(CANONICAL_PLANTVILLAGE_CLASSES):
            errors.append(f"CNN class list has {len(cnn_classes)} classes instead of 38")
        for idx, cname in enumerate(cnn_classes):
            resolved = resolve_plantvillage_class_id(cname)
            if resolved != idx:
                errors.append(f"CNN index {idx} ('{cname}') resolved to catalog ID {resolved}, expected {idx}")

    return {"aligned": len(errors) == 0, "errors": errors, "num_classes": len(CANONICAL_PLANTVILLAGE_CLASSES)}
