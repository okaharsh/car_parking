import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

import {
  CDL_PAIR_LIMIT,
  ConjunctionLabController,
  SAMPLE_LAYOUT_PREVIEW,
  buildPairContextFromEvent,
  normalizeClosedLoopPayload,
  renderConjunctionOverviewHtml,
  renderDecisionImprovementHtml,
  renderEncounterSectionHtml,
  renderResearcherDetailsHtml,
  renderStrategyComparisonHtml,
} from "../frontend/js/conjunction_lab.js";
import { Dashboard } from "../frontend/js/dashboard.js";
import {
  renderBeforeAfterMissChartSvg,
  renderEncounterGeometrySvg,
  renderStrategyErrorChartSvg,
} from "../frontend/js/conjunction_lab_charts.js";

const SAMPLE_EVENT = {
  event_id: "EVT-30802-33741",
  object_a: {
    norad_cat_id: 30802,
    object_name: "FENGYUN 1C DEB",
    object_id: "1999-025DXH",
    epoch: "2026-12-24T04:10:00Z",
    data_freshness: "FRESH",
  },
  object_b: {
    norad_cat_id: 33741,
    object_name: "FENGYUN 1C DEB",
    object_id: "1999-025CQA",
    epoch: "2026-12-24T05:00:00Z",
    data_freshness: "FRESH",
  },
  tca_utc: "2026-12-24T19:45:12Z",
  miss_distance_km: 4.18,
  relative_velocity_km_s: 14.32,
  risk_band: "PROTOTYPE_MEDIUM_ALERT",
};

test("normalizeClosedLoopPayload refuses to fabricate metrics when backend experiment payload is null", () => {
  const empty = normalizeClosedLoopPayload(null);
  assert.equal(empty.experimentAvailable, false);
  assert.equal(empty.evaluationContext, false);
  assert.equal(empty.beforeAfter, null);
  assert.equal(empty.decisionImpact, null);
  assert.deepEqual(empty.strategies, []);

  // Even if someone passes a truth field with evaluation_context=false, adapter strips synthetic truth
  const nonEval = normalizeClosedLoopPayload({
    evaluation_context: false,
    researcher: {
      measurement_provenance: "SIMULATED",
      true_miss_km: 2.5,
    },
  });
  assert.equal(nonEval.evaluationContext, false);
  assert.equal(nonEval.researcher.trueMissKm, null);
});

test("Conjunction Decision Lab Sections A-E render clean unavailable states when only PUBLIC/PREDICTED event exists", () => {
  const pair = buildPairContextFromEvent(SAMPLE_EVENT);
  const overview = renderConjunctionOverviewHtml(pair, null);
  assert.match(overview, /30802/);
  assert.match(overview, /33741/);
  assert.match(overview, /1999-025DXH/);
  assert.match(overview, /4\.180 km/);
  assert.match(overview, /PUBLIC · Catalogue OMM/);
  assert.match(overview, /PREDICTED · SGP4 Trajectory/);
  assert.match(overview, /Pc unavailable/);

  const encounter = renderEncounterSectionHtml(pair, null, { showTruth: true });
  assert.match(encounter, /svg viewBox=/);
  assert.doesNotMatch(encounter, /Truth \[EVAL\]/);

  const strats = renderStrategyComparisonHtml(null);
  assert.match(strats, /Awaiting closed-loop experiment backend results/);
  assert.match(strats, /No Observation/);
  assert.match(strats, /Random Observation/);
  assert.match(strats, /Round Robin/);
  assert.match(strats, /Uncertainty Only/);
  assert.match(strats, /Intelligent EIG Retasking/);
  assert.match(strats, /Not available/);

  const imp = renderDecisionImprovementHtml(null);
  assert.match(imp, /Estimation Improvement \(Orbit State\)/);
  assert.match(imp, /Decision Improvement \(Alert Triage\)/);
  assert.match(imp, /Before\/after miss-distance comparison renders once/);

  const res = renderResearcherDetailsHtml(pair, null);
  assert.match(res, /<details class="cdl-researcher-drawer">/);
  assert.doesNotMatch(res, /open>/);
  assert.doesNotMatch(res, /SYNTHETIC ONLY/);
});

