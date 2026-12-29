// The ten scenes. Each draw(t) shows the scene at t seconds, so pause, replay and skip always agree.
window.SCENES = (() => {
  const { C, clamp, lerp, ease, on, fade, text, wrap, path, line, ellipse, dot, box, arrow, satellite, sensor, wordmark, project, orbitAt, orbitPath, ground, earth, RAD } = D;
  const km = (v, n = 2) => `${v.toFixed(n)} km`;
  const note = (s, x, y, o = {}) => text(s, x, y, { size: 16, color: C.dim, ...o });
  const label = (s, x, y, o = {}) => text(s, x, y, { size: 17, weight: 500, ...o });
  const SENSORS = ["optical", "radar", "lidar"], NAMES = { optical: "Optical", radar: "Radar", lidar: "LiDAR" };
  const bySat = Object.fromEntries(DATA.sats.map((s) => [s[0], s]));

  // Keep the measured values and geometry fixed while highlights travel along existing lines.
  function sweep(time, x1, y1, x2, y2, color, width = 3) {
    if (time <= 0) return;
    const p = (time / 4) % 1;
    const a = Math.max(0, p - .12), b = Math.min(1, p + .12);
    fade(.8 * Math.sin(Math.PI * p), () => line(lerp(x1,x2,a), lerp(y1,y2,a),
      lerp(x1,x2,b), lerp(y1,y2,b), { color, w: width }));
  }

  /* 1 */
  function environment(t, motion = t, introSpin = 0) {
    const v = { x: 800, y: 480, r: 212, az: 0.5 + motion * 0.012, el: 0.36 }, sim = motion * 120;
    earth(v, introSpin + motion * 0.035);
    const shown = on(t, 0.5, 4) * DATA.sats.length;
    let near = null, best = 15;
    DATA.sats.forEach((s, i) => {
      if (i > shown) return;
      const q = project(orbitAt(s, sim), v); if (q.hidden) return;
      const d = Math.hypot(q.x - POINTER.x, q.y - POINTER.y); if (d < best) { best = d; near = { s, q }; }
      fade(q.front < 0 ? 0.35 : 0.85, () => dot(q.x, q.y, 1.9, C.public));
    });
    const focus = (id, at, color, name, dx, dy) => {
      const s = bySat[id], a = on(t, at, 1); if (!s || a <= 0) return;
      fade(a, () => {
        orbitPath(s, v, color, on(t, at, 2.2));
        const q = project(orbitAt(s, sim), v); if (q.hidden) return;
        dot(q.x, q.y, 5, color); ellipse(q.x, q.y, 11, 11, 0, { stroke: color });
        const right = q.x >= 800, lx = q.x + (right ? 1 : -1) * dx;
        line(q.x + (right ? 11 : -11), q.y, lx, q.y + dy, { color });
        text(name, lx + (right ? 8 : -8), q.y + dy + 5, { size: 17, mono: true, align: right ? "left" : "right", color });
      });
    };
    focus(25544, 5, C.public, "25544 ISS (ZARYA)", 46, -26);
    focus(30802, 10, C.alert, "30802 FENGYUN 1C DEB", 60, -44);
    focus(33741, 11, C.alert, "33741 FENGYUN 1C DEB", 60, 44);
    if (near) {
      orbitPath(near.s, v, C.soft); ellipse(near.q.x, near.q.y, 9, 9, 0, { stroke: C.text });
      box(near.q.x + 14, near.q.y - 34, 250, 32); text(`${near.s[0]} ${near.s[1].slice(0, 18)}`, near.q.x + 24, near.q.y - 12, { size: 16, mono: true });
    }
    fade(on(t, 2.5), () => {
      text("3,158", 72, 330, { size: 58, weight: 300 });
      text("Space Domain Awareness", 1420, 300, { size: 18, align: "center", color: C.soft });
      wrap(`objects in the public catalogue. ${DATA.sats.length} are drawn here as a sample.`, 72, 364, 250, { color: C.soft });
      wrap("Orbits simplified to circles. Motion sped up 120 times.", 72, 690, 250, { size: 16, color: C.dim });
    });
    fade(on(t, 11.5), () => wrap("Two pieces of debris whose predicted paths cross. We follow this pair through every step.", 1270, 640, 258, { color: C.text }));
  }

  /* 2 */
  function ingestion(t, motion = t) {
    // The Earth carries over from scene 1 (HANDOFF) and shrinks in place to become the source of the records.
    const h = window.HANDOFF || { t: 0, spin: 0 };
    if (window.HANDOFF && t < 0.7) fade(1 - on(t, 0, 0.6), () => environment(h.t, h.t + motion, h.spin));
    const k = on(t, 0.15, 1.7), turn = h.t + motion;
    const v = { x: lerp(800, 235, k), y: lerp(480, 345, k), r: lerp(212, 105, k), az: 0.5 + turn * 0.012, el: 0.36 };
    earth(v, h.spin + turn * 0.035);
    fade(on(t, 1.4), () => DATA.sats.forEach((s) => {
      const q = project(orbitAt(s, turn * 120), v);
      if (!q.hidden) fade(q.front < 0 ? 0.3 : 0.75, () => dot(q.x, q.y, 1.4, C.public));
    }));

    const groups = ["Stations", "Weather", "Earth resources", "OneWeb", "GPS", "Galileo", "BeiDou", "Cosmos 1408 debris", "Fengyun 1C debris", "Iridium 33 debris"];
    fade(on(t, 1.1), () => {
      label("CelesTrak", 235, 495, { size: 22, align: "center" }); note("Public orbital catalogue", 235, 520, { align: "center", color: C.soft });
      groups.forEach((n, i) => text(n, i < 5 ? 80 : 240, 556 + (i % 5) * 24, { size: 15, color: C.soft, alpha: on(t, 1.2 + i * 0.08) }));
    });

    // One curve joins the two ends: the request goes left along it, the records come back.
    const from = [320, 300], bend = [650, 160];
    const along = (p, to) => [0, 1].map((i) => (1 - p) ** 2 * from[i] + 2 * (1 - p) * p * bend[i] + p ** 2 * to[i]);
    fade(on(t, 1.3), () => path(Array.from({ length: 41 }, (_, i) => along(i / 40, [968, 300])), { color: C.line, dash: [5, 7] }));
    const ask = (t - 1.5) / 1.1;
    if (ask > 0 && ask < 1) {
      const [x, y] = along(1 - ease(ask), [968, 300]);
      dot(x, y, 6, C.predicted); text("Request: latest orbit records", x, y - 16, { size: 15, align: "center", color: C.predicted });
    }

    const shown = on(t, 0.9);
    fade(shown, () => {
      box(968, 196, 560, 466); label("Local catalogue", 992, 234, { size: 20 });
      [["NORAD", 992], ["Object", 1066], ["Epoch (UTC)", 1268], ["Retrieved", 1412]].forEach(([n, x]) => note(n, x, 268, { size: 15 }));
      line(992, 278, 1504, 278);
      const total = Math.round(3158 * ease((t - 4) / 8));
      text(total.toLocaleString("en-US"), 992, 616, { size: 34, weight: 300, color: C.predicted, alpha: on(t, 4) });
      text("records stored", 1112, 615, { color: C.soft, alpha: on(t, 4) });
      ["Check", "Remove duplicates", "Store"].forEach((n, i) => {
        const x = [992, 1088, 1280][i], lit = t > 3.6 + i * 0.5;
        text(n, x, 648, { size: 15, weight: 500, color: lit ? C.text : C.dim }); if (i) arrow(x - 30, 643, x - 10, 643, { color: C.dim });
      });
    });

    // The first records are followed one by one into their rows.
    DATA.rows.forEach((r, i) => {
      const start = 2.6 + i * 0.5, p = (t - start) / 1.5, y = 308 + i * 31;
      if (p > 0 && p < 1) {
        const [x, cy] = along(ease(p), [1080, y - 5]);
        fade(Math.min(1, p * 6, (1 - p) * 7), () => {
          box(x - 92, cy - 15, 184, 30, { stroke: C.public, fill: "#0c131c", r: 3 });
          text(`${r[0]} ${r[1].slice(0, 14)}`, x, cy + 5, { size: 13, mono: true, align: "center" });
        });
      }
      fade(on(t, start + 1.35, 0.4), () => {
        const o = { size: 14, mono: true };
        if (r[0] === 30802 && t > 7.5) box(980, y - 20, 536, 28, { fill: "rgba(121,207,232,.13)", stroke: C.predicted, r: 3 });
        text(String(r[0]), 992, y, o); text(r[1].slice(0, 18), 1066, y, { ...o, color: C.soft });
        text(`${r[2].slice(8, 10)} Dec ${r[2].slice(11, 16)}`, 1268, y, o); text("9 Dec 13:31", 1412, y, { ...o, color: C.soft });
      });
    });
    // Then the rest of the catalogue streams in behind them.
    for (let i = 0; i < 46; i += 1) {
      const p = (t - 6 - i * 0.12) / 1.2;
      if (p <= 0 || p >= 1) continue;
      const [x, y] = along(ease(p), [1040, 604]);
      fade(Math.min(1, p * 6, (1 - p) * 6) * 0.8, () => box(x - 9, y - 6, 18, 12, { stroke: C.public, fill: "#0c131c", r: 2 }));
    }

    fade(on(t, 7.5), () => {
      box(500, 404, 420, 262); label("Inside one record", 522, 440, { size: 20 }); note("OMM for NORAD 30802", 522, 466, { color: C.soft });
      line(920, 440, 980, 334, { color: C.predicted, dash: [4, 4] });
      const o = DATA.omm;
      [["Epoch (UTC)", o.EPOCH.slice(0, 19).replace("T", " ")], ["Mean motion", `${o.MEAN_MOTION.toFixed(5)} rev/day`], ["Eccentricity", o.ECCENTRICITY.toFixed(6)], ["Inclination", `${o.INCLINATION.toFixed(3)}°`], ["Drag term B*", o.BSTAR.toExponential(3)]]
        .forEach(([n, val], i) => fade(on(t, 7.9 + i * 0.35), () => { text(n, 522, 502 + i * 28, { size: 16, color: C.soft }); text(val, 898, 502 + i * 28, { size: 16, mono: true, align: "right" }); }));
      fade(on(t, 11.5), () => { text("Error estimate", 522, 648, { size: 16, color: C.alert }); text("not provided", 898, 648, { size: 16, color: C.alert, align: "right" }); });
    });

    [["public", "Public, real", "Catalogue orbits published by CelesTrak, each with an epoch and a retrieval time."],
      ["predicted", "Predicted", "Positions and estimates that VYOMA calculates from those orbits."],
      ["simulated", "Simulated", "Sensor readings and the reference orbit behind them. No real sensor is connected."]].forEach(([kind, head, s], i) => fade(on(t, 14.5 + i * 0.9), () => {
      const x = 72 + i * 492; dot(x + 6, 704, 6, C[kind]); label(head, x + 24, 710, { color: C[kind], size: 20 }); wrap(s, x + 24, 738, 430, { size: 16, color: C.soft });
    }));
  }

  /* Stepped scenes: each Right arrow moves to the next stage; a stage plays, then holds. */
  function chain(t, items, k) {
    items.forEach(([name, lines, color], i) => fade(on(t, 0.2 + i * 0.15), () => {
      const x = 72 + i * 376, lit = i <= k;
      box(x, 180, 328, 108, { stroke: lit ? color : C.line, lw: i === k ? 2.5 : 1, fill: i === k ? "rgba(121,207,232,.1)" : C.panel });
      label(name, x + 20, 215, { size: 21, color: lit ? color : C.dim });
      lines.forEach((s, j) => text(s, x + 20, 246 + j * 23, { size: 16, color: lit ? C.soft : C.dim }));
      if (i) arrow(x - 44, 234, x - 4, 234, { color: i <= k ? color : C.dim });
    }));
  }
  const stageAt = (t, ends) => { const k = ends.findIndex((e) => t <= e); return k < 0 ? ends.length - 1 : k; };

  /* Prediction models. The values are the models' own output for 30802 and 33741, from
     30 minutes before closest approach (7 Dec replay). Gap = gravity only against Cowell + J2. */
  const J2_GAP = [0, 0.62, 2.12, 3.97, 5.88, 8.12, 11.57]; // 30802, every 5 minutes, km
  const POSITIONS = [["SGP4", [1536.858, 4835.083, 5019.525], C.predicted], ["Cowell + J2", [1536.846, 4835.049, 5019.49], C.predicted], ["with ML", [1536.842, 4835.059, 5019.488], C.simulated]];
  function positions(rows, u, at) {
    label("Predicted position of 30802", 1100, 358, { size: 20 }); note("30 minutes ahead (km, TEME)", 1100, 384);
    ["X", "Y", "Z"].forEach((h, i) => note(h, 1296 + i * 104, 424, { align: "right" }));
    POSITIONS.slice(0, rows).forEach(([name, val, color], i) => fade(on(u, i === rows - 1 ? at : 0), () => {
      const y = 460 + i * 40; text(name, 1100, y, { size: 16, color });
      val.forEach((n, j) => text(n.toFixed(3), 1296 + j * 104, y, { size: 16, mono: true, align: "right" })); line(1100, y + 14, 1504, y + 14);
    }));
  }
  function orbitDiagram(u, motion, gravity) {
    const ahead = clamp((u - 0.5) / 4);
    label("Predicting ahead", 96, 358, { size: 20 }); text(`+${Math.round(ahead * 30)} min`, 516, 358, { size: 20, mono: true, align: "right", color: C.predicted });
    earth({ x: 300, y: 590, r: 92, az: 0.5 + motion * 0.01, el: 0.12 }, motion * 0.03);
    const at = (s, gap) => { const a = lerp(-2.85, -0.3, s); return [300 + (182 + gap) * Math.cos(a), 590 + (138 + gap) * Math.sin(a)]; };
    const trace = (gap, to) => Array.from({ length: 41 }, (_, i) => at(i / 40 * to, gap(i / 40 * to)));
    path(trace(() => 0, 1), { color: "rgba(121,207,232,.3)", dash: [6, 6] });
    if (ahead > 0) path(trace(() => 0, ahead), { color: C.predicted, w: 2.5 });
    if (gravity) {
      ellipse(300, 590, 112, 98, 0, { stroke: "rgba(234,184,90,.7)", dash: [4, 5] });
      if (ahead > 0) path(trace((s) => 34 * s * s, ahead), { color: C.alert, w: 1.5, dash: [4, 4] });
      note("Cowell + J2", 96, 716, { color: C.predicted }); note("Gravity only, gap exaggerated", 230, 716, { color: C.alert });
    }
    satellite(...at(ahead, 0), 9, C.text, -0.3);
  }
  const PREDICT_ENDS = [5, 11, 19, 26];
  function prediction(t, motion = t) {
    const k = stageAt(t, PREDICT_ENDS), u = t - (k ? PREDICT_ENDS[k - 1] : 0);
    chain(t, [
      ["Orbit record", ["OMM from the local catalogue:", "the orbit at its epoch"], C.public],
      ["SGP4", ["Position and velocity at any time.", "Also screens the whole catalogue"], C.predicted],
      ["Cowell + J2", ["Steps the motion forward under", "gravity and Earth's bulge"], C.predicted],
      ["ML correction", ["Ridge regression ensemble,", "tested on its own"], C.simulated],
    ], k);
    fade(on(u, 0, 0.6), () => {
      box(72, 318, 1456, 428, { fill: null });
      if (k === 0) {
        const o = DATA.omm;
        label("One record: NORAD 30802, FENGYUN 1C DEB", 96, 362, { size: 22 });
        [["Epoch (UTC)", o.EPOCH.slice(0, 19).replace("T", " ")], ["Mean motion", `${o.MEAN_MOTION.toFixed(5)} rev/day`], ["Eccentricity", o.ECCENTRICITY.toFixed(6)], ["Inclination", `${o.INCLINATION.toFixed(3)}°`], ["Drag term B*", o.BSTAR.toExponential(3)]]
          .forEach(([n, val], i) => fade(on(u, 0.4 + i * 0.4), () => { const y = 420 + i * 48; text(n, 96, y, { color: C.soft, size: 20 }); text(val, 640, y, { size: 20, mono: true, align: "right" }); line(96, y + 18, 640, y + 18); }));
        fade(on(u, 2.6), () => { wrap("A record describes the orbit at one instant, called its epoch. It gives no error estimate.", 760, 430, 620, { size: 22, color: C.text }); wrap("Every model that follows answers the same question: where will this object be later?", 760, 540, 620, { size: 22, color: C.predicted }); });
      } else if (k === 1) {
        orbitDiagram(u, motion, false);
        label("SGP4", 604, 358, { size: 20 });
        wrap("A fast analytical model made for these records. It takes the orbit values and the drag term and gives position and velocity at any time directly.", 604, 398, 420, { color: C.soft });
        fade(on(u, 2.5), () => { text("3,154", 604, 590, { size: 44, weight: 300, mono: true, color: C.predicted }); wrap("of 3,158 catalogued orbits predicted over 4 hours, to screen for close approaches.", 604, 624, 420, { color: C.soft }); });
        positions(1, u, 4.2);
      } else if (k === 2) {
        orbitDiagram(u, motion, true);
        label("What J2 changes", 604, 358, { size: 20 }); note("Distance from a gravity-only prediction", 604, 384);
        const X = (m) => 636 + m / 30 * 390, Y = (d) => 630 - d / 12 * 215;
        line(X(0), Y(0), X(30), Y(0)); line(X(0), Y(0), X(0), Y(12));
        [0, 10, 20, 30].forEach((m) => note(`${m} min`, X(m), 652, { align: "center", size: 14 }));
        const p = on(u, 1, 3.5) * 6, i = Math.floor(p), pts = J2_GAP.slice(0, i + 1).map((d, j) => [X(j * 5), Y(d)]);
        if (i < 6) pts.push([X(p * 5), Y(lerp(J2_GAP[i], J2_GAP[i + 1], p - i))]);
        path(pts, { color: C.alert, w: 2.5 }); dot(...pts[pts.length - 1], 5, C.text);
        fade(on(u, 4.6), () => { text("11.6 km", 604, 708, { size: 34, weight: 300, mono: true, color: C.alert }); text("after 30 minutes", 780, 707, { color: C.soft }); });
        positions(2, u, 5.4);
        fade(on(u, 6.4), () => wrap("SGP4 and Cowell + J2 end 50 m apart. These are predictions, not measured positions.", 1100, 570, 404, { size: 16, color: C.soft }));
      } else {
        label("How it works", 96, 358, { size: 20 });
        [["Start state, horizon and drag term", C.public], ["Ensemble of Ridge regression models", C.simulated], ["Estimated error of Cowell + J2", C.simulated], ["Added to the Cowell + J2 position", C.predicted]]
          .forEach(([s, color], i) => fade(on(u, 0.3 + i * 0.5), () => { const y = 384 + i * 84; box(96, y, 420, 52, { stroke: color }); text(s, 306, y + 32, { size: 16, align: "center" }); if (i) arrow(306, y - 30, 306, y - 3, { color: C.dim }); }));
        label("Did ML help?", 604, 358, { size: 20, color: C.simulated }); wrap("Error against a simulated reference with J2 to J4 and drag", 604, 386, 420, { size: 16, color: C.dim });
        [["30802: closer", [13, 6], C.predicted, 446], ["33741: further away", [16, 67], C.alert, 580]].forEach(([name, vals, color, y], i) => fade(on(u, 2.4 + i * 0.9), () => {
          text(name, 604, y, { size: 18, weight: 500, color });
          vals.forEach((v, j) => { const yy = y + 18 + j * 36, w = v / 67 * 250 * on(u, 2.6 + i * 0.9 + j * 0.3); text(["Without", "With ML"][j], 604, yy + 16, { size: 15, color: C.soft }); box(690, yy, Math.max(2, w), 22, { stroke: j ? color : C.dim, fill: j ? color : "#27313d", r: 2 }); text(`${v} m`, 698 + w, yy + 17, { size: 16, mono: true }); });
        }));
        positions(3, u, 1.2);
        fade(on(u, 4.6), () => wrap("It helped one object and hurt the other, so screening and sensor planning do not use it. Neither object was used to train it.", 1100, 610, 404, { size: 16, color: C.soft }));
      }
    });
  }

  /* EKF and UKF. The curves and bells are a one-number teaching picture. The numbers in the last stage are
     VYOMA's EKF against UKF comparison: object 33741, radar and optical, 31 simulated readings, 3 trials. */
  const READ_MIN = [600, 630, 660, 690, 720, 750, 780, 810, 840, 870, 900, 930, 960, 990, 1020, 1050, 1080, 1590, 1590, 1620, 1620, 1650, 1650, 1680, 1680, 1710, 1710, 1740, 1740, 1770, 1770].map((s) => s / 60);
  const SIGMA_KM = [1.37, 1.293, 1.03, 0.716, 0.491, 0.352, 0.269, 0.218, 0.187, 0.17, 0.161, 0.159, 0.162, 0.167, 0.174, 0.183, 0.192, 0.23, 0.229, 0.188, 0.178, 0.171, 0.164, 0.165, 0.162, 0.166, 0.165, 0.169, 0.168, 0.172, 0.171];
  const wave = (x) => Math.sin(1.5 * x) + 0.12 * x, slope = (x) => 1.5 * Math.cos(1.5 * x) + 0.12;
  const curve = (a, b, X, Y, f = wave) => Array.from({ length: 81 }, (_, i) => { const x = lerp(a, b, i / 80); return [X(x), Y(f(x))]; });
  const gauss = (d, s) => Math.exp(-0.5 * (d / s) ** 2);
  // Input bell along the bottom, output bell up the left side.
  function bells(X, Y, xr, yr, x0, sx, y0, sy, color, a = 1, b = 1) {
    fade(a, () => path(Array.from({ length: 61 }, (_, i) => { const x = lerp(xr[0], xr[1], i / 60); return [X(x), Y(yr[0]) - 48 * gauss(x - x0, sx)]; }), { color: C.public, w: 1.5 }));
    fade(b, () => path(Array.from({ length: 61 }, (_, i) => { const y = lerp(yr[0], yr[1], i / 60); return [X(xr[0]) + 48 * gauss(y - y0, sy), Y(y)]; }), { color, w: 2 }));
  }
  const FILTER_ENDS = [6, 15, 24, 31];
  function filtering(t, motion = t) {
    const k = stageAt(t, FILTER_ENDS), u = t - (k ? FILTER_ENDS[k - 1] : 0), SX = 0.3;
    chain(t, [
      ["Prediction + readings", ["Predicted orbit and its", "uncertainty, sensor readings"], C.public],
      ["EKF", ["Replaces the curve near the", "estimate with a straight line"], C.predicted],
      ["UKF", ["Sends a few sample points", "through the curve itself"], C.simulated],
      ["Result", ["Both compared on the same", "31 readings"], C.predicted],
    ], k);
    fade(on(u, 0, 0.6), () => {
      if (k === 0) {
        box(72, 318, 1456, 428, { fill: null });
        [["Predicted orbit", "Position, velocity and uncertainty", C.predicted, 372], ["Sensor readings", "31 simulated radar and optical readings", C.simulated, 556]].forEach(([n, s, color, y]) => { box(96, y, 420, 118, { stroke: color }); label(n, 120, y + 46, { size: 22, color }); text(s, 120, y + 82, { size: 16, color: C.soft }); });
        [["EKF", "Used for VYOMA's decisions", C.predicted, 372], ["UKF", "Run alongside as a comparison", C.simulated, 556]].forEach(([n, s, color, y]) => { box(1084, y, 420, 118, { stroke: color }); label(n, 1108, y + 46, { size: 26, color }); text(s, 1108, y + 82, { size: 16, color: C.soft }); });
        [[431, C.predicted], [615, C.simulated]].forEach(([y0, color], a) => [431, 615].forEach((y1) => {
          const at = (s) => [lerp(516, 1084, s), lerp(y0, y1, ease(s))];
          path(Array.from({ length: 31 }, (_, i) => at(i / 30)), { color: C.line, dash: [4, 6] });
          if (u > 1) for (let i = 0; i < 4; i += 1) { const s = (motion * 0.28 + i / 4 + a * 0.12) % 1; fade(Math.min(1, s * 8, (1 - s) * 8) * on(u, 1), () => dot(...at(s), 4.5, color)); }
        }));
      } else if (k === 1) {
        // Left: zoom on the estimate until the curve looks straight.
        const z = on(u, 1, 3), x0 = -0.35 + 1.25 * on(u, 6, 2.8);
        box(72, 318, 720, 428); label("1  Zoom in around the estimate", 96, 356, { size: 20 }); note(z < 0.9 ? "The motion is curved" : "Up close the curve is almost straight", 96, 382, { color: z < 0.9 ? C.soft : C.predicted });
        const cx = lerp(0, x0, z), hx = 3 * Math.pow(0.09, z), cy = lerp(0, wave(x0), z);
        const hy = lerp(1.6, Math.abs(slope(x0)) * hx * 1.3 + 0.05, z);
        const X = (x) => 432 + (x - cx) / hx * 320, Y = (y) => 562 - (y - cy) / hy * 150;
        path(curve(cx - hx, cx + hx, X, Y), { color: C.text, w: 2.5 });
        fade(on(u, 3.6), () => path([[X(x0 - hx), Y(wave(x0) - slope(x0) * hx)], [X(x0 + hx), Y(wave(x0) + slope(x0) * hx)]], { color: C.predicted, w: 2, dash: [8, 6] }));
        dot(X(x0), Y(wave(x0)), 7, C.predicted); note("estimate", X(x0) + 14, Y(wave(x0)) + 22, { color: C.predicted });
        // Right: the uncertainty goes through the straight line.
        fade(on(u, 3.8), () => {
          box(808, 318, 720, 428); label("2  Pass the uncertainty through that line", 832, 356, { size: 20 }); note("The input bell comes out as a bell. Move on, draw a new line.", 832, 382);
          const xr = [-1.4, 2], yr = [-1.9, 2.1], RX = (x) => 872 + (x - xr[0]) / 3.4 * 620, RY = (y) => 718 - (y - yr[0]) / 4 * 310;
          const lin = (x) => wave(x0) + slope(x0) * (x - x0), sy = Math.max(0.05, Math.abs(slope(x0)) * SX);
          path(curve(xr[0], xr[1], RX, RY), { color: "rgba(238,243,247,.35)" });
          path([[RX(x0 - 0.75), RY(lin(x0 - 0.75))], [RX(x0 + 0.75), RY(lin(x0 + 0.75))]], { color: C.predicted, w: 3 });
          bells(RX, RY, xr, yr, x0, SX, wave(x0), sy, C.predicted, 1, on(u, 4.8));
          fade(on(u, 4.4), () => { line(RX(x0), RY(yr[0]), RX(x0), RY(wave(x0)), { color: C.line, dash: [3, 5] }); line(RX(x0), RY(wave(x0)), RX(xr[0]), RY(wave(x0)), { color: C.line, dash: [3, 5] }); dot(RX(x0), RY(wave(x0)), 6, C.predicted); });
        });
      } else if (k === 2) {
        const x0 = -0.35 + 1.25 * on(u, 6, 2.8), w = 0.75;
        // Left: the global curve, with the local part marked.
        box(72, 318, 560, 428); label("1  Take the local part of the curve", 96, 356, { size: 20 }); note("Global curve", 96, 382);
        const X = (x) => 352 + x / 3 * 250, Y = (y) => 570 - y * 100;
        path(curve(-3, 3, X, Y), { color: C.soft, w: 1.5 });
        fade(on(u, 0.8), () => {
          box(X(x0 - w), Y(1.6), X(x0 + w) - X(x0 - w), 310, { stroke: C.simulated, fill: "rgba(234,184,90,.08)" });
          path(curve(x0 - w, x0 + w, X, Y), { color: C.simulated, w: 3 });
          line(X(x0 + w), Y(1.6), 680, 404, { color: C.simulated, dash: [4, 5] }); line(X(x0 + w), Y(-1.5), 680, 712, { color: C.simulated, dash: [4, 5] });
        });
        // Right: the local part, kept curved, with sigma points tracked through it.
        fade(on(u, 1.6), () => {
          box(648, 318, 880, 428); label("2  Track sigma points through it", 672, 356, { size: 20 }); note("The curve is kept as it is", 672, 382);
          const xr = [x0 - w, x0 + w], vals = curve(xr[0], xr[1], (x) => x, (y) => y).map((p) => p[1]), yr = [Math.min(...vals) - 0.45, Math.max(...vals) + 0.25];
          const RX = (x) => 720 + (x - xr[0]) / (2 * w) * 540, RY = (y) => 718 - (y - yr[0]) / (yr[1] - yr[0]) * 320;
          path(curve(xr[0], xr[1], RX, RY), { color: C.text, w: 2.5 });
          const pts = [x0 - SX * Math.sqrt(3), x0, x0 + SX * Math.sqrt(3)].map((x) => Math.max(xr[0], Math.min(xr[1], x))), weights = [1 / 6, 2 / 3, 1 / 6];
          const mean = pts.reduce((s, x, i) => s + weights[i] * wave(x), 0), sd = Math.max(0.05, Math.sqrt(pts.reduce((s, x, i) => s + weights[i] * (wave(x) - mean) ** 2, 0)));
          bells(RX, RY, xr, yr, x0, SX, mean, sd, C.simulated, on(u, 2), on(u, 5.2));
          pts.forEach((x, i) => {
            const up = on(u, 2.6 + i * 0.25, 1.2), across = on(u, 4 + i * 0.25, 1.1), y = wave(x);
            fade(on(u, 2.2), () => dot(RX(x), RY(yr[0]), 7, C.simulated));
            if (up > 0) { line(RX(x), RY(yr[0]), RX(x), lerp(RY(yr[0]), RY(y), up), { color: C.simulated, dash: [4, 5] }); dot(RX(x), lerp(RY(yr[0]), RY(y), up), 7, C.simulated); }
            if (across > 0) { line(RX(x), RY(y), lerp(RX(x), RX(xr[0]), across), RY(y), { color: C.simulated, dash: [4, 5] }); dot(lerp(RX(x), RX(xr[0]), across), RY(y), 5, C.simulated); }
          });
          fade(on(u, 5.4), () => {
            line(RX(xr[0]), RY(mean), RX(xr[0]) + 90, RY(mean), { color: C.simulated, w: 3 }); line(RX(xr[0]), RY(wave(x0)), RX(xr[0]) + 90, RY(wave(x0)), { color: C.predicted, w: 2, dash: [5, 4] });
            wrap("The outputs are averaged into a new estimate and spread.", 1290, 420, 214, { size: 16, color: C.soft });
            note("UKF estimate", 1290, 500, { color: C.simulated }); note("EKF estimate (dashed)", 1290, 524, { color: C.predicted });
            wrap("1 number needs 3 points. Our orbit state has 6 numbers, so 13 points.", 1290, 580, 214, { size: 16, color: C.text });
          });
        });
      } else {
        box(72, 318, 940, 428); label("Position uncertainty as readings arrive", 96, 356, { size: 20 }); note("Sigma in km. EKF and UKF lie on top of each other.", 96, 382);
        const X = (m) => 140 + (m - 10) / 20 * 840, Y = (s) => 690 - s / 1.4 * 270;
        line(X(10), Y(0), X(30), Y(0)); [10, 15, 20, 25, 30].forEach((m) => note(`${m} min`, X(m), 716, { align: "center", size: 14 }));
        [0, 0.5, 1].forEach((s) => { line(X(10), Y(s), X(30), Y(s), { color: "rgba(120,145,170,.18)" }); note(`${s}`, 130, Y(s) + 5, { align: "right", size: 14 }); });
        const shown = 10 + 20 * clamp((u - 0.6) / 3.5), pts = READ_MIN.map((m, i) => [X(m), Y(SIGMA_KM[i])]).filter((_, i) => READ_MIN[i] <= shown);
        if (pts.length > 1) { path(pts, { color: C.predicted, w: 5 }); path(pts, { color: C.simulated, w: 2, dash: [7, 7] }); }
        READ_MIN.forEach((m) => { if (m <= shown) line(X(m), Y(0), X(m), Y(0) - 10, { color: C.simulated, w: 2 }); });
        fade(on(u, 3), () => note("No readings in this gap", X(22.2), Y(0.34), { align: "center" }));
        box(1028, 318, 500, 428); label("Final position error", 1052, 356, { size: 20 }); note("Against the simulated reference, mean of 3 trials", 1052, 382);
        [["EKF", "153.2 m", C.predicted, 440], ["UKF", "153.1 m", C.simulated, 512]].forEach(([n, v, color, y], i) => fade(on(u, 4 + i * 0.5), () => { text(n, 1052, y, { size: 26, color }); text(v, 1504, y + 4, { size: 40, weight: 300, mono: true, align: "right" }); }));
        fade(on(u, 5.2), () => { wrap("Our uncertainty is small compared with the curve of the orbit, so the straight-line shortcut loses almost nothing.", 1052, 576, 452, { color: C.soft }); wrap("VYOMA's decisions use the EKF. The UKF checks it.", 1052, 682, 452, { color: C.text }); });
      }
    });
    if (k === 1 || k === 2) note("Illustrative curve and bells with one number; the curvature is exaggerated.", 800, 766, { align: "center", size: 14 });
  }

  /* The three sensors. All are simulated; values are the defaults in default_simulated_sensor_network. */
  const SENSOR_ENDS = [6, 12, 18];
  function tabs(t, items, k) {
    items.forEach(([n, s], i) => fade(on(t, 0.15 + i * 0.12), () => {
      const x = 72 + i * 492, lit = i <= k;
      box(x, 180, 472, 84, { stroke: lit ? C.simulated : C.line, lw: i === k ? 2.5 : 1, fill: i === k ? "rgba(234,184,90,.09)" : C.panel });
      label(n, x + 20, 214, { size: 21, color: lit ? C.simulated : C.dim }); text(s, x + 20, 244, { size: 16, color: lit ? C.soft : C.dim });
    }));
  }
  function side(u, title, parts) {
    box(1024, 292, 504, 454); label(title, 1050, 336, { size: 22 });
    parts.forEach(([s, y, color = C.soft, size = 18], i) => fade(on(u, 0.3 + i * 0.6), () => wrap(s, 1050, y, 452, { size, color })));
  }
  const between = (a, b, s) => [lerp(a[0], b[0], s), lerp(a[1], b[1], s)];
  function floorLine(y) { line(96, y, 976, y, { color: "rgba(160,185,205,.5)", w: 2 }); }
  function sun(x, y) { dot(x, y, 30, "#f5c96a"); for (let i = 0; i < 10; i += 1) { const a = i / 10 * 6.283; line(x + Math.cos(a) * 40, y + Math.sin(a) * 40, x + Math.cos(a) * 52, y + Math.sin(a) * 52, { color: "#f5c96a", w: 2 }); } }
  function stars(motion) { for (let i = 0; i < 40; i += 1) dot(100 + (i * 137) % 860, 310 + (i * 89) % 300, 1.2, `rgba(255,255,255,${0.25 + 0.2 * Math.sin(motion * 1.3 + i)})`); }
  // Dots that travel from a to b again and again.
  function stream(a, b, motion, color, n = 5, speed = 0.45) { for (let i = 0; i < n; i += 1) { const s = (motion * speed + i / n) % 1; fade(Math.min(1, s * 8, (1 - s) * 8), () => dot(...between(a, b, s), 4, color)); } }

  function sensorsOverview(t, motion = t) {
    const cards = [
      ["optical", "Optical telescope", "Passive: looks for reflected sunlight", "Direction: azimuth and elevation", "15 arcseconds", "Utqiagvik, Alaska"],
      ["lidar", "LiDAR", "Active: sends a laser pulse", "Distance only", "15 m", "Almaty, Kazakhstan"],
      ["radar", "Radar", "Active: sends radio waves", "Distance and speed towards or away", "25 m and 0.5 m/s", "Almaty, Kazakhstan"],
    ];
    cards.forEach(([kind, name, how, what, noise, where], i) => fade(on(t, 0.4 + i * 2.2), () => {
      const x = 72 + i * 492, G = [x + 100, 440], S = [x + 370, 240], u = t - i * 2.2;
      box(x, 190, 472, 556, { stroke: C.line });
      satellite(...S, 13, C.text, -0.35); sensor(kind, ...G, 30); line(x + 30, 474, x + 442, 474, { color: C.line });
      if (u > 1.2) {
        if (kind === "optical") { sun(x + 90, 250); stream([x + 135, 250], [S[0] - 22, S[1]], motion, "#f5c96a", 4); stream(S, [G[0] + 18, G[1] - 22], motion, C.text, 5); }
        else if (kind === "lidar") { const s = (motion * 0.4) % 1; line(...G, ...S, { color: "rgba(240,80,90,.3)", w: 1.5 }); dot(...between(G, S, s < 0.5 ? s * 2 : 2 - s * 2), 6, C.alert); }
        else { g_arcs(G, S, motion, C.simulated, false); g_arcs(S, G, motion, C.predicted, true); }
      }
      label(name, x + 24, 520, { size: 24, color: C.simulated }); text(how, x + 24, 552, { size: 17, color: C.soft });
      [["Measures", what], ["Noise (1 sigma)", noise], ["Simulated site", where]].forEach(([h, v], j) => { note(h, x + 24, 594 + j * 52, { size: 15 }); text(v, x + 24, 618 + j * 52, { size: 18 }); });
    }));
    note("All three sensors are simulated. No real hardware is connected.", 800, 770, { align: "center", size: 14 });
  }
  // Short wavefront arcs moving from one point to another.
  function g_arcs(a, b, motion, color, faint) {
    const d = [b[0] - a[0], b[1] - a[1]], L = Math.hypot(...d), ang = Math.atan2(d[1], d[0]);
    for (let i = 0; i < 4; i += 1) {
      const s = (motion * 0.4 + i / 4 + (faint ? 0.12 : 0)) % 1, r = 12 + s * (faint ? 14 : 30), c = between(a, b, s);
      fade(Math.min(1, s * 6, (1 - s) * 6) * (faint ? 0.6 : 1), () => path(Array.from({ length: 9 }, (_, k) => { const q = ang - 0.7 + k / 8 * 1.4; return [c[0] + Math.cos(q) * r - Math.cos(ang) * r, c[1] + Math.sin(q) * r - Math.sin(ang) * r]; }), { color, w: faint ? 1.5 : 2.5 }));
    }
  }

  function optical(t, motion = t) {
    const k = stageAt(t, SENSOR_ENDS), u = t - (k ? SENSOR_ENDS[k - 1] : 0), G = [330, 660], S = [720, 370];
    tabs(t, [["1  How it works", "Collects sunlight reflected by the object"], ["2  What it measures", "A direction, as two angles"], ["3  When it can see", "Three conditions, all at once"]], k);
    fade(on(u, 0, 0.6), () => {
      box(72, 292, 952 - 24, 454, { fill: null });
      if (k === 0) {
        stars(motion); sun(150, 390); floorLine(690); sensor("optical", ...G, 34); satellite(...S, 18, C.text, -0.35);
        fade(on(u, 0.8), () => { stream([200, 390], [S[0] - 30, S[1]], motion, "#f5c96a", 6); note("Sunlight", 400, 366, { color: "#f5c96a" }); });
        fade(on(u, 2.2), () => { line(...S, G[0] + 22, G[1] - 26, { color: "rgba(238,243,247,.25)", dash: [3, 6] }); stream(S, [G[0] + 22, G[1] - 26], motion, C.text, 6); note("Reflected light", 560, 520, { color: C.text }); });
        // What the camera records: the object draws a short streak across fixed stars.
        fade(on(u, 3.6), () => { box(760, 500, 216, 160, { stroke: C.simulated, fill: "#05080d" }); for (let i = 0; i < 14; i += 1) dot(772 + (i * 61) % 192, 512 + (i * 43) % 136, 1.3, C.soft); const p = on(u, 3.8, 1.8); line(800, 620, lerp(800, 920, p), lerp(620, 548, p), { color: C.text, w: 3 }); note("Camera image", 760, 682, { size: 15 }); });
        side(u, "A telescope only looks", [["It sends nothing out. It waits for sunlight to bounce off the object.", 376], ["In the image, stars stay as points and the moving object stands out.", 462], ["From where it appears, the software reads its direction.", 548, C.text]]);
      } else if (k === 1) {
        stars(motion); floorLine(690); sensor("optical", ...G, 34); satellite(...S, 18, C.text, -0.35);
        line(...G, ...S, { color: C.simulated, w: 1.6, dash: [6, 6] }); line(G[0], 690, G[0] + 470, 690, { color: C.predicted, w: 2 });
        const a = Math.atan2(S[1] - G[1], S[0] - G[0]), e = on(u, 0.8, 1.6);
        path(Array.from({ length: 21 }, (_, i) => [G[0] + 130 * Math.cos(a * e * i / 20), G[1] + 130 * Math.sin(a * e * i / 20)]), { color: C.predicted, w: 3 });
        text("Elevation: height above the horizon", G[0] + 140, 630, { size: 18, color: C.predicted, alpha: e });
        fade(on(u, 2.4), () => {
          const D0 = [180, 420], sweep = on(u, 2.6, 1.6) * 1.25; ellipse(...D0, 80, 80, 0, { stroke: C.line });
          [["N", 0, -92], ["E", 94, 5], ["S", 0, 102], ["W", -94, 5]].forEach(([n, x, y]) => note(n, D0[0] + x, D0[1] + y, { align: "center" }));
          path(Array.from({ length: 21 }, (_, i) => { const q = -1.571 + sweep * i / 20; return [D0[0] + 56 * Math.cos(q), D0[1] + 56 * Math.sin(q)]; }), { color: C.simulated, w: 3 });
          arrow(...D0, D0[0] + 74 * Math.cos(-1.571 + sweep), D0[1] + 74 * Math.sin(-1.571 + sweep), { color: C.simulated });
          text("Azimuth: compass direction", 180, 550, { size: 18, align: "center", color: C.simulated });
        });
        side(u, "Two angles, no distance", [["Azimuth says which way to turn. Elevation says how far to tilt up.", 376], ["One picture cannot tell how far away the object is.", 462], ["Simulated noise: 15 arcseconds, about 1/240 of a degree.", 548, C.text]]);
      } else {
        const rows = [["The site is dark", "Sun at least 6° below the horizon", 1.0], ["The object is in sunlight", "Not inside Earth's shadow", 2.0], ["The object is high enough", "At least 15° above the horizon", 3.0]];
        rows.forEach(([h, s, at], i) => fade(on(u, at - 0.6), () => {
          const x = 96 + i * 296, cx = x + 140;
          box(x, 320, 280, 290, { stroke: u > at ? C.predicted : C.line });
          line(x + 20, 520, x + 260, 520, { color: C.line, w: 2 });
          if (i === 0) { sensor("optical", cx - 40, 490, 24); const set = on(u, at, 1); fade(1 - set, () => sun(cx + 60, lerp(400, 462, set))); fade(set, () => { for (let q = 0; q < 12; q += 1) dot(x + 30 + (q * 67) % 220, 345 + (q * 41) % 120, 1.4, C.text); note("Sun has set", cx + 60, 508, { align: "center", size: 14 }); }); }
          else if (i === 1) { earth({ x: cx - 20, y: 440, r: 52, az: 0.5, el: 0.1 }, motion * 0.03); box(cx + 32, 404, 90, 72, { stroke: "rgba(120,145,170,.3)", fill: "rgba(0,0,0,.6)" }); note("shadow", cx + 77, 396, { align: "center", size: 14 }); const p = on(u, at - 0.2, 1); satellite(lerp(cx + 80, cx + 40, p), lerp(440, 360, p), 11, C.text, -0.35); }
          else { sensor("optical", x + 56, 490, 24); line(x + 56, 490, x + 250, 438, { color: C.alert, dash: [5, 5] }); const p = on(u, at - 0.4, 1.2); satellite(lerp(x + 240, x + 200, p), lerp(490, 372, p), 11, C.text, -0.35); note("15°", x + 214, 474, { color: C.alert }); }
          text(h, cx, 560, { size: 17, weight: 500, align: "center", color: u > at ? C.predicted : C.soft }); text(s, cx, 588, { size: 14, align: "center", color: C.soft });
        }));
        fade(on(u, 3.6), () => text("All three true: a reading is possible. Otherwise: no reading.", 536, 690, { size: 20, align: "center" }));
        side(u, "Its place in VYOMA", [["Modelled as a telescope at Utqiagvik, Alaska.", 376], ["It works in the filter comparison on slide 4.", 448], ["The current sensor schedule does not select it: only radar and LiDAR observations are planned.", 520, C.simulated]]);
      }
    });
  }

  function lidar(t, motion = t) {
    const k = stageAt(t, SENSOR_ENDS), u = t - (k ? SENSOR_ENDS[k - 1] : 0), G = [240, 650], S = [760, 370];
    tabs(t, [["1  How it works", "A laser pulse goes up and comes back"], ["2  Time becomes distance", "Half the round trip at the speed of light"], ["3  Its place in VYOMA", "Accurate distance from Almaty"]], k);
    fade(on(u, 0, 0.6), () => {
      box(72, 292, 928, 454, { fill: null });
      if (k < 2) {
        floorLine(690); sensor("lidar", ...G, 34); satellite(...S, 18, C.text, -0.35); line(...G, ...S, { color: "rgba(240,80,90,.22)", w: 2 });
        const c = k === 0 ? clamp((u - 0.8) / 4) : (motion * 0.22) % 1, up = c < 0.5, p = up ? c * 2 : 2 - c * 2, P = between(G, S, p);
        if (c > 0 && c < 1) { line(...between(G, S, clamp(p + (up ? -0.09 : 0.09))), ...P, { color: C.alert, w: 6 }); dot(...P, 7, "#ffd0d3"); }
        if (c >= 0.48 && c <= 0.56) ellipse(...S, 14 + (c - 0.48) * 300, 14 + (c - 0.48) * 300, 0, { stroke: C.alert });
        note(up ? "Pulse going out" : "Echo coming back", ...[(G[0] + S[0]) / 2 + 30, (G[1] + S[1]) / 2 + 30], { color: C.alert });
        box(96, 316, 264, 100, { stroke: C.alert }); note("Stopwatch", 116, 348); text(`${(c * 6.67).toFixed(2)} ms`, 340, 394, { size: 34, mono: true, align: "right" });
        note("Example: an object 1,000 km away", 96, 446, { size: 15 });
      } else {
        floorLine(690); sensor("lidar", ...G, 34); satellite(...S, 18, C.text, -0.35);
        const m = on(u, 0.6, 1.5); line(...G, ...between(G, S, m), { color: C.alert, w: 2 });
        text("distance", (G[0] + S[0]) / 2 - 20, (G[1] + S[1]) / 2 - 16, { size: 20, color: C.alert, align: "right", alpha: m });
        // The estimate is pinned along the beam but stays loose sideways.
        const shrink = on(u, 2.4, 1.8), ang = Math.atan2(S[1] - G[1], S[0] - G[0]);
        fade(on(u, 1.8), () => ellipse(...S, lerp(95, 20, shrink), 80, ang, { stroke: C.predicted, w: 2 }));
        fade(on(u, 3.6), () => note("Uncertainty shrinks along the beam, not across it", 536, 724, { align: "center", color: C.predicted }));
      }
      if (k === 0) side(u, "It sends its own light", [["A short laser pulse is fired at the predicted position of the object.", 376], ["A tiny part of the light reflects back to the station.", 462], ["A stopwatch times the round trip.", 548, C.text]]);
      else if (k === 1) { side(u, "Distance from time", [["Distance = speed of light × round-trip time ÷ 2", 376, C.text, 20], ["Speed of light: 299,792 km per second", 466], ["6.67 ms × 299,792 km/s ÷ 2 ≈ 1,000 km", 512, C.simulated, 20], ["The object keeps moving while the light travels: about 50 m in this example. VYOMA's model solves for that.", 596]]); }
      else side(u, "What VYOMA gets", [["Distance only. No direction and no speed.", 376, C.text], ["Simulated noise: 15 m. Station near Almaty, object at least 15° above the horizon.", 440], ["Used in the current sensor schedule.", 540, C.predicted], ["Weather is not modelled. A real laser would need a clear sky.", 600]]);
    });
  }

  function radar(t, motion = t) {
    const k = stageAt(t, SENSOR_ENDS), u = t - (k ? SENSOR_ENDS[k - 1] : 0), G = [240, 650], S = [760, 380];
    tabs(t, [["1  How it works", "Radio waves go out and an echo returns"], ["2  Speed from Doppler", "The echo's pitch changes with motion"], ["3  Its place in VYOMA", "Distance and speed, day or night"]], k);
    fade(on(u, 0, 0.6), () => {
      box(72, 292, 928, 454, { fill: null });
      if (k === 0) {
        floorLine(690); sensor("radar", ...G, 40); satellite(...S, 18, C.text, -0.35);
        fade(on(u, 0.6), () => { g_arcs([G[0] + 20, G[1] - 30], S, motion, C.simulated, false); note("Transmitted waves", 300, 470, { color: C.simulated }); });
        fade(on(u, 2.4), () => { g_arcs(S, [G[0] + 40, G[1] - 10], motion, C.predicted, true); note("Weaker echo", 620, 570, { color: C.predicted }); });
        side(u, "It sends radio waves", [["The dish transmits, then listens.", 376], ["The delay of the echo gives the distance, as with the laser.", 440], ["Radio passes through cloud and needs no sunlight.", 526, C.text]]);
      } else if (k === 1) {
        // Same signal, stretched or squeezed by the object's motion.
        const toward = u < 3.4, x = toward ? lerp(880, 700, clamp(u / 3.4)) : lerp(700, 880, clamp((u - 3.4) / 2.4));
        sensor("radar", 140, 420, 30); satellite(x, 390, 18, C.text, 0); arrow(x, 350, x + (toward ? -80 : 80), 350, { color: toward ? C.predicted : C.alert });
        text(toward ? "Coming closer" : "Moving away", x, 330, { size: 18, align: "center", color: toward ? C.predicted : C.alert });
        const wav = (y, f, color) => path(Array.from({ length: 241 }, (_, i) => [200 + i / 240 * 680, y + 26 * Math.sin(i / 240 * f * 6.283 - motion * 6)]), { color, w: 2 });
        note("Sent", 96, 535); wav(530, 9, C.simulated);
        note("Echo", 96, 645); wav(640, toward ? 13 : 6, toward ? C.predicted : C.alert);
        text(toward ? "Waves squeezed: higher frequency" : "Waves stretched: lower frequency", 536, 712, { size: 18, align: "center", color: toward ? C.predicted : C.alert });
        note("Frequency change exaggerated", 976, 482, { align: "right", size: 14 });
        side(u, "Speed from the echo", [["The change in frequency is the Doppler shift. An ambulance siren does the same with sound.", 376], ["From it comes the range rate: how fast the distance is growing or shrinking.", 488, C.text], ["It does not give sideways speed.", 596]]);
      } else {
        floorLine(690); sensor("radar", ...G, 40);
        const reach = on(u, 0.6, 1.6), arc = (r) => Array.from({ length: 41 }, (_, i) => { const a = lerp(-2.88, -0.26, i / 40); return [G[0] + r * Math.cos(a), G[1] + r * Math.sin(a)]; });
        path(arc(380 * reach).filter(([x, y]) => x > 80 && y > 300), { color: C.simulated, dash: [7, 6] });
        line(...G, G[0] + 680 * Math.cos(-0.26), G[1] + 680 * Math.sin(-0.26), { color: C.alert, dash: [5, 5] }); note("15° horizon limit", 800, 486, { color: C.alert });
        fade(on(u, 1.8), () => note("Range limit 3,500 km (not to scale)", 610, 340, { color: C.simulated }));
        const p = (motion * 0.12) % 1, a = lerp(-2.6, -0.5, p), Q = [G[0] + 300 * Math.cos(a), G[1] + 300 * Math.sin(a)];
        satellite(...Q, 14, C.text, a + 1.57); line(...G, ...Q, { color: C.predicted, w: 1.5 }); dot(...between(G, Q, (motion * 0.9) % 1), 4, C.predicted);
        side(u, "What VYOMA gets", [["Distance and range rate.", 376, C.text], ["Simulated noise: 25 m and 0.5 m/s.", 424], ["Works day or night, also when the object is in Earth's shadow.", 484], ["Used in the current sensor schedule, together with the LiDAR.", 580, C.predicted]]);
      }
    });
  }

  /* Intelligent retasking: the planner's own default run (plan_phase5_retasking). Score null = below the
     15 degree horizon mask. Rows are object and sensor; columns are the three observation times. */
  const PLAN_TIMES = ["18:49", "18:51", "18:53"];
  const PLAN_ROWS = [
    [33741, "radar", [null, 0.877, 0.920], [0, 1, 1]], [33741, "lidar", [null, 0.618, 0.689], [0, 1, 1]], [33741, "optical", [null, null, null], [0, 0, 0]],
    [30802, "radar", [0.573, 0.604, 0.630], [1, 0, 0]], [30802, "lidar", [0.507, 0.508, 0.461], [1, 0, 0]], [30802, "optical", [null, null, null], [0, 0, 0]],
  ];
  const RETASK_ENDS = [6, 13, 21, 29];
  function planGrid(u, k, motion) {
    const X = (j) => 372 + j * 210, Y = (i) => 388 + i * 56 + (i > 2 ? 14 : 0);
    box(72, 318, 928, 428); note("Object and sensor", 96, 362);
    PLAN_TIMES.forEach((s, j) => text(s, X(j) + 90, 362, { size: 18, mono: true, align: "center", color: C.soft }));
    PLAN_ROWS.forEach(([id, kind, scores, picked], i) => {
      text(String(id), 96, Y(i) + 28, { size: 17, mono: true }); sensor(kind, 188, Y(i) + 20, 14); text(NAMES[kind], 214, Y(i) + 28, { size: 17, color: C.soft });
      scores.forEach((v, j) => {
        const x = X(j), y = Y(i), no = v === null, chosen = picked[j];
        const gone = no ? (k === 1 ? on(u, 1.4 + j * 0.5, 0.6) : 1) : 0;
        const sel = k === 3 && chosen ? on(u, 0.8 + j * 1.4, 0.6) : 0;
        fade(k === 1 ? on(u, 0.1 + (i + j) * 0.08, 0.4) : 1, () => {
          box(x, y, 180, 44, { stroke: sel ? C.predicted : C.line, lw: sel ? 2.5 : 1, fill: sel ? "rgba(121,207,232,.2)" : gone ? "#080b10" : "#111a24", r: 4 });
          if (gone) fade(gone, () => text("below horizon", x + 90, y + 28, { size: 14, align: "center", color: C.dim }));
          else if (k === 1) text("possible", x + 90, y + 28, { size: 15, align: "center", color: C.soft });
          else {
            const a = k === 2 ? on(u, 0.6 + j * 0.9 + i * 0.1) : 1, dimmed = k === 3 && !chosen ? 0.35 : 1;
            fade(a * dimmed, () => { box(x + 10, y + 32, 160 * v * a, 5, { stroke: "rgba(0,0,0,0)", fill: chosen && k === 3 ? C.predicted : C.simulated, r: 2 }); text(v.toFixed(3), x + (sel ? 62 : 90), y + 25, { size: 17, mono: true, align: "center" }); });
            if (sel) fade(sel, () => text("FIRE", x + 134, y + 25, { size: 15, weight: 500, align: "center", color: C.predicted }));
          }
        });
      });
    });
  }
  function intelligent(t, motion = t) {
    const k = stageAt(t, RETASK_ENDS), u = t - (k ? RETASK_ENDS[k - 1] : 0);
    chain(t, [
      ["1  Is a look needed?", ["Which object matters most", "right now"], C.simulated],
      ["2  What is possible?", ["Every object, sensor and time,", "then remove the impossible"], C.predicted],
      ["3  What is each worth?", ["One score per option", ""], C.simulated],
      ["4  Which sensor fires?", ["The best set that obeys", "the sensor limits"], C.predicted],
    ], k);
    fade(on(u, 0, 0.6), () => {
      if (k === 0) {
        box(72, 318, 1456, 428);
        [[33741, "9.66 km", "+36.1 km", "3.40 km in 30 min", "Possible manoeuvre or anomaly", 0.826, C.alert, 96], [30802, "6.28 km", "+7.8 km", "3.40 km in 30 min", "None", 0.691, C.predicted, 824]].forEach(([id, sig, grow, miss, flag, score, color, x], i) => fade(on(u, 0.3 + i * 0.5), () => {
          box(x, 342, 680, 330, { stroke: color }); satellite(x + 44, 388, 16, C.text, -0.35); label(`NORAD ${id}`, x + 80, 396, { size: 24 });
          [["Uncertainty now", sig], ["Growth in the next 30 min", grow], ["Predicted close approach", miss], ["Warning flag", flag]].forEach(([h, v], j) => fade(on(u, 1.2 + j * 0.45), () => { const y = 448 + j * 40; text(h, x + 24, y, { color: C.soft }); text(v, x + 656, y, { align: "right", color: j === 3 && v !== "None" ? C.alert : C.text }); line(x + 24, y + 14, x + 656, y + 14); }));
          const a = on(u, 3.2, 1.2); note("Priority (0 to 1)", x + 24, 628); box(x + 200, 614, 340, 18, { stroke: C.line }); box(x + 200, 614, Math.max(2, 340 * score * a), 18, { stroke: color, fill: color, r: 2 }); text((score * a).toFixed(3), x + 656, 630, { size: 24, mono: true, align: "right", color });
        }));
        fade(on(u, 4.6), () => text("33741 is the more urgent, so it gets more weight in the scoring.", 800, 718, { size: 20, align: "center" }));
        return;
      }
      planGrid(u, k, motion);
      if (k === 1) {
        side2("Which options are possible?", [["2 objects × 3 sensors × 3 times = 18 options.", 394, C.text, 20], ["An object must be at least 15° above the sensor's horizon.", 462], ["The optical site in Alaska never sees either object here. At 18:49, object 33741 is still too low in Almaty.", 540]], u);
        fade(on(u, 3.6), () => { text("10", 1050, 700, { size: 46, weight: 300, mono: true, color: C.predicted }); text("options remain", 1124, 698, { color: C.soft }); });
      } else if (k === 2) {
        side2("How one option is scored", [["Example: radar on 33741 at 18:53", 394, C.text]], u);
        [["How much it reduces uncertainty", "+0.450"], ["How urgent the object is", "+0.165"], ["How much it sharpens the close approach", "+0.250"], ["How well the sensor suits the job", "+0.088"], ["Cost of using the sensor", "−0.033"]].forEach(([n, v], i) => fade(on(u, 1.6 + i * 0.6), () => { const y = 442 + i * 42; text(n, 1050, y, { size: 16, color: C.soft }); text(v, 1504, y, { size: 18, mono: true, align: "right", color: i === 4 ? C.alert : C.text }); line(1050, y + 14, 1504, y + 14); }));
        fade(on(u, 4.8), () => { text("Score", 1050, 690, { size: 22 }); text("0.920", 1504, 694, { size: 40, weight: 300, mono: true, align: "right", color: C.simulated }); note("The highest of all 18 options", 1050, 724); });
      } else {
        side2("The decision", [["One sensor can watch only one object at a time, and needs time to turn.", 394], ["The planner tries the allowed combinations and keeps the set with the highest total score.", 470], ["18:49  radar and LiDAR → 30802", 560, C.text], ["18:51  radar and LiDAR → 33741", 592, C.text], ["18:53  radar and LiDAR → 33741", 624, C.text]], u);
        fade(on(u, 5), () => wrap("6 readings planned. After a reading, the estimate changes and the plan can be worked out again.", 1050, 678, 452, { size: 16, color: C.predicted }));
      }
    });
    note("Simulated planning run. No real sensor is commanded.", 800, 766, { align: "center", size: 14 });
  }
  function side2(title, parts, u) {
    box(1024, 318, 504, 428); label(title, 1050, 356, { size: 20 });
    parts.forEach(([s, y, color = C.soft, size = 17], i) => fade(on(u, 0.3 + i * 0.5), () => wrap(s, 1050, y, 452, { size, color })));
  }

  /* Conclusion. Simulated closed-loop benchmark, docs/evidence/closed_loop/trials.csv: 2,000 scenarios,
     8 geometries, 5 km alert threshold. Recall and F1 per strategy are recomputed from that file. */
  const RESULTS = [["None", 46.08, 55.22], ["Random", 66.89, 72.21], ["Round robin", 77.84, 79.18], ["Uncertainty only", 77.43, 78.82], ["EIG (VYOMA)", 80.27, 79.84]];
  const FINAL_ENDS = [8, 17, 25];
  function conclusion(t, motion = t) {
    const k = stageAt(t, FINAL_ENDS), u = t - (k ? FINAL_ENDS[k - 1] : 0);
    const spots = [{ x: 800, y: 505, r: 170 }, { x: 250, y: 440, r: 160 }, { x: 800, y: 420, r: 160 }];
    const from = spots[Math.max(0, k - 1)], to = spots[k], m = on(u, 0, 1.6);
    const v = { x: lerp(from.x, to.x, m), y: lerp(from.y, to.y, m), r: lerp(k ? from.r : 110, to.r, k ? m : on(u, 0, 2)), az: 0.5 + motion * 0.012, el: 0.36 };
    earth(v, motion * 0.06);
    DATA.sats.forEach((s) => { const q = project(orbitAt(s, motion * 120), v); if (!q.hidden) fade((q.front < 0 ? 0.3 : 0.8) * on(t, 0.6), () => dot(q.x, q.y, 1.6, C.public)); });
    if (k === 0) {
      fade(on(u, 0.8), () => { wordmark(800, 185, 380); text("Space Domain Awareness", 800, 292, { size: 24, align: "center", color: C.soft }); });
      [["Accuracy", 85, 72, 360], ["Precision", 79.41, 72, 540], ["Recall", 80.27, 1168, 360], ["F1-score", 79.84, 1168, 540]].forEach(([n, val, x, y], i) => fade(on(u, 2 + i * 0.5), () => {
        box(x, y, 360, 150, { stroke: C.predicted }); text(n, x + 28, y + 42, { size: 20, color: C.soft });
        text(`${(val * on(u, 2.2 + i * 0.5, 1.6)).toFixed(2)}%`, x + 28, y + 108, { size: 54, weight: 300, mono: true, color: C.predicted });
        box(x + 28, y + 126, 304, 6, { stroke: C.line, r: 3 }); box(x + 28, y + 126, Math.max(2, 3.04 * val * on(u, 2.2 + i * 0.5, 1.6)), 6, { stroke: C.predicted, fill: C.predicted, r: 3 });
      }));
      fade(on(u, 4.6), () => text("Intelligent retasking with Expected Information Gain (EIG), at the 5 km screening threshold", 800, 738, { size: 19, align: "center" }));
    } else if (k === 1) {
      fade(on(u, 1), () => {
        box(496, 176, 1032, 420); label("Compared with other strategies", 520, 214, { size: 22 });
        box(1224, 200, 14, 14, { stroke: C.predicted, fill: C.predicted, r: 2 }); note("Recall", 1246, 213); box(1352, 200, 14, 14, { stroke: C.simulated, fill: C.simulated, r: 2 }); note("F1-score", 1374, 213);
        const Y = (p) => 540 - p / 100 * 280;
        [0, 50, 100].forEach((p) => { line(560, Y(p), 1504, Y(p), { color: "rgba(120,145,170,.18)" }); note(`${p}%`, 550, Y(p) + 5, { align: "right", size: 14 }); });
        RESULTS.forEach(([n, rc, f1], i) => {
          const x = 590 + i * 184, ours = i === 4, grow = on(u, 1.4 + i * 0.5, 1);
          [[rc, C.predicted], [f1, C.simulated]].forEach(([val, color], j) => { const h = 280 * val / 100 * grow; box(x + j * 66, 540 - h, 58, Math.max(2, h), { stroke: color, fill: color, r: 2 }); if (grow === 1) text(val.toFixed(1), x + 29 + j * 66, 532 - h, { size: 15, mono: true, align: "center", color: ours ? C.text : C.soft }); });
          text(n, x + 62, 572, { size: 17, weight: ours ? 500 : 400, align: "center", color: ours ? C.text : C.soft });
        });
      });
      [["+18", "more real close approaches caught than Round Robin", C.predicted, 72], ["+15", "more false alerts than Round Robin", C.alert, 560]].forEach(([big, s, color, x], i) => fade(on(u, 4.4 + i * 0.7), () => { box(x, 624, 464, 122, { stroke: color }); text(big, x + 28, 704, { size: 56, weight: 300, mono: true, color }); wrap(s, x + 156, 676, 280, { size: 18, color: C.soft }); }));
      fade(on(u, 6), () => { box(1048, 624, 480, 122, { stroke: C.line }); wrap("Recall gain over Round Robin: measurable. Accuracy and F1-score gains: not statistically significant.", 1072, 662, 436, { size: 18 }); });
    } else {
      [["What it shows", "Intelligent retasking can find more of the potentially hazardous conjunctions in our simulation.", C.predicted, 72, 250], ["The trade-off", "Catching more close approaches also raised more false alerts.", C.simulated, 72, 450], ["What it does not show", "Real-world detection performance. All truth and sensor readings here are simulated.", C.alert, 1128, 250], ["What comes next", "Validation with independent orbit reference data and real sensor measurements.", C.text, 1128, 450]].forEach(([h, s, color, x, y], i) => fade(on(u, 1 + i * 0.9), () => {
        box(x, y, 400, 170, { stroke: color }); label(h, x + 24, y + 42, { size: 21, color }); wrap(s, x + 24, y + 78, 352, { size: 18, color: C.soft });
      }));
      fade(on(u, 4.8, 1.2), () => { wordmark(800, 622, 320); text("See what matters. Decide where to look next.", 800, 724, { size: 22, align: "center" }); });
    }
    note("Simulated benchmark: 2,000 scenarios over 8 encounter geometries.", 800, 768, { align: "center", size: 14 });
  }

  /* 3 */
  function screening(t, motion = t) {
    const s = lerp(-0.95, 0, 1 - (1 - clamp((t - 1) / 9)) ** 2);
    const A = (q) => [541 + 400 * q, 406 - 115 * q + 22 * q * q], B = (q) => [499 + 330 * q, 394 + 150 * q + 22 * q * q];
    const pts = (f, a, b) => Array.from({ length: 41 }, (_, i) => f(lerp(a, b, i / 40)));
    for (const f of [A, B]) { path(pts(f, -1, 1), { color: "rgba(121,207,232,.35)", dash: [6, 7] }); path(pts(f, -1, s), { color: C.predicted, w: 2 }); }
    const a = A(s), b = B(s), sec = s * 60, sep = Math.hypot(3.396, 14.65 * sec), hit = on(t, 9.6);
    const grow = on(t, 18, 3);
    fade(grow, () => {
      for (const q of [a, b]) ellipse(q[0], q[1], lerp(8, 78, grow), lerp(6, 34, grow), -0.3, { fill: "rgba(121,207,232,.13)", stroke: C.predicted, dash: [4, 4] });
      text("Real position could be anywhere nearby (illustrative)", 520, 510, { size: 17, align: "center", color: C.predicted });
    });
    line(...a, ...b, { color: hit > 0.5 ? C.alert : C.soft, w: hit > 0.5 ? 2.5 : 1, dash: hit > 0.5 ? null : [4, 4] });
    sweep(motion - 10, ...a, ...b, C.text);
    satellite(...a, 11, C.text, -0.3); satellite(...b, 11, C.text, 0.45);
    text("30802", a[0] + 28, a[1] - 14, { mono: true, size: 17 }); text("33741", b[0] - 28, b[1] - 14, { mono: true, size: 17, align: "right" });
    fade(hit, () => { line(520, 372, 520, 262, { color: C.alert }); text("Closest approach 3.396 km", 520, 226, { size: 22, weight: 500, align: "center", color: C.alert }); text("7 Dec 2026, 18:53:24 UTC", 520, 252, { size: 17, mono: true, align: "center" }); });
    // Separation through time (straight-line relative motion with the real speed and miss distance)
    const X = (q) => 520 + q * 400, Y = (d) => 745 - d / 880 * 150;
    line(X(-1), 745, X(1), 745); note("60 s before", X(-1), 768); note("Closest approach", X(0), 768, { align: "center" }); note("60 s after", X(1), 768, { align: "right" });
    path(pts((q) => [X(q), Y(Math.hypot(3.396, 14.65 * 60 * q))], -1, 1), { color: "rgba(121,207,232,.35)" });
    path(pts((q) => [X(q), Y(Math.hypot(3.396, 14.65 * 60 * q))], -1, s), { color: C.predicted, w: 2.5 }); dot(X(s), Y(sep), 5, C.text);
    text("Separation", X(-1), 578, { size: 17, color: C.soft }); text(sep > 20 ? `${sep.toFixed(0)} km` : km(sep, 3), X(1), 578, { size: 24, mono: true, align: "right" });

    fade(on(t, 0.8), () => box(1010, 205, 518, 560));
    [["3,158", "objects in the catalogue"], ["5.0 million", "possible pairs"], ["755", "pairs worth a precise check"], ["467", "fast crossings within 10 km"]].forEach(([n, w], i) => fade(on(t, 1.5 + i * 1.8), () => {
      const y = 258 + i * 50; text(n, 1190, y, { size: 30, weight: 300, align: "right", color: i === 3 ? C.predicted : C.text }); text(w, 1212, y - 1, { color: C.soft });
    }));
    fade(on(t, 11), () => { [["Pair", 1034], ["TCA (UTC)", 1216], ["Miss", 1390], ["Speed", 1504]].forEach(([h, x], i) => note(h, x, 474, { align: i > 1 ? "right" : "left" })); line(1034, 484, 1504, 484); });
    [["30809 / 33775", "20:19:17", "0.461", "14.94"], ["35159 / 46441", "17:54:46", "0.524", "12.53"], ["30524 / 38143", "19:04:39", "0.620", "12.85"], ["30802 / 33741", "18:53:24", "3.396", "14.65"]].forEach((r, i) => fade(on(t, 11.6 + i * 0.7), () => {
      const y = 516 + i * 36, o = { size: 17, mono: true, color: i === 3 ? C.alert : C.text };
      text(r[0], 1034, y, o); text(r[1], 1216, y, o); text(r[2] + " km", 1390, y, { ...o, align: "right" }); text(r[3] + " km/s", 1504, y, { ...o, align: "right" });
    }));
    fade(on(t, 15), () => wrap("Pairs listed are from the 7 Dec replay. Distance bands only: public data has no error estimate, so no collision probability is calculated.", 1034, 682, 470, { size: 16, color: C.dim }));
  }

  /* 4 */
  function priorities(t, motion = t) {
    const cols = [["Orbital", "uncertainty"], ["Prediction", "error growth"], ["Conjunction", "relevance"], ["Anomaly", "diagnostics"], ["Track", "lifecycle"]];
    const move = on(t, 12.5, 1.8), X = (i) => 350 + i * 212;
    text("Track", 72, 226, { color: C.soft });
    cols.forEach((c, i) => { const lit = t > 2 + i * 1.8; c.forEach((w, k) => text(w, X(i), 204 + k * 23, { size: 17, weight: 500, color: lit ? C.text : C.dim })); });
    text("Rank", 1528, 226, { align: "right", color: C.soft, alpha: move }); line(72, 244, 1528, 244);
    DATA.tracks.forEach((tr, i) => fade(on(t, 0.3 + i * 0.25), () => {
      const y = 300 + lerp(i, tr.rank, move) * 80, top = tr.rank === 0;
      text(tr.id, 72, y - 4, { size: 21, mono: true, weight: 500 }); text(tr.name, 72, y + 20, { size: 16, color: C.soft });
      tr.v.forEach((val, c) => {
        const p = on(t, 2 + c * 1.8 + i * 0.12, 1);
        box(X(c), y - 8, 160, 8, { fill: "rgba(160,185,205,.13)", stroke: null, r: 2 });
        if (val > 0 && p > 0) box(X(c), y - 8, Math.max(3, 160 * val * p), 8, { fill: C.predicted, stroke: null, r: 2 });
        if (top && val > 0) sweep(motion - 14.3 - c * .45, X(c), y - 4, X(c) + 160 * val, y - 4, C.text, 5);
        text(c === 3 ? "none flagged" : c === 4 ? "confirmed" : val === 0 ? "no close approach" : val.toFixed(2), X(c), y + 20, { size: 16, color: C.soft, alpha: p });
      });
      text(String(tr.rank + 1), 1528, y + 8, { size: 38, weight: 300, align: "right", color: top ? C.predicted : C.text, alpha: move }); line(72, y + 40, 1528, y + 40);
    }));
    fade(on(t, 16), () => {
      box(72, 640, 1456, 122); label("What a diagnostic flag does", 98, 677, { size: 20 });
      wrap("In the replay, 33741 is given a small test velocity change. The detector flags it, and it moves ahead of 30802. A flag is evidence to look again, not proof of a manoeuvre.", 98, 706, 760, { color: C.soft, size: 17 });
      const swap = on(t, 18, 1.4);
      [["33741", "flagged", lerp(1, 0, swap), C.alert], ["30802", "normal", lerp(0, 1, swap), C.text]].forEach(([id, st, r, c]) => {
        const y = 686 + r * 42; text(id, 1000, y, { size: 21, mono: true, color: c }); text(st, 1090, y, { color: c }); text(r < 0.5 ? "observe first" : "observe next", 1504, y, { align: "right", color: C.soft });
      });
    });
  }

  /* 5 */
  const quad = (a, b, c, p) => a * (p - 0.5) * (p - 1) * 2 - b * p * (p - 1) * 4 + c * p * (p - 0.5) * 2; // through three planner points
  const geo = (id, p) => [0, 1, 2].map((k) => quad(...DATA.slots.map((s) => s.geo[id][k]), p));
  const cellAt = (t, i) => on(t, 13.5 + i * 0.42, 0.5);
  function opportunities(t, motion = t) {
    const p = clamp((t - 2) / 11), G = [530, 700];
    fade(on(t, 0.2), () => {
      const v = { x: 850, y: 296, r: 82, az: 128 * RAD, el: 58 * RAD }; earth(v, 0, on(t, 0.2));
      [[43.222, 76.851, "Almaty: radar, LiDAR", 1], [71.29, -156.79, "Utqiagvik: optical", -1]].forEach(([la, lo, n, side]) => {
        const q = project(ground(la, lo), v); dot(q.x, q.y, 5, C.simulated); ellipse(q.x, q.y, 9, 9, 0, { stroke: C.simulated });
        line(q.x, q.y, q.x, side > 0 ? 402 : 206, { color: "rgba(234,184,90,.5)" }); text(n, 850, side > 0 ? 420 : 200, { size: 16, align: "center", color: C.simulated });
      });
    });
    // Sky over Almaty: elevation angles are true, distances are compressed
    const place = (id, q) => { const [az, el, rg] = geo(id, q), d = 130 + rg * 0.14, side = id === 30802 ? 1 : -1; return { az, el, rg, x: G[0] + side * d * Math.cos(el * RAD), y: G[1] - d * Math.sin(el * RAD) }; };
    const m = 15 * RAD, R = 450;
    for (const side of [1, -1]) {
      path([[...G], [G[0] + side * R, G[1]], [G[0] + side * R, G[1] - R * Math.tan(m)]], { close: true, fill: "rgba(240,80,90,.09)", color: null });
      line(...G, G[0] + side * R, G[1] - R * Math.tan(m), { color: "rgba(240,80,90,.6)", dash: [5, 5] });
    }
    line(72, G[1], 990, G[1], { color: C.soft }); text("15° limit", 988, 574, { size: 16, color: C.alert, align: "right" });
    [30802, 33741].forEach((id, k) => {
      const trail = Array.from({ length: 31 }, (_, i) => { const q = place(id, i / 30); return [q.x, q.y]; });
      path(trail, { color: "rgba(121,207,232,.35)", dash: [5, 6] });
      const q = place(id, p), ok = q.el >= 15, c = ok ? C.predicted : C.alert;
      line(G[0], G[1] - 16, q.x, q.y, { color: c, w: 2, dash: ok ? null : [6, 6] }); satellite(q.x, q.y, 10, C.text, k ? 0.35 : -0.35);
      if (ok) sweep(motion - 12.5, G[0], G[1] - 16, q.x, q.y, C.text);
      text(String(id), q.x, q.y - 22, { size: 16, mono: true, align: "center" });
      if (!k) { ellipse(G[0], G[1], 92, 92, 0, { stroke: C.text, from: -q.el * RAD, to: 0 }); text(`${q.el.toFixed(0)}°`, G[0] + 102, G[1] - 12, { size: 17 }); }
      const x = 72 + k * 250; label(`Object ${id}`, x, 224, { size: 19 });
      [["Elevation", `${q.el.toFixed(1)}°`], ["Azimuth", `${((q.az + 360) % 360).toFixed(1)}°`], ["Slant range", `${q.rg.toFixed(0)} km`]].forEach(([n, val], i) => { text(n, x, 258 + i * 30, { size: 17, color: C.soft }); text(val, x + 206, 258 + i * 30, { size: 17, mono: true, align: "right" }); });
      text(ok ? "In view" : "Too low, rejected", x, 354, { size: 17, weight: 500, color: c });
      const cx = 652, cy = 296, a = q.az * RAD; if (!k) { ellipse(cx, cy, 58, 58, 0, { stroke: C.line }); [["N", 0, -68], ["E", 72, 6], ["S", 0, 80], ["W", -72, 6]].forEach(([n, dx, dy]) => note(n, cx + dx, cy + dy, { align: "center" })); }
      line(cx, cy, cx + 52 * Math.sin(a), cy - 52 * Math.cos(a), { color: c, w: 2 }); dot(cx + 52 * Math.sin(a), cy - 52 * Math.cos(a), 4, c);
    });
    sensor("radar", G[0] - 24, G[1] - 16, 16); sensor("lidar", G[0] + 24, G[1] - 16, 16);
    note("Almaty ground station (simulated). Angles true, distances compressed.", 530, 736, { align: "center" });
    // All 18 planner opportunities
    fade(on(t, 12.5), () => {
      box(1030, 205, 498, 560); label("18 possible observations", 1054, 242, { size: 20 }); note("Bar: expected information gain", 1054, 266, { color: C.soft });
      SENSORS.forEach((n, k) => text(NAMES[n], 1204 + k * 106, 300, { size: 17, weight: 500 }));
      let i = 0;
      DATA.slots.forEach((s, r) => [30802, 33741].forEach((id, h) => {
        const y = 336 + (r * 2 + h) * 58 + r * 8; if (!h) note(s.utc, 1054, y - 6, { size: 15 }); text(String(id), 1054, y + 14, { size: 17, mono: true });
        SENSORS.forEach((n, k) => {
          const x = 1204 + k * 106, a = cellAt(t, i), gain = s.eig[id][n]; i += 1;
          fade(a, () => {
            if (gain) { box(x, y - 6, 88, 8, { fill: "rgba(160,185,205,.13)", stroke: null, r: 2 }); box(x, y - 6, 88 * gain / 10.404 * a, 8, { fill: C.predicted, stroke: null, r: 2 }); text(gain.toFixed(1), x, y + 22, { size: 16, mono: true, color: C.soft }); }
            else { line(x, y - 6, x + 14, y + 8, { color: C.alert, w: 2 }); line(x + 14, y - 6, x, y + 8, { color: C.alert, w: 2 }); text("too low", x + 22, y + 7, { size: 16, color: C.alert }); }
          });
        });
      }));
      fade(on(t, 21.5), () => text("8 rejected, 10 feasible", 1054, 740, { size: 21, weight: 500 }));
    });
  }

  /* 6 */
  function retasking(t, motion = t) {
    const steps = ["Select the target", "List opportunities", "Remove infeasible", "Allocate sensors", "Build the schedule"], at = [0.5, 3.5, 8, 12, 15.5];
    steps.forEach((s, i) => { const x = 72 + i * 296, a = on(t, at[i]); line(x, 206, x + 276, 206, { color: C.line, w: 2 }); if (a > 0) line(x, 206, x + 276 * a, 206, { color: C.predicted, w: 3 }); text(s, x, 234, { size: 18, weight: 500, color: a > 0.3 ? C.text : C.dim }); });
    fade(on(t, 0.6), () => {
      label("Targets", 72, 300, { color: C.soft });
      [["33741", "Priority 1", C.predicted], ["30802", "Priority 2", C.text]].forEach(([id, p, c], i) => { box(72, 320 + i * 82, 190, 68, { stroke: i ? C.line : C.predicted }); text(id, 90, 350 + i * 82, { size: 22, mono: true, color: c }); text(p, 90, 374 + i * 82, { size: 16, color: C.soft }); });
    });
    const T = (s) => 330 + (s - 1545) / 300 * 1170, rowY = { optical: 582, radar: 638, lidar: 694 };
    SENSORS.forEach((n, r) => { fade(on(t, 3.5), () => text(NAMES[n], 320, 338 + r * 60, { size: 17, weight: 500, color: C.soft })); fade(on(t, 15), () => { text(NAMES[n], 72, rowY[n] + 28, { size: 18, weight: 500 }); line(330, rowY[n] + 50, 1500, rowY[n] + 50); }); });
    DATA.slots.forEach((s) => fade(on(t, 15), () => { line(T(s.s), 572, T(s.s), 744, { color: C.line, dash: [4, 5] }); text(`${s.utc} UTC`, T(s.s), 766, { size: 16, mono: true, color: C.soft }); }));
    DATA.slots.forEach((s, c) => [30802, 33741].forEach((id, h) => SENSORS.forEach((n, r) => {
      const i = c * 6 + h * 3 + r, feasible = Boolean(s.eig[id][n]), pick = feasible && s.pick === id, x0 = 410 + (c * 2 + h) * 132, y0 = 312 + r * 60;
      let a = on(t, 3.8 + i * 0.13, 0.5); if (!feasible) a *= lerp(1, 0.16, on(t, 8.3 + i * 0.05)); else if (!pick) a *= lerp(1, 0.25, on(t, 12.6));
      const fly = pick ? on(t, 16 + c * 0.7, 1.3) : 0, x = lerp(x0, T(s.s), fly), y = lerp(y0, rowY[n] + 4, fly), won = pick && t > 12.4, rejected = !feasible && t > 8.3;
      fade(a, () => { box(x, y, 117, 42, { stroke: won ? C.simulated : rejected ? C.alert : C.line, fill: won ? "rgba(74,56,20,.9)" : C.panel, lw: won ? 1.6 + .8 * on(t, 18.5) * Math.sin(motion * 1.4 - c * 2) : 1 }); text(String(id), x + 58, y + 28, { size: 18, mono: true, align: "center", color: won ? C.simulated : rejected ? C.alert : C.text }); });
    })));
    [["18", "checked", 3.8, C.text], ["8", "below 15° limit", 8.3, C.alert], ["4", "feasible, not chosen", 12.6, C.soft], ["6", "scheduled", 13.4, C.simulated]].forEach(([n, w, s, c], i) => fade(on(t, s), () => { text(n, 1290, 346 + i * 46, { size: 32, weight: 300, align: "right", color: c }); text(w, 1308, 344 + i * 46, { color: C.soft }); }));
    fade(on(t, 18.5), () => { text("Simulated mission result: 3 LiDAR and 3 Radar observations", 330, 548, { size: 22, weight: 500, color: C.simulated }); text("No real sensor is tasked", 1500, 548, { size: 17, align: "right", color: C.soft }); });
  }

  /* 7 */
  function observations(t, motion = t) {
    const lanes = [["radar", "Range and range-rate (Doppler)", "Noise: 25 m and 0.5 m/s", "Used in the schedule"], ["optical", "Azimuth and elevation angles", "Noise: 15 arcseconds", "Modelled, not used in this schedule"], ["lidar", "Range from two-way light time", "Noise: 15 m", "Used in the schedule"]];
    lanes.forEach(([n, what, noise, used], i) => {
      const y = 262 + i * 176, a = on(t, 0.5 + i * 2.4); fade(a, () => {
        sensor(n, 116, y + 26, 28); text(NAMES[n], 72, y + 92, { size: 20, weight: 500 });
        const beam = on(t, 1.4 + i * 2.4, 1.2), sx = 372, sy = y - 6; line(150, y + 14, lerp(150, sx - 24, beam), lerp(y + 14, sy, beam), { color: C.simulated, w: 1.6, dash: n === "optical" ? [2, 6] : null });
        satellite(sx, sy, 12, C.text, -0.35);
        const pulse = (motion * 0.55 + i * 0.3) % 1; if (beam === 1 && n !== "optical") dot(lerp(150, sx - 24, pulse < 0.5 ? pulse * 2 : 2 - pulse * 2), lerp(y + 14, sy, pulse < 0.5 ? pulse * 2 : 2 - pulse * 2), 4, C.simulated);
        text(what, 470, y - 14, { size: 21, weight: 500 }); text(noise, 470, y + 16, { color: C.soft }); text(used, 470, y + 42, { size: 16, color: n === "optical" ? C.dim : C.simulated });
        // Reference curve with scattered readings (illustrative shape, noise exaggerated)
        const X = (q) => 800 + q * 210, Y = (q) => y + 50 - (n === "optical" ? Math.sin(q * 2.6) * 70 : (1 - (q - 0.5) ** 2 * 3.2) * -60 + 60);
        path(Array.from({ length: 31 }, (_, k) => [X(k / 30), Y(k / 30)]), { color: "rgba(160,185,205,.45)" });
        for (let k = 0; k < 9; k += 1) fade(on(t, 2.4 + i * 2.4 + k * 0.22, 0.3), () => dot(X(k / 8), Y(k / 8) + Math.sin(k * 4.7 + i * 2.1) * 9, 4, C.simulated));
        if (t > 5 + i * 2.4 && n !== "optical") for (let k = 0; k < 4; k += 1) { const q = (motion * 0.32 + k / 4 + i * 0.1) % 1; fade(Math.min(1, q * 6, (1 - q) * 6), () => dot(lerp(1030, 1212, q), lerp(y + 20, 462, ease(q)), 4.5, C.simulated)); }
        if (n === "optical") line(1030, y + 20, 1212, 462, { color: C.line, dash: [3, 7] });
      });
    });
    fade(on(t, 3), () => { box(1216, 352, 312, 220, { stroke: C.predicted }); label("State estimator", 1244, 396, { size: 23 }); wrap("Compares each reading with what the predicted orbit says the sensor should have seen.", 1244, 432, 260, { color: C.soft }); });
    fade(on(t, 9.5), () => { label("How a reading is made", 1216, 634, { color: C.simulated, size: 19 }); wrap("Simulated reference orbit + sensor noise. The estimator sees only the reading, never the reference.", 1216, 664, 312, { color: C.soft }); });
    note("Curves are illustrative and the scatter is exaggerated.", 800, 766);
  }

  /* 8 */
  function estimation(t, motion = t) {
    ["Predict", "Measure", "Residual", "Correct"].forEach((s, i) => { const x = 72 + i * 198, a = on(t, [0.3, 4, 7.5, 11][i]); line(x, 206, x + 182, 206, { w: 2 }); if (a) line(x, 206, x + 182 * a, 206, { color: i === 1 ? C.simulated : C.predicted, w: 3 }); text(s, x, 234, { size: 18, weight: 500, color: a > 0.3 ? C.text : C.dim }); });
    const S = [130, 690], fix = on(t, 11.3, 2.4), P0 = [560, 400], u = [P0[0] - S[0], P0[1] - S[1]], L = Math.hypot(...u), dir = [u[0] / L, u[1] / L], back = 74;
    const now = [P0[0] - dir[0] * back * fix, P0[1] - dir[1] * back * fix], rot = Math.atan2(u[1], u[0]);
    const swell = lerp(0.72, 1, on(t, 0.5, 3.5)), k = lerp(swell, 1.35 / 6.279, fix);
    path([[S[0] - 40, 716], [860, 716]], { color: C.line }); sensor("lidar", S[0], S[1], 20); text("Simulated LiDAR", 72, 744, { size: 16, color: C.simulated });
    path(Array.from({ length: 25 }, (_, i) => [lerp(150, 850, i / 24), 465 - 130 * Math.sin(i / 24 * 2.5 + 0.1)]), { color: "rgba(121,207,232,.22)", dash: [5, 6] });
    for (let i = 3; i >= 1; i -= 1) ellipse(...now, 58 * i * k, 30 * i * k, rot, { fill: "rgba(121,207,232,.07)", stroke: i === 1 ? C.predicted : "rgba(121,207,232,.35)" });
    fade(1 - 0.72 * fix, () => { dot(...P0, 6, C.predicted); text("Predicted", P0[0] + 16, P0[1] - 14, { color: C.predicted }); });
    const M = [P0[0] - dir[0] * back, P0[1] - dir[1] * back], ray = on(t, 4.2, 1.4);
    if (ray > 0) { line(S[0], S[1] - 14, lerp(S[0], M[0], ray), lerp(S[1] - 14, M[1], ray), { color: C.simulated, w: 2 }); fade(on(t, 5.4), () => { ellipse(...S, L - back, L - back, 0, { stroke: C.simulated, w: 2, from: rot - 0.24, to: rot + 0.24 }); text("Measured range", M[0] - 34, M[1] + 74, { color: C.simulated, align: "right", size: 17 }); }); }
    fade(on(t, 7.6) * (1 - 0.6 * fix), () => { const n = [-dir[1] * -46, dir[0] * -46], a = [P0[0] - n[0], P0[1] - n[1]], b = [M[0] - n[0], M[1] - n[1]]; line(...a, ...b, { color: C.text, w: 2 }); line(...P0, ...a, { color: C.line }); line(...M, ...b, { color: C.line }); text("Residual 9.683 km", a[0] + 12, a[1] + 20, { size: 19, weight: 500 }); });
    sweep(motion - 13.7, S[0], S[1] - 14, ...now, C.simulated, 4);
    fade(fix, () => { dot(...now, 6, C.text); text("Updated estimate", now[0] - 22, now[1] - 34, { align: "right", weight: 500 }); });
    fade(on(t, 13), () => { [["Position uncertainty", "6.28 km", "1.35 km"], ["Velocity uncertainty", "6.68 m/s", "1.47 m/s"]].forEach((r, i) => { const y = 640 + i * 34; text(r[0], 430, y, { color: C.soft }); text(r[1], 690, y, { mono: true, align: "right" }); arrow(704, y - 6, 734, y - 6, { color: C.dim }); text(r[2], 836, y, { mono: true, align: "right", color: C.predicted }); }); });
    note("30802, first observation. Uncertainty is 1-sigma. Drawing not to scale.", 860, 744, { align: "right" });
    // Six recorded observations
    fade(on(t, 14.5), () => {
      box(920, 205, 608, 560); label("Uncertainty over six simulated observations", 946, 242, { size: 20 }); note("1-sigma in km, projected to closest approach", 946, 266, { color: C.soft });
      const X = (i) => 990 + i * 82, Y = (v) => 640 - v / 14 * 330, p = clamp((t - 15.5) / 7) * 6;
      [0, 5, 10].forEach((v) => { line(990, Y(v), 1482, Y(v)); text(String(v), 978, Y(v) + 6, { size: 16, mono: true, align: "right", color: C.dim }); });
      for (let i = 0; i <= 6; i += 1) note(i ? String(i) : "Start", X(i), 666, { align: "center" });
      [["a", C.soft, "30802 position", 1.9, 2], ["b", C.predicted, "33741 position", 9.6, 3], ["miss", C.alert, "Miss distance", 6.8, 0]].forEach(([key, c, name]) => {
        const d = DATA.replay[key], n = Math.floor(p), pts = d.slice(0, n + 1).map((v, i) => [X(i), Y(v)]); if (n < 6) pts.push([X(p), Y(lerp(d[n], d[n + 1], p - n))]);
        path(pts, { color: c, w: key === "miss" ? 3 : 2 }); pts.slice(0, n + 1).forEach((q) => dot(...q, 4, c));
        const [lx, ly, al] = key === "a" ? [X(1) + 6, Y(1.436) - 14, "left"] : key === "b" ? [X(2) + 14, Y(12.852) + 6, "left"] : [X(2) + 2, Y(5.66) - 14, "center"]; text(name, lx, ly, { size: 17, color: c, align: al, alpha: on(t, key === "b" ? 18.4 : 17.2) });
      });
      fade(on(t, 23), () => { line(X(0), Y(5.105) - 10, X(1), Y(5.648) - 10, { color: C.text }); wrap("After the first observation, 30802 is known far better, yet miss-distance uncertainty rises from 5.10 to 5.65 km. Better knowledge of one object does not settle the pair.", 946, 698, 556, { size: 17, lead: 1.4 }); });
    });
  }

  /* 9 */
  function reassessment(t, motion = t) {
    const X = (v) => 150 + v * 43, y = 400, p = on(t, 5, 4), miss = lerp(3.410, 22.487, p), sig = lerp(4.998, 1.546, p);
    [[0, 1, "High", "rgba(240,80,90,.20)"], [1, 5, "Medium", "rgba(234,184,90,.13)"], [5, 25, "Low", "rgba(121,207,232,.07)"], [25, 32, "Monitor", "rgba(160,185,205,.05)"]].forEach(([a, b, n, c], i) => { box(X(a), 236, X(b) - X(a), 300, { fill: c, stroke: null, r: 0 }); text(n, i ? (X(a) + X(b)) / 2 : X(0) + 21, 226, { size: 17, align: "center", color: C.soft }); });
    line(X(0), 536, X(32), 536, { color: C.soft }); [0, 5, 10, 15, 20, 25, 30].forEach((v) => { line(X(v), 536, X(v), 544, { color: C.soft }); text(`${v} km`, X(v), 566, { size: 16, mono: true, align: "center", color: C.soft }); });
    fade(on(t, 0.6), () => { satellite(X(0), y, 13, C.text, -0.3); text("30802", X(0) - 8, y + 46, { size: 17, mono: true, align: "center" }); });
    fade(0.4 * p, () => { ellipse(X(3.41), y, 4.998 * 43, 60, 0, { stroke: C.soft, dash: [5, 6], from: -2.35, to: 2.35 }); dot(X(3.41), y, 4, C.soft); text("Before", X(8.6), y - 18, { size: 17, color: C.text }); });
    fade(on(t, 1.5), () => {
      line(X(0) + 24, y, X(miss) - 24, y, { color: C.text });
      sweep(motion - 9, X(0) + 24, y, X(miss) - 24, y, C.predicted, 3);
      const left = Math.min(sig, miss) * 43; // the distance cannot go below zero
      path([[X(miss) - left, y - 46], [X(miss) - left, y + 46]], { color: C.predicted, w: 2 }); path([[X(miss + sig), y - 46], [X(miss + sig), y + 46]], { color: C.predicted, w: 2 });
      box(X(miss) - left, y - 34, left + sig * 43, 68, { fill: "rgba(121,207,232,.17)", stroke: null, r: 0 });
      satellite(X(miss), y, 13, C.predicted, 0.35); text("33741", X(miss), y + 46, { size: 17, mono: true, align: "center" });
      text(`${miss.toFixed(2)} km`, X(Math.max(miss, 4.2)), y - 92, { size: 34, weight: 300, align: "center" }); text(`± ${sig.toFixed(2)} km`, X(Math.max(miss, 4.2)), y - 62, { size: 20, align: "center", color: C.predicted });
    });
    fade(on(t, 11), () => { line(X(22.618), y + 60, X(22.618), 536, { color: C.simulated, w: 2, dash: [5, 4] }); text("Simulated true distance 22.62 km", X(22.618) - 12, 516, { size: 17, align: "right", color: C.simulated }); });
    fade(on(t, 2.5), () => {
      ["Before", "After six"].forEach((h, i) => text(h, 560 + i * 170, 616, { size: 17, align: "right", color: C.soft, alpha: i ? on(t, 9) : 1 })); line(72, 628, 740, 628);
      [["Miss distance", "3.410 km", "22.487 km"], ["Miss-distance uncertainty", "4.998 km", "1.546 km"], ["Distance band", "Medium", "Low"]].forEach((r, i) => { const yy = 660 + i * 36; text(r[0], 72, yy, { color: C.soft }); text(r[1], 560, yy, { mono: true, align: "right" }); text(r[2], 730, yy, { mono: true, align: "right", color: C.predicted, alpha: on(t, 9 + i * 0.5) }); });
    });
    fade(on(t, 12.5), () => { label("Why the distance changed", 830, 616, { size: 20 }); wrap("This replay gives 33741 a 5 m/s test velocity change. The observations let VYOMA find the new path. They improved the information; they did not move the objects or lower the risk themselves.", 830, 648, 698, { color: C.soft, size: 19 }); });
  }

  /* 10 */
  const FLOW = [["Public orbital", "data", "public"], ["Orbit", "propagation", "predicted"], ["Conjunction", "screening", "predicted"], ["Target", "prioritisation", "predicted"], ["Sensor opportunity", "evaluation", "predicted"], ["Intelligent", "retasking", "simulated"], ["Simulated", "observations", "simulated"], ["EKF state", "update", "predicted"], ["Reassessment", "", "predicted"]];
  const END = 19;
  function closing(t, motion = t) {
    const out = on(t, END - 1.5, 1.4), fin = on(t, END - 0.4, 2.4);
    earth({ x: 800, y: lerp(490, 385, fin), r: lerp(112, 235, fin), az: 1.35 + motion * 0.01, el: 0.3 }, motion * 0.03, 1);
    fade(1 - out, () => {
      const P = (deg) => [800 + 560 * Math.cos(deg * RAD), 482 + 222 * Math.sin(deg * RAD)], ang = (i) => -160 + i * 40, head = clamp((t - 1) / 1.45, 0, 9);
      const arc = (a, b, o) => path(Array.from({ length: 81 }, (_, i) => P(lerp(a, b, i / 80))), o);
      arc(ang(0), ang(8), { color: C.line, w: 2 }); if (head > 0) arc(ang(0), ang(Math.min(8, head)), { color: C.predicted, w: 2.5 });
      FLOW.forEach(([a, b, kind], i) => {
        const [x, y] = P(ang(i)), lit = on(t, 0.8 + i * 1.45, 0.7), active = Math.floor(head) === i;
        box(x - 104, y - 33, 208, 66, { fill: "#0a111a", stroke: lit > 0.5 ? C[kind] : C.line, lw: active ? 2.6 : 1.2 });
        const o = { size: 18, weight: 500, align: "center", color: lit > 0.5 ? C.text : C.dim }; if (b) { text(a, x, y - 3, o); text(b, x, y + 19, o); } else text(a, x, y + 6, o);
      });
      fade(on(t, 14), () => { const q = (s) => [(1 - s) ** 2 * 380 + 2 * s * (1 - s) * 660 + s * s * 1120, (1 - s) ** 2 * 540 + 2 * s * (1 - s) * 292 + s * s * 352]; path(Array.from({ length: 41 }, (_, i) => q(i / 40)), { color: C.predicted, dash: [6, 6] }); arrow(...q(0.96), ...q(1), { color: C.predicted }); text("Plan again with better estimates", 640, 356, { size: 17, align: "center", color: C.predicted }); });
    });
    fade(fin, () => { wordmark(800, 668, 400); text("Space Domain Awareness", 800, 800, { size: 24, align: "center", color: C.soft }); });
  }

  const SCENE_LIST = [
    { title: "A crowded orbit", text: "Satellites and debris share the same space, and their paths cross.", kinds: ["public", "predicted"], length: 16, draw: environment,
      beats: [[0, "Each dot is a real catalogued object."], [5, "Every object has a catalogue number and a published orbit."], [10, "When two paths come close, someone must decide whether to look again."]] },
    { title: "Public orbit data comes in", text: "VYOMA starts from published orbit records, not from its own sensors.", kinds: ["public", "predicted", "simulated"], length: 19, draw: ingestion,
      quiet: (t) => 1 - on(t, 0, 0.8),
      beats: [[0, "VYOMA asks CelesTrak for its latest public orbit records."], [2.6, "The records arrive and are stored in the local catalogue."], [7.5, "Each record gives the shape of an orbit at one moment, called its epoch."], [11.5, "It does not say how accurate the orbit is."], [14.5, "Three kinds of information, kept apart from here on."]] },
    { title: "Finding close approaches", text: "Every orbit is predicted forward, and every pair is checked for its closest point.", kinds: ["public", "predicted"], length: 23, draw: screening,
      beats: [[0, "Two objects move along their predicted paths."], [5, "VYOMA tracks the distance between them."], [9.6, "The smallest distance, and its time, define the close approach."], [12, "Close pairs form the screening list."], [18, "3.396 km is a prediction. The real distance could be smaller or larger."]] },
    { title: "Choosing what matters most", text: "Sensor time is limited, so tracked objects are ranked before anything is observed.", kinds: ["predicted", "simulated"], length: 21, draw: priorities,
      beats: [[0, "Four tracks from a simulated tracking run."], [2, "Each is scored on five questions, from 0 to 1."], [12.5, "Together the answers set the order."], [16, "Unusual behaviour can move an object up the list."]] },
    { title: "What can the sensors see?", text: "A sensor can only observe an object that is high enough above its horizon.", kinds: ["predicted", "simulated"], length: 24, draw: opportunities,
      beats: [[0, "Two simulated sites: radar and LiDAR in Almaty, a telescope in Utqiagvik."], [3, "Below 15 degrees the view is rejected. Above it, observation is possible."], [12.5, "Every sensor, object and time is checked."], [21.5, "Feasible options are compared by how much each is expected to teach us."]] },
    { title: "Sending sensors where they help", text: "The planner turns priorities and feasible views into one schedule.", kinds: ["predicted", "simulated"], length: 21, draw: retasking,
      beats: [[0, "33741 is the first priority."], [3.5, "All 18 opportunities are on the table."], [8, "Views that are too low are removed."], [12, "The best remaining combination is chosen, within each sensor's limits."], [15.5, "The result is a timed mission schedule."]] },
    { title: "Simulated sensor readings", text: "This prototype has no real sensors. It creates realistic readings with noise.", kinds: ["simulated", "predicted"], length: 14, draw: observations,
      beats: [[0, "Radar measures distance and closing speed."], [2.9, "A telescope measures direction."], [5.3, "LiDAR measures distance using light."], [9.5, "Readings flow to the estimator. None of this is real telemetry."]] },
    { title: "Learning from each reading", text: "An extended Kalman filter blends the prediction with the new reading.", kinds: ["predicted", "simulated"], length: 26, draw: estimation,
      beats: [[0, "Prediction: where the object should be. The uncertainty grows with time."], [4, "Measurement: the simulated sensor reports a distance."], [7.5, "Residual: the gap between the prediction and the reading."], [11, "Correction: the estimate moves and the uncertainty shrinks."], [15.5, "The cycle repeats for six observations."], [23, "One reading does not improve every measure."]] },
    { title: "Looking at the close approach again", text: "Better orbit estimates give a new distance, with a clearer sense of its uncertainty.", kinds: ["predicted", "simulated"], length: 18, draw: reassessment,
      beats: [[0, "Before observing: close, and very uncertain."], [5, "After six simulated observations, the geometry is recalculated."], [9.5, "The distance band moves from Medium to Low."], [12.5, "VYOMA supports the decision. People still make it."]] },
    { title: "The complete loop", text: "From public orbit data to a better-informed decision.", kinds: ["public", "predicted", "simulated"], length: 21.5, draw: closing, quiet: (t) => on(t, END - 1.5, 1.2),
      beats: [[0, "Public data comes in, and close approaches are found."], [5, "Sensor time goes where it is most useful."], [10, "Simulated readings refine the orbits."], [14, "The new estimates feed the next plan."]] },
    { title: "Predicting where objects will be", text: "Each orbit record passes through physics models that compute future positions.", kinds: ["public", "predicted", "simulated"], length: 26, steps: PREDICT_ENDS, draw: prediction,
      beats: [[0, "Each record from the catalogue goes into a prediction model."], [5.01, "SGP4 turns the record into a position and velocity at any time."], [11.01, "Cowell integration then steps the motion forward from the SGP4 starting state."], [15, "J2 matters: without it, the prediction drifts by 11.6 km in 30 minutes."], [19.01, "A machine-learning model estimates what Cowell + J2 still misses."], [23.5, "It helped one object and not the other, so it makes no decisions."]] },
    { title: "Correcting predictions with sensor readings", text: "A filter combines each prediction with a reading. Two filters are compared here.", kinds: ["public", "predicted", "simulated"], length: 31, steps: FILTER_ENDS, draw: filtering,
      beats: [[0, "The prediction and the sensor readings go into two filters."], [6.01, "The motion is curved, and a basic Kalman filter only handles straight lines."], [10, "The EKF uses the straight line that touches the curve at its estimate."], [15.01, "The UKF keeps the curve and follows a few chosen points through it."], [20, "The points come out, and their average and spread give the new estimate."], [24.01, "On our data the two filters agree closely."]] },
    { title: "Three sensors", text: "Each one measures something different. All three are simulated.", kinds: ["simulated"], length: 13, draw: sensorsOverview,
      beats: [[0, "VYOMA models three kinds of sensor."], [2.6, "A laser measures distance from the time light takes."], [4.8, "A radar measures distance and speed with radio waves."], [8, "Together they cover what one sensor alone cannot."]] },
    { title: "Optical sensor", text: "A telescope sees sunlight reflected from an object.", kinds: ["simulated"], length: 18, steps: SENSOR_ENDS, draw: optical,
      beats: [[0, "Sunlight hits the object and some of it reflects to the telescope."], [6.01, "The telescope measures a direction: azimuth and elevation."], [12.01, "It needs a dark site, a sunlit object and enough height."]] },
    { title: "LiDAR sensor", text: "A laser pulse measures how far away an object is.", kinds: ["simulated"], length: 18, steps: SENSOR_ENDS, draw: lidar,
      beats: [[0, "The station fires a laser pulse and waits for the echo."], [6.01, "Half of the round-trip time, at the speed of light, is the distance."], [12.01, "LiDAR pins down distance very well, but nothing sideways."]] },
    { title: "Radar sensor", text: "Radio waves measure distance and how fast it is changing.", kinds: ["simulated"], length: 18, steps: SENSOR_ENDS, draw: radar,
      beats: [[0, "The dish sends radio waves and listens for the echo."], [6.01, "The shift in frequency shows whether the object is coming or going."], [12.01, "Radar works day and night, within its range."]] },
    { title: "Intelligent retasking", text: "VYOMA decides which sensor should look at which object, and when.", kinds: ["predicted", "simulated"], length: 29, steps: RETASK_ENDS, draw: intelligent,
      beats: [[0, "First: which object needs another look?"], [6.01, "Next: list every possible look, and drop the ones no sensor can see."], [13.01, "Each remaining option gets a score."], [21.01, "The planner fires the sensors that give the most value together."]] },
    { title: "Performance and conclusion", text: "How VYOMA's intelligent retasking performed in our simulation.", kinds: ["predicted", "simulated"], length: 25, steps: FINAL_ENDS, draw: conclusion,
      beats: [[0, "VYOMA: results at the 5 km conjunction screening threshold."], [8.01, "EIG had higher recall and F1-score than the other four strategies."], [17.01, "Useful in simulation; real-world performance still has to be tested."]] },
  ];
  // Presentation order, by position in the list above.
  return [1, 2, 11, 12, 3, 13, 14, 15, 16, 17, 18].map((n) => SCENE_LIST[n - 1]);
})();
