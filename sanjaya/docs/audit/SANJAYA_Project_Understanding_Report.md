# SANJAYA: Project Understanding Report

Prepared 9 December 2026, from the code in `D:\SANJAYA`. Where the documentation and the code disagree, this report follows the code.

**How it was checked**
- Read the whole backend, the retasking UI code and app shell, the data files and the evidence files. Read the dashboard, globe and Learn code in part.
- Ran the tests on a copy: 72 of 72 Python tests pass. The 7 frontend tests pass (the docs say 4; a newer test file adds 3).
- Re-ran `generate_evidence.py` on the copy: **every stored number reproduces exactly**.
- Ran extra experiments of my own (more trials, a different seed, ablations). These are marked "my run".
- Drove the retasking screen in a browser.
- No project file was modified by this review. Several frontend files carry timestamps from early today (00:18 to 00:28), so something else edited them.

---

## 0. Read this first: eight things an evaluator could catch

| # | Issue | Why it matters |
|---|---|---|
| 1 | **Conjunction Watch screens only the 18 space-station objects, not 2,120.** All 46 "events" are HIGH alerts between docked or co-flying objects (relative speed below 0.1 km/s). The first is ISS against its own docked module POISK. | The Overview shows "46 High (<1 km)". None is a real conjunction. |
| 2 | **The demo pair (30802 / 33741) is not in that list.** It is hard-coded in `backend/retasking/scenario.py`. "Investigate in Retasking" opens it whichever event you clicked. | The UI implies screening feeds retasking. It does not. |
| 3 | **Both demo objects are FENGYUN 1C debris.** Debris has no engine, yet the demo injects a 5 m/s "manoeuvre". | Call it an "unexplained velocity change, used as a test stimulus", or expect a hard question. |
| 4 | **The probability bars in Step 7A are empty.** `retasking.js:634` reads `probs[cat.key]` (`"<1km"`), but the backend sends `PROTOTYPE_HIGH_ALERT` and so on. I saw all eight segments at 0% width. It should use `cat.band`. | A visible hole in the main result screen. No test covers it. |
| 5 | **The results do not show that Decision-Impact beats Round Robin.** | This is the headline claim. See section 8. |
| 6 | **The anomaly detector gets free data.** It receives a simulated 3D position of both objects (150 m noise) every 60 s, with no station visibility and no budget cost. The EKF never uses these 52 fixes. | "Why spend LiDAR time if you already have this tracking, and why throw it away?" |
| 7 | **The last observation is 30 seconds before closest approach.** Slots run from 4.5 min to 0.5 min before TCA. | Too late for any real avoidance decision. |
| 8 | **The in-app Learn page states things that are not true:** FastAPI, a class `RetaskingSimulationService`, an RK45 integrator, "parabolic" TCA refinement, and that the demo pair is in `conjunction_events.json`. | The code uses Python's `http.server`, `RetaskingWorkflowService`, DOP853 and SciPy's bounded minimiser. |

**Good news on issue 1:** the repository already contains a fast full-catalogue screener (`fast_screen_catalogue`) that the app never calls. I ran it: 2,120 objects in about 2 seconds, 329 genuine fast crossings under 10 km in 4 hours, with your demo pair ranked 34th (3.396 km at 14.65 km/s). The fix is mostly wiring.

---

## 1. The project in plain words

**The problem.** Thousands of objects orbit Earth. Public orbit data says roughly where each one is, but not how uncertain that is. A ground sensor can look at only one thing at a time.

**The idea.** When two objects may pass close, point the sensor at the one whose measurement will best settle **how close** they will pass.

**The project has two halves that are only loosely connected:**

1. **Awareness half (real public data):** catalogue, 3D globe, close-approach list.
2. **Decision half (simulation):** one fixed pair, invented "truth", invented measurements, four scheduling policies.

A good one-sentence description:

> "SANJAYA is a simulation testbed for deciding which of two objects a ranging sensor should observe before a close approach, shown on top of a public-data orbit viewer."

