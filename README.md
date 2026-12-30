# A Multi-Factor Decision Support Framework for Optimizing Crop Selection and Farm Productivity

A bilingual (**English & Telugu**) smart farming advisory system combining a Flask + SQLite backend, a vanilla HTML/CSS/JS web app, a ChromaDB grounded RAG knowledge pipeline, ONNX Vision Transformer leaf diagnostics, weather-driven disease alerts, an adaptive keypad IVR system, and a standalone proactive call/follow-up worker.

---

## Architecture

```mermaid
flowchart TD
    UI["Web Frontend (index.html, script.js, style.css)"] -->|HTTP JSON / FormData| API["Flask API (api/index.py + Blueprints)"]
    TW["Twilio Voice & SMS"] -->|X-Twilio-Signature Webhooks| PRO["Proactive & IVR Routes (api/proactive_routes.py, api/ivr_flow.py)"]
    WRK["Standalone Worker (worker.py)"] -->|Daily Risk Check & 3-Day Followup| RISK["Open-Meteo + api/disease_risk_rules.yaml"]
    WRK -->|Simulation Mode| DB["SQLite Storage (api/storage.py)"]
    WRK -->|Live Mode| TW

    API --> VIT["Crop Doctor: ViT ONNX (api/vit_inference.py) or Browser TF.js CNN"]
    API --> RAG["Grounded RAG (api/rag_engine.py + ChromaDB /knowledge + KCC CSV)"]
    API --> ADP["Adaptive Keypad EIG Engine (api/adaptive_diagnosis.py + data/symptom_table.csv)"]
    API --> MKT["Mandi Prices & Forecast (api/market_price.py, api/mandi_forecast.py)"]
    API --> ADM["Admin Ops Dashboard & CSV Export (api/admin_routes.py, ADMIN_TOKEN)"]
    PRO --> ASR["Speech/TTS: api/asr.py (Groq Whisper) & api/tts.py (gTTS)"]
    PRO --> DB
    API --> DB
```

---

## Local Setup

### 1. Environment Variables (`.env`)
Copy `.env.example` to `.env` in `kisan-alert-main/.env` and fill in values locally (never commit `.env` or secrets):

Variable **names** used across the app and worker:
- **LLM & Vision:** `GROQ_API_KEY`, `VIT_ONNX_PATH`, `VIT_METADATA_PATH`, `RAG_EMBEDDING_MODEL`
- **Twilio Voice & SMS:** `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_PHONE_NUMBER`, `TWILIO_FROM_NUMBER`, `SKIP_TWILIO_SIGNATURE_VALIDATION`
- **Public Webhook URL (for Twilio live callbacks):** `PUBLIC_BASE_URL`, `NGROK_PUBLIC_URL`
- **Proactive Worker:** `SCHEDULER_ENABLED`, `CALL_MODE` (`simulation` default, or `live`), `QUIET_HOURS` (`08:00-19:00` `Asia/Kolkata`), `MAX_ALERTS_PER_FARMER_PER_DAY`, `ALERT_COOLDOWN_DAYS`
- **Security & Contacts:** `ADMIN_TOKEN`, `OFFICER_PHONE`, `SOS_FALLBACK_PHONE`, `HELPLINE_PHONE`, `MEO_PHONE`, `LAB_PHONE`, `PEST_UNIT_PHONE`, `STATE_RELIEF_PHONE`, `TEST_PHONE_NUMBER`
- **Data & DB:** `DATA_GOV_API_KEY`, `FREE_DATA_GOV_API_KEY`, `SQLITE_DB_PATH`

### 2. Install & Run Locally
```bash
pip install -r requirements.txt
# Optional one-time import of legacy api/farmer_profiles.json (sets consent=false, opt_in=false)
python migrate_profiles_to_sqlite.py
# Start Flask backend + frontend on http://127.0.0.1:5000
python api/index.py
```

*(For live Twilio webhooks locally, run `ngrok http 5000` and copy the HTTPS forwarding URL into `PUBLIC_BASE_URL` in `.env`.)*

---

## Training, Evaluation & Standalone Worker Commands

1. **Vision Transformer (DeiT-Tiny / MobileViT) & CNN Baseline Comparison:**
   ```bash
   python train_vit.py --data_dir ./datasets/PlantVillage --arch deit_tiny --epochs 10
   python evaluate.py --split_manifest models/split_manifest.json --vit_onnx models/vit_plant_disease.onnx --cnn_h5 models/cnn_baseline/
   ```
   *(See [notebooks/Kisan_Alert_ViT_Colab.ipynb](notebooks/Kisan_Alert_ViT_Colab.ipynb) for Colab GPU training and `models/cnn_baseline/README.md` for offline CNN weights.)*

