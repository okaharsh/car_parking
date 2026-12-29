// Pure formatting, validation, and explanation helpers for Stage 3B Retasking Mission Control.
// Never assumes truth parameters; derives explanations strictly from causal Stage 3A API outputs.

export const RETASKING_PRESETS = {
  manoeuvre_b: {
    manoeuvre_object: "object_b",
    ric_direction: "I",
    delta_v_m_s: 5.0,
    seed: 72000,
    trial_idx: 1,
    max_observations: 6,
  },
  no_manoeuvre: {
    manoeuvre_object: null,
    ric_direction: "I",
    delta_v_m_s: 0.0,
    seed: 72001,
    trial_idx: 0,
    max_observations: 6,
  },
  manoeuvre_a_radial: {
    manoeuvre_object: "object_a",
    ric_direction: "R",
    delta_v_m_s: 25.0,
    seed: 72000,
    trial_idx: 1,
    max_observations: 6,
  },
};

export const RISK_CATEGORY_META = [
  { key: "<1km", label: "< 1 km (High)", band: "PROTOTYPE_HIGH_ALERT", color: "var(--red)" },
  { key: "1-5km", label: "1–5 km (Med)", band: "PROTOTYPE_MEDIUM_ALERT", color: "var(--amber)" },
  { key: "5-25km", label: "5–25 km (Low)", band: "PROTOTYPE_LOW_ALERT", color: "var(--cyan)" },
  { key: ">25km", label: "> 25 km (Mon)", band: "PROTOTYPE_MONITOR", color: "#75c8a5" },
];

export function formatUtcCompact(iso) {
  if (!iso) return "—";
  const parsed = Date.parse(iso);
  if (!Number.isFinite(parsed)) return String(iso);
  return new Date(parsed).toISOString().replace("T", " ").slice(0, 19) + " UTC";
}

export function formatRiskBandLabel(band) {
  const upper = String(band || "").toUpperCase();
  if (upper.includes("HIGH")) return "High";
  if (upper.includes("MEDIUM")) return "Medium";
  if (upper.includes("LOW")) return "Low";
  if (upper.includes("MONITOR")) return "Monitor";
  return band ? String(band) : "—";
}

export function riskBandTone(band) {
  switch (band) {
    case "PROTOTYPE_HIGH_ALERT":
      return "high";
    case "PROTOTYPE_MEDIUM_ALERT":
      return "medium";
    case "PROTOTYPE_LOW_ALERT":
      return "low";
    case "PROTOTYPE_MONITOR":
      return "monitor";
    default:
      return "neutral";
  }
}

export function canExecuteObservation(state, inFlight = false, options = {}) {
  if (inFlight) {
    if (options?.isObserving === false) {
      const idle = canExecuteObservation(state, false);
      return {
        allowed: false,
        label: idle.label,
        reason: "Wait for current retasking request to finish.",
      };
    }
    return { allowed: false, label: "Executing…", reason: "Observation request in progress." };
  }
  if (!state) {
    return { allowed: false, label: "Execute Next Observation", reason: "Backend workflow state unavailable." };
  }
  if (state.progress?.pass_complete) {
    return { allowed: false, label: "Pass Window Complete", reason: "All Almaty pass slots are complete." };
  }
  if (state.active_policy === "CATALOGUE_ONLY") {
    return {
      allowed: false,
      label: "Disabled (Catalogue Only)",
      reason: "CATALOGUE_ONLY policy schedules zero simulated sensor observations.",
    };
  }
  const budgetRem = state.progress?.budget_remaining;
  if (budgetRem != null && budgetRem <= 0) {
    return { allowed: false, label: "Budget Exhausted", reason: "Observation budget reached 0." };
  }
  const rec = state.next_recommendation;
  if (!rec || !rec.can_observe) {
    return {
      allowed: false,
      label: rec?.visibility_available === false ? "Visibility Unavailable" : "Observation Unavailable",
      reason: rec?.reason || "No eligible target available at current pass slot.",
    };
  }
  return {
    allowed: true,
    label: `Execute Observation (${rec.selected_norad_id ?? rec.selected_target})`,
    reason: rec.reason || "Eligible target ready.",
  };
}

/** A measurement or prediction vector in the units of the sensor that produced it. */
export function formatMeasurement(obs, values, digits = 3) {
  if (!Array.isArray(values) || !values.length) return "—";
  const n = (v, d = digits) => (Number.isFinite(Number(v)) ? Number(v).toFixed(d) : "—");
  if (obs?.sensor_type === "optical") {
    const deg = (v) => n((Number(v) * 180) / Math.PI, 4);
    return `az ${deg(values[0])}° · el ${deg(values[1])}°`;
  }
  if (obs?.sensor_type === "radar") return `${n(values[0])} km · ${n(values[1], 4)} km/s`;
  return `${n(values[0])} km`;
}

