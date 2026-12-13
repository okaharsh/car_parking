# Appendices

## A. Glossary

| Term | Meaning |
|---|---|
| Anomaly | An object that does not behave as the model predicts |
| API | The list of messages the backend understands (HTTP and JSON) |
| Catalogue | The list of objects and their orbital elements (2120 records) |
| Conjunction | Two objects predicted to pass close to each other |
| Covariance (P) | A table describing the uncertainty of several quantities and how their errors go together |
| Cowell + J2 | Step-by-step integration of gravity with Earth's flattening |
| Delta-v (Δv) | Change of velocity, in m/s |
| ECEF / Earth-fixed | Coordinates that rotate with the Earth |
| EIG | Expected information gain: expected fall of entropy from one observation |
| EKF | Extended Kalman Filter: estimator that improves a state with each measurement |
| Element age | Time between the element epoch and now |
| Entropy (nats) | Measure of how undecided a set of probabilities is |
| Epoch | The instant for which orbital elements are valid |
| GMST | Greenwich Mean Sidereal Time: the angle the Earth has turned relative to the stars |
| Innovation | Measurement minus prediction |
| J2 | The effect of the Earth's flattening on orbits |
| Joseph form | A numerically safe way to update a covariance |
| Kalman gain | How far a measurement moves the estimate |
| LEO | Low Earth orbit (up to about 2000 km altitude) |
| LiDAR | Laser ranging: distance from the delay of a reflected pulse |
| Manoeuvre | A deliberate change of velocity by a thruster |
| Mean motion | Revolutions per day |
| Monte Carlo | Repeating an experiment many times with random values |
| NIS | Normalised innovation squared: innovation size relative to its expected spread |
| NORAD ID | Number identifying one tracked object |
| OMM | Orbit Mean-Elements Message: standard record of orbital elements |
| Pc | Probability of collision. **Not computed by SANJAYA** |
| Perturbation | Any influence that moves an orbit away from the simple ellipse |
| Policy | A rule that chooses the next observation |
| PSD | Positive semidefinite: a valid covariance matrix has no negative variance |
| Retasking | Changing what a sensor looks at next |
| RIC | Radial, In-track, Cross-track: axes that travel with an object |
| SDA | Space Domain Awareness |
| SEZ | South-East-Zenith: axes centred on a ground station |
| SGP4 | The standard propagator for public orbital elements |
| Sigma (σ) | Typical size of an error |
| Slant range | Straight-line distance along the line of sight |
| STM | State transition matrix: turns an error now into an error later |
| TCA | Time of closest approach |
| TEME | The inertial frame in which SGP4 reports positions |
| Wilson interval | A range likely to contain the true rate, given k events in n trials |

## B. Source file index

| File | Lines | Role | Chapter |
|---|---|---|---|
| `backend/main.py` | 647 | HTTP server, routes, freshness, refresh | 5, 6, 12 |
| `backend/ingestion/fetch_omm.py` | 569 | CelesTrak download, validation, merge | 5 |
| `backend/ingestion/spacetrack.py` | 205 | Optional Space-Track source | 5 |
| `backend/ingestion/n2yo.py` | 134 | Optional position cross-check | 5 |
| `backend/orbital/propagator.py` | 250 | SGP4 wrapper | 6 |
| `backend/screening/conjunction.py` | 866 | Full-catalogue screening, TCA | 7 |
| `backend/retasking/scenario.py` | 412 | Demonstration pair, Cowell + J2 | 8, 9 |
| `backend/retasking/uncertainty.py` | 303 | Assumed covariance, STM | 8 |
| `backend/retasking/anomaly.py` | 1030 | Detector, calibration, sensitivity | 9 |
| `backend/retasking/frames.py` | 230 | Station and frame geometry | 3, 10 |
| `backend/retasking/lidar.py` | 377 | Simulated laser range | 10 |
| `backend/retasking/ekf.py` | 437 | Extended Kalman Filter | 10 |
| `backend/retasking/policy.py` | 1274 | Policies, entropy, comparison | 11 |
| `backend/retasking/service.py` | 835 | Stateful experiment session | 11, 12 |
| `frontend/index.html` | | Page structure | 2, 12 |
| `frontend/js/app.js` | 250 | Start-up, timers, refresh button | 6 |
| `frontend/js/dashboard.js` | 574 | Lists, details, events | 6, 7 |
| `frontend/js/globe.js` | 1369 | 3D globe | 6 |
| `frontend/js/orbit_math.js` | 417 | Orbit helpers, freshness classes | 3, 5, 6 |
| `frontend/js/retasking.js`, `retasking_helpers.js` | 706, 258 | Experiment panels | 11 |
| `frontend/js/guided_tour.js`, `learn_sanjaya.js` | 209, 297 | Guided demo, Learn mode | 13 |
| `data/*.json` | | Catalogue, metadata, positions, events | 5, 7, 12 |
| `scripts/` | | Preflight, launch, evidence, walkthrough | 12, 14 |
| `tests/` | | Python and Node tests | 14 |

## C. Command sheet

All commands run from the project folder in PowerShell.

| Purpose | Command |
|---|---|
| Check the setup | `.venv\Scripts\python.exe scripts/check_demo_env.py` |
| Start the server | `.\scripts\launch_demo.ps1` or `.venv\Scripts\python.exe -m backend.main` |
| Open the application | `http://127.0.0.1:8765/frontend/` |
| Run Python tests | `.venv\Scripts\python.exe -m pytest -q tests` |
| Run JavaScript tests | `node --test tests/*.mjs` |
| Regenerate evidence | `.venv\Scripts\python.exe scripts/generate_evidence.py` |
| Print the demonstration story | `.venv\Scripts\python.exe scripts/run_demo_walkthrough.py` |
| Restore the replay window | `.venv\Scripts\python.exe -m backend.screening.conjunction --start 2026-12-07T17:00:00Z` |
| Download a fresh catalogue | `.venv\Scripts\python.exe -m backend.ingestion.fetch_omm` |

