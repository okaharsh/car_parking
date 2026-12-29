import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

import { LEARN_MODULES } from "../frontend/js/learn_sanjaya.js";
import { classifyCatalogueRecord } from "../frontend/js/orbit_math.js";
import { runJourney } from "./guided_journey_run.mjs";

test("Learn SANJAYA includes all 11 required domain modules with expandable technical contracts", () => {
  assert.equal(LEARN_MODULES.length, 11);
  for (const mod of LEARN_MODULES) {
    assert.ok(mod.id && mod.title && mod.simple && mod.technical, `Module ${mod?.id} missing summary fields`);
    assert.ok(mod.does && mod.why && mod.how && mod.inputs && mod.outputs && mod.connectsTo, `Module ${mod.id} missing contract fields`);
  }
  const combinedText = LEARN_MODULES.map((m) => `${m.title} ${m.simple} ${m.technical} ${m.how}`).join(" ");
  for (const keyword of [
    "Overview",
    "OMM",
    "SGP4",
    "Catalogue",
    "Conjunction",
    "Anomaly",
    "Almaty",
    "EKF",
    "DECISION_IMPACT",
    "Reassessment",
    "Limitations",
  ]) {
    assert.ok(combinedText.includes(keyword), `Expected Learn SANJAYA coverage for "${keyword}"`);
  }
});

test("the Guided Demo's operator goes through Home, Conjunctions, Retasking and the Lab by clicking", async () => {
  const steps = (await runJourney()).flatMap((beat) => beat.steps);
  const views = steps.filter(([type]) => type === "view").map(([, name]) => name);
  assert.deepEqual(views, ["operational", "conjunctions", "decision-lab", "retasking"]);
  assert.ok(steps.some(([type, target]) => type === "click" && target === "#investigate-in-retasking"));
});

test("index.html preserves simplified navigation, catalogue home, context guides, tooltips, and Learn workspace", () => {
  const html = fs.readFileSync(path.resolve("frontend/index.html"), "utf8");
  for (const id of [
    "object-search",
    "object-list",
    "selected-content",
    "guided-demo-toggle",
    "event-alert-why",
    "investigate-in-retasking",
    "learn-workspace",
  ]) {
    assert.ok(html.includes(`id="${id}"`), `Missing UX simplification element #${id}`);
  }
  for (const label of [
    ">Home<",
    ">Conjunctions<",
    ">Retasking<",
    ">Lab<",
    ">Live Data<",
    ">Learn<",
  ]) {
    assert.ok(html.includes(label), `Missing simplified nav label "${label}"`);
  }
  assert.ok(!html.includes('data-view="catalogue"'), "Catalogue nav tab should be removed");
  assert.match(html, /class="context-guide[ "]/);
  assert.match(html, /class="term-tip"/);
  assert.match(html, /STEP 1/);
  assert.match(html, /data-rt-section="impact"/);
});

test("classifyCatalogueRecord classifies all six operational satellite groups as satellite while preserving debris", () => {
  for (const grp of ["stations", "active", "oneweb", "gps-ops", "galileo", "beidou", "weather", "resource"]) {
    assert.equal(
      classifyCatalogueRecord({ OBJECT_NAME: `TEST-${grp}`, OBJECT_TYPE: "UNKNOWN", SOURCE_GROUPS: [grp] }),
      "satellite",
      `Expected group "${grp}" to classify as satellite`
    );
  }
  for (const deb of ["cosmos-1408-debris", "fengyun-1c-debris", "iridium-33-debris"]) {
    assert.equal(
      classifyCatalogueRecord({ OBJECT_NAME: "DEB", OBJECT_TYPE: "UNKNOWN", SOURCE_GROUPS: [deb] }),
      "debris",
      `Expected group "${deb}" to classify as debris`
    );
  }
  assert.equal(classifyCatalogueRecord({ OBJECT_NAME: "X", OBJECT_TYPE: "UNKNOWN", SOURCE_GROUPS: [] }), "unknown");
});
