// Pure orbital coordinate and SGP4 trajectory math shared between browser rendering and tests.
// 1 scene unit = 1,000 km; mean Earth radius = 6,371 km -> 6.371 scene units.
export const EARTH_RADIUS_KM = 6371;
export const KM_TO_SCENE = 1 / 1000;
export const EARTH_RADIUS = EARTH_RADIUS_KM * KM_TO_SCENE;
export const EARTH_MU_KM3_S2 = 398600.4418;
export const MIN_CELESTRAK_REFRESH_SECONDS = 7200;
export const STALE_ELEMENT_AGE_HOURS = 48.0;
export const AGING_ELEMENT_AGE_HOURS = 24.0;
export const CURRENT_PROPAGATION_WINDOW_SECONDS = 120;

/**
 * Parse an ISO8601 timestamp string as UTC even when a trailing 'Z' or offset is omitted
 * (CelesTrak OMM EPOCH strings frequently omit 'Z').
 */
export function parseUtcTimestampMs(value) {
  if (value instanceof Date) {
    const ms = value.getTime();
    return Number.isFinite(ms) ? ms : null;
  }
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  if (!trimmed) return null;
  const hasZone = /([Zz]|[+-]\d{2}:\d{2})$/.test(trimmed);
  const normalized = hasZone ? trimmed : `${trimmed}Z`;
  const ms = Date.parse(normalized);
  return Number.isFinite(ms) ? ms : null;
}

/**
 * Classify an individual catalogue object's freshness strictly from its own OMM EPOCH
 * and propagation validity. Never labels an object LIVE merely because SGP4 ran.
 */
export function classifyObjectFreshness(record, isPropagated, nowDate = new Date()) {
  const nowMs = parseUtcTimestampMs(nowDate) ?? Date.now();
  const epochMs = parseUtcTimestampMs(record?.EPOCH);
  const ageHours = epochMs != null ? Math.max(0, (nowMs - epochMs) / 3600000) : null;

  if (!isPropagated) {
    return { code: "CAT", label: "CATALOGUE ONLY", ageHours, tone: "cat" };
  }
  if (ageHours == null) {
    return { code: "UNK", label: "UNKNOWN EPOCH", ageHours: null, tone: "cat" };
  }
  if (ageHours < AGING_ELEMENT_AGE_HOURS) {
    return { code: "FRESH", label: `FRESH (${ageHours.toFixed(1)}h)`, ageHours, tone: "fresh" };
  }
  if (ageHours < STALE_ELEMENT_AGE_HOURS) {
    return { code: "AGING", label: `AGING (${ageHours.toFixed(1)}h)`, ageHours, tone: "aging" };
  }
  return { code: "STALE", label: `STALE (${ageHours.toFixed(1)}h)`, ageHours, tone: "stale" };
}

/**
 * Compute global freshness status using strictly separated provider retrieval time,
 * orbital element epoch, and current SGP4 propagation time.
 */
