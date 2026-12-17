"""
tests/test_upgrades.py — End-to-end verification tests for:
1. Phase 0 SQLite storage, privacy/auth hardening, OTP hardening, & bug fixes
2. ViT ONNX inference status, low-confidence/missing-model honesty, attention overlay, & evaluate.py metrics
3. ChromaDB RAG PDF ingestion, retrieval with document+page citations, & not-found honesty
4. Mandi price forecasting backtest metrics vs naive baseline & /api/mandi-forecast endpoint
5. Weather-based disease risk YAML rules & /api/disease-risk-alert (EN + TE + Twilio SMS handling)
6. Existing core Flask routes regression check
"""

import json
import os
import sys
from unittest.mock import patch

import fitz
import numpy as np
import pytest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, REPO_ROOT)
sys.path.insert(0, os.path.join(REPO_ROOT, "api"))

import index as app_module  # noqa: E402
import storage  # noqa: E402
import ivr_flow  # noqa: E402
import sos_flow  # noqa: E402
from evaluate import (  # noqa: E402
    compute_classification_metrics,
    evaluate_conformal_metrics,
    evaluate_ood_metrics,
    run_evaluation,
)
from ingest_knowledge import ingest_pdfs  # noqa: E402
from label_mapping import (  # noqa: E402
    CANONICAL_PLANTVILLAGE_CLASSES,
    resolve_plantdoc_class_id,
    verify_class_order_alignment,
)
from migrate_profiles_to_sqlite import migrate_profiles  # noqa: E402
from rag_engine import retrieve_knowledge, reset_rag_cache  # noqa: E402
from train_mandi_forecast import compute_forecast_metrics, naive_persistence_forecast  # noqa: E402
from train_vit import (  # noqa: E402
    calibrate_conformal_prediction,
    calibrate_ood_thresholds,
    collect_samples,
    stratified_split,
)
from vit_inference import _build_attention_overlay, _is_crop_compatible, diagnose_leaf_vit  # noqa: E402
from adaptive_diagnosis import (  # noqa: E402
    expected_information_gain,
    load_symptom_table,
    select_next_question,
    start_adaptive_interview,
    step_adaptive_interview,
    update_posterior,
)
from evaluate_adaptive import evaluate_simulated_farmers  # noqa: E402
from evaluate_rag import run_rag_evaluation  # noqa: E402
from kcc_loader import ingest_kcc_rows, load_kcc_rows  # noqa: E402
import advisory  # noqa: E402
from disease_risk import evaluate_disease_risk  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_sqlite_db(tmp_path, monkeypatch):
    """Ensure every test runs against an isolated temporary SQLite DB, never the real DB."""
    db_file = tmp_path / "test_kisan_alert.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_file))
    storage.init_db()
    yield db_file


@pytest.fixture
def client():
    app_module.app.config["TESTING"] = True
    with app_module.app.test_client() as c:
        yield c


# ---------------------------------------------------------------------------
# Phase 0 Tests: Storage, Migration, Auth, Rate Limiting, and Bug Fixes
# ---------------------------------------------------------------------------

def test_sqlite_storage_crud_and_tables(isolated_sqlite_db):
    created = storage.upsert_farmer(
        "9876543210",
        {
            "name": "Test Farmer",
            "location": "Guntur, Andhra Pradesh",
            "crop_type": "Rice",
            "soil_type": "Alluvial",
            "soil_ph": 6.6,
            "preferred_language": "te",
            "consent": True,
            "opt_in": True,
        },
    )
    assert created["phone"] == "+919876543210"
    assert created["consent"] is True
    assert created["opt_in"] is True

    fetched = storage.get_farmer("9876543210")
    assert fetched is not None
    assert fetched["preferred_language"] == "te"
    assert fetched["soil_ph"] == 6.6

    storage.save_call_session("sid_123", {"language": "te", "step": 1}, session_type="ivr")
    assert storage.get_call_session("sid_123", session_type="ivr")["language"] == "te"

    call_entry = storage.log_call("+919876543210", "ivr", risk="High", outcome="completed", duration=12.5)
    assert call_entry["id"] >= 1
    assert len(storage.list_call_logs()) == 1

    fb = storage.save_feedback({"query_id": "q1", "rating": 5, "comment": "Helpful"})
    assert fb["rating"] == 5
    assert len(storage.list_feedback()) == 1

    fu = storage.add_followup("+919876543210", crop="Rice", disease="Leaf Blast")
    assert fu["status"] == "pending"
    assert len(storage.list_followups()) == 1

    q = storage.log_query("+919876543210", "chat", "Which fertilizer?", "Use urea split dose", "en", [])
    assert q["channel"] == "chat"
    assert len(storage.list_query_logs()) == 1


def test_migrate_profiles_sets_opt_in_false_and_preserves_json(tmp_path):
    legacy_json = tmp_path / "legacy_profiles.json"
    legacy_data = {
        "9123456789": {
            "phone": "9123456789",
            "name": "Legacy One",
            "location": "Nellore",
            "crop_type": "Rice",
            "soil_type": "Clay",
            "land_size_acres": 2.0,
            "consent": True,
            "opt_in": True,
        }
    }
    legacy_json.write_text(json.dumps(legacy_data), encoding="utf-8")

    db_path = tmp_path / "migrated.db"
    imported, skipped = migrate_profiles(legacy_json, db_path=db_path)
    assert imported == 1
    assert skipped == 0
    assert legacy_json.exists()

    row = storage.get_farmer("9123456789")
    assert row is not None
    assert row["consent"] is False
    assert row["opt_in"] is False


def test_otp_hiding_and_farmer_vs_admin_auth(client, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "super-secret-admin-token")

    # 1. send-otp must NOT leak otp_demo
    otp_resp = client.post("/api/auth/send-otp", json={"phone": "9000011111"})
    assert otp_resp.status_code == 200
    assert "otp_demo" not in otp_resp.get_json()

    # 2. Register two farmers and capture farmer_token for farmer A
    reg_a = client.post(
        "/api/farmer-profile",
        json={"phone": "9000011111", "name": "Farmer A", "crop_type": "Rice", "location": "Guntur"},
    )
    assert reg_a.status_code == 200
    token_a = reg_a.get_json()["farmer_token"]
    assert token_a

    client.post(
        "/api/farmer-profile",
        json={"phone": "9000022222", "name": "Farmer B", "crop_type": "Cotton", "location": "Nellore"},
    )

    # 3. Unauthenticated SOS/trigger blocked (401)
    assert client.post("/api/sos/broadcast", json={"phone": "9000011111"}).status_code == 401
    assert client.post("/api/trigger-alerts", json={"phone": "9000011111"}).status_code == 401
    assert client.post("/api/ivr/trigger-outbound", json={"phone": "9000011111"}).status_code == 401

    # 4. Farmer A cannot trigger alerts or SOS for Farmer B (403)
    cross_res = client.post(
        "/api/sos/broadcast",
        json={"phone": "9000022222", "event_type": "Flood"},
        headers={"X-Farmer-Token": token_a},
    )
    assert cross_res.status_code == 403

    # 5. Farmer A CAN trigger SOS & alerts for their own phone (per-phone rate limit works)
    with patch("sms_gateway.send_sms", return_value={"status": "mocked"}):
        for _ in range(3):
            ok_sos = client.post(
                "/api/sos/broadcast",
                json={"phone": "9000011111", "event_type": "Flood", "latitude": 16.3, "longitude": 80.4},
                headers={"X-Farmer-Token": token_a},
            )
            assert ok_sos.status_code == 200
        # 4th within window triggers per-phone rate limit (429)
        limited_sos = client.post(
            "/api/sos/broadcast",
            json={"phone": "9000011111", "event_type": "Flood"},
            headers={"X-Farmer-Token": token_a},
        )
        assert limited_sos.status_code == 429

    # 6. Admin-only endpoints reject missing/bad token and accept valid ADMIN_TOKEN
    assert client.get("/api/admin/summary").status_code == 401
    assert client.post("/api/send-sms-advisory", json={"phone": "9000011111", "message": "hi"}).status_code == 401
    assert client.post(
        "/api/trigger-alerts",
        json={"all_farmers": True},
        headers={"X-Farmer-Token": token_a},
    ).status_code == 401

    admin_ok = client.get("/api/admin/summary", headers={"X-Admin-Token": "super-secret-admin-token"})
    assert admin_ok.status_code == 200
    assert admin_ok.get_json()["farmers_count"] == 2


