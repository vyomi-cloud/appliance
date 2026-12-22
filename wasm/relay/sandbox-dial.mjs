/* Pack mode link of vyomi-tunnel: the RUNNER side of the rendezvous relay (docs/architecture/v4.0/branches/security-pack-compute.md, section 1 and 2).
 *
 * A GitHub Actions runner cannot be dialled and a Nano tab cannot be dialled, so the tunnel on the runner dials OUT to the portal relay
 * (WSS /pack/relay/runner?session=ID, `Authorization: Bearer <runner_secret>`) and the tab dials the same relay. Requests from the locked-down
 * workload go over this one socket as the Nano tab frames, and answers come back matched by `id`.
 *
 * Fail closed: when the relay link is down, or the relay says the tab is down, every request is answered 503 at once. Nothing is queued and
 * nothing falls back to a local tab. The runner secret is read from a root-only file once, at start, and is never logged.
 */
import fs from "node:fs";
import { createRequire } from "node:module";

/** Close codes after which the dialler must not reconnect (bad auth, expired, revoked, kill switch, quota). The process exits instead. */
export const FATAL_CODES = new Set([4001, 4003, 4004, 4005, 4006]);
/** 4002 = another runner took this session over (same secret in two places). Redialling would start a take-over fight, so it ends too. */
const SUPERSEDED = 4002;
export const MAX_BODY = 6_000_000;       // decoded request body; base64 of this plus the JSON frame stays under the relay's 8 MiB frame limit
export const MAX_INFLIGHT = 64;          // the relay allows 64 in-flight ids per session; refuse locally instead of making the relay drop the link
export const IDLE_LIMIT_MS = 90000;      // the relay pings every 25 s: nothing for this long means a half-open socket, so redial
const EXPIRY_GRACE_MS = 5000;
export const BACKOFF_MS = [1000, 2000, 4000, 8000, 16000, 30000];
export const REQUEST_TIMEOUT_MS = 25000;   // the relay answers 504 tab_timeout itself at 20 s; this is only a backstop

export function readSecretFile(file) {
  const s = fs.readFileSync(file, "utf8").trim();
  if (!s) throw new Error("the runner secret file is empty");
  return s;
}

function hostOf(url) { try { return new URL(url).hostname; } catch { return ""; } }
const isLoopback = (h) => h === "127.0.0.1" || h === "localhost" || h === "::1" || h === "[::1]";

/** wss:// only, except a loopback relay (tests). The bearer secret must never cross the network in clear text. */
export function checkRelayUrl(url) {
  let u; try { u = new URL(url); } catch { throw new Error("VYOMI_PACK_RELAY is not a URL"); }
  if (u.protocol === "wss:") return;
  if (u.protocol === "ws:" && isLoopback(hostOf(url))) return;
  throw new Error("VYOMI_PACK_RELAY must be a wss:// URL (ws:// is accepted for loopback only)");
}

/**
 * createPackLink({relay, session, secret, onFatal, log, WebSocket, backoff, timeoutMs})
 *  link.request({method, path, query, headers, body(Buffer)}) -> Promise<{status, headers, body(Buffer), hub}>   never rejects
 *  link.state() -> {link: "down"|"up", peer: "up"|"down"|"unknown", expires_at, reconnects}
 *  link.start() / link.stop()
 */
