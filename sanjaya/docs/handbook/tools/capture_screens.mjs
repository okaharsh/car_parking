// Captures the labelled screenshots used by the handbook.
// Foreground only: starts a private server on port 8766 and a headless browser, and kills both on exit.
// Run from the project root:  node docs/handbook/tools/capture_screens.mjs
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { launchBrowser, openPage, root, sleep, startChild, stopAll, waitFor } from "./cdp.mjs";
import { DEMO_STEPS, SCREENS } from "./screens.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const out = path.join(here, "..", "screenshots");
fs.mkdirSync(out, { recursive: true });
const APP = "http://127.0.0.1:8766/frontend/";
const only = process.argv.slice(2);
const hashes = () => fs.readdirSync(path.join(root, "data")).filter((f) => f.endsWith(".json"))
  .map((f) => createHash("sha256").update(fs.readFileSync(path.join(root, "data", f))).digest("hex").slice(0, 16)).join(",");

const before = hashes();
const manifest = {};
try {
  const server = startChild(path.join(root, ".venv/Scripts/python.exe"), ["-m", "backend.main"],
    { cwd: root, env: { ...process.env, SANJAYA_PORT: "8766", PYTHONDONTWRITEBYTECODE: "1" } });
  server.stdout.resume();
  server.stderr.resume();
  await waitFor(APP);
  await launchBrowser();
  const page = await openPage();
  const { send, js, errors } = page;

  const until = async (code) => {
    for (let i = 0; i < 240; i += 1) {
      if (await js(`return ${code}`).catch(() => false)) return;
      await sleep(500);
    }
    throw new Error(`Condition never met: ${code}`);
  };
  const click = async (sel, wait = 900) => { await js(`document.querySelector(${JSON.stringify(sel)}).click();`); await sleep(wait); };
  const run = async (steps) => {
    for (const step of steps) {
      if (step.nav) await click(`.nav-item[data-view="${step.nav}"]`, 1500);
      if (step.click) await click(step.click);
      if (step.js) { await js(step.js); await sleep(900); }
      if (step.until) await until(step.until);
      if (step.wait) await sleep(step.wait);
      if (step.observe) {
        for (let k = 0; k < step.observe; k += 1) {
          await until(`!document.querySelector("#rt-reset-btn").disabled`);
          const more = await js(`const b = document.querySelector("#rt-observe-btn"); if (b.disabled) return false; b.click(); return true;`);
          if (!more) break;
          await sleep(900);
        }
        await until(`!document.querySelector("#rt-reset-btn").disabled`);
        await sleep(700);
      }
    }
  };
  // A fresh load and a reset session, so no screenshot inherits state from the previous one.
  const fresh = async (width, height, scale) => {
    await send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: scale, mobile: false });
    await fetch("http://127.0.0.1:8766/api/retasking/reset", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }).then((r) => r.text());
    await send("Page.navigate", { url: "about:blank" });
    await sleep(300);
    await send("Page.navigate", { url: APP });
    await sleep(500);
    await until(`document.querySelectorAll("#events-body tr").length > 0 && document.querySelector("#globe-loading").classList.contains("hidden")`)
      .catch(async (error) => { console.log(await js(`return [location.href, document.querySelector("#system-status-text")?.textContent, document.querySelector("#globe-loading")?.textContent.replace(/\s+/g, " "), document.querySelectorAll("#events-body tr").length]`)); throw error; });
    await sleep(2000);
  };
  const capture = async (name, clip) => {
    const options = { format: "jpeg", quality: 90, captureBeyondViewport: false };
    if (clip) options.clip = { ...clip, scale: 1 };
    const { data } = await send("Page.captureScreenshot", options);
    fs.writeFileSync(path.join(out, `${name}.jpg`), Buffer.from(data, "base64"));
  };

  for (const screen of SCREENS) {
    if (only.length && !only.includes(screen.id)) continue;
    const [width, height] = screen.size;
    await fresh(width, height, screen.scale || 2);
    await run(screen.steps);
    const result = await js(`
      const find = (spec) => { const [sel, n] = spec.split("@"); return document.querySelectorAll(sel)[Number(n || 0)]; };
      const specs = ${JSON.stringify(screen.items.map((i) => i[0]))};
      let clip = null;
      if (${JSON.stringify(Boolean(screen.clip))}) {
        const el = find(${JSON.stringify(screen.clip || "body")});
        el.scrollIntoView({ block: "start" });
        await new Promise((r) => setTimeout(r, 600));
        const c = el.getBoundingClientRect();
        const pad = 17, padY = 8;
        const x = Math.max(0, c.left - pad), y = Math.max(0, c.top - padY);
        const h = ${screen.clipHeight || 0} || c.height + 2 * padY;
        clip = { x: x + scrollX, y: y + scrollY, width: Math.min(innerWidth - x, c.width + 2 * pad), height: Math.min(innerHeight - y, h) };
      }
      const layer = document.createElement("div");
      layer.style.cssText = "position:fixed;inset:0;pointer-events:none;z-index:99999";
      document.body.appendChild(layer);
      const missing = [];
      const used = [];
      const bounds = clip ? { l: clip.x - scrollX, t: clip.y - scrollY, r: clip.x - scrollX + clip.width, b: clip.y - scrollY + clip.height } : { l: 0, t: 0, r: innerWidth, b: innerHeight };
      specs.forEach((spec, i) => {
        const el = find(spec);
        if (!el) { missing.push(spec); return; }
        const r = el.getBoundingClientRect();
        if (!r.width || !r.height || r.bottom <= bounds.t || r.top >= bounds.b) { missing.push(spec + " (not visible)"); return; }
        const box = document.createElement("div");
        const l = Math.max(bounds.l + 1, r.left - 1), t = Math.max(bounds.t + 1, r.top - 1);
        const rr = Math.min(bounds.r - 1, r.right + 1), bb = Math.min(bounds.b - 1, r.bottom + 1);
        box.style.cssText = "position:fixed;box-sizing:border-box;border:1.5px solid #ffb020;border-radius:2px;left:" + l + "px;top:" + t + "px;width:" + (rr - l) + "px;height:" + (bb - t) + "px";
        layer.appendChild(box);
        const tag = document.createElement("div");
        tag.textContent = String(i + 1);
        let x = Math.max(bounds.l, Math.min(bounds.r - 17, l - 15)), y = Math.max(bounds.t, Math.min(bounds.b - 17, t - 7));
        while (used.some((u) => Math.abs(u.x - x) < 17 && Math.abs(u.y - y) < 17)) x += 18;
        used.push({ x, y });
        tag.style.cssText = "position:fixed;width:17px;height:17px;border-radius:9px;background:#ffb020;color:#111;font:700 10px/17px Arial,sans-serif;text-align:center;box-shadow:0 0 0 1px #111;left:" + x + "px;top:" + y + "px";
        layer.appendChild(tag);
      });
      return { clip, missing };
    `);
    await sleep(250);
    await capture(screen.id, result.clip);
    manifest[screen.id] = { title: screen.title, items: screen.items.map(([, name, text]) => [name, text]) };
    console.log(screen.id, result.missing.length ? `MISSING ${result.missing.join("; ")}` : "ok");
  }

  if (!only.length || only.includes("demo")) {
    await fresh(1440, 900, 1.25);
    await click("#guided-demo-toggle", 1500);
    for (let step = 2; step <= 9; step += 1) {
      await click("#tour-next", 1800);
      await run(DEMO_STEPS[step] || []);
      await sleep(600);
      await capture(`demo${step}`);
      console.log(`demo${step} ok`);
    }
  }
  console.log("browser errors:", JSON.stringify(errors));
  page.close();
} finally {
  stopAll();
}
const manifestPath = path.join(out, "manifest.json");
const previous = fs.existsSync(manifestPath) ? JSON.parse(fs.readFileSync(manifestPath, "utf8")) : {};
fs.writeFileSync(manifestPath, JSON.stringify({ ...previous, ...manifest }, null, 1));
console.log("data unchanged:", before === hashes());
void spawnSync;
