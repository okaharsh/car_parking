"""Focused verification suite for SANJAYA Phase 6 Live Satellite Data Infrastructure.

All tests run strictly offline against temporary SQLite stores and mock/synthetic
HTTP providers — never calling external internet endpoints.
"""

from __future__ import annotations

import http.client
import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from backend.ingestion.live_benchmark import _make_tle_pair, _sample_omm, run_live_ingestion_benchmark
from backend.ingestion.live_infrastructure import (
    AVAILABILITY_STALE_USABLE,
    AVAILABILITY_SOURCE_UNAVAILABLE,
    CelesTrakProviderAdapter,
    CircuitBreakerState,
    FRESHNESS_AGING,
    FRESHNESS_FRESH,
    FRESHNESS_STALE,
    FRESHNESS_UNKNOWN,
    FreshnessEngine,
    FreshnessThresholds,
    LiveIngestionService,
    MultiSourceReconciler,
    ProviderFetchResult,
    RetryPolicy,
    SpaceTrackProviderAdapter,
    compare_tle_and_omm,
    normalize_and_validate_record,
    parse_tle_to_omm,
    redact_secrets,
    validate_tle_lines,
)
from backend.main import SanjayaService, make_handler

NOW = datetime(2026, 12, 24, 15, 0, 0, tzinfo=timezone.utc)


class _DummyResp:
    def __init__(self, status_code=200, json_data=None, text="", headers=None):
        self.status_code = status_code
        self._json = json_data
        self.text = text
        self.headers = headers or {}

    def json(self):
        return self._json

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _MockProv:
    def __init__(self, provider_id, display_name="Mock", min_interval_seconds=0, configured=True):
        self.provider_id = provider_id
        self.display_name = display_name
        self.min_interval_seconds = min_interval_seconds
        self._configured = configured
        self.circuit_breaker = CircuitBreakerState(failure_threshold=2, cooldown_seconds=60.0)
        self.on_group = None
        self.on_sat = None

    def is_configured(self):
        return self._configured

    def fetch_group(self, group, *, now=None, etag=None, last_modified=None):
        if self.on_group:
            return self.on_group(group, now=now, etag=etag, last_modified=last_modified)
        return ProviderFetchResult(provider_id=self.provider_id, status="ok")

    def fetch_satellites(self, norad_ids, *, now=None, etag=None, last_modified=None):
        if self.on_sat:
            return self.on_sat(norad_ids, now=now, etag=etag, last_modified=last_modified)
        return ProviderFetchResult(provider_id=self.provider_id, status="ok")


def test_tle_validation_parsing_and_omm_comparison():
    l1, l2 = _make_tle_pair(25544, bad_checksum=False)
    ok, errs = validate_tle_lines(l1, l2)
    assert ok and not errs

    bad1, bad2 = _make_tle_pair(25544, bad_checksum=True)
    ok_bad, errs_bad = validate_tle_lines(bad1, bad2)
    assert not ok_bad and any("checksum" in e.lower() for e in errs_bad)

    parsed, parse_errs = parse_tle_to_omm(l1, l2, object_name="ISS (ZARYA)")
    assert parsed is not None and not parse_errs
    assert parsed["NORAD_CAT_ID"] == 25544

    # Divergent OMM flags TLE-vs-OMM conflict explicitly instead of silently overwriting
    omm = _sample_omm(25544, epoch_dt=NOW - timedelta(hours=2), mean_motion=15.55)
    comp = compare_tle_and_omm(omm, l1, l2)
    assert comp["conflict"] is True
    assert "MEAN_MOTION" in comp["differences"]