export function createPackLink(opts) {
  const { relay, session, secret, onFatal = () => {}, log = () => {}, backoff = BACKOFF_MS, timeoutMs = REQUEST_TIMEOUT_MS } = opts;
  checkRelayUrl(relay);
  if (!session) throw new Error("VYOMI_PACK_SESSION is required");
  if (!secret) throw new Error("the runner secret is required");
  const WebSocket = opts.WebSocket || createRequire(import.meta.url)(process.env.WS_PKG || "ws").WebSocket;
  const url = relay + (relay.includes("?") ? "&" : "?") + "session=" + encodeURIComponent(session);

  let expiryTimer = null, watchdog = null, lastRx = Date.now();
  let ws = null, up = false, peer = "down", stopped = false, attempt = 0, timer = null, expires = null, reconnects = 0, nextId = 1;
  const pending = new Map();   // id -> {resolve, timer}

  const failResponse = (status, code) => ({ status, headers: { "content-type": "application/json", "x-vyomi-pack": "1" }, body: Buffer.from(JSON.stringify({ error: code })), hub: true });
  function failAll(status, code) {
    for (const [id, p] of pending) { clearTimeout(p.timer); pending.delete(id); p.resolve(failResponse(status, code)); }
  }

  function fatal(code, why) {
    if (stopped) return;
    stopped = true; up = false; peer = "down";
    if (expiryTimer) { clearTimeout(expiryTimer); expiryTimer = null; }
    if (watchdog) { clearInterval(watchdog); watchdog = null; }
    if (timer) { clearTimeout(timer); timer = null; }
    failAll(503, "pack_ended");
    log(`pack link ended (${code} ${why || ""}); closing the workload port`);
    onFatal(code, why);
  }

  function connect() {
    if (stopped) return;
    let sock;
    try { sock = new WebSocket(url, { headers: { authorization: "Bearer " + secret }, maxPayload: 9 * 1024 * 1024 }); }
    catch (e) { return schedule(); }
    ws = sock;
    let told = null, httpStatus = 0;
    lastRx = Date.now();   // a close code announced by a {"type":"close"} control message, in case the socket close carries none
    sock.on("open", () => { /* up only after the relay's hello: it has authenticated us */ });
    sock.on("message", (data, isBinary) => {
      if (ws !== sock) return;   // a late frame from a socket that was already replaced
      lastRx = Date.now();
      if (isBinary) return;
      let m; try { m = JSON.parse(data.toString()); } catch { return; }
      if (!m || typeof m !== "object") return;
      switch (m.type) {
        case "hello": up = true; peer = "unknown"; attempt = 0; expires = m.expires_at || null; armExpiry(); log("pack link up"); return;
        case "peer":
          if (m.role === "tab") { peer = m.state === "up" ? "up" : "down"; log(`peer tab ${peer}`); if (peer === "down") failAll(503, "no_tab"); }
          return;
        case "ping": try { sock.send(JSON.stringify({ type: "pong" })); } catch { /* */ } return;
        case "close": told = Number(m.code) || null; return;
        default: break;
      }
      if (m.type === undefined && m.id !== undefined) {   // a data frame: the tab's answer, or a relay-generated error
        const p = pending.get(m.id);
        if (!p) return;
        pending.delete(m.id); clearTimeout(p.timer);
        const headers = {}; let hub = false;
        for (const [k, v] of Object.entries(m.headers || {})) { if (k.toLowerCase() === "x-vyomi-hub") hub = true; headers[k.toLowerCase()] = v; }
        p.resolve({ status: Number(m.status) || 200, headers, body: Buffer.from(m.body || "", "base64"), hub });
      }
    });
    sock.on("error", (e) => { const h = /Unexpected server response: (\d+)/.exec((e && e.message) || ""); if (h) httpStatus = Number(h[1]); });
    sock.on("close", (code) => {
      if (ws === sock) ws = null;
      const was = up; up = false; peer = "down";
      failAll(503, "link_down");
      const c = FATAL_CODES.has(code) ? code : (FATAL_CODES.has(told) ? told : code);
      if (FATAL_CODES.has(c)) return fatal(c, "relay closed the link");
      if (code === SUPERSEDED || told === SUPERSEDED) return fatal(SUPERSEDED, "another runner took this session over");
      // A refused upgrade (the relay rejecting before it accepts the socket) is a bad secret or a dead session, not a network blip.
      if (httpStatus === 401 || httpStatus === 403) return fatal(4001, "the relay refused the upgrade (" + httpStatus + ")");
      if (!stopped) { if (was) log(`pack link dropped (${code}); redialling`); schedule(); }
    });
  }

  function armExpiry() {
    if (expiryTimer) { clearTimeout(expiryTimer); expiryTimer = null; }
    const t = expires ? Date.parse(expires) : NaN;
    if (!Number.isFinite(t)) return;
    expiryTimer = setTimeout(() => { expiryTimer = null; try { ws && ws.terminate && ws.terminate(); } catch { /* */ } fatal(4003, "session expired"); }, Math.max(0, t - Date.now()) + EXPIRY_GRACE_MS);
    if (expiryTimer.unref) expiryTimer.unref();
  }

  function schedule() {
    if (stopped || timer) return;
    const d = backoff[Math.min(attempt, backoff.length - 1)]; attempt++; reconnects++;
    timer = setTimeout(() => { timer = null; connect(); }, d);
    if (timer.unref) timer.unref();
  }

  return {
    start() {
      stopped = false; connect();
      if (!watchdog) { watchdog = setInterval(() => { if (up && ws && Date.now() - lastRx > IDLE_LIMIT_MS) { try { ws.terminate(); } catch { /* */ } } }, 15000); if (watchdog.unref) watchdog.unref(); }
    },
    stop() { stopped = true; if (expiryTimer) { clearTimeout(expiryTimer); expiryTimer = null; } if (watchdog) { clearInterval(watchdog); watchdog = null; } if (timer) { clearTimeout(timer); timer = null; } failAll(503, "stopped"); try { ws && ws.close(1000); } catch { /* */ } },
    state: () => ({ link: up ? "up" : "down", peer, expires_at: expires, reconnects }),
    request({ method, path, query = "", headers = {}, body }) {
      if (!up || !ws || ws.readyState !== WebSocket.OPEN) return Promise.resolve(failResponse(503, "link_down"));
      if (peer === "down") return Promise.resolve(failResponse(503, "no_tab"));
      if (body && body.length > MAX_BODY) return Promise.resolve(failResponse(413, "too_large"));
      if (pending.size >= MAX_INFLIGHT) return Promise.resolve(failResponse(429, "too_many_in_flight"));   // "unknown" (no peer message yet): the relay answers no_tab itself
      const id = nextId++;
      return new Promise((resolve) => {
        const t = setTimeout(() => { pending.delete(id); resolve(failResponse(504, "tab_timeout")); }, timeoutMs);
        pending.set(id, { resolve, timer: t });
        try { ws.send(JSON.stringify({ id, method, path, query, headers, body: (body || Buffer.alloc(0)).toString("base64") })); }
        catch { pending.delete(id); clearTimeout(t); resolve(failResponse(503, "link_down")); }
      });
    },
  };
}
