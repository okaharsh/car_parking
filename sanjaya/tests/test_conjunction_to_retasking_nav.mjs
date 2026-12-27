import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

import { Dashboard } from "../frontend/js/dashboard.js";
import { RetaskingController, parseRetaskingPairContext } from "../frontend/js/retasking.js";

async function loadAppRouteHelpers() {
  const appSrc = fs.readFileSync(path.resolve("frontend/js/app.js"), "utf8");
  const startIdx = appSrc.indexOf("export function setSystemStatusFeedback");
  const endIdx = appSrc.indexOf("async function readJson");
  assert.ok(startIdx >= 0 && endIdx > startIdx);
  return import(`data:text/javascript;charset=utf-8,${encodeURIComponent(appSrc.slice(startIdx, endIdx))}`);
}

test("index.html labels Alert Details CTA 'Open in Intelligent Retasking →' and includes linked-pair banner", () => {
  const html = fs.readFileSync(path.resolve("frontend/index.html"), "utf8");
  assert.match(html, /id="investigate-in-retasking"[^>]*>Open in Intelligent Retasking →</);
  assert.match(html, /id="rt-linked-pair-banner"/);
  assert.match(html, /id="investigate-in-decision-lab"/);
});

test("parseRetaskingPairContext validates both replay and non-replay pairs and rejects invalid inputs", () => {
  const replay = parseRetaskingPairContext({
    object_a: { object_name: "FENGYUN 1C DEB", norad_cat_id: 30802 },
    object_b: { object_name: "FENGYUN 1C DEB", norad_cat_id: 33741 },
    tca_utc: "2026-12-07T18:53:24Z",
    miss_distance_km: 3.396,
    relative_velocity_km_s: 14.5,
    risk_band: "PROTOTYPE_MEDIUM_ALERT",
  });
  assert.equal(replay.noradA, 30802);
  assert.equal(replay.noradB, 33741);
  assert.equal(replay.isReplayPair, true);
  assert.equal(replay.missDistanceKm, 3.396);

  const other = parseRetaskingPairContext({
    object_a: { object_name: "OBJ A", norad_cat_id: 32088 },
    object_b: { object_name: "OBJ B", norad_cat_id: 33630 },
    tca_utc: "2026-12-27T04:58:54Z",
    miss_distance_km: 0.765,
    relative_velocity_km_s: 14.37,
    risk_band: "PROTOTYPE_HIGH_ALERT",
  });
  assert.equal(other.noradA, 32088);
  assert.equal(other.noradB, 33630);
  assert.equal(other.isReplayPair, false);

  assert.equal(parseRetaskingPairContext(null), null);
  assert.equal(parseRetaskingPairContext({ object_a: { norad_cat_id: 0 }, object_b: { norad_cat_id: 123 } }), null);
  assert.equal(parseRetaskingPairContext({ object_a: { norad_cat_id: 123 }, object_b: { norad_cat_id: 123 } }), null);
  assert.equal(parseRetaskingPairContext({ object_a: { norad_cat_id: "abc" }, object_b: { norad_cat_id: 456 } }), null);
});

test("URL route helpers roundtrip view, NORAD IDs, and TCA and skip landing intro on deep links", async () => {
  const { buildRetaskingUrlSearch, parseRouteFromSearch, shouldShowLandingIntro } = await loadAppRouteHelpers();

  const qs = buildRetaskingUrlSearch("", {
    object_a: { norad_cat_id: 32088 },
    object_b: { norad_cat_id: 33630 },
    tca_utc: "2026-12-27T04:58:54Z",
  });
  const parsed = parseRouteFromSearch(qs);
  assert.equal(parsed.view, "retasking");
  assert.deepEqual(parsed.pair, {
    noradA: 32088,
    noradB: 33630,
    tcaUtc: "2026-12-27T04:58:54Z",
  });
  assert.equal(shouldShowLandingIntro({ search: qs, storage: null }), false);

  assert.equal(parseRouteFromSearch("?view=retasking&norad_a=bad&norad_b=100").pair, null);
  assert.equal(parseRouteFromSearch("?view=retasking&norad_a=100&norad_b=100").pair, null);
});

