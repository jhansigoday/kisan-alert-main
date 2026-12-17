# A Multi-Factor Decision Support Framework for Optimizing Crop Selection and Farm Productivity — Project Documentation

## 1. Problem Statement
Smallholder farmers in rural India (particularly across Andhra Pradesh and Telangana) face three connected challenges:
1. **Delayed or inaccurate crop disease response:** Fungal and bacterial diseases (such as Rice Blast, Bacterial Leaf Blight, Tomato Late/Early Blight, and Potato Blight) spread rapidly under favorable humidity, temperature, and rainfall windows. Farmers often rely on unverified advice or late visual inspection.
2. **Digital & literacy barriers:** Many farmers use feature phones (keypad phones) rather than smartphones, or prefer speaking and reading **Telugu** rather than English, shutting them out of smartphone-only apps.
3. **Unreliable generic AI advice:** Unconstrained AI chatbots and forced single-class image classifiers can hallucinate unsupported chemical dosages or output overconfident wrong disease predictions when crops, lighting, or knowledge sources do not match.

---

## 2. Project Overview & How We Solve It
**A Multi-Factor Decision Support Framework for Optimizing Crop Selection and Farm Productivity** is a bilingual (**English + Telugu**) agricultural advisory, risk-monitoring, and voice-helpline platform built with a **Python Flask + SQLite** backend and a **vanilla HTML/CSS/JS** frontend, integrated with **Twilio DTMF Voice/SMS** and a standalone scheduler worker (`worker.py`).

### Solution Pillars
- **Multi-channel Access (Web + Keypad Phone):** Farmers with smartphones can use the rich web dashboard, leaf image diagnosis, grounded AI chat, mandi forecasts, and profitability tools; farmers with basic keypad phones receive proactive weather-risk voice alerts and can interact via DTMF key presses (`1/2/3/9`) or recorded voice questions in Telugu/English.
- **Grounded, Uncertainty-Aware AI:** Leaf diagnostics include out-of-distribution (OOD) rejection, crop-profile mismatch checks, conformal prediction sets (`vit_inference.py`), and explicit unavailable notices when `.onnx` weights are not loaded; RAG chat and voice advice (`rag_engine.py`, `advisory.py`) retrieve indexed document/KCC chunks with filename + page citations, enforce pesticide-dose verification guardrails, and state *"No reliable source found"* when ungrounded.
- **Proactive Consent-First Outreach (`worker.py`):** Evaluates farm crops against Open-Meteo 7-day forecasts and documented YAML disease-risk thresholds (`api/disease_risk_rules.yaml`), notifying opted-in & consented farmers only inside `08:00–19:00 Asia/Kolkata`, with cooldown deduplication, immediate Key `9` opt-out, and 3-day follow-up outcome tracking.
- **Simulation Mode & Auditability:** Every IVR, SOS, and proactive alert call supports an in-browser simulation mode writing `simulated=True` rows to SQLite (`call_log`, `followups`), alongside an `ADMIN_TOKEN`-gated Ops Dashboard with CSV export.

---

## 3. Complete Feature Inventory (Existing + Upgraded)

