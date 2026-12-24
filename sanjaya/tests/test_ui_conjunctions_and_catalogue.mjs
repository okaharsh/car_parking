import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

import { Dashboard } from "../frontend/js/dashboard.js";
import {
  filterAndSortConjunctionEvents,
  formatN2YOComparisonSummary,
} from "../frontend/js/retasking_helpers.js";

const SAMPLE_EVENTS = [
  {
    object_a: { object_name: "COSMOS 1408 DEB", norad_cat_id: 50001, object_id: "1982-092AA" },
    object_b: { object_name: "STARLINK-1234", norad_cat_id: 45123, object_id: "2020-012B" },
    tca_utc: "2026-12-24T12:30:00Z",
    miss_distance_km: 3.45,
    relative_velocity_km_s: 11.2,
    risk_band: "PROTOTYPE_MEDIUM_ALERT",
    retasking_supported: false,
  },
  {
    object_a: { object_name: "FENGYUN 1C DEB", norad_cat_id: 30802, object_id: "1999-025BS" },
    object_b: { object_name: "IRIDIUM 33 DEB", norad_cat_id: 33741, object_id: "1997-051C" },
    tca_utc: "2026-12-24T10:15:00Z",
    miss_distance_km: 0.62,
    relative_velocity_km_s: 14.8,
    risk_band: "PROTOTYPE_HIGH_ALERT",
    retasking_supported: true,
  },
  {
    object_a: { object_name: "SL-16 R/B", norad_cat_id: 22566, object_id: "1993-016B" },
    object_b: { object_name: "ENVISAT", norad_cat_id: 27386, object_id: "2002-009A" },
    tca_utc: "2026-12-24T11:00:00Z",
    miss_distance_km: 8.15,
    relative_velocity_km_s: 15.9,
    risk_band: "PROTOTYPE_LOW_ALERT",
    retasking_supported: false,
  },
  {
    object_a: { object_name: "NO-MISS OBJ", norad_cat_id: 99001, object_id: "2025-001A" },
    object_b: { object_name: "OTHER OBJ", norad_cat_id: 99002, object_id: "2025-002A" },
    tca_utc: "not-a-date",
    miss_distance_km: null,
    relative_velocity_km_s: null,
    risk_band: "PROTOTYPE_MONITOR",
    retasking_supported: false,
  },
];

test("filterAndSortConjunctionEvents handles non-arrays and never mutates input", () => {
  assert.deepEqual(filterAndSortConjunctionEvents(null), []);
  assert.deepEqual(filterAndSortConjunctionEvents(undefined), []);

  const snapshot = JSON.stringify(SAMPLE_EVENTS);
  const sorted = filterAndSortConjunctionEvents(SAMPLE_EVENTS, { sortBy: "tca" });
  assert.equal(JSON.stringify(SAMPLE_EVENTS), snapshot);
  assert.equal(sorted.length, 4);
  assert.equal(sorted[0].object_a.norad_cat_id, 30802);
  assert.equal(sorted[1].object_a.norad_cat_id, 22566);
  assert.equal(sorted[2].object_a.norad_cat_id, 50001);
  assert.equal(sorted[3].object_a.norad_cat_id, 99001);
});

test("filterAndSortConjunctionEvents filters by band, retaskingOnly, and search", () => {
  const high = filterAndSortConjunctionEvents(SAMPLE_EVENTS, { band: "HIGH" });
  assert.deepEqual(high.map((e) => e.object_a.norad_cat_id), [30802]);

  const medium = filterAndSortConjunctionEvents(SAMPLE_EVENTS, { band: "medium" });
  assert.deepEqual(medium.map((e) => e.object_a.norad_cat_id), [50001]);

  const low = filterAndSortConjunctionEvents(SAMPLE_EVENTS, { band: "low" });
  assert.deepEqual(low.map((e) => e.object_a.norad_cat_id), [22566]);

  const retaskingFlag = filterAndSortConjunctionEvents(SAMPLE_EVENTS, { retaskingOnly: true });
  assert.deepEqual(retaskingFlag.map((e) => e.object_a.norad_cat_id), [30802]);

  const retaskingBand = filterAndSortConjunctionEvents(SAMPLE_EVENTS, { band: "retasking" });
  assert.deepEqual(retaskingBand.map((e) => e.object_a.norad_cat_id), [30802]);

  const byName = filterAndSortConjunctionEvents(SAMPLE_EVENTS, { search: "starlink" });
  assert.deepEqual(byName.map((e) => e.object_a.norad_cat_id), [50001]);

  const byNorad = filterAndSortConjunctionEvents(SAMPLE_EVENTS, { search: "33741" });
  assert.deepEqual(byNorad.map((e) => e.object_a.norad_cat_id), [30802]);

  const byCospar = filterAndSortConjunctionEvents(SAMPLE_EVENTS, { search: "2002-009a" });
  assert.deepEqual(byCospar.map((e) => e.object_a.norad_cat_id), [22566]);
});

