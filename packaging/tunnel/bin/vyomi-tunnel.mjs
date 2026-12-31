#!/usr/bin/env node
// GENERATED — canonical source: wasm/relay/local-relay.mjs
// Re-sync: this entry file is hand-derived (no hosted-relay hubs): port each change of
// local-relay.mjs by hand. The other bin/*.mjs are copies of wasm/relay/<same name>, with only the version stamps changed to package.json's
// version (mesh-cli.mjs `vyomi-tunnel X.Y.Z`, credentials.mjs `version = "X.Y.Z"`). bin/mcp-launch.mjs is a plain copy. The ../mcp/ binaries
// are built by scripts/build_tunnel_mcp.sh and never committed.
/* Vyomi-Nano local relay — the local, zero-cloud reverse-tunnel. The
 * install-once counterpart to the Cloudflare Worker (worker.js): same WS
 * protocol, same external HTTP surface, but everything stays on your machine
 * (faster, private, offline, no cloud caps). Installed via `brew install
 * vyomi-tunnel` and run as `vyomi-tunnel`.
 *
 *   external app (aws-cli/SDK) ──HTTP──▶ this relay (:RELAY_PORT)
 *                                          │  WebSocket (tab registered)
 *                                          ▼
 *                                      Nano tab (Pyodide + conformance cores)
 *
 * The tab connects out to ws://host:PORT/register and is held here; external
 * HTTP requests are forwarded over that WS and correlated by id. MULTIPLE tabs may
 * register (shared worker + standalone endpoint + extra views); we keep them all,
 * prune dead ones via ping/pong liveness, and forward to the freshest OPEN one —
 * their stores are synced (nano_registry + IndexedDB) so any live tab answers
 * consistently. The Cloudflare version keys this per-session via a Durable Object.
 *
 * A GET /health endpoint (CORS + Private-Network-Access enabled) lets the Nano
 * bundle AUTO-DETECT this relay from an HTTPS tab and prefer it over the cloud
 * tunnel — and detect it the moment it's installed/started, with no reload.
 *
 * Since 1.1.0 it also bridges TCP to Nano's in-browser VMs (EC2 / Compute Engine /
 * Azure VMs, wasm/vm): each VM worker connects to /vm, gets a host port in
 * VM_PORT_MIN..VM_PORT_MAX (default 22000-22999), and `ssh -p <port> user@127.0.0.1`
 * from this machine reaches the VM's sshd (see "In-browser VM TCP bridge" below).
 *
 * Run:  vyomi-tunnel                          (brew) — or: node local-relay.mjs
 *   env: RELAY_PORT (default 8090), RELAY_HOST (default 127.0.0.1; set 0.0.0.0 for LAN),
 *        VM_PORT_MIN / VM_PORT_MAX (ssh ports for in-browser VMs)
 */
import { egress } from "./egress.mjs";
import { createLazySshHub } from "./mesh-lazy-hub.mjs";
import { createLocalGw } from "./gw-egress-node.mjs";
import { createPackLink, readSecretFile, checkRelayUrl } from "./sandbox-dial.mjs";
import { createCredsSync, originAllowed, hostIsLoopback } from "./creds-sync.mjs";
import * as csGcloud from "./cloudshell-gcloud.mjs";
import { Readable } from "node:stream";
import http from "node:http";
import net from "node:net";
import crypto from "node:crypto";
import { createRequire } from "node:module";

// `vyomi-tunnel mcp`: the Vyomi MCP server for agents, on stdin/stdout (mcp-launch.mjs). First, before the credentials gate: it needs no key,
// and stdout is the protocol channel, so nothing may be printed before it.
if (process.argv[2] === "mcp") {
  const { launchMcp } = await import("./mcp-launch.mjs");
  process.exit(await launchMcp(process.argv.slice(3), { entryUrl: import.meta.url }));
}

// CommonJS require honors NODE_PATH (unlike ESM import), so the `ws` package
// resolves wherever it's installed (e.g. NODE_PATH=/tmp/node_modules for tests).
const { WebSocketServer, WebSocket } = createRequire(import.meta.url)(process.env.WS_PKG || "ws");