Do not call it an operational collision-avoidance system. The code itself says it is not.

---

## 2. Concepts you must be able to explain

| Term | Plain meaning |
|---|---|
| **OMM / TLE** | A public "orbit recipe" for one object, valid around a timestamp called the **epoch**. Contains no uncertainty. |
| **SGP4** | The standard formula that turns that recipe into position and velocity at any time. Typical error is around a kilometre and grows with age. |
| **TEME** | The non-rotating, Earth-centred coordinate system SGP4 outputs. To place it over a ground station you must rotate it by Earth's spin angle (**GMST**). |
| **State** | Six numbers: position (x, y, z) and velocity (vx, vy, vz). |
| **TCA / miss distance** | The time of closest approach, and the separation at that moment. |
| **Covariance (P)** | A 6×6 table describing how unsure we are about the state, and how the errors are linked. |
| **RIC** | Directions that travel with the satellite: **R**adial (away from Earth), **I**n-track (forward), **C**ross-track (sideways). Orbit errors are usually largest in-track. |
| **J2** | The extra gravity effect of Earth's equatorial bulge. |
| **Cowell + J2** | Step-by-step numerical integration of the motion under ordinary gravity plus J2. No drag, no Sun or Moon. |
| **STM (Φ)** | "If the start is wrong by this much, the end is wrong by that much." Used to carry covariance forward: `P_later = Φ P Φᵀ`. |
| **Innovation** | Measured value minus predicted value. |
| **NIS** | The innovation scored against how big we expected it to be. Large means surprising. |
| **EKF** | Extended Kalman Filter: predict, measure, then blend the two according to which is more trustworthy. |
| **Joseph form** | A numerically safer way to write the covariance update so P stays valid. |
| **PSD** | A covariance that makes physical sense (no negative variance). |
| **LiDAR / laser ranging** | Fire a pulse, time the echo, get distance. One number, no direction. |
| **Entropy** | A score for indecision. 0 means certain of the category; higher means more split. |

**One idea worth practising:** a single range measurement gives only one number, yet it improves all six state values. That works because the covariance records how errors are linked, and because the station's viewing angle changes between measurements.

---

## 3. Architecture

```
CelesTrak OMM  ──► backend/ingestion/fetch_omm.py ──► data/omm_catalogue.json (2,120 objects)
(Space-Track, N2YO: optional, need credentials)             │
                                                            ├─► SGP4 positions ──► globe, catalogue
                                                            ├─► screening/conjunction.py
                                                            │      (18 station objects) ──► Conjunction Watch
                                                            └─► retasking/  (pair 30802 / 33741)
                                                                  scenario → uncertainty → anomaly
                                                                  → frames/lidar → ekf → policy → service
                                                                              │
backend/main.py  (Python http.server, port 8765) ◄───────────────────────────┘
        │  JSON API
frontend/  plain JavaScript modules + Three.js globe + satellite.js
```

| File | Job |
|---|---|
| `ingestion/fetch_omm.py` | Download, validate, merge, cache. Waits 2 hours between downloads; stops retrying a group that returned HTTP 403. |
| `orbital/propagator.py` | SGP4 for each record. |
| `screening/conjunction.py` | 24-hour close-approach search used by the app. |
| `retasking/scenario.py` | Demo pair, fast screener, Cowell+J2 integrator, control checks. |
| `retasking/uncertainty.py` | Invented covariance, RIC conversion, covariance propagation. |
| `retasking/anomaly.py` | Simulated velocity impulse and NIS detector. |
| `retasking/frames.py` | Almaty station geometry and visibility. |
| `retasking/lidar.py` | Two-way light-time range model and its derivative. |
| `retasking/ekf.py` | Kalman filter. |
| `retasking/policy.py` | Four policies, risk-band probabilities, Monte Carlo. |
| `retasking/service.py` | Keeps the interactive session state. |
| `main.py` | HTTP server, data freshness, API. |

