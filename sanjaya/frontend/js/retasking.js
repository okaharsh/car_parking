import {
  RETASKING_PRESETS,
  RISK_CATEGORY_META,
  UKF_SCENARIO_LABELS,
  anomalyClassificationTone,
  buildAnomalyTimelineSvg,
  buildResetPayloadFromInputs,
  buildSelectionExplanation,
  canExecuteObservation,
  describeSensorPick,
  formatMeasurement,
  describeStationVisibility,
  extractCategoryProbabilities,
  filterTrackingAssociations,
  formatMlGateStatus,
  formatPlannerConstraintBadge,
  formatTrackingCandidateSummary,
  formatUtcCompact,
  getBenchmarkControlState,
  normalizeComparisonRows,
  normalizeMultiSensorRows,
  normalizeUkfComparisonRows,
  formatRiskBandLabel,
  riskBandTone,
} from "./retasking_helpers.js";
import {
  RT_SECTIONS,
  buildUnifiedRetaskingModel,
  loadUiPrefs,
  saveUiPrefs,
} from "./retasking_state.js";
import {
  SENSOR_COLORS,
  renderDonutChartSvg,
  renderGroupedBarChartSvg,
  renderHorizontalBarChartSvg,
  renderLineChartSvg,
  renderScatterPlotSvg,
  renderScheduleTimelineHtml,
  renderTargetSensorMatrixHtml,
  renderUtilizationGaugeHtml,
  wrapChartContainer,
} from "./retasking_charts.js";
import {
  renderMetricCardHtml,
  renderScheduleDecisionInspectorHtml,
  renderSensorAssetCardHtml,
  renderTargetDetailHtml,
  renderTargetTableRowsHtml,
} from "./retasking_components.js";

function parsePositiveNorad(value) {
  const n = Number(value);
  return Number.isInteger(n) && n > 0 ? n : null;
}

