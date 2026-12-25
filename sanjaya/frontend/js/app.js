import { SanjayaGlobe } from "./globe.js";
import { Dashboard } from "./dashboard.js";
import { RetaskingController } from "./retasking.js";
import { GuidedTourController } from "./guided_tour.js";
import { ConjunctionLabController } from "./conjunction_lab.js";
import { renderLearnView } from "./learn_sanjaya.js";
import { computeGlobalFreshnessState } from "./orbit_math.js";

const POSITION_REFRESH_INTERVAL_MS = 2000; // Continuous SGP4 recalculation every 2s (within 1-5s)
const BACKEND_SYNC_INTERVAL_MS = 30000;
const MANUAL_REFRESH_COOLDOWN_MS = 15000;

export function setSystemStatusFeedback(statusLabel, { tone = "normal", title = "" } = {}) {
  const statusText = document.querySelector("#system-status-text");
  const statusDot = document.querySelector("#system-status-dot");

  if (statusText) {
    statusText.textContent = statusLabel;
    if (title) statusText.title = title;
  }
  if (statusDot?.classList) {
    statusDot.classList.toggle("error", tone === "error");
    statusDot.classList.toggle("warn", tone === "warn");
  }
}

export function createManualRefreshHandler({
  readJson,
  dashboard,
  globe,
  isBackendAvailable,
  cooldownMs = 15000,
  nowFn = () => Date.now(),
}) {
  let lastManualRefreshMs = 0;

  return async function onManualRefresh() {
    const btn = document.querySelector("#refresh-data");
    const nowMs = nowFn();
    if (lastManualRefreshMs > 0 && nowMs - lastManualRefreshMs < cooldownMs) {
      const waitSec = Math.max(1, Math.ceil((cooldownMs - (nowMs - lastManualRefreshMs)) / 1000));
      const msg = `Rate-limit cooldown: wait ${waitSec}s`;
      if (btn) btn.title = msg;
      setSystemStatusFeedback(`REFRESH COOLDOWN (${waitSec}s)`, { tone: "warn", title: msg });
      return { ok: false, cooldown: true, waitSec };
    }
    lastManualRefreshMs = nowMs;

    if (!isBackendAvailable()) {
      const msg = "Static mode: start `python -m backend.main` for live provider refresh";
      if (btn) btn.title = msg;
      setSystemStatusFeedback("STATIC MODE", { tone: "warn", title: msg });
      return { ok: false, staticMode: true };
    }

    if (btn) {
      btn.disabled = true;
      btn.textContent = "↻ Updating…";
    }

    try {
      const refreshRes = await readJson("/api/refresh", { method: "POST" });
      if (refreshRes.refreshed) {
        const fullState = await readJson("/api/state");
        dashboard.setData(fullState.catalogue, fullState.positions, fullState.events);
        globe?.updateCatalogueData?.(fullState.positions, fullState.catalogue);
        dashboard.setFreshness(fullState.freshness);
      } else if (refreshRes.freshness) {
        dashboard.setFreshness(refreshRes.freshness);
      }

      const reason = refreshRes.reason || (refreshRes.refreshed ? "Refresh completed" : "Refresh skipped by server policy");
      if (btn) btn.title = reason;
      const statusText = document.querySelector("#system-status-text");
      if (statusText && reason) statusText.title = reason;
      return { ok: true, refreshed: Boolean(refreshRes.refreshed), reason };
    } catch (err) {
      const reason = err?.message || "Manual refresh failed";
      if (btn) btn.title = reason;
      setSystemStatusFeedback("REFRESH FAILED", { tone: "error", title: reason });
      return { ok: false, error: reason };
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "↻ Refresh";
      }
    }
  };
}

async function readJson(url, options = {}) {
  const response = await fetch(url, { cache: "no-store", ...options });
  if (!response.ok) throw new Error(`${url} returned HTTP ${response.status}`);
  return response.json();
}

function updateUtcClock(clockOffsetMs = 0) {
  const clock = document.querySelector("#utc-clock");
  if (clock) {
    clock.textContent = new Date(Date.now() + clockOffsetMs).toISOString().slice(11, 19);
  }
}

function buildClientFallbackFreshness(catalogue, ommMeta, positionData, eventsData, lastPropagationUtc = null, propagatedCount = 0) {
  const computed = computeGlobalFreshnessState({
    catalogue,
    ommMeta,
    lastPropagationUtc: lastPropagationUtc || positionData?.metadata?.generation_timestamp || null,
    propagatedCount,
  });

  return {
    ...computed,
    last_conjunction_screening_utc: eventsData?.metadata?.generation_timestamp || null,
    sources: {
      celestrak: { groups: ommMeta?.group_statuses || [] },
      space_track: { configured: false },
      n2yo: { configured: false },
    },
  };
}

