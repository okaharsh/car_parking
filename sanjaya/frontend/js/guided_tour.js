// Optional manual Guided Demo walkthrough controller.
// Guides the user step-by-step across real views without ever auto-executing scientific operations.

export const GUIDED_STEPS = [
  {
    id: 1,
    view: "operational",
    highlightSelector: ".globe-region",
    title: "Satellite Catalogue & Orbital Picture (Home)",
    happening: "SANJAYA propagates the cached OMM catalogue and lists every object on the left. The globe draws a sample of them; the counts above the list cover the whole catalogue.",
    why: "Before scheduling ground sensors, operators need context: which objects are tracked, which approaches are listed, and how old the orbit elements are.",
    observe: "Note the object list and search box, the selected object's details on the right, and the data status in the header.",
    nextAction: "Click Next Step below (or click Object Catalogue in the top navigation bar) to inspect individual objects.",
  },
  {
    id: 2,
    view: "catalogue",
    highlightSelector: ".left-panel",
    title: "Object Catalogue & Telemetry",
    happening: "You are viewing the searchable catalogue paired with selected-object orbital elements and TEME position/velocity vectors.",
    why: "Public OMM records include orbital shape and epoch age, but carry zero covariance uncertainty — so predictions for stale elements, or for objects whose orbit has changed, are uncertain during close approaches.",
    observe: "Try searching or clicking any satellite/debris row to inspect its NORAD ID, altitude, period, and element age tier.",
    nextAction: "Click Next Step to open Conjunction Watch and see which pairs pass closest together.",
  },
  {
    id: 3,
    dock: "left",
    view: "conjunctions",
    highlightSelector: ".conjunction-panel",
    title: "Conjunction Watch & Screening Alerts",
    happening: "SANJAYA lists fast crossings found across the whole catalogue in one 4-hour window, closest first. The line under the title states the window and what is left out.",
    why: "At high relative speed, small prediction errors or an unexplained velocity change can move a pair across the distance bands (<1 km, 1-5 km, 5-25 km).",
    observe: "Click an event row to read why it was listed. Collision probability is unavailable from OMM data alone, and only the replay pair offers retasking.",
    nextAction: "Click Next Step (or Intelligent Retasking) to inspect the simulated NORAD 30802 / 33741 replay.",
  },
  {
    id: 4,
    view: "retasking",
    highlightSelector: ".rt-rail-section",
    title: "Select & Reset Scenario (Simulated)",
    happening: "In Intelligent Retasking we load the NORAD 30802 / 33741 close approach (~3.4 km Medium Alert baseline) with a controlled, simulated velocity change on Object B as a test stimulus. Both objects are FENGYUN 1C debris and cannot steer themselves.",
    why: "A seeded reset lets the no-change control (0 m/s) and the +5 m/s in-track test be compared on equal terms.",
    observe: "Confirm the preset Velocity change test: 33741 (+5 m/s I), and the baseline SGP4 and Cowell+J2 miss distances.",
    nextAction: "Click Reset / Replay Scenario if you changed presets, then click Next Step to inspect Stage 2A anomaly detection.",
  },
  {
    id: 5,
    dock: "left",
    view: "retasking",
    highlightSelector: "#rt-anomaly-panel",
    title: "Causal Anomaly Detection",
    happening: "The Stage 2A detector checks separate simulated position fixes (150 m, every 60 s over 0-1500 s) against the predicted orbit, using a calibrated NIS threshold (12.144). They are not Almaty station observations.",
    why: "When 3 consecutive NIS readings exceed the threshold (33741 is flagged), SANJAYA widens that object's uncertainty once, without seeing the injected delta-V.",
    observe: "Compare Object A (30802: NOMINAL) with Object B (33741: ANOMALY FLAGGED).",
    nextAction: "Click Next Step to examine the four observation scheduling policies.",
  },
  {
    id: 6,
    dock: "left",
    view: "retasking",
    highlightSelector: ".rt-control-bar",
    title: "Choose an Observation Policy",
    happening: "Compare CATALOGUE_ONLY, ROUND_ROBIN, UNCERTAINTY_ONLY, and DECISION_IMPACT.",
    why: "CATALOGUE_ONLY takes no new measurements; UNCERTAINTY_ONLY picks the larger position uncertainty; DECISION_IMPACT picks the largest expected drop in entropy of the separation band, scored at the fixed catalogue TCA, not at closest approach. It chooses which object, not when. At six observations it has not been shown to be more accurate than Round Robin.",
    observe: "Keep DECISION_IMPACT selected (you can briefly click CATALOGUE_ONLY to verify how it locks observation execution).",
    nextAction: "Click Next Step to check Almaty ground-station line-of-sight and recommended target.",
  },
  {
    id: 7,
    dock: "left",
    view: "retasking",
    highlightSelector: "#rt-station-panel",
    title: "Ground Visibility & Target Recommendation",
    happening: "SANJAYA checks which objects rise above Almaty station's 15-degree horizon mask at the current slot and evaluates Decision-Impact scores.",
    why: "A single sensor can only observe one object per slot and never fabricates data when targets are below the horizon mask.",
    observe: "In Slots 0-1 only 30802 is visible. At Slot 2 both are ELIGIBLE and DECISION_IMPACT picks 33741; later slots can switch back.",
    nextAction: "Click Execute Observation in the control bar above — advance observations yourself, then click Next Step.",
  },
  {
    id: 8,
    dock: "left",
    view: "retasking",
    highlightSelector: "#rt-lidar-panel",
    title: "Simulated LiDAR & EKF Uncertainty Drop",
    happening: "Each click executes one simulated two-way light-time range measurement (10 m noise model) and a Joseph-form EKF covariance update.",
    why: "Propagating the tightened posterior state/covariance to TCA collapses miss-axis uncertainty while verifying matrix symmetry and PSD stability.",
    observe: "Watch the simulated range innovation, PSD VERIFIED badge, and Pre -> Post uncertainty bars shrink after each observation click.",
    nextAction: "Click Next Step after executing 2-6 observations to review the updated screening decision and policy benchmark.",
  },
  {
    id: 9,
    dock: "left",
    view: "retasking",
    highlightSelector: "#rt-decision-panel",
    title: "Screening Shift & Policy Comparison",
    happening: "SANJAYA recomputes 3D Rao-Blackwellized Sobol risk-band probabilities before vs after observations and benchmarks all 4 policies.",
    why: "In this seeded run, after six observations, the estimate moves from ~3.41 km (Medium) to ~22.49 km (Low). The no-change control also moves, to ~13.3 km, because the simulated truth starts with a random orbit error; a shift alone is not evidence of a velocity change.",
    observe: "Inspect the Before vs After category bar and click Compare 8-Trial MC. Eight trials are too few to rank the three observing policies.",
    nextAction: "Tour complete! Feel free to explore Learn SANJAYA or replay scenarios anytime.",
  },
];

