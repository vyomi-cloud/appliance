/* Nano compute pages show a one-line list of the supported image types under the image picker (AWS, GCP, Azure). */
import { chromium, sleep, startServer } from "./lib.mjs";
const { server: srv, base: BASE } = await startServer();
const b = await chromium.launch(); const p = await b.newPage({ viewport: { width: 1400, height: 1000 } });
let pass = 0, fail = 0; const ck = (n, ok, d = "") => { ok ? pass++ : fail++; console.log((ok ? "PASS " : "FAIL ") + n + (ok ? "" : "  " + d)); };
const first = p.waitForResponse((r) => r.url().includes("/_wire/") && r.status() < 500, { timeout: 120000 }).catch(() => null);
await p.goto(BASE + "/v4/aws/#/ec2/home", { waitUntil: "domcontentloaded", timeout: 120000 }); await first; await sleep(3000);
for (const [cloud, route] of [["aws", "#/ec2/launch-instance"], ["gcp", "#/compute/instances/create"], ["azure", "#/vms/create"]]) {
  await p.goto(BASE + "/v4/" + cloud + "/" + route, { waitUntil: "domcontentloaded" }); await sleep(7000);
  const t = await p.evaluate(() => document.body.innerText);
  const line = (t.match(/Supported image types on Nano:[^\n]*/) || [""])[0];
  ck(cloud + ": one-liner shown", /Alpine Linux 3\.21, Debian 12, Buildroot 2024\.05/.test(line), line || t.slice(0, 200).replace(/\s+/g, " "));
  if (cloud === "aws") {
    const n = (t.match(/Supported image types on Nano:/g) || []).length;
    ck("aws: also under the Quick Start radios (line shown twice)", n >= 2, "count=" + n);
    const qs = p.getByText("Quick Start", { exact: true }).first(); await qs.scrollIntoViewIfNeeded();
  }
  if (cloud === "aws") await p.screenshot({ path: process.env.OUT || "/tmp/image-types.png" });
}
console.log(`${pass} passed, ${fail} failed`); await b.close(); try { srv.close(); } catch {} process.exit(fail ? 1 : 0);
