"""Deterministic Unit & Integration Tests for Phase 3 GLR/CUSUM Anomaly Detection."""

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
    ANOMALY_BENCHMARK_SCENARIOS,
    ANOMALY_CLASSIFICATIONS,
    DEFAULT_SCENARIO_NORADS,
    DEFAULT_SCREEN_START_UTC,
    TERMINATOR_OPTICAL_STATION,
    AnomalyDetectorConfig,
    MultiTargetTracker,
    ProcessNoiseConfig,
    SimulatedLidarConfig,
    SimulatedOpticalConfig,
    SimulatedRadarConfig,
    TrackAnomalyMonitor,
    TrackManagementConfig,
    UKFConfig,
    calibrate_glr_cusum_thresholds,
    generate_multisensor_observations,
    load_retasking_reference_pair,
    run_anomaly_benchmark,
    run_filter_anomaly_detection,
    run_multisensor_ekf,
    run_multisensor_ukf,
    select_crossing_scenario,
    simulate_truth_with_impulse,
    standardize_innovation_residual,
)
from backend.retasking.anomaly import _sample_gaussian_from_cov
from backend.retasking.tracking_benchmark import (
    build_multi_object_tracking_scenario,
    evaluate_tracker_on_scenario,
)
from backend.retasking.uncertainty import SimulatedCovarianceModel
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


