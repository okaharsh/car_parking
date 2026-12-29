# VYOMA workflow presentation

Eleven animated scenes that explain how VYOMA works. It runs offline and needs no installation.

## Run it

Open `index.html` in Chrome or Edge, then press **F** for full screen.

If your browser blocks local files, run this in this folder and open <http://127.0.0.1:8090>:

```powershell
python -m http.server 8090 --bind 127.0.0.1
```

## Controls

| Key | Action |
|---|---|
| Right / Left arrow | Next / previous step, then next / previous scene (clicker keys also work) |
| Space | Pause or resume |
| R | Replay this scene |
| Down arrow | Jump to the end of this scene |
| F | Full screen |
| H | Hide or show the control bar |
| Home / End | First / last scene |

Each step plays, then waits for the right arrow. Click a progress segment to jump to a scene. Add `#5` to the address to open scene 5. In scene 1, point at a dot to see its catalogue number. Scenes 3 and 4 have four stages each and scenes 7 to 9 have three and scene 10 has four, scene 11 three; the right arrow moves through them before going to the next scene, and the Next button is highlighted while a stage is holding.

## Where the numbers come from

| Scene | Source |
|---|---|
| 1, 2 | Stored CelesTrak catalogue, retrieved 9 Dec 2026 13:31 UTC. Orbits are drawn as circles. |
| 3 | Models run for NORAD 30802 and 33741 from 30 minutes before closest approach: `sgp4`, `propagate_cowell_j2` (`anomaly.py`), a gravity-only integration for comparison, and `PhysicsInformedMLCorrector` against its simulated J2–J4 plus drag reference (`ml_correction.py`). The orbit picture is a diagram. |
| 4 | `run_ekf_vs_ukf_comparison()` (`ukf_benchmark.py`): object 33741, radar and optical, 3 trials, errors and first-trial uncertainty series. The curves and bells are a one-number illustration. |
| 5 | Counts: current `data/conjunction_events.json` (2026-12-28). Pairs: stored replay window, 7 Dec 2026: `docs/handbook/src/07_conjunctions.md`. The separation curve uses the real miss distance and speed with straight-line motion. |
| 6–9 | `default_simulated_sensor_network` in `scheduler.py` and the `optical.py`, `lidar.py`, `radar.py` models. Animations are diagrams; the 1,000 km LiDAR range is a worked example. |
| 10 | Default planner output (`plan_phase5_retasking`, mode `CONJUNCTION_AWARE_EIG`, exact search): priorities, 18 options, utility scores and the 6 selected. |
| 11 | `docs/evidence/closed_loop/trials.csv` (2,000 simulated scenarios, 5 km threshold): accuracy, precision, recall and F1 per strategy; "EIG" is `DECISION_IMPACT`. |

Orbit data: CelesTrak. Earth maps: Solar System Scope, CC BY 4.0, resized. Fonts: Inter and IBM Plex Mono, OFL.
