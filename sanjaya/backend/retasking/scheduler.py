"""Phase 5: Intelligent Sensor Retasking & Active Observation Planning Engine.

SCIENTIFIC & PROVENANCE BOUNDARIES:
- PUBLIC: Real public OMM/TLE catalogue inputs and station coordinates.
- PREDICTED: Causal EKF/UKF/Cowell+J2/ML propagated states and covariances.
- SIMULATED: Ground optical, radar, and LiDAR network availability, synthetic
  measurements, and closed-loop benchmark truth states.
- EVALUATION: Offline closed-loop policy benchmarks comparing schedulers strictly
  against isolated simulator truth (NEVER accessible to live planning).

CORE PRINCIPLES:
- High covariance does NOT automatically imply high collision probability (Pc).
- Conjunction screening relevance measures proximity and miss-axis uncertainty only.
- Anomaly candidate flags are diagnostic evidence ONLY, never confirmed maneuvers.
- Expected Information Gain (log-det / differential entropy & trace / conjunction-axis
  reductions) is computed causally via Joseph-form covariance updates and Cholesky log-det;
  missing or non-PD covariances are flagged cleanly and NEVER fabricated.
- Hard visibility, slew/repositioning, overlap, and capacity constraints are strictly
  enforced and never silently relaxed.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Sequence

import numpy as np

from backend.orbital.propagator import load_catalogue, parse_epoch
from backend.retasking.anomaly import (
    TrackAnomalyMonitor,
    _sample_gaussian_from_cov,
    compute_stm_grid,
    propagate_cowell_j2_grid,
    simulate_truth_with_impulse,
)
from backend.retasking.association import validate_covariance_matrix
from backend.retasking.ekf import ProcessNoiseConfig, _propagate_state_and_cov, _symmetrize
from backend.retasking.frames import (
    ALMATY_STATION,
    TERMINATOR_OPTICAL_STATION,
    GroundStation,
    compute_pointing_geometry,
)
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
from backend.retasking.sensors import (
    SensorConfig,
    predict_sensor_measurement_and_jacobian,
    sensor_metadata,
    sensor_type_of,
)
from backend.retasking.ukf import UKFConfig, ukf_evaluate_measurement, ukf_update
from backend.retasking.uncertainty import (
    SimulatedCovarianceModel,
    UncertaintyPropagator,
    cov_6x6_metrics,
)
from backend.screening.conjunction import initialize_satellite, propagate_satrec


SIMULATED_LABEL = "SIMULATED"

SCHEDULING_MODES = (
    "NO_RETASKING",
    "UNCERTAINTY_ONLY",
    "PRIORITY_ONLY",
    "INFORMATION_GAIN",
    "CONJUNCTION_AWARE_EIG",
)

OPTIMIZER_METHODS = ("exact_search", "greedy")


def _strict_float(val: Any, name: str, *, min_value: float | None = None, allow_zero: bool = True) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float, np.integer, np.floating)):
        raise ValueError(f"Invalid {name}: expected finite number, got {type(val).__name__}")
    fval = float(val)
    if not math.isfinite(fval):
        raise ValueError(f"Invalid {name}: must be finite")
    if min_value is not None:
        if allow_zero and fval < min_value:
            raise ValueError(f"Invalid {name}: must be >= {min_value}")
        if (not allow_zero) and fval <= min_value:
            raise ValueError(f"Invalid {name}: must be > {min_value}")
    return fval


def _strict_int(val: Any, name: str, *, min_value: int = 0) -> int:
    if isinstance(val, bool) or not isinstance(val, (int, np.integer)):
        raise ValueError(f"Invalid {name}: expected integer >= {min_value}")
    ival = int(val)
    if ival < min_value:
        raise ValueError(f"Invalid {name}: must be >= {min_value}")
    return ival


def _parse_utc(ts: str | datetime) -> datetime:
    if isinstance(ts, datetime):
        return ts.astimezone(timezone.utc) if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    raw = str(ts).strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    dt = datetime.fromisoformat(raw)
    return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _angular_separation_deg(az1_deg: float, el1_deg: float, az2_deg: float, el2_deg: float) -> float:
    """Great-circle angular slew distance on local topocentric sky sphere (degrees)."""
    a1, e1 = math.radians(az1_deg), math.radians(el1_deg)
    a2, e2 = math.radians(az2_deg), math.radians(el2_deg)
    cos_ang = math.sin(e1) * math.sin(e2) + math.cos(e1) * math.cos(e2) * math.cos(a1 - a2)
    return math.degrees(math.acos(max(-1.0, min(1.0, cos_ang))))


@dataclass(frozen=True)
class SimulatedSensorAsset:
    """Simulated sensor node wrapping an existing Optical/Radar/LiDAR model + resource limits."""

    sensor_id: str
    sensor_config: SensorConfig
    obs_duration_seconds: float = 30.0
    min_slew_seconds: float = 15.0
    slew_rate_deg_s: float = 3.0
    max_observations: int = 6
    resource_cost: float = 1.0
    suitability_weight: float = 1.0
    available: bool = True
    availability_windows: tuple[tuple[str, str], ...] = ()
    provenance: str = SIMULATED_LABEL

    def __post_init__(self) -> None:
        if not self.sensor_id or not isinstance(self.sensor_id, str):
            raise ValueError("sensor_id must be a non-empty string")
        _strict_float(self.obs_duration_seconds, "obs_duration_seconds", min_value=0.0, allow_zero=False)
        _strict_float(self.min_slew_seconds, "min_slew_seconds", min_value=0.0, allow_zero=True)
        _strict_float(self.slew_rate_deg_s, "slew_rate_deg_s", min_value=0.0, allow_zero=False)
        _strict_int(self.max_observations, "max_observations", min_value=0)
        _strict_float(self.resource_cost, "resource_cost", min_value=0.0, allow_zero=True)
        _strict_float(self.suitability_weight, "suitability_weight", min_value=0.0, allow_zero=False)
        if not isinstance(self.available, bool):
            raise ValueError("available must be boolean")

    @property
    def sensor_type(self) -> str:
        return sensor_type_of(self.sensor_config)

    @property
    def station_name(self) -> str:
        return getattr(getattr(self.sensor_config, "station", None), "name", "UNKNOWN_STATION")

    def slew_time_seconds(self, prev_az_deg: float | None, prev_el_deg: float | None, next_az_deg: float, next_el_deg: float) -> float:
        if prev_az_deg is None or prev_el_deg is None:
            return 0.0
        sep = _angular_separation_deg(prev_az_deg, prev_el_deg, next_az_deg, next_el_deg)
        return float(max(float(self.min_slew_seconds), sep / float(self.slew_rate_deg_s)))

    def is_within_sensor_schedule_window(self, start_dt: datetime, end_dt: datetime) -> tuple[bool, str]:
        if not self.available:
            return False, "SENSOR_MARKED_UNAVAILABLE"
        if not self.availability_windows:
            return True, "OK"
        for w_s, w_e in self.availability_windows:
            ws = _parse_utc(w_s)
            we = _parse_utc(w_e)
            if start_dt >= ws and end_dt <= we:
                return True, "OK"
        return False, "OUTSIDE_SENSOR_AVAILABILITY_WINDOW"

    def to_dict(self, *, assigned_count: int = 0) -> dict[str, Any]:
        meta = sensor_metadata(self.sensor_config)
        rem = max(0, int(self.max_observations) - int(assigned_count))
        return {
            "sensor_id": self.sensor_id,
            "sensor_type": meta["sensor_type"],
            "station": self.station_name,
            "measurement_mode": meta["measurement_mode"],
            "measurement_dim": meta["measurement_dim"],
            "frame": meta["frame"],
            "units": meta["units"],
            "obs_duration_seconds": float(self.obs_duration_seconds),
            "min_slew_seconds": float(self.min_slew_seconds),
            "slew_rate_deg_s": float(self.slew_rate_deg_s),
            "max_observations": int(self.max_observations),
            "assigned_observations": int(assigned_count),
            "remaining_capacity": int(rem),
            "resource_cost": float(self.resource_cost),
            "suitability_weight": float(self.suitability_weight),
            "available": bool(self.available),
            "availability_windows": [list(w) for w in self.availability_windows],
            "provenance": self.provenance,
            "operational_sensor": False,
        }


def default_simulated_sensor_network() -> list[SimulatedSensorAsset]:
    """Build SANJAYA's default 3-sensor SIMULATED Optical/Radar/LiDAR planning network."""
    opt_cfg = SimulatedOpticalConfig(
        sensor_id="OPTICAL_UTQIAGVIK_SIM",
        station=TERMINATOR_OPTICAL_STATION,
        measurement_mode="topocentric_az_el",
        angle_sigma_arcsec=15.0,
        enforce_darkness=True,
        enforce_sunlit_target=True,
    )
    rad_cfg = SimulatedRadarConfig(
        sensor_id="RADAR_ALMATY_SIM",
        station=ALMATY_STATION,
        measurement_mode="range_range_rate",
        range_sigma_km=0.025,
        range_rate_sigma_km_s=0.0005,
        max_range_km=3500.0,
    )
    lid_cfg = SimulatedLidarConfig(
        station=ALMATY_STATION,
        measurement_mode="range_only",
        range_sigma_km=0.015,
    )
    return [
        SimulatedSensorAsset(
            sensor_id=opt_cfg.sensor_id,
            sensor_config=opt_cfg,
            obs_duration_seconds=30.0,
            min_slew_seconds=20.0,
            slew_rate_deg_s=2.5,
            max_observations=5,
            resource_cost=0.18,
            suitability_weight=1.0,
        ),
        SimulatedSensorAsset(
            sensor_id=rad_cfg.sensor_id,
            sensor_config=rad_cfg,
            obs_duration_seconds=30.0,
            min_slew_seconds=10.0,
            slew_rate_deg_s=6.0,
            max_observations=5,
            resource_cost=0.22,
            suitability_weight=1.05,
        ),
        SimulatedSensorAsset(
            sensor_id=f"{ALMATY_STATION.name}_LIDAR_SIM",
            sensor_config=lid_cfg,
            obs_duration_seconds=30.0,
            min_slew_seconds=25.0,
            slew_rate_deg_s=3.5,
            max_observations=4,
            resource_cost=0.30,
            suitability_weight=1.1,
        ),
    ]


