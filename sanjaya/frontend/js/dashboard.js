import {
  classifyCatalogueRecord,
  classifyObjectFreshness,
  computeGlobalFreshnessState,
  deriveOrbitalParameters,
  hasValidPropagatedState,
  parseUtcTimestampMs,
} from "./orbit_math.js";
import {
  classifyConjunctionEventTemporal,
  filterAndSortConjunctionEvents,
  formatN2YOComparisonSummary,
} from "./retasking_helpers.js";

export {
  classifyCatalogueRecord,
  classifyObjectFreshness,
  computeGlobalFreshnessState,
  deriveOrbitalParameters,
  hasValidPropagatedState,
};

const categories = {
  satellite: "SATELLITE",
  debris: "DEBRIS",
  unknown: "UNCLASSIFIED",
};

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

export function formatUtc(value) {
  if (!value) return "—";
  const ms = parseUtcTimestampMs(value);
  if (ms == null) return String(value);
  return new Date(ms).toISOString().replace("T", " ").replace("Z", " UTC").slice(0, 24);
}

export function formatRiskBandDisplay(band) {
  const raw = String(band ?? "").trim();
  const upper = raw.toUpperCase();
  if (upper.includes("HIGH")) return { label: "High", tone: "tone-high", raw };
  if (upper.includes("MEDIUM")) return { label: "Medium", tone: "tone-medium", raw };
  if (upper.includes("LOW")) return { label: "Low", tone: "tone-low", raw };
  if (upper.includes("MONITOR")) return { label: "Monitor", tone: "tone-monitor", raw };
  return { label: raw || "Unspecified", tone: "tone-low", raw };
}

