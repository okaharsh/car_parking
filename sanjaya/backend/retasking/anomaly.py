"""Milestone 2A: Controlled orbital anomaly injection and residual-based detection.

IMPORTANT SCIENTIFIC DISCLAIMERS:
- All trajectories, covariance matrices, tracking measurements, anomalies, and
  detections in this module are explicitly SIMULATED.
- Nominal prediction uses unperturbed anchor x0 with Cowell two-body + J2.
- Calibrated Monte Carlo truth draws initial state errors dx0 ~ N(0, P0) from
  SIMULATED_BASELINE_COVARIANCE and propagates (x0 + dx0) under the same Cowell+J2
  dynamics; nominal estimator does NOT receive dx0.
- Synthetic observations add measurement noise eta_k ~ N(0, R) onto true states.
- Does NOT use SGP4-vs-Cowell mismatch as an anomaly signal.
- Does NOT claim real LiDAR observations, EKF measurement updates, or operational
  anomaly detection.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Sequence

import numpy as np
from scipy.integrate import solve_ivp
from scipy.stats import chi2

from backend.orbital.propagator import parse_epoch
from backend.retasking.lidar import wrap_angle_rad
from backend.retasking.scenario import (
    DEFAULT_RETASKING_ARC_MINUTES,
    DEFAULT_SCENARIO_NORADS,
    DEFAULT_SCREEN_START_UTC,
    _cowell_j2_rhs,
    select_crossing_scenario,
)
from backend.retasking.uncertainty import (
    SimulatedCovarianceModel,
    ric_to_teme_matrix,
    teme_to_ric_matrix,
    transform_cov_ric_to_teme,
)
from backend.screening.conjunction import initialize_satellite, propagate_satrec


SIMULATED_LABEL = "SIMULATED"
DEFAULT_RTOL = 1e-12
DEFAULT_ATOL = 1e-14
# Empirical 99th percentile of max_persistent_nis (3 consecutive crossings over 30-min / 60s cadence)
# calibrated from 1,000 independent null trials (base_seed=10000, NORAD 30802, baseline profile, meas_sigma=0.15 km).
DEFAULT_WINDOW_CALIBRATED_NIS_THRESHOLD = 13.145249016523827

_RIC_AXIS_MAP: dict[str, tuple[str, np.ndarray]] = {
    "R": ("R", np.array([1.0, 0.0, 0.0], dtype=np.float64)),
    "RADIAL": ("R", np.array([1.0, 0.0, 0.0], dtype=np.float64)),
    "I": ("I", np.array([0.0, 1.0, 0.0], dtype=np.float64)),
    "IN-TRACK": ("I", np.array([0.0, 1.0, 0.0], dtype=np.float64)),
    "IN_TRACK": ("I", np.array([0.0, 1.0, 0.0], dtype=np.float64)),
    "C": ("C", np.array([0.0, 0.0, 1.0], dtype=np.float64)),
    "CROSS-TRACK": ("C", np.array([0.0, 0.0, 1.0], dtype=np.float64)),
    "CROSS_TRACK": ("C", np.array([0.0, 0.0, 1.0], dtype=np.float64)),
}


def normalize_ric_direction(direction: str) -> tuple[str, np.ndarray]:
    """Normalize a RIC direction specification to ('R'|'I'|'C', unit_vector)."""
    key = str(direction).strip().upper()
    if key not in _RIC_AXIS_MAP:
        raise ValueError(f"Unsupported RIC direction {direction!r}; expected R, I, or C")
    code, unit = _RIC_AXIS_MAP[key]
    return code, unit.copy()


def propagate_cowell_j2_grid(
    state_6d: np.ndarray | list[float],
    eval_seconds: np.ndarray | list[float],
    rtol: float = DEFAULT_RTOL,
    atol: float = DEFAULT_ATOL,
) -> np.ndarray:
    """Integrate 6D TEME state under Cowell+J2 over non-decreasing relative seconds."""
    y0 = np.asarray(state_6d, dtype=np.float64)
    if y0.shape != (6,):
        raise ValueError("state_6d must have shape (6,)")
    t_eval = np.asarray(eval_seconds, dtype=np.float64)
    if t_eval.ndim != 1 or len(t_eval) == 0:
        raise ValueError("eval_seconds must be a non-empty 1D array")
    if np.any(np.diff(t_eval) < -1e-12):
        raise ValueError("eval_seconds must be non-decreasing")

    t_start = float(t_eval[0])
    t_end = float(t_eval[-1])
    if abs(t_end - t_start) < 1e-12:
        return np.repeat(y0[None, :], len(t_eval), axis=0)

    sol = solve_ivp(
        _cowell_j2_rhs,
        (t_start, t_end),
        y0,
        method="DOP853",
        t_eval=t_eval,
        rtol=rtol,
        atol=atol,
    )
    if not sol.success:
        raise RuntimeError(f"Cowell+J2 grid integration failed: {sol.message}")
    return sol.y.T.copy()


def compute_stm_grid(
    state0_teme: np.ndarray | list[float],
    eval_seconds: np.ndarray | list[float],
    delta_pos_km: float = 0.005,
    delta_vel_km_s: float = 5e-6,
    rtol: float = DEFAULT_RTOL,
    atol: float = DEFAULT_ATOL,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute nominal states (N, 6) and central-difference STMs Phi(t_k, t_0) (N, 6, 6)."""
    x0 = np.asarray(state0_teme, dtype=np.float64)
    t_eval = np.asarray(eval_seconds, dtype=np.float64)
    states_nom = propagate_cowell_j2_grid(x0, t_eval, rtol=rtol, atol=atol)

    n = len(t_eval)
    phis = np.zeros((n, 6, 6), dtype=np.float64)
    deltas = [float(delta_pos_km)] * 3 + [float(delta_vel_km_s)] * 3

    for col, eps in enumerate(deltas):
        e_col = np.zeros(6, dtype=np.float64)
        e_col[col] = eps
        x_plus = propagate_cowell_j2_grid(x0 + e_col, t_eval, rtol=rtol, atol=atol)
        x_minus = propagate_cowell_j2_grid(x0 - e_col, t_eval, rtol=rtol, atol=atol)
        phis[:, :, col] = (x_plus - x_minus) / (2.0 * eps)

    # Ensure exact identity at t_0 if eval_seconds[0] == 0
    if abs(float(t_eval[0])) < 1e-12:
        phis[0] = np.eye(6, dtype=np.float64)
    return states_nom, phis


def simulate_truth_with_impulse(
    state0_teme: np.ndarray | list[float],
    eval_seconds: np.ndarray | list[float],
    injection_offset_seconds: float,
    ric_direction: str = "I",
    delta_v_km_s: float = 0.0,
    rtol: float = DEFAULT_RTOL,
    atol: float = DEFAULT_ATOL,
) -> dict[str, Any]:
    """Integrate simulated truth over eval_seconds with an optional RIC velocity impulse
    applied strictly to inertial velocity in the instantaneous RIC basis at t_inj.
    """
    x0 = np.asarray(state0_teme, dtype=np.float64)
    t_eval = np.asarray(eval_seconds, dtype=np.float64)
    dir_code, dir_unit = normalize_ric_direction(ric_direction)
    dv_mag = float(delta_v_km_s)
    t_inj = float(injection_offset_seconds)
    if t_inj < float(t_eval[0]) - 1e-12 or t_inj > float(t_eval[-1]) + 1e-12:
        raise ValueError("injection_offset_seconds must fall within [eval_seconds[0], eval_seconds[-1]]")

    if abs(dv_mag) == 0.0:
        states_true = propagate_cowell_j2_grid(x0, t_eval, rtol=rtol, atol=atol)
        nearest_idx = int(np.argmin(np.abs(t_eval - t_inj)))
        if abs(float(t_eval[nearest_idx]) - t_inj) <= 1e-9:
            x_inj_pre = states_true[nearest_idx].copy()
        else:
            x_inj_pre = propagate_cowell_j2_grid(x0, [float(t_eval[0]), t_inj], rtol=rtol, atol=atol)[-1]
        return {
            "states_true": states_true,
            "ric_direction": dir_code,
            "delta_v_km_s": 0.0,
            "delta_v_ric_km_s": np.zeros(3, dtype=np.float64),
            "delta_v_teme_km_s": np.zeros(3, dtype=np.float64),
            "injection_state_pre_teme": x_inj_pre,
            "injection_state_post_teme": x_inj_pre.copy(),
        }

    # Integrate pre-impulse leg up to t_inj together with any grid points <= t_inj
    pre_mask = t_eval <= (t_inj + 1e-12)
    pre_times = t_eval[pre_mask]
    need_inj_point = len(pre_times) == 0 or abs(float(pre_times[-1]) - t_inj) > 1e-9
    pre_query = np.append(pre_times, t_inj) if need_inj_point else pre_times
    pre_sol = propagate_cowell_j2_grid(x0, pre_query, rtol=rtol, atol=atol)

    x_inj_pre = pre_sol[-1].copy()
    q_ric_to_teme = ric_to_teme_matrix(x_inj_pre[:3], x_inj_pre[3:])
    dv_ric = dv_mag * dir_unit
    dv_teme = q_ric_to_teme @ dv_ric
    x_inj_post = x_inj_pre.copy()
    x_inj_post[3:] += dv_teme

    states_true = np.zeros((len(t_eval), 6), dtype=np.float64)
    if np.any(pre_mask):
        states_true[pre_mask] = pre_sol[: len(pre_times)]

    post_mask = ~pre_mask
    if np.any(post_mask):
        post_times = t_eval[post_mask]
        post_query = np.concatenate(([t_inj], post_times))
        post_sol = propagate_cowell_j2_grid(x_inj_post, post_query, rtol=rtol, atol=atol)
        states_true[post_mask] = post_sol[1:]

    return {
        "states_true": states_true,
        "ric_direction": dir_code,
        "delta_v_km_s": dv_mag,
        "delta_v_ric_km_s": dv_ric,
        "delta_v_teme_km_s": dv_teme,
        "injection_state_pre_teme": x_inj_pre,
        "injection_state_post_teme": x_inj_post,
    }


def chi2_nis_threshold(dof: int = 3, false_alarm_prob: float = 0.01) -> float:
    """Return the chi-square NIS threshold for measurement DOF and false-alarm probability alpha."""
    if int(dof) < 1:
        raise ValueError("dof must be >= 1")
    alpha = float(false_alarm_prob)
    if not (0.0 < alpha < 1.0):
        raise ValueError("false_alarm_prob must lie strictly in (0, 1)")
    return float(chi2.ppf(1.0 - alpha, df=int(dof)))


def wilson_confidence_interval(successes: int, total: int, z: float = 1.959963984540054) -> tuple[float, float]:
    """Compute binomial proportion 95% Wilson score confidence interval (lo, hi)."""
    if int(total) <= 0:
        return (0.0, 1.0)
    n = float(total)
    p = float(successes) / n
    denom = 1.0 + (z * z) / n
    center = (p + (z * z) / (2.0 * n)) / denom
    half = z * math.sqrt((p * (1.0 - p)) / n + (z * z) / (4.0 * n * n)) / denom
    return (max(0.0, center - half), min(1.0, center + half))


def compute_max_persistent_nis(nis_values: np.ndarray | list[float], consecutive_required: int = 3) -> float:
    """Window-level persistent statistic: max over sliding windows of min(NIS[k : k + m])."""
    arr = np.asarray(nis_values, dtype=np.float64)
    m = int(consecutive_required)
    if len(arr) < m:
        return 0.0
    # Exact sliding-window minimum across m consecutive epochs
    window_mins = [float(np.min(arr[k : k + m])) for k in range(len(arr) - m + 1)]
    return float(max(window_mins))