| Feature / Module | Key Files / Routes | Description |
|---|---|---|
| **Farmer Registration, Demo Login & Consent** | `index.html`, `script.js`, `/api/farmer-profile`, `/api/auth/login-no-otp`, `/api/auth/send-otp` | Stores farmer profile (name, phone, location/GPS, crop, soil type & pH, water availability, season, acreage, preferred language) in SQLite (`api/storage.py`). Tracks `consent`, `opt_in`, `consent_timestamp`, and `opt_in_timestamp` separately with bilingual EN/TE checkboxes in registration and Edit Profile. Migrated profiles remain `opt_in=false` until accepted. |
| **Smart Farm Dashboard & Health Score** | `index.html`, `script.js`, `api/satellite_monitoring.py`, `/api/weather-alert`, `/api/field-health` | Displays live Open-Meteo weather metrics (`temp`, humidity, wind, UV, 5–7 day precipitation), soil telemetry, crop season/sowing health status (`Low/Moderate/High Risk` + honest off-season handling), and dynamic **AI Farm Health Score (0–100)**. Note: `satellite_monitoring.py` explicitly states it is weather+profile risk scoring, not NDVI satellite imagery. |
| **Rule-Based Crop Advisor & Profit Calculator** | `script.js` (`CropEngine`, `CROP_KNOWLEDGE_BASE`, `CROP_SEASONAL_DATA`), `api/crop_recommendation.py`, `/api/crop-recommendation` | Client-side weighted scoring across **10 crops** (soil 20%, pH 10%, temp 15%, rain 15%, water 20%, season 20%) + per-acre cost/yield/revenue/profit margin calculator. Backend `/api/crop-recommendation` also queries live **ISRIC SoilGrids** (`rest.isric.org`) top-soil pH (`0-5cm`), Open-Meteo weather, and Groq LLM (`qwen/qwen3.8-27b`). |
| **Crop Doctor (Leaf Disease Detection)** | `script.js`, `api/vit_inference.py`, `api/label_mapping.py`, `train_vit.py`, `evaluate.py`, `/api/vit-diagnose`, `/api/vit-status` | Supports toggling between: **(a) ViT (ONNX)** (`api/vit_inference.py`, DeiT-Tiny/MobileViT dual logits+attentions, split conformal prediction sets, max-softmax OOD threshold, OpenCV attention heatmap overlay, honest unavailable response when `.onnx` absent) and **(b) CNN Baseline (Browser TF.js)** (38-class MobileNetV2 loaded from `models/cnn_baseline/` or remote TF.js GitHub fallback). Rejects blurry/non-green images and warns on registered-crop mismatch. |
| **Bilingual Grounded RAG Chatbot & Voice Advisory** | `api/rag_engine.py`, `api/advisory.py`, `ingest_knowledge.py`, `api/kcc_loader.py`, `/api/chat`, `/api/voice-query` | Ingests PDFs from `knowledge/` via PyMuPDF and Andhra Pradesh / Telangana rows from KCC CSVs (`knowledge/kcc/`) into persistent local **ChromaDB** collections. Replies via **Groq LLM (`qwen/qwen3.8-27b`)** with live Open-Meteo context, document+page citations, pesticide dosage verification (`enforce_pesticide_guardrails` + mandatory RSK officer confirmation line), and honest *"No reliable source found"* fallback. |
| **Mandi Market Prices & Forecasting** | `api/market_price.py`, `api/mandi_forecast.py`, `collect_mandi_history.py`, `train_mandi_forecast.py`, `/api/market-price`, `/api/mandi-forecast` | Fetches live Indian mandi prices from `data.gov.in` (AGMARKNET) when `DATA_GOV_API_KEY` is configured, falling back to dated historical AP paddy records. Forecast engine serves trained **Prophet** / **LSTM** JSON artifacts or historical CSV trend backtest (`MAE`/`MAPE` + `cutoff_date` vs naive baseline). When no real history exists, clearly labels output **`DEMO DATA — Not an actual forecast`**. |
| **Weather Disease Risk Alerts** | `api/disease_risk.py`, `api/disease_risk_rules.yaml`, `/api/disease-risk-alert` | Evaluates documented temperature, humidity, and 7-day wet-day/rainfall thresholds per crop-disease pair against live Open-Meteo forecasts (`Rice Blast`, `Rice BLB`, `Tomato Late/Early Blight`, etc.) with bilingual Low/Medium/High advisories and Twilio SMS option. |
| **Inbound IVR Helpline & Adaptive Keypad Diagnosis (EIG)** | `api/ivr_flow.py`, `api/adaptive_diagnosis.py`, `data/symptom_table.csv`, `/api/ivr/*`, `/api/ivr/web/*` | Twilio DTMF + Web Simulator supporting **Adaptive Symptom Interview (Bayesian Expected Information Gain)** (max 5 questions over `1-4` keypad options with `don't know` option, wrong-answer noise handling, uncertainty referral to nearest RSK/KVK via `api/extension_office.py`, bilingual `gTTS` audio, SMS summary) plus selectable **Fixed Survey Baseline** toggle (`IVR_MODE`). |
| **Proactive Outbound Call Worker & 3-Day Follow-Ups** | `worker.py`, `api/proactive_call.py`, `api/proactive_routes.py`, `/api/proactive/*`, `/api/admin/run-alerts` | Standalone scheduler (`--dry-run`, `simulation` default, `live` Twilio). Calls only `opt_in=1 AND consent=1` farmers within `08:00-19:00 Asia/Kolkata` with daily cap & cooldown dedupe. Supports Key `1` (RAG/rule advice), Key `2` (`<Record>` -> Twilio Auth download -> `asr.py` Groq Whisper -> RAG/LLM -> `tts.py` with STT/LLM/TTS latency logging & empty-ASR fallback), Key `3` (SMS), Key `9` (immediate `opt_in=false`), timeout repeat-once, and 3-day improvement follow-up tracking (`followups` table). |
| **SOS Emergency Portal & Government Schemes** | `api/sos_flow.py`, `/api/sos/*`, `script.js` (`renderExtensionServices`), `/api/public-config` | GPS-aware SOS SMS & outbound voice call flow restricted to logged-in farmer phone (`X-Farmer-Token` + rate limit) or `ADMIN_TOKEN` for bulk broadcasts, reading `.env` regional helplines + Personalized Government Schemes catalog (PM-KISAN, Rythu Bharosa / Annadata Sukhibhava, PMFBY, etc.). |
| **Admin Operations Dashboard & Security Hardening** | `api/admin_routes.py`, `api/admin_auth.py`, `api/twilio_security.py`, `index.html` (`#panel-admin`) | `ADMIN_TOKEN`-gated Ops panel rendering real SQLite counts (simulated vs live calls/SMS, key outcomes, follow-up replies, top Key `2` questions, district/crop hotspots, avg voice latencies, empty state when `0` rows) + `GET /api/admin/export-call-log.csv`. Live Twilio webhooks enforce `X-Twilio-Signature` (`403` on invalid). |
| **Analytics Tab (Sample Historical Visualizer)** | `index.html` (`#panel-analytics`), `script.js` (`getFarmAnalyticsRecord`, `getMonthlyRainfallData`) | Visualizes seasonal yield/cost/profit breakdown and monthly rainfall comparisons using deterministic seeded functions, explicitly badged **`SAMPLE DATA (Demo Analytics Only — Not Live Farm Records)`**. |

