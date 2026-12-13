import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

import { RetaskingController } from "../frontend/js/retasking.js";
import {
  RETASKING_PRESETS,
  RISK_CATEGORY_META,
  buildResetPayloadFromInputs,
  buildSelectionExplanation,
  canExecuteObservation,
  extractCategoryProbabilities,
  getBenchmarkControlState,
  normalizeComparisonRows,
  riskBandTone,
} from "../frontend/js/retasking_helpers.js";

test("canExecuteObservation guards duplicates, catalogue-only, budget, and visibility", () => {
  assert.equal(canExecuteObservation(null, false).allowed, false);
  assert.equal(canExecuteObservation({ active_policy: "DECISION_IMPACT" }, true).allowed, false);

  const catOnly = {
    active_policy: "CATALOGUE_ONLY",
    progress: { pass_complete: false, budget_remaining: 6 },
    next_recommendation: { can_observe: false },
  };
  assert.equal(canExecuteObservation(catOnly, false).allowed, false);
  assert.match(canExecuteObservation(catOnly, false).label, /Catalogue Only/i);

  const visMasked = {
    active_policy: "DECISION_IMPACT",
    progress: { pass_complete: false, budget_remaining: 6 },
    next_recommendation: { can_observe: false, visibility_available: false },
  };
  assert.equal(canExecuteObservation(visMasked, false).allowed, false);
  assert.match(canExecuteObservation(visMasked, false).label, /Visibility Unavailable/i);

  const budgetZero = {
    active_policy: "DECISION_IMPACT",
    progress: { pass_complete: false, budget_remaining: 0 },
    next_recommendation: { can_observe: false },
  };
  assert.equal(canExecuteObservation(budgetZero, false).allowed, false);

  const ready = {
    active_policy: "DECISION_IMPACT",
    progress: { pass_complete: false, budget_remaining: 4 },
    next_recommendation: { can_observe: true, selected_target: "object_b", selected_norad_id: 33741 },
  };
  const ok = canExecuteObservation(ready, false);
  assert.equal(ok.allowed, true);
  assert.match(ok.label, /33741/);
});

test("buildSelectionExplanation handles single-target mask and all policies causally", () => {
  const sc = { norad_a: 30802, norad_b: 33741 };

  const singleVis = {
    policy: "DECISION_IMPACT",
    can_observe: true,
    selected_target: "object_a",
    eligible_targets: ["object_a"],
    visibility: { object_a: { elevation_deg: 17.24 } },
    candidate_scores: { object_a: { mi_score_nats: 0.03 } },
  };
  assert.match(buildSelectionExplanation(singleVis, sc), /only target above Almaty 15°/i);

  const decImpact = {
    policy: "DECISION_IMPACT",
    can_observe: true,
    selected_target: "object_b",
    eligible_targets: ["object_a", "object_b"],
    candidate_scores: {
      object_a: { mi_score_nats: 0.0001, delta_var_miss_km2: 0.006 },
      object_b: { mi_score_nats: 0.0312, delta_var_miss_km2: 4.5 },
    },
  };
  const expDi = buildSelectionExplanation(decImpact, sc);
  assert.match(expDi, /DECISION_IMPACT/);
  assert.match(expDi, /0\.03120/);
  assert.doesNotMatch(expDi, /delta_v_m_s|truth/i);

  const uncOnly = {
    policy: "UNCERTAINTY_ONLY",
    can_observe: true,
    selected_target: "object_b",
    eligible_targets: ["object_a", "object_b"],
    candidate_scores: {
      object_a: { local_pos_trace_km2: 1.5 },
      object_b: { local_pos_trace_km2: 12.4 },
    },
  };
  assert.match(buildSelectionExplanation(uncOnly, sc), /12\.400 km²/);
});

test("buildResetPayloadFromInputs and normalizeComparisonRows match Stage 3A contract", () => {
  const cleanPayload = buildResetPayloadFromInputs({
    manoeuvreObject: "none",
    ricDirection: "I",
    deltaV: "5",
    seed: "72001",
    trialIdx: "0",
    maxObservations: "4",
    policy: "ROUND_ROBIN",
  });
  assert.equal(cleanPayload.manoeuvre_object, null);
  assert.equal(cleanPayload.delta_v_m_s, 0);
  assert.equal(cleanPayload.policy, "ROUND_ROBIN");

  assert.equal(RETASKING_PRESETS.manoeuvre_b.trial_idx, 1);
  assert.equal(RISK_CATEGORY_META.length, 4);
  assert.equal(riskBandTone("PROTOTYPE_HIGH_ALERT"), "high");

  const singleTrialComp = {
    mode: "SINGLE_PAIRED_TRIAL",
    policies: {
      CATALOGUE_ONLY: {
        estimated_risk_band: "PROTOTYPE_MEDIUM_ALERT",
        classification_correct: false,
        baseline_band_flipped_in_truth: true,
        decision_flip_resolved: false,
        miss_distance_abs_error_km: 19.8,
        sigma_miss_tca_km: 8.5,
        tca_category_entropy_nats: 0.9,
        total_observations: 0,
        obs_counts: { object_a: 0, object_b: 0 },
      },
      DECISION_IMPACT: {
        estimated_risk_band: "PROTOTYPE_LOW_ALERT",
        classification_correct: true,
        baseline_band_flipped_in_truth: true,
        decision_flip_resolved: true,
        miss_distance_abs_error_km: 0.6,
        sigma_miss_tca_km: 1.3,
        tca_category_entropy_nats: 0.35,
        total_observations: 6,
        obs_counts: { object_a: 3, object_b: 3 },
      },
    },
  };
  const rows = normalizeComparisonRows(singleTrialComp);
  assert.equal(rows.length, 2);
  assert.match(rows[0].classificationText, /FLIP MISSED/);
  assert.match(rows[1].classificationText, /FLIP RESOLVED/);
});

