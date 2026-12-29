import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

import { RecordedBackend, demoKey, readingTime } from "../frontend/js/guided_tour.js";
import { replay, runJourney } from "./guided_journey_run.mjs";

const read = (file) => fs.readFileSync(path.resolve(file), "utf8");
const html = read("frontend/index.html");
const css = read("frontend/css/style.css");
const source = read("frontend/js/guided_tour.js");
const beats = await runJourney();
const steps = beats.flatMap((beat) => beat.steps);
const said = (id) => beats.find((beat) => beat.id === id).said.join(" ");

test("home is the catalogue workspace, not an overview panel", () => {
  assert.doesNotMatch(html, /overview-panel|id="ov-/);
  assert.match(html, /class="app-shell" data-view="operational"/);
  for (const marker of ['id="object-search"', 'id="object-list"', 'id="selected-content"', 'id="events-body"']) {
    assert.ok(html.includes(marker), marker);
  }
  assert.doesNotMatch(css, /data-view="operational"\] \.(left-panel|right-panel)\s*[,{][^}]*display:\s*none/);
});

test("the header has one demo entry point, labelled Launch Demo", () => {
  assert.equal(html.match(/id="guided-demo-toggle"/g).length, 1);
  assert.doesNotMatch(html, /start-guided-demo/);
  assert.match(html, /id="guided-demo-toggle"[^>]*>Launch Demo</);
});

