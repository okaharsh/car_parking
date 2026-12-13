"""Milestone 1 simulated baseline covariance, RIC<->TEME transformations,
and short-arc STM uncertainty propagation foundation.

IMPORTANT: OMM/TLE data provides NO covariance. All covariance matrices in this
module are explicitly labeled SIMULATED_BASELINE_COVARIANCE and must not be used
to claim operational collision probability (Pc).
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from backend.retasking.scenario import propagate_cowell_j2


# Assumed 1-sigma RIC standard deviations (km, km/s) per sensitivity profile.
# Velocity convention:
# - vel_ric_sigma_km_s represents INERTIAL velocity perturbations expressed in the
#   instantaneous RIC basis (Vallado/CCSDS RTN projection via blkdiag(Q, Q)), NOT
#   rotating-frame relative velocity derivatives.
# Correlation assumption:
# - Initial RIC covariance is diagonal (assumes uncorrelated position and velocity
#   errors at the anchor epoch). Real operational orbit-determination covariances
#   typically contain significant position-velocity correlations (e.g., R-I_dot and
#   I-R_dot orbital-energy/timing coupling); this simplification is preserved here
#   for transparent sensitivity analysis and must not be mistaken for operational Pc.
# Rationale for baseline:
# - In-track (I = 1.80 km) dominates GP/OMM catalog error due to unmodeled drag/SRP timing drift.
# - Radial (R = 0.40 km) is tightly constrained by orbital mean motion / semi-major axis.
# - Cross-track (C = 0.50 km) reflects orbit-plane orientation (inclination / RAAN) error.
# - Velocity sigmas follow LEO mean-motion coupling (n ~ 0.001 rad/s): dV_R ~ n * dI, dV_I ~ n * dR.
COVARIANCE_PROFILES: dict[str, dict[str, Any]] = {
    "tight": {
        "description": "Optimistic freshly-fit GP catalog uncertainty (low drag / recent tracking)",
        "pos_ric_sigma_km": (0.20, 0.80, 0.25),
        "vel_ric_sigma_km_s": (0.0008, 0.00025, 0.0003),
        "process_noise_pos_km": (0.01, 0.04, 0.01),
        "process_noise_vel_km_s": (4e-5, 2e-5, 2e-5),
    },
    "baseline": {
        "description": "Nominal simulated LEO debris GP baseline covariance (age-scaled)",
        "pos_ric_sigma_km": (0.40, 1.80, 0.50),
        "vel_ric_sigma_km_s": (0.0018, 0.0005, 0.0006),
        "process_noise_pos_km": (0.03, 0.12, 0.03),
        "process_noise_vel_km_s": (1e-4, 5e-5, 5e-5),
    },
    "conservative": {
        "description": "Conservative elevated GP uncertainty (high drag / older OMM epoch)",
        "pos_ric_sigma_km": (0.80, 3.60, 1.00),
        "vel_ric_sigma_km_s": (0.0036, 0.0010, 0.0012),
        "process_noise_pos_km": (0.06, 0.25, 0.06),
        "process_noise_vel_km_s": (2e-4, 1e-4, 1e-4),
    },
}


def ric_to_teme_matrix(pos_teme_km: np.ndarray | list[float], vel_teme_km_s: np.ndarray | list[float]) -> np.ndarray:
    """Return 3x3 orthogonal rotation matrix Q from RIC to TEME: v_TEME = Q @ v_RIC.

    RIC basis vectors in TEME:
    - R (Radial): unit vector along position r
    - C (Cross-track): unit vector along angular momentum h = r x v
    - I (In-track): C x R (completing right-handed triad, aligned with velocity for circular orbits)
    """
    r = np.asarray(pos_teme_km, dtype=np.float64)
    v = np.asarray(vel_teme_km_s, dtype=np.float64)
    r_norm = float(np.linalg.norm(r))
    if r_norm <= 0.0:
        raise ValueError("Position vector must be non-zero to define RIC frame")
    e_r = r / r_norm

    h = np.cross(r, v)
    h_norm = float(np.linalg.norm(h))
    if h_norm <= 0.0:
        raise ValueError("Angular momentum r x v must be non-zero to define RIC frame")
    e_c = h / h_norm
    e_i = np.cross(e_c, e_r)
    e_i = e_i / float(np.linalg.norm(e_i))

    # Columns are [e_R, e_I, e_C] expressed in TEME
    return np.column_stack((e_r, e_i, e_c))


def teme_to_ric_matrix(pos_teme_km: np.ndarray | list[float], vel_teme_km_s: np.ndarray | list[float]) -> np.ndarray:
    """Return 3x3 orthogonal rotation matrix Q^T from TEME to RIC: v_RIC = Q^T @ v_TEME."""
    return ric_to_teme_matrix(pos_teme_km, vel_teme_km_s).T


def _blkdiag_6x6(q_3x3: np.ndarray) -> np.ndarray:
    """6x6 orthogonal block-diagonal rotation for inertial state vectors in the RIC basis."""
    t = np.zeros((6, 6), dtype=np.float64)
    t[:3, :3] = q_3x3
    t[3:, 3:] = q_3x3
    return t


def _symmetrize(mat: np.ndarray) -> np.ndarray:
    return 0.5 * (mat + mat.T)


def transform_cov_ric_to_teme(
    cov_ric: np.ndarray,
    pos_teme_km: np.ndarray | list[float],
    vel_teme_km_s: np.ndarray | list[float],
) -> np.ndarray:
    """Transform 6x6 (or 3x3) covariance from RIC to TEME frame."""
    cov = np.asarray(cov_ric, dtype=np.float64)
    q = ric_to_teme_matrix(pos_teme_km, vel_teme_km_s)
    t = q if cov.shape == (3, 3) else _blkdiag_6x6(q)
    return _symmetrize(t @ cov @ t.T)


def transform_cov_teme_to_ric(
    cov_teme: np.ndarray,
    pos_teme_km: np.ndarray | list[float],
    vel_teme_km_s: np.ndarray | list[float],
) -> np.ndarray:
    """Transform 6x6 (or 3x3) covariance from TEME to RIC frame."""
    cov = np.asarray(cov_teme, dtype=np.float64)
    q_t = teme_to_ric_matrix(pos_teme_km, vel_teme_km_s)
    t = q_t if cov.shape == (3, 3) else _blkdiag_6x6(q_t)
    return _symmetrize(t @ cov @ t.T)


def cov_6x6_metrics(cov: np.ndarray) -> dict[str, Any]:
    """Inspect symmetry, eigenvalues (PSD check), position trace, and 1-sigma RSS."""
    mat = np.asarray(cov, dtype=np.float64)
    sym_err = float(np.max(np.abs(mat - mat.T)))
    eigvals = np.linalg.eigvalsh(_symmetrize(mat))
    min_eig = float(np.min(eigvals))
    pos_trace = float(np.trace(mat[:3, :3]))
    vel_trace = float(np.trace(mat[3:, 3:]))
    return {
        "symmetry_max_error": sym_err,
        "min_eigenvalue": min_eig,
        "is_psd": bool(min_eig >= -1e-12),
        "pos_trace_km2": pos_trace,
        "pos_rss_sigma_km": math.sqrt(max(0.0, pos_trace)),
        "vel_rss_sigma_km_s": math.sqrt(max(0.0, vel_trace)),
    }


class SimulatedCovarianceModel:
    """Explicitly labeled simulated covariance generator (NOT operational OMM covariance)."""

    def __init__(self, profile: str = "baseline") -> None:
        if profile not in COVARIANCE_PROFILES:
            raise ValueError(f"Unknown covariance profile {profile!r}; expected one of {list(COVARIANCE_PROFILES)}")
        self.profile = profile
        self.spec = COVARIANCE_PROFILES[profile]

    def build_ric_covariance(self, age_hours: float = 0.0) -> np.ndarray:
        """Build 6x6 diagonal RIC covariance scaled gently with OMM element age.

        Assumes uncorrelated initial position and velocity errors; vel_ric_sigma_km_s
        represents inertial velocity perturbations in the instantaneous RIC basis.
        """
        age = max(0.0, float(age_hours))
        age_scale = math.sqrt(1.0 + age / 24.0)
        pos_sig = np.array(self.spec["pos_ric_sigma_km"], dtype=np.float64) * age_scale
        vel_sig = np.array(self.spec["vel_ric_sigma_km_s"], dtype=np.float64) * age_scale
        diag_var = np.concatenate((pos_sig ** 2, vel_sig ** 2))
        return np.diag(diag_var)

    def build_teme_covariance(
        self,
        pos_teme_km: np.ndarray | list[float],
        vel_teme_km_s: np.ndarray | list[float],
        age_hours: float = 0.0,
    ) -> np.ndarray:
        p_ric = self.build_ric_covariance(age_hours=age_hours)
        return transform_cov_ric_to_teme(p_ric, pos_teme_km, vel_teme_km_s)

    def build_process_noise_ric(self, duration_seconds: float) -> np.ndarray:
        """Simple diagonal RIC process noise scaled linearly by propagation variance rate over 1h."""
        scale = max(0.0, float(duration_seconds) / 3600.0)
        q_pos = (np.array(self.spec["process_noise_pos_km"], dtype=np.float64) ** 2) * scale
        q_vel = (np.array(self.spec["process_noise_vel_km_s"], dtype=np.float64) ** 2) * scale
        return np.diag(np.concatenate((q_pos, q_vel)))


class UncertaintyPropagator:
    """Short-arc 6x6 TEME uncertainty propagator using numerical central-difference STM
    around Cowell two-body + J2 dynamics.
    """

    def __init__(self, cov_model: SimulatedCovarianceModel | None = None) -> None:
        self.cov_model = cov_model or SimulatedCovarianceModel("baseline")

    def compute_stm(
        self,
        state0_teme: np.ndarray | list[float],
        duration_seconds: float,
        delta_pos_km: float = 0.005,
        delta_vel_km_s: float = 5e-6,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Compute propagated nominal 6D state and 6x6 STM Phi(t1, t0) via central differences."""
        x0 = np.asarray(state0_teme, dtype=np.float64)
        x_nom = propagate_cowell_j2(x0, duration_seconds)
        if abs(duration_seconds) < 1e-12:
            return x_nom, np.eye(6, dtype=np.float64)

        phi = np.zeros((6, 6), dtype=np.float64)
        deltas = [delta_pos_km] * 3 + [delta_vel_km_s] * 3
        for col, eps in enumerate(deltas):
            e_col = np.zeros(6, dtype=np.float64)
            e_col[col] = eps
            x_plus = propagate_cowell_j2(x0 + e_col, duration_seconds)
            x_minus = propagate_cowell_j2(x0 - e_col, duration_seconds)
            phi[:, col] = (x_plus - x_minus) / (2.0 * eps)
        return x_nom, phi

    def propagate(
        self,
        state0_teme: np.ndarray | list[float],
        cov0_teme: np.ndarray,
        duration_seconds: float,
        include_process_noise: bool = True,
    ) -> dict[str, Any]:
        """Propagate (x0, P0) over duration_seconds in TEME and return posterior state, P, and metrics."""
        x_nom, phi = self.compute_stm(state0_teme, duration_seconds)
        p_prop = _symmetrize(phi @ np.asarray(cov0_teme, dtype=np.float64) @ phi.T)
        if include_process_noise and duration_seconds > 0:
            q_ric = self.cov_model.build_process_noise_ric(duration_seconds)
            q_teme = transform_cov_ric_to_teme(q_ric, x_nom[:3], x_nom[3:])
            p_prop = _symmetrize(p_prop + q_teme)

        return {
            "state_teme": x_nom,
            "covariance_teme": p_prop,
            "stm": phi,
            "stm_det": float(np.linalg.det(phi)),
            "metrics_teme": cov_6x6_metrics(p_prop),
            "metrics_ric": cov_6x6_metrics(transform_cov_teme_to_ric(p_prop, x_nom[:3], x_nom[3:])),
        }