test("Isolated SAMPLE_LAYOUT_PREVIEW renders complete charts with explicit sample & evaluation provenance warnings", () => {
  const pair = buildPairContextFromEvent(SAMPLE_EVENT);
  const encounterHiddenTruth = renderEncounterSectionHtml(pair, SAMPLE_LAYOUT_PREVIEW, { showTruth: false });
  assert.doesNotMatch(encounterHiddenTruth, /Truth \[EVAL\]/);
  assert.match(encounterHiddenTruth, /Before obs \(6\.18 km\)/);
  assert.match(encounterHiddenTruth, /After obs \(4\.54 km\)/);

  const encounterWithTruth = renderEncounterSectionHtml(pair, SAMPLE_LAYOUT_PREVIEW, { showTruth: true });
  assert.match(encounterWithTruth, /Truth \[EVAL\] \(4\.30 km\)/);
  assert.match(encounterWithTruth, /never present synthetic truth as PUBLIC/);

  const strats = renderStrategyComparisonHtml(SAMPLE_LAYOUT_PREVIEW);
  assert.match(strats, /ISOLATED SAMPLE LAYOUT PREVIEW/);
  assert.match(strats, /8\.5%/);
  assert.match(strats, /24\.0%/);

  const beforeAfterSvg = renderBeforeAfterMissChartSvg({
    beforeMissKm: 6.18,
    beforeSigmaKm: 1.95,
    afterMissKm: 4.54,
    afterSigmaKm: 0.48,
    trueMissKm: 4.3,
    evaluationContext: true,
    thresholdKm: 5.0,
  });
  assert.match(beforeAfterSvg, /Before Obs/);
  assert.match(beforeAfterSvg, /After Obs/);
  assert.match(beforeAfterSvg, /5 km Alert/);

  const res = renderResearcherDetailsHtml(pair, SAMPLE_LAYOUT_PREVIEW);
  assert.match(res, /EVALUATION GROUND TRUTH/);
  assert.match(res, /4\.300 km/);
});

test("Reusable chart empty/guard states behave deterministically", () => {
  assert.match(renderEncounterGeometrySvg(null), /Select a conjunction event/);
  assert.match(renderStrategyErrorChartSvg([]), /No closed-loop experiment strategy metrics/);
  const snakeCasePayload = normalizeClosedLoopPayload({
    evaluation_context: true,
    before_after: { before_miss_km: 5.9, after_miss_km: 4.8 },
    decision_impact: { decision_error_before_pct: 22.0, decision_error_after_pct: 10.0 },
    strategies: {
      no_observation: { decision_error_rate_pct: 22.0 },
      intelligent_eig: { decision_error_rate_pct: 10.0 },
    },
  });
  assert.equal(snakeCasePayload.experimentAvailable, true);
  assert.equal(snakeCasePayload.beforeAfter.beforeMissKm, 5.9);
  assert.equal(snakeCasePayload.strategies.find((s) => s.key === "intelligent_eig")?.decisionErrorPct, 10.0);
});

test("index.html and controller wire Conjunction Decision Lab navigation & Containers cleanly", () => {
  const html = fs.readFileSync(path.resolve("frontend/index.html"), "utf8");
  for (const needle of [
    'data-view="decision-lab"',
    'id="decision-lab-workspace"',
    'id="cdl-pair-select"',
    'id="cdl-condition-select"',
    'id="cdl-svg-tooltip"',
    'id="cdl-mode-sample-btn"',
    'id="cdl-overview-container"',
    'id="cdl-encounter-container"',
    'id="cdl-strategy-container"',
    'id="cdl-improvement-container"',
    'id="cdl-researcher-container"',
    'id="investigate-in-decision-lab"',
  ]) {
    assert.ok(html.includes(needle), `Missing ${needle} in frontend/index.html`);
  }

  const css = fs.readFileSync(path.resolve("frontend/css/style.css"), "utf8");
  assert.match(css, /\.cdl-truth-toggle\[hidden\]/);
  assert.match(css, /\.cdl-pair-picker\[hidden\]/);

  // Controller state isolation & condition selector & error/loading check
  const ctrl = new ConjunctionLabController();
  ctrl.setConjunctionEvents([SAMPLE_EVENT]);
  assert.equal(ctrl.useSamplePreview, false);
  assert.equal(ctrl.backendExperimentPayload, null);
  ctrl.selectEvent(SAMPLE_EVENT);
  assert.equal(ctrl.selectedEventId, "EVT-30802-33741");
});

