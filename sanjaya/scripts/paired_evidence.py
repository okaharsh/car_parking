"""Pair benchmark rows before and after the must-do fixes, and recompute every metric from them.

    python scripts/paired_evidence.py slew --code-root <tree> --out rows.csv   # 20-trial slew case
    python scripts/paired_evidence.py build --after <reruns> --slew-before a.csv --slew-after b.csv
    python scripts/paired_evidence.py report                                   # reads only the paired file

"before" is the committed evidence of commit f146d4a's code, which is never rewritten.
All outcomes are SIMULATED; the truth columns are EVALUATION data.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "docs" / "evidence" / "validation" / "must_do_fixes"
PAIRED = OUTPUT / "paired_rows.csv.gz"

CLOSED_LOOP = {
    "closed_loop_seeds_1000": (ROOT / "docs/evidence/closed_loop/trials.csv", "seeds_1000/trials.csv"),
    "closed_loop_seeds_5000": (ROOT / "docs/evidence/validation/closed_loop_seeds_5000/trials.csv", "seeds_5000/trials.csv"),
}
REFERENCE = (ROOT / "docs/evidence/validation/reference_pair_trials.csv", "reference/reference_pair_trials.csv")
REFERENCE_SEEDS = {"s70000": 70000, "s72000": 72000, "s74000": 74000, "s81000": 81000, "s82000": 82000,
                   "s83000": 83000, "s84000": 84000, "s91000": 91000}
FIELDS = [
    "experiment", "case", "scenario_id", "seed", "trial", "strategy", "true_miss_km",
    "before_miss_km", "after_miss_km", "before_observations", "after_observations",
    "true_alert_5km", "before_alert_5km", "after_alert_5km",
    "true_alert_1km", "before_alert_1km", "after_alert_1km",
    "before_band_correct", "after_band_correct",
]
STRATEGIES = ["NONE", "RANDOM", "ROUND_ROBIN", "UNCERTAINTY_ONLY", "DECISION_IMPACT", "DECISION_IMPACT_PLANE"]


def read(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def sha256(path: Path) -> str:
    """Hash with line endings normalised, so a checkout on another system still matches."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def run_slew(code_root: Path, out: Path) -> None:
    sys.path.insert(0, str(code_root))
    from backend.retasking.policy import POLICIES, _evaluate_policy_on_trial, build_paired_retasking_trial
    from backend.retasking.service import RetaskingWorkflowService

    context = RetaskingWorkflowService()._context
    rows = []
    for index in range(20):
        trial = build_paired_retasking_trial(context, index, 74000, manoeuvre_object="object_b", delta_v_m_s=5.0)
        for policy in POLICIES:
            result = _evaluate_policy_on_trial(context, trial, policy, max_observations=2, slew_switch_cost_slots=1)
            rows.append({
                "trial": index, "strategy": policy, "true_miss_km": trial["true_miss_km"],
                "miss_km": result["d_miss_est_km"], "observations": result["total_observations"],
                "band_correct": int(result["classification_correct"]),
            })
    with out.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def paired_row(experiment, case, scenario_id, seed, trial, strategy, before, after, miss_key) -> dict:
    truth = float(before["true_miss_km"])
    if truth != float(after["true_miss_km"]):
        raise ValueError(f"unpaired rows: {experiment} {scenario_id} {strategy}")
    row = {
        "experiment": experiment, "case": case, "scenario_id": scenario_id, "seed": seed, "trial": trial,
        "strategy": strategy, "true_miss_km": truth,
        "before_miss_km": before[miss_key], "after_miss_km": after[miss_key],
        "before_observations": before["observations"], "after_observations": after["observations"],
        "before_band_correct": before.get("band_correct", ""), "after_band_correct": after.get("band_correct", ""),
    }
    for limit in (5, 1):
        row[f"true_alert_{limit}km"] = int(truth < limit)
        row[f"before_alert_{limit}km"] = int(float(before[miss_key]) < limit)
        row[f"after_alert_{limit}km"] = int(float(after[miss_key]) < limit)
    return row


