"""Phase 6.5 Automated Orbital Data Refresh Scheduler & SSOT Verification Tests.

Covers all 13 scheduler & single-source-of-truth behaviors deterministically
using mocked providers and a controllable clock (no network calls, no real waits).
"""

from __future__ import annotations

import http.client
import json
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from backend.ingestion.fetch_omm import MIN_CELESTRAK_UPDATE_SECONDS
from backend.ingestion.live_benchmark import _sample_omm
from backend.ingestion.live_infrastructure import (
    CelesTrakProviderAdapter,
    CircuitBreakerState,
    LiveIngestionService,
    ProviderFetchResult,
    SchedulerConfig,
    normalize_and_validate_record,
    utc_iso,
)
from backend.main import SanjayaService, create_server

BASE_NOW = datetime(2026, 12, 25, 12, 0, 0, tzinfo=timezone.utc)


class _ScriptedProvider:
    def __init__(
        self,
        provider_id: str = "celestrak",
        display_name: str = "CelesTrak GP",
        min_interval_seconds: int = MIN_CELESTRAK_UPDATE_SECONDS,
    ) -> None:
        self.provider_id = provider_id
        self.display_name = display_name
        self.min_interval_seconds = min_interval_seconds
        self.circuit_breaker = CircuitBreakerState(failure_threshold=10, cooldown_seconds=60.0)
        self.calls: list[tuple[str, Any, datetime | None]] = []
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
        self.calls.append(("group", group, now))
        return self.handler("group", group, now=now)

    def fetch_satellites(
        self,
        norad_ids: list[int],
        *,
        now: datetime | None = None,
        etag: str | None = None,
        last_modified: str | None = None,
    ) -> ProviderFetchResult:
        self.calls.append(("sat", list(norad_ids), now))
        return self.handler("sat", norad_ids, now=now)


def _seed_store_paths(
    tmp_path: Path,
    initial_epoch: datetime | None = None,
    anchor_now: datetime | None = None,
) -> tuple[Path, Path, Path, Path]:
    anchor = anchor_now or BASE_NOW
    ep = initial_epoch or (anchor - timedelta(hours=30))
    seed_rec = _sample_omm(25544, "ISS (ZARYA)", epoch_dt=ep)
    cat_path = tmp_path / "omm_catalogue.json"
    meta_path = tmp_path / "omm_metadata.json"
    ev_path = tmp_path / "conjunction_events.json"
    db_path = tmp_path / "live_cat.db"

    cat_path.write_text(json.dumps([seed_rec]), encoding="utf-8")
    meta_path.write_text(
        json.dumps({
            "timestamp": utc_iso(anchor - timedelta(hours=5)),
            "refreshed_from_network": True,
            "source": "celestrak",
            "groups": ["stations"],
            "group_statuses": [],
            "data_epoch_range": {"earliest": seed_rec["EPOCH"], "latest": seed_rec["EPOCH"]},
        }),
        encoding="utf-8",
    )
    ev_path.write_text(json.dumps({"metadata": {"generation_timestamp": utc_iso(anchor)}, "events": []}), encoding="utf-8")
    return db_path, cat_path, meta_path, ev_path


def _make_canon(norad_id: int, name: str, epoch_dt: datetime, fetched_dt: datetime) -> Any:
    raw = _sample_omm(norad_id, name, epoch_dt=epoch_dt)
    canon, errs = normalize_and_validate_record(
        raw,
        source_provider="celestrak",
        source_group="stations",
        fetched_at=fetched_dt,
        validated_at=fetched_dt,
    )
    assert canon is not None and not errs
    return canon


def test_scheduler_starts_with_backend_and_registers_job(tmp_path: Path) -> None:
    db_path, cat_path, meta_path, ev_path = _seed_store_paths(tmp_path)
    prov = _ScriptedProvider()
    prov.handler = lambda kind, target, now=None: ProviderFetchResult(
        provider_id="celestrak",
        status="not_modified",
        http_status=304,
        not_modified=True,
        fetched_at=utc_iso(now or BASE_NOW),
        metadata={"group": target, "received": 0},
    )
    svc = SanjayaService(
        catalogue_path=cat_path,
        metadata_path=meta_path,
        events_path=ev_path,
        live_db_path=db_path,
        default_groups=("stations",),
        live_providers={"celestrak": prov},
        enable_scheduler=True,
    )
    try:
        st = svc.live_ingestion.get_scheduler_status()
        assert st["scheduler_enabled"] is True
        assert st["scheduler_running"] is True
        assert st["is_leader"] is True
        assert st["leader_lease"]["owner_id"] == svc.live_ingestion.worker_id
        assert svc.live_ingestion._scheduler_thread is not None
        assert svc.live_ingestion._scheduler_thread.is_alive() is True
    finally:
        svc.stop()

    after = svc.live_ingestion.get_scheduler_status()
    assert after["scheduler_running"] is False
    assert after["leader_lease"] is None


