import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

import {
  EARTH_RADIUS_KM,
  KM_TO_SCENE,
  fixedKmToSceneCoords,
  geodeticToFixedCartesianKm,
  geodeticToFixedSceneCoords,
} from "../frontend/js/orbit_math.js";

function assertClose(actual, expected, tolerance = 1e-9, label = "value") {
  assert.ok(
    Math.abs(actual - expected) <= tolerance,
    `Expected ${label} (${actual}) to be within ${tolerance} of ${expected}`,
  );
}

test("geodeticToFixedCartesianKm and geodeticToFixedSceneCoords compute Almaty Observatory coordinates accurately", () => {
  const latDeg = 43.22;
  const lonDeg = 76.85;
  const altKm = 0.8;

  const fixedKm = geodeticToFixedCartesianKm(latDeg, lonDeg, altKm);
  assert.ok(fixedKm, "Expected non-null Cartesian coordinates for Almaty");

  const latRad = (latDeg * Math.PI) / 180;
  const lonRad = (lonDeg * Math.PI) / 180;
  const expectedRadiusKm = EARTH_RADIUS_KM + altKm;

  assertClose(fixedKm.x, expectedRadiusKm * Math.cos(latRad) * Math.cos(lonRad), 1e-9, "Almaty x km");
  assertClose(fixedKm.y, expectedRadiusKm * Math.cos(latRad) * Math.sin(lonRad), 1e-9, "Almaty y km");
  assertClose(fixedKm.z, expectedRadiusKm * Math.sin(latRad), 1e-9, "Almaty z km");
  assertClose(Math.hypot(fixedKm.x, fixedKm.y, fixedKm.z), expectedRadiusKm, 1e-9, "Almaty radius km");

  const scene = geodeticToFixedSceneCoords(latDeg, lonDeg, altKm);
  assert.ok(scene, "Expected non-null scene coordinates for Almaty");
  const expectedSceneFromFixed = fixedKmToSceneCoords(fixedKm);
  assertClose(scene.x, expectedSceneFromFixed.x, 1e-12, "Almaty scene x");
  assertClose(scene.y, expectedSceneFromFixed.y, 1e-12, "Almaty scene y");
  assertClose(scene.z, expectedSceneFromFixed.z, 1e-12, "Almaty scene z");
  assertClose(
    Math.hypot(scene.x, scene.y, scene.z),
    (EARTH_RADIUS_KM + altKm) * KM_TO_SCENE,
    1e-9,
    "Almaty scene radial magnitude",
  );
  // Almaty (43.22°N, 76.85°E) sits in the +X, +Y (north), -Z (east) octant of Y-up scene space.
  assert.ok(scene.x > 0 && scene.y > 0 && scene.z < 0);
});

test("geodetic conversion handles Equator/Prime Meridian, 90°E, and North/South Poles", () => {
  const eqKm = geodeticToFixedCartesianKm(0, 0);
  const eqScene = geodeticToFixedSceneCoords(0, 0);
  assertClose(eqKm.x, EARTH_RADIUS_KM, 1e-9, "Equator 0E km x");
  assertClose(eqKm.y, 0, 1e-9, "Equator 0E km y");
  assertClose(eqKm.z, 0, 1e-9, "Equator 0E km z");
  assertClose(eqScene.x, EARTH_RADIUS_KM * KM_TO_SCENE, 1e-9, "Equator 0E scene x");
  assertClose(eqScene.y, 0, 1e-9, "Equator 0E scene y");
  assertClose(eqScene.z, 0, 1e-9, "Equator 0E scene z");
  assertClose(Math.hypot(eqScene.x, eqScene.y, eqScene.z), EARTH_RADIUS_KM * KM_TO_SCENE, 1e-9);

  const east90Scene = geodeticToFixedSceneCoords(0, 90, 0);
  assertClose(east90Scene.x, 0, 1e-9, "Equator 90E scene x");
  assertClose(east90Scene.y, 0, 1e-9, "Equator 90E scene y");
  assertClose(east90Scene.z, -EARTH_RADIUS_KM * KM_TO_SCENE, 1e-9, "Equator 90E scene z");

  const northPoleKm = geodeticToFixedCartesianKm(90, 0, 0);
  const northPoleScene = geodeticToFixedSceneCoords(90, 0, 0);
  assertClose(northPoleKm.x, 0, 1e-9, "North pole km x");
  assertClose(northPoleKm.y, 0, 1e-9, "North pole km y");
  assertClose(northPoleKm.z, EARTH_RADIUS_KM, 1e-9, "North pole km z");
  assertClose(northPoleScene.x, 0, 1e-9, "North pole scene x");
  assertClose(northPoleScene.y, EARTH_RADIUS_KM * KM_TO_SCENE, 1e-9, "North pole scene y");
  assertClose(northPoleScene.z, 0, 1e-9, "North pole scene z");
  assertClose(Math.hypot(northPoleScene.x, northPoleScene.y, northPoleScene.z), EARTH_RADIUS_KM * KM_TO_SCENE, 1e-9);

  const southAltKm = 10;
  const southPoleKm = geodeticToFixedCartesianKm(-90, 45, southAltKm);
  const southPoleScene = geodeticToFixedSceneCoords(-90, 45, southAltKm);
  assertClose(southPoleKm.x, 0, 1e-9, "South pole km x");
  assertClose(southPoleKm.y, 0, 1e-9, "South pole km y");
  assertClose(southPoleKm.z, -(EARTH_RADIUS_KM + southAltKm), 1e-9, "South pole km z");
  assertClose(southPoleScene.x, 0, 1e-9, "South pole scene x");
  assertClose(southPoleScene.y, -(EARTH_RADIUS_KM + southAltKm) * KM_TO_SCENE, 1e-9, "South pole scene y");
  assertClose(southPoleScene.z, 0, 1e-9, "South pole scene z");
  assertClose(
    Math.hypot(southPoleScene.x, southPoleScene.y, southPoleScene.z),
    (EARTH_RADIUS_KM + southAltKm) * KM_TO_SCENE,
    1e-9,
  );
});

