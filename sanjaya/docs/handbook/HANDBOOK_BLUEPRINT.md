# SANJAYA Project Handbook: Documentation Blueprint

Prepared 9 December 2026 from the current working tree (commit `e95bde2` plus uncommitted changes), and updated the same day after the UI fixes and the audience clarification.
This is the plan for the handbook, not the handbook. Final drafting has not started.

## 0. Ground rules for the handbook

### 0.0 Who it is for

- **Internal learning only**, for you and your teammates. It is not a company submission.
- The reader knows nothing about SANJAYA or Space Domain Awareness. Every term is explained before it is used.
- Depth is professional undergraduate engineering: equations and code where they aid understanding, no filler theory.
- Final format: **PDF**, about 40 to 55 pages.
- Unknown facts appear as visible placeholders, for example `[CONFIRM: why the Almaty station was chosen]`. Team roles, design reasons and project history are never invented.

### 0.0.1 The pattern for every technical chapter

1. **What it means** (plain words and a picture).
2. **Why we use it** (the problem it solves; a placeholder if the real reason is not recorded).
3. **How we implemented it** (the method, then the equations).
4. **Files and technologies** (functions, libraries, versions).
5. **On screen** (labelled screenshot of every important box, button and panel).
6. **How it connects** (what comes in, what goes out, which chapter is next).
7. **Check yourself** (a few recall questions with short answers in the appendix).

The "Evaluator questions" in section 1 become the "Check yourself" questions, so they also prepare the team to explain the project.

### 0.1 Data labels (use on every figure, table and screenshot)

| Label | Meaning | Examples in SANJAYA |
|---|---|---|
| **[PUBLIC]** | Real data downloaded from a public provider | CelesTrak OMM elements (retrieved 2026-12-07 16:35 UTC, 2120 records) |
| **[PREDICTED]** | Computed from public elements by an orbit model | SGP4 positions, orbit lines, TCA, miss distance, Cowell+J2 arc |
| **[SIMULATED]** | Invented under stated assumptions for an experiment | Covariance, injected velocity change, 3D position fixes, LiDAR ranges, EKF estimates, policy trials |

Nothing in SANJAYA is a real sensor measurement.

### 0.2 Wording rules

- "Screening category", never "collision probability".
- Anomaly detection and sensor choice are statistics and information theory. **No machine learning is implemented.**
- Do not call Decision-Impact better than Round Robin. Stored tests do not show that at budget 6.
- Planned work goes only in the last chapter, in future tense.

### 0.3 Size and reading path

The chapters below add up to about 50 pages, plus about 3 pages of appendices. Screenshots sit inside the chapter that explains the concept, so each one is shown once. The order follows the learning sequence in your 7 December study guide: foundations, orbits, data and SGP4, conjunctions, visualisation, detection and tasking, whole-system walkthrough.

---

## 1. Chapter blueprint

Screenshot IDs (S..) are defined in section 3. Diagram IDs (D..) are listed in section 1.17.

### Chapter 1. The problem: Space Domain Awareness (3 pages)
- **From scratch:** orbit, LEO, satellite versus debris, why 14 km/s matters, the 2007 Fengyun-1C and 2009 Iridium/Cosmos events that produced the debris groups used here, conjunction, what an operator must decide, limited sensor time.
- **Source:** `frontend/js/learn_sanjaya.js` (modules `overview`, `limitations`); `README.md`.
- **Technology:** none.
- **Screenshots:** S01.
- **Diagrams:** D01 SDA loop (observe, estimate, predict, decide, retask).
- **Evidence:** group counts in `data/omm_metadata.json`. Historical event facts need an external citation (see section 6).
- **Evaluator questions:** Who is the user? What decision does SANJAYA support? What is new compared with a catalogue viewer?

### Chapter 2. SANJAYA at a glance (3 pages)
- **From scratch:** the five screens, the end-to-end flow, the three data labels, what is and is not claimed.
- **Source:** `frontend/index.html`, `frontend/js/app.js`, `frontend/js/dashboard.js` (`setActiveView`).
- **Technology:** browser client plus local Python server.
- **Screenshots:** S01, S18, S19.
- **Diagrams:** D02 system architecture, D03 data lineage with the three labels.
- **Evidence:** `docs/evidence/demo_walkthrough_output.json`.
- **Evaluator questions:** Walk me through one object from download to decision. Which parts are real?

