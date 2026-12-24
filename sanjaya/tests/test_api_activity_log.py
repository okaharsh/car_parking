"""Tests for TASK-NC-02: Retasking activity audit export and strict API query/body bounds."""

from __future__ import annotations

import csv
import io
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

from backend.ingestion.fetch_omm import CATALOGUE_PATH, METADATA_PATH
from backend.main import SanjayaService, _activity_log_to_csv, _sanitize_csv_cell, create_server


def _http_request(url: str, *, method: str = "GET", body: dict | None = None) -> tuple[int, dict[str, str], bytes]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, dict(resp.headers.items()), resp.read()
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers.items()), err.read()


def _start_test_server(tmp_path: Path):
    events_file = tmp_path / "events.json"
    events_file.write_text("{}", encoding="utf-8")
    svc = SanjayaService(
        catalogue_path=Path(CATALOGUE_PATH),
        metadata_path=Path(METADATA_PATH),
        events_path=events_file,
    )
    server = create_server(host="127.0.0.1", port=0, service=svc)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return svc, server, f"http://127.0.0.1:{port}"


def test_csv_formula_injection_sanitization():
    assert _sanitize_csv_cell("=CMD|' /C calc'!A0") == "'=CMD|' /C calc'!A0"
    assert _sanitize_csv_cell("+SUM(A1:A2)") == "'+SUM(A1:A2)"
    assert _sanitize_csv_cell("-2+3") == "'-2+3"
    assert _sanitize_csv_cell("@SUM(1+1)") == "'@SUM(1+1)"
    assert _sanitize_csv_cell("\t=1+1") == "'\t=1+1"
    assert _sanitize_csv_cell("  =HYPERLINK()") == "'  =HYPERLINK()"
    assert _sanitize_csv_cell("COSMOS 2251 DEB") == "COSMOS 2251 DEB"
    assert _sanitize_csv_cell(42) == "42"
    assert _sanitize_csv_cell(-12.5) == "-12.5"
    assert _sanitize_csv_cell(-3) == "-3"
    assert _sanitize_csv_cell(False) == "false"

    payload = {
        "simulation_label": "SIMULATED",
        "provenance": {
            "catalogue_elements": "PUBLIC",
            "orbital_propagation": "PREDICTED",
        },
        "scope": "single_pair",
        "active_policy": "DECISION_IMPACT",
        "scenario": {
            "norad_a": 30802,
            "name_a": "=BAD_NAME",
            "norad_b": 33741,
            "name_b": "@BAD_B",
            "station_name": "Almaty",
        },
        "entries": [
            {
                "slot": 1,
                "offset_seconds": -60.0,
                "timestamp_utc": "2026-12-07T00:01:00Z",
                "simulation_label": "SIMULATED",
                "policy": "+EVIL_POLICY",
                "target": "object_a",
                "norad_id": 30802,
                "measurement_mode": "range_only",
                "light_time_model": "instantaneous",
                "elevation_deg": 45.0,
                "azimuth_deg": 120.0,
                "nis": 0.5,
                "pre_pos_rss_std_km": 1.2,
                "post_pos_rss_std_km": 0.4,
                "pre_vel_rss_std_km_s": 0.002,
                "post_vel_rss_std_km_s": 0.001,
                "posterior_is_psd": True,
                "z_meas": [1000.0],
                "h_pred": [999.9],
                "innovation": [-0.1],
            }
        ],
    }
    csv_text = _activity_log_to_csv(payload)
    rows = list(csv.DictReader(io.StringIO(csv_text)))
    assert len(rows) == 1
    assert rows[0]["name_a"] == "'=BAD_NAME"
    assert rows[0]["name_b"] == "'@BAD_B"
    assert rows[0]["policy"] == "'+EVIL_POLICY"
    assert rows[0]["offset_seconds"] == "-60.0"
    assert rows[0]["catalogue_provenance"] == "PUBLIC"
    assert rows[0]["propagation_provenance"] == "PREDICTED"


