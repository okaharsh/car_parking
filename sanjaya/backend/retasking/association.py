"""Observation Validation, Temporal Ordering, and Statistical Association / Gating.

Handles heterogeneous SIMULATED sensor streams (LiDAR, Optical, Radar) before EKF updates:
- Rejects unavailable records, non-finite measurements, malformed dimensions, invalid/non-PD
  measurement covariances R, out-of-window timestamps, and optional out-of-order arrivals.
- Computes wrapped innovation residuals, innovation covariance S = H P H^T + R, Mahalanobis
  Normalized Innovation Squared (NIS), chi-squared gating thresholds, and single-pair
  observation-to-track association likelihoods.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

import numpy as np
from scipy.optimize import linear_sum_assignment
from scipy.stats import chi2

from backend.retasking.lidar import SimulatedLidarConfig, wrap_angle_rad
from backend.retasking.sensors import (
    SENSOR_PRIORITY,
    SensorConfig,
    make_observation_id,
    predict_sensor_measurement_and_jacobian,
    sensor_metadata,
)


def _symmetrize(mat: np.ndarray) -> np.ndarray:
    return 0.5 * (mat + mat.T)


def _parse_obs_timestamp(obs: Mapping[str, Any]) -> datetime | None:
    ts = obs.get("timestamp_dt")
    if isinstance(ts, datetime):
        return ts.astimezone(timezone.utc) if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    raw = obs.get("timestamp_utc")
    if isinstance(raw, str) and raw.strip():
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def validate_covariance_matrix(cov: Any, expected_dim: int, require_strict_pd: bool = True) -> tuple[bool, np.ndarray | None, str]:
    """Validate symmetry, finiteness, and positive-(semi)definiteness of a measurement covariance matrix."""
    try:
        arr = np.asarray(cov, dtype=np.float64)
    except (TypeError, ValueError):
        return False, None, "INVALID_COVARIANCE_ARRAY"
    if arr.shape != (expected_dim, expected_dim):
        return False, None, "COVARIANCE_SHAPE_MISMATCH"
    if not np.all(np.isfinite(arr)):
        return False, None, "NON_FINITE_COVARIANCE"
    sym_err = float(np.max(np.abs(arr - arr.T)))
    scale = max(1.0, float(np.max(np.abs(arr))))
    if sym_err > 1e-8 * scale:
        return False, None, "ASYMMETRIC_COVARIANCE"
    arr_sym = _symmetrize(arr)
    eigs = np.linalg.eigvalsh(arr_sym)
    min_eig = float(np.min(eigs))
    if require_strict_pd and min_eig <= 0.0:
        return False, None, "NON_POSITIVE_DEFINITE_COVARIANCE"
    if not require_strict_pd and min_eig < -1e-12:
        return False, None, "NON_PSD_COVARIANCE"
    return True, arr_sym, "OK"


def _resolve_config_and_r_cov(
    obs: Mapping[str, Any],
    default_configs: Mapping[str, SensorConfig] | None = None,
) -> tuple[SensorConfig | None, np.ndarray | None, tuple[int, ...]]:
    cfg = obs.get("config")
    stype = obs.get("sensor_type")
    if cfg is None and default_configs is not None:
        sid = obs.get("sensor_id")
        if sid and sid in default_configs:
            cfg = default_configs[sid]
        elif stype and stype in default_configs:
            cfg = default_configs[stype]
    if cfg is None:
        return None, None, ()

    meta = sensor_metadata(cfg)
    angle_indices = tuple(obs.get("angle_indices") if obs.get("angle_indices") is not None else meta["angle_indices"])
    if obs.get("r_cov") is not None:
        r_cov = obs["r_cov"]
    elif isinstance(cfg, SimulatedLidarConfig):
        r_cov = cfg.measurement_covariance()
    else:
        r_cov = None
    return cfg, r_cov, angle_indices


def validate_and_sort_observations(
    observations: list[dict[str, Any]],
    t_anchor_utc: datetime,
    t_end_utc: datetime,
    default_configs: Mapping[str, SensorConfig] | None = None,
    allow_out_of_order_sorting: bool = True,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Validate and temporally order heterogeneous multi-sensor observations inside [t_anchor, t_end]."""
    t_anchor = t_anchor_utc.astimezone(timezone.utc)
    t_end = t_end_utc.astimezone(timezone.utc)

    valid_entries: list[tuple[int, dict[str, Any]]] = []
    rejected: list[dict[str, Any]] = []

    for orig_idx, obs in enumerate(observations):
        if not isinstance(obs, Mapping):
            rejected.append({"index": orig_idx, "reason": "INVALID_RECORD_TYPE"})
            continue

        ts = _parse_obs_timestamp(obs)
        if ts is None:
            rejected.append({"index": orig_idx, "sensor_id": obs.get("sensor_id"), "reason": "INVALID_TIMESTAMP"})
            continue

        if ts < t_anchor or ts > t_end:
            rejected.append({
                "index": orig_idx,
                "sensor_id": obs.get("sensor_id"),
                "timestamp_utc": ts.isoformat().replace("+00:00", "Z"),
                "reason": "OUTSIDE_FILTER_WINDOW",
            })
            continue

        if obs.get("available") is False or obs.get("z_meas") is None:
            rejected.append({
                "index": orig_idx,
                "sensor_id": obs.get("sensor_id"),
                "timestamp_utc": ts.isoformat().replace("+00:00", "Z"),
                "reason": str(obs.get("availability_reason") or "UNAVAILABLE_OBSERVATION"),
            })
            continue

        cfg, raw_r, angle_indices = _resolve_config_and_r_cov(obs, default_configs=default_configs)
        if cfg is None:
            rejected.append({
                "index": orig_idx,
                "sensor_id": obs.get("sensor_id"),
                "timestamp_utc": ts.isoformat().replace("+00:00", "Z"),
                "reason": "MISSING_SENSOR_CONFIG",
            })
            continue

        expected_dim = cfg.measurement_dim
        try:
            z_vec = np.asarray(obs["z_meas"], dtype=np.float64)
        except (TypeError, ValueError):
            rejected.append({"index": orig_idx, "sensor_id": obs.get("sensor_id"), "reason": "INVALID_MEASUREMENT_ARRAY"})
            continue
        if z_vec.shape != (expected_dim,) or not np.all(np.isfinite(z_vec)):
            rejected.append({
                "index": orig_idx,
                "sensor_id": obs.get("sensor_id"),
                "timestamp_utc": ts.isoformat().replace("+00:00", "Z"),
                "reason": "NON_FINITE_OR_SHAPE_MISMATCH",
            })
            continue

        if raw_r is None:
            rejected.append({
                "index": orig_idx,
                "sensor_id": obs.get("sensor_id"),
                "timestamp_utc": ts.isoformat().replace("+00:00", "Z"),
                "reason": "MISSING_MEASUREMENT_COVARIANCE",
            })
            continue
        r_ok, r_mat, r_reason = validate_covariance_matrix(raw_r, expected_dim, require_strict_pd=True)
        if not r_ok or r_mat is None:
            rejected.append({
                "index": orig_idx,
                "sensor_id": obs.get("sensor_id"),
                "timestamp_utc": ts.isoformat().replace("+00:00", "Z"),
                "reason": r_reason,
            })
            continue

        meta_cfg = sensor_metadata(cfg)
        sim_label = str(obs.get("simulation_label") or "SIMULATED")
        prov = str(obs.get("provenance") or sim_label)
        normalized = {
            **dict(obs),
            "observation_id": make_observation_id(
                {**dict(obs), "sensor_id": str(obs.get("sensor_id") or meta_cfg["sensor_id"]), "timestamp_utc": ts.isoformat().replace("+00:00", "Z")},
                seq_idx=orig_idx,
            ),
            "sensor_id": str(obs.get("sensor_id") or meta_cfg["sensor_id"]),
            "sensor_type": str(obs.get("sensor_type") or meta_cfg["sensor_type"]),
            "simulation_label": sim_label,
            "provenance": prov,
            "operational_observations": False,
            "frame": str(obs.get("frame") or meta_cfg["frame"]),
            "units": list(obs.get("units") or meta_cfg["units"]),
            "associated_track_id": obs.get("associated_track_id"),
            "timestamp_dt": ts,
            "timestamp_utc": ts.isoformat().replace("+00:00", "Z"),
            "z_meas": z_vec,
            "r_cov": r_mat,
            "angle_indices": angle_indices,
            "measurement_dim": expected_dim,
            "config": cfg,
            "_orig_index": orig_idx,
        }
        valid_entries.append((orig_idx, normalized))

    if allow_out_of_order_sorting:
        ordered = [
            item[1]
            for item in sorted(
                valid_entries,
                key=lambda pair: (
                    pair[1]["timestamp_dt"],
                    SENSOR_PRIORITY.get(pair[1]["sensor_type"], 99),
                    pair[1]["sensor_id"],
                    pair[0],
                ),
            )
        ]
    else:
        ordered = []
        last_ts: datetime | None = None
        for orig_idx, norm in valid_entries:
            if last_ts is not None and norm["timestamp_dt"] < last_ts:
                rejected.append({
                    "index": orig_idx,
                    "sensor_id": norm["sensor_id"],
                    "timestamp_utc": norm["timestamp_utc"],
                    "reason": "OUT_OF_ORDER_TIMESTAMP",
                })
                continue
            last_ts = norm["timestamp_dt"]
            ordered.append(norm)

    return ordered, rejected


