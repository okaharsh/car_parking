"""Miss distance is the closest approach, not the separation at a fixed time."""

from __future__ import annotations

import numpy as np
import pytest

from backend.retasking.closed_loop import closest_approach
from backend.retasking.policy import (
    _evaluate_policy_on_trial,
    _prepare_retasking_context,
    build_paired_retasking_trial,
)
from backend.retasking.scenario import propagate_cowell_j2
from backend.retasking.service import RetaskingWorkflowService


@pytest.fixture(scope="module")
def context():
    return _prepare_retasking_context()


@pytest.fixture(scope="module")
def trial(context):
    return build_paired_retasking_trial(context, trial_idx=0, experiment_seed=70000)


def refined(context, state_a, state_b) -> float:
    return closest_approach(np.asarray(state_a), np.asarray(state_b), context["tca_utc"])["miss_km"]


def test_true_miss_is_the_simulated_closest_approach(context, trial):
    expected = refined(context, *(trial["objects"][k]["true_tca"] for k in ("object_a", "object_b")))

    assert trial["true_miss_km"] == pytest.approx(expected, abs=1e-3)


def test_estimated_miss_is_the_closest_approach_of_the_estimates(context, trial):
    result = _evaluate_policy_on_trial(context, trial, "ROUND_ROBIN", return_states=True)

    assert result["d_miss_est_km"] == pytest.approx(refined(context, *result["states_tca"]), abs=1e-3)


def test_baseline_miss_is_the_nominal_closest_approach(context):
    states = [propagate_cowell_j2(context["objects"][k]["x0"], 1800.0) for k in ("object_a", "object_b")]

    assert context["baseline_reconciliation"]["cowell_j2_nominal_miss_km"] == pytest.approx(
        refined(context, *states), abs=1e-3
    )


def test_service_screening_reports_the_closest_approach():
    service = RetaskingWorkflowService()
    context = service._context
    states = {k: context["objects"][k]["x0"] for k in ("object_a", "object_b")}
    covs = {k: context["objects"][k]["p0_teme"] for k in ("object_a", "object_b")}

    screening = service._compute_tca_screening(states, covs, {"object_a": 0.0, "object_b": 0.0})

    nominal = [propagate_cowell_j2(states[k], 1800.0) for k in ("object_a", "object_b")]
    assert screening["d_miss_est_km"] == pytest.approx(refined(context, *nominal), abs=1e-3)
