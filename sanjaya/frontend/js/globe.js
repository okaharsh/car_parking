import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { Line2 } from "three/addons/lines/Line2.js";
import { LineGeometry } from "three/addons/lines/LineGeometry.js";
import { LineMaterial } from "three/addons/lines/LineMaterial.js";
import * as satellite from "satellite.js";
import {
  EARTH_RADIUS_KM,
  KM_TO_SCENE,
  EARTH_RADIUS,
  gmstRadians,
  temeToFixedCartesian,
  fixedKmToSceneCoords,
  temeKmToSceneCoords,
  geodeticToFixedSceneCoords,
  generateSgp4TemeOrbit,
  classifyCatalogueRecord,
} from "./orbit_math.js";

export {
  EARTH_RADIUS_KM,
  KM_TO_SCENE,
  EARTH_RADIUS,
  gmstRadians,
  temeToFixedCartesian,
  fixedKmToSceneCoords,
  temeKmToSceneCoords,
  geodeticToFixedSceneCoords,
};

const CAMERA_FOV = 42;
const MIN_CAMERA_DISTANCE = EARTH_RADIUS * 1.18;
const MAX_CAMERA_DISTANCE = EARTH_RADIUS * 8.8;
const DEFAULT_DISPLAY_LIMIT = 200; // Default evenly sampled objects rendered on the 3D globe

const CATEGORY_HEX = {
  satellite: "#68d4df",
  debris: "#d7b56e",
  unknown: "#8ba0ae",
  event: "#9c91db",
  selected: "#9af1f4",
};

export function fixedKmToSceneVector3(fixedKm, target = new THREE.Vector3()) {
  const c = fixedKmToSceneCoords(fixedKm);
  return target.set(c.x, c.y, c.z);
}

export function temeKmToSceneVector3(temeKm, target = new THREE.Vector3()) {
  const c = temeKmToSceneCoords(temeKm);
  return target.set(c.x, c.y, c.z);
}

export function temeToSceneVector3(positionKm, timestamp, target = new THREE.Vector3()) {
  return fixedKmToSceneVector3(temeToFixedCartesian(positionKm, timestamp), target);
}

/**
 * Register KHR_materials_pbrSpecularGlossiness support for Three.js GLTFLoader
 * so legacy glTF 2.0 diffuse textures and factors are preserved cleanly.
 */
class GLTFSpecularGlossinessPlugin {
  constructor(parser) {
    this.parser = parser;
    this.name = "KHR_materials_pbrSpecularGlossiness";
  }

  getMaterialType(materialIndex) {
    const materialDef = this.parser.json.materials?.[materialIndex];
    if (!materialDef?.extensions?.[this.name]) return null;
    return THREE.MeshStandardMaterial;
  }

  extendMaterialParams(materialIndex, materialParams) {
    const materialDef = this.parser.json.materials?.[materialIndex];
    const extension = materialDef?.extensions?.[this.name];
    if (!extension) return Promise.resolve();

    const pending = [];
    const diffuse = extension.diffuseFactor || [1, 1, 1, 1];
    materialParams.color = new THREE.Color().fromArray(diffuse);
    materialParams.opacity = diffuse[3] ?? 1.0;

    const glossiness = extension.glossinessFactor !== undefined ? extension.glossinessFactor : 1.0;
    materialParams.roughness = THREE.MathUtils.clamp(1.0 - glossiness * 0.65, 0.82, 0.94);
    materialParams.metalness = 0.04;

    if (extension.diffuseTexture) {
      pending.push(
        this.parser.assignTexture(materialParams, "map", extension.diffuseTexture, THREE.SRGBColorSpace),
      );
    }
    if (extension.specularGlossinessTexture) {
      pending.push(
        this.parser.assignTexture(materialParams, "roughnessMap", extension.specularGlossinessTexture),
      );
    }
    return Promise.all(pending);
  }
}

function hexToRgba(hex, alpha) {
  const clean = String(hex || "#ffffff").replace("#", "");
  const num = parseInt(clean.length === 3 ? clean.replace(/(.)/g, "$1$1") : clean, 16);
  const r = (num >> 16) & 255;
  const g = (num >> 8) & 255;
  const b = num & 255;
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

function createMarkerTexture(fillHex, ringHex) {
  const size = 128;
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext("2d");
  const c = size / 2;

  // 1. Wide smooth colored outer glow halo (no hard edge)
  const outerGlow = ctx.createRadialGradient(c, c, 0, c, c, c - 2);
  outerGlow.addColorStop(0.0, hexToRgba(ringHex, 0.95));
  outerGlow.addColorStop(0.14, hexToRgba(fillHex, 0.85));
  outerGlow.addColorStop(0.28, hexToRgba(fillHex, 0.42));
  outerGlow.addColorStop(0.52, hexToRgba(fillHex, 0.14));
  outerGlow.addColorStop(0.78, hexToRgba(fillHex, 0.035));
  outerGlow.addColorStop(1.0, hexToRgba(fillHex, 0.0));
  ctx.fillStyle = outerGlow;
  ctx.beginPath();
  ctx.arc(c, c, c - 2, 0, Math.PI * 2);
  ctx.fill();

  // 2. Smooth luminous inner bloom + bright crisp core
  const core = ctx.createRadialGradient(c, c, 0, c, c, c * 0.24);
  core.addColorStop(0.0, "rgba(255, 255, 255, 1.0)");
  core.addColorStop(0.32, hexToRgba(ringHex, 0.95));
  core.addColorStop(0.68, hexToRgba(fillHex, 0.55));
  core.addColorStop(1.0, hexToRgba(fillHex, 0.0));
  ctx.fillStyle = core;
  ctx.beginPath();
  ctx.arc(c, c, c * 0.24, 0, Math.PI * 2);
  ctx.fill();

  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.generateMipmaps = true;
  texture.minFilter = THREE.LinearMipmapLinearFilter;
  texture.magFilter = THREE.LinearFilter;
  return texture;
}

function createStarfield() {
  const starCount = 2400;
  const radius = 240;
  const positions = new Float32Array(starCount * 3);
  const colors = new Float32Array(starCount * 3);

  // Deterministic LCG so starfield layout is stable across reloads
  let seed = 133742;
  const rand = () => {
    seed = (seed * 1664525 + 1013904223) >>> 0;
    return seed / 4294967296;
  };

  for (let i = 0; i < starCount; i++) {
    const u = rand() * 2 - 1;
    const phi = rand() * Math.PI * 2;
    const sinTheta = Math.sqrt(Math.max(0, 1 - u * u));

    positions[i * 3] = radius * sinTheta * Math.cos(phi);
    positions[i * 3 + 1] = radius * u;
    positions[i * 3 + 2] = radius * sinTheta * Math.sin(phi);

    const brightness = 0.35 + Math.pow(rand(), 2.2) * 0.65;
    const tint = rand();
    colors[i * 3] = brightness * (tint < 0.2 ? 0.85 : 1.0);
    colors[i * 3 + 1] = brightness * (tint > 0.85 ? 0.92 : 0.96);
    colors[i * 3 + 2] = brightness * (tint < 0.25 ? 1.0 : 0.92);
  }

  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.BufferAttribute(positions, 3));
  geometry.setAttribute("color", new THREE.BufferAttribute(colors, 3));

  const material = new THREE.PointsMaterial({
    size: 1.5,
    sizeAttenuation: false,
    vertexColors: true,
    transparent: true,
    opacity: 0.88,
    depthWrite: false,
    fog: false,
  });

  const points = new THREE.Points(geometry, material);
  points.name = "StationaryStarfield";
  points.frustumCulled = false;
  points.renderOrder = -10;
  return points;
}

