"""Unit tests for secondary ingestion clients and OMM numeric/ID validation."""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

import pytest

from backend.ingestion.fetch_omm import validate_record
from backend.ingestion.n2yo import (
    MAX_HOURLY_POSITIONS_TRANSACTIONS,
    N2YOComparator,
    WGS84_A_KM,
    geodetic_to_ecef_km,
)
from backend.ingestion.spacetrack import SpaceTrackClient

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


def test_validate_record_rejects_bool_nonpositive_norad_and_nonfinite_optional():
    assert validate_record(BASE_OMM)
    assert not validate_record(dict(BASE_OMM, NORAD_CAT_ID=0))
    assert not validate_record(dict(BASE_OMM, NORAD_CAT_ID=-42))
    assert not validate_record(dict(BASE_OMM, NORAD_CAT_ID=25544.9))
    assert not validate_record(dict(BASE_OMM, NORAD_CAT_ID="25544.9"))
    assert not validate_record(dict(BASE_OMM, NORAD_CAT_ID=True))
    assert not validate_record(dict(BASE_OMM, INCLINATION=True))
    assert not validate_record(dict(BASE_OMM, BSTAR=float("nan")))
    assert not validate_record(dict(BASE_OMM, MEAN_MOTION_DOT=float("inf")))
    assert validate_record(dict(BASE_OMM, BSTAR="0.00012"))


def test_geodetic_to_ecef_km_wgs84_geometry_and_validation():
    x, y, z = geodetic_to_ecef_km(0.0, 0.0, 0.0)
    assert math.isclose(x, WGS84_A_KM, rel_tol=1e-9)
    assert math.isclose(y, 0.0, abs_tol=1e-9)
    assert math.isclose(z, 0.0, abs_tol=1e-9)

    _, _, z_pole = geodetic_to_ecef_km(90.0, 0.0, 100.0)
    assert math.isclose(z_pole, 6356.752314245 + 100.0, rel_tol=1e-6)

    with pytest.raises(ValueError, match="finite"):
        geodetic_to_ecef_km(float("nan"), 0.0, 0.0)
    with pytest.raises(ValueError, match="real number"):
        geodetic_to_ecef_km(0.0, True, 0.0)
    with pytest.raises(ValueError, match="lat_deg"):
        geodetic_to_ecef_km(91.0, 0.0, 0.0)
    with pytest.raises(ValueError, match="lon_deg"):
        geodetic_to_ecef_km(0.0, -181.0, 0.0)


def test_n2yo_comparator_validation_caps_and_malformed_payload(monkeypatch):
    monkeypatch.delenv("N2YO_API_KEY", raising=False)
    comp = N2YOComparator()
    no_key = comp.fetch_position(25544)
    assert no_key["available"] is False and "N2YO_API_KEY" in no_key["reason"]

    monkeypatch.setenv("N2YO_API_KEY", "dummy-key")
    assert comp.fetch_position(0)["available"] is False
    assert comp.fetch_position(25544.9)["available"] is False
    assert comp.fetch_position("25544.9")["available"] is False
    assert comp.fetch_position(True)["available"] is False
    assert comp.fetch_position(25544, observer_lat=float("nan"))["available"] is False
    assert comp.fetch_position(25544, observer_lat=95.0)["available"] is False
    assert comp.fetch_position(25544, observer_lng=400.0)["available"] is False

    # Malformed missing altitude or NaN coordinates handled gracefully without raising
    class BadFieldSession:
        def __init__(self, payload):
            self.payload = payload

        def get(self, url, params=None, timeout=15):
            class Resp:
                def raise_for_status(self_r):
                    return None

                def json(self_r):
                    return self.payload

            return Resp()

    c_missing = N2YOComparator(BadFieldSession({"info": {"transactionscount": 1}, "positions": [{"satlatitude": 0.0, "satlongitude": 0.0, "timestamp": 1700000000}]}))
    res_missing = c_missing.fetch_position(25544)
    assert res_missing["available"] is False and "sataltitude" in res_missing["reason"]

    c_nan = N2YOComparator(BadFieldSession({"positions": [{"satlatitude": 0.0, "satlongitude": 0.0, "sataltitude": float("nan"), "timestamp": 1700000000}]}))
    assert c_nan.fetch_position(25544)["available"] is False

    # Valid + hourly cap reset across 1h window
    now0 = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
    c_cap = N2YOComparator(BadFieldSession({"info": {"transactionscount": MAX_HOURLY_POSITIONS_TRANSACTIONS}, "positions": [{"satlatitude": 0.0, "satlongitude": 0.0, "sataltitude": 400.0, "timestamp": 1700000000}]}))
    first = c_cap.fetch_position(25544, now_utc=now0)
    assert first["available"] is True and first["ecef_km"]["x"] > WGS84_A_KM
    capped = c_cap.fetch_position(25544, now_utc=now0 + timedelta(minutes=5))
    assert capped["available"] is False and "budget" in capped["reason"]
    after_reset = c_cap.fetch_position(25544, now_utc=now0 + timedelta(hours=1, seconds=5))
    assert after_reset["available"] is True


def test_spacetrack_client_handles_http_errors_html_json_and_throttle(monkeypatch):
    monkeypatch.setenv("SPACETRACK_IDENTITY", "user")
    monkeypatch.setenv("SPACETRACK_PASSWORD", "pass")

    class StubSession:
        def __init__(self, login_code=200, gp_code=200, gp_payload=None, raise_json=False):
            self.login_code = login_code
            self.gp_code = gp_code
            self.gp_payload = gp_payload
            self.raise_json = raise_json

        def post(self, url, data=None, timeout=30):
            class R:
                status_code = self.login_code

                def raise_for_status(self_r):
                    return None

            return R()

        def get(self, url, timeout=30):
            class R:
                status_code = self.gp_code

                def raise_for_status(self_r):
                    return None

                def json(self_r):
                    if self.raise_json:
                        raise ValueError("Expecting value: line 1 column 1 (<html>)")
                    return self.gp_payload

            return R()

    c_401 = SpaceTrackClient(StubSession(login_code=401))
    recs, st = c_401.fetch_gp_omm()
    assert recs == [] and st["status"] == "auth_error"

    c_429 = SpaceTrackClient(StubSession(login_code=200, gp_code=429))
    recs, st = c_429.fetch_gp_omm()
    assert recs == [] and st["status"] == "throttled"

    c_html = SpaceTrackClient(StubSession(login_code=200, gp_code=200, raise_json=True))
    recs, st = c_html.fetch_gp_omm()
    assert recs == [] and st["status"] == "error" and "JSON" in st["error"]

    c_bad_id = SpaceTrackClient(StubSession(login_code=200, gp_code=200, gp_payload=[BASE_OMM]))
    recs, st = c_bad_id.fetch_gp_omm(norad_ids=[-5])
    assert recs == [] and st["status"] == "error"
    recs_frac, st_frac = c_bad_id.fetch_gp_omm(norad_ids=[25544.9])
    assert recs_frac == [] and st_frac["status"] == "error"

    now0 = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
    c_ok = SpaceTrackClient(StubSession(login_code=200, gp_code=200, gp_payload=[BASE_OMM]))
    recs, st = c_ok.fetch_gp_omm(norad_ids=[25544], now_utc=now0)
    assert len(recs) == 1 and st["status"] == "ok"
    _, st_thr = c_ok.fetch_gp_omm(norad_ids=[25544], now_utc=now0 + timedelta(minutes=10))
    assert st_thr["status"] == "throttled"
