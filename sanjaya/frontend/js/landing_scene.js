// The fixed background of landing.html: Earth, two satellites and an illustrative debris field.
import * as THREE from "three";

const canvas = document.getElementById("space");
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
renderer.setClearColor(0x020408);
const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(32, 1, .1, 100);
camera.position.z = 6;
const still = matchMedia("(prefers-reduced-motion: reduce)");
const SUN = "normalize(vec3(.78,.5,.38))";

let seed = 20261207;
const rnd = () => { seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0; return seed / 4294967296; };

/* Earth: day, night lights and drifting clouds */
const uniforms = { day: { value: null }, night: { value: null }, cloud: { value: null }, clock: { value: 0 } };
const vertexShader = "varying vec3 n,v; varying vec2 st; void main(){st=uv;n=normalMatrix*normal;vec4 p=modelViewMatrix*vec4(position,1.);v=-p.xyz;gl_Position=projectionMatrix*p;}";
const earth = new THREE.Mesh(new THREE.SphereGeometry(1, 128, 80), new THREE.ShaderMaterial({ uniforms, vertexShader, fragmentShader: `
varying vec3 n,v; varying vec2 st;
uniform sampler2D day,night,cloud; uniform float clock;
void main(){
  vec3 N=normalize(n),V=normalize(v),L=${SUN};
  float s=dot(N,L),z=max(dot(N,V),0.),sun=smoothstep(-.12,.4,s);
  vec3 land=texture2D(day,st).rgb;
  float water=smoothstep(.025,.14,land.b-land.r);
  land*=mix(vec3(.80,.90,.88),vec3(.30,.70,.86),water);
  vec2 uv=st+vec2(-clock*.0004,0.);
  float clouds=texture2D(cloud,uv).r,shadow=texture2D(cloud,uv-vec2(.0014,.001)).r;
  vec3 base=mix(land*(1.-.45*shadow),vec3(.90,.96,1.),pow(clouds,.85));
  vec3 c=base*(vec3(.010,.022,.036)+sun*(.40+.68*max(0.,s)));
  vec3 nightRaw=texture2D(night,st).rgb;
  float nLum=dot(nightRaw,vec3(.299,.587,.114));
  // Subtle warm golden-white city clusters with soft cloud-filtered bloom around brighter hubs
  vec2 b1=vec2(.0014,.0028), b2=vec2(.0032,.0064);
  float glow1=(
    dot(texture2D(night,st+vec2( b1.x, 0.)).rgb,vec3(.299,.587,.114))+
    dot(texture2D(night,st+vec2(-b1.x, 0.)).rgb,vec3(.299,.587,.114))+
    dot(texture2D(night,st+vec2( 0., b1.y)).rgb,vec3(.299,.587,.114))+
    dot(texture2D(night,st+vec2( 0.,-b1.y)).rgb,vec3(.299,.587,.114))
  )*.25;
  float glow2=(
    dot(texture2D(night,st+vec2( b2.x, b2.y)).rgb,vec3(.299,.587,.114))+
    dot(texture2D(night,st+vec2(-b2.x, b2.y)).rgb,vec3(.299,.587,.114))+
    dot(texture2D(night,st+vec2( b2.x,-b2.y)).rgb,vec3(.299,.587,.114))+
    dot(texture2D(night,st+vec2(-b2.x,-b2.y)).rgb,vec3(.299,.587,.114))
  )*.25;
  float cityMask=smoothstep(.04,.88,nLum);
  float clusterCore=pow(cityMask,1.08);
  float bloomInner=smoothstep(.12,.72,glow1);
  float bloomOuter=smoothstep(.18,.80,glow2);
  float shimmer=.94+.06*sin(clock*.85+dot(st,vec2(173.1,97.3)))*cos(clock*.53+dot(st,vec2(61.7,139.2)));
  float nightVis=1.-sun;
  vec3 coreTint=mix(vec3(1.,.68,.34),vec3(1.,.92,.78),smoothstep(.20,.78,nLum));
  vec3 bloomTint=vec3(1.,.74,.38);
  c+=coreTint*clusterCore*1.45*shimmer*nightVis*(1.-.72*clouds);
  c+=bloomTint*(bloomInner*.30+bloomOuter*.16)*shimmer*nightVis*(1.-.42*clouds);
  c+=vec3(.8,.9,1.)*pow(max(dot(reflect(-L,N),V),0.),46.)*water*.35*(1.-clouds);
  c+=vec3(.16,.50,.82)*pow(1.-z,2.8)*(.10+sun)+vec3(.62,.83,1.)*pow(1.-z,11.)*(.08+.8*sun);
  gl_FragColor=vec4(c,1.);
}` }));
earth.rotation.order = "ZXY";
scene.add(earth);
scene.add(new THREE.Mesh(new THREE.SphereGeometry(1.11, 96, 64), new THREE.ShaderMaterial({
  vertexShader, transparent: true, depthWrite: false, side: THREE.BackSide, blending: THREE.AdditiveBlending, fragmentShader: `
varying vec3 n,v;
void main(){
  vec3 N=normalize(n),V=normalize(v); float a=dot(N,V),r=max(1.11*sqrt(max(0.,1.-a*a))-1.,0.);
  float l=.06+.94*smoothstep(-.55,.65,dot(normalize(N-V*a),${SUN}));
  gl_FragColor=vec4(vec3(.30,.68,1.),l*(.6*exp(-r*145.)+.28*exp(-r*37.))*(1.-smoothstep(.065,.11,r)));
}` })));

