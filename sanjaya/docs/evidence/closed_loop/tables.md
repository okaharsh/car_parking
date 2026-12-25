# Generated tables (SIMULATED results)

## Decisions, base

| Strategy | Missed % (95% CI), 5 km | False alerts % (95% CI), 5 km | Error %, 5 km | Error %, 1 km | Changed right / wrong |
|---|---|---|---|---|---|
| A none | 51.4 (40-62) | 13.5 (9-21) | 27.5 | 6.0 | +0 / -0 |
| B random | 28.4 (19-40) | 10.3 (6-17) | 17.0 | 6.0 | +37 / -16 |
| C round robin | 10.8 (6-20) | 11.1 (7-18) | 11.0 | 5.0 | +42 / -9 |
| D intelligent (EIG) | 9.5 (5-18) | 11.1 (7-18) | 10.5 | 5.0 | +43 / -9 |
| C2 uncertainty only | 10.8 (6-20) | 10.3 (6-17) | 10.5 | 5.0 | +42 / -8 |
| D' encounter plane | 10.8 (6-20) | 10.3 (6-17) | 10.5 | 5.0 | +42 / -8 |

## Estimation and resources, base

| Strategy | Miss error km (median / mean) | TCA error s (median) | Position error km (median) | Miss sigma km (median) | Information gain nats | Observations |
|---|---|---|---|---|---|---|
| A none | 2.25 / 3.21 | 0.397 | 7.32 | 4.31 | 0.00 | 0.00 |
| B random | 1.06 / 1.61 | 0.148 | 2.18 | 1.38 | 1.50 | 2.00 |
| C round robin | 0.68 / 0.84 | 0.035 | 1.46 | 1.11 | 2.41 | 2.00 |
| D intelligent (EIG) | 0.72 / 0.89 | 0.035 | 1.47 | 1.11 | 2.34 | 2.00 |
| C2 uncertainty only | 0.70 / 0.84 | 0.035 | 1.46 | 1.11 | 2.41 | 2.00 |
| D' encounter plane | 0.70 / 0.86 | 0.037 | 1.48 | 1.11 | 2.30 | 2.00 |

## Decisions, pooled

| Strategy | Missed % (95% CI), 5 km | False alerts % (95% CI), 5 km | Error %, 5 km | Error %, 1 km | Changed right / wrong |
|---|---|---|---|---|---|
| A none | 53.9 (50-57) | 12.2 (11-14) | 27.7 | 5.9 | +0 / -0 |
| B random | 33.1 (30-37) | 10.8 (9-13) | 19.1 | 5.5 | +286 / -114 |
| C round robin | 22.2 (19-25) | 11.0 (9-13) | 15.2 | 4.9 | +342 / -92 |
| D intelligent (EIG) | 19.7 (17-23) | 12.2 (11-14) | 15.0 | 4.9 | +350 / -97 |
| C2 uncertainty only | 22.6 (20-26) | 11.2 (10-13) | 15.4 | 5.1 | +337 / -92 |
| D' encounter plane | 22.2 (19-25) | 11.3 (10-13) | 15.3 | 5.0 | +338 / -92 |

## Estimation and resources, pooled

| Strategy | Miss error km (median / mean) | TCA error s (median) | Position error km (median) | Miss sigma km (median) | Information gain nats | Observations |
|---|---|---|---|---|---|---|
| A none | 2.37 / 4.18 | 0.419 | 7.74 | 4.34 | 0.00 | 0.00 |
| B random | 1.19 / 2.29 | 0.197 | 3.24 | 2.01 | 1.34 | 1.96 |
| C round robin | 0.80 / 1.50 | 0.096 | 2.05 | 1.26 | 2.04 | 1.96 |
| D intelligent (EIG) | 0.81 / 1.41 | 0.091 | 2.04 | 1.26 | 2.00 | 1.96 |
| C2 uncertainty only | 0.79 / 1.48 | 0.092 | 2.05 | 1.24 | 2.04 | 1.96 |
| D' encounter plane | 0.80 / 1.50 | 0.095 | 2.09 | 1.26 | 2.00 | 1.96 |

## Decision error % at 5 km by condition

| Condition | A none | B random | C round robin | D intelligent (EIG) |
|---|---|---|---|---|
| base | 27.5 | 17.0 | 11.0 | 10.5 |
| budget_1 | 27.5 | 23.0 | 19.5 | 19.5 |
| budget_4 | 27.5 | 6.0 | 3.0 | 3.5 |
| tight_covariance | 13.0 | 7.5 | 6.5 | 6.5 |
| conservative_covariance | 35.5 | 26.5 | 18.5 | 18.5 |
| error_3x_assumed | 35.5 | 31.5 | 28.5 | 29.0 |
| station_12deg | 27.5 | 19.5 | 16.5 | 16.5 |
| station_30deg | 27.5 | 24.5 | 24.5 | 24.5 |
| half_lost | 27.5 | 21.5 | 21.5 | 18.5 |
| range_and_angles | 27.5 | 13.5 | 2.0 | 3.0 |
| pooled | 27.7 | 19.1 | 15.2 | 15.0 |
| pooled_easy | 20.0 | 9.8 | 6.2 | 5.7 |
| pooled_difficult | 42.8 | 37.5 | 32.8 | 33.4 |