function createAtmosphereEffects(sunDirection) {
  const group = new THREE.Group();
  group.name = "EarthAtmosphere";

  // Subtle inner surface limb haze
  const innerGeo = new THREE.SphereGeometry(EARTH_RADIUS * 1.005, 64, 48);
  const innerMat = new THREE.ShaderMaterial({
    uniforms: {
      uSunDir: { value: sunDirection.clone().normalize() },
      uGlowColor: { value: new THREE.Color("#68d4df") },
    },
    vertexShader: `
      varying vec3 vWorldNormal;
      varying vec3 vWorldPos;
      void main() {
        vec4 worldPos = modelMatrix * vec4(position, 1.0);
        vWorldPos = worldPos.xyz;
        vWorldNormal = normalize(mat3(modelMatrix) * normal);
        gl_Position = projectionMatrix * viewMatrix * worldPos;
      }
    `,
    fragmentShader: `
      uniform vec3 uSunDir;
      uniform vec3 uGlowColor;
      varying vec3 vWorldNormal;
      varying vec3 vWorldPos;
      void main() {
        vec3 viewDir = normalize(cameraPosition - vWorldPos);
        float fresnel = pow(1.0 - max(dot(vWorldNormal, viewDir), 0.0), 4.2);
        float sunWeight = smoothstep(-0.35, 0.6, dot(vWorldNormal, uSunDir)) * 0.72 + 0.28;
        float alpha = fresnel * sunWeight * 0.34;
        gl_FragColor = vec4(uGlowColor, alpha);
      }
    `,
    transparent: true,
    blending: THREE.AdditiveBlending,
    depthWrite: false,
    side: THREE.FrontSide,
  });
  group.add(new THREE.Mesh(innerGeo, innerMat));

  // Outer atmospheric rim glow
  const outerGeo = new THREE.SphereGeometry(EARTH_RADIUS * 1.048, 64, 48);
  const outerMat = new THREE.ShaderMaterial({
    uniforms: {
      uSunDir: { value: sunDirection.clone().normalize() },
      uGlowColor: { value: new THREE.Color("#4fa8e8") },
    },
    vertexShader: `
      varying vec3 vWorldNormal;
      varying vec3 vWorldPos;
      void main() {
        vec4 worldPos = modelMatrix * vec4(position, 1.0);
        vWorldPos = worldPos.xyz;
        vWorldNormal = normalize(mat3(modelMatrix) * normal);
        gl_Position = projectionMatrix * viewMatrix * worldPos;
      }
    `,
    fragmentShader: `
      uniform vec3 uSunDir;
      uniform vec3 uGlowColor;
      varying vec3 vWorldNormal;
      varying vec3 vWorldPos;
      void main() {
        vec3 viewDir = normalize(cameraPosition - vWorldPos);
        float ndotv = max(dot(-vWorldNormal, viewDir), 0.0);
        float outerFade = smoothstep(0.0, 0.31, ndotv);
        float intensity = pow(outerFade, 1.8);
        float sunWeight = smoothstep(-0.4, 0.7, dot(vWorldNormal, uSunDir)) * 0.75 + 0.25;
        float alpha = intensity * sunWeight * 0.42;
        gl_FragColor = vec4(uGlowColor, alpha);
      }
    `,
    transparent: true,
    blending: THREE.AdditiveBlending,
    depthWrite: false,
    side: THREE.BackSide,
  });
  group.add(new THREE.Mesh(outerGeo, outerMat));

  return group;
}

function createFallbackGlobe() {
  const group = new THREE.Group();
  group.name = "FallbackEarth";

  const sphereGeo = new THREE.SphereGeometry(EARTH_RADIUS, 64, 48);
  const sphereMat = new THREE.MeshStandardMaterial({
    color: new THREE.Color("#0c2036"),
    roughness: 0.85,
    metalness: 0.08,
  });
  group.add(new THREE.Mesh(sphereGeo, sphereMat));

  // Subtle latitude/longitude graticule lines for orientation in fallback mode
  const linePositions = [];
  const r = EARTH_RADIUS * 1.002;
  for (let lat = -60; lat <= 60; lat += 30) {
    const phi = THREE.MathUtils.degToRad(lat);
    const y = r * Math.sin(phi);
    const ringR = r * Math.cos(phi);
    for (let lon = 0; lon < 360; lon += 6) {
      const a0 = THREE.MathUtils.degToRad(lon);
      const a1 = THREE.MathUtils.degToRad(lon + 6);
      linePositions.push(ringR * Math.cos(a0), y, -ringR * Math.sin(a0));
      linePositions.push(ringR * Math.cos(a1), y, -ringR * Math.sin(a1));
    }
  }
  for (let lon = 0; lon < 360; lon += 30) {
    const theta = THREE.MathUtils.degToRad(lon);
    for (let lat = -84; lat < 84; lat += 6) {
      const p0 = THREE.MathUtils.degToRad(lat);
      const p1 = THREE.MathUtils.degToRad(lat + 6);
      linePositions.push(
        r * Math.cos(p0) * Math.cos(theta), r * Math.sin(p0), -r * Math.cos(p0) * Math.sin(theta),
        r * Math.cos(p1) * Math.cos(theta), r * Math.sin(p1), -r * Math.cos(p1) * Math.sin(theta),
      );
    }
  }

  const gridGeo = new THREE.BufferGeometry();
  gridGeo.setAttribute("position", new THREE.Float32BufferAttribute(linePositions, 3));
  const gridMat = new THREE.LineBasicMaterial({
    color: 0x2c607d,
    transparent: true,
    opacity: 0.45,
  });
  group.add(new THREE.LineSegments(gridGeo, gridMat));
  return group;
}

function createHeroSatellite() {
  const group = new THREE.Group();
  group.name = "HeroSatellite";

  const busMat = new THREE.MeshStandardMaterial({
    color: new THREE.Color("#cfd9e3"),
    roughness: 0.34,
    metalness: 0.72,
    emissive: new THREE.Color("#182534"),
    emissiveIntensity: 0.55,
  });
  const foilMat = new THREE.MeshStandardMaterial({
    color: new THREE.Color("#e0b264"),
    roughness: 0.3,
    metalness: 0.82,
    emissive: new THREE.Color("#3b280c"),
    emissiveIntensity: 0.45,
  });
  const panelMat = new THREE.MeshStandardMaterial({
    color: new THREE.Color("#244b78"),
    roughness: 0.25,
    metalness: 0.55,
    emissive: new THREE.Color("#0d2238"),
    emissiveIntensity: 0.65,
  });
  const frameMat = new THREE.MeshStandardMaterial({
    color: new THREE.Color("#9db0c2"),
    roughness: 0.42,
    metalness: 0.75,
    emissive: new THREE.Color("#14202c"),
    emissiveIntensity: 0.4,
  });

  // Main spacecraft bus
  const bus = new THREE.Mesh(new THREE.BoxGeometry(0.18, 0.14, 0.22), busMat);
  group.add(bus);

  // Subtle gold MLI thermal wrap on one face
  const foil = new THREE.Mesh(new THREE.BoxGeometry(0.184, 0.08, 0.14), foilMat);
  foil.position.set(0, -0.025, 0.01);
  group.add(foil);

  // Two symmetrical solar wings with connecting booms
  const boomGeo = new THREE.BoxGeometry(0.08, 0.016, 0.016);
  const wingGeo = new THREE.BoxGeometry(0.46, 0.01, 0.17);
  const trimGeo = new THREE.BoxGeometry(0.464, 0.013, 0.008);
  for (const side of [-1, 1]) {
    const boom = new THREE.Mesh(boomGeo, frameMat);
    boom.position.set(side * 0.13, 0, 0);
    group.add(boom);

    const wing = new THREE.Mesh(wingGeo, panelMat);
    wing.position.set(side * 0.39, 0, 0);
    group.add(wing);

    for (const zOff of [-0.084, 0, 0.084]) {
      const rib = new THREE.Mesh(trimGeo, frameMat);
      rib.position.set(side * 0.39, 0, zOff);
      group.add(rib);
    }
  }

  // Nadir comms dish
  const dish = new THREE.Mesh(new THREE.CylinderGeometry(0.055, 0.018, 0.032, 16), busMat);
  dish.rotation.x = Math.PI * 0.5;
  dish.position.set(0, 0.01, 0.13);
  group.add(dish);

  // Optical baffle cylinder
  const baffle = new THREE.Mesh(new THREE.CylinderGeometry(0.028, 0.032, 0.06, 12), frameMat);
  baffle.position.set(0, -0.1, -0.04);
  group.add(baffle);

  return group;
}

function evenlySample(items, count) {
  if (count <= 0 || items.length === 0) return [];
  if (items.length <= count) return items.slice();
  const sampled = [];
  const step = items.length / count;
  for (let i = 0; i < count; i++) {
    sampled.push(items[Math.floor(i * step)]);
  }
  return sampled;
}