/* Debris: every point follows its own circular orbit, coloured by altitude */
const small = Math.min(innerWidth, innerHeight) < 600;
const COUNT = small ? 5000 : 11000;
const axisA = new Float32Array(COUNT * 3), axisB = new Float32Array(COUNT * 3), orbit = new Float32Array(COUNT * 4);
const A = new THREE.Vector3(), B = new THREE.Vector3(), N = new THREE.Vector3();
for (let i = 0; i < COUNT; i += 1) {
  const c = rnd() * 2 - 1, g = rnd() * Math.PI * 2, s = Math.sqrt(1 - c * c);
  N.set(s * Math.cos(g), c, s * Math.sin(g));
  A.set(rnd() - .5, rnd() - .5, rnd() - .5).cross(N).normalize();
  B.crossVectors(N, A);
  A.toArray(axisA, i * 3); B.toArray(axisB, i * 3);
  const high = Math.pow(rnd(), 1.6);
  orbit.set([1.10 + .17 * high, rnd() * Math.PI * 2, .018 + .012 * rnd(), rnd()], i * 4);
}
const cloudGeometry = new THREE.BufferGeometry();
cloudGeometry.setAttribute("position", new THREE.BufferAttribute(axisA, 3));
cloudGeometry.setAttribute("axisB", new THREE.BufferAttribute(axisB, 3));
cloudGeometry.setAttribute("orbit", new THREE.BufferAttribute(orbit, 4));
const pointer = { value: new THREE.Vector3(0, 0, 0) };   // x, y in CSS pixels from the centre (eased), z = eased strength
const parallax = { value: new THREE.Vector2(0, 0) };     // eased normalized pointer in [-1, 1] for subtle depth parallax
const debrisUniforms = { clock: uniforms.clock, px: { value: 1 }, halfSize: { value: new THREE.Vector2(1, 1) }, pointer, parallax };
const debris = new THREE.Points(cloudGeometry, new THREE.ShaderMaterial({
  uniforms: debrisUniforms, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, vertexShader: `
attribute vec3 axisB; attribute vec4 orbit; uniform float clock,px; uniform vec2 halfSize,parallax; uniform vec3 pointer; varying vec4 tint;
void main(){
  float t=orbit.y+clock*orbit.z;
  vec3 p=orbit.x*(cos(t)*position+sin(t)*axisB);
  float h=(orbit.x-1.10)/.17, lit=.35+.65*smoothstep(-.7,.5,dot(normalize(p),${SUN}));
  vec3 col=mix(vec3(.45,.72,1.),vec3(.95,.93,.86),smoothstep(.0,.45,h)); col=mix(col,vec3(1.,.62,.34),smoothstep(.45,1.,h));
  float front=smoothstep(.2,.9,p.z);                    /* thin out what crosses the disc */
  float depthW=smoothstep(-1.3,1.3,p.z);                /* 0 = distant debris, 1 = foreground debris */
  vec3 pShift=p+vec3(parallax*mix(.012,.042,depthW),0.);
  vec4 basePos=projectionMatrix*(modelViewMatrix*vec4(pShift,1.));
  float distPx=distance(basePos.xy/basePos.w*halfSize,pointer.xy);
  float prox=1.-smoothstep(10.,95.,distPx);
  float near=pointer.z*prox*prox*(3.-2.*prox);          /* soft eased proximity around the cursor */
  vec3 viewPull=vec3(0.,0.,near*mix(.028,.065,depthW)); /* gentle depth shift toward viewer */
  vec4 q=modelViewMatrix*vec4(pShift+viewPull,1.); gl_Position=projectionMatrix*q;
  float alpha=lit*(.35+.65*orbit.w)*mix(.9,.38,front);
  tint=vec4(mix(col,vec3(1.,.99,.96),.52*near)*(1.+.65*near),min(1.,alpha+.58*near));
  float baseSize=1.1+1.5*orbit.w*orbit.w;
  float zoom=1.+near*mix(.05,.12,depthW);               /* subtle 1.05x-1.12x zoom-in */
  gl_PointSize=px*baseSize*zoom;
}`, fragmentShader: "varying vec4 tint; void main(){float d=length(gl_PointCoord-.5);gl_FragColor=vec4(tint.rgb,tint.a*smoothstep(.5,.15,d));}" }));
debris.frustumCulled = false;
scene.add(debris);

