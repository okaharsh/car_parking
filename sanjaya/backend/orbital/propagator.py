"""Propagate CelesTrak OMM records using the SGP4 library."""

from __future__ import annotations

import json
import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from sgp4.api import SGP4_ERRORS, Satrec, jday
from sgp4.omm import initialize


PROJECT_ROOT = Path(__file__).resolve().parents[2]
CATALOGUE_PATH = PROJECT_ROOT / "data" / "omm_catalogue.json"
POSITIONS_PATH = PROJECT_ROOT / "data" / "orbital_positions.json"

OMM_OPTIONAL_FIELDS = (
    "EPHEMERIS_TYPE",
    "CLASSIFICATION_TYPE",
    "ELEMENT_SET_NO",
    "REV_AT_EPOCH",
    "BSTAR",
    "MEAN_MOTION_DOT",
    "MEAN_MOTION_DDOT",
)


def load_catalogue(path: Path = CATALOGUE_PATH) -> list[dict[str, Any]]:
    """Load a catalogue and require a JSON list."""
    try:
        records = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise RuntimeError(f"Catalogue file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Catalogue contains invalid JSON: {path}") from exc

    if not isinstance(records, list):
        raise RuntimeError("OMM catalogue JSON must be a list")
    return records


def parse_epoch(epoch_text: str) -> datetime:
    """Parse an OMM epoch and return a timezone-aware UTC datetime."""
    text = str(epoch_text).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    epoch = datetime.fromisoformat(text)
    if epoch.tzinfo is None:
        epoch = epoch.replace(tzinfo=timezone.utc)
    return epoch.astimezone(timezone.utc)


def _as_omm_fields(record: dict[str, Any]) -> dict[str, str]:
    """Supply defaults needed by sgp4.omm.initialize from a JSON record."""
    fields: dict[str, str] = {}
    for key, value in record.items():
        fields[key] = str(value)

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


def _sgp4_result(satrec: Satrec, timestamp: datetime) -> tuple[dict[str, float], int]:
    """Propagate once and return TEME state and SGP4 error code."""
    jd, fr = jday(
        timestamp.year,
        timestamp.month,
        timestamp.day,
        timestamp.hour,
        timestamp.minute,
        timestamp.second + timestamp.microsecond / 1_000_000,
    )
    error_code, position, velocity = satrec.sgp4(jd, fr)

    state = {
        "x_km": float(position[0]),
        "y_km": float(position[1]),
        "z_km": float(position[2]),
        "vx_km_s": float(velocity[0]),
        "vy_km_s": float(velocity[1]),
        "vz_km_s": float(velocity[2]),
    }
    return state, int(error_code)


