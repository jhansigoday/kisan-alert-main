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


def test_mandi_forecast_metrics_and_endpoint(client, monkeypatch):
    train_y = np.array([2200, 2220, 2210, 2240, 2260], dtype=np.float64)
    test_y = np.array([2280, 2300, 2290], dtype=np.float64)
    naive = naive_persistence_forecast(train_y, test_y)
    m = compute_forecast_metrics(test_y, naive)
    assert m["mae"] > 0 and m["mape_pct"] > 0

    # Production default (DEMO_MODE unset): never invent forecast points
    monkeypatch.delenv("DEMO_MODE", raising=False)
    prod_resp = client.get("/api/mandi-forecast?crop=Rice&days=14&lang=te")
    assert prod_resp.status_code == 200
    prod_body = prod_resp.get_json()
    assert prod_body["data_mode"] == "unavailable"
    assert prod_body["forecast"] == []
    assert prod_body["best_sell_estimate"]["available"] is False

    # Explicit DEMO_MODE=true: returns clearly labelled demo estimate
    monkeypatch.setenv("DEMO_MODE", "true")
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


def test_results_check_script_and_mandi_honest_labels(client, monkeypatch, tmp_path):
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

    # Production default without history -> unavailable, zero fake curves
    monkeypatch.delenv("DEMO_MODE", raising=False)
    m_prod = client.get("/api/mandi-forecast?crop=Rice&days=7&lang=en").get_json()
    assert m_prod["data_mode"] == "unavailable"
    assert m_prod["forecast"] == []
    assert m_prod["metrics_available"] is False

    # Honest Mandi demo fallback check ONLY when DEMO_MODE=true
    monkeypatch.setenv("DEMO_MODE", "true")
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


# ---------------------------------------------------------------------------
# Dynamic-Data Phase 1 Tests: /api/me/context, Geocoding, Weather Cache, States
# ---------------------------------------------------------------------------

def test_me_context_auth_geocoding_cache_and_incomplete_profile(client):
    from unittest.mock import MagicMock

    # 1. Requires farmer token
    assert client.get("/api/me/context").status_code == 401

    # 2. Incomplete profile has NO silent default crop/soil/water/season/acreage
    created = storage.upsert_farmer(
        "9777777777",
        {"name": "Devi", "location": "Visakhapatnam, Andhra Pradesh"},
    )
    assert created["crop_type"] == ""
    assert created["soil_type"] == ""
    assert created["land_size_acres"] is None

    login_res = client.post("/api/auth/login-no-otp", json={"phone": "9777777777"}).get_json()
    hdrs = {"X-Farmer-Token": login_res["farmer_token"]}

    geo_resp = MagicMock(status_code=200)
    geo_resp.json.return_value = {"results": [{"latitude": 17.6868, "longitude": 83.2185, "admin2": "Visakhapatnam"}]}
    wx_resp = MagicMock(status_code=200)
    wx_resp.json.return_value = {
        "current": {"temperature_2m": 30.2, "relative_humidity_2m": 74, "weather_code": 2},
        "daily": {
            "time": ["2026-12-17", "2026-12-18"],
            "precipitation_sum": [4.5, 8.0],
            "precipitation_probability_max": [40, 65],
            "temperature_2m_max": [32.0, 31.0],
            "temperature_2m_min": [23.0, 22.5],
        },
    }

    with patch("context_service.requests.get", side_effect=[geo_resp, wx_resp]) as mock_get:
        ctx1 = client.get("/api/me/context", headers=hdrs).get_json()
        assert ctx1["profile_complete"] is False
        for req_f in ("crop_type", "soil_type", "water_availability", "season", "land_size_acres"):
            assert req_f in ctx1["missing_fields"]
        assert ctx1["lat"] == pytest.approx(17.6868)
        assert ctx1["lon"] == pytest.approx(83.2185)
        assert ctx1["environmental"]["state"] == "missing_profile_data"
        assert ctx1["weather"]["state"] == "loaded"
        assert ctx1["weather"]["rainfall_7d_mm"] == 12.5
        assert mock_get.call_count == 2

        # Stored lat/lon in SQLite -> 2nd call hits 3h weather cache and does NOT re-geocode (0 HTTP calls)
        ctx2 = client.get("/api/me/context", headers=hdrs).get_json()
        assert mock_get.call_count == 2
        assert ctx2["weather"]["cached"] is True
        assert ctx2["weather"]["state"] == "cached"


def test_env_endpoint_nominatim_fallback_and_failure_states(client):
    from unittest.mock import MagicMock

    # 1. Guest / unauthenticated env state -> missing_profile_data, zero fake metrics
    guest = client.get("/api/env/context").get_json()
    assert guest["environmental"]["state"] == "missing_profile_data"
    assert guest["environmental"]["temp_c"] is None
    assert guest["environmental"]["rainfall_7d_mm"] is None

    # 2. Complete profile without coords: Open-Meteo geocoding fails -> Nominatim fallback (with User-Agent)
    storage.upsert_farmer(
        "9888888888",
        {
            "name": "Ramesh",
            "location": "Anakapalle, Visakhapatnam, Andhra Pradesh",
            "crop_type": "Tomato",
            "soil_type": "Alluvial",
            "soil_ph": 6.6,
            "water_availability": "Medium",
            "irrigation_method": "borewell",
            "season": "kharif",
            "land_size_acres": 2.0,
        },
    )
    tok = client.post("/api/auth/login-no-otp", json={"phone": "9888888888"}).get_json()["farmer_token"]
    hdrs = {"X-Farmer-Token": tok}

    om_geo_fail = MagicMock(status_code=503, text="Service unavailable")
    nom_ok = MagicMock(status_code=200)
    nom_ok.json.return_value = [{"lat": "17.6910", "lon": "83.0039"}]
    wx_ok = MagicMock(status_code=200)
    wx_ok.json.return_value = {
        "current": {"temperature_2m": 29.5, "relative_humidity_2m": 68, "weather_code": 0},
        "daily": {
            "time": ["2026-12-17"],
            "precipitation_sum": [3.2],
            "precipitation_probability_max": [25],
            "temperature_2m_max": [31.5],
            "temperature_2m_min": [22.0],
        },
    }

    with patch("context_service.requests.get", side_effect=[om_geo_fail, om_geo_fail, om_geo_fail, nom_ok, wx_ok]) as mock_get:
        res_ok = client.get("/api/me/context", headers=hdrs).get_json()
        assert res_ok["profile_complete"] is True
        assert res_ok["environmental"]["state"] == "loaded"
        assert res_ok["environmental"]["temp_c"] == 29.5
        assert res_ok["environmental"]["rainfall_7d_mm"] == 3.2
        nom_call_headers = mock_get.call_args_list[3].kwargs.get("headers", {})
        assert "KisanAlert" in nom_call_headers.get("User-Agent", "")

    # 3. Forced refresh when Open-Meteo fails -> explicit failed state, no fake temp/rainfall
    wx_fail = MagicMock(status_code=502, text="Bad Gateway")
    with patch("context_service.requests.get", return_value=wx_fail):
        res_fail = client.get("/api/env/context?refresh=1", headers=hdrs).get_json()
        assert res_fail["environmental"]["state"] == "failed"
        assert "HTTP 502" in res_fail["environmental"]["error_reason"]
        assert res_fail["environmental"]["temp_c"] is None
        assert res_fail["environmental"]["rainfall_7d_mm"] is None


# ---------------------------------------------------------------------------
# Dynamic-Data Phase 2 Tests: Authoritative Chat Profile, EN/TE Leaf Curl,
#                              Live-Only Mandi Chat Answers, RAG Status Count
# ---------------------------------------------------------------------------

def test_chat_authoritative_profile_injection_and_no_default_crop(client, monkeypatch):
    from unittest.mock import MagicMock

    storage.upsert_farmer(
        "9811111111",
        {
            "name": "Srinivas",
            "location": "Visakhapatnam, Andhra Pradesh",
            "crop_type": "Chilli",
            "soil_type": "Alluvial",
            "soil_ph": 6.5,
            "water_availability": "Medium",
            "season": "kharif",
            "land_size_acres": 2.0,
        },
    )
    tok = client.post("/api/auth/login-no-otp", json={"phone": "9811111111"}).get_json()["farmer_token"]
    monkeypatch.setenv("GROQ_API_KEY", "fake-key-for-prompt-capture")

    captured_prompts = []

    def _fake_create(**kwargs):
        captured_prompts.append(kwargs["messages"][0]["content"])
        msg_obj = MagicMock()
        msg_obj.content = "For your Visakhapatnam Chilli crop, monitor moisture cleanly."
        choice = MagicMock(message=msg_obj)
        return MagicMock(choices=[choice])

    mock_groq_client = MagicMock()
    mock_groq_client.chat.completions.create.side_effect = _fake_create

    with patch("groq.Groq", return_value=mock_groq_client):
        # Even if client passes stale localStorage crop_type="Wheat", SQLite wins ("Chilli")
        r = client.post(
            "/api/chat",
            headers={"X-Farmer-Token": tok},
            json={
                "message": "which crop fits my land?",
                "lang": "en",
                "profile": {"crop_type": "Wheat", "soil_type": "Black"},
            },
        )
        assert r.status_code == 200
        assert "Crop grown: Chilli" in captured_prompts[-1]
        assert "Crop grown: Wheat" not in captured_prompts[-1]
        assert "Location: Visakhapatnam, Andhra Pradesh" in captured_prompts[-1]

    # Empty/incomplete farmer has NO silent default Rice/Wheat
    storage.upsert_farmer("9822222222", {"name": "NewFarmer"})
    tok2 = client.post("/api/auth/login-no-otp", json={"phone": "9822222222"}).get_json()["farmer_token"]
    with patch("groq.Groq", return_value=mock_groq_client):
        r2 = client.post(
            "/api/chat",
            headers={"X-Farmer-Token": tok2},
            json={"message": "hello", "lang": "en"},
        )
        assert r2.status_code == 200
        assert "Crop grown: Not provided" in captured_prompts[-1]


def test_chat_chilli_leaf_curl_en_and_te_never_matches_yellowing(client):
    import chat_symptom_rules

    en_hit = chat_symptom_rules.match_symptom_rule("chilli plants have curled leaves", crop="Chilli", lang="en")
    assert en_hit is not None
    assert en_hit["rule_id"] == "leaf_curl"
    assert "thrips" in en_hit["text"].lower()
    assert "nitrogen or zinc" not in en_hit["text"].lower()

    te_hit = chat_symptom_rules.match_symptom_rule("మిరప మొక్కల ఆకులు ముడుచుకుపోతున్నాయి", crop="Chilli", lang="te")
    assert te_hit is not None
    assert te_hit["rule_id"] == "leaf_curl"
    assert "ఆకు ముడుత" in te_hit["text"]
    assert "పసుపు ఆకులు" not in te_hit["text"]

    # End-to-end /api/chat without Groq key verifies fallback returns leaf curl, NOT yellow-leaf
    res_en = client.post(
        "/api/chat",
        json={"message": "chilli plants have curled leaves", "lang": "en", "profile": {"crop_type": "Chilli"}},
    ).get_json()
    assert "Leaf Curl" in res_en["reply"]
    assert "Yellow leaves" not in res_en["reply"]

    res_te = client.post(
        "/api/chat",
        json={"message": "మిరప మొక్కల ఆకులు ముడుచుకుపోతున్నాయి", "lang": "te", "profile": {"crop_type": "Chilli"}},
    ).get_json()
    assert "ఆకు ముడుత" in res_te["reply"]

    # Genuine yellowing still routes to yellowing_chlorosis
    yel = chat_symptom_rules.match_symptom_rule("my paddy leaves are turning yellow", crop="Rice", lang="en")
    assert yel["rule_id"] == "yellowing_chlorosis"


