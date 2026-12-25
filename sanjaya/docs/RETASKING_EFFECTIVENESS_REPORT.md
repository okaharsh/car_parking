# Retasking effectiveness

SIMULATED results from [the benchmark](CONJUNCTION_DECISION_BENCHMARK.md).
D is the existing `DECISION_IMPACT` scheduler, unchanged.

## Estimation and resources, pooled medians

| Strategy | Position error km | Miss-distance error km | TCA error s | Miss sigma km | Observations |
|---|---|---|---|---|---|
| A none | 7.74 | 2.37 | 0.419 | 4.34 | 0 |
| B random | 3.24 | 1.19 | 0.197 | 2.01 | 1.96 |
| C round robin | 2.05 | 0.80 | 0.096 | 1.26 | 1.96 |
| D intelligent (EIG) | 2.04 | 0.81 | 0.091 | 1.26 | 1.96 |

Mean information gain (encounter-plane covariance): 0, 1.34, 2.04, 2.00 nats.

## Why D matches round robin

With two objects and one station, the only choice is which object to look at
next. Alternating already does the sensible thing: each object needs observing.
D produced a result identical to round robin in 63% of scenarios. It also cannot
choose *when* to observe; every strategy spends its budget at the first visible
slots. There is very little for an information criterion to optimise.

## One difference worth following up (found after the run)

D trades error types. Against round robin, pooled:

| | Missed alerts | False alerts |
|---|---|---|
| D minus C | -2.4 [-3.9, -0.9] | +1.2 [+0.5, +2.0] |
| D minus C, budget 1 | -13.5 [-21.6, -5.4] | +7.9 [+3.9, +12.7] |

Total error is unchanged. If a missed approach costs more than a false alert,
D would be preferable, but that cost ratio was not fixed in advance and this was
not a planned comparison. Treat it as a hypothesis for a new run with new seeds,
not as support for D.

## Where retasking does not help

| Condition | What happens (5 km) |
|---|---|
| Station 30 degrees away | 0.6 observations on average; all observing strategies identical; no clear gain over none |
| Filter covariance 3x too optimistic | Missed alerts fall from 63 to 32, false alerts rise from 8 to 26; D 29.0% against none 35.5%, not distinguishable |
| True miss near the threshold | A third of decisions wrong for every strategy |
| 1 km threshold | No measurable benefit; too few close cases |
| Individual scenarios | D changed 350 decisions correctly and 97 wrongly against none |

## Does intelligent selection save observations?

No. At one observation D is 19.5% wrong, the same as round robin. Random with
four observations (6.0%) beats D with two (10.5%). Budget matters far more than
the selection rule.

| Wrong decisions % | 1 obs | 2 obs | 4 obs |
|---|---|---|---|
| B random | 23.0 | 17.0 | 6.0 |
| C round robin | 19.5 | 11.0 | 3.0 |
| D intelligent | 19.5 | 10.5 | 3.5 |

## What improves decisions more than the selection rule

- **More observations:** 2 to 4 cuts error from about 11% to 3%.
- **Angles as well as range:** 11% to 2-3% for C and D at two observations.
- **A station that can see the pass:** 24.5% to about 11%.

## Problems found in the existing code and evidence

1. **Fixed after the benchmark:** `policy.py` and `service.py` reported the
   separation at a fixed epoch as miss distance. The corrected comparisons are in
   `EXPERIMENTAL_EVIDENCE.md`. This benchmark computed closest approach itself,
   so its numbers are unaffected.
2. The EIG scorer uses the same quantity. The diagnostic variant that projects
   into the encounter plane (D') did **not** do better (15.3% against 15.0%), so
   this is not why D fails to beat round robin.
3. A slot is offered only when the simulated truth is visible. (True when these runs were made; scheduling now uses the estimate only.)

## What would test the claim properly

A problem where scheduling is a real choice: several conjunctions competing for
limited sensor time, sensors with different costs and visibility, and freedom to
choose the observation time. That needs its own pre-registered experiment. The
multi-sensor planner on the unmerged `claude/fusion-engine` branch was not
evaluated here.