export class SanjayaGlobe {
  constructor(containerId) {
    this.containerId = containerId;
    this.container = document.getElementById(containerId);
    if (!this.container) {
      throw new Error(`Globe container #${containerId} not found`);
    }

    this.entities = new Map();
    this.allObjectsByNorad = new Map();
    this.catalogueByNorad = new Map();
    this.satrecCache = new Map();
    this.labelsVisible = true;
    this.showAllLabels = false;
    this.orbitVisible = true;
    this.predictionWindowMode = "1_orbit";
    this.referenceTimestamp = null;
    this.earthRotationY = 0;
    this._initialCameraAligned = false;
    this._lastTrajectoryEpochMs = 0;
    this.lastOrbitValidation = [];
    this.selectedNorad = null;
    this.highlightedNorads = [];
    this.onSelect = null;
    this.modelReport = null;
    this.usedFallback = false;

    this.tooltip = document.querySelector("#globe-tooltip");
    this.labelsContainer = document.querySelector("#globe-labels");
    this.labelElements = new Map();
    this.hoveredNorad = null;

    this.renderer = new THREE.WebGLRenderer({
      antialias: true,
      powerPreference: "high-performance",
      alpha: false,
    });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.setSize(this.container.clientWidth || 800, this.container.clientHeight || 600);
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.08;
    this.container.appendChild(this.renderer.domElement);

    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color("#02050a");

    const width = this.container.clientWidth || 800;
    const height = this.container.clientHeight || 600;
    this.camera = new THREE.PerspectiveCamera(CAMERA_FOV, width / height, 0.05, 500);
    this._setDefaultCameraPose();

    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.target.set(0, 0, 0);
    this.controls.enablePan = false;
    this.controls.enableRotate = true;
    this.controls.enableZoom = true;
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.07;
    this.controls.rotateSpeed = 0.65;
    this.controls.zoomSpeed = 0.85;
    this.controls.minDistance = MIN_CAMERA_DISTANCE;
    this.controls.maxDistance = MAX_CAMERA_DISTANCE;
    this.controls.update();

    this._setupLighting();
    this.starfield = createStarfield();
    this.scene.add(this.starfield);

    this.earthGroup = new THREE.Group();
    this.earthGroup.name = "EarthRoot";
    this.scene.add(this.earthGroup);

    this.stationGroup = new THREE.Group();
    this.stationGroup.name = "GroundStation";
    this.stationGroup.visible = false;
    this.earthGroup.add(this.stationGroup);
    this._stationKey = null;
    this.stationMeta = null;
    this.stationTargetNorad = null;
    this.stationBeamGroup = new THREE.Group();
    this.stationBeamGroup.name = "GroundStationBeam";
    this.stationBeamGroup.visible = false;
    this.scene.add(this.stationBeamGroup);

    this.trackingOverlayGroup = new THREE.Group();
    this.trackingOverlayGroup.name = "MultiTargetTrackingOverlay";
    this.trackingOverlayGroup.visible = false;
    this.scene.add(this.trackingOverlayGroup);

    this.atmosphere = createAtmosphereEffects(this.sunDirection);
    this.scene.add(this.atmosphere);

    this.markersGroup = new THREE.Group();
    this.markersGroup.name = "SatelliteMarkers";
    this.scene.add(this.markersGroup);

    this.trajectoriesGroup = new THREE.Group();
    this.trajectoriesGroup.name = "SelectedTrajectories";
    this.scene.add(this.trajectoriesGroup);

    this.heroSatellite = createHeroSatellite();
    this.heroSatellite.visible = false;
    this.scene.add(this.heroSatellite);
    this._introMode = false;
    this._introStartedMs = performance.now();
    this._heroBasePhase = 0.42;

    this.markerTextures = {
      satellite: createMarkerTexture(CATEGORY_HEX.satellite, "#d5fdff"),
      debris: createMarkerTexture(CATEGORY_HEX.debris, "#ffdf9e"),
      unknown: createMarkerTexture(CATEGORY_HEX.unknown, "#cfdce4"),
      event: createMarkerTexture(CATEGORY_HEX.event, "#e7e2ff"),
      selected: createMarkerTexture(CATEGORY_HEX.selected, "#ffffff"),
    };

    this._cameraTween = null;
    this._pointerDownPos = null;
    this._tempVec = new THREE.Vector3();
    this._tempCamToMarker = new THREE.Vector3();
    this._tempOriginToCam = new THREE.Vector3();

    this._bindEvents();
    this._animate();
  }

  _getDefaultCameraPosition() {
    // 16°E, 18°N at 18,500 km radius in Earth-fixed frame, rotated into TEME at reference epoch
    const lat = THREE.MathUtils.degToRad(18);
    const lon = THREE.MathUtils.degToRad(16);
    const r = 18.5;
    const xEcef = r * Math.cos(lat) * Math.cos(lon);
    const yEcef = r * Math.cos(lat) * Math.sin(lon);
    const zEcef = r * Math.sin(lat);
    const pos = new THREE.Vector3(xEcef, zEcef, -yEcef);
    if (this.earthRotationY) {
      pos.applyAxisAngle(new THREE.Vector3(0, 1, 0), this.earthRotationY);
    }
    return pos;
  }

  _setDefaultCameraPose() {
    this.camera.position.copy(this._getDefaultCameraPosition());
    this.camera.lookAt(0, 0, 0);
  }

  _setupLighting() {
    this.sunDirection = new THREE.Vector3(22, 10, 18).normalize();

    this.sunLight = new THREE.DirectionalLight(0xfff7ea, 2.55);
    this.sunLight.position.copy(this.sunDirection).multiplyScalar(60);
    this.scene.add(this.sunLight);

    this.terminatorFill = new THREE.DirectionalLight(0x4b77a8, 0.48);
    this.terminatorFill.position.set(-28, -8, -22);
    this.scene.add(this.terminatorFill);

    const hemiLight = new THREE.HemisphereLight(0x9bc7ff, 0x101c2d, 0.52);
    this.scene.add(hemiLight);

    const ambientLight = new THREE.AmbientLight(0x3a506b, 0.38);
    this.scene.add(ambientLight);
  }

  _alignEarthToReferenceEpoch() {
    if (!this.referenceTimestamp) return;
    this.earthRotationY = gmstRadians(this.referenceTimestamp);
    this.earthGroup.rotation.y = this.earthRotationY;

    const yAxis = new THREE.Vector3(0, 1, 0);
    this.sunDirection.set(22, 10, 18).normalize().applyAxisAngle(yAxis, this.earthRotationY);
    if (this.sunLight) this.sunLight.position.copy(this.sunDirection).multiplyScalar(60);
    if (this.terminatorFill) {
      this.terminatorFill.position.set(-28, -8, -22).applyAxisAngle(yAxis, this.earthRotationY);
    }
    this.atmosphere?.traverse((obj) => {
      if (obj.material?.uniforms?.uSunDir) {
        obj.material.uniforms.uSunDir.value.copy(this.sunDirection);
      }
    });

    if (!this._initialCameraAligned && !this._introMode) {
      this._initialCameraAligned = true;
      this._setDefaultCameraPose();
      this.controls.update();
    }
  }

  _bindEvents() {
    const canvas = this.renderer.domElement;

    this._onPointerDown = (event) => {
      this._cameraTween = null;
      this._pointerDownPos = { x: event.clientX, y: event.clientY };
    };

    this._onPointerMove = (event) => {
      const rect = canvas.getBoundingClientRect();
      const x = event.clientX - rect.left;
      const y = event.clientY - rect.top;
      const hit = this._pickMarker(x, y, rect.width, rect.height);
      this.hoveredNorad = hit ? String(hit.noradCatId) : null;
      canvas.style.cursor = hit ? "pointer" : "grab";

      if (hit && this.tooltip) {
        this.tooltip.hidden = false;
        this.tooltip.style.left = `${x}px`;
        this.tooltip.style.top = `${y}px`;
        this.tooltip.replaceChildren();
        const title = document.createElement("strong");
        title.textContent = hit.objectName;
        const sub = document.createElement("span");
        sub.textContent = `NORAD ${hit.noradCatId}`;
        this.tooltip.append(title, sub);
      } else if (this.tooltip) {
        this.tooltip.hidden = true;
      }
    };

    this._onPointerLeave = () => {
      this.hoveredNorad = null;
      if (this.tooltip) this.tooltip.hidden = true;
    };

    this._onPointerUp = (event) => {
      if (!this._pointerDownPos) return;
      const dx = event.clientX - this._pointerDownPos.x;
      const dy = event.clientY - this._pointerDownPos.y;
      this._pointerDownPos = null;
      if (Math.hypot(dx, dy) > 5) return;

      const rect = canvas.getBoundingClientRect();
      const hit = this._pickMarker(event.clientX - rect.left, event.clientY - rect.top, rect.width, rect.height);
      if (hit && typeof this.onSelect === "function") {
        this.onSelect(hit.noradCatId);
      }
    };

    canvas.addEventListener("pointerdown", this._onPointerDown);
    canvas.addEventListener("pointermove", this._onPointerMove);
    canvas.addEventListener("pointerleave", this._onPointerLeave);
    canvas.addEventListener("pointerup", this._onPointerUp);

    this._resizeObserver = new ResizeObserver(() => this._handleResize());
    this._resizeObserver.observe(this.container);
  }

  _handleResize() {
    const width = this.container.clientWidth;
    const height = this.container.clientHeight;
    if (!width || !height) return;
    this.camera.aspect = width / height;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(width, height);
    if (this._introMode) {
      this._applyIntroCameraPose();
      this._updateHeroSatellite(0);
    }

    this.trajectoriesGroup.traverse((obj) => {
      if (obj.material?.resolution) {
        obj.material.resolution.set(width, height);
      }
    });
  }