**Data caveat:** the `active` group (the operational satellites) returned HTTP 403. The 2,120 objects are 1,992 FENGYUN debris, 108 Iridium debris, 18 stations and 2 Cosmos debris. This is mostly a debris catalogue.

---

## 4. Data flow, from ingestion to reassessment

All retasking times count from an "anchor" 30 minutes before TCA. TCA is 2026-12-07 18:53:24 UTC, which is now in the past, so this is a replay.

| Step | What happens | Real or simulated |
|---|---|---|
| 1. Ingest | OMM records are checked and cached. | **Real data** |
| 2. Propagate | SGP4 gives positions in TEME. | **Real maths on real data** (a prediction, not tracking) |
| 3. Screen | Every 300 s over 24 h; skip pairs that cannot meet; refine the minimum. | Real, but on 18 objects only |
| 4. Choose pair | 30802 / 33741, hard-coded. SGP4 miss **3.396 km** (MEDIUM). | Fixed choice |
| 5. Anchor | Take the SGP4 state at TCA − 30 min and continue with Cowell+J2. Nominal miss **3.413 km**. | Model |
| 6. Invent uncertainty | Starting sigmas (R, I, C) = 0.4, 1.8, 0.5 km, scaled up with element age. | **Simulated** |
| 7. Invent truth | Draw a random error from that covariance and add it to the state. Optionally add a velocity impulse at +5 min. | **Simulated** |
| 8. Detect (0 to 25 min) | Compare simulated position fixes with the prediction. Three NIS values in a row above 12.144 raise a flag. | **Simulated** |
| 9. React to a flag | Add extra uncertainty **once** (assumed burn sigmas 3, 5, 3 m/s). The state itself is not changed. | Model |
| 10. Visibility (25.5 to 29.5 min) | 9 slots, 30 s apart. Object A is visible in all 9; object B only from slot 2. Mask is 15°. | Real geometry, simplified Earth rotation |
| 11. Choose target | One of the four policies. | Algorithm |
| 12. Measure | Range to the true position plus 10 m noise. | **Simulated** |
| 13. Update | Joseph-form EKF on the chosen object. | Real algorithm |
| 14. Reassess | Carry both states to TCA; recompute miss distance, category and category probabilities. | Real algorithm on simulated inputs |

**Categories:** below 1 km HIGH, 1 to 5 km MEDIUM, 5 to 25 km LOW, otherwise MONITOR. These are distance bands, **not probability of collision (Pc)**.

**The demo story (seed 72000, trial 1):** object B is flagged at +19 min (NIS 21.62), 14 minutes after the impulse. After 6 observations the estimate moves from 3.41 km (MEDIUM) to **23.26 km (LOW)**; the truth is 23.30 km.

---

## 5. Implemented versus simulated

**Genuinely implemented**
- OMM download, validation and caching; SGP4 in Python and in the browser.
- Close-approach search and TCA refinement.
- Numerical J2 integrator, covariance propagation, frame conversions.
- NIS detector with a threshold calibrated by Monte Carlo.
- Two-way light-time range model with an analytical derivative.
- Joseph-form EKF, 3D risk-band probabilities, four policies, paired Monte Carlo.

**Simulated or assumed**
- All covariance (public OMM has none).
- The "true" orbit, the velocity impulse, every measurement.
- The LiDAR station. No hardware, no real laser data.
- 10 m ranging on debris. Real laser ranging works best on objects carrying reflectors; this accuracy on a fragment is an assumption.

**Not implemented**
- Probability of collision, avoidance manoeuvre planning, manoeuvre estimation.
- Drag, solar pressure, Sun and Moon gravity.
- Multiple sensors, multiple conjunctions, weather, daylight, slew physics (only an optional "skip slots" cost).

---

## 6. Methods, assumptions and limitations

### 6.1 Screening
- **Method:** a cheap altitude check, then a "could they close the gap at this speed?" check, then numerical minimisation.
- **Strength:** the speed check is conservative, so fast crossings are not skipped between samples.
- **Limits:** one event per pair; no filtering of docked objects; plain Python over every pair, so it is slow for large sets.

