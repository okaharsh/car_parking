import math
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from backend.orbital.propagator import load_catalogue
from backend.retasking import (
    ALMATY_STATION,
    DEFAULT_SCENARIO_NORADS,
    DEFAULT_SCREEN_START_UTC,
    GroundStation,
    ProcessNoiseConfig,
    SimulatedCovarianceModel,
    SimulatedLidarConfig,
    compute_pointing_geometry,
    compute_visibility_windows,
    cov_6x6_metrics,
    ecef_to_sez_matrix,
    ecef_to_teme_matrix,
    geodetic_to_ecef_km,
    gmst_radians,
    predict_lidar_measurement_and_jacobian,
    propagate_cowell_j2_grid,
    quantify_light_time_error,
    run_ekf_monte_carlo_whitening,
    run_lidar_ekf,
    run_stage2b_lidar_experiment,
    select_crossing_scenario,
    solve_two_way_light_time,
    teme_to_ecef_matrix,
    wrap_angle_rad,
)
from backend.screening.conjunction import initialize_satellite, propagate_satrec


@pytest.fixture(scope="module")
def crossing_scenario():
    records = load_catalogue()
    return select_crossing_scenario(records, DEFAULT_SCENARIO_NORADS, DEFAULT_SCREEN_START_UTC, hours=4.0)


def test_frame_orthogonality_time_dependence_and_geodetic_ecef():
    t0 = datetime(2026, 12, 7, 18, 50, 0, tzinfo=timezone.utc)
    t6 = t0 + timedelta(hours=6)

    r0 = teme_to_ecef_matrix(t0)
    r6 = teme_to_ecef_matrix(t6)
    c_sez = ecef_to_sez_matrix(ALMATY_STATION.latitude_deg, ALMATY_STATION.longitude_deg)

    assert np.allclose(r0.T @ r0, np.eye(3), atol=1e-14)
    assert np.linalg.det(r0) == pytest.approx(1.0, abs=1e-14)
    assert np.allclose(r0 @ ecef_to_teme_matrix(t0), np.eye(3), atol=1e-14)
    assert np.allclose(c_sez.T @ c_sez, np.eye(3), atol=1e-14)
    assert np.linalg.det(c_sez) == pytest.approx(1.0, abs=1e-14)

    # Earth rotates ~90 deg over 6 hours
    dtheta = (gmst_radians(t6) - gmst_radians(t0)) % (2.0 * math.pi)
    assert math.degrees(dtheta) == pytest.approx(90.246, abs=0.05)
    assert np.max(np.abs(r0 - r6)) > 0.5

    r_eq = geodetic_to_ecef_km(0.0, 0.0, 0.0)
    assert r_eq == pytest.approx([6378.137, 0.0, 0.0], abs=1e-9)
    r_pole = geodetic_to_ecef_km(90.0, 0.0, 0.0)
    assert r_pole[0] == pytest.approx(0.0, abs=1e-9)
    assert 6356.7 < r_pole[2] < 6356.8


def test_light_time_physics_and_jacobians_match_finite_differences(crossing_scenario):
    tca = datetime.fromisoformat(crossing_scenario["event"]["tca_utc"].replace("Z", "+00:00"))
    t_obs = tca - timedelta(minutes=3)  # Inside Almaty high-elevation window
    sat = initialize_satellite(crossing_scenario["record_a"])
    p, v, _ = propagate_satrec(sat, t_obs)
    x = np.array(p + v, dtype=np.float64)

    # Compare two-way light-time vs instantaneous at tx and bounce
    lt_tx = solve_two_way_light_time(x, ALMATY_STATION, t_obs, timestamp_ref="tx")
    lt_b = solve_two_way_light_time(x, ALMATY_STATION, t_obs, timestamp_ref="bounce")
    assert lt_tx["tau_up_s"] > 0.002 and lt_tx["tau_down_s"] > 0.002
    # At tx reference, satellite range-rate (~6 km/s) * ~4 ms shifts range by > 10 m
    assert abs(lt_tx["light_time_correction_km"] * 1000.0) > 10.0
    # At bounce reference, first-order target motion cancels leaving mm-scale residual
    assert abs(lt_b["light_time_correction_km"] * 1000.0) < 0.02

    # Verify analytical Jacobians against central finite differences across all modes
    for mode, lt_mode, tref in [
        ("range_only", "two_way", "tx"),
        ("range_only", "two_way", "bounce"),
        ("range_only", "instantaneous", "tx"),
        ("range_and_mount_angles", "two_way", "tx"),
    ]:
        cfg = SimulatedLidarConfig(
            station=ALMATY_STATION,
            measurement_mode=mode,
            light_time_mode=lt_mode,
            timestamp_ref=tref,
        )
        h0, h_jac, meta = predict_lidar_measurement_and_jacobian(x, t_obs, cfg)
        assert meta["visible"] is True

        h_fd = np.zeros_like(h_jac)
        deltas = [1e-3] * 3 + [1e-5] * 3
        for col, eps in enumerate(deltas):
            e_col = np.zeros(6, dtype=np.float64)
            e_col[col] = eps
            hp, _, _ = predict_lidar_measurement_and_jacobian(x + e_col, t_obs, cfg)
            hm, _, _ = predict_lidar_measurement_and_jacobian(x - e_col, t_obs, cfg)
            diff = hp - hm
            if mode == "range_and_mount_angles":
                diff[1] = wrap_angle_rad(float(diff[1]))
            h_fd[:, col] = diff / (2.0 * eps)

        rel_err = np.max(np.abs(h_jac - h_fd)) / max(1.0, float(np.max(np.abs(h_fd))))
        assert rel_err < 1e-7

    # Azimuth wrap continuity check across North
    assert wrap_angle_rad(math.radians(359.5) - math.radians(0.5)) == pytest.approx(-math.radians(1.0), abs=1e-12)


