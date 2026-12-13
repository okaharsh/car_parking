# 9. Detecting a manoeuvre

Satellites change course. A pair that is predicted to pass 3.4 km apart may be very different if one object fires a thruster. This chapter explains the scenario controls and the detector that decides whether an object is behaving as predicted. All data here is [SIMULATED].

## 9.1 What it means

::: term Manoeuvre
A deliberate change of an object's velocity, usually by firing a thruster. The size of the change is called **delta-v** (Δv) and is measured in metres per second.
:::

::: term Anomaly
An object that does not behave as the model predicts.
:::

The question of the detector: *"Do the position fixes I receive still agree with my prediction, within the uncertainty I expect?"*

## 9.2 The scenario

The experiment replays a fixed scenario (`backend/retasking/scenario.py`, `anomaly.py`).

| Item | Default |
|---|---|
| Pair | 30802 (object A) and 33741 (object B), the Fengyun pair of Chapter 7 |
| Experiment clock | starts 30 minutes before TCA, at 18:23:24 UTC |
| Hidden velocity change | +5 m/s, **in-track**, on object B, at 300 s |
| Random seed | 72000, trial 1 |

::: warn A test stimulus, not a real manoeuvre
Both objects are Fengyun-1C debris fragments, which cannot manoeuvre. The velocity change is a **test stimulus** that lets us check whether the method notices a change. Code names such as `manoeuvre_object` and the outcome `PERSISTENT_MANOEUVRE` use the word for convenience. SANJAYA has not seen any real satellite manoeuvre.
:::

The change is **hidden** from the filter and the policies: they never see the true state. Only three results leave the detector: *was an anomaly flagged*, *when*, and *how strong it was*.

**How the "truth" is made.** `simulate_truth_with_impulse` runs the Cowell + J2 model, adds Δv in the chosen RIC direction at the injection time, and carries on. The result is the simulated truth for object B.

**Position fixes for the detector.** Every 60 seconds, for 26 epochs from 0 to 1500 s, the simulated detector receives a 3D position fix with σ = 0.15 km on each axis.

::: warn The detector does not use the LiDAR
These position fixes are a separate simulated input. The laser range readings of Chapter 10 are used only afterwards, by the filter, and only for the observations the policy chooses.
:::

## 9.3 How the detector decides

### The innovation and NIS

::: term Innovation
The difference between a measurement and the prediction: ν = z − x_pred. A large innovation means "the object is not where I expected".
:::

A big innovation is only meaningful relative to the expected spread. `detect_residual_anomaly` therefore forms

```
S   = P_pos + R             (prediction uncertainty + measurement noise)
NIS = nu^T  S^-1  nu        (one number, no unit)
```

::: term NIS (Normalised Innovation Squared)
The innovation squared, divided by its expected variance. If the model is right, NIS is a random number with a known distribution (chi-square with 3 degrees of freedom). Roughly: NIS near 3 is normal, and NIS of 20 is surprising.
:::

### Threshold and persistence

One high value can happen by chance, so the rule has two parts.

{{diagram:anomaly_tree}}

- The value must exceed a **threshold**.
- It must do so on **3 consecutive** fixes (the code refuses fewer than 2).

The three possible outcomes are `NO_ANOMALY`, `ISOLATED_OUTLIER` and `PERSISTENT_MANOEUVRE`.

### Where the threshold comes from

The textbook threshold (chi-square, 3 degrees of freedom, 1% false-alarm) is 11.345 for *one* fix. With 26 fixes and a 3-in-a-row rule, and with values that are not independent (the correlation between neighbouring NIS values is about 0.55 to 0.62), the textbook number does not give the intended false-alarm rate.

SANJAYA therefore **calibrates by simulation**: it simulates many runs with no manoeuvre and picks the value that produces about 1% false alarms.

