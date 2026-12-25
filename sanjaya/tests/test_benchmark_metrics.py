"""The pooled table in the validation report must follow from the committed rows (BENCH-01)."""

from __future__ import annotations

import csv
from pathlib import Path

from scripts.paired_evidence import counts, load_paired

ROOT = Path(__file__).resolve().parents[1]
ROWS = ROOT / "docs" / "evidence" / "validation" / "closed_loop_seeds_5000" / "trials.csv"
REPORT = ROOT / "docs" / "CLOSED_LOOP_BENCHMARK_VALIDATION.md"
NAMES = {"None": "NONE", "Random": "RANDOM", "Round robin": "ROUND_ROBIN",
         "Uncertainty only": "UNCERTAINTY_ONLY", "Intelligent EIG": "DECISION_IMPACT"}


def test_pooled_counts_and_wrong_rates_match_the_rows():
    with ROWS.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    text = REPORT.read_text(encoding="utf-8")
    table = text.split("## Closed loop on new seeds, pooled")[1].split("Median miss-sigma")[0]
    cells = {line.split("|")[1].strip(): [c.strip() for c in line.split("|")[2:]]
             for line in table.splitlines() if line.startswith("|")}

    for label, strategy in NAMES.items():
        mine = [(float(r["true_miss_km"]) < 5, float(r["miss_km"]) < 5) for r in rows if r["strategy"] == strategy]
        close = sum(t for t, _ in mine)
        missed = sum(t and not a for t, a in mine)
        false = sum(a and not t for t, a in mine)
        expected = [f"{close - missed}", f"{missed}", f"{false}", f"{100 * (missed + false) / len(mine):.1f}"]

        assert len(mine) == 4000
        got = cells[label][:4]
        got[0] = got[0].split(" ")[0]
        assert got == expected, label


def test_paired_rows_reproduce_the_committed_and_after_fix_counts():
    rows = [r for r in load_paired()
            if r["experiment"] == "closed_loop_seeds_5000" and r["strategy"] == "DECISION_IMPACT"]

    before, after = counts(rows, "before", 5), counts(rows, "after", 5)

    assert (before["scenarios"], before["missed"], before["false_alerts"]) == (4000, 349, 168)
    assert (after["missed"], after["false_alerts"]) == (353, 168)