def associate_and_gate_observation(
    x_pred: np.ndarray,
    p_pred: np.ndarray,
    obs_record: Mapping[str, Any],
    default_configs: Mapping[str, SensorConfig] | None = None,
    gate_alpha: float = 0.001,
) -> dict[str, Any]:
    """Compute wrapped innovation, innovation covariance, NIS, and chi-squared gating decision."""
    cfg, raw_r, angle_indices = _resolve_config_and_r_cov(obs_record, default_configs=default_configs)
    if cfg is None or raw_r is None:
        raise ValueError("Observation missing valid sensor config or measurement covariance")

    ts = _parse_obs_timestamp(obs_record)
    if ts is None:
        raise ValueError("Observation missing valid timestamp")

    z_meas = np.asarray(obs_record["z_meas"], dtype=np.float64)
    r_cov = _symmetrize(np.asarray(raw_r, dtype=np.float64))
    h_pred, h_jac, geom_meta = predict_sensor_measurement_and_jacobian(x_pred, ts, cfg)

    nu = z_meas - h_pred
    for ang_idx in angle_indices:
        if 0 <= int(ang_idx) < len(nu):
            nu[int(ang_idx)] = wrap_angle_rad(float(nu[int(ang_idx)]))

    s_mat = _symmetrize(h_jac @ p_pred @ h_jac.T + r_cov)
    try:
        s_inv_nu = np.linalg.solve(s_mat, nu)
    except np.linalg.LinAlgError as exc:
        raise RuntimeError(f"Singular innovation covariance S for sensor {obs_record.get('sensor_id')}") from exc

    nis = float(nu.T @ s_inv_nu)
    dof = int(len(nu))
    threshold = float(chi2.ppf(1.0 - float(gate_alpha), df=dof))
    accepted = bool(math.isfinite(nis) and nis <= threshold)
    sign, logdet = np.linalg.slogdet(s_mat)
    nll = 0.5 * (dof * math.log(2.0 * math.pi) + float(logdet) + nis) if sign > 0 else float("inf")

    return {
        "accepted": accepted,
        "nis": nis,
        "dof": dof,
        "gate_alpha": float(gate_alpha),
        "chi2_threshold": threshold,
        "negative_log_likelihood": float(nll),
        "h_pred": h_pred,
        "h_jac": h_jac,
        "innovation": nu,
        "s_mat": s_mat,
        "r_cov": r_cov,
        "geom_meta": geom_meta,
    }


