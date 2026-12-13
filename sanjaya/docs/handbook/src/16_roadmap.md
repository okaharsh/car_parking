# 16. Missing requirements and roadmap

::: warn Nothing in this chapter has been done
This chapter describes work that is **proposed**. None of it has started. The schedule is the handbook author's estimate based on the size of the existing code. It is not a commitment, and the team has not yet agreed it. [CONFIRM: team size, available days, who will do each item]
:::

The event is on 28 and 29 December 2026, 19 days after this handbook was written (9 December).

## 16.1 What is missing, in order of importance

Judging weights are not known (Chapter 15). The order below follows how directly each gap touches a stated requirement.

1. **An evaluation report.** The brief asks for tracking accuracy, false-alert reduction, anomaly performance and uncertainty. We have pieces of each, but no single reproducible report and no measurement of false-alert reduction.
2. **Radar and optical sensors.** Features 01 and 02 mention more than LiDAR. We have only LiDAR.
3. **Machine learning.** Feature 02 and 03 mention AI/ML. We have none, and we must not claim any.
4. **Collision probability.** Feature 03 asks for risk with uncertainty. We give distance categories only.
5. **Observation association.** Feature 05 mentions it. Today the system is told which object each reading belongs to.
6. **Security and a database.** Feature 06 mentions secure, on-premises operation.
7. **More than one pair.** The experiment works for one pair; the list of 329 events cannot all be investigated.
8. **Space-based LiDAR, real hardware.** No design exists.

## 16.2 Proposed schedule

Estimates are in person-days and are rough.

| Dates | Work | Est. | Acceptance check |
|---|---|---|---|
| 10 to 12 Dec | **Evaluation harness.** Measure tracking error, detection rate against manoeuvre size, and false and missed alerts with and without retasking | 3 | One command regenerates a stored JSON file and a table |
| 12 to 15 Dec | **Simulated optical and radar measurements.** An angle mode already exists in `lidar.py` (`range_and_mount_angles`) but is unused. Radar range and range-rate would be new | 4 to 5 | Jacobian tests; filter error compared for each sensor mix |
| 15 to 17 Dec | **Retasking for any screened pair**, and removing fixed object IDs from labels | 3 to 4 | A second pair runs from screening to comparison |
| 17 to 19 Dec | **Collision probability from the simulated covariance**, clearly labelled as simulated and as a prototype | 2 | Agrees with a Monte Carlo reference |
| 19 to 22 Dec | **One small machine-learning component**, compared with the NIS detector on held-out simulated trials | 3 | Reported even if it does not win |
| 20 to 22 Dec | **Observation association** with a gated assignment method (SciPy) | 2 | Mis-association rate on simulated clutter |
| 22 to 23 Dec | **Token login and an action log** | 1 to 2 | An unauthenticated POST is refused |
| 24 to 27 Dec | **Freeze.** Regenerate evidence, update this handbook, rehearse with the network off | 4 | All tests pass offline |

The total is about 22 to 25 person-days. With three or four people working in parallel, the work fits the 19 days only if the items run side by side and nothing slips.

## 16.3 If time runs short

Items will be dropped in this order: **association first, then machine learning, then login**. The evaluation report, the extra sensors and the retasking for a second pair stay, because they answer the brief most directly. Nothing will be shown as finished until its acceptance check passes.

## 16.4 Risks

| Risk | What we will do |
|---|---|
| New features break the replay | Work on a copy; keep a backup of `data/`; run the full test suite before every change to the stored files |
| Machine learning shows no benefit | Report the comparison honestly |
| A refresh overwrites the replay on the demonstration day | Back up `data/`; the restore command is in `docs/DEMO_GUIDE.md` |
| Time is lost explaining the demo | Rehearse the nine-step guided demo (Chapter 13) |

## 16.5 Not planned before the event

We will **not** attempt, and will say so plainly if asked:

- space-based LiDAR, other than a written design idea;
- connecting to real sensor hardware or real measurements;
- an operational collision probability or collision-avoidance advice;
- deployment at large scale or with real users.

::: check Check yourself
1. Which three items would you drop first, and why in that order?
2. Why must a collision probability, if added, still be labelled as simulated?
3. Which existing code makes the optical step cheaper than the radar step?
4. What is the acceptance check for the login item?
:::
