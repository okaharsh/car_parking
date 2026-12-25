"""Simulated Optical Angles-Only Observation Model for SANJAYA Multi-Sensor EKF.

SCIENTIFIC & PROVENANCE BOUNDARIES:
- Every measurement and covariance in this module is explicitly SIMULATED from truth state x(t)
  or evaluated from nominal predicted state in EKF updates; never operational telescope astrometry.
- Supports two explicit angular observation models:
  1. 'topocentric_az_el': 2D [azimuth_rad, elevation_rad] in local topocentric SEZ frame, rad.
     Azimuth variance scales physically on the sky sphere as (sigma / max(cos(el), 0.05))^2
     when scale_az_by_cos_el=True, or remains isotropic diagonal when False.
  2. 'topocentric_ra_dec': 2D [right_ascension_rad, declination_rad] in topocentric TEME frame, rad.
     RA variance scales with (sigma / max(cos(dec), 0.05))^2 when scale_az_by_cos_el=True.
- Availability constraints:
  - Ground horizon mask (elevation_deg >= station.min_elevation_deg).
  - Astronomical/nautical darkness at optical site (sun_elevation_deg <= max_station_sun_elevation_deg)
    when enforce_darkness=True.
  - Solar illumination of the target (outside cylindrical Earth shadow) when enforce_sunlit_target=True.
- Invalid or unavailable epochs return available=False and never fabricate measurements.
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
    compute_solar_and_eclipse_geometry,
    ecef_to_sez_matrix,
    station_teme_km,
    teme_to_ecef_matrix,
)

SIMULATED_LABEL = "SIMULATED"
ARCSEC_TO_RAD = math.pi / (180.0 * 3600.0)


@dataclass(frozen=True)
class SimulatedOpticalConfig:
    """Configuration for simulated angles-only ground optical telescope observations."""

    sensor_id: str = "ALMATY_OPTICAL_SIM"
    station: GroundStation = ALMATY_STATION
    measurement_mode: str = "topocentric_az_el"  # "topocentric_az_el" | "topocentric_ra_dec"
    angle_sigma_arcsec: float = 15.0  # 1-sigma angular astrometric noise (~7.272e-5 rad)
    scale_az_by_cos_el: bool = True
    max_station_sun_elevation_deg: float = -6.0
    enforce_darkness: bool = True
    enforce_sunlit_target: bool = True
    min_elevation_deg: float | None = None
    noise_assumption_label: str = "SIMULATED_OPTICAL_ANGLES_ONLY"

    def __post_init__(self) -> None:
        if not self.sensor_id or not isinstance(self.sensor_id, str):
            raise ValueError("sensor_id must be a non-empty string")
        if self.measurement_mode not in ("topocentric_az_el", "topocentric_ra_dec"):
            raise ValueError("measurement_mode must be 'topocentric_az_el' or 'topocentric_ra_dec'")
        if not math.isfinite(float(self.angle_sigma_arcsec)) or float(self.angle_sigma_arcsec) <= 0.0:
            raise ValueError("angle_sigma_arcsec must be finite and positive")
        if not (-90.0 <= float(self.max_station_sun_elevation_deg) <= 90.0):
            raise ValueError("max_station_sun_elevation_deg must lie in [-90, 90]")
        if self.min_elevation_deg is not None and not (0.0 <= float(self.min_elevation_deg) < 90.0):
            raise ValueError("min_elevation_deg must lie in [0, 90)")

    @property
    def angle_sigma_rad(self) -> float:
        return float(self.angle_sigma_arcsec) * ARCSEC_TO_RAD

    @property
    def effective_min_elevation_deg(self) -> float:
        return float(self.station.min_elevation_deg if self.min_elevation_deg is None else self.min_elevation_deg)

    @property
    def measurement_dim(self) -> int:
        return 2

    @property
    def frame(self) -> str:
        return "TOPOCENTRIC_SEZ" if self.measurement_mode == "topocentric_az_el" else "TOPOCENTRIC_TEME"

    @property
    def units(self) -> tuple[str, str]:
        return ("rad", "rad")

    @property
    def angle_indices(self) -> tuple[int, ...]:
        return (0,)

    def measurement_covariance(self, second_angle_rad: float = 0.0) -> np.ndarray:
        """Return 2x2 diagonal measurement covariance R (rad^2) at elevation/declination."""
        sig = self.angle_sigma_rad
        if self.scale_az_by_cos_el:
            cos_factor = max(abs(math.cos(float(second_angle_rad))), 0.05)
            sig_az = sig / cos_factor
        else:
            sig_az = sig
        return np.diag([sig_az * sig_az, sig * sig]).astype(np.float64)


def predict_optical_measurement_and_jacobian(
    state_teme_6d: np.ndarray | list[float],
    timestamp_utc: datetime,
    config: SimulatedOpticalConfig,
) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    """Evaluate 2D optical measurement h(x, t) (rad) and analytical 2x6 TEME Jacobian H(x, t)."""
    x = np.asarray(state_teme_6d, dtype=np.float64)
    if x.shape != (6,):
        raise ValueError("state_teme_6d must have shape (6,)")
    if not np.all(np.isfinite(x)):
        raise ValueError("state_teme_6d must contain finite values")

    ts = timestamp_utc.astimezone(timezone.utc)
    station = config.station

    geom = compute_pointing_geometry(x[:3], station, ts)
    rho_inst = float(geom["range_km"])
    el_deg = float(geom["elevation_deg"])
    az_deg = float(geom["azimuth_deg"])
    el_rad = float(geom["elevation_rad"])
    az_rad = float(geom["azimuth_rad"])

    if config.measurement_mode == "topocentric_az_el":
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
                -rho_s * rho_z / (rho_inst * rho_inst * rho_se),
                -rho_e * rho_z / (rho_inst * rho_inst * rho_se),
                rho_se / (rho_inst * rho_inst),
            ],
            dtype=np.float64,
        )
        row0 = np.concatenate((d_az_dsez @ q_t2s, np.zeros(3, dtype=np.float64)))
        row1 = np.concatenate((d_el_dsez @ q_t2s, np.zeros(3, dtype=np.float64)))
        h_vec = np.array([az_rad, el_rad], dtype=np.float64)
        h_jac = np.vstack((row0, row1))
        second_angle = el_rad
        ra_rad = None
        dec_rad = None
    else:
        r_gs_teme = station_teme_km(station, ts)
        rho_teme = x[:3] - r_gs_teme
        rx, ry, rz = float(rho_teme[0]), float(rho_teme[1]), float(rho_teme[2])
        rho_xy2 = rx * rx + ry * ry
        rho_xy = math.sqrt(max(rho_xy2, 1e-12))
        if rho_xy < 1e-6:
            raise ValueError("Celestial pole singularity: equatorial xy range < 1e-6 km")
        ra_rad = float(math.atan2(ry, rx) % (2.0 * math.pi))
        dec_rad = float(math.asin(max(-1.0, min(1.0, rz / rho_inst))))

        d_ra_dr = np.array([-ry / rho_xy2, rx / rho_xy2, 0.0], dtype=np.float64)
        d_dec_dr = np.array(
            [
                -rx * rz / (rho_inst * rho_inst * rho_xy),
                -ry * rz / (rho_inst * rho_inst * rho_xy),
                rho_xy / (rho_inst * rho_inst),
            ],
            dtype=np.float64,
        )
        row0 = np.concatenate((d_ra_dr, np.zeros(3, dtype=np.float64)))
        row1 = np.concatenate((d_dec_dr, np.zeros(3, dtype=np.float64)))
        h_vec = np.array([ra_rad, dec_rad], dtype=np.float64)
        h_jac = np.vstack((row0, row1))
        second_angle = dec_rad

    solar = compute_solar_and_eclipse_geometry(
        x[:3],
        station,
        ts,
        max_station_sun_elevation_deg=config.max_station_sun_elevation_deg,
    )

    above_mask = bool(el_deg >= config.effective_min_elevation_deg)
    dark_ok = bool(solar["station_dark"]) or not config.enforce_darkness
    sunlit_ok = bool(solar["target_sunlit"]) or not config.enforce_sunlit_target
    available = bool(above_mask and dark_ok and sunlit_ok)

    if not above_mask:
        reason = "BELOW_ELEVATION_MASK"
    elif not dark_ok:
        reason = "STATION_DAYLIGHT"
    elif not sunlit_ok:
        reason = "TARGET_ECLIPSED"
    else:
        reason = "OK"

    meta = {
        "sensor_id": config.sensor_id,
        "sensor_type": "optical",
        "pointing_range_km": rho_inst,
        "azimuth_deg": az_deg,
        "elevation_deg": el_deg,
        "ra_deg": math.degrees(ra_rad) if ra_rad is not None else None,
        "dec_deg": math.degrees(dec_rad) if dec_rad is not None else None,
        "sun_elevation_deg": solar["sun_elevation_deg"],
        "station_dark": solar["station_dark"],
        "target_sunlit": solar["target_sunlit"],
        "visible": above_mask,
        "available": available,
        "availability_reason": reason,
        "second_angle_rad": second_angle,
    }
    return h_vec, h_jac, meta


def generate_simulated_optical_observations(
    timestamps_utc: list[datetime],
    truth_states_teme: np.ndarray,
    config: SimulatedOpticalConfig = SimulatedOpticalConfig(),
    seed: int = 42,
    include_noise: bool = True,
    max_observations: int | None = None,
    include_unavailable_records: bool = False,
) -> dict[str, Any]:
    """Generate reproducible physical-gated SIMULATED optical angles-only observations."""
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
                    "sensor_type": "optical",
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
            h_clean, _, meta = predict_optical_measurement_and_jacobian(x_true, ts_utc, config)
        except ValueError:
            unavailable_reasons["GEOMETRY_SINGULARITY"] = unavailable_reasons.get("GEOMETRY_SINGULARITY", 0) + 1
            continue

        r_cov = config.measurement_covariance(meta["second_angle_rad"])
        if not meta["available"]:
            reason = str(meta["availability_reason"])
            unavailable_reasons[reason] = unavailable_reasons.get(reason, 0) + 1
            if include_unavailable_records:
                observations.append({
                    "sensor_id": config.sensor_id,
                    "sensor_type": "optical",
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
        z_meas[0] = float(z_meas[0] % (2.0 * math.pi))
        z_meas[1] = float(max(-0.5 * math.pi, min(0.5 * math.pi, z_meas[1])))

        observations.append({
            "sensor_id": config.sensor_id,
            "sensor_type": "optical",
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
        "sensor_type": "optical",
        "noise_assumption_label": config.noise_assumption_label,
        "station": config.station.name,
        "measurement_mode": config.measurement_mode,
        "frame": config.frame,
        "units": list(config.units),
        "angle_sigma_arcsec": float(config.angle_sigma_arcsec),
        "enforce_darkness": bool(config.enforce_darkness),
        "enforce_sunlit_target": bool(config.enforce_sunlit_target),
        "seed": int(seed),
        "observation_count": avail_count,
        "unavailable_reasons": unavailable_reasons,
        "observations": observations,
    }
