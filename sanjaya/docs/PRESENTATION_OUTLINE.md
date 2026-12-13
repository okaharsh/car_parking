# SANJAYA — Competition Presentation Deck Outline

**Core Thesis:** *"We don't spend sensor time on certainty. We spend it on decisions."*

---

## Slide 1 — Problem Statement
- Orbiting spacecraft face growing conjunction volume while public OMM/TLE catalogues carry **no state covariance** and lag unexpected orbit changes.
- Ground-based SLR / tracking LiDAR stations have narrow pass windows, elevation masks (`15°` at Almaty), and single-target dwell constraints.
- With few pass slots, the choice of which object to observe can decide whether the screening category is right.

## Slide 2 — Limitations of Existing Workflows
- **Catalogue-Only Screening:** Open-loop propagation; wrong category (`0/20`) in the replay after an injected `+5 m/s` velocity change.
- **Uncertainty-Only Scheduling ($\max \text{Tr}(P_{\text{pos}})$):** Targets the largest position uncertainty whether or not it affects the screening category.
- **1D Folded-Normal Screening:** Collapses 3D anisotropic miss covariance onto 1D range, causing up to **`0.386` classification-probability error** near the `1 km` alert threshold.

## Slide 3 — SANJAYA's Proposed Solution
- An end-to-end closed-loop **Decision-Impact Retasking Architecture**:
  1. Window-calibrated **causal anomaly detector** (fed by simulated position fixes) widens uncertainty only when evidence crosses threshold.
  2. **3D Rao-Blackwellized Sobol** integration models true 3D conjunction category ambiguity.
  3. **Expected Information Gain ($\text{EIG} = H(C_{\text{pre}}) - \mathbb{E}_z[H(C_{\text{post}} \mid z)]$)** picks whichever visible target most reduces conjunction decision uncertainty.

## Slide 4 — System Architecture
- Three-tier architecture (zero hidden truth leakage from simulation truth into policy scoring):
  - **Catalogue & SGP4 Layer:** CelesTrak OMM ingestion, TEME propagation, full-catalogue conjunction screening (`2120` objects; `329` fast crossings in the 7 December replay window).
  - **Stage 2 Estimation & Retasking Engine:** Cowell+J2 + STM uncertainty, Stage 2A calibrated NIS detector, Stage 2B Almaty two-way light-time LiDAR + Joseph EKF, Stage 2C 3D EIG selector.
  - **Stage 3A/3B Mission Control:** Thread-safe Python REST backend (`/api/retasking/*`) + dark aerospace Three.js WebGL & operational dashboard.

## Slide 5 — Scientific Methodology
- **Autocorrelation-Calibrated Anomaly Detection:** Lag-1 NIS autocorrelation (`~0.57–0.62`) calibrated via Monte Carlo quantiles (`13.145` full 30m, `12.144` pre-retask 25m) to hold persistent false-alarm rates near `1–2%`.
- **Two-Way Light-Time Physics & Joseph EKF:** Fixed-point uplink/downlink light-time solver (`~40.5 m` max `tx`-ref shift over instantaneous range), finite-diff verified 6D Jacobians, and guaranteed-PSD Joseph updates (`symmetry error = 0.0`).
- **3D RB-Sobol Screening:** Exact conditional 1D Gaussian slices over 1,024 2D Sobol points match 50k 3D Monte Carlo to `<= 0.0020` across `1 / 5 / 25 km` thresholds.

## Slide 6 — Intelligent Retasking USP
- **Catalogue-Only:** Takes no new measurements, so it cannot see an orbit change.
- **Uncertainty-Only:** Spends sensor time minimizing local position variance regardless of conjunction relevance.
- **Decision-Impact:** Uses $15$-node Gauss-Hermite observation quadrature to forecast *posterior screening-category entropy* and picks the observation with the largest expected reduction.

## Slide 7 — Working Live Demonstration (`NORAD 30802 ↔ 33741`)
- Show live 10-step Mission Control sequence:
  - Baseline SGP4 `3.396 km` / Cowell+J2 `3.413 km` (`PROTOTYPE_MEDIUM_ALERT`).
  - Injected `+5 m/s` in-track velocity change on debris object `33741` (test stimulus), flagged at `+1140 s` (`NIS 21.62 > 12.14`).
  - Single-target slots `0–1` (`30802`), then dynamic decision-impact switch to `33741` at dual-visible Slot `2` (`EIG 0.2576 vs 0.00001 nats`).
  - Final estimate: `23.261 km` (`PROTOTYPE_LOW_ALERT`, simulated truth `23.301 km`), TCA $\sigma_{\text{miss}}$ `5.105 → 1.401 km`.

## Slide 8 — Experimental Validation & Robustness
- Python and Node test suites cover screening, filtering, policies and dashboard text; run `pytest -q tests` and `node --test tests/*.mjs`.
- Explicit whitening check across 15 EKF Monte Carlo trials: `mean NIS = 0.936` (expected `1.0`), `lag-1 autocorr = 0.0138`.
- Strict causal & operational honesty verified: zero truth leakage, zero fabricated measurements on masked/zero-budget slots, graceful error banner on API outage.

## Slide 9 — Comparative Results (20-Trial Paired Monte Carlo)
- **Object B velocity change (`+5 m/s I`, `budget = 6`), 20 trials (small sample):**
  - `CATALOGUE_ONLY`: `0.0%` classification accuracy, `11.584 km` mean miss error, `4.477 km` TCA $\sigma_{\text{miss}}$.
  - `ROUND_ROBIN`: `100.0%` accuracy, `0.327 km` miss error, `0.746 km` $\sigma_{\text{miss}}$.
  - `UNCERTAINTY_ONLY`: `100.0%` accuracy, `0.374 km` miss error, `0.682 km` $\sigma_{\text{miss}}$.
  - `DECISION_IMPACT`: `100.0%` accuracy, `0.267 km` miss error, `0.662 km` $\sigma_{\text{miss}}$.
- **200 trials:** mean error `0.358 km` Round Robin, `0.403 km` Uncertainty-Only, `0.366 km` Decision-Impact; no measurable difference between Decision-Impact and Round Robin.
- **4 observations (exploratory, one seed):** Round Robin `90/100` correct and `4.139 km`; Decision-Impact and Uncertainty-Only both `100/100` and about `0.53 km`.
- **Nuance under Tight Visibility (`budget = 2`, `slew = 1`):** Only `30802` is visible initially, so all active schedulers achieve identical `60.0% (2/0 obs)` — demonstrating realistic orbital geometry limits rather than artificial superiority.

## Slide 10 — Limitations & Future Scope
- **Explicit Boundaries Today:** All covariances, anomaly position fixes, LiDAR measurements (`10 m` simulated range noise), and velocity changes are synthetic; one replay encounter; simplified UTC/GMST frames omit IERS EOP & atmospheric refraction; screening categories are not valid operational $P_c$; no autonomous manoeuvre execution.
- **Future Engineering Scope:** Multi-station tracking networks, ingesting real optical/SLR tracking residuals and CDM covariances, high-fidelity HPOP perturbation models, and IERS EOP frame transformations.
