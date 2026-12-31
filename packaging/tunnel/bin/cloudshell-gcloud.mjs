// cloudshell-gcloud.mjs — lets the Vyomi page connect a user's own Google Cloud Shell through their LOCAL gcloud, with no paste:
//   1. is gcloud installed?   (status)            -> offer the official install for this platform (install)
//   2. is it signed in?       (status)            -> `gcloud auth login <account>` in the user's browser (login)
//   3. run the agent in Cloud Shell                -> `gcloud cloud-shell ssh --command=<fixed command>` (connect)
// A gcloud configured for the local simulator may have auth/disable_credentials=true (Cloud Shell then answers CREDENTIALS_MISSING), so every call forces it off via env.
// Vyomi never sees a Google token: the grant is the user's own gcloud login. Only these three fixed actions exist; nothing the page sends is ever
// run as a shell command (the only inputs are a pairing code, validated to [A-Za-z0-9]{6,16}, and a portal address that must be on the allow-list).
import { spawn, execFile, execFileSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync } from "node:fs";
import { homedir, platform } from "node:os";
import { join } from "node:path";

const IS_WIN = platform() === "win32";
const JOB_TTL_MS = 30 * 60 * 1000, LOG_LINES = 60;
// Portals whose pairing command may be run: Vyomi's own, plus any listed in VYOMI_TUNNEL_CS_PORTALS (comma-separated origins, for a self-hosted or test portal).
const EXTRA_PORTALS = () => (process.env.VYOMI_TUNNEL_CS_PORTALS || "").split(",").map((s) => s.trim().replace(/\/$/, "")).filter(Boolean);
export function portalAllowed(portal) {
  let u; try { u = new URL(String(portal)); } catch { return false; }
  const origin = u.origin;
  if (u.protocol === "https:" && (u.hostname === "vyomi.cloud" || u.hostname.endsWith(".vyomi.cloud")) && !u.port) return true;
  return EXTRA_PORTALS().includes(origin);
}
export const codeOk = (c) => /^[A-Za-z0-9]{6,16}$/.test(String(c || ""));

const candidates = () => IS_WIN
  ? [join(process.env.LOCALAPPDATA || "", "Google", "Cloud SDK", "google-cloud-sdk", "bin", "gcloud.cmd"), "C:\\Program Files (x86)\\Google\\Cloud SDK\\google-cloud-sdk\\bin\\gcloud.cmd"]
  : ["/opt/homebrew/bin/gcloud", "/usr/local/bin/gcloud", "/usr/bin/gcloud", "/snap/bin/gcloud", join(homedir(), "google-cloud-sdk", "bin", "gcloud")];

function run(bin, args, { timeout = 15000 } = {}) {
  return new Promise((resolve) => {
    execFile(bin, args, { timeout, windowsHide: true, env: { ...process.env, CLOUDSDK_CORE_DISABLE_PROMPTS: "1", CLOUDSDK_AUTH_DISABLE_CREDENTIALS: "false" } }, (err, stdout, stderr) => resolve({ ok: !err, stdout: String(stdout || ""), stderr: String(stderr || ""), code: err && err.code }));
  });
}
async function which(cmd) {
  const r = await run(IS_WIN ? "where" : "which", [cmd], { timeout: 4000 });
  return r.ok ? r.stdout.split(/\r?\n/)[0].trim() : "";
}
export async function findGcloud() {
  if (process.env.VYOMI_GCLOUD_BIN) return existsSync(process.env.VYOMI_GCLOUD_BIN) ? process.env.VYOMI_GCLOUD_BIN : "";   // tests / unusual installs: only this path counts
  const onPath = await which("gcloud");
  if (onPath) return onPath;
  return candidates().find((p) => p && existsSync(p)) || "";
}

/** How we would install gcloud here: the official route for the platform, or "manual" with the page to follow. Never uses sudo. */
export async function installPlan() {
  if (process.platform === "darwin" && (await which("brew"))) return { method: "brew", label: "Install with Homebrew", command: "brew install --cask gcloud-cli" };
  if (IS_WIN && (await which("winget"))) return { method: "winget", label: "Install with winget", command: "winget install --id Google.CloudSDK -e" };
  if (!IS_WIN) return { method: "script", label: "Install with Google's installer", command: "curl -fsSL https://sdk.cloud.google.com | bash -s -- --disable-prompts" };
  return { method: "manual", label: "Open the install page", command: "", url: "https://cloud.google.com/sdk/docs/install" };
}

