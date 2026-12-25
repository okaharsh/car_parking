"""Milestone 1 scenario selection, fast spatial/temporal screening, and no-anomaly control."""

from __future__ import annotations

import json
import math
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import numpy as np
from scipy.integrate import solve_ivp
from scipy.optimize import minimize_scalar
from scipy.spatial import cKDTree
from sgp4.api import SatrecArray, jday

from backend.orbital.propagator import parse_epoch
from backend.screening.conjunction import (
    initialize_satellite,
    propagate_satrec,
    risk_band,
)


EARTH_MU_KM3_S2 = 398600.4418
WGS84_RE_KM = 6378.137
EARTH_J2 = 1.08262668e-3

# Verified non-docked crossing pair from Dec-7 baseline (commit e95bde2)
DEFAULT_SCENARIO_NORADS = (30802, 33741)
DEFAULT_SCREEN_START_UTC = datetime(2026, 12, 7, 17, 0, 0, tzinfo=timezone.utc)
DEFAULT_RETASKING_ARC_MINUTES = 30.0
RETASKING_REFERENCE_PATH = Path(__file__).resolve().parents[2] / "data" / "retasking_reference_pair.json"


def load_retasking_reference_pair(path: Path = RETASKING_REFERENCE_PATH) -> list[dict[str, Any]]:
    """Load the deterministic Dec-7 reference pair fixture for controlled retasking replay."""
    payload = json.loads(path.read_text(encoding="utf-8"))
    records = payload.get("records") if isinstance(payload, dict) else payload
    if not isinstance(records, list) or len(records) < 2:
        raise ValueError(f"Invalid retasking reference fixture at {path}")
    return [dict(rec) for rec in records]


# Below this relative speed (1 mm/s) the straight-line closest approach and the encounter
# plane are numerical noise, so the pair is treated as not moving relative to each other.
MIN_RELATIVE_SPEED_KM_S = 1e-6