### Chapter 3. Orbital mechanics primer (4 pages)
- **From scratch:** position and velocity, orbital elements (inclination, eccentricity, mean motion, period, altitude), epoch and element age, why elements go stale, perturbations (J2, drag), reference frames TEME, Earth-fixed, station SEZ, and RIC, UTC and sidereal time.
- **Source:** `backend/orbital/propagator.py` (`propagate_record`, `parse_epoch`); `backend/retasking/frames.py` (`gmst_radians`, `teme_to_ecef_matrix`, `ecef_to_sez_matrix`); `backend/retasking/uncertainty.py` (`ric_to_teme_matrix`); `frontend/js/orbit_math.js` (`deriveOrbitalParameters`).
- **Technology:** `sgp4` 2.27, `satellite.js` 6.0.2, NumPy.
- **Screenshots:** S05.
- **Diagrams:** D04 orbital elements, D05 the four frames.
- **Evidence:** `tests/test_propagator.py`, `tests/test_orbit_closure.py`.
- **Evaluator questions:** What is TEME? Why SGP4 and not numerical integration for the catalogue? What do you neglect (UT1-UTC, polar motion)?

### Chapter 4. Technology stack and how to run it (2 pages)
- **From scratch:** client and server, HTTP and JSON, virtual environment, vendored libraries, why no framework and no database.
- **Source:** `requirements.txt`, `scripts/launch_demo.ps1`, `scripts/check_demo_env.py`, `backend/main.py` (`create_server`, `main`), `frontend/vendor/`.
- **Technology:** see table below. The "why" column is a rationale inferred from the code; the team must confirm it (section 6).

| Component | Version | Used for | Rationale to confirm |
|---|---|---|---|
| Python | 3.12.10 | Backend | Scientific libraries |
| NumPy | 2.5.5 | Arrays, linear algebra | Vectorised screening |
| SciPy | 1.18.1 | `cKDTree`, DOP853 integrator, bounded minimiser, Sobol | Tested numerical routines |
| sgp4 | 2.27 | Standard propagator for OMM/TLE | Matches the element format |
| requests | 2.34.2 | CelesTrak, optional Space-Track and N2YO | Simple HTTP client |
| pytest | 9.2.0 | Python tests | |
| `http.server` (standard library) | with Python | `ThreadingHTTPServer` API and static files | No extra dependency, runs on-premises |
| Vanilla JavaScript ES modules | | UI | No build step |
| Three.js | r170, vendored | 3D globe | Offline use |
| satellite.js | 6.0.2, vendored | Browser SGP4 | Live motion without server polling |
| Node.js | 24.17.0 | Frontend tests only | `node:test`, no npm packages |
| Inter, IBM Plex Mono, `earth.glb` | vendored | Fonts, Earth model (CC BY 4.0) | |

- **Screenshots:** terminal start-up and preflight output (S22).
- **Diagrams:** D02 (reuse), D06 deployment on one machine.
- **Evidence:** `.venv` package list; the frontend references no external assets (only three credit links).
- **Evaluator questions:** Why not React or FastAPI? Does it run without internet? How would it scale?

### Chapter 5. Data ingestion and freshness (3 pages)
- **From scratch:** what an OMM record is, field by field with one real example; NORAD ID; providers; caching and rate limits; element age versus download age versus propagation time versus screening time.
- **Source:** `backend/ingestion/fetch_omm.py` (`fetch_catalogue`, `fetch_group`, `validate_record`, `merge_records`, `parse_csv_records`, `load_cached_catalogue`); `spacetrack.py` (`SpaceTrackClient`); `n2yo.py` (`N2YOComparator`); `backend/main.py` (`refresh_catalogue`, `compute_freshness`).
- **Technology:** OMM JSON/CSV, 2-hour minimum refresh, no re-polling after HTTP 403.
- **Screenshots:** S02, S03.
- **Diagrams:** D07 refresh decision flow, D08 freshness states.
- **Evidence:** `tests/test_fetch_omm.py`, `tests/test_live_integration.py`.
- **Must state:** the `active` group returned 403, so the catalogue is 18 station-group objects and 2102 debris objects; `OBJECT_TYPE` is UNKNOWN for every record; Space-Track conjunction messages are not ingested.
- **Evaluator questions:** Why only 2120 objects? What happens if CelesTrak is down? How old is the data?

### Chapter 6. Propagation, object catalogue and 3D globe (4 pages)
- **From scratch:** propagation, search and filtering, classification, TEME to scene coordinates, why only some objects are drawn.
- **Source:** `backend/main.py` (`propagate_current_positions`, `get_state_payload`); `frontend/js/orbit_math.js` (`classifyCatalogueRecord`, `classifyObjectFreshness`, `computeGlobalFreshnessState`, `generateSgp4TemeOrbit`); `frontend/js/globe.js` (`SanjayaGlobe`, `_selectDisplaySubset`, `plotObjects`, `updateLivePositions`, `showTrajectory`, `highlightObjects`); `dashboard.js` (`renderObjectList`, `applyObjectFilter`, `selectObject`).
- **Technology:** SGP4, Three.js, browser update every 2 s, server sync every 30 s, static-file fallback.
- **Screenshots:** S01, S04, S05, S06.
- **Diagrams:** D09 propagation and render loop.
- **Evidence:** `tests/test_orbit_closure.py`, `tests/test_home_and_demo.mjs`; filter counts checked in the browser on 9 December (Satellite 18, Debris list capped at 300 rows, Unclassified 0).
- **Must state:** the globe draws a sample (all station objects and Cosmos debris, 20 Iridium and 40 Fengyun fragments); the list shows at most 300 rows; "Satellite" means "from the stations or active group", not a verified type.
- **Evaluator questions:** Are these live positions? Why does the globe show fewer objects than 2120? How accurate is SGP4?

