import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

import { describeScreeningScope } from "../frontend/js/dashboard.js";
import {
  LiveCatalogueMonitor,
  renderJobsTableRowsHtml,
  summarizeRefreshOutcome,
} from "../frontend/js/live_catalogue.js";

async function loadAppSyncHelpers() {
  const appSrc = fs.readFileSync(path.resolve("frontend/js/app.js"), "utf8");
  const startIdx = appSrc.indexOf("export function setSystemStatusFeedback");
  const endIdx = appSrc.indexOf("async function readJson");
  assert.ok(startIdx >= 0 && endIdx > startIdx, "Expected manual/periodic sync helpers in app.js");
  const helperModuleSrc = appSrc.slice(startIdx, endIdx);
  return import(`data:text/javascript;charset=utf-8,${encodeURIComponent(helperModuleSrc)}`);
}

test("createManualRefreshHandler updates Conjunction Watch events when screening updates even without new elements", async () => {
  const prevDoc = globalThis.document;
  globalThis.document = { querySelector: () => null };
  try {
    const { createManualRefreshHandler } = await loadAppSyncHelpers();
    let setDataCalls = 0;
    let lastEvents = null;
    const freshState = {
      catalogue: [{ NORAD_CAT_ID: 25544, OBJECT_NAME: "ISS" }],
      positions: { results: [] },
      events: { metadata: { generation_timestamp: "2026-12-26T10:00:00Z", event_count: 1 }, events: [{ id: 1 }] },
      freshness: { freshness_state: "LIVE PROPAGATION", last_conjunction_screening_utc: "2026-12-26T10:00:00Z" },
    };
    const dashboard = {
      setData(cat, pos, ev) {
        setDataCalls += 1;
        lastEvents = ev;
      },
      setFreshness() {},
    };
    const handler = createManualRefreshHandler({
      readJson: async (url) => {
        if (url === "/api/refresh") {
          return {
            refreshed: false,
            elements_updated: false,
            http_fetch_succeeded: true,
            screening_executed: true,
            conjunction_screening: { updated: true, status: "CURRENT" },
            freshness: freshState.freshness,
          };
        }
        return freshState;
      },
      dashboard,
      globe: {},
      isBackendAvailable: () => true,
    });

    await handler();
    assert.equal(setDataCalls, 1);
    assert.equal(lastEvents.metadata.generation_timestamp, "2026-12-26T10:00:00Z");
  } finally {
    globalThis.document = prevDoc;
  }
});

test("periodic background sync refreshes full catalogue and conjunction events when scheduler screening timestamp changes", async () => {
  const { createPeriodicStateSyncHandler } = await loadAppSyncHelpers();
  assert.equal(typeof createPeriodicStateSyncHandler, "function");

  let fullReloads = 0;
  let positionsOnlyCalls = 0;
  let currentEvents = { metadata: { generation_timestamp: "2026-12-09T13:31:41Z" }, events: [] };
  const dashboard = {
    freshness: {
      last_conjunction_screening_utc: "2026-12-09T13:31:41Z",
      last_provider_retrieval_utc: "2026-12-09T13:30:00Z",
    },
    setData(cat, pos, ev) {
      fullReloads += 1;
      currentEvents = ev;
    },
    setFreshness(f) {
      this.freshness = f;
    },
    updatePositionsOnly(pos, f) {
      positionsOnlyCalls += 1;
      this.freshness = f;
    },
  };

  const sync = createPeriodicStateSyncHandler({
    readJson: async (url) => {
      if (url === "/api/positions") {
        return {
          server_utc: "2026-12-26T10:05:00Z",
          positions: { results: [] },
          freshness: {
            freshness_state: "LIVE PROPAGATION",
            last_conjunction_screening_utc: "2026-12-26T10:05:00Z",
            last_provider_retrieval_utc: "2026-12-26T10:04:50Z",
          },
        };
      }
      return {
        catalogue: [{ NORAD_CAT_ID: 30802 }],
        positions: { results: [] },
        events: { metadata: { generation_timestamp: "2026-12-26T10:05:00Z", event_count: 1 }, events: [{ miss_distance_km: 1.2 }] },
        freshness: {
          freshness_state: "LIVE PROPAGATION",
          last_conjunction_screening_utc: "2026-12-26T10:05:00Z",
          last_provider_retrieval_utc: "2026-12-26T10:04:50Z",
        },
      };
    },
    dashboard,
    globe: {},
  });

  await sync();
  assert.equal(fullReloads, 1);
  assert.equal(positionsOnlyCalls, 0);
  assert.equal(currentEvents.metadata.generation_timestamp, "2026-12-26T10:05:00Z");
});

test("LiveCatalogueMonitor invokes onCatalogueSynchronized when conjunction screening updates even on 0 new elements", async () => {
  const prevDoc = globalThis.document;
  globalThis.document = { querySelector: () => null };
  try {
    let synced = 0;
    const mon = new LiveCatalogueMonitor({
      onCatalogueSynchronized: async () => {
        synced += 1;
      },
    });
    mon.backendAvailable = true;
    mon._readJson = async () => ({ summary: {}, providers: [], jobs: [], items: [] });

    await mon._syncAfterRefreshResult({
      status: "SUCCEEDED_NOT_MODIFIED",
      updated_count: 0,
      conjunction_screening: { updated: true, status: "CURRENT" },
    });
    assert.equal(synced, 1);
  } finally {
    globalThis.document = prevDoc;
  }
});

