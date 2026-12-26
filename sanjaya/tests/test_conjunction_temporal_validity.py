"""Regression tests for conjunction temporal validity, UTC rollover, and stale-element honesty."""

from __future__ import annotations

import http.client
import json
import threading
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

from backend.ingestion.live_infrastructure import (
    CircuitBreakerState,
    ProviderFetchResult,
    normalize_and_validate_record,
    utc_iso,
)
from backend.main import SanjayaService, _build_conjunctions_payload, make_handler
from backend.retasking import load_retasking_reference_pair
from backend.screening.conjunction import screen_full_catalogue


def _make_event(
    *,
    norad_a: int,
    norad_b: int,
    tca_utc: str,
    miss_km: float,
    epoch_a: str = "2026-12-26T06:00:00Z",
    epoch_b: str = "2026-12-26T06:00:00Z",
) -> dict[str, Any]:
    return {
        "object_a": {
            "object_name": f"SAT-{norad_a}",
            "norad_cat_id": norad_a,
            "object_id": f"2020-{norad_a}A",
            "epoch": epoch_a,
            "data_freshness": "FRESH",
        },
        "object_b": {
            "object_name": f"SAT-{norad_b}",
            "norad_cat_id": norad_b,
            "object_id": f"2020-{norad_b}B",
            "epoch": epoch_b,
            "data_freshness": "FRESH",
        },
        "tca_utc": tca_utc,
        "tca_at_window_edge": False,
        "miss_distance_km": miss_km,
        "relative_velocity_km_s": 12.5,
        "risk_band": "PROTOTYPE_HIGH_ALERT" if miss_km < 1.0 else "PROTOTYPE_MEDIUM_ALERT",
        "encounter_type": "FAST_CROSSING",
        "retasking_supported": False,
        "collision_probability": "unavailable: OMM data provides no covariance",
    }


def _seed_service(
    tmp_path: Path,
    *,
    events: list[dict[str, Any]],
    window_start_utc: str,
    window_end_utc: str,
    gen_ts_utc: str,
    epoch_dt: datetime,
    now_ref: datetime,
    providers: dict[str, Any] | None = None,
) -> SanjayaService:
    pair = load_retasking_reference_pair()
    recs = []
    for rec in pair:
        copy = dict(rec)
        copy["EPOCH"] = epoch_dt.strftime("%Y-%m-%dT%H:%M:%S.%f")
        recs.append(copy)

    cat_path = tmp_path / "omm_catalogue.json"
    meta_path = tmp_path / "omm_metadata.json"
    ev_path = tmp_path / "conjunction_events.json"
    db_path = tmp_path / "sanjaya_live_catalogue.db"

    cat_path.write_text(json.dumps(recs), encoding="utf-8")
    ep_iso = utc_iso(epoch_dt)
    meta_path.write_text(
        json.dumps({
            "timestamp": utc_iso(now_ref - timedelta(minutes=10)),
            "last_refresh_attempt_utc": utc_iso(now_ref - timedelta(minutes=10)),
            "refreshed_from_network": True,
            "record_count": len(recs),
            "data_epoch_range": {"earliest": ep_iso, "latest": ep_iso},
            "group_statuses": [],
        }),
        encoding="utf-8",
    )
    ev_path.write_text(
        json.dumps({
            "metadata": {
                "generation_timestamp": gen_ts_utc,
                "screening_scope": "FULL_CATALOGUE",
                "screening_reference_utc": window_start_utc,
                "window_start_utc": window_start_utc,
                "window_end_utc": window_end_utc,
                "objects_screened": len(recs),
                "event_count": len(events),
                "co_flying_filtered_count": 0,
                "oldest_input_epoch": ep_iso,
                "newest_input_epoch": ep_iso,
            },
            "events": events,
            "co_flying_events": [],
        }),
        encoding="utf-8",
    )
    svc = SanjayaService(
        catalogue_path=cat_path,
        metadata_path=meta_path,
        events_path=ev_path,
        live_db_path=db_path,
        live_providers=providers,
        default_groups=("fengyun-1c-debris",),
    )
    return svc


