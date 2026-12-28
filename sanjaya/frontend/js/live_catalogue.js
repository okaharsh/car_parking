/**
 * Phase 6 — Live Satellite Data Infrastructure & Freshness Monitor UI Controller.
 * Pure rendering helpers exported for deterministic Node tests.
 */

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

export function freshnessToneClass(freshnessStatus, availabilityStatus = "") {
  const f = String(freshnessStatus || "UNKNOWN").toUpperCase();
  const a = String(availabilityStatus || "").toUpperCase();
  if (a === "SOURCE_UNAVAILABLE" || a === "FETCH_FAILED" || a === "VALIDATION_FAILED" || a === "NO_VALID_RECORD") {
    return "danger";
  }
  if (f === "FRESH") return "fresh";
  if (f === "AGING") return "aging";
  if (f === "STALE") return "stale";
  return "unknown";
}

export function providerHealthToneClass(healthState) {
  const h = String(healthState || "").toUpperCase();
  if (h === "HEALTHY" || h === "READY") return "fresh";
  if (h === "NOT_CONFIGURED") return "muted";
  if (h === "RATE_LIMITED" || h === "DEGRADED") return "aging";
  return "danger";
}

export function formatAgeBadge(ageHours, humanText = null) {
  if (humanText) return humanText;
  const n = Number(ageHours);
  if (!Number.isFinite(n)) return "unknown";
  if (n < 1) return `${(n * 60).toFixed(1)}m`;
  if (n < 48) return `${n.toFixed(1)}h`;
  const days = Math.floor(n / 24);
  return `${days}d ${(n - days * 24).toFixed(1)}h`;
}

export function computeStaleAlertState(statusPayload) {
  const summary = statusPayload?.summary || {};
  const counts = summary.counts || {};
  const providers = statusPayload?.providers || [];
  const configured = providers.filter((p) => p.configured);
  const degraded = configured.filter((p) => ["DEGRADED", "CIRCUIT_OPEN", "AUTH_FAILED", "RATE_LIMITED"].includes(p.health_state));
  const staleNewlyFetched = Number(summary.newly_fetched_stale_epoch_count || 0);
  const staleCount = Number(counts.stale || 0);
  const agingCount = Number(counts.aging || 0);

  if (configured.length > 0 && degraded.length === configured.length) {
    return {
      visible: true,
      severity: "danger",
      title: "SOURCE UNAVAILABLE — PRESERVING LAST-KNOWN-GOOD ELEMENTS",
      detail: "All configured orbital catalogue providers are currently unreachable, rate-limited, or open-circuit. SGP4 propagation continues using the latest validated cached records.",
    };
  }
  if (staleNewlyFetched > 0) {
    return {
      visible: true,
      severity: "stale",
      title: `RECENTLY FETCHED ELEMENTS HAVE STALE EPOCHS (${staleCount} stale >=48h, ${staleNewlyFetched} recently fetched aging/stale)`,
      detail: "SANJAYA downloaded catalogue data recently, but the underlying published orbital element epochs are older. Download time does not make orbital physics fresh.",
    };
  }
  if (staleCount > 0 || agingCount > 0) {
    return {
      visible: true,
      severity: staleCount > 0 ? "stale" : "aging",
      title: `CATALOGUE FRESHNESS ADVISORY (${staleCount} stale, ${agingCount} aging)`,
      detail: "Some objects carry aging (>=24h) or stale (>=48h) orbital element epochs. Public OMM records do not include covariance; frequent polling is not real-time sensing.",
    };
  }
  if (!summary.total_records) {
    return {
      visible: true,
      severity: "danger",
      title: "NO VALID ORBITAL RECORDS LOADED",
      detail: "Catalogue store is empty. Run a manual refresh when online or restore cached orbital elements.",
    };
  }
  return {
    visible: false,
    severity: "fresh",
    title: "CATALOGUE ELEMENTS WITHIN FRESHNESS THRESHOLD (<24h)",
    detail: "Validated orbital elements are current. Public SGP4 predictions remain distinct from simulated sensor measurements.",
  };
}