async function initialize() {
  let clockOffsetMs = 0;
  updateUtcClock(clockOffsetMs);
  setInterval(() => updateUtcClock(clockOffsetMs), 1000);

  let globe;
  try {
    globe = new SanjayaGlobe("globe-container");
  } catch (error) {
    document.querySelector("#globe-loading").innerHTML = `
      <strong>3D view unavailable</strong>
      <small>${error.message}</small>`;
    return;
  }

  const dashboard = new Dashboard(globe);
  const retasking = new RetaskingController(globe);
  const decisionLab = new ConjunctionLabController({ readJson });
  const guidedTour = new GuidedTourController(dashboard);
  dashboard.bindEvents();
  dashboard.onOpenDecisionLab = (ev) => {
    if (ev) decisionLab.selectEvent(ev);
  };
  dashboard.onSelectableEventsChange = (selectableEvents) => {
    decisionLab.setConjunctionEvents(selectableEvents);
  };
  retasking.bindEvents();
  decisionLab.bindEvents();
  guidedTour.bindEvents();
  renderLearnView(document.querySelector("#learn-workspace"));
  globe.onSelect = (noradId) => dashboard.selectObject(noradId);
  dashboard.onViewChange = (view) => {
    globe.setGroundStationVisible?.(view === "retasking");
    if (view === "retasking") {
      retasking.onViewActivated();
    } else if (view === "decision-lab") {
      decisionLab.onViewActivated();
    } else if (view === "learn") {
      return;
    } else if (dashboard.selectedNorad) {
      globe.showTrajectory(dashboard.selectedNorad);
    }
  };

  const loadingTitle = document.querySelector("#globe-loading-title");
  const loadingDetail = document.querySelector("#globe-loading-detail");
  const fallbackBanner = document.querySelector("#globe-fallback");

  let backendApiAvailable = false;

  async function loadInitialPayload() {
    try {
      const state = await readJson("/api/state");
      backendApiAvailable = true;
      if (state.server_utc) {
        clockOffsetMs = new Date(state.server_utc).getTime() - Date.now();
      }
      return {
        catalogue: state.catalogue,
        positions: state.positions,
        events: state.events,
        freshness: state.freshness,
      };
    } catch {
      backendApiAvailable = false;
      const [catalogue, positions, events, ommMeta] = await Promise.all([
        readJson("../data/omm_catalogue.json"),
        readJson("../data/orbital_positions.json"),
        readJson("../data/conjunction_events.json"),
        readJson("../data/omm_metadata.json").catch(() => null),
      ]);
      return {
        catalogue,
        positions,
        events,
        freshness: buildClientFallbackFreshness(
          catalogue,
          ommMeta,
          positions,
          events,
          positions?.metadata?.generation_timestamp || null,
          positions?.results?.length || 0,
        ),
      };
    }
  }

  try {
    const [modelResult, data] = await Promise.all([
      globe.loadEarthModel("./assets/earth/earth.glb", (percent) => {
        if (loadingDetail) {
          loadingDetail.textContent = `Loading 3D Earth model (${percent}%)`;
        }
      }),
      loadInitialPayload(),
    ]);

    if (loadingTitle) loadingTitle.textContent = "Plotting orbital telemetry";
    if (fallbackBanner) fallbackBanner.hidden = !modelResult.usedFallback;

    dashboard.setData(data.catalogue, data.positions, data.events);
    dashboard.setFreshness(data.freshness);
    dashboard.setBackendAvailable?.(backendApiAvailable);
    retasking.setBackendAvailable(backendApiAvailable);
    decisionLab.setBackendAvailable(backendApiAvailable);
    globe.plotObjects(data.positions, data.catalogue);

    // Propagate immediately to current UTC so initial render reflects current time
    const startUtc = new Date(Date.now() + clockOffsetMs);
    globe.updateLivePositions(startUtc);
    const startIso = startUtc.toISOString();
    if (data.freshness) {
      const updated = computeGlobalFreshnessState({
        catalogue: data.catalogue,
        ommMeta: {
          timestamp: data.freshness.last_provider_retrieval_utc,
          data_epoch_range: data.freshness.orbital_element_epoch,
          group_statuses: data.freshness.sources?.celestrak?.groups || [],
        },
        lastPropagationUtc: startIso,
        propagatedCount: dashboard.positionsByNorad.size,
        nowDate: startUtc,
      });
      dashboard.setFreshness({ ...data.freshness, ...updated });
    }
    dashboard.refreshSelectedTelemetry(startIso);

    document.querySelector("#globe-loading").classList.add("hidden");

    if (data.catalogue.length) {
      dashboard.selectObject(data.catalogue[0].NORAD_CAT_ID);
    }

    // Continuous SGP4 position propagation every 2 seconds without reloading Earth scene
    setInterval(() => {
      const nowUtc = new Date(Date.now() + clockOffsetMs);
      const nowIso = nowUtc.toISOString();
      globe.updateLivePositions(nowUtc);
      if (dashboard.freshness) {
        const updated = computeGlobalFreshnessState({
          catalogue: dashboard.catalogue,
          ommMeta: {
            timestamp: dashboard.freshness.last_provider_retrieval_utc,
            data_epoch_range: dashboard.freshness.orbital_element_epoch,
            group_statuses: dashboard.freshness.sources?.celestrak?.groups || [],
          },
          lastPropagationUtc: nowIso,
          propagatedCount: dashboard.positionsByNorad.size,
          nowDate: nowUtc,
        });
        dashboard.setFreshness({ ...dashboard.freshness, ...updated });
      }
      dashboard.refreshSelectedTelemetry(nowIso);
    }, POSITION_REFRESH_INTERVAL_MS);

    // Periodic backend state sync (30s) when running against backend.main
    if (backendApiAvailable) {
      setInterval(async () => {
        try {
          const res = await readJson("/api/positions");
          if (res.server_utc) {
            clockOffsetMs = new Date(res.server_utc).getTime() - Date.now();
          }
          dashboard.updatePositionsOnly(res.positions, res.freshness);
        } catch {
          // Keep smooth local SGP4 propagation if transient network hiccup occurs
        }
      }, BACKEND_SYNC_INTERVAL_MS);
    }

    // Manual refresh control with client + server rate-limit protection and visible feedback
    dashboard.onManualRefresh = createManualRefreshHandler({
      readJson,
      dashboard,
      globe,
      isBackendAvailable: () => backendApiAvailable,
      cooldownMs: MANUAL_REFRESH_COOLDOWN_MS,
    });
  } catch (error) {
    console.error(error);
    dashboard.showError(error.message);
  }
}

if (typeof window !== "undefined") {
  initialize();
}
