import {
  classifyCatalogueRecord,
  classifyObjectFreshness,
  computeGlobalFreshnessState,
  deriveOrbitalParameters,
  hasValidPropagatedState,
  parseUtcTimestampMs,
} from "./orbit_math.js";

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

export function formatNumber(value, digits = 3) {
  const number = Number(value);
  return Number.isFinite(number) ? number.toLocaleString("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }) : "—";
}

const EVENT_ROW_LIMIT = 100;

export function describeScreeningScope(metadata, shownCount, nowMs = Date.now()) {
  if (metadata?.screening_scope !== "FULL_CATALOGUE") {
    return "Screening scope not recorded in this event file.";
  }
  const minute = (value) => String(value).slice(0, 16).replace("T", " ");
  const past = Date.parse(metadata.window_end_utc) < nowMs ? " (this window has passed)" : "";
  return `${metadata.objects_screened} objects screened, ${minute(metadata.window_start_utc)} to ${minute(metadata.window_end_utc)} UTC${past}. `
    + `Showing the closest ${shownCount} of ${metadata.event_count} fast crossings. `
    + `${metadata.co_flying_filtered_count} slow pairs (below 1 km/s) are not listed.`;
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
  const renderCard = (obj, label, roleClass) => `
    <div class="event-obj-card ${roleClass}">
      <span class="event-obj-role">${escapeHtml(label)}</span>
      <strong class="event-obj-name">${escapeHtml(obj.name)}</strong>
      <div class="event-obj-ids">
        <span>NORAD ${escapeHtml(obj.norad)}</span>
        <span>COSPAR ${escapeHtml(obj.objectId)}</span>
      </div>
    </div>`;
  return `${renderCard(a, "OBJECT A", "event-obj-a")}${renderCard(b, "OBJECT B", "event-obj-b")}`;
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
    this.selectedNorad = null;
    this.selectedEventIds = null;
    this.freshness = null;
    this.activeView = "operational";
    this.onManualRefresh = null;
    this.onViewChange = null;

    this.objectSearch = document.querySelector("#object-search");
    this.objectList = document.querySelector("#object-list");
    this.listEmpty = document.querySelector("#list-empty");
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
    const validViews = new Set(["operational", "catalogue", "conjunctions", "retasking", "learn"]);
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
      this.setActiveView("retasking");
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

  updatePositionsOnly(positionData, freshness = null) {
    this.positionData = positionData;
    const validEntries = (positionData?.results || []).filter((object) => hasValidPropagatedState(object));
    this.positionsByNorad = new Map(
      validEntries.map((object) => [String(object.norad_cat_id), object]),
    );
    document.querySelector("#propagated-count").textContent = String(this.positionsByNorad.size);
    if (freshness) this.setFreshness(freshness);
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
      screenEl.textContent = freshness.last_conjunction_screening_utc
        ? formatUtc(freshness.last_conjunction_screening_utc)
        : "—";
    }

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

    for (const record of this.filteredObjects.slice(0, 300)) {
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

    if (positionObject || catalogueRecord) {
      this.globe.showTrajectory(norad, catalogueRecord || null);
    }
  }

  renderEvents() {
    const events = this.eventsData?.events || [];
    document.querySelector("#events-count").textContent = String(events.length);
    const body = document.querySelector("#events-body");
    const empty = document.querySelector("#events-empty");
    body.innerHTML = "";
    empty.hidden = events.length !== 0;

    const scopeEl = document.querySelector("#events-scope");
    if (scopeEl) {
      scopeEl.textContent = describeScreeningScope(this.eventsData?.metadata, Math.min(events.length, EVENT_ROW_LIMIT));
    }

    for (const event of events.slice(0, EVENT_ROW_LIMIT)) {
      const row = document.createElement("tr");
      row.dataset.ids = `${event.object_a.norad_cat_id},${event.object_b.norad_cat_id}`;
      row.innerHTML = `
        <td>${renderConjunctionPairCellHtml(event)}</td>
        <td>${escapeHtml(formatUtc(event.tca_utc))}</td>
        <td>${formatNumber(event.miss_distance_km)} km</td>
        <td>${formatNumber(event.relative_velocity_km_s)} km/s</td>
        <td><span class="risk ${escapeHtml(event.risk_band)}">${escapeHtml(event.risk_band)}</span></td>
        <td>›</td>`;
      row.addEventListener("click", () => this.selectEvent(event, row));
      body.appendChild(row);
    }
  }

  selectEvent(event, row) {
    document.querySelectorAll("#events-body tr").forEach((item) => item.classList.remove("active"));
    row.classList.add("active");

    const detail = document.querySelector("#event-detail");
    detail.hidden = false;
    const objA = normalizeObjectIdentity(event?.object_a);
    const objB = normalizeObjectIdentity(event?.object_b);
    document.querySelector("#event-detail-title").textContent =
      `${objA.name} (NORAD ${objA.norad}) ↔ ${objB.name} (NORAD ${objB.norad})`;
    const identityEl = document.querySelector("#event-objects-identity");
    if (identityEl) {
      identityEl.innerHTML = renderEventIdentityHtml(event);
    }
    document.querySelector("#event-tca").textContent = formatUtc(event.tca_utc);
    document.querySelector("#event-miss").textContent = `${formatNumber(event.miss_distance_km)} km`;
    document.querySelector("#event-relative").textContent = `${formatNumber(event.relative_velocity_km_s)} km/s`;
    document.querySelector("#event-risk").textContent = event.risk_band;
    const whyEl = document.querySelector("#event-alert-why");
    if (whyEl) {
      const miss = formatNumber(event.miss_distance_km);
      const speed = formatNumber(event.relative_velocity_km_s);
      const bandUpper = String(event.risk_band || "").toUpperCase();
      if (bandUpper.includes("HIGH")) {
        whyEl.textContent = `Why this alert triggered: Predicted separation (${miss} km) falls inside the 1 km High screening threshold at ${speed} km/s relative speed.`;
      } else if (bandUpper.includes("MEDIUM")) {
        whyEl.textContent = `Why this alert triggered: Predicted separation (${miss} km) falls inside the 5 km Medium screening threshold at ${speed} km/s relative speed.`;
      } else {
        whyEl.textContent = `Why this alert triggered: Predicted separation (${miss} km) lies inside the 25 km screening radius for situational awareness.`;
      }
    }
    document.querySelector("#event-explanation").textContent =
      "Prototype miss-distance screening category only. No collision probability was calculated; Pc is unavailable because the OMM data contains no covariance.";

    const context = describeEventContext(event);
    const contextEl = document.querySelector("#event-context");
    if (contextEl) contextEl.textContent = context.note;
    const investigate = document.querySelector("#investigate-in-retasking");
    if (investigate) investigate.hidden = !context.retaskingSupported;

    const ids = [Number(event.object_a.norad_cat_id), Number(event.object_b.norad_cat_id)];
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
