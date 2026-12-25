"""Nonlinear Scaled Unscented Kalman Filter (UKF) for 6D TEME Orbital State Estimation.

STATE & UNITS CONVENTION:
- State vector x in R^6 is inertial TEME Cartesian [rx, ry, rz, vx, vy, vz] in (km, km/s).
- Covariance P in R^{6x6} is symmetric positive semidefinite in (km^2, km^2/s, km^2/s^2).
- Sigma-point propagation reuses SANJAYA's Cowell two-body + J2 ODE integrator
  (propagate_cowell_j2) and RIC continuous white-noise acceleration ProcessNoiseConfig.
- Sensor updates reuse Optical, Radar, and LiDAR measurement functions via
  predict_sensor_measurement_and_jacobian() with circular mean/residual handling for angles.

SCIENTIFIC & PROVENANCE BOUNDARIES:
- All measurements and baseline covariances in SANJAYA UKF benchmarks are explicitly SIMULATED.
- No operational tracking or collision probability (Pc) is claimed.
- Any PSD covariance conditioning repair is explicitly recorded and reported, never hidden.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Sequence

import numpy as np
from scipy.stats import chi2

from backend.retasking.association import validate_and_sort_observations, validate_covariance_matrix
from backend.retasking.ekf import ProcessNoiseConfig, _symmetrize
from backend.retasking.lidar import wrap_angle_rad
from backend.retasking.scenario import propagate_cowell_j2
from backend.retasking.sensors import SensorConfig, predict_sensor_measurement_and_jacobian
from backend.retasking.uncertainty import cov_6x6_metrics, transform_cov_teme_to_ric

SIMULATED_LABEL = "SIMULATED"


class UKFNumericalError(RuntimeError):
    """Raised cleanly when UKF sigma generation, propagation, or update loses numerical validity."""


@dataclass(frozen=True)
class UKFConfig:
    """Wan & van der Merwe Scaled Unscented Transform hyperparameters."""

    alpha: float = 0.5
    beta: float = 2.0
    kappa: float = 0.0
    state_dim: int = 6
    min_eig_floor: float = 1e-12
    allow_psd_repair: bool = False

    def __post_init__(self) -> None:
        if isinstance(self.alpha, bool) or not math.isfinite(float(self.alpha)) or not (0.0 < float(self.alpha) <= 1.0):
            raise ValueError("UKF alpha must lie strictly in (0, 1]")
        if isinstance(self.beta, bool) or not math.isfinite(float(self.beta)) or float(self.beta) < 0.0:
            raise ValueError("UKF beta must be finite and >= 0")
        if isinstance(self.kappa, bool) or not math.isfinite(float(self.kappa)):
            raise ValueError("UKF kappa must be finite")
        n = int(self.state_dim)
        if n < 1:
            raise ValueError("state_dim must be >= 1")
        if float(n) + float(self.kappa) <= 0.0:
            raise ValueError("state_dim + kappa must be strictly positive")

    def weights_and_scaling(self, dim: int | None = None) -> tuple[np.ndarray, np.ndarray, float]:
        """Return (wm, wc, gamma) where gamma = sqrt(n + lambda) = alpha * sqrt(n + kappa)."""
        n = int(self.state_dim if dim is None else dim)
        a = float(self.alpha)
        b = float(self.beta)
        k = float(self.kappa)
        lam = (a * a) * (n + k) - n
        n_plus_lam = n + lam
        if n_plus_lam <= 0.0:
            raise ValueError(f"Invalid UKF scaling n + lambda = {n_plus_lam} <= 0")
        gamma = math.sqrt(n_plus_lam)

        wm = np.full(2 * n + 1, 0.5 / n_plus_lam, dtype=np.float64)
        wc = np.full(2 * n + 1, 0.5 / n_plus_lam, dtype=np.float64)
        wm[0] = lam / n_plus_lam
        wc[0] = wm[0] + (1.0 - a * a + b)
        return wm, wc, gamma


def circular_mean_rad(angles_rad: np.ndarray, weights: np.ndarray) -> float:
    """Weighted circular mean atan2(sum w_i sin(theta_i), sum w_i cos(theta_i)) mod 2*pi."""
    s_sum = float(np.sum(weights * np.sin(angles_rad)))
    c_sum = float(np.sum(weights * np.cos(angles_rad)))
    if abs(s_sum) < 1e-15 and abs(c_sum) < 1e-15:
        return float(angles_rad[0] % (2.0 * math.pi))
    return float(math.atan2(s_sum, c_sum) % (2.0 * math.pi))


def _ensure_psd_or_fail(
    mat: np.ndarray,
    *,
    label: str,
    allow_repair: bool = False,
    eig_floor: float = 1e-12,
    sym_tol_rel: float = 1e-6,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Verify symmetry and PSD, optionally conditioning tiny roundoff deficits with explicit reporting."""
    arr = np.asarray(mat, dtype=np.float64)
    if arr.ndim != 2 or arr.shape[0] != arr.shape[1]:
        raise UKFNumericalError(f"{label}: expected square matrix, got shape {arr.shape}")
    if not np.all(np.isfinite(arr)):
        raise UKFNumericalError(f"{label}: covariance contains NaN or Inf")

    scale = max(1.0, float(np.max(np.abs(arr))))
    sym_err = float(np.max(np.abs(arr - arr.T)))
    if sym_err > sym_tol_rel * scale:
        raise UKFNumericalError(f"{label}: asymmetry error {sym_err:.3e} exceeds tolerance")

    sym = _symmetrize(arr)
    eigvals, eigvecs = np.linalg.eigh(sym)
    min_eig = float(np.min(eigvals))
    repaired = False
    repair_note = None

    if min_eig < -float(eig_floor) * scale and not allow_repair:
        raise UKFNumericalError(f"{label}: matrix lost PSD (min_eig={min_eig:.3e}); repair disabled")

    if min_eig < 0.0:
        if min_eig < -1e-6 * scale and not allow_repair:
            raise UKFNumericalError(f"{label}: significant negative eigenvalue min_eig={min_eig:.3e}")
        if min_eig < -float(eig_floor) * scale or allow_repair:
            clipped = np.maximum(eigvals, float(eig_floor))
            sym = _symmetrize((eigvecs * clipped) @ eigvecs.T)
            repaired = True
            repair_note = f"{label}: floored min eigenvalue from {min_eig:.3e} to {float(eig_floor):.3e}"

    return sym, {
        "repaired": repaired,
        "repair_note": repair_note,
        "raw_min_eigenvalue": min_eig,
        "symmetry_error": sym_err,
    }


