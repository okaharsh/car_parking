import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

import { renderEventIdentityHtml } from "../frontend/js/dashboard.js";
import { RetaskingController } from "../frontend/js/retasking.js";

test("renderEventIdentityHtml renders epoch, data_freshness, and No OMM Cov when provided", () => {
  const html = renderEventIdentityHtml({
    object_a: {
      object_name: "FENGYUN 1C DEB",
      norad_cat_id: 30016,
      object_id: "1999-025MR",
      epoch: "2026-12-08T17:43:28.528032Z",
      data_freshness: "FRESH",
    },
    object_b: {
      object_name: "IRIDIUM 33 DEB",
      norad_cat_id: 35848,
      object_id: "1997-051SY",
      epoch: "2026-12-07T21:29:07.133280Z",
      data_freshness: "AGING",
    },
  });

  assert.match(html, /class="event-obj-meta-extra"/);
  assert.match(html, /Epoch: 2026-12-08 17:43:28 UTC/);
  assert.match(html, /Epoch: 2026-12-07 21:29:07 UTC/);
  assert.match(html, /class="event-freshness-tag">FRESH<\/span>/);
  assert.match(html, /class="event-freshness-tag">AGING<\/span>/);
  assert.equal((html.match(/No OMM Cov/g) || []).length, 2);
});

test("renderEventIdentityHtml handles missing epoch/freshness safely and escapes malicious HTML", () => {
  const omittedHtml = renderEventIdentityHtml({
    object_a: {
      object_name: "OBJ A",
      norad_cat_id: 10001,
      object_id: "2020-001A",
    },
    object_b: {
      object_name: "OBJ B",
      norad_cat_id: 10002,
      object_id: "2020-002B",
      epoch: "   ",
      data_freshness: null,
    },
  });
  assert.doesNotMatch(omittedHtml, /event-obj-meta-extra/);
  assert.match(omittedHtml, /OBJECT A/);
  assert.match(omittedHtml, /OBJECT B/);

  const partialAndMaliciousHtml = renderEventIdentityHtml({
    object_a: {
      object_name: "SAT <A>",
      norad_cat_id: 20001,
      object_id: "2021-001A",
      epoch: "<img src=x onerror=alert(1)>",
      data_freshness: "",
    },
    object_b: {
      object_name: "SAT B",
      norad_cat_id: 20002,
      object_id: "2021-002B",
      epoch: null,
      data_freshness: "<script>evil()</script>",
    },
  });

  assert.doesNotMatch(partialAndMaliciousHtml, /<img|<script>/);
  assert.match(partialAndMaliciousHtml, /&lt;img src=x onerror=alert\(1\)&gt;/);
  assert.match(partialAndMaliciousHtml, /Freshness: <span class="event-freshness-tag">Not available<\/span>/);
  assert.match(partialAndMaliciousHtml, /Epoch: Not available/);
  assert.match(partialAndMaliciousHtml, /&lt;script&gt;evil\(\)&lt;\/script&gt;/);
});

test("globe.js exposes setStationObservationTarget, GroundStationBeam, station label, and dispose cleanup", () => {
  const globeSrc = fs.readFileSync(path.resolve("frontend/js/globe.js"), "utf8");

  assert.match(globeSrc, /this\.stationMeta\s*=\s*null;/);
  assert.match(globeSrc, /this\.stationTargetNorad\s*=\s*null;/);
  assert.match(globeSrc, /this\.stationBeamGroup\s*=\s*new THREE\.Group\(\);/);
  assert.match(globeSrc, /this\.stationBeamGroup\.name\s*=\s*"GroundStationBeam";/);
  assert.match(globeSrc, /setStationObservationTarget\s*\(\s*noradId\s*\)/);
  assert.match(globeSrc, /_getStationWorldPosition\s*\(\s*\)/);
  assert.match(globeSrc, /_renderStationObservationBeam\s*\(\s*\)/);
  assert.match(globeSrc, /THREE\.LineDashedMaterial\(/);
  assert.match(globeSrc, /computeLineDistances\s*\(\s*\)/);
  assert.match(globeSrc, /key:\s*"station:almaty"/);
  assert.match(globeSrc, /"globe-label"\s*[\s\S]*?" station"/);

  const disposeMatch = globeSrc.match(/dispose\s*\(\s*\)\s*\{([\s\S]*?)\n\s*\}\s*\n\}/);
  assert.ok(disposeMatch, "Expected dispose() method in globe.js");
  assert.match(disposeMatch[1], /_clearGroup\(this\.stationBeamGroup\)/);
});

test("style.css styles .globe-label.station, .event-obj-meta-extra, and .event-freshness-tag", () => {
  const cssSrc = fs.readFileSync(path.resolve("frontend/css/style.css"), "utf8");
  assert.match(cssSrc, /\.globe-label\.station\s*\{/);
  assert.match(cssSrc, /\.event-obj-meta-extra\s*\{/);
  assert.match(cssSrc, /\.event-freshness-tag\s*\{/);
});

test("retasking.js updates globe.setStationObservationTarget across active, CATALOGUE_ONLY, pass_complete, and missing scenario", () => {
  const retaskingSrc = fs.readFileSync(path.resolve("frontend/js/retasking.js"), "utf8");
  assert.match(retaskingSrc, /this\.globe\?\.setStationObservationTarget\?\.\(beamTarget\)/);

  const elements = new Map();
  const makeEl = () => ({
    hidden: false,
    disabled: false,
    textContent: "",
    innerHTML: "",
    className: "",
    title: "",
    value: "",
    classList: { add: () => {}, remove: () => {}, toggle: () => {}, contains: () => false },
  });
  const prevDoc = globalThis.document;
  globalThis.document = {
    querySelector: (sel) => {
      if (!elements.has(sel)) elements.set(sel, makeEl());
      return elements.get(sel);
    },
    querySelectorAll: () => [],
  };

  try {
    const beamTargets = [];
    const mockGlobe = {
      highlightObjects: () => {},
      setStationObservationTarget: (id) => beamTargets.push(id),
    };
    const ctrl = new RetaskingController(mockGlobe);

    ctrl.state = {
      active_policy: "DECISION_IMPACT",
      scenario: { norad_a: 30802, norad_b: 33741, name_a: "A", name_b: "B" },
      progress: { slot: 1, total_slots: 9, pass_complete: false },
      next_recommendation: { can_observe: true, selected_target: "object_b", selected_norad_id: 33741 },
    };
    ctrl.render();
    assert.equal(beamTargets.at(-1), 33741);

    ctrl.state = {
      ...ctrl.state,
      active_policy: "CATALOGUE_ONLY",
    };
    ctrl.render();
    assert.equal(beamTargets.at(-1), null);

    ctrl.state = {
      ...ctrl.state,
      active_policy: "DECISION_IMPACT",
      progress: { slot: 9, total_slots: 9, pass_complete: true },
    };
    ctrl.render();
    assert.equal(beamTargets.at(-1), null);

    ctrl.state = {
      active_policy: "DECISION_IMPACT",
    };
    ctrl.render();
    assert.equal(beamTargets.at(-1), null);
  } finally {
    globalThis.document = prevDoc;
  }
});
