"""Deterministic EKF vs UKF Comparative Orbital State Estimation Benchmark.

Tests multiple orbital regimes, initial error magnitudes, eccentricity, arc lengths,
sensor combinations, outages, and angular wraparound under identical simulated truth
trajectories and measurement noise streams (strictly isolated from estimators).
"""

from __future__ import annotations

import math
import time
from datetime import timedelta
from typing import Any, Sequence

import numpy as np

from backend.orbital.propagator import load_catalogue, parse_epoch
from backend.retasking.anomaly import _sample_gaussian_from_cov, propagate_cowell_j2_grid
from backend.retasking.ekf import ProcessNoiseConfig, run_multisensor_ekf
from backend.retasking.frames import ALMATY_STATION, TERMINATOR_OPTICAL_STATION
from backend.retasking.lidar import SimulatedLidarConfig
from backend.retasking.optical import SimulatedOpticalConfig
from backend.retasking.radar import SimulatedRadarConfig
from backend.retasking.scenario import (
    DEFAULT_RETASKING_ARC_MINUTES,
    DEFAULT_SCENARIO_NORADS,
    DEFAULT_SCREEN_START_UTC,
    load_retasking_reference_pair,
    select_crossing_scenario,
)
from backend.retasking.sensors import SensorConfig, generate_multisensor_observations
from backend.retasking.ukf import UKFConfig, run_multisensor_ukf
from backend.retasking.uncertainty import SimulatedCovarianceModel
from backend.screening.conjunction import initialize_satellite, propagate_satrec


BENCHMARK_SCENARIOS = (
    "nominal_leo",
    "poor_initial_estimate",
    "eccentric_orbit",
    "longer_arc",
    "angular_wraparound",
    "noisy_outage",
)


def _compute_nees(x_est: np.ndarray, p_est: np.ndarray, x_true: np.ndarray) -> float | None:
    err = np.asarray(x_est, dtype=np.float64) - np.asarray(x_true, dtype=np.float64)
    try:
        return float(err.T @ np.linalg.solve(p_est, err))
    except np.linalg.LinAlgError:
        return None


