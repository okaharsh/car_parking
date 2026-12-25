import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

import { RetaskingController } from "../frontend/js/retasking.js";
import { normalizeMultiSensorRows } from "../frontend/js/retasking_helpers.js";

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

test("normalizeMultiSensorRows orders 6 benchmark modes, matches canonical names, and includes custom subsets", () => {
  const payload = {
    comparison_runs: {
      PRIOR: { updates_processed: 0, total_measurement_dof: 0, tca_pos_error_km: 5.5, tca_vel_error_km_s: 0.006, tca_pos_rss_sigma_km: 7.8, tca_vel_rss_sigma_km_s: 0.007, mean_nis: null, mean_normalized_nis: null, posterior_is_psd: true },
      OPTICAL_ONLY: { updates_processed: 17, total_measurement_dof: 34, tca_pos_error_km: 0.37, tca_vel_error_km_s: 0.0006, tca_pos_rss_sigma_km: 0.73, tca_vel_rss_sigma_km_s: 0.001, mean_nis: 1.44, mean_normalized_nis: 0.72, posterior_is_psd: true },
      RADAR_ONLY: { updates_processed: 7, total_measurement_dof: 14, tca_pos_error_km: 0.14, tca_vel_error_km_s: 0.0006, tca_pos_rss_sigma_km: 0.71, tca_vel_rss_sigma_km_s: 0.001, mean_nis: 1.46, mean_normalized_nis: 0.73, posterior_is_psd: true },
      LIDAR_ONLY: { updates_processed: 7, total_measurement_dof: 7, tca_pos_error_km: 0.11, tca_vel_error_km_s: 0.0005, tca_pos_rss_sigma_km: 0.71, tca_vel_rss_sigma_km_s: 0.001, mean_nis: 1.29, mean_normalized_nis: 1.29, posterior_is_psd: true },
      OPTICAL_RADAR: { updates_processed: 24, total_measurement_dof: 48, tca_pos_error_km: 0.058, tca_vel_error_km_s: 0.00009, tca_pos_rss_sigma_km: 0.179, tca_vel_rss_sigma_km_s: 0.00018, mean_nis: 1.39, mean_normalized_nis: 0.695, posterior_is_psd: true },
      OPTICAL_RADAR_LIDAR: { updates_processed: 31, total_measurement_dof: 55, tca_pos_error_km: 0.041, tca_vel_error_km_s: 0.00007, tca_pos_rss_sigma_km: 0.176, tca_vel_rss_sigma_km_s: 0.00017, mean_nis: 1.31, mean_normalized_nis: 0.74, posterior_is_psd: true },
    },
    selected_fusion: {
      selected_mode_name: "OPTICAL_LIDAR",
      comparison_key: null,
      updates_processed: 24,
      total_measurement_dof: 41,
      tca_pos_error_km: 0.06,
      tca_vel_error_km_s: 0.00008,
      tca_pos_rss_sigma_km: 0.18,
      tca_vel_rss_sigma_km_s: 0.00018,
      mean_nis: 1.35,
      mean_normalized_nis: 0.92,
      posterior_is_psd: true,
    },
  };

  const rows = normalizeMultiSensorRows(payload);
  assert.equal(rows.length, 7);
  assert.equal(rows[0].mode, "PRIOR");
  assert.equal(rows[6].mode, "OPTICAL_LIDAR");
  assert.equal(rows[6].selected, true);
  assert.equal(rows[6].meanNormalizedNis, 0.92);
  assert.equal(rows[6].totalDof, 41);
  assert.equal(rows[6].isPsd, true);

  // Single-sensor canonical selection highlights existing *_ONLY row without duplicating it
  const singleRows = normalizeMultiSensorRows({
    ...payload,
    selected_fusion: { selected_mode_name: "OPTICAL", comparison_key: "OPTICAL_ONLY" },
  });
  assert.equal(singleRows.length, 6);
  assert.equal(singleRows[1].selected, true);
});

test("index.html exposes multi-sensor fusion panel with honest SIMULATED labeling", () => {
  const html = fs.readFileSync(path.resolve("frontend/index.html"), "utf-8");
  assert.match(html, /id="rt-multisensor-panel"/);
  assert.match(html, /id="rt-ms-run-btn"/);
  assert.match(html, /id="rt-ms-compare-body"/);
  assert.match(html, /Norm NIS \(~1\.0\)/);
  assert.match(html, /explicitly SIMULATED/i);
});

