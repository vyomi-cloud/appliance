/* Tab connector of the security pack (wasm/pack-link.js VyomiPackConnector + VyomiPack, and the pack-mode wiring in relay-shared-worker.js).
 *   WS_PKG=<path to ws> node --test wasm/relay/test-pack-link.mjs
 * A tiny in-test rendezvous speaks section 1 of docs/architecture/v4.0/branches/security-pack-compute.md (the RUNNER slice's
 * pack-relay-stub.mjs is not required). NOT covered: a real browser tab / SharedWorker / Pyodide (see the report). */
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
import os from "node:os";
import { spawnSync } from "node:child_process";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const req = createRequire(import.meta.url);
const { WebSocket, WebSocketServer } = req(process.env.WS_PKG || "ws");
const linkSrc = fs.readFileSync(path.resolve(here, "../pack-link.js"), "utf8");
const workerSrc = fs.readFileSync(path.resolve(here, "relay-shared-worker.js"), "utf8");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const until = async (fn, ms = 3000) => { const t = Date.now(); while (Date.now() - t < ms) { const v = await fn(); if (v) return v; await sleep(10); } throw new Error("timed out waiting: " + fn); };

function loadLink(extra = {}) {   // evaluate the plain script in a fresh global (worker-like unless a window is given)
  const g = { console, Date, JSON, Promise, Buffer, Object, Math, encodeURIComponent, setTimeout, clearTimeout, ...extra };
  vm.createContext(g); vm.runInContext(extra.__window ? "var window = globalThis;" : "", g);
  vm.runInContext(linkSrc, g, { filename: "pack-link.js" });
  return g;
}
const Conn = loadLink().VyomiPackConnector;

// ---- in-test rendezvous (tab side only) ----
const SECRET = "tab-secret-1", SESSION = "sess-1";
let wss, port, conns, behavior;
before(async () => { wss = new WebSocketServer({ port: 0, host: "127.0.0.1" }); await new Promise((r) => wss.on("listening", r)); port = wss.address().port;
  wss.on("connection", (s, rq) => {
    const c = { s, url: rq.url, got: [], authed: false };
    conns.push(c);
    s.on("message", (d, bin) => {
      if (bin) return;
      const m = JSON.parse(d.toString()); c.got.push(m);
      if (!c.authed) {
        if (m.type === "auth" && m.secret === SECRET && behavior.accept !== false) { c.authed = true; if (!behavior.silent) s.send(JSON.stringify({ type: "hello", role: "tab", session_id: SESSION, expires_at: behavior.expires_at || new Date(Date.now() + 3600e3).toISOString() })); }
        else s.close(4001, "bad auth");
      }
    });
    if (behavior.onConn) behavior.onConn(c);
  }); });
after(() => { wss.close(); });
const reset = (b = {}) => { conns = []; behavior = b; };
const url = () => "ws://127.0.0.1:" + port + "/pack/relay/tab";
const b64 = (o) => Buffer.from(JSON.stringify(o)).toString("base64");
function make({ handle, delays } = {}) {
  const states = [];
  const c = Conn.create({ WebSocket, handle: handle || (async (r, reply) => reply({ status: 200, headers: { "content-type": "application/json" }, body: b64({ echo: r.path }) })),
    onState: (i) => states.push(i.state), log: () => {},
    ...(delays ? { setTimeout: (fn, ms) => { delays.push(ms); return setTimeout(fn, 5); } } : {}) });
  return { c, states };
}
const REQ = (id, p = "/x") => JSON.stringify({ id, method: "GET", path: p, query: "a=b", headers: {}, body: "" });

test("dials ?session=ID, auth is the first message, then hello -> waiting_runner", async () => {
  reset(); const { c, states } = make();
  c.connect({ relay_ws: url(), session_id: SESSION, secret: SECRET, expires_at: new Date(Date.now() + 3600e3).toISOString() });
  await until(() => conns[0] && conns[0].authed && c.status().state === "waiting_runner");
  assert.match(conns[0].url, /\?session=sess-1$/);
  assert.deepEqual(conns[0].got[0], { type: "auth", secret: SECRET });
  assert.equal(conns[0].got.length, 1);
  assert.ok(states.includes("connecting"));
  c.disconnect();
});