const jobs = new Map();       // id -> {id, kind, state: running|done|failed, log: [], code, startedAt, child}
let seq = 0;
const reap = () => { const now = Date.now(); for (const [k, j] of jobs) if (j.state !== "running" && now - j.startedAt > JOB_TTL_MS) jobs.delete(k); };
function start(kind, bin, args, opts = {}) {
  reap();
  for (const j of jobs.values()) if (j.kind === kind && j.state === "running") return j;           // one of each at a time
  const job = { id: `${kind}-${++seq}`, kind, state: "running", log: [], code: null, startedAt: Date.now(), child: null };
  jobs.set(job.id, job);
  const push = (buf) => { for (const l of String(buf).split(/\r?\n/)) if (l.trim()) { job.log.push(l.slice(0, 300)); if (job.log.length > LOG_LINES) job.log.shift(); } };
  let child;
  try {
    child = spawn(bin, args, { stdio: ["ignore", "pipe", "pipe"], windowsHide: true, shell: false, env: { ...process.env, CLOUDSDK_CORE_DISABLE_PROMPTS: "1", CLOUDSDK_AUTH_DISABLE_CREDENTIALS: "false", ...(opts.env || {}) } });
  } catch (e) { job.state = "failed"; push(String(e.message)); return job; }
  job.child = child;
  child.stdout.on("data", push); child.stderr.on("data", push);
  child.on("error", (e) => { job.state = "failed"; push(String(e.message)); });
  // (the connect agent reports a refused code with exit 0, hence the log check)
  child.on("close", (code) => { job.code = code; if (job.state === "running") job.state = code === 0 && !(job.kind === "connect" && job.log.some((l) => /not accepted|could not (link|reach)/i.test(l))) ? "done" : "failed"; job.child = null; });
  if (opts.timeoutMs) setTimeout(() => { if (job.child) { push("timed out"); try { job.child.kill("SIGTERM"); } catch { /* */ } } }, opts.timeoutMs).unref();
  return job;
}
export const jobView = (j) => j && { id: j.id, kind: j.kind, state: j.state, code: j.code, log: j.log.slice(-12) };
export const getJob = (id) => jobs.get(String(id || ""));

export async function status() {
  const bin = await findGcloud();
  const plan = await installPlan();
  const out = { installed: !!bin, path: bin || "", account: "", accounts: [], platform: process.platform, install: plan, jobs: [...jobs.values()].map(jobView) };
  if (!bin) return out;
  const r = await run(bin, ["auth", "list", "--format=json"], { timeout: 20000 });
  if (r.ok) {
    try { const l = JSON.parse(r.stdout || "[]"); out.accounts = l.map((a) => a.account).filter(Boolean); out.account = (l.find((a) => a.status === "ACTIVE") || {}).account || ""; } catch { /* */ }
  }
  return out;
}

export async function install() {
  if (await findGcloud()) return { ok: true, already: true };
  const plan = await installPlan();
  if (plan.method === "manual") return { ok: false, error: "manual_install", url: plan.url };
  const sh = plan.method === "script" ? ["bash", ["-c", plan.command]] : plan.method === "brew" ? ["brew", ["install", "--cask", "gcloud-cli"]] : ["winget", ["install", "--id", "Google.CloudSDK", "-e", "--accept-source-agreements", "--accept-package-agreements"]];
  return { ok: true, job: jobView(start("install", sh[0], sh[1], { timeoutMs: 20 * 60 * 1000 })) };
}

export async function login(account) {
  const bin = await findGcloud();
  if (!bin) return { ok: false, error: "gcloud_not_installed" };
  const hint = /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(String(account || "")) ? [String(account)] : [];       // pre-selects the Vyomi Google account in Google's own sign-in page
  return { ok: true, job: jobView(start("login", bin, ["auth", "login", ...hint], { timeoutMs: 10 * 60 * 1000 })) };
}

