/* Nano endpoint-URL audit: every user-facing URL the simulator hands out THROUGH THE NANO SERVICE WORKER (/_wire) must be on the
 * local relay (127.0.0.1:8090), never a real cloud host. scripts/check_endpoint_urls.py probes the router directly with a Host header it
 * sets itself, so it cannot see the service-worker path (which has no Host) - this does.
 *
 * Verdicts per probe:  PASS (relay host, no real host)  |  FAIL (real cloud host, or neither)  |  NOT-DRIVEN (call errored / field absent -> NO verdict,
 * never counted as a pass).  Exit 1 on any FAIL; with STRICT=1 also on any NOT-DRIVEN.
 * Env: NANO_DIR (=<repo>/wasm).  Output: a markdown table. */
import { chromium, sleep, startServer } from "./lib.mjs";

const RELAY = "127.0.0.1:8090";
const REAL = /(amazonaws\.com|googleapis\.com|windows\.net|\.azure\.com|azurewebsites\.net|cloudapp\.azure|run\.app|cloudfront\.net|cloudfunctions\.net|azurecr\.io|documents\.azure\.com|vault\.azure\.net)/;

const { server: srv, base: BASE } = await startServer();
const b = await chromium.launch(); const p = await b.newPage();
const first = p.waitForResponse((r) => r.url().includes("/_wire/") && r.status() < 500, { timeout: 120000 }).catch(() => null);
await p.goto(BASE + "/v4/aws/#/sqs/home", { waitUntil: "domcontentloaded", timeout: 120000 }); await first; await sleep(3000);

const scope = (svc) => `AWS4-HMAC-SHA256 Credential=AKIAFAKE/20260101/us-east-1/${svc}/aws4_request, SignedHeaders=host, Signature=x`;
/** one /_wire request from inside the page (=> through the service worker, exactly like the console) */
const wire = (method, path, { svc = "", headers = {}, body = null, query = "" } = {}) => p.evaluate(async ([method, path, svc, headers, body, query, A]) => {
  const h = { ...headers }; if (svc && !h.Authorization) h.Authorization = A;
  const r = await fetch("/_wire" + path + (query ? "?" + query : ""), { method, headers: h, body: method === "GET" || method === "HEAD" ? undefined : body });
  return { status: r.status, text: await r.text() };
}, [method, path, svc, headers, body, query, svc ? scope(svc) : ""]);
const json = (svc, target, ver, bd) => wire("POST", "/", { svc, headers: { "Content-Type": `application/x-amz-json-${ver}`, "X-Amz-Target": target }, body: JSON.stringify(bd) });
const form = (svc, action, ver, params) => wire("POST", "/", { svc, headers: { "Content-Type": "application/x-www-form-urlencoded" }, body: new URLSearchParams({ Action: action, Version: ver, ...params }).toString() });
const rest = (svc, method, path, bd, ct = "application/json", query = "") => wire(method, path, { svc, headers: { "Content-Type": ct }, body: bd == null ? null : (typeof bd === "string" ? bd : JSON.stringify(bd)), query });
const J = (r) => { try { return JSON.parse(r.text); } catch { return null; } };
const X = (r, tag) => { const m = r.text.match(new RegExp(`<${tag}>([^<]*)</${tag}>`)); return m ? m[1] : ""; };
const ok = (r) => r.status >= 200 && r.status < 300;

const rows = [];
const verdict = (name, r, value) => {
  let v, detail = value || "";
  if (r && !ok(r)) { v = "NOT-DRIVEN"; detail = `HTTP ${r.status}: ${r.text.replace(/\s+/g, " ").slice(0, 110)}`; }
  else if (!value) { v = r ? "FAIL" : "NOT-DRIVEN"; detail = "call succeeded but the URL/endpoint field is empty or missing"; }
  else if (REAL.test(value)) v = "FAIL";
  else if (value.includes(RELAY)) v = "PASS";
  else v = "FAIL";
  rows.push([v, name, detail]);
};
const run = async (name, fn) => { try { await fn(); } catch (e) { rows.push(["NOT-DRIVEN", name, "script error: " + String(e.message || e).slice(0, 110)]); } };
const id = String(Date.now() % 1e6);

