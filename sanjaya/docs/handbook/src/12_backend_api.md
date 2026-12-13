# 12. The backend, the API and how the pieces connect

This chapter explains how the browser and the Python program talk to each other, what is stored on disk, and how to start everything.

## 12.1 What it means

::: term Backend and frontend
The **backend** is the Python program that does the calculations and holds the data. The **frontend** is the web page that runs in your browser and shows things. They are separate programs that exchange messages.
:::

::: term API (Application Programming Interface)
The list of messages that the backend understands. SANJAYA's API uses **HTTP**, the language of the web. A request has a *method* (GET to read, POST to change something), an *address* (such as `/api/state`) and sometimes a body. The reply is **JSON** text.
:::

## 12.2 How we implemented it

`backend/main.py` contains the whole server. It uses only Python's built-in `http.server` library. No web framework, such as Flask, and no database are used. [CONFIRM: why the team chose the standard-library server and plain files instead of a framework and database]

Two classes matter.

- **`SanjayaService`** holds the state: the catalogue, the SGP4 objects, the stored events and the experiment session. A lock (`RLock`) makes sure that two requests never change it at the same time.
- A **request handler** reads the address and calls the right method of the service.

Rules of the handler:

- The address `/` is redirected to `/frontend/`.
- Static files are served **only** from the `frontend/` and `data/` folders. Anything else is refused with HTTP 403.
- A POST body is limited to 1 MiB.
- All JSON answers are marked `no-store`, so the browser never shows an old answer.
- A bad request gets HTTP 400 and `{"error": "..."}`.
- The server listens on `127.0.0.1:8765` (override with `SANJAYA_HOST` and `SANJAYA_PORT`). `127.0.0.1` means *this computer only*.

::: warn Prototype security
There is no login and no HTTPS. That is acceptable for a program that runs on your own laptop and listens only on 127.0.0.1. It would **not** be acceptable on a public server.
:::

All third-party browser libraries (Three.js, satellite.js, fonts) are stored in `frontend/vendor/`, so the page works without the internet.

## 12.3 The endpoints

**Catalogue and positions**

| Method and address | Purpose |
|---|---|
| `GET /api/state` | Everything the page needs at start: time, freshness, catalogue, positions, events |
| `GET /api/positions` | Current positions and freshness (the 30-second sync) |
| `GET /api/status` | Time and freshness only |
| `POST /api/refresh` | Download a fresh catalogue and screen again (Chapter 5) |
| `GET /api/compare/n2yo?norad_id=` | Optional position cross-check; reports `available: false` without a key |

**The experiment** (every answer carries `"simulation_label": "SIMULATED"`, `"collision_probability_valid": false` and `"autonomous_collision_avoidance": false`)

| Method and address | Purpose |
|---|---|
| `GET /api/retasking/state` | Whole session: scenario, detector, progress, recommendation, before/after, log |
| `GET /api/retasking/policies` | The four policies and the active one |
| `POST /api/retasking/policy` | Switch policy without losing the filter history |
| `POST /api/retasking/reset` | Build or replay a scenario from the Step 1 values |
| `GET` or `POST /api/retasking/recommend` | Score the eligible objects without observing |
| `POST /api/retasking/observe` | Take one simulated reading and update the filter |
| `GET /api/retasking/conjunction` | Baseline reconciliation and before/after screening |
| `GET` or `POST /api/retasking/compare` | Four-policy comparison; `n_trials` from 1 to 100 |

`reset` accepts only these fields and rejects any other: `seed`, `trial_idx`, `manoeuvre_object`, `ric_direction`, `delta_v_m_s`, `injection_offset_seconds`, `policy`, `max_observations`, `slew_switch_cost_slots`, `enable_anomaly_covariance`, `force_false_anomaly_on`, `sample_initial_error`, `n_quad_nodes`. The result of `observe` is never invented: when the policy is CATALOGUE_ONLY, the budget is zero or the object is below the mask, it returns `executed: false`.

## 12.4 What is stored on disk

| File | Content | Written by |
|---|---|---|
| `data/omm_catalogue.json` | 2120 orbital-element records | `fetch_omm.py` after a refresh |
| `data/omm_metadata.json` | Download report | `fetch_omm.py` |
| `data/orbital_positions.json` | Positions calculated by the standalone propagator script | `propagator.py` |
| `data/conjunction_events.json` | Screening result | `conjunction.py` after a refresh |

The experiment session lives only in memory. It is created on the first request and is rebuilt after a catalogue refresh.

## 12.5 One complete path through the system

Pressing **Execute Next Observation** does this:

1. `retasking.js` sends `POST /api/retasking/observe`.
2. The handler passes it to `RetaskingWorkflowService.execute_next_observation`.
3. The service asks the policy code for the recommended target (`score_retasking_candidates`).
4. It generates the simulated range reading from the isolated truth (`lidar.py`).
5. It runs the Joseph update on the filter state (`ekf.py` logic, written inline).
6. It re-screens the encounter (`_compute_tca_screening`) and returns the observation, the update details and the before/after results.
7. `retasking.js` redraws the panels from the reply.

## 12.6 Starting, checking and repeating

| Command | Purpose |
|---|---|
| `.venv\Scripts\python.exe scripts/check_demo_env.py` | Checks that the libraries and data files are present |
| `.\scripts\launch_demo.ps1` | Runs that check, then starts the server |
| `.venv\Scripts\python.exe -m backend.main` | Starts the server directly; open `http://127.0.0.1:8765/frontend/` |
| `.venv\Scripts\python.exe scripts/run_demo_walkthrough.py` | Prints and records the ten-step demonstration from real backend state |
| `.venv\Scripts\python.exe scripts/generate_evidence.py` | Re-runs the benchmark checks and writes `docs/evidence/*.json` |
| `.venv\Scripts\python.exe scripts/policy_robustness.py CASE` | Larger paired-trial check of the policies |

The server runs in the foreground of a terminal window; press Ctrl+C to stop it.

## 12.7 Files and technologies

| File | What to read |
|---|---|
| `backend/main.py` | `SanjayaService`, the handler class, `main` |
| `backend/retasking/service.py` | `RetaskingWorkflowService` |
| `docs/API_REFERENCE.md` | The project's own reference, with fields of every answer |
| `docs/ARCHITECTURE.md`, `docs/DEMO_GUIDE.md` | The project's architecture and demonstration notes |
| `scripts/` | The five scripts above |

Technologies: Python 3.12 standard library (`http.server`, `threading`, `json`), `requests`, NumPy, SciPy, `sgp4`, and in the browser plain JavaScript modules, Three.js r170, satellite.js 6.0.2. Tests: pytest 9.2 and Node's built-in test runner (Node 24).

## 12.8 How it connects

The browser asks, the service answers, and the stored JSON files give a repeatable starting point. Chapter 13 walks through the interface.

::: check Check yourself
1. Why are static files served only from `frontend/` and `data/`?
2. Which request changes the experiment, and which only read it?
3. Why is it acceptable that the server has no login?
4. What does `observe` return when the budget is used up?
:::
