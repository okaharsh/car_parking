# SANJAYA — Scientific Methodology, Assumptions & Limitations

## 1. Orbital Propagation & Conjunction Baseline Reconciliation

- **Screening Engine ([conjunction.py](file:///d:/SANJAYA/backend/screening/conjunction.py)):** Screens every pair in the catalogue over a 4-hour window: vectorized SGP4 at 10 s steps, a k-d tree neighbour search, radius-range and straight-line relative-motion rejection, then bounded one-dimensional minimization of separation for TCA. Events within 10 km are kept. Pairs below 1 km/s relative speed at TCA are stored separately (`co_flying_events`); they include docked and formation-flying objects, but speed alone cannot separate those from a genuine slow approach. A minimum on the window boundary is flagged `tca_at_window_edge`. A 1 s brute-force comparison on the bundled catalogue and replay window found the same 329 fast and 59 slow pairs; that checks this one snapshot, not every geometry.
- **Local Integrator ([scenario.py](file:///d:/SANJAYA/backend/retasking/scenario.py)):** Phase 2 uncertainty, anomaly detection, EKF, and policy evaluation use a Cowell two-body + $J_2$ propagator (SciPy `DOP853`) around the 30-minute encounter window (`t_anchor = t_TCA - 30 min` to `t_TCA`).
- **Explicit Baseline Separation:** On the canonical `NORAD 30802 / 33741` encounter (`TCA 2026-12-07T18:53:24.010770Z`):
  - **SGP4 screening miss distance:** `3.396009 km` (`PROTOTYPE_MEDIUM_ALERT`) — *predicted from OMM elements, not live sensor observations*.
  - **Cowell+J2 nominal miss distance:** `3.412569 km` (`PROTOTYPE_MEDIUM_ALERT`), static offset `0.016560 km` from SGP4 drag/higher-harmonic truncation.
  - Both baselines are stored and exposed explicitly so no policy improvement claims conflate dynamics model mismatch with sensor information gain.

---

## 2. Simulated Covariance & Stage 2A Causal Anomaly Detection

- **Simulated Baseline Covariance ([uncertainty.py](file:///d:/SANJAYA/backend/retasking/uncertainty.py)):** Because OMM feeds contain zero uncertainty tensors, Phase 2 defines configurable RIC uncertainty profiles scaled gently by OMM element age (`tight`, `baseline`, `conservative`) mapped to TEME via instantaneous RIC-to-TEME orthogonal transforms.
- **Persistent NIS Detector ([anomaly.py](file:///d:/SANJAYA/backend/retasking/anomaly.py)):** Over a causal pre-pass arc (`0..1500 s` at `60 s` cadence, 26 epochs), residuals form $3$-DOF Normalized Innovation Squared ($\text{NIS}_k = \nu_k^\top S_k^{-1} \nu_k$). Detection requires **3 consecutive** exceedances.
- **Detector input (SIMULATED position fixes):** The residuals come from independent simulated 3D position fixes in TEME (150 m 1-sigma per axis) for both objects at every epoch. No sensor in the model produces them: they ignore Almaty visibility and elevation limits, cost nothing from the observation budget, and are not fed to the EKF. Detection results therefore assume a tracking source that SANJAYA does not model.
- **Terminology:** Both replay objects are FENGYUN 1C debris, which cannot manoeuvre. The injected velocity change is a test stimulus. Code identifiers such as `manoeuvre_object` and `PERSISTENT_MANOEUVRE` are kept for compatibility.
- **Window-Level Autocorrelation Calibration:** Sequential NIS values exhibit strong serial correlation ($\text{lag-1} \approx 0.62$ on the 30-minute window and $0.57$ on the 25-minute pre-retask arc), inflating single-epoch $\chi^2_{3,0.99} = 11.3449$ window false alarms above 1%.
  - **30-minute window calibrated threshold:** `13.145249`
  - **25-minute pre-retask window (`0..1500 s`) calibrated threshold:** `12.144259`
- **Strict Causal Separation:** Only (`anomaly_flagged`, `trigger_offset_seconds`, `max_persistent_nis_pre`) leave the pre-pass detector. When flagged, a continuous-time manoeuvre uncertainty prior (`ManoeuvreUncertaintyConfig`: $\sigma_{\Delta v, \text{RIC}} = (3, 5, 3)\text{ m/s}$ integrated over deterministic quadrature knots in `[0, t_trig]`) is injected **at most once** into the flagged object's covariance matrix.

---

## 3. Stage 2B Simulated Almaty LiDAR & Joseph-Form EKF

- **Ground Station & Frame Model ([frames.py](file:///d:/SANJAYA/backend/retasking/frames.py)):** Simulated Almaty Tien Shan site (`43.222° N, 76.851° E, 1.30 km`, `15.0°` elevation mask). TEME rotates to Earth-fixed PEF via `sgp4.propagation.gstime(UTC)`.
- **Two-Way Light-Time Measurement ([lidar.py](file:///d:/SANJAYA/backend/retasking/lidar.py)):** Fixed-point iterative solver computes uplink ($\tau_{\text{up}}$) and downlink ($\tau_{\text{down}}$) Earth rotation and target bounce displacement referenced to transmit (`timestamp_ref="tx"`), giving effective range $\rho = \frac{c}{2}(\tau_{\text{up}} + \tau_{\text{down}})$ alongside analytical 6D TEME Jacobians verified against central finite differences.
- **Noise Configuration:** Primary mode is two-way `range_only` with configurable simulated `10 m` ($\sigma_r = 0.01\text{ km}$) range noise — explicitly documented as a configurable simulation parameter, not empirical uncooperative debris laser ranging precision.
- **Joseph-Form EKF ([ekf.py](file:///d:/SANJAYA/backend/retasking/ekf.py)):** Supports explicit `"zero"` process noise baseline and unit-consistent `"cwna_ric"` continuous white-noise acceleration without ad-hoc inflation. Updates use symmetrized Joseph covariance $P^+ = (I - K H) P^- (I - K H)^\top + K R K^\top$ verified PSD (`min_eigenvalue >= -1e-12`).

---

## 4. Stage 2C 3D Decision-Impact Sensor Retasking

Let $C \in \{\text{HIGH\_ALERT } (<1\text{ km}),\; \text{MEDIUM\_ALERT } (1\text{–}5\text{ km}),\; \text{LOW\_ALERT } (5\text{–}25\text{ km}),\; \text{MONITOR } (>25\text{ km})\}$ be the screening category of the 3D relative miss distance $\|\Delta \mathbf{r}_{\text{TCA}}\|_2$.

1. **Why 3D Rao-Blackwellized Sobol Beats 1D Folded Normal:** A 1D projection onto mean miss direction $\hat{u}$ collapses perpendicular covariance eigenvalues, producing up to `0.386` category-probability error at the `1 km` threshold under anisotropic geometry. Computing exact conditional 1D Gaussian CDF slices along principal eigenvector axis $e_1$ over orthogonal 2D deterministic midpoint-shifted Sobol points ($2^{10} = 1024$ points) matches 50,000-sample 3D Monte Carlo within `<= 0.0020` across all boundaries.
2. **Expected Classification Information Gain:**
   $$\text{Score}_i = H_{\text{3D}}(C_{\text{pre}}) - \mathbb{E}_z\big[H_{\text{3D}}(C_{\text{post}} \mid z_i)\big]$$
   where posterior mean shifts $\Delta \mathbf{r}_{\text{TCA}}(z_i)$ and reduced covariance $P_{\text{rel,post}}$ are evaluated over deterministic $15$-node Gauss-Hermite innovation quadrature with pre-marginalized prior mixture $p_{\text{mix}} = \sum_q w_q p_{\text{post}}(z_q)$ guaranteeing non-negative mutual information up to numerical tolerance.

---

## 5. Scientific Assumptions & Known Limitations

1. **No Real Operational Covariance or Sensor Measurements:** Prior OMM elements lack covariance; Stage 2A residuals, baseline uncertainties, and Almaty LiDAR measurements are synthetic.
2. **No Valid Collision Probability ($P_c$):** Screening categories classify point/anisotropic miss-distance intervals for relative triage only and are **not** hard-body conjunction probability integrals.
3. **Simplified Earth Orientation Parameters (EOP):** `TEME -> PEF` uses UTC-evaluated GMST, omitting UT1-UTC ($\pm 0.9\text{ s}$, ~`418 m` equatorial shift against true ITRF), polar motion (~`10 m`), IAU-2006 nutation/precession, and atmospheric tropospheric refraction delay; internally consistent between truth generation and EKF prediction within the simulation.
4. **Simplified Force Model in Filter:** Cowell+J2 omits atmospheric drag, solar radiation pressure, lunisolar third-body gravity, and Earth zonal/tesseral harmonics beyond $J_2$ over the 30-minute tactical arc.
5. **Single-Station Visibility Bounds:** Almaty pass geometry limits simultaneous visibility to slots `2–8` (`1590–1770 s`); during single-object visibility windows (`slots 0–1`, `object_a` only), any active scheduler faces an identical feasible action set.
6. **Policy comparison is narrow:** one encounter, one station, simulated data. `DECISION_IMPACT` is not shown to be better than Round Robin at six observations.
7. **Element age:** the bundled catalogue includes element sets up to about 30 days old at the replay window; SGP4 error grows with age and no uncertainty is available for it.
8. **No Autonomous Collision Avoidance:** SANJAYA informs ground-sensor tasking only; it generates no manoeuvre execution plans or avoidance burns.
