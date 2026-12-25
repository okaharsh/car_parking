from datetime import timedelta

import numpy as np
import pytest

from backend.orbital.propagator import load_catalogue
from backend.retasking import (
    DEFAULT_PRE_RETASK_WINDOW_THRESHOLD,
    DEFAULT_SCENARIO_NORADS,
    DEFAULT_SCREEN_START_UTC,
    DEFAULT_WINDOW_CALIBRATED_NIS_THRESHOLD,
    ManoeuvreUncertaintyConfig,
    POLICIES,
    ProcessNoiseConfig,
    boundary_ambiguity_b,
    build_paired_retasking_trial,
    calibrate_pre_retask_nis_threshold,
    compute_causal_manoeuvre_covariance,
    folded_normal_band_probabilities,
    gaussian_3d_band_probabilities,
    run_retasking_monte_carlo,
    run_retasking_policy_comparison,
    score_retasking_candidates,
    select_crossing_scenario,
    shannon_entropy_nats,
    validate_3d_band_probabilities_vs_mc,
    validate_folded_normal_vs_3d_mc,
    validate_pre_retask_nis_threshold,
)
from backend.retasking.ekf import _propagate_state_and_cov
from backend.retasking.policy import _prepare_retasking_context
from backend.retasking.uncertainty import UncertaintyPropagator


@pytest.fixture(scope="module")
def stage2c_context():
    sc = select_crossing_scenario(load_catalogue(), DEFAULT_SCENARIO_NORADS, DEFAULT_SCREEN_START_UTC, 4.0)
    return _prepare_retasking_context(scenario=sc)


def test_baseline_reconciliation_between_sgp4_and_cowell_j2(stage2c_context):
    br = stage2c_context["baseline_reconciliation"]
    assert br["sgp4_screening_miss_km"] == pytest.approx(3.396009, abs=1e-4)
    assert br["cowell_j2_nominal_miss_km"] == pytest.approx(3.410024, abs=1e-4)
    assert br["sgp4_vs_cowell_offset_km"] < 0.025
    assert br["sgp4_risk_band"] == "PROTOTYPE_MEDIUM_ALERT"
    assert br["cowell_j2_risk_band"] == "PROTOTYPE_MEDIUM_ALERT"


@pytest.mark.parametrize("boundary_km", [1.0, 5.0, 25.0])
def test_boundary_entropy_vs_delta_b_and_3d_prob_vs_mc(stage2c_context, boundary_km):
    # At an exact screening boundary, covariance-only delta_b vanishes identically,
    # whereas 3D MI entropy reduction remains strictly positive because innovations shift separation.
    b_pre = boundary_ambiguity_b(boundary_km, 1.5)
    b_post = boundary_ambiguity_b(boundary_km, 0.5)
    assert b_pre == pytest.approx(0.5, abs=1e-12)
    assert b_post == pytest.approx(0.5, abs=1e-12)
    assert b_pre - b_post == pytest.approx(0.0, abs=1e-12)

    t_1710 = stage2c_context["t_anchor_utc"] + timedelta(seconds=1710.0)
    prop = UncertaintyPropagator()
    sa, pa = _propagate_state_and_cov(
        stage2c_context["objects"]["object_a"]["x0"],
        stage2c_context["objects"]["object_a"]["p0_teme"],
        1710.0,
        prop,
        ProcessNoiseConfig("zero"),
    )
    sb, pb = _propagate_state_and_cov(
        stage2c_context["objects"]["object_b"]["x0"],
        stage2c_context["objects"]["object_b"]["p0_teme"],
        1710.0,
        prop,
        ProcessNoiseConfig("zero"),
    )
    sa_tca, _ = prop.compute_stm(sa, 90.0)
    sb_tca, _ = prop.compute_stm(sb, 90.0)
    rel_tca = sa_tca[:3] - sb_tca[:3]
    u_rel = rel_tca / np.linalg.norm(rel_tca)
    sa_bound = sa.copy()
    sa_bound[:3] = sa[:3] + (boundary_km - float(np.linalg.norm(rel_tca))) * u_rel

    choice = score_retasking_candidates(
        "DECISION_IMPACT",
        {"object_a": sa_bound, "object_b": sb},
        {"object_a": pa, "object_b": pb},
        ["object_a", "object_b"],
        t_1710,
        stage2c_context["tca_utc"],
    )
    for key in ("object_a", "object_b"):
        cand = choice["candidate_scores"][key]
        assert cand["prob_model"] == "3D_RAO_BLACKWELLIZED_SOBOL"
        assert cand["quadrature_weight_sum"] == pytest.approx(1.0, abs=1e-12)
        assert cand["mi_score_nats"] >= -1e-12
        assert cand["direct_entropy_diff_nats"] >= -1e-12
        assert cand["mi_score_nats"] > 0.04
        # Consistent 3D model ensures marginalized posterior agrees closely with direct prior
        assert cand["mixture_vs_direct_max_prob_diff"] < 0.03

    # Validate 3D RB-Sobol directly against independent 50k 3D Monte Carlo across orientations
    q_rot = np.linalg.qr(np.array([[1.0, 0.4, -0.2], [0.2, 1.0, 0.5], [-0.3, 0.1, 1.0]]))[0]
    cov_rot = q_rot @ np.diag([1.2 ** 2, 2.5 ** 2, 0.7 ** 2]) @ q_rot.T
    chk_3d = validate_3d_band_probabilities_vs_mc([boundary_km, 0.0, 0.0], cov_rot, n_mc_samples=50000, m_pow=10, seed=95001)
    assert sum(chk_3d["p_3d_qmc"]) == pytest.approx(1.0, abs=1e-12)
    assert chk_3d["max_abs_prob_error"] < 0.006
    assert chk_3d["entropy_abs_error_nats"] < 0.015

    # Explicit regression record: 3D method beats legacy 1D Folded Normal cleanly at 1/5 km
    chk_legacy = validate_folded_normal_vs_3d_mc(boundary_km, cov_rot, n_samples=20000, seed=95002)
    if boundary_km in (1.0, 5.0):
        assert chk_3d["max_abs_prob_error"] < chk_legacy["max_abs_prob_error"] * 0.1
    assert shannon_entropy_nats(gaussian_3d_band_probabilities([boundary_km, 0.0, 0.0], cov_rot)) >= 0.0
    assert shannon_entropy_nats(folded_normal_band_probabilities(boundary_km, 0.5)) >= 0.0