export function renderOverviewCardsHtml(statusPayload) {
  const summary = statusPayload?.summary || {};
  const counts = summary.counts || {};
  const epochRange = summary.epoch_range || {};
  const cards = [
    { label: "Total Tracked", value: summary.total_records ?? 0, sub: `${statusPayload?.total_versions_stored ?? 0} versions stored`, tone: "normal" },
    { label: "Fresh (<24h)", value: counts.fresh ?? 0, sub: "Epoch under 24h", tone: "fresh" },
    { label: "Aging (24-48h)", value: counts.aging ?? 0, sub: "Epoch 24h–48h old", tone: "aging" },
    { label: "Stale (>=48h)", value: counts.stale ?? 0, sub: "Usable w/ stale warning", tone: "stale" },
    { label: "Latest Fetch", value: summary.min_fetch_age_hours != null ? formatAgeBadge(summary.min_fetch_age_hours) : "—", sub: summary.latest_fetch_at ? String(summary.latest_fetch_at).slice(0, 19).replace("T", " ") + " UTC" : "Not yet fetched", tone: "normal" },
    { label: "Newest Epoch Age", value: summary.min_epoch_age_hours != null ? formatAgeBadge(summary.min_epoch_age_hours) : "—", sub: epochRange.latest ? String(epochRange.latest).slice(0, 19).replace("T", " ") + " UTC" : "Unknown epoch", tone: freshnessToneClass(summary.overall_freshness) },
  ];
  return cards.map((c) => `
    <div class="live-stat-card tone-${escapeHtml(c.tone)}">
      <span class="live-stat-label">${escapeHtml(c.label)}</span>
      <strong class="live-stat-value">${escapeHtml(String(c.value))}</strong>
      <small class="live-stat-sub">${escapeHtml(c.sub)}</small>
    </div>`).join("");
}

export function _formatUtcShort(iso) {
  if (!iso) return "—";
  return String(iso).slice(0, 19).replace("T", " ") + " UTC";
}