def test_almaty_visibility_windows_and_elevation_mask(crossing_scenario):
    tca = datetime.fromisoformat(crossing_scenario["event"]["tca_utc"].replace("Z", "+00:00"))
    t_anc = tca - timedelta(minutes=30)
    offsets = np.arange(0.0, 1801.0, 10.0)
    timestamps = [t_anc + timedelta(seconds=float(s)) for s in offsets]

    for rec_key in ("record_a", "record_b"):
        sat = initialize_satellite(crossing_scenario[rec_key])
        p0, v0, _ = propagate_satrec(sat, t_anc)
        traj = propagate_cowell_j2_grid(np.array(p0 + v0), offsets)
        vis15 = compute_visibility_windows(timestamps, traj[:, :3], ALMATY_STATION)
        assert vis15["visible_count"] >= 20
        assert len(vis15["windows"]) == 1
        assert vis15["windows"][0]["max_elevation_deg"] > 55.0

        lt_stats = quantify_light_time_error(timestamps, traj, station=ALMATY_STATION, visible_only=True)
        assert lt_stats["tx_timestamp_ref"]["max_abs_m"] > 10.0
        assert lt_stats["bounce_timestamp_ref"]["max_abs_m"] < 0.05

    # Antigravity/Antipodal station has zero visibility
    south_pole = GroundStation("South_Pole_Test", -89.9, 0.0, 2.8, min_elevation_deg=15.0)
    sat_a = initialize_satellite(crossing_scenario["record_a"])
    p_tca, _, _ = propagate_satrec(sat_a, tca)
    assert compute_pointing_geometry(p_tca, south_pole, tca)["visible"] is False


def test_ekf_zero_and_cwna_process_noise_joseph_psd_and_uncertainty_reduction(crossing_scenario):
    # Test both zero-process-noise baseline and CWNA-RIC without arbitrary tuning
    for pn_mode in ("zero", "cwna_ric"):
        pn = ProcessNoiseConfig(mode=pn_mode)
        res = run_stage2b_lidar_experiment(
            scenario=crossing_scenario,
            target_object="object_a",
            cadence_seconds=10.0,
            lidar_config=SimulatedLidarConfig(
                measurement_mode="range_only",
                light_time_mode="two_way",
                timestamp_ref="tx",
                range_sigma_km=0.010,
            ),
            process_noise=pn,
            seed=42,
            sample_initial_error=True,
        )
        assert res["simulation_label"] == "SIMULATED"
        assert res["operational_observations"] is False
        assert res["collision_probability_valid"] is False
        assert res["sensor_and_frames"]["noise_assumption_label"] == "SIMULATED_CONFIGURABLE_RANGE_NOISE"

        es = res["ekf_summary"]
        assert es["updates_processed"] >= 20
        assert es["posterior_is_psd"] is True
        assert es["posterior_min_eigenvalue"] > 0.0
        assert es["posterior_symmetry_error"] < 1e-10
        assert es["posterior_tca_pos_rss_km"] < es["prior_tca_pos_rss_km"]
        assert es["pos_3d_volume_ratio_post_over_prior"] < 0.25

        # Every step maintains PSD and collapses instantaneous LOS variance strongly
        for log in res["step_logs"]:
            assert log["posterior_is_psd"] is True
            assert log["posterior_symmetry_error"] < 1e-10
            assert log["los_sigma_post_km"] <= log["los_sigma_pre_km"]

        assert res["step_logs"][-1]["los_sigma_post_km"] < 0.02


def test_ekf_reproducibility_and_innovation_whitening(crossing_scenario):
    cfg = SimulatedLidarConfig(measurement_mode="range_only", light_time_mode="two_way", range_sigma_km=0.010)
    pn = ProcessNoiseConfig(mode="zero")

    r1 = run_stage2b_lidar_experiment(scenario=crossing_scenario, lidar_config=cfg, process_noise=pn, seed=77)
    r2 = run_stage2b_lidar_experiment(scenario=crossing_scenario, lidar_config=cfg, process_noise=pn, seed=77)
    assert r1["ekf_summary"] == r2["ekf_summary"]

    # Monte Carlo check: EKF sequential updates stay calibrated (~1 DOF) and whiten innovations
    mc = run_ekf_monte_carlo_whitening(
        scenario=crossing_scenario,
        target_object="object_a",
        n_trials=20,
        base_seed=40000,
        cadence_seconds=10.0,
        lidar_config=cfg,
        process_noise=pn,
    )
    assert mc["measurement_dof"] == 1
    assert 0.5 < mc["empirical_mean_nis"] < 1.8
    # Open-loop Milestone 2A lag-1 autocorr was ~0.63; sequential EKF whitens residuals substantially
    assert mc["mean_within_trial_lag1_nis_autocorr"] < 0.30
    assert mc["mean_tca_pos_rss_ratio"] < 0.80


def test_ekf_rejects_invalid_configs(crossing_scenario):
    with pytest.raises(ValueError):
        SimulatedLidarConfig(range_sigma_km=0.0)
    with pytest.raises(ValueError):
        SimulatedLidarConfig(light_time_mode="invalid")
    with pytest.raises(ValueError):
        ProcessNoiseConfig(mode="bad_mode")
    with pytest.raises(ValueError):
        GroundStation("Bad", 95.0, 0.0, 0.0)