export function computeGlobalFreshnessState({
  catalogue = [],
  ommMeta = null,
  lastPropagationUtc = null,
  propagatedCount = 0,
  minRefreshSeconds = MIN_CELESTRAK_REFRESH_SECONDS,
  nowDate = new Date(),
}) {
  const nowMs = parseUtcTimestampMs(nowDate) ?? Date.now();
  const retrievalIso = ommMeta?.timestamp || null;
  const retrievalMs = parseUtcTimestampMs(retrievalIso);
  const retrievalAgeHours = retrievalMs != null ? Math.max(0, (nowMs - retrievalMs) / 3600000) : null;

  let latestEpochIso = ommMeta?.data_epoch_range?.latest || null;
  let earliestEpochIso = ommMeta?.data_epoch_range?.earliest || null;
  let latestEpochMs = parseUtcTimestampMs(latestEpochIso);
  let earliestEpochMs = parseUtcTimestampMs(earliestEpochIso);

  const objectCounts = { fresh: 0, aging: 0, stale: 0, unknown: 0 };
  for (const record of catalogue || []) {
    const ms = parseUtcTimestampMs(record?.EPOCH);
    if (ms == null) {
      objectCounts.unknown += 1;
      continue;
    }
    if (latestEpochMs == null || ms > latestEpochMs) {
      latestEpochMs = ms;
      latestEpochIso = record.EPOCH;
    }
    if (earliestEpochMs == null || ms < earliestEpochMs) {
      earliestEpochMs = ms;
      earliestEpochIso = record.EPOCH;
    }
    const ageH = Math.max(0, (nowMs - ms) / 3600000);
    if (ageH < AGING_ELEMENT_AGE_HOURS) objectCounts.fresh += 1;
    else if (ageH < STALE_ELEMENT_AGE_HOURS) objectCounts.aging += 1;
    else objectCounts.stale += 1;
  }

  const elementAgeHours = latestEpochMs != null ? Math.max(0, (nowMs - latestEpochMs) / 3600000) : null;
  const propMs = parseUtcTimestampMs(lastPropagationUtc);
  const hasCurrentPropagation = (
    propMs != null
    && propagatedCount > 0
    && Math.abs(nowMs - propMs) / 1000 <= CURRENT_PROPAGATION_WINDOW_SECONDS
  );

  const groupStatuses = ommMeta?.group_statuses || [];
  const relevantGroups = groupStatuses.filter((g) => !g.forbidden_403);
  const attemptedRelevant = relevantGroups.filter((g) => !g.skipped);
  const cachedValidRelevant = relevantGroups.filter((g) => g.skipped && Number(g.valid || 0) > 0);
  const allAttemptedFailed = attemptedRelevant.length > 0 && attemptedRelevant.every((g) => Number(g.valid || 0) === 0);
  const allRelevantFailed = relevantGroups.length > 0 && relevantGroups.every((g) => Number(g.valid || 0) === 0);

  const providerUnavailable = (
    !catalogue?.length
    || allRelevantFailed
    || (allAttemptedFailed && cachedValidRelevant.length === 0)
  );

  let freshnessState;
  if (providerUnavailable) {
    freshnessState = "SOURCE UNAVAILABLE";
  } else if (!hasCurrentPropagation) {
    freshnessState = "LAST KNOWN DATA";
  } else if (elementAgeHours != null && elementAgeHours >= STALE_ELEMENT_AGE_HOURS) {
    freshnessState = "STALE ELEMENTS";
  } else if (
    retrievalAgeHours == null
    || retrievalAgeHours * 3600 >= minRefreshSeconds * 0.9
  ) {
    freshnessState = "DATA REFRESH DUE";
  } else {
    freshnessState = "LIVE PROPAGATION";
  }

  return {
    freshness_state: freshnessState,
    prediction_notice: "SGP4 predicted positions from OMM elements — not live sensor observations",
    last_provider_retrieval_utc: retrievalIso,
    retrieval_age_hours: retrievalAgeHours != null ? Number(retrievalAgeHours.toFixed(3)) : null,
    orbital_element_epoch: {
      earliest: earliestEpochIso,
      latest: latestEpochIso,
      latest_age_hours: elementAgeHours != null ? Number(elementAgeHours.toFixed(3)) : null,
    },
    last_successful_propagation_utc: lastPropagationUtc,
    object_freshness_counts: objectCounts,
  };
}

export const OPERATIONAL_SATELLITE_GROUPS = new Set([
  "stations",
  "active",
  "starlink",
  "oneweb",
  "gps-ops",
  "galileo",
  "beidou",
  "weather",
  "resource",
  "earth-resources",
]);

/**
 * Classify a catalogue record from explicit OBJECT_TYPE and SOURCE_GROUPS metadata only.
 * Never infers debris or satellite classification from OBJECT_NAME.
 */
export function classifyCatalogueRecord(record) {
  if (!record) return "unknown";
  if (record.OBJECT_TYPE && String(record.OBJECT_TYPE).toUpperCase() !== "UNKNOWN") {
    const type = String(record.OBJECT_TYPE).toLowerCase();
    if (type.includes("debris")) return "debris";
    if (type.includes("payload") || type.includes("satellite")) return "satellite";
  }
  const groups = Array.isArray(record.SOURCE_GROUPS) ? record.SOURCE_GROUPS : [];
  if (groups.some((group) => String(group).toLowerCase().includes("debris"))) return "debris";
  if (groups.some((group) => OPERATIONAL_SATELLITE_GROUPS.has(String(group).toLowerCase()))) return "satellite";
  return "unknown";
}

