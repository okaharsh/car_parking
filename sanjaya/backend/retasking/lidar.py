"""Stage 2B simulated ground-based LiDAR observation & light-time measurement model.

IMPORTANT SCIENTIFIC DISCLAIMERS:
- All observations, station locations, and noise levels in this module are
  explicitly SIMULATED. No real hardware or operational SLR data is used.
- Default range noise (10.0 m = 0.010 km) is a configurable simulation parameter
  and is NOT claimed as established operational accuracy for uncooperative debris.
- Default measurement mode is 'range_only' (1-DOF two-way laser time-of-flight
  slant range). Azimuth and elevation are pointing geometry unless the user
  explicitly selects 'range_and_mount_angles' (co-located mount/optical encoders).
- Light-time solver models Newtonian two-way transmit->bounce->receive geometry in
  TEME (omitting tropospheric refraction delay and relativistic Shapiro delay).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import numpy as np

from backend.retasking.frames import (
    ALMATY_STATION,
    EARTH_OMEGA_RAD_S,
    GroundStation,
    compute_pointing_geometry,
    ecef_to_sez_matrix,
    station_ecef_km,
    station_teme_km,
    teme_to_ecef_matrix,
)
from backend.retasking.scenario import _cowell_j2_rhs


SPEED_OF_LIGHT_KM_S = 299792.458
SIMULATED_LABEL = "SIMULATED"


@dataclass(frozen=True)
class SimulatedLidarConfig:
    """Explicitly simulated LiDAR sensor & light-time configuration."""

    station: GroundStation = ALMATY_STATION
    measurement_mode: str = "range_only"  # 'range_only' | 'range_and_mount_angles'
    light_time_mode: str = "two_way"      # 'two_way' | 'instantaneous'
    timestamp_ref: str = "tx"             # 'tx' (pulse transmit UTC) | 'bounce' (target bounce UTC)
    range_sigma_km: float = 0.010         # Simulated configurable 10 m 1-sigma range noise
    angle_sigma_deg: float = 0.01         # Used ONLY in 'range_and_mount_angles' (mount/optical encoders)
    noise_assumption_label: str = "SIMULATED_CONFIGURABLE_RANGE_NOISE"

    def __post_init__(self) -> None:
        if self.measurement_mode not in ("range_only", "range_and_mount_angles"):
            raise ValueError("measurement_mode must be 'range_only' or 'range_and_mount_angles'")
        if self.light_time_mode not in ("two_way", "instantaneous"):
            raise ValueError("light_time_mode must be 'two_way' or 'instantaneous'")
        if self.timestamp_ref not in ("tx", "bounce"):
            raise ValueError("timestamp_ref must be 'tx' or 'bounce'")
        if float(self.range_sigma_km) <= 0.0:
            raise ValueError("range_sigma_km must be positive")
        if float(self.angle_sigma_deg) <= 0.0:
            raise ValueError("angle_sigma_deg must be positive")

    @property
    def measurement_dim(self) -> int:
        return 1 if self.measurement_mode == "range_only" else 3

    def measurement_covariance(self) -> np.ndarray:
        """Return simulated measurement noise covariance R (km^2; plus rad^2 if mount angles enabled)."""
        var_r = float(self.range_sigma_km) ** 2
        if self.measurement_mode == "range_only":
            return np.array([[var_r]], dtype=np.float64)
        var_ang = math.radians(float(self.angle_sigma_deg)) ** 2
        return np.diag([var_r, var_ang, var_ang]).astype(np.float64)


def wrap_angle_rad(delta_rad: float) -> float:
    """Wrap an angular innovation into [-pi, pi)."""
    return float(math.atan2(math.sin(delta_rad), math.cos(delta_rad)))


def _station_teme_vel_km_s(r_gs_teme: np.ndarray) -> np.ndarray:
    """Inertial TEME velocity of a ground station due to Earth rotation omega x r_gs."""
    return np.array(
        [-EARTH_OMEGA_RAD_S * r_gs_teme[1], EARTH_OMEGA_RAD_S * r_gs_teme[0], 0.0],
        dtype=np.float64,
    )


def solve_two_way_light_time(
    state_teme_6d: np.ndarray | list[float],
    station: GroundStation,
    timestamp_utc: datetime,
    timestamp_ref: str = "tx",
    max_iter: int = 8,
) -> dict[str, Any]:
    """Solve Newtonian transmit -> target bounce -> receive light-time geometry in TEME.

    When timestamp_ref == 'tx', timestamp_utc is the pulse transmit time and the
    satellite state over the ~3-6 ms up-leg is evaluated via 2nd-order Cowell+J2 Taylor
    expansion (accurate to sub-micrometer over milliseconds). When timestamp_ref == 'bounce',
    timestamp_utc is the target bounce instant and Earth-fixed station offsets +-tau are
    resolved against target position at bounce.
    """
    if timestamp_ref not in ("tx", "bounce"):
        raise ValueError("timestamp_ref must be 'tx' or 'bounce'")

    x = np.asarray(state_teme_6d, dtype=np.float64)
    if x.shape != (6,):
        raise ValueError("state_teme_6d must have shape (6,)")
    r0 = x[:3]
    v0 = x[3:]
    a0 = _cowell_j2_rhs(0.0, x)[3:]
    ts = timestamp_utc.astimezone(timezone.utc)

    r_gs_ref = station_teme_km(station, ts)
    tau_init = float(np.linalg.norm(r0 - r_gs_ref)) / SPEED_OF_LIGHT_KM_S

    if timestamp_ref == "tx":
        r_gs_tx = r_gs_ref
        tau_up = tau_init
        for _ in range(max_iter):
            r_b = r0 + v0 * tau_up + 0.5 * a0 * (tau_up * tau_up)
            tau_new = float(np.linalg.norm(r_b - r_gs_tx)) / SPEED_OF_LIGHT_KM_S
            if abs(tau_new - tau_up) < 1e-15:
                tau_up = tau_new
                break
            tau_up = tau_new
        r_bounce = r0 + v0 * tau_up + 0.5 * a0 * (tau_up * tau_up)
        v_bounce = v0 + a0 * tau_up
        t_bounce = ts + timedelta(seconds=tau_up)

        tau_down = float(np.linalg.norm(r_bounce - station_teme_km(station, t_bounce))) / SPEED_OF_LIGHT_KM_S
        for _ in range(max_iter):
            t_rx = t_bounce + timedelta(seconds=tau_down)
            r_gs_rx = station_teme_km(station, t_rx)
            tau_new = float(np.linalg.norm(r_bounce - r_gs_rx)) / SPEED_OF_LIGHT_KM_S
            if abs(tau_new - tau_down) < 1e-15:
                tau_down = tau_new
                break
            tau_down = tau_new
        t_rx = t_bounce + timedelta(seconds=tau_down)
        r_gs_rx = station_teme_km(station, t_rx)
        t_tx = ts
    else:
        r_bounce = r0.copy()
        v_bounce = v0.copy()
        t_bounce = ts
        tau_up = tau_init
        for _ in range(max_iter):
            t_tx = t_bounce - timedelta(seconds=tau_up)
            r_gs_tx = station_teme_km(station, t_tx)
            tau_new = float(np.linalg.norm(r_bounce - r_gs_tx)) / SPEED_OF_LIGHT_KM_S
            if abs(tau_new - tau_up) < 1e-15:
                tau_up = tau_new
                break
            tau_up = tau_new
        t_tx = t_bounce - timedelta(seconds=tau_up)
        r_gs_tx = station_teme_km(station, t_tx)

        tau_down = tau_init
        for _ in range(max_iter):
            t_rx = t_bounce + timedelta(seconds=tau_down)
            r_gs_rx = station_teme_km(station, t_rx)
            tau_new = float(np.linalg.norm(r_bounce - r_gs_rx)) / SPEED_OF_LIGHT_KM_S
            if abs(tau_new - tau_down) < 1e-15:
                tau_down = tau_new
                break
            tau_down = tau_new
        t_rx = t_bounce + timedelta(seconds=tau_down)
        r_gs_rx = station_teme_km(station, t_rx)

    rho_up_vec = r_bounce - r_gs_tx
    rho_down_vec = r_bounce - r_gs_rx
    rho_up_km = float(np.linalg.norm(rho_up_vec))
    rho_down_km = float(np.linalg.norm(rho_down_vec))
    range_two_way_km = 0.5 * SPEED_OF_LIGHT_KM_S * (tau_up + tau_down)
    rho_inst_km = float(np.linalg.norm(r0 - r_gs_ref))

    return {
        "timestamp_ref": timestamp_ref,
        "t_tx_utc": t_tx,
        "t_bounce_utc": t_bounce,
        "t_rx_utc": t_rx,
        "tau_up_s": tau_up,
        "tau_down_s": tau_down,
        "r_gs_tx_teme_km": r_gs_tx,
        "r_gs_rx_teme_km": r_gs_rx,
        "r_bounce_teme_km": r_bounce,
        "v_bounce_teme_km_s": v_bounce,
        "rho_up_teme_km": rho_up_vec,
        "rho_down_teme_km": rho_down_vec,
        "rho_up_km": rho_up_km,
        "rho_down_km": rho_down_km,
        "range_two_way_km": range_two_way_km,
        "range_instantaneous_km": rho_inst_km,
        "light_time_correction_km": range_two_way_km - rho_inst_km,
    }


def predict_lidar_measurement_and_jacobian(
    state_teme_6d: np.ndarray | list[float],
    timestamp_utc: datetime,
    config: SimulatedLidarConfig,
) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    """Evaluate nonlinear measurement vector h(x, t) and analytical 6D TEME Jacobian H(x, t)."""
    x = np.asarray(state_teme_6d, dtype=np.float64)
    if x.shape != (6,):
        raise ValueError("state_teme_6d must have shape (6,)")
    ts = timestamp_utc.astimezone(timezone.utc)
    station = config.station

    # Instantaneous SEZ geometry always provides pointing angles and elevation visibility
    geom = compute_pointing_geometry(x[:3], station, ts)
    r_t2e = teme_to_ecef_matrix(ts)
    c_e2s = ecef_to_sez_matrix(station.latitude_deg, station.longitude_deg)
    q_t2s = c_e2s @ r_t2e
    rho_sez = np.asarray(geom["rho_sez_km"], dtype=np.float64)
    rho_inst = float(geom["range_km"])

    if config.light_time_mode == "two_way":
        lt = solve_two_way_light_time(x, station, ts, timestamp_ref=config.timestamp_ref)
        rho_meas = float(lt["range_two_way_km"])
        u_up = lt["rho_up_teme_km"] / float(lt["rho_up_km"])
        u_down = lt["rho_down_teme_km"] / float(lt["rho_down_km"])
        v_gs_rx = _station_teme_vel_km_s(lt["r_gs_rx_teme_km"])

        if config.timestamp_ref == "tx":
            v_b = lt["v_bounce_teme_km_s"]
            tau_up = float(lt["tau_up_s"])
            denom_up = SPEED_OF_LIGHT_KM_S - float(u_up @ v_b)
            dtau_up_dr = u_up / denom_up
            dtau_up_dv = (tau_up * u_up) / denom_up
            denom_down = SPEED_OF_LIGHT_KM_S + float(u_down @ v_gs_rx)
            dtau_down_drb = u_down / denom_down

            drho_dr = 0.5 * SPEED_OF_LIGHT_KM_S * (
                dtau_up_dr + dtau_down_drb @ (np.eye(3) + np.outer(v_b, dtau_up_dr))
            )
            drho_dv = 0.5 * SPEED_OF_LIGHT_KM_S * (
                dtau_up_dv + dtau_down_drb @ (tau_up * np.eye(3) + np.outer(v_b, dtau_up_dv))
            )
            row_range = np.concatenate((drho_dr, drho_dv))
        else:
            v_gs_tx = _station_teme_vel_km_s(lt["r_gs_tx_teme_km"])
            denom_up = SPEED_OF_LIGHT_KM_S - float(u_up @ v_gs_tx)
            denom_down = SPEED_OF_LIGHT_KM_S + float(u_down @ v_gs_rx)
            drho_dr = 0.5 * SPEED_OF_LIGHT_KM_S * ((u_up / denom_up) + (u_down / denom_down))
            row_range = np.concatenate((drho_dr, np.zeros(3, dtype=np.float64)))
        lt_diff_m = float(lt["light_time_correction_km"] * 1000.0)
    else:
        rho_meas = rho_inst
        u_sez = rho_sez / rho_inst
        row_range = np.concatenate((u_sez @ q_t2s, np.zeros(3, dtype=np.float64)))
        lt_diff_m = 0.0

    if config.measurement_mode == "range_only":
        h_vec = np.array([rho_meas], dtype=np.float64)
        h_jac = row_range.reshape(1, 6)
    else:
        rho_s, rho_e, rho_z = float(rho_sez[0]), float(rho_sez[1]), float(rho_sez[2])
        rho_se2 = rho_s * rho_s + rho_e * rho_e
        rho_se = math.sqrt(max(rho_se2, 1e-12))
        if rho_se < 1e-6:
            raise ValueError("Zenith gimbal singularity: horizontal SE range < 1e-6 km")
        d_az_dsez = np.array([rho_e / rho_se2, -rho_s / rho_se2, 0.0], dtype=np.float64)
        d_el_dsez = np.array(
            [-rho_s * rho_z / (rho_inst * rho_inst * rho_se), -rho_e * rho_z / (rho_inst * rho_inst * rho_se), rho_se / (rho_inst * rho_inst)],
            dtype=np.float64,
        )
        row_az = np.concatenate((d_az_dsez @ q_t2s, np.zeros(3, dtype=np.float64)))
        row_el = np.concatenate((d_el_dsez @ q_t2s, np.zeros(3, dtype=np.float64)))
        h_vec = np.array([rho_meas, float(geom["azimuth_rad"]), float(geom["elevation_rad"])], dtype=np.float64)
        h_jac = np.vstack((row_range, row_az, row_el))

    meta = {
        "pointing_range_km": rho_inst,
        "azimuth_deg": float(geom["azimuth_deg"]),
        "elevation_deg": float(geom["elevation_deg"]),
        "visible": bool(geom["visible"]),
        "light_time_diff_vs_inst_m": lt_diff_m,
    }
    return h_vec, h_jac, meta


def quantify_light_time_error(
    timestamps_utc: list[datetime],
    states_teme_6d: np.ndarray,
    station: GroundStation = ALMATY_STATION,
    visible_only: bool = True,
) -> dict[str, Any]:
    """Quantify instantaneous geometric range error relative to two-way light-time truth."""
    diffs_tx_m: list[float] = []
    diffs_bounce_m: list[float] = []
    for k, ts in enumerate(timestamps_utc):
        geom = compute_pointing_geometry(states_teme_6d[k, :3], station, ts)
        if visible_only and not geom["visible"]:
            continue
        lt_tx = solve_two_way_light_time(states_teme_6d[k], station, ts, timestamp_ref="tx")
        lt_b = solve_two_way_light_time(states_teme_6d[k], station, ts, timestamp_ref="bounce")
        diffs_tx_m.append(float(lt_tx["light_time_correction_km"] * 1000.0))
        diffs_bounce_m.append(float(lt_b["light_time_correction_km"] * 1000.0))

    def _stats(vals: list[float]) -> dict[str, float | int | None]:
        if not vals:
            return {"count": 0, "max_abs_m": None, "rms_m": None, "mean_signed_m": None}
        arr = np.asarray(vals, dtype=np.float64)
        return {
            "count": int(len(arr)),
            "max_abs_m": float(np.max(np.abs(arr))),
            "rms_m": float(np.sqrt(np.mean(arr * arr))),
            "mean_signed_m": float(np.mean(arr)),
        }

    return {
        "station": station.name,
        "tx_timestamp_ref": _stats(diffs_tx_m),
        "bounce_timestamp_ref": _stats(diffs_bounce_m),
    }


def generate_simulated_lidar_observations(
    timestamps_utc: list[datetime],
    truth_states_teme: np.ndarray,
    config: SimulatedLidarConfig = SimulatedLidarConfig(),
    seed: int = 42,
    include_noise: bool = True,
    max_observations: int | None = None,
) -> dict[str, Any]:
    """Generate reproducible visibility-gated SIMULATED LiDAR observations from truth states."""
    if len(timestamps_utc) != len(truth_states_teme):
        raise ValueError("timestamps_utc and truth_states_teme lengths must match")

    rng = np.random.default_rng(int(seed))
    r_cov = config.measurement_covariance()
    sigmas = np.sqrt(np.diag(r_cov))

    observations: list[dict[str, Any]] = []
    for k, ts in enumerate(timestamps_utc):
        x_true = np.asarray(truth_states_teme[k], dtype=np.float64)
        h_clean, _, meta = predict_lidar_measurement_and_jacobian(x_true, ts, config)
        if not meta["visible"]:
            continue
        noise = rng.normal(0.0, sigmas) if include_noise else np.zeros_like(h_clean)
        z_meas = h_clean + noise
        if config.measurement_mode == "range_and_mount_angles":
            z_meas[1] = float(z_meas[1] % (2.0 * math.pi))

        observations.append({
            "step": k,
            "timestamp_utc": ts.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
            "timestamp_dt": ts.astimezone(timezone.utc),
            "z_meas": z_meas,
            "z_clean": h_clean,
            "azimuth_deg": meta["azimuth_deg"],
            "elevation_deg": meta["elevation_deg"],
            "pointing_range_km": meta["pointing_range_km"],
            "light_time_diff_vs_inst_m": meta["light_time_diff_vs_inst_m"],
        })
        if max_observations is not None and len(observations) >= int(max_observations):
            break

    return {
        "simulation_label": SIMULATED_LABEL,
        "operational_observations": False,
        "noise_assumption_label": config.noise_assumption_label,
        "station": config.station.name,
        "measurement_mode": config.measurement_mode,
        "light_time_mode": config.light_time_mode,
        "timestamp_ref": config.timestamp_ref,
        "range_sigma_km": float(config.range_sigma_km),
        "angle_sigma_deg": float(config.angle_sigma_deg) if config.measurement_mode == "range_and_mount_angles" else None,
        "seed": int(seed),
        "observation_count": len(observations),
        "observations": observations,
    }
