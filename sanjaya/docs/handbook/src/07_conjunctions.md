# 7. Conjunction screening

This chapter explains how SANJAYA searches 2120 orbits for pairs of objects that come close, and what the Conjunction Watch screen shows.

## 7.1 What it means

::: term Conjunction
Two space objects predicted to pass close to each other. It does not mean a collision. Most conjunctions end with the objects passing safely.
:::

::: term TCA (Time of Closest Approach)
The instant when the distance between the two objects is smallest.
:::

::: term Miss distance
The distance between the two objects at TCA.
:::

::: term Relative velocity
The speed of one object as seen from the other. In low Earth orbit it can reach 15 km/s, about 50 times faster than a passenger jet. At that speed two objects can cross each other's path in a fraction of a second.
:::

::: term Screening
A fast first pass over *all* pairs that discards the clearly safe ones. Checking every pair at every instant (*brute force*) is too slow: 2120 objects make about 2.2 million pairs.
:::

All results in this chapter are [PREDICTED] from public elements. There is no measurement of any pair.

## 7.2 How we implemented it

The screener is `screen_full_catalogue` in `backend/screening/conjunction.py`. Its settings for the stored run were:

| Setting | Value |
|---|---|
| Window | 4 hours, starting 17:00 UTC on 7 December 2026 |
| Time step | 10 seconds |
| Miss-distance threshold | 10 km |
| Slow/fast boundary | relative speed 1 km/s |

{{diagram:screening_funnel}}

**Step 1: positions for everybody.** The `sgp4` library's `SatrecArray` calculates all objects at all 1441 time steps in one vectorised call. *Vectorised* means the loop runs inside fast compiled code instead of Python. Objects for which SGP4 returns an error are dropped and listed in the metadata.

**Step 2: neighbours only.** At each time step a **k-d tree** (`scipy.spatial.cKDTree`) is built from all positions. A k-d tree is a data structure that answers "which points lie within distance r of each other?" without comparing every pair. The radius must be large enough that no real encounter is missed. Two objects can approach each other at up to twice the fastest object's speed, and a step lasts 10 s, so the radius is

```
search radius = threshold + 2 x max_speed x step + buffer
              = 10 + 2 x 8 x 10 + 2 = 172 km     (8 km/s is the minimum speed assumed)
```

**Step 3: cheap tests.** For each neighbouring pair two quick filters follow.

- A **radius-shell test**: objects whose orbit radii differ by more than 12 km can never meet.
- A **straight-line estimate**: assume the pair moves in straight lines during the step, find the closest point of that line, and discard the pair if it is more than 12 km away.

519 distinct pairs survived, producing 576 time intervals to study.

**Step 4: find the real minimum.** Sampling every 10 seconds is not enough. Two objects closing at 15 km/s move 150 km relative to each other between samples, so the minimum falls between them.

{{diagram:tca_sampling}}

`_refine_interval_tca_precise` therefore searches the interval with a bounded one-dimensional minimiser (`scipy.optimize.minimize_scalar`). It minimises the squared separation, measured in seconds from the interval start, to a tolerance of 1e-6 s. Sample times and TCA are kept in separate variables so that large Julian-date numbers do not lose precision. If the minimum is 10 km or less and the relative speed there is at least 1 km/s, the pair becomes an event. Where one pair has several candidate intervals, the best is kept.

**Slow pairs.** A pair with relative speed below 1 km/s is probably two objects flying together (a docked vehicle, or fragments on almost the same orbit). They are refined once per pair and kept in a separate list (59 pairs). They are *not* shown as alerts. Speed alone cannot prove that they are harmless, and the file says so.

### Screening categories

`risk_band` sorts events by miss distance only:

| Category | Miss distance | Events in the stored run |
|---|---|---|
| High | under 1 km | 3 |
| Medium | 1 to under 5 km | 80 |
| Low | 5 to under 25 km (the screener keeps nothing above 10 km, so here 5 to 10 km) | 246 |
| Monitor | 25 km and above | never appears with a 10 km threshold |