/**
 * What Execute will do next, from the backend's own recommendation. Nothing is chosen here.
 * status: "ready", "calculating", "none" (nothing to fire) or "unavailable" (refresh required).
 */
export function describeSensorPick(state) {
  const blank = { sensor: null, sensorType: null, target: null, slot: null, norad: null, eig: null };
  if (!state) return { ...blank, status: "calculating", title: "Calculating selection…", why: "" };
  const rec = state.next_recommendation;
  const check = canExecuteObservation(state);
  if (!check.allowed) {
    let title = "No observation this slot";
    if (state.active_policy === "CATALOGUE_ONLY") title = "No observation under Catalogue Only";
    else if (state.progress?.pass_complete) title = "Pass window complete";
    else if (state.progress?.budget_remaining != null && state.progress.budget_remaining <= 0) title = "Observation budget used";
    else if (rec?.visibility_available === false) title = "No eligible sensor";
    return { ...blank, status: "none", title, why: check.reason };
  }
  if (!rec.selected_sensor) {
    return {
      ...blank,
      status: "unavailable",
      title: "Selection unavailable — refresh required",
      why: "The running server did not report a sensor choice. Restart it, then refresh this page.",
    };
  }
  const eig = rec.expected_information_gain_nats;
  const options = rec.sensor_options || [];
  // A sensor that can see neither object is worth naming, so its absence is explained.
  const blind = [...new Set(options.map((o) => o.sensor_name))]
    .filter((name) => options.every((o) => o.sensor_name !== name || !o.eligible));
  const notes = blind.map((name) => {
    const reasons = [...new Set(options.filter((o) => o.sensor_name === name).map((o) => o.unavailable_reason))];
    return ` ${name} cannot observe now (${reasons.join(", ").toLowerCase().replaceAll("_", " ")}).`;
  });
  return {
    status: "ready",
    title: "",
    sensor: rec.selected_sensor_name,
    sensorType: rec.selected_sensor,
    target: rec.selected_target,
    slot: rec.slot,
    norad: rec.selected_norad_id,
    eig: Number.isFinite(eig) ? `${Number(eig).toFixed(5)} nats` : "not used by this policy",
    why: `${rec.selection_reason || ""}${notes.join("")}`,
  };
}

export function buildSelectionExplanation(rec, scenario) {
  if (!rec) return "Recommendation unavailable.";
  const noradMap = {
    object_a: scenario?.norad_a ? `NORAD ${scenario.norad_a} (Object A)` : "Object A",
    object_b: scenario?.norad_b ? `NORAD ${scenario.norad_b} (Object B)` : "Object B",
  };
  if (!rec.can_observe || !rec.selected_target) {
    return rec.reason || "No observation scheduled for current slot.";
  }

  const target = rec.selected_target;
  const other = target === "object_a" ? "object_b" : "object_a";
  const targetLabel = noradMap[target] || target;
  const scores = rec.candidate_scores || {};
  const eligible = rec.eligible_targets || Object.keys(scores);

  if (eligible.length === 1 && rec.policy !== "CATALOGUE_ONLY") {
    const geom = rec.visibility?.[target];
    const elev = geom ? `${Number(geom.elevation_deg).toFixed(1)}°` : "≥15°";
    return `Selected ${targetLabel}: only target above Almaty 15° elevation mask at this slot (elevation ${elev}).`;
  }

  if (rec.policy === "ROUND_ROBIN") {
    return `Selected ${targetLabel} under ROUND_ROBIN: alternating across simultaneously visible Almaty targets (${eligible.length} eligible).`;
  }

  if (rec.policy === "UNCERTAINTY_ONLY") {
    const sSel = scores[target]?.local_pos_trace_km2;
    const sOth = scores[other]?.local_pos_trace_km2;
    if (Number.isFinite(sSel) && Number.isFinite(sOth)) {
      return `Selected ${targetLabel} under UNCERTAINTY_ONLY: larger local position trace Tr(P_pos) = ${sSel.toFixed(3)} km² vs ${sOth.toFixed(3)} km².`;
    }
    return `Selected ${targetLabel} under UNCERTAINTY_ONLY by maximum local position covariance trace.`;
  }

  if (rec.policy === "DECISION_IMPACT") {
    const sSel = scores[target];
    const sOth = scores[other];
    if (sSel && sOth) {
      const miSel = Number(sSel.mi_score_nats || 0).toFixed(5);
      const miOth = Number(sOth.mi_score_nats || 0).toFixed(5);
      const dvSel = Number(sSel.delta_var_miss_km2 || 0).toFixed(4);
      const dvOth = Number(sOth.delta_var_miss_km2 || 0).toFixed(4);
      const via = rec.selected_sensor_name ? ` with ${rec.selected_sensor_name}` : "";
      return `Selected ${targetLabel}${via} under DECISION_IMPACT: expected entropy reduction of the separation band (at the fixed catalogue TCA, not at closest approach) ${miSel} nats (Δσ²_miss ${dvSel} km²) exceeds ${noradMap[other]} (${miOth} nats, Δσ²_miss ${dvOth} km²).`;
    }
    return `Selected ${targetLabel} under DECISION_IMPACT by highest expected entropy reduction of the separation band at the fixed catalogue TCA, not at closest approach.`;
  }

  return rec.reason || `Selected ${targetLabel}.`;
}