### 6.2 Anomaly detection
- **Method:** NIS on 3D position, 3 consecutive exceedances.
- **Why 12.144 and not the textbook value:** errors at neighbouring times are related (correlation about 0.57), so the false-alarm rate for a whole window must be measured by simulation.
- **Verified (my run, 1,000 quiet trials each):** false alarms 1.2% on object A and 1.5% on object B. The threshold was calibrated on A and holds on B.
- **Detection power (my run):**

| Impulse on B (in-track) | Flagged |
|---|---|
| 1 m/s | 3 of 100 |
| 2 m/s | 8 of 100 |
| 5 m/s | about 85 of 100 |

- **So:** it reliably sees only large changes. Say "detects about 85% of 5 m/s in-track impulses in this simulation", not "detects manoeuvres".
- It cannot tell a burn from a large starting error.
- The impulse examples in the evidence file use zero starting error and the textbook threshold, so they look cleaner than the real pipeline.

### 6.3 LiDAR and EKF
- **Method:** light travels up, bounces, comes down while the station moves; the filter uses range only.
- **Evidence:** with 28 observations of one object, predicted position uncertainty at TCA falls from 7.83 to 0.68 km (91%). The **actual** error in that run fell from 0.95 to 0.46 km (51%). Keep the two apart. The retasking demo uses only 6 observations.
- Average NIS is 0.94 against an ideal of 1, so the filter is self-consistent.
- **Assumptions that flatter the result:** truth and filter use the same physics, the same starting covariance and the same noise model. This is sometimes called an "inverse crime". Real performance would be worse.
- Earth rotation ignores UT1−UTC (up to about 400 m at the equator), polar motion and atmospheric delay.
- Process noise is zero in retasking; turning it on changes almost nothing.

### 6.4 Risk-band probabilities
- **Method:** the relative position is treated as a 3D bell curve; the chance of falling inside each distance sphere is computed by a mix of exact integration on one axis and 1,024 evenly spread points on the other two.
- **Evidence:** on the test case, maximum error is 0.002 against 0.386 for the older 1D shortcut. This reproduces, for one chosen covariance.

### 6.5 Truth isolation
- The policies do not read the true impulse, its time or the starting error. I found no leak of those.
- One small exception: a target counts as eligible only if the **true** position is above the mask, as well as the estimated one.

---

## 7. The four policies

| Policy | Rule | Analogy | Weakness |
|---|---|---|---|
| **CATALOGUE_ONLY** | Never observe. | Trust the old timetable. | Always answers with the starting estimate. A floor, not a competitor. |
| **ROUND_ROBIN** | Alternate between visible objects. | Take turns. | Ignores which object is poorly known. |
| **UNCERTAINTY_ONLY** | Observe the object with the larger position uncertainty **now**. | Help whoever is most confused. | Uncertainty may not affect the miss distance. |
| **DECISION_IMPACT** | Observe the object whose measurement is expected to most reduce **category** indecision at TCA. | Ask the question most likely to change the decision. | Looks one step ahead only. |

All three active policies share the same truth and noise in each trial, so comparisons are fair ("paired").

**How Decision-Impact works**
1. Carry both estimates to TCA and compute the four category probabilities.
2. For each visible object, imagine 15 possible measurement results, weighted by likelihood.
3. For each, work out the updated probabilities and their entropy.
4. Score = entropy now − average entropy after. Pick the higher score.
5. A very small variance-reduction term breaks ties.

Formally this is the **expected information gain** (mutual information) between the next measurement and the risk category.

---

## 8. What the experiments actually show

### 8.1 Stored results (20 paired trials each; reproduced exactly)