test("request frame round trip keeps the id and the response shape; handler error -> 500 frame", async () => {
  reset(); const { c } = make({ handle: async (r, reply) => { if (r.path === "/boom") throw new Error("kaput"); reply({ status: 201, headers: { h: "v" }, body: b64({ m: r.method, q: r.query }) }); } });
  c.connect({ relay_ws: url(), session_id: SESSION, secret: SECRET });
  await until(() => c.status().state === "waiting_runner");
  const s = conns[0].s, replies = [];
  s.on("message", (d) => replies.push(JSON.parse(d.toString())));
  s.send(REQ(7)); s.send(REQ(8, "/boom"));
  await until(() => replies.filter((r) => r.id !== undefined).length === 2);
  const r7 = replies.find((r) => r.id === 7), r8 = replies.find((r) => r.id === 8);
  assert.equal(r7.status, 201); assert.deepEqual(JSON.parse(Buffer.from(r7.body, "base64")), { m: "GET", q: "a=b" });
  assert.equal(r8.status, 500); assert.match(Buffer.from(r8.body, "base64").toString(), /kaput/);
  assert.equal(c.status().served, 2);
  c.disconnect();
});

test("peer up/down drives live <-> waiting_runner; ping is answered with pong; unknown control types are dropped", async () => {
  reset(); const { c } = make();
  c.connect({ relay_ws: url(), session_id: SESSION, secret: SECRET });
  await until(() => c.status().state === "waiting_runner");
  const s = conns[0].s;
  s.send(JSON.stringify({ type: "peer", role: "runner", state: "up" }));
  await until(() => c.status().state === "live" && c.status().peer_runner);
  s.send(JSON.stringify({ type: "ping" })); s.send(JSON.stringify({ type: "mystery", id: 1, method: "GET" }));
  await until(() => conns[0].got.some((m) => m.type === "pong"));
  assert.equal(conns[0].got.filter((m) => m.id !== undefined).length, 0, "an unknown type must not be served");
  s.send(JSON.stringify({ type: "peer", role: "runner", state: "down" }));
  await until(() => c.status().state === "waiting_runner" && !c.status().peer_runner);
  c.disconnect();
});

test("a request that arrives before hello is never served", async () => {
  reset({ silent: true, onConn: (cn) => cn.s.send(REQ(1)) }); const { c } = make();
  c.connect({ relay_ws: url(), session_id: SESSION, secret: SECRET });
  await until(() => conns[0] && conns[0].authed); await sleep(150);
  assert.equal(conns[0].got.filter((m) => m.id !== undefined).length, 0);
  c.disconnect();
});

for (const code of [4001, 4003, 4004, 4005, 4006]) {
  test("close " + code + " does not reconnect", async () => {
    reset(); const delays = []; const { c, states } = make({ delays });
    c.connect({ relay_ws: url(), session_id: SESSION, secret: SECRET });
    await until(() => c.status().state === "waiting_runner");
    conns[0].s.send(JSON.stringify({ type: "close", code, reason: "r" })); conns[0].s.close(code, "r");
    await until(() => ["ended", "error"].includes(c.status().state));
    await sleep(120);
    assert.equal(conns.length, 1, "no second dial"); assert.equal(delays.length, 0);
    assert.equal(c.status().close_code, code);
    assert.equal(c.status().state, code === 4003 ? "ended" : "error");
  });
}

test("a wrong secret is answered 4001 by the relay and the connector stops (no retry loop)", async () => {
  reset(); const { c } = make();
  c.connect({ relay_ws: url(), session_id: SESSION, secret: "wrong" });
  await until(() => c.status().state === "error"); await sleep(100);
  assert.equal(conns.length, 1); assert.equal(c.status().close_code, 4001);
});

test("4002 = taken over by another tab: state superseded, no reconnect", async () => {
  reset(); const delays = []; const { c } = make({ delays });
  c.connect({ relay_ws: url(), session_id: SESSION, secret: SECRET });
  await until(() => c.status().state === "waiting_runner");
  conns[0].s.close(4002, "superseded");
  await until(() => c.status().state === "superseded"); await sleep(100);
  assert.equal(conns.length, 1); assert.equal(delays.length, 0); assert.match(c.status().reason, /another tab/);
});

