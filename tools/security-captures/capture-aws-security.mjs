/* AWS console LIVE capture — hierarchical, read-only crawl of the real console
 * using the user's own login in a visible Chrome window.
 *
 *   node console_captures/_tools/capture-aws-live.mjs
 *
 * 1. A Chrome window opens on the AWS sign-in page — the user logs in (MFA etc.).
 * 2. Once the console home loads, the crawl starts:
 *      L0  console shell: home, Services menu, region menu, all-services page
 *      L1  each service's landing page
 *      L2  every page in that service's left navigation
 *      L3  resource detail + "Create …" pages linked from L2 (Vyomi services only)
 *      +   every tab on every captured page
 *
 * READ-ONLY by construction: it only navigates (GET) links and clicks [role=tab]
 * and the top-nav Services/region menus. It never clicks any other button and never
 * submits a form, so nothing is created, changed or deleted. Links that look
 * destructive or session-ending are skipped.
 *
 * The 12-digit account ID and email addresses are masked in the DOM before each
 * screenshot. Resumable: already-captured URLs in manifest.jsonl are skipped.
 *
 * Env: TIER=a (Vyomi services only) | all (default); MAX_A / MAX_B page budgets.
 */
import { createRequire } from "node:module";
import { mkdir, writeFile, appendFile, readFile } from "node:fs/promises";
import { existsSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
let pw;
try { pw = require("playwright"); }
catch { pw = require("/Users/sudhirganti/Applications/simulator/portal-OLD/node_modules/playwright"); }
const { chromium } = pw;

const HERE = dirname(fileURLToPath(import.meta.url));
const OUT = process.env.CAPTURE_OUT || join(process.env.HOME, "Applications/simulator/console-captures/aws/live");
const PROFILE = join(process.env.HOME, ".vyomi-capture", "chrome-profile-aws");          // holds the login session — git-ignored
const MANIFEST = join(OUT, "manifest.jsonl");
const TIER = process.env.TIER || "all";
// Security backlog mode: ONLY=securityhub,guardduty,... captures just those services, all of them deep.
const ONLY = process.env.ONLY ? new Set(process.env.ONLY.split(",").map((x) => x.trim()).filter(Boolean)) : null;
const MAX_A = +(process.env.MAX_A || 80);                 // page budget per Vyomi service
const MAX_B = +(process.env.MAX_B || 15);                 // page budget per other service
const HOME = "https://console.aws.amazon.com/console/home";

// Console path segment → Vyomi-simulated services get the deep (L3) crawl.
const TIER_A = new Set(["s3", "ec2", "rds", "lambda", "dynamodbv2", "iam", "iamv2", "kms", "sqs", "sns",
  "secretsmanager", "vpcconsole", "vpc", "apigateway", "events", "cloudwatch", "cloudformation", "ecs", "ecr",
  "cloudshell", "billing", "costmanagement"]);

const UNSAFE = /sign-?out|logout|log-out|delete|terminate|remove|destroy|deregister|disable|close-?account|purge|revoke|detach|stop|reboot|cancel/i;

const log = (...a) => console.log(new Date().toISOString().slice(11, 19), ...a);
const slug = (s) => (s || "").replace(/[^a-z0-9]+/gi, "-").replace(/^-|-$/g, "").toLowerCase().slice(0, 80) || "page";
const svcOf = (u) => { try { return new URL(u).pathname.split("/")[1] || ""; } catch { return ""; } };
const norm = (u) => { try { const x = new URL(u); x.searchParams.delete("nc2"); x.searchParams.delete("src"); return x.toString(); } catch { return u; } };

let accountId = null;
const seen = new Set();
if (existsSync(MANIFEST)) for (const l of (await readFile(MANIFEST, "utf8")).split("\n")) if (l) seen.add(JSON.parse(l).url);

async function settle(page) {
  await page.waitForLoadState("domcontentloaded", { timeout: 45000 }).catch(() => {});
  await page.waitForTimeout(2500);
  // wait for spinners/skeletons to go away (best effort, all frames)
  for (let i = 0; i < 10; i++) {
    const busy = await page.evaluate(() => !!document.querySelector("[class*=spinner]:not([hidden]), [class*=loading-indicator], [aria-busy=true]")).catch(() => false);
    if (!busy) break;
    await page.waitForTimeout(800);
  }
}

async function mask(page) {
  for (const f of page.frames()) {
    await f.evaluate((id) => {
      const pats = [/\b[\w.+-]+@[\w-]+\.[\w.-]+\b/g];
      if (id) pats.push(new RegExp(`${id.slice(0, 4)}-?${id.slice(4, 8)}-?${id.slice(8)}`, "g"));
      const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
      for (let n; (n = w.nextNode());) {
        let t = n.nodeValue, o = t;
        for (const p of pats) t = t.replace(p, (m) => (m.includes("@") ? "user@example.com" : "1234-5678-9012"));
        if (t !== o) n.nodeValue = t;
      }
      for (const i of document.querySelectorAll("input")) if (id && i.value.includes(id)) i.value = i.value.replaceAll(id, "123456789012");
    }, accountId).catch(() => {});
  }
}

async function snap(page, rel, meta) {
  const file = join(OUT, rel);
  await mkdir(dirname(file), { recursive: true });
  await mask(page);
  await page.screenshot({ path: file + ".png", fullPage: true, timeout: 60000 }).catch(() => page.screenshot({ path: file + ".png" }).catch(() => {}));
  const text = (await Promise.all(page.frames().map((f) => f.evaluate(() => document.body?.innerText || "").catch(() => "")))).join("\n\n");
  await writeFile(file + ".txt", accountId ? text.replaceAll(accountId, "123456789012") : text);
  await appendFile(MANIFEST, JSON.stringify({ ...meta, file: rel + ".png", title: await page.title().catch(() => "") }) + "\n");
}

// All same-service links on the page, split into side-nav links and in-content links.
async function linksOf(page, svc) {
  const all = [];
  for (const f of page.frames()) {
    const got = await f.evaluate(() => [...document.querySelectorAll("a[href]")].map((a) => ({
      href: a.href, text: (a.innerText || a.getAttribute("aria-label") || "").trim().split("\n")[0].slice(0, 80),
      nav: !!a.closest("nav, [class*=side-navigation], [data-testid*=side-nav], [class*=navigation-panel]"),
    }))).catch(() => []);
    all.push(...got);
  }
  return all.filter((l) => l.href.startsWith("https://") && /console\.aws\.amazon\.com/.test(l.href) && svcOf(l.href) === svc && !UNSAFE.test(l.href + " " + l.text));
}

async function tabs(page, rel, meta) {
  for (const f of page.frames()) {
    const t = f.locator("[role=tab]");
    const n = Math.min(await t.count().catch(() => 0), 15);
    for (let i = 0; i < n; i++) {
      const tab = t.nth(i);
      if (!(await tab.isVisible().catch(() => false))) continue;
      if ((await tab.getAttribute("aria-selected").catch(() => null)) === "true" && i === 0) continue;
      const label = ((await tab.innerText().catch(() => "")) || `tab${i}`).trim().split("\n")[0];
      if (UNSAFE.test(label)) continue;
      await tab.click({ timeout: 5000 }).catch(() => {});
      await page.waitForTimeout(1800);
      await snap(page, `${rel}--tab-${String(i + 1).padStart(2, "0")}-${slug(label)}`, { ...meta, tab: label });
    }
    if (n) break;  // tabs found in this frame — don't repeat for nested frames
  }
}

async function visit(page, url, rel, meta) {
  if (seen.has(norm(url))) return false;
  seen.add(norm(url));
  await page.goto(url, { waitUntil: "domcontentloaded", timeout: 60000 }).catch(() => {});
  await settle(page);
  if (/signin\.aws|\/oauth/.test(page.url())) throw new Error("SESSION_EXPIRED");
  await snap(page, rel, { url: norm(url), ...meta });
  await tabs(page, rel, { url: norm(url), ...meta });
  log(meta.depth, rel);
  return true;
}

async function crawlService(page, svc, start, idx) {
  const deep = TIER_A.has(svc) || (ONLY && ONLY.has(svc));
  const budget = deep ? MAX_A : MAX_B;
  const dir = `${deep ? "A" : "B"}-${slug(svc)}`;
  let count = 0, n = 0;
  const id = () => String(++n).padStart(3, "0");

  if (!(await visit(page, start, `${dir}/${id()}-L1-landing`, { svc, depth: "L1", parent: "services" }))) return;
  count++;
  const nav = [], content = [];
  for (const l of await linksOf(page, svc)) (l.nav ? nav : content).push(l);
  const queue = [...nav, ...content.filter((l) => /create|launch|new/i.test(l.text))];

  const l2Content = [];
  for (const l of queue) {
    if (count >= budget) break;
    if (await visit(page, l.href, `${dir}/${id()}-L2-${slug(l.text)}`, { svc, depth: "L2", parent: start, label: l.text })) {
      count++;
      if (deep) for (const c of await linksOf(page, svc)) if (!c.nav) l2Content.push({ ...c, parent: l.href });
    }
  }
  if (!deep) return;
  // L3: resource details + create pages — cap per parent so a 500-row table doesn't eat the budget
  const perParent = {};
  for (const c of l2Content) {
    if (count >= budget) break;
    perParent[c.parent] = (perParent[c.parent] || 0) + 1;
    if (perParent[c.parent] > 4 && !/create|launch/i.test(c.text)) continue;
    if (await visit(page, c.href, `${dir}/${id()}-L3-${slug(c.text)}`, { svc, depth: "L3", parent: c.parent, label: c.text })) count++;
  }
}

await mkdir(OUT, { recursive: true });
const ctx = await chromium.launchPersistentContext(PROFILE, {
  channel: "chrome", headless: false, viewport: { width: 1440, height: 900 },
  args: ["--disable-blink-features=AutomationControlled"],
});
let closed = false;
ctx.on("close", () => { closed = true; });
ctx.on("page", (p) => p.on("dialog", (d) => d.dismiss().catch(() => {})));
let page = ctx.pages()[0] || (await ctx.newPage());
page.on("dialog", (d) => d.dismiss().catch(() => {}));
await page.goto(HOME).catch(() => {});

// Sign-in can swap/close tabs — follow whichever open tab reaches the console home.
log("Waiting for you to log in to the AWS console in the Chrome window (up to 15 min)…");
let ready = false;
for (let i = 0; i < 180 && !closed; i++) {
  for (const p of ctx.pages()) {
    if (/console\.aws\.amazon\.com\/console\/home/.test(p.url()) && (await p.locator("#awsc-nav-header, [data-testid=awsc-nav-header], header").count().catch(() => 0))) { page = p; ready = true; break; }
  }
  if (ready) break;
  if (!ctx.pages().length) { page = await ctx.newPage().catch(() => null); await page?.goto(HOME).catch(() => {}); }
  await new Promise((r) => setTimeout(r, 5000));
}
if (!ready) { log(closed ? "Chrome window was closed — re-run to try again." : "Timed out waiting for login."); process.exit(1); }
await settle(page);
try {
  const ck = (await ctx.cookies()).find((c) => c.name === "aws-userInfo");
  accountId = decodeURIComponent(ck?.value || "").match(/::(\d{12}):/)?.[1] || null;
} catch {}
if (!accountId) accountId = (await page.evaluate(() => document.body.innerText.match(/\b(\d{4})-(\d{4})-(\d{4})\b/)?.slice(1).join(""))) || null;
log("Logged in. Account ID detected:", accountId ? "yes (will be masked)" : "NO — check screenshots for leaks");

// L0 — console shell
if (!seen.has("L0-home")) {
  seen.add("L0-home");
  await snap(page, "L0-shell/01-console-home", { url: "L0-home", depth: "L0" });
  for (const [name, sel] of [["services-menu", "[data-testid=awsc-nav-services-menu-button], #nav-servicesMenu, button:has-text('Services')"],
                             ["region-menu", "[data-testid=awsc-nav-regions-menu-button], #nav-regionMenu"],
                             ["notifications", "[data-testid=awsc-nav-notifications-button], button[aria-label*=otification]"],
                             ["help-menu", "[data-testid=awsc-nav-support-menu-button], button[aria-label=Help]"]]) {
    const b = page.locator(sel).first();
    if (await b.isVisible().catch(() => false)) {
      await b.click({ timeout: 5000 }).catch(() => {}); await page.waitForTimeout(1500);
      await snap(page, `L0-shell/02-${name}`, { url: `L0-${name}`, depth: "L0" });
      await page.keyboard.press("Escape").catch(() => {}); await page.waitForTimeout(500);
    }
  }
  const search = page.locator("[data-testid=awsc-concierge-input], input[placeholder*=Search]").first();
  if (await search.isVisible().catch(() => false)) {
    await search.fill("s3").catch(() => {}); await page.waitForTimeout(2000);
    await snap(page, "L0-shell/03-unified-search", { url: "L0-search", depth: "L0" });
    await search.fill("").catch(() => {}); await page.keyboard.press("Escape").catch(() => {});
  }
}

// Service directory
await page.goto("https://console.aws.amazon.com/console/services").catch(() => {});
await settle(page);
if (!seen.has("L0-services")) { seen.add("L0-services"); await snap(page, "L0-shell/04-all-services", { url: "L0-services", depth: "L0" }); }
const svcLinks = new Map();
for (const f of page.frames()) {
  for (const h of await f.evaluate(() => [...document.querySelectorAll("a[href]")].map((a) => a.href)).catch(() => [])) {
    const s = svcOf(h);
    if (/console\.aws\.amazon\.com/.test(h) && s && !["console", "billing-lite", "support"].includes(s) && !svcLinks.has(s) && !UNSAFE.test(h)) svcLinks.set(s, h);
  }
}
let services = [...svcLinks.entries()];
services.sort((a, b) => (TIER_A.has(b[0]) - TIER_A.has(a[0])) || a[0].localeCompare(b[0]));
if (TIER === "a") services = services.filter(([s]) => TIER_A.has(s));
if (ONLY) { services = services.filter(([s]) => ONLY.has(s)); log("ONLY: " + [...ONLY].join(",") + " -> found " + services.map(([s]) => s).join(",")); }
log(`${services.length} services (${services.filter(([s]) => TIER_A.has(s)).length} deep)`);
await writeFile(join(OUT, "services.json"), JSON.stringify(services, null, 2));

for (const [i, [svc, href]] of services.entries()) {
  log(`[${i + 1}/${services.length}] ${svc}`);
  try { await crawlService(page, svc, href, i); }
  catch (e) {
    if (e.message === "SESSION_EXPIRED") { log("Session expired — log in again in the window, then re-run (it resumes)."); break; }
    log("FAIL", svc, e.message.split("\n")[0]);
  }
}
log("done");
await ctx.close();
