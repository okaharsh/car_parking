"""Focused Deterministic Tests for Phase 5 Intelligent Sensor Retasking & Active Planning."""

from __future__ import annotations

import json
import math
import threading
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer

import numpy as np
import pytest

from backend.main import SanjayaService, make_handler
from backend.retasking import (
    ALMATY_STATION,
    DEFAULT_SCENARIO_NORADS,
    DEFAULT_SCREEN_START_UTC,
    OPTIMIZER_METHODS,
    SCHEDULING_MODES,
    RetaskingPlannerConfig,
    SimulatedLidarConfig,
    SimulatedSensorAsset,
    compute_expected_information_gain,
    compute_target_priorities,
    default_simulated_sensor_network,
    diff_schedules,
    generate_observation_opportunities,
    load_retasking_reference_pair,
    plan_observation_schedule,
    run_retasking_scheduler_benchmark,
    select_crossing_scenario,
    validate_schedule_constraints,
)
from backend.retasking.scheduler import _build_default_planning_scenario


def _http_json(url: str, method: str = "GET", payload: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return int(resp.status), json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return int(err.code), json.loads(err.read().decode("utf-8"))


def test_config_and_sensor_asset_validation_rejects_invalid_inputs():
    with pytest.raises(ValueError):
        RetaskingPlannerConfig(mode="MAGIC_POLICY")
    with pytest.raises(ValueError):
        RetaskingPlannerConfig(global_max_observations=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        RetaskingPlannerConfig(planning_horizon_seconds=float("nan"))
    with pytest.raises(ValueError):
        SimulatedSensorAsset(sensor_id="", sensor_config=SimulatedLidarConfig(station=ALMATY_STATION))
    with pytest.raises(ValueError):
        SimulatedSensorAsset(
            sensor_id="SNS_BAD",
            sensor_config=SimulatedLidarConfig(station=ALMATY_STATION),
            obs_duration_seconds=-5.0,
        )


def test_eig_non_negative_and_handles_missing_or_non_pd_covariance():
    sc = _build_default_planning_scenario(seed=91000, manoeuvre_on_b=False)
    sensors = default_simulated_sensor_network()
    radar = [s for s in sensors if s.sensor_type == "radar"][0]
    tgt_a = sc["targets"][0]
    tgt_b = sc["targets"][1]
    t_obs = sc["t_anchor"] + timedelta(seconds=1620.0)

    # Propagate baseline roughly to visible Almaty slot
    from backend.retasking.ekf import ProcessNoiseConfig, _propagate_state_and_cov
    from backend.retasking.uncertainty import UncertaintyPropagator
    prop = UncertaintyPropagator()
    pn = ProcessNoiseConfig("cwna_ric")
    xa, pa = _propagate_state_and_cov(tgt_a["state_teme"], tgt_a["cov_teme"], 1620.0, prop, pn)

    # EKF EIG sanity: strictly finite, positive, PD posterior, and trace reduction >= 0
    eig_ekf = compute_expected_information_gain(
        x_pred=xa,
        p_pred=pa,
        obs_timestamp_utc=t_obs,
        sensor_asset=radar,
        estimator_mode="ekf",
        conjunction_partner=tgt_b,
        tca_utc=sc["tca_utc"],
        propagator=prop,
        process_noise=pn,
    )
    assert eig_ekf["valid"] is True
    assert eig_ekf["eig_logdet_nats"] > 0.0
    assert eig_ekf["trace_reduction_km2"] >= 0.0
    assert eig_ekf["conjunction_miss_var_reduction_km2"] >= 0.0
    assert eig_ekf["posterior_cov_valid"] is True

    # UKF nonlinear EIG consistency
    eig_ukf = compute_expected_information_gain(
        x_pred=xa,
        p_pred=pa,
        obs_timestamp_utc=t_obs,
        sensor_asset=radar,
        estimator_mode="ukf",
    )
    assert eig_ukf["valid"] is True
    assert eig_ukf["eig_logdet_nats"] > 0.0

    # Missing covariance is explicitly flagged, never fabricated
    eig_missing = compute_expected_information_gain(
        x_pred=xa,
        p_pred=None,
        obs_timestamp_utc=t_obs,
        sensor_asset=radar,
    )
    assert eig_missing["valid"] is False
    assert eig_missing["rejection_reason"] == "MISSING_COVARIANCE"

    # Non-PD covariance fails cleanly
    bad_cov = np.diag([1.0, 1.0, -0.2, 0.01, 0.01, 0.01])
    eig_bad = compute_expected_information_gain(
        x_pred=xa,
        p_pred=bad_cov,
        obs_timestamp_utc=t_obs,
        sensor_asset=radar,
    )
    assert eig_bad["valid"] is False
    assert "INVALID_PRIOR_COVARIANCE" in eig_bad["rejection_reason"]


def test_target_priority_never_fabricates_cov_and_avoids_low_eig_trap():
    sc = _build_default_planning_scenario(seed=91000)
    targets = list(sc["targets"])
    targets.append({
        "track_id": "TRK-NOCOV",
        "norad_id": None,
        "object_name": "NO_COV",
        "lifecycle_state": "TENTATIVE",
        "state_teme": targets[0]["state_teme"].copy(),
        "cov_teme": None,
        "epoch_utc": targets[0]["epoch_utc"],
        "anomaly_classification": "NORMAL",
        "anomaly_score": 0.0,
    })
    prios = compute_target_priorities(targets, planning_start_utc=sc["t_anchor"])
    p_nocov = [p for p in prios if p["track_id"] == "TRK-NOCOV"][0]
    assert p_nocov["cov_available"] is False
    assert p_nocov["priority_score"] == 0.0
    assert "not fabricated" in p_nocov["explanation"].lower()

    # Check high-priority target without feasible visibility/EIG cannot receive feasible high utility
    sensors = default_simulated_sensor_network()
    opps = generate_observation_opportunities(
        targets=targets,
        sensors=sensors,
        planning_start_utc=sc["t_anchor"],
        config=RetaskingPlannerConfig(mode="CONJUNCTION_AWARE_EIG"),
    )
    nocov_opps = [o for o in opps["opportunities"] if o["track_id"] == "TRK-NOCOV"]
    assert all(o["feasible"] is False and o["utility_score"] == 0.0 for o in nocov_opps)


def test_hard_constraints_slew_capacity_overlap_and_deterministic_scheduling():
    sc = _build_default_planning_scenario(seed=91000)
    base_sensors = default_simulated_sensor_network()
    # Restrict radar max_observations=1 and large slew duration 200s across 120s step -> prevents switching targets consecutively!
    rad_tight = [
        SimulatedSensorAsset(
            sensor_id=s.sensor_id,
            sensor_config=s.sensor_config,
            obs_duration_seconds=30.0,
            min_slew_seconds=200.0 if s.sensor_type == "radar" else 15.0,
            slew_rate_deg_s=s.slew_rate_deg_s,
            max_observations=1 if s.sensor_type == "radar" else s.max_observations,
            available=True,
        )
        for s in base_sensors
    ]
    cfg = RetaskingPlannerConfig(mode="CONJUNCTION_AWARE_EIG", global_max_observations=5)
    p1 = plan_observation_schedule(
        targets=sc["targets"],
        sensors=rad_tight,
        planning_start_utc=sc["t_anchor"],
        config=cfg,
    )
    p2 = plan_observation_schedule(
        targets=sc["targets"],
        sensors=rad_tight,
        planning_start_utc=sc["t_anchor"],
        config=cfg,
    )
    assert p1["constraint_validation"]["valid"] is True
    assert p1["constraint_validation"]["violation_count"] == 0
    assert [o["opportunity_id"] for o in p1["schedule"]] == [o["opportunity_id"] for o in p2["schedule"]]

    rad_sched = [o for o in p1["schedule"] if o["sensor_type"] == "radar"]
    assert len(rad_sched) <= 1

    # Deliberately verify validate_schedule_constraints catches overlap & slew violation
    bad_check = validate_schedule_constraints(
        [
            {
                "opportunity_id": "X1",
                "track_id": "TRK-30802",
                "sensor_id": rad_tight[1].sensor_id,
                "start_utc": "2026-12-07T17:20:00Z",
                "end_utc": "2026-12-07T17:20:30Z",
                "start_offset_s": 0.0,
                "end_offset_s": 30.0,
                "azimuth_deg": 45.0,
                "elevation_deg": 35.0,
                "feasible": True,
            },
            {
                "opportunity_id": "X2",
                "track_id": "TRK-33741",
                "sensor_id": rad_tight[1].sensor_id,
                "start_utc": "2026-12-07T17:20:20Z",
                "end_utc": "2026-12-07T17:20:50Z",
                "start_offset_s": 20.0,
                "end_offset_s": 50.0,
                "azimuth_deg": 120.0,
                "elevation_deg": 40.0,
                "feasible": True,
            },
        ],
        sensors=rad_tight,
        config=cfg,
    )
    assert bad_check["valid"] is False
    v_types = {v["type"] for v in bad_check["violations"]}
    assert "SENSOR_TIME_OVERLAP" in v_types
    assert "SLEW_CONSTRAINT_VIOLATION" in v_types


def test_dynamic_replanning_preserves_locked_history_and_tracks_diff():
    sc = _build_default_planning_scenario(seed=91000)
    sensors = default_simulated_sensor_network()
    cfg = RetaskingPlannerConfig(mode="CONJUNCTION_AWARE_EIG", global_max_observations=6)
    p0 = plan_observation_schedule(
        targets=sc["targets"],
        sensors=sensors,
        planning_start_utc=sc["t_anchor"],
        config=cfg,
    )
    first_obs = p0["schedule"][0]
    locked = [{**first_obs, "status": "COMPLETED", "locked": True}]

    # Simulate Track B anomaly escalation + optical sensor outage during replan
    sc["targets"][1]["anomaly_classification"] = "ORBITAL_ANOMALY_CANDIDATE"
    sc["targets"][1]["anomaly_score"] = 2.1
    sensors_degraded = [
        SimulatedSensorAsset(
            sensor_id=s.sensor_id,
            sensor_config=s.sensor_config,
            available=(False if s.sensor_type == "optical" else True),
        )
        for s in sensors
    ]
    p1 = plan_observation_schedule(
        targets=sc["targets"],
        sensors=sensors_degraded,
        planning_start_utc=sc["t_anchor"] + timedelta(seconds=600.0),
        config=cfg,
        locked_completed=locked,
    )
    assert p1["completed_count"] == 1
    assert p1["schedule"][0]["opportunity_id"] == first_obs["opportunity_id"]
    assert p1["schedule"][0]["locked"] is True
    assert p1["constraint_validation"]["valid"] is True
    delta = diff_schedules(p0["schedule"], p1["schedule"], reason="OPTICAL_OUTAGE_AND_ANOMALY")
    assert delta["removed_count"] >= 1


def test_closed_loop_benchmark_isolates_truth_and_compares_five_strategies():
    records = load_retasking_reference_pair()
    scen = select_crossing_scenario(records, DEFAULT_SCENARIO_NORADS, DEFAULT_SCREEN_START_UTC, hours=4.0)
    res = run_retasking_scheduler_benchmark(scenario=scen, seeds=(91000,), global_max_observations=6)
    assert res["provenance"] == "EVALUATION"
    assert res["simulation_label"] == "SIMULATED"
    assert res["truth_vectors_exposed"] is False
    assert set(res["strategies"].keys()) == set(SCHEDULING_MODES)
    for mode, row in res["strategies"].items():
        assert row["total_constraint_violations"] == 0, f"{mode} had constraint violations"
        assert row["pos_rmse_km"]["mean"] >= 0.0


def test_phase5_http_api_endpoints_strict_validation_and_truth_isolation():
    svc = SanjayaService()
    handler_cls = make_handler(svc)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"

    try:
        for path in (
            "/api/retasking/status",
            "/api/retasking/config",
            "/api/retasking/opportunities",
            "/api/retasking/priorities",
            "/api/retasking/schedule",
            "/api/retasking/diagnostics",
        ):
            code, payload = _http_json(f"{base}{path}")
            assert code == 200, f"{path} failed: {payload}"
            assert payload["truth_vectors_exposed"] is False

        # Strict validation rejects booleans, NaN, unknown modes, unknown sensors
        c1, _ = _http_json(f"{base}/api/retasking/config", method="POST", payload={"global_max_observations": True})
        assert c1 == 400
        c2, _ = _http_json(f"{base}/api/retasking/config", method="POST", payload={"mode": "INVALID_MODE"})
        assert c2 == 400
        c3, _ = _http_json(f"{base}/api/retasking/config", method="POST", payload={"sensor_availability": {"BAD_SNS": False}})
        assert c3 == 400
        c4, _ = _http_json(f"{base}/api/retasking/plan", method="POST", payload={"reset_locked": "yes"})
        assert c4 == 400

        code, plan = _http_json(
            f"{base}/api/retasking/plan",
            method="POST",
            payload={"mode": "CONJUNCTION_AWARE_EIG", "global_max_observations": 6, "reset_locked": True},
        )
        assert code == 200
        assert plan["constraint_validation"]["valid"] is True
        assert plan["truth_vectors_exposed"] is False

        code, replan = _http_json(
            f"{base}/api/retasking/replan",
            method="POST",
            payload={"anomaly_track_b": True, "complete_first_pending": True, "reason": "TEST_REPLAN"},
        )
        assert code == 200
        assert replan["completed_count"] == 1
        assert "replan_delta" in replan
        assert replan["constraint_validation"]["valid"] is True

        code, ev = _http_json(
            f"{base}/api/retasking/evaluate",
            method="POST",
            payload={"n_trials": 1, "global_max_observations": 6},
        )
        assert code == 200
        assert ev["provenance"] == "EVALUATION"
        assert ev["truth_vectors_exposed"] is False
        assert len(ev["strategies"]) == 5
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_plan_reports_the_global_budget_it_was_built_with():
    plan = SanjayaService().get_retasking_service().plan_phase5_retasking(global_max_observations=4)
    assert plan["global_max_observations"] == 4
    assert len(plan["schedule"]) <= 4
