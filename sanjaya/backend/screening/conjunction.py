"""Prototype SGP4 conjunction screening in the TEME frame."""

from __future__ import annotations

import argparse
import itertools
import json
import math
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

import numpy as np
from scipy.optimize import minimize_scalar
from scipy.spatial import cKDTree
from sgp4.api import SGP4_ERRORS, Satrec, SatrecArray, jday
from sgp4.omm import initialize


PROJECT_ROOT = Path(__file__).resolve().parents[2]
CATALOGUE_PATH = PROJECT_ROOT / "data" / "omm_catalogue.json"
OUTPUT_PATH = PROJECT_ROOT / "data" / "conjunction_events.json"

EARTH_RADIUS_KM = 6378.137

REQUIRED_FIELDS = (
    "OBJECT_NAME", "OBJECT_ID", "EPOCH", "MEAN_MOTION", "ECCENTRICITY",
    "INCLINATION", "RA_OF_ASC_NODE", "ARG_OF_PERICENTER", "MEAN_ANOMALY",
    "NORAD_CAT_ID",
)


class ScreeningConfig:
    def __init__(
        self,
        prediction_hours: float = 24.0,
        time_step_seconds: float = 300.0,
        miss_distance_threshold_km: float = 25.0,
        broad_radius_margin_km: float = 500.0,
        min_relative_velocity_km_s: float = 1.0,
    ) -> None:
        if prediction_hours <= 0:
            raise ValueError("prediction_hours must be positive")
        if time_step_seconds <= 0:
            raise ValueError("time_step_seconds must be positive")
        if miss_distance_threshold_km < 0:
            raise ValueError("miss_distance_threshold_km cannot be negative")
        if broad_radius_margin_km < 0:
            raise ValueError("broad_radius_margin_km cannot be negative")
        if min_relative_velocity_km_s < 0:
            raise ValueError("min_relative_velocity_km_s cannot be negative")

        self.prediction_hours = float(prediction_hours)
        self.time_step_seconds = float(time_step_seconds)
        self.miss_distance_threshold_km = float(miss_distance_threshold_km)
        self.broad_radius_margin_km = float(broad_radius_margin_km)
        self.min_relative_velocity_km_s = float(min_relative_velocity_km_s)


def load_catalogue(path: Path = CATALOGUE_PATH) -> list[dict]:
    try:
        records = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise RuntimeError(f"Catalogue file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Catalogue contains invalid JSON: {path}") from exc
    if not isinstance(records, list):
        raise RuntimeError("OMM catalogue JSON must be a list")
    return records


def parse_epoch(text: str) -> datetime:
    value = str(text).strip()
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    epoch = datetime.fromisoformat(value)
    if epoch.tzinfo is None:
        epoch = epoch.replace(tzinfo=timezone.utc)
    return epoch.astimezone(timezone.utc)


def _omm_fields(record: dict) -> dict[str, str]:
    fields = {key: str(value) for key, value in record.items()}
    defaults = {
        "EPHEMERIS_TYPE": "0",
        "CLASSIFICATION_TYPE": "U",
        "ELEMENT_SET_NO": "999",
        "REV_AT_EPOCH": "0",
        "BSTAR": "0.0",
        "MEAN_MOTION_DOT": "0.0",
        "MEAN_MOTION_DDOT": "0.0",
    }
    for key, value in defaults.items():
        fields.setdefault(key, value)
    return fields


def initialize_satellite(record: dict) -> Satrec:
    if not isinstance(record, dict):
        raise ValueError("OMM record must be a JSON object")
    missing = [field for field in REQUIRED_FIELDS if field not in record or record[field] is None]
    if missing:
        raise ValueError("missing required OMM fields: " + ", ".join(missing))

    numeric_fields = REQUIRED_FIELDS[3:]
    for field in numeric_fields:
        try:
            value = float(record[field])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"invalid numeric OMM field: {field}") from exc
        if not math.isfinite(value):
            raise ValueError(f"invalid numeric OMM field: {field}")

    if not 0.0 <= float(record["ECCENTRICITY"]) < 1.0:
        raise ValueError("ECCENTRICITY must be in the range [0, 1)")

    satrec = Satrec()
    initialize(satrec, _omm_fields(record))
    return satrec


class SGP4PropagationError(RuntimeError):
    """A propagation error with the library error code and explanation."""

    def __init__(self, code: int) -> None:
        self.code = int(code)
        explanation = SGP4_ERRORS.get(self.code, "unknown SGP4 error")
        super().__init__(f"SGP4 error {self.code}: {explanation}")


