import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

import { GUIDED_STEPS, GuidedTourController } from "../frontend/js/guided_tour.js";

const read = (file) => fs.readFileSync(path.resolve(file), "utf8");
const html = read("frontend/index.html");
const css = read("frontend/css/style.css");

test("home is the catalogue workspace, not an overview panel", () => {
  assert.doesNotMatch(html, /overview-panel|id="ov-/);
  assert.match(html, /class="app-shell" data-view="operational"/);
  for (const marker of ['id="object-search"', 'id="object-list"', 'id="selected-content"', 'id="events-body"']) {
    assert.ok(html.includes(marker), marker);
  }
  assert.doesNotMatch(css, /data-view="operational"\] \.(left-panel|right-panel|conjunction-panel)\s*[,{][^}]*display:\s*none/);
});

test("the header has one demo entry point, labelled Launch Demo", () => {
  assert.equal(html.match(/id="guided-demo-toggle"/g).length, 1);
  assert.doesNotMatch(html, /start-guided-demo/);
  assert.match(html, /id="guided-demo-toggle"[^>]*>Launch Demo</);
  assert.match(html, /id="demo-mode-badge"[^>]*hidden/);
});

test("Refresh is unavailable while Demo Mode is on", () => {
  assert.match(css, /\.app-shell\[data-demo="on"\] #refresh-data\s*\{\s*display:\s*none/);
});

function fakeDom() {
  const elements = new Map();
  const element = () => {
    const classes = new Set();
    const attributes = new Map();
    return {
      hidden: false,
      disabled: false,
      textContent: "",
      classList: { add: (c) => classes.add(c), remove: (c) => classes.delete(c), contains: (c) => classes.has(c) },
      setAttribute: (name, value) => attributes.set(name, value),
      removeAttribute: (name) => attributes.delete(name),
      getAttribute: (name) => attributes.get(name) ?? null,
      addEventListener: () => {},
    };
  };
  const get = (selector) => {
    if (!elements.has(selector)) elements.set(selector, element());
    return elements.get(selector);
  };
  get("#demo-mode-badge").hidden = true;
  globalThis.document = { querySelector: get, querySelectorAll: () => [] };
  return get;
}

function fakeDashboard() {
  return {
    activeView: "operational",
    visited: [],
    setActiveView(view) {
      this.activeView = view;
      this.visited.push(view);
    },
  };
}

test("Launch Demo enters Demo Mode and Exit Demo returns home", () => {
  const get = fakeDom();
  const dashboard = fakeDashboard();
  const tour = new GuidedTourController(dashboard);

  tour.start();
  assert.equal(get(".app-shell").getAttribute("data-demo"), "on");
  assert.equal(get("#demo-mode-badge").hidden, false);
  assert.equal(get("#guided-demo-toggle").textContent, "Exit Demo");

  tour.next();
  tour.next();
  assert.equal(dashboard.activeView, "conjunctions");

  tour.close();
  assert.equal(dashboard.activeView, "operational");
  assert.equal(get(".app-shell").getAttribute("data-demo"), null);
  assert.equal(get("#demo-mode-badge").hidden, true);
  assert.equal(get("#guided-demo-toggle").textContent, "Launch Demo");
  assert.equal(get("#guided-tour-dock").hidden, true);
});

test("all nine steps run in order and finishing the last one returns home", () => {
  const get = fakeDom();
  const dashboard = fakeDashboard();
  const tour = new GuidedTourController(dashboard);

  tour.start();
  const badges = [get("#tour-step-badge").textContent];
  for (let i = 1; i < GUIDED_STEPS.length; i += 1) {
    tour.next();
    badges.push(get("#tour-step-badge").textContent);
    assert.equal(dashboard.activeView, GUIDED_STEPS[i].view);
  }
  assert.deepEqual(badges, GUIDED_STEPS.map((s) => `STEP ${s.id} / 9`));
  assert.equal(get("#tour-next").textContent, "Finish & Exit Demo");

  tour.next();
  assert.equal(tour.active, false);
  assert.equal(dashboard.activeView, "operational");
});

test("the demo makes no server calls of its own", () => {
  assert.doesNotMatch(read("frontend/js/guided_tour.js"), /fetch\(|\/api\/|refresh-data/);
});

test("tour text points at things that exist on the catalogue homepage", () => {
  assert.doesNotMatch(JSON.stringify(GUIDED_STEPS), /summary panel|counts on the right|Total Monitored/i);
});

test("every class on the demo panel's sections has a style", () => {
  const dock = html.slice(html.indexOf('id="guided-tour-dock"'), html.indexOf("</aside>", html.indexOf('id="guided-tour-dock"')));
  for (const name of dock.match(/class="tour-[a-z-]+/g).map((m) => m.slice('class="'.length))) {
    assert.match(css, new RegExp(`\.${name}(?![\w-])`), `.${name} is unstyled`);
  }
});
