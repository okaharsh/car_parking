/**
 * Unified Frontend Data Model, Filtering & Preference Store for Intelligent Retasking.
 * Derives every view section (Overview, Targets, Sensors, Schedule, Impact & Analysis)
 * from a single canonical backend snapshot — zero duplicated state, zero fabricated values.
 */

export const RT_SECTIONS = ["overview", "targets", "sensors", "schedule", "impact"];
export const RT_AUDIENCE_MODES = ["beginner", "researcher"];
export const RT_PREFS_STORAGE_KEY = "sanjaya.retasking.uiPrefs.v2";

export const DEFAULT_UI_PREFS = Object.freeze({
  activeSection: "overview",
  audienceMode: "beginner",
  selectedTargetId: null,
  filters: {
    sensorType: "all",
    targetId: "all",
    priorityTier: "all",
    timeWindow: "all",
    scheduleStatus: "all",
  },
  viewModes: {
    overviewSensors: "chart",
    overviewPriorities: "chart",
    targetsView: "table",
    sensorsView: "timeline",
    scheduleView: "timeline",
    eigView: "chart",
  },
  hiddenGroups: {
    causalDetails: false,
    constraintsGuide: false,
    advancedEstimation: false,
  },
});

export function loadUiPrefs(storage = null) {
  const store = storage || (typeof globalThis !== "undefined" ? globalThis.localStorage : null);
  const base = structuredCloneCompat(DEFAULT_UI_PREFS);
  if (!store || typeof store.getItem !== "function") return base;
  try {
    const raw = store.getItem(RT_PREFS_STORAGE_KEY);
    if (!raw) return base;
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object") return base;
    if (RT_SECTIONS.includes(parsed.activeSection)) base.activeSection = parsed.activeSection;
    if (RT_AUDIENCE_MODES.includes(parsed.audienceMode)) base.audienceMode = parsed.audienceMode;
    if (typeof parsed.selectedTargetId === "string" || parsed.selectedTargetId == null) {
      base.selectedTargetId = parsed.selectedTargetId ?? null;
    }
    if (parsed.filters && typeof parsed.filters === "object") {
      base.filters = { ...base.filters, ...parsed.filters };
    }
    if (parsed.viewModes && typeof parsed.viewModes === "object") {
      base.viewModes = { ...base.viewModes, ...parsed.viewModes };
    }
    if (parsed.hiddenGroups && typeof parsed.hiddenGroups === "object") {
      base.hiddenGroups = { ...base.hiddenGroups, ...parsed.hiddenGroups };
    }
  } catch {
    // Ignore malformed localStorage payload and fall back to defaults
  }
  return base;
}

export function saveUiPrefs(prefs, storage = null) {
  const store = storage || (typeof globalThis !== "undefined" ? globalThis.localStorage : null);
  if (!store || typeof store.setItem !== "function") return false;
  try {
    store.setItem(RT_PREFS_STORAGE_KEY, JSON.stringify(prefs));
    return true;
  } catch {
    return false;
  }
}

function structuredCloneCompat(obj) {
  return JSON.parse(JSON.stringify(obj));
}

function cleanTrackIdentityMap(state, trackingSummary, trackingMetrics) {
  const map = new Map();
  const sc = state?.scenario || {};
  if (sc.norad_a) {
    map.set(String(sc.norad_a), {
      trackId: "TRK-30802",
      key: "object_a",
      noradId: Number(sc.norad_a),
      name: sc.name_a || `NORAD ${sc.norad_a}`,
    });
  }
  if (sc.norad_b) {
    map.set(String(sc.norad_b), {
      trackId: "TRK-33741",
      key: "object_b",
      noradId: Number(sc.norad_b),
      name: sc.name_b || `NORAD ${sc.norad_b}`,
    });
  }
  const trackRows = trackingSummary?.tracks || trackingMetrics?.tracks || [];
  for (const tr of trackRows) {
    if (tr?.norad_id != null) {
      map.set(String(tr.norad_id), {
        trackId: tr.track_id || `TRK-${tr.norad_id}`,
        noradId: Number(tr.norad_id),
        name: tr.object_name || map.get(String(tr.norad_id))?.name || `NORAD ${tr.norad_id}`,
        lifecycleState: tr.lifecycle_state || null,
        posSigmaKm: tr.pos_rss_sigma_km ?? null,
        velSigmaKmS: tr.vel_rss_sigma_km_s ?? null,
        sensorsSeen: tr.sensors_seen || [],
        hits: tr.observation_count ?? tr.hits ?? null,
        rejections: tr.rejected_count ?? tr.rejections ?? null,
      });
    }
  }
  return map;
}

