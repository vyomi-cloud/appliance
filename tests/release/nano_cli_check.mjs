/* Release check, Nano: the real aws / gcloud / az CLIs against Nano through the
 * relay tunnel, plus CLI ↔ console both ways — the same tests/release/cli_crosscheck.py
 * the offline appliance runs.
 *
 *   CLIs ──HTTP──▶ local relay (wasm/relay/local-relay.mjs, :8090)
 *                    │ WebSocket
 *                    ▼
 *                  Nano tunnel (relay shared worker, Pyodide + the cores)
 *                    ⇅ shared state (IndexedDB + BroadcastChannel)
 *                  Nano AWS / GCP / Azure console pages ◀── console API calls
 *                                                          (bridge :8091 → fetch
 *                                                           inside that cloud's page)
 *
 * The tunnel is started from the spaces page's own "Start tunnel" button, as a
 * user does. The service worker hands a console's API calls to a page whose
 * in-browser backend is up, and picks the cloud from the page that asked, so the
 * bridge runs each request as a fetch inside the console page of its cloud —
 * exactly the calls that console makes.
 *
 *   NODE_PATH=<dir with playwright + ws> OUT=nano-cli-check node tests/release/nano_cli_check.mjs
 *   HOLD=1 … keeps the tunnel and consoles up instead (run commands by hand)
 */
import { spawn } from "node:child_process";
import http from "node:http";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
process.env.NANO_DIR = process.env.NANO_DIR || resolve(ROOT, "wasm");
const { startServer, chromium, sleep } = await import(resolve(ROOT, "wasm/ui-tests/lib.mjs"));

const RELAY_PORT = +(process.env.RELAY_PORT || 8090);   // the bundle auto-detects a local relay on :8090
const BRIDGE_PORT = +(process.env.BRIDGE_PORT || 8091);
const RELAY = `http://127.0.0.1:${RELAY_PORT}`;
const OUT = process.env.OUT || "nano-cli-check";
const children = [];
const stop = (code) => { for (const c of children) try { c.kill(); } catch {} process.exit(code); };

async function health() {
  try { return await (await fetch(RELAY + "/health")).json(); } catch { return {}; }
}

// 1. the local relay (what `vyomi-tunnel` runs)
const relay = spawn(process.execPath, [resolve(ROOT, "wasm/relay/local-relay.mjs")],
  { env: { ...process.env, RELAY_PORT: String(RELAY_PORT) }, stdio: ["ignore", "inherit", "inherit"] });
children.push(relay);
for (let i = 0; i < 50 && !(await health()).ok; i++) await sleep(200);
if (!(await health()).ok) { console.log("FAIL: local relay did not start"); stop(1); }