---

## 4. Tech Stack & Dependencies

### Frontend
- **Core:** Vanilla HTML5 (`index.html`), CSS3 (`style.css`), ES6+ JavaScript (`script.js`)
- **CDN Libraries:** `Chart.js` (analytics, market & forecast charts), `@tensorflow/tfjs@4.20.0` (in-browser CNN leaf classifier), FontAwesome 6.4.0, Google Fonts (`Inter`, `Outfit`)
- **Browser APIs:** Web Speech API (`speechSynthesis` fallback for IVR/TTS preview), Geolocation API (GPS coordinates), `localStorage` (farmer UI state)

### Backend & Runtime
- **Web Framework:** Python 3.11 + **Flask** (`Flask==3.0.0`, `flask-cors`, Blueprints) hosted via WSGI (`api/index.py`) or **Vercel `@vercel/python`** (`vercel.json`)
- **Database:** Embedded **SQLite** via `sqlite3` (`api/storage.py` — tables: `farmers`, `call_sessions`, `call_log`, `feedback`, `followups`, `query_log`, `active_otps`, `farmer_sessions`, `rate_limits`), with JSON/in-memory emergency fallback if SQLite is unwritable
- **API Libraries (`api/requirements.txt` & `requirements.txt`):** `python-dotenv`, `requests`, `PyYAML`, `twilio` (REST + TwiML + `RequestValidator`), `groq`, `gTTS==2.5.4`, `Pillow`, `numpy`, `pandas`, `onnxruntime`, `opencv-python-headless`, `chromadb`, `pymupdf`
- **Training / Offline Evaluation Extras (`requirements.txt`):** `torch`, `torchvision`, `transformers`, `sentence-transformers`, `prophet`, `matplotlib`, `pytest`

