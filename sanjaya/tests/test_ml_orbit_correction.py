"""Deterministic Unit & Integration Tests for Phase 4 Physics-Informed ML Orbit Correction."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import numpy as np
import pytest

from backend.main import SanjayaService, make_handler
from backend.orbital.propagator import load_catalogue
from backend.retasking import (
    DEFAULT_SCREEN_START_UTC,
    MLCorrectionConfig,
    PhysicsInformedMLCorrector,
    extract_physics_informed_features,
    train_and_evaluate_ml_corrector,
)
from backend.retasking.ml_correction import _build_disjoint_splits, _generate_split_samples
from backend.retasking.uncertainty import SimulatedCovarianceModel


def _http_json(url: str, method: str = "GET", payload: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return int(resp.status), json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return int(err.code), json.loads(err.read().decode("utf-8"))


def test_ml_config_validation_rejects_booleans_and_invalid_bounds():
    with pytest.raises(ValueError):
        MLCorrectionConfig(ridge_alpha=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        MLCorrectionConfig(ensemble_size=2)
    with pytest.raises(ValueError):
        MLCorrectionConfig(min_altitude_km=1200.0, max_altitude_km=500.0)
    with pytest.raises(ValueError):
        MLCorrectionConfig(ood_soft_quantile=1.0)
    with pytest.raises(ValueError):
        MLCorrectionConfig(horizon_seconds_grid=(float("nan"),))


def test_strict_train_eval_isolation_and_zero_feature_leakage():
    records = load_catalogue()
    splits = _build_disjoint_splits(records, seed=44000, n_train=16, n_val=4, n_eval=6)
    tr_ids = set(splits["train_norad_ids"])
    va_ids = set(splits["val_norad_ids"])
    ev_ids = set(splits["eval_norad_ids"])
    assert not (tr_ids & va_ids)
    assert not (tr_ids & ev_ids)
    assert not (va_ids & ev_ids)
    assert 30802 in ev_ids and 33741 in ev_ids

    horizons = (600.0, 1800.0, 3600.0)
    tr_samples = _generate_split_samples(splits["train_records"], horizons_s=horizons, split_name="TRAIN")
    va_samples = _generate_split_samples(splits["val_records"], horizons_s=horizons, split_name="VALIDATION")

    # Identical state/horizon/bstar produces bit-for-bit identical features regardless of NORAD identity
    x0 = tr_samples[0]["x0_teme"]
    f1, _ = extract_physics_informed_features(x0, 1800.0, bstar=0.0002)
    f2, _ = extract_physics_informed_features(x0, 1800.0, bstar=0.0002)
    assert np.array_equal(f1, f2)

    m1 = PhysicsInformedMLCorrector(MLCorrectionConfig(horizon_seconds_grid=horizons))
    m1.fit_from_samples(tr_samples, va_samples, train_norad_ids=splits["train_norad_ids"], eval_norad_ids=splits["eval_norad_ids"])

    # Training weights/scaler depend ONLY on train_samples (never on eval set)
    m2 = PhysicsInformedMLCorrector(MLCorrectionConfig(horizon_seconds_grid=horizons))
    m2.fit_from_samples(tr_samples, None, train_norad_ids=splits["train_norad_ids"], eval_norad_ids=[999999])
    assert np.allclose(m1._feat_mean, m2._feat_mean, atol=0.0)
    assert np.allclose(m1._weights[0], m2._weights[0], atol=0.0)

    # Contaminated train/eval IDs raise explicitly
    with pytest.raises(RuntimeError, match="contamination"):
        m1.fit_from_samples(tr_samples, va_samples, eval_norad_ids=[splits["train_norad_ids"][0]])


def test_ood_domain_and_uncertainty_gating_falls_back_cleanly():
    records = load_catalogue()
    out = train_and_evaluate_ml_corrector(
        records=records,
        config=MLCorrectionConfig(horizon_seconds_grid=(600.0, 1800.0, 3600.0, 5400.0)),
    )
    corrector = out["corrector"]
    ev_report = out["evaluation"]
    hm = ev_report["heldout_metrics"]

    assert ev_report["dataset_isolation"]["zero_overlap_verified"] is True
    assert hm["pos_rmse_improvement_pct"] > 0.0
    assert hm["all_covariances_psd"] is True
    assert hm["mean_sgp4_cowell_disagreement_km"] > 0.0
    assert ev_report["ood_fallback_verification"]["all_fell_back_safely"] is True

    # Test synthetic GEO-altitude OOD state & high-eccentricity state -> exact baseline fallback
    p_cov = SimulatedCovarianceModel("baseline").build_teme_covariance(
        np.array([42164.0, 0.0, 0.0]), np.array([0.0, 3.07, 0.0]), age_hours=4.0
    )
    geo_pred = corrector.predict_state_correction(
        x0_teme=np.array([42164.0, 0.0, 0.0, 0.0, 3.07, 0.0]),
        dt_seconds=1800.0,
        baseline_cov_teme=p_cov,
    )
    assert geo_pred["fallback_to_baseline"] is True
    assert geo_pred["gate_weight"] == 0.0
    assert np.array_equal(geo_pred["corrected_state_teme"], geo_pred["baseline_state_teme"])
    assert np.allclose(geo_pred["corrected_cov_teme"], p_cov, atol=1e-12)
    assert any("ALTITUDE_OOD" in r for r in geo_pred["fallback_reasons"])

    # Over-horizon (6 hours) fallback on held-out LEO state
    eval_rec0 = out["splits"]["eval_records"][0]
    from backend.screening.conjunction import initialize_satellite, propagate_satrec
    p0, v0, _ = propagate_satrec(initialize_satellite(eval_rec0), DEFAULT_SCREEN_START_UTC)
    long_pred = corrector.predict_state_correction(
        x0_teme=np.array(p0 + v0),
        dt_seconds=21600.0,
    )
    assert long_pred["fallback_to_baseline"] is True
    assert long_pred["gate_weight"] == 0.0
    assert any("HORIZON_OOD" in r for r in long_pred["fallback_reasons"])


def test_ml_correction_http_api_contract_provenance_and_validation():
    svc = SanjayaService()
    handler_cls = make_handler(svc)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"

    try:
        code, st = _http_json(f"{base}/api/ml-correction/status")
        assert code == 200
        assert st["operational_accuracy_claimed"] is False
        assert st["truth_vectors_exposed"] is False
        assert st["provenance_contract"]["catalogue_inputs"] == "PUBLIC"
        assert st["provenance_contract"]["reference_truth_trajectories"] == "SIMULATED"

        bad_tr, _ = _http_json(f"{base}/api/ml-correction/train", method="POST", payload={"ridge_alpha": True})
        assert bad_tr == 400
        bad_pr, _ = _http_json(f"{base}/api/ml-correction/predict", method="POST", payload={"norad_id": 99999999})
        assert bad_pr == 400
        bad_bm, _ = _http_json(f"{base}/api/ml-correction/benchmark", method="POST", payload={"extra": 1})
        assert bad_bm == 400

        code, pred = _http_json(
            f"{base}/api/ml-correction/predict",
            method="POST",
            payload={"norad_id": 33741, "dt_seconds": 1800.0},
        )
        assert code == 200
        assert pred["provenance"]["inference_truth_used"] is False
        assert pred["provenance"]["ml_corrected_state"] == "PREDICTED"
        assert pred["split_membership"] == "EVAL_HELD_OUT"
        assert pred["fallback_to_baseline"] is False
        assert pred["gate_weight"] > 0.0
        assert pred["cov_metrics_teme"]["is_psd"] is True
        assert "NOT true orbital error" in pred["disagreement_note"]

        # Over-horizon prediction via HTTP enforces OOD fallback cleanly
        code, ood_pred = _http_json(
            f"{base}/api/ml-correction/predict",
            method="POST",
            payload={"norad_id": 33741, "dt_seconds": 21600.0},
        )
        assert code == 200
        assert ood_pred["fallback_to_baseline"] is True
        assert ood_pred["gate_weight"] == 0.0

        code, ev = _http_json(f"{base}/api/ml-correction/evaluate")
        assert code == 200
        assert ev["dataset_isolation"]["zero_overlap_verified"] is True
        assert ev["ood_fallback_verification"]["all_fell_back_safely"] is True
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
