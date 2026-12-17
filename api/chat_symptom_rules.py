"""
api/chat_symptom_rules.py — Prioritized bilingual (English + Telugu) rule-based
symptom matching table for fallback chatbot triage.

Uses specific symptom keyword groups (e.g. leaf curl vs yellowing vs blight spots vs wilting)
so curled leaves NEVER collide with generic yellowing rules, and never invents unverified chemical doses.
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional

SYMPTOM_ADVICE_RULES: List[Dict[str, object]] = [
    {
        "id": "leaf_curl",
        "priority": 100,
        "name_en": "Leaf Curl Complex (Thrips / Mites / Whitefly Viral Vector)",
        "name_te": "ఆకు ముడుత సమస్య (తామర పురుగులు / నల్లి / తెల్లదోమ)",
        "keywords_en": (
            "leaf curl", "curled leaf", "curled leaves", "curling leaf", "curling leaves",
            "upward curl", "downward curl", "curl", "curled", "curling", "twisted leaf", "twisted leaves",
        ),
        "keywords_te": (
            "ఆకు ముడుత", "ఆకులు ముడుచుకు", "ముడుచుకు", "ముడుచుకొని", "ముడుత",
            "తలముడుత", "పైకి ముడుత", "కిందికి ముడుత", "ఉంగరాల",
        ),
        "advice_en": (
            "Upward or downward leaf curling (especially in chilli, tomato, or cotton) is commonly caused by "
            "sucking pests such as thrips, mites, or whiteflies spreading Leaf Curl Virus. Inspect the undersides "
            "of young leaves with a hand lens, rogue out severely virus-stunted plants, install yellow/blue sticky "
            "traps, and consult your local Rythu Seva Kendra (RSK) / Agriculture Officer before spraying any acaricide or insecticide."
        ),
        "advice_te": (
            "ఆకులు పైకి లేదా కిందికి ముడుచుకోవడం (ముఖ్యంగా మిరప, టొమాటో, పత్తి పంటలలో) సాధారణంగా తామర పురుగులు, నల్లి (మైట్స్) లేదా తెల్లదోమ వ్యాప్తి చేసే వైరస్ వల్ల కలుగుతుంది. "
            "లేత ఆకుల అడుగు భాగాన్ని పరిశీలించి, తీవ్రంగా వైరస్ సోకిన మొక్కలను తీసివేసి, పసుపు/నీలం రంగు జిగురు అట్టలు అమర్చండి. ఏదైనా పురుగుమందు పిచికారీ చేసే ముందు మీ సమీప రైతు సేవా కేంద్రం (RSK) / వ్యవసాయ అధికారి సలహా తప్పక తీసుకోండి."
        ),
        "source_note": "ICAR-IIHR / ANGRAU Chilli & Vegetable Leaf Curl IPM Extension Advisory (unverified doses excluded; confirm spray with RSK officer)",
    },
    {
        "id": "powdery_mildew",
        "priority": 90,
        "name_en": "Powdery Mildew / White Coating",
        "name_te": "బూడిద తెగులు (తెల్ల పొడి మచ్చలు)",
        "keywords_en": ("powdery", "white powder", "white coating", "mildew", "ashy layer"),
        "keywords_te": ("బూడిద తెగులు", "బూడిద", "తెల్ల పొడి", "తెల్లని పొర"),
        "advice_en": (
            "White powdery patches on leaf surfaces point toward powdery mildew. Remove heavily infected lower "
            "leaves, avoid excess nitrogen, improve airflow between rows, and verify fungicide options with your local Agriculture Officer."
        ),
        "advice_te": (
            "ఆకులపై తెల్లని బూడిద వంటి పొర కనిపించడం బూడిద తెగులు లక్షణం కావచ్చు. తీవ్రంగా సోకిన కింది ఆకులను తొలగించి, అధిక యూరియా వాడకాన్ని తగ్గించి, స్థానిక వ్యవసాయ అధికారి సూచన మేరకు సిఫార్సు చేసిన మందు వాడండి."
        ),
        "source_note": "ANGRAU Horticultural Disease Scouting Guidelines (confirm fungicide dose with RSK officer)",
    },
    {
        "id": "leaf_spots_blight",
        "priority": 85,
        "name_en": "Leaf Spot / Blight Lesions",
        "name_te": "ఆకు మచ్చ / బ్లైట్ (ఎండు) తెగులు",
        "keywords_en": (
            "leaf spot", "leaf spots", "brown spot", "black spot", "spindle spot",
            "concentric ring", "water-soaked", "blight", "lesion", "lesions", "spotted leaf", "spotted leaves",
        ),
        "keywords_te": (
            "ఆకు మచ్చ", "ఆకుమచ్చ", "మచ్చలు", "మచ్చ", "అగ్గి తెగులు", "బ్లైట్", "గోధుమ మచ్చ", "నల్ల మచ్చ",
        ),
        "advice_en": (
            "Circular, spindle-shaped, or water-soaked spots on foliage suggest fungal blight or bacterial leaf spot. "
            "Drain standing water, avoid overhead sprinkler irrigation during humid weather, remove severely blighted leaves, "
            "and confirm a suitable copper or systemic fungicide with your local RSK officer."
        ),
        "advice_te": (
            "ఆకులపై గోధుమ, నలుపు లేదా కండె ఆకారపు మచ్చలు శిలీంధ్ర బ్లైట్ లేదా బాక్టీరియల్ మచ్చ తెగులు కావచ్చు. "
            "పొలంలో నిల్వ నీటిని తీసివేసి, తేమ ఎక్కువగా ఉన్నప్పుడు చిలకరింపు నీరు ఆపి, స్థానిక RSK వ్యవసాయ అధికారి సలహాతో తగిన మందు పిచికారీ చేయండి."
        ),
        "source_note": "ICAR / ANGRAU Leaf Spot & Blight Cultural IPM Checklist (confirm chemical choice with RSK officer)",
    },
    {
        "id": "wilting_root_rot",
        "priority": 80,
        "name_en": "Wilting / Collar & Root Rot",
        "name_te": "వడలు తెగులు / వేరు కుళ్ళు",
        "keywords_en": ("wilt", "wilting", "wilted", "droop", "drooping", "root rot", "collar rot", "stem rot"),
        "keywords_te": ("వాడిపో", "వడలు", "ఎండు తెగులు", "వేరు కుళ్ళు", "కాండం కుళ్ళు", "మొక్క వాలి"),
        "advice_en": (
            "Sudden plant wilting despite moist soil often indicates Fusarium/bacterial wilt or root/collar rot. "
            "Check the stem base for browning or fungal growth, stop excess flooding immediately, improve field drainage, "
            "and show an affected root sample to your local RSK / soil lab before soil drenching."
        ),
        "advice_te": (
            "నేలలో తేమ ఉన్నప్పటికీ మొక్క వాడిపోవడం వడలు తెగులు లేదా వేరు కుళ్ళు వల్ల కావచ్చు. కాండం మొదలు మరియు వేర్లను పరిశీలించి, అధిక నీరు పెట్టడం ఆపి డ్రైనేజీ మెరుగుపరచండి; మందు వాడే ముందు స్థానిక RSK కు నమూనా చూపించండి."
        ),
        "source_note": "ICAR Soil-Borne Wilt & Collar Rot Management Note (confirm soil drenching with RSK officer)",
    },
    {
        "id": "yellowing_chlorosis",
        "priority": 60,
        "name_en": "Leaf Yellowing / Nutrient Deficiency or Waterlogging",
        "name_te": "ఆకులు పసుపు రంగులోకి మారడం (పోషక లోపం / నీటి నిల్వ)",
        "keywords_en": (
            "yellowing", "yellow leaf", "yellow leaves", "yellowish", "turns yellow",
            "turning yellow", "chlorosis", "pale leaf", "pale leaves", "yellow",
        ),
        "keywords_te": (
            "పసుపు", "పసుపు రంగు", "పచ్చబడ", "పసుపు ఆకు", "పసుపు ఆకులు",
        ),
        "advice_en": (
            "Uniform yellowing of leaves is commonly linked to nitrogen or zinc deficiency, poor root drainage, or early sucking-pest stress. "
            "Check soil moisture and undersides of leaves; confirm split nitrogen or micronutrient corrections based on a soil test and RSK officer guidance."
        ),
        "advice_te": (
            "ఆకులు పసుపు రంగులోకి మారడం సాధారణంగా నత్రజని లేదా జింక్ లోపం, పొలంలో నీరు నిలవడం లేదా రసం పీల్చు పురుగుల ఒత్తిడి వల్ల రావచ్చు. నేల తేమ మరియు ఆకుల అడుగు భాగాన్ని తనిఖీ చేసి, నేల పరీక్ష / RSK అధికారి సలహాతో పోషకాలు అందించండి."
        ),
        "source_note": "ANGRAU Nutrient Chlorosis & Drainage Field Diagnostic Note",
    },
    {
        "id": "insect_pests",
        "priority": 50,
        "name_en": "Chewing / Sucking Insect Infestation",
        "name_te": "పురుగులు / కత్తెర పురుగు / రసం పీల్చు పురుగుల దాడి",
        "keywords_en": (
            "borer", "bollworm", "caterpillar", "armyworm", "thrips", "whitefly",
            "aphid", "aphids", "mite", "mites", "hopper", "pest", "insects", "holes in leaf", "pulugu",
        ),
        "keywords_te": (
            "పురుగు", "లద్దె పురుగు", "కత్తెర పురుగు", "తెల్లదోమ", "తామర", "నల్లి", "పేనుబంక", "రసం పీల్చు", "దోమ",
        ),
        "advice_en": (
            "Look for larvae, egg masses, or chewed foliage in early morning/evening. Install pheromone or sticky traps "
            "to gauge infestation levels, conserve natural predators, and consult your local RSK officer for label-approved spray rates if threshold is crossed."
        ),
        "advice_te": (
            "ఉదయం లేదా సాయంత్రం సమయంలో లద్దె పురుగులు, గుడ్లు లేదా తినబడిన ఆకులను పరిశీలించండి. లింగాకర్షక బుట్టలు లేదా జిగురు అట్టలు పెట్టి, పురుగుల తీవ్రత ఎక్కువుంటే స్థానిక RSK అధికారి సూచనతో సరైన మందు వాడండి."
        ),
        "source_note": "ICAR-NCIPM Integrated Pest Management Scouting Guidelines",
    },
]


def match_symptom_rule(message: str, crop: str = "", lang: str = "en") -> Optional[Dict[str, str]]:
    """
    Match a farmer symptom description against prioritized EN + TE rules.
    Multi-word specific symptom keywords (e.g. 'curled leaves') never collide
    with yellowing unless yellowing terms explicitly appear.
    """
    raw = str(message or "").strip()
    if not raw:
        return None
    msg_low = raw.lower()
    cleaned_msg = re.sub(r"[^a-z0-9\u0c00-\u0c7f]+", " ", msg_low)
    padded = f" {cleaned_msg} "

    best_rule = None
    best_score = (0, 0)  # (match_score, priority)
    matched_terms: List[str] = []

    for rule in SYMPTOM_ADVICE_RULES:
        hits: List[str] = []
        for kw in tuple(rule["keywords_en"]) + tuple(rule["keywords_te"]):
            kw_l = kw.lower()
            if any("\u0c00" <= ch <= "\u0c7f" for ch in kw_l):
                if kw_l in msg_low:
                    hits.append(kw)
            else:
                if f" {kw_l} " in padded or (len(kw_l) >= 5 and kw_l in msg_low):
                    hits.append(kw)

        if not hits:
            continue
        # Weight longer multi-word symptom phrases more strongly than single words
        phrase_weight = sum(len(h.split()) * 2 + (1 if len(h) >= 6 else 0) for h in hits)
        score = (phrase_weight, int(rule["priority"]))
        if score > best_score:
            best_score = score
            best_rule = rule
            matched_terms = hits

    if not best_rule:
        return None

    is_te = lang == "te"
    advice_body = str(best_rule["advice_te"] if is_te else best_rule["advice_en"])
    crop_clean = str(crop or "").strip()
    crop_prefix = (
        f"({crop_clean} పంట) " if (crop_clean and is_te)
        else (f"[Crop context: {crop_clean}] " if crop_clean else "")
    )
    title = str(best_rule["name_te"] if is_te else best_rule["name_en"])
    src = str(best_rule["source_note"])

    text = f"{crop_prefix}{title}: {advice_body}\n[Source: {src}]"
    return {
        "rule_id": str(best_rule["id"]),
        "rule_name": title,
        "matched_keywords": matched_terms,
        "source_note": src,
        "text": text,
    }