/* Stars, far behind everything */
const starPos = new Float32Array(1500 * 3), starCol = new Float32Array(1500 * 3);
for (let i = 0; i < 1500; i += 1) {
  starPos.set([(rnd() - .5) * 90, (rnd() - .5) * 60, -30 - rnd() * 8], i * 3);
  const b = .12 + .6 * Math.pow(rnd(), 4); starCol.set([b * .92, b * .96, b], i * 3);
}
const starGeometry = new THREE.BufferGeometry();
starGeometry.setAttribute("position", new THREE.BufferAttribute(starPos, 3));
starGeometry.setAttribute("color", new THREE.BufferAttribute(starCol, 3));
const starMaterial = new THREE.PointsMaterial({ size: 1.6, sizeAttenuation: false, vertexColors: true, depthWrite: false });
const stars = new THREE.Points(starGeometry, starMaterial);
scene.add(stars);

/* Satellites, placed in screen terms relative to Earth so they stay clear of the text */
const loader = new THREE.TextureLoader();
const satellites = [
  { at: [.74, .93], size: .40, mirror: 1, phase: 0 },
  { at: [.98, -.80], size: .15, mirror: -1, phase: 2.4 },
].map((spec) => {
  const mesh = new THREE.Mesh(new THREE.PlaneGeometry(1, 320 / 466),
    new THREE.MeshBasicMaterial({ transparent: true, depthTest: false, side: THREE.DoubleSide }));
  mesh.renderOrder = 5; mesh.scale.set(spec.size * spec.mirror, spec.size, 1);
  scene.add(mesh);
  return { ...spec, mesh, glow: 0 };
});

let earthRadius = 1;
function resize() {
  const w = canvas.clientWidth, h = canvas.clientHeight, tall = w <= 800 || w <= h;
  const ratio = Math.min(devicePixelRatio, 1.75);
  renderer.setPixelRatio(ratio); renderer.setSize(w, h, false);
  starMaterial.size = 1.5 * ratio; debrisUniforms.px.value = 1.05 * ratio;
  // Earth: a disc on the right of a wide screen, low on a tall one.
  const radius = tall ? Math.min(w * .52, h * .30) : Math.min(h * .40, w * .235);
  const cx = tall ? w * .60 : w * .735, cy = tall ? h * .86 : h * .52;
  satellites[0].at = tall ? [-.30, .02] : [.74, .93];
  satellites[1].mesh.visible = !tall;
  earthRadius = radius; debrisUniforms.halfSize.value.set(w / 2, h / 2);
  camera.aspect = w / h;
  camera.fov = 2 * THREE.MathUtils.radToDeg(Math.atan((h / 2) * .16903 / radius));
  camera.setViewOffset(w, h, w / 2 - cx, h / 2 - cy, w, h);
  resizeComets(w, h, ratio);
}

