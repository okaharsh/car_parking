"""SANJAYA live backend service: policy-compliant OMM refresh, continuous SGP4
propagation against current UTC, freshness reporting, and static frontend hosting.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import math
import mimetypes
import os
import sys
import threading
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlparse

from sgp4.api import Satrec
from sgp4.omm import initialize

from backend.ingestion.fetch_omm import (
    CATALOGUE_PATH,
    DEFAULT_GROUPS,
    METADATA_PATH,
    MIN_CELESTRAK_UPDATE_SECONDS,
    _parse_iso_utc,
    epoch_range,
    fetch_catalogue,
    load_cached_catalogue,
    save_catalogue,
)
_DEFAULT_FETCH_CATALOGUE = fetch_catalogue
from backend.ingestion.live_benchmark import run_live_ingestion_benchmark
from backend.ingestion.live_infrastructure import (
    CelesTrakProviderAdapter,
    LiveIngestionService,
    SchedulerConfig,
    SpaceTrackProviderAdapter,
    redact_secrets,
)
from backend.ingestion.n2yo import N2YOComparator
from backend.ingestion.spacetrack import SpaceTrackClient
from backend.orbital.propagator import _as_omm_fields, _sgp4_result

if TYPE_CHECKING:
    from backend.retasking import RetaskingWorkflowService


logger = logging.getLogger(__name__)
PROJECT_ROOT = Path(__file__).resolve().parents[1]
EVENTS_PATH = PROJECT_ROOT / "data" / "conjunction_events.json"
mimetypes.add_type("font/woff2", ".woff2")


def _catalogue_fingerprint(records: list[dict[str, Any]]) -> str:
    """Deterministic digest of active catalogue orbital elements for screening sync verification."""
    hasher = hashlib.sha256()
    rows: list[tuple[int, str, str, str, str]] = []
    for rec in records:
        try:
            nid = int(rec.get("NORAD_CAT_ID") or 0)
        except (TypeError, ValueError):
            nid = 0
        rows.append((
            nid,
            str(rec.get("EPOCH") or ""),
            str(rec.get("MEAN_MOTION") or ""),
            str(rec.get("ECCENTRICITY") or ""),
            str(rec.get("INCLINATION") or ""),
        ))
    rows.sort(key=lambda item: item[0])
    for item in rows:
        hasher.update(("|".join(str(x) for x in item) + "\n").encode("utf-8"))
    return hasher.hexdigest()[:16]


def _utc_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_strict_int(raw: Any, field_name: str) -> int:
    """Parse an integer strictly, rejecting booleans, floats, and fractional strings."""
    if isinstance(raw, bool):
        raise ValueError(f"invalid {field_name}: boolean is not a valid integer")
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            raise ValueError(f"invalid {field_name}: empty value")
        try:
            return int(text, 10)
        except ValueError as exc:
            raise ValueError(f"invalid {field_name}: expected integer, got {raw!r}") from exc
    raise ValueError(f"invalid {field_name}: expected integer, got {type(raw).__name__}")


def _parse_strict_pos_int(
    raw: Any,
    field_name: str,
    *,
    min_value: int = 1,
    max_value: int | None = None,
) -> int:
    """Parse a bounded positive integer strictly."""
    val = _parse_strict_int(raw, field_name)
    if val < min_value:
        raise ValueError(f"invalid {field_name}: must be >= {min_value}")
    if max_value is not None and val > max_value:
        raise ValueError(f"invalid {field_name}: must be <= {max_value}")
    return val


def _sanitize_csv_cell(value: Any) -> str:
    """Neutralize spreadsheet formula-injection prefixes on text while preserving numeric values."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (list, dict)):
        text = json.dumps(value, ensure_ascii=False)
    else:
        text = str(value)
    if not text:
        return ""
    stripped = text.lstrip()
    if text[0] in ("=", "+", "-", "@", "\t", "\r") or (stripped and stripped[0] in ("=", "+", "-", "@")):
        return "'" + text
    return text


def _build_retasking_activity_log(
    service: SanjayaService,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Read-only export of the active single-pair retasking workflow activity log."""
    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    state = service.get_retasking_service().get_state()
    scenario = state.get("scenario") or {}
    station = scenario.get("station") or {}
    obs_log = list(state.get("observation_log") or [])
    entries: list[dict[str, Any]] = []
    for item in obs_log:
        entries.append({
            "slot": item.get("slot"),
            "offset_seconds": item.get("offset_seconds"),
            "timestamp_utc": item.get("timestamp_utc"),
            "simulation_label": item.get("simulation_label", state.get("simulation_label", "SIMULATED")),
            "policy": item.get("policy"),
            "target": item.get("target"),
            "norad_id": item.get("norad_id"),
            "measurement_mode": item.get("measurement_mode"),
            "light_time_model": item.get("light_time_model"),
            "elevation_deg": item.get("elevation_deg"),
            "azimuth_deg": item.get("azimuth_deg"),
            "z_meas": item.get("z_meas"),
            "h_pred": item.get("h_pred"),
            "innovation": item.get("innovation"),
            "nis": item.get("nis"),
            "pre_pos_rss_std_km": item.get("pre_pos_rss_std_km"),
            "post_pos_rss_std_km": item.get("post_pos_rss_std_km"),
            "pre_vel_rss_std_km_s": item.get("pre_vel_rss_std_km_s"),
            "post_vel_rss_std_km_s": item.get("post_vel_rss_std_km_s"),
            "posterior_is_psd": item.get("posterior_is_psd"),
        })
    sim_label = state.get("simulation_label", "SIMULATED")
    return {
        "generated_utc": _utc_iso(now),
        "simulation_label": sim_label,
        "provenance": {
            "catalogue_elements": "PUBLIC",
            "orbital_propagation": "PREDICTED",
            "sensor_observations": sim_label,
            "ekf_reassessment": sim_label,
            "notice": (
                "Public OMM orbital elements (PUBLIC) with SGP4/Cowell+J2 PREDICTED trajectories "
                "and SIMULATED Almaty LiDAR/EKF updates; not live sensor tracking."
            ),
        },
        "scope": "single_pair",
        "collision_probability_valid": False,
        "autonomous_collision_avoidance": False,
        "scenario": {
            "norad_a": scenario.get("norad_a"),
            "norad_b": scenario.get("norad_b"),
            "name_a": scenario.get("name_a"),
            "name_b": scenario.get("name_b"),
            "station_name": station.get("name"),
        },
        "active_policy": state.get("active_policy"),
        "detector_status": state.get("causal_anomaly_detector"),
        "progress": state.get("progress"),
        "entry_count": len(entries),
        "entries": entries,
    }


def _activity_log_to_csv(payload: dict[str, Any]) -> str:
    """Serialize the retasking activity log dict into formula-safe CSV text."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    headers = [
        "slot",
        "offset_seconds",
        "timestamp_utc",
        "simulation_label",
        "catalogue_provenance",
        "propagation_provenance",
        "observation_provenance",
        "scope",
        "active_policy",
        "policy",
        "norad_a",
        "name_a",
        "norad_b",
        "name_b",
        "station_name",
        "target",
        "norad_id",
        "measurement_mode",
        "light_time_model",
        "elevation_deg",
        "azimuth_deg",
        "nis",
        "pre_pos_rss_std_km",
        "post_pos_rss_std_km",
        "pre_vel_rss_std_km_s",
        "post_vel_rss_std_km_s",
        "posterior_is_psd",
        "z_meas",
        "h_pred",
        "innovation",
    ]
    writer.writerow(headers)
    scenario = payload.get("scenario") or {}
    provenance = payload.get("provenance") or {}
    cat_prov = provenance.get("catalogue_elements", "PUBLIC")
    prop_prov = provenance.get("orbital_propagation", "PREDICTED")
    for entry in payload.get("entries") or []:
        row = [
            entry.get("slot"),
            entry.get("offset_seconds"),
            entry.get("timestamp_utc"),
            entry.get("simulation_label"),
            cat_prov,
            prop_prov,
            entry.get("simulation_label", payload.get("simulation_label", "SIMULATED")),
            payload.get("scope"),
            payload.get("active_policy"),
            entry.get("policy"),
            scenario.get("norad_a"),
            scenario.get("name_a"),
            scenario.get("norad_b"),
            scenario.get("name_b"),
            scenario.get("station_name"),
            entry.get("target"),
            entry.get("norad_id"),
            entry.get("measurement_mode"),
            entry.get("light_time_model"),
            entry.get("elevation_deg"),
            entry.get("azimuth_deg"),
            entry.get("nis"),
            entry.get("pre_pos_rss_std_km"),
            entry.get("post_pos_rss_std_km"),
            entry.get("pre_vel_rss_std_km_s"),
            entry.get("post_vel_rss_std_km_s"),
            entry.get("posterior_is_psd"),
            entry.get("z_meas"),
            entry.get("h_pred"),
            entry.get("innovation"),
        ]
        writer.writerow([_sanitize_csv_cell(v) for v in row])
    return buf.getvalue()


def _parse_strict_bool_query(raw: str, field_name: str) -> bool:
    """Parse a strict 'true' or 'false' query string value."""
    normalized = raw.strip().lower()
    if normalized == "true":
        return True
    if normalized == "false":
        return False
    raise ValueError(f"invalid {field_name}: expected 'true' or 'false', got {raw!r}")


def _event_norad_ids(event: dict[str, Any]) -> tuple[int | None, int | None]:
    """Safely extract integer NORAD IDs for object_a and object_b from an event."""
    ids: list[int | None] = []
    for key in ("object_a", "object_b"):
        obj = event.get(key)
        raw_id = obj.get("norad_cat_id") if isinstance(obj, dict) else None
        try:
            ids.append(int(raw_id) if raw_id is not None else None)
        except (TypeError, ValueError):
            ids.append(None)
    return ids[0], ids[1]


def _classify_freshness_age(age_hours: float | None) -> str:
    if age_hours is None:
        return "UNKNOWN"
    if age_hours < 24.0:
        return "FRESH"
    if age_hours < 48.0:
        return "AGING"
    return "STALE"