export function buildResetPayloadFromInputs(inputs) {
  const manoeuvreRaw = inputs.manoeuvreObject;
  const manoeuvreObject = manoeuvreRaw === "none" || !manoeuvreRaw ? null : manoeuvreRaw;
  const deltaV = manoeuvreObject === null ? 0.0 : Math.max(0.0, Number(inputs.deltaV ?? 5.0));
  const seed = Math.max(0, Math.trunc(Number(inputs.seed ?? 72000)));
  const trialIdx = Math.max(0, Math.trunc(Number(inputs.trialIdx ?? 1)));
  const maxObs = Math.max(0, Math.min(9, Math.trunc(Number(inputs.maxObservations ?? 6))));

  return {
    seed,
    trial_idx: trialIdx,
    manoeuvre_object: manoeuvreObject,
    ric_direction: ["R", "I", "C"].includes(inputs.ricDirection) ? inputs.ricDirection : "I",
    delta_v_m_s: Number.isFinite(deltaV) ? deltaV : 0.0,
    policy: inputs.policy || "DECISION_IMPACT",
    max_observations: Number.isFinite(maxObs) ? maxObs : 6,
  };
}

export function normalizeComparisonRows(compPayload) {
  if (!compPayload?.policies) return [];
  const order = ["CATALOGUE_ONLY", "ROUND_ROBIN", "UNCERTAINTY_ONLY", "DECISION_IMPACT"];
  const isMc = compPayload.mode === "PAIRED_MONTE_CARLO";

  return order
    .filter((id) => compPayload.policies[id])
    .map((id) => {
      const p = compPayload.policies[id];
      if (isMc) {
        const accPct = `${(Number(p.classification_accuracy || 0) * 100).toFixed(1)}% (${p.classification_accuracy_count}/${p.n_trials})`;
        const obsA = Number(p.mean_obs_object_a || 0);
        const obsB = Number(p.mean_obs_object_b || 0);
        return {
          policy: id,
          isMc: true,
          classificationText: accPct,
          classificationOk: Number(p.classification_accuracy || 0) >= 0.75,
          missErrorText: Number(p.mean_miss_abs_error_km).toFixed(3),
          sigmaMissKm: Number(p.mean_sigma_miss_tca_km),
          sigmaMissText: Number(p.mean_sigma_miss_tca_km).toFixed(3),
          entropyText: Number(p.mean_tca_entropy_nats).toFixed(4),
          obsTotal: Number(p.mean_total_observations || 0).toFixed(1),
          obsA,
          obsB,
        };
      }

      const flipNote = p.baseline_band_flipped_in_truth
        ? (p.decision_flip_resolved ? "FLIP RESOLVED" : "FLIP MISSED")
        : (p.classification_correct ? "MATCH" : "MISMATCH");
      const obsA = Number(p.obs_counts?.object_a || 0);
      const obsB = Number(p.obs_counts?.object_b || 0);
      return {
        policy: id,
        isMc: false,
        classificationText: `${p.estimated_risk_band} (${flipNote})`,
        classificationOk: Boolean(p.classification_correct),
        missErrorText: Number(p.miss_distance_abs_error_km).toFixed(3),
        sigmaMissKm: Number(p.sigma_miss_tca_km),
        sigmaMissText: Number(p.sigma_miss_tca_km).toFixed(3),
        entropyText: Number(p.tca_category_entropy_nats).toFixed(4),
        obsTotal: String(p.total_observations ?? (obsA + obsB)),
        obsA,
        obsB,
      };
    });
}

/**
 * Extract 3D risk-category probabilities using canonical API band identifiers
 * (`PROTOTYPE_HIGH_ALERT`, etc.) with legacy display-key fallback only if absent.
 */
export function extractCategoryProbabilities(snap) {
  const probs = snap?.category_probabilities || {};
  const entries = RISK_CATEGORY_META.map((cat) => {
    const raw = probs[cat.band] !== undefined ? probs[cat.band] : probs[cat.key];
    const value = Number.isFinite(Number(raw)) ? Math.max(0, Number(raw)) : 0;
    const pct = (value * 100).toFixed(1);
    return { ...cat, value, pct };
  });
  const total = entries.reduce((sum, item) => sum + item.value, 0);
  return { entries, total };
}

