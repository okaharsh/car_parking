import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

import { RetaskingController } from "../frontend/js/retasking.js";
import { UKF_SCENARIO_LABELS, normalizeUkfComparisonRows } from "../frontend/js/retasking_helpers.js";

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

test("normalizeUkfComparisonRows extracts ordered EKF and UKF rows safely", () => {
  const rows = normalizeUkfComparisonRows({
    latest_comparison: {
      estimators: {
        ukf: {
          pos_rmse_km: 0.42,
          vel_rmse_km_s: 0.00051,
          mean_nees: 5.8,
          nees_consistency_rate: 1.0,
          mean_normalized_nis: 0.98,
          total_gated: 0,
          total_failed_updates: 0,
          repaired_trials: 0,
          all_psd: true,
          mean_runtime_ms: 48.2,
        },
        ekf: {
          pos_rmse_km: 0.45,
          vel_rmse_km_s: 0.00054,
          mean_nees: 6.1,
          nees_consistency_rate: 1.0,
          mean_normalized_nis: 1.01,
          total_gated: 0,
          total_failed_updates: 0,
          repaired_trials: 0,
          all_psd: true,
          mean_runtime_ms: 14.5,
        },
      },
    },
  });

  assert.equal(rows.length, 2);
  assert.equal(rows[0].estimator, "ekf");
  assert.equal(rows[0].label, "EKF (Joseph)");
  assert.equal(rows[1].estimator, "ukf");
  assert.equal(rows[1].label, "UKF (Scaled UT)");
  assert.equal(rows[1].posRmseKm, 0.42);
  assert.equal(UKF_SCENARIO_LABELS.poor_initial_estimate, "Poor Initial Estimate");
});

test("index.html includes UKF estimator selector and EKF vs UKF comparison panel with caveats", () => {
  const html = fs.readFileSync(path.resolve("frontend/index.html"), "utf8");
  assert.match(html, /id="rt-trk-estimator"/);
  assert.match(html, /value="ukf"/);
  assert.match(html, /id="rt-ukf-panel"/);
  assert.match(html, /id="rt-ukf-scenario"/);
  assert.match(html, /id="rt-ukf-run-btn"/);
  assert.match(html, /id="rt-ukf-visual-bars"/);
  assert.match(html, /id="rt-ukf-cmp-body"/);
  assert.match(html, /explicitly logged rather than silently masked/i);
});

test("RetaskingController.runUkfComparison renders EKF vs UKF metrics, visual bars, and error handling", async () => {
  const els = {
    "#rt-ukf-scenario": { value: "poor_initial_estimate" },
    "#rt-ukf-target": { value: "object_b" },
    "#rt-ukf-trials": { value: "3" },
    "#rt-ukf-alpha": { value: "0.5" },
    "#rt-ukf-beta": { value: "2" },
    "#rt-ukf-kappa": { value: "0" },
    "#rt-ukf-run-btn": { disabled: false, textContent: "Run EKF vs UKF Benchmark" },
    "#rt-ukf-error": { hidden: true, textContent: "" },
    "#rt-ukf-badge": { className: "", textContent: "" },
    "#rt-ukf-regime-strip": { innerHTML: "" },
    "#rt-ukf-visual-bars": { innerHTML: "" },
    "#rt-ukf-cmp-body": { innerHTML: "" },
  };
  const origDoc = globalThis.document;
  const origFetch = globalThis.fetch;
  globalThis.document = createElementRegistry(els);

  try {
    globalThis.fetch = async (url, opts) => {
      assert.equal(url, "/api/ukf/compare");
      const body = JSON.parse(opts.body);
      assert.equal(body.scenario_mode, "poor_initial_estimate");
      assert.equal(body.n_trials, 3);
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({
          scenario_mode: "poor_initial_estimate",
          target_norad_id: 33741,
          n_trials: 3,
          arc_seconds: 1800,
          ukf_config: { alpha: 0.5, beta: 2.0, kappa: 0.0 },
          estimators: {
            ekf: {
              pos_rmse_km: 0.61,
              vel_rmse_km_s: 0.00072,
              mean_nees: 6.4,
              nees_consistency_rate: 1.0,
              mean_normalized_nis: 1.05,
              total_gated: 0,
              total_failed_updates: 0,
              repaired_trials: 0,
              all_psd: true,
              mean_runtime_ms: 15.1,
            },
            ukf: {
              pos_rmse_km: 0.48,
              vel_rmse_km_s: 0.00059,
              mean_nees: 5.9,
              nees_consistency_rate: 1.0,
              mean_normalized_nis: 0.99,
              total_gated: 0,
              total_failed_updates: 0,
              repaired_trials: 0,
              all_psd: true,
              mean_runtime_ms: 52.3,
            },
          },
        }),
      };
    };

    const ctrl = new RetaskingController(null);
    await ctrl.runUkfComparison();

    assert.equal(els["#rt-ukf-error"].hidden, true);
    assert.match(els["#rt-ukf-badge"].textContent, /POOR INITIAL ESTIMATE/i);
    assert.match(els["#rt-ukf-regime-strip"].innerHTML, /NORAD 33741/);
    assert.match(els["#rt-ukf-visual-bars"].innerHTML, /EKF \(Joseph\)/);
    assert.match(els["#rt-ukf-visual-bars"].innerHTML, /UKF \(Scaled UT\)/);
    assert.match(els["#rt-ukf-cmp-body"].innerHTML, /0\.610/);
    assert.match(els["#rt-ukf-cmp-body"].innerHTML, /0\.480/);

    // Verify API error populates banner
    globalThis.fetch = async () => ({
      ok: false,
      status: 400,
      text: async () => JSON.stringify({ error: "Invalid scenario_mode" }),
    });
    await ctrl.runUkfComparison();
    assert.equal(els["#rt-ukf-error"].hidden, false);
    assert.match(els["#rt-ukf-error"].textContent, /Invalid scenario_mode/);
  } finally {
    globalThis.document = origDoc;
    globalThis.fetch = origFetch;
  }
});

