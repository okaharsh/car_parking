import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

import {
  computeStaleAlertState,
  formatAgeBadge,
  freshnessToneClass,
  providerHealthToneClass,
  renderJobsTableRowsHtml,
  renderOverviewCardsHtml,
  renderProvidersHtml,
  renderSatelliteHistoryHtml,
  renderSatelliteTableRowsHtml,
  renderSchedulerMonitorHtml,
  summarizeRefreshOutcome,
} from "../frontend/js/live_catalogue.js";

test("Phase 6 freshness tone and stale alert classification never conflates fetch age with epoch age", () => {
  assert.equal(freshnessToneClass("FRESH", "OK"), "fresh");
  assert.equal(freshnessToneClass("AGING", "OK"), "aging");
  assert.equal(freshnessToneClass("STALE", "STALE_BUT_USABLE"), "stale");
  assert.equal(freshnessToneClass("STALE", "SOURCE_UNAVAILABLE"), "danger");
  assert.equal(providerHealthToneClass("HEALTHY"), "fresh");
  assert.equal(providerHealthToneClass("NOT_CONFIGURED"), "muted");
  assert.equal(providerHealthToneClass("CIRCUIT_OPEN"), "danger");
  assert.equal(formatAgeBadge(30.5), "30.5h");
  assert.equal(formatAgeBadge(50.0), "2d 2.0h");

  const staleFetchAlert = computeStaleAlertState({
    summary: {
      total_records: 10,
      newly_fetched_stale_epoch_count: 10,
      counts: { fresh: 0, aging: 0, stale: 10, unknown: 0 },
    },
    providers: [{ provider_id: "celestrak", configured: true, health_state: "HEALTHY" }],
  });
  assert.equal(staleFetchAlert.visible, true);
  assert.equal(staleFetchAlert.severity, "stale");
  assert.match(staleFetchAlert.title, /STALE EPOCHS/i);

  const outageAlert = computeStaleAlertState({
    summary: { total_records: 5, counts: { fresh: 2, aging: 3, stale: 0, unknown: 0 } },
    providers: [{ provider_id: "celestrak", configured: true, health_state: "CIRCUIT_OPEN" }],
  });
  assert.equal(outageAlert.severity, "danger");
  assert.match(outageAlert.title, /SOURCE UNAVAILABLE/i);
});

test("Phase 6 Live Catalogue UI pure renderers cover Sections A-G and provenance flags", () => {
  const cardsHtml = renderOverviewCardsHtml({
    total_versions_stored: 120,
    summary: {
      total_records: 40,
      overall_freshness: "AGING",
      counts: { fresh: 15, aging: 20, stale: 5, unknown: 0 },
      min_fetch_age_hours: 0.25,
      latest_fetch_at: "2026-12-24T12:00:00Z",
      min_epoch_age_hours: 14.2,
      epoch_range: { latest: "2026-12-23T22:00:00Z" },
    },
  });
  assert.match(cardsHtml, /40/);
  assert.match(cardsHtml, /120 versions stored/);

  const provHtml = renderProvidersHtml([
    { provider_id: "celestrak", display_name: "CelesTrak GP", configured: true, health_state: "HEALTHY", circuit_state: "CLOSED", consecutive_failures: 0, records_last_fetched: 20, meta: { min_interval_seconds: 7200 } },
    { provider_id: "space-track", display_name: "Space-Track GP", configured: false, health_state: "NOT_CONFIGURED", circuit_state: "CLOSED", consecutive_failures: 0, records_last_fetched: 0, meta: { min_interval_seconds: 3600 } },
  ]);
  assert.match(provHtml, /CelesTrak GP/);
  assert.match(provHtml, /NOT_CONFIGURED/);

  const rowsHtml = renderSatelliteTableRowsHtml([
    {
      norad_cat_id: 25544,
      object_name: "ISS (ZARYA)",
      object_id: "1998-067A",
      element_version: 3,
      source_provider: "celestrak",
      epoch: "2026-12-23T12:00:00Z",
      epoch_age_hours: 30.0,
      fetch_age_hours: 0.1,
      published_at: null,
      freshness_status: "STALE",
      availability_status: "STALE_BUT_USABLE",
      reconciliation_conflict: true,
      newly_fetched_but_stale_epoch: true,
    },
  ]);
  assert.match(rowsHtml, /25544/);
  assert.match(rowsHtml, /CONFLICT/);
  assert.match(rowsHtml, /OLD EPOCH/);
  assert.match(rowsHtml, /Not supplied/);

  const histHtml = renderSatelliteHistoryHtml(25544, [
    { version_number: 2, source_provider: "celestrak", element_format: "OMM", epoch: "2026-12-24T00:00:00Z", fetched_at: "2026-12-24T01:00:00Z", content_checksum: "abcdef0123456789", mean_motion: 15.495, inclination: 51.64, reconciliation_conflict: false, tle_omm_conflict: false },
  ]);
  assert.match(histHtml, /v2/);
  assert.match(histHtml, /abcdef012345/);

  const jobsHtml = renderJobsTableRowsHtml([
    { job_id: "job-abc123", trigger_source: "manual", target: "catalogue", status: "PARTIAL_SUCCESS", fetched_count: 10, valid_count: 8, invalid_count: 2, updated_count: 6, preserved_count: 4, started_at: "2026-12-24T10:00:00Z" },
  ]);
  assert.match(jobsHtml, /PARTIAL_SUCCESS/);
  assert.match(jobsHtml, /job-abc123/);
});