// Geometry says what is above the mask; policy, budget and slew say what can still be scheduled.
export function describeStationVisibility(rec = {}, timeText = "") {
  const visibility = rec.visibility || {};
  let blocked = null;
  if (rec.policy === "CATALOGUE_ONLY") blocked = ["NOT TASKED", "CATALOGUE_ONLY schedules no observations"];
  else if (rec.budget_remaining != null && rec.budget_remaining <= 0) blocked = ["NO BUDGET", "Observation budget exhausted"];
  else if (rec.cooldown_slots_remaining > 0) blocked = ["SLEWING", "Sensor is slewing"];

  const badges = {};
  const aboveMask = [];
  for (const [key, geometry] of Object.entries(visibility)) {
    if (geometry.eligible) {
      aboveMask.push(geometry.norad_id);
      badges[key] = blocked ? { text: `VISIBLE · ${blocked[0]}`, tone: "warn" } : { text: "ELIGIBLE", tone: "ok" };
    } else {
      badges[key] = { text: "BELOW MASK", tone: "warn" };
    }
  }

  const slot = timeText ? `Slot time: ${timeText} · ` : "";
  let note;
  if (blocked) {
    note = `${slot}${blocked[1]}. Eligible: none. Above the mask: ${aboveMask.join(", ") || "none"}.`;
  } else if (aboveMask.length) {
    note = `${slot}Eligible: ${aboveMask.join(", ")}.`;
  } else {
    note = rec.reason || "No target meets the Almaty 15° elevation mask; simulated measurements will not be fabricated.";
  }
  return { badges, note };
}

export function getBenchmarkControlState({
  inFlight = false,
  backendAvailable = true,
  compareLoadingTrials = null,
  comparison = null,
  compareError = null,
} = {}) {
  const trialLoading = inFlight && compareLoadingTrials === 1;
  const mcLoading = inFlight && compareLoadingTrials === 8;
  const trialLabel = trialLoading ? "Comparing (1 Trial)…" : "Compare Policies (1 Trial)";
  const mcLabel = mcLoading ? "Running 8-Trial MC…" : "Compare 8-Trial MC";
  const disabled = Boolean(inFlight || !backendAvailable);

  let modeBadgeText = "NOT RUN";
  let modeBadgeTone = "";
  if (mcLoading) {
    modeBadgeText = "RUNNING 8-TRIAL MC…";
    modeBadgeTone = "busy";
  } else if (trialLoading) {
    modeBadgeText = "RUNNING 1 TRIAL…";
    modeBadgeTone = "busy";
  } else if (comparison?.mode === "PAIRED_MONTE_CARLO") {
    modeBadgeText = `MONTE CARLO · ${comparison.scenario_config?.n_trials ?? "?"} TRIALS`;
  } else if (comparison) {
    modeBadgeText = "SINGLE PAIRED TRIAL";
  }

  let feedbackText = "";
  let feedbackTone = "idle";
  let canJump = Boolean(comparison);
  if (compareError) {
    feedbackText = `Benchmark error: ${compareError}`;
    feedbackTone = "error";
  } else if (mcLoading) {
    feedbackText = "Running 8-trial Monte Carlo benchmark (~15–20 s); existing Step 7B table preserved until results arrive…";
    feedbackTone = "busy";
  } else if (trialLoading) {
    feedbackText = "Running 1-trial 4-policy benchmark…";
    feedbackTone = "busy";
  } else if (comparison?.mode === "PAIRED_MONTE_CARLO") {
    const nTrials = comparison.scenario_config?.n_trials ?? 8;
    const seed = comparison.scenario_config?.experiment_seed;
    const seedPart = seed != null ? `seed ${seed}, ` : "";
    feedbackText = `Step 7B updated: ${nTrials}-trial Monte Carlo (${seedPart}all 4 policies).`;
    feedbackTone = "ok";
  } else if (comparison) {
    const tIdx = comparison.scenario_config?.trial_idx ?? comparison.trial_summary?.trial_idx;
    const seed = comparison.scenario_config?.experiment_seed;
    const parts = [];
    if (tIdx != null) parts.push(`trial ${tIdx}`);
    if (seed != null) parts.push(`seed ${seed}`);
    const detail = parts.length ? ` (${parts.join(", ")})` : "";
    feedbackText = `Step 7B ready: Single paired trial${detail}.`;
    feedbackTone = "ok";
  }

  return {
    trialLabel,
    mcLabel,
    disabled,
    modeBadgeText,
    modeBadgeTone,
    feedbackText,
    feedbackTone,
    canJump,
  };
}

