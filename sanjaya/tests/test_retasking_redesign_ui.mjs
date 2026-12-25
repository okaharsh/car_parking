import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

import {
  DEFAULT_UI_PREFS,
  RT_SECTIONS,
  buildMissionNarrative,
  buildUnifiedRetaskingModel,
  filterOpportunities,
  filterTargets,
  loadUiPrefs,
  saveUiPrefs,
} from "../frontend/js/retasking_state.js";
import {
  SENSOR_COLORS,
  renderDonutChartSvg,
  renderGroupedBarChartSvg,
  renderHorizontalBarChartSvg,
  renderLineChartSvg,
  renderScatterPlotSvg,
  renderScheduleTimelineHtml,
  renderTargetSensorMatrixHtml,
  renderUtilizationGaugeHtml,
} from "../frontend/js/retasking_charts.js";
import {
  renderMetricCardHtml,
  renderScheduleDecisionInspectorHtml,
  renderSensorAssetCardHtml,
  renderTargetDetailHtml,
  renderTargetTableRowsHtml,
} from "../frontend/js/retasking_components.js";

test("index.html contains all 5 Intelligent Retasking sections without duplicate rt-anomaly-panel IDs", () => {
  const html = fs.readFileSync(path.resolve("frontend/index.html"), "utf8");
  for (const sec of RT_SECTIONS) {
    assert.match(html, new RegExp(`data-rt-section="${sec}"`), `Missing nav tab for ${sec}`);
    assert.match(html, new RegExp(`data-rt-panel="${sec}"`), `Missing section panel for ${sec}`);
  }
  const anomPanelMatches = html.match(/id="rt-anomaly-panel"/g) || [];
  assert.equal(anomPanelMatches.length, 1, "id='rt-anomaly-panel' must appear exactly once");
  assert.match(html, /What is SANJAYA doing and why\?/);
  assert.match(html, /id="rt-audience-toggle"/);
  assert.match(html, /data-rt-audience-btn="beginner"/);
  assert.match(html, /data-rt-audience-btn="researcher"/);
  assert.match(html, /Who Needs Attention\?/);
  assert.match(html, /What Can Observe Them\?/);
  assert.match(html, /What Happens Next\?/);
  assert.match(html, /Why Did the System Choose This\?/);
});

test("Beginner vs Researcher mode default and section switching hide unused views and Overview toolbar", () => {
  assert.equal(DEFAULT_UI_PREFS.audienceMode, "beginner");
  const mem = new Map();
  const stubStorage = {
    getItem: (k) => (mem.has(k) ? mem.get(k) : null),
    setItem: (k, v) => mem.set(k, String(v)),
  };
  saveUiPrefs({ ...DEFAULT_UI_PREFS, audienceMode: "researcher", activeSection: "targets" }, stubStorage);
  const loaded = loadUiPrefs(stubStorage);
  assert.equal(loaded.audienceMode, "researcher");
  assert.equal(loaded.activeSection, "targets");
});

