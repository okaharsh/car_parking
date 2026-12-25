"""Deterministic Unit & Integration Tests for Multi-Object Association & Tracking."""

from __future__ import annotations

import json
import math
import threading
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer

import numpy as np
import pytest

from backend.main import SanjayaService, make_handler
from backend.orbital.propagator import parse_epoch
from backend.retasking import (
    ALMATY_STATION,
    DEFAULT_SCENARIO_NORADS,
    DEFAULT_SCREEN_START_UTC,
    TERMINATOR_OPTICAL_STATION,
    MultiTargetTracker,
    ProcessNoiseConfig,
    SimulatedLidarConfig,
    SimulatedOpticalConfig,
    SimulatedRadarConfig,
    TrackManagementConfig,
    associate_global_batch,
    associate_nearest_neighbor,
    associate_probabilistic_pda,
    compare_association_strategies,
    evaluate_candidate_associations,
    generate_multisensor_observations,
    generate_simulated_sensor_observations,
    load_retasking_reference_pair,
    normalize_observation_provenance,
    select_crossing_scenario,
)
from backend.retasking.anomaly import propagate_cowell_j2_grid
from backend.retasking.tracking_benchmark import (
    build_multi_object_tracking_scenario,
    evaluate_tracker_on_scenario,
)
from backend.retasking.uncertainty import SimulatedCovarianceModel
from backend.screening.conjunction import initialize_satellite, propagate_satrec


@pytest.fixture(scope="module")
def crossing_scenario():
    records = load_retasking_reference_pair()
    return select_crossing_scenario(records, DEFAULT_SCENARIO_NORADS, DEFAULT_SCREEN_START_UTC, hours=4.0)


