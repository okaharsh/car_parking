import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

import { RetaskingController } from "../frontend/js/retasking.js";
import { formatPlannerConstraintBadge } from "../frontend/js/retasking_helpers.js";

function createElementRegistry(selectors) {
  return {
    querySelector(sel) {
      return selectors[sel] || null;
    },
    querySelectorAll() {
      return [];
    },
  };
}

test("formatPlannerConstraintBadge distinguishes valid vs violated schedules", () => {
  const ok = formatPlannerConstraintBadge({ valid: true, violation_count: 0 });
  assert.equal(ok.badgeClass, "ok");
  assert.match(ok.label, /0 CONSTRAINT VIOLATIONS/);

  const bad = formatPlannerConstraintBadge({ valid: false, violation_count: 2 });
  assert.equal(bad.badgeClass, "alert");
  assert.match(bad.label, /2 VIOLATION/);
});

test("index.html contains all Phase 5 sections A-F and SIMULATED caveats", () => {
  const html = fs.readFileSync(path.resolve("frontend/index.html"), "utf8");
  for (const id of [
    "rt-planner-panel",
    "rt-plan-mode",
    "rt-plan-sensors-strip",
    "rt-plan-prio-body",
    "rt-plan-opp-body",
    "rt-plan-sched-body",
    "rt-plan-replan-box",
    "rt-plan-eval-body",
  ]) {
    assert.match(html, new RegExp(`id="${id}"`), `Missing DOM id=${id}`);
  }
  assert.match(html, /high covariance or high EIG does NOT imply confirmed collision probability reduction/i);
});

test("RetaskingController Phase 5 plan, replan, and evaluation render boards A-F cleanly", async () => {
  const els = {
    "#rt-plan-mode": { value: "CONJUNCTION_AWARE_EIG" },
    "#rt-plan-estimator": { value: "ekf" },
    "#rt-plan-budget": { value: "6" },
    "#rt-plan-run-btn": { disabled: false, textContent: "Generate Optimal Schedule" },
    "#rt-plan-replan-btn": { disabled: false },
    "#rt-plan-eval-btn": { disabled: false, textContent: "Run 5-Policy Closed-Loop Eval" },
    "#rt-plan-error": { hidden: true, textContent: "" },
    "#rt-plan-badge": { className: "", textContent: "" },
    "#rt-plan-sensors-strip": { innerHTML: "" },
    "#rt-plan-prio-body": { innerHTML: "" },
    "#rt-plan-opp-body": { innerHTML: "" },
    "#rt-plan-sched-body": { innerHTML: "" },
    "#rt-plan-replan-box": { innerHTML: "" },
    "#rt-plan-eval-body": { innerHTML: "" },
  };
  const origDoc = globalThis.document;
  const origFetch = globalThis.fetch;
  globalThis.document = createElementRegistry(els);

  try {
    globalThis.fetch = async (url, opts) => {
      if (url === "/api/retasking/plan" || url === "/api/retasking/replan") {
        return {
          ok: true,
          status: 200,
          text: async () => JSON.stringify({
            mode: "CONJUNCTION_AWARE_EIG",
            completed_count: url.endsWith("replan") ? 1 : 0,
            total_expected_eig_nats: 18.4,
            constraint_validation: { valid: true, violation_count: 0 },
            sensors_status: [
              { sensor_type: "radar", station: "Almaty", assigned_observations: 2, max_observations: 5, remaining_capacity: 3, available: true },
            ],
            priorities: [
              { track_id: "TRK-33741", lifecycle_state: "CONFIRMED", pos_rss_sigma_km: 1.2, predicted_sigma_growth_km: 0.4, time_to_tca_seconds: 1200, anomaly_classification: "ORBITAL_ANOMALY_CANDIDATE", priority_score: 0.84, explanation: "Diagnostic escalation" },
            ],
            opportunities: [
              { track_id: "TRK-33741", sensor_type: "radar", start_utc: "2026-12-07T17:27:00Z", eig_logdet_nats: 7.58, conjunction_miss_var_reduction_km2: 0.91, feasible: true, rejection_reasons: [] },
            ],
            schedule: [
              { status: "COMPLETED", locked: true, track_id: "TRK-33741", sensor_id: "RADAR_ALMATY_SIM", resource_cost: 0.22, start_utc: "2026-12-07T17:27:00Z", obs_duration_seconds: 30, eig_logdet_nats: 7.58, slew_required_seconds: 0 },
            ],
            replan_delta: url.endsWith("replan") ? { reason: "ANOMALY_ESCALATION", stability_ratio: 0.75, added_count: 1, removed_count: 1, unchanged_count: 4, changed_assignments: [] } : null,
          }),
        };
      }
      if (url === "/api/retasking/evaluate") {
        return {
          ok: true,
          status: 200,
          text: async () => JSON.stringify({
            strategies: {
              CONJUNCTION_AWARE_EIG: {
                mode: "CONJUNCTION_AWARE_EIG",
                pos_rmse_km: { mean: 0.4688, std: 0.1351 },
                trace_reduction_km2: { mean: 10.494 },
                logdet_reduction_nats: { mean: 19.882 },
                conjunction_var_reduction_pct: { mean: 99.6 },
                utilization_rate: { mean: 0.8333 },
                efficiency_nats_per_obs: { mean: 3.976 },
                mean_stability: { mean: 0.5556 },
                total_constraint_violations: 0,
              },
            },
          }),
        };
      }
      throw new Error(`Unexpected URL ${url}`);
    };

    const ctrl = new RetaskingController(null);
    await ctrl.runPhase5Plan();
    assert.match(els["#rt-plan-badge"].textContent, /0 CONSTRAINT VIOLATIONS/);
    assert.match(els["#rt-plan-prio-body"].innerHTML, /TRK-33741/);
    assert.match(els["#rt-plan-opp-body"].innerHTML, /FEASIBLE/);

    await ctrl.runPhase5Replan();
    assert.match(els["#rt-plan-replan-box"].innerHTML, /ANOMALY_ESCALATION/);

    await ctrl.runPhase5Evaluate();
    assert.match(els["#rt-plan-eval-body"].innerHTML, /0\.4688/);

    globalThis.fetch = async () => ({
      ok: false,
      status: 400,
      text: async () => JSON.stringify({ error: "Invalid scheduling mode" }),
    });
    await ctrl.runPhase5Plan();
    assert.equal(els["#rt-plan-error"].hidden, false);
    assert.match(els["#rt-plan-error"].textContent, /Invalid scheduling mode/);
  } finally {
    globalThis.document = origDoc;
    globalThis.fetch = origFetch;
  }
});