def propagate_satrec(satrec: Satrec, timestamp: datetime) -> tuple[list[float], list[float], int]:
    timestamp = timestamp.astimezone(timezone.utc)
    seconds = timestamp.second + timestamp.microsecond / 1_000_000.0
    jd, fr = jday(timestamp.year, timestamp.month, timestamp.day, timestamp.hour,
                  timestamp.minute, seconds)
    error, position, velocity = satrec.sgp4(jd, fr)
    error_code = int(error)
    if error_code != 0:
        raise SGP4PropagationError(error_code)

    position = [float(value) for value in position]
    velocity = [float(value) for value in velocity]
    if not all(math.isfinite(value) for value in position + velocity):
        raise ValueError("SGP4 returned non-finite TEME coordinates")
    return position, velocity, error_code


def relative_state(
    state_a: tuple[list[float], list[float], int],
    state_b: tuple[list[float], list[float], list[float], int] | tuple[list[float], list[float], int],
) -> tuple[list[float], list[float], int]:
    """Not used for public screening; retained to keep state handling explicit."""
    raise NotImplementedError


def altitude_radius_broad_phase(
    radius_a_km: float,
    radius_b_km: float,
    miss_threshold_km: float,
    broad_radius_margin_km: float,
) -> bool:
    """Return True if a pair could be within the screening threshold."""
    return abs(radius_a_km - radius_b_km) <= miss_threshold_km + broad_radius_margin_km


def speed_aware_interval_filter(
    distance_start_km: float,
    distance_end_km: float,
    relative_speed_start_km_s: float,
    relative_speed_end_km_s: float,
    interval_seconds: float,
    threshold_km: float,
) -> bool:
    """Conservative lower-bound style interval check using endpoints and relative speed."""
    max_relative_speed = max(relative_speed_start_km_s, relative_speed_end_km_s)
    possible_start = distance_start_km - max_relative_speed * interval_seconds
    possible_end = distance_end_km - max_relative_speed * interval_seconds
    return min(distance_start_km, distance_end_km, possible_start, possible_end) <= threshold_km


def risk_band(miss_distance_km: float) -> str:
    """Prototype miss-distance category; not a collision probability."""
    if miss_distance_km < 1.0:
        return "PROTOTYPE_HIGH_ALERT"
    if miss_distance_km < 5.0:
        return "PROTOTYPE_MEDIUM_ALERT"
    if miss_distance_km < 25.0:
        return "PROTOTYPE_LOW_ALERT"
    return "PROTOTYPE_MONITOR"


def refine_tca(
    start: datetime,
    end: datetime,
    state_provider: Callable[[datetime], tuple[list[float], list[float]]],
) -> tuple[datetime, float, list[float]]:
    """Minimize relative-position squared norm over one interval."""
    start_seconds = start.timestamp()
    end_seconds = end.timestamp()

    def objective(seconds: float) -> float:
        timestamp = datetime.fromtimestamp(seconds, timezone.utc)
        position_a, position_b = state_provider(timestamp)
        difference = [a - b for a, b in zip(position_a, position_b)]
        return sum(value * value for value in difference)

    result = minimize_scalar(objective, bounds=(start_seconds, end_seconds), method="bounded")
    if not result.success:
        raise RuntimeError(f"TCA refinement failed: {result.message}")

    tca = datetime.fromtimestamp(float(result.x), timezone.utc)
    position_a, position_b = state_provider(tca)
    difference = [a - b for a, b in zip(position_a, position_b)]
    miss_distance = math.sqrt(sum(value * value for value in difference))
    return tca, miss_distance, difference


