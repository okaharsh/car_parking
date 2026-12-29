// What the demo's operator does and says, in order.
//
// Each beat is one small piece of work on the real pages: `op` clicks, types, scrolls and waits.
// Every number spoken is read from the recording or from the page's live counts, never written here.

const km = (value, digits = 2) => `${Number(value).toFixed(digits)} km`;
const nats = (value, digits = 3) => `${Number(value).toFixed(digits)} nats`;
const pct = (fraction, digits = 0) => `${(fraction * 100).toFixed(digits)}%`;
const count = (value) => value.toLocaleString("en-US");
const band = (label) => {
  const name = /_(HIGH|MEDIUM|LOW|MONITOR)/.exec(label)?.[1] ?? "";
  return name.charAt(0) + name.slice(1).toLowerCase();
};

/** Numbers of one policy, and its paired difference against another, at the 5 km alert threshold. */
export function closedLoopFacts(block, first, second) {
  const pair = block.paired.find((p) => p.first === first && p.second === second && p.threshold_km === 5);
  return {
    first: block.strategies[first],
    second: block.strategies[second],
    difference: pair.difference,
    ci95: pair.ci95,
    conclusive: pair.ci95[0] > 0 || pair.ci95[1] < 0,
  };
}

const LIVE = "Current catalogue";
const SIMULATED = "Recorded run · simulated sensor";
const EXPERIMENT = "Published experiment · simulated";

const RESULT = "#rt-ov-last-obs";
const cell = (n) => `${RESULT} .rt-obs-cell:nth-child(${n})`;
const MEASUREMENT = cell(2);
const POSITION = cell(3);
const MISS = cell(4);
const MISS_SIGMA = cell(5);
const tab = (name) => `[data-rt-section="${name}"]`;
const policy = (name) => `[data-policy="${name}"]`;
const text = (selector) => document.querySelector(selector)?.textContent ?? "";