def _annotate_conjunction_event(
    event: dict[str, Any],
    reference_utc: datetime,
) -> dict[str, Any]:
    """Return a non-mutating view copy with strict UTC temporal status and live OMM element freshness."""
    ref = reference_utc.astimezone(timezone.utc)
    copy_ev = dict(event)
    tca_dt = _parse_iso_utc(event.get("tca_utc"))
    is_upcoming = bool(tca_dt is not None and tca_dt > ref)
    temporal_status = "UPCOMING" if is_upcoming else "HISTORICAL"

    obj_a = event.get("object_a") if isinstance(event.get("object_a"), dict) else {}
    obj_b = event.get("object_b") if isinstance(event.get("object_b"), dict) else {}
    live_labels: list[str] = []
    for obj in (obj_a, obj_b):
        ep_dt = _parse_iso_utc(obj.get("epoch"))
        if ep_dt is not None:
            age_h = max(0.0, (ref - ep_dt).total_seconds()) / 3600.0
            live_labels.append(_classify_freshness_age(age_h))
        else:
            raw_lbl = str(obj.get("data_freshness") or "").strip().upper()
            if raw_lbl in ("FRESH", "AGING", "STALE"):
                live_labels.append(raw_lbl)

    if "STALE" in live_labels:
        pair_freshness = "STALE"
    elif "AGING" in live_labels:
        pair_freshness = "AGING"
    elif "FRESH" in live_labels:
        pair_freshness = "FRESH"
    else:
        pair_freshness = "UNKNOWN"

    elements_stale = pair_freshness == "STALE"
    alert_confidence = (
        "REDUCED_STALE_ELEMENTS"
        if elements_stale
        else "AGING_ELEMENTS"
        if pair_freshness == "AGING"
        else "NOMINAL"
    )
    confidence_note = (
        "Underlying OMM orbital elements are STALE (>= 48h old); recent screening execution does not imply fresh orbital elements."
        if elements_stale
        else None
    )

    copy_ev["temporal_status"] = temporal_status
    copy_ev["is_upcoming"] = is_upcoming
    copy_ev["is_historical"] = not is_upcoming
    copy_ev["screening_reference_utc"] = _utc_iso(ref)
    copy_ev["seconds_to_tca"] = round((tca_dt - ref).total_seconds(), 3) if tca_dt is not None else None
    copy_ev["pair_elements_freshness"] = pair_freshness
    copy_ev["elements_stale"] = elements_stale
    copy_ev["alert_confidence"] = alert_confidence
    if confidence_note is not None:
        copy_ev["confidence_note"] = confidence_note
    return copy_ev


def _filter_conjunction_events(
    events: list[dict[str, Any]],
    params: dict[str, list[str]],
    *,
    now_utc: datetime | None = None,
) -> list[dict[str, Any]]:
    """Filter conjunction events by validated risk_band, retasking_only, norad_id, and temporal params."""
    band_filter: str | None = None
    if "risk_band" in params:
        band_filter = params["risk_band"][0].strip()
        if not band_filter:
            raise ValueError("invalid risk_band: empty value")

    retask_filter: bool | None = None
    if "retasking_only" in params:
        retask_filter = _parse_strict_bool_query(params["retasking_only"][0], "retasking_only")

    norad_filter: int | None = None
    if "norad_id" in params:
        norad_filter = _parse_strict_pos_int(params["norad_id"][0], "norad_id", min_value=1)

    temporal_filter: str | None = None
    if "temporal" in params:
        temporal_filter = params["temporal"][0].strip().lower()
        if temporal_filter not in ("upcoming", "historical", "all"):
            raise ValueError("invalid temporal: expected 'upcoming', 'historical', or 'all'")

    ref_utc = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    filtered: list[dict[str, Any]] = []
    for event in events:
        if band_filter is not None:
            event_band = str(event.get("risk_band") or "").strip()
            if event_band.lower() != band_filter.lower():
                continue
        if retask_filter is not None:
            if bool(event.get("retasking_supported")) is not retask_filter:
                continue
        if norad_filter is not None:
            if norad_filter not in _event_norad_ids(event):
                continue
        if temporal_filter in ("upcoming", "historical"):
            tca_dt = _parse_iso_utc(event.get("tca_utc"))
            is_up = bool(tca_dt is not None and tca_dt > ref_utc)
            if temporal_filter == "upcoming" and not is_up:
                continue
            if temporal_filter == "historical" and is_up:
                continue
        filtered.append(event)
    return filtered


def _build_conjunctions_payload(
    service: SanjayaService,
    params: dict[str, list[str]],
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Build filtered, bounded read-only response for GET /api/conjunctions."""
    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    snapshot = service.get_events_snapshot()
    screening_status = service.compute_conjunction_screening_status(now)
    filtered = _filter_conjunction_events(snapshot["events"], params, now_utc=now)
    annotated = [_annotate_conjunction_event(ev, now) for ev in filtered]

    upcoming_events = [ev for ev in annotated if ev["is_upcoming"]]
    historical_events = [ev for ev in annotated if not ev["is_upcoming"]]
    explicit_temporal = params["temporal"][0].strip().lower() if "temporal" in params else None

    if explicit_temporal in ("upcoming", "historical", "all"):
        selected = annotated
        effective_temporal = explicit_temporal
        showing_historical_fallback = bool(explicit_temporal != "upcoming" and len(historical_events) > 0 and len(upcoming_events) == 0)
    elif upcoming_events:
        # Mixed/active window: upcoming alerts must strictly satisfy tca_utc > current reference UTC.
        selected = upcoming_events
        effective_temporal = "upcoming"
        showing_historical_fallback = False
    else:
        # Retrospective-only snapshot: preserve for inspection/audit clearly tagged as HISTORICAL.
        selected = annotated
        effective_temporal = "historical_only"
        showing_historical_fallback = bool(annotated)

    limit: int | None = None
    if "limit" in params:
        limit = _parse_strict_pos_int(params["limit"][0], "limit", min_value=1, max_value=500)

    returned = selected[:limit] if limit is not None else selected
    ev_meta = snapshot["metadata"] if isinstance(snapshot["metadata"], dict) else {}
    return {
        "generated_utc": _utc_iso(now),
        "current_utc": _utc_iso(now),
        "screening_reference_utc": _utc_iso(now),
        "screening_timestamp": ev_meta.get("generation_timestamp"),
        "historical": bool(screening_status.get("historical_window") or (len(selected) > 0 and not upcoming_events)),
        "showing_historical_fallback": showing_historical_fallback,
        "temporal_filter": effective_temporal,
        "temporal_validity_rule": "Upcoming conjunction alerts require tca_utc strictly later than current reference UTC.",
        "upcoming_event_count": len(upcoming_events),
        "historical_event_count": len(historical_events),
        "historical_events_excluded_count": max(0, len(annotated) - len(selected)),
        "stale_against_catalogue": not bool(screening_status.get("catalogue_matches_screening")),
        "conjunction_screening": screening_status,
        "provenance": {
            "catalogue_elements": "PUBLIC",
            "conjunction_screening": "PREDICTED",
        },
        "collision_probability_valid": False,
        "autonomous_collision_avoidance": False,
        "metadata": snapshot["metadata"],
        "total_events": len(selected),
        "returned_events": len(returned),
        "events": returned,
    }


def _conjunctions_to_csv(events: list[dict[str, Any]]) -> str:
    """Serialize conjunction events into formula-safe CSV text."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    headers = [
        "tca_utc",
        "tca_at_window_edge",
        "miss_distance_km",
        "relative_velocity_km_s",
        "range_rate_at_tca_km_s",
        "risk_band",
        "encounter_type",
        "retasking_supported",
        "catalogue_provenance",
        "screening_provenance",
        "collision_probability",
        "object_a_name",
        "object_a_norad_cat_id",
        "object_a_object_id",
        "object_a_epoch",
        "object_a_data_freshness",
        "object_b_name",
        "object_b_norad_cat_id",
        "object_b_object_id",
        "object_b_epoch",
        "object_b_data_freshness",
        "screening_method",
    ]
    writer.writerow(headers)
    for event in events:
        obj_a = event.get("object_a") if isinstance(event.get("object_a"), dict) else {}
        obj_b = event.get("object_b") if isinstance(event.get("object_b"), dict) else {}
        row = [
            event.get("tca_utc"),
            event.get("tca_at_window_edge"),
            event.get("miss_distance_km"),
            event.get("relative_velocity_km_s"),
            event.get("range_rate_at_tca_km_s"),
            event.get("risk_band"),
            event.get("encounter_type"),
            event.get("retasking_supported"),
            "PUBLIC",
            "PREDICTED",
            event.get("collision_probability") or "unavailable: OMM data provides no covariance",
            obj_a.get("object_name"),
            obj_a.get("norad_cat_id"),
            obj_a.get("object_id"),
            obj_a.get("epoch"),
            obj_a.get("data_freshness"),
            obj_b.get("object_name"),
            obj_b.get("norad_cat_id"),
            obj_b.get("object_id"),
            obj_b.get("epoch"),
            obj_b.get("data_freshness"),
            event.get("screening_method"),
        ]
        writer.writerow([_sanitize_csv_cell(v) for v in row])
    return buf.getvalue()