def test_ivr_and_sos_bug_fixes(client, monkeypatch):
    # Ensure ivr_test imports cleanly without broken get_latest_phone_number ImportError
    import ivr_test  # noqa: F401
    from farmer_profile import get_latest_phone_number

    storage.upsert_farmer("9888877777", {"name": "IVR Tester", "crop_type": "Rice"})
    assert get_latest_phone_number() == "+919888877777"

    # Test ivr_flow._save_profile_to_db no longer fails with TypeError on keyword args
    ivr_flow.handle_language_selection("web_bug_test", "1", phone="9888877777", location="Guntur", mode="fixed_baseline")
    fake_mandi = {
        "available": True,
        "modal_price": 2300,
        "data_mode": "historical_fallback",
        "nearest_markets": [{"market": "Guntur Mandi", "price": 2450}],
    }
    with patch("market_price.get_market_price", return_value=fake_mandi), patch("ivr_flow._client", None):
        for digit in ["1", "2", "3", "2", "4"]:
            text, finished = ivr_flow.handle_dtmf_input("web_bug_test", digit)
        assert finished is True
        assert text
    updated = storage.get_farmer("9888877777")
    assert updated["soil_type"] == "Alluvial Soil"

    # Test sos_flow uses nested weather keys cleanly without hardcoded personal phone
    monkeypatch.setenv("SOS_FALLBACK_PHONE", "+910000009999")
    fake_weather = {"weather": {"condition": "Thunderstorm", "temp_c": 29.5}}
    with patch("sos_flow.get_weather_alert", return_value=fake_weather), patch("sos_flow._client", None), patch(
        "sos_flow.synthesize_speech", return_value="/static/audio_replies/mock.mp3"
    ):
        twiml, advisory, audio_path = sos_flow.handle_sos_disaster_selection("missing_sid", "1", "http://127.0.0.1:5000")
        assert "Emergency" in advisory or "Flood" in advisory
        assert "mock.mp3" in audio_path


def test_extension_office_and_public_config(client, monkeypatch):
    monkeypatch.setenv("HELPLINE_PHONE", "1800-000-000")
    cfg = client.get("/api/public-config")
    assert cfg.status_code == 200
    assert cfg.get_json()["helpline_phone"] == "1800-000-000"

    rsk = client.get("/api/extension-office?lat=17.7231&lon=83.3013")
    assert rsk.status_code == 200
    rsk_body = rsk.get_json()
    assert "nearest_office" in rsk_body
    assert "name" in rsk_body["nearest_office"]
    assert "MOCK" in rsk_body["source"]


# ---------------------------------------------------------------------------
# Phase 1 Tests: 38-Class Mapping, Disjoint Splits, Conformal, OOD, Smoke Eval
# ---------------------------------------------------------------------------

def test_38_class_order_and_plantdoc_overlap_mapping():
    cnn_meta_path = os.path.join(REPO_ROOT, "models", "cnn_baseline", "class_names.json")
    cnn_meta = json.load(open(cnn_meta_path, encoding="utf-8"))
    report = verify_class_order_alignment(
        vit_class_names=[c[1] for c in CANONICAL_PLANTVILLAGE_CLASSES],
        cnn_classes=cnn_meta["class_names"],
        script_js_path=os.path.join(REPO_ROOT, "script.js"),
    )
    assert report["aligned"] is True, report["errors"]
    assert report["num_classes"] == 38

    assert resolve_plantdoc_class_id("Apple Scab Leaf") == 0
    assert resolve_plantdoc_class_id("Potato leaf late blight") == 21
    assert resolve_plantdoc_class_id("Tomato Early blight leaf") == 29
    assert resolve_plantdoc_class_id("Nonexistent Weed Leaf") is None


def test_disjoint_4way_split_manifest_and_holdout_plantdoc(tmp_path):
    from PIL import Image

    pv_dir = tmp_path / "PlantVillage"
    pd_dir = tmp_path / "PlantDoc"
    classes_pv = ["Apple___Apple_scab", "Potato___Early_blight", "Grape___Black_rot"]
    for cname in classes_pv:
        cdir = pv_dir / cname
        cdir.mkdir(parents=True)
        for idx in range(10):
            Image.new("RGB", (64, 64), color=(20, 140, 20)).save(cdir / f"img_{idx}.png")

    for pd_name in ["Apple Scab Leaf", "Potato leaf early blight", "Unrelated Random Weed"]:
        cdir = pd_dir / pd_name
        cdir.mkdir(parents=True)
        for idx in range(3):
            Image.new("RGB", (64, 64), color=(30, 150, 30)).save(cdir / f"pd_{idx}.png")

    collected = collect_samples(str(pv_dir), plantdoc_dir=str(pd_dir), holdout_classes=["Grape___Black_rot"])
    assert len(collected["class_names"]) == 2
    assert len(collected["ood_unseen"]) == 10
    assert len(collected["plantdoc_test"]) == 6
    assert "Unrelated Random Weed" in collected["plantdoc_skipped"]

    splits = stratified_split(
        collected["class_names"],
        collected["samples_by_class"],
        seed=42,
        seen_catalog_ids=collected["seen_catalog_ids"],
    )
    train_paths = {x["path"] for x in splits["train"]}
    val_paths = {x["path"] for x in splits["val"]}
    cal_paths = {x["path"] for x in splits["calibration"]}
    test_paths = {x["path"] for x in splits["test"]}

    assert len(train_paths) > 0 and len(val_paths) > 0 and len(cal_paths) > 0 and len(test_paths) > 0
    assert train_paths.isdisjoint(val_paths)
    assert train_paths.isdisjoint(cal_paths)
    assert train_paths.isdisjoint(test_paths)
    assert val_paths.isdisjoint(cal_paths)
    assert val_paths.isdisjoint(test_paths)
    assert cal_paths.isdisjoint(test_paths)


def test_conformal_calibration_and_ood_evaluation():
    cal_probs = np.array([
        [0.92, 0.05, 0.03],
        [0.10, 0.85, 0.05],
        [0.15, 0.25, 0.60],
        [0.88, 0.07, 0.05],
        [0.05, 0.90, 0.05],
        [0.20, 0.15, 0.65],
        [0.80, 0.15, 0.05],
        [0.08, 0.82, 0.10],
        [0.12, 0.18, 0.70],
        [0.75, 0.20, 0.05],
    ])
    cal_labels = np.array([0, 1, 2, 0, 1, 2, 0, 1, 2, 0])
    conf_cfg = calibrate_conformal_prediction(cal_probs, cal_labels, alpha=0.10)
    assert 0.0 < conf_cfg["conformal_prob_threshold"] <= 1.0

    cov = evaluate_conformal_metrics(cal_probs, cal_labels.tolist(), conf_cfg["conformal_prob_threshold"], target_coverage=0.90)
    assert cov["empirical_coverage"] >= 0.90
    assert cov["avg_set_size"] >= 1.0

    val_logits = np.array([[4.0, 0.1, 0.1], [0.2, 3.9, 0.1], [0.1, 0.2, 4.1], [3.5, 0.3, 0.2]])
    val_probs = np.exp(val_logits) / np.sum(np.exp(val_logits), axis=1, keepdims=True)
    ood_cfg = calibrate_ood_thresholds(val_logits, val_probs, false_reject_rate=0.05)

    ood_logits = np.array([[0.2, 0.1, 0.0], [-0.5, -0.4, -0.6]])
    ood_probs = np.exp(ood_logits) / np.sum(np.exp(ood_logits), axis=1, keepdims=True)
    ood_metrics = evaluate_ood_metrics(
        val_logits, val_probs, ood_logits, ood_probs, ood_cfg["ood_msp_threshold"], ood_cfg["ood_energy_threshold"]
    )
    assert ood_metrics["ood_rejection_rate"] >= 0.5
    assert ood_metrics["seen_false_rejection_rate"] <= 0.5


