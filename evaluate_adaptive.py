"""
evaluate_adaptive.py — Simulate farmer keypad interviews (perturbed symptom tables,
0% / 10% / 20% wrong-answer rates, multiple random seeds) and compare the
Adaptive Bayesian EIG interview against the Fixed-Order Baseline.

ALL FARMERS IN THIS SCRIPT ARE SIMULATED (derived from perturbed likelihood tables,
NOT live farmer field trials). Results are saved under results/ with explicit labels.

Usage:
    python evaluate_adaptive.py
    python evaluate_adaptive.py --farmers_per_disease 25 --seeds 42,43,44,45,46
    python evaluate_adaptive.py --split_manifest models/split_manifest.json --vit_onnx models/vit_plant_disease.onnx
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import random
import sys
from typing import Dict, List, Optional, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

REPO_ROOT = os.path.abspath(os.path.dirname(__file__))
API_DIR = os.path.join(REPO_ROOT, "api")
if API_DIR not in sys.path:
    sys.path.insert(0, API_DIR)

from adaptive_diagnosis import (  # noqa: E402
    DEFAULT_SYMPTOM_TABLE_PATH,
    load_symptom_table,
    select_next_question,
    update_posterior,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

RESULTS_DIR = os.path.join(REPO_ROOT, "results")


def build_perturbed_farmer_table(
    base_crop_data: dict,
    rng: random.Random,
    jitter_std: float = 0.14,
) -> Dict[str, Dict[str, List[float]]]:
    """
    Create an independent per-farmer perturbed copy of P(answer | disease) so
    simulated farmers do NOT draw from the exact probabilities used by the engine.
    """
    perturbed: Dict[str, Dict[str, List[float]]] = {}
    for disease, qmap in base_crop_data["likelihoods"].items():
        perturbed[disease] = {}
        for qid, probs in qmap.items():
            raw = [max(0.01, float(p) + rng.gauss(0.0, jitter_std)) for p in probs]
            s = sum(raw)
            perturbed[disease][qid] = [v / s for v in raw]
    return perturbed


def simulate_farmer_answer(
    perturbed_probs: List[float],
    wrong_answer_rate: float,
    rng: random.Random,
    dont_know_rate: float = 0.04,
) -> str:
    """Sample a keypad answer ('1'-'3', or occasional '4') with wrong-answer noise."""
    if rng.random() < dont_know_rate:
        return "4"

    # Sample true noisy observation from farmer's perturbed distribution
    r = rng.random()
    cum = 0.0
    chosen_idx = len(perturbed_probs) - 1
    for i, p in enumerate(perturbed_probs):
        cum += p
        if r <= cum:
            chosen_idx = i
            break

    # Apply wrong-answer slip rate (farmer presses a wrong key)
    if rng.random() < wrong_answer_rate:
        wrong_choices = [i for i in range(len(perturbed_probs)) if i != chosen_idx]
        chosen_idx = rng.choice(wrong_choices)

    return str(chosen_idx + 1)


def _run_single_episode(
    crop_data: dict,
    true_disease: str,
    perturbed_table: Dict[str, Dict[str, List[float]]],
    wrong_rate: float,
    rng: random.Random,
    *,
    adaptive: bool,
    engine_noise: float = 0.10,
    confidence_threshold: float = 0.78,
    max_questions: int = 5,
    min_questions: int = 2,
) -> dict:
    diseases = crop_data["diseases"]
    n = len(diseases)
    posteriors = {d: 1.0 / n for d in diseases}
    asked: List[str] = []
    informative = 0

    for step in range(max_questions):
        if adaptive:
            state = {"asked_questions": asked, "posteriors": posteriors, "noise_rate": engine_noise}
            qid = select_next_question(state, crop_data)
        else:
            # Fixed-order baseline: traverse question_order sequentially without early EIG selection
            remaining = [q for q in crop_data["question_order"] if q not in asked]
            qid = remaining[0] if remaining else None

        if qid is None:
            break

        ans = simulate_farmer_answer(perturbed_table[true_disease][qid], wrong_rate, rng)
        posteriors, was_info = update_posterior(posteriors, crop_data, qid, ans, noise_rate=engine_noise)
        asked.append(qid)
        if was_info:
            informative += 1

        top_p = max(posteriors.values())
        if adaptive and (step + 1) >= min_questions and informative >= 1 and top_p >= confidence_threshold:
            break

    ranked = sorted(posteriors.items(), key=lambda kv: kv[1], reverse=True)
    top1_d, top1_p = ranked[0]
    top3_ds = [d for d, _ in ranked[:3]]
    refer_to_officer = (informative == 0) or (top1_p < confidence_threshold)

    return {
        "true_disease": true_disease,
        "top1": top1_d,
        "top3": top3_ds,
        "top1_correct": top1_d == true_disease,
        "top3_correct": true_disease in top3_ds,
        "questions_asked": len(asked),
        "refer_to_officer": refer_to_officer,
    }


def evaluate_simulated_farmers(
    *,
    table_path: Optional[str] = None,
    wrong_rates: Tuple[float, ...] = (0.0, 0.10, 0.20),
    seeds: Tuple[int, ...] = (42, 43, 44, 45, 46),
    farmers_per_disease: int = 20,
    confidence_threshold: float = 0.78,
    max_questions: int = 5,
    output_dir: str = RESULTS_DIR,
) -> dict:
    """Run multi-seed simulation benchmark across wrong-answer rates and save outputs."""
    table = load_symptom_table(csv_path=table_path, use_cache=False)

    summary_rows = []
    detailed = {"simulated_farmers": True, "disclaimer": "All farmer interviews below are SIMULATED from perturbed probability tables; an agriculture expert must verify data/symptom_table.csv.", "wrong_rates": {}}

    for w_rate in wrong_rates:
        w_key = f"{int(round(w_rate * 100))}%"
        detailed["wrong_rates"][w_key] = {}

        for mode_name, is_adaptive in [("adaptive_eig", True), ("fixed_order_baseline", False)]:
            seed_metrics = {"top1": [], "top3": [], "avg_q": [], "refer_rate": []}

            for seed in seeds:
                rng = random.Random(int(seed * 1000 + round(w_rate * 100) + (1 if is_adaptive else 2)))
                episodes = []
                for crop, crop_data in table.items():
                    for disease in crop_data["diseases"]:
                        for _ in range(farmers_per_disease):
                            pert = build_perturbed_farmer_table(crop_data, rng)
                            ep = _run_single_episode(
                                crop_data,
                                disease,
                                pert,
                                w_rate,
                                rng,
                                adaptive=is_adaptive,
                                confidence_threshold=confidence_threshold,
                                max_questions=max_questions,
                            )
                            episodes.append(ep)

                total = len(episodes)
                seed_metrics["top1"].append(sum(1 for e in episodes if e["top1_correct"]) / total)
                seed_metrics["top3"].append(sum(1 for e in episodes if e["top3_correct"]) / total)
                seed_metrics["avg_q"].append(sum(e["questions_asked"] for e in episodes) / total)
                seed_metrics["refer_rate"].append(sum(1 for e in episodes if e["refer_to_officer"]) / total)

            row = {
                "wrong_answer_rate": w_key,
                "method": mode_name,
                "num_seeds": len(seeds),
                "farmers_per_seed": sum(len(cd["diseases"]) * farmers_per_disease for cd in table.values()),
                "top1_acc_mean": round(float(np.mean(seed_metrics["top1"])), 4),
                "top1_acc_std": round(float(np.std(seed_metrics["top1"])), 4),
                "top3_acc_mean": round(float(np.mean(seed_metrics["top3"])), 4),
                "top3_acc_std": round(float(np.std(seed_metrics["top3"])), 4),
                "avg_questions_mean": round(float(np.mean(seed_metrics["avg_q"])), 4),
                "avg_questions_std": round(float(np.std(seed_metrics["avg_q"])), 4),
                "refer_officer_rate_mean": round(float(np.mean(seed_metrics["refer_rate"])), 4),
                "refer_officer_rate_std": round(float(np.std(seed_metrics["refer_rate"])), 4),
            }
            summary_rows.append(row)
            detailed["wrong_rates"][w_key][mode_name] = row

    os.makedirs(output_dir, exist_ok=True)
    csv_path = os.path.join(output_dir, "adaptive_vs_baseline.csv")
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        f.write("# SIMULATED FARMERS ONLY — NOT LIVE FIELD DATA. Perturbed tables; expert verification of data/symptom_table.csv required.\n")
        writer = csv.DictWriter(f, fieldnames=list(summary_rows[0].keys()))
        writer.writeheader()
        writer.writerows(summary_rows)

    json_path = os.path.join(output_dir, "adaptive_eval_report.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(detailed, f, indent=2)

    plot_path = os.path.join(output_dir, "adaptive_eval_plot.png")
    _plot_benchmark(summary_rows, plot_path)

    logger.info("Saved simulated adaptive benchmark CSV to %s", csv_path)
    logger.info("Saved simulated adaptive report JSON to %s", json_path)
    return detailed


def run_plantvillage_consistency_check(
    split_manifest_path: str,
    vit_onnx_path: Optional[str] = None,
    vit_meta_path: Optional[str] = None,
    max_images: int = 50,
    seed: int = 42,
) -> Optional[dict]:
    """
    Simulated consistency check: for N PlantVillage test images whose crop/disease is
    in symptom_table.csv, simulate keypad answers from the known disease and compare
    with ground truth (and with ViT ONNX prediction if weights exist). Marked SIMULATED.
    """
    if not os.path.exists(split_manifest_path):
        return None
    with open(split_manifest_path, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    table = load_symptom_table()
    catalog_to_crop_disease: Dict[str, Tuple[str, str]] = {}
    for crop, cd in table.items():
        for d, cid in cd["catalog_ids"].items():
            catalog_to_crop_disease[str(cid)] = (crop, d)

    test_items = [
        item for item in manifest.get("splits", {}).get("test", [])
        if str(item.get("catalog_id")) in catalog_to_crop_disease
    ]
    if not test_items:
        return {"simulated": True, "checked": 0, "note": "No overlapping test images in manifest"}

    rng = random.Random(seed)
    sample_items = test_items[:max_images]
    gt_matches = 0
    vit_matches = 0
    vit_checked = 0

    vit_predict = None
    if vit_onnx_path and os.path.exists(vit_onnx_path):
        from evaluate import _make_onnx_logits_predictor
        meta = json.load(open(vit_meta_path, "r", encoding="utf-8")) if (vit_meta_path and os.path.exists(vit_meta_path)) else {}
        vit_predict = _make_onnx_logits_predictor(
            vit_onnx_path,
            image_size=int(meta.get("image_size", 224)),
            mean=meta.get("mean", [0.485, 0.456, 0.406]),
            std=meta.get("std", [0.229, 0.224, 0.225]),
        )
        idx_to_cat = meta.get("idx_to_catalog_id") or {}
    else:
        idx_to_cat = {}

    for item in sample_items:
        cid = str(item["catalog_id"])
        crop, true_dis = catalog_to_crop_disease[cid]
        crop_data = table[crop]
        pert = build_perturbed_farmer_table(crop_data, rng)
        ep = _run_single_episode(crop_data, true_dis, pert, 0.10, rng, adaptive=True)
        if ep["top1"] == true_dis:
            gt_matches += 1
        if vit_predict is not None and os.path.exists(item["path"]):
            pred_idx = int(np.argmax(vit_predict(item["path"])))
            pred_cid = str(idx_to_cat.get(str(pred_idx), pred_idx))
            pred_cd = catalog_to_crop_disease.get(pred_cid)
            if pred_cd:
                vit_checked += 1
                if pred_cd[1] == ep["top1"]:
                    vit_matches += 1

    return {
        "simulated": True,
        "note": "SIMULATED answers mapped from PlantVillage test labels (not live farmer answers).",
        "checked_images": len(sample_items),
        "adaptive_vs_true_label_agreement": round(gt_matches / len(sample_items), 4),
        "adaptive_vs_vit_agreement": round(vit_matches / vit_checked, 4) if vit_checked else None,
        "vit_images_checked": vit_checked,
    }


def _plot_benchmark(rows: List[dict], out_path: str) -> None:
    rates = sorted({r["wrong_answer_rate"] for r in rows}, key=lambda s: int(s.rstrip("%")))
    adp_acc = [next(r["top1_acc_mean"] for r in rows if r["wrong_answer_rate"] == rt and r["method"] == "adaptive_eig") for rt in rates]
    bas_acc = [next(r["top1_acc_mean"] for r in rows if r["wrong_answer_rate"] == rt and r["method"] == "fixed_order_baseline") for rt in rates]
    adp_q = [next(r["avg_questions_mean"] for r in rows if r["wrong_answer_rate"] == rt and r["method"] == "adaptive_eig") for rt in rates]
    bas_q = [next(r["avg_questions_mean"] for r in rows if r["wrong_answer_rate"] == rt and r["method"] == "fixed_order_baseline") for rt in rates]

    x = np.arange(len(rates))
    w = 0.35
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.5))
    axes[0].bar(x - w / 2, adp_acc, w, label="Adaptive (EIG)", color="#10b981")
    axes[0].bar(x + w / 2, bas_acc, w, label="Fixed Baseline", color="#64748b")
    axes[0].set_xticks(x)
    axes[0].set_xticklabels(rates)
    axes[0].set_ylim(0, 1.05)
    axes[0].set_title("[SIMULATED] Top-1 Accuracy vs. Answer Noise")
    axes[0].set_ylabel("Top-1 Accuracy")
    axes[0].legend()

    axes[1].bar(x - w / 2, adp_q, w, label="Adaptive (EIG)", color="#3b82f6")
    axes[1].bar(x + w / 2, bas_q, w, label="Fixed Baseline", color="#94a3b8")
    axes[1].set_xticks(x)
    axes[1].set_xticklabels(rates)
    axes[1].set_title("[SIMULATED] Avg Questions Asked")
    axes[1].set_ylabel("Questions Asked")
    axes[1].legend()

    plt.tight_layout()
    plt.savefig(out_path, dpi=150)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description="Evaluate Adaptive EIG Diagnosis on SIMULATED perturbed farmers.")
    parser.add_argument("--table_path", default=DEFAULT_SYMPTOM_TABLE_PATH, help="Path to symptom_table.csv")
    parser.add_argument("--farmers_per_disease", type=int, default=20, help="Simulated farmers per disease per seed")
    parser.add_argument("--seeds", default="42,43,44,45,46", help="Comma-separated random seeds")
    parser.add_argument("--output_dir", default=RESULTS_DIR, help="Output directory (default: results/)")
    parser.add_argument("--split_manifest", default="", help="Optional split_manifest.json for PlantVillage consistency check")
    parser.add_argument("--vit_onnx", default="", help="Optional ViT ONNX path for consistency comparison")
    parser.add_argument("--vit_meta", default="", help="Optional ViT metadata JSON path")
    args = parser.parse_args()

    seeds = tuple(int(s.strip()) for s in args.seeds.split(",") if s.strip())
    report = evaluate_simulated_farmers(
        table_path=args.table_path,
        seeds=seeds,
        farmers_per_disease=args.farmers_per_disease,
        output_dir=args.output_dir,
    )

    if args.split_manifest:
        pv_check = run_plantvillage_consistency_check(
            args.split_manifest,
            vit_onnx_path=args.vit_onnx or None,
            vit_meta_path=args.vit_meta or None,
        )
        report["plantvillage_simulated_consistency"] = pv_check
        with open(os.path.join(args.output_dir, "adaptive_eval_report.json"), "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)


if __name__ == "__main__":
    main()