// ── AWS ────────────────────────────────────────────────────────────────────
await run("SQS CreateQueue -> QueueUrl", async () => { const r = await json("sqs", "AmazonSQS.CreateQueue", "1.0", { QueueName: "au" + id }); verdict("SQS CreateQueue -> QueueUrl", r, J(r)?.QueueUrl); });
await run("SQS ListQueues -> QueueUrls", async () => { const r = await json("sqs", "AmazonSQS.ListQueues", "1.0", {}); verdict("SQS ListQueues -> QueueUrls[0]", r, (J(r)?.QueueUrls || [])[0]); });
await run("SNS notification UnsubscribeURL / SigningCertURL", async () => {
  const q = J(await json("sqs", "AmazonSQS.CreateQueue", "1.0", { QueueName: "aun" + id }))?.QueueUrl;
  const t = X(await form("sns", "CreateTopic", "2010-03-31", { Name: "aut" + id }), "TopicArn");
  const qa = J(await json("sqs", "AmazonSQS.GetQueueAttributes", "1.0", { QueueUrl: q, AttributeNames: ["QueueArn"] }))?.Attributes?.QueueArn;
  await form("sns", "Subscribe", "2010-03-31", { TopicArn: t, Protocol: "sqs", Endpoint: qa });
  await form("sns", "Publish", "2010-03-31", { TopicArn: t, Message: "hi" });
  const m = await json("sqs", "AmazonSQS.ReceiveMessage", "1.0", { QueueUrl: q, MaxNumberOfMessages: 1, WaitTimeSeconds: 1 });
  let env = null; try { env = JSON.parse(J(m)?.Messages?.[0]?.Body || "null"); } catch {}
  verdict("SNS notification UnsubscribeURL", m, env?.UnsubscribeURL); verdict("SNS notification SigningCertURL", m, env?.SigningCertURL);
});
await run("API Gateway", async () => {
  const a = J(await rest("apigateway", "POST", "/restapis", { name: "au" + id })); await rest("apigateway", "POST", `/restapis/${a?.id}/deployments`, { stageName: "prod" });
  const s = await rest("apigateway", "GET", `/restapis/${a?.id}/stages/prod`); verdict("API Gateway stage invokeUrl", s, J(s)?.invokeUrl);
  const o = await rest("apigateway", "GET", `/restapis/${a?.id}/stages/prod/exports/oas30`); verdict("API Gateway OpenAPI export servers[0].url", o, (J(o)?.servers || [{}])[0]?.url);
});
await run("ECR repositoryUri", async () => { const r = await json("ecr", "AmazonEC2ContainerRegistry_V20150921.CreateRepository", "1.1", { repositoryName: "au" + id }); verdict("ECR CreateRepository repositoryUri", r, J(r)?.repository?.repositoryUri); });
await run("OpenSearch domain Endpoint", async () => { await rest("es", "POST", "/2021-01-01/opensearch/domain", { DomainName: "au" + id }); const r = await rest("es", "GET", `/2021-01-01/opensearch/domain/au${id}`); verdict("OpenSearch domain Endpoint", r, J(r)?.DomainStatus?.Endpoint); });
await run("CloudFront DomainName", async () => {
  const xml = `<DistributionConfig xmlns="http://cloudfront.amazonaws.com/doc/2020-05-31/"><CallerReference>au${id}</CallerReference><Comment>au</Comment><Enabled>true</Enabled>` +
    `<Origins><Quantity>1</Quantity><Items><Origin><Id>o1</Id><DomainName>b${id}.s3.amazonaws.com</DomainName><S3OriginConfig><OriginAccessIdentity></OriginAccessIdentity></S3OriginConfig></Origin></Items></Origins>` +
    `<DefaultCacheBehavior><TargetOriginId>o1</TargetOriginId><ViewerProtocolPolicy>allow-all</ViewerProtocolPolicy><ForwardedValues><QueryString>false</QueryString><Cookies><Forward>none</Forward></Cookies></ForwardedValues><MinTTL>0</MinTTL></DefaultCacheBehavior></DistributionConfig>`;
  const r = await rest("cloudfront", "POST", "/2020-05-31/distribution", xml, "application/xml"); verdict("CloudFront distribution DomainName", r, X(r, "DomainName"));
});
await run("ALB DNSName", async () => {
  const vpc = X(await form("ec2", "CreateVpc", "2016-11-15", { CidrBlock: "10.9.0.0/16" }), "vpcId");
  const s1 = X(await form("ec2", "CreateSubnet", "2016-11-15", { VpcId: vpc, CidrBlock: "10.9.1.0/24", AvailabilityZone: "us-east-1a" }), "subnetId");
  const s2 = X(await form("ec2", "CreateSubnet", "2016-11-15", { VpcId: vpc, CidrBlock: "10.9.2.0/24", AvailabilityZone: "us-east-1b" }), "subnetId");
  const r = await form("elasticloadbalancing", "CreateLoadBalancer", "2015-12-01", { Name: "au" + id, "Subnets.member.1": s1, "Subnets.member.2": s2 });
  verdict("ELBv2 CreateLoadBalancer DNSName", r, X(r, "DNSName"));
});

