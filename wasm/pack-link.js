/* Vyomi Nano <-> security-pack rendezvous link (spec: docs/architecture/v4.0/branches/security-pack-compute.md, section 3).
 *
 * Plain script, no deps. It defines two things, both on globalThis:
 *
 *  - VyomiPackConnector : the WebSocket client that dials the portal rendezvous (`wss://<host>/pack/relay/tab?session=ID`),
 *                         sends {type:"auth",secret} first, then hands every request frame the runner sends to a
 *                         handler and writes the reply back. Used by relay-shared-worker.js (pack mode) and by
 *                         wasm/relay/test-pack-link.mjs. Pure: WebSocket, timers and clock are injectable.
 *  - VyomiPack (window) : page API. start({runner_kind, offering_id}) POSTs /api/pack/sessions, forwards
 *                         {relay_ws, session_id, secret, expires_at} to the shared worker, status() / stop() / onchange(cb);
 *                         state idle -> creating -> waiting_runner -> live -> ending -> ended | error, published on
 *                         BroadcastChannel("vyomi-pack") as {state, session_id, peer_runner, code, expires_at}.
 *                         The tab secret lives in memory only (never localStorage).
 *
 * Wording rule: the only claim is "guardrails are enforced on all traffic from this workload".
 */
(function (root) {
  "use strict";
  if (root.VyomiPackConnector && root.VyomiPack) return;

  // Close codes after which the connector must NOT reconnect (spec section 1).
  var FATAL = { 4001: "bad auth", 4003: "expired", 4004: "revoked", 4005: "kill switch", 4006: "quota" };
  var SUPERSEDED = 4002;
  var MAX_FRAME = 9 * 1024 * 1024, MAX_INFLIGHT = 64;   // relay caps: 8 MiB frame, 64 in flight
  var BACKOFF_MS = [1000, 2000, 4000, 8000, 16000, 30000];

  /* opts: { WebSocket, handle(req, reply), onState(info), log(line, cls), setTimeout, clearTimeout, now }
   *   handle(req, reply) receives a parsed request frame {id,method,path,query,headers,body}; it calls reply(responseObject)
   *   (the connector adds `id`). Returns a promise; a throw is answered with a 500 frame. */
  function createPackConnector(opts) {
    var WS = opts.WebSocket, st = opts.setTimeout || setTimeout, ct = opts.clearTimeout || clearTimeout;
    var now = opts.now || Date.now, log = opts.log || function () {};
    var cfg = null, sock = null, timer = null, attempt = 0, closedByUs = false;
    var info = { state: "idle", peer_runner: false, session_id: null, expires_at: null, close_code: null, reason: null, served: 0 };

    function emit(patch) { for (var k in patch) info[k] = patch[k]; try { opts.onState && opts.onState(Object.assign({}, info)); } catch (_) {} }
    function expired() { return cfg && cfg.expires_at && now() >= Date.parse(cfg.expires_at); }
    function final(state, code, reason) { clear(); if (cfg) cfg.secret = null; emit({ state: state, close_code: code == null ? null : code, reason: reason || null, peer_runner: false }); }
    function clear() { if (timer) { ct(timer); timer = null; } }

    function dial() {
      if (closedByUs || !cfg) return;
      if (expired()) { final("ended", 4003, "expired"); return; }
      var s;
      try { s = new WS(cfg.relay_ws + (cfg.relay_ws.indexOf("?") < 0 ? "?" : "&") + "session=" + encodeURIComponent(cfg.session_id)); }
      catch (e) { log("pack: cannot open relay socket: " + e, "err"); retry(); return; }
      sock = s;
      var authed = false, lastClose = null;
      emit({ state: "connecting", peer_runner: false });
      s.onopen = function () { if (s !== sock) { try { s.close(1000, "stale"); } catch (_) {} return; } s.send(JSON.stringify({ type: "auth", secret: cfg.secret })); };
      s.onerror = function () { if (s === sock) log("pack: relay socket error", "err"); };
      s.onmessage = function (ev) {
        if (s !== sock) return;
        if (typeof ev.data !== "string" || ev.data.length > MAX_FRAME) return;   // binary / oversized frames are not part of the protocol
        var m; try { m = JSON.parse(ev.data); } catch (_) { return; }
        if (!m || typeof m !== "object") return;
        switch (m.type) {
          case "hello": authed = true; attempt = 0; if (m.expires_at) cfg.expires_at = m.expires_at; emit({ state: "waiting_runner", expires_at: cfg.expires_at, close_code: null, reason: null }); return;
          case "peer": if (m.role === "runner") emit({ peer_runner: m.state === "up", state: m.state === "up" ? "live" : (info.state === "live" ? "waiting_runner" : info.state) }); return;
          case "ping": try { s.send(JSON.stringify({ type: "pong" })); } catch (_) {} return;
          case "pong": return;
          case "close": lastClose = { code: m.code, reason: m.reason }; return;
          case undefined: break;                                       // a request frame has no `type`
          default: return;                                             // unknown control types are dropped
        }
        if ((typeof m.id !== "number" && typeof m.id !== "string") || typeof m.method !== "string") return;
        if (!authed) return;                                           // never serve before the relay said hello
        if (expired()) { try { s.close(1000, "expired"); } catch (_) {} sock = null; final("ended", 4003, "expired"); return; }   // the TTL also binds the tab
        serve(s, m);
      };
      s.onclose = function (ev) {
        if (s !== sock) return;
        sock = null;
        // The socket's own close code wins when it is a protocol code: a `close` control frame is relayed text and must not override it.
        var code = (ev && ev.code >= 4000) ? ev.code : ((lastClose && lastClose.code) || (ev && ev.code)), reason = (lastClose && lastClose.reason) || (ev && ev.reason) || "";
        if (closedByUs) return;
        if (code === SUPERSEDED) { log("pack: taken over by another tab", "dim"); final("superseded", code, "taken over by another tab"); return; }
        if (FATAL[code]) { log("pack: relay closed (" + code + " " + FATAL[code] + ")", "err"); final(code === 4003 ? "ended" : "error", code, reason || FATAL[code]); return; }
        emit({ peer_runner: false, close_code: code == null ? null : code });
        retry();
      };
    }
    function retry() {
      clear();
      if (closedByUs || !cfg) return;
      if (expired()) { final("ended", 4003, "expired"); return; }
      var d = BACKOFF_MS[Math.min(attempt, BACKOFF_MS.length - 1)]; attempt++;
      emit({ state: "reconnecting" });
      timer = st(function () { timer = null; dial(); }, d);
    }
    var inflight = 0;
    function serve(s, req) {
      var done = false;
      if (inflight >= MAX_INFLIGHT) { try { s.send(JSON.stringify({ id: req.id, status: 429, headers: { "x-vyomi-hub": "1" }, body: base64('{"error":"too_many_in_flight"}') })); } catch (_) {} return; }
      inflight++;
      var reply = function (resp) { if (done) return; done = true; inflight--; if (s === sock) { try { s.send(JSON.stringify(Object.assign({ id: req.id }, resp))); info.served++; } catch (_) {} } };
      Promise.resolve().then(function () { return opts.handle(req, reply); }).then(function () { if (!done) reply({ status: 500, headers: { "content-type": "text/plain" }, body: base64("nano endpoint error: no response") }); }, function (e) { throw e; }).catch(function (e) {
        reply({ status: 500, headers: { "content-type": "text/plain" }, body: base64("nano endpoint error: " + e) });
      });
    }
    function base64(t) { return typeof btoa === "function" ? btoa(t) : Buffer.from(t).toString("base64"); }

    return {
      connect: function (c) {
        if (!c || !c.relay_ws || !c.session_id || !c.secret) throw new Error("pack-connect needs relay_ws, session_id and secret");
        this.disconnect(true);
        closedByUs = false; attempt = 0; cfg = { relay_ws: c.relay_ws, session_id: c.session_id, secret: c.secret, expires_at: c.expires_at || null };
        info.served = 0; inflight = 0; emit({ state: "connecting", session_id: c.session_id, expires_at: cfg.expires_at, peer_runner: false, close_code: null, reason: null });
        dial();
      },
      disconnect: function (silent) {
        closedByUs = true; clear();
        var s = sock; sock = null;
        if (s) { try { s.send(JSON.stringify({ type: "end" })); } catch (_) {} try { s.close(1000, "tab-disconnect"); } catch (_) {} }
        cfg = null;
        if (!silent) emit({ state: "ended", peer_runner: false, reason: "stopped" });
      },
      status: function () { return Object.assign({}, info); },
      active: function () { return !!cfg && !closedByUs; },
    };
  }
  root.VyomiPackConnector = { create: createPackConnector, FATAL_CODES: Object.keys(FATAL).map(Number), SUPERSEDED: SUPERSEDED, BACKOFF_MS: BACKOFF_MS.slice() };

  // ---- page API (browser pages only) ----------------------------------------
  if (typeof window === "undefined" || window !== root) { if (typeof module !== "undefined" && module.exports) module.exports = root.VyomiPackConnector; return; }

  var NANO_BASE = (function () {
    try { var s = document.currentScript && document.currentScript.src; if (s) return new URL(".", s).href.replace(/\/$/, ""); } catch (_) {}
    return location.pathname.replace(/\/v4\/[^/]*\/?[^/]*$/, "").replace(/\/[^/]*$/, "");
  })();
  var bc = null; try { bc = new BroadcastChannel("vyomi-pack"); } catch (_) {}
  var listeners = [], worker = null, secretInMemory = null, apiPrefix = "";
  var cur = { state: "idle", session_id: null, peer_runner: false, code: null, expires_at: null, error: null };

  function publish(patch) {
    for (var k in patch) cur[k] = patch[k];
    var snap = status();
    listeners.slice().forEach(function (cb) { try { cb(snap); } catch (_) {} });
    try { bc && bc.postMessage({ state: snap.state, session_id: snap.session_id, peer_runner: snap.peer_runner, code: snap.code, expires_at: snap.expires_at }); } catch (_) {}
  }
  function status() { return Object.assign({}, cur); }
  function ensureWorker() {
    if (worker) return worker;
    worker = new SharedWorker(NANO_BASE + "/relay/relay-shared-worker.js?v=4", { type: "module", name: "nano-relay-v4" });
    worker.port.start();
    worker.port.onmessage = function (ev) {
      var m = ev.data || {};
      if (m.type !== "pack-status") return;
      if (!cur.session_id || (m.session_id && m.session_id !== cur.session_id)) return;   // another page's / an old session's status
      if (cur.state === "ended" || cur.state === "idle") return;
      var p = { peer_runner: !!m.peer_runner, expires_at: m.expires_at || cur.expires_at };
      if (m.state === "connecting" || m.state === "reconnecting") { if (cur.state === "live") { p.state = "waiting_runner"; p.peer_runner = false; } }
      else if (m.state === "live" || m.state === "waiting_runner") { if (cur.state !== "ending") p.state = m.state; }
      else if (m.state === "superseded" || m.state === "error") { p.state = "error"; p.error = m.reason || m.state; secretInMemory = null; }
      else if (m.state === "ended") { p.state = "ended"; secretInMemory = null; }
      publish(p);
    };
    return worker;
  }
  function api(path, init) {
    init = init || {}; init.credentials = "include";
    init.headers = Object.assign({ "content-type": "application/json", "X-Requested-With": "vyomi-pack" }, init.headers || {});
    return fetch(apiPrefix + path, init);
  }
  function start(opts) {
    opts = opts || {};
    if (cur.state === "creating" || cur.state === "waiting_runner" || cur.state === "live" || cur.state === "ending") return Promise.reject(new Error("a pack session is already running"));
    publish({ state: "creating", error: null, code: null, peer_runner: false, session_id: null });
    return api("/api/pack/sessions", { method: "POST", body: JSON.stringify({ runner_kind: opts.runner_kind || "actions", offering_id: opts.offering_id == null ? null : opts.offering_id, ttl_minutes: opts.ttl_minutes || 120 }) })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (j) { if (!r.ok) throw new Error(j.error || ("HTTP " + r.status)); return j; }); })
      .then(function (j) {
        secretInMemory = j.tab_secret;
        var code = j.pairing_command || null;   // the Cloud Shell paste command (null for actions: the portal passes the code to GitHub only)
        publish({ state: "waiting_runner", session_id: j.session_id, expires_at: j.expires_at, code: code });
        ensureWorker().port.postMessage({ type: "pack-connect", relay_ws: j.relay_ws, session_id: j.session_id, secret: secretInMemory, expires_at: j.expires_at });
        return status();
      })
      .catch(function (e) { secretInMemory = null; publish({ state: "error", error: String(e && e.message || e) }); throw e; });
  }
  function stop() {
    if (cur.state === "idle" || cur.state === "ended" || cur.state === "error") return Promise.resolve(status());
    var id = cur.session_id;
    publish({ state: "ending" });
    try { ensureWorker().port.postMessage({ type: "pack-disconnect" }); } catch (_) {}
    secretInMemory = null;
    var done = function () { publish({ state: "ended", peer_runner: false, code: null }); return status(); };
    if (!id) return Promise.resolve(done());
    // The tab already told the relay {type:end}; if the portal could not confirm the stop, say so instead of faking a clean end.
    var fail = function (why) { publish({ state: "ended", peer_runner: false, code: null, error: "stop not confirmed by the portal (" + why + "); the relay link is closed" }); return status(); };
    return api("/api/pack/sessions/" + encodeURIComponent(id) + "/stop", { method: "POST" }).then(function (r) { return r.ok || r.status === 404 || r.status === 409 ? done() : fail("HTTP " + r.status); }, function (e) { return fail(String(e && e.message || e)); });
  }
  function onchange(cb) { if (typeof cb === "function") listeners.push(cb); return function () { listeners = listeners.filter(function (x) { return x !== cb; }); }; }

  root.VyomiPack = { start: start, stop: stop, status: status, onchange: onchange, _setApiPrefix: function (p) { apiPrefix = p || ""; } };
})(typeof globalThis !== "undefined" ? globalThis : this);
