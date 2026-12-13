"""Stage 2B Sequential Continuous-Discrete EKF with Joseph-form covariance update.

IMPORTANT SCIENTIFIC DISCLAIMERS:
- All prior covariances (SIMULATED_BASELINE_COVARIANCE), simulated LiDAR observations,
  and posterior uncertainties in this module are explicitly SIMULATED.
- No operational orbit determination or collision probability (Pc) is claimed.
- Includes an explicit zero-process-noise baseline alongside unit-consistent CWNA-RIC
  process noise; no arbitrary covariance inflation is applied to force convergence.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import numpy as np

from backend.orbital.propagator import load_catalogue, parse_epoch
from backend.retasking.anomaly import _sample_gaussian_from_cov, propagate_cowell_j2_grid
from backend.retasking.frames import compute_visibility_windows
from backend.retasking.lidar import (
    SimulatedLidarConfig,
    generate_simulated_lidar_observations,
    predict_lidar_measurement_and_jacobian,
    quantify_light_time_error,
    wrap_angle_rad,
)
from backend.retasking.scenario import (
    DEFAULT_RETASKING_ARC_MINUTES,
    DEFAULT_SCENARIO_NORADS,
    DEFAULT_SCREEN_START_UTC,
    propagate_cowell_j2,
    select_crossing_scenario,
)
from backend.retasking.uncertainty import (
    SimulatedCovarianceModel,
    UncertaintyPropagator,
    cov_6x6_metrics,
    ric_to_teme_matrix,
    transform_cov_ric_to_teme,
    transform_cov_teme_to_ric,
)
from backend.screening.conjunction import initialize_satellite, propagate_satrec


SIMULATED_LABEL = "SIMULATED"


def _symmetrize(mat: np.ndarray) -> np.ndarray:
    return 0.5 * (mat + mat.T)


@dataclass(frozen=True)
class ProcessNoiseConfig:
    """Explicit EKF process-noise specification in instantaneous RIC coordinates.

    Modes:
    - 'zero': Q_k = 0_{6x6} (exact baseline when nominal and truth share Cowell+J2).
    - 'cwna_ric': Continuous White-Noise Acceleration in RIC with spectral density
      accel_psd_ric_km2_s3 = (S_R, S_I, S_C) in km^2/s^3. Over step dt (s), each axis
      contributes [[dt^3/3, dt^2/2], [dt^2/2, dt]] * S_axis (pos-pos km^2, pos-vel km^2/s,
      vel-vel km^2/s^2), mapped to TEME via blkdiag(Q_RIC->TEME).
    - 'milestone1_linear': Reuses SimulatedCovarianceModel.build_process_noise_ric(dt).
    """

    mode: str = "cwna_ric"  # 'zero' | 'cwna_ric' | 'milestone1_linear'
    accel_psd_ric_km2_s3: tuple[float, float, float] = (1e-16, 1e-15, 1e-16)
    milestone1_profile: str = "baseline"

    def __post_init__(self) -> None:
        if self.mode not in ("zero", "cwna_ric", "milestone1_linear"):
            raise ValueError("mode must be 'zero', 'cwna_ric', or 'milestone1_linear'")
        if len(self.accel_psd_ric_km2_s3) != 3 or any(float(v) < 0.0 for v in self.accel_psd_ric_km2_s3):
            raise ValueError("accel_psd_ric_km2_s3 must contain three non-negative floats")

    def build_teme_covariance(
        self,
        dt_seconds: float,
        pos_teme_km: np.ndarray,
        vel_teme_km_s: np.ndarray,
    ) -> np.ndarray:
        """Build 6x6 symmetric PSD process noise covariance Q_TEME(dt) over step dt_seconds."""
        dt = max(0.0, float(dt_seconds))
        if self.mode == "zero" or dt == 0.0:
            return np.zeros((6, 6), dtype=np.float64)

        if self.mode == "milestone1_linear":
            q_ric = SimulatedCovarianceModel(self.milestone1_profile).build_process_noise_ric(dt)
            return transform_cov_ric_to_teme(q_ric, pos_teme_km, vel_teme_km_s)

        # CWNA 6x6 block in RIC ordering [R, I, C, vR, vI, vC]
        dt2 = dt * dt
        dt3 = dt2 * dt
        q_ric = np.zeros((6, 6), dtype=np.float64)
        for idx, psd in enumerate(self.accel_psd_ric_km2_s3):
            s_val = float(psd)
            q_ric[idx, idx] = s_val * (dt3 / 3.0)
            q_ric[idx, idx + 3] = s_val * (dt2 / 2.0)
            q_ric[idx + 3, idx] = s_val * (dt2 / 2.0)
            q_ric[idx + 3, idx + 3] = s_val * dt

        q_r2t = ric_to_teme_matrix(pos_teme_km, vel_teme_km_s)
        t6 = np.zeros((6, 6), dtype=np.float64)
        t6[:3, :3] = q_r2t
        t6[3:, 3:] = q_r2t
        return _symmetrize(t6 @ q_ric @ t6.T)


def _propagate_state_and_cov(
    x_curr: np.ndarray,
    p_curr: np.ndarray,
    dt_seconds: float,
    propagator: UncertaintyPropagator,
    process_noise: ProcessNoiseConfig,
) -> tuple[np.ndarray, np.ndarray]:
    if abs(dt_seconds) < 1e-12:
        return x_curr.copy(), _symmetrize(p_curr.copy())
    x_next, phi = propagator.compute_stm(x_curr, dt_seconds)
    p_next = _symmetrize(phi @ p_curr @ phi.T)
    q_teme = process_noise.build_teme_covariance(dt_seconds, x_next[:3], x_next[3:])
    p_next = _symmetrize(p_next + q_teme)
    return x_next, p_next


def run_lidar_ekf(
    initial_state_teme: np.ndarray | list[float],
    initial_cov_teme: np.ndarray,
    t_anchor_utc: datetime,
    t_end_utc: datetime,
    observations: list[dict[str, Any]],
    lidar_config: SimulatedLidarConfig = SimulatedLidarConfig(),
    process_noise: ProcessNoiseConfig = ProcessNoiseConfig(),
) -> dict[str, Any]:
    """Run sequential Cowell+J2 EKF across time-ordered simulated LiDAR observations up to t_end_utc."""
    t_anchor = t_anchor_utc.astimezone(timezone.utc)
    t_end = t_end_utc.astimezone(timezone.utc)
    x_curr = np.asarray(initial_state_teme, dtype=np.float64).copy()
    p_curr = _symmetrize(np.asarray(initial_cov_teme, dtype=np.float64))
    propagator = UncertaintyPropagator()
    r_cov = lidar_config.measurement_covariance()
    eye6 = np.eye(6, dtype=np.float64)

    sorted_obs = sorted(observations, key=lambda item: item["timestamp_dt"])
    t_curr = t_anchor
    step_logs: list[dict[str, Any]] = []
    nis_series: list[float] = []

    for obs in sorted_obs:
        t_obs = obs["timestamp_dt"].astimezone(timezone.utc)
        if t_obs < t_curr - timedelta(microseconds=1) or t_obs > t_end + timedelta(microseconds=1):
            raise ValueError("Observation timestamp falls outside [t_curr, t_end_utc]")
        dt = (t_obs - t_curr).total_seconds()
        x_pred, p_pred = _propagate_state_and_cov(x_curr, p_curr, dt, propagator, process_noise)

        h_pred, h_jac, geom_meta = predict_lidar_measurement_and_jacobian(x_pred, t_obs, lidar_config)
        z_meas = np.asarray(obs["z_meas"], dtype=np.float64)
        nu = z_meas - h_pred
        if lidar_config.measurement_mode == "range_and_mount_angles":
            nu[1] = wrap_angle_rad(float(nu[1]))

        s_mat = _symmetrize(h_jac @ p_pred @ h_jac.T + r_cov)
        s_inv = np.linalg.inv(s_mat)
        nis = float(nu.T @ s_inv @ nu)
        k_gain = p_pred @ h_jac.T @ s_inv

        x_post = x_pred + k_gain @ nu
        i_kh = eye6 - k_gain @ h_jac
        p_post = _symmetrize(i_kh @ p_pred @ i_kh.T + k_gain @ r_cov @ k_gain.T)

        m_pred = cov_6x6_metrics(p_pred)
        m_post = cov_6x6_metrics(p_post)
        if not m_post["is_psd"]:
            raise RuntimeError(f"EKF posterior covariance lost PSD at {t_obs.isoformat()}: min_eig={m_post['min_eigenvalue']}")

        # Range-direction uncertainty before and after scalar range update
        u_pos = h_jac[0, :3]
        u_norm = float(np.linalg.norm(u_pos))
        u_hat = u_pos / u_norm if u_norm > 0 else np.array([1.0, 0.0, 0.0])
        los_sigma_pre_km = math.sqrt(max(0.0, float(u_hat.T @ p_pred[:3, :3] @ u_hat)))
        los_sigma_post_km = math.sqrt(max(0.0, float(u_hat.T @ p_post[:3, :3] @ u_hat)))

        step_logs.append({
            "timestamp_utc": t_obs.isoformat().replace("+00:00", "Z"),
            "offset_seconds": (t_obs - t_anchor).total_seconds(),
            "azimuth_deg": geom_meta["azimuth_deg"],
            "elevation_deg": geom_meta["elevation_deg"],
            "nis": nis,
            "innovation": [float(v) for v in nu],
            "prior_pos_rss_km": m_pred["pos_rss_sigma_km"],
            "posterior_pos_rss_km": m_post["pos_rss_sigma_km"],
            "los_sigma_pre_km": los_sigma_pre_km,
            "los_sigma_post_km": los_sigma_post_km,
            "posterior_min_eigenvalue": m_post["min_eigenvalue"],
            "posterior_symmetry_error": m_post["symmetry_max_error"],
            "posterior_is_psd": m_post["is_psd"],
        })
        nis_series.append(nis)
        x_curr = x_post
        p_curr = p_post
        t_curr = t_obs

    # Final propagation from last observation to t_end_utc (TCA)
    rem_dt = (t_end - t_curr).total_seconds()
    x_final, p_final = _propagate_state_and_cov(x_curr, p_curr, rem_dt, propagator, process_noise)
    final_metrics_teme = cov_6x6_metrics(p_final)
    p_final_ric = transform_cov_teme_to_ric(p_final, x_final[:3], x_final[3:])
    final_metrics_ric = cov_6x6_metrics(p_final_ric)

    return {
        "simulation_label": SIMULATED_LABEL,
        "process_noise_mode": process_noise.mode,
        "measurement_mode": lidar_config.measurement_mode,
        "measurement_dof": lidar_config.measurement_dim,
        "updates_processed": len(step_logs),
        "nis_series": nis_series,
        "mean_nis": float(np.mean(nis_series)) if nis_series else None,
        "step_logs": step_logs,
        "final_state_teme": x_final,
        "final_cov_teme": p_final,
        "final_cov_ric": p_final_ric,
        "final_metrics_teme": final_metrics_teme,
        "final_metrics_ric": final_metrics_ric,
    }


def _extract_ric_sigmas(cov_ric: np.ndarray) -> dict[str, list[float]]:
    pos_sig = [math.sqrt(max(0.0, float(cov_ric[i, i]))) for i in range(3)]
    vel_sig = [math.sqrt(max(0.0, float(cov_ric[i + 3, i + 3]))) for i in range(3)]
    return {"pos_ric_sigma_km": pos_sig, "vel_ric_sigma_km_s": vel_sig}


def run_stage2b_lidar_experiment(
    scenario: dict[str, Any] | None = None,
    records: list[dict[str, Any]] | None = None,
    target_object: str = "object_a",
    arc_minutes: float = DEFAULT_RETASKING_ARC_MINUTES,
    cadence_seconds: float = 10.0,
    covariance_profile: str = "baseline",
    lidar_config: SimulatedLidarConfig = SimulatedLidarConfig(),
    process_noise: ProcessNoiseConfig = ProcessNoiseConfig(),
    seed: int = 42,
    sample_initial_error: bool = True,
    max_observations: int | None = None,
    exclude_final_epoch: bool = True,
) -> dict[str, Any]:
    """Run an end-to-end Stage 2B simulated LiDAR visibility + Joseph-EKF experiment at TCA."""
    if target_object not in ("object_a", "object_b"):
        raise ValueError("target_object must be 'object_a' or 'object_b'")
    if scenario is None:
        if records is None:
            records = load_catalogue()
        scenario = select_crossing_scenario(records, DEFAULT_SCENARIO_NORADS, DEFAULT_SCREEN_START_UTC, hours=4.0)

    rec = scenario["record_a"] if target_object == "object_a" else scenario["record_b"]
    tca_utc = datetime.fromisoformat(scenario["event"]["tca_utc"].replace("Z", "+00:00")).astimezone(timezone.utc)
    arc_seconds = float(arc_minutes) * 60.0
    t_anchor = tca_utc - timedelta(seconds=arc_seconds)

    n_steps = int(round(arc_seconds / float(cadence_seconds))) + 1
    offset_seconds = np.linspace(0.0, arc_seconds, n_steps, dtype=np.float64)
    timestamps_utc = [t_anchor + timedelta(seconds=float(dt)) for dt in offset_seconds]

    sat = initialize_satellite(rec)
    p_anc, v_anc, _ = propagate_satrec(sat, t_anchor)
    x0_nom = np.array(p_anc + v_anc, dtype=np.float64)
    age_hours = max(0.0, (t_anchor - parse_epoch(rec["EPOCH"])).total_seconds() / 3600.0)

    cov_model = SimulatedCovarianceModel(profile=covariance_profile)
    p0_teme = cov_model.build_teme_covariance(x0_nom[:3], x0_nom[3:], age_hours=age_hours)

    rng = np.random.default_rng(int(seed))
    dx0 = _sample_gaussian_from_cov(rng, p0_teme) if sample_initial_error else np.zeros(6, dtype=np.float64)
    x0_true = x0_nom + dx0
    states_true = propagate_cowell_j2_grid(x0_true, offset_seconds)

    obs_timestamps = timestamps_utc[:-1] if exclude_final_epoch else timestamps_utc
    obs_states_true = states_true[:-1] if exclude_final_epoch else states_true

    vis_report = compute_visibility_windows(obs_timestamps, obs_states_true[:, :3], lidar_config.station)
    obs_bundle = generate_simulated_lidar_observations(
        obs_timestamps,
        obs_states_true,
        config=lidar_config,
        seed=int(seed) + 100000,
        include_noise=True,
        max_observations=max_observations,
    )
    lt_error = quantify_light_time_error(obs_timestamps, obs_states_true, station=lidar_config.station, visible_only=True)

    # Prior baseline at TCA (0 observations, using identical ProcessNoiseConfig over full arc)
    prior_res = run_lidar_ekf(
        initial_state_teme=x0_nom,
        initial_cov_teme=p0_teme,
        t_anchor_utc=t_anchor,
        t_end_utc=tca_utc,
        observations=[],
        lidar_config=lidar_config,
        process_noise=process_noise,
    )
    # Posterior EKF with visible LiDAR observations
    post_res = run_lidar_ekf(
        initial_state_teme=x0_nom,
        initial_cov_teme=p0_teme,
        t_anchor_utc=t_anchor,
        t_end_utc=tca_utc,
        observations=obs_bundle["observations"],
        lidar_config=lidar_config,
        process_noise=process_noise,
    )

    miss_vec = np.array(scenario["event"]["relative_position_teme_km"], dtype=np.float64)
    miss_norm = float(np.linalg.norm(miss_vec))
    u_miss = miss_vec / miss_norm if miss_norm > 0 else np.array([1.0, 0.0, 0.0])

    sigma_miss_prior = math.sqrt(max(0.0, float(u_miss.T @ prior_res["final_cov_teme"][:3, :3] @ u_miss)))
    sigma_miss_post = math.sqrt(max(0.0, float(u_miss.T @ post_res["final_cov_teme"][:3, :3] @ u_miss)))
    det_prior = max(1e-30, float(np.linalg.det(prior_res["final_cov_teme"][:3, :3])))
    det_post = max(1e-30, float(np.linalg.det(post_res["final_cov_teme"][:3, :3])))

    x_true_tca = states_true[-1]
    err_prior_pos_km = float(np.linalg.norm(prior_res["final_state_teme"][:3] - x_true_tca[:3]))
    err_post_pos_km = float(np.linalg.norm(post_res["final_state_teme"][:3] - x_true_tca[:3]))

    return {
        "simulation_label": SIMULATED_LABEL,
        "operational_observations": False,
        "collision_probability_valid": False,
        "disclaimer": (
            "SIMULATED LiDAR observations, SIMULATED_BASELINE_COVARIANCE, and UTC/GMST Earth rotation "
            "(omitting UT1-UTC, polar motion, and tropospheric delay). Not operational tracking or Pc."
        ),
        "scenario": {
            "norad_pair": [int(scenario["record_a"]["NORAD_CAT_ID"]), int(scenario["record_b"]["NORAD_CAT_ID"])],
            "target_object": target_object,
            "target_norad_id": int(rec["NORAD_CAT_ID"]),
            "t_anchor_utc": t_anchor.isoformat().replace("+00:00", "Z"),
            "tca_utc": scenario["event"]["tca_utc"],
            "arc_minutes": float(arc_minutes),
            "cadence_seconds": float(cadence_seconds),
            "seed": int(seed),
            "sample_initial_error": bool(sample_initial_error),
        },
        "sensor_and_frames": {
            "station": lidar_config.station.name,
            "lat_lon_alt": [lidar_config.station.latitude_deg, lidar_config.station.longitude_deg, lidar_config.station.altitude_km],
            "min_elevation_deg": lidar_config.station.min_elevation_deg,
            "measurement_mode": lidar_config.measurement_mode,
            "light_time_mode": lidar_config.light_time_mode,
            "timestamp_ref": lidar_config.timestamp_ref,
            "range_sigma_km": lidar_config.range_sigma_km,
            "noise_assumption_label": lidar_config.noise_assumption_label,
            "frame_rotation_note": "TEME->PEF via sgp4.propagation.gstime(UTC); omits UT1-UTC and polar motion.",
            "process_noise_mode": process_noise.mode,
            "accel_psd_ric_km2_s3": list(process_noise.accel_psd_ric_km2_s3) if process_noise.mode == "cwna_ric" else None,
        },
        "visibility": {
            "visible_count": vis_report["visible_count"],
            "windows": vis_report["windows"],
        },
        "light_time_quantification": lt_error,
        "ekf_summary": {
            "updates_processed": post_res["updates_processed"],
            "mean_nis": post_res["mean_nis"],
            "nis_series": post_res["nis_series"],
            "prior_tca_pos_rss_km": prior_res["final_metrics_teme"]["pos_rss_sigma_km"],
            "posterior_tca_pos_rss_km": post_res["final_metrics_teme"]["pos_rss_sigma_km"],
            "prior_tca_vel_rss_km_s": prior_res["final_metrics_teme"]["vel_rss_sigma_km_s"],
            "posterior_tca_vel_rss_km_s": post_res["final_metrics_teme"]["vel_rss_sigma_km_s"],
            "prior_tca_ric": _extract_ric_sigmas(prior_res["final_cov_ric"]),
            "posterior_tca_ric": _extract_ric_sigmas(post_res["final_cov_ric"]),
            "sigma_along_miss_prior_km": sigma_miss_prior,
            "sigma_along_miss_posterior_km": sigma_miss_post,
            "pos_3d_volume_ratio_post_over_prior": math.sqrt(det_post / det_prior),
            "prior_truth_pos_error_tca_km": err_prior_pos_km,
            "posterior_truth_pos_error_tca_km": err_post_pos_km,
            "posterior_is_psd": post_res["final_metrics_teme"]["is_psd"],
            "posterior_min_eigenvalue": post_res["final_metrics_teme"]["min_eigenvalue"],
            "posterior_symmetry_error": post_res["final_metrics_teme"]["symmetry_max_error"],
        },
        "step_logs": post_res["step_logs"],
    }


def run_ekf_monte_carlo_whitening(
    scenario: dict[str, Any] | None = None,
    records: list[dict[str, Any]] | None = None,
    target_object: str = "object_a",
    n_trials: int = 30,
    base_seed: int = 40000,
    cadence_seconds: float = 10.0,
    lidar_config: SimulatedLidarConfig = SimulatedLidarConfig(),
    process_noise: ProcessNoiseConfig = ProcessNoiseConfig(),
) -> dict[str, Any]:
    """Evaluate EKF innovation calibration (mean NIS ~ dof) and whitening across seeded null trials."""
    if scenario is None:
        if records is None:
            records = load_catalogue()
        scenario = select_crossing_scenario(records, DEFAULT_SCENARIO_NORADS, DEFAULT_SCREEN_START_UTC, hours=4.0)

    all_nis: list[float] = []
    lag1_corrs: list[float] = []
    pos_rss_ratios: list[float] = []
    miss_sigma_ratios: list[float] = []

    for idx in range(int(n_trials)):
        res = run_stage2b_lidar_experiment(
            scenario=scenario,
            target_object=target_object,
            cadence_seconds=cadence_seconds,
            lidar_config=lidar_config,
            process_noise=process_noise,
            seed=int(base_seed) + idx,
            sample_initial_error=True,
        )
        nis_seq = np.asarray(res["ekf_summary"]["nis_series"], dtype=np.float64)
        all_nis.extend(nis_seq.tolist())
        if len(nis_seq) > 3 and float(np.std(nis_seq[:-1])) > 1e-12 and float(np.std(nis_seq[1:])) > 1e-12:
            lag1_corrs.append(float(np.corrcoef(nis_seq[:-1], nis_seq[1:])[0, 1]))
        es = res["ekf_summary"]
        pos_rss_ratios.append(es["posterior_tca_pos_rss_km"] / es["prior_tca_pos_rss_km"])
        miss_sigma_ratios.append(es["sigma_along_miss_posterior_km"] / es["sigma_along_miss_prior_km"])

    return {
        "simulation_label": SIMULATED_LABEL,
        "n_trials": int(n_trials),
        "measurement_mode": lidar_config.measurement_mode,
        "measurement_dof": lidar_config.measurement_dim,
        "process_noise_mode": process_noise.mode,
        "expected_mean_nis": float(lidar_config.measurement_dim),
        "empirical_mean_nis": float(np.mean(all_nis)),
        "empirical_std_nis": float(np.std(all_nis, ddof=1)),
        "mean_within_trial_lag1_nis_autocorr": float(np.mean(lag1_corrs)) if lag1_corrs else 0.0,
        "mean_tca_pos_rss_ratio": float(np.mean(pos_rss_ratios)),
        "mean_tca_miss_sigma_ratio": float(np.mean(miss_sigma_ratios)),
    }