def propagate_record(record: dict[str, Any], now_utc: datetime) -> dict[str, Any]:
    """Initialize and propagate one OMM record at the four requested times."""
    if not isinstance(record, dict):
        raise ValueError("record must be a JSON object")

    required = (
        "OBJECT_NAME", "OBJECT_ID", "EPOCH", "MEAN_MOTION", "ECCENTRICITY",
        "INCLINATION", "RA_OF_ASC_NODE", "ARG_OF_PERICENTER", "MEAN_ANOMALY",
        "NORAD_CAT_ID",
    )
    missing = [field for field in required if field not in record or record[field] is None]
    if missing:
        raise ValueError("missing required OMM fields: " + ", ".join(missing))

    fields = _as_omm_fields(record)
    satrec = Satrec()
    initialize(satrec, fields)

    epoch = parse_epoch(str(record["EPOCH"]))
    times = (
        ("epoch", epoch),
        ("current_utc", now_utc.astimezone(timezone.utc)),
        ("plus_30_minutes", now_utc.astimezone(timezone.utc) + timedelta(minutes=30)),
        ("plus_60_minutes", now_utc.astimezone(timezone.utc) + timedelta(minutes=60)),
    )

    propagation = {}
    for label, timestamp in times:
        state, error_code = _sgp4_result(satrec, timestamp)
        if error_code != 0:
            raise RuntimeError(
                f"SGP4 error {error_code} at {label} ({timestamp.isoformat()}): "
                f"{SGP4_ERRORS.get(error_code, 'unknown SGP4 error')}"
            )
        if not all(math.isfinite(value) for value in state.values()):
            raise ValueError(f"non-finite TEME state at {label}")
        propagation[label] = {
            "timestamp": timestamp.isoformat().replace("+00:00", "Z"),
            "teme_position_km": {key[:-3]: state[key] for key in ("x_km", "y_km", "z_km")},
            "teme_velocity_km_s": {
                "vx": state["vx_km_s"],
                "vy": state["vy_km_s"],
                "vz": state["vz_km_s"],
            },
        }

    orbit_samples = []
    for offset_minutes in range(-90, 91):
        timestamp = now_utc.astimezone(timezone.utc) + timedelta(minutes=offset_minutes)
        state, error_code = _sgp4_result(satrec, timestamp)
        if error_code == 0 and all(math.isfinite(value) for value in state.values()):
            orbit_samples.append({
                "timestamp": timestamp.isoformat().replace("+00:00", "Z"),
                "teme_position_km": {
                    "x": state["x_km"],
                    "y": state["y_km"],
                    "z": state["z_km"],
                },
                "teme_velocity_km_s": {
                    "vx": state["vx_km_s"],
                    "vy": state["vy_km_s"],
                    "vz": state["vz_km_s"],
                },
            })

    return {
        "object_name": str(record["OBJECT_NAME"]),
        "norad_cat_id": int(record["NORAD_CAT_ID"]),
        "object_id": str(record["OBJECT_ID"]),
        "propagations": propagation,
        "orbit_samples": orbit_samples,
    }


def propagate_catalogue(
    records: Iterable[dict[str, Any]],
    now_utc: datetime | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Propagate all records individually, retaining failures and SGP4 explanations."""
    if now_utc is None:
        now_utc = datetime.now(timezone.utc)
    now_utc = now_utc.astimezone(timezone.utc)

    successful: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []

    for index, record in enumerate(records):
        try:
            successful.append(propagate_record(record, now_utc))
        except Exception as exc:
            failed.append({
                "catalogue_index": index,
                "object_name": str(record.get("OBJECT_NAME", "unknown")) if isinstance(record, dict) else "unknown",
                "norad_cat_id": record.get("NORAD_CAT_ID") if isinstance(record, dict) else None,
                "object_id": record.get("OBJECT_ID") if isinstance(record, dict) else None,
                "error": str(exc),
            })

    return successful, failed


def save_results(
    successful: list[dict[str, Any]],
    failed: list[dict[str, Any]],
    catalogue_count: int,
    generation_time: datetime,
    path: Path = POSITIONS_PATH,
) -> None:
    """Write successful TEME states and catalogue summary metadata."""
    payload = {
        "metadata": {
            "generation_timestamp": generation_time.isoformat().replace("+00:00", "Z"),
            "catalogue_count": catalogue_count,
            "successful_count": len(successful),
            "failed_count": len(failed),
            "coordinate_frame": "TEME",
            "position_units": "kilometres",
            "velocity_units": "kilometres per second",
        },
        "results": successful,
        "failed_records": failed,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main() -> int:
    """Command-line entry point."""
    try:
        records = load_catalogue()
        generation_time = datetime.now(timezone.utc)
        successful, failed = propagate_catalogue(records, generation_time)
        save_results(successful, failed, len(records), generation_time)
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(
        f"Catalogue: {len(records)}; propagated: {len(successful)}; "
        f"failed: {len(failed)}"
    )
    for item in failed:
        print(
            f"Failed {item['object_name']} (NORAD {item['norad_cat_id']}): {item['error']}",
            file=sys.stderr,
        )
    print(f"Saved results to {POSITIONS_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
