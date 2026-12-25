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
      reason: "CATALOGUE_ONLY policy schedules zero simulated LiDAR observations.",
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
      return `Selected ${targetLabel} under DECISION_IMPACT: expected entropy reduction of the separation band (at the fixed catalogue TCA, not at closest approach) ${miSel} nats (Δσ²_miss ${dvSel} km²) exceeds ${noradMap[other]} (${miOth} nats, Δσ²_miss ${dvOth} km²).`;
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

export function filterAndSortConjunctionEvents(
  events,
  { band = "all", sortBy = "miss", search = "", retaskingOnly = false } = {},
) {
  if (!Array.isArray(events)) return [];

  const bandNorm = String(band ?? "all").trim().toLowerCase() || "all";
  const sortNorm = String(sortBy ?? "miss").trim().toLowerCase() || "miss";
  const searchNorm = String(search ?? "").trim().toLowerCase();
  const onlyRetasking = Boolean(retaskingOnly) || bandNorm === "retasking";

  const filtered = events.filter((event) => {
    if (!event || typeof event !== "object") return false;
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