/**
 * Verify a propagated orbital record contains finite, physically valid TEME state vectors.
 */
export function hasValidPropagatedState(positionObject) {
  const current = positionObject?.propagations?.current_utc;
  const p = current?.teme_position_km;
  const v = current?.teme_velocity_km_s;
  if (!p || !v) return false;
  const values = [p.x, p.y, p.z, v.vx, v.vy, v.vz];
  if (!values.every((val) => typeof val === "number" && Number.isFinite(val))) {
    return false;
  }
  const radiusKm = Math.hypot(p.x, p.y, p.z);
  return radiusKm > EARTH_RADIUS_KM * 0.9;
}

/**
 * Derive orbital altitude (km), period (min), inclination (deg), and eccentricity
 * from propagated TEME state and OMM elements.
 */
export function deriveOrbitalParameters(catalogueRecord, positionObject) {
  const meanMotion = Number(catalogueRecord?.MEAN_MOTION);
  const periodMinutes = Number.isFinite(meanMotion) && meanMotion > 0
    ? 1440 / meanMotion
    : null;

  const inclinationRaw = Number(catalogueRecord?.INCLINATION);
  const inclinationDeg = catalogueRecord?.INCLINATION != null && Number.isFinite(inclinationRaw)
    ? inclinationRaw
    : null;

  const eccentricityRaw = Number(catalogueRecord?.ECCENTRICITY);
  const eccentricity = catalogueRecord?.ECCENTRICITY != null && Number.isFinite(eccentricityRaw)
    ? eccentricityRaw
    : null;

  let altitudeKm = null;
  const pos = positionObject?.propagations?.current_utc?.teme_position_km;
  if (pos && [pos.x, pos.y, pos.z].every((c) => typeof c === "number" && Number.isFinite(c))) {
    altitudeKm = Math.hypot(pos.x, pos.y, pos.z) - EARTH_RADIUS_KM;
  } else if (Number.isFinite(meanMotion) && meanMotion > 0) {
    const nRadPerSec = (meanMotion * 2 * Math.PI) / 86400;
    const semiMajorKm = Math.cbrt(EARTH_MU_KM3_S2 / (nRadPerSec * nRadPerSec));
    altitudeKm = semiMajorKm - EARTH_RADIUS_KM;
  }

  return { altitudeKm, periodMinutes, inclinationDeg, eccentricity };
}

/**
 * Compute IAU 1982 Greenwich Mean Sidereal Time (GMST) in radians for a UTC timestamp.
 */
export function gmstRadians(timestamp) {
  const date = timestamp instanceof Date ? timestamp : new Date(timestamp);
  const unixSeconds = date.getTime() / 1000;
  const jd = 2440587.5 + unixSeconds / 86400;
  const t = (jd - 2451545.0) / 36525.0;
  const gmstDegrees =
    280.46061837
    + 360.98564736629 * (jd - 2451545.0)
    + 0.000387933 * t * t
    - (t * t * t) / 38710000.0;
  return ((gmstDegrees % 360) * Math.PI) / 180;
}

/**
 * Convert TEME position (km) at timestamp to Earth-fixed Cartesian coordinates (km).
 */
export function temeToFixedCartesian(positionKm, timestamp) {
  const theta = gmstRadians(timestamp);
  const { x, y, z } = positionKm;
  return {
    x: Math.cos(theta) * x + Math.sin(theta) * y,
    y: -Math.sin(theta) * x + Math.cos(theta) * y,
    z,
  };
}

/**
 * Map Earth-fixed Cartesian km (X=0°E, Y=90°E, Z=North) to Y-up scene coordinates (X, Y, Z).
 */
export function fixedKmToSceneCoords(fixedKm) {
  return {
    x: fixedKm.x * KM_TO_SCENE,
    y: fixedKm.z * KM_TO_SCENE,
    z: -fixedKm.y * KM_TO_SCENE,
  };
}

/**
 * Convert geodetic coordinates (latDeg, lonDeg, altKm) on SANJAYA's spherical Earth
 * (radius EARTH_RADIUS_KM = 6371) into Earth-fixed Cartesian km (X=0°E, Y=90°E, Z=North).
 * Returns null if any input is non-finite or latDeg is outside [-90, 90].
 */