def detect_residual_anomaly(
    timestamps_utc: list[datetime],
    offset_seconds: np.ndarray | list[float],
    predicted_states: np.ndarray,
    covariances_teme: np.ndarray,
    measurements_teme: np.ndarray,
    meas_cov_teme: np.ndarray,
    truth_states: np.ndarray | None = None,
    false_alarm_prob: float = 0.01,
    consecutive_required: int = 3,
    injection_offset_seconds: float | None = None,
    nis_threshold: float | None = None,
    threshold_mode: str | None = None,
) -> dict[str, Any]:
    """Run NIS residual screening with consecutive exceedance persistence."""
    if int(consecutive_required) < 2:
        raise ValueError("consecutive_required must be >= 2 to prevent single-crossing classification")

    n = len(timestamps_utc)
    if nis_threshold is None:
        threshold = chi2_nis_threshold(dof=3, false_alarm_prob=false_alarm_prob)
        mode = threshold_mode or "SINGLE_EPOCH_CHI2"
    else:
        threshold = float(nis_threshold)
        if threshold <= 0.0:
            raise ValueError("nis_threshold must be > 0")
        mode = threshold_mode or "WINDOW_CALIBRATED_MONTE_CARLO"
    r_meas = np.asarray(meas_cov_teme, dtype=np.float64)
    if r_meas.shape != (3, 3):
        raise ValueError("meas_cov_teme must have shape (3, 3)")

    series: list[dict[str, Any]] = []
    consec = 0
    max_consec = 0
    exceedance_count = 0
    pre_inj_exceedances = 0
    first_exceedance_offset: float | None = None
    detect_idx: int | None = None

    for k in range(n):
        x_pred = np.asarray(predicted_states[k], dtype=np.float64)
        p_pred = np.asarray(covariances_teme[k], dtype=np.float64)
        z_meas = np.asarray(measurements_teme[k], dtype=np.float64)

        z_pred = x_pred[:3]
        nu_teme = z_meas - z_pred
        q_t2r = teme_to_ric_matrix(x_pred[:3], x_pred[3:])
        nu_ric = q_t2r @ nu_teme

        s_mat = 0.5 * (p_pred[:3, :3] + p_pred[:3, :3].T) + 0.5 * (r_meas + r_meas.T)
        nis = float(nu_teme.T @ np.linalg.solve(s_mat, nu_teme))
        s_ric = q_t2r @ s_mat @ q_t2r.T
        sigmas_ric = [math.sqrt(max(0.0, float(s_ric[i, i]))) for i in range(3)]

        exceeds = bool(nis > threshold)
        if exceeds:
            exceedance_count += 1
            consec += 1
            if first_exceedance_offset is None:
                first_exceedance_offset = float(offset_seconds[k])
            if injection_offset_seconds is not None and float(offset_seconds[k]) < float(injection_offset_seconds) - 1e-9:
                pre_inj_exceedances += 1
            if consec >= int(consecutive_required) and detect_idx is None:
                detect_idx = k
        else:
            consec = 0

        max_consec = max(max_consec, consec)
        det_dev = (
            float(np.linalg.norm(truth_states[k, :3] - x_pred[:3]))
            if truth_states is not None
            else None
        )

        series.append({
            "step": k,
            "timestamp_utc": timestamps_utc[k].isoformat().replace("+00:00", "Z"),
            "offset_seconds": float(offset_seconds[k]),
            "predicted_pos_teme_km": [float(v) for v in z_pred],
            "measured_pos_teme_km": [float(v) for v in z_meas],
            "innovation_teme_km": [float(v) for v in nu_teme],
            "innovation_ric_km": [float(v) for v in nu_ric],
            "residual_norm_km": float(np.linalg.norm(nu_teme)),
            "deterministic_truth_offset_km": det_dev,
            "innovation_sigma_ric_km": sigmas_ric,
            "nis": nis,
            "exceeds_threshold": exceeds,
            "consecutive_exceedances": consec,
        })

    if detect_idx is not None:
        classification = "PERSISTENT_MANOEUVRE"
        detect_offset = float(offset_seconds[detect_idx])
        detect_time = series[detect_idx]["timestamp_utc"]
        latency = (
            detect_offset - float(injection_offset_seconds)
            if injection_offset_seconds is not None and detect_offset >= float(injection_offset_seconds) - 1e-9
            else None
        )
    elif exceedance_count > 0:
        classification = "ISOLATED_OUTLIER"
        detect_offset = None
        detect_time = None
        latency = None
    else:
        classification = "NO_ANOMALY"
        detect_offset = None
        detect_time = None
        latency = None

    max_persistent_nis = compute_max_persistent_nis(
        [pt["nis"] for pt in series], consecutive_required=consecutive_required
    )

    return {
        "classification": classification,
        "persistent_manoeuvre_detected": bool(detect_idx is not None),
        "measurement_dof": 3,
        "false_alarm_prob": float(false_alarm_prob),
        "nis_threshold": threshold,
        "threshold_mode": mode,
        "consecutive_required": int(consecutive_required),
        "exceedance_count": exceedance_count,
        "pre_injection_exceedance_count": pre_inj_exceedances,
        "max_consecutive_exceedances": max_consec,
        "max_persistent_nis": max_persistent_nis,
        "first_exceedance_offset_seconds": first_exceedance_offset,
        "detection_offset_seconds": detect_offset,
        "detection_time_utc": detect_time,
        "detection_latency_seconds": latency,
        "max_nis": max((pt["nis"] for pt in series), default=0.0),
        "mean_nis": float(np.mean([pt["nis"] for pt in series])) if series else 0.0,
        "time_series": series,
    }


def _sample_gaussian_from_cov(rng: np.random.Generator, cov: np.ndarray) -> np.ndarray:
    """Draw a zero-mean Gaussian sample with symmetric PSD covariance via eigendecomposition."""
    sym_cov = 0.5 * (cov + cov.T)
    eigvals, eigvecs = np.linalg.eigh(sym_cov)
    eigvals_clipped = np.maximum(eigvals, 0.0)
    z = rng.normal(0.0, 1.0, size=cov.shape[0])
    return eigvecs @ (np.sqrt(eigvals_clipped) * z)


def _prepare_nominal_baseline(
    scenario: dict[str, Any] | None = None,
    records: list[dict[str, Any]] | None = None,
    target_object: str = "object_a",
    arc_minutes: float = DEFAULT_RETASKING_ARC_MINUTES,
    step_seconds: float = 60.0,
    covariance_profile: str = "baseline",
) -> dict[str, Any]:
    """Precompute shared anchor state, P0, nominal Cowell+J2 trajectory, and propagated covariances."""
    if target_object not in ("object_a", "object_b"):
        raise ValueError("target_object must be 'object_a' or 'object_b'")
    if scenario is None:
        if records is None:
            from backend.orbital.propagator import load_catalogue
            records = load_catalogue()
        scenario = select_crossing_scenario(records, DEFAULT_SCENARIO_NORADS, DEFAULT_SCREEN_START_UTC, hours=4.0)

    rec = scenario["record_a"] if target_object == "object_a" else scenario["record_b"]
    tca_utc = datetime.fromisoformat(scenario["event"]["tca_utc"].replace("Z", "+00:00")).astimezone(timezone.utc)
    arc_seconds = float(arc_minutes) * 60.0
    t_anchor = tca_utc - timedelta(seconds=arc_seconds)

    n_steps = int(round(arc_seconds / float(step_seconds))) + 1
    offset_seconds = np.linspace(0.0, arc_seconds, n_steps, dtype=np.float64)
    timestamps_utc = [t_anchor + timedelta(seconds=float(dt)) for dt in offset_seconds]

    sat = initialize_satellite(rec)
    p_anc, v_anc, _ = propagate_satrec(sat, t_anchor)
    x0 = np.array(p_anc + v_anc, dtype=np.float64)

    age_hours = max(0.0, (t_anchor - parse_epoch(rec["EPOCH"])).total_seconds() / 3600.0)
    cov_model = SimulatedCovarianceModel(profile=covariance_profile)
    p0_teme = cov_model.build_teme_covariance(x0[:3], x0[3:], age_hours=age_hours)

    states_nom, phis = compute_stm_grid(x0, offset_seconds)
    covs_teme = np.zeros((n_steps, 6, 6), dtype=np.float64)
    for k, dt in enumerate(offset_seconds):
        phi = phis[k]
        p_prop = 0.5 * (phi @ p0_teme @ phi.T + (phi @ p0_teme @ phi.T).T)
        if dt > 0.0:
            q_ric = cov_model.build_process_noise_ric(float(dt))
            q_teme = transform_cov_ric_to_teme(q_ric, states_nom[k, :3], states_nom[k, 3:])
            p_prop = 0.5 * ((p_prop + q_teme) + (p_prop + q_teme).T)
        covs_teme[k] = p_prop

    return {
        "scenario": scenario,
        "rec": rec,
        "target_object": target_object,
        "tca_utc": tca_utc,
        "t_anchor": t_anchor,
        "arc_minutes": float(arc_minutes),
        "step_seconds": float(step_seconds),
        "offset_seconds": offset_seconds,
        "timestamps_utc": timestamps_utc,
        "x0_nom": x0,
        "p0_teme": p0_teme,
        "states_nom": states_nom,
        "covs_teme": covs_teme,
        "covariance_profile": covariance_profile,
        "age_hours": age_hours,
    }


