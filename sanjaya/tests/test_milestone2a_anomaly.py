import pytest

from backend.orbital.propagator import load_catalogue
from backend.retasking import (
    DEFAULT_SCENARIO_NORADS,
    DEFAULT_SCREEN_START_UTC,
    DEFAULT_WINDOW_CALIBRATED_NIS_THRESHOLD,
    calibrate_window_nis_threshold,
    chi2_nis_threshold,
    compute_max_persistent_nis,
    normalize_ric_direction,
    run_anomaly_detection_experiment,
    run_calibrated_sensitivity_sweep,
    run_nis_monte_carlo_calibration,
    select_crossing_scenario,
)


@pytest.fixture(scope="module")
def crossing_scenario():
    records = load_catalogue()
    return select_crossing_scenario(records, DEFAULT_SCENARIO_NORADS, DEFAULT_SCREEN_START_UTC, hours=4.0)


def test_window_level_threshold_calibration_and_validation_separation(crossing_scenario):
    chi2_single = chi2_nis_threshold(dof=3, false_alarm_prob=0.01)
    assert DEFAULT_WINDOW_CALIBRATED_NIS_THRESHOLD > chi2_single

    cal = calibrate_window_nis_threshold(
        scenario=crossing_scenario,
        target_object="object_a",
        n_trials=80,
        base_seed=10000,
        target_window_false_alarm_prob=0.01,
    )
    assert cal["calibration_method"] == "MONTE_CARLO_MAX_PERSISTENT_NIS_QUANTILE"
    assert cal["calibrated_nis_threshold"] > chi2_single
    assert cal["mean_within_trial_lag1_nis_autocorr"] > 0.30

    # Disjoint validation seeds must not overlap calibration seeds
    val = run_nis_monte_carlo_calibration(
        scenario=crossing_scenario,
        target_object="object_a",
        n_trials=80,
        base_seed=20000,
        nis_threshold=DEFAULT_WINDOW_CALIBRATED_NIS_THRESHOLD,
    )
    assert set(range(cal["seed_range"][0], cal["seed_range"][1] + 1)).isdisjoint(
        range(val["seed_range"][0], val["seed_range"][1] + 1)
    )
    assert val["threshold_mode"] == "WINDOW_CALIBRATED_MONTE_CARLO"
    assert val["nis_threshold"] == pytest.approx(DEFAULT_WINDOW_CALIBRATED_NIS_THRESHOLD)
    assert 2.0 < val["empirical_mean_nis"] < 4.2
    assert val["persistent_false_alarm_rate"] <= 0.05

    with pytest.raises(ValueError):
        calibrate_window_nis_threshold(scenario=crossing_scenario, target_window_false_alarm_prob=1.5)


def test_window_calibrated_no_anomaly_control(crossing_scenario):
    zero_ctrl = run_anomaly_detection_experiment(
        scenario=crossing_scenario,
        target_object="object_a",
        delta_v_m_s=0.0,
        sample_initial_error=False,
        nis_threshold=DEFAULT_WINDOW_CALIBRATED_NIS_THRESHOLD,
        seed=42,
    )
    assert zero_ctrl["simulation_label"] == "SIMULATED"
    assert zero_ctrl["operational_anomaly_detection"] is False
    assert zero_ctrl["dynamics_and_uncertainty"]["initial_truth_error_mode"] == "ZERO_ANCHOR_ONLY"
    ds = zero_ctrl["detection_summary"]
    assert ds["classification"] == "NO_ANOMALY"
    assert ds["threshold_mode"] == "WINDOW_CALIBRATED_MONTE_CARLO"
    assert ds["nis_threshold"] == pytest.approx(DEFAULT_WINDOW_CALIBRATED_NIS_THRESHOLD)
    assert ds["exceedance_count"] == 0
    assert ds["max_persistent_nis"] < DEFAULT_WINDOW_CALIBRATED_NIS_THRESHOLD
    assert ds["max_deterministic_orbit_deviation_km"] == pytest.approx(0.0, abs=1e-12)


@pytest.mark.parametrize(
    ("direction", "dv_m_s"),
    [
        ("I", 5.0),
        ("C", 5.0),
        ("R", 15.0),
    ],
)
def test_window_calibrated_persistent_manoeuvre_detection(crossing_scenario, direction, dv_m_s):
    res = run_anomaly_detection_experiment(
        scenario=crossing_scenario,
        target_object="object_a",
        injection_offset_seconds=300.0,
        ric_direction=direction,
        delta_v_m_s=dv_m_s,
        sample_initial_error=False,
        nis_threshold=DEFAULT_WINDOW_CALIBRATED_NIS_THRESHOLD,
        seed=42,
    )
    ds = res["detection_summary"]
    assert res["anomaly_injection"]["ric_direction"] == direction
    assert ds["threshold_mode"] == "WINDOW_CALIBRATED_MONTE_CARLO"
    assert ds["pre_injection_exceedance_count"] == 0
    assert ds["classification"] == "PERSISTENT_MANOEUVRE"
    assert ds["persistent_manoeuvre_detected"] is True
    assert ds["max_consecutive_exceedances"] >= 3
    assert ds["max_persistent_nis"] > DEFAULT_WINDOW_CALIBRATED_NIS_THRESHOLD
    assert ds["detection_latency_seconds"] is not None
    assert ds["detection_latency_seconds"] > 0.0
    assert ds["final_truth_position_deviation_km"] > 3.0


