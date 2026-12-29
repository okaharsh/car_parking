import assert from "node:assert/strict";
import test from "node:test";

import { RetaskingController } from "../frontend/js/retasking.js";
import { buildUnifiedRetaskingModel } from "../frontend/js/retasking_state.js";

function makeObsDom() {
  const els = new Map();
  const makeEl = () => ({
    hidden: true,
    textContent: "",
    innerHTML: "",
    className: "",
    value: "",
    dataset: {},
    disabled: false,
    classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
    setAttribute() {},
    querySelectorAll: () => [],
  });
  const get = (sel) => {
    if (!els.has(sel)) els.set(sel, makeEl());
    return els.get(sel);
  };
  for (const id of [
    "#rt-overview-kpis",
    "#rt-ov-last-obs",
    "#rt-observe-feedback",
    "#rt-ov-prio-tag",
    "#rt-ov-sensor-tag",
    "#rt-ov-util-tag",
    "#rt-ov-sensors-viz",
    "#rt-ov-priorities-viz",
    "#rt-ov-utilization-viz",
    "#rt-ov-rec-headline",
    "#rt-ov-rec-why",
    "#rt-overview-narrative",
  ]) {
    get(id);
  }
  const prevDoc = globalThis.document;
  globalThis.document = {
    querySelector: (s) => (s && s.startsWith("#rt-") ? get(s) : els.get(s) || null),
    querySelectorAll: () => [],
  };
  return { get, restore: () => { globalThis.document = prevDoc; } };
}

test("buildUnifiedRetaskingModel separates planned schedule slots from executed observations", () => {
  const schedule = Array.from({ length: 6 }, (_, i) => ({ opportunity_id: `o${i}`, status: "SCHEDULED" }));
  const model = buildUnifiedRetaskingModel({
    state: {
      session_config: { max_observations: 6 },
      progress: { total_observations_executed: 0, budget_remaining: 6 },
      observation_log: [],
    },
    plannerSchedule: {
      schedule,
      sensors_status: [{ sensor_id: "S1", sensor_type: "lidar", available: true }],
      global_max_observations: 6,
      total_expected_eig_nats: 4.125,
    },
  });
  assert.equal(model.overviewMetrics.plannedObservations, 6);
  assert.equal(model.overviewMetrics.executedObservations, 0);
  assert.equal(model.overviewMetrics.budgetRemaining, 6);
  assert.equal(model.overviewMetrics.expectedInfoGainNats, 4.125);
  assert.equal(model.overviewMetrics.totalMeasuredPosReductionKm, null);
});

test("fresh mission displays 0/6 executed (never 6/6) and hides Latest Observation Result", () => {
  const { get, restore } = makeObsDom();
  try {
    const ctrl = new RetaskingController(null);
    ctrl.state = {
      scenario: { norad_a: 30802, norad_b: 33741, name_a: "DEB A", name_b: "DEB B", station: { name: "Almaty" } },
      session_config: { max_observations: 6 },
      progress: { total_observations_executed: 0, budget_remaining: 6 },
      observation_log: [],
      next_recommendation: { can_observe: true, selected_target: "object_a", selected_norad_id: 30802 },
    };
    ctrl.plannerSchedule = {
      schedule: Array.from({ length: 6 }, (_, i) => ({ opportunity_id: `o${i}`, status: "SCHEDULED" })),
      sensors_status: [{ sensor_id: "LIDAR-1", sensor_type: "lidar", name: "Almaty LiDAR", available: true }],
      global_max_observations: 6,
      total_expected_eig_nats: 3.5,
    };
    ctrl._renderRedesignedSections();

    assert.equal(get("#rt-ov-last-obs").hidden, true);
    assert.equal(get("#rt-ov-prio-tag").textContent, "PLANNED");
    assert.equal(get("#rt-ov-sensor-tag").textContent, "PLANNED (0 COMPLETED)");
    assert.equal(get("#rt-ov-util-tag").textContent, "0 EXECUTED");
    assert.match(get("#rt-overview-kpis").innerHTML, /0 \/ 6/);
    assert.match(get("#rt-overview-kpis").innerHTML, /6 planned · 6 remaining/);
    assert.match(get("#rt-ov-utilization-viz").innerHTML, /0 executed of 6 budget · 6 planned/);
    assert.doesNotMatch(get("#rt-ov-utilization-viz").innerHTML, /100%/);
  } finally {
    restore();
  }
});

