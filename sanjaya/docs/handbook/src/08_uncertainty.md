# 8. Uncertainty and the experiment's orbit model

Chapter 7 said that the demonstration pair misses by 3.4 km. This chapter asks the next question: *how sure can we be of that number?* It also introduces the orbit model that the sensor experiment uses.

## 8.1 What it means

::: term Uncertainty
The honest statement that a predicted value may be wrong, and by roughly how much.
:::

::: term Standard deviation (σ, "sigma")
A measure of typical error size. If a position error has σ = 2 km, about two thirds of the time the true position lies within 2 km of the estimate.
:::

::: term Covariance matrix
A table of numbers that describes the uncertainty of several quantities at once. For the 6D state (position and velocity) it has 6 × 6 entries. The diagonal holds the variances (σ squared). The off-diagonal entries hold **correlations**: how errors in one quantity go together with errors in another. A covariance matrix is usually written **P**.
:::

::: warn OMM data has no covariance
Public orbital elements say nothing about their own accuracy. Every covariance in SANJAYA is therefore **assumed** by us, [SIMULATED], and the code says so in `backend/retasking/uncertainty.py`. It is a model to demonstrate a decision method, not an estimate of the real accuracy of these particular objects.
:::

## 8.2 The assumed starting uncertainty

The uncertainty is described in the RIC frame (Chapter 3), because errors there have a typical shape. `SimulatedCovarianceModel` offers three profiles. The values are 1-sigma.

| Profile | Position R, I, C (km) | Velocity R, I, C (km/s) |
|---|---|---|
| tight | 0.20, 0.80, 0.25 | 0.0008, 0.00025, 0.0003 |
| **baseline (used by default)** | 0.40, 1.80, 0.50 | 0.0018, 0.0005, 0.0006 |
| conservative | 0.80, 3.60, 1.00 | 0.0036, 0.0010, 0.0012 |

The in-track error is the largest because small drag and solar-pressure errors change the timing of the object along its path (reason recorded in the code comments).

Two simplifications are built in: the matrix is **diagonal** (position and velocity errors are assumed uncorrelated), and it grows with element age:

```
age_scale = sqrt(1 + age_hours / 24)
sigma_used = sigma_profile x age_scale
```

The demonstration objects are about 13 hours old at the start, so their baseline uncertainty is about 1.24 times the profile values.

## 8.3 How uncertainty moves forward in time

If you know P at one time, you can find P later with the **state transition matrix**.

::: term State transition matrix (STM, written Φ)
A 6 × 6 matrix that says: "if the state at time t0 is wrong by this much, the state at time t1 will be wrong by that much." Multiplying turns an error now into an error later.
:::

```
P(t1) = Phi x P(t0) x Phi^T   ( + Q )
```

`UncertaintyPropagator.compute_stm` gets Φ numerically. It nudges each of the six state components a little (5 m for positions, 5 mm/s for velocities), runs the orbit model forward for both the plus and minus nudge, and takes the difference divided by the nudge. This is called a **central difference**.

**Process noise Q** adds uncertainty for forces the model leaves out. It is set to zero in the filter of Chapter 10.

### The orbit model: Cowell + J2

For this short-arc work SANJAYA integrates the equations of motion directly (`propagate_cowell_j2` in `scenario.py`). The method is named after Cowell; it simply adds up all accelerations and steps forward in time.

| Item | Value |
|---|---|
| Forces | Earth's gravity as a point mass plus J2 flattening |
| Constants | μ = 398600.4418 km³/s², equatorial radius 6378.137 km, J2 = 1.08262668e-3 |
| Integrator | SciPy `solve_ivp`, method DOP853 (an eighth-order Runge–Kutta method), tolerances 1e-12 and 1e-14 |

The arc starts from the SGP4 state 30 minutes before TCA and stays close to SGP4: the miss distance differs by 0.017 km (3.396 km against 3.413 km), and positions drift by 0.05 km (object 30802) and 0.17 km (object 33741). Both are far below the assumed uncertainty of several kilometres, which is why using two models is acceptable. The same check shows no change of screening category (Medium in both).

## 8.4 What the simulation shows

{{diagram:covariance_growth}}

Observe three things.

- The **in-track** uncertainty is large from the start (2.2 km) and ends near 7 km after 30 minutes. This is the typical LEO behaviour.
- The **radial** uncertainty grows from 0.5 to 3.5 km.
- The **cross-track** uncertainty barely changes. An orbit plane does not drift in 30 minutes.

How much the profile matters at the time of closest approach (root-sum-square position uncertainty of object 30802 and the uncertainty of the miss distance itself):

| Profile | Position uncertainty at TCA | Miss-distance σ |
|---|---|---|
| tight | 3.55 km | 0.76 km |
| baseline | 7.83 km | 1.56 km |
| conservative | 15.66 km | 3.12 km |

The miss-distance uncertainty scales directly with the assumed profile: **the 3.4 km miss, with a σ of about 1.6 km, is an uncertain prediction**, uncertain *because of our assumptions*.

## 8.5 On screen

{{screen:rt_baseline}}

## 8.6 Files and technologies

| File | What to read |
|---|---|
| `backend/retasking/uncertainty.py` | `COVARIANCE_PROFILES`, `SimulatedCovarianceModel`, `UncertaintyPropagator`, `ric_to_teme_matrix`, `run_covariance_sensitivity_analysis` |
| `backend/retasking/scenario.py` | `propagate_cowell_j2`, `run_no_anomaly_control`, `run_matched_dynamics_no_anomaly_control` |
| `docs/handbook/tools/handbook_evidence.py` | The script that produced the numbers in this chapter |

## 8.7 How it connects

The baseline covariance is the starting uncertainty of the filter (Chapter 10) and of the decision measures (Chapter 11).

::: check Check yourself
1. Why does SANJAYA have to assume a covariance?
2. Which direction grows fastest, and why?
3. What does the state transition matrix do?
4. Why is the SGP4-versus-Cowell difference of 0.017 km acceptable?
:::