export function renderSchedulerMonitorHtml(statusPayload) {
  const sched = statusPayload?.scheduler || statusPayload || {};
  const enabled = Boolean(sched.scheduler_enabled);
  const running = Boolean(sched.scheduler_running ?? statusPayload?.scheduler_running);
  const isOn = enabled && running;
  const cd = sched.current_cooldown || {};
  const counts = sched.counts || {};
  const dist = sched.freshness_distribution || statusPayload?.summary?.counts || {};
  const providers = sched.provider_health || statusPayload?.providers || [];
  const jobStatus = String(sched.current_job_status || (isOn ? "IDLE" : "DISABLED"));
  const failures = Number(sched.consecutive_failures || 0);

  let healthLabel = "HEALTHY";
  let healthTone = "fresh";
  if (!enabled) {
    healthLabel = "DISABLED";
    healthTone = "muted";
  } else if (!running) {
    healthLabel = "NOT RUNNING";
    healthTone = "danger";
  } else if (cd.active) {
    healthLabel = "COOLDOWN / BACKOFF";
    healthTone = "aging";
  } else if (failures > 0 || jobStatus.includes("FAILED") || jobStatus.includes("DEGRADED")) {
    healthLabel = "DEGRADED";
    healthTone = "danger";
  } else if (jobStatus === "STANDBY_SECONDARY_WORKER") {
    healthLabel = "STANDBY WORKER";
    healthTone = "normal";
  }

  const provSummary = providers.length
    ? providers
        .filter((p) => p.configured || p.health_state !== "NOT_CONFIGURED")
        .map((p) => `${p.display_name || p.provider_id}: ${p.health_state || "UNKNOWN"}`)
        .join(" · ") || "No configured providers"
    : "No provider telemetry";

  const fetchIso = sched.last_successful_fetch || sched.latest_fetch_at || null;
  const updateIso = sched.last_successful_element_update || null;
  const fetchNewerThanUpdate = Boolean(fetchIso && (!updateIso || String(fetchIso) > String(updateIso)));
  const staleCount = Number(dist.stale || 0);
  const distLine = `Fresh ${dist.fresh ?? 0} · Aging ${dist.aging ?? 0} · Stale ${dist.stale ?? 0} · Unknown ${dist.unknown ?? 0}`;

  const plainExplain = !isOn
    ? "Automatic background checking is currently OFF. Cached catalogue data remains usable for SGP4 predictions until manual or scheduled refresh runs."
    : fetchNewerThanUpdate && staleCount > 0
      ? "The scheduler checked upstream providers recently, but upstream orbital epochs stayed the same or remain 24h old or more. SANJAYA keeps download time separate from orbital element age."
      : "The scheduler automatically polls CelesTrak at most once every 2 hours (7200s policy) and commits new orbital versions to SQLite whenever upstream epochs actually change.";

  const lease = sched.leader_lease || {};
  const intervalLabel = sched.refresh_interval_seconds
    ? `${Math.round(Number(sched.refresh_interval_seconds))}s (CelesTrak min ${sched.celestrak_min_interval_seconds ?? 7200}s)`
    : `CelesTrak min ${sched.celestrak_min_interval_seconds ?? 7200}s`;

  return `
    <div class="live-scheduler-card">
      <div class="live-sched-head">
        <div class="live-sched-badges">
          <span class="live-pill ${isOn ? "fresh" : "danger"}">Automatic refresh: ${isOn ? "ON" : "OFF"}</span>
          <span class="live-pill ${escapeHtml(healthTone)}">Scheduler health: ${escapeHtml(healthLabel)}</span>
          <span class="live-pill normal">Job state: ${escapeHtml(jobStatus)}</span>
        </div>
        <small class="muted">Policy interval: ${escapeHtml(intervalLabel)}</small>
      </div>
      <p class="live-sched-explain">${escapeHtml(plainExplain)}</p>
      <div class="live-sched-grid">
        <div class="live-sched-item">
          <span class="live-stat-label">Last Successful HTTP Fetch</span>
          <strong>${escapeHtml(_formatUtcShort(fetchIso))}</strong>
        </div>
        <div class="live-sched-item">
          <span class="live-stat-label">Last Actual Element Update</span>
          <strong>${escapeHtml(updateIso ? _formatUtcShort(updateIso) : "No new epochs committed yet")}</strong>
        </div>
        <div class="live-sched-item">
          <span class="live-stat-label">Next Scheduled Check</span>
          <strong>${escapeHtml(_formatUtcShort(sched.next_scheduled_check))}</strong>
        </div>
        <div class="live-sched-item">
          <span class="live-stat-label">Latest Orbital Epoch</span>
          <strong>${escapeHtml(_formatUtcShort(sched.newest_orbital_epoch))}</strong>
        </div>
        <div class="live-sched-item">
          <span class="live-stat-label">Provider Status</span>
          <strong>${escapeHtml(provSummary)}</strong>
        </div>
        <div class="live-sched-item">
          <span class="live-stat-label">Last Refresh Counts</span>
          <strong>+${escapeHtml(counts.updated ?? 0)} updated · ${escapeHtml(counts.validated ?? 0)}/${escapeHtml(counts.received ?? 0)} valid · ${escapeHtml(counts.preserved ?? 0)} LKG</strong>
        </div>
        <div class="live-sched-item">
          <span class="live-stat-label">Freshness Distribution</span>
          <strong>${escapeHtml(distLine)}</strong>
        </div>
      </div>
      <details class="live-scheduler-tech">
        <summary>Technical Scheduler Telemetry (Worker Lease, Backoff &amp; Cooldown)</summary>
        <dl class="live-sched-tech-kv">
          <div><dt>Worker ID</dt><dd>${escapeHtml(sched.worker_id || "—")}</dd></div>
          <div><dt>Leader Lease</dt><dd>${escapeHtml(lease.owner_id ? `${lease.owner_id} (${lease.active ? "active" : "expired"}) until ${_formatUtcShort(lease.expires_at)}` : "None active")}</dd></div>
          <div><dt>Last Scheduled Check</dt><dd>${escapeHtml(_formatUtcShort(sched.last_scheduled_check))}</dd></div>
          <div><dt>Last Refresh Attempt</dt><dd>${escapeHtml(_formatUtcShort(sched.last_refresh_attempt))}</dd></div>
          <div><dt>Consecutive Failures</dt><dd>${escapeHtml(failures)}</dd></div>
          <div><dt>Cooldown / Backoff</dt><dd>${escapeHtml(cd.active ? `Active until ${_formatUtcShort(cd.until)} (${cd.remaining_seconds ?? "?"}s)` : "None")}</dd></div>
          <div><dt>Last Error</dt><dd>${escapeHtml(sched.last_error || "None")}</dd></div>
        </dl>
      </details>
    </div>`;
}