def test_vit_inference_conformal_and_ood_with_mock_session(tmp_path, monkeypatch):
    from PIL import Image

    dummy_onnx = tmp_path / "mock_vit.onnx"
    dummy_onnx.write_bytes(b"mock-onnx")
    meta_file = tmp_path / "mock_meta.json"
    meta_file.write_text(
        json.dumps(
            {
                "architecture": "deit_tiny_patch16_224",
                "num_classes": 3,
                "idx_to_catalog_id": {"0": "0", "1": "20", "2": "30"},
                "image_size": 224,
                "mean": [0.485, 0.456, 0.406],
                "std": [0.229, 0.224, 0.225],
                "conformal_prob_threshold": 0.25,
                "target_coverage": 0.90,
                "ood_msp_threshold": 0.70,
                "ood_energy_threshold": -1.5,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("VIT_ONNX_PATH", str(dummy_onnx))
    monkeypatch.setenv("VIT_METADATA_PATH", str(meta_file))

    leaf_img = tmp_path / "green_leaf.png"
    arr = np.zeros((160, 160, 3), dtype=np.uint8)
    arr[:, :, 1] = 150
    arr[20:140:3, 20:140:3, 0] = 90
    Image.fromarray(arr).save(leaf_img)

    class _FakeInput:
        name = "pixel_values"

    class _FakeSession:
        def __init__(self, logits_vec):
            self.logits_vec = np.asarray(logits_vec, dtype=np.float32).reshape(1, 3)

        def get_inputs(self):
            return [_FakeInput()]

        def run(self, _out, _feed):
            att = np.random.rand(1, 3, 197, 197).astype(np.float32)
            return [self.logits_vec, att]

    # Case 1: Flat uniform logits -> OOD rejected, asks farmer to consult officer
    with patch("vit_inference._get_session", return_value=_FakeSession([0.1, 0.1, 0.1])):
        res_ood = diagnose_leaf_vit(str(leaf_img), lang="en")
        assert res_ood["ood_rejected"] is True
        assert res_ood["diagnosis_state"] == "ood_rejected"
        assert res_ood["consult_officer"] is True
        assert "consult an agricultural officer" in res_ood["diagnosis_message"]
        assert len(res_ood["prediction_set"]) >= 1

    # Case 2: Peaked logits on class 0 (Apple Scab) -> high confidence + attention overlay
    with patch("vit_inference._get_session", return_value=_FakeSession([6.0, -1.0, -1.0])):
        res_ok = diagnose_leaf_vit(str(leaf_img), lang="en", registered_crop="Apple")
        assert res_ok["ood_rejected"] is False
        assert res_ok["diagnosis_state"] == "high"
        assert res_ok["attention_map_available"] is True
        assert len(res_ok["prediction_set"]) == 1


def test_evaluate_pipeline_smoke_test_outputs_in_tmp_results(tmp_path):
    from PIL import Image

    img_a = tmp_path / "a.png"
    img_b = tmp_path / "b.png"
    img_pd = tmp_path / "pd.png"
    img_ood = tmp_path / "ood.png"
    for p in (img_a, img_b, img_pd, img_ood):
        Image.new("RGB", (64, 64), color=(20, 120, 20)).save(p)

    manifest_path = tmp_path / "split_manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "seed": 42,
                "is_smoke_test": True,
                "class_names": ["Apple___Apple_scab", "Potato___Early_blight"],
                "idx_to_catalog_id": {"0": "0", "1": "1"},
                "splits": {
                    "train": [],
                    "val": [],
                    "calibration": [],
                    "test": [
                        {"path": str(img_a), "label_idx": 0},
                        {"path": str(img_b), "label_idx": 1},
                    ],
                },
                "plantdoc_test": [{"path": str(img_pd), "label_idx": 0}],
                "ood_unseen": [{"path": str(img_ood), "catalog_id": 2}],
            }
        ),
        encoding="utf-8",
    )
    meta_path = tmp_path / "vit_metadata.json"
    meta_path.write_text(
        json.dumps(
            {
                "architecture": "deit_tiny_smoke",
                "is_smoke_test": True,
                "conformal_prob_threshold": 0.40,
                "target_coverage": 0.90,
                "ood_msp_threshold": 0.70,
                "ood_energy_threshold": -1.5,
            }
        ),
        encoding="utf-8",
    )

    def _mock_vit(path):
        if path == str(img_a):
            return np.array([4.0, 0.0])
        if path == str(img_b):
            return np.array([0.0, 4.0])
        if path == str(img_pd):
            return np.array([2.5, 1.0])
        return np.array([0.1, 0.1])

    def _mock_cnn(path):
        return np.array([3.0, 0.5])

    out_dir = tmp_path / "results"
    report = run_evaluation(
        split_manifest_path=str(manifest_path),
        vit_onnx_path=str(tmp_path / "unused.onnx"),
        vit_meta_path=str(meta_path),
        output_dir=str(out_dir),
        vit_predict=_mock_vit,
        cnn_predict=_mock_cnn,
        cnn_name="mock_cnn",
        smoke_test=True,
    )
    assert "SMOKE TEST" in report["status"]
    assert report["plantvillage_test"]["vit"]["accuracy"] == 1.0
    assert report["plantdoc_test"]["vit"]["accuracy"] == 1.0
    assert report["lab_vs_field_gap"] is not None
    assert report["ood_evaluation"]["ood_rejection_rate"] == 1.0
    assert (out_dir / "vit_vs_cnn.csv").exists()
    assert (out_dir / "coverage_report.json").exists()
    assert (out_dir / "confusion_matrix_plantvillage.png").exists()
    assert (out_dir / "confusion_matrix_plantdoc.png").exists()


def test_photo_query_removed(client):
    rules = {r.rule for r in app_module.app.url_map.iter_rules()}
    assert "/api/photo-query" not in rules
    assert client.get("/api/photo-query").status_code == 404
    assert client.post("/api/photo-query").status_code in {404, 405}


# ---------------------------------------------------------------------------
# Phase 2 Tests: Adaptive Keypad Diagnosis, EIG, Noise, Baseline, Simulation
# ---------------------------------------------------------------------------

def test_symptom_table_catalog_alignment_and_question_consistency():
    import csv as py_csv, io

    csv_path = os.path.join(REPO_ROOT, "data", "symptom_table.csv")
    raw_lines = open(csv_path, encoding="utf-8").read().splitlines()
    assert any("expert" in ln.lower() for ln in raw_lines[:5] if ln.startswith("#"))

    table = load_symptom_table(csv_path, use_cache=False)
    catalog = json.load(open(os.path.join(REPO_ROOT, "api", "disease_catalog.json"), encoding="utf-8"))
    assert len(table) >= 5
    for crop, cd in table.items():
        assert any("healthy" in d.lower() for d in cd["diseases"]), f"{crop} missing healthy baseline"
        for d, cid in cd["catalog_ids"].items():
            assert cid in catalog
        for d, qmap in cd["likelihoods"].items():
            for qid, probs in qmap.items():
                assert sum(probs) == pytest.approx(1.0, abs=1e-6)

    # Ensure identical wording across diseases sharing (crop, question_id)
    non_comment = [ln for ln in raw_lines if ln.strip() and not ln.lstrip().startswith("#")]
    grouped_text = {}
    for row in py_csv.DictReader(io.StringIO("\n".join(non_comment))):
        key = (row["crop"].strip(), row["question_id"].strip())
        sig = (
            row["question_en"].strip(),
            row["question_te"].strip(),
            row["opt1_en"].strip(),
            row["opt2_en"].strip(),
            row["opt3_en"].strip(),
            row["opt1_te"].strip(),
            row["opt2_te"].strip(),
            row["opt3_te"].strip(),
        )
        if key in grouped_text:
            assert grouped_text[key] == sig, f"Mismatched question/option wording for {key}"
        grouped_text[key] = sig


def test_adaptive_posterior_sum_eig_noise_dont_know_and_stopping(tmp_path):
    toy_csv = tmp_path / "toy_symptom.csv"
    toy_csv.write_text(
        "# EXPERT VERIFICATION REQUIRED\n"
        "crop,catalog_id,disease,question_id,question_en,question_te,opt1_en,opt1_te,opt2_en,opt2_te,opt3_en,opt3_te,p_opt1,p_opt2,p_opt3,source_note\n"
        "Potato,20,Potato___Early_blight,q_flat,Flat Q,Flat TE,A,A,B,B,C,C,0.34,0.33,0.33,toy\n"
        "Potato,21,Potato___Late_blight,q_flat,Flat Q,Flat TE,A,A,B,B,C,C,0.33,0.34,0.33,toy\n"
        "Potato,22,Potato___healthy,q_flat,Flat Q,Flat TE,A,A,B,B,C,C,0.33,0.33,0.34,toy\n"
        "Potato,20,Potato___Early_blight,q_sharp,Sharp Q,Sharp TE,Rings,R,Wet,W,Clean,C,0.92,0.04,0.04,toy\n"
        "Potato,21,Potato___Late_blight,q_sharp,Sharp Q,Sharp TE,Rings,R,Wet,W,Clean,C,0.04,0.92,0.04,toy\n"
        "Potato,22,Potato___healthy,q_sharp,Sharp Q,Sharp TE,Rings,R,Wet,W,Clean,C,0.04,0.04,0.92,toy\n",
        encoding="utf-8",
    )
    table = load_symptom_table(str(toy_csv), use_cache=False)
    crop_data = table["Potato"]

    # 1. Information gain must pick q_sharp over uninformative q_flat
    state, first_prompt = start_adaptive_interview(
        "Potato", table_path=str(toy_csv), noise_rate=0.05, confidence_threshold=0.75, min_questions=1, max_questions=5
    )
    assert state["current_question_id"] == "q_sharp"
    assert "4 if you don't know" in first_prompt

    # Verify EIG numerical ordering directly
    eig_sharp = expected_information_gain(state["posteriors"], crop_data, "q_sharp", noise_rate=0.05)
    eig_flat = expected_information_gain(state["posteriors"], crop_data, "q_flat", noise_rate=0.05)
    assert eig_sharp > eig_flat + 0.5

    # 2. Posterior sum == 1.0 and noise_rate moderates confidence without collapsing to 0
    post_zero, _ = update_posterior(state["posteriors"], crop_data, "q_sharp", "1", noise_rate=0.0)
    post_noisy, _ = update_posterior(state["posteriors"], crop_data, "q_sharp", "1", noise_rate=0.25)
    assert sum(post_zero.values()) == pytest.approx(1.0)
    assert sum(post_noisy.values()) == pytest.approx(1.0)
    assert post_zero["Potato___Early_blight"] > post_noisy["Potato___Early_blight"] > 0.5
    assert min(post_noisy.values()) > 0.0

    # 3. "Don't know" ('4') preserves uniform posterior & refers to officer if no informative answers
    dk_state, dk_prompt = start_adaptive_interview(
        "Potato", table_path=str(toy_csv), noise_rate=0.05, confidence_threshold=0.75, min_questions=1, max_questions=5
    )
    dk_state, _, finished1, _ = step_adaptive_interview(dk_state, "4")
    assert finished1 is False
    assert all(p == pytest.approx(1.0 / 3.0) for p in dk_state["posteriors"].values())
    dk_state, _, finished2, dk_outcome = step_adaptive_interview(dk_state, "4")
    assert finished2 is True
    assert dk_outcome["refer_to_officer"] is True
    assert dk_outcome["is_estimate"] is True

    # 4. Confident early stopping on sharp discriminating answer ('1' -> Early blight)
    st_fast, _, fin_fast, out_fast = step_adaptive_interview(state, "1")
    assert fin_fast is True
    assert out_fast["predicted_disease"] == "Potato___Early_blight"
    assert out_fast["questions_asked"] == 1
    assert out_fast["refer_to_officer"] is False


