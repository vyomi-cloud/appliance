/* Pack mode of vyomi-tunnel (runner side): the workload port is served through the rendezvous relay, failing closed.
 *   WS_PKG=<path to ws> node --test wasm/relay/test-sandbox-dial.mjs
 * Runs the real vyomi-tunnel against pack-relay-stub.mjs (an in-process relay speaking spec section 1) with a fake Nano tab. */
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import http from "node:http";
import net from "node:net";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { startPackRelayStub } from "./pack-relay-stub.mjs";
import { createPackLink, checkRelayUrl, FATAL_CODES, BACKOFF_MS } from "./sandbox-dial.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const bin = path.resolve(here, "../../packaging/tunnel/bin/vyomi-tunnel.mjs");
const { WebSocket } = createRequire(import.meta.url)(process.env.WS_PKG || "ws");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const freePort = () => new Promise((r) => { const s = net.createServer(); s.listen(0, "127.0.0.1", () => { const p = s.address().port; s.close(() => r(p)); }); });
const until = async (fn, ms = 8000) => { const t = Date.now(); for (;;) { const v = await fn(); if (v) return v; if (Date.now() - t > ms) throw new Error("timed out waiting: " + fn); await sleep(40); } };
const call = (port, p, { method = "GET", body, headers = {} } = {}) => new Promise((resolve, reject) => {
  const req = http.request({ host: "127.0.0.1", port, path: p, method, headers }, (res) => { const c = []; res.on("data", (d) => c.push(d)); res.on("end", () => resolve({ status: res.statusCode, headers: res.headers, body: Buffer.concat(c).toString() })); });
  req.on("error", reject); req.setTimeout(8000, () => req.destroy(new Error("timeout"))); req.end(body);
});

let relay, scratch;
before(async () => { relay = await startPackRelayStub({ tabTimeoutMs: 1500 }); scratch = fs.mkdtempSync(path.join(os.tmpdir(), "vt-pack-")); });
after(async () => { await relay.close(); });

/** A fake Nano tab on the relay: answers every request with TAB:<method> <path>?<query>. */
async function fakeTab(s, { answer = true } = {}) {
  const seen = [];
  const ws = new WebSocket(relay.tabWs() + "?session=" + s.session_id);
  await new Promise((r) => ws.on("open", r));
  ws.send(JSON.stringify({ type: "auth", secret: s.tab_secret }));
  ws.on("message", (d) => {
    const m = JSON.parse(d); if (m.type === "ping") return ws.send(JSON.stringify({ type: "pong" }));
    if (m.id === undefined) return;
    seen.push(m);
    if (answer) ws.send(JSON.stringify({ id: m.id, status: 201, headers: { "content-type": "text/plain", "x-from": "tab" }, body: Buffer.from(`TAB:${m.method} ${m.path}?${m.query}|${Buffer.from(m.body, "base64")}`).toString("base64") }));
  });
  await until(() => relay.stats(s).tab);
  return { ws, seen };
}

/** Start the real tunnel in pack mode for session s. */
async function tunnel(s, extra = {}) {
  const control = await freePort(), work = await freePort();
  const home = fs.mkdtempSync(path.join(scratch, "home-"));
  const secretFile = path.join(home, "secret"); fs.writeFileSync(secretFile, s.runner_secret + "\n", { mode: 0o600 });
  const env = { ...process.env, HOME: home, USERPROFILE: home, VYOMI_HOME: path.join(home, ".vyomi"), RELAY_PORT: String(control), VYOMI_WORKLOAD_PORT: String(work),
    VYOMI_PACK_RELAY: relay.runnerWs(), VYOMI_PACK_SESSION: s.session_id, VYOMI_PACK_SECRET_FILE: secretFile, ...extra };
  const c = spawn(process.execPath, [bin], { env, stdio: ["ignore", "pipe", "pipe"] });
  let out = ""; c.stdout.on("data", (d) => { out += d; }); c.stderr.on("data", (d) => { out += d; });
  const exited = new Promise((r) => c.on("close", (code) => r(code)));
  return { c, control, work, out: () => out, exited, kill: () => c.kill() };
}

