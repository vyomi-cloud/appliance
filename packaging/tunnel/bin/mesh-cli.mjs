/* vyomi-tunnel Mesh/SSH client:  vyomi-tunnel login | config | connect <vm> | status
 *
 *   ssh my-vm.vyomi  ->  ProxyCommand "vyomi-tunnel connect %h"  ->  wss://<relay>/connect?vm=my-vm  (raw TCP bytes as binary WS)
 *   -> the Mesh agent in the Codespace -> the VM's sshd:22.  `ssh` still does the handshake/auth/encryption end to end; this only
 *   carries bytes, so it never sees the key.
 *
 * State lives in ~/.vyomi/ (override with VYOMI_HOME): session.json {relay, token}, ssh_config, known_hosts.
 * Env overrides: VYOMI_RELAY_URL, VYOMI_SESSION_TOKEN.
 */
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import http from "node:http";
import net from "node:net";
import crypto from "node:crypto";
import readline from "node:readline";
import { spawn } from "node:child_process";
import { requireSession } from "./credentials.mjs";
import { createRequire } from "node:module";
import { keep } from "./keeper.mjs";

const HOME = process.env.VYOMI_HOME || path.join(os.homedir(), ".vyomi");
const SESSION = path.join(HOME, "session.json");
const SSH_CONF = path.join(HOME, "ssh_config");
const DEFAULT_RELAY = "https://relay.vyomi.cloud";
const DEFAULT_PORTAL = "https://vyomi.cloud";
export const SUFFIX = ".vyomi";

export const vmName = (host) => String(host || "").replace(/\.vyomi\.?$/i, "");
const wsUrl = (relay) => relay.replace(/\/$/, "").replace(/^http/, "ws");

function load() {
  let s = {}; try { s = JSON.parse(fs.readFileSync(SESSION, "utf8")); } catch { /* none yet */ }
  return { relay: process.env.VYOMI_RELAY_URL || s.relay || DEFAULT_RELAY, token: process.env.VYOMI_SESSION_TOKEN || s.token || "" };
}
function save(o) {
  fs.mkdirSync(HOME, { recursive: true, mode: 0o700 });
  fs.writeFileSync(SESSION, JSON.stringify(o, null, 2), { mode: 0o600 });
}
const tokenEnd = (t) => { try { return Number(JSON.parse(Buffer.from(String(t).split(".")[1], "base64url").toString()).session_end); } catch { return NaN; } };

/** `connect`: pipe stdin/stdout through the relay to the VM. Resolves with the process exit code. */
export function connect(vm, { port = 22, relay, token, WS, stdin = process.stdin, stdout = process.stdout, stderr = process.stderr } = {}) {
  return new Promise((resolve) => {
    if (!token) { stderr.write("vyomi-tunnel: not signed in. Run `vyomi-tunnel login` (and start Mesh in the Vyomi console).\n"); return resolve(2); }
    const end = tokenEnd(token);
    if (Number.isFinite(end) && Date.now() >= end * 1000) { stderr.write("vyomi-tunnel: your Mesh session has ended. Start Mesh again, then run `vyomi-tunnel login`.\n"); return resolve(2); }
    const ws = new WS(`${wsUrl(relay)}/connect?vm=${encodeURIComponent(vm)}&port=${port}`, { headers: { authorization: `Bearer ${token}` } });
    let done = false, refused = false;
    const finish = (code) => { if (done) return; done = true; try { stdin.pause(); } catch { /* */ } try { ws.close(); } catch { /* */ } resolve(code); };
    ws.on("unexpected-response", (_rq, res) => {
      const why = { 401: "sign-in expired - run `vyomi-tunnel login`", 403: "not allowed for this session", 410: "Mesh session ended",
                    502: "Mesh is not running (start it in the Vyomi console)", 429: "too many open connections" }[res.statusCode] || "refused";
      refused = true; stderr.write(`vyomi-tunnel: ${vm}: ${why} (HTTP ${res.statusCode})\n`); finish(1);
    });
    ws.on("open", () => {
      stdin.on("data", (d) => { if (ws.readyState === 1) { for (let i = 0; i < d.length; i += 32768) ws.send(d.subarray(i, i + 32768), { binary: true });   // relay caps frames at 64 KiB
        if (ws.bufferedAmount > 1 << 20) { stdin.pause(); const t = setInterval(() => { if (ws.bufferedAmount < 1 << 16) { clearInterval(t); stdin.resume(); } }, 20); } } });
      stdin.on("end", () => finish(0));
    });
    ws.on("message", (d, isBinary) => { if (isBinary) stdout.write(d); });
    ws.on("close", (code) => finish(code === 1000 || code === 1005 ? 0 : 1));
    ws.on("error", (e) => { if (!refused) stderr.write(`vyomi-tunnel: ${e.message}\n`); finish(1); });
  });
}

/** `forward`: listen on 127.0.0.1:<local>; each accepted socket becomes one /connect stream to <target>:<remote>.
 *  Resolves {close(), done: Promise<exitCode>, port} once listening. Exit codes: 0 session_end / closed, 1 refused (401/403/410) or listener
 *  error, 2 usage / not signed in / session ended. Refusal of a single stream (502, 429) only drops that connection. */