export function buildUnifiedTargets({
  state = null,
  plannerSchedule = null,
  trackingSummary = null,
  trackingMetrics = null,
  anomalyRun = null,
  anomalyOverview = null,
}) {
  const plan = plannerSchedule || null;
  const priorities = Array.isArray(plan?.priorities) ? plan.priorities : [];
  const opportunities = Array.isArray(plan?.opportunities) ? plan.opportunities : [];
  const schedule = Array.isArray(plan?.schedule) ? plan.schedule : [];
  const detObjs = state?.causal_anomaly_detector?.objects || {};
  const trackByNorad = cleanTrackIdentityMap(state, trackingSummary, trackingMetrics);
  const trackList = trackingSummary?.tracks || [];
  const anomCandidates = anomalyRun?.tracks || anomalyOverview?.tracks || [];

  const rows = [];
  const seenTracks = new Set();

  for (const p of priorities) {
    const tid = String(p.track_id);
    seenTracks.add(tid);
    const norad = p.norad_id != null ? Number(p.norad_id) : null;
    const tInfo = norad != null ? trackByNorad.get(String(norad)) : null;
    const trkMatch = trackList.find((t) => t.track_id === tid) || null;
    const anomMatch = anomCandidates.find((a) => a.track_id === tid) || null;
    const objKey = norad === Number(state?.scenario?.norad_a)
      ? "object_a"
      : norad === Number(state?.scenario?.norad_b)
        ? "object_b"
        : null;
    const causalDet = objKey ? detObjs[objKey] : null;

    const targetOpps = opportunities.filter((o) => String(o.track_id) === tid);
    const feasibleOpps = targetOpps.filter((o) => Boolean(o.feasible));
    const scheduledOpps = schedule.filter((s) => String(s.track_id) === tid);
    const bestOpp = [...feasibleOpps].sort(
      (a, b) => Number(b.eig_logdet_nats || 0) - Number(a.eig_logdet_nats || 0)
    )[0] || null;

    const score = Number(p.priority_score ?? 0);
    const tier = score >= 0.65 ? "high" : score >= 0.35 ? "medium" : "low";

    rows.push({
      trackId: tid,
      noradId: norad,
      objectName: p.object_name || tInfo?.name || trkMatch?.object_name || tid,
      lifecycleState: p.lifecycle_state || trkMatch?.lifecycle_state || "UNKNOWN",
      priorityScore: Number.isFinite(score) ? score : null,
      priorityTier: tier,
      needsAttention: score >= 0.45 || p.anomaly_classification !== "NORMAL" || Boolean(causalDet?.anomaly_flagged),
      covAvailable: p.cov_available !== false && p.pos_rss_sigma_km != null,
      posSigmaKm: p.pos_rss_sigma_km ?? trkMatch?.pos_rss_sigma_km ?? null,
      velSigmaKmS: trkMatch?.vel_rss_sigma_km_s ?? null,
      predictedGrowthKm: p.predicted_sigma_growth_km ?? null,
      conjunctionTcaUtc: p.conjunction_tca_utc || state?.scenario?.baseline_reconciliation?.tca_utc || null,
      timeToTcaSeconds: p.time_to_tca_seconds ?? null,
      anomalyClassification: p.anomaly_classification || anomMatch?.classification || (causalDet?.anomaly_flagged ? "CAUSAL_NIS_FLAGGED" : "NORMAL"),
      causalNisPeak: causalDet?.max_persistent_nis_pre ?? null,
      causalTriggerOffsetS: causalDet?.trigger_offset_seconds ?? null,
      glrPeak: anomMatch?.max_glr_stat ?? null,
      cusumPeak: anomMatch?.max_cusum_mag ?? null,
      components: p.components || null,
      explanation: p.explanation || "Priority computed from predicted uncertainty, growth, conjunction relevance, and track lifecycle.",
      feasibleOpportunities: feasibleOpps.length,
      totalOpportunities: targetOpps.length,
      scheduledCount: scheduledOpps.length,
      maxExpectedEigNats: p.max_expected_eig_nats ?? (bestOpp ? Number(bestOpp.eig_logdet_nats || 0) : 0),
      recommendedOpportunity: bestOpp,
      opportunities: targetOpps,
      scheduledItems: scheduledOpps,
      provenance: p.provenance || "PREDICTED",
    });
  }

  // Fallback before Phase 5 schedule is loaded: represent Stage 3A scenario pair without fabricating priorities
  if (!rows.length && state?.scenario) {
    const sc = state.scenario;
    const recScores = state.next_recommendation?.candidate_scores || {};
    for (const [objKey, noradField, nameField] of [
      ["object_a", "norad_a", "name_a"],
      ["object_b", "norad_b", "name_b"],
    ]) {
      const nid = sc[noradField];
      if (!nid) continue;
      const tid = `TRK-${nid}`;
      if (seenTracks.has(tid)) continue;
      const causalDet = detObjs[objKey] || null;
      const candScore = recScores[objKey] || null;
      rows.push({
        trackId: tid,
        noradId: Number(nid),
        objectName: sc[nameField] || `NORAD ${nid}`,
        lifecycleState: "TRACKED_PAIR",
        priorityScore: null,
        priorityTier: causalDet?.anomaly_flagged ? "high" : "medium",
        needsAttention: Boolean(causalDet?.anomaly_flagged) || state.next_recommendation?.selected_target === objKey,
        covAvailable: candScore?.local_pos_trace_km2 != null,
        posSigmaKm: candScore?.local_pos_trace_km2 != null ? Math.sqrt(Number(candScore.local_pos_trace_km2)) : null,
        velSigmaKmS: null,
        predictedGrowthKm: null,
        conjunctionTcaUtc: sc.baseline_reconciliation?.tca_utc || null,
        timeToTcaSeconds: null,
        anomalyClassification: causalDet?.anomaly_flagged ? "CAUSAL_NIS_FLAGGED" : "NORMAL",
        causalNisPeak: causalDet?.max_persistent_nis_pre ?? null,
        causalTriggerOffsetS: causalDet?.trigger_offset_seconds ?? null,
        glrPeak: null,
        cusumPeak: null,
        components: null,
        explanation: candScore
          ? `Stage 2C candidate: EIG ${Number(candScore.mi_score_nats || 0).toFixed(4)} nats · local trace ${Number(candScore.local_pos_trace_km2 || 0).toFixed(3)} km²`
          : "Awaiting planner priority evaluation.",
        feasibleOpportunities: state.next_recommendation?.eligible_targets?.includes(objKey) ? 1 : 0,
        totalOpportunities: 1,
        scheduledCount: 0,
        maxExpectedEigNats: candScore?.mi_score_nats ?? null,
        recommendedOpportunity: null,
        opportunities: [],
        scheduledItems: [],
        provenance: "PREDICTED",
      });
    }
  }

  rows.sort((a, b) => (b.priorityScore ?? -1) - (a.priorityScore ?? -1) || a.trackId.localeCompare(b.trackId));
  return rows;
}