  async loadEarthModel(modelUrl = "./assets/earth/earth.glb", onProgress = null) {
    if (this.stationGroup && this.stationGroup.parent === this.earthGroup) {
      this.earthGroup.remove(this.stationGroup);
    }
    this._clearGroup(this.earthGroup);
    if (this.stationGroup) {
      this.earthGroup.add(this.stationGroup);
    }

    const loader = new GLTFLoader();
    loader.register((parser) => new GLTFSpecularGlossinessPlugin(parser));

    try {
      const gltf = await new Promise((resolve, reject) => {
        loader.load(
          modelUrl,
          resolve,
          (xhr) => {
            if (typeof onProgress === "function" && xhr.lengthComputable && xhr.total > 0) {
              onProgress(Math.min(100, Math.round((xhr.loaded / xhr.total) * 100)));
            }
          },
          reject,
        );
      });

      const root = gltf.scene;
      root.updateMatrixWorld(true);

      const rawBox = new THREE.Box3().setFromObject(root);
      const rawSize = new THREE.Vector3();
      const rawCenter = new THREE.Vector3();
      rawBox.getSize(rawSize);
      rawBox.getCenter(rawCenter);

      const measuredRadius = Math.max(rawSize.x, rawSize.y, rawSize.z) / 2;
      if (!Number.isFinite(measuredRadius) || measuredRadius <= 0) {
        throw new Error("Loaded Earth GLB has empty bounding volume");
      }

      const scaleFactor = EARTH_RADIUS / measuredRadius;
      root.scale.multiplyScalar(scaleFactor);
      root.position.sub(rawCenter.multiplyScalar(scaleFactor));
      root.updateMatrixWorld(true);

      const maxAnisotropy = Math.min(8, this.renderer.capabilities.getMaxAnisotropy());
      const inspectedMaterials = [];
      let meshCount = 0;

      root.traverse((node) => {
        if (!node.isMesh) return;
        meshCount += 1;
        node.receiveShadow = false;
        node.castShadow = false;
        const materials = Array.isArray(node.material) ? node.material : [node.material];
        for (const mat of materials) {
          if (!mat) continue;
          if (mat.map) {
            mat.map.colorSpace = THREE.SRGBColorSpace;
            mat.map.anisotropy = maxAnisotropy;
            mat.map.needsUpdate = true;
          }
          mat.side = THREE.FrontSide;
          mat.needsUpdate = true;
          inspectedMaterials.push({
            name: mat.name,
            type: mat.type,
            hasMap: Boolean(mat.map),
            textureSize: mat.map?.image ? `${mat.map.image.width}x${mat.map.image.height}` : "unknown",
            roughness: mat.roughness,
            metalness: mat.metalness,
          });
        }
      });

      this.earthGroup.add(root);
      this.usedFallback = false;
      this.modelReport = {
        status: "loaded",
        modelUrl,
        meshCount,
        measuredRadius,
        scaleFactor,
        normalizedRadius: EARTH_RADIUS,
        materials: inspectedMaterials,
        asset: gltf.asset || {},
      };
      console.info("[SANJAYA] Loaded Earth GLB:", this.modelReport);
      return { usedFallback: false, modelReport: this.modelReport };
    } catch (error) {
      console.error("[SANJAYA] Failed to load Earth GLB, activating fallback globe:", error);
      const fallback = createFallbackGlobe();
      this.earthGroup.add(fallback);
      this.usedFallback = true;
      this.modelReport = {
        status: "fallback",
        modelUrl,
        error: error?.message || String(error),
      };
      return { usedFallback: true, error: this.modelReport.error, modelReport: this.modelReport };
    }
  }

  classifyObject(record, catalogueRecord) {
    return classifyCatalogueRecord(catalogueRecord || record);
  }

  _selectDisplaySubset(results, catalogueByNorad) {
    const stations = [];
    const oneweb = [];
    const gpsOps = [];
    const galileo = [];
    const beidou = [];
    const weather = [];
    const resource = [];
    const activeOther = [];
    const cosmosDebris = [];
    const iridiumDebris = [];
    const fengyunDebris = [];
    const other = [];

    for (const object of results) {
      const cat = catalogueByNorad.get(String(object.norad_cat_id));
      const groups = (cat?.SOURCE_GROUPS || []).map((g) => String(g).toLowerCase());
      if (groups.includes("stations")) {
        stations.push(object);
      } else if (groups.includes("oneweb")) {
        oneweb.push(object);
      } else if (groups.includes("gps-ops")) {
        gpsOps.push(object);
      } else if (groups.includes("galileo")) {
        galileo.push(object);
      } else if (groups.includes("beidou")) {
        beidou.push(object);
      } else if (groups.includes("weather")) {
        weather.push(object);
      } else if (groups.includes("resource")) {
        resource.push(object);
      } else if (groups.includes("active") || groups.includes("starlink")) {
        activeOther.push(object);
      } else if (groups.includes("cosmos-1408-debris")) {
        cosmosDebris.push(object);
      } else if (groups.includes("iridium-33-debris")) {
        iridiumDebris.push(object);
      } else if (groups.includes("fengyun-1c-debris")) {
        fengyunDebris.push(object);
      } else {
        other.push(object);
      }
    }

    const picked = [
      ...evenlySample(stations, 12),
      ...evenlySample(oneweb, 14),
      ...evenlySample(gpsOps, 5),
      ...evenlySample(galileo, 5),
      ...evenlySample(beidou, 5),
      ...evenlySample(weather, 6),
      ...evenlySample(resource, 8),
      ...evenlySample(activeOther, 5),
      ...cosmosDebris,
      ...evenlySample(iridiumDebris, 12),
      ...evenlySample(fengyunDebris, 26),
    ];

    if (picked.length < DEFAULT_DISPLAY_LIMIT && other.length) {
      picked.push(...evenlySample(other, DEFAULT_DISPLAY_LIMIT - picked.length));
    }
    if (picked.length < DEFAULT_DISPLAY_LIMIT && activeOther.length) {
      picked.push(...evenlySample(activeOther, DEFAULT_DISPLAY_LIMIT - picked.length));
    }
    if (picked.length < DEFAULT_DISPLAY_LIMIT) {
      const pickedIds = new Set(picked.map((obj) => String(obj.norad_cat_id)));
      const remaining = results.filter((obj) => !pickedIds.has(String(obj.norad_cat_id)));
      if (remaining.length) {
        picked.push(...evenlySample(remaining, DEFAULT_DISPLAY_LIMIT - picked.length));
      }
    }

    const deduped = [];
    const seen = new Set();
    for (const obj of picked) {
      const key = String(obj.norad_cat_id);
      if (!seen.has(key)) {
        seen.add(key);
        deduped.push(obj);
      }
      if (deduped.length >= 100) break;
    }
    return deduped;
  }

  plotObjects(positionData, catalogueData) {
    this._clearGroup(this.markersGroup);
    this._clearLabels();
    this.entities.clear();
    this.allObjectsByNorad.clear();
    this.satrecCache.clear();
    this.referenceTimestamp = positionData?.metadata?.generation_timestamp || new Date().toISOString();
    this._alignEarthToReferenceEpoch();
    this.catalogueByNorad = new Map(
      (catalogueData || []).map((record) => [String(record.NORAD_CAT_ID), record]),
    );

    const results = positionData?.results || [];
    for (const object of results) {
      this.allObjectsByNorad.set(String(object.norad_cat_id), object);
    }

    const selectedSubset = this._selectDisplaySubset(results, this.catalogueByNorad);
    for (const object of selectedSubset) {
      this._addObjectMarker(object);
    }
  }

  _addObjectMarker(object) {
    const noradKey = String(object.norad_cat_id);
    if (this.entities.has(noradKey)) {
      return this.entities.get(noradKey);
    }

    const current = object.propagations?.current_utc;
    if (!current?.teme_position_km) return null;

    const catalogueRecord = this.catalogueByNorad.get(noradKey);
    const category = this.classifyObject(object, catalogueRecord);
    // Plot satellite marker directly in TEME inertial scene frame at reference epoch
    const scenePos = temeKmToSceneVector3(current.teme_position_km);

    const material = new THREE.SpriteMaterial({
      map: this.markerTextures[category] || this.markerTextures.unknown,
      sizeAttenuation: false,
      transparent: true,
      depthTest: true,
      depthWrite: false,
    });

    const sprite = new THREE.Sprite(material);
    sprite.position.copy(scenePos);
    const baseScale = category === "debris" ? 0.022 : 0.028;
    sprite.scale.set(baseScale, baseScale, 1);
    sprite.renderOrder = 4;

    const entity = {
      noradCatId: object.norad_cat_id,
      objectName: object.object_name,
      objectCategory: category,
      objectData: object,
      position: scenePos,
      sprite,
      baseScale,
      isStation: (catalogueRecord?.SOURCE_GROUPS || []).includes("stations"),
    };

    this.markersGroup.add(sprite);
    this.entities.set(noradKey, entity);
    return entity;
  }