def test_ivr_adaptive_and_baseline_simulator_runs(client, monkeypatch):
    # Test adaptive path (Telugu, Potato crop -> answers -> finish + SMS + call_log)
    with patch("sms_gateway.send_sms", return_value={"status": "mocked_sms"}) as mock_sms, patch(
        "index._safe_ivr_audio", return_value=None
    ):
        s0 = client.post("/api/ivr/web/start", json={"mode": "adaptive"}).get_json()
        assert s0["mode"] == "adaptive"
        sid = s0["session_sid"]

        # Select Telugu ('2')
        s_lang = client.post(
            "/api/ivr/web/step",
            json={"session_sid": sid, "digit": "2", "phone": "9876501234", "lat": 17.72, "lon": 83.30},
        ).get_json()
        assert s_lang["language"] == "te"
        assert "బంగాళదుంప" in s_lang["text"]

        # Select Potato ('2') -> gets 1st adaptive Telugu symptom question
        s_crop = client.post("/api/ivr/web/step", json={"session_sid": sid, "digit": "2"}).get_json()
        assert s_crop["is_finished"] is False
        assert "తెలియదు కోసం 4" in s_crop["text"]

        # Answer adaptive questions until completion (max 5 turns)
        final_resp = None
        for ans in ["2", "2", "2", "2", "2"]:
            r = client.post("/api/ivr/web/step", json={"session_sid": sid, "digit": ans}).get_json()
            final_resp = r
            if r["is_finished"]:
                break

        assert final_resp is not None and final_resp["is_finished"] is True
        assert "అంచనా" in final_resp["text"]
        assert final_resp["adaptive"]["questions_asked"] <= 5
        assert mock_sms.called

        # Verify Twilio TwiML repeats prompt once (<Gather> appears twice)
        with app_module.app.test_request_context(base_url="http://127.0.0.1:5000"):
            with patch("ivr_flow.synthesize_speech", side_effect=RuntimeError("offline")):
                twiml = ivr_flow.get_twilio_response(sid, "Short question?", is_finished=False)
                assert twiml.count("<Gather") == 2

    logs = storage.list_call_logs(limit=5)
    assert any(row["type"] == "ivr_adaptive" for row in logs)

    # Test fixed baseline selectable via IVR_MODE env flag
    monkeypatch.setenv("IVR_MODE", "fixed_baseline")
    assert ivr_flow.get_default_ivr_mode() == "fixed_baseline"
    s_base = client.post("/api/ivr/web/start", json={}).get_json()
    assert s_base["mode"] == "fixed_baseline"
    b_sid = s_base["session_sid"]
    step1 = client.post("/api/ivr/web/step", json={"session_sid": b_sid, "digit": "1"}).get_json()
    assert step1["mode"] == "fixed_baseline"
    assert "Rice" in step1["text"]


def test_evaluate_adaptive_simulation_outputs(tmp_path):
    out_dir = tmp_path / "results_adaptive"
    report = evaluate_simulated_farmers(
        farmers_per_disease=3,
        seeds=(42, 43),
        output_dir=str(out_dir),
    )
    assert report["simulated_farmers"] is True
    for rate_key in ("0%", "10%", "20%"):
        assert rate_key in report["wrong_rates"]
        assert "adaptive_eig" in report["wrong_rates"][rate_key]
        assert "fixed_order_baseline" in report["wrong_rates"][rate_key]
        assert "top1_acc_std" in report["wrong_rates"][rate_key]["adaptive_eig"]

    csv_text = (out_dir / "adaptive_vs_baseline.csv").read_text(encoding="utf-8")
    assert "SIMULATED FARMERS ONLY" in csv_text.splitlines()[0]
    assert (out_dir / "adaptive_eval_report.json").exists()
    assert (out_dir / "adaptive_eval_plot.png").exists()


# ---------------------------------------------------------------------------
# Phase 3 Tests: Grounded RAG, Guardrails, KCC Loader, Eval, Local-Crop TODO
# ---------------------------------------------------------------------------

def test_advisory_rag_citations_no_source_and_last_resort_fallback(tmp_path, monkeypatch):
    import rag_engine

    empty_vdir = tmp_path / "empty_vs"
    monkeypatch.setattr(rag_engine, "VECTOR_STORE_DIR", str(empty_vdir))
    reset_rag_cache()

    # Empty store -> honest "no reliable source" in EN and TE
    with patch("advisory._client", None):
        no_src_en = advisory.generate_advisory(transcript="How to cure unknown blight?", lang="en")
        assert no_src_en["source_mode"] == "no_reliable_source"
        assert "no reliable source" in no_src_en["advisory_text"].lower()
        assert no_src_en["citations"] == []

        no_src_te = advisory.generate_advisory(transcript="తెగులు మందు ఏమిటి?", lang="te")
        assert no_src_te["source_mode"] == "no_reliable_source"
        assert "విశ్వసనీయ ఆధారం" in no_src_te["advisory_text"]

        fb_res = advisory.generate_advisory(transcript="rice blast spots on leaves", lang="en", allow_kb_fallback=True)
        assert fb_res["source_mode"] == "last_resort_static_fallback"
        assert "LAST-RESORT STATIC FALLBACK" in fb_res["advisory_text"]

    # Index synthetic PDF -> cited RAG response + fallback embedding backend recorded
    k_dir = tmp_path / "k_synth"
    v_dir = tmp_path / "v_synth"
    k_dir.mkdir()
    pdf_path = k_dir / "rice_blast_icar.pdf"
    doc = fitz.open()
    p1 = doc.new_page()
    p1.insert_text((72, 72), "ICAR Rice Blast: Spray Tricyclazole 75 WP at 0.6 grams per litre on spindle lesions.")
    doc.save(str(pdf_path))
    doc.close()

    ingest_pdfs(knowledge_dir=str(k_dir), vector_dir=str(v_dir), chunk_size=400, overlap=50)
    monkeypatch.setattr(rag_engine, "VECTOR_STORE_DIR", str(v_dir))
    monkeypatch.setattr(rag_engine, "KNOWLEDGE_DIR", str(k_dir))
    reset_rag_cache()

    with patch("advisory._client", None):
        rag_adv = advisory.generate_advisory(transcript="How to treat Rice Blast with Tricyclazole?", lang="en")
        assert rag_adv["rag_used"] is True
        assert rag_adv["source_mode"] == "rag"
        assert rag_adv["citations"][0]["source"] == "rice_blast_icar.pdf"
        assert rag_adv["citations"][0]["page"] == 1
        assert rag_adv["embedding_backend"]