def test_activity_log_endpoint_json_csv_and_readonly(tmp_path: Path):
    svc, server, base_url = _start_test_server(tmp_path)
    try:
        # Empty initial log returns 200 with provenance and empty entries
        status, _, body = _http_request(f"{base_url}/api/retasking/activity-log")
        assert status == 200
        initial = json.loads(body.decode("utf-8"))
        assert initial["simulation_label"] == "SIMULATED"
        assert initial["provenance"]["catalogue_elements"] == "PUBLIC"
        assert initial["provenance"]["orbital_propagation"] == "PREDICTED"
        assert initial["provenance"]["sensor_observations"] == "SIMULATED"
        assert initial["scope"] == "single_pair"
        assert initial["collision_probability_valid"] is False
        assert initial["autonomous_collision_avoidance"] is False
        assert initial["entry_count"] == 0
        assert initial["entries"] == []

        # Initial CSV export returns headers cleanly
        status, headers, csv_body = _http_request(f"{base_url}/api/retasking/activity-log?format=csv")
        assert status == 200
        assert "text/csv" in headers.get("Content-Type", "")
        reader = csv.reader(io.StringIO(csv_body.decode("utf-8")))
        header_row = next(reader)
        assert "slot" in header_row and "nis" in header_row
        assert list(reader) == []

        # Invalid format rejected cleanly (including empty string)
        for bad_fmt in ("xml", ""):
            status, _, bad_body = _http_request(f"{base_url}/api/retasking/activity-log?format={bad_fmt}")
            assert status == 400
            assert "Invalid format" in json.loads(bad_body.decode("utf-8"))["error"]

        # Trigger scenario reset + single simulated observation, then export read-only
        status, _, _ = _http_request(
            f"{base_url}/api/retasking/reset",
            method="POST",
            body={"manoeuvre_object": "object_b", "delta_v_m_s": 0.5, "policy": "DECISION_IMPACT"},
        )
        assert status == 200
        status, _, _ = _http_request(f"{base_url}/api/retasking/observe", method="POST", body={})
        assert status == 200

        state_before = svc.get_retasking_service().get_state()
        status, _, json_body = _http_request(f"{base_url}/api/retasking/activity-log?format=json")
        assert status == 200
        exported = json.loads(json_body.decode("utf-8"))
        assert exported["entry_count"] == 1
        assert exported["entries"][0]["simulation_label"] == "SIMULATED"
        assert exported["entries"][0]["norad_id"] in (30802, 33741)

        # Read-only guarantee: progress and observation_log unchanged after GET export
        state_after = svc.get_retasking_service().get_state()
        assert state_after["progress"] == state_before["progress"]
        assert state_after["observation_log"] == state_before["observation_log"]

        status, _, csv_body_after = _http_request(f"{base_url}/api/retasking/activity-log?format=csv")
        assert status == 200
        csv_rows = list(csv.DictReader(io.StringIO(csv_body_after.decode("utf-8"))))
        assert len(csv_rows) == 1
        assert csv_rows[0]["simulation_label"] == "SIMULATED"
        assert csv_rows[0]["catalogue_provenance"] == "PUBLIC"
        assert csv_rows[0]["propagation_provenance"] == "PREDICTED"
        assert csv_rows[0]["observation_provenance"] == "SIMULATED"
        assert csv_rows[0]["scope"] == "single_pair"
    finally:
        server.shutdown()
        server.server_close()


def test_api_query_and_body_bounds_hardening(tmp_path: Path):
    svc, server, base_url = _start_test_server(tmp_path)
    try:
        # /api/compare/n2yo rejects invalid norad_id values
        for bad_norad in ("0", "-5", "25544.9", "abc", ""):
            status, _, body = _http_request(f"{base_url}/api/compare/n2yo?norad_id={bad_norad}")
            assert status == 400, f"expected 400 for norad_id={bad_norad!r}, got {status}"
            parsed = json.loads(body.decode("utf-8"))
            assert parsed["available"] is False
            assert "norad_id" in parsed["error"]

        # /api/retasking/compare GET bounds: 1 <= n_trials <= 50, strict int
        for bad_trials in ("0", "-2", "51", "1.5", "abc", ""):
            status, _, body = _http_request(f"{base_url}/api/retasking/compare?n_trials={bad_trials}")
            assert status == 400, f"expected 400 for GET n_trials={bad_trials!r}, got {status}"
            assert "n_trials" in json.loads(body.decode("utf-8"))["error"]

        status, _, _ = _http_request(f"{base_url}/api/retasking/compare?n_trials=1&seed=1.5")
        assert status == 400

        # /api/retasking/compare POST bounds: bool and out-of-range rejected
        for bad_payload in (
            {"n_trials": True},
            {"n_trials": False},
            {"n_trials": 0},
            {"n_trials": 51},
            {"n_trials": 2.5},
            {"n_trials": 1, "seed": True},
        ):
            status, _, _ = _http_request(
                f"{base_url}/api/retasking/compare",
                method="POST",
                body=bad_payload,
            )
            assert status == 400, f"expected 400 for POST payload={bad_payload!r}, got {status}"
    finally:
        server.shutdown()
        server.server_close()
