import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

import {
  describeEventContext,
  describeScreeningScope,
  normalizeObjectIdentity,
  renderConjunctionPairCellHtml,
  renderEventIdentityHtml,
} from "../frontend/js/dashboard.js";

const metadata = {
  screening_scope: "FULL_CATALOGUE",
  objects_screened: 2120,
  window_start_utc: "2026-12-07T17:00:00Z",
  window_end_utc: "2026-12-07T21:00:00Z",
  event_count: 329,
  co_flying_filtered_count: 59,
};

test("screening scope states objects, window, slow pairs and the display limit", () => {
  const text = describeScreeningScope(metadata, 100, Date.parse("2026-12-07T18:00:00Z"));
  assert.match(text, /2120 objects/);
  assert.match(text, /2026-12-07 17:00 to 2026-12-07 21:00 UTC/);
  assert.match(text, /Showing the closest 100 of 329/);
  assert.match(text, /59 slow pairs .* not listed/);
  assert.doesNotMatch(text, /window has passed/);
});

test("screening scope says when the window is already in the past", () => {
  assert.match(describeScreeningScope(metadata, 100, Date.parse("2026-12-09T00:00:00Z")), /window has passed/);
});

test("screening scope does not invent a scope for older event files", () => {
  assert.equal(describeScreeningScope({}, 0, 0), "Screening scope not recorded in this event file.");
});

test("only the replay pair is offered for retasking, and edge minima are flagged", () => {
  const other = describeEventContext({ retasking_supported: false, tca_at_window_edge: true });
  assert.equal(other.retaskingSupported, false);
  assert.match(other.note, /edge of the screening window/);
  assert.match(other.note, /No retasking replay exists for this pair/);

  const demo = describeEventContext({ retasking_supported: true, tca_at_window_edge: false });
  assert.equal(demo.retaskingSupported, true);
  assert.match(demo.note, /fixed replay/);
  assert.doesNotMatch(demo.note, /edge/);
});

test("conjunction panel has a place for the scope line and explains slow pairs", () => {
  const html = fs.readFileSync(path.resolve("frontend/index.html"), "utf8");
  assert.match(html, /id="events-scope"/);
  assert.match(html, /id="event-context"/);
  assert.match(html, /id="event-objects-identity"/);
  assert.match(html, /below 1 km\/s/);
});

test("identical object names render distinctly with NORAD and COSPAR identifiers", () => {
  const identicalNameEvent = {
    object_a: {
      object_name: "FENGYUN 1C DEB",
      norad_cat_id: 30336,
      object_id: "1999-025AAX",
    },
    object_b: {
      object_name: "FENGYUN 1C DEB",
      norad_cat_id: 31155,
      object_id: "1999-025BHH",
    },
  };

  const rowHtml = renderConjunctionPairCellHtml(identicalNameEvent);
  assert.equal((rowHtml.match(/FENGYUN 1C DEB/g) || []).length, 2);
  assert.match(rowHtml, /NORAD 30336/);
  assert.match(rowHtml, /COSPAR 1999-025AAX/);
  assert.match(rowHtml, /NORAD 31155/);
  assert.match(rowHtml, /COSPAR 1999-025BHH/);

  const detailHtml = renderEventIdentityHtml(identicalNameEvent);
  assert.match(detailHtml, /OBJECT A/);
  assert.match(detailHtml, /OBJECT B/);
  assert.match(detailHtml, /NORAD 30336/);
  assert.match(detailHtml, /COSPAR 1999-025AAX/);
  assert.match(detailHtml, /NORAD 31155/);
  assert.match(detailHtml, /COSPAR 1999-025BHH/);
});

test("missing identifiers fall back to 'Not available' without fabrication and escape HTML", () => {
  const missing = normalizeObjectIdentity({ OBJECT_NAME: "DEB <SAT>", NORAD_CAT_ID: null, OBJECT_ID: "  " });
  assert.equal(missing.name, "DEB <SAT>");
  assert.equal(missing.norad, "Not available");
  assert.equal(missing.objectId, "Not available");

  const rowHtml = renderConjunctionPairCellHtml({
    object_a: { object_name: "FENGYUN 1C <DEB>", norad_cat_id: 30336, object_id: "" },
    object_b: { object_name: "", norad_cat_id: undefined, object_id: null },
  });
  assert.match(rowHtml, /FENGYUN 1C &lt;DEB&gt;/);
  assert.match(rowHtml, /NORAD 30336 · COSPAR Not available/);
  assert.match(rowHtml, /NORAD Not available · COSPAR Not available/);
});
