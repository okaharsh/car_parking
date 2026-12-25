// Educational "Learn SANJAYA" content module.
// Strictly documents actual implemented modules, inputs, outputs, and scientific boundaries.

export const LEARN_MODULES = [
  {
    id: "overview",
    badge: "01 · PROBLEM",
    title: "Project Overview & Problem Statement",
    simple:
      "Spacecraft face crowded orbits, while ground sensors can only track a fraction of objects at once. Public orbital catalogues carry no uncertainty estimates and cannot immediately reflect an unexpected orbit change. SANJAYA explores how to spend limited sensor time on observations that help decide how close a predicted approach really is.",
    technical:
      "SANJAYA pairs catalogue SGP4 screening with causal residual anomaly monitoring and 3D information-theoretic observation scheduling: H_3D(C_pre) - E_z[H_3D(C_post | z)]. Rather than spending limited pass slots minimizing isotropic trace everywhere, sensor retasking targets observations that reduce conjunction classification ambiguity.",
    does: "Unifies 3D SGP4 visualization, close-approach screening, simulated detection of unexplained velocity changes, simulated LiDAR EKF updates, and observation scheduling.",
    why: "Ground tracking time and visibility windows over stations like Almaty are tightly constrained, so the choice of which object to observe can matter, especially when very few observations are available.",
    how: "Propagates public OMM data for global situational awareness, then runs a causal simulation pipeline (Stage 2A -> 2B -> 2C) on a representative crossing pair (NORAD 30802 / 33741).",
    inputs: "Cached CelesTrak OMM catalogue records (data/omm_catalogue.json) and user-selected simulation parameters.",
    outputs: "Interactive 3D Earth situational view, conjunction alerts, and before/after 3D screening reassessment.",
    connectsTo: "Feeds directly into the End-to-End Workflow & Reference Frames layer.",
  },
  {
    id: "end-to-end-flow",
    badge: "02 · END-TO-END FLOW",
    title: "End-to-End Workflow & Reference Frames",
    simple:
      "SANJAYA connects orbital propagation, close-approach alerts, anomaly monitoring, ground-station visibility, sensor selection, Kalman filtering, and 3D reassessment into one continuous loop — translating between sky coordinates (TEME) and Earth coordinates (ECEF/SEZ).",
    technical:
      "Public OMM elements propagate in the True Equator Mean Equinox (TEME) frame, transform via Greenwich Mean Sidereal Time (GMST) into WGS-84 ECEF and topocentric South-East-Zenith (SEZ) frames at Almaty (`backend/retasking/frames.py`), and return 6D state/covariance updates in TEME (`backend/retasking/service.py`).",
    does: "Links every computational module in strict causal sequence from cached OMM ingestion to post-observation 3D screening.",
    why: "Separating causal predictions from simulation ground truth guarantees the sensor scheduler never cheats using the hidden injected delta-V.",
    how: "Executes a stateful pipeline (`RetaskingWorkflowService`) exposed by the Python standard-library HTTP server in backend/main.py.",
    inputs: "Cached CelesTrak OMM catalogue, selected conjunction pair (30802 / 33741), and active policy selection.",
    outputs: "Synchronized state snapshots covering baseline, Stage 2A, Stage 2B visibility/LiDAR, Joseph EKF, and 3D reassessment.",
    connectsTo: "Orchestrates Modules 03 through 11 cleanly end-to-end.",
  },
  {
    id: "ingestion",
    badge: "03 · INGESTION",
    title: "Data Ingestion & Orbital Propagation",
    simple:
      "SANJAYA reads cached satellite orbital element files (OMMs), respects CelesTrak's 2-hour refresh policy so it never hammers public servers, and calculates where every object is right now in 3D Earth space.",
    technical:
      "backend/ingestion/fetch_omm.py validates and deduplicates OMM JSON records, enforcing a 7,200 s minimum refresh interval. backend/orbital/propagator.py and frontend/js/orbit_math.js initialize sgp4 Satrec objects to evaluate TEME Cartesian position (km) and velocity (km/s) at current UTC. The retasking simulation separately uses a Cowell two-body + J2 integrator (SciPy DOP853) in backend/retasking/scenario.py.",
    does: "Loads the cached catalogue (2,120 objects in the bundled snapshot), classifies OMM epoch freshness (FRESH / AGING / STALE / CAT), and propagates TEME states.",
    why: "Orbital elements drift as drag and gravity act over time; continuous propagation keeps markers aligned with current UTC while explicitly disclosing stale epochs.",
    how: "Dual SGP4 propagation (Python sgp4 on backend; vendored satellite.js in browser) plus GMST Earth rotation alignment.",
    inputs: "OMM fields (MEAN_MOTION, ECCENTRICITY, INCLINATION, RA_OF_ASC_NODE, ARG_OF_PERICENTER, MEAN_ANOMALY, EPOCH).",
    outputs: "Time-stamped 6D TEME state vectors [x, y, z, vx, vy, vz] and freshness metadata.",
    connectsTo: "Supplies propagated trajectories to Object Catalogue, 3D Globe, and Conjunction Screening.",
  },
  {
    id: "catalogue",
    badge: "04 · CATALOGUE",
    title: "Object Catalogue & Freshness Tracking",
    simple:
      "The Object Catalogue lets operators search, filter, and inspect every tracked satellite, debris fragment, and unclassified object, showing how recent each object's orbital elements really are.",
    technical:
      "frontend/js/dashboard.js and frontend/js/orbit_math.js separate provider retrieval timestamps from individual OMM element epochs. Objects never get falsely labelled LIVE simply because local SGP4 propagation executed.",
    does: "Filters catalogue records by category (All, Satellite, Debris, Unclassified) and NORAD/name search, displaying Keplerian parameters and TEME vectors.",
    why: "Operators must verify element age before trusting orbital geometry, especially for older debris fragments.",
    how: "Computes semi-major axis altitude, orbital period, and freshness tier purely from verified record fields and SGP4 output.",
    inputs: "Catalogue JSON records and live propagated state cache.",
    outputs: "Filtered object list, individual orbital elements, and highlighted 3D trajectory arcs on the Earth globe.",
    connectsTo: "Feeds tracked pairs into Conjunction Screening.",
  },
  {
    id: "screening",
    badge: "05 · SCREENING",
    title: "Conjunction Screening",
    simple:
      "Conjunction Screening checks every pair of objects in the loaded catalogue over a 4-hour window, finds the Time of Closest Approach (TCA) for pairs that come within 10 km, and assigns a colour-coded distance label.",
    technical:
      "backend/screening/conjunction.py propagates the catalogue with vectorized SGP4 at 10 s steps, finds neighbouring pairs with a k-d tree, discards pairs whose radius ranges or straight-line relative motion cannot come close, then refines TCA with bounded one-dimensional minimization. Fast crossings are listed; pairs below 1 km/s relative speed (docked, formation-flying or slow approaches) are stored separately. Bands: <1 km High, 1-5 km Medium, 5-25 km Low. A closest point on the window boundary is flagged.",
    does: "Identifies close encounters, refines TCA UTC and minimum separation (km), and calculates relative crossing velocity (km/s).",
    why: "Coarse time steps alone can jump past high-speed crossings, so each candidate interval is refined.",
    how: "Uses bounded minimization of SGP4 separation. No covariance is available from OMM data, so no collision probability is calculated.",
    inputs: "SGP4-propagated catalogue states across the screening window.",
    outputs: "Conjunction list (`data/conjunction_events.json`) for one stated window. The bundled file is a replay window starting 2026-12-07 17:00 UTC, chosen to cover the NORAD 30802 / 33741 encounter (~3.396 km SGP4, ~3.410 km Cowell+J2). A refresh screens from the current time, where that pair need not appear.",
    connectsTo: "Supplies baseline conjunction encounters and TCA targets to Stage 2A Anomaly Detection.",
  },
  {
    id: "anomaly",
    badge: "06 · ANOMALY (SIMULATED)",
    title: "Stage 2A Causal Anomaly Detection",
    simple:
      "Before close approach, if an object's velocity changes unexpectedly, new position fixes stop matching its predicted orbit. SANJAYA watches the normalized residuals (NIS) and flags an unexplained velocity change only after 3 elevated readings in a row. In the demo both objects are debris, so the change is a test stimulus, not something the debris did.",
    technical:
      "backend/retasking/anomaly.py evaluates 3-DOF Normalized Innovation Squared (NIS = nu^T S^-1 nu) across the 0-1500 s pre-retask arc at 60 s cadence. Because sequential residuals exhibit ~0.57-0.62 lag-1 autocorrelation, single-epoch chi-square thresholds inflate false alarms; SANJAYA uses Monte Carlo window-calibrated thresholds (12.144 for the 25-min pre-pass arc).",
    does: "Detects persistent departures from the predicted orbit without access to the hidden simulation delta-V.",
    why: "A naive single-epoch detector reacts to isolated sensor outliers or underestimates correlated false-alarm rates over a multi-step window.",
    how: "Requires 3 consecutive NIS exceedances above 12.144; when triggered, exposes only (anomaly_flagged, trigger_offset_seconds, max_persistent_nis_pre) and inflates the flagged object's covariance once.",
    inputs: "Nominal Cowell+J2 predictions, simulated baseline covariance, and separate SIMULATED 3D position fixes in TEME (150 m 1-sigma, every 60 s over 0-1500 s, both objects). These position fixes are not station observations: they ignore Almaty visibility, use no observation budget, and are not fed to the EKF.",
    outputs: "Causal anomaly flag, trigger offset time, and one-time extra covariance Q_anom.",
    connectsTo: "Passes inflated causal state uncertainty and detector status into Ground Visibility & Policy Scoring.",
  },
  {
    id: "lidar",
    badge: "07 · LIDAR (SIMULATED)",
    title: "Stage 2B Simulated Almaty LiDAR Observation",
    simple:
      "A ground laser-ranging station in Almaty cannot look through Earth and respects a 15-degree horizon mask. When an object rises into view, SANJAYA simulates a range measurement accounting for the finite speed of light while Earth rotates.",
    technical:
      "backend/retasking/frames.py handles WGS-84 geodetic coordinates and GMST TEME<->ECEF<->SEZ topocentric transformations for Almaty (43.222 deg N, 76.851 deg E, 1.30 km). backend/retasking/lidar.py solves two-way uplink/downlink light-time geometry iteratively (~40.5 m max tx-referenced difference over instantaneous range) with configurable 10 m 1-sigma simulated noise.",
    does: "Determines real-time line-of-sight eligibility and generates noisy simulated two-way range measurements with analytical 6D TEME Jacobians.",
    why: "A real ground sensor only observes objects above its local elevation mask, and finite light-time shifts must match filter measurement predictions.",
    how: "Evaluates topocentric elevation >= 15 deg at each pass slot (1530-1770 s at 30 s cadence) and solves fixed-point bounce timestamps.",
    inputs: "Causal or truth 6D TEME states, UTC slot timestamps, and SimulatedLidarConfig.",
    outputs: "Visibility eligibility metadata, simulated range measurement z_meas (km), predicted measurement h(x-), and 1x6 Jacobian H.",
    connectsTo: "Supplies measurement vectors and Jacobians to the Joseph-Form EKF and Policy Evaluator.",
  },
  {
    id: "ekf",
    badge: "08 · EKF",
    title: "Joseph-Form EKF & Uncertainty Reduction",
    simple:
      "Each new simulated range observation pulls the estimated satellite position closer to reality and shrinks the uncertainty bubble around it, keeping mathematical covariance matrices valid and stable.",
    technical:
      "backend/retasking/ekf.py propagates 6x6 covariances via central-difference Cowell+J2 state transition matrices (with zero or CWNA-RIC process noise) and executes Joseph-form updates: P+ = (I - K H) P- (I - K H)^T + K R K^T followed by symmetrization and eigenvalue PSD verification.",
    does: "Assimilates simulated two-way LiDAR measurements to update 6D orbit state and covariance, then propagates posterior state/covariance to TCA.",
    why: "Standard covariance subtraction (I - K H) P can lose symmetry or positive semidefiniteness under finite floating-point precision; Joseph form guarantees PSD stability.",
    how: "Computes Kalman gain K, innovation nu, single-step NIS, and updates object state and 6x6 covariance in TEME.",
    inputs: "Predicted 6D state/covariance, simulated measurement z_meas, noise R, and measurement Jacobian H.",
    outputs: "Updated posterior state, PSD-verified 6x6 covariance, innovation NIS, and reduced TCA position/miss-axis uncertainty.",
    connectsTo: "Feeds updated uncertainty back into Policy Scoring (next slot) and Final Conjunction Reassessment.",
  },
  {
    id: "retasking",
    badge: "09 · RETASKING",
    title: "Stage 2C Intelligent Sensor Retasking & Four Policies",
    simple:
      "When two objects are visible overhead at the same time, the sensor can only point at one. Round Robin alternates, Uncertainty Only picks the larger position spread, and DECISION_IMPACT picks the observation expected to reduce doubt about the screening category the most. In tests so far it has not been shown to beat Round Robin when six observations are available.",
    technical:
      "backend/retasking/policy.py compares four policies on identical paired trials: CATALOGUE_ONLY (0 obs), ROUND_ROBIN (alternating eligible targets), UNCERTAINTY_ONLY (max Tr(P_pos)), and DECISION_IMPACT (maximizing 3D classification mutual information H_3D(C_pre) - E_z[H_3D(C_post | z)] over 15-node Gauss-Hermite innovation quadrature).",
    does: "Scores eligible targets using counterfactual Kalman updates propagated to TCA and recommends the highest-value observation.",
    why: "Uncertainty that does not affect the distance band can dominate raw trace; the entropy score looks only at the band of separation at the fixed catalogue TCA, not at closest approach, and chooses which object to observe, not when. Whether that helps depends on the geometry and the observation budget.",
    how: "Propagates hypothetical posterior covariance + mean shifts for each Gauss-Hermite quadrature node and evaluates 3D Rao-Blackwellized Sobol risk-band distributions.",
    inputs: "Current causal 6D states/covariances for both objects, eligible visible targets, station geometry, and time-to-TCA.",
    outputs: "Selected target, plain-English decision rationale, EIG scores (mi_score_nats), and policy benchmark metrics.",
    connectsTo: "Controls which object receives Stage 2B Simulated LiDAR observation and closes the loop to Conjunction Reassessment.",
  },
  {
    id: "reassessment",
    badge: "10 · REASSESSMENT",
    title: "Final Conjunction Reassessment & Decision Shift",
    simple:
      "After each observation, SANJAYA re-evaluates the predicted separation at TCA alongside the probability spread across the four risk bands, showing directly whether new tracking changed the alert level.",
    technical:
      "backend/retasking/service.py and backend/retasking/policy.py compute Rao-Blackwellized 2^10-point deterministic midpoint-shifted Sobol 3D Gaussian integrals over boundaries (<1 km, 1-5 km, 5-25 km, >25 km), avoiding up to 0.386 boundary probability error observed in legacy 1D folded-normal approximations.",
    does: "Compares Before vs After miss distance estimate, TCA miss-axis sigma, category probabilities, Shannon entropy, and risk band.",
    why: "Shows how follow-up measurements change the estimate (for example, one seeded replay moves from 3.410 km Medium to 22.487 km Low).",
    how: "Integrates the exact 1D conditional Gaussian slice along the dominant relative position covariance eigenvector across 1,024 Sobol samples in orthogonal 2D planes.",
    inputs: "Pre-observation and post-observation TCA relative miss vector and 3x3 relative position covariance.",
    outputs: "Before/After stacked 3D category probabilities, estimated risk band shift, and 4-policy benchmark summary.",
    connectsTo: "Closes the interactive decision-support loop in Conjunction Watch and Retasking Mission Control.",
  },
  {
    id: "limitations",
    badge: "11 · BOUNDARIES",
    title: "Scientific Assumptions & Explicit Limitations",
    simple:
      "SANJAYA is an educational and research decision-support prototype. Its orbital visuals predict from public catalogue elements, while anomaly detection and laser ranging use controlled simulated data — never claiming live sensor tracking or collision probability.",
    technical:
      "Key modeling boundaries: (1) Prior covariances, the Stage 2A position fixes (150 m, not station observations), the injected velocity changes, and the Stage 2B Almaty range observations (10 m configurable sigma) are SIMULATED; (2) TEME->PEF rotates by UTC-evaluated GMST omitting IERS UT1-UTC (~418 m equatorial offset vs ITRF), polar motion, and tropospheric delay; (3) Cowell+J2 omits atmospheric drag and third-body gravity over short arcs; (4) Risk bands are screening distance intervals, NOT valid collision probability (Pc), and no autonomous avoidance burns are generated.",
    does: "Documents exact model assumptions so decision-makers understand provenance and research scope.",
    why: "Preventing misinterpretation of prototype screening bands as operational Pc is an essential aerospace safety discipline.",
    how: "Embeds explicit simulation_label='SIMULATED', collision_probability_valid=false, and autonomous_collision_avoidance=false invariants across backend APIs and UI panels.",
    inputs: "Codebase invariants verified in Stage 3C system validation.",
    outputs: "Transparent provenance banners and disclaimers across every operational and simulated view.",
    connectsTo: "Guides operational interpretation across all tabs.",
  },
];