test("filterAndSortConjunctionEvents sorts by miss ascending and velocity descending with null safety", () => {
  const byMiss = filterAndSortConjunctionEvents(SAMPLE_EVENTS, { sortBy: "miss" });
  assert.deepEqual(byMiss.map((e) => e.object_a.norad_cat_id), [30802, 50001, 22566, 99001]);

  const byVel = filterAndSortConjunctionEvents(SAMPLE_EVENTS, { sortBy: "velocity" });
  assert.deepEqual(byVel.map((e) => e.object_a.norad_cat_id), [22566, 30802, 50001, 99001]);
});

test("formatN2YOComparisonSummary formats live N2YO positions and unavailable reasons honestly", () => {
  const unconfigured = formatN2YOComparisonSummary({
    available: false,
    source: "n2yo",
    reason: "N2YO_API_KEY not configured on backend",
  });
  assert.match(unconfigured, /EXTERNAL N2YO: NOT CONFIGURED/);
  assert.match(unconfigured, /N2YO_API_KEY not configured on backend/);

  const budget = formatN2YOComparisonSummary({
    available: false,
    source: "n2yo",
    reason: "N2YO hourly safety budget reached",
  });
  assert.match(budget, /EXTERNAL N2YO: Unavailable/);
  assert.match(budget, /hourly safety budget reached/);

  const empty = formatN2YOComparisonSummary(null);
  assert.match(empty, /NOT CONFIGURED/);

  const live = formatN2YOComparisonSummary(
    {
      available: true,
      source: "n2yo",
      norad_cat_id: 25544,
      timestamp_utc: "2026-12-24T09:15:30Z",
      geodetic: { lat_deg: -12.345, lon_deg: 76.891, alt_km: 419.44 },
    },
    { propagations: { current_utc: { timestamp: "2026-12-24T09:15:29Z" } } },
  );
  assert.match(live, /EXTERNAL N2YO:/);
  assert.match(live, /-12\.35°/);
  assert.match(live, /76\.89°/);
  assert.match(live, /419\.4 km/);
  assert.match(live, /2026-12-24 09:15:30 UTC/);
  assert.match(live, /SGP4 ref @ 2026-12-24 09:15:29 UTC/);
});

test("index.html includes conjunction controls, N2YO cross-check, and preserves required IDs", () => {
  const html = fs.readFileSync(path.resolve("frontend/index.html"), "utf8");
  for (const id of [
    "conjunction-controls",
    "events-band-filter",
    "events-sort-by",
    "events-search",
    "events-export-csv-btn",
    "events-export-json-btn",
    "events-export-status",
    "n2yo-compare-btn",
    "n2yo-compare-result",
    "object-search",
    "object-list",
    "selected-content",
    "events-body",
    "events-scope",
    "event-detail",
    "open-retasking-demo",
    "investigate-in-retasking",
    "refresh-data",
    "guided-demo-toggle",
    "demo-mode-badge",
  ]) {
    assert.ok(html.includes(`id="${id}"`), `Missing #${id} in frontend/index.html`);
  }

  for (const val of ['value="all"', 'value="high"', 'value="medium"', 'value="low"', 'value="retasking"']) {
    assert.ok(html.includes(val), `Missing band option ${val}`);
  }
  for (const val of ['value="miss"', 'value="tca"', 'value="velocity"']) {
    assert.ok(html.includes(val), `Missing sort option ${val}`);
  }
  assert.match(html, /id="events-export-status"[^>]*hidden/);
  assert.match(html, /<option value="low">Low \(5–10 km\)<\/option>/);
  assert.doesNotMatch(html, /<option value="low">Low \(5–25 km\)<\/option>/);
});

