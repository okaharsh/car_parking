/**
 * Reusable Accessible SVG Visualizations for SANJAYA Conjunction Decision Lab.
 * Strictly separates PUBLIC/PREDICTED catalogue geometry, SIMULATED observations/estimates,
 * and EVALUATION-only synthetic ground truth.
 * Never fabricates covariance ellipses when sigma is absent, and guards all NaN/Infinity inputs.
 */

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

function finiteNonNeg(value) {
  const n = finiteNum(value);
  return n !== null && n >= 0 ? n : null;
}

function fmt(value, digits = 3) {
  const n = finiteNum(value);
  return n !== null ? n.toFixed(digits) : "Not available";
}

function safeCircleRadiusPx(sigmaKm, scale, minPx, maxPx) {
  const raw = sigmaKm * scale;
  if (!Number.isFinite(raw)) return maxPx;
  return Math.min(maxPx, Math.max(minPx, raw));
}

function boundedAddKm(baseKm, extraKm = 0, padKm = 1) {
  const sum = baseKm + extraKm + padKm;
  return Number.isFinite(sum) ? sum : Number.MAX_VALUE;
}

export const LAB_COLORS = Object.freeze({
  satA: "#38bdf8",
  satB: "#2dd4bf",
  thresholdHigh: "#f87171",
  thresholdMed: "#fbbf24",
  beforeEst: "#f59e0b",
  afterEst: "#34d399",
  truthEval: "#c084fc",
  strategyA: "#64748b",
  strategyB: "#94a3b8",
  strategyC: "#38bdf8",
  strategyD: "#34d399",
});

/**
 * Render an encounter-plane SVG showing Satellite A/B trajectories, predicted TCA miss distance,
 * screening rings (1 km HIGH / 5 km MEDIUM), and optional before/after uncertainty + truth (EVALUATION only).
 * Uncertainty ellipses are omitted strictly unless finite positive sigma is supplied.
 */
