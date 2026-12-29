// Guided demo: an operator with a visible cursor uses the real VYOMA pages.
//
// Every click runs the page's own handler. While the demo is on, requests to the retasking API are
// answered from guided/replay.json, a recording of that API made by scripts/build_guided_replay.py,
// so the run is the same every time and the live session is never touched. On exit the page is put
// back as it was. What the operator does and says is in guided_journey.js.

import { journey } from "./guided_journey.js";
import { DEFAULT_UI_PREFS, RT_PREFS_STORAGE_KEY } from "./retasking_state.js";

const REPLAY_URL = "guided/replay.json";
const CANCELLED = Symbol("cancelled");
const GAP = 12;

/** Which command a key press means, or null when the key is not the demo's. */
export function demoKey(event) {
  if (event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return null;
  return { ArrowRight: "next", ArrowLeft: "back", Escape: "exit", " ": "pause" }[event.key] ?? null;
}

/** Time to read a line aloud at an unhurried pace. */
export const readingTime = (text) => 1100 + text.split(/\s+/).length * 270;

/** Answers the retasking page's requests from the recording, in the order the operator makes them. */
export class RecordedBackend {
  constructor(recording, wait = async () => {}) {
    this.recording = recording;
    this.wait = wait;
    this.taken = 0;
    this.policy = recording.states[0].active_policy;
  }

  static covers(path) {
    return /^\/api\/(retasking|tracking|ukf|anomalies|ml-correction)\b/.test(path);
  }

  position() {
    return { taken: this.taken, policy: this.policy };
  }

  state() {
    const { states, other_policy: other } = this.recording;
    if (this.policy === states[0].active_policy) return states[this.taken];
    if (this.policy === other.policy && this.taken === other.after) return other.state;
    throw new Error(`No recording for ${this.policy} after ${this.taken} observations`);
  }

  answer(route, body) {
    const { recording } = this;
    switch (route) {
      case "policies": return recording.policies;
      case "state": return this.state();
      case "conjunction": return this.state().conjunction;
      case "fusion": return recording.fusion;
      case "compare": return recording.compare[body.n_trials];
      case "plan": return this.taken === 0 ? recording.plan : undefined;
      case "reset":
        this.taken = 0;
        this.policy = body.policy;
        return this.state();
      case "policy":
        this.policy = body.policy;
        return { active_policy: this.policy };
      case "observe":
        this.taken += 1;
        return recording.observations[this.taken - 1];
      default: return undefined;
    }
  }

  async respond(url, options = {}) {
    const { pathname, searchParams } = new URL(url, "http://recording");
    const route = pathname.replace("/api/retasking/", "");
    const body = options.body ? JSON.parse(options.body) : { n_trials: searchParams.get("n_trials") };
    // Short, readable pauses. The real 8-trial benchmark takes about 12 seconds.
    await this.wait(route === "compare" && Number(body.n_trials) > 1 ? 2600 : { observe: 900, plan: 700, reset: 500 }[route] ?? 90);
    const data = this.answer(route, body);
    const text = JSON.stringify(data ?? { error: "Not part of the recorded demo" });
    return { ok: data !== undefined, status: data === undefined ? 404 : 200, text: async () => text, json: async () => JSON.parse(text) };
  }
}

const RENDERED_ROOTS = ["#retasking-rail", "#retasking-workspace", "#decision-lab-workspace", "#event-detail"];
const BLOCKED = ["click", "dblclick", "pointerdown", "mousedown", "contextmenu"];
const LAB_DEFAULTS = {
  selectedCondition: "pooled", strategyMetric: "decisionErrorPct", audienceMode: "beginner",
  useSamplePreview: false, showTruthInViz: false,
};
const FORM_DEFAULTS = {
  "#events-search": "", "#events-temporal-filter": "all", "#events-band-filter": "all", "#events-sort-by": "miss", "#rt-preset": "manoeuvre_b",
};
const ICONS = {
  back: "M11 3 5 8l6 5z M4 3v10", pause: "M5 3v10 M11 3v10", play: "M5 3l8 5-8 5z", next: "M5 3l6 5-6 5z M12 3v10", exit: "M4 4l8 8 M12 4l-8 8",
};
const icon = (name) => `<svg viewBox="0 0 16 16" aria-hidden="true"><path d="${ICONS[name]}"/></svg>`;

/** Own data properties of a controller: its state, without the globe, the callbacks or DOM timers. */
const fieldsOf = (object) => Object.fromEntries(
  Object.entries(object).filter(([key, value]) => key !== "globe" && typeof value !== "function" && !(value instanceof Element)),
);

/** Make a node look like its saved copy again, keeping the elements that are still there and their listeners. */
export function restoreNode(node, copy, deep = true) {
  if (node.nodeType !== Node.ELEMENT_NODE) {
    if (node.nodeValue !== copy.nodeValue) node.nodeValue = copy.nodeValue;
    return;
  }
  for (const { name } of [...node.attributes]) if (!copy.hasAttribute(name)) node.removeAttribute(name);
  for (const { name, value } of copy.attributes) if (node.getAttribute(name) !== value) node.setAttribute(name, value);
  if (!deep) return;
  const [now, then] = [[...node.childNodes], [...copy.childNodes]];
  if (now.length === then.length && now.every((child, i) => child.nodeName === then[i].nodeName)) {
    now.forEach((child, i) => restoreNode(child, then[i]));
  } else {
    node.replaceChildren(...then.map((child) => child.cloneNode(true)));
  }
}

export class GuidedTourController {
  constructor({ dashboard, retasking, decisionLab, globe } = {}) {
    Object.assign(this, { dashboard, retasking, decisionLab, globe });
    this.active = false;
    this._onKey = (event) => this._handleKey(event);
    this._onInput = (event) => this._block(event);
    this._onPopState = () => this.close({ restoreView: false });
    this._onPageHide = () => this.close();
  }

  bindEvents() {
    this.toggle = document.querySelector("#guided-demo-toggle");
    this.toggle?.addEventListener("click", () => (this.active ? this.close() : this.start()));
  }

  // --- Playback -------------------------------------------------------------------------------

  async start() {
    if (this.active) return;
    this.active = true;
    this.index = 0;
    this.beats = [];
    this.checkpoints = [];
    this.run = {};
    const { run } = this;
    this._mount();
    this._say("One moment, opening the recorded run.", "");
    try {
      if (!this.replay) {
        const response = await fetch(REPLAY_URL);
        if (!response.ok) throw new Error(`${REPLAY_URL} returned HTTP ${response.status}`);
        this.replay = await response.json();
      }
      await this._liveDataSettled(run);
      if (run !== this.run) return;
      this._takeOver();
      const live = this.dashboard.eventsData;
      this.beats = journey(this.replay, {
        objects: this.dashboard.catalogue.length,
        events: live?.metadata?.event_count ?? live?.events?.length ?? 0,
      });
      this._play(0);
    } catch (error) {
      if (error === CANCELLED) return;
      console.error(error);
      this._say(`The demo could not start: its recorded run did not load (${error.message}).`, "");
    }
  }

  /** Play the beat at `index`, then halt until the presenter asks for the next one. */
  async _play(index) {
    const { run } = this;
    this.ended = false;
    this._setPaused(false);
    try {
      for (this.index = index; this.index < this.beats.length; this.index += 1) {
        await this._until(run, () => !this.retasking.inFlight, "The page");
        this.rush = false;
        this._setWaiting(false);
        this.checkpoints[this.index] = { page: this._capture(), line: this.line };
        const beat = this.beats[this.index];
        this.source = beat.source;
        this.busyUntil = 0;
        await beat.run(this._operator(run));
        if (this.index === this.beats.length - 1) continue;
        this._setWaiting(true);
        while (this.waiting) await this._frame(run);
      }
      this.index = this.beats.length - 1;
      this.ended = true;
      this._setPaused(true);
    } catch (error) {
      if (error === CANCELLED) return;
      console.error(error);
      this.failure = error;
      this._setPaused(true);
      this._say(`The demo stopped at this step (${error.message}).`, "");
    }
  }

  next() {
    if (this.ended || this.failure) this.close();
    else if (this.waiting) this.waiting = false;
    else if (this.beats.length) {
      this._setPaused(false);
      this.rush = true;
    }
  }

  back() {
    if (!this.beats.length) return;
    const index = Math.max(0, this.index - 1);
    this.run = {}; // From here on, so requests the page makes while it is put back belong to the new run.
    this.failure = null;
    this._ring([]);
    this._apply(this.checkpoints[index].page);
    this._say(...this.checkpoints[index].line);
    this._play(index);
  }

  pause() {
    if (this.beats.length && !this.waiting && !this.ended && !this.failure) this._setPaused(!this.paused);
  }

  /** Halted after a beat: there is nothing to pause, and the Next button is marked. */
  _setWaiting(waiting) {
    this.waiting = waiting;
    this.bar.classList.toggle("waiting", waiting);
    this._setPaused(false);
  }

  _setPaused(paused) {
    this.paused = paused;
    const button = this.bar.querySelector('[data-demo="pause"]');
    button.innerHTML = icon(paused ? "play" : "pause");
    button.title = paused ? "Resume (Space)" : "Pause (Space)";
    button.setAttribute("aria-label", paused ? "Resume" : "Pause");
    button.disabled = Boolean(this.waiting || this.ended || this.failure);
  }

  // --- Time -----------------------------------------------------------------------------------

  /** One animation frame. Returns the time that counts: none while paused. */
  async _frame(run) {
    const before = performance.now();
    await new Promise((resolve) => requestAnimationFrame(resolve));
    if (run !== this.run) throw CANCELLED;
    return this.paused ? 0 : Math.min(60, performance.now() - before);
  }

  async _sleep(ms, run) {
    for (let left = ms; left > 0 && !(this.rush && !this.paused);) left -= await this._frame(run);
    if (run !== this.run) throw CANCELLED;
  }

  async _animate(ms, run, draw) {
    for (let at = 0; at < ms && !this.rush;) {
      at += await this._frame(run);
      const t = Math.min(1, at / ms);
      draw(t < 0.5 ? 4 * t ** 3 : 1 - (-2 * t + 2) ** 3 / 2);
    }
    if (run !== this.run) throw CANCELLED;
    draw(1);
  }

  async _until(run, ready, what) {
    const limit = performance.now() + 15000;
    while (!ready()) {
      if (!this.paused && performance.now() > limit) throw new Error(`${what} did not finish`);
      await this._frame(run);
    }
  }

  /** Wait until the line on screen has had its reading time. */
  async _heard(run) {
    await this._sleep(this.busyUntil - this.clock, run);
  }

  // --- The operator's hands -------------------------------------------------------------------

  /** What a beat can do. Every action goes through the page's own elements. */
  _operator(run) {
    const find = (target) => {
      const element = typeof target === "string" ? document.querySelector(target) : target;
      if (!element) throw new Error(`${target} is not on the page`);
      return element;
    };
    const op = {
      say: async (text) => {
        await this._heard(run);
        this._say(text, this.source);
        this.busyUntil = this.clock + readingTime(text);
      },
      wait: (ms) => this._sleep(ms, run),
      heard: () => this._heard(run),
      currentView: () => this.dashboard.activeView,
      until: (ready, what = "The page") => this._until(run, ready, what),
      /** Scroll something into view, move the cursor to it, and outline it (or the given parts of it). */
      look: async (target, marks = target, { changed = false } = {}) => {
        this._ring([]);
        for (const element of new Set([target, [marks].flat()[0] ?? target])) await this._reveal(find(element), run);
        await this._moveTo(() => {
          const rect = find([marks].flat()[0] ?? target).getBoundingClientRect();
          return { x: rect.left + Math.min(rect.width * 0.6, 420), y: Math.min(rect.bottom - Math.min(8, rect.height * 0.15), this.bar.offsetTop - 30) };
        }, run);
        this._hover();
        this._ring([marks].flat().map(find), changed);
      },
      click: async (target) => {
        this._ring([]);
        const element = find(target);
        await this._reveal(element, run);
        await this._until(run, () => !element.disabled, element.textContent.trim());
        await this._moveTo(() => {
          const rect = element.getBoundingClientRect();
          return { x: rect.left + Math.min(rect.width / 2, 160), y: rect.top + rect.height / 2 };
        }, run);
        this._hover();
        await this._sleep(180, run);
        this._press(element);
        element.click();
        await this._sleep(260, run);
      },
      type: async (target, text) => {
        await op.click(target);
        const input = find(target);
        input.value = "";
        for (const letter of text) {
          input.value += letter;
          input.dispatchEvent(new Event("input", { bubbles: true }));
          await this._sleep(110, run);
        }
      },
      choose: async (target, value) => {
        await op.click(target);
        const select = find(target);
        select.value = value;
        select.dispatchEvent(new Event("change", { bubbles: true }));
        await this._sleep(300, run);
      },
      view: (name) => op.click(`.nav-item[data-view="${name}"]`),
      /** The retasking page has finished its request and drawn the answer. */
      settled: () => this._until(run, () => {
        const { retasking } = this;
        return retasking.state && !retasking.inFlight && !retasking.plannerInFlight && !retasking.multiSensorInFlight;
      }, "The retasking request"),
      addArchivedEncounter: () => this._addArchivedEncounter(),
    };
    return op;
  }

  _say(text, source) {
    this.line = [text, source];
    this.bar.querySelector("p").textContent = text;
    this.bar.querySelector("small").textContent = source;
  }

  async _moveTo(point, run) {
    const from = { ...this.cursorAt };
    const first = point();
    const distance = Math.hypot(first.x - from.x, first.y - from.y);
    if (distance < 3) return;
    const bend = Math.min(36, distance * 0.08);
    await this._animate(Math.min(1050, 320 + distance * 0.75), run, (t) => {
      const to = point();
      const arc = Math.sin(t * Math.PI) * bend;
      this._placeCursor(from.x + (to.x - from.x) * t, from.y + (to.y - from.y) * t - arc);
    });
  }

  _placeCursor(x, y) {
    this.cursorAt = { x, y };
    this.cursor.style.transform = `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px)`;
  }

  /** Tell the page where the cursor is, so its own chart tooltips appear. */
  _hover() {
    const { x, y } = this.cursorAt;
    const under = document.elementFromPoint(x, y);
    const init = { bubbles: true, clientX: x, clientY: y };
    if (this.hovered && this.hovered !== under) {
      this.hovered.dispatchEvent(new MouseEvent("mouseout", { ...init, relatedTarget: under }));
    }
    under?.dispatchEvent(new MouseEvent("mouseover", init));
    this.hovered = under;
  }

  _press() {
    this.cursor.classList.remove("pressed");
    void this.cursor.offsetWidth;
    this.cursor.classList.add("pressed");
  }

  /** Scroll like a person: only when needed, and smoothly, until the element is clear of the header and the caption. */
  async _reveal(element, run) {
    const root = document.scrollingElement;
    const headerEnd = () => Math.max(0, document.querySelector(".topbar").getBoundingClientRect().bottom) + GAP;
    const bounds = (scroller) => {
      const box = scroller === root ? { top: 0, bottom: innerHeight } : scroller.getBoundingClientRect();
      return { top: Math.max(headerEnd(), box.top), bottom: Math.min(this.bar.offsetTop - GAP, box.bottom) };
    };
    const scrollers = [];
    for (let node = element.parentElement; node; node = node.parentElement) {
      if (node.scrollHeight > node.clientHeight + 1 && (node === root || /auto|scroll/.test(getComputedStyle(node).overflowY))) scrollers.push(node);
    }
    const starts = scrollers.map((node) => node.scrollTop);
    for (const node of scrollers) {
      const { top, bottom } = bounds(node);
      const rect = element.getBoundingClientRect();
      if (rect.top >= top && rect.bottom <= bottom) continue;
      const spare = bottom - top - rect.height;
      node.scrollTop += rect.top - top - Math.max(0, spare * 0.4);
    }
    const ends = scrollers.map((node) => node.scrollTop);
    this._clearCaption(element, headerEnd());
    const distance = Math.max(0, ...ends.map((end, i) => Math.abs(end - starts[i])));
    if (distance < 1) return;
    scrollers.forEach((node, i) => { node.scrollTop = starts[i]; });
    await this._animate(Math.min(1100, 350 + distance * 0.7), run, (t) => {
      scrollers.forEach((node, i) => { node.scrollTop = starts[i] + (ends[i] - starts[i]) * t; });
    });
  }

  /** Move the caption to the top while it would cover the element where it is. */
  _clearCaption(element, top) {
    const rect = element.getBoundingClientRect();
    const { offsetLeft, offsetTop, offsetWidth, offsetHeight } = this.bar;
    const left = offsetLeft - offsetWidth / 2;
    const covers = (y) => rect.right > left && rect.left < left + offsetWidth && rect.bottom > y && rect.top < y + offsetHeight;
    this.bar.style.translate = covers(offsetTop) && !covers(top) ? `0 ${top - offsetTop}px` : "";
  }

  _ring(elements, changed = false) {
    this.rings?.forEach(({ box }) => box.remove());
    this.rings = elements.map((element) => {
      const box = document.createElement("div");
      box.className = `demo-ring${changed ? " changed" : ""}`;
      this.layer.append(box);
      return { element, box };
    });
  }

  /** Each frame: advance the demo's clock and keep the outlines on their elements. */
  _follow(last = performance.now()) {
    const now = performance.now();
    if (!this.paused) this.clock += Math.min(60, now - last);
    for (const { element, box } of this.rings) {
      const rect = element.getBoundingClientRect();
      box.hidden = !rect.width || !element.isConnected;
      Object.assign(box.style, {
        left: `${rect.left - 4}px`, top: `${rect.top - 4}px`, width: `${rect.width + 8}px`, height: `${rect.height + 8}px`,
      });
    }
    this.follower = requestAnimationFrame(() => this._follow(now));
  }

  // --- The page's state -----------------------------------------------------------------------

  /** A page that is still loading would write live answers over the demo, so let it finish first. */
  async _liveDataSettled(run) {
    const { retasking } = this;
    const loaded = ["trackingSummary", "ukfComparison", "anomalyOverview", "mlStatus", "plannerSchedule", "multiSensorFusion"];
    const limit = performance.now() + 20000;
    while (performance.now() < limit) {
      const waiting = retasking.inFlight || retasking.multiSensorInFlight || retasking.plannerInFlight
        || (retasking.initialized && retasking.backendAvailable && loaded.some((key) => !retasking[key]));
      if (!waiting) return;
      await this._frame(run);
    }
  }

  /** Point the page at the recording, starting from a freshly opened retasking page. */
  _takeOver() {
    const { dashboard, retasking, decisionLab } = this;
    this.saved = { page: this._capture(), prefs: localStorage.getItem(RT_PREFS_STORAGE_KEY), fetch: window.fetch };

    this.backend = new RecordedBackend(this.replay.api, async (ms) => {
      try {
        await this._sleep(ms, this.run);
      } catch {
        await new Promise(() => {}); // The demo moved on: this answer must never reach the page.
      }
    });
    const liveFetch = window.fetch;
    window.fetch = (url, options) => (RecordedBackend.covers(String(url))
      ? this.backend.respond(url, options)
      : liveFetch.call(window, url, options));
    // The demo is not a visit, so it adds nothing to the browser history.
    window.history.pushState = () => {};

    const fresh = new retasking.constructor(this.globe);
    Object.assign(retasking, fieldsOf(fresh), { backendAvailable: true, uiPrefs: structuredClone(DEFAULT_UI_PREFS) });
    // The live Lab is not connected to the published experiment yet, so the demo loads it.
    Object.assign(decisionLab, LAB_DEFAULTS, { backendExperimentPayload: this.replay.closed_loop });
    dashboard.eventFilters = { band: "all", sortBy: "miss", search: "", temporal: "all" };
    for (const [selector, value] of Object.entries(FORM_DEFAULTS)) {
      const element = document.querySelector(selector);
      if (element) element.value = value;
    }
    retasking.setAudienceMode("beginner", { skipSave: true });
    retasking.setSection("overview", { skipSave: true });
    dashboard.renderEvents();
  }

  /** List the recorded encounter with the live ones. Live updates keep arriving underneath. */
  _addArchivedEncounter() {
    const { dashboard, replay } = this;
    if (this.archive) return;
    const ids = (event) => [event.object_a?.norad_cat_id, event.object_b?.norad_cat_id].map(Number).sort().join();
    this.archive = { live: dashboard.eventsData };
    const { archive } = this;
    Object.defineProperty(dashboard, "eventsData", {
      configurable: true,
      enumerable: true,
      get: () => ({
        ...archive.live,
        events: [replay.event, ...(archive.live?.events ?? []).filter((event) => ids(event) !== ids(replay.event))],
      }),
      set: (value) => { archive.live = value; },
    });
    dashboard.renderEvents();
  }

  _removeArchivedEncounter() {
    if (!this.archive) return;
    Object.defineProperty(this.dashboard, "eventsData", {
      configurable: true, enumerable: true, writable: true, value: this.archive.live,
    });
    this.archive = null;
  }

  _capture() {
    const { dashboard, retasking, decisionLab, globe } = this;
    return {
      view: dashboard.activeView,
      archive: Boolean(this.archive),
      filters: { ...dashboard.eventFilters },
      selectedEvent: dashboard.selectedEventObj,
      detailOpen: Boolean(dashboard.selectedEventIds),
      rowMarked: Boolean(document.querySelector("#events-body tr.active")),
      retasking: { ...fieldsOf(retasking), uiPrefs: structuredClone(retasking.uiPrefs) },
      lab: fieldsOf(decisionLab),
      backend: this.backend?.position(),
      highlighted: [...(globe.highlightedNorads ?? [])],
      stationTarget: globe.stationTargetNorad ?? null,
      fields: [...document.querySelectorAll("input, select")].map((element) => [element, element.value, element.checked]),
      details: [...document.querySelectorAll("details")].map((element) => [element, element.open]),
      rendered: RENDERED_ROOTS.flatMap((root) => [...document.querySelectorAll(`${root} [id]`)])
        .filter((element) => element.tagName !== "INPUT")
        .map((element) => [element, !element.querySelector("[id]")])
        .map(([element, whole]) => [element, element.cloneNode(whole), whole]),
      scroll: [...document.querySelectorAll("*")]
        .filter((element) => element.scrollHeight > element.clientHeight || element.scrollWidth > element.clientWidth)
        .map((element) => [element, element.scrollTop, element.scrollLeft]),
    };
  }

  /** Put the page back to a captured state. Used by Back and by the exit. */
  _apply(page, { restoreView = true } = {}) {
    const { dashboard, retasking, decisionLab, globe } = this;
    if (!page.archive) this._removeArchivedEncounter();
    if (this.backend && page.backend) Object.assign(this.backend, page.backend);
    dashboard.eventFilters = { ...page.filters };
    Object.assign(retasking, page.retasking, { uiPrefs: structuredClone(page.retasking.uiPrefs) });
    Object.assign(decisionLab, page.lab);

    for (const [element, copy, whole] of page.rendered) restoreNode(element, copy, whole);
    retasking.setAudienceMode(retasking.uiPrefs.audienceMode, { skipSave: true });
    retasking.setSection(retasking.uiPrefs.activeSection, { skipSave: true });
    retasking._renderLinkedPairBanner();
    retasking._syncVisualizationModeButtons();
    if (retasking.state) {
      retasking.render();
      retasking._renderTrackingPanel();
      retasking._renderAnomalyDiagnosticsPanel();
    }

    if (restoreView) dashboard.setActiveView(page.view);
    dashboard.renderEvents();
    dashboard.selectedEventObj = page.selectedEvent;
    if (page.detailOpen) {
      const ids = [page.selectedEvent.object_a, page.selectedEvent.object_b].map((object) => object.norad_cat_id).join(",");
      const row = document.querySelector(`#events-body tr[data-ids="${ids}"]`);
      if (row) {
        dashboard.selectEvent(page.selectedEvent, row);
        row.classList.toggle("active", page.rowMarked);
      }
    }
    globe.setStationObservationTarget?.(page.stationTarget);
    if (page.highlighted.length) globe.highlightObjects(page.highlighted);
    else if (dashboard.selectedNorad && !["retasking", "decision-lab"].includes(page.view)) globe.showTrajectory(dashboard.selectedNorad);

    for (const [element, value, checked] of page.fields) {
      const offered = element.tagName !== "SELECT" || [...element.options].some((option) => option.value === value);
      if (offered && element.value !== value) element.value = value;
      if (element.checked !== checked) element.checked = checked;
    }
    for (const [element, open] of page.details) element.open = open;
    const restoreScroll = () => {
      for (const [element, top, left] of page.scroll) {
        if (element.scrollTop !== top) element.scrollTop = top;
        if (element.scrollLeft !== left) element.scrollLeft = left;
      }
    };
    restoreScroll();
    requestAnimationFrame(restoreScroll);
  }

  /** The browser's Back button picks the view itself, so that case leaves the view alone. */
  close({ restoreView = true } = {}) {
    if (!this.active) return;
    this.active = false;
    this.run = null;
    this.beats = [];
    this._unmount();
    const { saved } = this;
    this.saved = null;
    if (!saved) return;
    window.fetch = saved.fetch;
    this.backend = null;
    this._removeArchivedEncounter();
    this._apply(saved.page, { restoreView });
    delete window.history.pushState;
    if (saved.prefs === null) localStorage.removeItem(RT_PREFS_STORAGE_KEY);
    else localStorage.setItem(RT_PREFS_STORAGE_KEY, saved.prefs);
  }

  // --- The overlay ----------------------------------------------------------------------------

  _mount() {
    this.focused = document.activeElement;
    this.rings = [];
    this.clock = 0;
    this.busyUntil = 0;
    this.failure = null;
    this.ended = false;
    this.waiting = false;
    this.rush = false;
    this.layer = document.createElement("div");
    this.layer.className = "demo-layer";
    this.layer.innerHTML = `
      <div class="demo-cursor" aria-hidden="true"><i></i>
        <svg viewBox="0 0 20 26"><path d="M2 1.5v19l4.9-4.4 3.2 7.6 3.3-1.4-3.2-7.4h6.6z"/></svg></div>
      <section class="demo-bar" role="region" aria-label="Guided demo" tabindex="-1">
        <div aria-live="polite"><p></p><small></small></div>
        <button type="button" data-demo="back" title="Back (Left arrow)" aria-label="Back">${icon("back")}</button>
        <button type="button" data-demo="pause"></button>
        <button type="button" data-demo="next" title="Next (Right arrow)" aria-label="Next">${icon("next")}</button>
        <button type="button" data-demo="exit" title="Exit (Escape)" aria-label="Exit demo">${icon("exit")}</button>
      </section>`;
    this.cursor = this.layer.querySelector(".demo-cursor");
    this.bar = this.layer.querySelector(".demo-bar");
    this.bar.addEventListener("click", (event) => {
      const command = event.target.closest("[data-demo]")?.dataset.demo;
      if (command) this._command(command);
    });
    document.body.append(this.layer);
    this._setPaused(false);
    const origin = this.toggle?.getBoundingClientRect();
    this._placeCursor(origin ? origin.left + origin.width / 2 : 0, origin ? origin.top + origin.height / 2 : 0);
    this.toggle?.setAttribute("aria-pressed", "true");
    window.addEventListener("keydown", this._onKey, true);
    window.addEventListener("popstate", this._onPopState, true);
    window.addEventListener("pagehide", this._onPageHide);
    for (const type of BLOCKED) window.addEventListener(type, this._onInput, true);
    window.addEventListener("wheel", this._onInput, { capture: true, passive: true });
    this._follow();
    this.bar.focus({ preventScroll: true });
  }

  _unmount() {
    cancelAnimationFrame(this.follower);
    this.layer.remove();
    this.hovered = null;
    this.toggle?.removeAttribute("aria-pressed");
    window.removeEventListener("keydown", this._onKey, true);
    window.removeEventListener("popstate", this._onPopState, true);
    window.removeEventListener("pagehide", this._onPageHide);
    for (const type of BLOCKED) window.removeEventListener(type, this._onInput, true);
    window.removeEventListener("wheel", this._onInput, { capture: true });
    this.focused?.focus?.({ preventScroll: true });
  }

  _command(command) {
    if (command === "exit") this.close();
    else this[command]();
  }

  _handleKey(event) {
    const command = demoKey(event);
    if (command === "pause" && event.target.closest?.(".demo-bar button")) return; // Space presses that button.
    if (command) {
      event.preventDefault();
      event.stopImmediatePropagation();
      if (!event.repeat) this._command(command);
    } else if (event.key === "Tab") {
      const buttons = [...this.bar.querySelectorAll("button:not(:disabled)")];
      const at = buttons.indexOf(document.activeElement);
      const to = event.shiftKey ? (at <= 0 ? buttons.length - 1 : at - 1) : (at + 1) % buttons.length;
      event.preventDefault();
      buttons[to].focus();
    }
  }

  /** The presenter's own clicks stay off the page; the operator's pass. Scrolling by hand pauses the demo. */
  _block(event) {
    if (!event.isTrusted || this.bar.contains(event.target) || this.toggle?.contains(event.target)) return;
    if (event.type === "wheel") {
      if (this.beats.length && !this.waiting && !this.ended && !this.failure) this._setPaused(true);
      if (!event.target.closest?.("#globe-container")) return;
    } else {
      event.preventDefault();
    }
    event.stopImmediatePropagation();
  }
}