export function renderProvidersHtml(providers = []) {
  if (!providers.length) {
    return '<div class="rt-empty-msg">No providers registered.</div>';
  }
  return providers.map((p) => {
    const tone = providerHealthToneClass(p.health_state);
    const meta = p.meta || {};
    const errText = p.last_error ? `<div class="live-prov-err">${escapeHtml(p.last_error)}</div>` : "";
    return `
      <article class="live-provider-card tone-${escapeHtml(tone)}">
        <div class="live-prov-head">
          <strong>${escapeHtml(p.display_name || p.provider_id)}</strong>
          <span class="live-pill ${escapeHtml(tone)}">${escapeHtml(p.health_state || "UNKNOWN")}</span>
        </div>
        <dl class="live-prov-kv">
          <div><dt>Configured</dt><dd>${p.configured ? "Yes" : "No (optional)"}</dd></div>
          <div><dt>Min Interval</dt><dd>${meta.min_interval_seconds ? `${meta.min_interval_seconds}s` : "—"}</dd></div>
          <div><dt>Circuit</dt><dd>${escapeHtml(p.circuit_state || "CLOSED")} (${p.consecutive_failures ?? 0} fails)</dd></div>
          <div><dt>Last Success</dt><dd>${p.last_success_at ? escapeHtml(String(p.last_success_at).slice(0, 19).replace("T", " ")) : "—"}</dd></div>
          <div><dt>HTTP / Records</dt><dd>${p.last_http_status ?? "—"} · ${p.records_last_fetched ?? 0} rec</dd></div>
        </dl>
        ${errText}
      </article>`;
  }).join("");
}

export function formatAvailabilityLabel(availabilityStatus) {
  const raw = String(availabilityStatus || "OK").trim().toUpperCase();
  const labels = {
    OK: "Available",
    STALE_BUT_USABLE: "Stale (usable)",
    SOURCE_UNAVAILABLE: "Source unavailable",
    FETCH_FAILED: "Fetch failed",
    VALIDATION_FAILED: "Validation failed",
    NO_VALID_RECORD: "No valid record",
  };
  return labels[raw] || raw.toLowerCase().replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());
}

export function renderSatelliteTableRowsHtml(items = []) {
  if (!items.length) {
    return '<tr><td colspan="9" class="rt-empty-cell">No satellites match current filter criteria.</td></tr>';
  }
  return items.map((item) => {
    const tone = freshnessToneClass(item.freshness_status, item.availability_status);
    const pubText = item.published_at ? String(item.published_at).slice(0, 16).replace("T", " ") : "Not supplied";
    const conflictTag = item.reconciliation_conflict ? ' <span class="live-pill stale" title="Multi-source element conflict flagged without blending">CONFLICT</span>' : "";
    const staleWarnTag = item.newly_fetched_but_stale_epoch ? ' <span class="live-pill aging" title="Fetched recently but orbital epoch is stale">OLD EPOCH</span>' : "";
    const rawAvail = item.availability_status || "OK";
    return `
      <tr data-norad="${escapeHtml(item.norad_cat_id)}">
        <td><strong>${escapeHtml(item.norad_cat_id)}</strong></td>
        <td>
          <div class="live-sat-name">${escapeHtml(item.object_name || "UNKNOWN")}${conflictTag}${staleWarnTag}</div>
          <small class="muted">${escapeHtml(item.object_id || "—")} · v${escapeHtml(item.element_version ?? 1)}</small>
        </td>
        <td>${escapeHtml(item.source_provider || "cached")}</td>
        <td>${item.epoch ? escapeHtml(String(item.epoch).slice(0, 19).replace("T", " ")) : "—"}</td>
        <td><span class="live-pill ${escapeHtml(tone)}">${escapeHtml(item.freshness_status)} (${escapeHtml(formatAgeBadge(item.epoch_age_hours, item.epoch_age_human))})</span></td>
        <td>${item.fetch_age_hours != null ? escapeHtml(formatAgeBadge(item.fetch_age_hours, item.fetch_age_human)) : "—"}</td>
        <td>${escapeHtml(pubText)}</td>
        <td><span class="live-avail" title="${escapeHtml(rawAvail)}">${escapeHtml(formatAvailabilityLabel(rawAvail))}</span></td>
        <td class="live-row-actions">
          <button class="rt-btn secondary live-history-btn" type="button" data-norad="${escapeHtml(item.norad_cat_id)}">History</button>
          <button class="rt-btn secondary live-refresh-one-btn" type="button" data-norad="${escapeHtml(item.norad_cat_id)}">↻</button>
        </td>
      </tr>`;
  }).join("");
}

