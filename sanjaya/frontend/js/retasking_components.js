/**
 * Modular Reusable UI Components for Intelligent Retasking.
 * Provides Bento Metric Cards, Holo-accented Target & Sensor Cards, Target Inspector,
 * Schedule Decision Inspector, and Contextual Technical Drawers with progressive disclosure.
 */

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function fmt(value, digits = 3) {
  if (value === null || value === undefined || value === "") return "Not available";
  const n = Number(value);
  return Number.isFinite(n) ? n.toFixed(digits) : "Not available";
}

export function renderMetricCardHtml({ label, value, unit = "", caption = "", tone = "normal", tooltip = "" }) {
  const displayVal = value === null || value === undefined ? "Not available" : `${value}${unit ? ` ${unit}` : ""}`;
  return `
    <article class="rt-kpi-card tone-${escapeHtml(tone)}"${tooltip ? ` title="${escapeHtml(tooltip)}"` : ""}>
      <span class="rt-kpi-label">${escapeHtml(label)}</span>
      <strong class="rt-kpi-value">${escapeHtml(displayVal)}</strong>
      <small class="rt-kpi-caption">${escapeHtml(caption)}</small>
    </article>`;
}

export function renderTargetTableRowsHtml(targets = [], selectedTrackId = null) {
  if (!targets.length) {
    return `<tr><td colspan="7" class="rt-empty-cell">No tracked targets match current filters.</td></tr>`;
  }
  return targets
    .map((t) => {
      const active = selectedTrackId && t.trackId === selectedTrackId;
      const anomTone = t.anomalyClassification === "NORMAL" ? "ok" : "alert";
      return `
        <tr class="rt-target-row${active ? " active" : ""}" data-track-id="${escapeHtml(t.trackId)}" tabindex="0">
          <td>
            <strong>${escapeHtml(t.trackId)}</strong>
            <div class="rt-muted">${escapeHtml(t.objectName)}${t.noradId ? ` · NORAD ${escapeHtml(t.noradId)}` : ""}</div>
          </td>
          <td><span class="rt-badge neutral">${escapeHtml(t.lifecycleState)}</span></td>
          <td><strong>${t.priorityScore != null ? escapeHtml(fmt(t.priorityScore, 3)) : "Not available"}</strong></td>
          <td>${t.posSigmaKm != null ? `${escapeHtml(fmt(t.posSigmaKm, 3))} km` : "Not available (missing cov)"}</td>
          <td>${t.timeToTcaSeconds != null ? `dt = ${escapeHtml(fmt(t.timeToTcaSeconds, 0))} s` : "Not available"}</td>
          <td><span class="rt-badge ${anomTone}">${escapeHtml(t.anomalyClassification)}</span></td>
          <td>${t.feasibleOpportunities > 0 && t.recommendedOpportunity ? `${escapeHtml(String(t.recommendedOpportunity.sensor_type).toUpperCase())} (${escapeHtml(fmt(t.maxExpectedEigNats, 2))} nats)` : `${t.feasibleOpportunities} feasible`}</td>
        </tr>`;
    })
    .join("");
}

export function renderTargetDetailHtml(target) {
  if (!target) {
    return `<div class="rt-empty-msg">Select a target to inspect priority decomposition, uncertainty, conjunction relevance, and observation windows.</div>`;
  }
  const comp = target.components || {};
  const compBars = target.components
    ? [
        ["Uncertainty", comp.uncertainty_norm],
        ["Error Growth", comp.growth_norm],
        ["Conjunction", comp.conjunction_norm],
        ["Anomaly Diag", comp.anomaly_norm],
        ["Track Lifecycle", comp.lifecycle_norm],
      ]
        .map(([lbl, val]) => {
          const pct = Math.max(0, Math.min(100, Number(val || 0) * 100));
          return `
            <div class="rt-comp-row">
              <span>${escapeHtml(lbl)}</span>
              <div class="rt-comp-track"><div style="width:${pct.toFixed(0)}%"></div></div>
              <strong>${escapeHtml(fmt(val, 2))}</strong>
            </div>`;
        })
        .join("")
    : `<div class="rt-muted">Scheduler priority weights appear after running schedule optimization.</div>`;

  const oppsHtml = target.opportunities?.length
    ? `<ul class="rt-mini-list">${target.opportunities
        .slice(0, 6)
        .map(
          (o) =>
            `<li><span class="rt-badge ${o.feasible ? "ok" : "warn"}">${escapeHtml(String(o.sensor_type).toUpperCase())}</span> ${escapeHtml(String(o.start_utc || "").slice(11, 19))} UTC · EIG ${escapeHtml(fmt(o.eig_logdet_nats, 3))} nats · ${o.feasible ? "Feasible" : escapeHtml((o.rejection_reasons || [])[0] || "Rejected")}</li>`
        )
        .join("")}</ul>`
    : `<p class="rt-muted">No target-specific opportunity rows loaded yet.</p>`;

  return `
    <div class="rt-holo-card" data-provenance="${escapeHtml(target.provenance || "PREDICTED")}">
      <div class="rt-holo-head">
        <div>
          <span class="eyebrow">SELECTED TARGET · ${escapeHtml(target.provenance || "PREDICTED")}</span>
          <h4>${escapeHtml(target.trackId)} — ${escapeHtml(target.objectName)}</h4>
          <small class="rt-muted">NORAD ${escapeHtml(target.noradId ?? "Not available")} · Lifecycle: ${escapeHtml(target.lifecycleState)}</small>
        </div>
        <span class="rt-chip cyan">Priority ${target.priorityScore != null ? escapeHtml(fmt(target.priorityScore, 3)) : "N/A"}</span>
      </div>

      <p class="rt-plain-note">${escapeHtml(target.explanation)}</p>
      <p class="rt-caveat-inline">Note: Priority score ranks observation need under predicted uncertainty — a high priority score is NOT a confirmed collision risk.</p>

      <div class="rt-detail-cols">
        <div>
          <h5>Priority Component Weights</h5>
          ${compBars}
        </div>
        <div>
          <h5>Metrics &amp; Diagnostics</h5>
          <dl class="rt-kv-compact">
            <div><dt>Position σ</dt><dd>${target.posSigmaKm != null ? `${escapeHtml(fmt(target.posSigmaKm, 4))} km` : "Not available"}</dd></div>
            <div><dt>Velocity σ</dt><dd>${target.velSigmaKmS != null ? `${escapeHtml(fmt(target.velSigmaKmS, 5))} km/s` : "Not available"}</dd></div>
            <div><dt>TCA</dt><dd>${escapeHtml(target.conjunctionTcaUtc || "Not available")}</dd></div>
            <div><dt>Anomaly Status</dt><dd>${escapeHtml(target.anomalyClassification)}</dd></div>
            <div><dt>Causal Pre-Pass NIS</dt><dd>${target.causalNisPeak != null ? escapeHtml(fmt(target.causalNisPeak, 3)) : "Not available"}</dd></div>
          </dl>
        </div>
      </div>

      <div class="rt-detail-opps">
        <h5>Target Observation Opportunities (${target.feasibleOpportunities} feasible / ${target.totalOpportunities} evaluated)</h5>
        ${oppsHtml}
      </div>
    </div>`;
}

