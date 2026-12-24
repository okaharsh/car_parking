"""Fetch, validate, and merge CelesTrak OMM records from multiple groups."""

from __future__ import annotations

import argparse
import csv
import io
import json
import logging
import math
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

import requests


logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CATALOGUE_PATH = PROJECT_ROOT / "data" / "omm_catalogue.json"
METADATA_PATH = PROJECT_ROOT / "data" / "omm_metadata.json"

MIN_CELESTRAK_UPDATE_SECONDS = 7200  # CelesTrak minimum 2-hour GP update interval

DEBRIS_AND_STATION_GROUPS = (
    "stations",
    "cosmos-1408-debris",
    "fengyun-1c-debris",
    "iridium-33-debris",
)

OPERATIONAL_GROUPS = (
    "oneweb",
    "gps-ops",
    "galileo",
    "beidou",
    "weather",
    "resource",
)

DEFAULT_GROUPS = DEBRIS_AND_STATION_GROUPS + OPERATIONAL_GROUPS

REQUIRED_FIELDS = (
    "OBJECT_NAME",
    "OBJECT_ID",
    "EPOCH",
    "MEAN_MOTION",
    "ECCENTRICITY",
    "INCLINATION",
    "RA_OF_ASC_NODE",
    "ARG_OF_PERICENTER",
    "MEAN_ANOMALY",
    "NORAD_CAT_ID",
)

NUMERIC_FIELDS = REQUIRED_FIELDS[3:]
ORBITAL_FIELDS = (
    "EPOCH", "MEAN_MOTION", "ECCENTRICITY", "INCLINATION",
    "RA_OF_ASC_NODE", "ARG_OF_PERICENTER", "MEAN_ANOMALY",
)
CSV_NUMERIC_FIELDS = (
    "MEAN_MOTION", "ECCENTRICITY", "INCLINATION", "RA_OF_ASC_NODE",
    "ARG_OF_PERICENTER", "MEAN_ANOMALY", "BSTAR", "MEAN_MOTION_DOT",
    "MEAN_MOTION_DDOT",
)
CSV_INT_FIELDS = ("EPHEMERIS_TYPE", "NORAD_CAT_ID", "ELEMENT_SET_NO", "REV_AT_EPOCH")


def source_url(group: str, fmt: str = "json") -> str:
    fmt_clean = "csv" if str(fmt).lower() == "csv" else "json"
    return f"https://celestrak.org/NORAD/elements/gp.php?GROUP={group}&FORMAT={fmt_clean}"


