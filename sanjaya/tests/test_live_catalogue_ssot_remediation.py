"""Regression tests for Live Catalogue Single Source of Truth (SSOT) remediation.

Reproduces and verifies fixes for:
1. Split-store desync (SQLite updated while SanjayaService/Object Catalogue stays frozen on JSON)
2. Async refresh finishing without in-memory sync / Satrec rebuild
3. Legacy POST /api/refresh bypassing unified LiveIngestionService pipeline
4. JSON export compatibility snapshot matching canonical SQLite store
5. Failed refresh preserving last-known-good records across SQLite, memory, and JSON
6. Consistent freshness counts & UNKNOWN epoch preservation across /api/status, /api/state, /api/catalogue/status
"""

from __future__ import annotations

import http.client
import json
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

from backend.ingestion.live_benchmark import _sample_omm
from backend.ingestion.live_infrastructure import (
    CircuitBreakerState,
    FRESHNESS_UNKNOWN,
    FreshnessEngine,
    LiveCatalogueStore,
    LiveIngestionService,
    ProviderFetchResult,
    normalize_and_validate_record,
    utc_iso,
)
from backend.main import SanjayaService, make_handler

NOW = datetime.now(timezone.utc).replace(microsecond=0)


class _ScriptedProvider:
    def __init__(self, provider_id="celestrak", display_name="CelesTrak GP", min_interval_seconds=7200):
        self.provider_id = provider_id
        self.display_name = display_name
        self.min_interval_seconds = min_interval_seconds
        self.circuit_breaker = CircuitBreakerState(failure_threshold=3, cooldown_seconds=60.0)
        self.handler = None
        self.calls = 0

    def is_configured(self):
        return True

    def fetch_group(self, group, *, now=None, etag=None, last_modified=None):
        self.calls += 1
        return self.handler("group", group, now=now)

    def fetch_satellites(self, norad_ids, *, now=None, etag=None, last_modified=None):
        self.calls += 1
        return self.handler("sat", norad_ids, now=now)


def _write_frozen_json_catalogue(tmp_path: Path, records: list[dict[str, Any]], ts: datetime):
    cat_path = tmp_path / "omm_catalogue.json"
    meta_path = tmp_path / "omm_metadata.json"
    ev_path = tmp_path / "conjunction_events.json"
    cat_path.write_text(json.dumps(records), encoding="utf-8")
    meta_path.write_text(
        json.dumps({
            "timestamp": utc_iso(ts),
            "last_refresh_attempt_utc": utc_iso(ts),
            "refreshed_from_network": True,
            "source": "celestrak",
            "groups": ["stations"],
            "group_statuses": [
                {"group": "stations", "valid": len(records), "http_status": 200, "last_success_utc": utc_iso(ts)}
            ],
            "data_epoch_range": {"earliest": records[0]["EPOCH"], "latest": records[-1]["EPOCH"]},
        }),
        encoding="utf-8",
    )
    ev_path.write_text(json.dumps({"metadata": {"generation_timestamp": utc_iso(ts)}, "events": []}), encoding="utf-8")
    return cat_path, meta_path, ev_path


