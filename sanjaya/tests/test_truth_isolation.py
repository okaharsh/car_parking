"""Simulated truth must not decide what may be scheduled (audit finding AUD-02)."""

from __future__ import annotations

import numpy as np
import pytest

from backend.retasking.policy import _evaluate_policy_on_trial, build_paired_retasking_trial
from backend.retasking.service import RetaskingWorkflowService


def blank_truth(service, slot=0):
    for bundle in service._truth_bundle["objects"].values():
        bundle["pass_obs_by_slot"][slot] = None


@pytest.fixture()
def service():
    service = RetaskingWorkflowService()
    service.reset_session()
    return service


def test_eligibility_does_not_read_truth(service):
    visibility, eligible = service._slot_visibility_and_eligible(0)
    blank_truth(service)

    assert service._slot_visibility_and_eligible(0) == (visibility, eligible)
    assert eligible


def test_tasking_an_invisible_target_spends_budget_and_learns_nothing(service):
    blank_truth(service)
    covariances = {k: v.copy() for k, v in service._covs_curr.items()}
    budget = service.recommend_next_observation()["budget_remaining"]

    result = service.execute_next_observation()

    assert result["executed"] is False
    assert result["observation"] is None
    assert result["budget_remaining"] == budget - 1
    assert service.recommend_next_observation()["slot"] == 1
    target = result["recommendation"]["selected_target"]
    assert np.trace(service._covs_curr[target]) >= np.trace(covariances[target]) * 0.999


def test_offline_evaluation_counts_a_missing_return_as_spent():
    context = RetaskingWorkflowService()._context
    trial = build_paired_retasking_trial(context, 0, 72000)
    for bundle in trial["objects"].values():
        bundle["pass_obs_by_slot"] = [None] * len(bundle["pass_obs_by_slot"])

    out = _evaluate_policy_on_trial(context, trial, "ROUND_ROBIN", max_observations=4)

    assert out["total_observations"] == 4
    assert out["decision_logs"] == []
