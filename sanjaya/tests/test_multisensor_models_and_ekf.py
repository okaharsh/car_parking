"""Comprehensive deterministic tests for Simulated Optical, Radar, LiDAR Adapter, Association, and Multi-Sensor EKF Fusion."""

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
    TERMINATOR_OPTICAL_STATION,
    GroundStation,
    ProcessNoiseConfig,
    RetaskingWorkflowService,
    SimulatedLidarConfig,
    SimulatedOpticalConfig,
    SimulatedRadarConfig,
    associate_and_gate_observation,
    associate_observation_to_pair,
    canonical_sensor_subset_name,
    compute_solar_and_eclipse_geometry,
    cov_6x6_metrics,
    generate_multisensor_observations,
    generate_simulated_optical_observations,
    generate_simulated_radar_observations,
    generate_simulated_sensor_observations,
    load_retasking_reference_pair,
    predict_optical_measurement_and_jacobian,
    predict_radar_measurement_and_jacobian,
    predict_sensor_measurement_and_jacobian,
    run_multisensor_ekf,
    run_multisensor_fusion_comparison,
    select_crossing_scenario,
    validate_and_sort_observations,
    validate_covariance_matrix,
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
        with urllib.request.urlopen(req, timeout=30) as resp:
            return int(resp.status), json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return int(err.code), json.loads(err.read().decode("utf-8"))


def test_optical_modes_jacobians_covariance_and_eclipse_daylight_gating(crossing_scenario):
    tca = datetime.fromisoformat(crossing_scenario["event"]["tca_utc"].replace("Z", "+00:00"))
    t_obs = tca - timedelta(minutes=3)
    p_a, v_a, _ = propagate_satrec(initialize_satellite(crossing_scenario["record_a"]), t_obs)
    x_a = np.array(p_a + v_a, dtype=np.float64)

    # 1. Analytical Jacobians match central finite differences across both modes
    for mode in ("topocentric_az_el", "topocentric_ra_dec"):
        cfg = SimulatedOpticalConfig(
            station=ALMATY_STATION,
            measurement_mode=mode,
            angle_sigma_arcsec=15.0,
            enforce_darkness=False,
            enforce_sunlit_target=False,
        )
        h0, h_jac, meta = predict_optical_measurement_and_jacobian(x_a, t_obs, cfg)
        assert h0.shape == (2,)
        assert h_jac.shape == (2, 6)
        assert meta["sensor_type"] == "optical"
        assert np.allclose(h_jac[:, 3:], 0.0)

        h_fd = np.zeros_like(h_jac)
        for j in range(3):
            eps = 1e-4
            dx = np.zeros(6, dtype=np.float64)
            dx[j] = eps
            hp, _, _ = predict_optical_measurement_and_jacobian(x_a + dx, t_obs, cfg)
            hm, _, _ = predict_optical_measurement_and_jacobian(x_a - dx, t_obs, cfg)
            diff = hp - hm
            diff[0] = (diff[0] + math.pi) % (2.0 * math.pi) - math.pi
            h_fd[:, j] = diff / (2.0 * eps)
        assert np.max(np.abs(h_jac[:, :3] - h_fd[:, :3])) < 1e-8

        r_cov = cfg.measurement_covariance(meta["second_angle_rad"])
        assert r_cov.shape == (2, 2)
        assert r_cov[0, 0] > 0.0 and r_cov[1, 1] > 0.0

    # 2. Physical darkness & Earth shadow gating on Almaty midnight pass (TARGET_ECLIPSED)
    strict_almaty_cfg = SimulatedOpticalConfig(station=ALMATY_STATION)
    bundle_almaty = generate_simulated_optical_observations(
        timestamps_utc=[t_obs],
        truth_states_teme=x_a.reshape(1, 6),
        config=strict_almaty_cfg,
        include_unavailable_records=True,
    )
    assert bundle_almaty["simulation_label"] == "SIMULATED"
    assert bundle_almaty["operational_observations"] is False
    assert bundle_almaty["observation_count"] == 0
    assert bundle_almaty["unavailable_reasons"].get("TARGET_ECLIPSED") == 1
    assert bundle_almaty["observations"][0]["available"] is False
    assert bundle_almaty["observations"][0]["z_meas"] is None

    # 3. Sunlit terminator window over Utqiagvik acquires valid simulated optical tracks for Object B
    t_term = datetime.fromisoformat(crossing_scenario["event"]["tca_utc"].replace("Z", "+00:00")) - timedelta(minutes=16)
    p_b, v_b, _ = propagate_satrec(initialize_satellite(crossing_scenario["record_b"]), t_term)
    x_b = np.array(p_b + v_b, dtype=np.float64)
    term_cfg = SimulatedOpticalConfig(sensor_id="TERMINATOR_OPTICAL_SIM", station=TERMINATOR_OPTICAL_STATION)
    bundle_term = generate_simulated_optical_observations([t_term], x_b.reshape(1, 6), config=term_cfg, seed=7)
    assert bundle_term["observation_count"] == 1
    obs0 = bundle_term["observations"][0]
    assert obs0["available"] is True
    assert obs0["units"] == ["rad", "rad"]
    assert obs0["geometry"]["station_dark"] is True
    assert obs0["geometry"]["target_sunlit"] is True

    # 4. Daylight gating when station faces Sun
    t_noon_almaty = datetime(2026, 12, 7, 7, 0, 0, tzinfo=timezone.utc)
    sunlit_geom = compute_solar_and_eclipse_geometry(x_a[:3], ALMATY_STATION, t_noon_almaty)
    assert sunlit_geom["station_dark"] is False