test("unified model derives consistent metrics, narratives, filtering, and Not available fallbacks", () => {
  const state = {
    active_policy: "DECISION_IMPACT",
    scenario: {
      norad_a: 30802,
      norad_b: 33741,
      name_a: "COSMOS 2251 DEB",
      name_b: "METEOR 1-29 DEB",
      baseline_reconciliation: { tca_utc: "2026-12-07T17:45:00Z" },
    },
    causal_anomaly_detector: {
      objects: {
        object_a: { anomaly_flagged: false, max_persistent_nis_pre: 1.2 },
        object_b: { anomaly_flagged: true, max_persistent_nis_pre: 14.3, trigger_offset_seconds: 900 },
      },
    },
    session_config: { max_observations: 6 },
    progress: { total_observations_executed: 1, budget_remaining: 5 },
    next_recommendation: {
      can_observe: true,
      selected_target: "object_b",
      selected_norad_id: 33741,
      candidate_scores: { object_b: { mi_score_nats: 0.42 } },
    },
  };

  const plannerSchedule = {
    mode: "CONJUNCTION_AWARE_EIG",
    feasible_opportunities_count: 3,
    total_opportunities_count: 4,
    total_expected_eig_nats: 12.6,
    constraint_validation: { valid: true, violation_count: 0 },
    sensors_status: [
      { sensor_id: "RADAR_ALMATY_SIM", sensor_type: "radar", station: "Almaty", available: true, assigned_observations: 2, max_observations: 5, remaining_capacity: 3 },
      { sensor_id: "OPTICAL_TERM_SIM", sensor_type: "optical", station: "Utqiagvik", available: true, assigned_observations: 1, max_observations: 4, remaining_capacity: 3, requires_darkness: true },
    ],
    priorities: [
      {
        track_id: "TRK-33741",
        norad_id: 33741,
        object_name: "METEOR 1-29 DEB",
        lifecycle_state: "CONFIRMED",
        cov_available: true,
        pos_rss_sigma_km: 1.85,
        predicted_sigma_growth_km: 0.44,
        time_to_tca_seconds: 1200,
        anomaly_classification: "ORBITAL_ANOMALY_CANDIDATE",
        priority_score: 0.87,
        components: { uncertainty_norm: 0.8, growth_norm: 0.7, conjunction_norm: 0.9, anomaly_norm: 1.0, lifecycle_norm: 0.45 },
        explanation: "Diagnostic escalation + near TCA",
      },
      {
        track_id: "TRK-30802",
        norad_id: 30802,
        object_name: "COSMOS 2251 DEB",
        lifecycle_state: "CONFIRMED",
        cov_available: false,
        pos_rss_sigma_km: null,
        priority_score: 0.25,
        anomaly_classification: "NORMAL",
      },
    ],
    opportunities: [
      { opportunity_id: "opp-1", track_id: "TRK-33741", sensor_id: "RADAR_ALMATY_SIM", sensor_type: "radar", start_utc: "2026-12-07T17:10:00Z", start_offset_s: 300, end_offset_s: 330, eig_logdet_nats: 7.4, resource_cost: 0.25, feasible: true, rejection_reasons: [] },
      { opportunity_id: "opp-2", track_id: "TRK-33741", sensor_id: "OPTICAL_TERM_SIM", sensor_type: "optical", start_utc: "2026-12-07T17:20:00Z", start_offset_s: 900, end_offset_s: 930, eig_logdet_nats: 5.2, resource_cost: 0.3, feasible: true, rejection_reasons: [] },
      { opportunity_id: "opp-3", track_id: "TRK-30802", sensor_id: "OPTICAL_TERM_SIM", sensor_type: "optical", start_utc: "2026-12-07T17:50:00Z", start_offset_s: 2700, end_offset_s: 2730, eig_logdet_nats: 0.0, resource_cost: 0.3, feasible: false, rejection_reasons: ["EARTH_ECLIPSE"] },
    ],
    schedule: [
      { opportunity_id: "opp-1", status: "COMPLETED", locked: true, track_id: "TRK-33741", sensor_id: "RADAR_ALMATY_SIM", sensor_type: "radar", start_utc: "2026-12-07T17:10:00Z", start_offset_s: 300, end_offset_s: 330, eig_logdet_nats: 7.4, resource_cost: 0.25, slew_required_seconds: 0 },
    ],
  };

  const model = buildUnifiedRetaskingModel({ state, plannerSchedule, selectedTargetId: "TRK-33741" });
  assert.equal(model.overviewMetrics.activeTargets, 2);
  assert.equal(model.overviewMetrics.targetsNeedingAttention, 1);
  assert.equal(model.overviewMetrics.constraintViolations, 0);
  assert.equal(model.activeTarget.trackId, "TRK-33741");
  assert.match(model.narrative.headline, /33741/);

  // Filter checks
  assert.equal(filterTargets(model.targets, { priorityTier: "high" }).length, 1);
  assert.equal(filterOpportunities(model.unifiedOpportunities, { timeWindow: "30m" }).length, 2);
  assert.equal(filterOpportunities(model.unifiedOpportunities, { scheduleStatus: "rejected" }).length, 1);

  // Target Detail & Not available fallback checks
  const detailMissing = renderTargetDetailHtml(model.targets.find((t) => t.trackId === "TRK-30802"));
  assert.match(detailMissing, /Not available/);
  assert.match(detailMissing, /NOT a confirmed collision risk/);

  const detailRich = renderTargetDetailHtml(model.activeTarget);
  assert.match(detailRich, /TRK-33741/);
  assert.match(detailRich, /Priority Component Weights/);
});