### External Free & Configured Services
- **Weather:** **Open-Meteo** Forecast API (`api.open-meteo.com/v1/forecast`) — free, no key required
- **Soil Properties:** **ISRIC SoilGrids v2.0** (`rest.isric.org/soilgrids/v2.0/properties/query`) — free, no key required
- **Market Prices:** **data.gov.in AGMARKNET** REST API (requires `DATA_GOV_API_KEY`; falls back to dated sample records)
- **LLM & Speech:** **Groq Cloud** (`GROQ_API_KEY` for Qwen LLM & Whisper ASR) + **gTTS** (free TTS MP3/data URLs)
- **Telephony:** **Twilio** Voice & SMS (`TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_PHONE_NUMBER`) with built-in zero-credit Simulation Mode

---

## 5. Models & AI/ML Pipelines Used

| Task | Model / Algorithm | Details & Current Verification Status |
|---|---|---|
| **Plant Disease Classification (Primary Server ViT)** | **DeiT-Tiny** (`deit_tiny_patch16_224`) or **MobileViT** | Exported to dual-output **ONNX** (`logits` + `attentions`, `224x224`, 38 PlantVillage classes) via `train_vit.py` / `notebooks/Kisan_Alert_ViT_Colab.ipynb`. Supports split conformal calibration (`vit_metadata.json`), max-softmax OOD rejection, and attention heatmap overlay. *Status:* Weights (`models/vit_plant_disease.onnx`) are not pre-bundled in Git; API honestly reports `model_unavailable` until trained/added. |
| **Plant Disease Classification (Browser Baseline CNN)** | **MobileNetV2 CNN (TensorFlow.js)** | 38-class PlantVillage classifier (`models/cnn_baseline/class_names.json` + third-party TF.js weights). *Status:* Pre-trained by third party (`rexsimiloluwah/PLANT-DISEASE-CLASSIFIER-WEB-APP-TENSORFLOWJS`), used as client-side baseline. |
| **Conversational Farming Assistant & Advisory LLM** | **Groq `qwen/qwen3.8-27b`** | Used in `/api/chat`, `api/advisory.py`, `api/crop_recommendation.py`, `api/ivr_flow.py`, `api/sos_flow.py` with 8s timeout guard and rule-based fallback. |
| **Speech-to-Text (ASR)** | **Groq `whisper-large-v3`** (+ optional local Whisper `base`) | Called in `api/asr.py` for `/api/voice-query` and Key `2` `<Record>` audio; empty/low-confidence outputs trigger keypad fallback instead of guessing. *Status:* Telugu field WER unmeasured until real audio clips are evaluated via `evaluate_asr.py`. |
| **Text-to-Speech (TTS)** | **gTTS (Google Text-to-Speech)** | `api/tts.py` synthesizes MP3 files / Base64 audio data URLs in English (`en`) and Telugu (`te`). |
| **RAG Embeddings & Vector Store** | **ChromaDB** + `paraphrase-multilingual-MiniLM-L12-v2` (with **Local Multilingual Hash** fallback) | Indexes PDFs (`knowledge/`) and AP/Telangana KCC rows (`knowledge/kcc/`) into `vector_store/`. In offline/sandbox runs without `sentence-transformers`, `LocalMultilingualHashEmbeddingFunction` (384-d n-gram hash) runs and explicitly tags results `"FALLBACK EMBEDDING, not representative"`. |
| **Adaptive IVR Symptom Diagnosis** | **Bayesian Expected Information Gain (EIG)** | `api/adaptive_diagnosis.py` updates posterior probabilities across catalog diseases + `Healthy` using `data/symptom_table.csv` `P(answer | disease)` likelihoods with configurable wrong-answer noise. |
| **Disease Risk Scoring & Crop Suitability** | **Documented YAML Thresholds + Weighted Scoring Rules** | `api/disease_risk_rules.yaml` evaluates temp/humidity/7-day rain rules; `script.js` `CropEngine` scores 10 crops with fixed domain weights. *Status:* `symptom_table.csv` and risk thresholds still require agriculture expert verification. |
| **Mandi Price Forecasting** | **Prophet / LSTM** (vs Naive & Linear Trend baselines) | `train_mandi_forecast.py` trains chronological time-split Prophet/LSTM models and logs MAE/MAPE vs naive baseline. Without real `data/mandi_history.csv` / artifacts, `/api/mandi-forecast` serves labelled `DEMO DATA`. |