def screen_pairs(
    records: list[dict],
    config: ScreeningConfig | None = None,
    start_utc: datetime | None = None,
) -> dict:
    """Screen a catalogue using repeated SGP4 propagation, never snapshot interpolation."""
    config = config or ScreeningConfig()
    if start_utc is None:
        start_utc = datetime.now(timezone.utc)
    start_utc = start_utc.astimezone(timezone.utc)
    run_started = time.perf_counter()

    satrec_entries: list[dict] = []
    initialization_errors: list[dict] = []
    for index, record in enumerate(records):
        try:
            satrec = initialize_satellite(record)
            satrec_entries.append({
                "index": index,
                "record": record,
                "satrec": satrec,
                "epoch": parse_epoch(str(record["EPOCH"])),
            })
        except Exception as exc:
            initialization_errors.append({
                "catalogue_index": index,
                "object_name": str(record.get("OBJECT_NAME", "unknown")) if isinstance(record, dict) else "unknown",
                "norad_cat_id": record.get("NORAD_CAT_ID") if isinstance(record, dict) else None,
                "object_id": record.get("OBJECT_ID") if isinstance(record, dict) else None,
                "error": str(exc),
            })

    step = timedelta(seconds=config.time_step_seconds)
    end_utc = start_utc + timedelta(hours=config.prediction_hours)
    timestamps = []
    current = start_utc
    while current <= end_utc:
        timestamps.append(current)
        current += step
    if timestamps[-1] != end_utc:
        timestamps.append(end_utc)

    states: dict[int, list[tuple[list[float], list[float], int]]] = {}
    propagation_errors: list[dict] = []
    for entry in satrec_entries:
        entry_states = []
        entry_failed = None
        for timestamp in timestamps:
            try:
                entry_states.append(propagate_satrec(entry["satrec"], timestamp))
            except Exception as exc:
                entry_failed = str(exc)
                break
        if entry_failed:
            propagation_errors.append({
                "catalogue_index": entry["index"],
                "object_name": entry["record"]["OBJECT_NAME"],
                "norad_cat_id": entry["record"].get("NORAD_CAT_ID"),
                "object_id": entry["record"].get("OBJECT_ID"),
                "error": entry_failed,
            })
        elif any(state[2] != 0 for state in entry_states):
            for timestamp, state in zip(timestamps, entry_states):
                if state[2] != 0:
                    propagation_errors.append({
                        "catalogue_index": entry["index"],
                        "object_name": entry["record"]["OBJECT_NAME"],
                        "norad_cat_id": entry["record"].get("NORAD_CAT_ID"),
                        "object_id": entry["record"].get("OBJECT_ID"),
                        "timestamp": timestamp.isoformat().replace("+00:00", "Z"),
                        "sgp4_error_code": state[2],
                        "error": SGP4_ERRORS.get(state[2], "unknown SGP4 error"),
                    })
        else:
            states[entry["index"]] = entry_states

    valid_entries = [entry for entry in satrec_entries if entry["index"] in states]
    candidate_pairs = 0
    candidate_pair_keys: set[tuple[int, int]] = set()
    events: list[dict] = []

    def pair_propagator(index_a: int, index_b: int) -> Callable:
        entry_a = next(entry for entry in satrec_entries if entry["index"] == index_a)
        entry_b = next(entry for entry in satrec_entries if entry["index"] == index_b)

        def provider(timestamp: datetime) -> tuple[list[float], list[float]]:
            position_a, velocity_a, error_a = propagate_satrec(entry_a["satrec"], timestamp)
            position_b, velocity_b, error_b = propagate_satrec(entry_b["satrec"], timestamp)
            if error_a or error_b:
                raise RuntimeError(
                    f"SGP4 propagation error in pair: object A code {error_a}, object B code {error_b}"
                )
            return position_a, position_b

        return provider

    for entry_a, entry_b in itertools.combinations(valid_entries, 2):
        index_a = entry_a["index"]
        index_b = entry_b["index"]
        states_a = states[index_a]
        states_b = states[index_b]
        pair_candidate = False
        pair_best: tuple[datetime, float, list[float]] | None = None

        for sample_index in range(len(timestamps) - 1):
            position_a0, velocity_a0, error_a0 = states_a[sample_index]
            position_b0, velocity_b0, error_b0 = states_b[sample_index]
            position_a1, velocity_a1, error_a1 = states_a[sample_index + 1]
            position_b1, velocity_b1, error_b1 = states_b[sample_index + 1]

            radius_a = math.sqrt(sum(value * value for value in position_a0))
            radius_b = math.sqrt(sum(value * value for value in position_b0))
            if not altitude_radius_broad_phase(
                radius_a,
                radius_b,
                config.miss_distance_threshold_km,
                config.broad_radius_margin_km,
            ):
                continue

            difference0 = [a - b for a, b in zip(position_a0, position_b0)]
            difference1 = [a - b for a, b in zip(position_a1, position_b1)]
            distance0 = math.sqrt(sum(value * value for value in difference0))
            distance1 = math.sqrt(sum(value * value for value in difference1))

            relative_velocity0 = [va - vb for va, vb in zip(velocity_a0, velocity_b0)]
            relative_velocity1 = [va - vb for va, vb in zip(velocity_a1, velocity_b1)]
            speed0 = math.sqrt(sum(value * value for value in relative_velocity0))
            speed1 = math.sqrt(sum(value * value for value in relative_velocity1))
            interval_seconds = (timestamps[sample_index + 1] - timestamps[sample_index]).total_seconds()

            if not speed_aware_interval_filter(
                distance0,
                distance1,
                speed0,
                speed1,
                interval_seconds,
                config.miss_distance_threshold_km,
            ):
                continue

            pair_key = (min(index_a, index_b), max(index_a, index_b))
            if pair_key not in candidate_pair_keys:
                candidate_pair_keys.add(pair_key)
                candidate_pairs += 1
            pair_candidate = True
            provider = pair_propagator(index_a, index_b)
            tca, miss_distance, difference = refine_tca(
                timestamps[sample_index], timestamps[sample_index + 1], provider
            )
            if pair_best is None or miss_distance < pair_best[1]:
                pair_best = (tca, miss_distance, difference)

        if pair_candidate and pair_best is not None:
            tca, miss_distance, difference = pair_best
            if miss_distance <= config.miss_distance_threshold_km:
                provider = pair_propagator(index_a, index_b)
                position_a, position_b = provider(tca)
                velocity_a, velocity_a_error = None, None
                sat_a_position, sat_a_velocity, error_a = propagate_satrec(entry_a["satrec"], tca)
                sat_b_position, sat_b_velocity, error_b = propagate_satrec(entry_b["satrec"], tca)
                relative_velocity = [va - vb for va, vb in zip(sat_a_velocity, sat_b_velocity)]
                relative_speed = math.sqrt(sum(value * value for value in relative_velocity))

                age_a = max(0.0, (tca - entry_a["epoch"]).total_seconds()) / 3600.0
                age_b = max(0.0, (tca - entry_b["epoch"]).total_seconds()) / 3600.0
                events.append({
                    "object_a": {
                        "object_name": str(entry_a["record"]["OBJECT_NAME"]),
                        "norad_cat_id": int(entry_a["record"]["NORAD_CAT_ID"]),
                        "object_id": str(entry_a["record"]["OBJECT_ID"]),
                    },
                    "object_b": {
                        "object_name": str(entry_b["record"]["OBJECT_NAME"]),
                        "norad_cat_id": int(entry_b["record"]["NORAD_CAT_ID"]),
                        "object_id": str(entry_b["record"]["OBJECT_ID"]),
                    },
                    "tca_utc": tca.isoformat().replace("+00:00", "Z"),
                    "miss_distance_km": miss_distance,
                    "relative_velocity_km_s": relative_speed,
                    "risk_band": risk_band(miss_distance),
                    "screening_method": "speed-aware interval plus bounded TCA minimization",
                    "collision_probability": "unavailable: OMM data provides no covariance",
                    "input_data_age_hours": {
                        "object_a": age_a,
                        "object_b": age_b,
                    },
                })

    elapsed = time.perf_counter() - run_started
    epochs = [entry["epoch"] for entry in satrec_entries]
    oldest_epoch = min(epochs).isoformat().replace("+00:00", "Z") if epochs else None
    newest_epoch = max(epochs).isoformat().replace("+00:00", "Z") if epochs else None
    data_age_hours = (
        max(0.0, (start_utc - min(epochs)).total_seconds()) / 3600.0 if epochs else None
    )

    return {
        "metadata": {
            "generation_timestamp": start_utc.isoformat().replace("+00:00", "Z"),
            "prediction_window_hours": config.prediction_hours,
            "time_step_seconds": config.time_step_seconds,
            "miss_distance_threshold_km": config.miss_distance_threshold_km,
            "broad_radius_margin_km": config.broad_radius_margin_km,
            "coordinate_frame": "TEME",
            "position_units": "kilometres",
            "velocity_units": "kilometres per second",
            "catalogue_count": len(records),
            "objects_screened": len(valid_entries),
            "candidate_pairs": candidate_pairs,
            "event_count": len(events),
            "runtime_seconds": elapsed,
            "input_data_age_hours": data_age_hours,
            "oldest_input_epoch": oldest_epoch,
            "newest_input_epoch": newest_epoch,
            "collision_probability": "unavailable: OMM data provides no covariance",
            "risk_bands": "prototype miss-distance categories only; not collision probability",
            "sgp4_initialization_errors": initialization_errors,
            "sgp4_propagation_errors": propagation_errors,
        },
        "events": events,
    }


