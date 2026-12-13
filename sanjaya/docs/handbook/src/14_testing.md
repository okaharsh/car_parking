# 14. Testing, results and reproducibility

A number in this handbook is only useful if you can produce it again. This chapter explains the automated tests, the evidence scripts and the limits of both.

## 14.1 What it means

::: term Unit test and integration test
A **unit test** checks one small function against a known answer. An **integration test** checks that several parts work together, for example that the HTTP server returns the right answer to a real request.
:::

::: term Seed and reproducibility
A **seed** is the starting number of a random-number generator. The same seed gives the same "random" values every time, so an experiment that uses noise can still be repeated exactly. All SANJAYA experiments are seeded (default 72000).
:::

::: term Monte Carlo
Repeating an experiment many times with different random values, and studying the spread of the results. It shows whether a result is typical or a lucky single case.
:::

## 14.2 The automated tests

The tests live in `tests/`. Python tests run with **pytest**, JavaScript tests with Node's built-in runner.

| Area | Files | What they check |
|---|---|---|
| Ingestion | `test_fetch_omm.py` | Validation, merge by epoch, 403 and two-hour rules |
| Propagation | `test_propagator.py`, `test_orbit_closure.py` | SGP4 results and error handling; a full orbit nearly closes |
| Screening | `test_conjunction.py`, `test_full_catalogue_screening.py` | A fast crossing between samples is not missed; TCA equals a brute-force reference; slow pairs are separated; window-edge flag |
| Detector, filter, policies | `test_milestone1_retasking.py`, `test_milestone2a_anomaly.py`, `test_stage2b_lidar_ekf.py`, `test_stage2c_retasking.py` | Covariance maths, NIS detector, light time and EKF, policy scoring |
| System | `test_stage3a_backend_integration.py`, `test_stage3c_system_validation.py`, `test_live_integration.py` | The HTTP API end to end; budget and mask rules; no double inflation of the covariance |
| Interface | `test_home_and_demo.mjs`, `test_conjunction_panel.mjs`, `test_stage3b_frontend.mjs`, `test_stage5_ux_and_learn.mjs`, `test_ui_consistency.mjs` | Home page, tables, labels, guided demo and Learn content |
| Wording | `test_documented_claims.mjs` | The text shown to users contains no statement that the code or evidence does not support |

The run on 9 December 2026, after the interface fixes, passed **85 Python tests and 34 Node tests**, and the data files were unchanged afterwards (checked by file hash). This handbook did not re-run them.

```
.venv\Scripts\python.exe -m pytest tests
node --test tests/*.mjs
```

::: warn Run tests on a copy
Some tests screen the catalogue or use the server. Run them in a copy of the project, or check the data files afterwards, so that the stored replay is not changed.
:::

## 14.3 Reproducing a number

| To reproduce | Command | Result stored in |
|---|---|---|
| Light-time, EKF, 3D-probability, false-alarm figures | `scripts/generate_evidence.py` | `docs/evidence/evidence_summary.json`, `docs/EXPERIMENTAL_EVIDENCE.md` |
| The ten-step demonstration values | `scripts/run_demo_walkthrough.py` | `docs/evidence/demo_walkthrough_output.json` |
| 200-trial policy comparison | `scripts/policy_robustness.py CASE` | `docs/evidence/policy_robustness.json` |
| Sensitivity table, threshold calibration, growth curves of this handbook | `docs/handbook/tools/handbook_evidence.py` (about one minute) | `docs/handbook/evidence/handbook_evidence.json` |
| The conjunction list | `python -m backend.screening.conjunction --start 2026-12-07T17:00:00Z` | `data/conjunction_events.json` (overwrites it) |

## 14.4 What the tests do not show

- They show that the code does what we intended. They do **not** show that the intention matches reality: all sensor data is simulated.
- There is no test against real conjunction messages or real laser data.
- The selection of the demonstration pair is one example. The results come from one pair and one station.
- Parts of the interface (the visual appearance of the globe) are checked by eye, not automatically.

::: check Check yourself
1. What does a seed make possible?
2. Which test ensures that the screener does not miss a fast crossing between two samples?
3. Which command would you run to regenerate the sensitivity table, and what does it overwrite?
4. Name two things the tests cannot prove.
:::