def generate_sigma_points(
    mean: np.ndarray | Sequence[float],
    cov: np.ndarray | Sequence[Sequence[float]],
    config: UKFConfig = UKFConfig(),
) -> tuple[np.ndarray, np.ndarray, np.ndarray, float, dict[str, Any]]:
    """Generate 2n+1 scaled sigma points from (mean, cov) with Cholesky + audited eig fallback."""
    x = np.asarray(mean, dtype=np.float64)
    if x.ndim != 1 or not np.all(np.isfinite(x)):
        raise UKFNumericalError("mean must be a 1D finite vector")
    n = len(x)
    p_in = np.asarray(cov, dtype=np.float64)
    if p_in.shape != (n, n):
        raise UKFNumericalError(f"cov must have shape ({n}, {n}), got {p_in.shape}")

    p_clean, psd_meta = _ensure_psd_or_fail(
        p_in,
        label="sigma_input_cov",
        allow_repair=config.allow_psd_repair,
        eig_floor=config.min_eig_floor,
    )

    wm, wc, gamma = config.weights_and_scaling(dim=n)
    cholesky_fallback = False
    try:
        sqrt_p = np.linalg.cholesky(p_clean)
    except np.linalg.LinAlgError:
        eigvals, eigvecs = np.linalg.eigh(p_clean)
        min_eig = float(np.min(eigvals))
        if min_eig < -1e-9 * max(1.0, float(np.max(eigvals))) and not config.allow_psd_repair:
            raise UKFNumericalError(f"Cholesky failed due to non-PSD covariance (min_eig={min_eig:.3e})")
        cholesky_fallback = True
        sqrt_p = eigvecs @ np.diag(np.sqrt(np.maximum(eigvals, config.min_eig_floor)))
        psd_meta["repaired"] = True
        psd_meta["repair_note"] = (
            (psd_meta["repair_note"] + "; " if psd_meta["repair_note"] else "")
            + f"Cholesky semi-definite eigendecomposition square root used (min_eig={min_eig:.3e})"
        )

    sigma_points = np.empty((2 * n + 1, n), dtype=np.float64)
    sigma_points[0] = x
    scaled_cols = gamma * sqrt_p
    for i in range(n):
        col = scaled_cols[:, i]
        sigma_points[i + 1] = x + col
        sigma_points[n + i + 1] = x - col

    return sigma_points, wm, wc, gamma, {
        **psd_meta,
        "cholesky_fallback": cholesky_fallback,
    }


