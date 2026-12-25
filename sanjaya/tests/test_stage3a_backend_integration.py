"""Stage 3A End-to-End Backend Integration Tests for Intelligent Retasking."""

from __future__ import annotations

import gzip
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from backend.main import SanjayaService, make_handler
from backend.retasking import POLICIES, RetaskingWorkflowService
from backend.retasking import service as service_module


def _http_json(url: str, method: str = "GET", payload: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return int(resp.status), json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return int(err.code), json.loads(err.read().decode("utf-8"))


def test_stage3a_end_to_end_manoeuvre_retasking_and_causal_isolation():
    svc = RetaskingWorkflowService()
    state0 = svc.reset_session(
        seed=72000,
        trial_idx=1,
        manoeuvre_object="object_b",
        ric_direction="I",
        delta_v_m_s=5.0,
        policy="DECISION_IMPACT",
        max_observations=6,
    )

    assert state0["simulation_label"] == "SIMULATED"
    assert state0["collision_probability_valid"] is False
    assert state0["autonomous_collision_avoidance"] is False
    assert state0["scenario"]["norad_a"] == 30802
    assert state0["scenario"]["norad_b"] == 33741

    baseline = state0["scenario"]["baseline_reconciliation"]
    assert baseline["sgp4_screening_miss_km"] == pytest.approx(3.396009, abs=1e-4)
    assert baseline["cowell_j2_nominal_miss_km"] == pytest.approx(3.410024, abs=1e-4)

    det = state0["causal_anomaly_detector"]
    assert det["objects"]["object_b"]["anomaly_flagged"] is True
    assert det["objects"]["object_a"]["anomaly_flagged"] is False
    assert det["objects"]["object_b"]["trigger_offset_seconds"] is not None

    # Strict truth isolation: causal summary and recommendation never leak hidden truth keys
    forbidden_keys = {"dx0", "delta_v_m_s_truth", "true_miss_km", "true_risk_band", "injection_offset_seconds"}
    assert forbidden_keys.isdisjoint(det.keys())
    assert forbidden_keys.isdisjoint(det["objects"]["object_b"].keys())

    rec = state0["next_recommendation"]
    assert rec["can_observe"] is True
    assert rec["visibility_available"] is True
    assert rec["selected_target"] in ("object_a", "object_b")
    for cand_scores in rec["candidate_scores"].values():
        assert forbidden_keys.isdisjoint(cand_scores.keys())
        assert cand_scores["prob_model"] == "3D_RAO_BLACKWELLIZED_SOBOL"

    pre_sigma = state0["conjunction"]["before_observations"]["sigma_miss_tca_km"]
    pre_entropy = state0["conjunction"]["before_observations"]["tca_category_entropy_nats"]
    assert state0["conjunction"]["before_observations"]["anomaly_cov_applied"] == {
        "object_a": False,
        "object_b": True,
    }

    # Execute up to 4 simulated observations and confirm EKF + TCA screening improvement
    executed_steps = 0
    for _ in range(4):
        obs_res = svc.execute_next_observation()
        assert obs_res["executed"] is True
        assert obs_res["ekf_update"]["joseph_form"] is True
        assert obs_res["ekf_update"]["posterior_is_psd"] is True
        assert obs_res["ekf_update"]["pos_rss_reduction_km"] > 0.0
        assert obs_res["observation"]["elevation_deg"] >= 15.0
        assert obs_res["observation"]["light_time_model"] == "two_way"
        executed_steps += 1

    assert executed_steps == 4
    after_conj = svc.get_conjunction_results()
    assert after_conj["delta"]["observations_executed"] == 4
    assert after_conj["after_observations"]["sigma_miss_tca_km"] < pre_sigma
    assert after_conj["after_observations"]["tca_category_entropy_nats"] != pre_entropy


def test_stage3a_no_manoeuvre_control_and_policy_behaviors():
    svc = RetaskingWorkflowService()

    # 1. Clean no-manoeuvre control does not falsely apply manoeuvre covariance
    clean_state = svc.reset_session(
        seed=72001,
        manoeuvre_object=None,
        delta_v_m_s=0.0,
        policy="CATALOGUE_ONLY",
    )
    assert clean_state["causal_anomaly_detector"]["objects"]["object_a"]["anomaly_flagged"] is False
    assert clean_state["causal_anomaly_detector"]["objects"]["object_b"]["anomaly_flagged"] is False
    assert clean_state["conjunction"]["before_observations"]["anomaly_cov_applied"] == {
        "object_a": False,
        "object_b": False,
    }

    # CATALOGUE_ONLY must never schedule observations
    rec_cat = svc.recommend_next_observation()
    assert rec_cat["can_observe"] is False
    assert rec_cat["selected_target"] is None
    exec_cat = svc.execute_next_observation()
    assert exec_cat["executed"] is False
    assert exec_cat["observation"] is None

    # 2. Switch to ROUND_ROBIN and verify alternation once both targets are visible
    svc.reset_session(seed=72001, manoeuvre_object="object_b", delta_v_m_s=5.0, policy="ROUND_ROBIN", max_observations=5)
    rr_targets = []
    for _ in range(4):
        obs = svc.execute_next_observation()
        assert obs["executed"] is True
        rr_targets.append(obs["observation"]["target"])
    # Slots 0-1 only object_a is visible above 15 deg mask; slots 2-3 alternate object_b -> object_a
    assert rr_targets == ["object_a", "object_a", "object_b", "object_a"]

    # 3. Switch mid-session to UNCERTAINTY_ONLY and verify trace selection rule
    pol_res = svc.select_policy("UNCERTAINTY_ONLY")
    assert pol_res["active_policy"] == "UNCERTAINTY_ONLY"
    rec_unc = pol_res["recommendation_preview"]
    assert rec_unc["can_observe"] is True
    traces = {k: v["local_pos_trace_km2"] for k, v in rec_unc["candidate_scores"].items()}
    assert rec_unc["selected_target"] == max(traces, key=traces.__getitem__)


def hide_both_objects(monkeypatch):
    """Put every object below the station's mask, as the estimate sees it."""
    real = service_module.compute_pointing_geometry
    monkeypatch.setattr(service_module, "compute_pointing_geometry", lambda *a: {**real(*a), "visible": False})


def test_stage3a_visibility_unavailable_and_budget_exhausted_never_fabricate(monkeypatch):
    svc = RetaskingWorkflowService()
    svc.reset_session(seed=72000, manoeuvre_object="object_b", delta_v_m_s=5.0, max_observations=1)

    # First observation consumes full budget=1
    first = svc.execute_next_observation()
    assert first["executed"] is True
    assert first["budget_remaining"] == 0

    # Budget exhausted -> must refuse without fabricating measurement
    second = svc.execute_next_observation()
    assert second["executed"] is False
    assert second["observation"] is None
    assert svc.get_conjunction_results()["delta"]["observations_executed"] == 1

    # Mask all visibility on slot 0 -> must report visibility_available=False and advance cleanly
    svc.reset_session(seed=72000, manoeuvre_object="object_b", delta_v_m_s=5.0, max_observations=3)
    hide_both_objects(monkeypatch)
    rec_masked = svc.recommend_next_observation()
    assert rec_masked["visibility_available"] is False
    assert rec_masked["can_observe"] is False
    assert rec_masked["selected_target"] is None

    res_masked = svc.execute_next_observation()
    assert res_masked["executed"] is False
    assert res_masked["observation"] is None
    assert svc.get_state()["progress"]["slot"] == 1
    assert svc.get_state()["progress"]["total_observations_executed"] == 0


def test_stage3a_paired_policy_comparison_covers_all_four_policies():
    svc = RetaskingWorkflowService()
    svc.reset_session(seed=72000, manoeuvre_object="object_b", delta_v_m_s=5.0, max_observations=6)
    comp = svc.get_policy_comparison(n_trials=1)
    assert comp["mode"] == "SINGLE_PAIRED_TRIAL"
    assert comp["simulation_label"] == "SIMULATED"
    assert comp["collision_probability_valid"] is False
    assert set(comp["policies"].keys()) == set(POLICIES)
    assert comp["policies"]["CATALOGUE_ONLY"]["total_observations"] == 0
    assert comp["policies"]["DECISION_IMPACT"]["total_observations"] > 0
    for pol_res in comp["policies"].values():
        assert pol_res["posterior_a_is_psd"] is True
        assert pol_res["posterior_b_is_psd"] is True


def test_stage3a_http_endpoints_and_existing_routes_integration():
    svc = SanjayaService()
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(svc))
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"

    try:
        # Verify existing API routes remain healthy
        code, status_payload = _http_json(f"{base}/api/status")
        assert code == 200
        assert "freshness" in status_payload

        code, pols = _http_json(f"{base}/api/retasking/policies")
        assert code == 200
        assert pols["active_policy"] == "DECISION_IMPACT"
        assert [p["id"] for p in pols["policies"]] == list(POLICIES)

        # Reset scenario cleanly via POST
        code, reset_payload = _http_json(
            f"{base}/api/retasking/reset",
            method="POST",
            payload={
                "seed": 72000,
                "trial_idx": 1,
                "manoeuvre_object": "object_b",
                "ric_direction": "I",
                "delta_v_m_s": 5.0,
                "policy": "DECISION_IMPACT",
                "max_observations": 4,
            },
        )
        assert code == 200
        assert reset_payload["active_policy"] == "DECISION_IMPACT"
        assert reset_payload["causal_anomaly_detector"]["objects"]["object_b"]["anomaly_flagged"] is True

        # Switch policy and validate error handling on invalid policy
        code_bad, bad_payload = _http_json(
            f"{base}/api/retasking/policy",
            method="POST",
            payload={"policy": "INVALID_POLICY"},
        )
        assert code_bad == 400
        assert "error" in bad_payload

        code, pol_sel = _http_json(
            f"{base}/api/retasking/policy",
            method="POST",
            payload={"policy": "DECISION_IMPACT"},
        )
        assert code == 200
        assert pol_sel["recommendation_preview"]["can_observe"] is True

        # Recommend & Execute simulated observation via HTTP
        code, rec_http = _http_json(f"{base}/api/retasking/recommend")
        assert code == 200
        assert rec_http["selected_target"] in ("object_a", "object_b")

        code, obs_http = _http_json(f"{base}/api/retasking/observe", method="POST", payload={})
        assert code == 200
        assert obs_http["executed"] is True
        assert obs_http["ekf_update"]["posterior_is_psd"] is True

        code, conj_http = _http_json(f"{base}/api/retasking/conjunction")
        assert code == 200
        assert conj_http["delta"]["observations_executed"] == 1
        assert conj_http["collision_probability_valid"] is False

        code, cmp_http = _http_json(f"{base}/api/retasking/compare?n_trials=1")
        assert code == 200
        assert set(cmp_http["policies"].keys()) == set(POLICIES)

        code, state_http = _http_json(f"{base}/api/retasking/state")
        assert code == 200
        assert state_http["progress"]["total_observations_executed"] == 1
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