  _ensureObjectPlotted(noradId, fallbackCatalogueRecord = null) {
    const key = String(noradId);
    if (this.entities.has(key)) return this.entities.get(key);

    let object = this.allObjectsByNorad.get(key);
    if (!object) {
      const catalogueRecord = fallbackCatalogueRecord || this.catalogueByNorad.get(key);
      if (!catalogueRecord) return null;
      if (!this.catalogueByNorad.has(key)) {
        this.catalogueByNorad.set(key, catalogueRecord);
      }
      try {
        const satrec = this._getOrCreateSatrec(key, catalogueRecord);
        const t0Iso = this.referenceTimestamp || new Date().toISOString();
        const pv = satrec ? satellite.propagate(satrec, new Date(t0Iso)) : null;
        if (!pv?.position || !pv?.velocity) return null;
        object = {
          object_name: catalogueRecord.OBJECT_NAME,
          norad_cat_id: catalogueRecord.NORAD_CAT_ID,
          object_id: catalogueRecord.OBJECT_ID,
          propagations: {
            current_utc: {
              timestamp: t0Iso,
              teme_position_km: { x: pv.position.x, y: pv.position.y, z: pv.position.z },
              teme_velocity_km_s: { vx: pv.velocity.x, vy: pv.velocity.y, vz: pv.velocity.z },
            },
          },
        };
        this.allObjectsByNorad.set(key, object);
      } catch (error) {
        console.warn(`[SANJAYA] Could not synthesize SGP4 marker for NORAD ${key}:`, error);
        return null;
      }
    }
    return this._addObjectMarker(object);
  }

  _updateMarkerStyles() {
    const selectedKey = this.selectedNorad != null ? String(this.selectedNorad) : null;
    const highlightedSet = new Set(this.highlightedNorads.map((id) => String(id)));

    for (const [key, entity] of this.entities.entries()) {
      const isEvent = highlightedSet.has(key);
      const isSelected = key === selectedKey;

      if (isEvent) {
        entity.sprite.material.map = this.markerTextures.event;
        entity.sprite.scale.set(0.042, 0.042, 1);
        entity.sprite.renderOrder = 6;
      } else if (isSelected) {
        entity.sprite.material.map = this.markerTextures.selected;
        entity.sprite.scale.set(0.04, 0.04, 1);
        entity.sprite.renderOrder = 6;
      } else {
        entity.sprite.material.map = this.markerTextures[entity.objectCategory] || this.markerTextures.unknown;
        entity.sprite.scale.set(entity.baseScale, entity.baseScale, 1);
        entity.sprite.renderOrder = 4;
      }
      entity.sprite.material.needsUpdate = true;
    }
  }

  _getOrCreateSatrec(noradKey, catalogueRecord) {
    if (this.satrecCache.has(noradKey)) return this.satrecCache.get(noradKey);
    if (!catalogueRecord) return null;
    const satrec = satellite.json2satrec(catalogueRecord);
    this.satrecCache.set(noradKey, satrec);
    return satrec;
  }

  _generateSgp4OrbitSamples(objectData, catalogueRecord) {
    const noradKey = String(objectData.norad_cat_id);
    const current = objectData.propagations?.current_utc;
    const t0Iso = current?.timestamp || this.referenceTimestamp || new Date().toISOString();

    let satrec = null;
    try {
      satrec = this._getOrCreateSatrec(noradKey, catalogueRecord);
    } catch (error) {
      console.warn(`[SANJAYA] json2satrec failed for NORAD ${noradKey}, falling back to cached orbit_samples:`, error);
    }

    if (satrec) {
      const generated = generateSgp4TemeOrbit({
        satelliteLib: satellite,
        satrec,
        catalogueRecord,
        t0Iso,
        markerTemeKm: current?.teme_position_km || null,
        windowMode: this.predictionWindowMode,
        earthGmstDeg: Number(THREE.MathUtils.radToDeg(this.earthRotationY).toFixed(4)),
      });
      if (generated) {
        return { points: generated.scenePoints, validation: generated.validation };
      }
    }

    // Fallback if OMM record is unavailable: use precomputed SGP4 TEME orbit_samples
    const fallbackSamples = objectData.orbit_samples || [];
    const points = [];
    for (const state of fallbackSamples) {
      if (!state?.teme_position_km) continue;
      points.push(temeKmToSceneCoords(state.teme_position_km));
    }
    return {
      points,
      validation: {
        noradCatId: objectData.norad_cat_id,
        objectName: objectData.object_name,
        frame: "TEME_INERTIAL",
        source: "cached_orbit_samples",
        sampleCount: points.length,
      },
    };
  }

  _buildTrajectoryLine(objectData, colorHex, glowHex) {
    const catalogueRecord = this.catalogueByNorad.get(String(objectData.norad_cat_id));
    const { points, validation } = this._generateSgp4OrbitSamples(objectData, catalogueRecord);
    if (points.length < 2) return null;

    const flatPositions = new Float32Array(points.length * 3);
    for (let i = 0; i < points.length; i++) {
      flatPositions[i * 3] = points[i].x;
      flatPositions[i * 3 + 1] = points[i].y;
      flatPositions[i * 3 + 2] = points[i].z;
    }

    const width = this.container.clientWidth || 800;
    const height = this.container.clientHeight || 600;
    const resolution = new THREE.Vector2(width, height);

    const group = new THREE.Group();

    const glowGeo = new LineGeometry();
    glowGeo.setPositions(flatPositions);
    const glowMat = new LineMaterial({
      color: new THREE.Color(glowHex || colorHex).getHex(),
      linewidth: 6.0,
      transparent: true,
      opacity: 0.24,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
      depthTest: true,
      resolution,
    });
    const glowLine = new Line2(glowGeo, glowMat);
    glowLine.renderOrder = 2;
    group.add(glowLine);

    const coreGeo = new LineGeometry();
    coreGeo.setPositions(flatPositions);
    const coreMat = new LineMaterial({
      color: new THREE.Color(colorHex).getHex(),
      linewidth: 2.2,
      transparent: true,
      opacity: 0.94,
      depthWrite: false,
      depthTest: true,
      resolution: resolution.clone(),
    });
    const coreLine = new Line2(coreGeo, coreMat);
    coreLine.renderOrder = 3;
    group.add(coreLine);

    group.userData.validation = validation;
    return group;
  }

  _renderTrajectoriesFor(noradIds, styles = [{ color: "#68d4df", glow: "#9af1f4" }]) {
    this._clearGroup(this.trajectoriesGroup);
    this.lastOrbitValidation = [];
    this._lastTrajectoryEpochMs = this.referenceTimestamp ? new Date(this.referenceTimestamp).getTime() : Date.now();
    noradIds.forEach((noradId, idx) => {
      const entity = this._ensureObjectPlotted(noradId);
      if (!entity?.objectData) return;
      const style = styles[idx] || styles[0];
      const trajectory = this._buildTrajectoryLine(entity.objectData, style.color, style.glow);
      if (trajectory) {
        this.trajectoriesGroup.add(trajectory);
        if (trajectory.userData.validation) {
          this.lastOrbitValidation.push(trajectory.userData.validation);
        }
      }
    });
    this.trajectoriesGroup.visible = !this._introMode && this.orbitVisible;
  }

  /**
   * Continuously update plotted satellite markers and Earth sidereal orientation to current UTC
   * without reloading the Earth model or resetting the camera.
   */
  updateLivePositions(utcDate, serverPositionsByNorad = null) {
    const date = utcDate instanceof Date ? utcDate : new Date(utcDate);
    const utcIso = date.toISOString();
    this.referenceTimestamp = utcIso;
    this._alignEarthToReferenceEpoch();

    for (const [key, entity] of this.entities.entries()) {
      const catalogueRecord = this.catalogueByNorad.get(key);
      let posKm = null;
      let velKmS = null;

      if (catalogueRecord) {
        try {
          const satrec = this._getOrCreateSatrec(key, catalogueRecord);
          const pv = satrec ? satellite.propagate(satrec, date) : null;
          if (
            pv?.position
            && Number.isFinite(pv.position.x)
            && Number.isFinite(pv.position.y)
            && Number.isFinite(pv.position.z)
          ) {
            posKm = { x: pv.position.x, y: pv.position.y, z: pv.position.z };
            if (pv.velocity) {
              velKmS = { vx: pv.velocity.x, vy: pv.velocity.y, vz: pv.velocity.z };
            }
          }
        } catch {
          // Fall back to backend-propagated state below if available
        }
      }

      if (!posKm && serverPositionsByNorad?.has(key)) {
        const srv = serverPositionsByNorad.get(key)?.propagations?.current_utc;
        if (srv?.teme_position_km) {
          posKm = srv.teme_position_km;
          velKmS = srv.teme_velocity_km_s || null;
        }
      }

      if (!posKm) continue;
      const c = temeKmToSceneCoords(posKm);
      entity.position.set(c.x, c.y, c.z);
      entity.sprite.position.set(c.x, c.y, c.z);

      if (!entity.objectData.propagations) entity.objectData.propagations = {};
      entity.objectData.propagations.current_utc = {
        timestamp: utcIso,
        teme_position_km: posKm,
        teme_velocity_km_s: velKmS || entity.objectData.propagations.current_utc?.teme_velocity_km_s || null,
      };
    }

    // Re-anchor active trajectory epoch periodically so the marker remains on the predicted curve
    if (
      (this.selectedNorad != null || this.highlightedNorads.length > 0)
      && Math.abs(date.getTime() - this._lastTrajectoryEpochMs) >= 30000
    ) {
      if (this.highlightedNorads.length > 0) {
        this.highlightObjects(this.highlightedNorads);
      } else if (this.selectedNorad != null) {
        this.showTrajectory(this.selectedNorad);
      }
    }

    if (this.stationGroup?.visible && this.stationTargetNorad) {
      this._renderStationObservationBeam();
    }
  }