export function forward(target, { local, remote, relay, token, WS, allowPrivileged = false, stderr = process.stderr } = {}) {
  return new Promise((resolveStart) => {
    const fail = (code, msg) => { if (msg) stderr.write(msg + "\n"); resolveStart({ close() {}, done: Promise.resolve(code), port: 0 }); };
    if (!token) return fail(2, "vyomi-tunnel: not signed in. Run `vyomi-tunnel login` (and start Mesh in the Vyomi console).");
    if (!/^[A-Za-z0-9._-]{1,80}$/.test(target || "")) return fail(2, "vyomi-tunnel: bad target");
    if (!(Number.isInteger(local) && local >= 0 && local < 65536) || !(Number.isInteger(remote) && remote > 0 && remote < 65536)) return fail(2, "vyomi-tunnel: ports must be 1-65535");
    if (local > 0 && local < 1024 && !allowPrivileged) return fail(2, "vyomi-tunnel: local ports below 1024 need --allow-privileged");
    const end = tokenEnd(token);
    if (Number.isFinite(end) && Date.now() >= end * 1000) return fail(2, "vyomi-tunnel: your Mesh session has ended. Start Mesh again, then run `vyomi-tunnel login`.");
    const socks = new Set();
    let resolveDone, finished = false, endTimer = null, started = false;
    const done = new Promise((r) => { resolveDone = r; });
    const srv = net.createServer();
    const finish = (code, msg) => {
      if (finished) return; finished = true; clearTimeout(endTimer);
      if (msg) stderr.write(msg + "\n");
      try { srv.close(); } catch { /* */ }
      for (const x of socks) { try { x.destroy(); } catch { /* */ } }
      resolveDone(code);
    };
    srv.on("error", (e) => { finish(1, `vyomi-tunnel: cannot listen on 127.0.0.1:${local}: ${e.message}`); if (!started) { started = true; resolveStart({ close() {}, done, port: 0 }); } });
    srv.on("connection", (sock) => {
      socks.add(sock); sock.setNoDelay(true);
      const ws = new WS(`${wsUrl(relay)}/connect?vm=${encodeURIComponent(target)}&port=${remote}`, { headers: { authorization: `Bearer ${token}` } });
      let open = false; const queue = [];
      const drop = () => { socks.delete(sock); try { sock.destroy(); } catch { /* */ } try { ws.close(); } catch { /* */ } };
      ws.on("unexpected-response", (_rq, res) => {
        const why = { 401: "sign-in expired - run `vyomi-tunnel login`", 403: "not allowed for this session", 410: "Mesh session ended",
                      502: "the Mesh agent is not running", 429: "too many open connections" }[res.statusCode] || "refused";
        stderr.write(`vyomi-tunnel: ${target}: ${why} (HTTP ${res.statusCode})\n`);
        drop(); if ([401, 403, 410].includes(res.statusCode)) finish(1);
      });
      ws.on("open", () => { open = true; for (const q of queue) ws.send(q, { binary: true }); queue.length = 0; });
      ws.on("message", (d, isBinary) => { if (isBinary && !sock.destroyed) sock.write(d); });
      ws.on("close", drop); ws.on("error", drop);
      sock.on("data", (d) => { if (open) ws.send(d, { binary: true }); else queue.push(d); });
      sock.on("close", drop); sock.on("error", drop);
    });
    srv.listen(local, "127.0.0.1", () => {
      started = true;
      if (Number.isFinite(end)) endTimer = setTimeout(() => finish(0, "vyomi-tunnel: Mesh session ended; forward stopped."), Math.max(0, end * 1000 - Date.now()));
      resolveStart({ close: () => finish(0), done, port: srv.address().port });
    });
  });
}

export const INSTANCE_KEY = path.join(HOME, "mesh-instance-key");
// Through the Codespace's root-owned gate when it has one (the user needs no docker access); older Codespaces fall back to docker.
const KEY_CMD = "if [ -x /usr/local/sbin/vyomi-gate ]; then sudo -n /usr/local/sbin/vyomi-gate instance-key; else docker exec vyomi-mesh-simulator-1 cat /root/.vyomi/instance-keys/id_ed25519; fi";

/** Each Mesh makes its own VM login key. Fetch it from the Mesh on the first `connect` of a Codespace (and after a new Mesh), so
 *  `ssh <instance>.vyomi` needs no manual step. Best effort: a failure leaves ssh to report its usual error. Returns true when it wrote the key. */
export async function ensureInstanceKey(transport, codespace, { home = HOME, keyFile = path.join(home, "mesh-instance-key") } = {}) {
  const mark = path.join(home, "instance_key_codespace");
  let have = ""; try { have = fs.readFileSync(mark, "utf8").trim(); } catch { /* none yet */ }
  if (codespace && have === codespace && fs.existsSync(keyFile)) return false;
  try {
    const pem = String(await transport.exec(KEY_CMD) || "").trim();
    if (!/^-----BEGIN [A-Z ]*PRIVATE KEY-----/.test(pem) || !/-----END [A-Z ]*PRIVATE KEY-----$/.test(pem)) return false;
    fs.mkdirSync(home, { recursive: true, mode: 0o700 });
    fs.writeFileSync(keyFile, pem + "\n", { mode: 0o600 });
    fs.chmodSync(keyFile, 0o600);
    if (codespace) fs.writeFileSync(mark, codespace + "\n", { mode: 0o600 });
    return true;
  } catch { return false; }
}

/** Every Mesh start creates a NEW Codespace, so the ssh host key behind `host.vyomi` changes each time and the key pinned in ~/.vyomi/known_hosts
 *  from the last one makes ssh refuse with "REMOTE HOST IDENTIFICATION HAS CHANGED". Host-key checking stays ON: when the Codespace differs from
 *  the last one seen, forget the old pins (this file is ours and only holds *.vyomi keys); a new Codespace is then trusted on first use and pinned
 *  for the rest of its life. Runs inside the ProxyCommand, i.e. before ssh checks the key. Returns true when the pins were reset. */
export function resetKnownHostsOnNewCodespace(codespace, { home = HOME } = {}) {
  if (!codespace) return false;
  const last = path.join(home, "last_codespace"), kh = path.join(home, "known_hosts");
  let prev = ""; try { prev = fs.readFileSync(last, "utf8").trim(); } catch { /* first run */ }
  if (prev === codespace) return false;
  try { fs.mkdirSync(home, { recursive: true, mode: 0o700 }); if (prev) fs.writeFileSync(kh, "", { mode: 0o600 }); fs.writeFileSync(last, codespace + "\n", { mode: 0o600 }); } catch { return false; }
  return !!prev;
}

