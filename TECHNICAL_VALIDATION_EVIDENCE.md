# VYOMA (SANJAYA) — Technical Validation Evidence Report

> [!IMPORTANT]
> **Provenance & Scope Notice**
> This report compiles only **directly measured, reproducible results** from the repository's committed evidence artifacts, live catalogue metadata, and automated test suites.
> - **PUBLIC:** Live CelesTrak OMM catalogue elements (`3,156` objects screened on `2026-12-29`).
> - **PREDICTED:** SGP4 and Cowell+J2 orbital trajectories and screening distances.
> - **SIMULATED:** Two-way light-time LiDAR measurements, Joseph-form EKF/UKF estimation, causal anomaly detection, 3D RB-Sobol entropy scoring, closed-loop triage trials, and ML residual-correction targets.
> - **No operational collision probability ($P_c$) or autonomous collision avoidance is claimed.** Public OMM elements carry no covariance.

---

## 1. Executive Summary

| Subsystem | Key Measured Validation Metric | Evidence Source |
|---|---|---|
| **Full-Catalogue Screening** | `3,156` objects screened across a 4-hour forward window in **`50.77 s`**, yielding `471` fast crossings (`>= 1 km/s`) | [conjunction_events.json](file:///d:/SANJAYA/sanjaya/data/conjunction_events.json) |
| **Propagator Cross-Check** | SGP4 vs Cowell+J2 nominal miss distance offset on reference pair (`30802 ↔ 33741`): **`0.0166 km` (`16.6 m`)** (`3.396` vs `3.413 km`) | [evidence_summary.json](file:///d:/SANJAYA/sanjaya/docs/evidence/evidence_summary.json) |
| **Stage 2A Causal Anomaly Detector** | False-alarm rate: **`1.0%`** (30-min window, 95% CI `0.18%–5.45%`) and **`2.0%`** (25-min pre-retask window, 95% CI `0.55%–7.00%`); `+5 m/s` in-track recall **`83.5%–85.5%`** (1% FPR on no-change control) | [evidence_summary.json](file:///d:/SANJAYA/sanjaya/docs/evidence/evidence_summary.json), [EXPERIMENTAL_EVIDENCE.md](file:///d:/SANJAYA/sanjaya/docs/EXPERIMENTAL_EVIDENCE.md) |
| **Stage 2B Two-Way LiDAR + Joseph EKF** | Light-time bounce residual: **`0.0028 m` max** (vs `40.49 m` naive TX timestamp error); 15-trial mean NIS **`0.936`** (expected `1.0`); lag-1 NIS autocorrelation **`0.0138`** (whitened); TCA position RSS ratio **`0.086×`** (`91.4%` reduction) | [evidence_summary.json](file:///d:/SANJAYA/sanjaya/docs/evidence/evidence_summary.json) |
| **Stage 2C 3D RB-Sobol Risk-Band Scoring** | Max probability error vs 50k Monte Carlo: **`0.00199`** at `1 km`, **`0.00053`** at `5 km`, **`0.00097`** at `25 km` (vs legacy 1D error `0.386` at `1 km` — **~195× more accurate**) | [evidence_summary.json](file:///d:/SANJAYA/sanjaya/docs/evidence/evidence_summary.json) |
| **Closed-Loop Triage (12,000 trials)** | `< 5 km` base condition: `NONE` F1 **`56.7%`** → `RANDOM` **`75.7%`** → `DECISION_IMPACT (EIG)` **`86.5%`** (missed alerts cut from **`51.4%` → `9.5%`**) | [trials.csv](file:///d:/SANJAYA/sanjaya/docs/evidence/closed_loop/trials.csv), [tables.md](file:///d:/SANJAYA/sanjaya/docs/evidence/closed_loop/tables.md) |
| **Phase 3A J3 Force & ML Correction** | J3 acceleration matches central-difference potential gradient to **`2.14 × 10⁻¹⁰`** relative error; refit ML reduces corrected-target RMSE by **`2.71%`** (`86.31 → 83.97 m`), CI spans zero (honestly reported) | [phase3a_j3/README.md](file:///d:/SANJAYA/sanjaya/docs/evidence/phase3a_j3/README.md) |
| **Automated Test Inventory** | **`528` Python tests collected** (`pytest --collect-only`) + **`132` Node.js frontend tests** (last full run: `132 passed, 0 failed`) | `tests/` |

---

## 2. Live Catalogue & Full-Catalogue Conjunction Screening (`PUBLIC` / `PREDICTED`)

Measured from the active runtime snapshot generated on **`2026-12-29`**:

| Metric | Measured Value |
|---|---|
| Catalogue retrieval UTC | `2026-12-29T05:53:45.445151Z` |
| Orbital element epoch span | `2026-11-15T08:02:13Z` → `2026-12-29T00:23:29Z` |
| Screening window | `2026-12-29T05:53:45Z` → `2026-12-29T09:53:45Z` (4 hours) |
| Objects screened | **`3,156`** |
| Fast conjunction events found | **`471`** |
| End-to-end wall-clock runtime | **`50.77 s`** |
| Provider rate-limit compliance | Enforces CelesTrak **`7,200 s` (2 h)** minimum interval (`SKIPPED_POLICY` + `next_eligible_refresh_utc` verified live) |

### Reference-Pair Propagator Reconciliation (`NORAD 30802 ↔ 33741`)
Shared anchor: `2026-12-07T18:23:24.010770Z` → TCA: `2026-12-07T18:53:24.010770Z` ([evidence_summary.json](file:///d:/SANJAYA/sanjaya/docs/evidence/evidence_summary.json)):

- **SGP4 screening miss distance:** `3.3960 km` (`PROTOTYPE_MEDIUM_ALERT`)
- **Cowell+J2 nominal miss distance:** `3.4126 km` (`PROTOTYPE_MEDIUM_ALERT`)
- **Cross-propagator offset:** **`0.0166 km` (`16.56 m`)**

---

## 3. Stage 2A — Causal Pre-Pass Anomaly Detection (`SIMULATED`)

Calibrated on matched Cowell+J2 dynamics with 3-consecutive-epoch persistence requirement (`dof = 3`, single-epoch $\chi^2_{0.99} = 11.345$):

| Validation Window | Calibrated Threshold | Empirical False-Alarm Rate (100 trials) | Wilson 95% CI | Mean NIS (exp. `3.0`) | Lag-1 Autocorr |
|---|---:|---:|---:|---:|---:|
| Full 30-min window | `13.145` | **`1.0%`** | `[0.18%, 5.45%]` | `2.828` | `0.619` |
| Pre-retask 25-min window | `12.144` | **`2.0%`** | `[0.55%, 7.00%]` | `2.867` | `0.571` |

### Impulse Detection Examples (`evidence_summary.json`)

| Case | Classification | Exceedances | Detection Latency | Max Persistent NIS | Final Position Dev. |
|---|---|---:|---:|---:|---:|
| No-anomaly control | `NO_ANOMALY` | `0` | — | `0.042` | `0.00 km` |
| `+5 m/s` In-Track (`I`) | `PERSISTENT_MANOEUVRE` | `10` | `1,080 s` | `31.51` | `10.10 km` |
| `+5 m/s` Cross-Track (`C`) | `PERSISTENT_MANOEUVRE` | `18` | `600 s` | `40.27` | `4.79 km` |
| `+15 m/s` Radial (`R`) | `PERSISTENT_MANOEUVRE` | `17` | `660 s` | `17.12` | `32.01 km` |

### 200-Trial Reference-Pair Detector Rate ([EXPERIMENTAL_EVIDENCE.md](file:///d:/SANJAYA/sanjaya/docs/EXPERIMENTAL_EVIDENCE.md))
- **`+5 m/s` in-track velocity change:** flagged **`171/200` (`85.5%`)** on seed `72000`, **`167/200` (`83.5%`)** on seed `91000`.
- **No-change control (`0 m/s`):** flagged **`2/200` (`1.0%`)**.

---

## 4. Stage 2B — Two-Way Light-Time LiDAR & Joseph-Form EKF (`SIMULATED`)

Station: `Almaty_Tien_Shan_Simulated` (`15°` elevation mask, 28 feasible pass updates in reference run).

### Two-Way Light-Time Physics Check
| Timestamp Reference | Updates | Max Abs Residual | RMS Residual |
|---|---:|---:|---:|
| Naive TX timestamp (no light-time correction) | `28` | `40.49 m` | `22.48 m` |
| Bounce-epoch two-way light-time model | `28` | **`0.0028 m`** | `~0.001 m` |

### Filter Consistency, Stability & Uncertainty Reduction
- **Single-pass EKF (`zero` and `cwna_ric` process noise, 28 updates):**
  - TCA position RSS $\sigma$: `7.830 km` → **`0.678 km`** (**`-91.3%`**)
  - TCA velocity RSS $\sigma$: `0.00763 km/s` → **`0.00091 km/s`** (**`-88.0%`**)
  - $\sigma_{\text{miss}}$ along miss vector: `1.089 km` → **`0.370 km`** (**`-66.0%`**)
  - 3D position covariance volume ratio: **`2.96 × 10⁻⁵`**
  - True TCA position error (sim truth): `0.947 km` → **`0.460 km`** (**`-51.4%`**)
  - Covariance integrity: **PSD = `True`** ($\lambda_{\min} = 1.36 \times 10^{-10} > 0$), symmetry error **`0.0`**.
- **15-trial whitening check (`range_only`, `dof = 1`):**
  - Empirical mean NIS: **`0.936`** (theoretical expectation `1.0`)
  - Within-trial lag-1 NIS autocorrelation: **`0.0138`** (near-zero = properly whitened innovations)
  - Mean TCA position RSS ratio: **`0.0862×`**
  - Mean TCA miss-$\sigma$ ratio: **`0.338×`**

---

## 5. Stage 2C — 3D Rao-Blackwellized Sobol Scoring vs 50,000-Sample Monte Carlo

Validates the 3D risk-band probability & Shannon entropy integration used by `DECISION_IMPACT` ([evidence_summary.json](file:///d:/SANJAYA/sanjaya/docs/evidence/evidence_summary.json)):

| Threshold Boundary | 3D RB-Sobol Max Prob Error | Legacy 1D Max Prob Error | 3D Entropy Error (nats) | Legacy 1D Entropy Error (nats) |
|---|---:|---:|---:|---:|
| **`1.0 km` (HIGH)** | **`0.00199`** | `0.38613` | **`0.00504`** | `0.20503` |
| **`5.0 km` (MEDIUM)** | **`0.00053`** | `0.18140` | **`0.00040`** | `0.06976` |
| **`25.0 km` (LOW)** | **`0.00097`** | `0.04594` | **`0.00017`** | `0.00423` |

Replacing the legacy 1D approximation with 3D RB-Sobol quadrature cuts max probability error at the critical `1 km` boundary by **~195×**.

---

## 6. Closed-Loop Triage Benchmark — Accuracy, Precision, Recall & F1 (`SIMULATED`)

Computed directly from all **`12,000` rows** in [trials.csv](file:///d:/SANJAYA/sanjaya/docs/evidence/closed_loop/trials.csv) (8 encounter geometries × 10 operating conditions × 6 strategies), cross-checked against [tables.md](file:///d:/SANJAYA/sanjaya/docs/evidence/closed_loop/tables.md).

### 6.1 Base Condition (`< 5 km` Alert Boundary, `n = 200` trials / strategy)
| Strategy | Accuracy | Precision | Recall | F1 | Missed % | False Alert % | Median Miss Error |
|---|---:|---:|---:|---:|---:|---:|---:|
| `NONE` (no obs) | 72.5% | 67.9% | 48.6% | **56.7%** | 51.4% | 13.5% | 2.25 km |
| `RANDOM` | 83.0% | 80.3% | 71.6% | **75.7%** | 28.4% | 10.3% | 1.06 km |
| `ROUND_ROBIN` | 89.0% | 82.5% | 89.2% | **85.7%** | 10.8% | 11.1% | 0.68 km |
| `UNCERTAINTY_ONLY` | 89.5% | 83.5% | 89.2% | **86.3%** | 10.8% | 10.3% | 0.70 km |
| `DECISION_IMPACT_PLANE` | 89.5% | 83.5% | 89.2% | **86.3%** | 10.8% | 10.3% | 0.70 km |
| **`DECISION_IMPACT` (EIG)** | **89.5%** | 82.7% | **90.5%** | **86.5%** | **9.5%** | 11.1% | 0.72 km |

### 6.2 Pooled Across All 10 Conditions (`< 5 km` Alert Boundary, `n = 2,000` trials / strategy)
| Strategy | Accuracy | Precision | Recall | F1 | Missed % | False Alert % | Median Miss Error |
|---|---:|---:|---:|---:|---:|---:|---:|
| `NONE` (no obs) | 72.4% | 68.9% | 46.1% | **55.2%** | 53.9% | 12.2% | 2.37 km |
| `RANDOM` | 81.0% | 78.4% | 66.9% | **72.2%** | 33.1% | 10.8% | 1.19 km |
| `ROUND_ROBIN` | 84.9% | 80.6% | 77.8% | **79.2%** | 22.2% | 11.0% | 0.80 km |
| `UNCERTAINTY_ONLY` | 84.6% | 80.3% | 77.4% | **78.8%** | 22.6% | 11.2% | 0.79 km |
| `DECISION_IMPACT_PLANE` | 84.7% | 80.1% | 77.8% | **79.0%** | 22.2% | 11.3% | 0.80 km |
| **`DECISION_IMPACT` (EIG)** | **85.0%** | 79.4% | **80.3%** | **79.8%** | **19.7%** | 12.2% | 0.81 km |

### 6.3 Paired Decision-Error Differences (`D minus baseline`, percentage points, 95% CI)
Negative values favour `DECISION_IMPACT (EIG)` ([tables.md](file:///d:/SANJAYA/sanjaya/docs/evidence/closed_loop/tables.md)):
- **Pooled vs `NONE`:** **`-12.7 pp`** `[-17.5, -8.0]` (statistically significant)
- **Pooled vs `RANDOM`:** **`-4.0 pp`** `[-6.5, -1.6]` (statistically significant)
- **Pooled vs `ROUND_ROBIN`:** `-0.1 pp` `[-0.9, +0.6]` (within noise; no claim of superiority)
- **Pooled vs `UNCERTAINTY_ONLY`:** `-0.4 pp` `[-1.2, +0.4]` (within noise; no claim of superiority)
- **Base missed-alert reduction:** **`-41.9 pp`** vs `NONE` (`[-52.7, -29.7]`), **`-18.9 pp`** vs `RANDOM` (`[-29.7, -9.5]`).

### 6.4 `< 1 km` High-Alert Boundary (Base, `n = 200`, only 10 positives)
- `NONE`: Accuracy `94.0%`, Precision `25.0%`, Recall `10.0%`, F1 **`14.3%`**
- `RANDOM`: Accuracy `94.0%`, Precision `37.5%`, Recall `30.0%`, F1 **`33.3%`**
- Informed / Round Robin: Accuracy **`95.0%`**, Precision **`50.0%`**, Recall **`40.0%`**, F1 **`44.4%`**

### 6.5 Fixed Reference Pair Robustness ([EXPERIMENTAL_EVIDENCE.md](file:///d:/SANJAYA/sanjaya/docs/EXPERIMENTAL_EVIDENCE.md))
| Case (`NORAD 30802 ↔ 33741`) | Trials | `ROUND_ROBIN` | `UNCERTAINTY_ONLY` | `DECISION_IMPACT` |
|---|---:|---|---|---|
| `+5 m/s`, budget 6, seed `72000` | `200` | `200/200` (`0.358 km`) | `200/200` (`0.403 km`) | `200/200` (`0.366 km`) |
| `+5 m/s`, budget 6, seed `91000` | `200` | `200/200` (`0.382 km`) | `200/200` (`0.415 km`) | `200/200` (`0.375 km`) |
| No change (`0 m/s`), budget 6, seed `70000` | `200` | `193/200` (`0.321 km`) | `193/200` (`0.327 km`) | `191/200` (`0.322 km`) |
| `+5 m/s`, budget 4, seed `74000` (exploratory) | `100` | `90/100` (`4.139 km`) | `100/100` (`0.523 km`) | `100/100` (`0.534 km`) |

---

## 7. Phase 3A — J3 Gravity Fix & ML Residual Correction (`SIMULATED`)

Verified in [phase3a_j3/README.md](file:///d:/SANJAYA/sanjaya/docs/evidence/phase3a_j3/README.md):

- **J3 force-model verification (28-point grid):**
  - Max relative vector error vs 10 m central-difference potential gradient: **`2.14 × 10⁻¹⁰`**
  - Max relative vector error vs independent spherical-harmonic Legendre implementation: **`1.37 × 10⁻¹⁰`**
- **Matched ML residual-correction comparison (disjoint 24 train / 6 val / 12 eval objects):**
  - Corrected Cowell+J2 baseline: Position RMSE **`86.310 m`**, Velocity RMSE **`8.208 cm/s`**
  - Frozen historical fit: Position RMSE **`85.260 m`** (`-1.22%`), Velocity RMSE **`8.035 cm/s`** (`-2.10%`)
  - Refit on corrected targets: Position RMSE **`83.971 m`** (`-2.71%`), Velocity RMSE **`8.094 cm/s`** (`-1.39%`)
  - **Honest uncertainty bound:** 95% paired bootstrap CI for refit reduction spans **`−5.30 m` to `+7.48 m`** (and increased error on `32/60` predictions). General ML gain is **not** claimed.

---

## 8. Automated Test Coverage & Verification Discipline

| Suite | Count / Latest Verified Result | What It Verifies |
|---|---|---|
| **Python backend suite (`pytest --collect-only`)** | **`528` tests collected** | Propagation, screening, EKF/UKF, light-time LiDAR, anomaly detection, truth isolation, scheduler failover, SSOT persistence, API contracts, J3 force math |
| **Live scientific & API run (today)** | **`44/44 passed`** (`67.83 s`, exit `0`) | `test_truth_isolation.py`, `test_stage3a_backend_integration.py`, `test_api_conjunctions.py`, `test_ml_j3.py` |
| **Stage 3A backend integration** | **`6/6 passed`** (`9.60 s`) | Stateful retasking lifecycle, persistence of `screening_before` / `screening_after`, API contracts |
| **Conjunction & refresh API** | **`6/6 passed`** (`7.12 s`) | Temporal validity, `SKIPPED_POLICY` metadata, local LKG rescreening |
| **Frontend Node.js tests** | **`132/132 passed`** prior to upstream `f1b229c` UI simplification; targeted suites **`10/10`**, **`18/18`**, **`24/24`**, **`30/30` passed** on current tree | Conjunction Lab, identity disambiguation, mixed-result interpretation, refresh rate-limit feedback, landing page, Guided Demo |
| **Live Chrome QA** | **`0` console errors, `0` failed HTTP requests** | Verified Home, Catalogue, Conjunctions, Retasking (+ all 5 sub-tabs), Lab, Live Data, Learn, desktop `1440×900` & mobile `390×844` |

---

## 9. Honest Scientific Limitations (For Judge Q&A)

1. **Simulated sensor layer:** All LiDAR/Radar/Optical observations, EKF/UKF updates, anomaly triggers, and triage metrics are **SIMULATED** — they do not represent live ground-station tracking.
2. **No operational $P_c$:** Public CelesTrak OMM records contain no covariance; screening bands (`< 1 km`, `1–5 km`, `5–25 km`) are distance-based triage thresholds, not collision probabilities.
3. **Policy ranking modesty:** Informed retasking delivers a large, statistically significant gain over **`NONE`** (`+24.6 pp` F1 pooled) and **`RANDOM`** (`+7.6 pp` F1 pooled), while **`DECISION_IMPACT`**, **`ROUND_ROBIN`**, and **`UNCERTAINTY_ONLY`** perform within `~1 pp` of each other on the 8-geometry benchmark.
4. **Fixed replay pair:** The interactive browser retasking replay is calibrated strictly to `NORAD 30802 ↔ 33741`; other conjunction pairs open honestly in inspection-only mode without silent substitution.
5. **Single-station geometry:** Reference benchmarks use one simulated ground station (Almaty, `15°` mask); multi-station global coverage is future work.