def test_disabled_scheduler_skips_automatic_polling(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SANJAYA_ENABLE_LIVE_SCHEDULER", "0")
    db_path, cat_path, meta_path, _ = _seed_store_paths(tmp_path)
    prov = _ScriptedProvider()
    prov.handler = lambda *args, **kwargs: pytest.fail("Provider should not be called when scheduler disabled")

    live = LiveIngestionService(
        db_path=db_path,
        catalogue_path=cat_path,
        metadata_path=meta_path,
        providers={"celestrak": prov},
        groups=("stations",),
        sync_json=False,
        now_fn=lambda: BASE_NOW,
    )
    assert live.start_scheduler() is False
    tick = live.run_scheduler_tick(now=BASE_NOW)
    assert tick["executed"] is False
    assert tick["status"] == "DISABLED"
    assert len(prov.calls) == 0
    st = live.get_scheduler_status(now=BASE_NOW)
    assert st["scheduler_enabled"] is False
    assert st["scheduler_running"] is False
    assert st["current_job_status"] == "DISABLED"


def test_celestrak_min_interval_enforced_against_short_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SANJAYA_CELESTRAK_MIN_INTERVAL_SECONDS", "30")
    monkeypatch.setenv("SANJAYA_SCHEDULER_REFRESH_INTERVAL_SECONDS", "45")
    monkeypatch.setenv("SANJAYA_SCHEDULER_403_COOLDOWN_SECONDS", "120")

    cfg = SchedulerConfig.from_env()
    adapter = CelesTrakProviderAdapter()

    assert cfg.effective_refresh_interval_seconds() == float(MIN_CELESTRAK_UPDATE_SECONDS)
    assert cfg.effective_forbidden_cooldown_seconds() == float(MIN_CELESTRAK_UPDATE_SECONDS)
    assert adapter.min_interval_seconds == MIN_CELESTRAK_UPDATE_SECONDS
    assert adapter.min_interval_seconds >= 7200


def test_overdue_startup_catchup_triggers_once_without_flooding(tmp_path: Path) -> None:
    db_path, cat_path, meta_path, _ = _seed_store_paths(tmp_path, initial_epoch=BASE_NOW - timedelta(hours=36))
    clock = [BASE_NOW]
    prov = _ScriptedProvider()
    prov.handler = lambda kind, target, now=None: ProviderFetchResult(
        provider_id="celestrak",
        status="ok",
        http_status=200,
        records=[_make_canon(25544, "ISS (ZARYA)", clock[0] - timedelta(hours=2), clock[0])],
        fetched_at=utc_iso(clock[0]),
        metadata={"group": target, "received": 1},
    )
    live = LiveIngestionService(
        db_path=db_path,
        catalogue_path=cat_path,
        metadata_path=meta_path,
        providers={"celestrak": prov},
        groups=("stations",),
        scheduler_config=SchedulerConfig(enabled=True, refresh_interval_seconds=7200.0, startup_refresh_if_due=True),
        now_fn=lambda: clock[0],
        sync_json=False,
    )

    first = live.run_scheduler_tick(now=clock[0])
    assert first["executed"] is True
    assert first["status"] == "SUCCEEDED"
    assert len(prov.calls) == 1

    # Immediate subsequent tick (+10 min) must NOT flood CelesTrak
    clock[0] = BASE_NOW + timedelta(minutes=10)
    second = live.run_scheduler_tick(now=clock[0])
    assert second["executed"] is False
    assert second["status"] == "NOT_DUE"
    assert len(prov.calls) == 1

    # Tick after full 2h (+7201s) runs again
    clock[0] = BASE_NOW + timedelta(seconds=7201)
    third = live.run_scheduler_tick(now=clock[0])
    assert third["executed"] is True
    assert len(prov.calls) == 2


def test_recurring_tick_updates_sqlite_and_syncs_object_catalogue(tmp_path: Path) -> None:
    db_path, cat_path, meta_path, ev_path = _seed_store_paths(tmp_path, initial_epoch=BASE_NOW - timedelta(hours=40))
    clock = [BASE_NOW]
    new_epoch = BASE_NOW - timedelta(hours=1)

    prov = _ScriptedProvider()
    prov.handler = lambda kind, target, now=None: ProviderFetchResult(
        provider_id="celestrak",
        status="ok",
        http_status=200,
        records=[
            _make_canon(25544, "ISS (ZARYA)", new_epoch, clock[0]),
            _make_canon(49044, "ISS (NAUKA)", new_epoch, clock[0]),
        ],
        fetched_at=utc_iso(clock[0]),
        metadata={"group": target, "received": 2},
    )

    svc = SanjayaService(
        catalogue_path=cat_path,
        metadata_path=meta_path,
        events_path=ev_path,
        live_db_path=db_path,
        default_groups=("stations",),
        live_providers={"celestrak": prov},
        enable_scheduler=False,
    )
    assert len(svc.catalogue) == 1

    res = svc.live_ingestion.run_scheduler_tick(now=clock[0])
    assert res["executed"] is True
    assert res["refresh_result"]["updated_count"] == 2
    assert len(svc.catalogue) == 2
    ids = {int(r["NORAD_CAT_ID"]) for r in svc.catalogue}
    assert ids == {25544, 49044}
    assert svc.get_object_payload(49044, now_utc=clock[0]) is not None
    # Persisted JSON export compatibility stays synchronized
    exported = json.loads(cat_path.read_text(encoding="utf-8"))
    assert {int(r["NORAD_CAT_ID"]) for r in exported} == {25544, 49044}


def test_scheduler_commit_updates_api_status_and_state(tmp_path: Path) -> None:
    db_path, cat_path, meta_path, ev_path = _seed_store_paths(tmp_path, initial_epoch=BASE_NOW - timedelta(hours=36))
    new_epoch = BASE_NOW - timedelta(hours=2)
    prov = _ScriptedProvider()
    prov.handler = lambda kind, target, now=None: ProviderFetchResult(
        provider_id="celestrak",
        status="ok",
        http_status=200,
        records=[_make_canon(25544, "ISS (ZARYA)", new_epoch, BASE_NOW)],
        fetched_at=utc_iso(BASE_NOW),
        metadata={"group": target, "received": 1},
    )

    svc = SanjayaService(
        catalogue_path=cat_path,
        metadata_path=meta_path,
        events_path=ev_path,
        live_db_path=db_path,
        default_groups=("stations",),
        live_providers={"celestrak": prov},
        enable_scheduler=False,
    )
    svc.live_ingestion.now_fn = lambda: BASE_NOW
    svc.live_ingestion.run_scheduler_tick(now=BASE_NOW)

    cat_status = svc.live_ingestion.get_status_payload(now=BASE_NOW)
    assert cat_status["scheduler"]["last_successful_element_update"] == utc_iso(BASE_NOW)
    assert cat_status["summary"]["counts"]["fresh"] == 1
    health = svc.get_health_payload(now_utc=BASE_NOW)
    assert health["scheduler"]["newest_orbital_epoch"] is not None
    assert health["catalogue_count"] == 1


def test_second_worker_respects_sqlite_leader_and_job_lease(tmp_path: Path) -> None:
    db_path, cat_path, meta_path, _ = _seed_store_paths(tmp_path)
    p1 = _ScriptedProvider()
    p2 = _ScriptedProvider()

    rec = _make_canon(25544, "ISS (ZARYA)", BASE_NOW - timedelta(hours=3), BASE_NOW)
    p1.handler = lambda *a, **kw: ProviderFetchResult(
        provider_id="celestrak", status="ok", http_status=200, records=[rec], fetched_at=utc_iso(BASE_NOW)
    )
    p2.handler = lambda *a, **kw: pytest.fail("Standby worker must NOT execute provider fetches while leader lease active")

    w1 = LiveIngestionService(
        db_path=db_path,
        catalogue_path=cat_path,
        metadata_path=meta_path,
        providers={"celestrak": p1},
        groups=("stations",),
        worker_id="worker-primary",
        scheduler_config=SchedulerConfig(enabled=True, lease_ttl_seconds=180.0),
        now_fn=lambda: BASE_NOW,
        sync_json=False,
    )
    w2 = LiveIngestionService(
        db_path=db_path,
        catalogue_path=cat_path,
        metadata_path=meta_path,
        providers={"celestrak": p2},
        groups=("stations",),
        worker_id="worker-secondary",
        scheduler_config=SchedulerConfig(enabled=True, lease_ttl_seconds=180.0),
        now_fn=lambda: BASE_NOW,
        sync_json=False,
    )

    r1 = w1.run_scheduler_tick(now=BASE_NOW)
    assert r1["executed"] is True

    # Secondary worker tries tick within active leader lease TTL
    r2 = w2.run_scheduler_tick(now=BASE_NOW + timedelta(seconds=10))
    assert r2["executed"] is False
    assert r2["status"] == "STANDBY_SECONDARY_WORKER"
    assert r2["leader_owner"] == "worker-primary"

    # Secondary worker also blocked from overlapping active job lock
    locked, _ = w1.store.try_acquire_lease("job:catalogue", "worker-primary:job-busy", ttl_seconds=120.0, now=BASE_NOW)
    assert locked is True
    dup_res = w2.refresh_catalogue(trigger_source="scheduler", now=BASE_NOW, bypass_cooldown=True)
    assert dup_res["started"] is False
    assert dup_res["status"] == "SKIPPED_LOCKED"
    w1.store.release_lease("job:catalogue", "worker-primary:job-busy")

    # Once primary stops and releases leader lease, secondary can take leadership after 2h
    w1.stop_scheduler()
    p2.handler = lambda *a, **kw: ProviderFetchResult(
        provider_id="celestrak",
        status="not_modified",
        http_status=304,
        not_modified=True,
        fetched_at=utc_iso(BASE_NOW + timedelta(seconds=7205)),
    )
    r2_promoted = w2.run_scheduler_tick(now=BASE_NOW + timedelta(seconds=7205))
    assert r2_promoted["executed"] is True
    assert r2_promoted["status"] == "SUCCEEDED_NOT_MODIFIED"


def test_transient_failure_triggers_bounded_exponential_backoff_and_jitter(tmp_path: Path) -> None:
    db_path, cat_path, meta_path, _ = _seed_store_paths(tmp_path)
    clock = [BASE_NOW]
    prov = _ScriptedProvider()
    prov.handler = lambda *a, **kw: ProviderFetchResult(
        provider_id="celestrak",
        status="error",
        http_status=503,
        error="Upstream 503 outage",
        fetched_at=utc_iso(clock[0]),
    )
    cfg = SchedulerConfig(
        enabled=True,
        refresh_interval_seconds=7200.0,
        max_retries=4,
        backoff_base_seconds=60.0,
        backoff_max_seconds=300.0,
        backoff_jitter_fraction=0.2,
    )
    live = LiveIngestionService(
        db_path=db_path,
        catalogue_path=cat_path,
        metadata_path=meta_path,
        providers={"celestrak": prov},
        groups=("stations",),
        scheduler_config=cfg,
        now_fn=lambda: clock[0],
        sync_json=False,
    )

    t1 = live.run_scheduler_tick(now=clock[0])
    assert t1["status"] == "FAILED_PRESERVED_LKG"
    st1 = live.get_scheduler_status(now=clock[0])
    assert st1["consecutive_failures"] == 1
    assert st1["current_cooldown"]["active"] is True
    bo1 = datetime.fromisoformat(st1["next_scheduled_check"].replace("Z", "+00:00"))
    delay1 = (bo1 - clock[0]).total_seconds()
    assert 60.0 <= delay1 <= 72.0

    # Too-early tick inside backoff window must skip cleanly
    clock[0] = clock[0] + timedelta(seconds=10)
    early = live.run_scheduler_tick(now=clock[0])
    assert early["executed"] is False
    assert early["status"] == "COOLDOWN_BACKOFF"

    # Advance past first backoff -> second failure doubles base to 120s (+<=20% jitter)
    clock[0] = bo1 + timedelta(seconds=1)
    t2 = live.run_scheduler_tick(now=clock[0])
    assert t2["status"] == "FAILED_PRESERVED_LKG"
    st2 = live.get_scheduler_status(now=clock[0])
    assert st2["consecutive_failures"] == 2
    bo2 = datetime.fromisoformat(st2["next_scheduled_check"].replace("Z", "+00:00"))
    delay2 = (bo2 - clock[0]).total_seconds()
    assert 120.0 <= delay2 <= 144.0

    # Bounded by backoff_max_seconds=300 on subsequent failure
    clock[0] = bo2 + timedelta(seconds=1)
    live.run_scheduler_tick(now=clock[0])
    st3 = live.get_scheduler_status(now=clock[0])
    bo3 = datetime.fromisoformat(st3["next_scheduled_check"].replace("Z", "+00:00"))
    delay3 = (bo3 - clock[0]).total_seconds()
    assert delay3 <= 300.0


def test_repeated_failures_pause_after_max_retries_and_recover(tmp_path: Path) -> None:
    db_path, cat_path, meta_path, _ = _seed_store_paths(tmp_path)
    clock = [BASE_NOW]
    prov = _ScriptedProvider()
    prov.handler = lambda *a, **kw: ProviderFetchResult(
        provider_id="celestrak",
        status="error",
        http_status=502,
        error="Upstream 502",
        fetched_at=utc_iso(clock[0]),
    )
    cfg = SchedulerConfig(
        enabled=True,
        refresh_interval_seconds=7200.0,
        max_retries=2,
        backoff_base_seconds=30.0,
        backoff_max_seconds=180.0,
        backoff_jitter_fraction=0.0,
    )
    live = LiveIngestionService(
        db_path=db_path,
        catalogue_path=cat_path,
        metadata_path=meta_path,
        providers={"celestrak": prov},
        groups=("stations",),
        scheduler_config=cfg,
        now_fn=lambda: clock[0],
        sync_json=False,
    )

    for _ in range(3):
        live.run_scheduler_tick(now=clock[0])
        st = live.get_scheduler_status(now=clock[0])
        clock[0] = datetime.fromisoformat(st["next_scheduled_check"].replace("Z", "+00:00")) + timedelta(seconds=1)

    paused = live.get_scheduler_status(now=clock[0] - timedelta(seconds=2))
    assert paused["consecutive_failures"] == 3
    assert paused["current_job_status"] == "RETRY_EXHAUSTED_PAUSED"

    # Now provider recovers!
    fresh_ep = clock[0] - timedelta(hours=1)
    prov.handler = lambda *a, **kw: ProviderFetchResult(
        provider_id="celestrak",
        status="ok",
        http_status=200,
        records=[_make_canon(25544, "ISS (ZARYA)", fresh_ep, clock[0])],
        fetched_at=utc_iso(clock[0]),
    )
    rec = live.run_scheduler_tick(now=clock[0])
    assert rec["executed"] is True
    assert rec["status"] == "SUCCEEDED"
    st_ok = live.get_scheduler_status(now=clock[0])
    assert st_ok["consecutive_failures"] == 0
    assert st_ok["current_cooldown"]["active"] is False


def test_http_403_and_retry_after_set_cooldown_and_preserve_lkg(tmp_path: Path) -> None:
    db_path, cat_path, meta_path, _ = _seed_store_paths(tmp_path, initial_epoch=BASE_NOW - timedelta(hours=30))
    clock = [BASE_NOW]
    prov = _ScriptedProvider()
    prov.handler = lambda *a, **kw: ProviderFetchResult(
        provider_id="celestrak",
        status="throttled",
        http_status=403,
        rate_limited=True,
        retry_after_seconds=7200.0,
        error="HTTP 403 rate limit policy",
        fetched_at=utc_iso(clock[0]),
        metadata={"group": "stations", "http_status": 403, "received": 0},
    )
    live = LiveIngestionService(
        db_path=db_path,
        catalogue_path=cat_path,
        metadata_path=meta_path,
        providers={"celestrak": prov},
        groups=("stations",),
        now_fn=lambda: clock[0],
        sync_json=False,
    )

    res = live.run_scheduler_tick(now=clock[0])
    assert res["status"] == "FAILED_PRESERVED_LKG"
    assert len(live.store.get_active_records()) == 1  # LKG preserved!

    st = live.get_scheduler_status(now=clock[0])
    assert st["current_cooldown"]["active"] is True
    assert st["current_cooldown"]["remaining_seconds"] >= 7199

    # Subsequent poll 30 min later must NOT hit provider due to cooldown
    clock[0] = BASE_NOW + timedelta(minutes=30)
    calls_before = len(prov.calls)
    blocked = live.run_scheduler_tick(now=clock[0])
    assert blocked["executed"] is False
    assert blocked["status"] == "COOLDOWN_BACKOFF"
    assert len(prov.calls) == calls_before


def test_unchanged_epoch_updates_fetch_timestamp_not_element_update(tmp_path: Path) -> None:
    old_ep = BASE_NOW - timedelta(hours=30)
    db_path, cat_path, meta_path, _ = _seed_store_paths(tmp_path, initial_epoch=old_ep)
    clock = [BASE_NOW]
    prov = _ScriptedProvider()
    # First tick returns identical epoch -> 0 element updates
    prov.handler = lambda *a, **kw: ProviderFetchResult(
        provider_id="celestrak",
        status="ok",
        http_status=200,
        records=[_make_canon(25544, "ISS (ZARYA)", old_ep, clock[0])],
        fetched_at=utc_iso(clock[0]),
        metadata={"group": "stations", "received": 1},
    )
    live = LiveIngestionService(
        db_path=db_path,
        catalogue_path=cat_path,
        metadata_path=meta_path,
        providers={"celestrak": prov},
        groups=("stations",),
        now_fn=lambda: clock[0],
        sync_json=False,
    )

    r = live.run_scheduler_tick(now=clock[0])
    assert r["executed"] is True
    assert r["refresh_result"]["updated_count"] == 0

    st = live.get_scheduler_status(now=clock[0])
    assert st["last_successful_fetch"] == utc_iso(clock[0])
    assert st["last_successful_element_update"] is None
    assert st["counts"]["updated"] == 0
    assert st["freshness_distribution"]["stale"] == 1
    assert st["freshness_distribution"]["fresh"] == 0
    # Epoch itself stayed old_ep (was NEVER overwritten with fetch timestamp)
    rec = live.store.get_satellite(25544)
    assert rec["EPOCH"].startswith("2026-12-24T06:00:00")


def test_restart_restores_persisted_scheduler_state_and_cooldown(tmp_path: Path) -> None:
    db_path, cat_path, meta_path, _ = _seed_store_paths(tmp_path)
    clock = [BASE_NOW]
    prov1 = _ScriptedProvider()
    prov1.handler = lambda *a, **kw: ProviderFetchResult(
        provider_id="celestrak",
        status="error",
        http_status=503,
        retry_after_seconds=3600.0,
        error="Temporary 503",
        fetched_at=utc_iso(clock[0]),
    )
    w1 = LiveIngestionService(
        db_path=db_path,
        catalogue_path=cat_path,
        metadata_path=meta_path,
        providers={"celestrak": prov1},
        groups=("stations",),
        worker_id="worker-before-restart",
        now_fn=lambda: clock[0],
        sync_json=False,
    )
    w1.run_scheduler_tick(now=clock[0])
    saved_next = w1.get_scheduler_status(now=clock[0])["next_scheduled_check"]
    w1.stop_scheduler()

    # Simulate process restart with new worker_id sharing same SQLite DB
    clock[0] = BASE_NOW + timedelta(minutes=5)
    prov2 = _ScriptedProvider()
    prov2.handler = lambda *a, **kw: pytest.fail("Should respect persisted cooldown after restart")
    w2 = LiveIngestionService(
        db_path=db_path,
        catalogue_path=cat_path,
        metadata_path=meta_path,
        providers={"celestrak": prov2},
        groups=("stations",),
        worker_id="worker-after-restart",
        now_fn=lambda: clock[0],
        sync_json=False,
    )
    st2 = w2.get_scheduler_status(now=clock[0])
    assert st2["consecutive_failures"] == 1
    assert st2["current_cooldown"]["active"] is True
    assert st2["next_scheduled_check"] == saved_next

    res = w2.run_scheduler_tick(now=clock[0])
    assert res["executed"] is False
    assert res["status"] == "COOLDOWN_BACKOFF"
    assert len(prov2.calls) == 0


def test_runtime_server_lifespan_scheduler_endpoints_and_clean_shutdown(tmp_path: Path) -> None:
    real_now = datetime.now(timezone.utc).replace(microsecond=0)
    db_path, cat_path, meta_path, ev_path = _seed_store_paths(
        tmp_path,
        initial_epoch=real_now - timedelta(hours=36),
        anchor_now=real_now,
    )
    new_epoch = real_now - timedelta(hours=1)
    call_event = threading.Event()
    prov = _ScriptedProvider()

    def _handler(kind, target, now=None):
        now_dt = now or datetime.now(timezone.utc)
        call_event.set()
        return ProviderFetchResult(
            provider_id="celestrak",
            status="ok",
            http_status=200,
            records=[
                _make_canon(25544, "ISS (ZARYA)", new_epoch, now_dt),
                _make_canon(48274, "CSS (TIANHE)", new_epoch, now_dt),
            ],
            fetched_at=utc_iso(now_dt),
            metadata={"group": target, "received": 2},
        )

    prov.handler = _handler
    svc = SanjayaService(
        catalogue_path=cat_path,
        metadata_path=meta_path,
        events_path=ev_path,
        live_db_path=db_path,
        default_groups=("stations",),
        live_providers={"celestrak": prov},
        enable_scheduler=False,
    )
    svc.live_ingestion.scheduler_config = SchedulerConfig(
        enabled=True,
        refresh_interval_seconds=7200.0,
        poll_interval_seconds=0.25,
        startup_refresh_if_due=True,
        startup_delay_seconds=0.05,
    )
    svc.live_ingestion.poll_interval_seconds = 0.25
    svc.live_ingestion.start_scheduler()

    server = create_server(host="127.0.0.1", port=0, service=svc)
    port = server.server_address[1]
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()
    try:
        assert call_event.wait(timeout=4.0), "Background scheduler did not execute initial due tick"
        # Allow brief commit completion
        deadline = time.monotonic() + 2.0
        sched_payload: dict[str, Any] = {}
        while time.monotonic() < deadline:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("GET", "/api/catalogue/scheduler")
            resp = conn.getresponse()
            sched_payload = json.loads(resp.read().decode("utf-8"))
            conn.close()
            if sched_payload.get("last_successful_element_update"):
                break
            time.sleep(0.05)

        assert sched_payload["scheduler_enabled"] is True
        assert sched_payload["scheduler_running"] is True
        assert sched_payload["last_successful_element_update"] is not None
        assert sched_payload["counts"]["updated"] == 2
        assert sched_payload["freshness_distribution"]["fresh"] == 2

        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/api/catalogue/status")
        cat_status = json.loads(conn.getresponse().read().decode("utf-8"))
        conn.close()
        assert cat_status["scheduler_running"] is True
        assert cat_status["scheduler"]["counts"]["updated"] == 2

        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/api/state")
        state_payload = json.loads(conn.getresponse().read().decode("utf-8"))
        conn.close()
        assert {int(r["NORAD_CAT_ID"]) for r in state_payload["catalogue"]} == {25544, 48274}
    finally:
        server.shutdown()
        server.server_close()
        svc.stop()

    assert svc.live_ingestion.get_scheduler_status()["scheduler_running"] is False
    assert svc.live_ingestion.store.get_lease("live_scheduler_leader") is None


def _make_failover_worker(
    tmp_path: Path,
    *,
    worker_id: str,
    provider: _ScriptedProvider,
    clock_fn: Any,
    lease_ttl_seconds: float = 180.0,
    poll_interval_seconds: float = 0.2,
    startup_delay_seconds: float = 0.02,
) -> LiveIngestionService:
    return LiveIngestionService(
        db_path=tmp_path / "live_cat.db",
        catalogue_path=tmp_path / "omm_catalogue.json",
        metadata_path=tmp_path / "omm_metadata.json",
        providers={"celestrak": provider},
        groups=("stations",),
        worker_id=worker_id,
        scheduler_config=SchedulerConfig(
            enabled=True,
            refresh_interval_seconds=7200.0,
            poll_interval_seconds=poll_interval_seconds,
            startup_refresh_if_due=True,
            startup_delay_seconds=startup_delay_seconds,
            lease_ttl_seconds=lease_ttl_seconds,
        ),
        poll_interval_seconds=poll_interval_seconds,
        now_fn=clock_fn,
        sync_json=False,
    )


def test_standby_worker_starts_thread_idempotently_and_fails_over_on_release_or_expiry(tmp_path: Path) -> None:
    _seed_store_paths(tmp_path, initial_epoch=BASE_NOW - timedelta(hours=36))
    clock = [BASE_NOW]
    p1 = _ScriptedProvider()
    p2 = _ScriptedProvider()
    p2_called = threading.Event()

    def _ok_handler(prov_tag: str):
        def _inner(kind, target, now=None):
            if prov_tag == "p2":
                p2_called.set()
            return ProviderFetchResult(
                provider_id="celestrak",
                status="not_modified",
                http_status=304,
                not_modified=True,
                fetched_at=utc_iso(clock[0]),
            )

        return _inner

    p1.handler = _ok_handler("p1")
    p2.handler = _ok_handler("p2")

    w1 = _make_failover_worker(
        tmp_path,
        worker_id="worker-leader",
        provider=p1,
        clock_fn=lambda: clock[0],
        lease_ttl_seconds=60.0,
        startup_delay_seconds=5.0,
    )
    w2 = _make_failover_worker(
        tmp_path,
        worker_id="worker-standby",
        provider=p2,
        clock_fn=lambda: clock[0],
        lease_ttl_seconds=60.0,
        poll_interval_seconds=0.2,
        startup_delay_seconds=0.02,
    )

    try:
        # 1. Free lease startup succeeds and prevents duplicate threads on same instance.
        assert w1.start_scheduler() is True
        first_thread = w1._scheduler_thread
        assert first_thread is not None and first_thread.is_alive()
        assert w1.start_scheduler() is False
        assert w1._scheduler_thread is first_thread
        st1 = w1.get_scheduler_status(now=clock[0])
        assert st1["scheduler_running"] is True
        assert st1["is_leader"] is True

        # 2 & 3. Standby starts polling thread while lease is held, does not run ingestion, and shutdown preserves leader lease.
        assert w2.start_scheduler() is True
        standby_thread = w2._scheduler_thread
        assert standby_thread is not None and standby_thread.is_alive()
        assert w2.start_scheduler() is False
        assert w2._scheduler_thread is standby_thread
        st2 = w2.get_scheduler_status(now=clock[0])
        assert st2["scheduler_running"] is True
        assert st2["is_leader"] is False
        assert st2["leader_lease"]["owner_id"] == "worker-leader"

        assert not p2_called.wait(timeout=0.55)
        assert len(p2.calls) == 0

        # Standby shutdown releases only its own lease (leader remains intact).
        w2.stop_scheduler()
        assert w2.get_scheduler_status(now=clock[0])["scheduler_running"] is False
        lease_after_w2_stop = w1.store.get_lease("live_scheduler_leader", now=clock[0])
        assert lease_after_w2_stop is not None and lease_after_w2_stop["owner_id"] == "worker-leader"

        # 4. Restart standby, then leader exits & releases lease -> standby promotes cleanly and runs refresh.
        assert w2.start_scheduler() is True
        w1.stop_scheduler()
        assert w2.store.get_lease("live_scheduler_leader", now=clock[0]) is None
        assert p2_called.wait(timeout=3.0), "Standby worker did not take over leadership after leader shutdown"

        st2_promoted = w2.get_scheduler_status(now=clock[0])
        assert st2_promoted["is_leader"] is True
        assert len(p2.calls) == 1

        # 5. Simulate dead/expired leader lease -> w1 reclaims leadership automatically once expired.
        w2.stop_scheduler()
        w1.store.try_acquire_lease(
            "live_scheduler_leader",
            "dead-worker",
            ttl_seconds=15.0,
            now=clock[0] - timedelta(seconds=30),
        )
        clock[0] = clock[0] + timedelta(seconds=7205)
        p1_called = threading.Event()

        def _p1_reclaim(kind, target, now=None):
            p1_called.set()
            return ProviderFetchResult(
                provider_id="celestrak",
                status="not_modified",
                http_status=304,
                not_modified=True,
                fetched_at=utc_iso(clock[0]),
            )

        p1.handler = _p1_reclaim
        w1 = _make_failover_worker(
            tmp_path,
            worker_id="worker-reclaimer",
            provider=p1,
            clock_fn=lambda: clock[0],
            lease_ttl_seconds=60.0,
            poll_interval_seconds=0.2,
            startup_delay_seconds=0.02,
        )
        assert w1.start_scheduler() is True
        assert p1_called.wait(timeout=3.0), "Worker did not reclaim expired scheduler lease"
        assert w1.get_scheduler_status(now=clock[0])["is_leader"] is True
        w1.stop_scheduler()
        assert w1.store.get_lease("live_scheduler_leader", now=clock[0]) is None
    finally:
        w2.stop_scheduler()
        w1.stop_scheduler()


def test_two_concurrent_workers_never_execute_scheduled_refresh_simultaneously(tmp_path: Path) -> None:
    _seed_store_paths(tmp_path, initial_epoch=BASE_NOW - timedelta(hours=36))
    clock = [BASE_NOW]
    lock = threading.Lock()
    active_count = 0
    max_concurrent = 0
    total_executions = 0
    first_done = threading.Event()

    def _shared_handler(worker_name: str):
        def _inner(kind, target, now=None):
            nonlocal active_count, max_concurrent, total_executions
            with lock:
                active_count += 1
                max_concurrent = max(max_concurrent, active_count)
                total_executions += 1
            time.sleep(0.15)
            with lock:
                active_count -= 1
            first_done.set()
            return ProviderFetchResult(
                provider_id="celestrak",
                status="not_modified",
                http_status=304,
                not_modified=True,
                fetched_at=utc_iso(clock[0]),
            )

        return _inner

    p1 = _ScriptedProvider()
    p2 = _ScriptedProvider()
    p1.handler = _shared_handler("w1")
    p2.handler = _shared_handler("w2")

    w1 = _make_failover_worker(
        tmp_path,
        worker_id="worker-concurrent-1",
        provider=p1,
        clock_fn=lambda: clock[0],
        poll_interval_seconds=0.2,
        startup_delay_seconds=0.05,
    )
    w2 = _make_failover_worker(
        tmp_path,
        worker_id="worker-concurrent-2",
        provider=p2,
        clock_fn=lambda: clock[0],
        poll_interval_seconds=0.2,
        startup_delay_seconds=0.05,
    )

    try:
        assert w1.start_scheduler() is True
        assert w2.start_scheduler() is True
        assert first_done.wait(timeout=3.0), "Neither worker executed the due scheduled refresh"
        time.sleep(0.45)

        assert max_concurrent == 1
        assert total_executions == 1
        assert len(p1.calls) + len(p2.calls) == 1
    finally:
        w2.stop_scheduler()
        w1.stop_scheduler()


def _wait_until(condition: Any, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return bool(condition())


def test_fetch_longer_than_the_lease_ttl_is_not_duplicated(tmp_path: Path) -> None:
    _seed_store_paths(tmp_path, initial_epoch=BASE_NOW - timedelta(hours=36))
    clock = [BASE_NOW]
    entered, finish = threading.Event(), threading.Event()
    p1, p2 = _ScriptedProvider(), _ScriptedProvider()

    def _not_modified() -> ProviderFetchResult:
        return ProviderFetchResult(
            provider_id="celestrak", status="not_modified", http_status=304,
            not_modified=True, fetched_at=utc_iso(clock[0]),
        )

    def _slow(kind, target, now=None):
        entered.set()
        finish.wait(timeout=10.0)
        return _not_modified()

    p1.handler = _slow
    p2.handler = lambda kind, target, now=None: _not_modified()
    w1 = _make_failover_worker(tmp_path, worker_id="worker-slow", provider=p1, clock_fn=lambda: clock[0])
    w2 = _make_failover_worker(tmp_path, worker_id="worker-other", provider=p2, clock_fn=lambda: clock[0])
    w1.lease_heartbeat_seconds = 0.05

    def _expires(name: str) -> str:
        return (w2.store.get_lease(name, now=clock[0]) or {}).get("expires_at", "")

    fetch = threading.Thread(target=w1.run_scheduler_tick)
    fetch.start()
    try:
        assert entered.wait(timeout=3.0)
        # Still inside the original 180 s; a live worker must push both leases forward.
        clock[0] = BASE_NOW + timedelta(seconds=150)
        renewed = utc_iso(BASE_NOW + timedelta(seconds=330))
        assert _wait_until(lambda: _expires("live_scheduler_leader") >= renewed)
        assert _wait_until(lambda: _expires("job:catalogue") >= renewed)

        clock[0] = BASE_NOW + timedelta(seconds=200)
        assert w2.run_scheduler_tick()["status"] == "STANDBY_SECONDARY_WORKER"
        assert w2.refresh_catalogue(trigger_source="manual")["status"] == "SKIPPED_LOCKED"
        assert p2.calls == []

        # A leader lease released by shutdown stays released; the job stays locked.
        assert w1.store.release_lease("live_scheduler_leader", w1.worker_id)
        clock[0] = BASE_NOW + timedelta(seconds=300)
        assert _wait_until(lambda: _expires("job:catalogue") >= utc_iso(BASE_NOW + timedelta(seconds=480)))
        assert w2.store.get_lease("live_scheduler_leader", now=clock[0]) is None
    finally:
        finish.set()
        fetch.join(timeout=10.0)

    # Once the job ends the heartbeat stops and the job lock is free.
    assert w2.store.get_lease("job:catalogue", now=clock[0]) is None
    assert _wait_until(lambda: not any(t.name.startswith("sanjaya-lease-") and t.is_alive() for t in threading.enumerate()))
