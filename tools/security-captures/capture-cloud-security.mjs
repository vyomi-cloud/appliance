/* GCP / Azure console LIVE capture — hierarchical, read-only crawl + create-form pass,
 * using the user's own login in a visible Chrome window (one profile per cloud, so
 * AWS/GCP/Azure can run side by side).
 *
 *   CLOUD=gcp   node console_captures/_tools/capture-cloud-live.mjs
 *   CLOUD=azure node console_captures/_tools/capture-cloud-live.mjs
 *
 * Same contract as capture-aws-live.mjs + capture-aws-create.mjs:
 *   L0 shell → L1 service landing → L2 service nav / resources → L3 resource menus,
 *   every tab, and for Vyomi services every create form stepped with Next/tabs —
 *   never the final Create. A network guard aborts mutating API calls (blocked.log).
 * Emails, GUIDs (subscription/tenant ids) are masked. Resumable via manifest.jsonl.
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

const CLOUD = process.env.CLOUD;
const HERE = dirname(fileURLToPath(import.meta.url));
const OUT = process.env.CAPTURE_OUT || join(process.env.HOME, "Applications/simulator/console-captures", CLOUD, "live");
const PROFILE = join(process.env.HOME, ".vyomi-capture", `chrome-profile-${CLOUD}`);
const MANIFEST = join(OUT, "manifest.jsonl");
const MAX_A = +(process.env.MAX_A || 80), MAX_B = +(process.env.MAX_B || 12);

const UNSAFE = /sign-?out|logout|log-out|delete|terminate|remove|destroy|disable|shut-?down|close-?account|purge|revoke|detach|stop|restart|reboot|cancel|upgrade|activate/i;
const NEXT = /^(next|continue)\b/i;
const FINAL = /^(create|launch|submit|save|confirm|deploy|finish|apply|delete|add|publish|import|run|start|enable|register|attach|review and create|create .*)$/i;

const GCP = {
  home: "https://console.cloud.google.com/home/dashboard",
  ready: (u) => /console\.cloud\.google\.com/.test(u) && !/accounts\.google|signin/.test(u),
  directory: "https://console.cloud.google.com/products",
  key: (h) => { try { const u = new URL(h); if (u.hostname !== "console.cloud.google.com") return ""; const p = u.pathname.split("/").filter(Boolean); return ["security", "net-services", "net-security"].includes(p[0]) ? p.slice(0, 2).join("/") : (p[0] || ""); } catch { return ""; } },
  skipKeys: new Set(["", "home", "products", "welcome", "getting-started", "user-preferences", "marketplace", "support", "projectselector2", "projectcreate", "freetrial", "cloud-resource-manager"]),
  tierA: ["storage", "compute", "sql", "functions", "run", "firestore", "datastore", "pubsub", "security/kms", "security/secret-manager", "iam-admin",
    "networking", "net-security/firewall-manager", "apigateway", "logs", "monitoring", "kubernetes", "artifacts", "apis", "billing", "cloudshell", "eventarc", "cloudscheduler"],
  forms: ["storage/create-bucket", "compute/instancesAdd", "compute/instanceTemplates/add", "compute/disksAdd", "sql/instances/create;engine=PostgreSQL",
    "sql/instances/create;engine=MySQL", "functions/add", "run/create", "security/kms/keyring/create", "security/secret-manager/create",
    "iam-admin/serviceaccounts/create", "iam-admin/roles/create", "networking/networks/add", "net-security/firewall-manager/firewall-policies/add",
    "firestore/create-database", "kubernetes/auto/add", "artifacts/create-repo", "monitoring/alerting/policies/create", "eventarc/triggers/add",
    "cloudscheduler/jobs/new", "apigateway/apis/create"].map((p) => `https://console.cloud.google.com/${p}`),
  withCtx: (h, ctx) => { try { const u = new URL(h); if (ctx.project && !u.searchParams.get("project")) u.searchParams.set("project", ctx.project); return u.toString(); } catch { return h; } },
  isNav: "nav, [role=navigation], cfc-nav, [class*=cfc-sidebar], [class*=side-nav], mat-nav-list",
  // GCP reads also POST (entityServices, batch); block only REST writes + verb-style mutations.
  mutating: (m, url, body) => ["PUT", "PATCH", "DELETE"].includes(m)
    || (/googleapis\.com|clients6\.google\.com/.test(url) && m === "POST"
        && !/list|get|search|query|batch|graphql|entityServices|test|estimate|validate|lookup|aggregate|preview|fetch|suggest|check|describe|recommend|metadata|telemetry|log|csp|jserror|analytics|lint|count|resolve|read/i.test(new URL(url).pathname.split("/").slice(-2).join("/"))),
  // Every GCP page is project-scoped: wait until the user picks a project (or GCP_PROJECT is set).
  setup: async (page, ctx) => {
    ctx.project = process.env.GCP_PROJECT || new URL(page.url()).searchParams.get("project");
    if (!ctx.project) console.log("Select your project in the Chrome window (top-left project picker)…");
    for (let i = 0; i < 240 && !ctx.project; i++) {
      await page.waitForTimeout(5000);
      ctx.project = new URL(page.url()).searchParams.get("project");
    }
  },
};

const AZ_BROWSE = ["browse/Microsoft.Storage%2FStorageAccounts", "browse/Microsoft.Compute%2FVirtualMachines", "browse/Microsoft.Sql%2Fservers%2Fdatabases",
  "browse/Microsoft.Sql%2Fservers", "browse/Microsoft.DocumentDb%2FdatabaseAccounts", "browse/Microsoft.ServiceBus%2Fnamespaces", "browse/Microsoft.KeyVault%2Fvaults",
  "browse/Microsoft.Web%2Fsites/kind/functionapp", "browse/Microsoft.Web%2Fsites", "browse/Microsoft.Network%2FvirtualNetworks", "browse/Microsoft.Network%2FnetworkSecurityGroups",
  "browse/Microsoft.Network%2FpublicIPAddresses", "browse/resourcegroups", "browse/Microsoft.ContainerRegistry%2Fregistries", "browse/Microsoft.ContainerService%2FmanagedClusters",
  "browse/Microsoft.ApiManagement%2Fservice", "browse/Microsoft.EventGrid%2Ftopics", "browse/Microsoft.DBforPostgreSQL%2FflexibleServers",
  "view/Microsoft_Azure_Billing/SubscriptionsBladeV2", "view/Microsoft_AAD_IAM/ActiveDirectoryMenuBlade/~/Overview",
  "view/Microsoft_Azure_Monitoring/AzureMonitoringBrowseBlade/~/overview", "view/Microsoft_Azure_CostManagement/Menu/~/overview"];
const AZURE = {
  home: "https://portal.azure.com/#home",
  ready: (u) => /portal\.azure\.com/.test(u) && !/login\.microsoftonline|login\.live/.test(u),
  directory: "https://portal.azure.com/#allservices/category/All",
  // Service identity = the blade route in the hash (browse/<type> or view/<extension>/<blade>).
  key: (h) => { try { const u = new URL(h); if (u.hostname !== "portal.azure.com") return ""; const m = decodeURIComponent(u.hash).match(/^#(?:@[^/]+\/)?((?:browse|view)\/[^/]+(?:\/[^/~]+)?|create\/[^/?]+|resource)/); return m ? m[1].toLowerCase() : ""; } catch { return ""; } },
  skipKeys: new Set(["", "resource"]),
  tierA: AZ_BROWSE.map((b) => decodeURIComponent(b).match(/^((?:browse|view)\/[^/]+(?:\/[^/~]+)?)/)[1].toLowerCase()),
  seeds: AZ_BROWSE.map((b) => `https://portal.azure.com/#${b}`),
  forms: ["Microsoft.StorageAccount-ARM", "Microsoft.VirtualMachine-ARM", "Microsoft.SQLDatabase", "Microsoft.DocumentDB", "Microsoft.ServiceBus", "Microsoft.KeyVault",
    "Microsoft.FunctionApp", "Microsoft.WebSite", "Microsoft.VirtualNetwork-ARM", "Microsoft.NetworkSecurityGroup-ARM", "Microsoft.ResourceGroup",
    "Microsoft.ContainerRegistry", "Microsoft.AKS", "Microsoft.ApiManagement", "Microsoft.EventGridTopic", "Microsoft.PostgreSQLFlexibleServer"]
    .map((c) => `https://portal.azure.com/#create/${c}`),
  withCtx: (h) => h,
  isNav: "[role=tree], [role=navigation], nav, [class*=fxs-menu], [class*=ext-menu], [class*=azc-menu]",
  // ARM writes: PUT/PATCH/DELETE, batch bodies containing them, and POST actions other than reads/validation.
  mutating: (m, url, body) => ["PUT", "PATCH", "DELETE"].includes(m)
    || /"httpMethod"\s*:\s*"(PUT|PATCH|DELETE)"/i.test(body)
    || (m === "POST" && /management\.azure\.com/.test(url) && !/\/batch\b|validate|list(?!Keys|Secrets|ConnectionStrings)\w*|check\w*|query|providers\/Microsoft\.ResourceGraph|\/resources\b|preview|whatIf|calculate|forecast/i.test(new URL(url).pathname)),
  setup: async () => {},
};

const C = { gcp: GCP, azure: AZURE }[CLOUD];
if (!C) { console.error("CLOUD must be gcp or azure"); process.exit(1); }
// SECURITY=1: capture only the security backlog pages below (design paper section 13). URLs are from memory and
// unverified: a wrong one just captures an error page, and the crawl moves on. Edit the lists to add or fix pages.
const SEC = {
  gcp: ["security/command-center/overview", "net-security/securitypolicies/list", "security/service-perimeter/list", "security/binary-authorization/policy",
    "security/iap", "security/dlp", "security/privateca", "net-security/firewall-manager/firewall-policies/list", "iam-admin/orgpolicies/list",
    "iam-admin/analyzer", "iam-admin/audit", "security/kms", "security/secret-manager", "asset-inventory/overview"].map((x) => `https://console.cloud.google.com/${x}`),
  azure: ["view/Microsoft_Azure_Security/SecurityMenuBlade/~/0", "view/Microsoft_Azure_Policy/PolicyMenuBlade/~/Overview",
    "view/Microsoft_Azure_Security_Insights/WorkspaceSelectorBlade", "view/Microsoft_AAD_ConditionalAccess/ConditionalAccessBlade/~/Overview",
    "browse/Microsoft.Network%2FazureFirewalls", "browse/Microsoft.Network%2FfirewallPolicies",
    "browse/Microsoft.Network%2FApplicationGatewayWebApplicationFirewallPolicies", "browse/Microsoft.Network%2FFrontDoorWebApplicationFirewallPolicies",
    "browse/Microsoft.Network%2FddosProtectionPlans", "browse/Microsoft.Network%2FprivateEndpoints", "browse/Microsoft.KeyVault%2FmanagedHSMs",
    "browse/Microsoft.Purview%2Faccounts", "browse/Microsoft.KeyVault%2Fvaults", "browse/Microsoft.Network%2FnetworkSecurityGroups"].map((x) => `https://portal.azure.com/#${x}`),
};
if (process.env.SECURITY) { C.seeds = SEC[CLOUD]; C.tierA = C.seeds.map((u) => C.key(u)).filter(Boolean); C.forms = []; }
const log = (...a) => console.log(new Date().toISOString().slice(11, 19), CLOUD, ...a);
const slug = (s) => (s || "").replace(/[^a-z0-9]+/gi, "-").replace(/^-|-$/g, "").toLowerCase().slice(0, 70) || "page";
const isTierA = (k) => C.tierA.some((t) => k === t || k.startsWith(t + "/"));
const ctxInfo = {};
const seen = new Set();
if (existsSync(MANIFEST)) for (const l of (await readFile(MANIFEST, "utf8")).split("\n")) if (l) seen.add(JSON.parse(l).url);

async function settle(page) {
  await page.waitForLoadState("domcontentloaded", { timeout: 45000 }).catch(() => {});
  await page.waitForTimeout(3500);
  for (let i = 0; i < 12; i++) {
    const busy = await page.evaluate(() => !!document.querySelector("[class*=spinner]:not([hidden]), [class*=progress-bar], [aria-busy=true], .fxs-progress, mat-progress-bar")).catch(() => false);
    if (!busy) break;
    await page.waitForTimeout(800);
  }
}

async function mask(page) {
  for (const f of page.frames()) {
    await f.evaluate(() => {
      const pats = [[/\b[\w.+-]+@[\w-]+\.[\w.-]+\b/g, "user@example.com"], [/\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b/gi, "00000000-0000-0000-0000-000000000000"]];
      const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
      for (let n; (n = w.nextNode());) { let t = n.nodeValue; const o = t; for (const [p, r] of pats) t = t.replace(p, r); if (t !== o) n.nodeValue = t; }
    }).catch(() => {});
  }
}

async function snap(page, rel, meta) {
  const file = join(OUT, rel);
  await mkdir(dirname(file), { recursive: true });
  await mask(page);
  await page.screenshot({ path: file + ".png", fullPage: true, timeout: 60000 }).catch(() => page.screenshot({ path: file + ".png" }).catch(() => {}));
  const text = (await Promise.all(page.frames().map((f) => f.evaluate(() => document.body?.innerText || "").catch(() => "")))).join("\n\n")
    .replace(/\b[\w.+-]+@[\w-]+\.[\w.-]+\b/g, "user@example.com").replace(/\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b/gi, "00000000-0000-0000-0000-000000000000");
  await writeFile(file + ".txt", text);
  await appendFile(MANIFEST, JSON.stringify({ ...meta, file: rel + ".png", title: await page.title().catch(() => "") }) + "\n");
}

async function linksOf(page) {
  const all = [];
  for (const f of page.frames()) {
    all.push(...await f.evaluate((navSel) => [...document.querySelectorAll("a[href]")].map((a) => ({
      href: a.href, text: (a.innerText || a.getAttribute("aria-label") || a.title || "").trim().split("\n")[0].slice(0, 80),
      nav: !!a.closest(navSel),
    })), C.isNav).catch(() => []));
  }
  return all.filter((l) => l.href.startsWith("https://") && !UNSAFE.test(l.href + " " + l.text) && !/skip to/i.test(l.text));
}

async function tabs(page, rel, meta) {
  for (const f of page.frames()) {
    const t = f.locator("[role=tab]");
    const n = Math.min(await t.count().catch(() => 0), 15);
    for (let i = 0; i < n; i++) {
      const tab = t.nth(i);
      if (!(await tab.isVisible().catch(() => false))) continue;
      const label = ((await tab.innerText().catch(() => "")) || `tab${i}`).trim().split("\n")[0];
      if (UNSAFE.test(label) || (i === 0 && (await tab.getAttribute("aria-selected").catch(() => null)) === "true")) continue;
      await tab.click({ timeout: 5000 }).catch(() => {});
      await page.waitForTimeout(2000);
      await snap(page, `${rel}--tab-${String(i + 1).padStart(2, "0")}-${slug(label)}`, { ...meta, tab: label });
    }
    if (n) break;
  }
}

async function visit(page, url, rel, meta) {
  const u = C.withCtx(url, ctxInfo);
  if (seen.has(u)) return false;
  seen.add(u);
  await page.goto(u, { waitUntil: "domcontentloaded", timeout: 60000 }).catch(() => {});
  await settle(page);
  if (!C.ready(page.url())) throw new Error("SESSION_EXPIRED");
  await snap(page, rel, { url: u, ...meta });
  await tabs(page, rel, { url: u, ...meta });
  log(meta.depth, rel);
  return true;
}

async function expandAll(page) {
  for (let round = 0; round < 3; round++) {
    let clicked = 0;
    for (const f of page.frames()) {
      const xs = f.locator("[aria-expanded=false]:not([aria-haspopup]):not([role=combobox]):not([role=menuitem]):not([role=treeitem]):not([role=tab])");
      const n = Math.min(await xs.count().catch(() => 0), 25);
      for (let i = 0; i < n; i++) {
        const x = xs.nth(i);
        const label = ((await x.innerText().catch(() => "")) || "").trim();
        if (!(await x.isVisible().catch(() => false)) || FINAL.test(label) || UNSAFE.test(label) || !label || label.length > 80) continue;
        if (await x.evaluate((el) => !!el.closest("header, nav, [role=navigation], [role=banner], .fxs-topbar, [class*=cfc-platform-bar]")).catch(() => true)) continue;
        await x.click({ timeout: 3000 }).catch(() => {}); clicked++;
      }
    }
    if (!clicked) break;
    await page.waitForTimeout(1000);
  }
}

async function captureForm(page, url, idx) {
  const u = C.withCtx(url, ctxInfo);
  if (seen.has(u)) return;
  seen.add(u);
  const dir = `C-forms/${String(idx).padStart(2, "0")}-${slug(url.replace(/^https:\/\/[^/]+\/#?/, ""))}`;
  await page.goto(u, { waitUntil: "domcontentloaded", timeout: 60000 }).catch(() => {});
  await settle(page);
  if (!C.ready(page.url())) throw new Error("SESSION_EXPIRED");
  await snap(page, `${dir}/step-1`, { url: u, depth: "CREATE", step: 1 });
  await expandAll(page);
  await snap(page, `${dir}/step-1-expanded`, { url: u + "#expanded", depth: "CREATE", step: 1 });
  await tabs(page, `${dir}/step-1`, { url: u, depth: "CREATE" });   // Azure create wizards are tabbed
  for (let step = 2; step <= 10; step++) {
    let next = null;
    for (const f of page.frames()) {
      const b = f.getByRole("button", { name: NEXT }).last();
      if (await b.isVisible().catch(() => false) && await b.isEnabled().catch(() => false)) { next = b; break; }
    }
    if (!next) break;
    const before = await page.evaluate(() => location.href + "|" + document.body.innerText.length).catch(() => "");
    await next.click({ timeout: 5000 }).catch(() => {});
    await settle(page);
    await expandAll(page);
    await snap(page, `${dir}/step-${step}`, { url: `${u}#step${step}`, depth: "CREATE", step });
    if ((await page.evaluate(() => location.href + "|" + document.body.innerText.length).catch(() => "")) === before) break;
  }
  log("form", dir);
}

async function crawlService(page, key, start) {
  const deep = isTierA(key);
  const budget = deep ? MAX_A : MAX_B;
  const dir = `${deep ? "A" : "B"}-${slug(key)}`;
  let count = 0, n = 0;
  const id = () => String(++n).padStart(3, "0");
  if (!(await visit(page, start, `${dir}/${id()}-L1-landing`, { svc: key, depth: "L1" }))) return;
  count++;
  const ls = await linksOf(page);
  const nav = ls.filter((l) => l.nav && C.key(l.href) === key);
  // Resource links (Azure resource blades; GCP resource detail pages under the same product).
  const res = ls.filter((l) => !l.nav && (CLOUD === "azure" ? /\/resource\//.test(l.href) : C.key(l.href) === key)).slice(0, deep ? 4 : 2);
  const l3 = [];
  for (const l of [...nav, ...res]) {
    if (count >= budget) break;
    if (await visit(page, l.href, `${dir}/${id()}-L2-${slug(l.text)}`, { svc: key, depth: "L2", parent: start, label: l.text })) {
      count++;
      if (deep) {
        const base = CLOUD === "azure" ? decodeURIComponent(l.href).match(/\/resource(\/subscriptions\/[^/]+\/resource[gG]roups\/[^/]+\/providers\/[^/]+\/[^/]+\/[^/]+)/)?.[1] : null;
        for (const c of await linksOf(page)) {
          if (base ? decodeURIComponent(c.href).includes(base) : (!c.nav && C.key(c.href) === key)) l3.push({ ...c, parent: l.href });
        }
      }
    }
  }
  const per = {};
  for (const c of l3) {
    if (count >= budget) break;
    per[c.parent] = (per[c.parent] || 0) + 1;
    if (per[c.parent] > (CLOUD === "azure" ? 30 : 4)) continue;
    if (await visit(page, c.href, `${dir}/${id()}-L3-${slug(c.text)}`, { svc: key, depth: "L3", parent: c.parent, label: c.text })) count++;
  }
}

await mkdir(OUT, { recursive: true });
const ctx = await chromium.launchPersistentContext(PROFILE, {
  channel: "chrome", headless: false, viewport: { width: 1440, height: 900 },
  args: ["--disable-blink-features=AutomationControlled"],
});
let closed = false;
ctx.on("close", () => { closed = true; });
await ctx.route("**/*", async (route) => {
  const r = route.request(), m = r.method();
  if (m === "GET" || m === "HEAD" || m === "OPTIONS") return route.continue();
  let bad = false;
  try { bad = C.mutating(m, r.url(), (r.postData() || "").slice(0, 8000)); } catch {}
  if (bad && !/telemetry|clienttelemetry|\/log\b|jserror|csp|analytics|play\.google\.com\/log|browser\.events|dc\.services\.visualstudio|monitor\.azure\.com\/v2\/track/i.test(r.url())) {
    await appendFile(join(OUT, "blocked.log"), `${new Date().toISOString()} BLOCKED ${m} ${r.url().slice(0, 220)}\n`).catch(() => {});
    return route.abort("blockedbyclient");
  }
  return route.continue();
});
ctx.on("page", (p) => p.on("dialog", (d) => d.dismiss().catch(() => {})));
let page = ctx.pages()[0] || (await ctx.newPage());
page.on("dialog", (d) => d.dismiss().catch(() => {}));
await page.goto(C.home).catch(() => {});