def test_record_validation_rejects_nan_bounds_and_separates_timestamps():
    bad_ecc = _sample_omm(25544, eccentricity=1.2)
    canon_bad, errs_bad = normalize_and_validate_record(bad_ecc, source_provider="celestrak", fetched_at=NOW)
    assert canon_bad is None and any("ECCENTRICITY" in e for e in errs_bad)

    nan_rec = _sample_omm(25544)
    nan_rec["INCLINATION"] = float("nan")
    canon_nan, errs_nan = normalize_and_validate_record(nan_rec, source_provider="celestrak", fetched_at=NOW)
    assert canon_nan is None and len(errs_nan) > 0

    good = _sample_omm(25544, epoch_dt=NOW - timedelta(hours=4))
    canon, errs = normalize_and_validate_record(good, source_provider="celestrak", fetched_at=NOW, validated_at=NOW)
    assert canon is not None and not errs
    assert canon.published_at is None  # Never fabricated when source omits publish timestamp
    assert canon.epoch != canon.fetched_at
    assert canon.covariance_available is False
    assert canon.tle_covariance_fabricated is False
    assert len(canon.content_checksum) == 64 and len(canon.raw_checksum) == 64


def test_freshness_engine_separates_fetch_from_epoch():
    engine = FreshnessEngine(FreshnessThresholds(fresh_hours=12.0, aging_hours=24.0))

    # Fresh fetch (0h ago) of a 36h-old orbital epoch MUST be STALE, never FRESH
    stale_rec = _sample_omm(25544, epoch_dt=NOW - timedelta(hours=36))
    stale_rec["FETCHED_AT"] = NOW.isoformat().replace("+00:00", "Z")
    res_stale = engine.evaluate_satellite(stale_rec, now=NOW)
    assert res_stale["freshness_status"] == FRESHNESS_STALE
    assert res_stale["availability_status"] == AVAILABILITY_STALE_USABLE
    assert res_stale["newly_fetched_but_stale_epoch"] is True
    assert res_stale["fetch_age_hours"] == 0.0
    assert res_stale["epoch_age_hours"] == 36.0
    assert res_stale["publication_age_hours"] is None

    aging_rec = _sample_omm(25544, epoch_dt=NOW - timedelta(hours=18))
    aging_rec["FETCHED_AT"] = NOW.isoformat().replace("+00:00", "Z")
    assert engine.evaluate_satellite(aging_rec, now=NOW)["freshness_status"] == FRESHNESS_AGING

    fresh_rec = _sample_omm(25544, epoch_dt=NOW - timedelta(hours=3))
    fresh_rec["FETCHED_AT"] = NOW.isoformat().replace("+00:00", "Z")
    assert engine.evaluate_satellite(fresh_rec, now=NOW)["freshness_status"] == FRESHNESS_FRESH

    # Missing record with unavailable source
    missing_eval = engine.evaluate_satellite(None, now=NOW, source_status={"status": "error"})
    assert missing_eval["freshness_status"] == FRESHNESS_UNKNOWN
    assert missing_eval["availability_status"] == AVAILABILITY_SOURCE_UNAVAILABLE


def test_reconciler_selects_authoritative_without_blending():
    reconciler = MultiSourceReconciler(provider_priority=("space-track", "celestrak", "cached"))
    ep = NOW - timedelta(hours=2)
    c1, _ = normalize_and_validate_record(_sample_omm(25544, epoch_dt=ep, mean_motion=15.4900), source_provider="celestrak", fetched_at=NOW, source_group="stations")
    c2, _ = normalize_and_validate_record(_sample_omm(25544, epoch_dt=ep, mean_motion=15.5300), source_provider="space-track", fetched_at=NOW, source_group="gp")
    assert c1 and c2
    winner, conflict = reconciler.reconcile([c1, c2])
    assert winner is not None
    assert winner.source_provider == "space-track"
    assert winner.normalized_record["MEAN_MOTION"] == pytest.approx(15.5300)  # Exact single source, no averaging
    assert sorted(winner.normalized_record["SOURCE_GROUPS"]) == ["gp", "stations"]
    assert conflict is not None and "MEAN_MOTION" in conflict["divergent_fields"]


