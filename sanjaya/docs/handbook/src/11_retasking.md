# 11. Intelligent retasking: choosing what to observe

This is the central idea of SANJAYA. The previous chapters built the pieces: a predicted encounter, an uncertainty, a detector and a simulated laser station. This chapter explains how the system decides where to point the laser, and what the experiment screen shows.

::: idea The core idea
"We don't spend sensor time on certainty. We spend it on decisions." A sensor has a limited number of observations. Observing the object we already know well is a waste. SANJAYA picks the observation that is expected to reduce the *doubt about the screening category* the most.
:::

Everything here is [SIMULATED] and **research prototype** work. It chooses between observations. It does not avoid collisions and it does not compute a collision probability.

## 11.1 What it means

::: term Retasking
Changing what a sensor looks at next. A real telescope or laser station can look at only one object at a time and needs time to swing from one to another.
:::

::: term Observation budget
The maximum number of observations the sensor may take. The default is 6.
:::

::: term Policy
A rule that chooses the next observation. SANJAYA compares four.
:::

::: term Entropy (in nats)
A measure of how undecided a set of probabilities is. If the system were certain of a category, the entropy would be 0. If four categories were equally likely, it would be the largest possible. The unit **nat** is used because the natural logarithm is used.
:::

::: term Expected information gain (EIG)
How much the entropy is expected to fall if you make a particular observation. It is also called *mutual information* between the measurement and the category.
:::

::: term Boundary ambiguity (B)
The probability that the true miss distance is on the other side of a category boundary from the estimate. A pair predicted at 4.9 km, with an uncertainty of 2 km, has a high B because the 5 km line is very close.
:::

## 11.2 The seven-step workflow

The experiment screen (the *Intelligent Retasking* tab) follows seven numbered steps.

| Step | Panel | What happens | Chapter |
|---|---|---|---|
| 1 | Scenario (left rail) | Choose the pair, the hidden velocity change, seed, budget | 9 |
| 2 | Detect anomaly | NIS detector flags objects | 9 |
| 3 | Choose policy | One of four rules | 11 |
| 4A | Almaty station visibility | Which objects are above 15° elevation | 10 |
| 4B | Recommend next object | The policy's choice and the reasons | 11 |
| 5 | Simulated LiDAR and EKF update | Take the reading and update the estimate | 10 |
| 6 | Update orbital uncertainty | Before and after uncertainty | 8, 10 |
| 7A | Reassess screening | Category and probabilities before and after | 11 |
| 7B | Compare all 4 policies | Benchmark of the policies | 11 |

{{screen:rt_overview}}

## 11.3 Time slots and eligibility

Time inside the experiment is divided into slots (`backend/retasking/policy.py`, `service.py`).

| Phase | Offset from the start of the arc | Meaning |
|---|---|---|
| Pre-pass | 0 to 1500 s, every 60 s | The detector's position fixes (Chapter 9) |
| Pass | 1530 to 1770 s, every 30 s | **9 slots** in which the laser may be used |
| TCA | 1800 s | Closest approach (18:53:24 UTC) |

An object is **eligible** in a slot only if the nominal prediction puts it above the 15° mask **and** the truth also provides a measurement there. Otherwise the reasons shown in step 4B are one of: *pass completed*; *CATALOGUE_ONLY schedules no observations*; *budget exhausted*; *slew cooldown* (the laser has to move to the other object); *neither object is above the mask*.

::: warn What the policy may know
Policies see the **filter's estimate and uncertainty**. They never see the simulated truth or the hidden velocity change. That separation is enforced in `RetaskingWorkflowService`, which keeps the truth in an isolated bundle.
:::

## 11.4 The four policies

| Policy | Rule | Idea |
|---|---|---|
| CATALOGUE_ONLY | Observe nothing | The baseline: what the public catalogue alone gives |
| ROUND_ROBIN | Alternate between the eligible objects | The simplest fair rule |
| UNCERTAINTY_ONLY | Observe the object with the largest position uncertainty (trace of P) | The common-sense rule: look where you know least |
| DECISION_IMPACT | Observe the object with the largest expected information gain about the screening category | SANJAYA's proposal |

## 11.5 How Decision Impact scores a candidate

This is the heart of `policy.py`. For each eligible object it asks: *what if I observed it?*

**1. Turn the uncertainty into category probabilities.** The relative position of the two objects at TCA is a three-dimensional Gaussian cloud. The code needs the probability that its length lies in each band: below 1 km, 1 to 5, 5 to 25, above 25.

- The relative covariance is decomposed into three principal axes.
- The largest axis is integrated exactly.
- The other two are integrated with a **Sobol sequence**, a set of 1024 evenly spread sample points. This is a quasi-random method that converges faster than random sampling.