/** `config`: write ~/.vyomi/ssh_config and add ONE Include line to ~/.ssh/config (asks first unless yes). */
export async function configureSsh({ yes = false, cmd = "vyomi-tunnel", csCmd = cmd, sshDir = path.join(os.homedir(), ".ssh"), ask } = {}) {
  fs.mkdirSync(HOME, { recursive: true, mode: 0o700 });
  const block = [
    "# Written by `vyomi-tunnel config`. Remove with `vyomi-tunnel config --remove`.",
    // The Mesh Codespace's sshd trusts the key `gh codespace ssh` generates, for the `vscode` user. Without these two lines plain
    // `ssh host.vyomi` offers the local user + default keys and gets "Permission denied (publickey)". Specific stanza first: ssh keeps
    // the first value it finds for each option.
    `Host host${SUFFIX}`,
    "  User vscode",
    `  IdentityFile ${path.join(os.homedir(), ".ssh", "codespaces.auto")}`,
    "  IdentitiesOnly yes",
    "",
    // Google Cloud Shell instances: own key, sshd runs inside the container (cloudshell-gcloud.mjs). Its host key changes with every container.
    "Host *.cs.vyomi",
    "  User ubuntu",
    `  IdentityFile ${path.join(HOME, "cloudshell-key")}`,
    "  IdentitiesOnly yes",
    `  ProxyCommand ${csCmd} connect %h`,
    "  ServerAliveInterval 30",
    "  ServerAliveCountMax 4",
    "  StrictHostKeyChecking no",
    "  UserKnownHostsFile /dev/null",
    "  LogLevel ERROR",
    "",
    `Host *${SUFFIX}`,
    // Mesh VMs: the login user and the per-Mesh VM key (fetched by `connect`, see ensureInstanceKey), so plain `ssh <instance>.vyomi` works.
    "  User ubuntu",
    `  IdentityFile ${INSTANCE_KEY}`,
    "  IdentitiesOnly yes",
    `  ProxyCommand ${cmd} connect %h`,
    "  ServerAliveInterval 30",
    "  ServerAliveCountMax 4",
    "  StrictHostKeyChecking accept-new",
    `  UserKnownHostsFile ${path.join(HOME, "known_hosts")}`,
    "",
  ].join("\n");
  fs.writeFileSync(SSH_CONF, block, { mode: 0o600 });
  const main = path.join(sshDir, "config"), inc = `Include ${SSH_CONF}`;
  let cur = ""; try { cur = fs.readFileSync(main, "utf8"); } catch { /* none */ }
  if (cur.split("\n").some((l) => l.trim() === inc)) return { changed: false, file: main };
  if (!yes) { const a = ask ? await ask(`Add "${inc}" to ${main}? [y/N] `) : "n"; if (!/^y/i.test(a)) return { changed: false, declined: true, file: main, include: inc }; }
  fs.mkdirSync(sshDir, { recursive: true, mode: 0o700 });
  fs.writeFileSync(main, inc + "\n\n" + cur, { mode: 0o600 });          // Include must come first to apply to all hosts
  return { changed: true, file: main };
}
/** Read-only: does ~/.ssh/config already Include ~/.vyomi/ssh_config? (`list` reports it; listing never writes ssh config.) */
export function sshConfigured({ sshDir = path.join(os.homedir(), ".ssh") } = {}) {
  try { return fs.readFileSync(path.join(sshDir, "config"), "utf8").split("\n").some((l) => l.trim() === `Include ${SSH_CONF}`); } catch { return false; }
}
export function removeSshConfig({ sshDir = path.join(os.homedir(), ".ssh") } = {}) {
  const main = path.join(sshDir, "config"), inc = `Include ${SSH_CONF}`;
  try { const cur = fs.readFileSync(main, "utf8"); fs.writeFileSync(main, cur.split("\n").filter((l) => l.trim() !== inc).join("\n").replace(/^\n+/, "")); } catch { /* none */ }
  try { fs.rmSync(SSH_CONF); } catch { /* none */ }
}

/** `login`: browser sign-in. The portal redirects to http://127.0.0.1:<port>/cb?state=..&token=..&relay=..; we store the token. */
export function login({ portal = DEFAULT_PORTAL, open = openBrowser, log = console.log, timeoutMs = 300000 } = {}) {
  return new Promise((resolve, reject) => {
    const state = crypto.randomBytes(16).toString("hex");
    const srv = http.createServer((req, res) => {
      const u = new URL(req.url, "http://x");
      if (u.pathname !== "/cb") { res.writeHead(404).end(); return; }
      const token = u.searchParams.get("token") || "", relay = u.searchParams.get("relay") || "";
      if (u.searchParams.get("state") !== state || !token) { res.writeHead(400).end("bad state"); return; }
      save({ relay: relay || DEFAULT_RELAY, token });
      res.writeHead(200, { "content-type": "text/html" }).end("<!doctype html><meta charset=utf-8><title>Vyomi</title><body style='font:16px system-ui;padding:3rem'>Signed in. You can close this tab and return to your terminal.</body>");
      clearTimeout(t); srv.close(); resolve({ relay, token });
    });
    const t = setTimeout(() => { srv.close(); reject(new Error("login timed out")); }, timeoutMs);
    srv.listen(0, "127.0.0.1", () => {
      const url = `${portal.replace(/\/$/, "")}/mesh/cli-login?port=${srv.address().port}&state=${state}`;
      log(`Opening ${url}\nIf the browser does not open, paste that address into it.`);
      open(url);
    });
  });
}
function openBrowser(url) {
  const [c, ...a] = process.platform === "darwin" ? ["open", url] : process.platform === "win32" ? ["cmd", "/c", "start", "", url] : ["xdg-open", url];
  try { spawn(c, a, { stdio: "ignore", detached: true }).unref(); } catch { /* user pastes it */ }
}


