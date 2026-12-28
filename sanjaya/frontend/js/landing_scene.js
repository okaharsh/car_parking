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
  c+=pow(texture2D(night,st).rgb,vec3(1.4))*vec3(1.3,1.,.68)*(1.-sun)*(1.-.75*clouds);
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
const pointer = { value: new THREE.Vector3(0, 0, 0) };   // x, y in CSS pixels from the centre, z = eased strength
const debrisUniforms = { clock: uniforms.clock, px: { value: 1 }, halfSize: { value: new THREE.Vector2(1, 1) }, pointer };
const debris = new THREE.Points(cloudGeometry, new THREE.ShaderMaterial({
  uniforms: debrisUniforms, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, vertexShader: `
attribute vec3 axisB; attribute vec4 orbit; uniform float clock,px; uniform vec2 halfSize; uniform vec3 pointer; varying vec4 tint;
void main(){
  float t=orbit.y+clock*orbit.z;
  vec3 p=orbit.x*(cos(t)*position+sin(t)*axisB);
  float h=(orbit.x-1.10)/.17, lit=.35+.65*smoothstep(-.7,.5,dot(normalize(p),${SUN}));
  vec3 col=mix(vec3(.45,.72,1.),vec3(.95,.93,.86),smoothstep(.0,.45,h)); col=mix(col,vec3(1.,.62,.34),smoothstep(.45,1.,h));
  float front=smoothstep(.2,.9,p.z);                    /* thin out what crosses the disc */
  tint=vec4(col,lit*(.35+.65*orbit.w)*mix(.9,.38,front));
  vec4 q=modelViewMatrix*vec4(p,1.); gl_Position=projectionMatrix*q;
  float near=pointer.z*smoothstep(75.,8.,distance(gl_Position.xy/gl_Position.w*halfSize,pointer.xy));
  tint=vec4(mix(col,vec3(1.),.3*near),min(1.,tint.a+.5*near));   /* a gentle lift around the cursor */
  gl_PointSize=px*(1.1+1.5*orbit.w*orbit.w+.9*near);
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
scene.add(new THREE.Points(starGeometry, starMaterial));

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
}

// Hover: whatever is under the cursor brightens slightly, easing in and out.
let hovering = 0;
const onScreen = new THREE.Vector3();
function hover(ease) {
  pointer.value.z += (hovering - pointer.value.z) * ease;
  for (const s of satellites) {
    onScreen.copy(s.mesh.position).project(camera);
    const { x, y } = debrisUniforms.halfSize.value;
    const away = Math.hypot(onScreen.x * x - pointer.value.x, onScreen.y * y - pointer.value.y);
    const target = hovering && away < Math.max(26, earthRadius * s.size * .5) ? 1 : 0;
    s.glow += (target - s.glow) * ease;
    s.mesh.material.color.setScalar(1 + 1.1 * s.glow);
  }
}
addEventListener("pointermove", (event) => {
  if (event.pointerType === "touch") return;
  pointer.value.x = event.clientX - canvas.clientWidth / 2;
  pointer.value.y = canvas.clientHeight / 2 - event.clientY;
  hovering = 1;
  if (still.matches) { hover(1); draw(time); }
}, { passive: true });
document.documentElement.addEventListener("pointerleave", () => {
  hovering = 0;
  if (still.matches) { hover(1); draw(time); }
});

function draw(t) {
  uniforms.clock.value = t;
  earth.rotation.set(.32, 3.05 + t * .016, -.2);
  for (const { mesh, at, phase } of satellites) {
    mesh.position.set(at[0] + .035 * Math.sin(t * .11 + phase), at[1] + .022 * Math.sin(t * .17 + phase * 2), .2);
    mesh.rotation.z = .05 * Math.sin(t * .13 + phase);
  }
  renderer.render(scene, camera);
}

let time = 0, last = 0, frame = 0;
function loop(now) {
  const step = Math.min(.1, Math.max(0, (now - last) / 1000)); last = now;
  time += step;
  hover(1 - Math.exp(-step * 7));
  draw(time);
  frame = requestAnimationFrame(loop);
}
function start() {
  cancelAnimationFrame(frame);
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
canvas.classList.add("ready");
addEventListener("resize", () => { resize(); draw(time); });
document.addEventListener("visibilitychange", start);
still.addEventListener("change", start);
