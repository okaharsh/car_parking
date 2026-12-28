"""Tests for TASK-NC-04: Read-only diagnostics, object lookup, conjunction query/export, and refresh validation."""

from __future__ import annotations

import csv
import io
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

from backend.ingestion.fetch_omm import CATALOGUE_PATH, METADATA_PATH
from backend.main import SanjayaService, create_server


def _http_request(
    url: str,
    *,
    method: str = "GET",
    body: dict | None = None,
    raw_body: bytes | None = None,
) -> tuple[int, dict[str, str], bytes]:
    if raw_body is not None:
        data = raw_body
        headers = {"Content-Type": "application/json"}
    elif body is not None:
        data = json.dumps(body).encode("utf-8")
        headers = {"Content-Type": "application/json"}
    else:
        data = None
        headers = {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, dict(resp.headers.items()), resp.read()
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers.items()), err.read()


def _sample_events_payload() -> dict:
    return {
        "metadata": {
            "generation_timestamp": "2026-12-09T13:31:41.480493Z",
            "screening_scope": "FULL_CATALOGUE",
            "event_count": 3,
            "collision_probability": "unavailable: OMM data provides no covariance",
        },
        "events": [
            {
                "object_a": {
                    "object_name": "=CMD|' /C calc'!A0",
                    "norad_cat_id": 30802,
                    "object_id": "+1999-025MR",
                    "epoch": "2026-12-08T17:43:28.528032Z",
                    "data_freshness": "FRESH",
                },
                "object_b": {
                    "object_name": "@BAD_TARGET",
                    "norad_cat_id": 33741,
                    "object_id": "-1997-051SY",
                    "epoch": "2026-12-07T21:29:07.133280Z",
                    "data_freshness": "AGING",
                },
                "tca_utc": "2026-12-09T16:51:18.086106Z",
                "tca_at_window_edge": False,
                "miss_distance_km": 0.4337,
                "relative_velocity_km_s": 15.02,
                "range_rate_at_tca_km_s": -0.0042,
                "risk_band": "PROTOTYPE_HIGH_ALERT",
                "encounter_type": "\t=FAST_CROSSING",
                "retasking_supported": True,
                "screening_method": "vectorized SGP4 + cKDTree",
                "collision_probability": "unavailable: OMM data provides no covariance",
            },
            {
                "object_a": {
                    "object_name": "FENGYUN 1C DEB",
                    "norad_cat_id": 31997,
                    "object_id": "1999-025CQA",
                    "epoch": "2026-12-04T16:15:34.997760Z",
                    "data_freshness": "STALE",
                },
                "object_b": {
                    "object_name": "FENGYUN 3D",
                    "norad_cat_id": 43010,
                    "object_id": "2017-072A",
                    "epoch": "2026-12-09T06:36:18.850752Z",
                    "data_freshness": "FRESH",
                },
                "tca_utc": "2026-12-09T17:10:00.000000Z",
                "tca_at_window_edge": False,
                "miss_distance_km": 2.5,
                "relative_velocity_km_s": 11.4,
                "range_rate_at_tca_km_s": 0.0011,
                "risk_band": "PROTOTYPE_MEDIUM_ALERT",
                "encounter_type": "FAST_CROSSING",
                "retasking_supported": False,
                "screening_method": "vectorized SGP4 + cKDTree",
                "collision_probability": "unavailable: OMM data provides no covariance",
            },
            {
                "object_a": {
                    "object_name": "STARLINK-1000",
                    "norad_cat_id": 44713,
                    "object_id": "2019-074A",
                    "epoch": "2026-12-09T08:00:00.000000Z",
                    "data_freshness": "FRESH",
                },
                "object_b": {
                    "object_name": "COSMOS 2251 DEB",
                    "norad_cat_id": 30802,
                    "object_id": "1993-036SX",
                    "epoch": "2026-12-08T12:00:00.000000Z",
                    "data_freshness": "FRESH",
                },
                "tca_utc": "2026-12-09T17:20:00.000000Z",
                "tca_at_window_edge": True,
                "miss_distance_km": 8.2,
                "relative_velocity_km_s": 7.9,
                "range_rate_at_tca_km_s": 0.0,
                "risk_band": "PROTOTYPE_LOW_ALERT",
                "encounter_type": "FAST_CROSSING",
                "retasking_supported": False,
                "screening_method": "vectorized SGP4 + cKDTree",
                "collision_probability": "unavailable: OMM data provides no covariance",
            },
        ],
    }


