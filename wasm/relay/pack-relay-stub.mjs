/* In-process Node stand-in for the portal's pack rendezvous relay (docs/architecture/v4.0/branches/security-pack-compute.md, section 1).
 * Speaks the same wire protocol so the runner dialler (sandbox-dial.mjs) and the tab connector can be tested without the portal.
 * It is NOT the portal: no database, no quotas, no sweeper. Only what the tests need, with the real auth shape and close codes.
 *
 *   import { startPackRelayStub } from "./pack-relay-stub.mjs";
 *   const r = await startPackRelayStub();                    // listens on 127.0.0.1:<free port>
 *   const s = r.createSession();                              // -> {session_id, tab_secret, runner_secret, code}
 *   r.url                                                     // http://127.0.0.1:PORT   (POST /api/pack/relay/redeem, GET /pack/relay/health)
 *   r.runnerWs(s)                                             // ws://127.0.0.1:PORT/pack/relay/runner
 *   r.stats(s) / r.dropRunner(s, code) / r.dropTab(s, code) / r.pingRunner(s) / r.close()
 *
 * Wire behaviour matches section 1: runner auth = `Authorization: Bearer <runner_secret>` and no Origin; tab auth = first message
 * {"type":"auth","secret"}; hello after auth; peer up/down; newest dial supersedes (4002); a data frame from the runner goes to the tab and the
 * answer comes back by id; no tab -> 503 no_tab with x-vyomi-hub; no reply in `tabTimeoutMs` -> 504 tab_timeout; binary frame -> close 1003.
 */
import http from "node:http";
import crypto from "node:crypto";
import { createRequire } from "node:module";

const { WebSocketServer } = createRequire(import.meta.url)(process.env.WS_PKG || "ws");
const sha = (s) => crypto.createHash("sha256").update(s).digest("hex");
const b64u = (n) => crypto.randomBytes(n).toString("base64url");
const eq = (a, b) => { const x = Buffer.from(a), y = Buffer.from(b); return x.length === y.length && crypto.timingSafeEqual(x, y); };
const hubError = (id, status, error) => JSON.stringify({ id, status, headers: { "x-vyomi-hub": "1", "content-type": "application/json" }, body: Buffer.from(JSON.stringify({ error })).toString("base64") });