def test_tca_before_equal_and_after_screening_reference_time(tmp_path: Path) -> None:
    ref = datetime(2026, 12, 26, 13, 37, 59, tzinfo=timezone.utc)
    events = [
        _make_event(norad_a=10001, norad_b=10002, tca_utc="2026-12-26T13:35:59Z", miss_km=0.5),
        _make_event(norad_a=10003, norad_b=10004, tca_utc="2026-12-26T13:37:59Z", miss_km=0.6),
        _make_event(norad_a=10005, norad_b=10006, tca_utc="2026-12-26T13:50:00Z", miss_km=1.4),
    ]
    svc = _seed_service(
        tmp_path,
        events=events,
        window_start_utc="2026-12-26T10:02:38Z",
        window_end_utc="2026-12-26T14:02:38Z",
        gen_ts_utc="2026-12-26T10:02:47Z",
        epoch_dt=datetime(2026, 12, 26, 8, 0, 0, tzinfo=timezone.utc),
        now_ref=ref,
    )
    try:
        # Default upcoming alert payload must strictly enforce tca_utc > reference_utc (excludes < and ==)
        payload = _build_conjunctions_payload(svc, {}, now_utc=ref)
        assert payload["temporal_filter"] == "upcoming"
        assert payload["upcoming_event_count"] == 1
        assert payload["historical_event_count"] == 2
        assert payload["historical_events_excluded_count"] == 2
        assert [e["object_a"]["norad_cat_id"] for e in payload["events"]] == [10005]
        assert payload["events"][0]["temporal_status"] == "UPCOMING"
        assert payload["events"][0]["tca_utc"] == "2026-12-26T13:50:00Z"

        # Historical query retains the before (<) and exact-equality (==) events explicitly labeled HISTORICAL
        hist_payload = _build_conjunctions_payload(svc, {"temporal": ["historical"]}, now_utc=ref)
        assert [e["object_a"]["norad_cat_id"] for e in hist_payload["events"]] == [10001, 10003]
        assert all(e["temporal_status"] == "HISTORICAL" and e["is_historical"] is True for e in hist_payload["events"])
        # Exact original TCA timestamps preserved without alteration
        assert [e["tca_utc"] for e in hist_payload["events"]] == [
            "2026-12-26T13:35:59Z",
            "2026-12-26T13:37:59Z",
        ]
    finally:
        svc.stop()


def test_spanning_window_distinguishes_elapsed_and_upcoming_events(tmp_path: Path) -> None:
    ref = datetime(2026, 12, 26, 13, 37, 59, tzinfo=timezone.utc)
    events = [
        _make_event(norad_a=20001, norad_b=20002, tca_utc="2026-12-26T10:47:10Z", miss_km=0.3),
        _make_event(norad_a=20003, norad_b=20004, tca_utc="2026-12-26T13:12:55Z", miss_km=0.4),
        _make_event(norad_a=20005, norad_b=20006, tca_utc="2026-12-26T13:35:59Z", miss_km=0.5),
        _make_event(norad_a=20007, norad_b=20008, tca_utc="2026-12-26T13:55:00Z", miss_km=2.2),
    ]
    svc = _seed_service(
        tmp_path,
        events=events,
        window_start_utc="2026-12-26T10:02:38Z",
        window_end_utc="2026-12-26T14:02:38Z",
        gen_ts_utc="2026-12-26T10:02:47Z",
        epoch_dt=datetime(2026, 12, 26, 8, 0, 0, tzinfo=timezone.utc),
        now_ref=ref,
    )
    try:
        sc = svc.compute_conjunction_screening_status(ref)
        assert sc["partial_elapsed_window"] is True
        assert sc["historical_window"] is False
        assert sc["elapsed_event_count"] == 3
        assert sc["upcoming_event_count"] == 1

        all_payload = _build_conjunctions_payload(svc, {"temporal": ["all"]}, now_utc=ref)
        statuses = [(e["tca_utc"], e["temporal_status"]) for e in all_payload["events"]]
        assert statuses == [
            ("2026-12-26T10:47:10Z", "HISTORICAL"),
            ("2026-12-26T13:12:55Z", "HISTORICAL"),
            ("2026-12-26T13:35:59Z", "HISTORICAL"),
            ("2026-12-26T13:55:00Z", "UPCOMING"),
        ]

        up_only = _build_conjunctions_payload(svc, {"temporal": ["upcoming"]}, now_utc=ref)
        assert [e["tca_utc"] for e in up_only["events"]] == ["2026-12-26T13:55:00Z"]
    finally:
        svc.stop()