test("Encounter SVG omits uncertainty ellipses when sigma is missing and rejects NaN/negative inputs cleanly", () => {
  // Missing beforeSigmaKm / afterSigmaKm MUST NOT emit fabricated ellipses
  const noSigmaSvg = renderEncounterGeometrySvg({
    predictedMissKm: 4.5,
    satALabel: "A",
    satBLabel: "B",
    beforeMissKm: 6.1,
    beforeSigmaKm: null,
    afterMissKm: 4.6,
    afterSigmaKm: null,
  });
  assert.match(noSigmaSvg, /Before obs \(6\.10 km\)/);
  assert.doesNotMatch(noSigmaSvg, /<ellipse /);
  assert.match(noSigmaSvg, /1σ unavailable/);
  assert.match(noSigmaSvg, /NOT full 3D geometry/);

  // Invalid / NaN / negative miss distances return clean empty fallback instead of NaN SVG coordinates
  const badEncounter = renderEncounterGeometrySvg({ predictedMissKm: Number.NaN });
  assert.match(badEncounter, /valid predicted miss distance/);
  assert.doesNotMatch(badEncounter, /NaN/);

  const badBeforeAfter = renderBeforeAfterMissChartSvg({
    beforeMissKm: Number.NaN,
    afterMissKm: -3,
  });
  assert.match(badBeforeAfter, /Before\/after miss-distance comparison renders once/);

  const badStrategies = renderStrategyErrorChartSvg([
    { key: "no_observation", label: "No Observation", decisionErrorPct: Number.NaN },
  ]);
  assert.match(badStrategies, /No closed-loop experiment strategy metrics/);
});

test("normalizeClosedLoopPayload adapts Claude summary.json schema cleanly without inventing missing trial states", () => {
  const claudeSummaryMock = {
    meta: {
      seeds: [1000, 1024],
      trials: 200,
      conditions: { base: { budget: 2, mode: "range_only" }, pooled: { budget: 2 } },
    },
    base: {
      strategies: {
        NONE: {
          at_5_km: { error_rate: 0.275, missed_rate: 0.514, false_alert_rate: 0.135, changed_right: 0, changed_wrong: 0 },
          miss_error_km: { mean: 3.21, median: 2.25 },
          tca_error_s: { mean: 0.5, median: 0.397 },
          miss_sigma_km: { mean: 4.5, median: 4.31 },
          information_gain_nats: { mean: 0.0, median: 0.0 },
          observations: { mean: 0.0, median: 0.0 },
        },
        RANDOM: {
          at_5_km: { error_rate: 0.17, missed_rate: 0.284, false_alert_rate: 0.103, changed_right: 37, changed_wrong: 16 },
          miss_error_km: { mean: 1.61, median: 1.06 },
          tca_error_s: { mean: 0.2, median: 0.148 },
          miss_sigma_km: { mean: 1.5, median: 1.38 },
          information_gain_nats: { mean: 1.5, median: 1.5 },
          observations: { mean: 2.0, median: 2.0 },
        },
        ROUND_ROBIN: {
          at_5_km: { error_rate: 0.11, missed_rate: 0.108, false_alert_rate: 0.111, changed_right: 42, changed_wrong: 9 },
          miss_error_km: { mean: 0.84, median: 0.68 },
          tca_error_s: { mean: 0.05, median: 0.035 },
          miss_sigma_km: { mean: 1.15, median: 1.11 },
          information_gain_nats: { mean: 2.41, median: 2.4 },
          observations: { mean: 2.0, median: 2.0 },
        },
        UNCERTAINTY_ONLY: {
          at_5_km: { error_rate: 0.105, missed_rate: 0.108, false_alert_rate: 0.103, changed_right: 42, changed_wrong: 8 },
          miss_error_km: { mean: 0.84, median: 0.7 },
          tca_error_s: { mean: 0.05, median: 0.035 },
          miss_sigma_km: { mean: 1.15, median: 1.11 },
          information_gain_nats: { mean: 2.41, median: 2.4 },
          observations: { mean: 2.0, median: 2.0 },
        },
        DECISION_IMPACT: {
          at_5_km: { error_rate: 0.105, missed_rate: 0.095, false_alert_rate: 0.111, changed_right: 43, changed_wrong: 9 },
          miss_error_km: { mean: 0.89, median: 0.72 },
          tca_error_s: { mean: 0.05, median: 0.035 },
          miss_sigma_km: { mean: 1.15, median: 1.11 },
          information_gain_nats: { mean: 2.34, median: 2.3 },
          observations: { mean: 2.0, median: 2.0 },
        },
      },
    },
    pooled: {
      strategies: {
        NONE: { at_5_km: { error_rate: 0.277, missed_rate: 0.539, false_alert_rate: 0.122 }, miss_error_km: { median: 2.37 }, miss_sigma_km: { median: 4.34 }, observations: { mean: 0.0 } },
        RANDOM: { at_5_km: { error_rate: 0.191, missed_rate: 0.331, false_alert_rate: 0.108 }, miss_error_km: { median: 1.19 }, miss_sigma_km: { median: 2.01 }, observations: { mean: 1.96 } },
        ROUND_ROBIN: { at_5_km: { error_rate: 0.152, missed_rate: 0.222, false_alert_rate: 0.11 }, miss_error_km: { median: 0.80 }, miss_sigma_km: { median: 1.26 }, observations: { mean: 1.96 } },
        DECISION_IMPACT: { at_5_km: { error_rate: 0.15, missed_rate: 0.197, false_alert_rate: 0.122, changed_right: 350, changed_wrong: 97 }, miss_error_km: { median: 0.81 }, miss_sigma_km: { median: 1.26 }, observations: { mean: 1.96 } },
      },
    },
  };

  const baseNorm = normalizeClosedLoopPayload(claudeSummaryMock, { conditionKey: "base" });
  assert.equal(baseNorm.experimentAvailable, true);
  assert.deepEqual(baseNorm.availableConditions, ["base", "pooled"]);
  assert.equal(baseNorm.selectedCondition, "base");
  assert.equal(baseNorm.strategies.length, 5);
  assert.equal(Math.round(baseNorm.strategies.find((s) => s.key === "intelligent_eig").decisionErrorPct * 10) / 10, 10.5);
  assert.equal(baseNorm.beforeAfter.beforeMissKm, null);
  assert.equal(baseNorm.beforeAfter.missErrorAfterKm, 0.72);
  assert.equal(baseNorm.decisionImpact.decisionsChangedCorrectly, 43);

  const pooledHtml = renderStrategyComparisonHtml(claudeSummaryMock, { conditionKey: "pooled", error: null });
  assert.match(pooledHtml, /15\.0%/);
  assert.match(pooledHtml, /15\.2%/);

  const errHtml = renderStrategyComparisonHtml(null, { error: "HTTP 503 Unavailable" });
  assert.match(errHtml, /Closed-loop experiment load failed: HTTP 503 Unavailable/);
});

