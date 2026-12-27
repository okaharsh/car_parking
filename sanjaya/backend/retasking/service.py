"""Stage 3A Stateful Backend Orchestrator for Intelligent Sensor Retasking.

Integrates completed Day 1 (scenario + uncertainty + calibrated Milestone 2A causal
anomaly detection), Stage 2B (Almaty ground-station visibility + simulated two-way
light-time LiDAR + Joseph-form EKF), and Stage 2C (3D decision-impact & baseline
policies) into a step-by-step stateful backend service.

SCIENTIFIC & PROVENANCE BOUNDARIES:
- This module is purely an integration orchestrator; no estimation or scoring math
  from Day 1 / Stage 2B / Stage 2C is altered.
- Causal anomaly separation is strictly enforced: ONLY detector outputs
  (anomaly_flagged, trigger_offset_seconds, max_persistent_nis_pre) are exposed to
  filter covariance inflation and retasking policy scoring. Hidden simulator truth
  (true delta-V, direction, injection time, initial error dx0) never enters any
  policy or target recommendation.
- Outputs never claim operational collision probability (Pc) or autonomous collision
  avoidance. All LiDAR observations and posterior covariances are explicitly SIMULATED.
"""

from __future__ import annotations

import math
import threading
from datetime import datetime, timedelta, timezone
from typing import Any

import numpy as np

from backend.orbital.propagator import load_catalogue
from backend.retasking.ekf import (
    ProcessNoiseConfig,
    _propagate_state_and_cov,
    _symmetrize,
    run_multisensor_ekf,
    run_multisensor_fusion_comparison,
)
from backend.retasking.frames import ALMATY_STATION, TERMINATOR_OPTICAL_STATION, compute_pointing_geometry
from backend.retasking.lidar import (
    SimulatedLidarConfig,
    predict_lidar_measurement_and_jacobian,
    wrap_angle_rad,
)
from backend.retasking.optical import SimulatedOpticalConfig
from backend.retasking.radar import SimulatedRadarConfig
from backend.retasking.anomaly import (
    ANOMALY_CLASSIFICATIONS,
    ANOMALY_DETECTOR_NAMES,
    AnomalyDetectorConfig,
)
from backend.retasking.anomaly_benchmark import (
    ANOMALY_BENCHMARK_SCENARIOS,
    _run_single_anomaly_trial,
    run_anomaly_benchmark,
)
from backend.retasking.tracking import (
    AMBIGUITY_POLICIES,
    ASSOCIATION_STRATEGIES,
    ESTIMATOR_TYPES,
    MultiTargetTracker,
    TrackManagementConfig,
)
from backend.retasking.ukf import UKFConfig
from backend.retasking.ukf_benchmark import BENCHMARK_SCENARIOS, run_ekf_vs_ukf_benchmark
from backend.retasking.ml_correction import (
    MLCorrectionConfig,
    train_and_evaluate_ml_corrector,
)
from backend.retasking.scheduler import (
    OPTIMIZER_METHODS,
    SCHEDULING_MODES,
    RetaskingPlannerConfig,
    SimulatedSensorAsset,
    default_simulated_sensor_network,
    diff_schedules,
    generate_observation_opportunities,
    plan_observation_schedule,
    run_retasking_scheduler_benchmark,
)
from backend.retasking.tracking_benchmark import (
    build_multi_object_tracking_scenario,
    compare_association_strategies,
    evaluate_tracker_on_scenario,
)
from backend.retasking.policy import (
    encounter_plane_covariance,
    DEFAULT_PRE_RETASK_ARC_SECONDS,
    DEFAULT_PRE_RETASK_CADENCE_SECONDS,
    DEFAULT_PRE_RETASK_WINDOW_THRESHOLD,
    POLICIES,
    RISK_CATEGORIES,
    RISK_THRESHOLDS_KM,
    ManoeuvreUncertaintyConfig,
    _prepare_retasking_context,
    boundary_ambiguity_b,
    build_paired_retasking_trial,
    compute_causal_manoeuvre_covariance,
    gaussian_3d_band_probabilities,
    run_retasking_monte_carlo,
    run_retasking_policy_comparison,
    score_retasking_candidates,
    shannon_entropy_nats,
)
from backend.retasking.scenario import (
    DEFAULT_SCENARIO_NORADS,
    DEFAULT_SCREEN_START_UTC,
    RETASKING_REFERENCE_PATH,
    linear_closest_approach,
    load_retasking_reference_pair,
    select_crossing_scenario,
)
from backend.retasking.uncertainty import UncertaintyPropagator, cov_6x6_metrics
from backend.screening.conjunction import risk_band


SIMULATED_LABEL = "SIMULATED"

POLICY_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "id": "CATALOGUE_ONLY",
        "name": "Catalogue Only",
        "description": "No Stage 2B LiDAR retasking observations; propagates initial prior (plus causal anomaly inflation if flagged) to TCA.",
        "schedules_observations": False,
        "uses_truth_knowledge": False,
    },
    {
        "id": "ROUND_ROBIN",
        "name": "Round Robin",
        "description": "Alternates sequentially between visible orbital objects (NORAD 30802 / 33741) over Almaty station.",
        "schedules_observations": True,
        "uses_truth_knowledge": False,
    },
    {
        "id": "UNCERTAINTY_ONLY",
        "name": "Uncertainty Only",
        "description": "Selects the visible object with larger instantaneous local TEME position covariance trace Tr(P_pos).",
        "schedules_observations": True,
        "uses_truth_knowledge": False,
    },
    {
        "id": "DECISION_IMPACT",
        "name": "Decision Impact (3D Expected Information Gain)",
        "description": (
            "Selects the visible object maximizing expected 3D conjunction risk-band entropy reduction "
            "H_3D(C_pre) - E_z[H_3D(C_post | z)] over Gauss-Hermite simulated observation quadrature."
        ),
        "schedules_observations": True,
        "uses_truth_knowledge": False,
    },
)

VALID_RIC_DIRECTIONS = ("R", "I", "C")
VALID_OBJECT_KEYS = ("object_a", "object_b")
CANONICAL_SENSOR_ORDER = ("optical", "radar", "lidar")


def _validate_strict_int_value(value: Any, field_name: str, *, min_value: int = 0) -> int:
    """Validate genuine integers strictly, rejecting booleans, floats, strings, and None."""
    if isinstance(value, bool) or not isinstance(value, (int, np.integer)):
        raise ValueError(f"Invalid {field_name}: expected integer, got {type(value).__name__}")
    ival = int(value)
    if ival < min_value:
        raise ValueError(f"Invalid {field_name}: must be >= {min_value}")
    return ival


def _validate_strict_positive_float(value: Any, field_name: str) -> float:
    """Validate genuine finite positive numeric inputs, rejecting booleans, NaN, and Inf."""
    if isinstance(value, bool) or not isinstance(value, (int, float, np.integer, np.floating)):
        raise ValueError(f"Invalid {field_name}: expected finite positive number, got {type(value).__name__}")
    fval = float(value)
    if not math.isfinite(fval) or fval <= 0.0:
        raise ValueError(f"Invalid {field_name}: must be finite and > 0")
    return fval


def _validate_strict_finite_float(
    value: Any,
    field_name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
) -> float:
    """Validate finite numeric scalar strictly, rejecting booleans, NaN, and Inf."""
    if isinstance(value, bool) or not isinstance(value, (int, float, np.integer, np.floating)):
        raise ValueError(f"Invalid {field_name}: expected finite number, got {type(value).__name__}")
    fval = float(value)
    if not math.isfinite(fval):
        raise ValueError(f"Invalid {field_name}: must be finite")
    if min_value is not None and fval < min_value:
        raise ValueError(f"Invalid {field_name}: must be >= {min_value}")
    if max_value is not None and fval > max_value:
        raise ValueError(f"Invalid {field_name}: must be <= {max_value}")
    return fval


def canonical_sensor_subset_name(
    enable_optical: bool,
    enable_radar: bool,
    enable_lidar: bool,
) -> str:
    """Return canonical sensor subset label in fixed Optical -> Radar -> LiDAR order."""
    parts = [
        name.upper()
        for name, enabled in zip(CANONICAL_SENSOR_ORDER, (enable_optical, enable_radar, enable_lidar))
        if enabled
    ]
    return "_".join(parts) if parts else "PRIOR"