def _run_single_ekf_vs_ukf_trial(
    *,
    scenario: dict[str, Any],
    scenario_mode: str,
    target_object: str,
    seed: int,
    ukf_config: UKFConfig,
    process_noise: ProcessNoiseConfig,
) -> dict[str, Any]:
    from datetime import datetime, timezone

    rec = scenario["record_a"] if target_object == "object_a" else scenario["record_b"]
    tca_utc = datetime.fromisoformat(scenario["event"]["tca_utc"].replace("Z", "+00:00")).astimezone(timezone.utc)

    arc_minutes = 60.0 if scenario_mode == "longer_arc" else DEFAULT_RETASKING_ARC_MINUTES
    cadence_seconds = 60.0 if scenario_mode == "longer_arc" else 30.0
    arc_seconds = float(arc_minutes) * 60.0
    t_anchor = tca_utc - timedelta(seconds=arc_seconds)

    n_steps = int(round(arc_seconds / float(cadence_seconds))) + 1
    offsets = np.linspace(0.0, arc_seconds, n_steps, dtype=np.float64)
    timestamps = [t_anchor + timedelta(seconds=float(dt)) for dt in offsets]

    p_anc, v_anc, _ = propagate_satrec(initialize_satellite(rec), t_anchor)
    x0_nom = np.array(p_anc + v_anc, dtype=np.float64)

    # Modify eccentricity/altitude cleanly while remaining valid elliptical Earth orbit
    if scenario_mode == "eccentric_orbit":
        # Boost speed ~11% near perigee to create e ~ 0.23 eccentric orbit cleanly integrated under Cowell+J2
        v_norm = float(np.linalg.norm(x0_nom[3:]))
        if v_norm > 0:
            x0_nom[3:] = x0_nom[3:] * 1.11

    age_h = max(0.0, (t_anchor - parse_epoch(rec["EPOCH"])).total_seconds() / 3600.0)
    prof = "conservative" if scenario_mode == "poor_initial_estimate" else "baseline"
    p0_teme = SimulatedCovarianceModel(profile=prof).build_teme_covariance(x0_nom[:3], x0_nom[3:], age_hours=age_h)

    if scenario_mode == "poor_initial_estimate":
        # Stress initial linearization with 5x baseline initial covariance
        p0_teme = 9.0 * p0_teme

    rng = np.random.default_rng(int(seed))
    dx0 = _sample_gaussian_from_cov(rng, p0_teme)
    x0_true = x0_nom + dx0
    states_true = propagate_cowell_j2_grid(x0_true, offsets)
    x_true_tca = states_true[-1]

    noise_mult = 2.5 if scenario_mode == "noisy_outage" else 1.0
    opt_station = ALMATY_STATION if scenario_mode == "angular_wraparound" else TERMINATOR_OPTICAL_STATION
    opt_cfg = SimulatedOpticalConfig(
        sensor_id="BENCH_OPTICAL_SIM",
        station=opt_station,
        angle_sigma_arcsec=15.0 * noise_mult,
        enforce_darkness=(scenario_mode != "angular_wraparound"),
        enforce_sunlit_target=(scenario_mode != "angular_wraparound"),
    )
    rad_cfg = SimulatedRadarConfig(
        sensor_id="BENCH_RADAR_SIM",
        station=ALMATY_STATION,
        measurement_mode="range_rate_angles" if scenario_mode in ("eccentric_orbit", "angular_wraparound") else "range_range_rate",
        range_sigma_km=0.025 * noise_mult,
        range_rate_sigma_km_s=0.0005 * noise_mult,
    )
    lid_cfg = SimulatedLidarConfig(station=ALMATY_STATION, range_sigma_km=0.010 * noise_mult)

    cfgs: tuple[SensorConfig, ...] = (opt_cfg, rad_cfg, lid_cfg)
    bundle = generate_multisensor_observations(
        timestamps_utc=timestamps[:-1],
        truth_states_teme=states_true[:-1],
        configs=cfgs,
        seed=int(seed) + 100000,
        include_noise=True,
    )
    all_obs = bundle["observations"]
    if scenario_mode == "noisy_outage":
        # Drop middle 3 radar epochs to test outage bridge
        rad_seen = 0
        filtered = []
        for o in all_obs:
            if o["sensor_type"] == "radar":
                rad_seen += 1
                if rad_seen in (3, 4, 5):
                    continue
            filtered.append(o)
        all_obs = filtered

    causal_obs = [{k: v for k, v in o.items() if k != "z_clean"} for o in all_obs]

    t_e0 = time.perf_counter()
    ekf_res = run_multisensor_ekf(
        initial_state_teme=x0_nom,
        initial_cov_teme=p0_teme,
        t_anchor_utc=t_anchor,
        t_end_utc=tca_utc,
        observations=causal_obs,
        process_noise=process_noise,
        enable_chi2_gating=True,
    )
    ekf_ms = (time.perf_counter() - t_e0) * 1000.0

    ukf_res = run_multisensor_ukf(
        initial_state_teme=x0_nom,
        initial_cov_teme=p0_teme,
        t_anchor_utc=t_anchor,
        t_end_utc=tca_utc,
        observations=causal_obs,
        process_noise=process_noise,
        ukf_config=ukf_config,
        enable_chi2_gating=True,
    )

    def _summarize(res: dict[str, Any], runtime_ms: float) -> dict[str, Any]:
        xf = res["final_state_teme"]
        pf = res["final_cov_teme"]
        pos_err = float(np.linalg.norm(xf[:3] - x_true_tca[:3]))
        vel_err = float(np.linalg.norm(xf[3:] - x_true_tca[3:]))
        nees = _compute_nees(xf, pf, x_true_tca)
        return {
            "pos_error_km": pos_err,
            "vel_error_km_s": vel_err,
            "pos_rss_sigma_km": float(res["final_metrics_teme"]["pos_rss_sigma_km"]),
            "vel_rss_sigma_km_s": float(res["final_metrics_teme"]["vel_rss_sigma_km_s"]),
            "nees": nees,
            "mean_normalized_nis": res.get("mean_normalized_nis"),
            "mean_nis": res.get("mean_nis"),
            "total_measurement_dof": int(res.get("total_measurement_dof", 0)),
            "updates_processed": int(res.get("updates_processed", 0)),
            "gated_count": int(res.get("gated_count", 0)),
            "failed_updates": int(res.get("failed_updates_count", 0)),
            "covariance_repaired": bool(res.get("covariance_repaired", False)),
            "is_psd": bool(res["final_metrics_teme"]["is_psd"]),
            "runtime_ms": float(runtime_ms),
            "step_logs": res["step_logs"],
        }

    return {
        "seed": int(seed),
        "scenario_mode": scenario_mode,
        "target_norad_id": int(rec["NORAD_CAT_ID"]),
        "arc_seconds": float(arc_seconds),
        "observation_count": len(causal_obs),
        "ekf": _summarize(ekf_res, ekf_ms),
        "ukf": _summarize(ukf_res, ukf_res["runtime_ms"]),
    }