export function renderSatelliteHistoryHtml(noradId, history = []) {
  if (!history.length) {
    return `<div class="rt-empty-msg">No element version history stored for NORAD ${escapeHtml(noradId)}.</div>`;
  }
  const rows = history.map((h) => `
    <tr>
      <td><strong>v${escapeHtml(h.version_number)}</strong></td>
      <td>${escapeHtml(h.source_provider)} (${escapeHtml(h.element_format)})</td>
      <td>${escapeHtml(String(h.epoch || "").slice(0, 19).replace("T", " "))}</td>
      <td>${escapeHtml(String(h.fetched_at || "").slice(0, 19).replace("T", " "))}</td>
      <td><code>${escapeHtml(String(h.content_checksum || "").slice(0, 12))}</code></td>
      <td>${Number.isFinite(Number(h.mean_motion)) ? Number(h.mean_motion).toFixed(5) : "—"} / ${Number.isFinite(Number(h.inclination)) ? Number(h.inclination).toFixed(2) : "—"}°</td>
      <td>${h.reconciliation_conflict || h.tle_omm_conflict ? '<span class="live-pill stale">CONFLICT</span>' : '<span class="live-pill fresh">CLEAN</span>'}</td>
    </tr>`).join("");
  return `
    <div class="live-history-head">
      <strong>Element Version History — NORAD ${escapeHtml(noradId)}</strong>
      <small>${history.length} immutable version(s) retained</small>
    </div>
    <table class="rt-table">
      <thead>
        <tr><th>Ver</th><th>Source / Fmt</th><th>Epoch (UTC)</th><th>Fetched (UTC)</th><th>SHA-256</th><th>n / i</th><th>Checks</th></tr>
      </thead>
      <tbody>${rows}</tbody>
    </table>`;
}

export function renderJobsTableRowsHtml(jobs = []) {
  if (!jobs.length) {
    return '<tr><td colspan="6" class="rt-empty-cell">No ingestion jobs recorded yet.</td></tr>';
  }
  return jobs.map((j) => {
    const tone = j.status === "SUCCEEDED" || j.status === "SUCCEEDED_NOT_MODIFIED"
      ? "fresh"
      : j.status === "PARTIAL_SUCCESS" || j.status === "SKIPPED_LOCKED" || j.status === "SKIPPED_POLICY"
        ? "aging"
        : j.status === "RUNNING"
          ? "normal"
          : "danger";
    const statusLabel = j.status === "SKIPPED_POLICY"
      ? "POLICY PAUSED"
      : j.status === "SKIPPED_LOCKED"
        ? "LOCKED (BUSY)"
        : j.status;
    return `
      <tr>
        <td><code>${escapeHtml(j.job_id)}</code></td>
        <td>${escapeHtml(j.trigger_source)} · ${escapeHtml(j.target)}</td>
        <td><span class="live-pill ${escapeHtml(tone)}" title="${escapeHtml(j.status)}">${escapeHtml(statusLabel)}</span></td>
        <td>${j.valid_count}/${j.fetched_count} (inv ${j.invalid_count})</td>
        <td>+${j.updated_count} / LKG ${j.preserved_count}</td>
        <td>${j.started_at ? escapeHtml(String(j.started_at).slice(0, 19).replace("T", " ")) : "—"}</td>
      </tr>`;
  }).join("");
}