def _execute_trial_from_baseline(
    baseline: dict[str, Any],
    injection_offset_seconds: float = 300.0,
    ric_direction: str = "I",
    delta_v_m_s: float = 0.0,
    meas_sigma_km: float = 0.15,
    false_alarm_prob: float = 0.01,
    consecutive_required: int = 3,
    seed: int = 42,
    sample_initial_error: bool = True,
    initial_state_error_teme: np.ndarray | list[float] | None = None,
    outlier_offset_seconds: float | None = None,
    outlier_ric_km: list[float] | tuple[float, float, float] | None = None,
    include_measurement_noise: bool = True,
    nis_threshold: float | None = None,
    threshold_mode: str | None = None,
) -> dict[str, Any]:
    """Run a single seeded trial from precomputed nominal baseline."""
    x0_nom = baseline["x0_nom"]
    p0_teme = baseline["p0_teme"]
    offset_seconds = baseline["offset_seconds"]
    timestamps_utc = baseline["timestamps_utc"]
    states_nom = baseline["states_nom"]
    covs_teme = baseline["covs_teme"]
    n_steps = len(offset_seconds)

    rng = np.random.default_rng(int(seed))
    if initial_state_error_teme is not None:
        dx0 = np.asarray(initial_state_error_teme, dtype=np.float64)
        if dx0.shape != (6,):
            raise ValueError("initial_state_error_teme must have shape (6,)")
        error_source = "EXPLICIT"
    elif sample_initial_error:
        dx0 = _sample_gaussian_from_cov(rng, p0_teme)
        error_source = "SAMPLED_FROM_P0"
    else:
        dx0 = np.zeros(6, dtype=np.float64)
        error_source = "ZERO_ANCHOR_ONLY"

    x0_true = x0_nom + dx0
    dv_km_s = float(delta_v_m_s) / 1000.0
    truth = simulate_truth_with_impulse(
        x0_true,
        offset_seconds,
        injection_offset_seconds=injection_offset_seconds,
        ric_direction=ric_direction,
        delta_v_km_s=dv_km_s,
    )
    states_true = truth["states_true"]

    r_meas = np.eye(3, dtype=np.float64) * (float(meas_sigma_km) ** 2)
    noise = (
        rng.normal(0.0, float(meas_sigma_km), size=(n_steps, 3))
        if include_measurement_noise
        else np.zeros((n_steps, 3), dtype=np.float64)
    )
    measurements_teme = states_true[:, :3] + noise

    applied_outlier: dict[str, Any] | None = None
    if outlier_offset_seconds is not None and outlier_ric_km is not None:
        idx = int(np.argmin(np.abs(offset_seconds - float(outlier_offset_seconds))))
        if abs(float(offset_seconds[idx]) - float(outlier_offset_seconds)) > 1e-6:
            raise ValueError("outlier_offset_seconds must match a grid epoch")
        out_ric = np.asarray(outlier_ric_km, dtype=np.float64)
        q_r2t = ric_to_teme_matrix(states_true[idx, :3], states_true[idx, 3:])
        out_teme = q_r2t @ out_ric
        measurements_teme[idx] += out_teme
        applied_outlier = {
            "step": idx,
            "offset_seconds": float(offset_seconds[idx]),
            "timestamp_utc": timestamps_utc[idx].isoformat().replace("+00:00", "Z"),
            "outlier_ric_km": [float(v) for v in out_ric],
            "outlier_teme_km": [float(v) for v in out_teme],
        }

    detection = detect_residual_anomaly(
        timestamps_utc=timestamps_utc,
        offset_seconds=offset_seconds,
        predicted_states=states_nom,
        covariances_teme=covs_teme,
        measurements_teme=measurements_teme,
        meas_cov_teme=r_meas,
        truth_states=states_true,
        false_alarm_prob=false_alarm_prob,
        consecutive_required=consecutive_required,
        injection_offset_seconds=injection_offset_seconds,
        nis_threshold=nis_threshold,
        threshold_mode=threshold_mode,
    )

    scenario = baseline["scenario"]
    rec = baseline["rec"]
    t_anchor = baseline["t_anchor"]
    t_inj_utc = (t_anchor + timedelta(seconds=float(injection_offset_seconds))).isoformat().replace("+00:00", "Z")
    final_truth_dev_km = float(np.linalg.norm(states_true[-1, :3] - states_nom[-1, :3]))
    max_det_dev_km = float(np.max(np.linalg.norm(states_true[:, :3] - states_nom[:, :3], axis=1)))
    initial_state_mahalanobis_d2 = float(dx0.T @ np.linalg.solve(0.5 * (p0_teme + p0_teme.T), dx0))

    return {
        "simulation_label": SIMULATED_LABEL,
        "operational_anomaly_detection": False,
        "disclaimer": (
            "SIMULATED tracking residuals and anomaly detection using Cowell+J2 truth, "
            "SIMULATED_BASELINE_COVARIANCE, and synthetic Gaussian/outlier noise. Not operational."
        ),
        "scenario": {
            "norad_pair": [int(scenario["record_a"]["NORAD_CAT_ID"]), int(scenario["record_b"]["NORAD_CAT_ID"])],
            "target_object": baseline["target_object"],
            "target_norad_id": int(rec["NORAD_CAT_ID"]),
            "target_object_name": str(rec["OBJECT_NAME"]),
            "t_anchor_utc": t_anchor.isoformat().replace("+00:00", "Z"),
            "tca_utc": scenario["event"]["tca_utc"],
            "arc_minutes": baseline["arc_minutes"],
            "step_seconds": baseline["step_seconds"],
            "seed": int(seed),
        },
        "dynamics_and_uncertainty": {
            "nominal_dynamics": "COWELL_J2",
            "truth_dynamics": "COWELL_J2",
            "sgp4_mismatch_used_as_signal": False,
            "integration_tolerances": {"rtol": DEFAULT_RTOL, "atol": DEFAULT_ATOL},
            "covariance_profile": baseline["covariance_profile"],
            "covariance_source": "SIMULATED_BASELINE_COVARIANCE",
            "measurement_sigma_km": float(meas_sigma_km),
            "initial_truth_error_mode": error_source,
            "initial_error_teme": [float(v) for v in dx0],
            "initial_error_pos_norm_km": float(np.linalg.norm(dx0[:3])),
            "initial_error_vel_norm_km_s": float(np.linalg.norm(dx0[3:])),
            "initial_error_mahalanobis_d2": initial_state_mahalanobis_d2,
        },
        "anomaly_injection": {
            "injection_time_utc": t_inj_utc,
            "injection_offset_seconds": float(injection_offset_seconds),
            "ric_direction": truth["ric_direction"],
            "delta_v_m_s": float(delta_v_m_s),
            "delta_v_km_s": dv_km_s,
            "delta_v_teme_km_s": [float(v) for v in truth["delta_v_teme_km_s"]],
            "isolated_outlier": applied_outlier,
        },
        "detection_summary": {
            "classification": detection["classification"],
            "persistent_manoeuvre_detected": detection["persistent_manoeuvre_detected"],
            "measurement_dof": detection["measurement_dof"],
            "false_alarm_prob": detection["false_alarm_prob"],
            "nis_threshold": detection["nis_threshold"],
            "threshold_mode": detection["threshold_mode"],
            "consecutive_required": detection["consecutive_required"],
            "exceedance_count": detection["exceedance_count"],
            "pre_injection_exceedance_count": detection["pre_injection_exceedance_count"],
            "max_consecutive_exceedances": detection["max_consecutive_exceedances"],
            "max_persistent_nis": detection["max_persistent_nis"],
            "first_exceedance_offset_seconds": detection["first_exceedance_offset_seconds"],
            "detection_offset_seconds": detection["detection_offset_seconds"],
            "detection_time_utc": detection["detection_time_utc"],
            "detection_latency_seconds": detection["detection_latency_seconds"],
            "max_nis": detection["max_nis"],
            "mean_nis": detection["mean_nis"],
            "max_deterministic_orbit_deviation_km": max_det_dev_km,
            "final_truth_position_deviation_km": final_truth_dev_km,
        },
        "time_series": detection["time_series"],
    }


def run_anomaly_detection_experiment(
    scenario: dict[str, Any] | None = None,
    records: list[dict[str, Any]] | None = None,
    target_object: str = "object_a",
    arc_minutes: float = DEFAULT_RETASKING_ARC_MINUTES,
    step_seconds: float = 60.0,
    injection_offset_seconds: float = 300.0,
    ric_direction: str = "I",
    delta_v_m_s: float = 0.0,
    covariance_profile: str = "baseline",
    meas_sigma_km: float = 0.15,
    false_alarm_prob: float = 0.01,
    consecutive_required: int = 3,
    seed: int = 42,
    sample_initial_error: bool = True,
    initial_state_error_teme: np.ndarray | list[float] | None = None,
    outlier_offset_seconds: float | None = None,
    outlier_ric_km: list[float] | tuple[float, float, float] | None = None,
    include_measurement_noise: bool = True,
    nis_threshold: float | None = None,
    threshold_mode: str | None = None,
) -> dict[str, Any]:
    """Run a complete reproducible Milestone 2A anomaly injection & residual detection experiment."""
    baseline = _prepare_nominal_baseline(
        scenario=scenario,
        records=records,
        target_object=target_object,
        arc_minutes=arc_minutes,
        step_seconds=step_seconds,
        covariance_profile=covariance_profile,
    )
    return _execute_trial_from_baseline(
        baseline=baseline,
        injection_offset_seconds=injection_offset_seconds,
        ric_direction=ric_direction,
        delta_v_m_s=delta_v_m_s,
        meas_sigma_km=meas_sigma_km,
        false_alarm_prob=false_alarm_prob,
        consecutive_required=consecutive_required,
        seed=seed,
        sample_initial_error=sample_initial_error,
        initial_state_error_teme=initial_state_error_teme,
        outlier_offset_seconds=outlier_offset_seconds,
        outlier_ric_km=outlier_ric_km,
        include_measurement_noise=include_measurement_noise,
        nis_threshold=nis_threshold,
        threshold_mode=threshold_mode,
    )