### Chapter 7. Conjunction screening (4 pages)
- **From scratch:** relative position and velocity, TCA, miss distance, why all-pairs checking is expensive, broad phase then refinement, screening versus collision probability.
- **Source:** `backend/screening/conjunction.py` (`screen_full_catalogue`, `_refine_interval_tca_precise`, `_build_event_payload`, `risk_band`, `main`); `dashboard.js` (`renderEvents`, `selectEvent`). State that `screen_pairs`/`refine_tca` is the older path used by tests, `relative_state` is an unimplemented stub, and `scenario.py:fast_screen_catalogue` is a second screener used for scenario selection.
- **Technology:** `SatrecArray`, `cKDTree`, linear closest-approach bound, bounded 1-D minimisation. Window 4 h, step 10 s, threshold 10 km, fast crossings at 1 km/s or more. Bands: under 1 km High, under 5 Medium, under 25 Low, else Monitor.
- **Screenshots:** S07, S08, S09.
- **Diagrams:** D10 screening funnel with the real counts, D11 TCA geometry.
- **Evidence:** `tests/test_conjunction.py`, `tests/test_full_catalogue_screening.py`, `tests/test_conjunction_panel.mjs`; stored run: 519 candidate pairs, 576 refinements, 329 fast crossings (3 High, 80 Medium, 246 Low), 59 slow pairs, 4.76 s.
- **Must state:** the stored window (2026-12-07 17:00 to 21:00 UTC) is in the past and is a replay.
- **Evaluator questions:** Why no Pc? Can the 10 s step miss a fast encounter? How was TCA validated? Why exclude slow pairs?

### Chapter 8. Uncertainty and numerical dynamics (2 pages)
- **From scratch:** Gaussian error, covariance matrix, ellipsoid, RIC axes, state transition matrix, J2.
- **Source:** `uncertainty.py` (`SimulatedCovarianceModel`, `UncertaintyPropagator.compute_stm`, `.propagate`, `cov_6x6_metrics`); `scenario.py` (`propagate_cowell_j2`, `run_no_anomaly_control`, `run_matched_dynamics_no_anomaly_control`).
- **Technology:** Cowell with J2, SciPy DOP853, central-difference STM.
- **Screenshots:** S14.
- **Diagrams:** D12 covariance growth in RIC.
- **Evidence:** `tests/test_milestone1_retasking.py`; demo pair SGP4 3.396 km versus Cowell+J2 3.413 km.
- **Must state:** public OMM has no covariance, so all uncertainty values are [SIMULATED]; no drag in the numerical model.
- **Evaluator questions:** Where do the sigma values come from? How sensitive are results to them? Why not SGP4 inside the filter?

### Chapter 9. Anomaly detection (3 pages)
- **From scratch:** residual, innovation, chi-square, NIS, false alarm, why three in a row.
- **Source:** `anomaly.py` (`simulate_truth_with_impulse`, `detect_residual_anomaly`, `compute_max_persistent_nis`, `calibrate_window_nis_threshold`, `run_nis_monte_carlo_calibration`, `run_calibrated_sensitivity_sweep`).
- **Technology:** persistent NIS test; thresholds 12.144 (0 to 1500 s) and 13.145 (30 min); Wilson interval.
- **Screenshots:** S11.
- **Diagrams:** D13 NIS time series with threshold (generate from code), D14 detector decision tree.
- **Evidence:** `tests/test_milestone2a_anomaly.py`; window false-alarm rates 2.0% and 1.0% on 100 trials; demo flags 33741 at +1140 s with maximum NIS 21.62.
- **Needs new evidence:** detection rate against impulse size. A quick probe during review (not stored in the repository) gave 3/100 at 1 m/s and 8/100 at 2 m/s, so small manoeuvres are mostly missed.
- **Must state:** detector input is separate simulated 3D position fixes, not LiDAR; the debris objects cannot really manoeuvre, so the impulse is a test stimulus.
- **Evaluator questions:** What is the smallest detectable manoeuvre? False-alarm rate? Is this AI? What happens with one bad measurement?

