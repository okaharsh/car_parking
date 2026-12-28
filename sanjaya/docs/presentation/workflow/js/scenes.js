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
    const groups = ["Stations", "Weather", "Earth resources", "OneWeb", "GPS", "Galileo", "BeiDou", "Cosmos 1408 debris", "Fengyun 1C debris", "Iridium 33 debris"];
    fade(on(t, 0.3), () => {
      box(72, 205, 290, 400); label("CelesTrak", 96, 244, { size: 22 }); note("Public orbital catalogue", 96, 270, { color: C.soft });
      groups.forEach((n, i) => text(n, 96, 312 + i * 28, { size: 17, color: C.soft, alpha: on(t, 0.8 + i * 0.12) }));
    });
    line(362, 400, 590, 400, { color: C.line });
    const packet = (motion - 2) / 1.5;
    for (let i = Math.max(0, Math.floor(packet) - 1); i <= packet; i += 1) {
      const p = (packet - i) * 1.5 / 2.2; if (p <= 0 || p >= 1) continue;
      const x = lerp(362, 530, ease(p));
      fade(Math.min(1, p * 6, (1 - p) * 6), () => { box(x, 385, 60, 30, { stroke: C.public, fill: "#0c131c", r: 3 }); text("OMM", x + 30, 406, { size: 15, mono: true, align: "center" }); });
    }
    fade(on(t, 3), () => {
      box(590, 205, 400, 400); label("VYOMA reads each record", 614, 244, { size: 20 }); note("OMM for NORAD 30802", 614, 270, { color: C.soft });
      const o = DATA.omm;
      [["Epoch (UTC)", o.EPOCH.slice(0, 19).replace("T", " ")], ["Mean motion", `${o.MEAN_MOTION.toFixed(5)} rev/day`], ["Eccentricity", o.ECCENTRICITY.toFixed(6)], ["Inclination", `${o.INCLINATION.toFixed(3)}°`], ["Drag term B*", o.BSTAR.toExponential(3)]]
        .forEach(([k, val], i) => fade(on(t, 4 + i * 0.5), () => { text(k, 614, 312 + i * 32, { size: 17, color: C.soft }); text(val, 966, 312 + i * 32, { size: 17, mono: true, align: "right" }); }));
      fade(on(t, 7), () => { text("Error estimate", 614, 472, { size: 17, color: C.alert }); text("not provided", 966, 472, { size: 17, color: C.alert, align: "right" }); });
      ["Check", "Remove duplicates", "Store"].forEach((n, i) => {
        const x = [614, 704, 890][i], a = on(t, 8 + i * 0.7);
        text(n, x, 560, { size: 17, weight: 500, color: a > 0.5 ? C.text : C.dim }); if (i) arrow(x - 26, 554, x - 8, 554, { color: C.dim });
      });
    });
    arrow(990, 400, 1040, 400, { color: C.soft, p: on(t, 9.5) });
    fade(on(t, 9.5), () => {
      box(1048, 205, 480, 400); label("Local catalogue", 1070, 244, { size: 20 });
      [["NORAD", 1070], ["Object", 1138], ["Epoch (UTC)", 1300], ["Retrieved", 1420]].forEach(([h, x]) => note(h, x, 280, { size: 15 }));
      DATA.rows.forEach((r, i) => fade(on(t, 10 + i * 0.4), () => {
        const y = 312 + i * 31, o = { size: 14, mono: true };
        text(String(r[0]), 1070, y, o); text(r[1].slice(0, 16), 1138, y, { ...o, color: C.soft });
        text(`${r[2].slice(8, 10)} Dec ${r[2].slice(11, 16)}`, 1300, y, o); text("9 Dec 13:31", 1420, y, { ...o, color: C.soft });
      }));
    });
    [["public", "Public, real", "Catalogue orbits published by CelesTrak, each with an epoch and a retrieval time."],
      ["predicted", "Predicted", "Positions and estimates that VYOMA calculates from those orbits."],
      ["simulated", "Simulated", "Sensor readings and the reference orbit behind them. No real sensor is connected."]].forEach(([k, h, s], i) => fade(on(t, 14.5 + i * 0.9), () => {
      const x = 72 + i * 492; dot(x + 6, 652, 6, C[k]); label(h, x + 24, 658, { color: C[k], size: 20 }); wrap(s, x + 24, 690, 420, { color: C.soft });
    }));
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
      beats: [[0, "CelesTrak publishes orbit records for anyone to use."], [3.5, "Each record gives the shape of an orbit at one moment, called its epoch."], [7, "It does not say how accurate the orbit is."], [9.5, "Checked records fill the local catalogue."], [14.5, "Three kinds of information, kept apart from here on."]] },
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
  ];
  // Presentation order, by position in the list above.
  return [1, 2, 3, 8, 7, 5, 4, 6, 9, 10].map((n) => SCENE_LIST[n - 1]);
})();
