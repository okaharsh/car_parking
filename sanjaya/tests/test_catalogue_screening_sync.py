"""Regression tests for Live Catalogue <-> Conjunction Screening synchronization & provenance."""

from __future__ import annotations

import http.client
import json
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from backend.ingestion.live_infrastructure import (
    CircuitBreakerState,
    LiveCatalogueStore,
    ProviderFetchResult,
    SchedulerConfig,
    normalize_and_validate_record,
    utc_iso,
)
from backend.main import SanjayaService, make_handler
from backend.retasking import load_retasking_reference_pair


def _load_dec7_pair(epoch_override: datetime | None = None) -> list[dict[str, Any]]:
    recs = load_retasking_reference_pair()
    out: list[dict[str, Any]] = []
    for r in recs:
        copy = dict(r)
        if epoch_override is not None:
            copy["EPOCH"] = epoch_override.strftime("%Y-%m-%dT%H:%M:%S.%f")
        out.append(copy)
    return out


class _MockCelesTrak:
    def __init__(self) -> None:
        self.provider_id = "celestrak"
        self.display_name = "CelesTrak GP"
        self.min_interval_seconds = 0
        self.circuit_breaker = CircuitBreakerState(failure_threshold=10, cooldown_seconds=60.0)
        self.handler: Any = None

    def is_configured(self) -> bool:
        return True

    def fetch_group(
        self,
        group: str,
        *,
        now: datetime | None = None,
        etag: str | None = None,
        last_modified: str | None = None,
    ) -> ProviderFetchResult:
        return self.handler("group", group, now=now)

    def fetch_satellites(
        self,
        norad_ids: list[int],
        *,
        now: datetime | None = None,
        etag: str | None = None,
        last_modified: str | None = None,
    ) -> ProviderFetchResult:
        return self.handler("sat", norad_ids, now=now)


def _seed_old_state(tmp_path: Path) -> tuple[Path, Path, Path, Path, datetime]:
    """Seed an older Dec-9 catalogue + Dec-9 conjunction snapshot in tmp_path."""
    old_epoch = datetime(2026, 12, 7, 5, 0, 0, tzinfo=timezone.utc)
    pair = _load_dec7_pair(epoch_override=old_epoch)
    cat_path = tmp_path / "omm_catalogue.json"
    meta_path = tmp_path / "omm_metadata.json"
    ev_path = tmp_path / "conjunction_events.json"
    db_path = tmp_path / "sanjaya_live_catalogue.db"

    cat_path.write_text(json.dumps([pair[0]]), encoding="utf-8")
    meta_path.write_text(
        json.dumps({
            "timestamp": "2026-12-09T13:30:00Z",
            "last_refresh_attempt_utc": "2026-12-09T13:30:00Z",
            "refreshed_from_network": True,
            "record_count": 1,
            "data_epoch_range": {
                "earliest": pair[0]["EPOCH"],
                "latest": pair[0]["EPOCH"],
            },
            "group_statuses": [],
        }),
        encoding="utf-8",
    )
    ev_path.write_text(
        json.dumps({
            "metadata": {
                "generation_timestamp": "2026-12-09T13:31:41Z",
                "screening_scope": "FULL_CATALOGUE",
                "window_start_utc": "2026-12-09T13:31:19Z",
                "window_end_utc": "2026-12-09T17:31:19Z",
                "objects_screened": 1,
                "event_count": 0,
                "co_flying_filtered_count": 0,
                "oldest_input_epoch": "2026-12-07T05:00:00Z",
                "newest_input_epoch": "2026-12-07T05:00:00Z",
            },
            "events": [],
            "co_flying_events": [],
        }),
        encoding="utf-8",
    )
    return cat_path, meta_path, ev_path, db_path, old_epoch


