import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

import { RetaskingController } from "../frontend/js/retasking.js";
import { filterTrackingAssociations, formatTrackingCandidateSummary } from "../frontend/js/retasking_helpers.js";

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

test("filterTrackingAssociations and formatTrackingCandidateSummary handle modes and formatting cleanly", () => {
  const rows = [
    { observation_id: "OBS-1", ekf_updated: true, ambiguous: false, assigned_track_id: "TRK-0001", rejection_reason: null },
    { observation_id: "OBS-2", ekf_updated: false, ambiguous: true, assigned_track_id: null, rejection_reason: "AMBIGUOUS_HOLD" },
    { observation_id: "OBS-3", ekf_updated: false, ambiguous: false, assigned_track_id: null, rejection_reason: "OUTSIDE_STATISTICAL_GATE" },
  ];

  assert.equal(filterTrackingAssociations(rows, "all").length, 3);
  assert.deepEqual(filterTrackingAssociations(rows, "accepted").map((r) => r.observation_id), ["OBS-1"]);
  assert.deepEqual(filterTrackingAssociations(rows, "ambiguous").map((r) => r.observation_id), ["OBS-2"]);
  assert.deepEqual(filterTrackingAssociations(rows, "rejected").map((r) => r.observation_id), ["OBS-2", "OBS-3"]);

  const summary = formatTrackingCandidateSummary([
    { track_id: "TRK-0001", accepted: true, normalized_nis: 0.91, association_probability: 0.94 },
    { track_id: "TRK-0002", accepted: false, normalized_nis: 18.4, association_probability: 0.01 },
  ]);
  assert.match(summary, /TRK-0001 \[IN\]/);
  assert.match(summary, /P 94%/);
});

test("index.html includes multi-target tracking inspection panel and honest SIMULATED provenance", () => {
  const html = fs.readFileSync(path.resolve("frontend/index.html"), "utf8");
  assert.match(html, /id="rt-tracking-panel"/);
  assert.match(html, /id="rt-trk-run-btn"/);
  assert.match(html, /id="rt-trk-list-body"/);
  assert.match(html, /id="rt-trk-assoc-body"/);
  assert.match(html, /zero hidden truth states are exposed/i);
});

test("RetaskingController.runMultiTargetTracking renders tracks, associations, globe overlay, and errors", async () => {
  const els = {
    "#rt-trk-strategy": { value: "global_hungarian" },
    "#rt-trk-outage": { value: "none" },
    "#rt-trk-miss": { value: "0" },
    "#rt-trk-outliers": { checked: true },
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
  const overlayCalls = [];
  const origDoc = globalThis.document;
  const origFetch = globalThis.fetch;
  globalThis.document = createElementRegistry(els);

  try {
    globalThis.fetch = async (url) => {
      if (url === "/api/tracking/run") {
        return {
          ok: true,
          status: 200,
          text: async () => JSON.stringify({
            tracks_summary: {
              strategy: "global_hungarian",
              counts: { active: 3, confirmed: 3, tentative: 0, coasting: 0, lost: 0, terminated: 0 },
              tracks: [
                {
                  track_id: "TRK-0001",
                  lifecycle_state: "CONFIRMED",
                  norad_id: 30802,
                  sensor_history: ["radar", "lidar"],
                  accepted_count: 14,
                  rejected_count: 0,
                  pos_rss_sigma_km: 0.42,
                  vel_rss_sigma_km_s: 0.0005,
                  state_teme: [6800, 1200, -500, 0.1, 7.2, 1.1],
                },
              ],
            },
            associations: {
              associations: [
                {
                  observation_id: "OBS-0001",
                  sensor_type: "radar",
                  timestamp_utc: "2026-12-07T18:50:24Z",
                  association_mode: "HARD_ASSIGNED",
                  assigned_track_id: "TRK-0001",
                  ekf_updated: true,
                  ambiguous: false,
                  candidates_ranked: [{ track_id: "TRK-0001", accepted: true, normalized_nis: 0.85 }],
                },
              ],
            },
            metrics: {
              correct_association_rate: 0.98,
              outlier_rejection_rate: 1.0,
              track_initiation_accuracy: 1.0,
              mean_confirmation_delay_seconds: 60.0,
              ambiguous_decisions: 1,
              track_fragmentation_count: 0,
              identity_switch_count: 0,
              mean_pos_error_km: 0.18,
            },
            strategy_comparison: {},
          }),
        };
      }
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({
          track: {
            track_id: "TRK-0001",
            lifecycle_state: "CONFIRMED",
            initiation_source: "CATALOGUE_PRIOR",
            norad_id: 30802,
            provenance: "PREDICTED",
            sensor_history: ["radar", "lidar"],
            consecutive_misses: 0,
            state_teme: [6800, 1200, -500, 0.1, 7.2, 1.1],
            state_history: [{ timestamp_utc: "2026-12-07T18:50:24Z", event: "EKF_UPDATE_RADAR", lifecycle_state: "CONFIRMED", pos_rss_sigma_km: 0.42 }],
          },
        }),
      };
    };

    const ctrl = new RetaskingController({
      setTrackingOverlay: (o) => overlayCalls.push(o),
    });
    ctrl.backendAvailable = true;
    const out = await ctrl.runMultiTargetTracking();
    assert.ok(out);
    assert.match(els["#rt-trk-badge"].textContent, /GLOBAL_HUNGARIAN/);
    assert.match(els["#rt-trk-list-body"].innerHTML, /TRK-0001/);
    assert.match(els["#rt-trk-assoc-body"].innerHTML, /OBS-0001/);
    assert.match(els["#rt-trk-detail-box"].innerHTML, /EKF_UPDATE_RADAR/);
    assert.equal(overlayCalls.at(-1).selectedTrackId, "TRK-0001");
    assert.equal(els["#rt-trk-error"].hidden, true);
  } finally {
    globalThis.document = origDoc;
    globalThis.fetch = origFetch;
  }
});