def test_3d_band_probabilities_orientations_and_quadrature_consistency(stage2c_context):
    cov_major = np.diag([3.5 ** 2, 0.7 ** 2, 0.5 ** 2])
    cov_minor = np.diag([0.5 ** 2, 3.5 ** 2, 0.7 ** 2])
    chk_maj = validate_3d_band_probabilities_vs_mc([3.410024, 0.0, 0.0], cov_major, n_mc_samples=50000, m_pow=10, seed=96001)
    chk_min = validate_3d_band_probabilities_vs_mc([3.410024, 0.0, 0.0], cov_minor, n_mc_samples=50000, m_pow=10, seed=96002)
    assert chk_maj["max_abs_prob_error"] < 0.006
    assert chk_min["max_abs_prob_error"] < 0.006
    # Verify distinct anisotropy orientations shift HIGH_ALERT mass as expected physically
    assert chk_maj["p_3d_qmc"][0] > 0.05 and chk_min["p_3d_qmc"][0] < 0.005

    # Baseline 1710s candidate check: prior & marginalized posteriors match within < 0.01
    t_1710 = stage2c_context["t_anchor_utc"] + timedelta(seconds=1710.0)
    prop = UncertaintyPropagator()
    sa, pa = _propagate_state_and_cov(
        stage2c_context["objects"]["object_a"]["x0"],
        stage2c_context["objects"]["object_a"]["p0_teme"],
        1710.0,
        prop,
        ProcessNoiseConfig("zero"),
    )
    sb, pb = _propagate_state_and_cov(
        stage2c_context["objects"]["object_b"]["x0"],
        stage2c_context["objects"]["object_b"]["p0_teme"],
        1710.0,
        prop,
        ProcessNoiseConfig("zero"),
    )
    choice = score_retasking_candidates(
        "DECISION_IMPACT",
        {"object_a": sa, "object_b": sb},
        {"object_a": pa, "object_b": pb},
        ["object_a", "object_b"],
        t_1710,
        stage2c_context["tca_utc"],
    )
    for key in ("object_a", "object_b"):
        assert choice["candidate_scores"][key]["mixture_vs_direct_max_prob_diff"] < 0.01
        assert choice["candidate_scores"][key]["mi_score_nats"] >= 0.0


def test_causal_manoeuvre_covariance_prior_and_single_application(stage2c_context):
    x0 = stage2c_context["objects"]["object_a"]["x0"]
    q_default = compute_causal_manoeuvre_covariance(
        x0, trigger_offset_seconds=1260.0, config=ManoeuvreUncertaintyConfig((3.0, 5.0, 3.0))
    )
    q_wide = compute_causal_manoeuvre_covariance(
        x0, trigger_offset_seconds=1260.0, config=ManoeuvreUncertaintyConfig((6.0, 10.0, 6.0))
    )
    assert q_default["metrics"]["is_psd"] is True
    assert q_default["metrics"]["symmetry_max_error"] < 1e-10
    assert q_default["causal_window_seconds"] == [0.0, 1260.0]
    assert q_wide["metrics"]["pos_trace_km2"] == pytest.approx(4.0 * q_default["metrics"]["pos_trace_km2"], rel=1e-9)

    with pytest.raises(ValueError):
        ManoeuvreUncertaintyConfig(impulse_sigma_ric_m_s=(-1.0, 5.0, 3.0))
    with pytest.raises(ValueError):
        ManoeuvreUncertaintyConfig(n_time_knots=0)