test("geodetic conversion rejects non-finite and out-of-range latitude inputs with null", () => {
  const invalidCases = [
    [Number.NaN, 0, 0],
    [0, Number.NaN, 0],
    [0, 0, Number.NaN],
    [Number.POSITIVE_INFINITY, 76.85, 0.8],
    [43.22, Number.NEGATIVE_INFINITY, 0.8],
    [43.22, 76.85, Number.POSITIVE_INFINITY],
    [undefined, 76.85, 0],
    [43.22, undefined, 0],
    [null, 76.85, 0],
    [43.22, null, 0],
    [43.22, 76.85, null],
    ["not-a-number", 76.85, 0],
    [-90.0001, 0, 0],
    [90.0001, 0, 0],
    [-120, 0, 0],
    [180, 0, 0],
  ];

  for (const [lat, lon, alt] of invalidCases) {
    assert.equal(geodeticToFixedCartesianKm(lat, lon, alt), null);
    assert.equal(geodeticToFixedSceneCoords(lat, lon, alt), null);
  }
});

test("app.js wires dashboard.setBackendAvailable and retasking ground-station visibility", () => {
  const appSrc = fs.readFileSync(path.resolve("frontend/js/app.js"), "utf8");

  assert.match(
    appSrc,
    /dashboard\.setBackendAvailable\?\.\(backendApiAvailable\);\s*retasking\.setBackendAvailable\(backendApiAvailable\);/,
    "Expected dashboard.setBackendAvailable?.(backendApiAvailable) right alongside retasking.setBackendAvailable(backendApiAvailable)",
  );

  const onViewMatch = appSrc.match(/dashboard\.onViewChange\s*=\s*\(view\)\s*=>\s*\{([\s\S]*?)\n\s*\};/);
  assert.ok(onViewMatch, "Expected dashboard.onViewChange handler in app.js");
  const onViewBody = onViewMatch[1];
  const toggleIdx = onViewBody.indexOf('globe.setGroundStationVisible?.(view === "retasking");');
  const learnReturnIdx = onViewBody.indexOf('else if (view === "learn")');
  assert.ok(toggleIdx >= 0, "Expected globe.setGroundStationVisible?.(view === \"retasking\") inside dashboard.onViewChange");
  assert.ok(
    learnReturnIdx === -1 || toggleIdx < learnReturnIdx,
    "Expected ground-station visibility toggle to run before any early return on view change",
  );
});

test("globe.js exposes setGroundStationVisible, initializes GroundStation group, and cleans up", () => {
  const globeSrc = fs.readFileSync(path.resolve("frontend/js/globe.js"), "utf8");

  assert.match(
    globeSrc,
    /import\s*\{[\s\S]*geodeticToFixedSceneCoords[\s\S]*\}\s*from\s*"\.\/orbit_math\.js";/,
    "Expected globe.js to import geodeticToFixedSceneCoords from ./orbit_math.js",
  );

  assert.match(
    globeSrc,
    /this\.stationGroup\s*=\s*new THREE\.Group\(\);\s*this\.stationGroup\.name\s*=\s*"GroundStation";\s*this\.stationGroup\.visible\s*=\s*false;\s*this\.earthGroup\.add\(this\.stationGroup\);/,
    "Expected stationGroup initialization inside EarthRoot in SanjayaGlobe constructor",
  );

  assert.match(
    globeSrc,
    /setGroundStationVisible\s*\(/,
    "Expected setGroundStationVisible method on SanjayaGlobe",
  );
  assert.match(globeSrc, /Almaty Optical Observatory/);
  assert.match(globeSrc, /geodeticToFixedSceneCoords\(/);
  assert.match(globeSrc, /\+\s*35/);
  assert.match(globeSrc, /setFromUnitVectors\(/);
  assert.match(globeSrc, /_clearGroup\(this\.stationGroup\)/);
  assert.match(
    globeSrc,
    /setTrackingOverlay[\s\S]*temeKmToSceneVector3\(\{\s*x:\s*tx,\s*y:\s*ty,\s*z:\s*tz\s*\}\)/,
    "Expected setTrackingOverlay to pass finite {x, y, z} into temeKmToSceneVector3 so posWorld is a finite Vector3",
  );
});