def run_nis_monte_carlo_calibration(
    scenario: dict[str, Any] | None = None,
    records: list[dict[str, Any]] | None = None,
    target_object: str = "object_a",
    n_trials: int = 200,
    base_seed: int = 1000,
    arc_minutes: float = DEFAULT_RETASKING_ARC_MINUTES,
    step_seconds: float = 60.0,
    covariance_profile: str = "baseline",
    meas_sigma_km: float = 0.15,
    false_alarm_prob: float = 0.01,
    consecutive_required: int = 3,
    nis_threshold: float | None = None,
    threshold_mode: str | None = None,
) -> dict[str, Any]:
    """Validate null-hypothesis NIS and persistent false alarms via Monte Carlo sampling dx0 ~ N(0, P0) and eta_k ~ N(0, R)."""
    baseline = _prepare_nominal_baseline(
        scenario=scenario,
        records=records,
        target_object=target_object,
        arc_minutes=arc_minutes,
        step_seconds=step_seconds,
        covariance_profile=covariance_profile,
    )

    nis_matrix = []
    trial_classifications: list[str] = []
    trial_exceedance_counts: list[int] = []
    trial_max_consec: list[int] = []
    trial_max_persistent_nis: list[float] = []
    within_trial_lag1_corrs: list[float] = []

    for idx in range(int(n_trials)):
        res = _execute_trial_from_baseline(
            baseline=baseline,
            delta_v_m_s=0.0,
            meas_sigma_km=meas_sigma_km,
            false_alarm_prob=false_alarm_prob,
            consecutive_required=consecutive_required,
            seed=int(base_seed) + idx,
            sample_initial_error=True,
            nis_threshold=nis_threshold,
            threshold_mode=threshold_mode,
        )
        nis_seq = np.array([pt["nis"] for pt in res["time_series"]], dtype=np.float64)
        nis_matrix.append(nis_seq)
        ds = res["detection_summary"]
        trial_classifications.append(ds["classification"])
        trial_exceedance_counts.append(ds["exceedance_count"])
        trial_max_consec.append(ds["max_consecutive_exceedances"])
        trial_max_persistent_nis.append(ds["max_persistent_nis"])
        if len(nis_seq) > 2 and float(np.std(nis_seq[:-1])) > 1e-12 and float(np.std(nis_seq[1:])) > 1e-12:
            within_trial_lag1_corrs.append(float(np.corrcoef(nis_seq[:-1], nis_seq[1:])[0, 1]))

    nis_arr = np.vstack(nis_matrix)  # shape (n_trials, n_steps)
    flat_nis = nis_arr.ravel()
    eff_threshold = (
        chi2_nis_threshold(dof=3, false_alarm_prob=false_alarm_prob)
        if nis_threshold is None
        else float(nis_threshold)
    )
    eff_mode = (
        (threshold_mode or "SINGLE_EPOCH_CHI2")
        if nis_threshold is None
        else (threshold_mode or "WINDOW_CALIBRATED_MONTE_CARLO")
    )

    n_total = len(flat_nis)
    emp_exceed_rate = float(np.mean(flat_nis > eff_threshold))
    any_exceed_trial_rate = float(np.mean(np.array(trial_exceedance_counts) > 0))
    persistent_fa_count = sum(1 for c in trial_classifications if c == "PERSISTENT_MANOEUVRE")
    persistent_fa_rate = float(persistent_fa_count / n_trials)
    persistent_ci = wilson_confidence_interval(persistent_fa_count, int(n_trials))
    isolated_outlier_rate = float(np.mean([c == "ISOLATED_OUTLIER" for c in trial_classifications]))

    per_step_mean = [float(v) for v in np.mean(nis_arr, axis=0)]
    q_keys = (0.10, 0.25, 0.50, 0.75, 0.90, 0.95, 0.99)
    emp_quantiles = {f"p{int(q * 100)}": float(np.quantile(flat_nis, q)) for q in q_keys}
    emp_quantiles["min"] = float(np.min(flat_nis))
    emp_quantiles["max"] = float(np.max(flat_nis))
    chi2_quantiles = {f"p{int(q * 100)}": float(chi2.ppf(q, df=3)) for q in q_keys}

    p_stat_arr = np.asarray(trial_max_persistent_nis, dtype=np.float64)
    p_stat_quantiles = {
        "p50": float(np.quantile(p_stat_arr, 0.50)),
        "p90": float(np.quantile(p_stat_arr, 0.90)),
        "p95": float(np.quantile(p_stat_arr, 0.95)),
        "p99": float(np.quantile(p_stat_arr, 0.99)),
        "max": float(np.max(p_stat_arr)),
    }

    return {
        "simulation_label": SIMULATED_LABEL,
        "operational_anomaly_detection": False,
        "target_object": target_object,
        "covariance_profile": covariance_profile,
        "measurement_dof": 3,
        "n_trials": int(n_trials),
        "steps_per_trial": int(nis_arr.shape[1]),
        "total_samples": int(n_total),
        "base_seed": int(base_seed),
        "seed_range": [int(base_seed), int(base_seed) + int(n_trials) - 1],
        "expected_false_alarm_prob": float(false_alarm_prob),
        "nis_threshold": eff_threshold,
        "threshold_mode": eff_mode,
        "consecutive_required": int(consecutive_required),
        "expected_mean_nis": 3.0,
        "empirical_mean_nis": float(np.mean(flat_nis)),
        "expected_std_nis": math.sqrt(6.0),
        "empirical_std_nis": float(np.std(flat_nis, ddof=1)),
        "empirical_quantiles": emp_quantiles,
        "theoretical_chi2_df3_quantiles": chi2_quantiles,
        "max_persistent_nis_quantiles": p_stat_quantiles,
        "per_step_mean_nis_sample": {
            "t0": per_step_mean[0],
            "mid": per_step_mean[len(per_step_mean) // 2],
            "end": per_step_mean[-1],
        },
        "empirical_single_epoch_exceedance_rate": emp_exceed_rate,
        "trials_with_any_exceedance_rate": any_exceed_trial_rate,
        "persistent_false_alarm_count": int(persistent_fa_count),
        "persistent_false_alarm_rate": persistent_fa_rate,
        "persistent_false_alarm_wilson_95ci": [round(persistent_ci[0], 6), round(persistent_ci[1], 6)],
        "isolated_outlier_null_rate": isolated_outlier_rate,
        "mean_within_trial_lag1_nis_autocorr": float(np.mean(within_trial_lag1_corrs)) if within_trial_lag1_corrs else 0.0,
        "structural_note": (
            "Marginal single-epoch NIS matches chi2(3) when dx0 ~ N(0, P0) and eta ~ N(0, R); "
            "because open-loop errors Phi(t,0)*dx0 are temporally correlated across epochs, "
            "observation-window persistent false-alarm calibration requires a window-level threshold on max_persistent_nis."
        ),
    }


def calibrate_window_nis_threshold(
    scenario: dict[str, Any] | None = None,
    records: list[dict[str, Any]] | None = None,
    target_object: str = "object_a",
    n_trials: int = 1000,
    base_seed: int = 10000,
    target_window_false_alarm_prob: float = 0.01,
    consecutive_required: int = 3,
    arc_minutes: float = DEFAULT_RETASKING_ARC_MINUTES,
    step_seconds: float = 60.0,
    covariance_profile: str = "baseline",
    meas_sigma_km: float = 0.15,
) -> dict[str, Any]:
    """Estimate a Monte Carlo threshold on max_persistent_nis targeting target_window_false_alarm_prob per arc."""
    alpha_w = float(target_window_false_alarm_prob)
    if not (0.0 < alpha_w < 1.0):
        raise ValueError("target_window_false_alarm_prob must lie strictly in (0, 1)")

    baseline = _prepare_nominal_baseline(
        scenario=scenario,
        records=records,
        target_object=target_object,
        arc_minutes=arc_minutes,
        step_seconds=step_seconds,
        covariance_profile=covariance_profile,
    )

    max_persist_list: list[float] = []
    nis_matrix = []
    within_trial_lag1_corrs: list[float] = []

    for idx in range(int(n_trials)):
        res = _execute_trial_from_baseline(
            baseline=baseline,
            delta_v_m_s=0.0,
            meas_sigma_km=meas_sigma_km,
            false_alarm_prob=alpha_w,
            consecutive_required=consecutive_required,
            seed=int(base_seed) + idx,
            sample_initial_error=True,
        )
        nis_seq = np.array([pt["nis"] for pt in res["time_series"]], dtype=np.float64)
        nis_matrix.append(nis_seq)
        max_persist_list.append(float(res["detection_summary"]["max_persistent_nis"]))
        if len(nis_seq) > 2 and float(np.std(nis_seq[:-1])) > 1e-12 and float(np.std(nis_seq[1:])) > 1e-12:
            within_trial_lag1_corrs.append(float(np.corrcoef(nis_seq[:-1], nis_seq[1:])[0, 1]))

    p_arr = np.asarray(max_persist_list, dtype=np.float64)
    calibrated_threshold = float(np.quantile(p_arr, 1.0 - alpha_w))
    cal_fa_count = int(np.sum(p_arr > calibrated_threshold))
    cal_fa_ci = wilson_confidence_interval(cal_fa_count, int(n_trials))

    nis_arr = np.vstack(nis_matrix)
    flat_nis = nis_arr.ravel()
    chi2_ref = chi2_nis_threshold(dof=3, false_alarm_prob=alpha_w)

    return {
        "simulation_label": SIMULATED_LABEL,
        "operational_anomaly_detection": False,
        "calibration_method": "MONTE_CARLO_MAX_PERSISTENT_NIS_QUANTILE",
        "target_object": target_object,
        "covariance_profile": covariance_profile,
        "n_trials": int(n_trials),
        "steps_per_trial": int(nis_arr.shape[1]),
        "base_seed": int(base_seed),
        "seed_range": [int(base_seed), int(base_seed) + int(n_trials) - 1],
        "target_window_false_alarm_prob": alpha_w,
        "consecutive_required": int(consecutive_required),
        "calibrated_nis_threshold": calibrated_threshold,
        "single_epoch_chi2_threshold": chi2_ref,
        "calibration_persistent_false_alarm_count": cal_fa_count,
        "calibration_persistent_false_alarm_rate": float(cal_fa_count / n_trials),
        "calibration_persistent_false_alarm_wilson_95ci": [round(cal_fa_ci[0], 6), round(cal_fa_ci[1], 6)],
        "calibration_single_epoch_exceedance_rate": float(np.mean(flat_nis > calibrated_threshold)),
        "calibration_chi2_ref_persistent_false_alarm_rate": float(np.mean(p_arr > chi2_ref)),
        "empirical_mean_nis": float(np.mean(flat_nis)),
        "empirical_std_nis": float(np.std(flat_nis, ddof=1)),
        "mean_within_trial_lag1_nis_autocorr": float(np.mean(within_trial_lag1_corrs)) if within_trial_lag1_corrs else 0.0,
        "max_persistent_nis_quantiles": {
            "p50": float(np.quantile(p_arr, 0.50)),
            "p90": float(np.quantile(p_arr, 0.90)),
            "p95": float(np.quantile(p_arr, 0.95)),
            "p98": float(np.quantile(p_arr, 0.98)),
            "p99": float(np.quantile(p_arr, 0.99)),
            "max": float(np.max(p_arr)),
        },
    }


def run_calibrated_sensitivity_sweep(
    scenario: dict[str, Any] | None = None,
    records: list[dict[str, Any]] | None = None,
    target_object: str = "object_a",
    directions: tuple[str, ...] = ("R", "I", "C"),
    magnitudes_m_s: tuple[float, ...] = (0.0, 0.5, 1.0, 2.0, 5.0, 10.0, 15.0),
    n_trials: int = 50,
    base_seed: int = 2000,
    injection_offset_seconds: float = 300.0,
    arc_minutes: float = DEFAULT_RETASKING_ARC_MINUTES,
    step_seconds: float = 60.0,
    covariance_profile: str = "baseline",
    meas_sigma_km: float = 0.15,
    false_alarm_prob: float = 0.01,
    consecutive_required: int = 3,
    nis_threshold: float | None = None,
    threshold_mode: str | None = None,
) -> list[dict[str, Any]]:
    """Evaluate calibrated detection probability, Wilson CIs, latency distribution, and false alarms across impulses."""
    baseline = _prepare_nominal_baseline(
        scenario=scenario,
        records=records,
        target_object=target_object,
        arc_minutes=arc_minutes,
        step_seconds=step_seconds,
        covariance_profile=covariance_profile,
    )

    eff_threshold = (
        chi2_nis_threshold(dof=3, false_alarm_prob=false_alarm_prob)
        if nis_threshold is None
        else float(nis_threshold)
    )

    rows: list[dict[str, Any]] = []
    for direction in directions:
        for mag in magnitudes_m_s:
            detected_any = 0
            detected_post_inj = 0
            pre_inj_exceed_trials = 0
            latencies: list[float] = []
            max_nis_list: list[float] = []
            dev_list: list[float] = []

            for idx in range(int(n_trials)):
                res = _execute_trial_from_baseline(
                    baseline=baseline,
                    injection_offset_seconds=injection_offset_seconds,
                    ric_direction=direction,
                    delta_v_m_s=mag,
                    meas_sigma_km=meas_sigma_km,
                    false_alarm_prob=false_alarm_prob,
                    consecutive_required=consecutive_required,
                    seed=int(base_seed) + idx,
                    sample_initial_error=True,
                    nis_threshold=nis_threshold,
                    threshold_mode=threshold_mode,
                )
                ds = res["detection_summary"]
                max_nis_list.append(ds["max_nis"])
                dev_list.append(ds["final_truth_position_deviation_km"])
                if ds["pre_injection_exceedance_count"] > 0:
                    pre_inj_exceed_trials += 1
                if ds["persistent_manoeuvre_detected"]:
                    detected_any += 1
                    if ds["detection_latency_seconds"] is not None:
                        detected_post_inj += 1
                        latencies.append(float(ds["detection_latency_seconds"]))

            det_ci = wilson_confidence_interval(detected_post_inj, int(n_trials))
            lat_stats = (
                {
                    "count": len(latencies),
                    "mean_s": float(np.mean(latencies)),
                    "median_s": float(np.median(latencies)),
                    "min_s": float(np.min(latencies)),
                    "max_s": float(np.max(latencies)),
                }
                if latencies
                else {"count": 0, "mean_s": None, "median_s": None, "min_s": None, "max_s": None}
            )
            rows.append({
                "ric_direction": direction,
                "delta_v_m_s": float(mag),
                "n_trials": int(n_trials),
                "nis_threshold": eff_threshold,
                "detection_count": int(detected_any),
                "detection_probability": float(detected_any / n_trials),
                "post_injection_detection_count": int(detected_post_inj),
                "post_injection_detection_probability": float(detected_post_inj / n_trials),
                "post_injection_detection_wilson_95ci": [round(det_ci[0], 6), round(det_ci[1], 6)],
                "missed_detection_rate": float(1.0 - (detected_post_inj / n_trials)),
                "pre_injection_exceedance_trial_rate": float(pre_inj_exceed_trials / n_trials),
                "latency_stats": lat_stats,
                "mean_max_nis": float(np.mean(max_nis_list)),
                "median_max_nis": float(np.median(max_nis_list)),
                "mean_final_truth_dev_km": float(np.mean(dev_list)),
            })
    return rows


def run_impulse_magnitude_sweep(
    scenario: dict[str, Any] | None = None,
    records: list[dict[str, Any]] | None = None,
    target_object: str = "object_a",
    directions: tuple[str, ...] = ("R", "I", "C"),
    magnitudes_m_s: tuple[float, ...] = (0.0, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0),
    injection_offset_seconds: float = 300.0,
    covariance_profile: str = "baseline",
    seed: int = 42,
) -> list[dict[str, Any]]:
    """Evaluate Milestone 2A detection behavior across RIC directions and impulse magnitudes."""
    if scenario is None:
        if records is None:
            from backend.orbital.propagator import load_catalogue
            records = load_catalogue()
        scenario = select_crossing_scenario(records, DEFAULT_SCENARIO_NORADS, DEFAULT_SCREEN_START_UTC, hours=4.0)

    rows: list[dict[str, Any]] = []
    for direction in directions:
        for mag in magnitudes_m_s:
            res = run_anomaly_detection_experiment(
                scenario=scenario,
                target_object=target_object,
                injection_offset_seconds=injection_offset_seconds,
                ric_direction=direction,
                delta_v_m_s=mag,
                covariance_profile=covariance_profile,
                seed=seed,
            )
            ds = res["detection_summary"]
            rows.append({
                "ric_direction": direction,
                "delta_v_m_s": float(mag),
                "classification": ds["classification"],
                "persistent_detected": ds["persistent_manoeuvre_detected"],
                "max_nis": ds["max_nis"],
                "nis_threshold": ds["nis_threshold"],
                "exceedance_count": ds["exceedance_count"],
                "max_consecutive": ds["max_consecutive_exceedances"],
                "detection_latency_seconds": ds["detection_latency_seconds"],
                "final_truth_position_deviation_km": ds["final_truth_position_deviation_km"],
            })
    return rows


# =============================================================================
# PHASE 3: GLR / CUSUM STATISTICAL ANOMALY DETECTION & EVIDENCE FUSION
# =============================================================================

ANOMALY_CLASSIFICATIONS = (
    "NORMAL",
    "ISOLATED_OUTLIER",
    "PERSISTENT_RESIDUAL_CHANGE",
    "SENSOR_ANOMALY",
    "ORBITAL_ANOMALY_CANDIDATE",
    "INSUFFICIENT_EVIDENCE",
)
ANOMALY_SEVERITIES = ("NONE", "LOW", "MEDIUM", "HIGH")
ANOMALY_DETECTOR_NAMES = ("cusum", "glr", "nis")


def _strict_pos_float(val: Any, name: str) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float, np.integer, np.floating)):
        raise ValueError(f"Invalid {name}: expected finite float > 0")
    out = float(val)
    if not math.isfinite(out) or out <= 0.0:
        raise ValueError(f"Invalid {name}: must be finite and > 0")
    return out


