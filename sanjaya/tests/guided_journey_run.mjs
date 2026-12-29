// Runs the guided demo's journey without a browser and records what the operator does and says.
import fs from "node:fs";
import path from "node:path";

import { journey } from "../frontend/js/guided_journey.js";

export const replay = JSON.parse(fs.readFileSync(path.resolve("frontend/guided/replay.json"), "utf8"));

export async function runJourney() {
  const beats = [];
  for (const { id, source, run } of journey(replay, { objects: 3114, events: 478 })) {
    const beat = { id, source, steps: [], said: [] };
    const record = (type) => async (...details) => { beat.steps.push([type, ...details]); };
    await run({
      say: async (text) => { beat.said.push(text); beat.steps.push(["say", text]); },
      look: record("look"),
      click: record("click"),
      type: record("type"),
      choose: record("choose"),
      view: record("view"),
      settled: record("settled"),
      wait: async () => {},
      heard: async () => {},
      until: async () => {},
      currentView: () => "retasking",
      addArchivedEncounter: () => {},
    });
    beats.push(beat);
  }
  return beats;
}
