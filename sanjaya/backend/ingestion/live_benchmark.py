"""Deterministic 15-scenario evaluation benchmark for Phase 6 Live Satellite Data Infrastructure.

Uses strictly mocked / synthetic provider responses and isolated temporary SQLite databases.
NEVER performs live internet requests and NEVER claims mock benchmark results as live telemetry.
"""

from __future__ import annotations

import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from backend.ingestion.live_infrastructure import (
    CelesTrakProviderAdapter,
    CircuitBreakerState,
    FRESHNESS_FRESH,
    FRESHNESS_STALE,
    LiveIngestionService,
    ProviderFetchResult,
    RetryPolicy,
    SpaceTrackProviderAdapter,
    normalize_and_validate_record,
    tle_line_checksum,
    utc_iso,
)

BENCHMARK_BASE_TIME = datetime(2026, 12, 24, 12, 0, 0, tzinfo=timezone.utc)


def _sample_omm(
    norad: int = 25544,
    name: str = "ISS (ZARYA)",
    epoch_dt: datetime | None = None,
    mean_motion: float = 15.495,
    inclination: float = 51.6416,
    eccentricity: float = 0.00051,
) -> dict[str, Any]:
    ep = (epoch_dt or (BENCHMARK_BASE_TIME - timedelta(hours=2))).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")
    return {
        "OBJECT_NAME": name,
        "OBJECT_ID": "1998-067A" if norad == 25544 else f"2020-{norad % 1000:03d}A",
        "EPOCH": ep,
        "MEAN_MOTION": mean_motion,
        "ECCENTRICITY": eccentricity,
        "INCLINATION": inclination,
        "RA_OF_ASC_NODE": 120.25,
        "ARG_OF_PERICENTER": 45.12,
        "MEAN_ANOMALY": 300.5,
        "EPHEMERIS_TYPE": 0,
        "CLASSIFICATION_TYPE": "U",
        "NORAD_CAT_ID": norad,
        "ELEMENT_SET_NO": 999,
        "REV_AT_EPOCH": 42000,
        "BSTAR": 0.00012,
        "MEAN_MOTION_DOT": 0.00005,
        "MEAN_MOTION_DDOT": 0.0,
    }


def _make_tle_pair(norad: int = 25544, bad_checksum: bool = False) -> tuple[str, str]:
    l1_body = f"1 {norad:05d}U 98067A   26358.41666667  .00005000  00000-0  12000-3 0  999"
    l2_body = f"2 {norad:05d}  51.6416 120.2500 0005100  45.1200 300.5000 15.4950000042000"
    c1 = tle_line_checksum(l1_body + "0")
    c2 = tle_line_checksum(l2_body + "0")
    if bad_checksum:
        c1 = (c1 + 1) % 10
    return f"{l1_body}{c1}", f"{l2_body}{c2}"


class _MockHTTPResponse:
    def __init__(self, status_code: int = 200, *, json_data: Any = None, text: str = "", headers: dict[str, str] | None = None):
        self.status_code = status_code
        self._json = json_data
        self.text = text
        self.headers = headers or {}

    def json(self) -> Any:
        return self._json

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _MockProvider:
    def __init__(self, provider_id: str, display_name: str, *, min_interval_seconds: int = 0, configured: bool = True):
        self.provider_id = provider_id
        self.display_name = display_name
        self.min_interval_seconds = min_interval_seconds
        self._configured = configured
        self.circuit_breaker = CircuitBreakerState(failure_threshold=2, cooldown_seconds=120.0)
        self.group_fn: Any = None
        self.sat_fn: Any = None

    def is_configured(self) -> bool:
        return self._configured

    def fetch_group(self, group: str, *, now=None, etag=None, last_modified=None) -> ProviderFetchResult:
        if self.group_fn is not None:
            return self.group_fn(group, now=now, etag=etag, last_modified=last_modified)
        return ProviderFetchResult(provider_id=self.provider_id, status="ok", fetched_at=utc_iso(now))

    def fetch_satellites(self, norad_ids: list[int], *, now=None, etag=None, last_modified=None) -> ProviderFetchResult:
        if self.sat_fn is not None:
            return self.sat_fn(norad_ids, now=now, etag=etag, last_modified=last_modified)
        return ProviderFetchResult(provider_id=self.provider_id, status="ok", fetched_at=utc_iso(now))