def _refine_interval_tca_precise(
    start: datetime,
    end: datetime,
    satrec_a: Satrec,
    satrec_b: Satrec,
) -> tuple[datetime, float, list[float], int]:
    """Minimize relative separation using relative seconds over [start, end] for sub-ms TCA."""
    duration_seconds = max(0.0, (end - start).total_seconds())
    if duration_seconds <= 0.0:
        pa, _, _ = propagate_satrec(satrec_a, start)
        pb, _, _ = propagate_satrec(satrec_b, start)
        diff = [a - b for a, b in zip(pa, pb)]
        return start, math.sqrt(sum(d * d for d in diff)), diff, 0

    def objective(rel_seconds: float) -> float:
        ts = start + timedelta(seconds=float(rel_seconds))
        pa, _, _ = propagate_satrec(satrec_a, ts)
        pb, _, _ = propagate_satrec(satrec_b, ts)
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
    pa, _, _ = propagate_satrec(satrec_a, tca)
    pb, _, _ = propagate_satrec(satrec_b, tca)
    diff = [a - b for a, b in zip(pa, pb)]
    miss_distance = math.sqrt(sum(d * d for d in diff))
    return tca, miss_distance, diff, int(getattr(result, "nit", 0))


def _epoch_freshness_label(age_hours: float) -> str:
    if age_hours < 24.0:
        return "FRESH"
    if age_hours < 48.0:
        return "AGING"
    return "STALE"


