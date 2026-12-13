import math
from datetime import datetime, timedelta, timezone

import pytest

from backend.screening.conjunction import (
    SGP4PropagationError,
    ScreeningConfig,
    altitude_radius_broad_phase,
    initialize_satellite,
    propagate_satrec,
    refine_tca,
    risk_band,
    screen_pairs,
    speed_aware_interval_filter,
)


NOW = datetime(2026, 12, 7, 13, 0, tzinfo=timezone.utc)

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


def linear_crossing_provider(timestamp):
    t = timestamp.timestamp()
    position_a = [t - 100.0, 0.0, 0.0]
    position_b = [100.0 - t, 0.0, 0.0]
    return position_a, position_b


def test_known_close_approach_and_refinement():
    start = datetime.fromtimestamp(90.0, timezone.utc)
    end = datetime.fromtimestamp(110.0, timezone.utc)

    tca, miss_distance, difference = refine_tca(start, end, linear_crossing_provider)

    assert abs(tca.timestamp() - 100.0) < 0.01
    assert abs(miss_distance) < 0.01
    assert abs(difference[0]) < 0.01


def test_fast_crossing_between_sampling_points_is_not_missed():
    start = 0.0
    end = 60.0

    def provider(timestamp):
        t = timestamp.timestamp()
        return [50.0 - t, 0.0, 0.0], [-50.0 + t, 0.0, 0.0]

    tca, miss_distance, _ = refine_tca(
        datetime.fromtimestamp(start, timezone.utc),
        datetime.fromtimestamp(end, timezone.utc),
        provider,
    )

    assert abs(tca.timestamp() - 50.0) < 0.01
    assert abs(miss_distance) < 0.01


def test_pair_filtered_by_altitude_radius_broad_phase():
    assert not altitude_radius_broad_phase(
        radius_a_km=7000.0,
        radius_b_km=42000.0,
        miss_threshold_km=25.0,
        broad_radius_margin_km=500.0,
    )


def test_speed_aware_interval_accepts_fast_crossing():
    assert speed_aware_interval_filter(
        distance_start_km=100.0,
        distance_end_km=100.0,
        relative_speed_start_km_s=10.0,
        relative_speed_end_km_s=10.0,
        interval_seconds=60.0,
        threshold_km=25.0,
    )


def test_tca_matches_fine_step_brute_force_reference():
    start = datetime.fromtimestamp(0.0, timezone.utc)
    end = datetime.fromtimestamp(120.0, timezone.utc)

    tca, miss_distance, _ = refine_tca(start, end, linear_crossing_provider)
    brute_seconds = min(
        (start.timestamp() + i * 0.01 for i in range(12001)),
        key=lambda seconds: sum(
            value * value
            for value in (
                [a - b for a, b in zip(*linear_crossing_provider(
                    datetime.fromtimestamp(seconds, timezone.utc)
                ))]
            )
        ),
    )

    assert abs(tca.timestamp() - brute_seconds) < 0.02
    assert abs(miss_distance) < 0.02


def test_duplicate_suppression_happens_for_one_object_pair():
    second = dict(VALID_OMM)
    second["OBJECT_NAME"] = "TEST SATELLITE TWO"
    second["OBJECT_ID"] = "1998-067B"
    second["NORAD_CAT_ID"] = 25545

    result = screen_pairs(
        [VALID_OMM, second],
        ScreeningConfig(prediction_hours=1, time_step_seconds=60),
        NOW,
    )

    event_pairs = {
        tuple(sorted((
            event["object_a"]["norad_cat_id"],
            event["object_b"]["norad_cat_id"],
        )))
        for event in result["events"]
    }
    assert len(event_pairs) == len(result["events"])


def test_sgp4_initialization_and_invalid_input_handling():
    satrec = initialize_satellite(VALID_OMM)
    assert satrec.satnum == 25544

    with pytest.raises(ValueError, match="missing required"):
        initialize_satellite({"OBJECT_NAME": "incomplete"})


def test_risk_bands_are_labels_not_probabilities():
    assert risk_band(0.5).startswith("PROTOTYPE_")
    assert risk_band(50.0) == "PROTOTYPE_MONITOR"


def test_config_rejects_invalid_thresholds():
    with pytest.raises(ValueError):
        ScreeningConfig(prediction_hours=0)
    with pytest.raises(ValueError):
        ScreeningConfig(time_step_seconds=-1)


def test_sgp4_propagation_error_handling():
    bad = dict(VALID_OMM)
    bad["MEAN_MOTION"] = 0.0
    satrec = initialize_satellite(bad)

    with pytest.raises(SGP4PropagationError, match="error 2.*nm is less than zero"):
        propagate_satrec(satrec, NOW)


def test_duplicate_suppression_with_real_records():
    second = dict(VALID_OMM)
    second["OBJECT_NAME"] = "TEST SATELLITE TWO"
    second["OBJECT_ID"] = "1998-067B"
    second["NORAD_CAT_ID"] = 25545

    result = screen_pairs(
        [VALID_OMM, second],
        ScreeningConfig(prediction_hours=1, time_step_seconds=60),
        NOW,
    )

    pairs = {
        tuple(sorted((event["object_a"]["norad_cat_id"], event["object_b"]["norad_cat_id"])))
        for event in result["events"]
    }
    assert len(pairs) == len(result["events"])