test("describeScreeningScope warns clearly when screening snapshot does not match refreshed catalogue or last screening failed", () => {
  const metadata = {
    screening_scope: "FULL_CATALOGUE",
    objects_screened: 3114,
    window_start_utc: "2026-12-09T13:31:19Z",
    window_end_utc: "2026-12-09T17:31:19Z",
    event_count: 527,
    co_flying_filtered_count: 57,
  };
  const mismatched = describeScreeningScope(metadata, 100, Date.parse("2026-12-26T09:44:49Z"), {
    status: "STALE_CATALOGUE_MISMATCH",
    catalogue_matches_screening: false,
  });
  assert.match(mismatched, /window has passed/i);
  assert.match(mismatched, /prior catalogue/i);

  const failed = describeScreeningScope(metadata, 100, Date.parse("2026-12-26T09:44:49Z"), {
    status: "FAILED",
    last_error: "Solver failure",
    catalogue_matches_screening: false,
  });
  assert.match(failed, /screening failed/i);
});

test("createManualRefreshHandler surfaces SKIPPED_POLICY rate-limit with next eligible UTC and still reloads state when screening ran", async () => {
  const statusText = { textContent: "", title: "", className: "" };
  const statusDot = { className: "" };
  const refreshBtn = { disabled: false, textContent: "↻ Refresh", title: "" };
  const prevDoc = globalThis.document;
  globalThis.document = {
    querySelector: (s) => {
      if (s === "#system-status-text") return statusText;
      if (s === "#system-status-dot") return statusDot;
      if (s === "#refresh-data") return refreshBtn;
      return null;
    },
  };
  try {
    const { createManualRefreshHandler } = await loadAppSyncHelpers();
    let setDataCalls = 0;
    const handler = createManualRefreshHandler({
      readJson: async (url) => {
        if (url === "/api/refresh") {
          return {
            refreshed: false,
            elements_updated: false,
            http_fetch_succeeded: false,
            status: "SKIPPED_POLICY",
            job_id: "job-policy-1",
            next_eligible_refresh_utc: "2026-12-27T19:58:31Z",
            remaining_policy_seconds: 3600,
            screening_executed: true,
            conjunction_screening: { updated: true, status: "CURRENT" },
            reason: "Upstream refresh rate-limited by 2-hour CelesTrak policy",
          };
        }
        return {
          catalogue: [{ NORAD_CAT_ID: 25544 }],
          positions: { results: [] },
          events: { metadata: { generation_timestamp: "2026-12-27T18:58:31Z" }, events: [] },
          freshness: { freshness_state: "LIVE PROPAGATION" },
        };
      },
      dashboard: {
        setData() { setDataCalls += 1; },
        setFreshness() {},
      },
      globe: {},
      isBackendAvailable: () => true,
    });

    const out = await handler();
    assert.equal(out.policySkipped, true);
    assert.equal(out.screeningUpdated, true);
    assert.equal(setDataCalls, 1);
    assert.equal(statusText.textContent, "RATE-LIMITED (NEXT 19:58 UTC)");
    assert.match(statusText.title, /2026-12-27 19:58:31 UTC/);
    assert.match(statusText.title, /Local conjunction screening updated from LKG/);
  } finally {
    globalThis.document = prevDoc;
  }
});

test("Live Catalogue distinguishes SKIPPED_POLICY from SKIPPED_LOCKED", () => {
  const policySummary = summarizeRefreshOutcome({
    status: "SKIPPED_POLICY",
    job_id: "job-p",
    next_eligible_refresh_utc: "2026-12-27T19:58:31Z",
    reason: "2-hour CelesTrak interval active",
  });
  assert.match(policySummary.message, /SKIPPED_POLICY/);
  assert.match(policySummary.message, /rate-limited/i);
  assert.match(policySummary.message, /2026-12-27 19:58:31 UTC/);

  const lockedSummary = summarizeRefreshOutcome({
    status: "SKIPPED_LOCKED",
    job_id: "job-l",
  });
  assert.match(lockedSummary.message, /SKIPPED_LOCKED/);
  assert.match(lockedSummary.message, /already running/i);

  const rowsHtml = renderJobsTableRowsHtml([
    { job_id: "job-p", trigger_source: "manual", target: "all", status: "SKIPPED_POLICY", valid_count: 0, fetched_count: 0, invalid_count: 0, updated_count: 0, preserved_count: 3158, started_at: "2026-12-27T17:59:54Z" },
    { job_id: "job-l", trigger_source: "manual", target: "all", status: "SKIPPED_LOCKED", valid_count: 0, fetched_count: 0, invalid_count: 0, updated_count: 0, preserved_count: 3158, started_at: "2026-12-27T17:59:55Z" },
  ]);
  assert.match(rowsHtml, />POLICY PAUSED</);
  assert.match(rowsHtml, />LOCKED \(BUSY\)</);
});