test("network drop reconnects with backoff 1,2,4,... and re-auths; backoff resets after hello", async () => {
  reset({ accept: true }); const delays = []; const { c } = make({ delays });
  c.connect({ relay_ws: url(), session_id: SESSION, secret: SECRET });
  await until(() => c.status().state === "waiting_runner");
  conns[0].s.terminate();                                       // 1006
  await until(() => conns.length === 2 && c.status().state === "waiting_runner");
  assert.deepEqual(conns[1].got[0], { type: "auth", secret: SECRET });
  conns[1].s.close(1012, "restart");                            // server restart: reconnect too
  await until(() => conns.length === 3 && c.status().state === "waiting_runner");
  assert.deepEqual(delays, [1000, 1000], "hello resets the backoff");
  // while the relay refuses to say hello the delays double up to 30 s
  behavior.silent = true; conns[2].s.terminate();
  await until(() => conns.length === 4); conns[3].s.terminate();
  await until(() => conns.length === 5); conns[4].s.terminate();
  await until(() => conns.length === 6);
  assert.deepEqual(delays.slice(2), [1000, 2000, 4000]);
  c.disconnect();
  assert.deepEqual([...Conn.BACKOFF_MS], [1000, 2000, 4000, 8000, 16000, 30000]);
});

test("after expires_at the connector stops instead of redialling", async () => {
  reset({ expires_at: new Date(Date.now() + 150).toISOString() }); const { c } = make({ delays: [] });
  c.connect({ relay_ws: url(), session_id: SESSION, secret: SECRET, expires_at: new Date(Date.now() + 150).toISOString() });
  await until(() => c.status().state === "waiting_runner");
  await sleep(200); conns[0].s.terminate();
  await until(() => c.status().state === "ended"); await sleep(80);
  assert.equal(conns.length, 1); assert.equal(c.status().close_code, 4003);
});

test("disconnect() tells the relay {type:end}, closes, and never redials", async () => {
  reset(); const { c } = make({ delays: [] });
  c.connect({ relay_ws: url(), session_id: SESSION, secret: SECRET });
  await until(() => c.status().state === "waiting_runner");
  c.disconnect();
  await until(() => conns[0].got.some((m) => m.type === "end")); await sleep(100);
  assert.equal(conns.length, 1); assert.equal(c.status().state, "ended"); assert.equal(c.active(), false);
});

test("connect() while connected replaces the old socket (one socket per connector)", async () => {
  reset(); const { c } = make();
  c.connect({ relay_ws: url(), session_id: SESSION, secret: SECRET });
  await until(() => c.status().state === "waiting_runner");
  c.connect({ relay_ws: url(), session_id: SESSION, secret: SECRET });
  await until(() => conns.length === 2 && c.status().state === "waiting_runner");
  assert.equal(conns[0].s.readyState === WebSocket.OPEN, false);
  assert.throws(() => c.connect({ relay_ws: url() }), /needs relay_ws, session_id and secret/);
  c.disconnect();
});

