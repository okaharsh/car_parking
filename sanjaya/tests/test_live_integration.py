import json
import math
import threading
import urllib.request
from datetime import datetime, timedelta, timezone

import pytest
import requests

from backend.ingestion.fetch_omm import (
    fetch_catalogue,
    fetch_group,
    merge_records,
    parse_csv_records,
)
from backend.ingestion.n2yo import N2YOComparator, geodetic_to_ecef_km
from backend.ingestion.spacetrack import SpaceTrackClient
from backend.main import SanjayaService, create_server


NOW = datetime(2026, 12, 7, 16, 30, 0, tzinfo=timezone.utc)

BASE_OMM = {
    "OBJECT_NAME": "ISS (ZARYA)",
    "OBJECT_ID": "1998-067A",
    "EPOCH": "2026-12-07T12:00:00.000000",
    "MEAN_MOTION": 15.49760093,
    "ECCENTRICITY": 0.00073365,
    "INCLINATION": 51.6301,
    "RA_OF_ASC_NODE": 164.8181,
    "ARG_OF_PERICENTER": 102.8608,
    "MEAN_ANOMALY": 257.3201,
    "EPHEMERIS_TYPE": 0,
    "CLASSIFICATION_TYPE": "U",
    "NORAD_CAT_ID": 25544,
    "ELEMENT_SET_NO": 999,
    "REV_AT_EPOCH": 59854,
    "BSTAR": 0.00017148764,
    "MEAN_MOTION_DOT": 9.266e-05,
    "MEAN_MOTION_DDOT": 0,
    "OBJECT_TYPE": "UNKNOWN",
    "SOURCE_GROUPS": ["stations"],
}


def test_celestrak_csv_parsing_and_fetch():
    csv_body = (
        "OBJECT_NAME,OBJECT_ID,EPOCH,MEAN_MOTION,ECCENTRICITY,INCLINATION,"
        "RA_OF_ASC_NODE,ARG_OF_PERICENTER,MEAN_ANOMALY,EPHEMERIS_TYPE,"
        "CLASSIFICATION_TYPE,NORAD_CAT_ID,ELEMENT_SET_NO,REV_AT_EPOCH,BSTAR,"
        "MEAN_MOTION_DOT,MEAN_MOTION_DDOT\n"
        "ISS (ZARYA),1998-067A,2026-12-07T12:00:00.000000,15.49760093,0.00073365,"
        "51.6301,164.8181,102.8608,257.3201,0,U,25544,999,59854,0.00017148764,0.00009266,0\n"
    )
    parsed = parse_csv_records(csv_body)
    assert len(parsed) == 1
    assert parsed[0]["NORAD_CAT_ID"] == 25544

    class CsvSession:
        def get(self, url, timeout=30):
            class Resp:
                status_code = 200
                headers = {"Content-Type": "text/csv"}
                text = csv_body

                def raise_for_status(self):
                    return None

            return Resp()

    records, status = fetch_group("stations", session=CsvSession(), fmt="csv")
    assert len(records) == 1
    assert status["format"] == "csv"
    assert status["http_status"] == 200


def test_celestrak_respects_two_hour_interval_and_never_repolls_403():
    calls = []

    class RecordingSession:
        def get(self, url, timeout=30):
            calls.append(url)
            raise AssertionError("Should not poll skipped/blocked groups")

    prev_meta = {
        "timestamp": (NOW - timedelta(minutes=30)).isoformat().replace("+00:00", "Z"),
        "group_statuses": [
            {
                "group": "stations",
                "retrieval_timestamp": (NOW - timedelta(minutes=30)).isoformat().replace("+00:00", "Z"),
                "last_success_utc": (NOW - timedelta(minutes=30)).isoformat().replace("+00:00", "Z"),
                "http_status": 200,
                "valid": 1,
            },
            {
                "group": "active",
                "http_status": 403,
                "forbidden_403": True,
                "error": "HTTP error 403",
            },
        ],
    }

    records, meta = fetch_catalogue(
        groups=("stations", "active"),
        session=RecordingSession(),
        cached_records=[dict(BASE_OMM)],
        previous_metadata=prev_meta,
        now_utc=NOW,
    )

    assert calls == []
    assert len(records) == 1
    assert meta["refreshed_from_network"] is False
    by_group = {g["group"]: g for g in meta["group_statuses"]}
    assert by_group["stations"]["skipped"] is True
    assert "2-hour" in by_group["stations"]["skip_reason"]
    assert by_group["active"]["skipped"] is True
    assert by_group["active"]["forbidden_403"] is True


