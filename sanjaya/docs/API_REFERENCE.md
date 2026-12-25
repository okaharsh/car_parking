# SANJAYA — Backend HTTP API Reference

Served by `python -m backend.main` (default `http://127.0.0.1:8765`, configurable via `SANJAYA_HOST` and `SANJAYA_PORT`). All JSON endpoints return `Cache-Control: no-store`. Invalid inputs return HTTP `400` with `{"error": "..."}`.

---

## Core Operational Endpoints

### `GET /api/health`
Returns backend readiness, scope summary, and automated scheduler telemetry: `{ status ("ok" | "degraded"), server_utc, freshness_state, catalogue_count, propagated_count, conjunction_count, scheduler_enabled, scheduler_running, scheduler, scope: "single_pair", collision_probability_valid: false, autonomous_collision_avoidance: false, provenance }`.

### `GET /api/state`
Returns `{ server_utc, freshness, catalogue, positions, events }` containing the cached OMM catalogue, current UTC SGP4 TEME propagation payload, freshness status, and conjunction watch events. `events` holds `metadata` (screening window and scope), `events` (fast crossings) and `co_flying_events` (pairs below 1 km/s).

### `GET /api/objects/<norad_id>`
Looks up one object by positive integral `norad_id` (HTTP `400` if invalid, HTTP `404` if absent) and returns `{ norad_cat_id, provenance: { orbital_elements: "PUBLIC", trajectory: "PREDICTED" }, record, orbital_element_epoch, propagated_state }`.

### `GET /api/positions`
Returns `{ server_utc, freshness, positions }` for current-UTC SGP4 updates.

### `GET /api/status`
Returns `{ server_utc, freshness }` summarizing CelesTrak 2-hour policy status and OMM element ages.

### `GET /api/conjunctions`
Filters screened conjunction events (`events`) by optional validated query parameters:
- `risk_band=<str>` (exact case-insensitive `risk_band` match; empty string returns HTTP `400`)
- `retasking_only=true|false` (strict boolean filter)
- `norad_id=<int>` (positive integer matching `object_a` or `object_b`)
- `limit=<int>` (strict integer within `[1, 500]`)
Returns `{ generated_utc, provenance, collision_probability_valid: false, autonomous_collision_avoidance: false, metadata, total_events, returned_events, events }`.

### `GET /api/conjunctions/export?format=json|csv`
Read-only filtered export of screened conjunction events (accepts optional `risk_band`, `retasking_only`, and `norad_id` filters). Returns formula-safe CSV attachment `sanjaya_conjunction_events.csv` (preserving numeric fields while escaping untrusted string formula prefixes) or JSON `{ provenance, collision_probability_valid: false, entries_count, events }`, with explicit `PUBLIC` catalogue, `PREDICTED` screening, and `"collision_probability": "unavailable: OMM data provides no covariance"`.

### `POST /api/refresh`
Attempts policy-compliant catalogue refresh from CelesTrak / optional Space-Track fallback (`{ refreshed, reason, freshness, metadata, propagated_count }`). Accepts optional `{}` or `{"run_screening": bool}`; invalid JSON or unsupported fields return HTTP `400`.

### `GET /api/compare/n2yo?norad_id=<int>`
Optional N2YO comparison pass-through (`available: false` when API key is not configured; invalid/non-positive/fractional `norad_id` returns HTTP `400`).

---

## Stage 3A Intelligent Retasking Endpoints

All retasking endpoints carry:
- `"simulation_label": "SIMULATED"`
- `"collision_probability_valid": false`
- `"autonomous_collision_avoidance": false`

### `GET /api/retasking/policies`
Returns available policy definitions and active policy ID.
- **Response keys:** `simulation_label`, `active_policy`, `policies` (`[{ id, name, description, schedules_observations, uses_truth_knowledge }]`).

### `GET /api/retasking/state`
Returns complete session state:
- `scenario` (`norad_a`, `norad_b`, `name_a`, `name_b`, `station`, `baseline_reconciliation`)
- `session_config`
- `causal_anomaly_detector` (`window_arc_seconds`, `cadence_seconds`, `nis_threshold`, `consecutive_required`, `objects` with ONLY causal `anomaly_flagged`, `trigger_offset_seconds`, `max_persistent_nis_pre`)
- `active_policy`
- `progress` (`slot`, `total_slots`, `pass_complete`, `total_observations_executed`, `max_observations`, `budget_remaining`, `obs_counts`, `last_observed`, `cooldown_slots`)
- `next_recommendation`
- `conjunction` (before/after screening snapshot + deltas)
- `observation_log`

