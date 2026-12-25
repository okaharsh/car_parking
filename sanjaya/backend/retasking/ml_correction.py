"""Phase 4: Physics-Informed ML Orbit Prediction Correction & Uncertainty-Aware Propagation.

SCIENTIFIC & PROVENANCE BOUNDARIES:
- PUBLIC: Real public CelesTrak OMM/TLE inputs.
- PREDICTED: SGP4, baseline Cowell+J2, and gated ML-corrected state predictions.
- SIMULATED: Higher-fidelity simulated reference propagator (Cowell + J2 + J3 + J4 + co-rotating
  exponential atmospheric drag) used ONLY to construct controlled training & evaluation targets.
- EVALUATION: Strictly disjoint held-out performance metrics vs SIMULATED reference trajectories.

INVARIANTS:
- Model disagreement (SGP4 vs Cowell+J2) is tracked separately and NEVER treated as true orbit error.
- Inference has zero access to future truth, simulator dynamics, or satellite NORAD identity shortcuts.
- Training scalers, Mahalanobis OOD statistics, and bootstrap ensemble weights are fitted strictly on
  the training partition; zero evaluation satellites or epochs enter training.
- Predictions use bounded gated residual correction: x_corr = x_base + g * dx_ml, falling back cleanly
  to the physical baseline (g = 0, fallback_to_baseline = True) whenever domain, OOD, epistemic, or
  physical energy constraints are violated.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Sequence

import numpy as np
from scipy.integrate import solve_ivp

from backend.orbital.propagator import load_catalogue
from backend.retasking.ekf import _symmetrize
from backend.retasking.scenario import (
    DEFAULT_SCENARIO_NORADS,
    DEFAULT_SCREEN_START_UTC,
    EARTH_J2,
    EARTH_MU_KM3_S2,
    WGS84_RE_KM,
    load_retasking_reference_pair,
    propagate_cowell_j2,
)
from backend.retasking.uncertainty import (
    SimulatedCovarianceModel,
    UncertaintyPropagator,
    cov_6x6_metrics,
    ric_to_teme_matrix,
    teme_to_ric_matrix,
)
from backend.screening.conjunction import initialize_satellite, propagate_satrec


EARTH_J3 = -2.53265648e-6
EARTH_J4 = -1.61962159e-6
EARTH_OMEGA_RAD_S = 7.2921150e-5

PROVENANCE_TAGS = ("PUBLIC", "PREDICTED", "SIMULATED", "EVALUATION")


@dataclass(frozen=True)
class MLCorrectionConfig:
    """Validated bounds, ridge regularization, ensemble, and uncertainty-gating configuration."""

    horizon_seconds_grid: tuple[float, ...] = (600.0, 1200.0, 1800.0, 3600.0, 5400.0)
    ensemble_size: int = 8
    ridge_alpha: float = 4.0
    min_altitude_km: float = 250.0
    max_altitude_km: float = 1800.0
    max_eccentricity: float = 0.25
    max_horizon_seconds: float = 7200.0
    ood_soft_quantile: float = 0.99
    ood_hard_multiplier: float = 1.75
    epistemic_ratio_cap: float = 0.85
    max_pos_correction_km: float = 5.0
    max_vel_correction_km_s: float = 0.01
    max_rel_energy_change: float = 2.0e-3
    min_active_gate: float = 0.05
    seed: int = 44000

    def __post_init__(self) -> None:
        if not self.horizon_seconds_grid:
            raise ValueError("horizon_seconds_grid must be non-empty")
        for h in self.horizon_seconds_grid:
            if isinstance(h, bool) or not math.isfinite(float(h)) or float(h) <= 0.0:
                raise ValueError("All horizon_seconds_grid entries must be finite > 0")
        for name, val, lo in (
            ("ensemble_size", self.ensemble_size, 3),
        ):
            if isinstance(val, bool) or int(val) < lo:
                raise ValueError(f"{name} must be integer >= {lo}")
        for name, val in (
            ("ridge_alpha", self.ridge_alpha),
            ("min_altitude_km", self.min_altitude_km),
            ("max_altitude_km", self.max_altitude_km),
            ("max_eccentricity", self.max_eccentricity),
            ("max_horizon_seconds", self.max_horizon_seconds),
            ("ood_hard_multiplier", self.ood_hard_multiplier),
            ("epistemic_ratio_cap", self.epistemic_ratio_cap),
            ("max_pos_correction_km", self.max_pos_correction_km),
            ("max_vel_correction_km_s", self.max_vel_correction_km_s),
            ("max_rel_energy_change", self.max_rel_energy_change),
        ):
            if isinstance(val, bool) or not math.isfinite(float(val)) or float(val) <= 0.0:
                raise ValueError(f"{name} must be finite > 0")
        if float(self.max_altitude_km) <= float(self.min_altitude_km):
            raise ValueError("max_altitude_km must be > min_altitude_km")
        if not (0.5 <= float(self.ood_soft_quantile) < 1.0):
            raise ValueError("ood_soft_quantile must lie in [0.5, 1.0)")
        if isinstance(self.seed, bool) or int(self.seed) < 0:
            raise ValueError("seed must be non-negative integer")

    def to_dict(self) -> dict[str, Any]:
        return {
            "horizon_seconds_grid": [float(h) for h in self.horizon_seconds_grid],
            "ensemble_size": int(self.ensemble_size),
            "ridge_alpha": float(self.ridge_alpha),
            "min_altitude_km": float(self.min_altitude_km),
            "max_altitude_km": float(self.max_altitude_km),
            "max_eccentricity": float(self.max_eccentricity),
            "max_horizon_seconds": float(self.max_horizon_seconds),
            "ood_soft_quantile": float(self.ood_soft_quantile),
            "ood_hard_multiplier": float(self.ood_hard_multiplier),
            "epistemic_ratio_cap": float(self.epistemic_ratio_cap),
            "max_pos_correction_km": float(self.max_pos_correction_km),
            "max_vel_correction_km_s": float(self.max_vel_correction_km_s),
            "max_rel_energy_change": float(self.max_rel_energy_change),
            "min_active_gate": float(self.min_active_gate),
            "seed": int(self.seed),
        }


def _exponential_density_kg_km3(alt_km: float) -> float:
    """Piecewise exponential LEO atmospheric density rho in kg/km^3 (standard CIRA-72 bands)."""
    # Piecewise (h0_km, rho0_kg_m3, scale_height_km) converted from kg/m^3 to kg/km^3 (* 1e9)
    bands = (
        (1000.0, 3.019e-15, 268.0),
        (750.0, 2.388e-14, 150.0),
        (600.0, 1.454e-13, 84.5),
        (500.0, 6.967e-13, 63.822),
        (400.0, 3.725e-12, 58.2),
        (300.0, 2.418e-11, 53.628),
        (200.0, 2.789e-10, 37.105),
        (0.0, 1.225, 8.5),
    )
    h = max(0.0, float(alt_km))
    for h0, rho0_m3, H_km in bands:
        if h >= h0:
            rho_m3 = rho0_m3 * math.exp(-(h - h0) / H_km)
            return float(rho_m3 * 1e9)
    return 0.0


def _effective_ballistic_km2_kg(bstar: float = 0.0) -> float:
    """Map public OMM BSTAR into physically bounded area-to-mass drag proxy (km^2 / kg)."""
    # Standard nominal LEO debris/sat Cd*A/m ~ 0.025 m^2/kg = 2.5e-8 km^2/kg, modulated smoothly by |B*|
    b_abs = min(0.02, max(0.0, abs(float(bstar))))
    cd_a_m_m2_kg = 0.022 + min(0.08, 120.0 * b_abs)
    return float(cd_a_m_m2_kg * 1e-6)


def _make_high_fidelity_rhs(bstar: float):
    """Build shared RHS closure for SIMULATED Cowell+J2+J3+J4+co-rotating drag truth."""
    ballistic_km2_kg = _effective_ballistic_km2_kg(bstar)
    re2 = WGS84_RE_KM * WGS84_RE_KM
    re3 = re2 * WGS84_RE_KM
    re4 = re2 * re2

    def _rhs(_t: float, y: np.ndarray) -> np.ndarray:
        x, yv, z, vx, vy, vz = y
        r2 = x * x + yv * yv + z * z
        r = math.sqrt(r2)
        r3 = r2 * r
        r5 = r3 * r2
        r7 = r5 * r2
        z_r = z / r
        z2_r2 = z_r * z_r

        ax = -EARTH_MU_KM3_S2 * x / r3
        ay = -EARTH_MU_KM3_S2 * yv / r3
        az = -EARTH_MU_KM3_S2 * z / r3

        c2 = 1.5 * EARTH_J2 * EARTH_MU_KM3_S2 * re2 / r5
        ax += c2 * x * (5.0 * z2_r2 - 1.0)
        ay += c2 * yv * (5.0 * z2_r2 - 1.0)
        az += c2 * z * (5.0 * z2_r2 - 3.0)

        c3 = 0.5 * EARTH_J3 * EARTH_MU_KM3_S2 * re3 / r7
        ax += c3 * 5.0 * x * (7.0 * z2_r2 * z_r - 3.0 * z_r)
        ay += c3 * 5.0 * yv * (7.0 * z2_r2 * z_r - 3.0 * z_r)
        az += c3 * (35.0 * z2_r2 * z2_r2 - 30.0 * z2_r2 + 3.0) * r

        c4 = (5.0 / 8.0) * EARTH_J4 * EARTH_MU_KM3_S2 * re4 / (r7 * r2)
        ax += c4 * x * (3.0 - 42.0 * z2_r2 + 63.0 * z2_r2 * z2_r2) * r2
        ay += c4 * yv * (3.0 - 42.0 * z2_r2 + 63.0 * z2_r2 * z2_r2) * r2
        az += c4 * z * (15.0 - 70.0 * z2_r2 + 63.0 * z2_r2 * z2_r2) * r2

        alt_km = r - WGS84_RE_KM
        if alt_km < 1200.0:
            rho_kg_km3 = _exponential_density_kg_km3(alt_km)
            vr_x = vx + EARTH_OMEGA_RAD_S * yv
            vr_y = vy - EARTH_OMEGA_RAD_S * x
            vr_z = vz
            v_rel = math.sqrt(vr_x * vr_x + vr_y * vr_y + vr_z * vr_z)
            drag_fac = -0.5 * ballistic_km2_kg * rho_kg_km3 * v_rel
            ax += drag_fac * vr_x
            ay += drag_fac * vr_y
            az += drag_fac * vr_z

        return np.array([vx, vy, vz, ax, ay, az], dtype=np.float64)

    return _rhs


def propagate_high_fidelity_simulated(
    state_6d: Sequence[float] | np.ndarray,
    duration_seconds: float,
    *,
    bstar: float = 0.0,
    rtol: float = 1e-11,
    atol: float = 1e-13,
) -> np.ndarray:
    """SIMULATED reference truth propagator: Cowell + J2 + J3 + J4 + co-rotating exponential drag.

    Strictly synthetic reference physics for controlled dataset generation and offline
    EVALUATION; NEVER claimed to reproduce true space environment / operational ephemerides.
    """
    y0 = np.asarray(state_6d, dtype=np.float64)
    if y0.shape != (6,) or not np.all(np.isfinite(y0)):
        raise ValueError("state_6d must be finite 6D TEME state")
    dt = float(duration_seconds)
    if abs(dt) < 1e-12:
        return y0.copy()

    sol = solve_ivp(_make_high_fidelity_rhs(bstar), (0.0, dt), y0, method="DOP853", rtol=rtol, atol=atol)
    if not sol.success:
        raise RuntimeError(f"Simulated high-fidelity propagation failed: {sol.message}")
    return sol.y[:, -1].copy()


def _orbital_elements_diagnostics(state_6d: np.ndarray) -> dict[str, float]:
    """Compute causal physical orbital invariants (altitude, speed, energy, h, ecc, inc)."""
    r_vec = np.asarray(state_6d[:3], dtype=np.float64)
    v_vec = np.asarray(state_6d[3:], dtype=np.float64)
    r = float(np.linalg.norm(r_vec))
    v = float(np.linalg.norm(v_vec))
    h_vec = np.cross(r_vec, v_vec)
    h_norm = float(np.linalg.norm(h_vec))
    energy = 0.5 * v * v - EARTH_MU_KM3_S2 / max(1e-6, r)
    e_vec = np.cross(v_vec, h_vec) / EARTH_MU_KM3_S2 - r_vec / max(1e-6, r)
    ecc = float(np.linalg.norm(e_vec))
    cos_inc = max(-1.0, min(1.0, float(h_vec[2]) / max(1e-9, h_norm)))
    inc = math.acos(cos_inc)
    # Semi-major axis & mean motion for elliptical bound orbits
    if energy < -1e-6:
        a_km = -EARTH_MU_KM3_S2 / (2.0 * energy)
        n_rad_s = math.sqrt(EARTH_MU_KM3_S2 / (max(1000.0, a_km) ** 3))
    else:
        a_km = 42000.0
        n_rad_s = 1e-4
    return {
        "r_km": r,
        "alt_km": r - WGS84_RE_KM,
        "v_km_s": v,
        "radial_vel_km_s": float(np.dot(r_vec / max(1e-6, r), v_vec)),
        "energy_km2_s2": energy,
        "h_norm_km2_s": h_norm,
        "eccentricity": ecc,
        "inclination_rad": inc,
        "sin_lat": float(r_vec[2] / max(1e-6, r)),
        "mean_motion_rad_s": n_rad_s,
    }


def extract_physics_informed_features(
    state0_teme: Sequence[float] | np.ndarray,
    dt_seconds: float,
    *,
    bstar: float = 0.0,
) -> tuple[np.ndarray, dict[str, float]]:
    """Build strictly causal, identity-free physics-informed basis features (no NORAD ID or truth).

    Features encode orbital energy/drag scale, zonal J2/J3/J4 inclination couplings,
    horizon scaling (dt, dt^2), and short-period orbital harmonics n*dt, 2*n*dt.
    """
    x0 = np.asarray(state0_teme, dtype=np.float64)
    if x0.shape != (6,) or not np.all(np.isfinite(x0)):
        raise ValueError("state0_teme must have shape (6,) with finite entries")
    dt = float(dt_seconds)
    if not math.isfinite(dt) or dt < 0.0:
        raise ValueError("dt_seconds must be finite and >= 0")

    el = _orbital_elements_diagnostics(x0)
    alt = el["alt_km"]
    inc = el["inclination_rad"]
    sin_i = math.sin(inc)
    cos_i = math.cos(inc)
    sin2_i = sin_i * sin_i
    dt_h = dt / 3600.0
    dt_h2 = dt_h * dt_h
    phase = el["mean_motion_rad_s"] * dt
    b_eff = _effective_ballistic_km2_kg(bstar) * 1e6  # O(0.02..0.1) scale
    log_rho = math.log10(max(1e-18, _exponential_density_kg_km3(alt) * 1e-9))

    # Physics-informed basis vector including drag-horizon and zonal J2/J3/J4 orbital-phase couplings
    vz_norm = float(x0[5] / max(1e-6, el["v_km_s"]))
    z_norm = el["sin_lat"]
    feat = np.array(
        [
            (alt - 600.0) / 300.0,
            math.exp(-(max(150.0, alt) - 450.0) / 75.0),
            (log_rho + 13.0) / 3.0,
            b_eff,
            b_eff * dt_h2 * math.exp(-(max(150.0, alt) - 450.0) / 75.0),
            el["eccentricity"],
            sin_i,
            cos_i,
            sin2_i,
            z_norm,
            z_norm * z_norm,
            vz_norm,
            el["radial_vel_km_s"],
            (el["v_km_s"] - 7.5) / 0.5,
            dt_h,
            dt_h2,
            dt_h * sin2_i,
            dt_h * z_norm,
            dt_h * vz_norm,
            dt_h * el["eccentricity"],
            math.sin(phase),
            math.cos(phase),
            math.sin(2.0 * phase),
            math.cos(2.0 * phase),
            z_norm * math.sin(phase),
            z_norm * math.cos(phase),
            vz_norm * math.sin(phase),
            vz_norm * math.cos(phase),
            dt_h * math.sin(phase),
            dt_h * math.cos(phase),
            dt_h * sin_i * math.cos(phase),
        ],
        dtype=np.float64,
    )
    return feat, {**el, "bstar": float(bstar)}


def _build_disjoint_splits(
    records: Sequence[dict[str, Any]],
    *,
    seed: int = 44000,
    n_train: int = 24,
    n_val: int = 6,
    n_eval: int = 10,
    reserve_eval_norads: tuple[int, ...] = DEFAULT_SCENARIO_NORADS,
) -> dict[str, Any]:
    """Deterministically partition valid LEO catalogue records with ZERO NORAD overlap across splits."""
    eligible: list[dict[str, Any]] = []
    ood_records: list[dict[str, Any]] = []
    seen_norads: set[int] = set()

    for rec in records:
        try:
            nid = int(rec["NORAD_CAT_ID"])
            if nid in seen_norads:
                continue
            mm = float(rec["MEAN_MOTION"])
            ecc = float(rec["ECCENTRICITY"])
            sat = initialize_satellite(rec)
            p0, v0, err = propagate_satrec(sat, DEFAULT_SCREEN_START_UTC)
            if err != 0:
                continue
            r0 = float(np.linalg.norm(p0))
            alt0 = r0 - WGS84_RE_KM
            seen_norads.add(nid)
            if 280.0 <= alt0 <= 1450.0 and mm >= 12.0 and ecc <= 0.18:
                eligible.append(rec)
            elif alt0 > 2000.0 or mm < 4.0:
                ood_records.append(rec)
        except Exception:
            continue

    rng = np.random.default_rng(int(seed))
    reserved = [r for r in eligible if int(r["NORAD_CAT_ID"]) in set(reserve_eval_norads)]
    pool = [r for r in eligible if int(r["NORAD_CAT_ID"]) not in set(reserve_eval_norads)]
    perm = rng.permutation(len(pool))
    shuffled = [pool[int(idx)] for idx in perm]

    # Adjust gracefully if a compact test catalogue is passed
    tot = len(shuffled)
    tr_end = min(int(n_train), max(2, int(round(0.6 * tot))))
    va_end = min(tr_end + int(n_val), max(tr_end + 1, int(round(0.8 * tot))))
    train_recs = shuffled[:tr_end]
    val_recs = shuffled[tr_end:va_end]
    eval_tail = shuffled[va_end : va_end + int(n_eval)]
    # Always place reserved reference scenario objects strictly in held-out evaluation
    eval_recs = reserved + eval_tail
    if not val_recs and len(train_recs) >= 3:
        val_recs = [train_recs.pop()]
    if not eval_recs and len(train_recs) >= 3:
        eval_recs = [train_recs.pop()]

    train_ids = {int(r["NORAD_CAT_ID"]) for r in train_recs}
    val_ids = {int(r["NORAD_CAT_ID"]) for r in val_recs}
    eval_ids = {int(r["NORAD_CAT_ID"]) for r in eval_recs}
    if (train_ids & eval_ids) or (train_ids & val_ids) or (val_ids & eval_ids):
        raise RuntimeError("Dataset split contamination detected across train/val/eval NORAD IDs")

    return {
        "train_records": train_recs,
        "val_records": val_recs,
        "eval_records": eval_recs,
        "ood_records": ood_records[:4],
        "train_norad_ids": sorted(train_ids),
        "val_norad_ids": sorted(val_ids),
        "eval_norad_ids": sorted(eval_ids),
    }


def _generate_split_samples(
    records: Sequence[dict[str, Any]],
    *,
    horizons_s: Sequence[float],
    anchor_utc: datetime = DEFAULT_SCREEN_START_UTC,
    split_name: str = "EVALUATION",
) -> list[dict[str, Any]]:
    """Generate (x0, dt, features, baseline Cowell+J2, SGP4, SIMULATED high-fi target RIC residual)."""
    samples: list[dict[str, Any]] = []
    t_grid = np.sort(np.unique(np.asarray(horizons_s, dtype=np.float64)))
    for rec in records:
        sat = initialize_satellite(rec)
        p0, v0, err0 = propagate_satrec(sat, anchor_utc)
        if err0 != 0:
            continue
        x0 = np.array(p0 + v0, dtype=np.float64)
        bstar = float(rec.get("BSTAR") or 0.0)
        nid = int(rec["NORAD_CAT_ID"])

        # Integrate once up to max horizon with dense t_eval for baseline Cowell+J2 and SIMULATED reference
        from backend.retasking.anomaly import propagate_cowell_j2_grid

        base_grid = propagate_cowell_j2_grid(x0, np.concatenate(([0.0], t_grid)), rtol=1e-11, atol=1e-13)[1:]

        sol_hi = solve_ivp(
            _make_high_fidelity_rhs(bstar),
            (0.0, float(t_grid[-1])),
            x0,
            method="DOP853",
            t_eval=t_grid,
            rtol=1e-11,
            atol=1e-13,
        )
        if not sol_hi.success:
            continue
        ref_grid = sol_hi.y.T

        for idx_h, dt_s in enumerate(t_grid):
            dt = float(dt_s)
            t_target = anchor_utc + timedelta(seconds=dt)
            p_sgp4, v_sgp4, err_sgp4 = propagate_satrec(sat, t_target)
            if err_sgp4 != 0:
                continue
            x_sgp4 = np.array(p_sgp4 + v_sgp4, dtype=np.float64)
            x_base = base_grid[idx_h].copy()
            x_ref = ref_grid[idx_h].copy()

            q_t2r = teme_to_ric_matrix(x_base[:3], x_base[3:])
            dr_ric = q_t2r @ (x_ref[:3] - x_base[:3])
            dv_ric = q_t2r @ (x_ref[3:] - x_base[3:])
            target_ric = np.concatenate((dr_ric, dv_ric))

            sgp4_cowell_diff_km = float(np.linalg.norm(x_sgp4[:3] - x_base[:3]))
            feat, el_meta = extract_physics_informed_features(x0, dt, bstar=bstar)
            samples.append({
                "split_name": split_name,
                "norad_cat_id": nid,
                "object_name": str(rec.get("OBJECT_NAME") or f"NORAD-{nid}"),
                "bstar": bstar,
                "dt_seconds": dt,
                "x0_teme": x0,
                "x_base_teme": x_base,
                "x_sgp4_teme": x_sgp4,
                "x_ref_simulated_teme": x_ref,
                "target_ric": target_ric,
                "features": feat,
                "altitude_km": el_meta["alt_km"],
                "eccentricity": el_meta["eccentricity"],
                "sgp4_cowell_disagreement_km": sgp4_cowell_diff_km,
            })
    return samples


class PhysicsInformedMLCorrector:
    """Uncertainty-aware bootstrap ridge residual corrector in baseline local RIC frame."""

    def __init__(self, config: MLCorrectionConfig = MLCorrectionConfig()) -> None:
        self.config = config
        self._fitted: bool = False
        self._feat_mean: np.ndarray | None = None
        self._feat_std: np.ndarray | None = None
        self._ood_cov_inv: np.ndarray | None = None
        self._ood_soft_thr: float = 0.0
        self._ood_hard_thr: float = 0.0
        self._weights: list[np.ndarray] = []  # each (D + 1, 6)
        self._val_residual_floor_ric: np.ndarray = np.array([0.05, 0.15, 0.05, 1e-4, 2e-4, 1e-4], dtype=np.float64)
        self._train_norad_ids: list[int] = []
        self._val_norad_ids: list[int] = []
        self._eval_norad_ids: list[int] = []
        self._train_sample_count: int = 0
        self._val_sample_count: int = 0
        self._trained_at_utc: str | None = None

    @property
    def is_fitted(self) -> bool:
        return self._fitted

    def fit_from_samples(
        self,
        train_samples: Sequence[Mapping[str, Any]],
        val_samples: Sequence[Mapping[str, Any]] | None = None,
        *,
        train_norad_ids: Sequence[int] = (),
        val_norad_ids: Sequence[int] = (),
        eval_norad_ids: Sequence[int] = (),
    ) -> dict[str, Any]:
        """Fit scaler, Mahalanobis OOD metric, and bootstrap ensemble STRICTLY on train_samples."""
        if len(train_samples) < 4:
            raise ValueError("Need at least 4 training samples to fit physics-informed residual ensemble")

        # Strict isolation assertion: never allow declared eval NORADs into train set
        train_ids_seen = {int(s["norad_cat_id"]) for s in train_samples if "norad_cat_id" in s}
        declared_eval = {int(x) for x in eval_norad_ids}
        if train_ids_seen & declared_eval:
            raise RuntimeError(f"Train/eval contamination detected: {sorted(train_ids_seen & declared_eval)}")

        x_mat = np.vstack([np.asarray(s["features"], dtype=np.float64) for s in train_samples])
        y_mat = np.vstack([np.asarray(s["target_ric"], dtype=np.float64) for s in train_samples])
        n_tr, d_feat = x_mat.shape

        # Standardize strictly from training distribution
        feat_mean = np.mean(x_mat, axis=0)
        feat_std = np.std(x_mat, axis=0)
        feat_std = np.where(feat_std < 1e-8, 1.0, feat_std)
        z_mat = (x_mat - feat_mean[None, :]) / feat_std[None, :]

        # Regularized Mahalanobis OOD covariance in standardized feature space
        cov_z = (z_mat.T @ z_mat) / max(1, n_tr - 1) + 0.15 * np.eye(d_feat, dtype=np.float64)
        cov_z_inv = np.linalg.inv(0.5 * (cov_z + cov_z.T))
        train_dists = np.array([math.sqrt(max(0.0, float(z @ cov_z_inv @ z))) for z in z_mat], dtype=np.float64)
        soft_thr = float(np.quantile(train_dists, float(self.config.ood_soft_quantile)) * 1.15)
        hard_thr = float(max(soft_thr + 1.5, soft_thr * float(self.config.ood_hard_multiplier)))

        # Fit M bootstrap Ridge models on augmented design matrix [1, z]
        rng = np.random.default_rng(int(self.config.seed))
        reg = np.eye(d_feat + 1, dtype=np.float64) * float(self.config.ridge_alpha)
        reg[0, 0] = 1e-6  # Do not shrink bias heavily

        weights: list[np.ndarray] = []
        for m in range(int(self.config.ensemble_size)):
            idx = np.arange(n_tr) if m == 0 else rng.integers(0, n_tr, size=n_tr)
            z_b = np.hstack((np.ones((len(idx), 1), dtype=np.float64), z_mat[idx]))
            y_b = y_mat[idx]
            lhs = z_b.T @ z_b + reg
            rhs = z_b.T @ y_b
            w_m = np.linalg.solve(lhs, rhs)
            weights.append(w_m)

        self._feat_mean = feat_mean
        self._feat_std = feat_std
        self._ood_cov_inv = cov_z_inv
        self._ood_soft_thr = soft_thr
        self._ood_hard_thr = hard_thr
        self._weights = weights
        self._train_norad_ids = sorted(int(x) for x in (train_norad_ids or train_ids_seen))
        self._val_norad_ids = sorted(int(x) for x in val_norad_ids)
        self._eval_norad_ids = sorted(int(x) for x in eval_norad_ids)
        self._train_sample_count = int(n_tr)
        self._val_sample_count = int(len(val_samples)) if val_samples else 0
        self._trained_at_utc = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        self._fitted = True

        # Optional validation residual floor calibration ONLY from disjoint validation samples
        if val_samples:
            val_errs = []
            for vs in val_samples:
                pred = self.predict_state_correction(
                    x0_teme=vs["x0_teme"],
                    dt_seconds=vs["dt_seconds"],
                    bstar=float(vs.get("bstar") or 0.0),
                    baseline_state_teme=vs["x_base_teme"],
                )
                val_errs.append(np.abs(np.asarray(vs["target_ric"], dtype=np.float64) - np.asarray(pred["gated_residual_ric"], dtype=np.float64)))
            self._val_residual_floor_ric = np.maximum(
                np.array([0.02, 0.04, 0.02, 2e-5, 4e-5, 2e-5], dtype=np.float64),
                np.percentile(np.vstack(val_errs), 68, axis=0),
            )

        return {
            "fitted": True,
            "provenance": "EVALUATION",
            "train_sample_count": self._train_sample_count,
            "val_sample_count": self._val_sample_count,
            "train_norad_count": len(self._train_norad_ids),
            "val_norad_count": len(self._val_norad_ids),
            "eval_norad_count": len(self._eval_norad_ids),
            "ood_soft_threshold": round(self._ood_soft_thr, 4),
            "ood_hard_threshold": round(self._ood_hard_thr, 4),
            "trained_at_utc": self._trained_at_utc,
        }

    def predict_state_correction(
        self,
        *,
        x0_teme: Sequence[float] | np.ndarray,
        dt_seconds: float,
        bstar: float = 0.0,
        baseline_state_teme: Sequence[float] | np.ndarray | None = None,
        baseline_cov_teme: Sequence[Sequence[float]] | np.ndarray | None = None,
    ) -> dict[str, Any]:
        """Predict uncertainty-aware gated ML residual correction with automatic physical fallback."""
        if not self._fitted or self._feat_mean is None or self._feat_std is None or self._ood_cov_inv is None:
            raise RuntimeError("PhysicsInformedMLCorrector must be trained before inference")

        x0 = np.asarray(x0_teme, dtype=np.float64)
        dt = float(dt_seconds)
        x_base = (
            np.asarray(baseline_state_teme, dtype=np.float64).copy()
            if baseline_state_teme is not None
            else propagate_cowell_j2(x0, dt)
        )
        p_base: np.ndarray | None = None
        if baseline_cov_teme is not None:
            p_base = _symmetrize(np.asarray(baseline_cov_teme, dtype=np.float64))

        feat, meta = extract_physics_informed_features(x0, dt, bstar=bstar)
        z = (feat - self._feat_mean) / self._feat_std
        d_m = float(math.sqrt(max(0.0, float(z @ self._ood_cov_inv @ z))))

        z_aug = np.concatenate(([1.0], z))
        ens_preds = np.vstack([z_aug @ w for w in self._weights])  # (M, 6)
        mu_ric = np.mean(ens_preds, axis=0)
        sigma_ric = np.std(ens_preds, axis=0, ddof=1)

        # Evaluate physical validity & uncertainty gating criteria
        fallback_reasons: list[str] = []
        alt0 = float(meta["alt_km"])
        ecc0 = float(meta["eccentricity"])

        if not (self.config.min_altitude_km <= alt0 <= self.config.max_altitude_km):
            fallback_reasons.append(f"ALTITUDE_OOD ({alt0:.1f} km outside [{self.config.min_altitude_km}, {self.config.max_altitude_km}])")
        if ecc0 > self.config.max_eccentricity:
            fallback_reasons.append(f"ECCENTRICITY_OOD ({ecc0:.3f} > {self.config.max_eccentricity})")
        if dt <= 0.0 or dt > self.config.max_horizon_seconds:
            fallback_reasons.append(f"HORIZON_OOD ({dt:.0f}s outside (0, {self.config.max_horizon_seconds:.0f}s])")
        if d_m >= self._ood_hard_thr:
            fallback_reasons.append(f"MAHALANOBIS_OOD (d_M={d_m:.2f} >= {self._ood_hard_thr:.2f})")

        pos_norm = float(np.linalg.norm(mu_ric[:3]))
        vel_norm = float(np.linalg.norm(mu_ric[3:]))
        epistemic_pos_sigma = float(np.linalg.norm(sigma_ric[:3]))
        epistemic_vel_sigma = float(np.linalg.norm(sigma_ric[3:]))
        epistemic_ratio = epistemic_pos_sigma / max(0.05, pos_norm)

        # Compute smooth gate weights
        if fallback_reasons:
            g_ood = 0.0
        elif d_m <= self._ood_soft_thr:
            g_ood = 1.0
        else:
            frac = (d_m - self._ood_soft_thr) / max(1e-6, self._ood_hard_thr - self._ood_soft_thr)
            g_ood = 0.5 * (1.0 + math.cos(math.pi * min(1.0, max(0.0, frac))))

        if epistemic_ratio > float(self.config.epistemic_ratio_cap):
            g_epist = 0.0
            fallback_reasons.append(f"HIGH_EPISTEMIC_UNCERTAINTY (ratio={epistemic_ratio:.2f})")
        else:
            g_epist = 1.0 - 0.5 * (epistemic_ratio / float(self.config.epistemic_ratio_cap)) ** 2

        g_mag = min(
            1.0,
            float(self.config.max_pos_correction_km) / max(1e-9, pos_norm),
            float(self.config.max_vel_correction_km_s) / max(1e-12, vel_norm),
        )
        gate_weight = float(g_ood * g_epist * g_mag)

        q_r2t = ric_to_teme_matrix(x_base[:3], x_base[3:])
        dx_teme = np.concatenate((q_r2t @ mu_ric[:3], q_r2t @ mu_ric[3:]))
        x_corr = x_base + gate_weight * dx_teme

        # Physical energy & minimum radius guard on corrected prediction
        el_base = _orbital_elements_diagnostics(x_base)
        el_corr = _orbital_elements_diagnostics(x_corr)
        rel_e_change = abs(el_corr["energy_km2_s2"] - el_base["energy_km2_s2"]) / max(1e-6, abs(el_base["energy_km2_s2"]))
        if el_corr["energy_km2_s2"] >= -1e-6 or el_corr["alt_km"] < 120.0:
            gate_weight = 0.0
            fallback_reasons.append("UNPHYSICAL_CORRECTION_ORBIT")
        elif rel_e_change > float(self.config.max_rel_energy_change):
            gate_weight = 0.0
            fallback_reasons.append(f"ENERGY_BOUND_EXCEEDED (rel_dE={rel_e_change:.2e})")

        if gate_weight < float(self.config.min_active_gate):
            gate_weight = 0.0
            if not fallback_reasons:
                fallback_reasons.append("GATE_BELOW_MINIMUM_THRESHOLD")

        fallback_active = bool(gate_weight == 0.0)
        gated_ric = (gate_weight * mu_ric) if not fallback_active else np.zeros(6, dtype=np.float64)
        gated_teme = (gate_weight * dx_teme) if not fallback_active else np.zeros(6, dtype=np.float64)
        x_final = x_base.copy() if fallback_active else (x_base + gated_teme)

        # Uncertainty-aware covariance: add epistemic variance scaled by g^2 onto baseline covariance
        p_corr: np.ndarray | None = None
        cov_metrics: dict[str, Any] | None = None
        if p_base is not None:
            if fallback_active:
                p_corr = p_base.copy()
            else:
                q_r2t_6 = np.zeros((6, 6), dtype=np.float64)
                q_r2t_6[:3, :3] = q_r2t
                q_r2t_6[3:, 3:] = q_r2t
                ml_var_ric = (gate_weight ** 2) * (sigma_ric ** 2 + 0.25 * (self._val_residual_floor_ric ** 2))
                p_ml_teme = q_r2t_6 @ np.diag(ml_var_ric) @ q_r2t_6.T
                p_corr = _symmetrize(p_base + p_ml_teme)
            cov_metrics = cov_6x6_metrics(p_corr)

        return {
            "provenance": "PREDICTED",
            "baseline_state_teme": x_base,
            "corrected_state_teme": x_final,
            "raw_ml_residual_ric": mu_ric,
            "gated_residual_ric": gated_ric,
            "gated_residual_teme": gated_teme,
            "epistemic_sigma_ric": sigma_ric,
            "epistemic_pos_sigma_km": epistemic_pos_sigma,
            "epistemic_vel_sigma_km_s": epistemic_vel_sigma,
            "epistemic_ratio": epistemic_ratio,
            "mahalanobis_ood_distance": d_m,
            "ood_soft_threshold": self._ood_soft_thr,
            "ood_hard_threshold": self._ood_hard_thr,
            "gate_weight": gate_weight,
            "fallback_to_baseline": fallback_active,
            "fallback_reasons": fallback_reasons,
            "relative_energy_change": rel_e_change if not fallback_active else 0.0,
            "corrected_cov_teme": p_corr,
            "cov_metrics_teme": cov_metrics,
        }


def train_and_evaluate_ml_corrector(
    *,
    records: Sequence[dict[str, Any]] | None = None,
    config: MLCorrectionConfig = MLCorrectionConfig(),
    anchor_utc: datetime = DEFAULT_SCREEN_START_UTC,
) -> dict[str, Any]:
    """End-to-end strictly isolated training, held-out evaluation, and OOD fallback verification."""
    t0 = time.perf_counter()
    if records is None:
        try:
            records = load_catalogue()
        except Exception:
            records = load_retasking_reference_pair()

    splits = _build_disjoint_splits(
        records,
        seed=config.seed,
        n_train=24,
        n_val=6,
        n_eval=10,
    )
    train_samples = _generate_split_samples(
        splits["train_records"],
        horizons_s=config.horizon_seconds_grid,
        anchor_utc=anchor_utc,
        split_name="TRAIN",
    )
    val_samples = _generate_split_samples(
        splits["val_records"],
        horizons_s=config.horizon_seconds_grid,
        anchor_utc=anchor_utc,
        split_name="VALIDATION",
    )
    eval_samples = _generate_split_samples(
        splits["eval_records"],
        horizons_s=config.horizon_seconds_grid,
        anchor_utc=anchor_utc,
        split_name="EVALUATION",
    )

    corrector = PhysicsInformedMLCorrector(config=config)
    train_summary = corrector.fit_from_samples(
        train_samples,
        val_samples,
        train_norad_ids=splits["train_norad_ids"],
        val_norad_ids=splits["val_norad_ids"],
        eval_norad_ids=splits["eval_norad_ids"],
    )

    # Strictly disjoint EVALUATION against SIMULATED high-fidelity reference trajectories
    cov_model = SimulatedCovarianceModel("baseline")
    propagator = UncertaintyPropagator(cov_model=cov_model)
    base_pos_errs: list[float] = []
    corr_pos_errs: list[float] = []
    base_vel_errs: list[float] = []
    corr_vel_errs: list[float] = []
    sgp4_cowell_diffs: list[float] = []
    gates: list[float] = []
    fallbacks = 0
    all_psd = True
    nees_list: list[float] = []
    per_sample_preview: list[dict[str, Any]] = []

    for es in eval_samples:
        p0_cov = cov_model.build_teme_covariance(es["x0_teme"][:3], es["x0_teme"][3:], age_hours=6.0)
        p_prop = propagator.propagate(es["x0_teme"], p0_cov, es["dt_seconds"])["covariance_teme"]
        pred = corrector.predict_state_correction(
            x0_teme=es["x0_teme"],
            dt_seconds=es["dt_seconds"],
            bstar=es["bstar"],
            baseline_state_teme=es["x_base_teme"],
            baseline_cov_teme=p_prop,
        )
        x_ref = es["x_ref_simulated_teme"]
        x_base = pred["baseline_state_teme"]
        x_corr = pred["corrected_state_teme"]

        b_pos = float(np.linalg.norm(x_base[:3] - x_ref[:3]))
        c_pos = float(np.linalg.norm(x_corr[:3] - x_ref[:3]))
        b_vel = float(np.linalg.norm(x_base[3:] - x_ref[3:]))
        c_vel = float(np.linalg.norm(x_corr[3:] - x_ref[3:]))
        base_pos_errs.append(b_pos)
        corr_pos_errs.append(c_pos)
        base_vel_errs.append(b_vel)
        corr_vel_errs.append(c_vel)
        sgp4_cowell_diffs.append(float(es["sgp4_cowell_disagreement_km"]))
        gates.append(float(pred["gate_weight"]))
        if pred["fallback_to_baseline"]:
            fallbacks += 1
        if pred["cov_metrics_teme"] is not None and not pred["cov_metrics_teme"]["is_psd"]:
            all_psd = False
        err6 = x_corr - x_ref
        if pred["corrected_cov_teme"] is not None:
            try:
                nees_list.append(float(err6.T @ np.linalg.solve(pred["corrected_cov_teme"], err6)))
            except np.linalg.LinAlgError:
                pass

        if len(per_sample_preview) < 15:
            per_sample_preview.append({
                "norad_cat_id": es["norad_cat_id"],
                "object_name": es["object_name"],
                "dt_seconds": es["dt_seconds"],
                "altitude_km": round(float(es["altitude_km"]), 2),
                "baseline_pos_err_km": round(b_pos, 5),
                "corrected_pos_err_km": round(c_pos, 5),
                "sgp4_cowell_disagreement_km": round(float(es["sgp4_cowell_disagreement_km"]), 5),
                "gate_weight": round(float(pred["gate_weight"]), 4),
                "fallback_to_baseline": bool(pred["fallback_to_baseline"]),
                "epistemic_pos_sigma_km": round(float(pred["epistemic_pos_sigma_km"]), 5),
                "mahalanobis_ood": round(float(pred["mahalanobis_ood_distance"]), 3),
            })

    # OOD safety verification (high altitude & over-horizon)
    ood_checks: list[dict[str, Any]] = []
    for ood_rec in splits["ood_records"][:2]:
        sat = initialize_satellite(ood_rec)
        po, vo, erro = propagate_satrec(sat, anchor_utc)
        if erro == 0:
            x0_ood = np.array(po + vo, dtype=np.float64)
            p_ood = corrector.predict_state_correction(x0_teme=x0_ood, dt_seconds=1800.0, bstar=float(ood_rec.get("BSTAR") or 0.0))
            ood_checks.append({
                "case": f"HIGH_ALT_NORAD_{ood_rec['NORAD_CAT_ID']}",
                "gate_weight": p_ood["gate_weight"],
                "fallback_to_baseline": p_ood["fallback_to_baseline"],
                "fallback_reasons": p_ood["fallback_reasons"],
                "exact_baseline_preserved": bool(np.allclose(p_ood["corrected_state_teme"], p_ood["baseline_state_teme"], atol=0.0)),
            })
    # Long-horizon OOD test on first eval object (e.g. 6 hours = 21600s > max_horizon 7200s)
    if eval_samples:
        s0 = eval_samples[0]
        p_long = corrector.predict_state_correction(x0_teme=s0["x0_teme"], dt_seconds=21600.0, bstar=s0["bstar"])
        ood_checks.append({
            "case": "OVER_HORIZON_6H",
            "gate_weight": p_long["gate_weight"],
            "fallback_to_baseline": p_long["fallback_to_baseline"],
            "fallback_reasons": p_long["fallback_reasons"],
            "exact_baseline_preserved": bool(np.allclose(p_long["corrected_state_teme"], p_long["baseline_state_teme"], atol=0.0)),
        })

    base_pos_rmse = float(np.sqrt(np.mean(np.square(base_pos_errs)))) if base_pos_errs else 0.0
    corr_pos_rmse = float(np.sqrt(np.mean(np.square(corr_pos_errs)))) if corr_pos_errs else 0.0
    base_vel_rmse = float(np.sqrt(np.mean(np.square(base_vel_errs)))) if base_vel_errs else 0.0
    corr_vel_rmse = float(np.sqrt(np.mean(np.square(corr_vel_errs)))) if corr_vel_errs else 0.0
    pos_improv_pct = ((base_pos_rmse - corr_pos_rmse) / max(1e-12, base_pos_rmse)) * 100.0
    runtime_ms = (time.perf_counter() - t0) * 1000.0

    evaluation_report = {
        "provenance_contract": {
            "catalogue_inputs": "PUBLIC",
            "baseline_and_ml_predictions": "PREDICTED",
            "reference_truth_trajectories": "SIMULATED",
            "metrics": "EVALUATION",
        },
        "simulation_label": "SIMULATED",
        "operational_accuracy_claimed": False,
        "truth_vectors_exposed": False,
        "config": config.to_dict(),
        "dataset_isolation": {
            "train_norad_count": len(splits["train_norad_ids"]),
            "val_norad_count": len(splits["val_norad_ids"]),
            "eval_norad_count": len(splits["eval_norad_ids"]),
            "train_sample_count": len(train_samples),
            "val_sample_count": len(val_samples),
            "eval_sample_count": len(eval_samples),
            "zero_overlap_verified": True,
        },
        "heldout_metrics": {
            "baseline_pos_rmse_km": round(base_pos_rmse, 6),
            "corrected_pos_rmse_km": round(corr_pos_rmse, 6),
            "pos_rmse_improvement_pct": round(pos_improv_pct, 2),
            "baseline_vel_rmse_km_s": round(base_vel_rmse, 8),
            "corrected_vel_rmse_km_s": round(corr_vel_rmse, 8),
            "mean_sgp4_cowell_disagreement_km": round(float(np.mean(sgp4_cowell_diffs)), 5) if sgp4_cowell_diffs else 0.0,
            "mean_gate_weight": round(float(np.mean(gates)), 4) if gates else 0.0,
            "eval_fallback_count": int(fallbacks),
            "all_covariances_psd": bool(all_psd),
            "mean_nees": round(float(np.mean(nees_list)), 4) if nees_list else None,
        },
        "ood_fallback_verification": {
            "total_ood_cases": len(ood_checks),
            "all_fell_back_safely": all(c["fallback_to_baseline"] and c["exact_baseline_preserved"] for c in ood_checks),
            "cases": ood_checks,
        },
        "eval_samples_preview": per_sample_preview,
        "train_summary": train_summary,
        "runtime_ms": round(runtime_ms, 2),
    }

    return {
        "corrector": corrector,
        "splits": splits,
        "evaluation": evaluation_report,
    }