def test_merge_rejects_older_record_and_preserves_cache_on_failure():
    newer = dict(BASE_OMM, EPOCH="2026-12-07T15:00:00.000000", MEAN_ANOMALY=111.0)
    older = dict(BASE_OMM, EPOCH="2026-12-07T10:00:00.000000", MEAN_ANOMALY=222.0)

    merged, _ = merge_records([("stations", [newer]), ("active", [older])])
    assert len(merged) == 1
    assert merged[0]["MEAN_ANOMALY"] == 111.0
    assert merged[0]["EPOCH"] == "2026-12-07T15:00:00.000000"

    class FailingSession:
        def get(self, url, timeout=30):
            raise requests.ConnectionError("offline")

    records, meta = fetch_catalogue(
        groups=("stations",),
        session=FailingSession(),
        cached_records=[newer],
        previous_metadata={"timestamp": "2026-12-07T10:00:00Z", "group_statuses": []},
        now_utc=NOW,
    )
    assert len(records) == 1
    assert records[0]["MEAN_ANOMALY"] == 111.0
    assert meta["group_statuses"][0]["preserved_cached_count"] == 1


def test_spacetrack_optional_auth_errors_and_no_exposed_credentials(monkeypatch):
    monkeypatch.delenv("SPACETRACK_IDENTITY", raising=False)
    monkeypatch.delenv("SPACETRACK_USER", raising=False)
    monkeypatch.delenv("SPACETRACK_USERNAME", raising=False)
    monkeypatch.delenv("SPACETRACK_PASSWORD", raising=False)

    client = SpaceTrackClient()
    assert not client.is_configured()
    records, status = client.fetch_gp_omm()
    assert records == []
    assert status["status"] == "not_configured"

    monkeypatch.setenv("SPACETRACK_USER", "secret_user")
    monkeypatch.setenv("SPACETRACK_PASSWORD", "super_secret_pw")

    class RejectedAuthSession:
        def post(self, url, data=None, timeout=30):
            class Resp:
                status_code = 401

                def raise_for_status(self):
                    return None

            return Resp()

    bad_client = SpaceTrackClient(session=RejectedAuthSession())
    records, status = bad_client.fetch_gp_omm(now_utc=NOW)
    assert records == []
    assert status["status"] == "auth_error"
    summary_text = json.dumps(bad_client.status_summary())
    assert "secret_user" not in summary_text
    assert "super_secret_pw" not in summary_text


def test_n2yo_optional_comparison_and_key_isolation(monkeypatch):
    monkeypatch.delenv("N2YO_API_KEY", raising=False)
    comp = N2YOComparator()
    res = comp.fetch_position(25544)
    assert res["available"] is False

    x, y, z = geodetic_to_ecef_km(0.0, 0.0, 400.0)
    assert abs(x - 6778.137) < 0.01
    assert abs(y) < 1e-6
    assert abs(z) < 1e-6

    monkeypatch.setenv("N2YO_API_KEY", "secret-n2yo-key-123")

    class MockN2YOSession:
        def get(self, url, params=None, timeout=15):
            assert params["apiKey"] == "secret-n2yo-key-123"

            class Resp:
                def raise_for_status(self):
                    return None

                def json(self):
                    return {
                        "info": {"transactionscount": 12},
                        "positions": [
                            {
                                "satlatitude": 10.0,
                                "satlongitude": 20.0,
                                "sataltitude": 420.0,
                                "timestamp": int(NOW.timestamp()),
                            }
                        ],
                    }

            return Resp()

    comp_live = N2YOComparator(session=MockN2YOSession())
    res_live = comp_live.fetch_position(25544, now_utc=NOW)
    assert res_live["available"] is True
    assert "secret-n2yo-key-123" not in json.dumps(res_live)
    assert "secret-n2yo-key-123" not in json.dumps(comp_live.status_summary())


