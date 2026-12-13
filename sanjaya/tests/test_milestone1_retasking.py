import math
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from backend.orbital.propagator import load_catalogue
from backend.retasking import (
    COVARIANCE_PROFILES,
    DEFAULT_RETASKING_ARC_MINUTES,
    DEFAULT_SCENARIO_NORADS,
    DEFAULT_SCREEN_START_UTC,
    SimulatedCovarianceModel,
    UncertaintyPropagator,
    cov_6x6_metrics,
    fast_screen_catalogue,
    load_retasking_reference_pair,
    refine_tca_precise,
    ric_to_teme_matrix,
    run_covariance_sensitivity_analysis,
    run_matched_dynamics_no_anomaly_control,
    run_no_anomaly_control,
    select_crossing_scenario,
    teme_to_ric_matrix,
    transform_cov_ric_to_teme,
    transform_cov_teme_to_ric,
)
from backend.screening.conjunction import initialize_satellite, propagate_satrec


def test_refine_tca_precise_converges_on_modern_unix_timestamps():
    """Ensure TCA refinement scales cleanly at 2026+ Unix epochs without premature exit."""
    start = datetime(2026, 12, 7, 18, 0, 0, tzinfo=timezone.utc)
    end = start + timedelta(seconds=60.0)

    def provider(ts: datetime):
        t = (ts - start).total_seconds()
        # Cross at exactly t = 17.3456 s with 1.25 km miss in Y
        return [10.0 * (t - 17.3456), 0.625, 0.0], [-10.0 * (t - 17.3456), -0.625, 0.0]

    tca, miss, _, nit = refine_tca_precise(start, end, provider)
    assert nit >= 5
    assert abs((tca - start).total_seconds() - 17.3456) < 1e-4
    assert abs(miss - 1.25) < 1e-6


def test_selected_crossing_scenario_reproducible_and_non_docked():
    records = load_catalogue()
    first = select_crossing_scenario(records, DEFAULT_SCENARIO_NORADS, DEFAULT_SCREEN_START_UTC, hours=4.0)
    second = select_crossing_scenario(records, DEFAULT_SCENARIO_NORADS, DEFAULT_SCREEN_START_UTC, hours=4.0)

    ev1 = first["event"]
    ev2 = second["event"]
    assert ev1["tca_utc"] == ev2["tca_utc"]
    assert ev1["miss_distance_km"] == pytest.approx(ev2["miss_distance_km"], abs=1e-9)
    assert ev1["object_a"]["norad_cat_id"] == 30802
    assert ev1["object_b"]["norad_cat_id"] == 33741
    assert ev1["relative_velocity_km_s"] > 10.0
    assert 0.5 < ev1["miss_distance_km"] < 10.0

    # Fast spatial/temporal screening on a 50-object slice containing both objects finds it too
    subset = [r for r in records[:40]]
    for nid in DEFAULT_SCENARIO_NORADS:
        rec = next(r for r in records if int(r["NORAD_CAT_ID"]) == nid)
        if all(int(x["NORAD_CAT_ID"]) != nid for x in subset):
            subset.append(rec)
    screened = fast_screen_catalogue(
        subset,
        start_utc=DEFAULT_SCREEN_START_UTC,
        hours=4.0,
        step_seconds=10.0,
        miss_threshold_km=10.0,
        min_rel_speed_km_s=1.0,
    )
    found_pairs = {
        tuple(sorted((e["object_a"]["norad_cat_id"], e["object_b"]["norad_cat_id"])))
        for e in screened["events"]
    }
    assert (30802, 33741) in found_pairs


def test_ric_teme_covariance_transformations_and_psd():
    records = load_catalogue()
    rec = next(r for r in records if int(r["NORAD_CAT_ID"]) == 30802)
    sat = initialize_satellite(rec)
    pos, vel, _ = propagate_satrec(sat, DEFAULT_SCREEN_START_UTC)

    q = ric_to_teme_matrix(pos, vel)
    q_t = teme_to_ric_matrix(pos, vel)
    np.testing.assert_allclose(q @ q_t, np.eye(3), atol=1e-12)
    np.testing.assert_allclose(q_t @ q, np.eye(3), atol=1e-12)
    assert np.linalg.det(q) == pytest.approx(1.0, abs=1e-12)

    model = SimulatedCovarianceModel("baseline")
    p_ric = model.build_ric_covariance(age_hours=12.0)
    p_teme = transform_cov_ric_to_teme(p_ric, pos, vel)
    p_ric_roundtrip = transform_cov_teme_to_ric(p_teme, pos, vel)

    np.testing.assert_allclose(p_ric_roundtrip, p_ric, atol=1e-12)
    m_teme = cov_6x6_metrics(p_teme)
    m_ric = cov_6x6_metrics(p_ric)
    assert m_teme["symmetry_max_error"] < 1e-12
    assert m_teme["is_psd"] is True
    assert m_teme["min_eigenvalue"] > 0.0
    assert m_teme["pos_trace_km2"] == pytest.approx(m_ric["pos_trace_km2"], rel=1e-12)