export function renderLearnView(container) {
  if (!container) return;

  const cardsHtml = LEARN_MODULES.map((m) => `
    <article class="learn-card" id="learn-${m.id}">
      <div class="learn-card-head">
        <span class="rt-badge ok">${m.badge}</span>
        <h3>${m.title}</h3>
      </div>
      <p class="learn-simple">${m.simple}</p>
      <details class="learn-tech">
        <summary>Technical details, inputs &amp; data contracts</summary>
        <p class="learn-tech-body">${m.technical}</p>
        <dl class="learn-contract-grid">
          <div><dt>What it does</dt><dd>${m.does}</dd></div>
          <div><dt>Why it exists</dt><dd>${m.why}</dd></div>
          <div><dt>How it works</dt><dd>${m.how}</dd></div>
          <div><dt>Inputs</dt><dd>${m.inputs}</dd></div>
          <div><dt>Outputs</dt><dd>${m.outputs}</dd></div>
          <div><dt>Connects to next module</dt><dd>${m.connectsTo}</dd></div>
        </dl>
      </details>
    </article>
  `).join("");

  container.innerHTML = `
    <div class="learn-shell">
      <header class="learn-hero">
        <div>
          <span class="eyebrow">BEGINNER-FRIENDLY EDUCATIONAL GUIDE</span>
          <h1>Learn SANJAYA</h1>
          <p class="learn-lead">
            Understand how SANJAYA connects real OMM satellite catalogues, close-approach screening, and simulated sensor retasking — starting with plain English, with full technical contracts expandable below each module.
          </p>
        </div>
        <div class="learn-usp-callout">
          <span class="eyebrow">CORE PRINCIPLE</span>
          <strong>&ldquo;We don&rsquo;t spend sensor time on certainty. We spend it on decisions.&rdquo;</strong>
          <small>Educational view only — exploring this guide never modifies live or simulated mission state.</small>
        </div>
      </header>

      <section class="learn-diagram-panel">
        <div class="learn-diagram-head">
          <div>
            <span class="eyebrow">IMPLEMENTED ARCHITECTURE &amp; DATA FLOW</span>
            <h2>End-to-End Platform Pipeline (Modules in Codebase)</h2>
          </div>
          <span class="sim-pill">STAGE 2A/2B/2C DATA IS SIMULATED</span>
        </div>
        <div class="learn-svg-wrap" aria-label="SANJAYA Architecture Diagram">
          <svg viewBox="0 0 980 250" class="learn-arch-svg" role="img">
            <defs>
              <marker id="arr" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                <path d="M 0 1 L 10 5 L 0 9 z" fill="#68d4df"/>
              </marker>
              <marker id="arrAmber" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                <path d="M 0 1 L 10 5 L 0 9 z" fill="#d7b56e"/>
              </marker>
            </defs>

            <!-- Row 1: Real OMM & Screening -->
            <rect x="14" y="24" width="164" height="68" rx="3" class="svg-box"/>
            <text x="26" y="46" class="svg-tag">1. OMM INGESTION</text>
            <text x="26" y="64" class="svg-title">fetch_omm.py</text>
            <text x="26" y="80" class="svg-sub">CelesTrak 2h cache</text>

            <line x1="178" y1="58" x2="212" y2="58" class="svg-edge" marker-end="url(#arr)"/>

            <rect x="216" y="24" width="168" height="68" rx="3" class="svg-box"/>
            <text x="228" y="46" class="svg-tag">2. SGP4 PROPAGATION</text>
            <text x="228" y="64" class="svg-title">propagator / orbit_math</text>
            <text x="228" y="80" class="svg-sub">Live UTC TEME + 3D Globe</text>

            <line x1="384" y1="58" x2="418" y2="58" class="svg-edge" marker-end="url(#arr)"/>

            <rect x="422" y="24" width="170" height="68" rx="3" class="svg-box"/>
            <text x="434" y="46" class="svg-tag">3. CONJUNCTION WATCH</text>
            <text x="434" y="64" class="svg-title">conjunction.py</text>
            <text x="434" y="80" class="svg-sub">TCA refinement + bands</text>

            <line x1="592" y1="58" x2="626" y2="58" class="svg-edge" marker-end="url(#arr)"/>

            <rect x="630" y="24" width="166" height="68" rx="3" class="svg-box sim"/>
            <text x="642" y="46" class="svg-tag amber">4. STAGE 2A ANOMALY</text>
            <text x="642" y="64" class="svg-title">anomaly.py (Causal)</text>
            <text x="642" y="80" class="svg-sub">NIS &gt; 12.144 · 3 consec</text>

            <line x1="713" y1="92" x2="713" y2="136" class="svg-edge amber" marker-end="url(#arrAmber)"/>

            <!-- Row 2: Closed Loop Retasking -->
            <rect x="630" y="140" width="176" height="74" rx="3" class="svg-box sim"/>
            <text x="642" y="162" class="svg-tag amber">5. STAGE 2C POLICY</text>
            <text x="642" y="180" class="svg-title">policy.py (3D EIG)</text>
            <text x="642" y="196" class="svg-sub">H_pre - E_z[H_post | z]</text>

            <line x1="630" y1="177" x2="594" y2="177" class="svg-edge amber" marker-end="url(#arrAmber)"/>

            <rect x="414" y="140" width="176" height="74" rx="3" class="svg-box sim"/>
            <text x="426" y="162" class="svg-tag amber">6. STAGE 2B LIDAR</text>
            <text x="426" y="180" class="svg-title">frames.py + lidar.py</text>
            <text x="426" y="196" class="svg-sub">Almaty &gt;=15° · 2-way TOF</text>

            <line x1="414" y1="177" x2="378" y2="177" class="svg-edge amber" marker-end="url(#arrAmber)"/>

            <rect x="200" y="140" width="174" height="74" rx="3" class="svg-box sim"/>
            <text x="212" y="162" class="svg-tag amber">7. JOSEPH EKF</text>
            <text x="212" y="180" class="svg-title">ekf.py + uncertainty.py</text>
            <text x="212" y="196" class="svg-sub">PSD covariance update</text>

            <line x1="200" y1="177" x2="178" y2="177" class="svg-edge" marker-end="url(#arr)"/>

            <rect x="14" y="140" width="160" height="74" rx="3" class="svg-box"/>
            <text x="26" y="162" class="svg-tag">8. REASSESSMENT UI</text>
            <text x="26" y="180" class="svg-title">service.py + main.py</text>
            <text x="26" y="196" class="svg-sub">3D RB-Sobol Risk Shift</text>
          </svg>
        </div>
      </section>

      <section class="learn-grid" aria-label="Module deep dives">
        ${cardsHtml}
      </section>
    </div>
  `;
}