test("ConjunctionLabController handles async experiment load errors gracefully without crashing", async () => {
  const failingCtrl = new ConjunctionLabController({
    readJson: async () => {
      throw new Error("HTTP 404 Not Found");
    },
    experimentEndpoint: "/api/closed-loop/summary",
  });
  const res = await failingCtrl.loadExperiment();
  assert.equal(res, null);
  assert.equal(failingCtrl.experimentLoading, false);
  assert.equal(failingCtrl.experimentError, "HTTP 404 Not Found");
  assert.equal(failingCtrl.backendExperimentPayload, null);
});

test("normalizeClosedLoopPayload adapts the repository's live docs/evidence/closed_loop/summary.json artifact", () => {
  const summaryPath = path.resolve("docs/evidence/closed_loop/summary.json");
  const summary = JSON.parse(fs.readFileSync(summaryPath, "utf8"));
  const baseNorm = normalizeClosedLoopPayload(summary, { conditionKey: "base" });
  const pooledNorm = normalizeClosedLoopPayload(summary, { conditionKey: "pooled" });

  assert.equal(baseNorm.experimentAvailable, true);
  assert.equal(baseNorm.evaluationContext, true);
  assert.ok(baseNorm.availableConditions.includes("base"));
  assert.ok(baseNorm.availableConditions.includes("pooled"));
  assert.equal(baseNorm.strategies.length, 6);
  assert.equal(baseNorm.beforeAfter.beforeMissKm, null);
  assert.equal(baseNorm.beforeAfter.afterMissKm, null);
  assert.ok(baseNorm.strategies.every((s) => Number.isFinite(s.decisionErrorPct)));
  assert.ok(pooledNorm.strategies.every((s) => Number.isFinite(s.missErrorKm)));

  const resHtml = renderResearcherDetailsHtml(null, summary);
  assert.doesNotMatch(resHtml, /EVALUATION GROUND TRUTH/);
});

