# Closed-loop benchmark validation

SIMULATED throughout; no collision probability. Self-review: the author of the
benchmark ran this validation. No algorithm or strategy was changed or tuned.

## What was run

| Run | Seeds | Size | Runtime (8 workers) |
|---|---|---|---|
| Closed loop, reproduction | 1000-1024 | 2,000 scenarios x 6 strategies | 294 s |
| Closed loop, **new** | 5000-5049 | 4,000 x 6 | 1383 s |
| Reference pair, reproduction | 70000, 72000, 74000, 91000 | 700 x 5 | \ 577 s for |
| Reference pair, **new** | 81000-84000 | 800 x 5 | / both |

```powershell
python scripts/closed_loop_experiment.py --first-seed 5000 --seeds 50 --workers 8 --out docs/evidence/validation/closed_loop_seeds_5000
```

```powershell
python scripts/validation_runs.py --workers 8
```

Results: [evidence/validation/](evidence/validation/). Historical evidence was not
overwritten.

**Reproduction: exact** for every committed count, mean and row.

## Closed loop on new seeds, pooled (4,000 scenarios, 5 km)

| Strategy | Detected / 1660 close | Missed | False alerts / 2340 | Wrong % | Miss error km (med.) | TCA error s (med.) | Position RMSE km | Miss sigma km (med.) | Observations |
|---|---|---|---|---|---|---|---|---|---|
| None | 789 | 871 | 226 | 27.4 | 2.34 | 0.410 | 8.85 | 4.43 | 0 |
| Random | 1123 | 537 | 185 | 18.1 | 1.22 | 0.197 | 5.21 | 2.00 | 1.96 |
| Round robin | 1281 | 379 | 150 | 13.2 | 0.78 | 0.097 | 3.22 | 1.23 | 1.96 |
| Uncertainty only | 1281 | 379 | 154 | 13.3 | 0.79 | 0.095 | 3.19 | 1.22 | 1.96 |
| Intelligent EIG | 1311 | 349 | 168 | 12.9 | 0.76 | 0.098 | 3.10 | 1.23 | 1.96 |

*Corrected: the EIG wrong rate read 13.3% until now; it is (349 + 168) / 4000 =
12.9%. See the post-audit validation fixes.*

Median miss-sigma reduction against no observation: about 72% for the three
informed strategies and 55% for random (ratio of pooled medians).

EIG minus baseline, wrong decisions, percentage points (95% interval):

| vs | Original seeds | New seeds |
|---|---|---|
| None | -12.7 [-17.5, -8.0] | -14.5 [-17.5, -11.6] |
| Random | -4.0 [-6.5, -1.6] | -5.1 [-6.8, -3.4] |
| Round robin | -0.1 [-0.9, +0.6] | -0.3 [-0.9, +0.3] |
| Uncertainty only | -0.4 [-1.2, +0.4] | -0.4 [-1.0, +0.1] |

**The conclusion holds on independent seeds.** At 1 km, with twice the scenarios,
EIG now beats none (-2.0 [-3.3, -0.8]) and random, still not the simple rules.

## Reference pair, all five strategies

Band-correct trials.

| Case | Set | n | None | Random | Round robin | Uncertainty | EIG | EIG vs uncertainty, p |
|---|---|---|---|---|---|---|---|---|
| Change, b6, 72000 | old | 200 | 0 | 179 | 200 | 200 | 199 | 1.0 |
| Change, b6, 91000 | old | 200 | 2 | 171 | 198 | 197 | 197 | 1.0 |
| No change, b6, 70000 | old | 200 | 98 | 179 | 182 | 184 | 185 | 1.0 |
| Change, b4, 74000 | old | 100 | 0 | 75 | 63 | 100 | 98 | 0.50 |
| Change, b6, 81000 | new | 200 | 0 | 180 | 200 | 199 | 198 | 1.0 |
| Change, b6, 82000 | new | 200 | 0 | 176 | 200 | 200 | 199 | 1.0 |
| No change, b6, 83000 | new | 200 | 101 | 182 | 183 | 186 | 180 | 0.11 |
| Change, b4, 84000 | new | 200 | 1 | 129 | 128 | 199 | 196 | 0.25 |

At 95% (Wilson), 200/200 means at least 98.1%. Per-case intervals, false alerts,
TCA error, RMSE and sigma reduction are in `reference_pair_summary.json`.

True close-approach detection (5 km) is only tested by the no-change cases:

| Case | Close | None | Random | Round robin | Uncertainty | EIG |
|---|---|---|---|---|---|---|
| 70000 detected / false alerts | 98 | 98 / 102 | 89 / 12 | 90 / 10 | 93 / 11 | 92 / 9 |
| 83000 detected / false alerts | 101 | 101 / 99 | 93 / 10 | 96 / 12 | 95 / 8 | 95 / 14 |

"No observation" detects everything only because it alerts on everything.

## After the truth-gate fix

Scheduling now uses the estimate only. Tasking an object that is in fact below the
mask returns nothing and still costs an observation. Everything above was run
**before** this change; all runs were repeated after it.

| Run | Change |
|---|---|
| Reference pair, 7,500 rows | Every count identical; distances differ by at most 0.13 mm |
| Closed loop, original seeds | 4 rows of 12,000, one scenario; no decision changed |
| Closed loop, new seeds | 44 rows of 24,000, 14 scenarios |

New seeds, pooled wrong decisions at 5 km:

| Strategy | Before | After |
|---|---|---|
| Random | 18.05% | 18.07% |
| Uncertainty only | 13.33% | 13.45% |
| Intelligent EIG | 12.93% | 13.03% |

So the truth gate had flattered the observing strategies by about 0.1 points. EIG
minus uncertainty-only moves from -0.4 [-0.95, +0.12] to -0.43 [-0.97, +0.10] and
EIG minus round robin from -0.3 [-0.85, +0.27] to -0.2 [-0.80, +0.43].
**No conclusion changes.** Updated summaries are in
[evidence/validation/after_truth_gate_fix/](evidence/validation/after_truth_gate_fix/);
the earlier evidence is kept as it was.

## Statistical limitations

- 8 closed-loop geometries and 1 reference encounter. Seeds add precision, not
  geometric coverage.
- Constructed miss distances: rates are not operational rates.
- Truth and filter share the force model; filter covariance is correct except in
  one condition.
- No multiple-comparison correction across several hundred intervals and 32 tests.
  Isolated marginal results (for example EIG against uncertainty-only at budget 1
  on new seeds, -3.8 [-6.8, -1.0]) should not be quoted alone.
- Not executed: full Python and Node suites, browser QA.

## Tests

`136 passed, 5 xfailed` in 247 s; command in
the earlier review.