export async function startPackRelayStub({ tabTimeoutMs = 20000, authWindowMs = 5000, maxFrame = 8 * 1024 * 1024 } = {}) {
  const sessions = new Map();   // id -> state
  const codes = new Map();      // code -> session id
  let host = "127.0.0.1", port = 0;

  const send = (ws, o) => { try { if (ws && ws.readyState === 1) ws.send(JSON.stringify(o)); } catch { /* */ } };
  const closeWith = (ws, code, reason) => { if (!ws) return; send(ws, { type: "close", code, reason }); try { ws.close(code, reason); } catch { /* */ } };

  const server = http.createServer((req, res) => {
    const json = (st, o) => { res.writeHead(st, { "content-type": "application/json" }); res.end(JSON.stringify(o)); };
    if (req.method === "GET" && req.url === "/pack/relay/health") return json(200, { ok: true, kill_switch: false, live_sessions: sessions.size });
    if (req.method === "POST" && req.url === "/api/pack/relay/redeem") {
      let b = ""; req.on("data", (c) => { b += c; });
      return req.on("end", () => {
        let code; try { code = JSON.parse(b).code; } catch { /* */ }
        const id = codes.get(code); const s = id && sessions.get(id);
        if (!s || s.redeemed) return json(404, { error: "invalid_code" });
        s.redeemed = true; codes.delete(code);
        json(200, { session_id: s.id, runner_secret: s.runner_secret, relay_url: `ws://${host}:${port}/pack/relay/runner`, expires_at: s.expires_at });
      });
    }
    json(404, { error: "not_found" });
  });
  const runnerWss = new WebSocketServer({ noServer: true, maxPayload: maxFrame });
  const tabWss = new WebSocketServer({ noServer: true, maxPayload: maxFrame });
  server.on("upgrade", (req, socket, head) => {
    const u = new URL(req.url, "http://x");
    const s = sessions.get(u.searchParams.get("session"));
    if (u.pathname === "/pack/relay/runner") {
      if (req.headers.origin) { socket.write("HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n"); return socket.destroy(); }
      return runnerWss.handleUpgrade(req, socket, head, (ws) => onRunner(ws, req, s));
    }
    if (u.pathname === "/pack/relay/tab") return tabWss.handleUpgrade(req, socket, head, (ws) => onTab(ws, s));
    socket.destroy();
  });

  function onRunner(ws, req, s) {
    const m = /^Bearer (.+)$/.exec(req.headers.authorization || "");
    if (!s || !m || !eq(sha(m[1]), s.runner_hash) || s.ended) { return closeWith(ws, 4001, "bad auth"); }
    if (s.runner) closeWith(s.runner, 4002, "superseded");
    s.runner = ws; s.runnerDials++; s.runnerAuth = req.headers.authorization;
    send(ws, { type: "hello", role: "runner", session_id: s.id, expires_at: s.expires_at });
    if (s.tab) send(ws, { type: "peer", role: "tab", state: "up" });
    if (s.tab) send(s.tab, { type: "peer", role: "runner", state: "up" });
    ws.on("message", (data, isBinary) => {
      if (isBinary) return closeWith(ws, 1003, "binary");
      let f; try { f = JSON.parse(data.toString()); } catch { return; }
      if (!f || typeof f !== "object") return;
      if (f.type === "pong") return;
      if (f.type) return;                             // unknown control types are dropped
      s.requests++; s.bytesUp += data.length;
      if (!s.tab) return ws.send(hubError(f.id, 503, "no_tab"));
      s.inflight.set(f.id, setTimeout(() => { s.inflight.delete(f.id); send(ws, JSON.parse(hubError(f.id, 504, "tab_timeout"))); }, tabTimeoutMs));
      s.tab.send(data.toString());
    });
    ws.on("close", () => { if (s.runner === ws) { s.runner = null; send(s.tab, { type: "peer", role: "runner", state: "down" }); } });
  }

  function onTab(ws, s) {
    let authed = false;
    const t = setTimeout(() => { if (!authed) closeWith(ws, 4001, "auth timeout"); }, authWindowMs);
    ws.on("message", (data, isBinary) => {
      if (isBinary) return closeWith(ws, 1003, "binary");
      let f; try { f = JSON.parse(data.toString()); } catch { return; }
      if (!f || typeof f !== "object") return;
      if (!authed) {
        if (!s || f.type !== "auth" || typeof f.secret !== "string" || !eq(sha(f.secret), s.tab_hash)) { clearTimeout(t); return closeWith(ws, 4001, "bad auth"); }
        authed = true; clearTimeout(t);
        if (s.tab) closeWith(s.tab, 4002, "superseded");
        s.tab = ws;
        send(ws, { type: "hello", role: "tab", session_id: s.id, expires_at: s.expires_at });
        if (s.runner) { send(ws, { type: "peer", role: "runner", state: "up" }); send(s.runner, { type: "peer", role: "tab", state: "up" }); }
        return;
      }
      if (f.type === "pong") return;
      if (f.type === "end") { s.ended = true; closeWith(s.runner, 1000, "ended"); return; }
      if (f.type) return;
      const timer = s.inflight.get(f.id);
      if (timer === undefined) return;                // a late answer after the 504 is dropped
      clearTimeout(timer); s.inflight.delete(f.id); s.bytesDown += data.length;
      if (s.runner) s.runner.send(data.toString());
    });
    ws.on("close", () => { clearTimeout(t); if (s && s.tab === ws) { s.tab = null; send(s.runner, { type: "peer", role: "tab", state: "down" }); } });
  }

  await new Promise((r) => server.listen(0, host, r));
  port = server.address().port;
  return {
    url: `http://${host}:${port}`,
    runnerWs: () => `ws://${host}:${port}/pack/relay/runner`,
    tabWs: () => `ws://${host}:${port}/pack/relay/tab`,
    createSession({ ttlMs = 3600_000 } = {}) {
      const id = crypto.randomUUID(), tab_secret = b64u(32), runner_secret = b64u(32);
      const code = Array.from(crypto.randomBytes(10), (b) => "0123456789ABCDEFGHJKMNPQRSTVWXYZ"[b & 31]).join("");
      const s = { id, tab_hash: sha(tab_secret), runner_hash: sha(runner_secret), runner_secret, expires_at: new Date(Date.now() + ttlMs).toISOString(), inflight: new Map(), requests: 0, bytesUp: 0, bytesDown: 0, runnerDials: 0, tab: null, runner: null };
      sessions.set(id, s); codes.set(code, id);
      return { session_id: id, tab_secret, runner_secret, code };
    },
    stats: (s) => { const x = sessions.get(s.session_id); return { runner: !!x.runner, tab: !!x.tab, runnerDials: x.runnerDials, requests: x.requests, runnerAuth: x.runnerAuth }; },
    dropRunner: (s, code = 1006) => { const x = sessions.get(s.session_id); if (x.runner) { code === 1006 ? x.runner.terminate() : closeWith(x.runner, code, "test"); } },
    dropTab: (s, code = 1006) => { const x = sessions.get(s.session_id); if (x.tab) { code === 1006 ? x.tab.terminate() : closeWith(x.tab, code, "test"); } },
    pingRunner: (s) => send(sessions.get(s.session_id).runner, { type: "ping" }),
    async close() {
      for (const s of sessions.values()) { try { s.runner && s.runner.terminate(); s.tab && s.tab.terminate(); } catch { /* */ } for (const t of s.inflight.values()) clearTimeout(t); }
      await new Promise((r) => { server.close(r); server.closeAllConnections(); });
    },
  };
}