def test_sqlite_updated_overrides_frozen_json_in_sanjaya_service(tmp_path):
    old_ts = NOW - timedelta(days=15)
    new_epoch_dt = NOW - timedelta(hours=6)

    stale_rec = _sample_omm(25544, "ISS (ZARYA)", epoch_dt=old_ts - timedelta(hours=4))
    fresh_rec = _sample_omm(25544, "ISS (ZARYA)", epoch_dt=new_epoch_dt)
    extra_rec = _sample_omm(49044, "ISS (NAUKA)", epoch_dt=new_epoch_dt)

    cat_path, meta_path, ev_path = _write_frozen_json_catalogue(tmp_path, [stale_rec], old_ts)
    db_path = tmp_path / "sanjaya_live_catalogue.db"
    store = LiveCatalogueStore(db_path=db_path)
    c1, _ = normalize_and_validate_record(fresh_rec, source_provider="celestrak", fetched_at=NOW, source_group="stations")
    c2, _ = normalize_and_validate_record(extra_rec, source_provider="celestrak", fetched_at=NOW, source_group="stations")
    assert c1 and c2
    store.upsert_active_records([(c1, None), (c2, None)], now_iso=utc_iso(NOW))

    svc = SanjayaService(
        catalogue_path=cat_path,
        metadata_path=meta_path,
        events_path=ev_path,
        live_db_path=db_path,
        default_groups=("stations",),
    )

    # Canonical store has 2 updated records; SanjayaService must load from SQLite, not frozen Dec-09 JSON
    assert len(svc.catalogue) == 2
    iss_mem = next(r for r in svc.catalogue if int(r["NORAD_CAT_ID"]) == 25544)
    assert iss_mem["EPOCH"].startswith(new_epoch_dt.strftime("%Y-%m-%dT%H:%M"))
    assert iss_mem.get("ELEMENT_VERSION") == 1
    assert iss_mem.get("SOURCE_PROVIDER") == "celestrak"
    assert iss_mem.get("CONTENT_CHECKSUM")

    # Freshness reflects canonical store instead of 360h frozen JSON
    fresh_summary = svc.compute_freshness(NOW)
    assert fresh_summary["record_count"] == 2
    assert fresh_summary["object_freshness_counts"]["fresh"] == 2
    assert fresh_summary["orbital_element_epoch"]["latest_age_hours"] < 12.0


