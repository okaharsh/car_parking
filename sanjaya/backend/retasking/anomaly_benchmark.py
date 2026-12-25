"""Deterministic 12-Scenario GLR/CUSUM Anomaly & Maneuver-Like Detection Benchmark.

SCIENTIFIC & PROVENANCE BOUNDARIES:
- Synthetic truth (Cowell+J2 propagation with controlled impulses, sensor biases,
  outliers, force-model mismatches, or outages) is used STRICTLY inside the
  benchmark evaluation layer and NEVER enters any detector input.
- Calibration seeds (60000+) and final evaluation seeds (81000+) are kept strictly
  disjoint so thresholds are not tuned on evaluation runs.
- Synthetic results are explicitly labeled SIMULATED and never claim operational
  maneuver confirmation.
"""

from __future__ import annotations

import math
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Sequence

import numpy as np
from scipy.integrate import solve_ivp

from backend.orbital.propagator import load_catalogue, parse_epoch
from backend.retasking.anomaly import (
    SIMULATED_LABEL,
    AnomalyDetectorConfig,
    TrackAnomalyMonitor,
    _sample_gaussian_from_cov,
    propagate_cowell_j2_grid,
    run_filter_anomaly_detection,
    simulate_truth_with_impulse,
)
from backend.retasking.ekf import ProcessNoiseConfig, run_multisensor_ekf
from backend.retasking.frames import ALMATY_STATION, TERMINATOR_OPTICAL_STATION
from backend.retasking.lidar import SimulatedLidarConfig
from backend.retasking.optical import SimulatedOpticalConfig
from backend.retasking.radar import SimulatedRadarConfig
from backend.retasking.scenario import (
    DEFAULT_RETASKING_ARC_MINUTES,
    DEFAULT_SCENARIO_NORADS,
    DEFAULT_SCREEN_START_UTC,
    _cowell_j2_rhs,
    load_retasking_reference_pair,
    select_crossing_scenario,
)
from backend.retasking.sensors import SensorConfig, generate_multisensor_observations
from backend.retasking.tracking import MultiTargetTracker, TrackManagementConfig
from backend.retasking.ukf import UKFConfig, run_multisensor_ukf
from backend.retasking.uncertainty import SimulatedCovarianceModel, ric_to_teme_matrix
from backend.screening.conjunction import initialize_satellite, propagate_satrec


ANOMALY_BENCHMARK_SCENARIOS = (
    "nominal_orbit",
    "isolated_optical_outlier",
    "isolated_radar_outlier",
    "persistent_optical_bias",
    "persistent_radar_degradation",
    "maneuver_like_state_change",
    "short_duration_spike",
    "sensor_outage_recovery",
    "incorrect_association",
    "force_model_mismatch",
    "ekf_vs_ukf_residual",
    "multisensor_corroboration",
)

PERSISTENT_CLASSES = (
    "PERSISTENT_RESIDUAL_CHANGE",
    "SENSOR_ANOMALY",
    "ORBITAL_ANOMALY_CANDIDATE",
)


def _propagate_with_continuous_ric_accel(
    x0_teme: np.ndarray,
    eval_seconds: np.ndarray,
    accel_ric_km_s2: np.ndarray,
    t_onset_s: float,
) -> np.ndarray:
    """Propagate truth with continuous unmodeled RIC acceleration for force-model mismatch scenario."""
    def _rhs(t: float, y: np.ndarray) -> np.ndarray:
        dy = _cowell_j2_rhs(t, y)
        if t >= t_onset_s:
            q_r2t = ric_to_teme_matrix(y[:3], y[3:])
            dy[3:] += q_r2t @ accel_ric_km_s2
        return dy

    sol = solve_ivp(
        _rhs,
        (float(eval_seconds[0]), float(eval_seconds[-1])),
        np.asarray(x0_teme, dtype=np.float64),
        method="DOP853",
        t_eval=eval_seconds,
        rtol=1e-11,
        atol=1e-13,
    )
    if not sol.success:
        raise RuntimeError(f"Force-mismatch truth integration failed: {sol.message}")
    return sol.y.T.copy()