### `POST /api/retasking/policy`
Switches active policy without altering filter history.
- **Request JSON:** `{"policy": "CATALOGUE_ONLY" | "ROUND_ROBIN" | "UNCERTAINTY_ONLY" | "DECISION_IMPACT"}`
- **Response JSON:** `{"simulation_label": "SIMULATED", "active_policy": "...", "recommendation_preview": {...}}`

### `POST /api/retasking/reset`
Initializes or replays a deterministic scenario session.
- **Supported request fields:** `seed` (int >= 0), `trial_idx` (int >= 0), `manoeuvre_object` (`"object_a" | "object_b" | null`), `ric_direction` (`"R" | "I" | "C"`), `delta_v_m_s` (float >= 0), `injection_offset_seconds` (float >= 0), `policy`, `max_observations` (int >= 0 or null), `slew_switch_cost_slots` (int >= 0), `enable_anomaly_covariance` (bool), `force_false_anomaly_on` (`"object_a" | "object_b" | null`), `sample_initial_error` (bool), `n_quad_nodes` (int >= 3).
- Unsupported field names or out-of-range values return HTTP `400`.
- **Response JSON:** Complete post-reset `get_state()` payload.

### `GET /api/retasking/recommend` *(also accepts `POST`)*
Evaluates Almaty station geometry (`>= 15 deg` elevation mask) and scores eligible objects for the active slot without executing an observation.
- **Response keys:** `simulation_label`, `policy`, `slot`, `total_slots`, `offset_seconds`, `timestamp_utc`, `can_observe`, `visibility_available`, `eligible_targets`, `selected_target`, `selected_norad_id`, `budget_remaining`, `reason`, `visibility`, `candidate_scores`.

### `POST /api/retasking/observe`
Executes one simulated two-way light-time LiDAR observation and Joseph-form EKF update for the recommended target. Never fabricates measurements when `policy == "CATALOGUE_ONLY"`, `budget_remaining == 0`, or visibility is masked.
- **Request JSON:** `{}`
- **Response keys:** `simulation_label`, `executed`, `policy`, `slot`, `budget_remaining`, `observation` (or `null`), `ekf_update` (`nis`, `pre_pos_rss_std_km`, `post_pos_rss_std_km`, `pos_rss_reduction_km`, `posterior_is_psd`, `joseph_form`), `conjunction_before`, `conjunction_after`.

### `GET /api/retasking/conjunction`
Returns SGP4 vs Cowell+J2 baseline reconciliation alongside pre-observation vs current post-observation 3D TCA conjunction screening (`d_miss_est_km`, `sigma_miss_tca_km`, `estimated_risk_band`, `category_probabilities`, `tca_category_entropy_nats`, `tca_boundary_ambiguity_b`, `delta`).

### `GET /api/retasking/activity-log?format=json|csv`
Read-only audit export of the active single-pair retasking observation log (without mutating EKF or scheduler state). Preserves explicit `PUBLIC` catalogue, `PREDICTED` orbital propagation, and `SIMULATED` sensor observation provenance alongside `scope: "single_pair"`, `collision_probability_valid: false`, and `autonomous_collision_avoidance: false`. CSV exports apply formula-injection neutralization to text fields while keeping numeric scalars numeric. Invalid `format` returns HTTP `400`.

### `GET /api/retasking/compare?n_trials=1&seed=...` / `POST /api/retasking/compare`
Runs paired comparison across all 4 policies (`CATALOGUE_ONLY`, `ROUND_ROBIN`, `UNCERTAINTY_ONLY`, `DECISION_IMPACT`). Enforces strict integer bounds `1 <= n_trials <= 50` (and strict integral `seed` if given).
- `n_trials = 1`: runs `run_retasking_policy_comparison` (`mode: "SINGLE_PAIRED_TRIAL"`).
- `1 < n_trials <= 50`: runs `run_retasking_monte_carlo` (`mode: "PAIRED_MONTE_CARLO"`).

---

## Live Catalogue Infrastructure & Scheduler Endpoints (Phase 6 / 6.5)

Backed by SQLite Single Source of Truth (`LiveCatalogueStore` / `LiveIngestionService`), strict epoch-age freshness policies, and DB-leased automated background polling:

- `GET /api/catalogue/status` — Catalogue freshness summary, provider health, and active worker scheduler state.
- `GET /api/catalogue/health` — Ingestion & SQLite store health metrics.
- `GET /api/catalogue/freshness` — Freshness distribution (`FRESH`, `AGING`, `STALE`, `UNKNOWN`) separated from HTTP retrieval timestamps.
- `GET /api/catalogue/freshness/<norad_id>?max_freshness_hours=<float>` — Per-object downstream freshness check (`stale_mode`, `max_freshness_violated`, `covariance_available: false`).
- `GET /api/catalogue/satellites?freshness=&provider=&group=&q=&sort_by=&sort_dir=&limit=&offset=` — Paginated SQLite active-record query (`sort_by`: `epoch_age | fetched_at | norad | name`).
- `GET /api/catalogue/satellites/<norad_id>` and `GET /api/catalogue/satellites/<norad_id>/history` — Active record, freshness evaluation, and version history.
- `GET /api/catalogue/providers` and `GET /api/catalogue/providers/<provider_id>` — CelesTrak / Space-Track provider health and circuit-breaker state.
- `GET /api/catalogue/jobs?limit=<1..200>` and `GET /api/catalogue/diagnostics` — Ingestion job audit log, validation failures, and multi-source reconciliations.
- `GET /api/catalogue/scheduler` — Worker lease status (`scheduler_enabled`, `scheduler_running`, `is_leader`, `leader_lease`, `last_scheduled_check`, `next_scheduled_check`).
- `POST /api/catalogue/refresh` (`{"groups"?, "norad_ids"?, "force"?, "async"?}`), `POST /api/catalogue/refresh/<norad_id>`, and `POST /api/catalogue/refresh-group` — Trigger policy-compliant provider refreshes (respecting cooldowns and job locks; returns `409`/`429` if locked/cooled down).
- `GET|POST /api/catalogue/benchmark` — Runs the deterministic 15-scenario simulated ingestion benchmark (`0` external network calls).

---

## Multi-Sensor Fusion, Tracking, UKF, Anomaly, ML & Constrained Planner Research Endpoints

All endpoints below operate on `PUBLIC` OMM priors, `PREDICTED` dynamics, and `SIMULATED` sensor streams / test stimuli (no hidden truth leakage into filters or schedulers):

- **Multi-Sensor EKF Fusion (Optical + Radar + LiDAR):** `GET /api/retasking/sensors`, `GET|POST /api/retasking/fusion` (`target_object`, `optical_station_mode`, sensor toggles, `enable_chi2_gating`, `seed`).
- **Multi-Object Association & Tracking Lifecycle:** `GET /api/tracking/tracks`, `GET /api/tracking/tracks/<track_id>`, `GET /api/tracking/observations`, `GET /api/tracking/associations`, `GET /api/tracking/metrics`, `POST /api/tracking/run` (`strategy`, `estimator_type`, `sensor_outage_mode`, `missed_detection_prob`, `include_outliers`, `seed`).
- **Scaled UKF vs EKF Benchmark:** `GET|POST /api/ukf/config`, `GET|POST /api/ukf/compare`, `GET /api/ukf/diagnostics`.
- **GLR / CUSUM Statistical Anomaly & Sensor Fault Diagnostics:** `GET /api/anomalies`, `GET|POST /api/anomalies/config`, `POST /api/anomalies/run`, `GET /api/anomalies/benchmark`, `GET /api/anomalies/<track_id>`. Note: flags `ORBITAL_ANOMALY_CANDIDATE` from persistent residual divergence only — not confirmed satellite manoeuvres.
- **Physics-Informed ML Residual Correction & OOD Gating:** `GET /api/ml-correction/status`, `POST /api/ml-correction/train`, `POST /api/ml-correction/predict`, `GET|POST /api/ml-correction/benchmark`, `GET /api/ml-correction/evaluate`. SGP4-to-Cowell disagreements represent model mismatch only; automatic physical fallback (`g = 0`) triggers outside the validated LEO regime.
- **Constrained Multi-Sensor Observation Scheduler (Phase 5):** `GET /api/retasking/status`, `GET|POST /api/retasking/config`, `GET /api/retasking/opportunities`, `GET /api/retasking/priorities`, `GET /api/retasking/schedule`, `GET /api/retasking/diagnostics`, `POST /api/retasking/plan`, `POST /api/retasking/replan`, `POST /api/retasking/evaluate`.