def test_pesticide_dose_guardrails():
    from rag_engine import CONFIRM_OFFICER_LINE_EN, CONFIRM_OFFICER_LINE_TE, enforce_pesticide_guardrails

    chunks = [{"source": "guide.pdf", "page": 3, "text": "Apply Neem oil 5 ml/l on tomato spider mites."}]
    ok_guard = enforce_pesticide_guardrails("Spray Neem oil 5 ml/l on affected leaves.", chunks, lang="en")
    assert ok_guard["guardrail_triggered"] is True
    assert ok_guard["unverified_doses_removed"] is False
    assert "5 ml/l" in ok_guard["text"]
    assert "guide.pdf" in ok_guard["text"]
    assert CONFIRM_OFFICER_LINE_EN in ok_guard["text"]

    bad_guard = enforce_pesticide_guardrails("Spray Neem oil 45 ml/l immediately.", chunks, lang="te")
    assert bad_guard["guardrail_triggered"] is True
    assert bad_guard["unverified_doses_removed"] is True
    assert "45 ml/l" not in bad_guard["text"]
    assert CONFIRM_OFFICER_LINE_TE in bad_guard["text"]


def test_kcc_loader_ap_telangana_filter_and_separate_collection(tmp_path):
    kcc_dir = tmp_path / "kcc"
    vec_dir = tmp_path / "vec"
    kcc_dir.mkdir()
    csv_file = kcc_dir / "kcc_sample.csv"
    csv_file.write_text(
        "StateName,DistrictName,Crop,QueryText,KccAns\n"
        "Andhra Pradesh,Guntur,Chilli,Leaves curling upward with thrips on chilli crop,Spray Fipronil 2 ml/l or yellow sticky traps.\n"
        "Telangana,Warangal,Cotton,Pink bollworm larvae inside cotton bolls,Install pheromone traps 8 per acre and remove rosettes.\n"
        "Punjab,Ludhiana,Wheat,Yellow rust stripes on wheat leaves,Spray propiconazole.\n"
        "Maharashtra,Pune,Onion,Purple blotch spots,Spray mancozeb.\n",
        encoding="utf-8",
    )

    parsed = load_kcc_rows(str(kcc_dir))
    assert parsed["total_rows"] == 4
    assert parsed["filtered_out"] == 2
    assert len(parsed["rows"]) == 2
    assert {r["state"] for r in parsed["rows"]} == {"Andhra Pradesh", "Telangana"}

    ing = ingest_kcc_rows(parsed["rows"], vector_dir=str(vec_dir))
    assert ing["status"] == "ok"
    assert ing["rows_indexed"] == 2
    assert ing["embedding_model"]

    import rag_engine
    res = rag_engine.retrieve_knowledge("chilli leaves curling thrips fipronil", top_k=2, min_similarity=0.05, vector_dir=str(vec_dir))
    assert res["found"] is True
    assert res["chunks"][0]["collection"] == "kcc"
    assert "kcc_sample.csv" in res["chunks"][0]["source"]


def test_evaluate_rag_heldout_split_excludes_index_and_ood_rate(tmp_path):
    kcc_dir = tmp_path / "kcc"
    out_dir = tmp_path / "results_rag"
    kcc_dir.mkdir()
    csv_file = kcc_dir / "kcc_eval.csv"
    rows_csv = [
        "StateName,DistrictName,Crop,QueryText,KccAns",
        "Andhra Pradesh,Guntur,Paddy,Blast spindle spots on paddy rice leaves,Spray Tricyclazole 0.6 g/l for rice blast management.",
        "Andhra Pradesh,Krishna,Paddy,Brown plant hopper hopperburn in paddy field,Drain field and spray Imidacloprid 0.3 ml/l at base.",
        "Telangana,Nalgonda,Paddy,Leaf folder rolled leaves in paddy rice,Spray Chlorantraniliprole 0.3 ml/l on paddy foliage.",
        "Andhra Pradesh,Kurnool,Groundnut,Tikka circular dark leaf spots on groundnut,Spray Mancozeb 2.5 g/l for tikka leaf spot.",
        "Telangana,Mahabubnagar,Groundnut,Yellow orange rust pustules under groundnut leaf,Spray Hexaconazole 2 ml/l for groundnut rust.",
        "Telangana,Adilabad,Cotton,Pink bollworm damage in cotton flowers and bolls,Set up pheromone traps and spray neem oil for bollworm.",
        "Andhra Pradesh,Prakasam,Chilli,Thrips upward leaf curl in chilli crop,Install blue sticky traps and spray Fipronil 2 ml/l.",
        "Andhra Pradesh,Anantapur,Groundnut,Stem rot white mycelium at groundnut collar,Drench soil near collar with Carbendazim 1 g/l.",
        "Telangana,Khammam,Chilli,Fruit rot anthracnose sunken spots on chilli pods,Spray Azoxystrobin 1 ml/l on chilli fruits.",
        "Andhra Pradesh,Nellore,Tomato,Concentric brown rings on tomato early blight,Spray Mancozeb 2.5 g/l on lower tomato leaves.",
    ]
    csv_file.write_text("\n".join(rows_csv) + "\n", encoding="utf-8")

    report = run_rag_evaluation(
        kcc_dir=str(kcc_dir),
        seed=42,
        holdout_fraction=0.30,
        min_similarity=0.05,
        output_dir=str(out_dir),
    )
    assert report["overlap_between_index_and_holdout"] == 0
    assert report["held_out_pairs_count"] >= 2
    assert report["embedding_backend"]
    assert 0.0 <= report["hit_at_1"] <= report["hit_at_3"] <= report["hit_at_5"] <= 1.0
    assert 0.0 <= report["ood_no_source_rate"] <= 1.0
    if report["is_fallback_embedding"]:
        assert "FALLBACK EMBEDDING, not representative" in report["status"]
        csv_head = (out_dir / "rag_eval_summary.csv").read_text(encoding="utf-8").splitlines()[0]
        assert "FALLBACK EMBEDDING, not representative" in csv_head


def test_local_crop_disabled_structure_and_ivr_menu(tmp_path):
    todo_path = os.path.join(REPO_ROOT, "data", "local_crops_todo.json")
    todo_data = json.load(open(todo_path, encoding="utf-8"))
    pending_names = {item["crop"] for item in todo_data["pending_local_crops"]}
    assert {"Paddy (Rice)", "Groundnut", "Cotton", "Chilli"}.issubset(pending_names)
    assert all(item["enabled"] is False for item in todo_data["pending_local_crops"])

    # Verify disabled rows in a symptom CSV are ignored and excluded from IVR crop menu
    csv_disabled = tmp_path / "symptom_with_disabled.csv"
    csv_disabled.write_text(
        "# TODO: Rice disabled until PDF exists\n"
        "crop,catalog_id,disease,question_id,question_en,question_te,opt1_en,opt1_te,opt2_en,opt2_te,opt3_en,opt3_te,p_opt1,p_opt2,p_opt3,source_note,enabled,verification_status\n"
        "Potato,20,Potato___Early_blight,q1,Q,Q,A,A,B,B,C,C,0.8,0.1,0.1,src,true,catalog_baseline\n"
        "Paddy,UNVERIFIED_1,Rice_Blast,q1,Q,Q,A,A,B,B,C,C,0.8,0.1,0.1,PENDING,false,UNVERIFIED - needs expert review\n",
        encoding="utf-8",
    )
    loaded = load_symptom_table(str(csv_disabled), use_cache=False)
    assert "Potato" in loaded
    assert "Paddy" not in loaded

    # Production IVR crop menu must only contain enabled crops
    menu = ivr_flow.get_adaptive_crop_menu()
    assert set(menu.values()) == {"Tomato", "Potato", "Corn", "Grape", "Apple"}


def test_vit_missing_model_honest_response(client, tmp_path, monkeypatch):
    missing_onnx = str(tmp_path / "does_not_exist.onnx")
    monkeypatch.setenv("VIT_ONNX_PATH", missing_onnx)

    status_resp = client.get("/api/vit-status")
    assert status_resp.status_code == 200
    assert status_resp.get_json()["model_ready"] is False

    img_path = os.path.join(REPO_ROOT, "api", "test_leaf.jpg")
    with open(img_path, "rb") as f:
        resp = client.post(
            "/api/vit-diagnose",
            data={"image": (f, "leaf.jpg"), "lang": "en", "registered_crop": "Tomato"},
            content_type="multipart/form-data",
        )
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["model_ready"] is False
    assert body["diagnosis_state"] == "model_unavailable"
    assert body["confidence"] is None


def test_vit_attention_overlay_and_crop_compatibility():
    att = np.random.rand(1, 3, 197, 197).astype(np.float32)
    orig = np.full((64, 64, 3), 120, dtype=np.uint8)
    url = _build_attention_overlay(att, orig)
    assert url is not None and url.startswith("data:image/png;base64,")
    assert _is_crop_compatible("Maize", "Corn") is True
    assert _is_crop_compatible("Apple", "Potato") is False


def test_evaluate_metrics_computation():
    y_true = [0, 0, 1, 1, 2]
    y_pred = [0, 1, 1, 1, 2]
    metrics = compute_classification_metrics(y_true, y_pred, num_classes=3)
    assert metrics["accuracy"] == 0.8
    assert metrics["total_samples"] == 5
    assert len(metrics["confusion_matrix"]) == 3