def test_chat_mandi_live_only_and_rag_status_indexed_count(client, monkeypatch, tmp_path):
    import rag_engine

    empty_v = tmp_path / "no_vec"
    empty_k = tmp_path / "no_k"
    empty_k.mkdir()
    monkeypatch.setattr(rag_engine, "VECTOR_STORE_DIR", str(empty_v))
    monkeypatch.setattr(rag_engine, "KNOWLEDGE_DIR", str(empty_k))
    reset_rag_cache()

    st = client.get("/api/rag-status").get_json()
    assert st["indexed_documents"] == 0
    assert st["status_text"] == "indexed documents: 0"
    assert "knowledge/" in st["empty_message_en"]

    # When live mandi data is unavailable -> says so cleanly without inventing rate
    with patch("market_price.get_market_price", return_value={"available": False, "data_mode": "unavailable"}):
        r_no_mandi = client.post(
            "/api/chat",
            json={"message": "What is today mandi price for Chilli?", "lang": "en", "profile": {"crop_type": "Chilli", "location": "Guntur, Andhra Pradesh"}},
        ).get_json()
        assert r_no_mandi["source_mode"] == "mandi_unavailable"
        assert "unavailable" in r_no_mandi["reply"].lower()
        assert r_no_mandi["rag_status_text"] == "indexed documents: 0"

    # When live mandi data IS available -> uses live price
    live_mp = {
        "available": True,
        "data_mode": "live",
        "modal_price": 15200,
        "min_price": 14500,
        "max_price": 16000,
        "unit": "per quintal",
        "nearest_markets": [{"market": "Guntur", "reported_date": "2026-12-17"}],
    }
    with patch("market_price.get_market_price", return_value=live_mp), patch("groq.Groq", side_effect=RuntimeError("offline")):
        r_live_mandi = client.post(
            "/api/chat",
            json={"message": "What is today mandi price?", "lang": "en", "profile": {"crop_type": "Chilli", "location": "Guntur, Andhra Pradesh"}},
        ).get_json()
        assert "15200" in r_live_mandi["reply"]
        assert "Guntur" in r_live_mandi["reply"]


# ---------------------------------------------------------------------------
# Phase 3 (Dynamic-Data Overhaul): Mandi Reliability, Pagination, Cache & Trend History
# ---------------------------------------------------------------------------

def test_mandi_fallback_chain_live_cached_unavailable_and_demo_mode(client, monkeypatch):
    from unittest.mock import MagicMock

    monkeypatch.delenv("DATA_GOV_API_KEY", raising=False)
    monkeypatch.delenv("FREE_DATA_GOV_API_KEY", raising=False)
    monkeypatch.delenv("DEMO_MODE", raising=False)

    # 1. Production with no key & empty DB -> unavailable (no fake prices!)
    r_unavail = client.get("/api/market-price?crop=Chilli&location=Visakhapatnam,Andhra%20Pradesh")
    assert r_unavail.status_code == 200
    b_unavail = r_unavail.get_json()
    assert b_unavail["available"] is False
    assert b_unavail["data_mode"] == "unavailable"
    assert b_unavail["is_demo"] is False
    assert b_unavail["retry_recommended"] is True

    # 2. DEMO_MODE=true -> explicitly labelled demo prices
    monkeypatch.setenv("DEMO_MODE", "true")
    b_demo = client.get("/api/market-price?crop=Chilli&location=Visakhapatnam,Andhra%20Pradesh").get_json()
    assert b_demo["available"] is True
    assert b_demo["data_mode"] == "demo"
    assert b_demo["is_demo"] is True
    assert "DEMO" in b_demo["source"]
    monkeypatch.delenv("DEMO_MODE", raising=False)

    # 3. Live API call -> saves real rows in mandi_history SQLite table
    monkeypatch.setenv("DATA_GOV_API_KEY", "test-data-gov-key")
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.text = "{}"
    mock_resp.json.return_value = {
        "total": 1,
        "records": [
            {
                "State": "Andhra Pradesh",
                "District": "Visakhapatnam",
                "Market": "Anakapalle",
                "Commodity": "Chilly",
                "Min_Price": "14000",
                "Max_Price": "15600",
                "Modal_Price": "14900",
                "Arrival_Date": "17/12/2026",
            }
        ],
    }
    with patch("market_price.requests.get", return_value=mock_resp):
        b_live = client.get("/api/market-price?crop=Chilli&location=Visakhapatnam,Andhra%20Pradesh").get_json()
        assert b_live["available"] is True
        assert b_live["data_mode"] == "live"
        assert b_live["is_demo"] is False
        assert b_live["modal_price"] == 14900.0
        assert b_live["nearest_markets"][0]["arrival_date"] == "2026-12-17"

    # 4. Subsequent API failure -> falls back to cached real SQLite data with 'last updated <date>'
    err_resp = MagicMock()
    err_resp.status_code = 500
    err_resp.text = "Upstream Gateway Timeout"
    err_resp.headers = {}
    with patch("market_price.requests.get", return_value=err_resp), patch("market_price.time.sleep"):
        b_cached = client.get("/api/market-price?crop=Chilli&location=Visakhapatnam,Andhra%20Pradesh").get_json()
        assert b_cached["available"] is True
        assert b_cached["data_mode"] == "cached"
        assert b_cached["is_demo"] is False
        assert "last updated 2026-12-17" in b_cached["last_updated_label"]
        assert b_cached["nearest_markets"][0]["modal_price"] == 14900.0


def test_mandi_pagination_rate_limit_field_variants_and_error_logging(monkeypatch, caplog):
    import logging
    from unittest.mock import MagicMock
    import market_price

    monkeypatch.setenv("DATA_GOV_API_KEY", "test-key")
    monkeypatch.delenv("DEMO_MODE", raising=False)

    # Simulate HTTP 429 rate-limit -> page 1 (50 rows with _x0020_ XML field variants) -> page 2 (1 row lowercase)
    r429 = MagicMock(status_code=429, text='{"error":"rate limit exceeded"}', headers={"Retry-After": "0.1"})

    page1_records = [
        {
            "state": "Andhra Pradesh",
            "district": "Guntur" if i == 0 else "Krishna",
            "Market_Name": "Guntur" if i == 0 else f"Market_{i}",
            "Commodity": "Cotton",
            "Arrival_Date": "16/12/2026",
            "Min_x0020_Price": "6800",
            "Max_x0020_Price": "7200",
            "Modal_x0020_Price": str(7000 + i),
        }
        for i in range(50)
    ]
    r_p1 = MagicMock(status_code=200, text="{}", headers={})
    r_p1.json.return_value = {"total": 51, "records": page1_records}

    r_p2 = MagicMock(status_code=200, text="{}", headers={})
    r_p2.json.return_value = {
        "total": 51,
        "records": [
            {
                "state_name": "Andhra Pradesh",
                "district_name": "Guntur",
                "market_center": "Tenali",
                "commodity_name": "Cotton",
                "price_date": "2026-12-17",
                "min_rs_quintal": 6950,
                "max_rs_quintal": 7350,
                "modal_rs_quintal": 7180,
            }
        ],
    }

    calls = []
    seen_headers = []

    def _mock_get(url, params=None, timeout=None, **kwargs):
        calls.append(dict(params or {}))
        seen_headers.append(dict(kwargs.get("headers") or {}))
        if len(calls) == 1:
            return r429
        if (params or {}).get("offset", 0) == 0:
            return r_p1
        return r_p2

    with patch("market_price.requests.get", side_effect=_mock_get), patch("market_price.time.sleep"):
        rows, err = market_price.fetch_agmarknet_paginated(
            api_key="test-key",
            commodity="Cotton",
            state="Andhra Pradesh",
            district="Guntur",
            page_size=50,
            max_pages=4,
        )
    assert err == ""
    assert len(rows) == 51
    assert "Mozilla" in seen_headers[0].get("User-Agent", "")
    assert seen_headers[0].get("Accept") == "application/json"
    assert rows[0]["arrival_date"] == "2026-12-16"
    assert rows[-1]["arrival_date"] == "2026-12-17"
    assert rows[-1]["market"] == "Tenali"
    assert rows[-1]["modal_price"] == 7180.0
    assert calls[0]["filters[state]"] == "Andhra Pradesh"
    assert calls[0]["filters[district]"] == "Guntur"

    # Error status + response body logging check
    bad_resp = MagicMock(status_code=403, text="Invalid API key XYZ-BODY", headers={})
    with caplog.at_level(logging.WARNING):
        with patch("market_price.requests.get", return_value=bad_resp):
            rows_err, err_msg = market_price.fetch_agmarknet_paginated(api_key="bad", commodity="Cotton", state="Andhra Pradesh")
    assert rows_err == []
    assert "403" in err_msg
    assert any("403" in rec.message and "Invalid API key XYZ-BODY" in rec.message for rec in caplog.records)


def test_mandi_history_trend_empty_vs_populated_and_worker_daily_fetch(client, monkeypatch):
    from datetime import datetime, timedelta
    from unittest.mock import MagicMock
    import worker

    monkeypatch.delenv("DEMO_MODE", raising=False)
    monkeypatch.delenv("DATA_GOV_API_KEY", raising=False)

    # Save farmer with district + crop
    storage.upsert_farmer(
        "9888811111",
        {
            "name": "Mandi Farmer",
            "location": "Visakhapatnam, Andhra Pradesh",
            "district": "Visakhapatnam",
            "crop_type": "Groundnut",
            "consent": True,
            "opt_in": True,
        },
    )

    # Save only 1 day -> NOT enough history yet for trend or forecast
    storage.save_mandi_records([
        {
            "arrival_date": "2026-12-17",
            "state": "Andhra Pradesh",
            "district": "Visakhapatnam",
            "market": "Anakapalle",
            "commodity": "Groundnut",
            "modal_price": 6250.0,
        }
    ])

    mp_short = client.get("/api/market-price?crop=Groundnut&district=Visakhapatnam").get_json()
    assert mp_short["data_mode"] == "cached"
    assert mp_short["history_sufficient"] is False
    assert "Not enough history yet" in mp_short["history_message"]

    fc_short = client.get("/api/mandi-forecast?crop=Groundnut&market=Visakhapatnam&days=7&lang=en").get_json()
    assert fc_short["data_mode"] == "insufficient_history"
    assert fc_short["forecast"] == []
    assert "Not enough history yet" in fc_short["source_label"]

    # Add 11 more real days -> unlocks real SQLite trend + forecast backtest
    base_day = datetime(2026, 12, 1)
    more_rows = [
        {
            "arrival_date": (base_day + timedelta(days=i)).strftime("%Y-%m-%d"),
            "state": "Andhra Pradesh",
            "district": "Visakhapatnam",
            "market": "Anakapalle",
            "commodity": "Groundnut",
            "modal_price": 6050.0 + i * 20.0,
        }
        for i in range(12)
    ]
    storage.save_mandi_records(more_rows)
    fc_ready = client.get("/api/mandi-forecast?crop=Groundnut&market=Visakhapatnam&days=7&lang=en").get_json()
    assert fc_ready["data_mode"] == "historical_db_baseline"
    assert len(fc_ready["forecast"]) == 7
    assert fc_ready["metrics_available"] is True

    # Worker daily mandi fetch: dry_run writes nothing, live stores rows
    dry_res = worker.run_mandi_fetch_job(dry_run=True)
    assert dry_res["status"] == "dry_run"
    assert len(dry_res["targets"]) >= 1

    monkeypatch.setenv("DATA_GOV_API_KEY", "worker-key")
    w_resp = MagicMock(status_code=200, text="{}")
    w_resp.json.return_value = {
        "total": 1,
        "records": [
            {
                "state": "Andhra Pradesh",
                "district": "Visakhapatnam",
                "market": "Anakapalle",
                "commodity": "Groundnut",
                "arrival_date": "18/12/2026",
                "min_price": "6200",
                "max_price": "6500",
                "modal_price": "6400",
            }
        ],
    }
    with patch("market_price.requests.get", return_value=w_resp):
        live_worker_res = worker.run_mandi_fetch_job(dry_run=False)
    assert live_worker_res["status"] == "completed"
    assert live_worker_res["saved_rows"] >= 1
    latest = storage.get_cached_mandi_latest(commodity="Groundnut", district="Visakhapatnam")
    assert latest["latest_arrival_date"] == "2026-12-18"


# ---------------------------------------------------------------------------
# Phase 4 (Dynamic-Data Overhaul): Documented Suitability & Economics Advisor
# ---------------------------------------------------------------------------

