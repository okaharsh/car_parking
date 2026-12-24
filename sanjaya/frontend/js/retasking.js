import {
  RETASKING_PRESETS,
  RISK_CATEGORY_META,
  buildResetPayloadFromInputs,
  buildSelectionExplanation,
  canExecuteObservation,
  describeStationVisibility,
  extractCategoryProbabilities,
  formatUtcCompact,
  getBenchmarkControlState,
  normalizeComparisonRows,
  riskBandTone,
} from "./retasking_helpers.js";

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
  }

  async onViewActivated() {
    if (!this.backendAvailable) {
      this._renderErrorState();
      return;
    }
    if (!this.initialized) {
      await this.loadInitial();
    } else {
      await this.refreshState();
    }
    if (this.state?.scenario) {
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
      this.initialized = true;
      this._syncFormFromSession(state.session_config);
      this.render();
    });
  }

  async executeNextObservation() {
    if (!this.backendAvailable) return;
    await this._withLock("EXECUTING OBS", async () => {
      const obsRes = await fetchJsonStrict("/api/retasking/observe", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      const [state, conj] = await Promise.all([
        fetchJsonStrict("/api/retasking/state"),
        fetchJsonStrict("/api/retasking/conjunction"),
      ]);
      this.state = { ...state, conjunction: conj };
      if (!obsRes.executed) {
        this.lastError = obsRes.reason || "Observation not executed.";
      }
      this.render();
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
        this._scrollToComparisonPanel(true);
      }
    }
  }

  _scrollToComparisonPanel(highlight = true) {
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

    this._renderExportControls();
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
      `${fmt(base.sgp4_screening_miss_km, 3)} km <span class="risk ${escapeHtml(base.sgp4_risk_band)}">${escapeHtml(base.sgp4_risk_band)}</span>`;
    document.querySelector("#rt-cowell-miss").innerHTML =
      `${fmt(base.cowell_j2_nominal_miss_km, 3)} km <small class="rt-muted">(Δ ${fmt(base.sgp4_vs_cowell_offset_km, 3)})</small>`;
    document.querySelector("#rt-ekf-miss").innerHTML =
      `${fmt(cur.d_miss_est_km, 3)} km <span class="risk ${escapeHtml(cur.estimated_risk_band)}">${escapeHtml(cur.estimated_risk_band)}</span>`;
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
        summaryEl.innerHTML = `<div class="rt-empty-msg">No simulated two-way LiDAR observation executed yet. Click <b>Execute Next Observation</b> above.</div>`;
      } else {
        const last = log[log.length - 1];
        summaryEl.innerHTML = `
          <div><span>Latest Target</span><strong>NORAD ${escapeHtml(last.norad_id)} (${escapeHtml(last.target)})</strong></div>
          <div><span>Simulated Range z</span><strong>${fmt(last.z_meas?.[0], 4)} km</strong></div>
          <div><span>Predicted h(x⁻)</span><strong>${fmt(last.h_pred?.[0], 4)} km</strong></div>
          <div><span>Innovation ν / NIS</span><strong>${fmt(last.innovation?.[0], 4)} km · ${fmt(last.nis, 3)}</strong></div>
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
              <td>${fmt(item.z_meas?.[0], 4)}</td>
              <td>${fmt(item.innovation?.[0], 4)}</td>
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
            <span class="risk ${escapeHtml(snap.estimated_risk_band)} tone-${tone}">${escapeHtml(snap.estimated_risk_band || "—")}</span>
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
}