def screen_full_catalogue(
    records: list[dict[str, Any]],
    start_utc: datetime | None = None,
    hours: float = 4.0,
    step_seconds: float = 10.0,
    miss_threshold_km: float = 10.0,
    min_rel_speed_km_s: float = 1.0,
    demo_pair_norads: tuple[int, int] = (30802, 33741),
    *,
    catalogue_generation: int | str | None = None,
    catalogue_signature: str | None = None,
    catalogue_retrieval_utc: str | None = None,
    canonical_store: str | None = None,
) -> dict[str, Any]:
    """Screen the full OMM catalogue with vectorized SGP4, spatial KD-trees,
    conservative speed-aware bounds, low-relative-speed separation, and TCA refinement.
    """
    if hours <= 0 or step_seconds <= 0 or miss_threshold_km < 0 or min_rel_speed_km_s < 0:
        raise ValueError("Invalid screening configuration parameters")

    run_started = time.perf_counter()
    if start_utc is None:
        start_utc = datetime.now(timezone.utc)
    start_utc = start_utc.astimezone(timezone.utc)

    # Deduplicate by NORAD_CAT_ID keeping the latest valid epoch record
    dedup_by_norad: dict[int, tuple[int, dict[str, Any], Satrec, datetime]] = {}
    initialization_errors: list[dict[str, Any]] = []
    duplicate_records_skipped = 0

    for index, record in enumerate(records):
        try:
            satrec = initialize_satellite(record)
            epoch = parse_epoch(str(record["EPOCH"]))
            norad_id = int(record["NORAD_CAT_ID"])
        except Exception as exc:
            initialization_errors.append({
                "catalogue_index": index,
                "object_name": str(record.get("OBJECT_NAME", "unknown")) if isinstance(record, dict) else "unknown",
                "norad_cat_id": record.get("NORAD_CAT_ID") if isinstance(record, dict) else None,
                "object_id": record.get("OBJECT_ID") if isinstance(record, dict) else None,
                "error": str(exc),
            })
            continue

        prev = dedup_by_norad.get(norad_id)
        if prev is not None:
            duplicate_records_skipped += 1
            if epoch >= prev[3]:
                dedup_by_norad[norad_id] = (index, record, satrec, epoch)
        else:
            dedup_by_norad[norad_id] = (index, record, satrec, epoch)

    unique_entries = list(dedup_by_norad.values())
    steps = max(2, int(round((hours * 3600.0) / step_seconds)) + 1)
    end_utc = start_utc + timedelta(hours=hours)
    timestamps = [start_utc + timedelta(seconds=i * step_seconds) for i in range(steps)]
    timestamps[-1] = end_utc

    propagation_errors: list[dict[str, Any]] = []
    valid_entries: list[tuple[int, dict[str, Any], Satrec, datetime]] = []
    pos = np.empty((0, steps, 3), dtype=np.float64)
    vel = np.empty((0, steps, 3), dtype=np.float64)

    if unique_entries:
        jds = np.empty(steps, dtype=np.float64)
        frs = np.empty(steps, dtype=np.float64)
        for k, dt in enumerate(timestamps):
            sec = dt.second + dt.microsecond / 1_000_000.0
            jds[k], frs[k] = jday(dt.year, dt.month, dt.day, dt.hour, dt.minute, sec)

        arr = SatrecArray([entry[2] for entry in unique_entries])
        errs, raw_pos, raw_vel = arr.sgp4(jds, frs)

        valid_mask = np.zeros(len(unique_entries), dtype=bool)
        for idx, (cat_idx, rec, _sat, _ep) in enumerate(unique_entries):
            err_row = errs[idx]
            has_err = bool(np.any(err_row != 0))
            is_fin = bool(np.all(np.isfinite(raw_pos[idx])) and np.all(np.isfinite(raw_vel[idx])))
            if has_err or not is_fin:
                first_bad_code = int(err_row[np.nonzero(err_row)[0][0]]) if has_err else 0
                propagation_errors.append({
                    "catalogue_index": cat_idx,
                    "object_name": str(rec.get("OBJECT_NAME", "unknown")),
                    "norad_cat_id": int(rec["NORAD_CAT_ID"]),
                    "object_id": rec.get("OBJECT_ID"),
                    "sgp4_error_code": first_bad_code,
                    "error": SGP4_ERRORS.get(first_bad_code, "non-finite SGP4 output"),
                })
            else:
                valid_mask[idx] = True
                valid_entries.append(unique_entries[idx])

        pos = raw_pos[valid_mask]
        vel = raw_vel[valid_mask]

    n_valid = len(valid_entries)
    norads = [int(entry[1]["NORAD_CAT_ID"]) for entry in valid_entries]
    candidate_pair_keys: set[tuple[int, int]] = set()
    broad_candidate_intervals = 0
    refinement_count = 0
    best_fast_by_pair: dict[tuple[int, int], dict[str, Any]] = {}
    best_slow_interval_by_pair: dict[tuple[int, int], tuple[float, int, int, int]] = {}

    if n_valid >= 2:
        radii = np.linalg.norm(pos, axis=2)
        r_min = radii.min(axis=1)
        r_max = radii.max(axis=1)
        max_obj_speed = max(8.0, float(np.max(np.linalg.norm(vel, axis=2))))
        max_rel_speed = 2.0 * max_obj_speed
        conservative_buffer = 2.0
        max_search_radius = miss_threshold_km + max_rel_speed * step_seconds + conservative_buffer

        for ti in range(steps - 1):
            dt_step = (timestamps[ti + 1] - timestamps[ti]).total_seconds()
            step_radius = miss_threshold_km + max_rel_speed * dt_step + conservative_buffer
            tree = cKDTree(pos[:, ti, :])
            pairs = tree.query_pairs(r=max(step_radius, max_search_radius), output_type="ndarray")
            if len(pairs) == 0:
                continue

            i = pairs[:, 0]
            j = pairs[:, 1]
            shell_ok = np.maximum(r_min[i] - r_max[j], r_min[j] - r_max[i]) <= (miss_threshold_km + conservative_buffer)
            i, j = i[shell_ok], j[shell_ok]
            if len(i) == 0:
                continue

            dr0 = pos[i, ti] - pos[j, ti]
            dv0 = vel[i, ti] - vel[j, ti]
            dv1 = vel[i, ti + 1] - vel[j, ti + 1]
            vrel0 = np.linalg.norm(dv0, axis=1)
            vrel1 = np.linalg.norm(dv1, axis=1)
            dv_avg = 0.5 * (dv0 + dv1)
            dv2 = np.sum(dv_avg * dv_avg, axis=1)
            t_lin = np.where(
                dv2 > 1e-8,
                np.clip(-np.sum(dr0 * dv_avg, axis=1) / np.maximum(dv2, 1e-8), 0.0, dt_step),
                0.0,
            )
            d_lin = np.linalg.norm(dr0 + t_lin[:, None] * dv_avg, axis=1)
            close_ok = d_lin <= (miss_threshold_km + conservative_buffer)
            if not np.any(close_ok):
                continue

            i_c, j_c = i[close_ok], j[close_ok]
            d_lin_c = d_lin[close_ok]
            fast_ok = np.maximum(vrel0[close_ok], vrel1[close_ok]) >= min_rel_speed_km_s

            # Track unique candidate pairs + refine fast crossings across all candidate intervals
            for idx_cand in range(len(i_c)):
                ii = int(i_c[idx_cand])
                jj = int(j_c[idx_cand])
                if ii == jj:
                    continue
                na, nb = norads[ii], norads[jj]
                if na == nb:
                    continue
                pair_key = (min(na, nb), max(na, nb))
                candidate_pair_keys.add(pair_key)

                if bool(fast_ok[idx_cand]):
                    broad_candidate_intervals += 1
                    refinement_count += 1
                    tca, miss_km, diff, nit = _refine_interval_tca_precise(
                        timestamps[ti],
                        timestamps[ti + 1],
                        valid_entries[ii][2],
                        valid_entries[jj][2],
                    )
                    if miss_km <= miss_threshold_km:
                        _, va, _ = propagate_satrec(valid_entries[ii][2], tca)
                        _, vb, _ = propagate_satrec(valid_entries[jj][2], tca)
                        vrel_tca = math.sqrt(sum((a - b) * (a - b) for a, b in zip(va, vb)))
                        if vrel_tca >= min_rel_speed_km_s:
                            prev_ev = best_fast_by_pair.get(pair_key)
                            if prev_ev is None or miss_km < prev_ev["miss_distance_km"]:
                                best_fast_by_pair[pair_key] = _build_event_payload(
                                    valid_entries[ii],
                                    valid_entries[jj],
                                    tca,
                                    miss_km,
                                    vrel_tca,
                                    diff,
                                    nit,
                                    encounter_type="FAST_CROSSING",
                                    demo_pair_norads=demo_pair_norads,
                                    start_utc=start_utc,
                                    end_utc=end_utc,
                                )
                else:
                    d_est_c = float(d_lin_c[idx_cand])
                    prev_slow = best_slow_interval_by_pair.get(pair_key)
                    if prev_slow is None or d_est_c < prev_slow[0]:
                        best_slow_interval_by_pair[pair_key] = (d_est_c, ti, ii, jj)

    # Refine only the closest interval per unique low-relative-speed pair
    co_flying_events: list[dict[str, Any]] = []
    for pair_key, (_d_est_c, ti, ii, jj) in best_slow_interval_by_pair.items():
        if pair_key in best_fast_by_pair:
            continue
        tca, miss_km, diff, nit = _refine_interval_tca_precise(
            timestamps[ti],
            timestamps[ti + 1],
            valid_entries[ii][2],
            valid_entries[jj][2],
        )
        if miss_km <= miss_threshold_km:
            _, va, _ = propagate_satrec(valid_entries[ii][2], tca)
            _, vb, _ = propagate_satrec(valid_entries[jj][2], tca)
            vrel_tca = math.sqrt(sum((a - b) * (a - b) for a, b in zip(va, vb)))
            if vrel_tca < min_rel_speed_km_s:
                co_flying_events.append(
                    _build_event_payload(
                        valid_entries[ii],
                        valid_entries[jj],
                        tca,
                        miss_km,
                        vrel_tca,
                        diff,
                        nit,
                        encounter_type="LOW_RELATIVE_SPEED",
                        demo_pair_norads=demo_pair_norads,
                        start_utc=start_utc,
                        end_utc=end_utc,
                    )
                )

    events = sorted(best_fast_by_pair.values(), key=lambda e: e["miss_distance_km"])
    co_flying_events.sort(key=lambda e: e["miss_distance_km"])
    elapsed = time.perf_counter() - run_started

    all_epochs = [entry[3] for entry in valid_entries]
    oldest_epoch = min(all_epochs).isoformat().replace("+00:00", "Z") if all_epochs else None
    newest_epoch = max(all_epochs).isoformat().replace("+00:00", "Z") if all_epochs else None
    data_age_hours = max(0.0, (start_utc - min(all_epochs)).total_seconds()) / 3600.0 if all_epochs else None
    newest_age_hours = max(0.0, (start_utc - max(all_epochs)).total_seconds()) / 3600.0 if all_epochs else None
    elements_freshness_status = (
        _epoch_freshness_label(newest_age_hours) if newest_age_hours is not None else "UNKNOWN"
    )
    stale_object_count = sum(
        1 for ep in all_epochs if max(0.0, (start_utc - ep).total_seconds()) / 3600.0 >= 48.0
    )
    demo_target = {int(demo_pair_norads[0]), int(demo_pair_norads[1])}
    demo_included = any(
        {e["object_a"]["norad_cat_id"], e["object_b"]["norad_cat_id"]} == demo_target
        for e in events
    )

    metadata: dict[str, Any] = {
        "generation_timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "screening_scope": "FULL_CATALOGUE",
        "screening_reference_utc": start_utc.isoformat().replace("+00:00", "Z"),
        "window_start_utc": start_utc.isoformat().replace("+00:00", "Z"),
        "window_end_utc": end_utc.isoformat().replace("+00:00", "Z"),
        "screening_method": "vectorized SGP4 + cKDTree + speed-aware linear bound + bounded TCA minimization",
        "prediction_window_hours": float(hours),
        "time_step_seconds": float(step_seconds),
        "miss_distance_threshold_km": float(miss_threshold_km),
        "min_relative_velocity_km_s": float(min_rel_speed_km_s),
        "filtering_rule": (
            f"Pairs with relative speed below {min_rel_speed_km_s:.1f} km/s at closest approach are listed "
            "separately from fast crossings. These slow encounters include docked and formation-flying "
            "objects, but speed alone cannot tell them apart from a genuine slow approach."
        ),
        "coordinate_frame": "TEME",
        "position_units": "kilometres",
        "velocity_units": "kilometres per second",
        "catalogue_count": len(records),
        "unique_valid_objects": len(unique_entries),
        "duplicate_records_skipped": duplicate_records_skipped,
        "objects_screened": n_valid,
        "excluded_propagation_count": len(propagation_errors),
        "candidate_pairs": len(candidate_pair_keys),
        "broad_candidate_intervals": broad_candidate_intervals,
        "refinement_count": refinement_count,
        "event_count": len(events),
        "co_flying_filtered_count": len(co_flying_events),
        "demo_pair_norads": [int(demo_pair_norads[0]), int(demo_pair_norads[1])],
        "demo_pair_included": demo_included,
        "runtime_seconds": round(elapsed, 4),
        "input_data_age_hours": round(data_age_hours, 4) if data_age_hours is not None else None,
        "newest_input_age_hours": round(newest_age_hours, 4) if newest_age_hours is not None else None,
        "elements_freshness": elements_freshness_status,
        "elements_stale": bool(newest_age_hours is not None and newest_age_hours >= 48.0),
        "stale_object_count": stale_object_count,
        "oldest_input_epoch": oldest_epoch,
        "newest_input_epoch": newest_epoch,
        "past_event_filtering": "Upcoming conjunction alerts require tca_utc strictly later than current reference UTC.",
        "collision_probability": "unavailable: OMM data provides no covariance",
        "risk_bands": "prototype miss-distance categories only; not collision probability",
        "provenance": {
            "catalogue_elements": "PUBLIC",
            "conjunction_screening": "PREDICTED",
        },
        "sgp4_initialization_errors": initialization_errors,
        "sgp4_propagation_errors": propagation_errors,
    }
    if catalogue_generation is not None:
        metadata["catalogue_generation"] = catalogue_generation
    if catalogue_signature is not None:
        metadata["catalogue_signature"] = catalogue_signature
    if catalogue_retrieval_utc is not None:
        metadata["catalogue_retrieval_utc"] = catalogue_retrieval_utc
    if canonical_store is not None:
        metadata["canonical_store"] = canonical_store

    return {
        "metadata": metadata,
        "events": events,
        "co_flying_events": co_flying_events,
    }