test("workload requests go over the relay to the tab, with the Nano tab frame shape", async () => {
  const s = relay.createSession(); const tab = await fakeTab(s); const t = await tunnel(s);
  try {
    await until(() => relay.stats(s).runner);
    const r = await until(async () => { const x = await call(t.work, "/bucket/key?a=b&c=d", { method: "PUT", body: "hello" }); return x.status === 201 ? x : null; });
    assert.equal(r.body, "TAB:PUT /bucket/key?a=b&c=d|hello");
    assert.equal(r.headers["x-from"], "tab");
    const m = tab.seen.at(-1);
    assert.equal(typeof m.id, "number"); assert.equal(m.query, "a=b&c=d"); assert.equal(m.path, "/bucket/key");
    assert.equal(relay.stats(s).runnerAuth, "Bearer " + s.runner_secret, "dialled with the Bearer secret");
    assert.ok(!t.out().includes(s.runner_secret), "the secret is never logged");
    const h = JSON.parse((await call(t.control, "/health")).body);
    assert.equal(h.pack.link, "up");
  } finally { tab.ws.close(); t.kill(); await t.exited; }
});

test("no tab: 503 from the relay, and a local tab on the control port is never used", async () => {
  const s = relay.createSession(); const t = await tunnel(s);
  let local;
  try {
    await until(async () => { try { await call(t.control, "/health"); return true; } catch { return false; } });
    local = new WebSocket(`ws://127.0.0.1:${t.control}/register`);   // no Origin: a command-line client may register on the control port
    const localSeen = []; local.on("message", (d) => { const m = JSON.parse(d); if (m.id !== undefined) localSeen.push(m); });
    await new Promise((r) => local.on("open", r));
    await until(() => relay.stats(s).runner);
    const r = await call(t.work, "/x");
    assert.equal(r.status, 503); assert.equal(JSON.parse(r.body).error, "no_tab"); assert.equal(r.headers["x-vyomi-hub"], "1");
    assert.equal(localSeen.length, 0, "no fallback to a local tab");
  } finally { local && local.close(); t.kill(); await t.exited; }
});

test("tab drops: 503 at once; tab returns: traffic resumes", async () => {
  const s = relay.createSession(); let tab = await fakeTab(s); const t = await tunnel(s);
  try {
    await until(() => relay.stats(s).runner);
    await until(async () => (await call(t.work, "/a")).status === 201);
    relay.dropTab(s); await until(() => !relay.stats(s).tab);
    await until(async () => (await call(t.work, "/a")).status === 503);
    tab = await fakeTab(s);
    await until(async () => (await call(t.work, "/a")).status === 201);
  } finally { tab.ws.close(); t.kill(); await t.exited; }
});

test("relay link dropped: 503 while down (never a local tab), redials with the same secret, then serves again", async () => {
  const s = relay.createSession(); const tab = await fakeTab(s); const t = await tunnel(s);
  try {
    await until(() => relay.stats(s).runner);
    await until(async () => (await call(t.work, "/a")).status === 201);
    relay.dropRunner(s, 1006);
    await until(async () => JSON.parse((await call(t.control, "/health")).body).pack.link === "down");
    const r = await call(t.work, "/a");
    assert.equal(r.status, 503); assert.equal(JSON.parse(r.body).error, "link_down");
    await until(() => relay.stats(s).runner, 6000);   // first backoff step is 1 s
    assert.ok(relay.stats(s).runnerDials >= 2);
    await until(async () => (await call(t.work, "/a")).status === 201);
  } finally { tab.ws.close(); t.kill(); await t.exited; }
});

