"""Wrong-sized states and covariances are rejected, not read as co-moving pairs."""

from __future__ import annotations

from datetime import datetime, timezone

import numpy as np
import pytest

from backend.retasking.policy import encounter_plane_covariance, score_retasking_candidates
from backend.retasking.scenario import MIN_RELATIVE_SPEED_KM_S, encounter_plane_projector, linear_closest_approach

GOOD = np.array([7000.0, 1.0, 2.0, 7.0, 0.5, -1.0])
OTHER = np.array([7003.0, 1.0, 2.0, -7.0, 0.5, -1.0])
NOW = datetime(2026, 12, 7, 18, 0, tzinfo=timezone.utc)
BAD_STATES = [
    *[np.zeros(n) for n in (0, 1, 3, 4, 5, 7, 9)],
    1.0,
    GOOD.reshape(6, 1),
    GOOD.reshape(1, 6),
    np.ones((2, 6)),
    [[1.0, 2.0], [3.0]],
]
BAD_COVARIANCES = [1.0, np.ones(6), *[np.eye(n) for n in (0, 1, 3, 5, 7)], np.ones((6, 3)), np.ones((3, 6)),
                   np.ones((1, 6, 6))]


def covariances(**replace):
    return {"object_a": np.eye(6), "object_b": np.eye(6), **replace}


@pytest.mark.parametrize("bad", BAD_STATES)
@pytest.mark.parametrize("key", ["object_a", "object_b"])
def test_wrong_sized_state_is_rejected(bad, key):
    states = {"object_a": GOOD, "object_b": OTHER, key: bad}

    with pytest.raises(ValueError, match="state"):
        linear_closest_approach(states["object_a"], states["object_b"])
    with pytest.raises(ValueError, match="state"):
        encounter_plane_covariance(states, covariances())


def test_two_equally_short_states_are_not_a_co_moving_pair():
    short = np.array([1.0, 2.0, 3.0])

    with pytest.raises(ValueError, match="state"):
        linear_closest_approach(short, short)
    with pytest.raises(ValueError, match="state"):
        encounter_plane_covariance({"object_a": short, "object_b": short}, covariances())


@pytest.mark.parametrize("bad", BAD_COVARIANCES)
@pytest.mark.parametrize("key", ["object_a", "object_b"])
def test_wrong_sized_covariance_is_rejected(bad, key):
    with pytest.raises(ValueError, match="covariance"):
        encounter_plane_covariance({"object_a": GOOD, "object_b": OTHER}, covariances(**{key: bad}))


@pytest.mark.parametrize("velocity", [np.array([]), np.zeros(2), np.zeros(4), np.zeros((3, 1))])
def test_wrong_sized_relative_velocity_is_rejected(velocity):
    with pytest.raises(ValueError, match="velocity"):
        encounter_plane_projector(velocity)


@pytest.mark.parametrize("policy", ["CATALOGUE_ONLY", "ROUND_ROBIN", "UNCERTAINTY_ONLY", "DECISION_IMPACT"])
@pytest.mark.parametrize("states, covs", [
    ({"object_a": GOOD[:3], "object_b": OTHER}, covariances()),
    ({"object_a": GOOD, "object_b": np.append(OTHER, 1.0)}, covariances()),
    ({"object_a": GOOD, "object_b": OTHER}, covariances(object_a=np.eye(3))),
])
def test_no_scheduling_rule_chooses_from_malformed_input(policy, states, covs):
    with pytest.raises(ValueError, match="state|covariance"):
        score_retasking_candidates(policy, states, covs, ["object_a"], NOW, NOW, None)


@pytest.mark.parametrize("convert", [np.asarray, list, tuple, lambda s: np.asarray(s, dtype=np.float32),
                                     lambda s: np.asarray(s).astype(int)])
def test_supported_six_element_formats(convert):
    a, b = convert([7000, 1, 2, 7, 0, -1]), convert([7003, 1, 2, -7, 0, -1])

    miss, offset = linear_closest_approach(a, b)
    covariance = encounter_plane_covariance(
        {"object_a": a, "object_b": b}, {"object_a": np.eye(6).tolist(), "object_b": np.eye(6, dtype=int)}
    )

    assert np.linalg.norm(miss) == pytest.approx(0.0, abs=1e-6)
    assert offset == pytest.approx(3.0 / 14.0)
    assert covariance.shape == (3, 3)


@pytest.mark.parametrize("speed, projected", [
    (np.nextafter(MIN_RELATIVE_SPEED_KM_S, 0.0), False),
    (MIN_RELATIVE_SPEED_KM_S, True),
    (np.nextafter(MIN_RELATIVE_SPEED_KM_S, 1.0), True),
])
def test_degenerate_threshold_is_strictly_below_one_millimetre_per_second(speed, projected):
    projector = encounter_plane_projector(np.array([speed, 0.0, 0.0]))

    assert projector[0, 0] == pytest.approx(0.0 if projected else 1.0)


# The no-observation paths are CATALOGUE_ONLY and an empty eligible list.
EARLY_RULES = [
    ("CATALOGUE_ONLY", ["object_a", "object_b"]),
    ("ROUND_ROBIN", ["object_a", "object_b"]),
    ("UNCERTAINTY_ONLY", ["object_a", "object_b"]),
    ("ROUND_ROBIN", []),
    ("UNCERTAINTY_ONLY", []),
    ("DECISION_IMPACT", []),
]


@pytest.mark.parametrize("bad", [np.nan, np.inf, -np.inf])
@pytest.mark.parametrize("policy, eligible", EARLY_RULES)
@pytest.mark.parametrize("key", ["object_a", "object_b"])
@pytest.mark.parametrize("field, index", [("state", 0), ("state", 5), ("covariance", (0, 0)), ("covariance", (5, 4))])
def test_no_scheduling_rule_accepts_non_finite_input(bad, policy, eligible, key, field, index):
    states = {"object_a": GOOD.copy(), "object_b": OTHER.copy()}
    covs = {"object_a": np.eye(6), "object_b": np.eye(6)}
    (states if field == "state" else covs)[key][index] = bad

    with pytest.raises(ValueError, match=f"{key} {field} must be finite"):
        score_retasking_candidates(policy, states, covs, eligible, NOW, NOW, None)


@pytest.mark.parametrize("policy, eligible, selected", [
    ("CATALOGUE_ONLY", ["object_a", "object_b"], None),
    ("ROUND_ROBIN", ["object_a", "object_b"], "object_a"),
    ("UNCERTAINTY_ONLY", ["object_a", "object_b"], "object_b"),
    ("UNCERTAINTY_ONLY", [], None),
])
def test_finite_input_schedules_as_before(policy, eligible, selected):
    states = {"object_a": GOOD, "object_b": OTHER}
    covs = {"object_a": np.eye(6), "object_b": 2.0 * np.eye(6)}

    result = score_retasking_candidates(policy, states, covs, eligible, NOW, NOW, None)

    assert result["selected_target"] == selected