def test_config_validation_rejects_booleans_nan_inf_and_invalid_windows():
    with pytest.raises(ValueError):
        AnomalyDetectorConfig(cusum_h=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        AnomalyDetectorConfig(glr_threshold=float("nan"))
    with pytest.raises(ValueError):
        AnomalyDetectorConfig(glr_threshold=float("inf"))
    with pytest.raises(ValueError):
        AnomalyDetectorConfig(glr_window_size=4, min_baseline_samples=3, glr_min_post_change=2)
    with pytest.raises(ValueError):
        AnomalyDetectorConfig(enabled_detectors=("invalid_detector",))
    with pytest.raises(ValueError):
        AnomalyDetectorConfig(sensor_baselines={"optical": -1.0})


def test_residual_standardization_angular_wrapping_and_sensor_baseline():
    # Residual across 0 / 2pi seam must wrap cleanly to +0.02 rad
    wrapped = standardize_innovation_residual(
        residual=[2.0 * math.pi - 0.02, -0.01],
        innovation_covariance=np.diag([0.0004, 0.0004]),
        angle_indices=(0, 1),
    )
    assert math.isclose(float(wrapped["residual_wrapped"][0]), -0.02, abs_tol=1e-12)
    assert wrapped["measurement_dof"] == 2
    assert math.isclose(wrapped["normalized_nis"], 0.625, rel_tol=1e-9)

    # Sensor-specific baseline scaling lowers normalized NIS cleanly when nominal noise is higher
    scaled = standardize_innovation_residual(
        residual=[2.0],
        innovation_covariance=[[1.0]],
        sensor_baseline_scale=4.0,
    )
    assert math.isclose(scaled["normalized_nis"], 1.0, rel_tol=1e-9)

    with pytest.raises(ValueError, match="Singular"):
        standardize_innovation_residual([1.0, 2.0], [[1.0, 1.0], [1.0, 1.0]])
    with pytest.raises(ValueError, match="finite"):
        standardize_innovation_residual([float("nan")], [[1.0]])


def test_cusum_positive_negative_drift_isolated_outlier_and_dedup():
    t0 = datetime(2026, 12, 7, 17, 0, 0, tzinfo=timezone.utc)
    cfg = AnomalyDetectorConfig(min_baseline_samples=3, glr_min_post_change=2)

    # 1. Positive drift
    mon_pos = TrackAnomalyMonitor(config=cfg)
    s_1d = np.array([[1.0]], dtype=np.float64)
    for k in range(4):
        mon_pos.process_observation_evidence(
            track_id="TRK-POS",
            timestamp_utc=t0 + timedelta(seconds=30 * k),
            sensor_id="OPT_1",
            sensor_type="optical",
            residual=[0.1],
            innovation_covariance=s_1d,
            observation_id=f"OBS-P-{k}",
        )
    # Duplicate submission must be rejected without changing state
    dup = mon_pos.process_observation_evidence(
        track_id="TRK-POS",
        timestamp_utc=t0,
        sensor_id="OPT_1",
        sensor_type="optical",
        residual=[0.1],
        innovation_covariance=s_1d,
        observation_id="OBS-P-0",
    )
    assert dup.get("duplicate") is True
    assert len(mon_pos.get_track_history("TRK-POS")["evidence_history"]) == 4

    for k in range(4, 10):
        ev = mon_pos.process_observation_evidence(
            track_id="TRK-POS",
            timestamp_utc=t0 + timedelta(seconds=30 * k),
            sensor_id="OPT_1",
            sensor_type="optical",
            residual=[2.4],
            innovation_covariance=s_1d,
            observation_id=f"OBS-P-{k}",
        )
    assert ev["detector_results"]["cusum"]["triggered"] is True
    assert ev["detector_results"]["cusum"]["drift_direction"] == "POSITIVE_DRIFT"
    assert ev["detector_results"]["glr"]["triggered"] is True
    assert ev["detector_results"]["glr"]["changepoint_step"] in (3, 4, 5)
    assert ev["classification"] in ("PERSISTENT_RESIDUAL_CHANGE", "ORBITAL_ANOMALY_CANDIDATE")
    assert ev["interpretation"]["confirmed_maneuver"] is False

    # 2. Negative drift
    mon_neg = TrackAnomalyMonitor(config=cfg)
    for k in range(10):
        res_v = [0.0] if k < 4 else [-2.5]
        ev_n = mon_neg.process_observation_evidence(
            track_id="TRK-NEG",
            timestamp_utc=t0 + timedelta(seconds=30 * k),
            sensor_id="OPT_1",
            sensor_type="optical",
            residual=res_v,
            innovation_covariance=s_1d,
            observation_id=f"OBS-N-{k}",
        )
    assert ev_n["detector_results"]["cusum"]["triggered"] is True
    assert ev_n["detector_results"]["cusum"]["drift_direction"] == "NEGATIVE_DRIFT"

    # 3. Single 10-sigma isolated outlier followed by nominal epochs must NOT trip persistent CUSUM/GLR
    mon_out = TrackAnomalyMonitor(config=cfg)
    for k in range(12):
        val = 10.0 if k == 5 else 0.1
        ev_o = mon_out.process_observation_evidence(
            track_id="TRK-OUT",
            timestamp_utc=t0 + timedelta(seconds=30 * k),
            sensor_id="RAD_1",
            sensor_type="radar",
            residual=[val, 0.0],
            innovation_covariance=np.eye(2),
            observation_id=f"OBS-O-{k}",
        )
        if k == 5:
            assert ev_o["classification"] == "ISOLATED_OUTLIER"
            assert ev_o["detector_results"]["cusum"]["triggered"] is False
    assert ev_o["classification"] == "NORMAL"


def test_mixed_sensor_corroboration_distinguishes_sensor_fault_from_orbital_candidate():
    t0 = datetime(2026, 12, 7, 17, 0, 0, tzinfo=timezone.utc)
    mon = TrackAnomalyMonitor()
    # Baseline across mixed DOF: optical (2D), radar (2D), lidar (1D)
    for k in range(6):
        ts = t0 + timedelta(seconds=30 * k)
        mon.process_observation_evidence(
            track_id="TRK-MIX",
            timestamp_utc=ts,
            sensor_id="OPT_A",
            sensor_type="optical",
            residual=[0.1, -0.1],
            innovation_covariance=np.eye(2),
            observation_id=f"OPT-B-{k}",
        )
        mon.process_observation_evidence(
            track_id="TRK-MIX",
            timestamp_utc=ts + timedelta(seconds=1),
            sensor_id="RAD_A",
            sensor_type="radar",
            residual=[-0.1, 0.2],
            innovation_covariance=np.eye(2),
            observation_id=f"RAD-B-{k}",
        )

    # Persistent Optical bias while Radar stays nominal -> SENSOR_ANOMALY
    last_ev = None
    for k in range(6, 12):
        ts = t0 + timedelta(seconds=30 * k)
        last_ev = mon.process_observation_evidence(
            track_id="TRK-MIX",
            timestamp_utc=ts,
            sensor_id="OPT_A",
            sensor_type="optical",
            residual=[3.1, 0.2],
            innovation_covariance=np.eye(2),
            observation_id=f"OPT-B-{k}",
        )
        mon.process_observation_evidence(
            track_id="TRK-MIX",
            timestamp_utc=ts + timedelta(seconds=1),
            sensor_id="RAD_A",
            sensor_type="radar",
            residual=[0.1, -0.1],
            innovation_covariance=np.eye(2),
            observation_id=f"RAD-B-{k}",
        )
    assert last_ev is not None
    assert last_ev["classification"] == "SENSOR_ANOMALY"
    assert last_ev["interpretation"]["corroboration_status"] == "SENSOR_DISAGREEMENT"

    # Multi-sensor corroborated departure (Optical + Radar + LiDAR) -> ORBITAL_ANOMALY_CANDIDATE
    mon_orb = TrackAnomalyMonitor()
    for k in range(6):
        ts = t0 + timedelta(seconds=30 * k)
        mon_orb.process_observation_evidence(
            track_id="TRK-ORB",
            timestamp_utc=ts,
            sensor_id="OPT_A",
            sensor_type="optical",
            residual=[0.0, 0.0],
            innovation_covariance=np.eye(2),
            observation_id=f"OO-B-{k}",
        )
        mon_orb.process_observation_evidence(
            track_id="TRK-ORB",
            timestamp_utc=ts + timedelta(seconds=1),
            sensor_id="RAD_A",
            sensor_type="radar",
            residual=[0.0, 0.0],
            innovation_covariance=np.eye(2),
            observation_id=f"OR-B-{k}",
        )
    for k in range(6, 12):
        ts = t0 + timedelta(seconds=30 * k)
        mon_orb.process_observation_evidence(
            track_id="TRK-ORB",
            timestamp_utc=ts,
            sensor_id="OPT_A",
            sensor_type="optical",
            residual=[2.9, 1.5],
            innovation_covariance=np.eye(2),
            observation_id=f"OO-B-{k}",
        )
        mon_orb.process_observation_evidence(
            track_id="TRK-ORB",
            timestamp_utc=ts + timedelta(seconds=1),
            sensor_id="RAD_A",
            sensor_type="radar",
            residual=[2.8, 1.4],
            innovation_covariance=np.eye(2),
            observation_id=f"OR-B-{k}",
        )
        ev_orb = mon_orb.process_observation_evidence(
            track_id="TRK-ORB",
            timestamp_utc=ts + timedelta(seconds=2),
            sensor_id="LID_A",
            sensor_type="lidar",
            residual=[2.7],
            innovation_covariance=np.eye(1),
            observation_id=f"OL-B-{k}",
        )
    assert ev_orb["classification"] == "ORBITAL_ANOMALY_CANDIDATE"
    assert ev_orb["interpretation"]["corroboration_status"] == "MULTI_SENSOR_CORROBORATED"


def test_ekf_and_ukf_integration_reuses_exact_innovations_and_covariances(crossing_scenario):
    rec = crossing_scenario["record_b"]
    tca = datetime.fromisoformat(crossing_scenario["event"]["tca_utc"].replace("Z", "+00:00"))
    t_anchor = tca - timedelta(minutes=30)
    offsets = np.linspace(0.0, 1800.0, 61)
    timestamps = [t_anchor + timedelta(seconds=float(dt)) for dt in offsets]
    p_anc, v_anc, _ = propagate_satrec(initialize_satellite(rec), t_anchor)
    x0_nom = np.array(p_anc + v_anc, dtype=np.float64)
    p0 = SimulatedCovarianceModel("baseline").build_teme_covariance(
        x0_nom[:3], x0_nom[3:], age_hours=max(0.0, (t_anchor - parse_epoch(rec["EPOCH"])).total_seconds() / 3600.0)
    )
    rng = np.random.default_rng(82001)
    x0_true = x0_nom + _sample_gaussian_from_cov(rng, p0)
    imp = simulate_truth_with_impulse(x0_true, offsets, injection_offset_seconds=600.0, ric_direction="I", delta_v_km_s=0.015)

    cfgs = (
        SimulatedOpticalConfig(station=TERMINATOR_OPTICAL_STATION, measurement_mode="topocentric_az_el"),
        SimulatedRadarConfig(station=ALMATY_STATION, measurement_mode="range_range_rate"),
        SimulatedLidarConfig(station=ALMATY_STATION),
    )
    bundle = generate_multisensor_observations(timestamps[:-1], imp["states_true"][:-1], configs=cfgs, seed=82002)
    obs = [{k: v for k, v in o.items() if k != "z_clean"} for o in bundle["observations"] if o["available"]]

    ekf_res = run_multisensor_ekf(x0_nom, p0, t_anchor, tca, obs, process_noise=ProcessNoiseConfig("cwna_ric"))
    ukf_res = run_multisensor_ukf(x0_nom, p0, t_anchor, tca, obs, process_noise=ProcessNoiseConfig("cwna_ric"), ukf_config=UKFConfig())

    anom_ekf = run_filter_anomaly_detection(ekf_res, track_id="TRK-EKF")
    anom_ukf = run_filter_anomaly_detection(ukf_res, track_id="TRK-UKF")

    assert any(ev["classification"] == "ORBITAL_ANOMALY_CANDIDATE" for ev in anom_ekf["evidence_records"])
    assert any(ev["classification"] == "ORBITAL_ANOMALY_CANDIDATE" for ev in anom_ukf["evidence_records"])
    assert anom_ekf["overview"]["confirmed_maneuver_claimed"] is False
    assert anom_ukf["overview"]["truth_vectors_exposed"] is False


def test_multitarget_tracker_integration_termination_and_zero_orbit_mutation(crossing_scenario):
    bundle = build_multi_object_tracking_scenario(scenario=crossing_scenario, seed=75020, include_outliers=True)
    res_on = evaluate_tracker_on_scenario(
        bundle,
        tracker_config=TrackManagementConfig(estimator_type="ekf", enable_anomaly_detection=True),
    )
    res_off = evaluate_tracker_on_scenario(
        bundle,
        tracker_config=TrackManagementConfig(estimator_type="ekf", enable_anomaly_detection=False),
    )
    # Anomaly monitor must remain purely diagnostic: zero change to track orbits or metrics
    assert res_on["metrics"]["mean_pos_error_km"] == res_off["metrics"]["mean_pos_error_km"]
    tr_on = res_on["tracker"]
    ov = tr_on.get_anomalies_overview()
    assert len(ov["tracks"]) >= 2
    assert ov["confirmed_maneuver_claimed"] is False

    # Terminated tracks cannot emit new active alerts
    tid = ov["tracks"][0]["track_id"]
    tr_on._anomaly_monitor.mark_track_terminated(tid)
    res_term = tr_on._anomaly_monitor.process_observation_evidence(
        track_id=tid,
        timestamp_utc=datetime(2026, 12, 7, 19, 0, 0, tzinfo=timezone.utc),
        sensor_id="OPT_A",
        sensor_type="optical",
        residual=[5.0, 5.0],
        innovation_covariance=np.eye(2),
        track_lifecycle_state="TERMINATED",
    )
    assert res_term["ignored"] is True
    assert res_term["reason"] == "TRACK_TERMINATED"


def test_disjoint_calibration_and_12_scenario_benchmark(crossing_scenario):
    cal = calibrate_glr_cusum_thresholds(scenario=crossing_scenario, calibration_seeds=(60000, 60001))
    assert cal["max_glr_observed"] >= 0.0

    bench = run_anomaly_benchmark(scenario=crossing_scenario, seeds=(81000, 81001))
    assert len(bench["scenarios"]) == len(ANOMALY_BENCHMARK_SCENARIOS) == 12
    agg = bench["aggregate_metrics"]
    assert agg["true_positive_rate"] >= 0.8
    assert agg["false_positive_rate"] <= 0.2
    for neg_sc in (
        "nominal_orbit",
        "isolated_optical_outlier",
        "isolated_radar_outlier",
        "short_duration_spike",
        "sensor_outage_recovery",
        "incorrect_association",
    ):
        assert bench["scenarios"][neg_sc]["orbital_candidate_rate"] == 0.0
    assert bench["scenarios"]["maneuver_like_state_change"]["orbital_candidate_rate"] == 1.0
    assert bench["scenarios"]["ekf_vs_ukf_residual"]["persistent_detection_rate"] == 1.0


def test_anomaly_http_api_endpoints_validation_and_truth_isolation():
    svc = SanjayaService()
    handler_cls = make_handler(svc)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"

    try:
        code, cfg = _http_json(f"{base}/api/anomalies/config")
        assert code == 200
        assert cfg["confirmed_maneuver_claimed"] is False
        assert set(ANOMALY_CLASSIFICATIONS) == set(cfg["classifications"])

        bad1, _ = _http_json(f"{base}/api/anomalies/config", method="POST", payload={"cusum_h": True})
        assert bad1 == 400
        bad2, _ = _http_json(f"{base}/api/anomalies/config", method="POST", payload={"enabled_detectors": ["magic"]})
        assert bad2 == 400
        bad3, _ = _http_json(f"{base}/api/anomalies/config", method="POST", payload={"glr_window_size": 3})
        assert bad3 == 400

        code, upd = _http_json(
            f"{base}/api/anomalies/config",
            method="POST",
            payload={"cusum_h": 4.5, "glr_threshold": 11.5},
        )
        assert code == 200
        assert upd["config"]["cusum_h"] == pytest.approx(4.5)

        bad_run, _ = _http_json(
            f"{base}/api/anomalies/run",
            method="POST",
            payload={"scenario_mode": "unknown_scenario"},
        )
        assert bad_run == 400

        code, run_res = _http_json(
            f"{base}/api/anomalies/run",
            method="POST",
            payload={"scenario_mode": "maneuver_like_state_change", "estimator_type": "ekf"},
        )
        assert code == 200
        assert run_res["simulation_label"] == "SIMULATED"
        assert run_res["truth_vectors_exposed"] is False
        assert run_res["confirmed_maneuver_claimed"] is False
        assert "dx0" not in run_res and "states_true" not in run_res
        assert run_res["classification"] == "ORBITAL_ANOMALY_CANDIDATE"

        code, ov = _http_json(f"{base}/api/anomalies")
        assert code == 200
        assert ov["truth_vectors_exposed"] is False
        assert ov["latest_scenario_run"] is not None

        tid = ov["tracks"][0]["track_id"]
        code, td = _http_json(f"{base}/api/anomalies/{tid}")
        assert code == 200
        assert td["track_id"] == tid

        nf_code, _ = _http_json(f"{base}/api/anomalies/TRK-NONEXISTENT-9999")
        assert nf_code == 404

        code, bench = _http_json(
            f"{base}/api/anomalies/run",
            method="POST",
            payload={"run_full_benchmark": True, "scenarios": ["nominal_orbit", "maneuver_like_state_change"]},
        )
        assert code == 200
        assert bench["truth_vectors_exposed"] is False
        assert bench["aggregate_metrics"]["true_positives"] == 1
        assert bench["aggregate_metrics"]["false_positives"] == 0
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