LIVE_SNAPSHOT = Path(__file__).parent / "fixtures" / "live_snapshot_20261209"


def _frozen_live_service(tmp_path: Path) -> SanjayaService:
    """A live service on a private copy of the 9 December snapshot, with no providers."""
    catalogue = tmp_path / "omm_catalogue.json"
    catalogue.write_bytes(gzip.decompress((LIVE_SNAPSHOT / "omm_catalogue.json.gz").read_bytes()))
    for name in ("omm_metadata.json", "conjunction_events.json"):
        (tmp_path / name).write_bytes((LIVE_SNAPSHOT / name).read_bytes())
    return SanjayaService(
        catalogue_path=catalogue,
        metadata_path=tmp_path / "omm_metadata.json",
        events_path=tmp_path / "conjunction_events.json",
        live_db_path=tmp_path / "live.db",
        live_providers={},
    )


def test_retasking_reference_fixture_isolated_from_live_catalogue(tmp_path):
    """Live catalogue retains operational groups & Dec-9 epochs while Retasking replay uses Dec-7 fixture."""
    from backend.retasking import load_retasking_reference_pair

    ref_records = load_retasking_reference_pair()
    ref_by_norad = {int(r["NORAD_CAT_ID"]): r for r in ref_records}
    assert ref_by_norad[30802]["EPOCH"] == "2026-12-07T05:25:59.297664"
    assert ref_by_norad[33741]["EPOCH"] == "2026-12-07T04:39:10.372320"

    live_svc = _frozen_live_service(tmp_path)
    live_by_norad = {int(r["NORAD_CAT_ID"]): r for r in live_svc.catalogue}
    assert len(live_by_norad) >= 3100
    assert 30802 in live_by_norad and 33741 in live_by_norad
    # Live catalogue keeps current Dec-9 elements instead of Dec-7 fixture records
    assert live_by_norad[30802]["EPOCH"] != ref_by_norad[30802]["EPOCH"]
    # Controlled Retasking replay initiated via SanjayaService preserves the Dec-7 calibrated baseline
    rt_state = live_svc.get_retasking_service().get_state()
    br = rt_state["scenario"]["baseline_reconciliation"]
    assert br["sgp4_screening_miss_km"] == pytest.approx(3.396009, abs=1e-4)
    assert br["cowell_j2_nominal_miss_km"] == pytest.approx(3.410024, abs=1e-4)
    # Live conjunction screening uses live catalogue objects, not Dec-7 fixture elements
    ev_meta = live_svc.events_data["metadata"]
    assert ev_meta["objects_screened"] == len(live_svc.catalogue)
    assert ev_meta["window_start_utc"].startswith("2026-12-09")