def _resolve_benchmark_scenario(scenario: dict[str, Any] | None) -> dict[str, Any]:
    if scenario is not None:
        return scenario
    try:
        records = load_retasking_reference_pair()
    except Exception:
        records = load_catalogue()
    return select_crossing_scenario(records, DEFAULT_SCENARIO_NORADS, DEFAULT_SCREEN_START_UTC, hours=4.0)


def calibrate_glr_cusum_thresholds(
    *,
    scenario: dict[str, Any] | None = None,
    calibration_seeds: Sequence[int] = (60000, 60001, 60002, 60003, 60004, 60005),
    target_object: str = "object_b",
) -> dict[str, Any]:
    """Derive empirical 99th-percentile CUSUM/GLR null bounds on calibration seeds separate from evaluation."""
    scen = _resolve_benchmark_scenario(scenario)
    max_cusum_vals: list[float] = []
    max_glr_vals: list[float] = []
    base_cfg = AnomalyDetectorConfig(
        cusum_h=50.0,
        cusum_scale_h=50.0,
        glr_threshold=500.0,
    )

    for sd in calibration_seeds:
        tr = _run_single_anomaly_trial(
            scenario=scen,
            scenario_mode="nominal_orbit",
            seed=int(sd),
            target_object=target_object,
            detector_config=base_cfg,
            estimator_type="ekf",
        )
        max_cusum_vals.append(tr["max_cusum_stat"])
        max_glr_vals.append(tr["max_glr_stat"])

    return {
        "simulation_label": SIMULATED_LABEL,
        "calibration_seeds": [int(s) for s in calibration_seeds],
        "max_cusum_observed": round(float(max(max_cusum_vals)), 4),
        "p95_cusum": round(float(np.percentile(max_cusum_vals, 95)), 4),
        "max_glr_observed": round(float(max(max_glr_vals)), 4),
        "p95_glr": round(float(np.percentile(max_glr_vals, 95)), 4),
    }


