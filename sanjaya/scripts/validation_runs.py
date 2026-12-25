"""Five strategies on the reference-pair scenario, one row per trial and strategy.

    python scripts/validation_runs.py --workers 8

Original seeds reproduce docs/evidence/closest_approach_rerun.json; the new seeds
are independent repeats. All outcomes are SIMULATED. Production code is only
called, never changed.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sys
import time
import zlib
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from backend.retasking import policy as P  # noqa: E402
from backend.retasking.scenario import linear_closest_approach  # noqa: E402
from backend.retasking.service import RetaskingWorkflowService  # noqa: E402

STRATEGIES = ("CATALOGUE_ONLY", "RANDOM", "ROUND_ROBIN", "UNCERTAINTY_ONLY", "DECISION_IMPACT")
# name: (trials, seed, delta_v m/s, observation budget, seed_set)
CASES = {
    "impulse_b6_s72000": (200, 72000, 5.0, 6, "original"),
    "impulse_b6_s91000": (200, 91000, 5.0, 6, "original"),
    "nochange_b6_s70000": (200, 70000, 0.0, 6, "original"),
    "impulse_b4_s74000": (100, 74000, 5.0, 4, "original"),
    "impulse_b6_s81000": (200, 81000, 5.0, 6, "new"),
    "impulse_b6_s82000": (200, 82000, 5.0, 6, "new"),
    "nochange_b6_s83000": (200, 83000, 0.0, 6, "new"),
    "impulse_b4_s84000": (200, 84000, 5.0, 4, "new"),
}
_CONTEXT = None


def context() -> dict:
    global _CONTEXT
    if _CONTEXT is None:
        _CONTEXT = RetaskingWorkflowService()._context
    return _CONTEXT


def run_one(job: tuple[str, int]) -> list[dict]:
    name, index = job
    _, seed, delta_v, budget, seed_set = CASES[name]
    ctx = context()
    trial = P.build_paired_retasking_trial(
        ctx, index, seed, manoeuvre_object="object_b" if delta_v else None, delta_v_m_s=delta_v
    )
    truth = [trial["objects"][k]["true_tca"] for k in ("object_a", "object_b")]
    _, true_offset = linear_closest_approach(*truth)
    rows = []
    for strategy in STRATEGIES:
        chooser = None
        if strategy == "RANDOM":
            def chooser(slot: int, eligible: list[str]) -> str:
                key = [zlib.crc32(str(p).encode()) for p in (name, index, slot, "random")]
                return eligible[int(np.random.default_rng(key).integers(len(eligible)))]
        out = P._evaluate_policy_on_trial(
            ctx, trial, strategy, max_observations=budget, chooser=chooser, return_states=True
        )
        states = [np.array(s) for s in out["states_tca"]]
        _, offset = linear_closest_approach(*states)
        rows.append({
            "case": name, "seed_set": seed_set, "trial": index, "strategy": strategy,
            "true_miss_km": trial["true_miss_km"], "est_miss_km": out["d_miss_est_km"],
            "band_correct": int(out["classification_correct"]),
            "tca_error_s": abs(offset - true_offset),
            "sq_position_error_a_km2": float(np.sum((states[0][:3] - truth[0][:3]) ** 2)),
            "sq_position_error_b_km2": float(np.sum((states[1][:3] - truth[1][:3]) ** 2)),
            "miss_sigma_km": out["sigma_miss_tca_km"], "observations": out["total_observations"],
        })
    return rows


def mcnemar_exact(first_only: int, second_only: int) -> float:
    """Two-sided exact test on the discordant pairs."""
    n = first_only + second_only
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, k) for k in range(min(first_only, second_only) + 1)) / 2.0 ** n
    return min(1.0, 2.0 * tail)


def wilson(k: int, n: int) -> list[float]:
    p, z = k / n, 1.96
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return [round(max(0.0, centre - half), 4), round(min(1.0, centre + half), 4)]


def summarise(rows: list[dict]) -> dict:
    out = {}
    for name in CASES:
        members = [r for r in rows if r["case"] == name]
        if not members:
            continue
        by = {s: sorted((r for r in members if r["strategy"] == s), key=lambda r: r["trial"]) for s in STRATEGIES}
        base = by["CATALOGUE_ONLY"]
        entry = {"trials": len(base), "seed": CASES[name][1], "seed_set": CASES[name][4], "strategies": {}, "paired_vs_eig": {}}
        for s, mine in by.items():
            correct = sum(r["band_correct"] for r in mine)
            data = {
                "band_correct": correct, "band_correct_wilson95": wilson(correct, len(mine)),
                "miss_error_km_mean": float(np.mean([abs(r["est_miss_km"] - r["true_miss_km"]) for r in mine])),
                "tca_error_s_median": float(np.median([r["tca_error_s"] for r in mine])),
                "position_rmse_km": float(np.sqrt(np.mean(
                    [(r["sq_position_error_a_km2"] + r["sq_position_error_b_km2"]) / 2.0 for r in mine]))),
                "miss_sigma_reduction_median": float(np.median(
                    [1.0 - r["miss_sigma_km"] / b["miss_sigma_km"] for r, b in zip(mine, base)])),
                "observations_mean": float(np.mean([r["observations"] for r in mine])),
            }
            for threshold in (5.0, 1.0):
                close = [r for r in mine if r["true_miss_km"] < threshold]
                far = [r for r in mine if r["true_miss_km"] >= threshold]
                data[f"at_{threshold:g}_km"] = {
                    "close": len(close), "detected": sum(r["est_miss_km"] < threshold for r in close),
                    "missed": sum(r["est_miss_km"] >= threshold for r in close),
                    "far": len(far), "false_alerts": sum(r["est_miss_km"] < threshold for r in far),
                }
            entry["strategies"][s] = data
        eig = by["DECISION_IMPACT"]
        for s in STRATEGIES[:-1]:
            a = sum(e["band_correct"] > r["band_correct"] for e, r in zip(eig, by[s]))
            b = sum(e["band_correct"] < r["band_correct"] for e, r in zip(eig, by[s]))
            entry["paired_vs_eig"][s] = {"eig_only_correct": a, "other_only_correct": b, "mcnemar_exact_p": mcnemar_exact(a, b)}
        out[name] = entry
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--out", type=Path, default=ROOT / "docs" / "evidence" / "validation")
    args = parser.parse_args()
    jobs = [(name, i) for name, case in CASES.items() for i in range(case[0])]
    started, rows = time.perf_counter(), []
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for count, result in enumerate(pool.map(run_one, jobs, chunksize=2), 1):
            rows.extend(result)
            if count % 100 == 0:
                print(f"{count}/{len(jobs)}, {time.perf_counter() - started:.0f} s", flush=True)
    args.out.mkdir(parents=True, exist_ok=True)
    runtime = round(time.perf_counter() - started, 1)
    (args.out / "reference_pair_summary.json").write_text(json.dumps(
        {"simulation_label": "SIMULATED", "collision_probability_valid": False,
         "runtime_s": runtime, "workers": args.workers, "cases": summarise(rows)}, indent=1), encoding="utf-8")
    with (args.out / "reference_pair_trials.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(f"done in {runtime} s")


if __name__ == "__main__":
    main()
