"""Run the closed-loop conjunction decision benchmark and save every trial.

    python scripts/closed_loop_experiment.py --seeds 25 --workers 8

Deterministic: the same arguments give the same rows. Results are SIMULATED.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from itertools import product
from pathlib import Path

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.retasking import closed_loop as cl  # noqa: E402


def _job(args: tuple[int, int, str]) -> list[dict]:
    return cl.run_trial(*args)


def report(rows: list[dict]) -> dict:
    others = ("NONE", "RANDOM", "ROUND_ROBIN", "UNCERTAINTY_ONLY")
    groups = {name: [r for r in rows if r["condition"] == name] for name in cl.CONDITIONS}
    groups["pooled"] = rows
    out = {}
    for name, members in groups.items():
        if not members:
            continue
        out[name] = {
            "strategies": cl.summarise(members),
            "paired": [
                cl.paired_error_difference(members, first, other, threshold)
                for first in ("DECISION_IMPACT", "DECISION_IMPACT_PLANE")
                for other in others
                for threshold in cl.THRESHOLDS_KM
            ],
        }
    # Difficult scenarios: true miss within 2 km of the alert threshold.
    hard = [r for r in rows if abs(r["true_miss_km"] - 5.0) < 2.0]
    easy = [r for r in rows if abs(r["true_miss_km"] - 5.0) >= 2.0]
    for name, members in (("pooled_difficult", hard), ("pooled_easy", easy)):
        if members:
            out[name] = {
                "strategies": cl.summarise(members),
                "paired": [cl.paired_error_difference(members, "DECISION_IMPACT", o, 5.0) for o in others],
            }
    out["by_geometry"] = {
        g: cl.summarise([r for r in rows if r["geometry"] == g]) for g in dict.fromkeys(r["geometry"] for r in rows)
    }
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=int, default=25)
    parser.add_argument("--first-seed", type=int, default=1000)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--out", type=Path, default=ROOT / "docs" / "evidence" / "closed_loop")
    args = parser.parse_args()

    geometries = cl.select_geometries()
    seeds = range(args.first_seed, args.first_seed + args.seeds)
    jobs = list(product(range(len(geometries)), seeds, cl.CONDITIONS))
    started, rows = time.perf_counter(), []
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for count, result in enumerate(pool.map(_job, jobs, chunksize=4), 1):
            rows.extend(result)
            if count % 100 == 0:
                print(f"{count}/{len(jobs)} trials, {time.perf_counter() - started:.0f} s", flush=True)

    args.out.mkdir(parents=True, exist_ok=True)
    meta = {
        "seeds": [seeds.start, seeds.stop - 1], "trials": len(jobs), "rows": len(rows),
        "geometries": [{"name": g["name"], "relative_speed_km_s": round(g["relative_speed_km_s"], 3),
                        "tca_utc": g["tca"].isoformat()} for g in geometries],
        "conditions": cl.CONDITIONS, "data_provenance": "PUBLIC elements, PREDICTED geometry, SIMULATED truth and sensors",
        "collision_probability_valid": False,
    }
    (args.out / "summary.json").write_text(json.dumps({"meta": meta, **report(rows)}, indent=1), encoding="utf-8")
    columns = list(rows[0])
    lines = [",".join(columns)] + [",".join(str(r[c]) for c in columns) for r in rows]
    (args.out / "trials.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"done: {len(rows)} rows in {time.perf_counter() - started:.0f} s -> {args.out}")


if __name__ == "__main__":
    main()