def _http_json(url: str, method: str = "GET", payload: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return int(resp.status), json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return int(err.code), json.loads(err.read().decode("utf-8"))


def test_single_and_multi_object_association_angular_wrapping_and_gating(crossing_scenario):
    tca = datetime.fromisoformat(crossing_scenario["event"]["tca_utc"].replace("Z", "+00:00")).astimezone(timezone.utc)
    t_obs = tca - timedelta(minutes=3)

    p_a, v_a, _ = propagate_satrec(initialize_satellite(crossing_scenario["record_a"]), t_obs)
    p_b, v_b, _ = propagate_satrec(initialize_satellite(crossing_scenario["record_b"]), t_obs)
    x_a = np.array(p_a + v_a, dtype=np.float64)
    x_b = np.array(p_b + v_b, dtype=np.float64)
    p_prior = SimulatedCovarianceModel("baseline").build_teme_covariance(x_a[:3], x_a[3:], age_hours=12.0)

    # Test mixed dimensions: Optical (2D), Radar (2D & 4D), LiDAR (1D)
    obs_rad2 = generate_simulated_sensor_observations(
        [t_obs], x_a.reshape(1, 6), SimulatedRadarConfig(station=ALMATY_STATION), include_noise=False
    )["observations"][0]
    obs_lid1 = generate_simulated_sensor_observations(
        [t_obs], x_b.reshape(1, 6), SimulatedLidarConfig(station=ALMATY_STATION), include_noise=False
    )["observations"][0]

    candidates = {"TRK-A": (x_a, p_prior), "TRK-B": (x_b, p_prior)}
    nn_a = associate_nearest_neighbor(obs_rad2, candidates)
    assert nn_a["assigned_track_id"] == "TRK-A"
    assert nn_a["rejection_reason"] is None

    nn_b = associate_nearest_neighbor(obs_lid1, candidates)
    assert nn_b["assigned_track_id"] == "TRK-B"

    # Angular wrap across 0 / 2*pi seam: inject +2*pi modulo equivalent azimuth on Radar 4D
    rad4_cfg = SimulatedRadarConfig(station=ALMATY_STATION, measurement_mode="range_rate_angles")
    obs_rad4 = generate_simulated_sensor_observations([t_obs], x_a.reshape(1, 6), rad4_cfg, include_noise=False)["observations"][0]
    wrapped_z = obs_rad4["z_meas"].copy()
    wrapped_z[2] = float((wrapped_z[2] + 2.0 * math.pi) % (2.0 * math.pi)) + 2.0 * math.pi
    obs_wrapped = {**obs_rad4, "z_meas": wrapped_z}
    ev_wrap = evaluate_candidate_associations(obs_wrapped, {"TRK-A": (x_a, p_prior)})
    assert ev_wrap["candidates_ranked"][0]["accepted"] is True
    assert ev_wrap["candidates_ranked"][0]["nis"] < 1e-6

    # Gate rejection on large outlier
    spiked = {**obs_rad2, "z_meas": obs_rad2["z_meas"] + np.array([150.0, 4.0])}
    nn_out = associate_nearest_neighbor(spiked, candidates, gate_alpha=0.001)
    assert nn_out["assigned_track_id"] is None
    assert nn_out["rejection_reason"] == "OUTSIDE_STATISTICAL_GATE"


def test_global_hungarian_and_probabilistic_pda_ambiguous_handling(crossing_scenario):
    tca = datetime.fromisoformat(crossing_scenario["event"]["tca_utc"].replace("Z", "+00:00")).astimezone(timezone.utc)
    t_obs = tca - timedelta(minutes=3)
    p_a, v_a, _ = propagate_satrec(initialize_satellite(crossing_scenario["record_a"]), t_obs)
    p_b, v_b, _ = propagate_satrec(initialize_satellite(crossing_scenario["record_b"]), t_obs)
    x_a = np.array(p_a + v_a, dtype=np.float64)
    x_b = np.array(p_b + v_b, dtype=np.float64)
    p_wide = np.eye(6, dtype=np.float64) * 25.0

    rad_cfg = SimulatedRadarConfig(station=ALMATY_STATION)
    obs_a = normalize_observation_provenance(
        generate_simulated_sensor_observations([t_obs], x_a.reshape(1, 6), rad_cfg, include_noise=False)["observations"][0],
        seq_idx=0,
    )
    obs_b = normalize_observation_provenance(
        generate_simulated_sensor_observations([t_obs], x_b.reshape(1, 6), rad_cfg, include_noise=False)["observations"][0],
        seq_idx=1,
    )
    clutter = normalize_observation_provenance(
        {**obs_a, "observation_id": "OBS-CLUTTER-TEST", "z_meas": obs_a["z_meas"] + np.array([500.0, 0.0])},
        seq_idx=2,
    )

    tracks = {"TRK-1": (x_a, p_wide), "TRK-2": (x_b, p_wide)}
    global_res = associate_global_batch([obs_b, obs_a, clutter], tracks)
    assert global_res["assignments"][obs_a["observation_id"]] == "TRK-1"
    assert global_res["assignments"][obs_b["observation_id"]] == "TRK-2"
    assert "OBS-CLUTTER-TEST" in global_res["unassigned_observations"]
    # Strict 1-to-1 exclusion
    assert len(set(global_res["assignments"].values())) == 2

    # Ambiguous close-crossing midpoint between two nearly coincident tracks within gate
    x_a_close = x_a + np.array([1.2, -0.8, 0.5, 0.002, -0.001, 0.001], dtype=np.float64)
    x_mid = 0.5 * (x_a + x_a_close)
    p_big = np.eye(6, dtype=np.float64) * 100.0
    obs_ambig = generate_simulated_sensor_observations([t_obs], x_mid.reshape(1, 6), rad_cfg, include_noise=False)["observations"][0]
    pda_res = associate_probabilistic_pda(obs_ambig, {"TRK-1": (x_a, p_big), "TRK-2": (x_a_close, p_big)})
    assert pda_res["ambiguous"] is True
    assert pda_res["association_mode"] == "PROBABILISTIC"
    total_prob = pda_res["unassociated_probability"] + sum(pda_res["track_probabilities"].values())
    assert total_prob == pytest.approx(1.0, abs=1e-9)

    nn_hold = associate_nearest_neighbor(obs_ambig, {"TRK-1": (x_a, p_big), "TRK-2": (x_a_close, p_big)}, reject_ambiguous=True)
    assert nn_hold["assigned_track_id"] is None
    assert nn_hold["rejection_reason"] == "AMBIGUOUS_COMPETING_TRACKS"


def test_track_lifecycle_initiation_confirmation_coasting_termination_and_handoff(crossing_scenario):
    tca = datetime.fromisoformat(crossing_scenario["event"]["tca_utc"].replace("Z", "+00:00")).astimezone(timezone.utc)
    t_anchor = tca - timedelta(minutes=30)
    offsets = np.linspace(0.0, 1800.0, 61, dtype=np.float64)[:-1]
    timestamps = [t_anchor + timedelta(seconds=float(dt)) for dt in offsets]

    p_b, v_b, _ = propagate_satrec(initialize_satellite(crossing_scenario["record_b"]), t_anchor)
    x0_b = np.array(p_b + v_b, dtype=np.float64)
    states_b = propagate_cowell_j2_grid(x0_b, offsets)

    # Multi-sensor sequence: Optical at Terminator (+600..1080s) -> Radar 4D at Almaty (+1530..1770s)
    opt_cfg = SimulatedOpticalConfig(sensor_id="TERM_OPT", station=TERMINATOR_OPTICAL_STATION)
    rad4_cfg = SimulatedRadarConfig(station=ALMATY_STATION, measurement_mode="range_rate_angles")
    lid_cfg = SimulatedLidarConfig(station=ALMATY_STATION)

    stream = generate_multisensor_observations(timestamps, states_b, (opt_cfg, rad4_cfg, lid_cfg), seed=101)
    # Remove Optical so unseeded 4D Radar initiates -> confirms cleanly
    rad4_stream = [o for o in stream["observations"] if o["sensor_type"] == "radar"]

    cfg = TrackManagementConfig(
        strategy="global_hungarian",
        confirm_min_hits=3,
        confirm_window_scans=4,
        coast_after_misses=1,
        lost_after_misses=2,
        terminate_after_misses=4,
        lost_timeout_seconds=120.0,
        terminate_timeout_seconds=240.0,
    )
    tracker = MultiTargetTracker(config=cfg)
    summary_init = tracker.process_observations(rad4_stream[:1], t_start_utc=t_anchor, t_end_utc=tca)
    assert summary_init["counts"]["tentative"] == 1
    assert summary_init["tracks"][0]["norad_id"] is None  # Never invent NORAD ID
    assert summary_init["tracks"][0]["catalog_object_id"] is None

    # Feed remaining Radar4 + LiDAR observations to verify confirmation & sensor handoff
    lid_stream = [o for o in stream["observations"] if o["sensor_type"] == "lidar"]
    next_batch = sorted(rad4_stream[1:] + lid_stream, key=lambda o: o["timestamp_dt"])
    summary_conf = tracker.process_observations(next_batch, t_start_utc=t_anchor, t_end_utc=tca)
    assert summary_conf["counts"]["confirmed"] == 1
    trk = summary_conf["tracks"][0]
    assert "radar" in trk["sensor_history"]
    assert "lidar" in trk["sensor_history"]
    assert trk["is_psd"] is True

    # Test duplicate prevention & non-causal past timestamp rejection
    n_obs_before = len(tracker.get_observation_history()["observations"])
    tracker.process_observations([next_batch[0]], t_start_utc=t_anchor, t_end_utc=tca)
    assert len(tracker.get_observation_history()["observations"]) == n_obs_before
    assert any(r["reason"] in ("OUTSIDE_FILTER_WINDOW", "DUPLICATE_OBSERVATION") for r in tracker.get_observation_history()["rejected_observations"])

    # Coasting -> Lost -> Terminated via unrelated decoy misses
    p_a, v_a, _ = propagate_satrec(initialize_satellite(crossing_scenario["record_a"]), t_anchor)
    x0_a = np.array(p_a + v_a, dtype=np.float64)
    states_a = propagate_cowell_j2_grid(x0_a, offsets)
    decoy_stream = generate_multisensor_observations(timestamps[-6:], states_a[-6:], (rad4_cfg,), seed=202)["observations"]
    # Run decoy scans well past lost/terminate window
    later_times = [tca + timedelta(seconds=60 * i) for i in range(1, 6)]
    states_late = propagate_cowell_j2_grid(states_a[-1], np.array([60.0 * i for i in range(1, 6)]))
    late_decoys = generate_multisensor_observations(later_times, states_late, (rad4_cfg,), seed=303)["observations"]
    # Even if late_decoys aren't above horizon, use synthetic far-range valid obs to advance tracker clock cleanly
    for idx_t, ts_late in enumerate(later_times):
        far_obs = {
            **rad4_stream[-1],
            "observation_id": f"OBS-DECOY-{idx_t}",
            "timestamp_dt": ts_late,
            "timestamp_utc": ts_late.isoformat().replace("+00:00", "Z"),
            "z_meas": rad4_stream[-1]["z_meas"] + np.array([800.0, 3.0, 1.5, 0.1]),
        }
        tracker.process_observations([far_obs], t_start_utc=t_anchor, t_end_utc=ts_late + timedelta(seconds=10))

    final_tracks = {t["track_id"]: t for t in tracker.get_tracks_summary()["tracks"]}
    assert final_tracks[trk["track_id"]]["lifecycle_state"] == "TERMINATED"
    # Confirm terminated track stays inactive on subsequent calls
    assert trk["track_id"] not in tracker._active_track_ids()


def test_multi_object_benchmark_and_truth_isolation(crossing_scenario):
    bundle = build_multi_object_tracking_scenario(scenario=crossing_scenario, seed=75000, include_outliers=True)
    # Strip truth before inspecting tracker
    eval_res = evaluate_tracker_on_scenario(bundle, tracker_config=TrackManagementConfig(strategy="global_hungarian"))
    m = eval_res["metrics"]
    assert m["simulation_label"] == "SIMULATED"
    assert m["operational_observations"] is False
    assert m["correct_association_rate"] >= 0.85
    assert m["outlier_rejection_rate"] == 1.0
    assert m["identity_switch_count"] == 0
    assert m["mean_pos_error_km"] < 2.0

    # Strategy comparison across NN, Global Hungarian, Probabilistic PDA
    cmp = compare_association_strategies(seed=75000, include_outliers=True)
    assert set(cmp["strategies"].keys()) == {"nearest_neighbor", "global_hungarian", "probabilistic_pda"}
    assert cmp["strategies"]["global_hungarian"]["outlier_rejection_rate"] == 1.0


def test_tracking_http_endpoints_and_strict_validation():
    service = SanjayaService()
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(service))
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        base = f"http://127.0.0.1:{port}"
        c_trk, tracks = _http_json(f"{base}/api/tracking/tracks")
        assert c_trk == 200
        assert tracks["operational_observations"] is False
        assert tracks["truth_vectors_exposed"] is False
        assert tracks["counts"]["confirmed"] >= 2

        first_tid = tracks["tracks"][0]["track_id"]
        c_det, detail = _http_json(f"{base}/api/tracking/tracks/{first_tid}")
        assert c_det == 200
        assert detail["truth_vectors_exposed"] is False
        assert len(detail["track"]["state_history"]) >= 1

        c_404, _ = _http_json(f"{base}/api/tracking/tracks/TRK-DOES-NOT-EXIST")
        assert c_404 == 404

        c_obs, obs_res = _http_json(f"{base}/api/tracking/observations")
        assert c_obs == 200
        assert obs_res["provenance"] == "SIMULATED"
        assert "observation_id" in obs_res["observations"][0]

        c_assoc, assoc_res = _http_json(f"{base}/api/tracking/associations")
        assert c_assoc == 200
        assert assoc_res["total_evaluated"] > 0

        c_met, met_res = _http_json(f"{base}/api/tracking/metrics")
        assert c_met == 200
        assert set(met_res["strategy_comparison"].keys()) == {"nearest_neighbor", "global_hungarian", "probabilistic_pda"}

        c_run, run_res = _http_json(
            f"{base}/api/tracking/run",
            method="POST",
            payload={"strategy": "probabilistic_pda", "sensor_outage_mode": "partial_radar_outage", "seed": 75000},
        )
        assert c_run == 200
        assert run_res["config"]["strategy"] == "probabilistic_pda"

        # Strict validation checks (boolean/unknown/bad strategy)
        for bad_payload in (
            {"unknown_field": 1},
            {"seed": True},
            {"strategy": "invalid_algo"},
            {"gate_alpha": 1.5},
            {"noise_scale": True},
        ):
            code, err = _http_json(f"{base}/api/tracking/run", method="POST", payload=bad_payload)
            assert code == 400
            assert "error" in err
    finally:
        server.shutdown()
        server.server_close()
