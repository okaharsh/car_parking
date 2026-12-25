"""Re-run the stored policy comparisons with the miss distance taken at closest approach.

    python scripts/closest_approach_rerun.py

Writes docs/evidence/closest_approach_rerun.json. The earlier evidence files are
not touched. Every result is SIMULATED.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from policy_robustness import CASES, run_case  # noqa: E402

from backend.retasking.policy import run_retasking_monte_carlo  # noqa: E402
from backend.retasking.service import RetaskingWorkflowService  # noqa: E402

OUTPUT = ROOT / "docs" / "evidence" / "closest_approach_rerun.json"

# The three regimes of EXPERIMENTAL_EVIDENCE.md section 4.
SECTION_4 = {
    "no_manoeuvre_control_20t": {"experiment_seed": 70000, "delta_v_m_s": 0.0, "max_observations": 6},
    "manoeuvre_object_b_5ms_budget6_20t": {
        "experiment_seed": 72000, "manoeuvre_object": "object_b", "delta_v_m_s": 5.0, "max_observations": 6,
    },
    "manoeuvre_object_b_5ms_budget2_slew1_20t": {
        "experiment_seed": 74000, "manoeuvre_object": "object_b", "delta_v_m_s": 5.0, "max_observations": 2,
        "slew_switch_cost_slots": 1,
    },
}


def main() -> None:
    context = RetaskingWorkflowService()._context
    report = {
        "simulation_label": "SIMULATED", "collision_probability_valid": False,
        "miss_distance": "closest approach",
        "baseline_reconciliation": context["baseline_reconciliation"],
        "section_4": {}, "larger_cases": {},
    }
    for name, settings in SECTION_4.items():
        out = run_retasking_monte_carlo(n_trials=20, context=context, **settings)
        report["section_4"][name] = out["policies"]
        print(name, flush=True)
    for name, case in CASES.items():
        report["larger_cases"][name] = run_case(context, *case)
        print(name, flush=True)
    OUTPUT.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(f"wrote {OUTPUT}")


if __name__ == "__main__":
    main()
