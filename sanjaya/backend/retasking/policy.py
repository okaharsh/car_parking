"""Stage 2C: Decision-impact-based intelligent sensor retasking policy & benchmark.

IMPORTANT SCIENTIFIC DISCLAIMERS:
- All observations, covariances (SIMULATED_BASELINE_COVARIANCE), manoeuvre priors,
  entropy gains, and risk-band decisions in this module are explicitly SIMULATED.
- Screening risk categories ('PROTOTYPE_HIGH_ALERT', 'PROTOTYPE_MEDIUM_ALERT',
  'PROTOTYPE_LOW_ALERT', 'PROTOTYPE_MONITOR') are miss-distance bands, NOT collision
  probabilities (Pc). No autonomous collision avoidance is implemented.
- Expected classification entropy reduction uses full 3D relative Gaussian miss-distance
  integration (Rao-Blackwellized 2D deterministic Sobol quadrature combined with
  closed-form 1D Gaussian integration along the largest principal-variance axis),
  replacing the earlier 1D Folded-Normal approximation. Validated against independent
  high-sample 3D Monte Carlo in validate_3d_band_probabilities_vs_mc().
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import numpy as np
from scipy.special import ndtr, ndtri
from scipy.stats import qmc

from backend.orbital.propagator import load_catalogue, parse_epoch
from backend.retasking.anomaly import (
    _prepare_nominal_baseline,
    _sample_gaussian_from_cov,
    chi2_nis_threshold,
    compute_max_persistent_nis,
    compute_stm_grid,
    detect_residual_anomaly,
    simulate_truth_with_impulse,
    wilson_confidence_interval,
)
from backend.retasking.ekf import ProcessNoiseConfig, _propagate_state_and_cov
from backend.retasking.frames import ALMATY_STATION, compute_pointing_geometry
from backend.retasking.lidar import (
    SimulatedLidarConfig,
    predict_lidar_measurement_and_jacobian,
    wrap_angle_rad,
)
from backend.retasking.scenario import (
    DEFAULT_RETASKING_ARC_MINUTES,
    DEFAULT_SCENARIO_NORADS,
    DEFAULT_SCREEN_START_UTC,
    encounter_plane_projector,
    linear_closest_approach,
    require_shape,
    propagate_cowell_j2,
    select_crossing_scenario,
)
from backend.retasking.uncertainty import (
    SimulatedCovarianceModel,
    UncertaintyPropagator,
    cov_6x6_metrics,
    ric_to_teme_matrix,
)
from backend.screening.conjunction import initialize_satellite, propagate_satrec, risk_band


SIMULATED_LABEL = "SIMULATED"
RISK_THRESHOLDS_KM = (1.0, 5.0, 25.0)
RISK_CATEGORIES = (
    "PROTOTYPE_HIGH_ALERT",
    "PROTOTYPE_MEDIUM_ALERT",
    "PROTOTYPE_LOW_ALERT",
    "PROTOTYPE_MONITOR",
)
POLICIES = (
    "CATALOGUE_ONLY",
    "ROUND_ROBIN",
    "UNCERTAINTY_ONLY",
    "DECISION_IMPACT",
)
DEFAULT_PRE_RETASK_ARC_SECONDS = 1500.0
DEFAULT_PRE_RETASK_CADENCE_SECONDS = 60.0
# Empirically calibrated specifically for 0..1500s / 60s cadence (26 epochs, 3 consecutive crossings)
# via calibrate_pre_retask_nis_threshold(n_trials=1000, base_seed=50000).
DEFAULT_PRE_RETASK_WINDOW_THRESHOLD = 12.144258814567582


def _symmetrize(mat: np.ndarray) -> np.ndarray:
    return 0.5 * (mat + mat.T)


def _norm_cdf(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def folded_normal_band_probabilities(miss_mean_km: float, sigma_miss_km: float) -> np.ndarray:
    """Category probabilities [HIGH, MEDIUM, LOW, MONITOR] under 1D Folded Normal separation |s|.

    Models projected separation |s| with s ~ N(miss_mean_km, sigma_miss_km^2) over the
    thresholds (1.0, 5.0, 25.0) km. Explicitly NOT a collision probability (Pc).
    """
    d = abs(float(miss_mean_km))
    sig = max(1e-9, float(sigma_miss_km))

    def _cdf_le(thresh: float) -> float:
        return _norm_cdf((thresh - d) / sig) - _norm_cdf((-thresh - d) / sig)

    c1 = max(0.0, min(1.0, _cdf_le(1.0)))
    c5 = max(c1, min(1.0, _cdf_le(5.0)))
    c25 = max(c5, min(1.0, _cdf_le(25.0)))
    probs = np.array([c1, c5 - c1, c25 - c5, 1.0 - c25], dtype=np.float64)
    probs = np.maximum(probs, 0.0)
    total = float(np.sum(probs))
    return probs / total if total > 0.0 else np.array([0.25, 0.25, 0.25, 0.25], dtype=np.float64)


def shannon_entropy_nats(probs: np.ndarray | list[float]) -> float:
    """Discrete Shannon entropy H(p) = -sum_c p_c ln(p_c) in nats."""
    arr = np.asarray(probs, dtype=np.float64)
    mask = arr > 1e-15
    if not np.any(mask):
        return 0.0
    p_nz = arr[mask]
    return float(-np.sum(p_nz * np.log(p_nz)))


def boundary_ambiguity_b(miss_mean_km: float, sigma_miss_km: float) -> float:
    """Covariance-only boundary flip sensitivity index B(sigma) = Phi(-|d - d*| / sigma)."""
    d = float(miss_mean_km)
    sig = max(1e-9, float(sigma_miss_km))
    nearest_margin = min(abs(d - thresh) for thresh in RISK_THRESHOLDS_KM)
    return float(_norm_cdf(-nearest_margin / sig))


_SOBOL_2D_CACHE: dict[int, np.ndarray] = {}


def _get_sobol_z2(m_pow: int = 10) -> np.ndarray:
    """Return deterministic, midpoint-shifted 2D Sobol standard-normal points (2^m_pow, 2)."""
    m = int(m_pow)
    if m < 4 or m > 16:
        raise ValueError("m_pow must lie in [4, 16]")
    if m not in _SOBOL_2D_CACHE:
        u = qmc.Sobol(d=2, scramble=False).random_base2(m=m)
        n = len(u)
        # Symmetric half-step shift avoids exact 0 while keeping deterministic QMC balance
        u_shifted = np.clip(u + 0.5 / n, 1e-12, 1.0 - 1e-12)
        _SOBOL_2D_CACHE[m] = ndtri(u_shifted)
    return _SOBOL_2D_CACHE[m]


def _gaussian_3d_band_probabilities_batch(
    mus_3d: np.ndarray,
    cov_3x3: np.ndarray,
    m_pow: int = 10,
) -> np.ndarray:
    """Compute screening category probabilities [HIGH, MEDIUM, LOW, MONITOR] for 3D r ~ N(mu, cov).

    Uses Rao-Blackwellized QMC: eigendecomposes cov_3x3 = V diag(ev) V^T (ev sorted ascending),
    samples the two minor axes (ev[0], ev[1]) with 2^m_pow deterministic 2D Sobol points, and
    integrates the dominant-variance axis (ev[2]) analytically in closed form via ndtr().
    Explicitly NOT a collision probability (Pc).
    """
    mus = np.atleast_2d(np.asarray(mus_3d, dtype=np.float64))
    if mus.shape[1] != 3:
        raise ValueError("mus_3d must have shape (..., 3)")
    p3 = _symmetrize(np.asarray(cov_3x3, dtype=np.float64))
    if p3.shape != (3, 3):
        raise ValueError("cov_3x3 must have shape (3, 3)")

    ev, vecs = np.linalg.eigh(p3)
    ev = np.maximum(ev, 0.0)
    lam1 = float(ev[2])
    sig1 = math.sqrt(max(lam1, 1e-18))
    sig23 = np.sqrt(ev[:2])

    mu_rot = mus @ vecs  # (B, 3)
    mu1 = mu_rot[:, 2:3]  # (B, 1) along dominant variance axis
    mu23 = mu_rot[:, :2]  # (B, 2) along orthogonal axes

    z23 = _get_sobol_z2(m_pow)  # (N, 2)
    x23 = mu23[:, None, :] + (z23 * sig23[None, :])[None, :, :]  # (B, N, 2)
    r_perp2 = np.sum(x23 * x23, axis=2)  # (B, N)

    thresholds2 = np.array([1.0, 25.0, 625.0], dtype=np.float64)[:, None, None]  # (3, 1, 1)
    rem2 = thresholds2 - r_perp2[None, :, :]  # (3, B, N)
    inside = rem2 > 0.0
    lim = np.sqrt(np.maximum(rem2, 0.0))

    hi = ndtr((lim - mu1[None, :, :]) / sig1)
    lo = ndtr((-lim - mu1[None, :, :]) / sig1)
    cond_cdf = np.where(inside, np.maximum(0.0, hi - lo), 0.0)  # (3, B, N)
    cdfs = np.mean(cond_cdf, axis=2)  # (3, B)

    c1 = np.clip(cdfs[0], 0.0, 1.0)
    c5 = np.clip(np.maximum(c1, cdfs[1]), c1, 1.0)
    c25 = np.clip(np.maximum(c5, cdfs[2]), c5, 1.0)
    probs = np.stack([c1, c5 - c1, c25 - c5, 1.0 - c25], axis=1)
    return np.maximum(probs, 0.0)


def gaussian_3d_band_probabilities(
    miss_vec_3d: np.ndarray | list[float],
    cov_rel_3x3: np.ndarray,
    m_pow: int = 10,
) -> np.ndarray:
    """Compute 3D screening risk-band probabilities [HIGH, MEDIUM, LOW, MONITOR] for dr ~ N(mu, cov)."""
    mu = np.asarray(miss_vec_3d, dtype=np.float64)
    if mu.shape != (3,):
        raise ValueError("miss_vec_3d must have shape (3,)")
    return _gaussian_3d_band_probabilities_batch(mu[None, :], cov_rel_3x3, m_pow=m_pow)[0]


def validate_3d_band_probabilities_vs_mc(
    miss_vec_3d: np.ndarray | list[float],
    cov_rel_3x3: np.ndarray,
    n_mc_samples: int = 200_000,
    m_pow: int = 10,
    seed: int = 8888,
) -> dict[str, Any]:
    """Validate 3D RB-Sobol category probabilities & entropy against independent 3D Monte Carlo."""
    mu = np.asarray(miss_vec_3d, dtype=np.float64)
    p3 = _symmetrize(np.asarray(cov_rel_3x3, dtype=np.float64))
    p_3d_qmc = gaussian_3d_band_probabilities(mu, p3, m_pow=m_pow)
    h_3d_qmc = shannon_entropy_nats(p_3d_qmc)

    rng = np.random.default_rng(int(seed))
    ev, vecs = np.linalg.eigh(p3)
    ev = np.maximum(ev, 0.0)
    z = rng.normal(0.0, 1.0, size=(int(n_mc_samples), 3))
    samples = mu[None, :] + (z * np.sqrt(ev)[None, :]) @ vecs.T
    dists = np.linalg.norm(samples, axis=1)

    p_mc = np.array([
        float(np.mean(dists < 1.0)),
        float(np.mean((dists >= 1.0) & (dists < 5.0))),
        float(np.mean((dists >= 5.0) & (dists < 25.0))),
        float(np.mean(dists >= 25.0)),
    ], dtype=np.float64)
    h_mc = shannon_entropy_nats(p_mc)
    abs_err = np.abs(p_3d_qmc - p_mc)

    d_norm = float(np.linalg.norm(mu))
    u = mu / d_norm if d_norm > 1e-12 else np.array([1.0, 0.0, 0.0], dtype=np.float64)
    sig_miss = math.sqrt(max(0.0, float(u.T @ p3 @ u)))

    return {
        "miss_mean_km": d_norm,
        "sigma_miss_km": sig_miss,
        "sigma_perp_rms_km": math.sqrt(max(0.0, float(np.trace(p3) - sig_miss * sig_miss))),
        "m_pow": int(m_pow),
        "qmc_nodes": int(2 ** int(m_pow)),
        "n_mc_samples": int(n_mc_samples),
        "seed": int(seed),
        "p_3d_qmc": [float(v) for v in p_3d_qmc],
        "p_mc_3d": [float(v) for v in p_mc],
        "abs_prob_errors": [float(v) for v in abs_err],
        "max_abs_prob_error": float(np.max(abs_err)),
        "l1_prob_error": float(np.sum(abs_err)),
        "entropy_3d_qmc_nats": h_3d_qmc,
        "entropy_mc_3d_nats": h_mc,
        "entropy_abs_error_nats": abs(h_3d_qmc - h_mc),
    }


def validate_folded_normal_vs_3d_mc(
    miss_mean_km: float,
    cov_rel_3x3: np.ndarray,
    n_samples: int = 100_000,
    seed: int = 777,
) -> dict[str, Any]:
    """Legacy 1D Folded-Normal vs 3D MC comparison kept to quantify why 1D was replaced."""
    d_mean = float(miss_mean_km)
    p3 = _symmetrize(np.asarray(cov_rel_3x3, dtype=np.float64))
    mu_3d = np.array([d_mean, 0.0, 0.0], dtype=np.float64)
    u_axis = np.array([1.0, 0.0, 0.0], dtype=np.float64)
    sigma_miss = math.sqrt(max(1e-18, float(u_axis.T @ p3 @ u_axis)))

    p_folded = folded_normal_band_probabilities(d_mean, sigma_miss)
    h_folded = shannon_entropy_nats(p_folded)

    rng = np.random.default_rng(int(seed))
    eigvals, eigvecs = np.linalg.eigh(p3)
    eigvals = np.maximum(eigvals, 0.0)
    z = rng.normal(0.0, 1.0, size=(int(n_samples), 3))
    samples = mu_3d[None, :] + z @ (np.sqrt(eigvals)[:, None] * eigvecs.T)
    dists = np.linalg.norm(samples, axis=1)

    p_mc = np.array([
        float(np.mean(dists < 1.0)),
        float(np.mean((dists >= 1.0) & (dists < 5.0))),
        float(np.mean((dists >= 5.0) & (dists < 25.0))),
        float(np.mean(dists >= 25.0)),
    ], dtype=np.float64)
    h_mc = shannon_entropy_nats(p_mc)
    abs_err = np.abs(p_folded - p_mc)

    return {
        "miss_mean_km": d_mean,
        "sigma_miss_km": sigma_miss,
        "sigma_perp_rms_km": math.sqrt(max(0.0, float(np.trace(p3) - sigma_miss * sigma_miss))),
        "n_samples": int(n_samples),
        "p_folded": [float(v) for v in p_folded],
        "p_mc_3d": [float(v) for v in p_mc],
        "abs_prob_errors": [float(v) for v in abs_err],
        "max_abs_prob_error": float(np.max(abs_err)),
        "l1_prob_error": float(np.sum(abs_err)),
        "entropy_folded_nats": h_folded,
        "entropy_mc_3d_nats": h_mc,
        "entropy_abs_error_nats": abs(h_folded - h_mc),
    }


def _gauss_hermite_standard_normal(n_nodes: int = 15) -> tuple[np.ndarray, np.ndarray]:
    """Return 1D Gauss-Hermite nodes for N(0, 1) and normalized weights summing to 1."""
    x_raw, w_raw = np.polynomial.hermite.hermgauss(int(n_nodes))
    nodes = math.sqrt(2.0) * x_raw
    weights = w_raw / math.sqrt(math.pi)
    return nodes, weights


@dataclass(frozen=True)
class ManoeuvreUncertaintyConfig:
    """Physically interpretable a priori manoeuvre impulse & timing uncertainty config.

    Never reads simulated truth delta-v, direction, or true injection time.
    """

    impulse_sigma_ric_m_s: tuple[float, float, float] = (3.0, 5.0, 3.0)
    n_time_knots: int = 5
    min_injection_offset_seconds: float = 0.0

    def __post_init__(self) -> None:
        if len(self.impulse_sigma_ric_m_s) != 3 or any(float(v) < 0.0 for v in self.impulse_sigma_ric_m_s):
            raise ValueError("impulse_sigma_ric_m_s must contain three non-negative m/s sigmas")
        if int(self.n_time_knots) < 1:
            raise ValueError("n_time_knots must be >= 1")


def compute_causal_manoeuvre_covariance(
    nominal_anchor_state: np.ndarray,
    trigger_offset_seconds: float,
    config: ManoeuvreUncertaintyConfig = ManoeuvreUncertaintyConfig(),
) -> dict[str, Any]:
    """Compute PSD 6x6 manoeuvre uncertainty covariance Q_anom(t_trig) using causal [t_min, t_trig] only."""
    t_trig = float(trigger_offset_seconds)
    t_min = min(t_trig, max(0.0, float(config.min_injection_offset_seconds)))
    l_knots = int(config.n_time_knots)

    if abs(t_trig - t_min) < 1e-6:
        taus = np.array([t_trig], dtype=np.float64)
    else:
        # Midpoint quadrature across unknown impulse epoch [t_min, t_trig]
        edges = np.linspace(t_min, t_trig, l_knots + 1, dtype=np.float64)
        taus = 0.5 * (edges[:-1] + edges[1:])

    sig_km_s = np.array(config.impulse_sigma_ric_m_s, dtype=np.float64) / 1000.0
    sigma_dv_ric = np.diag(sig_km_s ** 2)
    propagator = UncertaintyPropagator()

    q_accum = np.zeros((6, 6), dtype=np.float64)
    for tau in taus:
        x_tau = propagate_cowell_j2(nominal_anchor_state, float(tau))
        q_r2t = ric_to_teme_matrix(x_tau[:3], x_tau[3:])
        b_v = np.vstack((np.zeros((3, 3), dtype=np.float64), q_r2t))
        dt_rem = max(0.0, t_trig - float(tau))
        _, phi = propagator.compute_stm(x_tau, dt_rem)
        g_mat = phi @ b_v
        q_accum += g_mat @ sigma_dv_ric @ g_mat.T

    q_anom = _symmetrize(q_accum / float(len(taus)))
    metrics = cov_6x6_metrics(q_anom)
    return {
        "q_anom_teme": q_anom,
        "trigger_offset_seconds": t_trig,
        "causal_window_seconds": [t_min, t_trig],
        "knot_offsets_seconds": [float(t) for t in taus],
        "impulse_sigma_ric_m_s": list(config.impulse_sigma_ric_m_s),
        "metrics": metrics,
    }


def _evaluate_candidate_counterfactual(
    candidate_key: str,
    state_cand: np.ndarray,
    cov_cand: np.ndarray,
    state_cand_tca: np.ndarray,
    phi_tca: np.ndarray,
    cov_cand_tca_pre: np.ndarray,
    state_other_tca: np.ndarray,
    cov_other_tca: np.ndarray,
    timestamp_utc: datetime,
    lidar_config: SimulatedLidarConfig,
    n_quad_nodes: int = 15,
    encounter_plane: bool = False,
) -> dict[str, Any]:
    """Score one visible candidate at t_curr using expected classification entropy reduction & delta-B."""
    x_cand_tca = state_cand_tca
    p_cand_tca_pre = cov_cand_tca_pre

    if candidate_key == "object_a":
        dr_pre = x_cand_tca[:3] - state_other_tca[:3]
        sign = 1.0
    else:
        dr_pre = state_other_tca[:3] - x_cand_tca[:3]
        sign = -1.0

    d_pre = float(np.linalg.norm(dr_pre))
    u_pre = dr_pre / d_pre if d_pre > 1e-12 else np.array([1.0, 0.0, 0.0], dtype=np.float64)
    p_rel_pre = _symmetrize(p_cand_tca_pre[:3, :3] + cov_other_tca[:3, :3])
    var_miss_pre = max(1e-18, float(u_pre.T @ p_rel_pre @ u_pre))
    sigma_miss_pre = math.sqrt(var_miss_pre)

    # Counterfactual EKF update at t_curr
    _, h_jac, geom_meta = predict_lidar_measurement_and_jacobian(state_cand, timestamp_utc, lidar_config)
    r_cov = lidar_config.measurement_covariance()
    s_mat = _symmetrize(h_jac @ cov_cand @ h_jac.T + r_cov)
    s_inv = np.linalg.inv(s_mat)
    k_gain = cov_cand @ h_jac.T @ s_inv

    i_kh = np.eye(6, dtype=np.float64) - k_gain @ h_jac
    p_cand_post = _symmetrize(i_kh @ cov_cand @ i_kh.T + k_gain @ r_cov @ k_gain.T)
    p_cand_tca_post = _symmetrize(phi_tca @ p_cand_post @ phi_tca.T)
    p_rel_post = _symmetrize(p_cand_tca_post[:3, :3] + cov_other_tca[:3, :3])

    # Delta miss-axis variance & covariance-only delta-B baseline along nominal miss axis
    dp_tca_pos = p_cand_tca_pre[:3, :3] - p_cand_tca_post[:3, :3]
    delta_var_miss = max(0.0, float(u_pre.T @ dp_tca_pos @ u_pre))
    sigma_miss_post_nom = math.sqrt(max(1e-18, float(u_pre.T @ p_rel_post @ u_pre)))
    delta_b = max(0.0, boundary_ambiguity_b(d_pre, sigma_miss_pre) - boundary_ambiguity_b(d_pre, sigma_miss_post_nom))

    # Deterministic Gauss-Hermite expectation over hypothetical observations z_i
    # Propagate mean shift linearly: dr_shift = sign * (Phi_tca @ K)_pos @ nu_q
    gain_tca_pos = (phi_tca @ k_gain)[:3, :]  # shape (3, m)
    if lidar_config.measurement_dim == 1:
        gh_x, weights = _gauss_hermite_standard_normal(n_quad_nodes)
        s_sqrt = math.sqrt(max(1e-18, float(s_mat[0, 0])))
        nu_nodes = (s_sqrt * gh_x)[:, None]  # (M, 1)
    else:
        # Factorized 3D Gauss-Hermite (7 x 3 x 3 = 63 deterministic nodes in whitened innovation space)
        x_r, w_r = _gauss_hermite_standard_normal(7)
        x_a, w_a = _gauss_hermite_standard_normal(3)
        eigvals, eigvecs = np.linalg.eigh(s_mat)
        s_half = eigvecs @ np.diag(np.sqrt(np.maximum(eigvals, 1e-18))) @ eigvecs.T
        nu_list = []
        w_list = []
        for ir, xr in enumerate(x_r):
            for ia, xa in enumerate(x_a):
                for ie, xe in enumerate(x_a):
                    nu_list.append(s_half @ np.array([xr, xa, xe], dtype=np.float64))
                    w_list.append(float(w_r[ir] * w_a[ia] * w_a[ie]))
        nu_nodes = np.vstack(nu_list)
        weights = np.asarray(w_list, dtype=np.float64)

    weight_sum = float(np.sum(weights))
    weights_norm = weights / weight_sum

    if encounter_plane:
        # Diagnostic variant: drop the along-relative-velocity component, which is
        # timing and not miss distance. A tiny floor keeps the covariances full rank.
        dv = state_cand_tca[3:] - state_other_tca[3:]
        plane = encounter_plane_projector(dv)
        dr_pre = plane @ dr_pre
        gain_tca_pos = plane @ gain_tca_pos
        p_rel_pre = _symmetrize(plane @ p_rel_pre @ plane + 1e-10 * np.eye(3))
        p_rel_post = _symmetrize(plane @ p_rel_post @ plane + 1e-10 * np.eye(3))

    # Batch 3D relative separation means across all observation quadrature nodes:
    # dr_nodes shape = (M, 3)
    dr_nodes = dr_pre[None, :] + sign * (nu_nodes @ gain_tca_pos.T)
    p_post_arr = _gaussian_3d_band_probabilities_batch(dr_nodes, p_rel_post, m_pow=10)
    post_entropies = np.array([shannon_entropy_nats(row) for row in p_post_arr], dtype=np.float64)

    p_mixture_pre = np.sum(weights_norm[:, None] * p_post_arr, axis=0)
    p_direct_pre = gaussian_3d_band_probabilities(dr_pre, p_rel_pre, m_pow=10)
    h_mixture_pre = shannon_entropy_nats(p_mixture_pre)
    h_direct_pre = shannon_entropy_nats(p_direct_pre)
    expected_h_post = float(np.sum(weights_norm * post_entropies))

    mi_score_nats = h_mixture_pre - expected_h_post
    direct_entropy_diff_nats = h_direct_pre - expected_h_post
    frac_var_reduction = delta_var_miss / var_miss_pre
    composite_score = mi_score_nats + 1e-6 * frac_var_reduction

    return {
        "candidate": candidate_key,
        "prob_model": "3D_RAO_BLACKWELLIZED_SOBOL",
        "elevation_deg": float(geom_meta["elevation_deg"]),
        "local_pos_trace_km2": float(np.trace(cov_cand[:3, :3])),
        "d_miss_pre_km": d_pre,
        "sigma_miss_pre_km": sigma_miss_pre,
        "sigma_miss_post_km": sigma_miss_post_nom,
        "delta_var_miss_km2": delta_var_miss,
        "frac_var_reduction": frac_var_reduction,
        "delta_b": delta_b,
        "quadrature_weight_sum": weight_sum,
        "quadrature_node_count": int(len(nu_nodes)),
        "p_mixture_pre": [float(v) for v in p_mixture_pre],
        "p_direct_pre": [float(v) for v in p_direct_pre],
        "mixture_vs_direct_max_prob_diff": float(np.max(np.abs(p_mixture_pre - p_direct_pre))),
        "h_mixture_pre_nats": h_mixture_pre,
        "h_direct_pre_nats": h_direct_pre,
        "expected_h_post_nats": expected_h_post,
        "mi_score_nats": mi_score_nats,
        "direct_entropy_diff_nats": direct_entropy_diff_nats,
        "composite_decision_score": composite_score,
    }


def score_retasking_candidates(
    policy: str,
    states_curr: dict[str, np.ndarray],
    covs_curr: dict[str, np.ndarray],
    eligible_targets: list[str],
    t_curr_utc: datetime,
    t_tca_utc: datetime,
    lidar_config: SimulatedLidarConfig = SimulatedLidarConfig(),
    process_noise: ProcessNoiseConfig = ProcessNoiseConfig("zero"),
    last_observed: str | None = None,
    n_quad_nodes: int = 15,
    encounter_plane: bool = False,
) -> dict[str, Any]:
    """Select next observation target among eligible_targets under the specified policy."""
    if policy not in POLICIES and policy != "DECISION_IMPACT_DELTA_B":
        raise ValueError(f"Unknown policy {policy!r}")
    # Checked for every rule: the simple ones never propagate, so nothing else would notice.
    for key, state in states_curr.items():
        require_shape(state, (6,), f"{key} state")
    for key, cov in covs_curr.items():
        require_shape(cov, (6, 6), f"{key} covariance")
    if policy == "CATALOGUE_ONLY" or not eligible_targets:
        return {"selected_target": None, "policy": policy, "candidate_scores": {}}

    if policy == "ROUND_ROBIN":
        if len(eligible_targets) == 1:
            selected = eligible_targets[0]
        elif last_observed == "object_a" and "object_b" in eligible_targets:
            selected = "object_b"
        elif last_observed == "object_b" and "object_a" in eligible_targets:
            selected = "object_a"
        else:
            selected = eligible_targets[0]
        return {"selected_target": selected, "policy": policy, "candidate_scores": {}}

    if policy == "UNCERTAINTY_ONLY":
        selected = max(eligible_targets, key=lambda k: float(np.trace(covs_curr[k][:3, :3])))
        return {
            "selected_target": selected,
            "policy": policy,
            "candidate_scores": {k: {"local_pos_trace_km2": float(np.trace(covs_curr[k][:3, :3]))} for k in eligible_targets},
        }

    dt_to_tca = max(0.0, (t_tca_utc.astimezone(timezone.utc) - t_curr_utc.astimezone(timezone.utc)).total_seconds())
    propagator = UncertaintyPropagator()
    states_tca: dict[str, np.ndarray] = {}
    covs_tca: dict[str, np.ndarray] = {}
    phis_tca: dict[str, np.ndarray] = {}
    for key in ("object_a", "object_b"):
        x_t, phi_t = propagator.compute_stm(states_curr[key], dt_to_tca)
        p_t = _symmetrize(phi_t @ covs_curr[key] @ phi_t.T)
        if process_noise.mode != "zero" and dt_to_tca > 0.0:
            p_t = _symmetrize(p_t + process_noise.build_teme_covariance(dt_to_tca, x_t[:3], x_t[3:]))
        states_tca[key] = x_t
        covs_tca[key] = p_t
        phis_tca[key] = phi_t

    scores: dict[str, dict[str, Any]] = {}
    for key in eligible_targets:
        other = "object_b" if key == "object_a" else "object_a"
        scores[key] = _evaluate_candidate_counterfactual(
            candidate_key=key,
            state_cand=states_curr[key],
            cov_cand=covs_curr[key],
            state_cand_tca=states_tca[key],
            phi_tca=phis_tca[key],
            cov_cand_tca_pre=covs_tca[key],
            state_other_tca=states_tca[other],
            cov_other_tca=covs_tca[other],
            timestamp_utc=t_curr_utc,
            lidar_config=lidar_config,
            n_quad_nodes=n_quad_nodes,
            encounter_plane=encounter_plane,
        )

    if policy == "DECISION_IMPACT_DELTA_B":
        selected = max(
            eligible_targets,
            key=lambda k: (scores[k]["delta_b"], scores[k]["frac_var_reduction"]),
        )
    else:
        selected = max(eligible_targets, key=lambda k: scores[k]["composite_decision_score"])

    return {"selected_target": selected, "policy": policy, "candidate_scores": scores}


def _run_pre_retask_window_calibration_or_validation(
    n_trials: int,
    base_seed: int,
    scenario: dict[str, Any] | None = None,
    pre_arc_seconds: float = DEFAULT_PRE_RETASK_ARC_SECONDS,
    step_seconds: float = DEFAULT_PRE_RETASK_CADENCE_SECONDS,
    target_object: str = "object_a",
    covariance_profile: str = "baseline",
    meas_sigma_km: float = 0.15,
    consecutive_required: int = 3,
    threshold_override: float | None = None,
    target_window_alpha: float = 0.01,
) -> dict[str, Any]:
    """Calibrate or independently validate window NIS threshold strictly for the 0..1500s pre-LiDAR arc."""
    if scenario is None:
        scenario = select_crossing_scenario(load_catalogue(), DEFAULT_SCENARIO_NORADS, DEFAULT_SCREEN_START_UTC, 4.0)

    rec = scenario["record_a"] if target_object == "object_a" else scenario["record_b"]
    tca_utc = datetime.fromisoformat(scenario["event"]["tca_utc"].replace("Z", "+00:00")).astimezone(timezone.utc)
    t_anchor = tca_utc - timedelta(minutes=DEFAULT_RETASKING_ARC_MINUTES)

    n_steps = int(round(float(pre_arc_seconds) / float(step_seconds))) + 1
    offset_seconds = np.linspace(0.0, float(pre_arc_seconds), n_steps, dtype=np.float64)
    timestamps_utc = [t_anchor + timedelta(seconds=float(dt)) for dt in offset_seconds]

    sat = initialize_satellite(rec)
    p0, v0, _ = propagate_satrec(sat, t_anchor)
    x0 = np.array(p0 + v0, dtype=np.float64)
    age_h = max(0.0, (t_anchor - parse_epoch(rec["EPOCH"])).total_seconds() / 3600.0)
    cov_model = SimulatedCovarianceModel(covariance_profile)
    p0_teme = cov_model.build_teme_covariance(x0[:3], x0[3:], age_hours=age_h)

    from backend.retasking.uncertainty import transform_cov_ric_to_teme

    states_nom, phis = compute_stm_grid(x0, offset_seconds)
    covs_teme = np.zeros((n_steps, 6, 6), dtype=np.float64)
    for k, dt in enumerate(offset_seconds):
        phi = phis[k]
        p_prop = _symmetrize(phi @ p0_teme @ phi.T)
        if dt > 0.0:
            q_ric = cov_model.build_process_noise_ric(float(dt))
            p_prop = _symmetrize(p_prop + transform_cov_ric_to_teme(q_ric, states_nom[k, :3], states_nom[k, 3:]))
        covs_teme[k] = p_prop

    r_meas = np.eye(3, dtype=np.float64) * (float(meas_sigma_km) ** 2)
    max_persist_list: list[float] = []
    nis_rows: list[np.ndarray] = []
    lag1_corrs: list[float] = []

    for idx in range(int(n_trials)):
        seed = int(base_seed) + idx
        rng = np.random.default_rng(seed)
        dx0 = _sample_gaussian_from_cov(rng, p0_teme)
        truth = simulate_truth_with_impulse(
            x0 + dx0,
            offset_seconds,
            injection_offset_seconds=min(300.0, float(pre_arc_seconds)),
            ric_direction="I",
            delta_v_km_s=0.0,
        )
        noise = rng.normal(0.0, float(meas_sigma_km), size=(n_steps, 3))
        z_meas = truth["states_true"][:, :3] + noise

        det = detect_residual_anomaly(
            timestamps_utc=timestamps_utc,
            offset_seconds=offset_seconds,
            predicted_states=states_nom,
            covariances_teme=covs_teme,
            measurements_teme=z_meas,
            meas_cov_teme=r_meas,
            consecutive_required=consecutive_required,
            nis_threshold=threshold_override if threshold_override is not None else 11.344866730144373,
        )
        nis_seq = np.array([pt["nis"] for pt in det["time_series"]], dtype=np.float64)
        nis_rows.append(nis_seq)
        max_persist_list.append(float(det["max_persistent_nis"]))
        if len(nis_seq) > 2 and float(np.std(nis_seq[:-1])) > 1e-12 and float(np.std(nis_seq[1:])) > 1e-12:
            lag1_corrs.append(float(np.corrcoef(nis_seq[:-1], nis_seq[1:])[0, 1]))

    p_arr = np.asarray(max_persist_list, dtype=np.float64)
    nis_arr = np.vstack(nis_rows)
    flat_nis = nis_arr.ravel()
    threshold = (
        float(np.quantile(p_arr, 1.0 - float(target_window_alpha)))
        if threshold_override is None
        else float(threshold_override)
    )
    fa_count = int(np.sum(p_arr > threshold))
    ci = wilson_confidence_interval(fa_count, int(n_trials))

    return {
        "simulation_label": SIMULATED_LABEL,
        "arc_window_seconds": [0.0, float(pre_arc_seconds)],
        "step_seconds": float(step_seconds),
        "steps_per_trial": int(n_steps),
        "n_trials": int(n_trials),
        "base_seed": int(base_seed),
        "seed_range": [int(base_seed), int(base_seed) + int(n_trials) - 1],
        "consecutive_required": int(consecutive_required),
        "target_window_false_alarm_prob": float(target_window_alpha),
        "threshold": threshold,
        "persistent_false_alarm_count": fa_count,
        "persistent_false_alarm_rate": float(fa_count / n_trials),
        "persistent_false_alarm_wilson_95ci": [round(ci[0], 6), round(ci[1], 6)],
        "single_epoch_exceedance_rate": float(np.mean(flat_nis > threshold)),
        "empirical_mean_nis": float(np.mean(flat_nis)),
        "empirical_std_nis": float(np.std(flat_nis, ddof=1)),
        "mean_within_trial_lag1_nis_autocorr": float(np.mean(lag1_corrs)) if lag1_corrs else 0.0,
    }


def calibrate_pre_retask_nis_threshold(
    scenario: dict[str, Any] | None = None,
    n_trials: int = 1000,
    base_seed: int = 50000,
    pre_arc_seconds: float = DEFAULT_PRE_RETASK_ARC_SECONDS,
    step_seconds: float = DEFAULT_PRE_RETASK_CADENCE_SECONDS,
) -> dict[str, Any]:
    """Calibrate Stage 2A window threshold specifically for the 0..1500s pre-LiDAR arc."""
    return _run_pre_retask_window_calibration_or_validation(
        n_trials=n_trials,
        base_seed=base_seed,
        scenario=scenario,
        pre_arc_seconds=pre_arc_seconds,
        step_seconds=step_seconds,
        threshold_override=None,
    )


def validate_pre_retask_nis_threshold(
    threshold: float,
    scenario: dict[str, Any] | None = None,
    n_trials: int = 1000,
    base_seed: int = 60000,
    pre_arc_seconds: float = DEFAULT_PRE_RETASK_ARC_SECONDS,
    step_seconds: float = DEFAULT_PRE_RETASK_CADENCE_SECONDS,
) -> dict[str, Any]:
    """Independently validate a calibrated 0..1500s pre-LiDAR window threshold on disjoint seeds."""
    return _run_pre_retask_window_calibration_or_validation(
        n_trials=n_trials,
        base_seed=base_seed,
        scenario=scenario,
        pre_arc_seconds=pre_arc_seconds,
        step_seconds=step_seconds,
        threshold_override=float(threshold),
    )


def _prepare_retasking_context(
    scenario: dict[str, Any] | None = None,
    pre_arc_seconds: float = DEFAULT_PRE_RETASK_ARC_SECONDS,
    pre_step_seconds: float = DEFAULT_PRE_RETASK_CADENCE_SECONDS,
    pass_start_seconds: float = 1530.0,
    pass_end_seconds: float = 1770.0,
    pass_step_seconds: float = 30.0,
    covariance_profile: str = "baseline",
    meas_sigma_km: float = 0.15,
    lidar_config: SimulatedLidarConfig = SimulatedLidarConfig(),
    manoeuvre_config: ManoeuvreUncertaintyConfig = ManoeuvreUncertaintyConfig(),
) -> dict[str, Any]:
    """Precompute shared anchor baselines, STMs, and anomaly caches once for fast fair trials."""
    if scenario is None:
        scenario = select_crossing_scenario(load_catalogue(), DEFAULT_SCENARIO_NORADS, DEFAULT_SCREEN_START_UTC, 4.0)

    tca_utc = datetime.fromisoformat(scenario["event"]["tca_utc"].replace("Z", "+00:00")).astimezone(timezone.utc)
    t_anchor = tca_utc - timedelta(minutes=DEFAULT_RETASKING_ARC_MINUTES)

    pre_n = int(round(float(pre_arc_seconds) / float(pre_step_seconds))) + 1
    pre_offsets = np.linspace(0.0, float(pre_arc_seconds), pre_n, dtype=np.float64)
    pre_timestamps = [t_anchor + timedelta(seconds=float(dt)) for dt in pre_offsets]

    pass_n = int(round((float(pass_end_seconds) - float(pass_start_seconds)) / float(pass_step_seconds))) + 1
    pass_offsets = np.linspace(float(pass_start_seconds), float(pass_end_seconds), pass_n, dtype=np.float64)
    pass_timestamps = [t_anchor + timedelta(seconds=float(dt)) for dt in pass_offsets]

    full_offsets = np.concatenate((pre_offsets, pass_offsets, [1800.0]))

    cov_model = SimulatedCovarianceModel(covariance_profile)
    from backend.retasking.uncertainty import transform_cov_ric_to_teme

    objects: dict[str, Any] = {}
    for key, rec_key in (("object_a", "record_a"), ("object_b", "record_b")):
        rec = scenario[rec_key]
        sat = initialize_satellite(rec)
        p0, v0, _ = propagate_satrec(sat, t_anchor)
        x0 = np.array(p0 + v0, dtype=np.float64)
        age_h = max(0.0, (t_anchor - parse_epoch(rec["EPOCH"])).total_seconds() / 3600.0)
        p0_teme = cov_model.build_teme_covariance(x0[:3], x0[3:], age_hours=age_h)

        states_nom, phis = compute_stm_grid(x0, pre_offsets)
        covs_pre = np.zeros((pre_n, 6, 6), dtype=np.float64)
        for k, dt in enumerate(pre_offsets):
            phi = phis[k]
            p_prop = _symmetrize(phi @ p0_teme @ phi.T)
            if dt > 0.0:
                q_ric = cov_model.build_process_noise_ric(float(dt))
                p_prop = _symmetrize(p_prop + transform_cov_ric_to_teme(q_ric, states_nom[k, :3], states_nom[k, 3:]))
            covs_pre[k] = p_prop

        objects[key] = {
            "record": rec,
            "norad_id": int(rec["NORAD_CAT_ID"]),
            "x0": x0,
            "p0_teme": p0_teme,
            "states_nom_pre": states_nom,
            "covs_pre": covs_pre,
            "age_hours": age_h,
        }

    # Exact baseline reconciliation at TCA
    xa_tca_nom = propagate_cowell_j2(objects["object_a"]["x0"], 1800.0)
    xb_tca_nom = propagate_cowell_j2(objects["object_b"]["x0"], 1800.0)
    cowell_miss_km = float(np.linalg.norm(linear_closest_approach(xa_tca_nom, xb_tca_nom)[0]))

    return {
        "scenario": scenario,
        "tca_utc": tca_utc,
        "t_anchor_utc": t_anchor,
        "baseline_reconciliation": {
            "t_anchor_utc": t_anchor.isoformat().replace("+00:00", "Z"),
            "tca_utc": scenario["event"]["tca_utc"],
            "sgp4_screening_miss_km": float(scenario["event"]["miss_distance_km"]),
            "cowell_j2_nominal_miss_km": cowell_miss_km,
            "sgp4_vs_cowell_offset_km": abs(cowell_miss_km - float(scenario["event"]["miss_distance_km"])),
            "sgp4_risk_band": scenario["event"]["risk_band"],
            "cowell_j2_risk_band": risk_band(cowell_miss_km),
        },
        "pre_offsets": pre_offsets,
        "pre_timestamps": pre_timestamps,
        "pass_offsets": pass_offsets,
        "pass_timestamps": pass_timestamps,
        "full_offsets": full_offsets,
        "covariance_profile": covariance_profile,
        "meas_sigma_km": float(meas_sigma_km),
        "r_meas_pre": np.eye(3, dtype=np.float64) * (float(meas_sigma_km) ** 2),
        "lidar_config": lidar_config,
        "manoeuvre_config": manoeuvre_config,
        "objects": objects,
    }


def _stream_rng(experiment_seed: int, trial_idx: int, obj_idx: int, tag: int) -> np.random.Generator:
    ss = np.random.SeedSequence([int(experiment_seed), int(trial_idx), int(obj_idx), int(tag)])
    return np.random.default_rng(ss)


def build_paired_retasking_trial(
    context: dict[str, Any],
    trial_idx: int = 0,
    experiment_seed: int = 70000,
    sample_initial_error: bool = True,
    manoeuvre_object: str | None = None,
    ric_direction: str = "I",
    delta_v_m_s: float = 0.0,
    injection_offset_seconds: float = 300.0,
    pre_nis_threshold: float = DEFAULT_PRE_RETASK_WINDOW_THRESHOLD,
    consecutive_required: int = 3,
    force_false_anomaly_on: str | None = None,
) -> dict[str, Any]:
    """Generate one immutable paired trial bundle shared identically across all 4 policies."""
    pre_n = len(context["pre_offsets"])
    pass_n = len(context["pass_offsets"])
    full_offsets = context["full_offsets"]
    lidar_cfg: SimulatedLidarConfig = context["lidar_config"]
    r_sigmas = np.sqrt(np.diag(lidar_cfg.measurement_covariance()))

    trial_objects: dict[str, Any] = {}
    for obj_idx, key in enumerate(("object_a", "object_b")):
        obj = context["objects"][key]
        rng_init = _stream_rng(experiment_seed, trial_idx, obj_idx, tag=1)
        dx0 = _sample_gaussian_from_cov(rng_init, obj["p0_teme"]) if sample_initial_error else np.zeros(6, dtype=np.float64)
        dv_m_s = float(delta_v_m_s) if (manoeuvre_object == key and abs(float(delta_v_m_s)) > 0.0) else 0.0
        truth = simulate_truth_with_impulse(
            obj["x0"] + dx0,
            full_offsets,
            injection_offset_seconds=injection_offset_seconds,
            ric_direction=ric_direction,
            delta_v_km_s=dv_m_s / 1000.0,
        )
        states_true = truth["states_true"]
        true_pre = states_true[:pre_n]
        true_pass = states_true[pre_n : pre_n + pass_n]
        true_tca = states_true[-1]

        # Pre-pass Stage 2A observations & causal detection (0..1500s)
        rng_pre = _stream_rng(experiment_seed, trial_idx, obj_idx, tag=2)
        noise_pre = rng_pre.normal(0.0, context["meas_sigma_km"], size=(pre_n, 3))
        det = detect_residual_anomaly(
            timestamps_utc=context["pre_timestamps"],
            offset_seconds=context["pre_offsets"],
            predicted_states=obj["states_nom_pre"],
            covariances_teme=obj["covs_pre"],
            measurements_teme=true_pre[:, :3] + noise_pre,
            meas_cov_teme=context["r_meas_pre"],
            truth_states=true_pre,
            consecutive_required=consecutive_required,
            injection_offset_seconds=injection_offset_seconds,
            nis_threshold=pre_nis_threshold,
            threshold_mode="WINDOW_CALIBRATED_PRE_RETASK",
        )
        flagged = det["persistent_manoeuvre_detected"]
        trig_offset = det["detection_offset_seconds"]
        forced_flag = False
        if force_false_anomaly_on == key and not flagged:
            flagged = True
            trig_offset = float(context["pre_offsets"][-1])
            forced_flag = True

        # Paired LiDAR observations pre-generated per (trial, object, slot)
        pass_obs_by_slot: list[dict[str, Any] | None] = []
        for slot_idx in range(pass_n):
            ts_slot = context["pass_timestamps"][slot_idx]
            x_true_slot = true_pass[slot_idx]
            h_clean, _, meta = predict_lidar_measurement_and_jacobian(x_true_slot, ts_slot, lidar_cfg)
            rng_slot = _stream_rng(experiment_seed, trial_idx, obj_idx, tag=100 + slot_idx)
            noise_slot = rng_slot.normal(0.0, r_sigmas)
            if not meta["visible"]:
                pass_obs_by_slot.append(None)
                continue
            z_meas = h_clean + noise_slot
            if lidar_cfg.measurement_mode == "range_and_mount_angles":
                z_meas[1] = float(z_meas[1] % (2.0 * math.pi))
            pass_obs_by_slot.append({
                "slot": slot_idx,
                "offset_seconds": float(context["pass_offsets"][slot_idx]),
                "timestamp_dt": ts_slot,
                "timestamp_utc": ts_slot.isoformat().replace("+00:00", "Z"),
                "z_meas": z_meas,
                "z_clean": h_clean,
                "true_elevation_deg": meta["elevation_deg"],
                "true_azimuth_deg": meta["azimuth_deg"],
            })

        trial_objects[key] = {
            "dx0": dx0,
            "delta_v_m_s_truth": dv_m_s,
            "true_pass": true_pass,
            "true_tca": true_tca,
            "anomaly_flagged": bool(flagged),
            "anomaly_forced": bool(forced_flag),
            "trigger_offset_seconds": float(trig_offset) if trig_offset is not None else None,
            "max_persistent_nis_pre": float(det["max_persistent_nis"]),
            "pass_obs_by_slot": pass_obs_by_slot,
        }

    true_miss_vec, _ = linear_closest_approach(
        trial_objects["object_a"]["true_tca"], trial_objects["object_b"]["true_tca"]
    )
    true_miss_km = float(np.linalg.norm(true_miss_vec))
    return {
        "trial_idx": int(trial_idx),
        "experiment_seed": int(experiment_seed),
        "true_miss_km": true_miss_km,
        "true_risk_band": risk_band(true_miss_km),
        "objects": trial_objects,
    }


def encounter_plane_covariance(states: dict[str, np.ndarray], covs: dict[str, np.ndarray]) -> np.ndarray:
    """Relative position covariance with the along-track timing direction removed."""
    cov_a, cov_b = (require_shape(covs[k], (6, 6), f"{k} covariance") for k in ("object_a", "object_b"))
    state_a, state_b = (require_shape(states[k], (6,), f"{k} state") for k in ("object_a", "object_b"))
    combined = cov_a[:3, :3] + cov_b[:3, :3]
    relative = state_a - state_b
    dv = relative[3:]
    plane = encounter_plane_projector(dv)
    projected = _symmetrize(plane @ combined @ plane + 1e-10 * np.eye(3))
    if not np.isfinite(projected).all():
        raise ValueError("encounter-plane covariance overflowed; inputs are out of range")
    return projected


def _evaluate_policy_on_trial(
    context: dict[str, Any],
    trial: dict[str, Any],
    policy: str,
    process_noise: ProcessNoiseConfig = ProcessNoiseConfig("zero"),
    max_observations: int | None = 6,
    slew_switch_cost_slots: int = 0,
    enable_anomaly_covariance: bool = True,
    n_quad_nodes: int = 15,
    chooser: Callable[[int, list[str]], str] | None = None,
    encounter_plane: bool = False,
    return_states: bool = False,
) -> dict[str, Any]:
    """Execute one retasking policy on an immutable paired trial bundle."""
    propagator = UncertaintyPropagator()
    lidar_cfg: SimulatedLidarConfig = context["lidar_config"]
    r_cov = lidar_cfg.measurement_covariance()
    eye6 = np.eye(6, dtype=np.float64)
    t_anchor = context["t_anchor_utc"]
    tca_utc = context["tca_utc"]
    pass_offsets = context["pass_offsets"]
    pass_timestamps = context["pass_timestamps"]

    states_curr: dict[str, np.ndarray] = {}
    covs_curr: dict[str, np.ndarray] = {}
    curr_offsets: dict[str, float] = {}
    anomaly_applied: dict[str, bool] = {}
    has_been_updated: dict[str, bool] = {"object_a": False, "object_b": False}

    anom_cache = context.setdefault("_anom_cache", {})
    prop_cache = context.setdefault("_prop_cache", {})

    def _cached_nominal_step(obj_key: str, x_in: np.ndarray, p_in: np.ndarray, t0_s: float, t1_s: float) -> tuple[np.ndarray, np.ndarray]:
        dt_s = t1_s - t0_s
        if abs(dt_s) < 1e-12:
            return x_in.copy(), _symmetrize(p_in.copy())
        if not has_been_updated[obj_key]:
            ckey = (obj_key, round(t0_s, 6), round(t1_s, 6))
            if ckey not in prop_cache:
                prop_cache[ckey] = propagator.compute_stm(x_in, dt_s)
            x_n, phi_s = prop_cache[ckey]
            p_n = _symmetrize(phi_s @ p_in @ phi_s.T)
            if process_noise.mode != "zero" and dt_s > 0.0:
                p_n = _symmetrize(p_n + process_noise.build_teme_covariance(dt_s, x_n[:3], x_n[3:]))
            return x_n.copy(), p_n
        return _propagate_state_and_cov(x_in, p_in, dt_s, propagator, process_noise)

    for key in ("object_a", "object_b"):
        obj_ctx = context["objects"][key]
        obj_tr = trial["objects"][key]
        x_0 = obj_ctx["x0"].copy()
        p_0 = obj_ctx["p0_teme"].copy()
        if enable_anomaly_covariance and obj_tr["anomaly_flagged"]:
            t_trig = float(obj_tr["trigger_offset_seconds"])
            x_trig, p_trig = _cached_nominal_step(key, x_0, p_0, 0.0, t_trig)
            akey = (key, round(t_trig, 6))
            if akey not in anom_cache:
                anom_cache[akey] = compute_causal_manoeuvre_covariance(x_0, t_trig, config=context["manoeuvre_config"])
            q_info = anom_cache[akey]
            # Applied AT MOST ONCE per anomaly event
            states_curr[key] = x_trig
            covs_curr[key] = _symmetrize(p_trig + q_info["q_anom_teme"])
            curr_offsets[key] = t_trig
            anomaly_applied[key] = True
        else:
            states_curr[key] = x_0
            covs_curr[key] = p_0
            curr_offsets[key] = 0.0
            anomaly_applied[key] = False

    last_observed: str | None = None
    obs_counts = {"object_a": 0, "object_b": 0}
    total_obs_used = 0
    cooldown_slots = 0
    decision_logs: list[dict[str, Any]] = []

    if policy != "CATALOGUE_ONLY":
        for slot_idx, (dt_off, ts_slot) in enumerate(zip(pass_offsets, pass_timestamps)):
            dt_slot = float(dt_off)
            if cooldown_slots > 0:
                cooldown_slots -= 1
                continue
            if max_observations is not None and total_obs_used >= int(max_observations):
                break

            # Advance both object estimates to dt_slot and check nominal pointing visibility
            eligible: list[str] = []
            for key in ("object_a", "object_b"):
                states_curr[key], covs_curr[key] = _cached_nominal_step(
                    key, states_curr[key], covs_curr[key], curr_offsets[key], dt_slot
                )
                curr_offsets[key] = dt_slot
                geom = compute_pointing_geometry(states_curr[key][:3], lidar_cfg.station, ts_slot)
                if geom["visible"]:
                    eligible.append(key)

            if not eligible:
                continue

            choice = {"selected_target": chooser(slot_idx, eligible), "candidate_scores": {}} if chooser else score_retasking_candidates(
                policy=policy,
                states_curr=states_curr,
                covs_curr=covs_curr,
                eligible_targets=eligible,
                t_curr_utc=ts_slot,
                t_tca_utc=tca_utc,
                lidar_config=lidar_cfg,
                process_noise=process_noise,
                last_observed=last_observed,
                n_quad_nodes=n_quad_nodes,
                encounter_plane=encounter_plane,
            )
            selected = choice["selected_target"]
            if selected is None:
                continue

            # The sensor slews to whatever it is tasked with, whether or not anything comes back.
            if last_observed is not None and selected != last_observed and int(slew_switch_cost_slots) > 0:
                cooldown_slots = int(slew_switch_cost_slots)
            obs_payload = trial["objects"][selected]["pass_obs_by_slot"][slot_idx]
            if obs_payload is None or obs_payload.get("lost"):
                # Tasked, but no return: the budget is spent and nothing is learned.
                last_observed = selected
                obs_counts[selected] += 1
                total_obs_used += 1
                continue
            x_pred = states_curr[selected]
            p_pred = covs_curr[selected]
            h_pred, h_jac, _ = predict_lidar_measurement_and_jacobian(x_pred, ts_slot, lidar_cfg)
            nu = np.asarray(obs_payload["z_meas"], dtype=np.float64) - h_pred
            if lidar_cfg.measurement_mode == "range_and_mount_angles":
                nu[1] = wrap_angle_rad(float(nu[1]))

            s_mat = _symmetrize(h_jac @ p_pred @ h_jac.T + r_cov)
            s_inv = np.linalg.inv(s_mat)
            nis = float(nu.T @ s_inv @ nu)
            k_gain = p_pred @ h_jac.T @ s_inv
            x_post = x_pred + k_gain @ nu
            i_kh = eye6 - k_gain @ h_jac
            p_post = _symmetrize(i_kh @ p_pred @ i_kh.T + k_gain @ r_cov @ k_gain.T)

            states_curr[selected] = x_post
            covs_curr[selected] = p_post
            has_been_updated[selected] = True
            last_observed = selected
            obs_counts[selected] += 1
            total_obs_used += 1

            sel_score = choice["candidate_scores"].get(selected, {})
            decision_logs.append({
                "slot": slot_idx,
                "offset_seconds": dt_slot,
                "eligible": list(eligible),
                "selected": selected,
                "nis": nis,
                "expected_mi_nats": sel_score.get("mi_score_nats"),
                "expected_delta_b": sel_score.get("delta_b"),
                "expected_delta_var_miss_km2": sel_score.get("delta_var_miss_km2"),
                "posterior_is_psd": cov_6x6_metrics(p_post)["is_psd"],
            })

    # Propagate both estimates to t_TCA (1800s)
    states_tca: dict[str, np.ndarray] = {}
    covs_tca: dict[str, np.ndarray] = {}
    for key in ("object_a", "object_b"):
        states_tca[key], covs_tca[key] = _cached_nominal_step(
            key, states_curr[key], covs_curr[key], curr_offsets[key], 1800.0
        )

    rel_est, _ = linear_closest_approach(states_tca["object_a"], states_tca["object_b"])
    d_est = float(np.linalg.norm(rel_est))
    u_est = rel_est / d_est if d_est > 1e-12 else np.array([1.0, 0.0, 0.0], dtype=np.float64)
    p_rel_tca = encounter_plane_covariance(states_tca, covs_tca)
    sigma_miss_tca = math.sqrt(max(0.0, float(u_est.T @ p_rel_tca @ u_est)))
    p_cat_tca = gaussian_3d_band_probabilities(rel_est, p_rel_tca, m_pow=10)
    est_band = risk_band(d_est)

    extra = {
        "states_tca": [states_tca[k].tolist() for k in ("object_a", "object_b")],
        "covs_tca": [covs_tca[k].tolist() for k in ("object_a", "object_b")],
    } if return_states else {}
    return {
        **extra,
        "policy": policy,
        "obs_counts": obs_counts,
        "total_observations": total_obs_used,
        "anomaly_cov_applied": anomaly_applied,
        "d_miss_est_km": d_est,
        "d_miss_true_km": trial["true_miss_km"],
        "miss_distance_abs_error_km": abs(d_est - trial["true_miss_km"]),
        "sigma_miss_tca_km": sigma_miss_tca,
        "tca_category_entropy_nats": shannon_entropy_nats(p_cat_tca),
        "tca_boundary_ambiguity_b": boundary_ambiguity_b(d_est, sigma_miss_tca),
        "estimated_risk_band": est_band,
        "true_risk_band": trial["true_risk_band"],
        "classification_correct": bool(est_band == trial["true_risk_band"]),
        "baseline_band_flipped_in_truth": bool(
            trial["true_risk_band"] != context["baseline_reconciliation"]["cowell_j2_risk_band"]
        ),
        "decision_flip_resolved": bool(
            trial["true_risk_band"] != context["baseline_reconciliation"]["cowell_j2_risk_band"]
            and est_band == trial["true_risk_band"]
        ),
        "posterior_a_is_psd": cov_6x6_metrics(covs_tca["object_a"])["is_psd"],
        "posterior_b_is_psd": cov_6x6_metrics(covs_tca["object_b"])["is_psd"],
        "decision_logs": decision_logs,
    }


def run_retasking_policy_comparison(
    context: dict[str, Any] | None = None,
    policies: tuple[str, ...] = POLICIES,
    trial_idx: int = 0,
    experiment_seed: int = 70000,
    manoeuvre_object: str | None = None,
    ric_direction: str = "I",
    delta_v_m_s: float = 0.0,
    injection_offset_seconds: float = 300.0,
    max_observations: int | None = 6,
    slew_switch_cost_slots: int = 0,
    process_noise: ProcessNoiseConfig = ProcessNoiseConfig("zero"),
    pre_nis_threshold: float = DEFAULT_PRE_RETASK_WINDOW_THRESHOLD,
    force_false_anomaly_on: str | None = None,
) -> dict[str, Any]:
    """Compare all retasking policies on a single shared paired trial."""
    if context is None:
        context = _prepare_retasking_context()
    trial = build_paired_retasking_trial(
        context=context,
        trial_idx=trial_idx,
        experiment_seed=experiment_seed,
        manoeuvre_object=manoeuvre_object,
        ric_direction=ric_direction,
        delta_v_m_s=delta_v_m_s,
        injection_offset_seconds=injection_offset_seconds,
        pre_nis_threshold=pre_nis_threshold,
        force_false_anomaly_on=force_false_anomaly_on,
    )
    policy_results = {}
    for pol in policies:
        policy_results[pol] = _evaluate_policy_on_trial(
            context=context,
            trial=trial,
            policy=pol,
            process_noise=process_noise,
            max_observations=max_observations,
            slew_switch_cost_slots=slew_switch_cost_slots,
        )
    return {
        "simulation_label": SIMULATED_LABEL,
        "collision_probability_valid": False,
        "autonomous_collision_avoidance": False,
        "baseline_reconciliation": context["baseline_reconciliation"],
        "trial_summary": {
            "trial_idx": trial["trial_idx"],
            "true_miss_km": trial["true_miss_km"],
            "true_risk_band": trial["true_risk_band"],
            "object_a_anomaly_flagged": trial["objects"]["object_a"]["anomaly_flagged"],
            "object_b_anomaly_flagged": trial["objects"]["object_b"]["anomaly_flagged"],
        },
        "policies": policy_results,
    }


def run_retasking_monte_carlo(
    n_trials: int = 40,
    experiment_seed: int = 70000,
    policies: tuple[str, ...] = POLICIES,
    manoeuvre_object: str | None = None,
    ric_direction: str = "I",
    delta_v_m_s: float = 0.0,
    injection_offset_seconds: float = 300.0,
    max_observations: int | None = 6,
    slew_switch_cost_slots: int = 0,
    process_noise: ProcessNoiseConfig = ProcessNoiseConfig("zero"),
    pre_nis_threshold: float = DEFAULT_PRE_RETASK_WINDOW_THRESHOLD,
    force_false_anomaly_on: str | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run paired Monte Carlo policy comparison across identical truth, initial error, and noise."""
    if context is None:
        context = _prepare_retasking_context()

    per_policy: dict[str, list[dict[str, Any]]] = {pol: [] for pol in policies}
    anomaly_triggers = {"object_a": 0, "object_b": 0}
    true_flips = 0

    for idx in range(int(n_trials)):
        trial = build_paired_retasking_trial(
            context=context,
            trial_idx=idx,
            experiment_seed=experiment_seed,
            manoeuvre_object=manoeuvre_object,
            ric_direction=ric_direction,
            delta_v_m_s=delta_v_m_s,
            injection_offset_seconds=injection_offset_seconds,
            pre_nis_threshold=pre_nis_threshold,
            force_false_anomaly_on=force_false_anomaly_on,
        )
        if trial["objects"]["object_a"]["anomaly_flagged"]:
            anomaly_triggers["object_a"] += 1
        if trial["objects"]["object_b"]["anomaly_flagged"]:
            anomaly_triggers["object_b"] += 1
        if trial["true_risk_band"] != context["baseline_reconciliation"]["cowell_j2_risk_band"]:
            true_flips += 1

        for pol in policies:
            per_policy[pol].append(
                _evaluate_policy_on_trial(
                    context=context,
                    trial=trial,
                    policy=pol,
                    process_noise=process_noise,
                    max_observations=max_observations,
                    slew_switch_cost_slots=slew_switch_cost_slots,
                )
            )

    summary: dict[str, Any] = {}
    for pol in policies:
        runs = per_policy[pol]
        acc_count = sum(1 for r in runs if r["classification_correct"])
        acc_ci = wilson_confidence_interval(acc_count, int(n_trials))
        flip_resolved_count = sum(1 for r in runs if r["decision_flip_resolved"])
        summary[pol] = {
            "n_trials": int(n_trials),
            "classification_accuracy": float(acc_count / n_trials),
            "classification_accuracy_count": int(acc_count),
            "classification_accuracy_wilson_95ci": [round(acc_ci[0], 6), round(acc_ci[1], 6)],
            "decision_flips_present": int(true_flips),
            "decision_flips_resolved": int(flip_resolved_count),
            "decision_flip_resolution_rate": float(flip_resolved_count / true_flips) if true_flips > 0 else None,
            "mean_miss_abs_error_km": float(np.mean([r["miss_distance_abs_error_km"] for r in runs])),
            "median_miss_abs_error_km": float(np.median([r["miss_distance_abs_error_km"] for r in runs])),
            "mean_sigma_miss_tca_km": float(np.mean([r["sigma_miss_tca_km"] for r in runs])),
            "mean_tca_entropy_nats": float(np.mean([r["tca_category_entropy_nats"] for r in runs])),
            "mean_tca_boundary_ambiguity_b": float(np.mean([r["tca_boundary_ambiguity_b"] for r in runs])),
            "mean_obs_object_a": float(np.mean([r["obs_counts"]["object_a"] for r in runs])),
            "mean_obs_object_b": float(np.mean([r["obs_counts"]["object_b"] for r in runs])),
            "mean_total_observations": float(np.mean([r["total_observations"] for r in runs])),
            "all_posteriors_psd": bool(all(r["posterior_a_is_psd"] and r["posterior_b_is_psd"] for r in runs)),
        }

    return {
        "simulation_label": SIMULATED_LABEL,
        "collision_probability_valid": False,
        "autonomous_collision_avoidance": False,
        "scenario_config": {
            "n_trials": int(n_trials),
            "experiment_seed": int(experiment_seed),
            "manoeuvre_object": manoeuvre_object,
            "ric_direction": ric_direction,
            "delta_v_m_s": float(delta_v_m_s),
            "max_observations": max_observations,
            "slew_switch_cost_slots": int(slew_switch_cost_slots),
            "pre_nis_threshold": float(pre_nis_threshold),
            "force_false_anomaly_on": force_false_anomaly_on,
        },
        "baseline_reconciliation": context["baseline_reconciliation"],
        "pre_retask_anomaly_trigger_counts": anomaly_triggers,
        "policies": summary,
    }
