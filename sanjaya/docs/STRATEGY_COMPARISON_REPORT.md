# Strategy comparison

SIMULATED. Details: [validation](CLOSED_LOOP_BENCHMARK_VALIDATION.md).

## Verdict

| Claim | Status |
|---|---|
| Observing improves screening decisions | **Supported**, and replicated on new seeds |
| Informed selection beats random | **Supported** |
| Intelligent EIG beats round robin in general | **Not supported** |
| Intelligent EIG beats uncertainty-only | **Not supported** |
| Round robin can fail badly when visibility is staggered | Supported, on one encounter |

## Why EIG does not consistently beat uncertainty-only

1. **The choice is tiny.** At most two candidates per slot. The two rules pick the
   same object in 67% of two-candidate decisions, and end in the same 5 km
   decision in about 97% of scenarios.
2. **The score is often flat.** In 47% of those decisions the information gain is
   essentially zero for both, so a variance tie-break decides.
3. **Little to gain by choosing the object.** On base closed-loop scenarios the
   best fixed two-slot order is wrong 11.5% of the time, the level the informed
   strategies already reach (10.5-11%). The worst order is wrong 23%, which is
   what a rule must avoid.
4. **Neither chooses when to observe.** Both spend the budget at the first visible
   slots.
5. **Objective mismatch is not the explanation found.** Scoring in the encounter
   plane changed 21% of choices and did not improve decisions.

A hindsight oracle (best order per scenario, using the truth) is wrong only 4% of
the time. That is **not** evidence a better scheduler exists: it can exploit the
particular noise draw, which no real rule can see.

## Where round robin differs

Reference pair, budget 4. Object B comes into view at the third slot, with
inflated covariance after the simulated impulse. Uncertainty-only and EIG give it
the last two observations (A, A, B, B); round robin goes back to A (A, A, B, A),
so B gets one range measurement.

| Band-correct | Round robin | Uncertainty | EIG |
|---|---|---|---|
| seed 74000, n=100 | 63 | 100 | 98 |
| seed 84000, n=200 | 128 | 199 | 196 |

This supports **informed scheduling**, and the simplest informed rule is enough.

## A replicated trade-off with no net gain

The committed report noted, after the fact, that EIG misses fewer close
approaches and raises more false alerts than round robin. New seeds confirm it:

| EIG minus round robin, points | Missed | False alerts |
|---|---|---|
| Original, pooled | -2.4 [-3.9, -0.9] | +1.2 [+0.5, +2.0] |
| New, pooled | -1.8 [-2.9, -0.8] | +0.8 [+0.2, +1.4] |
| New, budget 1 | -10.2 [-15.7, -4.8] | +3.9 [+1.3, +6.8] |

Total wrong decisions are unchanged. It would favour EIG only if a missed
approach is declared more costly than a false alert, a choice to make and record
before any further run.

## Negative results

- On seed 83000 (no change) EIG has the fewest band-correct trials of the three
  informed rules (180, against 183 and 186); not significant.
- With the station 30 degrees away all observing strategies are identical.
- Near the 5 km threshold (new seeds) 23% of decisions stay wrong for the
  informed strategies, 29% for random and 38% with no observation.

## What to say

> In simulation, follow-up observations clearly improve conjunction screening
> decisions. SANJAYA's information-gain scheduler has not been shown to do better
> than choosing the more uncertain object.
