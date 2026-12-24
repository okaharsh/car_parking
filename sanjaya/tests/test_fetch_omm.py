import pytest
import requests

from backend.ingestion.fetch_omm import (
    fetch_group,
    merge_records,
    count_metadata,
    validate_record,
    validate_records,
)

VALID_RECORD = {
    "OBJECT_NAME": "ISS (ZARYA)",
    "OBJECT_ID": "1998-067A",
    "EPOCH": "2026-12-07T12:00:00Z",
    "MEAN_MOTION": 15.50000000,
    "ECCENTRICITY": 0.0005000,
    "INCLINATION": 51.6400,
    "RA_OF_ASC_NODE": 12.3456,
    "ARG_OF_PERICENTER": 234.5678,
    "MEAN_ANOMALY": 123.4567,
    "NORAD_CAT_ID": 25544,
}


def test_validate_record_accepts_complete_omm_record():
    assert validate_record(VALID_RECORD)


def test_validate_record_rejects_missing_field():
    record = dict(VALID_RECORD)
    del record["ECCENTRICITY"]

    assert not validate_record(record)


def test_validate_record_rejects_invalid_epoch_and_numeric_value():
    bad_epoch = dict(VALID_RECORD, EPOCH="not-an-epoch")
    bad_numeric = dict(VALID_RECORD, INCLINATION="not-a-number")

    assert not validate_record(bad_epoch)
    assert not validate_record(bad_numeric)


def test_validate_records_reports_valid_and_invalid_counts():
    invalid_record = dict(VALID_RECORD)
    invalid_record.pop("OBJECT_ID")

    valid, invalid = validate_records([VALID_RECORD, invalid_record])

    assert valid == [VALID_RECORD]
    assert invalid == 1


def test_validate_records_rejects_empty_list():
    with pytest.raises(ValueError, match="empty"):
        validate_records([])


def test_merge_records_deduplicates_norad_id_and_tracks_sources():
    first = dict(VALID_RECORD, OBJECT_TYPE="satellite")
    second = dict(VALID_RECORD)

    merged, conflicts = merge_records([
        ("stations", [first]),
        ("active", [second]),
    ])

    assert len(merged) == 1
    assert merged[0]["NORAD_CAT_ID"] == 25544
    assert set(merged[0]["SOURCE_GROUPS"]) == {"stations", "active"}
    assert conflicts == []


def test_merge_records_reports_conflicting_orbital_fields():
    existing = dict(VALID_RECORD)
    conflicting = dict(VALID_RECORD, MEAN_ANOMALY=222.0)

    merged, conflicts = merge_records([
        ("stations", [existing]),
        ("active", [conflicting]),
    ])

    assert len(merged) == 1
    assert conflicts[0]["norad_cat_id"] == 25544
    assert "MEAN_ANOMALY" in conflicts[0]["conflicting_fields"]


def test_count_metadata_reports_object_type_and_source_counts():
    records = [
        dict(VALID_RECORD, OBJECT_TYPE="satellite", SOURCE_GROUPS=["stations", "active"]),
        dict(VALID_RECORD, NORAD_CAT_ID=25545, SOURCE_GROUPS=["fengyun-1c-debris"]),
    ]

    object_types, source_counts = count_metadata(records)

    assert object_types == {"UNKNOWN": 1, "satellite": 1}
    assert source_counts == {"active": 1, "fengyun-1c-debris": 1, "stations": 1}


def test_fetch_group_preserves_success_and_reports_network_failure():
    class SuccessfulSession:
        def get(self, url, timeout):
            class Response:
                def raise_for_status(self):
                    return None
                def json(self):
                    return [VALID_RECORD]
            return Response()

    records, status = fetch_group("stations", SuccessfulSession())

    assert len(records) == 1
    assert status["valid"] == 1

    class FailedSession:
        def get(self, url, timeout):
            raise requests.Timeout("offline")

    records, status = fetch_group("active", FailedSession())

    assert records == []
    assert "timed out" in status["error"]


