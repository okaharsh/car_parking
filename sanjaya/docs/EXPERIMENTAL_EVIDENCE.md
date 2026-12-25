# SANJAYA — Experimental Evidence Summary

All results below were executed directly from SANJAYA code and persisted by [generate_evidence.py](../scripts/generate_evidence.py) in [evidence_summary.json](../docs/evidence/evidence_summary.json) and by [run_demo_walkthrough.py](../scripts/run_demo_walkthrough.py) in [demo_walkthrough_output.json](../docs/evidence/demo_walkthrough_output.json). All experiments are explicitly **SIMULATED**.

---

## 1. Stage 2A Window-Calibrated Anomaly Detection (Disjoint Validation, 100 Trials Each)

| Window Configuration | Calibrated Threshold ($\chi^2$ 3 DOF) | Lag-1 NIS Autocorrelation | Empirical Mean NIS | Empirical Window False-Alarm Rate | Wilson 95% CI |
| :--- | :--- | :--- | :--- | :--- | :--- |
| Full 30-min Arc (`0..1800 s`, 31 steps) | `13.145249` | `0.6185` | `2.828` | **`0.010` (1.0%)** | `[0.0018, 0.0545]` |
| Pre-Retask Arc (`0..1500 s`, 26 steps) | `12.144259` | `0.5705` | `2.867` | **`0.020` (2.0%)** | `[0.0055, 0.0700]` |

*Representative Single-Seed Impulse Detections (`seed=42`, no initial error sampling, full 30m arc):*
- **No-Anomaly Control (`0 m/s`):** `NO_ANOMALY`, max persistent NIS `0.0425`, orbit deviation `0.000 km`.
- **In-Track `+5 m/s`:** `PERSISTENT_MANOEUVRE`, max persistent NIS `31.5105`, detection at `+1380 s` (`1080 s` post-burn).
- **Cross-Track `+5 m/s`:** `PERSISTENT_MANOEUVRE`, max persistent NIS `40.2745`, detection at `+900 s` (`600 s` post-burn).
- **Radial `+15 m/s`:** `PERSISTENT_MANOEUVRE`, max persistent NIS `17.1166`, detection at `+960 s` (`660 s` post-burn).

---

## 2. Stage 2B Two-Way Light-Time & Joseph-Form EKF (`Almaty_Tien_Shan_Simulated`)

- **Light-Time vs Instantaneous Reference Offset (28 visible pass points):**
  - `tx`-referenced two-way vs instantaneous: `max_abs = 40.491 m`, `RMS = 22.480 m`, signed mean `-17.900 m`.
  - `bounce`-referenced two-way vs instantaneous: `max_abs = 0.0028 m`, `RMS = 0.0008 m`.
- **EKF Uncertainty Reduction (`object_a`, `seed=31001`, 28 updates, `zero` process noise):**
  - TCA 3D Position RSS $\sigma$: **`7.830430 km` → `0.678431 km`** (`91.3%` reduction).
  - TCA Miss-Axis $\sigma_{\text{miss}}$: **`1.088577 km` → `0.370166 km`** (`66.0%` reduction).
  - 3D Position Covariance Volume Ratio (post/prior): `2.957e-5`.
  - Posterior PSD & Symmetry: `is_psd = True`, `min_eigenvalue = 1.358e-10`, `symmetry_max_error = 0.0`.
  - Equivalent CWNA-RIC (`cwna_ric`) check agrees to `< 1e-6 km` over this tactical arc while maintaining `is_psd = True`.
- **15-Trial EKF Monte Carlo Innovation Whitening (`range_only`, 1 DOF):**
  - Expected mean NIS = `1.000` | Observed empirical mean NIS = **`0.9365`**
  - Mean within-trial lag-1 NIS autocorrelation = **`0.0138`** (uncorrelated innovations)
  - Mean TCA miss-sigma ratio (post/prior) = **`0.3380`**

---

