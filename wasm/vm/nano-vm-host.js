/* Vyomi Nano — page-side host for in-browser VMs (EC2 / Compute Engine / Azure VMs).
 *
 * One backend for all three clouds: every instance record in the stores (EC2
 * instance, GCE instance, ARM virtualMachine) gets a real v86 VM, run by a
 * SharedWorker named "vm-<id>" (./vm-worker.js). Only the cloud-specific bits
 * differ: the login user (ec2-user|ubuntu / the GCE ssh-keys user / the Azure
 * adminUsername), the ids and the API paths.
 *
 *   console page (Pyodide stores) ──reconcile──▶ SharedWorker vm-<id> (v86)
 *                                                  └─WS─▶ vyomi-tunnel ◀─ssh─ laptop
 *
 * Feature flag: localStorage nano_vm_compute = "1" (or ?nano_vm=1 once). Off by
 * default: nothing here loads the engine (2 MB) or the image (21 MB) until the
 * flag is on AND an instance exists. With the flag off the Connect endpoints keep
 * answering 409 NoRuntime, exactly as before.
 *
 * API (window.NanoVM):
 *   init({listDesired, annotate})  console pages: reconcile against the stores
 *   resume()                       any Nano page: keep known running VMs alive
 *   kick()                         reconcile soon (after a compute mutation)
 *   handle(cloud, op, params)      SW tuples [cloud, "_vm", op, {ref, body}]
 */