def unscented_transform(
    transformed_points: np.ndarray,
    wm: np.ndarray,
    wc: np.ndarray,
    *,
    angle_indices: tuple[int, ...] = (),
    additive_noise_cov: np.ndarray | None = None,
    allow_psd_repair: bool = False,
    min_eig_floor: float = 1e-12,
    label: str = "unscented_cov",
) -> tuple[np.ndarray, np.ndarray, np.ndarray, dict[str, Any]]:
    """Reconstruct weighted mean (with circular angle averaging) and covariance from transformed sigma points."""
    pts = np.asarray(transformed_points, dtype=np.float64)
    if pts.ndim != 2 or not np.all(np.isfinite(pts)):
        raise UKFNumericalError(f"{label}: transformed sigma points contain non-finite values or invalid rank")
    k_pts, dim = pts.shape
    if k_pts != len(wm) or k_pts != len(wc):
        raise UKFNumericalError("Weight vector length mismatch in unscented_transform")

    mean = pts.T @ wm
    for aidx in angle_indices:
        if 0 <= int(aidx) < dim:
            mean[int(aidx)] = circular_mean_rad(pts[:, int(aidx)], wm)

    diffs = pts - mean[None, :]
    for aidx in angle_indices:
        if 0 <= int(aidx) < dim:
            diffs[:, int(aidx)] = np.array([wrap_angle_rad(float(d)) for d in diffs[:, int(aidx)]], dtype=np.float64)

    cov = np.zeros((dim, dim), dtype=np.float64)
    for i in range(k_pts):
        d = diffs[i]
        cov += float(wc[i]) * np.outer(d, d)

    if additive_noise_cov is not None:
        cov = cov + np.asarray(additive_noise_cov, dtype=np.float64)

    cov_clean, psd_meta = _ensure_psd_or_fail(
        cov,
        label=label,
        allow_repair=allow_psd_repair,
        eig_floor=min_eig_floor,
    )
    return mean, cov_clean, diffs, psd_meta


