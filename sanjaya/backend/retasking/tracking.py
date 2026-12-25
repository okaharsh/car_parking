"""Multi-Target Observation Association, Track Lifecycle Management & Sequential EKF Engine.

SCIENTIFIC & PROVENANCE BOUNDARIES:
- Operates strictly causally on chronological SIMULATED sensor streams (Optical, Radar, LiDAR)
  plus explicit prior catalog track seeds (PUBLIC OMM -> PREDICTED SGP4/Cowell+J2 initial state).
- Zero access to simulator truth (true delta-V, initial error dx0, true object-to-observation labels).
- Never invents NORAD IDs for newly initiated uncorrelated tracks (catalog_object_id=None, norad_id=None).
- Updates use Joseph-form covariance preservation with verified PSD metrics and non-duplicate guards.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Sequence

import numpy as np

from backend.retasking.anomaly import AnomalyDetectorConfig, TrackAnomalyMonitor
from backend.retasking.association import (
    _symmetrize,
    associate_global_batch,
    associate_nearest_neighbor,
    associate_probabilistic_pda,
    validate_and_sort_observations,
    validate_covariance_matrix,
)
from backend.retasking.ekf import ProcessNoiseConfig, _propagate_state_and_cov
from backend.retasking.frames import (
    compute_pointing_geometry,
    ecef_to_sez_matrix,
    station_teme_km,
    teme_to_ecef_matrix,
)
from backend.retasking.lidar import wrap_angle_rad
from backend.retasking.sensors import (
    SENSOR_PRIORITY,
    SensorConfig,
    predict_sensor_measurement_and_jacobian,
)
from backend.retasking.uncertainty import UncertaintyPropagator, cov_6x6_metrics
from backend.retasking.ukf import (
    UKFConfig,
    UKFNumericalError,
    ukf_evaluate_measurement,
    ukf_predict,
    ukf_update,
)


TRACK_STATES = (
    "TENTATIVE",
    "CONFIRMED",
    "COASTING",
    "LOST",
    "TERMINATED",
)
ACTIVE_TRACK_STATES = ("TENTATIVE", "CONFIRMED", "COASTING", "LOST")
ASSOCIATION_STRATEGIES = ("nearest_neighbor", "global_hungarian", "probabilistic_pda")
AMBIGUITY_POLICIES = ("hold_update", "winner_take_all", "probabilistic_soft")
ESTIMATOR_TYPES = ("ekf", "ukf")

SIMULATED_LABEL = "SIMULATED"
EARTH_MU_KM3_S2 = 398600.4418


@dataclass(frozen=True)
class TrackManagementConfig:
    """Configurable statistical gating, assignment, and track lifecycle thresholds."""

    strategy: str = "global_hungarian"  # nearest_neighbor | global_hungarian | probabilistic_pda
    ambiguity_policy: str = "hold_update"  # hold_update | winner_take_all | probabilistic_soft
    gate_alpha: float = 0.001
    confirm_min_hits: int = 3
    confirm_window_scans: int = 5
    coast_after_misses: int = 2
    lost_after_misses: int = 5
    terminate_after_misses: int = 8
    lost_timeout_seconds: float = 360.0
    terminate_timeout_seconds: float = 720.0
    detection_probability: float = 0.92
    clutter_density: float = 1e-6
    unassigned_initiation_cost: float = 26.0
    ambiguity_nll_margin: float = 1.5
    pda_dominance_threshold: float = 0.70
    pda_min_margin: float = 0.15
    allow_tentative_initiation: bool = True
    max_tentative_tracks: int = 24
    nominal_leo_range_km: float = 1100.0
    batch_window_seconds: float = 1.0
    enable_chi2_gating: bool = True
    estimator_type: str = "ekf"  # ekf | ukf
    ukf_config: UKFConfig = UKFConfig()
    enable_anomaly_detection: bool = True
    anomaly_config: AnomalyDetectorConfig = AnomalyDetectorConfig()

    def __post_init__(self) -> None:
        if self.strategy not in ASSOCIATION_STRATEGIES:
            raise ValueError(f"Unknown strategy {self.strategy!r}; expected {ASSOCIATION_STRATEGIES}")
        if self.ambiguity_policy not in AMBIGUITY_POLICIES:
            raise ValueError(f"Unknown ambiguity_policy {self.ambiguity_policy!r}; expected {AMBIGUITY_POLICIES}")
        if self.estimator_type not in ESTIMATOR_TYPES:
            raise ValueError(f"Unknown estimator_type {self.estimator_type!r}; expected {ESTIMATOR_TYPES}")
        if not (0.0 < float(self.gate_alpha) < 1.0):
            raise ValueError("gate_alpha must lie strictly in (0, 1)")
        if int(self.confirm_min_hits) < 1:
            raise ValueError("confirm_min_hits must be >= 1")
        if int(self.confirm_window_scans) < int(self.confirm_min_hits):
            raise ValueError("confirm_window_scans must be >= confirm_min_hits")
        if not (1 <= int(self.coast_after_misses) <= int(self.lost_after_misses) <= int(self.terminate_after_misses)):
            raise ValueError("Miss thresholds must satisfy 1 <= coast <= lost <= terminate")
        if float(self.lost_timeout_seconds) <= 0.0 or float(self.terminate_timeout_seconds) < float(self.lost_timeout_seconds):
            raise ValueError("Timeouts must satisfy 0 < lost_timeout_seconds <= terminate_timeout_seconds")


@dataclass
class TrackRecord:
    """Mutable state of an estimated orbital track managed cleanly in TEME coordinates."""

    track_id: str
    lifecycle_state: str
    state_teme: np.ndarray
    cov_teme: np.ndarray
    epoch_utc: datetime
    catalog_object_id: str | None = None
    norad_id: int | None = None
    object_name: str | None = None
    provenance: str = "PREDICTED"
    initiation_source: str = "CATALOGUE_PRIOR"
    estimator_type: str = "ekf"
    first_obs_utc: datetime | None = None
    last_obs_utc: datetime | None = None
    accepted_count: int = 0
    rejected_count: int = 0
    consecutive_misses: int = 0
    recent_hits: list[bool] = field(default_factory=list)
    sensor_history: list[str] = field(default_factory=list)
    association_history: list[dict[str, Any]] = field(default_factory=list)
    state_history: list[dict[str, Any]] = field(default_factory=list)

    def to_summary_dict(self) -> dict[str, Any]:
        metrics = cov_6x6_metrics(self.cov_teme)
        return {
            "track_id": self.track_id,
            "lifecycle_state": self.lifecycle_state,
            "catalog_object_id": self.catalog_object_id,
            "norad_id": self.norad_id,
            "object_name": self.object_name,
            "provenance": self.provenance,
            "initiation_source": self.initiation_source,
            "estimator_type": self.estimator_type,
            "epoch_utc": self.epoch_utc.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
            "first_obs_utc": self.first_obs_utc.isoformat().replace("+00:00", "Z") if self.first_obs_utc else None,
            "last_obs_utc": self.last_obs_utc.isoformat().replace("+00:00", "Z") if self.last_obs_utc else None,
            "accepted_count": int(self.accepted_count),
            "rejected_count": int(self.rejected_count),
            "consecutive_misses": int(self.consecutive_misses),
            "sensor_history": list(self.sensor_history),
            "state_teme": [round(float(v), 6) for v in self.state_teme],
            "pos_rss_sigma_km": round(float(metrics["pos_rss_sigma_km"]), 6),
            "vel_rss_sigma_km_s": round(float(metrics["vel_rss_sigma_km_s"]), 8),
            "is_psd": bool(metrics["is_psd"]),
            "min_eigenvalue": float(metrics["min_eigenvalue"]),
            "updates_logged": len(self.state_history),
        }

    def to_detail_dict(self) -> dict[str, Any]:
        return {
            **self.to_summary_dict(),
            "association_history": list(self.association_history),
            "state_history": list(self.state_history),
        }


def _observation_signature(obs: Mapping[str, Any]) -> str:
    z = np.asarray(obs["z_meas"], dtype=np.float64).tobytes()
    raw = f"{obs.get('sensor_id')}|{obs.get('timestamp_utc')}".encode("utf-8") + z
    return hashlib.sha256(raw).hexdigest()[:16]


def _joseph_ekf_update(
    x_pred: np.ndarray,
    p_pred: np.ndarray,
    h_jac: np.ndarray,
    nu: np.ndarray,
    s_mat: np.ndarray,
    r_cov: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    k_gain = np.linalg.solve(s_mat, h_jac @ p_pred).T
    x_post = x_pred + k_gain @ nu
    eye6 = np.eye(6, dtype=np.float64)
    i_kh = eye6 - k_gain @ h_jac
    p_post = _symmetrize(i_kh @ p_pred @ i_kh.T + k_gain @ r_cov @ k_gain.T)
    metrics = cov_6x6_metrics(p_post)
    if not metrics["is_psd"]:
        raise RuntimeError(f"Track Joseph EKF lost PSD: min_eig={metrics['min_eigenvalue']}")
    return x_post, p_post, metrics


def _iterated_joseph_ekf_update(
    x_pred: np.ndarray,
    p_pred: np.ndarray,
    obs: Mapping[str, Any],
    initial_eval: Mapping[str, Any],
    max_iter: int = 4,
) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    """Gauss-Newton Iterated Joseph EKF update for highly nonlinear tentative track convergence."""
    cfg = obs.get("config")
    if cfg is None:
        return _joseph_ekf_update(
            x_pred, p_pred, initial_eval["h_jac"], initial_eval["innovation"], initial_eval["s_mat"], initial_eval["r_cov"]
        )

    z_meas = np.asarray(obs["z_meas"], dtype=np.float64)
    r_cov = np.asarray(initial_eval["r_cov"], dtype=np.float64)
    angle_indices = tuple(obs.get("angle_indices") or ())
    ts = obs["timestamp_dt"]

    x_iter = x_pred.copy()
    h_curr = initial_eval["h_jac"]
    s_curr = initial_eval["s_mat"]
    k_curr = np.linalg.solve(s_curr, h_curr @ p_pred).T
    x_iter = x_pred + k_curr @ initial_eval["innovation"]

    for _ in range(max(1, int(max_iter) - 1)):
        try:
            h_val, h_jac_new, _ = predict_sensor_measurement_and_jacobian(x_iter, ts, cfg)
            nu_raw = z_meas - h_val
            for aidx in angle_indices:
                if 0 <= int(aidx) < len(nu_raw):
                    nu_raw[int(aidx)] = wrap_angle_rad(float(nu_raw[int(aidx)]))
            s_new = _symmetrize(h_jac_new @ p_pred @ h_jac_new.T + r_cov)
            k_new = np.linalg.solve(s_new, h_jac_new @ p_pred).T
            # Gauss-Newton IEKF step anchored to prior x_pred
            residual = nu_raw - h_jac_new @ (x_pred - x_iter)
            x_next = x_pred + k_new @ residual
            if not np.all(np.isfinite(x_next)):
                break
            step_norm = float(np.linalg.norm(x_next[:3] - x_iter[:3]))
            x_iter = x_next
            h_curr = h_jac_new
            k_curr = k_new
            if step_norm < 1e-6:
                break
        except (ValueError, RuntimeError, np.linalg.LinAlgError):
            break

    eye6 = np.eye(6, dtype=np.float64)
    i_kh = eye6 - k_curr @ h_curr
    p_post = _symmetrize(i_kh @ p_pred @ i_kh.T + k_curr @ r_cov @ k_curr.T)
    metrics = cov_6x6_metrics(p_post)
    if not metrics["is_psd"]:
        raise RuntimeError(f"Track IEKF lost PSD: min_eig={metrics['min_eigenvalue']}")
    return x_iter, p_post, metrics


def _try_initiate_state_from_observation(
    obs: Mapping[str, Any],
    nominal_range_km: float = 1100.0,
) -> tuple[np.ndarray, np.ndarray, str]:
    """Initialize a coarse physical 6D TEME state + PD covariance for a tentative uncorrelated track."""
    cfg = obs.get("config")
    station = getattr(cfg, "station", None)
    ts = obs["timestamp_dt"]
    z = np.asarray(obs["z_meas"], dtype=np.float64)
    stype = str(obs.get("sensor_type"))
    mode = str(getattr(cfg, "measurement_mode", ""))

    if station is not None and stype == "radar" and mode == "range_rate_angles" and len(z) == 4:
        rho, rho_dot, az, el = float(z[0]), float(z[1]), float(z[2]), float(z[3])
        ce, se = math.cos(el), math.sin(el)
        rho_sez = np.array([-rho * ce * math.cos(az), rho * ce * math.sin(az), rho * se], dtype=np.float64)
        q_t2s = ecef_to_sez_matrix(station.latitude_deg, station.longitude_deg) @ teme_to_ecef_matrix(ts)
        rho_teme = q_t2s.T @ rho_sez
        r0 = station_teme_km(station, ts) + rho_teme
        u_los = rho_teme / max(1e-6, float(np.linalg.norm(rho_teme)))
        v0 = u_los * rho_dot
        x0 = np.concatenate((r0, v0))
        p0 = np.diag([25.0, 25.0, 25.0, 49.0, 49.0, 49.0]).astype(np.float64)
        return x0, p0, "RADAR_4D_DIRECT"

    if station is not None and stype == "optical" and mode == "topocentric_az_el" and len(z) == 2:
        az, el = float(z[0]), float(z[1])
        rho = float(nominal_range_km)
        ce, se = math.cos(el), math.sin(el)
        rho_sez = np.array([-rho * ce * math.cos(az), rho * ce * math.sin(az), rho * se], dtype=np.float64)
        q_t2s = ecef_to_sez_matrix(station.latitude_deg, station.longitude_deg) @ teme_to_ecef_matrix(ts)
        r0 = station_teme_km(station, ts) + q_t2s.T @ rho_sez
        x0 = np.concatenate((r0, np.zeros(3, dtype=np.float64)))
        p0 = np.diag([250000.0, 250000.0, 250000.0, 64.0, 64.0, 64.0]).astype(np.float64)
        return x0, p0, "OPTICAL_ANGLES_RANGE_PRIOR"

    if station is not None and stype == "optical" and mode == "topocentric_ra_dec" and len(z) == 2:
        ra, dec = float(z[0]), float(z[1])
        rho = float(nominal_range_km)
        u_teme = np.array([math.cos(dec) * math.cos(ra), math.cos(dec) * math.sin(ra), math.sin(dec)], dtype=np.float64)
        r0 = station_teme_km(station, ts) + rho * u_teme
        x0 = np.concatenate((r0, np.zeros(3, dtype=np.float64)))
        p0 = np.diag([250000.0, 250000.0, 250000.0, 64.0, 64.0, 64.0]).astype(np.float64)
        return x0, p0, "OPTICAL_RADEC_RANGE_PRIOR"

    # Range-only / Range+Doppler fallback along zenith from station
    if station is not None:
        r_gs = station_teme_km(station, ts)
        u_zen = r_gs / max(1e-6, float(np.linalg.norm(r_gs)))
        rho = float(z[0]) if len(z) >= 1 else float(nominal_range_km)
        r0 = r_gs + rho * u_zen
        x0 = np.concatenate((r0, np.zeros(3, dtype=np.float64)))
        p0 = np.diag([1e6, 1e6, 1e6, 64.0, 64.0, 64.0]).astype(np.float64)
        return x0, p0, "RANGE_ZENITH_COARSE_PRIOR"

    raise ValueError("Cannot initiate track without station geometry")


class MultiTargetTracker:
    """Sequential causal multi-sensor, multi-object orbital tracker with track lifecycle state."""

    def __init__(
        self,
        config: TrackManagementConfig = TrackManagementConfig(),
        process_noise: ProcessNoiseConfig = ProcessNoiseConfig(),
        default_configs: Mapping[str, SensorConfig] | None = None,
    ) -> None:
        self.config = config
        self.process_noise = process_noise
        self.default_configs = dict(default_configs) if default_configs else {}
        self._propagator = UncertaintyPropagator()
        self._tracks: dict[str, TrackRecord] = {}
        self._track_seq: int = 0
        self._current_time: datetime | None = None
        self._seen_obs_ids: set[str] = set()
        self._seen_signatures: set[str] = set()
        self._observation_log: list[dict[str, Any]] = []
        self._association_log: list[dict[str, Any]] = []
        self._rejected_observations: list[dict[str, Any]] = []
        self._identity_switches: int = 0
        self._ukf_predict_bundles: dict[str, dict[str, Any]] = {}
        self._ukf_repairs: list[dict[str, Any]] = []
        self._anomaly_monitor = TrackAnomalyMonitor(
            config=self.config.anomaly_config,
            estimator_type=self.config.estimator_type,
        )

    def seed_track(
        self,
        *,
        state_teme: np.ndarray | Sequence[float],
        cov_teme: np.ndarray | Sequence[Sequence[float]],
        epoch_utc: datetime,
        lifecycle_state: str = "CONFIRMED",
        catalog_object_id: str | None = None,
        norad_id: int | None = None,
        object_name: str | None = None,
        track_id: str | None = None,
    ) -> TrackRecord:
        """Register an initial orbital track seed without leaking truth parameters."""
        if lifecycle_state not in TRACK_STATES:
            raise ValueError(f"Invalid lifecycle_state {lifecycle_state!r}")
        x = np.asarray(state_teme, dtype=np.float64).copy()
        if x.shape != (6,) or not np.all(np.isfinite(x)):
            raise ValueError("state_teme must have shape (6,) with finite entries")
        p_ok, p_valid, p_reason = validate_covariance_matrix(cov_teme, 6, require_strict_pd=False)
        if not p_ok or p_valid is None:
            raise ValueError(f"Invalid seed cov_teme: {p_reason}")

        ts = epoch_utc.astimezone(timezone.utc) if epoch_utc.tzinfo else epoch_utc.replace(tzinfo=timezone.utc)
        self._track_seq += 1
        tid = track_id or f"TRK-{self._track_seq:04d}"
        if tid in self._tracks:
            raise ValueError(f"Duplicate track_id {tid!r}")

        metrics = cov_6x6_metrics(p_valid)
        rec = TrackRecord(
            track_id=tid,
            lifecycle_state=lifecycle_state,
            state_teme=x,
            cov_teme=p_valid.copy(),
            epoch_utc=ts,
            catalog_object_id=catalog_object_id,
            norad_id=int(norad_id) if norad_id is not None else None,
            object_name=object_name,
            provenance="PREDICTED",
            initiation_source="CATALOGUE_PRIOR",
            estimator_type=self.config.estimator_type,
            state_history=[{
                "timestamp_utc": ts.isoformat().replace("+00:00", "Z"),
                "event": "TRACK_SEEDED",
                "lifecycle_state": lifecycle_state,
                "sensor_type": None,
                "pos_rss_sigma_km": round(float(metrics["pos_rss_sigma_km"]), 6),
                "vel_rss_sigma_km_s": round(float(metrics["vel_rss_sigma_km_s"]), 8),
            }],
        )
        self._tracks[tid] = rec
        if self._current_time is None or ts < self._current_time:
            self._current_time = ts
        return rec

    def _active_track_ids(self) -> list[str]:
        return sorted(
            tid for tid, tr in self._tracks.items() if tr.lifecycle_state != "TERMINATED"
        )

    def _propagate_track_to(self, track: TrackRecord, target_ts: datetime) -> tuple[np.ndarray, np.ndarray]:
        dt = (target_ts - track.epoch_utc).total_seconds()
        if dt < -1e-9:
            raise ValueError(f"Non-causal propagation requested for {track.track_id}: dt={dt}")
        dt_pos = max(0.0, dt)
        used_ukf_bundle = False
        if self.config.estimator_type == "ukf":
            pred_bundle = ukf_predict(
                track.state_teme,
                track.cov_teme,
                dt_pos,
                ukf_config=self.config.ukf_config,
                process_noise=self.process_noise,
            )
            x_prop = pred_bundle["x_pred"]
            p_prop = pred_bundle["p_pred"]
            if pred_bundle.get("repairs"):
                self._ukf_repairs.append({
                    "track_id": track.track_id,
                    "stage": "predict",
                    "timestamp_utc": target_ts.isoformat().replace("+00:00", "Z"),
                    "repairs": list(pred_bundle["repairs"]),
                })
            self._ukf_predict_bundles[track.track_id] = pred_bundle
            used_ukf_bundle = True
        else:
            x_prop, p_prop = _propagate_state_and_cov(
                track.state_teme,
                track.cov_teme,
                dt_pos,
                self._propagator,
                self.process_noise,
            )
        # Single-epoch tentative tracks lack transverse velocity; account for 2nd-order LOS curvature until 2+ epochs fix v
        if track.lifecycle_state == "TENTATIVE" and dt_pos > 1.0:
            distinct_epochs = len({a.get("timestamp_utc") for a in track.association_history if a.get("timestamp_utc")})
            if distinct_epochs < 2:
                curv_sigma_km = min(60.0, 0.03 * dt_pos * dt_pos)
                p_prop = p_prop.copy()
                p_prop[:3, :3] += np.eye(3, dtype=np.float64) * (curv_sigma_km * curv_sigma_km)
                p_prop = _symmetrize(p_prop)
                if used_ukf_bundle:
                    # Force fresh sigma-point sampling if tentative curvature inflated covariance
                    self._ukf_predict_bundles.pop(track.track_id, None)
        return x_prop, p_prop

    def _commit_track_propagation(self, track: TrackRecord, target_ts: datetime, x_prop: np.ndarray, p_prop: np.ndarray) -> None:
        track.state_teme = x_prop
        track.cov_teme = p_prop
        track.epoch_utc = target_ts

    def _apply_hit_lifecycle(self, track: TrackRecord, sensor_type: str, ts: datetime, assoc_info: dict[str, Any]) -> None:
        prev_state = track.lifecycle_state
        track.accepted_count += 1
        track.consecutive_misses = 0
        if track.first_obs_utc is None:
            track.first_obs_utc = ts
        track.last_obs_utc = ts
        track.recent_hits.append(True)
        if len(track.recent_hits) > self.config.confirm_window_scans:
            track.recent_hits = track.recent_hits[-self.config.confirm_window_scans :]
        if sensor_type not in track.sensor_history:
            track.sensor_history.append(sensor_type)

        if track.lifecycle_state in ("COASTING", "LOST"):
            track.lifecycle_state = "CONFIRMED"
        elif track.lifecycle_state == "TENTATIVE":
            hits_in_window = sum(1 for h in track.recent_hits if h)
            if hits_in_window >= int(self.config.confirm_min_hits):
                track.lifecycle_state = "CONFIRMED"

        metrics = cov_6x6_metrics(track.cov_teme)
        track.association_history.append({
            "timestamp_utc": ts.isoformat().replace("+00:00", "Z"),
            "observation_id": assoc_info.get("observation_id"),
            "sensor_id": assoc_info.get("sensor_id"),
            "sensor_type": sensor_type,
            "nis": round(float(assoc_info["nis"]), 6),
            "normalized_nis": round(float(assoc_info["normalized_nis"]), 6),
            "dof": int(assoc_info["dof"]),
            "lifecycle_before": prev_state,
            "lifecycle_after": track.lifecycle_state,
            "probability": assoc_info.get("probability"),
        })
        track.state_history.append({
            "timestamp_utc": ts.isoformat().replace("+00:00", "Z"),
            "event": f"{self.config.estimator_type.upper()}_UPDATE_{sensor_type.upper()}",
            "lifecycle_state": track.lifecycle_state,
            "sensor_type": sensor_type,
            "pos_rss_sigma_km": round(float(metrics["pos_rss_sigma_km"]), 6),
            "vel_rss_sigma_km_s": round(float(metrics["vel_rss_sigma_km_s"]), 8),
        })

    def _apply_miss_lifecycle(self, track: TrackRecord, ts: datetime, event_tag: str = "COAST_MISS") -> None:
        if track.lifecycle_state == "TERMINATED":
            return
        prev_state = track.lifecycle_state
        track.consecutive_misses += 1
        track.recent_hits.append(False)
        if len(track.recent_hits) > self.config.confirm_window_scans:
            track.recent_hits = track.recent_hits[-self.config.confirm_window_scans :]

        last_seen = track.last_obs_utc or track.epoch_utc
        age_since_obs = max(0.0, (ts - last_seen).total_seconds())

        if (
            track.consecutive_misses >= int(self.config.terminate_after_misses)
            or (track.lifecycle_state == "TENTATIVE" and track.consecutive_misses >= int(self.config.lost_after_misses))
            or age_since_obs >= float(self.config.terminate_timeout_seconds)
        ):
            track.lifecycle_state = "TERMINATED"
            self._anomaly_monitor.mark_track_terminated(track.track_id)
        elif (
            track.consecutive_misses >= int(self.config.lost_after_misses)
            or age_since_obs >= float(self.config.lost_timeout_seconds)
        ):
            track.lifecycle_state = "LOST"
        elif track.lifecycle_state == "CONFIRMED" and track.consecutive_misses >= int(self.config.coast_after_misses):
            track.lifecycle_state = "COASTING"

        if track.lifecycle_state != prev_state or track.lifecycle_state == "COASTING":
            metrics = cov_6x6_metrics(track.cov_teme)
            track.state_history.append({
                "timestamp_utc": ts.isoformat().replace("+00:00", "Z"),
                "event": event_tag if track.lifecycle_state == prev_state else f"STATE_{track.lifecycle_state}",
                "lifecycle_state": track.lifecycle_state,
                "sensor_type": None,
                "pos_rss_sigma_km": round(float(metrics["pos_rss_sigma_km"]), 6),
                "vel_rss_sigma_km_s": round(float(metrics["vel_rss_sigma_km_s"]), 8),
            })

    def _initiate_tentative_track(self, obs: Mapping[str, Any]) -> TrackRecord | None:
        if not self.config.allow_tentative_initiation:
            return None
        tentative_count = sum(1 for t in self._tracks.values() if t.lifecycle_state == "TENTATIVE")
        if tentative_count >= int(self.config.max_tentative_tracks):
            return None
        try:
            x0, p0, init_mode = _try_initiate_state_from_observation(
                obs, nominal_range_km=self.config.nominal_leo_range_km
            )
        except ValueError:
            return None

        self._track_seq += 1
        tid = f"TRK-{self._track_seq:04d}"
        ts = obs["timestamp_dt"]
        stype = str(obs["sensor_type"])
        metrics = cov_6x6_metrics(p0)
        rec = TrackRecord(
            track_id=tid,
            lifecycle_state="TENTATIVE",
            state_teme=x0,
            cov_teme=p0,
            epoch_utc=ts,
            catalog_object_id=None,  # Never invent NORAD identity for uncorrelated tracks
            norad_id=None,
            object_name="UNCORRELATED_OBJECT",
            provenance="PREDICTED",
            initiation_source=init_mode,
            estimator_type=self.config.estimator_type,
            first_obs_utc=ts,
            last_obs_utc=ts,
            accepted_count=1,
            recent_hits=[True],
            sensor_history=[stype],
            association_history=[{
                "timestamp_utc": ts.isoformat().replace("+00:00", "Z"),
                "observation_id": obs.get("observation_id"),
                "sensor_id": obs.get("sensor_id"),
                "sensor_type": stype,
                "nis": 0.0,
                "normalized_nis": 0.0,
                "dof": int(obs.get("measurement_dim") or 0),
                "lifecycle_before": None,
                "lifecycle_after": "TENTATIVE",
                "probability": None,
            }],
            state_history=[{
                "timestamp_utc": ts.isoformat().replace("+00:00", "Z"),
                "event": f"INITIATED_{init_mode}",
                "lifecycle_state": "TENTATIVE",
                "sensor_type": stype,
                "pos_rss_sigma_km": round(float(metrics["pos_rss_sigma_km"]), 6),
                "vel_rss_sigma_km_s": round(float(metrics["vel_rss_sigma_km_s"]), 8),
            }],
        )
        self._tracks[tid] = rec
        return rec

    def _apply_estimator_update(
        self,
        track: TrackRecord,
        obs: Mapping[str, Any],
        eval_bundle: Mapping[str, Any],
        *,
        innovation_scale: float = 1.0,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Run Joseph EKF or UKF measurement correction for one associated track."""
        if self.config.estimator_type == "ukf":
            scaled_eval = (
                {**eval_bundle, "innovation": float(innovation_scale) * np.asarray(eval_bundle["innovation"], dtype=np.float64)}
                if abs(float(innovation_scale) - 1.0) > 1e-12
                else eval_bundle
            )
            upd = ukf_update(
                track.state_teme,
                track.cov_teme,
                scaled_eval,
                ukf_config=self.config.ukf_config,
            )
            if upd.get("repairs"):
                self._ukf_repairs.append({
                    "track_id": track.track_id,
                    "stage": "update",
                    "timestamp_utc": obs.get("timestamp_utc"),
                    "observation_id": obs.get("observation_id"),
                    "repairs": list(upd["repairs"]),
                })
            self._ukf_predict_bundles.pop(track.track_id, None)
            return upd["x_post"], upd["p_post"]

        if track.lifecycle_state == "TENTATIVE" and abs(float(innovation_scale) - 1.0) <= 1e-12:
            x_post, p_post, _ = _iterated_joseph_ekf_update(
                track.state_teme,
                track.cov_teme,
                obs,
                eval_bundle,
            )
            return x_post, p_post

        nu = float(innovation_scale) * np.asarray(eval_bundle["innovation"], dtype=np.float64)
        x_post, p_post, _ = _joseph_ekf_update(
            track.state_teme,
            track.cov_teme,
            eval_bundle["h_jac"],
            nu,
            eval_bundle["s_mat"],
            eval_bundle["r_cov"],
        )
        return x_post, p_post

    def process_observations(
        self,
        observations: list[dict[str, Any]],
        t_start_utc: datetime,
        t_end_utc: datetime,
    ) -> dict[str, Any]:
        """Process observations strictly chronologically using the configured strategy and estimator (EKF or UKF)."""
        t_start = t_start_utc.astimezone(timezone.utc)
        t_end = t_end_utc.astimezone(timezone.utc)
        min_causal_time = max(t_start, self._current_time) if self._current_time is not None else t_start

        ordered, rejected_val = validate_and_sort_observations(
            observations=observations,
            t_anchor_utc=min_causal_time,
            t_end_utc=t_end,
            default_configs=self.default_configs,
            allow_out_of_order_sorting=True,
        )
        for rej in rejected_val:
            self._rejected_observations.append(rej)

        # Deduplicate strictly across batches
        unique_obs: list[dict[str, Any]] = []
        for obs in ordered:
            oid = str(obs["observation_id"])
            sig = _observation_signature(obs)
            if oid in self._seen_obs_ids or sig in self._seen_signatures:
                self._rejected_observations.append({
                    "observation_id": oid,
                    "sensor_id": obs.get("sensor_id"),
                    "timestamp_utc": obs.get("timestamp_utc"),
                    "reason": "DUPLICATE_OBSERVATION",
                })
                continue
            self._seen_obs_ids.add(oid)
            self._seen_signatures.add(sig)
            unique_obs.append(obs)

        # Group into narrow scan epochs for global assignment or sequential single-obs updates
        scans: list[list[dict[str, Any]]] = []
        tol = float(self.config.batch_window_seconds)
        for obs in unique_obs:
            if not scans or (obs["timestamp_dt"] - scans[-1][0]["timestamp_dt"]).total_seconds() > tol:
                scans.append([obs])
            else:
                scans[-1].append(obs)

        for scan_obs in scans:
            scan_ts = max(o["timestamp_dt"] for o in scan_obs)
            initial_active_ids = self._active_track_ids()
            for tid in initial_active_ids:
                tr = self._tracks[tid]
                xp, pp = self._propagate_track_to(tr, scan_ts)
                self._commit_track_propagation(tr, scan_ts, xp, pp)

            self._current_time = scan_ts
            epoch_updated_track_ids: set[str] = set()

            # Group scan observations by individual sensor so distinct sensors at identical UTC execute sequentially
            by_sensor: dict[tuple[int, str], list[dict[str, Any]]] = {}
            for o in scan_obs:
                key = (SENSOR_PRIORITY.get(str(o["sensor_type"]), 99), str(o["sensor_id"]))
                by_sensor.setdefault(key, []).append(o)

            for (_, _sensor_id), sensor_obs in sorted(by_sensor.items(), key=lambda kv: kv[0]):
                sensor_updated_track_ids: set[str] = set()
                predicted_tracks = {
                    tid: (self._tracks[tid].state_teme.copy(), self._tracks[tid].cov_teme.copy())
                    for tid in self._active_track_ids()
                }

                evaluator_fn = None
                if self.config.estimator_type == "ukf":
                    def evaluator_fn(
                        tid: str,
                        x_pred: np.ndarray,
                        p_pred: np.ndarray,
                        obs_rec: Mapping[str, Any],
                    ) -> dict[str, Any]:
                        return ukf_evaluate_measurement(
                            x_pred,
                            p_pred,
                            obs_rec,
                            default_configs=self.default_configs,
                            ukf_config=self.config.ukf_config,
                            gate_alpha=self.config.gate_alpha,
                            predict_bundle=self._ukf_predict_bundles.get(tid),
                        )

                if self.config.strategy == "global_hungarian":
                    batch_res = associate_global_batch(
                        observations=sensor_obs,
                        candidate_tracks=predicted_tracks,
                        default_configs=self.default_configs,
                        gate_alpha=self.config.gate_alpha,
                        detection_probability=self.config.detection_probability,
                        unassigned_cost=self.config.unassigned_initiation_cost,
                        evaluator_fn=evaluator_fn,
                    )
                    obs_outcomes = list(zip(sensor_obs, batch_res["per_observation"]))
                elif self.config.strategy == "probabilistic_pda":
                    obs_outcomes = [
                        (
                            obs,
                            associate_probabilistic_pda(
                                obs_record=obs,
                                candidate_tracks=predicted_tracks,
                                default_configs=self.default_configs,
                                gate_alpha=self.config.gate_alpha,
                                detection_probability=self.config.detection_probability,
                                clutter_density=self.config.clutter_density,
                                dominance_threshold=self.config.pda_dominance_threshold,
                                min_margin=self.config.pda_min_margin,
                                evaluator_fn=evaluator_fn,
                            ),
                        )
                        for obs in sensor_obs
                    ]
                else:
                    obs_outcomes = [
                        (
                            obs,
                            associate_nearest_neighbor(
                                obs_record=obs,
                                candidate_tracks=predicted_tracks,
                                default_configs=self.default_configs,
                                gate_alpha=self.config.gate_alpha,
                                ambiguity_nll_margin=self.config.ambiguity_nll_margin,
                                reject_ambiguous=(self.config.ambiguity_policy == "hold_update"),
                                evaluator_fn=evaluator_fn,
                            ),
                        )
                        for obs in sensor_obs
                    ]

                for obs, outcome in obs_outcomes:
                    assigned_tid = outcome.get("assigned_track_id")
                    evals = outcome.get("_evals_by_track", {})
                    is_ambig = bool(outcome.get("ambiguous", False))
                    rej_reason = outcome.get("rejection_reason")
                    updated = False
                    initiated_tid: str | None = None

                    if (
                        self.config.strategy == "probabilistic_pda"
                        and outcome.get("association_mode") == "PROBABILISTIC"
                        and self.config.ambiguity_policy == "probabilistic_soft"
                    ):
                        probs = outcome.get("track_probabilities") or {}
                        best_prob_tid = max(probs.keys(), key=lambda k: (probs[k], k)) if probs else None
                        for tid, beta in sorted(probs.items(), key=lambda kv: (-kv[1], kv[0])):
                            if beta >= 0.25 and tid in evals and tid not in sensor_updated_track_ids:
                                ev_t = evals[tid]
                                tr = self._tracks[tid]
                                try:
                                    x_post, p_post = self._apply_estimator_update(
                                        tr,
                                        obs,
                                        ev_t,
                                        innovation_scale=float(beta),
                                    )
                                except UKFNumericalError as exc:
                                    self._ukf_repairs.append({
                                        "track_id": tid,
                                        "stage": "pda_update_failed",
                                        "timestamp_utc": obs.get("timestamp_utc"),
                                        "observation_id": obs.get("observation_id"),
                                        "error": str(exc),
                                    })
                                    rej_reason = f"UKF_NUMERICAL_ERROR: {exc}"
                                    continue
                                x_prev = tr.state_teme.copy()
                                prev_lc = tr.lifecycle_state
                                tr.state_teme = x_post
                                tr.cov_teme = p_post
                                self._apply_hit_lifecycle(
                                    tr,
                                    obs["sensor_type"],
                                    obs["timestamp_dt"],
                                    {
                                        **ev_t,
                                        "observation_id": obs["observation_id"],
                                        "sensor_id": obs["sensor_id"],
                                        "probability": round(float(beta), 6),
                                    },
                                )
                                if self.config.enable_anomaly_detection and tid == best_prob_tid:
                                    try:
                                        self._anomaly_monitor.process_observation_evidence(
                                            track_id=tid,
                                            timestamp_utc=obs["timestamp_utc"],
                                            sensor_id=str(obs["sensor_id"]),
                                            sensor_type=str(obs["sensor_type"]),
                                            estimator_type=self.config.estimator_type,
                                            residual=ev_t["innovation"],
                                            innovation_covariance=ev_t["s_mat"],
                                            observation_id=obs.get("observation_id"),
                                            angle_indices=tuple(obs.get("angle_indices") or ()),
                                            residual_provenance="PREDICTED",
                                            track_lifecycle_state=tr.lifecycle_state,
                                            accepted_update=True,
                                            association_ambiguous=is_ambig,
                                            outage_recovered=(prev_lc in ("COASTING", "LOST")),
                                            pos_state_delta_km=float(np.linalg.norm(x_post[:3] - x_prev[:3])),
                                            vel_state_delta_km_s=float(np.linalg.norm(x_post[3:] - x_prev[3:])),
                                        )
                                    except ValueError:
                                        pass
                                sensor_updated_track_ids.add(tid)
                                updated = True
                                if tid == best_prob_tid:
                                    assigned_tid = tid
                    elif assigned_tid is not None:
                        if is_ambig and self.config.ambiguity_policy == "hold_update" and self.config.strategy != "global_hungarian":
                            rej_reason = "AMBIGUOUS_HOLD_NO_UPDATE"
                            assigned_tid = None
                        elif assigned_tid in sensor_updated_track_ids:
                            rej_reason = "TRACK_ALREADY_UPDATED_IN_SENSOR_SCAN"
                            assigned_tid = None
                        elif assigned_tid in evals:
                            ev_t = evals[assigned_tid]
                            tr = self._tracks[assigned_tid]
                            try:
                                x_post, p_post = self._apply_estimator_update(
                                    tr,
                                    obs,
                                    ev_t,
                                    innovation_scale=1.0,
                                )
                            except UKFNumericalError as exc:
                                self._ukf_repairs.append({
                                    "track_id": assigned_tid,
                                    "stage": "update_failed",
                                    "timestamp_utc": obs.get("timestamp_utc"),
                                    "observation_id": obs.get("observation_id"),
                                    "error": str(exc),
                                })
                                tr.rejected_count += 1
                                rej_reason = f"UKF_NUMERICAL_ERROR: {exc}"
                                assigned_tid = None
                            else:
                                x_prev = tr.state_teme.copy()
                                prev_lc = tr.lifecycle_state
                                tr.state_teme = x_post
                                tr.cov_teme = p_post
                                self._apply_hit_lifecycle(
                                    tr,
                                    obs["sensor_type"],
                                    obs["timestamp_dt"],
                                    {
                                        **ev_t,
                                        "observation_id": obs["observation_id"],
                                        "sensor_id": obs["sensor_id"],
                                        "probability": (outcome.get("track_probabilities") or {}).get(assigned_tid),
                                    },
                                )
                                if self.config.enable_anomaly_detection:
                                    try:
                                        self._anomaly_monitor.process_observation_evidence(
                                            track_id=assigned_tid,
                                            timestamp_utc=obs["timestamp_utc"],
                                            sensor_id=str(obs["sensor_id"]),
                                            sensor_type=str(obs["sensor_type"]),
                                            estimator_type=self.config.estimator_type,
                                            residual=ev_t["innovation"],
                                            innovation_covariance=ev_t["s_mat"],
                                            observation_id=obs.get("observation_id"),
                                            angle_indices=tuple(obs.get("angle_indices") or ()),
                                            residual_provenance="PREDICTED",
                                            track_lifecycle_state=tr.lifecycle_state,
                                            accepted_update=True,
                                            association_ambiguous=is_ambig,
                                            outage_recovered=(prev_lc in ("COASTING", "LOST")),
                                            pos_state_delta_km=float(np.linalg.norm(x_post[:3] - x_prev[:3])),
                                            vel_state_delta_km_s=float(np.linalg.norm(x_post[3:] - x_prev[3:])),
                                        )
                                    except ValueError:
                                        pass
                                sensor_updated_track_ids.add(assigned_tid)
                                updated = True

                    if not updated and assigned_tid is None:
                        if self.config.enable_anomaly_detection and rej_reason == "OUTSIDE_STATISTICAL_GATE":
                            cands = outcome.get("candidates_ranked") or []
                            if cands:
                                top_c = cands[0]
                                top_tid = top_c.get("track_id")
                                top_nnis = top_c.get("normalized_nis")
                                if (
                                    top_tid in evals
                                    and top_tid in self._tracks
                                    and self._tracks[top_tid].lifecycle_state in ("CONFIRMED", "COASTING", "LOST")
                                    and top_nnis is not None
                                    and 2.0 <= float(top_nnis) <= 600.0
                                ):
                                    ev_out = evals[top_tid]
                                    try:
                                        self._anomaly_monitor.process_observation_evidence(
                                            track_id=top_tid,
                                            timestamp_utc=obs["timestamp_utc"],
                                            sensor_id=str(obs["sensor_id"]),
                                            sensor_type=str(obs["sensor_type"]),
                                            estimator_type=self.config.estimator_type,
                                            residual=ev_out["innovation"],
                                            innovation_covariance=ev_out["s_mat"],
                                            observation_id=obs.get("observation_id"),
                                            angle_indices=tuple(obs.get("angle_indices") or ()),
                                            residual_provenance="PREDICTED",
                                            track_lifecycle_state=self._tracks[top_tid].lifecycle_state,
                                            accepted_update=False,
                                            association_ambiguous=is_ambig,
                                        )
                                    except ValueError:
                                        pass
                        if rej_reason in ("OUTSIDE_STATISTICAL_GATE", "NO_ACTIVE_TRACKS", "GLOBAL_ASSIGNMENT_UNASSIGNED"):
                            init_tr = self._initiate_tentative_track(obs)
                            if init_tr is not None:
                                initiated_tid = init_tr.track_id
                                assigned_tid = initiated_tid
                                sensor_updated_track_ids.add(initiated_tid)
                                rej_reason = "INITIATED_TENTATIVE_TRACK"
                        for tid in outcome.get("in_gate_tracks", []):
                            self._tracks[tid].rejected_count += 1

                    top_cand = outcome["candidates_ranked"][0] if outcome.get("candidates_ranked") else None
                    sel_eval = evals.get(assigned_tid) if assigned_tid and assigned_tid in evals else None

                    self._observation_log.append({
                        "observation_id": obs["observation_id"],
                        "sensor_id": obs["sensor_id"],
                        "sensor_type": obs["sensor_type"],
                        "timestamp_utc": obs["timestamp_utc"],
                        "frame": obs["frame"],
                        "units": list(obs["units"]),
                        "measurement_dim": int(obs["measurement_dim"]),
                        "z_meas": [round(float(v), 6) for v in obs["z_meas"]],
                        "available": True,
                        "availability_reason": "OK",
                        "provenance": obs["provenance"],
                        "associated_track_id": assigned_tid,
                        "initiated_track_id": initiated_tid,
                        "ekf_updated": updated,
                        "nis": round(float(sel_eval["nis"]), 6) if sel_eval else (round(float(top_cand["nis"]), 6) if top_cand and math.isfinite(top_cand["nis"]) else None),
                        "normalized_nis": round(float(sel_eval["normalized_nis"]), 6) if sel_eval else (round(float(top_cand["normalized_nis"]), 6) if top_cand and math.isfinite(top_cand["normalized_nis"]) else None),
                    })

                    clean_candidates = [
                        {
                            "track_id": r["track_id"],
                            "accepted": bool(r["accepted"]),
                            "nis": round(float(r["nis"]), 6) if math.isfinite(r["nis"]) else None,
                            "normalized_nis": round(float(r["normalized_nis"]), 6) if math.isfinite(r["normalized_nis"]) else None,
                            "dof": int(r["dof"]),
                            "chi2_threshold": round(float(r["chi2_threshold"]), 6) if r["chi2_threshold"] is not None else None,
                            "negative_log_likelihood": round(float(r["negative_log_likelihood"]), 6) if math.isfinite(r["negative_log_likelihood"]) else None,
                            "association_probability": round(float(r["association_probability"]), 6) if "association_probability" in r else None,
                        }
                        for r in outcome.get("candidates_ranked", [])
                    ]
                    self._association_log.append({
                        "observation_id": obs["observation_id"],
                        "sensor_id": obs["sensor_id"],
                        "sensor_type": obs["sensor_type"],
                        "timestamp_utc": obs["timestamp_utc"],
                        "strategy": outcome.get("strategy"),
                        "association_mode": outcome.get("association_mode") or ("HARD_ASSIGNED" if updated else ("INITIATED" if initiated_tid else "UNASSOCIATED")),
                        "assigned_track_id": assigned_tid,
                        "ekf_updated": updated,
                        "ambiguous": is_ambig,
                        "rejection_reason": rej_reason,
                        "candidates_ranked": clean_candidates,
                    })

                epoch_updated_track_ids.update(sensor_updated_track_ids)

            # Apply missed-detection coast/loss ONLY once per epoch sweep when observable or past lost timeout
            scan_stations = []
            seen_st_names: set[str] = set()
            for o in scan_obs:
                st = getattr(o.get("config"), "station", None)
                if st is not None and st.name not in seen_st_names:
                    seen_st_names.add(st.name)
                    scan_stations.append(st)

            for tid in initial_active_ids:
                if tid in epoch_updated_track_ids:
                    continue
                tr = self._tracks[tid]
                is_visible_to_scan = False
                for st in scan_stations:
                    try:
                        if compute_pointing_geometry(tr.state_teme[:3], st, scan_ts)["visible"]:
                            is_visible_to_scan = True
                            break
                    except ValueError:
                        continue
                past_lost_timeout = (
                    tr.last_obs_utc is not None
                    and (scan_ts - tr.last_obs_utc).total_seconds() >= float(self.config.lost_timeout_seconds)
                )
                if is_visible_to_scan or tr.lifecycle_state == "TENTATIVE" or past_lost_timeout:
                    self._apply_miss_lifecycle(tr, scan_ts)

        return self.get_tracks_summary()

    def get_tracks_summary(self) -> dict[str, Any]:
        tracks = [self._tracks[tid].to_summary_dict() for tid in sorted(self._tracks.keys())]
        counts = {state.lower(): 0 for state in TRACK_STATES}
        for tr in tracks:
            counts[tr["lifecycle_state"].lower()] += 1
        counts["active"] = sum(counts[s.lower()] for s in ACTIVE_TRACK_STATES)
        counts["total"] = len(tracks)
        return {
            "provenance": "PREDICTED",
            "simulation_label": SIMULATED_LABEL,
            "operational_observations": False,
            "estimator_type": self.config.estimator_type,
            "strategy": self.config.strategy,
            "ambiguity_policy": self.config.ambiguity_policy,
            "gate_alpha": float(self.config.gate_alpha),
            "ukf_repairs": list(self._ukf_repairs),
            "counts": counts,
            "tracks": tracks,
        }

    def get_track_detail(self, track_id: str) -> dict[str, Any] | None:
        tr = self._tracks.get(track_id)
        return tr.to_detail_dict() if tr is not None else None

    def get_observation_history(self) -> dict[str, Any]:
        return {
            "simulation_label": SIMULATED_LABEL,
            "operational_observations": False,
            "provenance": SIMULATED_LABEL,
            "accepted_or_logged_count": len(self._observation_log),
            "rejected_count": len(self._rejected_observations),
            "observations": list(self._observation_log),
            "rejected_observations": list(self._rejected_observations),
        }

    def get_association_history(self) -> dict[str, Any]:
        accepted_updates = sum(1 for a in self._association_log if a["ekf_updated"])
        ambiguous_count = sum(1 for a in self._association_log if a["ambiguous"])
        rejected_count = sum(1 for a in self._association_log if not a["ekf_updated"] and a["assigned_track_id"] is None)
        return {
            "simulation_label": SIMULATED_LABEL,
            "strategy": self.config.strategy,
            "total_evaluated": len(self._association_log),
            "accepted_updates": accepted_updates,
            "ambiguous_count": ambiguous_count,
            "rejected_count": rejected_count,
            "associations": list(self._association_log),
        }

    def get_anomalies_overview(self) -> dict[str, Any]:
        ov = self._anomaly_monitor.get_overview()
        for row in ov["tracks"]:
            tr = self._tracks.get(row["track_id"])
            if tr is not None:
                row["norad_id"] = tr.norad_id
                row["object_name"] = tr.object_name
                row["lifecycle_state"] = tr.lifecycle_state
        for cand in ov["active_candidates"]:
            tr = self._tracks.get(cand["track_id"])
            if tr is not None:
                cand["norad_id"] = tr.norad_id
                cand["object_name"] = tr.object_name
                cand["lifecycle_state"] = tr.lifecycle_state
        ov["estimator_type"] = self.config.estimator_type
        return ov

    def get_track_anomalies(self, track_id: str) -> dict[str, Any] | None:
        detail = self._anomaly_monitor.get_track_history(track_id)
        if detail is None:
            return None
        tr = self._tracks.get(track_id)
        if tr is not None:
            detail["norad_id"] = tr.norad_id
            detail["object_name"] = tr.object_name
            detail["lifecycle_state"] = tr.lifecycle_state
        return detail