### Chapter 10. Ground station, simulated LiDAR and EKF (4 pages)
- **From scratch:** elevation, azimuth, range, horizon mask, laser ranging, two-way light time, predict and update, Kalman gain, why one range value can still shrink a 3D uncertainty.
- **Source:** `frames.py` (`ALMATY_STATION`, `compute_pointing_geometry`, `compute_visibility_windows`); `lidar.py` (`SimulatedLidarConfig`, `solve_two_way_light_time`, `predict_lidar_measurement_and_jacobian`, `generate_simulated_lidar_observations`); `ekf.py` (`run_lidar_ekf`, `ProcessNoiseConfig`, `run_ekf_monte_carlo_whitening`).
- **Technology:** Almaty 43.222 N 76.851 E, 15 degree mask, 10 m range sigma, Joseph-form EKF, zero process noise in the service.
- **Screenshots:** S12, S13, S14.
- **Diagrams:** D15 station geometry, D16 light-time legs, D17 EKF cycle.
- **Evidence:** `tests/test_stage2b_lidar_ekf.py`; 28 updates reduce position RSS 7.830 to 0.678 km and miss sigma 1.089 to 0.370 km; maximum light-time effect 40.491 m (transmit reference); 15-trial mean NIS 0.9365.
- **Evaluator questions:** Is any measurement real? Why Almaty? Why EKF and not UKF or batch least squares? What do weather and daylight do?

### Chapter 11. Intelligent retasking (5 pages)
- **From scratch:** one sensor and two targets, observation budget, probability across distance bands, entropy, expected information gain, the four policies.
- **Source:** `policy.py` (`gaussian_3d_band_probabilities`, `shannon_entropy_nats`, `compute_causal_manoeuvre_covariance`, `_evaluate_candidate_counterfactual`, `score_retasking_candidates`, `build_paired_retasking_trial`, `_evaluate_policy_on_trial`, `run_retasking_monte_carlo`); `service.py` (`RetaskingWorkflowService.reset_session`, `recommend_next_observation`, `execute_next_observation`, `get_policy_comparison`).
- **Technology:** midpoint-shifted unscrambled 2^10 Sobol points (Rao-Blackwellised), 15-node Gauss-Hermite quadrature, paired Monte Carlo.
- **Screenshots:** S10 to S17.
- **Diagrams:** D18 pass timeline (arc 0 to 1500 s, 9 slots 1530 to 1770 s, TCA 1800 s), D19 one decision step, D20 causal separation (what the scheduler may and may not see).
- **Evidence:** `tests/test_stage2c_retasking.py`; `docs/evidence/policy_robustness.json` and `evidence_summary.json`. Report all regimes, including ties and losses. Example: 200 trials, +5 m/s, seed 72000, mean miss error Round Robin 0.358, Uncertainty-Only 0.403, Decision-Impact 0.366.
- **Must state:** one hard-coded pair, one station; eligibility also requires the simulated truth to be visible (a small truth dependency).
- **Evaluator questions:** Does your method beat the simple baseline? Why not? When would it help? Does the scheduler see the truth? Why entropy and not covariance trace?

### Chapter 12. Backend architecture and API (2 pages)
- **From scratch:** route, request, response, session state.
- **Source:** `backend/main.py` (`SanjayaService`, `make_handler`), `backend/retasking/__init__.py`, `docs/API_REFERENCE.md`.
- **Technology:** `ThreadingHTTPServer`; GET `/api/state`, `/positions`, `/status`, `/compare/n2yo`, `/retasking/{state,policies,recommend,conjunction,compare}`; POST `/api/refresh`, `/retasking/{policy,reset,recommend,observe,compare}`.
- **Screenshots:** S23 (one JSON response).
- **Diagrams:** D21 module dependencies, D22 sequence for "Execute Observation".
- **Evidence:** `tests/test_stage3a_backend_integration.py`, `tests/test_stage3c_system_validation.py`, `tests/test_live_integration.py`.
- **Must state:** no authentication, no HTTPS; binds to 127.0.0.1 by default; one shared in-memory session.
- **Evaluator questions:** Is it secure? What if two users click at once? Where is data stored?

### Chapter 13. The whole system in one walkthrough (3 pages)
- **From scratch:** follow one object from download to globe marker, one conjunction from screening to table row, and one injected velocity change from detection to updated screening category; then Learn SANJAYA and the Guided Demo.
- **Source:** `frontend/js/app.js`, `guided_tour.js` (`GuidedTourController`, 9 steps), `learn_sanjaya.js` (11 modules), `backend/main.py`.
- **Screenshots:** S18, S19, S20, plus a screen index pointing to every other screenshot.
- **Diagrams:** D25 end-to-end sequence, D23 screen navigation map.
- **Evidence:** `tests/test_home_and_demo.mjs`, `test_ui_consistency.mjs`, `test_stage5_ux_and_learn.mjs`; all nine demo steps checked in a browser at 1440x900 and 1366x768 on 9 December.
- **Evaluator questions:** Explain the system in two minutes. Where does data change from predicted to simulated?