def test_service_persistence_lkg_rate_limit_and_secret_redaction(tmp_path, monkeypatch):
    monkeypatch.setenv("SPACETRACK_PASSWORD", "super_secret_pw_123")
    assert "super_secret_pw_123" not in redact_secrets("Auth failure using super_secret_pw_123")

    phase = ["ok1"]
    p = _MockProv("celestrak", "CelesTrak")

    def on_group(g, now=None, etag=None, **kw):
        now_dt = now or NOW
        if phase[0] == "ok1":
            r, _ = normalize_and_validate_record(_sample_omm(25544, epoch_dt=now_dt - timedelta(hours=4)), source_provider="celestrak", fetched_at=now_dt, source_group=g)
            return ProviderFetchResult(provider_id="celestrak", status="ok", records=[r], etag='"e1"', fetched_at=now_dt.isoformat().replace("+00:00", "Z"))
        if phase[0] == "ok2":
            r, _ = normalize_and_validate_record(_sample_omm(25544, epoch_dt=now_dt - timedelta(minutes=30)), source_provider="celestrak", fetched_at=now_dt, source_group=g)
            return ProviderFetchResult(provider_id="celestrak", status="ok", records=[r], etag='"e2"', fetched_at=now_dt.isoformat().replace("+00:00", "Z"))
        return ProviderFetchResult(provider_id="celestrak", status="error", http_status=503, error="Simulated upstream outage", fetched_at=now_dt.isoformat().replace("+00:00", "Z"))

    p.on_group = on_group
    st = SpaceTrackProviderAdapter()  # unconfigured -> safe mode
    assert not st.is_configured()

    svc = LiveIngestionService(
        db_path=tmp_path / "live.db",
        catalogue_path=tmp_path / "cat.json",
        metadata_path=tmp_path / "meta.json",
        providers={"celestrak": p, "space-track": st},
        groups=("stations",),
        enforce_provider_intervals=False,
        manual_cooldown_seconds=0.0,
    )
    res1 = svc.refresh_catalogue(now=NOW - timedelta(hours=2))
    assert res1["status"] == "SUCCEEDED" and res1["inserted_versions"] == 1

    phase[0] = "ok2"
    res2 = svc.refresh_catalogue(now=NOW)
    assert res2["inserted_versions"] == 1

    phase[0] = "outage"
    res3 = svc.refresh_catalogue(now=NOW + timedelta(hours=1))
    assert res3["status"] == "FAILED_PRESERVED_LKG"
    assert len(svc.store.get_active_records()) == 1

    # Restart simulation reads history intact from disk SQLite
    svc_restarted = LiveIngestionService(
        db_path=tmp_path / "live.db",
        catalogue_path=tmp_path / "cat.json",
        metadata_path=tmp_path / "meta.json",
        providers={"celestrak": p, "space-track": st},
        groups=("stations",),
    )
    hist = svc_restarted.store.get_satellite_history(25544)
    assert [h["version_number"] for h in hist] == [2, 1]