def ukf_predict(
    x_curr: np.ndarray | Sequence[float],
    p_curr: np.ndarray | Sequence[Sequence[float]],
    dt_seconds: float,
    *,
    ukf_config: UKFConfig = UKFConfig(),
    process_noise: ProcessNoiseConfig = ProcessNoiseConfig(),
    propagator_fn: Callable[[np.ndarray, float], np.ndarray] = propagate_cowell_j2,
) -> dict[str, Any]:
    """Propagate sigma points through nonlinear orbital dynamics and reconstruct (x_pred, P_pred)."""
    dt = float(dt_seconds)
    if not math.isfinite(dt) or dt < -1e-12:
        raise ValueError(f"Non-causal or invalid propagation interval dt_seconds={dt}")
    dt_pos = max(0.0, dt)

    sigma_x, wm, wc, _, gen_meta = generate_sigma_points(x_curr, p_curr, config=ukf_config)
    repairs: list[str] = []
    if gen_meta.get("repair_note"):
        repairs.append(str(gen_meta["repair_note"]))

    if dt_pos < 1e-12:
        sigma_pred = sigma_x.copy()
    else:
        sigma_pred = np.empty_like(sigma_x)
        for i in range(len(sigma_x)):
            try:
                y_i = np.asarray(propagator_fn(sigma_x[i], dt_pos), dtype=np.float64)
            except Exception as exc:
                raise UKFNumericalError(f"Sigma-point {i} orbital propagation failed at dt={dt_pos}s: {exc}") from exc
            if y_i.shape != (sigma_x.shape[1],) or not np.all(np.isfinite(y_i)):
                raise UKFNumericalError(f"Sigma-point {i} produced divergent/non-finite state at dt={dt_pos}s")
            sigma_pred[i] = y_i

    # Preliminary weighted mean to orient RIC process noise cleanly at predicted epoch
    x_pre_mean = sigma_pred.T @ wm
    q_teme = (
        process_noise.build_teme_covariance(dt_pos, x_pre_mean[:3], x_pre_mean[3:])
        if dt_pos > 0.0
        else np.zeros((6, 6), dtype=np.float64)
    )

    x_pred, p_pred, dx_pred, ut_meta = unscented_transform(
        sigma_pred,
        wm,
        wc,
        additive_noise_cov=q_teme,
        allow_psd_repair=ukf_config.allow_psd_repair,
        min_eig_floor=ukf_config.min_eig_floor,
        label="ukf_predict_cov",
    )
    if ut_meta.get("repair_note"):
        repairs.append(str(ut_meta["repair_note"]))

    return {
        "x_pred": x_pred,
        "p_pred": p_pred,
        "sigma_points_pred": sigma_pred,
        "dx_pred": dx_pred,
        "wm": wm,
        "wc": wc,
        "repairs": repairs,
        "repaired": bool(repairs),
    }