### Chapter 14. Testing, results and reproducibility (2 pages)
- **From scratch:** unit test, integration test, seed, Monte Carlo, confidence interval.
- **Source:** `tests/`, `scripts/generate_evidence.py`, `run_demo_walkthrough.py`, `policy_robustness.py`, `docs/EXPERIMENTAL_EVIDENCE.md`.
- **Evidence:** 9 December run after the UI fixes: 85 Python tests and 34 Node tests passed; data file hashes unchanged.
- **Screenshots:** S24 test output.
- **Diagrams:** D24 test coverage map by module.
- **Evaluator questions:** How do I reproduce a number? Which claims have no test? What is your evaluation set?

### Chapter 15. The competition brief: asked, delivered, extra, limits (3 pages)
- **Content:** what PS 01 asks, in plain words; our delivery (section 4.1 to 4.3); work beyond the brief (section 4.4); limits: simulated covariance, no real sensor data, one pair and one station, no ML, no Pc, no security.
- **Source:** competition page captures, `docs/SCIENTIFIC_METHODOLOGY_AND_LIMITATIONS.md`, `learn_sanjaya.js` (`limitations`).
- **Evaluator questions:** Which requirement is weakest? What would break first with real data?

### Chapter 16. Missing requirements and roadmap (final 3 pages)
- Content planned in section 5. Written entirely in future tense.

### Appendices
Glossary (OMM, SGP4, TEME, RIC, TCA, NIS, EKF, PSD, EIG, Pc); source file index (section 2); command sheet; evaluator question bank with short answers; credits and licences.

### 1.17 Diagram list
D01 SDA loop. D02 architecture. D03 data lineage. D04 orbital elements. D05 frames. D06 deployment. D07 refresh flow. D08 freshness states. D09 render loop. D10 screening funnel. D11 TCA geometry. D12 covariance growth. D13 NIS series. D14 detector tree. D15 station geometry. D16 light time. D17 EKF cycle. D18 pass timeline. D19 decision step. D20 causal separation. D21 module dependencies. D22 observation sequence. D23 navigation map. D24 test coverage. D25 end-to-end sequence.

---

## 2. Source-file mapping

| File | Lines | What it does | Chapter |
|---|---|---|---|
| `backend/main.py` | 647 | HTTP server, API routes, freshness, refresh | 4, 5, 6, 12 |
| `backend/ingestion/fetch_omm.py` | 569 | CelesTrak download, validation, merge, cache | 5 |
| `backend/ingestion/spacetrack.py` | 205 | Optional Space-Track element fallback | 5 |
| `backend/ingestion/n2yo.py` | 134 | Optional position cross-check | 5 |
| `backend/orbital/propagator.py` | 250 | SGP4 export used by static fallback | 3, 6 |
| `backend/screening/conjunction.py` | 866 | Full-catalogue screening | 7 |
| `backend/retasking/scenario.py` | 412 | Demo pair, Cowell+J2, controls | 8 |
| `backend/retasking/uncertainty.py` | 303 | Covariance model and propagation | 8 |
| `backend/retasking/anomaly.py` | 1030 | NIS detector and calibration | 9 |
| `backend/retasking/frames.py` | 230 | Frames, station, visibility | 3, 10 |
| `backend/retasking/lidar.py` | 377 | Simulated two-way ranging | 10 |
| `backend/retasking/ekf.py` | 437 | Joseph-form EKF | 10 |
| `backend/retasking/policy.py` | 1274 | Band probabilities, EIG, policies, Monte Carlo | 11 |
| `backend/retasking/service.py` | 835 | Interactive workflow session | 11, 12 |
| `backend/retasking/__init__.py` | 171 | Package exports | 12 |
| `frontend/index.html` | 632 | All screens | 13 |
| `frontend/js/app.js` | 250 | Start-up, timers, fallback | 2, 6 |
| `frontend/js/dashboard.js` | 574 | Catalogue, conjunction table, freshness | 6, 7, 13 |
| `frontend/js/globe.js` | 1369 | Three.js globe | 6 |
| `frontend/js/orbit_math.js` | 417 | Browser orbit maths and classification | 3, 6 |
| `frontend/js/retasking.js` | 706 | Retasking panels | 11 |
| `frontend/js/retasking_helpers.js` | 258 | Button rules, explanations, normalisation | 11, 13 |
| `frontend/js/guided_tour.js` | 209 | Guided Demo | 13 |
| `frontend/js/learn_sanjaya.js` | 297 | Learn page | 13 |
| `frontend/css/style.css` | 1209 | Layout and visual style | 13 |
| `scripts/*.py`, `launch_demo.ps1` | | Preflight, launch, evidence generation | 4, 14 |
| `tests/` (12 Python, 6 Node files) | | Verification | 14 |
| `data/*.json` | | Catalogue [PUBLIC], positions and events [PREDICTED] | 5, 7 |