test("executeNextObservation updates Overview feedback, result card, cumulative uncertainty reduction, and budget", async () => {
  const { get, restore } = makeObsDom();
  const prevFetch = globalThis.fetch;
  let step = 0;
  const obsLog = [];
  const stateResp = () => ({
    scenario: { norad_a: 30802, norad_b: 33741, name_a: "DEB A", name_b: "DEB B", station: { name: "Almaty" } },
    session_config: { max_observations: 6 },
    progress: { total_observations_executed: obsLog.length, budget_remaining: 6 - obsLog.length },
    observation_log: [...obsLog],
    next_recommendation: { can_observe: obsLog.length < 6, selected_sensor: "lidar", selected_sensor_name: "LiDAR", selected_target: "object_b", selected_norad_id: 33741, slot: obsLog.length },
  });

  globalThis.fetch = async (url) => {
    if (url === "/api/retasking/observe") {
      step += 1;
      const obs = {
        slot: step - 1,
        norad_id: 30802,
        timestamp_utc: `2026-12-07T18:4${step}:00Z`,
        elevation_deg: 22.5,
        z_meas: [1200.5 - step],
        h_pred: [1200.9 - step],
        nis: 0.85,
        pre_pos_rss_std_km: step === 1 ? 5.0 : 3.2,
        post_pos_rss_std_km: step === 1 ? 3.2 : 2.1,
        posterior_is_psd: true,
      };
      obsLog.push(obs);
      const payload = {
        executed: true,
        slot: obs.slot,
        observation: obs,
        ekf_update: {
          pre_pos_rss_std_km: obs.pre_pos_rss_std_km,
          post_pos_rss_std_km: obs.post_pos_rss_std_km,
          pos_rss_reduction_km: Number((obs.pre_pos_rss_std_km - obs.post_pos_rss_std_km).toFixed(3)),
          posterior_is_psd: true,
        },
        conjunction_before: { d_miss_est_km: 3.4, sigma_miss_tca_km: 4.5, estimated_risk_band: "PROTOTYPE_MEDIUM_ALERT" },
        conjunction_after: { d_miss_est_km: 3.1, sigma_miss_tca_km: 2.0, estimated_risk_band: "PROTOTYPE_MEDIUM_ALERT" },
      };
      return { ok: true, status: 200, text: async () => JSON.stringify(payload) };
    }
    if (url === "/api/retasking/state") {
      return { ok: true, status: 200, text: async () => JSON.stringify(stateResp()) };
    }
    return { ok: true, status: 200, text: async () => JSON.stringify({}) };
  };

  try {
    const ctrl = new RetaskingController(null);
    ctrl.plannerSchedule = {
      schedule: Array.from({ length: 6 }, (_, i) => ({ opportunity_id: `o${i}`, status: "SCHEDULED" })),
      sensors_status: [{ sensor_id: "LIDAR-1", sensor_type: "lidar", name: "Almaty LiDAR", available: true }],
      global_max_observations: 6,
      total_expected_eig_nats: 3.5,
    };

    // 1st observation
    await ctrl.executeNextObservation();
    assert.equal(get("#rt-observe-feedback").hidden, false);
    assert.match(get("#rt-observe-feedback").textContent, /Completed: NORAD 30802/);
    assert.equal(get("#rt-ov-last-obs").hidden, false);
    assert.match(get("#rt-ov-last-obs").innerHTML, /5\.000 → 3\.200 km/);
    assert.match(get("#rt-ov-last-obs").innerHTML, /Local Δ: -1\.800 km \(reduced\)/);
    assert.match(get("#rt-ov-last-obs").innerHTML, /SIMULATED · EKF UPDATED/);
    assert.match(get("#rt-overview-kpis").innerHTML, /1 \/ 6/);
    assert.match(get("#rt-overview-kpis").innerHTML, /Actual Δ pos σ: -1\.800 km/);
    assert.match(get("#rt-ov-utilization-viz").innerHTML, /1 executed of 6 budget/);

    // 2nd observation -> cumulative reduction = 1.8 + 1.1 = 2.9 km
    await ctrl.executeNextObservation();
    assert.match(get("#rt-overview-kpis").innerHTML, /2 \/ 6/);
    assert.match(get("#rt-overview-kpis").innerHTML, /Actual Δ pos σ: -2\.900 km/);
    assert.match(get("#rt-ov-utilization-viz").innerHTML, /2 executed of 6 budget/);
  } finally {
    globalThis.fetch = prevFetch;
    restore();
  }
});

test("executeNextObservation handles no-return failure honestly without fabricating improvement", async () => {
  const { get, restore } = makeObsDom();
  const prevFetch = globalThis.fetch;
  globalThis.fetch = async (url) => {
    if (url === "/api/retasking/observe") {
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({
          executed: false,
          slot: 0,
          reason: "Simulated sensor got no return from the tasked target; budget spent, estimate unchanged.",
        }),
      };
    }
    if (url === "/api/retasking/state") {
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({
          scenario: { norad_a: 30802, norad_b: 33741 },
          session_config: { max_observations: 6 },
          progress: { total_observations_executed: 0, budget_remaining: 5 },
          observation_log: [],
        }),
      };
    }
    return { ok: true, status: 200, text: async () => JSON.stringify({}) };
  };

  try {
    const ctrl = new RetaskingController(null);
    await ctrl.executeNextObservation();
    assert.match(get("#rt-observe-feedback").className, /is-error/);
    assert.match(get("#rt-ov-last-obs").className, /is-warn/);
    assert.match(get("#rt-ov-last-obs").innerHTML, /Observation Not Executed/);
    assert.match(get("#rt-ov-last-obs").innerHTML, /estimate unchanged/);
  } finally {
    globalThis.fetch = prevFetch;
    restore();
  }
});