def test_default_groups_include_six_operational_and_preserve_debris_and_active_cache(tmp_path):
    from datetime import datetime, timezone
    from backend.ingestion.fetch_omm import DEFAULT_GROUPS, OPERATIONAL_GROUPS, fetch_catalogue

    expected_preserved = ("stations", "cosmos-1408-debris", "fengyun-1c-debris", "iridium-33-debris")
    expected_op = ("oneweb", "gps-ops", "galileo", "beidou", "weather", "resource")
    assert OPERATIONAL_GROUPS == expected_op
    for g in expected_preserved + expected_op:
        assert g in DEFAULT_GROUPS
    assert "starlink" not in DEFAULT_GROUPS
    assert "active" not in DEFAULT_GROUPS

    csv_header = (
        "OBJECT_NAME,OBJECT_ID,EPOCH,MEAN_MOTION,ECCENTRICITY,INCLINATION,"
        "RA_OF_ASC_NODE,ARG_OF_PERICENTER,MEAN_ANOMALY,EPHEMERIS_TYPE,"
        "CLASSIFICATION_TYPE,NORAD_CAT_ID,ELEMENT_SET_NO,REV_AT_EPOCH,BSTAR,"
        "MEAN_MOTION_DOT,MEAN_MOTION_DDOT\n"
    )
    csv_oneweb = csv_header + (
        "ONEWEB-0012,2019-010A,2026-12-09T08:00:00.000000,13.10000000,0.0002000,"
        "87.9000,10.0000,90.0000,45.0000,0,U,44057,999,1000,0.00001,0.0,0\n"
    )
    csv_weather_dup = csv_header + (
        "ONEWEB-0012,2019-010A,2026-12-09T09:00:00.000000,13.10000000,0.0002000,"
        "87.9000,10.0000,90.0000,45.0000,0,U,44057,999,1000,0.00001,0.0,0\n"
        "NOAA 20,2017-073A,2026-12-09T08:30:00.000000,14.19500000,0.0001500,"
        "98.7000,20.0000,60.0000,120.0000,0,U,43013,999,2000,0.00002,0.0,0\n"
    )

    class CsvMixSession:
        def get(self, url, timeout=30):
            assert "FORMAT=csv" in url
            class Resp:
                headers = {"Content-Type": "text/csv"}
                def __init__(self, code, body):
                    self.status_code = code
                    self.text = body
                def raise_for_status(self):
                    if self.status_code >= 400:
                        err = requests.HTTPError(f"HTTP {self.status_code}")
                        err.response = self
                        raise err

            if "GROUP=oneweb" in url:
                return Resp(200, csv_oneweb)
            if "GROUP=weather" in url:
                return Resp(200, csv_weather_dup)
            if "GROUP=resource" in url:
                return Resp(503, "Service Unavailable")
            return Resp(200, csv_header)

    cached_debris = dict(VALID_RECORD, NORAD_CAT_ID=30802, OBJECT_NAME="FENGYUN 1C DEB", SOURCE_GROUPS=["fengyun-1c-debris"])
    cached_legacy_active = dict(VALID_RECORD, NORAD_CAT_ID=39084, OBJECT_NAME="LANDSAT 8", SOURCE_GROUPS=["active"])

    records, meta = fetch_catalogue(
        groups=("fengyun-1c-debris", "oneweb", "weather", "resource"),
        session=CsvMixSession(),
        fmt="csv",
        cached_records=[cached_debris, cached_legacy_active],
        previous_metadata={"group_statuses": []},
        enforce_policy=False,
        now_utc=datetime(2026, 12, 9, 13, 30, tzinfo=timezone.utc),
    )

    by_norad = {r["NORAD_CAT_ID"]: r for r in records}
    assert len(records) == 4
    assert 30802 in by_norad and "fengyun-1c-debris" in by_norad[30802]["SOURCE_GROUPS"]
    assert 39084 in by_norad and "active" in by_norad[39084]["SOURCE_GROUPS"]
    assert set(by_norad[44057]["SOURCE_GROUPS"]) == {"oneweb", "weather"}
    assert by_norad[44057]["EPOCH"] == "2026-12-09T09:00:00.000000"
    assert meta["source_group_counts"]["oneweb"] == 1
    assert meta["source_group_counts"]["weather"] == 2
    assert meta["source_group_counts"]["fengyun-1c-debris"] == 1
    assert meta["source_group_counts"]["active"] == 1
