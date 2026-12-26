"""Closed-loop test of whether retasking improves conjunction screening decisions.

Geometry comes from stored screening events (PUBLIC elements, PREDICTED states).
The truth orbits and measurements are SIMULATED, and only the evaluation code
reads the truth. No collision probability is computed. See
docs/CLOSED_LOOP_EXPERIMENT_DESIGN.md.
"""

from __future__ import annotations

import json
import math
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np

from backend.retasking.frames import GroundStation, gmst_radians
from backend.retasking.lidar import SimulatedLidarConfig, predict_lidar_measurement_and_jacobian
from backend.retasking.policy import _evaluate_policy_on_trial
from backend.retasking.scenario import propagate_cowell_j2, refine_tca_precise
from backend.retasking.uncertainty import SimulatedCovarianceModel
from backend.screening.conjunction import initialize_satellite, propagate_satrec

_DATA = Path(__file__).resolve().parents[2] / "data"
ARC_SECONDS = 1800.0                               # the existing scheduler's window
PASS_OFFSETS = np.arange(1530.0, 1771.0, 30.0)     # its nine observation slots
THRESHOLDS_KM = (5.0, 1.0)
MAX_TRUE_MISS_KM = 12.0
STRATEGIES = ("NONE", "RANDOM", "ROUND_ROBIN", "UNCERTAINTY_ONLY", "DECISION_IMPACT", "DECISION_IMPACT_PLANE")

_BASE: dict[str, Any] = {
    "budget": 2, "profile": "baseline", "error_scale": 1.0, "station_offset_deg": 0.0,
    "loss_probability": 0.0, "mode": "range_only",
}
CONDITIONS: dict[str, dict[str, Any]] = {
    name: {**_BASE, **change}
    for name, change in {
        "base": {},
        "budget_1": {"budget": 1},
        "budget_4": {"budget": 4},
        "tight_covariance": {"profile": "tight"},
        "conservative_covariance": {"profile": "conservative"},
        "error_3x_assumed": {"error_scale": 3.0},
        "station_12deg": {"station_offset_deg": 12.0},
        "station_30deg": {"station_offset_deg": 30.0},
        "half_lost": {"loss_probability": 0.5},
        "range_and_angles": {"mode": "range_and_mount_angles"},
    }.items()
}


def _rng(*parts: Any) -> np.random.Generator:
    return np.random.default_rng([zlib.crc32(str(p).encode()) for p in parts])