This is the "3D Rao-Blackwellized Sobol" mentioned at the bottom of step 7A. A simpler one-dimensional version made errors of up to 0.39 in probability; the 3D version made errors up to 0.002 in the stored check.

**2. Compute the current entropy.** `H = −Σ p ln p` over the four bands.

**3. Imagine the observation.** Apply a hypothetical Joseph update with the range measurement the sensor would take. The result depends on the unknown innovation, so the code integrates over it with **15-node Gauss–Hermite quadrature**, a standard method for averaging a function over a Gaussian variable. Each node gives a possible new estimate and uncertainty, and so a new set of category probabilities.

**4. Compute the expected gain.**

```
EIG = H(average of the possible posterior distributions)
      - average of H(each posterior distribution)
```

**5. Score.** `score = EIG + 1e-6 x (fractional variance reduction)`. The tiny second term only breaks ties. The object with the highest score is chosen.

The **boundary ambiguity B** is computed alongside, to show how close the estimate is to a category line. It does not choose the target.

::: warn What the score says and does not say
EIG measures the expected reduction in uncertainty about the *category*. It is not the expected reduction in the error of the miss distance. The two goals differ, which matters for the results below.
:::

## 11.6 A worked example: the demonstration replay

The default settings are: seed 72000, trial 1, +5 m/s in-track on object 33741, budget 6, policy Decision Impact. All values below are shown by the application.

**Step 2 result.** 30802 is NOMINAL (max NIS 5.20). 33741 is flagged at +1140 s (max NIS 21.62).

**Slot 0 (18:48:54 UTC).**

| Object | Elevation | Azimuth | Range | Status |
|---|---|---|---|---|
| 30802 | 17.24° | 177.57° | 1842.21 km | ELIGIBLE |
| 33741 | 11.76° | 5.80° | 2199.83 km | BELOW MASK |

So in the first slot only 30802 can be observed. After two observations, the expected information gain of the next observation is 0.258 nats for 33741 and 0.00001 nats for 30802, and the trace of the position covariance is 106 for 33741 against 0.56 for 30802. The rule now prefers 33741, which is exactly the object whose motion has changed.

