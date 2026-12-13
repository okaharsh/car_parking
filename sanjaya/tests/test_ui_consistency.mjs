import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

import { Dashboard } from "../frontend/js/dashboard.js";
import { GUIDED_STEPS, GuidedTourController } from "../frontend/js/guided_tour.js";
import { describeStationVisibility } from "../frontend/js/retasking_helpers.js";

const html = fs.readFileSync(path.resolve("frontend/index.html"), "utf8");

function fakeDom() {
  const elements = new Map();
  const element = () => {
    const classes = new Set();
    return {
      hidden: false,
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
      setAttribute: () => {},
      querySelectorAll: () => [],
      replaceChildren: () => {},
      appendChild: () => {},
    };
  };
  const get = (selector) => {
    if (!elements.has(selector)) elements.set(selector, element());
    return elements.get(selector);
  };
  globalThis.document = { querySelector: get, querySelectorAll: () => [], createElement: element };
  return get;
}

function dashboardWithObjects() {
  const get = fakeDom();
  const highlights = [];
  const dashboard = new Dashboard({
    showTrajectory: () => {},
    highlightObjects: (ids) => highlights.push(ids),
  });
  const hoursAgo = (h) => new Date(Date.now() - h * 3600000).toISOString();
  dashboard.catalogue = [{ NORAD_CAT_ID: 1, OBJECT_NAME: "OLDER", EPOCH: hoursAgo(44.5) }];
  const freshness = { orbital_element_epoch: { latest: hoursAgo(31.6), latest_age_hours: 31.6 } };
  return { get, dashboard, highlights, freshness };
}

test("globe strip shows the selected object's element epoch and age, also after a freshness update", () => {
  const { get, dashboard, freshness } = dashboardWithObjects();
  dashboard.setFreshness(freshness);
  dashboard.selectObject(1);

  for (const moment of ["on selection", "after the periodic freshness update"]) {
    assert.equal(get("#globe-freshness").textContent, "Elem age 44.5h", moment);
    assert.match(get("#selected-object-freshness").textContent, /44\.5h/, moment);
    assert.equal(get("#globe-epoch").textContent, `Epoch ${get("#selected-epoch").textContent}`, moment);
    dashboard.setFreshness(freshness);
  }
});

test("with nothing selected the globe strip says it is showing the newest element", () => {
  const { get, dashboard, freshness } = dashboardWithObjects();
  dashboard.setFreshness(freshness);
  assert.match(get("#globe-epoch").textContent, /^Newest epoch /);
  assert.equal(get("#globe-freshness").textContent, "Elem age 31.6h");
  assert.match(html, /<dt>NEWEST ELEMENT EPOCH<\/dt>/);
});

test("navigating, including back to Home, closes the alert box and its globe highlight", () => {
  const { get, dashboard, highlights } = dashboardWithObjects();
  const event = {
    object_a: { norad_cat_id: 1, object_name: "A" },
    object_b: { norad_cat_id: 2, object_name: "B" },
    risk_band: "PROTOTYPE_LOW_ALERT",
  };
  for (const [from, to] of [["conjunctions", "operational"], ["operational", "operational"]]) {
    dashboard.setActiveView(from);
    dashboard.selectEvent(event, get("row"));
    assert.equal(get("#event-detail").hidden, false);

    dashboard.setActiveView(to);
    assert.equal(get("#event-detail").hidden, true);
    assert.equal(dashboard.selectedEventIds, null);
    assert.deepEqual(highlights.at(-1), []);
  }
});

const visible = (norad, eligible = true) => ({ norad_id: norad, eligible, nominal_visible: eligible });
const recommendation = (extra) => ({
  policy: "DECISION_IMPACT",
  budget_remaining: 3,
  visibility_available: true,
  visibility: { object_a: visible(30802), object_b: visible(33741) },
  ...extra,
});

test("station panel lists as eligible only what can still be scheduled", () => {
  const open = describeStationVisibility(recommendation({}));
  assert.equal(open.badges.object_a.text, "ELIGIBLE");
  assert.match(open.note, /Eligible: 30802, 33741\./);

  const spent = describeStationVisibility(recommendation({ budget_remaining: 0 }));
  assert.equal(spent.badges.object_a.text, "VISIBLE · NO BUDGET");
  assert.equal(spent.badges.object_b.text, "VISIBLE · NO BUDGET");
  assert.match(spent.note, /Observation budget exhausted/);
  assert.match(spent.note, /Eligible: none/);

  const catalogueOnly = describeStationVisibility(recommendation({ policy: "CATALOGUE_ONLY" }));
  assert.equal(catalogueOnly.badges.object_a.text, "VISIBLE · NOT TASKED");
  assert.match(catalogueOnly.note, /schedules no observations/);

  const slewing = describeStationVisibility(recommendation({ cooldown_slots_remaining: 1 }));
  assert.equal(slewing.badges.object_a.text, "VISIBLE · SLEWING");

  const low = describeStationVisibility(recommendation({
    budget_remaining: 0,
    visibility: { object_a: visible(30802), object_b: visible(33741, false) },
  }));
  assert.equal(low.badges.object_b.text, "BELOW MASK");
});

test("the demo card moves left on steps whose content sits on the right", () => {
  const get = fakeDom();
  const tour = new GuidedTourController({ activeView: "operational", setActiveView() {} });
  tour.start();

  const left = [];
  for (let step = 1; step <= GUIDED_STEPS.length; step += 1) {
    if (step > 1) tour.next();
    if (get("#guided-tour-dock").classList.contains("dock-left")) left.push(step);
  }
  assert.deepEqual(left, [3, 5, 6, 7, 8, 9]);
  assert.match(fs.readFileSync(path.resolve("frontend/css/style.css"), "utf8"), /\.guided-tour-dock\.dock-left\s*\{/);
});

test("retasking step labels appear on screen in the order the Guided Demo visits them", () => {
  const onScreen = [...html.matchAll(/class="step-tag">STEP (\w+)</g)].map((m) => m[1]);
  assert.deepEqual(onScreen, ["1", "2", "3", "4A", "4B", "5", "6", "7A", "7B"]);

  const positions = GUIDED_STEPS.filter((s) => s.view === "retasking").map((s) => {
    const name = s.highlightSelector.slice(1);
    return html.search(new RegExp(s.highlightSelector.startsWith("#") ? `id="${name}"` : `class="${name}[ "]`));
  });
  assert.deepEqual(positions, [...positions].sort((a, b) => a - b));
  assert.doesNotMatch(JSON.stringify(GUIDED_STEPS), /below or in the control bar/);
});
