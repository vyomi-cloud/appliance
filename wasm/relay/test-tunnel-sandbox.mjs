/* Sandbox mode of vyomi-tunnel: code on VYOMI_WORKLOAD_PORT can call the simulator and nothing else, and web pages cannot register as the tab.
 *   WS_PKG=<path to ws> node --test wasm/relay/test-tunnel-sandbox.mjs */
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import http from "node:http";
import net from "node:net";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import crypto from "node:crypto";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const bin = path.resolve(here, "../../packaging/tunnel/bin/vyomi-tunnel.mjs");
const { WebSocket } = createRequire(import.meta.url)(process.env.WS_PKG || "ws");

const freePort = () => new Promise((r) => { const s = net.createServer(); s.listen(0, "127.0.0.1", () => { const p = s.address().port; s.close(() => r(p)); }); });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
function start(env) {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "vt-sbx-"));
  const c = spawn(process.execPath, [bin], { env: { ...process.env, HOME: home, USERPROFILE: home, VYOMI_HOME: path.join(home, ".vyomi"), ...env }, stdio: ["ignore", "pipe", "pipe"] });
  let out = ""; c.stdout.on("data", (d) => { out += d; }); c.stderr.on("data", (d) => { out += d; });
  return { c, out: () => out, exited: new Promise((r) => c.on("close", (code) => r(code))) };
}
const get = (port, p, { method = "GET", headers = {}, body } = {}) => new Promise((resolve, reject) => {
  const req = http.request({ host: "127.0.0.1", port, path: p, method, headers }, (res) => { let b = ""; res.on("data", (d) => { b += d; }); res.on("end", () => resolve({ status: res.statusCode, body: b })); });
  req.on("error", reject); req.setTimeout(8000, () => req.destroy(new Error("timeout"))); req.end(body);
});
/** A WebSocket handshake that reports the status line: 101 = accepted. */
const handshake = (port, p, origin) => new Promise((resolve) => {
  const s = net.connect(port, "127.0.0.1", () => s.write(`GET ${p} HTTP/1.1\r\nHost: 127.0.0.1\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: ${crypto.randomBytes(16).toString("base64")}\r\nSec-WebSocket-Version: 13\r\n${origin ? "Origin: " + origin + "\r\n" : ""}\r\n`));
  let d = ""; s.on("data", (c) => { d += c; if (d.includes("\r\n")) { s.destroy(); resolve(d.split("\r\n")[0]); } });
  s.on("close", () => resolve(d.split("\r\n")[0] || "closed")); s.on("error", () => resolve("error"));
});
async function ready(port) { for (let i = 0; i < 60; i++) { try { await get(port, "/health"); return; } catch { await sleep(100); } } throw new Error("tunnel did not start"); }

let t, control, workload, tab, seen = [];
before(async () => {
  control = await freePort(); workload = await freePort();
  t = start({ RELAY_PORT: String(control), VYOMI_WORKLOAD_PORT: String(workload) });
  await ready(control);
  tab = new WebSocket(`ws://127.0.0.1:${control}/register`, { headers: { Origin: "https://vyomi.cloud" } });
  tab.on("message", (d) => { const m = JSON.parse(d); if (!m.id) return; seen.push(m.path); tab.send(JSON.stringify({ id: m.id, status: 200, headers: { "content-type": "text/plain" }, body: Buffer.from("TAB:" + m.path).toString("base64") })); });
  await new Promise((r) => tab.on("open", r)); await sleep(150);
});
after(() => { try { tab.close(); } catch { /* */ } t.c.kill(); });

test("the workload port serves the simulator API through the tab", async () => {
  const r = await get(workload, "/my-bucket/key");
  assert.equal(r.status, 200); assert.equal(r.body, "TAB:/my-bucket/key");
});

test("control routes are not served on the workload port: they go to the simulator, never run in the tunnel", async () => {
  seen.length = 0;
  const e = await get(workload, "/egress?u=" + encodeURIComponent("https://github.com/robots.txt"));
  assert.equal(e.body, "TAB:/egress", "/egress was answered by the tab, not fetched by the tunnel");
  const rs = await get(workload, "/reset", { method: "POST", headers: { host: "127.0.0.1" }, body: "{}" });
  assert.equal(rs.body, "TAB:/reset");
  const h = await get(workload, "/health");
  assert.equal(h.body, "TAB:/health", "no tunnel /health on the workload port");
  assert.deepEqual(seen, ["/egress", "/reset", "/health"]);
});

test("a WebSocket upgrade on the workload port never registers a tab", async () => {
  const line = await handshake(workload, "/register");
  assert.doesNotMatch(line, / 101 /, line);
  const h = JSON.parse((await get(control, "/health")).body);
  assert.equal(h.tabs, 1, "still exactly the real tab");
});

test("a web page cannot register as the tab: foreign origins are refused, Vyomi, loopback and command-line clients are accepted", async () => {
  for (const p of ["/register", "/vm?vm=x&port=22", "/db?engine=postgres"]) {
    assert.match(await handshake(control, p, "https://evil.example"), / 403 /, p);
    assert.match(await handshake(control, p, "null"), / 403 /, p);
  }
  assert.match(await handshake(control, "/register", "https://vyomi.cloud"), / 101 /);
  assert.match(await handshake(control, "/register", "http://localhost:8099"), / 101 /);
  assert.match(await handshake(control, "/register"), / 101 /);
});

test("the control port is unchanged: /health and the allow-listed /egress refusal still work", async () => {
  assert.equal(JSON.parse((await get(control, "/health")).body).relay, "vyomi-local");
  const r = await get(control, "/egress?u=" + encodeURIComponent("https://example.org/"));
  assert.equal(r.status, 403); assert.match(r.body, /allow-list/);
});

test("with no tab registered the workload port answers 503", async () => {
  const c2 = await freePort(), w2 = await freePort(), t2 = start({ RELAY_PORT: String(c2), VYOMI_WORKLOAD_PORT: String(w2) });
  try { await ready(c2); const r = await get(w2, "/x"); assert.equal(r.status, 503); } finally { t2.c.kill(); }
});

test("sandbox mode refuses to start when the control port would be reachable from outside loopback or the ports collide", async () => {
  const a = start({ RELAY_PORT: String(await freePort()), RELAY_HOST: "0.0.0.0", VYOMI_WORKLOAD_PORT: String(await freePort()) });
  assert.equal(await a.exited, 2); assert.match(a.out(), /loopback/);
  const p = await freePort(), b = start({ RELAY_PORT: String(p), VYOMI_WORKLOAD_PORT: String(p) });
  assert.equal(await b.exited, 2); assert.match(b.out(), /other than RELAY_PORT/);
});

test("without VYOMI_WORKLOAD_PORT there is no second listener", async () => {
  const c3 = await freePort(), t3 = start({ RELAY_PORT: String(c3) });
  try { await ready(c3); assert.doesNotMatch(t3.out(), /sandbox /); } finally { t3.c.kill(); }
});
