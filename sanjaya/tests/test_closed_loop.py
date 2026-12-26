"""Closed-loop conjunction decision experiment."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import numpy as np
import pytest

from backend.retasking import closed_loop as cl
from backend.retasking.scenario import propagate_cowell_j2

CLOSED_LOOP_FIXTURE = Path(__file__).parent / "fixtures" / "closed_loop_20261209"


@pytest.fixture(scope="module")
def geometries():
    return cl.select_geometries(
        events_path=CLOSED_LOOP_FIXTURE / "conjunction_events.json",
        catalogue_path=CLOSED_LOOP_FIXTURE / "omm_catalogue.json",
    )


@pytest.fixture(scope="module")
def trial(geometries):
    return cl.build_trial(geometries[4], seed=3, condition=cl.CONDITIONS["base"])


def test_geometries_are_fixed_and_span_relative_speeds(geometries):
    speeds = [g["relative_speed_km_s"] for g in geometries]

    assert len(geometries) == 8
    assert speeds == sorted(speeds) and speeds[-1] - speeds[0] > 8.0
    assert [g["name"] for g in geometries] == [
        g["name"]
        for g in cl.select_geometries(
            events_path=CLOSED_LOOP_FIXTURE / "conjunction_events.json",
            catalogue_path=CLOSED_LOOP_FIXTURE / "omm_catalogue.json",
        )
    ]


def test_truth_miss_is_the_real_closest_approach(trial):
    a, b = (trial["truth_start"][k] for k in ("object_a", "object_b"))

    approach = cl.closest_approach(
        propagate_cowell_j2(a, cl.ARC_SECONDS), propagate_cowell_j2(b, cl.ARC_SECONDS),
        trial["context"]["tca_utc"],
    )

    assert approach["miss_km"] == pytest.approx(trial["truth"]["miss_km"], abs=1e-3)
    assert approach["tca_offset_s"] == pytest.approx(0.0, abs=1e-3)


def test_closest_approach_finds_a_shifted_encounter(trial):
    """Separation at a fixed time is not the miss distance."""
    a, b = (trial["truth_start"][k] for k in ("object_a", "object_b"))
    xa = propagate_cowell_j2(a, cl.ARC_SECONDS - 1.0)
    xb = propagate_cowell_j2(b, cl.ARC_SECONDS - 1.0)

    approach = cl.closest_approach(xa, xb, trial["context"]["tca_utc"])

    assert np.linalg.norm(xa[:3] - xb[:3]) > approach["miss_km"] + 1.0
    assert approach["miss_km"] == pytest.approx(trial["truth"]["miss_km"], abs=1e-2)
    assert approach["tca_offset_s"] == pytest.approx(1.0, abs=1e-2)


def test_the_scheduler_never_receives_truth(trial):
    for key, obj in trial["context"]["objects"].items():
        assert set(obj) == {"x0", "p0_teme"}
        assert not np.allclose(obj["x0"], trial["truth_start"][key])


def test_every_strategy_shares_the_scenario_and_budget(trial):
    rows = cl.evaluate_strategies(trial, seed=3, condition=cl.CONDITIONS["base"])

    assert [r["strategy"] for r in rows] == list(cl.STRATEGIES)
    for row in rows:
        assert row["true_miss_km"] == rows[0]["true_miss_km"]
        assert row["prior_miss_km"] == rows[0]["prior_miss_km"]
        assert row["observations"] == (0 if row["strategy"] == "NONE" else 2)


def test_without_observations_nothing_changes(trial):
    none = cl.evaluate_strategies(trial, seed=3, condition=cl.CONDITIONS["base"])[0]

    assert none["miss_km"] == pytest.approx(none["prior_miss_km"], abs=1e-6)
    assert none["information_gain_nats"] == pytest.approx(0.0, abs=1e-9)


def test_an_unseen_pass_gives_no_observations(geometries):
    condition = cl.CONDITIONS["station_30deg"]
    trial = cl.build_trial(geometries[4], seed=3, condition=condition)

    rows = cl.evaluate_strategies(trial, seed=3, condition=condition)

    assert {r["observations"] for r in rows} == {0}


def test_trials_are_deterministic(geometries):
    first = cl.run_trial(2, 5, "base", geometries=geometries)
    second = cl.run_trial(2, 5, "base", geometries=geometries)

    assert first == second


def test_summary_counts_missed_and_false_alerts():
    def row(truth, est):
        return {
            "strategy": "NONE", "condition": "base", "geometry": "g", "seed": truth,
            "true_miss_km": truth, "miss_km": est, "prior_miss_km": est, "tca_error_s": 0.0,
            "position_error_km": 1.0, "miss_sigma_km": 1.0, "information_gain_nats": 0.0,
            "observations": 0,
        }

    stats = cl.summarise([row(1.0, 2.0), row(2.0, 9.0), row(8.0, 3.0), row(9.0, 9.5)])["NONE"]["at_5_km"]

    assert stats == {
        "trials": 4, "close": 2, "missed": 1, "false_alerts": 1, "missed_rate": 0.5,
        "false_alert_rate": 0.5, "error_rate": 0.5, "changed_right": 0, "changed_wrong": 0,
    }


def test_paired_comparison_of_identical_strategies_is_zero():
    rows = []
    for seed in range(6):
        for strategy in ("DECISION_IMPACT", "RANDOM"):
            rows.append({"strategy": strategy, "condition": "base", "geometry": "g", "seed": seed,
                         "true_miss_km": float(seed * 2), "miss_km": 4.0})

    out = cl.paired_error_difference(rows, "DECISION_IMPACT", "RANDOM", 5.0)

    assert out["difference"] == 0.0 and out["ci95"] == [0.0, 0.0]
    assert out["only_first_wrong"] == out["only_second_wrong"] == 0
