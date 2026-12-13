# SANJAYA — System Architecture & End-to-End Data Flow

## High-Level Architecture

```mermaid
flowchart TD
    OMM["OMM Catalogue & Metadata (data/omm_catalogue.json)"] --> PROP["Orbital Propagator (backend/orbital/propagator.py)"]
    PROP --> SCREEN["Conjunction Screening (backend/screening/conjunction.py)"]
    SCREEN --> SCEN["Scenario & Baseline Reconciliation (backend/retasking/scenario.py)"]
    SCEN --> ANOM["Stage 2A Causal NIS Detector (backend/retasking/anomaly.py)"]
    SCEN --> LIDAR["Stage 2B Almaty Visibility & Light-Time LiDAR (frames.py, lidar.py)"]
    ANOM -->|"Causal only: anomaly_flagged, t_trig"| SVC["Stage 3A RetaskingWorkflowService (backend/retasking/service.py)"]
    LIDAR --> EKF["Stage 2B Joseph-Form EKF (backend/retasking/ekf.py)"]
    EKF --> POL["Stage 2C 3D Decision-Impact Scoring (backend/retasking/policy.py)"]
    POL --> SVC
    SVC --> HTTP["Stage 3A HTTP API (backend/main.py)"]
    PROP --> HTTP
    SCREEN --> HTTP
    HTTP --> UI["Stage 3B Frontend & Three.js Globe (frontend/)"]
```

---

## Causal End-to-End Workflow & Strict Truth Isolation

```mermaid
sequenceDiagram
    participant UI as "Frontend (retasking.js)"
    participant API as "HTTP API (backend/main.py)"
    participant SVC as "RetaskingWorkflowService"
    participant Truth as "Isolated Truth Bundle"
    participant Policy as "score_retasking_candidates"

    UI->>API: "POST /api/retasking/reset"
    API->>SVC: "reset_session(...)"
    SVC->>Truth: "Generate paired truth + Stage 2A observations"
    Truth-->>SVC: "Causal only (anomaly_flagged, t_trig, max_nis)"
    Note over SVC,Policy: "Applies manoeuvre Q_anom at most once per flagged object"
    SVC-->>UI: "State snapshot + before_observations TCA screening"

    UI->>API: "GET /api/retasking/recommend"
    SVC->>Policy: "Evaluate Almaty visibility + 3D EIG (causal states/covs only)"
    Policy-->>SVC: "selected_target + mi_score_nats + candidate_scores"
    SVC-->>UI: "Recommendation + visibility breakdown"

    UI->>API: "POST /api/retasking/observe"
    SVC->>Truth: "Fetch pre-generated pass_obs_by_slot if visible"
    SVC->>SVC: "Joseph-form EKF update + PSD check + TCA re-screening"
    SVC-->>UI: "Measurement, EKF reduction, before/after TCA delta"
```

---

## Component Inventory

| Layer | Module Path | Responsibility |
| :--- | :--- | :--- |
| Ingestion & Feeds | [fetch_omm.py](file:///d:/SANJAYA/backend/ingestion/fetch_omm.py), [spacetrack.py](file:///d:/SANJAYA/backend/ingestion/spacetrack.py), [n2yo.py](file:///d:/SANJAYA/backend/ingestion/n2yo.py) | CelesTrak 2-hour policy-compliant caching, optional Space-Track & N2YO integrations |
| Propagation & Screening | [propagator.py](file:///d:/SANJAYA/backend/orbital/propagator.py), [conjunction.py](file:///d:/SANJAYA/backend/screening/conjunction.py) | SGP4 TEME propagation, full-catalogue screening (k-d tree broad phase, bounded TCA minimization) |
| Day 1 Uncertainty & Stage 2A | [scenario.py](file:///d:/SANJAYA/backend/retasking/scenario.py), [uncertainty.py](file:///d:/SANJAYA/backend/retasking/uncertainty.py), [anomaly.py](file:///d:/SANJAYA/backend/retasking/anomaly.py) | `30802`/`33741` encounter selection, Cowell+J2 STM, window-calibrated persistent NIS detector |
| Stage 2B Simulated Sensor & Filter | [frames.py](file:///d:/SANJAYA/backend/retasking/frames.py), [lidar.py](file:///d:/SANJAYA/backend/retasking/lidar.py), [ekf.py](file:///d:/SANJAYA/backend/retasking/ekf.py) | Almaty WGS-84 & GMST transforms (`>= 15 deg` mask), two-way light-time Jacobian, Joseph EKF |
| Stage 2C Decision Policy | [policy.py](file:///d:/SANJAYA/backend/retasking/policy.py) | 3D Rao-Blackwellized Sobol risk-band probabilities, Gauss-Hermite expectation, 4-policy Monte Carlo engine |
| Stage 3A Orchestration & Server | [service.py](file:///d:/SANJAYA/backend/retasking/service.py), [main.py](file:///d:/SANJAYA/backend/main.py) | Thread-safe stateful session orchestrator (`RetaskingWorkflowService`) and REST HTTP handler |
| Stage 3B Web Mission Control | [index.html](file:///d:/SANJAYA/frontend/index.html), [app.js](file:///d:/SANJAYA/frontend/js/app.js), [dashboard.js](file:///d:/SANJAYA/frontend/js/dashboard.js), [retasking.js](file:///d:/SANJAYA/frontend/js/retasking.js), [retasking_helpers.js](file:///d:/SANJAYA/frontend/js/retasking_helpers.js), [globe.js](file:///d:/SANJAYA/frontend/js/globe.js), [style.css](file:///d:/SANJAYA/frontend/css/style.css) | 3D Earth visualization plus interactive Mission Control console & benchmarks |