export function geodeticToFixedCartesianKm(latDeg, lonDeg, altKm = 0) {
  if (
    latDeg === null
    || lonDeg === null
    || altKm === null
    || typeof latDeg === "boolean"
    || typeof lonDeg === "boolean"
    || typeof altKm === "boolean"
    || (typeof latDeg === "string" && latDeg.trim() === "")
    || (typeof lonDeg === "string" && lonDeg.trim() === "")
    || (typeof altKm === "string" && altKm.trim() === "")
  ) {
    return null;
  }

  const lat = Number(latDeg);
  const lon = Number(lonDeg);
  const alt = Number(altKm);

  if (!Number.isFinite(lat) || !Number.isFinite(lon) || !Number.isFinite(alt)) {
    return null;
  }
  if (lat < -90 || lat > 90) {
    return null;
  }

  const latRad = (lat * Math.PI) / 180;
  const lonRad = (lon * Math.PI) / 180;
  const rKm = EARTH_RADIUS_KM + Number(alt || 0);
  return {
    x: rKm * Math.cos(latRad) * Math.cos(lonRad),
    y: rKm * Math.cos(latRad) * Math.sin(lonRad),
    z: rKm * Math.sin(latRad),
  };
}

/**
 * Convert geodetic coordinates (latDeg, lonDeg, altKm) directly into Y-up Earth-fixed
 * Three.js scene coordinates, or null if invalid.
 */
export function geodeticToFixedSceneCoords(latDeg, lonDeg, altKm = 0) {
  const fixedKm = geodeticToFixedCartesianKm(latDeg, lonDeg, altKm);
  if (!fixedKm) return null;
  return fixedKmToSceneCoords(fixedKm);
}

/**
 * Map TEME inertial Cartesian km (X=Vernal Equinox, Y=90°E, Z=Celestial North)
 * to Three.js Y-up inertial scene coordinates (X=X_teme, Y=Z_teme, Z=-Y_teme).
 */
export function temeKmToSceneCoords(temeKm) {
  return {
    x: temeKm.x * KM_TO_SCENE,
    y: temeKm.z * KM_TO_SCENE,
    z: -temeKm.y * KM_TO_SCENE,
  };
}

/**
 * Calculate orbital period in seconds from OMM MEAN_MOTION (rev/day)
 * or fall back to vis-viva semi-major axis from propagated state (r, v).
 */
export function computeOrbitalPeriodSeconds(catalogueRecord, initialPv = null) {
  const meanMotion = Number(catalogueRecord?.MEAN_MOTION);
  if (Number.isFinite(meanMotion) && meanMotion > 0) {
    return 86400 / meanMotion;
  }

  if (initialPv?.position && initialPv?.velocity) {
    const p = initialPv.position;
    const v = initialPv.velocity;
    const r = Math.hypot(p.x, p.y, p.z);
    const vSq = v.x * v.x + v.y * v.y + v.z * v.z;
    const invA = 2 / r - vSq / EARTH_MU_KM3_S2;
    if (invA > 0) {
      const a = 1 / invA;
      return 2 * Math.PI * Math.sqrt((a * a * a) / EARTH_MU_KM3_S2);
    }
  }
  return 95 * 60;
}

/**
 * Resolve prediction window duration in seconds from window mode and orbital period.
 */
export function resolvePredictionDurationSeconds(windowMode, periodSeconds) {
  if (windowMode === "1_orbit") return periodSeconds;
  if (windowMode === "2_orbits") return periodSeconds * 2;
  if (windowMode === "6_hours") return 6 * 3600;
  if (windowMode === "12_hours") return 12 * 3600;

  const numericMinutes = Number(windowMode);
  if (Number.isFinite(numericMinutes) && numericMinutes > 0) {
    return numericMinutes * 60;
  }
  return periodSeconds;
}

/**
 * Propagate an OMM record with SGP4 across [t0, t0 + duration] in the TEME inertial frame,
 * including the exact final endpoint without artificial loop-closing.
 */