def _strict_pos_int(val: Any, name: str, *, min_value: int = 1) -> int:
    if isinstance(val, bool) or not isinstance(val, (int, np.integer)):
        raise ValueError(f"Invalid {name}: expected integer >= {min_value}")
    out = int(val)
    if out < min_value:
        raise ValueError(f"Invalid {name}: must be >= {min_value}")
    return out


def _parse_iso_utc(raw: Any) -> datetime:
    if isinstance(raw, datetime):
        return raw.astimezone(timezone.utc) if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    if isinstance(raw, str) and raw.strip():
        s = raw.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    raise ValueError(f"Invalid UTC timestamp: {raw!r}")


@dataclass(frozen=True)
class AnomalyDetectorConfig:
    """Validated statistical configuration for CUSUM, GLR, and evidence aggregation."""

    cusum_k: float = 0.5
    cusum_h: float = 4.5
    cusum_scale_k: float = 0.35
    cusum_scale_h: float = 5.0
    cusum_huber_clip: float = 2.6
    glr_window_size: int = 24
    glr_min_post_change: int = 2
    glr_threshold: float = 11.5
    min_baseline_samples: int = 3
    nis_outlier_alpha: float = 0.001
    persistent_min_count: int = 3
    recovery_clean_epochs: int = 4
    sensor_corroboration_window_seconds: float = 600.0
    sensor_baselines: dict[str, float] = field(
        default_factory=lambda: {"optical": 1.0, "radar": 1.0, "lidar": 1.0}
    )
    enabled_detectors: tuple[str, ...] = ("cusum", "glr", "nis")

    def __post_init__(self) -> None:
        _strict_pos_float(self.cusum_k, "cusum_k")
        _strict_pos_float(self.cusum_h, "cusum_h")
        _strict_pos_float(self.cusum_scale_k, "cusum_scale_k")
        _strict_pos_float(self.cusum_scale_h, "cusum_scale_h")
        _strict_pos_float(self.cusum_huber_clip, "cusum_huber_clip")
        w = _strict_pos_int(self.glr_window_size, "glr_window_size", min_value=4)
        p = _strict_pos_int(self.glr_min_post_change, "glr_min_post_change", min_value=2)
        b = _strict_pos_int(self.min_baseline_samples, "min_baseline_samples", min_value=1)
        _strict_pos_int(self.persistent_min_count, "persistent_min_count", min_value=2)
        _strict_pos_int(self.recovery_clean_epochs, "recovery_clean_epochs", min_value=1)
        if p >= w:
            raise ValueError("glr_min_post_change must be strictly < glr_window_size")
        if b + p > w:
            raise ValueError("min_baseline_samples + glr_min_post_change must not exceed glr_window_size")
        _strict_pos_float(self.glr_threshold, "glr_threshold")
        alpha = _strict_pos_float(self.nis_outlier_alpha, "nis_outlier_alpha")
        if alpha >= 1.0:
            raise ValueError("nis_outlier_alpha must lie strictly in (0, 1)")
        _strict_pos_float(self.sensor_corroboration_window_seconds, "sensor_corroboration_window_seconds")
        if not isinstance(self.sensor_baselines, Mapping):
            raise ValueError("sensor_baselines must be a mapping")
        clean_sb = {}
        for sk, sv in self.sensor_baselines.items():
            clean_sb[str(sk).strip().lower()] = _strict_pos_float(sv, f"sensor_baselines[{sk!r}]")
        object.__setattr__(self, "sensor_baselines", clean_sb)
        if not self.enabled_detectors:
            raise ValueError("enabled_detectors must be non-empty")
        for d in self.enabled_detectors:
            if d not in ANOMALY_DETECTOR_NAMES:
                raise ValueError(f"Unknown detector {d!r}; expected one of {ANOMALY_DETECTOR_NAMES}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "cusum_k": float(self.cusum_k),
            "cusum_h": float(self.cusum_h),
            "cusum_scale_k": float(self.cusum_scale_k),
            "cusum_scale_h": float(self.cusum_scale_h),
            "cusum_huber_clip": float(self.cusum_huber_clip),
            "glr_window_size": int(self.glr_window_size),
            "glr_min_post_change": int(self.glr_min_post_change),
            "glr_threshold": float(self.glr_threshold),
            "min_baseline_samples": int(self.min_baseline_samples),
            "nis_outlier_alpha": float(self.nis_outlier_alpha),
            "persistent_min_count": int(self.persistent_min_count),
            "recovery_clean_epochs": int(self.recovery_clean_epochs),
            "sensor_corroboration_window_seconds": float(self.sensor_corroboration_window_seconds),
            "sensor_baselines": dict(self.sensor_baselines),
            "enabled_detectors": list(self.enabled_detectors),
        }


def standardize_innovation_residual(
    residual: Sequence[float] | np.ndarray,
    innovation_covariance: Sequence[Sequence[float]] | np.ndarray,
    *,
    angle_indices: tuple[int, ...] = (),
    sensor_baseline_scale: float = 1.0,
) -> dict[str, Any]:
    """Validate, angle-wrap, symmetrize, Cholesky-whiten, and normalize an innovation vector."""
    nu = np.asarray(residual, dtype=np.float64).copy()
    if nu.ndim != 1 or len(nu) == 0 or not np.all(np.isfinite(nu)):
        raise ValueError("Residual vector must be non-empty 1D with finite entries")
    dof = int(len(nu))
    for aidx in angle_indices:
        if 0 <= int(aidx) < dof:
            nu[int(aidx)] = wrap_angle_rad(float(nu[int(aidx)]))

    s_raw = np.asarray(innovation_covariance, dtype=np.float64)
    if s_raw.shape != (dof, dof) or not np.all(np.isfinite(s_raw)):
        raise ValueError(f"Innovation covariance must have finite shape ({dof}, {dof})")
    s_sym = 0.5 * (s_raw + s_raw.T)

    baseline_scale = _strict_pos_float(sensor_baseline_scale, "sensor_baseline_scale")
    try:
        l_chol = np.linalg.cholesky(s_sym)
    except np.linalg.LinAlgError as exc:
        raise ValueError(f"Singular or non-positive-definite innovation covariance S: {exc}") from exc

    whitened_raw = np.linalg.solve(l_chol, nu)
    whitened = whitened_raw / math.sqrt(baseline_scale)
    if not np.all(np.isfinite(whitened)):
        raise ValueError("Non-finite whitened residual encountered")

    nis_raw = float(whitened_raw.T @ whitened_raw)
    nis_scaled = float(whitened.T @ whitened)
    norm_nis = float(nis_scaled / dof)

    # Wilson-Hilferty cube-root normalizer maps chi^2_m / m -> ~ N(0, 1) across mixed DOFs
    denom_wh = math.sqrt(2.0 / (9.0 * dof))
    wh_z = float((max(0.0, norm_nis) ** (1.0 / 3.0) - (1.0 - 2.0 / (9.0 * dof))) / denom_wh)
    mean_signed_z = float(np.sum(whitened) / math.sqrt(dof))
    idx_max = int(np.argmax(np.abs(whitened)))
    dominant_signed_z = float(whitened[idx_max])

    return {
        "residual_wrapped": nu,
        "s_mat": s_sym,
        "whitened": whitened,
        "nis_raw": nis_raw,
        "nis": nis_scaled,
        "measurement_dof": dof,
        "normalized_nis": norm_nis,
        "wilson_hilferty_z": wh_z,
        "mean_signed_z": mean_signed_z,
        "dominant_signed_z": dominant_signed_z,
        "max_abs_z": float(np.max(np.abs(whitened))),
        "sensor_baseline_scale": baseline_scale,
    }


@dataclass
class SensorCUSUMState:
    """Per-track, per-sensor two-sided vector CUSUM state (bounds single isolated spikes)."""

    sensor_id: str
    dof: int
    s_pos: np.ndarray
    s_neg: np.ndarray
    step_count: int = 0
    consecutive_exceeded: int = 0
    consecutive_clean: int = 0
    trigger_timestamp_utc: str | None = None
    last_reset_timestamp_utc: str | None = None