def _http_req(port: int, method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    raw = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    conn.request(method, path, body=raw, headers=headers)
    resp = conn.getresponse()
    data = json.loads(resp.read().decode("utf-8"))
    conn.close()
    return resp.status, data


def test_catalogue_refresh_endpoint_triggers_conjunction_screening_and_persists_generation(tmp_path: Path) -> None:
    cat_path, meta_path, ev_path, db_path, _ = _seed_old_state(tmp_path)
    dec7_pair = _load_dec7_pair()  # NORAD 30802 & 33741 cross near 2026-12-07T18:53Z; give both elements
    prov = _MockCelesTrak()

    def _handler(kind: str, target: Any, now: datetime | None = None) -> ProviderFetchResult:
        now_dt = now or datetime(2026, 12, 26, 9, 39, 21, tzinfo=timezone.utc)
        canons = []
        for r in dec7_pair:
            c, err = normalize_and_validate_record(
                r,
                source_provider="celestrak",
                fetched_at=now_dt,
                source_group="fengyun-1c-debris",
            )
            assert c is not None, err
            canons.append(c)
        return ProviderFetchResult(
            provider_id="celestrak",
            status="ok",
            http_status=200,
            records=canons,
            fetched_at=utc_iso(now_dt),
            metadata={"received": len(canons)},
        )

    prov.handler = _handler
    svc = SanjayaService(
        catalogue_path=cat_path,
        metadata_path=meta_path,
        events_path=ev_path,
        live_db_path=db_path,
        live_providers={"celestrak": prov},
        default_groups=("fengyun-1c-debris",),
    )
    svc.live_ingestion.enforce_provider_intervals = False
    svc.live_ingestion.manual_cooldown_seconds = 0.0

    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(svc, project_root=Path(__file__).resolve().parents[1]))
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        # Before refresh, seeded historical screening is recognized as Dec-9 snapshot
        st_code, st_before = _http_req(port, "GET", "/api/state")
        assert st_code == 200
        assert st_before["events"]["metadata"]["generation_timestamp"] == "2026-12-09T13:31:41Z"

        # 1. Live Data refresh (/api/catalogue/refresh async=false) must synchronize conjunction screening!
        ref_code, ref_res = _http_req(port, "POST", "/api/catalogue/refresh", {"async": False})
        assert ref_code == 200
        assert ref_res["updated_count"] >= 1

        # Verification: screening executed against the committed 2-object catalogue
        st_code2, st_after = _http_req(port, "GET", "/api/state")
        assert st_code2 == 200
        ev_meta = st_after["events"]["metadata"]
        assert ev_meta["generation_timestamp"] != "2026-12-09T13:31:41Z"
        assert ev_meta["objects_screened"] == 2
        assert ev_meta.get("catalogue_generation") is not None
        assert st_after["freshness"]["last_conjunction_screening_utc"] == ev_meta["generation_timestamp"]
        assert st_after["freshness"]["conjunction_screening"]["status"] == "CURRENT"
        assert st_after["freshness"]["conjunction_screening"]["catalogue_matches_screening"] is True

        # Persisted file must match memory
        persisted = json.loads(ev_path.read_text(encoding="utf-8"))
        assert persisted["metadata"]["generation_timestamp"] == ev_meta["generation_timestamp"]
        assert persisted["metadata"]["objects_screened"] == 2

        # /api/conjunctions returns synchronized metadata & explicit screening provenance
        c_code, conj_res = _http_req(port, "GET", "/api/conjunctions")
        assert c_code == 200
        assert conj_res["metadata"]["generation_timestamp"] == ev_meta["generation_timestamp"]
        assert conj_res["screening_timestamp"] == ev_meta["generation_timestamp"]
        assert conj_res["conjunction_screening"]["status"] == "CURRENT"
    finally:
        svc.stop()
        server.shutdown()
        server.server_close()