// ---- page API (VyomiPack) with fakes for fetch / SharedWorker / BroadcastChannel ----
test("VyomiPack.start posts /api/pack/sessions with the CSRF header, forwards pack-connect, keeps the secret out of storage/broadcast", async () => {
  const posted = [], fetched = [], bcMsgs = [];
  class FakeSW { constructor(u, o) { this.u = u; this.o = o; this.port = { start() {}, postMessage: (m) => posted.push(m), onmessage: null }; FakeSW.last = this; } }
  class FakeBC { postMessage(m) { bcMsgs.push(m); } }
  const store = { setItem() { throw new Error("secret must not be persisted"); }, getItem() { return null; } };
  const fetchFake = async (u, init) => { fetched.push({ u, init });
    if (u.endsWith("/stop")) return { ok: true, json: async () => ({}) };
    return { ok: true, json: async () => ({ session_id: "S9", state: "created", tab_secret: "TS", relay_ws: "wss://p.example/pack/relay/tab", expires_at: "2099-01-01T00:00:00Z", pairing_command: "curl -fsSL https://p.example/pack/cloudshell.sh | sh -s -- ABCDE23456" }) }; };
  const g = loadLink({ __window: true, SharedWorker: FakeSW, BroadcastChannel: FakeBC, fetch: fetchFake, localStorage: store, sessionStorage: store, location: { pathname: "/nano/clouds.html" }, document: {}, URL, SharedArrayBuffer });
  const P = g.VyomiPack; assert.ok(P);
  const seen = []; P.onchange((s) => seen.push(s.state));
  const st = await P.start({ runner_kind: "cloudshell" });
  assert.equal(fetched[0].u, "/api/pack/sessions");
  assert.equal(fetched[0].init.credentials, "include"); assert.equal(fetched[0].init.headers["X-Requested-With"], "vyomi-pack");
  assert.deepEqual(JSON.parse(fetched[0].init.body), { runner_kind: "cloudshell", offering_id: null, ttl_minutes: 120 });
  assert.deepEqual(JSON.parse(JSON.stringify(posted[0])), { type: "pack-connect", relay_ws: "wss://p.example/pack/relay/tab", session_id: "S9", secret: "TS", expires_at: "2099-01-01T00:00:00Z" });
  assert.equal(FakeSW.last.o.name, "nano-relay-v4"); assert.match(FakeSW.last.u, /\/relay\/relay-shared-worker\.js\?v=4$/);
  assert.equal(st.state, "waiting_runner"); assert.match(st.code, /sh -s -- ABCDE23456$/);
  assert.deepEqual(seen.slice(0, 2), ["creating", "waiting_runner"]);
  assert.ok(bcMsgs.length >= 2 && bcMsgs.every((m) => !JSON.stringify(m).includes("TS")), "tab secret is never broadcast");
  assert.ok(!("tab_secret" in P.status()) && !JSON.stringify(P.status()).includes("TS"));
  await assert.rejects(P.start(), /already running/);
  // worker status feeds the state machine
  FakeSW.last.port.onmessage({ data: { type: "pack-status", state: "live", peer_runner: true } });
  assert.equal(P.status().state, "live"); assert.equal(P.status().peer_runner, true);
  await P.stop();
  assert.equal(posted[1].type, "pack-disconnect");
  assert.equal(fetched.at(-1).u, "/api/pack/sessions/S9/stop");
  assert.equal(P.status().state, "ended"); assert.equal(P.status().code, null);
});

test("VyomiPack.start failure -> state error, nothing forwarded to the worker", async () => {
  const posted = [];
  class FakeSW { constructor() { this.port = { start() {}, postMessage: (m) => posted.push(m) }; } }
  const g = loadLink({ __window: true, SharedWorker: FakeSW, BroadcastChannel: class { postMessage() {} }, fetch: async () => ({ ok: false, status: 403, json: async () => ({ error: "kill_switch" }) }), location: { pathname: "/" }, document: {}, URL });
  await assert.rejects(g.VyomiPack.start(), /kill_switch/);
  assert.equal(g.VyomiPack.status().state, "error"); assert.equal(posted.length, 0);
  assert.ok(!("tab_secret" in g.VyomiPack.status()));
});