function createDashboardTestDom(omitOptional = false) {
  const elements = new Map();
  const makeEl = () => {
    const classes = new Set();
    const listeners = new Map();
    let html = "";
    const el = {
      hidden: false,
      disabled: false,
      textContent: "",
      get innerHTML() { return html; },
      set innerHTML(val) {
        html = String(val ?? "");
        if (html === "") el.children.length = 0;
      },
      className: "",
      title: "",
      value: "",
      dataset: {},
      children: [],
      classList: {
        add: (c) => classes.add(c),
        remove: (c) => classes.delete(c),
        toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)),
        contains: (c) => classes.has(c),
      },
      setAttribute: () => {},
      querySelectorAll: () => [],
      replaceChildren: () => { el.children.length = 0; },
      appendChild(child) { this.children.push(child); },
      addEventListener(type, fn) { listeners.set(type, fn); },
      trigger(type, event = {}) {
        const fn = listeners.get(type);
        if (fn) fn({ currentTarget: this, target: this, preventDefault: () => {}, ...event });
      },
    };
    return el;
  };

  const optionalIds = new Set([
    "#events-band-filter",
    "#events-sort-by",
    "#events-search",
    "#events-export-csv-btn",
    "#events-export-json-btn",
    "#events-export-status",
    "#n2yo-compare-btn",
    "#n2yo-compare-result",
  ]);

  const get = (selector) => {
    if (omitOptional && optionalIds.has(selector)) return null;
    if (!elements.has(selector)) elements.set(selector, makeEl());
    return elements.get(selector);
  };

  const prevDoc = globalThis.document;
  globalThis.document = {
    querySelector: get,
    querySelectorAll: () => [],
    createElement: () => makeEl(),
  };

  return {
    get,
    restore: () => {
      globalThis.document = prevDoc;
    },
  };
}

test("Dashboard bindEvents tolerates omitted optional DOM controls", () => {
  const { restore } = createDashboardTestDom(true);
  try {
    const dashboard = new Dashboard({
      showTrajectory: () => {},
      highlightObjects: () => {},
      zoom: () => {},
      resetView: () => {},
      setOrbitVisible: () => {},
      setPredictionWindow: () => {},
      setShowAllLabels: () => {},
    });
    dashboard.bindEvents();
    dashboard.setData([], { results: [] }, { events: SAMPLE_EVENTS.slice(0, 2) });
    assert.equal(dashboard.eventsData.events.length, 2);
  } finally {
    restore();
  }
});

test("Dashboard filters, sorts, exports conjunctions, and guards offline/error exports without wiping rows", async () => {
  const { get, restore } = createDashboardTestDom(false);
  const prevFetch = globalThis.fetch;
  try {
    const dashboard = new Dashboard({
      showTrajectory: () => {},
      highlightObjects: () => {},
      zoom: () => {},
      resetView: () => {},
      setOrbitVisible: () => {},
      setPredictionWindow: () => {},
      setShowAllLabels: () => {},
    });
    dashboard.bindEvents();

    const metadata = {
      screening_scope: "FULL_CATALOGUE",
      objects_screened: 2120,
      window_start_utc: "2026-12-24T10:00:00Z",
      window_end_utc: "2026-12-24T14:00:00Z",
      event_count: 3,
      co_flying_filtered_count: 2,
    };
    dashboard.setData([], { results: [] }, { metadata, events: SAMPLE_EVENTS.slice(0, 3) });

    assert.equal(get("#events-count").textContent, "3");
    assert.equal(get("#events-body").children.length, 3);
    assert.equal(get("#events-export-csv-btn").disabled, false);

    // Filter by band = high
    get("#events-band-filter").value = "high";
    get("#events-band-filter").trigger("change");
    assert.equal(get("#events-count").textContent, "1/3");
    assert.equal(get("#events-body").children.length, 1);
    assert.match(get("#events-scope").textContent, /Filtered view: 1 of 3/);

    const calls = [];
    globalThis.fetch = async (url) => {
      calls.push(url);
      if (calls.length === 1) {
        return { ok: true, status: 200, text: async () => "object_a,object_b\n30802,33741\n" };
      }
      return { ok: false, status: 500, text: async () => JSON.stringify({ error: "Export failure" }) };
    };

    const csvOut = await dashboard.exportConjunctions("csv");
    assert.match(csvOut, /30802,33741/);
    assert.equal(calls[0], "/api/conjunctions/export?format=csv&band=high");
    assert.equal(get("#events-export-status").hidden, false);
    assert.match(get("#events-export-status").textContent, /sanjaya_conjunctions_high\.csv/);

    // HTTP error preserves rendered rows and surfaces status
    const failed = await dashboard.exportConjunctions("json");
    assert.equal(failed, null);
    assert.equal(calls[1], "/api/conjunctions/export?format=json&band=high");
    assert.match(get("#events-export-status").textContent, /Export failure/);
    assert.equal(get("#events-body").children.length, 1);

    // Offline / static mode disables export buttons
    dashboard.setBackendAvailable(false);
    assert.equal(get("#events-export-csv-btn").disabled, true);
    assert.equal(get("#events-export-json-btn").disabled, true);
    const offline = await dashboard.exportConjunctions("csv");
    assert.equal(offline, null);
    assert.equal(calls.length, 2);
  } finally {
    globalThis.fetch = prevFetch;
    restore();
  }
});

