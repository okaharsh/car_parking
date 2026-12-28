// Drawing helpers. Everything is drawn on a 1600 x 900 stage as a pure function of scene time.
window.D = (() => {
  const C = { text: "#eef3f7", soft: "#a9b8c5", dim: "#738493", line: "rgba(160,185,205,.2)", grid: "rgba(160,185,205,.07)",
    public: "#f3f6f9", predicted: "#79cfe8", simulated: "#eab85a", alert: "#f0505a", panel: "rgba(12,19,28,.86)" };
  const art = document.getElementById("art"), g = art.getContext("2d");
  const clamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v));
  const lerp = (a, b, p) => a + (b - a) * p;
  const ease = (p) => { p = clamp(p); return p * p * (3 - 2 * p); };
  const on = (t, start, len = 0.8) => ease((t - start) / len);

  function fade(alpha, fn) {
    if (alpha <= 0.004) return;
    g.save(); g.globalAlpha *= alpha; fn(); g.restore();
  }
  function text(s, x, y, { size = 18, color = C.text, align = "left", mono = false, weight = 400, alpha = 1 } = {}) {
    fade(alpha, () => {
      g.font = `${weight} ${size}px ${mono ? "Plex, monospace" : "Inter, system-ui, sans-serif"}`;
      g.textAlign = align; g.textBaseline = "alphabetic"; g.fillStyle = color; g.fillText(s, x, y);
    });
  }
  function wrap(s, x, y, width, { size = 18, lead = 1.45, ...rest } = {}) {
    g.font = `${rest.weight || 400} ${size}px ${rest.mono ? "Plex, monospace" : "Inter, system-ui, sans-serif"}`;
    const lines = []; let row = "";
    for (const word of s.split(" ")) {
      const next = row ? `${row} ${word}` : word;
      if (row && g.measureText(next).width > width) { lines.push(row); row = word; } else row = next;
    }
    lines.push(row);
    lines.forEach((l, i) => text(l, x, y + i * size * lead, { size, ...rest }));
    return y + lines.length * size * lead;
  }
  function path(points, { color = C.line, w = 1.5, dash, close = false, fill } = {}) {
    if (points.length < 2) return;
    g.save(); g.beginPath(); points.forEach(([x, y], i) => (i ? g.lineTo(x, y) : g.moveTo(x, y)));
    if (close) g.closePath();
    if (dash) g.setLineDash(dash);
    if (fill) { g.fillStyle = fill; g.fill(); }
    if (color) { g.strokeStyle = color; g.lineWidth = w; g.stroke(); }
    g.restore();
  }
  const line = (x1, y1, x2, y2, opt) => path([[x1, y1], [x2, y2]], opt);
  function ellipse(x, y, rx, ry, rot = 0, { fill, stroke, w = 1.5, dash, from = 0, to = Math.PI * 2 } = {}) {
    g.save(); g.beginPath(); g.ellipse(x, y, Math.max(0, rx), Math.max(0, ry), rot, from, to);
    if (dash) g.setLineDash(dash);
    if (fill) { g.fillStyle = fill; g.fill(); }
    if (stroke) { g.strokeStyle = stroke; g.lineWidth = w; g.stroke(); }
    g.restore();
  }
  const dot = (x, y, r, fill) => ellipse(x, y, r, r, 0, { fill });
  function box(x, y, w, h, { fill = C.panel, stroke = C.line, r = 5, lw = 1 } = {}) {
    g.save(); g.beginPath(); g.roundRect(x, y, w, h, r);
    if (fill) { g.fillStyle = fill; g.fill(); }
    if (stroke) { g.strokeStyle = stroke; g.lineWidth = lw; g.stroke(); }
    g.restore();
  }
  function arrow(x1, y1, x2, y2, { color = C.soft, w = 1.6, p = 1, dash } = {}) {
    if (p <= 0.01) return;
    const x = lerp(x1, x2, p), y = lerp(y1, y2, p), a = Math.atan2(y2 - y1, x2 - x1), k = 9;
    line(x1, y1, x, y, { color, w, dash });
    path([[x - k * Math.cos(a - 0.45), y - k * Math.sin(a - 0.45)], [x, y], [x - k * Math.cos(a + 0.45), y - k * Math.sin(a + 0.45)]], { color, w });
  }
  function satellite(x, y, s, color, rot = -0.5) {
    g.save(); g.translate(x, y); g.rotate(rot); g.strokeStyle = color; g.fillStyle = "#04070c"; g.lineWidth = 1.6;
    for (const side of [-1, 1]) {
      g.beginPath(); g.moveTo(side * s * 0.4, 0); g.lineTo(side * s * 0.65, 0); g.stroke();
      const px = side > 0 ? s * 0.65 : -s * 1.75;
      g.fillRect(px, -s * 0.33, s * 1.1, s * 0.66); g.strokeRect(px, -s * 0.33, s * 1.1, s * 0.66);
      g.beginPath(); g.moveTo(px + s * 0.55, -s * 0.33); g.lineTo(px + s * 0.55, s * 0.33); g.stroke();
    }
    g.fillStyle = color; g.fillRect(-s * 0.4, -s * 0.4, s * 0.8, s * 0.8); g.restore();
  }
  function sensor(kind, x, y, s, color = C.simulated) {
    g.save(); g.translate(x, y); g.strokeStyle = color; g.lineWidth = 2; g.lineCap = "round"; g.lineJoin = "round"; g.beginPath();
    if (kind === "radar") {
      g.moveTo(-s * 0.4, s); g.lineTo(0, s * 0.2); g.lineTo(s * 0.4, s);
      g.moveTo(-s * 0.75, -s * 0.5); g.quadraticCurveTo(-s * 0.45, s * 0.6, s * 0.65, s * 0.3); g.closePath();
      g.moveTo(-s * 0.1, -s * 0.05); g.lineTo(s * 0.4, -s * 0.7);
    } else if (kind === "optical") {
      g.moveTo(-s * 0.4, s); g.lineTo(0, s * 0.1); g.lineTo(s * 0.4, s);
      g.moveTo(-s * 0.75, s * 0.25); g.lineTo(s * 0.45, -s * 0.85); g.lineTo(s * 0.8, -s * 0.45); g.lineTo(-s * 0.55, s * 0.55); g.closePath();
    } else {
      g.rect(-s * 0.6, s * 0.35, s * 1.2, s * 0.65);
      g.moveTo(-s * 0.28, s * 0.35); g.lineTo(-s * 0.05, -s * 0.5); g.lineTo(s * 0.4, -s * 0.38); g.lineTo(s * 0.28, s * 0.35);
    }
    g.stroke(); g.restore();
  }
  const markPath = new Path2D(document.getElementById("mark").getAttribute("d"));
  function wordmark(cx, y, width) {
    const k = width / 119;
    g.save(); g.translate(cx - 60 * k, y); g.scale(k, k); g.strokeStyle = C.text; g.lineWidth = 2; g.miterLimit = 8; g.stroke(markPath); g.restore();
  }

  /* View of space: az and el say where the camera sits, x, y, r place the Earth on the stage. */
  function project([x, y, z], v) {
    const sa = Math.sin(v.az), ca = Math.cos(v.az), se = Math.sin(v.el), ce = Math.cos(v.el);
    const px = -sa * x + ca * y, py = -ca * se * x - sa * se * y + ce * z, pz = ca * ce * x + sa * ce * y + se * z;
    return { x: v.x + px * v.r, y: v.y - py * v.r, front: pz, hidden: pz < 0 && px * px + py * py < 1 };
  }
  const RAD = Math.PI / 180;
  function orbitAt(sat, seconds, offset = 0) {
    const [, , a, inc, raan, u0] = sat, u = u0 * RAD + seconds * Math.sqrt(398600.4418 / (a * 6378.137) ** 3) + offset;
    const cu = Math.cos(u), su = Math.sin(u), ci = Math.cos(inc * RAD), si = Math.sin(inc * RAD), co = Math.cos(raan * RAD), so = Math.sin(raan * RAD);
    return [a * (co * cu - so * su * ci), a * (so * cu + co * su * ci), a * su * si];
  }
  function orbitPath(sat, v, color, p = 1) {
    const n = Math.round(144 * p); let prev = null;
    for (let i = 0; i <= n; i += 1) {
      const q = project(orbitAt(sat, 0, i / 144 * Math.PI * 2), v);
      if (prev && !q.hidden && !prev.hidden) fade(q.front < 0 ? 0.35 : 0.9, () => line(prev.x, prev.y, q.x, q.y, { color, w: 1.5 }));
      prev = q;
    }
  }
  const ground = (lat, lon) => [Math.cos(lat * RAD) * Math.cos(lon * RAD), Math.cos(lat * RAD) * Math.sin(lon * RAD), Math.sin(lat * RAD)];

  /* Earth, ray-cast in one shader. Textures are inlined so the page also opens straight from disk. */
  const earthCanvas = document.getElementById("earth");
  const gl = earthCanvas.getContext("webgl", { alpha: true, premultipliedAlpha: true, antialias: false });
  let program = null, earthReady = false, U = {};
  if (gl) {
    const make = (type, src) => { const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s); return s; };
    program = gl.createProgram();
    gl.attachShader(program, make(gl.VERTEX_SHADER, "attribute vec2 p; void main(){ gl_Position = vec4(p, 0., 1.); }"));
    gl.attachShader(program, make(gl.FRAGMENT_SHADER, `
      precision highp float;
      uniform vec2 res; uniform vec3 disc; uniform vec3 cam; uniform float alpha;
      uniform sampler2D day, night, cloud;
      void main(){
        vec2 s = vec2(gl_FragCoord.x / res.x * 1600., 900. - gl_FragCoord.y / res.y * 900.);
        vec2 d = (s - disc.xy) / disc.z; d.y = -d.y;
        float m = length(d); vec3 L = normalize(vec3(.55, .45, .62));
        vec3 rim = vec3(.30, .66, .95);
        if (m < 1.) {
          vec3 n = vec3(d, sqrt(1. - m * m));
          float sa = sin(cam.x), ca = cos(cam.x), se = sin(cam.y), ce = cos(cam.y);
          vec3 P = vec3(-sa, ca, 0.) * n.x + vec3(-ca * se, -sa * se, ce) * n.y + vec3(ca * ce, sa * ce, se) * n.z;
          vec2 uv = vec2(fract((atan(P.y, P.x) - cam.z) / 6.2831853 + .5), asin(clamp(P.z, -1., 1.)) / 3.1415927 + .5);
          float sun = smoothstep(-.15, .5, dot(n, L));
          vec3 land = texture2D(day, uv).rgb; float cl = texture2D(cloud, uv).r;
          land = mix(vec3(dot(land, vec3(.3, .59, .11))), land, .72) * vec3(.80, .90, .98);
          vec3 c = mix(land, vec3(.86, .92, .97), cl * .8) * (.035 + .88 * sun);
          c += pow(texture2D(night, uv).rgb, vec3(1.5)) * vec3(1.1, .9, .6) * (1. - sun) * (1. - .7 * cl);
          c += rim * pow(1. - n.z, 3.) * (.12 + .7 * sun);
          float a = alpha * smoothstep(1., 1. - 1.6 / disc.z, m);
          gl_FragColor = vec4(c * a, a);
        } else {
          float lit = .15 + .85 * smoothstep(-.6, .7, dot(normalize(vec3(d, .2)), L));
          float a = alpha * lit * (.42 * exp(-(m - 1.) * 34.) + .10 * exp(-(m - 1.) * 11.));
          a *= step(disc.z, 1e5) * (1. - smoothstep(1.25, 1.45, m));
          gl_FragColor = vec4(rim * a, a * .6);
        }
      }`));
    gl.linkProgram(program); gl.useProgram(program);
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    const loc = gl.getAttribLocation(program, "p"); gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
    for (const k of ["res", "disc", "cam", "alpha", "day", "night", "cloud"]) U[k] = gl.getUniformLocation(program, k);
  }
  async function loadEarth() {
    if (!gl) return;
    gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, true);
    await Promise.all(["day", "night", "cloud"].map(async (name, unit) => {
      const img = new Image(); img.src = window.EARTH_TEX[name]; await img.decode();
      gl.activeTexture(gl.TEXTURE0 + unit); gl.bindTexture(gl.TEXTURE_2D, gl.createTexture());
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB, gl.RGB, gl.UNSIGNED_BYTE, img);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      gl.uniform1i(U[name], unit);
    }));
    earthReady = true;
  }
  let earthDrawn = false;
  function earth(v, spin = 0, alpha = 1) {
    earthDrawn = true;
    if (!earthReady) { // plain globe if WebGL is not available
      ellipse(v.x, v.y, v.r, v.r, 0, { fill: "#0b1a2a", stroke: "rgba(121,207,232,.5)" }); return;
    }
    gl.viewport(0, 0, earthCanvas.width, earthCanvas.height);
    gl.uniform2f(U.res, earthCanvas.width, earthCanvas.height); gl.uniform3f(U.disc, v.x, v.y, v.r);
    gl.uniform3f(U.cam, v.az, v.el, spin); gl.uniform1f(U.alpha, alpha); gl.drawArrays(gl.TRIANGLES, 0, 3);
  }

  function resize(scale) {
    for (const c of [art, earthCanvas]) { c.width = Math.max(1, Math.round(1600 * scale)); c.height = Math.max(1, Math.round(900 * scale)); }
  }
  // Fixed star positions, independent phases. Keep the foreground canvas
  // clear over the globe, even when the title dims the WebGL layer.
  const stars = Array.from({ length: 820 }, () => ({
    x: Math.random() * 1600, y: Math.random() * 900,
    radius: .45 + Math.random() ** 4 * 1.15,
    phase: Math.random() * Math.PI * 2, speed: .8 + Math.random() * 1.9
  }));
  function frame(fn, sky = 0, seconds = 0) {
    g.setTransform(art.width / 1600, 0, 0, art.height / 900, 0, 0); g.clearRect(0, 0, 1600, 900); g.globalAlpha = 1;
    if (sky > 0) {
      g.save();
      for (const star of stars) {
        const { x, y, radius, phase, speed } = star;
        if ((x - 800) ** 2 + (y - 450) ** 2 < 354 ** 2) continue;
        const light = .5 + .5 * Math.sin(phase + seconds * speed);
        g.globalAlpha = sky * (.15 + .8 * light);
        g.fillStyle = radius > 1 ? "#edf6ff" : "#a7c7ea";
        g.beginPath(); g.arc(x, y, radius, 0, 2 * Math.PI); g.fill();
      }
      g.restore();
    }
    g.globalAlpha = 1 - sky;
    for (let x = 80; x < 1600; x += 80) line(x, 0, x, 900, { color: C.grid, w: 1 });
    for (let y = 50; y < 900; y += 80) line(0, y, 1600, y, { color: C.grid, w: 1 });
    g.globalAlpha = 1;
    earthDrawn = false; fn();
    if (!earthDrawn && gl) { gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT); }
  }
  return { C, clamp, lerp, ease, on, fade, text, wrap, path, line, ellipse, dot, box, arrow, satellite, sensor, wordmark, project, orbitAt, orbitPath, ground, earth, loadEarth, resize, frame, RAD };
})();
