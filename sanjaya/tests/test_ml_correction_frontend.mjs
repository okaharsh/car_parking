import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

import { RetaskingController } from "../frontend/js/retasking.js";
import { formatMlGateStatus } from "../frontend/js/retasking_helpers.js";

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

test("formatMlGateStatus distinguishes active, damped, and baseline-fallback states", () => {
  assert.equal(formatMlGateStatus({ gate_weight: 0.92, fallback_to_baseline: false }).badgeClass, "ok");
  assert.match(formatMlGateStatus({ gate_weight: 0.55, fallback_to_baseline: false }).label, /PARTIAL DAMPED/);
  const fb = formatMlGateStatus({ gate_weight: 0.0, fallback_to_baseline: true });
  assert.equal(fb.badgeClass, "warn");
  assert.match(fb.label, /FALLBACK TO BASELINE/);
});

test("index.html includes Phase 4 ML Orbit Correction panel and provenance separation caveats", () => {
  const html = fs.readFileSync(path.resolve("frontend/index.html"), "utf8");
  assert.match(html, /id="rt-ml-panel"/);
  assert.match(html, /id="rt-ml-object"/);
  assert.match(html, /id="rt-ml-horizon"/);
  assert.match(html, /id="rt-ml-pred-btn"/);
  assert.match(html, /id="rt-ml-eval-btn"/);
  assert.match(html, /model disagreement only — NOT real-world orbit error/i);
});

test("RetaskingController.runMlPrediction and runMlEvaluation render gating, OOD fallback, and errors", async () => {
  const els = {
    "#rt-ml-object": { value: "33741" },
    "#rt-ml-horizon": { value: "21600" },
    "#rt-ml-pred-btn": { disabled: false, textContent: "Predict & Check Gating" },
    "#rt-ml-eval-btn": { disabled: false, textContent: "Train & Run Held-Out Eval" },
    "#rt-ml-error": { hidden: true, textContent: "" },
    "#rt-ml-badge": { className: "", textContent: "" },
    "#rt-ml-pred-box": { innerHTML: "" },
    "#rt-ml-eval-metrics": { innerHTML: "" },
    "#rt-ml-ood-body": { innerHTML: "" },
    "#rt-ml-eval-body": { innerHTML: "" },
  };
  const origDoc = globalThis.document;
  const origFetch = globalThis.fetch;
  globalThis.document = createElementRegistry(els);

  try {
    globalThis.fetch = async (url, opts) => {
      if (url === "/api/ml-correction/predict") {
        const body = JSON.parse(opts.body);
        assert.equal(body.norad_id, 33741);
        assert.equal(body.dt_seconds, 21600);
        return {
          ok: true,
          status: 200,
          text: async () => JSON.stringify({
            norad_cat_id: 33741,
            object_name: "FENGYUN 1C DEB",
            split_membership: "EVAL_HELD_OUT",
            gate_weight: 0.0,
            fallback_to_baseline: true,
            fallback_reasons: ["HORIZON_OOD (21600s > 7200s)"],
            gated_residual_ric: [0, 0, 0, 0, 0, 0],
            epistemic_pos_sigma_km: 0.42,
            mahalanobis_ood_distance: 91.5,
            ood_hard_threshold: 13.5,
            relative_energy_change: 0.0,
            cov_metrics_teme: { is_psd: true },
            sgp4_cowell_disagreement_km: 0.65,
            disagreement_note: "SGP4-vs-Cowell model disagreement only (NOT true orbital error).",
          }),
        };
      }
      if (url === "/api/ml-correction/evaluate") {
        return {
          ok: true,
          status: 200,
          text: async () => JSON.stringify({
            dataset_isolation: { train_norad_count: 24, val_norad_count: 6, eval_norad_count: 12, eval_sample_count: 60 },
            heldout_metrics: {
              baseline_pos_rmse_km: 0.0463,
              corrected_pos_rmse_km: 0.0428,
              pos_rmse_improvement_pct: 7.6,
              baseline_vel_rmse_km_s: 0.000046,
              corrected_vel_rmse_km_s: 0.000043,
              mean_sgp4_cowell_disagreement_km: 0.2327,
              mean_gate_weight: 0.882,
              eval_fallback_count: 5,
              all_covariances_psd: true,
            },
            ood_fallback_verification: {
              all_fell_back_safely: true,
              cases: [{ case: "OVER_HORIZON_6H", gate_weight: 0.0, fallback_to_baseline: true, exact_baseline_preserved: true }],
            },
            eval_samples_preview: [
              { norad_cat_id: 33741, dt_seconds: 1800, altitude_km: 810, baseline_pos_err_km: 0.04, corrected_pos_err_km: 0.032, sgp4_cowell_disagreement_km: 0.21, gate_weight: 0.94, mahalanobis_ood: 4.1 },
            ],
          }),
        };
      }
      throw new Error(`Unexpected URL ${url}`);
    };

    const ctrl = new RetaskingController(null);
    await ctrl.runMlPrediction();
    assert.equal(els["#rt-ml-error"].hidden, true);
    assert.match(els["#rt-ml-badge"].textContent, /FALLBACK TO BASELINE/);
    assert.match(els["#rt-ml-pred-box"].innerHTML, /HORIZON_OOD/);

    await ctrl.runMlEvaluation();
    assert.match(els["#rt-ml-eval-metrics"].innerHTML, /0\.0463 → 0\.0428 km/);
    assert.match(els["#rt-ml-ood-body"].innerHTML, /OVER_HORIZON_6H/);
    assert.match(els["#rt-ml-eval-body"].innerHTML, /33741/);

    // Verify API error populates banner
    globalThis.fetch = async () => ({
      ok: false,
      status: 400,
      text: async () => JSON.stringify({ error: "Unknown NORAD_CAT_ID" }),
    });
    await ctrl.runMlPrediction();
    assert.equal(els["#rt-ml-error"].hidden, false);
    assert.match(els["#rt-ml-error"].textContent, /Unknown NORAD_CAT_ID/);
  } finally {
    globalThis.document = origDoc;
    globalThis.fetch = origFetch;
  }
});
