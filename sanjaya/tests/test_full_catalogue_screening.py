"""Regression tests for full-catalogue conjunction screening.

Uses real records from the cached OMM snapshot. Nothing here inserts or
hard-codes an event: the expected values are checked against an independent
dense-sampling calculation made directly with SGP4.
"""

import json
import math
from datetime import datetime, timedelta, timezone

import pytest

import backend.main as backend_main
from backend.screening import conjunction
from backend.screening.conjunction import (
    initialize_satellite,
    load_catalogue,
    propagate_satrec,
    screen_full_catalogue,
)

WINDOW_START = datetime(2026, 12, 7, 17, 0, 0, tzinfo=timezone.utc)
DEMO_PAIR = {30802, 33741}
DOCKED_PAIR = {25544, 36086}  # ISS (ZARYA) and its docked POISK module


@pytest.fixture(scope="module")
def by_norad():
    return {int(r["NORAD_CAT_ID"]): r for r in load_catalogue()}


def _records(by_norad, norads):
    return [by_norad[n] for n in sorted(norads)]


def _pair(event):
    return {event["object_a"]["norad_cat_id"], event["object_b"]["norad_cat_id"]}


def _parse(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def _separation(sat_a, sat_b, when):
    pa, _, _ = propagate_satrec(sat_a, when)
    pb, _, _ = propagate_satrec(sat_b, when)
    return math.dist(pa, pb)


def test_demo_pair_is_found_and_matches_dense_sampling(by_norad):
    result = screen_full_catalogue(_records(by_norad, DEMO_PAIR), start_utc=WINDOW_START)
    [event] = result["events"]
    sat_a = initialize_satellite(by_norad[30802])
    sat_b = initialize_satellite(by_norad[33741])
    tca = _parse(event["tca_utc"])

    # Independent check: 0.2 ms sampling over +-1 s around the reported TCA.
    samples = [tca + timedelta(microseconds=200 * k) for k in range(-5000, 5001)]
    best = min(samples, key=lambda t: _separation(sat_a, sat_b, t))
    assert abs((best - tca).total_seconds()) < 0.002
    assert event["miss_distance_km"] == pytest.approx(_separation(sat_a, sat_b, best), abs=1e-4)

    # Independent speed: finite difference of the relative position.
    h = timedelta(milliseconds=50)
    rel = lambda t: [a - b for a, b in zip(propagate_satrec(sat_a, t)[0], propagate_satrec(sat_b, t)[0])]
    fd_speed = math.dist(rel(tca + h), rel(tca - h)) / 0.1
    assert event["relative_velocity_km_s"] == pytest.approx(fd_speed, rel=1e-3)


def test_demo_pair_is_not_reported_outside_its_encounter_window(by_norad):
    result = screen_full_catalogue(
        _records(by_norad, DEMO_PAIR), start_utc=WINDOW_START, hours=0.5
    )
    assert result["events"] == []
    assert result["metadata"]["demo_pair_included"] is False


def test_docked_pair_is_separated_from_fast_crossings(by_norad):
    result = screen_full_catalogue(_records(by_norad, DOCKED_PAIR), start_utc=WINDOW_START)
    assert result["events"] == []
    [slow] = result["co_flying_events"]
    assert _pair(slow) == DOCKED_PAIR
    assert slow["encounter_type"] == "LOW_RELATIVE_SPEED"
    assert slow["relative_velocity_km_s"] < 1.0


def test_filter_description_does_not_claim_every_slow_pair_is_docked(by_norad):
    result = screen_full_catalogue(_records(by_norad, DEMO_PAIR), start_utc=WINDOW_START)
    assert "slow encounters" in result["metadata"]["filtering_rule"]
    assert result["events"][0]["encounter_type"] == "FAST_CROSSING"


def test_closest_point_on_window_edge_is_flagged(by_norad):
    records = _records(by_norad, DEMO_PAIR)
    full = screen_full_catalogue(records, start_utc=WINDOW_START)["events"][0]
    assert full["tca_at_window_edge"] is False

    # Start just after closest approach: the pair is already moving apart.
    late_start = _parse(full["tca_utc"]) + timedelta(seconds=0.2)
    [edge] = screen_full_catalogue(records, start_utc=late_start, hours=0.1)["events"]
    assert edge["tca_at_window_edge"] is True


def test_metadata_records_the_screening_window(by_norad):
    meta = screen_full_catalogue(
        _records(by_norad, DEMO_PAIR), start_utc=WINDOW_START
    )["metadata"]
    assert meta["window_start_utc"] == "2026-12-07T17:00:00Z"
    assert meta["window_end_utc"] == "2026-12-07T21:00:00Z"


@pytest.mark.parametrize(
    "age_hours, label", [(1, "FRESH"), (30, "AGING"), (60, "STALE")]
)
def test_element_freshness_uses_same_limits_as_the_dashboard(age_hours, label):
    assert conjunction._epoch_freshness_label(age_hours) == label


def _run_cli(tmp_path, by_norad, *extra):
    catalogue = tmp_path / "catalogue.json"
    output = tmp_path / "events.json"
    catalogue.write_text(json.dumps(_records(by_norad, DEMO_PAIR)), encoding="utf-8")
    code = conjunction.main(["--catalogue", str(catalogue), "--output", str(output), *extra])
    assert code == 0
    return json.loads(output.read_text(encoding="utf-8"))["metadata"]


def test_command_line_screens_from_now_by_default(tmp_path, by_norad):
    before = datetime.now(timezone.utc)
    meta = _run_cli(tmp_path, by_norad)
    assert before <= _parse(meta["window_start_utc"]) <= datetime.now(timezone.utc)


def test_command_line_accepts_an_explicit_replay_start(tmp_path, by_norad):
    meta = _run_cli(tmp_path, by_norad, "--start", "2026-12-07T17:00:00Z")
    assert meta["window_start_utc"] == "2026-12-07T17:00:00Z"
    assert meta["demo_pair_included"] is True


def test_refresh_screens_the_whole_catalogue_not_only_stations(tmp_path, monkeypatch, by_norad):
    records = _records(by_norad, DEMO_PAIR)  # debris: neither is in "stations"
    monkeypatch.setattr(
        backend_main,
        "fetch_catalogue",
        lambda **_: (records, {"refreshed_from_network": True, "group_statuses": []}),
    )
    service = backend_main.SanjayaService(
        catalogue_path=tmp_path / "omm_catalogue.json",
        metadata_path=tmp_path / "omm_metadata.json",
        events_path=tmp_path / "conjunction_events.json",
    )
    service.refresh_catalogue(now_utc=WINDOW_START)

    meta = service.events_data["metadata"]
    assert meta["screening_scope"] == "FULL_CATALOGUE"
    assert meta["objects_screened"] == 2
    assert [_pair(e) for e in service.events_data["events"]] == [DEMO_PAIR]


def test_replay_records_when_screening_ran_separately_from_its_window(by_norad):
    # The dashboard shows generation_timestamp as "last screening".
    before = datetime.now(timezone.utc)
    metadata = conjunction.screen_full_catalogue(
        _records(by_norad, [30802, 33741]), start_utc=WINDOW_START, hours=0.1
    )["metadata"]
    generated = datetime.fromisoformat(metadata["generation_timestamp"].replace("Z", "+00:00"))
    assert before <= generated <= datetime.now(timezone.utc)
    assert metadata["window_start_utc"] == "2026-12-07T17:00:00Z"