---

## 6. Architecture

```mermaid
flowchart LR
    FarmerWeb["Farmer / Admin Browser (index.html + script.js + TF.js CNN)"] -->|REST / FormData| Flask["Flask Server (api/index.py)"]
    Keypad["Farmer Keypad Phone"] -->|Voice / DTMF / SMS| Twilio["Twilio Programmable Voice & SMS"]
    Twilio -->|HTTPS Webhooks + X-Twilio-Signature| ProactiveBP["Proactive & IVR Routes (proactive_routes.py, ivr_flow.py)"]

    subgraph Backend["Flask Application & Blueprints (api/)"]
        Flask --> AdminBP["Admin Routes (admin_routes.py, ADMIN_TOKEN)"]
        Flask --> ProactiveBP
        Flask --> ViT["ViT ONNX Inference (vit_inference.py)"]
        Flask --> RAG["ChromaDB RAG & Guardrails (rag_engine.py, advisory.py)"]
        Flask --> Risk["Disease Risk & Weather (disease_risk.py, weather_alert.py)"]
        Flask --> Market["AGMARKNET & Forecast (market_price.py, mandi_forecast.py)"]
        ProactiveBP --> Adaptive["Bayesian EIG Engine (adaptive_diagnosis.py)"]
        ProactiveBP --> Speech["ASR & TTS (asr.py, tts.py)"]
    end

    Worker["Standalone Scheduler (worker.py)"] -->|Daily 08:00-19:00 IST + 3d Followup| Risk
    Worker -->|CALL_MODE=simulation| SQLite[(SQLite DB: api/storage.py)]
    Worker -->|CALL_MODE=live| Twilio

    Backend --> SQLite
    Backend -->|HTTP APIs| External["Open-Meteo | ISRIC SoilGrids | data.gov.in | Groq Cloud"]
    RAG --> VectorDB[(ChromaDB: vector_store/)]
```

---

## 7. Security, Privacy & Deployment Architecture
- **Webhooks & Auth:** Live Twilio webhooks verify `X-Twilio-Signature`; admin routes (`GET /api/admin/summary`, `GET /api/admin/export-call-log.csv`, `POST /api/admin/run-alerts`, `POST /api/admin/trigger-alerts`, `POST /api/admin/sos/broadcast`) require `ADMIN_TOKEN`; farmer-specific SMS/SOS routes use per-phone `X-Farmer-Token` + SQLite rate limits.
- **Persistence Caveat (Vercel vs Persistent Host):** `vercel.json` routes `/api/(.*)` to `api/index.py` via `@vercel/python` and serves static assets via `@vercel/static`. Because Vercel functions are stateless/ephemeral (`SQLite` falls back to `/tmp/kisan_alert.db`), durable production use of `worker.py` and SQLite consent logs should run on a persistent-disk host (Render, Railway, or VPS).
- **Verification Status:** `pytest tests/test_upgrades.py -v` passes **38 / 38** automated unit/integration tests (using isolated temp SQLite DBs and mocked external services), `node --check script.js` passes, and `python scripts/check_results.py` confirms no unlabelled smoke-test metrics appear in `README.md`.
