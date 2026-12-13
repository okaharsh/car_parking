"""Larger paired-trial check of the four observation policies (all data SIMULATED).

Usage: python scripts/policy_robustness.py CASE [CASE ...]
Each case is merged into docs/evidence/policy_robustness.json.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from backend.retasking import policy as P  # noqa: E402
from backend.retasking.service import RetaskingWorkflowService  # noqa: E402

OUTPUT = PROJECT_ROOT / "docs" / "evidence" / "policy_robustness.json"

# name: (trials, seed, in-track delta-v on object B in m/s, observation budget)
CASES = {
    "impulse5_seed72000": (200, 72000, 5.0, 6),
    "impulse5_seed91000": (200, 91000, 5.0, 6),
    "no_impulse_seed70000": (200, 70000, 0.0, 6),
    "impulse5_budget4_seed74000": (100, 74000, 5.0, 4),
}


def run_case(context, n_trials: int, seed: int, delta_v: float, budget: int) -> dict:
    results = {name: [] for name in P.POLICIES}
    flagged_b = 0
    for index in range(n_trials):
        trial = P.build_paired_retasking_trial(
            context, index, seed, manoeuvre_object="object_b" if delta_v else None, delta_v_m_s=delta_v
        )
        flagged_b += bool(trial["objects"]["object_b"]["anomaly_flagged"])
        for name in P.POLICIES:
            results[name].append(P._evaluate_policy_on_trial(context, trial, name, max_observations=budget))

    errors = {name: np.array([r["miss_distance_abs_error_km"] for r in rows]) for name, rows in results.items()}
    summary = {
        "trials": n_trials,
        "seed": seed,
        "delta_v_m_s": delta_v,
        "observation_budget": budget,
        "object_b_flagged": flagged_b,
        "policies": {
            name: {
                "correct": int(sum(r["classification_correct"] for r in rows)),
                "mean_miss_abs_error_km": round(float(errors[name].mean()), 4),
                "median_miss_abs_error_km": round(float(np.median(errors[name])), 4),
            }
            for name, rows in results.items()
        },
        "paired_mean_error_difference_km": {},
    }
    for other in ("ROUND_ROBIN", "UNCERTAINTY_ONLY"):
        difference = errors["DECISION_IMPACT"] - errors[other]
        rng = np.random.default_rng(1)
        means = difference[rng.integers(0, n_trials, (20000, n_trials))].mean(axis=1)
        low, high = np.quantile(means, [0.025, 0.975])
        summary["paired_mean_error_difference_km"][f"DECISION_IMPACT_minus_{other}"] = {
            "mean": round(float(difference.mean()), 4),
            "bootstrap_95ci": [round(float(low), 4), round(float(high), 4)],
        }
    return summary


def main(names: list[str]) -> int:
    unknown = [name for name in names if name not in CASES]
    if unknown or not names:
        print(f"Cases: {', '.join(CASES)}", file=sys.stderr)
        return 2
    context = RetaskingWorkflowService()._context
    report = json.loads(OUTPUT.read_text(encoding="utf-8")) if OUTPUT.exists() else {"simulation_label": "SIMULATED", "cases": {}}
    for name in names:
        report["cases"][name] = run_case(context, *CASES[name])
        print(name, json.dumps(report["cases"][name]), flush=True)
        OUTPUT.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