  /**
   * Update catalogue and position records in-place after a provider refresh
   * while preserving the Earth scene, camera, and current selection.
   */
  updateCatalogueData(positionData, catalogueData) {
    this.satrecCache.clear();
    this.catalogueByNorad = new Map(
      (catalogueData || []).map((record) => [String(record.NORAD_CAT_ID), record]),
    );
    for (const object of positionData?.results || []) {
      this.allObjectsByNorad.set(String(object.norad_cat_id), object);
      const existing = this.entities.get(String(object.norad_cat_id));
      if (existing) {
        existing.objectData = object;
      }
    }
    this.updateLivePositions(new Date(positionData?.metadata?.generation_timestamp || Date.now()));
    if (this.highlightedNorads.length > 0) {
      this.highlightObjects(this.highlightedNorads);
    } else if (this.selectedNorad != null) {
      this.showTrajectory(this.selectedNorad);
    }
  }

  showTrajectory(noradId, fallbackCatalogueRecord = null) {
    this.selectedNorad = String(noradId);
    this.highlightedNorads = [];
    const entity = this._ensureObjectPlotted(noradId, fallbackCatalogueRecord);
    this._updateMarkerStyles();
    if (!entity?.objectData) {
      this._clearGroup(this.trajectoriesGroup);
      this.lastOrbitValidation = [];
      return;
    }
    this._renderTrajectoriesFor([noradId], [{ color: "#68d4df", glow: "#9af1f4" }]);
  }

  highlightObjects(noradIds) {
    this.highlightedNorads = (noradIds || []).map((id) => Number(id));
    for (const id of this.highlightedNorads) {
      this._ensureObjectPlotted(id);
    }
    this._updateMarkerStyles();

    if (this.highlightedNorads.length > 0) {
      this._renderTrajectoriesFor(this.highlightedNorads, [
        { color: "#b7a8ff", glow: "#9c91db" },
        { color: "#ffcf70", glow: "#d7b56e" },
      ]);
    } else if (this.selectedNorad != null) {
      this._renderTrajectoriesFor([this.selectedNorad], [{ color: "#68d4df", glow: "#9af1f4" }]);
    } else {
      this._clearGroup(this.trajectoriesGroup);
      this.lastOrbitValidation = [];
    }
  }

  setOrbitVisible(visible) {
    this.orbitVisible = Boolean(visible);
    this.trajectoriesGroup.visible = !this._introMode && this.orbitVisible;
  }

  setPredictionWindow(mode) {
    this.predictionWindowMode = mode || "1_orbit";
    if (this.highlightedNorads.length > 0) {
      this.highlightObjects(this.highlightedNorads);
    } else if (this.selectedNorad != null) {
      this.showTrajectory(this.selectedNorad);
    }
  }

  setShowAllLabels(showAll) {
    this.showAllLabels = Boolean(showAll);
  }

  setGroundStationVisible(
    visible,
    station = {
      name: "Almaty Optical Observatory",
      lat_deg: 43.22,
      lon_deg: 76.85,
      alt_km: 0.8,
      elevation_mask_deg: 15,
    },
  ) {
    if (!this.stationGroup) return;
    if (this.stationGroup.parent !== this.earthGroup) {
      this.earthGroup.add(this.stationGroup);
    }

    const show = Boolean(visible);
    if (show) {
      const latDeg = station?.lat_deg;
      const lonDeg = station?.lon_deg;
      const altKm = (station?.alt_km ?? 0.8) + 35;
      const stationKey = `${station?.name ?? ""}|${latDeg}|${lonDeg}|${altKm}`;
      const coords = geodeticToFixedSceneCoords(latDeg, lonDeg, altKm);

      if (!coords) {
        this._clearGroup(this.stationGroup);
        this._stationKey = null;
        this.stationMeta = null;
        this.stationGroup.visible = false;
        this._clearGroup(this.stationBeamGroup);
        this.stationBeamGroup.visible = false;
        return;
      }

      this.stationMeta = {
        name: station?.name || "Almaty Optical Observatory",
        shortLabel: station?.shortLabel || "ALMATY LIDAR",
        latDeg: Number(latDeg),
        lonDeg: Number(lonDeg),
        positionLocal: new THREE.Vector3(coords.x, coords.y, coords.z),
      };

      if (this.stationGroup.children.length === 0 || this._stationKey !== stationKey) {
        this._clearGroup(this.stationGroup);
        this._stationKey = stationKey;

        const position = new THREE.Vector3(coords.x, coords.y, coords.z);
        const outwardNormal = position.clone().normalize();
        const ringNormal = new THREE.Vector3(0, 0, 1);

        const beaconGeo = new THREE.SphereGeometry(0.065, 16, 12);
        const beaconMat = new THREE.MeshBasicMaterial({
          color: 0x68d4df,
        });
        const beaconMesh = new THREE.Mesh(beaconGeo, beaconMat);
        beaconMesh.name = "GroundStationBeacon";
        beaconMesh.position.copy(position);
        this.stationGroup.add(beaconMesh);

        const ringGeo = new THREE.RingGeometry(0.11, 0.165, 36);
        const ringMat = new THREE.MeshBasicMaterial({
          color: 0x9af1f4,
          transparent: true,
          opacity: 0.78,
          side: THREE.DoubleSide,
          depthWrite: false,
        });
        const ringMesh = new THREE.Mesh(ringGeo, ringMat);
        ringMesh.name = "GroundStationRing";
        ringMesh.position.copy(position);
        ringMesh.quaternion.setFromUnitVectors(ringNormal, outwardNormal);
        this.stationGroup.add(ringMesh);

        const haloGeo = new THREE.RingGeometry(0.20, 0.23, 40);
        const haloMat = new THREE.MeshBasicMaterial({
          color: 0x68d4df,
          transparent: true,
          opacity: 0.35,
          side: THREE.DoubleSide,
          depthWrite: false,
        });
        const haloMesh = new THREE.Mesh(haloGeo, haloMat);
        haloMesh.name = "GroundStationHalo";
        haloMesh.position.copy(position);
        haloMesh.quaternion.setFromUnitVectors(ringNormal, outwardNormal);
        this.stationGroup.add(haloMesh);
      }

      this.stationGroup.visible = true;
      if (this.stationTargetNorad) {
        this._renderStationObservationBeam();
      }
      return;
    }

    this.stationMeta = null;
    this.stationGroup.visible = false;
    this._clearGroup(this.stationBeamGroup);
    this.stationBeamGroup.visible = false;
  }

  setStationObservationTarget(noradId) {
    this.stationTargetNorad = noradId != null ? String(noradId) : null;
    this._renderStationObservationBeam();
  }