(function () {
  if (window.NanoVM) return;
  const SCRIPT = document.currentScript && document.currentScript.src;
  const VM_BASE = SCRIPT ? new URL("./", SCRIPT).href : new URL("vm/", location.href).href;
  const REG_KEY = "nano_vm_registry", KEY_KEY = "nano_vm_account_key";

  try { if (/[?&]nano_vm=1\b/.test(location.search)) localStorage.setItem("nano_vm_compute", "1"); } catch (_) {}
  const enabled = () => { try { return localStorage.getItem("nano_vm_compute") === "1"; } catch (_) { return false; } };
  const relayBase = () => { try { return (localStorage.getItem("nano_local_ext") || "http://127.0.0.1:8090").replace(/\/$/, ""); } catch (_) { return "http://127.0.0.1:8090"; } };

  // images.json: what each bootable image is (kept in step with core/compute_sizes.py NANO_CATALOG); loaded once, used for honest Connect text.
  const FALLBACK_IMG = { alpine: { label: "Alpine Linux 3.21 (i386)", kind: "agent", summary: "Alpine Linux 3.21, 32-bit x86: Python 3, pip, apk, git", min_mem_mb: 0 } };
  let imagesInfo = FALLBACK_IMG;
  fetch(VM_BASE + "images.json", { cache: "no-cache" }).then((r) => r.json()).then((j) => { if (j && j.images) imagesInfo = j.images; }).catch(() => {});
  const imgOf = (it) => imagesInfo[(it && it.image) || "alpine"] || imagesInfo.alpine || FALLBACK_IMG.alpine;
  const vmId = (cloud, ref) => cloud === "aws" ? String(ref) : (cloud === "gcp" ? "gce-" : "az-") + ref;
  const readReg = () => { try { return JSON.parse(localStorage.getItem(REG_KEY) || "{}"); } catch (_) { return {}; } };
  const writeReg = (r) => { try { localStorage.setItem(REG_KEY, JSON.stringify(r)); } catch (_) {} };

  // ── the Nano account SSH key (one per browser profile, like the appliance's shared instance key) ──
  function b64u2bytes(s) { s = s.replace(/-/g, "+").replace(/_/g, "/"); while (s.length % 4) s += "="; return Uint8Array.from(atob(s), (c) => c.charCodeAt(0)); }
  function sshString(bytes) { const o = new Uint8Array(4 + bytes.length); new DataView(o.buffer).setUint32(0, bytes.length); o.set(bytes, 4); return o; }
  function mpint(bytes) { let i = 0; while (i < bytes.length - 1 && bytes[i] === 0) i++; bytes = bytes.slice(i); if (bytes[0] & 0x80) { const p = new Uint8Array(bytes.length + 1); p.set(bytes, 1); bytes = p; } return sshString(bytes); }
  function concat(...a) { const n = a.reduce((s, x) => s + x.length, 0), o = new Uint8Array(n); let k = 0; for (const x of a) { o.set(x, k); k += x.length; } return o; }
  function b64(bytes) { let s = ""; for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000)); return btoa(s); }
  let keyPromise = null;
  function accountKey() {
    if (keyPromise) return keyPromise;
    const make = async () => {
      try { const k = JSON.parse(localStorage.getItem(KEY_KEY) || "null"); if (k && k.pub && k.pem) return k; } catch (_) {}
      const kp = await crypto.subtle.generateKey({ name: "RSASSA-PKCS1-v1_5", modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" }, true, ["sign", "verify"]);
      const jwk = await crypto.subtle.exportKey("jwk", kp.publicKey);
      const blob = concat(sshString(new TextEncoder().encode("ssh-rsa")), mpint(b64u2bytes(jwk.e)), mpint(b64u2bytes(jwk.n)));
      const pkcs8 = new Uint8Array(await crypto.subtle.exportKey("pkcs8", kp.privateKey));
      const pem = "-----BEGIN PRIVATE KEY-----\n" + b64(pkcs8).replace(/(.{64})/g, "$1\n").replace(/\n$/, "") + "\n-----END PRIVATE KEY-----\n";
      const k = { pub: "ssh-rsa " + b64(blob) + " vyomi-nano", pem, created: new Date().toISOString() };
      try { localStorage.setItem(KEY_KEY, JSON.stringify(k)); } catch (_) {}
      return k;
    };
    keyPromise = (navigator.locks ? navigator.locks.request("nano-vm-account-key", make) : make());
    return keyPromise;
  }

  // ── SharedWorker handles ────────────────────────────────────────────────
  const handles = new Map();   // vm id -> {port, status, waits}
  let ridSeq = 0;
  function attach(id) {
    let h = handles.get(id);
    if (h) return h;
    // extendedLifetime (Chrome 13x+): the VM worker outlives the page while you navigate
    // between consoles; elsewhere it restarts from its last checkpoint (vm-worker.js).
    const w = isRemote(id) ? { port: csPort(id) } : new SharedWorker(VM_BASE + "vm-worker.js", { name: "vm-" + id, extendedLifetime: true });
    h = { port: w.port, status: null, waits: new Map() };
    w.port.onmessage = (e) => {
      const m = e.data || {};
      if (m.rid && h.waits.has(m.rid)) { const r = h.waits.get(m.rid); h.waits.delete(m.rid); r(m); }
      if (m.type === "vm-status" || (m.rid && m.state)) { h.status = { ...m }; onStatus(id, h.status); }
      if (m.type === "serial-out") { noteSerial(id, m.data); for (const f of serialSubs) { try { f(id, m.data); } catch (_) {} } }
    };
    w.port.start();
    handles.set(id, h);
    addEventListener("pagehide", () => { try { w.port.postMessage({ type: "bye" }); } catch (_) {} });
    return h;
  }
  function call(id, msg, timeoutMs = 300000) {
    const h = attach(id), rid = "p" + (++ridSeq);
    return new Promise((resolve) => {
      const t = setTimeout(() => { h.waits.delete(rid); resolve({ ok: false, error: "timeout", state: h.status && h.status.state }); }, timeoutMs);
      h.waits.set(rid, (m) => { clearTimeout(t); resolve(m); });
      h.port.postMessage({ ...msg, rid });
    });
  }
  const serialSubs = new Set();

  // ── guest agent (Compute Engine only) ───────────────────────────────────
  // What the GCE guest agent does, done from the page: (1) keep a bounded tail of the VM's real ttyS0 output and report it, so
  // instances.getSerialPortOutput returns the VM's actual console text; (2) once the VM is running, read os-release / uname /
  // /proc over the same serial shell and report it, so osInfo + getGuestAttributes answer from the live guest. Both reports
  // ride the existing Annotate path (rec.update) into the instance record; private `_`-keys are not part of the instance JSON.
  // The probe types one line into the VM shell (visible if the xterm panel is open). Not available for EC2/Azure VMs.
  const SERIAL_KEEP = 32768;
  const tails = new Map();      // id -> {text, base}
  const flushT = new Map();
  function noteSerial(id, data) {
    if (typeof data !== "string") return;
    let t = tails.get(id); if (!t) { t = { text: "", base: 0 }; tails.set(id, t); }
    t.text += data;
    if (t.text.length > SERIAL_KEEP) { const cut = t.text.length - SERIAL_KEEP; t.text = t.text.slice(cut); t.base += cut; }
    if (flushT.has(id)) return;
    flushT.set(id, setTimeout(() => { flushT.delete(id); reportGuest(id, {}); }, 4000));
  }
  function reportGuest(id, extra) {
    const it = readReg()[id], t = tails.get(id);
    if (!it || it.cloud !== "gcp" || !annotateFn || !t) return;
    try { annotateFn(it.cloud, it.ref, { _serial: t.text, _serialBase: t.base, ...extra }); } catch (_) {}
  }
  const PROBE = "echo VYGA-$((1+1))-B; . /etc/os-release 2>/dev/null; echo \"PN=$PRETTY_NAME\"; echo \"ID=$ID\"; echo \"VER=$VERSION_ID\"; " +
    "echo \"HN=$(hostname)\"; echo \"KR=$(uname -sr)\"; echo \"AR=$(uname -m)\"; echo \"UP=$(cut -d' ' -f1 /proc/uptime)\"; " +
    "echo \"MEM=$(grep MemTotal /proc/meminfo | tr -s ' ' | cut -d' ' -f2)\"; echo VYGA-$((1+1))-E\r";
  const probed = new Map();     // id -> {tries, done}
  const lastTyped = new Map();   // id -> ms of the last keystroke the user (or a test) sent: the probe never types over a user
  function probeGuest(id) {
    const it = readReg()[id]; if (!it || it.cloud !== "gcp") return Promise.resolve(false);
    if (Date.now() - (lastTyped.get(id) || 0) < 4000) return Promise.resolve(false);   // user is typing: retry later (maybeProbe retries)
    const h = attach(id);
    return new Promise((resolve) => {
      let buf = "";
      const off = onSerial((sid, d) => {
        if (sid !== id || typeof d !== "string") return;
        buf += d;
        const m = /VYGA-2-B\r?\n([\s\S]*?)VYGA-2-E/.exec(buf);
        if (!m) return;
        off(); clearTimeout(to);
        const kv = {}; m[1].split(/\r?\n/).forEach((l) => { const i = l.indexOf("="); if (i > 0) kv[l.slice(0, i).trim()] = l.slice(i + 1).trim(); });
        const guest = { prettyName: kv.PN || "", id: kv.ID || "", version: kv.VER || "", hostname: kv.HN || "", kernel: kv.KR || "", architecture: kv.AR || "",
                        uptimeSeconds: parseFloat(kv.UP) || null, memoryKb: parseInt(kv.MEM, 10) || null, reportedAt: new Date().toISOString() };
        reportGuest(id, { _guest: guest }); resolve(true);
      });
      const to = setTimeout(() => { off(); resolve(false); }, 15000);
      h.port.postMessage({ type: "serial-in", data: PROBE });
    });
  }
  function maybeProbe(id, st) {
    if (st.state !== "running") { probed.delete(id); return; }
    const p = probed.get(id) || { tries: 0, done: false };
    probed.set(id, p);
    if (p.done || p.busy || p.tries >= 4) return;
    p.busy = true;
    setTimeout(async () => { p.tries++; p.done = await probeGuest(id); p.busy = false; if (!p.done) setTimeout(() => maybeProbe(id, { state: "running" }), 10000); }, p.tries ? 1000 : 6000);
  }

  // Runtime facts → the instance record (grid / describe show launch status + ssh port).
  let annotateFn = null, terminateFn = null;
  const lastAnn = new Map();
  const lastState = new Map();
  let powerT = null;
  function onStatus(id, st) {
    // Power transition (booting -> running ...): tell the open console to repaint its state badge in place.
    if (lastState.get(id) !== st.state) {
      lastState.set(id, st.state);
      clearTimeout(powerT);
      powerT = setTimeout(() => { try { window.dispatchEvent(new CustomEvent("nano-vm-power", { detail: { id, state: st.state } })); } catch (_) {} }, 400);
    }
    const reg = readReg(), it = reg[id];
    if (!it || !annotateFn) return;
    if (it.cloud === "gcp") maybeProbe(id, st);
    const ann = { launch_status: st.state === "running" ? "ready" : st.state, nano_vm: { engine: isRemote(id) ? "docker (Google Cloud Shell)" : "v86", state: st.state, host_port: st.host_port || null, image: st.image } };
    if (st.state === "running" && st.host_port) ann.ssh_command = sshCommand(it, st.host_port);
    const sig = JSON.stringify(ann);
    if (lastAnn.get(id) === sig) return;
    lastAnn.set(id, sig);
    try { annotateFn(it.cloud, it.ref, ann); } catch (_) {}
  }
  const keyFile = (it) => `~/.ssh/vyomi-${it.ref}.pem`;
  const sshCommand = (it, port) => `ssh -i ${keyFile(it)} -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -p ${port} ${it.user}@127.0.0.1`;

  async function launch(it) {
    const k = await accountKey();
    const keys = [k.pub, ...(it.keys || [])].join("\n");
    return call(it.id, { type: "launch", id: it.id, cloud: it.cloud, user: it.user, pubkey: keys, hostname: it.name || it.ref,
                         mem_mb: it.mem_mb || 512, relay: relayBase(), image: it.image || "" });
  }

  // ── reconcile: stores → VMs ─────────────────────────────────────────────
  let listDesired = null, recTimer = null, reconciling = null;
  const missing = new Map();
  async function reconcile() {
    if (!enabled() || !listDesired) return;
    if (reconciling) return reconciling;
    reconciling = (async () => {
      let items;
      try { items = await listDesired(); } catch (_) { return; }
      if (!Array.isArray(items)) return;
      const reg = readReg(), seen = new Set();
      for (const it of items) {
        seen.add(it.id); missing.delete(it.id);
        if (it.image === "cloudshell" && csGone.has(it.id)) { seen.add(it.id); continue; }       // already terminated by the session cleanup (its record may take a moment to go)
        if (it.image === "cloudshell") { remoteIds.add(it.id); if (!reg[it.id]) csMarkFresh(it.id); }     // first time this instance is seen = the user just launched it
        const prev = reg[it.id] || {};
        reg[it.id] = { ...prev, ...it };
        if (it.desired === "terminate") { await call(it.id, { type: "terminate" }, 60000); delete reg[it.id]; handles.delete(it.id); continue; }
        const st = (handles.get(it.id) || {}).status || (await call(it.id, { type: "status" }, 10000));
        const s = st && st.state;
        if (it.desired === "run" && !["running", "booting"].includes(s)) {
          if (s === "stopped" || s === "stopping") call(it.id, { type: "start" });
          else launch(reg[it.id]);
        } else if (it.desired === "stop" && ["running", "booting"].includes(s)) {
          call(it.id, { type: "stop" });
        }
      }
      // An instance whose record is gone (deleted/terminated) — after two looks, so a
      // store that has not caught up with another context yet never kills a live VM.
      for (const id of Object.keys(reg)) {
        if (seen.has(id)) continue;
        const n = (missing.get(id) || 0) + 1; missing.set(id, n);
        if (n >= 2) { await call(id, { type: "terminate" }, 60000); delete reg[id]; handles.delete(id); missing.delete(id); }
      }
      writeReg(reg);
    })().finally(() => { reconciling = null; });
    return reconciling;
  }
  let loop = null;
  function kick() {
    if (!enabled()) return;
    if (!loop && listDesired) loop = setInterval(reconcile, 5000);   // the flag may have been turned on after init (no reload)
    clearTimeout(recTimer);
    recTimer = setTimeout(async () => { await reconcile(); setTimeout(reconcile, 1500); }, 50);
  }

  // Any Nano page: re-attach to the VMs that should be running, so they survive
  // moving between consoles (and come back from saved state after a browser restart).
  function resume() {
    if (!enabled()) return;
    const reg = readReg();
    for (const it of Object.values(reg)) {
      if (it.desired !== "run") continue;
      call(it.id, { type: "status" }, 10000).then((st) => {
        if (st && st.state === "stopped") call(it.id, { type: "start" });
        else if (!st || !["running", "booting"].includes(st.state)) launch(it);
      });
    }
  }

  // ── Google Cloud Shell compute (image "cloudshell") ─────────────────────────────────────────────────────────────
  // For a user who signed in with Google, an instance launched with the Google Cloud Shell image is a Docker container in the user's OWN
  // Cloud Shell, not a v86 VM. csPort() stands in for the VM SharedWorker port and speaks the same messages (launch / status / start / stop /
  // terminate / exec / serial-in -> vm-status / serial-out), so the terminal, power badges and Connect panel work unchanged. It talks to the
  // portal (app/cloudshell_compute.py): create a session, the user pastes the pairing command in Cloud Shell, the agent there dials out, we
  // start a container and long-poll its terminal. Portal calls are same-origin absolute /api paths (outside the Nano service-worker scope).
  const CS_KEY = "nano_cs_session";
  const remoteIds = new Set(), csGone = new Set();
  const isRemote = (id) => remoteIds.has(id) || ((readReg()[id] || {}).image === "cloudshell");
  const csLoad = () => { try { return JSON.parse(localStorage.getItem(CS_KEY) || "null"); } catch (_) { return null; } };
  const csSave = (s) => { try { if (s) localStorage.setItem(CS_KEY, JSON.stringify(s)); else localStorage.removeItem(CS_KEY); } catch (_) {} };
  const csUi = { waiting: false };      // true while the user still has to paste the pairing command (Connect panel shows it)
  const csSleep = (ms) => new Promise((r) => setTimeout(r, ms));
  async function csJson(method, path, body, secret, timeoutMs) {
    const ac = new AbortController(), t = setTimeout(() => ac.abort(), timeoutMs || 30000);
    try {
      const r = await fetch(path, { method, credentials: "include", signal: ac.signal, cache: "no-store",
        headers: { ...(body ? { "content-type": "application/json" } : {}), ...(secret ? { "x-tab-secret": secret } : {}) }, body: body ? JSON.stringify(body) : undefined });
      let j = null; try { j = await r.json(); } catch (_) {}
      return { ok: r.ok, status: r.status, json: j };
    } catch (e) { return { ok: false, status: 0, json: { detail: String(e && e.message || e) } }; } finally { clearTimeout(t); }
  }
  const csErr = (r) => { const d = r.json && r.json.detail; return typeof d === "string" ? d : r.status ? "HTTP " + r.status : "the portal is not reachable"; };
  /** The live Cloud Shell session of this browser ({sid, tab_secret, code, pairing_command, shell_url, ...state}); create one when `create`. */
  async function csSession(create) {
    let s = csLoad();
    if (s) {
      const r = await csJson("GET", `/api/compute/cloudshell/sessions/${s.sid}`, null, s.tab_secret);
      if (r.ok && (r.json.state === "created" || r.json.state === "paired")) return { ...s, ...r.json };
      if (r.status !== 0) csSave(null);                 // gone / ended / expired (a network error keeps it for the next try)
      else throw new Error(csErr(r));
    }
    if (!create) return null;
    const r = await csJson("POST", "/api/compute/cloudshell/sessions", {});
    if (!r.ok) throw new Error(csErr(r));
    s = { sid: r.json.sid, tab_secret: r.json.tab_secret, code: r.json.code, pairing_command: r.json.pairing_command, shell_url: r.json.shell_url, expires_at: r.json.expires_at };
    csSave(s);
    return { ...s, state: "created", paired: false, instances: {} };
  }
  const csInstId = (it) => { let s = String(it.ref || it.id || "").replace(/[^A-Za-z0-9._-]/g, "-").replace(/^[^A-Za-z0-9]+/, ""); return (s || "vm").slice(0, 64); };
  const csBytes = (b64s) => Uint8Array.from(atob(b64s), (c) => c.charCodeAt(0));
  const csB64 = (str) => { const u = new TextEncoder().encode(str); let s = ""; for (let i = 0; i < u.length; i += 0x2000) s += String.fromCharCode(...u.subarray(i, i + 0x2000)); return btoa(s); };

  function csPort(id) {
    const port = { onmessage: null, start() {}, postMessage(m) { handle(m || {}); } };
    const st = { state: "pending", detail: "", it: null, running: false, stopped: false, gen: 0 };
    const dec = new TextDecoder();
    const listeners = new Set();
    const emit = (m) => { try { port.onmessage && port.onmessage({ data: m }); } catch (_) {} };
    const status = () => ({ id, state: st.state, detail: st.detail, image: "cloudshell", image_key: "cloudshell", host_port: null });
    const setState = (s, d) => { st.state = s; if (d !== undefined) st.detail = d; emit({ type: "vm-status", ...status() }); };
    const reply = (m, extra) => emit({ rid: m.rid, ok: true, ...status(), ...(extra || {}) });
    const fail = (m, error) => emit({ rid: m.rid, ok: false, error, ...status() });
    const sess = () => csLoad();
    const iid = () => csInstId(st.it || { ref: id });
    async function pump(gen) {
      let cursor = 0;
      while (st.gen === gen && st.state === "running") {
        const s = sess(); if (!s) return;
        const r = await csJson("GET", `/api/compute/cloudshell/sessions/${s.sid}/instances/${iid()}/stdout?cursor=${cursor}&wait=20`, null, s.tab_secret, 35000);
        if (st.gen !== gen) return;
        if (!r.ok) {
          if (r.status === 404 || r.status === 403) { setState("error", "The Cloud Shell session ended."); return; }
          await csSleep(2000); continue;
        }
        cursor = r.json.cursor;
        if (r.json.data) { const text = dec.decode(csBytes(r.json.data), { stream: true }); if (text) { emit({ type: "serial-out", id, data: text }); for (const f of listeners) { try { f(text); } catch (_) {} } } }
        if (r.json.session !== "paired" && r.json.session !== "created") { csUi.linked = false; csSave(null); csTerminateAll(); return; }
        if (r.json.state === "stopped" || r.json.state === "removed") { setState("stopped", ""); return; }
        if (r.json.state === "failed") { setState("error", "The container could not start in Cloud Shell. See the terminal for the reason."); return; }
      }
    }
    async function run() {
      if (st.running) return;
      st.running = true; const gen = ++st.gen;
      try {
        // A Cloud Shell instance cannot outlive its Cloud Shell session: one that is not a launch from the last 15 minutes and has no live session
        // (left over from an earlier session) is terminated instead of waiting forever as "pending".
        if (!(await csSession(false)) && !csIsFresh(id)) { csTerminateAll([id]); return; }
        setState("booting", "Opening your Google Cloud Shell session");
        let s = await csSession(true);
        while (st.gen === gen && !s.paired) {
          if (csGone.has(id)) return;
          if (!csIsFresh(id)) { csUi.waiting = false; csTerminateAll([id]); return; }      // never linked within the pairing window (15 min): terminate it
          csUi.waiting = true; csUi.linked = false;
          setState("booting", "Waiting for you to open Google Cloud Shell and paste the pairing command (shown in the dialog)");
          await csSleep(2000);
          if (csGone.has(id) || st.gen !== gen) return;                      // cancelled while we slept: do not open a new session
          s = (await csSession(false)) || (await csSession(true));
        }
        csUi.waiting = false; csUi.linked = true;
        if (st.gen !== gen) return;
        const mem = Math.min(1024, Math.max(128, Number(st.it && st.it.mem_mb) || 512));
        const cur = (s.instances || {})[iid()];
        let r;
        if (cur && cur.want !== "removed" && cur.state !== "removed" && cur.state !== "failed") r = cur.want === "stopped" ? await csJson("POST", `/api/compute/cloudshell/sessions/${s.sid}/instances/${iid()}/start`, null, s.tab_secret) : { ok: true };
        else r = await csJson("POST", `/api/compute/cloudshell/sessions/${s.sid}/instances`, { iid: iid(), mem_mb: mem, image: "debian" }, s.tab_secret);
        if (!r.ok) { setState("error", csErr(r)); return; }
        setState("booting", "Cloud Shell linked. Starting the container (the first start pulls the Debian image, up to a minute)");
        for (let n = 0; n < 240 && st.gen === gen; n++) {
          const g = await csJson("GET", `/api/compute/cloudshell/sessions/${s.sid}`, null, s.tab_secret);
          const i = g.ok && (g.json.instances || {})[iid()];
          if (i && i.state === "running") { setState("running", ""); pump(gen); return; }
          if (i && i.state === "failed") { setState("error", "The container could not start in Cloud Shell (is Docker available there?)."); return; }
          if (g.ok && g.json.state !== "paired") { setState("error", "The Cloud Shell session ended before the container started."); return; }
          await csSleep(1000);
        }
        if (st.gen === gen) setState("error", "The container did not start in time.");
      } catch (e) { setState("error", String(e && e.message || e)); } finally { csUi.waiting = false; st.running = false; }
    }
    async function act(path, body) { const s = sess(); if (!s) return { ok: false, json: { detail: "no Cloud Shell session" } }; return csJson("POST", `/api/compute/cloudshell/sessions/${s.sid}/instances/${iid()}/${path}`, body, s.tab_secret); }
    async function exec(m) {
      // Runs `command` in the container's shell and reads its output between two markers. The markers are printed from two halves, so the
      // terminal's echo of the typed line never matches them; only the real output does.
      const mk = "VYX" + Math.random().toString(36).slice(2, 10), a = mk.slice(0, 5), b = mk.slice(5);
      const re = new RegExp(mk + "\\r?\\n([\\s\\S]*?)" + mk + ":(\\d+)");
      let buf = "", hit = null;
      const done = new Promise((resolve) => {
        const f = (text) => { buf += text; hit = re.exec(buf); if (hit) { listeners.delete(f); resolve(true); } };
        listeners.add(f);
        setTimeout(() => { listeners.delete(f); resolve(false); }, Math.min(Number(m.timeout_ms) || 12000, 120000));
      });
      // one line only (a multi-line paste is mangled by the terminal's line editor); the command runs in a subshell so `exit` cannot end the terminal
      await act("stdin", { data: csB64(`printf '%s%s\\n' ${a} ${b}; (eval "$(echo ${csB64(String(m.command))} | base64 -d)") 2>&1; printf '%s%s:%s\\n' ${a} ${b} $?\n`) });
      if (!(await done)) return fail(m, "timed out");
      return reply(m, { stdout: hit[1].replace(/\r/g, ""), exit_code: Number(hit[2]) });
    }
    async function handle(m) {
      switch (m.type) {
        case "launch": st.it = { id, ref: (readReg()[id] || {}).ref || id, mem_mb: m.mem_mb }; reply(m); run(); return;
        case "status": reply(m); return;
        case "start": { st.gen++; st.running = false; const r = await act("start"); if (!r.ok && r.status !== 404) { setState("error", csErr(r)); return fail(m, csErr(r)); } run(); reply(m); return; }
        case "stop": { st.gen++; const r = await act("stop"); setState("stopped", r.ok ? "" : csErr(r)); reply(m); return; }
        case "terminate": { st.gen++; await act("remove"); setState("terminated", ""); remoteIds.delete(id); reply(m); return; }
        case "exec": if (st.state !== "running") return fail(m, "instance is not running"); return exec(m);
        case "serial-in": { const s = String(m.data || ""); for (let i = 0; i < s.length; i += 4000) await act("stdin", { data: csB64(s.slice(i, i + 4000)) }); return; }
        case "bye": st.gen++; return;
        default: return;      // anything else: nothing to do
      }
    }
    return port;
  }
  // ── Pairing modal + docked "linked" bar ────────────────────────────────────────────────────────────────────────────
  // While Cloud Shell is not linked, a modal (a plain div, never an iframe: shell.cloud.google.com sends X-Frame-Options: SAMEORIGIN) walks the
  // user through the one paste. "Open Google Cloud Shell" opens a small fixed-size popup (a click is required). Once the agent links, the popup is
  // closed by us (window.close works on a window we opened; the agent runs in the background so nothing is lost) and a small bar stays docked at
  // the bottom of the page. Setting nano_cs_autoclose = "0" keeps the popup open.
  const csWin = { w: null };
  const autoclose = () => { try { return localStorage.getItem("nano_cs_autoclose") !== "0"; } catch (_) { return true; } };
  function csOpenShell(url) {
    const w = 760, hh = 520, l = Math.max(0, (window.screenX || 0) + (window.outerWidth || 1200) - w - 24), t = Math.max(0, (window.screenY || 0) + (window.outerHeight || 800) - hh - 80);
    csWin.w = window.open(url || "https://shell.cloud.google.com/?show=terminal", "vyomi-cloudshell", `popup=yes,width=${w},height=${hh},left=${l},top=${t}`);
    if (!csWin.w) window.open(url || "https://shell.cloud.google.com/?show=terminal", "_blank", "noopener");     // popup blocked: a tab
  }
  /** The Cloud Shell session is over: its containers are gone, so every Cloud Shell instance record is terminated (not left 'pending'). */
  async function csTerminateAll(only) {
    const reg = readReg();
    for (const id of Object.keys(reg)) {
      const it = reg[id];
      if (!it || it.image !== "cloudshell" || it.desired === "terminate" || (only && !only.includes(id))) continue;
      try { if (terminateFn) terminateFn(it.cloud, it.ref); } catch (_) {}
      csGone.add(id); remoteIds.delete(id); delete reg[id];
      const hd = handles.get(id); if (hd) { try { hd.port && hd.port.postMessage({ type: "bye" }); } catch (_) {} handles.delete(id); }
    }
    writeReg(reg);
    if (!only) { csUi.linked = false; csUi.waiting = false; try { localStorage.removeItem(FRESH_KEY); } catch (_) {} }
  }
  const csIsFresh = (id) => { try { const t = (JSON.parse(localStorage.getItem(FRESH_KEY) || "{}"))[id]; return !!t && Date.now() - t < FRESH_MS; } catch (_) { return false; } };
  async function csEnd() {
    const s = csLoad(); if (!s) return;
    await csJson("DELETE", `/api/compute/cloudshell/sessions/${s.sid}`, null, s.tab_secret);
    csSave(null);
    await csTerminateAll();
  }
  // The dialog belongs to a launch the user just made, not to every Cloud Shell instance that exists: only an instance first seen in the last
  // 15 minutes (the pairing code's lifetime) can open it. Reloading the page, or older instances waiting for a link, never pop it up.
  const FRESH_KEY = "nano_cs_fresh", FRESH_MS = 15 * 60 * 1000;
  function csMarkFresh(id) { try { const f = JSON.parse(localStorage.getItem(FRESH_KEY) || "{}"); f[id] = Date.now(); localStorage.setItem(FRESH_KEY, JSON.stringify(f)); } catch (_) {} }
  function csFreshActive() {
    try {
      const f = JSON.parse(localStorage.getItem(FRESH_KEY) || "{}"), reg = readReg(), now = Date.now();
      return Object.keys(f).some((id) => now - f[id] < FRESH_MS && reg[id] && reg[id].desired === "run");
    } catch (_) { return false; }
  }
  let csRoot = null, csMode = "";
  function csRender() {
    const have = remoteIds.size > 0 || ((() => { try { return Object.values(readReg()).some((r) => r && r.image === "cloudshell"); } catch (_) { return false; } })());
    const s = csLoad();
    const mode = !have || !s ? "" : csUi.waiting ? (csFreshActive() ? "pair" : "") : csUi.linked ? "dock" : "";
    if (mode === "dock" && csWin.w && !csWin.w.closed && autoclose()) { try { csWin.w.close(); } catch (_) {} }
    if (mode === csMode && mode !== "pair") return;
    if (mode === csMode && csRoot && csRoot.dataset.code === s.code) return;       // modal already up for this code
    csMode = mode;
    if (csRoot) { csRoot.remove(); csRoot = null; }
    if (!mode || !document.body) return;
    const nInst = Object.values(readReg()).filter((r) => r && r.image === "cloudshell" && r.desired !== "terminate").length;
    if (mode === "pair") {
      // Closing the dialog without linking Cloud Shell cancels the launch: the session is ended and the pending instances are terminated.
      const cancel = async () => { csMode = ""; if (csRoot) { csRoot.remove(); csRoot = null; } csUi.waiting = false; await csEnd(); };
      const box = h("div", { style: "position:relative;background:var(--card,#fff);color:inherit;max-width:560px;width:calc(100% - 32px);border-radius:10px;padding:18px 20px;box-shadow:0 12px 40px rgba(0,0,0,.35);font:14px system-ui,sans-serif" },
        h("button", { "aria-label": "Close and cancel the launch", title: "Close (cancels the launch)", "data-nano-cs-close": "1", onclick: cancel, style: "position:absolute;top:8px;right:10px;border:0;background:transparent;color:inherit;font-size:22px;line-height:1;cursor:pointer" }, "\u00d7"),
        h("div", { style: S.title + ";font-size:16px" }, "Link your Google Cloud Shell"),
        h("div", { style: S.sub }, "Your Debian 12 container runs in your own Google Cloud Shell. Do this once; it takes about 20 seconds."),
        h("div", { style: S.sub }, "1. Open Cloud Shell in a small window."),
        h("div", {}, h("button", { style: S.btn + ";font-size:13px;padding:6px 12px", onclick: () => csOpenShell(s.shell_url) }, "Open Google Cloud Shell")),
        h("div", { style: S.sub }, "2. Paste this command there and press Enter. It starts a small agent that connects out to Vyomi; nothing connects into your Cloud Shell. The code works once and expires in 15 minutes."),
        cmdRow(s.pairing_command),
        h("label", { style: "display:flex;gap:6px;align-items:center;font-size:12px;margin:8px 0" },
          (() => { const c = h("input", { type: "checkbox", onchange: (e) => { try { localStorage.setItem("nano_cs_autoclose", e.target.checked ? "1" : "0"); } catch (_) {} } }); c.checked = autoclose(); return c; })(),
          "Close the Cloud Shell window automatically once linked"),
        h("div", { style: S.sub }, "Waiting for Cloud Shell to link… this box closes by itself."),
        h("div", { style: "text-align:right" }, h("button", { style: S.btn, "data-nano-cs-cancel": "1", onclick: cancel }, "Cancel launch")));
      csRoot = h("div", { "data-nano-cloudshell-modal": "1", "data-code": s.code, style: "position:fixed;inset:0;z-index:2147483000;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center" }, box);
      csRoot.addEventListener("click", (e) => { if (e.target === csRoot) cancel(); });
      document.addEventListener("keydown", function esc(e) { if (e.key === "Escape" && csRoot && csMode === "pair") { document.removeEventListener("keydown", esc); cancel(); } });
    } else {
      csRoot = h("div", { "data-nano-cloudshell-dock": "1", style: "position:fixed;left:16px;bottom:12px;z-index:2147483000;display:flex;gap:10px;align-items:center;background:var(--card,#fff);color:inherit;border:1px solid var(--line,#aab7b8);border-left:4px solid #1d8102;border-radius:8px;padding:6px 10px;font:12px system-ui,sans-serif;box-shadow:0 4px 14px rgba(0,0,0,.25)" },
        h("span", {}, `Google Cloud Shell linked · ${nInst} instance${nInst === 1 ? "" : "s"}`),
        h("button", { style: S.btn, onclick: () => csOpenShell() }, "Open Cloud Shell"),
        h("button", { style: S.btn, onclick: async () => { await csEnd(); } }, "End"));
    }
    document.body.append(csRoot);
  }
  try { setInterval(csRender, 1500); } catch (_) {}

  /** The pairing box the Connect panel shows while Cloud Shell is not linked yet. */
  function csPairBox() {
    const s = csLoad();
    if (!s || !s.pairing_command) return null;
    return h("div", { style: S.box + ";" + S.warn, "data-nano-cloudshell-pair": "1" },
      h("div", { style: S.title }, "Link your Google Cloud Shell"),
      h("div", { style: S.sub }, "1. Open Cloud Shell (it opens in a new tab)."),
      h("div", {}, h("button", { style: S.btn, onclick: () => csOpenShell(s.shell_url) }, "Open Google Cloud Shell")),
      h("div", { style: S.sub }, "2. Paste this command there and press Enter. It runs a small agent that connects out to Vyomi; nothing connects into your Cloud Shell. The code works once and expires in 15 minutes."),
      cmdRow(s.pairing_command),
      h("div", { style: S.sub }, "Instances run as Docker containers in your Cloud Shell (about 2 GB of instances in total, for example 4 x 512 MB or 2 x 1 GB). They are lost when Cloud Shell recycles. There is no network lockdown on Cloud Shell."));
  }

  // ── Connect / exec / key endpoints (SW tuples [cloud, "_vm", op, {ref, body}]) ──
  const http = (status, body, headers) => ({ __http: { status, body, headers: headers || {} } });
  async function tunnelHealth() {
    try { const r = await fetch(relayBase() + "/health", { cache: "no-store" }); return await r.json(); } catch (_) { return null; }
  }
  async function handle(cloud, op, params) {
    const ref = String((params && params.ref) || "");
    if (!enabled()) {
      return http(409, { detail: { error: "NoRuntime", hint: "In-browser VM compute is off in this Nano. Turn it on with localStorage.nano_vm_compute = '1' (or open the console with ?nano_vm=1), then launch the instance again." } });
    }
    let it = readReg()[vmId(cloud, ref)];
    if (!it) { await reconcile(); it = readReg()[vmId(cloud, ref)]; }
    if (!it) return http(404, { detail: { error: "InstanceNotFound", hint: `No ${cloud} instance '${ref}' in this Nano.` } });
    if (op === "PrivateKey") {
      const k = await accountKey();
      return { __raw: { status: 200, body: k.pem, headers: { "content-type": "application/x-pem-file", "content-disposition": `attachment; filename="vyomi-${ref}.pem"` } } };
    }
    const st = await call(it.id, { type: "status" }, 10000);
    if (op === "Status") return { ok: true, instance_id: ref, ...st, rid: undefined };
    if (op === "Exec") {
      const body = (params && params.body) || {};
      const command = String(body.command || body.data || "");
      if (!st || st.state !== "running") return http(409, { detail: "InstanceNotRunning", state: st && st.state, hint: st && st.detail });
      const r = await call(it.id, { type: "exec", command, user: body.user || it.user, timeout_ms: 12000 }, 14000);
      if (!r.ok) return http(r.error === "timeout" || /timed out/.test(r.error || "") ? 504 : 409, { detail: r.error || "exec failed" });
      return { ok: true, message: "Console command executed", instance_id: ref, stdout: r.stdout, stderr: "", exit_code: r.exit_code, output: r.stdout };
    }
    if (/^Guest(Inventory|Performance|Updates)$/.test(op)) {
      // Azure VM guest views: the appliance's own scripts, run in the VM; parsed by core/nano_vm_runtime_core.py.
      if (!st || st.state !== "running") return http(409, { detail: "InstanceNotRunning", state: st && st.state, hint: st && st.detail });
      if (!pyHooks) return http(409, { detail: { error: "NoRuntime", hint: "The Python engine is not loaded in this view." } });
      const kind = op.slice(5).toLowerCase(), body = (params && params.body) || {};
      const r = await call(it.id, { type: "exec", command: pyHooks.guestCommand(kind, JSON.stringify(body)), user: "root", timeout_ms: 120000 }, 125000);
      if (!r.ok) return http(r.error === "timeout" || /timed out/.test(r.error || "") ? 504 : 409, { detail: r.error || "guest command failed" });
      return JSON.parse(pyHooks.guestParse(kind, r.stdout || ""));
    }
    if (op === "ConnectInfo" && isRemote(it.id)) {
      if (!st || st.state !== "running") {
        return http(409, { detail: { error: st && st.state === "error" ? "VmFailed" : "InstanceNotReady",
          hint: st && st.detail ? st.detail : `The Cloud Shell instance is ${st ? st.state : "starting"}; retry in a few seconds.` } });
      }
      return { ok: true, instance_id: ref, provisioned: false, console_only: true, backend: "nano-cloudshell", auth_mode: "none", ssh: null, alternatives: [], lxc: null,
        runtime: { engine: "docker", os: imgOf(it).summary, arch: "x86_64", mem_mb: it.mem_mb, image: "cloudshell", image_key: "cloudshell", where: "your Google Cloud Shell" },
        note: `This instance is a Docker container (Debian 12, x86_64, limited to ${it.mem_mb} MB) running in your own Google Cloud Shell. Use the browser terminal below. ` +
              "There is no SSH command: Cloud Shell cannot be reached from outside. The container is lost when Cloud Shell recycles (about 20 minutes idle) or when you end the session." };
    }
    if (op === "ConnectInfo") {
      if (!st || st.state !== "running") {
        return http(409, { detail: { error: st && st.state === "error" ? "VmFailed" : "InstanceNotReady",
          hint: st && st.state === "error" ? `The in-browser VM failed: ${st.detail}` :
                `The in-browser VM is ${st ? st.state : "starting"}${st && st.detail ? " (" + st.detail + ")" : ""}; retry in a few seconds.` } });
      }
      const ext = relayBase();
      const im = imgOf(it), memNote = im.min_mem_mb && it.mem_mb < im.min_mem_mb ? ` (the ${im.label} image needs at least ${im.min_mem_mb} MB, so the VM was given ${im.min_mem_mb} MB instead of the ${it.mem_mb} MB the size lists)` : "";
      if (im.kind === "console") {
        return { ok: true, instance_id: ref, provisioned: false, console_only: true, backend: "nano-v86", auth_mode: "none", ssh: null, alternatives: [], lxc: null,
          runtime: { engine: "v86", os: im.summary, arch: "i686", mem_mb: it.mem_mb, image: st.image, image_key: st.image_key, where: "this browser tab (in-browser VM)", tunnel: ext },
          note: `This instance is a real Linux VM running inside your browser (v86, 32-bit x86, ${it.mem_mb} MB RAM): ${im.summary}. It has no SSH server and no command agent, so there is no ssh command and no exec API: the browser shell below (serial console, root) is the only way in.` };
      }
      if (!st.host_port) {
        const h = await tunnelHealth();
        const old = h && !(h.features || []).includes("vm-tcp");
        return http(409, { detail: { error: "TunnelRequired",
          hint: h ? (old ? `vyomi-tunnel ${h.version} at ${ext} cannot carry SSH yet; update it to 1.1.0 or newer (brew upgrade vyomi-tunnel), then retry.`
                         : `vyomi-tunnel at ${ext} is up; the VM is registering with it, retry in a few seconds.`)
                  : `SSH to an in-browser VM goes through the local tunnel. Start it on this machine: brew install vyomi-cloud/tap/vyomi-tunnel && vyomi-tunnel (expects ${ext}). The in-browser terminal works without it.` } });
      }
      const port = st.host_port, key = keyFile(it);
      const keyUrl = { aws: `/api/aws/ec2/instances/${ref}/private-key.pem`, gcp: `/api/gcp/compute/instances/${ref}/private-key.pem`,
                       azure: `/api/azure/vm/${ref}/private-key.pem` }[cloud];
      const cmd = sshCommand(it, port);
      return {
        ok: true, instance_id: ref, provisioned: true, backend: "nano-v86", auth_mode: "nano_account_key",
        ssh: {
          command: cmd, user: it.user, host: "127.0.0.1", port,
          setup_command: null, jump_host: null,
          key_download_url: keyUrl, key_local_filename: `vyomi-${ref}.pem`, host_identity_path: key,
          // The key comes from this browser (it never leaves it otherwise): download it, then move it into place.
          key_fetch_command: null,
          key_setup_command: `mkdir -p ~/.ssh && mv ~/Downloads/vyomi-${ref}.pem ${key} && chmod 600 ${key}`,
        },
        alternatives: [],
        lxc: null,
        runtime: { engine: "v86", os: im.summary, arch: "i686", mem_mb: it.mem_mb, image: st.image, image_key: st.image_key,
                   where: "this browser tab (in-browser VM)", tunnel: ext },
        note: `This instance is a real Linux VM running inside your browser (v86, 32-bit x86, ${it.mem_mb} MB RAM). ` +
              `vyomi-tunnel forwards ${"127.0.0.1"}:${port} on this machine to its SSH port, so the command works from your terminal while this Nano tab is open. ` +
              `In-browser image (${im.summary})${memNote}. Package and git downloads go through Vyomi's allow-listed egress (the hosted relay, or your local vyomi-tunnel if the hosted one is unreachable) (pypi, Alpine, GitHub, GitLab); other hosts are blocked, so apt (deb.debian.org) needs that host added to the relay allow-list first. Other languages run on the mesh (Pro/Max).`,
      };
    }
    return http(400, { detail: "unknown op " + op });
  }

  // ── Connect tab (all three consoles) ──────────────────────────────────────
  // What it shows is exactly what works: the in-browser VM's state, the ssh command
  // through vyomi-tunnel (or why it's not available yet) and a browser terminal that
  // runs commands in the VM over the console's exec endpoint.
  const PATHS = {
    aws:   (r) => ({ ci: `/api/aws/ec2/instances/${r}/connect-info`, exec: `/api/aws/ec2/instances/${r}/exec` }),
    gcp:   (r) => ({ ci: `/api/gcp/compute/instances/${r}/connect-info`, exec: `/api/console/gce/instances/${r}/exec` }),
    azure: (r) => ({ ci: `/api/azure/vm/${r}/connect-info`, exec: `/api/console/azurevm/instances/${r}/exec` }),
  };
  function h(tag, attrs, ...kids) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (k === "style") e.style.cssText = v; else if (k.startsWith("on")) e.addEventListener(k.slice(2), v); else e.setAttribute(k, v);
    }
    for (const c of kids.flat()) if (c != null) e.append(c.nodeType ? c : document.createTextNode(String(c)));
    return e;
  }
  const S = {
    box: "border:1px solid var(--line,#d5dbdb);border-radius:8px;padding:14px 16px;margin:0 0 14px;background:var(--card,transparent)",
    title: "font-weight:600;margin:0 0 8px",
    sub: "font-size:12px;color:var(--sub,#5f6b7a);margin:6px 0",
    pre: "font-family:ui-monospace,Menlo,monospace;font-size:12.5px;white-space:pre-wrap;word-break:break-all;background:var(--codebg,#f4f4f4);color:inherit;border-radius:6px;padding:8px 10px;margin:4px 0;flex:1",
    btn: "font:inherit;font-size:12px;padding:4px 10px;border:1px solid var(--line,#aab7b8);border-radius:6px;background:transparent;color:inherit;cursor:pointer;white-space:nowrap",
    warn: "border-left:4px solid #e07b00",
    ok: "border-left:4px solid #1d8102",
  };
  function cmdRow(cmd) {
    const b = h("button", { style: S.btn, onclick: async () => { try { await navigator.clipboard.writeText(cmd); b.textContent = "Copied"; } catch (_) { b.textContent = "Copy failed"; } setTimeout(() => (b.textContent = "Copy"), 1200); } }, "Copy");
    return h("div", { style: "display:flex;gap:8px;align-items:flex-start" }, h("pre", { style: S.pre, "data-nano-cmd": "1" }, cmd), b);
  }
  // The legacy consoles' fetch shim maps /api/* into the service-worker scope; the v4 consoles (/nano/v4/<cloud>/) have no shim.
  const apiBase = () => { const m = /^(.*)\/v4\//.exec(location.pathname); return m ? m[1] : ""; };
  function renderConnect(host, cloud, ref) {
    const wrap = h("div", { class: "nano-vm-connect", "data-cloud": cloud, "data-ref": ref });
    host.append(wrap);
    const P = PATHS[cloud](encodeURIComponent(ref));
    const userHint = { aws: "ec2-user (Amazon Linux AMIs) or ubuntu (Ubuntu AMIs)", gcp: "the user from your ssh-keys metadata (default gcpuser)", azure: "the VM's adminUsername (default azureuser)" }[cloud];
    async function paint() {
      wrap.innerHTML = "";
      // Mesh first: with a running Codespace mesh, compute lives there as Docker VMs and "Open shell" must reach THAT VM, never the in-browser one.
      const VB = window.VyomiMesh;
      if (VB && VB.sessionLive && VB.sessionLive() && !readReg()[vmId(cloud, ref)]) {
        const t = await VB.shellTarget(cloud, ref);
        if (!wrap.isConnected) return;
        if (t.ok) { wrap.append(meshShellBox(cloud, ref, t.container)); return; }
        if (t.down || t.code === "InstanceNotRunning") {
          const down = !!t.down;
          const box = h("div", { style: S.box + ";" + S.warn, "data-nano-mesh-msg": down ? "down" : "stopped" },
            h("div", { style: S.title }, down ? "Codespace mesh unreachable" : "VM is not running"),
            h("div", { style: S.sub }, down ? "Your shell opens in the Docker VM inside your Codespace, which cannot be reached right now. The in-browser VM is not used for mesh instances. Retrying automatically."
                                            : "Start the instance, then open the shell again (it opens inside your Codespace VM)."),
            h("button", { style: S.btn, onclick: paint }, "Retry now"));
          wrap.append(box);
          setTimeout(() => { if (wrap.isConnected && box.isConnected) paint(); }, 5000);
          return;
        }
        // not on the mesh (InstanceNotFound / ContainerNotAllowed / no shell support): fall through to the in-browser VM
      }
      if (isRemote(vmId(cloud, ref))) {
        wrap.append(h("div", { style: S.box },
          h("div", { style: S.title }, "Google Cloud Shell container"),
          h("div", { style: S.sub }, { aws: "Instance ID", gcp: "Instance", azure: "Virtual machine" }[cloud] + ": " + ref),
          h("div", { style: S.sub }, "This instance is a Docker container in your own Google Cloud Shell (Debian 12, x86_64), not a VM in this browser tab. " +
            "It is reached through Vyomi: an agent you started in Cloud Shell connects out, so nothing connects into your Cloud Shell."),
          h("div", { style: S.sub, "data-nano-image-summary": "1" }, "Image: " + imgOf(readReg()[vmId(cloud, ref)] || { image: "cloudshell" }).summary)));
        let r2, j2 = null;
        try { r2 = await fetch(apiBase() + P.ci); j2 = await r2.json(); } catch (e) { r2 = { status: 0 }; }
        if (!wrap.isConnected) return;
        if (!r2.status || r2.status !== 200 || !j2 || !j2.ok) {
          const d2 = (j2 && j2.detail) || {};
          const pair = csUi.waiting ? csPairBox() : null;
          if (pair) wrap.append(pair);
          else wrap.append(h("div", { style: S.box + ";" + S.warn },
            h("div", { style: S.title }, d2.error === "VmFailed" ? "Cloud Shell instance failed" : "Cloud Shell instance not ready"),
            h("div", { style: S.sub }, d2.hint || "Starting.")));
          wrap.append(h("button", { style: S.btn, onclick: paint }, "Refresh"));
          setTimeout(() => { if (wrap.isConnected) paint(); }, 3000);
          return;
        }
        wrap.append(h("div", { style: S.box + ";" + S.ok, "data-nano-console-only": "1" }, h("div", { style: S.title }, "Browser terminal only"), h("div", { style: S.sub }, j2.note || "")));
        wrap.append(shellBox(cloud, ref));
        wrap.append(h("div", { style: S.sub }, "Limits: Docker container in your Cloud Shell (about 2 GB of instances in total); lost when Cloud Shell recycles; no network lockdown; " +
          "Cloud Shell has its own idle timeout and weekly quota."));
        return;
      }
      wrap.append(h("div", { style: S.box },
        h("div", { style: S.title }, "In-browser VM"),
        h("div", { style: S.sub }, { aws: "Instance ID", gcp: "Instance", azure: "Virtual machine" }[cloud] + ": " + ref),
        h("div", { style: S.sub }, "In Vyomi Nano this instance is a real Linux VM running inside this browser tab (v86, 32-bit x86). " +
          "The guest is the Vyomi Nano image this instance was launched with (see the line below), not the real Amazon Linux / Ubuntu / Windows image its cloud record may name; the login user follows the cloud (" + userHint + ")."),
        h("div", { style: S.sub, "data-nano-image-summary": "1" }, "Image: " + imgOf(readReg()[vmId(cloud, ref)]).summary)));
      let r, j = null;
      try { r = await fetch(apiBase() + P.ci); j = await r.json(); } catch (e) { r = { status: 0 }; }
      if (!wrap.isConnected) return;   // a newer paint (React remount / repaint) owns the host now; never steal its shell
      const d = (j && j.detail) || {};
      if (!r.status || r.status !== 200 || !j || !j.ok) {
        const err = d.error || (j && j.reason) || "unavailable";
        const box = h("div", { style: S.box + ";" + S.warn },
          h("div", { style: S.title }, err === "NoRuntime" ? "In-browser VMs are off" : err === "TunnelRequired" ? "SSH needs vyomi-tunnel" : "VM not ready"),
          h("div", { style: S.sub }, d.hint || String(err)));
        if (err === "NoRuntime") {
          box.append(h("button", { style: S.btn, onclick: () => { try { localStorage.setItem("nano_vm_compute", "1"); } catch (_) {} kick(); try { window.dispatchEvent(new CustomEvent("nano-vm-power", { detail: { id: null, state: "enabled" } })); } catch (_) {} setTimeout(paint, 400); } }, "Turn on in-browser VMs"));  // no page reload: it dropped the user back to the console Home
        } else if (err === "TunnelRequired") {
          box.append(cmdRow("brew install vyomi-cloud/tap/vyomi-tunnel && vyomi-tunnel"));
        }
        if (err !== "NoRuntime") box.append(h("button", { style: S.btn + ";margin-top:6px", onclick: paint }, "Refresh"));
        wrap.append(box);
        if (err === "InstanceNotReady") setTimeout(() => { if (wrap.isConnected) paint(); }, 3000);
        if (err !== "TunnelRequired") return;
      } else if (j.console_only) {
        wrap.append(h("div", { style: S.box + ";" + S.warn, "data-nano-console-only": "1" },
          h("div", { style: S.title }, "Serial console only"),
          h("div", { style: S.sub }, j.note || "This image has no SSH server."))); 
      } else {
        const s = j.ssh || {}, rt = j.runtime || {};
        wrap.append(h("div", { style: S.box + ";" + S.ok },
          h("div", { style: S.title }, "SSH from your terminal"),
          h("div", { style: S.sub }, `vyomi-tunnel forwards 127.0.0.1:${s.port} on this machine to the VM's SSH port, while this Nano tab is open.`),
          h("div", { style: S.sub }, "1. Download the key (one key per browser profile, valid for every Nano VM)"),
          h("div", {}, h("a", { href: s.key_download_url, download: s.key_local_filename, onclick: (e) => { e.preventDefault(); (window.vyDownloadKey || ((u, n) => fetch(apiBase() + u).then(r => r.blob()).then(b => { const a = document.createElement("a"); a.href = URL.createObjectURL(b); a.download = n; a.click(); })))(s.key_download_url, s.key_local_filename); }, style: S.btn + ";display:inline-block;text-decoration:none" }, "Download " + s.key_local_filename)),
          h("div", { style: S.sub }, "2. Move it into place"), cmdRow(s.key_setup_command || ""),
          h("div", { style: S.sub }, "3. Connect"), cmdRow(s.command || ""),
          h("div", { style: S.sub }, `Logs you in as ${s.user} on ${rt.os || "the VM"}, ${rt.mem_mb || "?"} MB RAM.`)));
      }
      // Browser shell: a real terminal (xterm.js) on the VM's serial console (ttyS0 -> /bin/sh). No tunnel needed.
      wrap.append(shellBox(cloud, ref));
      wrap.append(h("div", { style: S.sub }, "Limits: 32-bit x86 only; RAM is the VM's disk (Stop saves it, Terminate discards it); " +
        "a background tab runs the VM several times slower; what each image contains is stated above; package downloads need the egress relay (allow-listed hosts only). Other languages run on the mesh."));
    }
    paint();
    return wrap;
  }

  // ── in-browser shell (xterm.js on the VM serial console) ───────────────
  let xtermP = null;
  function loadXterm() {
    if (window.Terminal) return Promise.resolve(window.Terminal);
    return xtermP || (xtermP = new Promise((res) => {
      const l = document.createElement("link"); l.rel = "stylesheet"; l.href = VM_BASE + "xterm/xterm.css"; document.head.appendChild(l);
      const sc = document.createElement("script"); sc.src = VM_BASE + "xterm/xterm.js";
      sc.onload = () => res(window.Terminal); sc.onerror = () => res(null); document.head.appendChild(sc);
    }));
  }
  const terms = new Map();   // vm id -> {term, el}: survives console re-renders so the session is not lost
  function shellBox(cloud, ref) {
    const id = vmId(cloud, ref);
    const holder = h("div", { "data-nano-shell": "1", style: "background:#0c0c0c;border-radius:6px;padding:6px;min-height:120px" });
    const fsBtn = h("button", { style: S.btn + ";float:right", title: "Full screen (Esc to exit)", "data-nano-shell-fs": "1" }, "Full screen");
    const box = h("div", { style: S.box },
      h("div", { style: S.title }, "Shell", fsBtn),
      h("div", { style: S.sub }, "A real terminal on the VM's console (root). Works without vyomi-tunnel. Click inside and type."),
      holder);
    // Full screen: the terminal box fills the display and the grid is re-fitted to it (and back on exit).
    const fit = () => {
      const t = terms.get(id); if (!t) return;
      const full = document.fullscreenElement === holder;
      try {
        if (!full) { t.term.resize(110, 22); return; }
        const d = t.term._core._renderService.dimensions.css.cell;
        const cols = Math.max(40, Math.floor((holder.clientWidth - 16) / d.width)), rows = Math.max(10, Math.floor((holder.clientHeight - 16) / d.height));
        t.term.resize(cols, rows); t.term.focus();
      } catch (_) {}
    };
    fsBtn.onclick = () => { if (document.fullscreenElement === holder) document.exitFullscreen(); else if (holder.requestFullscreen) holder.requestFullscreen(); };
    const onFs = () => { if (!holder.isConnected) { document.removeEventListener("fullscreenchange", onFs); return; } holder.style.padding = document.fullscreenElement === holder ? "10px" : "6px"; setTimeout(fit, 80); };
    document.addEventListener("fullscreenchange", onFs);
    loadXterm().then((T) => {
      if (!holder.isConnected) return;   // painted into a host that was already replaced
      if (!T) { holder.textContent = "Terminal failed to load."; return; }
      let t = terms.get(id);
      if (t) { holder.append(t.el); try { t.term.refresh(0, t.term.rows - 1); } catch (_) {} return; }
      const el = h("div", { class: "vy-term" });
      holder.append(el);
      const term = new T({ cols: 110, rows: 22, cursorBlink: true, fontSize: 13, fontFamily: "ui-monospace,Menlo,Consolas,monospace", theme: { background: "#0c0c0c" }, scrollback: 3000 });
      term.open(el);
      term.onData((d) => serialSend(cloud, ref, d));
      onSerial((sid, data) => { if (sid === id) term.write(data); });
      terms.set(id, { term, el });
      serialSend(cloud, ref, "\r");   // draw a prompt
    });
    return box;
  }

  // ── Codespace shell: xterm.js attached to a PTY in the mesh's Docker VM (stream path via the relay; wasm/mesh-link.js openShell) ──
  const bshells = new Map();   // vm id -> {conn, term, el}: survives console re-renders like the in-browser terminals
  function meshShellBox(cloud, ref, container) {
    const id = vmId(cloud, ref);
    const status = h("div", { style: S.sub + ";font-weight:600", "data-nano-mesh-status": "1" }, "Connecting to your Codespace VM " + container + "...");
    const holder = h("div", { "data-nano-shell": "1", "data-nano-shell-kind": "mesh", style: "background:#0c0c0c;border-radius:6px;padding:6px;min-height:120px" });
    const reBtn = h("button", { style: S.btn + ";display:none;margin-top:6px", "data-nano-mesh-reconnect": "1" }, "Reconnect");
    const fsBtn = h("button", { style: S.btn + ";float:right", title: "Full screen (Esc to exit)", "data-nano-shell-fs": "1" }, "Full screen");
    const box = h("div", { style: S.box + ";" + S.ok, "data-nano-mesh-shell": container },
      h("div", { style: S.title }, "Shell", fsBtn),
      status,
      // SSH from the user's own terminal through vyomi-tunnel: the tunnel fetches this Mesh's VM key and sets the user, so this one line is all it takes.
      h("div", { style: S.sub + ";margin-top:10px" }, "SSH from your terminal (needs vyomi-tunnel running)"),
      cmdRow("ssh " + String(container).replace(/^vyomi-i-/, "") + ".vyomi"),
      h("div", { style: S.sub }, "A real terminal inside the Docker VM on your Codespace (" + { aws: "EC2 instance ", gcp: "Compute Engine instance ", azure: "Azure VM " }[cloud] + ref + ", container " + container + "). Not the in-browser VM. Click inside and type."),
      holder, reBtn);
    const fit = () => {
      const t = bshells.get(id); if (!t) return;
      try {
        if (document.fullscreenElement !== holder) { t.term.resize(110, 22); return; }
        const d = t.term._core._renderService.dimensions.css.cell;
        t.term.resize(Math.max(40, Math.floor((holder.clientWidth - 16) / d.width)), Math.max(10, Math.floor((holder.clientHeight - 16) / d.height))); t.term.focus();
      } catch (_) {}
    };
    fsBtn.onclick = () => { if (document.fullscreenElement === holder) document.exitFullscreen(); else if (holder.requestFullscreen) holder.requestFullscreen(); };
    const onFs = () => { if (!holder.isConnected) { document.removeEventListener("fullscreenchange", onFs); return; } setTimeout(fit, 80); };
    document.addEventListener("fullscreenchange", onFs);
    const setStatus = (text, ok) => { status.textContent = text; status.style.color = ok === false ? "#d13212" : ok ? "#1d8102" : ""; };
    const MSG = { MeshDown: "The Codespace mesh is not reachable. Your VM keeps running there; reconnect when the mesh is back.",
                  MeshSessionExpired: "The mesh session has ended, so the shell was closed.", IdleTimeout: "Shell closed after being idle.",
                  InstanceNotRunning: "The VM is not running. Start it, then reconnect.", MeshLinkClosed: "The mesh link dropped. Reconnect when it is back." };
    function connect(t) {
      t.term.write("\r\n\x1b[90m[connecting to " + container + " in your Codespace...]\x1b[0m\r\n");
      setStatus("Connecting to your Codespace VM " + container + "...");
      reBtn.style.display = "none";
      t.conn = window.VyomiMesh.openShell(cloud, ref, {
        cols: t.term.cols, rows: t.term.rows,
        onOpen: (c) => setStatus("Connected to your Codespace VM " + (c || container), true),
        onData: (u8) => t.term.write(u8),
        onClose: (info) => {
          const m = MSG[info.code] || info.message || "The shell closed.";
          setStatus(info.wasOpen && info.code === "Closed" ? "Shell ended (the VM keeps running in your Codespace)." : m, info.wasOpen && info.code === "Closed" ? undefined : false);
          t.term.write("\r\n\x1b[31m[" + (info.wasOpen && info.code === "Closed" ? "shell closed" : m) + "]\x1b[0m\r\n");
          reBtn.style.display = ""; t.conn = null;
        },
      });
    }
    reBtn.onclick = () => { const t = bshells.get(id); if (t && !t.conn) connect(t); };
    loadXterm().then((T) => {
      if (!holder.isConnected) return;
      if (!T) { holder.textContent = "Terminal failed to load."; return; }
      let t = bshells.get(id);
      if (t) {
        holder.append(t.el); try { t.term.refresh(0, t.term.rows - 1); } catch (_) {}
        if (t.conn) setStatus("Connected to your Codespace VM " + container, true); else { setStatus("Disconnected from your Codespace VM " + container, false); reBtn.style.display = ""; }
        return;
      }
      const el = h("div", { class: "vy-term" });
      holder.append(el);
      const term = new T({ cols: 110, rows: 22, cursorBlink: true, fontSize: 13, fontFamily: "ui-monospace,Menlo,Consolas,monospace", theme: { background: "#0c0c0c" }, scrollback: 3000 });
      term.open(el);
      t = { term, el, conn: null };
      bshells.set(id, t);
      term.onData((d) => { if (t.conn) t.conn.send(d); });
      term.onResize((sz) => { if (t.conn) t.conn.resize(sz.cols, sz.rows); });
      connect(t);
    });
    return box;
  }

  // ── animated pending state ───────────────────────────────────────────
  (function () {
    const st = document.createElement("style");
    st.textContent = "@keyframes vyspin{to{transform:rotate(360deg)}}@keyframes vypulse{50%{opacity:.45}}@keyframes vylive{0%,100%{opacity:1;transform:scale(1)}50%{opacity:.35;transform:scale(1.35)}}" +
      ".vy-live .pip,.vy-live .dot{animation:vylive 2s ease-in-out infinite}.vy-live:not(:has(.pip,.dot))::before{content:'';display:inline-block;width:7px;height:7px;margin-right:6px;border-radius:50%;background:currentColor;vertical-align:1px;animation:vylive 2s ease-in-out infinite}.vy-spin .pip,.vy-spin .dot{display:none}.vy-spin{animation:vypulse 1.3s ease-in-out infinite}.vy-spin::before{content:'';display:inline-block;width:9px;height:9px;margin-right:6px;border:2px solid currentColor;border-right-color:transparent;border-radius:50%;vertical-align:-1px;animation:vyspin .8s linear infinite}";
    st.textContent += "[data-vy-pending]{animation:vypulse 1.3s ease-in-out infinite}[data-vy-pending=spin]::before{content:'';display:inline-block;width:9px;height:9px;margin-right:6px;border:2px solid currentColor;border-right-color:transparent;border-radius:50%;vertical-align:-1px;animation:vyspin .8s linear infinite}";   // class-free hook the v4 status components set
    document.head.appendChild(st);
    const PEND = /^(pending|starting|provisioning|staging|vm starting|creating|stopping|shutting-down|deallocating|vm stopping|vm deallocating)$/i;
    const LIVE = /^(running|vm running)$/i;
    const own = (n) => Array.from(n.childNodes).filter((c) => c.nodeType === 3).map((c) => c.textContent).join('').trim().replace(/^PowerState\//i, '');
    let q = false;
    const scan = () => {
      q = false;
      document.querySelectorAll('.vy-spin').forEach((n) => { if (!PEND.test(own(n))) n.classList.remove('vy-spin'); });
      document.querySelectorAll('.vy-live').forEach((n) => { if (!LIVE.test(own(n))) n.classList.remove('vy-live'); });
      document.querySelectorAll("#main span, #main td, #main div, #bladeBody span, #bladeBody div, #bladeBody td").forEach((n) => {
        if (n.classList.contains("vy-spin") || n.children.length > 2) return;
        if (PEND.test(own(n))) n.classList.add("vy-spin");
        else if (LIVE.test(own(n)) && !n.classList.contains("vy-live")) n.classList.add("vy-live");
      });
    };
    new MutationObserver(() => { if (!q) { q = true; setTimeout(scan, 120); } }).observe(document.documentElement, { childList: true, subtree: true, characterData: true });
  })();

  function onSerial(fn) { serialSubs.add(fn); return () => serialSubs.delete(fn); }
  function serialSend(cloud, ref, data) { const it = readReg()[vmId(cloud, ref)]; if (it) { lastTyped.set(it.id, Date.now()); attach(it.id).port.postMessage({ type: "serial-in", data }); } }


  // ── console view: show the VM's real power state ─────────────────────────
  // The cloud record says "running" the moment an instance is created, but the in-browser VM only exists when VM
  // compute is on and it has booted. Console-only: the page's fetch of the three consoles' instance records is
  // rewritten to "stopped" (VM compute off / VM not running: start it manually from Connect) or "pending" (booting).
  // The SDK/CLI/service-worker paths never go through this fetch, so their instance states are unchanged.
  const vmPower = (cloud, ref) => {
    // A running Codespace mesh owns compute: its instances are Docker VMs there, not in-browser VMs, so the store's state stands.
    if (window.VyomiMesh && window.VyomiMesh.sessionLive && window.VyomiMesh.sessionLive() && !readReg()[vmId(cloud, ref)]) return "running";
    if (!enabled()) return "stopped";
    const s = (handles.get(vmId(cloud, ref)) || {}).status;
    const st = s && s.state;
    return st === "running" ? "running" : (!st || st === "booting" || st === "launching" || st === "starting") ? "pending" : "stopped";
  };
  // what a v4 console shows for a store-"running" instance: running | pending | stopped
  const shownPower = (cloud, ref) => vmPower(cloud, ref);
  const AWS_S = { stopped: "stopped", pending: "pending" }, GCP_S = { stopped: "TERMINATED", pending: "PROVISIONING" };
  const AZ_S = { stopped: "stopped", pending: "starting" };
  function viewFix(node, depth) {
    if (!node || typeof node !== "object" || depth > 6) return;
    if (Array.isArray(node)) { node.forEach((x) => viewFix(x, depth + 1)); return; }
    try {
      if (typeof node.instance_id === "string" && /^running$/i.test(String(node.state || ""))) {            // EC2
        const v = vmPower("aws", node.instance_id); if (v !== "running") { node.state = AWS_S[v]; node.vm_note = "In-browser VM is " + (v === "pending" ? "starting" : "not running — start it from Connect"); }
      } else if (typeof node.machineType === "string" && /^RUNNING$/i.test(String(node.status || ""))) {     // Compute Engine
        const n = String(node.name || "").split("/").pop(), v = vmPower("gcp", n); if (v !== "running") node.status = GCP_S[v];
      } else if (/virtualMachines$/i.test(String(node.type || "")) && node.properties) {                    // Azure VM
        const v = vmPower("azure", node.name || ""), ps = String(node.properties.powerState || "");
        if (v !== "running" && (!ps || /running$/i.test(ps))) node.properties.powerState = "PowerState/" + AZ_S[v];
      } else if (Array.isArray(node.statuses) && node.statuses.some((s) => /^PowerState\/running$/i.test(String(s && s.code)))) { // Azure instanceView
        const ref = (/\/virtualMachines\/([^/]+)\/instanceView/i.exec(viewFix.url || "") || [])[1];
        if (ref) { const v = vmPower("azure", decodeURIComponent(ref)); if (v !== "running") node.statuses.forEach((s) => { if (/^PowerState\/running$/i.test(String(s.code))) { s.code = "PowerState/" + AZ_S[v]; s.displayStatus = "VM " + AZ_S[v]; } }); }
      }
    } catch (_) {}
    for (const k of Object.keys(node)) if (node[k] && typeof node[k] === "object") viewFix(node[k], depth + 1);
  }
  const VM_URL = /\/api\/ec2\/instances(\/|\?|$)|\/compute\/v1\/projects\/[^/]+\/zones\/[^/]+\/instances|\/Microsoft\.Compute\/virtualMachines/i;
  if (!window.__vmViewFetch) {
    window.__vmViewFetch = true;
    const of = window.fetch.bind(window);
    window.fetch = async function (input, init) {
      const res = await of(input, init);
      try {
        const u = typeof input === "string" ? input : (input && input.url) || "";
        const m = ((init && init.method) || (input && input.method) || "GET").toUpperCase();
        if (m !== "GET" || !VM_URL.test(u) || /\/_wire\//.test(u) || /private-key|connect-info|\/exec|vm-status/.test(u) || !/json/i.test(res.headers.get("content-type") || "")) return res;
        const j = await res.clone().json(); viewFix.url = u; viewFix(j, 0);
        return new Response(JSON.stringify(j), { status: res.status, statusText: res.statusText, headers: res.headers });
      } catch (_) { return res; }
    };
  }
  // ── sync/async helpers for the Python engines (core/nano_vm_runtime_core.py) ──────────────
  let pyHooks = null;
  const runningVms = () => {
    if (!enabled()) return [];
    const reg = readReg(), out = [];
    for (const id of Object.keys(reg)) {
      const it = reg[id], hs = handles.get(id);
      if (hs && hs.status && hs.status.state === "running" && it.desired !== "stop" && it.desired !== "terminate") out.push(it);
    }
    return out;
  };
  // The VM that hosts Container Apps replicas: the first running Azure VM, else any running VM.
  const hostVm = () => { const r = runningVms(), it = r.find((x) => x.cloud === "azure") || r[0]; return JSON.stringify(it ? { id: it.id, cloud: it.cloud, ref: it.ref } : null); };
  const runningOf = (cloud) => JSON.stringify(runningVms().filter((x) => x.cloud === cloud).map((x) => ({ ref: x.ref, name: x.name || x.ref, ip: "", az: x.zone || "" })));
  // Run an sh script as root in a running VM; resolves {exit_code, stdout} or {error} (never throws).
  async function runScript(vm, script, timeoutMs) {
    const r = await call(vm, { type: "exec", command: script, user: "root", timeout_ms: timeoutMs || 30000 }, (timeoutMs || 30000) + 3000);
    return r && r.ok ? { exit_code: r.exit_code, stdout: r.stdout || "" } : { error: (r && r.error) || "VM did not answer", state: r && r.state };
  }
  window.NanoVM = {
    enabled, kick, resume, handle, hostVm, runningOf, runScript, setPyHooks(h) { pyHooks = h; }, onSerial, serialSend, accountKey, vmId, renderConnect, shownPower,
    registry: readReg, probeGuest: (cloud, ref) => probeGuest(vmId(cloud, ref)),
    status: (cloud, ref) => call(vmId(cloud, ref), { type: "status" }, 10000),
    init(o) { listDesired = o.listDesired; annotateFn = o.annotate || null; terminateFn = o.terminate || null; if (enabled()) { resume(); reconcile(); setInterval(reconcile, 5000); } },
  };
})();