def ukf_evaluate_measurement(
    x_pred: np.ndarray,
    p_pred: np.ndarray,
    obs_record: Mapping[str, Any],
    *,
    default_configs: Mapping[str, SensorConfig] | None = None,
    ukf_config: UKFConfig = UKFConfig(),
    gate_alpha: float = 0.001,
    predict_bundle: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Project sigma points through nonlinear sensor model h(X_i, t) for UKF gating & update."""
    cfg = obs_record.get("config")
    if cfg is None and default_configs is not None:
        sid = obs_record.get("sensor_id")
        stype = obs_record.get("sensor_type")
        cfg = default_configs.get(sid) or default_configs.get(stype)
    if cfg is None:
        raise ValueError("Observation missing valid sensor configuration")

    raw_r = obs_record.get("r_cov")
    if raw_r is None:
        raise ValueError("Observation missing positive-definite measurement covariance r_cov")
    r_ok, r_cov, r_reason = validate_covariance_matrix(raw_r, cfg.measurement_dim, require_strict_pd=True)
    if not r_ok or r_cov is None:
        raise ValueError(f"Invalid measurement covariance: {r_reason}")

    ts = obs_record.get("timestamp_dt")
    if not isinstance(ts, datetime):
        raw_ts = obs_record.get("timestamp_utc")
        ts = datetime.fromisoformat(str(raw_ts).replace("Z", "+00:00")).astimezone(timezone.utc)

    repairs: list[str] = []
    if predict_bundle is not None:
        sigma_pred = np.asarray(predict_bundle["sigma_points_pred"], dtype=np.float64)
        dx_pred = np.asarray(predict_bundle["dx_pred"], dtype=np.float64)
        wm = np.asarray(predict_bundle["wm"], dtype=np.float64)
        wc = np.asarray(predict_bundle["wc"], dtype=np.float64)
    else:
        sigma_pred, wm, wc, _, gen_meta = generate_sigma_points(x_pred, p_pred, config=ukf_config)
        dx_pred = sigma_pred - np.asarray(x_pred, dtype=np.float64)[None, :]
        if gen_meta.get("repair_note"):
            repairs.append(str(gen_meta["repair_note"]))

    angle_indices = tuple(obs_record.get("angle_indices") or ())
    m_dim = cfg.measurement_dim
    sigma_y = np.empty((len(sigma_pred), m_dim), dtype=np.float64)
    center_meta: dict[str, Any] = {}

    for i in range(len(sigma_pred)):
        h_i, _, meta_i = predict_sensor_measurement_and_jacobian(sigma_pred[i], ts, cfg)
        if not np.all(np.isfinite(h_i)):
            raise UKFNumericalError(f"Non-finite measurement prediction on sigma point {i}")
        sigma_y[i] = h_i
        if i == 0:
            center_meta = meta_i

    z_hat, s_mat, dy, ut_y_meta = unscented_transform(
        sigma_y,
        wm,
        wc,
        angle_indices=angle_indices,
        additive_noise_cov=r_cov,
        allow_psd_repair=ukf_config.allow_psd_repair,
        min_eig_floor=ukf_config.min_eig_floor,
        label="ukf_innovation_cov",
    )
    if ut_y_meta.get("repair_note"):
        repairs.append(str(ut_y_meta["repair_note"]))

    p_xy = np.zeros((sigma_pred.shape[1], m_dim), dtype=np.float64)
    for i in range(len(sigma_pred)):
        p_xy += float(wc[i]) * np.outer(dx_pred[i], dy[i])

    z_meas = np.asarray(obs_record["z_meas"], dtype=np.float64)
    nu = z_meas - z_hat
    for aidx in angle_indices:
        if 0 <= int(aidx) < m_dim:
            nu[int(aidx)] = wrap_angle_rad(float(nu[int(aidx)]))

    try:
        s_inv_nu = np.linalg.solve(s_mat, nu)
    except np.linalg.LinAlgError as exc:
        raise UKFNumericalError(f"Singular UKF innovation covariance S: {exc}") from exc

    nis = float(nu.T @ s_inv_nu)
    chi2_thr = float(chi2.ppf(1.0 - float(gate_alpha), df=m_dim))
    accepted = bool(math.isfinite(nis) and nis <= chi2_thr)
    sign, logdet = np.linalg.slogdet(s_mat)
    nll = 0.5 * (m_dim * math.log(2.0 * math.pi) + float(logdet) + nis) if sign > 0 else float("inf")

    return {
        "accepted": accepted,
        "nis": nis,
        "normalized_nis": float(nis / m_dim),
        "dof": int(m_dim),
        "gate_alpha": float(gate_alpha),
        "chi2_threshold": chi2_thr,
        "negative_log_likelihood": float(nll),
        "z_hat": z_hat,
        "innovation": nu,
        "s_mat": s_mat,
        "p_xy": p_xy,
        "r_cov": r_cov,
        "geom_meta": center_meta,
        "repairs": repairs,
    }


def ukf_update(
    x_pred: np.ndarray,
    p_pred: np.ndarray,
    eval_bundle: Mapping[str, Any],
    *,
    ukf_config: UKFConfig = UKFConfig(),
) -> dict[str, Any]:
    """Perform UKF measurement correction P+ = P- - K S K^T with strict PSD audit."""
    s_mat = np.asarray(eval_bundle["s_mat"], dtype=np.float64)
    p_xy = np.asarray(eval_bundle["p_xy"], dtype=np.float64)
    nu = np.asarray(eval_bundle["innovation"], dtype=np.float64)
    p_minus = np.asarray(p_pred, dtype=np.float64)

    try:
        k_gain = np.linalg.solve(s_mat, p_xy.T).T
    except np.linalg.LinAlgError as exc:
        raise UKFNumericalError(f"Failed solving UKF Kalman gain K: {exc}") from exc

    x_post = np.asarray(x_pred, dtype=np.float64) + k_gain @ nu
    p_post_raw = p_minus - k_gain @ s_mat @ k_gain.T
    p_post, psd_meta = _ensure_psd_or_fail(
        p_post_raw,
        label="ukf_posterior_cov",
        allow_repair=ukf_config.allow_psd_repair,
        eig_floor=ukf_config.min_eig_floor,
    )
    repairs = list(eval_bundle.get("repairs") or [])
    if psd_meta.get("repair_note"):
        repairs.append(str(psd_meta["repair_note"]))

    metrics = cov_6x6_metrics(p_post)
    return {
        "x_post": x_post,
        "p_post": p_post,
        "k_gain": k_gain,
        "metrics": metrics,
        "repairs": repairs,
        "repaired": bool(repairs),
    }


def run_multisensor_ukf(
    initial_state_teme: np.ndarray | Sequence[float],
    initial_cov_teme: np.ndarray | Sequence[Sequence[float]],
    t_anchor_utc: datetime,
    t_end_utc: datetime,
    observations: list[dict[str, Any]],
    *,
    default_configs: dict[str, SensorConfig] | None = None,
    process_noise: ProcessNoiseConfig = ProcessNoiseConfig(),
    ukf_config: UKFConfig = UKFConfig(),
    sort_observations: bool = True,
    enable_chi2_gating: bool = False,
    gate_alpha: float = 0.001,
    propagator_fn: Callable[[np.ndarray, float], np.ndarray] = propagate_cowell_j2,
) -> dict[str, Any]:
    """Run sequential nonlinear UKF over heterogeneous Optical, Radar, and LiDAR observations."""
    t_wall0 = time.perf_counter()
    x_curr = np.asarray(initial_state_teme, dtype=np.float64).copy()
    if x_curr.shape != (6,) or not np.all(np.isfinite(x_curr)):
        raise ValueError("initial_state_teme must have shape (6,) with finite entries")

    p_ok, p_valid, p_reason = validate_covariance_matrix(initial_cov_teme, 6, require_strict_pd=False)
    if not p_ok or p_valid is None:
        raise ValueError(f"Invalid initial_cov_teme: {p_reason}")
    p_curr = p_valid.copy()

    t_anchor = t_anchor_utc.astimezone(timezone.utc)
    t_end = t_end_utc.astimezone(timezone.utc)
    if t_end < t_anchor:
        raise ValueError("t_end_utc must be >= t_anchor_utc")

    ordered_obs, rejected_obs = validate_and_sort_observations(
        observations=observations,
        t_anchor_utc=t_anchor,
        t_end_utc=t_end,
        default_configs=default_configs,
        allow_out_of_order_sorting=sort_observations,
    )

    t_curr = t_anchor
    seen_ids: set[str] = set()
    step_logs: list[dict[str, Any]] = []
    gated_obs: list[dict[str, Any]] = []
    failed_updates: list[dict[str, Any]] = []
    covariance_repairs: list[str] = []
    nis_series: list[float] = []
    normalized_nis_series: list[float] = []
    nis_by_sensor: dict[str, list[float]] = {}
    normalized_nis_by_sensor: dict[str, list[float]] = {}
    dof_by_sensor: dict[str, int] = {}
    updates_by_sensor: dict[str, int] = {}
    total_measurement_dof = 0

    for obs in ordered_obs:
        oid = str(obs.get("observation_id") or "")
        if oid and oid in seen_ids:
            rejected_obs.append({"observation_id": oid, "reason": "DUPLICATE_OBSERVATION"})
            continue
        if oid:
            seen_ids.add(oid)

        t_obs = obs["timestamp_dt"]
        dt = (t_obs - t_curr).total_seconds()
        try:
            pred = ukf_predict(
                x_curr,
                p_curr,
                dt,
                ukf_config=ukf_config,
                process_noise=process_noise,
                propagator_fn=propagator_fn,
            )
            covariance_repairs.extend(pred["repairs"])
        except (ValueError, UKFNumericalError) as exc:
            failed_updates.append({
                "observation_id": oid,
                "timestamp_utc": obs["timestamp_utc"],
                "stage": "predict",
                "error": str(exc),
            })
            break

        x_pred = pred["x_pred"]
        p_pred = pred["p_pred"]

        try:
            ev = ukf_evaluate_measurement(
                x_pred,
                p_pred,
                obs,
                default_configs=default_configs,
                ukf_config=ukf_config,
                gate_alpha=gate_alpha,
                predict_bundle=pred,
            )
            covariance_repairs.extend(ev["repairs"])
        except (ValueError, UKFNumericalError) as exc:
            rejected_obs.append({
                "observation_id": oid,
                "sensor_id": obs.get("sensor_id"),
                "timestamp_utc": obs["timestamp_utc"],
                "reason": f"MEASUREMENT_EVAL_ERROR: {exc}",
            })
            x_curr = x_pred
            p_curr = p_pred
            t_curr = t_obs
            continue

        if enable_chi2_gating and not ev["accepted"]:
            gated_obs.append({
                "observation_id": oid,
                "sensor_id": obs["sensor_id"],
                "sensor_type": obs["sensor_type"],
                "timestamp_utc": obs["timestamp_utc"],
                "measurement_dim": int(ev["dof"]),
                "innovation": [float(v) for v in ev["innovation"]],
                "innovation_covariance": [[float(v) for v in row] for row in ev["s_mat"]],
                "nis": float(ev["nis"]),
                "normalized_nis": float(ev["normalized_nis"]),
                "chi2_threshold": float(ev["chi2_threshold"]),
                "reason": "CHI2_GATE_REJECTED",
            })
            x_curr = x_pred
            p_curr = p_pred
            t_curr = t_obs
            continue

        try:
            upd = ukf_update(x_pred, p_pred, ev, ukf_config=ukf_config)
            covariance_repairs.extend(upd["repairs"])
        except (ValueError, UKFNumericalError) as exc:
            failed_updates.append({
                "observation_id": oid,
                "sensor_id": obs["sensor_id"],
                "timestamp_utc": obs["timestamp_utc"],
                "stage": "update",
                "error": str(exc),
            })
            x_curr = x_pred
            p_curr = p_pred
            t_curr = t_obs
            continue

        m_pred = cov_6x6_metrics(p_pred)
        m_post = upd["metrics"]
        stype = obs["sensor_type"]
        dof = int(ev["dof"])
        nis = float(ev["nis"])
        norm_nis = float(ev["normalized_nis"])

        updates_by_sensor[stype] = updates_by_sensor.get(stype, 0) + 1
        dof_by_sensor[stype] = dof_by_sensor.get(stype, 0) + dof
        total_measurement_dof += dof
        nis_by_sensor.setdefault(stype, []).append(nis)
        normalized_nis_by_sensor.setdefault(stype, []).append(norm_nis)
        nis_series.append(nis)
        normalized_nis_series.append(norm_nis)

        geom = ev["geom_meta"]
        pos_delta_km = float(np.linalg.norm(upd["x_post"][:3] - x_pred[:3]))
        vel_delta_km_s = float(np.linalg.norm(upd["x_post"][3:] - x_pred[3:]))
        step_logs.append({
            "observation_id": oid,
            "sensor_id": obs["sensor_id"],
            "sensor_type": stype,
            "estimator": "ukf",
            "frame": obs.get("frame"),
            "units": obs.get("units"),
            "simulation_label": obs.get("simulation_label", SIMULATED_LABEL),
            "timestamp_utc": obs["timestamp_utc"],
            "offset_seconds": (t_obs - t_anchor).total_seconds(),
            "measurement_dim": dof,
            "z_meas": [float(v) for v in obs["z_meas"]],
            "h_pred": [float(v) for v in ev["z_hat"]],
            "innovation": [float(v) for v in ev["innovation"]],
            "innovation_covariance": [[float(v) for v in row] for row in ev["s_mat"]],
            "nis": nis,
            "normalized_nis": norm_nis,
            "chi2_threshold": float(ev["chi2_threshold"]),
            "gated_accepted": bool(ev["accepted"]),
            "azimuth_deg": geom.get("azimuth_deg"),
            "elevation_deg": geom.get("elevation_deg"),
            "pointing_range_km": geom.get("pointing_range_km"),
            "snr_db": geom.get("snr_db"),
            "prior_pos_rss_km": m_pred["pos_rss_sigma_km"],
            "posterior_pos_rss_km": m_post["pos_rss_sigma_km"],
            "prior_vel_rss_km_s": m_pred["vel_rss_sigma_km_s"],
            "posterior_vel_rss_km_s": m_post["vel_rss_sigma_km_s"],
            "pos_state_delta_km": pos_delta_km,
            "vel_state_delta_km_s": vel_delta_km_s,
            "posterior_min_eigenvalue": m_post["min_eigenvalue"],
            "posterior_symmetry_error": m_post["symmetry_max_error"],
            "posterior_is_psd": m_post["is_psd"],
            "covariance_repaired": upd["repaired"],
        })

        x_curr = upd["x_post"]
        p_curr = upd["p_post"]
        t_curr = t_obs

    rem_dt = (t_end - t_curr).total_seconds()
    final_pred = ukf_predict(
        x_curr,
        p_curr,
        rem_dt,
        ukf_config=ukf_config,
        process_noise=process_noise,
        propagator_fn=propagator_fn,
    )
    covariance_repairs.extend(final_pred["repairs"])
    x_final = final_pred["x_pred"]
    p_final = final_pred["p_pred"]
    final_metrics_teme = cov_6x6_metrics(p_final)
    p_final_ric = transform_cov_teme_to_ric(p_final, x_final[:3], x_final[3:])
    final_metrics_ric = cov_6x6_metrics(p_final_ric)
    runtime_ms = (time.perf_counter() - t_wall0) * 1000.0

    return {
        "simulation_label": SIMULATED_LABEL,
        "estimator": "ukf",
        "ukf_params": {"alpha": ukf_config.alpha, "beta": ukf_config.beta, "kappa": ukf_config.kappa},
        "process_noise_mode": process_noise.mode,
        "updates_processed": len(step_logs),
        "updates_by_sensor": updates_by_sensor,
        "rejected_count": len(rejected_obs),
        "rejected_observations": rejected_obs,
        "gated_count": len(gated_obs),
        "gated_observations": gated_obs,
        "failed_updates_count": len(failed_updates),
        "failed_updates": failed_updates,
        "covariance_repaired": bool(covariance_repairs),
        "covariance_repairs": covariance_repairs,
        "nis_series": nis_series,
        "normalized_nis_series": normalized_nis_series,
        "mean_nis": float(np.mean(nis_series)) if nis_series else None,
        "mean_normalized_nis": float(np.mean(normalized_nis_series)) if normalized_nis_series else None,
        "expected_normalized_nis": 1.0,
        "total_measurement_dof": int(total_measurement_dof),
        "dof_by_sensor": dof_by_sensor,
        "mean_nis_by_sensor": {k: float(np.mean(v)) for k, v in nis_by_sensor.items() if v},
        "mean_normalized_nis_by_sensor": {k: float(np.mean(v)) for k, v in normalized_nis_by_sensor.items() if v},
        "runtime_ms": round(runtime_ms, 3),
        "step_logs": step_logs,
        "final_state_teme": x_final,
        "final_cov_teme": p_final,
        "final_cov_ric": p_final_ric,
        "final_metrics_teme": final_metrics_teme,
        "final_metrics_ric": final_metrics_ric,
    }
