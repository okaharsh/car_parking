"""Stage 2B time-dependent TEME <-> ECEF <-> SEZ transformations and ground visibility.

FRAME ACCURACY & SIMPLIFICATION NOTES:
- TEME -> Earth-fixed (PEF approximation) rotates by Greenwich Mean Sidereal Time
  via sgp4.propagation.gstime(jd + fr) evaluated at UTC timestamps.
- Omitted Earth-orientation parameters (EOP): UT1-UTC (up to +-0.9 s, ~418 m
  at the equator against true ITRF), polar motion W(x_p, y_p) (~10 m), and IAU-2006
  CIO nutation/precession bias relative to GCRS.
- Within this simulation, BOTH simulated observation generation and EKF prediction/
  Jacobians call these exact functions with UTC timestamps, ensuring strict
  internal consistency. This module must not be used for real operational SLR
  calibration without full IERS EOP tables.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import numpy as np
from sgp4.api import jday
from sgp4.propagation import gstime


WGS84_A_KM = 6378.137
WGS84_F = 1.0 / 298.257223563
WGS84_E2 = WGS84_F * (2.0 - WGS84_F)
EARTH_OMEGA_RAD_S = 7.292115146706979e-5


@dataclass(frozen=True)
class GroundStation:
    """Simulated ground-based optical/LiDAR station location on the WGS-84 ellipsoid."""

    name: str
    latitude_deg: float
    longitude_deg: float
    altitude_km: float
    min_elevation_deg: float = 15.0

    def __post_init__(self) -> None:
        if not (-90.0 <= float(self.latitude_deg) <= 90.0):
            raise ValueError("latitude_deg must lie in [-90, 90]")
        if not (-180.0 <= float(self.longitude_deg) <= 360.0):
            raise ValueError("longitude_deg must lie in [-180, 360]")
        if not (0.0 <= float(self.min_elevation_deg) < 90.0):
            raise ValueError("min_elevation_deg must lie in [0, 90)")


ALMATY_STATION = GroundStation(
    name="Almaty_Tien_Shan_Simulated",
    latitude_deg=43.222,
    longitude_deg=76.851,
    altitude_km=1.30,
    min_elevation_deg=15.0,
)

TERMINATOR_OPTICAL_STATION = GroundStation(
    name="Utqiagvik_Optical_Simulated",
    latitude_deg=71.29,
    longitude_deg=-156.79,
    altitude_km=0.01,
    min_elevation_deg=15.0,
)

AU_KM = 149597870.7


def gmst_radians(timestamp_utc: datetime) -> float:
    """Compute Greenwich Mean Sidereal Time (rad) from UTC using sgp4.propagation.gstime."""
    ts = timestamp_utc.astimezone(timezone.utc)
    jd, fr = jday(
        ts.year,
        ts.month,
        ts.day,
        ts.hour,
        ts.minute,
        ts.second + ts.microsecond / 1_000_000.0,
    )
    return float(gstime(jd + fr))


def teme_to_ecef_matrix(timestamp_utc: datetime) -> np.ndarray:
    """Return 3x3 orthogonal rotation matrix R3(theta_GMST) mapping TEME -> PEF/ECEF."""
    theta = gmst_radians(timestamp_utc)
    c = math.cos(theta)
    s = math.sin(theta)
    return np.array(
        [
            [c, s, 0.0],
            [-s, c, 0.0],
            [0.0, 0.0, 1.0],
        ],
        dtype=np.float64,
    )


def ecef_to_teme_matrix(timestamp_utc: datetime) -> np.ndarray:
    """Return 3x3 orthogonal rotation matrix mapping PEF/ECEF -> TEME at timestamp_utc."""
    return teme_to_ecef_matrix(timestamp_utc).T


def geodetic_to_ecef_km(latitude_deg: float, longitude_deg: float, altitude_km: float) -> np.ndarray:
    """Convert WGS-84 geodetic (lat deg, lon deg, alt km) to ECEF position (km)."""
    phi = math.radians(float(latitude_deg))
    lam = math.radians(float(longitude_deg))
    sp = math.sin(phi)
    cp = math.cos(phi)
    n_val = WGS84_A_KM / math.sqrt(1.0 - WGS84_E2 * sp * sp)
    x = (n_val + float(altitude_km)) * cp * math.cos(lam)
    y = (n_val + float(altitude_km)) * cp * math.sin(lam)
    z = (n_val * (1.0 - WGS84_E2) + float(altitude_km)) * sp
    return np.array([x, y, z], dtype=np.float64)


def station_ecef_km(station: GroundStation) -> np.ndarray:
    """Return station WGS-84 ECEF position vector (km)."""
    return geodetic_to_ecef_km(station.latitude_deg, station.longitude_deg, station.altitude_km)


def station_teme_km(station: GroundStation, timestamp_utc: datetime) -> np.ndarray:
    """Return station TEME position vector (km) at UTC instant timestamp_utc."""
    return ecef_to_teme_matrix(timestamp_utc) @ station_ecef_km(station)


def station_teme_velocity_km_s(r_gs_teme_km: np.ndarray) -> np.ndarray:
    """Return instantaneous Earth-rotation TEME velocity omega_Earth x r_gs (km/s)."""
    r_gs = np.asarray(r_gs_teme_km, dtype=np.float64)
    return np.array(
        [
            -EARTH_OMEGA_RAD_S * float(r_gs[1]),
            EARTH_OMEGA_RAD_S * float(r_gs[0]),
            0.0,
        ],
        dtype=np.float64,
    )


def sun_position_teme_km(timestamp_utc: datetime) -> np.ndarray:
    """Return low-precision analytical Solar position vector in TEME/MOD (km, ~0.01 deg)."""
    ts = timestamp_utc.astimezone(timezone.utc)
    jd, fr = jday(
        ts.year,
        ts.month,
        ts.day,
        ts.hour,
        ts.minute,
        ts.second + ts.microsecond / 1_000_000.0,
    )
    t_ut1 = (jd + fr - 2451545.0) / 36525.0
    lambda_m_deg = (280.460 + 36000.771 * t_ut1) % 360.0
    m_sun_rad = math.radians((357.5291092 + 35999.05034 * t_ut1) % 360.0)
    lambda_ecl_rad = math.radians(
        (lambda_m_deg + 1.914666471 * math.sin(m_sun_rad) + 0.019994643 * math.sin(2.0 * m_sun_rad)) % 360.0
    )
    eps_rad = math.radians(23.439291 - 0.0130042 * t_ut1)
    r_sun_au = (
        1.000140612
        - 0.016708617 * math.cos(m_sun_rad)
        - 0.000139589 * math.cos(2.0 * m_sun_rad)
    )
    r_km = r_sun_au * AU_KM
    return np.array(
        [
            r_km * math.cos(lambda_ecl_rad),
            r_km * math.cos(eps_rad) * math.sin(lambda_ecl_rad),
            r_km * math.sin(eps_rad) * math.sin(lambda_ecl_rad),
        ],
        dtype=np.float64,
    )


def compute_solar_and_eclipse_geometry(
    pos_teme_km: np.ndarray | list[float],
    station: GroundStation,
    timestamp_utc: datetime,
    max_station_sun_elevation_deg: float = -6.0,
) -> dict[str, Any]:
    """Compute station solar depression angle and cylindrical Earth-shadow eclipse state."""
    r_sat = np.asarray(pos_teme_km, dtype=np.float64)
    if r_sat.shape != (3,):
        raise ValueError("pos_teme_km must have shape (3,)")
    ts = timestamp_utc.astimezone(timezone.utc)
    r_sun = sun_position_teme_km(ts)
    u_sun = r_sun / float(np.linalg.norm(r_sun))

    # Station Sun elevation in local SEZ horizon frame
    q_t2s = ecef_to_sez_matrix(station.latitude_deg, station.longitude_deg) @ teme_to_ecef_matrix(ts)
    sun_sez = q_t2s @ u_sun
    sun_el_deg = math.degrees(math.asin(max(-1.0, min(1.0, float(sun_sez[2])))))
    station_dark = bool(sun_el_deg <= float(max_station_sun_elevation_deg))

    # Cylindrical Earth-shadow model (WGS-84 equatorial radius shadow cylinder)
    proj = float(r_sat @ u_sun)
    if proj >= 0.0:
        shadow_perp_km = float(np.linalg.norm(r_sat - proj * u_sun))
        target_sunlit = True
    else:
        shadow_perp_km = float(np.linalg.norm(r_sat - proj * u_sun))
        target_sunlit = bool(shadow_perp_km > WGS84_A_KM)

    return {
        "sun_elevation_deg": float(sun_el_deg),
        "max_station_sun_elevation_deg": float(max_station_sun_elevation_deg),
        "station_dark": station_dark,
        "target_sunlit": target_sunlit,
        "shadow_cylinder_dist_km": shadow_perp_km,
    }


def ecef_to_sez_matrix(latitude_deg: float, longitude_deg: float) -> np.ndarray:
    """Return 3x3 orthogonal rotation matrix mapping ECEF -> topocentric SEZ (South, East, Zenith)."""
    phi = math.radians(float(latitude_deg))
    lam = math.radians(float(longitude_deg))
    sp = math.sin(phi)
    cp = math.cos(phi)
    sl = math.sin(lam)
    cl = math.cos(lam)
    return np.array(
        [
            [sp * cl, sp * sl, -cp],
            [-sl, cl, 0.0],
            [cp * cl, cp * sl, sp],
        ],
        dtype=np.float64,
    )


def topocentric_sez_vector(
    pos_teme_km: np.ndarray | list[float],
    station: GroundStation,
    timestamp_utc: datetime,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute topocentric SEZ range vector (km) and full TEME->SEZ rotation matrix."""
    r_teme = np.asarray(pos_teme_km, dtype=np.float64)
    if r_teme.shape != (3,):
        raise ValueError("pos_teme_km must have shape (3,)")
    r_t2e = teme_to_ecef_matrix(timestamp_utc)
    c_e2s = ecef_to_sez_matrix(station.latitude_deg, station.longitude_deg)
    rho_ecef = r_t2e @ r_teme - station_ecef_km(station)
    rho_sez = c_e2s @ rho_ecef
    q_teme_to_sez = c_e2s @ r_t2e
    return rho_sez, q_teme_to_sez