def _build_event_payload(
    entry_a: tuple[int, dict[str, Any], Satrec, datetime],
    entry_b: tuple[int, dict[str, Any], Satrec, datetime],
    tca: datetime,
    miss_km: float,
    vrel_tca: float,
    diff_km: list[float],
    nit: int,
    *,
    encounter_type: str,
    demo_pair_norads: tuple[int, int],
    start_utc: datetime,
    end_utc: datetime,
) -> dict[str, Any]:
    rec_a, epoch_a = entry_a[1], entry_a[3]
    rec_b, epoch_b = entry_b[1], entry_b[3]
    norad_a = int(rec_a["NORAD_CAT_ID"])
    norad_b = int(rec_b["NORAD_CAT_ID"])
    age_a = max(0.0, (start_utc - epoch_a).total_seconds()) / 3600.0
    age_b = max(0.0, (start_utc - epoch_b).total_seconds()) / 3600.0
    tca_age_a = max(0.0, (tca - epoch_a).total_seconds()) / 3600.0
    tca_age_b = max(0.0, (tca - epoch_b).total_seconds()) / 3600.0
    fresh_a = _epoch_freshness_label(age_a)
    fresh_b = _epoch_freshness_label(age_b)
    pair_freshness = "STALE" if "STALE" in (fresh_a, fresh_b) else "AGING" if "AGING" in (fresh_a, fresh_b) else "FRESH"
    supports_retasking = {norad_a, norad_b} == {int(demo_pair_norads[0]), int(demo_pair_norads[1])}
    return {
        "object_a": {
            "object_name": str(rec_a["OBJECT_NAME"]),
            "norad_cat_id": norad_a,
            "object_id": str(rec_a["OBJECT_ID"]),
            "epoch": epoch_a.isoformat().replace("+00:00", "Z"),
            "data_freshness": fresh_a,
        },
        "object_b": {
            "object_name": str(rec_b["OBJECT_NAME"]),
            "norad_cat_id": norad_b,
            "object_id": str(rec_b["OBJECT_ID"]),
            "epoch": epoch_b.isoformat().replace("+00:00", "Z"),
            "data_freshness": fresh_b,
        },
        "tca_utc": tca.isoformat().replace("+00:00", "Z"),
        "screening_reference_utc": start_utc.isoformat().replace("+00:00", "Z"),
        "temporal_status_at_screening": "UPCOMING" if tca > start_utc else "AT_OR_BEFORE_REFERENCE",
        "elements_freshness": pair_freshness,
        "elements_stale": pair_freshness == "STALE",
        # True when the smallest separation sits on the window boundary: the real
        # closest approach may then lie outside the screened window.
        "tca_at_window_edge": min((tca - start_utc).total_seconds(), (end_utc - tca).total_seconds()) <= 0.01,
        "miss_distance_km": float(miss_km),
        "relative_velocity_km_s": float(vrel_tca),
        "relative_position_teme_km": [float(v) for v in diff_km],
        "risk_band": risk_band(miss_km),
        "encounter_type": encounter_type,
        "retasking_supported": supports_retasking,
        "screening_method": "vectorized SGP4 + cKDTree + bounded TCA minimization",
        "refinement_iterations": int(nit),
        "collision_probability": "unavailable: OMM data provides no covariance",
        "input_data_age_hours": {
            "object_a": round(tca_age_a, 3),
            "object_b": round(tca_age_b, 3),
        },
    }