def test_utc_boundary_and_midnight_date_rollover(tmp_path: Path) -> None:
    rollover_ref = datetime(2026, 12, 26, 23, 59, 59, tzinfo=timezone.utc)
    events = [
        _make_event(norad_a=30001, norad_b=30002, tca_utc="2026-12-26T23:59:59Z", miss_km=1.1),
        _make_event(norad_a=30003, norad_b=30004, tca_utc="2026-12-27T00:00:00+00:00", miss_km=1.2),
        _make_event(norad_a=30005, norad_b=30006, tca_utc="2026-12-27T00:00:01", miss_km=1.3),
    ]
    svc = _seed_service(
        tmp_path,
        events=events,
        window_start_utc="2026-12-26T22:00:00Z",
        window_end_utc="2026-12-27T02:00:00Z",
        gen_ts_utc="2026-12-26T22:00:05Z",
        epoch_dt=datetime(2026, 12, 26, 20, 0, 0, tzinfo=timezone.utc),
        now_ref=rollover_ref,
    )
    try:
        p1 = _build_conjunctions_payload(svc, {"temporal": ["upcoming"]}, now_utc=rollover_ref)
        assert [e["object_a"]["norad_cat_id"] for e in p1["events"]] == [30003, 30005]

        # Advance 1 second across midnight boundary to 00:00:00 UTC -> 00:00:00 becomes HISTORICAL
        midnight = datetime(2026, 12, 27, 0, 0, 0, tzinfo=timezone.utc)
        p2 = _build_conjunctions_payload(svc, {"temporal": ["upcoming"]}, now_utc=midnight)
        assert [e["object_a"]["norad_cat_id"] for e in p2["events"]] == [30005]
    finally:
        svc.stop()


def test_catalogue_refresh_rescreens_partially_elapsed_window(tmp_path: Path) -> None:
    ref_later = datetime(2026, 12, 26, 13, 37, 59, tzinfo=timezone.utc)

    class _NoChangeCelesTrak:
        provider_id = "celestrak"
        display_name = "CelesTrak GP"
        min_interval_seconds = 7200
        circuit_breaker = CircuitBreakerState(failure_threshold=10, cooldown_seconds=60.0)

        def is_configured(self) -> bool:
            return True

        def fetch_group(self, group: str, *, now: datetime | None = None, **_kw: Any) -> ProviderFetchResult:
            return ProviderFetchResult(
                provider_id="celestrak",
                status="not_modified",
                http_status=304,
                records=[],
                fetched_at=utc_iso(now or ref_later),
                metadata={"cached": True},
            )

    events = [
        _make_event(norad_a=40001, norad_b=40002, tca_utc="2026-12-26T10:47:10Z", miss_km=0.9),
        _make_event(norad_a=40003, norad_b=40004, tca_utc="2026-12-26T13:55:00Z", miss_km=1.9),
    ]
    svc = _seed_service(
        tmp_path,
        events=events,
        window_start_utc="2026-12-26T10:02:38Z",
        window_end_utc="2026-12-26T14:02:38Z",
        gen_ts_utc="2026-12-26T10:02:47Z",
        epoch_dt=datetime(2026, 12, 26, 8, 0, 0, tzinfo=timezone.utc),
        now_ref=ref_later,
        providers={"celestrak": _NoChangeCelesTrak()},
    )
    try:
        assert svc._screening_needs_sync(ref_later) is True
        res = svc.refresh_catalogue(now_utc=ref_later, run_screening=True)
        assert res["screening_executed"] is True
        meta = svc.events_data["metadata"]
        assert meta["window_start_utc"] == utc_iso(ref_later)
        assert meta["window_end_utc"] == utc_iso(ref_later + timedelta(hours=4))
        assert svc.compute_conjunction_screening_status(ref_later)["elapsed_event_count"] == 0
    finally:
        svc.stop()


