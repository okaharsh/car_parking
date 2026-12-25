# Closed-loop conjunction decision experiment: design

Written before the benchmark was run. Baseline: `autopilot/integration` at
`877175d`; branch `claude/closed-loop`.

## Question

Does intelligent sensor retasking improve conjunction **screening decisions**,
not only state-estimation error?

## Architecture audit

| Need | Existing component | Finding |
|---|---|---|
| Screening, TCA | `screening/conjunction.py`, `scenario.refine_tca_precise` | Reused for re-screening. |
| Propagation | SGP4 (`conjunction.py`), Cowell+J2 (`scenario.py`) | Cowell+J2 reused for truth and filter. |
| Measurements | `lidar.py` | Reused. The only sensor on integration. |
| Estimation | EKF inside `policy._evaluate_policy_on_trial` | Reused. A UKF exists only on the unmerged `claude/fusion-engine` and is not used. |
| Retasking | `policy.score_retasking_candidates` | `DECISION_IMPACT` is the expected-information-gain (EIG) scheduler over four miss-distance bands. |
| Truth | `policy.build_paired_retasking_trial`, `anomaly.simulate_truth_with_impulse` | One scenario only; see below. |
| Benchmarks | `run_retasking_monte_carlo`, `scripts/policy_robustness.py` | One encounter, one station. |

### Defects found that affect this question

1. **The existing benchmark does not measure miss distance.** It compares the two
   objects at one fixed epoch (anchor + 1800 s). At about 15 km/s, a TCA shift of
   one second adds 15 km. On five paired trials of the reference pair, the
   reported "true miss" was 20.0, 3.1, 15.1, 7.0 and 15.2 km where the actual
   closest approach was 4.3, 3.0, 7.4, 5.0 and 5.7 km. The classification and
   miss-error figures in `EXPERIMENTAL_EVIDENCE.md` rest on that quantity.
2. **The EIG scorer uses the same quantity**, so it gains information about
   along-track timing as much as about miss distance.
3. An observation is only offered when the simulated truth is visible, a small
   leak of truth into scheduling.

This experiment does not change existing results. It measures closest approach
properly and evaluates the existing scheduler **unchanged** as strategy D.

### What D can and cannot choose

Each 30 s slot, a scheduler picks which of the two objects to observe. No
existing policy chooses *when* to observe: all of them observe at the first
eligible slots until the budget is spent.

## Missing scientific prerequisites

| Missing | Consequence | How it is handled |
|---|---|---|
| Public covariance | No operational uncertainty, no collision probability | SIMULATED covariance profiles; decisions are miss-distance thresholds; no Pc anywhere |
| Precise ephemerides | No real truth | SIMULATED truth |
| Labelled real conjunction outcomes | No real false-alert rate | Rates are properties of the simulated population |
| Sensor performance data | Noise is assumed | Stated assumptions |

## Experiment

**Geometries.** Eight stored crossing events spread evenly over relative speed
give the encounter geometry (PUBLIC elements, PREDICTED states at TCA).

**Truth (SIMULATED).** At TCA object A takes its SGP4 state. Object B is placed
`m` km from A, perpendicular to the relative velocity, with its own velocity, so
`m` is the true miss distance; `m` is uniform on 0-12 km. Both are integrated
back 30 min with Cowell+J2.

**Catalogue estimate.** Truth at the start plus a Gaussian error drawn from the
assumed covariance (or a multiple of it, in the mismatch condition). The
screening and scheduling code sees only this estimate and the measurements.

**Observations.** LiDAR at a SIMULATED station placed under the encounter (or
offset from it), nine slots from 270 s to 30 s before TCA.

**Re-screening.** Final states are propagated and closest approach is refined
with the existing bounded minimisation.

**Strategies.** A no observation (`CATALOGUE_ONLY`); B random object each slot;
C `ROUND_ROBIN` (and `UNCERTAINTY_ONLY` as a second heuristic); D
`DECISION_IMPACT`. A diagnostic variant, D', is D with its separation projected
into the encounter plane. D' is not one of the four and does not replace D.

**Conditions** (one factor changed from the base case at a time): base (baseline
covariance, budget 2, station under the encounter, no dropouts, range only);
budget 1; budget 4; tight and conservative covariance; true error 3x the assumed;
station 12 and 30 degrees away; half of observations lost; range plus angles.

Every strategy gets the same truth, estimate and measurement noise per trial.
Geometries and seeds repeat across conditions.

## Metrics and success criterion

**Primary:** screening decision error rate (missed plus false alerts) at a 5 km
alert threshold. The threshold equals the existing medium-alert band edge and is
not an operational standard.

**Secondary:** the same at 1 km; miss-distance and TCA error; missed and false
alert rates; position error; miss-distance sigma; information gain; observations
used; decisions changed correctly and wrongly relative to no observation.

**Criterion, fixed now:** the central claim is supported only if D has a lower
decision error than A, B and C, with a paired 95% bootstrap interval excluding
zero, in the base condition and pooled over conditions. Beating A alone supports
"observing helps", not "intelligent retasking helps".