def evaluate_glr_changepoint(
    window_steps: Sequence[Mapping[str, Any]],
    *,
    sensor_id: str,
    config: AnomalyDetectorConfig,
) -> dict[str, Any]:
    """Generalized Likelihood Ratio (GLR) change-point evaluation over a sliding window.

    Hypotheses:
    - H0: u_i ~ N(0, I_{m_i}) (zero-mean whitened baseline innovations).
    - H1_var(tau): post-change scale inflation s^2 > 1 on mixed-dimension track stream.
    - H1_wh(tau): post-change shifted scale mean mu_w > 0 on Wilson-Hilferty stream w_i ~ N(0, 1).
    - H1_mean(tau): post-change shifted mean mu_1 != 0 on same-sensor whitened vectors u_i in R^m.
    """
    n = len(window_steps)
    min_pre = int(config.min_baseline_samples)
    min_post = int(config.glr_min_post_change)

    if n < min_pre + min_post:
        return {
            "sufficient_samples": False,
            "window_length": n,
            "triggered": False,
            "glr_stat": 0.0,
            "glr_var_stat": 0.0,
            "glr_wh_stat": 0.0,
            "glr_mean_stat": 0.0,
            "glr_threshold": float(config.glr_threshold),
            "changepoint_step": None,
            "changepoint_timestamp_utc": None,
            "estimated_variance_ratio": 1.0,
            "estimated_mean_shift_sigma": 0.0,
            "pre_change_mean_norm_nis": float(np.mean([s["normalized_nis"] for s in window_steps])) if n else 0.0,
            "post_change_mean_norm_nis": 0.0,
            "reason": f"Insufficient samples ({n} < {min_pre + min_post})",
        }

    # Pre-filtering sensor subsequence of identical dimensionality for shifted-mean GLR
    same_sensor_steps = [s for s in window_steps if s.get("sensor_id") == sensor_id]

    best_stat = -1.0
    best_tau_idx = min_pre
    best_var_stat = 0.0
    best_wh_stat = 0.0
    best_var_ratio = 1.0

    min_post_elevated = max(2, int(config.persistent_min_count))
    for tau in range(min_pre, n - min_post + 1):
        post = window_steps[tau:]
        # Require persistent_min_count elevated samples AND trimmed post-change mean >= 1.8 so 1-2 extreme outliers cannot trigger persistent GLR
        nnis_vals = [float(p["normalized_nis"]) for p in post]
        elevated_in_post = sum(1 for v in nnis_vals if v >= 2.0)
        if elevated_in_post < min_post_elevated:
            continue
        if len(nnis_vals) >= 3:
            sorted_nnis = sorted(nnis_vals)
            # Drop top 1 (or 2 if len >= 5) extreme spikes to require sustained baseline shift rather than isolated outliers
            drop_k = 2 if len(sorted_nnis) >= 5 else 1
            trimmed_mean = float(np.mean(sorted_nnis[:-drop_k]))
            if trimmed_mean < 1.8:
                continue
        sum_nis = float(sum(float(p["nis"]) for p in post))
        total_dof = int(sum(int(p["measurement_dof"]) for p in post))
        s2_hat = max(1.0, sum_nis / max(1, total_dof))
        llr_var = max(0.0, sum_nis - total_dof - total_dof * math.log(s2_hat))

        wh_sum = float(sum(float(p["wilson_hilferty_z"]) for p in post))
        llr_wh = (max(0.0, wh_sum) ** 2) / len(post)

        cand_stat = max(llr_var, llr_wh)
        if cand_stat > best_stat:
            best_stat = cand_stat
            best_tau_idx = tau
            best_var_stat = llr_var
            best_wh_stat = llr_wh
            best_var_ratio = s2_hat

    # Same-sensor vector shifted-mean GLR
    best_mean_stat = 0.0
    best_shift_sigma = 0.0
    if len(same_sensor_steps) >= min_pre + min_post:
        n_s = len(same_sensor_steps)
        s_dof = int(same_sensor_steps[0]["measurement_dof"])
        # Offset chi^2_m difference proportionally so threshold compares cleanly on 1-DOF equivalent scale
        dof_correction = max(0.0, float(s_dof - 1))
        for tau_s in range(min_pre, n_s - min_post + 1):
            seg = same_sensor_steps[tau_s:]
            seg_nnis = [float(p["normalized_nis"]) for p in seg]
            if sum(1 for v in seg_nnis if v >= 2.0) < min_post_elevated:
                continue
            if len(seg_nnis) >= 3:
                drop_k = 2 if len(seg_nnis) >= 5 else 1
                if float(np.mean(sorted(seg_nnis)[:-drop_k])) < 1.8:
                    continue
            u_sum = np.sum([np.asarray(p["whitened"], dtype=np.float64) for p in seg], axis=0)
            mu_norm = float(np.linalg.norm(u_sum)) / len(seg)
            llr_mean_raw = float(np.dot(u_sum, u_sum)) / len(seg)
            llr_mean_adj = max(0.0, llr_mean_raw - dof_correction)
            if llr_mean_adj > best_mean_stat:
                best_mean_stat = llr_mean_adj
                best_shift_sigma = mu_norm

    overall_stat = max(best_stat, best_mean_stat, 0.0)
    pre_seg = window_steps[:best_tau_idx]
    post_seg = window_steps[best_tau_idx:]
    cp_step_rec = window_steps[best_tau_idx]
    triggered = bool(overall_stat >= float(config.glr_threshold))

    return {
        "sufficient_samples": True,
        "window_length": n,
        "triggered": triggered,
        "glr_stat": float(overall_stat),
        "glr_var_stat": float(best_var_stat),
        "glr_wh_stat": float(best_wh_stat),
        "glr_mean_stat": float(best_mean_stat),
        "glr_threshold": float(config.glr_threshold),
        "changepoint_step": int(cp_step_rec["step"]) if triggered else None,
        "changepoint_timestamp_utc": cp_step_rec["timestamp_utc"] if triggered else None,
        "estimated_variance_ratio": float(best_var_ratio),
        "estimated_mean_shift_sigma": float(best_shift_sigma),
        "pre_change_mean_norm_nis": float(np.mean([p["normalized_nis"] for p in pre_seg])) if pre_seg else 0.0,
        "post_change_mean_norm_nis": float(np.mean([p["normalized_nis"] for p in post_seg])) if post_seg else 0.0,
        "reason": "GLR change-point threshold exceeded" if triggered else "Within baseline GLR hypothesis",
    }


@dataclass
class _TrackMonitorState:
    track_id: str
    estimator_type: str
    terminated: bool = False
    sensor_cusums: dict[str, SensorCUSUMState] = field(default_factory=dict)
    track_mag_cusum: float = 0.0
    track_mag_exceed_streak: int = 0
    track_clean_streak: int = 0
    window: list[dict[str, Any]] = field(default_factory=list)
    sensor_windows: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    evidence_history: list[dict[str, Any]] = field(default_factory=list)
    active_classification: str = "NORMAL"
    active_severity: str = "NONE"
    active_explanation: str = "No anomalous residual pattern detected."
    first_anomaly_timestamp_utc: str | None = None
    last_timestamp_dt: datetime | None = None
    outage_recovery_epochs_remaining: int = 0


