import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

import { Dashboard, describeScreeningScope } from "../frontend/js/dashboard.js";
import {
  classifyConjunctionEventTemporal,
  filterAndSortConjunctionEvents,
} from "../frontend/js/retasking_helpers.js";

function createMinimalWatchDom(initialTemporal = "upcoming") {
  const elements = new Map();
  const makeEl = (initialVal = "") => {
    const classes = new Set();
    const listeners = new Map();
    let html = "";
    const el = {
      hidden: false,
      disabled: false,
      textContent: "",
      get innerHTML() {
        return html;
      },
      set innerHTML(val) {
        html = String(val ?? "");
        if (html === "") el.children.length = 0;
      },
      className: "",
      title: "",
      value: initialVal,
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
      replaceChildren: () => {
        el.children.length = 0;
      },
      appendChild(child) {
        this.children.push(child);
      },
      addEventListener(type, fn) {
        listeners.set(type, fn);
      },
      trigger(type, event = {}) {
        const fn = listeners.get(type);
        if (fn) fn({ currentTarget: this, target: this, preventDefault: () => {}, ...event });
      },
    };
    return el;
  };

  elements.set("#events-temporal-filter", makeEl(initialTemporal));
  elements.set("#events-band-filter", makeEl("all"));
  elements.set("#events-sort-by", makeEl("miss"));
  elements.set("#events-search", makeEl(""));

  const get = (selector) => {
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

test("classifyConjunctionEventTemporal enforces strict TCA > reference UTC and detects date rollover & stale OMM", () => {
  const refMs = Date.parse("2026-12-26T23:59:59Z");
  const past = classifyConjunctionEventTemporal(
    {
      tca_utc: "2026-12-26T23:59:58Z",
      object_a: { epoch: "2026-12-26T18:00:00Z" },
      object_b: { epoch: "2026-12-26T18:00:00Z" },
    },
    refMs,
  );
  assert.equal(past.isUpcoming, false);
  assert.equal(past.status, "HISTORICAL");
  assert.equal(past.elementsStale, false);

  const exactEq = classifyConjunctionEventTemporal({ tca_utc: "2026-12-26T23:59:59Z" }, refMs);
  assert.equal(exactEq.isUpcoming, false);
  assert.equal(exactEq.status, "HISTORICAL");

  const nextDay = classifyConjunctionEventTemporal(
    {
      tca_utc: "2026-12-27T00:00:00", // naive UTC across midnight rollover
      object_a: { epoch: "2026-12-24T00:00:00Z" }, // >48h -> STALE
      object_b: { epoch: "2026-12-26T20:00:00Z" },
    },
    refMs,
  );
  assert.equal(nextDay.isUpcoming, true);
  assert.equal(nextDay.status, "UPCOMING");
  assert.equal(nextDay.elementsFreshness, "STALE");
  assert.equal(nextDay.elementsStale, true);
});

test("filterAndSortConjunctionEvents separates upcoming from historical crossings cleanly", () => {
  const nowMs = Date.parse("2026-12-26T13:37:59Z");
  const mixed = [
    { object_a: { norad_cat_id: 1 }, object_b: { norad_cat_id: 2 }, tca_utc: "2026-12-26T10:47:00Z", miss_distance_km: 0.3, risk_band: "PROTOTYPE_HIGH_ALERT" },
    { object_a: { norad_cat_id: 3 }, object_b: { norad_cat_id: 4 }, tca_utc: "2026-12-26T13:37:59Z", miss_distance_km: 0.4, risk_band: "PROTOTYPE_HIGH_ALERT" },
    { object_a: { norad_cat_id: 5 }, object_b: { norad_cat_id: 6 }, tca_utc: "2026-12-26T13:55:00Z", miss_distance_km: 1.8, risk_band: "PROTOTYPE_MEDIUM_ALERT" },
  ];

  const upcoming = filterAndSortConjunctionEvents(mixed, { temporal: "upcoming", nowMs });
  assert.deepEqual(upcoming.map((e) => e.object_a.norad_cat_id), [5]);

  const historical = filterAndSortConjunctionEvents(mixed, { temporal: "historical", nowMs });
  assert.deepEqual(historical.map((e) => e.object_a.norad_cat_id), [1, 3]);
});

test("Dashboard displays upcoming vs historical badges, stale-OMM confidence notes, and drops elapsed alerts on tick", () => {
  const { get, restore } = createMinimalWatchDom("upcoming");
  try {
    const html = fs.readFileSync(path.resolve("frontend/index.html"), "utf8");
    assert.match(html, /id="events-temporal-filter"/);
    assert.match(html, /<option value="upcoming" selected>/);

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

    const refNowMs = Date.parse("2026-12-26T13:37:59Z");
    dashboard._currentReferenceMs = () => refNowMs;

    const staleEpoch = "2026-12-22T00:00:00Z";
    const eventsData = {
      metadata: {
        screening_scope: "FULL_CATALOGUE",
        objects_screened: 3152,
        window_start_utc: "2026-12-26T10:02:38Z",
        window_end_utc: "2026-12-26T14:02:38Z",
        event_count: 3,
        co_flying_filtered_count: 10,
      },
      events: [
        {
          object_a: { object_name: "DEB A", norad_cat_id: 111, object_id: "1999-025A", epoch: staleEpoch },
          object_b: { object_name: "DEB B", norad_cat_id: 222, object_id: "1999-025B", epoch: staleEpoch },
          tca_utc: "2026-12-26T10:47:00Z",
          miss_distance_km: 0.45,
          relative_velocity_km_s: 14.0,
          risk_band: "PROTOTYPE_HIGH_ALERT",
        },
        {
          object_a: { object_name: "SAT C", norad_cat_id: 333, object_id: "2020-001A", epoch: staleEpoch },
          object_b: { object_name: "SAT D", norad_cat_id: 444, object_id: "2020-002A", epoch: staleEpoch },
          tca_utc: "2026-12-26T13:55:00Z",
          miss_distance_km: 2.1,
          relative_velocity_km_s: 11.2,
          risk_band: "PROTOTYPE_MEDIUM_ALERT",
        },
      ],
    };

    dashboard.setFreshness({
      freshness_state: "STALE ELEMENTS",
      last_conjunction_screening_utc: "2026-12-26T10:02:47Z",
      conjunction_screening: {
        status: "CURRENT",
        partial_elapsed_window: true,
        elapsed_event_count: 1,
        elements_stale: true,
      },
    });
    dashboard.setData([], { results: [] }, eventsData);

    // Default upcoming view omits 10:47 historical alert and renders only 13:55 upcoming alert with UPCOMING + STALE OMM tags
    assert.equal(get("#events-count").textContent, "1/2");
    assert.equal(get("#events-body").children.length, 1);
    assert.match(get("#events-body").children[0].innerHTML, /UPCOMING/);
    assert.match(get("#events-body").children[0].innerHTML, /STALE OMM/);
    assert.match(get("#events-scope").textContent, /partial window elapsed/i);
    assert.match(get("#events-scope").textContent, /stale/i);
    assert.match(get("#freshness-screening").textContent, /Stale OMM inputs/);

    // Switch filter to historical -> renders elapsed event with HISTORICAL distinction and honest detail copy
    get("#events-temporal-filter").value = "historical";
    get("#events-temporal-filter").trigger("change");
    assert.equal(get("#events-body").children.length, 1);
    const histRow = get("#events-body").children[0];
    assert.match(histRow.innerHTML, /HISTORICAL/);
    dashboard.selectEvent(eventsData.events[0], histRow);
    assert.match(get("#event-detail-title").textContent, /HISTORICAL/);
    assert.match(get("#event-tca").textContent, /HISTORICAL/);
    assert.match(get("#event-alert-why").textContent, /Historical\/elapsed separation at TCA/);
    assert.match(get("#event-context").textContent, /HISTORICAL EVENT/);
    assert.match(get("#event-context").textContent, /STALE ORBITAL ELEMENTS/);

    // Switch back to upcoming and advance clock past 13:55 UTC -> updatePositionsOnly automatically clears elapsed alert
    get("#events-temporal-filter").value = "upcoming";
    get("#events-temporal-filter").trigger("change");
    assert.equal(get("#events-body").children.length, 1);
    dashboard._currentReferenceMs = () => Date.parse("2026-12-26T13:56:00Z");
    dashboard.updatePositionsOnly({ results: [] });
    assert.equal(get("#events-body").children.length, 0);
    assert.equal(get("#events-empty").hidden, false);
    assert.match(get("#events-empty").textContent, /No upcoming conjunction alerts remain/);
  } finally {
    restore();
  }
});

test("describeScreeningScope flags partial elapsed window and stale underlying elements cleanly", () => {
  const scopeText = describeScreeningScope(
    {
      screening_scope: "FULL_CATALOGUE",
      objects_screened: 3152,
      window_start_utc: "2026-12-26T10:02:38Z",
      window_end_utc: "2026-12-26T14:02:38Z",
      event_count: 525,
      co_flying_filtered_count: 64,
    },
    100,
    Date.parse("2026-12-26T13:37:59Z"),
    { status: "CURRENT", partial_elapsed_window: true, elapsed_event_count: 42, elements_stale: true },
    { upcomingCount: 483, historicalCount: 42, temporalFilter: "upcoming" },
  );
  assert.match(scopeText, /partial window elapsed; 42 historical crossing\(s\) with TCA <= now UTC/);
  assert.match(scopeText, /Upcoming filter excludes 42 past crossing\(s\)/);
  assert.match(scopeText, /underlying orbital elements are STALE/);
});

test("the default view shows past crossings, clearly labelled, once the screening window has elapsed", () => {
  const { get, restore } = createMinimalWatchDom("upcoming");
  try {
    const noop = () => {};
    const dashboard = new Dashboard({ setCatalogue: noop, setSelectedObject: noop, zoom: noop, resetView: noop, setOrbitVisible: noop, setPredictionWindow: noop, setShowAllLabels: noop });
    dashboard.bindEvents();
    dashboard._currentReferenceMs = () => Date.parse("2026-12-27T09:00:00Z");
    dashboard.setData([], { results: [] }, {
      metadata: { event_count: 1, objects_screened: 2, window_start_utc: "2026-12-26T15:48:00Z", window_end_utc: "2026-12-26T19:48:00Z", co_flying_filtered_count: 0 },
      events: [{
        tca_utc: "2026-12-26T16:00:00Z",
        miss_distance_km: 0.5,
        relative_velocity_km_s: 10,
        object_a: { norad_cat_id: 1, object_name: "A", epoch: "2026-12-26T00:00:00Z" },
        object_b: { norad_cat_id: 2, object_name: "B", epoch: "2026-12-26T00:00:00Z" },
      }],
    });

    assert.equal(get("#events-body").children.length, 1);
    assert.match(get("#events-body").children[0].innerHTML, /HISTORICAL/);
    assert.equal(get("#events-temporal-filter").value, "all");
    assert.equal(get("#events-count").textContent, "0 upcoming · 1 past");
    assert.equal(get("#events-notice").hidden, false);
    assert.match(get("#events-notice").textContent, /Screening window ended .*19:48.*past crossings/i);
  } finally {
    restore();
  }
});