def test_radar_modes_doppler_velocity_jacobians_and_range_mask(crossing_scenario):
    tca = datetime.fromisoformat(crossing_scenario["event"]["tca_utc"].replace("Z", "+00:00"))
    t_obs = tca - timedelta(minutes=3)
    p_a, v_a, _ = propagate_satrec(initialize_satellite(crossing_scenario["record_a"]), t_obs)
    x_a = np.array(p_a + v_a, dtype=np.float64)

    for mode, ang_indices in (("range_range_rate", ()), ("range_rate_angles", (2,))):
        cfg = SimulatedRadarConfig(station=ALMATY_STATION, measurement_mode=mode, scale_noise_with_snr=True)
        h0, h_jac, meta = predict_radar_measurement_and_jacobian(x_a, t_obs, cfg)
        assert meta["available"] is True
        assert meta["sensor_type"] == "radar"
        assert h_jac.shape == (cfg.measurement_dim, 6)

        h_fd = np.zeros_like(h_jac)
        for j in range(6):
            eps = 1e-4 if j < 3 else 1e-7
            dx = np.zeros(6, dtype=np.float64)
            dx[j] = eps
            hp, _, _ = predict_radar_measurement_and_jacobian(x_a + dx, t_obs, cfg)
            hm, _, _ = predict_radar_measurement_and_jacobian(x_a - dx, t_obs, cfg)
            diff = hp - hm
            for aidx in ang_indices:
                diff[aidx] = (diff[aidx] + math.pi) % (2.0 * math.pi) - math.pi
            h_fd[:, j] = diff / (2.0 * eps)
        assert np.max(np.abs(h_jac - h_fd)) < 1e-7

        r_cov = cfg.measurement_covariance(meta["pointing_range_km"])
        assert np.allclose(r_cov, r_cov.T)
        assert float(np.min(np.linalg.eigvalsh(r_cov))) > 0.0

    # Range-limit unavailability handling never fabricates measurements
    short_range_cfg = SimulatedRadarConfig(station=ALMATY_STATION, max_range_km=100.0)
    gated_bundle = generate_simulated_radar_observations(
        [t_obs], x_a.reshape(1, 6), config=short_range_cfg, include_unavailable_records=True
    )
    assert gated_bundle["observation_count"] == 0
    assert gated_bundle["unavailable_reasons"].get("BEYOND_MAX_RANGE") == 1
    assert gated_bundle["observations"][0]["z_meas"] is None