def test_rag_pdf_ingestion_and_citations(tmp_path, monkeypatch):
    k_dir = tmp_path / "knowledge"
    v_dir = tmp_path / "vector_store"
    k_dir.mkdir()

    pdf_path = k_dir / "angrau_rice_guide.pdf"
    doc = fitz.open()
    page1 = doc.new_page()
    page1.insert_text((72, 72), "ANGRAU Rice Blast Advisory: Apply Tricyclazole 75 WP at 0.6 grams per litre when spindle spots appear.")
    page2 = doc.new_page()
    page2.insert_text((72, 72), "Seed treatment with Pseudomonas fluorescens at 10 grams per kg protects paddy seedlings.")
    doc.save(str(pdf_path))
    doc.close()

    res = ingest_pdfs(knowledge_dir=str(k_dir), vector_dir=str(v_dir), chunk_size=400, overlap=50)
    assert res["status"] == "ok"
    assert res["pdfs_ingested"] == 1
    assert res["chunks_indexed"] >= 2

    import rag_engine
    monkeypatch.setattr(rag_engine, "VECTOR_STORE_DIR", str(v_dir))
    monkeypatch.setattr(rag_engine, "KNOWLEDGE_DIR", str(k_dir))
    reset_rag_cache()

    q_hit = retrieve_knowledge("How to treat rice blast with Tricyclazole?", top_k=2, min_similarity=0.1)
    assert q_hit["found"] is True
    assert q_hit["chunks"][0]["source"] == "angrau_rice_guide.pdf"
    assert q_hit["chunks"][0]["page"] in {1, 2}

    q_miss = retrieve_knowledge("Quantum computing rocket propulsion physics", top_k=2, min_similarity=0.6)
    assert q_miss["found"] is False


def test_mandi_forecast_metrics_and_endpoint(client):
    train_y = np.array([2200, 2220, 2210, 2240, 2260], dtype=np.float64)
    test_y = np.array([2280, 2300, 2290], dtype=np.float64)
    naive = naive_persistence_forecast(train_y, test_y)
    m = compute_forecast_metrics(test_y, naive)
    assert m["mae"] > 0 and m["mape_pct"] > 0

    resp = client.get("/api/mandi-forecast?crop=Rice&days=14&lang=te")
    assert resp.status_code == 200
    body = resp.get_json()
    assert len(body["forecast"]) == 14
    assert body["best_sell_estimate"]["is_estimate"] is True
    assert "అంచనా" in body["best_sell_estimate"]["message"]


def test_disease_risk_rules_and_high_sms_alert(client):
    fake_weather = {
        "weather": {"temp_c": 26.0, "humidity": 88.0},
        "forecast": [
            {"date": "2026-12-15", "rain_mm": 22.0, "rain_prob": 85},
            {"date": "2026-12-16", "rain_mm": 18.0, "rain_prob": 80},
            {"date": "2026-12-17", "rain_mm": 15.0, "rain_prob": 75},
        ],
        "source": "Open-Meteo (live API)",
    }
    with patch("disease_risk.get_weather_alert", return_value=fake_weather):
        res_en = evaluate_disease_risk(16.5, 80.6, crop="Rice", lang="en", phone="9876543210", send_sms_if_high=True)
        assert res_en["overall_risk"] == "High"
        assert res_en["weather_mode"] == "live"
        assert res_en["alerts"][0]["advice_en"]
        assert res_en["alerts"][0]["advice_te"]
        assert res_en["sms_dispatch"] is not None

    with patch("disease_risk.get_weather_alert", return_value=fake_weather):
        resp = client.get("/api/disease-risk-alert?lat=16.5&lon=80.6&crop=Tomato&lang=te")
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["overall_risk"] in {"Low", "Medium", "High"}
        assert len(body["alerts"]) >= 1


def test_existing_core_routes_regression(client):
    assert client.get("/").status_code == 200
    assert client.get("/api/market-price?crop=Rice&location=Nellore,Andhra%20Pradesh").status_code == 200
    assert client.post("/api/ivr/web/start", json={}).status_code == 200


# ---------------------------------------------------------------------------
# Phase 4 Tests: Worker, Proactive Call Flow (1/2/3/9), ASR Q&A, Follow-ups
# ---------------------------------------------------------------------------

def test_worker_opt_in_quiet_hours_cooldown_and_dry_run(monkeypatch):
    from datetime import datetime, timezone, timedelta
    from unittest.mock import MagicMock
    import worker

    ist = timezone(timedelta(hours=5, minutes=30))
    daytime_ist = datetime(2026, 12, 16, 10, 30, tzinfo=ist)
    night_ist = datetime(2026, 12, 16, 22, 30, tzinfo=ist)

    # Seed farmers: 1 eligible Rice, 1 opt_in=False Rice, 1 consent=False Rice, 1 eligible unmatched Wheat
    storage.upsert_farmer("9000000001", {"name": "Eligible", "crop_type": "Rice", "preferred_language": "te", "consent": True, "opt_in": True})
    storage.upsert_farmer("9000000002", {"name": "OptedOut", "crop_type": "Rice", "preferred_language": "en", "consent": True, "opt_in": False})
    storage.upsert_farmer("9000000003", {"name": "NoConsent", "crop_type": "Rice", "preferred_language": "en", "consent": False, "opt_in": True})
    storage.upsert_farmer("9000000004", {"name": "UnmatchedCrop", "crop_type": "Saffron", "preferred_language": "en", "consent": True, "opt_in": True})

    fake_weather = {
        "weather": {"temp_c": 26.0, "humidity": 90.0},
        "forecast": [
            {"date": "2026-12-16", "rain_mm": 25.0, "rain_prob": 90},
            {"date": "2026-12-17", "rain_mm": 20.0, "rain_prob": 85},
            {"date": "2026-12-18", "rain_mm": 15.0, "rain_prob": 80},
        ],
        "source": "Open-Meteo (mocked)",
    }

    with patch("disease_risk.get_weather_alert", return_value=fake_weather):
        # 1. Dry-run writes nothing
        dry = worker.run_daily_alert_job(dry_run=True, now_dt=daytime_ist)
        assert dry["dry_run"] is True
        assert dry["called_count"] == 1
        assert dry["called"][0]["phone"] == "+919000000001"
        assert dry["excluded_non_consented"] == 2
        assert any("no_matching_disease_rule_for_crop:Saffron" in s["reason"] for s in dry["skipped"])
        assert storage.list_call_logs(limit=20) == []

        # 2. Quiet hours enforced at 22:30 IST
        quiet = worker.run_daily_alert_job(dry_run=False, now_dt=night_ist)
        assert quiet["status"] == "skipped_quiet_hours"
        assert storage.list_call_logs(limit=20) == []

        # 3. Simulation run logs simulated call for eligible farmer only
        sim = worker.run_daily_alert_job(dry_run=False, call_mode_override="simulation", now_dt=daytime_ist)
        assert sim["called_count"] == 1
        logs = storage.list_call_logs(limit=20)
        assert len(logs) == 1
        assert logs[0]["farmer"] == "+919000000001"
        assert logs[0]["simulated"] is True
        assert logs[0]["meta"]["simulated"] is True

        # 4. Cooldown dedupe prevents calling again immediately
        dup = worker.run_daily_alert_job(dry_run=False, call_mode_override="simulation", now_dt=daytime_ist)
        assert dup["called_count"] == 0
        assert any(s["reason"] == "cooldown_active" for s in dup["skipped"])

        # 5. Live call mode dispatches via Twilio client with PUBLIC_BASE_URL
        storage.upsert_farmer("9000000005", {"name": "LiveFarmer", "crop_type": "Tomato", "preferred_language": "en", "consent": True, "opt_in": True})
        monkeypatch.setenv("PUBLIC_BASE_URL", "https://demo.ngrok.io")
        mock_twilio = MagicMock()
        mock_twilio.calls.create.return_value = MagicMock(sid="CA_LIVE_123", status="queued")
        with patch("sms_gateway._client", mock_twilio), patch("sms_gateway._FROM_NUMBER", "+15005550006"):
            live_res = worker.run_daily_alert_job(dry_run=False, call_mode_override="live", now_dt=daytime_ist)
            assert live_res["called_count"] == 1
            assert mock_twilio.calls.create.called
            call_kwargs = mock_twilio.calls.create.call_args.kwargs
            assert "https://demo.ngrok.io/api/proactive/twilio/voice" in call_kwargs["url"]