def _start_test_server(
    tmp_path: Path,
    *,
    catalogue_path: Path = Path(CATALOGUE_PATH),
    metadata_path: Path = Path(METADATA_PATH),
    events_payload: dict | None = None,
):
    events_file = tmp_path / "events.json"
    events_file.write_text(
        json.dumps(events_payload if events_payload is not None else _sample_events_payload()),
        encoding="utf-8",
    )
    svc = SanjayaService(
        catalogue_path=catalogue_path,
        metadata_path=metadata_path,
        events_path=events_file,
    )
    server = create_server(host="127.0.0.1", port=0, service=svc)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return svc, server, f"http://127.0.0.1:{port}"


def test_health_endpoint_ok_and_degraded(tmp_path: Path):
    svc, server, base_url = _start_test_server(tmp_path)
    try:
        status, _, body = _http_request(f"{base_url}/api/health")
        assert status == 200
        payload = json.loads(body.decode("utf-8"))
        assert payload["status"] == "ok"
        assert isinstance(payload["server_utc"], str) and payload["server_utc"].endswith("Z")
        assert payload["freshness_state"] != "SOURCE UNAVAILABLE"
        assert payload["catalogue_count"] == len(svc.catalogue)
        assert payload["catalogue_count"] > 0
        assert payload["propagated_count"] == 0
        assert payload["conjunction_count"] == 3
        assert payload["scope"] == "single_pair"
        assert payload["collision_probability_valid"] is False
        assert payload["autonomous_collision_avoidance"] is False
        assert payload["provenance"] == {
            "catalogue_elements": "PUBLIC",
            "orbital_propagation": "PREDICTED",
            "sensor_observations": "SIMULATED",
        }

        # Propagate once via /api/positions and confirm propagated_count updates
        pos_status, _, _ = _http_request(f"{base_url}/api/positions")
        assert pos_status == 200
        status2, _, body2 = _http_request(f"{base_url}/api/health")
        assert status2 == 200
        payload2 = json.loads(body2.decode("utf-8"))
        assert payload2["propagated_count"] > 0
    finally:
        server.shutdown()
        server.server_close()

    # Empty catalogue -> status == "degraded"
    empty_cat = tmp_path / "empty_cat.json"
    empty_meta = tmp_path / "empty_meta.json"
    empty_cat.write_text("[]", encoding="utf-8")
    empty_meta.write_text("{}", encoding="utf-8")
    _, deg_server, deg_url = _start_test_server(
        tmp_path,
        catalogue_path=empty_cat,
        metadata_path=empty_meta,
        events_payload={},
    )
    try:
        status, _, body = _http_request(f"{deg_url}/api/health")
        assert status == 200
        deg = json.loads(body.decode("utf-8"))
        assert deg["status"] == "degraded"
        assert deg["freshness_state"] == "SOURCE UNAVAILABLE"
        assert deg["catalogue_count"] == 0
        assert deg["conjunction_count"] == 0
        assert deg["collision_probability_valid"] is False
        assert deg["autonomous_collision_avoidance"] is False
    finally:
        deg_server.shutdown()
        deg_server.server_close()