### ViT Training, Export (Colab) & Where to Copy Artifacts
Because `models/vit_plant_disease.onnx` is not bundled in Git, the **Crop Doctor** panel checks `/api/vit-status` on load and clearly displays whether `models/vit_plant_disease.onnx` + `models/vit_metadata.json` are loaded or if the app is using **CNN Baseline (Browser TF.js)**. To enable ViT inference + attention heatmaps + conformal prediction sets:
1. Open [notebooks/Kisan_Alert_ViT_Colab.ipynb](notebooks/Kisan_Alert_ViT_Colab.ipynb) in Google Colab (T4 GPU runtime).
2. Run all cells to train (`train_vit.py`) on a 4-way disjoint split (`train` / `val` / `cal` / `test`), calibrate split-conformal & OOD thresholds, export ONNX, and evaluate (`evaluate.py`) against the CNN baseline on PlantVillage-test and overlapping PlantDoc-test classes.
3. Download the generated files from Colab and copy them into these exact repo directories before restarting Flask:
   - **Model & Metadata (`models/`):**
     - `models/vit_plant_disease.onnx`
     - `models/vit_metadata.json` (required by Crop Doctor status card & conformal/OOD calibration)
     - `models/split_manifest.json`
   - **Evaluation Outputs (`results/`):**
     - `results/vit_vs_cnn.csv`
     - `results/vit_eval_report.json`
     - `results/vit_confusion_matrix.png` and `results/cnn_confusion_matrix.png`
     - `results/conformal_coverage.json`

### Supplying Regional Agronomy & Economics Data (`data/` & `.env`)
- **Mandi Prices (`DATA_GOV_API_KEY` / `DEMO_MODE` / `data/mandi_history.csv`):** Live AGMARKNET requests persist into SQLite `mandi_history`. An imported `data/mandi_history.csv` acts only as a static snapshot between deployments; continuous multi-day accumulation requires SQLite/persistent DB storage with daily `worker.py` fetches. The UI strictly separates observed history from forecasts across explicit states: **No Historical Data** (`0` days), **Insufficient History** (`1` day for trend chart / `<10` days for forecast), **Observed Historical Data** (`>=2` real days), and **Estimated Forecast Generated** (`>=10` real days). Set `DEMO_MODE=true` only for offline demonstrations.
- **Crop Suitability (`data/crop_suitability.csv`):** Supply verified regional agronomy citations (`source_note`) and set `verification_status=VERIFIED`. Unverified rows are clearly tagged `UNVERIFIED` in the UI, and unsuitable crops for the farmer's zone/season/water are excluded with explicit reasons.
- **Crop Economics (`data/crop_economics.csv`):** Supply verified per-acre `yield_qtl_per_acre_min`, `yield_qtl_per_acre_max`, `cost_per_acre_inr`, `source`, and `year` (e.g., CACP/DES/ANGRAU). Rows without a documented `source` display `"no cost data"` instead of invented numbers.

2. **Grounded RAG Ingestion & Held-Out KCC Evaluation:**
   ```bash
   # Place ICAR/ANGRAU PDFs in knowledge/ and KCC CSVs in knowledge/kcc/
   python ingest_knowledge.py
   python evaluate_rag.py --kcc_dir knowledge/kcc
   ```

3. **Adaptive Keypad Diagnosis Simulation Study:**
   ```bash
   python evaluate_adaptive.py
   ```
   Outputs **simulated-farmer** benchmarks to `results/adaptive_vs_baseline.csv`, `results/adaptive_eval_report.json`, and `results/adaptive_eval_plot.png`.

4. **Mandi History & Price Forecasting:**
   ```bash
   python collect_mandi_history.py --commodity "Paddy(Dhan)(Common)" --state "Andhra Pradesh" --limit 500
   python train_mandi_forecast.py --csv_path data/mandi_history.csv --commodity "Paddy" --model prophet --horizon 14
   ```

5. **Speech Recognition (ASR) Word Error Rate Evaluation:**
   ```bash
   python evaluate_asr.py --audio_dir data/asr_eval_audio --transcripts_csv data/asr_eval_transcripts.csv
   ```

6. **Standalone Proactive Alert & 3-Day Follow-Up Worker (`worker.py`):**
   ```bash
   python worker.py --dry-run --once --ignore-quiet-hours   # Print decisions only, 0 DB writes
   python worker.py --once --mode simulation               # Default simulation mode
   python worker.py --once --mode live                     # Live Twilio outbound calls
   python worker.py                                        # Continuous scheduler loop
   ```

7. **Verification Tests & Results Integrity Check:**
   ```bash
   pytest tests/test_upgrades.py -v
   python scripts/check_results.py
   ```

See [results/README.md](results/README.md) for the complete index of generated artifacts and provenance (`real data`, `simulation`, or `smoke test`).

---

## Consent & Privacy

- **What is Stored (SQLite `api/kisan_alert.db`):**
  - `farmers`: phone number, name, farm location/coordinates, crop, soil, water availability, season, acreage, preferred language, plus separate `consent`, `opt_in`, `consent_timestamp`, and `opt_in_timestamp` fields.
  - `call_log`, `call_sessions`, `followups`, `query_log`, `feedback`: interaction outcomes, `simulated` flag, Key 2 questions/citations, STT/LLM/TTS latencies, and 3-day improvement replies.