const HELP = `vyomi-tunnel - connect your machine to Vyomi

  vyomi-tunnel list [nano|mesh|all] [type]
                          show what you can reach, and how
  ssh <name>.vyomi        connect to the Codespace, a Docker instance or k3s
  vyomi-tunnel forward <name> <local>:<remote>
                          forward a port, e.g. forward api 9100:9000 (the Mesh API), forward k3s 6443:6443
  vyomi-tunnel gateway-backend <https origin>=<local origin>
                          let a Nano API Gateway reach your local backend (see: help gateway-backend)
  vyomi-tunnel reset <code>
                          re-pair this tunnel with your Vyomi account (see: help reset)
  vyomi-tunnel prune [--yes]
                          delete stopped Mesh Codespaces you no longer use (see: help prune)
  vyomi-tunnel            start the local relay for the Nano console

Agents:
  vyomi-tunnel mcp        the Vyomi MCP server for Claude Code and other agents (see: help mcp)

Everything else needs a key (Free works for Nano; Mesh needs Pro or Max).
Get one: 'vyomi-tunnel help credentials'.
Log in to a Mesh VM over SSH: 'vyomi-tunnel help ssh'. Something failing? 'vyomi-tunnel help troubleshoot'.
`;
const DETAILS = {
  prune: `vyomi-tunnel prune [--yes]

Lists your stopped Mesh Codespaces (vyomi-mesh-*, state Shutdown or Failed): each keeps its disk on your GitHub
Codespaces storage until it is deleted. Without --yes it only lists them; with --yes it deletes them.
Never touched: a running or starting Mesh, your current Mesh (the one your Vyomi session names), the newest Mesh, and any
Codespace that is not a Mesh. Deleting a Mesh Codespace removes what was in it; start a new Mesh from the Vyomi console.`,
  reset: `Re-pair this tunnel with your Vyomi account (new access key, same machine)

  vyomi-tunnel reset <code>
  vyomi-tunnel reset https://vyomi.cloud/i/<code>

Use it when the tunnel's access key was revoked, belongs to another account, or is missing. Get a one-time code by opening the Vyomi
console, choosing Setup Tunnel > Get install command, and copying the part after /i/ (or the whole link). The code is single use and
valid for 15 minutes. It is redeemed only at the portal named in ~/.vyomi/credentials (https://vyomi.cloud when there is none), the old
file is kept as credentials.bak.<time>, the new one is written with mode 600, and a running tunnel reloads it by itself.`,
  "gateway-backend": `Let a Nano API Gateway call a backend that runs on your machine

  vyomi-tunnel gateway-backend https://hello-abc123-uc.a.run.app=http://127.0.0.1:3000
  vyomi-tunnel gateway-backend --list
  vyomi-tunnel gateway-backend --remove https://hello-abc123-uc.a.run.app

The left side is the backend address exactly as the API config's x-google-backend (or the HTTP integration) names it; the right side is
where it really runs. The relay forwards ONLY the origins you list here (anything else is refused, never an open proxy) and only to the
Nano page of your own browser. Saved in ~/.vyomi/gateway-backends.json; a running relay picks changes up without a restart.
Public https backends need no mapping when the hosted relay is used (allow-listed hosts only).`,
  credentials: `Mesh credentials (like ~/.aws/credentials)

Where to get it: https://vyomi.cloud/account/tunnel-credentials
(in the console: avatar menu > Access Key)

1. Create an access key. The secret is shown once, so download it.
2. Save the downloaded file as ~/.vyomi/credentials (it looks like this):

   [default]
   vyomi_access_key_id     = VYKA...
   vyomi_secret_access_key = ...

   portal                  = https://vyomi.cloud

The portal line must start with https:// (http:// is redirected and the tunnel then fails with HTTP 405).
Or set VYOMI_ACCESS_KEY_ID and VYOMI_SECRET_ACCESS_KEY.
Use another profile with VYOMI_PROFILE. A Free key covers Nano; Mesh needs Pro or Max.
The first Mesh command also sets up 'ssh <name>.vyomi' for you.`,
  list: `vyomi-tunnel list [nano|mesh|all] [type] [--json]

Shows what you can reach right now, and the command for each.
  nano    the Nano endpoint, browser VMs and databases
  mesh    your Mesh Codespace: host, Docker instances, k3s, LLMs, services, and your forwards
  all     everything (the default)
Add a type to narrow it:
  vyomi-tunnel list nano vm        (also: api, db)
  vyomi-tunnel list mesh k3s       (also: host, instance, llm, service, forward)
A type alone works too: vyomi-tunnel list vm
--json prints {schema: 1, rows: [{where, name, type, address, connect}], notes: [...]} (exit 0 rows, 1 none, 2 no key).
--quick answers the Mesh part from your Vyomi session alone (no ssh): the API and your forwards, not VMs / k3s / LLMs.`,
  ssh: `Log in to a Mesh VM over SSH

1. See your Mesh and its VMs:
     vyomi-tunnel list mesh
2. Once, add the *.vyomi names to your SSH config:
     vyomi-tunnel config
3. Log in (use the instance id from step 1). The tunnel fetches this Mesh's VM key by itself the first time:
     ssh i-0123456789ab.vyomi

Each Mesh makes its own VM key; the tunnel renews it when you start a new Mesh (saved as ~/.vyomi/mesh-instance-key).
If you set up SSH before this version, run 'vyomi-tunnel config' once to refresh the SSH settings. Problems: 'vyomi-tunnel help troubleshoot'.`,
  troubleshoot: `Common problems

  the portal refused the request (HTTP 405)
      'portal' in ~/.vyomi/credentials must be https://vyomi.cloud (with https), not http://.
  No Vyomi credentials / session invalid
      Create an access key at https://vyomi.cloud/admin/credentials and save it as ~/.vyomi/credentials. See: help credentials.
      A key from your local portal (portal = http://localhost:8099) does not work against vyomi.cloud.
  your Mesh Codespace is stopped
      Start the Mesh in the Vyomi console, wait until it says ready, then retry.
  Permission denied (publickey) on a VM
      Use the Mesh's VM key and the 'ubuntu' user. See: help ssh.
  REMOTE HOST IDENTIFICATION HAS CHANGED (host.vyomi)
      Every Mesh is a new machine. Run: ssh-keygen -R host.vyomi -f ~/.vyomi/known_hosts   and retry.
  Mesh forward / SSH hangs or the console shows a loader forever
      Restart the tunnel (it may hold a connection to a previous Mesh): stop 'vyomi-tunnel', start it again, reload the console tab.`,
  forward: `vyomi-tunnel forward <name> <local>:<remote>

Listen on 127.0.0.1:<local> and forward to <name>:<remote> in your Mesh Codespace.
  vyomi-tunnel forward api 9100:9000     the Mesh API, for SDKs / CLIs / Terraform (http://127.0.0.1:9100)
  vyomi-tunnel forward api 9543:9443     the Mesh API over TLS (Cosmos, Key Vault)
  vyomi-tunnel forward k3s 6443:6443
  vyomi-tunnel forward host 2222:22
Targets are your own VMs and k3s clusters, plus 'api' (the simulator's API ports 9000 and 9443 only). Vyomi's own containers
(simulator, llm*) are not forwarded or listed. A local port that is already in use is refused, with a free one suggested.`,
  mcp: `vyomi-tunnel mcp

Runs the Vyomi MCP server (vyomi-mcp, bundled with this package) on stdin/stdout, for Claude Code and other agents.
Agents start it with npx (Node.js 18+; when vyomi-tunnel is installed, npx hands over to it, so both run one server):
  claude mcp add --scope user vyomi -- npx -y vyomi-tunnel mcp
  codex mcp add vyomi -- npx -y vyomi-tunnel mcp
  code --add-mcp '{"name":"vyomi","command":"npx","args":["-y","vyomi-tunnel","mcp"]}'
  JSON (Cursor, .mcp.json, others): {"command": "npx", "args": ["-y", "vyomi-tunnel", "mcp"]}
Offline: register 'vyomi-tunnel mcp' itself (v4.0.0 offline appliance: 'vyomi mcp').
It finds your simulator (the Nano tab through this tunnel, a local mesh, or your Mesh Codespace), and answers what Vyomi
supports and how to point your SDKs at it. It needs no key; only live Mesh Codespace details need one (through 'list').
Without a bundled binary for this platform it runs 'vyomi-mcp' or 'vyomi mcp' from your PATH.`,
};
export const helpText = (topic) => (topic && DETAILS[topic]) || HELP;