test("index.html exposes Live Data view navigation and Live Catalogue Monitor containers", () => {
  const htmlPath = path.resolve(process.cwd(), "frontend/index.html");
  const html = fs.readFileSync(htmlPath, "utf8");
  for (const needle of [
    'data-view="live-data"',
    'id="live-data-workspace"',
    'id="live-stale-banner"',
    'id="live-overview-cards"',
    'id="live-sat-body"',
    'id="live-history-drawer"',
  ]) {
    assert.ok(html.includes(needle), `Missing ${needle} in frontend/index.html`);
  }
  for (const removed of [
    'id="live-provider-cards"',
    'id="live-scheduler-monitor"',
    'id="live-scheduler-body"',
    'id="live-jobs-body"',
    'id="live-run-benchmark-btn"',
    'id="live-benchmark-box"',
  ]) {
    assert.ok(!html.includes(removed), `Removed section ${removed} should not be in frontend/index.html`);
  }
});

test("summarizeRefreshOutcome distinguishes HTTP fetch from orbital element updates honestly", () => {
  const noUpdate = summarizeRefreshOutcome(
    { job_id: "job-1", status: "SUCCEEDED_NOT_MODIFIED", received_count: 100, valid_count: 100, updated_count: 0, preserved_count: 100 },
    { summary: { latest_fetch_at: "2026-12-24T18:00:00Z", epoch_range: { latest: "2026-12-23T12:00:00Z" }, counts: { fresh: 0, aging: 50, stale: 50, unknown: 0 } } }
  );
  assert.equal(noUpdate.updatedElements, false);
  assert.equal(noUpdate.tone, "aging");
  assert.match(noUpdate.message, /0 orbital elements updated/);

  const updatedOldEpoch = summarizeRefreshOutcome(
    { job_id: "job-2", status: "SUCCEEDED", received_count: 10, valid_count: 10, updated_count: 10, preserved_count: 0 },
    { summary: { latest_fetch_at: "2026-12-24T18:00:00Z", epoch_range: { latest: "2026-12-23T12:00:00Z" }, counts: { fresh: 0, aging: 4, stale: 6, unknown: 0 } } }
  );
  assert.equal(updatedOldEpoch.updatedElements, true);
  assert.equal(updatedOldEpoch.tone, "aging");
  assert.match(updatedOldEpoch.message, /updated 10/);

  const failed = summarizeRefreshOutcome({ job_id: "job-3", status: "FAILED_PRESERVED_LKG", error: "Upstream 503" });
  assert.equal(failed.updatedElements, false);
  assert.equal(failed.tone, "danger");
  assert.match(failed.message, /LKG retained/);
});

test("Phase 6.5 renderSchedulerMonitorHtml shows honest ON/OFF state, separates fetch from element update, and exposes technical details", () => {
  const onHtml = renderSchedulerMonitorHtml({
    scheduler: {
      scheduler_enabled: true,
      scheduler_running: true,
      worker_id: "worker-1",
      leader_lease: { owner_id: "worker-1", active: true, expires_at: "2026-12-25T12:03:00Z" },
      refresh_interval_seconds: 7200,
      celestrak_min_interval_seconds: 7200,
      last_scheduled_check: "2026-12-25T12:00:00Z",
      last_refresh_attempt: "2026-12-25T12:00:00Z",
      last_successful_fetch: "2026-12-25T12:00:00Z",
      last_successful_element_update: null,
      next_scheduled_check: "2026-12-25T14:00:00Z",
      current_job_status: "SUCCEEDED_NOT_MODIFIED",
      consecutive_failures: 0,
      current_cooldown: { active: false, until: null, reason: null, remaining_seconds: null },
      counts: { received: 100, validated: 100, updated: 0, preserved: 100 },
      newest_orbital_epoch: "2026-12-23T10:00:00Z",
      freshness_distribution: { fresh: 0, aging: 10, stale: 90, unknown: 0 },
      provider_health: [{ provider_id: "celestrak", display_name: "CelesTrak GP", configured: true, health_state: "HEALTHY" }],
    },
  });
  assert.match(onHtml, /Automatic refresh: ON/);
  assert.match(onHtml, /Scheduler health: HEALTHY/);
  assert.match(onHtml, /No new epochs committed yet/);
  assert.match(onHtml, /Fresh 0 · Aging 10 · Stale 90 · Unknown 0/);
  assert.match(onHtml, /worker-1/);
  assert.match(onHtml, /2026-12-25 14:00:00 UTC/);

  const offHtml = renderSchedulerMonitorHtml({
    scheduler: {
      scheduler_enabled: true,
      scheduler_running: false,
      current_job_status: "IDLE",
    },
  });
  assert.match(offHtml, /Automatic refresh: OFF/);
  assert.match(offHtml, /Scheduler health: NOT RUNNING/);
});