def _canon(raw: dict[str, Any], provider_id: str, now_dt: datetime, group: str | None = None):
    c, _ = normalize_and_validate_record(
        raw,
        source_provider=provider_id,
        fetched_at=now_dt,
        validated_at=now_dt,
        source_group=group,
    )
    assert c is not None
    return c


def run_live_ingestion_benchmark() -> dict[str, Any]:
    """Execute 15 deterministic scenarios using mock providers in isolated temporary SQLite directories."""
    t0_all = time.perf_counter()
    results: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="sanjaya_p6_bench_") as tmp_dir:
        base_dir = Path(tmp_dir)

        def new_service(name: str, providers: dict[str, Any], groups=("stations",), **kwargs) -> LiveIngestionService:
            sdir = base_dir / name
            sdir.mkdir(parents=True, exist_ok=True)
            return LiveIngestionService(
                db_path=sdir / "live.db",
                catalogue_path=sdir / "cat.json",
                metadata_path=sdir / "meta.json",
                providers=providers,
                groups=groups,
                enforce_provider_intervals=kwargs.pop("enforce_provider_intervals", False),
                manual_cooldown_seconds=kwargs.pop("manual_cooldown_seconds", 0.0),
                sync_json=True,
                **kwargs,
            )

        def run_case(sid: int, name: str, fn) -> None:
            t0 = time.perf_counter()
            passed = False
            detail: dict[str, Any] = {}
            err_msg: str | None = None
            try:
                detail = fn()
                passed = bool(detail.get("ok", True))
            except Exception as exc:
                err_msg = str(exc)
                passed = False
            results.append({
                "scenario_id": sid,
                "name": name,
                "passed": passed,
                "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "details": detail,
                "error": err_msg,
            })

        # 1. Fresh initial fetch
        def sc_01():
            p = _MockProvider("celestrak", "CelesTrak")
            p.group_fn = lambda g, now=None, **kw: ProviderFetchResult(
                provider_id="celestrak",
                status="ok",
                records=[_canon(_sample_omm(25544, epoch_dt=BENCHMARK_BASE_TIME - timedelta(hours=3)), "celestrak", now or BENCHMARK_BASE_TIME, g)],
                etag='"v1-etag"',
                fetched_at=utc_iso(now or BENCHMARK_BASE_TIME),
            )
            svc = new_service("sc01", {"celestrak": p})
            res = svc.refresh_catalogue(now=BENCHMARK_BASE_TIME)
            st = svc.get_satellite_freshness(25544, now=BENCHMARK_BASE_TIME)
            return {
                "ok": res["status"] == "SUCCEEDED" and st["freshness_status"] == FRESHNESS_FRESH and st["element_version"] == 1,
                "freshness_status": st["freshness_status"],
                "version": st["element_version"],
            }
        run_case(1, "fresh_initial_fetch", sc_01)

        # 2. No-change conditional 304 ETag
        def sc_02():
            etags_seen = []
            p = _MockProvider("celestrak", "CelesTrak")
            def gfn(g, now=None, etag=None, **kw):
                etags_seen.append(etag)
                if etag == '"etag-1"':
                    return ProviderFetchResult(provider_id="celestrak", status="not_modified", not_modified=True, http_status=304, etag='"etag-1"', fetched_at=utc_iso(now or BENCHMARK_BASE_TIME))
                return ProviderFetchResult(provider_id="celestrak", status="ok", records=[_canon(_sample_omm(25544), "celestrak", now or BENCHMARK_BASE_TIME, g)], etag='"etag-1"', fetched_at=utc_iso(now or BENCHMARK_BASE_TIME))
            p.group_fn = gfn
            svc = new_service("sc02", {"celestrak": p})
            r1 = svc.refresh_catalogue(now=BENCHMARK_BASE_TIME)
            r2 = svc.refresh_catalogue(now=BENCHMARK_BASE_TIME + timedelta(hours=3))
            return {
                "ok": r1["updated_count"] == 1 and r2["status"] == "SUCCEEDED_NOT_MODIFIED" and etags_seen == [None, '"etag-1"'],
                "etags_seen": etags_seen,
                "r2_status": r2["status"],
            }
        run_case(2, "no_change_304_etag", sc_02)

        # 3. Incremental epoch update preserving version history
        def sc_03():
            ep1 = BENCHMARK_BASE_TIME - timedelta(hours=6)
            ep2 = BENCHMARK_BASE_TIME - timedelta(hours=1)
            phase = [1]
            p = _MockProvider("celestrak", "CelesTrak")
            p.group_fn = lambda g, now=None, **kw: ProviderFetchResult(
                provider_id="celestrak",
                status="ok",
                records=[_canon(_sample_omm(25544, epoch_dt=ep1 if phase[0] == 1 else ep2), "celestrak", now or BENCHMARK_BASE_TIME, g)],
                fetched_at=utc_iso(now or BENCHMARK_BASE_TIME),
            )
            svc = new_service("sc03", {"celestrak": p})
            svc.refresh_catalogue(now=BENCHMARK_BASE_TIME)
            phase[0] = 2
            svc.refresh_catalogue(now=BENCHMARK_BASE_TIME + timedelta(minutes=30))
            hist = svc.store.get_satellite_history(25544)
            return {
                "ok": len(hist) == 2 and hist[0]["version_number"] == 2 and hist[1]["version_number"] == 1,
                "versions": [h["version_number"] for h in hist],
            }
        run_case(3, "incremental_epoch_update", sc_03)

        # 4. Partial group failure preserves valid group + other group's cache
        def sc_04():
            p = _MockProvider("celestrak", "CelesTrak")
            fail_debris = [False]
            def gfn(g, now=None, **kw):
                if g == "stations":
                    return ProviderFetchResult(provider_id="celestrak", status="ok", records=[_canon(_sample_omm(25544, "ISS"), "celestrak", now, g)], fetched_at=utc_iso(now))
                if fail_debris[0]:
                    return ProviderFetchResult(provider_id="celestrak", status="error", http_status=503, error="Simulated upstream 503", fetched_at=utc_iso(now))
                return ProviderFetchResult(provider_id="celestrak", status="ok", records=[_canon(_sample_omm(30802, "COSMOS DEB"), "celestrak", now, g)], fetched_at=utc_iso(now))
            p.group_fn = gfn
            svc = new_service("sc04", {"celestrak": p}, groups=("stations", "debris"))
            svc.refresh_catalogue(now=BENCHMARK_BASE_TIME)
            fail_debris[0] = True
            r2 = svc.refresh_catalogue(now=BENCHMARK_BASE_TIME + timedelta(hours=3))
            recs = {r["NORAD_CAT_ID"] for r in svc.store.get_active_records()}
            return {
                "ok": r2["status"] == "PARTIAL_SUCCESS" and recs == {25544, 30802},
                "status": r2["status"],
                "active_ids": sorted(recs),
            }
        run_case(4, "partial_group_failure", sc_04)

        # 5. Total provider outage preserves last-known-good
        def sc_05():
            outage = [False]
            p = _MockProvider("celestrak", "CelesTrak")
            def gfn(g, now=None, **kw):
                if outage[0]:
                    return ProviderFetchResult(provider_id="celestrak", status="error", http_status=504, error="Gateway timeout", fetched_at=utc_iso(now))
                return ProviderFetchResult(provider_id="celestrak", status="ok", records=[_canon(_sample_omm(25544), "celestrak", now, g)], fetched_at=utc_iso(now))
            p.group_fn = gfn
            svc = new_service("sc05", {"celestrak": p})
            svc.refresh_catalogue(now=BENCHMARK_BASE_TIME)
            outage[0] = True
            r2 = svc.refresh_catalogue(now=BENCHMARK_BASE_TIME + timedelta(hours=3))
            recs = svc.store.get_active_records()
            return {
                "ok": r2["status"] == "FAILED_PRESERVED_LKG" and len(recs) == 1 and recs[0]["NORAD_CAT_ID"] == 25544,
                "status": r2["status"],
                "preserved_records": len(recs),
            }
        run_case(5, "total_provider_outage_lkg", sc_05)

        # 6. Malformed NaN & bad TLE checksum rejection
        def sc_06():
            bad_omm = _sample_omm(25544)
            bad_omm["ECCENTRICITY"] = float("nan")
            ok_omm, errs_omm = normalize_and_validate_record(bad_omm, source_provider="celestrak", fetched_at=BENCHMARK_BASE_TIME)
            bad_l1, bad_l2 = _make_tle_pair(25544, bad_checksum=True)
            ok_tle, errs_tle = normalize_and_validate_record(
                {"OBJECT_NAME": "ISS", "TLE_LINE1": bad_l1, "TLE_LINE2": bad_l2},
                source_provider="celestrak",
                fetched_at=BENCHMARK_BASE_TIME,
            )
            return {
                "ok": ok_omm is None and len(errs_omm) > 0 and ok_tle is None and any("checksum" in e.lower() for e in errs_tle),
                "omm_errors": errs_omm,
                "tle_errors": errs_tle,
            }
        run_case(6, "malformed_nan_checksum_rejection", sc_06)

        # 7. Fresh fetch of stale orbital epoch must NOT be labeled FRESH
        def sc_07():
            old_ep = BENCHMARK_BASE_TIME - timedelta(hours=36)
            p = _MockProvider("celestrak", "CelesTrak")
            p.group_fn = lambda g, now=None, **kw: ProviderFetchResult(
                provider_id="celestrak",
                status="ok",
                records=[_canon(_sample_omm(25544, epoch_dt=old_ep), "celestrak", now, g)],
                fetched_at=utc_iso(now),
            )
            svc = new_service("sc07", {"celestrak": p})
            svc.refresh_catalogue(now=BENCHMARK_BASE_TIME)
            st = svc.get_satellite_freshness(25544, now=BENCHMARK_BASE_TIME)
            return {
                "ok": st["freshness_status"] == FRESHNESS_STALE and st["newly_fetched_but_stale_epoch"] is True and st["fetch_age_hours"] == 0.0,
                "freshness_status": st["freshness_status"],
                "epoch_age_hours": st["epoch_age_hours"],
                "fetch_age_hours": st["fetch_age_hours"],
            }
        run_case(7, "fresh_fetch_stale_epoch", sc_07)

        # 8. Multi-group duplicate deduplication preserving union of groups
        def sc_08():
            p = _MockProvider("celestrak", "CelesTrak")
            p.group_fn = lambda g, now=None, **kw: ProviderFetchResult(
                provider_id="celestrak",
                status="ok",
                records=[_canon(_sample_omm(25544), "celestrak", now, g)],
                fetched_at=utc_iso(now),
            )
            svc = new_service("sc08", {"celestrak": p}, groups=("stations", "active"))
            svc.refresh_catalogue(now=BENCHMARK_BASE_TIME)
            rec = svc.store.get_satellite(25544)
            groups = sorted(rec["SOURCE_GROUPS"]) if rec else []
            return {
                "ok": len(svc.store.get_active_records()) == 1 and groups == ["active", "stations"],
                "groups": groups,
            }
        run_case(8, "duplicate_multigroup_dedup", sc_08)

        # 9. Multi-source divergence flags conflict & picks authoritative without blending
        def sc_09():
            ep = BENCHMARK_BASE_TIME - timedelta(hours=2)
            ct = _MockProvider("celestrak", "CelesTrak")
            st = _MockProvider("space-track", "Space-Track")
            ct.group_fn = lambda g, now=None, **kw: ProviderFetchResult(
                provider_id="celestrak",
                status="ok",
                records=[_canon(_sample_omm(25544, epoch_dt=ep, mean_motion=15.4950), "celestrak", now, g)],
                fetched_at=utc_iso(now),
            )
            st.sat_fn = lambda ids, now=None, **kw: ProviderFetchResult(
                provider_id="space-track",
                status="ok",
                records=[_canon(_sample_omm(25544, epoch_dt=ep, mean_motion=15.5250), "space-track", now)],
                fetched_at=utc_iso(now),
            )
            svc = new_service("sc09", {"celestrak": ct, "space-track": st})
            res = svc.refresh_catalogue(now=BENCHMARK_BASE_TIME)
            sat = svc.store.get_satellite(25544)
            return {
                "ok": (
                    res["conflicts_logged"] >= 1
                    and sat is not None
                    and sat["SOURCE_PROVIDER"] == "space-track"
                    and abs(sat["MEAN_MOTION"] - 15.5250) < 1e-9
                    and sat["RECONCILIATION_CONFLICT"] is True
                ),
                "winner": sat["SOURCE_PROVIDER"] if sat else None,
                "mean_motion": sat["MEAN_MOTION"] if sat else None,
            }
        run_case(9, "multi_source_tiebreak_divergence", sc_09)

        # 10. HTTP 429 Retry-After honored cleanly
        def sc_10():
            sleeps: list[float] = []
            class _Sess429:
                def __init__(self):
                    self.calls = 0
                def get(self, url, **kw):
                    self.calls += 1
                    if self.calls == 1:
                        return _MockHTTPResponse(429, headers={"Retry-After": "120"})
                    return _MockHTTPResponse(200, json_data=[_sample_omm(25544)])
            adapter = CelesTrakProviderAdapter(
                session=_Sess429(),
                retry_policy=RetryPolicy(max_attempts=2, base_delay_seconds=0.1, max_delay_seconds=2.0),
                sleep_fn=sleeps.append,
            )
            res = adapter.fetch_satellites([25544], now=BENCHMARK_BASE_TIME)
            return {
                "ok": res.status == "throttled" and res.rate_limited is True and res.retry_after_seconds == 120.0 and len(sleeps) == 0,
                "status": res.status,
                "retry_after_seconds": res.retry_after_seconds,
            }
        run_case(10, "rate_limit_429_retry_after", sc_10)

        # 11. Space-Track auth expiry single re-login recovery
        def sc_11():
            class _MockSTClient:
                def __init__(self):
                    self.last_login_utc = BENCHMARK_BASE_TIME - timedelta(hours=2)
                    self.calls = 0
                def is_configured(self):
                    return True
                def fetch_gp_omm(self, norad_ids=None, now_utc=None):
                    self.calls += 1
                    if self.calls == 1:
                        return [], {"status": "error", "error": "HTTP 401 Unauthorized session expired"}
                    return [_sample_omm(25544)], {"status": "ok"}
            st_adapter = SpaceTrackProviderAdapter(client=_MockSTClient())
            res = st_adapter.fetch_satellites([25544], now=BENCHMARK_BASE_TIME)
            return {
                "ok": res.status == "ok" and len(res.records) == 1 and st_adapter.client.calls == 2,
                "calls": st_adapter.client.calls,
            }
        run_case(11, "auth_expiry_recovery", sc_11)

        # 12. Circuit breaker trip on repeated failures and cooldown half-open recovery
        def sc_12():
            fail_mode = [True]
            class _SessCB:
                def get(self, url, **kw):
                    if fail_mode[0]:
                        return _MockHTTPResponse(503)
                    return _MockHTTPResponse(200, json_data=[_sample_omm(25544)])
            cb = CircuitBreakerState(failure_threshold=2, cooldown_seconds=60.0)
            adapter = CelesTrakProviderAdapter(
                session=_SessCB(),
                circuit_breaker=cb,
                retry_policy=RetryPolicy(max_attempts=1),
                sleep_fn=lambda _: None,
            )
            r1 = adapter.fetch_satellites([25544], now=BENCHMARK_BASE_TIME)
            r2 = adapter.fetch_satellites([25544], now=BENCHMARK_BASE_TIME + timedelta(seconds=5))
            r_open = adapter.fetch_satellites([25544], now=BENCHMARK_BASE_TIME + timedelta(seconds=10))
            fail_mode[0] = False
            r_rec = adapter.fetch_satellites([25544], now=BENCHMARK_BASE_TIME + timedelta(seconds=75))
            return {
                "ok": r1.status == "error" and r2.status == "error" and r_open.circuit_open is True and r_rec.status == "ok" and cb.state == "CLOSED",
                "cb_state": cb.state,
            }
        run_case(12, "circuit_breaker_trip_and_recovery", sc_12)

        # 13. Concurrent overlapping refresh protection
        def sc_13():
            entered = threading.Event()
            release = threading.Event()
            p = _MockProvider("celestrak", "CelesTrak")
            def slow_gfn(g, now=None, **kw):
                entered.set()
                release.wait(timeout=2.0)
                return ProviderFetchResult(provider_id="celestrak", status="ok", records=[_canon(_sample_omm(25544), "celestrak", now, g)], fetched_at=utc_iso(now))
            p.group_fn = slow_gfn
            svc = new_service("sc13", {"celestrak": p})
            first_out: dict[str, Any] = {}
            t = threading.Thread(target=lambda: first_out.update(svc.refresh_catalogue(now=BENCHMARK_BASE_TIME)))
            t.start()
            entered.wait(timeout=2.0)
            second_out = svc.refresh_catalogue(now=BENCHMARK_BASE_TIME)
            release.set()
            t.join(timeout=2.0)
            return {
                "ok": first_out.get("started") is True and second_out.get("started") is False and second_out.get("status") == "SKIPPED_LOCKED",
                "second_status": second_out.get("status"),
            }
        run_case(13, "concurrent_overlap_lock", sc_13)

        # 14. Restart persistence preserves active records & version history
        def sc_14():
            sdir = base_dir / "sc14"
            sdir.mkdir(parents=True, exist_ok=True)
            ep1 = BENCHMARK_BASE_TIME - timedelta(hours=8)
            ep2 = BENCHMARK_BASE_TIME - timedelta(hours=1)
            phase = [1]
            p = _MockProvider("celestrak", "CelesTrak")
            p.group_fn = lambda g, now=None, **kw: ProviderFetchResult(
                provider_id="celestrak",
                status="ok",
                records=[_canon(_sample_omm(25544, epoch_dt=ep1 if phase[0] == 1 else ep2), "celestrak", now, g)],
                fetched_at=utc_iso(now),
            )
            svc1 = LiveIngestionService(
                db_path=sdir / "live.db", catalogue_path=sdir / "cat.json", metadata_path=sdir / "meta.json",
                providers={"celestrak": p}, groups=("stations",), enforce_provider_intervals=False, manual_cooldown_seconds=0.0,
            )
            svc1.refresh_catalogue(now=BENCHMARK_BASE_TIME)
            phase[0] = 2
            svc1.refresh_catalogue(now=BENCHMARK_BASE_TIME + timedelta(minutes=10))
            # Simulated restart using fresh service instance on same DB
            svc2 = LiveIngestionService(
                db_path=sdir / "live.db", catalogue_path=sdir / "cat.json", metadata_path=sdir / "meta.json",
                providers={"celestrak": p}, groups=("stations",), enforce_provider_intervals=False, manual_cooldown_seconds=0.0,
            )
            hist2 = svc2.store.get_satellite_history(25544)
            sat2 = svc2.store.get_satellite(25544)
            return {
                "ok": sat2 is not None and sat2["ELEMENT_VERSION"] == 2 and len(hist2) == 2,
                "restored_version": sat2["ELEMENT_VERSION"] if sat2 else None,
            }
        run_case(14, "restart_persistence", sc_14)

        # 15. Downstream freshness policy & provenance traceability
        def sc_15():
            old_ep = BENCHMARK_BASE_TIME - timedelta(hours=30)
            p = _MockProvider("celestrak", "CelesTrak")
            p.group_fn = lambda g, now=None, **kw: ProviderFetchResult(
                provider_id="celestrak",
                status="ok",
                records=[_canon(_sample_omm(30802, "METEOR", epoch_dt=old_ep), "celestrak", now, g)],
                fetched_at=utc_iso(now),
            )
            svc = new_service("sc15", {"celestrak": p})
            svc.refresh_catalogue(now=BENCHMARK_BASE_TIME)
            prov = svc.get_downstream_provenance(30802, now=BENCHMARK_BASE_TIME, max_freshness_hours=12.0)
            return {
                "ok": (
                    prov["stale_mode"] is True
                    and prov["max_freshness_violated"] is True
                    and prov["element_version"] == 1
                    and prov["source_provider"] == "celestrak"
                    and prov["covariance_available"] is False
                    and prov["tle_covariance_fabricated"] is False
                ),
                "provenance": prov,
            }
        run_case(15, "downstream_max_freshness_flagging", sc_15)

    passed_count = sum(1 for r in results if r["passed"])
    return {
        "benchmark_name": "phase6_live_ingestion_and_freshness",
        "provenance": "EVALUATION",
        "benchmark_mode": "SIMULATED_MOCK_PROVIDERS",
        "network_calls_executed": 0,
        "generated_utc": utc_iso(),
        "total_scenarios": len(results),
        "passed_count": passed_count,
        "failed_count": len(results) - passed_count,
        "all_passed": passed_count == len(results),
        "total_duration_ms": round((time.perf_counter() - t0_all) * 1000.0, 2),
        "scenarios": results,
    }