## 3. Stage 2C 3D RB-Sobol vs Legacy 1D Folded Normal (`50,000` 3D MC Reference)

Evaluated with rotated anisotropic covariance `diag(1.2², 2.5², 0.7²)` km² along boundaries:

| Risk Boundary | Legacy 1D Max Prob Error | **3D RB-Sobol Max Prob Error** | Legacy 1D Entropy Error (nats) | **3D RB-Sobol Entropy Error (nats)** |
| :--- | :--- | :--- | :--- | :--- |
| **`1.0 km`** | `0.386127` | **`0.001985`** | `0.205032` | **`0.005039`** |
| **`5.0 km`** | `0.181400` | **`0.000531`** | `0.069760` | **`0.000397`** |
| **`25.0 km`** | `0.045940` | **`0.000968`** | `0.004227` | **`0.000171`** |

---

## Correction to sections 4 and 5: miss distance

The tables in sections 4 and 5 took the separation of the two objects at one fixed
time as the miss distance. A second of timing error adds about 15 km at these
speeds. **Do not quote their accuracy or miss-error figures.** They are kept as a
record. The code now uses closest approach; the same seeds give the results below
([closest_approach_rerun.json](evidence/closest_approach_rerun.json), made by
`scripts/closest_approach_rerun.py`).

| Case (SIMULATED) | Trials | No observation | `ROUND_ROBIN` | `UNCERTAINTY_ONLY` | `DECISION_IMPACT` |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `+5 m/s`, budget 6 (`72000`) | 200 | `0` · `9.11` | `200` · `0.41` | `200` · `0.45` | `199` · `0.46` |
| `+5 m/s`, budget 6 (`91000`) | 200 | `2` · `8.68` | `198` · `0.44` | `197` · `0.49` | `197` · `0.47` |
| No change, budget 6 (`70000`) | 200 | `98` · `2.58` | `182` · `0.48` | `184` · `0.49` | `185` · `0.51` |
| `+5 m/s`, budget 4 (`74000`) | 100 | `0` · `9.21` | `63` · `5.40` | `100` · `0.62` | `98` · `0.70` |

Each cell is correct band classifications, then mean miss-distance error in km.

- With no observation in the no-change control, 98/200 are classified correctly
  (the 20-trial control: 10/20, not 5/20).
- At budget 6 the three observing schedulers are close. Without a velocity change
  `DECISION_IMPACT` has slightly **more** error than Round Robin (+0.035 km,
  95% interval 0.007 to 0.068).
- At budget 4 Round Robin is much worse (63/100). `DECISION_IMPACT` (98/100) is
  still no better than Uncertainty-Only (100/100).
- Sections 1-3 do not use this quantity. The EIG scorer still evaluates its
  expected gain at the fixed time; its behaviour was not changed.

---

## 4. Four-Policy Comparative Experiments (20 Paired Trials Each)

### Regime A: No-Manoeuvre Control (`delta_v = 0 m/s`, `max_observations = 6`)
| Policy | Class. Accuracy | Mean Miss Abs Error (km) | Mean TCA $\sigma_{\text{miss}}$ (km) | Mean Obs (30802 / 33741) |
| :--- | :--- | :--- | :--- | :--- |
| `CATALOGUE_ONLY` | `25.0% (5/20)` | `6.477` | `1.745` | `0.0 (0.0 / 0.0)` |
| `ROUND_ROBIN` | `100.0% (20/20)` | `0.368` | `0.445` | `6.0 (4.0 / 2.0)` |
| `UNCERTAINTY_ONLY` | `100.0% (20/20)` | `0.365` | `0.446` | `6.0 (2.9 / 3.1)` |
| `DECISION_IMPACT` | `100.0% (20/20)` | `0.348` | `0.447` | `6.0 (3.45 / 2.55)` |