// ── GCP ────────────────────────────────────────────────────────────────────
await run("GCS", async () => {
  const mk = await rest("", "POST", "/storage/v1/b", { name: "au" + id }, "application/json", "project=nano-project"); if (!ok(mk)) { verdict("GCS bucket selfLink", mk, ""); return; }
  const o = J(await wire("POST", "/upload/storage/v1/b/au" + id + "/o", { headers: { "Content-Type": "text/plain" }, body: "hi", query: "uploadType=media&name=a.txt" }));
  const g = await rest("", "GET", "/storage/v1/b/au" + id); verdict("GCS bucket selfLink", g, J(g)?.selfLink); verdict("GCS object mediaLink", g, o?.mediaLink);
});
await run("Cloud Run", async () => {
  const c = await rest("", "POST", "/v2/projects/nano-project/locations/us-central1/services", { template: { containers: [{ image: "us-docker.pkg.dev/cloudrun/container/hello" }] } }, "application/json", "serviceId=au" + id);
  await sleep(1500); const g = await rest("", "GET", `/v2/projects/nano-project/locations/us-central1/services/au${id}`);
  verdict("Cloud Run service uri", ok(g) ? g : c, J(g)?.uri);
});

// ── Azure ──────────────────────────────────────────────────────────────────
await run("Azure ARM", async () => {
  const subs = J(await wire("GET", "/subscriptions", { query: "api-version=2020-01-01" })); const sid = subs?.value?.[0]?.subscriptionId;
  if (!sid) { rows.push(["NOT-DRIVEN", "Azure ARM probes", "no subscription listed"]); return; }
  const rg = `/subscriptions/${sid}/resourceGroups/au${id}`; const arm = (m, path, bd, v) => rest("", m, path, bd, "application/json", "api-version=" + v);
  await arm("PUT", rg, { location: "eastus" }, "2021-04-01");
  const sa = await arm("PUT", `${rg}/providers/Microsoft.Storage/storageAccounts/au${id}`, { location: "eastus", sku: { name: "Standard_LRS" }, kind: "StorageV2" }, "2023-01-01");
  verdict("Azure Storage primaryEndpoints.blob", sa, J(sa)?.properties?.primaryEndpoints?.blob);
  const cd = await arm("PUT", `${rg}/providers/Microsoft.DocumentDB/databaseAccounts/au${id}`, { location: "eastus", kind: "GlobalDocumentDB", properties: { databaseAccountOfferType: "Standard", locations: [{ locationName: "East US", failoverPriority: 0 }] } }, "2023-04-15");
  await sleep(1500); const cg = await arm("GET", `${rg}/providers/Microsoft.DocumentDB/databaseAccounts/au${id}`, null, "2023-04-15");
  verdict("Cosmos DB documentEndpoint", ok(cg) ? cg : cd, J(cg)?.properties?.documentEndpoint);
  const plan = await arm("PUT", `${rg}/providers/Microsoft.Web/serverfarms/au${id}`, { location: "eastus", sku: { name: "B1" } }, "2022-03-01");
  const site = await arm("PUT", `${rg}/providers/Microsoft.Web/sites/au${id}`, { location: "eastus", properties: { serverFarmId: J(plan)?.id } }, "2022-03-01");
  verdict("App Service defaultHostName", site, J(site)?.properties?.defaultHostName);
});

await b.close(); try { srv.close(); } catch {}
const c = (v) => rows.filter((r) => r[0] === v).length;
// One "PASS <probe>" / "FAIL <probe>" line per probe: run_suites.py scores a suite from these (its PASS regex does not match the
// markdown table rows below, so a 16/16 run was reported as "NO CHECKS RAN" = red).
for (const [v, n, d] of rows) if (v === "PASS" || v === "FAIL") console.log(`${v} ${n}: ${String(d).slice(0, 160)}`);
console.log("\n## Nano endpoint-URL audit (through the service worker)\n\n| Verdict | Probe | Value / detail |\n|---|---|---|");
for (const [v, n, d] of rows) console.log(`| ${v === "PASS" ? "✅ PASS" : v === "FAIL" ? "❌ FAIL" : "⚪ NOT-DRIVEN"} | ${n} | ${String(d).replace(/\|/g, "\\|")} |`);
console.log(`\n${c("PASS")} pass, ${c("FAIL")} fail, ${c("NOT-DRIVEN")} not driven (no verdict)`);
process.exit(c("FAIL") || (process.env.STRICT && c("NOT-DRIVEN")) ? 1 : 0);
