"""Build tables and a figure from the saved closed-loop results.

    python scripts/closed_loop_report.py
"""

from __future__ import annotations

import csv
import json
import math
from pathlib import Path

import numpy as np

OUT = Path(__file__).resolve().parents[1] / "docs" / "evidence" / "closed_loop"
FOUR = {"NONE": "A none", "RANDOM": "B random", "ROUND_ROBIN": "C round robin", "DECISION_IMPACT": "D intelligent (EIG)"}
ALL = {**FOUR, "UNCERTAINTY_ONLY": "C2 uncertainty only", "DECISION_IMPACT_PLANE": "D' encounter plane"}
COLOURS = ("#257de0", "#f47230", "#00b894", "#f2a600")


def wilson(k: int, n: int) -> str:
    if not n:
        return "-"
    p, z = k / n, 1.96
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return f"{100 * p:.1f} ({100 * max(0, centre - half):.0f}-{100 * min(1, centre + half):.0f})"


def paired_by_kind(rows: list[dict], other: str, missed: bool, condition: str | None) -> tuple:
    """D minus ``other``: missed-alert or false-alert rate, clustered bootstrap."""
    trials: dict[tuple, dict] = {}
    for r in rows:
        trials.setdefault((r["geometry"], r["seed"], r["condition"]), {})[r["strategy"]] = r
    clusters: dict[tuple, list[int]] = {}
    for (geometry, seed, name), pair in trials.items():
        truth = float(pair["DECISION_IMPACT"]["true_miss_km"]) < 5.0
        if truth != missed or (condition and name != condition):
            continue
        wrong = {s: int((float(pair[s]["miss_km"]) < 5.0) != truth) for s in ("DECISION_IMPACT", other)}
        clusters.setdefault((geometry, seed), []).append(wrong["DECISION_IMPACT"] - wrong[other])
    totals = np.array([sum(v) for v in clusters.values()], float)
    sizes = np.array([len(v) for v in clusters.values()], float)
    picks = np.random.default_rng(0).integers(len(totals), size=(4000, len(totals)))
    means = totals[picks].sum(1) / sizes[picks].sum(1)
    return 100 * totals.sum() / sizes.sum(), 100 * np.percentile(means, 2.5), 100 * np.percentile(means, 97.5)