def associate_observation_to_pair(
    obs_record: Mapping[str, Any],
    candidate_tracks: Mapping[str, tuple[np.ndarray, np.ndarray]],
    default_configs: Mapping[str, SensorConfig] | None = None,
    gate_alpha: float = 0.001,
) -> dict[str, Any]:
    """Associate an unassigned single-pair observation to the closest statistically compatible object track."""
    if not candidate_tracks:
        raise ValueError("candidate_tracks must be non-empty")

    scores: dict[str, dict[str, Any]] = {}
    compatible: list[str] = []
    for key, (x_pred, p_pred) in candidate_tracks.items():
        assoc = associate_and_gate_observation(
            x_pred=np.asarray(x_pred, dtype=np.float64),
            p_pred=np.asarray(p_pred, dtype=np.float64),
            obs_record=obs_record,
            default_configs=default_configs,
            gate_alpha=gate_alpha,
        )
        scores[key] = {
            "accepted": assoc["accepted"],
            "nis": assoc["nis"],
            "chi2_threshold": assoc["chi2_threshold"],
            "negative_log_likelihood": assoc["negative_log_likelihood"],
        }
        if assoc["accepted"]:
            compatible.append(key)

    best_key = min(candidate_tracks.keys(), key=lambda k: scores[k]["negative_log_likelihood"])
    best_compatible = min(compatible, key=lambda k: scores[k]["negative_log_likelihood"]) if compatible else None
    ambiguous = bool(len(compatible) > 1)
    return {
        "assigned_target": best_compatible,
        "best_unconstrained_target": best_key,
        "compatible_targets": compatible,
        "ambiguous": ambiguous,
        "track_scores": scores,
    }