## D minus baseline, decision error, percentage points (95% CI)

Negative favours D.

| Condition | vs A | vs B | vs C | vs C2 |
|---|---|---|---|---|
| base | -17.0 [-24.0, -10.5] | -6.5 [-11.0, -2.0] | -0.5 [-1.5, +0.0] | +0.0 [-1.5, +1.5] |
| budget_1 | -8.0 [-14.5, -1.5] | -3.5 [-8.0, +1.0] | +0.0 [-4.5, +4.5] | -3.5 [-8.0, +1.0] |
| budget_4 | -24.0 [-30.5, -17.5] | -2.5 [-5.5, +0.5] | +0.5 [+0.0, +1.5] | +1.0 [+0.0, +2.5] |
| tight_covariance | -6.5 [-11.0, -2.0] | -1.0 [-4.0, +2.0] | +0.0 [-1.5, +1.5] | +0.0 [+0.0, +0.0] |
| conservative_covariance | -17.0 [-24.5, -9.5] | -8.0 [-13.5, -2.5] | +0.0 [+0.0, +0.0] | +0.5 [+0.0, +1.5] |
| error_3x_assumed | -6.5 [-14.0, +1.0] | -2.5 [-8.5, +3.5] | +0.5 [+0.0, +1.5] | +0.5 [+0.0, +1.5] |
| station_12deg | -11.0 [-17.5, -4.5] | -3.0 [-7.0, +1.0] | +0.0 [+0.0, +0.0] | +0.0 [+0.0, +0.0] |
| station_30deg | -3.0 [-7.0, +0.5] | +0.0 [+0.0, +0.0] | +0.0 [+0.0, +0.0] | +0.0 [+0.0, +0.0] |
| half_lost | -9.0 [-15.0, -3.5] | -3.0 [-7.5, +1.5] | -3.0 [-7.0, +1.0] | -1.5 [-6.0, +3.0] |
| range_and_angles | -24.5 [-31.5, -18.0] | -10.5 [-15.0, -6.5] | +1.0 [-1.0, +3.0] | -1.0 [-3.5, +1.5] |
| pooled | -12.7 [-17.5, -8.0] | -4.0 [-6.5, -1.6] | -0.1 [-0.9, +0.6] | -0.4 [-1.2, +0.4] |
| pooled_easy | -14.3 [-19.1, -9.5] | -4.1 [-6.4, -2.0] | -0.5 [-1.1, +0.1] | -0.6 [-1.4, +0.2] |
| pooled_difficult | -9.4 [-19.3, +0.9] | -4.0 [-9.9, +1.9] | +0.6 [-1.3, +2.5] | +0.0 [-1.9, +2.1] |

## D minus baseline, by kind of error, percentage points (post hoc)

| Condition | Baseline | Missed alerts | False alerts |
|---|---|---|---|
| pooled | A none | -34.2 [-42.3, -25.8] | +0.0 [-4.4, +4.5] |
| pooled | B random | -13.4 [-18.6, -8.6] | +1.4 [-0.6, +3.7] |
| pooled | C round robin | -2.4 [-3.9, -0.9] | +1.2 [+0.5, +2.0] |
| pooled | C2 uncertainty only | -2.8 [-4.7, -1.2] | +1.0 [+0.3, +1.9] |
| base | A none | -41.9 [-52.7, -29.7] | -2.4 [-9.5, +4.0] |
| base | B random | -18.9 [-29.7, -9.5] | +0.8 [-3.2, +4.8] |
| base | C round robin | -1.4 [-4.1, +0.0] | +0.0 [+0.0, +0.0] |
| base | C2 uncertainty only | -1.4 [-4.1, +0.0] | +0.8 [+0.0, +2.4] |
| budget_1 | A none | -28.4 [-41.9, -14.9] | +4.0 [-1.6, +10.3] |
| budget_1 | B random | -18.9 [-28.4, -10.8] | +5.6 [+1.6, +10.3] |
| budget_1 | C round robin | -13.5 [-21.6, -5.4] | +7.9 [+3.9, +12.7] |
| budget_1 | C2 uncertainty only | -16.2 [-27.0, -6.8] | +4.0 [+0.8, +7.9] |

## Decision error % at 5 km by geometry

| Pair (NORAD) | Relative speed km/s | A none | B random | C round robin | D intelligent (EIG) |
|---|---|---|---|---|---|
| 30666-31294 | 1.0 | 24.8 | 19.6 | 12.0 | 12.0 |
| 48775-55829 | 3.8 | 29.6 | 12.8 | 11.2 | 8.8 |
| 49091-51634 | 5.6 | 36.8 | 32.4 | 20.8 | 20.4 |
| 38493-54658 | 9.0 | 33.2 | 19.6 | 18.8 | 18.8 |
| 30247-30677 | 12.9 | 30.8 | 17.2 | 17.6 | 18.0 |
| 30707-31384 | 14.3 | 27.6 | 21.6 | 16.4 | 16.0 |
| 31250-31372 | 14.6 | 16.8 | 15.6 | 10.4 | 11.6 |
| 30984-34926 | 15.1 | 21.6 | 13.6 | 14.0 | 14.4 |