test("Dashboard N2YO cross-check respects configured state, fetches only on click, and resets on selectObject", async () => {
  const { get, restore } = createDashboardTestDom(false);
  const prevFetch = globalThis.fetch;
  try {
    const dashboard = new Dashboard({
      showTrajectory: () => {},
      highlightObjects: () => {},
    });
    dashboard.catalogue = [
      { NORAD_CAT_ID: 25544, OBJECT_NAME: "ISS (ZARYA)", OBJECT_ID: "1998-067A", EPOCH: "2026-12-24T08:00:00Z" },
      { NORAD_CAT_ID: 30802, OBJECT_NAME: "FENGYUN 1C DEB", OBJECT_ID: "1999-025BS", EPOCH: "2026-12-24T08:00:00Z" },
    ];

    let fetchCount = 0;
    let lastUrl = null;
    globalThis.fetch = async (url) => {
      fetchCount += 1;
      lastUrl = url;
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({
          available: true,
          source: "n2yo",
          norad_cat_id: 25544,
          timestamp_utc: "2026-12-24T09:00:00Z",
          geodetic: { lat_deg: 21.5, lon_deg: -44.2, alt_km: 418.7 },
        }),
      };
    };

    // Unconfigured: button disabled, clicking/invoking does not call fetch
    dashboard.setFreshness({
      orbital_element_epoch: { latest: "2026-12-24T08:00:00Z", latest_age_hours: 1.0 },
      sources: { n2yo: { configured: false } },
    });
    dashboard.selectObject(25544);
    assert.equal(get("#n2yo-compare-btn").disabled, true);
    assert.match(get("#n2yo-compare-btn").title, /not configured/i);
    assert.equal(get("#n2yo-compare-result").textContent, "NOT CONFIGURED");

    await dashboard.compareSelectedWithN2YO();
    assert.equal(fetchCount, 0);

    // Configured: button enabled, selecting object resets result, clicking fetches once
    dashboard.setFreshness({
      orbital_element_epoch: { latest: "2026-12-24T08:00:00Z", latest_age_hours: 1.0 },
      sources: { n2yo: { configured: true } },
    });
    assert.equal(get("#n2yo-compare-btn").disabled, false);
    assert.equal(get("#n2yo-compare-result").hidden, true);
    assert.equal(fetchCount, 0);

    await dashboard.compareSelectedWithN2YO();
    assert.equal(fetchCount, 1);
    assert.equal(lastUrl, "/api/compare/n2yo?norad_id=25544");
    assert.equal(get("#n2yo-compare-result").hidden, false);
    assert.match(get("#n2yo-compare-result").textContent, /EXTERNAL N2YO: Lat 21\.50°, Lon -44\.20°, Alt 418\.7 km/);

    // Selecting a new object resets #n2yo-compare-result
    dashboard.selectObject(30802);
    assert.equal(get("#n2yo-compare-result").hidden, true);
    assert.equal(get("#n2yo-compare-result").textContent, "");

    // Low-alert explanation cites actual 10 km screening threshold instead of 25 km radius
    dashboard.setData([], { results: [] }, { metadata: { miss_threshold_km: 10 }, events: SAMPLE_EVENTS });
    dashboard.selectEvent(SAMPLE_EVENTS[2], { classList: { add: () => {} } });
    assert.match(get("#event-alert-why").textContent, /10 km screening threshold/);
    assert.doesNotMatch(get("#event-alert-why").textContent, /25 km screening radius/);
  } finally {
    globalThis.fetch = prevFetch;
    restore();
  }
});