export function summarizeRefreshOutcome(refreshRes = {}, statusPayload = null) {
  const status = String(refreshRes?.status || "UNKNOWN").toUpperCase();
  const received = Number(refreshRes?.received_count ?? refreshRes?.fetched_count ?? refreshRes?.valid_count ?? 0);
  const valid = Number(refreshRes?.valid_count ?? 0);
  const updated = Number(refreshRes?.updated_count ?? 0);
  const preserved = Number(refreshRes?.preserved_count ?? 0);
  const summary = statusPayload?.summary || {};
  const counts = summary.counts || refreshRes?.freshness?.strict_precision_counts || refreshRes?.freshness?.object_freshness_counts || {};
  const latestFetch = summary.latest_fetch_at || refreshRes?.latest_fetch_at || refreshRes?.freshness?.last_provider_retrieval_utc || null;
  const newestEpoch = summary.epoch_range?.latest || refreshRes?.newest_epoch || refreshRes?.freshness?.orbital_element_epoch?.latest || null;

  const countsStr = `rec ${received}, valid ${valid}, updated ${updated}, preserved ${preserved}`;
  const timeStr = `fetch ${latestFetch ? String(latestFetch).slice(0, 19).replace("T", " ") + " UTC" : "—"} · newest epoch ${newestEpoch ? String(newestEpoch).slice(0, 19).replace("T", " ") + " UTC" : "—"}`;
  const distStr = counts.fresh != null
    ? ` · dist (<24h ${counts.fresh}, 24-48h ${counts.aging ?? 0}, >=48h ${counts.stale ?? 0}, unk ${counts.unknown ?? 0})`
    : "";

  if (status === "ACCEPTED_ASYNC" || status === "RUNNING") {
    return {
      tone: "normal",
      updatedElements: false,
      message: `Job ${refreshRes?.job_id || "pending"} accepted (${status}) — polling canonical store until completion…`,
    };
  }
  if (status === "FAILED_PRESERVED_LKG" || status === "ERROR") {
    return {
      tone: "danger",
      updatedElements: false,
      message: `Job ${refreshRes?.job_id || ""} ${status}: ${refreshRes?.reason || refreshRes?.error || "provider failed"} (${countsStr}) · LKG retained.`,
    };
  }
  if (status === "SKIPPED_POLICY") {
    const nextUtc = refreshRes?.next_eligible_refresh_utc || null;
    const nextStr = nextUtc
      ? ` · next eligible ${String(nextUtc).slice(0, 19).replace("T", " ")} UTC`
      : "";
    return {
      tone: "aging",
      updatedElements: false,
      message: `Job ${refreshRes?.job_id || ""} SKIPPED_POLICY: upstream refresh rate-limited${nextStr} · ${refreshRes?.reason || "2-hour CelesTrak interval active"} · ${timeStr}${distStr}`,
    };
  }
  if (status === "SKIPPED_LOCKED") {
    return {
      tone: "aging",
      updatedElements: false,
      message: `Job ${refreshRes?.job_id || ""} SKIPPED_LOCKED: another ingestion job is already running or holding the lease · ${timeStr}${distStr}`,
    };
  }
  if (updated <= 0) {
    return {
      tone: "aging",
      updatedElements: false,
      message: `HTTP fetch ${status}, but 0 orbital elements updated (${countsStr}) · ${timeStr}${distStr}`,
    };
  }
  const hasOnlyOldEpochs = Number(counts.fresh ?? 0) === 0 && Number(counts.stale ?? 0) > 0;
  return {
    tone: hasOnlyOldEpochs ? "aging" : "fresh",
    updatedElements: true,
    message: `Job ${refreshRes?.job_id || ""} ${status} (${countsStr}) · ${timeStr}${distStr}${hasOnlyOldEpochs ? " · Note: downloaded recently, epochs 24h old or more" : ""}`,
  };
}

export class LiveCatalogueMonitor {
  constructor({ onCatalogueSynchronized = null } = {}) {
    this.onCatalogueSynchronized = onCatalogueSynchronized;
    this.backendAvailable = false;
    this.selectedNorad = null;
    this.filters = {
      freshness: "ALL",
      provider: "",
      query: "",
      sort_by: "epoch_age",
      sort_dir: "desc",
    };
    this._bound = false;
  }

  setBackendAvailable(flag) {
    this.backendAvailable = Boolean(flag);
  }

  bindEvents() {
    if (this._bound) return;
    this._bound = true;

    const searchEl = document.querySelector("#live-sat-search");
    searchEl?.addEventListener("input", () => {
      this.filters.query = searchEl.value.trim();
      this.refreshSatellites();
    });

    const freshEl = document.querySelector("#live-freshness-filter");
    freshEl?.addEventListener("change", () => {
      this.filters.freshness = freshEl.value;
      this.refreshSatellites();
    });

    const provEl = document.querySelector("#live-provider-filter");
    provEl?.addEventListener("change", () => {
      this.filters.provider = provEl.value;
      this.refreshSatellites();
    });

    const sortEl = document.querySelector("#live-sort-by");
    sortEl?.addEventListener("change", () => {
      this.filters.sort_by = sortEl.value;
      this.refreshSatellites();
    });

    document.querySelector("#live-refresh-catalogue-btn")?.addEventListener("click", () => {
      this.triggerRefresh();
    });

    document.querySelector("#live-refresh-group-btn")?.addEventListener("click", () => {
      const grp = document.querySelector("#live-group-select")?.value;
      if (grp) this.triggerGroupRefresh(grp);
    });

    document.querySelector("#live-run-benchmark-btn")?.addEventListener("click", () => {
      this.runMockBenchmark();
    });

    document.querySelector("#live-sat-body")?.addEventListener("click", (evt) => {
      const histBtn = evt.target.closest(".live-history-btn");
      if (histBtn) {
        this.loadHistory(Number(histBtn.dataset.norad));
        return;
      }
      const refBtn = evt.target.closest(".live-refresh-one-btn");
      if (refBtn) {
        this.triggerSatelliteRefresh(Number(refBtn.dataset.norad));
      }
    });
  }

  onViewActivated() {
    this.bindEvents();
    this.refreshAll();
  }