function friendlyError(e) {
  const code = e && e.code;
  if (code === "EADDRINUSE") return `port ${process.env.RELAY_PORT || 8090} is already in use. A Vyomi tunnel is probably already running (check http://127.0.0.1:${process.env.RELAY_PORT || 8090}/health); stop it first, or set RELAY_PORT to another port.`;
  if (code === "EACCES") return "permission denied for that port. Use a port above 1024 (RELAY_PORT).";
  if (code === "ERR_SOCKET_BAD_PORT") return "RELAY_PORT must be a number from 1 to 65535.";
  return (e && e.message) || String(e);
}
process.on("unhandledRejection", (e) => { console.error(`vyomi-tunnel: ${friendlyError(e)}`); if (process.env.VYOMI_DEBUG) console.error(e && e.stack); process.exit(1); });

// Mesh / SSH client subcommands (no relay is started for these): login | config | connect <vm> | status | forward <target> <local>:<remote> | keep
if (["login", "config", "connect", "status", "forward", "keep", "reset", "prune", "gh-login", "gateway-backend", "list", "ls", "help", "-h", "--help", "-help", "--version", "-v", "version"].includes(process.argv[2])) {
  const { main } = await import("./mesh-cli.mjs");
  try {
    process.exit(await main(process.argv.slice(2)));
  } catch (e) {            // a user-facing tool never prints a stack trace (set VYOMI_DEBUG=1 to see it)
    console.error(`vyomi-tunnel: ${friendlyError(e)}`);
    if (process.env.VYOMI_DEBUG) console.error(e && e.stack);
    process.exit(1);
  }
}

// Anything else on the command line is a mistake: running the relay with a stray flag would silently ignore it (or crash if one is already running).
if (process.argv[2]) {
  const what = process.argv[2].startsWith("-") ? "option" : "command";
  console.error(`vyomi-tunnel: unknown ${what} "${process.argv[2]}". Run \`vyomi-tunnel help\`.`);
  process.exit(2);
}

// The tunnel keeps running even when its key is missing, revoked or wrong (a service manager would crash-loop it otherwise): the state is
// shown on /health, re-checked on a timer and when ~/.vyomi/credentials changes, and the Vyomi page can re-pair it (POST /reset).
const VERSION = "1.4.1";
const credsSync = createCredsSync({ version: VERSION, log: (m) => console.log("[creds] " + m) });
const PORT = Number(process.env.RELAY_PORT || 8090);
if (!Number.isInteger(PORT) || PORT < 1 || PORT > 65535) { console.error(`vyomi-tunnel: ${friendlyError({ code: "ERR_SOCKET_BAD_PORT" })}`); process.exit(2); }
// Mesh plane: the Nano console reaches the user's Mesh Codespace THROUGH this relay (the link runs on the laptop, over their own
// `gh codespace ssh`; opened on first use). No hosted relay, no MESH_RELAY_URL. Needs a Pro/Max key + a running Mesh Codespace.
const hub = createLazySshHub({ WebSocketServer, WebSocket, openMesh: async (o) => (await import("./mesh-cli.mjs")).openMesh(o), currentCodespace: async (o) => (await import("./mesh-cli.mjs")).currentMeshCodespace(o), log: (m) => console.log("[relay] " + m) });
const HOST = process.env.RELAY_HOST || "127.0.0.1";   // loopback-only by default; 0.0.0.0 to expose on LAN
const pending = new Map();     // id -> {resolve}
// All registered tab sockets (shared worker, standalone endpoint, extra views).
// Previously a single `tab` var was OVERWRITTEN on each /register, so N contexts
// fought — requests routed to whoever registered last (often a mid-boot/empty or
// orphaned socket) and the losers churned with code-1006. Now we keep every tab,
// prune dead ones via ping/pong liveness, and forward to the freshest OPEN one.
// Store state is synced across contexts (nano_registry + IndexedDB), so ANY live
// tab answers consistently — no need to force-close others (which would war with
// their auto-reconnect).
const tabs = new Set();        // live registrant sockets, insertion-ordered
let packLink = null;           // pack mode (VYOMI_PACK_RELAY): the dialled runner link to the portal relay; set below, null otherwise
// Extra origins that may register (comma-separated), on top of vyomi.cloud / localhost / 127.0.0.1.
const EXTRA_ORIGINS = (process.env.VYOMI_TUNNEL_ORIGINS || "").split(",").map((o) => o.trim()).filter(Boolean);
const tabOriginOk = (origin) => originAllowed(origin) || EXTRA_ORIGINS.includes(origin);
// Gateway backend egress for Nano (GET /gw-token, POST /gw-egress): mapped backends only — gw-egress-node.mjs
const gw = createLocalGw();
function pickTab() {           // most-recently-registered OPEN socket, or null
  let chosen = null;
  for (const ws of tabs) if (ws.readyState === ws.OPEN) chosen = ws;
  return chosen;
}