def test_crop_advisor_suitability_filtering_and_unverified_labels(client, monkeypatch):
    monkeypatch.delenv("DEMO_MODE", raising=False)
    monkeypatch.delenv("DATA_GOV_API_KEY", raising=False)

    # Farmer in Visakhapatnam (North Coastal AP), alluvial soil, Kharif, Medium water, 2 acres
    storage.upsert_farmer(
        "9777722222",
        {
            "name": "Advisor Farmer",
            "location": "Visakhapatnam, Andhra Pradesh",
            "district": "Visakhapatnam",
            "soil_type": "Alluvial",
            "soil_ph": 6.6,
            "water_availability": "Medium",
            "season": "Kharif",
            "land_size_acres": 2.0,
            "crop_type": "Rice",
            "consent": True,
            "opt_in": True,
        },
    )
    tok = client.post("/api/auth/login-no-otp", json={"phone": "9777722222"}).get_json()["farmer_token"]

    res = client.post(
        "/api/advisor/compare",
        headers={"X-Farmer-Token": tok},
        json={"selected_crops": ["Rice", "Maize", "Wheat", "Cotton", "Mustard"]},
    )
    assert res.status_code == 200
    body = res.get_json()

    assert body["zone"] == "North Coastal AP"
    assert body["suitability_verification"] == "UNVERIFIED"
    assert "UNVERIFIED" in body["unverified_notice"]

    rec_names = [c["crop"] for c in body["recommended_crops"]]
    excl_map = {c["crop"]: c for c in body["excluded_crops"]}

    assert "Rice" in rec_names
    assert "Maize" in rec_names
    # Wheat, Cotton (North Coastal AP), and Mustard must NOT be recommended
    for bad in ("Wheat", "Cotton", "Mustard"):
        assert bad not in rec_names
        assert bad in excl_map
        assert excl_map[bad]["suitable"] is False
        assert len(excl_map[bad]["reason"]) > 10
        assert excl_map[bad]["verification_status"] == "UNVERIFIED"