@dataclass(frozen=True)
class RetaskingPlannerConfig:
    """Configurable Phase 5 weights, constraints, and replanning stability parameters."""

    mode: str = "CONJUNCTION_AWARE_EIG"
    optimizer_method: str = "exact_search"
    planning_horizon_seconds: float = 1800.0
    slot_step_seconds: float = 120.0
    global_max_observations: int = 8
    estimator_mode: str = "ekf"  # ekf | ukf
    min_eig_nats: float = 0.01
    # Target priority normalization & weights (separate from observation utility)
    w_priority_uncertainty: float = 0.30
    w_priority_growth: float = 0.15
    w_priority_conjunction: float = 0.30
    w_priority_anomaly: float = 0.15
    w_priority_lifecycle: float = 0.10
    # Utility weights combining expected info gain, priority, conjunction-axis gain, suitability, cost
    w_util_eig: float = 0.45
    w_util_priority: float = 0.20
    w_util_conjunction_eig: float = 0.25
    w_util_suitability: float = 0.10
    w_util_cost: float = 0.15
    # Stability penalty applied when replacing an already planned unexecuted assignment
    retask_switch_penalty: float = 0.12

    def __post_init__(self) -> None:
        if self.mode not in SCHEDULING_MODES:
            raise ValueError(f"Unknown scheduling mode {self.mode!r}; expected {SCHEDULING_MODES}")
        if self.optimizer_method not in OPTIMIZER_METHODS:
            raise ValueError(f"Unknown optimizer_method {self.optimizer_method!r}; expected {OPTIMIZER_METHODS}")
        if self.estimator_mode not in ("ekf", "ukf"):
            raise ValueError("estimator_mode must be 'ekf' or 'ukf'")
        _strict_float(self.planning_horizon_seconds, "planning_horizon_seconds", min_value=30.0, allow_zero=False)
        _strict_float(self.slot_step_seconds, "slot_step_seconds", min_value=15.0, allow_zero=False)
        _strict_int(self.global_max_observations, "global_max_observations", min_value=0)
        _strict_float(self.min_eig_nats, "min_eig_nats", min_value=0.0, allow_zero=True)
        for wn in (
            "w_priority_uncertainty",
            "w_priority_growth",
            "w_priority_conjunction",
            "w_priority_anomaly",
            "w_priority_lifecycle",
            "w_util_eig",
            "w_util_priority",
            "w_util_conjunction_eig",
            "w_util_suitability",
            "w_util_cost",
            "retask_switch_penalty",
        ):
            _strict_float(getattr(self, wn), wn, min_value=0.0, allow_zero=True)

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "optimizer_method": self.optimizer_method,
            "planning_horizon_seconds": float(self.planning_horizon_seconds),
            "slot_step_seconds": float(self.slot_step_seconds),
            "global_max_observations": int(self.global_max_observations),
            "estimator_mode": self.estimator_mode,
            "min_eig_nats": float(self.min_eig_nats),
            "priority_weights": {
                "uncertainty": float(self.w_priority_uncertainty),
                "growth": float(self.w_priority_growth),
                "conjunction": float(self.w_priority_conjunction),
                "anomaly": float(self.w_priority_anomaly),
                "lifecycle": float(self.w_priority_lifecycle),
            },
            "utility_weights": {
                "eig": float(self.w_util_eig),
                "priority": float(self.w_util_priority),
                "conjunction_eig": float(self.w_util_conjunction_eig),
                "suitability": float(self.w_util_suitability),
                "cost": float(self.w_util_cost),
            },
            "retask_switch_penalty": float(self.retask_switch_penalty),
        }


def _sensor_r_cov(cfg: SensorConfig, geom_meta: Mapping[str, Any]) -> np.ndarray:
    """Compute physical measurement noise covariance R for any supported SensorConfig."""
    if isinstance(cfg, SimulatedOpticalConfig):
        return cfg.measurement_covariance(second_angle_rad=float(geom_meta.get("second_angle_rad") or 0.0))
    if isinstance(cfg, SimulatedRadarConfig):
        return cfg.measurement_covariance(range_km=geom_meta.get("pointing_range_km"))
    return cfg.measurement_covariance()


def _log_det_psd(cov: np.ndarray, *, label: str = "cov") -> float:
    """Numerically stable ln(det(P)) via Cholesky or verified positive eigenbounds."""
    sym = _symmetrize(np.asarray(cov, dtype=np.float64))
    if not np.all(np.isfinite(sym)):
        raise ValueError(f"{label} contains non-finite values")
    try:
        l_mat = np.linalg.cholesky(sym)
        diag = np.diag(l_mat)
        if np.any(diag <= 0.0):
            raise ValueError(f"{label} Cholesky diagonal non-positive")
        return float(2.0 * np.sum(np.log(diag)))
    except np.linalg.LinAlgError as exc:
        eigvals = np.linalg.eigvalsh(sym)
        if float(np.min(eigvals)) <= 0.0:
            raise ValueError(f"{label} is not strictly positive definite (min_eig={float(np.min(eigvals)):.3e})") from exc
        return float(np.sum(np.log(eigvals)))


