# Conjunction decision benchmark: results

All truth, measurements and outcomes are **SIMULATED**. No collision probability
is computed or implied. Design: [CLOSED_LOOP_EXPERIMENT_DESIGN.md](CLOSED_LOOP_EXPERIMENT_DESIGN.md).
Full tables: [evidence/closed_loop/tables.md](evidence/closed_loop/tables.md).

## Reproduce

```powershell
python scripts/closed_loop_experiment.py --seeds 25 --workers 8
```

```powershell
python scripts/closed_loop_report.py
```

8 geometries x 25 seeds (1000-1024) x 10 conditions = 2,000 scenarios, each run
by every strategy from the same truth, estimate and measurement noise.

## Data classes

| Class | Contents |
|---|---|
| PUBLIC | Stored OMM elements behind the eight encounter geometries |
| PREDICTED | SGP4 states at TCA, filter estimates, screening output |
| SIMULATED | Truth orbits, covariance, station, sensor noise, dropouts |
| EVALUATION | Every metric below; only the evaluation code reads truth |

## Decisions at a 5 km alert threshold, pooled

| Strategy | Missed % of close | False alerts % of far | Wrong decisions % |
|---|---|---|---|
| A no observation | 53.9 | 12.2 | 27.7 |
| B random | 33.1 | 10.8 | 19.1 |
| C round robin | 22.2 | 11.0 | 15.2 |
| D intelligent (EIG) | 19.7 | 12.2 | 15.0 |

![Wrong decisions by condition](evidence/closed_loop/decision_error.svg)

## Paired differences, D minus baseline (percentage points, 95% interval)

| | vs A | vs B | vs C | vs uncertainty only |
|---|---|---|---|---|
| Base condition | -17.0 [-24.0, -10.5] | -6.5 [-11.0, -2.0] | -0.5 [-1.5, +0.0] | +0.0 [-1.5, +1.5] |
| Pooled | -12.7 [-17.5, -8.0] | -4.0 [-6.5, -1.6] | -0.1 [-0.9, +0.6] | -0.4 [-1.2, +0.4] |

## Answers

1. **Better than no observation?** Yes at 5 km, almost entirely by missing fewer
   close approaches (53.9% to 19.7%). False alerts did not fall (12.2% both).
2. **Better than random?** Yes, by about 4 points pooled, 6.5 in the base case.
3. **Better than a simple heuristic?** **No.** Round robin and uncertainty-only
   are within one point, and their intervals include zero. D and round robin
   reach the same decision in 97.6% of scenarios.
4. **Are decisions better, not only RMSE?** Observing improves decisions.
   Choosing observations by EIG does not improve them over alternating.
5. **Where does it fail?** See the
   [effectiveness report](RETASKING_EFFECTIVENESS_REPORT.md).
6. **Does this support the central claim?** **No.** The criterion fixed before
   the run (lower error than A, B and C, interval excluding zero) is not met.
   The evidence supports "more observations improve simulated screening
   decisions", not "intelligent retasking does".

At the 1 km threshold no comparison is distinguishable from zero, including
against no observation (pooled -1.0 [-3.0, +0.9]). Only 5% of scenarios are
closer than 1 km, so this test has little power.

## Easy and difficult scenarios

Difficult means a true miss within 2 km of the 5 km threshold. This split was
added with the analysis and was not in the pre-run design. Wrong decisions, A / B
/ C / D: easy 20.0 / 9.8 / 6.2 / 5.7; difficult 42.8 / 37.5 / 32.8 / 33.4. Near the
threshold a third of decisions are still wrong with every strategy, and D is not
distinguishably better than doing nothing (-9.4 [-19.3, +0.9]).

## Limitations

- Eight geometries from one catalogue snapshot. Intervals resample 200
  geometry-seed pairs and do not cover other geometries.
- Miss distances are placed uniformly on 0-12 km. Real conjunctions are mostly
  far apart, so these rates are not operational false-alert or missed rates.
- Truth and filter use the same force model (Cowell+J2). Real model error would
  make every strategy worse.
- Except in `error_3x_assumed`, the filter knows the true error covariance.
- One LiDAR station, one 30 minute window, nine slots, no slew or queue limits.
  The station sits under the encounter, so both objects are usually visible
  together. In the older reference scenario, where they are not, both informed
  schedulers beat round robin at four observations (98 and 100 against 63 of
  100), though D still does not beat uncertainty-only.
- The pooled figures weight the ten conditions equally, an arbitrary mix, and
  include `station_30deg`, where the strategies cannot differ.
- About 200 intervals were computed with no multiple-comparison correction.
- The Wilson intervals in the full tables treat trials as independent.
- A zero-width interval means no or very few differing scenarios, not certainty.
