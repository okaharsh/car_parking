// Guards user-facing text against statements that the code or evidence does not support.
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

import { LEARN_MODULES } from "../frontend/js/learn_sanjaya.js";
import { runJourney } from "./guided_journey_run.mjs";

const read = (file) => fs.readFileSync(path.resolve(file), "utf8");
const learn = JSON.stringify(LEARN_MODULES);
const tour = JSON.stringify(await runJourney());
const html = read("frontend/index.html");
const docs = ["README.md", ...fs.readdirSync("docs").filter((f) => f.endsWith(".md")).map((f) => `docs/${f}`)];

test("Learn names the implemented service, integrator and TCA method", () => {
  assert.doesNotMatch(learn, /RetaskingSimulationService|FastAPI|RK45|parabolic|Interpolates|Scrambled/i);
  for (const phrase of ["RetaskingWorkflowService", "DOP853", "bounded", "every pair"]) {
    assert.ok(learn.includes(phrase), `Learn is missing "${phrase}"`);
  }
});

test("the separate simulated position fixes behind anomaly detection are documented", () => {
  for (const [name, text] of [
    ["Learn", learn],
    ["dashboard", html],
    ["methodology", read("docs/SCIENTIFIC_METHODOLOGY_AND_LIMITATIONS.md")],
  ]) {
    assert.match(text, /position fixes/i, name);
    assert.match(text, /150 m/, name);
    assert.match(text, /not\s+(fed|passed)\s+(in)?to\s+the\s+EKF/i, name);
  }
});

test("debris in the replay is not described as manoeuvring", () => {
  const replayHtml = html.includes('id="rt-tracking-panel"')
    ? html.slice(0, html.indexOf('id="rt-tracking-panel"'))
    : html;
  const visible = replayHtml.replace(/ (id|value)="[^"]*"/g, "");
  assert.doesNotMatch(visible, /manoeuv|maneuv/i);
  assert.doesNotMatch(tour, /manoeuv|maneuv|thrust|orbital burn/i);
  assert.doesNotMatch(learn, /fires thrusters|secret|post-burn|post-manoeuvre/i);
  assert.match(tour, /debris/i);
  assert.doesNotMatch(read("docs/DEMO_GUIDE.md"), /Controlled Simulated Manoeuvre|Manoeuvre · /);
});

test("Guided Demo does not overstate what is drawn or what the run shows", () => {
  assert.doesNotMatch(tour, /displays 2,120|deceptive|actual Low|resolves cleanly|Retasking Demo/i);
  assert.match(tour, /the globe draws a sample/);
  assert.match(tour, /simulated truth includes random orbit errors/);
  assert.match(tour, /The sensor, the errors and the truth are all simulated/);
});

test("documents carry no stale method or screening statements", () => {
  for (const file of docs) {
    assert.doesNotMatch(read(file), /RK45|parabolic|Scrambled|Retasking Demo →|46` screened|`46` pairs/i, file);
  }
});

test("no document claims DECISION_IMPACT has the lowest error", () => {
  for (const file of docs) {
    assert.doesNotMatch(read(file), /lowest (mean )?miss|achieves the lowest/i, file);
  }
});

test("the larger policy comparison is reported with the numbers in its evidence file", () => {
  const evidence = JSON.parse(read("docs/evidence/policy_robustness.json"));
  const text = read("docs/EXPERIMENTAL_EVIDENCE.md");
  for (const [name, result] of Object.entries(evidence.cases)) {
    for (const policy of ["ROUND_ROBIN", "UNCERTAINTY_ONLY", "DECISION_IMPACT"]) {
      // The file stores 4 decimals, so a trailing 5 may round either way at 3.
      const stored = result.policies[policy].mean_miss_abs_error_km;
      const values = [(stored - 0.00004).toFixed(3), (stored + 0.00004).toFixed(3)];
      assert.ok(values.some((v) => text.includes(v)), `${name} ${policy} ${stored} missing`);
    }
  }
  assert.match(text, /no measurable difference/i);
});
