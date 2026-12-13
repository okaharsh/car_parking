"""Computes the numbers the handbook quotes that were not already stored. Reads data/, writes only
docs/handbook/evidence/handbook_evidence.json. Run from the project root."""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from backend.retasking.anomaly import (  # noqa: E402
    DEFAULT_WINDOW_CALIBRATED_NIS_THRESHOLD,
    detect_residual_anomaly,
    run_calibrated_sensitivity_sweep,
    simulate_truth_with_impulse,
    _sample_gaussian_from_cov,
)
from backend.retasking.policy import (  # noqa: E402
    DEFAULT_PRE_RETASK_WINDOW_THRESHOLD,
    _prepare_retasking_context,
    _stream_rng,
    calibrate_pre_retask_nis_threshold,
    validate_pre_retask_nis_threshold,
)
from backend.retasking.scenario import run_no_anomaly_control  # noqa: E402
from backend.retasking.uncertainty import (  # noqa: E402
    SimulatedCovarianceModel,
    UncertaintyPropagator,
    run_covariance_sensitivity_analysis,
    transform_cov_teme_to_ric,
)

started = time.perf_counter()
out: dict = {"label": "SIMULATED", "generated_by": "docs/handbook/tools/handbook_evidence.py"}
context = _prepare_retasking_context()
scenario = context["scenario"]

# 1. Detector time series for the default demo session (seed 72000, trial 1, +5 m/s in-track on object B).
series = {}
for index, key in enumerate(("object_a", "object_b")):
    obj = context["objects"][key]
    dx0 = _sample_gaussian_from_cov(_stream_rng(72000, 1, index, 1), obj["p0_teme"])
    truth = simulate_truth_with_impulse(
        obj["x0"] + dx0, context["full_offsets"], injection_offset_seconds=300.0,
        ric_direction="I", delta_v_km_s=0.005 if key == "object_b" else 0.0,
    )["states_true"][: len(context["pre_offsets"])]
    noise = _stream_rng(72000, 1, index, 2).normal(0.0, context["meas_sigma_km"], size=(len(context["pre_offsets"]), 3))
    det = detect_residual_anomaly(
        context["pre_timestamps"], context["pre_offsets"], obj["states_nom_pre"], obj["covs_pre"],
        truth[:, :3] + noise, context["r_meas_pre"], nis_threshold=DEFAULT_PRE_RETASK_WINDOW_THRESHOLD,
    )
    series[key] = {
        "norad_id": obj["norad_id"],
        "offsets": [p["offset_seconds"] for p in det["time_series"]],
        "nis": [round(p["nis"], 4) for p in det["time_series"]],
        "max_persistent_nis": round(det["max_persistent_nis"], 4),
        "detection_offset_seconds": det["detection_offset_seconds"],
    }
out["demo_detector_series"] = series

# 2. Detection rate against velocity-change size (30-minute window, 100 trials per cell).
sweeps = {}
for key in ("object_a", "object_b"):
    rows = run_calibrated_sensitivity_sweep(
        scenario=scenario, target_object=key, n_trials=100, base_seed=30000,
        nis_threshold=DEFAULT_WINDOW_CALIBRATED_NIS_THRESHOLD,
    )
    sweeps[key] = [
        {k: r[k] for k in ("ric_direction", "delta_v_m_s", "detection_count", "post_injection_detection_count",
                           "post_injection_detection_wilson_95ci", "latency_stats", "mean_final_truth_dev_km")}
        for r in rows
    ]
out["sensitivity_sweep"] = {"threshold": DEFAULT_WINDOW_CALIBRATED_NIS_THRESHOLD, "n_trials": 100, "base_seed": 30000,
                            "injection_offset_seconds": 300.0, "window_seconds": 1800.0, "rows": sweeps}

# 3. False-alarm calibration and independent check of the 25-minute threshold used by the demo.
out["calibration"] = calibrate_pre_retask_nis_threshold(scenario=scenario, n_trials=1000, base_seed=50000)
out["validation"] = validate_pre_retask_nis_threshold(
    DEFAULT_PRE_RETASK_WINDOW_THRESHOLD, scenario=scenario, n_trials=1000, base_seed=60000
)

# 4. Uncertainty growth along the 30-minute arc (filter settings: no process noise).
propagator = UncertaintyPropagator(SimulatedCovarianceModel("baseline"))
growth = {}
for key in ("object_a", "object_b"):
    obj = context["objects"][key]
    points = []
    for minutes in (0, 5, 10, 15, 20, 25, 30):
        res = propagator.propagate(obj["x0"], obj["p0_teme"], minutes * 60.0, include_process_noise=False)
        ric = transform_cov_teme_to_ric(res["covariance_teme"], res["state_teme"][:3], res["state_teme"][3:])
        points.append({"minutes": minutes, "sigma_ric_km": [round(float(ric[i, i]) ** 0.5, 4) for i in range(3)]})
    growth[key] = {"norad_id": obj["norad_id"], "element_age_hours": round(obj["age_hours"], 3), "points": points}
out["covariance_growth"] = growth

# 5. Model difference and covariance-profile sensitivity for the demo pair.
tca = datetime.fromisoformat(scenario["event"]["tca_utc"].replace("Z", "+00:00"))
out["sgp4_vs_cowell"] = run_no_anomaly_control(scenario["record_a"], scenario["record_b"], tca)
out["covariance_profiles"] = run_covariance_sensitivity_analysis(scenario)
out["baseline"] = context["baseline_reconciliation"]
out["relative_speed_km_s"] = scenario["event"]["relative_velocity_km_s"]

target = ROOT / "docs" / "handbook" / "evidence" / "handbook_evidence.json"
target.parent.mkdir(parents=True, exist_ok=True)
target.write_text(json.dumps(out, indent=1, default=float) + "\n", encoding="utf-8")

for key, value in series.items():
    print(key, value["norad_id"], value["max_persistent_nis"], value["detection_offset_seconds"], "max", max(value["nis"]))
for key, rows in sweeps.items():
    print(key, " ".join(f"{r['ric_direction']}{r['delta_v_m_s']:g}:{r['post_injection_detection_count']}/{r['detection_count']}" for r in rows))
for name in ("calibration", "validation"):
    c = out[name]
    print(name, c["threshold"], c["persistent_false_alarm_count"], c["persistent_false_alarm_wilson_95ci"], c["mean_within_trial_lag1_nis_autocorr"])
for key, g in growth.items():
    print(key, g["element_age_hours"], [(p["minutes"], p["sigma_ric_km"]) for p in g["points"]])
for name, p in out["covariance_profiles"]["profiles"].items():
    print(name, p["object_a_rss_tca_km"], p["object_b_rss_tca_km"], p["combined_miss_axis_sigma_km"])
s = out["sgp4_vs_cowell"]
print("mismatch", s["miss_distance_model_mismatch_km"], s["object_a_mismatch"]["position_drift_km"], s["object_b_mismatch"]["position_drift_km"])
print("speed", out["relative_speed_km_s"], "seconds", round(time.perf_counter() - started, 1))