def _parse_iso_utc(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def validate_record(record: Any) -> bool:
    """Return True when a record has all required fields and valid values."""
    if not isinstance(record, dict):
        return False

    for field in REQUIRED_FIELDS:
        if field not in record or record[field] is None:
            return False

    for field in ("OBJECT_NAME", "OBJECT_ID", "EPOCH"):
        if not isinstance(record[field], str) or not record[field].strip():
            return False

    if _parse_iso_utc(record["EPOCH"]) is None:
        return False

    try:
        for field in NUMERIC_FIELDS:
            raw_val = record[field]
            if isinstance(raw_val, bool):
                return False
            value = float(raw_val)
            if not math.isfinite(value):
                return False

        ecc = float(record["ECCENTRICITY"])
        if ecc < 0 or ecc >= 1:
            return False
        if float(record["MEAN_MOTION"]) <= 0:
            return False
        if not (0.0 <= float(record["INCLINATION"]) <= 180.0):
            return False
        for angle_field in ("RA_OF_ASC_NODE", "ARG_OF_PERICENTER", "MEAN_ANOMALY"):
            if not (0.0 <= float(record[angle_field]) <= 360.0):
                return False

        for opt_field in ("BSTAR", "MEAN_MOTION_DOT", "MEAN_MOTION_DDOT"):
            if opt_field in record and record[opt_field] not in (None, ""):
                opt_val = record[opt_field]
                if isinstance(opt_val, bool) or not math.isfinite(float(opt_val)):
                    return False

        norad_raw = record["NORAD_CAT_ID"]
        if isinstance(norad_raw, (bool, float)):
            return False
        if isinstance(norad_raw, str):
            s = norad_raw.strip()
            if not s.isdigit() or int(s) <= 0:
                return False
        elif isinstance(norad_raw, int):
            if norad_raw <= 0:
                return False
        else:
            return False
    except (TypeError, ValueError):
        return False

    return True


def validate_records(records: Any) -> tuple[list[dict[str, Any]], int]:
    if not isinstance(records, list):
        raise ValueError("OMM response JSON must be a list")
    if not records:
        raise ValueError("OMM response JSON list is empty")

    valid: list[dict[str, Any]] = []
    invalid = 0
    for record in records:
        if validate_record(record):
            valid.append(record)
        else:
            invalid += 1
    return valid, invalid


def parse_csv_records(csv_text: str) -> list[dict[str, Any]]:
    """Parse CelesTrak OMM CSV response text into normalized record dicts."""
    if not isinstance(csv_text, str) or not csv_text.strip():
        return []
    reader = csv.DictReader(io.StringIO(csv_text))
    records: list[dict[str, Any]] = []
    for row in reader:
        normalized: dict[str, Any] = {}
        for key, value in row.items():
            if key is None:
                continue
            k = key.strip()
            v = value.strip() if isinstance(value, str) else value
            if k in CSV_INT_FIELDS:
                try:
                    normalized[k] = int(v)
                except (TypeError, ValueError):
                    normalized[k] = v
            elif k in CSV_NUMERIC_FIELDS:
                try:
                    normalized[k] = float(v)
                except (TypeError, ValueError):
                    normalized[k] = v
            else:
                normalized[k] = v
        records.append(normalized)
    return records


def fetch_group(
    group: str,
    session: requests.Session | Any | None = None,
    fmt: str = "json",
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Fetch one group independently and return records plus a detailed status summary."""
    requester = session or requests
    url = source_url(group, fmt=fmt)
    retrieved_at = _utc_now_iso()
    status: dict[str, Any] = {
        "source": "celestrak",
        "group": group,
        "format": "csv" if str(fmt).lower() == "csv" else "json",
        "source_url": url,
        "retrieval_timestamp": retrieved_at,
        "received": 0,
        "valid": 0,
        "invalid": 0,
        "http_status": None,
        "forbidden_403": False,
        "element_epoch": None,
    }

    try:
        response = requester.get(url, timeout=30)
        status["http_status"] = getattr(response, "status_code", 200)
        response.raise_for_status()
    except requests.Timeout:
        status["error"] = "request timed out after 30 seconds"
        logger.warning("CelesTrak timeout for group %s", group)
        return [], status
    except requests.HTTPError as exc:
        code = getattr(exc.response, "status_code", None)
        status["http_status"] = code
        if code == 403:
            status["forbidden_403"] = True
        status["error"] = f"HTTP error {code if code is not None else 'unknown'}"
        logger.warning("CelesTrak HTTP error %s for group %s", code, group)
        return [], status
    except requests.RequestException as exc:
        status["error"] = f"network error: {exc}"
        logger.warning("CelesTrak network error for group %s: %s", group, exc)
        return [], status

    headers = getattr(response, "headers", {}) or {}
    content_type = str(headers.get("Content-Type", "")).lower()
    is_csv = status["format"] == "csv" or "text/csv" in content_type

    records: Any
    if is_csv:
        raw_text = getattr(response, "text", "")
        if isinstance(raw_text, str) and raw_text.lstrip().startswith("Invalid query:"):
            status["error"] = raw_text.strip()[:200]
            return [], status
        records = parse_csv_records(raw_text)
        if not records:
            status["error"] = "empty or invalid CSV"
            return [], status
    else:
        try:
            records = response.json()
        except (requests.exceptions.JSONDecodeError, json.JSONDecodeError, ValueError):
            status["error"] = "invalid JSON"
            return [], status

    if not isinstance(records, list):
        status["error"] = "OMM response JSON is not a list"
        return [], status
    if not records:
        status["error"] = "group returned zero records"
        return [], status

    status["received"] = len(records)
    valid, invalid = validate_records(records)
    status["valid"] = len(valid)
    status["invalid"] = invalid
    if valid:
        _, latest_epoch = epoch_range(valid)
        status["element_epoch"] = latest_epoch
        status["last_success_utc"] = retrieved_at
    else:
        status["error"] = "group returned no valid OMM records"
    return valid, status


def merge_records(
    group_records: Iterable[tuple[str, list[dict[str, Any]]]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Merge records by NORAD_CAT_ID, preserving newer epochs and reporting conflicts."""
    merged: dict[int, dict[str, Any]] = {}
    conflicts: list[dict[str, Any]] = []

    for group, records in group_records:
        for record in records:
            if not validate_record(record):
                continue
            norad_id = int(record["NORAD_CAT_ID"])
            incoming = dict(record)
            incoming["NORAD_CAT_ID"] = norad_id

            if norad_id not in merged:
                incoming.setdefault("OBJECT_TYPE", "UNKNOWN")
                incoming["SOURCE_GROUPS"] = [group]
                merged[norad_id] = incoming
                continue

            existing = merged[norad_id]
            incoming_epoch = _parse_iso_utc(incoming.get("EPOCH"))
            existing_epoch = _parse_iso_utc(existing.get("EPOCH"))

            source_groups = list(existing.get("SOURCE_GROUPS", []))
            if group not in source_groups:
                source_groups.append(group)

            # Reject older incoming record when it would overwrite a newer valid record
            if incoming_epoch and existing_epoch and incoming_epoch < existing_epoch:
                existing["SOURCE_GROUPS"] = source_groups
                continue

            incoming_object_type = incoming.get("OBJECT_TYPE")
            existing_object_type = existing.get("OBJECT_TYPE")
            if (
                (not isinstance(existing_object_type, str) or existing_object_type == "UNKNOWN")
                and isinstance(incoming_object_type, str)
                and incoming_object_type.strip()
                and incoming_object_type != "UNKNOWN"
            ):
                existing["OBJECT_TYPE"] = incoming_object_type

            conflict_fields = []
            for field in ORBITAL_FIELDS:
                try:
                    equal = float(existing[field]) == float(incoming[field])
                except (KeyError, TypeError, ValueError):
                    equal = existing.get(field) == incoming.get(field)
                if not equal:
                    conflict_fields.append(field)

            if conflict_fields:
                conflicts.append({
                    "norad_cat_id": norad_id,
                    "object_name": existing.get("OBJECT_NAME"),
                    "object_id": existing.get("OBJECT_ID"),
                    "source_group": group,
                    "conflicting_fields": conflict_fields,
                })

            # If incoming is strictly newer, replace orbital fields while keeping merged metadata
            if incoming_epoch and existing_epoch and incoming_epoch > existing_epoch:
                if (
                    isinstance(existing_object_type, str)
                    and existing_object_type != "UNKNOWN"
                    and (not isinstance(incoming_object_type, str) or incoming_object_type == "UNKNOWN")
                ):
                    incoming["OBJECT_TYPE"] = existing_object_type
                incoming.setdefault("OBJECT_TYPE", "UNKNOWN")
                incoming["SOURCE_GROUPS"] = source_groups
                merged[norad_id] = incoming
            else:
                existing["SOURCE_GROUPS"] = source_groups

    return list(merged.values()), conflicts


def count_metadata(records: Iterable[dict[str, Any]]) -> tuple[dict[str, int], dict[str, int]]:
    object_types = Counter()
    source_groups = Counter()
    for record in records:
        object_type = record.get("OBJECT_TYPE")
        if not isinstance(object_type, str) or not object_type.strip():
            object_type = "UNKNOWN"
        object_types[object_type] += 1
        for group in record.get("SOURCE_GROUPS", []):
            source_groups[str(group)] += 1
    return dict(sorted(object_types.items())), dict(sorted(source_groups.items()))


def epoch_range(records: Iterable[dict[str, Any]]) -> tuple[str | None, str | None]:
    epoch_records = []
    for record in records:
        parsed = _parse_iso_utc(record.get("EPOCH"))
        if parsed is not None:
            epoch_records.append((parsed, record["EPOCH"]))
    if not epoch_records:
        return None, None
    earliest = min(epoch_records, key=lambda item: item[0])[1]
    latest = max(epoch_records, key=lambda item: item[0])[1]
    return earliest, latest


def summarize_catalogue(
    records: Iterable[dict[str, Any]],
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return an offline-safe diagnostic summary for OMM catalogue records."""
    record_list = list(records)
    object_types, source_counts = count_metadata(record_list)
    earliest, latest = epoch_range(record_list)
    meta = metadata if isinstance(metadata, dict) else {}
    last_retrieval = meta.get("timestamp") or meta.get("last_refresh_attempt_utc")
    return {
        "record_count": len(record_list),
        "object_type_counts": object_types,
        "source_group_counts": source_counts,
        "data_epoch_range": {"earliest": earliest, "latest": latest},
        "last_retrieval_utc": last_retrieval,
        "provenance": "PUBLIC",
    }


def load_cached_catalogue(
    catalogue_path: Path = CATALOGUE_PATH,
    metadata_path: Path = METADATA_PATH,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    records: list[dict[str, Any]] = []
    metadata: dict[str, Any] | None = None
    if catalogue_path.exists():
        try:
            loaded = json.loads(catalogue_path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                records = [r for r in loaded if validate_record(r)]
        except Exception as exc:
            logger.warning("Failed to load cached catalogue %s: %s", catalogue_path, exc)
    if metadata_path.exists():
        try:
            loaded_meta = json.loads(metadata_path.read_text(encoding="utf-8"))
            if isinstance(loaded_meta, dict):
                metadata = loaded_meta
        except Exception as exc:
            logger.warning("Failed to load cached metadata %s: %s", metadata_path, exc)
    return records, metadata


def save_catalogue(
    records: list[dict[str, Any]],
    metadata: dict[str, Any],
    catalogue_path: Path = CATALOGUE_PATH,
    metadata_path: Path = METADATA_PATH,
) -> None:
    catalogue_path.parent.mkdir(parents=True, exist_ok=True)
    catalogue_path.write_text(json.dumps(records, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    metadata_path.write_text(json.dumps(metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _cached_records_for_group(cached_records: list[dict[str, Any]], group: str) -> list[dict[str, Any]]:
    return [r for r in cached_records if group in (r.get("SOURCE_GROUPS") or [])]


def _previous_group_status(previous_metadata: dict[str, Any] | None, group: str) -> dict[str, Any] | None:
    if not previous_metadata:
        return None
    for item in previous_metadata.get("group_statuses", []):
        if item.get("group") == group:
            return item
    return None


def _is_group_403_blocked(prev_status: dict[str, Any] | None) -> bool:
    if not prev_status:
        return False
    if prev_status.get("forbidden_403") or prev_status.get("http_status") == 403:
        return True
    err = str(prev_status.get("error", ""))
    return "403" in err


def fetch_catalogue(
    groups: Iterable[str] = DEFAULT_GROUPS,
    *,
    session: requests.Session | Any | None = None,
    fmt: str = "csv",
    cached_records: list[dict[str, Any]] | None = None,
    previous_metadata: dict[str, Any] | None = None,
    min_interval_seconds: int = MIN_CELESTRAK_UPDATE_SECONDS,
    enforce_policy: bool = True,
    now_utc: datetime | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """
    Fetch independent CelesTrak groups while honoring the 2-hour minimum update interval,
    never re-polling HTTP 403 groups, and preserving newer cached records on failure.
    """
    groups = tuple(groups)
    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    now_iso = now.isoformat().replace("+00:00", "Z")

    if cached_records is None or previous_metadata is None:
        disk_records, disk_meta = load_cached_catalogue(CATALOGUE_PATH, METADATA_PATH)
        if cached_records is None:
            cached_records = disk_records
        if previous_metadata is None:
            previous_metadata = disk_meta

    group_records: list[tuple[str, list[dict[str, Any]]]] = []
    group_statuses: list[dict[str, Any]] = []
    fetched_any_new = False

    for group in groups:
        prev_status = _previous_group_status(previous_metadata, group)
        cached_group_records = _cached_records_for_group(cached_records or [], group)

        # Never repeatedly poll a group that returned HTTP 403
        if enforce_policy and _is_group_403_blocked(prev_status):
            status = {
                "source": "celestrak",
                "group": group,
                "source_url": source_url(group, fmt=fmt),
                "retrieval_timestamp": prev_status.get("retrieval_timestamp") if prev_status else None,
                "last_success_utc": prev_status.get("last_success_utc") if prev_status else None,
                "received": len(cached_group_records),
                "valid": len(cached_group_records),
                "invalid": 0,
                "http_status": 403,
                "forbidden_403": True,
                "skipped": True,
                "skip_reason": "blocked after previous HTTP 403 (CelesTrak policy)",
                "error": prev_status.get("error", "HTTP error 403"),
                "element_epoch": prev_status.get("element_epoch") if prev_status else None,
            }
            group_statuses.append(status)
            if cached_group_records:
                group_records.append((group, cached_group_records))
            continue

        # Respect minimum 2-hour CelesTrak GP update interval
        last_success_dt = _parse_iso_utc(
            (prev_status or {}).get("last_success_utc")
            or (prev_status or {}).get("retrieval_timestamp")
            or (previous_metadata or {}).get("timestamp")
        )
        if (
            enforce_policy
            and prev_status
            and not prev_status.get("error")
            and last_success_dt is not None
            and (now - last_success_dt).total_seconds() < min_interval_seconds
        ):
            remaining_s = max(0, int(min_interval_seconds - (now - last_success_dt).total_seconds()))
            _, cached_latest = epoch_range(cached_group_records)
            status = {
                "source": "celestrak",
                "group": group,
                "source_url": source_url(group, fmt=fmt),
                "retrieval_timestamp": prev_status.get("retrieval_timestamp") or (previous_metadata or {}).get("timestamp"),
                "last_success_utc": last_success_dt.isoformat().replace("+00:00", "Z"),
                "received": len(cached_group_records),
                "valid": len(cached_group_records),
                "invalid": 0,
                "http_status": prev_status.get("http_status", 200),
                "forbidden_403": False,
                "skipped": True,
                "skip_reason": f"within 2-hour update interval ({remaining_s}s remaining)",
                "element_epoch": prev_status.get("element_epoch") or cached_latest,
            }
            group_statuses.append(status)
            if cached_group_records:
                group_records.append((group, cached_group_records))
            continue

        records, status = fetch_group(group, session=session, fmt=fmt)
        group_statuses.append(status)
        if records:
            fetched_any_new = True
            group_records.append((group, records))
        elif cached_group_records:
            # Preserve previously valid cached data if refresh fails
            group_records.append((group, cached_group_records))
            status["preserved_cached_count"] = len(cached_group_records)

    # Preserve cached records across both requested groups and previously stored groups (e.g. 'active')
    merged_inputs: list[tuple[str, list[dict[str, Any]]]] = list(group_records)
    if cached_records:
        preserved_groups: list[str] = list(groups)
        seen_groups = set(preserved_groups)
        unscoped_cached: list[dict[str, Any]] = []
        for rec in cached_records:
            rec_groups = rec.get("SOURCE_GROUPS") or []
            if not rec_groups:
                unscoped_cached.append(rec)
                continue
            for grp in rec_groups:
                if grp not in seen_groups:
                    seen_groups.add(grp)
                    preserved_groups.append(grp)
        for group in preserved_groups:
            cached_group_records = _cached_records_for_group(cached_records, group)
            if cached_group_records:
                merged_inputs.append((group, cached_group_records))
        if unscoped_cached:
            merged_inputs.append(("cached", unscoped_cached))

    records, conflicts = merge_records(merged_inputs)
    object_types, source_counts = count_metadata(records)
    earliest, latest = epoch_range(records)

    last_retrieval_ts = (
        now_iso
        if fetched_any_new
        else (previous_metadata or {}).get("timestamp")
    )

    metadata = {
        "timestamp": last_retrieval_ts,
        "last_refresh_attempt_utc": now_iso,
        "refreshed_from_network": fetched_any_new,
        "source": "celestrak",
        "groups": list(groups),
        "group_statuses": group_statuses,
        "record_count": len(records),
        "object_type_counts": object_types,
        "source_group_counts": source_counts,
        "duplicate_conflicts": conflicts,
        "duplicate_conflict_count": len(conflicts),
        "data_epoch_range": {"earliest": earliest, "latest": latest},
    }
    return records, metadata


def _validate_groups_arg(raw_groups: Sequence[str] | None) -> tuple[str, ...]:
    if raw_groups is None:
        return DEFAULT_GROUPS
    cleaned: list[str] = []
    for item in raw_groups:
        if not isinstance(item, str):
            raise ValueError("--groups entries must be non-empty strings")
        for part in item.split(","):
            token = part.strip()
            if not token or any(ch.isspace() for ch in token):
                raise ValueError("--groups entries must be non-empty strings without whitespace")
            if token not in cleaned:
                cleaned.append(token)
    if not cleaned:
        raise ValueError("--groups must specify at least one non-empty group")
    return tuple(cleaned)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Fetch, validate, and summarize CelesTrak OMM records.",
    )
    parser.add_argument(
        "--summary",
        action="store_true",
        help="Print JSON diagnostic summary of cached catalogue without network requests.",
    )
    parser.add_argument(
        "--groups",
        nargs="+",
        default=None,
        help="Optional subset of CelesTrak groups to fetch.",
    )
    args = parser.parse_args([] if argv is None else list(argv))

    try:
        selected_groups = _validate_groups_arg(args.groups)
        if args.summary:
            records, metadata = load_cached_catalogue(CATALOGUE_PATH, METADATA_PATH)
            summary = summarize_catalogue(records, metadata)
            print(json.dumps(summary, indent=2, ensure_ascii=False))
            return 0

        records, metadata = fetch_catalogue(groups=selected_groups, enforce_policy=True)
        if not records:
            raise RuntimeError("No valid OMM records were retrieved from any configured group")
        save_catalogue(records, metadata, CATALOGUE_PATH, METADATA_PATH)
    except (RuntimeError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(f"Saved {len(records)} consolidated OMM records to {CATALOGUE_PATH}")
    print(f"Saved retrieval metadata to {METADATA_PATH}")
    print(f"Object type counts: {metadata['object_type_counts']}")
    print(f"Source group counts: {metadata['source_group_counts']}")
    print(f"Duplicate conflicts: {metadata['duplicate_conflict_count']}")
    for status in metadata["group_statuses"]:
        if "error" in status:
            print(f"Group {status['group']} failed: {status['error']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