test("the page itself carries no demo markup: the demo draws its own overlay", () => {
  assert.doesNotMatch(html, /guided-tour-dock|demo-mode-badge|demo-bar|demo-cursor|id="tour-/);
  for (const name of ["demo-layer", "demo-cursor", "demo-ring", "demo-bar"]) {
    assert.ok(source.includes(name), name);
    assert.match(css, new RegExp(`\\.${name}(?![\\w-])`), `.${name} is unstyled`);
  }
});

test("it is a journey of small actions, not a deck: no counter, headings or stages", () => {
  assert.ok(beats.length >= 20, `${beats.length} beats`);
  assert.doesNotMatch(source, /<h[1-6]|\bof \$\{|demo-progress|[Ss]tage \$\{/);
  const actions = steps.filter(([type]) => ["click", "type", "choose", "view"].includes(type));
  assert.ok(actions.length >= beats.length, `${actions.length} actions in ${beats.length} beats`);
  for (const beat of beats) assert.ok(beat.steps.some(([type]) => type !== "say"), `${beat.id} only talks`);
});

test("the operator uses controls and results the page has", () => {
  const drawn = ["conjunction_lab_charts", "conjunction_lab", "retasking", "retasking_components", "dashboard"]
    .map((name) => read(`frontend/js/${name}.js`)).join("");
  const targets = steps.filter(([type]) => ["look", "click", "type", "choose"].includes(type))
    .flatMap(([type, target, marks]) => [target, ...(type === "look" && marks ? [marks].flat() : [])]);
  for (const target of targets) {
    for (const [, id] of target.matchAll(/#([\w-]+)/g)) assert.ok(html.includes(`id="${id}"`), `#${id}`);
    for (const [, name] of target.matchAll(/\.([a-z][\w-]+)/g)) assert.ok((html + drawn).includes(name), `.${name}`);
    for (const [, name, value] of target.matchAll(/\[(data-(?:rt|policy)[\w-]*)="([^"]+)"\]/g)) {
      assert.ok(html.includes(`${name}="${value}"`), target);
    }
  }
});

test("every observation is executed with the real button, and results come after the actions", () => {
  const order = (find) => steps.findIndex(find);
  const executed = steps.filter(([type, target]) => type === "click" && target === "#rt-observe-btn");
  assert.equal(executed.length, replay.api.observations.length);
  const planned = order(([type, target]) => type === "click" && target === "#rt-impact-plan-btn");
  const observed = order(([type, target]) => type === "click" && target === "#rt-observe-btn");
  const benchmark = order(([type, target]) => type === "click" && target === "#rt-impact-run-8trial-btn");
  const lab = order(([type, name]) => type === "view" && name === "decision-lab");
  assert.ok(planned > 0 && planned < observed && observed < benchmark && benchmark < lab);
});

test("each spoken line is short and complete", () => {
  for (const line of beats.flatMap((beat) => beat.said)) {
    assert.ok(line.split(/\s+/).length <= 44, line);
    assert.doesNotMatch(line, /undefined|NaN|null|Infinity/, line);
    assert.ok(readingTime(line) < 13500, line);
  }
  assert.ok(beats.every((beat) => beat.source));
});

test("spoken results quote the published closed-loop evidence and claim no more than it shows", () => {
  const evidence = JSON.parse(read("docs/evidence/closed_loop/summary.json"));
  for (const key of ["pooled", "error_3x_assumed"]) assert.deepEqual(replay.closed_loop[key], evidence[key]);
  const rate = (block, strategy) => `${(evidence[block].strategies[strategy].at_5_km.error_rate * 100).toFixed(1)}%`;
  for (const strategy of ["NONE", "DECISION_IMPACT"]) {
    assert.ok(said("experiment").includes(rate("pooled", strategy)));
    assert.ok(said("stress").includes(rate("error_3x_assumed", strategy)));
  }
  assert.ok(said("round-robin").includes(rate("pooled", "ROUND_ROBIN")));
  assert.match(said("round-robin"), /within the noise, so we do not claim that VYOMA's rule beats it/);
  assert.match(said("stress"), /no longer a clear gain/);
  assert.match(said("decision-quality"), /False alerts do not improve/);
  assert.match(said("benchmark"), /cannot tell the three rules apart/);
});

test("the case is told with its setbacks and its limits", () => {
  assert.match(said("first-update"), /miss distance got less certain, from 5\.00 km to 8\.72 km/);
  assert.match(said("retask"), /from 6\.71 km to 22\.06 km/);
  assert.match(said("truth"), /error fell from 19\.21 km to 0\.57 km.*random orbit errors and a small speed change.*one favourable case/);
});

test("the recording answers requests in the operator's order, and only what it holds", async () => {
  const backend = new RecordedBackend(replay.api);
  const ask = async (route, body) => {
    const response = await backend.respond(`/api/retasking/${route}`, body && { method: "POST", body: JSON.stringify(body) });
    return { status: response.status, data: await response.json() };
  };
  assert.deepEqual((await ask("state")).data, replay.api.states[0]);
  for (let taken = 1; taken <= 4; taken += 1) {
    assert.deepEqual((await ask("observe", {})).data, replay.api.observations[taken - 1]);
    assert.deepEqual((await ask("state")).data, replay.api.states[taken]);
  }
  await ask("policy", { policy: "UNCERTAINTY_ONLY" });
  assert.equal((await ask("state")).data.next_recommendation.selected_norad_id, 33741);
  await ask("policy", { policy: "DECISION_IMPACT" });
  assert.equal((await ask("state")).data.next_recommendation.selected_norad_id, 30802);
  assert.deepEqual((await ask("compare", { n_trials: 8 })).data, replay.api.compare["8"]);
  assert.equal((await ask("compare", { n_trials: 50 })).status, 404);
  assert.equal((await ask("replan", {})).status, 404);
  assert.ok(RecordedBackend.covers("/api/retasking/observe") && RecordedBackend.covers("/api/ukf/diagnostics"));
  assert.ok(!RecordedBackend.covers("/api/state") && !RecordedBackend.covers("/api/positions"));
});

test("Space pauses, arrow keys move, Escape exits, and other shortcuts are left alone", () => {
  assert.equal(demoKey({ key: " " }), "pause");
  assert.equal(demoKey({ key: "ArrowRight" }), "next");
  assert.equal(demoKey({ key: "ArrowLeft" }), "back");
  assert.equal(demoKey({ key: "Escape" }), "exit");
  assert.equal(demoKey({ key: "Enter" }), null);
  assert.equal(demoKey({ key: "ArrowLeft", altKey: true }), null);
});