def test_async_refresh_synchronizes_in_memory_state_and_json_on_completion(tmp_path):
    old_ts = NOW - timedelta(days=5)
    stale_rec = _sample_omm(25544, "ISS (ZARYA)", epoch_dt=old_ts)
    cat_path, meta_path, ev_path = _write_frozen_json_catalogue(tmp_path, [stale_rec], old_ts)
    db_path = tmp_path / "sanjaya_live_catalogue.db"

    updated_epoch_dt = NOW - timedelta(hours=3)
    prov = _ScriptedProvider(min_interval_seconds=0)

    def handler(kind, target, now=None):
        time.sleep(0.15)  # force ACCEPTED_ASYNC initial return
        now_dt = now or datetime.now(timezone.utc)
        rec = _sample_omm(25544, "ISS (ZARYA)", epoch_dt=updated_epoch_dt)
        rec2 = _sample_omm(43683, "BEIDOU-3 G1 (C04)", epoch_dt=updated_epoch_dt)
        r1, _ = normalize_and_validate_record(rec, source_provider="celestrak", fetched_at=now_dt, source_group="stations")
        r2, _ = normalize_and_validate_record(rec2, source_provider="celestrak", fetched_at=now_dt, source_group="stations")
        return ProviderFetchResult(provider_id="celestrak", status="ok", records=[r1, r2], fetched_at=utc_iso(now_dt), metadata={"received": 2})

    prov.handler = handler
    svc = SanjayaService(
        catalogue_path=cat_path,
        metadata_path=meta_path,
        events_path=ev_path,
        live_db_path=db_path,
        live_providers={"celestrak": prov},
        default_groups=("stations",),
    )
    svc.live_ingestion.enforce_provider_intervals = False
    svc.live_ingestion.manual_cooldown_seconds = 0.0

    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(svc, project_root=Path(__file__).resolve().parents[1]))
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        conn.request("POST", "/api/catalogue/refresh", body=json.dumps({"async": True}), headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        init_payload = json.loads(resp.read().decode("utf-8"))
        conn.close()
        assert resp.status == 202
        assert init_payload["status"] == "ACCEPTED_ASYNC"

        # Poll until async job completes
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if not svc.live_ingestion._active_jobs and len(svc.catalogue) == 2:
                break
            time.sleep(0.05)

        assert len(svc.catalogue) == 2
        assert 43683 in svc._satrec_cache
        # JSON export snapshot must also reflect committed SQLite records
        json_exported = json.loads(cat_path.read_text(encoding="utf-8"))
        assert {int(r["NORAD_CAT_ID"]) for r in json_exported} == {25544, 43683}
    finally:
        svc.stop()
        server.shutdown()
        server.server_close()


def test_legacy_post_refresh_uses_unified_ingestion_and_failed_refresh_preserves_lkg(tmp_path):
    old_ts = NOW - timedelta(days=3)
    stale_rec = _sample_omm(25544, "ISS (ZARYA)", epoch_dt=old_ts)
    cat_path, meta_path, ev_path = _write_frozen_json_catalogue(tmp_path, [stale_rec], old_ts)
    db_path = tmp_path / "sanjaya_live_catalogue.db"

    mode = ["ok"]
    updated_ep = NOW - timedelta(hours=2)
    prov = _ScriptedProvider(min_interval_seconds=0)

    def handler(kind, target, now=None):
        now_dt = now or datetime.now(timezone.utc)
        if mode[0] == "ok":
            rec = _sample_omm(25544, "ISS (ZARYA)", epoch_dt=updated_ep)
            c, _ = normalize_and_validate_record(rec, source_provider="celestrak", fetched_at=now_dt, source_group="stations")
            return ProviderFetchResult(provider_id="celestrak", status="ok", records=[c], fetched_at=utc_iso(now_dt), metadata={"received": 1})
        return ProviderFetchResult(provider_id="celestrak", status="error", http_status=503, error="Simulated 503 outage", fetched_at=utc_iso(now_dt))

    prov.handler = handler
    svc = SanjayaService(
        catalogue_path=cat_path,
        metadata_path=meta_path,
        events_path=ev_path,
        live_db_path=db_path,
        live_providers={"celestrak": prov},
        default_groups=("stations",),
    )
    svc.live_ingestion.enforce_provider_intervals = False
    svc.live_ingestion.manual_cooldown_seconds = 0.0

    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(svc, project_root=Path(__file__).resolve().parents[1]))
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        def post(path, body):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request("POST", path, body=json.dumps(body), headers={"Content-Type": "application/json"})
            r = conn.getresponse()
            data = json.loads(r.read().decode("utf-8"))
            conn.close()
            return r.status, data

        def get(path):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request("GET", path)
            r = conn.getresponse()
            data = json.loads(r.read().decode("utf-8"))
            conn.close()
            return r.status, data

        # 1. Legacy /api/refresh must invoke unified LiveIngestionService pipeline
        st_code, ref_res = post("/api/refresh", {"run_screening": False})
        assert st_code == 200
        assert ref_res["refreshed"] is True
        assert ref_res["job_id"].startswith("job-")
        assert ref_res["valid_count"] == 1
        assert ref_res["updated_count"] == 1
        assert len(svc.live_ingestion.store.get_jobs()) == 1

        # Freshness consistent across /api/status and /api/catalogue/status
        _, legacy_st = get("/api/status")
        _, live_st = get("/api/catalogue/status")
        assert legacy_st["freshness"]["record_count"] == live_st["summary"]["total_records"] == 1
        assert legacy_st["freshness"]["orbital_element_epoch"]["latest"] == live_st["summary"]["epoch_range"]["latest"]
        assert legacy_st["freshness"]["object_freshness_counts"]["fresh"] == 1
        assert live_st["summary"]["counts"]["fresh"] == 1

        # 2. Failed refresh preserves LKG in SQLite, memory, and JSON and reports elements NOT updated
        mode[0] = "fail"
        fail_code, fail_res = post("/api/refresh", {"run_screening": False})
        assert fail_code == 200
        assert fail_res["refreshed"] is False
        assert fail_res["updated_count"] == 0
        assert len(svc.catalogue) == 1
        assert len(svc.live_ingestion.store.get_active_records()) == 1
        assert len(json.loads(cat_path.read_text(encoding="utf-8"))) == 1
    finally:
        svc.stop()
        server.shutdown()
        server.server_close()


def test_unknown_epoch_never_classified_as_stale():
    engine = FreshnessEngine()
    ev = engine.evaluate_satellite({"NORAD_CAT_ID": 99999, "OBJECT_NAME": "BAD", "EPOCH": "NOT-AN-ISO-DATE"}, now=NOW)
    assert ev["freshness_status"] == FRESHNESS_UNKNOWN
    assert ev["epoch_age_hours"] is None