test("mixed result (local pos σ reduced, TCA miss σ expanded) is surfaced honestly and restored from observation_log", async () => {
  const { get, restore } = makeObsDom();
  const prevFetch = globalThis.fetch;
  const obsLog = [];
  globalThis.fetch = async (url) => {
    if (url === "/api/retasking/observe") {
      const obs = {
        slot: 0,
        norad_id: 30802,
        timestamp_utc: "2026-12-07T18:48:54Z",
        elevation_deg: 17.2,
        z_meas: [1832.488],
        h_pred: [1842.171],
        nis: 2.529,
        pre_pos_rss_std_km: 6.279,
        post_pos_rss_std_km: 1.35,
        posterior_is_psd: true,
        screening_before: {
          d_miss_est_km: 3.41,
          sigma_miss_tca_km: 4.998,
          estimated_risk_band: "PROTOTYPE_MEDIUM_ALERT",
        },
        screening_after: {
          d_miss_est_km: 7.237,
          sigma_miss_tca_km: 8.796,
          estimated_risk_band: "PROTOTYPE_LOW_ALERT",
        },
      };
      obsLog.push(obs);
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({
          executed: true,
          slot: 0,
          observation: obs,
          ekf_update: {
            pre_pos_rss_std_km: 6.279,
            post_pos_rss_std_km: 1.35,
            pos_rss_reduction_km: 4.929,
            posterior_is_psd: true,
          },
          conjunction_before: obs.screening_before,
          conjunction_after: obs.screening_after,
        }),
      };
    }
    if (url === "/api/retasking/state") {
      return {
        ok: true,
        status: 200,
        text: async () => JSON.stringify({
          scenario: { norad_a: 30802, norad_b: 33741, station: { name: "Almaty" } },
          session_config: { max_observations: 6 },
          progress: { total_observations_executed: obsLog.length, budget_remaining: 5 },
          observation_log: [...obsLog],
        }),
      };
    }
    return { ok: true, status: 200, text: async () => JSON.stringify({}) };
  };

  try {
    const ctrl = new RetaskingController(null);
    await ctrl.executeNextObservation();
    assert.match(get("#rt-observe-feedback").className, /is-mixed/);
    assert.match(get("#rt-observe-feedback").textContent, /miss σ \+3\.798 km \(expanded\)/);
    assert.match(get("#rt-ov-last-obs").className, /is-mixed/);
    assert.match(get("#rt-ov-last-obs").innerHTML, /4\.998 → 8\.796 km/);
    assert.match(get("#rt-ov-last-obs").innerHTML, /Miss σ Δ: \+3\.798 km \(expanded\)/);
    assert.match(get("#rt-ov-last-obs").innerHTML, /Do not interpret as an overall collision-risk reduction/);
    assert.match(get("#rt-ov-last-obs").innerHTML, /3\.410 → 7\.237 km/);
    assert.match(get("#rt-ov-last-obs").innerHTML, /Screening Risk Band \(Before → After\)/);
    assert.match(get("#rt-ov-last-obs").innerHTML, /Medium → Low/);

    // Simulate browser reload: clear transient lastObservationResult, keep persisted observation_log
    ctrl.lastObservationResult = null;
    ctrl.observationFeedback = null;
    ctrl._renderOverviewObservationResult();
    assert.match(get("#rt-ov-last-obs").className, /is-mixed/);
    assert.match(get("#rt-ov-last-obs").innerHTML, /4\.998 → 8\.796 km/);
    assert.match(get("#rt-ov-last-obs").innerHTML, /3\.410 → 7\.237 km/);
    assert.match(get("#rt-ov-last-obs").innerHTML, /Medium → Low/);
    assert.match(get("#rt-ov-last-obs").innerHTML, /Do not interpret as an overall collision-risk reduction/);

    // Legacy log without screening_before/screening_after must never fabricate values
    ctrl.state.observation_log = [{
      slot: 0,
      norad_id: 30802,
      pre_pos_rss_std_km: 6.279,
      post_pos_rss_std_km: 1.35,
      posterior_is_psd: true,
    }];
    ctrl._renderOverviewObservationResult();
    assert.match(get("#rt-ov-last-obs").innerHTML, /Not available/);
    assert.doesNotMatch(get("#rt-ov-last-obs").innerHTML, /4\.998/);
  } finally {
    globalThis.fetch = prevFetch;
    restore();
  }
});