| Window | Threshold | Calibration | Result without any manoeuvre |
|---|---|---|---|
| 30 minutes | 13.145 | 1000 trials, seed 10000 | 1.0% in a separate 100-trial check (stored evidence) |
| 25 minutes, used before the observation starts | 12.144 | 1000 trials, seed 50000 | 10/1000 = 1.0% (95% interval 0.54% to 1.83%) |
| 25 minutes, independent check | 12.144 | 1000 new trials, seed 60000 | 12/1000 = 1.2% (0.69% to 2.09%) |
| 25 minutes, earlier check | 12.144 | 100 trials (stored evidence) | 2.0% (interval 0.55% to 7.0%, wide because only 100 trials) |

::: term Wilson confidence interval
A range that is likely to contain the true rate, given that you saw k events in n trials. Used instead of the simple k/n so that small counts are treated honestly.
:::

The replay uses the 12.144 threshold, because the detector runs on the 25 minutes before the sensor's pass.

### The causal covariance

After a possible manoeuvre the prediction is less certain. When the flag is raised, `compute_causal_manoeuvre_covariance` adds an extra uncertainty to the filter's covariance **once**, assuming that a velocity change of 3, 5 and 3 m/s (σ in R, I, C) could have happened at any moment between the start and the trigger. *Causal* means it uses only what had happened before the trigger.

## 9.4 Results

### The demonstration replay

{{diagram:nis_series}}

| Object | Largest NIS sustained over 3 fixes | Outcome |
|---|---|---|
| 30802 (control) | 5.20 | NOMINAL, never flagged |
| 33741 (changed) | 21.62 | ANOMALY FLAGGED at 1140 s (840 s after the change) |

The detector is **not fast**. The change is at 300 s, but position fixes only drift away from the prediction slowly: 5 m/s in-track grows into several kilometres only over many minutes. The flag is raised 14 minutes after the change. It comes 6.5 minutes before the first sensor slot (1530 s) and 11 minutes before TCA (1800 s).

### How big a change can it see?

The table shows how many of 100 simulated trials flagged a change *after* it was injected, for object 30802 and the 30-minute threshold.

| Δv (m/s) | Radial | In-track | Cross-track |
|---|---|---|---|
| 0.5 | 0 | 1 | 2 |
| 1 | 0 | 2 | 2 |
| 2 | 0 | 13 | 16 |
| 5 | 4 | 99 | 100 |
| 10 | 27 | 100 | 100 |
| 15 | 80 | 100 | 100 |

Reading this: 5 m/s in-track or cross-track is almost always seen, 2 m/s only about one time in seven, and radial changes of 5 m/s are rarely seen. A radial burn mainly changes the shape of the orbit, which takes longer to show up in position.

These are simulations with assumed noise. They show how the *method* behaves, not a measured performance on real satellites.

## 9.5 On screen

{{screen:rt_scenario}}

{{screen:rt_anomaly}}

## 9.6 Files and technologies

| File | What to read |
|---|---|
| `backend/retasking/anomaly.py` | `simulate_truth_with_impulse`, `detect_residual_anomaly`, `compute_max_persistent_nis`, `calibrate_window_nis_threshold`, `run_calibrated_sensitivity_sweep`, `wilson_confidence_interval` |
| `backend/retasking/policy.py` | `compute_causal_manoeuvre_covariance`, `ManoeuvreUncertaintyConfig` |
| `tests/test_milestone2a_anomaly.py` | Automated checks of the detector |
| `docs/handbook/evidence/handbook_evidence.json` | Numbers regenerated for this handbook |

## 9.7 How it connects

The flag and the trigger time are all that the detector passes on (Chapter 11 uses them). Chapter 10 describes the laser sensor.

::: check Check yourself
1. What does a large NIS tell you, and what does it not tell you?
2. Why does SANJAYA require three exceedances in a row?
3. Why was the threshold calibrated by simulation instead of taken from a table?
4. Why does the detector take 14 minutes to flag a 5 m/s change?
:::