class TrackAnomalyMonitor:
    """Causal statistical GLR/CUSUM anomaly detector + evidence fusion per orbital track.

    Strict invariants:
    - Reuses causal EKF/UKF innovations and innovation covariances S; never receives truth.
    - Never modifies track states, covariances, or retasking scores directly.
    - Deduplicates repeated observation evidence deterministically.
    """

    def __init__(
        self,
        config: AnomalyDetectorConfig = AnomalyDetectorConfig(),
        estimator_type: str = "ekf",
    ) -> None:
        self.config = config
        self.estimator_type = str(estimator_type).lower()
        self._tracks: dict[str, _TrackMonitorState] = {}
        self._seen_keys: set[str] = set()
        self._evidence_seq: int = 0

    def reset(self, *, estimator_type: str | None = None) -> None:
        if estimator_type is not None:
            self.estimator_type = str(estimator_type).lower()
        self._tracks.clear()
        self._seen_keys.clear()
        self._evidence_seq = 0

    def reset_track_baseline(self, track_id: str, *, reason: str = "MODEL_RESET") -> None:
        tr = self._tracks.get(track_id)
        if tr is None:
            return
        tr.sensor_cusums.clear()
        tr.track_mag_cusum = 0.0
        tr.track_mag_exceed_streak = 0
        tr.track_clean_streak = 0
        tr.window.clear()
        tr.sensor_windows.clear()
        tr.active_classification = "INSUFFICIENT_EVIDENCE"
        tr.active_severity = "NONE"
        tr.active_explanation = f"Baseline reinitialized ({reason}); awaiting minimum baseline samples."

    def mark_track_terminated(self, track_id: str) -> None:
        tr = self._tracks.get(track_id)
        if tr is not None:
            tr.terminated = True

    def notify_outage_recovery(self, track_id: str) -> None:
        tr = self._tracks.get(track_id)
        if tr is not None:
            # Allow 2 stabilization steps on post-outage reconnection without wiping prior window unless diverging
            tr.outage_recovery_epochs_remaining = 2

    def _compute_dedup_key(
        self,
        track_id: str,
        sensor_id: str,
        timestamp_utc: str,
        observation_id: str | None,
        nu_bytes: bytes,
    ) -> str:
        raw = f"{track_id}|{sensor_id}|{timestamp_utc}|{observation_id or ''}".encode("utf-8") + nu_bytes
        return hashlib.sha256(raw).hexdigest()[:20]

    def process_observation_evidence(
        self,
        *,
        track_id: str,
        timestamp_utc: str | datetime,
        sensor_id: str,
        sensor_type: str,
        estimator_type: str | None = None,
        residual: Sequence[float] | np.ndarray,
        innovation_covariance: Sequence[Sequence[float]] | np.ndarray,
        observation_id: str | None = None,
        angle_indices: tuple[int, ...] = (),
        residual_provenance: str = "PREDICTED",
        track_lifecycle_state: str = "CONFIRMED",
        accepted_update: bool = True,
        association_ambiguous: bool = False,
        outage_recovered: bool = False,
        pos_state_delta_km: float | None = None,
        vel_state_delta_km_s: float | None = None,
    ) -> dict[str, Any]:
        """Process one causal track innovation through CUSUM, GLR, NIS, and fusion."""
        ts_dt = _parse_iso_utc(timestamp_utc)
        ts_iso = ts_dt.isoformat().replace("+00:00", "Z")
        est = str(estimator_type or self.estimator_type).lower()
        stype = str(sensor_type).strip().lower()
        sid = str(sensor_id).strip()
        if not sid:
            raise ValueError("sensor_id must be non-empty")

        tr = self._tracks.get(track_id)
        if tr is None:
            tr = _TrackMonitorState(track_id=track_id, estimator_type=est)
            self._tracks[track_id] = tr

        if tr.terminated or str(track_lifecycle_state).upper() == "TERMINATED":
            tr.terminated = True
            return {
                "ignored": True,
                "reason": "TRACK_TERMINATED",
                "track_id": track_id,
                "classification": tr.active_classification,
            }

        if tr.estimator_type != est:
            tr.estimator_type = est
            self.reset_track_baseline(track_id, reason=f"ESTIMATOR_SWITCH_{est.upper()}")

        if outage_recovered:
            tr.outage_recovery_epochs_remaining = max(tr.outage_recovery_epochs_remaining, 2)

        baseline_scale = float(self.config.sensor_baselines.get(stype, 1.0))
        std_res = standardize_innovation_residual(
            residual=residual,
            innovation_covariance=innovation_covariance,
            angle_indices=angle_indices,
            sensor_baseline_scale=baseline_scale,
        )

        nu_vec = std_res["residual_wrapped"]
        dedup_key = self._compute_dedup_key(track_id, sid, ts_iso, observation_id, nu_vec.tobytes())
        if dedup_key in self._seen_keys:
            return {
                "duplicate": True,
                "reason": "DUPLICATE_EVIDENCE",
                "track_id": track_id,
                "observation_id": observation_id,
                "timestamp": ts_iso,
            }
        self._seen_keys.add(dedup_key)

        self._evidence_seq += 1
        evidence_id = f"ANOM-{self._evidence_seq:05d}"
        step_idx = len(tr.evidence_history)
        dof = std_res["measurement_dof"]
        nis = std_res["nis"]
        norm_nis = std_res["normalized_nis"]
        wh_z = std_res["wilson_hilferty_z"]
        whitened = std_res["whitened"]

        # 1. Single-epoch NIS chi-square check
        chi2_thr = float(chi2.ppf(1.0 - float(self.config.nis_outlier_alpha), df=dof))
        nis_exceeded = bool(nis > chi2_thr)

        # Transient initial settling guard: if very early epochs have large initial error that decays cleanly
        is_early_transient = False
        if step_idx < int(self.config.min_baseline_samples):
            if step_idx > 0 and norm_nis < 0.75 * tr.window[-1]["normalized_nis"] and not accepted_update:
                is_early_transient = True
            elif step_idx == 0 and norm_nis > 2.0:
                is_early_transient = True

        # 2. Two-sided CUSUM (per-sensor vector directional + track-wide Wilson-Hilferty magnitude)
        scusum = tr.sensor_cusums.get(sid)
        if scusum is None or scusum.dof != dof:
            scusum = SensorCUSUMState(
                sensor_id=sid,
                dof=dof,
                s_pos=np.zeros(dof, dtype=np.float64),
                s_neg=np.zeros(dof, dtype=np.float64),
            )
            tr.sensor_cusums[sid] = scusum

        clip = float(self.config.cusum_huber_clip)
        u_huber = np.clip(whitened, -clip, clip)
        w_huber = float(np.clip(wh_z, -clip, clip))
        if tr.outage_recovery_epochs_remaining > 0:
            # Temper immediate post-outage single-step spike propagation into persistent CUSUM
            u_huber = np.clip(u_huber, -1.5, 1.5)
            w_huber = float(np.clip(w_huber, -1.5, 1.5))
            tr.outage_recovery_epochs_remaining -= 1

        k_dir = float(self.config.cusum_k)
        h_dir = float(self.config.cusum_h)
        scusum.s_pos = np.maximum(0.0, scusum.s_pos + u_huber - k_dir)
        scusum.s_neg = np.maximum(0.0, scusum.s_neg - u_huber - k_dir)
        scusum.step_count += 1

        pos_max = float(np.max(scusum.s_pos))
        neg_max = float(np.max(scusum.s_neg))

        tr.track_mag_cusum = max(0.0, tr.track_mag_cusum + w_huber - float(self.config.cusum_scale_k))
        mag_exceeded = bool(tr.track_mag_cusum >= float(self.config.cusum_scale_h))

        cusum_dir_triggered = bool(max(pos_max, neg_max) >= h_dir)
        if cusum_dir_triggered:
            scusum.consecutive_exceeded += 1
            if scusum.trigger_timestamp_utc is None:
                scusum.trigger_timestamp_utc = ts_iso
        else:
            scusum.consecutive_exceeded = 0

        if mag_exceeded:
            tr.track_mag_exceed_streak += 1
        else:
            tr.track_mag_exceed_streak = 0

        # Recovery reset when residuals return nominal across recovery_clean_epochs
        is_clean_epoch = bool(not nis_exceeded and norm_nis <= 2.0 and std_res["max_abs_z"] <= 2.0)
        recovery_reset = False
        if is_clean_epoch:
            scusum.consecutive_clean += 1
            tr.track_clean_streak += 1
            if scusum.consecutive_clean >= int(self.config.recovery_clean_epochs):
                scusum.s_pos.fill(0.0)
                scusum.s_neg.fill(0.0)
                scusum.trigger_timestamp_utc = None
                scusum.last_reset_timestamp_utc = ts_iso
                recovery_reset = True
            if tr.track_clean_streak >= int(self.config.recovery_clean_epochs):
                tr.track_mag_cusum = 0.0
                recovery_reset = True
        else:
            scusum.consecutive_clean = 0
            tr.track_clean_streak = 0

        if pos_max >= h_dir and pos_max >= neg_max:
            drift_dir = "POSITIVE_DRIFT"
        elif neg_max >= h_dir and neg_max > pos_max:
            drift_dir = "NEGATIVE_DRIFT"
        elif mag_exceeded:
            drift_dir = "MAGNITUDE_INCREASE"
        else:
            drift_dir = "NONE"

        cusum_triggered = bool((cusum_dir_triggered or mag_exceeded) and not is_early_transient)
        cusum_result = {
            "enabled": "cusum" in self.config.enabled_detectors,
            "triggered": cusum_triggered and ("cusum" in self.config.enabled_detectors),
            "cusum_pos": round(pos_max, 5),
            "cusum_neg": round(neg_max, 5),
            "cusum_mag": round(float(tr.track_mag_cusum), 5),
            "threshold_dir": h_dir,
            "threshold_mag": float(self.config.cusum_scale_h),
            "drift_direction": drift_dir,
            "consecutive_exceeded": int(max(scusum.consecutive_exceeded, tr.track_mag_exceed_streak)),
            "trigger_timestamp_utc": scusum.trigger_timestamp_utc,
            "recovery_reset_applied": recovery_reset,
        }

        # 3. Append non-early-transient residual to sliding GLR window
        # Clip extreme 1-epoch outlier spike before pushing to GLR window so 1 bad packet doesn't permanently poison the baseline window
        step_entry = {
            "step": step_idx,
            "timestamp_utc": ts_iso,
            "timestamp_dt": ts_dt,
            "sensor_id": sid,
            "sensor_type": stype,
            "measurement_dof": dof,
            "nis": nis,
            "normalized_nis": norm_nis,
            "wilson_hilferty_z": wh_z,
            "whitened": whitened,
            "accepted_update": bool(accepted_update),
            "cusum_triggered": bool(cusum_triggered),
            "nis_exceeded": bool(nis_exceeded),
        }
        tr.window.append(step_entry)
        if len(tr.window) > int(self.config.glr_window_size):
            tr.window = tr.window[-int(self.config.glr_window_size) :]

        tr.sensor_windows.setdefault(sid, []).append(step_entry)
        if len(tr.sensor_windows[sid]) > int(self.config.glr_window_size):
            tr.sensor_windows[sid] = tr.sensor_windows[sid][-int(self.config.glr_window_size) :]

        glr_result = evaluate_glr_changepoint(tr.window, sensor_id=sid, config=self.config)
        # Keep only one-sensor GLR check handy for cross-sensor corroboration
        sensor_glr = evaluate_glr_changepoint(tr.sensor_windows[sid], sensor_id=sid, config=self.config)

        nis_result = {
            "enabled": "nis" in self.config.enabled_detectors,
            "exceeded": nis_exceeded,
            "nis": float(nis),
            "chi2_threshold": chi2_thr,
            "normalized_nis": float(norm_nis),
            "dof": dof,
        }

        # 4. Cross-sensor corroboration vs single-sensor disagreement inspection
        win_sec = float(self.config.sensor_corroboration_window_seconds)
        concurrent_by_sensor: dict[str, list[dict[str, Any]]] = {}
        for item in tr.window:
            if abs((ts_dt - item["timestamp_dt"]).total_seconds()) <= win_sec:
                concurrent_by_sensor.setdefault(item["sensor_id"], []).append(item)

        anomalous_sensors: list[str] = []
        healthy_sensors: list[str] = []
        for s_k, s_items in sorted(concurrent_by_sensor.items()):
            recent_k = s_items[-min(4, len(s_items)) :]
            mean_nnis_k = float(np.mean([it["normalized_nis"] for it in recent_k]))
            sc_k = tr.sensor_cusums.get(s_k)
            sc_trip_k = bool(sc_k is not None and max(float(np.max(sc_k.s_pos)), float(np.max(sc_k.s_neg))) >= h_dir)
            elev_cnt_k = sum(1 for it in recent_k if it["normalized_nis"] >= 2.2 or it["nis_exceeded"])
            if sc_trip_k or (elev_cnt_k >= 2 and mean_nnis_k >= 2.5):
                anomalous_sensors.append(s_k)
            elif len(recent_k) >= 2 and mean_nnis_k <= 2.2:
                healthy_sensors.append(s_k)

        if len(anomalous_sensors) >= 2 and not healthy_sensors:
            corrob_status = "MULTI_SENSOR_CORROBORATED"
        elif len(anomalous_sensors) >= 1 and len(healthy_sensors) >= 1:
            corrob_status = "SENSOR_DISAGREEMENT"
        else:
            corrob_status = "SINGLE_SENSOR_ONLY"

        # 5. Evidence Aggregation & Maneuver-Like Event Classification
        total_samples = step_idx + 1
        has_baseline = total_samples >= int(self.config.min_baseline_samples) + 1
        cusum_active = bool(cusum_result["triggered"])
        glr_active = bool(glr_result["triggered"] and ("glr" in self.config.enabled_detectors))

        # Check sustained high recent residual density on either track window or per-sensor window
        req_persist = int(self.config.persistent_min_count)
        recent_tail = tr.window[-min(req_persist + 1, len(tr.window)) :]
        elevated_track_tail = sum(1 for p in recent_tail if p["normalized_nis"] >= 2.0 or p["nis_exceeded"])
        s_win = tr.sensor_windows.get(sid, [])
        recent_s_tail = s_win[-min(req_persist + 1, len(s_win)) :]
        elevated_sensor_tail = sum(1 for p in recent_s_tail if p["normalized_nis"] >= 2.0 or p["nis_exceeded"])
        elevated_tail = max(elevated_track_tail, elevated_sensor_tail)

        classification = "NORMAL"
        severity = "NONE"
        explanation = "Residuals consistent with calibrated baseline noise model."

        if not has_baseline and (nis_exceeded or norm_nis > 3.0):
            classification = "INSUFFICIENT_EVIDENCE"
            severity = "LOW"
            explanation = (
                f"Residual exceedance observed with only {total_samples} sample(s) "
                f"(baseline minimum={self.config.min_baseline_samples + 1}); insufficient evidence to separate initial uncertainty from anomaly."
            )
        elif association_ambiguous and nis_exceeded and not (cusum_active and glr_active and corrob_status == "MULTI_SENSOR_CORROBORATED"):
            classification = "PERSISTENT_RESIDUAL_CHANGE" if glr_active or cusum_active else "INSUFFICIENT_EVIDENCE"
            severity = "LOW"
            explanation = (
                f"Residual deviation observed concurrently with ambiguous association on {sid}; "
                "cannot exclude misassociation from true state anomaly."
            )
        elif recovery_reset and tr.active_classification != "NORMAL":
            classification = "NORMAL"
            severity = "NONE"
            explanation = f"Residuals recovered cleanly for {self.config.recovery_clean_epochs} consecutive nominal epochs."
        elif (cusum_active or glr_active or sensor_glr["triggered"]) and elevated_tail >= req_persist:
            if corrob_status == "SENSOR_DISAGREEMENT" and sid in anomalous_sensors:
                classification = "SENSOR_ANOMALY"
                severity = "MEDIUM"
                explanation = (
                    f"Persistent residual deviation localized on {sid} ({drift_dir}, sensor GLR={sensor_glr['glr_stat']:.2f}), "
                    f"while concurrent sensor(s) {healthy_sensors} remain consistent (normalised NIS <= 2.2)."
                )
            elif corrob_status == "SENSOR_DISAGREEMENT" and sid in healthy_sensors and anomalous_sensors:
                # Current sensor is healthy while another concurrent sensor shows persistent bias/degradation
                classification = "SENSOR_ANOMALY"
                severity = "MEDIUM"
                explanation = (
                    f"Current sensor {sid} agrees with nominal orbit, isolating persistent anomaly to {anomalous_sensors}."
                )
            elif (cusum_active and glr_active) and (
                corrob_status == "MULTI_SENSOR_CORROBORATED"
                or (glr_result["glr_stat"] >= 1.5 * float(self.config.glr_threshold) and len(anomalous_sensors) >= 1 and not healthy_sensors and tr.outage_recovery_epochs_remaining == 0 and (len(tr.sensor_cusums) == 1 or len(concurrent_by_sensor) == 1))
            ):
                classification = "ORBITAL_ANOMALY_CANDIDATE"
                severity = "HIGH" if (cusum_active and glr_active and glr_result["glr_stat"] >= 1.8 * float(self.config.glr_threshold)) else "MEDIUM"
                explanation = (
                    f"CUSUM ({drift_dir}) and GLR (stat={glr_result['glr_stat']:.2f}, threshold={self.config.glr_threshold:.1f}, "
                    f"changepoint={glr_result['changepoint_timestamp_utc']}) agree on sustained post-change deviation "
                    f"({corrob_status}). Candidate maneuver-like orbital change — NOT a confirmed maneuver."
                )
            elif glr_active and not cusum_active and not nis_exceeded and elevated_tail >= 2:
                # Possible sensor degradation / moderate variance inflation without directional shift
                if corrob_status == "SENSOR_DISAGREEMENT":
                    classification = "SENSOR_ANOMALY"
                    severity = "MEDIUM"
                else:
                    classification = "PERSISTENT_RESIDUAL_CHANGE"
                    severity = "MEDIUM"
                explanation = (
                    f"GLR change-point detected (stat={glr_result['glr_stat']:.2f}, var_ratio={glr_result['estimated_variance_ratio']:.2f}) "
                    f"without corroborated orbital trajectory shift ({corrob_status})."
                )
            else:
                classification = "PERSISTENT_RESIDUAL_CHANGE"
                severity = "MEDIUM" if (cusum_active and glr_active) else "LOW"
                explanation = (
                    f"Sustained residual change detected (CUSUM={cusum_active}, GLR={glr_active}, "
                    f"status={corrob_status}); awaiting multi-sensor corroboration before orbital escalation."
                )
        elif nis_exceeded:
            # Single-epoch chi^2 spike without persistent CUSUM/GLR tail support
            classification = "ISOLATED_OUTLIER"
            severity = "LOW"
            explanation = (
                f"Single-epoch NIS={nis:.2f} exceeded chi2({dof})={chi2_thr:.2f} on {sid} without persistent CUSUM/GLR support; "
                "classified as isolated outlier (track estimate protected if gated)."
            )

        # Quantify statistical evidence strength in [0, 1] (NOT a probability of maneuver)
        cusum_ratio = max(pos_max / h_dir, neg_max / h_dir, tr.track_mag_cusum / float(self.config.cusum_scale_h))
        glr_ratio = glr_result["glr_stat"] / float(self.config.glr_threshold)
        nis_ratio = nis / max(1e-9, chi2_thr)
        anomaly_score = float(round(max(cusum_ratio, glr_ratio, nis_ratio if classification == "ISOLATED_OUTLIER" else 0.5 * nis_ratio), 4))
        if classification == "NORMAL":
            confidence = float(round(max(0.5, 1.0 - 0.35 * max(cusum_ratio, glr_ratio)), 4))
        elif classification == "INSUFFICIENT_EVIDENCE":
            confidence = float(round(min(0.45, 0.15 * total_samples), 4))
        else:
            agreement_count = int(cusum_active) + int(glr_active) + int(corrob_status == "MULTI_SENSOR_CORROBORATED")
            confidence = float(round(min(0.99, 0.40 + 0.18 * agreement_count + 0.08 * min(3.0, glr_ratio)), 4))

        tr.active_classification = classification
        tr.active_severity = severity
        tr.active_explanation = explanation
        tr.last_timestamp_dt = ts_dt
        if classification in ("PERSISTENT_RESIDUAL_CHANGE", "SENSOR_ANOMALY", "ORBITAL_ANOMALY_CANDIDATE") and tr.first_anomaly_timestamp_utc is None:
            tr.first_anomaly_timestamp_utc = ts_iso
        elif classification == "NORMAL":
            tr.first_anomaly_timestamp_utc = None

        evidence_rec = {
            "evidence_id": evidence_id,
            "track_id": track_id,
            "timestamp": ts_iso,
            "sensor_id": sid,
            "sensor_type": stype,
            "observation_id": observation_id,
            "estimator_type": est,
            "residual": [round(float(v), 8) for v in nu_vec],
            "innovation_covariance": [[round(float(x), 10) for x in row] for row in std_res["s_mat"]],
            "nis": round(nis, 6),
            "measurement_dof": int(dof),
            "normalized_nis": round(norm_nis, 6),
            "residual_provenance": residual_provenance,
            "anomaly_score": anomaly_score,
            "detector_results": {
                "cusum": cusum_result,
                "glr": {k: (round(float(v), 6) if isinstance(v, float) else v) for k, v in glr_result.items()},
                "nis": nis_result,
            },
            "classification": classification,
            "severity": severity,
            "confidence": confidence,
            "explanation": explanation,
            "interpretation": {
                "confirmed_maneuver": False,
                "corroboration_status": corrob_status,
                "anomalous_sensors": anomalous_sensors,
                "healthy_sensors": healthy_sensors,
                "association_ambiguous": bool(association_ambiguous),
                "accepted_update": bool(accepted_update),
                "pos_state_delta_km": round(float(pos_state_delta_km), 6) if pos_state_delta_km is not None else None,
                "vel_state_delta_km_s": round(float(vel_state_delta_km_s), 8) if vel_state_delta_km_s is not None else None,
                "state_delta_provenance": "PREDICTED" if (pos_state_delta_km is not None or vel_state_delta_km_s is not None) else None,
                "caveat": "Statistical evidence score is NOT a calibrated probability of maneuver; SANJAYA never claims a confirmed satellite maneuver from residual evidence alone.",
            },
        }
        tr.evidence_history.append(evidence_rec)
        return evidence_rec

    def get_overview(self) -> dict[str, Any]:
        tracks_out = []
        counts = {c: 0 for c in ANOMALY_CLASSIFICATIONS}
        active_candidates = []
        for tid in sorted(self._tracks.keys()):
            tr = self._tracks[tid]
            counts[tr.active_classification] = counts.get(tr.active_classification, 0) + 1
            last_ev = tr.evidence_history[-1] if tr.evidence_history else None
            row = {
                "track_id": tid,
                "estimator_type": tr.estimator_type,
                "terminated": tr.terminated,
                "evidence_count": len(tr.evidence_history),
                "classification": tr.active_classification,
                "severity": tr.active_severity,
                "explanation": tr.active_explanation,
                "first_anomaly_timestamp_utc": tr.first_anomaly_timestamp_utc,
                "latest_timestamp_utc": last_ev["timestamp"] if last_ev else None,
                "latest_normalized_nis": last_ev["normalized_nis"] if last_ev else None,
                "latest_anomaly_score": last_ev["anomaly_score"] if last_ev else 0.0,
                "latest_confidence": last_ev["confidence"] if last_ev else None,
                "latest_detector_results": last_ev["detector_results"] if last_ev else None,
            }
            tracks_out.append(row)
            if not tr.terminated and tr.active_classification in (
                "ORBITAL_ANOMALY_CANDIDATE",
                "PERSISTENT_RESIDUAL_CHANGE",
                "SENSOR_ANOMALY",
            ):
                active_candidates.append(row)

        return {
            "simulation_label": SIMULATED_LABEL,
            "operational_observations": False,
            "truth_vectors_exposed": False,
            "confirmed_maneuver_claimed": False,
            "config": self.config.to_dict(),
            "classification_counts": counts,
            "active_candidate_count": len(active_candidates),
            "active_candidates": active_candidates,
            "tracks": tracks_out,
        }

    def get_track_history(self, track_id: str) -> dict[str, Any] | None:
        tr = self._tracks.get(track_id)
        if tr is None:
            return None
        last_ev = tr.evidence_history[-1] if tr.evidence_history else None
        return {
            "simulation_label": SIMULATED_LABEL,
            "operational_observations": False,
            "truth_vectors_exposed": False,
            "confirmed_maneuver_claimed": False,
            "track_id": track_id,
            "estimator_type": tr.estimator_type,
            "terminated": tr.terminated,
            "classification": tr.active_classification,
            "severity": tr.active_severity,
            "explanation": tr.active_explanation,
            "evidence_count": len(tr.evidence_history),
            "latest_evidence": last_ev,
            "timeline": [
                {
                    "evidence_id": ev["evidence_id"],
                    "timestamp": ev["timestamp"],
                    "sensor_id": ev["sensor_id"],
                    "sensor_type": ev["sensor_type"],
                    "measurement_dof": ev["measurement_dof"],
                    "nis": ev["nis"],
                    "normalized_nis": ev["normalized_nis"],
                    "cusum_pos": ev["detector_results"]["cusum"]["cusum_pos"],
                    "cusum_neg": ev["detector_results"]["cusum"]["cusum_neg"],
                    "cusum_mag": ev["detector_results"]["cusum"]["cusum_mag"],
                    "glr_stat": ev["detector_results"]["glr"]["glr_stat"],
                    "glr_triggered": ev["detector_results"]["glr"]["triggered"],
                    "changepoint_timestamp_utc": ev["detector_results"]["glr"]["changepoint_timestamp_utc"],
                    "residual": ev["residual"],
                    "classification": ev["classification"],
                    "severity": ev["severity"],
                    "confidence": ev["confidence"],
                    "explanation": ev["explanation"],
                }
                for ev in tr.evidence_history
            ],
            "evidence_history": list(tr.evidence_history),
        }