### Regime B: Object B In-Track Velocity Change (`+5 m/s I`, `max_observations = 6`, `17/20` pre-pass causal triggers)
| Policy | Class. Accuracy (Flips Resolved) | Mean Miss Abs Error (km) | Median Miss Error (km) | Mean TCA $\sigma_{\text{miss}}$ (km) | Mean Obs (30802 / 33741) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `CATALOGUE_ONLY` | `0.0% (0/20)` | `11.584` | `10.939` | `4.477` | `0.0 (0.0 / 0.0)` |
| `ROUND_ROBIN` | `100.0% (20/20)` | `0.327` | `0.281` | `0.746` | `6.0 (4.0 / 2.0)` |
| `UNCERTAINTY_ONLY` | `100.0% (20/20)` | `0.374` | `0.357` | `0.682` | `6.0 (2.15 / 3.85)` |
| `DECISION_IMPACT` | `100.0% (20/20)` | `0.267` | `0.197` | `0.662` | `6.0 (2.75 / 3.25)` |

### Regime C: Severely Budgeted & Slew-Constrained (`+5 m/s I`, `max_observations = 2`, `slew_switch_cost = 1`)
| Policy | Class. Accuracy | Mean Miss Abs Error (km) | Mean TCA $\sigma_{\text{miss}}$ (km) | Mean Obs (30802 / 33741) |
| :--- | :--- | :--- | :--- | :--- |
| `CATALOGUE_ONLY` | `0.0% (0/20)` | `13.410` | `4.294` | `0.0 (0.0 / 0.0)` |
| `ROUND_ROBIN` | `60.0% (12/20)` | `9.213` | `5.056` | `2.0 (2.0 / 0.0)` |
| `UNCERTAINTY_ONLY` | `60.0% (12/20)` | `9.213` | `5.056` | `2.0 (2.0 / 0.0)` |
| `DECISION_IMPACT` | `60.0% (12/20)` | `9.213` | `5.056` | `2.0 (2.0 / 0.0)` |

*Reading these 20-trial tables:* when only 2 slots fit before slew cooldown (`slots 0–1`), only Object A is above the `15°` mask, so all three observing schedulers take the same observations. With six observations, all three classify `20/20` against `0/20` for `CATALOGUE_ONLY`. The differences in mean error among them are too small to rank from 20 trials; see section 5.

---

## 5. Larger Paired Comparison (SIMULATED)

Produced by [policy_robustness.py](../scripts/policy_robustness.py), stored in [policy_robustness.json](../docs/evidence/policy_robustness.json). Each cell is correct classifications, then mean miss-distance estimate error in km.

| Case | Trials | `ROUND_ROBIN` | `UNCERTAINTY_ONLY` | `DECISION_IMPACT` |
| :--- | :--- | :--- | :--- | :--- |
| `+5 m/s`, budget 6, seed 72000 | 200 | `200`, `0.358` | `200`, `0.403` | `200`, `0.366` |
| `+5 m/s`, budget 6, seed 91000 | 200 | `200`, `0.382` | `200`, `0.415` | `200`, `0.375` |
| No change, budget 6, seed 70000 | 200 | `193`, `0.321` | `193`, `0.327` | `191`, `0.322` |
| `+5 m/s`, budget 4, seed 74000 | 100 | `90`, `4.139` | `100`, `0.523` | `100`, `0.534` |

**Interpretation**

- **Budget 6:** `DECISION_IMPACT` shows no measurable difference from Round Robin; the bootstrap 95% interval of the paired error difference includes zero in all three cases.
- **Against Uncertainty-Only:** about `0.04 km` less error with the velocity change (interval excludes zero in both seeds), no clear difference without it.
- **Budget 4 (exploratory, one seed, chosen after seeing budgets 2, 3 and 6):** Round Robin is clearly worse than both informed policies, and `DECISION_IMPACT` is not better than Uncertainty-Only.
- **Detector:** Object B was flagged in `171/200` and `167/200` trials with the `+5 m/s` change, and `2/200` without it.
- These results cover one encounter and one station. They do not show that any policy is generally superior.
