# SANJAYA — Live Competition Demo & Fallback Execution Guide

## 1. Environment & Launch Procedure

All commands run sequentially from `sanjaya` in PowerShell / Windows Terminal:

```powershell
# Step 1: Verify Python dependencies, OMM catalogue, conjunction events & 3D Earth GLB
.venv\Scripts\python.exe scripts/check_demo_env.py

# Step 2: Restore the replay screening window (a dashboard Refresh overwrites it)
.venv\Scripts\python.exe -m backend.screening.conjunction --start 2026-12-07T17:00:00Z

# Step 3: Launch the SANJAYA Mission-Control HTTP server (foreground)
.\scripts\launch_demo.ps1
```

Open Google Chrome or Microsoft Edge at:
`http://127.0.0.1:8765/frontend/`

---

## 2. Deterministic 10-Step Live Demonstration Sequence

The home page is the satellite catalogue. **Launch Demo** (top right) starts the nine-step guided walkthrough; **Exit Demo** returns to the home page. Refresh is hidden while the demo is on, so the stored replay events are not overwritten from inside it.

1. **Orbital Environment (Operational View):** Show the 3D Earth (the globe draws a sample; the catalogue holds `2120` objects) and the SGP4 predicted badge. In the bundled replay window (`2026-12-07 17:00–21:00 UTC`), Conjunction Watch holds `329` fast crossings; `59` slower pairs are stored separately. State that the window is a replay, not current traffic.
2. **Selected Conjunction & Baseline:** Click **Retasking** in the top navigation bar (or **Intelligent Retasking →** in Conjunction Watch). Point out the `NORAD 30802 ↔ NORAD 33741` encounter (`TCA 2026-12-07 18:53:24 UTC`), SGP4 baseline (`3.396 km`), and Cowell+J2 nominal (`3.410 km`) — both `PROTOTYPE_MEDIUM_ALERT`.
3. **Injected Velocity Change (test stimulus):** Keep the default preset **`Velocity change test: 33741 (+5 m/s I)`** (`seed = 72000`, `trial = 1`, `budget = 6`). Say plainly that both objects are FENGYUN 1C debris and cannot steer; the change tests the detector. The true ΔV (`5 m/s`) is never given to the scheduler. *(Optionally select `No-Change Control (0 m/s)`, click **Reset / Replay Scenario**, then reset back.)*
4. **Stage 2A Anomaly Evidence:** Show that `33741 (Object B)` reports **`ANOMALY FLAGGED`** (`Max Persist NIS 21.62` > `12.144`, trigger `+1140 s`, `Causal Q Prior Applied (1×)`) while `30802 (Object A)` remains **`NOMINAL`**.
5. **Policy Rationale:** Explain what each policy chooses (click **`CATALOGUE_ONLY`** to show execution locks; switch back to **`DECISION_IMPACT`**). The anomaly step used separate simulated position fixes (150 m), not station observations.
   - *"We don't spend sensor time on certainty. We spend it on decisions."*
   - At Slot `0` (`+1530 s`), only `30802` is above Almaty's `15°` elevation mask (`17.24°`).
6. **Almaty Ground Station Visibility:** Click **Execute Next Observation** twice (`Slots 0–1`, observing `30802`). At **Slot `2` (`+1590 s`)**, point out both `30802` (`25.85°`) and `33741` (`18.18°`) become **`ELIGIBLE`**.
7. **Decision-Impact Selection Over Dual Visibility:** Show the Recommendation panel now switching dynamically to **`33741 (Object B)`**: expected entropy reduction of the separation band (scored at the fixed catalogue TCA, not at closest approach) `0.25763 nats` (`Δσ²_miss 13.43 km²`) vastly exceeds `30802` (`0.00001 nats`).
8. **Simulated LiDAR & EKF Uncertainty Reduction:** Click **Execute Next Observation** 4 more times (`Slots 2–5`) and highlight the simulated two-way range residuals (`10 m` σ), Joseph-form **`PSD VERIFIED`**, and Pre → Post bar drops (`Object A Pos RSS 7.830 → 0.753 km`, `Object B 12.852 → 2.749 km`, TCA $\sigma_{\text{miss}}$ `4.998 → 1.546 km`).
9. **Updated Conjunction Screening:** Show the estimate moving from **`PROTOTYPE_MEDIUM_ALERT` (`3.410 km`)** to **`PROTOTYPE_LOW_ALERT` (`22.487 km`, simulated truth `22.618 km`)**. The category bar still gives about `7%` to `MONITOR`, so uncertainty is reduced, not removed.
10. **Four-Policy Comparison:** Click **Compare 8-Trial MC** to contrast `CATALOGUE_ONLY` with the three observing policies. Eight trials cannot rank those three. Over 200 trials, `DECISION_IMPACT` and Round Robin show no measurable difference at this budget.

---

## 3. Offline Recorded Walkthrough Fallback

If a live browser demonstration fails (e.g., network/display failure on venue hardware), run or display the genuine pre-recorded deterministic backend run:

```powershell
.venv\Scripts\python.exe scripts/run_demo_walkthrough.py
```

- Verified recorded JSON output: [demo_walkthrough_output.json](../docs/evidence/demo_walkthrough_output.json)
- Verified desktop & responsive UI captures (preserved in session artifacts): `stage3b_operational.png`, `stage3b_retasking_initial.png`, `stage3b_retasking_post_obs.png`, `stage3b_retasking_mc.png`, `stage3b_responsive.png`.

---

## 4. Troubleshooting

- **Port `8765` in use:** Set `$env:SANJAYA_PORT = "8766"` before running `scripts\launch_demo.ps1`.
- **`Static mode` / API unreachable banner:** Confirm the server was launched via `python -m backend.main` (not opened directly via `file://` or a plain static file server).
- **Offline capability:** All frontend libraries (`three` `0.170.0`, `satellite.js` `6.0.2`), `Inter`/`IBM Plex Mono` webfonts, `earth.glb`, and cached OMM data load locally from `frontend/vendor/` and `data/`, requiring zero external network requests during demonstrations. (Manual CelesTrak/Space-Track catalogue `Refresh` and optional N2YO queries still require internet when explicitly invoked.) If `earth.glb` itself fails to load, the wireframe Earth fallback renders automatically.