/* Occasional comets and distant shooting stars on a dedicated transparent 2D layer behind .veil and all UI text */
const cometCanvas = document.getElementById("comets");
const cometCtx = cometCanvas?.getContext("2d") || null;
let cometW = 1, cometH = 1, cometRatio = 1;
let textZones = [];
function updateTextZones() {
  textZones = [];
  const selectors = ["header .wordmark", "main .eyebrow", "main h1", "main .lede", "main .cta"];
  for (const sel of selectors) {
    const el = document.querySelector(sel);
    if (!el) continue;
    const r = el.getBoundingClientRect();
    if (r.width > 0 && r.height > 0) {
      textZones.push({ left: r.left, top: r.top, right: r.right, bottom: r.bottom });
    }
  }
}
function textFadeAt(x, y) {
  if (!textZones.length) return 1;
  const padX = 24;
  const padY = 18;
  const feather = 72;
  let minFactor = 1;
  for (const z of textZones) {
    const dx = Math.max(0, Math.max(z.left - padX - x, x - (z.right + padX)));
    const dy = Math.max(0, Math.max(z.top - padY - y, y - (z.bottom + padY)));
    const dist = Math.hypot(dx, dy);
    if (dist < feather) {
      const k = smooth01(0, feather, dist);
      // Smoothly dim comets down to ~6% behind text so foreground copy stays crystal clear
      const f = 0.06 + 0.94 * k;
      if (f < minFactor) minFactor = f;
    }
  }
  return minFactor;
}
function resizeComets(w, h, ratio) {
  if (!cometCanvas || !cometCtx) return;
  cometW = Math.max(1, w); cometH = Math.max(1, h); cometRatio = ratio;
  cometCanvas.width = Math.round(cometW * ratio);
  cometCanvas.height = Math.round(cometH * ratio);
  cometCtx.setTransform(ratio, 0, 0, ratio, 0, 0);
  updateTextZones();
}
const randRange = (a, b) => a + Math.random() * (b - a);
const smooth01 = (a, b, x) => {
  const k = Math.max(0, Math.min(1, (x - a) / (b - a)));
  return k * k * (3 - 2 * k);
};
function spawnBody(kind) {
  const isComet = kind === "comet";
  const w = cometW, h = cometH;
  const fromLeft = Math.random() < 0.5;
  const angleSign = Math.random() < 0.72 ? 1 : -1; // usually slightly downward, occasionally gently rising
  const tailFrac = isComet ? randRange(0.11, 0.20) : randRange(0.08, 0.15);
  const pad = Math.max(w, h) * 0.18 + 90;
  const sx = fromLeft ? -pad : w + pad;
  const ex = fromLeft ? w + pad : -pad;
  const sy = randRange(h * 0.05, h * 0.78);
  const slope = randRange(0.09, isComet ? 0.34 : 0.44) * angleSign;
  const ey = Math.max(-pad * 0.5, Math.min(h + pad * 0.5, sy + (w + pad * 2) * slope));
  const mx = (sx + ex) * 0.5;
  const my = (sy + ey) * 0.5;
  const bend = randRange(isComet ? 0.04 : 0.015, isComet ? 0.14 : 0.05) * h * (Math.random() < 0.5 ? -1 : 1);
  return {
    kind,
    sx, sy, cx: mx, cy: my + bend, ex, ey,
    age: 0,
    duration: isComet ? randRange(4.2, 6.8) : randRange(0.58, 1.15),
    tailFrac,
    headRadius: isComet ? randRange(2.2, 3.6) : randRange(1.0, 1.6),
    brightness: isComet ? randRange(0.52, 0.85) : randRange(0.32, 0.60),
    parallaxScale: isComet ? randRange(10, 18) : randRange(3, 6),
    seedPhase: Math.random() * Math.PI * 2,
    cyanTint: Math.random() < 0.55 ? [178, 236, 255] : [206, 230, 255],
  };
}
function evalQuad(b, u) {
  const m = 1 - u;
  return {
    x: m * m * b.sx + 2 * m * u * b.cx + u * u * b.ex,
    y: m * m * b.sy + 2 * m * u * b.cy + u * u * b.ey,
  };
}
const MAX_COMETS = 3;
const MAX_METEORS = 3;
const activeComets = [];
const activeMeteors = [];
let nextCometIn = randRange(0.4, 1.2);
let nextMeteorIn = randRange(0.9, 2.2);
function updateComets(dt) {
  if (!cometCtx) return;
  if (still.matches) { activeComets.length = 0; activeMeteors.length = 0; return; }
  for (let i = activeComets.length - 1; i >= 0; i -= 1) {
    activeComets[i].age += dt;
    if (activeComets[i].age >= activeComets[i].duration) activeComets.splice(i, 1);
  }
  for (let i = activeMeteors.length - 1; i >= 0; i -= 1) {
    activeMeteors[i].age += dt;
    if (activeMeteors[i].age >= activeMeteors[i].duration) activeMeteors.splice(i, 1);
  }
  if (activeComets.length < MAX_COMETS && (nextCometIn -= dt) <= 0) {
    activeComets.push(spawnBody("comet"));
    nextCometIn = randRange(2.4, 5.2);
  }
  if (activeMeteors.length < MAX_METEORS && (nextMeteorIn -= dt) <= 0) {
    activeMeteors.push(spawnBody("meteor"));
    nextMeteorIn = randRange(1.6, 3.8);
  }
}
function drawBody(b, t) {
  const u = Math.min(1, Math.max(0, b.age / b.duration));
  const env = smooth01(0, 0.16, u) * (1 - smooth01(0.76, 1, u));
  if (env <= 0.002) return;
  const isComet = b.kind === "comet";
  const shimmer = isComet ? 0.96 + 0.04 * Math.sin(t * 6.5 + b.seedPhase) : 1;
  const baseAlpha = env * b.brightness * shimmer;
  const ox = parallax.value.x * b.parallaxScale;
  const oy = parallax.value.y * -b.parallaxScale * 0.65;
  const [cr, cg, cb] = b.cyanTint;
  const head = evalQuad(b, u);
  const hx = head.x + ox, hy = head.y + oy;
  const tailStart = Math.max(0, u - b.tailFrac);
  const steps = isComet ? 22 : 12;

  cometCtx.save();
  cometCtx.globalCompositeOperation = "lighter";
  cometCtx.lineCap = "round";
  // Render curved fading trail segments, smoothly fading out whenever passing under text
  for (let i = 0; i < steps; i += 1) {
    const k0 = i / steps;
    const k1 = (i + 1) / steps;
    const p0 = evalQuad(b, tailStart + (u - tailStart) * k0);
    const p1 = evalQuad(b, tailStart + (u - tailStart) * k1);
    const x0 = p0.x + ox, y0 = p0.y + oy;
    const x1 = p1.x + ox, y1 = p1.y + oy;
    const segAlpha = baseAlpha * textFadeAt(x1, y1);
    const fade = k1 * k1;
    if (isComet) {
      cometCtx.strokeStyle = `rgba(${cr},${cg},${cb},${(segAlpha * 0.16 * fade).toFixed(4)})`;
      cometCtx.lineWidth = b.headRadius * (0.65 + 2.85 * k1);
      cometCtx.beginPath();
      cometCtx.moveTo(x0, y0);
      cometCtx.lineTo(x1, y1);
      cometCtx.stroke();
    }
    cometCtx.strokeStyle = `rgba(225,246,255,${(segAlpha * (isComet ? 0.56 : 0.48) * fade).toFixed(4)})`;
    cometCtx.lineWidth = Math.max(0.5, b.headRadius * (isComet ? 0.95 : 0.85) * k1);
    cometCtx.beginPath();
    cometCtx.moveTo(x0, y0);
    cometCtx.lineTo(x1, y1);
    cometCtx.stroke();
  }
  // Soft radial glowing coma / head (fades smoothly under foreground text)
  const headAlpha = baseAlpha * textFadeAt(hx, hy);
  if (headAlpha > 0.002) {
    const glowR = b.headRadius * (isComet ? 6.2 : 3.8);
    const grad = cometCtx.createRadialGradient(hx, hy, 0, hx, hy, glowR);
    grad.addColorStop(0, `rgba(255,255,255,${Math.min(1, headAlpha * 1.15).toFixed(4)})`);
    grad.addColorStop(0.22, `rgba(${cr},${cg},${cb},${(headAlpha * (isComet ? 0.72 : 0.55)).toFixed(4)})`);
    grad.addColorStop(0.55, `rgba(120,192,255,${(headAlpha * 0.18).toFixed(4)})`);
    grad.addColorStop(1, "rgba(120,192,255,0)");
    cometCtx.fillStyle = grad;
    cometCtx.beginPath();
    cometCtx.arc(hx, hy, glowR, 0, Math.PI * 2);
    cometCtx.fill();
  }
  cometCtx.restore();
}
function drawComets(t) {
  if (!cometCtx) return;
  cometCtx.clearRect(0, 0, cometW, cometH);
  if (still.matches) return;
  for (const m of activeMeteors) drawBody(m, t);
  for (const c of activeComets) drawBody(c, t);
}

