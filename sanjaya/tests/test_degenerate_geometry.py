"""Degenerate encounter geometry must never produce NaN or infinite values (SCI-02)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from backend.retasking.policy import encounter_plane_covariance, score_retasking_candidates
from backend.retasking.scenario import linear_closest_approach
from backend.retasking.service import RetaskingWorkflowService

VELOCITY = np.array([7.0, 0.5, -1.0])
# Relative velocities that leave no usable encounter plane: exact, rounding noise, subnormal.
DEGENERATE = [0.0, 1e-300, 5e-324, 1e-12, 1e-9]


def pair(relative_speed: float, separation=(3.0, 4.0, 0.0)) -> dict[str, np.ndarray]:
    other = np.array([7000.0, 0.0, 0.0, *VELOCITY])
    first = other + np.array([*separation, relative_speed, 0.0, 0.0])
    first[3:] = VELOCITY + [relative_speed, 0.0, 0.0]
    return {"object_a": first, "object_b": other}


def covariances() -> dict[str, np.ndarray]:
    return {"object_a": np.diag([4.0, 1.0, 9.0, 1e-6, 1e-6, 1e-6]), "object_b": np.eye(6)}


@pytest.mark.parametrize("speed", DEGENERATE + [-1e-9])
def test_degenerate_pair_keeps_the_full_separation_and_covariance(speed):
    states, covs = pair(speed), covariances()

    with np.errstate(all="raise"):
        miss, offset = linear_closest_approach(states["object_a"], states["object_b"])
        covariance = encounter_plane_covariance(states, covs)

    assert offset == 0.0
    assert np.linalg.norm(miss) == pytest.approx(5.0)
    np.testing.assert_allclose(covariance, np.diag([5.0, 2.0, 10.0]), atol=1e-9)


def test_identical_states_with_zero_covariance_stay_finite():
    states = pair(0.0, separation=(0.0, 0.0, 0.0))

    covariance = encounter_plane_covariance(states, {k: np.zeros((6, 6)) for k in states})

    assert np.isfinite(covariance).all()
    assert np.linalg.eigvalsh(covariance).min() > 0.0


def test_ordinary_relative_speed_still_projects_onto_the_plane():
    covariance = encounter_plane_covariance(pair(1e-3), covariances())

    assert covariance[0, 0] == pytest.approx(1e-10, abs=1e-9)
    assert covariance[1, 1] == pytest.approx(2.0)


@pytest.mark.parametrize("bad", [np.nan, np.inf, -np.inf])
@pytest.mark.parametrize("index", [0, 4])
def test_non_finite_state_is_rejected(bad, index):
    states = pair(1.0)
    states["object_a"][index] = bad

    with pytest.raises(ValueError):
        linear_closest_approach(states["object_a"], states["object_b"])
    with pytest.raises(ValueError):
        encounter_plane_covariance(states, covariances())


@pytest.mark.parametrize("bad", [np.nan, np.inf])
def test_non_finite_covariance_is_rejected(bad):
    covs = covariances()
    covs["object_b"][1, 1] = bad

    with pytest.raises(ValueError):
        encounter_plane_covariance(pair(1.0), covs)


def test_overflowing_input_is_rejected_rather_than_returned():
    states = pair(1.0)
    states["object_a"][3] = 1e200

    with np.errstate(all="ignore"), pytest.raises(ValueError):
        linear_closest_approach(states["object_a"], states["object_b"])


def test_screening_and_scorer_output_is_finite_for_a_co_moving_pair():
    service = RetaskingWorkflowService()
    context = service._context
    x0 = context["objects"]["object_a"]["x0"]
    states = {"object_a": x0, "object_b": x0.copy()}
    covs = {k: context["objects"][k]["p0_teme"] for k in states}

    screening = service._compute_tca_screening(states, covs, {"object_a": 0.0, "object_b": 0.0})
    scores = score_retasking_candidates(
        "DECISION_IMPACT", states, covs, ["object_a"], context["t_anchor_utc"], context["tca_utc"],
        context["lidar_config"], encounter_plane=True,
    )["candidate_scores"]["object_a"]

    numbers = [screening["d_miss_est_km"], screening["sigma_miss_tca_km"], *screening["category_probabilities"].values()]
    numbers += [v for v in scores.values() if isinstance(v, float)]
    assert all(math.isfinite(v) for v in numbers)