function finiteOrNull(value) {
  if (value === null || value === undefined || value === "") return null;
  const num = Number(value);
  return Number.isFinite(num) ? num : null;
}

function eventObjectMatchesSearch(obj, query) {
  if (!obj || typeof obj !== "object") return false;
  const fields = [
    obj.object_name,
    obj.OBJECT_NAME,
    obj.norad_cat_id,
    obj.NORAD_CAT_ID,
    obj.object_id,
    obj.OBJECT_ID,
  ];
  return fields.some((val) => val !== null && val !== undefined && String(val).toLowerCase().includes(query));
}

function parseConjunctionUtcMs(value) {
  if (typeof value === "number") return Number.isFinite(value) ? value : null;
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  if (!trimmed) return null;
  const hasZone = /([Zz]|[+-]\d{2}:\d{2})$/.test(trimmed);
  const ms = Date.parse(hasZone ? trimmed : `${trimmed}Z`);
  return Number.isFinite(ms) ? ms : null;
}

export function classifyConjunctionEventTemporal(event, nowMs = Date.now()) {
  const refMs = Number.isFinite(Number(nowMs)) ? Number(nowMs) : Date.now();
  const tcaMs = parseConjunctionUtcMs(event?.tca_utc);
  // Strict inequality: upcoming alerts must have TCA strictly later than reference UTC.
  const isUpcoming = tcaMs !== null && tcaMs > refMs;
  const isHistorical = !isUpcoming;

  let maxAgeHours = null;
  let storedWorst = null;
  for (const obj of [event?.object_a, event?.object_b]) {
    if (!obj || typeof obj !== "object") continue;
    const epMs = parseConjunctionUtcMs(obj.epoch ?? obj.EPOCH);
    if (epMs !== null) {
      const ageH = Math.max(0, (refMs - epMs) / 3600000);
      if (maxAgeHours === null || ageH > maxAgeHours) maxAgeHours = ageH;
    }
    const rawLbl = String(obj.data_freshness ?? obj.DATA_FRESHNESS ?? "").trim().toUpperCase();
    if (rawLbl === "STALE") storedWorst = "STALE";
    else if (rawLbl === "AGING" && storedWorst !== "STALE") storedWorst = "AGING";
    else if (rawLbl === "FRESH" && !storedWorst) storedWorst = "FRESH";
  }

  let elementsFreshness = "UNKNOWN";
  if (maxAgeHours !== null) {
    if (maxAgeHours >= 48.0) elementsFreshness = "STALE";
    else if (maxAgeHours >= 24.0) elementsFreshness = "AGING";
    else elementsFreshness = "FRESH";
  } else if (storedWorst) {
    elementsFreshness = storedWorst;
  } else if (event?.pair_elements_freshness) {
    elementsFreshness = String(event.pair_elements_freshness).toUpperCase();
  }

  return {
    tcaMs,
    referenceMs: refMs,
    isUpcoming,
    isHistorical,
    status: isUpcoming ? "UPCOMING" : "HISTORICAL",
    elementsFreshness,
    elementsStale: elementsFreshness === "STALE" || Boolean(event?.elements_stale),
  };
}

export function filterAndSortConjunctionEvents(
  events,
  {
    band = "all",
    sortBy = "miss",
    search = "",
    retaskingOnly = false,
    temporal = "all",
    nowMs = Date.now(),
  } = {},
) {
  if (!Array.isArray(events)) return [];

  const bandNorm = String(band ?? "all").trim().toLowerCase() || "all";
  const sortNorm = String(sortBy ?? "miss").trim().toLowerCase() || "miss";
  const searchNorm = String(search ?? "").trim().toLowerCase();
  const temporalNorm = String(temporal ?? "all").trim().toLowerCase() || "all";
  const onlyRetasking = Boolean(retaskingOnly) || bandNorm === "retasking";

  const filtered = events.filter((event) => {
    if (!event || typeof event !== "object") return false;
    if (temporalNorm === "upcoming" || temporalNorm === "historical") {
      const temp = classifyConjunctionEventTemporal(event, nowMs);
      if (temporalNorm === "upcoming" && !temp.isUpcoming) return false;
      if (temporalNorm === "historical" && temp.isUpcoming) return false;
    }
    if (onlyRetasking && !event.retasking_supported) return false;
    if (!onlyRetasking && bandNorm !== "all") {
      const riskText = String(event.risk_band ?? "").toLowerCase();
      if (!riskText.includes(bandNorm)) return false;
    }
    if (searchNorm) {
      const matchA = eventObjectMatchesSearch(event.object_a, searchNorm);
      const matchB = eventObjectMatchesSearch(event.object_b, searchNorm);
      if (!matchA && !matchB) return false;
    }
    return true;
  });

  return [...filtered].sort((a, b) => {
    if (sortNorm === "tca") {
      const ta = Date.parse(a?.tca_utc);
      const tb = Date.parse(b?.tca_utc);
      const va = Number.isFinite(ta) ? ta : Number.POSITIVE_INFINITY;
      const vb = Number.isFinite(tb) ? tb : Number.POSITIVE_INFINITY;
      return va - vb;
    }
    if (sortNorm === "velocity") {
      const va = finiteOrNull(a?.relative_velocity_km_s);
      const vb = finiteOrNull(b?.relative_velocity_km_s);
      const na = va !== null ? va : Number.NEGATIVE_INFINITY;
      const nb = vb !== null ? vb : Number.NEGATIVE_INFINITY;
      return nb - na;
    }
    const ma = finiteOrNull(a?.miss_distance_km);
    const mb = finiteOrNull(b?.miss_distance_km);
    const na = ma !== null ? ma : Number.POSITIVE_INFINITY;
    const nb = mb !== null ? mb : Number.POSITIVE_INFINITY;
    return na - nb;
  });
}

