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
  const line = (t.match(/Supported on Nano:[^\n]*/) || [""])[0];
  ck(cloud + ": one-liner shown", /Alpine Linux 3\.21, Debian 12, Buildroot 2024\.05/.test(line), line || t.slice(0, 200).replace(/\s+/g, " "));
  const tall = await p.evaluate(() => [...document.querySelectorAll("*")].filter((e) => e.children.length === 0 && /^(Supported on Nano:|Python 3, pip, ap[kt], git$|busybox shell only)/.test(e.textContent.trim())).map((e) => ({ t: e.textContent.trim().slice(0, 30), h: Math.round(e.getBoundingClientRect().height) })).filter((x) => x.h > 22));
  ck(cloud + ": every image line is a single line (no wrapping)", tall.length === 0, JSON.stringify(tall));
  if (cloud === "aws") {
    const n = (t.match(/Supported on Nano:/g) || []).length;
    ck("aws: also under the Quick Start radios (line shown twice)", n >= 2, "count=" + n);
    for (const frag of ["Python 3, pip, apk, git", "Python 3, pip, apt, git", "busybox shell only (no git, Python or pip)"]) {
      const c = t.split(frag).length - 1;
      ck("aws: Quick Start radio has its one-liner: " + frag.slice(0, 22), c >= 1, "count=" + c);
    }
    await p.evaluate(() => { const e = [...document.querySelectorAll("*")].find((x) => x.children.length === 0 && x.textContent.trim() === "Quick Start"); e && e.scrollIntoView({ block: "start" }); window.scrollBy(0, -20); });
  }
  if (cloud === "aws") await p.screenshot({ path: process.env.OUT || "/tmp/image-types.png" });
}
console.log(`${pass} passed, ${fail} failed`); await b.close(); try { srv.close(); } catch {} process.exit(fail ? 1 : 0);
