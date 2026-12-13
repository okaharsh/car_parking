// Small helpers to drive a locally installed Chrome or Edge over the DevTools protocol (no npm packages).
import { spawn, spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

export const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../..");
export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const children = [];
export function startChild(command, args, options) {
  const child = spawn(command, args, options);
  children.push(child);
  return child;
}
export function stopAll() {
  for (const child of children) spawnSync("taskkill", ["/pid", String(child.pid), "/T", "/F"]);
}
process.on("uncaughtException", (error) => {
  console.error(error);
  stopAll();
  process.exit(1);
});

export async function waitFor(url) {
  for (let i = 0; i < 80; i += 1) {
    try {
      const response = await fetch(url);
      const body = await response.text();
      if (response.ok) return body;
    } catch { /* not up yet */ }
    await sleep(250);
  }
  throw new Error(`Timed out waiting for ${url}`);
}

export async function launchBrowser() {
  const browser = [
    "C:/Program Files/Google/Chrome/Application/chrome.exe",
    "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
    "C:/Program Files/Microsoft/Edge/Application/msedge.exe",
  ].find((p) => fs.existsSync(p));
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), "sanjaya-handbook-"));
  startChild(browser, ["--headless=new", "--remote-debugging-port=9333", `--user-data-dir=${profile}`, "--no-first-run",
    "--hide-scrollbars", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "about:blank"], { stdio: "ignore" });
  await waitFor("http://127.0.0.1:9333/json/list");
}

export async function openPage() {
  const targets = JSON.parse(await waitFor("http://127.0.0.1:9333/json/list"));
  const socket = new WebSocket(targets.find((t) => t.type === "page").webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { socket.onopen = resolve; socket.onerror = reject; });
  let id = 0;
  const pending = new Map();
  const errors = [];
  socket.onmessage = ({ data }) => {
    const message = JSON.parse(data);
    if (message.id) { pending.get(message.id)(message); return; }
    if (message.method === "Runtime.exceptionThrown") errors.push(message.params.exceptionDetails.exception?.description);
  };
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    id += 1;
    pending.set(id, (m) => (m.error ? reject(new Error(`${method}: ${m.error.message}`)) : resolve(m.result)));
    socket.send(JSON.stringify({ id, method, params }));
  });
  const js = async (code) => {
    const result = await send("Runtime.evaluate", { expression: `(async () => { ${code} })()`, awaitPromise: true, returnByValue: true });
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception.description);
    return result.result.value;
  };
  await send("Page.enable");
  await send("Runtime.enable");
  return { send, js, errors, close: () => socket.close() };
}
