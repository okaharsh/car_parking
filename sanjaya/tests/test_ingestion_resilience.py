"""Resilience and validation tests for OMM, Space-Track SATCAT, and N2YO ingestion."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

import pytest

from backend.ingestion import fetch_omm
from backend.ingestion.n2yo import N2YOComparator
from backend.ingestion.spacetrack import MIN_GP_REFRESH_SECONDS, SOURCE, SpaceTrackClient

BASE_OMM = {
    "OBJECT_NAME": "ISS (ZARYA)",
    "OBJECT_ID": "1998-067A",
    "EPOCH": "2026-12-07T12:00:00Z",
    "MEAN_MOTION": 15.5,
    "ECCENTRICITY": 0.0005,
    "INCLINATION": 51.64,
    "RA_OF_ASC_NODE": 12.3456,
    "ARG_OF_PERICENTER": 234.5678,
    "MEAN_ANOMALY": 123.4567,
    "NORAD_CAT_ID": 25544,
}


@pytest.mark.parametrize(
    "overrides",
    [
        {"INCLINATION": 0.0, "RA_OF_ASC_NODE": 0.0, "ARG_OF_PERICENTER": 0.0, "MEAN_ANOMALY": 0.0},
        {"INCLINATION": 180.0, "RA_OF_ASC_NODE": 360.0, "ARG_OF_PERICENTER": 360.0, "MEAN_ANOMALY": 360.0},
        {"INCLINATION": "0", "RA_OF_ASC_NODE": "360", "ARG_OF_PERICENTER": "180", "MEAN_ANOMALY": "0"},
    ],
)
def test_validate_record_accepts_celestrak_boundary_angles(overrides):
    assert fetch_omm.validate_record(dict(BASE_OMM, **overrides))


@pytest.mark.parametrize(
    "field,bad_value",
    [
        ("INCLINATION", -0.01),
        ("INCLINATION", 180.01),
        ("RA_OF_ASC_NODE", -0.01),
        ("RA_OF_ASC_NODE", 360.01),
        ("ARG_OF_PERICENTER", -1.0),
        ("ARG_OF_PERICENTER", 360.5),
        ("MEAN_ANOMALY", -5.0),
        ("MEAN_ANOMALY", 999.0),
    ],
)
def test_validate_record_rejects_out_of_range_orbital_angles(field, bad_value):
    assert not fetch_omm.validate_record(dict(BASE_OMM, **{field: bad_value}))


def test_summarize_catalogue_and_cli_summary_run_offline(tmp_path, monkeypatch, capsys):
    records = [
        dict(BASE_OMM, OBJECT_TYPE="PAYLOAD", SOURCE_GROUPS=["stations"]),
        dict(
            BASE_OMM,
            NORAD_CAT_ID=43013,
            OBJECT_NAME="NOAA 20",
            EPOCH="2026-12-08T12:00:00Z",
            SOURCE_GROUPS=["weather"],
        ),
    ]
    metadata = {
        "timestamp": "2026-12-08T13:00:00Z",
        "last_refresh_attempt_utc": "2026-12-08T13:00:00Z",
    }

    summary = fetch_omm.summarize_catalogue(records, metadata)
    assert summary == {
        "record_count": 2,
        "object_type_counts": {"PAYLOAD": 1, "UNKNOWN": 1},
        "source_group_counts": {"stations": 1, "weather": 1},
        "data_epoch_range": {
            "earliest": "2026-12-07T12:00:00Z",
            "latest": "2026-12-08T12:00:00Z",
        },
        "last_retrieval_utc": "2026-12-08T13:00:00Z",
        "provenance": "PUBLIC",
    }

    cat_path = tmp_path / "omm_catalogue.json"
    meta_path = tmp_path / "omm_metadata.json"
    fetch_omm.save_catalogue(records, metadata, cat_path, meta_path)
    monkeypatch.setattr(fetch_omm, "CATALOGUE_PATH", cat_path)
    monkeypatch.setattr(fetch_omm, "METADATA_PATH", meta_path)

    def fail_network(*args, **kwargs):
        raise AssertionError("network must not be called during --summary")

    monkeypatch.setattr(fetch_omm.requests, "get", fail_network)

    exit_code = fetch_omm.main(["--summary"])
    assert exit_code == 0
    out = capsys.readouterr().out
    parsed = json.loads(out)
    assert parsed == summary


def test_fetch_omm_cli_groups_validation_and_zero_arg_compat(tmp_path, monkeypatch, capsys):
    cat_path = tmp_path / "omm_catalogue.json"
    meta_path = tmp_path / "omm_metadata.json"
    monkeypatch.setattr(fetch_omm, "CATALOGUE_PATH", cat_path)
    monkeypatch.setattr(fetch_omm, "METADATA_PATH", meta_path)

    assert fetch_omm.main(["--groups", "   "]) == 1
    assert "non-empty" in capsys.readouterr().err

    called_groups: list[tuple[str, ...]] = []

    def fake_fetch_catalogue(*, groups=fetch_omm.DEFAULT_GROUPS, enforce_policy=True, **kwargs):
        assert enforce_policy is True
        called_groups.append(tuple(groups))
        return [dict(BASE_OMM, SOURCE_GROUPS=[groups[0]])], {
            "object_type_counts": {"UNKNOWN": 1},
            "source_group_counts": {groups[0]: 1},
            "duplicate_conflict_count": 0,
            "group_statuses": [],
        }

    monkeypatch.setattr(fetch_omm, "fetch_catalogue", fake_fetch_catalogue)

    assert fetch_omm.main(["--groups", "stations"]) == 0
    assert called_groups[-1] == ("stations",)

    assert fetch_omm.main() == 0
    assert called_groups[-1] == fetch_omm.DEFAULT_GROUPS


def test_spacetrack_fetch_satcat_metadata_resilience_and_secret_isolation(monkeypatch, caplog):
    monkeypatch.delenv("SPACETRACK_IDENTITY", raising=False)
    monkeypatch.delenv("SPACETRACK_USER", raising=False)
    monkeypatch.delenv("SPACETRACK_USERNAME", raising=False)
    monkeypatch.delenv("SPACETRACK_PASSWORD", raising=False)

    unconfigured = SpaceTrackClient()
    recs, st = unconfigured.fetch_satcat_metadata()
    assert recs == []
    assert st["status"] == "not_configured"
    assert st["source"] == SOURCE

    secret_user = "spacetrack-secret-user"
    secret_pass = "spacetrack-secret-pass"
    monkeypatch.setenv("SPACETRACK_IDENTITY", secret_user)
    monkeypatch.setenv("SPACETRACK_PASSWORD", secret_pass)

    class StubSession:
        def __init__(self, login_code=200, satcat_code=200, payload=None, json_exc=None):
            self.login_code = login_code
            self.satcat_code = satcat_code
            self.payload = payload
            self.json_exc = json_exc
            self.get_urls: list[str] = []

        def post(self, url, data=None, timeout=30):
            class Resp:
                status_code = self.login_code

                def raise_for_status(self_r):
                    return None

            return Resp()

        def get(self, url, timeout=30):
            self.get_urls.append(url)

            class Resp:
                status_code = self.satcat_code

                def raise_for_status(self_r):
                    return None

                def json(self_r):
                    if self.json_exc is not None:
                        raise self.json_exc
                    return self.payload

            return Resp()

    with caplog.at_level(logging.WARNING):
        # Invalid norad_ids
        bad_id_client = SpaceTrackClient(StubSession())
        for bad_ids in ([-1], [0], [25544.5], [True], ["abc"]):
            recs, st = bad_id_client.fetch_satcat_metadata(norad_ids=bad_ids)
            assert recs == [] and st["status"] == "error"

        # Auth failure on login and on GET
        recs, st = SpaceTrackClient(StubSession(login_code=401)).fetch_satcat_metadata()
        assert recs == [] and st["status"] == "auth_error"

        recs, st = SpaceTrackClient(StubSession(login_code=200, satcat_code=403)).fetch_satcat_metadata()
        assert recs == [] and st["status"] == "auth_error" and st["http_status"] == 403

        # HTTP 429 throttle
        recs, st = SpaceTrackClient(StubSession(login_code=200, satcat_code=429)).fetch_satcat_metadata()
        assert recs == [] and st["status"] == "throttled" and st["http_status"] == 429

        # Malformed JSON ValueError & TypeError
        recs, st = SpaceTrackClient(
            StubSession(json_exc=ValueError("bad json"))
        ).fetch_satcat_metadata()
        assert recs == [] and st["status"] == "error" and "JSON" in st["error"]

        recs, st = SpaceTrackClient(
            StubSession(json_exc=TypeError("non-json"))
        ).fetch_satcat_metadata()
        assert recs == [] and st["status"] == "error" and "JSON" in st["error"]

        # Valid SATCAT normalization & 1-hour rate limit window
        now0 = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
        session = StubSession(
            payload=[
                {
                    "NORAD_CAT_ID": "25544",
                    "SATNAME": " ISS (ZARYA) ",
                    "OBJECT_TYPE": "PAYLOAD",
                    "COUNTRY": "ISS",
                    "LAUNCH": "1998-11-20",
                    "DECAY": None,
                },
                {
                    "NORAD_CAT_ID": "not-an-id",
                    "SATNAME": "BAD",
                },
            ]
        )
        ok_client = SpaceTrackClient(session)
        recs, st = ok_client.fetch_satcat_metadata(norad_ids=[25544], now_utc=now0)
        assert st["status"] == "ok"
        assert st["valid"] == 1
        assert st["invalid"] == 1
        assert "NORAD_CAT_ID/25544/" in session.get_urls[0]
        assert recs == [
            {
                "NORAD_CAT_ID": 25544,
                "SATNAME": "ISS (ZARYA)",
                "OBJECT_TYPE": "PAYLOAD",
                "COUNTRY": "ISS",
                "LAUNCH": "1998-11-20",
                "DECAY": None,
                "SOURCE": "space-track",
            }
        ]

        # Throttled within MIN_GP_REFRESH_SECONDS, allowed after window
        recs_thr, st_thr = ok_client.fetch_satcat_metadata(
            norad_ids=[25544],
            now_utc=now0 + timedelta(seconds=MIN_GP_REFRESH_SECONDS - 10),
        )
        assert recs_thr == [] and st_thr["status"] == "throttled"

        recs_after, st_after = ok_client.fetch_satcat_metadata(
            norad_ids=[25544],
            now_utc=now0 + timedelta(seconds=MIN_GP_REFRESH_SECONDS + 1),
        )
        assert len(recs_after) == 1 and st_after["status"] == "ok"

        # Verify zero secrets leaked in logs or status_summary
        assert secret_user not in caplog.text
        assert secret_pass not in caplog.text
        summary_blob = json.dumps(ok_client.status_summary())
        assert secret_user not in summary_blob
        assert secret_pass not in summary_blob


def test_n2yo_fetch_position_rejects_unphysical_altitude_timestamp_and_typeerror(monkeypatch):
    monkeypatch.setenv("N2YO_API_KEY", "dummy-key")

    class StubSession:
        def __init__(self, payload=None, json_exc=None):
            self.payload = payload
            self.json_exc = json_exc

        def get(self, url, params=None, timeout=15):
            class Resp:
                def raise_for_status(self_r):
                    return None

                def json(self_r):
                    if self.json_exc is not None:
                        raise self.json_exc
                    return self.payload

            return Resp()

    # Non-JSON TypeError
    c_type = N2YOComparator(StubSession(json_exc=TypeError("unexpected none")))
    res_type = c_type.fetch_position(25544)
    assert res_type["available"] is False
    assert "JSON" in res_type["reason"]

    # Unphysical sataltitude < -100.0 km
    c_alt = N2YOComparator(
        StubSession(
            payload={
                "positions": [
                    {
                        "satlatitude": 0.0,
                        "satlongitude": 0.0,
                        "sataltitude": -100.1,
                        "timestamp": 1700000000,
                    }
                ]
            }
        )
    )
    res_alt = c_alt.fetch_position(25544)
    assert res_alt["available"] is False
    assert "sataltitude" in res_alt["reason"]

    # Invalid timestamp <= 0
    for bad_ts in (0, -100):
        c_ts = N2YOComparator(
            StubSession(
                payload={
                    "positions": [
                        {
                            "satlatitude": 0.0,
                            "satlongitude": 0.0,
                            "sataltitude": 400.0,
                            "timestamp": bad_ts,
                        }
                    ]
                }
            )
        )
        res_ts = c_ts.fetch_position(25544)
        assert res_ts["available"] is False
        assert "timestamp" in res_ts["reason"]

    # Boundary sataltitude == -100.0 km and valid positive timestamp succeeds
    c_ok = N2YOComparator(
        StubSession(
            payload={
                "positions": [
                    {
                        "satlatitude": 0.0,
                        "satlongitude": 0.0,
                        "sataltitude": -100.0,
                        "timestamp": 1700000000,
                    }
                ]
            }
        )
    )
    res_ok = c_ok.fetch_position(25544)
    assert res_ok["available"] is True
    assert res_ok["geodetic"]["alt_km"] == -100.0