**The six observations** (all values are the application's):

| Slot | Target | Range (km) | Innovation (km) | NIS | Position uncertainty RSS, before → after (km) |
|---|---|---|---|---|---|
| 0 | 30802 | 1832.488 | −9.683 | 2.53 | 6.279 → 1.350 |
| 1 | 30802 | 1645.162 | 0.016 | 0.03 | 1.349 → 0.749 |
| 2 | 33741 | 1831.897 | 16.806 | 3.90 | 10.314 → 5.413 |
| 3 | 33741 | 1647.937 | 0.172 | 0.15 | 5.552 → 2.701 |
| 4 | 30802 | 1137.268 | 0.006 | 0.01 | 0.757 → 0.730 |
| 5 | 33741 | 1307.027 | −0.033 | 0.19 | 2.795 → 2.571 |

The first readings differ from the prediction by kilometres because the starting uncertainty is several kilometres. Once the estimate has improved, the innovations shrink to tens of metres or less.

**The effect on the screening result.**

| | Before observing | After 6 observations |
|---|---|---|
| Estimated miss distance | 3.413 km | 23.261 km |
| σ of the miss distance | 5.105 km | 1.401 km |
| Category | Medium | Low |
| Probability per band (<1 / 1–5 / 5–25 / >25 km) | 0.1 / 5.6 / 87.7 / 6.6 % | 0.0 / 0.0 / 87.1 / 12.9 % |
| Entropy | 0.461 nats | 0.385 nats |
| Boundary ambiguity B | 0.378 | 0.107 |

The simulated truth miss distance is **23.301 km**. The catalogue alone said 3.4 km and Medium, and the observations moved the estimate to the truth. This is what the benchmark calls a "decision flip", and the catalogue-only policy **missed** it.

::: warn A shift alone is not proof of a manoeuvre
The simulated truth starts with a random orbit error as well as the hidden +5 m/s change. The no-change control (0 m/s) also moves, from 3.4 km to about 13.5 km (value given in the application's guided demo text). So the move from 3.4 km to 23.3 km is the combined effect of both. The experiment shows that **observing** corrects the estimate. It does not show that SANJAYA can tell *why* the orbit differs from the catalogue.
:::

{{screen:rt_decision}}

## 11.7 Comparing the policies

`run_retasking_policy_comparison` replays the *same* scenario under each policy. `run_retasking_monte_carlo` repeats this for several random trials, always **pairing** policies: all four see the same truth and the same noise, so that differences come from the policy and not from luck.

**One trial** (seed 72000, trial 1):

| Policy | Miss absolute error (km) | σ miss (km) | Entropy (nats) | Observations 30802 / 33741 |
|---|---|---|---|---|
| CATALOGUE_ONLY | 19.888 (flip missed) | 5.105 | 0.4607 | 0 / 0 |
| ROUND_ROBIN | 0.157 | 1.388 | 0.3612 | 4 / 2 |
| UNCERTAINTY_ONLY | 0.008 | 1.430 | 0.3994 | 2 / 4 |
| DECISION_IMPACT | 0.040 | 1.401 | 0.3848 | 3 / 3 |

{{screen:rt_compare1}}

**Eight trials** (the button *Compare 8-Trial MC*):

| Policy | Correct category | Miss error (km) | σ miss (km) | Entropy (nats) | Observations 30802 / 33741 |
|---|---|---|---|---|---|
| CATALOGUE_ONLY | 0 of 8 | 12.692 | 4.540 | 0.4484 | 0 / 0 |
| ROUND_ROBIN | 8 of 8 | 0.267 | 0.976 | 0.1079 | 4.0 / 2.0 |
| UNCERTAINTY_ONLY | 8 of 8 | 0.344 | 0.908 | 0.1138 | 2.1 / 3.9 |
| DECISION_IMPACT | 8 of 8 | 0.263 | 0.887 | 0.1254 | 2.8 / 3.3 |

{{screen:rt_compare8}}

**Larger stored studies** (`docs/EXPERIMENTAL_EVIDENCE.md`; 200 trials, +5 m/s):

| Seed | Round Robin | Uncertainty Only | Decision Impact |
|---|---|---|---|
| 72000 (miss error, km) | 0.358 | 0.403 | 0.366 |
| 91000 (miss error, km) | 0.382 | 0.415 | 0.375 |

### What may be concluded

::: warn An honest reading
- Any policy that observes beats the catalogue alone. That is clear and large.
- With a budget of **6 observations**, Decision Impact is **not shown to be better than Round Robin**. The numbers are very close and in some metrics Round Robin is slightly ahead.
- Decision Impact lowers the miss uncertainty a little, and spends observations more evenly. Its stated advantage is about *decisions*, but at this budget the experiments do not separate it from the simple alternatives.

We therefore describe the system as a **method with a measurable benchmark**, not as a proven improvement. Showing under which conditions (smaller budget, closer category lines, other geometries) Decision Impact wins is future work (Chapter 16).
:::

## 11.8 On screen

The status strip at the top shows the stage of the experiment: the slot number, how many observations have been used and which policy is active.

{{screen:rt_status}}

The control bar holds the four policy buttons and the three action buttons.

{{screen:rt_controls}}

Step 4B shows the reason for the recommendation and the score of each candidate.

{{screen:rt_recommend}}

When the budget is used up, step 4A still shows that the objects are visible, but marks them **VISIBLE · NO BUDGET** and the sensor cannot be used. The text under the cards states which objects are above the mask and why none is eligible.

## 11.9 Files and technologies

| File | What to read |
|---|---|
| `backend/retasking/policy.py` | `score_retasking_candidates`, `_evaluate_candidate_counterfactual`, `_gaussian_3d_band_probabilities_batch`, `shannon_entropy_nats`, `boundary_ambiguity_b`, `compute_causal_manoeuvre_covariance`, `build_paired_retasking_trial`, `run_retasking_policy_comparison`, `run_retasking_monte_carlo` |
| `backend/retasking/service.py` | `RetaskingWorkflowService`: `reset`, `recommend_next_observation`, `execute_next_observation`, `get_conjunction_results`, `get_policy_comparison` |
| `frontend/js/retasking.js`, `retasking_helpers.js` | Drawing the panels and calling the API |
| `tests/test_milestone1_retasking.py`, `test_stage2c_retasking.py`, `test_stage3a_backend_integration.py` | Automated checks |

Technologies: NumPy and SciPy (including Sobol sequences from `scipy.stats.qmc`), plain JavaScript for the interface.

## 11.10 How it connects

The result of this chapter feeds back into the picture at the start: a new estimate of the encounter, a new category, and a record of how the sensor time was spent. Chapter 12 shows how the browser reaches all of this through the server's API.

::: check Check yourself
1. Why does UNCERTAINTY_ONLY not always choose the same object as DECISION_IMPACT?
2. What is entropy, in plain words, and why is it measured in category probabilities?
3. Why must all policies be compared on the same truth and noise?
4. Which statement is supported by the benchmark, and which is not?
:::