def build(after_dir: Path, slew_before: Path, slew_after: Path) -> None:
    rows: list[dict] = []
    sources = {}
    for experiment, (before_path, after_name) in CLOSED_LOOP.items():
        before, after = read(before_path), read(after_dir / after_name)
        key = lambda r: (r["condition"], r["geometry"], r["seed"], r["strategy"])
        after_by_key = {key(r): r for r in after}
        if len(after_by_key) != len(before):
            raise ValueError(f"{experiment}: row counts differ")
        for r in before:
            rows.append(paired_row(experiment, r["condition"], f"{r['geometry']}/{r['seed']}", r["seed"], "",
                                   r["strategy"], r, after_by_key[key(r)], "miss_km"))
        sources[before_path.relative_to(ROOT).as_posix()] = sha256(before_path)

    before_path, after_name = REFERENCE
    key = lambda r: (r["case"], r["trial"], r["strategy"])
    after_by_key = {key(r): r for r in read(after_dir / after_name)}
    for r in read(before_path):
        seed = REFERENCE_SEEDS[r["case"].rsplit("_", 1)[1]]
        rows.append(paired_row("reference_pair", r["case"], f"{r['case']}/{r['trial']}", seed, r["trial"],
                               r["strategy"], r, after_by_key[key(r)], "est_miss_km"))
    sources[before_path.relative_to(ROOT).as_posix()] = sha256(before_path)

    key = lambda r: (r["trial"], r["strategy"])
    after_by_key = {key(r): r for r in read(slew_after)}
    for r in read(slew_before):
        rows.append(paired_row("reference_pair_slew_20", "budget2_slew1", f"s74000/{r['trial']}", 74000, r["trial"],
                               r["strategy"], r, after_by_key[key(r)], "miss_km"))

    OUTPUT.mkdir(parents=True, exist_ok=True)
    text = io.StringIO()
    writer = csv.DictWriter(text, fieldnames=FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    PAIRED.write_bytes(gzip.compress(text.getvalue().encode("utf-8"), mtime=0))
    (OUTPUT / "sources.json").write_text(json.dumps({"before_sha256_lf": sources, "rows": len(rows)}, indent=1) + "\n",
                                         encoding="utf-8")
    print(f"wrote {len(rows)} paired rows to {PAIRED}")


def load_paired() -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(gzip.decompress(PAIRED.read_bytes()).decode("utf-8"))))


def counts(rows: list[dict[str, str]], stage: str, limit: int) -> dict[str, float]:
    """The metric definitions: every rate names its numerator and denominator."""
    truth = [r[f"true_alert_{limit}km"] == "1" for r in rows]
    alert = [r[f"{stage}_alert_{limit}km"] == "1" for r in rows]
    missed = sum(t and not a for t, a in zip(truth, alert))
    false = sum(a and not t for t, a in zip(truth, alert))
    close, far = sum(truth), len(rows) - sum(truth)
    return {
        "scenarios": len(rows), "close": close, "far": far, "detected": close - missed, "missed": missed,
        "false_alerts": false,
        "missed_rate": missed / close if close else float("nan"),
        "false_alert_rate": false / far if far else float("nan"),
        "wrong_rate": (missed + false) / len(rows),
    }


def report() -> None:
    rows = load_paired()
    for experiment in CLOSED_LOOP:
        mine = [r for r in rows if r["experiment"] == experiment]
        print(f"\n== {experiment}: pooled over all conditions, 5 km alert")
        print("strategy                detected missed false  wrong (before -> after)")
        for strategy in STRATEGIES:
            sel = [r for r in mine if r["strategy"] == strategy]
            b, a = counts(sel, "before", 5), counts(sel, "after", 5)
            print(f"{strategy:22}  {b['detected']}->{a['detected']}  {b['missed']}->{a['missed']}  "
                  f"{b['false_alerts']}->{a['false_alerts']}  ({b['missed']}+{b['false_alerts']})/{b['scenarios']}="
                  f"{100 * b['wrong_rate']:.3f}% -> {100 * a['wrong_rate']:.3f}%")
    print("\n== changes")
    for experiment in sorted({r["experiment"] for r in rows}):
        mine = [r for r in rows if r["experiment"] == experiment]
        changed = [r for r in mine if abs(float(r["before_miss_km"]) - float(r["after_miss_km"])) > 1e-6]
        flips = sum(r[f"before_alert_{t}km"] != r[f"after_alert_{t}km"] for r in mine for t in (5, 1))
        bands = sum(r["before_band_correct"] != r["after_band_correct"] for r in mine)
        largest = max(abs(float(r["before_miss_km"]) - float(r["after_miss_km"])) for r in mine)
        print(f"{experiment}: {len(mine)} rows, {len(changed)} with miss changed by over 1 mm, "
              f"{len({(r['case'], r['scenario_id']) for r in changed})} scenarios, {flips} alert flips, "
              f"{bands} band results changed, largest change {largest:.3g} km")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    slew = sub.add_parser("slew")
    slew.add_argument("--code-root", type=Path, default=ROOT)
    slew.add_argument("--out", type=Path, required=True)
    make = sub.add_parser("build")
    make.add_argument("--after", type=Path, required=True)
    make.add_argument("--slew-before", type=Path, required=True)
    make.add_argument("--slew-after", type=Path, required=True)
    sub.add_parser("report")
    args = parser.parse_args()
    if args.command == "slew":
        run_slew(args.code_root.resolve(), args.out)
    elif args.command == "build":
        build(args.after, args.slew_before, args.slew_after)
    else:
        report()


if __name__ == "__main__":
    main()