// Hover: soft 400-700ms easing for debris zoom, depth shift, subtle parallax, and satellite highlight.
let hovering = 0, targetPtrX = 0, targetPtrY = 0, targetNormX = 0, targetNormY = 0;
const onScreen = new THREE.Vector3();
function hover(strengthEase, followEase = strengthEase, parallaxEase = strengthEase) {
  pointer.value.z += (hovering - pointer.value.z) * strengthEase;
  pointer.value.x += (targetPtrX - pointer.value.x) * followEase;
  pointer.value.y += (targetPtrY - pointer.value.y) * followEase;
  const ptx = hovering ? targetNormX : 0;
  const pty = hovering ? targetNormY : 0;
  parallax.value.x += (ptx - parallax.value.x) * parallaxEase;
  parallax.value.y += (pty - parallax.value.y) * parallaxEase;
  for (const s of satellites) {
    onScreen.copy(s.mesh.position).project(camera);
    const { x, y } = debrisUniforms.halfSize.value;
    const away = Math.hypot(onScreen.x * x - pointer.value.x, onScreen.y * y - pointer.value.y);
    const target = hovering && away < Math.max(26, earthRadius * s.size * .5) ? 1 : 0;
    s.glow += (target - s.glow) * strengthEase;
    s.mesh.material.color.setScalar(1 + 1.1 * s.glow);
  }
}
addEventListener("pointermove", (event) => {
  if (event.pointerType === "touch") return;
  const w = canvas.clientWidth || 1, h = canvas.clientHeight || 1;
  const px = event.clientX - w / 2;
  const py = h / 2 - event.clientY;
  // Snap eased coordinates only when re-entering from idle so zoom appears smoothly at the cursor.
  if (!hovering && pointer.value.z < 0.02) {
    pointer.value.x = px;
    pointer.value.y = py;
  }
  targetPtrX = px;
  targetPtrY = py;
  targetNormX = Math.max(-1, Math.min(1, px / (w / 2)));
  targetNormY = Math.max(-1, Math.min(1, py / (h / 2)));
  hovering = 1;
  if (still.matches) { hover(1, 1, 1); draw(time); }
}, { passive: true });
document.documentElement.addEventListener("pointerleave", () => {
  hovering = 0;
  if (still.matches) { hover(1, 1, 1); draw(time); }
});