export function formatNumber(value, digits = 3) {
  const number = Number(value);
  return Number.isFinite(number) ? number.toLocaleString("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }) : "—";
}

const EVENT_ROW_LIMIT = 100;

export function describeScreeningScope(
  metadata,
  shownCount,
  nowMs = Date.now(),
  screeningStatus = null,
  temporalSummary = null,
) {
  if (metadata?.screening_scope !== "FULL_CATALOGUE") {
    return "Screening scope not recorded in this event file.";
  }
  const minute = (value) => String(value).slice(0, 16).replace("T", " ");
  const startMs = Date.parse(metadata.window_start_utc);
  const endMs = Date.parse(metadata.window_end_utc);
  const wholePast = Number.isFinite(endMs) && endMs < nowMs;
  const partialElapsed = !wholePast && Number.isFinite(startMs) && startMs < nowMs
    && (Number(temporalSummary?.historicalCount || 0) > 0 || Boolean(screeningStatus?.partial_elapsed_window));

  let windowNote = "";
  if (wholePast) {
    windowNote = " (this window has passed)";
  } else if (partialElapsed) {
    const histCount = Number(temporalSummary?.historicalCount ?? screeningStatus?.elapsed_event_count ?? 0);
    windowNote = histCount > 0
      ? ` (partial window elapsed; ${histCount} historical crossing(s) with TCA <= now UTC)`
      : " (partial window elapsed)";
  }

  let text = `${metadata.objects_screened} objects screened, ${minute(metadata.window_start_utc)} to ${minute(metadata.window_end_utc)} UTC${windowNote}. `
    + `Showing the closest ${shownCount} of ${metadata.event_count} fast crossings. `
    + `${metadata.co_flying_filtered_count} slow pairs (below 1 km/s) are not listed.`;

  if (temporalSummary?.temporalFilter === "upcoming" && Number(temporalSummary?.historicalCount || 0) > 0) {
    text += ` Upcoming filter excludes ${temporalSummary.historicalCount} past crossing(s).`;
  }

  const status = screeningStatus?.status ? String(screeningStatus.status).toUpperCase() : "";
  if (status === "FAILED") {
    const err = screeningStatus?.last_error ? ` (${screeningStatus.last_error})` : "";
    text += ` Warning: Latest screening failed${err}; displaying prior snapshot.`;
  } else if (
    status === "STALE_CATALOGUE_MISMATCH"
    || screeningStatus?.catalogue_matches_screening === false
  ) {
    text += " Warning: Results were screened against a prior catalogue snapshot; refresh or re-screen to compute current crossings.";
  }

  if (screeningStatus?.elements_stale === true) {
    text += " Notice: underlying orbital elements are STALE (>= 48h); recent screening does not make orbit elements fresh.";
  }
  return text;
}

export function describeEventContext(event) {
  const retaskingSupported = event?.retasking_supported === true;
  const notes = [];
  if (event?.tca_at_window_edge) {
    notes.push("The smallest separation is at the edge of the screening window, so the true closest approach may fall outside it.");
  }
  notes.push(retaskingSupported
    ? "Retasking opens a fixed replay of this pair with simulated measurements."
    : "No retasking replay exists for this pair.");
  return { retaskingSupported, note: notes.join(" ") };
}

function cleanIdentityField(value) {
  if (value === null || value === undefined) return "";
  return String(value).trim();
}

export function normalizeObjectIdentity(obj) {
  const name = cleanIdentityField(obj?.object_name ?? obj?.OBJECT_NAME);
  const norad = cleanIdentityField(obj?.norad_cat_id ?? obj?.NORAD_CAT_ID);
  const objectId = cleanIdentityField(obj?.object_id ?? obj?.OBJECT_ID);
  return {
    name: name || "Not available",
    norad: norad || "Not available",
    objectId: objectId || "Not available",
  };
}

export function renderConjunctionPairCellHtml(event) {
  const a = normalizeObjectIdentity(event?.object_a);
  const b = normalizeObjectIdentity(event?.object_b);
  const renderObject = (obj, role, roleClass) => `
    <span class="pair-obj ${roleClass}">
      <span class="pair-obj-line">
        <span class="pair-obj-role">${escapeHtml(role)}</span>
        <strong class="pair-obj-name">${escapeHtml(obj.name)}</strong>
      </span>
      <small class="pair-obj-meta">NORAD ${escapeHtml(obj.norad)} · COSPAR ${escapeHtml(obj.objectId)}</small>
    </span>`;
  return `
    <div class="pair-cell">
      ${renderObject(a, "A", "pair-obj-a")}
      <span class="pair-sep" aria-hidden="true">↔</span>
      ${renderObject(b, "B", "pair-obj-b")}
    </div>`;
}

export function renderEventIdentityHtml(event) {
  const a = normalizeObjectIdentity(event?.object_a);
  const b = normalizeObjectIdentity(event?.object_b);
  const formatCompactEpoch = (value) => {
    const ms = parseUtcTimestampMs(value);
    if (ms == null) return String(value);
    return `${new Date(ms).toISOString().replace("T", " ").slice(0, 19)} UTC`;
  };
  const renderCard = (rawObj, obj, label, roleClass) => {
    const epochRaw = cleanIdentityField(rawObj?.epoch ?? rawObj?.EPOCH);
    const freshnessRaw = cleanIdentityField(rawObj?.data_freshness ?? rawObj?.DATA_FRESHNESS);
    let extraHtml = "";
    if (epochRaw || freshnessRaw) {
      const epochText = epochRaw ? formatCompactEpoch(epochRaw) : "Not available";
      const freshnessText = freshnessRaw || "Not available";
      extraHtml = `
      <div class="event-obj-meta-extra">Epoch: ${escapeHtml(epochText)} · Freshness: <span class="event-freshness-tag">${escapeHtml(freshnessText)}</span> · No OMM Cov</div>`;
    }
    return `
    <div class="event-obj-card ${roleClass}">
      <span class="event-obj-role">${escapeHtml(label)}</span>
      <strong class="event-obj-name">${escapeHtml(obj.name)}</strong>
      <div class="event-obj-ids">
        <span>NORAD ${escapeHtml(obj.norad)}</span>
        <span>COSPAR ${escapeHtml(obj.objectId)}</span>
      </div>${extraHtml}
    </div>`;
  };
  return `${renderCard(event?.object_a, a, "OBJECT A", "event-obj-a")}${renderCard(event?.object_b, b, "OBJECT B", "event-obj-b")}`;
}

export class Dashboard {
  constructor(globe) {
    this.globe = globe;
    this.catalogue = [];
    this.positionData = null;
    this.eventsData = null;
    this.positionsByNorad = new Map();
    this.filteredObjects = [];
    this.activeFilter = "all";
    this.eventFilters = { band: "all", sortBy: "miss", search: "", temporal: "all" };
    this.clockOffsetMs = 0;
    this._lastTemporalSplitKey = null;
    this.backendAvailable = true;
    this.exportInFlight = false;
    this.n2yoInFlight = false;
    this.selectedNorad = null;
    this.selectedEventIds = null;
    this.freshness = null;
    this.activeView = "operational";
    this.onManualRefresh = null;
    this.onViewChange = null;
    this.onOpenRetasking = null;
    this.onOpenDecisionLab = null;
    this.onSelectableEventsChange = null;
    this.selectedEventObj = null;

    this.objectSearch = document.querySelector("#object-search");
    this.objectList = document.querySelector("#object-list");
    this.listEmpty = document.querySelector("#list-empty");
  }

  setBackendAvailable(available) {
    this.backendAvailable = Boolean(available);
    this._syncExportButtons();
    this._syncN2YOControls();
  }

  closeEventDetail() {
    document.querySelector("#event-detail").hidden = true;
    document.querySelectorAll("#events-body tr").forEach((item) => item.classList.remove("active"));
    this.selectedEventIds = null;
    this.globe.highlightObjects([]);
  }

  // The globe strip describes the selected object, like the details panel.
  // With nothing selected it falls back to the newest element and says so.
  _renderElementAge() {
    const norad = this.selectedNorad;
    let epoch = this.freshness?.orbital_element_epoch?.latest;
    let ageHours = this.freshness?.orbital_element_epoch?.latest_age_hours;
    let prefix = "Newest epoch";

    if (norad) {
      const record = this.catalogue.find((item) => String(item.NORAD_CAT_ID) === norad);
      const position = this.positionsByNorad.get(norad);
      epoch = record?.EPOCH || position?.propagations?.epoch?.timestamp;
      const own = classifyObjectFreshness(record || { EPOCH: epoch }, Boolean(position || record));
      ageHours = own.ageHours;
      prefix = "Epoch";
      const panelAge = document.querySelector("#selected-object-freshness");
      if (panelAge) panelAge.textContent = own.label;
    }

    const globeEpoch = document.querySelector("#globe-epoch");
    if (globeEpoch) globeEpoch.textContent = epoch ? `${prefix} ${formatUtc(epoch)}` : "Epoch —";
    const globeAge = document.querySelector("#globe-freshness");
    if (globeAge) globeAge.textContent = `Elem age ${ageHours != null ? `${ageHours.toFixed(1)}h` : "—"}`;
  }

  setActiveView(view = "operational") {
    if (this.selectedEventIds) this.closeEventDetail();
    const validViews = new Set(["operational", "catalogue", "conjunctions", "retasking", "decision-lab", "live-data", "learn"]);
    const nextView = validViews.has(view) ? view : "operational";
    this.activeView = nextView;
    document.querySelectorAll(".nav-item").forEach((item) => {
      item.classList.toggle("active", item.dataset.view === nextView);
    });
    const shell = document.querySelector(".app-shell");
    if (shell) shell.setAttribute("data-view", nextView);

    const isRetasking = nextView === "retasking";
    const rail = document.querySelector("#retasking-rail");
    const workspace = document.querySelector("#retasking-workspace");
    if (rail) rail.hidden = !isRetasking;
    if (workspace) workspace.hidden = !isRetasking;

    const decisionLabWorkspace = document.querySelector("#decision-lab-workspace");
    if (decisionLabWorkspace) decisionLabWorkspace.hidden = nextView !== "decision-lab";

    const liveDataWorkspace = document.querySelector("#live-data-workspace");
    if (liveDataWorkspace) liveDataWorkspace.hidden = nextView !== "live-data";

    const learnWorkspace = document.querySelector("#learn-workspace");
    if (learnWorkspace) learnWorkspace.hidden = nextView !== "learn";

    if (typeof window !== "undefined" && typeof window.requestAnimationFrame === "function") {
      window.requestAnimationFrame(() => {
        if (typeof this.globe?._handleResize === "function") {
          this.globe._handleResize();
        }
      });
    }
    if (typeof this.onViewChange === "function") {
      this.onViewChange(nextView);
    }
  }

  bindEvents() {
    this.objectSearch.addEventListener("input", () => this.applyObjectFilter());
    document.querySelectorAll(".filter").forEach((button) => {
      button.addEventListener("click", () => {
        document.querySelectorAll(".filter").forEach((item) => item.classList.remove("active"));
        button.classList.add("active");
        this.activeFilter = button.dataset.filter;
        this.applyObjectFilter();
      });
    });

    document.querySelector(".brand")?.addEventListener("click", (event) => {
      event.preventDefault();
      this.setActiveView("operational");
    });

    document.querySelectorAll(".nav-item").forEach((button) => {
      button.addEventListener("click", () => {
        this.setActiveView(button.dataset.view || "operational");
      });
    });

    document.querySelector("#open-retasking-demo")?.addEventListener("click", () => {
      this.setActiveView("retasking");
    });
    document.querySelector("#investigate-in-retasking")?.addEventListener("click", () => {
      if (typeof this.onOpenRetasking === "function" && this.selectedEventObj) {
        this.onOpenRetasking(this.selectedEventObj);
      }
      this.setActiveView("retasking");
    });
    document.querySelector("#investigate-in-decision-lab")?.addEventListener("click", () => {
      if (typeof this.onOpenDecisionLab === "function" && this.selectedEventObj) {
        this.onOpenDecisionLab(this.selectedEventObj);
      }
      this.setActiveView("decision-lab");
    });
    document.querySelector("#zoom-in").addEventListener("click", () => this.globe.zoom(-0.28));
    document.querySelector("#zoom-out").addEventListener("click", () => this.globe.zoom(0.28));
    document.querySelector("#reset-view").addEventListener("click", () => this.globe.resetView());
    const toggleOrbit = document.querySelector("#toggle-orbit");
    if (toggleOrbit) {
      toggleOrbit.addEventListener("click", (event) => {
        event.currentTarget.classList.toggle("active");
        this.globe.setOrbitVisible(event.currentTarget.classList.contains("active"));
      });
    }
    const orbitWindow = document.querySelector("#orbit-window");
    if (orbitWindow) {
      orbitWindow.addEventListener("change", (event) => {
        this.globe.setPredictionWindow(event.target.value);
      });
    }
    document.querySelector("#toggle-labels").addEventListener("click", (event) => {
      event.currentTarget.classList.toggle("active");
      this.globe.setShowAllLabels(event.currentTarget.classList.contains("active"));
    });
    document.querySelector("#close-event-detail").addEventListener("click", () => this.closeEventDetail());

    const freshnessToggle = document.querySelector("#freshness-toggle");
    const freshnessPanel = document.querySelector("#freshness-panel");
    if (freshnessToggle && freshnessPanel) {
      freshnessToggle.addEventListener("click", () => {
        const nextHidden = !freshnessPanel.hidden;
        freshnessPanel.hidden = nextHidden;
        freshnessToggle.classList.toggle("active", !nextHidden);
        freshnessToggle.setAttribute("aria-expanded", String(!nextHidden));
      });
    }

    const refreshBtn = document.querySelector("#refresh-data");
    if (refreshBtn) {
      refreshBtn.addEventListener("click", () => {
        if (typeof this.onManualRefresh === "function") {
          this.onManualRefresh();
        }
      });
    }

    const temporalEl = document.querySelector("#events-temporal-filter");
    if (temporalEl) {
      if (temporalEl.value) {
        this.eventFilters.temporal = temporalEl.value;
      }
      temporalEl.addEventListener("change", (event) => {
        this._temporalChosenByUser = true;
        this.eventFilters.temporal = event.target?.value || "all";
        this.renderEvents();
      });
    }
    document.querySelector("#events-band-filter")?.addEventListener("change", (event) => {
      this.eventFilters.band = event.target?.value || "all";
      this.renderEvents();
    });
    document.querySelector("#events-sort-by")?.addEventListener("change", (event) => {
      this.eventFilters.sortBy = event.target?.value || "miss";
      this.renderEvents();
    });
    document.querySelector("#events-search")?.addEventListener("input", (event) => {
      this.eventFilters.search = event.target?.value || "";
      this.renderEvents();
    });
    document.querySelector("#events-export-csv-btn")?.addEventListener("click", () => {
      this.exportConjunctions("csv");
    });
    document.querySelector("#events-export-json-btn")?.addEventListener("click", () => {
      this.exportConjunctions("json");
    });
    document.querySelector("#n2yo-compare-btn")?.addEventListener("click", () => {
      this.compareSelectedWithN2YO();
    });
  }

  setData(catalogue, positionData, eventsData) {
    this.catalogue = catalogue || [];
    this.positionData = positionData;
    this.eventsData = eventsData;
    const validEntries = (positionData?.results || []).filter((object) => hasValidPropagatedState(object));
    this.positionsByNorad = new Map(
      validEntries.map((object) => [String(object.norad_cat_id), object]),
    );

    this.updateStats();
    this.renderEvents();
    this.applyObjectFilter();
  }

  setClockOffset(offsetMs = 0) {
    const n = Number(offsetMs);
    this.clockOffsetMs = Number.isFinite(n) ? n : 0;
  }

  _currentReferenceMs() {
    const srvMs = parseUtcTimestampMs(this.freshness?.conjunction_screening?.current_utc);
    if (srvMs != null && Math.abs(Date.now() + this.clockOffsetMs - srvMs) <= 120000) {
      return srvMs;
    }
    return Date.now() + (this.clockOffsetMs || 0);
  }

  updatePositionsOnly(positionData, freshness = null) {
    this.positionData = positionData;
    const validEntries = (positionData?.results || []).filter((object) => hasValidPropagatedState(object));
    this.positionsByNorad = new Map(
      validEntries.map((object) => [String(object.norad_cat_id), object]),
    );
    document.querySelector("#propagated-count").textContent = String(this.positionsByNorad.size);
    if (freshness) this.setFreshness(freshness);
    else this._syncTemporalRenderIfSplitChanged();
  }

  _syncTemporalRenderIfSplitChanged() {
    const events = this.eventsData?.events;
    if (!Array.isArray(events) || !events.length || this._lastTemporalSplitKey === null) return;
    const nowMs = this._currentReferenceMs();
    let up = 0;
    for (const ev of events) {
      if (classifyConjunctionEventTemporal(ev, nowMs).isUpcoming) up += 1;
    }
    const nextKey = `${up}:${events.length}`;
    if (nextKey !== this._lastTemporalSplitKey) {
      this.renderEvents();
    }
  }

  setFreshness(freshness) {
    if (!freshness) return;
    this.freshness = freshness;
    const state = freshness.freshness_state || "LAST KNOWN DATA";
    const statusText = document.querySelector("#system-status-text");
    const statusDot = document.querySelector("#system-status-dot");
    const badge = document.querySelector("#freshness-badge");

    const isError = state === "SOURCE UNAVAILABLE";
    const isWarn = state === "DATA REFRESH DUE" || state === "LAST KNOWN DATA" || state === "STALE ELEMENTS";

    if (statusText) statusText.textContent = state;
    if (statusDot) {
      statusDot.classList.toggle("error", isError);
      statusDot.classList.toggle("warn", !isError && isWarn);
    }
    if (badge) {
      badge.textContent = state;
      badge.className = "freshness-badge" + (isError ? " error" : isWarn ? " warn" : "");
    }

    const retrievalEl = document.querySelector("#freshness-retrieval");
    if (retrievalEl) {
      const age = freshness.retrieval_age_hours;
      retrievalEl.textContent = freshness.last_provider_retrieval_utc
        ? `${formatUtc(freshness.last_provider_retrieval_utc)}${age != null ? ` (${age.toFixed(1)}h)` : ""}`
        : "Unavailable";
    }

    const elemEl = document.querySelector("#freshness-element-epoch");
    const latestEpoch = freshness.orbital_element_epoch?.latest;
    const elemAge = freshness.orbital_element_epoch?.latest_age_hours;
    if (elemEl) {
      elemEl.textContent = latestEpoch
        ? `${formatUtc(latestEpoch)}${elemAge != null ? ` (${elemAge.toFixed(1)}h)` : ""}`
        : "—";
    }

    const propEl = document.querySelector("#freshness-propagation");
    if (propEl) {
      propEl.textContent = freshness.last_successful_propagation_utc
        ? formatUtc(freshness.last_successful_propagation_utc)
        : "—";
    }

    const screenEl = document.querySelector("#freshness-screening");
    if (screenEl) {
      const baseTs = freshness.last_conjunction_screening_utc
        ? formatUtc(freshness.last_conjunction_screening_utc)
        : "—";
      const scStatus = freshness.conjunction_screening?.status;
      if (scStatus === "FAILED") {
        screenEl.textContent = `${baseTs} (Screening failed)`;
      } else if (scStatus === "STALE_CATALOGUE_MISMATCH") {
        screenEl.textContent = `${baseTs} (Prior catalogue)`;
      } else if (scStatus === "HISTORICAL_WINDOW") {
        screenEl.textContent = `${baseTs} (Window passed)`;
      } else if (freshness.conjunction_screening?.elements_stale) {
        screenEl.textContent = `${baseTs} (Stale OMM inputs)`;
      } else {
        screenEl.textContent = baseTs;
      }
    }
    this._syncTemporalRenderIfSplitChanged();

    this._renderElementAge();

    const sourcesEl = document.querySelector("#freshness-sources");
    if (sourcesEl) {
      sourcesEl.replaceChildren();
      const ctGroups = freshness.sources?.celestrak?.groups || [];
      for (const g of ctGroups) {
        const chip = document.createElement("span");
        const isCached = Boolean(g.skipped && !g.forbidden_403 && Number(g.valid || 0) > 0);
        const hasRealErr = Boolean((g.error && !isCached && !g.forbidden_403) || g.forbidden_403);
        chip.className = "freshness-source-chip" + (hasRealErr ? " err" : "");
        const count = g.valid ?? g.received ?? 0;
        const suffix = g.forbidden_403
          ? "403 POLICY SKIP"
          : isCached
            ? `CACHED (${count})`
            : g.error
              ? "ERR"
              : `${count}`;
        chip.textContent = `CelesTrak:${g.group} (${suffix})`;
        sourcesEl.appendChild(chip);
      }

      const counts = freshness.object_freshness_counts;
      if (counts) {
        const chip = document.createElement("span");
        chip.className = "freshness-source-chip";
        chip.textContent = `OMM Ages: ${counts.fresh} fresh · ${counts.aging} aging · ${counts.stale} stale`;
        sourcesEl.appendChild(chip);
      }

      const st = freshness.sources?.space_track;
      if (st) {
        const chip = document.createElement("span");
        chip.className = "freshness-source-chip";
        chip.textContent = `Space-Track: ${st.configured ? (st.authenticated ? "CONNECTED" : "STANDBY") : "NOT CONFIGURED"}`;
        sourcesEl.appendChild(chip);
      }

      const n2 = freshness.sources?.n2yo;
      if (n2) {
        const chip = document.createElement("span");
        chip.className = "freshness-source-chip";
        chip.textContent = `N2YO: ${n2.configured ? "ENABLED" : "NOT CONFIGURED"}`;
        sourcesEl.appendChild(chip);
      }
    }

    const noteEl = document.querySelector("#freshness-note");
    if (noteEl && freshness.prediction_notice) {
      noteEl.textContent = freshness.prediction_notice;
    }

    this._syncN2YOControls();
  }

  refreshSelectedTelemetry(propagationUtcIso = null) {
    if (propagationUtcIso) {
      const propEl = document.querySelector("#freshness-propagation");
      if (propEl) propEl.textContent = formatUtc(propagationUtcIso);
    }
    if (!this.selectedNorad) return;

    const entity = this.globe?.entities?.get(this.selectedNorad);
    const liveObject = entity?.objectData || this.positionsByNorad.get(this.selectedNorad);
    const catalogueRecord = this.catalogue.find((record) => String(record.NORAD_CAT_ID) === this.selectedNorad);
    const current = liveObject?.propagations?.current_utc;
    const position = current?.teme_position_km;
    const velocity = current?.teme_velocity_km_s;

    if (position) {
      document.querySelector("#pos-x").textContent = formatNumber(position.x);
      document.querySelector("#pos-y").textContent = formatNumber(position.y);
      document.querySelector("#pos-z").textContent = formatNumber(position.z);
    }
    if (velocity) {
      document.querySelector("#vel-x").textContent = formatNumber(velocity.vx);
      document.querySelector("#vel-y").textContent = formatNumber(velocity.vy);
      document.querySelector("#vel-z").textContent = formatNumber(velocity.vz);
    }
    const orbital = deriveOrbitalParameters(catalogueRecord, liveObject);
    if (orbital.altitudeKm != null) {
      document.querySelector("#orb-altitude").textContent = `${formatNumber(orbital.altitudeKm, 1)} km`;
    }
  }

  updateStats() {
    document.querySelector("#catalogue-count").textContent = String(this.catalogue.length);
    document.querySelector("#omm-count").textContent = String(this.catalogue.length);
    document.querySelector("#propagated-count").textContent = String(this.positionsByNorad.size);
    const events = this.eventsData?.events || [];
    const screenedCount = this.eventsData?.metadata?.event_count ?? events.length;
    document.querySelector("#conjunction-count").textContent = String(screenedCount);
  }

  applyObjectFilter() {
    const query = this.objectSearch.value.trim().toLowerCase();
    this.filteredObjects = this.catalogue.filter((record) => {
      const name = String(record.OBJECT_NAME || "").toLowerCase();
      const norad = String(record.NORAD_CAT_ID || "").toLowerCase();
      const objectId = String(record.OBJECT_ID || "").toLowerCase();
      const matchesSearch = !query || name.includes(query) || norad.includes(query) || objectId.includes(query);
      const category = classifyCatalogueRecord(record);
      const matchesCategory = this.activeFilter === "all" || category === this.activeFilter;
      return matchesSearch && matchesCategory;
    });

    this.renderObjectList();
  }

  renderObjectList() {
    this.objectList.innerHTML = "";
    this.listEmpty.hidden = this.filteredObjects.length !== 0;

    const displayed = this.filteredObjects.slice(0, 300);
    const capNote = document.querySelector("#object-list-cap-note");
    if (capNote) {
      if (this.filteredObjects.length > displayed.length) {
        capNote.hidden = false;
        capNote.textContent = `Showing ${displayed.length} of ${this.filteredObjects.length} — refine search to narrow`;
      } else {
        capNote.hidden = true;
        capNote.textContent = "";
      }
    }

    for (const record of displayed) {
      const identity = normalizeObjectIdentity(record);
      const norad = String(record.NORAD_CAT_ID ?? "");
      const category = classifyCatalogueRecord(record);
      const isPropagated = this.positionsByNorad.has(norad);
      const freshness = classifyObjectFreshness(record, isPropagated);
      const button = document.createElement("button");
      button.className = "object-row" + (this.selectedNorad === norad ? " active" : "");
      button.type = "button";
      button.dataset.norad = norad;
      const ageHint = freshness.ageHours != null ? `OMM epoch ${freshness.ageHours.toFixed(1)}h ago` : "Epoch unknown";
      button.title = `${identity.name} · NORAD ${identity.norad} · COSPAR ${identity.objectId} · ${ageHint}`;
      button.innerHTML = `
        <span class="object-marker ${escapeHtml(category)}"></span>
        <span class="object-row-main">
          <strong>${escapeHtml(identity.name)}</strong>
          <small>NORAD ${escapeHtml(identity.norad)} · COSPAR ${escapeHtml(identity.objectId)}</small>
        </span>
        <span class="object-status ${escapeHtml(freshness.tone)}">${escapeHtml(freshness.code)}</span>`;
      button.addEventListener("click", () => this.selectObject(norad));
      this.objectList.appendChild(button);
    }
  }

  _syncActiveObjectRow() {
    this.objectList.querySelectorAll(".object-row").forEach((button) => {
      button.classList.toggle("active", button.dataset.norad === this.selectedNorad);
    });
  }

  selectObject(norad) {
    const noradText = String(norad);
    this.selectedNorad = noradText;
    this._syncActiveObjectRow();

    if (this.selectedEventIds) {
      this.selectedEventIds = null;
      document.querySelectorAll("#events-body tr").forEach((item) => item.classList.remove("active"));
      const eventDetail = document.querySelector("#event-detail");
      if (eventDetail) eventDetail.hidden = true;
    }

    const catalogueRecord = this.catalogue.find((record) => String(record.NORAD_CAT_ID) === noradText);
    const positionObject = this.positionsByNorad.get(noradText);
    const category = classifyCatalogueRecord(catalogueRecord);

    const identity = normalizeObjectIdentity({
      object_name: catalogueRecord?.OBJECT_NAME ?? positionObject?.object_name,
      norad_cat_id: catalogueRecord?.NORAD_CAT_ID ?? positionObject?.norad_cat_id ?? noradText,
      object_id: catalogueRecord?.OBJECT_ID ?? positionObject?.object_id,
    });

    document.querySelector("#selected-empty").hidden = true;
    document.querySelector("#selected-content").hidden = false;
    document.querySelector("#selected-name").textContent = identity.name;

    const categoryTag = document.querySelector("#object-category");
    categoryTag.className = `category-tag ${category}`;
    categoryTag.textContent = categories[category];

    document.querySelector("#selected-norad").textContent = identity.norad;
    document.querySelector("#selected-intldes").textContent = identity.objectId;

    const epoch = catalogueRecord?.EPOCH || positionObject?.propagations?.epoch?.timestamp;
    document.querySelector("#selected-epoch").textContent = formatUtc(epoch);
    this._renderElementAge();

    const orbital = deriveOrbitalParameters(catalogueRecord, positionObject);
    document.querySelector("#orb-altitude").textContent = orbital.altitudeKm != null ? `${formatNumber(orbital.altitudeKm, 1)} km` : "—";
    document.querySelector("#orb-period").textContent = orbital.periodMinutes != null ? `${formatNumber(orbital.periodMinutes, 2)} min` : "—";
    document.querySelector("#orb-inclination").textContent = orbital.inclinationDeg != null ? `${formatNumber(orbital.inclinationDeg, 2)}°` : "—";
    document.querySelector("#orb-eccentricity").textContent = orbital.eccentricity != null ? formatNumber(orbital.eccentricity, 6) : "—";

    const current = positionObject?.propagations?.current_utc;
    const position = current?.teme_position_km;
    const velocity = current?.teme_velocity_km_s;
    document.querySelector("#pos-x").textContent = position ? formatNumber(position.x) : "—";
    document.querySelector("#pos-y").textContent = position ? formatNumber(position.y) : "—";
    document.querySelector("#pos-z").textContent = position ? formatNumber(position.z) : "—";
    document.querySelector("#vel-x").textContent = velocity ? formatNumber(velocity.vx) : "—";
    document.querySelector("#vel-y").textContent = velocity ? formatNumber(velocity.vy) : "—";
    document.querySelector("#vel-z").textContent = velocity ? formatNumber(velocity.vz) : "—";

    const sourceGroups = catalogueRecord?.SOURCE_GROUPS || [];
    document.querySelector("#source-groups").innerHTML = sourceGroups.length
      ? sourceGroups.map((group) => `<span class="source-chip">${escapeHtml(group)}</span>`).join("")
      : '<span class="source-chip">No source metadata</span>';

    this._resetN2YOResult();
    this._syncN2YOControls();

    if (positionObject || catalogueRecord) {
      this.globe.showTrajectory(norad, catalogueRecord || null);
    }
  }

  _resetN2YOResult() {
    const resultEl = document.querySelector("#n2yo-compare-result");
    if (!resultEl) return;
    if (this.freshness?.sources?.n2yo?.configured === false) {
      resultEl.hidden = false;
      resultEl.className = "n2yo-compare-result muted";
      resultEl.textContent = "NOT CONFIGURED";
    } else {
      resultEl.hidden = true;
      resultEl.className = "n2yo-compare-result";
      resultEl.textContent = "";
    }
  }

  _syncN2YOControls() {
    const btn = document.querySelector("#n2yo-compare-btn");
    const resultEl = document.querySelector("#n2yo-compare-result");
    const configured = Boolean(this.freshness?.sources?.n2yo?.configured);

    if (btn) {
      btn.disabled = this.n2yoInFlight || !this.backendAvailable || !configured || !this.selectedNorad;
      btn.textContent = this.n2yoInFlight ? "Checking N2YO…" : "Compare N2YO Position";
      if (!this.backendAvailable) {
        btn.title = "Backend API unavailable in static mode";
      } else if (!configured) {
        btn.title = "N2YO_API_KEY not configured on backend";
      } else if (!this.selectedNorad) {
        btn.title = "Select an orbital object to compare";
      } else {
        btn.title = "Fetch optional external N2YO position for this NORAD ID";
      }
    }

    if (resultEl && !this.n2yoInFlight) {
      if (this.freshness?.sources?.n2yo?.configured === false && (!resultEl.textContent || resultEl.hidden)) {
        resultEl.hidden = false;
        resultEl.className = "n2yo-compare-result muted";
        resultEl.textContent = "NOT CONFIGURED";
      } else if (
        configured &&
        (resultEl.textContent === "NOT CONFIGURED" || resultEl.textContent.startsWith("EXTERNAL N2YO: NOT CONFIGURED"))
      ) {
        resultEl.hidden = true;
        resultEl.className = "n2yo-compare-result";
        resultEl.textContent = "";
      }
    }
  }

  async compareSelectedWithN2YO() {
    const resultEl = document.querySelector("#n2yo-compare-result");
    if (!this.selectedNorad) {
      if (resultEl) {
        resultEl.hidden = false;
        resultEl.className = "n2yo-compare-result muted";
        resultEl.textContent = "Select an object first.";
      }
      return null;
    }

    const configured = Boolean(this.freshness?.sources?.n2yo?.configured);
    if (!configured) {
      if (resultEl) {
        resultEl.hidden = false;
        resultEl.className = "n2yo-compare-result muted";
        resultEl.textContent = formatN2YOComparisonSummary({
          available: false,
          reason: "N2YO_API_KEY not configured on backend",
        });
      }
      this._syncN2YOControls();
      return null;
    }

    if (!this.backendAvailable) {
      if (resultEl) {
        resultEl.hidden = false;
        resultEl.className = "n2yo-compare-result error";
        resultEl.textContent = formatN2YOComparisonSummary({
          available: false,
          reason: "Backend API unavailable in static mode",
        });
      }
      this._syncN2YOControls();
      return null;
    }

    if (this.n2yoInFlight) return null;

    const targetNorad = this.selectedNorad;
    this.n2yoInFlight = true;
    this._syncN2YOControls();
    if (resultEl) {
      resultEl.hidden = false;
      resultEl.className = "n2yo-compare-result muted";
      resultEl.textContent = "Querying N2YO cross-check…";
    }

    try {
      const response = await fetch(`/api/compare/n2yo?norad_id=${encodeURIComponent(targetNorad)}`, {
        cache: "no-store",
      });
      const text = typeof response.text === "function"
        ? await response.text()
        : JSON.stringify(await response.json());
      let payload = null;
      try {
        payload = text ? JSON.parse(text) : null;
      } catch {
        payload = null;
      }
      if (!response.ok) {
        const reason = payload?.reason || payload?.error || `HTTP ${response.status}`;
        throw new Error(reason);
      }
      if (!payload || typeof payload !== "object") {
        throw new Error("Invalid JSON response from /api/compare/n2yo");
      }

      if (this.selectedNorad === targetNorad && resultEl) {
        const sgp4Object = this.positionsByNorad.get(targetNorad) || null;
        resultEl.hidden = false;
        resultEl.className = payload.available === true
          ? "n2yo-compare-result ok"
          : "n2yo-compare-result muted";
        resultEl.textContent = formatN2YOComparisonSummary(payload, sgp4Object);
      }
      return payload;
    } catch (err) {
      if (this.selectedNorad === targetNorad && resultEl) {
        resultEl.hidden = false;
        resultEl.className = "n2yo-compare-result error";
        resultEl.textContent = formatN2YOComparisonSummary({
          available: false,
          reason: err?.message || "N2YO request failed",
        });
      }
      return null;
    } finally {
      this.n2yoInFlight = false;
      this._syncN2YOControls();
    }
  }

  _syncExportButtons(totalEventsCount = null) {
    const count = totalEventsCount != null ? totalEventsCount : (this.eventsData?.events || []).length;
    const enabled = Boolean(this.backendAvailable) && count > 0 && !this.exportInFlight;
    const disabledReason = !this.backendAvailable
      ? "Backend conjunction export unavailable in static mode"
      : count === 0
        ? "No conjunction events to export"
        : "";

    for (const [sel, fmt] of [
      ["#events-export-csv-btn", "CSV"],
      ["#events-export-json-btn", "JSON"],
    ]) {
      const btn = document.querySelector(sel);
      if (!btn) continue;
      btn.disabled = !enabled;
      btn.title = enabled ? `Export conjunction events (${fmt})` : disabledReason;
    }
  }

  _setExportStatus(message, { error = false, hidden = false } = {}) {
    const statusEl = document.querySelector("#events-export-status");
    if (!statusEl) return;
    statusEl.hidden = hidden;
    statusEl.className = error ? "events-export-status error" : "events-export-status";
    statusEl.textContent = message;
  }

  async exportConjunctions(format = "csv") {
    const fmtNorm = String(format || "csv").trim().toLowerCase();
    if (fmtNorm !== "csv" && fmtNorm !== "json") return null;

    const events = this.eventsData?.events || [];
    if (!this.backendAvailable) {
      this._setExportStatus("Export unavailable: backend API offline.", { error: true });
      return null;
    }
    if (events.length === 0) {
      this._setExportStatus("No conjunction events available to export.", { error: true });
      return null;
    }
    if (this.exportInFlight) return null;

    const params = new URLSearchParams({ format: fmtNorm });
    const band = String(this.eventFilters?.band || "all").trim().toLowerCase();
    if (band === "high" || band === "medium" || band === "low") {
      params.set("band", band);
    }
    const url = `/api/conjunctions/export?${params.toString()}`;

    this.exportInFlight = true;
    this._syncExportButtons(events.length);
    this._setExportStatus(`Exporting ${fmtNorm.toUpperCase()}…`);

    try {
      const response = await fetch(url, { cache: "no-store" });
      const text = typeof response.text === "function"
        ? await response.text()
        : JSON.stringify(await response.json(), null, 2);

      if (!response.ok) {
        let errMsg = `${url} returned HTTP ${response.status}`;
        try {
          const parsed = JSON.parse(text);
          if (parsed?.error) errMsg = parsed.error;
        } catch {
          // ignore non-JSON error bodies
        }
        throw new Error(errMsg);
      }

      if (fmtNorm === "json") {
        JSON.parse(text);
      }

      const bandSuffix = band === "high" || band === "medium" || band === "low" ? `_${band}` : "";
      const filename = `sanjaya_conjunctions${bandSuffix}.${fmtNorm}`;
      if (
        typeof document.createElement === "function" &&
        typeof Blob !== "undefined" &&
        typeof URL !== "undefined" &&
        typeof URL.createObjectURL === "function"
      ) {
        const mime = fmtNorm === "csv" ? "text/csv;charset=utf-8" : "application/json;charset=utf-8";
        const blobUrl = URL.createObjectURL(new Blob([text], { type: mime }));
        const link = document.createElement("a");
        link.href = blobUrl;
        link.download = filename;
        document.body?.appendChild?.(link);
        link.click?.();
        link.remove?.();
        URL.revokeObjectURL?.(blobUrl);
      }

      this._setExportStatus(`Exported ${filename}`);
      return text;
    } catch (err) {
      this._setExportStatus(`Export failed: ${err?.message || "request failed"}`, { error: true });
      return null;
    } finally {
      this.exportInFlight = false;
      this._syncExportButtons(events.length);
    }
  }

  renderEvents() {
    const events = this.eventsData?.events || [];
    const nowMs = this._currentReferenceMs();
    let upcomingCount = 0;
    let historicalCount = 0;
    for (const ev of events) {
      if (classifyConjunctionEventTemporal(ev, nowMs).isUpcoming) upcomingCount += 1;
      else historicalCount += 1;
    }
    this._lastTemporalSplitKey = `${upcomingCount}:${events.length}`;

    let temporalMode = String(this.eventFilters.temporal || "all").toLowerCase();
    // An untouched default must not blank the table once the whole window has elapsed; a chosen filter is honoured.
    const showingPast = !this._temporalChosenByUser && temporalMode === "upcoming"
      && upcomingCount === 0 && historicalCount > 0;
    if (showingPast) temporalMode = "all";
    const temporalSelect = document.querySelector("#events-temporal-filter");
    if (temporalSelect && !this._temporalChosenByUser && this.eventFilters.temporal) temporalSelect.value = temporalMode;
    const noticeEl = document.querySelector("#events-notice");
    if (noticeEl) {
      const end = this.eventsData?.metadata?.window_end_utc;
      noticeEl.hidden = !showingPast;
      noticeEl.textContent = showingPast
        ? `Screening window ended${end ? ` ${String(end).slice(0, 16).replace("T", " ")} UTC` : ""}. Showing past crossings, not current alerts. Refresh to screen a new window.`
        : "";
    }
    const filtered = filterAndSortConjunctionEvents(events, {
      ...this.eventFilters,
      temporal: temporalMode,
      nowMs,
    });
    const countEl = document.querySelector("#events-count");
    if (countEl) {
      countEl.textContent = showingPast
        ? `0 upcoming · ${historicalCount} past`
        : filtered.length === events.length
          ? String(events.length)
          : `${filtered.length}/${events.length}`;
    }

    const body = document.querySelector("#events-body");
    const empty = document.querySelector("#events-empty");
    if (body) body.innerHTML = "";
    if (empty) {
      empty.hidden = filtered.length !== 0;
      if (events.length > 0 && filtered.length === 0) {
        empty.textContent = temporalMode === "upcoming" && historicalCount > 0
          ? `No upcoming conjunction alerts remain after the current UTC time (${historicalCount} elapsed crossing(s) in this snapshot). Select "All events" or "Historical" to inspect past crossings, or refresh for a new forward window.`
          : "No conjunction events match the current filter.";
      } else {
        empty.textContent = "No conjunction events in the current data.";
      }
    }

    const selectableEvents = filtered.slice(0, EVENT_ROW_LIMIT);
    const shownCount = selectableEvents.length;
    const scopeEl = document.querySelector("#events-scope");
    if (scopeEl) {
      const baseScope = describeScreeningScope(
        this.eventsData?.metadata,
        shownCount,
        nowMs,
        this.freshness?.conjunction_screening ?? null,
        {
          upcomingCount,
          historicalCount,
          temporalFilter: temporalMode,
        },
      );
      scopeEl.textContent = filtered.length === events.length
        ? baseScope
        : `${baseScope} Filtered view: ${filtered.length} of ${events.length} loaded events match.`;
    }

    this._syncExportButtons(events.length);
    if (typeof this.onSelectableEventsChange === "function") {
      this.onSelectableEventsChange(selectableEvents);
    }
    if (!body) return;

    for (const event of selectableEvents) {
      const temp = classifyConjunctionEventTemporal(event, nowMs);
      const temporalBadge = temp.isUpcoming
        ? `<span class="tca-state upcoming">UPCOMING</span>`
        : `<span class="tca-state historical">HISTORICAL</span>`;
      const staleBadge = temp.elementsStale
        ? ` <span class="tca-state stale-elem">STALE OMM</span>`
        : "";
      const row = document.createElement("tr");
      if (temp.isHistorical) row.classList.add("historical-row");
      row.dataset.ids = `${event.object_a.norad_cat_id},${event.object_b.norad_cat_id}`;
      const riskInfo = formatRiskBandDisplay(event.risk_band);
      row.innerHTML = `
        <td>${renderConjunctionPairCellHtml(event)}</td>
        <td>${escapeHtml(formatUtc(event.tca_utc))}<div class="tca-state-row">${temporalBadge}${staleBadge}</div></td>
        <td>${formatNumber(event.miss_distance_km)} km</td>
        <td>${formatNumber(event.relative_velocity_km_s)} km/s</td>
        <td><span class="risk ${escapeHtml(riskInfo.tone)}" title="${escapeHtml(riskInfo.raw)}">${escapeHtml(riskInfo.label)}</span></td>
        <td>›</td>`;
      row.addEventListener("click", () => this.selectEvent(event, row));
      body.appendChild(row);
    }
  }

  selectEvent(event, row) {
    this.selectedEventObj = event || null;
    document.querySelectorAll("#events-body tr").forEach((item) => item.classList.remove("active"));
    row.classList.add("active");

    const nowMs = this._currentReferenceMs();
    const temp = classifyConjunctionEventTemporal(event, nowMs);
    const detail = document.querySelector("#event-detail");
    detail.hidden = false;
    const objA = normalizeObjectIdentity(event?.object_a);
    const objB = normalizeObjectIdentity(event?.object_b);
    document.querySelector("#event-detail-title").textContent =
      `${objA.name} (NORAD ${objA.norad}) ↔ ${objB.name} (NORAD ${objB.norad})${temp.isHistorical ? " · HISTORICAL" : ""}`;
    const identityEl = document.querySelector("#event-objects-identity");
    if (identityEl) {
      identityEl.innerHTML = renderEventIdentityHtml(event);
    }
    document.querySelector("#event-tca").textContent = `${formatUtc(event.tca_utc)} (${temp.isHistorical ? "HISTORICAL" : "UPCOMING"})`;
    document.querySelector("#event-miss").textContent = `${formatNumber(event.miss_distance_km)} km`;
    document.querySelector("#event-relative").textContent = `${formatNumber(event.relative_velocity_km_s)} km/s`;
    const detailRisk = formatRiskBandDisplay(event.risk_band);
    const eventRiskEl = document.querySelector("#event-risk");
    eventRiskEl.textContent = detailRisk.label;
    eventRiskEl.title = detailRisk.raw;
    const whyEl = document.querySelector("#event-alert-why");
    if (whyEl) {
      const miss = formatNumber(event.miss_distance_km);
      const speed = formatNumber(event.relative_velocity_km_s);
      const bandUpper = String(event.risk_band || "").toUpperCase();
      const thresholdKm = Number(this.eventsData?.metadata?.miss_threshold_km);
      const screeningLimit = Number.isFinite(thresholdKm) && thresholdKm > 0 ? formatNumber(thresholdKm, 0) : "10";
      const sepLabel = temp.isHistorical ? "Historical/elapsed separation at TCA" : "Predicted upcoming separation";
      if (bandUpper.includes("HIGH")) {
        whyEl.textContent = `Why this alert triggered: ${sepLabel} (${miss} km) falls inside the 1 km High screening threshold at ${speed} km/s relative speed.`;
      } else if (bandUpper.includes("MEDIUM")) {
        whyEl.textContent = `Why this alert triggered: ${sepLabel} (${miss} km) falls inside the 5 km Medium screening threshold at ${speed} km/s relative speed.`;
      } else if (bandUpper.includes("LOW")) {
        whyEl.textContent = `Why this alert triggered: ${sepLabel} (${miss} km) falls in the 5–${screeningLimit} km Low screening range (within the ${screeningLimit} km screening threshold) at ${speed} km/s relative speed.`;
      } else {
        whyEl.textContent = `Why this alert triggered: ${sepLabel} (${miss} km) sits at or inside the ${screeningLimit} km active screening threshold at ${speed} km/s relative speed.`;
      }
    }
    document.querySelector("#event-explanation").textContent =
      "Prototype miss-distance screening category only. No collision probability was calculated; Pc is unavailable because the OMM data contains no covariance.";

    const context = describeEventContext(event);
    const contextEl = document.querySelector("#event-context");
    if (contextEl) {
      const sc = this.freshness?.conjunction_screening;
      let provenanceNote = "";
      if (temp.isHistorical) {
        provenanceNote += " HISTORICAL EVENT: TCA already occurred relative to current UTC and is retained only for retrospective inspection.";
      }
      if (temp.elementsStale || sc?.elements_stale) {
        provenanceNote += " STALE ORBITAL ELEMENTS (>= 48h old): recent screening execution does not make underlying OMM elements fresh.";
      }
      if (sc?.status === "FAILED") {
        provenanceNote += " Latest screening run failed; this alert belongs to the prior stored screening snapshot.";
      } else if (sc?.status === "STALE_CATALOGUE_MISMATCH" || sc?.catalogue_matches_screening === false) {
        provenanceNote += " Screened against a prior orbital catalogue snapshot; current catalogue epochs may be newer than this event's TCA.";
      } else if (sc?.status === "HISTORICAL_WINDOW" && !temp.isHistorical) {
        provenanceNote += " Screening window has passed; re-screen to inspect forward crossings.";
      }
      contextEl.textContent = `${context.note}${provenanceNote}`;
    }
    const noradA = Number(event?.object_a?.norad_cat_id);
    const noradB = Number(event?.object_b?.norad_cat_id);
    const hasValidPair = Number.isInteger(noradA) && noradA > 0 && Number.isInteger(noradB) && noradB > 0 && noradA !== noradB;
    const investigate = document.querySelector("#investigate-in-retasking");
    if (investigate) investigate.hidden = !hasValidPair;

    const ids = hasValidPair ? [noradA, noradB] : [];
    this.selectedEventIds = ids;
    this.globe.highlightObjects(ids);
  }

  showError(message) {
    document.querySelector("#system-status-text").textContent = "DATA ERROR";
    document.querySelector("#globe-loading").innerHTML = `
      <strong>Telemetry unavailable</strong>
      <small>${escapeHtml(message)}</small>`;
  }
}