/** The operator's work, as a list of beats. `live` holds counts from the page the presenter is on. */
export function journey(replay, live = { objects: 0, events: 0 }) {
  const { event, api, closed_loop: loop, true_miss_km: truth } = replay;
  const { states, observations, plan } = api;
  const [a, b] = [event.object_a.norad_cat_id, event.object_b.norad_cat_id];
  const row = `#events-body tr[data-ids="${a},${b}"]`;
  const start = states[0].conjunction.before_observations;
  const end = states.at(-1).conjunction.after_observations;
  const station = states[0].scenario.station;
  const next = (taken) => states[taken].next_recommendation;
  const sigma = (taken) => observations[taken].observation;
  const before = (taken) => sigma(taken).screening_before;
  const after = (taken) => sigma(taken).screening_after;
  const probability = (snap, name) => pct(snap.category_probabilities[`PROTOTYPE_${name}_ALERT`]);
  const cut = (score) => 1 - score.sigma_miss_post_km / score.sigma_miss_pre_km;
  const error = (snap) => Math.abs(snap.d_miss_est_km - truth);
  const flagged = states[0].causal_anomaly_detector;
  const trials = api.compare["8"].policies;
  const observing = ["ROUND_ROBIN", "UNCERTAINTY_ONLY", "DECISION_IMPACT"].map((name) => trials[name].mean_miss_abs_error_km);

  const vsNone = closedLoopFacts(loop.pooled, "DECISION_IMPACT", "NONE");
  const vsTurns = closedLoopFacts(loop.pooled, "DECISION_IMPACT", "ROUND_ROBIN");
  const stress = closedLoopFacts(loop.error_3x_assumed, "DECISION_IMPACT", "NONE");
  const wrong = (strategy) => pct(strategy.at_5_km.error_rate, 1);
  const missed = (strategy) => pct(strategy.at_5_km.missed_rate, 1);
  const falseAlerts = (strategy) => pct(strategy.at_5_km.false_alert_rate, 1);

  /** Press Execute, wait for the page to finish, and show what came back. */
  const observe = async (op, taken) => {
    await op.look("#rt-sensor-pick", "#rt-sensor-name");
    await op.click("#rt-observe-btn");
    await op.settled();
    await op.look("#rt-fire-steps", "#rt-fire-steps", { changed: true });
    await op.until(() => text(RESULT).includes(Number(sigma(taken).z_meas[0]).toFixed(3)), "The observation");
  };
  // Sensor names and scores in the narration come from the recording, never from this file.
  const sensor = (n) => (next(n).selected_sensor === "lidar" ? "LiDAR" : next(n).selected_sensor);
  const scoreOn = (n, type, target) => next(n).sensor_options
    .find((o) => o.sensor_type === type && o.target === target)?.score?.mi_score_nats;
  const contest = (n) => {
    const rec = next(n);
    const others = rec.sensor_options.filter((o) => o.eligible && o.target === rec.selected_target && o.sensor_type !== rec.selected_sensor);
    const mine = `${sensor(n)} scores ${nats(rec.expected_information_gain_nats)}`;
    if (!others.length) return mine;
    return `${mine}, ${others.map((o) => `${o.sensor_type === "lidar" ? "LiDAR" : o.sensor_type} ${nats(o.score.mi_score_nats)}`).join(", ")}`;
  };
  const experiment = (op) => op.until(() => document.querySelector("#cdl-strategy-container .cdl-bar-svg"), "The experiment results");

  return [
    {
      id: "catalogue",
      source: LIVE,
      run: async (op) => {
        if (op.currentView() !== "operational") await op.view("operational");
        await op.say(`This is VYOMA. It tracks ${count(live.objects)} objects, and the globe draws a sample of them.`);
        await op.look(".globe-region", []);
        await op.say(`Today's screening found ${count(live.events)} fast crossings. A sensor can only look at one object at a time, so which should it be?`);
        await op.look("#conjunction-count", "#conjunction-count");
      },
    },
    {
      id: "find-encounter",
      source: "Current catalogue, plus one archived encounter",
      run: async (op) => {
        op.addArchivedEncounter();
        await op.say("I'll open the conjunction list and find one encounter we have recorded from start to finish.");
        await op.view("conjunctions");
        await op.type("#events-search", String(b));
        await op.click(row);
        await op.say(`It is from ${event.tca_utc.slice(0, 10)}: two pieces of ${event.object_a.object_name.replace(" DEB", "")} debris, ${a} and ${b}.`);
        await op.look("#event-objects-identity");
      },
    },
    {
      id: "screening",
      source: "Archived encounter · SGP4 on public orbits",
      run: async (op) => {
        await op.say(`Screening predicts a miss of ${km(event.miss_distance_km, 3)} at ${event.relative_velocity_km_s.toFixed(2)} km/s, so it raises a ${band(event.risk_band)} alert.`);
        await op.look(".event-detail-grid", ["#event-miss", "#event-relative", "#event-risk"]);
        await op.say("But public orbits come without error bars. Nothing on this card says how wrong that number could be.");
        await op.look("#event-explanation");
      },
    },
    {
      id: "open-retasking",
      source: SIMULATED,
      run: async (op) => {
        await op.say("So I'll take this pair into Intelligent Retasking.");
        await op.click("#investigate-in-retasking");
        await op.settled();
        await op.say(`Same pair, same ${km(event.miss_distance_km, 1)} alert. Nothing has been observed yet: none of the ${observations.length} looks we can afford is used.`);
        await op.look("#rt-budget-status");
      },
    },
    {
      id: "initial-uncertainty",
      source: "Assumed starting errors, carried forward by the filter",
      run: async (op) => {
        await op.click(tab("impact"));
        await op.say(`Here is what the alert did not tell us. The miss is ${km(start.d_miss_est_km)}, give or take ${km(start.sigma_miss_tca_km)}. The doubt is bigger than the distance.`);
        await op.look("#rt-uncertainty-panel", "#rt-uncertainty-bars");
        await op.say(`The label says ${band(start.estimated_risk_band)}, yet ${probability(start, "LOW")} of the possible outcomes are Low and only ${probability(start, "MEDIUM")} are Medium.`);
        await op.look("#rt-decision-panel", "#rt-decision-comparison");
      },
    },
    {
      id: "plan",
      source: SIMULATED,
      run: async (op) => {
        await op.say("We need better data. I'll ask VYOMA what its sensors could observe before the crossing.");
        await op.click("#rt-impact-plan-btn");
        await op.settled();
        await op.look("#rt-sensor-eig-panel", "#rt-impact-sensor-eig-viz", { changed: true });
        await op.say(`It checked ${plan.total_opportunities_count} sensor windows. ${plan.feasible_opportunities_count} are usable, and it scheduled ${plan.schedule.length}.`);
      },
    },
    {
      id: "targets",
      source: "Simulated 150 m position fixes, separate from the station",
      run: async (op) => {
        await op.click(tab("targets"));
        await op.say(`${b} is at the top of the target list. It is less certain, and its recent motion did not match its predicted orbit.`);
        await op.look("#rt-targets-unified-body", "#rt-targets-unified-body tr:first-child");
        await op.heard();
        await op.click('[data-rt-audience-btn="researcher"]');
        await op.click("#rt-causal-drawer > summary");
        await op.say(`The detector flagged it after ${flagged.consecutive_required} surprising readings in a row, so its uncertainty was widened before planning.`);
        await op.look("#rt-causal-nis-panel", "#rt-anomaly-objects");
      },
    },
    {
      id: "geometry",
      source: SIMULATED,
      run: async (op) => {
        await op.click(tab("sensors"));
        await op.say("Now the sensors. These are the windows each one has.");
        await op.look("#rt-sensors-viz-container");
        await op.heard();
        await op.click("#rt-sec-sensors details > summary");
        await op.say(`Radar and LiDAR share a station that can only see above ${station.elevation_mask_deg}°. Right now ${a} is at ${next(0).visibility.object_a.elevation_deg.toFixed(1)}°, but ${b} is still too low at ${next(0).visibility.object_b.elevation_deg.toFixed(1)}°.`);
        await op.look("#rt-station-panel", "#rt-visibility-objects");
        await op.say("The optical telescope is at another site. Both objects are below its horizon for this whole pass, so it is never chosen.");
      },
    },
    {
      id: "first-look",
      source: SIMULATED,
      run: async (op) => {
        await op.click(tab("overview"));
        await op.say(`So the first look goes to ${a}, the only one in view. Beside Execute, VYOMA shows the sensor, the object and the expected gain.`);
        await op.look("#rt-selection", "#rt-sensor-pick");
        await op.say(`Here it is close: ${contest(0)}. So it fires the ${sensor(0)}.`);
        await op.look("#rt-selection", "#rt-sensor-pick");
        await observe(op, 0);
        await op.look(RESULT, MEASUREMENT, { changed: true });
        const rate = sigma(0).sensor_type === "radar" ? `, changing at ${sigma(0).z_meas[1].toFixed(2)} km/s` : "";
        await op.say(`The measurement is in: a range of ${km(sigma(0).z_meas[0], 1)}${rate}. The filter expected ${km(sigma(0).h_pred[0], 1)}.`);
      },
    },
    {
      id: "first-update",
      source: SIMULATED,
      run: async (op) => {
        await op.say(`The filter corrects the orbit. Position uncertainty for ${a} drops from ${km(sigma(0).pre_pos_rss_std_km)} to ${km(sigma(0).post_pos_rss_std_km)}.`);
        await op.look(RESULT, POSITION, { changed: true });
        await op.say(`But the miss distance got less certain, from ${km(before(0).sigma_miss_tca_km)} to ${km(after(0).sigma_miss_tca_km)}, because the predicted direction of closest approach turned.`);
        await op.look(RESULT, MISS_SIGMA, { changed: true });
        await op.say("A better orbit is not always a better answer. That is why the choice of the next look matters.");
      },
    },
    {
      id: "second-look",
      source: SIMULATED,
      run: async (op) => {
        await op.say(`${b} is still below the limit, so the second look is ${sensor(1)} on ${a} again. The expected gain is almost nothing.`);
        await observe(op, 1);
        await op.look(RESULT, [POSITION, MISS_SIGMA], { changed: true });
      },
    },
    {
      id: "candidates",
      source: SIMULATED,
      run: async (op) => {
        const { object_a: geoA, object_b: geoB } = next(2).visibility;
        await op.click(tab("sensors"));
        await op.say("Now both objects are in view, but there is only one look to spend. This is the retasking decision.");
        await op.look("#rt-station-panel", "#rt-visibility-objects", { changed: true });
        await op.say(`${a} is the easier target: higher, at ${geoA.elevation_deg.toFixed(1)}° against ${geoB.elevation_deg.toFixed(1)}°, and closer, at ${geoA.slant_range_km.toFixed(0)} against ${geoB.slant_range_km.toFixed(0)} km.`);
      },
    },
    {
      id: "selection",
      source: SIMULATED,
      run: async (op) => {
        const { object_a: scoreA, object_b: scoreB } = next(2).candidate_scores;
        await op.click(tab("overview"));
        await op.say(`VYOMA picks the ${sensor(2)} on ${next(2).selected_norad_id}, the harder one: ${contest(2)}.`);
        await op.look("#rt-overview-next-action", "#rt-ov-rec-headline", { changed: true });
        await op.say(`It asks how much each look would settle which distance band this is. For ${b} that is ${nats(scoreB.mi_score_nats)}; for ${a}, almost nothing. It is scored at the catalogue TCA, not at closest approach.`);
        await op.look("#rt-overview-next-action", "#rt-ov-rec-why");
        await op.say(`It expects a look at ${b} to cut the miss uncertainty by about ${pct(cut(scoreB))}, and another look at ${a} by ${cut(scoreA) < 0.01 ? "less than 1%" : pct(cut(scoreA))}.`);
      },
    },
    {
      id: "retask",
      source: SIMULATED,
      run: async (op) => {
        await op.say(`I'll follow the recommendation and turn the ${sensor(2)} to ${b}.`);
        await observe(op, 2);
        await op.look(RESULT, MISS, { changed: true });
        await op.say(`One look moves the estimated miss from ${km(before(2).d_miss_est_km)} to ${km(after(2).d_miss_est_km)}. The first alert was based on a wrong orbit.`);
        await op.look(RESULT, MISS_SIGMA, { changed: true });
        await op.say(`And the miss uncertainty falls from ${km(before(2).sigma_miss_tca_km)} to ${km(after(2).sigma_miss_tca_km)}.`);
      },
    },
    {
      id: "retask-again",
      source: SIMULATED,
      run: async (op) => {
        await op.say(`It asks for ${next(3).selected_norad_id} once more, but now with the ${sensor(3)}: ${contest(3)}.`);
        await observe(op, 3);
        await op.look(RESULT, [MISS, MISS_SIGMA], { changed: true });
        await op.say(`Now we are at ${km(after(3).d_miss_est_km)}, give or take ${km(after(3).sigma_miss_tca_km)}.`);
      },
    },
    {
      id: "compare-policies",
      source: SIMULATED,
      run: async (op) => {
        await op.say("Let me try a simpler rule: always look at the object with the largest position error.");
        await op.click(policy(api.other_policy.policy));
        await op.settled();
        await op.look("#rt-overview-next-action", "#rt-ov-rec-headline", { changed: true });
        await op.say(`That rule only uses the LiDAR, and would look at ${api.other_policy.state.next_recommendation.selected_norad_id}.`);
        await op.heard();
        await op.click(policy(states[0].active_policy));
        await op.settled();
        await op.look("#rt-overview-next-action", "#rt-ov-rec-headline", { changed: true });
        await op.say(`VYOMA's rule goes back to ${next(4).selected_norad_id} with the ${sensor(4)}, because it follows the decision, not the biggest error. At this point both gains are small.`);
      },
    },
    {
      id: "last-looks",
      source: SIMULATED,
      run: async (op) => {
        await op.say("I'll use the last two looks.");
        await observe(op, 4);
        await op.look(RESULT, [MISS, MISS_SIGMA], { changed: true });
        await op.wait(1800);
        await observe(op, 5);
        await op.look(RESULT, [MISS, MISS_SIGMA], { changed: true });
        await op.say(`They barely change the answer: ${km(after(5).d_miss_est_km)}. The budget of ${observations.length} is used.`);
      },
    },
    {
      id: "updated-assessment",
      source: SIMULATED,
      run: async (op) => {
        await op.click(tab("impact"));
        await op.say(`Back on the impact page, the bars have moved. Miss uncertainty went from ${km(start.sigma_miss_tca_km)} to ${km(end.sigma_miss_tca_km)}.`);
        await op.look("#rt-uncertainty-panel", "#rt-uncertainty-bars", { changed: true });
        await op.say(`This chart shows the position uncertainty after each look. It jumps at the third one because that is where we switched to ${b}.`);
        await op.look("#rt-impact-est-charts");
        await op.say(`The assessment changed too: from ${band(start.estimated_risk_band)} to ${band(end.estimated_risk_band)}.`);
        await op.look("#rt-decision-panel", "#rt-decision-comparison", { changed: true });
      },
    },
    {
      id: "truth",
      source: SIMULATED,
      run: async (op) => {
        await op.say(`More certain does not mean right, so we check. In this simulation the real miss is ${km(truth)}. The error fell from ${km(error(start))} to ${km(error(end))}.`);
        await op.look("#rt-conjunction-panel", "#rt-ekf-miss");
        await op.say("The simulated truth includes random orbit errors and a small speed change, and this is one favourable case.");
      },
    },
    {
      id: "benchmark",
      source: SIMULATED,
      run: async (op) => {
        await op.say("So I'll run the benchmark: the same encounter, eight different random errors, four ways to choose an object. It uses the LiDAR only.");
        await op.click("#rt-impact-run-8trial-btn");
        await op.settled();
        await op.wait(700);
        await op.look("#rt-comparison-panel", "#rt-impact-policy-chart", { changed: true });
        await op.say(`With no looks the miss is wrong by ${km(trials.CATALOGUE_ONLY.mean_miss_abs_error_km, 1)} on average. With any of the three observing rules, by ${Math.min(...observing).toFixed(1)} to ${km(Math.max(...observing), 1)}.`);
        await op.look("#rt-compare-body", "#rt-compare-body tr:last-child");
        await op.say("Eight trials cannot tell the three rules apart. For that we need the larger experiment.");
      },
    },
    {
      id: "experiment",
      source: EXPERIMENT,
      run: async (op) => {
        await op.view("decision-lab");
        await experiment(op);
        await op.say(`The Lab holds ${count(vsNone.first.at_5_km.trials)} trials over ${loop.meta.geometries.length} encounters, run with the LiDAR only, so it does not test sensor choice. The bars show how often the 5 km alert decision was wrong.`);
        await op.look("#cdl-strategy-container .cdl-bar-svg", []);
        await op.say(`Without looking, ${wrong(vsNone.second)}. With VYOMA choosing, ${wrong(vsNone.first)}. Observing clearly helps.`);
        await op.look("#cdl-strategy-container .cdl-bar-svg", [".cdl-bar-svg [data-tip^='No Obs']", ".cdl-bar-svg [data-tip^='Intelligent']"]);
      },
    },
    {
      id: "round-robin",
      source: EXPERIMENT,
      run: async (op) => {
        await op.say(`But simply taking turns gets ${wrong(vsTurns.second)}. That difference ${vsTurns.conclusive ? "is measurable" : "is within the noise, so we do not claim that VYOMA's rule beats it"}.`);
        await op.look("#cdl-strategy-container .cdl-bar-svg", [".cdl-bar-svg [data-tip^='Round']", ".cdl-bar-svg [data-tip^='Intelligent']"]);
      },
    },
    {
      id: "decision-quality",
      source: EXPERIMENT,
      run: async (op) => {
        await op.say(`Missed close approaches fall from ${missed(vsNone.second)} to ${missed(vsNone.first)}. False alerts do not improve: ${falseAlerts(vsNone.second)} before, ${falseAlerts(vsNone.first)} after.`);
        await op.look("#cdl-improvement-container .cdl-split-cards", "#cdl-improvement-container .cdl-split-cards > :last-child");
      },
    },
    {
      id: "stress",
      source: `${EXPERIMENT} · ${stress.first.at_5_km.trials} trials`,
      run: async (op) => {
        await op.say("One more check. What if real orbit errors are three times larger than we assume?");
        await op.choose("#cdl-condition-select", "error_3x_assumed");
        await op.look("#cdl-strategy-container .cdl-bar-svg", [".cdl-bar-svg [data-tip^='No Obs']", ".cdl-bar-svg [data-tip^='Intelligent']"], { changed: true });
        await op.say(`Wrong decisions go from ${wrong(stress.second)} to ${wrong(stress.first)}, ${stress.conclusive ? "still a clear gain" : "and with this few trials that is no longer a clear gain"}. Good error estimates matter.`);
        await op.heard();
        await op.choose("#cdl-condition-select", "pooled");
      },
    },
    {
      id: "close",
      source: SIMULATED,
      run: async (op) => {
        await op.view("retasking");
        await op.settled();
        await op.say(`Back to our encounter: a ${km(event.miss_distance_km, 1)} ${band(event.risk_band)} alert became a ${km(end.d_miss_est_km, 1)} ${band(end.estimated_risk_band)} one, with ${observations.length} looks: ${observations.filter((o) => o.observation?.sensor_type === "radar").length} radar, ${observations.filter((o) => o.observation?.sensor_type === "lidar").length} LiDAR.`);
        await op.look("#rt-conjunction-panel", ["#rt-sgp4-miss", "#rt-ekf-miss"]);
        await op.say("The sensor, the errors and the truth are all simulated, and no collision probability is claimed. What works is the loop: screen, find the doubt, look where it matters, update, check.");
      },
    },
  ];
}