def compute_pointing_geometry(
    pos_teme_km: np.ndarray | list[float],
    station: GroundStation,
    timestamp_utc: datetime,
) -> dict[str, Any]:
    """Compute instantaneous slant range (km), azimuth (rad/deg), elevation (rad/deg), and visibility."""
    rho_sez, _ = topocentric_sez_vector(pos_teme_km, station, timestamp_utc)
    rho = float(np.linalg.norm(rho_sez))
    if rho <= 0.0:
        raise ValueError("Zero range vector between station and satellite")
    rho_s, rho_e, rho_z = float(rho_sez[0]), float(rho_sez[1]), float(rho_sez[2])
    el_rad = math.asin(max(-1.0, min(1.0, rho_z / rho)))
    az_rad = math.atan2(rho_e, -rho_s) % (2.0 * math.pi)
    el_deg = math.degrees(el_rad)
    az_deg = math.degrees(az_rad)
    return {
        "range_km": rho,
        "azimuth_rad": az_rad,
        "elevation_rad": el_rad,
        "azimuth_deg": az_deg,
        "elevation_deg": el_deg,
        "visible": bool(el_deg >= float(station.min_elevation_deg)),
        "rho_sez_km": [rho_s, rho_e, rho_z],
    }


def compute_visibility_windows(
    timestamps_utc: list[datetime],
    positions_teme_km: np.ndarray,
    station: GroundStation,
) -> dict[str, Any]:
    """Evaluate station line-of-sight visibility across a sequence of TEME positions."""
    if len(timestamps_utc) != len(positions_teme_km):
        raise ValueError("timestamps_utc and positions_teme_km lengths must match")
    samples: list[dict[str, Any]] = []
    visible_indices: list[int] = []
    for k, ts in enumerate(timestamps_utc):
        geom = compute_pointing_geometry(positions_teme_km[k], station, ts)
        geom["step"] = k
        geom["timestamp_utc"] = ts.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        samples.append(geom)
        if geom["visible"]:
            visible_indices.append(k)

    # Contiguous pass intervals
    windows: list[dict[str, Any]] = []
    if visible_indices:
        start_idx = visible_indices[0]
        prev_idx = visible_indices[0]
        for idx in visible_indices[1:]:
            if idx != prev_idx + 1:
                windows.append({
                    "start_step": start_idx,
                    "end_step": prev_idx,
                    "start_utc": samples[start_idx]["timestamp_utc"],
                    "end_utc": samples[prev_idx]["timestamp_utc"],
                    "max_elevation_deg": max(samples[i]["elevation_deg"] for i in range(start_idx, prev_idx + 1)),
                    "min_range_km": min(samples[i]["range_km"] for i in range(start_idx, prev_idx + 1)),
                })
                start_idx = idx
            prev_idx = idx
        windows.append({
            "start_step": start_idx,
            "end_step": prev_idx,
            "start_utc": samples[start_idx]["timestamp_utc"],
            "end_utc": samples[prev_idx]["timestamp_utc"],
            "max_elevation_deg": max(samples[i]["elevation_deg"] for i in range(start_idx, prev_idx + 1)),
            "min_range_km": min(samples[i]["range_km"] for i in range(start_idx, prev_idx + 1)),
        })

    return {
        "station": station.name,
        "min_elevation_deg": float(station.min_elevation_deg),
        "visible_count": len(visible_indices),
        "visible_indices": visible_indices,
        "windows": windows,
        "samples": samples,
    }
