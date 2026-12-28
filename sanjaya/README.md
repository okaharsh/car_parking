# SANJAYA — Intelligent Sensor Retasking for Orbital Conjunction Triage

> **"We don't spend sensor time on certainty. We spend it on decisions."**

[![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)](requirements.txt)
[![Tests: Python](https://img.shields.io/badge/pytest-471%20passed%20%7C%201%20xfailed-2ea44f)](tests/)
[![Tests: Frontend](https://img.shields.io/badge/node%20--test-98%20passed-2ea44f)](tests/)
[![3D Engine](https://img.shields.io/badge/Three.js-r170%20(Vendored)-000000)](frontend/vendor/three/)
[![Propagator](https://img.shields.io/badge/SGP4%20%2B%20Cowell%2BJ2-DOP853-0b7285)](backend/orbital/propagator.py)
[![Offline Capable](https://img.shields.io/badge/Frontend-Offline%20Ready-1c7ed6)](frontend/)

**SANJAYA** is an aerospace Space Domain Awareness (SDA) research platform and interactive mission-control prototype combining public OMM orbital catalogue ingestion, full-catalogue SGP4 conjunction screening, window-calibrated causal residual anomaly detection, simulated Almaty ground-station two-way light-time LiDAR tracking, Joseph-form Extended Kalman Filtering (EKF), and 3D information-theoretic sensor retasking.

---

## Table of Contents

- [Problem Statement & Why SANJAYA Is Needed](#problem-statement--why-sanjaya-is-needed)
- [Proposed Solution & Core Capabilities](#proposed-solution--core-capabilities)
- [Real Data vs. Simulated Experiments (Scientific Honesty)](#real-data-vs-simulated-experiments-scientific-honesty)
- [System Architecture & End-to-End Workflow](#system-architecture--end-to-end-workflow)
- [Technology Stack](#technology-stack)
- [Technical Deep Dive](#technical-deep-dive)
  - [1. Orbital Catalogue Ingestion & Propagation](#1-orbital-catalogue-ingestion--propagation)
  - [2. Full-Catalogue Conjunction Screening](#2-full-catalogue-conjunction-screening)
  - [3. Stage 2A Causal Anomaly Detection](#3-stage-2a-causal-anomaly-detection)
  - [4. Stage 2B Simulated Almaty LiDAR & Joseph-Form EKF](#4-stage-2b-simulated-almaty-lidar--joseph-form-ekf)
  - [5. Stage 2C 3D Decision-Impact Retasking & Policy Comparison](#5-stage-2c-3d-decision-impact-retasking--policy-comparison)
- [Experimental Evidence Summary](#experimental-evidence-summary)
- [Installation & Running Locally](#installation--running-locally)
- [Testing & Verified Results](#testing--verified-results)
- [Project Structure](#project-structure)
- [Current Status, Limitations & Assumptions](#current-status-limitations--assumptions)
- [Future Roadmap](#future-roadmap)
- [Team & Attributions](#team--attributions)

---

## Problem Statement & Why SANJAYA Is Needed

Operational conjunction analysts face three structural bottlenecks when triaging close approaches in Low Earth Orbit (LEO):

1. **Public orbital elements omit covariance.** Standard CelesTrak OMM/GP feeds publish nominal Keplerian/mean-element states without covariance matrices or manoeuvre history, making probabilistic conjunction risk assessment impossible directly from catalogue snapshots.
2. **Ground tracking resources are scarce and visibility-constrained.** Narrow optical/LiDAR ground-station passes over a single site (modeled here at Almaty, Kazakhstan) provide only a handful of measurement opportunities before Time of Closest Approach (TCA).
3. **Pure covariance minimization ignores screening boundaries.** Scheduling sensors purely by raw local trace $\text{Tr}(P_{\text{pos}})$ (`UNCERTAINTY_ONLY`) can spend limited station time shrinking uncertainty orthogonal to the conjunction miss direction instead of resolving whether miss distance crosses key screening thresholds (`1 km`, `5 km`, `25 km`).

---

## Proposed Solution & Core Capabilities

SANJAYA couples a **full-catalogue orbital monitoring & screening workspace** with a **7-step causal sensor retasking laboratory** built around a shared `30802 / 33741` encounter:

- **3D Interactive Globe & Catalogue Workspace:** Visualizes `3,114` merged CelesTrak OMM objects (`stations`, debris families, and six operational constellations) with offline-vendored Three.js `r170`, `satellite.js v6.0.2`, and local `earth.glb`.
- **Full-Catalogue SGP4 Conjunction Screener:** Vectorized `SatrecArray` + `cKDTree` broad phase with speed-aware linear bounds and bounded TCA refinement across every valid pair in the catalogue.
- **Causal Anomaly Detection (Stage 2A):** Persistent 3-DOF Normalized Innovation Squared (NIS) detector calibrated to false-alarm targets while enforcing strict causal separation (hidden injected $\Delta V$ magnitude, axis, and burn epoch never leak into policy scoring).
- **Two-Way Light-Time Simulated LiDAR & Joseph EKF (Stage 2B):** Computes uplink/downlink light-time geometry from Almaty Tien Shan (`43.222° N, 76.851° E`, `15°` elevation mask) with finite-difference-verified 6D TEME Jacobians and PSD-checked Joseph-form covariance updates.
- **3D Decision-Impact Policy (`DECISION_IMPACT`):** Uses deterministic Gauss-Hermite observation quadrature and 3D Rao-Blackwellized Sobol integration (`1,024` orthogonal points) to score candidates by Expected Information Gain across conjunction screening bands:
  $$\text{Score}_i = H_{\text{3D}}(C_{\text{pre}}) - \mathbb{E}_{z}\!\left[H_{\text{3D}}(C_{\text{post}} \mid z_i)\right]$$
- **Interactive Mission Control & Conjunction Decision Lab:** Includes a **5-view Beginner/Researcher Intelligent Retasking workspace** (`Overview`, `Targets`, `Sensors`, `Schedule`, `Impact & Analysis`) exposing step-by-step simulated execution (`Execute Next Observation`), 1-trial and 8-trial Monte Carlo benchmarks, progressive research modules (Multi-Sensor EKF Fusion, Multi-Object Association, Scaled UKF, GLR/CUSUM Anomaly Diagnostics, Physics-Informed ML Orbit Correction with OOD gating, and Phase 5 Constrained Scheduling), a **Live Data** infrastructure monitor backed by SQLite SSOT and an automated CelesTrak scheduler, the **Conjunction Decision Lab** workspace (synchronized 100-event Conjunction Watch selector and schematic encounter visualization), an interactive 9-step Guided Demo, and an 11-module **Learn SANJAYA** curriculum.

---

## Real Data vs. Simulated Experiments (Scientific Honesty)

SANJAYA separates real public orbital records from synthetic research experiments throughout both backend payloads and frontend UI:

| Component | Real / Public Data | Explicitly `SIMULATED` / Prototype |
| :--- | :--- | :--- |
| **OMM Orbital Catalogue** | Real public CelesTrak CSV/GP OMM records (`data/omm_catalogue.json`, `3,114` objects across 10 groups) & `e95bde2` Dec-7 reference fixture (`data/retasking_reference_pair.json`). | — |
| **Orbital Propagation** | SGP4 TEME propagation from OMM elements (`sgp4` / `satellite.js`) — predicted positions, **not** live sensor tracking. | Cowell two-body + $J_2$ propagation (`DOP853`) over the 30-minute tactical encounter arc. |
| **Anomaly & Uncertainty Priors** | — | Synthetic initial RIC covariances, injected test $\Delta V$ stimuli on debris, and synthetic 3D position fixes (`150 m` $1\sigma$ per axis, `0–1500 s`) used solely for Stage 2A residual detection. |
| **LiDAR Measurements & EKF** | Real Almaty coordinates & GMST timing frame geometry. | Synthetic two-way range measurements (`10 m` $1\sigma$ configurable noise) and Joseph-form EKF posterior updates. |
| **Screening Categories** | — | Distance-band triage (`< 1 km`, `1–5 km`, `5–25 km`, `> 25 km`) is **not** valid operational Collision Probability ($P_c$). SANJAYA performs **no autonomous collision avoidance**. |

---

## System Architecture & End-to-End Workflow

### High-Level Architecture

```mermaid
flowchart TD
    OMM["OMM Catalogue & Metadata<br/>(data/omm_catalogue.json)"] --> PROP["Orbital Propagator<br/>(backend/orbital/propagator.py)"]
    PROP --> SCREEN["Full-Catalogue Screening<br/>(backend/screening/conjunction.py)"]
    FIX["Dec-7 Reference Pair<br/>(data/retasking_reference_pair.json)"] --> SCEN["Scenario & Baseline Reconciliation<br/>(backend/retasking/scenario.py)"]
    SCEN --> ANOM["Stage 2A Causal NIS Detector<br/>(backend/retasking/anomaly.py)"]
    SCEN --> LIDAR["Stage 2B Almaty Visibility & Light-Time LiDAR<br/>(frames.py, lidar.py)"]
    ANOM -->|"Causal flags only: anomaly_flagged, t_trig"| SVC["Stage 3A RetaskingWorkflowService<br/>(backend/retasking/service.py)"]
    LIDAR --> EKF["Stage 2B Joseph-Form EKF<br/>(backend/retasking/ekf.py)"]
    EKF --> POL["Stage 2C 3D Decision-Impact Policy<br/>(backend/retasking/policy.py)"]
    POL --> SVC
    SVC --> HTTP["Python ThreadingHTTPServer API<br/>(backend/main.py)"]
    PROP --> HTTP
    SCREEN --> HTTP
    HTTP --> UI["Web Mission Control & Three.js Globe<br/>(frontend/)"]
```

### Causal Execution Sequence (Stage 3A / 3B)

```mermaid
sequenceDiagram
    participant UI as "Frontend (retasking.js)"
    participant API as "HTTP API (backend/main.py)"
    participant SVC as "RetaskingWorkflowService"
    participant Truth as "Isolated Truth Bundle"
    participant Policy as "score_retasking_candidates"

    UI->>API: "POST /api/retasking/reset"
    API->>SVC: "reset_session(...)"
    SVC->>Truth: "Generate paired truth & Stage 2A position fixes"
    Truth-->>SVC: "Causal only (anomaly_flagged, t_trig, max_nis)"
    Note over SVC,Policy: "Applies manoeuvre Q_anom at most once per flagged object"
    SVC-->>UI: "Session state + before_observations 3D TCA band snapshot"

    UI->>API: "GET /api/retasking/recommend"
    SVC->>Policy: "Check Almaty >= 15 deg mask + score via 3D EIG / trace / RR"
    Policy-->>SVC: "selected_target, mi_score_nats, candidate_scores"
    SVC-->>UI: "Target rationale & visibility status"

    UI->>API: "POST /api/retasking/observe"
    SVC->>Truth: "Draw simulated two-way range if visible & within budget"
    SVC->>SVC: "Joseph-form EKF update + PSD verify + 3D TCA reassessment"
    SVC-->>UI: "Pre/post covariance metrics & updated risk-band distribution"
```

---

## Technology Stack

| Layer | Technology | Usage in SANJAYA |
| :--- | :--- | :--- |
| **Backend Runtime** | Python 3.12+ (`http.server.ThreadingHTTPServer`) | Built-in multithreaded REST API and static frontend host with thread-safe `RetaskingWorkflowService` locking (no heavy web framework required). |
| **Astrodynamics** | `sgp4`, `scipy` (`DOP853`, `minimize_scalar`, `cKDTree`, `Sobol`), `numpy` | SGP4 OMM propagation, spatial pair culling, Cowell two-body + $J_2$ numerical integration, STM finite-difference checks, EKF linear algebra, and RB-Sobol / Gauss-Hermite quadrature. |
| **Data Feeds** | `requests`, CSV OMM parser | CelesTrak GP feeds (`2 h` minimum refresh policy), optional Space-Track & N2YO REST integrations via backend environment variables. |
| **Frontend UI** | Vanilla ES Modules, HTML5, CSS3 | Modular Mission Control panels ([dashboard.js](frontend/js/dashboard.js), [retasking.js](frontend/js/retasking.js), [retasking_state.js](frontend/js/retasking_state.js), [retasking_charts.js](frontend/js/retasking_charts.js), [retasking_components.js](frontend/js/retasking_components.js), [live_catalogue.js](frontend/js/live_catalogue.js), [conjunction_lab.js](frontend/js/conjunction_lab.js), [guided_tour.js](frontend/js/guided_tour.js), [learn_sanjaya.js](frontend/js/learn_sanjaya.js)). |
| **3D Visualization** | Vendored Three.js `r170`, `satellite.js v6.0.2`, self-hosted WOFF2 fonts | Offline-ready WebGL Earth globe (`earth.glb`), ground track / orbit arcs, client-side SGP4 trajectory curves, and highlighted conjunction markers. |
| **Testing** | `pytest`, Node.js built-in test runner (`node --test`) | `471` passing (`1` xfailed) Python backend/scientific tests and `98` JavaScript unit/contract tests (`node --test`). |

---

## Technical Deep Dive

### 1. Orbital Catalogue Ingestion & Propagation
Implemented in [backend/ingestion/fetch_omm.py](backend/ingestion/fetch_omm.py) and [backend/orbital/propagator.py](backend/orbital/propagator.py):
- Ingests CSV GP OMM records across 10 CelesTrak groups (`stations`, `cosmos-1408-debris`, `fengyun-1c-debris`, `iridium-33-debris`, `oneweb`, `gps-ops`, `galileo`, `beidou`, `weather`, `resource`), enforcing CelesTrak's 2-hour (`7200 s`) minimum refresh cadence and deduplicating strictly by `NORAD_CAT_ID` while preserving `SOURCE_GROUPS`.
- Retains existing valid cached groups if an individual upstream group fails or returns HTTP `403`.
- Supports optional Space-Track fallback ([spacetrack.py](backend/ingestion/spacetrack.py)) and backend-only N2YO position cross-checking ([n2yo.py](backend/ingestion/n2yo.py)) without ever exposing credentials to the client.

### 2. Full-Catalogue Conjunction Screening
Implemented in [backend/screening/conjunction.py](backend/screening/conjunction.py):
- Screens all valid unique catalogue objects (currently `3,114` objects in `data/conjunction_events.json`) over a 4-hour prediction window at `10.0 s` vectorized SGP4 steps (`SatrecArray`) in TEME.
- Broad phase uses `scipy.spatial.cKDTree` spatial indexing plus conservative range and straight-line relative-motion bounds to cull non-intersecting intervals without dropping genuine encounters.
- Narrow phase refines each candidate interval using bounded scalar minimization (`scipy.optimize.minimize_scalar`) to locate TCA, retains crossings within `10.0 km`, flags boundary minima (`tca_at_window_edge`), and separates slow/formation-flying pairs (`< 1.0 km/s` relative speed at TCA) from fast crossings (`527` fast crossings and `57` slow pairs in the `2026-12-09` snapshot).

### 3. Stage 2A Causal Anomaly Detection
Implemented in [backend/retasking/anomaly.py](backend/retasking/anomaly.py) and [backend/retasking/uncertainty.py](backend/retasking/uncertainty.py):
- Propagates nominal baseline covariances (`tight`, `baseline`, or `conservative` RIC profiles scaled by OMM age) with Cowell two-body + $J_2$ State Transition Matrices (`DOP853`).
- Evaluates 3-DOF NIS residuals against synthetic `150 m` $1\sigma$ 3D TEME position fixes over a `0–1500 s` (`60 s` cadence) pre-retask window requiring **3 consecutive threshold exceedances**.
- Because sequential orbital residuals carry lag-1 autocorrelation (`~0.57` on the pre-retask window, `~0.62` on 30 minutes), single-epoch $\chi^2_{3,0.99} = 11.3449$ inflates false alarms; window-calibrated thresholds (`12.144259` pre-retask, `13.145249` full 30m) restore empirical window false-alarm rates to `1–2%`.
- When triggered, injects continuous-time manoeuvre prior covariance $Q_{\text{anom}}$ **at most once** up to `trigger_offset_seconds` without leaking truth burn parameters.

### 4. Stage 2B Simulated Almaty LiDAR & Joseph-Form EKF
Implemented in [backend/retasking/frames.py](backend/retasking/frames.py), [backend/retasking/lidar.py](backend/retasking/lidar.py), and [backend/retasking/ekf.py](backend/retasking/ekf.py):
- Models Almaty Tien Shan Ground Station (`43.222° N, 76.851° E, 1.30 km` altitude, `15.0°` elevation mask) with TEME ↔ PEF rotation via `sgp4.propagation.gstime(UTC)`.
- Solves two-way uplink/downlink light-time iterations referenced to transmit (`tx`), producing synthetic range measurements with configurable `10 m` ($0.01\text{ km}$) range noise and finite-difference-verified 6D analytical Jacobians.
- Updates object state and covariance via symmetrized Joseph form $P^+ = (I - KH)P^-(I - KH)^\top + K R K^\top$ (`zero` or continuous `cwna_ric` process noise), enforcing PSD (`min_eigenvalue >= -1e-12`).

### 5. Stage 2C 3D Decision-Impact Retasking & Policy Comparison
Implemented in [backend/retasking/policy.py](backend/retasking/policy.py):
- Evaluates four schedulers on identical paired initial errors, noise streams, visibility slots (`0–8` across `1530–1770 s`), and budgets:
  1. `CATALOGUE_ONLY` — zero follow-up observations.
  2. `ROUND_ROBIN` — alternates across visible targets.
  3. `UNCERTAINTY_ONLY` — selects visible target maximizing instantaneous $\text{Tr}(P_{\text{pos}})$.
  4. `DECISION_IMPACT` — selects visible target maximizing 3D screening-category Expected Information Gain (EIG) via 15-node Gauss-Hermite innovation quadrature and 1,024-point 3D Rao-Blackwellized Sobol integration along the principal covariance eigenvector.
- Why 3D matters: collapsing 3D anisotropic uncertainty onto a 1D radial mean-miss line produces up to `0.386` category-probability error at the `1 km` threshold against `50,000`-sample 3D Monte Carlo; 3D Rao-Blackwellized Sobol stays within `0.0020` across all screening boundaries.

---

## Experimental Evidence Summary

All results are explicitly **SIMULATED**, on the `30802 / 33741` encounter. Figures published here earlier measured separation at a fixed time, not miss distance, and were wrong; see the correction in [docs/EXPERIMENTAL_EVIDENCE.md](docs/EXPERIMENTAL_EVIDENCE.md).

| Case (SIMULATED) | Trials | No observation | `ROUND_ROBIN` | `UNCERTAINTY_ONLY` | `DECISION_IMPACT` |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `+5 m/s`, budget 6 (`72000`) | 200 | `0` · `9.11` | `200` · `0.41` | `200` · `0.45` | `199` · `0.46` |
| `+5 m/s`, budget 6 (`91000`) | 200 | `2` · `8.68` | `198` · `0.44` | `197` · `0.49` | `197` · `0.47` |
| No change, budget 6 (`70000`) | 200 | `98` · `2.58` | `182` · `0.48` | `184` · `0.49` | `185` · `0.51` |
| `+5 m/s`, budget 4 (`74000`) | 100 | `0` · `9.21` | `63` · `5.40` | `100` · `0.62` | `98` · `0.70` |

Each cell is correct band classifications, then mean miss-distance error in km.

**Key scientific takeaway:** observing clearly beats no observation. `DECISION_IMPACT` is not shown to be better than simple scheduling: at budget 6 it is level with Round Robin or slightly worse, and at budget 4 it beats Round Robin but not Uncertainty-Only.

---

## Installation & Running Locally

### Prerequisites
- **Python 3.12+** (uses standard-library `venv` and `http.server` plus [requirements.txt](requirements.txt): `sgp4`, `numpy`, `scipy`, `requests`, `pytest`).
- **Node.js 20+** (verified on `v24.17.0`; **only needed to run the JS test suite `node --test`** — no `npm install` or `node_modules/` is required because Three.js `r170`, `satellite.js v6.0.2`, and fonts are vendored locally under `frontend/vendor/`).
- **WebGL-capable browser:** Google Chrome, Microsoft Edge, or Firefox.

### 1. Clone & Install Dependencies

```bash
git clone https://github.com/okaharsh/car_parking.git
cd car_parking/sanjaya
```

- **Windows (PowerShell):**
  ```powershell
  python -m venv .venv
  .\.venv\Scripts\Activate.ps1
  pip install -r requirements.txt
  .\.venv\Scripts\python.exe scripts/check_demo_env.py
  ```
- **Linux / macOS:**
  ```bash
  python3 -m venv .venv
  source .venv/bin/activate
  pip install -r requirements.txt
  python scripts/check_demo_env.py
  ```

> **Optional environment configuration:** Copy `.env.example` to `.env` (and export or load variables in your shell) only if you want to override `SANJAYA_HOST` / `SANJAYA_PORT` or enable optional backend Space-Track (`SPACETRACK_IDENTITY`, `SPACETRACK_PASSWORD`) or N2YO (`N2YO_API_KEY`) lookups. None of these are required to run SANJAYA locally or execute the demo.

### 2. Orbital Catalogue Setup & Data Caching

A ready-to-run orbital snapshot is already bundled under `data/` so SANJAYA starts immediately offline without external API keys:
- `data/omm_catalogue.json` — `3,114` deduplicated CelesTrak OMM records across 10 groups (`stations`, 3 debris families, and 6 operational constellations).
- `data/omm_metadata.json` — retrieval timestamps enforcing CelesTrak's 2-hour (`7200 s`) minimum refresh window.
- `data/conjunction_events.json` — pre-screened full-catalogue fast crossings (`527` events) and filtered slow pairs (`57` events).
- `data/retasking_reference_pair.json` — deterministic Dec-7 OMM fixture for the `NORAD 30802 / 33741` Intelligent Retasking workflow.

To refresh or regenerate data manually:
```bash
# Refresh CelesTrak OMM catalogue (honors 2-hour rate-limit guard)
python -m backend.ingestion.fetch_omm

# Re-run full-catalogue SGP4 screening from current time (or pin to a replay epoch)
python -m backend.screening.conjunction
python -m backend.screening.conjunction --start 2026-12-07T17:00:00Z

# Optional: generate static data/orbital_positions.json cache (~150 MB, excluded from Git)
# Only needed for static-only hosting; backend.main propagates positions live in memory.
python -m backend.orbital.propagator
```

### 3. Startup Commands (Backend, Frontend & Unified Launch)

SANJAYA's Python server hosts **both** the REST backend (`/api/*`) and the static Mission-Control frontend (`/frontend/`) on one origin so all interactive retasking, LiDAR, EKF, and policy benchmarks work without CORS or proxy configuration.

- **Recommended Cross-Platform Complete Launch (Windows / Linux / macOS):**
  ```bash
  # Runs preflight checks and starts backend + frontend (add --open to open browser automatically)
  python scripts/start_sanjaya.py --open
  ```
- **Platform Launchers:**
  - Windows PowerShell: `.\scripts\launch_demo.ps1`
  - Linux / macOS Bash: `bash scripts/launch_demo.sh`
- **Backend Server Only / Direct Module Launch:**
  ```bash
  python -m backend.main
  # Custom host/port: SANJAYA_PORT=8766 python -m backend.main
  ```
- **Frontend Static Preview Only *(limited to catalogue & offline globe)*:**
  If you serve `sanjaya/` with a static server (`python -m http.server 8080`) without running `python -m backend.main`, you must first run `python -m backend.orbital.propagator` to create `data/orbital_positions.json`; **Intelligent Retasking** endpoints (`/api/retasking/*`) will remain unavailable in static mode.

Open SANJAYA at: **`http://127.0.0.1:8765/frontend/`** (landing page). The dashboard itself is at `http://127.0.0.1:8765/frontend/?intro=0`.

### 4. Accessing & Running the 9-Step Guided Demo Mode

1. Open **`http://127.0.0.1:8765/frontend/`** in Chrome, Edge, or Firefox (wait for `"Plotting orbital telemetry"` to finish and the 3D Earth globe + catalogue list to load).
2. Click **`LAUNCH DEMO`** in the top-right header bar to enter Guided Demo Mode (`STEP 1 / 9`).
3. Advance manually through all **9 interactive steps** using **`Next Step →`** (or **`← Previous`**):
   - **Step 1 (`Home`):** Overview of the 3D Earth sample, `3,114` catalogue objects, and closest conjunctions.
   - **Step 2 (`Object Catalogue`):** Search/filter tracked satellites and debris with `NORAD` & `COSPAR` IDs and telemetry panels.
   - **Step 3 (`Conjunction Watch`):** Full-catalogue fast crossings (`>= 1 km/s`) with disambiguated object pairs and alert details.
   - **Steps 4–5 (`Intelligent Retasking` — Steps 1–2):** Select/reset a simulated encounter scenario and inspect Stage 2A causal persistent NIS anomaly detection.
   - **Step 6 (`Intelligent Retasking` — Step 3):** Switch among `CATALOGUE_ONLY`, `ROUND_ROBIN`, `UNCERTAINTY_ONLY`, and `DECISION_IMPACT`.
   - **Step 7 (`Intelligent Retasking` — Step 4):** Inspect Almaty `15°` horizon visibility and 3D EIG candidate rationale.
   - **Step 8 (`Intelligent Retasking` — Steps 5–6):** Click **`Execute Observation (...)`** repeatedly to observe simulated `10 m` two-way LiDAR measurements and Joseph-form EKF covariance reductions.
   - **Step 9 (`Intelligent Retasking` — Step 7):** Inspect Before vs. After 3D category probability bars (`Step 7A`), click **`Compare Policies (1 Trial)`** or **`Compare 8-Trial MC`** (`Step 7B`), then click **`Finish`** / **`Exit Demo`** to return to Home.

*Offline CLI Fallback:* Run `python scripts/run_demo_walkthrough.py` to execute the deterministic 10-step Stage 3A workflow directly in the terminal.

### 5. Troubleshooting Common Errors

| Symptom | Likely Cause | Resolution |
| :--- | :--- | :--- |
| **`Address already in use` / port `8765` busy** | Another SANJAYA instance or local app is bound to `8765`. | Start on a free port: `python scripts/start_sanjaya.py --port 8766` (or set `SANJAYA_PORT=8766`). |
| **`Backend retasking API unavailable (static mode)`** | Opened `frontend/index.html` via `file://` or a static server without Python backend. | Stop static server and launch `python -m backend.main` (or `python scripts/start_sanjaya.py`), then open `http://127.0.0.1:8765/frontend/`. |
| **`ModuleNotFoundError: No module named 'sgp4'` (or `scipy`)** | Running system Python outside `.venv`. | Activate `.venv` or run with `.venv\Scripts\python.exe` (Windows) / `.venv/bin/python` (Linux/macOS), after `pip install -r requirements.txt`. |
| **`HTTP 403` or `within 2-hour update interval` on Refresh** | CelesTrak rate-limit protection or upstream group block. | Expected safeguard; SANJAYA keeps cached records in `data/omm_catalogue.json` automatically. Wait 2 hours before live network refresh. |
| **3D Globe falls back to wireframe or won't initialize** | Browser WebGL disabled or hardware acceleration off. | Enable WebGL / hardware acceleration in Chrome/Edge (`chrome://settings/system`) and ensure `frontend/assets/earth/earth.glb` is present (`python scripts/check_demo_env.py`). |
| **Stale UI behavior after updating JS files** | Browser cached old ES modules from an earlier session. | Perform a hard refresh (`Ctrl+F5` / `Cmd+Shift+R`). |
| **`Compare 8-Trial MC` pauses for ~15–20 seconds** | Running 8 full Cowell+$J_2$ Monte Carlo trials sequentially on CPU. | Button shows `Running 8-Trial MC…` and auto-scrolls to Step 7B on completion; repeated runs with unchanged parameters return immediately from server cache. |

---

## Testing & Verified Results

Run both verification suites from inside `sanjaya/`:

```powershell
# Complete Python backend & scientific suite
.venv\Scripts\python.exe -m pytest -q

# Focused Backend API, Integration & Closed-Loop Regression Suite
.venv\Scripts\python.exe -m pytest tests\test_api_conjunctions.py tests\test_api_activity_log.py tests\test_stage3a_backend_integration.py tests\test_stage3c_system_validation.py tests\test_closed_loop.py tests\test_live_integration.py -q

# Complete Frontend JavaScript ES-module & contract suite (PowerShell)
node --test (Get-ChildItem tests\*.mjs).FullName
# Or Linux/macOS:
node --test tests/*.mjs
```

| Verification Check | Command / Target | Verified Result |
| :--- | :--- | :--- |
| **Full Python Test Suite** | `.venv\Scripts\python.exe -m pytest -q` | **`471 passed, 1 xfailed`** (`0` failed) |
| **Scheduler & Live Ingestion Suite** | `.venv\Scripts\python.exe -m pytest tests\test_phase65_scheduler.py tests\test_live_satellite_data_phase6.py -q` | **`22 passed`** (`0` failed) |
| **Isolation, API & Integration Subset** | `.venv\Scripts\python.exe -m pytest tests\test_stage3a_backend_integration.py tests\test_live_integration.py tests\test_full_catalogue_screening.py -q` | **`27 passed`** (`0` failed) |
| **Frontend Node Test Suite** | `node --test (Get-ChildItem tests\*.mjs).FullName` | **`98 passed`** (`0` failed, `0` skipped) |

---

## Project Structure

```text
sanjaya/
├── backend/
│   ├── main.py                     # ThreadingHTTPServer REST API & static host
│   ├── ingestion/                  # CelesTrak CSV OMM fetcher, Space-Track & N2YO clients
│   ├── orbital/                    # SGP4 TEME propagator & epoch utilities
│   ├── screening/                  # Vectorized SGP4 + cKDTree conjunction screener
│   └── retasking/                  # Scenario, uncertainty STM, NIS anomaly, Almaty LiDAR, Joseph EKF, 3D RB-Sobol policy, closed-loop & service
├── data/
│   ├── omm_catalogue.json          # Cached public CelesTrak OMM catalogue (3,114 objects)
│   ├── omm_metadata.json           # Group retrieval status & CelesTrak timestamps
│   ├── conjunction_events.json     # Full-catalogue fast & slow screening snapshot
│   └── retasking_reference_pair.json # Isolated Dec-7 fixture for NORAD 30802 / 33741 replay
├── docs/
│   ├── API_REFERENCE.md
│   ├── ARCHITECTURE.md
│   ├── CLOSED_LOOP_BENCHMARK_VALIDATION.md
│   ├── CLOSED_LOOP_EXPERIMENT_DESIGN.md
│   ├── CONJUNCTION_DECISION_BENCHMARK.md
│   ├── CONJUNCTION_LAB_API_INTEGRATION.md
│   ├── DEMO_GUIDE.md
│   ├── EXPERIMENTAL_EVIDENCE.md
│   ├── PRESENTATION_OUTLINE.md
│   ├── RETASKING_EFFECTIVENESS_REPORT.md
│   ├── SCIENTIFIC_METHODOLOGY_AND_LIMITATIONS.md
│   ├── STRATEGY_COMPARISON_REPORT.md
│   ├── evidence/                   # Closed-loop summary, validation runs & policy sweep evidence
│   ├── handbook/                   # Project study handbook (PDF + Markdown sources)
│   └── presentation/               # Competition slide deck assets
├── frontend/
│   ├── index.html                  # Multi-view Mission Control SPA shell
│   ├── css/style.css               # Responsive aerospace theme styling
│   ├── js/                         # Dashboard, Retasking UI, Conjunction Lab, Three.js globe, Guided Tour, Learn SANJAYA
│   ├── assets/earth/earth.glb      # CC BY 4.0 textured 3D Earth mesh
│   └── vendor/                     # Offline-vendored Three.js r170, satellite.js v6.0.2, Inter & IBM Plex Mono
├── scripts/
│   ├── start_sanjaya.py            # Cross-platform preflight + server launcher (--host/--port/--open)
│   ├── launch_demo.ps1             # Windows PowerShell competition demo launcher
│   ├── launch_demo.sh              # Linux/macOS Bash launcher
│   ├── check_demo_env.py           # Dependency & asset preflight verifier
│   ├── closed_loop_experiment.py   # Multi-seed closed-loop Monte Carlo runner
│   ├── closed_loop_report.py       # Closed-loop tables and figure generator
│   ├── closest_approach_rerun.py   # Closest-approach policy rerun verifier
│   ├── generate_evidence.py        # Quantitative evidence table generator
│   ├── paired_evidence.py          # Paired benchmark validation analysis helper
│   ├── policy_robustness.py        # Multi-seed Monte Carlo policy sweep runner
│   ├── run_demo_walkthrough.py     # Offline deterministic CLI 10-step walkthrough
│   └── validation_runs.py          # Reference-pair strategy validation suite
├── tests/                          # 471 passing (1 xfailed) pytest tests, 98 Node --test checks & isolated Dec-9 fixture snapshot
├── .env.example                    # Safe environment variable placeholders
├── .gitignore
├── CREDITS.md
├── README.md
└── requirements.txt
```

---

## Current Status, Limitations & Assumptions

- **Implementation Status:** Core catalogue ingestion + SQLite SSOT (`LiveIngestionService`) with DB-leased automated background scheduler failover, full-catalogue conjunction screening, Stage 2A causal anomaly detection + GLR/CUSUM diagnostics, Stage 2B Almaty LiDAR & Joseph EKF (plus Multi-Sensor EKF, Multi-Object Association & Scaled UKF modules), Stage 2C 3D RB-Sobol policy scoring, Physics-Informed ML Orbit Correction with OOD gating, Phase 5 Constrained Scheduler, closed-loop benchmark engine, Stage 3A/Phase 1–6.5 REST API, 5-view Beginner/Researcher Intelligent Retasking UI, Live Data Monitor, Conjunction Decision Lab UI (synced 100-event selector + schematic charts), offline asset vendoring, and Conjunction Watch object disambiguation are complete and verified (`471 passed, 1 xfailed` Python, `98 passed` Node).
- **Important Runtime Note:** When the live server runs a scheduled or manual catalogue update, SQLite `data/sanjaya_live_catalogue.db` becomes the canonical runtime store and `sync_json=True` refreshes `data/omm_catalogue.json` / `data/omm_metadata.json` locally; tests isolate themselves from live catalogue drift using [tests/fixtures/live_snapshot_20261209/](tests/fixtures/live_snapshot_20261209/README.md).
- **Key Limitations:**
  1. **Synthetic Tracking & Covariance:** Public OMM elements lack uncertainty tensors; prior covariances, `150 m` anomaly position fixes, injected velocity impulses, and `10 m` two-way LiDAR measurements are simulated.
  2. **Closed-Loop HTTP Endpoint Deferred:** `backend/retasking/closed_loop.py` and `docs/evidence/closed_loop/summary.json` are implemented and verified, while `backend/main.py` does not yet expose an HTTP route serving closed-loop payloads directly to the frontend (so Conjunction Lab cleanly displays its unavailable state in live mode).
  3. **No Collision Probability ($P_c$):** Screening categories evaluate 3D miss-distance intervals for triage, not hard-body conjunction probability integrals.
  4. **Simplified Dynamics & EOP:** `Cowell + J2` omits atmospheric drag, solar radiation pressure, third-body perturbations, and higher harmonics over the 30-minute window; `TEME -> PEF` uses UTC GMST without UT1-UTC/polar-motion EOP or tropospheric delay.
  5. **Narrow Policy Evaluation:** Experimental tables cover one encounter (`30802 / 33741`) and one station (`Almaty`); `DECISION_IMPACT` is not claimed to universally outperform `ROUND_ROBIN`.
  6. **Catalogue Staleness & Large Propagation Cache:** `data/orbital_positions.json` (`~150 MB`) is omitted from Git and computed live in memory on startup (or generated locally via `python -m backend.orbital.propagator`).

---

## Future Roadmap

- Multi-station ground-network scheduling (e.g., geographically distributed optical/radar/LiDAR sites with real slew and weather constraints).
- Incorporating empirical tracking covariance sources (such as Space-Track CDM feeds where authorized) instead of synthetic RIC baseline priors.
- Higher-fidelity force modeling (drag, SRP, third-body perturbations) and IERS Earth Orientation Parameter corrections for longer multi-orbit retasking horizons.
- Extending scenario replay selection directly to arbitrary live conjunction watch events once realistic covariance priors are available.

---

## Team & Attributions

- **Competition Track:** CodeRed 2026 — Track 6, Problem Statement PS-1 (*Space Domain Awareness*)
- **Maintainer:** `@okaharsh` (Contributors: team roster placeholders recorded in internal competition documentation)
- **Third-Party Credits:** Full license and asset notices (Three.js `r170` MIT, `satellite.js v6.0.2` MIT, Inter & IBM Plex Mono OFL 1.1, and 3D Earth `CC BY 4.0` by Akshat) are documented in [CREDITS.md](CREDITS.md).