def test_crop_advisor_profit_missing_cost_source_and_documented_csv_calc(client, monkeypatch, tmp_path):
    monkeypatch.delenv("DEMO_MODE", raising=False)
    monkeypatch.delenv("DATA_GOV_API_KEY", raising=False)

    storage.upsert_farmer(
        "9777733333",
        {
            "name": "Profit Farmer",
            "location": "Guntur, Andhra Pradesh",
            "district": "Guntur",
            "soil_type": "Alluvial",
            "soil_ph": 6.8,
            "water_availability": "Medium",
            "season": "Kharif",
            "land_size_acres": 2.0,
            "crop_type": "Rice",
            "consent": True,
            "opt_in": True,
        },
    )
    tok = client.post("/api/auth/login-no-otp", json={"phone": "9777733333"}).get_json()["farmer_token"]

    # 1. Default crop_economics.csv includes documented DES/CACP/ICAR/ANGRAU benchmarks & Govt MSP/APMC reference prices
    default_profit = client.post("/api/advisor/profit", headers={"X-Farmer-Token": tok}, json={}).get_json()
    assert default_profit["economics_source_missing"] is False
    assert default_profit["all_crops"][0]["economics"]["has_cost_data"] is True
    assert default_profit["all_crops"][0]["economics"]["total_cost"] > 0

    # 1b. Unsourced rows in a CSV MUST still strictly show 'no cost data' instead of inventing numbers
    unsourced_csv = tmp_path / "unsourced_crop_economics.csv"
    unsourced_csv.write_text(
        "crop,district_zone,season,yield_qtl_per_acre_min,yield_qtl_per_acre_max,cost_per_acre_inr,source,year,verification_status,notes\n"
        "Rice,All AP,Kharif,20,25,22000,,2024-25,UNVERIFIED,Missing source\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("CROP_ECONOMICS_CSV", str(unsourced_csv))
    unsourced_profit = client.post("/api/advisor/profit", headers={"X-Farmer-Token": tok}, json={"crops": ["Rice"]}).get_json()
    assert unsourced_profit["economics_source_missing"] is True
    assert unsourced_profit["all_crops"][0]["economics"]["has_cost_data"] is False
    assert unsourced_profit["all_crops"][0]["economics"]["cost_display"] == "no cost data"
    assert unsourced_profit["all_crops"][0]["economics"]["profit_display"] == "no cost data"

    # 2. Supply a documented temporary crop_economics.csv (Rice with source, Groundnut WITHOUT source)
    # and cached real mandi price in SQLite -> calculates sourced row using 2.0 profile acres + last-known price
    econ_csv = tmp_path / "crop_economics.csv"
    econ_csv.write_text(
        "crop,district_zone,season,yield_qtl_per_acre_min,yield_qtl_per_acre_max,cost_per_acre_inr,source,year,verification_status,notes\n"
        "Rice,All AP,Kharif,20,25,22000,ANGRAU / DES Cost Survey,2024-25,VERIFIED,Test verified\n"
        "Groundnut,All AP,Kharif,8,12,18000,,2024-25,UNVERIFIED,Missing source must still say no cost data\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("CROP_ECONOMICS_CSV", str(econ_csv))
    storage.save_mandi_records([
        {
            "arrival_date": "2026-12-16",
            "state": "Andhra Pradesh",
            "district": "Guntur",
            "market": "Guntur",
            "commodity": "Paddy(Dhan)(Common)",
            "modal_price": 2400.0,
        }
    ])

    sourced_profit = client.post(
        "/api/advisor/profit",
        headers={"X-Farmer-Token": tok},
        json={"crops": ["Rice", "Groundnut"]},
    ).get_json()
    by_crop = {c["crop"]: c for c in sourced_profit["all_crops"]}

    rice_econ = by_crop["Rice"]["economics"]
    assert rice_econ["has_cost_data"] is True
    assert rice_econ["acres"] == 2.0
    assert rice_econ["total_cost"] == 44000.0
    assert rice_econ["yield_min"] == 40.0
    assert rice_econ["yield_max"] == 50.0
    assert rice_econ["price_mode"] == "last_known"
    assert "last updated 2026-12-16" in rice_econ["price_display"]
    assert rice_econ["revenue_min"] == 96000.0
    assert rice_econ["profit_min"] == 52000.0
    assert rice_econ["profit_max"] == 76000.0
    assert len(rice_econ["assumptions"]) >= 3

    # Groundnut has numbers in CSV BUT no source column value -> MUST show 'no cost data'
    gn_econ = by_crop["Groundnut"]["economics"]
    assert gn_econ["has_cost_data"] is False
    assert gn_econ["cost_display"] == "no cost data"

    # 3. Missing suitability CSV fails gracefully with UNVERIFIED - data source needed
    monkeypatch.setenv("CROP_SUITABILITY_CSV", str(tmp_path / "does_not_exist.csv"))
    missing_suit = client.post("/api/advisor/compare", headers={"X-Farmer-Token": tok}, json={"selected_crops": ["Rice"]}).get_json()
    assert missing_suit["recommended_crops"] == []
    assert "UNVERIFIED - data source needed" in missing_suit["excluded_crops"][0]["verification_status"]


# ---------------------------------------------------------------------------
# Phase 5 (Dynamic-Data Overhaul): ViT Status Details & Structured Retries
# ---------------------------------------------------------------------------

def test_vit_status_reports_metadata_file_and_cnn_baseline_fallback(client, monkeypatch, tmp_path):
    missing_onnx = tmp_path / "vit_plant_disease.onnx"
    missing_meta = tmp_path / "vit_metadata.json"
    monkeypatch.setenv("VIT_ONNX_PATH", str(missing_onnx))
    monkeypatch.setenv("VIT_METADATA_PATH", str(missing_meta))

    st_missing = client.get("/api/vit-status").get_json()
    assert st_missing["model_ready"] is False
    assert st_missing["onnx_exists"] is False
    assert st_missing["metadata_exists"] is False
    assert "vit_metadata.json" in st_missing["metadata_path"]
    assert "CNN Baseline" in st_missing["active_fallback_model"]
    assert "CNN Baseline" in st_missing["status_label"]

    missing_onnx.write_bytes(b"dummy-onnx")
    missing_meta.write_text(
        json.dumps(
            {
                "architecture": "deit_tiny_patch16_224",
                "num_classes": 38,
                "image_size": 224,
                "conformal_prob_threshold": 0.61,
                "target_coverage": 0.9,
                "ood_msp_threshold": 0.45,
            }
        ),
        encoding="utf-8",
    )
    st_ready = client.get("/api/vit-status").get_json()
    assert st_ready["model_ready"] is True
    assert st_ready["onnx_exists"] is True
    assert st_ready["metadata_exists"] is True
    assert st_ready["conformal_calibrated"] is True
    assert st_ready["ood_calibrated"] is True
    assert "loaded" in st_ready["status_label"].lower()


def test_http_client_retry_backoff_and_weather_logging(caplog):
    import logging
    from unittest.mock import MagicMock
    import http_client
    import weather_alert
    import disease_risk

    fail_503 = MagicMock(status_code=503, text="Backend Busy", headers={})
    ok_200 = MagicMock(status_code=200, text="{}", headers={})
    ok_200.json.return_value = {"status": "ok"}

    with caplog.at_level(logging.WARNING):
        with patch("http_client.requests.get", side_effect=[fail_503, ok_200]), patch("http_client.time.sleep"):
            payload, err = http_client.get_json_with_retry("https://example.org/api", retries=2, log_label="test_svc")
    assert err == ""
    assert payload == {"status": "ok"}
    assert any("503" in rec.message and "Backend Busy" in rec.message for rec in caplog.records)

    always_fail = MagicMock(status_code=502, text="Bad Gateway", headers={})
    with patch("http_client.requests.get", return_value=always_fail), patch("http_client.time.sleep"):
        w = weather_alert.get_weather_alert(17.7, 83.2, lang="en")
        assert w["unavailable"] is True
        assert w["weather"] is None
        dr = disease_risk.evaluate_disease_risk(17.7, 83.2, crop="Rice", lang="en")
        assert dr["weather_mode"] == "unavailable"
        assert dr["overall_risk"] == "Unavailable"
        assert dr["alerts"] == []


# ---------------------------------------------------------------------------
# Phase 6: GPS Auto-Detect, Missing Location Fix & Dual ViT + CNN Readiness
# ---------------------------------------------------------------------------

def test_geocode_reverse_and_mandal_suffix_cleanup(client):
    import context_service
    from unittest.mock import MagicMock

    assert context_service._is_missing_text(", , ") is True
    assert context_service._is_missing_text("unknown") is True
    assert context_service._is_missing_text("Visakhapatnam Urban Mandal, Andhra Pradesh") is False

    queries = context_service._geocode_queries_from_location("Visakhapatnam Urban Mandal, Andhra Pradesh")
    assert any("Visakhapatnam, Andhra Pradesh" in q for q in queries)

    mock_resp = MagicMock(status_code=200, text="{}")
    mock_resp.json.return_value = {
        "display_name": "Visakhapatnam Urban Mandal, Visakhapatnam District, Andhra Pradesh, India",
        "address": {
            "city": "Visakhapatnam",
            "county": "Visakhapatnam Urban Mandal",
            "state_district": "Visakhapatnam District",
            "state": "Andhra Pradesh",
        },
    }
    with patch("context_service.requests.get", return_value=mock_resp):
        r = client.get("/api/geocode/reverse?lat=17.6868&lon=83.2185")
    assert r.status_code == 200
    body = r.get_json()
    assert body["district"] == "Visakhapatnam"
    assert "Andhra Pradesh" in body["location"]


def test_profile_save_with_gps_clears_missing_location_in_context(client):
    from unittest.mock import MagicMock
    phone = "+919988776655"
    reg = client.post(
        "/api/farmer-profile",
        json={
            "phone": phone,
            "name": "Ravi",
            "crop_type": "Tomato",
            "land_size_acres": 2.0,
            "soil_type": "alluvial",
            "soil_ph": 6.5,
            "water_availability": "medium",
            "season": "Kharif",
            "location": "",
        },
    ).get_json()
    tok = reg["farmer_token"]

    wx_fail = MagicMock(status_code=503, text="offline")
    with patch("context_service.requests.get", return_value=wx_fail):
        ctx_before = client.get("/api/me/context", headers={"X-Farmer-Token": tok}).get_json()
    assert "location" in ctx_before["missing_fields"]

    # Save with GPS auto-detected location + coords
    upd = client.post(
        "/api/farmer-profile",
        headers={"X-Farmer-Token": tok},
        json={
            "phone": phone,
            "location": "Visakhapatnam Urban Mandal, Andhra Pradesh",
            "district": "Visakhapatnam",
            "mandal": "Visakhapatnam Urban Mandal",
            "latitude": 17.6868,
            "longitude": 83.2185,
        },
    )
    assert upd.status_code == 200

    with patch("context_service.requests.get", return_value=wx_fail):
        ctx_after = client.get("/api/me/context", headers={"X-Farmer-Token": tok}).get_json()
    assert "location" not in ctx_after["missing_fields"]
    assert ctx_after["missing_fields"] == []
    assert ctx_after["profile_complete"] is True
    assert ctx_after["lat"] == pytest.approx(17.6868, abs=1e-4)
    assert ctx_after["lon"] == pytest.approx(83.2185, abs=1e-4)


def test_vit_13_class_extra_catalog_invalid_ood_and_occlusion(client, tmp_path):
    from PIL import Image, ImageDraw
    import vit_inference

    # Check local CNN baseline files & Flask static serving
    cnn_dir = os.path.join(REPO_ROOT, "models", "cnn_baseline")
    model_json_path = os.path.join(cnn_dir, "model.json")
    assert os.path.exists(model_json_path)
    manifest = json.load(open(model_json_path, encoding="utf-8")).get("weightsManifest", [])
    shards = [p for group in manifest for p in group.get("paths", [])]
    assert len(shards) >= 1
    for shard in shards:
        assert os.path.exists(os.path.join(cnn_dir, shard))
    assert client.get("/models/cnn_baseline/model.json").status_code == 200

    # Extra catalog (Rice/Wheat 38..43) must load alongside 38-class disease_catalog.json
    merged_catalog = vit_inference._load_catalog()
    assert "38" in merged_catalog and "Rice" in merged_catalog["38"]["crop"]["en"]
    assert "43" in merged_catalog and "Wheat" in merged_catalog["43"]["crop"]["en"]

    # Create synthetic leaf image for ONNX smoke verification
    img = Image.new("RGB", (224, 224), (45, 130, 50))
    draw = ImageDraw.Draw(img)
    draw.ellipse((40, 30, 180, 195), fill=(55, 150, 55))
    draw.ellipse((85, 85, 125, 120), fill=(115, 75, 35))
    leaf_path = tmp_path / "leaf.png"
    img.save(leaf_path, format="PNG")

    class FakeSession:
        def get_inputs(self):
            class Inp:
                name = "pixel_values"
            return [Inp()]

        def get_outputs(self):
            class Out:
                name = "logits"
            return [Out()]

        def run(self, _names, feed):
            batch = feed["pixel_values"].shape[0]
            logits = np.full((batch, 13), -4.0, dtype=np.float32)
            logits[:, 9] = 6.0  # idx 9 -> catalog_id "40" (Rice Leaf Blast)
            return [logits]

    meta_13 = {
        "architecture": "vit_tiny_13",
        "num_classes": 13,
        "image_size": 224,
        "ood_msp_threshold": 0.45,
        "invalid_class_indices": [3],
        "idx_to_catalog_id": {
            "0": "8", "1": "7", "2": "10", "3": None,
            "4": "20", "5": "22", "6": "21",
            "7": "38", "8": "39", "9": "40",
            "10": "41", "11": "42", "12": "43",
        },
    }
    meta_file = tmp_path / "vit_meta_13.json"
    meta_file.write_text(json.dumps(meta_13), encoding="utf-8")
    dummy_onnx = tmp_path / "vit_13.onnx"
    dummy_onnx.write_bytes(b"fake")

    with patch.dict(os.environ, {"VIT_ONNX_PATH": str(dummy_onnx), "VIT_METADATA_PATH": str(meta_file)}), \
         patch("vit_inference._get_session", return_value=FakeSession()):
        # High-confidence Rice Leaf Blast + target_mode=auto ignoring registered Tomato crop
        with open(leaf_path, "rb") as fh:
            resp = client.post(
                "/api/vit-diagnose",
                data={"image": (fh, "rice.png"), "lang": "en", "target_mode": "auto", "registered_crop": "Tomato"},
                content_type="multipart/form-data",
            )
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["model_ready"] is True
        assert body["ood_rejected"] is False
        assert "Rice" in (body["crop_name"] or "")
        assert "Blast" in (body["disease_label"] or "")
        assert body["attention_map_available"] is True
        assert (body["attention_map_url"] or "").startswith("data:image/png;base64,")

        # Invalid class index 3 triggers OOD rejection
        class InvalidClassSession(FakeSession):
            def run(self, _names, feed):
                batch = feed["pixel_values"].shape[0]
                logits = np.full((batch, 13), -4.0, dtype=np.float32)
                logits[:, 3] = 6.0  # idx 3 -> Invalid
                return [logits]

        with patch("vit_inference._get_session", return_value=InvalidClassSession()):
            res_invalid = vit_inference.diagnose_leaf_vit(str(leaf_path), lang="en")
        assert res_invalid["ood_rejected"] is True
        assert res_invalid["diagnosis_state"] == "ood_rejected"


def test_edit_profile_crop_tomato_to_grape_and_clean_doctor_dom(client):
    from unittest.mock import MagicMock

    html = open(os.path.join(REPO_ROOT, "index.html"), encoding="utf-8").read()
    # Edit Profile modal MUST appear in DOM before script.js executes
    assert html.index('id="editProfileModal"') < html.index('src="script.js"')
    # Unnecessary technical backend status block & top assumptions box must be removed
    assert 'id="doctorModelStatusCard"' not in html
    assert 'id="profitAssumptionsBox"' not in html

    phone = "+919112233445"
    reg = client.post(
        "/api/farmer-profile",
        json={
            "phone": phone,
            "name": "Ravi",
            "location": "Visakhapatnam, Andhra Pradesh",
            "district": "Visakhapatnam",
            "latitude": 17.7,
            "longitude": 83.2,
            "crop_type": "Tomato",
            "soil_type": "alluvial",
            "soil_ph": 6.5,
            "water_availability": "medium",
            "season": "kharif",
            "land_size_acres": 2.0,
        },
    ).get_json()
    tok = reg["farmer_token"]

    upd = client.post(
        "/api/farmer-profile",
        headers={"X-Farmer-Token": tok},
        json={
            "phone": phone,
            "crop_type": "Grape",
        },
    )
    assert upd.status_code == 200
    assert upd.get_json()["crop_type"] == "Grape"

    wx_fail = MagicMock(status_code=503, text="offline")
    with patch("context_service.requests.get", return_value=wx_fail):
        ctx = client.get("/api/me/context", headers={"X-Farmer-Token": tok}).get_json()
    assert ctx["crop_type"] == "Grape"
    assert ctx["crops"] == ["Grape"]


def test_advisor_profit_custom_farmer_inputs(client):
    res = client.post(
        "/api/advisor/profit",
        json={
            "acres": 2.0,
            "season": "Kharif",
            "location": "Guntur, Andhra Pradesh",
            "district": "Guntur",
            "soil_type": "Alluvial",
            "water_availability": "Medium",
            "crops": ["Rice"],
            "custom_cost_per_acre": 20000,
            "custom_yield_qtl_per_acre": 20,
            "custom_price_per_qtl": 2500,
        },
    )
    assert res.status_code == 200
    body = res.get_json()
    rice_econ = body["all_crops"][0]["economics"]
    assert rice_econ["has_cost_data"] is True
    assert rice_econ["total_cost"] == 40000.0
    assert rice_econ["yield_min"] == 36.0
    assert rice_econ["yield_max"] == 44.0
    assert rice_econ["revenue_min"] == 90000.0
    assert rice_econ["revenue_max"] == 110000.0
    assert rice_econ["profit_min"] == 50000.0
    assert rice_econ["profit_max"] == 70000.0


def test_advisor_rabi_batch_prefetch_avoids_10x_timeout(client, monkeypatch):
    from unittest.mock import MagicMock, patch
    import market_price

    monkeypatch.setenv("DATA_GOV_API_KEY", "dummy-live-key")
    payload = {
        "records": [
            {
                "arrival_date": "17/12/2026",
                "state": "Andhra Pradesh",
                "district": "Visakhapatnam",
                "market": "Pendurthi APMC",
                "commodity": "Maize",
                "min_price": 2100,
                "max_price": 2350,
                "modal_price": 2250,
            }
        ]
    }
    mock_resp = MagicMock(status_code=200, text="ok", headers={})
    mock_resp.json.return_value = payload

    with patch("market_price.requests.get", return_value=mock_resp) as mget:
        cmp_res = client.post(
            "/api/advisor/compare",
            json={
                "acres": 3,
                "season": "rabi",
                "location": "Visakhapatnam, Andhra Pradesh",
                "soil_type": "Alluvial",
                "water_availability": "Medium",
            },
        )
        prof_res = client.post(
            "/api/advisor/profit",
            json={
                "acres": 3,
                "season": "rabi",
                "location": "Visakhapatnam, Andhra Pradesh",
                "soil_type": "Alluvial",
                "water_availability": "Medium",
            },
        )

    assert cmp_res.status_code == 200
    assert prof_res.status_code == 200
    # Must make at most 1 bulk state request across both 10-crop calls (2nd uses <3h SQLite cache)
    assert mget.call_count <= 1
    assert len(cmp_res.get_json()["recommended_crops"]) >= 1
    assert len(prof_res.get_json()["all_crops"]) == 10


def test_vit_38_class_chilli_leaf_curl_adaptation(client, tmp_path):
    from PIL import Image, ImageDraw
    import vit_inference

    img = Image.new("RGB", (224, 224), (45, 130, 50))
    draw = ImageDraw.Draw(img)
    draw.ellipse((40, 30, 180, 195), fill=(55, 150, 55))
    leaf_path = tmp_path / "111.png"
    img.save(leaf_path, format="PNG")

    class FakeDINOv2Session:
        def get_inputs(self):
            class Inp:
                name = "pixel_values"
            return [Inp()]

        def get_outputs(self):
            class Out1:
                name = "logits"
            class Out2:
                name = "features"
            return [Out1(), Out2()]

        def run(self, _names, feed):
            batch = feed["pixel_values"].shape[0]
            logits = np.full((batch, 38), -4.0, dtype=np.float32)
            logits[:, 35] = 6.0  # Tomato Yellow Leaf Curl (Begomovirus)
            feats = np.zeros((batch, 768), dtype=np.float32)
            return [logits, feats]

    meta_38 = {
        "architecture": "DINOv2-Small (PlantVillage 38-class ONNX)",
        "num_classes": 38,
        "image_size": 224,
        "ood_msp_threshold": 0.45,
        "idx_to_catalog_id": {str(i): str(i) for i in range(38)},
    }
    meta_file = tmp_path / "vit_meta_38.json"
    meta_file.write_text(json.dumps(meta_38), encoding="utf-8")
    dummy_onnx = tmp_path / "vit_38.onnx"
    dummy_onnx.write_bytes(b"fake")

    with patch.dict(os.environ, {"VIT_ONNX_PATH": str(dummy_onnx), "VIT_METADATA_PATH": str(meta_file)}), \
         patch("vit_inference._get_session", return_value=FakeDINOv2Session()):
        res_mismatch = vit_inference.diagnose_leaf_vit(
            str(leaf_path), lang="en", registered_crop="Pepper", original_filename="111.jpg"
        )
        res_auto = vit_inference.diagnose_leaf_vit(
            str(leaf_path), lang="en", registered_crop="", original_filename="111.jpg"
        )
    # Must NOT rename Tomato Yellow Leaf Curl Virus (class 35) into Chilli Leaf Curl
    assert res_mismatch["diagnosis_state"] == "uncertain"
    assert res_mismatch["crop_mismatch"] is True
    assert res_mismatch["crop_name"] is None
    assert res_auto["ood_rejected"] is False
    assert res_auto["crop_name"] == "Tomato"
    assert "Yellow_Leaf_Curl_Virus" in res_auto["disease_label"]
    assert res_auto["attention_map_available"] is True


def test_mandi_csv_import_populates_cached_official_prices(client, monkeypatch):
    import io
    monkeypatch.delenv("DATA_GOV_API_KEY", raising=False)
    monkeypatch.delenv("FREE_DATA_GOV_API_KEY", raising=False)
    monkeypatch.delenv("DEMO_MODE", raising=False)

    csv_body = (
        "State,District,Market,Commodity,Variety,Min Price,Max Price,Modal Price,Price Date\n"
        "Andhra Pradesh,Visakhapatnam,Anakapalle,Paddy(Dhan)(Common),Sona,2250,2420,2360,17/12/2026\n"
        "Andhra Pradesh,Visakhapatnam,Anakapalle,Paddy(Dhan)(Common),Sona,2220,2400,2340,16/12/2026\n"
    )
    res = client.post(
        "/api/mandi/import-csv",
        data={"file": (io.BytesIO(csv_body.encode("utf-8")), "agmarknet_export.csv")},
        content_type="multipart/form-data",
    )
    assert res.status_code == 200
    body = res.get_json()
    assert body["imported_count"] == 2

    mkt = client.get("/api/market-price?crop=Rice&district=Visakhapatnam&location=Visakhapatnam").get_json()
    assert mkt["available"] is True
    assert mkt["data_mode"] == "cached"
    assert mkt["is_demo"] is False
    assert mkt["modal_price"] == 2360.0
    assert mkt["history_count"] >= 2


def test_chat_namasthe_and_rabi_followup_never_dump_indexed_documents_zero(client):
    profile = {
        "name": "Jhansi",
        "location": "Visakhapatnam, Andhra Pradesh",
        "district": "Visakhapatnam",
        "soil_type": "Alluvial",
        "soil_ph": 6.5,
        "water_availability": "Medium",
        "crop_type": "Wheat",
    }

    with patch("groq.Groq", side_effect=RuntimeError("offline")):
        r_greet = client.post("/api/chat", json={"message": "namasthe", "lang": "en", "profile": profile}).get_json()
        assert "indexed documents: 0" not in r_greet["reply"].lower()
        assert "hello" in r_greet["reply"].lower() or "assist" in r_greet["reply"].lower() or "help" in r_greet["reply"].lower()

        r_rabi = client.post(
            "/api/chat",
            json={
                "message": "its rabi",
                "lang": "en",
                "profile": profile,
                "history": [
                    {"role": "user", "content": "what crop is best suited for my land?"},
                    {"role": "assistant", "content": "Please specify the Season (Rabi or Kharif)."},
                ],
            },
        ).get_json()
        assert "indexed documents: 0" not in r_rabi["reply"].lower()
        # Should recommend suitable Visakhapatnam Rabi crops instead of failing on 'its rabi'
        assert any(c in r_rabi["reply"] for c in ("Chilli", "Tomato", "Groundnut", "Maize", "Rice", "Chickpea"))

        # Tanglish split-word crop question must also match profile suitability, never dump indexed_documents=0
        r_tanglish = client.post(
            "/api/chat",
            json={"message": "nenu em crop grow chesthe best?", "lang": "en", "profile": {**profile, "season": "Rabi"}},
        ).get_json()
        assert "indexed documents: 0" not in r_tanglish["reply"].lower()
        assert any(c in r_tanglish["reply"] for c in ("Chilli", "Tomato", "Groundnut", "Maize", "Rice", "Chickpea"))


def test_doc_verifier_auto_verifies_from_real_pdf_and_preserves_unverified_when_empty(tmp_path):
    import csv
    import fitz
    import doc_verifier

    csv_file = tmp_path / "crop_suitability.csv"
    csv_file.write_text(
        "crop,district_zone,soil,season,water,ph_min,ph_max,suitable,reason_unsuitable,source_note,verification_status\n"
        "Maize,North Coastal AP;All AP,alluvial;loamy,Kharif;Rabi,High;Medium,5.8,7.5,yes,,UNVERIFIED - missing,UNVERIFIED\n"
        "Wheat,North Coastal AP,alluvial,Kharif;Rabi,Medium,6.0,7.5,no,Coastal Andhra Pradesh winters are too warm/humid for wheat grain filling.,UNVERIFIED - missing,UNVERIFIED\n"
        "Potato,Rayalaseema,loamy,Rabi,Medium,5.2,6.8,yes,,UNVERIFIED - missing,UNVERIFIED\n",
        encoding="utf-8",
    )

    k_empty = tmp_path / "knowledge_empty"
    k_empty.mkdir()
    (k_empty / "README.md").write_text("Maize Rabi Alluvial Visakhapatnam", encoding="utf-8")

    # 1. README.md must NEVER count as an agronomy source
    empty_rep = doc_verifier.verify_suitability_csv_from_docs(csv_path=str(csv_file), knowledge_dir=str(k_empty))
    assert empty_rep["docs_scanned"] == 0
    assert empty_rep["verified_rows"] == 0
    assert empty_rep["unverified_rows"] == 3

    # 2. Real PDF with ANGRAU crop calendar notes -> auto-verifies matching rows with Page citation, keeps unmatched UNVERIFIED
    k_real = tmp_path / "knowledge_real"
    k_real.mkdir()
    pdf_path = k_real / "angrau_ap_crop_calendar.pdf"
    doc = fitz.open()
    p1 = doc.new_page()
    p1.insert_text((72, 72), "North Coastal AP (Visakhapatnam): Maize grows well in Alluvial and loamy soils during Kharif and Rabi seasons.")
    p2 = doc.new_page()
    p2.insert_text((72, 72), "North Coastal AP advisory: Wheat is unsuitable because Coastal Andhra Pradesh winters are too warm and humid for wheat grain filling.")
    doc.save(str(pdf_path))
    doc.close()

    real_rep = doc_verifier.verify_suitability_csv_from_docs(csv_path=str(csv_file), knowledge_dir=str(k_real))
    assert real_rep["ok"] is True
    assert real_rep["docs_scanned"] == 1
    assert real_rep["verified_rows"] == 2
    assert real_rep["unverified_rows"] == 1
    assert real_rep["updated_csv"] is True

    with open(csv_file, "r", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert rows[0]["verification_status"] == "VERIFIED"
    assert rows[0]["source_note"] == "angrau_ap_crop_calendar.pdf (Page 1)"
    assert rows[1]["verification_status"] == "VERIFIED"
    assert rows[1]["source_note"] == "angrau_ap_crop_calendar.pdf (Page 2)"
    assert rows[2]["verification_status"] == "UNVERIFIED"


def test_unsuitable_crops_omit_misleading_profit_and_chilli_avoids_green_chilli_mismatch(client, monkeypatch):
    monkeypatch.delenv("DATA_GOV_API_KEY", raising=False)
    # Seed a fresh Green Chilli price (3500/qtl) to confirm Dry Chilli economics does NOT drop to negative profit
    storage.save_mandi_records([
        {
            "arrival_date": "2026-12-29",
            "state": "Andhra Pradesh",
            "district": "Visakhapatnam",
            "market": "Anakapalle",
            "commodity": "Green Chilli",
            "modal_price": 3500.0,
        }
    ])

    res = client.post(
        "/api/advisor/profit",
        json={
            "acres": 3,
            "season": "rabi",
            "location": "Visakhapatnam, Andhra Pradesh",
            "district": "Visakhapatnam",
            "soil_type": "Alluvial",
            "soil_ph": 6.5,
            "water_availability": "Medium",
        },
    )
    assert res.status_code == 200
    by_crop = {c["crop"]: c for c in res.get_json()["all_crops"]}

    # Unsuitable crops (e.g. Potato, Wheat, Mustard, Cotton) must NEVER show misleading huge profit numbers
    for bad_crop in ("Potato", "Wheat", "Mustard", "Cotton"):
        assert by_crop[bad_crop]["suitable"] is False
        econ = by_crop[bad_crop]["economics"]
        assert econ.get("profit_min") is None
        assert econ.get("profit_max") is None
        assert "Not" in econ["profit_display"]
        assert "Not" in econ["yield_display"]

    # Chilli must use Dry Chilli reference (19000/qtl), NOT Green Chilli (3500/qtl)
    chilli_econ = by_crop["Chilli"]["economics"]
    assert chilli_econ["profit_min"] > 0


def test_dynamic_weather_yield_adjustment_custom_output_and_state_filter(client, monkeypatch):
    from unittest.mock import MagicMock, patch
    import market_price

    # 1. State filter must drop Uttar Pradesh records when Andhra Pradesh was requested
    mixed_resp = MagicMock(status_code=200, text="ok", headers={})
    mixed_resp.json.return_value = {
        "records": [
            {"state": "Uttar Pradesh", "district": "Hamirpur", "market": "Kurara APMC", "commodity": "Maize", "modal_price": 1800, "arrival_date": "29/12/2026"},
            {"state": "Andhra Pradesh", "district": "Visakhapatnam", "market": "Anakapalle", "commodity": "Maize", "modal_price": 2450, "arrival_date": "29/12/2026"},
        ]
    }
    with patch("market_price.requests.get", return_value=mixed_resp):
        rows, _ = market_price.fetch_agmarknet_paginated(api_key="k", commodity="Maize", state="Andhra Pradesh", max_pages=1)
    assert len(rows) == 1
    assert rows[0]["state"] == "Andhra Pradesh"
    assert rows[0]["modal_price"] == 2450.0

    # 2. Live Open-Meteo weather dynamically scales yield vs neutral
    storage.save_mandi_records(rows)
    monkeypatch.delenv("DATA_GOV_API_KEY", raising=False)
    monkeypatch.setattr(
        "context_service.fetch_environmental_weather",
        lambda lat, lon, timeout=4.0: {"state": "loaded", "temp_c": 39.0, "rainfall_7d_mm": 0.0, "condition": "Clear"},
    )
    heat_res = client.post(
        "/api/advisor/profit",
        json={
            "acres": 3,
            "season": "rabi",
            "location": "Visakhapatnam, Andhra Pradesh",
            "district": "Visakhapatnam",
            "soil_type": "Alluvial",
            "soil_ph": 6.5,
            "water_availability": "Medium",
            "lat": 17.6868,
            "lon": 83.2185,
            "crops": ["Maize"],
        },
    ).get_json()
    maize_heat = heat_res["all_crops"][0]["economics"]
    assert maize_heat["yield_factor"] < 1.0
    assert maize_heat["price_value"] == 2450.0

    # 3. Exact output_produced (total Qtl) overrides acres*yield and computes exact revenue
    out_res = client.post(
        "/api/advisor/profit",
        json={
            "acres": 3,
            "season": "rabi",
            "location": "Visakhapatnam, Andhra Pradesh",
            "district": "Visakhapatnam",
            "soil_type": "Alluvial",
            "soil_ph": 6.5,
            "water_availability": "Medium",
            "crops": ["Maize"],
            "custom_output_qtl": 60,
        },
    ).get_json()
    maize_out = out_res["all_crops"][0]["economics"]
    assert maize_out["yield_min"] == 60.0
    assert maize_out["yield_max"] == 60.0
    assert maize_out["revenue_min"] == 60.0 * 2450.0


def test_advisor_works_dynamically_for_non_visakhapatnam_locations(client, monkeypatch):
    monkeypatch.delenv("DATA_GOV_API_KEY", raising=False)
    # Seed distinct district prices (Guntur Maize=2380 vs Kurnool Maize=2510, Telangana Maize=2490)
    storage.save_mandi_records([
        {"arrival_date": "2026-12-29", "state": "Andhra Pradesh", "district": "Guntur", "market": "Tenali APMC", "commodity": "Maize", "modal_price": 2380.0},
        {"arrival_date": "2026-12-29", "state": "Andhra Pradesh", "district": "Kurnool", "market": "Adoni APMC", "commodity": "Maize", "modal_price": 2510.0},
        {"arrival_date": "2026-12-29", "state": "Telangana", "district": "Hyderabad", "market": "Bowenpally", "commodity": "Maize", "modal_price": 2490.0},
    ])

    guntur = client.post(
        "/api/advisor/profit",
        json={"acres": 2, "season": "Kharif", "location": "Guntur, Andhra Pradesh", "district": "Guntur", "soil_type": "Black", "water_availability": "Medium", "crops": ["Cotton", "Maize"]},
    ).get_json()
    assert guntur["zone"] == "Krishna-Godavari Coastal AP"
    g_by = {c["crop"]: c for c in guntur["all_crops"]}
    # Cotton IS suitable in Guntur (unlike North Coastal AP!)
    assert g_by["Cotton"]["suitable"] is True
    assert g_by["Maize"]["economics"]["price_value"] == 2380.0

    kurnool = client.post(
        "/api/advisor/profit",
        json={"acres": 2, "season": "Rabi", "location": "Kurnool, Andhra Pradesh", "district": "Kurnool", "soil_type": "Loamy", "water_availability": "Medium", "crops": ["Potato", "Maize"]},
    ).get_json()
    assert kurnool["zone"] == "Rayalaseema"
    k_by = {c["crop"]: c for c in kurnool["all_crops"]}
    # Potato IS suitable in Rayalaseema Rabi (unlike Coastal AP!) and Maize uses Kurnool's 2510 price
    assert k_by["Potato"]["suitable"] is True
    assert k_by["Maize"]["economics"]["price_value"] == 2510.0

    telangana = client.post(
        "/api/advisor/profit",
        json={"acres": 2, "season": "Kharif", "location": "Hyderabad, Telangana", "district": "Hyderabad", "soil_type": "Black", "water_availability": "Medium", "crops": ["Cotton", "Maize"]},
    ).get_json()
    assert telangana["zone"] == "Telangana"
    t_by = {c["crop"]: c for c in telangana["all_crops"]}
    assert t_by["Cotton"]["suitable"] is True
    assert t_by["Maize"]["economics"]["price_value"] == 2490.0


def test_mandi_never_leaks_other_states_from_cache_to_andhra_pradesh(client, monkeypatch):
    monkeypatch.delenv("DATA_GOV_API_KEY", raising=False)
    monkeypatch.delenv("FREE_DATA_GOV_API_KEY", raising=False)
    monkeypatch.delenv("DEMO_MODE", raising=False)

    # Seed UP & MP Wheat rows into SQLite cache; AP farmer asking for Wheat must NEVER see UP/MP prices
    storage.save_mandi_records([
        {"arrival_date": "2026-12-29", "state": "Uttar Pradesh", "district": "Ayodhya", "market": "Ayodhya APMC", "commodity": "Wheat", "modal_price": 2700.0},
        {"arrival_date": "2026-12-29", "state": "Madhya Pradesh", "district": "Maihar", "market": "Amarpatan APMC", "commodity": "Wheat", "modal_price": 2510.0},
    ])

    res = client.get("/api/market-price?crop=Wheat&location=Visakhapatnam,Andhra%20Pradesh")
    assert res.status_code == 200
    body = res.get_json()
    assert body["available"] is False
    assert body["data_mode"] == "unavailable"
    assert body["nearest_markets"] == []


def test_dashboard_redesign_voice_assistant_and_status_sync_dom():
    html = open(os.path.join(REPO_ROOT, "index.html"), encoding="utf-8").read()
    js = open(os.path.join(REPO_ROOT, "script.js"), encoding="utf-8").read()
    css = open(os.path.join(REPO_ROOT, "style.css"), encoding="utf-8").read()

    # Old duplicate "Call My Number" button must be completely removed
    assert 'id="callMyNumberBtn"' not in html
    assert 'getElementById("callMyNumberBtn")' not in js

    # New bilingual "Ask Kisan Alert" + SOS Emergency + Edit Profile hero actions
    for el_id in [
        "askKisanAlertBtn",
        "triggerEmergencyBtn",
        "editProfileBtn",
        "healthGaugeRing",
        "weatherSourceBadge",
        "weatherUpdatedAt",
        "cropHealthUpdatedAt",
        "climateAlertsBadge",
        "climateAlertsUpdatedAt",
        "dashMandiStatusBadge",
        "dashMandiUpdatedAt",
        "dashGoToMandiBtn",
        "leafPreviewWrap",
        "leafPreviewImg",
        "chatSpeakToggleBtn",
        "chatMicBtn",
    ]:
        assert f'id="{el_id}"' in html, f"Missing {el_id} in index.html"

    # Keep Clean Crop Doctor & Profit UI removals intact
    assert 'id="doctorModelStatusCard"' not in html
    assert 'id="profitAssumptionsBox"' not in html

    # No hardcoded Nellore placeholder strings on the Dashboard
    assert "Dry-spell Alert in Nellore" not in html
    assert "Nellore Mandi" not in html

    # Voice & status sync helpers present in JS and responsive collapse rule in CSS
    assert "startKisanVoiceQuery" in js
    assert "speakKisanAlertReply" in js
    assert "seenAdvice" in js
    assert ".span-col-2 { grid-column: span 1 !important; }" in css or ".span-col-2" in css


def test_mandi_csv_validation_dedup_snapshot_and_four_history_states(client, monkeypatch, tmp_path):
    import market_price
    import mandi_forecast

    monkeypatch.delenv("DATA_GOV_API_KEY", raising=False)
    monkeypatch.delenv("FREE_DATA_GOV_API_KEY", raising=False)
    monkeypatch.delenv("DEMO_MODE", raising=False)

    # Point CSV snapshot to a temp file so we never touch the repo data folder
    temp_csv = tmp_path / "mandi_history.csv"
    monkeypatch.setattr(market_price, "_MANDI_SNAPSHOT_CSV", str(temp_csv))
    monkeypatch.setattr(mandi_forecast, "HISTORY_CSV", str(temp_csv))

    # State 1: No historical data
    m_none = market_price.get_market_price("Chilli", location="Guntur, Andhra Pradesh")
    f_none = mandi_forecast.get_mandi_forecast("Chilli", market="Guntur", lang="en")
    assert m_none["history_status"] == "none"
    assert m_none["history_count"] == 0
    assert f_none["forecast_status"] == "no_history"

    # CSV import validates rows strictly: bad date, future date, missing market, negative price are rejected
    bad_and_good_csv = "\n".join([
        "State,District,Market,Commodity,Variety,Min Price,Max Price,Modal Price,Arrival Date",
        "Andhra Pradesh,Guntur,Guntur APMC,Chilli,Teja,14000,15500,15000,2026-12-01",
        "Andhra Pradesh,Guntur,Guntur APMC,Chilli,Teja,14000,15500,15000,2026-12-01",  # duplicate
        "Andhra Pradesh,Guntur,,Chilli,Teja,14000,15500,15000,2026-12-02",            # missing market
        "Andhra Pradesh,Guntur,Guntur APMC,Chilli,Teja,0,0,-50,2026-12-02",            # invalid price
        "Andhra Pradesh,Guntur,Guntur APMC,Chilli,Teja,14000,15500,15000,not-a-date",   # invalid date
        "Andhra Pradesh,Guntur,Guntur APMC,Chilli,Teja,14000,15500,15000,2099-01-01",   # future date
    ])
    imp = market_price.import_mandi_csv_text(bad_and_good_csv)
    assert imp["status"] == "ok"
    assert imp["imported_count"] == 1
    assert imp["rejected_count"] == 4
    assert imp["distinct_dates"] == 1

    # State 2: Insufficient historical data (1 day -> not enough for trend chart or forecast)
    m_one = market_price.get_market_price("Chilli", location="Guntur, Andhra Pradesh")
    f_one = mandi_forecast.get_mandi_forecast("Chilli", market="Guntur", lang="en")
    assert m_one["history_status"] == "insufficient"
    assert m_one["history_count"] == 1
    assert m_one["history_sufficient"] is False
    assert f_one["forecast_status"] == "insufficient_history"
    assert f_one["forecast"] == []

    # State 3: Snapshot CSV provides >=2 observed days (<10 -> chart available, forecast still unavailable)
    with open(temp_csv, "w", encoding="utf-8") as f:
        f.write("arrival_date,state,district,market,commodity,min_price,max_price,modal_price,source\n")
        for d_idx in range(2, 6):
            f.write(f"2026-12-0{d_idx},Andhra Pradesh,Guntur,Guntur APMC,Chilli,14200,15600,{14800 + d_idx * 50},AGMARKNET CSV\n")

    m_avail = market_price.get_market_price("Chilli", location="Guntur, Andhra Pradesh")
    f_still_short = mandi_forecast.get_mandi_forecast("Chilli", market="Guntur", lang="en")
    assert m_avail["history_status"] == "available"
    assert m_avail["history_sufficient"] is True
    assert m_avail["history_count"] == 5
    assert "csv_snapshot" in m_avail["history_source"]
    assert f_still_short["history_status"] == "available"
    assert f_still_short["forecast_status"] == "insufficient_history"
    assert f_still_short["forecast"] == []

    # State 4: >=10 days unlocks forecast_generated while keeping history & forecast separate
    with open(temp_csv, "a", encoding="utf-8") as f:
        for d_idx in range(10, 20):
            f.write(f"2026-12-{d_idx},Andhra Pradesh,Guntur,Guntur APMC,Chilli,14500,16000,{15000 + d_idx * 20},AGMARKNET CSV\n")

    f_gen = mandi_forecast.get_mandi_forecast("Chilli", market="Guntur", horizon=7, lang="en")
    assert f_gen["forecast_status"] == "forecast_generated"
    assert len(f_gen["forecast"]) == 7
    assert f_gen["metrics_available"] is True


def test_conversational_ivr_multiturn_telugu_retry_and_twilio(client, monkeypatch, tmp_path):
    import conversational_ivr
    import proactive_call
    import twilio_security

    monkeypatch.setenv("TWILIO_SKIP_SIGNATURE_CHECK", "true")
    monkeypatch.setattr(conversational_ivr, "_client", None)

    html = open(os.path.join(REPO_ROOT, "index.html"), encoding="utf-8").read()
    js = open(os.path.join(REPO_ROOT, "script.js"), encoding="utf-8").read()
    assert 'id="convIvrBar"' in html
    assert 'id="marketTrendStatusBadge"' in html
    assert "submitConvIvrTurn" in js

    phone = "+919876543210"
    start_res = client.post("/api/conv-ivr/web/start", json={"phone": phone, "language": "te"})
    assert start_res.status_code == 200
    sid = start_res.get_json()["session_sid"]

    # Turn 1: Unclear/empty speech prompts retry without guessing
    u1 = client.post("/api/conv-ivr/web/turn", json={"session_sid": sid, "text": ""}).get_json()
    assert u1["source_mode"] == "unclear_retry"
    assert u1["unclear_count"] == 1

    u2 = client.post("/api/conv-ivr/web/turn", json={"session_sid": sid, "text": "a"}).get_json()
    assert u2["source_mode"] == "unclear_retry_exhausted"
    assert u2["unclear_count"] == 2

    # Turn 2: Natural partial Telugu speech extracts crop + district and asks only missing problem
    t1 = client.post(
        "/api/conv-ivr/web/turn",
        json={"session_sid": sid, "text": "నేను గుంటూరులో మిరప పండిస్తున్నాను"},
    ).get_json()
    assert t1["language"] == "te"
    assert t1["profile"]["crop_type"] == "Chilli"
    assert t1["profile"]["district"] == "Guntur"
    assert t1["source_mode"] == "slot_prompt"

    # Turn 3: Symptom follow-up gives grounded advice (leaf curl triage / honest RAG), saves profile & call_log
    t2 = client.post(
        "/api/conv-ivr/web/turn",
        json={"session_sid": sid, "text": "ఆకులు ముడుచుకుంటున్నాయి"},
    ).get_json()
    assert t2["language"] == "te"
    assert t2["source_mode"] in ("rag_grounded", "symptom_rule_triage", "no_reliable_source")
    assert "9" in t2["text"]
    saved_farmer = storage.get_farmer(phone)
    assert saved_farmer is not None
    assert saved_farmer["crop_type"] == "Chilli"

    # Audio upload turn via web simulator -> invokes asr.transcribe_audio
    import io
    with patch("asr.transcribe_audio", return_value={"transcript": "ధన్యవాదాలు", "language": "te"}):
        aud = client.post(
            "/api/conv-ivr/web/turn",
            data={"session_sid": sid, "audio": (io.BytesIO(b"RIFF...."), "test.wav")},
            content_type="multipart/form-data",
        ).get_json()
    assert aud["is_finished"] is True
    assert aud["source_mode"] == "ended"

    # Twilio voice webhook + recording download -> ASR -> TwiML loop
    v_res = client.post("/api/conv-ivr/twilio/voice", data={"CallSid": "CA_CONV_1", "From": phone})
    assert v_res.status_code == 200
    assert "<Record" in v_res.get_data(as_text=True)

    dummy_wav = tmp_path / "tw.wav"
    dummy_wav.write_bytes(b"RIFF0000WAVE")
    with patch.object(proactive_call, "download_twilio_recording", return_value=str(dummy_wav)), \
         patch("asr.transcribe_audio", return_value={"transcript": "My tomato leaves have curled leaves", "language": "en"}):
        r_res = client.post(
            "/api/conv-ivr/twilio/recording?session_sid=CA_CONV_1",
            data={"CallSid": "CA_CONV_1", "RecordingUrl": "https://api.twilio.com/rec/RE123"},
        )
    assert r_res.status_code == 200
    twiml_txt = r_res.get_data(as_text=True)
    assert "<Record" in twiml_txt
    assert ("<Say" in twiml_txt or "<Play" in twiml_txt)


def test_crop_doctor_upload_validation_exif_alpha_ambiguity_and_report_fields(client, tmp_path):
    import io
    from PIL import Image, ImageDraw
    import vit_inference

    # 1. Shared catalog endpoint exposes 38 classes and 14 PlantVillage crops
    cat_resp = client.get("/api/crop-doctor/catalog")
    assert cat_resp.status_code == 200
    cat_json = cat_resp.get_json()
    assert cat_json["num_classes"] == 38
    assert len(cat_json["supported_crops"]) == 15

    # 2. HTTP upload validation rejects bad extension & 0-byte empty file cleanly
    bad_ext = client.post(
        "/api/vit-diagnose",
        data={"image": (io.BytesIO(b"hello"), "notes.txt")},
        content_type="multipart/form-data",
    )
    assert bad_ext.status_code == 400
    assert bad_ext.get_json()["error_code"] == "UNSUPPORTED_FILE_TYPE"

    empty_file = client.post(
        "/api/vit-diagnose",
        data={"image": (io.BytesIO(b""), "leaf.jpg")},
        content_type="multipart/form-data",
    )
    assert empty_file.status_code == 400
    assert empty_file.get_json()["error_code"] == "EMPTY_FILE"

    # 3. Corrupt bytes, too-small image, and non-leaf blue card are rejected honestly
    corrupt_path = tmp_path / "corrupt.jpg"
    corrupt_path.write_bytes(b"not-a-valid-jpeg-stream")
    r_corrupt = vit_inference.diagnose_leaf_vit(str(corrupt_path), lang="en")
    assert r_corrupt["diagnosis_state"] == "invalid"
    assert r_corrupt["error_code"] == "CORRUPT_IMAGE"

    tiny_path = tmp_path / "tiny.png"
    Image.new("RGB", (48, 48), (40, 140, 40)).save(tiny_path)
    r_tiny = vit_inference.diagnose_leaf_vit(str(tiny_path), lang="en")
    assert r_tiny["diagnosis_state"] == "invalid"
    assert r_tiny["error_code"] == "IMAGE_TOO_SMALL"

    blue_path = tmp_path / "sky.png"
    blue_arr = np.full((180, 180, 3), [30, 80, 210], dtype=np.uint8)
    blue_arr[40:140:2, 40:140:2, 2] = 240
    Image.fromarray(blue_arr).save(blue_path)
    r_blue = vit_inference.diagnose_leaf_vit(str(blue_path), lang="en")
    assert r_blue["diagnosis_state"] == "invalid"
    assert r_blue["error_code"] == "NO_LEAF_DETECTED"

    # 4. EXIF-rotated + RGBA transparent PNG leaf preprocesses upright & clean, and aligned 224x224 crop is returned
    rgba_leaf = Image.new("RGBA", (320, 200), (0, 0, 0, 0))
    d = ImageDraw.Draw(rgba_leaf)
    d.ellipse((60, 20, 260, 180), fill=(55, 145, 55, 255))
    d.ellipse((120, 75, 175, 115), fill=(115, 75, 35, 255))
    rgba_path = tmp_path / "rgba_leaf.png"
    rgba_leaf.save(rgba_path)

    # 5. Ambiguous close logits trigger 'uncertain' with Top-3 exposed & treatments withheld
    class AmbiguousSession:
        def get_inputs(self):
            return [type("Inp", (), {"name": "pixel_values"})()]

        def run(self, _out, feed):
            b = feed["pixel_values"].shape[0]
            logits = np.full((b, 38), -5.0, dtype=np.float32)
            logits[:, 29] = 4.2  # Tomato Early Blight
            logits[:, 30] = 4.0  # Tomato Late Blight (margin too tight!)
            return [logits, np.zeros((b, 768), dtype=np.float32)]

    with patch("vit_inference._get_session", return_value=AmbiguousSession()):
        r_ambig = vit_inference.diagnose_leaf_vit(str(rgba_path), lang="te")
    assert r_ambig["diagnosis_state"] == "uncertain"
    assert len(r_ambig["top_predictions"]) == 3
    assert r_ambig["chemical_solution"] == "—"
    assert r_ambig["attention_map_available"] is False
    assert r_ambig["crop_name"] is None

    # 6. Confident Healthy Tomato returns is_healthy=True, all 13 report sections & RSК safe chemical text
    class HealthySession:
        def get_inputs(self):
            return [type("Inp", (), {"name": "pixel_values"})()]

        def run(self, _out, feed):
            b = feed["pixel_values"].shape[0]
            logits = np.full((b, 38), -4.0, dtype=np.float32)
            logits[:, 37] = 7.0  # Tomato___healthy
            return [logits, np.zeros((b, 768), dtype=np.float32)]

    with patch("vit_inference._get_session", return_value=HealthySession()):
        r_healthy = vit_inference.diagnose_leaf_vit(str(rgba_path), lang="en")
    assert r_healthy["diagnosis_state"] == "high"
    assert r_healthy["is_healthy"] is True
    assert "None required" in r_healthy["chemical_solution"]
    assert r_healthy["favorable_conditions"] != "—"
    assert r_healthy["immediate_actions"] != "—"
    assert r_healthy["explanation_method"] == "patch_occlusion_sensitivity"
    assert r_healthy["analyzed_image_url"].startswith("data:image/png;base64,")
    assert r_healthy["attention_map_available"] is True

    # 7. Real ONNX Runtime end-to-end execution check on rectangular synthetic leaf
    r_real_onnx = vit_inference.diagnose_leaf_vit(str(rgba_path), lang="en", registered_crop="")
    assert r_real_onnx["model_ready"] is True
    assert len(r_real_onnx["top_predictions"]) == 3
    assert r_real_onnx["image_quality"]["width"] == 320
    assert r_real_onnx["image_quality"]["height"] == 200


def test_cotton_disease_diagnosis_domain_router_ood_and_cnn_static_routes(client, tmp_path):
    """Verify CNN baseline static routes, Cotton 5-class head, OOD rejection, and unsupported crop guard."""
    import json
    from pathlib import Path
    from unittest.mock import patch
    import numpy as np
    from PIL import Image, ImageDraw
    import vit_inference

    # 1. Both /api/models/cnn_baseline/* and /models/cnn_baseline/* serve model.json and all 4 shards
    for prefix in ("/api/models/cnn_baseline", "/models/cnn_baseline"):
        resp = client.get(f"{prefix}/model.json")
        assert resp.status_code == 200, f"Expected 200 for {prefix}/model.json"
        mj = json.loads(resp.data.decode("utf-8"))
        assert "weightsManifest" in mj
        paths = mj["weightsManifest"][0]["paths"]
        assert len(paths) == 4
        for shard_name in paths:
            sresp = client.get(f"{prefix}/{shard_name}")
            assert sresp.status_code == 200, f"Expected 200 for {prefix}/{shard_name}"
            assert len(sresp.data) > 100000

    # 2. Status and catalog report 15 supported crops including Cotton
    st = client.get("/api/vit-status").get_json()
    assert len(st["supported_crops"]) == 15
    assert any(c.get("crop") == "Cotton" for c in st["supported_crops"])
    assert st["cnn_baseline_ready"] is True
    assert st["cotton_model_ready"] is True

    # 3. Unsupported explicit crop is never forced into PlantVillage or Cotton
    leaf_img = Image.new("RGB", (240, 240), (210, 220, 200))
    d = ImageDraw.Draw(leaf_img)
    d.ellipse((40, 40, 200, 200), fill=(55, 130, 50))
    d.ellipse((95, 95, 130, 125), fill=(90, 55, 30))
    synth_leaf = tmp_path / "synth_leaf.jpg"
    leaf_img.save(synth_leaf)

    r_unsup = vit_inference.diagnose_leaf_vit(str(synth_leaf), lang="en", registered_crop="Rice")
    assert r_unsup["diagnosis_state"] == "unsupported_crop"
    assert r_unsup["chemical_solution"] == "—"

    # 4. Cotton branch prediction + Telugu translation + OOD rejection when Cotton embedding fails cosine gate
    cotton_head = np.load(Path(vit_inference.__file__).resolve().parent.parent / "models" / "cotton_head.npz")
    centroids = np.asarray(cotton_head["cotton_centroids"], dtype=np.float32)
    bact_logits = centroids @ np.asarray(cotton_head["cotton_W"], dtype=np.float32) + np.asarray(cotton_head["cotton_b"], dtype=np.float32)
    best_bact_proto = int(np.argmax(bact_logits[:, 1]))
    bact_centroid = centroids[best_bact_proto] / np.linalg.norm(centroids[best_bact_proto])

    class FakeCottonSession:
        def get_inputs(self):
            return [type("Inp", (), {"name": "pixel_values"})()]

        def run(self, _out, feed):
            b = feed["pixel_values"].shape[0]
            logits = np.full((b, 38), -4.0, dtype=np.float32)
            logits[:, 11] = 2.0  # Grape Black Rot trap if router were missing!
            feats = np.tile(bact_centroid, (b, 1)).astype(np.float32)
            return [logits, feats]

    with patch("vit_inference._get_session", return_value=FakeCottonSession()):
        r_cot_en = vit_inference.diagnose_leaf_vit(str(synth_leaf), lang="en", registered_crop="Cotton")
        r_cot_te = vit_inference.diagnose_leaf_vit(str(synth_leaf), lang="te", registered_crop="Cotton")

    assert r_cot_en["crop_name"] == "Cotton"
    assert "Bacterial Blight" in r_cot_en["disease_label"]
    assert r_cot_en["ood_rejected"] is False
    assert r_cot_en["chemical_solution"] != "—"
    assert "RSK" in r_cot_en["chemical_solution"]
    assert "పత్తి" in r_cot_te["crop_name"]
    assert "బాక్టీరియల్ ఆకు మచ్చ" in r_cot_te["disease_label"]

    # Out-of-distribution vector orthogonal to Cotton centroids must be rejected even if Cotton is selected
    ortho = np.zeros_like(bact_centroid)
    ortho[0] = 1.0
    ortho = ortho - np.dot(ortho, bact_centroid) * bact_centroid
    ortho = ortho / np.linalg.norm(ortho)

    class FakeOODSession:
        def get_inputs(self):
            return [type("Inp", (), {"name": "pixel_values"})()]

        def run(self, _out, feed):
            b = feed["pixel_values"].shape[0]
            logits = np.full((b, 38), -3.0, dtype=np.float32)
            logits[:, 11] = 1.5
            feats = np.tile(ortho, (b, 1)).astype(np.float32)
            return [logits, feats]

    with patch("vit_inference._get_session", return_value=FakeOODSession()):
        r_ood = vit_inference.diagnose_leaf_vit(str(synth_leaf), lang="en", registered_crop="Cotton")
    assert r_ood["ood_rejected"] is True
    assert r_ood["diagnosis_state"] in ("ood_rejected", "uncertain")
    assert r_ood["chemical_solution"] == "—"

    # 5. If local cached real test images exist, verify real Bacterial Blight & PlantVillage predictions end-to-end
    cotton_cache = Path(vit_inference.__file__).resolve().parent.parent / "datasets" / "cotton_hf_cache" / "cotton_raw"
    manifest_path = Path(vit_inference.__file__).resolve().parent.parent / "models" / "cotton_split_manifest.json"
    if cotton_cache.exists() and manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        test_ids = set(manifest.get("test_ids", []))
        bact_imgs = sorted(p for p in cotton_cache.rglob("img_*_lbl1.jpg") if int(p.name.split("_")[1]) in test_ids)
        assert len(bact_imgs) > 0, "Expected held-out Cotton Bacterial Blight image in local cache"
        with open(bact_imgs[0], "rb") as fh:
            resp = client.post(
                "/api/vit-diagnose",
                data={"image": (fh, bact_imgs[0].name), "lang": "en", "registered_crop": ""},
                content_type="multipart/form-data",
            )
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["crop_name"] == "Cotton"
        assert "Bacterial Blight" in body["disease_label"]
        assert body["ood_rejected"] is False
        assert body["attention_map_available"] is True


def test_chat_voice_multiturn_no_indexed_zero_and_asr_endpoint(client, monkeypatch, tmp_path):
    """Ensure chatbot never dumps developer 'indexed documents: 0', clarifies 1-word STT cuts, and STT accumulates multi-word speech."""
    import io
    from pathlib import Path
    from unittest.mock import patch
    import rag_engine

    empty_v = tmp_path / "no_vec"
    empty_k = tmp_path / "no_k"
    empty_k.mkdir()
    monkeypatch.setattr(rag_engine, "VECTOR_STORE_DIR", str(empty_v))
    monkeypatch.setattr(rag_engine, "KNOWLEDGE_DIR", str(empty_k))
    reset_rag_cache()

    profile = {
        "name": "Jhansi",
        "location": "Guntur, Andhra Pradesh",
        "district": "Guntur",
        "soil_type": "Black",
        "soil_ph": 7.2,
        "water_availability": "Medium",
        "season": "Kharif",
        "crop_type": "Cotton",
    }

    # 1. Single cut-off English word ("When") must clarify politely without dumping "indexed documents: 0"
    with patch("groq.Groq", side_effect=RuntimeError("offline")):
        r_when = client.post("/api/chat", json={"message": "When", "lang": "en", "profile": profile}).get_json()
    assert "indexed documents: 0" not in r_when["reply"].lower()
    assert "ingest_knowledge.py" not in r_when["reply"].lower()
    assert r_when["source_mode"] == "clarify_short_query"
    assert "full question" in r_when["reply"].lower()

    # 2. Telugu "పండించాలి" must give crop recommendation fallback in Telugu, never "indexed documents: 0"
    with patch("groq.Groq", side_effect=RuntimeError("offline")):
        r_te = client.post("/api/chat", json={"message": "పండించాలి", "lang": "te", "profile": profile}).get_json()
    assert "indexed documents: 0" not in r_te["reply"].lower()
    assert "ingest_knowledge.py" not in r_te["reply"].lower()
    assert "నాలెడ్జ్ బేస్" not in r_te["reply"]
    assert any(tok in r_te["reply"] for tok in ("పంట", "పత్తి", "జిల్లా", "RSK"))

    # 3. Full general farming question calls Groq LLM cleanly even when no PDFs are indexed
    class FakeCompletion:
        choices = [type("C", (), {"message": type("M", (), {"content": "Irrigate Cotton lightly at flowering stage if 7-day rainfall stays dry."})()})()]

    class FakeGroqClient:
        def __init__(self, api_key=None):
            self.chat = type("Chat", (), {"completions": type("Comp", (), {"create": lambda *a, **kw: FakeCompletion()})()})()

    with monkeypatch.context() as m:
        m.setenv("GROQ_API_KEY", "test-key")
        with patch("groq.Groq", FakeGroqClient):
            r_llm = client.post(
                "/api/chat",
                json={"message": "When should I water Cotton during flowering?", "lang": "en", "profile": profile},
            ).get_json()
    assert "Irrigate Cotton" in r_llm["reply"]
    assert "indexed documents: 0" not in r_llm["reply"].lower()

    # 4. /api/asr handles missing audio (400) and returns clean transcript via transcribe_audio
    r_asr_400 = client.post("/api/asr")
    assert r_asr_400.status_code == 400
    with patch("asr.transcribe_audio", return_value={"transcript": "When should I sow cotton?", "language": "en"}):
        r_asr_ok = client.post(
            "/api/asr",
            data={"audio": (io.BytesIO(b"RIFF\x00\x00\x00\x00WAVE"), "clip.webm"), "lang": "en"},
            content_type="multipart/form-data",
        )
    assert r_asr_ok.status_code == 200
    assert r_asr_ok.get_json()["transcript"] == "When should I sow cotton?"

    # 5. script.js configures continuous multi-result STT accumulation + Whisper fallback
    js_src = (Path(rag_engine.__file__).resolve().parent.parent / "script.js").read_text(encoding="utf-8")
    assert "recognition.continuous = true;" in js_src
    assert "recognition.interimResults = true;" in js_src
    assert "isIncompleteSingleWordVoiceFragment" in js_src
    assert "startChatWhisperFallbackRecorder" in js_src


def test_telugu_tts_pipeline_preprocessing_api_and_doctor_reasoning(client, tmp_path):
    """Verify Telugu TTS language detection, numeral/unit preprocessing, /api/tts fallback, and 10-section diagnosis fields."""
    from pathlib import Path
    from unittest.mock import patch
    from PIL import Image, ImageDraw
    import tts
    import vit_inference

    sample_te = (
        "మీ పత్తి పంటలో ఆకులు ముడుచుకుంటే, ముందుగా ఆకుల పైభాగం మరియు కింది భాగాన్ని పరిశీలించండి. "
        "పురుగుల లక్షణాలు కనిపిస్తే స్పష్టమైన ఫోటో తీసి పరీక్షించండి."
    )
    mixed_te = "మీ పంటకు pH 6.5, తేమ 25%, ధర ₹2,400 మరియు ఉష్ణోగ్రత 30°C (౦౧౨)."

    assert tts.detect_tts_language(sample_te, "auto") == "te"
    assert tts.detect_tts_language(mixed_te, "en") == "te"
    assert tts.detect_tts_language("Irrigate your crop in Kharif.", "auto") == "en"

    proc_te = tts.preprocess_tts_text(mixed_te, "te")
    assert "మీ పంటకు" in proc_te
    assert "25 శాతం" in proc_te
    assert "రూపాయలు" in proc_te
    assert "30 డిగ్రీల సెల్సియస్" in proc_te
    assert "012" in proc_te

    chunks = tts.chunk_tts_text(sample_te, max_chars=80)
    assert len(chunks) >= 2
    assert "".join(chunks).replace(" ", "") == sample_te.replace(" ", "")

    # /api/tts validation + mock MP3 payload + graceful offline fallback
    assert client.post("/api/tts", json={"text": ""}).status_code == 400
    with patch("tts.gTTS") as mock_gtts:
        def fake_write(buf):
            buf.write(b"ID3" + b"\x00" * 120)
        mock_gtts.return_value.write_to_fp.side_effect = fake_write
        r_ok = client.post("/api/tts", json={"text": sample_te, "lang": "auto"})
        assert r_ok.status_code == 200
        body = r_ok.get_json()
        assert body["language"] == "te"
        assert body["audio_url"].startswith("data:audio/mpeg;base64,")
        assert body["provider"] == "gtts"
        assert "మీ పత్తి పంటలో" in body["spoken_text"]

    with patch("tts.synthesize_speech_payload", side_effect=RuntimeError("offline")):
        r_err = client.post("/api/tts", json={"text": sample_te, "lang": "te"})
        assert r_err.status_code == 200
        ej = r_err.get_json()
        assert ej["audio_url"] is None
        assert ej["language"] == "te"
        assert ej["fallback"] == "browser_or_text"

    # Frontend strictly guards against sending Telugu text to non-Telugu browser voices & has Play Again / reasoning controls
    root = Path(tts.__file__).resolve().parent.parent
    js_src = (root / "script.js").read_text(encoding="utf-8")
    html_src = (root / "index.html").read_text(encoding="utf-8")
    assert "findGenuineBrowserVoice" in js_src
    assert "speakWithVerifiedBrowserVoice" in js_src
    assert "stopAllKisanAudio" in js_src
    assert "doctorSpeakReportBtn" in js_src
    assert "chatVoiceLangSelect" in html_src
    assert "chatPlayAgainBtn" in html_src

    # ViT status exposes all 6 Cotton classes including Leaf Curl Virus & diagnosis includes reasoning + when_to_seek_help
    st = client.get("/api/vit-status").get_json()
    cot = next(c for c in st["supported_crops"] if c["crop"] == "Cotton")
    assert len(cot["diseases"]) == 6
    assert any("Leaf Curl Virus" in d for d in cot["diseases"])

    leaf_img = Image.new("RGB", (240, 240), (210, 220, 200))
    d = ImageDraw.Draw(leaf_img)
    d.ellipse((40, 40, 200, 200), fill=(55, 130, 50))
    leaf_path = tmp_path / "leaf.jpg"
    leaf_img.save(leaf_path)
    diag_te = vit_inference.diagnose_leaf_vit(str(leaf_path), lang="te")
    assert diag_te.get("reasoning") and len(diag_te["reasoning"]) > 15
    assert diag_te.get("when_to_seek_help") and len(diag_te["when_to_seek_help"]) > 15


def test_unified_44_class_field_diagnosis_plantdoc_and_cotton_ood_suppression(client, tmp_path):
    """Verify unified 44-class field inference: accepts real field PlantDoc/Cotton leaves, suppresses bogus OOD candidates, and labels calibration honestly."""
    import json
    from pathlib import Path
    import numpy as np
    from PIL import Image
    import vit_inference

    # Reset cache so newly saved unified cotton_head.npz is loaded cleanly
    vit_inference._cotton_assets_cache = None

    # 1. Random visual noise -> must reject as OOD and withhold treatments; UI hides bogus OOD bars
    rng = np.random.default_rng(123)
    noise = rng.integers(0, 255, size=(224, 224, 3), dtype=np.uint8)
    noise_path = tmp_path / "random_noise.png"
    Image.fromarray(noise).save(noise_path)
    r_noise = vit_inference.diagnose_leaf_vit(str(noise_path), lang="en")
    assert r_noise["ood_rejected"] is True
    assert r_noise["chemical_solution"] == "—"
    js_src = (Path(vit_inference.__file__).resolve().parent.parent / "script.js").read_text(encoding="utf-8")
    assert "data.ood_rejected" in js_src

    # 2. If local cached datasets exist, verify real PlantDoc outdoor leaves & Cotton field leaves
    repo_root = Path(vit_inference.__file__).resolve().parent.parent
    pd_index = repo_root / "datasets" / "cotton_hf_cache" / "plantdoc_test" / "_pd_test_index.json"
    if pd_index.exists():
        rows = json.loads(pd_index.read_text(encoding="utf-8"))[:20]
        diagnosed = 0
        correct = 0
        for row in rows:
            res = vit_inference.diagnose_leaf_vit(row["path"], lang="en", registered_crop="")
            if res["diagnosis_state"] in ("high", "moderate"):
                diagnosed += 1
                assert res.get("reasoning") and res.get("treatment") != "—"
                assert res["confidence_metrics"]["calibrated"] is False
                top_cid = res["top_predictions"][0]["catalog_id"] if res["top_predictions"] else ""
                if str(row["label"]) == str(top_cid):
                    correct += 1
        assert diagnosed >= 16, f"Expected >=16/20 PlantDoc field leaves diagnosed (got {diagnosed})"
        assert correct >= 10, f"Expected >=10/20 correct on first 20 PlantDoc field test images (got {correct})"

    bd_curl = repo_root / "datasets" / "cotton_hf_cache" / "cotton_bangladesh_field" / "Curl_Virus"
    cot_manifest = repo_root / "models" / "cotton_split_manifest.json"
    if bd_curl.exists() and cot_manifest.exists():
        tids = set(json.loads(cot_manifest.read_text(encoding="utf-8"))["test_ids"])
        curl_imgs = [p for p in sorted(bd_curl.glob("img_*.jpg")) if 100000 + int(p.name.split("_")[1]) in tids][:4]
        assert curl_imgs
        curl_hits = []
        for cp in curl_imgs:
            r_curl_te = vit_inference.diagnose_leaf_vit(str(cp), lang="te", registered_crop="")
            if r_curl_te["diagnosis_state"] in ("high", "moderate"):
                assert "పత్తి" in r_curl_te["crop_name"]
                assert "ఆకు ముడత" in r_curl_te["disease_label"]
                assert r_curl_te["confidence_metrics"]["calibrated"] is False
                curl_hits.append(cp.name)
        assert len(curl_hits) >= 2, f"Expected >=2/4 held-out Curl Virus field leaves diagnosed (got {curl_hits})"