test("RetaskingController.runMultiSensorFusion updates DOM and surfaces errors cleanly", async () => {
  const els = {
    "#rt-ms-target": { value: "object_b" },
    "#rt-ms-optical-site": { value: "terminator" },
    "#rt-ms-opt": { checked: true },
    "#rt-ms-rad": { checked: true },
    "#rt-ms-lid": { checked: true },
    "#rt-ms-run-btn": { disabled: false, textContent: "Run Multi-Sensor Fusion" },
    "#rt-ms-error": { hidden: true, textContent: "" },
    "#rt-ms-badge": { className: "", textContent: "" },
    "#rt-ms-availability": { innerHTML: "" },
    "#rt-ms-compare-body": { innerHTML: "" },
    "#rt-ms-obs-body": { innerHTML: "" },
  };
  const origDoc = globalThis.document;
  const origFetch = globalThis.fetch;
  globalThis.document = createElementRegistry(els);

  try {
    globalThis.fetch = async (url, opts) => {
      assert.equal(url, "/api/retasking/fusion");
      const req = JSON.parse(opts.body);
      assert.equal(req.enable_optical, true);
      assert.equal(req.enable_radar, true);
      assert.equal(req.enable_lidar, true);
      return {
        ok: true,
        status: 200,
        text: async () =>
          JSON.stringify({
            sensor_availability: {
              TERMINATOR_OPTICAL_SIM: { sensor_type: "optical", station: "Utqiagvik_Optical_Simulated", observation_count: 17, unavailable_reasons: { BELOW_ELEVATION_MASK: 43 } },
              ALMATY_RADAR_SIM: { sensor_type: "radar", station: "Almaty_Tien_Shan_Simulated", observation_count: 7, unavailable_reasons: {} },
            },
            comparison_runs: {
              PRIOR: { updates_processed: 0, total_measurement_dof: 0, tca_pos_error_km: 5.576, tca_vel_error_km_s: 0.00691, tca_pos_rss_sigma_km: 7.859, tca_vel_rss_sigma_km_s: 0.00766, mean_nis: null, mean_normalized_nis: null, posterior_is_psd: true },
              OPTICAL_RADAR_LIDAR: { updates_processed: 31, total_measurement_dof: 55, tca_pos_error_km: 0.041, tca_vel_error_km_s: 0.000078, tca_pos_rss_sigma_km: 0.176, tca_vel_rss_sigma_km_s: 0.000176, mean_nis: 1.32, mean_normalized_nis: 0.745, posterior_is_psd: true },
            },
            selected_fusion: {
              selected_mode_name: "OPTICAL_RADAR_LIDAR",
              comparison_key: "OPTICAL_RADAR_LIDAR",
              posterior_is_psd: true,
              step_logs: [
                { sensor_id: "ALMATY_RADAR_SIM", sensor_type: "radar", offset_seconds: 1530, z_meas: [1012.3456, -4.1234], nis: 1.25, prior_pos_rss_km: 0.72, posterior_pos_rss_km: 0.45 },
              ],
            },
          }),
      };
    };

    const ctrl = new RetaskingController();
    ctrl.backendAvailable = true;
    const out = await ctrl.runMultiSensorFusion();
    assert.ok(out);
    assert.match(els["#rt-ms-badge"].textContent, /OPTICAL_RADAR_LIDAR/);
    assert.match(els["#rt-ms-availability"].innerHTML, /Utqiagvik_Optical_Simulated/);
    assert.match(els["#rt-ms-compare-body"].innerHTML, /0\.0410/);
    assert.match(els["#rt-ms-compare-body"].innerHTML, /0\.745/);
    assert.match(els["#rt-ms-compare-body"].innerHTML, /raw 1\.320/);
    assert.match(els["#rt-ms-obs-body"].innerHTML, /ALMATY_RADAR_SIM/);
    assert.equal(els["#rt-ms-error"].hidden, true);
    assert.equal(els["#rt-ms-run-btn"].disabled, false);

    globalThis.fetch = async () => ({
      ok: false,
      status: 400,
      text: async () => JSON.stringify({ error: "Simulated fusion error" }),
    });
    const failed = await ctrl.runMultiSensorFusion();
    assert.equal(failed, null);
    assert.equal(els["#rt-ms-error"].hidden, false);
    assert.match(els["#rt-ms-error"].textContent, /Simulated fusion error/);
  } finally {
    globalThis.document = origDoc;
    globalThis.fetch = origFetch;
  }
});
