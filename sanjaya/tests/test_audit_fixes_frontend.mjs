import assert from "node:assert/strict";
import test from "node:test";

import { RetaskingController } from "../frontend/js/retasking.js";
import { buildUnifiedRetaskingModel } from "../frontend/js/retasking_state.js";

function stubDom(values = {}) {
  const els = new Map(Object.entries(values).map(([k, v]) => [k, { value: v, innerHTML: "" }]));
  const prev = globalThis.document;
  globalThis.document = {
    querySelector: (s) => els.get(s) || null,
    querySelectorAll: () => [],
  };
  return { els, restore: () => { globalThis.document = prev; } };
}

test("policy chart plots each policy's sigma-miss, not zero", () => {
  const dom = stubDom({ "#rt-impact-policy-chart": "", "#rt-targets-unified-body": "" });
  try {
    const ctrl = new RetaskingController(null);
    ctrl.comparison = {
      policies: {
        CATALOGUE_ONLY: { sigma_miss_tca_km: 4.998 },
        ROUND_ROBIN: { sigma_miss_tca_km: 1.527 },
      },
    };
    ctrl._renderPhase5PlannerPanel();
    const html = dom.els.get("#rt-impact-policy-chart").innerHTML;
    assert.match(html, /4\.998/);
    assert.match(html, /1\.527/);
  } finally {
    dom.restore();
  }
});

test("utilisation divides by the budget the schedule was planned with", () => {
  const schedule = Array.from({ length: 8 }, (_, i) => ({ opportunity_id: `o${i}`, status: "SCHEDULED" }));
  const model = buildUnifiedRetaskingModel({
    state: { session_config: { max_observations: 6 } },
    plannerSchedule: { schedule, sensors_status: [{ sensor_id: "S" }], global_max_observations: 8 },
  });
  assert.equal(model.overviewMetrics.observationBudget, 8);
});

test("the first schedule load sends the budget shown in the planner control", async () => {
  const dom = stubDom({ "#rt-plan-budget": "6" });
  const origFetch = globalThis.fetch;
  let body = null;
  globalThis.fetch = async (_url, opts) => {
    body = JSON.parse(opts.body);
    return { ok: true, status: 200, json: async () => ({ schedule: [] }), text: async () => "{\"schedule\":[]}" };
  };
  try {
    await new RetaskingController(null).loadPhase5Schedule({ silent: true });
    assert.deepEqual(body, { reset_locked: false, global_max_observations: 6 });
  } finally {
    globalThis.fetch = origFetch;
    dom.restore();
  }
});

test("Live Data states the same freshness limits as the rest of the app", async () => {
  const fs = await import("node:fs");
  const text = fs.readFileSync("frontend/js/live_catalogue.js", "utf8")
    + fs.readFileSync("frontend/index.html", "utf8");
  assert.doesNotMatch(text, /<=12h|&lt;=12h|12-24h|12–24h|12h–24h|>12h|>24h|&gt;24h|within 12h/);
  assert.match(text, /Fresh \(<24h\)/);
  assert.match(text, /Stale \(>=48h\)/);
});

test("tour titles carry one step number only, and narrated distances say how many observations they need", async () => {
  const { GUIDED_STEPS } = await import("../frontend/js/guided_tour.js");
  for (const step of GUIDED_STEPS) assert.doesNotMatch(step.title, /Steps? \d/);
  assert.match(GUIDED_STEPS.at(-1).why, /after six observations.*22\.49 km/);
});

test("the tour tells the layout which side to keep clear for its card", async () => {
  const { GuidedTourController, GUIDED_STEPS } = await import("../frontend/js/guided_tour.js");
  const attrs = new Map();
  const shell = { setAttribute: (k, v) => attrs.set(k, v), removeAttribute: (k) => attrs.delete(k) };
  const el = () => ({ hidden: false, textContent: "", classList: { add() {}, remove() {} } });
  const prev = globalThis.document;
  const els = new Map([[".app-shell", shell]]);
  globalThis.document = {
    querySelector: (s) => {
      if (!els.has(s)) els.set(s, s.startsWith("#tour") || s === "#guided-tour-dock" ? el() : null);
      return els.get(s);
    },
    querySelectorAll: () => [],
  };
  try {
    const tour = new GuidedTourController({ activeView: "", setActiveView() {} });
    tour.start();
    assert.equal(attrs.get("data-demo-dock"), "right");
    tour.stepIndex = GUIDED_STEPS.findIndex((s) => s.dock === "left");
    tour.render();
    assert.equal(attrs.get("data-demo-dock"), "left");
    tour.close();
    assert.equal(attrs.has("data-demo-dock"), false);
  } finally {
    globalThis.document = prev;
  }
});