class RetaskingWorkflowService:
    """Stateful orchestrator for Stage 2A -> Stage 2B -> Stage 2C -> rescreening workflow."""

    def __init__(
        self,
        catalogue: list[dict[str, Any]] | None = None,
        norads: tuple[int, int] = DEFAULT_SCENARIO_NORADS,
        screen_start_utc: datetime = DEFAULT_SCREEN_START_UTC,
        screen_window_hours: float = 4.0,
        covariance_profile: str = "baseline",
        meas_sigma_km: float = 0.15,
        lidar_config: SimulatedLidarConfig | None = None,
        manoeuvre_config: ManoeuvreUncertaintyConfig | None = None,
        process_noise_mode: str = "zero",
        pre_nis_threshold: float = DEFAULT_PRE_RETASK_WINDOW_THRESHOLD,
        auto_initialize: bool = True,
        element_provenance_resolver: Any | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._element_provenance_resolver = element_provenance_resolver
        if catalogue is not None:
            self._catalogue = catalogue
        elif (
            tuple(int(x) for x in norads) == DEFAULT_SCENARIO_NORADS
            and screen_start_utc == DEFAULT_SCREEN_START_UTC
            and RETASKING_REFERENCE_PATH.exists()
        ):
            self._catalogue = load_retasking_reference_pair()
        else:
            self._catalogue = load_catalogue()
        self._norads = norads
        self._screen_start_utc = screen_start_utc
        self._screen_window_hours = float(screen_window_hours)
        self._covariance_profile = covariance_profile
        self._meas_sigma_km = float(meas_sigma_km)
        self._lidar_config = lidar_config or SimulatedLidarConfig()
        self._manoeuvre_config = manoeuvre_config or ManoeuvreUncertaintyConfig()
        self._process_noise = ProcessNoiseConfig(process_noise_mode)
        self._pre_nis_threshold = float(pre_nis_threshold)
        self._propagator = UncertaintyPropagator()

        scenario = select_crossing_scenario(
            self._catalogue,
            norad_pair=self._norads,
            start_utc=self._screen_start_utc,
            hours=self._screen_window_hours,
        )
        self._context = _prepare_retasking_context(
            scenario=scenario,
            covariance_profile=self._covariance_profile,
            meas_sigma_km=self._meas_sigma_km,
            lidar_config=self._lidar_config,
            manoeuvre_config=self._manoeuvre_config,
        )

        self._active_policy: str = "DECISION_IMPACT"
        self._session_config: dict[str, Any] = {}
        self._truth_bundle: dict[str, Any] = {}
        self._causal_detector: dict[str, Any] = {}
        self._states_curr: dict[str, np.ndarray] = {}
        self._covs_curr: dict[str, np.ndarray] = {}
        self._curr_offsets: dict[str, float] = {}
        self._anomaly_applied: dict[str, bool] = {}
        self._slot_idx: int = 0
        self._obs_counts: dict[str, int] = {"object_a": 0, "object_b": 0}
        self._total_obs_used: int = 0
        self._last_observed: str | None = None
        self._cooldown_slots: int = 0
        self._observation_log: list[dict[str, Any]] = []
        self._pre_obs_screening: dict[str, Any] = {}
        self._current_screening: dict[str, Any] = {}
        self._comparison_cache: dict[tuple[Any, ...], dict[str, Any]] = {}
        self._tracking_state: dict[str, Any] | None = None
        self._ukf_config: UKFConfig = UKFConfig()
        self._ukf_comparison_result: dict[str, Any] | None = None
        self._anomaly_config: AnomalyDetectorConfig = AnomalyDetectorConfig()
        self._anomaly_benchmark_result: dict[str, Any] | None = None
        self._anomaly_run_result: dict[str, Any] | None = None
        self._ml_config: MLCorrectionConfig = MLCorrectionConfig()
        self._ml_state: dict[str, Any] | None = None
        self._planner_config: RetaskingPlannerConfig = RetaskingPlannerConfig()
        self._planner_sensors: list[SimulatedSensorAsset] = default_simulated_sensor_network()
        self._planner_plan: dict[str, Any] | None = None
        self._planner_replan_history: list[dict[str, Any]] = []
        self._planner_benchmark_result: dict[str, Any] | None = None
        self._planner_locked_completed: list[dict[str, Any]] = []

        if auto_initialize:
            self.reset_session()

    def _compute_tca_screening(
        self,
        states: dict[str, np.ndarray],
        covs: dict[str, np.ndarray],
        offsets: dict[str, float],
    ) -> dict[str, Any]:
        """Propagate current filter states and covariances to TCA (1800s) and evaluate 3D screening."""
        states_tca: dict[str, np.ndarray] = {}
        covs_tca: dict[str, np.ndarray] = {}
        for key in VALID_OBJECT_KEYS:
            dt_rem = max(0.0, 1800.0 - float(offsets[key]))
            states_tca[key], covs_tca[key] = _propagate_state_and_cov(
                states[key], covs[key], dt_rem, self._propagator, self._process_noise
            )

        rel_est, _ = linear_closest_approach(states_tca["object_a"], states_tca["object_b"])
        d_est = float(np.linalg.norm(rel_est))
        u_est = rel_est / d_est if d_est > 1e-12 else np.array([1.0, 0.0, 0.0], dtype=np.float64)
        p_rel_tca = encounter_plane_covariance(states_tca, covs_tca)
        sigma_miss_tca = math.sqrt(max(0.0, float(u_est.T @ p_rel_tca @ u_est)))
        p_cat = gaussian_3d_band_probabilities(rel_est, p_rel_tca, m_pow=10)
        cat_dict = {cat: float(p_cat[i]) for i, cat in enumerate(RISK_CATEGORIES)}
        metrics_a = cov_6x6_metrics(covs_tca["object_a"])
        metrics_b = cov_6x6_metrics(covs_tca["object_b"])
        return {
            "tca_utc": self._context["tca_utc"].isoformat().replace("+00:00", "Z"),
            "d_miss_est_km": round(d_est, 6),
            "sigma_miss_tca_km": round(sigma_miss_tca, 6),
            "estimated_risk_band": risk_band(d_est),
            "prob_model": "3D_RAO_BLACKWELLIZED_SOBOL",
            "category_probabilities": {k: round(v, 6) for k, v in cat_dict.items()},
            "tca_category_entropy_nats": round(float(shannon_entropy_nats(p_cat)), 6),
            "tca_boundary_ambiguity_b": round(float(boundary_ambiguity_b(d_est, sigma_miss_tca)), 6),
            "object_a_pos_rss_std_km": round(float(metrics_a["pos_rss_sigma_km"]), 6),
            "object_b_pos_rss_std_km": round(float(metrics_b["pos_rss_sigma_km"]), 6),
            "object_a_is_psd": bool(metrics_a["is_psd"]),
            "object_b_is_psd": bool(metrics_b["is_psd"]),
            "anomaly_cov_applied": dict(self._anomaly_applied),
        }

    def reset_session(
        self,
        *,
        seed: int = 72000,
        trial_idx: int = 1,
        manoeuvre_object: str | None = "object_b",
        ric_direction: str = "I",
        delta_v_m_s: float = 5.0,
        injection_offset_seconds: float = 300.0,
        policy: str | None = None,
        max_observations: int | None = 6,
        slew_switch_cost_slots: int = 0,
        enable_anomaly_covariance: bool = True,
        force_false_anomaly_on: str | None = None,
        sample_initial_error: bool = True,
        n_quad_nodes: int = 15,
    ) -> dict[str, Any]:
        """Initialize or reset a paired scenario session and run Stage 2A anomaly detection."""
        with self._lock:
            if policy is not None:
                if policy not in POLICIES:
                    raise ValueError(f"Unknown policy {policy!r}; expected one of {POLICIES}")
                self._active_policy = policy
            if manoeuvre_object is not None and manoeuvre_object not in VALID_OBJECT_KEYS:
                raise ValueError(f"manoeuvre_object must be None, 'object_a', or 'object_b'; got {manoeuvre_object!r}")
            if ric_direction not in VALID_RIC_DIRECTIONS:
                raise ValueError(f"ric_direction must be one of {VALID_RIC_DIRECTIONS}; got {ric_direction!r}")
            if force_false_anomaly_on is not None and force_false_anomaly_on not in VALID_OBJECT_KEYS:
                raise ValueError(f"force_false_anomaly_on must be None, 'object_a', or 'object_b'")
            if max_observations is not None and int(max_observations) < 0:
                raise ValueError("max_observations must be non-negative")
            if int(seed) < 0:
                raise ValueError("seed must be non-negative")
            if int(trial_idx) < 0:
                raise ValueError("trial_idx must be non-negative")
            if not math.isfinite(float(delta_v_m_s)) or float(delta_v_m_s) < 0.0:
                raise ValueError("delta_v_m_s must be finite and non-negative")
            if not math.isfinite(float(injection_offset_seconds)) or float(injection_offset_seconds) < 0.0:
                raise ValueError("injection_offset_seconds must be finite and non-negative")
            if int(slew_switch_cost_slots) < 0:
                raise ValueError("slew_switch_cost_slots must be non-negative")
            if int(n_quad_nodes) < 3:
                raise ValueError("n_quad_nodes must be >= 3")

            trial = build_paired_retasking_trial(
                context=self._context,
                trial_idx=int(trial_idx),
                experiment_seed=int(seed),
                sample_initial_error=bool(sample_initial_error),
                manoeuvre_object=manoeuvre_object,
                ric_direction=ric_direction,
                delta_v_m_s=float(delta_v_m_s),
                injection_offset_seconds=float(injection_offset_seconds),
                pre_nis_threshold=self._pre_nis_threshold,
                force_false_anomaly_on=force_false_anomaly_on,
            )

            self._session_config = {
                "seed": int(seed),
                "trial_idx": int(trial_idx),
                "manoeuvre_object": manoeuvre_object,
                "ric_direction": ric_direction,
                "delta_v_m_s": float(delta_v_m_s),
                "injection_offset_seconds": float(injection_offset_seconds),
                "max_observations": int(max_observations) if max_observations is not None else None,
                "slew_switch_cost_slots": int(slew_switch_cost_slots),
                "enable_anomaly_covariance": bool(enable_anomaly_covariance),
                "force_false_anomaly_on": force_false_anomaly_on,
                "sample_initial_error": bool(sample_initial_error),
                "n_quad_nodes": int(n_quad_nodes),
                "pre_nis_threshold": self._pre_nis_threshold,
                "process_noise_mode": self._process_noise.mode,
            }

            # Isolate simulator truth strictly away from causal estimation & policy scoring
            self._truth_bundle = {
                "true_miss_km": float(trial["true_miss_km"]),
                "true_risk_band": trial["true_risk_band"],
                "objects": {
                    key: {
                        "dx0": trial["objects"][key]["dx0"].copy(),
                        "delta_v_m_s_truth": float(trial["objects"][key]["delta_v_m_s_truth"]),
                        "pass_obs_by_slot": trial["objects"][key]["pass_obs_by_slot"],
                    }
                    for key in VALID_OBJECT_KEYS
                },
            }

            # Export ONLY causal Stage 2A outputs (never truth impulse magnitude/direction/epoch)
            causal_objects: dict[str, Any] = {}
            anom_cache = self._context.setdefault("_anom_cache", {})
            for key in VALID_OBJECT_KEYS:
                obj_ctx = self._context["objects"][key]
                obj_tr = trial["objects"][key]
                flagged = bool(obj_tr["anomaly_flagged"])
                trig_offset = float(obj_tr["trigger_offset_seconds"]) if obj_tr["trigger_offset_seconds"] is not None else None

                causal_objects[key] = {
                    "norad_id": int(obj_ctx["norad_id"]),
                    "name": obj_ctx["record"].get("OBJECT_NAME"),
                    "anomaly_flagged": flagged,
                    "anomaly_forced": bool(obj_tr["anomaly_forced"]),
                    "trigger_offset_seconds": trig_offset,
                    "max_persistent_nis_pre": round(float(obj_tr["max_persistent_nis_pre"]), 6),
                }

                x_0 = obj_ctx["x0"].copy()
                p_0 = obj_ctx["p0_teme"].copy()
                if enable_anomaly_covariance and flagged and trig_offset is not None:
                    x_trig, p_trig = _propagate_state_and_cov(
                        x_0, p_0, trig_offset, self._propagator, self._process_noise
                    )
                    akey = (key, round(trig_offset, 6))
                    if akey not in anom_cache:
                        anom_cache[akey] = compute_causal_manoeuvre_covariance(
                            x_0, trig_offset, config=self._manoeuvre_config
                        )
                    self._states_curr[key] = x_trig
                    self._covs_curr[key] = _symmetrize(p_trig + anom_cache[akey]["q_anom_teme"])
                    self._curr_offsets[key] = trig_offset
                    self._anomaly_applied[key] = True
                else:
                    self._states_curr[key] = x_0
                    self._covs_curr[key] = p_0
                    self._curr_offsets[key] = 0.0
                    self._anomaly_applied[key] = False

            self._causal_detector = {
                "window_arc_seconds": float(DEFAULT_PRE_RETASK_ARC_SECONDS),
                "cadence_seconds": float(DEFAULT_PRE_RETASK_CADENCE_SECONDS),
                "nis_threshold": self._pre_nis_threshold,
                "threshold_mode": "WINDOW_CALIBRATED_PRE_RETASK",
                "consecutive_required": 3,
                "objects": causal_objects,
            }

            self._slot_idx = 0
            self._obs_counts = {"object_a": 0, "object_b": 0}
            self._total_obs_used = 0
            self._last_observed = None
            self._cooldown_slots = 0
            self._observation_log = []
            self._comparison_cache.clear()

            self._pre_obs_screening = self._compute_tca_screening(
                self._states_curr, self._covs_curr, self._curr_offsets
            )
            self._current_screening = dict(self._pre_obs_screening)
            return self.get_state()

    def get_policies(self) -> dict[str, Any]:
        """Return available retasking policies and currently active selection."""
        with self._lock:
            return {
                "simulation_label": SIMULATED_LABEL,
                "active_policy": self._active_policy,
                "policies": [dict(item) for item in POLICY_CATALOG],
            }

    def select_policy(self, policy: str) -> dict[str, Any]:
        """Set active retasking policy cleanly without leaking hidden truth."""
        with self._lock:
            if policy not in POLICIES:
                raise ValueError(f"Unknown policy {policy!r}; expected one of {POLICIES}")
            self._active_policy = policy
            return {
                "simulation_label": SIMULATED_LABEL,
                "active_policy": self._active_policy,
                "recommendation_preview": self.recommend_next_observation(),
            }

    def _budget_remaining(self) -> int | None:
        max_obs = self._session_config.get("max_observations")
        if max_obs is None:
            return None
        return max(0, int(max_obs) - self._total_obs_used)

    def _slot_visibility_and_eligible(self, slot_idx: int) -> tuple[dict[str, dict[str, Any]], list[str]]:
        """Advance causal estimates idempotently to slot_idx and evaluate Almaty visibility."""
        dt_slot = float(self._context["pass_offsets"][slot_idx])
        ts_slot = self._context["pass_timestamps"][slot_idx]
        station = self._lidar_config.station

        visibility: dict[str, dict[str, Any]] = {}
        eligible: list[str] = []
        for key in VALID_OBJECT_KEYS:
            dt_step = dt_slot - float(self._curr_offsets[key])
            if abs(dt_step) >= 1e-12:
                self._states_curr[key], self._covs_curr[key] = _propagate_state_and_cov(
                    self._states_curr[key],
                    self._covs_curr[key],
                    dt_step,
                    self._propagator,
                    self._process_noise,
                )
                self._curr_offsets[key] = dt_slot

            geom = compute_pointing_geometry(self._states_curr[key][:3], station, ts_slot)
            is_eligible = bool(geom["visible"])
            visibility[key] = {
                "norad_id": int(self._context["objects"][key]["norad_id"]),
                "nominal_visible": bool(geom["visible"]),
                "eligible": is_eligible,
                "elevation_deg": round(float(geom["elevation_deg"]), 4),
                "azimuth_deg": round(float(geom["azimuth_deg"]), 4),
                "slant_range_km": round(float(geom["range_km"]), 6),
                "elevation_mask_deg": float(station.min_elevation_deg),
            }
            if is_eligible:
                eligible.append(key)
        return visibility, eligible

    def recommend_next_observation(self) -> dict[str, Any]:
        """Recommend next observable object under the active policy without consuming the slot."""
        with self._lock:
            pass_offsets = self._context["pass_offsets"]
            pass_timestamps = self._context["pass_timestamps"]
            budget_rem = self._budget_remaining()

            if self._slot_idx >= len(pass_offsets):
                return {
                    "simulation_label": SIMULATED_LABEL,
                    "policy": self._active_policy,
                    "slot": self._slot_idx,
                    "total_slots": len(pass_offsets),
                    "can_observe": False,
                    "visibility_available": False,
                    "selected_target": None,
                    "selected_norad_id": None,
                    "budget_remaining": budget_rem,
                    "reason": "Almaty pass observation window completed.",
                    "visibility": {},
                    "candidate_scores": {},
                }

            dt_slot = float(pass_offsets[self._slot_idx])
            ts_slot = pass_timestamps[self._slot_idx]
            visibility, eligible = self._slot_visibility_and_eligible(self._slot_idx)

            if self._active_policy == "CATALOGUE_ONLY":
                return {
                    "simulation_label": SIMULATED_LABEL,
                    "policy": self._active_policy,
                    "slot": self._slot_idx,
                    "total_slots": len(pass_offsets),
                    "offset_seconds": dt_slot,
                    "timestamp_utc": ts_slot.isoformat().replace("+00:00", "Z"),
                    "can_observe": False,
                    "visibility_available": bool(eligible),
                    "selected_target": None,
                    "selected_norad_id": None,
                    "budget_remaining": budget_rem,
                    "reason": "CATALOGUE_ONLY policy schedules zero additional Stage 2B LiDAR observations.",
                    "visibility": visibility,
                    "candidate_scores": {},
                }

            if budget_rem is not None and budget_rem <= 0:
                return {
                    "simulation_label": SIMULATED_LABEL,
                    "policy": self._active_policy,
                    "slot": self._slot_idx,
                    "total_slots": len(pass_offsets),
                    "offset_seconds": dt_slot,
                    "timestamp_utc": ts_slot.isoformat().replace("+00:00", "Z"),
                    "can_observe": False,
                    "visibility_available": bool(eligible),
                    "selected_target": None,
                    "selected_norad_id": None,
                    "budget_remaining": budget_rem,
                    "reason": "Observation budget exhausted.",
                    "visibility": visibility,
                    "candidate_scores": {},
                }

            if self._cooldown_slots > 0:
                return {
                    "simulation_label": SIMULATED_LABEL,
                    "policy": self._active_policy,
                    "slot": self._slot_idx,
                    "total_slots": len(pass_offsets),
                    "offset_seconds": dt_slot,
                    "timestamp_utc": ts_slot.isoformat().replace("+00:00", "Z"),
                    "can_observe": False,
                    "visibility_available": bool(eligible),
                    "selected_target": None,
                    "selected_norad_id": None,
                    "budget_remaining": budget_rem,
                    "cooldown_slots_remaining": self._cooldown_slots,
                    "reason": "Single-sensor slew cooldown active for current slot.",
                    "visibility": visibility,
                    "candidate_scores": {},
                }

            if not eligible:
                return {
                    "simulation_label": SIMULATED_LABEL,
                    "policy": self._active_policy,
                    "slot": self._slot_idx,
                    "total_slots": len(pass_offsets),
                    "offset_seconds": dt_slot,
                    "timestamp_utc": ts_slot.isoformat().replace("+00:00", "Z"),
                    "can_observe": False,
                    "visibility_available": False,
                    "selected_target": None,
                    "selected_norad_id": None,
                    "budget_remaining": budget_rem,
                    "reason": "Neither object satisfies Almaty 15 deg elevation mask at this slot; no observation scheduled.",
                    "visibility": visibility,
                    "candidate_scores": {},
                }

            choice = score_retasking_candidates(
                policy=self._active_policy,
                states_curr=self._states_curr,
                covs_curr=self._covs_curr,
                eligible_targets=eligible,
                t_curr_utc=ts_slot,
                t_tca_utc=self._context["tca_utc"],
                lidar_config=self._lidar_config,
                process_noise=self._process_noise,
                last_observed=self._last_observed,
                n_quad_nodes=int(self._session_config["n_quad_nodes"]),
            )
            selected = choice["selected_target"]
            selected_norad = int(self._context["objects"][selected]["norad_id"]) if selected is not None else None

            return {
                "simulation_label": SIMULATED_LABEL,
                "policy": self._active_policy,
                "slot": self._slot_idx,
                "total_slots": len(pass_offsets),
                "offset_seconds": dt_slot,
                "timestamp_utc": ts_slot.isoformat().replace("+00:00", "Z"),
                "can_observe": selected is not None,
                "visibility_available": True,
                "eligible_targets": list(eligible),
                "selected_target": selected,
                "selected_norad_id": selected_norad,
                "budget_remaining": budget_rem,
                "reason": "Causal target selected over Almaty station mask.",
                "visibility": visibility,
                "candidate_scores": choice["candidate_scores"],
            }

    def _record_tasking(self, selected: str) -> None:
        """Charge the slot, budget and slew for a tasked target, with or without a return."""
        slew_slots = int(self._session_config.get("slew_switch_cost_slots", 0))
        if self._last_observed is not None and selected != self._last_observed and slew_slots > 0:
            self._cooldown_slots = slew_slots
        self._last_observed = selected
        self._obs_counts[selected] += 1
        self._total_obs_used += 1
        self._slot_idx += 1

    def execute_next_observation(self) -> dict[str, Any]:
        """Execute one simulated LiDAR observation and Joseph-form EKF update if eligible."""
        with self._lock:
            rec = self.recommend_next_observation()
            pass_offsets = self._context["pass_offsets"]

            if not rec["can_observe"]:
                # Advance through blocked mid-pass slots cleanly without fabricating measurements
                if self._slot_idx < len(pass_offsets):
                    if self._cooldown_slots > 0:
                        self._cooldown_slots -= 1
                        self._slot_idx += 1
                    elif self._active_policy != "CATALOGUE_ONLY" and not rec["visibility_available"]:
                        self._slot_idx += 1

                return {
                    "simulation_label": SIMULATED_LABEL,
                    "executed": False,
                    "policy": self._active_policy,
                    "slot": rec["slot"],
                    "reason": rec["reason"],
                    "recommendation": rec,
                    "conjunction_before": dict(self._current_screening),
                    "conjunction_after": dict(self._current_screening),
                    "observation": None,
                    "ekf_update": None,
                }

            slot_idx = int(rec["slot"])
            selected = str(rec["selected_target"])
            ts_slot = self._context["pass_timestamps"][slot_idx]
            dt_slot = float(pass_offsets[slot_idx])

            conjunction_before = dict(self._current_screening)
            x_pred = self._states_curr[selected]
            p_pred = self._covs_curr[selected]
            pre_metrics = cov_6x6_metrics(p_pred)

            obs_payload = self._truth_bundle["objects"][selected]["pass_obs_by_slot"][slot_idx]
            if obs_payload is None or obs_payload.get("lost"):
                # Tasked on the estimate, but no return: the budget is spent and nothing is learned.
                self._record_tasking(selected)
                return {
                    "simulation_label": SIMULATED_LABEL,
                    "executed": False,
                    "policy": self._active_policy,
                    "slot": slot_idx,
                    "budget_remaining": self._budget_remaining(),
                    "reason": "Simulated sensor got no return from the tasked target; budget spent, estimate unchanged.",
                    "recommendation": rec,
                    "conjunction_before": conjunction_before,
                    "conjunction_after": conjunction_before,
                    "observation": None,
                    "ekf_update": None,
                }

            r_cov = self._lidar_config.measurement_covariance()
            h_pred, h_jac, geom_meta = predict_lidar_measurement_and_jacobian(
                x_pred, ts_slot, self._lidar_config
            )
            z_meas = np.asarray(obs_payload["z_meas"], dtype=np.float64)
            nu = z_meas - h_pred
            if self._lidar_config.measurement_mode == "range_and_mount_angles":
                nu[1] = wrap_angle_rad(float(nu[1]))

            s_mat = _symmetrize(h_jac @ p_pred @ h_jac.T + r_cov)
            s_inv = np.linalg.inv(s_mat)
            nis = float(nu.T @ s_inv @ nu)
            k_gain = p_pred @ h_jac.T @ s_inv
            x_post = x_pred + k_gain @ nu
            i_kh = np.eye(6, dtype=np.float64) - k_gain @ h_jac
            p_post = _symmetrize(i_kh @ p_pred @ i_kh.T + k_gain @ r_cov @ k_gain.T)
            post_metrics = cov_6x6_metrics(p_post)

            self._states_curr[selected] = x_post
            self._covs_curr[selected] = p_post

            self._record_tasking(selected)

            self._current_screening = self._compute_tca_screening(
                self._states_curr, self._covs_curr, self._curr_offsets
            )

            obs_record = {
                "simulation_label": SIMULATED_LABEL,
                "slot": slot_idx,
                "offset_seconds": dt_slot,
                "timestamp_utc": ts_slot.isoformat().replace("+00:00", "Z"),
                "target": selected,
                "norad_id": int(self._context["objects"][selected]["norad_id"]),
                "policy": self._active_policy,
                "measurement_mode": self._lidar_config.measurement_mode,
                "light_time_model": self._lidar_config.light_time_mode,
                "range_sigma_m": float(self._lidar_config.range_sigma_km * 1000.0),
                "z_meas": [round(float(v), 6) for v in z_meas],
                "h_pred": [round(float(v), 6) for v in h_pred],
                "innovation": [round(float(v), 6) for v in nu],
                "nis": round(nis, 6),
                "elevation_deg": round(float(geom_meta["elevation_deg"]), 4),
                "azimuth_deg": round(float(geom_meta["azimuth_deg"]), 4),
                "pre_pos_rss_std_km": round(float(pre_metrics["pos_rss_sigma_km"]), 6),
                "post_pos_rss_std_km": round(float(post_metrics["pos_rss_sigma_km"]), 6),
                "pre_vel_rss_std_km_s": round(float(pre_metrics["vel_rss_sigma_km_s"]), 8),
                "post_vel_rss_std_km_s": round(float(post_metrics["vel_rss_sigma_km_s"]), 8),
                "posterior_is_psd": bool(post_metrics["is_psd"]),
                "screening_before": {
                    "d_miss_est_km": conjunction_before.get("d_miss_est_km"),
                    "sigma_miss_tca_km": conjunction_before.get("sigma_miss_tca_km"),
                    "estimated_risk_band": conjunction_before.get("estimated_risk_band"),
                },
                "screening_after": {
                    "d_miss_est_km": self._current_screening.get("d_miss_est_km"),
                    "sigma_miss_tca_km": self._current_screening.get("sigma_miss_tca_km"),
                    "estimated_risk_band": self._current_screening.get("estimated_risk_band"),
                },
                "candidate_scores": rec["candidate_scores"],
            }
            self._observation_log.append(obs_record)

            return {
                "simulation_label": SIMULATED_LABEL,
                "executed": True,
                "policy": self._active_policy,
                "slot": slot_idx,
                "budget_remaining": self._budget_remaining(),
                "observation": obs_record,
                "ekf_update": {
                    "nis": obs_record["nis"],
                    "pre_pos_rss_std_km": obs_record["pre_pos_rss_std_km"],
                    "post_pos_rss_std_km": obs_record["post_pos_rss_std_km"],
                    "pos_rss_reduction_km": round(
                        obs_record["pre_pos_rss_std_km"] - obs_record["post_pos_rss_std_km"], 6
                    ),
                    "posterior_is_psd": bool(post_metrics["is_psd"]),
                    "joseph_form": True,
                },
                "conjunction_before": conjunction_before,
                "conjunction_after": dict(self._current_screening),
            }

    def get_conjunction_results(self) -> dict[str, Any]:
        """Return before/after conjunction screening comparison with strict baseline provenance."""
        with self._lock:
            pre = self._pre_obs_screening
            cur = self._current_screening
            return {
                "simulation_label": SIMULATED_LABEL,
                "collision_probability_valid": False,
                "autonomous_collision_avoidance": False,
                "risk_thresholds_km": list(RISK_THRESHOLDS_KM),
                "risk_categories": list(RISK_CATEGORIES),
                "sgp4_vs_cowell_baseline": {
                    **self._context["baseline_reconciliation"],
                    "sgp4_provenance": "SGP4 predicted positions from OMM elements — not live sensor observations",
                    "cowell_j2_provenance": "Cowell+J2 nominal baseline propagation from shared t_anchor",
                },
                "before_observations": dict(pre),
                "after_observations": dict(cur),
                "delta": {
                    "observations_executed": self._total_obs_used,
                    "delta_d_miss_km": round(float(cur["d_miss_est_km"] - pre["d_miss_est_km"]), 6),
                    "delta_sigma_miss_tca_km": round(
                        float(cur["sigma_miss_tca_km"] - pre["sigma_miss_tca_km"]), 6
                    ),
                    "delta_entropy_nats": round(
                        float(cur["tca_category_entropy_nats"] - pre["tca_category_entropy_nats"]), 6
                    ),
                    "delta_boundary_ambiguity_b": round(
                        float(cur["tca_boundary_ambiguity_b"] - pre["tca_boundary_ambiguity_b"]), 6
                    ),
                    "risk_band_changed": bool(cur["estimated_risk_band"] != pre["estimated_risk_band"]),
                },
            }

    def get_policy_comparison(self, n_trials: int = 1, seed: int | None = None) -> dict[str, Any]:
        """Run paired comparison across all 4 policies for current scenario settings."""
        with self._lock:
            n_val = int(n_trials)
            if n_val < 1 or n_val > 100:
                raise ValueError("n_trials must be between 1 and 100")

            cfg = self._session_config
            used_seed = int(cfg["seed"]) if seed is None else int(seed)
            cache_key = (
                n_val,
                used_seed,
                int(cfg["trial_idx"]),
                cfg["manoeuvre_object"],
                cfg["ric_direction"],
                float(cfg["delta_v_m_s"]),
                float(cfg["injection_offset_seconds"]),
                cfg["max_observations"],
                int(cfg["slew_switch_cost_slots"]),
                self._process_noise.mode,
                cfg["force_false_anomaly_on"],
            )
            if cache_key in self._comparison_cache:
                return self._comparison_cache[cache_key]

            if n_val == 1:
                raw = run_retasking_policy_comparison(
                    context=self._context,
                    policies=POLICIES,
                    trial_idx=int(cfg["trial_idx"]),
                    experiment_seed=used_seed,
                    manoeuvre_object=cfg["manoeuvre_object"],
                    ric_direction=cfg["ric_direction"],
                    delta_v_m_s=float(cfg["delta_v_m_s"]),
                    injection_offset_seconds=float(cfg["injection_offset_seconds"]),
                    max_observations=cfg["max_observations"],
                    slew_switch_cost_slots=int(cfg["slew_switch_cost_slots"]),
                    process_noise=self._process_noise,
                    pre_nis_threshold=self._pre_nis_threshold,
                    force_false_anomaly_on=cfg["force_false_anomaly_on"],
                )
                result = {
                    "mode": "SINGLE_PAIRED_TRIAL",
                    "active_policy": self._active_policy,
                    **raw,
                }
            else:
                raw = run_retasking_monte_carlo(
                    n_trials=n_val,
                    experiment_seed=used_seed,
                    policies=POLICIES,
                    manoeuvre_object=cfg["manoeuvre_object"],
                    ric_direction=cfg["ric_direction"],
                    delta_v_m_s=float(cfg["delta_v_m_s"]),
                    injection_offset_seconds=float(cfg["injection_offset_seconds"]),
                    max_observations=cfg["max_observations"],
                    slew_switch_cost_slots=int(cfg["slew_switch_cost_slots"]),
                    process_noise=self._process_noise,
                    pre_nis_threshold=self._pre_nis_threshold,
                    force_false_anomaly_on=cfg["force_false_anomaly_on"],
                    context=self._context,
                )
                result = {
                    "mode": "PAIRED_MONTE_CARLO",
                    "active_policy": self._active_policy,
                    **raw,
                }

            self._comparison_cache[cache_key] = result
            return result

    def get_state(self) -> dict[str, Any]:
        """Return full Stage 3A workflow snapshot for API inspection."""
        with self._lock:
            pass_offsets = self._context["pass_offsets"]
            norad_a = int(self._context["objects"]["object_a"]["norad_id"])
            norad_b = int(self._context["objects"]["object_b"]["norad_id"])
            elem_prov = None
            if callable(self._element_provenance_resolver):
                try:
                    elem_prov = {
                        "object_a": self._element_provenance_resolver(norad_a),
                        "object_b": self._element_provenance_resolver(norad_b),
                    }
                except Exception:
                    elem_prov = None
            return {
                "simulation_label": SIMULATED_LABEL,
                "collision_probability_valid": False,
                "autonomous_collision_avoidance": False,
                "scenario": {
                    "norad_a": norad_a,
                    "norad_b": norad_b,
                    "name_a": self._context["objects"]["object_a"]["record"].get("OBJECT_NAME"),
                    "name_b": self._context["objects"]["object_b"]["record"].get("OBJECT_NAME"),
                    "element_provenance": elem_prov,
                    "station": {
                        "name": self._lidar_config.station.name,
                        "lat_deg": self._lidar_config.station.latitude_deg,
                        "lon_deg": self._lidar_config.station.longitude_deg,
                        "alt_km": self._lidar_config.station.altitude_km,
                        "elevation_mask_deg": self._lidar_config.station.min_elevation_deg,
                    },
                    "baseline_reconciliation": self._context["baseline_reconciliation"],
                },
                "session_config": dict(self._session_config),
                "causal_anomaly_detector": dict(self._causal_detector),
                "active_policy": self._active_policy,
                "progress": {
                    "slot": self._slot_idx,
                    "total_slots": len(pass_offsets),
                    "pass_complete": self._slot_idx >= len(pass_offsets),
                    "total_observations_executed": self._total_obs_used,
                    "max_observations": self._session_config.get("max_observations"),
                    "budget_remaining": self._budget_remaining(),
                    "obs_counts": dict(self._obs_counts),
                    "last_observed": self._last_observed,
                    "cooldown_slots": self._cooldown_slots,
                },
                "next_recommendation": self.recommend_next_observation(),
                "conjunction": self.get_conjunction_results(),
                "observation_log": list(self._observation_log),
            }

    @staticmethod
    def _build_sensor_configs(
        *,
        optical_station_mode: str = "terminator",
        optical_mode: str = "topocentric_az_el",
        radar_mode: str = "range_range_rate",
        optical_sigma_arcsec: float = 15.0,
        radar_range_sigma_km: float = 0.025,
        radar_range_rate_sigma_km_s: float = 0.0005,
        lidar_config: SimulatedLidarConfig | None = None,
    ) -> tuple[SimulatedOpticalConfig, SimulatedRadarConfig, SimulatedLidarConfig]:
        if not isinstance(optical_station_mode, str) or optical_station_mode not in ("terminator", "almaty"):
            raise ValueError("optical_station_mode must be 'terminator' or 'almaty'")
        if not isinstance(optical_mode, str) or optical_mode not in ("topocentric_az_el", "topocentric_ra_dec"):
            raise ValueError("optical_mode must be 'topocentric_az_el' or 'topocentric_ra_dec'")
        if not isinstance(radar_mode, str) or radar_mode not in ("range_range_rate", "range_rate_angles"):
            raise ValueError("radar_mode must be 'range_range_rate' or 'range_rate_angles'")

        opt_sigma = _validate_strict_positive_float(optical_sigma_arcsec, "optical_sigma_arcsec")
        rad_r_sigma = _validate_strict_positive_float(radar_range_sigma_km, "radar_range_sigma_km")
        rad_rr_sigma = _validate_strict_positive_float(radar_range_rate_sigma_km_s, "radar_range_rate_sigma_km_s")

        opt_station = TERMINATOR_OPTICAL_STATION if optical_station_mode == "terminator" else ALMATY_STATION
        opt_id = "TERMINATOR_OPTICAL_SIM" if optical_station_mode == "terminator" else "ALMATY_OPTICAL_SIM"
        opt_cfg = SimulatedOpticalConfig(
            sensor_id=opt_id,
            station=opt_station,
            measurement_mode=optical_mode,
            angle_sigma_arcsec=opt_sigma,
        )
        rad_cfg = SimulatedRadarConfig(
            sensor_id="ALMATY_RADAR_SIM",
            station=ALMATY_STATION,
            measurement_mode=radar_mode,
            range_sigma_km=rad_r_sigma,
            range_rate_sigma_km_s=rad_rr_sigma,
        )
        lid_cfg = lidar_config or SimulatedLidarConfig(station=ALMATY_STATION)
        return opt_cfg, rad_cfg, lid_cfg

    def get_sensor_suite_status(
        self,
        *,
        target_object: str = "object_b",
        optical_station_mode: str = "terminator",
    ) -> dict[str, Any]:
        """Return simulated Optical, Radar, and LiDAR suite specs and pass availability windows."""
        if not isinstance(target_object, str) or target_object not in VALID_OBJECT_KEYS:
            raise ValueError(f"target_object must be one of {VALID_OBJECT_KEYS}; got {target_object!r}")
        with self._lock:
            opt_cfg, rad_cfg, lid_cfg = self._build_sensor_configs(
                optical_station_mode=optical_station_mode,
                lidar_config=self._lidar_config,
            )
            almaty_opt_cfg = SimulatedOpticalConfig(sensor_id="ALMATY_OPTICAL_SIM", station=ALMATY_STATION)
            res = run_multisensor_fusion_comparison(
                scenario=self._context["scenario"],
                target_object=target_object,
                optical_config=opt_cfg,
                radar_config=rad_cfg,
                lidar_config=lid_cfg,
                process_noise=self._process_noise,
                seed=int(self._session_config["seed"]),
                sample_initial_error=False,
            )
            # Also evaluate collocated Almaty optical eclipse status honestly for transparency
            almaty_opt_check = run_multisensor_fusion_comparison(
                scenario=self._context["scenario"],
                target_object=target_object,
                optical_config=almaty_opt_cfg,
                radar_config=rad_cfg,
                lidar_config=lid_cfg,
                process_noise=self._process_noise,
                seed=int(self._session_config["seed"]),
                sample_initial_error=False,
            )
            return {
                "simulation_label": SIMULATED_LABEL,
                "operational_observations": False,
                "collision_probability_valid": False,
                "provenance_notice": (
                    "PUBLIC OMM elements -> PREDICTED SGP4/Cowell+J2 baseline -> "
                    "SIMULATED Optical/Radar/LiDAR measurements & EKF covariances. Not operational tracking."
                ),
                "target_object": target_object,
                "target_norad_id": res["target_norad_id"],
                "optical_station_mode": optical_station_mode,
                "sensor_configs": res["sensor_configs"],
                "sensor_availability": res["sensor_availability"],
                "almaty_collocated_optical_availability": almaty_opt_check["sensor_availability"].get(
                    "ALMATY_OPTICAL_SIM"
                ),
            }

    def run_multisensor_fusion(
        self,
        *,
        target_object: str = "object_b",
        optical_station_mode: str = "terminator",
        enable_optical: bool = True,
        enable_radar: bool = True,
        enable_lidar: bool = True,
        optical_mode: str = "topocentric_az_el",
        radar_mode: str = "range_range_rate",
        optical_sigma_arcsec: float = 15.0,
        radar_range_sigma_km: float = 0.025,
        radar_range_rate_sigma_km_s: float = 0.0005,
        enable_chi2_gating: bool = False,
        seed: int | None = None,
        sample_initial_error: bool = True,
    ) -> dict[str, Any]:
        """Run single-pair multi-sensor EKF fusion benchmark and custom sensor-subset fusion."""
        if not isinstance(target_object, str) or target_object not in VALID_OBJECT_KEYS:
            raise ValueError(f"target_object must be one of {VALID_OBJECT_KEYS}; got {target_object!r}")
        for flag_name, flag_val in (
            ("enable_optical", enable_optical),
            ("enable_radar", enable_radar),
            ("enable_lidar", enable_lidar),
            ("enable_chi2_gating", enable_chi2_gating),
            ("sample_initial_error", sample_initial_error),
        ):
            if not isinstance(flag_val, bool):
                raise ValueError(f"Invalid {flag_name}: expected boolean")

        opt_sigma = _validate_strict_positive_float(optical_sigma_arcsec, "optical_sigma_arcsec")
        rad_r_sigma = _validate_strict_positive_float(radar_range_sigma_km, "radar_range_sigma_km")
        rad_rr_sigma = _validate_strict_positive_float(radar_range_rate_sigma_km_s, "radar_range_rate_sigma_km_s")

        with self._lock:
            used_seed = (
                int(self._session_config["seed"])
                if seed is None
                else _validate_strict_int_value(seed, "seed", min_value=0)
            )

            opt_cfg, rad_cfg, lid_cfg = self._build_sensor_configs(
                optical_station_mode=optical_station_mode,
                optical_mode=optical_mode,
                radar_mode=radar_mode,
                optical_sigma_arcsec=opt_sigma,
                radar_range_sigma_km=rad_r_sigma,
                radar_range_rate_sigma_km_s=rad_rr_sigma,
                lidar_config=self._lidar_config,
            )

            full_cmp = run_multisensor_fusion_comparison(
                scenario=self._context["scenario"],
                target_object=target_object,
                optical_config=opt_cfg,
                radar_config=rad_cfg,
                lidar_config=lid_cfg,
                process_noise=self._process_noise,
                seed=used_seed,
                sample_initial_error=bool(sample_initial_error),
                enable_chi2_gating=bool(enable_chi2_gating),
            )

            key_tuple = (bool(enable_optical), bool(enable_radar), bool(enable_lidar))
            canonical_name = canonical_sensor_subset_name(*key_tuple)
            preset_map = {
                (False, False, False): "PRIOR",
                (True, False, False): "OPTICAL_ONLY",
                (False, True, False): "RADAR_ONLY",
                (False, False, True): "LIDAR_ONLY",
                (True, True, False): "OPTICAL_RADAR",
                (True, True, True): "OPTICAL_RADAR_LIDAR",
            }
            if key_tuple in preset_map:
                selected_run = dict(full_cmp["runs"][preset_map[key_tuple]])
                selected_run["selected_mode_name"] = canonical_name
                selected_run["comparison_key"] = preset_map[key_tuple]
            else:
                # Re-run exact selected custom subset (e.g. Optical+LiDAR or Radar+LiDAR) on identical full step stream
                allowed = set()
                if enable_optical:
                    allowed.add("optical")
                if enable_radar:
                    allowed.add("radar")
                if enable_lidar:
                    allowed.add("lidar")

                from datetime import timedelta
                from backend.orbital.propagator import parse_epoch
                from backend.retasking.anomaly import _sample_gaussian_from_cov, propagate_cowell_j2_grid
                from backend.retasking.sensors import generate_multisensor_observations
                from backend.retasking.uncertainty import SimulatedCovarianceModel
                from backend.screening.conjunction import initialize_satellite, propagate_satrec

                rec = self._context["objects"][target_object]["record"]
                tca_utc = self._context["tca_utc"]
                t_anchor = self._context["t_anchor_utc"]
                arc_seconds = float((tca_utc - t_anchor).total_seconds())
                cadence_s = float(full_cmp["cadence_seconds"])
                n_steps = int(round(arc_seconds / cadence_s)) + 1
                offsets = np.linspace(0.0, arc_seconds, n_steps, dtype=np.float64)
                timestamps = [t_anchor + timedelta(seconds=float(dt)) for dt in offsets]

                p_anc, v_anc, _ = propagate_satrec(initialize_satellite(rec), t_anchor)
                x0_nom = np.array(p_anc + v_anc, dtype=np.float64)
                age_h = max(0.0, (t_anchor - parse_epoch(rec["EPOCH"])).total_seconds() / 3600.0)
                p0_teme = SimulatedCovarianceModel("baseline").build_teme_covariance(
                    x0_nom[:3], x0_nom[3:], age_hours=age_h
                )
                rng = np.random.default_rng(used_seed)
                dx0 = _sample_gaussian_from_cov(rng, p0_teme) if sample_initial_error else np.zeros(6, dtype=np.float64)
                states_true = propagate_cowell_j2_grid(x0_nom + dx0, offsets)
                x_true_tca = states_true[-1]

                bundle = generate_multisensor_observations(
                    timestamps_utc=timestamps[:-1],
                    truth_states_teme=states_true[:-1],
                    configs=(opt_cfg, rad_cfg, lid_cfg),
                    seed=used_seed + 100000,
                    include_noise=True,
                )
                sub_obs = [o for o in bundle["observations"] if o["sensor_type"] in allowed]
                ekf_res = run_multisensor_ekf(
                    initial_state_teme=x0_nom,
                    initial_cov_teme=p0_teme,
                    t_anchor_utc=t_anchor,
                    t_end_utc=tca_utc,
                    observations=sub_obs,
                    process_noise=self._process_noise,
                    sort_observations=True,
                    enable_chi2_gating=bool(enable_chi2_gating),
                )
                x_fin = ekf_res["final_state_teme"]
                p_fin = ekf_res["final_cov_teme"]
                miss_vec = np.array(self._context["scenario"]["event"]["relative_position_teme_km"], dtype=np.float64)
                miss_norm = float(np.linalg.norm(miss_vec))
                u_miss = miss_vec / miss_norm if miss_norm > 0 else np.array([1.0, 0.0, 0.0], dtype=np.float64)
                sigma_miss_km = math.sqrt(max(0.0, float(u_miss.T @ p_fin[:3, :3] @ u_miss)))
                custom_name = canonical_name
                selected_run = {
                    "selected_mode_name": custom_name,
                    "comparison_key": None,
                    "mode": custom_name,
                    "sensors_enabled": sorted(allowed),
                    "updates_processed": ekf_res["updates_processed"],
                    "updates_by_sensor": ekf_res["updates_by_sensor"],
                    "total_measurement_dof": int(ekf_res["total_measurement_dof"]),
                    "dof_by_sensor": dict(ekf_res["dof_by_sensor"]),
                    "mean_nis": round(ekf_res["mean_nis"], 6) if ekf_res["mean_nis"] is not None else None,
                    "mean_normalized_nis": (
                        round(ekf_res["mean_normalized_nis"], 6)
                        if ekf_res["mean_normalized_nis"] is not None
                        else None
                    ),
                    "expected_normalized_nis": 1.0,
                    "mean_nis_by_sensor": {k: round(v, 6) for k, v in ekf_res["mean_nis_by_sensor"].items()},
                    "mean_normalized_nis_by_sensor": {
                        k: round(v, 6) for k, v in ekf_res["mean_normalized_nis_by_sensor"].items()
                    },
                    "tca_pos_error_km": round(float(np.linalg.norm(x_fin[:3] - x_true_tca[:3])), 6),
                    "tca_vel_error_km_s": round(float(np.linalg.norm(x_fin[3:] - x_true_tca[3:])), 8),
                    "tca_pos_rss_sigma_km": round(float(ekf_res["final_metrics_teme"]["pos_rss_sigma_km"]), 6),
                    "tca_vel_rss_sigma_km_s": round(float(ekf_res["final_metrics_teme"]["vel_rss_sigma_km_s"]), 8),
                    "sigma_along_miss_km": round(sigma_miss_km, 6),
                    "pos_cov_det_sqrt_km3": float(math.sqrt(max(1e-30, float(np.linalg.det(p_fin[:3, :3]))))),
                    "posterior_is_psd": bool(ekf_res["final_metrics_teme"]["is_psd"]),
                    "posterior_min_eigenvalue": float(ekf_res["final_metrics_teme"]["min_eigenvalue"]),
                    "gated_count": ekf_res["gated_count"],
                    "step_logs": ekf_res["step_logs"],
                }

            # Strip step_logs from summary table entries to keep JSON response compact; expose detailed logs on selected_fusion
            compact_runs = {}
            for rname, rdata in full_cmp["runs"].items():
                compact_runs[rname] = {k: v for k, v in rdata.items() if k != "step_logs"}

            return {
                **{k: v for k, v in full_cmp.items() if k != "runs"},
                "provenance_notice": (
                    "SIMULATED multi-sensor truth benchmark (Optical, Radar, LiDAR) over PREDICTED OMM baseline; "
                    "not operational sensor tracking and not collision probability (Pc)."
                ),
                "policy_truth_isolated": True,
                "optical_station_mode": optical_station_mode,
                "comparison_runs": compact_runs,
                "selected_fusion": selected_run,
            }

    def _ensure_tracking_session(self) -> dict[str, Any]:
        if self._tracking_state is None:
            self.run_multi_target_tracking()
        return self._tracking_state

    def run_multi_target_tracking(
        self,
        *,
        strategy: str = "global_hungarian",
        ambiguity_policy: str | None = None,
        estimator_type: str = "ekf",
        ukf_alpha: float = 0.5,
        ukf_beta: float = 2.0,
        ukf_kappa: float = 0.0,
        gate_alpha: float = 0.001,
        include_outliers: bool = True,
        sensor_outage_mode: str = "none",
        missed_detection_prob: float = 0.0,
        noise_scale: float = 1.0,
        seed: int = 75000,
    ) -> dict[str, Any]:
        """Run causal multi-object observation association & tracking over simulated sensors."""
        if not isinstance(strategy, str) or strategy not in ASSOCIATION_STRATEGIES:
            raise ValueError(f"Invalid strategy {strategy!r}; expected {ASSOCIATION_STRATEGIES}")
        if not isinstance(estimator_type, str) or estimator_type not in ESTIMATOR_TYPES:
            raise ValueError(f"Invalid estimator_type {estimator_type!r}; expected {ESTIMATOR_TYPES}")
        a_val = _validate_strict_finite_float(ukf_alpha, "ukf_alpha", min_value=1e-4, max_value=1.0)
        b_val = _validate_strict_finite_float(ukf_beta, "ukf_beta", min_value=0.0, max_value=10.0)
        k_val = _validate_strict_finite_float(ukf_kappa, "ukf_kappa", min_value=-5.5, max_value=20.0)
        chosen_ambiguity = (
            ("probabilistic_soft" if strategy == "probabilistic_pda" else "hold_update")
            if ambiguity_policy is None
            else ambiguity_policy
        )
        if not isinstance(chosen_ambiguity, str) or chosen_ambiguity not in AMBIGUITY_POLICIES:
            raise ValueError(f"Invalid ambiguity_policy {chosen_ambiguity!r}; expected {AMBIGUITY_POLICIES}")
        alpha_val = _validate_strict_positive_float(gate_alpha, "gate_alpha")
        if alpha_val >= 1.0:
            raise ValueError("Invalid gate_alpha: must lie in (0, 1)")
        for bname, bval in (("include_outliers", include_outliers),):
            if not isinstance(bval, bool):
                raise ValueError(f"Invalid {bname}: expected boolean")
        if not isinstance(sensor_outage_mode, str) or sensor_outage_mode not in (
            "none",
            "optical_eclipse",
            "radar_dropout",
            "partial_radar_outage",
        ):
            raise ValueError(
                "Invalid sensor_outage_mode: expected 'none', 'optical_eclipse', 'radar_dropout', or 'partial_radar_outage'"
            )
        if isinstance(missed_detection_prob, bool) or not isinstance(missed_detection_prob, (int, float)):
            raise ValueError("Invalid missed_detection_prob: expected float in [0, 1)")
        miss_p = float(missed_detection_prob)
        if not math.isfinite(miss_p) or not (0.0 <= miss_p < 1.0):
            raise ValueError("Invalid missed_detection_prob: must lie in [0, 1)")
        nscale = _validate_strict_positive_float(noise_scale, "noise_scale")
        used_seed = _validate_strict_int_value(seed, "seed", min_value=0)

        with self._lock:
            ukf_cfg = UKFConfig(
                alpha=a_val,
                beta=b_val,
                kappa=k_val,
                allow_psd_repair=bool(self._ukf_config.allow_psd_repair),
                min_eig_floor=float(self._ukf_config.min_eig_floor),
            )
            bundle = build_multi_object_tracking_scenario(
                scenario=self._context["scenario"],
                seed=used_seed,
                include_outliers=bool(include_outliers),
                sensor_outage_mode=sensor_outage_mode,
                missed_detection_prob=miss_p,
                noise_scale=nscale,
            )
            tcfg = TrackManagementConfig(
                strategy=strategy,
                ambiguity_policy=chosen_ambiguity,
                gate_alpha=alpha_val,
                estimator_type=estimator_type,
                ukf_config=ukf_cfg,
                anomaly_config=self._anomaly_config,
            )
            eval_res = evaluate_tracker_on_scenario(bundle, tracker_config=tcfg, process_noise=self._process_noise)
            tracker: MultiTargetTracker = eval_res["tracker"]
            strategy_cmp = compare_association_strategies(
                seed=used_seed,
                include_outliers=bool(include_outliers),
                sensor_outage_mode=sensor_outage_mode,
                missed_detection_prob=miss_p,
                noise_scale=nscale,
            )
            self._tracking_state = {
                "tracker": tracker,
                "config": {
                    "strategy": strategy,
                    "ambiguity_policy": chosen_ambiguity,
                    "estimator_type": estimator_type,
                    "ukf_alpha": a_val,
                    "ukf_beta": b_val,
                    "ukf_kappa": k_val,
                    "gate_alpha": alpha_val,
                    "include_outliers": bool(include_outliers),
                    "sensor_outage_mode": sensor_outage_mode,
                    "missed_detection_prob": miss_p,
                    "noise_scale": nscale,
                    "seed": used_seed,
                },
                "metrics": eval_res["metrics"],
                "strategy_comparison": strategy_cmp["strategies"],
            }
            return {
                "provenance": "PREDICTED",
                "simulation_label": SIMULATED_LABEL,
                "operational_observations": False,
                "collision_probability_valid": False,
                "truth_vectors_exposed": False,
                "config": dict(self._tracking_state["config"]),
                "tracks_summary": tracker.get_tracks_summary(),
                "associations": tracker.get_association_history(),
                "metrics": dict(eval_res["metrics"]),
                "strategy_comparison": dict(strategy_cmp["strategies"]),
            }

    def get_tracking_tracks(self) -> dict[str, Any]:
        with self._lock:
            st = self._ensure_tracking_session()
            tracker: MultiTargetTracker = st["tracker"]
            return {
                **tracker.get_tracks_summary(),
                "truth_vectors_exposed": False,
                "config": dict(st["config"]),
            }

    def get_tracking_track_detail(self, track_id: str) -> dict[str, Any] | None:
        with self._lock:
            st = self._ensure_tracking_session()
            tracker: MultiTargetTracker = st["tracker"]
            detail = tracker.get_track_detail(track_id)
            if detail is None:
                return None
            return {
                "simulation_label": SIMULATED_LABEL,
                "operational_observations": False,
                "truth_vectors_exposed": False,
                "track": detail,
            }

    def get_tracking_observations(self) -> dict[str, Any]:
        with self._lock:
            st = self._ensure_tracking_session()
            tracker: MultiTargetTracker = st["tracker"]
            return {
                **tracker.get_observation_history(),
                "truth_vectors_exposed": False,
            }

    def get_tracking_associations(self) -> dict[str, Any]:
        with self._lock:
            st = self._ensure_tracking_session()
            tracker: MultiTargetTracker = st["tracker"]
            return {
                **tracker.get_association_history(),
                "truth_vectors_exposed": False,
            }

    def get_tracking_metrics(self) -> dict[str, Any]:
        with self._lock:
            st = self._ensure_tracking_session()
            return {
                "simulation_label": SIMULATED_LABEL,
                "operational_observations": False,
                "collision_probability_valid": False,
                "truth_vectors_exposed": False,
                "config": dict(st["config"]),
                "active_metrics": dict(st["metrics"]),
                "strategy_comparison": dict(st["strategy_comparison"]),
            }

    def _serialize_ukf_config(self, cfg: UKFConfig) -> dict[str, Any]:
        return {
            "alpha": float(cfg.alpha),
            "beta": float(cfg.beta),
            "kappa": float(cfg.kappa),
            "state_dim": int(cfg.state_dim),
            "min_eig_floor": float(cfg.min_eig_floor),
            "allow_psd_repair": bool(cfg.allow_psd_repair),
        }

    def get_ukf_config(self) -> dict[str, Any]:
        with self._lock:
            return {
                "provenance": "PREDICTED",
                "simulation_label": SIMULATED_LABEL,
                "operational_observations": False,
                "collision_probability_valid": False,
                "truth_vectors_exposed": False,
                "estimator_types": list(ESTIMATOR_TYPES),
                "benchmark_scenarios": list(BENCHMARK_SCENARIOS),
                "ukf_config": self._serialize_ukf_config(self._ukf_config),
            }

    def set_ukf_config(
        self,
        *,
        alpha: float | None = None,
        beta: float | None = None,
        kappa: float | None = None,
        allow_psd_repair: bool | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            a_val = (
                _validate_strict_finite_float(alpha, "alpha", min_value=1e-4, max_value=1.0)
                if alpha is not None
                else float(self._ukf_config.alpha)
            )
            b_val = (
                _validate_strict_finite_float(beta, "beta", min_value=0.0, max_value=10.0)
                if beta is not None
                else float(self._ukf_config.beta)
            )
            k_val = (
                _validate_strict_finite_float(kappa, "kappa", min_value=-5.5, max_value=20.0)
                if kappa is not None
                else float(self._ukf_config.kappa)
            )
            if allow_psd_repair is not None and not isinstance(allow_psd_repair, bool):
                raise ValueError("Invalid allow_psd_repair: expected boolean")
            rep_val = bool(self._ukf_config.allow_psd_repair) if allow_psd_repair is None else bool(allow_psd_repair)
            self._ukf_config = UKFConfig(
                alpha=a_val,
                beta=b_val,
                kappa=k_val,
                min_eig_floor=float(self._ukf_config.min_eig_floor),
                allow_psd_repair=rep_val,
            )
            return self.get_ukf_config()

    def run_ekf_vs_ukf_comparison(
        self,
        *,
        scenario_mode: str = "nominal_leo",
        target_object: str = "object_b",
        n_trials: int = 3,
        seeds: list[int] | tuple[int, ...] | None = None,
        seed_base: int = 76000,
        ukf_alpha: float | None = None,
        ukf_beta: float | None = None,
        ukf_kappa: float | None = None,
        allow_psd_repair: bool | None = None,
    ) -> dict[str, Any]:
        if not isinstance(scenario_mode, str) or scenario_mode not in BENCHMARK_SCENARIOS:
            raise ValueError(f"Invalid scenario_mode {scenario_mode!r}; expected {BENCHMARK_SCENARIOS}")
        if not isinstance(target_object, str) or target_object not in VALID_OBJECT_KEYS:
            raise ValueError(f"Invalid target_object {target_object!r}; expected {VALID_OBJECT_KEYS}")

        if seeds is not None:
            if not isinstance(seeds, (list, tuple)) or len(seeds) == 0 or len(seeds) > 10:
                raise ValueError("Invalid seeds: expected list/tuple of 1..10 integers")
            used_seeds = tuple(_validate_strict_int_value(s, "seeds[]", min_value=0) for s in seeds)
        else:
            nt = _validate_strict_int_value(n_trials, "n_trials", min_value=1)
            if nt > 10:
                raise ValueError("Invalid n_trials: must be <= 10")
            base = _validate_strict_int_value(seed_base, "seed_base", min_value=0)
            used_seeds = tuple(base + i for i in range(nt))

        with self._lock:
            if any(v is not None for v in (ukf_alpha, ukf_beta, ukf_kappa, allow_psd_repair)):
                self.set_ukf_config(
                    alpha=ukf_alpha,
                    beta=ukf_beta,
                    kappa=ukf_kappa,
                    allow_psd_repair=allow_psd_repair,
                )
            cfg = self._ukf_config
            res = run_ekf_vs_ukf_benchmark(
                scenario=self._context["scenario"],
                scenario_mode=scenario_mode,
                target_object=target_object,
                seeds=used_seeds,
                ukf_config=cfg,
                process_noise=self._process_noise,
            )
            payload = {
                **res,
                "truth_vectors_exposed": False,
                "collision_probability_valid": False,
            }
            self._ukf_comparison_result = payload
            return payload

    def get_ukf_diagnostics(self) -> dict[str, Any]:
        with self._lock:
            if self._ukf_comparison_result is None:
                self.run_ekf_vs_ukf_comparison(scenario_mode="nominal_leo", n_trials=3)
            tracker_info = None
            if self._tracking_state is not None:
                tr_sum = self._tracking_state["tracker"].get_tracks_summary()
                tracker_info = {
                    "estimator_type": tr_sum.get("estimator_type"),
                    "ukf_repairs": tr_sum.get("ukf_repairs", []),
                    "counts": tr_sum.get("counts"),
                }
            return {
                "provenance": "PREDICTED",
                "simulation_label": SIMULATED_LABEL,
                "operational_observations": False,
                "collision_probability_valid": False,
                "truth_vectors_exposed": False,
                "ukf_config": self._serialize_ukf_config(self._ukf_config),
                "latest_comparison": self._ukf_comparison_result,
                "tracker_ukf_status": tracker_info,
            }

    def get_anomaly_config(self) -> dict[str, Any]:
        with self._lock:
            return {
                "provenance": "PREDICTED",
                "simulation_label": SIMULATED_LABEL,
                "operational_observations": False,
                "truth_vectors_exposed": False,
                "confirmed_maneuver_claimed": False,
                "detector_names": list(ANOMALY_DETECTOR_NAMES),
                "classifications": list(ANOMALY_CLASSIFICATIONS),
                "benchmark_scenarios": list(ANOMALY_BENCHMARK_SCENARIOS),
                "config": self._anomaly_config.to_dict(),
            }

    def set_anomaly_config(
        self,
        *,
        cusum_k: float | None = None,
        cusum_h: float | None = None,
        cusum_scale_k: float | None = None,
        cusum_scale_h: float | None = None,
        cusum_huber_clip: float | None = None,
        glr_window_size: int | None = None,
        glr_min_post_change: int | None = None,
        glr_threshold: float | None = None,
        min_baseline_samples: int | None = None,
        nis_outlier_alpha: float | None = None,
        persistent_min_count: int | None = None,
        recovery_clean_epochs: int | None = None,
        sensor_corroboration_window_seconds: float | None = None,
        sensor_baselines: dict[str, float] | None = None,
        enabled_detectors: list[str] | tuple[str, ...] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            cur = self._anomaly_config
            ck = _validate_strict_positive_float(cusum_k, "cusum_k") if cusum_k is not None else cur.cusum_k
            ch = _validate_strict_positive_float(cusum_h, "cusum_h") if cusum_h is not None else cur.cusum_h
            csk = _validate_strict_positive_float(cusum_scale_k, "cusum_scale_k") if cusum_scale_k is not None else cur.cusum_scale_k
            csh = _validate_strict_positive_float(cusum_scale_h, "cusum_scale_h") if cusum_scale_h is not None else cur.cusum_scale_h
            chc = _validate_strict_positive_float(cusum_huber_clip, "cusum_huber_clip") if cusum_huber_clip is not None else cur.cusum_huber_clip
            gw = _validate_strict_int_value(glr_window_size, "glr_window_size", min_value=4) if glr_window_size is not None else cur.glr_window_size
            gp = _validate_strict_int_value(glr_min_post_change, "glr_min_post_change", min_value=2) if glr_min_post_change is not None else cur.glr_min_post_change
            gt = _validate_strict_positive_float(glr_threshold, "glr_threshold") if glr_threshold is not None else cur.glr_threshold
            mb = _validate_strict_int_value(min_baseline_samples, "min_baseline_samples", min_value=1) if min_baseline_samples is not None else cur.min_baseline_samples
            if nis_outlier_alpha is not None:
                na = _validate_strict_positive_float(nis_outlier_alpha, "nis_outlier_alpha")
                if na >= 1.0:
                    raise ValueError("Invalid nis_outlier_alpha: must lie in (0, 1)")
            else:
                na = cur.nis_outlier_alpha
            pc = _validate_strict_int_value(persistent_min_count, "persistent_min_count", min_value=2) if persistent_min_count is not None else cur.persistent_min_count
            rc = _validate_strict_int_value(recovery_clean_epochs, "recovery_clean_epochs", min_value=1) if recovery_clean_epochs is not None else cur.recovery_clean_epochs
            scw = (
                _validate_strict_positive_float(sensor_corroboration_window_seconds, "sensor_corroboration_window_seconds")
                if sensor_corroboration_window_seconds is not None
                else cur.sensor_corroboration_window_seconds
            )
            if sensor_baselines is not None:
                if not isinstance(sensor_baselines, dict):
                    raise ValueError("Invalid sensor_baselines: expected dict")
                sb = {str(k).strip().lower(): _validate_strict_positive_float(v, f"sensor_baselines[{k!r}]") for k, v in sensor_baselines.items()}
            else:
                sb = dict(cur.sensor_baselines)
            if enabled_detectors is not None:
                if not isinstance(enabled_detectors, (list, tuple)) or not enabled_detectors:
                    raise ValueError("Invalid enabled_detectors: expected non-empty list")
                ed = tuple(str(d) for d in enabled_detectors)
            else:
                ed = cur.enabled_detectors

            self._anomaly_config = AnomalyDetectorConfig(
                cusum_k=ck,
                cusum_h=ch,
                cusum_scale_k=csk,
                cusum_scale_h=csh,
                cusum_huber_clip=chc,
                glr_window_size=gw,
                glr_min_post_change=gp,
                glr_threshold=gt,
                min_baseline_samples=mb,
                nis_outlier_alpha=na,
                persistent_min_count=pc,
                recovery_clean_epochs=rc,
                sensor_corroboration_window_seconds=scw,
                sensor_baselines=sb,
                enabled_detectors=ed,
            )
            return self.get_anomaly_config()

    def get_anomalies_overview(self) -> dict[str, Any]:
        with self._lock:
            st = self._ensure_tracking_session()
            tracker: MultiTargetTracker = st["tracker"]
            ov = tracker.get_anomalies_overview()
            return {
                **ov,
                "latest_scenario_run": self._anomaly_run_result,
                "latest_benchmark_summary": (
                    self._anomaly_benchmark_result.get("aggregate_metrics")
                    if self._anomaly_benchmark_result
                    else None
                ),
            }

    def get_track_anomalies(self, track_id: str) -> dict[str, Any] | None:
        if not isinstance(track_id, str) or not track_id.strip():
            raise ValueError("track_id must be a non-empty string")
        with self._lock:
            st = self._ensure_tracking_session()
            tracker: MultiTargetTracker = st["tracker"]
            detail = tracker.get_track_anomalies(track_id)
            if detail is not None:
                return detail
            if self._anomaly_run_result and track_id == self._anomaly_run_result.get("track_id"):
                return dict(self._anomaly_run_result)
            return None

    def get_anomaly_benchmark(self) -> dict[str, Any]:
        with self._lock:
            if self._anomaly_benchmark_result is None:
                self._anomaly_benchmark_result = run_anomaly_benchmark(
                    scenario=self._context["scenario"],
                    seeds=(81000,),
                    detector_config=self._anomaly_config,
                    estimator_type="ekf",
                )
            return dict(self._anomaly_benchmark_result)

    def run_anomaly_detection_scenario(
        self,
        *,
        scenario_mode: str = "maneuver_like_state_change",
        estimator_type: str = "ekf",
        target_object: str = "object_b",
        seed: int = 81000,
        n_trials: int = 1,
        run_full_benchmark: bool = False,
        scenarios: list[str] | tuple[str, ...] | None = None,
        cusum_k: float | None = None,
        cusum_h: float | None = None,
        glr_window_size: int | None = None,
        glr_threshold: float | None = None,
    ) -> dict[str, Any]:
        if not isinstance(run_full_benchmark, bool):
            raise ValueError("Invalid run_full_benchmark: expected boolean")
        if not isinstance(estimator_type, str) or estimator_type not in ESTIMATOR_TYPES:
            raise ValueError(f"Invalid estimator_type {estimator_type!r}; expected {ESTIMATOR_TYPES}")
        if not isinstance(target_object, str) or target_object not in VALID_OBJECT_KEYS:
            raise ValueError(f"Invalid target_object {target_object!r}; expected {VALID_OBJECT_KEYS}")
        used_seed = _validate_strict_int_value(seed, "seed", min_value=0)
        nt = _validate_strict_int_value(n_trials, "n_trials", min_value=1)
        if nt > 5:
            raise ValueError("Invalid n_trials: must be <= 5")

        if any(v is not None for v in (cusum_k, cusum_h, glr_window_size, glr_threshold)):
            self.set_anomaly_config(
                cusum_k=cusum_k,
                cusum_h=cusum_h,
                glr_window_size=glr_window_size,
                glr_threshold=glr_threshold,
            )

        with self._lock:
            if run_full_benchmark:
                sc_list = tuple(scenarios) if scenarios is not None else ANOMALY_BENCHMARK_SCENARIOS
                for sc in sc_list:
                    if not isinstance(sc, str) or sc not in ANOMALY_BENCHMARK_SCENARIOS:
                        raise ValueError(f"Invalid scenario {sc!r}; expected {ANOMALY_BENCHMARK_SCENARIOS}")
                used_seeds = tuple(used_seed + i for i in range(nt))
                bench = run_anomaly_benchmark(
                    scenario=self._context["scenario"],
                    scenarios=sc_list,
                    seeds=used_seeds,
                    target_object=target_object,
                    detector_config=self._anomaly_config,
                    estimator_type=estimator_type,
                )
                self._anomaly_benchmark_result = bench
                return bench

            if not isinstance(scenario_mode, str) or scenario_mode not in ANOMALY_BENCHMARK_SCENARIOS:
                raise ValueError(f"Invalid scenario_mode {scenario_mode!r}; expected {ANOMALY_BENCHMARK_SCENARIOS}")

            raw = _run_single_anomaly_trial(
                scenario=self._context["scenario"],
                scenario_mode=scenario_mode,
                seed=used_seed,
                target_object=target_object,
                detector_config=self._anomaly_config,
                estimator_type=estimator_type,
            )
            latest_ev = raw.get("latest_evidence")
            track_id = latest_ev["track_id"] if latest_ev else f"TRK-{scenario_mode[:10].upper()}"
            priority_order = {
                "ORBITAL_ANOMALY_CANDIDATE": 5,
                "SENSOR_ANOMALY": 4,
                "PERSISTENT_RESIDUAL_CHANGE": 3,
                "ISOLATED_OUTLIER": 2,
                "INSUFFICIENT_EVIDENCE": 1,
                "NORMAL": 0,
            }
            peak_step = max(
                raw["timeline_preview"],
                key=lambda p: (priority_order.get(p["classification"], 0), p.get("glr_stat", 0.0)),
                default=None,
            )
            peak_class = peak_step["classification"] if peak_step else raw["final_classification"]
            payload = {
                "simulation_label": SIMULATED_LABEL,
                "operational_observations": False,
                "truth_vectors_exposed": False,
                "confirmed_maneuver_claimed": False,
                "scenario_mode": scenario_mode,
                "estimator_type": estimator_type,
                "target_object": target_object,
                "seed": used_seed,
                "track_id": track_id,
                "classification": peak_class,
                "final_classification": raw["final_classification"],
                "severity": peak_step["severity"] if peak_step else (latest_ev["severity"] if latest_ev else "NONE"),
                "confidence": peak_step["confidence"] if peak_step else (latest_ev["confidence"] if latest_ev else None),
                "explanation": peak_step["explanation"] if peak_step else (latest_ev["explanation"] if latest_ev else ""),
                "max_cusum_stat": raw["max_cusum_stat"],
                "max_glr_stat": raw["max_glr_stat"],
                "n_evidence": raw["n_evidence"],
                "ekf_vs_ukf_agree": raw["ekf_vs_ukf_agree"],
                "config": self._anomaly_config.to_dict(),
                "timeline": raw["timeline_preview"],
                "latest_evidence": latest_ev,
            }
            self._anomaly_run_result = payload
            return payload

    def _ensure_ml_corrector_trained(self) -> dict[str, Any]:
        if self._ml_state is None:
            try:
                recs = load_catalogue()
            except Exception:
                recs = self._catalogue
            self._ml_state = train_and_evaluate_ml_corrector(records=recs, config=self._ml_config)
        return self._ml_state

    def get_ml_correction_status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "provenance_contract": {
                    "catalogue_inputs": "PUBLIC",
                    "baseline_and_ml_predictions": "PREDICTED",
                    "reference_truth_trajectories": "SIMULATED",
                    "metrics": "EVALUATION",
                },
                "fitted": bool(self._ml_state is not None),
                "operational_accuracy_claimed": False,
                "truth_vectors_exposed": False,
                "config": self._ml_config.to_dict(),
                "evaluation": self._ml_state["evaluation"] if self._ml_state is not None else None,
            }

    def train_ml_corrector(
        self,
        *,
        ridge_alpha: float | None = None,
        ensemble_size: int | None = None,
        ood_hard_multiplier: float | None = None,
        epistemic_ratio_cap: float | None = None,
        seed: int | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            cur = self._ml_config
            ra = _validate_strict_positive_float(ridge_alpha, "ridge_alpha") if ridge_alpha is not None else cur.ridge_alpha
            ens = _validate_strict_int_value(ensemble_size, "ensemble_size", min_value=3) if ensemble_size is not None else cur.ensemble_size
            ohm = _validate_strict_positive_float(ood_hard_multiplier, "ood_hard_multiplier") if ood_hard_multiplier is not None else cur.ood_hard_multiplier
            erc = _validate_strict_positive_float(epistemic_ratio_cap, "epistemic_ratio_cap") if epistemic_ratio_cap is not None else cur.epistemic_ratio_cap
            sd = _validate_strict_int_value(seed, "seed", min_value=0) if seed is not None else cur.seed
            self._ml_config = MLCorrectionConfig(
                horizon_seconds_grid=cur.horizon_seconds_grid,
                ensemble_size=ens,
                ridge_alpha=ra,
                min_altitude_km=cur.min_altitude_km,
                max_altitude_km=cur.max_altitude_km,
                max_eccentricity=cur.max_eccentricity,
                max_horizon_seconds=cur.max_horizon_seconds,
                ood_soft_quantile=cur.ood_soft_quantile,
                ood_hard_multiplier=ohm,
                epistemic_ratio_cap=erc,
                max_pos_correction_km=cur.max_pos_correction_km,
                max_vel_correction_km_s=cur.max_vel_correction_km_s,
                max_rel_energy_change=cur.max_rel_energy_change,
                min_active_gate=cur.min_active_gate,
                seed=sd,
            )
            try:
                recs = load_catalogue()
            except Exception:
                recs = self._catalogue
            self._ml_state = train_and_evaluate_ml_corrector(records=recs, config=self._ml_config)
            return self.get_ml_correction_status()

    def evaluate_ml_corrector(self) -> dict[str, Any]:
        with self._lock:
            st = self._ensure_ml_corrector_trained()
            return dict(st["evaluation"])

    def predict_ml_orbit_correction(
        self,
        *,
        norad_id: int = 33741,
        dt_seconds: float = 1800.0,
    ) -> dict[str, Any]:
        nid = _validate_strict_int_value(norad_id, "norad_id", min_value=1)
        dt = _validate_strict_positive_float(dt_seconds, "dt_seconds")

        with self._lock:
            st = self._ensure_ml_corrector_trained()
            corrector = st["corrector"]

            # Locate requested PUBLIC OMM record from reference pair or catalogue
            rec = None
            for cand in self._catalogue:
                if int(cand.get("NORAD_CAT_ID", -1)) == nid:
                    rec = cand
                    break
            if rec is None:
                try:
                    for cand in load_catalogue():
                        if int(cand.get("NORAD_CAT_ID", -1)) == nid:
                            rec = cand
                            break
                except Exception:
                    pass
            if rec is None:
                raise ValueError(f"Unknown NORAD_CAT_ID: {nid}")

            from datetime import timedelta as _td
            from backend.orbital.propagator import parse_epoch as _pe
            from backend.retasking.uncertainty import SimulatedCovarianceModel as _SCM
            from backend.screening.conjunction import initialize_satellite as _is, propagate_satrec as _ps

            sat = _is(rec)
            anchor = DEFAULT_SCREEN_START_UTC
            p0, v0, err0 = _ps(sat, anchor)
            if err0 != 0:
                raise ValueError(f"SGP4 failed at anchor for NORAD {nid}")
            x0 = np.array(p0 + v0, dtype=np.float64)

            p_sgp4, v_sgp4, err_sgp4 = _ps(sat, anchor + _td(seconds=dt))
            if err_sgp4 != 0:
                raise ValueError(f"SGP4 failed at target epoch for NORAD {nid}")
            x_sgp4 = np.array(p_sgp4 + v_sgp4, dtype=np.float64)

            cov_m = _SCM("baseline")
            age_h = max(0.0, (anchor - _pe(rec["EPOCH"])).total_seconds() / 3600.0)
            p0_cov = cov_m.build_teme_covariance(x0[:3], x0[3:], age_hours=age_h)
            p_base = self._propagator.propagate(x0, p0_cov, dt)["covariance_teme"]

            # Strict causal inference: NEVER pass future reference trajectory
            pred = corrector.predict_state_correction(
                x0_teme=x0,
                dt_seconds=dt,
                bstar=float(rec.get("BSTAR") or 0.0),
                baseline_cov_teme=p_base,
            )
            sgp4_cowell_diff = float(np.linalg.norm(x_sgp4[:3] - pred["baseline_state_teme"][:3]))
            in_eval_split = nid in set(st["splits"].get("eval_norad_ids", []))
            in_train_split = nid in set(st["splits"].get("train_norad_ids", []))

            return {
                "provenance": {
                    "omm_input": "PUBLIC",
                    "sgp4_state": "PREDICTED",
                    "baseline_cowell_j2": "PREDICTED",
                    "ml_corrected_state": "PREDICTED",
                    "inference_truth_used": False,
                },
                "norad_cat_id": nid,
                "object_name": str(rec.get("OBJECT_NAME") or f"NORAD-{nid}"),
                "dt_seconds": float(dt),
                "split_membership": "EVAL_HELD_OUT" if in_eval_split else ("TRAIN_IN_SAMPLE" if in_train_split else "UNSEEN_CATALOGUE"),
                "sgp4_state_teme": [round(float(v), 6) for v in x_sgp4],
                "baseline_state_teme": [round(float(v), 6) for v in pred["baseline_state_teme"]],
                "corrected_state_teme": [round(float(v), 6) for v in pred["corrected_state_teme"]],
                "gated_residual_ric": [round(float(v), 6) for v in pred["gated_residual_ric"]],
                "raw_ml_residual_ric": [round(float(v), 6) for v in pred["raw_ml_residual_ric"]],
                "sgp4_cowell_disagreement_km": round(sgp4_cowell_diff, 5),
                "disagreement_note": "SGP4-vs-Cowell model disagreement only (NOT true orbital error).",
                "gate_weight": round(float(pred["gate_weight"]), 4),
                "fallback_to_baseline": bool(pred["fallback_to_baseline"]),
                "fallback_reasons": list(pred["fallback_reasons"]),
                "mahalanobis_ood_distance": round(float(pred["mahalanobis_ood_distance"]), 4),
                "ood_hard_threshold": round(float(pred["ood_hard_threshold"]), 4),
                "epistemic_pos_sigma_km": round(float(pred["epistemic_pos_sigma_km"]), 6),
                "epistemic_vel_sigma_km_s": round(float(pred["epistemic_vel_sigma_km_s"]), 8),
                "relative_energy_change": float(pred["relative_energy_change"]),
                "cov_metrics_teme": pred["cov_metrics_teme"],
            }

    def _build_planner_targets(
        self,
        *,
        include_missing_cov_track: bool = False,
        anomaly_track_b: bool = False,
    ) -> tuple[list[dict[str, Any]], datetime]:
        """Adapt active SANJAYA tracking/conjunction state causally (zero simulator truth)."""
        targets: list[dict[str, Any]] = []
        scen = self._context["scenario"]
        tca_iso = str(scen["event"]["tca_utc"])
        miss0 = float(scen["event"]["miss_distance_km"])

        if self._tracking_state is not None:
            tracker: MultiTargetTracker = self._tracking_state["tracker"]
            anom_ov = tracker.get_anomalies_overview()
            anom_map = {a["track_id"]: a for a in anom_ov.get("tracks", [])}
            t_start = min((tr.epoch_utc for tr in tracker._tracks.values()), default=self._context["t_anchor_utc"])
            conf_ids = [tid for tid, tr in sorted(tracker._tracks.items()) if tr.lifecycle_state != "TERMINATED"]
            for idx, tid in enumerate(conf_ids):
                tr = tracker._tracks[tid]
                partner_id = conf_ids[1] if (len(conf_ids) >= 2 and idx == 0) else (conf_ids[0] if (len(conf_ids) >= 2 and idx == 1) else None)
                an = anom_map.get(tid, {})
                targets.append({
                    "track_id": tid,
                    "norad_id": tr.norad_id,
                    "object_name": tr.object_name or f"TRACK-{tid}",
                    "lifecycle_state": tr.lifecycle_state,
                    "state_teme": tr.state_teme.copy(),
                    "cov_teme": tr.cov_teme.copy(),
                    "epoch_utc": tr.epoch_utc.isoformat().replace("+00:00", "Z"),
                    "conjunction_partner_track_id": partner_id,
                    "conjunction_tca_utc": tca_iso if partner_id else None,
                    "conjunction_miss_km": round(miss0, 4) if partner_id else None,
                    "anomaly_classification": an.get("classification", "NORMAL"),
                    "anomaly_score": float(an.get("latest_anomaly_score") or 0.0),
                })
        else:
            t_anchor = self._context["t_anchor_utc"]
            t_start = t_anchor
            obj_a = self._context["objects"]["object_a"]
            obj_b = self._context["objects"]["object_b"]
            p_a = (self._covs_curr["object_a"] if "object_a" in self._covs_curr else obj_a["p0_teme"]).copy()
            p_b = (self._covs_curr["object_b"] if "object_b" in self._covs_curr else obj_b["p0_teme"]).copy()
            x_a = (self._states_curr["object_a"] if "object_a" in self._states_curr else obj_a["x0"]).copy()
            x_b = (self._states_curr["object_b"] if "object_b" in self._states_curr else obj_b["x0"]).copy()
            ep_a = t_anchor + timedelta(seconds=float(self._curr_offsets.get("object_a", 0.0)))
            ep_b = t_anchor + timedelta(seconds=float(self._curr_offsets.get("object_b", 0.0)))
            anom_objs = (self._causal_detector.get("objects") or {})
            flagged_b = anomaly_track_b or bool((anom_objs.get("object_b") or {}).get("anomaly_flagged"))
            targets.extend([
                {
                    "track_id": f"TRK-{scen['event']['object_a']['norad_cat_id']}",
                    "norad_id": int(scen["event"]["object_a"]["norad_cat_id"]),
                    "object_name": str(scen["event"]["object_a"]["object_name"]),
                    "lifecycle_state": "CONFIRMED",
                    "state_teme": x_a,
                    "cov_teme": p_a,
                    "epoch_utc": ep_a.isoformat().replace("+00:00", "Z"),
                    "conjunction_partner_track_id": f"TRK-{scen['event']['object_b']['norad_cat_id']}",
                    "conjunction_tca_utc": tca_iso,
                    "conjunction_miss_km": round(miss0, 4),
                    "anomaly_classification": "NORMAL",
                    "anomaly_score": 0.0,
                },
                {
                    "track_id": f"TRK-{scen['event']['object_b']['norad_cat_id']}",
                    "norad_id": int(scen["event"]["object_b"]["norad_cat_id"]),
                    "object_name": str(scen["event"]["object_b"]["object_name"]),
                    "lifecycle_state": "CONFIRMED",
                    "state_teme": x_b,
                    "cov_teme": p_b,
                    "epoch_utc": ep_b.isoformat().replace("+00:00", "Z"),
                    "conjunction_partner_track_id": f"TRK-{scen['event']['object_a']['norad_cat_id']}",
                    "conjunction_tca_utc": tca_iso,
                    "conjunction_miss_km": round(miss0, 4),
                    "anomaly_classification": "ORBITAL_ANOMALY_CANDIDATE" if flagged_b else "NORMAL",
                    "anomaly_score": 1.65 if flagged_b else 0.0,
                },
            ])
        if include_missing_cov_track and targets:
            uncorr = dict(targets[0])
            uncorr.update({
                "track_id": "TRK-NOCOV",
                "norad_id": None,
                "object_name": "UNCORRELATED_NO_COVARIANCE",
                "lifecycle_state": "TENTATIVE",
                "cov_teme": None,
                "conjunction_partner_track_id": None,
                "conjunction_tca_utc": None,
                "conjunction_miss_km": None,
                "anomaly_classification": "INSUFFICIENT_EVIDENCE",
                "anomaly_score": 0.0,
            })
            targets.append(uncorr)
        return targets, t_start

    def _ensure_planner_plan(self) -> dict[str, Any]:
        if self._planner_plan is None:
            self.plan_phase5_retasking()
        return self._planner_plan

    def get_planner_status(self) -> dict[str, Any]:
        with self._lock:
            plan = self._ensure_planner_plan()
            return {
                "provenance": "PREDICTED",
                "simulation_label": SIMULATED_LABEL,
                "operational_observations": False,
                "truth_vectors_exposed": False,
                "collision_probability_valid": False,
                "scheduling_modes": list(SCHEDULING_MODES),
                "optimizer_methods": list(OPTIMIZER_METHODS),
                "config": self._planner_config.to_dict(),
                "sensors_status": plan["sensors_status"],
                "completed_count": plan["completed_count"],
                "pending_count": plan["pending_count"],
                "feasible_opportunities_count": plan["feasible_opportunities_count"],
                "total_expected_eig_nats": plan["total_expected_eig_nats"],
                "constraint_validation": plan["constraint_validation"],
                "replan_history_count": len(self._planner_replan_history),
            }

    def get_planner_config(self) -> dict[str, Any]:
        with self._lock:
            return {
                "provenance": "PREDICTED",
                "simulation_label": SIMULATED_LABEL,
                "truth_vectors_exposed": False,
                "scheduling_modes": list(SCHEDULING_MODES),
                "optimizer_methods": list(OPTIMIZER_METHODS),
                "config": self._planner_config.to_dict(),
                "sensors": [s.to_dict() for s in self._planner_sensors],
            }

    def set_planner_config(
        self,
        *,
        mode: str | None = None,
        optimizer_method: str | None = None,
        planning_horizon_seconds: float | None = None,
        slot_step_seconds: float | None = None,
        global_max_observations: int | None = None,
        estimator_mode: str | None = None,
        min_eig_nats: float | None = None,
        retask_switch_penalty: float | None = None,
        sensor_availability: dict[str, bool] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            cur = self._planner_config
            m_val = mode if mode is not None else cur.mode
            opt_val = optimizer_method if optimizer_method is not None else cur.optimizer_method
            hz_val = _validate_strict_positive_float(planning_horizon_seconds, "planning_horizon_seconds") if planning_horizon_seconds is not None else cur.planning_horizon_seconds
            st_val = _validate_strict_positive_float(slot_step_seconds, "slot_step_seconds") if slot_step_seconds is not None else cur.slot_step_seconds
            gmax_val = _validate_strict_int_value(global_max_observations, "global_max_observations", min_value=0) if global_max_observations is not None else cur.global_max_observations
            est_val = estimator_mode if estimator_mode is not None else cur.estimator_mode
            meig_val = _validate_strict_finite_float(min_eig_nats, "min_eig_nats", min_value=0.0) if min_eig_nats is not None else cur.min_eig_nats
            rpen_val = _validate_strict_finite_float(retask_switch_penalty, "retask_switch_penalty", min_value=0.0) if retask_switch_penalty is not None else cur.retask_switch_penalty

            if sensor_availability is not None:
                if not isinstance(sensor_availability, dict):
                    raise ValueError("Invalid sensor_availability: expected dict[sensor_id, bool]")
                updated_sensors = []
                known_sids = {s.sensor_id for s in self._planner_sensors}
                for k, v in sensor_availability.items():
                    if k not in known_sids:
                        raise ValueError(f"Unknown sensor_id {k!r}")
                    if not isinstance(v, bool):
                        raise ValueError(f"Invalid availability for {k}: expected boolean")
                for s in self._planner_sensors:
                    if s.sensor_id in sensor_availability:
                        updated_sensors.append(SimulatedSensorAsset(
                            sensor_id=s.sensor_id,
                            sensor_config=s.sensor_config,
                            obs_duration_seconds=s.obs_duration_seconds,
                            min_slew_seconds=s.min_slew_seconds,
                            slew_rate_deg_s=s.slew_rate_deg_s,
                            max_observations=s.max_observations,
                            resource_cost=s.resource_cost,
                            suitability_weight=s.suitability_weight,
                            available=sensor_availability[s.sensor_id],
                            availability_windows=s.availability_windows,
                            provenance=s.provenance,
                        ))
                    else:
                        updated_sensors.append(s)
                self._planner_sensors = updated_sensors

            self._planner_config = RetaskingPlannerConfig(
                mode=m_val,
                optimizer_method=opt_val,
                planning_horizon_seconds=hz_val,
                slot_step_seconds=st_val,
                global_max_observations=gmax_val,
                estimator_mode=est_val,
                min_eig_nats=meig_val,
                w_priority_uncertainty=cur.w_priority_uncertainty,
                w_priority_growth=cur.w_priority_growth,
                w_priority_conjunction=cur.w_priority_conjunction,
                w_priority_anomaly=cur.w_priority_anomaly,
                w_priority_lifecycle=cur.w_priority_lifecycle,
                w_util_eig=cur.w_util_eig,
                w_util_priority=cur.w_util_priority,
                w_util_conjunction_eig=cur.w_util_conjunction_eig,
                w_util_suitability=cur.w_util_suitability,
                w_util_cost=cur.w_util_cost,
                retask_switch_penalty=rpen_val,
            )
            self._planner_plan = None
            return self.get_planner_config()

    def plan_phase5_retasking(
        self,
        *,
        mode: str | None = None,
        optimizer_method: str | None = None,
        global_max_observations: int | None = None,
        estimator_mode: str | None = None,
        reset_locked: bool = True,
    ) -> dict[str, Any]:
        if not isinstance(reset_locked, bool):
            raise ValueError("Invalid reset_locked: expected boolean")
        with self._lock:
            if any(v is not None for v in (mode, optimizer_method, global_max_observations, estimator_mode)):
                self.set_planner_config(
                    mode=mode,
                    optimizer_method=optimizer_method,
                    global_max_observations=global_max_observations,
                    estimator_mode=estimator_mode,
                )
            if reset_locked:
                self._planner_locked_completed = []
                self._planner_replan_history = []
            targets, t_start = self._build_planner_targets()
            plan = plan_observation_schedule(
                targets=targets,
                sensors=self._planner_sensors,
                planning_start_utc=t_start,
                config=self._planner_config,
                locked_completed=self._planner_locked_completed,
                propagator=self._propagator,
                process_noise=self._process_noise,
            )
            self._planner_plan = plan
            return dict(plan)

    def replan_phase5_retasking(
        self,
        *,
        reason: str = "NEW_EVIDENCE_RECEIVED",
        anomaly_track_b: bool = False,
        disable_sensor_id: str | None = None,
        complete_first_pending: bool = True,
        mode: str | None = None,
    ) -> dict[str, Any]:
        for bn, bv in (("anomaly_track_b", anomaly_track_b), ("complete_first_pending", complete_first_pending)):
            if not isinstance(bv, bool):
                raise ValueError(f"Invalid {bn}: expected boolean")
        with self._lock:
            prev_plan = self._ensure_planner_plan()
            prev_sched = list(prev_plan["schedule"])
            prev_pending_ids = {o["opportunity_id"] for o in prev_sched if not o.get("locked")}

            if complete_first_pending:
                first_pend = next((o for o in prev_sched if not o.get("locked")), None)
                if first_pend is not None:
                    self._planner_locked_completed.append({**first_pend, "status": "COMPLETED", "locked": True})

            if disable_sensor_id is not None:
                self.set_planner_config(sensor_availability={disable_sensor_id: False})
            if mode is not None:
                self.set_planner_config(mode=mode)

            # Determine replanning clock at or just after latest completed observation
            targets, base_start = self._build_planner_targets(anomaly_track_b=anomaly_track_b)
            plan_clock = base_start
            if self._planner_locked_completed:
                from backend.retasking.scheduler import _parse_utc as _ps_utc
                last_end = max(_ps_utc(x["end_utc"]) for x in self._planner_locked_completed)
                if last_end > plan_clock:
                    plan_clock = last_end

            new_plan = plan_observation_schedule(
                targets=targets,
                sensors=self._planner_sensors,
                planning_start_utc=plan_clock,
                config=self._planner_config,
                locked_completed=self._planner_locked_completed,
                previous_pending_ids=prev_pending_ids,
                propagator=self._propagator,
                process_noise=self._process_noise,
            )
            delta = diff_schedules(prev_sched, new_plan["schedule"], reason=str(reason))
            self._planner_plan = new_plan
            entry = {
                "replan_index": len(self._planner_replan_history) + 1,
                "reason": str(reason),
                "anomaly_escalated": bool(anomaly_track_b),
                "diff": delta,
            }
            self._planner_replan_history.append(entry)
            return {
                **new_plan,
                "replan_delta": delta,
                "replan_history": list(self._planner_replan_history),
            }

    def get_planner_opportunities(self) -> dict[str, Any]:
        with self._lock:
            plan = self._ensure_planner_plan()
            return {
                "provenance": "PREDICTED",
                "simulation_label": SIMULATED_LABEL,
                "truth_vectors_exposed": False,
                "feasible_count": plan["feasible_opportunities_count"],
                "total_count": plan["total_opportunities_count"],
                "opportunities": plan["opportunities"],
            }

    def get_planner_priorities(self) -> dict[str, Any]:
        with self._lock:
            plan = self._ensure_planner_plan()
            return {
                "provenance": "PREDICTED",
                "simulation_label": SIMULATED_LABEL,
                "truth_vectors_exposed": False,
                "priorities": plan["priorities"],
            }

    def get_planner_schedule(self) -> dict[str, Any]:
        with self._lock:
            plan = self._ensure_planner_plan()
            return {
                "provenance": "PREDICTED",
                "simulation_label": SIMULATED_LABEL,
                "truth_vectors_exposed": False,
                "mode": plan["mode"],
                "schedule": plan["schedule"],
                "completed_count": plan["completed_count"],
                "pending_count": plan["pending_count"],
                "rejected_candidates": plan["rejected_candidates"],
                "sensors_status": plan["sensors_status"],
                "constraint_validation": plan["constraint_validation"],
                "replan_history": list(self._planner_replan_history),
            }

    def get_planner_diagnostics(self) -> dict[str, Any]:
        with self._lock:
            plan = self._ensure_planner_plan()
            return {
                "provenance": "PREDICTED",
                "simulation_label": SIMULATED_LABEL,
                "truth_vectors_exposed": False,
                "config": self._planner_config.to_dict(),
                "constraint_validation": plan["constraint_validation"],
                "total_expected_eig_nats": plan["total_expected_eig_nats"],
                "total_resource_cost": plan["total_resource_cost"],
                "replan_history": list(self._planner_replan_history),
                "benchmark_summary": self._planner_benchmark_result,
            }

    def evaluate_planner_strategies(
        self,
        *,
        n_trials: int = 2,
        seed_base: int = 91000,
        global_max_observations: int = 6,
    ) -> dict[str, Any]:
        nt = _validate_strict_int_value(n_trials, "n_trials", min_value=1)
        if nt > 5:
            raise ValueError("Invalid n_trials: must be <= 5")
        sb = _validate_strict_int_value(seed_base, "seed_base", min_value=0)
        gmax = _validate_strict_int_value(global_max_observations, "global_max_observations", min_value=1)
        with self._lock:
            res = run_retasking_scheduler_benchmark(
                scenario=self._context["scenario"],
                seeds=tuple(sb + i for i in range(nt)),
                global_max_observations=gmax,
            )
            self._planner_benchmark_result = res
            return res