export function renderEncounterGeometrySvg(encounter = null, { showTruth = false, loading = false } = {}) {
  if (loading) {
    return `<div class="rt-chart-skeleton" aria-busy="true">Loading encounter geometry…</div>`;
  }
  const predMiss = encounter ? finiteNonNeg(encounter.predictedMissKm ?? encounter.missDistanceKm) : null;
  if (!encounter || predMiss === null) {
    return `<div class="rt-chart-empty">Select a conjunction event with valid predicted miss distance to inspect encounter geometry.</div>`;
  }

  const beforeMiss = finiteNonNeg(encounter.beforeMissKm);
  const beforeSigma = finiteNonNeg(encounter.beforeSigmaKm);
  const afterMiss = finiteNonNeg(encounter.afterMissKm);
  const afterSigma = finiteNonNeg(encounter.afterSigmaKm);
  const rawTrueMiss = finiteNonNeg(encounter.trueMissKm);
  const canRenderTruth = Boolean(showTruth && encounter.evaluationContext && rawTrueMiss !== null);
  const trueMiss = canRenderTruth ? rawTrueMiss : null;

  const maxDataKm = Math.max(
    6.5,
    predMiss + 1.5,
    beforeMiss !== null ? beforeMiss + (beforeSigma || 0) + 1.0 : 0,
    afterMiss !== null ? afterMiss + (afterSigma || 0) + 1.0 : 0,
    trueMiss !== null ? trueMiss + 1.0 : 0
  );
  const domainKm = Math.min(25, Math.max(1, Math.ceil(maxDataKm)));

  const W = 540;
  const H = 316;
  const cx = 220;
  const cy = 158;
  const radiusPx = 118;
  const scale = radiusPx / domainKm;

  const r1 = 1.0 * scale;
  const r5 = 5.0 * scale;
  const predX = cx + Math.min(domainKm, predMiss) * scale;
  const predY = cy;
  const predRadiusPx = Math.min(domainKm, predMiss) * scale;
  const diag1Offset = Math.max(8, r1 * 0.72) + 4;
  const diag5Offset = Math.max(18, r5 * 0.72) + 4;

  const satALabel = encounter.satALabel || "Sat A";
  const satBLabel = encounter.satBLabel || "Sat B";

  let simOverlaySvg = "";
  if (beforeMiss !== null) {
    const bx = cx + Math.min(domainKm, beforeMiss) * scale;
    const by = cy - 42;
    const sigmaTextB = beforeSigma !== null ? `Scalar 1σ ±${fmt(beforeSigma, 3)} km` : "1σ unavailable";
    const beforeRing = beforeSigma !== null && beforeSigma > 0
      ? `<circle cx="${bx.toFixed(1)}" cy="${by.toFixed(1)}" r="${safeCircleRadiusPx(beforeSigma, scale, 3.5, radiusPx).toFixed(1)}" fill="rgba(245, 158, 11, 0.14)" stroke="${LAB_COLORS.beforeEst}" stroke-dasharray="4 3" stroke-width="1.4" />`
      : "";
    simOverlaySvg += `
      ${beforeRing}
      <circle cx="${bx.toFixed(1)}" cy="${by.toFixed(1)}" r="4.5" fill="${LAB_COLORS.beforeEst}" class="rt-svg-interactive" data-tip="Before Observation (${escapeHtml(encounter.estimateProvenance || "SIMULATED")}): ${fmt(beforeMiss, 3)} km (${sigmaTextB})"><title>Before Observation: ${fmt(beforeMiss, 3)} km (${sigmaTextB})</title></circle>
      <text x="${(bx + 8).toFixed(1)}" y="${(by - 10).toFixed(1)}" class="cdl-svg-lbl amber">Before obs (${fmt(beforeMiss, 2)} km)</text>`;

    if (afterMiss !== null) {
      const ax = cx + Math.min(domainKm, afterMiss) * scale;
      const ay = cy + 44;
      const sigmaTextA = afterSigma !== null ? `Scalar 1σ ±${fmt(afterSigma, 3)} km` : "1σ unavailable";
      const afterRing = afterSigma !== null && afterSigma > 0
        ? `<circle cx="${ax.toFixed(1)}" cy="${ay.toFixed(1)}" r="${safeCircleRadiusPx(afterSigma, scale, 3, radiusPx).toFixed(1)}" fill="rgba(52, 211, 153, 0.18)" stroke="${LAB_COLORS.afterEst}" stroke-width="1.5" />`
        : "";
      simOverlaySvg += `
        <line x1="${bx.toFixed(1)}" y1="${by.toFixed(1)}" x2="${ax.toFixed(1)}" y2="${ay.toFixed(1)}" stroke="#94a3b8" stroke-width="1.1" stroke-dasharray="3 2" />
        ${afterRing}
        <circle cx="${ax.toFixed(1)}" cy="${ay.toFixed(1)}" r="4.5" fill="${LAB_COLORS.afterEst}" class="rt-svg-interactive" data-tip="After Observation (SIMULATED): ${fmt(afterMiss, 3)} km (${sigmaTextA})"><title>After Observation: ${fmt(afterMiss, 3)} km (${sigmaTextA})</title></circle>
        <text x="${(ax + 8).toFixed(1)}" y="${(ay + 14).toFixed(1)}" class="cdl-svg-lbl green">After obs (${fmt(afterMiss, 2)} km)</text>`;
    }
  }

  let truthSvg = "";
  if (trueMiss !== null) {
    const tx = cx + Math.min(domainKm, trueMiss) * scale;
    const ty = cy;
    truthSvg = `
      <polygon points="${tx.toFixed(1)},${(ty - 6).toFixed(1)} ${(tx + 6).toFixed(1)},${ty.toFixed(1)} ${tx.toFixed(1)},${(ty + 6).toFixed(1)} ${(tx - 6).toFixed(1)},${ty.toFixed(1)}" fill="${LAB_COLORS.truthEval}" stroke="#f5d0fe" stroke-width="1" class="rt-svg-interactive" data-tip="Synthetic Ground Truth (EVALUATION ONLY): ${fmt(trueMiss, 3)} km"><title>EVALUATION ONLY — True Miss: ${fmt(trueMiss, 3)} km</title></polygon>
      <text x="${(tx + 8).toFixed(1)}" y="${(ty + 16).toFixed(1)}" class="cdl-svg-lbl purple">Truth [EVAL] (${fmt(trueMiss, 2)} km)</text>`;
  }

  const satBLabelX = predX > W - 220 ? W - 14 : predX + 8;
  const satBLabelAnchor = predX > W - 220 ? ' text-anchor="end"' : "";

  return `
    <div class="cdl-encounter-viz">
      <svg viewBox="0 0 ${W} ${H}" class="cdl-encounter-svg" role="img" aria-label="Relative orbital encounter plane visualization in kilometres">
        <rect x="0" y="0" width="${W}" height="${H}" rx="8" fill="#060c14" stroke="rgba(148, 163, 184, 0.2)" />
        <line x1="20" y1="${cy}" x2="${W - 20}" y2="${cy}" stroke="rgba(148, 163, 184, 0.22)" stroke-dasharray="3 3" />
        <line x1="${cx}" y1="22" x2="${cx}" y2="${H - 26}" stroke="rgba(148, 163, 184, 0.22)" stroke-dasharray="3 3" />
        <text x="${W - 16}" y="${H - 28}" text-anchor="end" class="cdl-svg-meta">Radial miss offset (+km)</text>
        <text x="${cx + 8}" y="28" class="cdl-svg-meta">Cross-axis (km, schematic)</text>

        <!-- Screening band boundaries (miss-distance thresholds, NOT collision probability) -->
        <circle cx="${cx}" cy="${cy}" r="${r5.toFixed(1)}" fill="rgba(251, 191, 36, 0.04)" stroke="rgba(251, 191, 36, 0.45)" stroke-dasharray="5 4" />
        <circle cx="${cx}" cy="${cy}" r="${r1.toFixed(1)}" fill="rgba(248, 113, 113, 0.08)" stroke="rgba(248, 113, 113, 0.65)" stroke-dasharray="3 2" />
        <circle cx="${cx}" cy="${cy}" r="${predRadiusPx.toFixed(1)}" fill="none" stroke="rgba(45, 212, 191, 0.22)" stroke-dasharray="2 3" />
        <text x="${(cx - diag1Offset).toFixed(1)}" y="${(cy - diag1Offset).toFixed(1)}" text-anchor="end" class="cdl-svg-lbl red">1 km HIGH</text>
        <text x="${(cx - diag5Offset).toFixed(1)}" y="${(cy - diag5Offset).toFixed(1)}" text-anchor="end" class="cdl-svg-lbl amber">5 km MED</text>

        <!-- Satellite A reference trajectory centered at origin -->
        <line x1="${cx - 140}" y1="${cy + 38}" x2="${cx + 150}" y2="${cy - 40}" stroke="${LAB_COLORS.satA}" stroke-width="2" opacity="0.85" />
        <circle cx="${cx}" cy="${cy}" r="5.5" fill="${LAB_COLORS.satA}" class="rt-svg-interactive" data-tip="Satellite A (${escapeHtml(satALabel)}) — Reference TCA Origin (PUBLIC/PREDICTED)"><title>${escapeHtml(satALabel)} at TCA</title></circle>
        <text x="${cx - 10}" y="${cy + 20}" text-anchor="end" class="cdl-svg-lbl cyan">${escapeHtml(satALabel)} (Ref A)</text>

        <!-- Satellite B nominal predicted trajectory at TCA -->
        <line x1="${(predX - 105).toFixed(1)}" y1="${(predY - 90).toFixed(1)}" x2="${(predX + 105).toFixed(1)}" y2="${(predY + 90).toFixed(1)}" stroke="${LAB_COLORS.satB}" stroke-width="2" stroke-dasharray="6 3" opacity="0.9" />
        <line x1="${cx}" y1="${cy}" x2="${predX.toFixed(1)}" y2="${predY.toFixed(1)}" stroke="#e2e8f0" stroke-width="1.6" />
        <circle cx="${predX.toFixed(1)}" cy="${predY.toFixed(1)}" r="5.5" fill="${LAB_COLORS.satB}" class="rt-svg-interactive" data-tip="Satellite B (${escapeHtml(satBLabel)}) — Scalar Predicted Miss: ${fmt(predMiss, 3)} km (${escapeHtml(encounter.nominalProvenance || "PREDICTED")})"><title>${escapeHtml(satBLabel)} — Scalar Miss ${fmt(predMiss, 3)} km</title></circle>
        <text x="${satBLabelX.toFixed(1)}" y="${(predY - 12).toFixed(1)}"${satBLabelAnchor} class="cdl-svg-lbl teal">${escapeHtml(satBLabel)} · ${fmt(predMiss, 2)} km</text>

        ${simOverlaySvg}
        ${truthSvg}

        <text x="16" y="${H - 10}" class="cdl-svg-meta">2D schematic radial view (±${domainKm} km; NOT full 3D geometry · Pc unavailable)</text>
      </svg>
      <div class="cdl-legend-strip">
        <span><i style="background:${LAB_COLORS.satA}"></i>Sat A Trajectory [PUBLIC/PREDICTED]</span>
        <span><i style="background:${LAB_COLORS.satB}"></i>Sat B Nominal [PREDICTED]</span>
        ${beforeMiss !== null ? `<span><i style="background:${LAB_COLORS.beforeEst}"></i>Before Obs [${escapeHtml(encounter.estimateProvenance || "SIMULATED")}]</span>` : ""}
        ${afterMiss !== null ? `<span><i style="background:${LAB_COLORS.afterEst}"></i>After Obs [SIMULATED]</span>` : ""}
        ${trueMiss !== null ? `<span><i style="background:${LAB_COLORS.truthEval}"></i>Synthetic Truth [EVALUATION ONLY]</span>` : ""}
      </div>
    </div>`;
}

