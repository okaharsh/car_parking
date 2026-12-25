/**
 * Reusable Accessible SVG Data Visualizations & Interactive Timelines for Intelligent Retasking.
 * Every chart renders strictly from real backend data (never invented series) with titles,
 * subtitles, units, legends, hover tooltips (`data-tip`), and clean empty/loading states.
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
  const n = Number(value);
  return Number.isFinite(n) ? n.toFixed(digits) : "Not available";
}

export const SENSOR_COLORS = Object.freeze({
  optical: "#38bdf8",
  radar: "#2dd4bf",
  lidar: "#a78bfa",
  other: "#94a3b8",
});

export function wrapChartContainer({
  title,
  subtitle,
  units = "",
  bodyHtml = "",
  legendItems = [],
  loading = false,
  emptyMessage = null,
}) {
  const legendHtml = legendItems.length
    ? `<div class="rt-chart-legend" role="list">${legendItems
        .map(
          (l) =>
            `<span class="rt-legend-item" role="listitem"><i style="background:${escapeHtml(l.color)}"></i>${escapeHtml(l.label)}</span>`
        )
        .join("")}</div>`
    : "";

  const content = loading
    ? `<div class="rt-chart-skeleton" aria-busy="true">Loading real telemetry…</div>`
    : emptyMessage
      ? `<div class="rt-chart-empty">${escapeHtml(emptyMessage)}</div>`
      : bodyHtml;

  return `
    <div class="rt-viz-box">
      <div class="rt-viz-head">
        <div>
          <h4 class="rt-viz-title">${escapeHtml(title)}</h4>
          <p class="rt-viz-sub">${escapeHtml(subtitle)}${units ? ` · Units: ${escapeHtml(units)}` : ""}</p>
        </div>
        ${legendHtml}
      </div>
      <div class="rt-viz-canvas">${content}</div>
    </div>`;
}

export function renderDonutChartSvg(slices = [], { centerLabel = "Total", unit = "obs", loading = false } = {}) {
  const valid = slices.filter((s) => Number.isFinite(Number(s.value)) && Number(s.value) > 0);
  const total = valid.reduce((acc, s) => acc + Number(s.value), 0);

  if (loading) {
    return `<div class="rt-chart-skeleton" aria-busy="true">Loading distribution…</div>`;
  }
  if (!valid.length || total <= 0) {
    return `<div class="rt-chart-empty">No scheduled observations or opportunities in the current selection.</div>`;
  }

  const r = 48;
  const cx = 64;
  const cy = 64;
  const circ = 2 * Math.PI * r;
  let offset = 0;

  const segments = valid.map((s) => {
    const val = Number(s.value);
    const frac = val / total;
    const dash = frac * circ;
    const tip = `${s.label}: ${val} ${unit} (${(frac * 100).toFixed(1)}%)`;
    const el = `<circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="${escapeHtml(s.color)}" stroke-width="16" stroke-dasharray="${dash.toFixed(2)} ${(circ - dash).toFixed(2)}" stroke-dashoffset="${(-offset).toFixed(2)}" transform="rotate(-90 ${cx} ${cy})" class="rt-svg-interactive" data-tip="${escapeHtml(tip)}" tabindex="0"><title>${escapeHtml(tip)}</title></circle>`;
    offset += dash;
    return el;
  });

  const rows = valid
    .map(
      (s) => `
      <div class="rt-donut-row" data-tip="${escapeHtml(`${s.label}: ${s.value} ${unit}`)}">
        <span><i class="rt-swatch" style="background:${escapeHtml(s.color)}"></i>${escapeHtml(s.label)}</span>
        <strong>${escapeHtml(s.value)} ${escapeHtml(unit)} (${((Number(s.value) / total) * 100).toFixed(0)}%)</strong>
      </div>`
    )
    .join("");

  return `
    <div class="rt-donut-wrap">
      <svg class="rt-donut-svg" viewBox="0 0 128 128" role="img" aria-label="${escapeHtml(centerLabel)} donut chart">
        <circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="rgba(148,163,184,0.14)" stroke-width="16" />
        ${segments.join("")}
        <text x="${cx}" y="${cy - 3}" text-anchor="middle" class="rt-donut-total">${escapeHtml(total)}</text>
        <text x="${cx}" y="${cy + 13}" text-anchor="middle" class="rt-donut-sub">${escapeHtml(centerLabel)}</text>
      </svg>
      <div class="rt-donut-stats">${rows}</div>
    </div>`;
}

export function renderHorizontalBarChartSvg(items = [], { unit = "", maxValue = null, loading = false, emptyText = "No items available." } = {}) {
  if (loading) return `<div class="rt-chart-skeleton">Loading bars…</div>`;
  const valid = items.filter((d) => Number.isFinite(Number(d.value)));
  if (!valid.length) return `<div class="rt-chart-empty">${escapeHtml(emptyText)}</div>`;

  const maxVal = maxValue != null ? Number(maxValue) : Math.max(1e-6, ...valid.map((d) => Math.abs(Number(d.value))));
  const rowH = 34;
  const height = valid.length * rowH + 14;
  const labelW = 148;
  const barAreaW = 240;

  const rows = valid
    .map((d, i) => {
      const val = Number(d.value);
      const y = i * rowH + 8;
      const w = Math.max(2, Math.min(barAreaW, (Math.abs(val) / maxVal) * barAreaW));
      const tip = `${d.label}: ${fmt(val, d.digits ?? 3)}${unit ? " " + unit : ""}${d.note ? " · " + d.note : ""}`;
      return `
        <g class="rt-svg-interactive" data-tip="${escapeHtml(tip)}" tabindex="0">
          <title>${escapeHtml(tip)}</title>
          <text x="4" y="${y + 16}" class="rt-bar-label">${escapeHtml(d.label.slice(0, 20))}</text>
          <rect x="${labelW}" y="${y + 4}" width="${barAreaW}" height="16" rx="4" fill="rgba(148,163,184,0.12)" />
          <rect x="${labelW}" y="${y + 4}" width="${w.toFixed(1)}" height="16" rx="4" fill="${escapeHtml(d.color || "#38bdf8")}" />
          <text x="${labelW + barAreaW + 8}" y="${y + 16}" class="rt-bar-val">${escapeHtml(fmt(val, d.digits ?? 3))}${unit ? " " + escapeHtml(unit) : ""}</text>
        </g>`;
    })
    .join("");

  return `<svg class="rt-chart-svg" viewBox="0 0 470 ${height}" role="img" aria-label="Horizontal bar chart">${rows}</svg>`;
}

export function renderGroupedBarChartSvg(pairs = [], { unit = "km", loading = false, emptyText = "No before/after comparison data available yet." } = {}) {
  if (loading) return `<div class="rt-chart-skeleton">Loading comparison…</div>`;
  const valid = pairs.filter((p) => Number.isFinite(Number(p.before)) && Number.isFinite(Number(p.after)));
  if (!valid.length) return `<div class="rt-chart-empty">${escapeHtml(emptyText)}</div>`;

  const maxV = Math.max(1e-6, ...valid.flatMap((p) => [Number(p.before), Number(p.after)]));
  const w = 460;
  const h = 190;
  const padL = 44;
  const padB = 34;
  const plotH = h - padB - 18;
  const groupW = (w - padL - 20) / valid.length;

  const groups = valid
    .map((p, idx) => {
      const bVal = Number(p.before);
      const aVal = Number(p.after);
      const bH = (bVal / maxV) * plotH;
      const aH = (aVal / maxV) * plotH;
      const gx = padL + idx * groupW + groupW * 0.16;
      const barW = Math.min(28, groupW * 0.3);
      const tip = `${p.label}: Before ${fmt(bVal, 3)} ${unit} -> After ${fmt(aVal, 3)} ${unit}`;
      return `
        <g class="rt-svg-interactive" data-tip="${escapeHtml(tip)}" tabindex="0">
          <title>${escapeHtml(tip)}</title>
          <rect x="${gx.toFixed(1)}" y="${(18 + plotH - bH).toFixed(1)}" width="${barW.toFixed(1)}" height="${bH.toFixed(1)}" rx="3" fill="#f59e0b" />
          <rect x="${(gx + barW + 6).toFixed(1)}" y="${(18 + plotH - aH).toFixed(1)}" width="${barW.toFixed(1)}" height="${aH.toFixed(1)}" rx="3" fill="#2dd4bf" />
          <text x="${(gx + barW).toFixed(1)}" y="${h - 10}" text-anchor="middle" class="rt-axis-lbl">${escapeHtml(p.label)}</text>
        </g>`;
    })
    .join("");

  return `
    <svg class="rt-chart-svg" viewBox="0 0 ${w} ${h}" role="img" aria-label="Before vs after grouped bar chart">
      <line x1="${padL}" y1="18" x2="${padL}" y2="${18 + plotH}" stroke="rgba(148,163,184,0.35)" />
      <line x1="${padL}" y1="${18 + plotH}" x2="${w - 10}" y2="${18 + plotH}" stroke="rgba(148,163,184,0.35)" />
      <text x="${padL - 6}" y="26" text-anchor="end" class="rt-axis-lbl">${escapeHtml(fmt(maxV, 2))}</text>
      <text x="${padL - 6}" y="${18 + plotH}" text-anchor="end" class="rt-axis-lbl">0</text>
      ${groups}
    </svg>`;
}

export function renderLineChartSvg(series = [], { xLabel = "Step", yLabel = "km", emptyText = "Execute simulated observations to plot uncertainty evolution." } = {}) {
  const valid = series.filter((pt) => Number.isFinite(Number(pt.y)));
  if (valid.length < 1) return `<div class="rt-chart-empty">${escapeHtml(emptyText)}</div>`;

  const w = 460;
  const h = 175;
  const padL = 46;
  const padR = 16;
  const padT = 18;
  const padB = 30;
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;
  const maxY = Math.max(1e-6, ...valid.map((p) => Number(p.y)));
  const minY = Math.min(0, ...valid.map((p) => Number(p.y)));
  const spanY = Math.max(1e-6, maxY - minY);

  const coords = valid.map((pt, idx) => {
    const x = padL + (valid.length === 1 ? plotW / 2 : (idx / (valid.length - 1)) * plotW);
    const y = padT + plotH - ((Number(pt.y) - minY) / spanY) * plotH;
    return { x, y, pt };
  });

  const polylinePts = coords.map((c) => `${c.x.toFixed(1)},${c.y.toFixed(1)}`).join(" ");
  const dots = coords
    .map((c) => {
      const tip = `${c.pt.label}: ${fmt(c.pt.y, 4)} ${yLabel}`;
      return `<circle cx="${c.x.toFixed(1)}" cy="${c.y.toFixed(1)}" r="4.5" fill="#38bdf8" stroke="#060a10" stroke-width="1.5" class="rt-svg-interactive" data-tip="${escapeHtml(tip)}" tabindex="0"><title>${escapeHtml(tip)}</title></circle>`;
    })
    .join("");

  return `
    <svg class="rt-chart-svg" viewBox="0 0 ${w} ${h}" role="img" aria-label="Uncertainty evolution line chart">
      <line x1="${padL}" y1="${padT}" x2="${padL}" y2="${padT + plotH}" stroke="rgba(148,163,184,0.35)" />
      <line x1="${padL}" y1="${padT + plotH}" x2="${w - padR}" y2="${padT + plotH}" stroke="rgba(148,163,184,0.35)" />
      <text x="${padL - 6}" y="${padT + 8}" text-anchor="end" class="rt-axis-lbl">${escapeHtml(fmt(maxY, 2))}</text>
      <text x="${padL - 6}" y="${padT + plotH}" text-anchor="end" class="rt-axis-lbl">${escapeHtml(fmt(minY, 2))}</text>
      <text x="${padL + plotW / 2}" y="${h - 6}" text-anchor="middle" class="rt-axis-lbl">${escapeHtml(xLabel)}</text>
      ${valid.length > 1 ? `<polyline fill="none" stroke="#38bdf8" stroke-width="2.2" points="${polylinePts}" />` : ""}
      ${dots}
    </svg>`;
}

export function renderScatterPlotSvg(points = [], { xLabel = "Resource Cost", yLabel = "EIG (nats)", emptyText = "Run schedule optimization to inspect opportunity EIG vs resource cost." } = {}) {
  const valid = points.filter((p) => Number.isFinite(Number(p.x)) && Number.isFinite(Number(p.y)));
  if (!valid.length) return `<div class="rt-chart-empty">${escapeHtml(emptyText)}</div>`;

  const w = 460;
  const h = 185;
  const padL = 46;
  const padR = 16;
  const padT = 18;
  const padB = 32;
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;
  const maxX = Math.max(0.5, ...valid.map((p) => Number(p.x)));
  const maxY = Math.max(0.5, ...valid.map((p) => Number(p.y)));

  const dots = valid
    .map((p) => {
      const cx = padL + (Number(p.x) / maxX) * plotW;
      const cy = padT + plotH - (Number(p.y) / maxY) * plotH;
      const color = p.selected ? "#2dd4bf" : p.feasible ? "#38bdf8" : "#f59e0b";
      const radius = p.selected ? 5.5 : 4;
      const tip = `${p.label} · ${p.sensor}: cost=${fmt(p.x, 2)}, EIG=${fmt(p.y, 3)} nats (${p.status})`;
      return `<circle cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="${radius}" fill="${color}" fill-opacity="0.88" stroke="#060a10" stroke-width="1" class="rt-svg-interactive" data-tip="${escapeHtml(tip)}" tabindex="0"><title>${escapeHtml(tip)}</title></circle>`;
    })
    .join("");

  return `
    <svg class="rt-chart-svg" viewBox="0 0 ${w} ${h}" role="img" aria-label="Information gain vs resource cost scatter plot">
      <line x1="${padL}" y1="${padT}" x2="${padL}" y2="${padT + plotH}" stroke="rgba(148,163,184,0.35)" />
      <line x1="${padL}" y1="${padT + plotH}" x2="${w - padR}" y2="${padT + plotH}" stroke="rgba(148,163,184,0.35)" />
      <text x="${padL - 6}" y="${padT + 8}" text-anchor="end" class="rt-axis-lbl">${escapeHtml(fmt(maxY, 1))}</text>
      <text x="${padL - 6}" y="${padT + plotH}" text-anchor="end" class="rt-axis-lbl">0</text>
      <text x="${padL + plotW / 2}" y="${h - 6}" text-anchor="middle" class="rt-axis-lbl">${escapeHtml(xLabel)} · 0 → ${escapeHtml(fmt(maxX, 2))}</text>
      <text x="12" y="${padT + plotH / 2}" text-anchor="middle" transform="rotate(-90 12 ${padT + plotH / 2})" class="rt-axis-lbl">${escapeHtml(yLabel)}</text>
      ${dots}
    </svg>`;
}

export function renderUtilizationGaugeHtml(used, total) {
  const u = Number(used);
  const t = Number(total);
  if (!Number.isFinite(u) || !Number.isFinite(t) || t <= 0) {
    return `<div class="rt-chart-empty">Schedule utilization unavailable until budget is initialized.</div>`;
  }
  const pct = Math.max(0, Math.min(100, (u / t) * 100));
  return `
    <div class="rt-util-gauge">
      <div class="rt-util-meta">
        <span>Budget Consumed</span>
        <strong>${u} / ${t} observations (${pct.toFixed(0)}%)</strong>
      </div>
      <div class="rt-util-track" role="progressbar" aria-valuenow="${pct.toFixed(0)}" aria-valuemin="0" aria-valuemax="100">
        <div class="rt-util-fill" style="width:${pct.toFixed(1)}%"></div>
      </div>
      <div class="rt-util-sub">${t - u} observation slot(s) remaining in current horizon.</div>
    </div>`;
}

export function renderScheduleTimelineHtml(opportunities = [], sensors = [], selectedOppId = null) {
  if (!opportunities.length) {
    return `<div class="rt-chart-empty">Click <b>Generate Optimal Schedule</b> to populate interactive sensor lanes and observation blocks.</div>`;
  }
  const laneKeys = sensors.length
    ? sensors.map((s) => ({ id: s.sensorId, type: s.sensorType, label: s.label }))
    : [
        { id: "OPTICAL", type: "optical", label: "Optical" },
        { id: "RADAR", type: "radar", label: "Radar" },
        { id: "LIDAR", type: "lidar", label: "LiDAR" },
      ];

  const maxOffset = Math.max(600, ...opportunities.map((o) => Number(o.end_offset_s ?? o.start_offset_s ?? 0) + 60));

  const lanes = laneKeys
    .map((lane) => {
      const laneOpps = opportunities.filter(
        (o) => String(o.sensor_id) === lane.id || String(o.sensor_type).toLowerCase() === lane.type
      );
      const blocks = laneOpps
        .slice(0, 40)
        .map((o) => {
          const leftPct = Math.max(0, Math.min(93, (Number(o.start_offset_s || 0) / maxOffset) * 100));
          const st = String(o.status || "AVAILABLE").toUpperCase();
          const stCls = st.toLowerCase();
          const isSel = selectedOppId && selectedOppId === o.opportunity_id;
          const tip = `${o.track_id} · ${st} · ${String(o.start_utc || "").slice(11, 19)} UTC · EIG ${fmt(o.eig_logdet_nats, 3)} nats`;
          return `<button type="button" class="rt-tl-block state-${escapeHtml(stCls)}${isSel ? " selected" : ""}" style="left:${leftPct.toFixed(1)}%" data-opp-id="${escapeHtml(o.opportunity_id)}" data-tip="${escapeHtml(tip)}" title="${escapeHtml(tip)}">${escapeHtml(String(o.track_id).replace("TRK-", ""))}</button>`;
        })
        .join("");

      return `
        <div class="rt-tl-lane">
          <div class="rt-tl-label">
            <strong>${escapeHtml(lane.label)}</strong>
            <small>${laneOpps.length} window(s)</small>
          </div>
          <div class="rt-tl-track">${blocks || '<span class="rt-tl-none">No windows in filter</span>'}</div>
        </div>`;
    })
    .join("");

  return `
    <div class="rt-timeline-board">
      <div class="rt-tl-legend">
        <span class="rt-pill-dot completed">Completed</span>
        <span class="rt-pill-dot scheduled">Scheduled</span>
        <span class="rt-pill-dot recommended">Recommended</span>
        <span class="rt-pill-dot available">Feasible</span>
        <span class="rt-pill-dot rejected">Rejected / Masked</span>
      </div>
      ${lanes}
      <div class="rt-tl-axis"><span>T+0s</span><span>T+${Math.round(maxOffset / 2)}s</span><span>T+${Math.round(maxOffset)}s</span></div>
    </div>`;
}

export function renderTargetSensorMatrixHtml(targets = [], sensors = [], opportunities = []) {
  if (!targets.length || !sensors.length) {
    return `<div class="rt-chart-empty">Generate a schedule to populate the Target × Sensor opportunity matrix.</div>`;
  }
  const headCols = sensors.map((s) => `<th>${escapeHtml(s.label)}</th>`).join("");
  const rows = targets
    .map((t) => {
      const cells = sensors
        .map((s) => {
          const matches = opportunities.filter(
            (o) =>
              String(o.track_id) === t.trackId &&
              (String(o.sensor_id) === s.sensorId || String(o.sensor_type).toLowerCase() === s.sensorType)
          );
          if (!matches.length) {
            return `<td><span class="rt-matrix-cell empty">No window</span></td>`;
          }
          const feasible = matches.filter((m) => Boolean(m.feasible));
          if (feasible.length) {
            const best = [...feasible].sort((a, b) => Number(b.eig_logdet_nats || 0) - Number(a.eig_logdet_nats || 0))[0];
            return `<td><span class="rt-matrix-cell ok" title="${feasible.length} feasible window(s)">${feasible.length} feas · ${fmt(best.eig_logdet_nats, 2)} nats</span></td>`;
          }
          const reason = matches[0]?.rejection_reasons?.[0] || "Masked";
          return `<td><span class="rt-matrix-cell blocked" title="${escapeHtml(reason)}">Blocked (${escapeHtml(reason.slice(0, 18))})</span></td>`;
        })
        .join("");
      return `<tr><th><strong>${escapeHtml(t.trackId)}</strong><br><small class="rt-muted">${escapeHtml(t.objectName)}</small></th>${cells}</tr>`;
    })
    .join("");

  return `
    <div class="rt-log-wrap">
      <table class="rt-table rt-matrix-table">
        <thead><tr><th>Target</th>${headCols}</tr></thead>
        <tbody>${rows}</tbody>
      </table>
    </div>`;
}