def test_window_calibrated_sensitivity_small_vs_detectable(crossing_scenario):
    sweep = run_calibrated_sensitivity_sweep(
        scenario=crossing_scenario,
        target_object="object_a",
        directions=("I",),
        magnitudes_m_s=(0.0, 0.5, 5.0),
        n_trials=20,
        base_seed=30000,
        nis_threshold=DEFAULT_WINDOW_CALIBRATED_NIS_THRESHOLD,
    )
    row_0, row_small, row_det = sweep
    assert row_small["nis_threshold"] == pytest.approx(DEFAULT_WINDOW_CALIBRATED_NIS_THRESHOLD)
    assert row_small["post_injection_detection_probability"] <= 0.15
    assert row_det["post_injection_detection_probability"] >= 0.90
    lo, hi = row_det["post_injection_detection_wilson_95ci"]
    assert 0.0 <= lo <= row_det["post_injection_detection_probability"] <= hi <= 1.0
    assert row_det["mean_max_nis"] > row_small["mean_max_nis"] >= row_0["mean_max_nis"] - 1e-9


def test_window_calibrated_isolated_outlier_rejection(crossing_scenario):
    res = run_anomaly_detection_experiment(
        scenario=crossing_scenario,
        target_object="object_a",
        delta_v_m_s=0.0,
        sample_initial_error=False,
        outlier_offset_seconds=600.0,
        outlier_ric_km=(8.0, 0.0, 0.0),
        consecutive_required=3,
        nis_threshold=DEFAULT_WINDOW_CALIBRATED_NIS_THRESHOLD,
        seed=42,
    )
    ds = res["detection_summary"]
    assert ds["exceedance_count"] == 1
    assert ds["max_consecutive_exceedances"] == 1
    assert ds["max_nis"] > DEFAULT_WINDOW_CALIBRATED_NIS_THRESHOLD
    assert ds["max_persistent_nis"] < DEFAULT_WINDOW_CALIBRATED_NIS_THRESHOLD
    assert ds["classification"] == "ISOLATED_OUTLIER"
    assert ds["persistent_manoeuvre_detected"] is False
    assert ds["detection_latency_seconds"] is None
    assert ds["max_deterministic_orbit_deviation_km"] == pytest.approx(0.0, abs=1e-12)
    assert compute_max_persistent_nis([1.0, 20.0, 2.0, 1.0], consecutive_required=3) == pytest.approx(1.0)
    assert compute_max_persistent_nis([1.0, 20.0, 15.0, 14.0, 1.0], consecutive_required=3) == pytest.approx(14.0)


def test_calibrated_deterministic_reproducibility_and_validation(crossing_scenario):
    run_1 = run_anomaly_detection_experiment(
        scenario=crossing_scenario,
        target_object="object_b",
        ric_direction="cross-track",
        delta_v_m_s=5.0,
        sample_initial_error=True,
        nis_threshold=DEFAULT_WINDOW_CALIBRATED_NIS_THRESHOLD,
        seed=123,
    )
    run_2 = run_anomaly_detection_experiment(
        scenario=crossing_scenario,
        target_object="object_b",
        ric_direction="C",
        delta_v_m_s=5.0,
        sample_initial_error=True,
        nis_threshold=DEFAULT_WINDOW_CALIBRATED_NIS_THRESHOLD,
        seed=123,
    )
    assert run_1["dynamics_and_uncertainty"]["initial_truth_error_mode"] == "SAMPLED_FROM_P0"
    assert run_1["dynamics_and_uncertainty"]["initial_error_teme"] == run_2["dynamics_and_uncertainty"]["initial_error_teme"]
    assert run_1["detection_summary"] == run_2["detection_summary"]
    assert [p["nis"] for p in run_1["time_series"]] == [p["nis"] for p in run_2["time_series"]]

    with pytest.raises(ValueError):
        normalize_ric_direction("INVALID")
    with pytest.raises(ValueError):
        run_anomaly_detection_experiment(scenario=crossing_scenario, consecutive_required=1)
    with pytest.raises(ValueError):
        run_anomaly_detection_experiment(scenario=crossing_scenario, nis_threshold=0.0)