/**
 * Render horizontal bar comparison across closed-loop strategies.
 */
export function renderStrategyErrorChartSvg(strategies = [], { metric = "decisionErrorPct", loading = false } = {}) {
  if (loading) {
    return `<div class="rt-chart-skeleton" aria-busy="true">Loading strategy metrics…</div>`;
  }
  const vals = (Array.isArray(strategies) ? strategies : [])
    .map((s) => finiteNonNeg(s?.[metric]))
    .filter((v) => v !== null);
  if (!strategies.length || !vals.length) {
    return `<div class="rt-chart-empty">No closed-loop experiment strategy metrics are available yet. Metrics appear here only from an executed backend experiment (or explicit isolated layout preview).</div>`;
  }

  const isDecision = metric === "decisionErrorPct";
  const unit = isDecision ? "%" : "km";
  const peakVal = Math.max(isDecision ? 20 : 2.0, ...vals);
  const scaledMax = peakVal * 1.15;
  const maxVal = Number.isFinite(scaledMax) ? scaledMax : peakVal;

  const rowH = 38;
  const labelW = 195;
  const barAreaW = 240;
  const W = labelW + barAreaW + 90;
  const H = strategies.length * rowH + 24;

  const colorByKey = {
    no_observation: LAB_COLORS.strategyA,
    random_observation: LAB_COLORS.strategyB,
    heuristic_observation: LAB_COLORS.strategyC,
    uncertainty_only: LAB_COLORS.strategyC,
    intelligent_eig: LAB_COLORS.strategyD,
    decision_impact_plane: LAB_COLORS.strategyD,
  };

  const bars = strategies
    .map((s, idx) => {
      const y = 12 + idx * rowH;
      const v = finiteNonNeg(s?.[metric]);
      const w = v !== null ? Math.max(2, (v / maxVal) * barAreaW) : 0;
      const color = colorByKey[s.key] || LAB_COLORS.strategyC;
      const tip = `${s.label}: ${v !== null ? `${fmt(v, 2)} ${unit}` : "Not available"}`;
      return `
        <g transform="translate(0, ${y})">
          <text x="6" y="16" class="cdl-bar-name">${escapeHtml(s.label)}</text>
          <text x="6" y="29" class="cdl-bar-sub">${escapeHtml(s.code || s.key)}</text>
          <rect x="${labelW}" y="6" width="${barAreaW}" height="16" rx="3" fill="rgba(148, 163, 184, 0.1)" />
          ${v !== null ? `<rect x="${labelW}" y="6" width="${w.toFixed(1)}" height="16" rx="3" fill="${color}" class="rt-svg-interactive" data-tip="${escapeHtml(tip)}" tabindex="0"><title>${escapeHtml(tip)}</title></rect>` : ""}
          <text x="${labelW + barAreaW + 8}" y="18" class="cdl-bar-val">${v !== null ? `${fmt(v, isDecision ? 1 : 3)} ${unit}` : "N/A"}</text>
        </g>`;
    })
    .join("");

  return `
    <svg viewBox="0 0 ${W} ${H}" class="cdl-bar-svg" role="img" aria-label="${escapeHtml(isDecision ? "Decision error rate across strategies" : "Miss distance error across strategies")}">
      ${bars}
    </svg>`;
}

