import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describeSensorPick, formatMeasurement } from "../frontend/js/retasking_helpers.js";

const replay = JSON.parse(readFileSync(new URL("../frontend/guided/replay.json", import.meta.url), "utf-8"));
const { states, observations } = replay.api;

test("the panel names the sensor and object the recording then executed", () => {
  observations.forEach((result, i) => {
    const pick = describeSensorPick(states[i]);
    assert.equal(pick.sensorType, result.observation.sensor_type);
    assert.equal(pick.norad, result.observation.norad_id);
  });
  assert.deepEqual(new Set(observations.map((r) => r.observation.sensor_type)), new Set(["radar", "lidar"]));
});

test("the reason names a sensor that cannot observe, and nothing is picked when spent", () => {
  assert.match(describeSensorPick(states[0]).why, /Optical cannot observe now \(below elevation mask\)/);
  const done = describeSensorPick(states.at(-1));
  assert.equal(done.sensor, null);
  assert.equal(done.status, "none");
  assert.equal(done.title, "Observation budget used");
});

test("measurements are written in the sensor's own units", () => {
  assert.equal(formatMeasurement({ sensor_type: "lidar" }, [1832.5]), "1832.500 km");
  assert.equal(formatMeasurement({ sensor_type: "radar" }, [1832.5, -6.33142]), "1832.500 km · -6.3314 km/s");
  assert.equal(formatMeasurement({ sensor_type: "optical" }, [Math.PI, Math.PI / 4]), "az 180.0000° · el 45.0000°");
});

test("a missing choice is named as a state, never as None", () => {
  assert.equal(describeSensorPick(null).status, "calculating");
  const old = structuredClone(states[0]);
  delete old.next_recommendation.selected_sensor;
  assert.equal(describeSensorPick(old).status, "unavailable");
  assert.match(describeSensorPick(old).title, /refresh required/);
  const blind = structuredClone(states[0]);
  Object.assign(blind.next_recommendation, { can_observe: false, visibility_available: false, reason: "Nothing in view." });
  assert.deepEqual([describeSensorPick(blind).status, describeSensorPick(blind).title], ["none", "No eligible sensor"]);
});