export async function connect({ portal, code }) {
  if (!codeOk(code)) return { ok: false, error: "bad_code" };
  if (!portalAllowed(portal)) return { ok: false, error: "portal_not_allowed" };
  const bin = await findGcloud();
  if (!bin) return { ok: false, error: "gcloud_not_installed" };
  const base = new URL(portal).origin;
  // The fixed command: fetch the agent from the allow-listed portal and start it (it forks to the background and returns).
  const command = `curl -fsSL ${base}/compute/cloudshell.py | python3 - ${code}`;
  return { ok: true, job: jobView(start("connect", bin, ["cloud-shell", "ssh", "--authorize-session", "--quiet", `--command=${command}`], { timeoutMs: 6 * 60 * 1000 })) };
}

// ── Plain `ssh <container>.cs.vyomi` into a Cloud Shell instance (same shape as the Mesh `ssh <vm>.vyomi`) ─────────────────────────────
// ~/.vyomi/ssh_config sends it to `vyomi-tunnel connect <container>.cs.vyomi` (ProxyCommand), which runs, through the user's own gcloud,
// `docker exec -i <container> sshd -i` in their Cloud Shell and pipes ssh over it. The public half of our own key is added to the container
// each time; the container name is validated, so nothing from the ssh host name reaches a shell unchecked.
export const CS_SUFFIX = ".cs.vyomi";
export const CS_KEY = join(process.env.VYOMI_HOME || join(homedir(), ".vyomi"), "cloudshell-key");
const CS_HOST_RE = /^(vcs-[a-z0-9]{6}-[A-Za-z0-9][A-Za-z0-9._-]{0,60})\.cs\.vyomi$/;
export const csContainer = (host) => { const m = CS_HOST_RE.exec(String(host || "")); return m ? m[1] : ""; };
export function ensureKey() {
  if (!existsSync(CS_KEY)) {
    mkdirSync(join(CS_KEY, ".."), { recursive: true, mode: 0o700 });
    execFileSync("ssh-keygen", ["-q", "-t", "ed25519", "-N", "", "-C", "vyomi-cloudshell", "-f", CS_KEY], { stdio: "ignore" });
  }
  const pub = readFileSync(CS_KEY + ".pub", "utf8").trim().split(/\s+/).slice(0, 2).join(" ");
  if (!/^ssh-ed25519 [A-Za-z0-9+/=]+$/.test(pub)) throw new Error("bad cloudshell key");
  return pub;
}
export function setupCommand(container, pub) {
  const q = (x) => `'${x}'`;
  return [
    `command -v sshd >/dev/null || (apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq openssh-server) >/dev/null 2>&1`,
    `id ubuntu >/dev/null 2>&1 || useradd -m -s /bin/bash ubuntu >/dev/null 2>&1`,
    `install -d -m700 -o ubuntu -g ubuntu /home/ubuntu/.ssh`,
    `grep -qF ${q(pub)} /home/ubuntu/.ssh/authorized_keys 2>/dev/null || echo ${q(pub)} >> /home/ubuntu/.ssh/authorized_keys`,
    `chown ubuntu:ubuntu /home/ubuntu/.ssh/authorized_keys; chmod 600 /home/ubuntu/.ssh/authorized_keys`,
    `mkdir -p /run/sshd; chown root:root /run/sshd; chmod 755 /run/sshd; ssh-keygen -A >/dev/null 2>&1`,
    `exec /usr/sbin/sshd -i -e`,
  ].join("; ");
}
/** ProxyCommand body: bridges this process's stdin/stdout to sshd inside the container; resolves with gcloud's exit code. */
export async function bridge(host) {
  const container = csContainer(host);
  if (!container) { console.error("vyomi-tunnel: not a Cloud Shell instance name (expected vcs-xxxxxx-<id>.cs.vyomi)"); return 2; }
  const bin = await findGcloud();
  if (!bin) { console.error("vyomi-tunnel: gcloud is not installed; open the Cloud Shell tab in Nano to install it."); return 1; }
  const inner = `docker exec -u root -i ${container} sh -c ${JSON.stringify(setupCommand(container, ensureKey()))}`;
  return new Promise((resolve) => {
    const c = spawn(bin, ["cloud-shell", "ssh", "--authorize-session", "--quiet", "--ssh-flag=-T", `--command=${inner}`],
      { stdio: "inherit", windowsHide: true, env: { ...process.env, CLOUDSDK_CORE_DISABLE_PROMPTS: "1", CLOUDSDK_AUTH_DISABLE_CREDENTIALS: "false" } });
    c.on("error", (e) => { console.error("vyomi-tunnel: " + e.message); resolve(1); });
    c.on("close", (code) => resolve(code == null ? 1 : code));
  });
}
