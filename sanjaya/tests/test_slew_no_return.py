"""A target switch costs its slew slot whether or not the sensor returns anything (SCI-01)."""

from __future__ import annotations

import pytest

from backend.retasking.policy import _evaluate_policy_on_trial, build_paired_retasking_trial
from backend.retasking.service import RetaskingWorkflowService

# Round robin on seed 72000: object A alone at slots 0 and 1, first switch (to B) at slot 2.
SWITCH_SLOT = 2
NO_RETURN = [None, {"lost": True}]


def session(missing) -> RetaskingWorkflowService:
    service = RetaskingWorkflowService()
    service.reset_session(policy="ROUND_ROBIN", slew_switch_cost_slots=1)
    service._truth_bundle["objects"]["object_b"]["pass_obs_by_slot"][SWITCH_SLOT] = missing
    return service


def run_service(service: RetaskingWorkflowService) -> list[tuple[int, str, bool]]:
    tasked = []
    for _ in range(len(service._context["pass_offsets"])):
        result = service.execute_next_observation()
        target = result.get("recommendation", {}).get("selected_target")
        if result["executed"]:
            tasked.append((result["slot"], result["observation"]["target"], True))
        elif target is not None:
            tasked.append((result["slot"], target, False))
    return tasked


@pytest.mark.parametrize("missing", NO_RETURN)
def test_service_holds_the_next_slot_after_a_switch_with_no_return(missing):
    service = session(missing)
    service.execute_next_observation()
    service.execute_next_observation()

    lost = service.execute_next_observation()
    following = service.recommend_next_observation()

    assert lost["executed"] is False
    assert following["slot"] == SWITCH_SLOT + 1
    assert following["can_observe"] is False
    assert following["cooldown_slots_remaining"] == 1


@pytest.mark.parametrize("missing", NO_RETURN)
def test_offline_evaluator_tasks_the_same_slots_as_the_service(missing):
    service = session(missing)
    trial = build_paired_retasking_trial(service._context, 1, 72000, manoeuvre_object="object_b", delta_v_m_s=5.0)
    trial["objects"]["object_b"]["pass_obs_by_slot"][SWITCH_SLOT] = missing

    offline = _evaluate_policy_on_trial(
        service._context, trial, "ROUND_ROBIN", max_observations=6, slew_switch_cost_slots=1
    )
    tasked = run_service(service)

    assert (SWITCH_SLOT, "object_b", False) in tasked
    assert SWITCH_SLOT + 1 not in [slot for slot, _, _ in tasked]
    returned = [(slot, target) for slot, target, ok in tasked if ok]
    assert [(d["slot"], d["selected"]) for d in offline["decision_logs"]] == returned
    assert offline["total_observations"] == len(tasked)
    assert service.get_state()["progress"]["total_observations_executed"] == len(tasked)