def run_ekf_vs_ukf_benchmark(
    *,
    scenario: dict[str, Any] | None = None,
    scenario_mode: str = "nominal_leo",
    target_object: str = "object_b",
    seeds: Sequence[int] = (76000, 76001, 76002),
    ukf_config: UKFConfig = UKFConfig(),
    process_noise: ProcessNoiseConfig = ProcessNoiseConfig(),
) -> dict[str, Any]:
    """Run deterministic multi-seed EKF vs UKF comparison over identical simulated measurements."""
    if scenario_mode not in BENCHMARK_SCENARIOS:
        raise ValueError(f"Unknown scenario_mode {scenario_mode!r}; expected one of {BENCHMARK_SCENARIOS}")
    if target_object not in ("object_a", "object_b"):
        raise ValueError("target_object must be 'object_a' or 'object_b'")
    if not seeds:
        raise ValueError("seeds must be non-empty")

    if scenario is None:
        try:
            records = load_retasking_reference_pair()
        except Exception:
            records = load_catalogue()
        scenario = select_crossing_scenario(records, DEFAULT_SCENARIO_NORADS, DEFAULT_SCREEN_START_UTC, hours=4.0)

    trials = [
        _run_single_ekf_vs_ukf_trial(
            scenario=scenario,
            scenario_mode=scenario_mode,
            target_object=target_object,
            seed=int(sd),
            ukf_config=ukf_config,
            process_noise=process_noise,
        )
        for sd in seeds
    ]

    def _agg(est_key: str) -> dict[str, Any]:
        rows = [t[est_key] for t in trials]
        nees_vals = [r["nees"] for r in rows if r["nees"] is not None]
        norm_nis_vals = [r["mean_normalized_nis"] for r in rows if r["mean_normalized_nis"] is not None]
        nis_vals = [r["mean_nis"] for r in rows if r["mean_nis"] is not None]
        # 6-DOF chi2 99% upper bound ~ 16.812
        consistent_cnt = sum(1 for v in nees_vals if 0.0 <= v <= 16.812)
        return {
            "estimator": est_key.upper(),
            "n_trials": len(rows),
            "pos_rmse_km": round(float(np.sqrt(np.mean([r["pos_error_km"] ** 2 for r in rows]))), 6),
            "vel_rmse_km_s": round(float(np.sqrt(np.mean([r["vel_error_km_s"] ** 2 for r in rows]))), 8),
            "mean_pos_rss_sigma_km": round(float(np.mean([r["pos_rss_sigma_km"] for r in rows])), 6),
            "mean_vel_rss_sigma_km_s": round(float(np.mean([r["vel_rss_sigma_km_s"] for r in rows])), 8),
            "mean_nees": round(float(np.mean(nees_vals)), 4) if nees_vals else None,
            "expected_nees": 6.0,
            "nees_consistency_rate": round(consistent_cnt / max(1, len(nees_vals)), 4) if nees_vals else None,
            "mean_normalized_nis": round(float(np.mean(norm_nis_vals)), 4) if norm_nis_vals else None,
            "expected_normalized_nis": 1.0,
            "mean_raw_nis": round(float(np.mean(nis_vals)), 4) if nis_vals else None,
            "mean_updates_processed": round(float(np.mean([r["updates_processed"] for r in rows])), 2),
            "total_gated": int(sum(r["gated_count"] for r in rows)),
            "total_failed_updates": int(sum(r["failed_updates"] for r in rows)),
            "repaired_trials": int(sum(1 for r in rows if r["covariance_repaired"])),
            "all_psd": all(bool(r["is_psd"]) for r in rows),
            "mean_runtime_ms": round(float(np.mean([r["runtime_ms"] for r in rows])), 2),
        }

    # Include compact step-by-step trajectory from seed 0 for diagnostics/charts
    first = trials[0]
    series = {
        "offsets_s": [s["offset_seconds"] for s in first["ekf"]["step_logs"]],
        "ekf_pos_sigma_km": [s["posterior_pos_rss_km"] for s in first["ekf"]["step_logs"]],
        "ukf_pos_sigma_km": [s["posterior_pos_rss_km"] for s in first["ukf"]["step_logs"]],
        "ekf_norm_nis": [s["normalized_nis"] for s in first["ekf"]["step_logs"]],
        "ukf_norm_nis": [s["normalized_nis"] for s in first["ukf"]["step_logs"]],
    }

    ekf_agg = _agg("ekf")
    ukf_agg = _agg("ukf")
    ukf_meta = {
        "alpha": ukf_config.alpha,
        "beta": ukf_config.beta,
        "kappa": ukf_config.kappa,
        "allow_psd_repair": ukf_config.allow_psd_repair,
    }
    return {
        "simulation_label": "SIMULATED",
        "operational_observations": False,
        "collision_probability_valid": False,
        "evaluation_truth_used": True,
        "scenario_mode": scenario_mode,
        "target_object": target_object,
        "target_norad_id": int(first["target_norad_id"]),
        "arc_seconds": float(first["arc_seconds"]),
        "n_trials": len(seeds),
        "seeds": [int(s) for s in seeds],
        "ukf_params": ukf_meta,
        "ukf_config": ukf_meta,
        "ekf": ekf_agg,
        "ukf": ukf_agg,
        "estimators": {"ekf": ekf_agg, "ukf": ukf_agg},
        "first_trial_series": series,
    }