---

## 3. Screenshot checklist

Capture at 1440 x 900 (retasking and Learn taller), from a fresh page load. **Every important box, button, chart and panel gets a numbered callout.** Under each image, a table: number, name, what it means in plain words, where the value comes from (file or API field), data label, and what happens on click.

| ID | Screen and state | Callouts required |
|---|---|---|
| S01 | Home | Brand; five nav buttons; data status dot and text; Launch Demo; Refresh; UTC clock; count badge; "What am I looking at?"; search; four filters; three counters; object rows and status chips; selected-object panel; globe; legend; credits; conjunction strip; scope sentence; Intelligent Retasking link |
| S02 | Home, Timestamps panel open | Four timestamps; state chip; per-source chips including the 403 skip; element age counts; Space-Track and N2YO status |
| S03 | Globe toolbar close-up | SGP4 PREDICTED; selected object's epoch and element age; window selector; Timestamps; zoom in, zoom out, reset, orbit toggle, label toggle |
| S04 | Object Catalogue with a search and the Debris filter | Search text; active filter; result rows; 300-row cap |
| S05 | Selected-object details | Name and category; NORAD, international ID, epoch, status; altitude, period, inclination, eccentricity; position; velocity; source |
| S06 | Globe with a selected orbit and labels | Marker colours; orbit line; label |
| S07 | Conjunction Watch table | Count; scope line; five data columns; category chips; guide |
| S08 | Alert detail, ordinary pair | Four values; Pc note; "Why this alert triggered"; no-replay line |
| S09 | Alert detail, demo pair 30802/33741 | Investigate button; close button |
| S10 | Retasking, initial (Step 2 now sits above the Step 3 control bar) | Left rail: preset, advanced parameters, Reset, baseline encounter (TCA, SGP4, Cowell+J2, EKF); status strip; policy buttons; Execute, Compare 1 Trial, Compare 8-Trial MC |
| S11 | Step 2 anomaly | Threshold; two object cards; maximum NIS, trigger offset, prior applied; input disclosure |
| S12 | Step 4A and 4B, both before and after the budget is used | Elevation, azimuth, range; badges ELIGIBLE, BELOW MASK, VISIBLE · NO BUDGET; rationale; candidate bar, EIG, variance reduction, trace |
| S13 | Step 5 after six observations, log open | Range, prediction, innovation, NIS, sigma change, PSD; log columns |
| S14 | Step 6 | Three before/after bars; PSD badge |
| S15 | Step 7A | Two stacked bars; miss, H, B; four-colour legend; disclaimer |
| S16 | Step 7B single trial | Six columns; flip labels; allocation bar |
| S17 | Step 7B 8-trial Monte Carlo | Accuracy fraction; mean errors; allocation |
| S18 | Learn SANJAYA | Principle box; 8-box pipeline; module card; opened technical details |
| S19 | Guided Demo, step 1 | Demo badge; Exit; step counter; What, Why, Observe, Next action; Previous, Next |
| S20 | Guided Demo steps 2 to 9 | One image per step |
| S21 | Advanced scenario parameters open | Target, direction, delta-v, seed, trial, budget |
| S22 to S24 | Start-up terminal, one API response, test results | Command and key lines |

Status on 9 December: the main screens and all nine Guided Demo steps were captured in a headless browser and inspected after the fixes, with no browser errors. These are working captures without callouts, in a temporary folder, and will be retaken for the handbook.

### 3.1 UI issues: fixed on 9 December

| Issue | Fix | Check |
|---|---|---|
| Globe strip and object panel showed different element ages | Strip now shows the selected object; with nothing selected it says "Newest epoch". The Timestamps panel label reads NEWEST ELEMENT EPOCH | Values matched on selection and after the 30 s server sync |
| ELIGIBLE badges beside "Eligible: None" after the budget | Badges read VISIBLE · NO BUDGET (or NOT TASKED, SLEWING); the note says why | Seen at 6 of 6 observations |
| Step 3 appeared above Step 2, so the demo jumped backwards | Anomaly panel moved above the control bar; 7A is full width | Step labels read 1 to 7B in order |
| Alert box stayed open after navigating | Any navigation closes it and clears the highlight | Checked from Conjunction Watch and from Home |
| Found during the demo check: the card hid content (91% of the alert box in step 3) | Card moves to the left on steps 3 and 5 to 9 | 0% of the described panels hidden at both sizes |

Tests: `tests/test_ui_consistency.mjs`. No backend or scientific code changed in these fixes.

### 3.2 Still worth explaining in the handbook

1. The "Conjunction screening" timestamp is when screening was run, not the window screened.
2. A single trial and the 8-trial Monte Carlo can rank policies differently. In the single replay, Uncertainty-Only had the smallest miss error; in the 8-trial run, Round Robin had lower entropy than Decision-Impact.

