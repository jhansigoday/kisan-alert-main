# KṛṣakaSevā (Kisan Alert) — Bilingual AI Agricultural Advisory Platform

KṛṣakaSevā is a bilingual (**English & Telugu**) smart farming advisory system built with a Python Flask backend and a vanilla HTML/CSS/JS frontend, paired with a Twilio DTMF voice/SMS helpline for keypad phones.

Live Demo: https://kisan-pied.vercel.app/

---

## Architecture

```text
Browser UI (index.html, script.js, style.css)
  ├── Crop Doctor Toggle:
  │     ├── ViT (ONNX) ────────► POST /api/vit-diagnose ──► api/vit_inference.py (ONNX Runtime + Attention Map)
  │     └── CNN Baseline ──────► In-browser TensorFlow.js MobileNetV2 (38 classes)
  ├── Bilingual Chatbot ───────► POST /api/chat ──────────► api/rag_engine.py (ChromaDB /knowledge) + Groq LLM + Open-Meteo + rule fallback
  ├── Mandi Market & Forecast ─► GET /api/market-price ───► api/market_price.py (data.gov.in AGMARKNET / historical fallback)
  │                              GET /api/mandi-forecast ─► api/mandi_forecast.py (Trained Prophet/LSTM artifact or demo fallback)
  ├── Disease Risk Alerts ─────► GET /api/disease-risk-alert ► api/disease_risk.py + api/disease_risk_rules.yaml + Open-Meteo + Twilio SMS
  ├── Crop Advisor & Profit ───► Client-side CropEngine (10 crops) + ISRIC SoilGrids (/api/crop-recommendation)
  └── IVR & SOS Helpline ──────► /api/ivr/* & /api/sos/* ──► api/ivr_flow.py, api/sos_flow.py, api/sms_gateway.py, api/tts.py (gTTS)
```

---

## Setup

### 1. Environment Variables (`.env`)
Create `.env` in the project root (`kisan-alert-main/.env`) with your API keys (never commit `.env`):

```env
GROQ_API_KEY=...
DATA_GOV_API_KEY=...        # or FREE_DATA_GOV_API_KEY for live AGMARKNET mandi prices
TWILIO_ACCOUNT_SID=...      # Optional: for live Twilio Voice & SMS alerts
TWILIO_AUTH_TOKEN=...
TWILIO_PHONE_NUMBER=...
```

### 2. Install Dependencies
```bash
pip install -r requirements.txt
```
*(For lightweight serverless deployment on Vercel, `api/requirements.txt` excludes heavy training-only packages like `torch`.)*

### 3. Run the Application Locally
```bash
python api/index.py
```
Open `http://127.0.0.1:5000` in your browser.

---

## Training, Ingestion & Evaluation

### 1. Vision Transformer (`train_vit.py` & `evaluate.py`)
Place your PlantVillage dataset (and optional PlantDoc dataset) in class-named subfolders, then fine-tune DeiT-Tiny or MobileViT and export dual-output ONNX (`logits` + `attentions`) to `models/vit_plant_disease.onnx`:

```bash
python train_vit.py --data_dir ./datasets/PlantVillage --arch deit_tiny --epochs 10
# Optional with PlantDoc:
python train_vit.py --data_dir ./datasets/PlantVillage --plantdoc_dir ./datasets/PlantDoc --arch mobilevit --epochs 10
```

Evaluate both the CNN baseline and the fine-tuned ViT on the exact same unseen test split (`models/split_manifest.json`):

```bash
python evaluate.py --split_manifest models/split_manifest.json --vit_onnx models/vit_plant_disease.onnx --cnn_keras models/cnn_baseline.h5
```
This outputs `models/evaluation_report.json` (accuracy, macro/weighted precision, recall, F1, per-class metrics, confusion matrix) and `models/confusion_matrix_comparison.png`.

### 2. RAG Knowledge Ingestion (`ingest_knowledge.py`)
1. Place ICAR / ANGRAU agricultural PDFs inside `/knowledge`.
2. Build the persistent local ChromaDB index (`./vector_store`) using multilingual embeddings (`paraphrase-multilingual-MiniLM-L12-v2`, or Chroma's default ONNX embedder if `sentence-transformers` is absent):

```bash
python ingest_knowledge.py
```

### 3. Mandi Price History & Forecasting (`collect_mandi_history.py` & `train_mandi_forecast.py`)
1. Collect historical AGMARKNET data via `data.gov.in` or import an official AGMARKNET CSV:

```bash
python collect_mandi_history.py --commodity "Paddy(Dhan)(Common)" --state "Andhra Pradesh" --limit 500
# OR from a downloaded CSV:
python collect_mandi_history.py --import_csv path/to/agmarknet.csv
```

2. Train Prophet or LSTM for 7–30 days and compare MAE/MAPE against a naive persistence baseline on a chronological split:

```bash
python train_mandi_forecast.py --csv_path data/mandi_history.csv --commodity "Paddy" --model prophet --horizon 14
```
This exports `models/mandi_forecast_<commodity>.json`, which `/api/mandi-forecast` serves directly to the Mandi Market chart.

### 4. Automated Verification Tests
```bash
pytest tests/test_upgrades.py -v
```

---

## Known Limitations
- **ViT ONNX Weights Not Bundled:** `models/vit_plant_disease.onnx` is not pre-bundled in Git; run `train_vit.py` to generate it, or toggle Crop Doctor to **CNN Baseline (Browser TF.js)** in the UI.
- **Knowledge PDFs Not Bundled:** `/knowledge` starts empty; until ICAR/ANGRAU PDFs are added and `ingest_knowledge.py` is run, RAG queries honestly state that no indexed documents match instead of guessing.
- **Mandi & Twilio Keys:** Without `DATA_GOV_API_KEY`, mandi prices and forecasts fall back to clearly labeled historical/demo reference curves (and forecast backtest metrics are omitted until `train_mandi_forecast.py` is run on real CSV data). Without Twilio credentials in `.env`, high-risk SMS and IVR calls run in preview/simulator mode.
- **Serverless Storage:** On Vercel, `api/farmer_profiles.json` writes to ephemeral `/tmp/profiles.json`; primary persistence across reloads uses browser `localStorage`.
- **Analytics Tab:** Farm Historical Analytics charts use deterministic seeded demonstration figures rather than live farm ledger records.