function createDecisionLabDomHarness() {
  const elements = new Map();
  const makeSelect = () => {
    let html = "";
    let optionValues = [];
    let currentValue = "";
    const listeners = new Map();
    return {
      hidden: false,
      textContent: "",
      className: "",
      dataset: {},
      classList: { toggle: () => {}, add: () => {}, remove: () => {}, contains: () => false },
      setAttribute: () => {},
      addEventListener(type, fn) { listeners.set(type, fn); },
      get options() { return optionValues.map((v) => ({ value: v })); },
      get innerHTML() { return html; },
      set innerHTML(val) {
        html = String(val ?? "");
        const matches = [...html.matchAll(/<option value="([^"]*)"([^>]*)>/g)];
        optionValues = matches.map((m) => m[1]);
        const preselected = matches.find((m) => /\bselected\b/.test(m[2]));
        currentValue = preselected ? preselected[1] : (optionValues[0] ?? "");
      },
      get value() { return currentValue; },
      set value(v) {
        const next = String(v ?? "");
        if (optionValues.includes(next)) {
          currentValue = next;
        }
      },
      triggerChange(val) {
        if (val !== undefined) this.value = val;
        listeners.get("change")?.({ target: this, currentTarget: this });
      },
    };
  };

  const makeEl = (selector) => {
    if (selector === "#cdl-pair-select" || selector === "#cdl-condition-select") {
      return makeSelect();
    }
    const listeners = new Map();
    const classes = new Set();
    let html = "";
    const el = {
      hidden: false,
      disabled: false,
      checked: false,
      textContent: "",
      value: "",
      dataset: {},
      children: [],
      classList: {
        add: (c) => classes.add(c),
        remove: (c) => classes.delete(c),
        toggle: (c, on) => (on === undefined ? (classes.has(c) ? classes.delete(c) : classes.add(c)) : (on ? classes.add(c) : classes.delete(c))),
        contains: (c) => classes.has(c),
      },
      get innerHTML() { return html; },
      set innerHTML(val) {
        html = String(val ?? "");
        if (html === "") el.children.length = 0;
      },
      setAttribute: () => {},
      querySelectorAll: () => [],
      appendChild(child) { this.children.push(child); },
      addEventListener(type, fn) { listeners.set(type, fn); },
      trigger(type, ev = {}) { listeners.get(type)?.({ target: this, currentTarget: this, preventDefault: () => {}, ...ev }); },
    };
    return el;
  };

  const documentMock = {
    querySelector(selector) {
      if (!elements.has(selector)) elements.set(selector, makeEl(selector));
      return elements.get(selector);
    },
    querySelectorAll() { return []; },
    createElement() {
      const classes = new Set();
      const listeners = new Map();
      return {
        dataset: {},
        innerHTML: "",
        textContent: "",
        classList: {
          add: (c) => classes.add(c),
          remove: (c) => classes.delete(c),
          contains: (c) => classes.has(c),
        },
        addEventListener(type, fn) { listeners.set(type, fn); },
        trigger(type) { listeners.get(type)?.({ target: this, currentTarget: this }); },
      };
    },
  };

  return { documentMock, elements };
}

function makeSyntheticEvents(count) {
  return Array.from({ length: count }, (_, idx) => {
    const n = idx + 1;
    return {
      event_id: `EVT-${n}`,
      object_a: {
        norad_cat_id: 70000 + n,
        object_name: `SAT-A-${n}`,
        object_id: `2026-001A${n}`,
      },
      object_b: {
        norad_cat_id: 80000 + n,
        object_name: `SAT-B-${n}`,
        object_id: `2026-002B${n}`,
      },
      tca_utc: "2026-12-25T06:00:00Z",
      miss_distance_km: Number((0.1 + n * 0.05).toFixed(3)),
      relative_velocity_km_s: 12.5,
      risk_band: n <= 10 ? "PROTOTYPE_HIGH_ALERT" : "PROTOTYPE_MEDIUM_ALERT",
    };
  });
}

