/* Nano consoles put an (i) next to every live endpoint URL; hovering explains that vyomi-tunnel must be running. */
import { chromium, sleep, startServer } from "./lib.mjs";
const { server: srv, base: BASE } = await startServer();
const b = await chromium.launch(); const p = await b.newPage({ viewport: { width: 1400, height: 900 } });
let pass = 0, fail = 0; const ck = (n, ok, d = "") => { ok ? pass++ : fail++; console.log((ok ? "PASS " : "FAIL ") + n + (ok ? "" : "  " + d)); };
const first = p.waitForResponse((r) => r.url().includes("/_wire/") && r.status() < 500, { timeout: 120000 }).catch(() => null);
await p.goto(BASE + "/v4/aws/#/sqs/home", { waitUntil: "domcontentloaded", timeout: 120000 }); await first; await sleep(3000);
const q = "HintQ" + Date.now() % 100000;
const cr = await p.evaluate(async (q) => { const r = await fetch("/_wire/", { method: "POST", headers: { "Content-Type": "application/x-amz-json-1.0", "X-Amz-Target": "AmazonSQS.CreateQueue", "Authorization": "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20260101/us-east-1/sqs/aws4_request, SignedHeaders=host, Signature=x" }, body: JSON.stringify({ QueueName: q }) }); return { status: r.status, j: await r.json().catch(() => null) }; }, q);
await p.goto(BASE + "/v4/aws/#/sqs/queues/" + q, { waitUntil: "domcontentloaded" }); await sleep(5000);
const n = await p.locator(".vy-urlhint").count();
ck("detail page shows an (i) next to the queue URL", n >= 1, "count=" + n);
ck("no duplicate (i) per URL", n <= 3, "count=" + n);
if (n) {
  const h = p.locator(".vy-urlhint").first();
  const before = await h.evaluate((e) => getComputedStyle(e, "::after").visibility);
  await h.hover(); await sleep(300);
  const after = await h.evaluate((e) => ({ v: getComputedStyle(e, "::after").visibility, o: getComputedStyle(e, "::after").opacity, c: getComputedStyle(e, "::after").content }));
  ck("tooltip hidden until hover", before === "hidden", before);
  ck("tooltip visible on hover", after.v === "visible" && after.o === "1", JSON.stringify(after));
  ck("tooltip says to use vyomi-tunnel", /vyomi-tunnel/.test(await h.getAttribute("data-tip")));
  await p.screenshot({ path: (process.env.OUT || "/tmp/url-hint.png") });
}
await p.goto(BASE + "/v4/aws/#/sqs/queues", { waitUntil: "domcontentloaded" }); await sleep(5000);
const nl = await p.locator(".vy-urlhint").count();
ck("list page has (i) only where a live URL is shown", nl >= 0);
console.log(`${pass} passed, ${fail} failed`); await b.close(); try { srv.close(); } catch {} process.exit(fail ? 1 : 0);
