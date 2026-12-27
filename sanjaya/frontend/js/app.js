import { SanjayaGlobe } from "./globe.js";
import { Dashboard } from "./dashboard.js";
import { RetaskingController } from "./retasking.js";
import { GuidedTourController } from "./guided_tour.js";
import { LiveCatalogueMonitor } from "./live_catalogue.js";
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

export function shouldShowLandingIntro({ search = "", storage = null } = {}) {
  try {
    const params = new URLSearchParams(search);
    if (params.get("intro") === "1") return true;
    if (params.get("intro") === "0") return false;
  } catch {
    // Ignore malformed query strings
  }
  try {
    if (storage && storage.getItem("sanjaya_intro_seen") === "1") return false;
  } catch {
    // Storage unavailable (private mode / Node)
  }
  return true;
}

export function createPeriodicStateSyncHandler({
  readJson,
  dashboard,
  globe,
  onClockOffset = null,
}) {
  return async function periodicStateSync() {
    const prevFreshness = dashboard?.freshness || null;
    const res = await readJson("/api/positions");
    if (res?.server_utc && typeof onClockOffset === "function") {
      onClockOffset(new Date(res.server_utc).getTime() - Date.now());
    }
    if (res?.server_utc) {
      dashboard?.setClockOffset?.(new Date(res.server_utc).getTime() - Date.now());
    }
    const nextFreshness = res?.freshness || null;
    const screeningChanged = Boolean(
      nextFreshness && prevFreshness && (
        (nextFreshness.last_conjunction_screening_utc ?? null) !== (prevFreshness.last_conjunction_screening_utc ?? null)
        || (nextFreshness.last_provider_retrieval_utc ?? null) !== (prevFreshness.last_provider_retrieval_utc ?? null)
        || (
          nextFreshness.catalogue_generation !== undefined
          && prevFreshness.catalogue_generation !== undefined
          && nextFreshness.catalogue_generation !== prevFreshness.catalogue_generation
        )
        || (
          nextFreshness.conjunction_screening?.screened_catalogue_generation !== undefined
          && prevFreshness.conjunction_screening?.screened_catalogue_generation !== undefined
          && nextFreshness.conjunction_screening?.screened_catalogue_generation !== prevFreshness.conjunction_screening?.screened_catalogue_generation
        )
      )
    );
    if (screeningChanged) {
      const fullState = await readJson("/api/state");
      dashboard.setData(fullState.catalogue, fullState.positions, fullState.events);
      globe?.updateCatalogueData?.(fullState.positions, fullState.catalogue);
      dashboard.setFreshness(fullState.freshness);
      return { resynced: true, state: fullState };
    }
    dashboard.updatePositionsOnly(res.positions, res.freshness);
    return { resynced: false, positions: res };
  };
}

