"""Deterministic Unit & Integration Tests for Nonlinear UKF & Orbital State Estimation."""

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
from backend.orbital.propagator import parse_epoch
from backend.retasking import (
    ALMATY_STATION,
    BENCHMARK_SCENARIOS,
    DEFAULT_SCENARIO_NORADS,
    DEFAULT_SCREEN_START_UTC,
    TERMINATOR_OPTICAL_STATION,
    MultiTargetTracker,
    ProcessNoiseConfig,
    SimulatedLidarConfig,
    SimulatedOpticalConfig,
    SimulatedRadarConfig,
    TrackManagementConfig,
    UKFConfig,
    UKFNumericalError,
    circular_mean_rad,
    generate_multisensor_observations,
    generate_sigma_points,
    load_retasking_reference_pair,
    run_ekf_vs_ukf_benchmark,
    run_multisensor_ekf,
    run_multisensor_ukf,
    select_crossing_scenario,
    ukf_predict,
    unscented_transform,
)
from backend.retasking.anomaly import _sample_gaussian_from_cov, propagate_cowell_j2_grid
from backend.retasking.tracking_benchmark import (
    build_multi_object_tracking_scenario,
    evaluate_tracker_on_scenario,
)
from backend.retasking.uncertainty import SimulatedCovarianceModel, cov_6x6_metrics
from backend.screening.conjunction import initialize_satellite, propagate_satrec


@pytest.fixture(scope="module")
def crossing_scenario():
    records = load_retasking_reference_pair()
    return select_crossing_scenario(records, DEFAULT_SCENARIO_NORADS, DEFAULT_SCREEN_START_UTC, hours=4.0)