// ---- shared worker wiring (static: the worker needs Pyodide and a browser, so it is NOT executed here) ----
test("relay-shared-worker.js wiring: pack-connect / pack-disconnect, one frame handler for all modes, no idle pause, secret not logged", () => {
  assert.match(workerSrc, /import "\.\.\/pack-link\.js"/);
  assert.match(workerSrc, /m\.type === "pack-connect"/); assert.match(workerSrc, /m\.type === "pack-disconnect"/);
  assert.match(workerSrc, /async function serveReq\(req, send\)/);
  assert.equal((workerSrc.match(/await serveReq\(/g) || []).length, 2, "local/cloud socket and pack mode share the same handler");
  assert.match(workerSrc, /state\.noIdle = true/);
  assert.match(workerSrc, /if \(state\.mode === "pack"\) \{ log\("pack session active/);   // start() refused while in pack mode
  assert.ok(!/log\([^)]*m\.secret/.test(workerSrc) && !/pack-status[^;]*secret/.test(workerSrc));
  const tmp = path.join(fs.mkdtempSync(path.join(os.tmpdir(), "pk-")), "worker.mjs"); fs.writeFileSync(tmp, workerSrc);
  assert.equal(spawnSync(process.execPath, ["--check", tmp]).status, 0, "worker parses as an ES module");
});

test("pack-link.js is a classic script usable by a worker (no export syntax) and pack-panel.js parses", () => {
  assert.ok(!/^\s*export\s/m.test(linkSrc));
  new vm.Script(fs.readFileSync(path.resolve(here, "../pack-panel.js"), "utf8"));
});

// ---- adversarial additions ----
test("a relayed `close` control frame cannot override the socket's real close code (no reconnect-suppression by injected text)", async () => {
  reset(); const r2 = make({ delays: [] });
  r2.c.connect({ relay_ws: url(), session_id: SESSION, secret: SECRET });
  await until(() => r2.c.status().state === "waiting_runner");
  conns[0].s.send(JSON.stringify({ type: "close", code: 4004, reason: "injected" })); await sleep(30);
  conns[0].s.close(4002, "superseded");
  await until(() => r2.c.status().state === "superseded");
  assert.equal(r2.c.status().close_code, 4002, "the real 4002 wins over the injected 4004");
});

test("a request after expires_at is refused and the link ends (the TTL binds the tab while connected)", async () => {
  reset(); const exp = new Date(Date.now() + 200).toISOString(); let handled = 0;
  const { c } = make({ handle: async (r, reply) => { handled++; reply({ status: 200, headers: {}, body: "" }); } });
  c.connect({ relay_ws: url(), session_id: SESSION, secret: SECRET, expires_at: exp });
  behavior.expires_at = exp;
  await until(() => c.status().state === "waiting_runner");
  await sleep(250); conns[0].s.send(REQ(1));
  await until(() => c.status().state === "ended"); assert.equal(handled, 0); assert.equal(c.status().close_code, 4003);
});

test("more than 64 in-flight requests are answered 429 locally; frames with a bad id/method are ignored; the secret is dropped after a fatal close", async () => {
  reset(); const gates = []; const { c } = make({ handle: (r, reply) => new Promise((res) => gates.push(() => { reply({ status: 200, headers: {}, body: "" }); res(); })) });
  c.connect({ relay_ws: url(), session_id: SESSION, secret: SECRET });
  await until(() => c.status().state === "waiting_runner");
  const got = []; conns[0].s.on("message", (d) => got.push(JSON.parse(d.toString())));
  for (let i = 1; i <= 65; i++) conns[0].s.send(REQ(i));
  conns[0].s.send(JSON.stringify({ id: { x: 1 }, method: "GET" })); conns[0].s.send(JSON.stringify({ id: 99, method: 5 }));
  await until(() => got.some((r) => r.status === 429));
  const r429 = got.find((r) => r.status === 429); assert.equal(r429.id, 65); assert.equal(r429.headers["x-vyomi-hub"], "1");
  assert.equal(gates.length, 64);
  gates.forEach((g) => g()); await until(() => got.filter((r) => r.status === 200).length === 64);
  conns[0].s.close(4004, "revoked"); await until(() => c.status().state === "error");
});

test("a handler that resolves without replying still answers (no leaked in-flight slot)", async () => {
  reset(); const { c } = make({ handle: async () => {} });
  c.connect({ relay_ws: url(), session_id: SESSION, secret: SECRET });
  await until(() => c.status().state === "waiting_runner");
  const got = []; conns[0].s.on("message", (d) => got.push(JSON.parse(d.toString())));
  conns[0].s.send(REQ(5)); await until(() => got.some((r) => r.id === 5 && r.status === 500));
  c.disconnect();
});

test("worker wiring: a finished pack session returns the worker to local/cloud mode; stale connector cannot dial after a newer pack-connect", () => {
  assert.match(workerSrc, /info\.state === "ended" \|\| info\.state === "error" \|\| info\.state === "superseded"\)\) \{ state\.mode = null/);
  assert.match(workerSrc, /packConn !== conn\) return;/);
  assert.match(workerSrc, /conn\.connect\(\{ relay_ws/);
});