// CORS + Private-Network-Access headers so an HTTPS Nano tab (a "public" origin)
// may probe/reach this loopback ("private") server. Chrome ≥104 gates public→
// private requests behind a PNA preflight; the Allow-Private-Network header +
// the OPTIONS short-circuit below satisfy it. Loopback is exempt from mixed
// content, so ws://127.0.0.1 + http://127.0.0.1 work from an https page.
function cors(res, status, extra) {
  res.writeHead(status, {
    "access-control-allow-origin": "*",
    "access-control-allow-methods": "GET,PUT,POST,DELETE,HEAD,OPTIONS",
    "access-control-allow-headers": "*",
    "access-control-allow-private-network": "true",
    "access-control-max-age": "600",
    ...(extra || {}),
  });
}

// Forward one external request (body already buffered) to the registered Nano tab and relay the tab's answer.
// Pack mode: the workload talks to a Nano tab through the portal relay over the dialled link. Down link or down tab: 503, never a local tab.
const HOP_BY_HOP = new Set(["transfer-encoding", "connection", "keep-alive", "upgrade", "proxy-connection", "te", "trailer"]);
function forwardViaPack(req, res, url, chunks) {
  packLink.request({ method: req.method, path: url.pathname, query: url.searchParams.toString(), headers: req.headers, body: Buffer.concat(chunks) }).then((r) => {
    const headers = { "access-control-allow-origin": "*" };
    let declared = null;
    for (const [k, v] of Object.entries(r.headers || {})) { if (k === "content-length") { declared = v; continue; } if (!HOP_BY_HOP.has(k)) headers[k] = v; }
    const head = req.method === "HEAD";
    headers["content-length"] = head && declared != null ? String(declared) : String(r.body.length);
    try { res.writeHead(r.status, headers); }   // a bad status or header value from the far side must not crash the tunnel
    catch { res.writeHead(502, { "content-type": "application/json", "access-control-allow-origin": "*" }); return res.end(JSON.stringify({ error: "bad_response_from_tab" })); }
    res.end(head ? undefined : r.body);
  }).catch(() => { try { res.writeHead(502, { "content-type": "application/json" }); res.end(JSON.stringify({ error: "pack_error" })); } catch { /* */ } });
}

function forwardToTab(req, res, url, chunks) {
  if (packLink) return forwardViaPack(req, res, url, chunks);
  const tab = pickTab();
  if (!tab) {
    cors(res, 503, { "content-type": "text/plain" });
    return res.end("no Nano tab registered");
  }
  const query = Object.fromEntries(url.searchParams.entries());
  const id = crypto.randomUUID();
  const body = Buffer.concat(chunks);
  const timer = setTimeout(() => {
    if (pending.delete(id)) { cors(res, 504); res.end("tab timeout"); }
  }, 15000);
  pending.set(id, (resp) => {
    clearTimeout(timer);
    const buf = Buffer.from(resp.body || "", "base64");
    // Normalize to lowercase keys and drop any content-length from the handler —
    // the relay is authoritative for the actual byte count (a duplicate
    // Content-Length makes undici/fetch reject the response).
    const headers = { "access-control-allow-origin": "*" };
    let declared = null;
    for (const [k, v] of Object.entries(resp.headers || {})) {
      if (k.toLowerCase() === "content-length") { declared = v; continue; }
      headers[k.toLowerCase()] = v;
    }
    // A HEAD answer has no body but declares the size of what GET would return (S3's
    // object size): keep the handler's value there. Clients size downloads from it —
    // aws-cli 2.3x writes nothing for an object a HEAD says is 0 bytes.
    const head = req.method === "HEAD";
    headers["content-length"] = head && declared != null ? String(declared) : String(buf.length);
    res.writeHead(resp.status || 200, headers);
    res.end(head ? undefined : buf);
  });
  tab.send(JSON.stringify({
    id, method: req.method, path: url.pathname, query,
    headers: req.headers, body: body.toString("base64"),
  }));
}