test("a tab that never answers: 504 tab_timeout from the relay", async () => {
  const s = relay.createSession(); const tab = await fakeTab(s, { answer: false }); const t = await tunnel(s);
  try {
    await until(() => relay.stats(s).runner);
    const r = await call(t.work, "/slow");
    assert.equal(r.status, 504); assert.equal(JSON.parse(r.body).error, "tab_timeout"); assert.equal(r.headers["x-vyomi-hub"], "1");
  } finally { tab.ws.close(); t.kill(); await t.exited; }
});

for (const code of [...FATAL_CODES].sort()) {
  test(`relay close ${code}: the process exits and the workload port goes dead (fail closed)`, async () => {
    const s = relay.createSession(); const t = await tunnel(s);
    await until(() => relay.stats(s).runner);
    relay.dropRunner(s, code);
    const exit = await Promise.race([t.exited, sleep(6000).then(() => "still running")]);
    assert.notEqual(exit, "still running", t.out()); assert.notEqual(exit, 0);
    await assert.rejects(call(t.work, "/x"));
    assert.equal(relay.stats(s).runnerDials, 1, "no reconnect");
  });
}

test("a wrong runner secret is rejected by the relay (4001) and the tunnel exits without retrying", async () => {
  const s = relay.createSession(); const t = await tunnel({ ...s, runner_secret: "not-the-secret" });
  const exit = await Promise.race([t.exited, sleep(6000).then(() => "still running")]);
  assert.notEqual(exit, "still running", t.out()); assert.notEqual(exit, 0);
  assert.equal(relay.stats(s).runnerDials, 0);
});

test("misconfiguration is refused at start", async () => {
  const s = relay.createSession();
  const cases = [
    [{ VYOMI_PACK_RELAY: "ws://relay.example.com/pack/relay/runner" }, /wss/],
    [{ VYOMI_PACK_SECRET_FILE: path.join(scratch, "missing") }, /ENOENT|secret/],
    [{ VYOMI_PACK_SECRET_FILE: "" }, /VYOMI_PACK_SECRET_FILE is required/],
    [{ VYOMI_WORKLOAD_PORT: "" }, /needs VYOMI_WORKLOAD_PORT/],
  ];
  for (const [extra, re] of cases) {
    const t = await tunnel(s, extra);
    const exit = await Promise.race([t.exited, sleep(5000).then(() => "still running")]);
    assert.equal(exit, 2, `${JSON.stringify(extra)}: ${t.out()}`); assert.match(t.out(), re);
  }
});

test("dialler unit: backoff 1,2,4,8,16,30 s and wss-only", async () => {
  assert.deepEqual(BACKOFF_MS, [1000, 2000, 4000, 8000, 16000, 30000]);
  assert.throws(() => checkRelayUrl("ws://example.com/x")); assert.throws(() => checkRelayUrl("https://example.com/x"));
  checkRelayUrl("wss://vyomi.cloud/pack/relay/runner"); checkRelayUrl("ws://127.0.0.1:1/x");
  const times = [];
  class FakeWS { constructor() { times.push(Date.now()); this.h = {}; setTimeout(() => this.h.close && this.h.close(1006), 1); }
    on(e, f) { this.h[e] = f; } close() {} static get OPEN() { return 1; } }
  const link = createPackLink({ relay: "wss://x.example/r", session: "s", secret: "k", WebSocket: FakeWS, backoff: [30, 60, 120] });
  link.start(); await sleep(450); link.stop();
  assert.ok(times.length >= 4, `dials: ${times.length}`);
  const gaps = times.slice(1).map((t, i) => t - times[i]);
  assert.ok(gaps[0] >= 29 && gaps[1] >= 59 && gaps[2] >= 119, `gaps ${gaps}`);
  assert.ok(gaps[2] < 400);
  assert.equal((await link.request({ method: "GET", path: "/" })).status, 503);
});