def test_sanjaya_service_freshness_propagation_and_http_api(tmp_path, monkeypatch):
    monkeypatch.setenv("SPACETRACK_PASSWORD", "do-not-leak-st")
    monkeypatch.setenv("N2YO_API_KEY", "do-not-leak-n2yo")

    cat_path = tmp_path / "omm_catalogue.json"
    meta_path = tmp_path / "omm_metadata.json"
    ev_path = tmp_path / "conjunction_events.json"

    class NoNetworkSession:
        def get(self, url, timeout=30):
            raise AssertionError(f"Unexpected network call during cooldown: {url}")

        def post(self, url, data=None, timeout=30):
            raise AssertionError(f"Unexpected network POST: {url}")

    real_now = datetime.now(timezone.utc)
    fresh_epoch = (real_now - timedelta(hours=2)).isoformat().replace("+00:00", "")
    fresh_omm = dict(BASE_OMM, EPOCH=fresh_epoch)
    cat_path.write_text(json.dumps([fresh_omm]), encoding="utf-8")
    meta_path.write_text(
        json.dumps({
            "timestamp": _iso(real_now - timedelta(minutes=20)),
            "group_statuses": [
                {
                    "group": "stations",
                    "retrieval_timestamp": _iso(real_now - timedelta(minutes=20)),
                    "last_success_utc": _iso(real_now - timedelta(minutes=20)),
                    "http_status": 200,
                    "valid": 1,
                }
            ],
            "data_epoch_range": {"earliest": fresh_epoch, "latest": fresh_epoch},
        }),
        encoding="utf-8",
    )
    ev_path.write_text(
        json.dumps({"metadata": {"generation_timestamp": _iso(real_now - timedelta(minutes=10)), "event_count": 0}, "events": []}),
        encoding="utf-8",
    )

    svc = SanjayaService(
        catalogue_path=cat_path,
        metadata_path=meta_path,
        events_path=ev_path,
        spacetrack_client=SpaceTrackClient(session=NoNetworkSession()),
        default_groups=("stations",),
        celestrak_session=NoNetworkSession(),
    )
    # Use a test without SpaceTrack env var during fallback test or verify SpaceTrack not called when env cleared
    monkeypatch.delenv("SPACETRACK_USER", raising=False)
    monkeypatch.delenv("SPACETRACK_IDENTITY", raising=False)
    monkeypatch.delenv("SPACETRACK_USERNAME", raising=False)

    pos_now = svc.propagate_current_positions(real_now)
    assert pos_now["metadata"]["successful_count"] == 1
    assert pos_now["metadata"]["generation_timestamp"] == _iso(real_now)

    fresh = svc.compute_freshness(real_now)
    assert fresh["freshness_state"] == "LIVE PROPAGATION"
    assert fresh["last_provider_retrieval_utc"] == _iso(real_now - timedelta(minutes=20))
    assert fresh["last_successful_propagation_utc"] == _iso(real_now)
    assert fresh["last_conjunction_screening_utc"] == _iso(real_now - timedelta(minutes=10))
    assert "not live sensor observations" in fresh["prediction_notice"]

    # Check DATA REFRESH DUE (> 2h retrieval) and STALE ELEMENTS (> 48h element epoch) when SGP4 is active
    svc.propagate_current_positions(real_now + timedelta(hours=3))
    assert svc.compute_freshness(real_now + timedelta(hours=3))["freshness_state"] == "DATA REFRESH DUE"
    svc.propagate_current_positions(real_now + timedelta(hours=60))
    assert svc.compute_freshness(real_now + timedelta(hours=60))["freshness_state"] == "STALE ELEMENTS"
    svc.propagate_current_positions(real_now)

    # Full HTTP server round-trip & secret leak check
    server = create_server(host="127.0.0.1", port=0, service=svc)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=5) as resp:
            body = resp.read().decode("utf-8")
            assert "do-not-leak-st" not in body
            assert "do-not-leak-n2yo" not in body
            payload = json.loads(body)
            assert len(payload["catalogue"]) == 1
            assert payload["positions"]["metadata"]["successful_count"] == 1

        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/refresh", data=b"", method="POST")
        with urllib.request.urlopen(req, timeout=5) as resp:
            refresh_payload = json.loads(resp.read().decode("utf-8"))
            assert refresh_payload["refreshed"] is False
            assert "2-hour" in refresh_payload["reason"]
    finally:
        server.shutdown()
        server.server_close()


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def test_global_freshness_cached_groups_and_403_stay_live_propagation(tmp_path):
    """Cached groups within 2h and a 403-skipped group must NOT force LAST KNOWN DATA."""
    cat_path = tmp_path / "omm_catalogue.json"
    meta_path = tmp_path / "omm_metadata.json"
    ev_path = tmp_path / "conjunction_events.json"

    real_now = datetime.now(timezone.utc)
    fresh_epoch = (real_now - timedelta(hours=3.9)).isoformat().replace("+00:00", "")
    stale_epoch = (real_now - timedelta(hours=72.0)).isoformat().replace("+00:00", "")

    cat_path.write_text(
        json.dumps([
            dict(BASE_OMM, NORAD_CAT_ID=25544, EPOCH=fresh_epoch),
            dict(BASE_OMM, NORAD_CAT_ID=32138, OBJECT_NAME="OLD DEB", EPOCH=stale_epoch, SOURCE_GROUPS=["fengyun-1c-debris"]),
        ]),
        encoding="utf-8",
    )
    meta_path.write_text(
        json.dumps({
            "timestamp": _iso(real_now - timedelta(minutes=12)),  # 0.2h ago
            "last_refresh_attempt_utc": _iso(real_now - timedelta(minutes=5)),
            "refreshed_from_network": False,
            "group_statuses": [
                {
                    "group": "stations",
                    "retrieval_timestamp": _iso(real_now - timedelta(minutes=12)),
                    "last_success_utc": _iso(real_now - timedelta(minutes=12)),
                    "http_status": 200,
                    "valid": 1,
                    "skipped": True,
                    "skip_reason": "within 2-hour update interval (6480s remaining)",
                },
                {
                    "group": "active",
                    "http_status": 403,
                    "forbidden_403": True,
                    "skipped": True,
                    "error": "HTTP error 403",
                },
                {
                    "group": "fengyun-1c-debris",
                    "retrieval_timestamp": _iso(real_now - timedelta(minutes=12)),
                    "last_success_utc": _iso(real_now - timedelta(minutes=12)),
                    "http_status": 200,
                    "valid": 1,
                    "skipped": True,
                    "skip_reason": "within 2-hour update interval (6480s remaining)",
                },
            ],
            "data_epoch_range": {"earliest": stale_epoch, "latest": fresh_epoch},
        }),
        encoding="utf-8",
    )
    ev_path.write_text(json.dumps({"metadata": {"generation_timestamp": _iso(real_now)}, "events": []}), encoding="utf-8")

    svc = SanjayaService(catalogue_path=cat_path, metadata_path=meta_path, events_path=ev_path)
    # Without any current propagation yet -> LAST KNOWN DATA
    assert svc.compute_freshness(real_now)["freshness_state"] == "LAST KNOWN DATA"

    # Once SGP4 propagates current UTC -> LIVE PROPAGATION (not LAST KNOWN DATA or SOURCE UNAVAILABLE)
    svc.propagate_current_positions(real_now)
    fresh = svc.compute_freshness(real_now)
    assert fresh["freshness_state"] == "LIVE PROPAGATION"
    assert fresh["object_freshness_counts"] == {"fresh": 1, "aging": 0, "stale": 1, "unknown": 0}

    # Approaching / due refresh threshold (1.85h and 2.5h) -> DATA REFRESH DUE
    # Shift last_successful_propagation_utc by propagating at those simulated times
    svc.propagate_current_positions(real_now + timedelta(hours=1, minutes=51))
    assert svc.compute_freshness(real_now + timedelta(hours=1, minutes=51))["freshness_state"] == "DATA REFRESH DUE"

    # Exceeding element staleness threshold (>= 48h) -> STALE ELEMENTS
    svc.propagate_current_positions(real_now + timedelta(hours=50))
    assert svc.compute_freshness(real_now + timedelta(hours=50))["freshness_state"] == "STALE ELEMENTS"