const server = http.createServer((req, res) => {
  const url = new URL(req.url, "http://x");
  // Browser auto-detector: CORS/PNA preflight + the /health beacon. Kept ahead
  // of the proxy path so a real SDK request (which never sends these) is unaffected.
  if (req.method === "OPTIONS" && req.headers["access-control-request-method"]) {
    cors(res, 204); return res.end();
  }
  if (url.pathname === "/health") {
    let open = 0; for (const ws of tabs) if (ws.readyState === ws.OPEN) open++;
    cors(res, 200, { "content-type": "application/json" });
    return res.end(JSON.stringify({
      ok: true, relay: "vyomi-local", version: VERSION,
      tab: open > 0, tabs: open,
      ...(packLink ? { pack: packLink.state() } : {}),
      // vm-tcp: this tunnel bridges host TCP ports to in-browser VMs (ssh to Nano EC2/GCE/Azure VMs).
      features: ["http", "vm-tcp", "vm-egress", "db-tcp", ...(gw.enabled ? ["gw-egress"] : []), "mesh-link", "mesh-shell", "creds-sync", "cloudshell-gcloud"],
      credentials: (({ state, key_id, portal, checked_at, error }) => ({ state, key_id, portal, checked_at, error }))(credsSync.state()),
      mesh_sessions: hub.enabled() ? hub.linked().length : 0,
      mesh_streams: hub.streams(),
      vms: [...vmHosts.values()].filter((v) => !v.db).map((v) => ({ vm: v.vm, port: v.port, host_port: v.hostPort })),
      dbs: [...vmHosts.values()].filter((v) => v.db).map((v) => ({ db: v.vm, engine: v.engine, host_port: v.hostPort })),
    }));
  }
  // Credentials: POST /reload re-reads and re-validates the key now; POST /reset {code} re-pairs this tunnel with the signed-in Vyomi account.
  // Vyomi origins and loopback Host only (see creds-sync.mjs): the relay is CORS "*" and must not let an arbitrary page swap the key.
  if ((url.pathname === "/reload" || url.pathname === "/reset") && req.method === "POST") {
    const origin = req.headers.origin;
    if (!originAllowed(origin) || !hostIsLoopback(req.headers.host)) { cors(res, 403, { "content-type": "application/json" }); return res.end(JSON.stringify({ ok: false, error: "forbidden_origin" })); }
    const chunks = []; req.on("data", (c) => chunks.length < 64 && chunks.push(c));
    req.on("end", async () => {
      const send = (st, o) => { cors(res, st, { "content-type": "application/json", ...(origin ? { "access-control-allow-origin": origin, vary: "origin" } : {}) }); res.end(JSON.stringify(o)); };
      try {
        let c;
        if (url.pathname === "/reload") c = await credsSync.check();
        else { let b = {}; try { b = JSON.parse(Buffer.concat(chunks).toString() || "{}"); } catch { /* */ } c = await credsSync.reset(b.code, "tunnel reset", origin); }
        const { state, key_id, portal, checked_at, error } = c; send(200, { ok: true, credentials: { state, key_id, portal, checked_at, error } });
      } catch (e) { send(e.status || 500, { ok: false, error: String(e.message).slice(0, 160) }); }
    });
    return;
  }
  // Google Cloud Shell through the user's own gcloud (cloudshell-gcloud.mjs): status / install / login / connect. Vyomi origins and a loopback Host only,
  // like /reset: the relay is CORS "*", and these routes start processes on this machine. Only fixed actions exist; see the module header.
  if (url.pathname.startsWith("/cloudshell/gcloud/")) {
    const origin = req.headers.origin;
    if (!originAllowed(origin) || !hostIsLoopback(req.headers.host)) { cors(res, 403, { "content-type": "application/json" }); return res.end(JSON.stringify({ ok: false, error: "forbidden_origin" })); }
    const chunks = []; let size = 0; req.on("data", (c) => { size += c.length; if (size < 4096) chunks.push(c); });
    req.on("end", async () => {
      const send = (st, o) => { cors(res, st, { "content-type": "application/json", ...(origin ? { "access-control-allow-origin": origin, vary: "origin" } : {}) }); res.end(JSON.stringify(o)); };
      let b = {}; try { b = JSON.parse(Buffer.concat(chunks).toString() || "{}"); } catch { /* */ }
      const act = url.pathname.slice("/cloudshell/gcloud/".length);
      try {
        if (req.method === "GET" && act === "status") return send(200, { ok: true, ...(await csGcloud.status()) });
        if (req.method === "GET" && act === "job") { const j = csGcloud.getJob(url.searchParams.get("id")); return j ? send(200, { ok: true, job: csGcloud.jobView(j) }) : send(404, { ok: false, error: "no_such_job" }); }
        if (req.method === "POST" && act === "install") return send(200, await csGcloud.install());
        if (req.method === "POST" && act === "login") return send(200, await csGcloud.login(b.account));
        if (req.method === "POST" && act === "connect") {
          const r = await csGcloud.connect({ portal: b.portal, code: b.code });
          // Refresh ~/.vyomi/ssh_config (our own file) so `ssh <container>.cs.vyomi` works. Run from this install's own entry point unless it is the standard one.
          if (r.ok) import("./mesh-cli.mjs").then((m) => m.configureSsh({ yes: false, csCmd: /[\\/]\.vyomi[\\/]app[\\/]/.test(process.argv[1]) ? "vyomi-tunnel" : `${JSON.stringify(process.execPath)} ${JSON.stringify(process.argv[1])}` })).catch(() => {});
          return send(r.ok ? 200 : 400, r);
        }
        return send(404, { ok: false, error: "unknown_route" });
      } catch (e) { send(500, { ok: false, error: String(e.message).slice(0, 160) }); }
    });
    return;
  }
  // Nano VM egress: allow-listed package-manager / toolchain fetches for the in-browser VMs (wasm/relay/egress.mjs).
  if (url.pathname === "/egress") {
    const body = [];
    req.on("data", (c) => body.push(c));
    req.on("end", async () => {
      try {
        const headers = new Headers(); for (const [k, v] of Object.entries(req.headers)) if (typeof v === "string") headers.set(k, v);
        const r = await egress(new Request("http://relay" + req.url, { method: req.method, headers,
          body: ["GET", "HEAD"].includes(req.method) ? undefined : Buffer.concat(body) }));
        res.writeHead(r.status, Object.fromEntries(r.headers));
        if (!r.body) return res.end();
        Readable.fromWeb(r.body).on("error", () => res.destroy()).pipe(res);
      } catch (e) { cors(res, 500, { "content-type": "text/plain" }); res.end("egress error: " + (e && e.message)); }
    });
    return;
  }
  // Collect the external request body, forward to the tab, await the response.
  const chunks = [];
  req.on("data", (c) => chunks.push(c));
  req.on("end", () => {
    if (gw.http(req, res, Buffer.concat(chunks))) return;        // gateway backend egress (mapped origins only)
    if (hub.http(req, res, Buffer.concat(chunks))) return;     // Mesh plane (carries X-Vyomi-Session-Token) -> the simulator in the Codespace
    forwardToTab(req, res, url, chunks);
  });
});