function draw(t) {
  uniforms.clock.value = t;
  earth.rotation.set(.32, 3.05 + t * .016, -.2);
  stars.position.set(parallax.value.x * -.18, parallax.value.y * -.18, 0);
  for (const { mesh, at, phase } of satellites) {
    mesh.position.set(at[0] + .035 * Math.sin(t * .11 + phase), at[1] + .022 * Math.sin(t * .17 + phase * 2), .2);
    mesh.rotation.z = .05 * Math.sin(t * .13 + phase);
  }
  renderer.render(scene, camera);
  drawComets(t);
}

let time = 0, last = 0, frame = 0;
function loop(now) {
  const step = Math.min(.1, Math.max(0, (now - last) / 1000)); last = now;
  time += step;
  // Exponential easing (~450-650ms settle) for natural, jitter-free hover and depth return.
  hover(1 - Math.exp(-step * 4.5), 1 - Math.exp(-step * 5.2), 1 - Math.exp(-step * 3.8));
  updateComets(step);
  draw(time);
  frame = requestAnimationFrame(loop);
}
const logoSvg = document.querySelector("header svg.wordmark");
function syncLogoMotion() {
  if (!logoSvg?.pauseAnimations) return;
  if (still.matches || document.hidden) logoSvg.pauseAnimations();
  else logoSvg.unpauseAnimations();
}
function start() {
  cancelAnimationFrame(frame);
  syncLogoMotion();
  if (still.matches || document.hidden) draw(time);
  else { last = performance.now(); frame = requestAnimationFrame(loop); }
}

const load = async (file) => {
  const texture = await loader.loadAsync(new URL(`../assets/landing/${file}`, import.meta.url).href);
  texture.anisotropy = 8;
  return texture;
};
const [day, night, cloud, satellite] = await Promise.all(["earth_day.jpg", "earth_night.jpg", "earth_cloud.jpg", "satellite.webp"].map(load));
for (const [name, texture] of Object.entries({ day, night, cloud })) { texture.wrapS = THREE.RepeatWrapping; uniforms[name].value = texture; }
satellite.colorSpace = THREE.SRGBColorSpace; 
for (const { mesh } of satellites) { mesh.material.map = satellite; mesh.material.needsUpdate = true; }
resize(); start();
document.fonts?.ready?.then?.(updateTextZones);
canvas.classList.add("ready");
addEventListener("resize", () => { resize(); draw(time); });
document.addEventListener("visibilitychange", start);
still.addEventListener("change", start);
