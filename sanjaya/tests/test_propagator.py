import math
from datetime import datetime, timezone

from backend.orbital.propagator import propagate_catalogue, propagate_record


VALID_OMM = {
    "OBJECT_NAME": "TEST SATELLITE",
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
}

NOW = datetime(2026, 12, 7, 13, 0, tzinfo=timezone.utc)


def test_propagate_record_returns_four_teme_states():
    result = propagate_record(VALID_OMM, NOW)

    assert result["object_name"] == "TEST SATELLITE"
    assert result["norad_cat_id"] == 25544
    assert result["object_id"] == "1998-067A"
    assert set(result["propagations"]) == {
        "epoch", "current_utc", "plus_30_minutes", "plus_60_minutes"
    }


def test_propagated_units_and_values_are_finite():
    result = propagate_record(VALID_OMM, NOW)

    for state in result["propagations"].values():
        position = state["teme_position_km"]
        velocity = state["teme_velocity_km_s"]
        assert set(position) == {"x", "y", "z"}
        assert set(velocity) == {"vx", "vy", "vz"}

        values = list(position.values()) + list(velocity.values())
        assert all(isinstance(value, float) for value in values)
        assert all(math.isfinite(value) for value in values)


def test_propagation_is_repeatable():
    first = propagate_record(VALID_OMM, NOW)
    second = propagate_record(VALID_OMM, NOW)

    assert first == second


def test_catalogue_keeps_individual_failures_separate():
    bad_record = dict(VALID_OMM)
    bad_record["ECCENTRICITY"] = 1.5

    successful, failed = propagate_catalogue([VALID_OMM, bad_record], NOW)

    assert len(successful) == 1
    assert len(failed) == 1
    assert failed[0]["norad_cat_id"] == 25544