// Two WebSocket endpoints share the HTTP server, routed by path on upgrade:
//   /register  the Nano tab's HTTP-relay socket (above)
//   /vm        one socket per in-browser VM: the tunnel opens a host TCP port
//              for it and bridges each accepted connection to the guest port
const wss = new WebSocketServer({ noServer: true });
const vmWss = new WebSocketServer({ noServer: true });
server.on("upgrade", (req, socket, head) => {
  const p = new URL(req.url, "http://x").pathname;
  if (p === "/shell") { hub.shellUpgrade(req, socket, head); return; }
  if (p === "/connect") { hub.connectUpgrade(req, socket, head); return; }
  const target = p === "/register" ? wss : (p === "/vm" || p === "/db") ? vmWss : null;
  if (!target) { socket.destroy(); return; }
  // Only the Nano tab (a browser: it always sends Origin) and command-line clients (no Origin) may register. A web page open in the same
  // browser sends its own origin; without this check any page could register as the tab and read every SDK request the user makes.
  if (!tabOriginOk(req.headers.origin)) { socket.write("HTTP/1.1 403 OriginNotAllowed\r\nConnection: close\r\nContent-Length: 0\r\n\r\n"); socket.destroy(); return; }
  target.handleUpgrade(req, socket, head, (ws) => target.emit("connection", ws, req));
});
wss.on("connection", (ws) => {
  ws.isAlive = true;
  tabs.add(ws);
  console.log(`[relay] tab registered (${tabs.size} active)`);
  ws.on("message", (data) => {
    let msg; try { msg = JSON.parse(data.toString()); } catch { return; }
    if (msg.type === "pong") { ws.isAlive = true; return; }
    const done = pending.get(msg.id);
    if (done) { pending.delete(msg.id); done(msg); }
  });
  ws.on("close", () => { tabs.delete(ws); console.log(`[relay] tab gone (${tabs.size} active)`); });
  ws.on("error", () => { try { ws.terminate(); } catch (_) {} tabs.delete(ws); });
});