::: warn A category is not a probability
These are labels for a distance. SANJAYA does **not** compute a collision probability (Pc). That needs the uncertainty of both positions, and public OMM data has none. The file states `"collision_probability": "unavailable: OMM data provides no covariance"`.
:::

## 7.3 The stored result

The file `data/conjunction_events.json` was generated on 8 December 2026 at 19:37 UTC for the window 7 December 17:00 to 21:00 UTC.

| Quantity | Value |
|---|---|
| Objects screened | 2120 |
| Candidate pairs / intervals refined | 519 / 576 |
| Fast events | 329 |
| Slow pairs | 59 |
| Run time | 4.76 seconds |
| Age of the oldest element set at the window start | 714 hours (about 30 days) |

The closest events:

| Pair (NORAD) | TCA (UTC) | Miss | Relative speed | Category |
|---|---|---|---|---|
| 30809 and 33775 | 20:19:17 | 0.461 km | 14.94 km/s | High |
| 35159 and 46441 | 17:54:46 | 0.524 km | 12.53 km/s | High |
| 30524 and 38143 | 19:04:39 | 0.620 km | 12.85 km/s | High |
| 30327 and 31901 | 17:38:31 | 1.175 km | 7.40 km/s | Medium |
| **30802 and 33741 (demonstration pair)** | 18:53:24 | 3.396 km | 14.65 km/s | Medium (rank 34) |

::: warn Read these with care
At the time of closest approach the elements behind the top event are 14.4 and 7.6 hours old. The second event, however, uses elements 36.7 and 117.9 hours old, and some events involve elements nearly 30 days old, where the true miss distance could differ by kilometres. Each event records these ages in `input_data_age_hours`. Also, one event (NORAD 29855 and 38022) has its minimum exactly on the window edge, so the real closest approach may lie outside the window. The interface flags this.
:::

## 7.4 On screen

{{screen:conjunctions}}

Clicking a row opens the alert details and draws both objects and their orbits on the globe.

{{screen:alert}}

The demonstration pair is the only one with a button to open the sensor experiment.

{{screen:alertdemo}}

::: warn A wording mismatch in the interface
For a "Low" event the box *Why this alert triggered* says the pair is "inside the 25 km screening radius". The screener's actual threshold is 10 km, so Low events here are in fact 5 to 10 km. The text comes from older settings in `frontend/js/dashboard.js`. We record it here rather than silently changing it. [CONFIRM: whether the team wants this text corrected before the competition]
:::

## 7.5 Files and technologies

| File | What to read |
|---|---|
| `backend/screening/conjunction.py` | `screen_full_catalogue`, `_refine_interval_tca_precise`, `_build_event_payload`, `risk_band` |
| `backend/retasking/scenario.py` | `fast_screen_catalogue` (a second, 25 km screener used to choose the demonstration scenario) |
| `data/conjunction_events.json` | The stored result |
| `frontend/js/dashboard.js` | `describeScreeningScope`, `selectEvent`, `describeEventContext` |
| `tests/test_conjunction.py`, `tests/test_full_catalogue_screening.py` | Automated checks |

Technologies: NumPy, SciPy (`cKDTree`, `minimize_scalar`) and `sgp4`. The same screener can be run from the command line (it overwrites the stored file by default):

```
.venv\Scripts\python.exe -m backend.screening.conjunction --start 2026-12-07T17:00:00Z
```

## 7.6 How it connects

The server repeats this screening after every refresh (Chapter 5). One of the 329 events, the pair 30802 and 33741, starts the sensor experiment (Chapter 8).

::: check Check yourself
1. Why can a screener not simply compare distances at 10-second samples?
2. What does the k-d tree save, and what does the 172 km radius guarantee?
3. Why does SANJAYA show "High", "Medium" and "Low" but no probability?
4. Why are slow pairs listed separately?
:::