def save_output(result: dict, path: Path = OUTPUT_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload_text = json.dumps(result, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload_text)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Screen the full OMM catalogue for close approaches.")
    parser.add_argument("--catalogue", type=Path, default=CATALOGUE_PATH)
    parser.add_argument("--output", type=Path, default=OUTPUT_PATH)
    parser.add_argument("--start", help="UTC window start (ISO 8601) for a replay; default is now")
    args = parser.parse_args(argv)
    try:
        records = load_catalogue(args.catalogue)
        start = parse_epoch(args.start) if args.start else None
        result = screen_full_catalogue(records, start_utc=start)
        save_output(result, args.output)
    except (RuntimeError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    metadata = result["metadata"]
    print(
        f"Objects screened: {metadata['objects_screened']}; "
        f"candidate pairs: {metadata['candidate_pairs']}; "
        f"fast crossings: {metadata['event_count']}; "
        f"low-relative-speed pairs: {metadata['co_flying_filtered_count']}; "
        f"demo pair included: {metadata['demo_pair_included']}; "
        f"runtime: {metadata['runtime_seconds']}s"
    )
    for error in metadata["sgp4_initialization_errors"] + metadata["sgp4_propagation_errors"]:
        print(f"SGP4/error record: {error}", file=sys.stderr)
    print(f"Saved screening output to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