const PING_MS = 10000;
// ── In-browser VM TCP bridge (ssh to Nano EC2 / Compute Engine / Azure VMs) ──
// A VM worker connects to /vm?vm=<id>&port=22&prefer=<host port>. We listen on
// HOST:<host port> (the preferred one if free, else the next free in VM_PORT_MIN..MAX)
// and tell it {type:"vm-listening", host_port}. Each accepted TCP connection becomes a
// stream: {type:"tcp-open", sid, port} → the VM dials its guest port and answers
// {type:"tcp-opened", sid}; bytes flow as binary frames [u32 sid][payload] both ways;
// either side ends it with {type:"tcp-close", sid}.
const VM_PORT_MIN = Number(process.env.VM_PORT_MIN || 22000);
const VM_PORT_MAX = Number(process.env.VM_PORT_MAX || 22999);
const vmHosts = new Map();     // vm id -> {vm, port, hostPort, ws, server, streams}
let sidSeq = 1;
// Databases (Nano RDS / Cloud SQL / Azure SQL ... instances) bridge the same way on /db: the standard engine port
// (5432 / 3306 / 1433) is tried first so `psql -h 127.0.0.1` and unmodified apps work with defaults, then DB_PORT_MIN..MAX.
const DB_PORT_MIN = Number(process.env.DB_PORT_MIN || 25000);
const DB_PORT_MAX = Number(process.env.DB_PORT_MAX || 25999);
function listenFree(start, min = VM_PORT_MIN, max = VM_PORT_MAX) {
  return new Promise((resolve, reject) => {
    const span = max - min + 1;
    const first = start > 0 ? start : min;
    let tries = 0;
    const attempt = (p) => {
      const srv = net.createServer();
      srv.once("error", () => {
        if (++tries > span) return reject(new Error("no free port"));
        const nxt = p >= min && p < max ? p + 1 : min;
        attempt(nxt);
      });
      srv.listen(p, HOST, () => resolve(srv));
    };
    attempt(first);
  });
}
vmWss.on("connection", async (ws, req) => {
  const u0 = new URL(req.url, "http://x"), q = u0.searchParams;
  const isDb = u0.pathname === "/db", engine = isDb ? String(q.get("engine") || "postgres").slice(0, 20) : "";
  const vm = (isDb ? "db:" : "") + (q.get(isDb ? "db" : "vm") || ""), guestPort = Number(q.get("port") || 22);
  if (!/^(db:)?[A-Za-z0-9._-]{1,80}$/.test(vm)) { ws.close(1008, "bad id"); return; }
  const old = vmHosts.get(vm);
  // A VM that reconnects (worker restart, tab reload) keeps its host port.
  const prefer = old ? old.hostPort : Number(q.get("prefer") || 0);
  if (old) { try { old.server.close(); } catch (_) {} try { old.ws.terminate(); } catch (_) {} vmHosts.delete(vm); }
  let srv;
  try { srv = isDb ? await listenFree(prefer, DB_PORT_MIN, DB_PORT_MAX) : await listenFree(prefer); } catch (e) { ws.close(1013, String(e.message)); return; }
  const hostPort = srv.address().port;
  const entry = { vm, port: guestPort, hostPort, ws, server: srv, streams: new Map(), db: isDb, engine };
  vmHosts.set(vm, entry);
  ws.isAlive = true;
  console.log(`[relay] ${isDb ? "db" : "vm"} ${vm} :${guestPort} ⇄ ${HOST}:${hostPort}`);
  ws.send(JSON.stringify({ type: "vm-listening", vm, port: guestPort, host_port: hostPort }));
  srv.on("connection", (sock) => {
    const sid = sidSeq++;
    const st = { sock, open: false, queue: [] };
    entry.streams.set(sid, st);
    sock.setNoDelay(true);
    sock.on("data", (d) => {
      const frame = Buffer.allocUnsafe(4 + d.length); frame.writeUInt32BE(sid, 0); d.copy(frame, 4);
      if (st.open) ws.send(frame); else st.queue.push(frame);
    });
    const end = () => {
      if (!entry.streams.delete(sid)) return;
      try { ws.send(JSON.stringify({ type: "tcp-close", sid })); } catch (_) {}
    };
    sock.on("close", end); sock.on("error", end);
    ws.send(JSON.stringify({ type: "tcp-open", sid, port: guestPort }));
    // A VM that never answers (not running / port closed) must not hang the client.
    st.timer = setTimeout(() => { if (!st.open) { entry.streams.delete(sid); sock.destroy(); } }, 20000);
  });
  ws.on("message", (data, isBinary) => {
    if (isBinary) {
      const sid = data.readUInt32BE(0); const st = entry.streams.get(sid);
      if (st) st.sock.write(data.subarray(4));
      return;
    }
    let m; try { m = JSON.parse(data.toString()); } catch { return; }
    if (m.type === "pong") { ws.isAlive = true; return; }
    const st = entry.streams.get(m.sid);
    if (!st) return;
    if (m.type === "tcp-opened") {
      st.open = true; clearTimeout(st.timer);
      for (const f of st.queue) ws.send(f); st.queue = [];
    } else if (m.type === "tcp-close") {
      entry.streams.delete(m.sid); clearTimeout(st.timer); st.sock.end();
    }
  });
  const gone = () => {
    for (const st of entry.streams.values()) { try { st.sock.destroy(); } catch (_) {} }
    entry.streams.clear();
    if (vmHosts.get(vm) === entry) {
      vmHosts.delete(vm);
      // keep the port briefly reserved? no: close it so a stopped VM refuses ssh
      try { srv.close(); } catch (_) {}
      console.log(`[relay] vm ${vm} gone (port ${hostPort} closed)`);
    }
  };
  ws.on("close", gone); ws.on("error", () => { try { ws.terminate(); } catch (_) {} gone(); });
});
const vmLiveness = setInterval(() => {
  for (const e of vmHosts.values()) {
    const ws = e.ws;
    if (ws.isAlive === false) { try { ws.terminate(); } catch (_) {} continue; }
    ws.isAlive = false;
    try { ws.send(JSON.stringify({ type: "ping" })); } catch (_) {}
  }
}, PING_MS);