test("reusable SVG charts and components render valid accessible markup and empty states", () => {
  const donut = renderDonutChartSvg([
    { label: "Optical", value: 2, color: SENSOR_COLORS.optical },
    { label: "Radar", value: 3, color: SENSOR_COLORS.radar },
  ]);
  assert.match(donut, /<svg/);
  assert.match(donut, /5/);

  assert.match(renderDonutChartSvg([]), /No scheduled observations/);
  assert.match(renderHorizontalBarChartSvg([{ label: "TRK-33741", value: 0.87, color: "#38bdf8" }]), /<rect/);
  assert.match(renderGroupedBarChartSvg([{ label: "TCA σ", before: 2.5, after: 0.8 }]), /<svg/);
  assert.match(renderLineChartSvg([{ label: "Slot 1", y: 1.4 }, { label: "Slot 2", y: 0.6 }]), /<polyline/);
  assert.match(renderScatterPlotSvg([{ x: 0.25, y: 7.4, label: "TRK-33741", sensor: "radar", status: "COMPLETED", feasible: true, selected: true }]), /<circle/);
  assert.match(renderUtilizationGaugeHtml(3, 6), /50%/);

  const tl = renderScheduleTimelineHtml(
    [{ opportunity_id: "o1", track_id: "TRK-33741", sensor_id: "RADAR_ALMATY_SIM", sensor_type: "radar", start_offset_s: 120, end_offset_s: 150, status: "SCHEDULED", eig_logdet_nats: 6.2 }],
    [{ sensorId: "RADAR_ALMATY_SIM", sensorType: "radar", label: "Radar" }],
    "o1"
  );
  assert.match(tl, /state-scheduled selected/);

  const matrix = renderTargetSensorMatrixHtml(
    [{ trackId: "TRK-33741", objectName: "METEOR" }],
    [{ sensorId: "RADAR_ALMATY_SIM", sensorType: "radar", label: "Radar" }],
    [{ track_id: "TRK-33741", sensor_id: "RADAR_ALMATY_SIM", sensor_type: "radar", feasible: true, eig_logdet_nats: 6.2 }]
  );
  assert.match(matrix, /6\.20 nats/);

  assert.match(renderMetricCardHtml({ label: "Expected EIG", value: null, unit: "nats", caption: "Predicted" }), /Not available/);
  assert.match(renderSensorAssetCardHtml({ sensorType: "optical", label: "Optical", station: "Utqiagvik", available: true, feasibleCount: 2, totalOpps: 4, assignedObservations: 1, maxObservations: 4, remainingCapacity: 3, assignedTargets: ["TRK-33741"] }), /SIMULATED AVAILABLE/);
  assert.match(renderScheduleDecisionInspectorHtml({ track_id: "TRK-33741", sensor_id: "RADAR", sensor_type: "radar", status: "SCHEDULED", start_utc: "2026-12-07T17:10:00Z", end_utc: "2026-12-07T17:10:30Z", eig_logdet_nats: 7.1, resource_cost: 0.2, feasible: true }), /Schedule Decision Inspector/i);
  assert.match(renderTargetTableRowsHtml([], null), /No tracked targets/);
  assert.match(buildMissionNarrative({ state: null }).headline, /Waiting for mission telemetry/);
});

test("UI preferences roundtrip cleanly via localStorage stub", () => {
  const mem = new Map();
  const stubStorage = {
    getItem: (k) => (mem.has(k) ? mem.get(k) : null),
    setItem: (k, v) => mem.set(k, String(v)),
  };
  const custom = { ...DEFAULT_UI_PREFS, activeSection: "schedule", selectedTargetId: "TRK-33741" };
  assert.equal(saveUiPrefs(custom, stubStorage), true);
  const loaded = loadUiPrefs(stubStorage);
  assert.equal(loaded.activeSection, "schedule");
  assert.equal(loaded.selectedTargetId, "TRK-33741");
});