def test_object_lookup_endpoint(tmp_path: Path):
    svc, server, base_url = _start_test_server(tmp_path)
    try:
        sample_norad = int(svc.catalogue[0]["NORAD_CAT_ID"])

        # Valid NORAD ID returns record + provenance + propagated TEME state
        status, _, body = _http_request(f"{base_url}/api/objects/{sample_norad}")
        assert status == 200
        obj = json.loads(body.decode("utf-8"))
        assert obj["norad_cat_id"] == sample_norad
        assert obj["provenance"] == {
            "orbital_elements": "PUBLIC",
            "trajectory": "PREDICTED",
        }
        assert obj["record"]["NORAD_CAT_ID"] == svc.catalogue[0]["NORAD_CAT_ID"]
        assert obj["orbital_element_epoch"] == svc.catalogue[0]["EPOCH"]
        prop = obj["propagated_state"]
        assert prop is not None
        assert prop["coordinate_frame"] == "TEME"
        assert set(prop["teme_position_km"].keys()) == {"x", "y", "z"}
        assert set(prop["teme_velocity_km_s"].keys()) == {"vx", "vy", "vz"}

        # Missing SATREC yields propagated_state = None cleanly
        with svc._lock:
            svc._satrec_cache.pop(sample_norad, None)
            svc._cached_positions_payload = None
        status_no_prop, _, body_no_prop = _http_request(f"{base_url}/api/objects/{sample_norad}")
        assert status_no_prop == 200
        assert json.loads(body_no_prop.decode("utf-8"))["propagated_state"] is None

        # Unknown NORAD ID -> 404
        status_404, _, body_404 = _http_request(f"{base_url}/api/objects/999999999")
        assert status_404 == 404
        assert "error" in json.loads(body_404.decode("utf-8"))

        # Invalid/non-positive/fractional IDs -> 400
        for bad_id in ("0", "-1", "25544.5", "abc", ""):
            status_400, _, body_400 = _http_request(f"{base_url}/api/objects/{bad_id}")
            assert status_400 == 400, f"expected 400 for /api/objects/{bad_id!r}, got {status_400}"
            assert "error" in json.loads(body_400.decode("utf-8"))
    finally:
        server.shutdown()
        server.server_close()


def test_skipped_policy_exposes_next_eligible_and_runs_local_rescreening(tmp_path: Path):
    from datetime import datetime, timezone
    from unittest.mock import patch

    stale_events = {
        "metadata": {
            "generation_timestamp": "2026-12-27T08:13:12Z",
            "window_start_utc": "2026-12-27T08:11:52Z",
            "window_end_utc": "2026-12-27T12:11:52Z",
            "event_count": 0,
        },
        "events": [],
    }
    svc, server, _ = _start_test_server(tmp_path, events_payload=stale_events)
    try:
        now = datetime(2026, 12, 27, 18, 0, 0, tzinfo=timezone.utc)
        screening_calls: list[datetime | None] = []

        def fake_screen(*, now_utc=None, expected_generation=None):
            screening_calls.append(now_utc)
            return {
                "executed": True,
                "updated": True,
                "status": "CURRENT",
                "window_start_utc": "2026-12-27T18:00:00Z",
                "window_end_utc": "2026-12-27T22:00:00Z",
            }

        with (
            patch.object(
                svc.live_ingestion,
                "refresh_catalogue",
                return_value={
                    "job_id": "job-policy-test",
                    "status": "SKIPPED_POLICY",
                    "fetched_count": 0,
                    "valid_count": 0,
                    "invalid_count": 0,
                    "updated_count": 0,
                    "preserved_count": len(svc.catalogue),
                    "providers": {"celestrak": {"groups": []}},
                },
            ),
            patch.object(
                svc.live_ingestion,
                "get_scheduler_status",
                return_value={
                    "scheduler_running": True,
                    "scheduler_enabled": True,
                    "last_successful_fetch": "2026-12-27T17:58:31Z",
                    "next_scheduled_check": "2026-12-27T19:58:31Z",
                },
            ),
            patch.object(svc, "run_conjunction_screening", side_effect=fake_screen),
        ):
            res = svc.refresh_catalogue(now_utc=now, run_screening=True)

        assert res["status"] == "SKIPPED_POLICY"
        assert res["elements_updated"] is False
        assert res["http_fetch_succeeded"] is False
        assert res["next_eligible_refresh_utc"] == "2026-12-27T19:58:31Z"
        assert res["remaining_policy_seconds"] == 7111
        assert "2026-12-27T19:58:31Z" in res["reason"]
        assert res["screening_executed"] is True
        assert len(screening_calls) == 1
        assert screening_calls[0] == now
    finally:
        server.shutdown()
        server.server_close()