test("hardening: oversize body 413 locally, upgrade 403 is fatal, 4002 is fatal, expiry ends the link, bad tab status does not crash", async () => {
  // oversize + in-flight cap, against a link that is up (stub relay, fake tab that never answers)
  const s = relay.createSession(); const tab = await fakeTab(s, { answer: false });
  const link = createPackLink({ relay: relay.runnerWs(), session: s.session_id, secret: s.runner_secret, timeoutMs: 3000 });
  link.start(); await until(() => link.state().link === "up"); await until(() => link.state().peer === "up");
  assert.equal((await link.request({ method: "PUT", path: "/", body: Buffer.alloc(6_000_001) })).status, 413);
  const many = Array.from({ length: 70 }, () => link.request({ method: "GET", path: "/" }));
  const rs = await Promise.all(many);
  assert.equal(rs.filter((r) => r.status === 429).length, 6, "64 in flight, the rest refused locally");
  link.stop(); tab.ws.close();
  // an upgrade refused with 403 (relay rejecting before accept) is fatal, not a retry loop
  const srv = http.createServer(); srv.on("upgrade", (q, sock) => { sock.write("HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n"); sock.destroy(); });
  await new Promise((r) => srv.listen(0, "127.0.0.1", r));
  let fatalCode = null;
  const l2 = createPackLink({ relay: `ws://127.0.0.1:${srv.address().port}/x`, session: "s", secret: "k", onFatal: (c) => { fatalCode = c; } });
  l2.start(); await until(() => fatalCode, 4000); assert.equal(fatalCode, 4001); l2.stop(); srv.close();
  // superseded (4002) ends the runner instead of fighting for the session
  const s2 = relay.createSession(); let c2 = null;
  const l3 = createPackLink({ relay: relay.runnerWs(), session: s2.session_id, secret: s2.runner_secret, onFatal: (c) => { c2 = c; } });
  l3.start(); await until(() => l3.state().link === "up"); relay.dropRunner(s2, 4002); await until(() => c2, 4000); assert.equal(c2, 4002); l3.stop();
  // the session expiry is enforced locally even if the relay never says so
  const s3 = relay.createSession({ ttlMs: -4000 }); let c3 = null;   // already past; the grace is 5 s
  const l4 = createPackLink({ relay: relay.runnerWs(), session: s3.session_id, secret: s3.runner_secret, onFatal: (c) => { c3 = c; } });
  l4.start(); await until(() => c3, 9000); assert.equal(c3, 4003); l4.stop();
});

test("a tab answering with an invalid status or header does not crash the tunnel", async () => {
  const s = relay.createSession(); const t = await tunnel(s);
  const ws = new WebSocket(relay.tabWs() + "?session=" + s.session_id);
  await new Promise((r) => ws.on("open", r)); ws.send(JSON.stringify({ type: "auth", secret: s.tab_secret }));
  ws.on("message", (d) => { const m = JSON.parse(d); if (m.type === "ping") return ws.send(JSON.stringify({ type: "pong" })); if (m.id !== undefined) ws.send(JSON.stringify({ id: m.id, status: 99, headers: { "x-bad": "a\nb" }, body: "" })); });
  try {
    await until(() => relay.stats(s).tab && relay.stats(s).runner);
    const r = await until(async () => { const x = await call(t.work, "/a"); return x.status !== 503 ? x : null; });
    assert.equal(r.status, 502);
    assert.equal((await call(t.work, "/a")).status, 502, "still serving");
  } finally { ws.close(); t.kill(); await t.exited; }
});

// ---- shell scripts (packaging/tunnel/pack). Real netns/nft cannot run here: lockdown is a recording fake, and `print` is checked as text. ----
const packDir = path.resolve(here, "../../packaging/tunnel/pack");
const run = (cmd, args, env = {}) => new Promise((resolve) => {
  const c = spawn(cmd, args, { env: { ...process.env, ...env }, stdio: ["ignore", "pipe", "pipe"] });
  let out = ""; c.stdout.on("data", (d) => { out += d; }); c.stderr.on("data", (d) => { out += d; });
  c.on("close", (code) => resolve({ code, out }));
});