test("Conjunction Decision Lab selector aligns with 100-event dashboard limit and stays synced on boundaries 80, 81, 91, 100", () => {
  assert.equal(CDL_PAIR_LIMIT, 100);
  const { documentMock } = createDecisionLabDomHarness();
  const prevDoc = globalThis.document;
  globalThis.document = documentMock;
  try {
    const events120 = makeSyntheticEvents(120);
    const ctrl = new ConjunctionLabController();
    ctrl.bindEvents();
    ctrl.setConjunctionEvents({ events: events120 });

    const sel = documentMock.querySelector("#cdl-pair-select");
    const overview = documentMock.querySelector("#cdl-overview-container");
    assert.equal(sel.options.length, 100);
    assert.equal(sel.value, "EVT-1");

    for (const oneBasedIndex of [80, 81, 91, 100]) {
      const targetEvent = events120[oneBasedIndex - 1];
      ctrl.selectEvent(targetEvent);
      assert.equal(ctrl.selectedEventId, `EVT-${oneBasedIndex}`);
      assert.equal(sel.value, `EVT-${oneBasedIndex}`);
      assert.ok(sel.options.some((o) => o.value === `EVT-${oneBasedIndex}`));
      assert.match(overview.innerHTML, new RegExp(`NORAD <strong>${70000 + oneBasedIndex}</strong>`));
    }

    // Even if Dashboard filter exposes event #105 (> 100), selecting it still keeps dropdown synchronized
    ctrl.selectEvent(events120[104]);
    assert.equal(ctrl.selectedEventId, "EVT-105");
    assert.equal(sel.value, "EVT-105");
    assert.ok(sel.options.some((o) => o.value === "EVT-105"));
    assert.match(overview.innerHTML, /NORAD <strong>70105<\/strong>/);

    // Fewer than 100 events: lists exact count and resets stale selection cleanly
    const events12 = makeSyntheticEvents(12);
    ctrl.setConjunctionEvents({ events: events12 });
    assert.equal(sel.options.length, 12);
    assert.equal(ctrl.selectedEventId, "EVT-1");
    assert.equal(sel.value, "EVT-1");

    // Integrated Dashboard -> ConjunctionLab flow (row 91 clicked in Dashboard opens synchronized Lab)
    const dashboard = new Dashboard({ highlightObjects: () => {}, showTrajectory: () => {} });
    const syncedLab = new ConjunctionLabController();
    dashboard.bindEvents();
    syncedLab.bindEvents();
    dashboard.onSelectableEventsChange = (selectable) => syncedLab.setConjunctionEvents(selectable);
    dashboard.onOpenDecisionLab = (ev) => {
      if (ev) syncedLab.selectEvent(ev);
    };
    dashboard.setData([], { results: [] }, { events: events120 });

    const rows = documentMock.querySelector("#events-body").children;
    assert.equal(rows.length, 100);
    assert.equal(sel.options.length, 100);
    rows[90].trigger("click"); // 0-indexed row 90 === event 91
    documentMock.querySelector("#investigate-in-decision-lab").trigger("click");
    assert.equal(syncedLab.selectedEventId, "EVT-91");
    assert.equal(sel.value, "EVT-91");
    assert.match(overview.innerHTML, /NORAD <strong>70091<\/strong>/);
  } finally {
    globalThis.document = prevDoc;
  }
});

test("SVG charts handle extreme finite uncertainty values without emitting Infinity or NaN", () => {
  const encounterSvg = renderEncounterGeometrySvg({
    predictedMissKm: 4.5,
    satALabel: "SAT A",
    satBLabel: "SAT B",
    beforeMissKm: 5.0,
    beforeSigmaKm: 1e308,
    afterMissKm: 4.2,
    afterSigmaKm: 1e308,
  });
  assert.match(encounterSvg, /<circle /);
  assert.doesNotMatch(encounterSvg, /Infinity|NaN/);

  const beforeAfterSvg = renderBeforeAfterMissChartSvg({
    beforeMissKm: 5.0,
    beforeSigmaKm: 1e308,
    afterMissKm: 4.2,
    afterSigmaKm: 0.4,
    thresholdKm: 5.0,
  });
  assert.match(beforeAfterSvg, /Before Obs/);
  assert.doesNotMatch(beforeAfterSvg, /Infinity|NaN/);

  const strategySvg = renderStrategyErrorChartSvg([
    { key: "no_observation", label: "No Observation", decisionErrorPct: 1e308 },
    { key: "intelligent_eig", label: "Intelligent EIG Retasking", decisionErrorPct: 10.5 },
  ]);
  assert.match(strategySvg, /Intelligent EIG Retasking/);
  assert.doesNotMatch(strategySvg, /Infinity|NaN/);
});