export function parseRetaskingPairContext(input) {
  if (!input) return null;
  const isEvent = typeof input === "object" && ("object_a" in input || "object_b" in input);
  const rawA = isEvent ? input?.object_a?.norad_cat_id : input?.noradA ?? input?.norad_a;
  const rawB = isEvent ? input?.object_b?.norad_cat_id : input?.noradB ?? input?.norad_b;
  const noradA = parsePositiveNorad(rawA);
  const noradB = parsePositiveNorad(rawB);
  if (noradA == null || noradB == null || noradA === noradB) return null;

  const isReplayPair = (noradA === 30802 && noradB === 33741) || (noradA === 33741 && noradB === 30802);
  const nameA = isEvent ? (input?.object_a?.object_name || null) : (input?.nameA || null);
  const nameB = isEvent ? (input?.object_b?.object_name || null) : (input?.nameB || null);
  const cosparA = isEvent ? (input?.object_a?.object_id || null) : (input?.cosparA || null);
  const cosparB = isEvent ? (input?.object_b?.object_id || null) : (input?.cosparB || null);
  const epochA = isEvent ? (input?.object_a?.epoch || null) : (input?.epochA || null);
  const epochB = isEvent ? (input?.object_b?.epoch || null) : (input?.epochB || null);
  const pairFreshness = isEvent ? (input?.pair_elements_freshness || null) : (input?.pairFreshness || null);
  const freshnessA = isEvent
    ? (input?.object_a?.data_freshness || input?.object_a?.freshness_status || pairFreshness || null)
    : (input?.freshnessA || pairFreshness || null);
  const freshnessB = isEvent
    ? (input?.object_b?.data_freshness || input?.object_b?.freshness_status || pairFreshness || null)
    : (input?.freshnessB || pairFreshness || null);
  const tcaUtc = isEvent ? (input?.tca_utc || null) : (input?.tcaUtc || input?.tca || null);
  const missRaw = isEvent ? input?.miss_distance_km : input?.missDistanceKm;
  const velRaw = isEvent ? input?.relative_velocity_km_s : input?.relativeVelocityKmS;
  const missDistanceKm = Number.isFinite(Number(missRaw)) && missRaw !== null && missRaw !== "" ? Number(missRaw) : null;
  const relativeVelocityKmS = Number.isFinite(Number(velRaw)) && velRaw !== null && velRaw !== "" ? Number(velRaw) : null;
  const riskBand = isEvent ? (input?.risk_band || null) : (input?.riskBand || null);

  return {
    noradA,
    noradB,
    nameA: nameA ? String(nameA) : null,
    nameB: nameB ? String(nameB) : null,
    cosparA: cosparA ? String(cosparA) : null,
    cosparB: cosparB ? String(cosparB) : null,
    epochA: epochA ? String(epochA) : null,
    epochB: epochB ? String(epochB) : null,
    freshnessA: freshnessA ? String(freshnessA) : null,
    freshnessB: freshnessB ? String(freshnessB) : null,
    pairFreshness: pairFreshness ? String(pairFreshness) : null,
    tcaUtc: tcaUtc ? String(tcaUtc) : null,
    missDistanceKm,
    relativeVelocityKmS,
    riskBand: riskBand ? String(riskBand) : null,
    isReplayPair,
  };
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function fmt(value, digits = 3) {
  const num = Number(value);
  return Number.isFinite(num) ? num.toFixed(digits) : "—";
}

async function fetchJsonStrict(url, options = {}) {
  const response = await fetch(url, { cache: "no-store", ...options });
  const text = typeof response.text === "function" ? await response.text() : null;
  let data = null;
  let parseError = null;
  if (text != null) {
    if (text.trim().length > 0) {
      try {
        data = JSON.parse(text);
      } catch (err) {
        parseError = err;
      }
    }
  } else {
    try {
      data = await response.json();
    } catch (err) {
      parseError = err;
    }
  }
  if (!response.ok) {
    const msg = data?.error || `${url} returned HTTP ${response.status}`;
    throw new Error(msg);
  }
  if (parseError || !data || typeof data !== "object") {
    throw new Error(`${url} returned an invalid JSON response`);
  }
  return data;
}

export class RetaskingController {
  constructor(globe = null) {
    this.globe = globe;
    this.backendAvailable = true;
    this.initialized = false;
    this.inFlight = false;
    this.state = null;
    this.policies = null;
    this.comparison = null;
    this.lastActionStatus = null;
    this.lastError = null;
    this.compareLoadingTrials = null;
    this.compareError = null;
    this.exportInFlight = false;
    this.exportFeedback = null;
    this.multiSensorFusion = null;
    this.multiSensorInFlight = false;
    this.multiSensorError = null;
    this.trackingSummary = null;
    this.trackingAssociations = null;
    this.trackingMetrics = null;
    this.selectedTrackId = null;
    this.selectedTrackDetail = null;
    this.trackingInFlight = false;
    this.trackingError = null;
    this.ukfComparison = null;
    this.ukfInFlight = false;
    this.ukfError = null;
    this.anomalyOverview = null;
    this.anomalyRun = null;
    this.anomalyBenchmark = null;
    this.anomalyTrackHistory = null;
    this.anomalyInFlight = false;
    this.anomalyError = null;
    this.mlStatus = null;
    this.mlPrediction = null;
    this.mlEvaluation = null;
    this.mlInFlight = false;
    this.mlError = null;
    this.plannerSchedule = null;
    this.plannerEvaluation = null;
    this.plannerInFlight = false;
    this.plannerError = null;
    this.uiPrefs = loadUiPrefs();
    this.selectedOpportunityId = null;
    this.linkedPair = null;
    this.onBackToConjunctions = null;
    this.onClearLinkedPair = null;
    this.lastObservationResult = null;
    this.observationFeedback = null;
    this._flashTimer = null;
  }

  setBackendAvailable(available) {
    this.backendAvailable = Boolean(available);
    if (!this.backendAvailable) {
      this.lastError = "Backend retasking API unavailable (static mode). Start `python -m backend.main` to run the live Stage 3A retasking workflow.";
      this._renderErrorState();
    }
    this._renderControlsAvailability();
  }

  bindEvents() {
    const presetEl = document.querySelector("#rt-preset");
    const targetEl = document.querySelector("#rt-manoeuvre-object");
    const ricEl = document.querySelector("#rt-ric-direction");
    const dvEl = document.querySelector("#rt-delta-v");
    const seedEl = document.querySelector("#rt-seed");
    const trialEl = document.querySelector("#rt-trial");
    const budgetEl = document.querySelector("#rt-budget");

    if (presetEl) {
      presetEl.addEventListener("change", () => {
        const preset = RETASKING_PRESETS[presetEl.value];
        if (!preset) return;
        if (targetEl) targetEl.value = preset.manoeuvre_object ?? "none";
        if (ricEl) ricEl.value = preset.ric_direction;
        if (dvEl) dvEl.value = String(preset.delta_v_m_s);
        if (seedEl) seedEl.value = String(preset.seed);
        if (trialEl) trialEl.value = String(preset.trial_idx);
        if (budgetEl) budgetEl.value = String(preset.max_observations);
      });
    }

    const markCustom = () => {
      if (presetEl) presetEl.value = "custom";
    };
    [targetEl, ricEl, dvEl, seedEl, trialEl, budgetEl].forEach((el) => {
      if (el) el.addEventListener("change", markCustom);
    });

    if (targetEl && dvEl) {
      targetEl.addEventListener("change", () => {
        if (targetEl.value === "none") {
          dvEl.value = "0";
        } else if (Number(dvEl.value) === 0) {
          dvEl.value = "5";
        }
      });
    }

    document.querySelectorAll("#rt-policy-buttons .rt-policy-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const pol = btn.dataset.policy;
        if (pol) this.selectPolicy(pol);
      });
    });

    document.querySelector("#rt-reset-btn")?.addEventListener("click", () => this.resetFromForm());
    document.querySelector("#rt-observe-btn")?.addEventListener("click", () => this.executeNextObservation());
    document.querySelector("#rt-compare-trial-btn")?.addEventListener("click", () => this.loadComparison(1));
    document.querySelector("#rt-compare-mc-btn")?.addEventListener("click", () => this.loadComparison(8));
    document.querySelector("#rt-view-compare-btn")?.addEventListener("click", () => this._scrollToComparisonPanel(true));
    document.querySelector("#rt-export-json-btn")?.addEventListener("click", () => this.exportActivityLog("json"));
    document.querySelector("#rt-export-csv-btn")?.addEventListener("click", () => this.exportActivityLog("csv"));
    document.querySelector("#rt-ms-run-btn")?.addEventListener("click", () => this.runMultiSensorFusion());
    document.querySelector("#rt-trk-run-btn")?.addEventListener("click", () => this.runMultiTargetTracking());
    document.querySelector("#rt-trk-assoc-filter")?.addEventListener("change", () => this._renderTrackingPanel());
    document.querySelector("#rt-ukf-run-btn")?.addEventListener("click", () => this.runUkfComparison());
    document.querySelector("#rt-anom-run-btn")?.addEventListener("click", () => this.runAnomalyScenario());
    document.querySelector("#rt-anom-bench-btn")?.addEventListener("click", () => this.runAnomalyBenchmarkSuite());
    document.querySelector("#rt-ml-pred-btn")?.addEventListener("click", () => this.runMlPrediction());
    document.querySelector("#rt-ml-eval-btn")?.addEventListener("click", () => this.runMlEvaluation());
    document.querySelector("#rt-plan-run-btn")?.addEventListener("click", () => this.runPhase5Plan());
    document.querySelector("#rt-impact-plan-btn")?.addEventListener("click", () => this.runPhase5Plan());
    document.querySelector("#rt-impact-run-8trial-btn")?.addEventListener("click", () => this.loadComparison(8));
    document.querySelector("#rt-plan-replan-btn")?.addEventListener("click", () => this.runPhase5Replan());
    document.querySelector("#rt-plan-eval-btn")?.addEventListener("click", () => this.runPhase5Evaluate());

    // Five-section Mission Planning navigation & interactive controls
    document.querySelectorAll?.("#rt-subnav [data-rt-section]")?.forEach((btn) => {
      btn.addEventListener("click", () => this.setSection(btn.dataset.rtSection));
    });

    document.querySelectorAll?.("[data-rt-audience-btn]")?.forEach((btn) => {
      btn.addEventListener("click", () => this.setAudienceMode(btn.dataset.rtAudienceBtn));
    });

    const syncFilters = () => {
      const targetVal = document.querySelector("#rt-global-target")?.value ?? "all";
      const sensorVal = document.querySelector("#rt-filter-sensor")?.value ?? "all";
      const prioVal = document.querySelector("#rt-filter-priority")?.value ?? "all";
      const winVal = document.querySelector("#rt-filter-window")?.value ?? "all";
      const statusVal = document.querySelector("#rt-filter-status")?.value ?? "all";
      this.uiPrefs.filters = {
        sensorType: sensorVal,
        targetId: targetVal,
        priorityTier: prioVal,
        timeWindow: winVal,
        scheduleStatus: statusVal,
      };
      if (targetVal !== "all") {
        this.uiPrefs.selectedTargetId = targetVal;
      }
      saveUiPrefs(this.uiPrefs);
      this._renderRedesignedSections();
    };
    ["#rt-global-target", "#rt-filter-sensor", "#rt-filter-priority", "#rt-filter-window", "#rt-filter-status"].forEach((sel) => {
      document.querySelector(sel)?.addEventListener("change", syncFilters);
    });

    document.querySelectorAll?.("[data-rt-group]")?.forEach((chk) => {
      chk.addEventListener("change", () => {
        const key = chk.dataset.rtGroup;
        if (key) {
          this.uiPrefs.hiddenGroups[key] = !chk.checked;
          saveUiPrefs(this.uiPrefs);
          this._applyHiddenGroupPrefs();
        }
      });
    });

    document.querySelectorAll?.("[data-rt-viz]")?.forEach((btn) => {
      btn.addEventListener("click", () => {
        const viz = btn.dataset.rtViz;
        const mode = btn.dataset.rtMode;
        if (viz && mode) {
          this.uiPrefs.viewModes[viz] = mode;
          saveUiPrefs(this.uiPrefs);
          this._renderRedesignedSections();
        }
      });
    });

    document.querySelector("#rt-targets-unified-body")?.addEventListener("click", (evt) => {
      const row = evt.target?.closest?.("[data-track-id]");
      if (!row) return;
      this.selectTarget(row.dataset.trackId);
    });

    document.querySelector("#rt-schedule-timeline-wrap")?.addEventListener("click", (evt) => {
      const blk = evt.target?.closest?.("[data-opp-id]");
      if (!blk) return;
      this.selectedOpportunityId = blk.dataset.oppId;
      this._renderRedesignedSections();
    });

    document.querySelector("#rt-linked-pair-banner")?.addEventListener("click", (evt) => {
      if (evt.target?.closest?.("[data-rt-back-conjunctions]")) {
        this.onBackToConjunctions?.();
      } else if (evt.target?.closest?.("[data-rt-open-ref-pair]")) {
        this.switchToReferencePair();
      }
    });

    // Interactive overlay hover tooltips across all mission visualizations (zero layout shift)
    const workspace = document.querySelector("#retasking-workspace");
    if (workspace) {
      const tipEl = document.querySelector("#rt-svg-tooltip");
      let activeTipTarget = null;
      const hideTip = () => {
        activeTipTarget = null;
        if (tipEl) tipEl.hidden = true;
      };
      const positionTip = (evt) => {
        if (!tipEl || tipEl.hidden) return;
        const offset = 14;
        const pad = 12;
        const vw = typeof window !== "undefined" ? window.innerWidth || 1280 : 1280;
        const vh = typeof window !== "undefined" ? window.innerHeight || 720 : 720;
        const rect = tipEl.getBoundingClientRect?.();
        const tw = rect?.width || 240;
        const th = rect?.height || 28;
        let x = Number(evt.clientX || 0) + offset;
        let y = Number(evt.clientY || 0) + offset;
        if (x + tw + pad > vw) x = Math.max(pad, Number(evt.clientX || 0) - tw - offset);
        if (y + th + pad > vh) y = Math.max(pad, Number(evt.clientY || 0) - th - offset);
        tipEl.style.transform = `translate3d(${Math.round(x)}px, ${Math.round(y)}px, 0)`;
      };
      workspace.addEventListener("mouseover", (evt) => {
        const hit = evt.target?.closest?.("[data-tip]");
        if (!hit || !tipEl) return;
        if (hit !== activeTipTarget) {
          activeTipTarget = hit;
          tipEl.textContent = hit.dataset.tip;
          tipEl.hidden = false;
        }
        positionTip(evt);
      });
      workspace.addEventListener("mousemove", (evt) => {
        if (!activeTipTarget || !tipEl || tipEl.hidden) return;
        positionTip(evt);
      });
      workspace.addEventListener("mouseout", (evt) => {
        if (!activeTipTarget) return;
        const nextHit = evt.relatedTarget?.closest?.("[data-tip]");
        if (nextHit === activeTipTarget) return;
        hideTip();
      });
      workspace.addEventListener("mouseleave", hideTip);
      workspace.addEventListener("scroll", hideTip, { passive: true });
    }

    this._applyHiddenGroupPrefs();
    this.setAudienceMode(this.uiPrefs.audienceMode || "beginner", { skipSave: true });
    this.setSection(this.uiPrefs.activeSection || "overview", { skipSave: true });
  }

  setAudienceMode(mode = "beginner", { skipSave = false } = {}) {
    const next = mode === "researcher" ? "researcher" : "beginner";
    this.uiPrefs.audienceMode = next;
    if (!skipSave) saveUiPrefs(this.uiPrefs);
    const ws = document.querySelector("#retasking-workspace");
    if (ws) ws.setAttribute?.("data-rt-audience", next);
    document.querySelectorAll?.("[data-rt-audience-btn]")?.forEach((btn) => {
      const isMatch = btn.dataset.rtAudienceBtn === next;
      btn.classList?.toggle?.("active", isMatch);
      btn.setAttribute?.("aria-pressed", isMatch ? "true" : "false");
    });
  }

  setSection(section = "overview", { skipSave = false } = {}) {
    const next = RT_SECTIONS.includes(section) ? section : "overview";
    this.uiPrefs.activeSection = next;
    if (!skipSave) saveUiPrefs(this.uiPrefs);
    const toolbar = document.querySelector("#rt-global-toolbar");
    if (toolbar) toolbar.hidden = next === "overview";
    document.querySelectorAll?.("#rt-subnav [data-rt-section]")?.forEach((btn) => {
      const isActive = btn.dataset.rtSection === next;
      btn.classList?.toggle?.("active", isActive);
      btn.setAttribute?.("aria-selected", isActive ? "true" : "false");
    });
    document.querySelectorAll?.("[data-rt-panel]")?.forEach((panel) => {
      const isMatch = panel.dataset.rtPanel === next;
      panel.hidden = !isMatch;
      panel.classList?.toggle?.("active", isMatch);
    });
  }

  selectTarget(trackId) {
    this.uiPrefs.selectedTargetId = trackId || null;
    saveUiPrefs(this.uiPrefs);
    this._renderRedesignedSections();
  }

  _applyHiddenGroupPrefs() {
    const hiddenMap = this.uiPrefs?.hiddenGroups || {};
    document.querySelectorAll?.("[data-rt-group]")?.forEach((chk) => {
      const key = chk.dataset.rtGroup;
      if (key in hiddenMap) chk.checked = !hiddenMap[key];
    });
    document.querySelectorAll?.("[data-rt-group-box]")?.forEach((box) => {
      const key = box.dataset.rtGroupBox;
      if (key in hiddenMap) box.hidden = Boolean(hiddenMap[key]);
    });
  }

  setSelectedConjunctionContext(eventOrParams) {
    const parsed = parseRetaskingPairContext(eventOrParams);
    this.linkedPair = parsed;
    this._renderLinkedPairBanner();
    if (parsed && this.globe?.highlightObjects) {
      this.globe.highlightObjects([parsed.noradA, parsed.noradB]);
    }
    return parsed;
  }

  switchToReferencePair() {
    this.linkedPair = null;
    this.onClearLinkedPair?.();
    this._renderLinkedPairBanner();
    return this.onViewActivated();
  }

  _renderLinkedPairBanner() {
    const banner = document.querySelector("#rt-linked-pair-banner");
    const ws = document.querySelector("#retasking-workspace");
    const rail = document.querySelector("#retasking-rail");
    const isUnsupported = Boolean(this.linkedPair && !this.linkedPair.isReplayPair);

    ws?.classList?.toggle?.("is-pair-unsupported", isUnsupported);
    rail?.classList?.toggle?.("is-pair-unsupported", isUnsupported);

    if (!banner) return;
    if (!this.linkedPair) {
      banner.hidden = true;
      banner.innerHTML = "";
      return;
    }
    const p = this.linkedPair;
    const labelA = p.nameA ? `${escapeHtml(p.nameA)} (${p.noradA})` : `NORAD ${p.noradA}`;
    const labelB = p.nameB ? `${escapeHtml(p.nameB)} (${p.noradB})` : `NORAD ${p.noradB}`;
    const metaParts = [];
    if (p.tcaUtc) metaParts.push(`TCA ${formatUtcCompact(p.tcaUtc)}`);
    if (p.missDistanceKm != null) metaParts.push(`Miss ${fmt(p.missDistanceKm, 3)} km`);
    if (p.relativeVelocityKmS != null) metaParts.push(`Rel vel ${fmt(p.relativeVelocityKmS, 2)} km/s`);
    if (p.riskBand) metaParts.push(`Band: ${formatRiskBandLabel(p.riskBand)}`);

    banner.hidden = false;
    if (p.isReplayPair) {
      banner.className = "rt-linked-pair-banner is-replay";
      banner.innerHTML = `
        <div><strong>Selected from Conjunction Watch:</strong> ${labelA} ↔ ${labelB}</div>
        ${metaParts.length ? `<span class="rt-linked-pair-meta">${escapeHtml(metaParts.join(" · "))}</span>` : ""}
        <span class="rt-linked-pair-note">Matched to the calibrated simulated LiDAR/EKF replay pair below (NORAD 30802 ↔ 33741).</span>`;
      return;
    }

    const renderFreshnessChip = (val) => {
      if (!val) return `<span class="rt-fresh-tag is-unknown">Not available</span>`;
      const norm = String(val).toUpperCase();
      const cls = norm.includes("FRESH") ? "is-fresh" : (norm.includes("AGING") ? "is-aging" : (norm.includes("STALE") ? "is-stale" : "is-unknown"));
      const label = norm.includes("FRESH") ? "Fresh" : (norm.includes("AGING") ? "Aging" : (norm.includes("STALE") ? "Stale" : String(val)));
      return `<span class="rt-fresh-tag ${cls}" title="${escapeHtml(val)}">${escapeHtml(label)}</span>`;
    };
    const renderObjCard = (role, name, norad, cospar, epoch, freshness) => `
      <div class="rt-handoff-obj">
        <div class="rt-handoff-obj-head">
          <span class="rt-handoff-role">${escapeHtml(role)}</span>
          ${renderFreshnessChip(freshness)}
        </div>
        <strong class="rt-handoff-obj-name">${escapeHtml(name || `NORAD ${norad}`)}</strong>
        <dl class="rt-handoff-obj-meta">
          <div><dt>NORAD ID</dt><dd>${escapeHtml(norad)}</dd></div>
          <div><dt>COSPAR ID</dt><dd>${cospar ? escapeHtml(cospar) : "Not available"}</dd></div>
          <div><dt>Orbit Epoch (UTC)</dt><dd>${epoch ? escapeHtml(formatUtcCompact(epoch)) : "Not available"}</dd></div>
          <div><dt>Data Freshness</dt><dd>${freshness ? escapeHtml(freshness) : "Not available"}</dd></div>
        </dl>
      </div>`;

    banner.className = "rt-linked-pair-banner is-inspection is-unsupported";
    banner.innerHTML = `
      <div class="rt-linked-pair-head">
        <div>
          <span class="eyebrow">SELECTED CONJUNCTION · INSPECTION SUMMARY</span>
          <strong class="rt-linked-pair-title">${labelA} ↔ ${labelB}</strong>
        </div>
        <span class="rt-chip warn">INSPECTION ONLY · NOT RETASKED</span>
      </div>
      <p class="rt-linked-pair-note">This conjunction is available for inspection, but cannot enter the current retasking replay because the backend is calibrated to a different reference pair.</p>
      <div class="rt-obs-grid rt-handoff-metrics">
        <div class="rt-obs-cell">
          <span>TCA (UTC)</span>
          <strong>${p.tcaUtc ? escapeHtml(formatUtcCompact(p.tcaUtc)) : "Not available"}</strong>
          <small>Predicted closest approach</small>
        </div>
        <div class="rt-obs-cell">
          <span>Miss Distance</span>
          <strong>${p.missDistanceKm != null ? `${fmt(p.missDistanceKm, 3)} km` : "Not available"}</strong>
          <small>SGP4 screening estimate</small>
        </div>
        <div class="rt-obs-cell">
          <span>Relative Velocity</span>
          <strong>${p.relativeVelocityKmS != null ? `${fmt(p.relativeVelocityKmS, 2)} km/s` : "Not available"}</strong>
          <small>At TCA</small>
        </div>
        <div class="rt-obs-cell">
          <span>Screening Band</span>
          <strong title="${escapeHtml(p.riskBand || "")}">${p.riskBand ? escapeHtml(formatRiskBandLabel(p.riskBand)) : "Not available"}</strong>
          <small>No operational Pc claimed</small>
        </div>
      </div>
      <div class="rt-handoff-objects">
        ${renderObjCard("Object A", p.nameA, p.noradA, p.cosparA, p.epochA, p.freshnessA)}
        ${renderObjCard("Object B", p.nameB, p.noradB, p.cosparB, p.epochB, p.freshnessB)}
      </div>
      <div class="rt-handoff-compare">
        <div class="rt-handoff-compare-item is-selected">
          <span>Selected Inspection Pair (Not Retasked)</span>
          <strong>${labelA} ↔ ${labelB}</strong>
          <small>Highlighted on the globe for geometry inspection only. No simulated observations or EKF updates run for this pair.</small>
        </div>
        <div class="rt-handoff-compare-item is-calibrated">
          <span>Calibrated Retasking Replay Pair</span>
          <strong>FENGYUN 1C DEB (30802) ↔ FENGYUN 1C DEB (33741)</strong>
          <small>Fixed Dec-7 Almaty LiDAR/EKF benchmark fixture. No substitution has been made.</small>
        </div>
      </div>
      <div class="rt-linked-pair-actions">
        <button class="rt-btn secondary" type="button" data-rt-back-conjunctions>← Back to Conjunction Watch</button>
        <button class="rt-btn primary" type="button" data-rt-open-ref-pair>Open Calibrated Reference Pair (30802 ↔ 33741)</button>
      </div>`;
  }

  async onViewActivated() {
    this._renderLinkedPairBanner();
    if (this.linkedPair && !this.linkedPair.isReplayPair) {
      if (this.globe?.highlightObjects) {
        this.globe.highlightObjects([this.linkedPair.noradA, this.linkedPair.noradB]);
      }
      return;
    }
    if (!this.backendAvailable) {
      this._renderErrorState();
      if (this.linkedPair) {
        this.globe?.highlightObjects([this.linkedPair.noradA, this.linkedPair.noradB]);
      }
      return;
    }
    if (!this.initialized) {
      await this.loadInitial();
    } else {
      await this.refreshState();
    }
    if (this.linkedPair) {
      this.globe?.highlightObjects([this.linkedPair.noradA, this.linkedPair.noradB]);
    } else if (this.state?.scenario) {
      this.globe?.highlightObjects([this.state.scenario.norad_a, this.state.scenario.norad_b]);
    }
  }

  async _withLock(statusLabel, fn) {
    if (this.inFlight) return;
    this.inFlight = true;
    this.lastError = null;
    this.lastActionStatus = statusLabel;
    this._renderControlsAvailability();
    if (this.state) this._renderMissionStatus();
    this._renderErrorState();

    try {
      await fn();
    } catch (err) {
      this.lastError = err?.message || "Retasking API request failed";
      // What is on screen may no longer be what the server would do.
      if (!statusLabel.startsWith("COMPARING")) this.staleState = this.state;
      this._renderErrorState();
    } finally {
      this.inFlight = false;
      this.lastActionStatus = null;
      this._renderControlsAvailability();
      if (this.state) this._renderMissionStatus();
    }
  }

  async loadInitial() {
    await this._withLock("LOADING", async () => {
      const [policies, state, comparison] = await Promise.all([
        fetchJsonStrict("/api/retasking/policies"),
        fetchJsonStrict("/api/retasking/state"),
        fetchJsonStrict("/api/retasking/compare?n_trials=1"),
      ]);
      this.policies = policies;
      this.state = state;
      this.comparison = comparison;
      this.initialized = true;
      this._syncFormFromSession(state.session_config, state.active_policy);
      this.render();
      this.runMultiSensorFusion({ silent: true });
      this.loadTrackingSnapshot({ silent: true });
      this.loadUkfDiagnostics({ silent: true });
      this.loadAnomalyOverview({ silent: true });
      this.loadMlCorrectionStatus({ silent: true });
      this.loadPhase5Schedule({ silent: true });
    });
  }

  async refreshState() {
    await this._withLock("SYNCING", async () => {
      const [state, conj] = await Promise.all([
        fetchJsonStrict("/api/retasking/state"),
        fetchJsonStrict("/api/retasking/conjunction"),
      ]);
      this.state = { ...state, conjunction: conj };
      this.render();
    });
  }

  async selectPolicy(policy) {
    if (!this.backendAvailable) return;
    await this._withLock(`POLICY ${policy}`, async () => {
      await fetchJsonStrict("/api/retasking/policy", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ policy }),
      });
      const state = await fetchJsonStrict("/api/retasking/state");
      this.state = state;
      this.render();
    });
  }

  async resetFromForm() {
    if (!this.backendAvailable) return;
    const payload = buildResetPayloadFromInputs({
      manoeuvreObject: document.querySelector("#rt-manoeuvre-object")?.value,
      ricDirection: document.querySelector("#rt-ric-direction")?.value,
      deltaV: document.querySelector("#rt-delta-v")?.value,
      seed: document.querySelector("#rt-seed")?.value,
      trialIdx: document.querySelector("#rt-trial")?.value,
      maxObservations: document.querySelector("#rt-budget")?.value,
      policy: this.state?.active_policy || "DECISION_IMPACT",
    });

    await this._withLock("RESETTING", async () => {
      this.compareError = null;
      // Run reset sequentially before compare so comparison reflects the new session config (never stale state)
      const state = await fetchJsonStrict("/api/retasking/reset", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const comparison = await fetchJsonStrict("/api/retasking/compare", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ n_trials: 1, seed: state.session_config?.seed ?? payload.seed }),
      });
      this.state = state;
      this.comparison = comparison;
      this.plannerSchedule = null;
      this.plannerError = null;
      this.selectedOpportunityId = null;
      this.lastObservationResult = null;
      this.observationFeedback = null;
      this.initialized = true;
      this._syncFormFromSession(state.session_config);
      this.render();
    });
  }

  /** Sensor fires, measurement arrives, estimator updates: revealed in turn by CSS delays. */
  _showFireSteps(pick, phase, obs = null) {
    const el = document.querySelector("#rt-fire-steps");
    if (!el) return;
    el.hidden = !pick?.sensor;
    if (el.hidden) return;
    const steps = [`${pick.sensor} fires at NORAD ${pick.norad}`];
    if (phase === "updated") {
      steps.push("Measurement received", "Estimator updated");
      const after = obs?.screening_after;
      if (after) {
        steps.push(`Position σ ${fmt(obs.pre_pos_rss_std_km, 3)} → ${fmt(obs.post_pos_rss_std_km, 3)} km · miss ${fmt(after.d_miss_est_km, 3)} km (${formatRiskBandLabel(after.estimated_risk_band)})`);
      }
    }
    if (phase === "no-return") steps.push("No return received", "Estimate unchanged");
    el.className = `rt-fire-steps is-${phase}`;
    el.innerHTML = steps.map((t) => `<li>${escapeHtml(t)}</li>`).join("");
  }

  _setObservationFeedback(message, tone = "busy") {
    this.observationFeedback = message ? { message, tone } : null;
    if (!message || tone === "error") this._showFireSteps(null);
    const el = document.querySelector("#rt-observe-feedback");
    if (!el) return;
    if (!message) {
      el.hidden = true;
      el.textContent = "";
      el.className = "rt-observe-feedback";
      return;
    }
    el.hidden = false;
    el.textContent = message;
    el.className = `rt-observe-feedback is-${tone}`;
    if (tone === "busy") {
      el.innerHTML = `
        <span class="rt-sensor-ping-row">
          <span class="rt-sensor-ping-dot" aria-hidden="true"></span>
          <span class="rt-sensor-ping-text">${escapeHtml(message)}</span>
        </span>
        <span class="rt-sensor-beam" aria-hidden="true">
          <span class="rt-sensor-node">ALMATY</span>
          <span class="rt-sensor-track"><i class="rt-sensor-pulse"></i></span>
          <span class="rt-sensor-node">TARGET</span>
        </span>`;
    }
  }

  _triggerSensorFirePulse(btn, fired = false) {
    if (!btn?.classList) return;
    btn.classList.remove("is-sensor-fired");
    if (!fired) return;
    // Trigger reflow so repeated clicks replay the pulse animation cleanly
    void btn.offsetWidth;
    btn.classList.add("is-sensor-fired");
    clearTimeout(this._sensorPulseTimer);
    this._sensorPulseTimer = setTimeout(() => {
      btn.classList?.remove?.("is-sensor-fired");
    }, 950);
  }

  async executeNextObservation() {
    if (!this.backendAvailable) return;
    const obsBtn = document.querySelector("#rt-observe-btn");
    obsBtn?.classList?.add?.("is-sensor-firing");
    const pick = describeSensorPick(this.state);
    if (pick.status === "unavailable") return;
    this._showFireSteps(pick, "firing");
    const firing = {
      lidar: "Firing simulated two-way LiDAR pulse",
      radar: "Firing simulated radar (range and range rate)",
      optical: "Taking simulated optical angles",
    }[pick.sensorType] || "Running the simulated sensor";
    this._setObservationFeedback(`${firing} & updating EKF…`, "busy");
    await this._withLock("EXECUTING OBS", async () => {
      try {
        const obsRes = await fetchJsonStrict("/api/retasking/observe", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(pick.status === "ready"
            ? { expected_sensor: pick.sensorType, expected_target: pick.target, expected_slot: pick.slot }
            : {}),
        });
        this.lastObservationResult = obsRes;
        const [state, conj] = await Promise.all([
          fetchJsonStrict("/api/retasking/state"),
          fetchJsonStrict("/api/retasking/conjunction"),
        ]);
        this.state = { ...state, conjunction: conj };
        this._showFireSteps(pick, obsRes.executed && obsRes.observation ? "updated" : "no-return", obsRes.observation);
        if (obsRes.executed && obsRes.observation) {
          this._triggerSensorFirePulse(obsBtn, true);
          const redKm = obsRes.ekf_update?.pos_rss_reduction_km;
          const sigmaPre = obsRes.conjunction_before?.sigma_miss_tca_km;
          const sigmaPost = obsRes.conjunction_after?.sigma_miss_tca_km;
          const deltaMissSigma = (Number.isFinite(Number(sigmaPre)) && Number.isFinite(Number(sigmaPost)))
            ? Number(sigmaPost) - Number(sigmaPre)
            : null;
          const redText = Number.isFinite(Number(redKm))
            ? ` · pos σ ${Number(redKm) >= 0 ? "-" : "+"}${Math.abs(Number(redKm)).toFixed(3)} km`
            : "";
          const missSigmaText = deltaMissSigma != null
            ? ` · miss σ ${deltaMissSigma >= 0 ? "+" : "-"}${Math.abs(deltaMissSigma).toFixed(3)} km${deltaMissSigma > 0 ? " (expanded)" : ""}`
            : "";
          const tone = deltaMissSigma != null && deltaMissSigma > 0 ? "mixed" : "ok";
          this._setObservationFeedback(
            `Completed: NORAD ${obsRes.observation.norad_id} (slot ${obsRes.slot})${redText}${missSigmaText}`,
            tone,
          );
        } else {
          this._triggerSensorFirePulse(obsBtn, false);
          this.lastError = obsRes.reason || "Observation not executed.";
          this._setObservationFeedback(this.lastError, "error");
        }
        this.render();
      } catch (err) {
        this._triggerSensorFirePulse(obsBtn, false);
        const msg = err?.message || "Observation request failed.";
        this._setObservationFeedback(`Failed: ${msg}`, "error");
        throw err;
      } finally {
        obsBtn?.classList?.remove?.("is-sensor-firing");
      }
    });
  }

  async loadComparison(nTrials = 1) {
    if (!this.backendAvailable || this.inFlight) return;
    const trials = Number(nTrials) > 1 ? 8 : 1;
    const label = trials > 1 ? `COMPARING ${trials} TRIALS` : "COMPARING 1 TRIAL";
    this.compareLoadingTrials = trials;
    this.compareError = null;
    try {
      await this._withLock(label, async () => {
        const comparison = await fetchJsonStrict("/api/retasking/compare", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ n_trials: trials }),
        });
        if (!comparison?.policies || typeof comparison.policies !== "object") {
          throw new Error("Benchmark response did not include policy comparison results.");
        }
        this.comparison = comparison;
        this.compareError = null;
      });
    } finally {
      if (this.lastError && !this.compareError) {
        this.compareError = this.lastError;
      }
      this.compareLoadingTrials = null;
      this._renderControlsAvailability();
      this._renderComparisonPanel();
      if (!this.compareError && this.comparison) {
        this._renderRedesignedSections();
        this._scrollToComparisonPanel(true);
      }
    }
  }

  _scrollToComparisonPanel(highlight = true) {
    this.setSection("impact");
    const panel = document.querySelector("#rt-comparison-panel");
    if (!panel) return;
    if (typeof panel.scrollIntoView === "function") {
      panel.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
    if (highlight && panel.classList) {
      panel.classList.remove("rt-module-flash");
      if (typeof panel.offsetWidth === "number") void panel.offsetWidth;
      panel.classList.add("rt-module-flash");
      clearTimeout(this._flashTimer);
      this._flashTimer = setTimeout(() => panel.classList.remove("rt-module-flash"), 1600);
    }
  }

  _syncFormFromSession(cfg) {
    if (!cfg) return;
    const targetEl = document.querySelector("#rt-manoeuvre-object");
    const ricEl = document.querySelector("#rt-ric-direction");
    const dvEl = document.querySelector("#rt-delta-v");
    const seedEl = document.querySelector("#rt-seed");
    const trialEl = document.querySelector("#rt-trial");
    const budgetEl = document.querySelector("#rt-budget");

    if (targetEl) targetEl.value = cfg.manoeuvre_object || "none";
    if (ricEl && cfg.ric_direction) ricEl.value = cfg.ric_direction;
    if (dvEl && cfg.delta_v_m_s != null) dvEl.value = String(cfg.delta_v_m_s);
    if (seedEl && cfg.seed != null) seedEl.value = String(cfg.seed);
    if (trialEl && cfg.trial_idx != null) trialEl.value = String(cfg.trial_idx);
    if (budgetEl && cfg.max_observations != null) budgetEl.value = String(cfg.max_observations);
  }

  render() {
    this._renderErrorState();
    this._renderControlsAvailability();
    if (!this.state) {
      this.globe?.setStationObservationTarget?.(null);
      return;
    }

    this._renderMissionStatus();
    this._renderConjunctionScenarioPanel();
    this._renderAnomalyPanel();
    this._renderStationVisibilityPanel();
    this._renderRetaskingRecommendationPanel();
    this._renderLidarEkfPanel();
    this._renderUncertaintyPanel();
    this._renderDecisionPanel();
    this._renderComparisonPanel();
    this._renderMultiSensorPanel();
    this._renderTrackingPanel();
    this._renderUkfPanel();
    this._renderAnomalyDiagnosticsPanel();
    this._renderMlCorrectionPanel();
    this._renderPhase5PlannerPanel();
    this._renderRedesignedSections();

    if (this.state.scenario) {
      this.globe?.highlightObjects([this.state.scenario.norad_a, this.state.scenario.norad_b]);
      const beamTarget =
        this.state.active_policy !== "CATALOGUE_ONLY" &&
        !this.state.progress?.pass_complete &&
        this.state.next_recommendation?.can_observe
          ? this.state.next_recommendation?.selected_norad_id ?? null
          : null;
      this.globe?.setStationObservationTarget?.(beamTarget);
    } else {
      this.globe?.setStationObservationTarget?.(null);
    }
  }

  _renderErrorState() {
    const errEl = document.querySelector("#rt-error-banner");
    if (!errEl) return;
    if (this.lastError) {
      errEl.hidden = false;
      errEl.textContent = this.lastError;
    } else {
      errEl.hidden = true;
      errEl.textContent = "";
    }
  }

  _renderControlsAvailability() {
    const activePolicy = this.state?.active_policy;
    document.querySelectorAll("#rt-policy-buttons .rt-policy-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.policy === activePolicy);
      btn.disabled = this.inFlight || !this.backendAvailable;
    });

    const resetBtn = document.querySelector("#rt-reset-btn");
    const cmp1Btn = document.querySelector("#rt-compare-trial-btn");
    const cmpMcBtn = document.querySelector("#rt-compare-mc-btn");
    const bench = getBenchmarkControlState({
      inFlight: this.inFlight,
      backendAvailable: this.backendAvailable,
      compareLoadingTrials: this.compareLoadingTrials,
      comparison: this.comparison,
      compareError: this.compareError,
    });

    if (resetBtn) resetBtn.disabled = this.inFlight || !this.backendAvailable;
    const msRunBtn = document.querySelector("#rt-ms-run-btn");
    if (msRunBtn) {
      msRunBtn.disabled = this.multiSensorInFlight || !this.backendAvailable;
      msRunBtn.textContent = this.multiSensorInFlight ? "Fusing Sensors…" : "Run Multi-Sensor Fusion";
    }
    const trkRunBtn = document.querySelector("#rt-trk-run-btn");
    if (trkRunBtn) {
      trkRunBtn.disabled = this.trackingInFlight || !this.backendAvailable;
      trkRunBtn.textContent = this.trackingInFlight ? "Tracking…" : "Run Multi-Target Tracking";
    }
    const ukfRunBtn = document.querySelector("#rt-ukf-run-btn");
    if (ukfRunBtn) {
      ukfRunBtn.disabled = this.ukfInFlight || !this.backendAvailable;
      ukfRunBtn.textContent = this.ukfInFlight ? "Running EKF vs UKF…" : "Run EKF vs UKF Benchmark";
    }
    const anomRunBtn = document.querySelector("#rt-anom-run-btn");
    if (anomRunBtn) {
      anomRunBtn.disabled = this.anomalyInFlight || !this.backendAvailable;
      anomRunBtn.textContent = this.anomalyInFlight ? "Evaluating…" : "Run Anomaly Scenario";
    }
    const anomBenchBtn = document.querySelector("#rt-anom-bench-btn");
    if (anomBenchBtn) {
      anomBenchBtn.disabled = this.anomalyInFlight || !this.backendAvailable;
      anomBenchBtn.textContent = this.anomalyInFlight ? "Benchmarking…" : "Run 12-Scenario Benchmark";
    }
    const mlPredBtn = document.querySelector("#rt-ml-pred-btn");
    if (mlPredBtn) {
      mlPredBtn.disabled = this.mlInFlight || !this.backendAvailable;
      mlPredBtn.textContent = this.mlInFlight ? "Predicting…" : "Predict & Check Gating";
    }
    const mlEvalBtn = document.querySelector("#rt-ml-eval-btn");
    if (mlEvalBtn) {
      mlEvalBtn.disabled = this.mlInFlight || !this.backendAvailable;
      mlEvalBtn.textContent = this.mlInFlight ? "Training & Evaluating…" : "Train & Run Held-Out Eval";
    }
    const plRunBtn = document.querySelector("#rt-plan-run-btn");
    if (plRunBtn) {
      plRunBtn.disabled = this.plannerInFlight || !this.backendAvailable;
      plRunBtn.textContent = this.plannerInFlight ? "Planning…" : "Generate Optimal Schedule";
    }
    const impactPlanBtn = document.querySelector("#rt-impact-plan-btn");
    if (impactPlanBtn) {
      impactPlanBtn.disabled = this.plannerInFlight || !this.backendAvailable;
      impactPlanBtn.textContent = this.plannerInFlight ? "Generating…" : "Generate Schedule";
    }
    const impact8Btn = document.querySelector("#rt-impact-run-8trial-btn");
    if (impact8Btn) {
      impact8Btn.disabled = bench.disabled;
      impact8Btn.textContent = this.compareLoadingTrials === 8 ? "Running 8 Trials…" : "Run 8-Trial Benchmark";
    }
    const plRepBtn = document.querySelector("#rt-plan-replan-btn");
    if (plRepBtn) {
      plRepBtn.disabled = this.plannerInFlight || !this.backendAvailable;
    }
    const plEvBtn = document.querySelector("#rt-plan-eval-btn");
    if (plEvBtn) {
      plEvBtn.disabled = this.plannerInFlight || !this.backendAvailable;
      plEvBtn.textContent = this.plannerInFlight ? "Evaluating 5 Policies…" : "Run 5-Policy Closed-Loop Eval";
    }
    if (cmp1Btn) {
      cmp1Btn.disabled = bench.disabled;
      cmp1Btn.textContent = bench.trialLabel;
    }
    if (cmpMcBtn) {
      cmpMcBtn.disabled = bench.disabled;
      cmpMcBtn.textContent = bench.mcLabel;
    }

    this._renderBenchmarkFeedback(bench);

    const obsBtn = document.querySelector("#rt-observe-btn");
    if (obsBtn) {
      const check = canExecuteObservation(this.state, this.inFlight || !this.backendAvailable, {
        isObserving: this.lastActionStatus === "EXECUTING OBS",
      });
      obsBtn.disabled = !check.allowed;
      obsBtn.textContent = check.label;
      obsBtn.title = check.reason;
    }
    this._renderSelection();

    this._renderExportControls();
  }

  /** The next observation and the last completed one, kept visibly apart. */
  _renderSelection() {
    const card = document.querySelector("#rt-sensor-pick");
    const status = document.querySelector("#rt-sel-status");
    if (!card || !status) return;
    const set = (selector, text) => {
      const el = document.querySelector(selector);
      if (el) el.textContent = text;
    };
    const executing = this.inFlight && this.lastActionStatus === "EXECUTING OBS";
    const reloading = this.inFlight && /^(LOADING|SYNCING|POLICY|RESETTING)/.test(this.lastActionStatus || "");
    const log = Array.isArray(this.state?.observation_log) ? this.state.observation_log : [];
    const last = log[log.length - 1];
    set("#rt-sel-last-label", executing ? "EXECUTING NOW" : "LAST COMPLETED OBSERVATION");
    const lastLine = document.querySelector("#rt-sel-last");
    if (lastLine) {
      lastLine.hidden = executing;
      lastLine.textContent = last
        ? `${last.sensor_name || "LiDAR"} on NORAD ${last.norad_id} · slot ${last.slot}`
        : "No observation completed yet.";
    }
    if (executing) return; // Keep showing what is being fired.
    if (!last) {
      this._showFireSteps(null);
      if (this.observationFeedback?.tone !== "error") this._setObservationFeedback(null);
    }

    let pick = describeSensorPick(reloading ? null : this.state);
    if (!this.backendAvailable || (!reloading && this.lastError && (!this.state || this.staleState === this.state))) {
      pick = { status: "unavailable", title: "Selection unavailable — refresh required", why: this.lastError || "The retasking server is not reachable." };
      const button = document.querySelector("#rt-observe-btn");
      if (button) button.disabled = true;
    } else if (pick.status === "unavailable") {
      const button = document.querySelector("#rt-observe-btn");
      if (button) button.disabled = true;
    }

    const ready = pick.status === "ready";
    card.hidden = !ready;
    status.hidden = ready;
    status.className = `rt-sel-status is-${pick.status}`;
    status.textContent = [pick.title, pick.why].filter(Boolean).join(" · ");
    set("#rt-sensor-name", ready ? pick.sensor : "");
    set("#rt-sensor-target", ready ? `NORAD ${pick.norad}` : "");
    set("#rt-sensor-eig", ready ? pick.eig : "");
    set("#rt-sensor-why", ready ? pick.why : "");
  }

  _renderExportControls() {
    const jsonBtn = document.querySelector("#rt-export-json-btn");
    const csvBtn = document.querySelector("#rt-export-csv-btn");
    const statusEl = document.querySelector("#rt-export-status");
    const disabled = !this.backendAvailable || this.exportInFlight;
    const tip = !this.backendAvailable
      ? "Static mode: start `python -m backend.main` to export activity log"
      : "Download read-only retasking audit log";

    if (jsonBtn) {
      jsonBtn.disabled = disabled;
      jsonBtn.title = tip;
    }
    if (csvBtn) {
      csvBtn.disabled = disabled;
      csvBtn.title = tip;
    }
    if (statusEl) {
      if (this.exportFeedback?.text) {
        statusEl.hidden = false;
        statusEl.textContent = this.exportFeedback.text;
        statusEl.className = `rt-export-status${this.exportFeedback.tone === "error" ? " error" : ""}`;
      } else {
        statusEl.hidden = true;
        statusEl.textContent = "";
      }
    }
  }

  async exportActivityLog(format = "json") {
    const fmtNorm = format === "csv" ? "csv" : "json";
    if (!this.backendAvailable || this.exportInFlight) return null;

    this.exportInFlight = true;
    this.exportFeedback = { tone: "ok", text: `Preparing ${fmtNorm.toUpperCase()} activity log…` };
    this._renderExportControls();

    try {
      const url = `/api/retasking/activity-log?format=${fmtNorm}`;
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

      let countNote = "";
      if (fmtNorm === "json") {
        const parsed = JSON.parse(text);
        if (!Array.isArray(parsed?.entries)) {
          throw new Error("Activity log JSON response missing entries list");
        }
        countNote = ` (${parsed.entry_count ?? parsed.entries.length} entries)`;
      }

      const filename = `sanjaya_retasking_activity_log.${fmtNorm}`;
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

      this.exportFeedback = {
        tone: "ok",
        text: `Exported ${filename}${countNote} · SIMULATED log with PUBLIC/PREDICTED provenance.`,
      };
      return text;
    } catch (err) {
      this.exportFeedback = {
        tone: "error",
        text: `Activity log export failed: ${err?.message || "request failed"}`,
      };
      return null;
    } finally {
      this.exportInFlight = false;
      this._renderExportControls();
    }
  }

  _renderBenchmarkFeedback(bench = null) {
    const state = bench || getBenchmarkControlState({
      inFlight: this.inFlight,
      backendAvailable: this.backendAvailable,
      compareLoadingTrials: this.compareLoadingTrials,
      comparison: this.comparison,
      compareError: this.compareError,
    });

    const row = document.querySelector("#rt-compare-feedback-row");
    const textEl = document.querySelector("#rt-compare-feedback");
    const jumpBtn = document.querySelector("#rt-view-compare-btn");
    if (row && textEl) {
      if (state.feedbackText) {
        row.hidden = false;
        textEl.className = `rt-compare-feedback tone-${state.feedbackTone}`;
        textEl.textContent = state.feedbackText;
      } else {
        row.hidden = true;
        textEl.className = "rt-compare-feedback";
        textEl.textContent = "";
      }
    }
    if (jumpBtn) {
      jumpBtn.hidden = !state.canJump || state.feedbackTone === "busy";
    }

    const panelErr = document.querySelector("#rt-compare-error");
    if (panelErr) {
      if (this.compareError) {
        panelErr.hidden = false;
        panelErr.textContent = this.compareError;
      } else {
        panelErr.hidden = true;
        panelErr.textContent = "";
      }
    }

    const modeBadge = document.querySelector("#rt-compare-mode-badge");
    if (modeBadge) {
      modeBadge.className = state.modeBadgeTone ? `rt-chip ${state.modeBadgeTone}` : "rt-chip";
      modeBadge.textContent = state.modeBadgeText;
    }
  }

  _renderMissionStatus() {
    const st = this.state;
    const prog = st.progress || {};
    const statusChip = document.querySelector("#rt-workflow-status");
    const slotEl = document.querySelector("#rt-slot-status");
    const budgetEl = document.querySelector("#rt-budget-status");
    const policyEl = document.querySelector("#rt-active-policy-pill");

    let statusLabel = "READY";
    let statusClass = "rt-state-chip ok";
    if (this.inFlight && this.lastActionStatus) {
      statusLabel = this.lastActionStatus;
      statusClass = "rt-state-chip busy";
    } else if (prog.pass_complete) {
      statusLabel = "PASS COMPLETE";
      statusClass = "rt-state-chip done";
    } else if (st.next_recommendation?.visibility_available === false) {
      statusLabel = "VISIBILITY MASKED";
      statusClass = "rt-state-chip warn";
    }

    if (statusChip) {
      statusChip.className = statusClass;
      statusChip.textContent = statusLabel;
    }
    if (slotEl) {
      const offsetTxt = st.next_recommendation?.offset_seconds != null
        ? ` · +${st.next_recommendation.offset_seconds}s`
        : "";
      slotEl.textContent = `Slot ${prog.slot ?? 0} / ${prog.total_slots ?? 0}${offsetTxt}`;
    }
    if (budgetEl) {
      budgetEl.textContent = `Obs ${prog.total_observations_executed ?? 0} / ${prog.max_observations ?? "∞"}`;
    }
    if (policyEl) {
      policyEl.textContent = `Policy: ${st.active_policy}`;
    }
  }

  _renderConjunctionScenarioPanel() {
    const sc = this.state.scenario || {};
    const base = sc.baseline_reconciliation || {};
    const cur = this.state.conjunction?.after_observations || {};

    document.querySelector("#rt-pair-badge").textContent = `${sc.norad_a ?? "—"} ↔ ${sc.norad_b ?? "—"}`;
    document.querySelector("#rt-pair-names").textContent =
      `${sc.name_a || "Object A"} (${sc.norad_a}) ↔ ${sc.name_b || "Object B"} (${sc.norad_b})`;
    document.querySelector("#rt-tca-utc").textContent = formatUtcCompact(base.tca_utc);
    document.querySelector("#rt-sgp4-miss").innerHTML =
      `${fmt(base.sgp4_screening_miss_km, 3)} km <span class="risk tone-${escapeHtml(riskBandTone(base.sgp4_risk_band))}" title="${escapeHtml(base.sgp4_risk_band || "")}">${escapeHtml(formatRiskBandLabel(base.sgp4_risk_band))}</span>`;
    document.querySelector("#rt-cowell-miss").innerHTML =
      `${fmt(base.cowell_j2_nominal_miss_km, 3)} km <small class="rt-muted">(Δ ${fmt(base.sgp4_vs_cowell_offset_km, 3)})</small>`;
    document.querySelector("#rt-ekf-miss").innerHTML =
      `${fmt(cur.d_miss_est_km, 3)} km <span class="risk tone-${escapeHtml(riskBandTone(cur.estimated_risk_band))}" title="${escapeHtml(cur.estimated_risk_band || "")}">${escapeHtml(formatRiskBandLabel(cur.estimated_risk_band))}</span>`;
  }

  _renderAnomalyPanel() {
    const det = this.state.causal_anomaly_detector || {};
    const objs = det.objects || {};
    const thrEl = document.querySelector("#rt-anomaly-threshold");
    if (thrEl) {
      thrEl.textContent = `χ² Thr ${fmt(det.nis_threshold, 3)} (${det.consecutive_required ?? 3} consec)`;
    }

    const wrap = document.querySelector("#rt-anomaly-objects");
    if (!wrap) return;
    wrap.innerHTML = ["object_a", "object_b"]
      .map((key) => {
        const obj = objs[key] || {};
        const flagged = Boolean(obj.anomaly_flagged);
        const applied = Boolean(this.state.conjunction?.after_observations?.anomaly_cov_applied?.[key]);
        const toneClass = flagged ? "alert" : "ok";
        const badgeText = flagged ? "ANOMALY FLAGGED" : "NOMINAL";
        const trigText = obj.trigger_offset_seconds != null ? `+${obj.trigger_offset_seconds} s` : "None";
        return `
          <div class="rt-subcard">
            <div class="rt-subcard-head">
              <strong>${escapeHtml(obj.name || key)} <small>(${escapeHtml(obj.norad_id)})</small></strong>
              <span class="rt-badge ${toneClass}">${badgeText}</span>
            </div>
            <dl class="rt-mini-kv">
              <div><dt>Max Persist NIS</dt><dd>${fmt(obj.max_persistent_nis_pre, 2)}</dd></div>
              <div><dt>Trigger Offset</dt><dd>${escapeHtml(trigText)}</dd></div>
              <div><dt>Causal Q Prior</dt><dd>${applied ? "Applied (1×)" : "Not applied"}</dd></div>
            </dl>
          </div>`;
      })
      .join("");
  }

  _renderStationVisibilityPanel() {
    const sc = this.state.scenario || {};
    const stn = sc.station || {};
    const rec = this.state.next_recommendation || {};
    const vis = rec.visibility || {};

    const coordEl = document.querySelector("#rt-station-coords");
    if (coordEl && stn.lat_deg != null) {
      coordEl.textContent = `${fmt(stn.lat_deg, 2)}°N ${fmt(stn.lon_deg, 2)}°E · ≥${fmt(stn.elevation_mask_deg, 0)}°`;
    }

    const wrap = document.querySelector("#rt-visibility-objects");
    const noteEl = document.querySelector("#rt-visibility-note");
    if (!wrap) return;

    if (!Object.keys(vis).length) {
      wrap.innerHTML = `<div class="rt-empty-msg">Pass window complete — no active station geometry slot.</div>`;
      if (noteEl) noteEl.textContent = rec.reason || "Observation pass window completed.";
      return;
    }

    const status = describeStationVisibility(rec, formatUtcCompact(rec.timestamp_utc));

    wrap.innerHTML = ["object_a", "object_b"]
      .map((key) => {
        const g = vis[key] || {};
        const name = key === "object_a" ? sc.name_a : sc.name_b;
        const badge = status.badges[key] || { text: "BELOW MASK", tone: "warn" };
        return `
          <div class="rt-subcard">
            <div class="rt-subcard-head">
              <strong>${escapeHtml(name || key)} <small>(${escapeHtml(g.norad_id)})</small></strong>
              <span class="rt-badge ${badge.tone}">${badge.text}</span>
            </div>
            <dl class="rt-mini-kv">
              <div><dt>Elevation</dt><dd>${fmt(g.elevation_deg, 2)}°</dd></div>
              <div><dt>Azimuth</dt><dd>${fmt(g.azimuth_deg, 2)}°</dd></div>
              <div><dt>Slant Range</dt><dd>${fmt(g.slant_range_km, 2)} km</dd></div>
            </dl>
          </div>`;
      })
      .join("");

    if (noteEl) noteEl.textContent = status.note;
  }

  _renderRetaskingRecommendationPanel() {
    const rec = this.state.next_recommendation || {};
    const sc = this.state.scenario || {};
    const badgeEl = document.querySelector("#rt-rec-target-badge");
    const reasonEl = document.querySelector("#rt-rec-reason");
    const barsEl = document.querySelector("#rt-candidate-bars");

    if (badgeEl) {
      if (rec.selected_target) {
        const name = rec.selected_target === "object_a" ? sc.name_a : sc.name_b;
        badgeEl.className = "rt-chip cyan";
        badgeEl.textContent = `${rec.selected_norad_id} · ${name || rec.selected_target}`;
      } else {
        badgeEl.className = "rt-chip warn";
        badgeEl.textContent = "NONE SCHEDULED";
      }
    }
    if (reasonEl) {
      reasonEl.textContent = buildSelectionExplanation(rec, sc);
    }
    if (!barsEl) return;

    const scores = rec.candidate_scores || {};
    const keys = Object.keys(scores);
    if (!keys.length) {
      barsEl.innerHTML = `<div class="rt-empty-msg">No counterfactual policy scores computed for current state (${escapeHtml(rec.policy || "—")}).</div>`;
      return;
    }

    const maxMi = Math.max(1e-9, ...keys.map((k) => Number(scores[k].mi_score_nats || 0)));
    const maxTrace = Math.max(1e-9, ...keys.map((k) => Number(scores[k].local_pos_trace_km2 || 0)));

    barsEl.innerHTML = keys
      .map((key) => {
        const s = scores[key];
        const isSel = rec.selected_target === key;
        const norad = key === "object_a" ? sc.norad_a : sc.norad_b;
        const hasMi = s.mi_score_nats != null;
        const val = hasMi ? Number(s.mi_score_nats) : Number(s.local_pos_trace_km2 || 0);
        const pct = hasMi
          ? Math.max(4, Math.min(100, (val / maxMi) * 100))
          : Math.max(4, Math.min(100, (val / maxTrace) * 100));
        const metricLine = hasMi
          ? `EIG ${fmt(s.mi_score_nats, 5)} nats · Δσ² ${fmt(s.delta_var_miss_km2, 4)} km² · Tr(P) ${fmt(s.local_pos_trace_km2, 2)} km²`
          : `Tr(P_pos) ${fmt(s.local_pos_trace_km2, 3)} km²`;
        return `
          <div class="rt-bar-row ${isSel ? "selected" : ""}">
            <div class="rt-bar-head">
              <span><strong>${escapeHtml(norad)} (${escapeHtml(key)})</strong> ${isSel ? '<em class="rt-selected-tag">SELECTED</em>' : ""}</span>
              <span class="rt-mono-small">${metricLine}</span>
            </div>
            <div class="rt-bar-track"><div class="rt-bar-fill ${isSel ? "cyan" : "muted"}" style="width:${pct.toFixed(1)}%"></div></div>
          </div>`;
      })
      .join("");
  }

  _renderLidarEkfPanel() {
    const log = this.state.observation_log || [];
    const summaryEl = document.querySelector("#rt-last-obs-summary");
    const tbody = document.querySelector("#rt-obs-log-body");

    if (summaryEl) {
      if (!log.length) {
        summaryEl.innerHTML = `<div class="rt-empty-msg">No simulated sensor observation executed yet. Click <b>Execute Next Observation</b> above.</div>`;
      } else {
        const last = log[log.length - 1];
        summaryEl.innerHTML = `
          <div><span>Latest Target</span><strong>NORAD ${escapeHtml(last.norad_id)} (${escapeHtml(last.target)})</strong></div>
          <div><span>Sensor</span><strong>${escapeHtml(last.sensor_name || "LiDAR")}</strong></div>
          <div><span>Simulated Measurement z</span><strong>${escapeHtml(formatMeasurement(last, last.z_meas, 4))}</strong></div>
          <div><span>Predicted h(x⁻)</span><strong>${escapeHtml(formatMeasurement(last, last.h_pred, 4))}</strong></div>
          <div><span>Innovation ν / NIS</span><strong>${escapeHtml(formatMeasurement(last, last.innovation, 4))} · ${fmt(last.nis, 3)}</strong></div>
          <div><span>Target Pos σ (Pre → Post)</span><strong>${fmt(last.pre_pos_rss_std_km, 3)} → ${fmt(last.post_pos_rss_std_km, 3)} km</strong></div>
          <div><span>Joseph Form PSD</span><strong>${last.posterior_is_psd ? "PSD VERIFIED" : "NON-PSD"}</strong></div>`;
      }
    }

    if (tbody) {
      if (!log.length) {
        tbody.innerHTML = `<tr><td colspan="7" class="rt-empty-cell">No observations logged in current session.</td></tr>`;
      } else {
        tbody.innerHTML = log
          .slice()
          .reverse()
          .map((item) => `
            <tr class="rt-obs-row" data-slot="${escapeHtml(item.slot)}">
              <td>#${item.slot}</td>
              <td>+${item.offset_seconds}s</td>
              <td>${escapeHtml(item.norad_id)}</td>
              <td>${escapeHtml(item.sensor_name || "LiDAR")}: ${escapeHtml(formatMeasurement(item, item.z_meas, 4))}</td>
              <td>${escapeHtml(formatMeasurement(item, item.innovation, 4))}</td>
              <td>${fmt(item.nis, 3)}</td>
              <td>${fmt(item.pre_pos_rss_std_km, 3)} → ${fmt(item.post_pos_rss_std_km, 3)} km</td>
            </tr>`)
          .join("");
      }
    }
  }

  _renderUncertaintyPanel() {
    const conj = this.state.conjunction || {};
    const pre = conj.before_observations || {};
    const post = conj.after_observations || {};
    const psdBadge = document.querySelector("#rt-psd-badge");
    const wrap = document.querySelector("#rt-uncertainty-bars");

    if (psdBadge) {
      const bothPsd = Boolean(post.object_a_is_psd && post.object_b_is_psd);
      psdBadge.className = bothPsd ? "rt-chip ok" : "rt-chip alert";
      psdBadge.textContent = bothPsd ? "A & B PSD VERIFIED" : "PSD WARNING";
    }
    if (!wrap) return;

    const metrics = [
      { label: "TCA Miss-Axis σ_miss (km)", pre: Number(pre.sigma_miss_tca_km), post: Number(post.sigma_miss_tca_km) },
      { label: "Object A (30802) Pos RSS σ (km)", pre: Number(pre.object_a_pos_rss_std_km), post: Number(post.object_a_pos_rss_std_km) },
      { label: "Object B (33741) Pos RSS σ (km)", pre: Number(pre.object_b_pos_rss_std_km), post: Number(post.object_b_pos_rss_std_km) },
    ];

    const globalMax = Math.max(1e-6, ...metrics.flatMap((m) => [m.pre || 0, m.post || 0]));
    wrap.innerHTML = metrics
      .map((m) => {
        const preW = Math.max(2, Math.min(100, ((m.pre || 0) / globalMax) * 100));
        const postW = Math.max(2, Math.min(100, ((m.post || 0) / globalMax) * 100));
        const redPct = m.pre > 0 ? ((m.pre - m.post) / m.pre) * 100 : 0;
        return `
          <div class="rt-unc-row">
            <div class="rt-bar-head">
              <span>${escapeHtml(m.label)}</span>
              <span class="rt-mono-small">${fmt(m.pre, 3)} → <b>${fmt(m.post, 3)} km</b> (${redPct >= 0 ? `−${redPct.toFixed(1)}%` : `+${Math.abs(redPct).toFixed(1)}%`})</span>
            </div>
            <div class="rt-dual-bars">
              <div class="rt-bar-track sm"><div class="rt-bar-fill pre" style="width:${preW.toFixed(1)}%" title="Pre-observation"></div></div>
              <div class="rt-bar-track sm"><div class="rt-bar-fill cyan" style="width:${postW.toFixed(1)}%" title="Post-observation"></div></div>
            </div>
          </div>`;
      })
      .join("");
  }

  _renderDecisionPanel() {
    const conj = this.state.conjunction || {};
    const pre = conj.before_observations || {};
    const post = conj.after_observations || {};
    const delta = conj.delta || {};
    const shiftBadge = document.querySelector("#rt-band-shift-badge");
    const box = document.querySelector("#rt-decision-comparison");

    if (shiftBadge) {
      if (delta.risk_band_changed) {
        shiftBadge.className = "rt-chip cyan";
        shiftBadge.textContent = "CATEGORY UPDATED";
      } else {
        shiftBadge.className = "rt-chip";
        shiftBadge.textContent = `${delta.observations_executed ?? 0} OBS APPLIED`;
      }
    }
    if (!box) return;

    const renderStackedBar = (title, snap) => {
      const { entries, total } = extractCategoryProbabilities(snap);
      const segs = entries
        .map(
          (cat) =>
            `<div class="rt-prob-seg" style="width:${cat.pct}%;background:${cat.color}" title="${cat.label}: ${cat.pct}%"></div>`
        )
        .join("");
      const breakdown = entries.map((cat) => `${cat.key}: ${cat.pct}%`).join(" · ");
      const tone = riskBandTone(snap.estimated_risk_band);
      return `
        <div class="rt-decision-row">
          <div class="rt-bar-head">
            <span><strong>${title}</strong> · Est Miss <b>${fmt(snap.d_miss_est_km, 3)} km</b> · H ${fmt(snap.tca_category_entropy_nats, 3)} nats · B ${fmt(snap.tca_boundary_ambiguity_b, 3)}</span>
            <span class="risk tone-${tone}" title="${escapeHtml(snap.estimated_risk_band || "")}">${escapeHtml(formatRiskBandLabel(snap.estimated_risk_band))}</span>
          </div>
          <div class="rt-prob-bar" data-prob-total="${total.toFixed(6)}">${segs}</div>
          <div class="rt-prob-readout">${escapeHtml(breakdown)}</div>
        </div>`;
    };

    const legend = RISK_CATEGORY_META.map(
      (cat) => `<span><i style="background:${cat.color}"></i>${escapeHtml(cat.label)}</span>`
    ).join("");

    box.innerHTML =
      renderStackedBar("Before Stage 2B Obs", pre) +
      renderStackedBar("After Stage 2B Obs", post) +
      `<div class="rt-prob-legend">${legend}</div>`;
  }

  _renderComparisonPanel() {
    const tbody = document.querySelector("#rt-compare-body");
    this._renderBenchmarkFeedback();
    if (!tbody) return;

    if (!this.comparison) {
      tbody.innerHTML = `<tr><td colspan="6" class="rt-empty-cell">Click Compare Policies above to run paired evaluation.</td></tr>`;
      return;
    }

    const isMc = this.comparison.mode === "PAIRED_MONTE_CARLO";

    const rows = normalizeComparisonRows(this.comparison);
    const active = this.state?.active_policy;
    tbody.innerHTML = rows
      .map((r) => {
        const total = Math.max(1e-6, r.obsA + r.obsB);
        const pctA = r.obsA + r.obsB > 0 ? (r.obsA / total) * 100 : 0;
        const pctB = r.obsA + r.obsB > 0 ? (r.obsB / total) * 100 : 0;
        const activeCls = r.policy === active ? "active-row" : "";
        return `
          <tr class="${activeCls}">
            <td><b>${escapeHtml(r.policy)}</b></td>
            <td><span class="rt-badge ${r.classificationOk ? "ok" : "alert"}">${escapeHtml(r.classificationText)}</span></td>
            <td>${escapeHtml(r.missErrorText)} km</td>
            <td>${escapeHtml(r.sigmaMissText)} km</td>
            <td>${escapeHtml(r.entropyText)}</td>
            <td>
              <div class="rt-alloc-cell">
                <span>${escapeHtml(r.obsTotal)} (${isMc ? fmt(r.obsA, 1) : r.obsA}/${isMc ? fmt(r.obsB, 1) : r.obsB})</span>
                <div class="rt-alloc-bar">
                  <i class="obj-a" style="width:${pctA.toFixed(1)}%" title="30802: ${r.obsA}"></i>
                  <i class="obj-b" style="width:${pctB.toFixed(1)}%" title="33741: ${r.obsB}"></i>
                </div>
              </div>
            </td>
          </tr>`;
      })
      .join("");
  }

  async runMultiSensorFusion({ silent = false } = {}) {
    if (!this.backendAvailable || this.multiSensorInFlight) return null;
    const target = document.querySelector("#rt-ms-target")?.value || "object_b";
    const opticalSite = document.querySelector("#rt-ms-optical-site")?.value || "terminator";
    const enableOptical = document.querySelector("#rt-ms-opt")?.checked ?? true;
    const enableRadar = document.querySelector("#rt-ms-rad")?.checked ?? true;
    const enableLidar = document.querySelector("#rt-ms-lid")?.checked ?? true;

    this.multiSensorInFlight = true;
    if (!silent) this.multiSensorError = null;
    this._renderControlsAvailability();

    try {
      const payload = await fetchJsonStrict("/api/retasking/fusion", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          target_object: target,
          optical_station_mode: opticalSite,
          enable_optical: Boolean(enableOptical),
          enable_radar: Boolean(enableRadar),
          enable_lidar: Boolean(enableLidar),
        }),
      });
      this.multiSensorFusion = payload;
      this.multiSensorError = null;
      this._renderMultiSensorPanel();
      return payload;
    } catch (err) {
      if (!silent) {
        this.multiSensorError = err?.message || "Multi-sensor fusion request failed.";
      }
      this._renderMultiSensorPanel();
      return null;
    } finally {
      this.multiSensorInFlight = false;
      this._renderControlsAvailability();
    }
  }

  _renderMultiSensorPanel() {
    const errEl = document.querySelector("#rt-ms-error");
    if (errEl) {
      if (this.multiSensorError) {
        errEl.hidden = false;
        errEl.textContent = this.multiSensorError;
      } else {
        errEl.hidden = true;
        errEl.textContent = "";
      }
    }

    const badge = document.querySelector("#rt-ms-badge");
    const availEl = document.querySelector("#rt-ms-availability");
    const cmpBody = document.querySelector("#rt-ms-compare-body");
    const obsBody = document.querySelector("#rt-ms-obs-body");
    const data = this.multiSensorFusion;
    if (!data) return;

    if (badge) {
      const sel = data.selected_fusion;
      badge.className = sel?.posterior_is_psd ? "rt-chip ok" : "rt-chip cyan";
      badge.textContent = sel
        ? `${sel.selected_mode_name} · PSD ${sel.posterior_is_psd ? "OK" : "CHECK"}`
        : "SIMULATED SUITE";
    }

    if (availEl && data.sensor_availability) {
      availEl.innerHTML = Object.values(data.sensor_availability)
        .map((s) => {
          const ok = Number(s.observation_count || 0) > 0;
          const reasons = s.unavailable_reasons && Object.keys(s.unavailable_reasons).length
            ? " · " + Object.entries(s.unavailable_reasons).map(([k, v]) => `${k}: ${v}`).join(", ")
            : "";
          return `<span class="rt-ms-pill ${ok ? "ok" : "warn"}"><strong>${escapeHtml(s.sensor_type?.toUpperCase())}</strong> (${escapeHtml(s.station)}): ${s.observation_count} SIMULATED obs${escapeHtml(reasons)}</span>`;
        })
        .join("");
    }

    if (cmpBody) {
      const rows = normalizeMultiSensorRows(data);
      cmpBody.innerHTML = rows
        .map((r) => {
          let nisCell = "—";
          if (r.meanNormalizedNis != null) {
            const rawPart = r.meanNis != null ? ` · raw ${fmt(r.meanNis, 3)}` : "";
            const dofPart = r.totalDof > 0 ? ` (${r.totalDof})` : "";
            nisCell = `<b>${fmt(r.meanNormalizedNis, 3)}</b><small class="rt-muted">${rawPart}${dofPart}</small>`;
          } else if (r.meanNis != null) {
            nisCell = fmt(r.meanNis, 3);
          }
          return `
          <tr class="${r.selected ? "active-row" : ""}">
            <td><b>${escapeHtml(r.mode)}</b>${r.selected ? ' <em class="rt-selected-tag">SELECTED</em>' : ""}</td>
            <td>${r.updates}</td>
            <td>${fmt(r.posErrKm, 4)}</td>
            <td>${fmt(r.velErrKmS, 6)}</td>
            <td>${fmt(r.posSigKm, 4)}</td>
            <td>${fmt(r.velSigKmS, 6)}</td>
            <td>${nisCell}</td>
            <td><span class="rt-badge ${r.isPsd ? "ok" : "alert"}">${r.isPsd ? "PSD" : "WARN"}</span></td>
          </tr>`;
        })
        .join("");
    }

    if (obsBody) {
      const logs = data.selected_fusion?.step_logs || [];
      if (!logs.length) {
        obsBody.innerHTML = `<tr><td colspan="6" class="rt-empty-cell">Zero measurements available for selected sensor mask (prior propagation only).</td></tr>`;
      } else {
        obsBody.innerHTML = logs
          .slice(-12)
          .reverse()
          .map((item) => `
            <tr>
              <td>${escapeHtml(item.sensor_id)}</td>
              <td>${escapeHtml(item.sensor_type?.toUpperCase())}</td>
              <td>+${fmt(item.offset_seconds, 0)}s</td>
              <td>${(item.z_meas || []).map((v) => fmt(v, 4)).join(", ")}</td>
              <td>${fmt(item.nis, 3)}</td>
              <td>${fmt(item.prior_pos_rss_km, 3)} → ${fmt(item.posterior_pos_rss_km, 3)} km</td>
            </tr>`)
          .join("");
      }
    }
  }

  async loadTrackingSnapshot({ silent = false } = {}) {
    if (!this.backendAvailable || this.trackingInFlight) return null;
    try {
      const [tracksPayload, assocPayload, metricsPayload] = await Promise.all([
        fetchJsonStrict("/api/tracking/tracks"),
        fetchJsonStrict("/api/tracking/associations"),
        fetchJsonStrict("/api/tracking/metrics"),
      ]);
      this.trackingSummary = tracksPayload;
      this.trackingAssociations = assocPayload;
      this.trackingMetrics = metricsPayload;
      this.trackingError = null;
      if (!this.selectedTrackId && tracksPayload?.tracks?.length) {
        this.selectedTrackId = tracksPayload.tracks[0].track_id;
      }
      if (this.selectedTrackId) {
        await this.selectTrack(this.selectedTrackId, { silent: true });
      } else {
        this._renderTrackingPanel();
      }
      return tracksPayload;
    } catch (err) {
      if (!silent) {
        this.trackingError = err?.message || "Failed to load tracking state.";
        this._renderTrackingPanel();
      }
      return null;
    }
  }

  async runMultiTargetTracking() {
    if (!this.backendAvailable || this.trackingInFlight) return null;
    const estimatorType = document.querySelector("#rt-trk-estimator")?.value || "ekf";
    const strategy = document.querySelector("#rt-trk-strategy")?.value || "global_hungarian";
    const sensorOutageMode = document.querySelector("#rt-trk-outage")?.value || "none";
    const missedProb = Number(document.querySelector("#rt-trk-miss")?.value || 0);
    const includeOutliers = document.querySelector("#rt-trk-outliers")?.checked ?? true;
    const ukfAlpha = Number(document.querySelector("#rt-ukf-alpha")?.value ?? 0.5);
    const ukfBeta = Number(document.querySelector("#rt-ukf-beta")?.value ?? 2.0);
    const ukfKappa = Number(document.querySelector("#rt-ukf-kappa")?.value ?? 0.0);

    this.trackingInFlight = true;
    this.trackingError = null;
    this._renderControlsAvailability();

    try {
      const payloadBody = {
        estimator_type: estimatorType,
        strategy,
        sensor_outage_mode: sensorOutageMode,
        missed_detection_prob: missedProb,
        include_outliers: Boolean(includeOutliers),
      };
      if (estimatorType === "ukf") {
        payloadBody.ukf_alpha = Number.isFinite(ukfAlpha) ? ukfAlpha : 0.5;
        payloadBody.ukf_beta = Number.isFinite(ukfBeta) ? ukfBeta : 2.0;
        payloadBody.ukf_kappa = Number.isFinite(ukfKappa) ? ukfKappa : 0.0;
      }
      const runPayload = await fetchJsonStrict("/api/tracking/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payloadBody),
      });
      this.trackingSummary = runPayload.tracks_summary;
      this.trackingAssociations = runPayload.associations;
      this.trackingMetrics = {
        active_metrics: runPayload.metrics,
        strategy_comparison: runPayload.strategy_comparison,
      };
      this.selectedTrackId = runPayload.tracks_summary?.tracks?.[0]?.track_id || null;
      if (this.selectedTrackId) {
        await this.selectTrack(this.selectedTrackId, { silent: true });
      } else {
        this.selectedTrackDetail = null;
        this._renderTrackingPanel();
      }
      return runPayload;
    } catch (err) {
      this.trackingError = err?.message || "Multi-target tracking run failed.";
      this._renderTrackingPanel();
      return null;
    } finally {
      this.trackingInFlight = false;
      this._renderControlsAvailability();
    }
  }

  async selectTrack(trackId, { silent = false } = {}) {
    if (!this.backendAvailable || !trackId) return null;
    this.selectedTrackId = trackId;
    try {
      const payload = await fetchJsonStrict(`/api/tracking/tracks/${encodeURIComponent(trackId)}`);
      this.selectedTrackDetail = payload?.track || null;
      this._renderTrackingPanel();
      try {
        const anomDetail = await fetchJsonStrict(`/api/anomalies/${encodeURIComponent(trackId)}`);
        if (anomDetail) {
          this.anomalyTrackHistory = anomDetail;
          this._renderAnomalyDiagnosticsPanel();
        }
      } catch (_) {
        // Ignore if track has no anomaly timeline yet
      }
      return this.selectedTrackDetail;
    } catch (err) {
      if (!silent) {
        this.trackingError = err?.message || `Failed to load track ${trackId}.`;
      }
      this._renderTrackingPanel();
      return null;
    }
  }

  _renderTrackingPanel() {
    const errEl = document.querySelector("#rt-trk-error");
    if (errEl) {
      if (this.trackingError) {
        errEl.hidden = false;
        errEl.textContent = this.trackingError;
      } else {
        errEl.hidden = true;
        errEl.textContent = "";
      }
    }

    const badge = document.querySelector("#rt-trk-badge");
    const overviewEl = document.querySelector("#rt-trk-overview");
    const metricsEl = document.querySelector("#rt-trk-metrics-strip");
    const listBody = document.querySelector("#rt-trk-list-body");
    const detailBox = document.querySelector("#rt-trk-detail-box");
    const assocBody = document.querySelector("#rt-trk-assoc-body");
    const sum = this.trackingSummary;
    if (!sum) return;

    const counts = sum.counts || {};
    if (badge) {
      badge.className = "rt-chip cyan";
      const estTag = String(sum.estimator_type || "ekf").toUpperCase();
      badge.textContent = `${estTag} · ${String(sum.strategy || "").toUpperCase()} · ${counts.confirmed ?? 0} CONFIRMED`;
    }

    if (overviewEl) {
      overviewEl.innerHTML = [
        `<span class="rt-ms-pill cyan"><strong>ACTIVE</strong> ${counts.active ?? 0}</span>`,
        `<span class="rt-ms-pill ok"><strong>CONFIRMED</strong> ${counts.confirmed ?? 0}</span>`,
        `<span class="rt-ms-pill warn"><strong>TENTATIVE</strong> ${counts.tentative ?? 0}</span>`,
        `<span class="rt-ms-pill"><strong>COASTING</strong> ${counts.coasting ?? 0}</span>`,
        `<span class="rt-ms-pill alert"><strong>LOST / TERM</strong> ${(counts.lost ?? 0) + (counts.terminated ?? 0)}</span>`,
      ].join("");
    }

    const am = this.trackingMetrics?.active_metrics;
    if (metricsEl && am) {
      metricsEl.innerHTML = `
        <div><span>Correct Assoc Rate</span><strong>${fmt((am.correct_association_rate || 0) * 100, 1)}%</strong></div>
        <div><span>Outlier Rejection</span><strong>${fmt((am.outlier_rejection_rate || 0) * 100, 1)}%</strong></div>
        <div><span>Initiation Acc / Delay</span><strong>${fmt((am.track_initiation_accuracy || 0) * 100, 0)}% · ${am.mean_confirmation_delay_seconds != null ? `${fmt(am.mean_confirmation_delay_seconds, 0)}s` : "—"}</strong></div>
        <div><span>Ambiguous Decisions</span><strong>${am.ambiguous_decisions ?? 0} · Frag ${am.track_fragmentation_count ?? 0}</strong></div>
        <div><span>Identity Switches</span><strong>${am.identity_switch_count ?? 0}</strong></div>
        <div><span>Mean TCA Est Err</span><strong>${am.mean_pos_error_km != null ? `${fmt(am.mean_pos_error_km, 3)} km` : "—"}</strong></div>`;
    }

    if (listBody) {
      const tracks = sum.tracks || [];
      if (!tracks.length) {
        listBody.innerHTML = `<tr><td colspan="6" class="rt-empty-cell">No tracks in tracker state.</td></tr>`;
      } else {
        listBody.innerHTML = tracks
          .map((tr) => {
            const sel = tr.track_id === this.selectedTrackId;
            const idLabel = tr.norad_id ? `NORAD ${tr.norad_id}` : (tr.catalog_object_id || tr.object_name || "UNCORRELATED");
            const badgeCls = tr.lifecycle_state === "CONFIRMED" ? "ok" : "alert";
            return `
              <tr class="rt-trk-row ${sel ? "active-row" : ""}" data-track-id="${escapeHtml(tr.track_id)}">
                <td><b>${escapeHtml(tr.track_id)}</b> <span class="rt-badge">${escapeHtml(String(tr.estimator_type || sum.estimator_type || "ekf").toUpperCase())}</span></td>
                <td><span class="rt-badge ${badgeCls}">${escapeHtml(tr.lifecycle_state)}</span></td>
                <td>${escapeHtml(idLabel)}</td>
                <td>${escapeHtml((tr.sensor_history || []).join(" → ") || "NONE")}</td>
                <td>${tr.accepted_count ?? 0} / ${tr.rejected_count ?? 0}</td>
                <td>${fmt(tr.pos_rss_sigma_km, 3)} km · ${fmt(tr.vel_rss_sigma_km_s, 5)}</td>
              </tr>`;
          })
          .join("");
        listBody.querySelectorAll?.(".rt-trk-row").forEach((row) => {
          row.addEventListener?.("click", () => {
            const tid = row.dataset?.trackId;
            if (tid) this.selectTrack(tid);
          });
        });
      }
    }

    if (detailBox) {
      const det = this.selectedTrackDetail || sum.tracks?.find((t) => t.track_id === this.selectedTrackId) || null;
      if (!det) {
        detailBox.innerHTML = `<div class="rt-empty-msg">Select a track row to inspect state vector and estimation history.</div>`;
      } else {
        const timeline = (det.state_history || [])
          .slice(-6)
          .reverse()
          .map((ev) => `<div>${escapeHtml(formatUtcCompact(ev.timestamp_utc))} · <b>${escapeHtml(ev.event)}</b> (${escapeHtml(ev.lifecycle_state)}) · σ=${fmt(ev.pos_rss_sigma_km, 3)} km</div>`)
          .join("");
        detailBox.innerHTML = `
          <div><strong>${escapeHtml(det.track_id)}</strong> · <span class="rt-badge ${det.lifecycle_state === "CONFIRMED" ? "ok" : "alert"}">${escapeHtml(det.lifecycle_state)}</span> · ${escapeHtml(det.initiation_source)}</div>
          <div>Identity: <b>${escapeHtml(det.norad_id ? `NORAD ${det.norad_id}` : det.object_name || "UNCORRELATED")}</b> · Provenance: ${escapeHtml(det.provenance)}</div>
          <div>Sensors: <b>${escapeHtml((det.sensor_history || []).join(" → ") || "None")}</b> · Misses: ${det.consecutive_misses ?? 0}</div>
          <div>Pos TEME (km): ${(det.state_teme || []).slice(0, 3).map((v) => fmt(v, 2)).join(", ")}</div>
          <div>Vel TEME (km/s): ${(det.state_teme || []).slice(3, 6).map((v) => fmt(v, 4)).join(", ")}</div>
          <div class="rt-trk-timeline">${timeline || "No timeline events logged."}</div>`;
      }
    }

    if (assocBody && this.trackingAssociations) {
      const filterVal = document.querySelector("#rt-trk-assoc-filter")?.value || "all";
      const rows = filterTrackingAssociations(this.trackingAssociations.associations || [], filterVal);
      if (!rows.length) {
        assocBody.innerHTML = `<tr><td colspan="7" class="rt-empty-cell">No associations match filter "${escapeHtml(filterVal)}".</td></tr>`;
      } else {
        assocBody.innerHTML = rows
          .slice(-20)
          .reverse()
          .map((a) => `
            <tr>
              <td>${escapeHtml(a.observation_id)}</td>
              <td>${escapeHtml(String(a.sensor_type || "").toUpperCase())}</td>
              <td>${escapeHtml(formatUtcCompact(a.timestamp_utc))}</td>
              <td>${escapeHtml(formatTrackingCandidateSummary(a.candidates_ranked))}</td>
              <td>${escapeHtml(a.association_mode)}</td>
              <td>${escapeHtml(a.assigned_track_id || "—")}</td>
              <td>${escapeHtml(a.rejection_reason || (a.ekf_updated ? "EKF Updated" : "—"))}</td>
            </tr>`)
          .join("");
      }
    }

    const ambiguousTrackIds = new Set();
    for (const a of this.trackingAssociations?.associations || []) {
      if (a.ambiguous && a.assigned_track_id) ambiguousTrackIds.add(a.assigned_track_id);
    }
    this.globe?.setTrackingOverlay?.({
      tracks: sum.tracks || [],
      selectedTrackId: this.selectedTrackId,
      ambiguousTrackIds: [...ambiguousTrackIds],
    });
    this._renderRedesignedSections();
  }

  async loadUkfDiagnostics({ silent = false } = {}) {
    if (!this.backendAvailable || this.ukfInFlight) return null;
    try {
      const payload = await fetchJsonStrict("/api/ukf/diagnostics");
      this.ukfComparison = payload?.latest_comparison || payload;
      this.ukfError = null;
      this._renderUkfPanel();
      return payload;
    } catch (err) {
      if (!silent) {
        this.ukfError = err?.message || "Failed to load UKF diagnostics.";
        this._renderUkfPanel();
      }
      return null;
    }
  }

  async runUkfComparison({ silent = false } = {}) {
    if (!this.backendAvailable || this.ukfInFlight) return null;
    const scenarioMode = document.querySelector("#rt-ukf-scenario")?.value || "nominal_leo";
    const targetObject = document.querySelector("#rt-ukf-target")?.value || "object_b";
    const nTrials = Number(document.querySelector("#rt-ukf-trials")?.value || 3);
    const alpha = Number(document.querySelector("#rt-ukf-alpha")?.value ?? 0.5);
    const beta = Number(document.querySelector("#rt-ukf-beta")?.value ?? 2.0);
    const kappa = Number(document.querySelector("#rt-ukf-kappa")?.value ?? 0.0);

    this.ukfInFlight = true;
    this.ukfError = null;
    this._renderControlsAvailability();

    try {
      const payload = await fetchJsonStrict("/api/ukf/compare", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          scenario_mode: scenarioMode,
          target_object: targetObject,
          n_trials: Number.isFinite(nTrials) ? Math.trunc(nTrials) : 3,
          ukf_alpha: Number.isFinite(alpha) ? alpha : 0.5,
          ukf_beta: Number.isFinite(beta) ? beta : 2.0,
          ukf_kappa: Number.isFinite(kappa) ? kappa : 0.0,
        }),
      });
      this.ukfComparison = payload;
      this._renderUkfPanel();
      return payload;
    } catch (err) {
      if (!silent) {
        this.ukfError = err?.message || "EKF vs UKF benchmark failed.";
        this._renderUkfPanel();
      }
      return null;
    } finally {
      this.ukfInFlight = false;
      this._renderControlsAvailability();
    }
  }

  _renderUkfPanel() {
    const errEl = document.querySelector("#rt-ukf-error");
    if (errEl) {
      if (this.ukfError) {
        errEl.hidden = false;
        errEl.textContent = this.ukfError;
      } else {
        errEl.hidden = true;
        errEl.textContent = "";
      }
    }

    const badge = document.querySelector("#rt-ukf-badge");
    const strip = document.querySelector("#rt-ukf-regime-strip");
    const barsEl = document.querySelector("#rt-ukf-visual-bars");
    const tbody = document.querySelector("#rt-ukf-cmp-body");
    const cmp = this.ukfComparison;
    if (!cmp) return;

    const regimeName = UKF_SCENARIO_LABELS[cmp.scenario_mode] || cmp.scenario_mode || "—";
    if (badge) {
      badge.className = "rt-chip cyan";
      badge.textContent = `${regimeName.toUpperCase()} · ${cmp.n_trials ?? 0} TRIALS · SIMULATED`;
    }

    const cfg = cmp.ukf_config || {};
    if (strip) {
      strip.innerHTML = [
        `<span class="rt-ms-pill cyan"><strong>REGIME</strong> ${escapeHtml(regimeName)}</span>`,
        `<span class="rt-ms-pill"><strong>TARGET</strong> NORAD ${escapeHtml(cmp.target_norad_id ?? "—")}</span>`,
        `<span class="rt-ms-pill"><strong>UT</strong> α=${fmt(cfg.alpha, 2)} · β=${fmt(cfg.beta, 1)} · κ=${fmt(cfg.kappa, 1)}</span>`,
        `<span class="rt-ms-pill"><strong>ARC</strong> ${fmt(cmp.arc_seconds, 0)} s</span>`,
      ].join("");
    }

    const rows = normalizeUkfComparisonRows(cmp);
    if (barsEl && rows.length) {
      const maxPos = Math.max(1e-6, ...rows.map((r) => (Number.isFinite(r.posRmseKm) ? r.posRmseKm : 0)));
      const maxVel = Math.max(1e-9, ...rows.map((r) => (Number.isFinite(r.velRmseKmS) ? r.velRmseKmS : 0)));
      barsEl.innerHTML = rows
        .map((r) => {
          const posPct = Math.min(100, (r.posRmseKm / maxPos) * 100);
          const velPct = Math.min(100, (r.velRmseKmS / maxVel) * 100);
          const barCls = r.estimator === "ukf" ? "cyan" : "";
          return `
            <div class="rt-ukf-bar-card">
              <div class="rt-ukf-bar-title"><b>${escapeHtml(r.label)}</b> <span>Cons ${fmt(r.neesConsistencyRate * 100, 0)}%</span></div>
              <div class="rt-ukf-bar-row"><span>Pos RMSE</span><div class="rt-ukf-bar-track"><div class="rt-ukf-bar-fill ${barCls}" style="width:${posPct.toFixed(1)}%"></div></div><b>${fmt(r.posRmseKm, 3)} km</b></div>
              <div class="rt-ukf-bar-row"><span>Vel RMSE</span><div class="rt-ukf-bar-track"><div class="rt-ukf-bar-fill ${barCls}" style="width:${velPct.toFixed(1)}%"></div></div><b>${fmt(r.velRmseKmS, 5)} km/s</b></div>
            </div>`;
        })
        .join("");
    }

    if (tbody) {
      if (!rows.length) {
        tbody.innerHTML = `<tr><td colspan="9" class="rt-empty-cell">No EKF vs UKF comparison results yet.</td></tr>`;
      } else {
        tbody.innerHTML = rows
          .map((r) => {
            const cls = r.estimator === "ukf" ? "active-row" : "";
            const psdTag = r.allPsd ? `<span class="rt-badge ok">PSD</span>` : `<span class="rt-badge alert">NON-PSD</span>`;
            return `
              <tr class="${cls}">
                <td><b>${escapeHtml(r.label)}</b></td>
                <td>${fmt(r.posRmseKm, 3)}</td>
                <td>${fmt(r.velRmseKmS, 5)}</td>
                <td>${fmt(r.meanNees, 2)}</td>
                <td>${fmt(r.neesConsistencyRate * 100, 1)}%</td>
                <td>${r.meanNormalizedNis != null ? fmt(r.meanNormalizedNis, 3) : "—"}</td>
                <td>${r.totalGated} / ${r.totalFailedUpdates}</td>
                <td>${psdTag} (${r.repairedTrials} rep)</td>
                <td>${fmt(r.meanRuntimeMs, 1)}</td>
              </tr>`;
          })
          .join("");
      }
    }
  }

  async loadAnomalyOverview({ silent = false } = {}) {
    if (!this.backendAvailable || this.anomalyInFlight) return null;
    try {
      const ov = await fetchJsonStrict("/api/anomalies");
      this.anomalyOverview = ov;
      if (ov?.latest_scenario_run) {
        this.anomalyRun = ov.latest_scenario_run;
      }
      this.anomalyError = null;
      this._renderAnomalyDiagnosticsPanel();
      return ov;
    } catch (err) {
      if (!silent) {
        this.anomalyError = err?.message || "Failed to load anomaly intelligence.";
        this._renderAnomalyDiagnosticsPanel();
      }
      return null;
    }
  }

  async runAnomalyScenario({ silent = false } = {}) {
    if (!this.backendAvailable || this.anomalyInFlight) return null;
    const scenarioMode = document.querySelector("#rt-anom-scenario")?.value || "maneuver_like_state_change";
    const estimatorType = document.querySelector("#rt-anom-estimator")?.value || "ekf";
    const cusumH = Number(document.querySelector("#rt-anom-cusum-h")?.value ?? 4.5);
    const glrThr = Number(document.querySelector("#rt-anom-glr-thr")?.value ?? 11.5);

    this.anomalyInFlight = true;
    this.anomalyError = null;
    this._renderControlsAvailability();

    try {
      const res = await fetchJsonStrict("/api/anomalies/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          scenario_mode: scenarioMode,
          estimator_type: estimatorType,
          cusum_h: Number.isFinite(cusumH) ? cusumH : 4.5,
          glr_threshold: Number.isFinite(glrThr) ? glrThr : 11.5,
        }),
      });
      this.anomalyRun = res;
      this.anomalyTrackHistory = res;
      this._renderAnomalyDiagnosticsPanel();
      return res;
    } catch (err) {
      if (!silent) {
        this.anomalyError = err?.message || "Anomaly scenario execution failed.";
        this._renderAnomalyDiagnosticsPanel();
      }
      return null;
    } finally {
      this.anomalyInFlight = false;
      this._renderControlsAvailability();
    }
  }

  async runAnomalyBenchmarkSuite({ silent = false } = {}) {
    if (!this.backendAvailable || this.anomalyInFlight) return null;
    const estimatorType = document.querySelector("#rt-anom-estimator")?.value || "ekf";
    const cusumH = Number(document.querySelector("#rt-anom-cusum-h")?.value ?? 4.5);
    const glrThr = Number(document.querySelector("#rt-anom-glr-thr")?.value ?? 11.5);

    this.anomalyInFlight = true;
    this.anomalyError = null;
    this._renderControlsAvailability();

    try {
      const res = await fetchJsonStrict("/api/anomalies/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          run_full_benchmark: true,
          estimator_type: estimatorType,
          n_trials: 2,
          cusum_h: Number.isFinite(cusumH) ? cusumH : 4.5,
          glr_threshold: Number.isFinite(glrThr) ? glrThr : 11.5,
        }),
      });
      this.anomalyBenchmark = res;
      this._renderAnomalyDiagnosticsPanel();
      return res;
    } catch (err) {
      if (!silent) {
        this.anomalyError = err?.message || "12-scenario anomaly benchmark failed.";
        this._renderAnomalyDiagnosticsPanel();
      }
      return null;
    } finally {
      this.anomalyInFlight = false;
      this._renderControlsAvailability();
    }
  }

  _renderAnomalyDiagnosticsPanel() {
    const errEl = document.querySelector("#rt-anom-error");
    if (errEl) {
      if (this.anomalyError) {
        errEl.hidden = false;
        errEl.textContent = this.anomalyError;
      } else {
        errEl.hidden = true;
        errEl.textContent = "";
      }
    }

    const badge = document.querySelector("#rt-anom-badge");
    const sumStrip = document.querySelector("#rt-anom-summary-strip");
    const candStrip = document.querySelector("#rt-anom-candidates-strip");
    const evBox = document.querySelector("#rt-anom-evidence-box");
    const chartWrap = document.querySelector("#rt-anom-chart-wrap");
    const tlBody = document.querySelector("#rt-anom-timeline-body");
    const benchMetrics = document.querySelector("#rt-anom-bench-metrics");
    const benchBody = document.querySelector("#rt-anom-bench-body");

    const activeView = this.anomalyRun || this.anomalyTrackHistory;
    const ov = this.anomalyOverview;
    if (badge && activeView) {
      const cls = activeView.classification || "NORMAL";
      badge.className = `rt-chip ${anomalyClassificationTone(cls)}`;
      badge.textContent = `${cls} · ${String(activeView.estimator_type || "ekf").toUpperCase()} · SIMULATED`;
    }

    if (sumStrip && ov) {
      const cc = ov.classification_counts || {};
      sumStrip.innerHTML = [
        `<span class="rt-ms-pill ok"><strong>NORMAL</strong> ${cc.NORMAL ?? 0}</span>`,
        `<span class="rt-ms-pill warn"><strong>OUTLIER</strong> ${cc.ISOLATED_OUTLIER ?? 0}</span>`,
        `<span class="rt-ms-pill warn"><strong>SENSOR</strong> ${cc.SENSOR_ANOMALY ?? 0}</span>`,
        `<span class="rt-ms-pill alert"><strong>ORBITAL CAND</strong> ${cc.ORBITAL_ANOMALY_CANDIDATE ?? 0}</span>`,
        `<span class="rt-ms-pill"><strong>INSUFF</strong> ${cc.INSUFFICIENT_EVIDENCE ?? 0}</span>`,
      ].join("");
    }

    if (candStrip && ov) {
      const cands = ov.active_candidates || [];
      candStrip.innerHTML = cands.length
        ? cands.map((c) => `<span class="rt-ms-pill ${anomalyClassificationTone(c.classification)}"><strong>${escapeHtml(c.track_id)}</strong> ${escapeHtml(c.classification)} · Score ${fmt(c.latest_anomaly_score, 2)}</span>`).join("")
        : `<span class="rt-ms-pill ok"><strong>TRACKER MONITOR</strong> No active anomaly candidates across active tracks</span>`;
    }

    if (evBox && activeView) {
      const lev = activeView.latest_evidence;
      const cus = lev?.detector_results?.cusum;
      const glr = lev?.detector_results?.glr;
      const interp = lev?.interpretation;
      const cls = activeView.classification || "NORMAL";
      evBox.innerHTML = `
        <div><strong>${escapeHtml(activeView.track_id || "—")}</strong> · <span class="rt-badge ${anomalyClassificationTone(cls)}">${escapeHtml(cls)}</span> · Severity: <b>${escapeHtml(activeView.severity || "NONE")}</b> · Evidence Score: <b>${activeView.confidence != null ? fmt(activeView.confidence, 3) : "—"}</b></div>
        <div>CUSUM: <b>${cus ? `${cus.drift_direction} (+${fmt(cus.cusum_pos, 2)} / -${fmt(cus.cusum_neg, 2)} / Mag ${fmt(cus.cusum_mag, 2)})` : "—"}</b> · GLR: <b>${glr ? `${fmt(glr.glr_stat, 2)} / ${fmt(glr.glr_threshold, 1)}` : "—"}</b> ${glr?.changepoint_timestamp_utc ? `(CP: ${escapeHtml(formatUtcCompact(glr.changepoint_timestamp_utc))})` : ""}</div>
        <div>Sensor Agreement: <b>${escapeHtml(interp?.corroboration_status || "—")}</b> · Latest NIS/dof: <b>${lev ? fmt(lev.normalized_nis, 3) : "—"}</b></div>
        <div>${escapeHtml(activeView.explanation || lev?.explanation || "")}</div>
        <div class="rt-footnote">${escapeHtml(interp?.caveat || "Statistical evidence score is NOT a calibrated maneuver probability.")}</div>`;
    }

    if (chartWrap && activeView?.timeline) {
      chartWrap.innerHTML = buildAnomalyTimelineSvg(activeView.timeline, activeView.config);
    }

    if (tlBody && activeView?.timeline) {
      const rows = activeView.timeline.slice(-18).reverse();
      if (!rows.length) {
        tlBody.innerHTML = `<tr><td colspan="6" class="rt-empty-cell">No timeline points yet.</td></tr>`;
      } else {
        tlBody.innerHTML = rows
          .map((p) => {
            const cls = p.classification || "NORMAL";
            return `
              <tr>
                <td>${escapeHtml(formatUtcCompact(p.timestamp))}</td>
                <td>${escapeHtml(String(p.sensor_type || "").toUpperCase())}</td>
                <td>${fmt(p.normalized_nis, 3)}</td>
                <td>+${fmt(p.cusum_pos, 2)} / -${fmt(p.cusum_neg, 2)} / ${fmt(p.cusum_mag, 2)}</td>
                <td>${fmt(p.glr_stat, 2)}${p.glr_triggered ? " *" : ""}</td>
                <td><span class="rt-badge ${anomalyClassificationTone(cls)}">${escapeHtml(cls)}</span> (${fmt(p.confidence, 2)})</td>
              </tr>`;
          })
          .join("");
      }
    }

    if (benchMetrics && this.anomalyBenchmark?.aggregate_metrics) {
      const am = this.anomalyBenchmark.aggregate_metrics;
      benchMetrics.innerHTML = `
        <div><span>True Positive Rate</span><strong>${fmt((am.true_positive_rate || 0) * 100, 1)}%</strong></div>
        <div><span>False Positive Rate</span><strong>${fmt((am.false_positive_rate || 0) * 100, 1)}%</strong></div>
        <div><span>Precision / Recall</span><strong>${fmt((am.precision || 0) * 100, 1)}% / ${fmt((am.recall || 0) * 100, 1)}%</strong></div>
        <div><span>F1 Score</span><strong>${fmt(am.f1_score, 3)}</strong></div>
        <div><span>Mean Det Delay</span><strong>${am.mean_detection_delay_seconds != null ? `${fmt(am.mean_detection_delay_seconds, 0)}s` : "—"}</strong></div>
        <div><span>FA / Track-Hr</span><strong>${fmt(am.false_alarms_per_track_hour, 3)}</strong></div>`;
    }

    if (benchBody && this.anomalyBenchmark?.scenarios) {
      const scEntries = Object.values(this.anomalyBenchmark.scenarios);
      benchBody.innerHTML = scEntries
        .map((s) => `
          <tr>
            <td><b>${escapeHtml(s.scenario_mode)}</b></td>
            <td>${fmt((s.persistent_detection_rate || 0) * 100, 0)}%</td>
            <td>${fmt((s.orbital_candidate_rate || 0) * 100, 0)}% / ${fmt((s.sensor_anomaly_rate || 0) * 100, 0)}% / ${fmt((s.isolated_outlier_rate || 0) * 100, 0)}%</td>
            <td>${s.mean_detection_delay_seconds != null ? fmt(s.mean_detection_delay_seconds, 0) : "—"}</td>
            <td>${s.mean_changepoint_error_seconds != null ? fmt(s.mean_changepoint_error_seconds, 0) : "—"}</td>
          </tr>`)
        .join("");
    }
    this._renderRedesignedSections();
  }

  async loadMlCorrectionStatus({ silent = false } = {}) {
    if (!this.backendAvailable || this.mlInFlight) return null;
    try {
      const status = await fetchJsonStrict("/api/ml-correction/status");
      this.mlStatus = status;
      if (status?.evaluation) {
        this.mlEvaluation = status.evaluation;
      }
      this.mlError = null;
      this._renderMlCorrectionPanel();
      return status;
    } catch (err) {
      if (!silent) {
        this.mlError = err?.message || "Failed to load ML correction status.";
        this._renderMlCorrectionPanel();
      }
      return null;
    }
  }

  async runMlPrediction({ silent = false } = {}) {
    if (!this.backendAvailable || this.mlInFlight) return null;
    const noradId = Number(document.querySelector("#rt-ml-object")?.value || 33741);
    const dtSeconds = Number(document.querySelector("#rt-ml-horizon")?.value || 1800);

    this.mlInFlight = true;
    this.mlError = null;
    this._renderControlsAvailability();

    try {
      const pred = await fetchJsonStrict("/api/ml-correction/predict", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          norad_id: Math.trunc(noradId),
          dt_seconds: dtSeconds,
        }),
      });
      this.mlPrediction = pred;
      this._renderMlCorrectionPanel();
      return pred;
    } catch (err) {
      if (!silent) {
        this.mlError = err?.message || "ML prediction failed.";
        this._renderMlCorrectionPanel();
      }
      return null;
    } finally {
      this.mlInFlight = false;
      this._renderControlsAvailability();
    }
  }

  async runMlEvaluation({ silent = false } = {}) {
    if (!this.backendAvailable || this.mlInFlight) return null;
    this.mlInFlight = true;
    this.mlError = null;
    this._renderControlsAvailability();

    try {
      const ev = await fetchJsonStrict("/api/ml-correction/evaluate");
      this.mlEvaluation = ev;
      this._renderMlCorrectionPanel();
      return ev;
    } catch (err) {
      if (!silent) {
        this.mlError = err?.message || "ML held-out evaluation failed.";
        this._renderMlCorrectionPanel();
      }
      return null;
    } finally {
      this.mlInFlight = false;
      this._renderControlsAvailability();
    }
  }

  _renderMlCorrectionPanel() {
    const errEl = document.querySelector("#rt-ml-error");
    if (errEl) {
      if (this.mlError) {
        errEl.hidden = false;
        errEl.textContent = this.mlError;
      } else {
        errEl.hidden = true;
        errEl.textContent = "";
      }
    }

    const badge = document.querySelector("#rt-ml-badge");
    const predBox = document.querySelector("#rt-ml-pred-box");
    const metricsEl = document.querySelector("#rt-ml-eval-metrics");
    const oodBody = document.querySelector("#rt-ml-ood-body");
    const evalBody = document.querySelector("#rt-ml-eval-body");

    if (badge && this.mlPrediction) {
      const gs = formatMlGateStatus(this.mlPrediction);
      badge.className = `rt-chip ${gs.badgeClass}`;
      badge.textContent = `${gs.label} · PREDICTED`;
    }

    if (predBox && this.mlPrediction) {
      const p = this.mlPrediction;
      const gs = formatMlGateStatus(p);
      const reasons = p.fallback_reasons?.length ? p.fallback_reasons.join("; ") : "Inside validated LEO domain & Mahalanobis bound";
      predBox.innerHTML = `
        <div><strong>NORAD ${escapeHtml(p.norad_cat_id)} (${escapeHtml(p.object_name)})</strong> · Split: <b>${escapeHtml(p.split_membership)}</b> · <span class="rt-badge ${gs.badgeClass}">${escapeHtml(gs.label)}</span></div>
        <div>Gated RIC Residual: <b>[${(p.gated_residual_ric || []).slice(0, 3).map((v) => fmt(v, 4)).join(", ")}] km</b> · Epistemic σ: <b>${fmt(p.epistemic_pos_sigma_km, 4)} km</b></div>
        <div>Mahalanobis OOD d_M: <b>${fmt(p.mahalanobis_ood_distance, 2)} / ${fmt(p.ood_hard_threshold, 2)}</b> · Rel Energy ΔE/E: <b>${Number(p.relative_energy_change || 0).toExponential(2)}</b> · Cov PSD: <b>${p.cov_metrics_teme?.is_psd ? "YES" : "NO"}</b></div>
        <div>SGP4 vs Cowell+J2 Disagreement: <b>${fmt(p.sgp4_cowell_disagreement_km, 4)} km</b> <span class="rt-muted">(${escapeHtml(p.disagreement_note)})</span></div>
        <div>Gating Decision: <b>${escapeHtml(reasons)}</b></div>`;
    }

    const ev = this.mlEvaluation;
    if (metricsEl && ev?.heldout_metrics) {
      const hm = ev.heldout_metrics;
      const iso = ev.dataset_isolation || {};
      metricsEl.innerHTML = `
        <div><span>Train / Val / Eval NORADs</span><strong>${iso.train_norad_count ?? 0} / ${iso.val_norad_count ?? 0} / ${iso.eval_norad_count ?? 0} (0 Overlap)</strong></div>
        <div><span>Baseline → ML Pos RMSE</span><strong>${fmt(hm.baseline_pos_rmse_km, 4)} → ${fmt(hm.corrected_pos_rmse_km, 4)} km (${fmt(hm.pos_rmse_improvement_pct, 1)}%)</strong></div>
        <div><span>Baseline → ML Vel RMSE</span><strong>${fmt(hm.baseline_vel_rmse_km_s, 6)} → ${fmt(hm.corrected_vel_rmse_km_s, 6)} km/s</strong></div>
        <div><span>SGP4-Cowell Model Disag.</span><strong>${fmt(hm.mean_sgp4_cowell_disagreement_km, 4)} km (Not Error)</strong></div>
        <div><span>Mean Gate / Fallbacks</span><strong>g=${fmt(hm.mean_gate_weight, 3)} · ${hm.eval_fallback_count ?? 0} / ${iso.eval_sample_count ?? 0}</strong></div>
        <div><span>PSD Cov / OOD Fallbacks</span><strong>${hm.all_covariances_psd ? "ALL PSD" : "FAIL"} · ${ev.ood_fallback_verification?.all_fell_back_safely ? "100% OOD SAFE" : "CHECK"}</strong></div>`;
    }

    if (oodBody && ev?.ood_fallback_verification?.cases) {
      oodBody.innerHTML = ev.ood_fallback_verification.cases
        .map((c) => `
          <tr>
            <td><b>${escapeHtml(c.case)}</b></td>
            <td>${fmt(c.gate_weight, 2)}</td>
            <td><span class="rt-badge ${c.fallback_to_baseline ? "ok" : "alert"}">${c.fallback_to_baseline ? "FALLBACK" : "ACTIVE"}</span></td>
            <td>${c.exact_baseline_preserved ? "EXACT (g=0)" : "MODIFIED"}</td>
          </tr>`)
        .join("");
    }

    if (evalBody && ev?.eval_samples_preview) {
      evalBody.innerHTML = ev.eval_samples_preview
        .map((r) => `
          <tr>
            <td><b>${escapeHtml(r.norad_cat_id)}</b> · ${fmt(r.dt_seconds / 60, 0)}m</td>
            <td>${fmt(r.altitude_km, 0)}</td>
            <td>${fmt(r.baseline_pos_err_km, 4)} → ${fmt(r.corrected_pos_err_km, 4)}</td>
            <td>${fmt(r.sgp4_cowell_disagreement_km, 4)} km</td>
            <td>g=${fmt(r.gate_weight, 2)} · ${fmt(r.mahalanobis_ood, 2)}</td>
          </tr>`)
        .join("");
    }
  }

  async loadPhase5Schedule({ silent = false } = {}) {
    if (!this.backendAvailable || this.plannerInFlight) return null;
    try {
      const plan = await fetchJsonStrict("/api/retasking/plan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          reset_locked: false,
          global_max_observations: Math.trunc(Number(document.querySelector("#rt-plan-budget")?.value || 6)),
        }),
      });
      this.plannerSchedule = plan;
      this.plannerError = null;
      this._renderPhase5PlannerPanel();
      return plan;
    } catch (err) {
      if (!silent) {
        this.plannerError = err?.message || "Failed to load Phase 5 planner schedule.";
        this._renderPhase5PlannerPanel();
      }
      return null;
    }
  }

  async runPhase5Plan({ silent = false } = {}) {
    if (!this.backendAvailable || this.plannerInFlight) return null;
    const mode = document.querySelector("#rt-plan-mode")?.value || "CONJUNCTION_AWARE_EIG";
    const estimatorMode = document.querySelector("#rt-plan-estimator")?.value || "ekf";
    const budget = Number(document.querySelector("#rt-plan-budget")?.value || this.state?.session_config?.max_observations || 6);

    this.plannerInFlight = true;
    this.plannerError = null;
    this._renderControlsAvailability();

    try {
      const plan = await fetchJsonStrict("/api/retasking/plan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          mode,
          estimator_mode: estimatorMode,
          global_max_observations: Math.trunc(budget),
          reset_locked: true,
        }),
      });
      this.plannerSchedule = plan;
      this._renderPhase5PlannerPanel();
      this._renderRedesignedSections();
      return plan;
    } catch (err) {
      if (!silent) {
        this.plannerError = err?.message || "Phase 5 schedule optimization failed.";
        this._renderPhase5PlannerPanel();
        this._renderRedesignedSections();
      }
      return null;
    } finally {
      this.plannerInFlight = false;
      this._renderControlsAvailability();
    }
  }

  async runPhase5Replan({ silent = false } = {}) {
    if (!this.backendAvailable || this.plannerInFlight) return null;
    const mode = document.querySelector("#rt-plan-mode")?.value || "CONJUNCTION_AWARE_EIG";
    this.plannerInFlight = true;
    this.plannerError = null;
    this._renderControlsAvailability();

    try {
      const plan = await fetchJsonStrict("/api/retasking/replan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          reason: "CAUSAL_OBS_PLUS_ANOMALY_ESCALATION",
          anomaly_track_b: true,
          complete_first_pending: true,
          mode,
        }),
      });
      this.plannerSchedule = plan;
      this._renderPhase5PlannerPanel();
      return plan;
    } catch (err) {
      if (!silent) {
        this.plannerError = err?.message || "Dynamic replanning failed.";
        this._renderPhase5PlannerPanel();
      }
      return null;
    } finally {
      this.plannerInFlight = false;
      this._renderControlsAvailability();
    }
  }

  async runPhase5Evaluate({ silent = false } = {}) {
    if (!this.backendAvailable || this.plannerInFlight) return null;
    const budget = Number(document.querySelector("#rt-plan-budget")?.value || 6);
    this.plannerInFlight = true;
    this.plannerError = null;
    this._renderControlsAvailability();

    try {
      const ev = await fetchJsonStrict("/api/retasking/evaluate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          n_trials: 2,
          global_max_observations: Math.trunc(budget),
        }),
      });
      this.plannerEvaluation = ev;
      this._renderPhase5PlannerPanel();
      return ev;
    } catch (err) {
      if (!silent) {
        this.plannerError = err?.message || "5-policy closed-loop benchmark failed.";
        this._renderPhase5PlannerPanel();
      }
      return null;
    } finally {
      this.plannerInFlight = false;
      this._renderControlsAvailability();
    }
  }

  _renderPhase5PlannerPanel() {
    const errEl = document.querySelector("#rt-plan-error");
    if (errEl) {
      if (this.plannerError) {
        errEl.hidden = false;
        errEl.textContent = this.plannerError;
      } else {
        errEl.hidden = true;
        errEl.textContent = "";
      }
    }

    const badge = document.querySelector("#rt-plan-badge");
    const sensStrip = document.querySelector("#rt-plan-sensors-strip");
    const prioBody = document.querySelector("#rt-plan-prio-body");
    const oppBody = document.querySelector("#rt-plan-opp-body");
    const schedBody = document.querySelector("#rt-plan-sched-body");
    const replanBox = document.querySelector("#rt-plan-replan-box");
    const evalBody = document.querySelector("#rt-plan-eval-body");

    const plan = this.plannerSchedule;
    if (badge && plan) {
      const cBadge = formatPlannerConstraintBadge(plan.constraint_validation);
      badge.className = `rt-chip ${cBadge.badgeClass}`;
      badge.textContent = `${plan.mode} · ${cBadge.label} · SIMULATED`;
    }

    if (sensStrip && plan?.sensors_status) {
      sensStrip.innerHTML = plan.sensors_status
        .map((s) => `<span class="rt-ms-pill ${s.available ? "cyan" : "alert"}"><strong>${escapeHtml(s.sensor_type.toUpperCase())} (${escapeHtml(String(s.station || "Sensor").split("_")[0])})</strong> Cap ${s.assigned_observations}/${s.max_observations} · Rem ${s.remaining_capacity} · ${s.available ? "SIMULATED AVAIL" : "OFFLINE"}</span>`)
        .join("");
    }

    if (prioBody && plan?.priorities) {
      prioBody.innerHTML = plan.priorities
        .map((p) => `
          <tr>
            <td><b>${escapeHtml(p.track_id)}</b><br/><span class="rt-muted">${escapeHtml(p.lifecycle_state)}</span></td>
            <td>${p.pos_rss_sigma_km != null ? `${fmt(p.pos_rss_sigma_km, 3)} / +${fmt(p.predicted_sigma_growth_km, 3)} km` : "MISSING COV"}</td>
            <td>${p.time_to_tca_seconds != null ? `dt=${fmt(p.time_to_tca_seconds, 0)}s` : "—"}</td>
            <td>${escapeHtml(p.anomaly_classification)}</td>
            <td><b>${fmt(p.priority_score, 3)}</b><br/><span class="rt-muted">${escapeHtml(p.explanation)}</span></td>
          </tr>`)
        .join("");
    }

    if (oppBody && plan?.opportunities) {
      const sortedOpps = [...plan.opportunities]
        .sort((a, b) => Number(b.feasible) - Number(a.feasible) || Number(b.eig_logdet_nats || 0) - Number(a.eig_logdet_nats || 0))
        .slice(0, 14);
      oppBody.innerHTML = sortedOpps
        .map((o) => `
          <tr>
            <td><b>${escapeHtml(o.track_id)}</b> · ${escapeHtml(o.sensor_type.toUpperCase())}</td>
            <td>${escapeHtml(formatUtcCompact(o.start_utc).slice(11, 19))}</td>
            <td>${fmt(o.eig_logdet_nats, 3)} nats</td>
            <td>${fmt(o.conjunction_var_reduction_km2 ?? o.conjunction_miss_var_reduction_km2, 4)} km²</td>
            <td><span class="rt-badge ${o.feasible ? "ok" : "warn"}">${o.feasible ? "FEASIBLE" : escapeHtml((o.rejection_reasons || [])[0] || "INFEASIBLE")}</span></td>
          </tr>`)
        .join("");
    }

    if (schedBody && plan?.schedule) {
      if (!plan.schedule.length) {
        schedBody.innerHTML = `<tr><td colspan="5" class="rt-empty-cell">No feasible observations scheduled within constraints.</td></tr>`;
      } else {
        schedBody.innerHTML = plan.schedule
          .map((o) => `
            <tr>
              <td><span class="rt-badge ${o.locked ? "ok" : "cyan"}">${escapeHtml(o.status || "SCHEDULED")}</span></td>
              <td><b>${escapeHtml(o.track_id)}</b></td>
              <td>${escapeHtml(o.sensor_id)} (${fmt(o.resource_cost, 2)})</td>
              <td>${escapeHtml(formatUtcCompact(o.start_utc).slice(11, 19))} (${fmt(o.obs_duration_seconds, 0)}s)</td>
              <td>${fmt(o.eig_logdet_nats, 3)} nats · Slew ${fmt(o.slew_required_seconds ?? 0, 1)}s</td>
            </tr>`)
          .join("");
      }
    }

    if (replanBox && plan?.replan_delta) {
      const d = plan.replan_delta;
      replanBox.innerHTML = `
        <div><strong>Replan Reason:</strong> ${escapeHtml(d.reason)} · Stability: <b>${fmt((d.stability_ratio || 0) * 100, 1)}%</b></div>
        <div>Added: <b>${d.added_count ?? 0}</b> · Removed: <b>${d.removed_count ?? 0}</b> · Unchanged: <b>${d.unchanged_count ?? 0}</b></div>
        <div>Locked Completed Preserved: <b>${plan.completed_count ?? 0}</b> · Total EIG: <b>${fmt(plan.total_expected_eig_nats, 3)} nats</b></div>
        <div class="rt-trk-timeline">${(d.changed_assignments || []).slice(0, 6).map((c) => `<div>Slot ${c.slot_idx}: [${escapeHtml((c.previous || []).join(", "))}] → [${escapeHtml((c.updated || []).join(", "))}]</div>`).join("") || "No slot shifts needed."}</div>`;
    }

    if (evalBody && this.plannerEvaluation?.strategies) {
      const rows = Object.values(this.plannerEvaluation.strategies);
      evalBody.innerHTML = rows
        .map((r) => `
          <tr>
            <td><b>${escapeHtml(r.mode)}</b></td>
            <td>${fmt(r.pos_rmse_km?.mean, 4)} ± ${fmt(r.pos_rmse_km?.std, 4)}</td>
            <td>${fmt(r.trace_reduction_km2?.mean, 3)}</td>
            <td>${fmt(r.logdet_reduction_nats?.mean, 3)}</td>
            <td>${fmt(r.conjunction_var_reduction_pct?.mean, 2)}%</td>
            <td>${fmt((r.utilization_rate?.mean || 0) * 100, 0)}% · ${fmt(r.efficiency_nats_per_obs?.mean, 3)}</td>
            <td>${fmt((r.mean_stability?.mean || 0) * 100, 1)}%</td>
            <td><span class="rt-badge ${r.total_constraint_violations === 0 ? "ok" : "alert"}">${r.total_constraint_violations}</span></td>
          </tr>`)
        .join("");
    }
    this._renderRedesignedSections();
  }

  _syncVisualizationModeButtons() {
    const viewModes = this.uiPrefs?.viewModes || {};
    document.querySelectorAll?.("[data-rt-viz]")?.forEach((btn) => {
      const viz = btn.dataset.rtViz;
      const mode = btn.dataset.rtMode;
      btn.classList?.toggle?.("active", viewModes[viz] === mode);
    });
  }

  _renderOverviewObservationResult() {
    const el = document.querySelector("#rt-ov-last-obs");
    if (!el) return;
    if (this.observationFeedback) {
      this._setObservationFeedback(this.observationFeedback.message, this.observationFeedback.tone);
    }

    const obsLog = Array.isArray(this.state?.observation_log) ? this.state.observation_log : [];
    const res = this.lastObservationResult;
    const latestObs = res?.observation || (obsLog.length ? obsLog[obsLog.length - 1] : null);

    if (!res && !latestObs) {
      el.hidden = true;
      el.innerHTML = "";
      return;
    }

    if (res && !res.executed) {
      el.hidden = false;
      el.className = "rt-ov-last-obs is-warn";
      el.innerHTML = `
        <div class="rt-ov-last-obs-head">
          <strong>Observation Not Executed (Slot ${escapeHtml(res.slot ?? "—")})</strong>
          <span class="sim-pill">SIMULATED</span>
        </div>
        <p class="rt-ov-last-obs-next">${escapeHtml(res.reason || "No return received or sensor unavailable; filter state unchanged.")}</p>`;
      return;
    }

    const ekf = res?.ekf_update || {};
    const prePos = latestObs.pre_pos_rss_std_km ?? ekf.pre_pos_rss_std_km;
    const postPos = latestObs.post_pos_rss_std_km ?? ekf.post_pos_rss_std_km;
    const redKm = ekf.pos_rss_reduction_km != null
      ? Number(ekf.pos_rss_reduction_km)
      : Number.isFinite(Number(prePos)) && Number.isFinite(Number(postPos))
        ? Number(prePos) - Number(postPos)
        : null;
    const zMeas = formatMeasurement(latestObs, latestObs.z_meas);
    const hPred = formatMeasurement(latestObs, latestObs.h_pred);
    const conjBefore = res?.conjunction_before || latestObs.screening_before || {};
    const conjAfter = res?.conjunction_after || latestObs.screening_after || {};
    const missBefore = conjBefore.d_miss_est_km;
    const missAfter = conjAfter.d_miss_est_km;
    const sigmaBefore = conjBefore.sigma_miss_tca_km;
    const sigmaAfter = conjAfter.sigma_miss_tca_km;
    const hasMissDelta = Number.isFinite(Number(missBefore)) && Number.isFinite(Number(missAfter));
    const hasSigmaDelta = Number.isFinite(Number(sigmaBefore)) && Number.isFinite(Number(sigmaAfter));
    const deltaMiss = hasMissDelta ? Number(missAfter) - Number(missBefore) : null;
    const deltaMissSigma = hasSigmaDelta ? Number(sigmaAfter) - Number(sigmaBefore) : null;
    const posReduced = redKm != null && redKm > 0;
    const missSigmaWorsened = deltaMissSigma != null && deltaMissSigma > 0;
    const missSigmaReduced = deltaMissSigma != null && deltaMissSigma < 0;
    const missWorsened = deltaMiss != null && deltaMiss < 0;
    const bandBefore = conjBefore.estimated_risk_band;
    const bandAfter = conjAfter.estimated_risk_band;
    const hasBand = bandBefore != null || bandAfter != null;
    const bandDisplay = bandBefore && bandAfter
      ? `${formatRiskBandLabel(bandBefore)} → ${formatRiskBandLabel(bandAfter)}`
      : bandAfter != null
        ? formatRiskBandLabel(bandAfter)
        : "Not available";

    let cardToneClass = "";
    let interpClass = "";
    let interpText = "";
    if (posReduced && (missSigmaWorsened || missWorsened)) {
      cardToneClass = " is-mixed";
      interpClass = " is-mixed";
      const details = [];
      if (missSigmaWorsened) details.push(`miss-distance uncertainty increased (+${fmt(Math.abs(deltaMissSigma), 3)} km)`);
      if (missWorsened) details.push(`predicted miss distance decreased (${fmt(deltaMiss, 3)} km closer)`);
      interpText = `Mixed result: local EKF position σ decreased (-${fmt(Math.abs(redKm), 3)} km), but ${details.join(" and ")}. Do not interpret as an overall collision-risk reduction.`;
    } else if (!posReduced && (missSigmaWorsened || missWorsened)) {
      cardToneClass = " is-warn";
      interpClass = " is-warn";
      const details = [];
      if (missSigmaWorsened) details.push(`miss-distance uncertainty increased (+${fmt(Math.abs(deltaMissSigma), 3)} km)`);
      if (missWorsened) details.push(`predicted miss distance decreased (${fmt(deltaMiss, 3)} km closer)`);
      interpText = `Screening metrics worsened (${details.join("; ")}) and local EKF position σ did not decrease. Not an overall collision-risk reduction.`;
    } else if (posReduced && missSigmaReduced) {
      interpClass = " is-improved";
      interpText = `Local EKF position σ (-${fmt(Math.abs(redKm), 3)} km) and propagated miss-distance uncertainty (-${fmt(Math.abs(deltaMissSigma), 3)} km) both decreased. No operational collision probability (Pc) is claimed.`;
    } else if (!hasSigmaDelta || !hasMissDelta) {
      interpText = "One or more pre/post TCA screening metrics are Not available for this logged observation.";
    }

    const posCellClass = posReduced ? "is-improved" : (redKm != null && redKm < 0 ? "is-worsened" : "");
    const missCellClass = missWorsened ? "is-worsened" : "";
    const scrCellClass = missSigmaWorsened ? "is-worsened" : (missSigmaReduced ? "is-improved" : "");

    const nextRec = this.state?.next_recommendation || {};
    const sc = this.state?.scenario || {};
    const nextText = nextRec.can_observe && nextRec.selected_norad_id
      ? `Next recommended: NORAD ${nextRec.selected_norad_id} (${nextRec.selected_target === "object_a" ? sc.name_a || "Object A" : sc.name_b || "Object B"})`
      : this.state?.progress?.pass_complete
        ? "Pass window completed — no further slots remain."
        : (nextRec.reason || "No further immediate observation eligible.");

    el.hidden = false;
    el.className = `rt-ov-last-obs${cardToneClass}`;
    el.innerHTML = `
      <div class="rt-ov-last-obs-head">
        <strong>Last Completed Observation · NORAD ${escapeHtml(latestObs.norad_id ?? "—")} · ${escapeHtml(latestObs.station || sc.station?.name || "Almaty")} ${escapeHtml(latestObs.sensor_name || "LiDAR")}</strong>
        <span class="sim-pill">SIMULATED · EKF UPDATED</span>
      </div>
      <div class="rt-obs-grid">
        <div class="rt-obs-cell">
          <span>Timestamp (UTC)</span>
          <strong>${latestObs.timestamp_utc ? escapeHtml(formatUtcCompact(latestObs.timestamp_utc)) : "Not available"}</strong>
          <small>Slot ${escapeHtml(latestObs.slot ?? "—")} · El ${fmt(latestObs.elevation_deg, 1)}°</small>
        </div>
        <div class="rt-obs-cell">
          <span>Simulated Measurement</span>
          <strong>${escapeHtml(zMeas)}</strong>
          <small>Pred ${escapeHtml(hPred)} · NIS ${fmt(latestObs.nis, 3)}</small>
        </div>
        <div class="rt-obs-cell ${posCellClass}">
          <span>Position Uncertainty (Before → After)</span>
          <strong>${Number.isFinite(Number(prePos)) && Number.isFinite(Number(postPos)) ? `${fmt(prePos, 3)} → ${fmt(postPos, 3)} km` : "Not available"}</strong>
          <small>${redKm != null ? `Local Δ: ${redKm >= 0 ? "-" : "+"}${fmt(Math.abs(redKm), 3)} km (${redKm > 0 ? "reduced" : "expanded"})` : "Not available"}</small>
        </div>
        <div class="rt-obs-cell ${missCellClass}">
          <span>Screening Miss Distance (Before → After)</span>
          <strong>${hasMissDelta ? `${fmt(missBefore, 3)} → ${fmt(missAfter, 3)} km` : "Not available"}</strong>
          <small>${hasMissDelta ? `Δ ${deltaMiss >= 0 ? "+" : "-"}${fmt(Math.abs(deltaMiss), 3)} km (${missWorsened ? "closer" : "farther"})` : "Not available"}</small>
        </div>
        <div class="rt-obs-cell ${scrCellClass}">
          <span>Miss-Distance Uncertainty (Before → After)</span>
          <strong>${hasSigmaDelta ? `${fmt(sigmaBefore, 3)} → ${fmt(sigmaAfter, 3)} km` : "Not available"}</strong>
          <small>${hasSigmaDelta ? `Miss σ Δ: ${deltaMissSigma >= 0 ? "+" : "-"}${fmt(Math.abs(deltaMissSigma), 3)} km (${missSigmaWorsened ? "expanded" : "reduced"})` : "Not available"}</small>
        </div>
        <div class="rt-obs-cell">
          <span>Screening Risk Band (Before → After)</span>
          <strong title="${escapeHtml([bandBefore, bandAfter].filter(Boolean).join(" -> "))}">${escapeHtml(bandDisplay)}</strong>
          <small>${hasBand ? "Prototype distance band (no Pc)" : `PSD: ${latestObs.posterior_is_psd ? "OK" : "Not available"}`}</small>
        </div>
      </div>
      ${interpText ? `<p class="rt-obs-interpretation${interpClass}">${escapeHtml(interpText)}</p>` : ""}
      <p class="rt-ov-last-obs-next">${escapeHtml(nextText)} · Executed observations: <b>${escapeHtml(this.state?.progress?.total_observations_executed ?? obsLog.length)}</b> · Remaining budget: <b>${escapeHtml(this.state?.progress?.budget_remaining ?? "—")}</b></p>`;
  }

  _renderRedesignedSections() {
    const kpisEl = document.querySelector("#rt-overview-kpis");
    if (!kpisEl && !document.querySelector("#rt-targets-unified-body") && !document.querySelector("#rt-sensors-cards")) {
      return;
    }

    this._syncVisualizationModeButtons();
    const vm = this.uiPrefs?.viewModes || {};
    const filters = this.uiPrefs?.filters || {};
    const model = buildUnifiedRetaskingModel({
      state: this.state,
      plannerSchedule: this.plannerSchedule,
      trackingSummary: this.trackingSummary,
      trackingMetrics: this.trackingMetrics,
      anomalyRun: this.anomalyRun,
      anomalyOverview: this.anomalyOverview,
      selectedTargetId: this.uiPrefs?.selectedTargetId,
      filters,
    });

    // Populate global target dropdown without clobbering active filter selection
    const globalTargetEl = document.querySelector("#rt-global-target");
    if (globalTargetEl && Array.isArray(model.targets) && model.targets.length) {
      const cur = filters.targetId || "all";
      globalTargetEl.innerHTML = `<option value="all">All Targets (${model.targets.length})</option>` +
        model.targets.map((t) => `<option value="${escapeHtml(t.trackId)}">${escapeHtml(t.trackId)} · ${escapeHtml(t.objectName)}</option>`).join("");
      globalTargetEl.value = cur;
    }

    // --- SECTION A: OVERVIEW ---
    this._renderOverviewObservationResult();

    if (kpisEl) {
      const m = model.overviewMetrics;
      const execUtilPct = m.executionBudget > 0 && m.executedObservations != null
        ? Math.round((m.executedObservations / m.executionBudget) * 100)
        : null;
      const executedCap = m.budgetRemaining != null
        ? `${m.plannedObservations} planned · ${m.budgetRemaining} remaining`
        : `${m.plannedObservations} planned in schedule`;
      const eigCaption = m.totalMeasuredPosReductionKm != null
        ? `Predicted gain (pre-obs) · Actual Δ pos σ: -${fmt(m.totalMeasuredPosReductionKm, 3)} km`
        : "Predicted EIG (pre-observation)";
      kpisEl.innerHTML = [
        renderMetricCardHtml({ label: "Needs Attention", value: m.targetsNeedingAttention, tone: m.targetsNeedingAttention > 0 ? "warn" : "ok", caption: `Out of ${m.activeTargets} tracked objects` }),
        renderMetricCardHtml({ label: "Sensor Opps", value: m.availableOpportunities, unit: m.totalOpportunities != null ? `/ ${m.totalOpportunities}` : "", caption: "Feasible visibility windows" }),
        renderMetricCardHtml({
          label: "Executed / Budget",
          value: m.executionBudget != null ? `${m.executedObservations} / ${m.executionBudget}` : m.executedObservations,
          tone: m.executedObservations > 0 ? "ok" : "cyan",
          caption: executedCap,
        }),
        renderMetricCardHtml({ label: "Expected EIG", value: m.expectedInfoGainNats != null ? fmt(m.expectedInfoGainNats, 3) : null, unit: "nats", tone: "cyan", caption: eigCaption }),
        renderMetricCardHtml({
          label: "Executed Usage",
          value: execUtilPct != null ? `${execUtilPct}%` : null,
          tone: execUtilPct > 0 ? "ok" : "normal",
          caption: m.executionBudget != null ? `${m.executedObservations} completed of ${m.executionBudget} budget` : "Budget pending",
        }),
      ].join("");
    }

    const recHead = document.querySelector("#rt-ov-rec-headline");
    const recWhy = document.querySelector("#rt-ov-rec-why");
    if (recHead) {
      const rec = this.state?.next_recommendation || {};
      const sc = this.state?.scenario || {};
      if (rec.can_observe && rec.selected_norad_id) {
        const name = rec.selected_target === "object_a" ? sc.name_a : sc.name_b;
        recHead.textContent = `Observe NORAD ${rec.selected_norad_id} (${name || rec.selected_target})`;
      } else if (this.state?.progress?.pass_complete) {
        recHead.textContent = "Pass window completed";
      } else {
        recHead.textContent = "No immediate observation executable";
      }
      if (recWhy) {
        recWhy.textContent = buildSelectionExplanation(rec, sc);
      }
    }

    const narrEl = document.querySelector("#rt-overview-narrative");
    if (narrEl) {
      narrEl.innerHTML = `
        <p class="rt-narr-headline">${escapeHtml(model.narrative.headline)}</p>
        <ul class="rt-narr-list">${model.narrative.bullets.map((b) => `<li>${escapeHtml(b)}</li>`).join("")}</ul>`;
    }

    const execCount = model.overviewMetrics.executedObservations || 0;
    const prioTag = document.querySelector("#rt-ov-prio-tag");
    if (prioTag) prioTag.textContent = execCount > 0 ? `PLANNED · ${execCount} OBS DONE` : "PLANNED";
    const sensorTag = document.querySelector("#rt-ov-sensor-tag");
    if (sensorTag) sensorTag.textContent = execCount > 0 ? `PLANNED VS ${execCount} COMPLETED` : "PLANNED (0 COMPLETED)";
    const utilTag = document.querySelector("#rt-ov-util-tag");
    if (utilTag) utilTag.textContent = `${execCount} EXECUTED`;

    const ovSensorsEl = document.querySelector("#rt-ov-sensors-viz");
    if (ovSensorsEl) {
      const slices = model.sensors.map((s) => ({
        label: String(s.label || s.sensorType || "Sensor").split(" ")[0],
        value: s.assignedObservations || 0,
        color: SENSOR_COLORS[s.sensorType] || SENSOR_COLORS.other,
      }));
      const mode = vm.overviewSensors || "chart";
      const obsLog = Array.isArray(this.state?.observation_log) ? this.state.observation_log : [];
      const bodyHtml = mode === "table"
        ? `<table class="rt-table"><thead><tr><th>Sensor</th><th>Feasible</th><th>Planned</th><th>Completed</th><th>Remaining Cap</th></tr></thead><tbody>${model.sensors.map((s) => {
          const done = obsLog.filter((o) => (o.sensor_type || "lidar") === s.sensorType).length;
          return `<tr><td><b>${escapeHtml(s.label)}</b></td><td>${s.feasibleCount}</td><td>${s.assignedObservations}</td><td>${done}</td><td>${s.remainingCapacity ?? "Not available"}</td></tr>`;
        }).join("")}</tbody></table>`
        : renderDonutChartSvg(slices, {
          centerLabel: execCount > 0 ? `${execCount} done` : "Planned",
          unit: "planned",
          loading: this.plannerInFlight,
        });
      ovSensorsEl.innerHTML = wrapChartContainer({
        title: "Planned Sensor Allocation",
        subtitle: `Planned assignments vs ${execCount} completed simulated observation(s)`,
        units: "observations",
        bodyHtml,
      });
    }

    const ovPrioEl = document.querySelector("#rt-ov-priorities-viz");
    if (ovPrioEl) {
      const mode = vm.overviewPriorities || "chart";
      const barItems = model.filteredTargets.map((t) => ({
        label: t.trackId,
        value: t.priorityScore,
        digits: 3,
        color: t.needsAttention ? "#f59e0b" : "#38bdf8",
        note: t.objectName,
      }));
      const bodyHtml = mode === "table"
        ? `<table class="rt-table"><thead><tr><th>Track</th><th>Planned Priority</th><th>Pos σ (km)</th><th>Status</th></tr></thead><tbody>${model.filteredTargets.map((t) => `<tr><td><b>${escapeHtml(t.trackId)}</b></td><td>${t.priorityScore != null ? fmt(t.priorityScore, 3) : "Not available"}</td><td>${t.posSigmaKm != null ? fmt(t.posSigmaKm, 3) : "Not available"}</td><td>${escapeHtml(t.anomalyClassification)}</td></tr>`).join("")}</tbody></table>`
        : renderHorizontalBarChartSvg(barItems, { unit: "", maxValue: 1.0, loading: this.plannerInFlight, emptyText: "Run optimal schedule to compute target priority scores." });
      ovPrioEl.innerHTML = wrapChartContainer({
        title: "Target Priority Comparison",
        subtitle: execCount > 0
          ? `Pre-observation planned scores · ${execCount} simulated obs executed (re-run schedule to recompute)`
          : "Pre-observation planned urgency combining uncertainty, growth, and conjunction relevance",
        units: "0–1 priority score",
        bodyHtml,
      });
    }

    const ovUtilEl = document.querySelector("#rt-ov-utilization-viz");
    if (ovUtilEl) {
      const m = model.overviewMetrics;
      ovUtilEl.innerHTML = wrapChartContainer({
        title: "Executed Budget Utilization",
        subtitle: `${m.executedObservations} executed of ${m.executionBudget ?? "—"} budget · ${m.plannedObservations} planned in schedule`,
        units: "completed obs (%)",
        bodyHtml: renderUtilizationGaugeHtml(m.executedObservations, m.executionBudget),
      });
    }

    // --- SECTION B: TARGETS ---
    const targetChartsWrap = document.querySelector("#rt-targets-charts-wrap");
    const targetsMainWrap = document.querySelector("#rt-targets-main-wrap");
    const targetsMode = vm.targetsView || "table";
    if (targetChartsWrap) targetChartsWrap.hidden = targetsMode !== "chart";
    if (targetsMainWrap) targetsMainWrap.hidden = false;

    const targBody = document.querySelector("#rt-targets-unified-body");
    if (targBody) {
      targBody.innerHTML = renderTargetTableRowsHtml(model.filteredTargets, model.activeTarget?.trackId);
    }
    const targDetail = document.querySelector("#rt-target-detail-panel");
    if (targDetail) {
      targDetail.innerHTML = renderTargetDetailHtml(model.activeTarget);
    }
    const targPrioChart = document.querySelector("#rt-targets-priority-chart");
    if (targPrioChart) {
      targPrioChart.innerHTML = wrapChartContainer({
        title: "Priority Ranking Chart",
        subtitle: "Ranked scheduler priority scores (higher score = greater observation value)",
        units: "normalized weight",
        bodyHtml: renderHorizontalBarChartSvg(
          model.filteredTargets.map((t) => ({ label: t.trackId, value: t.priorityScore, color: t.needsAttention ? "#f59e0b" : "#38bdf8" })),
          { maxValue: 1.0, emptyText: "Priority scores appear after scheduler evaluation." }
        ),
      });
    }
    const targUncChart = document.querySelector("#rt-targets-uncertainty-chart");
    if (targUncChart) {
      targUncChart.innerHTML = wrapChartContainer({
        title: "Uncertainty Comparison (Pos RSS σ)",
        subtitle: "Current predicted 3D position standard deviation per tracked object",
        units: "km",
        bodyHtml: renderHorizontalBarChartSvg(
          model.filteredTargets.map((t) => ({ label: t.trackId, value: t.posSigmaKm, color: "#a78bfa" })),
          { unit: "km", emptyText: "No valid covariance available (public OMMs have zero covariance)." }
        ),
      });
    }

    // --- SECTION C: SENSORS ---
    const sensorsCardsEl = document.querySelector("#rt-sensors-cards");
    if (sensorsCardsEl) {
      sensorsCardsEl.innerHTML = model.sensors.map(renderSensorAssetCardHtml).join("");
    }
    const sensorsVizEl = document.querySelector("#rt-sensors-viz-container");
    if (sensorsVizEl) {
      const oppSlices = model.sensors.map((s) => ({
        label: String(s.label || s.sensorType || "Sensor").split(" ")[0],
        value: s.feasibleCount,
        color: SENSOR_COLORS[s.sensorType] || SENSOR_COLORS.other,
      }));
      const capBars = model.sensors.map((s) => ({
        label: String(s.label || s.sensorType || "Sensor").split(" ")[0],
        value: s.feasibleCount,
        color: SENSOR_COLORS[s.sensorType] || SENSOR_COLORS.other,
        digits: 0,
      }));
      sensorsVizEl.innerHTML = `<div class="rt-two-col"><div>${wrapChartContainer({
        title: "Opportunity Distribution by Sensor",
        subtitle: "Feasible geometric windows across simulated sensor modalities",
        units: "windows",
        bodyHtml: renderDonutChartSvg(oppSlices, { centerLabel: "Feasible", unit: "win" }),
      })}</div><div>${wrapChartContainer({
        title: "Sensor-Wise Feasible Window Count",
        subtitle: "Comparison of feasible target opportunities per sensor",
        units: "opportunities",
        bodyHtml: renderHorizontalBarChartSvg(capBars, { unit: "opps" }),
      })}</div></div>`;
    }

    // --- SECTION D: SCHEDULE ---
    const schedSumEl = document.querySelector("#rt-schedule-summary-strip");
    if (schedSumEl) {
      const m = model.overviewMetrics;
      const utilPct = m.observationBudget > 0 && m.scheduledObservations != null
        ? ((m.scheduledObservations / m.observationBudget) * 100).toFixed(0) + "%"
        : "Not available";
      schedSumEl.innerHTML = `
        <span>Budget: <b>${m.observationBudget ?? "N/A"}</b></span>
        <span>Used: <b>${m.scheduledObservations ?? 0}</b></span>
        <span>Remaining: <b>${m.observationBudget != null ? Math.max(0, m.observationBudget - (m.scheduledObservations || 0)) : "N/A"}</b></span>
        <span>Utilization: <b>${utilPct}</b></span>
        <span>Violations: <b>${m.constraintViolations ?? "N/A"}</b></span>`;
    }

    const schedMode = vm.scheduleView || "timeline";
    const tlWrap = document.querySelector("#rt-schedule-timeline-wrap");
    const tblWrap = document.querySelector("#rt-schedule-table-wrap");
    if (tlWrap) {
      tlWrap.hidden = schedMode !== "timeline";
      tlWrap.innerHTML = renderScheduleTimelineHtml(model.filteredOpportunities, model.sensors, this.selectedOpportunityId);
    }
    if (tblWrap) tblWrap.hidden = schedMode !== "table";

    const inspEl = document.querySelector("#rt-schedule-decision-inspector");
    if (inspEl) {
      const pickedOpp =
        model.unifiedOpportunities.find((o) => o.opportunity_id === this.selectedOpportunityId) ||
        model.filteredSchedule[0] ||
        model.activeTarget?.recommendedOpportunity ||
        null;
      inspEl.innerHTML = renderScheduleDecisionInspectorHtml(pickedOpp);
    }

    // --- SECTION E: IMPACT & ANALYSIS (4 focused sections in 2x2 grid) ---
    const impactPlanStatus = document.querySelector("#rt-impact-plan-status");
    if (impactPlanStatus) {
      if (this.plannerError) {
        impactPlanStatus.hidden = false;
        impactPlanStatus.textContent = this.plannerError;
      } else {
        impactPlanStatus.hidden = true;
        impactPlanStatus.textContent = "";
      }
    }
    const impactPolicyChip = document.querySelector("#rt-impact-plan-policy-chip");
    if (impactPolicyChip) {
      const activePlanMode = this.plannerSchedule?.mode || this.state?.active_policy || "PREDICTED";
      impactPolicyChip.textContent = `${activePlanMode} · PREDICTED`;
    }

    const estCharts = document.querySelector("#rt-impact-est-charts");
    if (estCharts) {
      const pre = this.state?.conjunction?.before_observations || {};
      const post = this.state?.conjunction?.after_observations || {};
      const pairs = [
        { label: "TCA σ_miss", before: pre.sigma_miss_tca_km, after: post.sigma_miss_tca_km },
        { label: "Obj A Pos σ", before: pre.object_a_pos_rss_std_km, after: post.object_a_pos_rss_std_km },
        { label: "Obj B Pos σ", before: pre.object_b_pos_rss_std_km, after: post.object_b_pos_rss_std_km },
      ];
      const obsLog = this.state?.observation_log || [];
      const lineSeries = obsLog.map((o) => ({
        label: `Slot #${o.slot} (+${o.offset_seconds}s)`,
        y: o.post_pos_rss_std_km,
      }));
      const noObsNote = obsLog.length === 0
        ? `<p class="rt-impact-note">No simulated observation has been applied yet, so before and after estimates remain unchanged. Click <b>Execute Next Observation</b> on Overview to apply a simulated sensor update.</p>`
        : "";
      estCharts.innerHTML = `${noObsNote}
        <div class="rt-two-col">
        <div>${wrapChartContainer({
          title: "Before vs After Observation Uncertainty",
          subtitle: "Predicted 1-sigma spread before and after simulated sensor updates",
          units: "km",
          legendItems: [{ label: "Before", color: "#f59e0b" }, { label: "After", color: "#2dd4bf" }],
          bodyHtml: renderGroupedBarChartSvg(pairs, { unit: "km" }),
        })}</div>
        <div>${wrapChartContainer({
          title: "Posterior Position Uncertainty Evolution",
          subtitle: "Sequential EKF post-update RSS std across simulated observations",
          units: "km",
          bodyHtml: renderLineChartSvg(lineSeries, { xLabel: "Simulated Observation Step", yLabel: "km" }),
        })}</div></div>`;
    }

    const optVizEl = document.querySelector("#rt-impact-opt-viz");
    if (optVizEl) {
      const pts = model.filteredOpportunities
        .filter((o) => o.resource_cost != null && o.eig_logdet_nats != null)
        .map((o) => ({
          x: Number(o.resource_cost),
          y: Number(o.eig_logdet_nats),
          label: o.track_id,
          sensor: o.sensor_type,
          status: o.status,
          feasible: o.feasible,
          selected: o.status === "SCHEDULED" || o.status === "COMPLETED",
        }));
      optVizEl.innerHTML = wrapChartContainer({
        title: "Expected Information Gain vs Resource Cost",
        subtitle: "Optimization trade-off across candidate windows (green = selected into schedule)",
        units: "cost vs nats",
        legendItems: [
          { label: "Scheduled", color: "#2dd4bf" },
          { label: "Feasible", color: "#38bdf8" },
          { label: "Rejected/Masked", color: "#f59e0b" },
        ],
        bodyHtml: renderScatterPlotSvg(pts),
      });
    }

    const sensorEigEl = document.querySelector("#rt-impact-sensor-eig-viz");
    if (sensorEigEl) {
      const eigByType = { optical: 0, radar: 0, lidar: 0 };
      for (const sItem of model.schedule) {
        const st = String(sItem.sensor_type || "").toLowerCase();
        if (st in eigByType) eigByType[st] += Number(sItem.eig_logdet_nats || 0);
      }
      const contribBars = Object.entries(eigByType).map(([k, v]) => ({
        label: k.toUpperCase(),
        value: v,
        color: SENSOR_COLORS[k] || SENSOR_COLORS.other,
      }));
      sensorEigEl.innerHTML = wrapChartContainer({
        title: "Sensor Information Contribution",
        subtitle: "Cumulative scheduled Log-Det EIG delivered per sensor modality",
        units: "nats",
        bodyHtml: renderHorizontalBarChartSvg(contribBars.some((b) => b.value > 0) ? contribBars : [], {
          unit: "nats",
          emptyText: "Click Generate Schedule above to inspect EIG contribution per sensor.",
        }),
      });
    }

    const polChartEl = document.querySelector("#rt-impact-policy-chart");
    if (polChartEl) {
      const cmpRows = this.comparison ? normalizeComparisonRows(this.comparison) : [];
      const cmpBars = cmpRows.map((r) => ({
        label: r.policy.replace("_", " "),
        value: r.sigmaMissKm,
        color: r.policy === this.state?.active_policy ? "#2dd4bf" : "#38bdf8",
      }));
      const nT = Number(
        this.comparison?.n_trials ||
        this.comparison?.scenario_config?.n_trials ||
        Object.values(this.comparison?.policies || {})[0]?.n_trials ||
        0
      );
      const cmpSubtitle = nT > 1
        ? `Mean across ${nT} paired Monte Carlo trials — lower TCA miss-axis spread indicates tighter screening knowledge`
        : "Lower predicted TCA miss-axis spread indicates tighter orbital screening knowledge (click Run 8-Trial Benchmark for 8 paired trials)";
      polChartEl.innerHTML = wrapChartContainer({
        title: "EIG & Policy Uncertainty Comparison (TCA σ_miss)",
        subtitle: cmpSubtitle,
        units: "km",
        bodyHtml: renderHorizontalBarChartSvg(cmpBars, { unit: "km", emptyText: "Click Run 8-Trial Benchmark above to compare all 4 scheduling rules." }),
      });
    }
  }
}