export function buildUnifiedSensors(plannerSchedule = null, state = null) {
  const plan = plannerSchedule || null;
  const sensorsStatus = Array.isArray(plan?.sensors_status) ? plan.sensors_status : [];
  const opportunities = Array.isArray(plan?.opportunities) ? plan.opportunities : [];
  const schedule = Array.isArray(plan?.schedule) ? plan.schedule : [];

  if (!sensorsStatus.length) {
    // Fallback to known Almaty LiDAR station metadata if Phase 5 plan has not completed yet
    const st = state?.scenario?.station;
    return [
      {
        sensorId: "OPTICAL_PENDING",
        sensorType: "optical",
        label: "Optical (Terminator / Dark Sky)",
        station: "Pending planner scan",
        available: null,
        maxObservations: null,
        assignedObservations: 0,
        remainingCapacity: null,
        feasibleCount: 0,
        totalOpps: 0,
        assignedTargets: [],
        constraintsText: "Sunlight/twilight solar depression + Earth-shadow eclipse + >=20 deg elevation",
      },
      {
        sensorId: "RADAR_PENDING",
        sensorType: "radar",
        label: "Radar (Range & Doppler)",
        station: "Pending planner scan",
        available: null,
        maxObservations: null,
        assignedObservations: 0,
        remainingCapacity: null,
        feasibleCount: 0,
        totalOpps: 0,
        assignedTargets: [],
        constraintsText: "All-weather horizon mask + slew turnaround + max capacity",
      },
      {
        sensorId: "LIDAR_ALMATY_SIM",
        sensorType: "lidar",
        label: "LiDAR (Two-Way Range)",
        station: st?.name || "Almaty",
        available: state?.next_recommendation?.visibility_available ?? null,
        maxObservations: state?.session_config?.max_observations ?? null,
        assignedObservations: state?.progress?.total_observations_executed ?? 0,
        remainingCapacity: state?.progress?.budget_remaining ?? null,
        feasibleCount: state?.next_recommendation?.eligible_targets?.length ?? 0,
        totalOpps: 2,
        assignedTargets: [],
        constraintsText: `Horizon >=${st?.elevation_mask_deg ?? 15} deg + high-precision range gate`,
      },
    ];
  }

  return sensorsStatus.map((s) => {
    const sid = String(s.sensor_id || `${s.sensor_type}_sensor`);
    const stype = String(s.sensor_type || "unknown").toLowerCase();
    const sensorOpps = opportunities.filter((o) => String(o.sensor_id) === sid || String(o.sensor_type).toLowerCase() === stype);
    const feasOpps = sensorOpps.filter((o) => Boolean(o.feasible));
    const schedOpps = schedule.filter((o) => String(o.sensor_id) === sid || String(o.sensor_type).toLowerCase() === stype);
    const assignedTargets = [...new Set(schedOpps.map((o) => String(o.track_id)))];
    return {
      sensorId: sid,
      sensorType: stype,
      label: stype === "optical" ? "Optical (Az/El)" : stype === "radar" ? "Radar (Range/Doppler)" : stype === "lidar" ? "LiDAR (Two-Way Range)" : sid,
      station: s.station || "Simulated Site",
      available: Boolean(s.available),
      maxObservations: s.max_observations ?? null,
      assignedObservations: s.assigned_observations ?? schedOpps.length,
      remainingCapacity: s.remaining_capacity ?? (s.max_observations != null ? Math.max(0, s.max_observations - schedOpps.length) : null),
      feasibleCount: feasOpps.length,
      totalOpps: sensorOpps.length,
      minElevationDeg: s.min_elevation_deg ?? null,
      slewRateDegPerS: s.slew_rate_deg_s ?? null,
      requiresDarkness: Boolean(s.requires_darkness),
      assignedTargets,
      constraintsText: [
        s.min_elevation_deg != null ? `El >= ${s.min_elevation_deg}°` : null,
        s.slew_rate_deg_s != null ? `Slew ${s.slew_rate_deg_s}°/s` : null,
        s.requires_darkness ? "Darkness + sunlit target required" : "No darkness constraint configured",
      ].filter(Boolean).join(" · "),
    };
  });
}

