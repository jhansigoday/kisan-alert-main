"""
tests/test_upgrades.py — End-to-end verification tests for:
1. ViT ONNX inference status, low-confidence/missing-model honesty, attention overlay, & evaluate.py metrics
2. ChromaDB RAG PDF ingestion, retrieval with document+page citations, & not-found honesty
3. Mandi price forecasting backtest metrics vs naive baseline & /api/mandi-forecast endpoint
4. Weather-based disease risk YAML rules & /api/disease-risk-alert (EN + TE + Twilio SMS handling)
5. Existing core Flask routes regression check
"""

import json
import os
import sys
from unittest.mock import patch

import fitz
import numpy as np
import pandas as pd
import pytest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, REPO_ROOT)
sys.path.insert(0, os.path.join(REPO_ROOT, "api"))

import index as app_module  # noqa: E402
from evaluate import compute_classification_metrics  # noqa: E402
from ingest_knowledge import ingest_pdfs  # noqa: E402
from rag_engine import retrieve_knowledge, reset_rag_cache  # noqa: E402
from train_mandi_forecast import compute_forecast_metrics, naive_persistence_forecast  # noqa: E402
from vit_inference import _build_attention_overlay, _is_crop_compatible, diagnose_leaf_vit  # noqa: E402
from disease_risk import evaluate_disease_risk  # noqa: E402


@pytest.fixture
def client():
    app_module.app.config["TESTING"] = True
    with app_module.app.test_client() as c:
        yield c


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
