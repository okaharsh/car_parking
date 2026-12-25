import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

import { RetaskingController } from "../frontend/js/retasking.js";
import { anomalyClassificationTone, buildAnomalyTimelineSvg } from "../frontend/js/retasking_helpers.js";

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

test("anomalyClassificationTone and buildAnomalyTimelineSvg render channels cleanly", () => {
  assert.equal(anomalyClassificationTone("NORMAL"), "ok");
  assert.equal(anomalyClassificationTone("ISOLATED_OUTLIER"), "warn");
  assert.equal(anomalyClassificationTone("ORBITAL_ANOMALY_CANDIDATE"), "alert");
  assert.equal(anomalyClassificationTone("INSUFFICIENT_EVIDENCE"), "neutral");

  const svg = buildAnomalyTimelineSvg(
    [
      {
        timestamp: "2026-12-07T17:10:00Z",
        normalized_nis: 1.02,
        cusum_pos: 0.4,
        cusum_neg: 0.0,
        cusum_mag: 0.1,
        glr_stat: 2.1,
        residual: [0.1, 0.2],
        classification: "NORMAL",
      },
      {
        timestamp: "2026-12-07T17:20:00Z",
        normalized_nis: 6.4,
        cusum_pos: 5.9,
        cusum_neg: 0.0,
        cusum_mag: 5.4,
        glr_stat: 19.2,
        changepoint_timestamp_utc: "2026-12-07T17:20:00Z",
        residual: [2.1, 1.4],
        classification: "ORBITAL_ANOMALY_CANDIDATE",
      },
    ],
    { glr_threshold: 11.5, cusum_h: 4.5 }
  );
  assert.match(svg, /<svg/);
  assert.match(svg, /<polyline/);
  assert.match(svg, /<circle/);
  assert.match(svg, /<line/);
});

test("index.html includes GLR/CUSUM anomaly panel and non-confirmation caveats", () => {
  const html = fs.readFileSync(path.resolve("frontend/index.html"), "utf8");
  assert.match(html, /id="rt-anomaly-panel"/);
  assert.match(html, /id="rt-anom-scenario"/);
  assert.match(html, /id="rt-anom-run-btn"/);
  assert.match(html, /id="rt-anom-bench-btn"/);
  assert.match(html, /id="rt-anom-chart-wrap"/);
  assert.match(html, /id="rt-anom-timeline-body"/);
  assert.match(html, /id="rt-anom-bench-body"/);
  assert.match(html, /never claims a confirmed satellite maneuver/i);
});