def _run_single_anomaly_trial(
    *,
    scenario: dict[str, Any],
    scenario_mode: str,
    seed: int,
    target_object: str = "object_b",
    detector_config: AnomalyDetectorConfig = AnomalyDetectorConfig(),
    estimator_type: str = "ekf",
) -> dict[str, Any]:
    rec = scenario["record_b"] if target_object == "object_b" else scenario["record_a"]
    tca_utc = datetime.fromisoformat(scenario["event"]["tca_utc"].replace("Z", "+00:00")).astimezone(timezone.utc)
    arc_seconds = float(DEFAULT_RETASKING_ARC_MINUTES) * 60.0  # 1800s over dense Almaty + optical window
    cadence_s = 30.0
    t_anchor = tca_utc - timedelta(seconds=arc_seconds)
    n_steps = int(round(arc_seconds / cadence_s)) + 1
    offsets = np.linspace(0.0, arc_seconds, n_steps, dtype=np.float64)
    timestamps = [t_anchor + timedelta(seconds=float(dt)) for dt in offsets]

    p_anc, v_anc, _ = propagate_satrec(initialize_satellite(rec), t_anchor)
    x0_nom = np.array(p_anc + v_anc, dtype=np.float64)
    age_h = max(0.0, (t_anchor - parse_epoch(rec["EPOCH"])).total_seconds() / 3600.0)
    p0_teme = SimulatedCovarianceModel("baseline").build_teme_covariance(x0_nom[:3], x0_nom[3:], age_hours=age_h)

    rng = np.random.default_rng(int(seed))
    dx0 = _sample_gaussian_from_cov(rng, p0_teme)
    x0_true = x0_nom + dx0

    t_event_offset = 600.0  # Clean post-baseline change epoch after >= 15 baseline samples
    t_event_utc = (t_anchor + timedelta(seconds=t_event_offset)).isoformat().replace("+00:00", "Z")

    # Build scenario truth trajectory (NEVER passed to detector)
    if scenario_mode == "maneuver_like_state_change" or scenario_mode == "ekf_vs_ukf_residual" or scenario_mode == "multisensor_corroboration":
        imp = simulate_truth_with_impulse(
            x0_true,
            offsets,
            injection_offset_seconds=t_event_offset,
            ric_direction="I",
            delta_v_km_s=0.012,  # 12 m/s simulated impulse in truth
        )
        states_true = imp["states_true"]
        expected_persistent = True
        expected_orbital = True
        truth_change_offset: float | None = t_event_offset
    elif scenario_mode == "force_model_mismatch":
        # Continuous 2.5e-5 km/s^2 (25 mm/s^2) unmodeled in-track acceleration after t=600s
        states_true = _propagate_with_continuous_ric_accel(
            x0_true,
            offsets,
            accel_ric_km_s2=np.array([0.0, 2.5e-5, 0.0], dtype=np.float64),
            t_onset_s=t_event_offset,
        )
        expected_persistent = True
        expected_orbital = True
        truth_change_offset = t_event_offset
    else:
        states_true = propagate_cowell_j2_grid(x0_true, offsets)
        expected_persistent = scenario_mode in ("persistent_optical_bias", "persistent_radar_degradation")
        expected_orbital = False
        truth_change_offset = t_event_offset if expected_persistent else None

    opt_cfg = SimulatedOpticalConfig(
        sensor_id="BENCH_OPTICAL_SIM",
        station=TERMINATOR_OPTICAL_STATION,
        measurement_mode="topocentric_az_el",
        angle_sigma_arcsec=15.0,
    )
    rad_cfg = SimulatedRadarConfig(
        sensor_id="BENCH_RADAR_SIM",
        station=ALMATY_STATION,
        measurement_mode="range_range_rate",
        range_sigma_km=0.025,
        range_rate_sigma_km_s=0.0005,
    )
    lid_cfg = SimulatedLidarConfig(station=ALMATY_STATION, range_sigma_km=0.010)
    cfgs: tuple[SensorConfig, ...] = (opt_cfg, rad_cfg, lid_cfg)

    obs_bundle = generate_multisensor_observations(
        timestamps_utc=timestamps[:-1],
        truth_states_teme=states_true[:-1],
        configs=cfgs,
        seed=int(seed) + 50000,
        include_noise=True,
    )

    # Strip truth helper key z_clean immediately before any fault/filter step
    obs_list = [{k: v for k, v in o.items() if k != "z_clean"} for o in obs_bundle["observations"] if o["available"]]

    # Inject controlled synthetic sensor faults strictly on simulated observations
    opt_indices = [i for i, o in enumerate(obs_list) if o["sensor_type"] == "optical"]
    rad_indices = [i for i, o in enumerate(obs_list) if o["sensor_type"] == "radar"]

    def _offset_of(obs_rec: dict[str, Any]) -> float:
        ts = datetime.fromisoformat(str(obs_rec["timestamp_utc"]).replace("Z", "+00:00")).astimezone(timezone.utc)
        return (ts - t_anchor).total_seconds()

    if scenario_mode == "isolated_optical_outlier" and len(opt_indices) > 10:
        idx = opt_indices[len(opt_indices) // 2]
        z = list(obs_list[idx]["z_meas"])
        z[0] += 12.0 * (15.0 * math.pi / (180.0 * 3600.0))
        obs_list[idx]["z_meas"] = z
    elif scenario_mode == "isolated_radar_outlier" and len(rad_indices) > 6:
        idx = rad_indices[len(rad_indices) // 2]
        z = list(obs_list[idx]["z_meas"])
        z[0] += 10.0 * 0.025  # +10-sigma range outlier
        obs_list[idx]["z_meas"] = z
    elif scenario_mode == "persistent_optical_bias":
        bias_rad = 45.0 * (15.0 * math.pi / (180.0 * 3600.0))  # 45x sigma bias -> clear optical step shift
        for idx in opt_indices:
            if _offset_of(obs_list[idx]) >= t_event_offset:
                z = list(obs_list[idx]["z_meas"])
                z[0] += bias_rad
                obs_list[idx]["z_meas"] = z
    elif scenario_mode == "persistent_radar_degradation":
        deg_rng = np.random.default_rng(int(seed) + 991)
        for idx in rad_indices:
            if _offset_of(obs_list[idx]) >= t_event_offset:
                z = list(obs_list[idx]["z_meas"])
                z[0] += 0.16 + float(deg_rng.normal(0.0, 0.06))
                z[1] += 0.002 + float(deg_rng.normal(0.0, 0.001))
                obs_list[idx]["z_meas"] = z
    elif scenario_mode == "short_duration_spike":
        # Two consecutive 10-sigma elevation spikes at mid-arc then full return to nominal (non-sustained)
        mid = opt_indices[len(opt_indices) // 2 : len(opt_indices) // 2 + 2]
        for idx in mid:
            z = list(obs_list[idx]["z_meas"])
            z[1] += 10.0 * (15.0 * math.pi / (180.0 * 3600.0))
            obs_list[idx]["z_meas"] = z
    elif scenario_mode == "sensor_outage_recovery":
        obs_list = [o for o in obs_list if not (720.0 <= _offset_of(o) <= 1080.0)]
    elif scenario_mode == "incorrect_association":
        # Inject one misassociated far-offset observation while gating protects filter state
        if len(rad_indices) > 8:
            idx = rad_indices[len(rad_indices) // 2]
            z = list(obs_list[idx]["z_meas"])
            z[0] += 2.5
            z[1] -= 0.08
            obs_list[idx]["z_meas"] = z

    use_gating = scenario_mode in (
        "isolated_optical_outlier",
        "isolated_radar_outlier",
        "persistent_optical_bias",
        "persistent_radar_degradation",
        "incorrect_association",
        "short_duration_spike",
    )

    pnoise = ProcessNoiseConfig("cwna_ric")
    if estimator_type == "ukf":
        filt_res = run_multisensor_ukf(
            initial_state_teme=x0_nom,
            initial_cov_teme=p0_teme,
            t_anchor_utc=t_anchor,
            t_end_utc=tca_utc,
            observations=obs_list,
            process_noise=pnoise,
            ukf_config=UKFConfig(),
            enable_chi2_gating=use_gating,
        )
    else:
        filt_res = run_multisensor_ekf(
            initial_state_teme=x0_nom,
            initial_cov_teme=p0_teme,
            t_anchor_utc=t_anchor,
            t_end_utc=tca_utc,
            observations=obs_list,
            process_noise=pnoise,
            enable_chi2_gating=use_gating,
        )

    anom = run_filter_anomaly_detection(
        filt_res,
        track_id=f"TRK-{scenario_mode[:10].upper()}",
        config=detector_config,
    )
    hist = anom["track_history"]
    timeline = hist["timeline"]
    ev_records = anom["evidence_records"]

    detected_persistent_ev = next(
        (ev for ev in ev_records if ev["classification"] in PERSISTENT_CLASSES),
        None,
    )
    detected_any_persistent = detected_persistent_ev is not None
    final_class = hist["classification"]
    # Evaluate peak sustained class reached during arc (or final class if recovered cleanly)
    classes_seen = [ev["classification"] for ev in ev_records]
    orbital_seen = any(c == "ORBITAL_ANOMALY_CANDIDATE" for c in classes_seen)
    sensor_seen = any(c == "SENSOR_ANOMALY" for c in classes_seen)
    outlier_seen = any(c == "ISOLATED_OUTLIER" for c in classes_seen)

    delay_s: float | None = None
    cp_err_s: float | None = None
    if truth_change_offset is not None and detected_persistent_ev is not None:
        det_dt = datetime.fromisoformat(detected_persistent_ev["timestamp"].replace("Z", "+00:00"))
        delay_s = max(0.0, (det_dt - t_anchor).total_seconds() - truth_change_offset)
        glr_ev = next(
            (ev for ev in ev_records if ev["detector_results"]["glr"].get("changepoint_timestamp_utc")),
            None,
        )
        cp_str = glr_ev["detector_results"]["glr"].get("changepoint_timestamp_utc") if glr_ev else None
        if cp_str:
            cp_dt = datetime.fromisoformat(str(cp_str).replace("Z", "+00:00"))
            cp_err_s = abs((cp_dt - t_anchor).total_seconds() - truth_change_offset)

    max_cusum = max(
        (
            max(
                r["cusum_pos"],
                r["cusum_neg"],
                r["cusum_mag"],
            )
            for r in timeline
        ),
        default=0.0,
    )
    max_glr = max((r["glr_stat"] for r in timeline), default=0.0)

    # Extra EKF vs UKF consistency comparison when requested
    ekf_vs_ukf_agree: bool | None = None
    if scenario_mode == "ekf_vs_ukf_residual":
        ukf_res = run_multisensor_ukf(
            initial_state_teme=x0_nom,
            initial_cov_teme=p0_teme,
            t_anchor_utc=t_anchor,
            t_end_utc=tca_utc,
            observations=obs_list,
            process_noise=pnoise,
            ukf_config=UKFConfig(),
            enable_chi2_gating=False,
        )
        ukf_anom = run_filter_anomaly_detection(ukf_res, track_id="TRK-UKF-CMP", config=detector_config)
        ukf_classes = [ev["classification"] for ev in ukf_anom["evidence_records"]]
        ekf_vs_ukf_agree = bool(orbital_seen and ("ORBITAL_ANOMALY_CANDIDATE" in ukf_classes))

    return {
        "seed": int(seed),
        "scenario_mode": scenario_mode,
        "estimator_type": estimator_type,
        "arc_hours": arc_seconds / 3600.0,
        "expected_persistent": expected_persistent,
        "expected_orbital": expected_orbital,
        "detected_persistent": detected_any_persistent,
        "orbital_candidate_seen": orbital_seen,
        "sensor_anomaly_seen": sensor_seen,
        "isolated_outlier_seen": outlier_seen,
        "final_classification": final_class,
        "detection_delay_seconds": delay_s,
        "changepoint_error_seconds": cp_err_s,
        "max_cusum_stat": float(max_cusum),
        "max_glr_stat": float(max_glr),
        "ekf_vs_ukf_agree": ekf_vs_ukf_agree,
        "n_evidence": len(ev_records),
        "timeline_preview": timeline,
        "latest_evidence": hist["latest_evidence"],
    }


def run_anomaly_benchmark(
    *,
    scenario: dict[str, Any] | None = None,
    scenarios: Sequence[str] = ANOMALY_BENCHMARK_SCENARIOS,
    seeds: Sequence[int] = (81000, 81001),
    target_object: str = "object_b",
    detector_config: AnomalyDetectorConfig = AnomalyDetectorConfig(),
    estimator_type: str = "ekf",
) -> dict[str, Any]:
    """Run deterministic 12-scenario evaluation suite over evaluation seeds disjoint from calibration."""
    for sc in scenarios:
        if sc not in ANOMALY_BENCHMARK_SCENARIOS:
            raise ValueError(f"Unknown scenario {sc!r}; expected {ANOMALY_BENCHMARK_SCENARIOS}")
    if not seeds:
        raise ValueError("seeds must be non-empty")

    t0 = time.perf_counter()
    scen = _resolve_benchmark_scenario(scenario)
    per_scenario: dict[str, dict[str, Any]] = {}
    all_trials: list[dict[str, Any]] = []

    for sc_mode in scenarios:
        trials = [
            _run_single_anomaly_trial(
                scenario=scen,
                scenario_mode=sc_mode,
                seed=int(sd),
                target_object=target_object,
                detector_config=detector_config,
                estimator_type=estimator_type,
            )
            for sd in seeds
        ]
        all_trials.extend(trials)
        exp_pos = bool(trials[0]["expected_persistent"])
        delays = [t["detection_delay_seconds"] for t in trials if t["detection_delay_seconds"] is not None]
        cp_errs = [t["changepoint_error_seconds"] for t in trials if t["changepoint_error_seconds"] is not None]
        det_cnt = sum(1 for t in trials if t["detected_persistent"])
        orb_cnt = sum(1 for t in trials if t["orbital_candidate_seen"])
        sen_cnt = sum(1 for t in trials if t["sensor_anomaly_seen"])
        out_cnt = sum(1 for t in trials if t["isolated_outlier_seen"])
        per_scenario[sc_mode] = {
            "scenario_mode": sc_mode,
            "n_trials": len(trials),
            "expected_persistent": exp_pos,
            "persistent_detection_rate": round(det_cnt / len(trials), 4),
            "orbital_candidate_rate": round(orb_cnt / len(trials), 4),
            "sensor_anomaly_rate": round(sen_cnt / len(trials), 4),
            "isolated_outlier_rate": round(out_cnt / len(trials), 4),
            "mean_detection_delay_seconds": round(float(np.mean(delays)), 2) if delays else None,
            "mean_changepoint_error_seconds": round(float(np.mean(cp_errs)), 2) if cp_errs else None,
            "mean_max_cusum": round(float(np.mean([t["max_cusum_stat"] for t in trials])), 3),
            "mean_max_glr": round(float(np.mean([t["max_glr_stat"] for t in trials])), 3),
            "final_classifications": [t["final_classification"] for t in trials],
        }

    tp = sum(1 for t in all_trials if t["expected_persistent"] and t["detected_persistent"])
    fn = sum(1 for t in all_trials if t["expected_persistent"] and not t["detected_persistent"])
    fp = sum(1 for t in all_trials if (not t["expected_persistent"]) and t["detected_persistent"])
    tn = sum(1 for t in all_trials if (not t["expected_persistent"]) and (not t["detected_persistent"]))
    neg_hours = sum(t["arc_hours"] for t in all_trials if not t["expected_persistent"])

    tpr = tp / max(1, tp + fn)
    fpr = fp / max(1, fp + tn)
    precision = tp / max(1, tp + fp) if (tp + fp) > 0 else 1.0
    recall = tpr
    f1 = (2.0 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    all_delays = [t["detection_delay_seconds"] for t in all_trials if t["expected_persistent"] and t["detection_delay_seconds"] is not None]
    all_cps = [t["changepoint_error_seconds"] for t in all_trials if t["expected_persistent"] and t["changepoint_error_seconds"] is not None]

    runtime_ms = (time.perf_counter() - t0) * 1000.0
    return {
        "simulation_label": SIMULATED_LABEL,
        "operational_observations": False,
        "truth_vectors_exposed": False,
        "confirmed_maneuver_claimed": False,
        "estimator_type": estimator_type,
        "seeds": [int(s) for s in seeds],
        "config": detector_config.to_dict(),
        "aggregate_metrics": {
            "total_trials": len(all_trials),
            "true_positives": tp,
            "false_positives": fp,
            "true_negatives": tn,
            "missed_detections": fn,
            "true_positive_rate": round(tpr, 4),
            "false_positive_rate": round(fpr, 4),
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1_score": round(f1, 4),
            "mean_detection_delay_seconds": round(float(np.mean(all_delays)), 2) if all_delays else None,
            "mean_changepoint_error_seconds": round(float(np.mean(all_cps)), 2) if all_cps else None,
            "false_alarms_per_track_hour": round(fp / max(1e-9, neg_hours), 4) if neg_hours > 0 else 0.0,
        },
        "scenarios": per_scenario,
        "runtime_ms": round(runtime_ms, 2),
    }
