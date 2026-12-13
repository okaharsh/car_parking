"""Stage 4 Deterministic 10-Step Demonstration & Fallback Recording Generator.

Executes the canonical deterministic SANJAYA workflow on genuine backend state:
1. Catalogue & SGP4 propagation status
2. Selected conjunction (NORAD 30802 / 33741) & baseline miss distances
3. No-manoeuvre control vs controlled simulated manoeuvre (+5 m/s I on Object B)
4. Stage 2A causal anomaly detection evidence
5. Policy selection rationale across DECISION_IMPACT vs UNCERTAINTY_ONLY
6. Almaty ground station visibility schedule
7. Simulated two-way LiDAR observation execution
8. Joseph-form EKF uncertainty reduction & PSD verification
9. Updated Before vs After 3D conjunction screening
10. Four-policy paired benchmark & Monte Carlo comparison

Outputs genuine JSON walkthrough transcript to docs/evidence/demo_walkthrough_output.json.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.main import SanjayaService
from backend.retasking import POLICIES, RetaskingWorkflowService


OUTPUT_PATH = PROJECT_ROOT / "docs" / "evidence" / "demo_walkthrough_output.json"


def run_walkthrough() -> dict:
    # 1. Orbital catalogue & SGP4 environment
    sanjaya = SanjayaService()
    pos_payload = sanjaya.propagate_current_positions()
    step1_env = {
        "catalogue_count": len(sanjaya.catalogue),
        "propagated_count": pos_payload["metadata"]["successful_count"],
        "screened_conjunctions": len((sanjaya.events_data or {}).get("events", [])),
        "freshness_state": sanjaya.compute_freshness()["freshness_state"],
    }

    svc = RetaskingWorkflowService(catalogue=list(sanjaya.catalogue))

    # 2 & 3a. Clean No-Manoeuvre Control (0 m/s)
    ctrl_state = svc.reset_session(
        seed=72001,
        trial_idx=0,
        manoeuvre_object=None,
        delta_v_m_s=0.0,
        policy="DECISION_IMPACT",
        max_observations=6,
    )
    step3_control = {
        "session_config": ctrl_state["session_config"],
        "anomaly_objects": ctrl_state["causal_anomaly_detector"]["objects"],
        "anomaly_cov_applied": ctrl_state["conjunction"]["before_observations"]["anomaly_cov_applied"],
    }

    # 3b & 4. Controlled Simulated Manoeuvre (+5 m/s In-Track on NORAD 33741, seed=72000, trial_idx=1)
    init_state = svc.reset_session(
        seed=72000,
        trial_idx=1,
        manoeuvre_object="object_b",
        ric_direction="I",
        delta_v_m_s=5.0,
        policy="DECISION_IMPACT",
        max_observations=6,
    )
    step2_conj = init_state["scenario"]
    step4_anomaly = init_state["causal_anomaly_detector"]

    # 5 & 6 & 7 & 8. Execute all 6 observations over Almaty pass while capturing dual-visible rationale
    policy_rationale_at_dual_slot = None
    execution_steps = []
    for _ in range(9):
        if init_state["progress"]["pass_complete"]:
            break
        rec = svc.recommend_next_observation()
        # At Slot 2 (first dual-visible slot 1590s), snapshot both DECISION_IMPACT & UNCERTAINTY_ONLY for comparison
        if rec.get("slot") == 2 and len(rec.get("eligible_targets", [])) == 2:
            svc.select_policy("UNCERTAINTY_ONLY")
            unc_preview = svc.recommend_next_observation()
            svc.select_policy("DECISION_IMPACT")
            di_preview = svc.recommend_next_observation()
            policy_rationale_at_dual_slot = {
                "slot": 2,
                "offset_seconds": rec.get("offset_seconds"),
                "visibility": rec.get("visibility"),
                "decision_impact_choice": di_preview["selected_target"],
                "decision_impact_scores": di_preview["candidate_scores"],
                "uncertainty_only_choice": unc_preview["selected_target"],
                "uncertainty_only_scores": unc_preview["candidate_scores"],
            }
        step_res = svc.execute_next_observation()
        execution_steps.append(step_res)
        st_now = svc.get_state()
        if st_now["progress"]["pass_complete"] or (st_now["progress"]["budget_remaining"] == 0):
            break

    final_state = svc.get_state()
    step9_rescreening = svc.get_conjunction_results()

    # 10. Four-policy comparison (both single paired trial and 8-trial MC)
    cmp_single = svc.get_policy_comparison(n_trials=1, seed=72000)
    cmp_mc8 = svc.get_policy_comparison(n_trials=8, seed=72000)

    payload = {
        "simulation_label": "SIMULATED",
        "collision_probability_valid": False,
        "autonomous_collision_avoidance": False,
        "step1_orbital_environment": step1_env,
        "step2_selected_conjunction_baseline": step2_conj,
        "step3_no_manoeuvre_control": step3_control,
        "step4_causal_anomaly_evidence": step4_anomaly,
        "step5_dual_visible_policy_rationale": policy_rationale_at_dual_slot,
        "steps6_to_8_observation_execution": execution_steps,
        "step9_before_after_screening": step9_rescreening,
        "step10_four_policy_comparison": {
            "single_paired_trial": cmp_single,
            "eight_trial_monte_carlo": cmp_mc8,
        },
        "final_progress": final_state["progress"],
        "policies_catalog": list(POLICIES),
    }
    return payload


def main() -> int:
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = run_walkthrough()
    OUTPUT_PATH.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    b_recon = payload["step2_selected_conjunction_baseline"]["baseline_reconciliation"]
    rescreen = payload["step9_before_after_screening"]
    print(f"Saved Stage 4 walkthrough artifact -> {OUTPUT_PATH}")
    print(
        f"Catalogue: {payload['step1_orbital_environment']['catalogue_count']} objects | "
        f"Screened pairs: {payload['step1_orbital_environment']['screened_conjunctions']}"
    )
    print(
        f"Conjunction 30802<->33741 | SGP4: {b_recon['sgp4_screening_miss_km']:.3f} km ({b_recon['sgp4_risk_band']}) | "
        f"Cowell+J2: {b_recon['cowell_j2_nominal_miss_km']:.3f} km"
    )
    print(
        f"Anomaly B NIS={payload['step4_causal_anomaly_evidence']['objects']['object_b']['max_persistent_nis_pre']} "
        f"trig=+{payload['step4_causal_anomaly_evidence']['objects']['object_b']['trigger_offset_seconds']}s | "
        f"Before->After Est Miss: {rescreen['before_observations']['d_miss_est_km']} -> "
        f"{rescreen['after_observations']['d_miss_est_km']} km "
        f"({rescreen['before_observations']['estimated_risk_band']} -> "
        f"{rescreen['after_observations']['estimated_risk_band']})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
