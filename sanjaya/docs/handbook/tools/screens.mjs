// Screenshot specification: what to set up, what to crop, and what every numbered callout means.
// items: [selector, name, explanation]. "sel@2" means the third match.
// The capture script draws the numbers; the build script turns the same list into the legend table.

const READY = `document.querySelector("#rt-workflow-status").textContent === "READY"`;

export const SCREENS = [
  // ---------------------------------------------------------------- Home
  {
    id: "home", title: "Home: the whole operating picture", size: [1440, 900], steps: [],
    items: [
      [".topbar", "Top bar", "Navigation between the five screens, data status, demo launcher, refresh button and a UTC clock. It stays visible on every screen."],
      [".left-panel", "Object catalogue", "Every tracked object, with search, category filters and counters."],
      [".globe-region", "3D globe", "A rotatable Earth showing a sample of objects at their predicted positions and the orbit of the selected object."],
      [".right-panel", "Selected object", "Identity, orbital elements, position and velocity of whichever object you clicked."],
      [".conjunction-panel", "Conjunction strip", "Predicted close approaches, closest first."],
    ],
  },
  {
    id: "topbar", title: "Top bar", size: [1440, 900], steps: [], clip: ".topbar",
    items: [
      [".brand", "SANJAYA brand", "The product name. Clicking it returns to Home."],
      ['.nav-item[data-view="operational"]', "Home", "Catalogue, globe, object details and conjunction strip together."],
      ['.nav-item[data-view="catalogue"]', "Object Catalogue", "A wide version of the object list and details: use it to find and inspect objects."],
      ['.nav-item[data-view="conjunctions"]', "Conjunction Watch", "The conjunction table with more rows, next to the globe."],
      ['.nav-item[data-view="retasking"]', "Intelligent Retasking", "The simulated sensor-tasking experiment (Steps 1 to 7)."],
      ['.nav-item[data-view="learn"]', "Learn SANJAYA", "Built-in beginner explanations. It never changes any data."],
      ["#system-status-text", "Data status", "One word for how trustworthy the picture is right now: LIVE PROPAGATION, DATA REFRESH DUE, STALE ELEMENTS, LAST KNOWN DATA or SOURCE UNAVAILABLE (Chapter 5)."],
      ["#guided-demo-toggle", "Launch Demo", "Starts the nine-step guided walkthrough. While it runs the label reads Exit Demo."],
      ["#refresh-data", "Refresh", "Asks the server to download new orbital elements and re-run screening. It obeys CelesTrak's 2-hour rule. Do not press it during a demonstration: it overwrites the stored 7 December replay."],
      [".utc-clock", "UTC clock", "Coordinated Universal Time. All times in SANJAYA are UTC."],
    ],
  },
  {
    id: "left", title: "Object catalogue panel", size: [1440, 900], steps: [], clip: ".left-panel",
    items: [
      ["#catalogue-count", "Catalogue count badge", "Number of records loaded from the cached catalogue file (2120)."],
      [".left-panel details.context-guide", "What am I looking at?", "A fold-out help note. Click to open or close it."],
      [".search-box", "Search box", "Type part of a name or a NORAD ID. The list filters as you type."],
      [".filter-row", "Category filters", "All, Satellite, Debris, Unclassified. The category comes from which CelesTrak group the record arrived in, not from a measurement of the object."],
      [".catalogue-stats > div@0", "Propagated", "How many records SGP4 could turn into a position just now."],
      [".catalogue-stats > div@1", "Conjunctions", "Number of fast close approaches in the stored screening result (329)."],
      [".catalogue-stats > div@2", "Catalogue", "Total records, the same as the badge."],
      [".object-row@0", "Object row", "Name, NORAD ID and international ID. The coloured dot shows the category. Click to select the object."],
      ["#object-list .object-status@0", "Element status chip", "Age of this object's orbital elements: FRESH (under 24 h), AGING (24 to 48 h), STALE (48 h or more)."],
    ],
  },
  {
    id: "search", title: "Object Catalogue screen with a search and the Debris filter", size: [1440, 900], scale: 1.5,
    steps: [
      { nav: "catalogue" },
      { js: `const s = document.querySelector("#object-search"); s.value = "iridium"; s.dispatchEvent(new Event("input")); document.querySelector('.filter[data-filter="debris"]').click(); document.querySelector(".object-row").click();` },
    ],
    items: [
      [".search-box", "Search text", "Only rows whose name or NORAD ID contains the text remain."],
      ['.filter[data-filter="debris"]', "Active filter", "The highlighted filter. Search and filter apply together."],
      [".object-row@0", "Selected row", "The highlighted row drives the details panel on the right and the orbit on the globe."],
      [".right-panel .panel-heading", "Details heading", "Name and category of the selected object."],
    ],
  },
  {
    id: "selected", title: "Selected object panel", size: [1440, 900], steps: [], clip: ".right-panel",
    items: [
      ["#selected-name", "Object name", "OBJECT_NAME from the catalogue record."],
      ["#object-category", "Category tag", "SATELLITE, DEBRIS or UNCLASSIFIED, from the source group."],
      [".identity-grid > div@0", "NORAD ID", "The catalogue number that identifies this object everywhere."],
      [".identity-grid > div@1", "International ID", "Launch year, launch number of that year, and piece letter."],
      [".identity-grid > div@2", "Element epoch", "The instant at which the orbital elements were valid."],
      [".identity-grid > div@3", "Element status", "Freshness class and age in hours."],
      [".orbital-grid > div@0", "Altitude", "Distance from Earth's centre minus a 6371 km mean Earth radius, from the current predicted position."],
      [".orbital-grid > div@1", "Period", "Minutes per revolution, from mean motion."],
      [".orbital-grid > div@2", "Inclination", "Tilt of the orbit plane from the equator."],
      [".orbital-grid > div@3", "Eccentricity", "How far from circular the orbit is (0 is a circle)."],
      [".vector-grid@0", "Position X, Y, Z", "Predicted position in kilometres in the TEME frame, updated every 2 s."],
      [".vector-grid@1", "Velocity X, Y, Z", "Predicted velocity in km/s in the TEME frame."],
      ["#source-groups", "Source chips", "Which CelesTrak group(s) supplied the record."],
    ],
  },
  {
    id: "globebar", title: "Globe information strip and toolbar", size: [1440, 900], steps: [], clip: ".globe-region", clipHeight: 130,
    items: [
      [".globe-meta > span@0", "SGP4 PREDICTED", "Reminder that every position on the globe is a model prediction, not a sensor measurement."],
      ["#globe-epoch", "Epoch", "Element epoch of the selected object."],
      ["#globe-freshness", "Element age", "Hours since that epoch. It matches the Element status in the details panel."],
      [".orbit-window-control", "Window selector", "How much of the orbit line to draw: 1 orbit, 2 orbits, 6 hours or 12 hours."],
      ["#freshness-toggle", "Timestamps", "Opens or closes the data freshness panel."],
      ["#zoom-in", "Zoom in", "Moves the camera closer to Earth."],
      ["#zoom-out", "Zoom out", "Moves the camera away."],
      ["#reset-view", "Reset view", "Returns the camera to its starting position."],
      ["#toggle-orbit", "Orbit path", "Shows or hides the selected object's orbit line."],
      ["#toggle-labels", "Labels", "Shows names for all drawn objects. The selected and hovered ones are always labelled."],
    ],
  },
  {
    id: "freshness", title: "Data freshness and sources panel", size: [1440, 900], scale: 2,
    steps: [{ click: "#freshness-toggle" }], clip: "#freshness-panel",
    items: [
      ["#freshness-badge", "Overall status", "The same status word as the top bar."],
      [".freshness-grid > div@0", "Last provider retrieval", "When the catalogue was last downloaded, and how long ago."],
      [".freshness-grid > div@1", "Newest element epoch", "The most recent epoch of any record in the catalogue."],
      [".freshness-grid > div@2", "Last SGP4 propagation", "When positions were last computed. This is calculation time, not observation time."],
      [".freshness-grid > div@3", "Conjunction screening", "When the stored screening result was produced. The screened time window is stated above the conjunction table."],
      ["#freshness-sources", "Source chips", "Per CelesTrak group: record count and cache state. The active group shows 403 POLICY SKIP. Also element-age counts and whether the optional Space-Track and N2YO services are configured."],
      ["#freshness-note", "Honesty note", "States that these are predictions from OMM elements, not live sensor observations."],
    ],
  },
  {
    id: "globe", title: "Globe with labels switched on", size: [1440, 900], steps: [{ click: "#toggle-labels" }, { wait: 1200 }], clip: ".globe-region",
    items: [
      [".legend", "Legend", "Marker colours: propagated object, debris source, unclassified, and objects in a selected conjunction."],
      [".globe-credits", "Model credit", "The Earth model is by Akshat under the CC BY 4.0 licence."],
      [".globe-toolbar", "Toolbar", "Camera and display buttons (previous figure)."],
    ],
  },
  // ---------------------------------------------------------------- Conjunctions
  {
    id: "conjunctions", title: "Conjunction Watch table", size: [1060, 900], scale: 2, steps: [{ nav: "conjunctions" }], clip: ".conjunction-panel", clipHeight: 520,
    items: [
      [".events-header h2", "Title and count", "Number of events held in the result file."],
      ["#events-scope", "Scope sentence", "Objects screened, time window, how many rows are shown and how many slow pairs are left out."],
      ["#open-retasking-demo", "Intelligent Retasking link", "Jumps to the retasking experiment."],
      [".conjunction-guide", "How conjunction alerts work", "Fold-out explanation."],
      [".events-table th@0", "Object pair", "The two objects that approach each other."],
      [".events-table th@1", "TCA (UTC)", "Time of Closest Approach."],
      [".events-table th@2", "Miss distance", "Predicted separation at TCA."],
      [".events-table th@3", "Relative velocity", "Speed of one object as seen from the other."],
      [".events-table th@4", "Screening category", "Distance band: High, Medium, Low or Monitor. Not a collision probability."],
      ["#events-body tr@0", "Event row", "Click to open the alert details and highlight both objects on the globe."],
    ],
  },
  {
    id: "alert", title: "Alert details for an ordinary pair", size: [1440, 900], scale: 2,
    steps: [{ nav: "conjunctions" }, { click: "#events-body tr" }], clip: "#event-detail",
    items: [
      ["#event-detail-title", "Pair names", "The two objects."],
      ["#close-event-detail", "Close", "Closes the box and removes the globe highlight. Changing screen does the same."],
      [".event-detail-grid", "Four values", "TCA, miss distance, relative velocity and screening category."],
      ["#event-explanation", "No probability statement", "Explains why no collision probability is given."],
      ["#event-alert-why", "Why this alert triggered", "The distance threshold that the pair crossed."],
      ["#event-context", "Context", "Says whether a retasking replay exists, and warns if the minimum lies at the edge of the window."],
    ],
  },
  {
    id: "alertdemo", title: "Alert details for the demonstration pair 30802 and 33741", size: [1440, 900], scale: 2,
    steps: [{ nav: "conjunctions" }, { js: `const row = [...document.querySelectorAll("#events-body tr")].find((r) => r.dataset.ids.includes("30802") && r.dataset.ids.includes("33741")); row.scrollIntoView({ block: "center" }); row.click();` }], clip: "#event-detail",
    items: [
      [".event-detail-grid", "Four values", "This pair is a Medium category crossing."],
      ["#event-context", "Replay note", "Only this pair has a retasking replay."],
      ["#investigate-in-retasking", "Investigate in Retasking", "Opens the experiment for this pair. The button is hidden for every other pair."],
    ],
  },
  // ---------------------------------------------------------------- Retasking
  {
    id: "rt_overview", title: "Intelligent Retasking: the whole screen", size: [1440, 1780], scale: 1.5, steps: [{ nav: "retasking" }, { until: READY }],
    items: [
      ["#retasking-rail", "Left rail", "Globe, Step 1 scenario controls and the baseline encounter."],
      ["#rt-mission-status", "Status strip", "Where the experiment currently stands."],
      ["#rt-anomaly-panel", "Step 2", "Anomaly detection."],
      [".rt-control-bar", "Step 3", "Policy choice and action buttons."],
      ["#rt-station-panel", "Step 4A", "Is each object visible from the ground station?"],
      ["#rt-retasking-panel", "Step 4B", "Which object should be observed next, and why."],
      ["#rt-lidar-panel", "Step 5", "The latest simulated laser measurement."],
      ["#rt-uncertainty-panel", "Step 6", "How much the uncertainty has shrunk."],
      ["#rt-decision-panel", "Step 7A", "Screening category before and after."],
      ["#rt-comparison-panel", "Step 7B", "All four policies compared."],
    ],
  },
  {
    id: "rt_scenario", title: "Step 1: scenario controls (advanced parameters open)", size: [1440, 1400], scale: 2,
    steps: [{ nav: "retasking" }, { until: READY }, { js: `document.querySelector(".rt-advanced").open = true;` }], clip: "#retasking-rail .rt-rail-section",
    items: [
      ["#rt-preset", "Scenario preset", "Ready-made settings: +5 m/s in-track change on 33741, no-change control, +25 m/s radial change on 30802, or custom."],
      ["#rt-manoeuvre-object", "Target object", "Which object receives the hidden velocity change, or none."],
      ["#rt-ric-direction", "RIC axis", "Direction of the change: In-track, Radial or Cross-track."],
      ["#rt-delta-v", "Delta-V (m/s)", "Size of the injected velocity change."],
      ["#rt-seed", "Seed", "Starting number of the random generator. The same seed reproduces the same run."],
      ["#rt-trial", "Trial", "Which random trial of that seed to replay."],
      ["#rt-budget", "Observation budget", "Maximum number of observations the sensor may take."],
      ["#rt-reset-btn", "Reset / Replay Scenario", "Builds a new simulated session from these values. Changes take effect only after this button."],
    ],
  },
  {
    id: "rt_baseline", title: "Baseline encounter", size: [1440, 1400], scale: 2, steps: [{ nav: "retasking" }, { until: READY }], clip: "#rt-conjunction-panel",
    items: [
      ["#rt-pair-names", "Pair", "The two Fengyun-1C debris objects used by the experiment."],
      ["#rt-tca-utc", "TCA", "Predicted time of closest approach."],
      ["#rt-sgp4-miss", "SGP4 screening miss", "Distance found by the catalogue screener (predicted)."],
      ["#rt-cowell-miss", "Cowell+J2 nominal miss", "Same encounter with the numerical model used inside the experiment. The bracket shows the difference."],
      ["#rt-ekf-miss", "Current EKF estimate", "The filter's best estimate after the simulated observations so far."],
      ["#rt-baseline-note", "Honesty note", "Predictions, not observations; no operational probability."],
    ],
  },
  {
    id: "rt_status", title: "Status strip", size: [1060, 1400], scale: 2, steps: [{ nav: "retasking" }, { until: READY }], clip: "#rt-mission-status",
    items: [
      ["#rt-mission-status .sim-pill", "SIMULATED EXPERIMENT", "Everything on this screen after the baseline uses invented sensor data."],
      ["#rt-workflow-status", "State", "READY, a busy label while the server works, VISIBILITY MASKED or PASS COMPLETE."],
      ["#rt-slot-status", "Slot", "Which of the 9 observation opportunities you are at, and its time offset from the start of the arc."],
      ["#rt-budget-status", "Observations", "Used and allowed."],
      ["#rt-active-policy-pill", "Policy", "The active selection rule."],
    ],
  },
  {
    id: "rt_controls", title: "Step 3: policy and action buttons", size: [1060, 1400], scale: 2, steps: [{ nav: "retasking" }, { until: READY }], clip: ".rt-control-bar",
    items: [
      ['.rt-policy-btn[data-policy="CATALOGUE_ONLY"]', "CATALOGUE_ONLY", "Takes no new observations. The reference case."],
      ['.rt-policy-btn[data-policy="ROUND_ROBIN"]', "ROUND_ROBIN", "Alternates between the visible objects."],
      ['.rt-policy-btn[data-policy="UNCERTAINTY_ONLY"]', "UNCERTAINTY_ONLY", "Observes the object whose position is least certain."],
      ['.rt-policy-btn[data-policy="DECISION_IMPACT"]', "DECISION_IMPACT", "Observes the object expected to reduce doubt about the screening category the most."],
      ["#rt-observe-btn", "Execute Observation", "Runs one simulated measurement on the recommended object. The label names that object, or says why it is disabled."],
      ["#rt-compare-trial-btn", "Compare Policies (1 Trial)", "Runs all four policies on one identical simulated trial."],
      ["#rt-compare-mc-btn", "Compare 8-Trial MC", "Runs all four on 8 random trials and averages. Takes longer."],
    ],
  },
  {
    id: "rt_anomaly", title: "Step 2: anomaly detection panel", size: [1060, 1400], scale: 2, steps: [{ nav: "retasking" }, { until: READY }], clip: "#rt-anomaly-panel",
    items: [
      ["#rt-anomaly-threshold", "Threshold", "NIS value that must be exceeded 3 times in a row."],
      ["#rt-anomaly-objects .rt-badge@0", "NOMINAL", "Object A (30802) behaves as predicted."],
      ["#rt-anomaly-objects .rt-badge@1", "ANOMALY FLAGGED", "Object B (33741) does not."],
      ["#rt-anomaly-objects .rt-mini-kv > div@3", "Max persist NIS", "Largest value sustained over 3 consecutive fixes."],
      ["#rt-anomaly-objects .rt-mini-kv > div@4", "Trigger offset", "Seconds after the start of the arc when the flag was raised."],
      ["#rt-anomaly-objects .rt-mini-kv > div@5", "Causal Q prior", "Whether the extra uncertainty for a possible velocity change was added (once)."],
      ["#rt-anomaly-panel .rt-footnote@1", "Input disclosure", "The detector uses separate simulated position fixes, not the station's laser data."],
    ],
  },
  {
    id: "rt_station", title: "Step 4A: station visibility at the first slot", size: [1440, 1400], scale: 2, steps: [{ nav: "retasking" }, { until: READY }], clip: "#rt-station-panel",
    items: [
      ["#rt-station-coords", "Station", "Latitude, longitude and minimum elevation of the simulated Almaty station."],
      ["#rt-visibility-objects .rt-badge@0", "ELIGIBLE", "Above 15 degrees: may be observed in this slot."],
      ["#rt-visibility-objects .rt-badge@1", "BELOW MASK", "Too low above the horizon: cannot be observed."],
      ["#rt-visibility-objects .rt-mini-kv > div@0", "Elevation", "Angle above the local horizon."],
      ["#rt-visibility-objects .rt-mini-kv > div@1", "Azimuth", "Compass bearing from north."],
      ["#rt-visibility-objects .rt-mini-kv > div@2", "Slant range", "Straight-line distance from station to object."],
      ["#rt-visibility-note", "Slot note", "Time of the slot and the eligible NORAD IDs."],
    ],
  },
  {
    id: "rt_recommend", title: "Step 4B: recommendation when both objects are visible (after 2 observations)", size: [1440, 1400], scale: 2,
    steps: [{ nav: "retasking" }, { until: READY }, { observe: 2 }], clip: "#rt-retasking-panel",
    items: [
      ["#rt-rec-target-badge", "Recommended target", "NORAD ID and name chosen by the active policy."],
      ["#rt-rec-reason", "Reason", "A sentence comparing the two candidates."],
      [".rt-bar-row@0", "Candidate bar", "One bar per eligible object. Longer means more expected information."],
      [".rt-bar-row@1", "Selected candidate", "Marked SELECTED. EIG is expected information gain in nats; delta sigma squared is the expected drop in miss-distance variance; Tr(P) is the position uncertainty."],
    ],
  },
  {
    id: "rt_lidar", title: "Step 5: simulated measurement and filter update (after 6 observations, log open)", size: [1440, 1500], scale: 2,
    steps: [{ nav: "retasking" }, { until: READY }, { observe: 6 }, { js: `document.querySelector(".rt-log-details").open = true;` }], clip: "#rt-lidar-panel",
    items: [
      ["#rt-last-obs-summary > div@0", "Latest target", "Object observed last."],
      ["#rt-last-obs-summary > div@1", "Simulated range z", "The invented laser distance, including 10 m noise."],
      ["#rt-last-obs-summary > div@2", "Predicted h(x⁻)", "What the filter expected before seeing the measurement."],
      ["#rt-last-obs-summary > div@3", "Innovation and NIS", "Measured minus predicted, and its size relative to expectation."],
      ["#rt-last-obs-summary > div@4", "Position sigma", "Uncertainty of that object before and after the update."],
      ["#rt-last-obs-summary > div@5", "PSD check", "Confirms the covariance matrix is still mathematically valid."],
      [".rt-log-details summary", "Observation log", "Click to show every observation, newest first."],
      ["#rt-obs-log-body tr@0", "Log row", "Slot, time offset, target, range, innovation, NIS and uncertainty change."],
    ],
  },
  {
    id: "rt_uncertainty", title: "Step 6: uncertainty before and after", size: [1440, 1500], scale: 2,
    steps: [{ nav: "retasking" }, { until: READY }, { observe: 6 }], clip: "#rt-uncertainty-panel",
    items: [
      ["#rt-psd-badge", "PSD badge", "Both covariance matrices are valid."],
      [".rt-unc-row@0", "Miss-axis sigma at TCA", "Uncertainty of the predicted miss distance. Gold bar before, cyan bar after."],
      [".rt-unc-row@1", "Object A position sigma", "Size of A's position uncertainty."],
      [".rt-unc-row@2", "Object B position sigma", "Size of B's position uncertainty."],
    ],
  },
  {
    id: "rt_decision", title: "Step 7A: screening category before and after", size: [1060, 1500], scale: 2,
    steps: [{ nav: "retasking" }, { until: READY }, { observe: 6 }], clip: "#rt-decision-panel",
    items: [
      ["#rt-band-shift-badge", "Shift badge", "CATEGORY UPDATED when the category changed."],
      [".rt-decision-row@0", "Before", "Estimated miss, entropy H, boundary ambiguity B and category with no observations."],
      [".rt-decision-row@1", "After", "The same four values after the observations."],
      [".rt-prob-bar@0", "Probability bar", "Share of probability in each distance band under the simulated uncertainty."],
      [".rt-prob-legend", "Legend", "Colour of each distance band."],
    ],
  },
  {
    id: "rt_compare1", title: "Step 7B: one paired trial", size: [1060, 1500], scale: 2, steps: [{ nav: "retasking" }, { until: READY }], clip: "#rt-comparison-panel",
    items: [
      ["#rt-compare-mode-badge", "Mode", "SINGLE PAIRED TRIAL or MONTE CARLO with the trial count."],
      [".rt-compare-table th@1", "Classification", "Did the policy end in the same category as the simulated truth? FLIP means the category differs from the starting one."],
      [".rt-compare-table th@2", "Miss absolute error", "Distance between estimated and true miss distance."],
      [".rt-compare-table th@3", "Sigma miss", "Remaining uncertainty of the miss distance at TCA."],
      [".rt-compare-table th@4", "Entropy", "Remaining doubt about the category, in nats."],
      [".rt-compare-table th@5", "Observation allocation", "How many observations went to each object."],
    ],
  },
  {
    id: "rt_compare8", title: "Step 7B: eight-trial Monte Carlo", size: [1060, 1500], scale: 2,
    steps: [{ nav: "retasking" }, { until: READY }, { click: "#rt-compare-mc-btn" }, { until: `document.querySelector("#rt-compare-mode-badge").textContent.includes("MONTE")` }], clip: "#rt-comparison-panel",
    items: [
      ["#rt-compare-mode-badge", "Mode", "Now an average over 8 trials."],
      ["#rt-compare-body tr@0", "Catalogue only", "No observations: wrong category in every trial."],
      ["#rt-compare-body tr@3", "Active policy row", "The policy currently selected is shaded."],
    ],
  },
  {
    id: "rt_spent", title: "Step 4A after the observation budget is used", size: [1440, 1500], scale: 2,
    steps: [{ nav: "retasking" }, { until: READY }, { observe: 6 }], clip: "#rt-station-panel",
    items: [
      ["#rt-visibility-objects .rt-badge@0", "VISIBLE · NO BUDGET", "Geometrically visible, but no observation can be scheduled."],
      ["#rt-visibility-note", "Explanation", "States that the budget is exhausted and lists what is above the mask."],
    ],
  },
  // ---------------------------------------------------------------- Learn and demo
  {
    id: "learn", title: "Learn SANJAYA: principle and pipeline", size: [1440, 1900], scale: 1.5, steps: [{ nav: "learn" }], clip: "#learn-workspace", clipHeight: 580,
    items: [
      ["#learn-workspace h1", "Title", "Entry point for newcomers."],
      ["#learn-workspace svg", "Pipeline diagram", "The eight stages and the source file for each."],
    ],
  },
  {
    id: "demo1", title: "Guided Demo, step 1", size: [1440, 900], scale: 1.5, steps: [{ click: "#guided-demo-toggle" }, { wait: 1200 }],
    items: [
      ["#demo-mode-badge", "DEMO MODE badge", "Shown while the demo runs; reminds you that sensor data is simulated. Refresh is hidden."],
      ["#guided-demo-toggle", "Exit Demo", "Leaves the demo and returns Home."],
      ["#tour-step-badge", "Step counter", "Position within the nine steps."],
      [".tour-body", "Explanation", "What is happening, why, what to observe and the next action."],
      ["#tour-prev", "Previous", "Goes back one step."],
      ["#tour-next", "Next Step", "Goes forward; on step 9 it finishes the demo."],
      ["#tour-close", "Close", "Same as Exit Demo."],
    ],
  },
];

// Demo steps 2 to 9 are captured without callouts, after doing what each step asks.
export const DEMO_STEPS = {
  3: [{ click: "#events-body tr" }],
  4: [{ until: READY }],
  7: [{ observe: 3 }],
  8: [{ observe: 8 }],
};
