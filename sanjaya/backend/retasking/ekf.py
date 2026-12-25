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
from backend.retasking.association import (
    associate_and_gate_observation,
    validate_and_sort_observations,
    validate_covariance_matrix,
)
from backend.retasking.frames import ALMATY_STATION, TERMINATOR_OPTICAL_STATION, compute_visibility_windows
from backend.retasking.lidar import (
    SimulatedLidarConfig,
    generate_simulated_lidar_observations,
    predict_lidar_measurement_and_jacobian,
    quantify_light_time_error,
    wrap_angle_rad,
)
from backend.retasking.optical import SimulatedOpticalConfig
from backend.retasking.radar import SimulatedRadarConfig
from backend.retasking.sensors import (
    SensorConfig,
    generate_multisensor_observations,
    sensor_metadata,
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
        "estimator": "ekf",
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


def run_multisensor_ekf(
    initial_state_teme: np.ndarray | list[float],
    initial_cov_teme: np.ndarray | list[list[float]],
    t_anchor_utc: datetime,
    t_end_utc: datetime,
    observations: list[dict[str, Any]],
    default_configs: dict[str, SensorConfig] | None = None,
    process_noise: ProcessNoiseConfig = ProcessNoiseConfig(),
    sort_observations: bool = True,
    enable_chi2_gating: bool = False,
    gate_alpha: float = 0.001,
) -> dict[str, Any]:
    """Run sequential continuous-discrete Joseph-form EKF over Optical, Radar, and LiDAR streams."""
    x_curr = np.asarray(initial_state_teme, dtype=np.float64).copy()
    if x_curr.shape != (6,) or not np.all(np.isfinite(x_curr)):
        raise ValueError("initial_state_teme must have shape (6,) with finite entries")

    p_ok, p_valid, p_reason = validate_covariance_matrix(initial_cov_teme, 6, require_strict_pd=False)
    if not p_ok or p_valid is None:
        raise ValueError(f"Invalid initial_cov_teme: {p_reason}")
    p_curr = p_valid.copy()

    t_anchor = t_anchor_utc.astimezone(timezone.utc)
    t_end = t_end_utc.astimezone(timezone.utc)
    if t_end < t_anchor:
        raise ValueError("t_end_utc must be >= t_anchor_utc")

    propagator = UncertaintyPropagator()
    t_curr = t_anchor
    eye6 = np.eye(6, dtype=np.float64)

    ordered_obs, rejected_obs = validate_and_sort_observations(
        observations=observations,
        t_anchor_utc=t_anchor,
        t_end_utc=t_end,
        default_configs=default_configs,
        allow_out_of_order_sorting=sort_observations,
    )

    step_logs: list[dict[str, Any]] = []
    gated_obs: list[dict[str, Any]] = []
    nis_series: list[float] = []
    normalized_nis_series: list[float] = []
    nis_by_sensor: dict[str, list[float]] = {}
    normalized_nis_by_sensor: dict[str, list[float]] = {}
    dof_by_sensor: dict[str, int] = {}
    updates_by_sensor: dict[str, int] = {}
    total_measurement_dof = 0

    for obs in ordered_obs:
        t_obs = obs["timestamp_dt"]
        dt = (t_obs - t_curr).total_seconds()
        x_pred, p_pred = _propagate_state_and_cov(x_curr, p_curr, dt, propagator, process_noise)

        try:
            assoc = associate_and_gate_observation(
                x_pred=x_pred,
                p_pred=p_pred,
                obs_record=obs,
                default_configs=default_configs,
                gate_alpha=gate_alpha,
            )
        except (ValueError, RuntimeError) as exc:
            rejected_obs.append({
                "index": obs.get("_orig_index"),
                "sensor_id": obs.get("sensor_id"),
                "sensor_type": obs.get("sensor_type"),
                "timestamp_utc": obs.get("timestamp_utc"),
                "reason": f"ASSOCIATION_ERROR: {exc}",
            })
            x_curr = x_pred
            p_curr = p_pred
            t_curr = t_obs
            continue

        if enable_chi2_gating and not assoc["accepted"]:
            gated_obs.append({
                "observation_id": obs.get("observation_id"),
                "sensor_id": obs["sensor_id"],
                "sensor_type": obs["sensor_type"],
                "timestamp_utc": obs["timestamp_utc"],
                "measurement_dim": int(assoc["dof"]),
                "innovation": [float(v) for v in assoc["innovation"]],
                "innovation_covariance": [[float(v) for v in row] for row in assoc["s_mat"]],
                "nis": float(assoc["nis"]),
                "normalized_nis": float(assoc["nis"] / assoc["dof"]),
                "chi2_threshold": float(assoc["chi2_threshold"]),
                "reason": "CHI2_GATE_REJECTED",
            })
            x_curr = x_pred
            p_curr = p_pred
            t_curr = t_obs
            continue

        h_jac = assoc["h_jac"]
        nu = assoc["innovation"]
        s_mat = assoc["s_mat"]
        r_cov = assoc["r_cov"]
        nis = float(assoc["nis"])

        # Numerically stable Kalman gain via linear solve on symmetric positive-definite S
        k_gain = np.linalg.solve(s_mat, h_jac @ p_pred).T
        x_post = x_pred + k_gain @ nu
        i_kh = eye6 - k_gain @ h_jac
        p_post = _symmetrize(i_kh @ p_pred @ i_kh.T + k_gain @ r_cov @ k_gain.T)

        m_pred = cov_6x6_metrics(p_pred)
        m_post = cov_6x6_metrics(p_post)
        if not m_post["is_psd"]:
            raise RuntimeError(
                f"Multi-sensor EKF posterior covariance lost PSD at {obs['timestamp_utc']}: "
                f"min_eig={m_post['min_eigenvalue']}"
            )

        stype = obs["sensor_type"]
        sid = obs["sensor_id"]
        dof = int(assoc["dof"])
        norm_nis = float(nis / dof) if dof > 0 else float("nan")
        updates_by_sensor[stype] = updates_by_sensor.get(stype, 0) + 1
        dof_by_sensor[stype] = dof_by_sensor.get(stype, 0) + dof
        total_measurement_dof += dof
        nis_by_sensor.setdefault(stype, []).append(nis)
        normalized_nis_by_sensor.setdefault(stype, []).append(norm_nis)
        nis_series.append(nis)
        normalized_nis_series.append(norm_nis)

        geom = assoc["geom_meta"]
        pos_delta_km = float(np.linalg.norm(x_post[:3] - x_pred[:3]))
        vel_delta_km_s = float(np.linalg.norm(x_post[3:] - x_pred[3:]))
        step_logs.append({
            "observation_id": obs.get("observation_id"),
            "sensor_id": sid,
            "sensor_type": stype,
            "estimator": "ekf",
            "frame": obs.get("frame"),
            "units": obs.get("units"),
            "simulation_label": obs.get("simulation_label", SIMULATED_LABEL),
            "timestamp_utc": obs["timestamp_utc"],
            "offset_seconds": (t_obs - t_anchor).total_seconds(),
            "measurement_dim": dof,
            "z_meas": [float(v) for v in obs["z_meas"]],
            "h_pred": [float(v) for v in assoc["h_pred"]],
            "innovation": [float(v) for v in nu],
            "innovation_covariance": [[float(v) for v in row] for row in s_mat],
            "nis": nis,
            "normalized_nis": norm_nis,
            "chi2_threshold": float(assoc["chi2_threshold"]),
            "gated_accepted": bool(assoc["accepted"]),
            "azimuth_deg": geom.get("azimuth_deg"),
            "elevation_deg": geom.get("elevation_deg"),
            "pointing_range_km": geom.get("pointing_range_km"),
            "snr_db": geom.get("snr_db"),
            "prior_pos_rss_km": m_pred["pos_rss_sigma_km"],
            "posterior_pos_rss_km": m_post["pos_rss_sigma_km"],
            "prior_vel_rss_km_s": m_pred["vel_rss_sigma_km_s"],
            "posterior_vel_rss_km_s": m_post["vel_rss_sigma_km_s"],
            "pos_state_delta_km": pos_delta_km,
            "vel_state_delta_km_s": vel_delta_km_s,
            "posterior_min_eigenvalue": m_post["min_eigenvalue"],
            "posterior_symmetry_error": m_post["symmetry_max_error"],
            "posterior_is_psd": m_post["is_psd"],
        })
        x_curr = x_post
        p_curr = p_post
        t_curr = t_obs

    rem_dt = (t_end - t_curr).total_seconds()
    x_final, p_final = _propagate_state_and_cov(x_curr, p_curr, rem_dt, propagator, process_noise)
    final_metrics_teme = cov_6x6_metrics(p_final)
    p_final_ric = transform_cov_teme_to_ric(p_final, x_final[:3], x_final[3:])
    final_metrics_ric = cov_6x6_metrics(p_final_ric)

    return {
        "simulation_label": SIMULATED_LABEL,
        "estimator": "ekf",
        "process_noise_mode": process_noise.mode,
        "updates_processed": len(step_logs),
        "updates_by_sensor": updates_by_sensor,
        "rejected_count": len(rejected_obs),
        "rejected_observations": rejected_obs,
        "gated_count": len(gated_obs),
        "gated_observations": gated_obs,
        "nis_series": nis_series,
        "normalized_nis_series": normalized_nis_series,
        "mean_nis": float(np.mean(nis_series)) if nis_series else None,
        "mean_normalized_nis": float(np.mean(normalized_nis_series)) if normalized_nis_series else None,
        "expected_normalized_nis": 1.0,
        "total_measurement_dof": int(total_measurement_dof),
        "dof_by_sensor": dof_by_sensor,
        "mean_nis_by_sensor": {k: float(np.mean(v)) for k, v in nis_by_sensor.items() if v},
        "mean_normalized_nis_by_sensor": {k: float(np.mean(v)) for k, v in normalized_nis_by_sensor.items() if v},
        "step_logs": step_logs,
        "final_state_teme": x_final,
        "final_cov_teme": p_final,
        "final_cov_ric": p_final_ric,
        "final_metrics_teme": final_metrics_teme,
        "final_metrics_ric": final_metrics_ric,
    }


def run_multisensor_fusion_comparison(
    scenario: dict[str, Any] | None = None,
    records: list[dict[str, Any]] | None = None,
    target_object: str = "object_b",
    arc_minutes: float = DEFAULT_RETASKING_ARC_MINUTES,
    cadence_seconds: float = 30.0,
    covariance_profile: str = "baseline",
    optical_config: SimulatedOpticalConfig | None = None,
    radar_config: SimulatedRadarConfig | None = None,
    lidar_config: SimulatedLidarConfig | None = None,
    process_noise: ProcessNoiseConfig = ProcessNoiseConfig(),
    seed: int = 72000,
    sample_initial_error: bool = True,
    enable_chi2_gating: bool = False,
    exclude_final_epoch: bool = True,
) -> dict[str, Any]:
    """Compare Prior vs single-sensor vs fused Optical + Radar + LiDAR EKF estimates against truth."""
    if target_object not in ("object_a", "object_b"):
        raise ValueError("target_object must be 'object_a' or 'object_b'")
    if scenario is None:
        if records is None:
            records = load_catalogue()
        scenario = select_crossing_scenario(records, DEFAULT_SCENARIO_NORADS, DEFAULT_SCREEN_START_UTC, hours=4.0)

    opt_cfg = optical_config or SimulatedOpticalConfig(
        sensor_id="TERMINATOR_OPTICAL_SIM",
        station=TERMINATOR_OPTICAL_STATION,
    )
    rad_cfg = radar_config or SimulatedRadarConfig(
        sensor_id="ALMATY_RADAR_SIM",
        station=ALMATY_STATION,
    )
    lid_cfg = lidar_config or SimulatedLidarConfig(station=ALMATY_STATION)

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
    x_true_tca = states_true[-1]

    obs_timestamps = timestamps_utc[:-1] if exclude_final_epoch else timestamps_utc
    obs_states_true = states_true[:-1] if exclude_final_epoch else states_true

    obs_bundle = generate_multisensor_observations(
        timestamps_utc=obs_timestamps,
        truth_states_teme=obs_states_true,
        configs=(opt_cfg, rad_cfg, lid_cfg),
        seed=int(seed) + 100000,
        include_noise=True,
    )
    all_obs = obs_bundle["observations"]

    subsets: list[tuple[str, set[str]]] = [
        ("PRIOR", set()),
        ("OPTICAL_ONLY", {"optical"}),
        ("RADAR_ONLY", {"radar"}),
        ("LIDAR_ONLY", {"lidar"}),
        ("OPTICAL_RADAR", {"optical", "radar"}),
        ("OPTICAL_RADAR_LIDAR", {"optical", "radar", "lidar"}),
    ]

    miss_vec = np.array(scenario["event"]["relative_position_teme_km"], dtype=np.float64)
    miss_norm = float(np.linalg.norm(miss_vec))
    u_miss = miss_vec / miss_norm if miss_norm > 0 else np.array([1.0, 0.0, 0.0], dtype=np.float64)

    runs: dict[str, dict[str, Any]] = {}
    for label, allowed_types in subsets:
        sub_obs = [o for o in all_obs if o["sensor_type"] in allowed_types]
        ekf_res = run_multisensor_ekf(
            initial_state_teme=x0_nom,
            initial_cov_teme=p0_teme,
            t_anchor_utc=t_anchor,
            t_end_utc=tca_utc,
            observations=sub_obs,
            process_noise=process_noise,
            sort_observations=True,
            enable_chi2_gating=enable_chi2_gating,
        )
        x_fin = ekf_res["final_state_teme"]
        p_fin = ekf_res["final_cov_teme"]
        pos_err_km = float(np.linalg.norm(x_fin[:3] - x_true_tca[:3]))
        vel_err_km_s = float(np.linalg.norm(x_fin[3:] - x_true_tca[3:]))
        sigma_miss_km = math.sqrt(max(0.0, float(u_miss.T @ p_fin[:3, :3] @ u_miss)))
        det_pos = max(1e-30, float(np.linalg.det(p_fin[:3, :3])))
        runs[label] = {
            "mode": label,
            "sensors_enabled": sorted(allowed_types),
            "updates_processed": ekf_res["updates_processed"],
            "updates_by_sensor": ekf_res["updates_by_sensor"],
            "total_measurement_dof": int(ekf_res["total_measurement_dof"]),
            "dof_by_sensor": dict(ekf_res["dof_by_sensor"]),
            "mean_nis": round(ekf_res["mean_nis"], 6) if ekf_res["mean_nis"] is not None else None,
            "mean_normalized_nis": round(ekf_res["mean_normalized_nis"], 6) if ekf_res["mean_normalized_nis"] is not None else None,
            "expected_normalized_nis": 1.0,
            "mean_nis_by_sensor": {k: round(v, 6) for k, v in ekf_res["mean_nis_by_sensor"].items()},
            "mean_normalized_nis_by_sensor": {
                k: round(v, 6) for k, v in ekf_res["mean_normalized_nis_by_sensor"].items()
            },
            "tca_pos_error_km": round(pos_err_km, 6),
            "tca_vel_error_km_s": round(vel_err_km_s, 8),
            "tca_pos_rss_sigma_km": round(float(ekf_res["final_metrics_teme"]["pos_rss_sigma_km"]), 6),
            "tca_vel_rss_sigma_km_s": round(float(ekf_res["final_metrics_teme"]["vel_rss_sigma_km_s"]), 8),
            "sigma_along_miss_km": round(sigma_miss_km, 6),
            "pos_cov_det_sqrt_km3": float(math.sqrt(det_pos)),
            "ric_sigmas": _extract_ric_sigmas(ekf_res["final_cov_ric"]),
            "posterior_is_psd": bool(ekf_res["final_metrics_teme"]["is_psd"]),
            "posterior_min_eigenvalue": float(ekf_res["final_metrics_teme"]["min_eigenvalue"]),
            "gated_count": ekf_res["gated_count"],
            "step_logs": ekf_res["step_logs"],
        }

    return {
        "simulation_label": SIMULATED_LABEL,
        "evaluation_truth_used": True,
        "operational_observations": False,
        "collision_probability_valid": False,
        "target_object": target_object,
        "target_norad_id": int(rec["NORAD_CAT_ID"]),
        "t_anchor_utc": t_anchor.isoformat().replace("+00:00", "Z"),
        "tca_utc": scenario["event"]["tca_utc"],
        "arc_minutes": float(arc_minutes),
        "cadence_seconds": float(cadence_seconds),
        "seed": int(seed),
        "sensor_configs": {
            "optical": sensor_metadata(opt_cfg),
            "radar": sensor_metadata(rad_cfg),
            "lidar": sensor_metadata(lid_cfg),
        },
        "sensor_availability": obs_bundle["sensor_summaries"],
        "runs": runs,
    }