test("shell scripts parse", async () => {
  for (const f of ["lockdown.sh", "selfcheck.sh", "agent.sh"]) assert.equal((await run("bash", ["-n", path.join(packDir, f)])).code, 0, f);
  assert.equal((await run("sh", ["-n", path.join(packDir, "cloudshell.sh")])).code, 0);
});

test("lockdown.sh print: namespace, veth, nft text, uid drop, clean env without runner secrets", async () => {
  const r = await run("bash", [path.join(packDir, "lockdown.sh"), "print", "8091"], { GITHUB_TOKEN: "ghs_SECRETTOKEN", AWS_SECRET_ACCESS_KEY: "REALAWSSECRET", ACTIONS_RUNTIME_TOKEN: "rt_SECRET" });
  assert.equal(r.code, 0, r.out);
  for (const must of ["ip netns add wl", "ip link add vh type veth peer name vw", "10.200.0.1/30", "10.200.0.2/30", "disable_ipv6=1", "nft -f -", "table inet vyomi",
    "tcp dport 8091", "setpriv --reuid=65534 --regid=65534 --clear-groups --no-new-privs env -i", "AWS_ENDPOINT_URL=http://10.200.0.1:8091", "delete table inet vyomi"]) assert.ok(r.out.includes(must), "missing: " + must);
  for (const leak of ["ghs_SECRETTOKEN", "REALAWSSECRET", "rt_SECRET", "GITHUB_TOKEN"]) assert.ok(!r.out.includes(leak), "leaked: " + leak);
  assert.equal((await run("bash", [path.join(packDir, "lockdown.sh"), "print", "99999"])).code, 2);
  assert.equal((await run("bash", [path.join(packDir, "lockdown.sh"), "bogus"])).code, 2);
});

test("lockdown.sh refuses to run for real without root on Linux, and down is a no-op without it", async () => {
  if (process.platform === "linux" && process.getuid() === 0) return;   // would really execute: only exercised on a throwaway runner
  const up = await run("bash", [path.join(packDir, "lockdown.sh"), "up", "8091"]);
  assert.notEqual(up.code, 0); assert.match(up.out, /Linux only|must run as root/);
  assert.equal((await run("bash", [path.join(packDir, "lockdown.sh"), "down"])).code, 0);
});

test("selfcheck.sh: embedded python parses and the script demands its arguments", async () => {
  assert.equal((await run("bash", [path.join(packDir, "selfcheck.sh")])).code, 2);
  const src = fs.readFileSync(path.join(packDir, "selfcheck.sh"), "utf8");
  const py = src.split("python3 - \"$HOST_IP\" \"$PORT\" \"$RUNNER_IP\" <<'PY'\n")[1].split("\nPY\n")[0];
  const f = path.join(scratch, "selfcheck_embedded.py"); fs.writeFileSync(f, py);
  assert.equal((await run("python3", ["-I", "-c", `import ast,sys;ast.parse(open(sys.argv[1]).read())`, f])).code, 0);
  for (const probe of ["1.1.1.1", "8.8.8.8", "169.254.169.254", "168.63.129.16", "docker.sock", "sudo", "ipv6", "system_dns", "udp_dns"]) assert.ok(py.includes(probe), probe);
});