  setTrackingOverlay(overlay = null) {
    if (!this.trackingOverlayGroup) return;
    this._clearGroup(this.trackingOverlayGroup);
    if (!overlay || !Array.isArray(overlay.tracks) || overlay.tracks.length === 0) {
      this.trackingOverlayGroup.visible = false;
      return;
    }

    const colorByState = {
      CONFIRMED: 0x68d4df,
      TENTATIVE: 0xd7b56e,
      COASTING: 0x8fa6b5,
      LOST: 0xd98686,
      TERMINATED: 0x616b75,
    };
    const stationWorld = this._getStationWorldPosition();
    const selectedId = overlay.selectedTrackId || null;

    for (const tr of overlay.tracks) {
      if (!Array.isArray(tr.state_teme) || tr.state_teme.length < 3) continue;
      const tx = Number(tr.state_teme[0]);
      const ty = Number(tr.state_teme[1]);
      const tz = Number(tr.state_teme[2]);
      if (!Number.isFinite(tx) || !Number.isFinite(ty) || !Number.isFinite(tz)) continue;
      const posWorld = temeKmToSceneVector3({ x: tx, y: ty, z: tz });
      const isSelected = tr.track_id === selectedId;
      const hex = colorByState[tr.lifecycle_state] || 0x8fa6b5;
      const geom = new THREE.SphereGeometry(isSelected ? 0.048 : 0.032, 12, 12);
      const mat = new THREE.MeshBasicMaterial({
        color: hex,
        transparent: true,
        opacity: tr.lifecycle_state === "TERMINATED" ? 0.45 : 0.92,
      });
      const marker = new THREE.Mesh(geom, mat);
      marker.position.copy(posWorld);
      marker.name = `TrackMarker_${tr.track_id}`;
      this.trackingOverlayGroup.add(marker);

      if (isSelected && stationWorld) {
        const lineGeo = new THREE.BufferGeometry().setFromPoints([stationWorld, posWorld.clone()]);
        const lineMat = new THREE.LineDashedMaterial({
          color: hex,
          dashSize: 0.18,
          gapSize: 0.10,
          transparent: true,
          opacity: 0.72,
          depthWrite: false,
        });
        const beam = new THREE.Line(lineGeo, lineMat);
        beam.computeLineDistances();
        beam.name = `TrackSelectedSightline_${tr.track_id}`;
        this.trackingOverlayGroup.add(beam);
      }

      if (overlay.ambiguousTrackIds?.includes(tr.track_id)) {
        const ringGeo = new THREE.RingGeometry(0.055, 0.072, 20);
        const ringMat = new THREE.MeshBasicMaterial({
          color: 0xd7b56e,
          side: THREE.DoubleSide,
          transparent: true,
          opacity: 0.85,
        });
        const halo = new THREE.Mesh(ringGeo, ringMat);
        halo.position.copy(posWorld);
        halo.lookAt(0, 0, 0);
        halo.name = `TrackAmbiguityHalo_${tr.track_id}`;
        this.trackingOverlayGroup.add(halo);
      }
    }
    this.trackingOverlayGroup.visible = true;
  }

  _getStationWorldPosition() {
    if (!this.stationGroup?.visible || !this.stationMeta?.positionLocal) return null;
    return this.stationMeta.positionLocal
      .clone()
      .applyAxisAngle(new THREE.Vector3(0, 1, 0), this.earthRotationY || 0);
  }

  _renderStationObservationBeam() {
    if (!this.stationBeamGroup) return;
    this._clearGroup(this.stationBeamGroup);
    if (!this.stationGroup?.visible || !this.stationTargetNorad) {
      this.stationBeamGroup.visible = false;
      return;
    }

    const stationWorld = this._getStationWorldPosition();
    const entity =
      this.entities.get(this.stationTargetNorad) || this._ensureObjectPlotted(this.stationTargetNorad);
    if (!stationWorld || !entity?.position) {
      this.stationBeamGroup.visible = false;
      return;
    }

    const geometry = new THREE.BufferGeometry().setFromPoints([
      stationWorld,
      entity.position.clone(),
    ]);
    const material = new THREE.LineDashedMaterial({
      color: 0x68d4df,
      dashSize: 0.25,
      gapSize: 0.14,
      transparent: true,
      opacity: 0.65,
      depthWrite: false,
    });
    const line = new THREE.Line(geometry, material);
    line.name = "GroundStationTargetBeam";
    line.computeLineDistances();
    line.renderOrder = 5;
    this.stationBeamGroup.add(line);
    this.stationBeamGroup.visible = true;
  }

  setLabelsVisible(visible) {
    this.labelsVisible = Boolean(visible);
    if (this.labelsContainer) {
      this.labelsContainer.style.display = this.labelsVisible ? "block" : "none";
    }
  }

  select(noradId) {
    this.selectedNorad = String(noradId);
    if (typeof this.onSelect === "function") this.onSelect(noradId);
  }

  zoom(factor) {
    const currentDist = this.camera.position.length();
    const targetDist = THREE.MathUtils.clamp(
      currentDist * (1 + factor),
      MIN_CAMERA_DISTANCE,
      MAX_CAMERA_DISTANCE,
    );
    const targetPos = this.camera.position.clone().normalize().multiplyScalar(targetDist);
    this._startCameraTween(targetPos, 260);
  }

  resetView() {
    this._startCameraTween(this._getDefaultCameraPosition(), 650);
  }

  _startCameraTween(targetPos, durationMs) {
    this._cameraTween = {
      startPos: this.camera.position.clone(),
      endPos: targetPos,
      startTime: performance.now(),
      duration: durationMs,
    };
  }

  _isOccludedByEarth(point) {
    // Ray from camera to point: check closest distance to Earth center (0,0,0)
    const camPos = this.camera.position;
    this._tempCamToMarker.subVectors(point, camPos);
    const segLenSq = this._tempCamToMarker.lengthSq();
    if (segLenSq < 1e-8) return false;

    // t along ray from camera toward point
    const t = -camPos.dot(this._tempCamToMarker) / segLenSq;
    if (t <= 0 || t >= 1) return false;

    const closestDistSq = this._tempOriginToCam
      .copy(camPos)
      .addScaledVector(this._tempCamToMarker, t)
      .lengthSq();
    const occludeRadius = EARTH_RADIUS * 0.992;
    return closestDistSq < occludeRadius * occludeRadius;
  }

  _pickMarker(mouseX, mouseY, width, height) {
    let best = null;
    let bestDistSq = 14 * 14;

    for (const entity of this.entities.values()) {
      if (this._isOccludedByEarth(entity.position)) continue;
      this._tempVec.copy(entity.position).project(this.camera);
      if (this._tempVec.z < -1 || this._tempVec.z > 1) continue;

      const sx = (this._tempVec.x * 0.5 + 0.5) * width;
      const sy = (-this._tempVec.y * 0.5 + 0.5) * height;
      const dx = sx - mouseX;
      const dy = sy - mouseY;
      const d2 = dx * dx + dy * dy;
      if (d2 < bestDistSq) {
        bestDistSq = d2;
        best = entity;
      }
    }
    return best;
  }

  _updateLabels() {
    if (!this.labelsContainer || !this.labelsVisible) return;
    const width = this.container.clientWidth;
    const height = this.container.clientHeight;
    if (!width || !height) return;

    const selectedKey = this.selectedNorad != null ? String(this.selectedNorad) : null;
    const hoveredKey = this.hoveredNorad != null ? String(this.hoveredNorad) : null;
    const highlightedSet = new Set(this.highlightedNorads.map((id) => String(id)));

    const candidates = [];
    for (const [key, entity] of this.entities.entries()) {
      const isSelected = key === selectedKey;
      const isHovered = key === hoveredKey;
      const isEvent = highlightedSet.has(key);

      if (!this.showAllLabels && !isSelected && !isEvent) {
        continue;
      }

      if (this._isOccludedByEarth(entity.position)) continue;
      this._tempVec.copy(entity.position).project(this.camera);
      if (this._tempVec.z < -1 || this._tempVec.z > 1) continue;

      const sx = (this._tempVec.x * 0.5 + 0.5) * width;
      const sy = (-this._tempVec.y * 0.5 + 0.5) * height;
      if (sx < 16 || sx > width - 80 || sy < 16 || sy > height - 16) continue;

      const priority = isHovered ? 4 : isEvent ? 3 : isSelected ? 2 : entity.isStation ? 1 : 0;
      candidates.push({ key, entity, sx, sy, isSelected, isHovered, isEvent, priority });
    }

    if (this.stationGroup?.visible && this.stationMeta) {
      const stationWorld = this._getStationWorldPosition();
      if (stationWorld && !this._isOccludedByEarth(stationWorld)) {
        this._tempVec.copy(stationWorld).project(this.camera);
        if (this._tempVec.z >= -1 && this._tempVec.z <= 1) {
          const sx = (this._tempVec.x * 0.5 + 0.5) * width;
          const sy = (-this._tempVec.y * 0.5 + 0.5) * height;
          if (sx >= 16 && sx <= width - 100 && sy >= 16 && sy <= height - 16) {
            candidates.push({
              key: "station:almaty",
              sx,
              sy,
              priority: 5,
              isStationBeacon: true,
              labelText: `${this.stationMeta.shortLabel} (${this.stationMeta.latDeg.toFixed(1)}°N, ${this.stationMeta.lonDeg.toFixed(1)}°E)`,
            });
          }
        }
      }
    }

    candidates.sort((a, b) => b.priority - a.priority);

    const placedBoxes = [];
    const activeKeys = new Set();
    const maxLabels = 24;

    for (const item of candidates) {
      if (activeKeys.size >= maxLabels && item.priority < 2) break;

      const labelText = item.isStationBeacon
        ? item.labelText
        : item.isHovered
          ? `${item.entity.objectName} · ${item.entity.noradCatId}`
          : item.entity.objectName;
      const labelWidth = Math.min(200, labelText.length * 6 + 18);
      const labelHeight = 18;
      let labelY = item.sy;

      const overlapsAt = (yCenter) => {
        const box = {
          left: item.sx + 8,
          right: item.sx + 8 + labelWidth,
          top: yCenter - labelHeight / 2,
          bottom: yCenter + labelHeight / 2,
        };
        return placedBoxes.some(
          (other) =>
            box.left < other.right
            && box.right > other.left
            && box.top < other.bottom
            && box.bottom > other.top,
        ) ? box : null;
      };

      if (item.priority >= 2) {
        // Nudge high-priority labels vertically so co-located conjunction pairs never overlap
        let offset = 0;
        while (overlapsAt(labelY + offset) && offset <= 60) {
          offset = offset <= 0 ? Math.abs(offset) + 20 : -offset;
        }
        labelY = Math.max(16, Math.min(height - 16, labelY + offset));
        if (overlapsAt(labelY)) continue;
      } else if (overlapsAt(labelY)) {
        continue;
      }

      const box = {
        left: item.sx + 8,
        right: item.sx + 8 + labelWidth,
        top: labelY - labelHeight / 2,
        bottom: labelY + labelHeight / 2,
      };
      placedBoxes.push(box);
      activeKeys.add(item.key);

      let el = this.labelElements.get(item.key);
      if (!el) {
        el = document.createElement("div");
        el.className = "globe-label";
        this.labelsContainer.appendChild(el);
        this.labelElements.set(item.key, el);
      }

      if (el.textContent !== labelText) el.textContent = labelText;
      el.className = "globe-label"
        + (item.isStationBeacon
          ? " station"
          : item.isEvent
            ? " event"
            : item.isSelected
              ? " selected"
              : "");
      el.style.left = `${item.sx.toFixed(1)}px`;
      el.style.top = `${labelY.toFixed(1)}px`;
      el.style.display = "block";
    }

    for (const [key, el] of this.labelElements.entries()) {
      if (!activeKeys.has(key)) {
        el.style.display = "none";
      }
    }
  }