// Liveness: ping every tab on an interval and drop any that didn't pong since the
// last tick (dead/zombie sockets). The tab side already answers {type:"ping"} with
// a pong, so this is protocol-compatible with existing endpoints. This is what
// clears the orphaned sockets that used to linger and misroute requests.
const liveness = setInterval(() => {
  for (const ws of tabs) {
    if (ws.readyState !== ws.OPEN) { tabs.delete(ws); continue; }
    if (ws.isAlive === false) { try { ws.terminate(); } catch (_) {} tabs.delete(ws); continue; }
    ws.isAlive = false;
    try { ws.send(JSON.stringify({ type: "ping" })); } catch (_) {}
  }
}, PING_MS);
wss.on("close", () => { clearInterval(liveness); clearInterval(vmLiveness); });

server.on("error", (e) => { console.error(`vyomi-tunnel: ${friendlyError(e)}`); if (process.env.VYOMI_DEBUG) console.error(e && e.stack); process.exit(1); });
credsSync.start();
// Sandbox mode: a SECOND listener for code that must not control the tunnel (a locked-down workload, a CI job). It serves the simulator API
// and nothing else: every request goes to the registered Nano tab, with none of the control routes (/egress, /reload, /reset, the gateway and
// Mesh routes, /health) and no WebSocket upgrades, so that code cannot reach the internet through the tunnel, re-pair it, or register as the tab.
// The tab and every control client keep using RELAY_PORT; give the workload only VYOMI_WORKLOAD_PORT (bind it to the sandbox-facing address).
const WORKLOAD_PORT = process.env.VYOMI_WORKLOAD_PORT ? Number(process.env.VYOMI_WORKLOAD_PORT) : 0;
const WORKLOAD_HOST = process.env.VYOMI_WORKLOAD_HOST || "127.0.0.1";
const WORKLOAD_MAX_BODY = process.env.VYOMI_PACK_RELAY ? 6_000_000 : 64 * 1024 * 1024;   // pack mode: one relay frame carries the body (see sandbox-dial MAX_BODY)
let workload = null;
if (WORKLOAD_PORT) {
  if (!Number.isInteger(WORKLOAD_PORT) || WORKLOAD_PORT < 1 || WORKLOAD_PORT > 65535 || WORKLOAD_PORT === PORT) {
    console.error("vyomi-tunnel: VYOMI_WORKLOAD_PORT must be a port from 1 to 65535 other than RELAY_PORT."); process.exit(2);
  }
  if (!hostIsLoopback(HOST)) {
    console.error(`vyomi-tunnel: sandbox mode needs RELAY_HOST on loopback (it is ${HOST}): the control port must not be reachable from the workload.`); process.exit(2);
  }
  workload = http.createServer((req, res) => {
    const chunks = []; let n = 0, over = false;
    req.on("data", (c) => { n += c.length; if (n > WORKLOAD_MAX_BODY) { over = true; chunks.length = 0; } else if (!over) chunks.push(c); });
    req.on("end", () => {
      if (over) { cors(res, 413, { "content-type": "text/plain" }); return res.end("request body too large"); }
      forwardToTab(req, res, new URL(req.url, "http://x"), chunks);
    });
  });
  workload.on("error", (e) => { console.error(`vyomi-tunnel: workload port: ${friendlyError(e)}`); process.exit(1); });
}

