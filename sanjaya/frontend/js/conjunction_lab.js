/**
 * SANJAYA — Conjunction Decision Lab (Frontend Presentation & API Adapter Layer).
 *
 * Strictly separates:
 * - PUBLIC / PREDICTED conjunction screening data (`GET /api/conjunctions`, `/api/state`)
 * - Backend experiment telemetry (unavailable until closed-loop experiment API is delivered)
 * - Isolated `SAMPLE_LAYOUT_PREVIEW` data (rendered ONLY on explicit user toggle for UI preview)
 */

import {
  renderBeforeAfterMissChartSvg,
  renderEncounterGeometrySvg,
  renderStrategyErrorChartSvg,
} from "./conjunction_lab_charts.js";

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function finiteNum(value) {
  if (value === null || value === undefined || value === "" || typeof value === "boolean") return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

function fmt(value, digits = 3) {
  const n = finiteNum(value);
  return n !== null ? n.toFixed(digits) : "Not available";
}

function fmtPct(value, digits = 1) {
  const n = finiteNum(value);
  return n !== null ? `${n.toFixed(digits)}%` : "Not available";
}

function formatUtc(value) {
  if (!value) return "Not available";
  const text = String(value).replace("T", " ").replace(/\.\d+/, "");
  return text.endsWith("Z") ? text.slice(0, 19) + " UTC" : `${text.slice(0, 19)} UTC`;
}

export const CDL_AUDIENCE_MODES = ["beginner", "researcher"];
export const CDL_PAIR_LIMIT = 100;

export const CDL_STRATEGIES = Object.freeze([
  { key: "no_observation", code: "A · NONE / CATALOGUE_ONLY", label: "No Observation", aliases: ["none", "catalogue_only", "no_observation", "a"] },
  { key: "random_observation", code: "B · RANDOM", label: "Random Observation", aliases: ["random", "random_observation", "b"] },
  { key: "round_robin", code: "C · ROUND_ROBIN", label: "Round Robin", aliases: ["round_robin", "heuristic_observation", "c"] },
  { key: "uncertainty_only", code: "C2 · UNCERTAINTY_ONLY", label: "Uncertainty Only", aliases: ["uncertainty_only", "c2"] },
  { key: "intelligent_eig", code: "D · DECISION_IMPACT (EIG)", label: "Intelligent EIG Retasking", aliases: ["decision_impact", "intelligent_eig", "d"] },
]);

export const CDL_EXTRA_STRATEGIES = Object.freeze([
  { key: "decision_impact_plane", code: "D' · DECISION_IMPACT_PLANE", label: "Encounter-Plane EIG (Diagnostic)", aliases: ["decision_impact_plane"] },
]);

/**
 * Isolated layout preview sample ONLY. Strictly decoupled from real API calls and clearly badged
 * in the UI whenever preview mode is toggled on. Numbers below are layout placeholders, NOT results.
 */
export const SAMPLE_LAYOUT_PREVIEW = Object.freeze({
  dataOrigin: "SAMPLE_LAYOUT_PREVIEW",
  experimentAvailable: true,
  isSamplePreview: true,
  evaluationContext: true,
  conditionLabel: "Sample Layout Preview (Budget 2 · Range-Only LiDAR)",
  alertThresholdKm: 5.0,
  beforeAfter: {
    beforeMissKm: 6.18,
    beforeSigmaKm: 1.95,
    beforeTcaShiftS: 0.42,
    afterMissKm: 4.54,
    afterSigmaKm: 0.48,
    afterTcaShiftS: 0.06,
    missErrorBeforeKm: 1.88,
    missErrorAfterKm: 0.24,
    uncertaintyReductionPct: 75.4,
    observationsUsed: 2,
    observationBudget: 2,
  },
  decisionImpact: {
    decisionErrorBeforePct: 24.0,
    decisionErrorAfterPct: 8.5,
    falseAlertRatePct: 4.5,
    missedConjunctionRatePct: 4.0,
    decisionsChangedCorrectly: 19,
    decisionsChangedWrongly: 2,
    baselineDecision: "LOW (No Alert)",
    updatedDecision: "MEDIUM (Alert < 5 km)",
  },
  strategies: [
    { key: "no_observation", code: "Strategy A", label: "No Observation", decisionErrorPct: 24.0, missErrorKm: 1.88, falseAlertPct: 11.0, missedAlertPct: 13.0, obsUsed: 0, uncertaintyReductionPct: 0.0 },
    { key: "random_observation", code: "Strategy B", label: "Random Observation", decisionErrorPct: 15.5, missErrorKm: 0.89, falseAlertPct: 7.5, missedAlertPct: 8.0, obsUsed: 2, uncertaintyReductionPct: 48.0 },
    { key: "heuristic_observation", code: "Strategy C", label: "Heuristic Observation", decisionErrorPct: 12.0, missErrorKm: 0.56, falseAlertPct: 6.0, missedAlertPct: 6.0, obsUsed: 2, uncertaintyReductionPct: 61.5 },
    { key: "intelligent_eig", code: "Strategy D", label: "Intelligent EIG Retasking", decisionErrorPct: 8.5, missErrorKm: 0.24, falseAlertPct: 4.5, missedAlertPct: 4.0, obsUsed: 2, uncertaintyReductionPct: 75.4 },
  ],
  researcher: {
    measurementProvenance: "SIMULATED",
    sensorUsed: "Simulated Almaty LiDAR (Layout Sample)",
    estimationMethod: "EKF (Cowell+J2 propagation)",
    seed: "sample-preview-42",
    trueMissKm: 4.30,
    trueSource: "SYNTHETIC_TRUTH (EVALUATION ONLY)",
  },
});

/**
 * Normalize a real backend closed-loop experiment payload (or null when unavailable) into
 * the canonical Conjunction Decision Lab view model without ever inventing missing metrics.
 * Supports both adapter payloads and Claude's `docs/evidence/closed_loop/summary.json` schema.
 */
function mapClosedLoopSummaryStrategy(def, rawEntry, thresholdKm = 5.0) {
  if (!rawEntry || typeof rawEntry !== "object") return null;
  const bandKey = Math.abs(Number(thresholdKm) - 1.0) < 0.1 ? "at_1_km" : "at_5_km";
  const band = rawEntry[bandKey] || rawEntry.at_5_km || null;
  const rateToPct = (r) => {
    const n = finiteNum(r);
    return n !== null ? n * 100.0 : null;
  };
  const errPct = band ? rateToPct(band.error_rate) : finiteNum(rawEntry.decisionErrorPct ?? rawEntry.decision_error_rate_pct);
  const missErr = finiteNum(rawEntry.miss_error_km?.median ?? rawEntry.miss_error_km?.mean ?? rawEntry.missErrorKm ?? rawEntry.miss_distance_error_km);
  const falsePct = band ? rateToPct(band.false_alert_rate) : finiteNum(rawEntry.falseAlertPct ?? rawEntry.false_alert_rate_pct);
  const missedPct = band ? rateToPct(band.missed_rate) : finiteNum(rawEntry.missedAlertPct ?? rawEntry.missed_conjunction_rate_pct);
  const obsUsed = finiteNum(rawEntry.observations?.mean ?? rawEntry.obsUsed ?? rawEntry.observations_used);
  const sigmaMed = finiteNum(rawEntry.miss_sigma_km?.median ?? rawEntry.miss_sigma_km?.mean ?? rawEntry.missSigmaKm);
  const tcaMed = finiteNum(rawEntry.tca_error_s?.median ?? rawEntry.tca_error_s?.mean ?? rawEntry.tcaErrorS);
  const eigMean = finiteNum(rawEntry.information_gain_nats?.mean ?? rawEntry.information_gain_nats?.median ?? rawEntry.eigNats);

  return {
    key: def.key,
    code: rawEntry.code || def.code,
    label: rawEntry.label || def.label,
    decisionErrorPct: errPct,
    missErrorKm: missErr,
    falseAlertPct: falsePct,
    missedAlertPct: missedPct,
    obsUsed,
    uncertaintyReductionPct: finiteNum(rawEntry.uncertaintyReductionPct ?? rawEntry.uncertainty_reduction_pct),
    missSigmaKm: sigmaMed,
    tcaErrorS: tcaMed,
    eigNats: eigMean,
    changedRight: band?.changed_right ?? rawEntry.changedRight ?? null,
    changedWrong: band?.changed_wrong ?? rawEntry.changedWrong ?? null,
  };
}

export function normalizeClosedLoopPayload(rawPayload = null, { conditionKey = "base", thresholdKm = 5.0 } = {}) {
  if (!rawPayload || typeof rawPayload !== "object") {
    return {
      experimentAvailable: false,
      isSamplePreview: false,
      dataOrigin: "UNAVAILABLE",
      evaluationContext: false,
      availableConditions: [],
      selectedCondition: null,
      conditionLabel: "No closed-loop experiment loaded",
      alertThresholdKm: finiteNum(thresholdKm) ?? 5.0,
      beforeAfter: null,
      decisionImpact: null,
      strategies: [],
      researcher: null,
    };
  }

  const isSample = Boolean(rawPayload.isSamplePreview || rawPayload.dataOrigin === "SAMPLE_LAYOUT_PREVIEW");
  const isSummarySchema = Boolean(
    !Array.isArray(rawPayload.strategies) &&
      (rawPayload[conditionKey]?.strategies || rawPayload.pooled?.strategies || rawPayload.base?.strategies)
  );
  const availableConditions = isSummarySchema
    ? Object.keys(rawPayload).filter((k) => k !== "meta" && rawPayload[k]?.strategies)
    : [];
  const chosenCond = isSummarySchema
    ? (rawPayload[conditionKey]?.strategies ? conditionKey : availableConditions[0])
    : null;
  const activeBlock = isSummarySchema && chosenCond ? rawPayload[chosenCond] : rawPayload;

  const explicitEval =
    activeBlock.evaluationContext ??
    activeBlock.evaluation_context ??
    rawPayload.evaluationContext ??
    rawPayload.evaluation_context;
  const evalCtx = Boolean(explicitEval !== undefined ? explicitEval : (isSummarySchema || isSample));
  const thKm = finiteNum(activeBlock.alertThresholdKm ?? activeBlock.alert_threshold_km ?? thresholdKm) ?? 5.0;

  const rawStrats = Array.isArray(activeBlock.strategies)
    ? activeBlock.strategies
    : activeBlock.strategies && typeof activeBlock.strategies === "object"
      ? Object.entries(activeBlock.strategies).map(([k, v]) => ({ key: k, ...(v || {}) }))
      : [];

  const matchStrategy = (def) => {
    const found = rawStrats.find((s) => {
      const k = String(s.key || s.strategy || s.id || "").toLowerCase();
      return k === def.key || (def.aliases || []).includes(k);
    });
    return mapClosedLoopSummaryStrategy(def, found || {}, thKm);
  };

  const strategies = CDL_STRATEGIES.map(matchStrategy);
  for (const extraDef of CDL_EXTRA_STRATEGIES) {
    const hasExtra = rawStrats.some((s) => {
      const k = String(s.key || s.strategy || s.id || "").toLowerCase();
      return k === extraDef.key || (extraDef.aliases || []).includes(k);
    });
    if (hasExtra) strategies.push(matchStrategy(extraDef));
  }

  // Compute strategy uncertainty reductions when both Strategy A (NONE) & strategy missSigmaKm exist
  const noneStrat = strategies.find((s) => s.key === "no_observation");
  if (noneStrat?.missSigmaKm > 0) {
    for (const s of strategies) {
      if (s.uncertaintyReductionPct === null && s.missSigmaKm !== null) {
        s.uncertaintyReductionPct = ((noneStrat.missSigmaKm - s.missSigmaKm) / noneStrat.missSigmaKm) * 100.0;
      }
    }
  }

  let ba = activeBlock.beforeAfter || activeBlock.before_after || null;
  let di = activeBlock.decisionImpact || activeBlock.decision_impact || null;
  const eigStrat = strategies.find((s) => s.key === "intelligent_eig");

  if (!ba && isSummarySchema && noneStrat && eigStrat) {
    ba = {
      beforeMissKm: null,
      beforeSigmaKm: noneStrat.missSigmaKm,
      beforeTcaShiftS: noneStrat.tcaErrorS,
      afterMissKm: null,
      afterSigmaKm: eigStrat.missSigmaKm,
      afterTcaShiftS: eigStrat.tcaErrorS,
      missErrorBeforeKm: noneStrat.missErrorKm,
      missErrorAfterKm: eigStrat.missErrorKm,
      uncertaintyReductionPct: eigStrat.uncertaintyReductionPct,
      observationsUsed: eigStrat.obsUsed,
      observationBudget: rawPayload.meta?.conditions?.[chosenCond]?.budget ?? null,
    };
  }
  if (!di && isSummarySchema && noneStrat && eigStrat) {
    di = {
      decisionErrorBeforePct: noneStrat.decisionErrorPct,
      decisionErrorAfterPct: eigStrat.decisionErrorPct,
      falseAlertRatePct: eigStrat.falseAlertPct,
      missedConjunctionRatePct: eigStrat.missedAlertPct,
      decisionsChangedCorrectly: eigStrat.changedRight,
      decisionsChangedWrongly: eigStrat.changedWrong,
      baselineDecision: null,
      updatedDecision: null,
    };
  }

  const res = activeBlock.researcher || rawPayload.researcher || rawPayload.metadata || (isSummarySchema ? {
    measurementProvenance: rawPayload.meta?.conditions?.[chosenCond]?.mode === "range_and_mount_angles" ? "SIMULATED range + mount angles" : "SIMULATED range-only LiDAR",
    sensorUsed: "Simulated ground LiDAR",
    estimationMethod: "EKF (Cowell+J2 propagation)",
    seed: Array.isArray(rawPayload.meta?.seeds) ? `${rawPayload.meta.seeds[0]}..${rawPayload.meta.seeds[1]} (${rawPayload.meta.trials ?? "?"} trials)` : "Not available",
    trueMissKm: null,
    trueSource: "SYNTHETIC_TRUTH (AGGREGATE SUMMARY)",
  } : null);

  return {
    experimentAvailable: Boolean(strategies.some((s) => s.decisionErrorPct !== null || s.missErrorKm !== null) || ba || di),
    isSamplePreview: isSample,
    dataOrigin: rawPayload.dataOrigin || (isSample ? "SAMPLE_LAYOUT_PREVIEW" : "EVALUATION"),
    evaluationContext: evalCtx,
    availableConditions,
    selectedCondition: chosenCond,
    conditionLabel: activeBlock.conditionLabel || activeBlock.condition_label || (chosenCond ? `Condition: ${chosenCond}` : "Closed-Loop Experiment"),
    alertThresholdKm: thKm,
    beforeAfter: ba
      ? {
          beforeMissKm: finiteNum(ba.beforeMissKm ?? ba.before_miss_km),
          beforeSigmaKm: finiteNum(ba.beforeSigmaKm ?? ba.before_sigma_km),
          beforeTcaShiftS: finiteNum(ba.beforeTcaShiftS ?? ba.before_tca_shift_s),
          afterMissKm: finiteNum(ba.afterMissKm ?? ba.after_miss_km),
          afterSigmaKm: finiteNum(ba.afterSigmaKm ?? ba.after_sigma_km),
          afterTcaShiftS: finiteNum(ba.afterTcaShiftS ?? ba.after_tca_shift_s),
          missErrorBeforeKm: finiteNum(ba.missErrorBeforeKm ?? ba.miss_error_before_km),
          missErrorAfterKm: finiteNum(ba.missErrorAfterKm ?? ba.miss_error_after_km),
          uncertaintyReductionPct: finiteNum(ba.uncertaintyReductionPct ?? ba.uncertainty_reduction_pct),
          observationsUsed: finiteNum(ba.observationsUsed ?? ba.observations_used),
          observationBudget: finiteNum(ba.observationBudget ?? ba.observation_budget),
        }
      : null,
    decisionImpact: di
      ? {
          decisionErrorBeforePct: finiteNum(di.decisionErrorBeforePct ?? di.decision_error_before_pct),
          decisionErrorAfterPct: finiteNum(di.decisionErrorAfterPct ?? di.decision_error_after_pct),
          falseAlertRatePct: finiteNum(di.falseAlertRatePct ?? di.false_alert_rate_pct),
          missedConjunctionRatePct: finiteNum(di.missedConjunctionRatePct ?? di.missed_conjunction_rate_pct),
          decisionsChangedCorrectly: di.decisionsChangedCorrectly ?? di.decisions_changed_correctly ?? null,
          decisionsChangedWrongly: di.decisionsChangedWrongly ?? di.decisions_changed_wrongly ?? null,
          baselineDecision: di.baselineDecision ?? di.baseline_decision ?? null,
          updatedDecision: di.updatedDecision ?? di.updated_decision ?? null,
        }
      : null,
    strategies,
    researcher: res
      ? {
          measurementProvenance: res.measurementProvenance ?? res.measurement_provenance ?? "SIMULATED",
          sensorUsed: res.sensorUsed ?? res.sensor_used ?? "Not available",
          estimationMethod: res.estimationMethod ?? res.estimation_method ?? "Not available",
          seed: res.seed ?? "Not available",
          trueMissKm: evalCtx ? finiteNum(res.trueMissKm ?? res.true_miss_km) : null,
          trueSource: evalCtx ? (res.trueSource ?? res.true_source ?? "SYNTHETIC_TRUTH (EVALUATION ONLY)") : null,
        }
      : null,
  };
}

export function buildPairContextFromEvent(event = null) {
  if (!event) return null;
  const objA = event.object_a || {};
  const objB = event.object_b || {};
  return {
    eventId: event.event_id || `${objA.norad_cat_id || "A"}-${objB.norad_cat_id || "B"}`,
    nameA: objA.object_name || "Object A",
    noradA: objA.norad_cat_id ?? "Not available",
    cosparA: objA.object_id || "Not available",
    epochA: objA.epoch || null,
    freshnessA: objA.data_freshness || "UNKNOWN",
    nameB: objB.object_name || "Object B",
    noradB: objB.norad_cat_id ?? "Not available",
    cosparB: objB.object_id || "Not available",
    epochB: objB.epoch || null,
    freshnessB: objB.data_freshness || "UNKNOWN",
    tcaUtc: event.tca_utc || null,
    missDistanceKm: event.miss_distance_km ?? null,
    relativeVelocityKmS: event.relative_velocity_km_s ?? null,
    riskBand: event.risk_band || "PROTOTYPE_SCREENING",
    screeningMethod: event.screening_method || "SGP4 nominal closest approach",
    retaskingSupported: Boolean(event.retasking_supported),
  };
}

export function renderConjunctionOverviewHtml(pair = null, experiment = null, opts = {}) {
  if (!pair) {
    return `<div class="rt-empty-msg">No conjunction event selected. Choose a screened crossing pair above or open one from Conjunction Watch.</div>`;
  }
  const exp = normalizeClosedLoopPayload(experiment, opts);
  const provChips = [
    `<span class="cdl-prov-chip public">PUBLIC · Catalogue OMM</span>`,
    `<span class="cdl-prov-chip predicted">PREDICTED · SGP4 Trajectory</span>`,
    exp.experimentAvailable
      ? `<span class="cdl-prov-chip simulated">${escapeHtml(exp.isSamplePreview ? "SAMPLE LAYOUT PREVIEW" : "SIMULATED · Sensor & Filter")}</span>`
      : `<span class="cdl-prov-chip muted">EXPERIMENT · Not loaded</span>`,
  ].join("");

  return `
    <div class="cdl-overview-wrap">
      <div class="cdl-pair-banner">
        <div>
          <span class="eyebrow">A · CONJUNCTION OVERVIEW</span>
          <h3>${escapeHtml(pair.nameA)} <span class="cdl-vs">↔</span> ${escapeHtml(pair.nameB)}</h3>
          <div class="cdl-pair-ids">
            <span>Object A: NORAD <strong>${escapeHtml(pair.noradA)}</strong> · COSPAR ${escapeHtml(pair.cosparA)}</span>
            <span>Object B: NORAD <strong>${escapeHtml(pair.noradB)}</strong> · COSPAR ${escapeHtml(pair.cosparB)}</span>
          </div>
        </div>
        <div class="cdl-prov-row">${provChips}</div>
      </div>

      <div class="cdl-kpi-strip">
        <article class="rt-kpi-card tone-cyan">
          <span class="rt-kpi-label">Predicted TCA (UTC)</span>
          <strong class="rt-kpi-value cdl-kpi-sm">${escapeHtml(formatUtc(pair.tcaUtc))}</strong>
          <small class="rt-kpi-caption">Nominal closest-approach instant</small>
        </article>
        <article class="rt-kpi-card tone-warn">
          <span class="rt-kpi-label">Predicted Miss Distance</span>
          <strong class="rt-kpi-value">${pair.missDistanceKm != null ? `${escapeHtml(fmt(pair.missDistanceKm, 3))} km` : "Not available"}</strong>
          <small class="rt-kpi-caption">Rel. velocity ${pair.relativeVelocityKmS != null ? `${escapeHtml(fmt(pair.relativeVelocityKmS, 2))} km/s` : "N/A"}</small>
        </article>
        <article class="rt-kpi-card tone-normal">
          <span class="rt-kpi-label">Current Assessment</span>
          <strong class="rt-kpi-value cdl-kpi-sm" title="${escapeHtml(pair.riskBand)}">${escapeHtml(
            /HIGH/i.test(pair.riskBand) ? "High"
            : /MEDIUM/i.test(pair.riskBand) ? "Medium"
            : /LOW/i.test(pair.riskBand) ? "Low"
            : /MONITOR/i.test(pair.riskBand) ? "Monitor"
            : pair.riskBand
          )}</strong>
          <small class="rt-kpi-caption">Pc unavailable (OMM has no covariance)</small>
        </article>
      </div>
    </div>`;
}

export function renderEncounterSectionHtml(pair = null, experiment = null, { showTruth = false, loading = false, conditionKey = "base", thresholdKm = 5.0 } = {}) {
  const exp = normalizeClosedLoopPayload(experiment, { conditionKey, thresholdKm });
  const enc = pair
    ? {
        predictedMissKm: pair.missDistanceKm,
        satALabel: `${pair.nameA} (${pair.noradA})`,
        satBLabel: `${pair.nameB} (${pair.noradB})`,
        beforeMissKm: exp.beforeAfter?.beforeMissKm ?? null,
        beforeSigmaKm: exp.beforeAfter?.beforeSigmaKm ?? null,
        afterMissKm: exp.beforeAfter?.afterMissKm ?? null,
        afterSigmaKm: exp.beforeAfter?.afterSigmaKm ?? null,
        evaluationContext: exp.evaluationContext,
        trueMissKm: exp.researcher?.trueMissKm ?? null,
        nominalProvenance: "PREDICTED",
        estimateProvenance: exp.isSamplePreview ? "SAMPLE_PREVIEW" : "SIMULATED",
      }
    : null;

  const truthNotice = showTruth && exp.evaluationContext && exp.researcher?.trueMissKm != null
    ? `<p class="cdl-eval-warning">EVALUATION CONTEXT ONLY: Purple diamond displays synthetic reference truth — never present synthetic truth as PUBLIC orbital catalogue data.</p>`
    : `<p class="rt-muted">2D schematic encounter view centered on Object A at TCA from scalar predicted miss distance (does not represent full 3D geometry; 2D B-plane covariance shown only when supplied).</p>`;

  return `
    <div class="cdl-section-card">
      <div class="cdl-sec-head">
        <div>
          <span class="eyebrow">B · ORBITAL ENCOUNTER VISUALIZATION</span>
          <h4>Relative Trajectory, Screening Thresholds &amp; Observation State Shift</h4>
        </div>
      </div>
      ${truthNotice}
      ${renderEncounterGeometrySvg(enc, { showTruth, loading })}
    </div>`;
}

export function renderStrategyComparisonHtml(experiment = null, { metric = "decisionErrorPct", loading = false, error = null, conditionKey = "base", thresholdKm = 5.0 } = {}) {
  const exp = normalizeClosedLoopPayload(experiment, { conditionKey, thresholdKm });
  const rows = (exp.strategies.length ? exp.strategies : CDL_STRATEGIES).map((s) => `
    <tr>
      <td><strong>${escapeHtml(s.label)}</strong><br><small class="rt-muted">${escapeHtml(s.code)}</small></td>
      <td>${fmtPct(s.decisionErrorPct, 1)}</td>
      <td>${s.missErrorKm != null ? `${escapeHtml(fmt(s.missErrorKm, 3))} km` : "Not available"}</td>
      <td>${fmtPct(s.falseAlertPct, 1)}</td>
      <td>${fmtPct(s.missedAlertPct, 1)}</td>
      <td>${s.uncertaintyReductionPct != null ? fmtPct(s.uncertaintyReductionPct, 1) : "Not available"}</td>
      <td>${s.obsUsed != null ? escapeHtml(fmt(s.obsUsed, 2)) : "Not available"}</td>
    </tr>`).join("");

  return `
    <div class="cdl-section-card">
      <div class="cdl-sec-head">
        <div>
          <span class="eyebrow">C · STRATEGY COMPARISON</span>
          <h4>No Observation vs Random vs Round Robin vs Uncertainty Only vs Intelligent EIG</h4>
        </div>
        <div class="cdl-inline-toggle" role="group" aria-label="Chart comparison metric">
          <button type="button" class="rt-mode-btn${metric === "decisionErrorPct" ? " active" : ""}" data-cdl-strat-metric="decisionErrorPct">Decision Error (%)</button>
          <button type="button" class="rt-mode-btn${metric === "missErrorKm" ? " active" : ""}" data-cdl-strat-metric="missErrorKm">Miss Error (km)</button>
        </div>
      </div>
      ${error ? `<div class="cdl-error-banner" role="alert">Closed-loop experiment load failed: ${escapeHtml(error)}</div>` : ""}
      ${exp.isSamplePreview ? `<div class="cdl-sample-banner">ISOLATED SAMPLE LAYOUT PREVIEW — Synthetic placeholder metrics for UI inspection only. Not verified experiment output.</div>` : ""}
      ${!exp.experimentAvailable && !loading && !error ? `<div class="cdl-awaiting-banner">Awaiting closed-loop experiment backend results — strategy metrics are shown only when real experiment outputs are returned.</div>` : ""}
      ${renderStrategyErrorChartSvg(exp.strategies, { metric, loading })}
      <div class="rt-log-wrap">
        <table class="rt-table">
          <thead>
            <tr>
              <th>Strategy</th>
              <th>Decision Error (${fmt(exp.alertThresholdKm, 0)} km)</th>
              <th>Miss Error</th>
              <th>False Alerts</th>
              <th>Missed Conj.</th>
              <th>σ Reduction</th>
              <th>Obs Used</th>
            </tr>
          </thead>
          <tbody>${rows}</tbody>
        </table>
      </div>
    </div>`;
}

export function renderDecisionImprovementHtml(experiment = null, { loading = false, conditionKey = "base", thresholdKm = 5.0 } = {}) {
  const exp = normalizeClosedLoopPayload(experiment, { conditionKey, thresholdKm });
  const ba = exp.beforeAfter || {};
  const di = exp.decisionImpact || {};

  return `
    <div class="cdl-section-card">
      <div class="cdl-sec-head">
        <div>
          <span class="eyebrow">D · DECISION IMPROVEMENT VS ESTIMATION IMPROVEMENT</span>
          <h4>Before/After Uncertainty, Alert Boundary Crossing &amp; Triage Accuracy</h4>
        </div>
      </div>
      <p class="cdl-distinction-note">
        <b>Key scientific distinction:</b> Reducing orbit state error (estimation improvement) does not automatically mean screening decisions improve near thresholds — decision improvement measures fewer false alerts and missed conjunctions at the alert boundary.
      </p>
      ${renderBeforeAfterMissChartSvg({
        beforeMissKm: ba.beforeMissKm ?? null,
        beforeSigmaKm: ba.beforeSigmaKm ?? null,
        afterMissKm: ba.afterMissKm ?? null,
        afterSigmaKm: ba.afterSigmaKm ?? null,
        trueMissKm: exp.researcher?.trueMissKm ?? null,
        evaluationContext: exp.evaluationContext,
        thresholdKm: exp.alertThresholdKm,
        loading,
      })}
      <div class="cdl-split-cards">
        <article class="cdl-subpanel">
          <h5>Estimation Improvement (Orbit State)</h5>
          <dl class="cdl-kv-list">
            <div><dt>Initial Miss Estimate</dt><dd>${ba.beforeMissKm != null ? `${escapeHtml(fmt(ba.beforeMissKm, 3))}${ba.beforeSigmaKm != null ? ` ± ${escapeHtml(fmt(ba.beforeSigmaKm, 2))}` : ""} km` : (ba.missErrorBeforeKm != null ? `Error ${escapeHtml(fmt(ba.missErrorBeforeKm, 2))} km` : "Not available")}</dd></div>
            <div><dt>Updated Miss Estimate</dt><dd>${ba.afterMissKm != null ? `${escapeHtml(fmt(ba.afterMissKm, 3))}${ba.afterSigmaKm != null ? ` ± ${escapeHtml(fmt(ba.afterSigmaKm, 2))}` : ""} km` : (ba.missErrorAfterKm != null ? `Error ${escapeHtml(fmt(ba.missErrorAfterKm, 2))} km` : "Not available")}</dd></div>
            <div><dt>TCA Estimation Change</dt><dd>${ba.beforeTcaShiftS != null && ba.afterTcaShiftS != null ? `${escapeHtml(fmt(ba.beforeTcaShiftS, 3))}s → ${escapeHtml(fmt(ba.afterTcaShiftS, 3))}s` : "Not available"}</dd></div>
            <div><dt>Uncertainty Reduction</dt><dd>${fmtPct(ba.uncertaintyReductionPct, 1)}</dd></div>
            <div><dt>Observation Resource Usage</dt><dd>${ba.observationsUsed != null ? `${escapeHtml(fmt(ba.observationsUsed, 2))}${ba.observationBudget != null ? ` / ${escapeHtml(ba.observationBudget)}` : ""} obs` : "Not available"}</dd></div>
          </dl>
        </article>
        <article class="cdl-subpanel">
          <h5>Decision Improvement (Alert Triage)</h5>
          <dl class="cdl-kv-list">
            <div><dt>Decision Shift</dt><dd>${di.baselineDecision && di.updatedDecision ? `${escapeHtml(di.baselineDecision)} → ${escapeHtml(di.updatedDecision)}` : "Not available"}</dd></div>
            <div><dt>Decision Error (Before → After)</dt><dd>${di.decisionErrorBeforePct != null ? `${escapeHtml(fmtPct(di.decisionErrorBeforePct, 1))} → ${escapeHtml(fmtPct(di.decisionErrorAfterPct, 1))}` : "Not available"}</dd></div>
            <div><dt>False Alerts</dt><dd>${fmtPct(di.falseAlertRatePct, 1)}</dd></div>
            <div><dt>Missed Conjunctions</dt><dd>${fmtPct(di.missedConjunctionRatePct, 1)}</dd></div>
            <div><dt>Correct vs Wrong Flips</dt><dd>${di.decisionsChangedCorrectly != null ? `+${escapeHtml(di.decisionsChangedCorrectly)} fixed / -${escapeHtml(di.decisionsChangedWrongly ?? 0)} degraded` : "Not available"}</dd></div>
          </dl>
        </article>
      </div>
    </div>`;
}

export function renderResearcherDetailsHtml(pair = null, experiment = null, opts = {}) {
  const exp = normalizeClosedLoopPayload(experiment, opts);
  const res = exp.researcher || {};
  const truthSection = exp.evaluationContext && res.trueMissKm != null
    ? `
      <div class="cdl-eval-truth-box">
        <strong>EVALUATION GROUND TRUTH (SYNTHETIC ONLY — NEVER PUBLIC DATA)</strong>
        <div>True Miss Distance: <strong>${escapeHtml(fmt(res.trueMissKm, 3))} km</strong> · Source: <code>${escapeHtml(res.trueSource)}</code></div>
      </div>`
    : `<div class="rt-muted">Evaluation ground truth is hidden/unavailable outside an active evaluation experiment context.</div>`;

  return `
    <details class="cdl-researcher-drawer">
      <summary>E · Researcher Details &amp; Experiment Provenance (collapsed by default)</summary>
      <div class="cdl-researcher-body">
        <dl class="cdl-researcher-grid">
          <div><dt>Object A NORAD / Epoch</dt><dd>${pair ? `${escapeHtml(pair.noradA)} · ${escapeHtml(formatUtc(pair.epochA))}` : "Not available"}</dd></div>
          <div><dt>Object B NORAD / Epoch</dt><dd>${pair ? `${escapeHtml(pair.noradB)} · ${escapeHtml(formatUtc(pair.epochB))}` : "Not available"}</dd></div>
          <div><dt>Measurement Provenance</dt><dd>${escapeHtml(res.measurementProvenance || "Not available")}</dd></div>
          <div><dt>Sensor Used</dt><dd>${escapeHtml(res.sensorUsed || "Not available")}</dd></div>
          <div><dt>Estimation Method</dt><dd>${escapeHtml(res.estimationMethod || "Not available")}</dd></div>
          <div><dt>Experiment Seed / Condition</dt><dd>${escapeHtml(res.seed != null ? `${res.seed} (${exp.conditionLabel})` : "Not available")}</dd></div>
        </dl>
        ${truthSection}
      </div>
    </details>`;
}

export class ConjunctionLabController {
  constructor({ readJson = null, experimentEndpoint = null } = {}) {
    this.readJson = readJson;
    this.experimentEndpoint = experimentEndpoint;
    this.backendAvailable = false;
    this.events = [];
    this.selectedEventId = null;
    this.selectedCondition = "base";
    this.audienceMode = "beginner";
    this.strategyMetric = "decisionErrorPct";
    this.useSamplePreview = false;
    this.showTruthInViz = false;
    this.backendExperimentPayload = null;
    this.experimentLoading = false;
    this.experimentError = null;
    this._selectedEventOverride = null;
    this._bound = false;
  }

  setBackendAvailable(flag) {
    this.backendAvailable = Boolean(flag);
  }

  setConjunctionEvents(eventsData) {
    const rawList = Array.isArray(eventsData?.events) ? eventsData.events : Array.isArray(eventsData) ? eventsData : [];
    this.events = rawList;
    const hasSelected =
      this.selectedEventId &&
      this.events.some((e) => buildPairContextFromEvent(e)?.eventId === this.selectedEventId);
    if (!hasSelected) {
      const pair = this.events.length ? buildPairContextFromEvent(this.events[0]) : null;
      this.selectedEventId = pair?.eventId || null;
    }
    this._selectedEventOverride = null;
    this._populatePairSelect();
    this.render();
  }

  selectEvent(event) {
    const pair = buildPairContextFromEvent(event);
    if (!pair) return;
    this.selectedEventId = pair.eventId;
    const inLoadedEvents = this.events.some((e) => buildPairContextFromEvent(e)?.eventId === pair.eventId);
    this._selectedEventOverride = inLoadedEvents ? null : event;
    this._populatePairSelect();
    this.render();
  }

  _getSelectableEvents() {
    const base = this.events.slice(0, CDL_PAIR_LIMIT);
    if (this.selectedEventId) {
      const inBase = base.some((e) => buildPairContextFromEvent(e)?.eventId === this.selectedEventId);
      if (!inBase) {
        const selected =
          this.events.find((e) => buildPairContextFromEvent(e)?.eventId === this.selectedEventId) ||
          (this._selectedEventOverride &&
          buildPairContextFromEvent(this._selectedEventOverride)?.eventId === this.selectedEventId
            ? this._selectedEventOverride
            : null);
        if (selected) {
          return [...base, selected];
        }
      }
    }
    return base;
  }

  setExperimentPayload(payload) {
    this.backendExperimentPayload = payload || null;
    this.experimentError = null;
    this.experimentLoading = false;
    this.render();
  }

  async loadExperiment(endpoint = this.experimentEndpoint) {
    if (!endpoint || typeof this.readJson !== "function") return null;
    this.experimentLoading = true;
    this.experimentError = null;
    this.render();
    try {
      const payload = await this.readJson(endpoint);
      this.backendExperimentPayload = payload || null;
      return payload;
    } catch (err) {
      this.backendExperimentPayload = null;
      this.experimentError = err?.message || "Failed to load closed-loop experiment payload";
      return null;
    } finally {
      this.experimentLoading = false;
      this.render();
    }
  }

  bindEvents() {
    if (this._bound || typeof document === "undefined") return;
    this._bound = true;

    const pairSel = document.querySelector("#cdl-pair-select");
    pairSel?.addEventListener("change", () => {
      this.selectedEventId = pairSel.value || null;
      this.render();
    });

    const condSel = document.querySelector("#cdl-condition-select");
    condSel?.addEventListener("change", () => {
      this.selectedCondition = condSel.value || "base";
      this.render();
    });

    document.querySelector("#cdl-mode-sample-btn")?.addEventListener("click", () => {
      this.useSamplePreview = !this.useSamplePreview;
      if (!this.useSamplePreview) this.showTruthInViz = false;
      this.render();
    });

    document.querySelector("#cdl-truth-toggle")?.addEventListener("change", (evt) => {
      this.showTruthInViz = Boolean(evt.target.checked);
      this.render();
    });

    document.querySelector("#cdl-aud-beginner")?.addEventListener("click", () => {
      this.audienceMode = "beginner";
      this.render();
    });
    document.querySelector("#cdl-aud-researcher")?.addEventListener("click", () => {
      this.audienceMode = "researcher";
      this.render();
    });

    document.querySelector("#cdl-strategy-container")?.addEventListener("click", (evt) => {
      const btn = evt.target.closest("[data-cdl-strat-metric]");
      if (btn) {
        this.strategyMetric = btn.dataset.cdlStratMetric || "decisionErrorPct";
        this.render();
      }
    });

    const ws = document.querySelector("#decision-lab-workspace");
    if (ws) {
      const tipEl = document.querySelector("#cdl-svg-tooltip");
      ws.addEventListener("mouseover", (evt) => {
        const hit = evt.target?.closest?.("[data-tip]");
        if (!hit || !tipEl) return;
        tipEl.hidden = false;
        tipEl.textContent = hit.dataset.tip;
      });
      ws.addEventListener("mouseout", (evt) => {
        const hit = evt.target?.closest?.("[data-tip]");
        if (hit && tipEl) tipEl.hidden = true;
      });
    }
  }

  onViewActivated() {
    this.bindEvents();
    if (this.experimentEndpoint && !this.backendExperimentPayload && !this.experimentLoading) {
      this.loadExperiment(this.experimentEndpoint);
      return;
    }
    this.render();
  }

  _populatePairSelect() {
    if (typeof document === "undefined") return;
    const sel = document.querySelector("#cdl-pair-select");
    if (!sel) return;
    const selectable = this._getSelectableEvents();
    if (!selectable.length) {
      sel.innerHTML = `<option value="">No screened conjunction pairs loaded</option>`;
      sel.value = "";
      return;
    }
    sel.innerHTML = selectable.map((ev) => {
      const p = buildPairContextFromEvent(ev);
      const selected = p.eventId === this.selectedEventId ? " selected" : "";
      const missStr = p.missDistanceKm != null ? `${fmt(p.missDistanceKm, 2)} km` : "N/A";
      return `<option value="${escapeHtml(p.eventId)}"${selected}>${escapeHtml(p.nameA)} (${escapeHtml(p.noradA)}) ↔ ${escapeHtml(p.nameB)} (${escapeHtml(p.noradB)}) · ${escapeHtml(missStr)}</option>`;
    }).join("");
    if (this.selectedEventId && selectable.some((ev) => buildPairContextFromEvent(ev)?.eventId === this.selectedEventId)) {
      sel.value = this.selectedEventId;
    }
  }

  render() {
    if (typeof document === "undefined") return;
    const ws = document.querySelector("#decision-lab-workspace");
    if (ws) ws.setAttribute("data-cdl-audience", this.audienceMode);

    document.querySelector("#cdl-aud-beginner")?.classList.toggle("active", this.audienceMode === "beginner");
    document.querySelector("#cdl-aud-researcher")?.classList.toggle("active", this.audienceMode === "researcher");

    const sampleBtn = document.querySelector("#cdl-mode-sample-btn");
    if (sampleBtn) {
      sampleBtn.classList.toggle("active", this.useSamplePreview);
      sampleBtn.textContent = this.useSamplePreview ? "Exit Sample Preview (Live Only)" : "Preview Layout Sample";
    }

    const selectable = this._getSelectableEvents();
    const activeRawEvent =
      this.events.find((e) => buildPairContextFromEvent(e)?.eventId === this.selectedEventId) ||
      (this._selectedEventOverride &&
      buildPairContextFromEvent(this._selectedEventOverride)?.eventId === this.selectedEventId
        ? this._selectedEventOverride
        : null) ||
      selectable[0] ||
      null;
    const pair = buildPairContextFromEvent(activeRawEvent);
    if (pair && pair.eventId !== this.selectedEventId) {
      this.selectedEventId = pair.eventId;
    }
    const pairSel = document.querySelector("#cdl-pair-select");
    if (pairSel) {
      const targetVal = pair?.eventId || "";
      if (pairSel.value !== targetVal) {
        this._populatePairSelect();
        pairSel.value = targetVal;
      }
    }
    const activeExpRaw = this.useSamplePreview ? SAMPLE_LAYOUT_PREVIEW : this.backendExperimentPayload;
    const opts = { conditionKey: this.selectedCondition };
    const exp = normalizeClosedLoopPayload(activeExpRaw, opts);

    const condWrap = document.querySelector("#cdl-condition-wrap");
    const condSel = document.querySelector("#cdl-condition-select");
    if (condWrap && condSel) {
      const conds = exp.availableConditions || [];
      condWrap.hidden = conds.length <= 1;
      if (conds.length) {
        condSel.innerHTML = conds
          .map((c) => `<option value="${escapeHtml(c)}"${c === exp.selectedCondition ? " selected" : ""}>${escapeHtml(c)}</option>`)
          .join("");
      }
    }

    const truthWrap = document.querySelector("#cdl-truth-toggle-wrap");
    const truthChk = document.querySelector("#cdl-truth-toggle");
    if (truthWrap) truthWrap.hidden = !exp.evaluationContext;
    if (truthChk) truthChk.checked = Boolean(this.showTruthInViz && exp.evaluationContext);

    const overviewEl = document.querySelector("#cdl-overview-container");
    if (overviewEl) overviewEl.innerHTML = renderConjunctionOverviewHtml(pair, activeExpRaw, opts);

    const encounterEl = document.querySelector("#cdl-encounter-container");
    if (encounterEl) encounterEl.innerHTML = renderEncounterSectionHtml(pair, activeExpRaw, { showTruth: this.showTruthInViz, loading: this.experimentLoading && !this.useSamplePreview, ...opts });

    const stratEl = document.querySelector("#cdl-strategy-container");
    if (stratEl) stratEl.innerHTML = renderStrategyComparisonHtml(activeExpRaw, { metric: this.strategyMetric, loading: this.experimentLoading && !this.useSamplePreview, error: !this.useSamplePreview ? this.experimentError : null, ...opts });

    const impEl = document.querySelector("#cdl-improvement-container");
    if (impEl) impEl.innerHTML = renderDecisionImprovementHtml(activeExpRaw, { loading: this.experimentLoading && !this.useSamplePreview, ...opts });

    const resEl = document.querySelector("#cdl-researcher-container");
    if (resEl) resEl.innerHTML = renderResearcherDetailsHtml(pair, activeExpRaw, opts);
  }
}