def test_async_catalogue_refresh_and_scheduler_tick_both_trigger_screening(tmp_path: Path) -> None:
    cat_path, meta_path, ev_path, db_path, _ = _seed_old_state(tmp_path)
    dec7_pair = _load_dec7_pair()
    call_counter = [0]
    prov = _MockCelesTrak()

    def _handler(kind: str, target: Any, now: datetime | None = None) -> ProviderFetchResult:
        call_counter[0] += 1
        time.sleep(0.08)
        now_dt = now or datetime(2026, 12, 26, 10, 0, 0, tzinfo=timezone.utc)
        # On first call commit 1 object slightly shifted; on second call commit full pair
        recs = [dec7_pair[0]] if call_counter[0] == 1 else dec7_pair
        canons = []
        for r in recs:
            copy = dict(r)
            copy["MEAN_MOTION"] = float(copy["MEAN_MOTION"]) + call_counter[0] * 1e-6
            c, _ = normalize_and_validate_record(
                copy,
                source_provider="celestrak",
                fetched_at=now_dt,
                source_group="fengyun-1c-debris",
            )
            assert c is not None
            canons.append(c)
        return ProviderFetchResult(
            provider_id="celestrak",
            status="ok",
            http_status=200,
            records=canons,
            fetched_at=utc_iso(now_dt),
            metadata={"received": len(canons)},
        )

    prov.handler = _handler
    svc = SanjayaService(
        catalogue_path=cat_path,
        metadata_path=meta_path,
        events_path=ev_path,
        live_db_path=db_path,
        live_providers={"celestrak": prov},
        default_groups=("fengyun-1c-debris",),
    )
    svc.live_ingestion.enforce_provider_intervals = False
    svc.live_ingestion.manual_cooldown_seconds = 0.0
    svc.live_ingestion.scheduler_config = SchedulerConfig(
        enabled=True,
        refresh_interval_seconds=7200.0,
        poll_interval_seconds=60.0,
        startup_refresh_if_due=True,
        enforce_min_celestrak_interval=False,
    )

    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(svc, project_root=Path(__file__).resolve().parents[1]))
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        # 1. Scheduler tick runs and commits 1 updated record -> must update screening timestamp & signature
        tick = svc.live_ingestion.run_scheduler_tick(now=datetime(2026, 12, 26, 10, 0, 0, tzinfo=timezone.utc))
        assert tick["executed"] is True
        ts_after_sched = svc.events_data["metadata"]["generation_timestamp"]
        assert ts_after_sched != "2026-12-09T13:31:41Z"

        # 2. Async /api/catalogue/refresh commits 2nd object -> must re-screen to 2 objects!
        code, async_res = _http_req(port, "POST", "/api/catalogue/refresh", {"async": True})
        assert code == 202 and async_res["status"] == "ACCEPTED_ASYNC"
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if not svc.live_ingestion._active_jobs and svc.events_data["metadata"].get("objects_screened") == 2:
                break
            time.sleep(0.05)

        assert svc.events_data["metadata"]["objects_screened"] == 2
        assert svc.events_data["metadata"]["generation_timestamp"] != ts_after_sched
    finally:
        svc.stop()
        server.shutdown()
        server.server_close()


def test_failed_screening_preserves_lkg_and_surfaces_failed_status_without_forging_timestamp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cat_path, meta_path, ev_path, db_path, _ = _seed_old_state(tmp_path)
    dec7_pair = _load_dec7_pair()
    prov = _MockCelesTrak()

    def _handler(kind: str, target: Any, now: datetime | None = None) -> ProviderFetchResult:
        now_dt = now or datetime(2026, 12, 26, 10, 5, 0, tzinfo=timezone.utc)
        c, _ = normalize_and_validate_record(
            dec7_pair[1],
            source_provider="celestrak",
            fetched_at=now_dt,
            source_group="fengyun-1c-debris",
        )
        assert c is not None
        return ProviderFetchResult(
            provider_id="celestrak",
            status="ok",
            http_status=200,
            records=[c],
            fetched_at=utc_iso(now_dt),
            metadata={"received": 1},
        )

    prov.handler = _handler
    svc = SanjayaService(
        catalogue_path=cat_path,
        metadata_path=meta_path,
        events_path=ev_path,
        live_db_path=db_path,
        live_providers={"celestrak": prov},
        default_groups=("fengyun-1c-debris",),
    )
    svc.live_ingestion.enforce_provider_intervals = False
    svc.live_ingestion.manual_cooldown_seconds = 0.0

    import backend.screening.conjunction as conj_mod

    monkeypatch.setattr(
        conj_mod,
        "screen_full_catalogue",
        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("Simulated screening solver failure")),
    )

    res = svc.refresh_catalogue(now_utc=datetime(2026, 12, 26, 10, 5, 0, tzinfo=timezone.utc), run_screening=True)
    assert res["elements_updated"] is True

    fresh = svc.compute_freshness(datetime(2026, 12, 26, 10, 5, 10, tzinfo=timezone.utc))
    # Timestamp must remain the last SUCCESSFUL screening, never forged to failure time
    assert fresh["last_conjunction_screening_utc"] == "2026-12-09T13:31:41Z"
    assert fresh["conjunction_screening"]["status"] == "FAILED"
    assert "Simulated screening solver failure" in (fresh["conjunction_screening"]["last_error"] or "")
    assert fresh["conjunction_screening"]["catalogue_matches_screening"] is False