class SanjayaService:
    """Thread-safe stateful orchestrator for OMM caching, SGP4 propagation, and freshness."""

    def __init__(
        self,
        catalogue_path: Path = CATALOGUE_PATH,
        metadata_path: Path = METADATA_PATH,
        events_path: Path = EVENTS_PATH,
        spacetrack_client: SpaceTrackClient | None = None,
        n2yo_client: N2YOComparator | None = None,
        min_refresh_seconds: int = MIN_CELESTRAK_UPDATE_SECONDS,
        default_groups: tuple[str, ...] = DEFAULT_GROUPS,
        celestrak_session: Any | None = None,
        live_db_path: Path | None = None,
        live_providers: dict[str, Any] | None = None,
        enable_scheduler: bool = False,
    ) -> None:
        self.catalogue_path = catalogue_path
        self.metadata_path = metadata_path
        self.events_path = events_path
        self.spacetrack = spacetrack_client or SpaceTrackClient()
        self.n2yo = n2yo_client or N2YOComparator()
        self.min_refresh_seconds = int(min_refresh_seconds)
        self.default_groups = tuple(default_groups)
        self.celestrak_session = celestrak_session

        self._lock = threading.RLock()
        self._screening_lock = threading.Lock()
        self._commit_local = threading.local()
        self.catalogue: list[dict[str, Any]] = []
        self.metadata: dict[str, Any] = {}
        self.events_data: dict[str, Any] = {"metadata": {}, "events": []}
        self._satrec_cache: dict[int, Satrec] = {}
        self._catalogue_generation: int = 0
        self._catalogue_signature: str | None = None
        self._last_screening_outcome: dict[str, Any] = {
            "status": None,
            "last_attempt_utc": None,
            "last_error": None,
            "failed_generation": None,
        }

        self.last_successful_propagation_utc: str | None = None
        self.last_successful_propagation_count: int = 0
        self.last_refresh_outcome: dict[str, Any] | None = None
        self._cached_positions_payload: dict[str, Any] | None = None
        self._cached_positions_time: datetime | None = None
        self._retasking_service: RetaskingWorkflowService | None = None

        resolved_db_path = (
            Path(live_db_path)
            if live_db_path is not None
            else (Path(self.catalogue_path).parent / "sanjaya_live_catalogue.db")
        )
        providers_map = live_providers
        if providers_map is None:
            providers_map = {
                "celestrak": CelesTrakProviderAdapter(
                    session=celestrak_session,
                    min_interval_seconds=self.min_refresh_seconds,
                ),
                "space-track": SpaceTrackProviderAdapter(client=self.spacetrack),
            }
        self.live_ingestion = LiveIngestionService(
            db_path=resolved_db_path,
            catalogue_path=self.catalogue_path,
            metadata_path=self.metadata_path,
            providers=providers_map,
            groups=self.default_groups,
            sync_json=True,
            on_commit=self._handle_live_catalogue_commit,
        )
        self._reload_from_canonical_store(reload_events=True)
        if enable_scheduler:
            self.live_ingestion.start_scheduler()

    def stop(self) -> None:
        """Gracefully stop background live-ingestion scheduler."""
        self.live_ingestion.stop_scheduler()

    def _reload_from_canonical_store(
        self,
        *,
        last_attempt_utc: str | None = None,
        reload_events: bool = False,
    ) -> None:
        """Reload active catalogue records from the canonical SQLite store (JSON fallback only if DB is empty)."""
        with self._lock:
            disk_records, disk_meta = load_cached_catalogue(self.catalogue_path, self.metadata_path)
            db_records = self.live_ingestion.store.get_active_records()
            if db_records:
                self.catalogue = db_records
                earliest, latest = epoch_range(db_records)
                fetch_times = [str(r.get("FETCHED_AT")) for r in db_records if r.get("FETCHED_AT")]
                prov_statuses = self.live_ingestion.store.get_provider_statuses()
                prov_successes = [
                    str(ps.get("last_success_at"))
                    for ps in prov_statuses.values()
                    if ps.get("last_success_at")
                ]
                latest_fetch = (
                    max(fetch_times + prov_successes)
                    if (fetch_times or prov_successes)
                    else (disk_meta or {}).get("timestamp")
                )
                merged_meta = dict(disk_meta or {})
                merged_meta["canonical_store"] = "sqlite"
                merged_meta["timestamp"] = latest_fetch
                if last_attempt_utc:
                    merged_meta["last_refresh_attempt_utc"] = last_attempt_utc
                else:
                    merged_meta.setdefault("last_refresh_attempt_utc", latest_fetch)
                merged_meta["record_count"] = len(db_records)
                merged_meta["data_epoch_range"] = {"earliest": earliest, "latest": latest}
                self.metadata = merged_meta
            else:
                self.catalogue = disk_records
                self.metadata = disk_meta or {}

            new_sig = _catalogue_fingerprint(self.catalogue)
            if self._catalogue_signature != new_sig or self._catalogue_generation == 0:
                self._catalogue_generation += 1
                self._catalogue_signature = new_sig

            should_read_events = reload_events or (
                not self.events_data.get("metadata") and not self.events_data.get("events")
            )
            if should_read_events and self.events_path.exists():
                try:
                    loaded_events = json.loads(self.events_path.read_text(encoding="utf-8"))
                    if isinstance(loaded_events, dict):
                        self.events_data = loaded_events
                except Exception as exc:
                    logger.warning("Failed to read conjunction events %s: %s", self.events_path, exc)
            self._rebuild_satrec_cache()

    def _handle_live_catalogue_commit(self, commit_info: dict[str, Any]) -> None:
        """Synchronize in-memory catalogue and re-run conjunction screening after SQLite commits."""
        self._reload_from_canonical_store(last_attempt_utc=commit_info.get("completed_utc"))
        if getattr(self._commit_local, "suppress_screening", False):
            return
        with self._lock:
            target_gen = self._catalogue_generation
        now_dt = _parse_iso_utc(commit_info.get("completed_utc")) or datetime.now(timezone.utc)
        screen_res = self.run_conjunction_screening(now_utc=now_dt, expected_generation=target_gen)
        commit_info["conjunction_screening"] = screen_res

    def compute_conjunction_screening_status(self, now_utc: datetime | None = None) -> dict[str, Any]:
        """Compute explicit provenance, generation-match, temporal validity, element freshness, and failure status."""
        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        with self._lock:
            ev_meta = dict(self.events_data.get("metadata") or {})
            ev_list = list(self.events_data.get("events") or [])
            ev_count = len(ev_list)
            cat_len = len(self.catalogue)
            cat_gen = self._catalogue_generation
            cat_sig = self._catalogue_signature
            latest_epoch_iso = (self.metadata.get("data_epoch_range") or {}).get("latest")
            last_outcome = dict(self._last_screening_outcome)

        gen_ts = ev_meta.get("generation_timestamp")
        screened_sig = ev_meta.get("catalogue_signature")
        if not gen_ts:
            catalogue_matches = False
        elif screened_sig is not None:
            catalogue_matches = bool(screened_sig == cat_sig)
        else:
            screened_count = ev_meta.get("objects_screened")
            ev_newest_dt = _parse_iso_utc(ev_meta.get("newest_input_epoch"))
            cat_newest_dt = _parse_iso_utc(latest_epoch_iso)
            count_matches = (screened_count == cat_len)
            epoch_matches = (
                ev_newest_dt is None
                or cat_newest_dt is None
                or abs((cat_newest_dt - ev_newest_dt).total_seconds()) <= 1.0
            )
            catalogue_matches = bool(count_matches and epoch_matches)

        upcoming_count = 0
        elapsed_count = 0
        stale_pair_count = 0
        for ev in ev_list:
            ann = _annotate_conjunction_event(ev, now)
            if ann["is_upcoming"]:
                upcoming_count += 1
            else:
                elapsed_count += 1
            if ann["elements_stale"]:
                stale_pair_count += 1

        window_start_dt = _parse_iso_utc(ev_meta.get("window_start_utc"))
        window_end_dt = _parse_iso_utc(ev_meta.get("window_end_utc"))
        historical_window = bool(
            (window_end_dt is not None and window_end_dt < now)
            or (ev_count > 0 and upcoming_count == 0 and window_end_dt is None)
        )
        partial_elapsed_window = bool(
            not historical_window
            and window_start_dt is not None
            and window_start_dt < now
            and elapsed_count > 0
        )

        cat_newest_dt = _parse_iso_utc(latest_epoch_iso)
        element_age_hours = (
            max(0.0, (now - cat_newest_dt).total_seconds()) / 3600.0
            if cat_newest_dt is not None
            else None
        )
        elements_freshness = _classify_freshness_age(element_age_hours)
        elements_stale = bool(
            (element_age_hours is not None and element_age_hours >= 48.0)
            or (ev_count > 0 and upcoming_count > 0 and stale_pair_count == upcoming_count)
        )
        confidence_warnings: list[str] = []
        if elements_stale:
            confidence_warnings.append(
                "Underlying orbital elements are STALE (>= 48h old); recent screening execution does not imply fresh orbit data."
            )
        elif stale_pair_count > 0:
            confidence_warnings.append(
                f"{stale_pair_count} conjunction pair(s) rely on STALE OMM orbital elements (>= 48h old)."
            )
        if partial_elapsed_window:
            confidence_warnings.append(
                f"{elapsed_count} historical event(s) with TCA <= current UTC have elapsed since window start."
            )

        failed_for_current = (
            last_outcome.get("status") == "FAILED"
            and last_outcome.get("failed_generation") == cat_gen
        )
        if failed_for_current:
            status = "FAILED"
        elif not gen_ts:
            status = "NOT_RUN"
        elif not catalogue_matches:
            status = "STALE_CATALOGUE_MISMATCH"
        elif historical_window:
            status = "HISTORICAL_WINDOW"
        else:
            status = "CURRENT"

        return {
            "status": status,
            "current_utc": _utc_iso(now),
            "screening_reference_utc": ev_meta.get("window_start_utc") or gen_ts,
            "last_successful_utc": gen_ts,
            "last_attempt_utc": last_outcome.get("last_attempt_utc") or gen_ts,
            "last_error": last_outcome.get("last_error") if failed_for_current else None,
            "catalogue_generation": cat_gen,
            "screened_catalogue_generation": ev_meta.get("catalogue_generation"),
            "catalogue_signature": cat_sig,
            "screened_catalogue_signature": screened_sig,
            "catalogue_matches_screening": catalogue_matches,
            "historical_window": historical_window,
            "partial_elapsed_window": partial_elapsed_window,
            "upcoming_event_count": upcoming_count,
            "elapsed_event_count": elapsed_count,
            "stale_pair_count": stale_pair_count,
            "elements_freshness": elements_freshness,
            "elements_stale": elements_stale,
            "confidence_warning": " ".join(confidence_warnings) if confidence_warnings else None,
            "window_start_utc": ev_meta.get("window_start_utc"),
            "window_end_utc": ev_meta.get("window_end_utc"),
            "objects_screened": ev_meta.get("objects_screened"),
            "event_count": ev_meta.get("event_count", ev_count),
        }

    def _screening_needs_sync(self, now_utc: datetime | None = None) -> bool:
        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        status = self.compute_conjunction_screening_status(now)
        if not bool(status.get("catalogue_matches_screening")):
            return True
        if bool(status.get("historical_window")) or int(status.get("elapsed_event_count") or 0) > 0:
            return True
        win_start = _parse_iso_utc(status.get("window_start_utc"))
        if win_start is not None and (now - win_start).total_seconds() >= 900.0:
            return True
        return False

    def run_conjunction_screening(
        self,
        *,
        now_utc: datetime | None = None,
        expected_generation: int | None = None,
    ) -> dict[str, Any]:
        """Run full-catalogue conjunction screening on a coherent snapshot with generation fencing."""
        import backend.screening.conjunction as conj_mod

        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        attempt_iso = _utc_iso(now)
        with self._screening_lock:
            with self._lock:
                cat_snapshot = list(self.catalogue)
                meta_snapshot = dict(self.metadata)
                gen = self._catalogue_generation
                sig = self._catalogue_signature

            if expected_generation is not None and gen != expected_generation:
                return {
                    "executed": False,
                    "updated": False,
                    "superseded": True,
                    "status": "SUPERSEDED",
                    "catalogue_generation": gen,
                }

            try:
                screened = conj_mod.screen_full_catalogue(cat_snapshot, start_utc=now)
                ev_meta = screened.setdefault("metadata", {})
                ev_meta["catalogue_generation"] = gen
                ev_meta["catalogue_signature"] = sig
                ev_meta["catalogue_retrieval_utc"] = meta_snapshot.get("timestamp")
                ev_meta["canonical_store"] = meta_snapshot.get("canonical_store") or "sqlite"
                ev_meta.setdefault(
                    "provenance",
                    {"catalogue_elements": "PUBLIC", "conjunction_screening": "PREDICTED"},
                )
            except Exception as exc:
                err_msg = redact_secrets(exc)
                logger.warning("Post-refresh conjunction screening failed (preserved prior events): %s", err_msg)
                with self._lock:
                    self._last_screening_outcome = {
                        "status": "FAILED",
                        "last_attempt_utc": attempt_iso,
                        "last_error": err_msg,
                        "failed_generation": gen,
                    }
                return {
                    "executed": True,
                    "updated": False,
                    "superseded": False,
                    "status": "FAILED",
                    "error": err_msg,
                    "catalogue_generation": gen,
                }

            with self._lock:
                if self._catalogue_generation != gen:
                    logger.info(
                        "Discarding superseded conjunction screening for catalogue gen %s (current gen %s)",
                        gen,
                        self._catalogue_generation,
                    )
                    return {
                        "executed": True,
                        "updated": False,
                        "superseded": True,
                        "status": "SUPERSEDED",
                        "catalogue_generation": self._catalogue_generation,
                    }
                conj_mod.save_output(screened, self.events_path)
                self.events_data = screened
                self._last_screening_outcome = {
                    "status": "CURRENT",
                    "last_attempt_utc": attempt_iso,
                    "last_error": None,
                    "failed_generation": None,
                }
                return {
                    "executed": True,
                    "updated": True,
                    "superseded": False,
                    "status": "CURRENT",
                    "generation_timestamp": ev_meta.get("generation_timestamp"),
                    "catalogue_generation": gen,
                    "objects_screened": ev_meta.get("objects_screened"),
                    "event_count": ev_meta.get("event_count"),
                }

    def reload_from_disk(self) -> None:
        self._reload_from_canonical_store()

    def _rebuild_satrec_cache(self) -> None:
        cache: dict[int, Satrec] = {}
        for record in self.catalogue:
            try:
                norad_id = int(record["NORAD_CAT_ID"])
                satrec = Satrec()
                initialize(satrec, _as_omm_fields(record))
                cache[norad_id] = satrec
            except Exception as exc:
                logger.warning("Failed to initialize Satrec for %s: %s", record.get("NORAD_CAT_ID"), exc)
        self._satrec_cache = cache
        self._cached_positions_payload = None
        self._cached_positions_time = None
        self._retasking_service = None

    def propagate_current_positions(self, now_utc: datetime | None = None) -> dict[str, Any]:
        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        with self._lock:
            if (
                self._cached_positions_payload is not None
                and self._cached_positions_time is not None
                and abs((now - self._cached_positions_time).total_seconds()) < 1.0
            ):
                return self._cached_positions_payload

            now_iso = _utc_iso(now)
            results: list[dict[str, Any]] = []
            failed_count = 0

            prov_statuses = self.live_ingestion.store.get_provider_statuses()
            failed_norads = {
                int(f["norad_cat_id"])
                for f in self.live_ingestion.store.get_recent_validation_failures(25)
                if f.get("norad_cat_id") is not None
            }

            for record in self.catalogue:
                norad_id = int(record["NORAD_CAT_ID"])
                satrec = self._satrec_cache.get(norad_id)
                if satrec is None:
                    failed_count += 1
                    continue
                state, error_code = _sgp4_result(satrec, now)
                if error_code != 0:
                    failed_count += 1
                    continue
                results.append({
                    "object_name": str(record["OBJECT_NAME"]),
                    "norad_cat_id": norad_id,
                    "object_id": str(record["OBJECT_ID"]),
                    "provenance": self.live_ingestion.build_downstream_provenance_from_record(
                        norad_id,
                        record,
                        now=now,
                        provider_statuses=prov_statuses,
                        failed_norads=failed_norads,
                    ),
                    "propagations": {
                        "epoch": {"timestamp": record["EPOCH"]},
                        "current_utc": {
                            "timestamp": now_iso,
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
                        },
                    },
                })

            if results:
                self.last_successful_propagation_utc = now_iso
            self.last_successful_propagation_count = len(results)
            payload = {
                "metadata": {
                    "generation_timestamp": now_iso,
                    "catalogue_count": len(self.catalogue),
                    "successful_count": len(results),
                    "failed_count": failed_count,
                    "coordinate_frame": "TEME",
                    "position_units": "kilometres",
                    "velocity_units": "kilometres per second",
                    "prediction_notice": "SGP4 predicted positions from OMM elements — not live sensor observations",
                },
                "results": results,
            }
            self._cached_positions_payload = payload
            self._cached_positions_time = now
            return payload

    def compute_object_freshness_counts(self, now_utc: datetime | None = None) -> dict[str, int]:
        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        counts = {"fresh": 0, "aging": 0, "stale": 0, "unknown": 0}
        for record in self.catalogue:
            epoch_dt = _parse_iso_utc(record.get("EPOCH"))
            if epoch_dt is None:
                counts["unknown"] += 1
                continue
            age_hours = max(0.0, (now - epoch_dt).total_seconds() / 3600.0)
            if age_hours < 24.0:
                counts["fresh"] += 1
            elif age_hours < 48.0:
                counts["aging"] += 1
            else:
                counts["stale"] += 1
        return counts

    def compute_freshness(self, now_utc: datetime | None = None) -> dict[str, Any]:
        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        retrieval_iso = self.metadata.get("timestamp")
        retrieval_dt = _parse_iso_utc(retrieval_iso)
        retrieval_age_hours = (
            max(0.0, (now - retrieval_dt).total_seconds() / 3600.0)
            if retrieval_dt is not None
            else None
        )

        epoch_range_info = self.metadata.get("data_epoch_range") or {}
        latest_epoch_iso = epoch_range_info.get("latest")
        earliest_epoch_iso = epoch_range_info.get("earliest")
        latest_epoch_dt = _parse_iso_utc(latest_epoch_iso)
        element_age_hours = (
            max(0.0, (now - latest_epoch_dt).total_seconds() / 3600.0)
            if latest_epoch_dt is not None
            else None
        )

        propagation_dt = _parse_iso_utc(self.last_successful_propagation_utc)
        has_current_propagation = (
            propagation_dt is not None
            and self.last_successful_propagation_count > 0
            and abs((now - propagation_dt).total_seconds()) <= 120.0
        )

        group_statuses = self.metadata.get("group_statuses") or []
        relevant_groups = [s for s in group_statuses if not s.get("forbidden_403")]
        attempted_relevant = [s for s in relevant_groups if not s.get("skipped")]
        cached_valid_relevant = [
            s for s in relevant_groups
            if s.get("skipped") and int(s.get("valid", 0)) > 0
        ]
        all_attempted_failed = bool(attempted_relevant) and all(
            int(s.get("valid", 0)) == 0 for s in attempted_relevant
        )
        all_relevant_failed = bool(relevant_groups) and all(
            int(s.get("valid", 0)) == 0 for s in relevant_groups
        )
        provider_unavailable = (
            not self.catalogue
            or all_relevant_failed
            or (all_attempted_failed and not cached_valid_relevant)
        )

        if provider_unavailable:
            state = "SOURCE UNAVAILABLE"
        elif not has_current_propagation:
            state = "LAST KNOWN DATA"
        elif element_age_hours is not None and element_age_hours >= 48.0:
            state = "STALE ELEMENTS"
        elif (
            retrieval_age_hours is None
            or (retrieval_age_hours * 3600.0) >= (self.min_refresh_seconds * 0.9)
        ):
            state = "DATA REFRESH DUE"
        else:
            state = "LIVE PROPAGATION"

        next_allowed_iso = None
        if retrieval_dt is not None:
            next_dt = datetime.fromtimestamp(
                retrieval_dt.timestamp() + self.min_refresh_seconds,
                tz=timezone.utc,
            )
            next_allowed_iso = _utc_iso(next_dt)

        live_status = self.live_ingestion.get_status_payload(now=now)
        strict_summary = live_status.get("summary") or {}
        screening_status = self.compute_conjunction_screening_status(now)
        return {
            "freshness_state": state,
            "canonical_store": "sqlite",
            "catalogue_generation": self._catalogue_generation,
            "prediction_notice": "SGP4 predicted positions from OMM elements — not live sensor observations",
            "last_provider_retrieval_utc": retrieval_iso,
            "retrieval_age_hours": round(retrieval_age_hours, 3) if retrieval_age_hours is not None else None,
            "last_refresh_attempt_utc": self.metadata.get("last_refresh_attempt_utc") or retrieval_iso,
            "next_celestrak_refresh_allowed_utc": next_allowed_iso,
            "orbital_element_epoch": {
                "earliest": earliest_epoch_iso,
                "latest": latest_epoch_iso,
                "latest_age_hours": round(element_age_hours, 3) if element_age_hours is not None else None,
            },
            "last_successful_propagation_utc": self.last_successful_propagation_utc,
            "last_conjunction_screening_utc": screening_status["last_successful_utc"],
            "conjunction_screening": screening_status,
            "record_count": len(self.catalogue),
            "object_freshness_counts": self.compute_object_freshness_counts(now),
            "strict_precision_counts": strict_summary.get("counts"),
            "freshness_policy": live_status.get("freshness_policy"),
            "sources": {
                "celestrak": {
                    "min_update_interval_seconds": self.min_refresh_seconds,
                    "groups": group_statuses,
                },
                "space_track": self.spacetrack.status_summary(),
                "n2yo": self.n2yo.status_summary(),
            },
        }

    def refresh_catalogue(
        self,
        groups: tuple[str, ...] | None = None,
        session: Any | None = None,
        now_utc: datetime | None = None,
        run_screening: bool = True,
        force: bool = False,
        trigger_source: str = "manual",
    ) -> dict[str, Any]:
        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        target_groups = tuple(groups) if groups is not None else self.default_groups

        if fetch_catalogue is not _DEFAULT_FETCH_CATALOGUE:
            with self._lock:
                cached_copy = list(self.catalogue)
                prev_meta = dict(self.metadata) if self.metadata else None
            records, new_meta = fetch_catalogue(
                groups=target_groups,
                session=session,
                fmt="csv",
                cached_records=cached_copy,
                previous_metadata=prev_meta,
                min_interval_seconds=self.min_refresh_seconds,
                enforce_policy=True,
                now_utc=now,
            )
            elements_updated = bool(new_meta.get("refreshed_from_network")) and bool(records)
            with self._lock:
                if records:
                    self.catalogue = records
                    self.metadata = new_meta
                    if elements_updated:
                        save_catalogue(records, new_meta, self.catalogue_path, self.metadata_path)
                        self._rebuild_satrec_cache()
                if elements_updated and run_screening:
                    from backend.screening.conjunction import save_output, screen_full_catalogue

                    screened = screen_full_catalogue(self.catalogue, start_utc=now)
                    self.events_data = screened
                    save_output(screened, self.events_path)
            positions = self.propagate_current_positions(now)
            freshness = self.compute_freshness(now)
            return {
                "refreshed": elements_updated,
                "elements_updated": elements_updated,
                "http_fetch_succeeded": True,
                "status": "SUCCEEDED" if elements_updated else "SUCCEEDED_NOT_MODIFIED",
                "reason": "Updated orbital elements via fetch_catalogue",
                "positions": positions,
                "freshness": freshness,
                "metadata": new_meta,
            }

        ct_adapter = self.live_ingestion.providers.get("celestrak")
        prev_sess = getattr(ct_adapter, "session", None)
        prev_enforce = self.live_ingestion.enforce_provider_intervals
        prev_cd = self.live_ingestion.manual_cooldown_seconds
        prev_suppress = getattr(self._commit_local, "suppress_screening", False)
        self._commit_local.suppress_screening = not run_screening
        try:
            if session is not None and ct_adapter is not None and hasattr(ct_adapter, "session"):
                ct_adapter.session = session
            live_res = self.live_ingestion.refresh_catalogue(
                groups=target_groups,
                trigger_source=trigger_source,
                now=now,
                force=force,
                bypass_cooldown=True,
            )
        finally:
            self._commit_local.suppress_screening = prev_suppress
            if session is not None and ct_adapter is not None and hasattr(ct_adapter, "session"):
                ct_adapter.session = prev_sess
            self.live_ingestion.enforce_provider_intervals = prev_enforce
            self.live_ingestion.manual_cooldown_seconds = prev_cd

        elements_updated = int(live_res.get("updated_count", 0)) > 0
        http_succeeded = live_res.get("status") in ("SUCCEEDED", "PARTIAL_SUCCESS", "SUCCEEDED_NOT_MODIFIED")
        refreshed = bool(elements_updated)
        screening_out: dict[str, Any] = live_res.get("conjunction_screening") or {}

        if elements_updated:
            if not screening_out and run_screening:
                screening_out = self.run_conjunction_screening(now_utc=now)
        else:
            with self._lock:
                self.metadata["last_refresh_attempt_utc"] = _utc_iso(now)
            if (
                run_screening
                and live_res.get("status") not in ("FAILED_PRESERVED_LKG", "SKIPPED_LOCKED", "ERROR")
                and self._screening_needs_sync(now)
            ):
                screening_out = self.run_conjunction_screening(now_utc=now)

        positions = self.propagate_current_positions(now)
        freshness = self.compute_freshness(now)

        next_eligible_utc: str | None = None
        remaining_policy_s: int | None = None
        if live_res.get("status") == "SKIPPED_POLICY":
            try:
                sched_meta = self.live_ingestion.get_scheduler_status(now=now) or {}
                raw_next = sched_meta.get("next_scheduled_check") or sched_meta.get("next_eligible_refresh_utc")
                next_dt = _parse_iso_utc(raw_next)
                if next_dt is None:
                    last_fetch_dt = _parse_iso_utc(sched_meta.get("last_successful_fetch"))
                    if last_fetch_dt is not None:
                        next_dt = last_fetch_dt + timedelta(seconds=float(self.min_refresh_seconds))
                if next_dt is not None:
                    next_eligible_utc = _utc_iso(next_dt)
                    remaining_policy_s = max(0, int((next_dt - now).total_seconds()))
            except Exception:
                next_eligible_utc = None
                remaining_policy_s = None

        prov_notes = live_res.get("providers") or {}
        ct_groups = (prov_notes.get("celestrak") or {}).get("groups") or []
        skipped_reasons = [
            f"{g.get('group')}: {g.get('reason')}"
            for g in ct_groups
            if g.get("status") == "SKIPPED" and g.get("reason")
        ]
        if live_res.get("status") == "SKIPPED_POLICY":
            if next_eligible_utc:
                reason = f"Upstream refresh rate-limited by 2-hour CelesTrak policy (next eligible {next_eligible_utc})"
            elif skipped_reasons:
                reason = "; ".join(skipped_reasons)
            else:
                reason = "Upstream refresh rate-limited by 2-hour CelesTrak policy (LKG preserved)"
        else:
            reason = live_res.get("reason") or (
                "Updated orbital elements from live provider"
                if elements_updated
                else (
                    "; ".join(skipped_reasons)
                    if skipped_reasons
                    else (
                        "HTTP fetch succeeded but no orbital elements changed (LKG preserved)"
                        if http_succeeded
                        else "Provider refresh failed (preserved last-known-good records)"
                    )
                )
            )
        return {
            "refreshed": refreshed,
            "elements_updated": elements_updated,
            "http_fetch_succeeded": http_succeeded,
            "screening_executed": bool(screening_out.get("executed")),
            "conjunction_screening": screening_out or freshness.get("conjunction_screening"),
            "job_id": live_res.get("job_id"),
            "status": live_res.get("status"),
            "next_eligible_refresh_utc": next_eligible_utc,
            "remaining_policy_seconds": remaining_policy_s,
            "received_count": live_res.get("fetched_count", 0),
            "fetched_count": live_res.get("fetched_count", 0),
            "valid_count": live_res.get("valid_count", 0),
            "invalid_count": live_res.get("invalid_count", 0),
            "updated_count": live_res.get("updated_count", 0),
            "preserved_count": live_res.get("preserved_count", len(self.catalogue)),
            "latest_fetch_at": freshness.get("last_provider_retrieval_utc"),
            "newest_epoch": (freshness.get("orbital_element_epoch") or {}).get("latest"),
            "reason": reason,
            "freshness": freshness,
            "metadata": dict(self.metadata),
            "propagated_count": positions["metadata"]["successful_count"] if positions else len(self.catalogue),
        }

    def get_state_payload(self, now_utc: datetime | None = None) -> dict[str, Any]:
        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        positions = self.propagate_current_positions(now)
        freshness = self.compute_freshness(now)
        with self._lock:
            catalogue_copy = list(self.catalogue)
            raw_meta = dict(self.events_data.get("metadata") or {})
            raw_events = list(self.events_data.get("events") or [])
        annotated_events = [_annotate_conjunction_event(ev, now) for ev in raw_events]
        upcoming_count = sum(1 for ev in annotated_events if ev["is_upcoming"])
        historical_count = len(annotated_events) - upcoming_count
        raw_meta["current_utc"] = _utc_iso(now)
        raw_meta["upcoming_event_count"] = upcoming_count
        raw_meta["historical_event_count"] = historical_count
        return {
            "server_utc": _utc_iso(now),
            "freshness": freshness,
            "catalogue": catalogue_copy,
            "positions": positions,
            "events": {
                "metadata": raw_meta,
                "events": annotated_events,
            },
        }

    def get_events_snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "metadata": dict(self.events_data.get("metadata") or {}),
                "events": list(self.events_data.get("events") or []),
            }

    def get_health_payload(self, now_utc: datetime | None = None) -> dict[str, Any]:
        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        with self._lock:
            freshness = self.compute_freshness(now)
            catalogue_count = len(self.catalogue)
            propagated_count = self.last_successful_propagation_count
            conjunction_count = len(self.events_data.get("events") or [])
        freshness_state = freshness["freshness_state"]
        sched = self.live_ingestion.get_scheduler_status(now=now)
        status = (
            "degraded"
            if freshness_state == "SOURCE UNAVAILABLE" or catalogue_count == 0
            else "ok"
        )
        return {
            "status": status,
            "server_utc": _utc_iso(now),
            "freshness_state": freshness_state,
            "catalogue_count": catalogue_count,
            "propagated_count": propagated_count,
            "conjunction_count": conjunction_count,
            "scheduler_enabled": sched["scheduler_enabled"],
            "scheduler_running": sched["scheduler_running"],
            "scheduler": sched,
            "scope": "single_pair",
            "collision_probability_valid": False,
            "autonomous_collision_avoidance": False,
            "provenance": {
                "catalogue_elements": "PUBLIC",
                "orbital_propagation": "PREDICTED",
                "sensor_observations": "SIMULATED",
            },
        }

    def get_object_payload(self, norad_id: int, now_utc: datetime | None = None) -> dict[str, Any] | None:
        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        with self._lock:
            matched_record: dict[str, Any] | None = None
            for record in self.catalogue:
                try:
                    if int(record["NORAD_CAT_ID"]) == norad_id:
                        matched_record = dict(record)
                        break
                except (KeyError, TypeError, ValueError):
                    continue
            if matched_record is None:
                return None
            positions = self.propagate_current_positions(now)

        propagated_state: dict[str, Any] | None = None
        for entry in positions.get("results") or []:
            if entry.get("norad_cat_id") == norad_id:
                current_utc = (entry.get("propagations") or {}).get("current_utc")
                if current_utc is not None:
                    propagated_state = {
                        "timestamp": current_utc["timestamp"],
                        "coordinate_frame": "TEME",
                        "teme_position_km": current_utc["teme_position_km"],
                        "teme_velocity_km_s": current_utc["teme_velocity_km_s"],
                    }
                break

        return {
            "norad_cat_id": norad_id,
            "provenance": {
                "orbital_elements": "PUBLIC",
                "trajectory": "PREDICTED",
            },
            "element_provenance": self.live_ingestion.get_downstream_provenance(norad_id, now=now),
            "record": matched_record,
            "orbital_element_epoch": matched_record.get("EPOCH"),
            "propagated_state": propagated_state,
        }

    def get_retasking_service(self) -> "RetaskingWorkflowService":
        with self._lock:
            if self._retasking_service is None:
                from backend.retasking import RetaskingWorkflowService

                self._retasking_service = RetaskingWorkflowService(
                    catalogue=list(self.catalogue),
                    element_provenance_resolver=lambda nid: self.live_ingestion.get_downstream_provenance(nid),
                )
            return self._retasking_service