export function createManualRefreshHandler({
  readJson,
  dashboard,
  globe,
  isBackendAvailable,
  onSynced = null,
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
      const elementsUpdated = Boolean(refreshRes.elements_updated ?? refreshRes.refreshed);
      const screeningUpdated = Boolean(
        refreshRes.screening_executed || refreshRes.conjunction_screening?.updated
      );
      const httpOk = Boolean(refreshRes.http_fetch_succeeded ?? elementsUpdated);

      if (elementsUpdated || screeningUpdated) {
        const fullState = await readJson("/api/state");
        dashboard.setData(fullState.catalogue, fullState.positions, fullState.events);
        globe?.updateCatalogueData?.(fullState.positions, fullState.catalogue);
        dashboard.setFreshness(fullState.freshness);
        await onSynced?.();
      } else if (refreshRes.freshness) {
        dashboard.setFreshness(refreshRes.freshness);
      }

      const reason = refreshRes.reason || (elementsUpdated ? "Orbital elements updated" : "No canonical records updated (LKG preserved)");
      const detailSummary = refreshRes.job_id
        ? `${reason} (rec ${refreshRes.received_count ?? 0}, valid ${refreshRes.valid_count ?? 0}, upd ${refreshRes.updated_count ?? 0}, LKG ${refreshRes.preserved_count ?? 0})`
        : reason;

      if (btn) btn.title = detailSummary;
      if (httpOk && !elementsUpdated) {
        setSystemStatusFeedback("NO NEW ELEMENTS (LKG)", { tone: "warn", title: detailSummary });
      } else if (!httpOk && !elementsUpdated) {
        setSystemStatusFeedback(refreshRes.freshness?.freshness_state || "LKG PRESERVED", { tone: "warn", title: detailSummary });
      } else {
        const statusText = document.querySelector("#system-status-text");
        if (statusText && detailSummary) statusText.title = detailSummary;
      }
      return { ok: true, refreshed: elementsUpdated, reason: detailSummary };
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

  const shell = document.querySelector(".app-shell");
  const landingOverlay = document.querySelector("#landing-overlay");
  const enterBtn = document.querySelector("#enter-mission-control");
  const skipBtn = document.querySelector("#skip-intro-btn");
  const prefersReducedMotion = Boolean(
    typeof window !== "undefined"
    && window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches,
  );
  let introActive = shouldShowLandingIntro({
    search: typeof window !== "undefined" ? window.location.search : "",
    storage: typeof window !== "undefined" ? window.localStorage : null,
  });

  const completeIntro = ({ immediate = false } = {}) => {
    if (!introActive) return;
    introActive = false;
    try {
      window.localStorage?.setItem("sanjaya_intro_seen", "1");
    } catch {
      // Ignore storage errors
    }
    const skipAnim = immediate || prefersReducedMotion;
    if (landingOverlay) {
      if (skipAnim) {
        landingOverlay.hidden = true;
      } else {
        landingOverlay.classList.add("leaving");
        window.setTimeout(() => {
          landingOverlay.hidden = true;
          landingOverlay.classList.remove("leaving");
        }, 480);
      }
    }
    shell?.removeAttribute("data-intro");
    globe.exitIntroMode?.({ durationMs: skipAnim ? 0 : 1250 });
  };

  if (introActive) {
    shell?.setAttribute("data-intro", "active");
    if (landingOverlay) landingOverlay.hidden = false;
    globe.setIntroMode?.(true);
    enterBtn?.addEventListener("click", () => completeIntro({ immediate: false }));
    skipBtn?.addEventListener("click", () => completeIntro({ immediate: true }));
    window.addEventListener("keydown", (event) => {
      if (!introActive) return;
      if (event.key === "Escape") completeIntro({ immediate: true });
      else if (event.key === "Enter" && document.activeElement === document.body) {
        completeIntro({ immediate: false });
      }
    });
  }

  const dashboard = new Dashboard(globe);
  const retasking = new RetaskingController(globe);
  const decisionLab = new ConjunctionLabController({ readJson });
  const liveMonitor = new LiveCatalogueMonitor({
    onCatalogueSynchronized: async () => {
      try {
        const fullState = await readJson("/api/state");
        dashboard.setData(fullState.catalogue, fullState.positions, fullState.events);
        globe?.updateCatalogueData?.(fullState.positions, fullState.catalogue);
        dashboard.setFreshness(fullState.freshness);
      } catch {
        // Keep current dashboard view if transient fetch fails
      }
    },
  });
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
  liveMonitor.bindEvents();
  guidedTour.bindEvents();
  renderLearnView(document.querySelector("#learn-workspace"));
  globe.onSelect = (noradId) => dashboard.selectObject(noradId);
  dashboard.onViewChange = (view) => {
    globe.setGroundStationVisible?.(view === "retasking");
    if (view !== "retasking") {
      globe.setTrackingOverlay?.(null);
    }
    if (view === "retasking") {
      retasking.onViewActivated();
    } else if (view === "decision-lab") {
      decisionLab.onViewActivated();
    } else if (view === "live-data") {
      liveMonitor.onViewActivated();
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

    dashboard.setClockOffset?.(clockOffsetMs);
    dashboard.setData(data.catalogue, data.positions, data.events);
    dashboard.setFreshness(data.freshness);
    dashboard.setBackendAvailable?.(backendApiAvailable);
    retasking.setBackendAvailable(backendApiAvailable);
    decisionLab.setBackendAvailable(backendApiAvailable);
    liveMonitor.setBackendAvailable(backendApiAvailable);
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
      const syncState = createPeriodicStateSyncHandler({
        readJson,
        dashboard,
        globe,
        onClockOffset: (offsetMs) => {
          clockOffsetMs = offsetMs;
        },
      });
      setInterval(async () => {
        try {
          await syncState();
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