// 2. the Nano bundle + a real spaces page, tunnel started from its own button
const { server, base } = await startServer(process.env.NANO_DIR);
const browser = await chromium.launch();
const context = await browser.newContext();
await context.addInitScript(() => { try { localStorage.setItem("vyomi_ci_tier", "max"); } catch (_) {} });   // CI: managed-K8s gate bypass (localhost only)
if (RELAY_PORT !== 8090) {   // the bundle auto-detects :8090; point it at a relay elsewhere (a dev's own tunnel keeps :8090)
  await context.addInitScript((r) => { for (const [k, v] of [["nano_local_health", r + "/health"], ["nano_local_ws", r.replace("http", "ws") + "/register"], ["nano_local_ext", r]]) localStorage.setItem(k, v); }, RELAY);
}
const page = await context.newPage();
page.on("pageerror", (e) => console.log("[nano pageerror]", e.message));
await page.goto(base + "/clouds.html#spaces", { waitUntil: "domcontentloaded" });
// The relay shared worker has no localStorage, so the page-level CI tier bypass above never reaches it: managed Kubernetes (GKE/AKS/EKS)
// answered 403 "active tier is Free" for every gcloud container call through the tunnel. Seed the licence claim the worker reads
// (nano-spaces/meta license_jwt, decode-only; CI on a loopback origin) with a Max tier so its gate matches the page's. (endurance F209)
const seedLicence = () => process.env.NO_TIER_SEED ? Promise.resolve() : page.evaluate(() => new Promise((res) => {   // NO_TIER_SEED: test hook for the probe below
  const b64 = (o) => btoa(JSON.stringify(o)).replace(/=+$/, "").replace(/\+/g, "-").replace(/\//g, "_");
  const r = indexedDB.open("nano-spaces", 1);
  r.onupgradeneeded = () => { const d = r.result;
    if (!d.objectStoreNames.contains("spaces")) d.createObjectStore("spaces", { keyPath: "space_id" });
    if (!d.objectStoreNames.contains("meta")) d.createObjectStore("meta", { keyPath: "k" }); };
  r.onsuccess = () => { try { const t = r.result.transaction("meta", "readwrite"); t.objectStore("meta").put({ k: "license_jwt", v: b64({ alg: "none" }) + "." + b64({ tier: "max" }) + ".ci" }); t.oncomplete = () => res(); t.onerror = () => res(); } catch (_) { res(); } };
  r.onerror = () => res();
})).catch(() => {});
await seedLicence();
await page.waitForFunction(() => navigator.serviceWorker && navigator.serviceWorker.controller
  && document.querySelector("#nano-foot-toggle"), null, { timeout: 180000, polling: 500 });
// Up to 6 min: the worker downloads Pyodide, PGlite and the cores before it registers.
for (let i = 0; i < 240 && !(await health()).tab; i++) {
  if (i % 20 === 0) {
    await page.evaluate(() => {
      const b = document.querySelector("#nano-foot-toggle");
      if (b && /start|reconnect/i.test(b.textContent || "")) b.click();
    }).catch(() => {});
  }
  await sleep(1500);
}
if (!(await health()).tab) {
  // The tunnel worker logs into the footer's Logs pane — show it, it says where boot stopped.
  const wlog = await page.evaluate(() => (document.getElementById("nano-foot-log") || {}).textContent || "").catch(() => "");
  console.log("FAIL: the Nano tab never registered with the relay. Tunnel log:\n" + String(wlog).slice(-3000));
  await browser.close(); server.close(); stop(1);
}
console.log("Nano tab registered with the relay:", JSON.stringify(await health()));

// 3. the three consoles, each with its in-browser backend up
const consoles = {};
for (const cloud of ["aws", "gcp", "azure"]) {
  const p = await page.context().newPage();
  p.on("pageerror", (e) => console.log(`[${cloud} console pageerror]`, e.message));
  await p.goto(`${base}/v4/${cloud}/`, { waitUntil: "domcontentloaded" });   // v4 console (the legacy *-console.html pages are removed)
  await p.waitForFunction(() => navigator.serviceWorker && navigator.serviceWorker.controller
    && /backend ready/.test((document.getElementById("nano-banner") || {}).textContent || ""),
    null, { timeout: 300000, polling: 500 });
  consoles[cloud] = p;
  console.log(`${cloud} console: in-browser backend ready`);
}
const consoleFor = (url) =>
  /^\/api\/gcp\//.test(url) ? consoles.gcp
  : /^\/(subscriptions|tenants)(\/|\?|$)|^\/api\/azure\//.test(url) ? consoles.azure
  : consoles.aws;

// 4. the console bridge: each request becomes a fetch inside its cloud's console
const bridge = http.createServer((req, res) => {
  const chunks = [];
  req.on("data", (c) => chunks.push(c));
  req.on("end", async () => {
    try {
      const body = chunks.length ? Buffer.concat(chunks).toString("utf8") : null;
      const r = await consoleFor(req.url).evaluate(async ({ method, url, body, ct }) => {
        const resp = await fetch(url, { method, body: body ?? undefined, headers: ct ? { "content-type": ct } : {} });
        return { status: resp.status, ct: resp.headers.get("content-type") || "", text: await resp.text() };
      }, { method: req.method, url: req.url, body, ct: req.headers["content-type"] || "" });
      res.writeHead(r.status, { "content-type": r.ct || "application/json" });
      res.end(r.text);
    } catch (e) {
      res.writeHead(502, { "content-type": "text/plain" });
      res.end("bridge: " + String(e).slice(0, 300));
    }
  });
});
await new Promise((r) => bridge.listen(BRIDGE_PORT, "127.0.0.1", r));

// HOLD=1: keep the tunnel + consoles up for running commands by hand (debugging).
if (process.env.HOLD) {
  console.log(`HOLD: CLIs → ${RELAY}, console → http://127.0.0.1:${BRIDGE_PORT}. Ctrl-C to stop.`);
  await new Promise(() => {});
}

// 4b. The managed-Kubernetes tier gate must be open BEFORE the CLI suites run. v4.1.2 re-run: every `gcloud container` call answered
// "GKE ... requires the Pro, Max or Enterprise tier; the active tier is Free" in CI (0 of 14) though the seed above is in place and the same
// harness passes locally (84/84), and nothing recorded WHY. The gate answers before any routing, so one list-clusters call tells us its state.
async function tierProbe() {
  try {
    const r = await fetch(RELAY + "/v1/projects/nano-project/locations/-/clusters", { signal: AbortSignal.timeout(20000) });
    const t = await r.text();
    return { status: r.status, free: /active tier is Free/i.test(t), text: t.replace(/\s+/g, " ").slice(0, 140) };
  } catch (e) { return { status: 0, free: false, text: "probe error: " + String(e).slice(0, 120) }; }
}
async function readLicence() {   // what the relay worker will read: nano-spaces/meta license_jwt
  return await page.evaluate(() => new Promise((res) => {
    const r = indexedDB.open("nano-spaces");
    r.onerror = () => res("idb open error: " + (r.error && r.error.name));
    r.onsuccess = () => { try {
      const db = r.result; if (!db.objectStoreNames.contains("meta")) { res("no meta store (db v" + db.version + ")"); return; }
      const g = db.transaction("meta").objectStore("meta").get("license_jwt");
      g.onsuccess = () => { try { const v = g.result && g.result.v; res(v ? "tier=" + JSON.parse(atob(v.split(".")[1].replace(/-/g, "+").replace(/_/g, "/"))).tier + " (db v" + db.version + ")" : "license_jwt empty (db v" + db.version + ")"); } catch (e) { res("unreadable: " + e); } };
      g.onerror = () => res("get error");
    } catch (e) { res("read error: " + e); } };
  })).catch((e) => "evaluate error: " + String(e).slice(0, 80));
}
{
  const t0 = Date.now(), limit = +(process.env.TIER_PROBE_SECS || 90) * 1000;
  let tier = await tierProbe(), tries = 0;
  while (tier.free && Date.now() - t0 < limit) {
    tries++;
    console.log(`[tier-probe] GKE gate says Free (HTTP ${tier.status}) after ${Math.round((Date.now() - t0) / 1000)}s; licence in IndexedDB: ${await readLicence()}; re-seeding (try ${tries})`);
    await seedLicence(); await sleep(8000);
    tier = await tierProbe();
  }
  console.log(`[tier-probe] ${tier.free ? "FAIL: GKE gate is STILL Free" : "ok: GKE gate is open"} (HTTP ${tier.status}, ${tries} re-seed(s), ${Math.round((Date.now() - t0) / 1000)}s); licence in IndexedDB: ${await readLicence()}; response: ${tier.text}`);
}

// 5. the same release check the offline appliance runs
const check = spawn("python3", [resolve(ROOT, "tests/release/cli_crosscheck.py")], {
  cwd: ROOT, stdio: "inherit",
  env: { ...process.env, ENDPOINT: RELAY, CONSOLE: `http://127.0.0.1:${BRIDGE_PORT}`, TARGET: "nano", OUT },
});
const code = await new Promise((r) => check.on("exit", r));
bridge.close(); server.close(); await browser.close();
stop(code ?? 1);
