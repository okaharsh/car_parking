# Conjunction Decision Lab — Frontend API Integration Guide

## 1. Existing Backend Endpoints Consumed Today (Verified Read-Only)

| Endpoint | Consumer Module | Purpose & Provenance |
|---|---|---|
| `GET /api/state` | `frontend/js/app.js` -> `ConjunctionLabController.setConjunctionEvents()` | Supplies initial `events.events` list of full-catalogue crossing conjunctions (`PUBLIC` OMM identities/epochs + `PREDICTED` SGP4 TCA, miss distance, relative velocity, and `risk_band`; `Pc unavailable`). |
| `GET /api/conjunctions` | `Dashboard` / Conjunction Watch jump | Filtered/sorted conjunction crossing pairs passed directly into `ConjunctionLabController.selectEvent(event)`. |

No new backend endpoints were invented or added by this frontend workstream.

---

## 2. Closed-Loop Experiment Adapter Contract (`normalizeClosedLoopPayload`)

When a backend endpoint exposes Claude's closed-loop benchmark (see `backend/retasking/closed_loop.py` and `docs/evidence/closed_loop/summary.json`), configure `experimentEndpoint` on `ConjunctionLabController` or pass its JSON response directly to `ConjunctionLabController.setExperimentPayload(payload)`.

`normalizeClosedLoopPayload(rawPayload, { conditionKey, thresholdKm })` supports **both** single-scenario adapter payloads AND Claude's `docs/evidence/closed_loop/summary.json` multi-condition schema (`meta.conditions`, `base.strategies.NONE / RANDOM / ROUND_ROBIN / UNCERTAINTY_ONLY / DECISION_IMPACT / DECISION_IMPACT_PLANE`, `at_5_km` / `at_1_km`, `miss_error_km`, `tca_error_s`, `miss_sigma_km`, `observations`), preserving `Not available` whenever metrics are missing:

```json
{
  "dataOrigin": "EVALUATION",
  "evaluationContext": true,
  "conditionLabel": "Base (Budget 2 · Range-Only LiDAR · Almaty)",
  "alertThresholdKm": 5.0,
  "beforeAfter": {
    "beforeMissKm": 6.18,
    "beforeSigmaKm": 1.95,
    "beforeTcaShiftS": 0.42,
    "afterMissKm": 4.54,
    "afterSigmaKm": 0.48,
    "afterTcaShiftS": 0.06,
    "missErrorBeforeKm": 1.88,
    "missErrorAfterKm": 0.24,
    "uncertaintyReductionPct": 75.4,
    "observationsUsed": 2,
    "observationBudget": 2
  },
  "decisionImpact": {
    "decisionErrorBeforePct": 24.0,
    "decisionErrorAfterPct": 8.5,
    "falseAlertRatePct": 4.5,
    "missedConjunctionRatePct": 4.0,
    "decisionsChangedCorrectly": 19,
    "decisionsChangedWrongly": 2,
    "baselineDecision": "LOW (No Alert)",
    "updatedDecision": "MEDIUM (Alert < 5 km)"
  },
  "strategies": [
    {
      "key": "no_observation",
      "code": "A · CATALOGUE_ONLY",
      "label": "No Observation",
      "decisionErrorPct": 24.0,
      "missErrorKm": 1.88,
      "falseAlertPct": 11.0,
      "missedAlertPct": 13.0,
      "uncertaintyReductionPct": 0.0,
      "obsUsed": 0
    },
    { "key": "random_observation", "...": "..." },
    { "key": "heuristic_observation", "...": "..." },
    { "key": "intelligent_eig", "...": "..." }
  ],
  "researcher": {
    "measurementProvenance": "SIMULATED",
    "sensorUsed": "Simulated LiDAR",
    "estimationMethod": "EKF (Cowell+J2)",
    "seed": 42,
    "trueMissKm": 4.30,
    "trueSource": "SYNTHETIC_TRUTH (EVALUATION ONLY)"
  }
}
```

---

## 3. Provenance & Anti-Leakage Rules Enforced by the UI

1. **Missing Experiment Data (`rawPayload === null`):**
   - Section C and Section D explicitly display `Not available` and `"Awaiting closed-loop experiment backend results"`.
   - Strategy comparison bars and before/after uncertainty ellipses render clean empty states instead of placeholder numbers.
2. **Isolated Layout Sample (`SAMPLE_LAYOUT_PREVIEW`):**
   - Completely isolated in memory behind an explicit `Preview Layout Sample` button.
   - Tagged `dataOrigin: "SAMPLE_LAYOUT_PREVIEW"` with a persistent warning banner (`ISOLATED SAMPLE LAYOUT PREVIEW`).
3. **Evaluation Ground Truth Isolation:**
   - `trueMissKm` and `trueSource` are dropped by `normalizeClosedLoopPayload()` unless `evaluationContext === true`, and `renderEncounterGeometrySvg(..., { showTruth })` only renders the purple `Truth [EVAL]` marker when both `evaluationContext` and user `showTruth` toggle are active. Synthetic truth is never labelled `PUBLIC`.
4. **No Operational `Pc` Claims:**
   - Overview and encounter views explicitly note that `Pc` is unavailable because public OMM elements contain no uncertainty covariance.