def test_proactive_key_3_sms_key_9_opt_out_and_timeout(client):
    storage.upsert_farmer("9111111111", {"name": "Raju", "crop_type": "Rice", "preferred_language": "en", "consent": True, "opt_in": True})

    s0 = client.post(
        "/api/proactive/web/start",
        json={"phone": "9111111111", "crop": "Rice", "risk_level": "High", "language": "en"},
    ).get_json()
    assert s0["simulated"] is True
    assert "Press 1 for advice, 2 to ask a question, 3 for an SMS, 9 to stop" in s0["text"]
    sid = s0["session_sid"]

    # Key 1 -> returns grounded RAG / weather-rule estimate advice cleanly
    r1 = client.post("/api/proactive/web/step", json={"session_sid": sid, "digit": "1"}).get_json()
    assert r1["simulated"] is True
    assert r1["text"]

    # Key 3 -> sends SMS and flags call_log row as simulated
    with patch("sms_gateway.send_sms", return_value={"status": "mocked_sent", "sid": "SM_1"}) as mock_sms:
        r3 = client.post("/api/proactive/web/step", json={"session_sid": sid, "digit": "3"}).get_json()
        assert mock_sms.called
        assert r3["simulated"] is True
        assert r3["sms_result"]["status"] == "mocked_sent"

    # Key 9 -> immediately sets opt_in=False in DB
    r9 = client.post("/api/proactive/web/step", json={"session_sid": sid, "digit": "9"}).get_json()
    assert r9["opted_out"] is True
    assert r9["is_finished"] is True
    farmer_after = storage.get_farmer("9111111111")
    assert farmer_after["opt_in"] is False

    logs = storage.list_call_logs(limit=10)
    assert any(l["outcome"] == "sms_sent_key3" and l["simulated"] is True for l in logs)
    assert any(l["outcome"] == "opt_out_key9" and l["simulated"] is True for l in logs)

    # Test timeout repeat-once then end politely
    s_to = client.post("/api/proactive/web/start", json={"crop": "Tomato", "language": "te"}).get_json()
    to_sid = s_to["session_sid"]
    t1 = client.post("/api/proactive/web/step", json={"session_sid": to_sid, "digit": ""}).get_json()
    assert t1["is_finished"] is False
    t2 = client.post("/api/proactive/web/step", json={"session_sid": to_sid, "digit": ""}).get_json()
    assert t2["is_finished"] is True


def test_proactive_key_2_happy_and_empty_asr_paths(client):
    import io
    from unittest.mock import MagicMock
    storage.upsert_farmer("9222222222", {"name": "Sita", "crop_type": "Rice", "preferred_language": "en", "consent": True, "opt_in": True})
    s0 = client.post("/api/proactive/web/start", json={"phone": "9222222222", "crop": "Rice", "language": "en"}).get_json()
    sid = s0["session_sid"]

    # Press Key 2 -> enters awaiting_question state
    r2 = client.post("/api/proactive/web/step", json={"session_sid": sid, "digit": "2"}).get_json()
    assert r2["awaiting_question"] is True

    # Empty ASR transcript -> honest fallback offering keys 1/3/9, does NOT guess
    with patch("asr.transcribe_audio", return_value={"transcript": "", "language": "en"}):
        resp_empty = client.post(
            "/api/proactive/web/step",
            data={"session_sid": sid, "audio": (io.BytesIO(b"RIFFdummywav"), "empty.wav")},
            content_type="multipart/form-data",
        ).get_json()
        assert resp_empty["asr_failed"] is True
        assert "1 for advice" in resp_empty["text"]

    # Happy path via Twilio recording download + Whisper ASR + advisory + latency logging
    with app_module.app.test_request_context(base_url="https://demo.ngrok.io"):
        pass
    client.post("/api/proactive/web/step", json={"session_sid": sid, "digit": "2"})
    mock_http_resp = MagicMock()
    mock_http_resp.content = b"RIFF_FAKE_AUDIO"
    mock_http_resp.raise_for_status = lambda: None
    with patch("proactive_call.requests.get", return_value=mock_http_resp) as mock_get, patch(
        "asr.transcribe_audio", return_value={"transcript": "How to manage Rice Blast spots?", "language": "en"}
    ), patch(
        "advisory.generate_advisory",
        return_value={"advisory_text": "Drain excess water and spray Tricyclazole per label (Source: icar.pdf p.2).", "citations": [{"source": "icar.pdf", "page": 2}], "rag_used": True},
    ), patch("tts.synthesize_speech", return_value="/static/audio_replies/mock.mp3"):
        twiml_resp = client.post(
            f"/api/proactive/twilio/recording?session_sid={sid}",
            data={"RecordingUrl": "https://api.twilio.com/rec/RE123"},
        )
        assert twiml_resp.status_code == 200
        assert mock_get.called
        xml_txt = twiml_resp.get_data(as_text=True)
        assert "Tricyclazole" in xml_txt

    qa_logs = [l for l in storage.list_call_logs(limit=10) if l["type"] == "proactive_alert_qa"]
    assert qa_logs
    lat = qa_logs[0]["latency"]
    assert "stt_ms" in lat and "llm_ms" in lat and "tts_ms" in lat


def test_followup_scheduling_dedupe_and_reply(client):
    from datetime import datetime, timezone, timedelta
    import worker

    storage.upsert_farmer("9333333333", {"name": "Lakshmi", "crop_type": "Rice", "preferred_language": "en", "consent": True, "opt_in": True})
    four_days_ago = (datetime.now(timezone.utc) - timedelta(days=4)).isoformat()
    storage.log_call(
        farmer="9333333333",
        call_type="proactive_alert",
        risk="High",
        outcome="advice_key1",
        language="en",
        meta={"crop": "Rice", "disease": "Rice Blast", "simulated": True},
        simulated=True,
        time_iso=four_days_ago,
    )

    f1 = worker.run_followup_job(dry_run=False, call_mode_override="simulation")
    assert f1["dispatched_count"] == 1
    assert f1["dispatched"][0]["simulated"] is True

    # Running again immediately must not create duplicate followup
    f2 = worker.run_followup_job(dry_run=False, call_mode_override="simulation")
    assert f2["dispatched_count"] == 0

    # Reply 1 = Yes via API
    reply_resp = client.post(
        "/api/proactive/followup-reply",
        json={"phone": "9333333333", "reply": "1", "simulated": True},
    )
    assert reply_resp.status_code == 200
    fups = storage.list_followups(limit=10)
    assert len(fups) == 1
    assert fups[0]["status"] == "answered"
    assert fups[0]["improved"] is True
    assert fups[0]["simulated"] is True


def test_admin_run_alerts_requires_token(client, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "secret-admin-phase4")
    unauth = client.post("/api/admin/run-alerts", json={"dry_run": True})
    assert unauth.status_code == 401

    auth = client.post(
        "/api/admin/run-alerts",
        headers={"Authorization": "Bearer secret-admin-phase4"},
        json={"dry_run": True, "mode": "simulation", "ignore_quiet_hours": True},
    )
    assert auth.status_code == 200
    body = auth.get_json()
    assert "alerts" in body and "followups" in body
    assert body["alerts"]["dry_run"] is True


# ---------------------------------------------------------------------------
# Phase 5 Tests: Consent Timestamps, Twilio Security, Admin Dashboard & CSV,
#                Results Guard, ASR Eval, Honest Labels, All-Simulator Smoke
# ---------------------------------------------------------------------------

def test_consent_opt_in_timestamps_and_migrated_farmer_stays_opted_out(client):
    # Migrated farmer starts with consent=False, opt_in=False
    storage.upsert_farmer("9444444444", {"name": "Migrated", "crop_type": "Rice", "consent": False, "opt_in": False})
    # Editing crop without accepting consent keeps opt_in=False and consent=False
    resp_keep = client.post(
        "/api/farmer-profile",
        json={"phone": "9444444444", "crop_type": "Tomato"},
    )
    assert resp_keep.status_code == 200
    prof_keep = resp_keep.get_json()
    assert prof_keep["consent"] is False
    assert prof_keep["opt_in"] is False

    # Accepting consent + opt_in records distinct timestamps
    resp_in = client.post(
        "/api/farmer-profile",
        json={"phone": "9444444444", "consent": True, "opt_in": True},
    )
    prof_in = resp_in.get_json()
    assert prof_in["consent"] is True
    assert prof_in["opt_in"] is True
    assert prof_in["consent_timestamp"]
    assert prof_in["opt_in_timestamp"]

    # Toggling opt_in=False keeps consent=True while opting out alerts
    resp_out = client.post(
        "/api/farmer-profile",
        json={"phone": "9444444444", "opt_in": False},
    )
    prof_out = resp_out.get_json()
    assert prof_out["consent"] is True
    assert prof_out["opt_in"] is False