def run_filter_anomaly_detection(
    filter_result: Mapping[str, Any],
    *,
    track_id: str = "TRK-SINGLE",
    config: AnomalyDetectorConfig = AnomalyDetectorConfig(),
    monitor: TrackAnomalyMonitor | None = None,
) -> dict[str, Any]:
    """Feed chronological step_logs from run_multisensor_ekf or run_multisensor_ukf into TrackAnomalyMonitor.

    Zero separate residual model is invented: innovation vectors and covariance traces /
    NIS metrics are consumed directly when available in filter_result, or via full innovation
    covariances preserved on each step log.
    """
    est_type = str(filter_result.get("estimator") or "ekf").lower()
    mon = monitor if monitor is not None else TrackAnomalyMonitor(config=config, estimator_type=est_type)

    # Check both accepted updates and gated spikes in chronological order
    steps = list(filter_result.get("step_logs") or [])
    gated = list(filter_result.get("gated_observations") or [])

    combined: list[tuple[str, bool, Mapping[str, Any]]] = []
    for s in steps:
        combined.append((str(s["timestamp_utc"]), True, s))
    for g in gated:
        if "innovation" in g and "innovation_covariance" in g:
            combined.append((str(g["timestamp_utc"]), False, g))
    combined.sort(key=lambda item: (item[0], 0 if item[1] else 1))

    records: list[dict[str, Any]] = []
    for ts_str, acc, entry in combined:
        if "innovation_covariance" not in entry:
            continue
        ev = mon.process_observation_evidence(
            track_id=track_id,
            timestamp_utc=ts_str,
            sensor_id=str(entry["sensor_id"]),
            sensor_type=str(entry["sensor_type"]),
            estimator_type=est_type,
            residual=entry["innovation"],
            innovation_covariance=entry["innovation_covariance"],
            observation_id=entry.get("observation_id"),
            residual_provenance="PREDICTED",
            accepted_update=acc,
            pos_state_delta_km=entry.get("pos_state_delta_km"),
            vel_state_delta_km_s=entry.get("vel_state_delta_km_s"),
        )
        records.append(ev)

    return {
        "monitor": mon,
        "track_id": track_id,
        "estimator_type": est_type,
        "overview": mon.get_overview(),
        "track_history": mon.get_track_history(track_id),
        "evidence_records": records,
    }