export function filterTargets(targets = [], filters = {}) {
  return targets.filter((t) => {
    if (filters.targetId && filters.targetId !== "all" && t.trackId !== filters.targetId) {
      return false;
    }
    if (filters.priorityTier && filters.priorityTier !== "all" && t.priorityTier !== filters.priorityTier) {
      return false;
    }
    if (filters.sensorType && filters.sensorType !== "all") {
      const hasSensor = (t.opportunities || []).some(
        (o) => String(o.sensor_type || "").toLowerCase() === filters.sensorType && o.feasible
      );
      if ((t.opportunities || []).length > 0 && !hasSensor) return false;
    }
    return true;
  });
}

export function filterOpportunities(opportunities = [], filters = {}) {
  const winLimitSec = filters.timeWindow === "15m" ? 900 : filters.timeWindow === "30m" ? 1800 : filters.timeWindow === "60m" ? 3600 : null;
  return opportunities.filter((o) => {
    if (filters.sensorType && filters.sensorType !== "all" && String(o.sensor_type || "").toLowerCase() !== filters.sensorType) {
      return false;
    }
    if (filters.targetId && filters.targetId !== "all" && String(o.track_id) !== filters.targetId) {
      return false;
    }
    if (winLimitSec != null && o.start_offset_s != null && Number(o.start_offset_s) > winLimitSec) {
      return false;
    }
    if (filters.scheduleStatus && filters.scheduleStatus !== "all") {
      const st = String(o.status || (o.feasible ? "AVAILABLE" : "REJECTED")).toUpperCase();
      if (filters.scheduleStatus === "scheduled" && st !== "SCHEDULED" && st !== "COMPLETED") return false;
      if (filters.scheduleStatus === "completed" && st !== "COMPLETED") return false;
      if (filters.scheduleStatus === "rejected" && o.feasible && st !== "REJECTED") return false;
      if (filters.scheduleStatus === "available" && !o.feasible) return false;
    }
    return true;
  });
}