def test_pre_retask_calibration_disjoint_from_validation_and_30m_threshold(stage2c_context):
    assert DEFAULT_PRE_RETASK_WINDOW_THRESHOLD != pytest.approx(DEFAULT_WINDOW_CALIBRATED_NIS_THRESHOLD)
    sc = stage2c_context["scenario"]
    cal = calibrate_pre_retask_nis_threshold(scenario=sc, n_trials=40, base_seed=50000)
    val = validate_pre_retask_nis_threshold(
        threshold=DEFAULT_PRE_RETASK_WINDOW_THRESHOLD, scenario=sc, n_trials=40, base_seed=60000
    )
    assert cal["steps_per_trial"] == 26
    assert val["steps_per_trial"] == 26
    assert set(range(cal["seed_range"][0], cal["seed_range"][1] + 1)).isdisjoint(
        range(val["seed_range"][0], val["seed_range"][1] + 1)
    )
    assert 2.0 < val["empirical_mean_nis"] < 4.2


def test_paired_randomness_determinism_and_policy_comparison(stage2c_context):
    # 1. Paired noise invariance when two policies observe the same object & slot
    t1 = build_paired_retasking_trial(stage2c_context, trial_idx=3, experiment_seed=71000, delta_v_m_s=0.0)
    t2 = build_paired_retasking_trial(stage2c_context, trial_idx=3, experiment_seed=71000, delta_v_m_s=0.0)
    assert np.array_equal(t1["objects"]["object_a"]["dx0"], t2["objects"]["object_a"]["dx0"])
    for slot_idx in range(len(t1["objects"]["object_a"]["pass_obs_by_slot"])):
        o1 = t1["objects"]["object_a"]["pass_obs_by_slot"][slot_idx]
        o2 = t2["objects"]["object_a"]["pass_obs_by_slot"][slot_idx]
        if o1 is not None:
            assert np.array_equal(o1["z_meas"], o2["z_meas"])

    # 2. Full 4-policy comparison on both no-manoeuvre and manoeuvre + forced false-alarm cases
    comp_nom = run_retasking_policy_comparison(context=stage2c_context, trial_idx=0, experiment_seed=70000)
    comp_man = run_retasking_policy_comparison(
        context=stage2c_context,
        trial_idx=0,
        experiment_seed=72000,
        manoeuvre_object="object_b",
        ric_direction="I",
        delta_v_m_s=5.0,
    )
    comp_fa = run_retasking_policy_comparison(
        context=stage2c_context,
        trial_idx=0,
        experiment_seed=73000,
        delta_v_m_s=0.0,
        force_false_anomaly_on="object_a",
    )

    for comp in (comp_nom, comp_man, comp_fa):
        assert comp["simulation_label"] == "SIMULATED"
        assert comp["collision_probability_valid"] is False
        assert comp["autonomous_collision_avoidance"] is False
        for pol in POLICIES:
            res = comp["policies"][pol]
            assert res["posterior_a_is_psd"] is True
            assert res["posterior_b_is_psd"] is True
            assert res["total_observations"] <= 6

    # Decision-impact strictly shrinks miss-axis uncertainty vs catalogue-only
    assert (
        comp_nom["policies"]["DECISION_IMPACT"]["sigma_miss_tca_km"]
        < comp_nom["policies"]["CATALOGUE_ONLY"]["sigma_miss_tca_km"]
    )
    assert comp_fa["policies"]["DECISION_IMPACT"]["anomaly_cov_applied"]["object_a"] is True
    assert comp_fa["policies"]["DECISION_IMPACT"]["anomaly_cov_applied"]["object_b"] is False

    # 3. Small Monte Carlo regression check on manoeuvre resolution
    mc = run_retasking_monte_carlo(
        n_trials=8,
        experiment_seed=72000,
        manoeuvre_object="object_b",
        ric_direction="I",
        delta_v_m_s=5.0,
        context=stage2c_context,
    )
    assert mc["policies"]["DECISION_IMPACT"]["classification_accuracy"] > mc["policies"]["CATALOGUE_ONLY"]["classification_accuracy"]
    assert mc["policies"]["DECISION_IMPACT"]["mean_miss_abs_error_km"] < mc["policies"]["CATALOGUE_ONLY"]["mean_miss_abs_error_km"]
