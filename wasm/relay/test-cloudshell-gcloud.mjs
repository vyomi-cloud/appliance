// Run: node wasm/relay/test-cloudshell-gcloud.mjs
// The tunnel's gcloud actions for the Cloud Shell tab (packaging/tunnel/bin/cloudshell-gcloud.mjs): fixed actions only, allow-listed portal, validated code.
import assert from "node:assert/strict";
import { mkdtempSync, writeFileSync, chmodSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import * as cg from "../../packaging/tunnel/bin/cloudshell-gcloud.mjs";

let n = 0; const ok = (name) => console.log(`  ok  ${++n} ${name}`);
const dir = mkdtempSync(join(tmpdir(), "csgc-"));
const fake = join(dir, "gcloud");
writeFileSync(fake, `#!/bin/bash
st="${dir}"
case "$1 $2" in
  "auth list") if [ -f "$st/account" ]; then echo "[{\\"account\\":\\"$(cat $st/account)\\",\\"status\\":\\"ACTIVE\\"}]"; else echo "[]"; fi ;;
  "auth login") echo "$3" > "$st/account"; echo "logged in" ;;
  "cloud-shell ssh") printf '%s\\n' "$@" > "$st/args"; echo "started" ;;
esac
`); chmodSync(fake, 0o755);
const wait = async (id) => { for (let i = 0; i < 50; i++) { const j = cg.getJob(id); if (j && j.state !== "running") return j; await new Promise((r) => setTimeout(r, 100)); } throw new Error("job did not finish"); };

assert.equal(cg.codeOk("ABCDEFGHJK"), true); assert.equal(cg.codeOk("a;rm -rf /"), false); assert.equal(cg.codeOk("abc"), false); assert.equal(cg.codeOk("$(id)abcdef"), false); ok("code validation");
process.env.VYOMI_TUNNEL_CS_PORTALS = "https://dev.example.net";
assert.equal(cg.portalAllowed("https://vyomi.cloud"), true); assert.equal(cg.portalAllowed("https://app.vyomi.cloud"), true);
assert.equal(cg.portalAllowed("http://vyomi.cloud"), false); assert.equal(cg.portalAllowed("https://vyomi.cloud.evil.com"), false); assert.equal(cg.portalAllowed("https://evilvyomi.cloud"), false);
assert.equal(cg.portalAllowed("https://vyomi.cloud:8443"), false); assert.equal(cg.portalAllowed("https://dev.example.net"), true); assert.equal(cg.portalAllowed("https://other.example.net"), false); ok("portal allow-list");

process.env.VYOMI_GCLOUD_BIN = join(dir, "missing");
let st = await cg.status(); assert.equal(st.installed, false); assert.ok(st.install.method); ok("not installed is detected, with an install plan");
assert.deepEqual(await cg.connect({ portal: "https://vyomi.cloud", code: "ABCDEFGHJK" }), { ok: false, error: "gcloud_not_installed" }); ok("connect refuses without gcloud");

process.env.VYOMI_GCLOUD_BIN = fake;
st = await cg.status(); assert.equal(st.installed, true); assert.equal(st.account, ""); ok("installed, not signed in");
const lg = await cg.login("me@example.com"); await wait(lg.job.id);
st = await cg.status(); assert.equal(st.account, "me@example.com"); assert.equal(readFileSync(join(dir, "account"), "utf8").trim(), "me@example.com"); ok("login passes the account as the sign-in hint");
await cg.login("not an email; rm -rf /"); await new Promise((r) => setTimeout(r, 400)); assert.equal(readFileSync(join(dir, "account"), "utf8").trim(), ""); ok("a bad account is never passed to gcloud");

assert.equal((await cg.connect({ portal: "https://evil.example", code: "ABCDEFGHJK" })).error, "portal_not_allowed");
assert.equal((await cg.connect({ portal: "https://vyomi.cloud", code: "x;y" })).error, "bad_code"); ok("connect rejects a foreign portal and a bad code");
const c = await cg.connect({ portal: "https://vyomi.cloud/some/path?x=1", code: "ABCDEFGHJK" }); const j = await wait(c.job.id);
assert.equal(j.state, "done");
const args = readFileSync(join(dir, "args"), "utf8").trim().split("\n");
assert.deepEqual(args, ["cloud-shell", "ssh", "--authorize-session", "--quiet", "--command=curl -fsSL https://vyomi.cloud/compute/cloudshell.py | python3 - ABCDEFGHJK"]); ok("connect runs exactly the fixed command (origin only, no path or query)");
assert.equal(cg.csContainer("vcs-bdmedw-vm-cloudlearn.cs.vyomi"), "vcs-bdmedw-vm-cloudlearn");
for (const bad of ["vcs-bdmedw-x;id.cs.vyomi", "x.cs.vyomi", "vcs-bdmedw-$(id).cs.vyomi", "vcs-bdmedw-a b.cs.vyomi", "vcs-bdmedw-a.vyomi", "../vcs-bdmedw-a.cs.vyomi"]) assert.equal(cg.csContainer(bad), "", bad);
ok("ssh host names: only a real container name is accepted");
const sc = cg.setupCommand("vcs-bdmedw-a", "ssh-ed25519 AAAAC3Nza"); assert.ok(sc.endsWith("exec /usr/sbin/sshd -i -e")); assert.ok(sc.includes("chown root:root /run/sshd")); ok("remote setup ends in sshd -i with a root-owned /run/sshd");
console.log(`\n${n} passed`);