export function formatN2YOComparisonSummary(n2yoPayload, sgp4Object = null) {
  if (!n2yoPayload || typeof n2yoPayload !== "object") {
    return "EXTERNAL N2YO: NOT CONFIGURED — No comparison payload available.";
  }

  if (n2yoPayload.available !== true) {
    const reason = String(n2yoPayload.reason || n2yoPayload.error || "Unavailable").trim();
    if (/not configured/i.test(reason)) {
      return `EXTERNAL N2YO: NOT CONFIGURED — ${reason}`;
    }
    return `EXTERNAL N2YO: Unavailable — ${reason}`;
  }

  const geo = n2yoPayload.geodetic && typeof n2yoPayload.geodetic === "object"
    ? n2yoPayload.geodetic
    : n2yoPayload;
  const lat = finiteOrNull(geo.lat_deg);
  const lon = finiteOrNull(geo.lon_deg);
  const alt = finiteOrNull(geo.alt_km);
  const latText = lat !== null ? `${lat.toFixed(2)}°` : "—";
  const lonText = lon !== null ? `${lon.toFixed(2)}°` : "—";
  const altText = alt !== null ? `${alt.toFixed(1)} km` : "—";
  const tsText = n2yoPayload.timestamp_utc ? formatUtcCompact(n2yoPayload.timestamp_utc) : "—";

  const base = `EXTERNAL N2YO: Lat ${latText}, Lon ${lonText}, Alt ${altText} @ ${tsText}`;
  const sgp4Ts = sgp4Object?.propagations?.current_utc?.timestamp;
  if (sgp4Ts) {
    return `${base} · SGP4 ref @ ${formatUtcCompact(sgp4Ts)}`;
  }
  return base;
}

export function normalizeMultiSensorRows(fusionPayload) {
  if (!fusionPayload?.comparison_runs) return [];
  const order = [
    "PRIOR",
    "OPTICAL_ONLY",
    "RADAR_ONLY",
    "LIDAR_ONLY",
    "OPTICAL_RADAR",
    "OPTICAL_RADAR_LIDAR",
  ];
  const selectedName = fusionPayload.selected_fusion?.selected_mode_name;
  const comparisonKey = fusionPayload.selected_fusion?.comparison_key;
  const matchesSelected = (id) =>
    id === comparisonKey || id === selectedName || (selectedName && id === `${selectedName}_ONLY`);

  const rows = order
    .filter((id) => fusionPayload.comparison_runs[id])
    .map((id) => {
      const r = fusionPayload.comparison_runs[id];
      return {
        mode: id,
        selected: Boolean(matchesSelected(id)),
        updates: Number(r.updates_processed ?? 0),
        totalDof: r.total_measurement_dof != null ? Number(r.total_measurement_dof) : 0,
        posErrKm: Number(r.tca_pos_error_km),
        velErrKmS: Number(r.tca_vel_error_km_s),
        posSigKm: Number(r.tca_pos_rss_sigma_km),
        velSigKmS: Number(r.tca_vel_rss_sigma_km_s),
        meanNormalizedNis: r.mean_normalized_nis != null ? Number(r.mean_normalized_nis) : null,
        meanNis: r.mean_nis != null ? Number(r.mean_nis) : null,
        isPsd: Boolean(r.posterior_is_psd),
      };
    });

  const matchedAny = rows.some((r) => r.selected);
  if (fusionPayload.selected_fusion && selectedName && !matchedAny) {
    const r = fusionPayload.selected_fusion;
    rows.push({
      mode: selectedName,
      selected: true,
      updates: Number(r.updates_processed ?? 0),
      totalDof: r.total_measurement_dof != null ? Number(r.total_measurement_dof) : 0,
      posErrKm: Number(r.tca_pos_error_km),
      velErrKmS: Number(r.tca_vel_error_km_s),
      posSigKm: Number(r.tca_pos_rss_sigma_km),
      velSigKmS: Number(r.tca_vel_rss_sigma_km_s),
      meanNormalizedNis: r.mean_normalized_nis != null ? Number(r.mean_normalized_nis) : null,
      meanNis: r.mean_nis != null ? Number(r.mean_nis) : null,
      isPsd: Boolean(r.posterior_is_psd),
    });
  }
  return rows;
}

