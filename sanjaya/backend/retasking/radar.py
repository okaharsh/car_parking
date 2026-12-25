"""Simulated Ground Surveillance & Tracking Radar Model for SANJAYA Multi-Sensor EKF.

SCIENTIFIC & PROVENANCE BOUNDARIES:
- Every measurement, SNR estimate, and covariance is explicitly SIMULATED from truth states
  and UTC/GMST frames; never real-world surveillance radar telemetry.
- Models instantaneous topocentric TEME range rho and Doppler range-rate rho_dot:
    rho_vec = r_sat(t) - r_gs(t),  rho = ||rho_vec||,  u = rho_vec / rho
    v_gs(t) = omega_Earth x r_gs(t)
    rho_dot = u . (v_sat(t) - v_gs(t))
  Notice Earth-rotation velocity v_gs in TEME is included identically in both simulated
  measurement generation and EKF measurement prediction / analytical Jacobian H(x, t).
- Modes:
  1. 'range_range_rate': 2D [range_km, range_rate_km_s], units ("km", "km/s").
  2. 'range_rate_angles': 4D [range_km, range_rate_km_s, azimuth_rad, elevation_rad],
     units ("km", "km/s", "rad", "rad").
- All-weather, day/night, Earth-shadow immune; availability gated by horizon elevation mask,
  maximum detection range, and optional R^-4 SNR threshold. Never fabricates data when gated.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import numpy as np

from backend.retasking.frames import (
    ALMATY_STATION,
    GroundStation,
    compute_pointing_geometry,
    ecef_to_sez_matrix,
    station_teme_km,
    station_teme_velocity_km_s,
    teme_to_ecef_matrix,
)

SIMULATED_LABEL = "SIMULATED"


@dataclass(frozen=True)
class SimulatedRadarConfig:
    """Configuration for simulated ground surveillance/tracking radar observations."""

    sensor_id: str = "ALMATY_RADAR_SIM"
    station: GroundStation = ALMATY_STATION
    measurement_mode: str = "range_range_rate"  # "range_range_rate" | "range_rate_angles"
    range_sigma_km: float = 0.025  # 25 m 1-sigma range noise
    range_rate_sigma_km_s: float = 0.0005  # 0.5 m/s 1-sigma range-rate noise
    angle_sigma_deg: float = 0.05  # 1-sigma monopulse tracking angle noise (4D mode)
    max_range_km: float = 3500.0
    reference_range_km: float = 1000.0
    reference_snr_db: float = 22.0
    min_snr_db: float = 3.0
    enforce_snr_limit: bool = True
    scale_noise_with_snr: bool = False
    min_elevation_deg: float | None = None
    noise_assumption_label: str = "SIMULATED_RADAR_RANGE_DOPPLER"

    def __post_init__(self) -> None:
        if not self.sensor_id or not isinstance(self.sensor_id, str):
            raise ValueError("sensor_id must be a non-empty string")
        if self.measurement_mode not in ("range_range_rate", "range_rate_angles"):
            raise ValueError("measurement_mode must be 'range_range_rate' or 'range_rate_angles'")
        if not math.isfinite(float(self.range_sigma_km)) or float(self.range_sigma_km) <= 0.0:
            raise ValueError("range_sigma_km must be finite and positive")
        if not math.isfinite(float(self.range_rate_sigma_km_s)) or float(self.range_rate_sigma_km_s) <= 0.0:
            raise ValueError("range_rate_sigma_km_s must be finite and positive")
        if not math.isfinite(float(self.angle_sigma_deg)) or float(self.angle_sigma_deg) <= 0.0:
            raise ValueError("angle_sigma_deg must be finite and positive")
        if not math.isfinite(float(self.max_range_km)) or float(self.max_range_km) <= 0.0:
            raise ValueError("max_range_km must be finite and positive")
        if self.min_elevation_deg is not None and not (0.0 <= float(self.min_elevation_deg) < 90.0):
            raise ValueError("min_elevation_deg must lie in [0, 90)")

    @property
    def effective_min_elevation_deg(self) -> float:
        return float(self.station.min_elevation_deg if self.min_elevation_deg is None else self.min_elevation_deg)

    @property
    def measurement_dim(self) -> int:
        return 2 if self.measurement_mode == "range_range_rate" else 4

    @property
    def frame(self) -> str:
        return "TOPOCENTRIC_TEME_LOS" if self.measurement_mode == "range_range_rate" else "TOPOCENTRIC_SEZ_DOPPLER"

    @property
    def units(self) -> tuple[str, ...]:
        if self.measurement_mode == "range_range_rate":
            return ("km", "km/s")
        return ("km", "km/s", "rad", "rad")

    @property
    def angle_indices(self) -> tuple[int, ...]:
        return () if self.measurement_mode == "range_range_rate" else (2,)

    def compute_snr_db(self, range_km: float) -> float:
        """Idealized monostatic R^-4 link-budget SNR estimate (dB)."""
        rho = max(1e-3, float(range_km))
        return float(self.reference_snr_db) - 40.0 * math.log10(rho / float(self.reference_range_km))

    def measurement_covariance(self, range_km: float | None = None) -> np.ndarray:
        """Return measurement covariance R (2x2 or 4x4), optionally scaled by SNR."""
        scale = 1.0
        if self.scale_noise_with_snr and range_km is not None:
            snr_db = self.compute_snr_db(range_km)
            snr_diff_db = max(-20.0, min(20.0, float(self.reference_snr_db) - snr_db))
            # Cramer-Rao scaling: sigma proportional to 1/sqrt(SNR_linear) = 10^(snr_diff_db/20)
            scale = max(0.5, min(5.0, 10.0 ** (snr_diff_db / 20.0)))

        sr = float(self.range_sigma_km) * scale
        sv = float(self.range_rate_sigma_km_s) * scale
        if self.measurement_mode == "range_range_rate":
            return np.diag([sr * sr, sv * sv]).astype(np.float64)
        sa = math.radians(float(self.angle_sigma_deg)) * scale
        return np.diag([sr * sr, sv * sv, sa * sa, sa * sa]).astype(np.float64)


def predict_radar_measurement_and_jacobian(
    state_teme_6d: np.ndarray | list[float],
    timestamp_utc: datetime,
    config: SimulatedRadarConfig,
) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    """Evaluate radar measurement h(x, t) and analytical Jacobian H(x, t) (2x6 or 4x6)."""
    x = np.asarray(state_teme_6d, dtype=np.float64)
    if x.shape != (6,):
        raise ValueError("state_teme_6d must have shape (6,)")
    if not np.all(np.isfinite(x)):
        raise ValueError("state_teme_6d must contain finite values")

    ts = timestamp_utc.astimezone(timezone.utc)
    station = config.station

    geom = compute_pointing_geometry(x[:3], station, ts)
    r_gs_teme = station_teme_km(station, ts)
    v_gs_teme = station_teme_velocity_km_s(r_gs_teme)

    rho_vec = x[:3] - r_gs_teme
    rho_dot_vec = x[3:] - v_gs_teme
    rho = float(np.linalg.norm(rho_vec))
    if rho <= 1e-9:
        raise ValueError("Zero range vector between radar station and satellite")

    u_los = rho_vec / rho
    rho_dot = float(u_los @ rho_dot_vec)

    # Analytical range Jacobian: [u^T, 0^T]
    row_range = np.concatenate((u_los, np.zeros(3, dtype=np.float64)))
    # Analytical range-rate Jacobian: [ (rho_dot_vec - rho_dot * u)^T / rho , u^T ]
    d_rdot_dr = (rho_dot_vec - rho_dot * u_los) / rho
    row_rdot = np.concatenate((d_rdot_dr, u_los))

    if config.measurement_mode == "range_range_rate":
        h_vec = np.array([rho, rho_dot], dtype=np.float64)
        h_jac = np.vstack((row_range, row_rdot))
    else:
        rho_sez = np.asarray(geom["rho_sez_km"], dtype=np.float64)
        q_t2s = ecef_to_sez_matrix(station.latitude_deg, station.longitude_deg) @ teme_to_ecef_matrix(ts)
        rho_s, rho_e, rho_z = float(rho_sez[0]), float(rho_sez[1]), float(rho_sez[2])
        rho_se2 = rho_s * rho_s + rho_e * rho_e
        rho_se = math.sqrt(max(rho_se2, 1e-12))
        if rho_se < 1e-6:
            raise ValueError("Zenith gimbal singularity: horizontal SE range < 1e-6 km")

        d_az_dsez = np.array([rho_e / rho_se2, -rho_s / rho_se2, 0.0], dtype=np.float64)
        d_el_dsez = np.array(
            [
                -rho_s * rho_z / (rho * rho * rho_se),
                -rho_e * rho_z / (rho * rho * rho_se),
                rho_se / (rho * rho),
            ],
            dtype=np.float64,
        )
        row_az = np.concatenate((d_az_dsez @ q_t2s, np.zeros(3, dtype=np.float64)))
        row_el = np.concatenate((d_el_dsez @ q_t2s, np.zeros(3, dtype=np.float64)))
        h_vec = np.array([rho, rho_dot, float(geom["azimuth_rad"]), float(geom["elevation_rad"])], dtype=np.float64)
        h_jac = np.vstack((row_range, row_rdot, row_az, row_el))

    el_deg = float(geom["elevation_deg"])
    snr_db = config.compute_snr_db(rho)
    above_mask = bool(el_deg >= config.effective_min_elevation_deg)
    in_range = bool(rho <= float(config.max_range_km))
    snr_ok = bool(snr_db >= float(config.min_snr_db)) or not config.enforce_snr_limit
    available = bool(above_mask and in_range and snr_ok)

    if not above_mask:
        reason = "BELOW_ELEVATION_MASK"
    elif not in_range:
        reason = "BEYOND_MAX_RANGE"
    elif not snr_ok:
        reason = "SNR_BELOW_THRESHOLD"
    else:
        reason = "OK"

    meta = {
        "sensor_id": config.sensor_id,
        "sensor_type": "radar",
        "pointing_range_km": rho,
        "range_rate_km_s": rho_dot,
        "azimuth_deg": float(geom["azimuth_deg"]),
        "elevation_deg": el_deg,
        "snr_db": snr_db,
        "visible": above_mask,
        "available": available,
        "availability_reason": reason,
    }
    return h_vec, h_jac, meta


def generate_simulated_radar_observations(
    timestamps_utc: list[datetime],
    truth_states_teme: np.ndarray,
    config: SimulatedRadarConfig = SimulatedRadarConfig(),
    seed: int = 42,
    include_noise: bool = True,
    max_observations: int | None = None,
    include_unavailable_records: bool = False,
) -> dict[str, Any]:
    """Generate reproducible availability-gated SIMULATED radar observations from truth states."""
    if len(timestamps_utc) != len(truth_states_teme):
        raise ValueError("timestamps_utc and truth_states_teme lengths must match")

    rng = np.random.default_rng(int(seed))
    observations: list[dict[str, Any]] = []
    unavailable_reasons: dict[str, int] = {}

    for k, ts in enumerate(timestamps_utc):
        ts_utc = ts.astimezone(timezone.utc)
        x_true = np.asarray(truth_states_teme[k], dtype=np.float64)
        if x_true.shape != (6,) or not np.all(np.isfinite(x_true)):
            unavailable_reasons["INVALID_STATE"] = unavailable_reasons.get("INVALID_STATE", 0) + 1
            if include_unavailable_records:
                observations.append({
                    "sensor_id": config.sensor_id,
                    "sensor_type": "radar",
                    "simulation_label": SIMULATED_LABEL,
                    "operational_observations": False,
                    "step": k,
                    "timestamp_utc": ts_utc.isoformat().replace("+00:00", "Z"),
                    "timestamp_dt": ts_utc,
                    "frame": config.frame,
                    "units": list(config.units),
                    "angle_indices": config.angle_indices,
                    "measurement_dim": config.measurement_dim,
                    "available": False,
                    "availability_reason": "INVALID_STATE",
                    "z_meas": None,
                    "z_clean": None,
                    "r_cov": None,
                    "geometry": {},
                    "config": config,
                })
            continue

        try:
            h_clean, _, meta = predict_radar_measurement_and_jacobian(x_true, ts_utc, config)
        except ValueError:
            unavailable_reasons["GEOMETRY_SINGULARITY"] = unavailable_reasons.get("GEOMETRY_SINGULARITY", 0) + 1
            continue

        r_cov = config.measurement_covariance(meta["pointing_range_km"])
        if not meta["available"]:
            reason = str(meta["availability_reason"])
            unavailable_reasons[reason] = unavailable_reasons.get(reason, 0) + 1
            if include_unavailable_records:
                observations.append({
                    "sensor_id": config.sensor_id,
                    "sensor_type": "radar",
                    "simulation_label": SIMULATED_LABEL,
                    "operational_observations": False,
                    "step": k,
                    "timestamp_utc": ts_utc.isoformat().replace("+00:00", "Z"),
                    "timestamp_dt": ts_utc,
                    "frame": config.frame,
                    "units": list(config.units),
                    "angle_indices": config.angle_indices,
                    "measurement_dim": config.measurement_dim,
                    "available": False,
                    "availability_reason": reason,
                    "z_meas": None,
                    "z_clean": None,
                    "r_cov": r_cov,
                    "geometry": meta,
                    "config": config,
                })
            continue

        sigmas = np.sqrt(np.diag(r_cov))
        noise = rng.normal(0.0, sigmas) if include_noise else np.zeros_like(h_clean)
        z_meas = h_clean + noise
        if config.measurement_mode == "range_rate_angles":
            z_meas[2] = float(z_meas[2] % (2.0 * math.pi))
            z_meas[3] = float(max(-0.5 * math.pi, min(0.5 * math.pi, z_meas[3])))

        observations.append({
            "sensor_id": config.sensor_id,
            "sensor_type": "radar",
            "simulation_label": SIMULATED_LABEL,
            "operational_observations": False,
            "step": k,
            "timestamp_utc": ts_utc.isoformat().replace("+00:00", "Z"),
            "timestamp_dt": ts_utc,
            "frame": config.frame,
            "units": list(config.units),
            "angle_indices": config.angle_indices,
            "measurement_dim": config.measurement_dim,
            "available": True,
            "availability_reason": "OK",
            "z_meas": z_meas,
            "z_clean": h_clean,
            "r_cov": r_cov,
            "geometry": meta,
            "config": config,
        })
        if max_observations is not None and sum(1 for o in observations if o["available"]) >= int(max_observations):
            break

    avail_count = sum(1 for o in observations if o["available"])
    return {
        "simulation_label": SIMULATED_LABEL,
        "operational_observations": False,
        "sensor_id": config.sensor_id,
        "sensor_type": "radar",
        "noise_assumption_label": config.noise_assumption_label,
        "station": config.station.name,
        "measurement_mode": config.measurement_mode,
        "frame": config.frame,
        "units": list(config.units),
        "range_sigma_km": float(config.range_sigma_km),
        "range_rate_sigma_km_s": float(config.range_rate_sigma_km_s),
        "angle_sigma_deg": float(config.angle_sigma_deg) if config.measurement_mode == "range_rate_angles" else None,
        "seed": int(seed),
        "observation_count": avail_count,
        "unavailable_reasons": unavailable_reasons,
        "observations": observations,
    }