def test_uncertainty_propagation_stm_and_psd():
    records = load_catalogue()
    rec = next(r for r in records if int(r["NORAD_CAT_ID"]) == 30802)
    sat = initialize_satellite(rec)
    pos, vel, _ = propagate_satrec(sat, DEFAULT_SCREEN_START_UTC)
    x0 = np.array(pos + vel, dtype=np.float64)

    model = SimulatedCovarianceModel("baseline")
    p0_teme = model.build_teme_covariance(pos, vel, age_hours=12.0)
    propagator = UncertaintyPropagator(cov_model=model)

    prop = propagator.propagate(x0, p0_teme, duration_seconds=1800.0, include_process_noise=True)
    assert prop["metrics_teme"]["is_psd"] is True
    assert prop["metrics_ric"]["is_psd"] is True
    assert prop["metrics_teme"]["symmetry_max_error"] < 1e-10
    # Symplectic/Hamiltonian Cowell+J2 flow preserves phase-space volume: det(Phi) ~ 1.0
    assert abs(prop["stm_det"] - 1.0) < 1e-3
    # Over 30 min, velocity uncertainty + orbital shear grows position trace
    assert prop["metrics_teme"]["pos_trace_km2"] > cov_6x6_metrics(p0_teme)["pos_trace_km2"]


def test_covariance_sensitivity_and_explicit_disclaimers():
    records = load_catalogue()
    scenario = select_crossing_scenario(records, DEFAULT_SCENARIO_NORADS, DEFAULT_SCREEN_START_UTC, hours=4.0)
    sensitivity = run_covariance_sensitivity_analysis(scenario, arc_minutes=30.0)

    assert "SIMULATED_BASELINE_COVARIANCE" in sensitivity["disclaimer"]
    assert "no Pc" in sensitivity["disclaimer"]
    profiles = sensitivity["profiles"]
    assert set(profiles.keys()) == set(COVARIANCE_PROFILES.keys())

    for prof in profiles.values():
        assert prof["covariance_source"] == "SIMULATED_BASELINE_COVARIANCE"
        assert prof["operational_covariance"] is False
        assert prof["collision_probability_valid"] is False
        assert prof["a_is_psd"] is True
        assert prof["b_is_psd"] is True

    assert profiles["tight"]["combined_miss_axis_sigma_km"] < profiles["baseline"]["combined_miss_axis_sigma_km"]
    assert profiles["baseline"]["combined_miss_axis_sigma_km"] < profiles["conservative"]["combined_miss_axis_sigma_km"]


def test_stm_finite_difference_convergence():
    records = load_retasking_reference_pair()
    rec = next(r for r in records if int(r["NORAD_CAT_ID"]) == 30802)
    sat = initialize_satellite(rec)
    pos, vel, _ = propagate_satrec(sat, DEFAULT_SCREEN_START_UTC)
    x0 = np.array(pos + vel, dtype=np.float64)

    propagator = UncertaintyPropagator()
    _, phi_default = propagator.compute_stm(x0, duration_seconds=1800.0)
    _, phi_fine = propagator.compute_stm(
        x0, duration_seconds=1800.0, delta_pos_km=0.0005, delta_vel_km_s=5e-7
    )

    J = np.block([
        [np.zeros((3, 3)), np.eye(3)],
        [-np.eye(3), np.zeros((3, 3))],
    ])
    symplectic_err = float(np.max(np.abs(phi_default.T @ J @ phi_default - J)))
    det_err = abs(float(np.linalg.det(phi_default)) - 1.0)
    rel_diff = float(np.linalg.norm(phi_default - phi_fine) / np.linalg.norm(phi_fine))

    assert symplectic_err < 1e-5
    assert det_err < 1e-7
    assert rel_diff < 1e-7


def test_matched_cowell_j2_no_anomaly_control_within_numerical_envelope():
    records = load_catalogue()
    scenario = select_crossing_scenario(records, DEFAULT_SCENARIO_NORADS, DEFAULT_SCREEN_START_UTC, hours=4.0)
    tca_utc = datetime.fromisoformat(scenario["event"]["tca_utc"].replace("Z", "+00:00"))

    control = run_matched_dynamics_no_anomaly_control(
        scenario["record_a"],
        scenario["record_b"],
        tca_utc,
        arc_minutes=DEFAULT_RETASKING_ARC_MINUTES,
    )
    assert control["control_type"] == "MATCHED_COWELL_J2_NO_ANOMALY_CONTROL"
    assert control["arc_minutes"] == 30.0
    assert control["miss_distance_residual_km"] < 1e-5
    for obj_key in ("object_a_control", "object_b_control"):
        assert control[obj_key]["position_residual_km"] < 1e-5
        assert control[obj_key]["position_nis_vs_propagated_cov"] < 1e-8


def test_no_anomaly_control_mismatch_below_false_alarm_threshold():
    """Separate SGP4-vs-Cowell+J2 force-model-mismatch check (not treated as a manoeuvre)."""
    records = load_catalogue()
    scenario = select_crossing_scenario(records, DEFAULT_SCENARIO_NORADS, DEFAULT_SCREEN_START_UTC, hours=4.0)
    tca_utc = datetime.fromisoformat(scenario["event"]["tca_utc"].replace("Z", "+00:00"))

    control_30m = run_no_anomaly_control(scenario["record_a"], scenario["record_b"], tca_utc, arc_minutes=30.0)
    assert control_30m["control_type"] == "NO_ANOMALY_SGP4_VS_COWELL_J2"
    assert control_30m["miss_distance_model_mismatch_km"] < 0.25
    # Natural SGP4 vs Cowell+J2 drift over 30m must remain << 3 sigma baseline position uncertainty
    assert control_30m["object_a_mismatch"]["mahalanobis_sigma"] < 1.0
    assert control_30m["object_b_mismatch"]["mahalanobis_sigma"] < 1.0