def test_http_api_endpoints_and_scheduler_lifecycle(tmp_path):
    rec = _sample_omm(30802, "METEOR 1-29 DEB", epoch_dt=NOW - timedelta(hours=30))
    cat_path = tmp_path / "cat.json"
    meta_path = tmp_path / "meta.json"
    events_path = tmp_path / "events.json"
    cat_path.write_text(json.dumps([rec]), encoding="utf-8")
    meta_path.write_text(json.dumps({"timestamp": NOW.isoformat().replace("+00:00", "Z"), "group_statuses": [], "data_epoch_range": {"earliest": rec["EPOCH"], "latest": rec["EPOCH"]}}), encoding="utf-8")
    events_path.write_text(json.dumps({"metadata": {}, "events": []}), encoding="utf-8")

    mock_ct = _MockProv("celestrak", "CelesTrak", min_interval_seconds=7200)
    mock_ct.on_sat = lambda ids, now=None, **kw: ProviderFetchResult(
        provider_id="celestrak",
        status="ok",
        records=[normalize_and_validate_record(_sample_omm(ids[0], "METEOR 1-29 DEB", epoch_dt=datetime.now(timezone.utc) - timedelta(hours=1)), source_provider="celestrak", fetched_at=datetime.now(timezone.utc))[0]],
    )
    mock_st = _MockProv("space-track", "Space-Track", min_interval_seconds=3600, configured=False)

    svc = SanjayaService(
        catalogue_path=cat_path,
        metadata_path=meta_path,
        events_path=events_path,
        live_db_path=tmp_path / "live.db",
        live_providers={"celestrak": mock_ct, "space-track": mock_st},
        enable_scheduler=False,
    )
    # Tight cooldown test config on HTTP call
    svc.live_ingestion.manual_cooldown_seconds = 0.0
    svc.live_ingestion.enforce_provider_intervals = False

    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(svc, project_root=Path(__file__).resolve().parents[1]))
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()

    try:
        def req(method, url, body=None):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            headers = {"Content-Type": "application/json"} if body is not None else {}
            conn.request(method, url, body=json.dumps(body) if body is not None else None, headers=headers)
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8")
            conn.close()
            return resp.status, json.loads(raw)

        st_code, st_data = req("GET", "/api/catalogue/status")
        assert st_code == 200 and st_data["summary"]["total_records"] == 1

        h_code, _ = req("GET", "/api/catalogue/health")
        assert h_code == 200

        # Downstream freshness policy flag when requesting strict 12h freshness on 30h-old epoch
        fr_code, fr_data = req("GET", "/api/catalogue/freshness/30802?max_freshness_hours=12")
        assert fr_code == 200 and fr_data["stale_mode"] is True and fr_data["max_freshness_violated"] is True
        assert fr_data["covariance_available"] is False

        bad_code, _ = req("GET", "/api/catalogue/freshness/not_an_int")
        assert bad_code == 400

        sats_code, sats_data = req("GET", "/api/catalogue/satellites?limit=10&sort_by=norad&sort_dir=asc")
        assert sats_code == 200 and sats_data["total"] == 1

        ref_code, ref_data = req("POST", "/api/catalogue/refresh/30802", {})
        assert ref_code == 200 and ref_data["status"] == "SUCCEEDED"

        hist_code, hist_data = req("GET", "/api/catalogue/satellites/30802/history")
        assert hist_code == 200 and hist_data["count"] >= 2

        prov_code, prov_data = req("GET", "/api/catalogue/providers")
        assert prov_code == 200 and len(prov_data["providers"]) == 2

        jobs_code, jobs_data = req("GET", "/api/catalogue/jobs")
        assert jobs_code == 200 and len(jobs_data["jobs"]) >= 1

        bad_post, _ = req("POST", "/api/catalogue/refresh", {"unknown_key": 123})
        assert bad_post == 400

        # Scheduler clean start & stop without hanging threads
        assert svc.live_ingestion.start_scheduler() is True
        assert svc.live_ingestion.start_scheduler() is False
        svc.stop()
        assert svc.live_ingestion._started is False
    finally:
        svc.stop()
        server.shutdown()
        server.server_close()


def test_deterministic_15_scenario_benchmark():
    report = run_live_ingestion_benchmark()
    assert report["provenance"] == "EVALUATION"
    assert report["benchmark_mode"] == "SIMULATED_MOCK_PROVIDERS"
    assert report["network_calls_executed"] == 0
    assert report["total_scenarios"] == 15
    assert report["passed_count"] == 15
    assert report["all_passed"] is True


def test_default_thresholds_give_the_same_answer_as_the_catalogue_screens():
    """Live Data must classify an epoch age the way Home and Conjunction Watch do."""
    from backend.main import _classify_freshness_age

    engine = FreshnessEngine(FreshnessThresholds())
    for age in (0.0, 12.5, 20.7, 24.0, 30.0, 47.9, 48.0, 72.0):
        epoch = (NOW - timedelta(hours=age)).isoformat().replace("+00:00", "Z")
        label, _ = engine.classify_epoch_age(epoch, now=NOW)
        assert label == _classify_freshness_age(age), age