def test_stale_orbital_elements_reduce_alert_confidence_even_when_screening_just_ran(tmp_path: Path) -> None:
    now_ref = datetime(2026, 12, 26, 13, 37, 59, tzinfo=timezone.utc)
    stale_epoch = now_ref - timedelta(hours=72)
    events = [
        _make_event(
            norad_a=50001,
            norad_b=50002,
            tca_utc="2026-12-26T14:15:00Z",
            miss_km=0.75,
            epoch_a=utc_iso(stale_epoch),
            epoch_b=utc_iso(stale_epoch),
        )
    ]
    svc = _seed_service(
        tmp_path,
        events=events,
        window_start_utc="2026-12-26T13:37:00Z",
        window_end_utc="2026-12-26T17:37:00Z",
        gen_ts_utc="2026-12-26T13:37:10Z",
        epoch_dt=stale_epoch,
        now_ref=now_ref,
    )
    try:
        freshness = svc.compute_freshness(now_ref)
        # Underlying elements are 72h old even though screening ran 49 seconds ago!
        sc = freshness["conjunction_screening"]
        assert sc["status"] == "CURRENT"
        assert sc["elements_freshness"] == "STALE"
        assert sc["elements_stale"] is True
        assert "does not imply fresh orbit data" in (sc["confidence_warning"] or "")

        payload = _build_conjunctions_payload(svc, {}, now_utc=now_ref)
        ev = payload["events"][0]
        assert ev["is_upcoming"] is True
        assert ev["pair_elements_freshness"] == "STALE"
        assert ev["elements_stale"] is True
        assert ev["alert_confidence"] == "REDUCED_STALE_ELEMENTS"
        assert "does not imply fresh orbital elements" in ev["confidence_note"]

        # Verify screen_full_catalogue direct metadata flags stale inputs honestly
        pair = load_retasking_reference_pair()
        for r in pair:
            r["EPOCH"] = stale_epoch.strftime("%Y-%m-%dT%H:%M:%S.%f")
        direct = screen_full_catalogue(pair, start_utc=now_ref, hours=0.1)
        assert direct["metadata"]["elements_freshness"] == "STALE"
        assert direct["metadata"]["elements_stale"] is True
        assert direct["metadata"]["stale_object_count"] == 2
    finally:
        svc.stop()


def test_http_conjunctions_rejects_invalid_temporal_param_and_state_annotates_non_destructively(tmp_path: Path) -> None:
    now_ref = datetime(2026, 12, 26, 13, 37, 59, tzinfo=timezone.utc)
    events = [
        _make_event(norad_a=60001, norad_b=60002, tca_utc="2026-12-26T10:47:00Z", miss_km=0.4),
        _make_event(norad_a=60003, norad_b=60004, tca_utc="2099-01-01T00:00:00Z", miss_km=0.8),
    ]
    svc = _seed_service(
        tmp_path,
        events=events,
        window_start_utc="2026-12-26T10:02:00Z",
        window_end_utc="2099-01-01T04:00:00Z",
        gen_ts_utc="2026-12-26T10:02:05Z",
        epoch_dt=now_ref - timedelta(hours=2),
        now_ref=now_ref,
    )
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(svc, project_root=Path(__file__).resolve().parents[1]))
    port = server.server_address[1]
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/api/conjunctions?temporal=invalid_mode")
        bad_resp = conn.getresponse()
        assert bad_resp.status == 400
        bad_resp.read()

        conn.request("GET", "/api/conjunctions")
        good_resp = conn.getresponse()
        assert good_resp.status == 200
        data = json.loads(good_resp.read().decode("utf-8"))
        conn.close()
        assert data["temporal_filter"] == "upcoming"
        assert [e["object_a"]["norad_cat_id"] for e in data["events"]] == [60003]
        assert data["historical_events_excluded_count"] == 1
        # Original in-memory/persisted snapshot keeps all events unmodified
        assert len(svc.events_data["events"]) == 2
        assert "temporal_status" not in svc.events_data["events"][0]
    finally:
        svc.stop()
        server.shutdown()
        server.server_close()