export function filterTrackingAssociations(associations, filterMode = "all") {
  if (!Array.isArray(associations)) return [];
  const mode = String(filterMode || "all").toLowerCase();
  if (mode === "accepted") return associations.filter((a) => Boolean(a.ekf_updated));
  if (mode === "ambiguous") return associations.filter((a) => Boolean(a.ambiguous));
  if (mode === "rejected") {
    return associations.filter(
      (a) => !a.ekf_updated && (a.assigned_track_id == null || Boolean(a.rejection_reason))
    );
  }
  return associations;
}

export const UKF_SCENARIO_LABELS = {
  nominal_leo: "Nominal LEO",
  poor_initial_estimate: "Poor Initial Estimate",
  eccentric_orbit: "Eccentric Orbit",
  longer_arc: "Longer Sparse Arc",
  angular_wraparound: "Angular Wraparound",
  noisy_outage: "Noisy Outage",
};

export function normalizeUkfComparisonRows(ukfPayload) {
  const cmp = ukfPayload?.latest_comparison || ukfPayload;
  if (!cmp?.estimators) return [];
  const order = ["ekf", "ukf"];
  const labels = { ekf: "EKF (Joseph)", ukf: "UKF (Scaled UT)" };
  return order
    .filter((id) => cmp.estimators[id])
    .map((id) => {
      const m = cmp.estimators[id];
      return {
        estimator: id,
        label: labels[id] || id.toUpperCase(),
        posRmseKm: Number(m.pos_rmse_km),
        velRmseKmS: Number(m.vel_rmse_km_s),
        meanNees: Number(m.mean_nees),
        neesConsistencyRate: Number(m.nees_consistency_rate),
        meanNormalizedNis: m.mean_normalized_nis != null ? Number(m.mean_normalized_nis) : null,
        totalGated: Number(m.total_gated ?? 0),
        totalFailedUpdates: Number(m.total_failed_updates ?? 0),
        repairedTrials: Number(m.repaired_trials ?? 0),
        allPsd: Boolean(m.all_psd),
        meanRuntimeMs: Number(m.mean_runtime_ms),
      };
    });
}

export const ANOMALY_CLASS_BADGE = {
  NORMAL: "ok",
  ISOLATED_OUTLIER: "warn",
  PERSISTENT_RESIDUAL_CHANGE: "warn",
  SENSOR_ANOMALY: "warn",
  ORBITAL_ANOMALY_CANDIDATE: "alert",
  INSUFFICIENT_EVIDENCE: "neutral",
};

export function anomalyClassificationTone(cls) {
  return ANOMALY_CLASS_BADGE[String(cls || "NORMAL").toUpperCase()] || "neutral";
}