| Regime | Policy | Correct category | Mean miss error (km) |
|---|---|---|---|
| A: no impulse, 6 obs | Catalogue | 5/20 | 6.477 |
| | Round Robin | 20/20 | 0.368 |
| | Uncertainty | 20/20 | 0.365 |
| | Decision-Impact | 20/20 | 0.348 |
| B: 5 m/s on B, 6 obs | Catalogue | 0/20 | 11.584 |
| | Round Robin | 20/20 | 0.327 |
| | Uncertainty | 20/20 | 0.374 |
| | Decision-Impact | 20/20 | 0.267 |
| C: 5 m/s, 2 obs | Catalogue | 0/20 | 13.41 |
| | All three active | 12/20 | 9.213 |

**Regime C tests nothing about the policies.** Only object A is visible in slots 0 and 1, so the 2-observation budget is spent before there is any choice. All three are identical by construction.

**Why catalogue-only fails even without an impulse:** the simulated truth includes a random starting error of several kilometres, so the true miss usually leaves the 1 to 5 km band. Catalogue-only always says MEDIUM. Over 200 trials it is right only 19 times (9.5%).

### 8.2 Larger runs (my run)

| Scenario | Round Robin | Uncertainty | Decision-Impact |
|---|---|---|---|
| 5 m/s, 200 trials, seed 72000 | 200/200, 0.358 | 200/200, 0.403 | 200/200, 0.366 |
| 5 m/s, 200 trials, seed 91000 | 200/200, 0.382 | 200/200, 0.415 | 200/200, 0.375 |
| No impulse, 200 trials | 193/200, 0.321 | 193/200, 0.327 | 191/200, 0.322 |
| 5 m/s, **4 obs**, 100 trials | 90/100, 4.139 | 100/100, 0.523 | 100/100, 0.534 |

- **Decision-Impact vs Round Robin at 6 observations:** no measurable difference (95% intervals of the difference include zero in all three).
- **Decision-Impact vs Uncertainty-Only:** about 40 m better with the impulse (statistically detectable, practically tiny); no difference without.
- **At 4 observations, smart scheduling clearly beats Round Robin.** This is a stronger result than anything now in the evidence file. Decision-Impact still ties with Uncertainty-Only, so the credit goes to "observe the uncertain, flagged object". I chose this budget after seeing the visibility pattern, so present it as exploratory.
- **The anomaly module does help:** with its extra uncertainty switched off (100 trials, 5 m/s), mean error rises from about 0.36–0.40 to 0.53–0.59 km. The category result does not change.
- **In the demo trial itself**, Decision-Impact is not the best on any column: miss error 0.040 km (Uncertainty 0.008), final sigma 1.401 km (Round Robin 1.388), entropy 0.385 (Round Robin 0.361).

### 8.3 What you may claim

| Safe | Not supported |
|---|---|
| In simulation, adding a few targeted range measurements fixes the category that the catalogue alone gets wrong. | Decision-Impact is more accurate than the other active policies. |
| Under a tight budget, uncertainty-aware scheduling beats taking turns. | The system works on real sensor data. |
| The anomaly flag improves estimation after a large unexplained velocity change. | It reliably detects manoeuvres in general. |
| The numbers are reproducible from fixed seeds. | Anything about collision probability. |

**Why Decision-Impact does not stand out:** there are only two objects, observations are plentiful relative to the choices, and the final categories are far from a boundary (about 23 km, well inside 5 to 25). To test it fairly you would need cases with the true miss near 1 or 5 km, more candidate objects, and fewer observations than visible chances.

---

## 9. The user interface