def test_twilio_webhook_signature_validation_403_and_skip_flags(client, monkeypatch):
    from twilio.request_validator import RequestValidator

    monkeypatch.setenv("CALL_MODE", "live")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "test_auth_token_12345")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://demo.ngrok.io")
    monkeypatch.setenv("SKIP_TWILIO_SIGNATURE_VALIDATION", "false")

    # Missing or forged signatures -> 403 on both /api/proactive/twilio/* and /api/ivr/*
    assert client.post("/api/proactive/twilio/voice", data={"CallSid": "CA1"}).status_code == 403
    assert client.post("/api/proactive/twilio/gather", data={"CallSid": "CA1", "Digits": "1"}).status_code == 403
    assert client.post("/api/ivr/incoming-call", data={"CallSid": "CA1"}).status_code == 403

    # Valid Twilio HMAC signature -> 200
    validator = RequestValidator("test_auth_token_12345")
    form = {"CallSid": "CA_VALID_SIG"}
    sig_ivr = validator.compute_signature("https://demo.ngrok.io/api/ivr/incoming-call", form)
    ok_ivr = client.post("/api/ivr/incoming-call", data=form, headers={"X-Twilio-Signature": sig_ivr})
    assert ok_ivr.status_code == 200

    # Explicit skip flag or simulation mode bypasses check cleanly
    monkeypatch.setenv("SKIP_TWILIO_SIGNATURE_VALIDATION", "true")
    assert client.post("/api/ivr/incoming-call", data=form).status_code == 200
    monkeypatch.setenv("SKIP_TWILIO_SIGNATURE_VALIDATION", "false")
    monkeypatch.setenv("CALL_MODE", "simulation")
    assert client.post("/api/proactive/twilio/voice", data={"CallSid": "CA_SIM"}).status_code == 200


def test_admin_dashboard_sqlite_only_metrics_and_csv_export(client, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "admin-phase5-tok")
    hdrs = {"Authorization": "Bearer admin-phase5-tok"}

    # Empty SQLite state -> has_data False, zeros only
    empty_res = client.get("/api/admin/summary", headers=hdrs).get_json()
    assert empty_res["has_data"] is False
    assert empty_res["calls_count"] == 0
    assert empty_res["avg_latency_ms"]["samples"] == 0

    # Seed real DB rows (simulated + live + Key 2 query + followup)
    storage.upsert_farmer("9555555555", {"name": "Anil", "location": "Guntur, Andhra Pradesh", "crop_type": "Rice", "consent": True, "opt_in": True})
    storage.log_call("9555555555", "proactive_alert", risk="High", outcome="advice_key1", meta={"crop": "Rice", "disease": "Blast"}, simulated=True)
    storage.log_call("9555555555", "proactive_alert_qa", risk="High", outcome="qa_answered", latency={"stt_ms": 120.0, "llm_ms": 240.0, "tts_ms": 80.0}, simulated=False)
    storage.log_query("9555555555", "proactive_voice_sim", "Which spray for blast?", "Consult RSK", "en", [])
    storage.add_followup("9555555555", crop="Rice", disease="Blast", status="answered", simulated=True, improved=True, response_text="1")

    summary = client.get("/api/admin/summary", headers=hdrs).get_json()
    assert summary["has_data"] is True
    assert summary["calls_by_mode"]["simulated"]["calls"] == 1
    assert summary["calls_by_mode"]["live"]["calls"] == 1
    assert summary["outcomes_by_key"]["key_1_advice"] == 1
    assert summary["outcomes_by_key"]["key_2_qa"] == 1
    assert summary["followups_summary"]["improved_yes"] == 1
    assert summary["top_key2_questions"][0]["question"] == "Which spray for blast?"
    assert summary["high_risk_by_crop"][0] == {"crop": "Rice", "count": 1}
    assert summary["high_risk_by_district"][0]["district"] in ("Guntur", "Andhra Pradesh")
    assert summary["avg_latency_ms"]["stt_ms"] == 120.0

    # CSV export requires ADMIN_TOKEN and outputs real call_log rows
    assert client.get("/api/admin/export-call-log.csv").status_code == 401
    csv_resp = client.get("/api/admin/export-call-log.csv", headers=hdrs)
    assert csv_resp.status_code == 200
    csv_txt = csv_resp.get_data(as_text=True)
    assert "advice_key1" in csv_txt and "qa_answered" in csv_txt


def test_results_check_script_and_mandi_honest_labels(client, tmp_path):
    sys.path.insert(0, os.path.join(REPO_ROOT, "scripts"))
    import check_results

    # Real repo README must pass
    assert check_results.main([]) == 0

    # Synthetic violation: README cites a file marked 'smoke test' without disclaimer
    res_md = tmp_path / "RESULTS_README.md"
    res_md.write_text("| `fake_smoke.csv` | eval | `python eval` | 2026 | smoke test | dummy |\n", encoding="utf-8")
    main_md = tmp_path / "MAIN_README.md"
    main_md.write_text("Our best score is shown in fake_smoke.csv.\n", encoding="utf-8")
    violations = check_results.find_smoke_test_violations(res_md, main_md)
    assert len(violations) == 1

    # Honest Mandi demo fallback check
    m_res = client.get("/api/mandi-forecast?crop=Rice&days=7&lang=en").get_json()
    assert m_res["data_mode"] == "demo_fallback"
    assert m_res["cutoff_date"] is None
    assert m_res["metrics_available"] is False
    assert "DEMO DATA" in m_res["source_label"]


def test_evaluate_asr_wer_and_missing_data_exit(tmp_path):
    sys.path.insert(0, REPO_ROOT)
    import evaluate_asr

    # Missing folder fails cleanly with exit code 1
    assert evaluate_asr.main(["--audio_dir", str(tmp_path / "missing"), "--transcripts_csv", str(tmp_path / "m.csv")]) == 1

    # Valid run computes WER and empty-transcript share accurately
    aud = tmp_path / "audio"
    aud.mkdir()
    (aud / "c1.wav").write_bytes(b"RIFF1")
    (aud / "c2.wav").write_bytes(b"RIFF2")
    t_csv = tmp_path / "refs.csv"
    t_csv.write_text("filename,transcript,language\nc1.wav,rice blast spray,en\nc2.wav,tomato blight spots,en\n", encoding="utf-8")
    out = tmp_path / "asr_results"

    with patch("asr.transcribe_audio", side_effect=[{"transcript": "rice blast spray", "language": "en"}, {"transcript": "", "language": "en"}]):
        rep = evaluate_asr.run_asr_evaluation(aud, t_csv, out)
        assert rep["total_clips"] == 2
        assert rep["empty_or_fallback_share"] == 0.5
        assert rep["mean_wer"] == 0.5
        assert (out / "asr_eval_summary.csv").exists()


def test_scripted_smoke_all_simulators(client):
    storage.upsert_farmer("9666666666", {"name": "SmokeFarmer", "crop_type": "Rice", "consent": True, "opt_in": True})

    # 1. Chat endpoint smoke
    chat_r = client.post("/api/chat", json={"message": "What are rice blast symptoms?", "lang": "en", "profile": {"crop_type": "Rice"}})
    assert chat_r.status_code == 200 and "reply" in chat_r.get_json()

    # 2. IVR Adaptive simulator smoke
    ivr_a = client.post("/api/ivr/web/start", json={"mode": "adaptive"}).get_json()
    assert client.post("/api/ivr/web/step", json={"session_sid": ivr_a["session_sid"], "digit": "1"}).status_code == 200

    # 3. IVR Fixed Baseline simulator smoke
    ivr_b = client.post("/api/ivr/web/start", json={"mode": "fixed_baseline"}).get_json()
    assert client.post("/api/ivr/web/step", json={"session_sid": ivr_b["session_sid"], "digit": "1"}).status_code == 200

    # 4. SOS simulator smoke
    sos_r = client.post("/api/sos/web/start", json={"phone": "9666666666"}).get_json()
    assert client.post("/api/sos/web/step", json={"session_sid": sos_r["session_sid"], "digit": "1", "phone": "9666666666"}).status_code == 200

    # 5. Proactive Alert 1/2/3/9 simulator smoke
    pro = client.post("/api/proactive/web/start", json={"phone": "9666666666", "crop": "Rice", "risk_level": "High"}).get_json()
    p_sid = pro["session_sid"]
    assert client.post("/api/proactive/web/step", json={"session_sid": p_sid, "digit": "1"}).status_code == 200
    assert client.post("/api/proactive/web/step", json={"session_sid": p_sid, "digit": "2"}).status_code == 200
    with patch("advisory.generate_advisory", return_value={"advisory_text": "Consult officer.", "citations": [], "rag_used": False}):
        assert client.post("/api/proactive/web/step", json={"session_sid": p_sid, "question_text": "When to drain water for Rice?"}).status_code == 200
    with patch("sms_gateway.send_sms", return_value={"status": "mocked_sent"}):
        assert client.post("/api/proactive/web/step", json={"session_sid": p_sid, "digit": "3"}).status_code == 200
    assert client.post("/api/proactive/web/step", json={"session_sid": p_sid, "digit": "9"}).get_json()["opted_out"] is True