export function buildAnomalyTimelineSvg(timeline = [], config = {}) {
  if (!Array.isArray(timeline) || !timeline.length) {
    return '<div class="rt-empty-msg">No time-series points available yet.</div>';
  }
  const w = 680;
  const h = 155;
  const padL = 36;
  const padR = 14;
  const padT = 16;
  const padB = 22;
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;
  const n = timeline.length;
  const xFor = (i) => padL + (n === 1 ? plotW / 2 : (i / (n - 1)) * plotW);

  const nnisVals = timeline.map((p) => Number(p.normalized_nis || 0));
  const cusumVals = timeline.map((p) => Math.max(Number(p.cusum_pos || 0), Number(p.cusum_neg || 0), Number(p.cusum_mag || 0)));
  const glrVals = timeline.map((p) => Number(p.glr_stat || 0));
  const resVals = timeline.map((p) => (Array.isArray(p.residual) ? Math.hypot(...p.residual.map(Number)) : 0));

  const glrThr = Number(config?.glr_threshold || 11.5);
  const cusumThr = Number(config?.cusum_h || 4.5);
  const yMax = Math.max(glrThr * 1.15, cusumThr * 1.2, 6, ...nnisVals, ...cusumVals, ...glrVals);
  const yFor = (val) => padT + plotH - Math.min(1, Math.max(0, Number(val || 0) / yMax)) * plotH;

  const polyline = (vals) =>
    vals.map((v, i) => `${xFor(i).toFixed(1)},${yFor(v).toFixed(1)}`).join(" ");

  const cpTimestamps = new Set(
    timeline.map((p) => p.changepoint_timestamp_utc).filter(Boolean)
  );
  const cpLines = timeline
    .map((p, i) =>
      cpTimestamps.has(p.timestamp)
        ? `<line x1="${xFor(i).toFixed(1)}" y1="${padT}" x2="${xFor(i).toFixed(1)}" y2="${padT + plotH}" stroke="#e07070" stroke-width="1.5" stroke-dasharray="3,2" />`
        : ""
    )
    .join("");

  const maxRes = Math.max(1e-6, ...resVals);
  const dots = timeline
    .map((p, i) => {
      const tone = p.classification === "ORBITAL_ANOMALY_CANDIDATE"
        ? "#ff6b6b"
        : p.classification === "ISOLATED_OUTLIER" || p.classification === "SENSOR_ANOMALY"
          ? "#e6c173"
          : "#68d4df";
      const rScaledY = padT + plotH - Math.min(1, resVals[i] / maxRes) * (plotH * 0.6);
      return `<circle cx="${xFor(i).toFixed(1)}" cy="${rScaledY.toFixed(1)}" r="2.2" fill="${tone}" opacity="0.85" />`;
    })
    .join("");

  return `
    <svg class="rt-anom-svg" viewBox="0 0 ${w} ${h}" role="img" aria-label="Normalized NIS, CUSUM, GLR, and residual trace">
      <line x1="${padL}" y1="${padT + plotH}" x2="${w - padR}" y2="${padT + plotH}" stroke="rgba(255,255,255,0.22)" />
      <line x1="${padL}" y1="${yFor(glrThr).toFixed(1)}" x2="${w - padR}" y2="${yFor(glrThr).toFixed(1)}" stroke="rgba(217,134,134,0.45)" stroke-dasharray="4,3" />
      <line x1="${padL}" y1="${yFor(cusumThr).toFixed(1)}" x2="${w - padR}" y2="${yFor(cusumThr).toFixed(1)}" stroke="rgba(215,181,110,0.45)" stroke-dasharray="2,3" />
      ${cpLines}
      <polyline fill="none" stroke="#68d4df" stroke-width="1.6" points="${polyline(nnisVals)}" />
      <polyline fill="none" stroke="#d7b56e" stroke-width="1.8" points="${polyline(cusumVals)}" />
      <polyline fill="none" stroke="#d98686" stroke-width="1.8" points="${polyline(glrVals)}" />
      ${dots}
      <text x="${padL + 4}" y="12" fill="#9eb0c2" font-size="9">Max=${yMax.toFixed(1)} | Cyan: NormNIS · Amber: CUSUM · Red: GLR · Dashed Vert: Change-point · Dots: Sensor Residual</text>
      <text x="4" y="${padT + 8}" fill="#9eb0c2" font-size="8">${yMax.toFixed(0)}</text>
      <text x="12" y="${padT + plotH}" fill="#9eb0c2" font-size="8">0</text>
    </svg>`;
}

export function formatMlGateStatus(pred) {
  if (!pred) return { badgeClass: "neutral", label: "IDLE" };
  if (pred.fallback_to_baseline || Number(pred.gate_weight || 0) === 0) {
    return { badgeClass: "warn", label: "FALLBACK TO BASELINE (g = 0.00)" };
  }
  const g = Number(pred.gate_weight || 0);
  if (g >= 0.8) {
    return { badgeClass: "ok", label: `ML GATED ACTIVE (g = ${g.toFixed(3)})` };
  }
  return { badgeClass: "cyan", label: `PARTIAL DAMPED GATE (g = ${g.toFixed(3)})` };
}

export function formatPlannerConstraintBadge(validation) {
  if (!validation) return { badgeClass: "neutral", label: "PENDING" };
  return validation.valid
    ? { badgeClass: "ok", label: "0 CONSTRAINT VIOLATIONS" }
    : { badgeClass: "alert", label: `${validation.violation_count ?? 1} VIOLATION(S)` };
}

export function formatTrackingCandidateSummary(candidates = []) {
  if (!Array.isArray(candidates) || !candidates.length) return "No eligible candidates";
  return candidates
    .slice(0, 2)
    .map((c) => {
      const nisPart = c.normalized_nis != null ? `NIS/dof ${Number(c.normalized_nis).toFixed(2)}` : "NIS —";
      const probPart = c.association_probability != null ? ` · P ${(Number(c.association_probability) * 100).toFixed(0)}%` : "";
      const gateTag = c.accepted ? "IN" : "OUT";
      return `${c.track_id} [${gateTag}] (${nisPart}${probPart})`;
    })
    .join(" | ");
}