  _clearLabels() {
    if (this.labelsContainer) this.labelsContainer.innerHTML = "";
    this.labelElements.clear();
  }

  _clearGroup(group) {
    while (group.children.length > 0) {
      const child = group.children.pop();
      if (child.isGroup) {
        this._clearGroup(child);
      }
      if (child.geometry) child.geometry.dispose();
      if (child.material) {
        if (Array.isArray(child.material)) child.material.forEach((m) => m.dispose());
        else child.material.dispose();
      }
    }
  }

  _applyIntroCameraPose() {
    const w = this.container?.clientWidth || window.innerWidth || 1280;
    const h = this.container?.clientHeight || window.innerHeight || 720;
    const aspect = w / Math.max(1, h);
    if (aspect < 1.0) {
      // Portrait mobile: pull back so the entire Earth sits cleanly in the upper half.
      const dist = Math.max(36.0, 22.0 / Math.max(0.42, aspect));
      this.camera.position.set(0, 1.2, dist);
      this.controls.target.set(0, -3.2, 0);
    } else {
      // Desktop / landscape: Earth spans ~68% viewport height in right two-thirds.
      this.camera.position.set(-4.6, 1.8, 25.4);
      this.controls.target.set(-4.6, 0.0, 0);
    }
    this.camera.lookAt(this.controls.target);
  }

  setIntroMode(active) {
    const on = Boolean(active);
    this._introMode = on;
    this._introStartedMs = performance.now();
    this.heroSatellite.visible = on;
    this.heroSatellite.scale.setScalar(1.65);
    this.markersGroup.visible = !on;
    this.trajectoriesGroup.visible = !on && this.orbitVisible;
    this.labelsVisible = !on;
    if (this.labelsContainer) this.labelsContainer.style.opacity = on ? "0" : "1";
    this.controls.enabled = !on;
    if (on) {
      this._cameraTween = null;
      this._applyIntroCameraPose();
      this._updateHeroSatellite(0);
    }
    this._handleResize();
    if (on) {
      this._applyIntroCameraPose();
      this._updateHeroSatellite(0);
    }
  }

  exitIntroMode({ durationMs = 1250 } = {}) {
    if (!this._introMode) return;
    this._introMode = false;
    this.heroSatellite.visible = false;
    this.markersGroup.visible = true;
    this.trajectoriesGroup.visible = true;
    this.labelsVisible = true;
    if (this.labelsContainer) this.labelsContainer.style.opacity = "1";
    this.controls.enabled = true;

    const targetEnd = new THREE.Vector3(0, 0, 0);
    if (this.referenceTimestamp) {
      this.earthRotationY = gmstRadians(this.referenceTimestamp);
      this.earthGroup.rotation.y = this.earthRotationY;
      this._initialCameraAligned = true;
    }
    const endPos = this._getDefaultCameraPosition();

    if (durationMs <= 0) {
      this._cameraTween = null;
      this.camera.position.copy(endPos);
      this.controls.target.copy(targetEnd);
      this.controls.update();
      this._handleResize();
      return;
    }

    this._cameraTween = {
      startTime: performance.now(),
      duration: durationMs,
      startPos: this.camera.position.clone(),
      endPos,
      startTarget: this.controls.target.clone(),
      endTarget: targetEnd,
    };
    this._handleResize();
  }

  _updateHeroSatellite(elapsedSec) {
    if (!this.heroSatellite?.visible) return;
    const w = this.container?.clientWidth || window.innerWidth || 1280;
    const h = this.container?.clientHeight || window.innerHeight || 720;
    const aspect = w / Math.max(1, h);
    const angle = this._heroBasePhase + elapsedSec * 0.035;
    if (aspect < 1.0) {
      // Portrait mobile: foreground upper-right orbital pass near Earth limb
      const x = 3.2 + Math.sin(angle) * 1.4;
      const y = 3.6 + Math.cos(angle) * 0.55;
      const z = 11.4;
      this.heroSatellite.position.set(x, y, z);
    } else {
      // Desktop: clearly visible foreground spacecraft above illuminated limb
      const x = 2.6 + Math.sin(angle) * 1.8;
      const y = 3.1 + Math.cos(angle * 0.9) * 0.7;
      const z = 11.2;
      this.heroSatellite.position.set(x, y, z);
    }
    this.heroSatellite.lookAt(0, 0, 0);
    this.heroSatellite.rotateY(0.55);
    this.heroSatellite.rotateZ(-0.22);
  }

  _animate() {
    this._rafId = requestAnimationFrame(() => this._animate());

    if (this._introMode) {
      const elapsedSec = (performance.now() - this._introStartedMs) / 1000;
      this.earthGroup.rotation.y += 0.00014;
      this._updateHeroSatellite(elapsedSec);
    }

    if (this._cameraTween) {
      const elapsed = performance.now() - this._cameraTween.startTime;
      const t = Math.min(1, elapsed / this._cameraTween.duration);
      const eased = 1 - Math.pow(1 - t, 3);
      const dir = new THREE.Vector3().lerpVectors(
        this._cameraTween.startPos.clone().normalize(),
        this._cameraTween.endPos.clone().normalize(),
        eased,
      );
      if (dir.lengthSq() < 1e-6) {
        dir.set(0, 1, 0);
      } else {
        dir.normalize();
      }
      const dist = THREE.MathUtils.lerp(
        this._cameraTween.startPos.length(),
        this._cameraTween.endPos.length(),
        eased,
      );
      this.camera.position.copy(dir.multiplyScalar(dist));
      if (this._cameraTween.startTarget && this._cameraTween.endTarget) {
        this.controls.target.lerpVectors(
          this._cameraTween.startTarget,
          this._cameraTween.endTarget,
          eased,
        );
      }
      if (t >= 1) this._cameraTween = null;
    }

    this.controls.update();
    // Keep the starfield stationary at infinite distance regardless of camera zoom
    this.starfield.position.copy(this.camera.position);
    this._updateLabels();
    this.renderer.render(this.scene, this.camera);
  }

  dispose() {
    if (this._rafId) cancelAnimationFrame(this._rafId);
    if (this._resizeObserver) this._resizeObserver.disconnect();
    const canvas = this.renderer.domElement;
    canvas.removeEventListener("pointerdown", this._onPointerDown);
    canvas.removeEventListener("pointermove", this._onPointerMove);
    canvas.removeEventListener("pointerleave", this._onPointerLeave);
    canvas.removeEventListener("pointerup", this._onPointerUp);
    this.controls.dispose();
    if (this.stationGroup) {
      this._clearGroup(this.stationGroup);
    }
    if (this.stationBeamGroup) {
      this._clearGroup(this.stationBeamGroup);
    }
    if (this.trackingOverlayGroup) {
      this._clearGroup(this.trackingOverlayGroup);
    }
    this.renderer.dispose();
  }
}