def test_historical_screening_mismatch_flagged_honestly_on_startup_with_updated_sqlite(tmp_path: Path) -> None:
    cat_path, meta_path, ev_path, db_path, _ = _seed_old_state(tmp_path)
    dec7_pair = _load_dec7_pair()

    # Simulate pre-existing SQLite updated on Dec-26 while conjunction_events.json stayed on Dec-9
    store = LiveCatalogueStore(db_path=db_path)
    dec26 = datetime(2026, 12, 26, 9, 39, 21, tzinfo=timezone.utc)
    canons = []
    for r in dec7_pair:
        copy = dict(r)
        copy["EPOCH"] = "2026-12-26T05:53:02.256000"
        c, _ = normalize_and_validate_record(copy, source_provider="celestrak", fetched_at=dec26, source_group="stations")
        assert c is not None
        canons.append(c)
    store.upsert_active_records([(c, None) for c in canons], now_iso=utc_iso(dec26))

    svc = SanjayaService(
        catalogue_path=cat_path,
        metadata_path=meta_path,
        events_path=ev_path,
        live_db_path=db_path,
        default_groups=("stations",),
    )
    fresh = svc.compute_freshness(datetime(2026, 12, 26, 9, 44, 49, tzinfo=timezone.utc))
    assert fresh["last_conjunction_screening_utc"] == "2026-12-09T13:31:41Z"
    assert fresh["conjunction_screening"]["catalogue_matches_screening"] is False
    assert fresh["conjunction_screening"]["historical_window"] is True
    assert fresh["conjunction_screening"]["status"] == "STALE_CATALOGUE_MISMATCH"


def test_concurrent_catalogue_commit_rejects_stale_screening_generation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cat_path, meta_path, ev_path, db_path, _ = _seed_old_state(tmp_path)
    dec7_pair = _load_dec7_pair()
    svc = SanjayaService(
        catalogue_path=cat_path,
        metadata_path=meta_path,
        events_path=ev_path,
        live_db_path=db_path,
        default_groups=("stations",),
    )

    import backend.screening.conjunction as conj_mod

    started = threading.Event()
    proceed = threading.Event()

    def _slow_screen(records, **kwargs):
        started.set()
        proceed.wait(timeout=5.0)
        return {
            "metadata": {
                "generation_timestamp": "2026-12-26T11:00:00Z",
                "screening_scope": "FULL_CATALOGUE",
                "window_start_utc": "2026-12-26T11:00:00Z",
                "window_end_utc": "2026-12-26T15:00:00Z",
                "objects_screened": len(records),
                "event_count": 0,
                "co_flying_filtered_count": 0,
            },
            "events": [],
            "co_flying_events": [],
        }

    monkeypatch.setattr(conj_mod, "screen_full_catalogue", _slow_screen)
    out: dict[str, Any] = {}

    def _run():
        out["res"] = svc.run_conjunction_screening(now_utc=datetime(2026, 12, 26, 11, 0, 0, tzinfo=timezone.utc))

    th = threading.Thread(target=_run)
    th.start()
    assert started.wait(timeout=2.0)

    # While screening generation 1 runs, commit a new object into SQLite -> bumps generation!
    dec26 = datetime(2026, 12, 26, 11, 0, 1, tzinfo=timezone.utc)
    c2, _ = normalize_and_validate_record(dec7_pair[1], source_provider="celestrak", fetched_at=dec26, source_group="stations")
    assert c2 is not None
    svc.live_ingestion.store.upsert_active_records([(c2, None)], now_iso=utc_iso(dec26))
    svc._reload_from_canonical_store(last_attempt_utc=utc_iso(dec26))
    proceed.set()
    th.join(timeout=5.0)

    # Stale screening result for generation 1 (1 object) must NOT overwrite events_data claiming it matches 2 objects
    assert svc.events_data["metadata"]["generation_timestamp"] != "2026-12-26T11:00:00Z" or out["res"].get("superseded") is True