def test_observation_validation_ordering_gating_and_pair_association(crossing_scenario):
    tca = datetime.fromisoformat(crossing_scenario["event"]["tca_utc"].replace("Z", "+00:00"))
    t_anchor = tca - timedelta(minutes=20)
    t_mid = tca - timedelta(minutes=3)

    p_a, v_a, _ = propagate_satrec(initialize_satellite(crossing_scenario["record_a"]), t_mid)
    p_b, v_b, _ = propagate_satrec(initialize_satellite(crossing_scenario["record_b"]), t_mid)
    x_a = np.array(p_a + v_a, dtype=np.float64)
    x_b = np.array(p_b + v_b, dtype=np.float64)

    rad_cfg = SimulatedRadarConfig(station=ALMATY_STATION)
    lid_cfg = SimulatedLidarConfig(station=ALMATY_STATION)
    stream = generate_multisensor_observations(
        timestamps_utc=[t_mid - timedelta(seconds=30), t_mid],
        truth_states_teme=np.vstack((x_a, x_a)),
        configs=(rad_cfg, lid_cfg),
        seed=55,
    )
    assert stream["simulation_label"] == "SIMULATED"
    valid_list = stream["observations"]
    assert len(valid_list) == 4

    # Corrupt a few entries + reverse chronological order to exercise validation & sorting
    nan_obs = {**valid_list[0], "z_meas": np.array([float("nan"), 0.0])}
    bad_cov_obs = {**valid_list[1], "r_cov": np.array([[-1.0, 0.0], [0.0, 1.0]])}
    unavail_obs = {**valid_list[2], "available": False, "z_meas": None, "availability_reason": "TEST_OUTAGE"}
    oow_obs = {**valid_list[0], "timestamp_dt": t_anchor - timedelta(seconds=10), "timestamp_utc": ""}
    reversed_obs = [valid_list[3], nan_obs, valid_list[0], bad_cov_obs, unavail_obs, oow_obs]

    ordered, rejected = validate_and_sort_observations(reversed_obs, t_anchor, tca, allow_out_of_order_sorting=True)
    assert len(ordered) == 2
    assert ordered[0]["timestamp_dt"] <= ordered[1]["timestamp_dt"]
    assert len(rejected) == 4

    ordered_strict, rejected_strict = validate_and_sort_observations(
        [valid_list[3], valid_list[0]], t_anchor, tca, allow_out_of_order_sorting=False
    )
    assert len(ordered_strict) == 1
    assert any(r["reason"] == "OUT_OF_ORDER_TIMESTAMP" for r in rejected_strict)

    # Single-pair observation-to-track association picks Object A cleanly over Object B
    p_prior = SimulatedCovarianceModel("baseline").build_teme_covariance(x_a[:3], x_a[3:], age_hours=12.0)
    assoc_res = associate_observation_to_pair(
        obs_record=valid_list[0],
        candidate_tracks={"object_a": (x_a, p_prior), "object_b": (x_b, p_prior)},
        gate_alpha=0.001,
    )
    assert assoc_res["assigned_target"] == "object_a"
    assert assoc_res["track_scores"]["object_a"]["accepted"] is True

    # Chi-squared outlier gating rejects 50 km bias injection
    outlier_obs = {**valid_list[0], "z_meas": valid_list[0]["z_meas"] + np.array([50.0, 0.0])}
    gate_verdict = associate_and_gate_observation(x_a, p_prior, outlier_obs, gate_alpha=0.001)
    assert gate_verdict["accepted"] is False