def make_handler(service: SanjayaService, project_root: Path = PROJECT_ROOT):
    root_resolved = project_root.resolve()
    allowed_roots = (
        (root_resolved / "frontend").resolve(),
        (root_resolved / "data").resolve(),
    )

    class SanjayaHTTPHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            logger.info("%s - %s", self.address_string(), format % args)

        def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_csv(self, csv_text: str, filename: str, status: int = HTTPStatus.OK) -> None:
            body = csv_text.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_json_body(self) -> dict[str, Any]:
            raw_len = self.headers.get("Content-Length")
            if raw_len is None or raw_len.strip() == "":
                return {}
            try:
                content_len = int(raw_len)
            except ValueError as exc:
                raise ValueError("Invalid Content-Length header") from exc
            if content_len < 0 or content_len > 1024 * 1024:
                raise ValueError("Request body size out of bounds")
            if content_len == 0:
                return {}
            raw = self.rfile.read(content_len)
            if not raw:
                return {}
            try:
                decoded = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError(f"Invalid JSON body: {exc}") from exc
            if not isinstance(decoded, dict):
                raise ValueError("JSON request body must be an object")
            return decoded

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path

            if path == "/" or path == "":
                self.send_response(HTTPStatus.FOUND)
                self.send_header("Location", "/frontend/")
                self.end_headers()
                return

            if path == "/api/state":
                self._send_json(service.get_state_payload())
                return

            if path == "/api/positions":
                now = datetime.now(timezone.utc)
                positions = service.propagate_current_positions(now)
                freshness = service.compute_freshness(now)
                self._send_json({
                    "server_utc": _utc_iso(now),
                    "freshness": freshness,
                    "positions": positions,
                })
                return

            if path == "/api/status":
                now = datetime.now(timezone.utc)
                self._send_json({
                    "server_utc": _utc_iso(now),
                    "freshness": service.compute_freshness(now),
                })
                return

            if path == "/api/health":
                self._send_json(service.get_health_payload())
                return

            if path == "/api/catalogue/status":
                self._send_json(service.live_ingestion.get_status_payload())
                return

            if path == "/api/catalogue/health":
                self._send_json(service.live_ingestion.get_health_payload())
                return

            if path == "/api/catalogue/freshness":
                payload = service.live_ingestion.get_status_payload()
                self._send_json({
                    "server_utc": payload["server_utc"],
                    "summary": payload["summary"],
                    "providers": payload["providers"],
                    "notice": payload["notice"],
                })
                return

            if path.startswith("/api/catalogue/freshness/"):
                raw_id = path[len("/api/catalogue/freshness/"):].strip("/")
                try:
                    norad_id = _parse_strict_pos_int(raw_id, "norad_id", min_value=1)
                    params = parse_qs(parsed.query, keep_blank_values=True)
                    max_fh = None
                    if "max_freshness_hours" in params:
                        raw_max = params["max_freshness_hours"][0]
                        max_fh = float(raw_max)
                        if max_fh <= 0 or not math.isfinite(max_fh):
                            raise ValueError("max_freshness_hours must be positive finite number")
                except ValueError as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                    return
                self._send_json(
                    service.live_ingestion.get_downstream_provenance(
                        norad_id,
                        max_freshness_hours=max_fh,
                    )
                )
                return

            if path == "/api/catalogue/satellites":
                params = parse_qs(parsed.query, keep_blank_values=True)
                try:
                    freshness_f = params.get("freshness", [""])[0] or None
                    provider_f = params.get("provider", [""])[0] or None
                    group_f = params.get("group", [""])[0] or None
                    query_f = params.get("q", params.get("query", [""]))[0] or None
                    sort_by = params.get("sort_by", ["epoch_age"])[0]
                    if sort_by not in ("epoch_age", "fetched_at", "norad", "name"):
                        raise ValueError(f"Unsupported sort_by: {sort_by!r}")
                    sort_dir = params.get("sort_dir", ["desc"])[0]
                    if sort_dir not in ("asc", "desc"):
                        raise ValueError(f"Unsupported sort_dir: {sort_dir!r}")
                    limit = _parse_strict_pos_int(params.get("limit", ["100"])[0], "limit", min_value=1, max_value=500)
                    offset = _parse_strict_int(params.get("offset", ["0"])[0], "offset")
                    if offset < 0:
                        raise ValueError("offset must be >= 0")
                    self._send_json(
                        service.live_ingestion.get_satellites_list(
                            freshness=freshness_f,
                            provider=provider_f,
                            group=group_f,
                            query=query_f,
                            sort_by=sort_by,
                            sort_dir=sort_dir,
                            limit=limit,
                            offset=offset,
                        )
                    )
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path.startswith("/api/catalogue/satellites/"):
                tail = path[len("/api/catalogue/satellites/"):].strip("/")
                parts = tail.split("/") if tail else []
                try:
                    if len(parts) == 1:
                        norad_id = _parse_strict_pos_int(parts[0], "norad_id", min_value=1)
                        sat = service.live_ingestion.store.get_satellite(norad_id)
                        if sat is None:
                            self._send_json({"error": f"Satellite {norad_id} not found in live store"}, HTTPStatus.NOT_FOUND)
                            return
                        fresh_info = service.live_ingestion.get_satellite_freshness(norad_id)
                        history = service.live_ingestion.store.get_satellite_history(norad_id, limit=25)
                        self._send_json({
                            "norad_cat_id": norad_id,
                            "freshness": fresh_info,
                            "record": sat,
                            "history": history,
                            "provenance": service.live_ingestion.get_downstream_provenance(norad_id),
                        })
                        return
                    if len(parts) == 2 and parts[1] == "history":
                        norad_id = _parse_strict_pos_int(parts[0], "norad_id", min_value=1)
                        history = service.live_ingestion.store.get_satellite_history(norad_id, limit=50)
                        self._send_json({
                            "norad_cat_id": norad_id,
                            "count": len(history),
                            "history": history,
                        })
                        return
                    raise ValueError(f"Unsupported satellite route: {path!r}")
                except ValueError as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/catalogue/providers":
                statuses = list(service.live_ingestion.store.get_provider_statuses().values())
                self._send_json({"providers": statuses})
                return

            if path.startswith("/api/catalogue/providers/"):
                pid = path[len("/api/catalogue/providers/"):].strip("/")
                statuses = service.live_ingestion.store.get_provider_statuses()
                if pid not in statuses:
                    self._send_json({"error": f"Unknown provider: {pid!r}"}, HTTPStatus.NOT_FOUND)
                    return
                self._send_json({"provider": statuses[pid]})
                return

            if path == "/api/catalogue/jobs":
                params = parse_qs(parsed.query, keep_blank_values=True)
                try:
                    limit = _parse_strict_pos_int(params.get("limit", ["30"])[0], "limit", min_value=1, max_value=200)
                except ValueError as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                    return
                self._send_json({
                    "active_jobs": dict(service.live_ingestion._active_jobs),
                    "jobs": service.live_ingestion.store.get_jobs(limit=limit),
                })
                return

            if path == "/api/catalogue/diagnostics":
                self._send_json({
                    "status": service.live_ingestion.get_status_payload(),
                    "validation_failures": service.live_ingestion.store.get_recent_validation_failures(limit=50),
                    "reconciliations": service.live_ingestion.store.get_recent_reconciliations(limit=50),
                })
                return

            if path == "/api/catalogue/scheduler":
                self._send_json(service.live_ingestion.get_scheduler_status())
                return

            if path == "/api/catalogue/benchmark":
                self._send_json(run_live_ingestion_benchmark())
                return

            if path.startswith("/api/objects/"):
                raw_id = path[len("/api/objects/"):]
                try:
                    norad_id = _parse_strict_pos_int(raw_id, "norad_id", min_value=1)
                except ValueError as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                    return
                payload = service.get_object_payload(norad_id)
                if payload is None:
                    self._send_json({"error": f"Object {norad_id} not found in catalogue"}, HTTPStatus.NOT_FOUND)
                    return
                self._send_json(payload)
                return

            if path == "/api/conjunctions":
                params = parse_qs(parsed.query, keep_blank_values=True)
                try:
                    self._send_json(_build_conjunctions_payload(service, params))
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/conjunctions/export":
                params = parse_qs(parsed.query, keep_blank_values=True)
                fmt = (params["format"][0] if "format" in params else "json").strip().lower()
                if fmt not in ("json", "csv"):
                    self._send_json(
                        {"error": f"Invalid format {fmt!r}: expected 'json' or 'csv'"},
                        HTTPStatus.BAD_REQUEST,
                    )
                    return
                try:
                    now = datetime.now(timezone.utc)
                    snapshot = service.get_events_snapshot()
                    filtered = _filter_conjunction_events(snapshot["events"], params)
                    if fmt == "csv":
                        self._send_csv(
                            _conjunctions_to_csv(filtered),
                            "sanjaya_conjunction_events.csv",
                        )
                    else:
                        self._send_json({
                            "generated_utc": _utc_iso(now),
                            "provenance": {
                                "catalogue_elements": "PUBLIC",
                                "conjunction_screening": "PREDICTED",
                            },
                            "collision_probability_valid": False,
                            "autonomous_collision_avoidance": False,
                            "entries_count": len(filtered),
                            "events": filtered,
                        })
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/compare/n2yo":
                params = parse_qs(parsed.query, keep_blank_values=True)
                norad_raw = (params.get("norad_id") or [""])[0]
                try:
                    norad_id = _parse_strict_pos_int(norad_raw, "norad_id", min_value=1)
                except ValueError as exc:
                    self._send_json({"available": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
                    return
                self._send_json(service.n2yo.fetch_position(norad_id))
                return

            if path == "/api/retasking/state":
                try:
                    self._send_json(service.get_retasking_service().get_state())
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/retasking/policies":
                try:
                    self._send_json(service.get_retasking_service().get_policies())
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/retasking/recommend":
                try:
                    self._send_json(service.get_retasking_service().recommend_next_observation())
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/retasking/conjunction":
                try:
                    self._send_json(service.get_retasking_service().get_conjunction_results())
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/retasking/compare":
                params = parse_qs(parsed.query, keep_blank_values=True)
                try:
                    raw_trials = params["n_trials"][0] if "n_trials" in params else "1"
                    n_trials = _parse_strict_pos_int(
                        raw_trials,
                        "n_trials",
                        min_value=1,
                        max_value=50,
                    )
                    seed_val = _parse_strict_int(params["seed"][0], "seed") if "seed" in params else None
                    self._send_json(service.get_retasking_service().get_policy_comparison(n_trials=n_trials, seed=seed_val))
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/retasking/sensors":
                params = parse_qs(parsed.query, keep_blank_values=True)
                try:
                    target_object = params["target_object"][0] if "target_object" in params else "object_b"
                    optical_station_mode = (
                        params["optical_station_mode"][0] if "optical_station_mode" in params else "terminator"
                    )
                    self._send_json(
                        service.get_retasking_service().get_sensor_suite_status(
                            target_object=target_object,
                            optical_station_mode=optical_station_mode,
                        )
                    )
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/retasking/fusion":
                try:
                    self._send_json(service.get_retasking_service().run_multisensor_fusion())
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/retasking/status":
                try:
                    self._send_json(service.get_retasking_service().get_planner_status())
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/retasking/config":
                try:
                    self._send_json(service.get_retasking_service().get_planner_config())
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/retasking/opportunities":
                try:
                    self._send_json(service.get_retasking_service().get_planner_opportunities())
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/retasking/priorities":
                try:
                    self._send_json(service.get_retasking_service().get_planner_priorities())
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/retasking/schedule":
                try:
                    self._send_json(service.get_retasking_service().get_planner_schedule())
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/retasking/diagnostics":
                try:
                    self._send_json(service.get_retasking_service().get_planner_diagnostics())
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/tracking/tracks":
                try:
                    self._send_json(service.get_retasking_service().get_tracking_tracks())
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path.startswith("/api/tracking/tracks/"):
                track_id = path[len("/api/tracking/tracks/"):].strip("/")
                if not track_id:
                    self._send_json({"error": "Missing track_id"}, HTTPStatus.BAD_REQUEST)
                    return
                try:
                    detail = service.get_retasking_service().get_tracking_track_detail(track_id)
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                    return
                if detail is None:
                    self._send_json({"error": f"Unknown track_id: {track_id}"}, HTTPStatus.NOT_FOUND)
                    return
                self._send_json(detail)
                return

            if path == "/api/tracking/observations":
                try:
                    self._send_json(service.get_retasking_service().get_tracking_observations())
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/tracking/associations":
                try:
                    self._send_json(service.get_retasking_service().get_tracking_associations())
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/tracking/metrics":
                try:
                    self._send_json(service.get_retasking_service().get_tracking_metrics())
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/ukf/config":
                try:
                    self._send_json(service.get_retasking_service().get_ukf_config())
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/ukf/compare":
                try:
                    self._send_json(service.get_retasking_service().get_ukf_diagnostics())
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/ukf/diagnostics":
                try:
                    self._send_json(service.get_retasking_service().get_ukf_diagnostics())
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/anomalies":
                try:
                    self._send_json(service.get_retasking_service().get_anomalies_overview())
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/anomalies/config":
                try:
                    self._send_json(service.get_retasking_service().get_anomaly_config())
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/anomalies/benchmark":
                try:
                    self._send_json(service.get_retasking_service().get_anomaly_benchmark())
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/ml-correction/status":
                try:
                    self._send_json(service.get_retasking_service().get_ml_correction_status())
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/ml-correction/evaluate":
                try:
                    self._send_json(service.get_retasking_service().evaluate_ml_corrector())
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path.startswith("/api/anomalies/"):
                track_id = path[len("/api/anomalies/"):].strip("/")
                if not track_id or "/" in track_id:
                    self._send_json({"error": f"Invalid anomaly track_id: {track_id!r}"}, HTTPStatus.BAD_REQUEST)
                    return
                try:
                    detail = service.get_retasking_service().get_track_anomalies(track_id)
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                    return
                if detail is None:
                    self._send_json({"error": f"Unknown anomaly track_id: {track_id}"}, HTTPStatus.NOT_FOUND)
                    return
                self._send_json(detail)
                return

            if path == "/api/retasking/activity-log":
                params = parse_qs(parsed.query, keep_blank_values=True)
                fmt = (params["format"][0] if "format" in params else "json").strip().lower()
                if fmt not in ("json", "csv"):
                    self._send_json(
                        {"error": f"Invalid format {fmt!r}: expected 'json' or 'csv'"},
                        HTTPStatus.BAD_REQUEST,
                    )
                    return
                try:
                    payload = _build_retasking_activity_log(service)
                    if fmt == "csv":
                        self._send_csv(
                            _activity_log_to_csv(payload),
                            "sanjaya_retasking_activity_log.csv",
                        )
                    else:
                        self._send_json(payload)
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            # Static file serving strictly scoped to frontend/ and data/
            rel = path.lstrip("/")
            if rel.endswith("/") or rel == "frontend":
                rel = rel.rstrip("/") + "/index.html"
            candidate = (root_resolved / rel).resolve()
            if not any(candidate == base or base in candidate.parents for base in allowed_roots):
                self.send_error(HTTPStatus.FORBIDDEN, "Access denied")
                return
            if not candidate.is_file():
                self.send_error(HTTPStatus.NOT_FOUND, "Not found")
                return

            mime, _ = mimetypes.guess_type(str(candidate))
            data = candidate.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mime or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            if path == "/api/catalogue/refresh":
                try:
                    body = self._read_json_body()
                    unknown = set(body.keys()) - {"groups", "norad_ids", "force", "async"}
                    if unknown:
                        raise ValueError(f"Unsupported catalogue refresh parameters: {sorted(unknown)}")
                    raw_groups = body.get("groups")
                    groups_tup = None
                    if raw_groups is not None:
                        if not isinstance(raw_groups, list) or not all(isinstance(g, str) and g.strip() for g in raw_groups):
                            raise ValueError("groups must be a list of non-empty strings")
                        groups_tup = tuple(g.strip() for g in raw_groups)
                    raw_ids = body.get("norad_ids")
                    ids_list = None
                    if raw_ids is not None:
                        if not isinstance(raw_ids, list) or not raw_ids:
                            raise ValueError("norad_ids must be a non-empty list of positive integers")
                        ids_list = [_parse_strict_pos_int(x, "norad_ids[]", min_value=1) for x in raw_ids]
                    force_flag = bool(body.get("force", False))
                    if "force" in body and not isinstance(body["force"], bool):
                        raise ValueError("force must be a boolean")
                    async_flag = bool(body.get("async", False))
                    if "async" in body and not isinstance(body["async"], bool):
                        raise ValueError("async must be a boolean")

                    if async_flag:
                        res = service.live_ingestion.refresh_async(
                            groups=groups_tup,
                            norad_ids=ids_list,
                            trigger_source="manual",
                            force=force_flag,
                        )
                        self._send_json(res, HTTPStatus.ACCEPTED if res.get("status") == "ACCEPTED_ASYNC" else HTTPStatus.OK)
                        return

                    if ids_list is not None:
                        res = service.live_ingestion.refresh_satellites(
                            ids_list,
                            trigger_source="manual",
                            force=force_flag,
                        )
                    else:
                        res = service.live_ingestion.refresh_catalogue(
                            groups=groups_tup,
                            trigger_source="manual",
                            force=force_flag,
                        )
                    if res.get("status") == "SKIPPED_LOCKED" and "cooldown" in str(res.get("reason", "")).lower():
                        self._send_json(res, HTTPStatus.TOO_MANY_REQUESTS)
                        return
                    if res.get("status") == "SKIPPED_LOCKED":
                        self._send_json(res, HTTPStatus.CONFLICT)
                        return
                    if (
                        res.get("updated_count", 0) == 0
                        and res.get("status") not in ("FAILED_PRESERVED_LKG", "ERROR")
                        and service._screening_needs_sync()
                    ):
                        res["conjunction_screening"] = service.run_conjunction_screening()
                    self._send_json(res)
                except (ValueError, KeyError, TypeError) as exc:
                    self._send_json({"error": redact_secrets(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path.startswith("/api/catalogue/refresh/"):
                raw_id = path[len("/api/catalogue/refresh/"):].strip("/")
                try:
                    norad_id = _parse_strict_pos_int(raw_id, "norad_id", min_value=1)
                    body = self._read_json_body()
                    unknown = set(body.keys()) - {"force"}
                    if unknown:
                        raise ValueError(f"Unsupported parameters: {sorted(unknown)}")
                    force_flag = bool(body.get("force", False))
                    if "force" in body and not isinstance(body["force"], bool):
                        raise ValueError("force must be a boolean")
                    res = service.live_ingestion.refresh_satellites(
                        [norad_id],
                        trigger_source="manual",
                        force=force_flag,
                    )
                    if res.get("status") == "SKIPPED_LOCKED" and "cooldown" in str(res.get("reason", "")).lower():
                        self._send_json(res, HTTPStatus.TOO_MANY_REQUESTS)
                        return
                    if (
                        res.get("updated_count", 0) == 0
                        and res.get("status") not in ("FAILED_PRESERVED_LKG", "ERROR")
                        and service._screening_needs_sync()
                    ):
                        res["conjunction_screening"] = service.run_conjunction_screening()
                    self._send_json(res)
                except (ValueError, KeyError, TypeError) as exc:
                    self._send_json({"error": redact_secrets(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/catalogue/refresh-group":
                try:
                    body = self._read_json_body()
                    unknown = set(body.keys()) - {"group", "force"}
                    if unknown:
                        raise ValueError(f"Unsupported parameters: {sorted(unknown)}")
                    grp = body.get("group")
                    if not isinstance(grp, str) or not grp.strip() or any(ch.isspace() for ch in grp):
                        raise ValueError("group must be a single non-empty group token")
                    force_flag = bool(body.get("force", False))
                    if "force" in body and not isinstance(body["force"], bool):
                        raise ValueError("force must be a boolean")
                    res = service.live_ingestion.refresh_catalogue(
                        groups=(grp.strip(),),
                        trigger_source="manual",
                        force=force_flag,
                    )
                    if res.get("status") == "SKIPPED_LOCKED" and "cooldown" in str(res.get("reason", "")).lower():
                        self._send_json(res, HTTPStatus.TOO_MANY_REQUESTS)
                        return
                    if (
                        res.get("updated_count", 0) == 0
                        and res.get("status") not in ("FAILED_PRESERVED_LKG", "ERROR")
                        and service._screening_needs_sync()
                    ):
                        res["conjunction_screening"] = service.run_conjunction_screening()
                    self._send_json(res)
                except (ValueError, KeyError, TypeError) as exc:
                    self._send_json({"error": redact_secrets(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/catalogue/benchmark":
                try:
                    _ = self._read_json_body()
                    self._send_json(run_live_ingestion_benchmark())
                except (ValueError, KeyError, TypeError) as exc:
                    self._send_json({"error": redact_secrets(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/refresh":
                try:
                    body = self._read_json_body()
                    unknown = set(body.keys()) - {"run_screening"}
                    if unknown:
                        raise ValueError(f"Unsupported refresh parameters: {sorted(unknown)}")
                    if "run_screening" in body and not isinstance(body["run_screening"], bool):
                        raise ValueError("Invalid 'run_screening': expected boolean")
                    run_screening = bool(body.get("run_screening", True))
                    result = service.refresh_catalogue(run_screening=run_screening)
                    self._send_json(result)
                except (ValueError, KeyError, TypeError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/retasking/policy":
                try:
                    body = self._read_json_body()
                    policy = body.get("policy")
                    if not isinstance(policy, str):
                        raise ValueError("Request body must include string field 'policy'")
                    self._send_json(service.get_retasking_service().select_policy(policy))
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/retasking/reset":
                try:
                    body = self._read_json_body()
                    allowed_keys = {
                        "seed",
                        "trial_idx",
                        "manoeuvre_object",
                        "ric_direction",
                        "delta_v_m_s",
                        "injection_offset_seconds",
                        "policy",
                        "max_observations",
                        "slew_switch_cost_slots",
                        "enable_anomaly_covariance",
                        "force_false_anomaly_on",
                        "sample_initial_error",
                        "n_quad_nodes",
                    }
                    unknown = set(body.keys()) - allowed_keys
                    if unknown:
                        raise ValueError(f"Unsupported reset parameters: {sorted(unknown)}")
                    kwargs = {k: body[k] for k in allowed_keys if k in body}
                    self._send_json(service.get_retasking_service().reset_session(**kwargs))
                except (ValueError, KeyError, TypeError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/retasking/recommend":
                try:
                    self._send_json(service.get_retasking_service().recommend_next_observation())
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/retasking/observe":
                try:
                    self._send_json(service.get_retasking_service().execute_next_observation())
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/retasking/compare":
                try:
                    body = self._read_json_body()
                    n_trials = _parse_strict_pos_int(
                        body.get("n_trials", 1),
                        "n_trials",
                        min_value=1,
                        max_value=50,
                    )
                    seed_raw = body.get("seed")
                    seed_val = _parse_strict_int(seed_raw, "seed") if seed_raw is not None else None
                    self._send_json(service.get_retasking_service().get_policy_comparison(n_trials=n_trials, seed=seed_val))
                except (ValueError, KeyError, TypeError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/retasking/fusion":
                try:
                    body = self._read_json_body()
                    allowed_keys = {
                        "target_object",
                        "optical_station_mode",
                        "enable_optical",
                        "enable_radar",
                        "enable_lidar",
                        "optical_mode",
                        "radar_mode",
                        "optical_sigma_arcsec",
                        "radar_range_sigma_km",
                        "radar_range_rate_sigma_km_s",
                        "enable_chi2_gating",
                        "seed",
                        "sample_initial_error",
                    }
                    unknown = set(body.keys()) - allowed_keys
                    if unknown:
                        raise ValueError(f"Unsupported fusion parameters: {sorted(unknown)}")
                    kwargs = {k: body[k] for k in allowed_keys if k in body}
                    self._send_json(service.get_retasking_service().run_multisensor_fusion(**kwargs))
                except (ValueError, KeyError, TypeError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/tracking/run":
                try:
                    body = self._read_json_body()
                    allowed_keys = {
                        "strategy",
                        "ambiguity_policy",
                        "estimator_type",
                        "ukf_alpha",
                        "ukf_beta",
                        "ukf_kappa",
                        "gate_alpha",
                        "include_outliers",
                        "sensor_outage_mode",
                        "missed_detection_prob",
                        "noise_scale",
                        "seed",
                    }
                    unknown = set(body.keys()) - allowed_keys
                    if unknown:
                        raise ValueError(f"Unsupported tracking parameters: {sorted(unknown)}")
                    kwargs = {k: body[k] for k in allowed_keys if k in body}
                    self._send_json(service.get_retasking_service().run_multi_target_tracking(**kwargs))
                except (ValueError, KeyError, TypeError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/ukf/config":
                try:
                    body = self._read_json_body()
                    allowed_keys = {"alpha", "beta", "kappa", "allow_psd_repair"}
                    unknown = set(body.keys()) - allowed_keys
                    if unknown:
                        raise ValueError(f"Unsupported UKF config parameters: {sorted(unknown)}")
                    kwargs = {k: body[k] for k in allowed_keys if k in body}
                    self._send_json(service.get_retasking_service().set_ukf_config(**kwargs))
                except (ValueError, KeyError, TypeError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/ukf/compare":
                try:
                    body = self._read_json_body()
                    allowed_keys = {
                        "scenario_mode",
                        "target_object",
                        "n_trials",
                        "seeds",
                        "seed_base",
                        "ukf_alpha",
                        "ukf_beta",
                        "ukf_kappa",
                        "allow_psd_repair",
                    }
                    unknown = set(body.keys()) - allowed_keys
                    if unknown:
                        raise ValueError(f"Unsupported UKF comparison parameters: {sorted(unknown)}")
                    kwargs = {k: body[k] for k in allowed_keys if k in body}
                    self._send_json(service.get_retasking_service().run_ekf_vs_ukf_comparison(**kwargs))
                except (ValueError, KeyError, TypeError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/anomalies/config":
                try:
                    body = self._read_json_body()
                    allowed_keys = {
                        "cusum_k",
                        "cusum_h",
                        "cusum_scale_k",
                        "cusum_scale_h",
                        "cusum_huber_clip",
                        "glr_window_size",
                        "glr_min_post_change",
                        "glr_threshold",
                        "min_baseline_samples",
                        "nis_outlier_alpha",
                        "persistent_min_count",
                        "recovery_clean_epochs",
                        "sensor_corroboration_window_seconds",
                        "sensor_baselines",
                        "enabled_detectors",
                    }
                    unknown = set(body.keys()) - allowed_keys
                    if unknown:
                        raise ValueError(f"Unsupported anomaly config parameters: {sorted(unknown)}")
                    kwargs = {k: body[k] for k in allowed_keys if k in body}
                    self._send_json(service.get_retasking_service().set_anomaly_config(**kwargs))
                except (ValueError, KeyError, TypeError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/anomalies/run":
                try:
                    body = self._read_json_body()
                    allowed_keys = {
                        "scenario_mode",
                        "estimator_type",
                        "target_object",
                        "seed",
                        "n_trials",
                        "run_full_benchmark",
                        "scenarios",
                        "cusum_k",
                        "cusum_h",
                        "glr_window_size",
                        "glr_threshold",
                    }
                    unknown = set(body.keys()) - allowed_keys
                    if unknown:
                        raise ValueError(f"Unsupported anomaly run parameters: {sorted(unknown)}")
                    kwargs = {k: body[k] for k in allowed_keys if k in body}
                    self._send_json(service.get_retasking_service().run_anomaly_detection_scenario(**kwargs))
                except (ValueError, KeyError, TypeError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/ml-correction/train":
                try:
                    body = self._read_json_body()
                    allowed_keys = {
                        "ridge_alpha",
                        "ensemble_size",
                        "ood_hard_multiplier",
                        "epistemic_ratio_cap",
                        "seed",
                    }
                    unknown = set(body.keys()) - allowed_keys
                    if unknown:
                        raise ValueError(f"Unsupported ML training parameters: {sorted(unknown)}")
                    kwargs = {k: body[k] for k in allowed_keys if k in body}
                    self._send_json(service.get_retasking_service().train_ml_corrector(**kwargs))
                except (ValueError, KeyError, TypeError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/ml-correction/predict":
                try:
                    body = self._read_json_body()
                    allowed_keys = {"norad_id", "dt_seconds"}
                    unknown = set(body.keys()) - allowed_keys
                    if unknown:
                        raise ValueError(f"Unsupported ML prediction parameters: {sorted(unknown)}")
                    kwargs = {k: body[k] for k in allowed_keys if k in body}
                    self._send_json(service.get_retasking_service().predict_ml_orbit_correction(**kwargs))
                except (ValueError, KeyError, TypeError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/ml-correction/benchmark":
                try:
                    body = self._read_json_body()
                    if body:
                        raise ValueError(f"Unsupported ML benchmark parameters: {sorted(body.keys())}")
                    self._send_json(service.get_retasking_service().evaluate_ml_corrector())
                except (ValueError, KeyError, TypeError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/retasking/config":
                try:
                    body = self._read_json_body()
                    allowed_keys = {
                        "mode",
                        "optimizer_method",
                        "planning_horizon_seconds",
                        "slot_step_seconds",
                        "global_max_observations",
                        "estimator_mode",
                        "min_eig_nats",
                        "retask_switch_penalty",
                        "sensor_availability",
                    }
                    unknown = set(body.keys()) - allowed_keys
                    if unknown:
                        raise ValueError(f"Unsupported planner config parameters: {sorted(unknown)}")
                    kwargs = {k: body[k] for k in allowed_keys if k in body}
                    self._send_json(service.get_retasking_service().set_planner_config(**kwargs))
                except (ValueError, KeyError, TypeError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/retasking/plan":
                try:
                    body = self._read_json_body()
                    allowed_keys = {
                        "mode",
                        "optimizer_method",
                        "global_max_observations",
                        "estimator_mode",
                        "reset_locked",
                    }
                    unknown = set(body.keys()) - allowed_keys
                    if unknown:
                        raise ValueError(f"Unsupported plan parameters: {sorted(unknown)}")
                    kwargs = {k: body[k] for k in allowed_keys if k in body}
                    self._send_json(service.get_retasking_service().plan_phase5_retasking(**kwargs))
                except (ValueError, KeyError, TypeError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/retasking/replan":
                try:
                    body = self._read_json_body()
                    allowed_keys = {
                        "reason",
                        "anomaly_track_b",
                        "disable_sensor_id",
                        "complete_first_pending",
                        "mode",
                    }
                    unknown = set(body.keys()) - allowed_keys
                    if unknown:
                        raise ValueError(f"Unsupported replan parameters: {sorted(unknown)}")
                    kwargs = {k: body[k] for k in allowed_keys if k in body}
                    self._send_json(service.get_retasking_service().replan_phase5_retasking(**kwargs))
                except (ValueError, KeyError, TypeError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/retasking/evaluate":
                try:
                    body = self._read_json_body()
                    allowed_keys = {"n_trials", "seed_base", "global_max_observations"}
                    unknown = set(body.keys()) - allowed_keys
                    if unknown:
                        raise ValueError(f"Unsupported planner evaluate parameters: {sorted(unknown)}")
                    kwargs = {k: body[k] for k in allowed_keys if k in body}
                    self._send_json(service.get_retasking_service().evaluate_planner_strategies(**kwargs))
                except (ValueError, KeyError, TypeError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            self.send_error(HTTPStatus.NOT_FOUND, "Not found")

    return SanjayaHTTPHandler


def create_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    service: SanjayaService | None = None,
) -> ThreadingHTTPServer:
    svc = service or SanjayaService()
    handler_cls = make_handler(svc)
    server = ThreadingHTTPServer((host, port), handler_cls)
    server.service = svc  # type: ignore[attr-defined]
    return server


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="[%(asctime)s] %(levelname)s %(message)s")
    host = os.environ.get("SANJAYA_HOST", "127.0.0.1")
    port = int(os.environ.get("SANJAYA_PORT", "8765"))
    sched_cfg = SchedulerConfig.from_env()
    service = SanjayaService(enable_scheduler=sched_cfg.enabled)
    server = create_server(host=host, port=port, service=service)
    print(f"SANJAYA live server listening on http://{host}:{port}/frontend/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        service.stop()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