## D. Answers to "Check yourself"

**Ch. 1–4.** See the answers in the chapters themselves; the key points are: SDA is a loop of observe, estimate, predict, decide, retask; the catalogue is public, the sensor data is simulated; TEME is the frame SGP4 uses and is converted to Earth-fixed coordinates for stations; the catalogue uses SGP4 because the public elements are fitted to it.

**Ch. 5.** (1) The `active` group answered 403 and is not asked again. (2) Cached data is kept. (3) The element epoch. (4) A refresh replaces the stored screening result.

**Ch. 6.** (1) The server needs all objects, the browser needs smooth motion. (2) An inertial scene keeps orbits as smooth ellipses. (3) About 80 are drawn; 2120 are screened. (4) An object in the selected conjunction.

**Ch. 7.** (1) At 15 km/s the minimum falls between samples. (2) The k-d tree avoids comparing every pair; 172 km is large enough to miss no encounter. (3) No covariance exists in public data. (4) Slow pairs are probably docked or co-moving.

**Ch. 8.** (1) OMM data has none. (2) In-track; timing errors accumulate along the path. (3) It maps an error now into an error later. (4) It is far below the assumed uncertainty.

**Ch. 9.** (1) A large NIS says the measurement disagrees with the prediction; it does not say why. (2) One high value can be chance. (3) Neighbouring values are correlated, so tables do not apply. (4) Position drifts slowly from a small velocity change.

**Ch. 10.** (1) It fixes distance along one direction only. (2) The lowest elevation for observation; the horizon is unreliable. (3) It sets how far the estimate moves toward a measurement. (4) It keeps the covariance symmetric and valid.

**Ch. 11.** (1) UNCERTAINTY_ONLY looks at the size of the uncertainty; DECISION_IMPACT at its effect on the category. (2) Doubt about the category; probabilities over four categories. (3) So differences come from the policy, not luck. (4) Observing beats the catalogue (supported); Decision Impact beats Round Robin (not supported).

**Ch. 12.** (1) To avoid exposing other files. (2) `reset`, `policy`, `observe` change it; the others read. (3) It listens on this computer only. (4) `executed: false`.

**Ch. 13.** (1) No; you press the buttons. (2) It is below the 15° mask. (3) It shows radar, optical, Pc and a dismissed alert; none exist. (4) Reset / Replay Scenario.

**Ch. 14.** (1) Repeating a noisy experiment exactly. (2) `test_fast_crossing_between_sampling_points_is_not_missed`. (3) `handbook_evidence.py`; it writes `docs/handbook/evidence/handbook_evidence.json`. (4) That the simulation matches reality; behaviour with real data.

**Ch. 15–16.** (1) Evaluation, radar and optical, ML and collision probability are the largest gaps. (2) The real part is the catalogue; the rest is simulated. (3) The covariance is assumed. (4) Association, ML, login are dropped first.

## E. Questions an evaluator may ask

| Question | Short answer |
|---|---|
| What is real in this system? | The public orbital elements and the SGP4 predictions made from them. Everything about the sensor is simulated |
| Do you compute collision probability? | No. Public data has no covariance. We show distance categories and say so |
| Do you use machine learning? | No. The system uses physics models, statistics and an information measure |
| Why SGP4, and why Cowell + J2? | SGP4 matches the public elements. Cowell + J2 starts from a state vector, so uncertainty can be propagated. They differ by 0.017 km in the miss distance |
| How good is your screening? | 2120 objects in 4.76 s; checked against a brute-force reference; limited by the age of the elements |
| Where does the uncertainty come from? | We assume it (three profiles). It is a model to demonstrate a method |
| How long does your detector take? | About 14 minutes to flag a 5 m/s in-track change; a 2 m/s change is seen in about one run in seven |
| Does Decision Impact beat the other policies? | Not shown at six observations. Every observing policy beats the catalogue alone |
| Can it work with real data? | The catalogue is real; real laser data would need new input code, a real station model and association |
| What would break first? | Stale elements, missing association, and the single shared session |
| How do I reproduce a number? | Chapter 14 table |
| Which requirement is weakest? | Machine learning and sensor fusion beyond LiDAR (Chapter 15) |

## F. Credits, licences and open items

- **Earth model:** "Earth" by Akshat (Sketchfab), licence CC BY 4.0, `frontend/assets/earth/earth.glb`.
- **Three.js r170** (MIT, licence file included), **satellite.js 6.0.2** (MIT), **Inter** and **IBM Plex Mono** fonts (SIL Open Font License 1.1), all stored in `frontend/vendor/`.
- **Python libraries:** `sgp4`, NumPy, SciPy, `requests`, pytest.
- **Public data:** orbital elements from CelesTrak.
- **Research repositories** (OrbitalWatch, DebriX, OrbitWatch) were studied for ideas only. They carry no licence, so no code was copied.

Open items found while writing this handbook:

1. `CREDITS.md` points to a satellite.js licence file that is not in `frontend/vendor/satellite.js/`.
2. `README.md` uses links that work only on one computer (`file:///d:/`) and calls the menu item "Retasking" (its name is "Intelligent Retasking").
3. The interface text for Low events mentions a 25 km radius, but the screener threshold is 10 km (Chapter 7).
4. The project has not been run with the network disconnected.
5. [CONFIRM: team name, members, roles, institution; reasons for the Almaty station, the demonstration pair, the standard-library server and plain JavaScript; full text of the cut-off competition headings and the judging weights]