def test_multisensor_ekf_fusion_psd_accuracy_and_noise_ordering(crossing_scenario):
    cmp_nom = run_multisensor_fusion_comparison(
        scenario=crossing_scenario,
        target_object="object_b",
        seed=72000,
        enable_chi2_gating=False,
    )
    runs = cmp_nom["runs"]

    assert cmp_nom["simulation_label"] == "SIMULATED"
    assert cmp_nom["collision_probability_valid"] is False
    assert cmp_nom["operational_observations"] is False

    for mode, row in runs.items():
        assert row["posterior_is_psd"] is True
        assert row["posterior_min_eigenvalue"] >= -1e-12

    # Combined Optical + Radar (+ LiDAR) dramatically improves both position & velocity over prior and singles
    assert runs["OPTICAL_RADAR_LIDAR"]["updates_processed"] > runs["RADAR_ONLY"]["updates_processed"]
    assert runs["OPTICAL_RADAR_LIDAR"]["tca_pos_error_km"] < runs["PRIOR"]["tca_pos_error_km"]
    assert runs["OPTICAL_RADAR_LIDAR"]["tca_vel_error_km_s"] < runs["PRIOR"]["tca_vel_error_km_s"]
    assert runs["OPTICAL_RADAR_LIDAR"]["tca_pos_rss_sigma_km"] < runs["OPTICAL_ONLY"]["tca_pos_rss_sigma_km"]
    assert runs["OPTICAL_RADAR_LIDAR"]["tca_pos_rss_sigma_km"] < runs["RADAR_ONLY"]["tca_pos_rss_sigma_km"]
    assert runs["OPTICAL_RADAR_LIDAR"]["tca_pos_rss_sigma_km"] < runs["LIDAR_ONLY"]["tca_pos_rss_sigma_km"]
    assert runs["OPTICAL_RADAR_LIDAR"]["tca_vel_rss_sigma_km_s"] < runs["RADAR_ONLY"]["tca_vel_rss_sigma_km_s"]

    # Monotonic noise-sensitivity check: larger noise -> larger posterior covariance sigma
    tight = run_multisensor_fusion_comparison(
        scenario=crossing_scenario,
        target_object="object_b",
        optical_config=SimulatedOpticalConfig(sensor_id="OPT", station=TERMINATOR_OPTICAL_STATION, angle_sigma_arcsec=5.0),
        radar_config=SimulatedRadarConfig(sensor_id="RAD", station=ALMATY_STATION, range_sigma_km=0.01, range_rate_sigma_km_s=0.0002),
        seed=72000,
    )
    degraded = run_multisensor_fusion_comparison(
        scenario=crossing_scenario,
        target_object="object_b",
        optical_config=SimulatedOpticalConfig(sensor_id="OPT", station=TERMINATOR_OPTICAL_STATION, angle_sigma_arcsec=45.0),
        radar_config=SimulatedRadarConfig(sensor_id="RAD", station=ALMATY_STATION, range_sigma_km=0.075, range_rate_sigma_km_s=0.0015),
        seed=72000,
    )
    assert tight["runs"]["OPTICAL_RADAR_LIDAR"]["tca_pos_rss_sigma_km"] < degraded["runs"]["OPTICAL_RADAR_LIDAR"]["tca_pos_rss_sigma_km"]
    assert tight["runs"]["OPTICAL_RADAR_LIDAR"]["tca_vel_rss_sigma_km_s"] < degraded["runs"]["OPTICAL_RADAR_LIDAR"]["tca_vel_rss_sigma_km_s"]

    # Chi-squared outlier gating inside run_multisensor_ekf skips corrupted spikes cleanly
    t_anchor = datetime.fromisoformat(cmp_nom["t_anchor_utc"].replace("Z", "+00:00"))
    tca = datetime.fromisoformat(cmp_nom["tca_utc"].replace("Z", "+00:00"))
    p_b, v_b, _ = propagate_satrec(initialize_satellite(crossing_scenario["record_b"]), t_anchor)
    x0_b = np.array(p_b + v_b, dtype=np.float64)
    p0_b = SimulatedCovarianceModel("baseline").build_teme_covariance(x0_b[:3], x0_b[3:], age_hours=12.0)
    bad_rad_bundle = generate_simulated_sensor_observations(
        [tca - timedelta(minutes=3)],
        np.array(propagate_satrec(initialize_satellite(crossing_scenario["record_b"]), tca - timedelta(minutes=3))[0]
                 + propagate_satrec(initialize_satellite(crossing_scenario["record_b"]), tca - timedelta(minutes=3))[1]).reshape(1, 6),
        SimulatedRadarConfig(station=ALMATY_STATION),
        include_noise=False,
    )
    spiked_obs = {**bad_rad_bundle["observations"][0], "z_meas": bad_rad_bundle["observations"][0]["z_meas"] + np.array([100.0, 0.0])}
    gated_ekf = run_multisensor_ekf(x0_b, p0_b, t_anchor, tca, [spiked_obs], enable_chi2_gating=True, gate_alpha=0.001)
    assert gated_ekf["updates_processed"] == 0
    assert gated_ekf["gated_count"] == 1
    assert gated_ekf["mean_nis"] is None
    assert gated_ekf["mean_normalized_nis"] is None
    assert gated_ekf["total_measurement_dof"] == 0
    assert gated_ekf["expected_normalized_nis"] == 1.0

    # Empty observation set behaves safely without division by zero
    empty_ekf = run_multisensor_ekf(x0_b, p0_b, t_anchor, tca, [])
    assert empty_ekf["updates_processed"] == 0
    assert empty_ekf["total_measurement_dof"] == 0
    assert empty_ekf["mean_nis"] is None
    assert empty_ekf["mean_normalized_nis"] is None
    assert empty_ekf["expected_normalized_nis"] == 1.0

    # Mixed 1D/2D and 4D Radar normalized NIS and DOF aggregation checks
    assert cmp_nom["runs"]["OPTICAL_RADAR_LIDAR"]["expected_normalized_nis"] == 1.0
    assert cmp_nom["runs"]["OPTICAL_RADAR_LIDAR"]["mean_normalized_nis"] is not None
    expected_fused_dof = (
        2 * cmp_nom["runs"]["OPTICAL_RADAR_LIDAR"]["updates_by_sensor"].get("optical", 0)
        + 2 * cmp_nom["runs"]["OPTICAL_RADAR_LIDAR"]["updates_by_sensor"].get("radar", 0)
        + 1 * cmp_nom["runs"]["OPTICAL_RADAR_LIDAR"]["updates_by_sensor"].get("lidar", 0)
    )
    assert cmp_nom["runs"]["OPTICAL_RADAR_LIDAR"]["total_measurement_dof"] == expected_fused_dof
    assert cmp_nom["runs"]["LIDAR_ONLY"]["total_measurement_dof"] == cmp_nom["runs"]["LIDAR_ONLY"]["updates_processed"]

    cmp_4d = run_multisensor_fusion_comparison(
        scenario=crossing_scenario,
        target_object="object_b",
        radar_config=SimulatedRadarConfig(sensor_id="ALMATY_RADAR_4D", station=ALMATY_STATION, measurement_mode="range_rate_angles"),
        seed=72000,
    )
    rad4 = cmp_4d["runs"]["RADAR_ONLY"]
    assert rad4["total_measurement_dof"] == 4 * rad4["updates_processed"]
    assert rad4["mean_normalized_nis"] == pytest.approx(rad4["mean_nis"] / 4.0, abs=1e-5)