---

## 4. Competition requirement matrix

Source: Sahasranshu Technologies PS 01 page. The headings of features 05 and 06, one resources line and one deliverable heading are cut off in the captures; names marked * are inferred.

Status: **Done**, **Partial**, **Missing**.

### 4.1 Required features

| Asked | Implemented | Evidence | Partial or missing | Realistic next step | Status |
|---|---|---|---|---|---|
| 01 LiDAR-based object tracking | Simulated two-way range, visibility, EKF | `test_stage2b_lidar_ekf.py`; 7.830 to 0.678 km | Ground only, one station, one pair, no detection of unknown objects, no space-based LiDAR | Any screened pair; second station | Partial |
| 02 AI/ML sensor fusion of LiDAR, radar, optical, catalogues | Catalogue prior plus LiDAR in an EKF | Same | No radar, no optical, no ML | Simulated radar and optical measurements in the same EKF | Partial (small) |
| 03 Predictive orbital intelligence: physics-informed ML, close approaches, collision risk with uncertainty | SGP4, Cowell+J2, screening, TCA, simulated covariance, distance-band probabilities | `test_conjunction.py`, `test_full_catalogue_screening.py`, `test_milestone1_retasking.py` | No ML; no Pc; uncertainty only for the demo pair | 2D Pc from simulated covariance, clearly labelled; optional ML residual model | Partial |
| 04 Anomaly detection: manoeuvres, deviations, hazardous proximity | Persistent NIS detector; proximity bands | `test_milestone2a_anomaly.py` | Demo pair only; weak below a few m/s | Detection-rate table; run on any object | Partial |
| 05* Autonomous surveillance: scheduling, prioritisation, association, explainable alerts | Four policies, EIG ranking, rationale text, "why this alert" | `test_stage2c_retasking.py` | Operator clicks each observation; two targets; **no object association** | Auto-run mode; multi-pair priority queue; gated association | Partial |
| 06* Command platform: scalable, secure, on-premises, real-time, analytics, decision support | Local web dashboard, globe, tables, charts, guided demo | UI tests; screenshots | No authentication or HTTPS; no database; cached rather than streaming data; one shared session | Token login, audit log, scheduled refresh, scale benchmark | Partial |

### 4.2 Deliverables

| Asked | Implemented | Missing | Next | Status |
|---|---|---|---|---|
| SDA prototype: detection, tracking, characterisation, fusion, prediction | Tracking and prediction | Detection of new objects, multi-sensor fusion; characterisation is only a source-group category | Radar/optical; size and type from an extra public source | Partial |
| Trajectories, close approaches, risk with uncertainty | Trajectories and close approaches; uncertainty for one pair | Risk probability | Pc and uncertainty for any selected pair | Partial |
| Command platform demonstration | Dashboard and Guided Demo | Recorded fallback not verified | Rehearse offline | Done for a demonstration |
| Evaluation report: tracking accuracy, false-alert reduction, anomaly performance, uncertainty | `EXPERIMENTAL_EVIDENCE.md` and JSON evidence | False-alert reduction against a baseline is not measured as such; no detection-rate table | One script and report covering all four | Partial |

### 4.3 Success criteria, constraints and optional ideas

| Item | Position today | Status |
|---|---|---|
| Tracking accuracy | Simulated truth only; one pair | Partial |
| Prediction quality | TCA checked against brute force; no comparison with real conjunction messages | Partial |
| Early anomaly detection | Flags the 5 m/s demo case before observation slots start | Partial |
| False-alert reduction versus baseline | Not measured directly | Missing |
| Platform readiness | Runs on one laptop | Partial |
| Generate realistic LiDAR, radar, optical observations | LiDAR only | Partial |
| Indigenous and on-premises | Own code on open-source libraries, runs locally; internet needed only to refresh data | Done (state libraries honestly) |
| Secure and scalable | Local binding only | Missing |
| Autonomous yet explainable | Explainable yes; autonomy limited | Partial |
| Physics-informed models reporting uncertainty | Physics yes; uncertainty simulated | Partial |
| Optional: catalogue federation and space-environment feeds | Optional Space-Track and N2YO; no environment feeds | Partial (small) |
| Optional: constellation-scale monitoring | 2120-object screening in 4.76 s | Partial |
| Optional: deeper explainability | Rationale text and bars | Partial |

---

### 4.4 Work beyond what the brief asks

This is our reading of the brief, not an official category.

| Extra | Why it helps the team |
|---|---|
| Paired comparison of four sensor-tasking policies, including ties and losses | Shows honestly when the method helps and when it does not |
| Two-way light-time in the range model; Joseph-form EKF with positive semidefinite checks | Measurement realism and numerical stability |
| Calibrated anomaly threshold with confidence intervals; causal separation between detector and scheduler | Results that can be defended |
| Separate retrieval, element-epoch, propagation and screening times; source status chips | Prevents mistaking predictions for observations |
| Learn page and nine-step Guided Demo | Onboarding for newcomers |
| Static-file fallback when the API is unavailable | Viewing without the live server routes |

