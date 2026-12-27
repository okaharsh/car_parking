import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

import { formatRiskBandDisplay } from "../frontend/js/dashboard.js";
import { formatAvailabilityLabel, renderSatelliteTableRowsHtml } from "../frontend/js/live_catalogue.js";
import { formatRiskBandLabel } from "../frontend/js/retasking_helpers.js";
import { buildUnifiedRetaskingModel } from "../frontend/js/retasking_state.js";

async function loadAppHelpers() {
  const appSrc = fs.readFileSync(path.resolve("frontend/js/app.js"), "utf8");
  const startIdx = appSrc.indexOf("export function setSystemStatusFeedback");
  const endIdx = appSrc.indexOf("async function readJson");
  assert.ok(startIdx >= 0 && endIdx > startIdx);
  return import(`data:text/javascript;charset=utf-8,${encodeURIComponent(appSrc.slice(startIdx, endIdx))}`);
}

test("shouldShowLandingIntro respects query overrides and returning-user storage", async () => {
  const { shouldShowLandingIntro } = await loadAppHelpers();
  const seenStorage = { getItem: (k) => (k === "sanjaya_intro_seen" ? "1" : null) };
  const emptyStorage = { getItem: () => null };

  assert.equal(shouldShowLandingIntro({ search: "", storage: emptyStorage }), true);
  assert.equal(shouldShowLandingIntro({ search: "", storage: seenStorage }), false);
  assert.equal(shouldShowLandingIntro({ search: "?intro=1", storage: seenStorage }), true);
  assert.equal(shouldShowLandingIntro({ search: "?intro=0", storage: emptyStorage }), false);
  assert.equal(shouldShowLandingIntro({ search: "", storage: null }), true);
});

test("formatRiskBandDisplay converts raw internal IDs to human-readable severity labels while retaining raw value", () => {
  assert.deepEqual(formatRiskBandDisplay("PROTOTYPE_HIGH_ALERT"), {
    label: "High",
    tone: "tone-high",
    raw: "PROTOTYPE_HIGH_ALERT",
  });
  assert.deepEqual(formatRiskBandDisplay("PROTOTYPE_MEDIUM_ALERT"), {
    label: "Medium",
    tone: "tone-medium",
    raw: "PROTOTYPE_MEDIUM_ALERT",
  });
  assert.deepEqual(formatRiskBandDisplay("PROTOTYPE_LOW_ALERT"), {
    label: "Low",
    tone: "tone-low",
    raw: "PROTOTYPE_LOW_ALERT",
  });
  assert.deepEqual(formatRiskBandDisplay("PROTOTYPE_MONITOR"), {
    label: "Monitor",
    tone: "tone-monitor",
    raw: "PROTOTYPE_MONITOR",
  });
});

test("index.html implements grouped navigation, skippable landing overlay, and 300-record cap disclosure", () => {
  const html = fs.readFileSync(path.resolve("frontend/index.html"), "utf8");
  for (const label of ["Monitor", "Decide", "System"]) {
    assert.match(html, new RegExp(`aria-label="${label}"`));
  }
  assert.match(html, /id="landing-overlay"/);
  assert.match(html, /id="enter-mission-control"/);
  assert.match(html, /id="skip-intro-btn"/);
  assert.match(html, /id="object-list-cap-note"/);
});

test("sensor constraints text never invents Day/night RF/laser capability", () => {
  const model = buildUnifiedRetaskingModel({
    plannerSchedule: {
      sensors_status: [
        { sensor_id: "OPT-1", name: "Almaty Optical", sensor_type: "optical", available: true, requires_darkness: false },
      ],
      schedule: [],
    },
  });
  assert.equal(model.sensors.length, 1);
  assert.doesNotMatch(model.sensors[0].constraintsText, /RF\/laser/i);
  assert.match(model.sensors[0].constraintsText, /No darkness constraint configured/);
});

test("formatAvailabilityLabel and formatRiskBandLabel humanize raw enums while preserving originals in titles", () => {
  assert.equal(formatAvailabilityLabel("STALE_BUT_USABLE"), "Stale (usable)");
  assert.equal(formatAvailabilityLabel("OK"), "Available");
  assert.equal(formatAvailabilityLabel("SOURCE_UNAVAILABLE"), "Source unavailable");

  const html = renderSatelliteTableRowsHtml([
    { norad_cat_id: 25544, object_name: "ISS", freshness_status: "STALE", availability_status: "STALE_BUT_USABLE", epoch_age_hours: 50 },
  ]);
  assert.match(html, /title="STALE_BUT_USABLE">Stale \(usable\)</);

  assert.equal(formatRiskBandLabel("PROTOTYPE_HIGH_ALERT"), "High");
  assert.equal(formatRiskBandLabel("PROTOTYPE_MEDIUM_ALERT"), "Medium");
  assert.equal(formatRiskBandLabel("PROTOTYPE_LOW_ALERT"), "Low");
  assert.equal(formatRiskBandLabel("PROTOTYPE_MONITOR"), "Monitor");
});