def test_lidar_unavailable_reasons_and_canonical_subset_names(crossing_scenario):
    tca = datetime.fromisoformat(crossing_scenario["event"]["tca_utc"].replace("Z", "+00:00"))
    t_anchor = tca - timedelta(minutes=30)
    offsets = np.linspace(0.0, 1800.0, 61, dtype=np.float64)[:-1]
    timestamps = [t_anchor + timedelta(seconds=float(dt)) for dt in offsets]
    p_b, v_b, _ = propagate_satrec(initialize_satellite(crossing_scenario["record_b"]), t_anchor)
    x0_b = np.array(p_b + v_b, dtype=np.float64)
    from backend.retasking.anomaly import propagate_cowell_j2_grid

    states_true = propagate_cowell_j2_grid(x0_b, offsets)
    lid_cfg = SimulatedLidarConfig(station=ALMATY_STATION)
    bundle_a = generate_simulated_sensor_observations(timestamps, states_true, lid_cfg, seed=19)
    bundle_b = generate_simulated_sensor_observations(timestamps, states_true, lid_cfg, seed=19)
    assert bundle_a["unavailable_reasons"] == bundle_b["unavailable_reasons"]
    assert bundle_a["unavailable_reasons"].get("BELOW_ELEVATION_MASK", 0) > 0
    assert bundle_a["observation_count"] + sum(bundle_a["unavailable_reasons"].values()) == len(timestamps)

    # Canonical naming check across all subsets
    assert canonical_sensor_subset_name(False, False, False) == "PRIOR"
    assert canonical_sensor_subset_name(True, False, False) == "OPTICAL"
    assert canonical_sensor_subset_name(False, True, False) == "RADAR"
    assert canonical_sensor_subset_name(False, False, True) == "LIDAR"
    assert canonical_sensor_subset_name(True, True, False) == "OPTICAL_RADAR"
    assert canonical_sensor_subset_name(True, False, True) == "OPTICAL_LIDAR"
    assert canonical_sensor_subset_name(False, True, True) == "RADAR_LIDAR"
    assert canonical_sensor_subset_name(True, True, True) == "OPTICAL_RADAR_LIDAR"