---

## 5. Plan for the final 2 to 3 pages: missing requirements and roadmap

Event: 28 to 29 December 2026 (19 days from now). Teams of 3 to 4. Effort figures are estimates in person-days and **none of this work has started**.

**Page 1: what is missing**, from section 4, ordered by evaluator weight: evaluation report, radar and optical, ML, collision probability, association, security, space-based sensor.

**Page 2: schedule**

| Dates | Work | Est. | Acceptance check |
|---|---|---|---|
| 10 to 12 Dec | Evaluation harness: tracking error, detection rate against impulse size, false and missed alerts with and without retasking | 3 | Stored JSON and table reproducible from one command |
| 12 to 15 Dec | Simulated optical angles (an unused angle mode already exists in `lidar.py`) and radar range and range-rate | 4 to 5 | Jacobian tests; EKF error comparison by sensor mix |
| 15 to 17 Dec | Retasking and uncertainty for any screened pair; remove hard-coded IDs in UI labels | 3 to 4 | Second pair runs end to end |
| 17 to 19 Dec | Labelled Pc from simulated covariance | 2 | Matches a Monte Carlo reference |
| 19 to 22 Dec | One small ML component compared with the NIS detector on held-out simulated trials | 3 | Reported even if it does not win |
| 20 to 22 Dec | Gated observation association (SciPy assignment) | 2 | Mis-association rate on simulated clutter |
| 22 to 23 Dec | Token login and action log | 1 to 2 | Unauthenticated POST refused |
| 24 to 27 Dec | Freeze, regenerate evidence, update handbook, rehearse offline | 4 | All tests pass with network off |

**Page 3: not attempted before the event** (say so plainly): space-based LiDAR beyond a design sketch, real sensor hardware, operational Pc, large-scale deployment. Add risks and the order in which items are dropped if time runs short: association, ML, login.

---

## 6. Information still to verify

### 6.1 Needs your answer (placeholders until then)
1. `[CONFIRM]` Team name, members, roles and institution.
2. `[CONFIRM]` Reasons for choosing the Almaty station, the demo pair, Python's built-in server and plain JavaScript. The study guides do not record them.
3. `[CONFIRM]` English only, or Hinglish explanations? Your study guide says you often prefer Hinglish. Default: English.
4. `[CONFIRM]` Full text of the cut-off competition headings and any judging weights.
5. Whether to commit the current work first, so the handbook can cite one commit. Nothing has been committed.

### 6.2 What the study guides and video add

- **Study guides** (7 and 8 December): project identity (CodeRed 2026, Track 6, PS-1), the core idea "We don't spend sensor time on certainty. We spend it on decisions.", the honesty rules, and a learning sequence. Some of their numbers predate later changes (for example 46 conjunction events; now 329), so current code and evidence win.
- **Reported detection sensitivity** (Day 1 guide, 100 simulated trials per cell, 30-minute window): at 5 m/s, radial 4%, in-track 99%, cross-track 100%; at 2 m/s, 0 to 16%. Valuable for chapter 9, but it is **reported, not stored evidence**. Regenerate it with `run_calibrated_sensitivity_sweep` before quoting it.
- **Also reported, to re-verify before quoting:** browser and server SGP4 agree within 2.33 to 6.39 m; one-period orbit closure gaps of about 18 to 37 km.
- **`SANJAYA demo.mp4`** (78 s) is a labelled **concept animation** with illustrative values. It shows radar and optical tracking, a collision probability and a dismissed false alert, **none of which are implemented**. Do not use it as a screenshot or as evidence. If it is shown to anyone, say it is a concept.
- None of these files was modified.

### 6.3 Needs checking before writing
- Offline run with the network disconnected (code references no external assets, but this was not exercised).
- Advanced parameters and screens S04 to S06, S09 and S21 to S24 visually.
- Detection rate against impulse size, as stored evidence.
- External citations: Fengyun-1C and Iridium/Cosmos events, OMM and SGP4 standards, EKF and chi-square references.
- `CREDITS.md` cites a satellite.js LICENSE file that is not in `frontend/vendor/satellite.js/`.
- `README.md` uses `file:///d:/` links that work only on this machine, and its quick start names the menu "Retasking" instead of "Intelligent Retasking".
- `docs/audit/SANJAYA_Project_Understanding_Report.md` describes the state before the stabilisation fixes. Do not quote its findings as current.
- `globe.js`, `style.css`, part of `retasking.js` and the test bodies were surveyed rather than read line by line. Read them when drafting chapters 6, 13 and 14.