  async _readJson(url, options = {}) {
    const resp = await fetch(url, { cache: "no-store", ...options });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(data.error || data.reason || `HTTP ${resp.status}`);
    }
    return data;
  }

  setActionFeedback(message, tone = "normal") {
    const el = document.querySelector("#live-action-feedback");
    if (!el) return;
    el.hidden = false;
    el.className = `live-feedback tone-${tone}`;
    el.textContent = message;
  }

  async refreshAll() {
    if (!this.backendAvailable) {
      this.setActionFeedback("Static mode active: start `python -m backend.main` for live SQLite version tracking, background polling, and API diagnostics.", "aging");
      return;
    }
    await Promise.all([
      this.refreshStatus(),
      this.refreshSatellites(),
      this.refreshJobs(),
    ]);
  }

  async refreshStatus() {
    if (!this.backendAvailable) return null;
    try {
      const status = await this._readJson("/api/catalogue/status");
      const schedEl = document.querySelector("#live-scheduler-body");
      if (schedEl) schedEl.innerHTML = renderSchedulerMonitorHtml(status);

      const cardsEl = document.querySelector("#live-overview-cards");
      if (cardsEl) cardsEl.innerHTML = renderOverviewCardsHtml(status);

      const provEl = document.querySelector("#live-provider-cards");
      if (provEl) provEl.innerHTML = renderProvidersHtml(status.providers || []);

      const bannerEl = document.querySelector("#live-stale-banner");
      const alert = computeStaleAlertState(status);
      if (bannerEl) {
        bannerEl.hidden = false;
        bannerEl.className = `live-stale-banner tone-${alert.severity}`;
        bannerEl.innerHTML = `<strong>${escapeHtml(alert.title)}</strong><p>${escapeHtml(alert.detail)}</p>`;
      }
      return status;
    } catch (err) {
      this.setActionFeedback(`Failed to load catalogue status: ${err.message}`, "danger");
      return null;
    }
  }

  async refreshSatellites() {
    if (!this.backendAvailable) return;
    try {
      const qs = new URLSearchParams({
        freshness: this.filters.freshness,
        provider: this.filters.provider,
        q: this.filters.query,
        sort_by: this.filters.sort_by,
        sort_dir: this.filters.sort_dir,
        limit: "100",
      });
      const res = await this._readJson(`/api/catalogue/satellites?${qs.toString()}`);
      const bodyEl = document.querySelector("#live-sat-body");
      if (bodyEl) bodyEl.innerHTML = renderSatelliteTableRowsHtml(res.items || []);
      const countEl = document.querySelector("#live-sat-match-count");
      if (countEl) countEl.textContent = `${res.items?.length ?? 0} shown of ${res.total ?? 0}`;
    } catch (err) {
      this.setActionFeedback(`Failed to filter satellites: ${err.message}`, "danger");
    }
  }

  async refreshJobs() {
    if (!this.backendAvailable) return;
    try {
      const res = await this._readJson("/api/catalogue/jobs?limit=20");
      const bodyEl = document.querySelector("#live-jobs-body");
      if (bodyEl) bodyEl.innerHTML = renderJobsTableRowsHtml(res.jobs || []);
    } catch (err) {
      this.setActionFeedback(`Failed to load ingestion jobs: ${err.message}`, "danger");
    }
  }

  async loadHistory(noradId) {
    if (!this.backendAvailable || !noradId) return;
    this.selectedNorad = noradId;
    const drawerEl = document.querySelector("#live-history-drawer");
    if (drawerEl) {
      drawerEl.hidden = false;
      drawerEl.innerHTML = `<div class="rt-chart-skeleton" aria-busy="true">Loading element version history for NORAD ${escapeHtml(noradId)}…</div>`;
    }
    try {
      const res = await this._readJson(`/api/catalogue/satellites/${encodeURIComponent(noradId)}/history`);
      if (drawerEl) {
        drawerEl.hidden = false;
        drawerEl.innerHTML = renderSatelliteHistoryHtml(noradId, res.history || []);
      }
    } catch (err) {
      if (drawerEl) drawerEl.hidden = true;
      this.setActionFeedback(`Failed to load history for NORAD ${noradId}: ${err.message}`, "danger");
    }
  }

  async _waitForAsyncCompletion(maxWaitMs = 10000) {
    const start = Date.now();
    while (Date.now() - start < maxWaitMs) {
      await new Promise((r) => setTimeout(r, 350));
      try {
        const jobsRes = await this._readJson("/api/catalogue/jobs?limit=5");
        const activeCount = Object.keys(jobsRes.active_jobs || {}).length;
        if (activeCount === 0 && jobsRes.jobs?.length) {
          return jobsRes.jobs[0];
        }
      } catch {
        break;
      }
    }
    return null;
  }

  async _syncAfterRefreshResult(res) {
    let finalRes = res;
    if (res?.status === "ACCEPTED_ASYNC") {
      const initialOutcome = summarizeRefreshOutcome(res, null);
      this.setActionFeedback(initialOutcome.message, initialOutcome.tone);
      const completedJob = await this._waitForAsyncCompletion();
      if (completedJob) {
        finalRes = {
          ...res,
          job_id: completedJob.job_id,
          status: completedJob.status,
          fetched_count: completedJob.fetched_count,
          valid_count: completedJob.valid_count,
          updated_count: completedJob.updated_count,
          preserved_count: completedJob.preserved_count,
          error: completedJob.error,
        };
      }
    }
    const [statusPayload] = await Promise.all([
      this.refreshStatus(),
      this.refreshSatellites(),
      this.refreshJobs(),
    ]);
    const outcome = summarizeRefreshOutcome(finalRes, statusPayload);
    this.setActionFeedback(outcome.message, outcome.tone);
    const screeningUpdated = Boolean(
      res?.conjunction_screening?.updated || finalRes?.conjunction_screening?.updated
    );
    if ((outcome.updatedElements || screeningUpdated) && typeof this.onCatalogueSynchronized === "function") {
      await this.onCatalogueSynchronized();
    }
    return outcome;
  }

  async triggerRefresh() {
    if (!this.backendAvailable) return;
    this.setActionFeedback("Starting non-blocking catalogue refresh (respecting provider rate-limit intervals)…", "normal");
    try {
      const res = await this._readJson("/api/catalogue/refresh", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ async: true }),
      });
      await this._syncAfterRefreshResult(res);
    } catch (err) {
      this.setActionFeedback(`Refresh failed (LKG retained): ${err.message}`, "danger");
      this.refreshJobs();
    }
  }

  async triggerGroupRefresh(group) {
    if (!this.backendAvailable) return;
    this.setActionFeedback(`Triggering refresh for group '${group}'…`, "normal");
    try {
      const res = await this._readJson("/api/catalogue/refresh-group", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ group }),
      });
      await this._syncAfterRefreshResult(res);
    } catch (err) {
      this.setActionFeedback(`Group '${group}' refresh failed: ${err.message}`, "danger");
      await this.refreshJobs();
    }
  }

  async triggerSatelliteRefresh(noradId) {
    if (!this.backendAvailable || !noradId) return;
    this.setActionFeedback(`Checking provider update for NORAD ${noradId}…`, "normal");
    try {
      const res = await this._readJson(`/api/catalogue/refresh/${encodeURIComponent(noradId)}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      await this._syncAfterRefreshResult(res);
      if (this.selectedNorad === noradId) {
        await this.loadHistory(noradId);
      }
    } catch (err) {
      this.setActionFeedback(`NORAD ${noradId} refresh notice: ${err.message}`, "aging");
    }
  }

  async runMockBenchmark() {
    if (!this.backendAvailable) return;
    this.setActionFeedback("Running deterministic 15-scenario mock-provider benchmark…", "normal");
    try {
      const res = await this._readJson("/api/catalogue/benchmark", { method: "POST", body: "{}" });
      const benchEl = document.querySelector("#live-benchmark-box");
      if (benchEl) {
        const items = (res.scenarios || []).map((s) => `
          <li>
            <span class="live-pill ${s.passed ? "fresh" : "danger"}">${s.passed ? "PASS" : "FAIL"}</span>
            <strong>#${s.scenario_id} ${escapeHtml(s.name)}</strong>
            <small>${s.duration_ms} ms</small>
          </li>`).join("");
        benchEl.hidden = false;
        benchEl.innerHTML = `
          <div class="live-bench-head">
            <strong>15-Scenario Benchmark (EVALUATION / SIMULATED_MOCK_PROVIDERS — 0 network calls)</strong>
            <span class="live-pill ${res.all_passed ? "fresh" : "danger"}">${res.passed_count}/${res.total_scenarios} PASSED (${res.total_duration_ms} ms)</span>
          </div>
          <ul class="live-bench-list">${items}</ul>`;
      }
      this.setActionFeedback(`Mock benchmark complete: ${res.passed_count}/${res.total_scenarios} passed.`, res.all_passed ? "fresh" : "danger");
    } catch (err) {
      this.setActionFeedback(`Benchmark failed: ${err.message}`, "danger");
    }
  }
}