def test_stage3a_http_api_sensors_and_multisensor_fusion():
    service = SanjayaService()
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(service))
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def _raw_http_post(url: str, raw_body: str) -> tuple[int, dict]:
        req = urllib.request.Request(
            url,
            data=raw_body.encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return int(resp.status), json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return int(err.code), json.loads(err.read().decode("utf-8"))

    try:
        base = f"http://127.0.0.1:{port}"
        st_code, sensors = _http_json(f"{base}/api/retasking/sensors")
        assert st_code == 200
        assert sensors["simulation_label"] == "SIMULATED"
        assert sensors["operational_observations"] is False
        assert sensors["collision_probability_valid"] is False
        assert "TERMINATOR_OPTICAL_SIM" in sensors["sensor_availability"]
        assert "ALMATY_RADAR_SIM" in sensors["sensor_availability"]
        lidar_key = f"{ALMATY_STATION.name}_LIDAR_SIM"
        assert sensors["sensor_availability"][lidar_key]["unavailable_reasons"].get("BELOW_ELEVATION_MASK", 0) > 0
        assert sensors["almaty_collocated_optical_availability"]["unavailable_reasons"].get("TARGET_ECLIPSED", 0) > 0

        # Valid POST fusion request with custom subset Optical + LiDAR + valid integer/float overrides
        f_code, fusion = _http_json(
            f"{base}/api/retasking/fusion",
            method="POST",
            payload={
                "target_object": "object_b",
                "optical_station_mode": "terminator",
                "enable_optical": True,
                "enable_radar": False,
                "enable_lidar": True,
                "seed": 72000,
                "optical_sigma_arcsec": 15,
                "radar_range_sigma_km": 0.025,
                "radar_range_rate_sigma_km_s": 0.0005,
            },
        )
        assert f_code == 200
        assert fusion["simulation_label"] == "SIMULATED"
        assert fusion["policy_truth_isolated"] is True
        assert fusion["selected_fusion"]["selected_mode_name"] == "OPTICAL_LIDAR"
        assert fusion["selected_fusion"]["expected_normalized_nis"] == 1.0
        assert fusion["selected_fusion"]["mean_normalized_nis"] is not None
        assert fusion["selected_fusion"]["posterior_is_psd"] is True
        assert len(fusion["comparison_runs"]) == 6

        # Strict negative API validation tests
        invalid_payloads = [
            '{"unknown_knob": true}',
            '{"seed": true}',
            '{"seed": 1.5}',
            '{"seed": -1}',
            '{"seed": "72000"}',
            '{"optical_sigma_arcsec": true}',
            '{"optical_sigma_arcsec": -5.0}',
            '{"optical_sigma_arcsec": 0.0}',
            '{"optical_sigma_arcsec": NaN}',
            '{"optical_sigma_arcsec": Infinity}',
            '{"radar_range_sigma_km": true}',
            '{"radar_range_sigma_km": NaN}',
            '{"radar_range_rate_sigma_km_s": -0.001}',
            '{"optical_mode": "invalid_mode"}',
            '{"radar_mode": "invalid_mode"}',
            '{"optical_station_mode": "invalid_site"}',
            '{"enable_optical": "yes"}',
        ]
        for raw_json in invalid_payloads:
            bad_code, bad_payload = _raw_http_post(f"{base}/api/retasking/fusion", raw_json)
            assert bad_code == 400, f"Expected HTTP 400 for {raw_json}, got {bad_code}"
            assert "error" in bad_payload

        # Confirm causal retasking state still isolates hidden truth
        s_code, st_state = _http_json(f"{base}/api/retasking/state")
        assert s_code == 200
        assert "delta_v_m_s_truth" not in st_state["causal_anomaly_detector"]["objects"]["object_b"]
    finally:
        server.shutdown()
        server.server_close()