/** Credentials -> Vyomi session -> an ssh transport to the user's Mesh Codespace. Returns {transport, sess} or {error, code}. */
export async function openMesh({ cs, log = () => {}, configure = true } = {}) {
  const { createSessionManager } = await import("./credentials.mjs");
  const ssh = await import("./mesh-ssh.mjs");
  let sess; try { sess = await createSessionManager({ log }).get(); } catch (e) { return { error: e.message, code: e.code }; }
  if (!sess.meshAllowed) return { error: "Mesh needs a Pro or Max plan.", code: "PlanNotAllowed" };
  if (configure) try { await configureSsh({ yes: true }); } catch { /* ssh setup is best effort */ }
  const transport = ssh.createSshTransport({ codespace: cs || sess.codespace || null, env: sess.githubToken ? { GH_TOKEN: sess.githubToken } : {}, log });
  if (sess.sessionEnd) transport.stopAt(sess.sessionEnd);
  return { transport, sess };
}

/** The account's CURRENT Mesh Codespace, from a FRESH signed session (not the cached one): a Mesh restart creates a new Codespace, and a relay that
 *  stays running must follow it. {codespace} | {error: code} (SessionEnded = the Mesh is over). */
export async function currentMeshCodespace({ log = () => {} } = {}) {
  const { createSessionManager } = await import("./credentials.mjs");
  try { const s = await createSessionManager({ log }).get(); return { codespace: s.codespace || null }; } catch (e) { return { error: e.code || "Error" }; }
}