export function buildMissionNarrative({ state = null, plannerSchedule = null, targets = [], sensors = [] }) {
  if (!state && !plannerSchedule) {
    return {
      headline: "Waiting for mission telemetry from SANJAYA backend.",
      bullets: ["Load or refresh the Retasking session to inspect targets, sensors, and recommendations."],
    };
  }
  const sc = state?.scenario || {};
  const detObjs = state?.causal_anomaly_detector?.objects || {};
  const flaggedNames = ["object_a", "object_b"]
    .filter((k) => detObjs[k]?.anomaly_flagged)
    .map((k) => (k === "object_a" ? `${sc.name_a || "Object A"} (${sc.norad_a})` : `${sc.name_b || "Object B"} (${sc.norad_b})`));

  const rec = state?.next_recommendation || {};
  const policy = state?.active_policy || plannerSchedule?.mode || "DECISION_IMPACT";
  const recTargetName = rec.selected_norad_id
    ? `NORAD ${rec.selected_norad_id}`
    : targets[0]?.trackId || "No target selected";

  const sched = plannerSchedule?.schedule || [];
  const feasCount = plannerSchedule?.feasible_opportunities_count ?? null;
  const availSensors = sensors.filter((s) => s.available === true).length;

  const bullets = [
    `Monitoring conjunction pair ${sc.name_a || "Object A"} (${sc.norad_a ?? "—"}) and ${sc.name_b || "Object B"} (${sc.norad_b ?? "—"}) using PUBLIC OMM priors and PREDICTED Cowell+J2 orbits.`,
    flaggedNames.length
      ? `Causal pre-pass detector flagged a residual deviation on ${flaggedNames.join(" & ")} (non-confirmed maneuver-like evidence; velocity uncertainty inflated once).`
      : "No causal orbital anomaly flagged in pre-pass NIS screening; nominal covariance priors apply.",
    rec.can_observe
      ? `${policy} currently recommends observing ${recTargetName} next because it yields the largest expected decision impact under current station geometry.`
      : `Current Stage 2C slot is not executable (${rec.reason || "visibility or budget constraint"}).`,
    plannerSchedule
      ? `Multi-sensor planner (${plannerSchedule.mode}) scheduled ${sched.length} observation(s) across ${availSensors} available simulated sensors from ${feasCount ?? 0} feasible opportunities (${plannerSchedule.constraint_validation?.violation_count ?? 0} constraint violations).`
      : "Multi-sensor schedule optimization is loading…",
  ];

  const headline = rec.can_observe
    ? `Recommended next action: observe ${recTargetName} under ${policy} to reduce 3D screening ambiguity.`
    : flaggedNames.length
      ? `Causal anomaly flagged on ${flaggedNames.join(" & ")}; inspect target priorities and upcoming sensor windows.`
      : `Monitoring ${targets.length} active track(s) with ${availSensors} simulated sensor asset(s).`;

  return { headline, bullets };
}

