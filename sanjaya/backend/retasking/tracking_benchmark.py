"""Deterministic Multi-Object Observation Association & Tracking Benchmark.

SCIENTIFIC & PROVENANCE BOUNDARIES:
- Truth trajectories, true object-to-observation assignments, and outlier/clutter injection
  labels exist strictly inside this simulator/evaluator and are NEVER passed into
  MultiTargetTracker or statistical association algorithms.
- Tests challenging geometries: crossing pairs, similar angular direction with different range,
  Optical -> Radar -> LiDAR sensor handoffs, temporary outages, missed detections, and outliers.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any, Sequence

import numpy as np

from backend.orbital.propagator import load_catalogue, parse_epoch
from backend.retasking.anomaly import _sample_gaussian_from_cov, propagate_cowell_j2_grid
from backend.retasking.ekf import ProcessNoiseConfig, _propagate_state_and_cov
from backend.retasking.frames import ALMATY_STATION, TERMINATOR_OPTICAL_STATION
from backend.retasking.lidar import SimulatedLidarConfig
from backend.retasking.optical import SimulatedOpticalConfig
from backend.retasking.radar import SimulatedRadarConfig
from backend.retasking.scenario import (
    DEFAULT_RETASKING_ARC_MINUTES,
    DEFAULT_SCENARIO_NORADS,
    DEFAULT_SCREEN_START_UTC,
    load_retasking_reference_pair,
    select_crossing_scenario,
)
from backend.retasking.sensors import (
    SensorConfig,
    generate_multisensor_observations,
    normalize_observation_provenance,
)
from backend.retasking.tracking import (
    ASSOCIATION_STRATEGIES,
    MultiTargetTracker,
    TrackManagementConfig,
)
from backend.retasking.uncertainty import SimulatedCovarianceModel, UncertaintyPropagator
from backend.screening.conjunction import initialize_satellite, propagate_satrec


def build_multi_object_tracking_scenario(
    *,
    scenario: dict[str, Any] | None = None,
    seed: int = 75000,
    cadence_seconds: float = 30.0,
    arc_minutes: float = DEFAULT_RETASKING_ARC_MINUTES,
    covariance_profile: str = "baseline",
    sample_initial_error: bool = True,
    optical_station_mode: str = "terminator",
    include_range_ambiguity_object: bool = True,
    include_unseeded_new_object: bool = True,
    include_outliers: bool = True,
    sensor_outage_mode: str = "none",  # none | optical_eclipse | radar_dropout | partial_radar_outage
    missed_detection_prob: float = 0.0,
    noise_scale: float = 1.0,
) -> dict[str, Any]:
    """Generate unlabelled SIMULATED multi-sensor observations across multiple orbital geometries."""
    if scenario is None:
        try:
            records = load_retasking_reference_pair()
        except Exception:
            records = load_catalogue()
        scenario = select_crossing_scenario(records, DEFAULT_SCENARIO_NORADS, DEFAULT_SCREEN_START_UTC, hours=4.0)

    tca_utc = datetime.fromisoformat(scenario["event"]["tca_utc"].replace("Z", "+00:00")).astimezone(timezone.utc)
    arc_seconds = float(arc_minutes) * 60.0
    t_anchor = tca_utc - timedelta(seconds=arc_seconds)
    n_steps = int(round(arc_seconds / float(cadence_seconds))) + 1
    offsets = np.linspace(0.0, arc_seconds, n_steps, dtype=np.float64)
    timestamps = [t_anchor + timedelta(seconds=float(dt)) for dt in offsets]

    cov_model = SimulatedCovarianceModel(profile=covariance_profile)
    rng = np.random.default_rng(int(seed))

    # Build nominal initial states & covariances for catalog objects + challenging synthetic neighbor
    base_specs: list[dict[str, Any]] = []
    for key, rec_key in (("object_a", "record_a"), ("object_b", "record_b")):
        rec = scenario[rec_key]
        sat = initialize_satellite(rec)
        p_anc, v_anc, _ = propagate_satrec(sat, t_anchor)
        x0_nom = np.array(p_anc + v_anc, dtype=np.float64)
        age_h = max(0.0, (t_anchor - parse_epoch(rec["EPOCH"])).total_seconds() / 3600.0)
        p0 = cov_model.build_teme_covariance(x0_nom[:3], x0_nom[3:], age_hours=age_h)
        base_specs.append({
            "object_id": key,
            "norad_id": int(rec["NORAD_CAT_ID"]),
            "object_name": rec.get("OBJECT_NAME"),
            "seeded": True,
            "x0_nom": x0_nom,
            "p0_teme": p0,
        })

    if include_range_ambiguity_object:
        # Radial/range-separated companion along near-identical Almaty angular LOS (~+180 km radial offset, ~0.12 km/s cross-track)
        xb_nom = base_specs[1]["x0_nom"]
        u_rad = xb_nom[:3] / max(1e-6, float(np.linalg.norm(xb_nom[:3])))
        dx_amb = np.concatenate((180.0 * u_rad, np.array([0.08, -0.05, 0.04], dtype=np.float64)))
        x0_c = xb_nom + dx_amb
        p0_c = cov_model.build_teme_covariance(x0_c[:3], x0_c[3:], age_hours=12.0)
        base_specs.append({
            "object_id": "object_c_range_sep",
            "norad_id": None,
            "object_name": "SIM_RANGE_AMBIGUOUS_TARGET",
            "seeded": True,
            "x0_nom": x0_c,
            "p0_teme": p0_c,
        })

    if include_unseeded_new_object:
        # Unseeded intruder detected cleanly by Radar 4D over Almaty to validate tentative -> confirmed initiation
        xa_nom = base_specs[0]["x0_nom"]
        x0_d = xa_nom + np.array([45.0, -35.0, 28.0, -0.06, 0.07, -0.03], dtype=np.float64)
        p0_d = cov_model.build_teme_covariance(x0_d[:3], x0_d[3:], age_hours=12.0)
        base_specs.append({
            "object_id": "object_d_unseeded",
            "norad_id": None,
            "object_name": "UNCATALOGUED_SIM_INTRUDER",
            "seeded": False,
            "x0_nom": x0_d,
            "p0_teme": p0_d,
        })

    opt_station = TERMINATOR_OPTICAL_STATION if optical_station_mode == "terminator" else ALMATY_STATION
    opt_cfg = SimulatedOpticalConfig(
        sensor_id="TERMINATOR_OPTICAL_SIM" if optical_station_mode == "terminator" else "ALMATY_OPTICAL_SIM",
        station=opt_station,
        angle_sigma_arcsec=15.0 * float(noise_scale),
        enforce_sunlit_target=(sensor_outage_mode != "none" or optical_station_mode == "terminator"),
    )
    rad2_cfg = SimulatedRadarConfig(
        sensor_id="ALMATY_RADAR_SIM",
        station=ALMATY_STATION,
        measurement_mode="range_range_rate",
        range_sigma_km=0.025 * float(noise_scale),
        range_rate_sigma_km_s=0.0005 * float(noise_scale),
    )
    rad4_cfg = SimulatedRadarConfig(
        sensor_id="ALMATY_TRACK_RADAR_4D_SIM",
        station=ALMATY_STATION,
        measurement_mode="range_rate_angles",
        range_sigma_km=0.025 * float(noise_scale),
        range_rate_sigma_km_s=0.0005 * float(noise_scale),
        angle_sigma_deg=0.05 * float(noise_scale),
    )
    lid_cfg = SimulatedLidarConfig(station=ALMATY_STATION, range_sigma_km=0.010 * float(noise_scale))

    truth_states_by_obj: dict[str, np.ndarray] = {}
    true_obs_owner: dict[str, str] = {}
    all_observations: list[dict[str, Any]] = []
    seed_specs: list[dict[str, Any]] = []

    for idx, spec in enumerate(base_specs):
        oid = spec["object_id"]
        dx0 = _sample_gaussian_from_cov(rng, spec["p0_teme"]) if sample_initial_error else np.zeros(6, dtype=np.float64)
        states_true = propagate_cowell_j2_grid(spec["x0_nom"] + dx0, offsets)
        truth_states_by_obj[oid] = states_true

        if spec["seeded"]:
            seed_specs.append({
                "catalog_object_id": oid,
                "norad_id": spec["norad_id"],
                "object_name": spec["object_name"],
                "state_teme": spec["x0_nom"],
                "cov_teme": spec["p0_teme"],
                "epoch_utc": t_anchor,
            })

        cfgs: list[SensorConfig] = []
        if sensor_outage_mode != "optical_eclipse":
            cfgs.append(opt_cfg)
        if spec["seeded"]:
            if sensor_outage_mode != "radar_dropout":
                cfgs.append(rad2_cfg)
            cfgs.append(lid_cfg)
        else:
            # Unseeded object receives 4D Radar tracking over Almaty so full 6D initiation is physically observable
            cfgs.append(rad4_cfg)

        bundle = generate_multisensor_observations(
            timestamps_utc=timestamps[:-1],
            truth_states_teme=states_true[:-1],
            configs=cfgs,
            seed=int(seed) + 1000 * (idx + 1),
            include_noise=True,
        )
        for obs in bundle["observations"]:
            dt_off = (obs["timestamp_dt"] - t_anchor).total_seconds()
            if sensor_outage_mode == "partial_radar_outage" and obs["sensor_type"] == "radar" and 1590.0 <= dt_off <= 1680.0:
                continue
            if float(missed_detection_prob) > 0.0 and rng.random() < float(missed_detection_prob):
                continue
            obs_norm = normalize_observation_provenance(
                {**obs, "observation_id": f"{obs['observation_id']}-{oid.upper()}"},
                seq_idx=len(all_observations),
            )
            true_obs_owner[obs_norm["observation_id"]] = oid
            all_observations.append(obs_norm)

    if include_outliers and len(all_observations) >= 4:
        # Inject deterministic out-of-gate radar & optical clutter spikes cleanly marked in simulator truth only
        anchor_obs = next((o for o in all_observations if o["sensor_type"] == "radar"), all_observations[0])
        for c_idx, offset_vec in enumerate(([120.0, 2.5], [-95.0, -3.1])):
            spiked_z = anchor_obs["z_meas"].copy()
            spiked_z[0] += offset_vec[0]
            if len(spiked_z) > 1:
                spiked_z[1] += offset_vec[1]
            outlier = normalize_observation_provenance(
                {
                    **anchor_obs,
                    "observation_id": f"OBS-OUTLIER-{c_idx + 1:04d}",
                    "z_meas": spiked_z,
                    "z_clean": None,
                },
                seq_idx=len(all_observations) + c_idx,
            )
            true_obs_owner[outlier["observation_id"]] = "CLUTTER_OUTLIER"
            all_observations.append(outlier)

    # Shuffle chronological presentation slightly? Keep UTC ordering or test validation sorting downstream
    all_observations.sort(key=lambda o: (o["timestamp_dt"], o["observation_id"]))

    return {
        "scenario": scenario,
        "t_anchor_utc": t_anchor,
        "tca_utc": tca_utc,
        "seed": int(seed),
        "seed_specs": seed_specs,
        "observations": all_observations,
        # Truth bundle strictly for post-hoc evaluation; NEVER passed into tracker
        "truth": {
            "true_obs_owner": true_obs_owner,
            "truth_states_by_obj": truth_states_by_obj,
        },
    }


def evaluate_tracker_on_scenario(
    scenario_bundle: dict[str, Any],
    tracker_config: TrackManagementConfig = TrackManagementConfig(),
    process_noise: ProcessNoiseConfig = ProcessNoiseConfig(),
) -> dict[str, Any]:
    """Run MultiTargetTracker causally without truth and score against isolated simulator truth."""
    t_anchor = scenario_bundle["t_anchor_utc"]
    tca_utc = scenario_bundle["tca_utc"]
    tracker = MultiTargetTracker(config=tracker_config, process_noise=process_noise)

    for s in scenario_bundle["seed_specs"]:
        tracker.seed_track(
            state_teme=s["state_teme"],
            cov_teme=s["cov_teme"],
            epoch_utc=s["epoch_utc"],
            lifecycle_state="CONFIRMED",
            catalog_object_id=s["catalog_object_id"],
            norad_id=s["norad_id"],
            object_name=s["object_name"],
        )

    # Strip z_clean so zero hidden truth ever enters the tracker
    causal_obs = [{k: v for k, v in obs.items() if k != "z_clean"} for obs in scenario_bundle["observations"]]
    summary = tracker.process_observations(causal_obs, t_start_utc=t_anchor, t_end_utc=tca_utc)
    obs_log = tracker.get_observation_history()["observations"]
    assoc_log = tracker.get_association_history()["associations"]

    truth_owner = scenario_bundle["truth"]["true_obs_owner"]
    truth_states = scenario_bundle["truth"]["truth_states_by_obj"]

    track_by_id = {tr.track_id: tr for tr in tracker._tracks.values()}
    track_to_obj = {
        tr.track_id: tr.catalog_object_id
        for tr in tracker._tracks.values()
        if tr.catalog_object_id is not None
    }

    # Evaluate real target observations vs clutter outliers separately
    target_obs_total = 0
    correct_assoc = 0
    false_assoc = 0
    missed_assoc = 0
    unassigned_total = 0
    outlier_total = 0
    outlier_rejected = 0

    for entry in obs_log:
        oid = entry["observation_id"]
        true_obj = truth_owner.get(oid, "UNKNOWN")
        assigned_tid = entry["associated_track_id"]

        if true_obj == "CLUTTER_OUTLIER":
            outlier_total += 1
            if assigned_tid is None or not entry["ekf_updated"]:
                outlier_rejected += 1
            else:
                false_assoc += 1
            continue

        target_obs_total += 1
        if assigned_tid is None:
            unassigned_total += 1
            if true_obj in {s["catalog_object_id"] for s in scenario_bundle["seed_specs"]}:
                missed_assoc += 1
            continue

        mapped_obj = track_to_obj.get(assigned_tid)
        if mapped_obj == true_obj:
            correct_assoc += 1
        elif mapped_obj is None:
            # Tentative track from unseeded object: check association dominance
            if true_obj == "object_d_unseeded":
                correct_assoc += 1
            else:
                false_assoc += 1
        else:
            false_assoc += 1

    # Unseeded object initiation accuracy & confirmation delays
    unseeded_ids = {k for k in truth_states if k not in {s["catalog_object_id"] for s in scenario_bundle["seed_specs"]}}
    unseeded_tracks = [tr for tr in tracker._tracks.values() if tr.catalog_object_id is None]
    confirmed_unseeded = [tr for tr in unseeded_tracks if tr.lifecycle_state in ("CONFIRMED", "COASTING")]

    confirmation_delays: list[float] = []
    for tr in unseeded_tracks:
        for idx_ev, ev in enumerate(tr.state_history):
            if ev["lifecycle_state"] == "CONFIRMED" and tr.first_obs_utc is not None:
                ts_conf = datetime.fromisoformat(ev["timestamp_utc"].replace("Z", "+00:00"))
                confirmation_delays.append(max(0.0, (ts_conf - tr.first_obs_utc).total_seconds()))
                break

    # Lifecycle transitions & estimation errors against truth at TCA
    propagator = UncertaintyPropagator()
    pos_errors_km: list[float] = []
    vel_errors_km_s: list[float] = []
    coasting_events = 0
    lost_events = 0
    terminated_events = 0
    recovered_events = 0

    for tr in tracker._tracks.values():
        prev_st = None
        for ev in tr.state_history:
            st = ev["lifecycle_state"]
            if st == "COASTING" and prev_st != "COASTING":
                coasting_events += 1
            if st == "LOST" and prev_st != "LOST":
                lost_events += 1
            if st == "TERMINATED" and prev_st != "TERMINATED":
                terminated_events += 1
            if st == "CONFIRMED" and prev_st in ("COASTING", "LOST"):
                recovered_events += 1
            prev_st = st

        if tr.catalog_object_id and tr.catalog_object_id in truth_states:
            dt_rem = max(0.0, (tca_utc - tr.epoch_utc).total_seconds())
            x_tca_est, _ = _propagate_state_and_cov(tr.state_teme, tr.cov_teme, dt_rem, propagator, process_noise)
            x_tca_true = truth_states[tr.catalog_object_id][-1]
            pos_errors_km.append(float(np.linalg.norm(x_tca_est[:3] - x_tca_true[:3])))
            vel_errors_km_s.append(float(np.linalg.norm(x_tca_est[3:] - x_tca_true[3:])))

    total_obs = max(1, len(obs_log))
    metrics = {
        "strategy": tracker_config.strategy,
        "ambiguity_policy": tracker_config.ambiguity_policy,
        "simulation_label": "SIMULATED",
        "operational_observations": False,
        "total_observations": len(obs_log),
        "target_observations": target_obs_total,
        "outlier_observations": outlier_total,
        "correct_association_rate": round(correct_assoc / max(1, target_obs_total), 6),
        "false_association_rate": round(false_assoc / total_obs, 6),
        "missed_association_rate": round(missed_assoc / max(1, target_obs_total), 6),
        "unassigned_observation_rate": round(unassigned_total / total_obs, 6),
        "outlier_rejection_rate": round(outlier_rejected / max(1, outlier_total), 6) if outlier_total else 1.0,
        "track_initiation_accuracy": round(len(confirmed_unseeded) / max(1, len(unseeded_tracks)), 6) if unseeded_ids else 1.0,
        "mean_confirmation_delay_seconds": round(float(np.mean(confirmation_delays)), 3) if confirmation_delays else None,
        "track_fragmentation_count": max(0, len(unseeded_tracks) - len(unseeded_ids)),
        "identity_switch_count": int(tracker._identity_switches),
        "coasting_events": coasting_events,
        "lost_events": lost_events,
        "terminated_events": terminated_events,
        "recovered_events": recovered_events,
        "mean_pos_error_km": round(float(np.mean(pos_errors_km)), 6) if pos_errors_km else None,
        "mean_vel_error_km_s": round(float(np.mean(vel_errors_km_s)), 8) if vel_errors_km_s else None,
        "ambiguous_decisions": sum(1 for a in assoc_log if a["ambiguous"]),
        "track_counts": summary["counts"],
    }

    return {
        "tracker": tracker,
        "summary": summary,
        "metrics": metrics,
    }


def compare_association_strategies(
    *,
    seed: int = 75000,
    strategies: Sequence[str] = ASSOCIATION_STRATEGIES,
    include_outliers: bool = True,
    sensor_outage_mode: str = "none",
    missed_detection_prob: float = 0.0,
    noise_scale: float = 1.0,
) -> dict[str, Any]:
    """Benchmark all configured association strategies on an identical multi-object scenario."""
    bundle = build_multi_object_tracking_scenario(
        seed=seed,
        include_outliers=include_outliers,
        sensor_outage_mode=sensor_outage_mode,
        missed_detection_prob=missed_detection_prob,
        noise_scale=noise_scale,
    )
    results: dict[str, dict[str, Any]] = {}
    for strat in strategies:
        policy = "probabilistic_soft" if strat == "probabilistic_pda" else "hold_update"
        ev = evaluate_tracker_on_scenario(
            bundle,
            tracker_config=TrackManagementConfig(strategy=strat, ambiguity_policy=policy),
        )
        results[strat] = ev["metrics"]

    return {
        "simulation_label": "SIMULATED",
        "operational_observations": False,
        "seed": int(seed),
        "sensor_outage_mode": sensor_outage_mode,
        "include_outliers": bool(include_outliers),
        "strategies": results,
    }
