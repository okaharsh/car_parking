"""Stage 3C End-to-End System Validation, Mandatory Scenarios & Scientific Integrity Audit."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import numpy as np
import pytest

from backend.main import SanjayaService, make_handler
from backend.retasking import POLICIES, RetaskingWorkflowService
from backend.retasking.uncertainty import cov_6x6_metrics
from backend.retasking import service as service_module


PROJECT_ROOT = Path(__file__).resolve().parents[1]
TRUTH_FORBIDDEN_IN_CAUSAL = {
    "dx0",
    "delta_v_m_s_truth",
    "true_miss_km",
    "true_risk_band",
    "pass_obs_by_slot",
}


def _collect_keys_recursive(obj: object, out: set[str] | None = None) -> set[str]:
    if out is None:
        out = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.add(str(k))
            _collect_keys_recursive(v, out)
    elif isinstance(obj, list):
        for item in obj:
            _collect_keys_recursive(item, out)
    return out


def _http_raw(url: str, method: str = "GET", body_bytes: bytes | None = None) -> tuple[int, dict]:
    headers = {"Content-Type": "application/json"} if body_bytes is not None else {}
    req = urllib.request.Request(url, data=body_bytes, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return int(resp.status), json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return int(err.code), json.loads(err.read().decode("utf-8"))


def test_stage3c_mandatory_scenarios_and_no_double_inflation():
    svc = RetaskingWorkflowService()

    # Scenario 1: No-manoeuvre control
    st_nom = svc.reset_session(seed=72001, trial_idx=0, manoeuvre_object=None, delta_v_m_s=0.0, max_observations=0)
    assert st_nom["causal_anomaly_detector"]["objects"]["object_a"]["anomaly_flagged"] is False
    assert st_nom["causal_anomaly_detector"]["objects"]["object_b"]["anomaly_flagged"] is False
    assert st_nom["conjunction"]["before_observations"]["anomaly_cov_applied"] == {
        "object_a": False,
        "object_b": False,
    }

    # Scenario 2: Controlled radial manoeuvre on Object A (+25 m/s R, sufficient for 0..1500s window)
    st_a = svc.reset_session(
        seed=72000, trial_idx=1, manoeuvre_object="object_a", ric_direction="R", delta_v_m_s=25.0, max_observations=4
    )
    assert st_a["causal_anomaly_detector"]["objects"]["object_a"]["anomaly_flagged"] is True
    assert st_a["causal_anomaly_detector"]["objects"]["object_b"]["anomaly_flagged"] is False
    assert st_a["conjunction"]["before_observations"]["anomaly_cov_applied"] == {
        "object_a": True,
        "object_b": False,
    }
    obs_a = svc.execute_next_observation()
    assert obs_a["executed"] is True
    assert obs_a["ekf_update"]["posterior_is_psd"] is True

    # Scenario 3: Controlled in-track manoeuvre on Object B (+5 m/s I) + check NO double application across slots
    st_b = svc.reset_session(
        seed=72000, trial_idx=1, manoeuvre_object="object_b", ric_direction="I", delta_v_m_s=5.0, max_observations=0
    )
    assert st_b["causal_anomaly_detector"]["objects"]["object_b"]["anomaly_flagged"] is True
    pre_sigma_b = st_b["conjunction"]["before_observations"]["sigma_miss_tca_km"]
    pre_rss_b = st_b["conjunction"]["before_observations"]["object_b_pos_rss_std_km"]
    # Step through multiple visibility evaluations at slots 0..4 without executing obs -> covariance must NOT re-inflate
    for slot in range(5):
        svc._slot_visibility_and_eligible(slot)
    tca_check = svc._compute_tca_screening(svc._states_curr, svc._covs_curr, svc._curr_offsets)
    assert tca_check["sigma_miss_tca_km"] == pytest.approx(pre_sigma_b, abs=1e-6)
    assert tca_check["object_b_pos_rss_std_km"] == pytest.approx(pre_rss_b, abs=1e-6)

    # Scenario 4: Forced false alarm on clean scenario (0 m/s delta-V)
    st_fa = svc.reset_session(
        seed=73000,
        trial_idx=0,
        manoeuvre_object=None,
        delta_v_m_s=0.0,
        force_false_anomaly_on="object_a",
        policy="DECISION_IMPACT",
        max_observations=4,
    )
    assert st_fa["causal_anomaly_detector"]["objects"]["object_a"]["anomaly_flagged"] is True
    assert st_fa["causal_anomaly_detector"]["objects"]["object_a"]["anomaly_forced"] is True
    assert st_fa["conjunction"]["before_observations"]["anomaly_cov_applied"] == {
        "object_a": True,
        "object_b": False,
    }
    for _ in range(3):
        res_fa = svc.execute_next_observation()
        assert res_fa["executed"] is True
        assert res_fa["ekf_update"]["posterior_is_psd"] is True


def hide_both_objects(monkeypatch):
    """Put every object below the station's mask, as the estimate sees it."""
    real = service_module.compute_pointing_geometry
    monkeypatch.setattr(service_module, "compute_pointing_geometry", lambda *a: {**real(*a), "visible": False})