export function renderSensorAssetCardHtml(sensor) {
  const availBadge =
    sensor.available === true
      ? `<span class="rt-badge ok"><i class="rt-live-dot"></i> SIMULATED AVAILABLE</span>`
      : sensor.available === false
        ? `<span class="rt-badge alert">OFFLINE / MASKED</span>`
        : `<span class="rt-badge neutral">PENDING EVAL</span>`;

  return `
    <article class="rt-holo-card rt-sensor-card">
      <div class="rt-holo-head">
        <div>
          <span class="eyebrow">${escapeHtml(sensor.sensorType.toUpperCase())} ASSET</span>
          <h4>${escapeHtml(sensor.label)}</h4>
          <small class="rt-muted">Site: ${escapeHtml(sensor.station)}</small>
        </div>
        ${availBadge}
      </div>
      <dl class="rt-kv-compact">
        <div><dt>Opportunities</dt><dd>${sensor.feasibleCount} feasible / ${sensor.totalOpps} total</dd></div>
        <div><dt>Scheduled / Cap</dt><dd>${sensor.assignedObservations} / ${sensor.maxObservations ?? "N/A"}</dd></div>
        <div><dt>Remaining Cap</dt><dd>${sensor.remainingCapacity ?? "N/A"}</dd></div>
        <div><dt>Assigned Targets</dt><dd>${sensor.assignedTargets?.length ? escapeHtml(sensor.assignedTargets.join(", ")) : "None"}</dd></div>
      </dl>
      <p class="rt-muted"><b>Constraints:</b> ${escapeHtml(sensor.constraintsText || "Not available")}</p>
    </article>`;
}

export function renderScheduleDecisionInspectorHtml(opp) {
  if (!opp) {
    return `<div class="rt-empty-msg">Click any block on the Schedule Timeline or row in Opportunities to inspect why the scheduler accepted or rejected it.</div>`;
  }
  const reason = opp.selection_reason || (opp.rejection_reasons?.length ? opp.rejection_reasons.join("; ") : null) || (opp.feasible ? "Feasible candidate within constraints" : "Constraint violation");
  return `
    <div class="rt-decision-inspector">
      <div class="rt-holo-head">
        <div>
          <span class="eyebrow">SCHEDULE DECISION INSPECTOR</span>
          <h4>${escapeHtml(opp.track_id)} · ${escapeHtml(String(opp.sensor_id || opp.sensor_type).toUpperCase())}</h4>
        </div>
        <span class="rt-badge ${opp.status === "COMPLETED" || opp.status === "SCHEDULED" ? "ok" : opp.feasible ? "cyan" : "warn"}">${escapeHtml(opp.status)}</span>
      </div>
      <dl class="rt-kv-compact">
        <div><dt>Window (UTC)</dt><dd>${escapeHtml(String(opp.start_utc || "").slice(11, 19))} → ${escapeHtml(String(opp.end_utc || "").slice(11, 19))}</dd></div>
        <div><dt>Expected EIG</dt><dd>${escapeHtml(fmt(opp.eig_logdet_nats, 4))} nats</dd></div>
        <div><dt>Resource Cost</dt><dd>${escapeHtml(fmt(opp.resource_cost, 3))}</dd></div>
        <div><dt>Slew Required</dt><dd>${escapeHtml(fmt(opp.slew_required_seconds ?? 0, 1))} s</dd></div>
        <div><dt>Elevation</dt><dd>${opp.elevation_deg != null ? `${escapeHtml(fmt(opp.elevation_deg, 1))}°` : "Not available"}</dd></div>
        <div><dt>Duration</dt><dd>${opp.obs_duration_seconds != null ? `${escapeHtml(fmt(opp.obs_duration_seconds, 0))} s` : "Not available"}</dd></div>
      </dl>
      <p class="rt-plain-note"><b>Decision rationale:</b> ${escapeHtml(reason)}</p>
    </div>`;
}