def run_covariance_sensitivity_analysis(
    scenario: dict[str, Any],
    arc_minutes: float = 30.0,
    profiles: tuple[str, ...] = ("tight", "baseline", "conservative"),
) -> dict[str, Any]:
    """Evaluate miss-vector uncertainty across alternative simulated covariance assumptions."""
    from datetime import datetime, timedelta, timezone
    from backend.orbital.propagator import parse_epoch
    from backend.screening.conjunction import initialize_satellite, propagate_satrec

    event = scenario["event"]
    rec_a, rec_b = scenario["record_a"], scenario["record_b"]
    tca_utc = datetime.fromisoformat(event["tca_utc"].replace("Z", "+00:00")).astimezone(timezone.utc)
    arc_seconds = float(arc_minutes) * 60.0
    t_anchor = tca_utc - timedelta(seconds=arc_seconds)

    sat_a, sat_b = initialize_satellite(rec_a), initialize_satellite(rec_b)
    pa0, va0, _ = propagate_satrec(sat_a, t_anchor)
    pb0, vb0, _ = propagate_satrec(sat_b, t_anchor)
    xa0 = np.array(pa0 + va0, dtype=np.float64)
    xb0 = np.array(pb0 + vb0, dtype=np.float64)

    age_a = max(0.0, (t_anchor - parse_epoch(rec_a["EPOCH"])).total_seconds() / 3600.0)
    age_b = max(0.0, (t_anchor - parse_epoch(rec_b["EPOCH"])).total_seconds() / 3600.0)

    miss_vec = np.array(event["relative_position_teme_km"], dtype=np.float64)
    miss_km = float(np.linalg.norm(miss_vec))
    u_miss = miss_vec / miss_km if miss_km > 0 else np.array([1.0, 0.0, 0.0])

    results = {}
    for prof in profiles:
        model = SimulatedCovarianceModel(profile=prof)
        propagator = UncertaintyPropagator(cov_model=model)
        p_a0 = model.build_teme_covariance(xa0[:3], xa0[3:], age_hours=age_a)
        p_b0 = model.build_teme_covariance(xb0[:3], xb0[3:], age_hours=age_b)

        prop_a = propagator.propagate(xa0, p_a0, arc_seconds)
        prop_b = propagator.propagate(xb0, p_b0, arc_seconds)
        p_rel_tca = _symmetrize(prop_a["covariance_teme"][:3, :3] + prop_b["covariance_teme"][:3, :3])
        sigma_along_miss = math.sqrt(max(0.0, float(u_miss.T @ p_rel_tca @ u_miss)))
        margin_sigma = (miss_km - 5.0) / sigma_along_miss if sigma_along_miss > 0 else None

        results[prof] = {
            "covariance_source": "SIMULATED_BASELINE_COVARIANCE",
            "profile": prof,
            "description": model.spec["description"],
            "operational_covariance": False,
            "collision_probability_valid": False,
            "object_a_rss_tca_km": prop_a["metrics_teme"]["pos_rss_sigma_km"],
            "object_b_rss_tca_km": prop_b["metrics_teme"]["pos_rss_sigma_km"],
            "combined_miss_axis_sigma_km": sigma_along_miss,
            "miss_distance_km": miss_km,
            "distance_to_5km_boundary_in_sigmas": margin_sigma,
            "a_is_psd": prop_a["metrics_teme"]["is_psd"],
            "b_is_psd": prop_b["metrics_teme"]["is_psd"],
        }

    return {
        "disclaimer": "SIMULATED_BASELINE_COVARIANCE only; OMM provides no covariance and no Pc is calculated",
        "tca_utc": event["tca_utc"],
        "arc_minutes": float(arc_minutes),
        "profiles": results,
    }