test("index.html includes required Stage 3B panels and honest disclaimers", () => {
  const html = fs.readFileSync(path.resolve("frontend/index.html"), "utf8");
  for (const id of [
    "#retasking-rail",
    "#retasking-workspace",
    "#rt-mission-status",
    "#rt-conjunction-panel",
    "#rt-anomaly-panel",
    "#rt-station-panel",
    "#rt-retasking-panel",
    "#rt-lidar-panel",
    "#rt-uncertainty-panel",
    "#rt-decision-panel",
    "#rt-comparison-panel",
  ]) {
    assert.ok(html.includes(`id="${id.slice(1)}"`), `Missing required element ${id}`);
  }
  assert.match(html, /SIMULATED/);
  assert.match(html, /Not valid collision probability/i);
  assert.match(html, /no autonomous collision avoidance/i);
});

test("extractCategoryProbabilities maps canonical Stage 3A PROTOTYPE_* band keys consistently", () => {
  const snap = {
    category_probabilities: {
      PROTOTYPE_HIGH_ALERT: 0.000521,
      PROTOTYPE_MEDIUM_ALERT: 0.056314,
      PROTOTYPE_LOW_ALERT: 0.876998,
      PROTOTYPE_MONITOR: 0.066167,
    },
  };
  const { entries, total } = extractCategoryProbabilities(snap);
  assert.equal(entries.length, 4);
  assert.equal(entries[0].pct, "0.1");
  assert.equal(entries[1].pct, "5.6");
  assert.equal(entries[2].pct, "87.7");
  assert.equal(entries[3].pct, "6.6");
  assert.ok(Math.abs(total - 1.0) < 1e-6);

  const zeroEmpty = extractCategoryProbabilities(null);
  assert.equal(zeroEmpty.total, 0);
  assert.equal(zeroEmpty.entries.length, 4);
});

function createRetaskingTestDom() {
  const elements = new Map();
  const makeEl = () => {
    const classes = new Set();
    let scrolled = 0;
    return {
      hidden: false,
      disabled: false,
      textContent: "",
      innerHTML: "",
      className: "",
      title: "",
      value: "",
      classList: {
        add: (c) => classes.add(c),
        remove: (c) => classes.delete(c),
        toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)),
        contains: (c) => classes.has(c),
      },
      scrollIntoView: () => { scrolled += 1; },
      get scrolledCount() { return scrolled; },
      addEventListener: () => {},
    };
  };
  const get = (sel) => {
    if (!elements.has(sel)) elements.set(sel, makeEl());
    return elements.get(sel);
  };
  const prevDoc = globalThis.document;
  globalThis.document = {
    querySelector: get,
    querySelectorAll: () => [],
  };
  return {
    get,
    restore: () => {
      globalThis.document = prevDoc;
    },
  };
}

function makePolicyMetrics(acc, count, totalObs = 6) {
  return {
    estimated_risk_band: "PROTOTYPE_LOW_ALERT",
    classification_correct: acc >= 0.75,
    classification_accuracy: acc,
    classification_accuracy_count: count,
    n_trials: 8,
    baseline_band_flipped_in_truth: true,
    decision_flip_resolved: true,
    miss_distance_abs_error_km: 0.25,
    mean_miss_abs_error_km: 0.25,
    sigma_miss_tca_km: 0.9,
    mean_sigma_miss_tca_km: 0.9,
    tca_category_entropy_nats: 0.12,
    mean_tca_entropy_nats: 0.12,
    total_observations: totalObs,
    mean_total_observations: totalObs,
    obs_counts: { object_a: 3, object_b: 3 },
    mean_obs_object_a: 3,
    mean_obs_object_b: 3,
  };
}