- **Retention & Persistence:** Data persists in local SQLite (`SQLITE_DB_PATH`). Vercel serverless functions use an ephemeral `/tmp` filesystem, so production deployments requiring durable consent logs and scheduler history should run on a persistent-disk host (Render, Railway, or VPS).
- **Opt-In / Opt-Out Safeguards:** Migrated profiles start with `consent=false` and `opt_in=false` until the farmer accepts in Registration or Edit Profile. Every outbound alert call and SMS includes **Key 9 immediate opt-out**, which sets `opt_in=false` in SQLite at once. Calls are blocked outside `QUIET_HOURS` (`08:00-19:00` `Asia/Kolkata`) and deduplicated by `ALERT_COOLDOWN_DAYS`.

---

## Known Limitations

- **Phone-Number Demo Login:** Farmers log in by phone lookup without mandatory password/OTP enforcement in offline demo mode (SMS OTP avoids echoing OTPs in API responses, so full ownership verification requires Twilio SMS in production). Bulk/ops routes require `ADMIN_TOKEN`.
- **Twilio Trial, Toll-Free & Self-Hosting Costs:** Twilio trial accounts can only call verified numbers and prepend a trial announcement. Live outbound or Indian toll-free (`1800`) inbound calling over cellular/PSTN networks requires paid telephony providers, per-minute call charges, and TRAI/regulatory KYC onboarding (check current provider pricing and availability directly). Likewise, self-hosting open-source ASR/LLM/TTS models reduces API license fees but still requires server/GPU compute and bandwidth costs. The recording-based conversational helpline (`/api/conv-ivr/twilio/voice` & `/recording`) validates end-to-end `Record -> ASR -> RAG -> TTS` turns before any future WebSocket Media Streams upgrade.
- **Simulated Farmers in Adaptive Evaluation:** `results/adaptive_vs_baseline.csv` evaluates perturbed probabilistic responses from **simulated farmers**, not live clinical field trials with real farmers.
- **Unverified Expert Tables:** `data/symptom_table.csv` (and the pending local-crop rows for Paddy/Groundnut/Cotton/Chilli) plus `api/disease_risk_rules.yaml` thresholds require formal sign-off by a qualified agriculture expert / university pathologist before clinical field use.
- **Whisper Telugu ASR Unmeasured:** Groq Whisper Large V3 Telugu word error rate and noisy-field rejection rate are **not measured** here because no labelled farmer audio corpus is bundled (run `evaluate_asr.py` once recordings are collected).
- **Third-Party CNN Baseline:** The 38-class browser TensorFlow.js MobileNetV2 baseline was pre-trained by a third party and serves only as a comparison baseline.
- **PlantVillage Split Leakage vs Field Gap:** PlantVillage leaves share studio backgrounds and near-duplicate angles; high validation accuracy on PlantVillage does not guarantee equal performance on cluttered field images (PlantDoc), which is why `evaluate.py` reports PlantVillage and PlantDoc separately.
- **Unbundled Weights & Corpora + Demo Labels:** `models/vit_plant_disease.onnx` is not pre-bundled in Git (honest unavailability shown until trained). Without `DATA_GOV_API_KEY` or indexed PDFs, mandi curves are labelled **DEMO DATA (not a forecast)**, analytics curves are labelled **SAMPLE DATA**, and ungrounded RAG chat returns **"No reliable source found"**.

---

## Demo Flows (Exact Verification Steps)

1. **Smartphone Diagnosis (ViT / CNN + Attention + OOD Rejection):** Register/Sign in (`Consent` + `Opt-in` optional) -> open **Crop Doctor** -> toggle **ViT (ONNX)** vs **CNN Baseline** -> upload leaf photo -> view prediction, confidence / conformal set, or low-confidence/untrained warning.
2. **Conversational AI Voice & Keypad Diagnosis (`IVR Helpline`):** Pick **Conversational AI Voice (Telugu / English)** to speak or type naturally (e.g., *"నేను గుంటూరులో మిరప పండిస్తున్నాను, ఆకులు ముడుచుకుంటున్నాయి"*) or upload a `.wav`/`.mp3` clip, testing multi-turn slot extraction, unclear-speech retry prompts, and grounded voice replies; or pick **Adaptive Symptom Interview (EIG)** for keypad `1–4` diagnosis.
3. **Proactive Risk Alert Call (`1/2/3/9`):** Select **Proactive Risk Alert Call (1/2/3/9)** -> pick Rice + `High Risk` -> click **Call** -> test **`1`** (RAG/rule advice + guardrail), **`2`** (type question or upload audio -> STT/LLM/TTS latency), **`3`** (SMS preview/dispatch), **`9`** (immediate `opt_in=false`).
4. **Grounded Bilingual Chat (`?` Widget):** Ask a question -> answers cite indexed `/knowledge` PDF + page when available, or honestly reply `"No reliable source found"` / Telugu equivalent instead of fabricating doses.
5. **Operations Admin Dashboard (`Admin Ops` tab):** Enter `ADMIN_TOKEN` -> click **Run Alert Job Now (Sim)** -> click **Load SQLite Dashboard** to inspect live vs simulated totals, key outcomes, hotspots, latencies, and **Export call_log.csv**.
