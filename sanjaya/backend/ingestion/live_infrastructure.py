"""Phase 6 Live Satellite Data Infrastructure & Continuous Freshness Management.

Provides:
- Canonical versioned orbital element model (OMM JSON/CSV + optional TLE validation & checksums)
- Explicit timestamp separation: orbital epoch vs fetched_at vs published_at vs validated_at
- Configurable Freshness Engine (FRESH / AGING / STALE / UNKNOWN + operational diagnostics)
- Modular OrbitalDataProvider adapters (CelesTrak + optional Space-Track, circuit breaker, backoff, 304/429/401/403)
- Persistent SQLite history store with atomic last-known-good updates and JSON synchronization
- Multi-source reconciliation without blending/averaging elements
- Non-blocking background ingestion scheduler with overlap lock and graceful shutdown
- Downstream provenance metadata helpers (zero fabricated TLE/OMM covariances)
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import math
import os
import random
import sqlite3
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Protocol

import requests

from backend.ingestion.fetch_omm import (
    CATALOGUE_PATH,
    DEFAULT_GROUPS,
    METADATA_PATH,
    MIN_CELESTRAK_UPDATE_SECONDS,
    NUMERIC_FIELDS,
    REQUIRED_FIELDS,
    count_metadata,
    epoch_range,
    load_cached_catalogue,
    parse_csv_records,
    save_catalogue,
    source_url,
    validate_record as _base_validate_record,
)
from backend.ingestion.spacetrack import (
    MAX_NORAD_FILTER_IDS,
    MIN_GP_REFRESH_SECONDS,
    SpaceTrackClient,
)

logger = logging.getLogger("sanjaya.live_ingestion")

DEFAULT_DB_PATH = CATALOGUE_PATH.parent / "sanjaya_live_catalogue.db"
DEFAULT_FRESH_HOURS = 12.0
DEFAULT_AGING_HOURS = 24.0
DEFAULT_MANUAL_COOLDOWN_SECONDS = 15.0

FRESHNESS_FRESH = "FRESH"
FRESHNESS_AGING = "AGING"
FRESHNESS_STALE = "STALE"
FRESHNESS_UNKNOWN = "UNKNOWN"

AVAILABILITY_OK = "OK"
AVAILABILITY_STALE_USABLE = "STALE_BUT_USABLE"
AVAILABILITY_SOURCE_UNAVAILABLE = "SOURCE_UNAVAILABLE"
AVAILABILITY_FETCH_FAILED = "FETCH_FAILED"
AVAILABILITY_VALIDATION_FAILED = "VALIDATION_FAILED"
AVAILABILITY_NEVER_FETCHED = "NEVER_FETCHED"
AVAILABILITY_SOURCE_RECORD_MISSING = "SOURCE_RECORD_MISSING"
AVAILABILITY_NO_VALID_RECORD = "NO_VALID_RECORD"

VALID_AVAILABILITY_STATUSES = {
    AVAILABILITY_OK,
    AVAILABILITY_STALE_USABLE,
    AVAILABILITY_SOURCE_UNAVAILABLE,
    AVAILABILITY_FETCH_FAILED,
    AVAILABILITY_VALIDATION_FAILED,
    AVAILABILITY_NEVER_FETCHED,
    AVAILABILITY_SOURCE_RECORD_MISSING,
    AVAILABILITY_NO_VALID_RECORD,
}

SECRET_KEYWORDS = ("password", "secret", "token", "api_key", "apikey", "identity", "authorization", "cookie")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_iso(dt: datetime | None = None) -> str:
    value = (dt or utc_now()).astimezone(timezone.utc)
    return value.isoformat().replace("+00:00", "Z")


def parse_utc_datetime(raw: Any) -> datetime | None:
    if raw is None or not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    try:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def redact_secrets(text: Any) -> str:
    """Redact potential credentials or cookie/token values from log/diagnostic strings."""
    if text is None:
        return ""
    msg = str(text)
    for env_key in ("SPACETRACK_PASSWORD", "SPACETRACK_IDENTITY", "SPACETRACK_USERNAME", "SPACETRACK_USER", "N2YO_API_KEY"):
        val = os.environ.get(env_key)
        if val:
            msg = msg.replace(val, "[REDACTED]")
    return msg


def format_age_human(age_hours: float | None) -> str:
    if age_hours is None or not math.isfinite(age_hours):
        return "unknown"
    if age_hours < 1.0 / 60.0:
        return f"{max(0, int(round(age_hours * 3600)))}s"
    if age_hours < 1.0:
        return f"{age_hours * 60.0:.1f}m"
    if age_hours < 48.0:
        return f"{age_hours:.1f}h"
    days = int(age_hours // 24.0)
    rem_h = age_hours - days * 24.0
    return f"{days}d {rem_h:.1f}h"


def tle_line_checksum(line: str) -> int:
    """Compute official NORAD Two-Line Element modulo-10 checksum over characters 0..67."""
    total = 0
    for ch in line[:68]:
        if ch.isdigit():
            total += int(ch)
        elif ch == "-":
            total += 1
    return total % 10


def validate_tle_lines(line1: str, line2: str) -> tuple[bool, list[str]]:
    """Validate TLE Line 1 & Line 2 structure, length, satellite numbers, and modulo-10 checksums."""
    errors: list[str] = []
    l1 = (line1 or "").rstrip("\r\n")
    l2 = (line2 or "").rstrip("\r\n")

    if len(l1) < 69 or not l1.startswith("1 "):
        errors.append("TLE Line 1 must begin with '1 ' and be 69 characters long")
    if len(l2) < 69 or not l2.startswith("2 "):
        errors.append("TLE Line 2 must begin with '2 ' and be 69 characters long")
    if errors:
        return False, errors

    norad1 = l1[2:7].strip()
    norad2 = l2[2:7].strip()
    if not norad1.isdigit() or not norad2.isdigit() or int(norad1) != int(norad2):
        errors.append(f"TLE NORAD mismatch between lines ({norad1!r} vs {norad2!r})")

    try:
        expected1 = tle_line_checksum(l1)
        actual1 = int(l1[68])
        if actual1 != expected1:
            errors.append(f"TLE Line 1 checksum mismatch (got {actual1}, expected {expected1})")
    except ValueError:
        errors.append("TLE Line 1 checksum character is non-numeric")

    try:
        expected2 = tle_line_checksum(l2)
        actual2 = int(l2[68])
        if actual2 != expected2:
            errors.append(f"TLE Line 2 checksum mismatch (got {actual2}, expected {expected2})")
    except ValueError:
        errors.append("TLE Line 2 checksum character is non-numeric")

    return len(errors) == 0, errors


def _parse_tle_exponent_field(raw: str) -> float:
    text = raw.strip()
    if not text or text == "00000-0" or text == "00000+0":
        return 0.0
    sign = -1.0 if text[0] == "-" else 1.0
    body = text[1:] if text[0] in ("+", "-") else text
    exp_idx = max(body.rfind("+"), body.rfind("-"))
    if exp_idx <= 0:
        return float(text)
    mantissa_str = body[:exp_idx]
    exp_str = body[exp_idx:]
    mantissa = float(f"0.{mantissa_str}")
    exponent = int(exp_str)
    return sign * mantissa * (10.0 ** exponent)


def parse_tle_to_omm(line1: str, line2: str, *, object_name: str = "UNKNOWN") -> tuple[dict[str, Any] | None, list[str]]:
    """Parse validated 2LE/3LE lines into a canonical OMM-compatible dictionary."""
    ok, errors = validate_tle_lines(line1, line2)
    if not ok:
        return None, errors

    l1 = line1.rstrip("\r\n")
    l2 = line2.rstrip("\r\n")
    try:
        norad_id = int(l1[2:7].strip())
        intl_yr_raw = l1[9:11].strip()
        intl_rest = l1[11:17].strip()
        if intl_yr_raw.isdigit():
            yr2 = int(intl_yr_raw)
            full_yr = 1900 + yr2 if yr2 >= 57 else 2000 + yr2
            object_id = f"{full_yr}-{intl_rest}" if intl_rest else f"{full_yr}-000"
        else:
            object_id = f"{intl_yr_raw}{intl_rest}".strip() or f"NORAD-{norad_id}"

        ep_yr = int(l1[18:20])
        ep_full_yr = 1900 + ep_yr if ep_yr >= 57 else 2000 + ep_yr
        ep_day = float(l1[20:32].strip())
        epoch_dt = datetime(ep_full_yr, 1, 1, tzinfo=timezone.utc) + timedelta(days=ep_day - 1.0)

        mean_motion_dot = float(l1[33:43].strip())
        bstar = _parse_tle_exponent_field(l1[53:61])
        ephemeris_type = int((l1[62].strip() or "0"))
        element_set_no = int((l1[64:68].strip() or "0"))

        inclination = float(l2[8:16].strip())
        raan = float(l2[17:25].strip())
        eccentricity = float(f"0.{l2[26:33].strip()}")
        argp = float(l2[34:42].strip())
        mean_anomaly = float(l2[43:51].strip())
        mean_motion = float(l2[52:63].strip())
        rev_at_epoch = int((l2[63:68].strip() or "0"))

        record = {
            "OBJECT_NAME": (object_name or f"NORAD {norad_id}").strip(),
            "OBJECT_ID": object_id,
            "EPOCH": utc_iso(epoch_dt),
            "MEAN_MOTION": mean_motion,
            "ECCENTRICITY": eccentricity,
            "INCLINATION": inclination,
            "RA_OF_ASC_NODE": raan,
            "ARG_OF_PERICENTER": argp,
            "MEAN_ANOMALY": mean_anomaly,
            "EPHEMERIS_TYPE": ephemeris_type,
            "CLASSIFICATION_TYPE": l1[7].strip() or "U",
            "NORAD_CAT_ID": norad_id,
            "ELEMENT_SET_NO": element_set_no,
            "REV_AT_EPOCH": rev_at_epoch,
            "BSTAR": bstar,
            "MEAN_MOTION_DOT": mean_motion_dot,
            "MEAN_MOTION_DDOT": 0.0,
            "TLE_LINE1": l1[:69],
            "TLE_LINE2": l2[:69],
        }
        return record, []
    except Exception as exc:
        return None, [f"Failed to parse TLE numeric fields: {exc}"]


def compare_tle_and_omm(
    omm_record: dict[str, Any],
    tle_line1: str,
    tle_line2: str,
) -> dict[str, Any]:
    """Compare TLE elements against OMM fields without silently merging or overwriting."""
    parsed_tle, tle_errors = parse_tle_to_omm(
        tle_line1,
        tle_line2,
        object_name=str(omm_record.get("OBJECT_NAME") or "UNKNOWN"),
    )
    if parsed_tle is None:
        return {
            "compared": False,
            "tle_valid": False,
            "conflict": True,
            "errors": tle_errors,
            "differences": {},
        }

    diffs: dict[str, float] = {}
    tolerances = {
        "MEAN_MOTION": 1e-4,
        "ECCENTRICITY": 1e-5,
        "INCLINATION": 1e-2,
        "RA_OF_ASC_NODE": 1e-2,
        "ARG_OF_PERICENTER": 1e-2,
        "MEAN_ANOMALY": 1e-2,
    }
    conflicts: list[str] = []
    for field_name, tol in tolerances.items():
        try:
            v_omm = float(omm_record[field_name])
            v_tle = float(parsed_tle[field_name])
            delta = abs(v_omm - v_tle)
            if field_name in ("RA_OF_ASC_NODE", "ARG_OF_PERICENTER", "MEAN_ANOMALY") and delta > 180.0:
                delta = 360.0 - delta
            diffs[field_name] = round(delta, 8)
            if delta > tol:
                conflicts.append(f"{field_name}: delta={delta:.6g} > tol={tol}")
        except (KeyError, TypeError, ValueError):
            conflicts.append(f"{field_name}: missing or non-numeric in OMM")

    ep_omm = parse_utc_datetime(omm_record.get("EPOCH"))
    ep_tle = parse_utc_datetime(parsed_tle.get("EPOCH"))
    if ep_omm is not None and ep_tle is not None:
        ep_delta_s = abs((ep_omm - ep_tle).total_seconds())
        diffs["EPOCH_SECONDS"] = round(ep_delta_s, 3)
        if ep_delta_s > 60.0:
            conflicts.append(f"EPOCH: delta={ep_delta_s:.1f}s > 60s")

    return {
        "compared": True,
        "tle_valid": True,
        "conflict": len(conflicts) > 0,
        "errors": conflicts,
        "differences": diffs,
    }


def _json_dumps_canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def compute_content_checksum(normalized_record: dict[str, Any]) -> str:
    """Deterministic SHA-256 checksum over canonical orbital & provenance payload."""
    canonical_keys = sorted(
        k for k in normalized_record.keys()
        if k not in ("SOURCE_GROUPS", "VALIDATION_WARNINGS", "CONTENT_CHECKSUM", "RAW_CHECKSUM")
    )
    payload = {k: normalized_record[k] for k in canonical_keys}
    return hashlib.sha256(_json_dumps_canonical(payload).encode("utf-8")).hexdigest()


def extract_published_at(raw_record: dict[str, Any], header_published_at: str | None = None) -> str | None:
    """Extract an explicit provider publish timestamp only when supplied; never invent it."""
    for key in ("PUBLISHED_AT", "published_at", "CREATION_DATE", "PUBLISH_EPOCH", "ORIGIN_DATE"):
        val = raw_record.get(key)
        dt = parse_utc_datetime(val)
        if dt is not None:
            return utc_iso(dt)
    if header_published_at:
        dt = parse_utc_datetime(header_published_at)
        if dt is not None:
            return utc_iso(dt)
    return None


@dataclass
class CanonicalOrbitalRecord:
    """Normalized orbital element version with explicit provenance, timestamps, and checksums."""

    norad_cat_id: int
    object_name: str
    object_id: str
    source_provider: str
    source_group: str | None
    element_format: str  # "OMM" or "TLE"
    epoch: str
    fetched_at: str
    published_at: str | None
    validated_at: str
    content_checksum: str
    raw_checksum: str
    raw_payload_json: str
    normalized_record: dict[str, Any]
    tle_line1: str | None = None
    tle_line2: str | None = None
    tle_omm_conflict: bool = False
    tle_omm_details: dict[str, Any] | None = None
    covariance_available: bool = False
    tle_covariance_fabricated: bool = False
    validation_passed: bool = True
    validation_errors: list[str] = field(default_factory=list)
    element_version: int = 1


def normalize_and_validate_record(
    raw_record: dict[str, Any],
    *,
    source_provider: str,
    fetched_at: datetime | str,
    validated_at: datetime | str | None = None,
    source_group: str | None = None,
    published_at_hint: str | None = None,
    allow_future_epoch_seconds: float = 86400.0 * 14.0,
) -> tuple[CanonicalOrbitalRecord | None, list[str]]:
    """Strictly validate raw OMM/TLE input into a canonical versioned orbital record."""
    if not isinstance(raw_record, dict):
        return None, ["Record is not a mapping"]

    fetch_dt = parse_utc_datetime(fetched_at) if isinstance(fetched_at, str) else fetched_at
    if fetch_dt is None:
        fetch_dt = utc_now()
    fetch_iso = utc_iso(fetch_dt)

    val_dt = (
        parse_utc_datetime(validated_at)
        if isinstance(validated_at, str)
        else (validated_at or utc_now())
    )
    if val_dt is None:
        val_dt = utc_now()
    val_iso = utc_iso(val_dt)

    working = dict(raw_record)
    element_format = "OMM"
    tle_l1 = working.get("TLE_LINE1")
    tle_l2 = working.get("TLE_LINE2")
    tle_comparison: dict[str, Any] | None = None

    if (tle_l1 or tle_l2) and not all(k in working for k in ("MEAN_MOTION", "ECCENTRICITY", "INCLINATION")):
        if not (isinstance(tle_l1, str) and isinstance(tle_l2, str)):
            return None, ["Incomplete TLE pair (both TLE_LINE1 and TLE_LINE2 required)"]
        parsed_tle, tle_errs = parse_tle_to_omm(
            tle_l1,
            tle_l2,
            object_name=str(working.get("OBJECT_NAME") or working.get("NAME") or "UNKNOWN"),
        )
        if parsed_tle is None:
            return None, tle_errs
        parsed_tle.update({k: v for k, v in working.items() if k not in parsed_tle and v is not None})
        working = parsed_tle
        element_format = "TLE"
    elif isinstance(tle_l1, str) and isinstance(tle_l2, str):
        tle_comparison = compare_tle_and_omm(working, tle_l1, tle_l2)
        if not tle_comparison.get("tle_valid", True):
            return None, tle_comparison.get("errors", ["Invalid attached TLE lines"])

    # Run field-by-field diagnostic checks so callers always see exact rejection reasons
    errors: list[str] = []
    missing = [f for f in REQUIRED_FIELDS if working.get(f) in (None, "")]
    if missing:
        return None, [f"Missing required fields: {', '.join(missing)}"]

    try:
        norad_raw = working["NORAD_CAT_ID"]
        if isinstance(norad_raw, (bool, float)):
            errors.append(f"NORAD_CAT_ID must be a positive integer (got {norad_raw!r})")
            norad_id = -1
        else:
            norad_id = int(str(norad_raw).strip(), 10)
            if norad_id <= 0:
                errors.append(f"NORAD_CAT_ID must be positive (got {norad_id})")
    except (TypeError, ValueError):
        errors.append(f"Invalid NORAD_CAT_ID: {working.get('NORAD_CAT_ID')!r}")
        norad_id = -1

    epoch_dt = parse_utc_datetime(working.get("EPOCH"))
    if epoch_dt is None:
        errors.append(f"Invalid EPOCH format: {working.get('EPOCH')!r}")
    elif (epoch_dt - fetch_dt).total_seconds() > allow_future_epoch_seconds:
        errors.append(f"Implausible future EPOCH {working.get('EPOCH')!r} relative to fetch {fetch_iso}")

    normalized = dict(working)
    for num_field in (f for f in NUMERIC_FIELDS if f != "NORAD_CAT_ID"):
        raw_v = working.get(num_field)
        if isinstance(raw_v, bool):
            errors.append(f"Boolean is invalid for numeric field {num_field}")
            continue
        try:
            val = float(raw_v)
            if not math.isfinite(val):
                errors.append(f"Non-finite numeric value in {num_field}")
            else:
                normalized[num_field] = val
        except (TypeError, ValueError):
            errors.append(f"Non-numeric value in {num_field}: {raw_v!r}")

    if norad_id > 0:
        normalized["NORAD_CAT_ID"] = norad_id

    if not errors:
        mean_motion = float(normalized["MEAN_MOTION"])
        ecc = float(normalized["ECCENTRICITY"])
        incl = float(normalized["INCLINATION"])
        if mean_motion <= 0.0 or mean_motion > 30.0:
            errors.append(f"MEAN_MOTION out of physical LEO/GEO range: {mean_motion}")
        if ecc < 0.0 or ecc >= 1.0:
            errors.append(f"ECCENTRICITY must be in [0, 1): {ecc}")
        if incl < 0.0 or incl > 180.0:
            errors.append(f"INCLINATION must be in [0, 180]: {incl}")

    if not errors and not _base_validate_record(normalized):
        errors.append("Failed OMM schema/numeric validation")

    if errors:
        return None, errors

    normalized["NORAD_CAT_ID"] = norad_id
    normalized["OBJECT_NAME"] = str(normalized["OBJECT_NAME"]).strip()
    normalized["OBJECT_ID"] = str(normalized["OBJECT_ID"]).strip()

    epoch_iso = utc_iso(epoch_dt)
    # Keep normalized["EPOCH"] in CCSDS OMM format compatible with sgp4.omm.initialize & ISO parsers
    normalized["EPOCH"] = epoch_dt.strftime("%Y-%m-%dT%H:%M:%S.%f")
    if source_group:
        existing_groups = list(normalized.get("SOURCE_GROUPS") or [])
        if source_group not in existing_groups:
            existing_groups.append(source_group)
        normalized["SOURCE_GROUPS"] = existing_groups

    pub_iso = extract_published_at(raw_record, header_published_at=published_at_hint)
    raw_json = _json_dumps_canonical(raw_record)
    raw_checksum = hashlib.sha256(raw_json.encode("utf-8")).hexdigest()
    content_checksum = compute_content_checksum(normalized)

    normalized["SOURCE_PROVIDER"] = source_provider
    normalized["FETCHED_AT"] = fetch_iso
    if pub_iso is not None:
        normalized["PUBLISHED_AT"] = pub_iso
    normalized["VALIDATED_AT"] = val_iso
    normalized["CONTENT_CHECKSUM"] = content_checksum

    canon = CanonicalOrbitalRecord(
        norad_cat_id=norad_id,
        object_name=str(normalized["OBJECT_NAME"]),
        object_id=str(normalized["OBJECT_ID"]),
        source_provider=source_provider,
        source_group=source_group,
        element_format=element_format,
        epoch=epoch_iso,
        fetched_at=fetch_iso,
        published_at=pub_iso,
        validated_at=val_iso,
        content_checksum=content_checksum,
        raw_checksum=raw_checksum,
        raw_payload_json=raw_json,
        normalized_record=normalized,
        tle_line1=tle_l1 if isinstance(tle_l1, str) else None,
        tle_line2=tle_l2 if isinstance(tle_l2, str) else None,
        tle_omm_conflict=bool(tle_comparison and tle_comparison.get("conflict")),
        tle_omm_details=tle_comparison,
        covariance_available=False,
        tle_covariance_fabricated=False,
        validation_passed=True,
        validation_errors=[],
    )
    return canon, []


@dataclass(frozen=True)
class FreshnessThresholds:
    fresh_hours: float = DEFAULT_FRESH_HOURS
    aging_hours: float = DEFAULT_AGING_HOURS

    def __post_init__(self) -> None:
        if self.fresh_hours <= 0 or self.aging_hours <= self.fresh_hours:
            raise ValueError(
                f"Invalid FreshnessThresholds: fresh_hours={self.fresh_hours}, aging_hours={self.aging_hours}"
            )

    @classmethod
    def from_env(cls) -> "FreshnessThresholds":
        fresh = float(os.environ.get("SANJAYA_FRESH_HOURS", str(DEFAULT_FRESH_HOURS)))
        aging = float(os.environ.get("SANJAYA_AGING_HOURS", str(DEFAULT_AGING_HOURS)))
        return cls(fresh_hours=fresh, aging_hours=aging)


def _parse_bool_env(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    norm = raw.strip().lower()
    if norm in ("1", "true", "yes", "on"):
        return True
    if norm in ("0", "false", "no", "off"):
        return False
    return default


@dataclass(frozen=True)
class SchedulerConfig:
    """Configuration for Phase 6.5 automated recurring orbital ingestion."""

    enabled: bool = True
    refresh_interval_seconds: float = float(MIN_CELESTRAK_UPDATE_SECONDS)
    poll_interval_seconds: float = 60.0
    startup_refresh_if_due: bool = True
    startup_delay_seconds: float = 2.0
    max_retries: int = 5
    backoff_base_seconds: float = 120.0
    backoff_max_seconds: float = 3600.0
    backoff_jitter_fraction: float = 0.2
    forbidden_cooldown_seconds: float = float(MIN_CELESTRAK_UPDATE_SECONDS)
    lease_ttl_seconds: float = 180.0
    enforce_min_celestrak_interval: bool = True

    def effective_refresh_interval_seconds(self) -> float:
        base = max(1.0, float(self.refresh_interval_seconds))
        if self.enforce_min_celestrak_interval:
            return max(float(MIN_CELESTRAK_UPDATE_SECONDS), base)
        return base

    def effective_forbidden_cooldown_seconds(self) -> float:
        base = max(1.0, float(self.forbidden_cooldown_seconds))
        if self.enforce_min_celestrak_interval:
            return max(float(MIN_CELESTRAK_UPDATE_SECONDS), base)
        return base

    @classmethod
    def from_env(
        cls,
        *,
        poll_interval_override: float | None = None,
        enforce_min_celestrak_interval: bool = True,
    ) -> "SchedulerConfig":
        enabled = _parse_bool_env("SANJAYA_ENABLE_LIVE_SCHEDULER", True)
        raw_refresh = float(
            os.environ.get(
                "SANJAYA_SCHEDULER_REFRESH_INTERVAL_SECONDS",
                str(MIN_CELESTRAK_UPDATE_SECONDS),
            )
        )
        raw_poll = float(
            poll_interval_override
            if poll_interval_override is not None
            else os.environ.get("SANJAYA_POLL_INTERVAL_SECONDS", "60")
        )
        startup_refresh = _parse_bool_env("SANJAYA_SCHEDULER_STARTUP_REFRESH", True)
        startup_delay = max(0.0, float(os.environ.get("SANJAYA_SCHEDULER_STARTUP_DELAY_SECONDS", "2.0")))
        max_retries = max(1, int(os.environ.get("SANJAYA_SCHEDULER_MAX_RETRIES", "5")))
        backoff_base = max(1.0, float(os.environ.get("SANJAYA_SCHEDULER_BACKOFF_BASE_SECONDS", "120.0")))
        backoff_max = max(backoff_base, float(os.environ.get("SANJAYA_SCHEDULER_BACKOFF_MAX_SECONDS", "3600.0")))
        jitter = min(1.0, max(0.0, float(os.environ.get("SANJAYA_SCHEDULER_BACKOFF_JITTER_FRACTION", "0.2"))))
        raw_403_cd = float(
            os.environ.get(
                "SANJAYA_SCHEDULER_403_COOLDOWN_SECONDS",
                str(MIN_CELESTRAK_UPDATE_SECONDS),
            )
        )
        lease_ttl = max(15.0, float(os.environ.get("SANJAYA_SCHEDULER_LEASE_TTL_SECONDS", "180.0")))
        return cls(
            enabled=enabled,
            refresh_interval_seconds=max(float(MIN_CELESTRAK_UPDATE_SECONDS), raw_refresh)
            if enforce_min_celestrak_interval
            else max(1.0, raw_refresh),
            poll_interval_seconds=max(0.2, raw_poll),
            startup_refresh_if_due=startup_refresh,
            startup_delay_seconds=startup_delay,
            max_retries=max_retries,
            backoff_base_seconds=backoff_base,
            backoff_max_seconds=backoff_max,
            backoff_jitter_fraction=jitter,
            forbidden_cooldown_seconds=max(float(MIN_CELESTRAK_UPDATE_SECONDS), raw_403_cd)
            if enforce_min_celestrak_interval
            else max(1.0, raw_403_cd),
            lease_ttl_seconds=lease_ttl,
            enforce_min_celestrak_interval=enforce_min_celestrak_interval,
        )


class FreshnessEngine:
    """Computes satellite, group, provider, and catalogue freshness cleanly separating epoch from download time."""

    def __init__(self, thresholds: FreshnessThresholds | None = None) -> None:
        self.thresholds = thresholds or FreshnessThresholds.from_env()

    def classify_epoch_age(self, epoch_iso: str | None, now: datetime | None = None) -> tuple[str, float | None]:
        now_dt = (now or utc_now()).astimezone(timezone.utc)
        ep_dt = parse_utc_datetime(epoch_iso)
        if ep_dt is None:
            return FRESHNESS_UNKNOWN, None
        age_hours = max(0.0, (now_dt - ep_dt).total_seconds() / 3600.0)
        if age_hours <= self.thresholds.fresh_hours:
            return FRESHNESS_FRESH, age_hours
        if age_hours <= self.thresholds.aging_hours:
            return FRESHNESS_AGING, age_hours
        return FRESHNESS_STALE, age_hours

    def evaluate_satellite(
        self,
        record: dict[str, Any] | None,
        *,
        now: datetime | None = None,
        source_status: dict[str, Any] | None = None,
        last_validation_failed: bool = False,
        missing_at_source: bool = False,
    ) -> dict[str, Any]:
        now_dt = (now or utc_now()).astimezone(timezone.utc)
        if record is None:
            if last_validation_failed:
                avail = AVAILABILITY_VALIDATION_FAILED
            elif missing_at_source:
                avail = AVAILABILITY_SOURCE_RECORD_MISSING
            elif source_status and source_status.get("status") in ("error", "circuit_open", "auth_failed"):
                avail = AVAILABILITY_SOURCE_UNAVAILABLE
            elif source_status and source_status.get("never_fetched", False):
                avail = AVAILABILITY_NEVER_FETCHED
            else:
                avail = AVAILABILITY_NO_VALID_RECORD
            return {
                "freshness_status": FRESHNESS_UNKNOWN,
                "availability_status": avail,
                "epoch": None,
                "epoch_age_hours": None,
                "epoch_age_human": "unknown",
                "fetched_at": None,
                "fetch_age_hours": None,
                "fetch_age_human": "unknown",
                "published_at": None,
                "publication_age_hours": None,
                "publication_age_human": None,
                "is_stale_usable": False,
                "newly_fetched_but_stale_epoch": False,
            }

        epoch_iso = record.get("EPOCH") or record.get("epoch")
        fetched_iso = record.get("FETCHED_AT") or record.get("fetched_at")
        published_iso = record.get("PUBLISHED_AT") or record.get("published_at")

        epoch_state, epoch_age_h = self.classify_epoch_age(epoch_iso, now=now_dt)
        fetch_dt = parse_utc_datetime(fetched_iso)
        fetch_age_h = max(0.0, (now_dt - fetch_dt).total_seconds() / 3600.0) if fetch_dt else None
        pub_dt = parse_utc_datetime(published_iso)
        pub_age_h = max(0.0, (now_dt - pub_dt).total_seconds() / 3600.0) if pub_dt else None

        newly_fetched_stale = bool(
            fetch_age_h is not None
            and fetch_age_h <= 1.0
            and epoch_state in (FRESHNESS_STALE, FRESHNESS_AGING)
        )

        avail = AVAILABILITY_OK
        if last_validation_failed:
            avail = AVAILABILITY_VALIDATION_FAILED
        elif missing_at_source:
            avail = AVAILABILITY_SOURCE_RECORD_MISSING
        elif source_status and source_status.get("circuit_open"):
            avail = AVAILABILITY_SOURCE_UNAVAILABLE
        elif source_status and source_status.get("last_fetch_failed"):
            avail = AVAILABILITY_FETCH_FAILED
        elif epoch_state == FRESHNESS_STALE:
            avail = AVAILABILITY_STALE_USABLE
        elif epoch_state == FRESHNESS_UNKNOWN:
            avail = AVAILABILITY_NO_VALID_RECORD

        return {
            "freshness_status": epoch_state,
            "availability_status": avail,
            "epoch": epoch_iso,
            "epoch_age_hours": round(epoch_age_h, 3) if epoch_age_h is not None else None,
            "epoch_age_human": format_age_human(epoch_age_h),
            "fetched_at": fetched_iso,
            "fetch_age_hours": round(fetch_age_h, 3) if fetch_age_h is not None else None,
            "fetch_age_human": format_age_human(fetch_age_h),
            "published_at": published_iso,
            "publication_age_hours": round(pub_age_h, 3) if pub_age_h is not None else None,
            "publication_age_human": format_age_human(pub_age_h) if pub_age_h is not None else None,
            "is_stale_usable": epoch_state in (FRESHNESS_STALE, FRESHNESS_AGING),
            "newly_fetched_but_stale_epoch": newly_fetched_stale,
        }

    def summarize_catalogue(
        self,
        records: list[dict[str, Any]],
        *,
        now: datetime | None = None,
        provider_statuses: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        now_dt = (now or utc_now()).astimezone(timezone.utc)
        counts = {"fresh": 0, "aging": 0, "stale": 0, "unknown": 0}
        avail_counts: dict[str, int] = {}
        group_counts: dict[str, dict[str, int]] = {}
        provider_counts: dict[str, dict[str, int]] = {}
        epoch_ages: list[float] = []
        fetch_ages: list[float] = []
        newest_epoch: str | None = None
        oldest_epoch: str | None = None
        latest_fetch: str | None = None
        stale_newly_fetched_count = 0

        for rec in records:
            prov_id = str(rec.get("SOURCE_PROVIDER") or "cached")
            prov_stat = (provider_statuses or {}).get(prov_id)
            ev = self.evaluate_satellite(rec, now=now_dt, source_status=prov_stat)
            fs = ev["freshness_status"].lower()
            counts[fs] = counts.get(fs, 0) + 1
            av = ev["availability_status"]
            avail_counts[av] = avail_counts.get(av, 0) + 1

            if ev["newly_fetched_but_stale_epoch"]:
                stale_newly_fetched_count += 1
            if ev["epoch_age_hours"] is not None:
                epoch_ages.append(ev["epoch_age_hours"])
            if ev["fetch_age_hours"] is not None:
                fetch_ages.append(ev["fetch_age_hours"])

            ep = ev["epoch"]
            if ep:
                if newest_epoch is None or ep > newest_epoch:
                    newest_epoch = ep
                if oldest_epoch is None or ep < oldest_epoch:
                    oldest_epoch = ep
            fa = ev["fetched_at"]
            if fa and (latest_fetch is None or fa > latest_fetch):
                latest_fetch = fa

            for grp in rec.get("SOURCE_GROUPS") or ["unscoped"]:
                bucket = group_counts.setdefault(str(grp), {"fresh": 0, "aging": 0, "stale": 0, "unknown": 0, "total": 0})
                bucket[fs] = bucket.get(fs, 0) + 1
                bucket["total"] += 1

            pb = provider_counts.setdefault(prov_id, {"fresh": 0, "aging": 0, "stale": 0, "unknown": 0, "total": 0})
            pb[fs] = pb.get(fs, 0) + 1
            pb["total"] += 1

        total = len(records)
        if total == 0:
            overall = FRESHNESS_UNKNOWN
        elif counts["stale"] > 0 and counts["fresh"] == 0 and counts["aging"] == 0:
            overall = FRESHNESS_STALE
        elif counts["stale"] / max(1, total) > 0.25 or counts["aging"] > counts["fresh"]:
            overall = FRESHNESS_AGING if counts["fresh"] + counts["aging"] > counts["stale"] else FRESHNESS_STALE
        else:
            overall = FRESHNESS_FRESH

        return {
            "evaluated_at": utc_iso(now_dt),
            "thresholds_hours": {
                "fresh_max_hours": self.thresholds.fresh_hours,
                "aging_max_hours": self.thresholds.aging_hours,
            },
            "overall_freshness": overall,
            "total_records": total,
            "counts": counts,
            "availability_counts": avail_counts,
            "median_epoch_age_hours": round(sorted(epoch_ages)[len(epoch_ages) // 2], 3) if epoch_ages else None,
            "max_epoch_age_hours": round(max(epoch_ages), 3) if epoch_ages else None,
            "min_epoch_age_hours": round(min(epoch_ages), 3) if epoch_ages else None,
            "latest_fetch_at": latest_fetch,
            "min_fetch_age_hours": round(min(fetch_ages), 3) if fetch_ages else None,
            "epoch_range": {"earliest": oldest_epoch, "latest": newest_epoch},
            "newly_fetched_stale_epoch_count": stale_newly_fetched_count,
            "group_breakdown": group_counts,
            "provider_breakdown": provider_counts,
        }


@dataclass
class RetryPolicy:
    max_attempts: int = 3
    base_delay_seconds: float = 0.5
    max_delay_seconds: float = 8.0
    jitter_fraction: float = 0.2
    timeout_seconds: float = 15.0


@dataclass
class CircuitBreakerState:
    failure_threshold: int = 3
    cooldown_seconds: float = 300.0
    consecutive_failures: int = 0
    state: str = "CLOSED"  # CLOSED, OPEN, HALF_OPEN
    opened_at: str | None = None
    last_error: str | None = None

    def is_open(self, now: datetime | None = None) -> bool:
        now_dt = (now or utc_now()).astimezone(timezone.utc)
        if self.state != "OPEN":
            return False
        opened_dt = parse_utc_datetime(self.opened_at)
        if opened_dt is None:
            return False
        if (now_dt - opened_dt).total_seconds() >= self.cooldown_seconds:
            self.state = "HALF_OPEN"
            return False
        return True

    def record_success(self) -> None:
        self.consecutive_failures = 0
        self.state = "CLOSED"
        self.opened_at = None
        self.last_error = None

    def record_failure(self, error: str, now: datetime | None = None) -> None:
        now_dt = (now or utc_now()).astimezone(timezone.utc)
        self.consecutive_failures += 1
        self.last_error = redact_secrets(error)
        if self.consecutive_failures >= self.failure_threshold or self.state == "HALF_OPEN":
            self.state = "OPEN"
            self.opened_at = utc_iso(now_dt)


@dataclass
class ProviderFetchResult:
    provider_id: str
    status: str  # ok | not_modified | throttled | not_configured | error | circuit_open | auth_failed
    records: list[CanonicalOrbitalRecord] = field(default_factory=list)
    validation_errors: list[dict[str, Any]] = field(default_factory=list)
    http_status: int | None = None
    retry_after_seconds: float | None = None
    etag: str | None = None
    last_modified: str | None = None
    not_modified: bool = False
    rate_limited: bool = False
    auth_failed: bool = False
    circuit_open: bool = False
    fetched_at: str = field(default_factory=utc_iso)
    duration_ms: float = 0.0
    error: str | None = None
    warnings: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


class OrbitalDataProvider(Protocol):
    provider_id: str
    display_name: str
    min_interval_seconds: int

    def is_configured(self) -> bool: ...

    def fetch_group(
        self,
        group: str,
        *,
        now: datetime | None = None,
        etag: str | None = None,
        last_modified: str | None = None,
    ) -> ProviderFetchResult: ...

    def fetch_satellites(
        self,
        norad_ids: list[int],
        *,
        now: datetime | None = None,
        etag: str | None = None,
        last_modified: str | None = None,
    ) -> ProviderFetchResult: ...


def _parse_retry_after(header_value: Any) -> float | None:
    if header_value is None:
        return None
    text = str(header_value).strip()
    if not text:
        return None
    try:
        return max(0.0, float(text))
    except ValueError:
        return None


class CelesTrakProviderAdapter:
    """Modular CelesTrak GP adapter enforcing 2-hour policy, ETag/304, 429/403, and retry backoff."""

    provider_id = "celestrak"
    display_name = "CelesTrak GP"

    def __init__(
        self,
        *,
        session: Any | None = None,
        min_interval_seconds: int | None = None,
        retry_policy: RetryPolicy | None = None,
        circuit_breaker: CircuitBreakerState | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        rng_seed: int = 42,
    ) -> None:
        self.session = session or requests.Session()
        env_min = int(os.environ.get("SANJAYA_CELESTRAK_MIN_INTERVAL_SECONDS", str(MIN_CELESTRAK_UPDATE_SECONDS)))
        if min_interval_seconds is None:
            self.min_interval_seconds = max(MIN_CELESTRAK_UPDATE_SECONDS, env_min)
        else:
            self.min_interval_seconds = int(min_interval_seconds)
        self.retry_policy = retry_policy or RetryPolicy()
        self.circuit_breaker = circuit_breaker or CircuitBreakerState()
        self._sleep = sleep_fn
        self._rng = random.Random(rng_seed)

    def is_configured(self) -> bool:
        return True

    def _compute_backoff(self, attempt: int, retry_after: float | None = None) -> float:
        if retry_after is not None and retry_after > 0:
            return min(retry_after, self.retry_policy.max_delay_seconds)
        base = self.retry_policy.base_delay_seconds * (2 ** attempt)
        jitter = base * self.retry_policy.jitter_fraction * self._rng.random()
        return min(self.retry_policy.max_delay_seconds, base + jitter)

    def _request_with_retry(
        self,
        url: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        now: datetime | None = None,
    ) -> tuple[Any | None, dict[str, Any]]:
        now_dt = (now or utc_now()).astimezone(timezone.utc)
        if self.circuit_breaker.is_open(now_dt):
            return None, {
                "status": "circuit_open",
                "circuit_open": True,
                "error": f"CelesTrak circuit breaker open ({self.circuit_breaker.last_error})",
                "http_status": None,
            }

        headers: dict[str, str] = {"User-Agent": "SANJAYA-SDA/6.0"}
        if etag:
            headers["If-None-Match"] = etag
        if last_modified:
            headers["If-Modified-Since"] = last_modified

        last_err = "Request failed"
        last_http: int | None = None
        last_retry_after: float | None = None

        for attempt in range(max(1, self.retry_policy.max_attempts)):
            try:
                resp = self.session.get(url, headers=headers, timeout=self.retry_policy.timeout_seconds)
                status_code = getattr(resp, "status_code", 200)
                last_http = int(status_code) if status_code is not None else None
                resp_headers = getattr(resp, "headers", {}) or {}
                new_etag = resp_headers.get("ETag") or resp_headers.get("etag")
                new_lm = resp_headers.get("Last-Modified") or resp_headers.get("last-modified")
                pub_hint = resp_headers.get("Date") if "X-Published-At" not in resp_headers else resp_headers.get("X-Published-At")
                explicit_pub = resp_headers.get("X-Published-At")

                if status_code == 304:
                    self.circuit_breaker.record_success()
                    return None, {
                        "status": "not_modified",
                        "not_modified": True,
                        "http_status": 304,
                        "etag": new_etag or etag,
                        "last_modified": new_lm or last_modified,
                    }

                if status_code == 403:
                    err = f"HTTP error 403 forbidden for {url}"
                    self.circuit_breaker.record_failure(err, now_dt)
                    return None, {
                        "status": "error",
                        "http_status": 403,
                        "forbidden_403": True,
                        "error": err,
                    }

                if status_code == 429 or (status_code is not None and status_code >= 500):
                    last_retry_after = _parse_retry_after(resp_headers.get("Retry-After"))
                    last_err = f"HTTP {status_code} from CelesTrak"
                    if status_code == 429 and last_retry_after and last_retry_after > self.retry_policy.max_delay_seconds:
                        # Long Retry-After should immediately respect rate limit without tight polling
                        self.circuit_breaker.record_failure(last_err, now_dt)
                        return None, {
                            "status": "throttled",
                            "http_status": 429,
                            "rate_limited": True,
                            "retry_after_seconds": last_retry_after,
                            "error": f"{last_err} (Retry-After={last_retry_after}s)",
                        }
                    if attempt + 1 < self.retry_policy.max_attempts:
                        delay = self._compute_backoff(attempt, last_retry_after)
                        if delay > 0:
                            self._sleep(delay)
                        continue
                    self.circuit_breaker.record_failure(last_err, now_dt)
                    return None, {
                        "status": "throttled" if status_code == 429 else "error",
                        "http_status": status_code,
                        "rate_limited": status_code == 429,
                        "retry_after_seconds": last_retry_after,
                        "error": last_err,
                    }

                if hasattr(resp, "raise_for_status"):
                    resp.raise_for_status()

                self.circuit_breaker.record_success()
                return resp, {
                    "status": "ok",
                    "http_status": status_code or 200,
                    "etag": new_etag,
                    "last_modified": new_lm,
                    "published_at_hint": explicit_pub,
                    "header_date": pub_hint,
                }
            except requests.RequestException as exc:
                last_err = redact_secrets(f"Network error contacting CelesTrak: {exc}")
                if attempt + 1 < self.retry_policy.max_attempts:
                    delay = self._compute_backoff(attempt)
                    if delay > 0:
                        self._sleep(delay)
                    continue
                self.circuit_breaker.record_failure(last_err, now_dt)
            except Exception as exc:
                last_err = redact_secrets(f"Unexpected CelesTrak client failure: {exc}")
                self.circuit_breaker.record_failure(last_err, now_dt)
                break

        return None, {
            "status": "error",
            "http_status": last_http,
            "retry_after_seconds": last_retry_after,
            "error": last_err,
        }

    def _parse_response_records(
        self,
        resp: Any,
        *,
        fmt: str,
        now_dt: datetime,
        source_group: str | None,
        published_at_hint: str | None,
    ) -> tuple[list[CanonicalOrbitalRecord], list[dict[str, Any]], int]:
        raw_items: list[dict[str, Any]] = []
        if fmt == "json":
            payload = resp.json()
            if not isinstance(payload, list):
                raise ValueError("CelesTrak JSON response must be a list of OMM records")
            raw_items = [item for item in payload if isinstance(item, dict)]
        else:
            parsed = parse_csv_records(resp.text)
            raw_items = [item for item in parsed if isinstance(item, dict)]

        valid_records: list[CanonicalOrbitalRecord] = []
        failures: list[dict[str, Any]] = []
        for item in raw_items:
            canon, errs = normalize_and_validate_record(
                item,
                source_provider=self.provider_id,
                fetched_at=now_dt,
                validated_at=now_dt,
                source_group=source_group,
                published_at_hint=published_at_hint,
            )
            if canon is not None:
                valid_records.append(canon)
            else:
                failures.append({
                    "norad_cat_id": item.get("NORAD_CAT_ID"),
                    "provider_id": self.provider_id,
                    "reason": "; ".join(errs),
                    "recorded_at": utc_iso(now_dt),
                })
        return valid_records, failures, len(raw_items)

    def fetch_group(
        self,
        group: str,
        *,
        now: datetime | None = None,
        etag: str | None = None,
        last_modified: str | None = None,
        fmt: str = "csv",
    ) -> ProviderFetchResult:
        t0 = time.perf_counter()
        now_dt = (now or utc_now()).astimezone(timezone.utc)
        url = source_url(group, fmt=fmt)
        resp, meta = self._request_with_retry(url, etag=etag, last_modified=last_modified, now=now_dt)
        dur_ms = (time.perf_counter() - t0) * 1000.0
        if resp is None:
            return ProviderFetchResult(
                provider_id=self.provider_id,
                status=meta.get("status", "error"),
                http_status=meta.get("http_status"),
                retry_after_seconds=meta.get("retry_after_seconds"),
                etag=meta.get("etag"),
                last_modified=meta.get("last_modified"),
                not_modified=bool(meta.get("not_modified")),
                rate_limited=bool(meta.get("rate_limited")),
                circuit_open=bool(meta.get("circuit_open")),
                fetched_at=utc_iso(now_dt),
                duration_ms=round(dur_ms, 2),
                error=meta.get("error"),
                metadata={"group": group, "url": url, "forbidden_403": bool(meta.get("forbidden_403"))},
            )

        try:
            valid, failures, received_count = self._parse_response_records(
                resp,
                fmt=fmt,
                now_dt=now_dt,
                source_group=group,
                published_at_hint=meta.get("published_at_hint"),
            )
            dur_ms = (time.perf_counter() - t0) * 1000.0
            status = "ok" if (valid or not failures) else "validation_failed"
            return ProviderFetchResult(
                provider_id=self.provider_id,
                status=status,
                records=valid,
                validation_errors=failures,
                http_status=meta.get("http_status", 200),
                etag=meta.get("etag"),
                last_modified=meta.get("last_modified"),
                fetched_at=utc_iso(now_dt),
                duration_ms=round(dur_ms, 2),
                error="All records failed validation" if status == "validation_failed" else None,
                metadata={"group": group, "url": url, "received": received_count},
            )
        except Exception as exc:
            dur_ms = (time.perf_counter() - t0) * 1000.0
            err = redact_secrets(f"CelesTrak parse error for group {group}: {exc}")
            self.circuit_breaker.record_failure(err, now_dt)
            return ProviderFetchResult(
                provider_id=self.provider_id,
                status="error",
                http_status=meta.get("http_status"),
                fetched_at=utc_iso(now_dt),
                duration_ms=round(dur_ms, 2),
                error=err,
                metadata={"group": group, "url": url},
            )

    def fetch_satellites(
        self,
        norad_ids: list[int],
        *,
        now: datetime | None = None,
        etag: str | None = None,
        last_modified: str | None = None,
    ) -> ProviderFetchResult:
        t0 = time.perf_counter()
        now_dt = (now or utc_now()).astimezone(timezone.utc)
        clean_ids = sorted({int(i) for i in norad_ids if int(i) > 0})
        if not clean_ids:
            return ProviderFetchResult(
                provider_id=self.provider_id,
                status="error",
                error="At least one positive NORAD_CAT_ID is required",
                fetched_at=utc_iso(now_dt),
            )

        all_valid: list[CanonicalOrbitalRecord] = []
        all_failures: list[dict[str, Any]] = []
        warnings: list[str] = []
        last_http: int | None = None
        last_err: str | None = None

        for catnr in clean_ids:
            url = f"https://celestrak.org/NORAD/elements/gp.php?CATNR={catnr}&FORMAT=json"
            resp, meta = self._request_with_retry(url, etag=etag if len(clean_ids) == 1 else None, last_modified=last_modified if len(clean_ids) == 1 else None, now=now_dt)
            last_http = meta.get("http_status", last_http)
            if meta.get("not_modified"):
                return ProviderFetchResult(
                    provider_id=self.provider_id,
                    status="not_modified",
                    http_status=304,
                    etag=meta.get("etag"),
                    last_modified=meta.get("last_modified"),
                    not_modified=True,
                    fetched_at=utc_iso(now_dt),
                    duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                )
            if resp is None:
                last_err = meta.get("error")
                if meta.get("rate_limited") or meta.get("circuit_open"):
                    return ProviderFetchResult(
                        provider_id=self.provider_id,
                        status=meta.get("status", "error"),
                        http_status=last_http,
                        retry_after_seconds=meta.get("retry_after_seconds"),
                        rate_limited=bool(meta.get("rate_limited")),
                        circuit_open=bool(meta.get("circuit_open")),
                        error=last_err,
                        fetched_at=utc_iso(now_dt),
                        duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                    )
                warnings.append(f"NORAD {catnr}: {last_err}")
                continue
            try:
                valid, failures, received_count = self._parse_response_records(
                    resp,
                    fmt="json",
                    now_dt=now_dt,
                    source_group=None,
                    published_at_hint=meta.get("published_at_hint"),
                )
                if received_count == 0:
                    warnings.append(f"NORAD {catnr}: missing from CelesTrak GP endpoint")
                all_valid.extend(valid)
                all_failures.extend(failures)
            except Exception as exc:
                warnings.append(f"NORAD {catnr} parse error: {redact_secrets(exc)}")

        dur_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        if all_valid:
            status = "ok"
        elif all_failures:
            status = "validation_failed"
            last_err = "All fetched records failed validation"
        elif warnings:
            status = "error" if last_err else "source_record_missing"
            last_err = last_err or "; ".join(warnings)
        else:
            status = "source_record_missing"
            last_err = "Requested NORAD IDs not returned by provider"

        return ProviderFetchResult(
            provider_id=self.provider_id,
            status=status,
            records=all_valid,
            validation_errors=all_failures,
            http_status=last_http,
            fetched_at=utc_iso(now_dt),
            duration_ms=dur_ms,
            error=last_err,
            warnings=warnings,
            metadata={"requested_norad_ids": clean_ids},
        )


class SpaceTrackProviderAdapter:
    """Modular Space-Track GP adapter wrapping existing auth/throttle with expiry & circuit protection."""

    provider_id = "space-track"
    display_name = "Space-Track GP"

    def __init__(
        self,
        *,
        client: SpaceTrackClient | None = None,
        min_interval_seconds: int | None = None,
        circuit_breaker: CircuitBreakerState | None = None,
        retry_policy: RetryPolicy | None = None,
    ) -> None:
        env_min = int(os.environ.get("SANJAYA_SPACETRACK_MIN_INTERVAL_SECONDS", str(MIN_GP_REFRESH_SECONDS)))
        self.min_interval_seconds = int(min_interval_seconds if min_interval_seconds is not None else env_min)
        if client is not None:
            self.client = client
        else:
            self.client = SpaceTrackClient()
        self.circuit_breaker = circuit_breaker or CircuitBreakerState()
        self.retry_policy = retry_policy or RetryPolicy()

    def is_configured(self) -> bool:
        return bool(self.client.is_configured())

    def fetch_group(
        self,
        group: str,
        *,
        now: datetime | None = None,
        etag: str | None = None,
        last_modified: str | None = None,
    ) -> ProviderFetchResult:
        # Space-Track does not use CelesTrak group names; return clean unsupported/not_configured info.
        now_dt = (now or utc_now()).astimezone(timezone.utc)
        if not self.is_configured():
            return ProviderFetchResult(
                provider_id=self.provider_id,
                status="not_configured",
                fetched_at=utc_iso(now_dt),
                error="Space-Track credentials not configured",
                metadata={"group": group},
            )
        return self.fetch_satellites([], now=now_dt)

    def fetch_satellites(
        self,
        norad_ids: list[int],
        *,
        now: datetime | None = None,
        etag: str | None = None,
        last_modified: str | None = None,
    ) -> ProviderFetchResult:
        t0 = time.perf_counter()
        now_dt = (now or utc_now()).astimezone(timezone.utc)
        if not self.is_configured():
            return ProviderFetchResult(
                provider_id=self.provider_id,
                status="not_configured",
                fetched_at=utc_iso(now_dt),
                error="Space-Track credentials not configured",
            )

        if self.circuit_breaker.is_open(now_dt):
            return ProviderFetchResult(
                provider_id=self.provider_id,
                status="circuit_open",
                circuit_open=True,
                fetched_at=utc_iso(now_dt),
                error=f"Space-Track circuit breaker open ({self.circuit_breaker.last_error})",
            )

        clean_ids = sorted({int(i) for i in norad_ids if int(i) > 0})
        chunks: list[list[int] | None] = (
            [clean_ids[i:i + MAX_NORAD_FILTER_IDS] for i in range(0, len(clean_ids), MAX_NORAD_FILTER_IDS)]
            if clean_ids
            else [None]
        )

        valid_records: list[CanonicalOrbitalRecord] = []
        failures: list[dict[str, Any]] = []
        last_err: str | None = None
        last_status = "ok"
        auth_failed = False
        rate_limited = False
        last_http: int | None = None

        for chunk in chunks:
            # Attempt fetch with one automatic re-login if session expired (401/403)
            for auth_try in range(2):
                records, status_info = self.client.fetch_gp_omm(norad_ids=chunk, now_utc=now_dt)
                st_status = status_info.get("status", "ok")
                err_msg = redact_secrets(status_info.get("error") or "")

                if st_status == "ok":
                    self.circuit_breaker.record_success()
                    for raw_rec in records:
                        canon, errs = normalize_and_validate_record(
                            raw_rec,
                            source_provider=self.provider_id,
                            fetched_at=now_dt,
                            validated_at=now_dt,
                        )
                        if canon is not None:
                            valid_records.append(canon)
                        else:
                            failures.append({
                                "norad_cat_id": raw_rec.get("NORAD_CAT_ID"),
                                "provider_id": self.provider_id,
                                "reason": "; ".join(errs),
                                "recorded_at": utc_iso(now_dt),
                            })
                    break

                if st_status == "throttled" or "429" in err_msg:
                    last_status = "throttled"
                    rate_limited = True
                    last_err = err_msg or "Space-Track GP refresh throttled"
                    break

                if ("401" in err_msg or "403" in err_msg or "login" in err_msg.lower()) and auth_try == 0:
                    # Force re-auth on next try
                    self.client.authenticated = False
                    continue

                if "401" in err_msg or "403" in err_msg or st_status == "auth_failed":
                    last_status = "auth_failed"
                    auth_failed = True
                    last_err = err_msg or "Space-Track authentication failed"
                    self.circuit_breaker.record_failure(last_err, now_dt)
                    break

                if st_status == "empty":
                    last_status = "source_record_missing" if chunk else "empty"
                    last_err = "No Space-Track GP records returned"
                    break

                last_status = "error"
                last_err = err_msg or "Space-Track GP fetch failed"
                self.circuit_breaker.record_failure(last_err, now_dt)
                break

        dur_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        if valid_records:
            final_status = "ok"
        elif failures:
            final_status = "validation_failed"
        else:
            final_status = last_status

        return ProviderFetchResult(
            provider_id=self.provider_id,
            status=final_status,
            records=valid_records,
            validation_errors=failures,
            http_status=last_http,
            rate_limited=rate_limited,
            auth_failed=auth_failed,
            fetched_at=utc_iso(now_dt),
            duration_ms=dur_ms,
            error=redact_secrets(last_err) if last_err else None,
            metadata={"requested_norad_ids": clean_ids},
        )


class MultiSourceReconciler:
    """Selects winning canonical orbital element record across multiple sources without blending."""

    def __init__(self, provider_priority: tuple[str, ...] = ("space-track", "celestrak", "cached")) -> None:
        self.provider_priority = tuple(provider_priority)

    def _provider_rank(self, provider_id: str) -> int:
        try:
            return self.provider_priority.index(provider_id)
        except ValueError:
            return len(self.provider_priority)

    def _detect_conflict(self, winner: CanonicalOrbitalRecord, challenger: CanonicalOrbitalRecord) -> dict[str, Any] | None:
        w_rec = winner.normalized_record
        c_rec = challenger.normalized_record
        ep_w = parse_utc_datetime(winner.epoch)
        ep_c = parse_utc_datetime(challenger.epoch)
        ep_diff_s = abs((ep_w - ep_c).total_seconds()) if (ep_w and ep_c) else None

        # Check meaningful divergence when epochs are close (< 1800s)
        deltas: dict[str, float] = {}
        significant: list[str] = []
        if ep_diff_s is not None and ep_diff_s <= 1800.0:
            checks = {
                "MEAN_MOTION": 1e-3,
                "ECCENTRICITY": 1e-4,
                "INCLINATION": 0.05,
                "RA_OF_ASC_NODE": 0.1,
            }
            for key, tol in checks.items():
                delta = abs(float(w_rec[key]) - float(c_rec[key]))
                if key == "RA_OF_ASC_NODE" and delta > 180.0:
                    delta = 360.0 - delta
                if delta > tol:
                    deltas[key] = round(delta, 7)
                    significant.append(key)

        if not significant and not challenger.tle_omm_conflict:
            return None

        return {
            "norad_cat_id": winner.norad_cat_id,
            "winning_provider": winner.source_provider,
            "challenger_provider": challenger.source_provider,
            "winning_epoch": winner.epoch,
            "challenger_epoch": challenger.epoch,
            "epoch_delta_seconds": round(ep_diff_s, 3) if ep_diff_s is not None else None,
            "divergent_fields": significant,
            "deltas": deltas,
            "policy_note": "Selected single authoritative element set by epoch + provider priority; no element averaging performed.",
        }

    def reconcile(
        self,
        candidates: list[CanonicalOrbitalRecord],
        *,
        provider_health: dict[str, str] | None = None,
    ) -> tuple[CanonicalOrbitalRecord | None, dict[str, Any] | None]:
        valid = [c for c in candidates if c.validation_passed]
        if not valid:
            return None, None

        def sort_key(item: CanonicalOrbitalRecord) -> tuple[float, int, float]:
            ep_dt = parse_utc_datetime(item.epoch)
            ep_ts = ep_dt.timestamp() if ep_dt else 0.0
            # Bucket epoch at 60-second precision so near-simultaneous reports use provider priority + health
            ep_bucket = round(ep_ts / 60.0) * 60.0
            p_health = (provider_health or {}).get(item.source_provider, "HEALTHY")
            health_penalty = 0 if p_health in ("HEALTHY", "OK") else 10
            priority_score = -(self._provider_rank(item.source_provider) + health_penalty)
            fetch_dt = parse_utc_datetime(item.fetched_at)
            fetch_ts = fetch_dt.timestamp() if fetch_dt else 0.0
            return (ep_bucket, priority_score, fetch_ts)

        ordered = sorted(valid, key=sort_key, reverse=True)
        winner = ordered[0]

        # Preserve union of SOURCE_GROUPS without blending physical elements
        merged_groups: list[str] = list(winner.normalized_record.get("SOURCE_GROUPS") or [])
        for other in ordered[1:]:
            for grp in other.normalized_record.get("SOURCE_GROUPS") or []:
                if grp not in merged_groups:
                    merged_groups.append(grp)
        if merged_groups:
            winner.normalized_record["SOURCE_GROUPS"] = merged_groups

        conflict_report: dict[str, Any] | None = None
        for other in ordered[1:]:
            if other.source_provider != winner.source_provider:
                conflict = self._detect_conflict(winner, other)
                if conflict is not None:
                    conflict_report = conflict
                    break
        if winner.tle_omm_conflict and conflict_report is None:
            conflict_report = {
                "norad_cat_id": winner.norad_cat_id,
                "winning_provider": winner.source_provider,
                "challenger_provider": f"{winner.source_provider}_tle",
                "divergent_fields": (winner.tle_omm_details or {}).get("errors", []),
                "deltas": (winner.tle_omm_details or {}).get("differences", {}),
                "policy_note": "OMM retained over conflicting attached TLE lines without blending.",
            }

        return winner, conflict_report


class LiveCatalogueStore:
    """Thread-safe SQLite store preserving active orbital catalogue, version history, jobs, and provider state."""

    def __init__(self, db_path: Path = DEFAULT_DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    @contextlib.contextmanager
    def _connect(self):
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS satellite_versions (
                    version_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    norad_cat_id INTEGER NOT NULL,
                    version_number INTEGER NOT NULL,
                    source_provider TEXT NOT NULL,
                    source_group TEXT,
                    element_format TEXT NOT NULL,
                    epoch TEXT NOT NULL,
                    fetched_at TEXT NOT NULL,
                    published_at TEXT,
                    validated_at TEXT NOT NULL,
                    content_checksum TEXT NOT NULL,
                    raw_checksum TEXT NOT NULL,
                    raw_payload_json TEXT NOT NULL,
                    normalized_json TEXT NOT NULL,
                    tle_omm_conflict INTEGER NOT NULL DEFAULT 0,
                    reconciliation_conflict INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    UNIQUE(norad_cat_id, content_checksum)
                );

                CREATE INDEX IF NOT EXISTS idx_sat_versions_norad
                    ON satellite_versions(norad_cat_id, version_number DESC);

                CREATE TABLE IF NOT EXISTS active_satellites (
                    norad_cat_id INTEGER PRIMARY KEY,
                    object_name TEXT NOT NULL,
                    object_id TEXT NOT NULL,
                    active_version INTEGER NOT NULL,
                    source_provider TEXT NOT NULL,
                    epoch TEXT NOT NULL,
                    fetched_at TEXT NOT NULL,
                    published_at TEXT,
                    validated_at TEXT NOT NULL,
                    content_checksum TEXT NOT NULL,
                    normalized_json TEXT NOT NULL,
                    reconciliation_conflict INTEGER NOT NULL DEFAULT 0,
                    reconciliation_details_json TEXT,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS provider_status (
                    provider_id TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL,
                    configured INTEGER NOT NULL,
                    health_state TEXT NOT NULL,
                    last_attempt_at TEXT,
                    last_success_at TEXT,
                    last_http_status INTEGER,
                    etag TEXT,
                    last_modified TEXT,
                    consecutive_failures INTEGER NOT NULL DEFAULT 0,
                    circuit_state TEXT NOT NULL DEFAULT 'CLOSED',
                    circuit_opened_at TEXT,
                    retry_after_until TEXT,
                    last_error TEXT,
                    records_last_fetched INTEGER NOT NULL DEFAULT 0,
                    meta_json TEXT
                );

                CREATE TABLE IF NOT EXISTS ingestion_jobs (
                    job_id TEXT PRIMARY KEY,
                    job_type TEXT NOT NULL,
                    target TEXT NOT NULL,
                    trigger_source TEXT NOT NULL,
                    status TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    fetched_count INTEGER NOT NULL DEFAULT 0,
                    valid_count INTEGER NOT NULL DEFAULT 0,
                    invalid_count INTEGER NOT NULL DEFAULT 0,
                    updated_count INTEGER NOT NULL DEFAULT 0,
                    preserved_count INTEGER NOT NULL DEFAULT 0,
                    error TEXT,
                    details_json TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_jobs_started
                    ON ingestion_jobs(started_at DESC);

                CREATE TABLE IF NOT EXISTS validation_failures (
                    failure_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    norad_cat_id INTEGER,
                    provider_id TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    recorded_at TEXT NOT NULL,
                    job_id TEXT
                );

                CREATE TABLE IF NOT EXISTS reconciliation_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    norad_cat_id INTEGER NOT NULL,
                    winning_provider TEXT NOT NULL,
                    challenger_provider TEXT NOT NULL,
                    details_json TEXT NOT NULL,
                    recorded_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS scheduler_leases (
                    lease_name TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    acquired_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    heartbeat_at TEXT NOT NULL,
                    meta_json TEXT
                );

                CREATE TABLE IF NOT EXISTS scheduler_state (
                    state_key TEXT PRIMARY KEY,
                    scheduler_enabled INTEGER NOT NULL DEFAULT 1,
                    last_scheduled_check TEXT,
                    last_refresh_attempt TEXT,
                    last_successful_fetch TEXT,
                    last_successful_element_update TEXT,
                    next_scheduled_check TEXT,
                    current_job_status TEXT NOT NULL DEFAULT 'IDLE',
                    consecutive_failures INTEGER NOT NULL DEFAULT 0,
                    backoff_until TEXT,
                    cooldown_until TEXT,
                    cooldown_reason TEXT,
                    last_received_count INTEGER NOT NULL DEFAULT 0,
                    last_validated_count INTEGER NOT NULL DEFAULT 0,
                    last_updated_count INTEGER NOT NULL DEFAULT 0,
                    last_preserved_count INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT,
                    updated_at TEXT NOT NULL,
                    meta_json TEXT
                );
                """
            )

    def upsert_active_records(
        self,
        records_with_conflicts: list[tuple[CanonicalOrbitalRecord, dict[str, Any] | None]],
        *,
        now_iso: str | None = None,
    ) -> dict[str, int]:
        ts = now_iso or utc_iso()
        inserted_versions = 0
        updated_active = 0
        unchanged = 0
        conflicts_logged = 0

        with self._lock, self._connect() as conn:
            for canon, conflict in records_with_conflicts:
                row_existing_hash = conn.execute(
                    "SELECT version_number, content_checksum FROM satellite_versions WHERE norad_cat_id = ? AND content_checksum = ?",
                    (canon.norad_cat_id, canon.content_checksum),
                ).fetchone()

                if row_existing_hash is None:
                    max_ver_row = conn.execute(
                        "SELECT COALESCE(MAX(version_number), 0) AS max_ver FROM satellite_versions WHERE norad_cat_id = ?",
                        (canon.norad_cat_id,),
                    ).fetchone()
                    next_ver = int(max_ver_row["max_ver"]) + 1
                    conn.execute(
                        """
                        INSERT INTO satellite_versions (
                            norad_cat_id, version_number, source_provider, source_group, element_format,
                            epoch, fetched_at, published_at, validated_at, content_checksum, raw_checksum,
                            raw_payload_json, normalized_json, tle_omm_conflict, reconciliation_conflict, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            canon.norad_cat_id,
                            next_ver,
                            canon.source_provider,
                            canon.source_group,
                            canon.element_format,
                            canon.epoch,
                            canon.fetched_at,
                            canon.published_at,
                            canon.validated_at,
                            canon.content_checksum,
                            canon.raw_checksum,
                            canon.raw_payload_json,
                            _json_dumps_canonical(canon.normalized_record),
                            1 if canon.tle_omm_conflict else 0,
                            1 if conflict else 0,
                            ts,
                        ),
                    )
                    inserted_versions += 1
                    version_num = next_ver
                else:
                    version_num = int(row_existing_hash["version_number"])
                    unchanged += 1

                canon.element_version = version_num
                canon.normalized_record["ELEMENT_VERSION"] = version_num

                active_row = conn.execute(
                    "SELECT content_checksum, normalized_json FROM active_satellites WHERE norad_cat_id = ?",
                    (canon.norad_cat_id,),
                ).fetchone()

                # Merge preserved SOURCE_GROUPS if already stored
                if active_row is not None:
                    try:
                        prev_norm = json.loads(active_row["normalized_json"])
                        merged_groups = list(prev_norm.get("SOURCE_GROUPS") or [])
                        for g in canon.normalized_record.get("SOURCE_GROUPS") or []:
                            if g not in merged_groups:
                                merged_groups.append(g)
                        if merged_groups:
                            canon.normalized_record["SOURCE_GROUPS"] = merged_groups
                    except Exception:
                        pass

                conn.execute(
                    """
                    INSERT INTO active_satellites (
                        norad_cat_id, object_name, object_id, active_version, source_provider,
                        epoch, fetched_at, published_at, validated_at, content_checksum,
                        normalized_json, reconciliation_conflict, reconciliation_details_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(norad_cat_id) DO UPDATE SET
                        object_name = excluded.object_name,
                        object_id = excluded.object_id,
                        active_version = excluded.active_version,
                        source_provider = excluded.source_provider,
                        epoch = excluded.epoch,
                        fetched_at = excluded.fetched_at,
                        published_at = excluded.published_at,
                        validated_at = excluded.validated_at,
                        content_checksum = excluded.content_checksum,
                        normalized_json = excluded.normalized_json,
                        reconciliation_conflict = excluded.reconciliation_conflict,
                        reconciliation_details_json = excluded.reconciliation_details_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        canon.norad_cat_id,
                        canon.object_name,
                        canon.object_id,
                        version_num,
                        canon.source_provider,
                        canon.epoch,
                        canon.fetched_at,
                        canon.published_at,
                        canon.validated_at,
                        canon.content_checksum,
                        _json_dumps_canonical(canon.normalized_record),
                        1 if conflict else 0,
                        _json_dumps_canonical(conflict) if conflict else None,
                        ts,
                    ),
                )
                if active_row is None or active_row["content_checksum"] != canon.content_checksum:
                    updated_active += 1

                if conflict is not None:
                    conn.execute(
                        """
                        INSERT INTO reconciliation_events (
                            norad_cat_id, winning_provider, challenger_provider, details_json, recorded_at
                        ) VALUES (?, ?, ?, ?, ?)
                        """,
                        (
                            canon.norad_cat_id,
                            str(conflict.get("winning_provider", canon.source_provider)),
                            str(conflict.get("challenger_provider", "unknown")),
                            _json_dumps_canonical(conflict),
                            ts,
                        ),
                    )
                    conflicts_logged += 1

        return {
            "inserted_versions": inserted_versions,
            "updated_active": updated_active,
            "unchanged": unchanged,
            "conflicts_logged": conflicts_logged,
        }

    def get_active_records(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM active_satellites ORDER BY norad_cat_id ASC"
            ).fetchall()
            out: list[dict[str, Any]] = []
            for row in rows:
                rec = json.loads(row["normalized_json"])
                rec.setdefault("ELEMENT_VERSION", int(row["active_version"]))
                rec.setdefault("SOURCE_PROVIDER", row["source_provider"])
                rec.setdefault("FETCHED_AT", row["fetched_at"])
                if row["published_at"] is not None:
                    rec.setdefault("PUBLISHED_AT", row["published_at"])
                rec.setdefault("VALIDATED_AT", row["validated_at"])
                rec.setdefault("CONTENT_CHECKSUM", row["content_checksum"])
                rec["RECONCILIATION_CONFLICT"] = bool(row["reconciliation_conflict"])
                out.append(rec)
            return out

    def get_satellite(self, norad_id: int) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM active_satellites WHERE norad_cat_id = ?",
                (int(norad_id),),
            ).fetchone()
            if row is None:
                return None
            rec = json.loads(row["normalized_json"])
            rec["ELEMENT_VERSION"] = int(row["active_version"])
            rec["SOURCE_PROVIDER"] = row["source_provider"]
            rec["FETCHED_AT"] = row["fetched_at"]
            rec["VALIDATED_AT"] = row["validated_at"]
            if row["published_at"] is not None:
                rec["PUBLISHED_AT"] = row["published_at"]
            rec["CONTENT_CHECKSUM"] = row["content_checksum"]
            rec["RECONCILIATION_CONFLICT"] = bool(row["reconciliation_conflict"])
            rec["RECONCILIATION_DETAILS"] = (
                json.loads(row["reconciliation_details_json"])
                if row["reconciliation_details_json"]
                else None
            )
            return rec

    def get_satellite_history(self, norad_id: int, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT version_number, source_provider, source_group, element_format,
                       epoch, fetched_at, published_at, validated_at, content_checksum,
                       raw_checksum, tle_omm_conflict, reconciliation_conflict, created_at,
                       normalized_json
                FROM satellite_versions
                WHERE norad_cat_id = ?
                ORDER BY version_number DESC
                LIMIT ?
                """,
                (int(norad_id), int(limit)),
            ).fetchall()
            history: list[dict[str, Any]] = []
            for row in rows:
                norm = json.loads(row["normalized_json"])
                history.append({
                    "norad_cat_id": int(norad_id),
                    "version_number": int(row["version_number"]),
                    "source_provider": row["source_provider"],
                    "source_group": row["source_group"],
                    "element_format": row["element_format"],
                    "epoch": row["epoch"],
                    "fetched_at": row["fetched_at"],
                    "published_at": row["published_at"],
                    "validated_at": row["validated_at"],
                    "content_checksum": row["content_checksum"],
                    "raw_checksum": row["raw_checksum"],
                    "tle_omm_conflict": bool(row["tle_omm_conflict"]),
                    "reconciliation_conflict": bool(row["reconciliation_conflict"]),
                    "created_at": row["created_at"],
                    "mean_motion": norm.get("MEAN_MOTION"),
                    "eccentricity": norm.get("ECCENTRICITY"),
                    "inclination": norm.get("INCLINATION"),
                })
            return history

    def upsert_provider_status(self, status_dict: dict[str, Any]) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO provider_status (
                    provider_id, display_name, configured, health_state,
                    last_attempt_at, last_success_at, last_http_status,
                    etag, last_modified, consecutive_failures, circuit_state,
                    circuit_opened_at, retry_after_until, last_error,
                    records_last_fetched, meta_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(provider_id) DO UPDATE SET
                    display_name = excluded.display_name,
                    configured = excluded.configured,
                    health_state = excluded.health_state,
                    last_attempt_at = excluded.last_attempt_at,
                    last_success_at = COALESCE(excluded.last_success_at, provider_status.last_success_at),
                    last_http_status = excluded.last_http_status,
                    etag = COALESCE(excluded.etag, provider_status.etag),
                    last_modified = COALESCE(excluded.last_modified, provider_status.last_modified),
                    consecutive_failures = excluded.consecutive_failures,
                    circuit_state = excluded.circuit_state,
                    circuit_opened_at = excluded.circuit_opened_at,
                    retry_after_until = excluded.retry_after_until,
                    last_error = excluded.last_error,
                    records_last_fetched = excluded.records_last_fetched,
                    meta_json = excluded.meta_json
                """,
                (
                    status_dict["provider_id"],
                    status_dict.get("display_name", status_dict["provider_id"]),
                    1 if status_dict.get("configured", True) else 0,
                    status_dict.get("health_state", "UNKNOWN"),
                    status_dict.get("last_attempt_at"),
                    status_dict.get("last_success_at"),
                    status_dict.get("last_http_status"),
                    status_dict.get("etag"),
                    status_dict.get("last_modified"),
                    int(status_dict.get("consecutive_failures", 0)),
                    status_dict.get("circuit_state", "CLOSED"),
                    status_dict.get("circuit_opened_at"),
                    status_dict.get("retry_after_until"),
                    redact_secrets(status_dict.get("last_error")) if status_dict.get("last_error") else None,
                    int(status_dict.get("records_last_fetched", 0)),
                    _json_dumps_canonical(status_dict.get("meta") or {}),
                ),
            )

    def get_provider_statuses(self) -> dict[str, dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM provider_status ORDER BY provider_id ASC").fetchall()
            out: dict[str, dict[str, Any]] = {}
            for row in rows:
                out[row["provider_id"]] = {
                    "provider_id": row["provider_id"],
                    "display_name": row["display_name"],
                    "configured": bool(row["configured"]),
                    "health_state": row["health_state"],
                    "last_attempt_at": row["last_attempt_at"],
                    "last_success_at": row["last_success_at"],
                    "last_http_status": row["last_http_status"],
                    "etag": row["etag"],
                    "last_modified": row["last_modified"],
                    "consecutive_failures": int(row["consecutive_failures"]),
                    "circuit_state": row["circuit_state"],
                    "circuit_open": row["circuit_state"] == "OPEN",
                    "circuit_opened_at": row["circuit_opened_at"],
                    "retry_after_until": row["retry_after_until"],
                    "last_error": redact_secrets(row["last_error"]) if row["last_error"] else None,
                    "records_last_fetched": int(row["records_last_fetched"]),
                    "meta": json.loads(row["meta_json"]) if row["meta_json"] else {},
                }
            return out

    def record_job_start(
        self,
        *,
        job_id: str,
        job_type: str,
        target: str,
        trigger_source: str,
        started_at: str,
    ) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO ingestion_jobs (job_id, job_type, target, trigger_source, status, started_at)
                VALUES (?, ?, ?, ?, 'RUNNING', ?)
                """,
                (job_id, job_type, target, trigger_source, started_at),
            )

    def record_job_finish(
        self,
        *,
        job_id: str,
        status: str,
        finished_at: str,
        fetched_count: int = 0,
        valid_count: int = 0,
        invalid_count: int = 0,
        updated_count: int = 0,
        preserved_count: int = 0,
        error: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE ingestion_jobs
                SET status = ?, finished_at = ?, fetched_count = ?, valid_count = ?,
                    invalid_count = ?, updated_count = ?, preserved_count = ?,
                    error = ?, details_json = ?
                WHERE job_id = ?
                """,
                (
                    status,
                    finished_at,
                    int(fetched_count),
                    int(valid_count),
                    int(invalid_count),
                    int(updated_count),
                    int(preserved_count),
                    redact_secrets(error) if error else None,
                    _json_dumps_canonical(details or {}),
                    job_id,
                ),
            )

    def record_validation_failures(self, failures: list[dict[str, Any]], *, job_id: str | None = None) -> None:
        if not failures:
            return
        with self._lock, self._connect() as conn:
            for item in failures:
                norad_raw = item.get("norad_cat_id")
                try:
                    norad_val = int(norad_raw) if norad_raw is not None else None
                except (TypeError, ValueError):
                    norad_val = None
                conn.execute(
                    """
                    INSERT INTO validation_failures (norad_cat_id, provider_id, reason, recorded_at, job_id)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        norad_val,
                        str(item.get("provider_id", "unknown")),
                        redact_secrets(item.get("reason", "Validation error")),
                        str(item.get("recorded_at") or utc_iso()),
                        job_id,
                    ),
                )

    def get_jobs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM ingestion_jobs ORDER BY started_at DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                out.append({
                    "job_id": r["job_id"],
                    "job_type": r["job_type"],
                    "target": r["target"],
                    "trigger_source": r["trigger_source"],
                    "status": r["status"],
                    "started_at": r["started_at"],
                    "finished_at": r["finished_at"],
                    "fetched_count": int(r["fetched_count"]),
                    "valid_count": int(r["valid_count"]),
                    "invalid_count": int(r["invalid_count"]),
                    "updated_count": int(r["updated_count"]),
                    "preserved_count": int(r["preserved_count"]),
                    "error": redact_secrets(r["error"]) if r["error"] else None,
                    "details": json.loads(r["details_json"]) if r["details_json"] else {},
                })
            return out

    def get_recent_validation_failures(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM validation_failures ORDER BY failure_id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
            return [
                {
                    "failure_id": int(r["failure_id"]),
                    "norad_cat_id": r["norad_cat_id"],
                    "provider_id": r["provider_id"],
                    "reason": r["reason"],
                    "recorded_at": r["recorded_at"],
                    "job_id": r["job_id"],
                }
                for r in rows
            ]

    def get_recent_reconciliations(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM reconciliation_events ORDER BY event_id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
            return [
                {
                    "event_id": int(r["event_id"]),
                    "norad_cat_id": int(r["norad_cat_id"]),
                    "winning_provider": r["winning_provider"],
                    "challenger_provider": r["challenger_provider"],
                    "details": json.loads(r["details_json"]),
                    "recorded_at": r["recorded_at"],
                }
                for r in rows
            ]

    def count_versions(self) -> int:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM satellite_versions").fetchone()
            return int(row["cnt"]) if row else 0

    def try_acquire_lease(
        self,
        lease_name: str,
        owner_id: str,
        ttl_seconds: float,
        *,
        now: datetime | None = None,
        meta: dict[str, Any] | None = None,
    ) -> tuple[bool, dict[str, Any]]:
        """Atomically acquire or renew a DB-backed lease so multiple workers cannot overlap."""
        now_dt = (now or utc_now()).astimezone(timezone.utc)
        now_iso = utc_iso(now_dt)
        exp_iso = utc_iso(now_dt + timedelta(seconds=max(1.0, float(ttl_seconds))))
        meta_json = json.dumps(meta) if meta is not None else None
        with self._lock, self._connect() as conn:
            if not conn.in_transaction:
                conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """
                INSERT INTO scheduler_leases (
                    lease_name, owner_id, acquired_at, expires_at, heartbeat_at, meta_json
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(lease_name) DO UPDATE SET
                    owner_id = excluded.owner_id,
                    acquired_at = CASE
                        WHEN scheduler_leases.owner_id = excluded.owner_id THEN scheduler_leases.acquired_at
                        ELSE excluded.acquired_at
                    END,
                    expires_at = excluded.expires_at,
                    heartbeat_at = excluded.heartbeat_at,
                    meta_json = excluded.meta_json
                WHERE scheduler_leases.owner_id = excluded.owner_id
                   OR scheduler_leases.expires_at <= ?
                """,
                (lease_name, owner_id, now_iso, exp_iso, now_iso, meta_json, now_iso),
            )
            row = conn.execute(
                "SELECT * FROM scheduler_leases WHERE lease_name = ?",
                (lease_name,),
            ).fetchone()
        if row is None:
            return False, {"lease_name": lease_name, "owner_id": None}
        lease_dict = {
            "lease_name": row["lease_name"],
            "owner_id": row["owner_id"],
            "acquired_at": row["acquired_at"],
            "expires_at": row["expires_at"],
            "heartbeat_at": row["heartbeat_at"],
            "meta": json.loads(row["meta_json"]) if row["meta_json"] else {},
        }
        return (row["owner_id"] == owner_id), lease_dict

    def renew_lease(self, lease_name: str, owner_id: str, ttl_seconds: float, *, now: datetime) -> bool:
        """Extend a lease this owner still holds. Never creates one or takes another owner's."""
        now_dt = now.astimezone(timezone.utc)
        exp_iso = utc_iso(now_dt + timedelta(seconds=max(1.0, float(ttl_seconds))))
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE scheduler_leases SET expires_at = MAX(expires_at, ?), heartbeat_at = ?
                WHERE lease_name = ? AND owner_id = ?
                """,
                (exp_iso, utc_iso(now_dt), lease_name, owner_id),
            )
            return int(cur.rowcount or 0) > 0

    def release_lease(self, lease_name: str, owner_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM scheduler_leases WHERE lease_name = ? AND owner_id = ?",
                (lease_name, owner_id),
            )
            return int(cur.rowcount or 0) > 0

    def get_lease(self, lease_name: str, *, now: datetime | None = None) -> dict[str, Any] | None:
        now_dt = (now or utc_now()).astimezone(timezone.utc)
        now_iso = utc_iso(now_dt)
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM scheduler_leases WHERE lease_name = ?",
                (lease_name,),
            ).fetchone()
        if row is None:
            return None
        return {
            "lease_name": row["lease_name"],
            "owner_id": row["owner_id"],
            "acquired_at": row["acquired_at"],
            "expires_at": row["expires_at"],
            "heartbeat_at": row["heartbeat_at"],
            "active": str(row["expires_at"]) > now_iso,
            "meta": json.loads(row["meta_json"]) if row["meta_json"] else {},
        }

    def get_scheduler_state(self, state_key: str = "default") -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM scheduler_state WHERE state_key = ?",
                (state_key,),
            ).fetchone()
        if row is None:
            return {
                "state_key": state_key,
                "scheduler_enabled": True,
                "last_scheduled_check": None,
                "last_refresh_attempt": None,
                "last_successful_fetch": None,
                "last_successful_element_update": None,
                "next_scheduled_check": None,
                "current_job_status": "IDLE",
                "consecutive_failures": 0,
                "backoff_until": None,
                "cooldown_until": None,
                "cooldown_reason": None,
                "last_received_count": 0,
                "last_validated_count": 0,
                "last_updated_count": 0,
                "last_preserved_count": 0,
                "last_error": None,
                "updated_at": None,
                "meta": {},
            }
        return {
            "state_key": row["state_key"],
            "scheduler_enabled": bool(row["scheduler_enabled"]),
            "last_scheduled_check": row["last_scheduled_check"],
            "last_refresh_attempt": row["last_refresh_attempt"],
            "last_successful_fetch": row["last_successful_fetch"],
            "last_successful_element_update": row["last_successful_element_update"],
            "next_scheduled_check": row["next_scheduled_check"],
            "current_job_status": row["current_job_status"],
            "consecutive_failures": int(row["consecutive_failures"]),
            "backoff_until": row["backoff_until"],
            "cooldown_until": row["cooldown_until"],
            "cooldown_reason": row["cooldown_reason"],
            "last_received_count": int(row["last_received_count"]),
            "last_validated_count": int(row["last_validated_count"]),
            "last_updated_count": int(row["last_updated_count"]),
            "last_preserved_count": int(row["last_preserved_count"]),
            "last_error": row["last_error"],
            "updated_at": row["updated_at"],
            "meta": json.loads(row["meta_json"]) if row["meta_json"] else {},
        }

    def upsert_scheduler_state(self, state: dict[str, Any], *, state_key: str = "default", now_iso: str | None = None) -> None:
        ts = now_iso or utc_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO scheduler_state (
                    state_key, scheduler_enabled, last_scheduled_check, last_refresh_attempt,
                    last_successful_fetch, last_successful_element_update, next_scheduled_check,
                    current_job_status, consecutive_failures, backoff_until, cooldown_until,
                    cooldown_reason, last_received_count, last_validated_count, last_updated_count,
                    last_preserved_count, last_error, updated_at, meta_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(state_key) DO UPDATE SET
                    scheduler_enabled = excluded.scheduler_enabled,
                    last_scheduled_check = excluded.last_scheduled_check,
                    last_refresh_attempt = excluded.last_refresh_attempt,
                    last_successful_fetch = excluded.last_successful_fetch,
                    last_successful_element_update = excluded.last_successful_element_update,
                    next_scheduled_check = excluded.next_scheduled_check,
                    current_job_status = excluded.current_job_status,
                    consecutive_failures = excluded.consecutive_failures,
                    backoff_until = excluded.backoff_until,
                    cooldown_until = excluded.cooldown_until,
                    cooldown_reason = excluded.cooldown_reason,
                    last_received_count = excluded.last_received_count,
                    last_validated_count = excluded.last_validated_count,
                    last_updated_count = excluded.last_updated_count,
                    last_preserved_count = excluded.last_preserved_count,
                    last_error = excluded.last_error,
                    updated_at = excluded.updated_at,
                    meta_json = excluded.meta_json
                """,
                (
                    state_key,
                    1 if state.get("scheduler_enabled", True) else 0,
                    state.get("last_scheduled_check"),
                    state.get("last_refresh_attempt"),
                    state.get("last_successful_fetch"),
                    state.get("last_successful_element_update"),
                    state.get("next_scheduled_check"),
                    str(state.get("current_job_status") or "IDLE"),
                    int(state.get("consecutive_failures") or 0),
                    state.get("backoff_until"),
                    state.get("cooldown_until"),
                    state.get("cooldown_reason"),
                    int(state.get("last_received_count") or 0),
                    int(state.get("last_validated_count") or 0),
                    int(state.get("last_updated_count") or 0),
                    int(state.get("last_preserved_count") or 0),
                    state.get("last_error"),
                    ts,
                    json.dumps(state.get("meta") or {}),
                ),
            )


class LiveIngestionService:
    """Orchestrates providers, SQLite versioning, freshness calculation, and background scheduling."""

    def __init__(
        self,
        *,
        db_path: Path = DEFAULT_DB_PATH,
        catalogue_path: Path = CATALOGUE_PATH,
        metadata_path: Path = METADATA_PATH,
        providers: dict[str, OrbitalDataProvider] | None = None,
        provider_priority: tuple[str, ...] = ("space-track", "celestrak", "cached"),
        freshness_thresholds: FreshnessThresholds | None = None,
        groups: tuple[str, ...] = DEFAULT_GROUPS,
        poll_interval_seconds: float | None = None,
        manual_cooldown_seconds: float | None = None,
        enforce_provider_intervals: bool = True,
        sync_json: bool = True,
        on_commit: Callable[[dict[str, Any]], None] | None = None,
        scheduler_config: SchedulerConfig | None = None,
        worker_id: str | None = None,
        now_fn: Callable[[], datetime] | None = None,
        rng_seed: int = 42,
    ) -> None:
        self.store = LiveCatalogueStore(db_path=db_path)
        self.catalogue_path = Path(catalogue_path)
        self.metadata_path = Path(metadata_path)
        self.groups = tuple(groups)
        self.sync_json = sync_json
        self.on_commit = on_commit
        self.enforce_provider_intervals = enforce_provider_intervals
        self.freshness_engine = FreshnessEngine(thresholds=freshness_thresholds)
        self.reconciler = MultiSourceReconciler(provider_priority=provider_priority)

        self.scheduler_config = scheduler_config or SchedulerConfig.from_env(
            poll_interval_override=poll_interval_seconds,
            enforce_min_celestrak_interval=enforce_provider_intervals,
        )
        env_poll = float(os.environ.get("SANJAYA_POLL_INTERVAL_SECONDS", "900"))
        self.poll_interval_seconds = float(
            poll_interval_seconds if poll_interval_seconds is not None else self.scheduler_config.poll_interval_seconds or env_poll
        )
        env_cd = float(os.environ.get("SANJAYA_MANUAL_REFRESH_COOLDOWN_SECONDS", str(DEFAULT_MANUAL_COOLDOWN_SECONDS)))
        self.manual_cooldown_seconds = float(manual_cooldown_seconds if manual_cooldown_seconds is not None else env_cd)

        self.worker_id = worker_id or f"worker-{os.getpid()}-{uuid.uuid4().hex[:8]}"
        self.now_fn: Callable[[], datetime] = now_fn or utc_now
        self._rng = random.Random(rng_seed)

        self.providers: dict[str, OrbitalDataProvider] = providers if providers is not None else {
            "celestrak": CelesTrakProviderAdapter(),
            "space-track": SpaceTrackProviderAdapter(),
        }

        self._lock = threading.RLock()
        self._active_jobs: dict[str, str] = {}  # job_key -> job_id
        self._job_lease_owners: dict[str, str] = {}
        self._job_heartbeats: dict[str, threading.Event] = {}
        self.lease_heartbeat_seconds: float | None = None  # default: a third of the TTL
        self._last_manual_trigger: dict[str, float] = {}
        self._group_http_cache: dict[str, dict[str, Any]] = {}
        self._scheduler_thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._started = False

        self._initialize_provider_rows()
        self.bootstrap_from_json_if_empty()
        self._hydrate_http_cache_from_metadata()
        self._ensure_initial_scheduler_state()

    def _hydrate_http_cache_from_metadata(self) -> None:
        """Restore per-group last_success and 403-block state from metadata/provider rows without losing history."""
        if not self.metadata_path.exists():
            return
        try:
            meta = json.loads(self.metadata_path.read_text(encoding="utf-8"))
        except Exception:
            return
        if not isinstance(meta, dict):
            return
        for gs in meta.get("group_statuses") or []:
            if not isinstance(gs, dict) or not gs.get("group"):
                continue
            key = f"celestrak:group:{gs['group']}"
            if key not in self._group_http_cache:
                self._group_http_cache[key] = {
                    "last_success_at": gs.get("last_success_utc") or gs.get("retrieval_timestamp"),
                    "forbidden_403": bool(gs.get("forbidden_403") or gs.get("http_status") == 403),
                    "http_status": gs.get("http_status"),
                    "valid": gs.get("valid", 0),
                }
        prov_statuses = self.store.get_provider_statuses()
        ct_row = prov_statuses.get("celestrak")
        if ct_row and not ct_row.get("last_success_at") and meta.get("timestamp"):
            self.store.upsert_provider_status({
                **ct_row,
                "last_success_at": meta.get("timestamp"),
                "last_attempt_at": meta.get("last_refresh_attempt_utc") or meta.get("timestamp"),
                "health_state": "HEALTHY" if ct_row.get("health_state") == "READY" else ct_row.get("health_state", "READY"),
            })

    def _initialize_provider_rows(self) -> None:
        existing = self.store.get_provider_statuses()
        for pid, prov in self.providers.items():
            prev = existing.get(pid, {})
            configured = bool(prov.is_configured())
            cb = getattr(prov, "circuit_breaker", None)
            health = "NOT_CONFIGURED" if not configured else prev.get("health_state", "READY")
            self.store.upsert_provider_status({
                "provider_id": pid,
                "display_name": getattr(prov, "display_name", pid),
                "configured": configured,
                "health_state": health,
                "last_attempt_at": prev.get("last_attempt_at"),
                "last_success_at": prev.get("last_success_at"),
                "last_http_status": prev.get("last_http_status"),
                "etag": prev.get("etag"),
                "last_modified": prev.get("last_modified"),
                "consecutive_failures": cb.consecutive_failures if cb else prev.get("consecutive_failures", 0),
                "circuit_state": cb.state if cb else prev.get("circuit_state", "CLOSED"),
                "circuit_opened_at": cb.opened_at if cb else prev.get("circuit_opened_at"),
                "retry_after_until": prev.get("retry_after_until"),
                "last_error": prev.get("last_error"),
                "records_last_fetched": prev.get("records_last_fetched", 0),
                "meta": {
                    "min_interval_seconds": getattr(prov, "min_interval_seconds", 0),
                },
            })

    def bootstrap_from_json_if_empty(self, now: datetime | None = None) -> int:
        """Seed SQLite active records and version history from existing JSON catalogue if DB is empty."""
        if self.store.get_active_records():
            return 0
        records, meta = load_cached_catalogue(self.catalogue_path, self.metadata_path)
        if not records:
            return 0
        fetched_at = (meta or {}).get("timestamp") or utc_iso(now)
        now_iso = utc_iso(now)
        canonical_pairs: list[tuple[CanonicalOrbitalRecord, dict[str, Any] | None]] = []
        for rec in records:
            prov = str(rec.get("SOURCE_PROVIDER") or "celestrak")
            groups = rec.get("SOURCE_GROUPS") or []
            grp = str(groups[0]) if groups else None
            canon, _ = normalize_and_validate_record(
                rec,
                source_provider=prov,
                fetched_at=fetched_at,
                validated_at=now_iso,
                source_group=grp,
            )
            if canon is not None:
                if groups:
                    canon.normalized_record["SOURCE_GROUPS"] = list(groups)
                canonical_pairs.append((canon, None))
        if canonical_pairs:
            self.store.upsert_active_records(canonical_pairs, now_iso=now_iso)
        return len(canonical_pairs)

    def _sync_active_to_json(self, now_dt: datetime) -> None:
        if not self.sync_json:
            return
        records = self.store.get_active_records()
        if not records:
            return
        object_types, source_counts = count_metadata(records)
        earliest, latest = epoch_range(records)
        prov_statuses = self.store.get_provider_statuses()
        fetch_times = [str(r.get("FETCHED_AT")) for r in records if r.get("FETCHED_AT")]
        latest_fetch = max(fetch_times) if fetch_times else utc_iso(now_dt)
        now_iso = utc_iso(now_dt)
        group_statuses: list[dict[str, Any]] = []
        for grp in self.groups:
            cache_entry = self._group_http_cache.get(f"celestrak:group:{grp}", {})
            group_statuses.append({
                "source": "celestrak",
                "group": grp,
                "retrieval_timestamp": cache_entry.get("last_success_at") or latest_fetch,
                "last_success_utc": cache_entry.get("last_success_at") or latest_fetch,
                "http_status": cache_entry.get("http_status", 200),
                "forbidden_403": bool(cache_entry.get("forbidden_403", False)),
                "valid": int(source_counts.get(grp, 0)),
            })
        meta = {
            "timestamp": latest_fetch,
            "last_refresh_attempt_utc": now_iso,
            "refreshed_from_network": True,
            "canonical_store": "sqlite",
            "source": "live-infrastructure",
            "groups": list(self.groups),
            "group_statuses": group_statuses,
            "record_count": len(records),
            "object_type_counts": object_types,
            "source_group_counts": source_counts,
            "data_epoch_range": {"earliest": earliest, "latest": latest},
            "providers": {
                pid: {
                    "health_state": ps.get("health_state"),
                    "last_success_at": ps.get("last_success_at"),
                }
                for pid, ps in prov_statuses.items()
            },
        }
        save_catalogue(records, meta, self.catalogue_path, self.metadata_path)

    def _update_provider_row_from_result(
        self,
        provider_id: str,
        res: ProviderFetchResult,
        *,
        now_dt: datetime,
    ) -> None:
        prov = self.providers.get(provider_id)
        existing = self.store.get_provider_statuses().get(provider_id, {})
        cb = getattr(prov, "circuit_breaker", None)

        if res.status == "not_configured":
            health = "NOT_CONFIGURED"
        elif res.circuit_open or (cb and cb.state == "OPEN"):
            health = "CIRCUIT_OPEN"
        elif res.auth_failed or res.status == "auth_failed":
            health = "AUTH_FAILED"
        elif res.rate_limited or res.status == "throttled":
            health = "RATE_LIMITED"
        elif res.status in ("ok", "not_modified"):
            health = "HEALTHY"
        else:
            health = "DEGRADED"

        retry_until = None
        if res.retry_after_seconds and res.retry_after_seconds > 0:
            retry_until = utc_iso(datetime.fromtimestamp(now_dt.timestamp() + res.retry_after_seconds, tz=timezone.utc))

        prev_success = existing.get("last_success_at")
        new_success = res.fetched_at if res.status in ("ok", "not_modified") else prev_success

        self.store.upsert_provider_status({
            "provider_id": provider_id,
            "display_name": getattr(prov, "display_name", provider_id),
            "configured": bool(prov.is_configured()) if prov else True,
            "health_state": health,
            "last_attempt_at": res.fetched_at,
            "last_success_at": new_success,
            "last_http_status": res.http_status,
            "etag": res.etag or existing.get("etag"),
            "last_modified": res.last_modified or existing.get("last_modified"),
            "consecutive_failures": cb.consecutive_failures if cb else (0 if res.status in ("ok", "not_modified") else existing.get("consecutive_failures", 0) + 1),
            "circuit_state": cb.state if cb else ("OPEN" if res.circuit_open else "CLOSED"),
            "circuit_opened_at": cb.opened_at if cb else existing.get("circuit_opened_at"),
            "retry_after_until": retry_until,
            "last_error": None if res.status in ("ok", "not_modified") else res.error,
            "records_last_fetched": len(res.records) if res.status == "ok" else existing.get("records_last_fetched", 0),
            "meta": {
                "min_interval_seconds": getattr(prov, "min_interval_seconds", 0) if prov else 0,
                "duration_ms": res.duration_ms,
                "not_modified": res.not_modified,
            },
        })

    def _can_poll_provider(self, provider_id: str, target_key: str, *, now_dt: datetime, force: bool = False) -> tuple[bool, str | None]:
        prov = self.providers.get(provider_id)
        if prov is None:
            return False, "Provider not registered"
        if not prov.is_configured():
            return False, "Provider not configured"
        cb = getattr(prov, "circuit_breaker", None)
        if cb and cb.is_open(now_dt):
            return False, "Provider circuit breaker open"

        statuses = self.store.get_provider_statuses()
        pstat = statuses.get(provider_id, {})
        retry_until = parse_utc_datetime(pstat.get("retry_after_until"))
        if retry_until is not None and now_dt < retry_until:
            rem = int((retry_until - now_dt).total_seconds())
            return False, f"Respecting Retry-After window ({rem}s remaining)"

        if not self.enforce_provider_intervals:
            return True, None

        min_sec = int(getattr(prov, "min_interval_seconds", 0))
        if provider_id == "celestrak" and self.scheduler_config.enforce_min_celestrak_interval:
            min_sec = max(int(MIN_CELESTRAK_UPDATE_SECONDS), min_sec)
        if min_sec <= 0:
            return True, None

        # Per-group/target cache check first, else provider-level last_success_at when target == "catalogue"
        cache_entry = self._group_http_cache.get(f"{provider_id}:{target_key}")
        if cache_entry and cache_entry.get("forbidden_403"):
            return False, "Blocked after previous HTTP 403 (CelesTrak policy)"
        last_dt = parse_utc_datetime(cache_entry.get("last_success_at")) if cache_entry else None
        if last_dt is None and target_key == "catalogue":
            last_dt = parse_utc_datetime(pstat.get("last_success_at"))
        if last_dt is not None and not force:
            elapsed = (now_dt - last_dt).total_seconds()
            if elapsed < min_sec:
                rem = int(min_sec - elapsed)
                if min_sec >= 7200:
                    return False, f"Within 2-hour provider update interval ({rem}s remaining)"
                return False, f"Within provider minimum update interval ({rem}s remaining)"
        # Even force=True respects CelesTrak 2h / Space-Track 1h policy when enforce_provider_intervals is enabled
        if last_dt is not None and force:
            elapsed = (now_dt - last_dt).total_seconds()
            if elapsed < min_sec:
                rem = int(min_sec - elapsed)
                if min_sec >= 7200:
                    return False, f"Rate-limit guard: within 2-hour provider minimum interval ({rem}s remaining)"
                return False, f"Rate-limit guard: within {min_sec}s provider minimum interval ({rem}s remaining)"
        return True, None

    def _acquire_job_lock(
        self,
        job_key: str,
        *,
        trigger_source: str,
        bypass_cooldown: bool = False,
        now_dt: datetime | None = None,
    ) -> tuple[str | None, str | None]:
        now_mono = time.monotonic()
        clock_dt = (now_dt or self.now_fn()).astimezone(timezone.utc)
        with self._lock:
            if job_key in self._active_jobs:
                return None, f"Refresh job already in progress for {job_key} (job_id={self._active_jobs[job_key]})"
            if trigger_source == "manual" and not bypass_cooldown and self.manual_cooldown_seconds > 0:
                last_t = self._last_manual_trigger.get(job_key)
                if last_t is not None and (now_mono - last_t) < self.manual_cooldown_seconds:
                    wait_s = max(1, int(math.ceil(self.manual_cooldown_seconds - (now_mono - last_t))))
                    return None, f"Manual refresh cooldown active ({wait_s}s remaining)"
                self._last_manual_trigger[job_key] = now_mono
            job_id = f"job-{uuid.uuid4().hex[:12]}"
            lease_owner = f"{self.worker_id}:{job_id}"
            acquired, lease_info = self.store.try_acquire_lease(
                f"job:{job_key}",
                lease_owner,
                ttl_seconds=max(60.0, float(self.scheduler_config.lease_ttl_seconds)),
                now=clock_dt,
                meta={"trigger_source": trigger_source, "job_id": job_id},
            )
            if not acquired:
                return None, (
                    f"Refresh job lock already held by {lease_info.get('owner_id')} "
                    f"until {lease_info.get('expires_at')}"
                )
            self._active_jobs[job_key] = job_id
            self._job_lease_owners[job_key] = lease_owner
            return job_id, None

    def _start_lease_heartbeat(self, job_key: str) -> None:
        """Keep the job lock, and the leader lease if held, alive while a fetch runs.

        Call only where ``_release_job_lock`` is guaranteed to follow.
        """
        ttl = max(60.0, float(self.scheduler_config.lease_ttl_seconds))
        interval = self.lease_heartbeat_seconds or max(1.0, float(self.scheduler_config.lease_ttl_seconds) / 3.0)
        done = threading.Event()
        with self._lock:
            lease_owner = self._job_lease_owners[job_key]
            self._job_heartbeats[job_key] = done

        def _beat() -> None:
            while not done.wait(timeout=interval):
                try:
                    now_dt = self.now_fn()
                    self.store.renew_lease(f"job:{job_key}", lease_owner, ttl, now=now_dt)
                    self.store.renew_lease(
                        "live_scheduler_leader",
                        self.worker_id,
                        self.scheduler_config.lease_ttl_seconds,
                        now=now_dt,
                    )
                except Exception as exc:
                    logger.warning("Lease renewal failed: %s", redact_secrets(exc))

        threading.Thread(target=_beat, name=f"sanjaya-lease-{job_key}", daemon=True).start()

    def _release_job_lock(self, job_key: str) -> None:
        with self._lock:
            done = self._job_heartbeats.pop(job_key, None)
            if done is not None:
                done.set()
            self._active_jobs.pop(job_key, None)
            lease_owner = self._job_lease_owners.pop(job_key, None)
        if lease_owner:
            self.store.release_lease(f"job:{job_key}", lease_owner)

    def _ensure_initial_scheduler_state(self) -> None:
        now_dt = self.now_fn().astimezone(timezone.utc)
        existing = self.store.get_scheduler_state()
        if existing.get("updated_at") is None:
            existing["scheduler_enabled"] = bool(self.scheduler_config.enabled)
            existing["current_job_status"] = "IDLE" if self.scheduler_config.enabled else "DISABLED"
            self.store.upsert_scheduler_state(existing, now_iso=utc_iso(now_dt))

    def refresh_catalogue(
        self,
        *,
        groups: tuple[str, ...] | None = None,
        provider_ids: tuple[str, ...] | None = None,
        trigger_source: str = "manual",
        now: datetime | None = None,
        force: bool = False,
        bypass_cooldown: bool = False,
    ) -> dict[str, Any]:
        now_dt = (now or self.now_fn()).astimezone(timezone.utc)
        target_groups = tuple(groups) if groups is not None else self.groups
        job_key = "catalogue" if groups is None else f"groups:{','.join(target_groups)}"
        job_id, lock_err = self._acquire_job_lock(
            job_key,
            trigger_source=trigger_source,
            bypass_cooldown=bypass_cooldown,
            now_dt=now_dt,
        )
        if job_id is None:
            return {
                "started": False,
                "status": "SKIPPED_LOCKED",
                "reason": lock_err,
                "job_id": None,
                "catalogue_count": len(self.store.get_active_records()),
            }

        self.store.record_job_start(
            job_id=job_id,
            job_type="catalogue_refresh",
            target=job_key,
            trigger_source=trigger_source,
            started_at=utc_iso(now_dt),
        )

        selected_providers = tuple(provider_ids) if provider_ids is not None else tuple(self.providers.keys())
        candidates_by_norad: dict[int, list[CanonicalOrbitalRecord]] = {}
        all_failures: list[dict[str, Any]] = []
        provider_notes: dict[str, Any] = {}
        fetched_total = 0
        valid_total = 0
        invalid_total = 0
        any_network_success = False
        had_errors = False

        try:
            self._start_lease_heartbeat(job_key)
            for pid in selected_providers:
                prov = self.providers.get(pid)
                if prov is None:
                    continue
                if not prov.is_configured():
                    provider_notes[pid] = {"status": "NOT_CONFIGURED"}
                    continue

                if pid == "celestrak":
                    group_summaries: list[dict[str, Any]] = []
                    for grp in target_groups:
                        allowed, block_reason = self._can_poll_provider(pid, f"group:{grp}", now_dt=now_dt, force=force)
                        if not allowed:
                            group_summaries.append({"group": grp, "status": "SKIPPED", "reason": block_reason})
                            continue
                        cache_entry = self._group_http_cache.get(f"{pid}:group:{grp}", {})
                        res = prov.fetch_group(
                            grp,
                            now=now_dt,
                            etag=cache_entry.get("etag"),
                            last_modified=cache_entry.get("last_modified"),
                        )
                        self._update_provider_row_from_result(pid, res, now_dt=now_dt)
                        if res.status in ("ok", "not_modified"):
                            any_network_success = True
                            self._group_http_cache[f"{pid}:group:{grp}"] = {
                                "last_success_at": res.fetched_at,
                                "etag": res.etag,
                                "last_modified": res.last_modified,
                            }
                        else:
                            had_errors = True
                        fetched_total += int(res.metadata.get("received", len(res.records) + len(res.validation_errors)))
                        valid_total += len(res.records)
                        invalid_total += len(res.validation_errors)
                        all_failures.extend(res.validation_errors)
                        for canon in res.records:
                            candidates_by_norad.setdefault(canon.norad_cat_id, []).append(canon)
                        group_summaries.append({
                            "group": grp,
                            "status": res.status,
                            "valid": len(res.records),
                            "invalid": len(res.validation_errors),
                            "http_status": res.http_status,
                            "not_modified": res.not_modified,
                            "error": res.error,
                        })
                    provider_notes[pid] = {"groups": group_summaries}
                else:
                    allowed, block_reason = self._can_poll_provider(pid, "catalogue", now_dt=now_dt, force=force)
                    if not allowed:
                        provider_notes[pid] = {"status": "SKIPPED", "reason": block_reason}
                        continue
                    cache_entry = self._group_http_cache.get(f"{pid}:catalogue", {})
                    # Query Space-Track for tracked NORAD IDs if catalogue exists, else full active batch
                    existing_ids = [int(r["NORAD_CAT_ID"]) for r in self.store.get_active_records()[:MAX_NORAD_FILTER_IDS]]
                    res = prov.fetch_satellites(
                        existing_ids,
                        now=now_dt,
                        etag=cache_entry.get("etag"),
                        last_modified=cache_entry.get("last_modified"),
                    )
                    self._update_provider_row_from_result(pid, res, now_dt=now_dt)
                    if res.status in ("ok", "not_modified"):
                        any_network_success = True
                        self._group_http_cache[f"{pid}:catalogue"] = {
                            "last_success_at": res.fetched_at,
                            "etag": res.etag,
                            "last_modified": res.last_modified,
                        }
                    else:
                        had_errors = True
                    fetched_total += len(res.records) + len(res.validation_errors)
                    valid_total += len(res.records)
                    invalid_total += len(res.validation_errors)
                    all_failures.extend(res.validation_errors)
                    for canon in res.records:
                        candidates_by_norad.setdefault(canon.norad_cat_id, []).append(canon)
                    provider_notes[pid] = {
                        "status": res.status,
                        "valid": len(res.records),
                        "invalid": len(res.validation_errors),
                        "error": res.error,
                    }

            if all_failures:
                self.store.record_validation_failures(all_failures, job_id=job_id)

            prov_health_map = {
                pid: ps.get("health_state", "HEALTHY")
                for pid, ps in self.store.get_provider_statuses().items()
            }

            # Reconcile candidates against existing cached records so older incoming never overwrites newer valid LKG
            reconciled_pairs: list[tuple[CanonicalOrbitalRecord, dict[str, Any] | None]] = []
            for norad_id, candidates in candidates_by_norad.items():
                existing = self.store.get_satellite(norad_id)
                if existing is not None:
                    existing_canon, _ = normalize_and_validate_record(
                        existing,
                        source_provider=str(existing.get("SOURCE_PROVIDER") or "cached"),
                        fetched_at=existing.get("FETCHED_AT") or now_dt,
                        validated_at=existing.get("VALIDATED_AT") or now_dt,
                    )
                    if existing_canon is not None:
                        candidates = list(candidates) + [existing_canon]
                winner, conflict = self.reconciler.reconcile(candidates, provider_health=prov_health_map)
                if winner is not None:
                    reconciled_pairs.append((winner, conflict))

            upsert_stats = self.store.upsert_active_records(reconciled_pairs, now_iso=utc_iso(now_dt))
            if upsert_stats["updated_active"] > 0:
                self._sync_active_to_json(now_dt)

            active_count = len(self.store.get_active_records())
            preserved_count = max(0, active_count - upsert_stats["updated_active"])

            if valid_total > 0 and not had_errors:
                job_status = "SUCCEEDED"
            elif any_network_success and had_errors:
                job_status = "PARTIAL_SUCCESS"
            elif any_network_success:
                job_status = "SUCCEEDED_NOT_MODIFIED"
            elif had_errors:
                job_status = "FAILED_PRESERVED_LKG"
            else:
                job_status = "SKIPPED_POLICY"

            self.store.record_job_finish(
                job_id=job_id,
                status=job_status,
                finished_at=utc_iso(now_dt),
                fetched_count=fetched_total,
                valid_count=valid_total,
                invalid_count=invalid_total,
                updated_count=upsert_stats["updated_active"],
                preserved_count=preserved_count,
                error=None if not had_errors else "One or more provider fetches failed or failed validation (LKG preserved)",
                details={"providers": provider_notes, "upsert": upsert_stats},
            )
            result_payload = {
                "started": True,
                "job_id": job_id,
                "status": job_status,
                "fetched_count": fetched_total,
                "received_count": fetched_total,
                "valid_count": valid_total,
                "invalid_count": invalid_total,
                "updated_count": upsert_stats["updated_active"],
                "inserted_versions": upsert_stats["inserted_versions"],
                "preserved_count": preserved_count,
                "conflicts_logged": upsert_stats["conflicts_logged"],
                "providers": provider_notes,
                "catalogue_count": active_count,
                "completed_utc": utc_iso(now_dt),
            }
            if callable(self.on_commit) and upsert_stats["updated_active"] > 0:
                self.on_commit(result_payload)
            if trigger_source != "scheduler":
                self._record_refresh_into_scheduler_state(result_payload, now_dt=now_dt)
            return result_payload
        finally:
            self._release_job_lock(job_key)

    def refresh_satellites(
        self,
        norad_ids: list[int],
        *,
        provider_ids: tuple[str, ...] | None = None,
        trigger_source: str = "manual",
        now: datetime | None = None,
        force: bool = False,
        bypass_cooldown: bool = False,
    ) -> dict[str, Any]:
        now_dt = (now or self.now_fn()).astimezone(timezone.utc)
        clean_ids = sorted({int(i) for i in norad_ids if int(i) > 0})
        if not clean_ids:
            raise ValueError("norad_ids must contain at least one positive integer")

        job_key = f"sat:{','.join(str(i) for i in clean_ids)}"
        job_id, lock_err = self._acquire_job_lock(
            job_key,
            trigger_source=trigger_source,
            bypass_cooldown=bypass_cooldown,
            now_dt=now_dt,
        )
        if job_id is None:
            return {"started": False, "status": "SKIPPED_LOCKED", "reason": lock_err, "job_id": None}

        self.store.record_job_start(
            job_id=job_id,
            job_type="satellite_refresh",
            target=job_key,
            trigger_source=trigger_source,
            started_at=utc_iso(now_dt),
        )

        selected_providers = tuple(provider_ids) if provider_ids is not None else tuple(self.providers.keys())
        candidates_by_norad: dict[int, list[CanonicalOrbitalRecord]] = {}
        all_failures: list[dict[str, Any]] = []
        provider_notes: dict[str, Any] = {}
        valid_total = 0
        invalid_total = 0
        had_errors = False
        any_ok = False

        try:
            self._start_lease_heartbeat(job_key)
            for pid in selected_providers:
                prov = self.providers.get(pid)
                if prov is None or not prov.is_configured():
                    provider_notes[pid] = {"status": "NOT_CONFIGURED"}
                    continue
                allowed, block_reason = self._can_poll_provider(pid, job_key, now_dt=now_dt, force=force)
                if not allowed:
                    provider_notes[pid] = {"status": "SKIPPED", "reason": block_reason}
                    continue
                cache_entry = self._group_http_cache.get(f"{pid}:{job_key}", {})
                res = prov.fetch_satellites(
                    clean_ids,
                    now=now_dt,
                    etag=cache_entry.get("etag"),
                    last_modified=cache_entry.get("last_modified"),
                )
                self._update_provider_row_from_result(pid, res, now_dt=now_dt)
                if res.status in ("ok", "not_modified"):
                    any_ok = True
                    self._group_http_cache[f"{pid}:{job_key}"] = {
                        "last_success_at": res.fetched_at,
                        "etag": res.etag,
                        "last_modified": res.last_modified,
                    }
                else:
                    had_errors = True
                valid_total += len(res.records)
                invalid_total += len(res.validation_errors)
                all_failures.extend(res.validation_errors)
                for canon in res.records:
                    candidates_by_norad.setdefault(canon.norad_cat_id, []).append(canon)
                provider_notes[pid] = {
                    "status": res.status,
                    "valid": len(res.records),
                    "invalid": len(res.validation_errors),
                    "error": res.error,
                    "warnings": res.warnings,
                }

            if all_failures:
                self.store.record_validation_failures(all_failures, job_id=job_id)

            prov_health_map = {
                pid: ps.get("health_state", "HEALTHY")
                for pid, ps in self.store.get_provider_statuses().items()
            }
            reconciled_pairs: list[tuple[CanonicalOrbitalRecord, dict[str, Any] | None]] = []
            for norad_id, candidates in candidates_by_norad.items():
                existing = self.store.get_satellite(norad_id)
                if existing is not None:
                    existing_canon, _ = normalize_and_validate_record(
                        existing,
                        source_provider=str(existing.get("SOURCE_PROVIDER") or "cached"),
                        fetched_at=existing.get("FETCHED_AT") or now_dt,
                        validated_at=existing.get("VALIDATED_AT") or now_dt,
                    )
                    if existing_canon is not None:
                        candidates = list(candidates) + [existing_canon]
                winner, conflict = self.reconciler.reconcile(candidates, provider_health=prov_health_map)
                if winner is not None:
                    reconciled_pairs.append((winner, conflict))

            upsert_stats = self.store.upsert_active_records(reconciled_pairs, now_iso=utc_iso(now_dt))
            if upsert_stats["updated_active"] > 0:
                self._sync_active_to_json(now_dt)

            job_status = (
                "SUCCEEDED" if (valid_total > 0 and not had_errors)
                else "PARTIAL_SUCCESS" if (any_ok and had_errors)
                else "SUCCEEDED_NOT_MODIFIED" if any_ok
                else "FAILED_PRESERVED_LKG"
            )
            self.store.record_job_finish(
                job_id=job_id,
                status=job_status,
                finished_at=utc_iso(now_dt),
                fetched_count=valid_total + invalid_total,
                valid_count=valid_total,
                invalid_count=invalid_total,
                updated_count=upsert_stats["updated_active"],
                preserved_count=len(clean_ids) - upsert_stats["updated_active"],
                error=None if not had_errors else "Provider error or missing record for requested NORAD ID",
                details={"providers": provider_notes, "upsert": upsert_stats},
            )
            sat_res = {
                "started": True,
                "job_id": job_id,
                "status": job_status,
                "norad_ids": clean_ids,
                "valid_count": valid_total,
                "invalid_count": invalid_total,
                "updated_count": upsert_stats["updated_active"],
                "inserted_versions": upsert_stats["inserted_versions"],
                "providers": provider_notes,
                "completed_utc": utc_iso(now_dt),
            }
            if callable(self.on_commit) and upsert_stats["updated_active"] > 0:
                self.on_commit(sat_res)
            return sat_res
        finally:
            self._release_job_lock(job_key)

    def refresh_async(
        self,
        *,
        groups: tuple[str, ...] | None = None,
        norad_ids: list[int] | None = None,
        trigger_source: str = "manual",
        force: bool = False,
    ) -> dict[str, Any]:
        """Trigger a non-blocking refresh in a background thread so API callers never block UI threads."""
        result_box: dict[str, Any] = {}
        ready_ev = threading.Event()

        def _worker() -> None:
            try:
                if norad_ids:
                    res = self.refresh_satellites(norad_ids, trigger_source=trigger_source, force=force)
                else:
                    res = self.refresh_catalogue(groups=groups, trigger_source=trigger_source, force=force)
                result_box.update(res)
            except Exception as exc:
                result_box.update({"started": False, "status": "ERROR", "error": redact_secrets(exc)})
            finally:
                ready_ev.set()

        t = threading.Thread(target=_worker, name="sanjaya-live-refresh", daemon=True)
        t.start()
        ready_ev.wait(timeout=0.05)
        if ready_ev.is_set() and result_box:
            return result_box
        return {"started": True, "status": "ACCEPTED_ASYNC", "trigger_source": trigger_source}

    def _compute_retry_backoff_seconds(self, consecutive_failures: int) -> float:
        cfg = self.scheduler_config
        step = max(0, int(consecutive_failures) - 1)
        base = float(cfg.backoff_base_seconds) * (2 ** step)
        capped = min(float(cfg.backoff_max_seconds), base)
        jitter = capped * float(cfg.backoff_jitter_fraction) * self._rng.random()
        return min(float(cfg.backoff_max_seconds), capped + jitter)

    def _extract_provider_block_signal(self, result_payload: dict[str, Any]) -> tuple[bool, float | None, str | None]:
        """Inspect refresh result & provider rows for 403/429 cooldown signals."""
        prov_notes = result_payload.get("providers") or {}
        ct = prov_notes.get("celestrak") or {}
        for gs in ct.get("groups") or []:
            if gs.get("http_status") == 403:
                return True, self.scheduler_config.effective_forbidden_cooldown_seconds(), "HTTP 403 Forbidden from CelesTrak"
        statuses = self.store.get_provider_statuses()
        now_dt = self.now_fn().astimezone(timezone.utc)
        for pid in ("celestrak", "space-track"):
            row = statuses.get(pid) or {}
            ra = parse_utc_datetime(row.get("retry_after_until"))
            if ra is not None and ra > now_dt:
                rem = max(1.0, (ra - now_dt).total_seconds())
                return True, rem, row.get("last_error") or f"{pid} rate-limited"
            if row.get("last_http_status") == 403:
                return True, self.scheduler_config.effective_forbidden_cooldown_seconds(), row.get("last_error") or "HTTP 403 cooldown"
        return False, None, None

    def _record_refresh_into_scheduler_state(
        self,
        result_payload: dict[str, Any],
        *,
        now_dt: datetime,
        from_scheduler: bool = False,
    ) -> dict[str, Any]:
        cfg = self.scheduler_config
        interval_sec = cfg.effective_refresh_interval_seconds()
        state = self.store.get_scheduler_state()
        now_iso = utc_iso(now_dt)
        status = str(result_payload.get("status") or "UNKNOWN")
        updated_cnt = int(result_payload.get("updated_count") or 0)
        received_cnt = int(result_payload.get("received_count") or result_payload.get("fetched_count") or 0)
        valid_cnt = int(result_payload.get("valid_count") or 0)
        preserved_cnt = int(result_payload.get("preserved_count") or len(self.store.get_active_records()))

        if from_scheduler:
            state["last_scheduled_check"] = now_iso
        state["scheduler_enabled"] = bool(cfg.enabled)
        state["last_refresh_attempt"] = now_iso
        state["last_received_count"] = received_cnt
        state["last_validated_count"] = valid_cnt
        state["last_updated_count"] = updated_cnt
        state["last_preserved_count"] = preserved_cnt

        succeeded_http = status in ("SUCCEEDED", "PARTIAL_SUCCESS", "SUCCEEDED_NOT_MODIFIED")
        if succeeded_http:
            state["last_successful_fetch"] = result_payload.get("completed_utc") or now_iso
            if updated_cnt > 0:
                state["last_successful_element_update"] = result_payload.get("completed_utc") or now_iso
            state["consecutive_failures"] = 0
            state["backoff_until"] = None
            state["cooldown_until"] = None
            state["cooldown_reason"] = None
            state["last_error"] = None if status != "PARTIAL_SUCCESS" else "Partial provider failure (LKG preserved)"
            state["current_job_status"] = status
            state["next_scheduled_check"] = utc_iso(now_dt + timedelta(seconds=interval_sec))
        elif status == "SKIPPED_LOCKED":
            state["current_job_status"] = "SKIPPED_LOCKED"
            state["next_scheduled_check"] = state.get("next_scheduled_check") or utc_iso(
                now_dt + timedelta(seconds=30.0)
            )
        elif status == "SKIPPED_POLICY":
            state["current_job_status"] = "SKIPPED_POLICY"
            next_due = self._compute_next_due_dt(state, now_dt=now_dt) or (now_dt + timedelta(seconds=interval_sec))
            state["next_scheduled_check"] = utc_iso(max(next_due, now_dt + timedelta(seconds=60.0)))
        else:
            fails = int(state.get("consecutive_failures") or 0) + 1
            state["consecutive_failures"] = fails
            blocked, block_sec, block_reason = self._extract_provider_block_signal(result_payload)
            if blocked and block_sec is not None:
                cd_dt = now_dt + timedelta(seconds=block_sec)
                state["cooldown_until"] = utc_iso(cd_dt)
                state["cooldown_reason"] = block_reason
            delay = (
                self._compute_retry_backoff_seconds(fails)
                if fails <= cfg.max_retries
                else float(cfg.backoff_max_seconds)
            )
            bo_dt = now_dt + timedelta(seconds=delay)
            state["backoff_until"] = utc_iso(bo_dt)
            cd_existing = parse_utc_datetime(state.get("cooldown_until"))
            next_dt = max(bo_dt, cd_existing) if cd_existing is not None else bo_dt
            state["next_scheduled_check"] = utc_iso(next_dt)
            state["current_job_status"] = "RETRY_EXHAUSTED_PAUSED" if fails > cfg.max_retries else "DEGRADED_RETRY_BACKOFF"
            state["last_error"] = redact_secrets(
                block_reason or result_payload.get("reason") or "Provider fetch failed (LKG preserved)"
            )

        state["meta"] = {
            **(state.get("meta") or {}),
            "worker_id": self.worker_id,
            "last_job_id": result_payload.get("job_id"),
            "last_trigger_source": "scheduler" if from_scheduler else "manual",
            "refresh_interval_seconds": interval_sec,
        }
        self.store.upsert_scheduler_state(state, now_iso=now_iso)
        return state

    def _compute_next_due_dt(self, state: dict[str, Any], *, now_dt: datetime) -> datetime | None:
        cfg = self.scheduler_config
        interval_sec = cfg.effective_refresh_interval_seconds()
        candidates: list[datetime] = []
        last_fetch = parse_utc_datetime(state.get("last_successful_fetch"))
        if last_fetch is None:
            ct_row = self.store.get_provider_statuses().get("celestrak") or {}
            last_fetch = parse_utc_datetime(ct_row.get("last_success_at"))
        if last_fetch is not None:
            candidates.append(last_fetch + timedelta(seconds=interval_sec))
        else:
            persisted_next = parse_utc_datetime(state.get("next_scheduled_check"))
            if persisted_next is not None:
                candidates.append(persisted_next)

        for key in ("backoff_until", "cooldown_until"):
            dt_val = parse_utc_datetime(state.get(key))
            if dt_val is not None and dt_val > now_dt:
                candidates.append(dt_val)

        prov_statuses = self.store.get_provider_statuses()
        ct_ra = parse_utc_datetime((prov_statuses.get("celestrak") or {}).get("retry_after_until"))
        if ct_ra is not None and ct_ra > now_dt:
            candidates.append(ct_ra)

        if not candidates:
            return None
        return max(candidates)

    def run_scheduler_tick(
        self,
        *,
        now: datetime | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Run one deterministic scheduler decision & refresh cycle (usable by tests and loop)."""
        now_dt = (now or self.now_fn()).astimezone(timezone.utc)
        now_iso = utc_iso(now_dt)
        cfg = self.scheduler_config

        if not cfg.enabled:
            state = self.store.get_scheduler_state()
            state["scheduler_enabled"] = False
            state["current_job_status"] = "DISABLED"
            state["last_scheduled_check"] = now_iso
            self.store.upsert_scheduler_state(state, now_iso=now_iso)
            return {
                "executed": False,
                "status": "DISABLED",
                "reason": "Automated scheduler disabled by configuration",
            }

        acquired, lease_info = self.store.try_acquire_lease(
            "live_scheduler_leader",
            self.worker_id,
            ttl_seconds=cfg.lease_ttl_seconds,
            now=now_dt,
            meta={"worker_id": self.worker_id},
        )
        if not acquired:
            return {
                "executed": False,
                "status": "STANDBY_SECONDARY_WORKER",
                "leader_owner": lease_info.get("owner_id"),
                "lease_expires_at": lease_info.get("expires_at"),
                "reason": f"Scheduler leader lease held by {lease_info.get('owner_id')}",
            }

        state = self.store.get_scheduler_state()
        next_due = self._compute_next_due_dt(state, now_dt=now_dt)

        if not force:
            backoff_dt = parse_utc_datetime(state.get("backoff_until"))
            cooldown_dt = parse_utc_datetime(state.get("cooldown_until"))
            wait_dt = max(
                [dt for dt in (backoff_dt, cooldown_dt) if dt is not None],
                default=None,
            )
            if wait_dt is not None and now_dt < wait_dt:
                state["last_scheduled_check"] = now_iso
                state["scheduler_enabled"] = True
                state["next_scheduled_check"] = utc_iso(max(wait_dt, next_due) if next_due else wait_dt)
                state["current_job_status"] = "COOLDOWN_BACKOFF"
                self.store.upsert_scheduler_state(state, now_iso=now_iso)
                return {
                    "executed": False,
                    "status": "COOLDOWN_BACKOFF",
                    "next_scheduled_check": state["next_scheduled_check"],
                    "reason": state.get("cooldown_reason") or "Respecting backoff/cooldown window",
                }

            if next_due is None and not cfg.startup_refresh_if_due and state.get("last_refresh_attempt") is None:
                defer_dt = now_dt + timedelta(seconds=cfg.effective_refresh_interval_seconds())
                state["last_scheduled_check"] = now_iso
                state["scheduler_enabled"] = True
                state["next_scheduled_check"] = utc_iso(defer_dt)
                state["current_job_status"] = "DEFERRED_STARTUP"
                self.store.upsert_scheduler_state(state, now_iso=now_iso)
                return {
                    "executed": False,
                    "status": "DEFERRED_STARTUP",
                    "next_scheduled_check": state["next_scheduled_check"],
                }

            if next_due is not None and now_dt < next_due:
                state["last_scheduled_check"] = now_iso
                state["scheduler_enabled"] = True
                state["next_scheduled_check"] = utc_iso(next_due)
                if state.get("current_job_status") in ("RUNNING", "DISABLED"):
                    state["current_job_status"] = "IDLE"
                self.store.upsert_scheduler_state(state, now_iso=now_iso)
                return {
                    "executed": False,
                    "status": "NOT_DUE",
                    "next_scheduled_check": utc_iso(next_due),
                }

        state["last_scheduled_check"] = now_iso
        state["last_refresh_attempt"] = now_iso
        state["scheduler_enabled"] = True
        state["current_job_status"] = "RUNNING"
        self.store.upsert_scheduler_state(state, now_iso=now_iso)

        result_payload = self.refresh_catalogue(
            trigger_source="scheduler",
            now=now_dt,
            force=force,
            bypass_cooldown=True,
        )
        updated_state = self._record_refresh_into_scheduler_state(
            result_payload,
            now_dt=now_dt,
            from_scheduler=True,
        )
        return {
            "executed": bool(result_payload.get("started", False)),
            "status": result_payload.get("status"),
            "refresh_result": result_payload,
            "scheduler_state": updated_state,
        }

    def start_scheduler(self) -> bool:
        with self._lock:
            if not self.scheduler_config.enabled:
                state = self.store.get_scheduler_state()
                state["scheduler_enabled"] = False
                state["current_job_status"] = "DISABLED"
                self.store.upsert_scheduler_state(state, now_iso=utc_iso(self.now_fn()))
                return False
            if self._started and self._scheduler_thread and self._scheduler_thread.is_alive():
                return False
            now_dt = self.now_fn().astimezone(timezone.utc)
            acquired, lease_info = self.store.try_acquire_lease(
                "live_scheduler_leader",
                self.worker_id,
                ttl_seconds=self.scheduler_config.lease_ttl_seconds,
                now=now_dt,
                meta={"worker_id": self.worker_id, "mode": "background_thread"},
            )
            if not acquired:
                logger.info(
                    "Secondary worker %s starting scheduler loop in standby; lease held by %s",
                    self.worker_id,
                    lease_info.get("owner_id"),
                )
            self._stop_event.clear()
            self._started = True

            def _loop() -> None:
                startup_delay = max(0.0, float(self.scheduler_config.startup_delay_seconds))
                if startup_delay > 0 and self._stop_event.wait(timeout=startup_delay):
                    return
                while not self._stop_event.is_set():
                    try:
                        self.run_scheduler_tick()
                    except Exception as exc:
                        logger.warning("Background live catalogue poll failed: %s", redact_secrets(exc))
                    wait_sec = max(
                        0.2,
                        min(
                            float(self.poll_interval_seconds),
                            max(1.0, float(self.scheduler_config.lease_ttl_seconds) * 0.5),
                        ),
                    )
                    if self._stop_event.wait(timeout=wait_sec):
                        break

            self._scheduler_thread = threading.Thread(target=_loop, name="sanjaya-live-scheduler", daemon=True)
            self._scheduler_thread.start()
            return True

    def stop_scheduler(self, timeout_seconds: float = 2.0) -> None:
        with self._lock:
            self._stop_event.set()
            thread = self._scheduler_thread
            self._started = False
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout_seconds)
        self.store.release_lease("live_scheduler_leader", self.worker_id)

    def get_scheduler_status(self, *, now: datetime | None = None) -> dict[str, Any]:
        now_dt = (now or self.now_fn()).astimezone(timezone.utc)
        records = self.store.get_active_records()
        prov_statuses = self.store.get_provider_statuses()
        summary = self.freshness_engine.summarize_catalogue(records, now=now_dt, provider_statuses=prov_statuses)
        state = self.store.get_scheduler_state()
        lease = self.store.get_lease("live_scheduler_leader", now=now_dt)

        running = bool(self._started and self._scheduler_thread and self._scheduler_thread.is_alive())
        next_due = state.get("next_scheduled_check")
        if next_due is None and self.scheduler_config.enabled:
            computed = self._compute_next_due_dt(state, now_dt=now_dt)
            if computed is not None:
                next_due = utc_iso(computed)

        cd_until_dt = parse_utc_datetime(state.get("cooldown_until"))
        bo_until_dt = parse_utc_datetime(state.get("backoff_until"))
        active_cd_dt = max(
            [dt for dt in (cd_until_dt, bo_until_dt) if dt is not None and dt > now_dt],
            default=None,
        )
        # Also reflect provider-level retry_after_until if active
        ct_ra = parse_utc_datetime((prov_statuses.get("celestrak") or {}).get("retry_after_until"))
        if ct_ra is not None and ct_ra > now_dt:
            active_cd_dt = max(active_cd_dt, ct_ra) if active_cd_dt else ct_ra

        cooldown_remaining = int(max(0.0, (active_cd_dt - now_dt).total_seconds())) if active_cd_dt else None
        last_fetch = state.get("last_successful_fetch") or summary.get("latest_fetch_at")

        return {
            "server_utc": utc_iso(now_dt),
            "scheduler_enabled": bool(self.scheduler_config.enabled),
            "scheduler_running": running,
            "worker_id": self.worker_id,
            "is_leader": bool(lease and lease.get("active") and lease.get("owner_id") == self.worker_id),
            "leader_lease": lease,
            "refresh_interval_seconds": self.scheduler_config.effective_refresh_interval_seconds(),
            "poll_interval_seconds": self.poll_interval_seconds,
            "celestrak_min_interval_seconds": int(MIN_CELESTRAK_UPDATE_SECONDS),
            "last_scheduled_check": state.get("last_scheduled_check"),
            "last_refresh_attempt": state.get("last_refresh_attempt"),
            "last_successful_fetch": last_fetch,
            "last_successful_element_update": state.get("last_successful_element_update"),
            "next_scheduled_check": next_due,
            "current_job_status": state.get("current_job_status") or ("IDLE" if self.scheduler_config.enabled else "DISABLED"),
            "active_jobs": dict(self._active_jobs),
            "consecutive_failures": int(state.get("consecutive_failures") or 0),
            "current_cooldown": {
                "active": active_cd_dt is not None,
                "until": utc_iso(active_cd_dt) if active_cd_dt else None,
                "reason": state.get("cooldown_reason") or state.get("last_error"),
                "remaining_seconds": cooldown_remaining,
            },
            "last_error": state.get("last_error"),
            "counts": {
                "received": int(state.get("last_received_count") or 0),
                "validated": int(state.get("last_validated_count") or 0),
                "updated": int(state.get("last_updated_count") or 0),
                "preserved": int(state.get("last_preserved_count") or len(records)),
            },
            "newest_orbital_epoch": (summary.get("epoch_range") or {}).get("latest"),
            "oldest_orbital_epoch": (summary.get("epoch_range") or {}).get("earliest"),
            "latest_fetch_at": summary.get("latest_fetch_at"),
            "freshness_distribution": summary.get("counts"),
            "provider_health": list(prov_statuses.values()),
            "notice": (
                "Public orbital catalogue elements are cached & propagated via SGP4. "
                "Successful HTTP checks do not mean orbital epochs changed; freshness is strictly epoch-age based."
            ),
        }

    def get_satellite_freshness(
        self,
        norad_id: int,
        *,
        now: datetime | None = None,
        record: dict[str, Any] | None = None,
        provider_statuses: dict[str, dict[str, Any]] | None = None,
        failed_norads: set[int] | None = None,
    ) -> dict[str, Any]:
        now_dt = (now or utc_now()).astimezone(timezone.utc)
        rec = record if record is not None else self.store.get_satellite(norad_id)
        prov_statuses = provider_statuses if provider_statuses is not None else self.store.get_provider_statuses()
        prov_id = str(rec.get("SOURCE_PROVIDER") or "celestrak") if rec else "celestrak"
        pstat = prov_statuses.get(prov_id)
        if failed_norads is not None:
            has_failure = int(norad_id) in failed_norads
        else:
            has_failure = any(
                f.get("norad_cat_id") == norad_id
                for f in self.store.get_recent_validation_failures(25)
            )
        ev = self.freshness_engine.evaluate_satellite(
            rec,
            now=now_dt,
            source_status=pstat,
            last_validation_failed=bool(has_failure and rec is None),
        )
        return {
            "norad_cat_id": int(norad_id),
            "object_name": rec.get("OBJECT_NAME") if rec else None,
            "object_id": rec.get("OBJECT_ID") if rec else None,
            "source_provider": rec.get("SOURCE_PROVIDER") if rec else None,
            "element_version": rec.get("ELEMENT_VERSION") if rec else None,
            "content_checksum": rec.get("CONTENT_CHECKSUM") if rec else None,
            "covariance_available": False,
            "tle_covariance_fabricated": False,
            **ev,
        }

    def build_downstream_provenance_from_record(
        self,
        norad_id: int,
        record: dict[str, Any] | None,
        *,
        now: datetime | None = None,
        provider_statuses: dict[str, dict[str, Any]] | None = None,
        failed_norads: set[int] | None = None,
        max_freshness_hours: float | None = None,
    ) -> dict[str, Any]:
        """Compute downstream provenance without extra SQLite queries when caller pre-loaded records."""
        info = self.get_satellite_freshness(
            norad_id,
            now=now,
            record=record,
            provider_statuses=provider_statuses,
            failed_norads=failed_norads,
        )
        epoch_age = info.get("epoch_age_hours")
        stale_mode = info.get("freshness_status") in (FRESHNESS_STALE, FRESHNESS_UNKNOWN)
        max_violated = bool(
            max_freshness_hours is not None
            and (epoch_age is None or epoch_age > float(max_freshness_hours))
        )
        if max_violated:
            stale_mode = True
        return {
            "norad_cat_id": int(norad_id),
            "source_provider": info.get("source_provider") or "UNKNOWN",
            "element_version": info.get("element_version"),
            "content_checksum": info.get("content_checksum"),
            "epoch": info.get("epoch"),
            "epoch_age_hours": epoch_age,
            "fetched_at": info.get("fetched_at"),
            "published_at": info.get("published_at"),
            "freshness_status": info.get("freshness_status"),
            "availability_status": info.get("availability_status"),
            "stale_mode": stale_mode,
            "max_freshness_hours": max_freshness_hours,
            "max_freshness_violated": max_violated,
            "covariance_available": False,
            "tle_covariance_fabricated": False,
            "data_origin": "PUBLIC",
        }

    def get_downstream_provenance(
        self,
        norad_id: int,
        *,
        now: datetime | None = None,
        max_freshness_hours: float | None = None,
    ) -> dict[str, Any]:
        """Return explicit version & freshness provenance for propagation, screening, and retasking."""
        return self.build_downstream_provenance_from_record(
            norad_id,
            self.store.get_satellite(norad_id),
            now=now,
            max_freshness_hours=max_freshness_hours,
        )

    def get_status_payload(self, *, now: datetime | None = None) -> dict[str, Any]:
        now_dt = (now or utc_now()).astimezone(timezone.utc)
        records = self.store.get_active_records()
        prov_statuses = self.store.get_provider_statuses()
        summary = self.freshness_engine.summarize_catalogue(records, now=now_dt, provider_statuses=prov_statuses)
        recent_jobs = self.store.get_jobs(limit=10)
        failures = self.store.get_recent_validation_failures(limit=25)
        conflicts = self.store.get_recent_reconciliations(limit=25)
        scheduler_status = self.get_scheduler_status(now=now_dt)
        return {
            "server_utc": utc_iso(now_dt),
            "canonical_store": "sqlite",
            "scheduler_running": scheduler_status["scheduler_running"],
            "scheduler_enabled": scheduler_status["scheduler_enabled"],
            "scheduler": scheduler_status,
            "poll_interval_seconds": self.poll_interval_seconds,
            "active_jobs": dict(self._active_jobs),
            "total_versions_stored": self.store.count_versions(),
            "recent_validation_failure_count": len(failures),
            "recent_conflict_count": len(conflicts),
            "freshness_policy": {
                "active_policy_name": "strict_precision",
                "strict_precision": {
                    "fresh_max_hours": self.freshness_engine.thresholds.fresh_hours,
                    "aging_max_hours": self.freshness_engine.thresholds.aging_hours,
                    "rationale": "Live Data monitor flags orbital elements >12h aging and >24h stale while keeping LKG usable.",
                },
                "catalogue_operational": {
                    "fresh_max_hours": 24.0,
                    "aging_max_hours": 48.0,
                    "rationale": "Multi-group SGP4 catalogue readiness accepts <24h fresh and <48h aging elements.",
                },
                "epoch_basis": "orbital_element_epoch",
                "missing_or_invalid_epoch_status": FRESHNESS_UNKNOWN,
            },
            "summary": summary,
            "providers": list(prov_statuses.values()),
            "recent_jobs": recent_jobs,
            "notice": "Public orbital elements cached & propagated via SGP4 — frequent polling does not imply real-time sensor measurements or orbital covariance.",
        }

    def get_health_payload(self, *, now: datetime | None = None) -> dict[str, Any]:
        now_dt = (now or utc_now()).astimezone(timezone.utc)
        records = self.store.get_active_records()
        prov_statuses = self.store.get_provider_statuses()
        summary = self.freshness_engine.summarize_catalogue(records, now=now_dt, provider_statuses=prov_statuses)
        configured_provs = [p for p in prov_statuses.values() if p.get("configured")]
        all_down = bool(configured_provs) and all(
            p.get("health_state") in ("DEGRADED", "CIRCUIT_OPEN", "AUTH_FAILED")
            for p in configured_provs
        )
        health = "degraded" if (not records or all_down or summary["overall_freshness"] == FRESHNESS_STALE) else "ok"
        return {
            "status": health,
            "server_utc": utc_iso(now_dt),
            "record_count": len(records),
            "overall_freshness": summary["overall_freshness"],
            "counts": summary["counts"],
            "providers_configured": len(configured_provs),
            "providers_healthy": sum(1 for p in configured_provs if p.get("health_state") == "HEALTHY"),
            "all_configured_providers_down": all_down,
        }

    def get_satellites_list(
        self,
        *,
        now: datetime | None = None,
        freshness: str | None = None,
        provider: str | None = None,
        group: str | None = None,
        query: str | None = None,
        sort_by: str = "epoch_age",
        sort_dir: str = "desc",
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        now_dt = (now or utc_now()).astimezone(timezone.utc)
        records = self.store.get_active_records()
        prov_statuses = self.store.get_provider_statuses()
        q_norm = (query or "").strip().lower()
        fresh_filter = (freshness or "").strip().upper()
        prov_filter = (provider or "").strip().lower()
        group_filter = (group or "").strip().lower()

        rows: list[dict[str, Any]] = []
        for rec in records:
            pid = str(rec.get("SOURCE_PROVIDER") or "celestrak")
            groups_list = [str(g) for g in (rec.get("SOURCE_GROUPS") or [])]
            if prov_filter and pid.lower() != prov_filter:
                continue
            if group_filter and not any(g.lower() == group_filter for g in groups_list):
                continue
            name = str(rec.get("OBJECT_NAME") or "")
            norad_id = int(rec["NORAD_CAT_ID"])
            obj_id = str(rec.get("OBJECT_ID") or "")
            if q_norm and q_norm not in name.lower() and q_norm not in str(norad_id) and q_norm not in obj_id.lower():
                continue

            ev = self.freshness_engine.evaluate_satellite(rec, now=now_dt, source_status=prov_statuses.get(pid))
            if fresh_filter and fresh_filter != "ALL" and ev["freshness_status"] != fresh_filter:
                continue

            rows.append({
                "norad_cat_id": norad_id,
                "object_name": name,
                "object_id": obj_id,
                "source_provider": pid,
                "source_groups": groups_list,
                "element_version": rec.get("ELEMENT_VERSION", 1),
                "reconciliation_conflict": bool(rec.get("RECONCILIATION_CONFLICT")),
                **ev,
            })

        reverse = sort_dir.lower() != "asc"
        if sort_by == "norad":
            rows.sort(key=lambda r: r["norad_cat_id"], reverse=reverse)
        elif sort_by == "name":
            rows.sort(key=lambda r: r["object_name"].lower(), reverse=reverse)
        elif sort_by == "fetched_at":
            rows.sort(key=lambda r: (r["fetch_age_hours"] if r["fetch_age_hours"] is not None else -1.0), reverse=reverse)
        else:
            rows.sort(key=lambda r: (r["epoch_age_hours"] if r["epoch_age_hours"] is not None else -1.0), reverse=reverse)

        total = len(rows)
        sliced = rows[offset:offset + limit]
        return {
            "total": total,
            "offset": offset,
            "limit": limit,
            "items": sliced,
        }
