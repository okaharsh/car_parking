# 15. The competition: what was asked, what we delivered

SANJAYA is built for **CodeRed 2026, Track 6, problem statement PS 01 "Space Domain Awareness"**, to be presented on 28 and 29 December 2026 at BMSIT&M, Bengaluru. Teams have 3 to 4 members. [CONFIRM: team name, members, roles and institution]

This chapter is based on the captures of the problem-statement page. Some headings in them are cut off (the titles of features 05 and 06, one line of resources and one deliverable). The names marked * below are our reading, not the official wording. [CONFIRM: full text of the cut-off headings and the judging weights]

Status words: **Done**, **Partial** (something works, something is missing), **Missing**.

## 15.1 Required features

| Asked | What we have | Missing | Status |
|---|---|---|---|
| 01 LiDAR-based object tracking | Simulated two-way laser range, visibility rules and a filter (Chapter 10); uncertainty falls from 7.83 to 0.68 km in the stored check | Ground-based only, one station, one pair; no detection of unknown objects; no space-based LiDAR | Partial |
| 02 AI/ML sensor fusion of LiDAR, radar, optical and catalogues | Catalogue prior plus LiDAR combined in one filter | No radar, no optical, **no machine learning** | Partial (small) |
| 03 Predictive orbital intelligence: close approaches and collision risk with uncertainty | SGP4, Cowell + J2, full-catalogue screening, TCA, simulated covariance, probability of distance bands (Chapters 6 to 8) | No ML; **no collision probability**; uncertainty only for the demonstration pair | Partial |
| 04 Anomaly detection: manoeuvres, deviations, hazardous proximity | Persistent NIS detector with a calibrated threshold; distance categories (Chapters 7, 9) | Demonstration pair only; weak below a few m/s; real manoeuvres never seen | Partial |
| 05* Autonomous surveillance: scheduling, prioritisation, association, explainable alerts | Four policies, ranked candidates with reasons, "why this alert" text (Chapter 11) | The operator clicks each observation; two targets only; **no association** of observations to objects | Partial |
| 06* Command platform: scalable, secure, on-premises, real-time | Local web dashboard, globe, tables, guided demo (Chapters 2, 12, 13) | No login or HTTPS; no database; cached rather than streaming data; one shared session | Partial |

## 15.2 Deliverables

| Asked | Delivered | Missing | Status |
|---|---|---|---|
| SDA prototype: detection, tracking, characterisation, fusion, prediction | Tracking and prediction | Detection of new objects; multi-sensor fusion; characterisation (size, type) beyond a source-group label | Partial |
| Trajectories, close approaches, risk with uncertainty | Trajectories and close approaches; uncertainty for one pair | Risk probability | Partial |
| Command-platform demonstration | Dashboard and guided demo | The offline fallback has not been rehearsed | Done for a demonstration |
| Evaluation report: tracking accuracy, false-alert reduction, anomaly performance, uncertainty | `docs/EXPERIMENTAL_EVIDENCE.md` and JSON files | False-alert reduction against a baseline is not measured as such; no detection-rate table in the project's own evidence (this handbook's Chapter 9 table is a first version) | Partial |

## 15.3 Success criteria and constraints

| Item | Position today | Status |
|---|---|---|
| Tracking accuracy | Against simulated truth only; one pair | Partial |
| Prediction quality | TCA checked against a brute-force reference; not compared with real conjunction messages | Partial |
| Early anomaly detection | A 5 m/s change is flagged about 14 minutes after it happens | Partial |
| Reduction of false alerts compared with a baseline | Not measured | Missing |
| Realistic LiDAR, radar and optical observations | LiDAR only | Partial |
| Indigenous and on-premises | Our own code on open-source libraries; runs on one laptop; the internet is needed only to refresh data | Done (libraries stated honestly) |
| Secure and scalable | Local binding only | Missing |
| Autonomous yet explainable | Explainable; autonomy limited | Partial |
| Physics-informed models reporting uncertainty | Physics yes; the uncertainty is simulated | Partial |
| Optional: catalogue federation; constellation-scale monitoring | Space-Track and N2YO are optional; 2120 objects screened in 4.76 s | Partial (small) |

## 15.4 Work beyond what the brief asks

This is our own reading of the brief, not an official category.

| Extra work | Why it matters |
|---|---|
| Paired comparison of four tasking policies, including ties and losses | Shows honestly when the method helps and when it does not |
| Two-way light time; Joseph-form filter with positive-semidefinite checks | More realistic measurement; numerically safe filter |
| Calibrated detector threshold with confidence intervals; strict separation between detector and scheduler | Results that can be defended |
| Four separate times (retrieval, epoch, propagation, screening) and source chips | Prevents mistaking predictions for observations |
| Learn mode and a nine-step guided demo | Onboarding for new readers and for judges |
| Static-file fallback when the API is unavailable | The page can still be viewed |
| Tests that check the wording shown to users | The interface does not claim more than the code does |

## 15.5 Honest limits

- All sensor data, the station, the starting uncertainty and the manoeuvre are **simulated**. The real part is the public orbital-element catalogue.
- The catalogue is mostly debris (Chapter 5).
- Stale elements (about one third of the catalogue at screening time) limit the screening.
- There is one demonstration pair, one station and one scenario.
- There is no machine learning, no collision probability, no radar, no optical sensor, no association, no security layer.
- Decision Impact is not shown to beat Round Robin at six observations; detecting a 5 m/s change takes about 14 minutes.

::: check Check yourself
1. Which requirement is the weakest, and why?
2. What real data does SANJAYA use, and what is simulated?
3. Why is "no collision probability" a deliberate limit?
4. Name three features that the brief lists and that SANJAYA does not have.
:::
