"""The distances quoted in the tour and demo guide must match the replay (audit finding AUD-05)."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.retasking.service import RetaskingWorkflowService

ROOT = Path(__file__).resolve().parents[1]


def replay(delta_v_m_s: float) -> tuple[dict, dict]:
    service = RetaskingWorkflowService()
    service.reset_session(delta_v_m_s=delta_v_m_s)
    for _ in range(12):
        service.execute_next_observation()
    result = service.get_conjunction_results()
    return result["before_observations"], result["after_observations"]


@pytest.fixture(scope="module")
def runs():
    return replay(5.0), replay(0.0)


def read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_guided_tour_quotes_the_replay(runs):
    (before, after), (_, control) = runs
    text = read("frontend/js/guided_tour.js")

    assert f"~{before['d_miss_est_km']:.2f} km (Medium) to ~{after['d_miss_est_km']:.2f} km (Low)" in text
    assert f"to ~{control['d_miss_est_km']:.1f} km" in text


def test_learn_page_quotes_the_replay(runs):
    (before, after), _ = runs

    expected = f"{before['d_miss_est_km']:.3f} km Medium to {after['d_miss_est_km']:.3f} km Low"
    assert expected in read("frontend/js/learn_sanjaya.js")


def test_demo_guide_quotes_the_replay(runs):
    (before, after), _ = runs
    text = read("docs/DEMO_GUIDE.md")
    monitor = after["category_probabilities"]["PROTOTYPE_MONITOR"]

    assert f"`{before['d_miss_est_km']:.3f} km`" in text
    assert f"`{after['d_miss_est_km']:.3f} km`" in text
    assert f"`{before['sigma_miss_tca_km']:.3f} → {after['sigma_miss_tca_km']:.3f} km`" in text
    assert f"`{monitor:.0%}` to `MONITOR`" in text


@pytest.mark.parametrize("path, mentions", [
    ("frontend/index.html", 3),
    ("frontend/js/guided_tour.js", 1),
    ("frontend/js/learn_sanjaya.js", 1),
    ("frontend/js/retasking_helpers.js", 2),
    ("docs/DEMO_GUIDE.md", 1),
])
def test_eig_explanations_say_it_is_scored_at_the_fixed_catalogue_tca(path, mentions):
    assert read(path).count("catalogue TCA, not at closest approach") >= mentions