test("RetaskingController.runMultiTargetTracking sends selected estimator_type=ukf and renders UKF tags", async () => {
  const els = {
    "#rt-trk-estimator": { value: "ukf" },
    "#rt-trk-strategy": { value: "global_hungarian" },
    "#rt-trk-outage": { value: "none" },
    "#rt-trk-miss": { value: "0" },
    "#rt-trk-outliers": { checked: true },
    "#rt-ukf-alpha": { value: "0.5" },
    "#rt-ukf-beta": { value: "2" },
    "#rt-ukf-kappa": { value: "0" },
    "#rt-trk-assoc-filter": { value: "all" },
    "#rt-trk-run-btn": { disabled: false, textContent: "Run Multi-Target Tracking" },
    "#rt-trk-error": { hidden: true, textContent: "" },
    "#rt-trk-badge": { className: "", textContent: "" },
    "#rt-trk-overview": { innerHTML: "" },
    "#rt-trk-metrics-strip": { innerHTML: "" },
    "#rt-trk-list-body": { innerHTML: "", querySelectorAll: () => [] },
    "#rt-trk-detail-box": { innerHTML: "" },
    "#rt-trk-assoc-body": { innerHTML: "" },
  };
  const origDoc = globalThis.document;
  const origFetch = globalThis.fetch;
  globalThis.document = createElementRegistry(els);

  try {
    globalThis.fetch = async (url, opts) => {
      if (url === "/api/tracking/run") {
        const body = JSON.parse(opts.body);
        assert.equal(body.estimator_type, "ukf");
        assert.equal(body.ukf_alpha, 0.5);
        return {
          ok: true,
          status: 200,
          text: async () => JSON.stringify({
            tracks_summary: {
              estimator_type: "ukf",
              strategy: "global_hungarian",
              counts: { active: 1, confirmed: 1, tentative: 0, coasting: 0, lost: 0, terminated: 0 },
              tracks: [
                {
                  track_id: "TRK-0001",
                  lifecycle_state: "CONFIRMED",
                  estimator_type: "ukf",
                  norad_id: 30802,
                  sensor_history: ["radar", "lidar"],
                  accepted_count: 4,
                  rejected_count: 0,
                  pos_rss_sigma_km: 0.28,
                  vel_rss_sigma_km_s: 0.0004,
                },
              ],
            },
            associations: { associations: [] },
            metrics: { correct_association_rate: 1.0, outlier_rejection_rate: 1.0, track_initiation_accuracy: 1.0, ambiguous_decisions: 0, track_fragmentation_count: 0, identity_switch_count: 0, mean_pos_error_km: 0.31 },
            strategy_comparison: {},
          }),
        };
      }
      if (url === "/api/tracking/tracks/TRK-0001") {
        return {
          ok: true,
          status: 200,
          text: async () => JSON.stringify({
            track: {
              track_id: "TRK-0001",
              lifecycle_state: "CONFIRMED",
              estimator_type: "ukf",
              initiation_source: "CATALOGUE_PRIOR",
              norad_id: 30802,
              provenance: "PREDICTED",
              sensor_history: ["radar", "lidar"],
              consecutive_misses: 0,
              state_teme: [7000, 0, 0, 0, 7.5, 0],
              state_history: [],
            },
          }),
        };
      }
      throw new Error(`Unexpected URL ${url}`);
    };

    const ctrl = new RetaskingController(null);
    await ctrl.runMultiTargetTracking();
    assert.match(els["#rt-trk-badge"].textContent, /UKF/);
    assert.match(els["#rt-trk-list-body"].innerHTML, /UKF/);
  } finally {
    globalThis.document = origDoc;
    globalThis.fetch = origFetch;
  }
});