test("RetaskingController.runAnomalyScenario and benchmark render evidence, SVG trace, and errors", async () => {
  const els = {
    "#rt-anom-scenario": { value: "maneuver_like_state_change" },
    "#rt-anom-estimator": { value: "ukf" },
    "#rt-anom-cusum-h": { value: "4.5" },
    "#rt-anom-glr-thr": { value: "11.5" },
    "#rt-anom-run-btn": { disabled: false, textContent: "Run Anomaly Scenario" },
    "#rt-anom-bench-btn": { disabled: false, textContent: "Run 12-Scenario Benchmark" },
    "#rt-anom-error": { hidden: true, textContent: "" },
    "#rt-anom-badge": { className: "", textContent: "" },
    "#rt-anom-summary-strip": { innerHTML: "" },
    "#rt-anom-candidates-strip": { innerHTML: "" },
    "#rt-anom-evidence-box": { innerHTML: "" },
    "#rt-anom-chart-wrap": { innerHTML: "" },
    "#rt-anom-timeline-body": { innerHTML: "" },
    "#rt-anom-bench-metrics": { innerHTML: "" },
    "#rt-anom-bench-body": { innerHTML: "" },
  };
  const origDoc = globalThis.document;
  const origFetch = globalThis.fetch;
  globalThis.document = createElementRegistry(els);

  try {
    globalThis.fetch = async (url, opts) => {
      if (url === "/api/anomalies/run") {
        const body = JSON.parse(opts.body);
        if (body.run_full_benchmark) {
          return {
            ok: true,
            status: 200,
            text: async () => JSON.stringify({
              aggregate_metrics: {
                true_positive_rate: 1.0,
                false_positive_rate: 0.0,
                precision: 1.0,
                recall: 1.0,
                f1_score: 1.0,
                mean_detection_delay_seconds: 90.0,
                false_alarms_per_track_hour: 0.0,
              },
              scenarios: {
                maneuver_like_state_change: {
                  scenario_mode: "maneuver_like_state_change",
                  persistent_detection_rate: 1.0,
                  orbital_candidate_rate: 1.0,
                  sensor_anomaly_rate: 0.0,
                  isolated_outlier_rate: 0.0,
                  mean_detection_delay_seconds: 90.0,
                  mean_changepoint_error_seconds: 30.0,
                },
              },
            }),
          };
        }
        assert.equal(body.scenario_mode, "maneuver_like_state_change");
        assert.equal(body.estimator_type, "ukf");
        return {
          ok: true,
          status: 200,
          text: async () => JSON.stringify({
            track_id: "TRK-MANEUVER_L",
            estimator_type: "ukf",
            classification: "ORBITAL_ANOMALY_CANDIDATE",
            severity: "HIGH",
            confidence: 0.96,
            explanation: "CUSUM and GLR corroborated orbital anomaly candidate.",
            config: { cusum_h: 4.5, glr_threshold: 11.5 },
            timeline: [
              {
                timestamp: "2026-12-07T17:15:00Z",
                sensor_type: "radar",
                normalized_nis: 5.2,
                cusum_pos: 5.1,
                cusum_neg: 0.0,
                cusum_mag: 4.8,
                glr_stat: 21.4,
                glr_triggered: true,
                changepoint_timestamp_utc: "2026-12-07T17:10:00Z",
                residual: [1.2, 0.4],
                classification: "ORBITAL_ANOMALY_CANDIDATE",
                confidence: 0.96,
              },
            ],
            latest_evidence: {
              normalized_nis: 5.2,
              detector_results: {
                cusum: { drift_direction: "POSITIVE_DRIFT", cusum_pos: 5.1, cusum_neg: 0.0, cusum_mag: 4.8 },
                glr: { glr_stat: 21.4, glr_threshold: 11.5, changepoint_timestamp_utc: "2026-12-07T17:10:00Z" },
              },
              interpretation: {
                corroboration_status: "MULTI_SENSOR_CORROBORATED",
                caveat: "Statistical evidence score is NOT a calibrated probability of maneuver.",
              },
            },
          }),
        };
      }
      throw new Error(`Unexpected URL ${url}`);
    };

    const ctrl = new RetaskingController(null);
    await ctrl.runAnomalyScenario();
    assert.equal(els["#rt-anom-error"].hidden, true);
    assert.match(els["#rt-anom-badge"].textContent, /ORBITAL_ANOMALY_CANDIDATE/);
    assert.match(els["#rt-anom-evidence-box"].innerHTML, /MULTI_SENSOR_CORROBORATED/);
    assert.match(els["#rt-anom-chart-wrap"].innerHTML, /<svg/);
    assert.match(els["#rt-anom-timeline-body"].innerHTML, /21\.40/);

    await ctrl.runAnomalyBenchmarkSuite();
    assert.match(els["#rt-anom-bench-metrics"].innerHTML, /100\.0%/);
    assert.match(els["#rt-anom-bench-body"].innerHTML, /maneuver_like_state_change/);

    // Verify error handling
    globalThis.fetch = async () => ({
      ok: false,
      status: 400,
      text: async () => JSON.stringify({ error: "Invalid scenario_mode" }),
    });
    await ctrl.runAnomalyScenario();
    assert.equal(els["#rt-anom-error"].hidden, false);
    assert.match(els["#rt-anom-error"].textContent, /Invalid scenario_mode/);
  } finally {
    globalThis.document = origDoc;
    globalThis.fetch = origFetch;
  }
});