def evaluate_candidate_associations(
    obs_record: Mapping[str, Any],
    candidate_tracks: Mapping[str, tuple[np.ndarray, np.ndarray]],
    default_configs: Mapping[str, SensorConfig] | None = None,
    gate_alpha: float = 0.001,
    evaluator_fn: Callable[[str, np.ndarray, np.ndarray, Mapping[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Score, gate, and deterministically rank all candidate orbital tracks for one observation."""
    if not candidate_tracks:
        return {
            "observation_id": obs_record.get("observation_id"),
            "candidates_ranked": [],
            "in_gate_tracks": [],
            "rejection_reason": "NO_ACTIVE_TRACKS",
            "ambiguity_margin_nll": None,
            "is_ambiguous": False,
            "_evals_by_track": {},
        }

    ranked_rows: list[dict[str, Any]] = []
    evals_by_track: dict[str, dict[str, Any]] = {}
    errors: dict[str, str] = {}

    for track_id in sorted(candidate_tracks.keys()):
        x_pred, p_pred = candidate_tracks[track_id]
        try:
            if evaluator_fn is not None:
                res = evaluator_fn(
                    track_id,
                    np.asarray(x_pred, dtype=np.float64),
                    np.asarray(p_pred, dtype=np.float64),
                    obs_record,
                )
            else:
                res = associate_and_gate_observation(
                    x_pred=np.asarray(x_pred, dtype=np.float64),
                    p_pred=np.asarray(p_pred, dtype=np.float64),
                    obs_record=obs_record,
                    default_configs=default_configs,
                    gate_alpha=gate_alpha,
                )
        except (ValueError, RuntimeError) as exc:
            errors[track_id] = str(exc)
            ranked_rows.append({
                "track_id": track_id,
                "accepted": False,
                "nis": float("inf"),
                "normalized_nis": float("inf"),
                "dof": int(obs_record.get("measurement_dim") or 0),
                "chi2_threshold": None,
                "negative_log_likelihood": float("inf"),
                "error": str(exc),
            })
            continue

        dof = int(res["dof"])
        norm_nis = float(res["nis"] / dof) if dof > 0 else float("inf")
        evals_by_track[track_id] = {**res, "normalized_nis": norm_nis}
        ranked_rows.append({
            "track_id": track_id,
            "accepted": bool(res["accepted"]),
            "nis": float(res["nis"]),
            "normalized_nis": norm_nis,
            "dof": dof,
            "chi2_threshold": float(res["chi2_threshold"]),
            "negative_log_likelihood": float(res["negative_log_likelihood"]),
            "log_det_s": float(np.linalg.slogdet(res["s_mat"])[1]),
            "error": None,
        })

    ranked_rows.sort(
        key=lambda row: (
            0 if row["accepted"] else 1,
            row["negative_log_likelihood"],
            row["normalized_nis"],
            row["track_id"],
        )
    )
    in_gate = [row["track_id"] for row in ranked_rows if row["accepted"]]
    in_gate_rows = [row for row in ranked_rows if row["accepted"]]
    margin_nll = (
        float(in_gate_rows[1]["negative_log_likelihood"] - in_gate_rows[0]["negative_log_likelihood"])
        if len(in_gate_rows) >= 2
        else None
    )
    if not evals_by_track:
        rejection_reason = "SENSOR_GEOMETRY_ERROR"
    elif not in_gate:
        rejection_reason = "OUTSIDE_STATISTICAL_GATE"
    else:
        rejection_reason = None

    return {
        "observation_id": obs_record.get("observation_id"),
        "candidates_ranked": ranked_rows,
        "in_gate_tracks": in_gate,
        "rejection_reason": rejection_reason,
        "ambiguity_margin_nll": margin_nll,
        "is_ambiguous": bool(len(in_gate) > 1),
        "_evals_by_track": evals_by_track,
    }


def associate_nearest_neighbor(
    obs_record: Mapping[str, Any],
    candidate_tracks: Mapping[str, tuple[np.ndarray, np.ndarray]],
    default_configs: Mapping[str, SensorConfig] | None = None,
    gate_alpha: float = 0.001,
    ambiguity_nll_margin: float = 1.5,
    reject_ambiguous: bool = False,
    evaluator_fn: Callable[[str, np.ndarray, np.ndarray, Mapping[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Select single best in-gate track by Gaussian NLL with deterministic tie-breaking."""
    ev = evaluate_candidate_associations(
        obs_record=obs_record,
        candidate_tracks=candidate_tracks,
        default_configs=default_configs,
        gate_alpha=gate_alpha,
        evaluator_fn=evaluator_fn,
    )
    in_gate = ev["in_gate_tracks"]
    margin = ev["ambiguity_margin_nll"]
    close_competitors = bool(margin is not None and margin < float(ambiguity_nll_margin))

    if not in_gate:
        assigned = None
        reason = ev["rejection_reason"] or "OUTSIDE_STATISTICAL_GATE"
    elif reject_ambiguous and close_competitors:
        assigned = None
        reason = "AMBIGUOUS_COMPETING_TRACKS"
    else:
        assigned = in_gate[0]
        reason = None

    return {
        "strategy": "nearest_neighbor",
        "observation_id": ev["observation_id"],
        "assigned_track_id": assigned,
        "in_gate_tracks": in_gate,
        "ambiguous": bool(len(in_gate) > 1 and close_competitors),
        "ambiguity_margin_nll": margin,
        "rejection_reason": reason,
        "candidates_ranked": ev["candidates_ranked"],
        "_evals_by_track": ev["_evals_by_track"],
    }


def associate_probabilistic_pda(
    obs_record: Mapping[str, Any],
    candidate_tracks: Mapping[str, tuple[np.ndarray, np.ndarray]],
    default_configs: Mapping[str, SensorConfig] | None = None,
    gate_alpha: float = 0.001,
    detection_probability: float = 0.92,
    clutter_density: float = 1e-6,
    dominance_threshold: float = 0.70,
    min_margin: float = 0.15,
    evaluator_fn: Callable[[str, np.ndarray, np.ndarray, Mapping[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compute Bayesian single-scan association weights across competing in-gate tracks + clutter/null hypothesis.

    For each in-gate candidate track i:
      L_i = P_D * exp(-NLL_i)
    Null/clutter/new-object hypothesis:
      L_0 = lambda_c * (1 - P_D * P_G), where P_G = 1 - gate_alpha.
    Posterior weights: beta_i = L_i / (L_0 + sum_j L_j), beta_0 = L_0 / (L_0 + sum_j L_j).
    Distinguishes hard dominant match, soft probabilistic hypothesis, and unassociated rejection.
    """
    ev = evaluate_candidate_associations(
        obs_record=obs_record,
        candidate_tracks=candidate_tracks,
        default_configs=default_configs,
        gate_alpha=gate_alpha,
        evaluator_fn=evaluator_fn,
    )
    in_gate = ev["in_gate_tracks"]
    p_d = max(1e-6, min(1.0 - 1e-6, float(detection_probability)))
    p_g = max(1e-6, min(1.0 - 1e-9, 1.0 - float(gate_alpha)))
    lam_c = max(1e-18, float(clutter_density))

    if not in_gate:
        return {
            "strategy": "probabilistic_pda",
            "observation_id": ev["observation_id"],
            "association_mode": "UNASSOCIATED",
            "assigned_track_id": None,
            "unassociated_probability": 1.0,
            "track_probabilities": {},
            "ambiguous": False,
            "rejection_reason": ev["rejection_reason"] or "OUTSIDE_STATISTICAL_GATE",
            "candidates_ranked": ev["candidates_ranked"],
            "_evals_by_track": ev["_evals_by_track"],
        }

    # Evaluate log-weights cleanly for numerical stability
    log_weights: dict[str, float] = {}
    for row in ev["candidates_ranked"]:
        if row["accepted"]:
            tid = row["track_id"]
            log_weights[tid] = math.log(p_d) - float(row["negative_log_likelihood"])
    log_w0 = math.log(lam_c * max(1e-12, 1.0 - p_d * p_g))

    max_log = max(log_w0, *log_weights.values())
    w0 = math.exp(log_w0 - max_log)
    w_tracks = {tid: math.exp(lw - max_log) for tid, lw in log_weights.items()}
    denom = w0 + sum(w_tracks.values())
    probs = {tid: float(w / denom) for tid, w in w_tracks.items()}
    beta0 = float(w0 / denom)

    sorted_probs = sorted(probs.items(), key=lambda kv: (-kv[1], kv[0]))
    top_tid, top_prob = sorted_probs[0]
    runner_prob = sorted_probs[1][1] if len(sorted_probs) > 1 else 0.0
    margin_prob = top_prob - runner_prob

    if top_prob >= float(dominance_threshold) and margin_prob >= float(min_margin):
        mode = "HARD_ASSIGNED"
        assigned = top_tid
        reason = None
        ambiguous = len(in_gate) > 1 and margin_prob < 0.40
    else:
        mode = "PROBABILISTIC"
        assigned = None if beta0 > top_prob else top_tid
        reason = "LOW_ASSOCIATION_DOMINANCE" if assigned is None else None
        ambiguous = True

    ranked_with_probs = []
    for row in ev["candidates_ranked"]:
        ranked_with_probs.append({
            **row,
            "association_probability": probs.get(row["track_id"], 0.0),
        })

    return {
        "strategy": "probabilistic_pda",
        "observation_id": ev["observation_id"],
        "association_mode": mode,
        "assigned_track_id": assigned,
        "unassociated_probability": beta0,
        "track_probabilities": probs,
        "ambiguous": ambiguous,
        "rejection_reason": reason,
        "candidates_ranked": ranked_with_probs,
        "_evals_by_track": ev["_evals_by_track"],
    }


def associate_global_batch(
    observations: Sequence[Mapping[str, Any]],
    candidate_tracks: Mapping[str, tuple[np.ndarray, np.ndarray]],
    default_configs: Mapping[str, SensorConfig] | None = None,
    gate_alpha: float = 0.001,
    detection_probability: float = 0.92,
    unassigned_cost: float = 14.0,
    evaluator_fn: Callable[[str, np.ndarray, np.ndarray, Mapping[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Solve 1-to-1 optimal global assignment (Hungarian) across observations and tracks with missed-detection dummies."""
    track_ids = sorted(candidate_tracks.keys())
    n_obs = len(observations)
    n_trk = len(track_ids)

    per_obs_evals: list[dict[str, Any]] = []
    for obs in observations:
        per_obs_evals.append(
            evaluate_candidate_associations(
                obs_record=obs,
                candidate_tracks=candidate_tracks,
                default_configs=default_configs,
                gate_alpha=gate_alpha,
                evaluator_fn=evaluator_fn,
            )
        )

    if n_obs == 0:
        return {
            "strategy": "global_hungarian",
            "assignments": {},
            "unassigned_observations": [],
            "missed_tracks": track_ids,
            "total_cost": 0.0,
            "per_observation": [],
        }

    infeasible = 1e12
    p_d = max(1e-6, min(1.0 - 1e-6, float(detection_probability)))
    det_reward = math.log(p_d)

    # Augmented M x (N + M) matrix: columns 0..N-1 are tracks; N..N+M-1 are per-obs unassigned dummies
    cost_matrix = np.full((n_obs, n_trk + n_obs), infeasible, dtype=np.float64)
    for i, ev in enumerate(per_obs_evals):
        rank_map = {r["track_id"]: r for r in ev["candidates_ranked"]}
        for j, tid in enumerate(track_ids):
            row = rank_map.get(tid)
            if row is not None and row["accepted"]:
                cost_matrix[i, j] = float(row["negative_log_likelihood"]) - det_reward
        cost_matrix[i, n_trk + i] = float(unassigned_cost)

    row_ind, col_ind = linear_sum_assignment(cost_matrix)
    assignments: dict[str, str] = {}
    assigned_tracks: set[str] = set()
    unassigned_observations: list[str] = []
    per_observation_results: list[dict[str, Any]] = []
    total_cost = 0.0

    for i, col in zip(row_ind, col_ind):
        obs_id = str(observations[i].get("observation_id") or f"OBS-{i}")
        ev = per_obs_evals[i]
        c_val = float(cost_matrix[i, col])
        total_cost += c_val

        if col < n_trk and c_val < infeasible * 0.5:
            tid = track_ids[col]
            assignments[obs_id] = tid
            assigned_tracks.add(tid)
            reason = None
        else:
            tid = None
            unassigned_observations.append(obs_id)
            reason = ev["rejection_reason"] or "GLOBAL_ASSIGNMENT_UNASSIGNED"

        per_observation_results.append({
            "strategy": "global_hungarian",
            "observation_id": obs_id,
            "assigned_track_id": tid,
            "in_gate_tracks": ev["in_gate_tracks"],
            "ambiguous": bool(ev["is_ambiguous"]),
            "ambiguity_margin_nll": ev["ambiguity_margin_nll"],
            "rejection_reason": reason,
            "candidates_ranked": ev["candidates_ranked"],
            "_evals_by_track": ev["_evals_by_track"],
        })

    missed_tracks = [tid for tid in track_ids if tid not in assigned_tracks]
    return {
        "strategy": "global_hungarian",
        "assignments": assignments,
        "unassigned_observations": unassigned_observations,
        "missed_tracks": missed_tracks,
        "total_cost": float(total_cost),
        "per_observation": per_observation_results,
    }