test("RetaskingController handles 1-trial, 8-trial MC, duplicate clicks, errors, and state restoration", async () => {
  const { get, restore } = createRetaskingTestDom();
  const prevFetch = globalThis.fetch;
  try {
    const controller = new RetaskingController(null);
    controller.state = {
      active_policy: "DECISION_IMPACT",
      progress: { slot: 1, total_slots: 9, pass_complete: false, budget_remaining: 5, max_observations: 6, total_observations_executed: 1 },
      next_recommendation: { can_observe: true, selected_target: "object_a", selected_norad_id: 30802 },
    };

    const singlePayload = {
      mode: "SINGLE_PAIRED_TRIAL",
      scenario_config: { trial_idx: 1, experiment_seed: 72000 },
      policies: {
        CATALOGUE_ONLY: makePolicyMetrics(0, 0, 0),
        ROUND_ROBIN: makePolicyMetrics(1, 1, 6),
        UNCERTAINTY_ONLY: makePolicyMetrics(1, 1, 6),
        DECISION_IMPACT: makePolicyMetrics(1, 1, 6),
      },
    };
    const mcPayload = {
      mode: "PAIRED_MONTE_CARLO",
      scenario_config: { n_trials: 8, experiment_seed: 72000 },
      policies: {
        CATALOGUE_ONLY: makePolicyMetrics(0, 0, 0),
        ROUND_ROBIN: makePolicyMetrics(1, 8, 6),
        UNCERTAINTY_ONLY: makePolicyMetrics(1, 8, 6),
        DECISION_IMPACT: makePolicyMetrics(1, 8, 6),
      },
    };

    let fetchCalls = [];
    let releasePending = null;

    globalThis.fetch = async (url, opts) => {
      fetchCalls.push({ url, body: opts?.body ? JSON.parse(opts.body) : null });
      if (fetchCalls.length === 1) {
        return { ok: true, status: 200, text: async () => JSON.stringify(singlePayload) };
      }
      if (fetchCalls.length === 2) {
        return new Promise((resolve) => {
          releasePending = () => resolve({ ok: true, status: 200, text: async () => JSON.stringify(mcPayload) });
        });
      }
      if (fetchCalls.length === 3) {
        return { ok: false, status: 500, text: async () => JSON.stringify({ error: "Simulated compare failure" }) };
      }
      return { ok: true, status: 200, text: async () => "{not-valid-json" };
    };

    await controller.loadComparison(1);
    assert.equal(get("#rt-compare-mode-badge").textContent, "SINGLE PAIRED TRIAL");
    assert.match(get("#rt-compare-body").innerHTML, /DECISION_IMPACT/);
    assert.equal(get("#rt-comparison-panel").scrolledCount, 1);

    const mcPromise = controller.loadComparison(8);
    assert.equal(get("#rt-compare-mc-btn").disabled, true);
    assert.equal(get("#rt-compare-mc-btn").textContent, "Running 8-Trial MC…");
    assert.equal(get("#rt-compare-mode-badge").textContent, "RUNNING 8-TRIAL MC…");
    assert.notEqual(get("#rt-observe-btn").textContent, "Executing…");

    // Duplicate click while MC is in flight must not fire another network request.
    await controller.loadComparison(8);
    assert.equal(fetchCalls.length, 2);

    releasePending();
    await mcPromise;

    assert.equal(get("#rt-compare-mc-btn").disabled, false);
    assert.equal(get("#rt-compare-mc-btn").textContent, "Compare 8-Trial MC");
    assert.equal(get("#rt-compare-mode-badge").textContent, "MONTE CARLO · 8 TRIALS");
    assert.match(get("#rt-compare-body").innerHTML, /100\.0% \(8\/8\)/);
    assert.equal(get("#rt-comparison-panel").scrolledCount, 2);

    // Backend HTTP 500 error must surface visibly, preserve previous MC results, and reset loading state.
    const savedRows = get("#rt-compare-body").innerHTML;
    await controller.loadComparison(1);
    assert.equal(get("#rt-compare-trial-btn").disabled, false);
    assert.equal(get("#rt-compare-trial-btn").textContent, "Compare Policies (1 Trial)");
    assert.match(get("#rt-error-banner").textContent, /Simulated compare failure/);
    assert.match(get("#rt-compare-error").textContent, /Simulated compare failure/);
    assert.equal(get("#rt-compare-body").innerHTML, savedRows);

    // Invalid JSON on HTTP 200 must raise a visible error instead of clearing comparison silently.
    await controller.loadComparison(8);
    assert.match(get("#rt-compare-error").textContent, /invalid JSON response/i);
    assert.equal(get("#rt-compare-body").innerHTML, savedRows);

    const benchBusy = getBenchmarkControlState({ inFlight: true, compareLoadingTrials: 8, comparison: mcPayload });
    assert.equal(benchBusy.disabled, true);
    assert.equal(benchBusy.mcLabel, "Running 8-Trial MC…");
  } finally {
    globalThis.fetch = prevFetch;
    restore();
  }
});