def test_conjunctions_query_and_filtering(tmp_path: Path):
    _, server, base_url = _start_test_server(tmp_path)
    try:
        # Unfiltered query
        status, _, body = _http_request(f"{base_url}/api/conjunctions")
        assert status == 200
        data = json.loads(body.decode("utf-8"))
        assert isinstance(data["generated_utc"], str) and data["generated_utc"].endswith("Z")
        assert data["provenance"] == {
            "catalogue_elements": "PUBLIC",
            "conjunction_screening": "PREDICTED",
        }
        assert data["collision_probability_valid"] is False
        assert data["autonomous_collision_avoidance"] is False
        assert data["metadata"]["screening_scope"] == "FULL_CATALOGUE"
        assert data["total_events"] == 3
        assert data["returned_events"] == 3
        assert len(data["events"]) == 3

        # Case-insensitive risk_band filter
        status, _, body = _http_request(f"{base_url}/api/conjunctions?risk_band=prototype_high_alert")
        assert status == 200
        band_data = json.loads(body.decode("utf-8"))
        assert band_data["total_events"] == 1
        assert band_data["returned_events"] == 1
        assert band_data["events"][0]["risk_band"] == "PROTOTYPE_HIGH_ALERT"

        # retasking_only=true and false
        status, _, body = _http_request(f"{base_url}/api/conjunctions?retasking_only=true")
        assert status == 200
        rt_true = json.loads(body.decode("utf-8"))
        assert rt_true["total_events"] == 1
        assert rt_true["events"][0]["retasking_supported"] is True

        status, _, body = _http_request(f"{base_url}/api/conjunctions?retasking_only=false")
        assert status == 200
        rt_false = json.loads(body.decode("utf-8"))
        assert rt_false["total_events"] == 2
        assert all(ev["retasking_supported"] is False for ev in rt_false["events"])

        # norad_id matches object_a or object_b
        status, _, body = _http_request(f"{base_url}/api/conjunctions?norad_id=30802")
        assert status == 200
        norad_data = json.loads(body.decode("utf-8"))
        assert norad_data["total_events"] == 2

        # limit truncates returned_events while preserving filtered total_events
        status, _, body = _http_request(f"{base_url}/api/conjunctions?norad_id=30802&limit=1")
        assert status == 200
        lim_data = json.loads(body.decode("utf-8"))
        assert lim_data["total_events"] == 2
        assert lim_data["returned_events"] == 1
        assert len(lim_data["events"]) == 1

        # Reject invalid query parameters cleanly with 400
        for bad_query in (
            "risk_band=",
            "retasking_only=1",
            "retasking_only=yes",
            "retasking_only=",
            "norad_id=0",
            "norad_id=-5",
            "norad_id=25544.5",
            "norad_id=abc",
            "norad_id=",
            "limit=0",
            "limit=-1",
            "limit=501",
            "limit=2.5",
            "limit=abc",
            "limit=",
        ):
            status_bad, _, body_bad = _http_request(f"{base_url}/api/conjunctions?{bad_query}")
            assert status_bad == 400, f"expected 400 for ?{bad_query}, got {status_bad}"
            assert "error" in json.loads(body_bad.decode("utf-8"))
    finally:
        server.shutdown()
        server.server_close()