| Section | Purpose | What to know |
|---|---|---|
| **Top bar** | Navigation, data status, Guided Demo, Refresh, UTC clock. | **Do not press Refresh during a demo.** If new data downloads, it rebuilds the demo from new elements and the numbers can change or the pair can disappear. |
| **3D globe** | Earth rotated by sidereal time, satellites moved with satellite.js every 2 s, orbit path for the selection. | Draws a sample of about 80 objects, not 2,120. |
| **Overview** | Object count, alert count, element age. | "46 High" is the docked-object artefact (issue 1). |
| **Object Catalogue** | Search, filter, orbit elements, position and velocity. | The list shows at most 300 rows. |
| **Conjunction Watch** | Pair, TCA, miss distance, speed, category. | Stored output from 7 December; stations only. |
| **Retasking 1: Scenario** | Preset, impulse, seed, budget. Left panel also shows SGP4, Cowell and EKF miss distances. | The presets are the controlled experiment. |
| **Step 2: Anomaly** | Flag, NIS, trigger time per object. | Uses the separate free position fixes. |
| **Step 3: Policy** | The four buttons, Execute, Compare. | Compare offers 1 trial or 8 trials, both too few to rank policies. |
| **Step 4: Visibility and recommendation** | Elevation, azimuth, range; score bars and a reason. | "Only target above the mask" at slots 0 and 1. |
| **Step 5: LiDAR and EKF** | Latest range, innovation, log table. | All simulated. |
| **Step 6: Uncertainty** | Before and after sigmas at TCA, PSD badge. | The clearest visual evidence the filter works. |
| **Step 7A: Reassessment** | Estimate and category before and after. | The probability bars are empty (issue 4). |
| **Step 7B: Benchmark** | All four policies side by side. | A single trial is an anecdote. |
| **Learn SANJAYA** | 11 explanatory modules. | Contains the errors in issue 8. |
| **Guided Demo** | 9 manual steps; never runs anything for you. | Step 1 says 2,120 objects are displayed. |

---

## 10. Questions to rehearse

**"Is this operational?"** No. Public elements carry no covariance, and the sensor, measurements and truth are simulated. It is a testbed for a scheduling idea.

**"Where does your covariance come from?"** It is an assumed model, largest in-track and growing with element age. Results depend on it, which is why no Pc is reported.

**"Why not compute collision probability?"** It needs real covariance and object sizes. We have neither, so we report distance bands.

**"Does your method beat round robin?"** Not at 6 observations: they are statistically tied. In an exploratory run with 4 observations, uncertainty-aware methods did clearly better. A fair test of decision impact needs cases near a category boundary.

**"How can debris manoeuvre?"** It cannot. The impulse stands in for any unexplained change; a real scenario would use an active satellite.

**"Aren't your filter and truth the same model?"** Yes. It verifies the implementation, not real-world accuracy. The next step is truth with drag and higher-order gravity.

**"Why SGP4 and also Cowell+J2?"** SGP4 reads the public elements. Cowell+J2 lets us start from a state and covariance and update them with measurements. They differ by only 17 m in miss distance for this pair.

**"Why a window threshold?"** Because consecutive NIS values are correlated, so single-sample chi-square thresholds do not give the window false-alarm rate.

**"Would observations 30 seconds before TCA help anyone?"** Not for avoidance. It demonstrates the method on a short window; operations need hours to days of lead time.

**"Did you write this yourself?"** Answer honestly: say you built it with an AI coding assistant, then show you can explain sections 4, 7 and 8 without notes.

---

## 11. Suggested next steps (nothing has been changed)

**Quick, before any demo**
1. Fix the empty probability bars (`cat.key` to `cat.band` in `retasking.js:634`).
2. Correct the Learn page, Demo Guide and presentation claims.
3. Rename "manoeuvre" to "unexplained velocity change" where the object is debris.
4. Put the project under git and make a backup.

**Worth doing if time allows**

5. Feed Conjunction Watch from the full-catalogue screener, so the demo pair appears in it.
6. Replace Regime C with a budget that leaves a real choice, and report trials with confidence intervals.
7. Add scenarios with the true miss near 1 km and 5 km.
8. State clearly where the pre-pass position fixes would come from, or feed them to the filter too.

---

## 12. Not verified

- A live download from CelesTrak, Space-Track or N2YO.
- Parts of `fetch_omm.py`, `globe.js`, `dashboard.js` and `orbit_math.js`, the Learn modules after module 7, and most test bodies were skimmed or not read. Passing tests show the code matches its own expectations, not that the science is right.
- Visual appearance and layout of the screens (checked through page content, not screenshots).
- SGP4 or light-time accuracy against an independent external reference.
