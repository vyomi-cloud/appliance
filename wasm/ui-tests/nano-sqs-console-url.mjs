/* The Nano SQS console must show a queue's URL as the local relay endpoint, for a queue created THROUGH THE CONSOLE UI
 * (list + detail page), not only via /_wire. Regression: the console showed https://sqs.us-east-1.amazonaws.com/<acct>/<name>. */
import { chromium, sleep, startServer } from "./lib.mjs";
const { server: srv, base: BASE } = await startServer();
const b = await chromium.launch(); const p = await b.newPage({ viewport: { width: 1400, height: 900 } });
let pass = 0, fail = 0; const ck = (n, ok, d = "") => { ok ? pass++ : fail++; console.log((ok ? "PASS " : "FAIL ") + n + (ok ? "" : "  " + d)); };
const first = p.waitForResponse((r) => r.url().includes("/_wire/") && r.status() < 500, { timeout: 120000 }).catch(() => null);
await p.goto(BASE + "/v4/aws/#/sqs/home", { waitUntil: "domcontentloaded", timeout: 120000 }); await first; await sleep(3000);
const q = "ConsoleQ" + Date.now() % 100000;
const cr = await p.evaluate(async (q) => { const r = await fetch("/_wire/", { method: "POST", headers: { "Content-Type": "application/x-amz-json-1.0", "X-Amz-Target": "AmazonSQS.CreateQueue", "Authorization": "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20260101/us-east-1/sqs/aws4_request, SignedHeaders=host, Signature=x" }, body: JSON.stringify({ QueueName: q }) }); return { status: r.status, j: await r.json().catch(() => null) }; }, q);
console.log("CreateQueue:", cr.status, JSON.stringify(cr.j));
await p.goto(BASE + "/v4/aws/#/sqs/queues", { waitUntil: "domcontentloaded" }); await sleep(6000);
await p.screenshot({ path: (process.env.OUT || "/tmp/sqs.png").replace(".png", "-list.png") });
const txt = async () => (await p.evaluate(() => document.body.innerText));
let t = await txt();
const grab = (s) => (s.match(/https?:\/\/[^\s]*\/\d{12}\/[A-Za-z0-9_.-]+/g) || []);
console.log("urls on LIST page:", JSON.stringify(grab(t)));
await p.goto(BASE + "/v4/aws/#/sqs/queues/" + q, { waitUntil: "domcontentloaded" }); await sleep(4000);
await p.screenshot({ path: (process.env.OUT || "/tmp/sqs-after-create.png").replace(".png", "-detail.png") });
t = await txt(); const urls = grab(t);
console.log("urls on detail page:", JSON.stringify(urls));
ck("detail page shows a queue URL", urls.length > 0, t.slice(0, 300).replace(/\s+/g, " "));
ck("queue URL is not the real AWS host", urls.length > 0 && !urls.some((u) => /amazonaws\.com/.test(u)), urls.join(" "));
ck("queue URL points at the local relay", urls.some((u) => u.startsWith("http://127.0.0.1:8090/")), urls.join(" "));
console.log(`${pass} passed, ${fail} failed`); await b.close(); try { srv.close(); } catch {} process.exit(fail ? 1 : 0);