def select_geometries(
    count: int = 8,
    *,
    events_path: Path | None = None,
    catalogue_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Stored crossing events spread evenly over relative speed. Read-only."""
    ev_file = events_path or (_DATA / "conjunction_events.json")
    cat_file = catalogue_path or (_DATA / "omm_catalogue.json")
    events = json.loads(ev_file.read_text(encoding="utf-8"))["events"]
    catalogue = json.loads(cat_file.read_text(encoding="utf-8"))
    records = {int(r["NORAD_CAT_ID"]): r for r in catalogue}
    events = sorted(
        events,
        key=lambda e: (e["relative_velocity_km_s"], e["object_a"]["norad_cat_id"], e["object_b"]["norad_cat_id"]),
    )
    out = []
    for index in np.linspace(0, len(events) - 1, count).round().astype(int):
        event = events[int(index)]
        ids = (int(event["object_a"]["norad_cat_id"]), int(event["object_b"]["norad_cat_id"]))
        tca = datetime.fromisoformat(event["tca_utc"].replace("Z", "+00:00")).astimezone(timezone.utc)
        states = []
        for norad in ids:
            position, velocity, _ = propagate_satrec(initialize_satellite(records[norad]), tca)
            states.append(np.array(position + velocity, dtype=np.float64))
        out.append({
            "name": f"{ids[0]}-{ids[1]}", "tca": tca, "state_a": states[0], "state_b": states[1],
            "relative_speed_km_s": float(np.linalg.norm(states[1][3:] - states[0][3:])),
        })
    return out


def _station_under(position: np.ndarray, when: datetime, offset_deg: float) -> GroundStation:
    """A SIMULATED station beneath the encounter, moved north or south by offset_deg."""
    latitude = math.degrees(math.asin(position[2] / np.linalg.norm(position)))
    longitude = math.degrees(math.atan2(position[1], position[0]) - gmst_radians(when))
    latitude += -offset_deg if latitude > 0 else offset_deg
    return GroundStation("Under_Encounter_Simulated", float(np.clip(latitude, -89.0, 89.0)),
                         float(longitude % 360.0), 0.0)


def closest_approach(state_a: np.ndarray, state_b: np.ndarray, epoch: datetime) -> dict[str, Any]:
    """Refine TCA within 15 s of ``epoch``, at which the two states apply."""
    cache: dict[float, tuple[np.ndarray, np.ndarray]] = {}

    def positions(when: datetime) -> tuple[list[float], list[float]]:
        dt = (when - epoch).total_seconds()
        if dt not in cache:
            cache[dt] = (propagate_cowell_j2(state_a, dt), propagate_cowell_j2(state_b, dt))
        return cache[dt][0][:3].tolist(), cache[dt][1][:3].tolist()

    window = timedelta(seconds=15)
    tca, miss, _, _ = refine_tca_precise(epoch - window, epoch + window, positions)
    return {"miss_km": float(miss), "tca_offset_s": (tca - epoch).total_seconds()}


def build_trial(geometry: dict[str, Any], seed: int, condition: dict[str, Any]) -> dict[str, Any]:
    """One SIMULATED scenario: truth, the noisy catalogue estimate and the measurements.

    Draws are keyed on geometry and seed, not on the condition, so conditions are
    paired too.
    """
    name, tca = geometry["name"], geometry["tca"]
    anchor = tca - timedelta(seconds=ARC_SECONDS)
    a, b = geometry["state_a"], geometry["state_b"]

    # Truth: B passes A at miss distance m, offset across the relative velocity.
    draw = _rng(name, seed, "miss")
    miss = float(draw.uniform(0.0, MAX_TRUE_MISS_KM))
    basis = np.linalg.svd((b[3:] - a[3:])[None, :])[2][1:]
    angle = float(draw.uniform(0.0, 2.0 * math.pi))
    offset = miss * (math.cos(angle) * basis[0] + math.sin(angle) * basis[1])
    truth_tca = {"object_a": a, "object_b": np.concatenate((a[:3] + offset, b[3:]))}

    covariance = SimulatedCovarianceModel(condition["profile"])
    lidar = SimulatedLidarConfig(
        station=_station_under(a[:3], tca - timedelta(seconds=150), condition["station_offset_deg"]),
        measurement_mode=condition["mode"],
    )
    sigmas = np.sqrt(np.diag(lidar.measurement_covariance()))
    timestamps = [anchor + timedelta(seconds=float(t)) for t in PASS_OFFSETS]

    truth_start, objects, trial_objects = {}, {}, {}
    for key, state_tca in truth_tca.items():
        start = propagate_cowell_j2(state_tca, -ARC_SECONDS)
        truth_start[key] = start
        shape = covariance.build_teme_covariance(start[:3], start[3:])
        error = np.linalg.cholesky(shape) @ _rng(name, seed, key, "prior").standard_normal(6)
        estimate = start + condition["error_scale"] * error
        objects[key] = {"x0": estimate, "p0_teme": covariance.build_teme_covariance(estimate[:3], estimate[3:])}

        payloads: list[dict[str, Any] | None] = []
        for slot, (offset_s, when) in enumerate(zip(PASS_OFFSETS, timestamps)):
            clean, _, meta = predict_lidar_measurement_and_jacobian(
                propagate_cowell_j2(start, float(offset_s)), when, lidar
            )
            noise = _rng(name, seed, key, slot, "noise").standard_normal(len(sigmas)) * sigmas
            lost = _rng(name, seed, key, slot, "lost").random() < condition["loss_probability"]
            payloads.append(
                {"z_meas": clean + noise, "lost": bool(lost)} if meta["visible"] else None
            )
        trial_objects[key] = {"anomaly_flagged": False, "trigger_offset_seconds": None, "pass_obs_by_slot": payloads}

    context = {
        "objects": objects,
        "t_anchor_utc": anchor,
        "tca_utc": tca,
        "pass_offsets": PASS_OFFSETS,
        "pass_timestamps": timestamps,
        "lidar_config": lidar,
        "manoeuvre_config": None,
        "baseline_reconciliation": {"cowell_j2_risk_band": "UNUSED"},
    }
    return {
        "context": context,
        "trial": {"true_miss_km": miss, "true_risk_band": "UNUSED", "objects": trial_objects},
        "truth": {"miss_km": miss},
        "truth_start": truth_start,
        "geometry": name,
    }


def _plane_log_det(covariances: list[np.ndarray], relative_velocity: np.ndarray) -> float:
    basis = np.linalg.svd(relative_velocity[None, :])[2][1:]
    relative = basis @ (covariances[0][:3, :3] + covariances[1][:3, :3]) @ basis.T
    return float(np.linalg.slogdet(relative)[1])


def evaluate_strategies(trial: dict[str, Any], seed: int, condition: dict[str, Any]) -> list[dict[str, Any]]:
    """Run every strategy on one scenario, re-screen, and score against truth."""
    context, payload = trial["context"], trial["trial"]
    tca, truth_miss = context["tca_utc"], trial["truth"]["miss_km"]
    truth_tca = [propagate_cowell_j2(trial["truth_start"][k], ARC_SECONDS) for k in ("object_a", "object_b")]

    rows: list[dict[str, Any]] = []
    prior: dict[str, Any] = {}
    for strategy in STRATEGIES:
        chooser = None
        policy = {"NONE": "CATALOGUE_ONLY", "DECISION_IMPACT_PLANE": "DECISION_IMPACT"}.get(strategy, strategy)
        if strategy == "RANDOM":
            def chooser(slot: int, eligible: list[str]) -> str:
                return eligible[int(_rng(trial["geometry"], seed, slot, "random").integers(len(eligible)))]
        out = _evaluate_policy_on_trial(
            context, payload, policy, max_observations=condition["budget"],
            enable_anomaly_covariance=False, chooser=chooser,
            encounter_plane=strategy == "DECISION_IMPACT_PLANE", return_states=True,
        )
        states = [np.array(s) for s in out["states_tca"]]
        covariances = [np.array(c) for c in out["covs_tca"]]
        approach = closest_approach(states[0], states[1], tca)
        relative_velocity = states[1][3:] - states[0][3:]
        log_det = _plane_log_det(covariances, relative_velocity)
        relative = states[1][:3] - states[0][:3]
        relative = relative - relative_velocity * float(relative @ relative_velocity) / float(relative_velocity @ relative_velocity)
        unit = relative / max(float(np.linalg.norm(relative)), 1e-12)
        if strategy == "NONE":
            prior = {"miss_km": approach["miss_km"], "log_det": log_det}
        rows.append({
            "strategy": strategy,
            "geometry": trial["geometry"],
            "seed": seed,
            "true_miss_km": truth_miss,
            "prior_miss_km": prior["miss_km"],
            "miss_km": approach["miss_km"],
            "tca_error_s": abs(approach["tca_offset_s"]),
            "position_error_km": math.sqrt(sum(float(np.sum((s[:3] - t[:3]) ** 2)) for s, t in zip(states, truth_tca))),
            "miss_sigma_km": math.sqrt(float(unit @ (covariances[0][:3, :3] + covariances[1][:3, :3]) @ unit)),
            "information_gain_nats": 0.5 * (prior["log_det"] - log_det),
            "observations": out["total_observations"],
        })
    return rows


def run_trial(
    geometry_index: int,
    seed: int,
    condition_name: str,
    *,
    geometries: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    condition = CONDITIONS[condition_name]
    geom_list = geometries if geometries is not None else select_geometries()
    trial = build_trial(geom_list[geometry_index], seed, condition)
    return [{**row, "condition": condition_name} for row in evaluate_strategies(trial, seed, condition)]


def _wrong(row: dict[str, Any], threshold: float) -> bool:
    return (row["miss_km"] < threshold) != (row["true_miss_km"] < threshold)


def summarise(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Per-strategy decision and estimation metrics."""
    out: dict[str, Any] = {}
    for strategy in dict.fromkeys(r["strategy"] for r in rows):
        mine = [r for r in rows if r["strategy"] == strategy]
        entry: dict[str, Any] = {}
        for threshold in THRESHOLDS_KM:
            close = [r for r in mine if r["true_miss_km"] < threshold]
            far = [r for r in mine if r["true_miss_km"] >= threshold]
            missed = sum(r["miss_km"] >= threshold for r in close)
            false = sum(r["miss_km"] < threshold for r in far)
            changed = [r for r in mine if (r["miss_km"] < threshold) != (r["prior_miss_km"] < threshold)]
            right = sum(not _wrong(r, threshold) for r in changed)
            entry[f"at_{threshold:g}_km"] = {
                "trials": len(mine), "close": len(close), "missed": missed, "false_alerts": false,
                "missed_rate": missed / len(close) if close else None,
                "false_alert_rate": false / len(far) if far else None,
                "error_rate": (missed + false) / len(mine),
                "changed_right": right, "changed_wrong": len(changed) - right,
            }
        for key, values in {
            "miss_error_km": [abs(r["miss_km"] - r["true_miss_km"]) for r in mine],
            "tca_error_s": [r["tca_error_s"] for r in mine],
            "position_error_km": [r["position_error_km"] for r in mine],
            "miss_sigma_km": [r["miss_sigma_km"] for r in mine],
            "information_gain_nats": [r["information_gain_nats"] for r in mine],
            "observations": [r["observations"] for r in mine],
        }.items():
            entry[key] = {"mean": float(np.mean(values)), "median": float(np.median(values))}
        out[strategy] = entry
    return out


def paired_error_difference(
    rows: list[dict[str, Any]], first: str, second: str, threshold: float, resamples: int = 4000
) -> dict[str, Any]:
    """Decision error rate of ``first`` minus ``second`` on the same scenarios.

    The bootstrap resamples scenarios (geometry, seed), keeping every condition of
    a scenario together.
    """
    wrong: dict[tuple, dict[str, int]] = {}
    for r in rows:
        if r["strategy"] in (first, second):
            wrong.setdefault((r["geometry"], r["seed"], r["condition"]), {})[r["strategy"]] = int(_wrong(r, threshold))
    clusters: dict[tuple, list[int]] = {}
    for (geometry, seed, _), pair in wrong.items():
        clusters.setdefault((geometry, seed), []).append(pair[first] - pair[second])
    totals = np.array([sum(v) for v in clusters.values()], dtype=float)
    sizes = np.array([len(v) for v in clusters.values()], dtype=float)
    picks = np.random.default_rng(0).integers(len(totals), size=(resamples, len(totals)))
    means = totals[picks].sum(axis=1) / sizes[picks].sum(axis=1)
    return {
        "first": first, "second": second, "threshold_km": threshold, "pairs": len(wrong),
        "difference": float(totals.sum() / sizes.sum()),
        "ci95": [float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))],
        "only_first_wrong": sum(p[first] > p[second] for p in wrong.values()),
        "only_second_wrong": sum(p[second] > p[first] for p in wrong.values()),
    }