def test_stage3c_visibility_masked_budget_and_mid_run_policy_switching(monkeypatch):
    svc = RetaskingWorkflowService()

    # Zero station visibility across ALL 9 pass slots -> zero observations fabricated
    svc.reset_session(seed=72000, trial_idx=1, manoeuvre_object="object_b", delta_v_m_s=5.0, max_observations=6)
    total_slots = len(svc._context["pass_offsets"])
    hide_both_objects(monkeypatch)

    for _ in range(total_slots):
        rec = svc.recommend_next_observation()
        assert rec["visibility_available"] is False
        assert rec["can_observe"] is False
        assert rec["selected_target"] is None
        step = svc.execute_next_observation()
        assert step["executed"] is False
        assert step["observation"] is None

    final_st = svc.get_state()
    assert final_st["progress"]["pass_complete"] is True
    assert final_st["progress"]["total_observations_executed"] == 0
    assert final_st["conjunction"]["delta"]["observations_executed"] == 0

    monkeypatch.undo()

    # Policy switching mid-simulation preserves causal log and respects policies
    svc.reset_session(
        seed=72000, trial_idx=1, manoeuvre_object="object_b", delta_v_m_s=5.0, policy="DECISION_IMPACT", max_observations=6
    )
    assert svc.execute_next_observation()["executed"] is True
    svc.select_policy("UNCERTAINTY_ONLY")
    assert svc.execute_next_observation()["observation"]["policy"] == "UNCERTAINTY_ONLY"
    svc.select_policy("ROUND_ROBIN")
    assert svc.execute_next_observation()["observation"]["policy"] == "ROUND_ROBIN"
    assert len(svc.get_state()["observation_log"]) == 3

    svc.select_policy("CATALOGUE_ONLY")
    cat_step = svc.execute_next_observation()
    assert cat_step["executed"] is False
    assert len(svc.get_state()["observation_log"]) == 3


def test_stage3c_scientific_integrity_psd_and_provenance_audit():
    svc = RetaskingWorkflowService()
    st = svc.reset_session(seed=72000, trial_idx=1, manoeuvre_object="object_b", delta_v_m_s=5.0, max_observations=6)

    # Audit causal surfaces for zero hidden truth leakage
    causal_surfaces = [
        st["causal_anomaly_detector"],
        st["next_recommendation"],
        st["conjunction"],
        svc.get_policies(),
    ]
    for surface in causal_surfaces:
        found = _collect_keys_recursive(surface)
        assert TRUTH_FORBIDDEN_IN_CAUSAL.isdisjoint(found), f"Truth keys leaked: {TRUTH_FORBIDDEN_IN_CAUSAL & found}"

    # Verify EKF symmetry + PSD at every step and after reset replay
    for _ in range(4):
        obs = svc.execute_next_observation()
        assert obs["executed"] is True
        assert obs["simulation_label"] == "SIMULATED"
        for key in ("object_a", "object_b"):
            m = cov_6x6_metrics(svc._covs_curr[key])
            assert m["symmetry_max_error"] < 1e-10
            assert m["is_psd"] is True
            assert np.all(np.isfinite(svc._states_curr[key]))

    conj = svc.get_conjunction_results()
    assert conj["simulation_label"] == "SIMULATED"
    assert conj["collision_probability_valid"] is False
    assert conj["autonomous_collision_avoidance"] is False
    assert "not live sensor observations" in conj["sgp4_vs_cowell_baseline"]["sgp4_provenance"].lower()

    # Frontend scientific integrity static check: no Pc claims or autonomous avoidance claims
    html_txt = (PROJECT_ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    assert "SIMULATED" in html_txt
    assert "Not valid collision probability" in html_txt
    assert "no autonomous collision avoidance" in html_txt


def test_stage3c_http_validation_error_handling_and_catalogue_pipeline():
    svc = SanjayaService()
    assert len(svc.catalogue) > 0
    pos = svc.propagate_current_positions()
    assert pos["metadata"]["successful_count"] > 0

    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(svc))
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"

    try:
        # Invalid inputs return structured HTTP 400 without crashing server
        code, err = _http_raw(f"{base}/api/retasking/reset", "POST", json.dumps({"delta_v_m_s": -1.0}).encode())
        assert code == 400 and "error" in err

        code, err = _http_raw(f"{base}/api/retasking/reset", "POST", json.dumps({"seed": -5}).encode())
        assert code == 400 and "error" in err

        code, err = _http_raw(f"{base}/api/retasking/reset", "POST", json.dumps({"unknown_arg": 1}).encode())
        assert code == 400 and "error" in err

        code, err = _http_raw(f"{base}/api/retasking/reset", "POST", b"{bad json")
        assert code == 400 and "error" in err

        code, err = _http_raw(f"{base}/api/retasking/compare?n_trials=0", "GET")
        assert code == 400 and "error" in err

        # Valid repeated reset & replay determinism over HTTP
        r1_code, r1 = _http_raw(f"{base}/api/retasking/reset", "POST", json.dumps({"seed": 72000, "trial_idx": 1}).encode())
        r2_code, r2 = _http_raw(f"{base}/api/retasking/reset", "POST", json.dumps({"seed": 72000, "trial_idx": 1}).encode())
        assert r1_code == 200 and r2_code == 200
        assert r1["conjunction"]["before_observations"] == r2["conjunction"]["before_observations"]
        assert r1["next_recommendation"]["selected_target"] == r2["next_recommendation"]["selected_target"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