def table(header: list[str], body: list[list[str]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    return "\n".join(lines + ["| " + " | ".join(row) + " |" for row in body])


def figure(summary: dict) -> str:
    names = list(summary["meta"]["conditions"]) + ["pooled"]
    left, width, top, step = 190, 520, 56, 30
    height = top + step * len(names) + 44
    x = lambda v: left + width * v / 40.0
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="740" height="{height}" viewBox="0 0 740 {height}" '
        'font-family="system-ui, sans-serif" font-size="12" fill="#191919">',
        f'<rect width="740" height="{height}" fill="#ffffff"/>',
        '<text x="12" y="20" font-size="14" font-weight="600">Wrong screening decisions at 5 km, % of SIMULATED scenarios (lower is better)</text>',
    ]
    for i, (key, label) in enumerate(FOUR.items()):
        parts.append(f'<circle cx="{18 + 150 * i}" cy="38" r="5" fill="{COLOURS[i]}"/>'
                     f'<text x="{28 + 150 * i}" y="42">{label}</text>')
    for tick in range(0, 41, 10):
        parts.append(f'<line x1="{x(tick)}" y1="{top}" x2="{x(tick)}" y2="{top + step * len(names)}" stroke="#e6e6e6"/>'
                     f'<text x="{x(tick)}" y="{top + step * len(names) + 18}" text-anchor="middle" fill="#666666">{tick}%</text>')
    for row, name in enumerate(names):
        y = top + step * row + step / 2
        parts.append(f'<text x="12" y="{y + 4}">{name.replace("_", " ")}</text>')
        for i, key in enumerate(FOUR):
            value = 100 * summary[name]["strategies"][key]["at_5_km"]["error_rate"]
            # Small vertical offsets keep coincident points visible.
            parts.append(f'<circle cx="{x(value):.1f}" cy="{y + (i - 1.5) * 5:.1f}" r="4.5" fill="{COLOURS[i]}" '
                         f'stroke="#ffffff" stroke-width="1"><title>{name}, {FOUR[key]}: {value:.1f}%</title></circle>')
    return "\n".join(parts + ["</svg>"]) + "\n"


def main() -> None:
    summary = json.loads((OUT / "summary.json").read_text(encoding="utf-8"))
    rows = list(csv.DictReader((OUT / "trials.csv").open(encoding="utf-8")))
    conditions = list(summary["meta"]["conditions"]) + ["pooled", "pooled_easy", "pooled_difficult"]
    out: list[str] = ["# Generated tables (SIMULATED results)", ""]

    for name in ("base", "pooled"):
        body = []
        for key, label in ALL.items():
            s = summary[name]["strategies"][key]
            a, b = s["at_5_km"], s["at_1_km"]
            body.append([
                label, wilson(a["missed"], a["close"]), wilson(a["false_alerts"], a["trials"] - a["close"]),
                f'{100 * a["error_rate"]:.1f}', f'{100 * b["error_rate"]:.1f}',
                f'+{a["changed_right"]} / -{a["changed_wrong"]}',
            ])
        out += [f"## Decisions, {name}", "", table(
            ["Strategy", "Missed % (95% CI), 5 km", "False alerts % (95% CI), 5 km", "Error %, 5 km",
             "Error %, 1 km", "Changed right / wrong"], body), ""]
        body = []
        for key, label in ALL.items():
            s = summary[name]["strategies"][key]
            body.append([
                label, f'{s["miss_error_km"]["median"]:.2f} / {s["miss_error_km"]["mean"]:.2f}',
                f'{s["tca_error_s"]["median"]:.3f}', f'{s["position_error_km"]["median"]:.2f}',
                f'{s["miss_sigma_km"]["median"]:.2f}', f'{s["information_gain_nats"]["mean"]:.2f}',
                f'{s["observations"]["mean"]:.2f}',
            ])
        out += [f"## Estimation and resources, {name}", "", table(
            ["Strategy", "Miss error km (median / mean)", "TCA error s (median)", "Position error km (median)",
             "Miss sigma km (median)", "Information gain nats", "Observations"], body), ""]

    body = [[n] + [f'{100 * summary[n]["strategies"][k]["at_5_km"]["error_rate"]:.1f}' for k in FOUR] for n in conditions]
    out += ["## Decision error % at 5 km by condition", "", table(["Condition"] + list(FOUR.values()), body), ""]

    body = []
    for name in conditions:
        cells = [name]
        for other in ("NONE", "RANDOM", "ROUND_ROBIN", "UNCERTAINTY_ONLY"):
            p = next(p for p in summary[name]["paired"]
                     if p["first"] == "DECISION_IMPACT" and p["second"] == other and p["threshold_km"] == 5.0)
            cells.append(f'{100 * p["difference"]:+.1f} [{100 * p["ci95"][0]:+.1f}, {100 * p["ci95"][1]:+.1f}]')
        body.append(cells)
    out += ["## D minus baseline, decision error, percentage points (95% CI)", "",
            "Negative favours D.", "", table(["Condition", "vs A", "vs B", "vs C", "vs C2"], body), ""]

    body = []
    for condition in (None, "base", "budget_1"):
        for other in ("NONE", "RANDOM", "ROUND_ROBIN", "UNCERTAINTY_ONLY"):
            cells = [condition or "pooled", ALL[other]]
            for missed in (True, False):
                d, low, high = paired_by_kind(rows, other, missed, condition)
                cells.append(f"{d:+.1f} [{low:+.1f}, {high:+.1f}]")
            body.append(cells)
    out += ["## D minus baseline, by kind of error, percentage points (post hoc)", "",
            table(["Condition", "Baseline", "Missed alerts", "False alerts"], body), ""]

    body = [[g] + [f'{100 * v[k]["at_5_km"]["error_rate"]:.1f}' for k in FOUR] for g, v in summary["by_geometry"].items()]
    speeds = {g["name"]: g["relative_speed_km_s"] for g in summary["meta"]["geometries"]}
    body = [[row[0], f'{speeds[row[0]]:.1f}'] + row[1:] for row in body]
    out += ["## Decision error % at 5 km by geometry", "",
            table(["Pair (NORAD)", "Relative speed km/s"] + list(FOUR.values()), body), ""]

    (OUT / "tables.md").write_text("\n".join(out), encoding="utf-8")
    (OUT / "decision_error.svg").write_text(figure(summary), encoding="utf-8")
    print(f"wrote {OUT / 'tables.md'} and decision_error.svg")


if __name__ == "__main__":
    main()