export class GuidedTourController {
  constructor(dashboard) {
    this.dashboard = dashboard;
    this.active = false;
    this.stepIndex = 0;
  }

  bindEvents() {
    document.querySelector("#guided-demo-toggle")?.addEventListener("click", () => {
      if (this.active) this.close();
      else this.start();
    });
    document.querySelector("#tour-prev")?.addEventListener("click", () => this.prev());
    document.querySelector("#tour-next")?.addEventListener("click", () => this.next());
    document.querySelector("#tour-close")?.addEventListener("click", () => this.close());
  }

  start() {
    this.active = true;
    this.stepIndex = 0;
    this._setDemoMode(true);
    this.render();
  }

  close() {
    this.active = false;
    this._clearHighlight();
    document.querySelector(".app-shell")?.removeAttribute("data-demo-dock");
    const dock = document.querySelector("#guided-tour-dock");
    if (dock) dock.hidden = true;
    this._setDemoMode(false);
    this.dashboard?.setActiveView("operational");
  }

  _setDemoMode(on) {
    const shell = document.querySelector(".app-shell");
    if (on) shell?.setAttribute("data-demo", "on");
    else shell?.removeAttribute("data-demo");
    const badge = document.querySelector("#demo-mode-badge");
    if (badge) badge.hidden = !on;
    const toggle = document.querySelector("#guided-demo-toggle");
    if (toggle) {
      toggle.textContent = on ? "Exit Demo" : "Launch Demo";
      toggle.classList[on ? "add" : "remove"]("active");
    }
  }

  prev() {
    if (this.stepIndex > 0) {
      this.stepIndex -= 1;
      this.render();
    }
  }

  next() {
    if (this.stepIndex < GUIDED_STEPS.length - 1) {
      this.stepIndex += 1;
      this.render();
    } else {
      this.close();
    }
  }

  _clearHighlight() {
    document.querySelectorAll(".tour-highlight").forEach((el) => el.classList.remove("tour-highlight"));
  }

  render() {
    const dock = document.querySelector("#guided-tour-dock");
    if (!dock) return;
    if (!this.active) {
      dock.hidden = true;
      this._clearHighlight();
      return;
    }

    const step = GUIDED_STEPS[this.stepIndex];
    if (this.dashboard && this.dashboard.activeView !== step.view) {
      this.dashboard.setActiveView(step.view);
    }

    dock.hidden = false;
    document.querySelector(".app-shell")?.setAttribute("data-demo-dock", step.dock === "left" ? "left" : "right");
    dock.classList[step.dock === "left" ? "add" : "remove"]("dock-left");

    document.querySelector("#tour-step-badge").textContent = `STEP ${step.id} / ${GUIDED_STEPS.length}`;
    document.querySelector("#tour-title").textContent = step.title;
    document.querySelector("#tour-happening").textContent = step.happening;
    document.querySelector("#tour-why").textContent = step.why;
    document.querySelector("#tour-observe").textContent = step.observe;
    document.querySelector("#tour-action").textContent = step.nextAction;

    const prevBtn = document.querySelector("#tour-prev");
    const nextBtn = document.querySelector("#tour-next");
    if (prevBtn) prevBtn.disabled = this.stepIndex === 0;
    if (nextBtn) nextBtn.textContent = this.stepIndex === GUIDED_STEPS.length - 1 ? "Finish & Exit Demo" : "Next Step →";

    this._clearHighlight();
    if (step.highlightSelector) {
      const target = document.querySelector(step.highlightSelector);
      if (target) {
        const panel = target.closest?.("[data-rt-panel]");
        const sec = panel?.dataset?.rtPanel;
        if (sec) {
          document.querySelector(`#rt-subnav [data-rt-section="${sec}"]`)?.click?.();
        }
        const detailsAncestor = target.closest?.("details");
        if (detailsAncestor && "open" in detailsAncestor) {
          detailsAncestor.open = true;
        }
        target.classList.add("tour-highlight");
        if (typeof target.scrollIntoView === "function" && step.view === "retasking") {
          target.scrollIntoView({ behavior: "smooth", block: "nearest" });
        }
      }
    }
  }
}