/**
 * Render before vs after miss-distance estimate + 1-sigma intervals against screening alert thresholds.
 */
export function renderBeforeAfterMissChartSvg({
  beforeMissKm = null,
  beforeSigmaKm = null,
  afterMissKm = null,
  afterSigmaKm = null,
  trueMissKm = null,
  evaluationContext = false,
  thresholdKm = 5.0,
  loading = false,
} = {}) {
  if (loading) {
    return `<div class="rt-chart-skeleton" aria-busy="true">Loading before/after miss-distance comparison…</div>`;
  }
  const bMiss = finiteNonNeg(beforeMissKm);
  const bSig = finiteNonNeg(beforeSigmaKm);
  const aMiss = finiteNonNeg(afterMissKm);
  const aSig = finiteNonNeg(afterSigmaKm);
  const tMiss = evaluationContext ? finiteNonNeg(trueMissKm) : null;
  const th = finiteNonNeg(thresholdKm) ?? 5.0;

  if (bMiss === null && aMiss === null) {
    return `<div class="rt-chart-empty">Before/after miss-distance comparison renders once trial-level initial and post-observation estimates are available.</div>`;
  }

  const W = 520;
  const H = 134;
  const left = 110;
  const right = 490;
  const spanW = right - left;
  const maxKm = Math.max(
    10,
    th + 2,
    bMiss !== null ? boundedAddKm(bMiss, bSig || 0, 1) : 0,
    aMiss !== null ? boundedAddKm(aMiss, aSig || 0, 1) : 0,
    tMiss !== null ? boundedAddKm(tMiss, 0, 1) : 0
  );
  const xFor = (km) => left + Math.max(0, Math.min(1, Number(km) / maxKm)) * spanW;

  const drawWhisker = (y, label, miss, sig, color) => {
    if (miss === null) return "";
    const cx = xFor(miss);
    const hasSig = sig !== null && sig > 0;
    const x0 = hasSig ? xFor(Math.max(0, miss - sig)) : cx;
    const x1 = hasSig ? xFor(miss + sig) : cx;
    const tip = `${label}: ${fmt(miss, 3)} km (${hasSig ? `±${fmt(sig, 3)} km 1σ` : "1σ unavailable"})`;
    return `
      <text x="10" y="${y + 4}" class="cdl-bar-name">${escapeHtml(label)}</text>
      ${hasSig ? `<line x1="${x0.toFixed(1)}" y1="${y}" x2="${x1.toFixed(1)}" y2="${y}" stroke="${color}" stroke-width="3" opacity="0.65" />` : ""}
      <circle cx="${cx.toFixed(1)}" cy="${y}" r="5.5" fill="${color}" class="rt-svg-interactive" data-tip="${escapeHtml(tip)}"><title>${escapeHtml(tip)}</title></circle>
      <text x="${Math.min(right - 10, cx + 10).toFixed(1)}" y="${y - 7}" class="cdl-svg-lbl">${fmt(miss, 2)} km</text>`;
  };

  const x1km = xFor(1.0);
  const xTh = xFor(th);
  const truthLine = tMiss !== null
    ? `<line x1="${xFor(tMiss).toFixed(1)}" y1="14" x2="${xFor(tMiss).toFixed(1)}" y2="96" stroke="${LAB_COLORS.truthEval}" stroke-width="2" stroke-dasharray="2 2" />
       <text x="${xFor(tMiss).toFixed(1)}" y="110" text-anchor="middle" class="cdl-svg-lbl purple">Truth [EVAL] ${fmt(tMiss, 2)} km</text>`
    : "";

  return `
    <svg viewBox="0 0 ${W} ${H}" class="cdl-miss-axis-svg" role="img" aria-label="Before vs after miss distance estimate against alert boundary">
      <rect x="${left}" y="18" width="${(xTh - left).toFixed(1)}" height="74" fill="rgba(245, 158, 11, 0.08)" />
      <rect x="${left}" y="18" width="${(x1km - left).toFixed(1)}" height="74" fill="rgba(248, 113, 113, 0.1)" />
      <line x1="${x1km.toFixed(1)}" y1="14" x2="${x1km.toFixed(1)}" y2="96" stroke="${LAB_COLORS.thresholdHigh}" stroke-dasharray="4 3" />
      <line x1="${xTh.toFixed(1)}" y1="14" x2="${xTh.toFixed(1)}" y2="96" stroke="${LAB_COLORS.thresholdMed}" stroke-dasharray="4 3" />
      <text x="${x1km.toFixed(1)}" y="12" text-anchor="middle" class="cdl-svg-lbl red">1 km</text>
      <text x="${xTh.toFixed(1)}" y="12" text-anchor="middle" class="cdl-svg-lbl amber">${fmt(th, 0)} km Alert</text>
      ${drawWhisker(40, "Before Obs", bMiss, bSig, LAB_COLORS.beforeEst)}
      ${drawWhisker(72, "After Obs", aMiss, aSig, LAB_COLORS.afterEst)}
      ${truthLine}
      <line x1="${left}" y1="96" x2="${right}" y2="96" stroke="rgba(148, 163, 184, 0.35)" />
      <text x="${left}" y="124" class="cdl-svg-meta">0 km</text>
      <text x="${right}" y="124" text-anchor="end" class="cdl-svg-meta">${fmt(maxKm, 0)} km</text>
    </svg>`;
}