log("Waiting for you to log in in the Chrome window (up to 20 min)…");
let ready = false;
for (let i = 0; i < 240 && !closed; i++) {
  for (const p of ctx.pages()) if (C.ready(p.url()) && (await p.evaluate(() => document.body?.innerText.length > 200).catch(() => false))) { page = p; ready = true; break; }
  if (ready) break;
  if (!ctx.pages().length) { page = await ctx.newPage().catch(() => null); await page?.goto(C.home).catch(() => {}); }
  await new Promise((r) => setTimeout(r, 5000));
}
if (!ready) { log(closed ? "Chrome window closed — re-run." : "Timed out waiting for login."); process.exit(1); }
await settle(page);
await C.setup(page, ctxInfo);
log("Logged in.", ctxInfo.project ? `project=${ctxInfo.project}` : "");

if (!seen.has("L0-home")) { seen.add("L0-home"); await snap(page, "L0-shell/01-home", { url: "L0-home", depth: "L0" }); }
await page.goto(C.withCtx(C.directory, ctxInfo)).catch(() => {});
await settle(page);
if (!seen.has("L0-directory")) { seen.add("L0-directory"); await snap(page, "L0-shell/02-all-services", { url: "L0-directory", depth: "L0" }); }

const svc = new Map();
for (const s of C.seeds || C.tierA.map((k) => `https://console.cloud.google.com/${k}`)) { const k = C.key(s); if (k && !svc.has(k)) svc.set(k, s); }
if (!process.env.SECURITY) for (const l of await linksOf(page)) { const k = C.key(l.href); if (!C.skipKeys.has(k) && !svc.has(k)) svc.set(k, l.href); }
let services = [...svc.entries()].sort((a, b) => (isTierA(b[0]) - isTierA(a[0])) || a[0].localeCompare(b[0]));
log(`${services.length} services (${services.filter(([k]) => isTierA(k)).length} deep)`);
await writeFile(join(OUT, "services.json"), JSON.stringify(services, null, 2));

// Create forms first — they're the highest-value captures for the Vyomi services.
for (const [i, f] of C.forms.entries()) {
  try { await captureForm(page, f, i + 1); }
  catch (e) { if (e.message === "SESSION_EXPIRED") { log("Session expired — log in again and re-run."); process.exit(2); } log("FAIL form", f, e.message.split("\n")[0]); }
}
for (const [i, [k, href]] of services.entries()) {
  log(`[${i + 1}/${services.length}] ${k}`);
  try { await crawlService(page, k, href); }
  catch (e) { if (e.message === "SESSION_EXPIRED") { log("Session expired — log in again and re-run."); break; } log("FAIL", k, e.message.split("\n")[0]); }
}
log("done");
await ctx.close();