export function buildUnifiedRetaskingModel({
  state = null,
  plannerSchedule = null,
  trackingSummary = null,
  trackingMetrics = null,
  anomalyRun = null,
  anomalyOverview = null,
  selectedTargetId = null,
  filters = DEFAULT_UI_PREFS.filters,
}) {
  const targets = buildUnifiedTargets({
    state,
    plannerSchedule,
    trackingSummary,
    trackingMetrics,
    anomalyRun,
    anomalyOverview,
  });
  const sensors = buildUnifiedSensors(plannerSchedule, state);
  const filteredTargets = filterTargets(targets, filters);
  const activeTarget =
    targets.find((t) => t.trackId === selectedTargetId) ||
    filteredTargets[0] ||
    targets[0] ||
    null;

  const schedule = Array.isArray(plannerSchedule?.schedule) ? plannerSchedule.schedule : [];
  const rawOpps = Array.isArray(plannerSchedule?.opportunities) ? plannerSchedule.opportunities : [];
  const schedByOppId = new Map(schedule.map((s) => [String(s.opportunity_id), s]));
  const recommendedOppId = activeTarget?.recommendedOpportunity?.opportunity_id || null;

  const unifiedOpportunities = rawOpps.map((o) => {
    const schedItem = schedByOppId.get(String(o.opportunity_id));
    let visualState = "UNAVAILABLE";
    if (schedItem) {
      visualState = String(schedItem.status || "SCHEDULED").toUpperCase() === "COMPLETED" ? "COMPLETED" : "SCHEDULED";
    } else if (o.opportunity_id && o.opportunity_id === recommendedOppId && o.feasible) {
      visualState = "RECOMMENDED";
    } else if (!o.feasible) {
      visualState = "REJECTED";
    } else {
      visualState = "AVAILABLE";
    }
    return {
      ...o,
      status: visualState,
      locked: Boolean(schedItem?.locked),
      slew_required_seconds: schedItem?.slew_required_seconds ?? o.slew_required_seconds ?? 0,
      selection_reason: schedItem?.selection_reason || null,
    };
  });

  const filteredOpportunities = filterOpportunities(unifiedOpportunities, filters);
  const filteredSchedule = filterOpportunities(
    schedule.map((s) => ({ ...s, feasible: true })),
    filters
  );

  const violations = plannerSchedule?.constraint_validation?.violation_count ?? null;
  // Utilisation must divide by the budget this schedule was planned with, not the closed-loop session budget.
  const maxObs = plannerSchedule?.global_max_observations ?? state?.session_config?.max_observations ?? null;
  const scheduledObsCount = plannerSchedule
    ? schedule.length
    : state?.progress?.total_observations_executed ?? 0;
  const executedObsCount = Number(state?.progress?.total_observations_executed ?? 0);
  const executionBudget = state?.session_config?.max_observations ?? maxObs ?? null;
  const budgetRemaining = state?.progress?.budget_remaining != null
    ? Number(state.progress.budget_remaining)
    : executionBudget != null
      ? Math.max(0, Number(executionBudget) - executedObsCount)
      : null;
  const obsLog = Array.isArray(state?.observation_log) ? state.observation_log : [];
  const totalMeasuredPosReductionKm = obsLog.length
    ? obsLog.reduce((sum, entry) => {
      const pre = Number(entry?.pre_pos_rss_std_km);
      const post = Number(entry?.post_pos_rss_std_km);
      return Number.isFinite(pre) && Number.isFinite(post) ? sum + (pre - post) : sum;
    }, 0)
    : null;
  const totalEigNats = plannerSchedule?.total_expected_eig_nats != null
    ? Number(plannerSchedule.total_expected_eig_nats)
    : state?.next_recommendation?.selected_target &&
      state?.next_recommendation?.candidate_scores?.[state.next_recommendation.selected_target]?.mi_score_nats != null
      ? Number(state.next_recommendation.candidate_scores[state.next_recommendation.selected_target].mi_score_nats)
      : null;

  const overviewMetrics = {
    activeTargets: targets.length,
    targetsNeedingAttention: targets.filter((t) => t.needsAttention).length,
    availableOpportunities: plannerSchedule?.feasible_opportunities_count ?? (state?.next_recommendation?.eligible_targets?.length ?? null),
    totalOpportunities: plannerSchedule?.total_opportunities_count ?? null,
    recommendedObservations: plannerSchedule
      ? schedule.length
      : state?.next_recommendation?.can_observe
        ? 1
        : 0,
    scheduledObservations: scheduledObsCount,
    plannedObservations: plannerSchedule ? schedule.length : 0,
    executedObservations: executedObsCount,
    executionBudget,
    budgetRemaining,
    observationBudget: maxObs,
    totalMeasuredPosReductionKm,
    constraintViolations: violations,
    expectedInfoGainNats: totalEigNats,
  };

  const narrative = buildMissionNarrative({ state, plannerSchedule, targets, sensors });

  return {
    targets,
    filteredTargets,
    activeTarget,
    sensors,
    unifiedOpportunities,
    filteredOpportunities,
    schedule,
    filteredSchedule,
    overviewMetrics,
    narrative,
  };
}
