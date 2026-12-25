"""Unified Sensor Observation Interface & Dispatcher (LiDAR + Optical + Radar).

Preserves the validated Stage 2B LiDAR measurement model untouched while adapting
LiDAR, Optical, and Radar into one canonical observation and Jacobian contract
for multi-sensor association and sequential Joseph EKF fusion.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Sequence, Union

import numpy as np

from backend.retasking.frames import compute_pointing_geometry
from backend.retasking.lidar import (
    SimulatedLidarConfig,
    generate_simulated_lidar_observations,
    predict_lidar_measurement_and_jacobian,
)
from backend.retasking.optical import (
    SimulatedOpticalConfig,
    generate_simulated_optical_observations,
    predict_optical_measurement_and_jacobian,
)
from backend.retasking.radar import (
    SimulatedRadarConfig,
    generate_simulated_radar_observations,
    predict_radar_measurement_and_jacobian,
)

SIMULATED_LABEL = "SIMULATED"
SensorConfig = Union[SimulatedLidarConfig, SimulatedOpticalConfig, SimulatedRadarConfig]

SENSOR_PRIORITY = {
    "optical": 0,
    "radar": 1,
    "lidar": 2,
}


def sensor_type_of(config: SensorConfig) -> str:
    """Return canonical lowercase sensor type tag for a supported sensor configuration."""
    if isinstance(config, SimulatedLidarConfig):
        return "lidar"
    if isinstance(config, SimulatedOpticalConfig):
        return "optical"
    if isinstance(config, SimulatedRadarConfig):
        return "radar"
    raise TypeError(f"Unsupported sensor configuration type: {type(config).__name__}")


def sensor_metadata(config: SensorConfig) -> dict[str, Any]:
    """Return canonical frame, unit, dimension, and provenance metadata for a sensor config."""
    if isinstance(config, SimulatedLidarConfig):
        if config.measurement_mode == "range_only":
            units = ["km"]
            angle_indices: tuple[int, ...] = ()
        else:
            units = ["km", "rad", "rad"]
            angle_indices = (1,)
        return {
            "sensor_id": f"{config.station.name}_LIDAR_SIM",
            "sensor_type": "lidar",
            "simulation_label": SIMULATED_LABEL,
            "operational_observations": False,
            "station": config.station.name,
            "measurement_mode": config.measurement_mode,
            "frame": "TWOWAY_LIGHTTIME_SEZ" if config.light_time_mode == "two_way" else "TOPOCENTRIC_SEZ",
            "units": units,
            "angle_indices": angle_indices,
            "measurement_dim": config.measurement_dim,
            "noise_assumption_label": config.noise_assumption_label,
        }
    if isinstance(config, SimulatedOpticalConfig):
        return {
            "sensor_id": config.sensor_id,
            "sensor_type": "optical",
            "simulation_label": SIMULATED_LABEL,
            "operational_observations": False,
            "station": config.station.name,
            "measurement_mode": config.measurement_mode,
            "frame": config.frame,
            "units": list(config.units),
            "angle_indices": config.angle_indices,
            "measurement_dim": config.measurement_dim,
            "noise_assumption_label": config.noise_assumption_label,
        }
    if isinstance(config, SimulatedRadarConfig):
        return {
            "sensor_id": config.sensor_id,
            "sensor_type": "radar",
            "simulation_label": SIMULATED_LABEL,
            "operational_observations": False,
            "station": config.station.name,
            "measurement_mode": config.measurement_mode,
            "frame": config.frame,
            "units": list(config.units),
            "angle_indices": config.angle_indices,
            "measurement_dim": config.measurement_dim,
            "noise_assumption_label": config.noise_assumption_label,
        }
    raise TypeError(f"Unsupported sensor configuration type: {type(config).__name__}")


def predict_sensor_measurement_and_jacobian(
    state_teme_6d: np.ndarray | list[float],
    timestamp_utc: datetime,
    config: SensorConfig,
) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    """Unified h(x, t) and 6D TEME Jacobian H(x, t) dispatcher for LiDAR, Optical, and Radar."""
    if isinstance(config, SimulatedLidarConfig):
        h_vec, h_jac, meta = predict_lidar_measurement_and_jacobian(state_teme_6d, timestamp_utc, config)
        meta_out = {
            **meta,
            "sensor_id": f"{config.station.name}_LIDAR_SIM",
            "sensor_type": "lidar",
            "available": bool(meta.get("visible", False)),
            "availability_reason": "OK" if meta.get("visible", False) else "BELOW_ELEVATION_MASK",
        }
        return h_vec, h_jac, meta_out
    if isinstance(config, SimulatedOpticalConfig):
        return predict_optical_measurement_and_jacobian(state_teme_6d, timestamp_utc, config)
    if isinstance(config, SimulatedRadarConfig):
        return predict_radar_measurement_and_jacobian(state_teme_6d, timestamp_utc, config)
    raise TypeError(f"Unsupported sensor configuration type: {type(config).__name__}")


def wrap_lidar_observation_record(
    raw_obs: dict[str, Any],
    config: SimulatedLidarConfig,
) -> dict[str, Any]:
    """Normalize a legacy Stage 2B LiDAR observation record into the canonical sensor record schema."""
    meta_cfg = sensor_metadata(config)
    ts_dt = raw_obs.get("timestamp_dt")
    if ts_dt is None and raw_obs.get("timestamp_utc"):
        ts_dt = datetime.fromisoformat(str(raw_obs["timestamp_utc"]).replace("Z", "+00:00"))
    if ts_dt is not None:
        ts_dt = ts_dt.astimezone(timezone.utc)
    ts_iso = raw_obs.get("timestamp_utc") or (ts_dt.isoformat().replace("+00:00", "Z") if ts_dt else None)

    return {
        "sensor_id": meta_cfg["sensor_id"],
        "sensor_type": "lidar",
        "simulation_label": SIMULATED_LABEL,
        "operational_observations": False,
        "step": raw_obs.get("step"),
        "timestamp_utc": ts_iso,
        "timestamp_dt": ts_dt,
        "frame": meta_cfg["frame"],
        "units": list(meta_cfg["units"]),
        "angle_indices": meta_cfg["angle_indices"],
        "measurement_dim": meta_cfg["measurement_dim"],
        "available": True,
        "availability_reason": "OK",
        "z_meas": np.asarray(raw_obs["z_meas"], dtype=np.float64),
        "z_clean": np.asarray(raw_obs["z_clean"], dtype=np.float64) if "z_clean" in raw_obs else None,
        "r_cov": config.measurement_covariance(),
        "geometry": {
            "azimuth_deg": raw_obs.get("azimuth_deg"),
            "elevation_deg": raw_obs.get("elevation_deg"),
            "pointing_range_km": raw_obs.get("pointing_range_km"),
            "light_time_diff_vs_inst_m": raw_obs.get("light_time_diff_vs_inst_m"),
            "visible": True,
            "available": True,
        },
        "config": config,
    }


def _summarize_lidar_unavailable_reasons(
    timestamps_utc: list[datetime],
    truth_states_teme: np.ndarray,
    config: SimulatedLidarConfig,
    raw_observations: list[dict[str, Any]],
    max_observations: int | None,
) -> dict[str, int]:
    """Count LiDAR unavailable epochs deterministically without modifying lidar.py behavior."""
    if not timestamps_utc:
        return {}
    available_steps = {int(obs["step"]) for obs in raw_observations if obs.get("step") is not None}
    if max_observations is not None and len(raw_observations) >= int(max_observations) and raw_observations:
        last_step = raw_observations[-1].get("step")
        eval_limit = min(len(timestamps_utc), int(last_step) + 1) if last_step is not None else len(timestamps_utc)
    else:
        eval_limit = len(timestamps_utc)

    reasons: dict[str, int] = {}
    for k in range(eval_limit):
        if k in available_steps:
            continue
        ts_utc = timestamps_utc[k].astimezone(timezone.utc)
        x_true = np.asarray(truth_states_teme[k], dtype=np.float64)
        if x_true.shape != (6,) or not np.all(np.isfinite(x_true)):
            reasons["INVALID_STATE"] = reasons.get("INVALID_STATE", 0) + 1
            continue
        try:
            geom = compute_pointing_geometry(x_true[:3], config.station, ts_utc)
        except ValueError:
            reasons["GEOMETRY_SINGULARITY"] = reasons.get("GEOMETRY_SINGULARITY", 0) + 1
            continue
        reason = "BELOW_ELEVATION_MASK" if not geom.get("visible", False) else "GEOMETRY_SINGULARITY"
        reasons[reason] = reasons.get(reason, 0) + 1
    return reasons


def generate_simulated_sensor_observations(
    timestamps_utc: list[datetime],
    truth_states_teme: np.ndarray,
    config: SensorConfig,
    seed: int = 42,
    include_noise: bool = True,
    max_observations: int | None = None,
) -> dict[str, Any]:
    """Generate canonical simulated observation bundle for LiDAR, Optical, or Radar."""
    if isinstance(config, SimulatedLidarConfig):
        raw_bundle = generate_simulated_lidar_observations(
            timestamps_utc=timestamps_utc,
            truth_states_teme=truth_states_teme,
            config=config,
            seed=seed,
            include_noise=include_noise,
            max_observations=max_observations,
        )
        canonical_obs = [wrap_lidar_observation_record(o, config) for o in raw_bundle["observations"]]
        unavailable_reasons = _summarize_lidar_unavailable_reasons(
            timestamps_utc=timestamps_utc,
            truth_states_teme=truth_states_teme,
            config=config,
            raw_observations=raw_bundle["observations"],
            max_observations=max_observations,
        )
        meta_cfg = sensor_metadata(config)
        return {
            **raw_bundle,
            "sensor_id": meta_cfg["sensor_id"],
            "sensor_type": "lidar",
            "frame": meta_cfg["frame"],
            "units": meta_cfg["units"],
            "unavailable_reasons": unavailable_reasons,
            "observations": canonical_obs,
        }
    if isinstance(config, SimulatedOpticalConfig):
        return generate_simulated_optical_observations(
            timestamps_utc=timestamps_utc,
            truth_states_teme=truth_states_teme,
            config=config,
            seed=seed,
            include_noise=include_noise,
            max_observations=max_observations,
        )
    if isinstance(config, SimulatedRadarConfig):
        return generate_simulated_radar_observations(
            timestamps_utc=timestamps_utc,
            truth_states_teme=truth_states_teme,
            config=config,
            seed=seed,
            include_noise=include_noise,
            max_observations=max_observations,
        )
    raise TypeError(f"Unsupported sensor configuration type: {type(config).__name__}")


def make_observation_id(obs: dict[str, Any], seq_idx: int = 0) -> str:
    """Create a deterministic unique observation identifier without using hidden truth."""
    existing = obs.get("observation_id")
    if isinstance(existing, str) and existing.strip():
        return existing.strip()
    sid = str(obs.get("sensor_id") or obs.get("sensor_type") or "SNS")
    step = obs.get("step")
    step_tag = f"S{int(step):04d}" if isinstance(step, int) else f"I{int(seq_idx):04d}"
    ts_raw = str(obs.get("timestamp_utc") or "")
    ts_compact = ts_raw.replace("-", "").replace(":", "").replace("+", "").replace(".", "")[:15]
    return f"OBS-{sid}-{step_tag}-{ts_compact or 'NOTS'}-{int(seq_idx):04d}"


def normalize_observation_provenance(obs: dict[str, Any], seq_idx: int = 0) -> dict[str, Any]:
    """Ensure every observation carries explicit observation_id, provenance, and track slot."""
    sim_label = str(obs.get("simulation_label") or SIMULATED_LABEL)
    prov = str(obs.get("provenance") or sim_label)
    return {
        **obs,
        "observation_id": make_observation_id(obs, seq_idx=seq_idx),
        "provenance": prov,
        "simulation_label": sim_label,
        "operational_observations": False,
        "associated_track_id": obs.get("associated_track_id"),
    }


def generate_multisensor_observations(
    timestamps_utc: list[datetime],
    truth_states_teme: np.ndarray,
    configs: Sequence[SensorConfig],
    seed: int = 42,
    include_noise: bool = True,
) -> dict[str, Any]:
    """Generate synchronized, deterministically seeded, chronologically ordered multi-sensor observations."""
    per_sensor: dict[str, dict[str, Any]] = {}
    all_obs: list[dict[str, Any]] = []

    for idx, cfg in enumerate(configs):
        stype = sensor_type_of(cfg)
        # Disjoint deterministic sub-seed per sensor type/index preserves independence across sensor subsets
        sensor_seed = int(seed) + 10000 * (SENSOR_PRIORITY.get(stype, 3) + 1) + idx * 101
        bundle = generate_simulated_sensor_observations(
            timestamps_utc=timestamps_utc,
            truth_states_teme=truth_states_teme,
            config=cfg,
            seed=sensor_seed,
            include_noise=include_noise,
        )
        sid = bundle["sensor_id"]
        per_sensor[sid] = {
            "sensor_id": sid,
            "sensor_type": stype,
            "station": bundle.get("station"),
            "measurement_mode": bundle.get("measurement_mode"),
            "frame": bundle.get("frame"),
            "units": bundle.get("units"),
            "observation_count": bundle["observation_count"],
            "unavailable_reasons": bundle.get("unavailable_reasons", {}),
        }
        all_obs.extend(bundle["observations"])

    all_obs.sort(
        key=lambda o: (
            o["timestamp_dt"],
            SENSOR_PRIORITY.get(str(o.get("sensor_type", "")), 99),
            str(o.get("sensor_id", "")),
        )
    )
    normalized_obs = [normalize_observation_provenance(o, seq_idx=i) for i, o in enumerate(all_obs)]
    return {
        "simulation_label": SIMULATED_LABEL,
        "provenance": SIMULATED_LABEL,
        "operational_observations": False,
        "seed": int(seed),
        "sensor_summaries": per_sensor,
        "total_observations": len(normalized_obs),
        "observations": normalized_obs,
    }