test("agent.sh: redeems the code, writes the secret 0600, starts the tunnel, waits for link + tab, calls lockdown up and selfcheck", async () => {
  const s = relay.createSession(); const tab = await fakeTab(s);
  const dir = fs.mkdtempSync(path.join(scratch, "agent-")); const calls = path.join(dir, "calls");
  const fake = path.join(dir, "fake-lockdown.sh");
  fs.writeFileSync(fake, `#!/usr/bin/env bash\necho "$@" >> ${calls}\n`, { mode: 0o755 });
  const work = await freePort();
  const env = { VYOMI_PACK_TEST: "1", VYOMI_PACK_LOCKDOWN: fake, VYOMI_PACK_TUNNEL_BIN: bin, VYOMI_PACK_WORKLOAD_HOST: "127.0.0.1", VYOMI_PACK_WORKLOAD_PORT: String(work), VYOMI_PACK_CONTROL_PORT: String(await freePort()),
    VYOMI_PACK_STATE_DIR: path.join(dir, "state"), HOME: dir, VYOMI_PACK_LINK_WAIT: "15", VYOMI_PACK_TAB_WAIT: "15" };
  let pid;
  try {
    const r = await run("bash", [path.join(packDir, "agent.sh"), s.code, relay.url], env);
    assert.equal(r.code, 0, r.out);
    assert.ok(r.out.includes(`::add-mask::${s.code}`) && r.out.includes(`::add-mask::${s.runner_secret}`), "code and secret are masked");
    const secretFile = path.join(dir, "state", "secret");
    assert.equal(fs.readFileSync(secretFile, "utf8").trim(), s.runner_secret);
    assert.equal(fs.statSync(secretFile).mode & 0o777, 0o600);
    assert.deepEqual(fs.readFileSync(calls, "utf8").trim().split("\n"), [`up ${work}`, "selfcheck"]);
    pid = Number(fs.readFileSync(path.join(dir, "state", "tunnel.pid"), "utf8"));
    assert.ok(relay.stats(s).runner, "the tunnel is dialled in");
    assert.ok(!fs.readFileSync(path.join(dir, "state", "tunnel.log"), "utf8").includes(s.runner_secret));
    // the code is single use
    const again = await run("bash", [path.join(packDir, "agent.sh"), s.code, relay.url], env);
    assert.notEqual(again.code, 0); assert.match(again.out, /refused the pairing code/);
  } finally { tab.ws.close(); if (pid) { try { process.kill(pid); } catch { /* */ } } }
});

test("agent.sh without the test seam refuses a non-https relay and a bad code", async () => {
  assert.notEqual((await run("bash", [path.join(packDir, "agent.sh"), "ABCDE23456", "http://example.com"])).code, 0);
  assert.notEqual((await run("bash", [path.join(packDir, "agent.sh"), "bad code!", "https://example.com"])).code, 0);
});

test("workflow template: parses, dispatch inputs, read-only token, 355 min, always() teardown, not under .github/workflows", async () => {
  const f = path.join(packDir, "vyomi-pack-runner.yml.template");
  const r = await run("python3", ["-I", "-c", `import yaml,sys,json;print(json.dumps(yaml.safe_load(open(sys.argv[1]))))`, f]);
  if (r.code !== 0 && /No module named/.test(r.out)) return;   // PyYAML missing: the structural check is skipped, not faked
  assert.equal(r.code, 0, r.out);
  const y = JSON.parse(r.out); const on = y.on || y.true;
  assert.deepEqual(Object.keys(on.workflow_dispatch.inputs).sort(), ["code", "relay_url", "ttl_minutes"]);
  assert.deepEqual(y.permissions, { contents: "read" });
  const job = y.jobs.workload; assert.equal(job["timeout-minutes"], 355);
  assert.equal(job.steps.find((x) => x.uses && x.uses.startsWith("actions/checkout")).with["persist-credentials"], false);
  const last = job.steps.at(-1); assert.equal(last.if, "always()"); assert.match(last.run, /lockdown\.sh down/);
  assert.ok(job.steps.some((x) => /agent\.sh/.test(x.run || "")) && job.steps.some((x) => /lockdown\.sh exec -- bash pack\/workload\.sh/.test(x.run || "")));
  assert.ok(!fs.existsSync(path.resolve(here, "../../.github/workflows/vyomi-pack-runner.yml")));
});
