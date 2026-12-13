"""SANJAYA live backend service: policy-compliant OMM refresh, continuous SGP4
propagation against current UTC, freshness reporting, and static frontend hosting.
"""

from __future__ import annotations

import json
import logging
import mimetypes
import os
import sys
import threading
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from sgp4.api import Satrec
from sgp4.omm import initialize

from backend.ingestion.fetch_omm import (
    CATALOGUE_PATH,
    DEFAULT_GROUPS,
    METADATA_PATH,
    MIN_CELESTRAK_UPDATE_SECONDS,
    _parse_iso_utc,
    fetch_catalogue,
    load_cached_catalogue,
    merge_records,
    save_catalogue,
)
from backend.ingestion.n2yo import N2YOComparator
from backend.ingestion.spacetrack import SpaceTrackClient
from backend.orbital.propagator import _as_omm_fields, _sgp4_result
from backend.retasking import RetaskingWorkflowService
from backend.screening.conjunction import OUTPUT_PATH as EVENTS_PATH, save_output, screen_full_catalogue


logger = logging.getLogger(__name__)
PROJECT_ROOT = Path(__file__).resolve().parents[1]
mimetypes.add_type("font/woff2", ".woff2")


def _utc_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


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
        self.catalogue: list[dict[str, Any]] = []
        self.metadata: dict[str, Any] = {}
        self.events_data: dict[str, Any] = {"metadata": {}, "events": []}
        self._satrec_cache: dict[int, Satrec] = {}

        self.last_successful_propagation_utc: str | None = None
        self.last_successful_propagation_count: int = 0
        self.last_refresh_outcome: dict[str, Any] | None = None
        self._cached_positions_payload: dict[str, Any] | None = None
        self._cached_positions_time: datetime | None = None
        self._retasking_service: RetaskingWorkflowService | None = None

        self.reload_from_disk()

    def reload_from_disk(self) -> None:
        with self._lock:
            records, meta = load_cached_catalogue(self.catalogue_path, self.metadata_path)
            self.catalogue = records
            self.metadata = meta or {}
            if self.events_path.exists():
                try:
                    loaded_events = json.loads(self.events_path.read_text(encoding="utf-8"))
                    if isinstance(loaded_events, dict):
                        self.events_data = loaded_events
                except Exception as exc:
                    logger.warning("Failed to read conjunction events %s: %s", self.events_path, exc)
            self._rebuild_satrec_cache()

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

        return {
            "freshness_state": state,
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
            "last_conjunction_screening_utc": self.events_data.get("metadata", {}).get("generation_timestamp"),
            "record_count": len(self.catalogue),
            "object_freshness_counts": self.compute_object_freshness_counts(now),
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
    ) -> dict[str, Any]:
        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        target_groups = tuple(groups) if groups is not None else self.default_groups
        target_session = session if session is not None else self.celestrak_session
        with self._lock:
            cached_copy = list(self.catalogue)
            prev_meta = dict(self.metadata) if self.metadata else None

        records, new_meta = fetch_catalogue(
            groups=target_groups,
            session=target_session,
            fmt="csv",
            cached_records=cached_copy,
            previous_metadata=prev_meta,
            min_interval_seconds=self.min_refresh_seconds,
            enforce_policy=True,
            now_utc=now,
        )

        used_spacetrack = False
        # Optional secondary fallback to Space-Track only when CelesTrak refreshed nothing and credentials exist
        if not new_meta.get("refreshed_from_network") and self.spacetrack.is_configured():
            st_records, st_status = self.spacetrack.fetch_gp_omm(now_utc=now)
            new_meta["space_track_status"] = st_status
            if st_records:
                merged, _ = merge_records([("space-track", st_records), ("cached", cached_copy)])
                records = merged
                used_spacetrack = True
                new_meta["refreshed_from_network"] = True
                new_meta["timestamp"] = _utc_iso(now)

        refreshed = bool(new_meta.get("refreshed_from_network")) or used_spacetrack

        with self._lock:
            if records:
                self.catalogue = records
                self.metadata = new_meta
                if refreshed:
                    save_catalogue(records, new_meta, self.catalogue_path, self.metadata_path)
                    self._rebuild_satrec_cache()
                else:
                    # Persist only updated attempt metadata without touching valid catalogue if needed
                    self.metadata_path.parent.mkdir(parents=True, exist_ok=True)
                    self.metadata_path.write_text(
                        json.dumps(new_meta, indent=2, ensure_ascii=False) + "\n",
                        encoding="utf-8",
                    )

            if refreshed and run_screening:
                try:
                    screened = screen_full_catalogue(self.catalogue, start_utc=now)
                    self.events_data = screened
                    save_output(screened, self.events_path)
                except Exception as exc:
                    logger.warning("Post-refresh conjunction screening failed (preserved prior events): %s", exc)

        positions = self.propagate_current_positions(now)

        freshness = self.compute_freshness(now)
        skipped_reasons = [
            f"{s.get('group')}: {s.get('skip_reason')}"
            for s in new_meta.get("group_statuses", [])
            if s.get("skipped") and s.get("skip_reason")
        ]
        reason = (
            "Refreshed from live provider"
            if refreshed
            else ("; ".join(skipped_reasons) if skipped_reasons else "Preserved cached catalogue")
        )
        return {
            "refreshed": refreshed,
            "reason": reason,
            "freshness": freshness,
            "metadata": new_meta,
            "propagated_count": positions["metadata"]["successful_count"] if positions else len(self.catalogue),
        }

    def get_state_payload(self, now_utc: datetime | None = None) -> dict[str, Any]:
        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        positions = self.propagate_current_positions(now)
        freshness = self.compute_freshness(now)
        with self._lock:
            catalogue_copy = list(self.catalogue)
            events_copy = dict(self.events_data)
        return {
            "server_utc": _utc_iso(now),
            "freshness": freshness,
            "catalogue": catalogue_copy,
            "positions": positions,
            "events": events_copy,
        }

    def get_retasking_service(self) -> RetaskingWorkflowService:
        with self._lock:
            if self._retasking_service is None:
                self._retasking_service = RetaskingWorkflowService(catalogue=list(self.catalogue))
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

            if path == "/api/compare/n2yo":
                params = parse_qs(parsed.query)
                norad_raw = (params.get("norad_id") or [""])[0]
                try:
                    norad_id = int(norad_raw)
                except ValueError:
                    self._send_json({"available": False, "error": "invalid norad_id"}, HTTPStatus.BAD_REQUEST)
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
                params = parse_qs(parsed.query)
                try:
                    n_trials = int((params.get("n_trials") or ["1"])[0])
                    seed_raw = (params.get("seed") or [None])[0]
                    seed_val = int(seed_raw) if seed_raw is not None else None
                    self._send_json(service.get_retasking_service().get_policy_comparison(n_trials=n_trials, seed=seed_val))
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
            if path == "/api/refresh":
                result = service.refresh_catalogue()
                self._send_json(result)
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
                    n_trials = int(body.get("n_trials", 1))
                    seed_raw = body.get("seed")
                    seed_val = int(seed_raw) if seed_raw is not None else None
                    self._send_json(service.get_retasking_service().get_policy_comparison(n_trials=n_trials, seed=seed_val))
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
    return ThreadingHTTPServer((host, port), handler_cls)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="[%(asctime)s] %(levelname)s %(message)s")
    host = os.environ.get("SANJAYA_HOST", "127.0.0.1")
    port = int(os.environ.get("SANJAYA_PORT", "8765"))
    service = SanjayaService()
    server = create_server(host=host, port=port, service=service)
    print(f"SANJAYA live server listening on http://{host}:{port}/frontend/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
