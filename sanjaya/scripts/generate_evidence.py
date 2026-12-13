"""Reproducible Stage 4 Research Evidence Generator for SANJAYA.

Runs genuine verification benchmarks across Stage 1, 2A, 2B, and 2C components
using existing repository modules and records exact results to JSON.
Never fabricates or hardcodes metrics.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.retasking import (
    DEFAULT_PRE_RETASK_WINDOW_THRESHOLD,
    DEFAULT_WINDOW_CALIBRATED_NIS_THRESHOLD,
    POLICIES,
    ProcessNoiseConfig,
    SimulatedLidarConfig,
    quantify_light_time_error,
    run_anomaly_detection_experiment,
    run_ekf_monte_carlo_whitening,
    run_nis_monte_carlo_calibration,
    run_retasking_monte_carlo,
    run_stage2b_lidar_experiment,
    validate_3d_band_probabilities_vs_mc,
    validate_folded_normal_vs_3d_mc,
    validate_pre_retask_nis_threshold,
)
from backend.retasking.policy import _prepare_retasking_context


OUTPUT_PATH = PROJECT_ROOT / "docs" / "evidence" / "evidence_summary.json"


def _clean_json(obj):
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    if isinstance(obj, (np.floating, float)):
        return float(obj)
    if isinstance(obj, (np.integer, int)):
        return int(obj)
    if isinstance(obj, dict):
        return {k: _clean_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_clean_json(v) for v in obj]
    return obj


def main() -> int:
    t0 = time.perf_counter()
    ctx = _prepare_retasking_context()

    # 1. Stage 2A Calibration Validation (full 30m window & 25m pre-retask window)
    val_30m = run_nis_monte_carlo_calibration(
        scenario=ctx["scenario"],
        target_object="object_a",
        n_trials=100,
        base_seed=20000,
        nis_threshold=DEFAULT_WINDOW_CALIBRATED_NIS_THRESHOLD,
    )
    val_25m = validate_pre_retask_nis_threshold(
        threshold=DEFAULT_PRE_RETASK_WINDOW_THRESHOLD,
        scenario=ctx["scenario"],
        n_trials=100,
        base_seed=60000,
    )
    anom_sweep = {
        "no_anomaly_control": run_anomaly_detection_experiment(
            scenario=ctx["scenario"], delta_v_m_s=0.0, sample_initial_error=False, seed=42
        )["detection_summary"],
        "manoeuvre_I_5ms": run_anomaly_detection_experiment(
            scenario=ctx["scenario"], ric_direction="I", delta_v_m_s=5.0, sample_initial_error=False, seed=42
        )["detection_summary"],
        "manoeuvre_C_5ms": run_anomaly_detection_experiment(
            scenario=ctx["scenario"], ric_direction="C", delta_v_m_s=5.0, sample_initial_error=False, seed=42
        )["detection_summary"],
        "manoeuvre_R_15ms": run_anomaly_detection_experiment(
            scenario=ctx["scenario"], ric_direction="R", delta_v_m_s=15.0, sample_initial_error=False, seed=42
        )["detection_summary"],
    }

    # 2. Stage 2B Simulated LiDAR & EKF Summary (Zero vs CWNA + 15-trial whitening)
    ekf_zero = run_stage2b_lidar_experiment(
        scenario=ctx["scenario"],
        target_object="object_a",
        process_noise=ProcessNoiseConfig("zero"),
        seed=31001,
    )
    ekf_cwna = run_stage2b_lidar_experiment(
        scenario=ctx["scenario"],
        target_object="object_a",
        process_noise=ProcessNoiseConfig("cwna_ric"),
        seed=31001,
    )
    ekf_whitening = run_ekf_monte_carlo_whitening(
        scenario=ctx["scenario"],
        target_object="object_a",
        n_trials=15,
        base_seed=40000,
        lidar_config=SimulatedLidarConfig(),
        process_noise=ProcessNoiseConfig("zero"),
    )

    # 3. Stage 2C 3D RB-Sobol vs Legacy 1D Folded Normal against independent 3D MC
    q_rot = np.linalg.qr(np.array([[1.0, 0.4, -0.2], [0.2, 1.0, 0.5], [-0.3, 0.1, 1.0]]))[0]
    cov_rot = q_rot @ np.diag([1.2 ** 2, 2.5 ** 2, 0.7 ** 2]) @ q_rot.T
    prob_validation = {}
    for b_km in (1.0, 5.0, 25.0):
        res_3d = validate_3d_band_probabilities_vs_mc([b_km, 0.0, 0.0], cov_rot, n_mc_samples=50000, m_pow=10, seed=95001)
        res_1d = validate_folded_normal_vs_3d_mc(b_km, cov_rot, n_samples=50000, seed=95002)
        prob_validation[f"boundary_{b_km}km"] = {
            "3d_qmc_max_abs_error": res_3d["max_abs_prob_error"],
            "3d_qmc_entropy_abs_error_nats": res_3d["entropy_abs_error_nats"],
            "legacy_1d_max_abs_error": res_1d["max_abs_prob_error"],
            "legacy_1d_entropy_abs_error_nats": res_1d["entropy_abs_error_nats"],
        }

    # 4. Four-Policy Comparative Experiments across 3 Regimes (n_trials=20 each)
    mc_regimes = {
        "no_manoeuvre_control_20t": run_retasking_monte_carlo(
            n_trials=20,
            experiment_seed=70000,
            manoeuvre_object=None,
            delta_v_m_s=0.0,
            max_observations=6,
            context=ctx,
        ),
        "manoeuvre_object_b_5ms_budget6_20t": run_retasking_monte_carlo(
            n_trials=20,
            experiment_seed=72000,
            manoeuvre_object="object_b",
            ric_direction="I",
            delta_v_m_s=5.0,
            max_observations=6,
            context=ctx,
        ),
        "manoeuvre_object_b_5ms_budget2_slew1_20t": run_retasking_monte_carlo(
            n_trials=20,
            experiment_seed=74000,
            manoeuvre_object="object_b",
            ric_direction="I",
            delta_v_m_s=5.0,
            max_observations=2,
            slew_switch_cost_slots=1,
            context=ctx,
        ),
    }

    evidence = {
        "simulation_label": "SIMULATED",
        "collision_probability_valid": False,
        "autonomous_collision_avoidance": False,
        "generation_runtime_seconds": round(time.perf_counter() - t0, 3),
        "baseline_reconciliation": ctx["baseline_reconciliation"],
        "stage2a_calibration": {
            "full_30m_window_threshold": DEFAULT_WINDOW_CALIBRATED_NIS_THRESHOLD,
            "full_30m_validation_100t": {
                "persistent_false_alarm_rate": val_30m["persistent_false_alarm_rate"],
                "wilson_95ci": val_30m.get("persistent_false_alarm_wilson_95ci"),
                "empirical_mean_nis": val_30m["empirical_mean_nis"],
                "lag1_nis_autocorrelation": val_30m["mean_within_trial_lag1_nis_autocorr"],
            },
            "pre_retask_25m_threshold": DEFAULT_PRE_RETASK_WINDOW_THRESHOLD,
            "pre_retask_25m_validation_100t": {
                "persistent_false_alarm_rate": val_25m["persistent_false_alarm_rate"],
                "wilson_95ci": val_25m["persistent_false_alarm_wilson_95ci"],
                "empirical_mean_nis": val_25m["empirical_mean_nis"],
                "lag1_nis_autocorrelation": val_25m["mean_within_trial_lag1_nis_autocorr"],
            },
            "impulse_detection_examples": anom_sweep,
        },
        "stage2b_lidar_ekf": {
            "light_time_quantification_zero": ekf_zero["light_time_quantification"],
            "ekf_zero_process_noise": ekf_zero["ekf_summary"],
            "ekf_cwna_process_noise": ekf_cwna["ekf_summary"],
            "ekf_whitening_15t": ekf_whitening,
        },
        "stage2c_3d_prob_validation_vs_50k_mc": prob_validation,
        "four_policy_monte_carlo_regimes": mc_regimes,
    }

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(json.dumps(_clean_json(evidence), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Saved Stage 4 research evidence package -> {OUTPUT_PATH} ({evidence['generation_runtime_seconds']} s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