def test_source_unavailable_when_all_relevant_groups_fail(tmp_path):
    cat_path = tmp_path / "omm_catalogue.json"
    meta_path = tmp_path / "omm_metadata.json"
    ev_path = tmp_path / "conjunction_events.json"

    real_now = datetime.now(timezone.utc)
    cat_path.write_text(json.dumps([BASE_OMM]), encoding="utf-8")
    meta_path.write_text(
        json.dumps({
            "timestamp": None,
            "refreshed_from_network": False,
            "group_statuses": [
                {"group": "stations", "http_status": 503, "valid": 0, "error": "HTTP error 503"},
                {"group": "active", "http_status": 403, "forbidden_403": True, "skipped": True, "error": "HTTP error 403"},
            ],
            "data_epoch_range": {"earliest": BASE_OMM["EPOCH"], "latest": BASE_OMM["EPOCH"]},
        }),
        encoding="utf-8",
    )
    ev_path.write_text(json.dumps({"metadata": {}, "events": []}), encoding="utf-8")

    svc = SanjayaService(catalogue_path=cat_path, metadata_path=meta_path, events_path=ev_path)
    svc.propagate_current_positions(real_now)
    assert svc.compute_freshness(real_now)["freshness_state"] == "SOURCE UNAVAILABLE"

    # Empty catalogue -> SOURCE UNAVAILABLE
    cat_path.write_text("[]", encoding="utf-8")
    svc.reload_from_disk()
    assert svc.compute_freshness(real_now)["freshness_state"] == "SOURCE UNAVAILABLE"