def compute_expected_information_gain(
    *,
    x_pred: np.ndarray,
    p_pred: np.ndarray | None,
    obs_timestamp_utc: datetime,
    sensor_asset: SimulatedSensorAsset,
    estimator_mode: str = "ekf",
    ukf_config: UKFConfig = UKFConfig(),
    conjunction_partner: Mapping[str, Any] | None = None,
    tca_utc: datetime | None = None,
    propagator: UncertaintyPropagator | None = None,
    process_noise: ProcessNoiseConfig = ProcessNoiseConfig(),
    tca_projection: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute causal Expected Information Gain (log-det, trace, and conjunction-axis reductions).

    Explicitly separates distinct uncertainty metrics:
    - eig_logdet_nats = 0.5 * (ln|P_prior| - ln|P_post|)  [Gaussian differential entropy reduction]
    - trace_reduction_km2 = Tr(P_pos_prior) - Tr(P_pos_post)
    - pos_sigma_reduction_km = sqrt(Tr(P_pos_prior)) - sqrt(Tr(P_pos_post))
    - conjunction_miss_var_reduction_km2 & conjunction_eig_nats: reduction on relative miss vector at TCA
    Never fabricates missing covariance.
    """
    if p_pred is None:
        return {
            "valid": False,
            "rejection_reason": "MISSING_COVARIANCE",
            "eig_logdet_nats": 0.0,
            "trace_reduction_km2": 0.0,
            "pos_sigma_reduction_km": 0.0,
            "conjunction_miss_var_reduction_km2": 0.0,
            "conjunction_eig_nats": 0.0,
            "posterior_cov_valid": False,
        }

    p_ok, p_valid, p_reason = validate_covariance_matrix(p_pred, 6, require_strict_pd=True)
    if not p_ok or p_valid is None:
        return {
            "valid": False,
            "rejection_reason": f"INVALID_PRIOR_COVARIANCE: {p_reason}",
            "eig_logdet_nats": 0.0,
            "trace_reduction_km2": 0.0,
            "pos_sigma_reduction_km": 0.0,
            "conjunction_miss_var_reduction_km2": 0.0,
            "conjunction_eig_nats": 0.0,
            "posterior_cov_valid": False,
        }

    cfg = sensor_asset.sensor_config
    h_pred, h_jac, geom_meta = predict_sensor_measurement_and_jacobian(x_pred, obs_timestamp_utc, cfg)
    r_cov = _sensor_r_cov(cfg, geom_meta)
    r_ok, r_valid, r_reason = validate_covariance_matrix(r_cov, cfg.measurement_dim, require_strict_pd=True)
    if not r_ok or r_valid is None:
        return {
            "valid": False,
            "rejection_reason": f"INVALID_MEASUREMENT_COVARIANCE: {r_reason}",
            "eig_logdet_nats": 0.0,
            "trace_reduction_km2": 0.0,
            "pos_sigma_reduction_km": 0.0,
            "conjunction_miss_var_reduction_km2": 0.0,
            "conjunction_eig_nats": 0.0,
            "posterior_cov_valid": False,
            "geom_meta": geom_meta,
        }

    # Compute expected posterior covariance P_post using EKF (Joseph form) or UKF sigma evaluation
    if estimator_mode == "ukf":
        meta_s = sensor_metadata(cfg)
        pseudo_obs = {
            "observation_id": "EIG_EVAL",
            "sensor_id": sensor_asset.sensor_id,
            "sensor_type": sensor_asset.sensor_type,
            "timestamp_dt": obs_timestamp_utc,
            "timestamp_utc": obs_timestamp_utc.isoformat().replace("+00:00", "Z"),
            "z_meas": h_pred,  #Expected zero-innovation nominal prediction for posterior P+
            "r_cov": r_valid,
            "angle_indices": meta_s["angle_indices"],
            "measurement_dim": cfg.measurement_dim,
            "config": cfg,
        }
        ev_u = ukf_evaluate_measurement(x_pred, p_valid, pseudo_obs, ukf_config=ukf_config)
        upd_u = ukf_update(x_pred, p_valid, ev_u, ukf_config=ukf_config)
        p_post = upd_u["p_post"]
    else:
        s_mat = _symmetrize(h_jac @ p_valid @ h_jac.T + r_valid)
        try:
            k_gain = np.linalg.solve(s_mat, h_jac @ p_valid).T
        except np.linalg.LinAlgError:
            return {
                "valid": False,
                "rejection_reason": "SINGULAR_INNOVATION_COVARIANCE",
                "eig_logdet_nats": 0.0,
                "trace_reduction_km2": 0.0,
                "pos_sigma_reduction_km": 0.0,
                "conjunction_miss_var_reduction_km2": 0.0,
                "conjunction_eig_nats": 0.0,
                "posterior_cov_valid": False,
                "geom_meta": geom_meta,
            }
        eye6 = np.eye(6, dtype=np.float64)
        i_kh = eye6 - k_gain @ h_jac
        p_post = _symmetrize(i_kh @ p_valid @ i_kh.T + k_gain @ r_valid @ k_gain.T)

    post_ok, p_post_valid, post_reason = validate_covariance_matrix(p_post, 6, require_strict_pd=True)
    if not post_ok or p_post_valid is None:
        return {
            "valid": False,
            "rejection_reason": f"NON_PSD_POSTERIOR: {post_reason}",
            "eig_logdet_nats": 0.0,
            "trace_reduction_km2": 0.0,
            "pos_sigma_reduction_km": 0.0,
            "conjunction_miss_var_reduction_km2": 0.0,
            "conjunction_eig_nats": 0.0,
            "posterior_cov_valid": False,
            "geom_meta": geom_meta,
        }

    logdet_prior = _log_det_psd(p_valid, label="p_prior")
    logdet_post = _log_det_psd(p_post_valid, label="p_post")
    eig_nats = max(0.0, 0.5 * (logdet_prior - logdet_post))
    pos_eig_nats = max(0.0, 0.5 * (_log_det_psd(p_valid[:3, :3], label="p_pos_prior") - _log_det_psd(p_post_valid[:3, :3], label="p_pos_post")))

    m_prior = cov_6x6_metrics(p_valid)
    m_post = cov_6x6_metrics(p_post_valid)
    tr_red = max(0.0, float(m_prior["pos_trace_km2"]) - float(m_post["pos_trace_km2"]))
    sig_red = max(0.0, float(m_prior["pos_rss_sigma_km"]) - float(m_post["pos_rss_sigma_km"]))

    # Optional conjunction-relevant uncertainty reduction at TCA along miss axis + 3D relative cov
    conj_var_red = 0.0
    conj_eig = 0.0
    if tca_projection is not None:
        xt_tca = tca_projection["xt_tca"]
        phi_tca_from_obs = tca_projection["phi_tca_from_obs"]
        q_tca_from_obs = tca_projection["q_tca_from_obs"]
        xp_tca = tca_projection["xp_tca"]
        pp_tca = tca_projection["pp_tca"]
        pt_prior_tca = _symmetrize(phi_tca_from_obs @ p_valid @ phi_tca_from_obs.T + q_tca_from_obs)
        pt_post_tca = _symmetrize(phi_tca_from_obs @ p_post_valid @ phi_tca_from_obs.T + q_tca_from_obs)
        rel = xt_tca[:3] - xp_tca[:3]
        d_rel = float(np.linalg.norm(rel))
        u_miss = rel / d_rel if d_rel > 1e-9 else np.array([1.0, 0.0, 0.0], dtype=np.float64)
        p_rel_prior = _symmetrize(pt_prior_tca[:3, :3] + pp_tca[:3, :3])
        p_rel_post = _symmetrize(pt_post_tca[:3, :3] + pp_tca[:3, :3])
        var_prior_miss = float(u_miss.T @ p_rel_prior @ u_miss)
        var_post_miss = float(u_miss.T @ p_rel_post @ u_miss)
        conj_var_red = max(0.0, var_prior_miss - var_post_miss)
        conj_eig = max(0.0, 0.5 * (_log_det_psd(p_rel_prior, label="p_rel_prior") - _log_det_psd(p_rel_post, label="p_rel_post")))
    elif conjunction_partner is not None and tca_utc is not None:
        partner_cov = conjunction_partner.get("cov_teme")
        partner_state = conjunction_partner.get("state_teme")
        partner_epoch = conjunction_partner.get("epoch_utc")
        if partner_cov is not None and partner_state is not None and partner_epoch is not None:
            prop = propagator or UncertaintyPropagator()
            dt_target_tca = max(0.0, (tca_utc - obs_timestamp_utc).total_seconds())
            dt_partner_tca = max(0.0, (tca_utc - _parse_utc(partner_epoch)).total_seconds())
            xt_tca, pt_prior_tca = _propagate_state_and_cov(x_pred, p_valid, dt_target_tca, prop, process_noise)
            _, pt_post_tca = _propagate_state_and_cov(x_pred, p_post_valid, dt_target_tca, prop, process_noise)
            xp_tca, pp_tca = _propagate_state_and_cov(
                np.asarray(partner_state, dtype=np.float64),
                np.asarray(partner_cov, dtype=np.float64),
                dt_partner_tca,
                prop,
                process_noise,
            )
            rel = xt_tca[:3] - xp_tca[:3]
            d_rel = float(np.linalg.norm(rel))
            u_miss = rel / d_rel if d_rel > 1e-9 else np.array([1.0, 0.0, 0.0], dtype=np.float64)
            p_rel_prior = _symmetrize(pt_prior_tca[:3, :3] + pp_tca[:3, :3])
            p_rel_post = _symmetrize(pt_post_tca[:3, :3] + pp_tca[:3, :3])
            var_prior_miss = float(u_miss.T @ p_rel_prior @ u_miss)
            var_post_miss = float(u_miss.T @ p_rel_post @ u_miss)
            conj_var_red = max(0.0, var_prior_miss - var_post_miss)
            conj_eig = max(0.0, 0.5 * (_log_det_psd(p_rel_prior, label="p_rel_prior") - _log_det_psd(p_rel_post, label="p_rel_post")))

    return {
        "valid": True,
        "rejection_reason": None,
        "eig_logdet_nats": float(eig_nats),
        "pos_eig_logdet_nats": float(pos_eig_nats),
        "trace_reduction_km2": float(tr_red),
        "pos_sigma_reduction_km": float(sig_red),
        "conjunction_miss_var_reduction_km2": float(conj_var_red),
        "conjunction_eig_nats": float(conj_eig),
        "prior_pos_rss_sigma_km": float(m_prior["pos_rss_sigma_km"]),
        "posterior_pos_rss_sigma_km": float(m_post["pos_rss_sigma_km"]),
        "posterior_cov_valid": True,
        "expected_measurement_cov_trace": float(np.trace(r_valid)),
        "expected_quality_snr_db": geom_meta.get("snr_db"),
        "geom_meta": geom_meta,
    }


def compute_target_priorities(
    targets: Sequence[Mapping[str, Any]],
    *,
    planning_start_utc: datetime,
    config: RetaskingPlannerConfig = RetaskingPlannerConfig(),
    feasible_counts_by_target: Mapping[str, int] | None = None,
    max_eig_by_target: Mapping[str, float] | None = None,
    propagator: UncertaintyPropagator | None = None,
    process_noise: ProcessNoiseConfig = ProcessNoiseConfig(),
) -> list[dict[str, Any]]:
    """Compute transparent, explainable priority scores for each active track without fabricating covariance."""
    prop = propagator or UncertaintyPropagator()
    t0 = _parse_utc(planning_start_utc)
    results: list[dict[str, Any]] = []

    for tgt in targets:
        tid = str(tgt["track_id"])
        lifecycle = str(tgt.get("lifecycle_state") or "CONFIRMED").upper()
        cov_raw = tgt.get("cov_teme")
        cov_available = cov_raw is not None
        x_curr = np.asarray(tgt["state_teme"], dtype=np.float64)
        epoch_dt = _parse_utc(tgt["epoch_utc"])

        if cov_available:
            p_ok, p_valid, _ = validate_covariance_matrix(cov_raw, 6, require_strict_pd=True)
            cov_available = bool(p_ok and p_valid is not None)
        else:
            p_valid = None

        if cov_available and p_valid is not None:
            m_now = cov_6x6_metrics(p_valid)
            pos_sigma = float(m_now["pos_rss_sigma_km"])
            # Predict uncertainty growth across horizon
            dt_grow = float(config.planning_horizon_seconds)
            _, p_end = _propagate_state_and_cov(x_curr, p_valid, dt_grow, prop, process_noise)
            m_end = cov_6x6_metrics(p_end)
            growth_km = max(0.0, float(m_end["pos_rss_sigma_km"]) - pos_sigma)
            # Saturate smoothly in [0, 1]; never equate high sigma to high collision risk
            unc_norm = min(1.0, pos_sigma / 5.0)
            growth_norm = min(1.0, growth_km / 4.0)
        else:
            pos_sigma = None
            growth_km = None
            unc_norm = 0.0
            growth_norm = 0.0

        # Conjunction screening relevance (time-to-TCA + close screening miss proxy)
        conj_tca_utc = tgt.get("conjunction_tca_utc")
        conj_miss_km = tgt.get("conjunction_miss_km")
        time_to_tca_s: float | None = None
        if conj_tca_utc is not None:
            time_to_tca_s = max(0.0, (_parse_utc(conj_tca_utc) - t0).total_seconds())
            time_urgency = math.exp(-time_to_tca_s / 3600.0)
            miss_relevance = math.exp(-max(0.0, float(conj_miss_km if conj_miss_km is not None else 10.0)) / 10.0)
            conj_norm = min(1.0, 0.55 * time_urgency + 0.45 * miss_relevance)
        else:
            conj_norm = 0.0

        # Causal anomaly evidence from Phase 3 monitor (strictly non-maneuver-confirmation diagnostic)
        anom_class = str(tgt.get("anomaly_classification") or "NORMAL").upper()
        anom_score = float(tgt.get("anomaly_score") or 0.0)
        if anom_class == "ORBITAL_ANOMALY_CANDIDATE":
            anom_norm = min(1.0, max(0.75, 0.65 + 0.15 * min(2.0, anom_score)))
        elif anom_class in ("PERSISTENT_RESIDUAL_CHANGE", "SENSOR_ANOMALY"):
            anom_norm = min(0.7, max(0.35, 0.35 + 0.1 * min(2.0, anom_score)))
        elif anom_class == "INSUFFICIENT_EVIDENCE":
            anom_norm = 0.25
        else:
            anom_norm = 0.0

        # Track quality / lifecycle urgency (terminated tracks get 0.0 and cannot be scheduled)
        lc_map = {
            "TERMINATED": 0.0,
            "CONFIRMED": 0.45,
            "COASTING": 0.75,
            "LOST": 0.90,
            "TENTATIVE": 0.65,
        }
        lc_norm = lc_map.get(lifecycle, 0.4)

        w_sum = max(
            1e-9,
            config.w_priority_uncertainty
            + config.w_priority_growth
            + config.w_priority_conjunction
            + config.w_priority_anomaly
            + config.w_priority_lifecycle,
        )
        raw_priority = (
            config.w_priority_uncertainty * unc_norm
            + config.w_priority_growth * growth_norm
            + config.w_priority_conjunction * conj_norm
            + config.w_priority_anomaly * anom_norm
            + config.w_priority_lifecycle * lc_norm
        ) / w_sum

        feas_cnt = int((feasible_counts_by_target or {}).get(tid, 0))
        max_eig = float((max_eig_by_target or {}).get(tid, 0.0))
        if lifecycle == "TERMINATED" or not cov_available:
            priority_score = 0.0
        else:
            priority_score = float(round(raw_priority, 5))

        explanation_parts = []
        if not cov_available:
            explanation_parts.append("Covariance unavailable (not fabricated)")
        else:
            explanation_parts.append(f"Pos sigma={pos_sigma:.3f}km (growth +{growth_km:.3f}km)")
        if conj_tca_utc is not None:
            explanation_parts.append(f"Conjunction relevance (dt_TCA={time_to_tca_s:.0f}s, miss={conj_miss_km}km)")
        if anom_class != "NORMAL":
            explanation_parts.append(f"Diagnostic {anom_class} (non-confirmed)")
        explanation_parts.append(f"Lifecycle={lifecycle}, feasible_opps={feas_cnt}")

        results.append({
            "track_id": tid,
            "norad_id": tgt.get("norad_id"),
            "object_name": tgt.get("object_name"),
            "lifecycle_state": lifecycle,
            "cov_available": cov_available,
            "pos_rss_sigma_km": round(pos_sigma, 5) if pos_sigma is not None else None,
            "predicted_sigma_growth_km": round(growth_km, 5) if growth_km is not None else None,
            "conjunction_tca_utc": conj_tca_utc,
            "time_to_tca_seconds": round(time_to_tca_s, 1) if time_to_tca_s is not None else None,
            "anomaly_classification": anom_class,
            "feasible_opportunities": feas_cnt,
            "max_expected_eig_nats": round(max_eig, 5),
            "components": {
                "uncertainty_norm": round(unc_norm, 4),
                "growth_norm": round(growth_norm, 4),
                "conjunction_norm": round(conj_norm, 4),
                "anomaly_norm": round(anom_norm, 4),
                "lifecycle_norm": round(lc_norm, 4),
            },
            "priority_score": priority_score,
            "explanation": "; ".join(explanation_parts),
            "provenance": "PREDICTED",
        })

    results.sort(key=lambda r: (-r["priority_score"], r["track_id"]))
    return results


def generate_observation_opportunities(
    *,
    targets: Sequence[Mapping[str, Any]],
    sensors: Sequence[SimulatedSensorAsset],
    planning_start_utc: datetime,
    config: RetaskingPlannerConfig = RetaskingPlannerConfig(),
    propagator: UncertaintyPropagator | None = None,
    process_noise: ProcessNoiseConfig = ProcessNoiseConfig(),
) -> dict[str, Any]:
    """Generate and evaluate all causal ObservationOpportunity candidates across targets & sensors."""
    prop = propagator or UncertaintyPropagator()
    t_start = _parse_utc(planning_start_utc)
    horizon_s = float(config.planning_horizon_seconds)
    step_s = float(config.slot_step_seconds)
    n_slots = max(1, int(math.floor(horizon_s / step_s)) + 1)

    target_map = {str(t["track_id"]): t for t in targets}

    # Precompute one STM grid per target across all planning slots + TCA (10x-40x speedup, exact STM linearity)
    slot_times = [t_start + timedelta(seconds=slot_idx * step_s) for slot_idx in range(n_slots)]
    target_grid_cache: dict[str, dict[str, Any]] = {}
    tca_state_cache: dict[str, tuple[np.ndarray, np.ndarray]] = {}

    for tgt in targets:
        tid = str(tgt["track_id"])
        x_curr = np.asarray(tgt["state_teme"], dtype=np.float64)
        cov_raw = tgt.get("cov_teme")
        t_ep = _parse_utc(tgt["epoch_utc"])
        p_valid = None
        if cov_raw is not None:
            p_ok, p_cand, _ = validate_covariance_matrix(cov_raw, 6, require_strict_pd=True)
            if p_ok and p_cand is not None:
                p_valid = p_cand

        conj_tca = _parse_utc(tgt["conjunction_tca_utc"]) if tgt.get("conjunction_tca_utc") else None
        rel_offsets_raw: list[float] = []
        for t_obs in slot_times:
            dt_val = (t_obs - t_ep).total_seconds()
            if dt_val >= -1e-6:
                rel_offsets_raw.append(max(0.0, dt_val))
        if conj_tca is not None:
            dt_tca_val = (conj_tca - t_ep).total_seconds()
            if dt_tca_val >= -1e-6:
                rel_offsets_raw.append(max(0.0, dt_tca_val))
        if not rel_offsets_raw:
            rel_offsets_raw = [0.0]

        unique_offsets = np.sort(np.unique(np.round(np.asarray(rel_offsets_raw, dtype=np.float64), 6)))
        if p_valid is not None:
            states_g, phis_g = compute_stm_grid(x_curr, unique_offsets)
        else:
            states_g = propagate_cowell_j2_grid(x_curr, unique_offsets)
            phis_g = np.repeat(np.eye(6, dtype=np.float64)[None, :, :], len(unique_offsets), axis=0)

        by_offset = {round(float(off), 6): (states_g[i], phis_g[i]) for i, off in enumerate(unique_offsets)}
        target_grid_cache[tid] = {
            "t_ep": t_ep,
            "p_valid": p_valid,
            "by_offset": by_offset,
            "conj_tca": conj_tca,
        }
        if conj_tca is not None and p_valid is not None:
            dt_tca_k = round(max(0.0, (conj_tca - t_ep).total_seconds()), 6)
            if dt_tca_k in by_offset:
                xt_t, ph_t = by_offset[dt_tca_k]
                qt_t = process_noise.build_teme_covariance(dt_tca_k, xt_t[:3], xt_t[3:])
                pt_t = _symmetrize(ph_t @ p_valid @ ph_t.T + qt_t)
                tca_state_cache[tid] = (xt_t, pt_t)

    # First pass builds raw visibility/EIG across time slots without final priority weights
    opportunities: list[dict[str, Any]] = []
    feasible_counts: dict[str, int] = {}
    max_eig_by_target: dict[str, float] = {}

    for slot_idx in range(n_slots):
        t_obs = slot_times[slot_idx]
        for tgt in targets:
            tid = str(tgt["track_id"])
            lifecycle = str(tgt.get("lifecycle_state") or "CONFIRMED").upper()
            gcache = target_grid_cache[tid]
            t_ep = gcache["t_ep"]
            dt_prop = (t_obs - t_ep).total_seconds()
            if dt_prop < -1e-6:
                continue
            dt_pos = max(0.0, dt_prop)
            x_pred, phi_k = gcache["by_offset"][round(dt_pos, 6)]
            p_valid = gcache["p_valid"]
            if p_valid is not None:
                q_k = process_noise.build_teme_covariance(dt_pos, x_pred[:3], x_pred[3:])
                p_pred = _symmetrize(phi_k @ p_valid @ phi_k.T + q_k)
            else:
                p_pred = None

            partner_id = tgt.get("conjunction_partner_track_id")
            partner = target_map.get(str(partner_id)) if partner_id else None
            conj_tca = gcache["conj_tca"]

            tca_proj = None
            if partner is not None and conj_tca is not None and p_pred is not None and str(partner_id) in tca_state_cache:
                dt_tca_ep = round(max(0.0, (conj_tca - t_ep).total_seconds()), 6)
                if dt_tca_ep in gcache["by_offset"]:
                    xt_tca, phi_tca_ep = gcache["by_offset"][dt_tca_ep]
                    try:
                        phi_tca_from_obs = phi_tca_ep @ np.linalg.inv(phi_k)
                    except np.linalg.LinAlgError:
                        phi_tca_from_obs = np.eye(6, dtype=np.float64)
                    dt_tca_obs = max(0.0, (conj_tca - t_obs).total_seconds())
                    q_tca_obs = process_noise.build_teme_covariance(dt_tca_obs, xt_tca[:3], xt_tca[3:])
                    xp_tca, pp_tca = tca_state_cache[str(partner_id)]
                    tca_proj = {
                        "xt_tca": xt_tca,
                        "phi_tca_from_obs": phi_tca_from_obs,
                        "q_tca_from_obs": q_tca_obs,
                        "xp_tca": xp_tca,
                        "pp_tca": pp_tca,
                    }

            for s_asset in sensors:
                dur = float(s_asset.obs_duration_seconds)
                t_end = t_obs + timedelta(seconds=dur)
                opp_id = f"OPP-S{slot_idx:02d}-{tid}-{s_asset.sensor_id}"
                reasons: list[str] = []

                if lifecycle == "TERMINATED":
                    reasons.append("TRACK_TERMINATED")

                win_ok, win_reason = s_asset.is_within_sensor_schedule_window(t_obs, t_end)
                if not win_ok:
                    reasons.append(win_reason)

                eig_info = compute_expected_information_gain(
                    x_pred=x_pred,
                    p_pred=p_pred,
                    obs_timestamp_utc=t_obs,
                    sensor_asset=s_asset,
                    estimator_mode=config.estimator_mode,
                    conjunction_partner=partner,
                    tca_utc=conj_tca,
                    propagator=prop,
                    process_noise=process_noise,
                    tca_projection=tca_proj,
                )
                geom = eig_info.get("geom_meta") or compute_pointing_geometry(x_pred[:3], s_asset.sensor_config.station, t_obs)
                if not geom.get("available", False):
                    reasons.append(str(geom.get("availability_reason") or "SENSOR_UNAVAILABLE"))
                if not eig_info["valid"] and eig_info.get("rejection_reason"):
                    reasons.append(str(eig_info["rejection_reason"]))
                elif eig_info["valid"] and eig_info["eig_logdet_nats"] < float(config.min_eig_nats):
                    reasons.append(f"LOW_INFORMATION_GAIN ({eig_info['eig_logdet_nats']:.4f} < {config.min_eig_nats})")

                feasible = len(reasons) == 0
                if feasible:
                    feasible_counts[tid] = feasible_counts.get(tid, 0) + 1
                    max_eig_by_target[tid] = max(max_eig_by_target.get(tid, 0.0), eig_info["eig_logdet_nats"])

                opportunities.append({
                    "opportunity_id": opp_id,
                    "slot_idx": slot_idx,
                    "track_id": tid,
                    "norad_id": tgt.get("norad_id"),
                    "object_name": tgt.get("object_name"),
                    "sensor_id": s_asset.sensor_id,
                    "sensor_type": s_asset.sensor_type,
                    "station": s_asset.station_name,
                    "start_utc": t_obs.isoformat().replace("+00:00", "Z"),
                    "end_utc": t_end.isoformat().replace("+00:00", "Z"),
                    "start_offset_s": float(slot_idx * step_s),
                    "end_offset_s": float(slot_idx * step_s + dur),
                    "obs_duration_seconds": dur,
                    "min_slew_seconds": float(s_asset.min_slew_seconds),
                    "azimuth_deg": round(float(geom["azimuth_deg"]), 3),
                    "elevation_deg": round(float(geom["elevation_deg"]), 3),
                    "pointing_range_km": round(float(geom["pointing_range_km"]), 3) if geom.get("pointing_range_km") is not None else None,
                    "measurement_mode": sensor_metadata(s_asset.sensor_config)["measurement_mode"],
                    "measurement_dim": sensor_metadata(s_asset.sensor_config)["measurement_dim"],
                    "expected_measurement_cov_trace": eig_info.get("expected_measurement_cov_trace"),
                    "expected_quality_snr_db": eig_info.get("expected_quality_snr_db"),
                    "eig_logdet_nats": round(float(eig_info["eig_logdet_nats"]), 5),
                    "pos_eig_logdet_nats": round(float(eig_info.get("pos_eig_logdet_nats") or 0.0), 5),
                    "trace_reduction_km2": round(float(eig_info["trace_reduction_km2"]), 5),
                    "pos_sigma_reduction_km": round(float(eig_info["pos_sigma_reduction_km"]), 5),
                    "conjunction_miss_var_reduction_km2": round(float(eig_info["conjunction_miss_var_reduction_km2"]), 5),
                    "conjunction_eig_nats": round(float(eig_info["conjunction_eig_nats"]), 5),
                    "resource_cost": float(s_asset.resource_cost),
                    "suitability_weight": float(s_asset.suitability_weight),
                    "feasible": feasible,
                    "rejection_reasons": reasons,
                    "provenance": "PREDICTED / SIMULATED_SENSOR",
                })

    priorities = compute_target_priorities(
        targets,
        planning_start_utc=t_start,
        config=config,
        feasible_counts_by_target=feasible_counts,
        max_eig_by_target=max_eig_by_target,
        propagator=prop,
        process_noise=process_noise,
    )
    prio_map = {p["track_id"]: p for p in priorities}

    # Compute transparent observation utility breakdown per opportunity
    max_eig = max((o["eig_logdet_nats"] for o in opportunities if o["feasible"]), default=1.0) or 1.0
    max_ceig = max((o["conjunction_eig_nats"] for o in opportunities if o["feasible"]), default=1.0) or 1.0
    for opp in opportunities:
        tp = prio_map[opp["track_id"]]
        prio_val = float(tp["priority_score"])
        eig_norm = opp["eig_logdet_nats"] / max(1e-9, max_eig)
        ceig_norm = opp["conjunction_eig_nats"] / max(1e-9, max_ceig)
        suit_norm = min(1.0, opp["suitability_weight"] / 1.2)
        cost_norm = min(1.0, opp["resource_cost"])

        if config.mode == "NO_RETASKING":
            util = 0.0
        elif config.mode == "UNCERTAINTY_ONLY":
            util = float(tp["components"]["uncertainty_norm"]) - 0.1 * cost_norm
        elif config.mode == "PRIORITY_ONLY":
            util = prio_val - 0.1 * cost_norm
        elif config.mode == "INFORMATION_GAIN":
            util = config.w_util_eig * eig_norm + config.w_util_suitability * suit_norm - config.w_util_cost * cost_norm
        else:
            # Conjunction-aware info gain: scale priority contribution by eig_norm so low-EIG obs stays low-utility!
            gated_prio = prio_val * min(1.0, eig_norm * 2.0)
            util = (
                config.w_util_eig * eig_norm
                + config.w_util_priority * gated_prio
                + config.w_util_conjunction_eig * ceig_norm
                + config.w_util_suitability * suit_norm
                - config.w_util_cost * cost_norm
            )

        opp["target_priority_score"] = prio_val
        opp["utility_components"] = {
            "eig_norm": round(eig_norm, 4),
            "conjunction_eig_norm": round(ceig_norm, 4),
            "target_priority": round(prio_val, 4),
            "suitability_norm": round(suit_norm, 4),
            "cost_penalty": round(cost_norm, 4),
        }
        opp["utility_score"] = round(float(util), 5) if opp["feasible"] else 0.0

    return {
        "planning_start_utc": t_start.isoformat().replace("+00:00", "Z"),
        "planning_end_utc": (t_start + timedelta(seconds=horizon_s)).isoformat().replace("+00:00", "Z"),
        "simulation_label": SIMULATED_LABEL,
        "truth_vectors_exposed": False,
        "priorities": priorities,
        "opportunities": opportunities,
        "feasible_count": sum(1 for o in opportunities if o["feasible"]),
        "total_count": len(opportunities),
    }


def validate_schedule_constraints(
    schedule: Sequence[Mapping[str, Any]],
    *,
    sensors: Sequence[SimulatedSensorAsset],
    config: RetaskingPlannerConfig,
) -> dict[str, Any]:
    """Verify hard sensor overlap, slew, visibility, duplicate, and capacity constraints."""
    sensor_map = {s.sensor_id: s for s in sensors}
    violations: list[dict[str, Any]] = []
    by_sensor: dict[str, list[Mapping[str, Any]]] = {}
    seen_ids: set[str] = set()

    if len(schedule) > int(config.global_max_observations):
        violations.append({
            "type": "GLOBAL_CAPACITY_EXCEEDED",
            "detail": f"{len(schedule)} > {config.global_max_observations}",
        })

    for item in schedule:
        oid = str(item["opportunity_id"])
        if oid in seen_ids:
            violations.append({"type": "DUPLICATE_OPPORTUNITY", "opportunity_id": oid})
        seen_ids.add(oid)
        if not item.get("feasible", False):
            violations.append({"type": "INFEASIBLE_SCHEDULED", "opportunity_id": oid})
        sid = str(item["sensor_id"])
        if sid not in sensor_map:
            violations.append({"type": "UNKNOWN_SENSOR", "opportunity_id": oid, "sensor_id": sid})
            continue
        by_sensor.setdefault(sid, []).append(item)

    for sid, items in by_sensor.items():
        s_asset = sensor_map[sid]
        if len(items) > int(s_asset.max_observations):
            violations.append({
                "type": "SENSOR_CAPACITY_EXCEEDED",
                "sensor_id": sid,
                "detail": f"{len(items)} > {s_asset.max_observations}",
            })
        ordered = sorted(items, key=lambda o: (str(o["start_utc"]), str(o["opportunity_id"])))
        for k in range(1, len(ordered)):
            prev = ordered[k - 1]
            curr = ordered[k]
            gap = (_parse_utc(curr["start_utc"]) - _parse_utc(prev["end_utc"])).total_seconds()
            if gap < -1e-9:
                violations.append({
                    "type": "SENSOR_TIME_OVERLAP",
                    "sensor_id": sid,
                    "opps": [prev["opportunity_id"], curr["opportunity_id"]],
                    "gap_s": gap,
                })
            if str(prev["track_id"]) != str(curr["track_id"]):
                req_slew = s_asset.slew_time_seconds(
                    float(prev["azimuth_deg"]),
                    float(prev["elevation_deg"]),
                    float(curr["azimuth_deg"]),
                    float(curr["elevation_deg"]),
                )
                if gap + 1e-9 < req_slew:
                    violations.append({
                        "type": "SLEW_CONSTRAINT_VIOLATION",
                        "sensor_id": sid,
                        "opps": [prev["opportunity_id"], curr["opportunity_id"]],
                        "gap_s": gap,
                        "required_slew_s": req_slew,
                    })

    return {
        "valid": len(violations) == 0,
        "violation_count": len(violations),
        "violations": violations,
    }


def _can_append_to_sensor(
    last_item: Mapping[str, Any] | None,
    cand: Mapping[str, Any],
    s_asset: SimulatedSensorAsset,
) -> tuple[bool, str | None, float]:
    if last_item is None:
        return True, None, 0.0
    gap = (_parse_utc(cand["start_utc"]) - _parse_utc(last_item["end_utc"])).total_seconds()
    if gap < -1e-9:
        return False, "OVERLAPS_SENSOR_ASSIGNMENT", 0.0
    if str(last_item["track_id"]) != str(cand["track_id"]):
        req_slew = s_asset.slew_time_seconds(
            float(last_item["azimuth_deg"]),
            float(last_item["elevation_deg"]),
            float(cand["azimuth_deg"]),
            float(cand["elevation_deg"]),
        )
        if gap + 1e-9 < req_slew:
            return False, f"SLEW_CONSTRAINT ({gap:.1f}s < {req_slew:.1f}s)", req_slew
        return True, None, req_slew
    return True, None, 0.0


def plan_observation_schedule(
    *,
    targets: Sequence[Mapping[str, Any]],
    sensors: Sequence[SimulatedSensorAsset],
    planning_start_utc: datetime,
    config: RetaskingPlannerConfig = RetaskingPlannerConfig(),
    locked_completed: Sequence[Mapping[str, Any]] = (),
    previous_pending_ids: set[str] | None = None,
    propagator: UncertaintyPropagator | None = None,
    process_noise: ProcessNoiseConfig = ProcessNoiseConfig(),
) -> dict[str, Any]:
    """Deterministically select feasible non-conflicting observations under resource & slew constraints."""
    opp_bundle = generate_observation_opportunities(
        targets=targets,
        sensors=sensors,
        planning_start_utc=planning_start_utc,
        config=config,
        propagator=propagator,
        process_noise=process_noise,
    )
    opportunities = opp_bundle["opportunities"]
    sensor_map = {s.sensor_id: s for s in sensors}
    prev_ids = set(previous_pending_ids or ())

    # Seed immutable completed historical observations first
    scheduled: list[dict[str, Any]] = [
        {**dict(item), "status": "COMPLETED", "locked": True}
        for item in locked_completed
    ]
    used_opp_ids = {str(item["opportunity_id"]) for item in scheduled}
    last_by_sensor: dict[str, Mapping[str, Any]] = {}
    counts_by_sensor: dict[str, int] = {s.sensor_id: 0 for s in sensors}
    locked_dt_end: datetime | None = None
    for item in sorted(scheduled, key=lambda o: (str(o["start_utc"]), str(o["opportunity_id"]))):
        sid = str(item["sensor_id"])
        counts_by_sensor[sid] = counts_by_sensor.get(sid, 0) + 1
        last_by_sensor[sid] = item
        item_end_dt = _parse_utc(item["end_utc"])
        if locked_dt_end is None or item_end_dt > locked_dt_end:
            locked_dt_end = item_end_dt

    remaining_global = max(0, int(config.global_max_observations) - len(scheduled))
    feasible_cands = [
        o for o in opportunities
        if o["feasible"]
        and o["opportunity_id"] not in used_opp_ids
        and (locked_dt_end is None or (_parse_utc(o["start_utc"]) - locked_dt_end).total_seconds() >= -1e-9)
    ]

    # Add optional schedule-stability bonus when continuing a previous pending assignment
    eff_utility: dict[str, float] = {}
    for o in feasible_cands:
        base_u = float(o["utility_score"])
        sig = f"{o['start_utc']}|{o['track_id']}|{o['sensor_id']}"
        is_prev = bool(prev_ids and (o["opportunity_id"] in prev_ids or sig in prev_ids))
        bonus = float(config.retask_switch_penalty) if is_prev else 0.0
        eff_utility[o["opportunity_id"]] = base_u + bonus

    chosen_pending: list[dict[str, Any]] = []
    rejected_cands: list[dict[str, Any]] = []

    if config.mode == "NO_RETASKING" and remaining_global > 0:
        # Static non-adaptive baseline: chronological fixed-order per sensor up to capacity
        cands_sorted = sorted(feasible_cands, key=lambda o: (float(o["start_offset_s"]), o["sensor_id"], o["track_id"]))
    else:
        cands_sorted = sorted(feasible_cands, key=lambda o: (-eff_utility[o["opportunity_id"]], float(o["start_offset_s"]), o["opportunity_id"]))

    if config.optimizer_method == "exact_search" and config.mode != "NO_RETASKING" and len(feasible_cands) <= 45 and remaining_global > 0:
        # Group into per-sensor exact optimization + global top-K merge per slot (deterministic branch & bound with diversity)
        # First optimize per sensor with weighted interval DP / backtracking, then enforce global cap
        # Because tracks share cross-target information value, apply exact backtracking over top-ranked candidates
        pool = sorted(feasible_cands, key=lambda o: (-eff_utility[o["opportunity_id"]], o["opportunity_id"]))[:18]
        pool.sort(key=lambda o: (float(o["start_offset_s"]), o["opportunity_id"]))
        n_pool = len(pool)
        best_val = -1e18
        best_pick: list[int] = []
        suffix_max = [0.0] * (n_pool + 1)
        for i in range(n_pool - 1, -1, -1):
            suffix_max[i] = suffix_max[i + 1] + max(0.0, eff_utility[pool[i]["opportunity_id"]])

        cur_last = dict(last_by_sensor)
        cur_cnt = dict(counts_by_sensor)

        def _search(idx: int, picked: list[int], cur_sum: float, cap_rem: int) -> None:
            nonlocal best_val, best_pick
            if cur_sum > best_val + 1e-12:
                best_val = cur_sum
                best_pick = list(picked)
            if idx >= n_pool or cap_rem <= 0:
                return
            if cur_sum + suffix_max[idx] <= best_val + 1e-12:
                return
            cand = pool[idx]
            sid = cand["sensor_id"]
            s_asset = sensor_map[sid]
            if cur_cnt.get(sid, 0) < int(s_asset.max_observations):
                ok, _, _ = _can_append_to_sensor(cur_last.get(sid), cand, s_asset)
                if ok:
                    prev_l = cur_last.get(sid)
                    cur_last[sid] = cand
                    cur_cnt[sid] = cur_cnt.get(sid, 0) + 1
                    picked.append(idx)
                    _search(idx + 1, picked, cur_sum + eff_utility[cand["opportunity_id"]], cap_rem - 1)
                    picked.pop()
                    cur_cnt[sid] -= 1
                    if prev_l is None:
                        cur_last.pop(sid, None)
                    else:
                        cur_last[sid] = prev_l
            _search(idx + 1, picked, cur_sum, cap_rem)

        _search(0, [], 0.0, remaining_global)
        chosen_set = {pool[i]["opportunity_id"] for i in best_pick}
        for o in cands_sorted:
            if o["opportunity_id"] in chosen_set:
                sid = o["sensor_id"]
                req_slew = 0.0
                if last_by_sensor.get(sid) is not None and str(last_by_sensor[sid]["track_id"]) != str(o["track_id"]):
                    req_slew = sensor_map[sid].slew_time_seconds(
                        float(last_by_sensor[sid]["azimuth_deg"]),
                        float(last_by_sensor[sid]["elevation_deg"]),
                        float(o["azimuth_deg"]),
                        float(o["elevation_deg"]),
                    )
                chosen_pending.append({
                    **o,
                    "status": "SCHEDULED",
                    "locked": False,
                    "slew_required_seconds": round(req_slew, 2),
                    "selection_reason": (
                        f"Selected by {config.mode} optimizer (utility={eff_utility[o['opportunity_id']]:.3f}, "
                        f"EIG={o['eig_logdet_nats']:.3f} nats, cost={o['resource_cost']:.2f})"
                    ),
                })
                last_by_sensor[sid] = o
                counts_by_sensor[sid] = counts_by_sensor.get(sid, 0) + 1
            else:
                rejected_cands.append({
                    "opportunity_id": o["opportunity_id"],
                    "track_id": o["track_id"],
                    "sensor_id": o["sensor_id"],
                    "reason": "OUTRANKED_OR_CONFLICTED",
                    "utility_score": o["utility_score"],
                })
    else:
        for o in cands_sorted:
            sid = o["sensor_id"]
            s_asset = sensor_map[sid]
            if len(chosen_pending) >= remaining_global:
                rejected_cands.append({
                    "opportunity_id": o["opportunity_id"],
                    "track_id": o["track_id"],
                    "sensor_id": sid,
                    "reason": "GLOBAL_CAPACITY_REACHED",
                    "utility_score": o["utility_score"],
                })
                continue
            if counts_by_sensor.get(sid, 0) >= int(s_asset.max_observations):
                rejected_cands.append({
                    "opportunity_id": o["opportunity_id"],
                    "track_id": o["track_id"],
                    "sensor_id": sid,
                    "reason": "SENSOR_CAPACITY_REACHED",
                    "utility_score": o["utility_score"],
                })
                continue
            ok, conflict_reason, req_slew = _can_append_to_sensor(last_by_sensor.get(sid), o, s_asset)
            if not ok:
                rejected_cands.append({
                    "opportunity_id": o["opportunity_id"],
                    "track_id": o["track_id"],
                    "sensor_id": sid,
                    "reason": conflict_reason,
                    "utility_score": o["utility_score"],
                })
                continue
            chosen_pending.append({
                **o,
                "status": "SCHEDULED",
                "locked": False,
                "slew_required_seconds": round(req_slew, 2),
                "selection_reason": (
                    f"Selected by {config.mode} (utility={eff_utility[o['opportunity_id']]:.3f}, "
                    f"EIG={o['eig_logdet_nats']:.3f} nats)"
                ),
            })
            last_by_sensor[sid] = o
            counts_by_sensor[sid] = counts_by_sensor.get(sid, 0) + 1

    # Include infeasible rejections cleanly
    for o in opportunities:
        if not o["feasible"]:
            rejected_cands.append({
                "opportunity_id": o["opportunity_id"],
                "track_id": o["track_id"],
                "sensor_id": o["sensor_id"],
                "reason": "; ".join(o["rejection_reasons"]),
                "utility_score": 0.0,
            })

    chosen_pending.sort(key=lambda o: (float(o["start_offset_s"]), o["sensor_id"], o["opportunity_id"]))
    full_schedule = sorted(scheduled + chosen_pending, key=lambda o: (float(o["start_offset_s"]), o["sensor_id"], o["opportunity_id"]))
    validation = validate_schedule_constraints(full_schedule, sensors=sensors, config=config)

    # Summarize sensor resource allocation
    assigned_per_sensor = {s.sensor_id: 0 for s in sensors}
    for item in full_schedule:
        assigned_per_sensor[item["sensor_id"]] = assigned_per_sensor.get(item["sensor_id"], 0) + 1

    return {
        "provenance": "PREDICTED",
        "simulation_label": SIMULATED_LABEL,
        "truth_vectors_exposed": False,
        "mode": config.mode,
        "optimizer_method": config.optimizer_method,
        "global_max_observations": int(config.global_max_observations),
        "planning_start_utc": opp_bundle["planning_start_utc"],
        "planning_end_utc": opp_bundle["planning_end_utc"],
        "priorities": opp_bundle["priorities"],
        "opportunities": opportunities,
        "feasible_opportunities_count": opp_bundle["feasible_count"],
        "total_opportunities_count": opp_bundle["total_count"],
        "schedule": full_schedule,
        "completed_count": len(scheduled),
        "pending_count": len(chosen_pending),
        "rejected_candidates": rejected_cands,
        "sensors_status": [s.to_dict(assigned_count=assigned_per_sensor[s.sensor_id]) for s in sensors],
        "constraint_validation": validation,
        "total_expected_eig_nats": round(float(sum(o.get("eig_logdet_nats", 0.0) for o in chosen_pending)), 5),
        "total_resource_cost": round(float(sum(o.get("resource_cost", 0.0) for o in chosen_pending)), 4),
    }


def diff_schedules(
    prev_schedule: Sequence[Mapping[str, Any]],
    new_schedule: Sequence[Mapping[str, Any]],
    *,
    reason: str = "DYNAMIC_REPLAN",
) -> dict[str, Any]:
    """Compute human-inspectable delta between previous and replanned observation schedules."""
    prev_map = {str(o["opportunity_id"]): o for o in prev_schedule}
    new_map = {str(o["opportunity_id"]): o for o in new_schedule}

    added = [dict(new_map[k]) for k in sorted(new_map.keys() - prev_map.keys())]
    removed = [dict(prev_map[k]) for k in sorted(prev_map.keys() - new_map.keys())]
    unchanged = [k for k in sorted(prev_map.keys() & new_map.keys())]

    # Match per-slot changes to clarify changed sensor/target assignments cleanly
    prev_by_slot: dict[int, list[Mapping[str, Any]]] = {}
    new_by_slot: dict[int, list[Mapping[str, Any]]] = {}
    for o in prev_schedule:
        prev_by_slot.setdefault(int(o.get("slot_idx", 0)), []).append(o)
    for o in new_schedule:
        new_by_slot.setdefault(int(o.get("slot_idx", 0)), []).append(o)

    changed_assignments: list[dict[str, Any]] = []
    for sl in sorted(set(prev_by_slot.keys()) | set(new_by_slot.keys())):
        p_ids = {f"{x['sensor_id']}->{x['track_id']}" for x in prev_by_slot.get(sl, [])}
        n_ids = {f"{x['sensor_id']}->{x['track_id']}" for x in new_by_slot.get(sl, [])}
        if p_ids != n_ids:
            changed_assignments.append({
                "slot_idx": sl,
                "previous": sorted(p_ids),
                "updated": sorted(n_ids),
            })

    total_union = max(1, len(prev_map.keys() | new_map.keys()))
    stability_ratio = float(len(unchanged) / total_union)
    return {
        "reason": reason,
        "added_count": len(added),
        "removed_count": len(removed),
        "unchanged_count": len(unchanged),
        "stability_ratio": round(stability_ratio, 4),
        "added_observations": added,
        "removed_observations": removed,
        "changed_assignments": changed_assignments,
    }


def _build_default_planning_scenario(
    scenario: dict[str, Any] | None = None,
    *,
    seed: int = 91000,
    manoeuvre_on_b: bool = True,
) -> dict[str, Any]:
    """Construct causal 2-object crossing scenario + isolated SIMULATED truth trajectories."""
    if scenario is None:
        try:
            records = load_retasking_reference_pair()
        except Exception:
            records = load_catalogue()
        scenario = select_crossing_scenario(records, DEFAULT_SCENARIO_NORADS, DEFAULT_SCREEN_START_UTC, hours=4.0)

    rec_a = scenario["record_a"]
    rec_b = scenario["record_b"]
    tca_utc = _parse_utc(scenario["event"]["tca_utc"])
    arc_seconds = float(DEFAULT_RETASKING_ARC_MINUTES) * 60.0  # 1800s
    t_anchor = tca_utc - timedelta(seconds=arc_seconds)

    pa, va, _ = propagate_satrec(initialize_satellite(rec_a), t_anchor)
    pb, vb, _ = propagate_satrec(initialize_satellite(rec_b), t_anchor)
    xa_nom = np.array(pa + va, dtype=np.float64)
    xb_nom = np.array(pb + vb, dtype=np.float64)

    cov_m = SimulatedCovarianceModel("baseline")
    age_a = max(0.0, (t_anchor - parse_epoch(rec_a["EPOCH"])).total_seconds() / 3600.0)
    age_b = max(0.0, (t_anchor - parse_epoch(rec_b["EPOCH"])).total_seconds() / 3600.0)
    pa0 = cov_m.build_teme_covariance(xa_nom[:3], xa_nom[3:], age_hours=age_a)
    pb0 = cov_m.build_teme_covariance(xb_nom[:3], xb_nom[3:], age_hours=age_b)

    rng = np.random.default_rng(int(seed))
    xa0_true = xa_nom + _sample_gaussian_from_cov(rng, pa0)
    xb0_true = xb_nom + _sample_gaussian_from_cov(rng, pb0)

    # Evaluate truth at planning slot grid (every 120s over 1800s -> 16 steps)
    offsets = np.linspace(0.0, arc_seconds, 16, dtype=np.float64)
    states_true_a = propagate_cowell_j2_grid(xa0_true, offsets)
    if manoeuvre_on_b:
        imp_b = simulate_truth_with_impulse(
            xb0_true,
            offsets,
            injection_offset_seconds=360.0,
            ric_direction="I",
            delta_v_km_s=0.002,  # 2 m/s simulated manoeuvre in isolated benchmark truth
        )
        states_true_b = imp_b["states_true"]
    else:
        states_true_b = propagate_cowell_j2_grid(xb0_true, offsets)

    tca_iso = tca_utc.isoformat().replace("+00:00", "Z")
    miss0 = float(scenario["event"]["miss_distance_km"])
    targets = [
        {
            "track_id": "TRK-30802",
            "norad_id": int(rec_a["NORAD_CAT_ID"]),
            "object_name": str(rec_a["OBJECT_NAME"]),
            "lifecycle_state": "CONFIRMED",
            "state_teme": xa_nom.copy(),
            "cov_teme": pa0.copy(),
            "epoch_utc": t_anchor.isoformat().replace("+00:00", "Z"),
            "conjunction_partner_track_id": "TRK-33741",
            "conjunction_tca_utc": tca_iso,
            "conjunction_miss_km": round(miss0, 4),
            "anomaly_classification": "NORMAL",
            "anomaly_score": 0.0,
        },
        {
            "track_id": "TRK-33741",
            "norad_id": int(rec_b["NORAD_CAT_ID"]),
            "object_name": str(rec_b["OBJECT_NAME"]),
            "lifecycle_state": "CONFIRMED",
            "state_teme": xb_nom.copy(),
            "cov_teme": pb0.copy(),
            "epoch_utc": t_anchor.isoformat().replace("+00:00", "Z"),
            "conjunction_partner_track_id": "TRK-30802",
            "conjunction_tca_utc": tca_iso,
            "conjunction_miss_km": round(miss0, 4),
            "anomaly_classification": "NORMAL",
            "anomaly_score": 0.0,
        },
    ]

    return {
        "scenario": scenario,
        "t_anchor": t_anchor,
        "tca_utc": tca_utc,
        "offsets": offsets,
        "targets": targets,
        "truth_by_track": {
            "TRK-30802": states_true_a,
            "TRK-33741": states_true_b,
        },
    }


def run_retasking_scheduler_benchmark(
    *,
    scenario: dict[str, Any] | None = None,
    modes: Sequence[str] = SCHEDULING_MODES,
    seeds: Sequence[int] = (91000, 91001, 91002),
    global_max_observations: int = 6,
) -> dict[str, Any]:
    """Closed-loop multi-seed comparison across all 5 scheduling modes with strict truth isolation."""
    for m in modes:
        if m not in SCHEDULING_MODES:
            raise ValueError(f"Unknown mode {m!r}; expected {SCHEDULING_MODES}")
    if not seeds:
        raise ValueError("seeds must be non-empty")

    t0 = time.perf_counter()
    sensors = default_simulated_sensor_network()
    sensor_map = {s.sensor_id: s for s in sensors}
    propagator = UncertaintyPropagator()
    process_noise = ProcessNoiseConfig("cwna_ric")

    summary_by_mode: dict[str, dict[str, Any]] = {}

    for mode in modes:
        trial_rows: list[dict[str, Any]] = []
        for sd in seeds:
            rng = np.random.default_rng(int(sd) + 777)
            sc = _build_default_planning_scenario(scenario=scenario, seed=int(sd), manoeuvre_on_b=True)
            t_anchor = sc["t_anchor"]
            tca_utc = sc["tca_utc"]
            offsets = sc["offsets"]
            truth_by_track = sc["truth_by_track"]
            targets = sc["targets"]
            tgt_map = {t["track_id"]: t for t in targets}
            monitor = TrackAnomalyMonitor(estimator_type="ekf")

            cfg = RetaskingPlannerConfig(
                mode=mode,
                optimizer_method="exact_search",
                planning_horizon_seconds=1800.0,
                slot_step_seconds=120.0,
                global_max_observations=int(global_max_observations),
            )

            prior_trace_sum = sum(cov_6x6_metrics(t["cov_teme"])["pos_trace_km2"] for t in targets)
            prior_logdet_sum = sum(_log_det_psd(t["cov_teme"]) for t in targets)

            # Propagate prior covariances baseline to TCA for relative conjunction sigma comparison
            pa_prior_tca = _propagate_state_and_cov(targets[0]["state_teme"], targets[0]["cov_teme"], 1800.0, propagator, process_noise)[1]
            pb_prior_tca = _propagate_state_and_cov(targets[1]["state_teme"], targets[1]["cov_teme"], 1800.0, propagator, process_noise)[1]
            rel_prior_nom = targets[0]["state_teme"][:3] - targets[1]["state_teme"][:3]
            u_m0 = rel_prior_nom / max(1e-9, float(np.linalg.norm(rel_prior_nom)))
            conj_var_prior = float(u_m0.T @ _symmetrize(pa_prior_tca[:3, :3] + pb_prior_tca[:3, :3]) @ u_m0)

            locked_completed: list[dict[str, Any]] = []
            prev_pending_ids: set[str] | None = None
            active_plan: dict[str, Any] | None = None
            obs_arrived_since_plan = True
            replan_count = 0
            stability_scores: list[float] = []
            violations_total = 0
            missed_feasible_total = 0

            # Closed-loop step over slots up to 1680s
            for sl_idx in range(len(offsets) - 1):
                t_now = t_anchor + timedelta(seconds=float(offsets[sl_idx]))
                t_now_iso = t_now.isoformat().replace("+00:00", "Z")
                rem_horizon_s = max(120.0, (tca_utc - t_now).total_seconds() - 60.0)
                # Advance filter states & covariances causally to t_now
                for tgt in targets:
                    ep_dt = _parse_utc(tgt["epoch_utc"])
                    dt_adv = max(0.0, (t_now - ep_dt).total_seconds())
                    if dt_adv > 1e-6:
                        xn, pn = _propagate_state_and_cov(tgt["state_teme"], tgt["cov_teme"], dt_adv, propagator, process_noise)
                        tgt["state_teme"] = xn
                        tgt["cov_teme"] = pn
                        tgt["epoch_utc"] = t_now_iso

                if active_plan is None or (mode != "NO_RETASKING" and obs_arrived_since_plan):
                    step_cfg = RetaskingPlannerConfig(
                        mode=mode,
                        optimizer_method="exact_search",
                        planning_horizon_seconds=rem_horizon_s,
                        slot_step_seconds=120.0,
                        global_max_observations=int(global_max_observations),
                    )
                    plan = plan_observation_schedule(
                        targets=targets,
                        sensors=sensors,
                        planning_start_utc=t_now,
                        config=step_cfg,
                        locked_completed=locked_completed,
                        previous_pending_ids=prev_pending_ids,
                        propagator=propagator,
                        process_noise=process_noise,
                    )
                    active_plan = plan
                    obs_arrived_since_plan = False
                    if not plan["constraint_validation"]["valid"]:
                        violations_total += plan["constraint_validation"]["violation_count"]

                    if sl_idx == 0:
                        missed_feasible_total = max(0, plan["feasible_opportunities_count"] - plan["pending_count"])

                    future_sig = lambda o: f"{o['start_utc']}|{o['track_id']}|{o['sensor_id']}"
                    if prev_pending_ids is not None:
                        curr_pending_sigs = {
                            future_sig(o)
                            for o in plan["schedule"]
                            if not o.get("locked") and _parse_utc(o["start_utc"]) >= t_now
                        }
                        if curr_pending_sigs != prev_pending_ids:
                            replan_count += 1
                        union_cnt = max(1, len(prev_pending_ids | curr_pending_sigs))
                        stability_scores.append(len(prev_pending_ids & curr_pending_sigs) / union_cnt)
                    prev_pending_ids = {
                        future_sig(o)
                        for o in plan["schedule"]
                        if not o.get("locked") and _parse_utc(o["start_utc"]) > t_now
                    }
                else:
                    plan = active_plan
                    future_sig = lambda o: f"{o['start_utc']}|{o['track_id']}|{o['sensor_id']}"
                    prev_pending_ids = {
                        future_sig(o)
                        for o in plan["schedule"]
                        if not o.get("locked") and _parse_utc(o["start_utc"]) > t_now
                    }

                # Execute observations scheduled at current slot t_now using ISOLATED truth -> simulated z
                slot_execs = [o for o in plan["schedule"] if not o.get("locked") and o["start_utc"] == t_now_iso]
                if slot_execs:
                    obs_arrived_since_plan = True
                for obs_opp in slot_execs:
                    tid = str(obs_opp["track_id"])
                    sid = str(obs_opp["sensor_id"])
                    s_asset = sensor_map[sid]
                    s_cfg = s_asset.sensor_config
                    tgt = tgt_map[tid]
                    x_true_k = truth_by_track[tid][sl_idx]

                    z_clean, _, g_meta = predict_sensor_measurement_and_jacobian(x_true_k, t_now, s_cfg)
                    if not g_meta.get("available", False):
                        continue
                    r_cov = _sensor_r_cov(s_cfg, g_meta)
                    noise = _sample_gaussian_from_cov(rng, r_cov)
                    z_meas = z_clean + noise

                    # Causal EKF update (sees ONLY z_meas and tgt nominal prediction)
                    h_pred, h_jac, _ = predict_sensor_measurement_and_jacobian(tgt["state_teme"], t_now, s_cfg)
                    nu = z_meas - h_pred
                    s_mat = _symmetrize(h_jac @ tgt["cov_teme"] @ h_jac.T + r_cov)
                    k_gain = np.linalg.solve(s_mat, h_jac @ tgt["cov_teme"]).T
                    x_post = tgt["state_teme"] + k_gain @ nu
                    i_kh = np.eye(6, dtype=np.float64) - k_gain @ h_jac
                    p_post = _symmetrize(i_kh @ tgt["cov_teme"] @ i_kh.T + k_gain @ r_cov @ k_gain.T)

                    ev_anom = monitor.process_observation_evidence(
                        track_id=tid,
                        timestamp_utc=t_now,
                        sensor_id=sid,
                        sensor_type=s_asset.sensor_type,
                        residual=nu,
                        innovation_covariance=s_mat,
                        observation_id=obs_opp["opportunity_id"],
                        angle_indices=sensor_metadata(s_cfg)["angle_indices"],
                        pos_state_delta_km=float(np.linalg.norm(x_post[:3] - tgt["state_teme"][:3])),
                    )
                    tgt["state_teme"] = x_post
                    tgt["cov_teme"] = p_post
                    tgt["anomaly_classification"] = ev_anom.get("classification", tgt["anomaly_classification"])
                    tgt["anomaly_score"] = float(ev_anom.get("anomaly_score", tgt["anomaly_score"]))
                    locked_completed.append({**obs_opp, "status": "COMPLETED", "locked": True})

            # Propagate final estimated tracks to TCA (last index = 1800s) and evaluate vs isolated truth
            pos_errs = []
            vel_errs = []
            post_trace_sum = 0.0
            post_logdet_sum = 0.0
            tca_covs = {}
            tca_states = {}
            for tgt in targets:
                tid = tgt["track_id"]
                dt_rem = max(0.0, (tca_utc - _parse_utc(tgt["epoch_utc"])).total_seconds())
                xf, pf = _propagate_state_and_cov(tgt["state_teme"], tgt["cov_teme"], dt_rem, propagator, process_noise)
                tca_states[tid] = xf
                tca_covs[tid] = pf
                xt = truth_by_track[tid][-1]
                pos_errs.append(float(np.linalg.norm(xf[:3] - xt[:3])))
                vel_errs.append(float(np.linalg.norm(xf[3:] - xt[3:])))
                post_trace_sum += cov_6x6_metrics(pf)["pos_trace_km2"]
                post_logdet_sum += _log_det_psd(pf)

            rel_post = tca_states["TRK-30802"][:3] - tca_states["TRK-33741"][:3]
            u_mp = rel_post / max(1e-9, float(np.linalg.norm(rel_post)))
            p_rel_post = _symmetrize(tca_covs["TRK-30802"][:3, :3] + tca_covs["TRK-33741"][:3, :3])
            conj_var_post = float(u_mp.T @ p_rel_post @ u_mp)
            conj_var_red_pct = ((conj_var_prior - conj_var_post) / max(1e-12, conj_var_prior)) * 100.0

            obs_used = len(locked_completed)
            util_rate = obs_used / max(1, int(global_max_observations))
            logdet_red = max(0.0, 0.5 * (prior_logdet_sum - post_logdet_sum))
            eff = logdet_red / max(1, obs_used) if obs_used > 0 else 0.0

            trial_rows.append({
                "seed": int(sd),
                "pos_rmse_km": float(np.sqrt(np.mean(np.square(pos_errs)))),
                "vel_rmse_km_s": float(np.sqrt(np.mean(np.square(vel_errs)))),
                "trace_reduction_km2": max(0.0, prior_trace_sum - post_trace_sum),
                "logdet_reduction_nats": logdet_red,
                "conjunction_var_reduction_pct": conj_var_red_pct,
                "observations_executed": obs_used,
                "utilization_rate": util_rate,
                "missed_feasible_opportunities": missed_feasible_total,
                "efficiency_nats_per_obs": eff,
                "constraint_violations": violations_total,
                "replan_count": replan_count,
                "mean_stability": float(np.mean(stability_scores)) if stability_scores else 1.0,
            })

        def _stats(key: str) -> dict[str, float]:
            vals = [float(r[key]) for r in trial_rows]
            return {
                "mean": round(float(np.mean(vals)), 5),
                "std": round(float(np.std(vals, ddof=0)), 5),
            }

        summary_by_mode[mode] = {
            "mode": mode,
            "n_trials": len(trial_rows),
            "pos_rmse_km": _stats("pos_rmse_km"),
            "vel_rmse_km_s": _stats("vel_rmse_km_s"),
            "trace_reduction_km2": _stats("trace_reduction_km2"),
            "logdet_reduction_nats": _stats("logdet_reduction_nats"),
            "conjunction_var_reduction_pct": _stats("conjunction_var_reduction_pct"),
            "utilization_rate": _stats("utilization_rate"),
            "mean_missed_feasible": _stats("missed_feasible_opportunities"),
            "efficiency_nats_per_obs": _stats("efficiency_nats_per_obs"),
            "mean_observations_executed": _stats("observations_executed"),
            "mean_stability": _stats("mean_stability"),
            "mean_replan_count": _stats("replan_count"),
            "total_constraint_violations": int(sum(r["constraint_violations"] for r in trial_rows)),
        }

    return {
        "provenance": "EVALUATION",
        "simulation_label": SIMULATED_LABEL,
        "operational_observations": False,
        "truth_vectors_exposed": False,
        "collision_probability_valid": False,
        "seeds": [int(s) for s in seeds],
        "global_max_observations": int(global_max_observations),
        "strategies": summary_by_mode,
        "runtime_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }
