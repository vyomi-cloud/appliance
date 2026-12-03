/* Console Home — the widget dashboard of the native console, on live Vyomi data only:
 * every number and status comes from a real call (native wire or Vyomi's event log);
 * the layout (which widgets show) is a per-browser preference. */
import { useEffect, useState } from "react";
import ContentLayout from "@cloudscape-design/components/content-layout";
import Header from "@cloudscape-design/components/header";
import Container from "@cloudscape-design/components/container";
import Grid from "@cloudscape-design/components/grid";
import Link from "@cloudscape-design/components/link";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import SpaceBetween from "@cloudscape-design/components/space-between";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import ColumnLayout from "@cloudscape-design/components/column-layout";
import Modal from "@cloudscape-design/components/modal";
import Checkbox from "@cloudscape-design/components/checkbox";
import Table from "@cloudscape-design/components/table";
import { vy } from "../../common/VyomiMark.jsx";
import { byId, SERVICES } from "../services/registry.js";
import ServiceIcon from "../../common/icons/ServiceIcon.jsx";

/** A service's icon followed by its console link (Console Home lists, All services). */
const SvcLink = ({ s, size = 20, fontSize }) => (
  <span style={{ display: "inline-flex", alignItems: "center", gap: 8, minWidth: 0 }}>
    <ServiceIcon cloud="aws" id={s.icon || s.id} category={s.category} size={size} />
    <Link href={`#/${s.id}`} onFollow={follow} fontSize={fontSize}>{s.title}</Link>
  </span>
);
import { follow } from "../../common/router.js";
import { awsJson, awsQuery, awsRest, asList, getRegion, s3, WIRE_BASE, probeWithRetry } from "../../common/wire.js";
import { useAsync } from "../../common/useAsync.js";
import { fmtDate } from "../kit/common.jsx";
import Tabs from "@cloudscape-design/components/tabs";
import CopyToClipboard from "@cloudscape-design/components/copy-to-clipboard";
import { sdkEndpoint } from "../../common/connect.js";

const store = {
  get: (k, d) => { try { return JSON.parse(localStorage.getItem(`vyomi.v4.${k}`)) ?? d; } catch { return d; } },
  set: (k, v) => { try { localStorage.setItem(`vyomi.v4.${k}`, JSON.stringify(v)); } catch {} },
};

export function recordVisit(id) {
  const recent = store.get("recent", []).filter((x) => x !== id);
  store.set("recent", [id, ...recent].slice(0, 12));
}

// One real, cheap native call per service: proves it is up AND counts its resources.
const PROBES = {
  s3: async () => asList((await s3("GET", "/")).ListAllMyBucketsResult?.Buckets?.Bucket).length,
  dynamodb: async () => (await awsJson("dynamodb", "DynamoDB_20120810.ListTables", {})).TableNames?.length || 0,
  sqs: async () => (await awsJson("sqs", "AmazonSQS.ListQueues", {})).QueueUrls?.length || 0,
  sns: async () => asList((await awsQuery("sns", "ListTopics", {}, { version: "2010-03-31" })).ListTopicsResponse?.ListTopicsResult?.Topics?.member).length,
  kms: async () => (await awsJson("kms", "TrentService.ListKeys", {}, { version: "1.1" })).Keys?.length || 0,
  secretsmanager: async () => (await awsJson("secretsmanager", "secretsmanager.ListSecrets", {}, { version: "1.1" })).SecretList?.length || 0,
  iam: async () => asList((await awsQuery("iam", "ListRoles", {}, { version: "2010-05-08" })).ListRolesResponse?.ListRolesResult?.Roles?.member).length,
};
const RESOURCE_NOUN = { s3: "buckets", dynamodb: "tables", sqs: "queues", sns: "topics", kms: "keys", secretsmanager: "secrets", iam: "roles" };

function useProbes() {
  return useAsync(() => probeWithRetry(Object.keys(PROBES), async (id) => {
    const t = performance.now();
    try { return { id, ok: true, count: await PROBES[id](), ms: Math.round(performance.now() - t) }; }
    catch (e) { return { id, ok: false, error: e.code || e.message, ms: Math.round(performance.now() - t) }; }
  }), []);
}

const WIDGETS = [
  { id: "recent", title: "Recently visited" },
  { id: "welcome", title: "Welcome to Vyomi" },
  { id: "health", title: "Vyomi health" },
  { id: "resources", title: "Resources" },
  { id: "activity", title: "Recent activity" },
  { id: "connect", title: "Connect your SDK or CLI" },
];
const DEFAULT_LAYOUT = WIDGETS.map((w) => w.id);

// Inside the Board, BoardItem draws the header/footer; a widget body renders only its content.
function Widget({ children }) {
  return <>{children}</>;
}

function RecentWidget() {
  const recent = store.get("recent", []).map((id) => byId[id]).filter(Boolean);
  return (
    <Widget title="Recently visited" actions={<Button href="#/services" onFollow={follow}>All services</Button>}>
      {recent.length ? (
        <ColumnLayout columns={2} variant="text-grid">
          {recent.map((s) => <SvcLink key={s.id} s={s} />)}
        </ColumnLayout>
      ) : <Box color="text-body-secondary">No recently visited services. Explore one of the services below to get started.</Box>}
    </Widget>
  );
}

function WelcomeWidget() {
  return (
    <Widget title="Welcome to Vyomi">
      <SpaceBetween size="s">
        <Box variant="p">Everything here runs against your local Vyomi simulator — the same native APIs your SDKs and CLI use.</Box>
        <Link href="#/s3/create" onFollow={follow}>Create an S3 bucket</Link>
        <Link href="#/dynamodb/create-table" onFollow={follow}>Create a DynamoDB table</Link>
        <Link href="#/services" onFollow={follow}>Browse all services</Link>
      </SpaceBetween>
    </Widget>
  );
}

function HealthWidget({ probes }) {
  const rows = probes.data || [];
  const up = rows.filter((r) => r.ok).length;
  return (
    <Widget title="Vyomi health" actions={<Button iconName="refresh" ariaLabel="Refresh" onClick={probes.reload} />}
      footer={<Box textAlign="center" color="text-body-secondary" variant="small">Each status is a live API call to the service in region {getRegion()}.</Box>}>
      {probes.loading ? <StatusIndicator type="loading">Checking services</StatusIndicator> : (
        <SpaceBetween size="xs">
          <Box><Box variant="awsui-key-label">Services responding</Box><Box fontSize="display-l" fontWeight="bold">{up}/{rows.length}</Box></Box>
          {rows.filter((r) => !r.ok).map((r) => <StatusIndicator key={r.id} type="error">{byId[r.id]?.title || r.id}: {r.error}</StatusIndicator>)}
          {up === rows.length && <StatusIndicator type="success">All probed services are operational</StatusIndicator>}
        </SpaceBetween>
      )}
    </Widget>
  );
}

function ResourcesWidget({ probes }) {
  return (
    <Widget title="Resources" actions={<Button iconName="refresh" ariaLabel="Refresh" onClick={probes.reload} />}>
      <Table variant="embedded" loading={probes.loading} items={(probes.data || []).filter((r) => r.ok)}
        columnDefinitions={[
          { id: "svc", header: "Service", cell: (r) => byId[r.id] ? <SvcLink s={byId[r.id]} size={16} /> : <Link href={`#/${r.id}`} onFollow={follow}>{r.id}</Link> },
          { id: "n", header: "Resources", cell: (r) => `${r.count} ${RESOURCE_NOUN[r.id]}` },
          { id: "ms", header: "Latency", cell: (r) => `${r.ms} ms` },
        ]}
        empty={<Box textAlign="center">No services responded</Box>} />
    </Widget>
  );
}

function ActivityWidget() {
  // Vyomi's own event log (appliance: {events:[{at,event,detail}]}; Nano: {events:[{ts,service,action,resource}]}).
  const ev = useAsync(async () => {
    const base = WIRE_BASE.replace(/\/_wire$/, "");
    const r = await fetch(`${base}/api/cloudsim/events?limit=8`);
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const d = await r.json();
    return (d.events || []).slice(0, 8).map((e) => ({
      when: e.at || e.ts,
      what: e.event || [e.provider, e.service, e.action].filter(Boolean).join("."),
      resource: e.detail?.name || e.resource || e.detail?.resource_id || "",
    }));
  }, []);
  return (
    <Widget title="Recent activity" actions={<Button iconName="refresh" ariaLabel="Refresh" onClick={ev.reload} />}>
      <Table variant="embedded" loading={ev.loading} items={ev.data || []}
        columnDefinitions={[
          { id: "w", header: "Time", cell: (e) => fmtDate(e.when) },
          { id: "a", header: "Event", cell: (e) => e.what },
          { id: "r", header: "Resource", cell: (e) => e.resource || "-" },
        ]}
        empty={<Box textAlign="center" color="inherit">{ev.error ? `Event log unavailable (${ev.error.message})` : "No activity yet"}</Box>} />
    </Widget>
  );
}

function Snippet({ code, label, before }) {
  return (
    <div style={{ position: "relative" }}>
      <Box variant="code" display="block" padding="s">
        <pre style={{ margin: 0, whiteSpace: "pre", overflowX: "auto", fontSize: 12, lineHeight: 1.5, paddingRight: before ? 64 : 28 }}>{code}</pre>
      </Box>
      <div style={{ position: "absolute", top: 4, right: 4, display: "flex", alignItems: "center", gap: 2 }}>
        {before}
        <CopyToClipboard variant="icon" textToCopy={code} copyButtonAriaLabel={`Copy ${label}`} copySuccessText="Copied" copyErrorText="Couldn't copy" />
      </div>
    </div>
  );
}

/** "Test" for the AWS CLI tab: sends the exact calls the two commands make (S3 ListBuckets, DynamoDB ListTables, signed the way the CLI signs
 *  them) to the same endpoint and says what is wrong if they would fail. A browser cannot run the real CLI, but the request on the wire is the same. */
async function testAwsCli(url, region) {
  const amz = new Date().toISOString().replace(/[-:]|\.\d{3}/g, "");
  const auth = (svc) => `AWS4-HMAC-SHA256 Credential=test/${amz.slice(0, 8)}/${region}/${svc}/aws4_request, SignedHeaders=host;x-amz-date, Signature=${"0".repeat(64)}`;
  const run = async (label, svc, init, ok) => {
    const t0 = performance.now();
    try {
      const r = await fetch(url.replace(/\/$/, "") + "/", { signal: AbortSignal.timeout(20000), ...init, headers: { "x-amz-date": amz, authorization: auth(svc), ...init.headers } });
      const txt = await r.text(), ms = Math.round(performance.now() - t0);
      if (r.ok && ok(txt)) return { ok: true, label, detail: `HTTP ${r.status}, ${ms} ms` };
      if (r.status === 503) return { ok: false, label, detail: "the tunnel is running but no Vyomi tab is connected to it. Keep this tab open and reload it." };
      return { ok: false, label, detail: `HTTP ${r.status}${txt ? " " + txt.replace(/\s+/g, " ").slice(0, 120) : ""}` };
    } catch (e) {
      return { ok: false, label, detail: `can't reach ${url}. Is the tunnel running? (Use Setup Tunnel on this page to install or start it.)` };
    }
  };
  return [
    await run("aws s3 ls", "s3", { method: "GET" }, (x) => /ListAllMyBucketsResult/.test(x)),
    await run("aws dynamodb list-tables", "dynamodb", { method: "POST", headers: { "content-type": "application/x-amz-json-1.0", "x-amz-target": "DynamoDB_20120810.ListTables" }, body: "{}" }, (x) => /TableNames/.test(x)),
  ];
}

/** The CLI snippet with a Test icon button right beside Copy (same icon-button size and look). The results open in a dialog. */
function CliSnippet({ code, url, region }) {
  const [busy, setBusy] = useState(false);
  const [rows, setRows] = useState(null);
  const [open, setOpen] = useState(false);
  const go = async () => {
    setOpen(true); setBusy(true); setRows(null);
    try { setRows(await testAwsCli(url, region)); } catch (e) { setRows([{ ok: false, label: "Test", detail: String((e && e.message) || e) }]); }
    setBusy(false);
  };
  return (
    <>
      <Snippet code={code} label="AWS CLI commands" before={
        <span title="Test these commands against this endpoint">
          <Button variant="icon" iconName="caret-right-filled" loading={busy} onClick={go} ariaLabel="Test these commands against this endpoint" />
        </span>} />
      <Modal visible={open} onDismiss={() => setOpen(false)} header="Test AWS CLI commands" size="medium"
        footer={<Box float="right"><Button variant="primary" onClick={() => setOpen(false)}>Close</Button></Box>}>
        <SpaceBetween size="s">
          <Box variant="small" color="text-body-secondary">Sends the same requests as the commands to <Box variant="code" display="inline">{url}</Box>.</Box>
          {busy && <StatusIndicator type="loading">Running the commands…</StatusIndicator>}
          {rows && (
            <SpaceBetween size="xs">
              {rows.map((r) => <StatusIndicator key={r.label} type={r.ok ? "success" : "error"}><Box variant="code" display="inline">{r.label}</Box>{r.detail ? ` \u2014 ${r.detail}` : ""}</StatusIndicator>)}
              <Box color="text-body-secondary">{rows.every((r) => r.ok) ? "These commands work as shown. Paste them in your terminal." : "Fix the item above, then press Test again."}</Box>
            </SpaceBetween>
          )}
        </SpaceBetween>
      </Modal>
    </>
  );
}

/** Green dot = the local tunnel answers (checked every 5 s); red = it does not; grey while the first check runs. */
function TunnelDot() {
  const url = sdkEndpoint().url;
  const [up, setUp] = useState(null);
  useEffect(() => {
    let alive = true;
    const check = () => fetch(url.replace(/\/$/, "") + "/health", { cache: "no-store", signal: AbortSignal.timeout(2500) })
      .then((r) => r.json()).then((j) => alive && setUp(!!(j && j.ok !== false)), () => alive && setUp(false));
    check(); const h = setInterval(check, 5000);
    return () => { alive = false; clearInterval(h); };
  }, [url]);
  const color = up === null ? "#8d99a3" : up ? "#037f0c" : "#d91515";
  return (
    <span title={up ? "Tunnel running" : up === null ? "Checking the tunnel" : "Tunnel not detected. Start it with Setup Tunnel."}
      style={{ display: "inline-flex", alignItems: "center", gap: 8, fontSize: 14, fontWeight: 400, padding: "3px 12px", border: "1px solid #aab7b8", borderRadius: 16, background: "transparent" }}>
      Tunnel status
      <span role="img" aria-label={up ? "running" : up === null ? "checking" : "not running"} style={{ width: 10, height: 10, borderRadius: "50%", background: color, display: "inline-block" }} />
    </span>
  );
}

function ConnectWidget() {
  const ep = sdkEndpoint();
  const region = getRegion();
  const cli = [
    "export AWS_ACCESS_KEY_ID=test AWS_SECRET_ACCESS_KEY=test",
    `export AWS_DEFAULT_REGION=${region}`,
    `aws --endpoint-url ${ep.url} s3 ls`,
    `aws --endpoint-url ${ep.url} dynamodb list-tables`,
  ].join("\n");
  const sdk = [
    "import boto3",
    "",
    `session = boto3.Session(aws_access_key_id="test", aws_secret_access_key="test", region_name="${region}")`,
    `s3 = session.client("s3", endpoint_url="${ep.url}")`,
    `ddb = session.client("dynamodb", endpoint_url="${ep.url}")`,
    "",
    'print([b["Name"] for b in s3.list_buckets()["Buckets"]])',
    'print(ddb.list_tables()["TableNames"])',
  ].join("\n");
  return (
    <SpaceBetween size="xs">
      <Tabs variant="default" tabs={[
        { id: "cli", label: "AWS CLI", content: <CliSnippet code={cli} url={ep.url} region={region} /> },
        { id: "sdk", label: "Python (boto3)", content: <Snippet code={sdk} label="Python snippet" /> },
      ]} />
    </SpaceBetween>
  );
}


import Board from "@cloudscape-design/board-components/board";
import BoardItem from "@cloudscape-design/board-components/board-item";
import ItemsPalette from "@cloudscape-design/board-components/items-palette";
import ButtonDropdown from "@cloudscape-design/components/button-dropdown";
import Alert from "@cloudscape-design/components/alert";

// Widget catalogue (columnSpan of a 4-column board; the board reflows on narrow screens).
const CATALOG = {
  recent: { title: "Recently visited", columnSpan: 2, rowSpan: 3 },
  welcome: { title: "Welcome to Vyomi", columnSpan: 1, rowSpan: 3 },
  health: { title: "Vyomi Health", columnSpan: 1, rowSpan: 3 },
  cost: { title: "Cost and usage", columnSpan: 2, rowSpan: 3 },
  resources: { title: "Resources", columnSpan: 2, rowSpan: 4 },
  activity: { title: "Recent activity", columnSpan: 2, rowSpan: 4 },
  explore: { title: "Explore Vyomi", columnSpan: 1, rowSpan: 3 },
  security: { title: "Security", columnSpan: 1, rowSpan: 3 },
  connect: { title: "Connect your SDK or CLI", columnSpan: 2, rowSpan: 4 },
};
const DEFAULT_ITEMS = ["recent", "welcome", "health", "cost", "resources", "activity", "explore", "security", "connect"]
  .map((id) => ({ id, columnSpan: CATALOG[id].columnSpan, rowSpan: CATALOG[id].rowSpan, data: { id } }));
// Saved layouts from before a widget changed size keep working; bump to re-apply defaults.
const LAYOUT_VERSION = 2;

const boardI18n = {
  liveAnnouncementDndStarted: (op) => (op === "resize" ? "Resizing" : "Dragging"),
  liveAnnouncementDndItemReordered: () => "Item moved.",
  liveAnnouncementDndItemResized: () => "Item resized.",
  liveAnnouncementDndItemInserted: () => "Item inserted.",
  liveAnnouncementDndCommitted: (op) => `${op} committed`,
  liveAnnouncementDndDiscarded: (op) => `${op} discarded`,
  liveAnnouncementItemRemoved: (op) => `Removed item ${op.item.data.id}.`,
  navigationAriaLabel: "Board navigation",
  navigationAriaDescription: "Click on non-empty item to move focus over",
  navigationItemAriaLabel: (item) => (item ? CATALOG[item.data.id]?.title : "Empty"),
};
const itemI18n = {
  dragHandleAriaLabel: "Drag handle",
  dragHandleAriaDescription: "Use Space or Enter to activate drag, arrow keys to move, Space or Enter to submit, or Escape to discard.",
  resizeHandleAriaLabel: "Resize handle",
  resizeHandleAriaDescription: "Use Space or Enter to activate resize, arrow keys to resize, Space or Enter to submit, or Escape to discard.",
};
const paletteI18n = {
  header: "Add widgets",
  headerDescription: "Drag a widget onto the board.",
  liveAnnouncementDndStarted: () => "Dragging",
  liveAnnouncementDndDiscarded: () => "Insertion discarded",
  navigationAriaLabel: "Widgets",
  navigationAriaDescription: "Click on an item to move focus over",
  navigationItemAriaLabel: (item) => CATALOG[item.data.id]?.title,
};

const RecentBody = RecentWidget, WelcomeBody = WelcomeWidget, ResourcesBody = ResourcesWidget,
  ActivityBody = ActivityWidget, ConnectBody = ConnectWidget;

function Cost() {
  // Live from Cost Explorer (core/ce_core.py): what the simulator's EC2 / EBS / RDS inventory would cost on AWS list prices. Vyomi bills $0.
  const usd = (n) => `$${Number(n || 0).toFixed(2)}`;
  const q = useAsync(async () => {
    const iso = (d) => d.toISOString().slice(0, 10);
    const s = new Date(); s.setUTCDate(1);
    const e = new Date(); e.setUTCDate(e.getUTCDate() + 1);
    const fe = new Date(e); fe.setUTCMonth(fe.getUTCMonth() + 1, 1);
    const [u, fc] = await Promise.all([
      awsJson("ce", "AWSInsightsIndexService.GetCostAndUsage", { TimePeriod: { Start: iso(s), End: iso(e) }, Granularity: "MONTHLY", Metrics: ["UnblendedCost"] }, { version: "1.1" }),
      awsJson("ce", "AWSInsightsIndexService.GetCostForecast", { TimePeriod: { Start: iso(e), End: iso(fe) }, Metric: "UNBLENDED_COST", Granularity: "MONTHLY" }, { version: "1.1" }).catch(() => null),
    ]);
    const cur = (u.ResultsByTime || []).reduce((a, r) => a + Number(r.Total?.UnblendedCost?.Amount || 0), 0);
    return { cur, fc: cur + Number(fc?.Total?.Amount || 0) };
  }, []);
  return (
    <SpaceBetween size="s">
      <div><Box variant="awsui-key-label">Current month (estimated)</Box><Box fontSize="heading-xl" color="text-status-info">{q.loading ? "…" : usd(q.data?.cur)}</Box></div>
      <div><Box variant="awsui-key-label">Forecasted month end</Box><Box fontSize="heading-xl" color="text-status-info">{q.loading ? "…" : usd(q.data?.fc)}</Box></div>
      <Box variant="small" color="text-body-secondary">What your EC2, EBS and RDS resources would cost on AWS. Vyomi bills $0. <Link href="#/cost-explorer" onFollow={follow}>Open Cost Explorer</Link></Box>
    </SpaceBetween>
  );
}

function Explore() {
  return (
    <SpaceBetween size="s">
      <div><Link href="https://vyomi.cloud" external>Vyomi documentation</Link><Box variant="small" display="block" color="text-body-secondary">Guides for every simulated service.</Box></div>
      <div><Link href="#/services" onFollow={follow}>All services</Link><Box variant="small" display="block" color="text-body-secondary">What this console can open.</Box></div>
    </SpaceBetween>
  );
}

const SEV = ["CRITICAL", "HIGH", "MEDIUM", "LOW"];

/** Security Hub (core/secscan_core.py): findings derive live from the simulated buckets, security groups, instances,
 *  databases, IAM users and scanned images, plus GuardDuty-style detections from the control-plane audit feed. */
function Security() {
  const [st, setSt] = useState({ loading: true });
  const load = async () => {
    try {
      const hub = await awsRest("securityhub", "GET", "/accounts").then(() => true).catch((e) => (/not subscribed|InvalidAccess/i.test(String(e.message || e)) ? false : Promise.reject(e)));
      if (!hub) return setSt({ enabled: false });
      const r = await awsRest("securityhub", "POST", "/findings", { body: { MaxResults: 100 } });
      setSt({ enabled: true, findings: r.Findings || [] });
    } catch (e) { setSt({ error: e.message || String(e) }); }
  };
  useEffect(() => { load(); }, []);
  const enable = async () => { try { await awsRest("securityhub", "POST", "/accounts", { body: {} }); setSt({ loading: true }); load(); } catch (e) { setSt({ error: e.message || String(e) }); } };
  if (st.loading) return <StatusIndicator type="loading">Loading Security Hub</StatusIndicator>;
  if (st.error) return <StatusIndicator type="error">{st.error}</StatusIndicator>;
  if (!st.enabled) {
    return (
      <SpaceBetween size="s">
        <Box variant="strong">Security Hub is not enabled</Box>
        <Box variant="small" color="text-body-secondary">Enable it to evaluate your simulated resources against the AWS Foundational Security Best Practices controls.</Box>
        <Button onClick={enable}>Enable Security Hub</Button>
      </SpaceBetween>
    );
  }
  const open = st.findings.filter((f) => f.Workflow?.Status !== "SUPPRESSED" && f.Workflow?.Status !== "RESOLVED");
  const by = (l) => open.filter((f) => f.Severity.Label === l).length;
  return (
    <SpaceBetween size="s" data-testid="security-hub-summary">
      <ColumnLayout columns={4} variant="text-grid">
        {SEV.map((l) => <div key={l}><Box variant="awsui-key-label">{l[0] + l.slice(1).toLowerCase()}</Box><Box fontSize="heading-xl">{by(l)}</Box></div>)}
      </ColumnLayout>
      {open.slice(0, 5).map((f) => <div key={f.Id}><StatusIndicator type={f.Severity.Label === "CRITICAL" || f.Severity.Label === "HIGH" ? "error" : "warning"}>{f.ProductName}: {f.Title}</StatusIndicator><Box variant="small" color="text-body-secondary">{f.Resources[0].Id}</Box></div>)}
      {!open.length && <StatusIndicator type="success">No active findings</StatusIndicator>}
      <Box variant="small" color="text-body-secondary">Derived from your resources by Vyomi's rules; Inspector and GuardDuty findings come from the image scanner and the audit-feed detector, not AWS machine learning.</Box>
    </SpaceBetween>
  );
}

function HealthBody({ probes }) {
  const rows = probes.data || [];
  const down = rows.filter((r) => !r.ok);
  if (probes.loading) return <StatusIndicator type="loading">Checking services</StatusIndicator>;
  return (
    <SpaceBetween size="m">
      <div style={{ display: "flex", justifyContent: "space-between" }}><div><Box variant="awsui-key-label">Open issues</Box><Box fontSize="heading-xl">{down.length}</Box></div><Box variant="small" color="text-body-secondary">Now</Box></div>
      <div style={{ display: "flex", justifyContent: "space-between" }}><div><Box variant="awsui-key-label">Services responding</Box><Box fontSize="heading-xl">{rows.length - down.length}/{rows.length}</Box></div><Box variant="small" color="text-body-secondary">Live check</Box></div>
      {down.map((r) => <StatusIndicator key={r.id} type="error">{byId[r.id]?.title || r.id}: {r.error}</StatusIndicator>)}
    </SpaceBetween>
  );
}

export default function Home() {
  const [items, setItems] = useState(() => (store.get("home.boardVersion", 0) === LAYOUT_VERSION ? store.get("home.board", DEFAULT_ITEMS) : DEFAULT_ITEMS));
  const [palette, setPalette] = useState(false);
  const probes = useProbes();
  const save = (xs) => { setItems(xs); store.set("home.board", xs); store.set("home.boardVersion", LAYOUT_VERSION); };
  const content = {
    recent: <RecentBody />, welcome: <WelcomeBody />, health: <HealthBody probes={probes} />, cost: <Cost />,
    resources: <ResourcesBody probes={probes} />, activity: <ActivityBody />, explore: <Explore />, security: <Security />, connect: <ConnectBody />,
  };
  const footers = {
    recent: null,
    health: <Box textAlign="center"><Link href="#/" onFollow={(e) => { e.preventDefault(); probes.reload(); }}>Refresh health</Link></Box>,
    cost: <Box textAlign="center" color="text-body-secondary" variant="small">Cost Explorer is unavailable</Box>,
  };
  const actions = { recent: <Button href="#/services" onFollow={follow}>All services</Button>, connect: sdkEndpoint().nano ? <TunnelDot /> : undefined };
  const renderItem = (item, a) => {
    const id = item.data.id;
    return (
      <BoardItem
        i18nStrings={itemI18n}
        header={<Header variant="h2" actions={actions[id]}>{CATALOG[id].title}</Header>}
        settings={a && <ButtonDropdown variant="icon" ariaLabel={`${CATALOG[id].title} settings`} items={[{ id: "remove", text: "Remove" }]} onItemClick={() => a.removeItem()} />}
        footer={footers[id]}
      >
        {content[id]}
      </BoardItem>
    );
  };
  const hidden = Object.keys(CATALOG).filter((id) => !items.some((i) => i.id === id))
    .map((id) => ({ id, columnSpan: CATALOG[id].columnSpan, rowSpan: CATALOG[id].rowSpan, data: { id } }));

  return (
    <ContentLayout header={
      <SpaceBetween size="m">
        <Header variant="h1" actions={
          <SpaceBetween direction="horizontal" size="xs">
            <Button onClick={() => save(DEFAULT_ITEMS)}>Reset to default layout</Button>
            <Button variant="primary" iconName="add-plus" onClick={() => setPalette((v) => !v)}>Add widgets</Button>
          </SpaceBetween>
        }>Console Home</Header>
      </SpaceBetween>
    }>
      <div style={{ display: "flex", gap: 20, alignItems: "flex-start" }}>
        <div style={{ flex: 1, minWidth: 0 }}>
          <Board items={items} renderItem={renderItem} onItemsChange={({ detail }) => save(detail.items)} i18nStrings={boardI18n}
            empty={<Box textAlign="center" padding="xxl" color="text-body-secondary"><b>No widgets</b><Box variant="p" color="inherit">Add widgets to your Console Home.</Box><Button onClick={() => save(DEFAULT_ITEMS)}>Reset to default layout</Button></Box>} />
          <Box textAlign="right" margin={{ top: "l" }}><Button iconName="add-plus" onClick={() => setPalette(true)}>Add widgets</Button></Box>
        </div>
        {palette && (
          <div style={{ width: 320, position: "sticky", top: 56 }}>
            <Container header={<Header variant="h2" actions={<Button variant="icon" iconName="close" ariaLabel="Close" onClick={() => setPalette(false)} />} description="Drag a widget onto the board.">Add widgets</Header>}>
              {hidden.length ? (
                <ItemsPalette items={hidden} i18nStrings={paletteI18n}
                  renderItem={(item) => <BoardItem i18nStrings={itemI18n} header={<Header variant="h3">{CATALOG[item.data.id].title}</Header>}><Box variant="small" color="text-body-secondary">Drag onto the board</Box></BoardItem>} />
              ) : <Box color="text-body-secondary">All widgets are on the board.</Box>}
            </Container>
          </div>
        )}
      </div>
    </ContentLayout>
  );
}

/** #/services — every service by category (the console's "All services" view). */
export function AllServices() {
  const cats = [...new Set(SERVICES.map((s) => s.category))];
  return (
    <ContentLayout header={<Header variant="h1">All services</Header>}>
      <SpaceBetween size="l">
        {cats.map((cat) => (
          <Container key={cat} header={<Header variant="h2">{cat}</Header>}>
            <ColumnLayout columns={3} variant="text-grid">
              {SERVICES.filter((s) => s.category === cat).map((s) => (
                <div key={s.id}>
                  <SvcLink s={s} size={32} fontSize="heading-s" />
                  <Box variant="small" display="block" color="text-body-secondary" margin={{ top: "xxxs", left: "xxxl" }}>{s.description}{!s.load ? " · classic console" : ""}</Box>
                </div>
              ))}
            </ColumnLayout>
          </Container>
        ))}
      </SpaceBetween>
    </ContentLayout>
  );
}
