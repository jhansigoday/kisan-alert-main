# Results Directory Index

Every generated artifact under `results/` is indexed below with its provenance so reports only cite verified metrics.

| Result File | Producer Script | Regenerate Command | Date | Source Type | Claim Supported |
|---|---|---|---|---|---|
| `adaptive_vs_baseline.csv` | `evaluate_adaptive.py` | `python evaluate_adaptive.py` | 2026-12-16 | simulation | Expected-information-gain (EIG) adaptive keypad interview vs fixed-order baseline on **simulated perturbed farmer answers** at 0%, 10%, and 20% wrong-answer rates across multiple random seeds. |
| `adaptive_eval_report.json` | `evaluate_adaptive.py` | `python evaluate_adaptive.py` | 2026-12-16 | simulation | Detailed JSON means, standard deviations, average question counts, and officer-referral rates for the simulated adaptive vs fixed-order comparison. |
| `adaptive_eval_plot.png` | `evaluate_adaptive.py` | `python evaluate_adaptive.py` | 2026-12-16 | simulation | Plot of simulated top-1 accuracy and average questions asked across 0%/10%/20% noise rates. |
| `cotton_eval_report.json` | `train_cotton.py` | `python train_cotton.py` | 2026-12-30 | real held-out test | Held-out test metrics on SHA-256 deduplicated `Project-AgML/cotton_leaf_disease_classification` (`test=172`, `accuracy=0.9651`, `macro_f1=0.9635`; `Bacterial_Blight` `f1=0.9615`) and Cotton-vs-PlantVillage domain router evaluation (`90` PV test + `172` Cotton test, `cotton_detected=0.9767`, `pv_false_cotton=0.0`). |
| `cotton_confusion_matrix.png` | `train_cotton.py` | `python train_cotton.py` | 2026-12-30 | real held-out test | Confusion matrix on the 172 held-out deduplicated Cotton leaf test images across all 5 classes. |

## Pending Result Files (Run Locally When Datasets Are Added)

The files below are **not** yet generated in this repository because their external datasets/models are not bundled:

- `vit_vs_cnn.csv` & confusion matrix PNGs — produced by `python evaluate.py --split_manifest models/split_manifest.json --vit_onnx models/vit_plant_disease.onnx --cnn_h5 models/cnn_baseline/` once PlantVillage/PlantDoc and ONNX weights are present. Source Type when tested only on synthetic images must be marked `smoke test`.
- `rag_eval_summary.csv` — produced by `python evaluate_rag.py --kcc_dir knowledge/kcc` once real KCC CSV & ICAR/ANGRAU PDFs exist and a real multilingual embedding model is installed (offline hash runs are marked `FALLBACK EMBEDDING, not representative`).
- `asr_eval_summary.csv` & `asr_eval_report.json` — produced by `python evaluate_asr.py --audio_dir <dir> --transcripts_csv <csv>` once short farmer audio clips and reference transcripts are provided.
