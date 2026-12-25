"""Audit tests for commit f146d4a.

Tests marked xfail(strict=True) record confirmed defects that are still open;
each turns into a failure once its defect is fixed.
"""

from __future__ import annotations

import numpy as np
import pytest

from backend.retasking.policy import encounter_plane_covariance, score_retasking_candidates
from backend.retasking.scenario import linear_closest_approach
from backend.retasking.service import RetaskingWorkflowService


def state(position, velocity=(0.0, 0.0, 0.0)) -> np.ndarray:
    return np.array([*position, *velocity], dtype=np.float64)


def test_head_on_motion_with_an_offset():
    miss, offset = linear_closest_approach(state((-70, 3, 0), (7, 0, 0)), state((70, 0, 0), (-7, 0, 0)))

    assert np.linalg.norm(miss) == pytest.approx(3.0)
    assert offset == pytest.approx(10.0)


def test_miss_vector_is_a_minus_b():
    a, b = state((0, 2, 0), (5, 0, 0)), state((0, 0, 0))

    assert linear_closest_approach(a, b)[0].tolist() == [0.0, 2.0, 0.0]
    assert linear_closest_approach(b, a)[0].tolist() == [0.0, -2.0, 0.0]


def test_parallel_motion_keeps_the_current_separation():
    miss, offset = linear_closest_approach(state((1, 2, 2), (7, 1, 0)), state((0, 0, 0), (7, 1, 0)))

    assert np.linalg.norm(miss) == pytest.approx(3.0)
    assert offset == 0.0


@pytest.mark.parametrize("along, expected_offset", [(70.0, -10.0), (-70.0, 10.0)])
def test_approach_before_and_after_the_epoch_has_a_signed_offset(along, expected_offset):
    miss, offset = linear_closest_approach(state((along, 4, 0), (7, 0, 0)), state((0, 0, 0)))

    assert offset == pytest.approx(expected_offset)
    assert np.linalg.norm(miss) == pytest.approx(4.0)


@pytest.mark.parametrize("scale", [1e-6, 1.0, 1e5])
def test_scale(scale):
    miss, _ = linear_closest_approach(state((10 * scale, scale, 0), (7, 0, 0)), state((0, 0, 0)))

    assert np.linalg.norm(miss) == pytest.approx(scale, rel=1e-6)


def test_non_finite_input_is_rejected():
    with pytest.raises(ValueError):
        linear_closest_approach(state((np.nan, 0, 0), (7, 0, 0)), state((0, 0, 0)))


def test_offset_stays_near_the_epoch():
    _, offset = linear_closest_approach(state((1, 1, 0), (1e-9, 0, 0)), state((0, 0, 0)))

    assert abs(offset) < 1800.0


def test_plane_covariance_with_zero_relative_velocity_is_finite():
    same = state((0, 0, 0), (7, 0, 0))
    states = {"object_a": same, "object_b": same}

    with np.errstate(all="ignore"):
        covariance = encounter_plane_covariance(states, {k: np.eye(6) for k in states})

    assert np.isfinite(covariance).all()


@pytest.fixture(scope="module")
def service():
    return RetaskingWorkflowService()


@pytest.mark.xfail(strict=True, reason="AUD-01: the EIG scorer's miss distance is a fixed-time separation")
def test_scorer_miss_distance_is_a_closest_approach(service):
    context = service._context
    states = {k: context["objects"][k]["x0"] for k in ("object_a", "object_b")}
    # One second of along-track timing error on object A.
    states["object_a"] = states["object_a"].copy()
    states["object_a"][:3] += states["object_a"][3:] * 1.0
    covs = {k: context["objects"][k]["p0_teme"] for k in states}

    scores = score_retasking_candidates(
        "DECISION_IMPACT", states, covs, ["object_a"], context["t_anchor_utc"], context["tca_utc"],
        context["lidar_config"],
    )["candidate_scores"]

    assert scores["object_a"]["d_miss_pre_km"] < 6.0