def require_shape(value: Any, shape: tuple[int, ...], name: str) -> np.ndarray:
    """``value`` as a finite float array of exactly ``shape``; anything else is rejected.

    Without this a short state slices to an empty velocity, which looks like a pair
    with no relative motion and yields a plausible answer.
    """
    try:
        array = np.asarray(value, dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be numbers with shape {shape}") from exc
    if array.shape != shape:
        raise ValueError(f"{name} must have shape {shape}, got {array.shape}")
    if not np.isfinite(array).all():
        raise ValueError(f"{name} must be finite")
    return array


def relative_motion_is_degenerate(relative_velocity: np.ndarray) -> bool:
    return float(np.linalg.norm(relative_velocity)) < MIN_RELATIVE_SPEED_KM_S


def encounter_plane_projector(relative_velocity: np.ndarray) -> np.ndarray:
    """Projector onto the plane normal to the relative velocity.

    With no relative motion there is no such plane: the separation is constant and every
    direction counts, so the projector is the identity.
    """
    relative_velocity = require_shape(relative_velocity, (3,), "relative velocity")
    if relative_motion_is_degenerate(relative_velocity):
        return np.eye(3)
    unit = relative_velocity / np.linalg.norm(relative_velocity)
    return np.eye(3) - np.outer(unit, unit)


def linear_closest_approach(state_a: np.ndarray, state_b: np.ndarray) -> tuple[np.ndarray, float]:
    """Miss vector (a - b, km) and time offset (s) of closest approach near the states' epoch.

    Treats the relative motion as a straight line, which holds to within metres a
    few seconds from closest approach. The separation at a fixed time is not the
    miss distance: at 15 km/s one second of timing error adds 15 km.
    """
    relative = require_shape(state_a, (6,), "state_a") - require_shape(state_b, (6,), "state_b")
    r, v = relative[:3], relative[3:]
    speed_sq = float(v @ v)
    offset_s = 0.0 if relative_motion_is_degenerate(v) else -float(r @ v) / speed_sq
    miss = r + v * offset_s
    if not (np.isfinite(speed_sq) and np.isfinite(offset_s) and np.isfinite(miss).all()):
        raise ValueError("closest approach overflowed; states are out of range")
    return miss, offset_s


def refine_tca_precise(
    start: datetime,
    end: datetime,
    state_provider: Callable[[datetime], tuple[list[float], list[float]]],
) -> tuple[datetime, float, list[float], int]:
    """Minimize squared separation using relative seconds [0, duration] so SciPy
    tolerance scales cleanly to sub-millisecond TCA accuracy.
    """
    duration_seconds = max(0.0, (end - start).total_seconds())
    if duration_seconds <= 0.0:
        pa, pb = state_provider(start)
        diff = [a - b for a, b in zip(pa, pb)]
        return start, math.sqrt(sum(d * d for d in diff)), diff, 0

    def objective(rel_seconds: float) -> float:
        ts = start + timedelta(seconds=float(rel_seconds))
        pa, pb = state_provider(ts)
        diff = [a - b for a, b in zip(pa, pb)]
        return sum(d * d for d in diff)

    result = minimize_scalar(
        objective,
        bounds=(0.0, duration_seconds),
        method="bounded",
        options={"xatol": 1e-6},
    )
    if not result.success:
        raise RuntimeError(f"TCA refinement failed: {result.message}")

    tca = start + timedelta(seconds=float(result.x))
    pa, pb = state_provider(tca)
    diff = [a - b for a, b in zip(pa, pb)]
    miss_distance = math.sqrt(sum(d * d for d in diff))
    return tca, miss_distance, diff, int(getattr(result, "nit", 0))


def fast_screen_catalogue(
    records: list[dict[str, Any]],
    start_utc: datetime = DEFAULT_SCREEN_START_UTC,
    hours: float = 4.0,
    step_seconds: float = 10.0,
    miss_threshold_km: float = 10.0,
    min_rel_speed_km_s: float = 1.0,
    max_object_speed_km_s: float = 8.0,
) -> dict[str, Any]:
    """Screen an OMM catalogue using vectorized SGP4 (SatrecArray), spatial KD-trees,
    altitude-shell filtering, and linear closest-approach lower bounds prior to
    sub-millisecond TCA refinement.
    """
    t_wall0 = time.perf_counter()
    start_utc = start_utc.astimezone(timezone.utc)
    satrecs = []
    valid_records = []
    init_errors = []

    for idx, rec in enumerate(records):
        try:
            satrecs.append(initialize_satellite(rec))
            valid_records.append(rec)
        except Exception as exc:
            init_errors.append({"index": idx, "norad_cat_id": rec.get("NORAD_CAT_ID"), "error": str(exc)})

    n_obj = len(satrecs)
    steps = int(round((hours * 3600.0) / step_seconds)) + 1
    timestamps = [start_utc + timedelta(seconds=i * step_seconds) for i in range(steps)]
    jds = np.empty(steps, dtype=np.float64)
    frs = np.empty(steps, dtype=np.float64)
    for k, dt in enumerate(timestamps):
        jds[k], frs[k] = jday(dt.year, dt.month, dt.day, dt.hour, dt.minute, dt.second + dt.microsecond / 1e6)

    arr = SatrecArray(satrecs)
    errs, pos, vel = arr.sgp4(jds, frs)
    t_prop = time.perf_counter() - t_wall0

    radii = np.linalg.norm(pos, axis=2)
    r_min = radii.min(axis=1)
    r_max = radii.max(axis=1)

    # Conservative search radius guarantees zero missed crossings up to 2 * max_object_speed_km_s
    max_rel_speed = 2.0 * max_object_speed_km_s
    max_search_radius = miss_threshold_km + max_rel_speed * step_seconds + 2.0

    best_by_pair: dict[tuple[int, int], dict[str, Any]] = {}
    broad_candidates = 0
    refinement_count = 0

    for ti in range(steps - 1):
        tree = cKDTree(pos[:, ti, :])
        pairs = tree.query_pairs(r=max_search_radius, output_type="ndarray")
        if len(pairs) == 0:
            continue

        i = pairs[:, 0]
        j = pairs[:, 1]
        shell_ok = np.maximum(r_min[i] - r_max[j], r_min[j] - r_max[i]) <= (miss_threshold_km + 2.0)
        i, j = i[shell_ok], j[shell_ok]
        if len(i) == 0:
            continue

        dr0 = pos[i, ti] - pos[j, ti]
        dv0 = vel[i, ti] - vel[j, ti]
        vrel = np.linalg.norm(dv0, axis=1)
        fast_ok = vrel >= min_rel_speed_km_s
        i, j, dr0, dv0 = i[fast_ok], j[fast_ok], dr0[fast_ok], dv0[fast_ok]
        if len(i) == 0:
            continue

        dv_avg = 0.5 * (dv0 + (vel[i, ti + 1] - vel[j, ti + 1]))
        dv2 = np.sum(dv_avg * dv_avg, axis=1)
        t_lin = np.where(
            dv2 > 1e-8,
            np.clip(-np.sum(dr0 * dv_avg, axis=1) / np.maximum(dv2, 1e-8), 0.0, step_seconds),
            0.0,
        )
        d_lin = np.linalg.norm(dr0 + t_lin[:, None] * dv_avg, axis=1)
        keep = d_lin <= (miss_threshold_km + 2.0)
        broad_candidates += int(np.count_nonzero(keep))

        for ii, jj in zip(i[keep].tolist(), j[keep].tolist()):
            if int(errs[ii, ti]) != 0 or int(errs[jj, ti]) != 0:
                continue
            refinement_count += 1

            def provider(ts: datetime, sa=satrecs[ii], sb=satrecs[jj]):
                pa, _, _ = propagate_satrec(sa, ts)
                pb, _, _ = propagate_satrec(sb, ts)
                return pa, pb

            tca, miss, diff, nit = refine_tca_precise(timestamps[ti], timestamps[ti + 1], provider)
            if miss <= miss_threshold_km:
                pa, va, _ = propagate_satrec(satrecs[ii], tca)
                pb, vb, _ = propagate_satrec(satrecs[jj], tca)
                vrel_tca = float(np.linalg.norm(np.array(va) - np.array(vb)))
                if vrel_tca >= min_rel_speed_km_s:
                    pair_key = (min(ii, jj), max(ii, jj))
                    if pair_key not in best_by_pair or miss < best_by_pair[pair_key]["miss_distance_km"]:
                        ra, rb = valid_records[ii], valid_records[jj]
                        best_by_pair[pair_key] = {
                            "object_a": {
                                "object_name": str(ra["OBJECT_NAME"]),
                                "norad_cat_id": int(ra["NORAD_CAT_ID"]),
                                "object_id": str(ra["OBJECT_ID"]),
                                "epoch": str(ra["EPOCH"]),
                                "source_groups": list(ra.get("SOURCE_GROUPS") or []),
                            },
                            "object_b": {
                                "object_name": str(rb["OBJECT_NAME"]),
                                "norad_cat_id": int(rb["NORAD_CAT_ID"]),
                                "object_id": str(rb["OBJECT_ID"]),
                                "epoch": str(rb["EPOCH"]),
                                "source_groups": list(rb.get("SOURCE_GROUPS") or []),
                            },
                            "tca_utc": tca.isoformat().replace("+00:00", "Z"),
                            "miss_distance_km": float(miss),
                            "relative_velocity_km_s": float(vrel_tca),
                            "relative_position_teme_km": [float(v) for v in diff],
                            "risk_band": risk_band(miss),
                            "refinement_iterations": nit,
                            "state_a_tca": {"position_km": pa, "velocity_km_s": va},
                            "state_b_tca": {"position_km": pb, "velocity_km_s": vb},
                        }

    events = sorted(best_by_pair.values(), key=lambda e: e["miss_distance_km"])
    elapsed = time.perf_counter() - t_wall0
    return {
        "metadata": {
            "start_utc": start_utc.isoformat().replace("+00:00", "Z"),
            "hours": hours,
            "step_seconds": step_seconds,
            "miss_threshold_km": miss_threshold_km,
            "min_rel_speed_km_s": min_rel_speed_km_s,
            "objects_screened": n_obj,
            "init_errors": init_errors,
            "broad_candidate_intervals": broad_candidates,
            "refinement_count": refinement_count,
            "event_count": len(events),
            "propagation_seconds": round(t_prop, 4),
            "runtime_seconds": round(elapsed, 4),
        },
        "events": events,
    }


def select_crossing_scenario(
    records: list[dict[str, Any]] | None = None,
    norad_pair: tuple[int, int] = DEFAULT_SCENARIO_NORADS,
    start_utc: datetime = DEFAULT_SCREEN_START_UTC,
    hours: float = 4.0,
    use_reference_fixture: bool = True,
) -> dict[str, Any]:
    """Select and validate a specific non-docked crossing pair from OMM records.

    For the canonical Stage 2A/2B/2C controlled replay (`DEFAULT_SCENARIO_NORADS` at
    `DEFAULT_SCREEN_START_UTC`), uses the frozen Dec-7 reference fixture (`data/retasking_reference_pair.json`)
    when available so live CelesTrak updates do not alter calibrated benchmark baselines.
    """
    norad_a, norad_b = int(norad_pair[0]), int(norad_pair[1])
    is_canonical_ref = (
        use_reference_fixture
        and (norad_a, norad_b) == DEFAULT_SCENARIO_NORADS
        and start_utc == DEFAULT_SCREEN_START_UTC
        and RETASKING_REFERENCE_PATH.exists()
    )

    if records is not None:
        by_norad = {int(r["NORAD_CAT_ID"]): r for r in records}
        if norad_a not in by_norad or norad_b not in by_norad:
            raise KeyError(f"Requested scenario NORAD pair {norad_pair} not present in catalogue")

    reference_fixture_used = False
    if is_canonical_ref:
        ref_by_norad = {int(r["NORAD_CAT_ID"]): r for r in load_retasking_reference_pair()}
        if norad_a in ref_by_norad and norad_b in ref_by_norad:
            rec_a = ref_by_norad[norad_a]
            rec_b = ref_by_norad[norad_b]
            reference_fixture_used = True
        elif records is not None:
            rec_a = by_norad[norad_a]
            rec_b = by_norad[norad_b]
        else:
            raise KeyError(f"Requested scenario NORAD pair {norad_pair} not present in reference fixture")
    else:
        if records is None:
            from backend.orbital.propagator import load_catalogue
            records = load_catalogue()
            by_norad = {int(r["NORAD_CAT_ID"]): r for r in records}
            if norad_a not in by_norad or norad_b not in by_norad:
                raise KeyError(f"Requested scenario NORAD pair {norad_pair} not present in catalogue")
        rec_a = by_norad[norad_a]
        rec_b = by_norad[norad_b]

    screened = fast_screen_catalogue(
        [rec_a, rec_b],
        start_utc=start_utc,
        hours=hours,
        step_seconds=10.0,
        miss_threshold_km=25.0,
        min_rel_speed_km_s=1.0,
    )
    if not screened["events"]:
        raise RuntimeError(f"No crossing encounter found for pair {norad_pair} within {hours}h")

    return {
        "record_a": rec_a,
        "record_b": rec_b,
        "event": screened["events"][0],
        "screening_metadata": screened["metadata"],
        "reference_fixture_used": reference_fixture_used,
    }


def _cowell_j2_rhs(_t: float, y: np.ndarray) -> np.ndarray:
    x, yv, z, vx, vy, vz = y
    r2 = x * x + yv * yv + z * z
    r = math.sqrt(r2)
    r3 = r2 * r
    r5 = r3 * r2
    z2_r2 = (z * z) / r2
    c = 1.5 * EARTH_J2 * EARTH_MU_KM3_S2 * (WGS84_RE_KM * WGS84_RE_KM) / r5
    ax = -EARTH_MU_KM3_S2 * x / r3 + c * x * (5.0 * z2_r2 - 1.0)
    ay = -EARTH_MU_KM3_S2 * yv / r3 + c * yv * (5.0 * z2_r2 - 1.0)
    az = -EARTH_MU_KM3_S2 * z / r3 + c * z * (5.0 * z2_r2 - 3.0)
    return np.array([vx, vy, vz, ax, ay, az], dtype=np.float64)


def propagate_cowell_j2(
    state_6d: np.ndarray | list[float],
    duration_seconds: float,
    rtol: float = 1e-12,
    atol: float = 1e-14,
) -> np.ndarray:
    """Numerically integrate 6D TEME state (km, km/s) under Earth monopole + J2 gravity."""
    y0 = np.asarray(state_6d, dtype=np.float64)
    if y0.shape != (6,):
        raise ValueError("state_6d must have shape (6,)")
    if abs(duration_seconds) < 1e-12:
        return y0.copy()

    sol = solve_ivp(
        _cowell_j2_rhs,
        (0.0, float(duration_seconds)),
        y0,
        method="DOP853",
        rtol=rtol,
        atol=atol,
    )
    if not sol.success:
        raise RuntimeError(f"Cowell+J2 integration failed: {sol.message}")
    return sol.y[:, -1].copy()


def run_matched_dynamics_no_anomaly_control(
    record_a: dict[str, Any],
    record_b: dict[str, Any],
    tca_utc: datetime,
    arc_minutes: float = DEFAULT_RETASKING_ARC_MINUTES,
) -> dict[str, Any]:
    """Consistent dynamics no-anomaly control: both nominal filter and simulated truth
    start from a common SGP4 anchor state at t_TCA - arc_minutes and integrate using the
    same Cowell+J2 force model (nominal DOP853 rtol=1e-10 vs high-accuracy truth 1e-12)
    with zero injected manoeuvre.
    """
    from backend.retasking.uncertainty import SimulatedCovarianceModel, UncertaintyPropagator

    tca_utc = tca_utc.astimezone(timezone.utc)
    arc_seconds = float(arc_minutes) * 60.0
    t_anchor = tca_utc - timedelta(seconds=arc_seconds)

    sat_a = initialize_satellite(record_a)
    sat_b = initialize_satellite(record_b)
    pa_anc, va_anc, _ = propagate_satrec(sat_a, t_anchor)
    pb_anc, vb_anc, _ = propagate_satrec(sat_b, t_anchor)
    xa0 = np.array(pa_anc + va_anc, dtype=np.float64)
    xb0 = np.array(pb_anc + vb_anc, dtype=np.float64)

    # Nominal filter dynamics (rtol=1e-10, atol=1e-12) vs reference truth (rtol=1e-12, atol=1e-14)
    xa_nom = propagate_cowell_j2(xa0, arc_seconds, rtol=1e-10, atol=1e-12)
    xb_nom = propagate_cowell_j2(xb0, arc_seconds, rtol=1e-10, atol=1e-12)
    xa_true = propagate_cowell_j2(xa0, arc_seconds, rtol=1e-12, atol=1e-14)
    xb_true = propagate_cowell_j2(xb0, arc_seconds, rtol=1e-12, atol=1e-14)

    cov_model = SimulatedCovarianceModel("baseline")
    propagator = UncertaintyPropagator(cov_model=cov_model)
    age_a = max(0.0, (t_anchor - parse_epoch(record_a["EPOCH"])).total_seconds() / 3600.0)
    age_b = max(0.0, (t_anchor - parse_epoch(record_b["EPOCH"])).total_seconds() / 3600.0)
    p_a_tca = propagator.propagate(xa0, cov_model.build_teme_covariance(xa0[:3], xa0[3:], age_a), arc_seconds)["covariance_teme"]
    p_b_tca = propagator.propagate(xb0, cov_model.build_teme_covariance(xb0[:3], xb0[3:], age_b), arc_seconds)["covariance_teme"]

    def _residual(x_true: np.ndarray, x_nom: np.ndarray, p_tca: np.ndarray) -> dict[str, Any]:
        dr = x_true[:3] - x_nom[:3]
        dv = x_true[3:] - x_nom[3:]
        nis_pos = float(dr.T @ np.linalg.inv(p_tca[:3, :3]) @ dr)
        return {
            "position_residual_km": float(np.linalg.norm(dr)),
            "velocity_residual_km_s": float(np.linalg.norm(dv)),
            "position_nis_vs_propagated_cov": nis_pos,
        }

    miss_nom = float(np.linalg.norm(xa_nom[:3] - xb_nom[:3]))
    miss_true = float(np.linalg.norm(xa_true[:3] - xb_true[:3]))

    return {
        "control_type": "MATCHED_COWELL_J2_NO_ANOMALY_CONTROL",
        "t_anchor_utc": t_anchor.isoformat().replace("+00:00", "Z"),
        "tca_utc": tca_utc.isoformat().replace("+00:00", "Z"),
        "arc_minutes": float(arc_minutes),
        "miss_distance_nominal_km": miss_nom,
        "miss_distance_truth_km": miss_true,
        "miss_distance_residual_km": abs(miss_true - miss_nom),
        "object_a_control": _residual(xa_true, xa_nom, p_a_tca),
        "object_b_control": _residual(xb_true, xb_nom, p_b_tca),
    }


def run_no_anomaly_control(
    record_a: dict[str, Any],
    record_b: dict[str, Any],
    tca_utc: datetime,
    arc_minutes: float = DEFAULT_RETASKING_ARC_MINUTES,
) -> dict[str, Any]:
    """Documented model-mismatch check comparing nominal SGP4 against Cowell+J2
    anchored at t_TCA - arc_minutes (kept distinct from manoeuvre detection).
    """
    from backend.retasking.uncertainty import SimulatedCovarianceModel, teme_to_ric_matrix

    tca_utc = tca_utc.astimezone(timezone.utc)
    arc_seconds = float(arc_minutes) * 60.0
    t_anchor = tca_utc - timedelta(seconds=arc_seconds)

    sat_a = initialize_satellite(record_a)
    sat_b = initialize_satellite(record_b)

    pa_anc, va_anc, _ = propagate_satrec(sat_a, t_anchor)
    pb_anc, vb_anc, _ = propagate_satrec(sat_b, t_anchor)
    xa_num = propagate_cowell_j2(pa_anc + va_anc, arc_seconds)
    xb_num = propagate_cowell_j2(pb_anc + vb_anc, arc_seconds)

    pa_sgp, va_sgp, _ = propagate_satrec(sat_a, tca_utc)
    pb_sgp, vb_sgp, _ = propagate_satrec(sat_b, tca_utc)
    xa_sgp = np.array(pa_sgp + va_sgp, dtype=np.float64)
    xb_sgp = np.array(pb_sgp + vb_sgp, dtype=np.float64)

    miss_sgp4 = float(np.linalg.norm(xa_sgp[:3] - xb_sgp[:3]))
    miss_cowell = float(np.linalg.norm(xa_num[:3] - xb_num[:3]))

    cov_model = SimulatedCovarianceModel(profile="baseline")
    p_ric_a = cov_model.build_ric_covariance(age_hours=max(0.0, (tca_utc - parse_epoch(record_a["EPOCH"])).total_seconds() / 3600.0))
    p_ric_b = cov_model.build_ric_covariance(age_hours=max(0.0, (tca_utc - parse_epoch(record_b["EPOCH"])).total_seconds() / 3600.0))

    def _drift_report(x_num: np.ndarray, x_sgp: np.ndarray, p_ric: np.ndarray) -> dict[str, Any]:
        diff_teme = x_num[:3] - x_sgp[:3]
        q_t2r = teme_to_ric_matrix(x_sgp[:3], x_sgp[3:])
        diff_ric = q_t2r @ diff_teme
        p_pos_ric = p_ric[:3, :3]
        mahal_sq = float(diff_ric.T @ np.linalg.inv(p_pos_ric) @ diff_ric)
        return {
            "position_drift_km": float(np.linalg.norm(diff_teme)),
            "velocity_drift_km_s": float(np.linalg.norm(x_num[3:] - x_sgp[3:])),
            "ric_drift_km": [float(v) for v in diff_ric],
            "mahalanobis_d2_vs_baseline_pos": mahal_sq,
            "mahalanobis_sigma": math.sqrt(max(0.0, mahal_sq)),
        }

    return {
        "control_type": "NO_ANOMALY_SGP4_VS_COWELL_J2",
        "t_anchor_utc": t_anchor.isoformat().replace("+00:00", "Z"),
        "tca_utc": tca_utc.isoformat().replace("+00:00", "Z"),
        "arc_minutes": float(arc_minutes),
        "miss_distance_sgp4_km": miss_sgp4,
        "miss_distance_cowell_j2_km": miss_cowell,
        "miss_distance_model_mismatch_km": abs(miss_cowell - miss_sgp4),
        "object_a_mismatch": _drift_report(xa_num, xa_sgp, p_ric_a),
        "object_b_mismatch": _drift_report(xb_num, xb_sgp, p_ric_b),
    }
