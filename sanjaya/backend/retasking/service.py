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
from datetime import datetime, timezone
from typing import Any

import numpy as np

from backend.orbital.propagator import load_catalogue
from backend.retasking.ekf import ProcessNoiseConfig, _propagate_state_and_cov, _symmetrize
from backend.retasking.frames import compute_pointing_geometry
from backend.retasking.lidar import (
    SimulatedLidarConfig,
    predict_lidar_measurement_and_jacobian,
    wrap_angle_rad,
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
    ) -> None:
        self._lock = threading.RLock()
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
            return {
                "simulation_label": SIMULATED_LABEL,
                "collision_probability_valid": False,
                "autonomous_collision_avoidance": False,
                "scenario": {
                    "norad_a": int(self._context["objects"]["object_a"]["norad_id"]),
                    "norad_b": int(self._context["objects"]["object_b"]["norad_id"]),
                    "name_a": self._context["objects"]["object_a"]["record"].get("OBJECT_NAME"),
                    "name_b": self._context["objects"]["object_b"]["record"].get("OBJECT_NAME"),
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