export function generateSgp4TemeOrbit({
  satelliteLib,
  satrec,
  catalogueRecord,
  t0Iso,
  markerTemeKm = null,
  windowMode = "1_orbit",
  earthGmstDeg = null,
}) {
  const t0Date = new Date(t0Iso);
  const t0Ms = t0Date.getTime();
  if (!satrec || !Number.isFinite(t0Ms)) return null;

  const initialPv = satelliteLib.propagate(satrec, t0Date);
  const periodSeconds = computeOrbitalPeriodSeconds(catalogueRecord, initialPv);
  const durationSeconds = resolvePredictionDurationSeconds(windowMode, periodSeconds);
  const numOrbits = Math.max(0.25, durationSeconds / periodSeconds);
  const sampleCount = Math.min(1800, Math.max(360, Math.round(numOrbits * 360)));
  const stepSeconds = durationSeconds / sampleCount;

  const scenePoints = [];
  let minRadiusKm = Number.POSITIVE_INFINITY;
  let maxRadiusKm = 0;
  let maxStepKm = 0;
  let prevTeme = null;
  let startTeme = null;
  let endTeme = null;

  for (let i = 0; i <= sampleCount; i++) {
    const sampleDate = new Date(t0Ms + i * stepSeconds * 1000);
    const pv = i === 0 ? initialPv : satelliteLib.propagate(satrec, sampleDate);
    const pos = pv?.position;
    if (!pos || !Number.isFinite(pos.x) || !Number.isFinite(pos.y) || !Number.isFinite(pos.z)) {
      break;
    }

    const radiusKm = Math.hypot(pos.x, pos.y, pos.z);
    if (radiusKm < EARTH_RADIUS_KM * 0.99) {
      break;
    }

    if (i === 0) startTeme = { x: pos.x, y: pos.y, z: pos.z };
    endTeme = { x: pos.x, y: pos.y, z: pos.z };

    if (prevTeme) {
      const stepKm = Math.hypot(
        pos.x - prevTeme.x,
        pos.y - prevTeme.y,
        pos.z - prevTeme.z,
      );
      if (stepKm > 600) {
        break;
      }
      if (stepKm > maxStepKm) maxStepKm = stepKm;
    }
    prevTeme = { x: pos.x, y: pos.y, z: pos.z };

    if (radiusKm < minRadiusKm) minRadiusKm = radiusKm;
    if (radiusKm > maxRadiusKm) maxRadiusKm = radiusKm;

    scenePoints.push(temeKmToSceneCoords(pos));
  }

  if (scenePoints.length < 2) return null;

  const markerToOrbitStartDiffKm = markerTemeKm && startTeme
    ? Math.hypot(
        markerTemeKm.x - startTeme.x,
        markerTemeKm.y - startTeme.y,
        markerTemeKm.z - startTeme.z,
      )
    : null;

  const startEndSeparationKm = startTeme && endTeme
    ? Math.hypot(
        endTeme.x - startTeme.x,
        endTeme.y - startTeme.y,
        endTeme.z - startTeme.z,
      )
    : null;

  return {
    scenePoints,
    startTeme,
    endTeme,
    validation: {
      noradCatId: catalogueRecord?.NORAD_CAT_ID ?? null,
      objectName: catalogueRecord?.OBJECT_NAME ?? null,
      frame: "TEME_INERTIAL",
      referenceEpoch: t0Iso,
      earthGmstDeg,
      source: "sgp4_omm",
      windowMode,
      sampleCount: scenePoints.length,
      periodMinutes: Number((periodSeconds / 60).toFixed(4)),
      durationMinutes: Number((durationSeconds / 60).toFixed(4)),
      stepSeconds: Number(stepSeconds.toFixed(3)),
      minRadiusKm: Number(minRadiusKm.toFixed(3)),
      maxRadiusKm: Number(maxRadiusKm.toFixed(3)),
      maxStepKm: Number(maxStepKm.toFixed(3)),
      startEndSeparationKm:
        startEndSeparationKm !== null ? Number(startEndSeparationKm.toFixed(4)) : null,
      markerToOrbitStartDiffKm:
        markerToOrbitStartDiffKm !== null ? Number(markerToOrbitStartDiffKm.toFixed(6)) : null,
    },
  };
}