def test_conjunctions_export_json_csv_and_formula_safety(tmp_path: Path):
    _, server, base_url = _start_test_server(tmp_path)
    try:
        # Invalid/empty format rejected with 400
        for bad_fmt in ("xml", ""):
            status, _, body = _http_request(f"{base_url}/api/conjunctions/export?format={bad_fmt}")
            assert status == 400
            assert "error" in json.loads(body.decode("utf-8"))

        # JSON export with filter
        status, _, body = _http_request(
            f"{base_url}/api/conjunctions/export?format=json&retasking_only=true"
        )
        assert status == 200
        exported = json.loads(body.decode("utf-8"))
        assert exported["provenance"] == {
            "catalogue_elements": "PUBLIC",
            "conjunction_screening": "PREDICTED",
        }
        assert exported["collision_probability_valid"] is False
        assert exported["autonomous_collision_avoidance"] is False
        assert exported["entries_count"] == 1
        assert len(exported["events"]) == 1

        # CSV export with formula-injection escaping and unquoted numeric values
        status, headers, csv_bytes = _http_request(
            f"{base_url}/api/conjunctions/export?format=csv&norad_id=30802"
        )
        assert status == 200
        assert "text/csv" in headers.get("Content-Type", "")
        assert "sanjaya_conjunction_events.csv" in headers.get("Content-Disposition", "")
        rows = list(csv.DictReader(io.StringIO(csv_bytes.decode("utf-8"))))
        assert len(rows) == 2

        first = rows[0]
        # Untrusted text cells with formula prefixes are neutralized
        assert first["object_a_name"] == "'=CMD|' /C calc'!A0"
        assert first["object_a_object_id"] == "'+1999-025MR"
        assert first["object_b_name"] == "'@BAD_TARGET"
        assert first["object_b_object_id"] == "'-1997-051SY"
        assert first["encounter_type"] == "'\t=FAST_CROSSING"

        # Numeric cells remain numeric (not quoted with leading apostrophe, even when negative)
        assert first["object_a_norad_cat_id"] == "30802"
        assert first["object_b_norad_cat_id"] == "33741"
        assert first["miss_distance_km"] == "0.4337"
        assert first["relative_velocity_km_s"] == "15.02"
        assert first["range_rate_at_tca_km_s"] == "-0.0042"

        # Provenance and non-Pc guarantees
        assert first["catalogue_provenance"] == "PUBLIC"
        assert first["screening_provenance"] == "PREDICTED"
        assert first["collision_probability"] == "unavailable: OMM data provides no covariance"
    finally:
        server.shutdown()
        server.server_close()


def test_refresh_post_body_validation(tmp_path: Path):
    svc, server, base_url = _start_test_server(tmp_path)
    calls: list[bool] = []

    def fake_refresh_catalogue(*, run_screening: bool = True, **_kwargs):
        calls.append(run_screening)
        return {"refreshed": False, "run_screening": run_screening}

    svc.refresh_catalogue = fake_refresh_catalogue  # type: ignore[method-assign]
    try:
        # Empty body preserves default run_screening=True
        status, _, body = _http_request(f"{base_url}/api/refresh", method="POST")
        assert status == 200
        assert json.loads(body.decode("utf-8"))["run_screening"] is True

        # Explicit {} preserves default run_screening=True
        status, _, body = _http_request(f"{base_url}/api/refresh", method="POST", body={})
        assert status == 200
        assert json.loads(body.decode("utf-8"))["run_screening"] is True

        # Explicit {"run_screening": false}
        status, _, body = _http_request(
            f"{base_url}/api/refresh",
            method="POST",
            body={"run_screening": False},
        )
        assert status == 200
        assert json.loads(body.decode("utf-8"))["run_screening"] is False
        assert calls == [True, True, False]

        # Malformed JSON, non-object JSON, unknown keys, and non-bool run_screening -> 400
        for bad_raw in (b"{bad json", b"[1, 2, 3]"):
            status_bad, _, body_bad = _http_request(
                f"{base_url}/api/refresh",
                method="POST",
                raw_body=bad_raw,
            )
            assert status_bad == 400
            assert "error" in json.loads(body_bad.decode("utf-8"))

        for bad_body in (
            {"unknown_key": 1},
            {"run_screening": "false"},
            {"run_screening": 1},
            {"run_screening": None},
        ):
            status_bad, _, body_bad = _http_request(
                f"{base_url}/api/refresh",
                method="POST",
                body=bad_body,
            )
            assert status_bad == 400, f"expected 400 for {bad_body!r}, got {status_bad}"
            assert "error" in json.loads(body_bad.decode("utf-8"))

        # None of the invalid requests should have invoked refresh_catalogue
        assert calls == [True, True, False]
    finally:
        server.shutdown()
        server.server_close()