def _http_json(url: str, method: str = "GET", payload: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return int(resp.status), json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return int(err.code), json.loads(err.read().decode("utf-8"))


def test_sigma_points_reconstruct_mean_and_covariance_exactly():
    mean = np.array([6900.0, -1200.0, 850.0, 1.2, 7.1, -2.3], dtype=np.float64)
    a_mat = np.diag([4.0, 2.5, 3.0, 0.01, 0.015, 0.008])
    a_mat[0, 1] = a_mat[1, 0] = 0.7
    a_mat[2, 5] = a_mat[5, 2] = -0.02

    for alpha, beta, kappa in [(0.5, 2.0, 0.0), (1.0, 2.0, 0.0), (0.25, 2.0, 2.0)]:
        cfg = UKFConfig(alpha=alpha, beta=beta, kappa=kappa)
        pts, wm, wc, gamma, meta = generate_sigma_points(mean, a_mat, config=cfg)
        assert pts.shape == (13, 6)
        assert meta["repaired"] is False
        assert meta["cholesky_fallback"] is False
        assert math.isclose(float(np.sum(wm)), 1.0, rel_tol=1e-12, abs_tol=1e-12)
        assert gamma > 0.0

        rec_mean, rec_cov, _, ut_meta = unscented_transform(pts, wm, wc)
        assert ut_meta["repaired"] is False
        assert np.allclose(rec_mean, mean, atol=1e-11)
        assert np.allclose(rec_cov, a_mat, atol=1e-11)


def test_unscented_transform_handles_angular_wraparound_via_circular_stats():
    angles = np.array([0.0, 0.02, 2.0 * math.pi - 0.02, 0.01, 2.0 * math.pi - 0.01], dtype=np.float64)
    radii = np.array([1000.0, 1002.0, 998.0, 1001.0, 999.0], dtype=np.float64)
    pts = np.column_stack([angles, radii])
    wm = np.array([0.4, 0.15, 0.15, 0.15, 0.15], dtype=np.float64)
    wc = wm.copy()

    cmean = circular_mean_rad(angles, wm)
    assert cmean < 1e-12 or abs(cmean - 2.0 * math.pi) < 1e-12

    mean, cov, diffs, _ = unscented_transform(pts, wm, wc, angle_indices=(0,))
    # Must not average to pi across the 0 / 2pi seam
    assert abs(math.sin(float(mean[0]))) < 1e-10
    assert math.cos(float(mean[0])) > 0.999999
    assert np.all(np.abs(diffs[:, 0]) <= 0.025)
    # Variance weighted sum = 2*(0.15 * 0.02^2 + 0.15 * 0.01^2) = 0.00015
    assert math.isclose(float(cov[0, 0]), 0.00015, rel_tol=1e-9)
    assert math.isclose(float(cov[1, 1]), 1.5, rel_tol=1e-9)


def test_ukf_predict_cowell_j2_propagation_and_process_noise(crossing_scenario):
    rec = crossing_scenario["record_b"]
    tca = datetime.fromisoformat(crossing_scenario["event"]["tca_utc"].replace("Z", "+00:00"))
    t0 = tca - timedelta(minutes=20)
    p0_km, v0_km_s, _ = propagate_satrec(initialize_satellite(rec), t0)
    x0 = np.array(p0_km + v0_km_s, dtype=np.float64)
    p_cov = SimulatedCovarianceModel("baseline").build_teme_covariance(x0[:3], x0[3:], age_hours=6.0)

    pred = ukf_predict(x0, p_cov, dt_seconds=120.0, process_noise=ProcessNoiseConfig("cwna_ric"))
    assert pred["repaired"] is False
    assert pred["sigma_points_pred"].shape == (13, 6)
    assert pred["x_pred"].shape == (6,)
    assert np.all(np.isfinite(pred["x_pred"]))
    metrics = cov_6x6_metrics(pred["p_pred"])
    assert metrics["is_psd"] is True
    assert metrics["min_eigenvalue"] > 0.0


def test_ukf_numerical_failure_and_explicit_repair_reporting():
    mean = np.array([7000.0, 0.0, 0.0, 0.0, 7.5, 0.0], dtype=np.float64)
    bad_cov = np.diag([1.0, 1.0, -0.5, 0.01, 0.01, 0.01])

    with pytest.raises(UKFNumericalError, match="lost PSD"):
        generate_sigma_points(mean, bad_cov, config=UKFConfig(allow_psd_repair=False))

    mild_neg = np.diag([1.0, 1.0, -1e-7, 0.01, 0.01, 0.01])
    pts, _, _, _, meta = generate_sigma_points(mean, mild_neg, config=UKFConfig(allow_psd_repair=True))
    assert pts.shape == (13, 6)
    assert meta["repaired"] is True
    assert "eigenvalue" in meta["repair_note"]

    good_cov = np.diag([1.0, 1.0, 1.0, 0.01, 0.01, 0.01])

    def exploding_prop(_state, _dt):
        return np.array([np.nan, 0.0, 0.0, 0.0, 7.5, 0.0], dtype=np.float64)

    with pytest.raises(UKFNumericalError, match="divergent/non-finite"):
        ukf_predict(mean, good_cov, 30.0, propagator_fn=exploding_prop)


def test_run_multisensor_ukf_optical_radar_lidar_chronological_and_gating(crossing_scenario):
    rec = crossing_scenario["record_b"]
    tca = datetime.fromisoformat(crossing_scenario["event"]["tca_utc"].replace("Z", "+00:00"))
    t_anchor = tca - timedelta(minutes=30)
    offsets = np.linspace(0.0, 1800.0, 61)
    timestamps = [t_anchor + timedelta(seconds=float(dt)) for dt in offsets]
    p_anc, v_anc, _ = propagate_satrec(initialize_satellite(rec), t_anchor)
    x0_nom = np.array(p_anc + v_anc, dtype=np.float64)
    age_h = max(0.0, (t_anchor - parse_epoch(rec["EPOCH"])).total_seconds() / 3600.0)
    p0 = SimulatedCovarianceModel("baseline").build_teme_covariance(x0_nom[:3], x0_nom[3:], age_hours=age_h)

    rng = np.random.default_rng(76100)
    x0_true = x0_nom + _sample_gaussian_from_cov(rng, p0)
    states_true = propagate_cowell_j2_grid(x0_true, offsets)

    opt_cfg = SimulatedOpticalConfig(
        station=TERMINATOR_OPTICAL_STATION,
        measurement_mode="topocentric_az_el",
    )
    rad_cfg = SimulatedRadarConfig(
        station=ALMATY_STATION,
        measurement_mode="range_range_rate",
    )
    lid_cfg = SimulatedLidarConfig(station=ALMATY_STATION)

    bundle = generate_multisensor_observations(
        truth_states_teme=states_true,
        timestamps_utc=timestamps,
        configs=(opt_cfg, rad_cfg, lid_cfg),
        seed=76100,
    )
    avail = [o for o in bundle["observations"] if o["available"]]
    assert len(avail) >= 10
    # Feed reversed + duplicated first observation to verify chronological sort & duplicate rejection
    dup = dict(avail[0])
    ukf_res = run_multisensor_ukf(
        initial_state_teme=x0_nom,
        initial_cov_teme=p0,
        t_anchor_utc=t_anchor,
        t_end_utc=tca,
        observations=list(reversed(avail)) + [dup],
        enable_chi2_gating=True,
        gate_alpha=0.001,
    )
    assert ukf_res["estimator"] == "ukf"
    assert ukf_res["updates_processed"] >= 10
    assert ukf_res["rejected_count"] >= 1
    assert ukf_res["failed_updates_count"] == 0
    assert ukf_res["final_metrics_teme"]["is_psd"] is True
    assert ukf_res["mean_normalized_nis"] is not None
    assert 0.1 < ukf_res["mean_normalized_nis"] < 3.5

    ekf_res = run_multisensor_ekf(
        initial_state_teme=x0_nom,
        initial_cov_teme=p0,
        t_anchor_utc=t_anchor,
        t_end_utc=tca,
        observations=avail,
        enable_chi2_gating=True,
        gate_alpha=0.001,
    )
    pos_err_ukf = float(np.linalg.norm(ukf_res["final_state_teme"][:3] - states_true[-1][:3]))
    pos_err_ekf = float(np.linalg.norm(ekf_res["final_state_teme"][:3] - states_true[-1][:3]))
    assert pos_err_ukf < 2.0
    assert pos_err_ekf < 2.0


def test_ekf_vs_ukf_benchmark_reproducible_and_no_truth_leak(crossing_scenario):
    b1 = run_ekf_vs_ukf_benchmark(
        scenario=crossing_scenario,
        scenario_mode="nominal_leo",
        target_object="object_b",
        seeds=(76000, 76001),
    )
    b2 = run_ekf_vs_ukf_benchmark(
        scenario=crossing_scenario,
        scenario_mode="nominal_leo",
        target_object="object_b",
        seeds=(76000, 76001),
    )
    assert set(BENCHMARK_SCENARIOS) == {
        "nominal_leo",
        "poor_initial_estimate",
        "eccentric_orbit",
        "longer_arc",
        "angular_wraparound",
        "noisy_outage",
    }
    assert b1["estimators"]["EKF".lower()]["pos_rmse_km"] == b2["estimators"]["ekf"]["pos_rmse_km"]
    assert b1["estimators"]["ukf"]["pos_rmse_km"] == b2["estimators"]["ukf"]["pos_rmse_km"]
    assert b1["estimators"]["ukf"]["all_psd"] is True
    assert b1["estimators"]["ekf"]["all_psd"] is True

    # Eccentric & poor initial estimate regimes execute cleanly without numerical failure
    ecc = run_ekf_vs_ukf_benchmark(
        scenario=crossing_scenario,
        scenario_mode="eccentric_orbit",
        target_object="object_b",
        seeds=(76000,),
    )
    assert ecc["estimators"]["ukf"]["total_failed_updates"] == 0
    assert ecc["estimators"]["ukf"]["all_psd"] is True


def test_multi_target_tracker_supports_ukf_across_strategies(crossing_scenario):
    bundle = build_multi_object_tracking_scenario(
        scenario=crossing_scenario,
        seed=75010,
        include_outliers=True,
    )
    for strat, ambig in [
        ("global_hungarian", "hold_update"),
        ("nearest_neighbor", "hold_update"),
        ("probabilistic_pda", "probabilistic_soft"),
    ]:
        tcfg = TrackManagementConfig(
            strategy=strat,
            ambiguity_policy=ambig,
            estimator_type="ukf",
            ukf_config=UKFConfig(alpha=0.5, beta=2.0, kappa=0.0),
        )
        res = evaluate_tracker_on_scenario(bundle, tracker_config=tcfg)
        summary = res["tracker"].get_tracks_summary()
        assert summary["estimator_type"] == "ukf"
        assert summary["counts"]["confirmed"] >= 2
        for tr in summary["tracks"]:
            assert tr["estimator_type"] == "ukf"
            assert tr["is_psd"] is True
        detail = res["tracker"].get_track_detail(summary["tracks"][0]["track_id"])
        assert detail is not None
        assert any(str(ev.get("event", "")).startswith("UKF_UPDATE_") for ev in detail["state_history"])


def test_ukf_and_tracking_http_api_contract_and_validation(crossing_scenario):
    svc = SanjayaService()
    handler_cls = make_handler(svc)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"

    try:
        code, cfg = _http_json(f"{base}/api/ukf/config")
        assert code == 200
        assert cfg["ukf_config"]["alpha"] == pytest.approx(0.5)
        assert "ukf" in cfg["estimator_types"]

        # Reject boolean / out-of-range / unknown params cleanly
        bad_code, _ = _http_json(f"{base}/api/ukf/config", method="POST", payload={"alpha": True})
        assert bad_code == 400
        bad_code2, _ = _http_json(f"{base}/api/ukf/config", method="POST", payload={"alpha": 1.5})
        assert bad_code2 == 400
        bad_code3, _ = _http_json(f"{base}/api/ukf/config", method="POST", payload={"unknown": 1})
        assert bad_code3 == 400

        code, updated_cfg = _http_json(
            f"{base}/api/ukf/config",
            method="POST",
            payload={"alpha": 0.4, "beta": 2.0, "kappa": 1.0},
        )
        assert code == 200
        assert updated_cfg["ukf_config"]["alpha"] == pytest.approx(0.4)

        bad_cmp, _ = _http_json(
            f"{base}/api/ukf/compare",
            method="POST",
            payload={"scenario_mode": "invalid_regime"},
        )
        assert bad_cmp == 400

        bad_cmp2, _ = _http_json(
            f"{base}/api/ukf/compare",
            method="POST",
            payload={"n_trials": True},
        )
        assert bad_cmp2 == 400

        code, cmp_res = _http_json(
            f"{base}/api/ukf/compare",
            method="POST",
            payload={"scenario_mode": "nominal_leo", "n_trials": 1, "ukf_alpha": 0.5},
        )
        assert code == 200
        assert cmp_res["simulation_label"] == "SIMULATED"
        assert cmp_res["truth_vectors_exposed"] is False
        assert cmp_res["estimators"]["ekf"]["all_psd"] is True
        assert cmp_res["estimators"]["ukf"]["all_psd"] is True

        code, diag = _http_json(f"{base}/api/ukf/diagnostics")
        assert code == 200
        assert diag["latest_comparison"]["scenario_mode"] == "nominal_leo"

        bad_trk, _ = _http_json(
            f"{base}/api/tracking/run",
            method="POST",
            payload={"estimator_type": "kf_invalid"},
        )
        assert bad_trk == 400

        code, trk_res = _http_json(
            f"{base}/api/tracking/run",
            method="POST",
            payload={"estimator_type": "ukf", "strategy": "global_hungarian", "seed": 75010},
        )
        assert code == 200
        assert trk_res["config"]["estimator_type"] == "ukf"
        assert trk_res["tracks_summary"]["estimator_type"] == "ukf"
        assert all(tr["estimator_type"] == "ukf" for tr in trk_res["tracks_summary"]["tracks"])
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