// Pack mode (security pack): dial OUT to the portal rendezvous relay and serve the workload port from there. Needs the workload port. If the relay
// ends the session (close 4001/4003/4004/4005/4006) the process exits so the workload port goes dead.
if (process.env.VYOMI_PACK_RELAY) {
  const die = (m) => { console.error("vyomi-tunnel: " + m); process.exit(2); };
  if (!workload) die("pack mode (VYOMI_PACK_RELAY) needs VYOMI_WORKLOAD_PORT.");
  let secret;
  try {
    checkRelayUrl(process.env.VYOMI_PACK_RELAY);
    if (!process.env.VYOMI_PACK_SECRET_FILE) throw new Error("VYOMI_PACK_SECRET_FILE is required (the secret is never taken from the environment)");
    secret = readSecretFile(process.env.VYOMI_PACK_SECRET_FILE);
  } catch (e) { die(e.message); }
  packLink = createPackLink({
    relay: process.env.VYOMI_PACK_RELAY, session: process.env.VYOMI_PACK_SESSION, secret,
    log: (m) => console.log(`[pack] ${m}`),
    onFatal: (code) => { try { workload.close(); } catch (_) {} process.exit(code === 4001 ? 3 : 4); },
  });
}

server.listen(PORT, HOST, () => {
  if (packLink) packLink.start();
  if (workload) workload.listen(WORKLOAD_PORT, WORKLOAD_HOST, () => console.log(`  sandbox  http://${WORKLOAD_HOST}:${WORKLOAD_PORT}   (simulator API only, for the locked-down workload)`));
  const shown = HOST === "0.0.0.0" ? "<this-machine-ip>" : HOST;
  console.log(`Vyomi-Nano local tunnel v${VERSION}`);
  console.log(`  health   http://${shown}:${PORT}/health`);
  console.log(`  tab regs ws://${shown}:${PORT}/register   (the Nano tab auto-detects this)`);
  console.log(`  apps  →  point --endpoint-url / SDK endpoint at http://${shown}:${PORT}`);
  console.log(`  VMs   →  ssh to in-browser instances on ${shown}:${VM_PORT_MIN}-${VM_PORT_MAX} (shown in each Connect tab)`);
});