export async function main(argv) {
  const [cmd, ...rest] = argv;
  if (!cmd || ["help", "-h", "--help", "-help", "-?"].includes(cmd) || rest.some((a) => ["-h", "--help", "-help"].includes(a))) { const topic = cmd === "help" ? rest[0] : (["-h", "--help", "-help", "-?"].includes(cmd) ? undefined : cmd); const t = topic && DETAILS[topic];
    if (topic && !t) { console.error(`vyomi-tunnel: no help for "${topic}".`); process.stdout.write(HELP); return 2; }
    process.stdout.write((t || HELP) + (t ? "\n" : "")); return cmd ? 0 : 2; }
  if (cmd === "--version" || cmd === "-v" || cmd === "version") { console.log(process.env.VYOMI_TUNNEL_VERSION || "vyomi-tunnel 1.4.1"); return 0; }
  if (cmd === "connect" && rest[0] && String(rest[0]).endsWith(".cs.vyomi")) return (await import("./cloudshell-gcloud.mjs")).bridge(rest[0]);   // Cloud Shell instance: via the user's gcloud, no Mesh needed
  const WS = createRequire(import.meta.url)(process.env.WS_PKG || "ws");
  // Mesh over the user's own ssh session (`--codespace <name>` or VYOMI_MESH_CODESPACE): no relay, no token (mesh-ssh.mjs).
  const ci = rest.indexOf("--codespace");
  const cs = ci >= 0 ? rest[ci + 1] : process.env.VYOMI_MESH_CODESPACE;      // optional: normally found automatically on the user's account
  if (ci >= 0) rest.splice(ci, 2);
  const ri = rest.indexOf("--relay-mode"); if (ri >= 0) rest.splice(ri, 1);   // legacy portal-token relay path
  if (ri < 0 && (cmd === "connect" || cmd === "forward")) {
    const ssh = await import("./mesh-ssh.mjs");
    const o = await openMesh({ cs, log: (m) => console.error("vyomi-tunnel: " + m) });
    if (o.error) { console.error("vyomi-tunnel: " + o.error); return o.code === "NoCredentials" ? 2 : 1; }
    const transport = o.transport;
    resetKnownHostsOnNewCodespace(o.transport.codespace || (o.sess && o.sess.codespace));
    transport.onStop(() => console.error("vyomi-tunnel: your Mesh session has ended."));
    if (cmd === "connect" && vmName(rest[0]) && vmName(rest[0]).toLowerCase() !== "host") await ensureInstanceKey(transport, transport.codespace || (o.sess && o.sess.codespace));
    try {
      if (cmd === "connect") { const vm = vmName(rest[0]); if (!vm) { console.error("usage: vyomi-tunnel connect <vm>[.vyomi] [port]"); return 2; } return await ssh.connectSsh(vm, { port: Number(rest[1] || 22), transport }); }
      const pos = rest.filter((x) => !x.startsWith("--")); const m = /^(\d{1,5}):(\d{1,5})$/.exec(pos[1] || "");
      if (!pos[0] || !m) { console.error("usage: vyomi-tunnel forward <target> <local>:<remote> --codespace <name>"); return 2; }
      const f = await ssh.forwardSsh(vmName(pos[0]), { local: Number(m[1]), remote: Number(m[2]), transport, net });
      if (f.port) console.error(`forwarding 127.0.0.1:${f.port} -> ${vmName(pos[0])}:${m[2]} via ${transport.codespace} (Ctrl-C to stop)`);
      let reg = null; if (f.port) { try { fs.mkdirSync(path.join(HOME, "forwards"), { recursive: true }); reg = path.join(HOME, "forwards", `${process.pid}.json`);
        fs.writeFileSync(reg, JSON.stringify({ pid: process.pid, target: vmName(pos[0]), local: f.port, remote: Number(m[2]), codespace: transport.codespace, started: new Date().toISOString() })); } catch { /* list just won't show it */ } }
      for (const sig of ["SIGINT", "SIGTERM"]) process.on(sig, () => f.close());
      transport.onStop(() => f.close());
      f.done.then(() => { try { reg && fs.rmSync(reg); } catch { /* */ } });
      return await f.done;
    } catch (e) { console.error("vyomi-tunnel: " + e.message); return 1; }
    finally { transport.close(); }
  }
  if (cmd === "gateway-backend") {                                     // map a backend origin in an API config to a local origin (the relay refuses anything unmapped)
    const auth = await requireSession();                                // like every command: a valid key, Free is enough
    if (auth.error) { console.error("vyomi-tunnel: " + auth.error); return auth.code === "NoCredentials" ? 2 : 1; }
    const g = await import("./gw-egress-node.mjs");
    const cur = (() => { try { return JSON.parse(fs.readFileSync(g.mapFile(), "utf8")).backends || {}; } catch { return {}; } })();
    if (rest[0] === "--list" || rest.length === 0) {
      const ks = Object.keys(cur); if (!ks.length) console.log("No gateway backends mapped. Example: vyomi-tunnel gateway-backend https://hello-abc123-uc.a.run.app=http://127.0.0.1:3000");
      for (const k of ks) console.log(`${k}  ->  ${cur[k]}`);
      return 0;
    }
    if (rest[0] === "--remove") {
      let o; try { o = new URL(rest[1] || "").origin; } catch { console.error("usage: vyomi-tunnel gateway-backend --remove <https origin>"); return 2; }
      if (!(o in cur)) { console.error(`vyomi-tunnel: ${o} is not mapped`); return 1; }
      delete cur[o]; g.saveMap(cur); console.log(`removed ${o}`); return 0;
    }
    const m = g.parseMapping(rest[0]);
    if (m.error) { console.error("vyomi-tunnel: " + m.error); return 2; }
    cur[m.from] = m.to; g.saveMap(cur);
    console.log(`mapped ${m.from}  ->  ${m.to}\n(${g.mapFile()}; a running relay uses it immediately)`);
    return 0;
  }
  if (cmd === "prune") {                                               // stopped Mesh Codespaces keep their disk until deleted
    const yes = rest.includes("--yes");
    const { ensureGh } = await import("./gh-manager.mjs");
    let env = { ...process.env };
    let current = "";
    try { const { createSessionManager } = await import("./credentials.mjs"); const sx = await createSessionManager({}).get();   // the session's GitHub token, if any
      if (sx.githubToken) env.GH_TOKEN = sx.githubToken; current = sx.codespace || ""; } catch { /* the user's own gh login then */ }
    let gh; try { gh = (await ensureGh({ log: (m) => console.error("vyomi-tunnel: " + m) })).path; } catch (e) { console.error("vyomi-tunnel: " + e.message); return 1; }
    const { spawnSync } = await import("node:child_process");
    const ls = spawnSync(gh, ["codespace", "list", "--json", "name,state,createdAt"], { env, encoding: "utf8" });
    if (ls.status !== 0) { const ssh = await import("./mesh-ssh.mjs"); console.error("vyomi-tunnel: " + ssh.ghListError(ls.stderr)); return 1; }
    let all; try { all = JSON.parse(ls.stdout || "[]"); } catch { all = []; }
    const meshes = all.filter((c) => /^vyomi-mesh-/.test(c.name || "")).sort((a, b) => String(b.createdAt).localeCompare(String(a.createdAt)));
    const newest = meshes[0] && meshes[0].name;
    const stale = meshes.filter((c) => ["Shutdown", "Failed"].includes(c.state) && c.name !== current && c.name !== newest);
    if (!stale.length) { console.log(`No stopped Mesh Codespaces to delete (${meshes.length} Mesh Codespace${meshes.length === 1 ? "" : "s"} on your account).`); return 0; }
    for (const c of stale) console.log(`  ${c.name}  ${c.state}  created ${String(c.createdAt || "").slice(0, 10)}`);
    if (!yes) { console.log(`\n${stale.length} stopped Mesh Codespace${stale.length === 1 ? "" : "s"} still use${stale.length === 1 ? "s" : ""} storage. Delete with: vyomi-tunnel prune --yes`); return 0; }
    let failed = 0;
    for (const c of stale) {
      const d = spawnSync(gh, ["codespace", "delete", "-c", c.name, "--force"], { env, encoding: "utf8" });
      if (d.status === 0) console.log(`deleted ${c.name}`); else { failed++; console.error(`vyomi-tunnel: could not delete ${c.name}: ${String(d.stderr || "").trim().split("\n")[0]}`); }
    }
    return failed ? 1 : 0;
  }
  if (cmd === "reset") {                                               // re-pair with the account: same code flow as the console's Reset tunnel button
    const arg = String(rest.find((x) => !x.startsWith("-")) || "");
    const code = arg.replace(/[?#].*$/, "").replace(/\/+$/, "").split("/").pop();
    if (!/^[A-Za-z0-9_-]{20,64}$/.test(code)) { console.error("usage: vyomi-tunnel reset <code>   (get a code in the Vyomi console: Setup Tunnel > Get install command; see `vyomi-tunnel help reset`)"); return 2; }
    const { createCredsSync } = await import("./creds-sync.mjs");
    try {
      const cs = createCredsSync({ version: process.env.VYOMI_TUNNEL_VERSION_NUM || "1.4.1" });
      const st = await cs.reset(code, os.hostname());
      console.log(st.state === "ok" ? `Done. The tunnel now uses access key ${st.key_id}.` : `The new key was saved (${st.key_id}) but the portal answered: ${st.error || st.state}.`);
      try { await fetch(`http://127.0.0.1:${process.env.RELAY_PORT || 8090}/reload`, { method: "POST", signal: AbortSignal.timeout(3000) }); console.log("The running tunnel reloaded it."); }
      catch { console.log("No tunnel is running here; it will use the new key when it starts."); }
      return st.state === "ok" ? 0 : 1;
    } catch (e) { console.error("vyomi-tunnel: " + (e.message || "reset failed")); return e.status === 410 ? 1 : 2; }
  }
  if (cmd === "login" || cmd === "gh-login") {                         // there is no login: credentials live in a file, like ~/.aws/credentials
    console.error("vyomi-tunnel has no login. Save your access key as ~/.vyomi/credentials (console: avatar menu > Access Key). Run `vyomi-tunnel help credentials`.");
    return 2;
  }
  if (cmd === "list" || cmd === "ls") {                                // every transport line, with the command to use it
    // --json is a contract (read by the Vyomi MCP): {schema: 1, rows: [{where, name, type, address, connect}], notes: [string]}. Exit 0 with rows,
    // 1 with none, 2 with no credentials or a usage error; JSON is printed in every case but a usage error. Listing never edits ssh config.
    const json = rest.includes("--json"); const pos = rest.filter((x) => !x.startsWith("-"));
    const auth = await requireSession();                                                                // nothing is listed without a valid key, Nano included
    const meshDown = !!auth.error && ["NoMeshSession", "SessionEnded"].includes(auth.code);             // the key is valid, only the Mesh is not running
    if (auth.error && !meshDown) {
      if (json) console.log(JSON.stringify({ schema: 1, rows: [], notes: [auth.error] }, null, 2));
      console.error("vyomi-tunnel: " + auth.error); return auth.code === "NoCredentials" ? 2 : 1;
    }
    const KINDS = ["api", "vm", "db", "host", "instance", "k3s", "llm", "service", "forward"];
    const SCOPES = { nano: ["api", "vm", "db"], mesh: ["host", "instance", "k3s", "llm", "service", "forward"], all: KINDS };      // forwards go to a Mesh target
    const norm = (w) => { w = String(w || "").toLowerCase(); return w === "k3s" || KINDS.includes(w) || SCOPES[w] ? w : w.replace(/(s|es)$/, "") && KINDS.includes(w.replace(/s$/, "")) ? w.replace(/s$/, "") : w; };   // vms -> vm, dbs -> db
    let want = norm(pos[0]), kinds = SCOPES[want] || (want ? [want] : KINDS);
    if (pos[1]) {                                                                                                               // list <scope> <type>
      const t = norm(pos[1]);
      if (!SCOPES[want] || want === "all") { console.error(`vyomi-tunnel: "${pos[0]}" cannot take a type. Use: list nano|mesh <type>`); return 2; }
      if (!SCOPES[want].includes(t)) { console.error(`vyomi-tunnel: "${pos[1]}" is not a ${want} type. ${want} types: ${SCOPES[want].join(", ")}`); return 2; }
      kinds = [t]; want = t;
    } else if (want && !KINDS.includes(want) && !SCOPES[want]) { console.error(`vyomi-tunnel: unknown "${pos[0]}". Use: nano, mesh, all, or a type (${KINDS.join(", ")})`); return 2; }
    const rows = []; const notes = [];
    let transport = null, meshP = Promise.resolve(null);
    if (kinds.some((k) => ["host", "instance", "k3s", "llm", "service"].includes(k))) {                    // Mesh also needs a plan that allows it
      const o = meshDown ? { error: auth.error } : await openMesh({ cs, configure: false });
      if (o.error) meshP = Promise.resolve({ err: o.error });
      else if (rest.includes("--quick") && !cs && o.sess && o.sess.codespace) {
        // --quick (the MCP's status probe): the signed session already names the Mesh Codespace and its state, so answer without gh / ssh
        // (an ssh round trip costs 7-9 s from far regions). The api row is the Mesh API by name; VMs, k3s and LLM rows need the full list.
        // A Codespace that is not running is reported, never woken. A --codespace / VYOMI_MESH_CODESPACE override takes the full path.
        const st = o.sess.meshState || "";
        if (st && st !== "Available") { notes.push(`mesh: your Mesh Codespace ${o.sess.codespace} is ${st}. Start Mesh in the Vyomi console (or wait if it is starting).`); meshP = Promise.resolve({ ts: [], cs: o.sess.codespace, api: false }); }
        else { meshP = Promise.resolve({ ts: [], cs: o.sess.codespace, api: true }); notes.push("quick: VMs, k3s and LLM rows are not listed here; `vyomi-tunnel list mesh` lists them"); }
      } else {
        transport = o.transport;
        meshP = transport.list().then(async (ts) => ({ ts, cs: transport.codespace, api: !!(await transport.simulatorTarget().catch(() => null)) })).catch((e) => ({ err: e.message }));
      }
    }
    const ssh = await import("./mesh-ssh.mjs");
    const port = process.env.RELAY_PORT || 8090;
    if (kinds.some((k) => ["api", "vm", "db"].includes(k))) try {
      const h = await (await fetch(`http://127.0.0.1:${port}/health`, { signal: AbortSignal.timeout(1500) })).json();
      rows.push({ where: "local", name: "nano-api", type: "api", address: `http://127.0.0.1:${port}`, connect: `aws --endpoint-url http://127.0.0.1:${port} ...   (tab ${h.tab ? "connected" : "NOT connected"})` });
      for (const v of h.vms || []) rows.push({ where: "browser", name: v.vm, type: "vm", address: `127.0.0.1:${v.host_port}`, connect: `ssh -p ${v.host_port} user@127.0.0.1` });
      for (const d of h.dbs || []) rows.push({ where: "browser", name: d.db, type: "db", address: `127.0.0.1:${d.host_port}`, connect: `${d.engine || "db"} client -> 127.0.0.1:${d.host_port}` });
    } catch { notes.push(`local relay not running on :${port} (run: vyomi-tunnel)`); }
    const m = await meshP;
    const fwds = [];                                                                           // running forwards (one file per `forward` process)
    try { for (const f of fs.readdirSync(path.join(HOME, "forwards"))) {
      const fp = path.join(HOME, "forwards", f); let d; try { d = JSON.parse(fs.readFileSync(fp, "utf8")); } catch { continue; }
      let alive = true; try { process.kill(d.pid, 0); } catch { alive = false; }
      if (!alive) { try { fs.rmSync(fp); } catch { /* */ } continue; }
      // A forward to another Codespace (deleted, or replaced by a new Mesh) is stale: it answers on its port but reaches nothing current.
      d.stale = !!(m && m.cs && d.codespace && d.codespace !== m.cs);
      fwds.push(d);
    } } catch { /* none */ }
    const taken = new Set(fwds.map((d) => d.local));                                           // one free local port per suggestion
    const fwd = async (name, r) => {
      const live = fwds.find((d) => !d.stale && d.target === name && d.remote === r);
      if (live) return `already forwarded: 127.0.0.1:${live.local}`;
      const p = await ssh.freeLocalPort(r, undefined, taken); taken.add(p);                   // the offline appliance or another stack often holds :9000 / :6443
      return `vyomi-tunnel forward ${name} ${p}:${r}`;
    };
    if (m && m.err) notes.push("mesh: " + m.err);
    else if (m) {
      // The Mesh API (simulator ports 9000 / 9443 only): the one way SDKs, CLIs and Terraform on this machine reach a Codespace Mesh.
      if (m.api) rows.push({ where: "mesh", name: ssh.API_TARGET, type: "service", address: "", connect: await fwd(ssh.API_TARGET, 9000) });
      for (const t of m.ts) {
        const how = t.kind === "k3s" ? await fwd(t.name, 6443) : t.ssh ? `ssh ${t.name}${SUFFIX}` : t.ports.length ? await fwd(t.name, t.ports[0]) : "";
        rows.push({ where: "mesh", name: t.name, type: t.kind, address: t.ip ? t.ip + (t.ports[0] ? ":" + t.ports[0] : "") : "", connect: how });
      }
    }
    transport?.close();
    for (const d of fwds) {
      const r = { where: "local", name: `${d.target}`, type: "forward", address: `127.0.0.1:${d.local}`, connect: `-> ${d.target}:${d.remote} (pid ${d.pid})` };
      if (d.stale) r.connect += ` STALE: for Codespace ${d.codespace}, not your current Mesh; stop it: kill ${d.pid}`;   // rows keep the schema 1 keys
      rows.push(r);
    }
    const out = rows.filter((r) => kinds.includes(r.type));
    if (out.some((r) => r.connect.startsWith("ssh ") && r.connect.endsWith(SUFFIX)) && !sshConfigured()) notes.push(`'ssh <name>${SUFFIX}' needs a one-time setup: vyomi-tunnel config`);
    if (json) { console.log(JSON.stringify({ schema: 1, rows: out, notes }, null, 2)); return out.length ? 0 : 1; }
    const w = [9, 22, 10, 22]; const line = (r) => [r.where, r.name, r.type, r.address].map((c, i) => String(c).padEnd(w[i])).join(" ") + " " + r.connect;
    if (out.length) { console.log(line({ where: "WHERE", name: "NAME", type: "TYPE", address: "ADDRESS", connect: "CONNECT" })); for (const r of out) console.log(line(r)); }
    else console.log(want && want !== "all" ? `No ${want} targets right now.` : "Nothing reachable right now.");
    for (const n of notes) console.log(`\n! ${n}`);
    return out.length ? 0 : 1;
  }
  if (cmd === "connect") {
    const vm = vmName(rest[0]); if (!vm) { console.error("usage: vyomi-tunnel connect <vm>[.vyomi] [port]"); return 2; }
    const { relay, token } = load();
    return connect(vm, { port: Number(rest[1] || 22), relay, token, WS });
  }
  if (cmd === "forward") {
    const pos = rest.filter((x) => !x.startsWith("--"));
    const m = /^(\d{1,5}):(\d{1,5})$/.exec(pos[1] || "");
    if (!pos[0] || !m) { console.error("usage: vyomi-tunnel forward <target> <local>:<remote> [--allow-privileged]\n  e.g. vyomi-tunnel forward vyomi-k3s-<id> 6443:6443   (then kubectl --server https://127.0.0.1:6443)"); return 2; }
    const { relay, token } = load();
    const f = await forward(vmName(pos[0]), { local: Number(m[1]), remote: Number(m[2]), relay, token, WS, allowPrivileged: rest.includes("--allow-privileged") });
    if (f.port) console.error(`forwarding 127.0.0.1:${f.port} -> ${vmName(pos[0])}:${m[2]} (Ctrl-C to stop)`);
    for (const sig of ["SIGINT", "SIGTERM"]) process.on(sig, () => f.close());
    return f.done;
  }
  if (cmd === "relay-login") {                                        // legacy: Vyomi portal token for the old relay path
    const i = rest.indexOf("--token");
    if (i >= 0) { const { relay } = load(); save({ relay: rest[rest.indexOf("--relay") + 1] || relay, token: rest[i + 1] }); console.log("Saved."); return 0; }
    try { await login({ portal: process.env.VYOMI_PORTAL_URL || DEFAULT_PORTAL }); console.log("Signed in."); } catch (e) { console.error("vyomi-tunnel login: " + e.message); return 1; }
    const r = await configureSsh({ ask: (q) => new Promise((ok) => { const rl = readline.createInterface({ input: process.stdin, output: process.stdout }); rl.question(q, (a) => { rl.close(); ok(a); }); }) });
    console.log(r.changed ? `Added to ${r.file}. Try: ssh <vm>${SUFFIX}` : r.declined ? `Skipped. Add this line to ${r.file} yourself: ${r.include}` : "SSH config already set up.");
    return 0;
  }
  if (cmd === "config") {
    if (rest.includes("--remove")) { removeSshConfig(); console.log("Removed."); return 0; }
    const r = await configureSsh({ yes: rest.includes("--yes") || rest.includes("-y"), ask: (q) => new Promise((ok) => { const rl = readline.createInterface({ input: process.stdin, output: process.stdout }); rl.question(q, (a) => { rl.close(); ok(a); }); }) });
    console.log(r.changed ? `Added to ${r.file}.` : r.declined ? `Skipped. Add this line to ${r.file}: ${r.include}` : "Already set up.");
    return 0;
  }
  if (cmd === "status") {
    const { relay, token } = load(); const end = tokenEnd(token);
    console.log(token ? `signed in; relay ${relay}; session ${Number.isFinite(end) ? (Date.now() < end * 1000 ? "ends " + new Date(end * 1000).toISOString() : "ENDED") : "unknown"}` : "not signed in");
    return 0;
  }
  if (cmd === "keep") {                       // hold an ssh session to the Codespace host and write to it, to renew GitHub's idle timer
    const opt = (n, d) => { const i = rest.indexOf(n); return i >= 0 ? rest[i + 1] : d; };
    const { token } = load(); if (!token) { console.error("vyomi-tunnel: not signed in. Run `vyomi-tunnel login`."); return 2; }
    const end = tokenEnd(token);
    const k = keep({ user: opt("--user", "vscode"), key: opt("--key"), proxy: opt("--proxy", "vyomi-tunnel connect codespace"),
                     intervalMs: Number(opt("--interval", 240)) * 1000, sessionEndMs: Number.isFinite(end) ? end * 1000 : Infinity,
                     onStatus: (s) => { if (s.state === "stopped") console.log(`keeper stopped: ${s.reason}`); }, log: (m) => console.error(m) });
    for (const sig of ["SIGINT", "SIGTERM"]) process.on(sig, () => k.stop());
    const s = await k.done; return s.reason === "too many failed connects" ? 1 : 0;
  }
  console.error(`vyomi-tunnel: unknown command "${cmd}". Run \`vyomi-tunnel help\`.`); return 2;
}