test("RetaskingController gates unsupported pairs honestly without substituting 30802 ↔ 33741", async () => {
  const banner = { hidden: true, className: "", innerHTML: "" };
  const toggled = new Map();
  const makeGate = (name) => ({
    classList: { toggle: (cls, val) => toggled.set(`${name}.${cls}`, Boolean(val)) },
  });
  const ws = makeGate("ws");
  const rail = makeGate("rail");
  const prevDoc = globalThis.document;
  const prevFetch = globalThis.fetch;
  let fetchCount = 0;
  globalThis.fetch = async () => {
    fetchCount += 1;
    throw new Error("Should not fetch replay session for unsupported pair");
  };
  globalThis.document = {
    querySelector: (s) => {
      if (s === "#rt-linked-pair-banner") return banner;
      if (s === "#retasking-workspace") return ws;
      if (s === "#retasking-rail") return rail;
      return null;
    },
    querySelectorAll: () => [],
  };
  const highlights = [];
  const globe = { highlightObjects: (ids) => highlights.push(ids) };

  try {
    const ctrl = new RetaskingController(globe);
    ctrl.setSelectedConjunctionContext({
      object_a: {
        object_name: "SAT A",
        norad_cat_id: 32088,
        object_id: "2007-045A",
        epoch: "2026-12-26T12:00:00Z",
        data_freshness: "FRESH",
      },
      object_b: {
        object_name: "SAT B",
        norad_cat_id: 33630,
      },
      tca_utc: "2026-12-27T04:58:54Z",
      miss_distance_km: 0.765,
      relative_velocity_km_s: 14.37,
      risk_band: "PROTOTYPE_HIGH_ALERT",
    });
    assert.equal(banner.hidden, false);
    assert.match(banner.className, /is-inspection/);
    assert.match(banner.className, /is-unsupported/);
    assert.equal(toggled.get("ws.is-pair-unsupported"), true);
    assert.equal(toggled.get("rail.is-pair-unsupported"), true);
    assert.match(banner.innerHTML, /INSPECTION ONLY · NOT RETASKED/);
    assert.match(banner.innerHTML, /This conjunction is available for inspection, but cannot enter the current retasking replay because the backend is calibrated to a different reference pair\./);
    assert.match(banner.innerHTML, /No substitution has been made/);
    assert.match(banner.innerHTML, /32088/);
    assert.match(banner.innerHTML, /2007-045A/);
    assert.match(banner.innerHTML, /2026-12-26 12:00:00 UTC/);
    assert.match(banner.innerHTML, /FRESH/);
    assert.match(banner.innerHTML, /Not available/);
    assert.match(banner.innerHTML, /33630/);
    assert.match(banner.innerHTML, /14\.37 km\/s/);
    assert.match(banner.innerHTML, /High/);
    assert.match(banner.innerHTML, /Selected Inspection Pair \(Not Retasked\)/);
    assert.match(banner.innerHTML, /Calibrated Retasking Replay Pair/);
    assert.match(banner.innerHTML, /30802.*33741/);
    assert.match(banner.innerHTML, /data-rt-back-conjunctions/);
    assert.match(banner.innerHTML, /data-rt-open-ref-pair/);
    assert.deepEqual(highlights.at(-1), [32088, 33630]);

    await ctrl.onViewActivated();
    assert.equal(fetchCount, 0);

    ctrl.setSelectedConjunctionContext({
      object_a: { object_name: "FENGYUN 1C DEB", norad_cat_id: 30802 },
      object_b: { object_name: "FENGYUN 1C DEB", norad_cat_id: 33741 },
      tca_utc: "2026-12-07T18:53:24Z",
    });
    assert.match(banner.className, /is-replay/);
    assert.equal(toggled.get("ws.is-pair-unsupported"), false);
    assert.equal(toggled.get("rail.is-pair-unsupported"), false);
    assert.match(banner.innerHTML, /Matched to the calibrated simulated LiDAR\/EKF replay pair/);
    assert.deepEqual(highlights.at(-1), [30802, 33741]);
  } finally {
    globalThis.document = prevDoc;
    globalThis.fetch = prevFetch;
  }
});

test("Dashboard passes selected event to onOpenRetasking and hides CTA only when pair IDs are invalid", () => {
  const els = new Map();
  const makeEl = () => {
    const listeners = new Map();
    return {
      hidden: false,
      textContent: "",
      innerHTML: "",
      className: "",
      title: "",
      value: "",
      classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
      setAttribute() {},
      querySelectorAll: () => [],
      addEventListener(type, fn) { listeners.set(type, fn); },
      trigger(type) { listeners.get(type)?.({ currentTarget: this, target: this, preventDefault() {} }); },
    };
  };
  const get = (s) => {
    if (!els.has(s)) els.set(s, makeEl());
    return els.get(s);
  };
  const prevDoc = globalThis.document;
  globalThis.document = { querySelector: get, querySelectorAll: () => [], createElement: makeEl };

  try {
    const received = [];
    const views = [];
    const dash = new Dashboard({
      showTrajectory() {},
      highlightObjects() {},
      zoom() {},
      resetView() {},
      setOrbitVisible() {},
      setPredictionWindow() {},
      setShowAllLabels() {},
    });
    dash.bindEvents();
    dash.onOpenRetasking = (ev) => received.push(ev);
    dash.setActiveView = (v) => views.push(v);

    const validEv = {
      object_a: { norad_cat_id: 32088, object_name: "A" },
      object_b: { norad_cat_id: 33630, object_name: "B" },
      tca_utc: "2026-12-27T04:58:54Z",
      risk_band: "PROTOTYPE_HIGH_ALERT",
    };
    dash.selectEvent(validEv, get("row"));
    assert.equal(get("#investigate-in-retasking").hidden, false);
    get("#investigate-in-retasking").trigger("click");
    assert.equal(received[0], validEv);
    assert.equal(views[0], "retasking");

    dash.selectEvent({ object_a: { norad_cat_id: null }, object_b: { norad_cat_id: 33630 } }, get("row"));
    assert.equal(get("#investigate-in-retasking").hidden, true);
  } finally {
    globalThis.document = prevDoc;
  }
});
