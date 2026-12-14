/* Microsoft Sentinel (Microsoft.SecurityInsights) over native ARM (core/azure_sentinel_core.py): pick a Log Analytics workspace, enable Sentinel, then
 * Incidents (detail view: comments, tasks, entities, alerts, bookmarks), Analytics (rule list + creation wizard + test query + run now), Automation rules,
 * Hunting (templates + saved searches, run, bookmark), Bookmarks, Watchlists and Data connectors.
 * Grade C: the simulator has no tenant telemetry; rules run over the ARM audit feed and rows posted with vyomiIngest. NRT rules fire on every
 * security-relevant control-plane call; Scheduled rules run when due (on listing) or with Run now. */
import { useState } from "react";
import {
  Button, Checkbox, Dialog, DialogActions, DialogBody, DialogContent, DialogSurface, DialogTitle, Field, Input, Link, Select, Tab, TabList, Textarea,
} from "@fluentui/react-components";
import { useNotify } from "../../../common/notify.jsx";
import { useAsync } from "../../../common/useAsync.js";
import { restJson } from "../../../common/wire.js";
import { getSubscription } from "../../kit/arm.js";
import BrowseGrid from "../../kit/BrowseGrid.jsx";
import CreateWizard, { FormRow, FormSection } from "../../kit/CreateWizard.jsx";
import { TitleRow } from "../../kit/ResourceBlade.jsx";
import { ErrorBar, Glyph, InfoBar, Loading } from "../../kit/common.jsx";

const V = "2023-02-01";
const sub = () => `/subscriptions/${getSubscription()}`;
const rgOf = (id = "") => (id.split("/resourceGroups/")[1] || "").split("/")[0];
const wsPath = (rg, ws) => `${sub()}/resourceGroups/${encodeURIComponent(rg)}/providers/Microsoft.OperationalInsights/workspaces/${encodeURIComponent(ws)}`;
const si = (rg, ws, tail = "") => `${wsPath(rg, ws)}/providers/Microsoft.SecurityInsights/${tail}`;
const get = (path) => restJson("GET", path, { query: { "api-version": V } });
const put = (path, body) => restJson("PUT", path, { query: { "api-version": V }, body });
const post = (path, body = {}) => restJson("POST", path, { query: { "api-version": V }, body });
const del = (path) => restJson("DELETE", path, { query: { "api-version": V } });
const uid = (p) => `${p}-${Math.random().toString(16).slice(2, 10)}`;
const SEVERITIES = ["Informational", "Low", "Medium", "High"];
const ENTITY_FIELDS = { Account: ["Name", "FullName"], Host: ["HostName", "FullName"], IP: ["Address"], AzureResource: ["ResourceId"], URL: ["Url"] };

export function SentinelHome({ params = {} }) {
  const notify = useNotify();
  const list = useAsync(async () => (await restJson("GET", `${sub()}/providers/Microsoft.OperationalInsights/workspaces`, { query: { "api-version": "2022-10-01" } })).value || [], []);
  const [sel, setSel] = useState(params.rg && params.ws ? `${params.rg}/${params.ws}` : "");
  const [tab, setTab] = useState("incidents");
  const [rg, ws] = sel ? sel.split("/") : [null, null];
  const state = useAsync(async () => {
    if (!ws) return null;
    try { return await get(si(rg, ws, "onboardingStates/default")); } catch (e) { return { notOnboarded: true }; }
  }, [rg, ws]);
  const onboard = async () => {
    try { await put(si(rg, ws, "onboardingStates/default"), { properties: {} }); notify.success("Microsoft Sentinel enabled.", "Add Microsoft Sentinel"); state.reload(); }
    catch (e) { notify.error(String(e.message || e), "Add Microsoft Sentinel"); }
  };
  return (
    <>
      <TitleRow title="Microsoft Sentinel" subtitle="Vyomi simulator (default directory)" glyph={<Glyph id="defender" />} closeHref="#/" />
      <div className="vy-page">
        <InfoBar>Grade C: analytics rules run over the simulator's ARM audit feed and rows you ingest (NRT rules fire on every security-relevant control-plane call). There is no tenant telemetry, Fusion/ML detection or UEBA, and playbooks are recorded, not executed.</InfoBar>
        <div style={{ display: "flex", gap: 12, alignItems: "center", margin: "12px 0" }}>
          <Select aria-label="Workspace" value={sel} onChange={(_, d) => setSel(d.value)}>
            <option value="">Select a Log Analytics workspace</option>
            {(list.data || []).map((w) => <option key={w.id} value={`${rgOf(w.id)}/${w.name}`}>{w.name} ({rgOf(w.id)})</option>)}
          </Select>
        </div>
        {!ws ? null : state.loading ? <Loading /> : state.data?.notOnboarded ? (
          <div><p>Microsoft Sentinel is not enabled on this workspace.</p><Button appearance="primary" onClick={onboard}>Add Microsoft Sentinel to workspace</Button></div>
        ) : (
          <>
            <TabList selectedValue={tab} onTabSelect={(_, d) => setTab(d.value)}>
              <Tab value="incidents">Incidents</Tab><Tab value="rules">Analytics</Tab><Tab value="automation">Automation</Tab><Tab value="hunting">Hunting</Tab>
              <Tab value="bookmarks">Bookmarks</Tab><Tab value="watchlists">Watchlists</Tab><Tab value="connectors">Data connectors</Tab>
            </TabList>
            {tab === "incidents" && <Incidents rg={rg} ws={ws} />}
            {tab === "rules" && <Rules rg={rg} ws={ws} />}
            {tab === "automation" && <Automation rg={rg} ws={ws} />}
            {tab === "hunting" && <Hunting rg={rg} ws={ws} />}
            {tab === "bookmarks" && <Simple rg={rg} ws={ws} tail="bookmarks" name="bookmark" cols={[["displayName", (r) => r.properties?.displayName], ["query", (r) => r.properties?.query], ["notes", (r) => r.properties?.notes]]} />}
            {tab === "watchlists" && <Watchlists rg={rg} ws={ws} />}
            {tab === "connectors" && <Connectors rg={rg} ws={ws} />}
          </>
        )}
      </div>
    </>
  );
}

function Simple({ rg, ws, tail, name, cols }) {
  const d = useAsync(async () => (await get(si(rg, ws, tail))).value || [], [rg, ws, tail]);
  return <BrowseGrid resourceName={name} items={d.data || []} loading={d.loading} error={d.error} onRefresh={d.reload} subscriptionLabel="" csvName={`${tail}.csv`}
    columns={cols.map(([key, value]) => ({ key, label: key, value }))} />;
}

/* ───────────────────────────── watchlists (create from CSV, search, items) ───────────────────────────── */
function Watchlists({ rg, ws }) {
  const notify = useNotify();
  const [dlg, setDlg] = useState(false);
  const [open, setOpen] = useState(null);
  const [f, setF] = useState({ alias: "", displayName: "", source: "Local file", key: "", csv: "" });
  const d = useAsync(async () => (await get(si(rg, ws, "watchlists"))).value || [], [rg, ws]);
  const s = (k) => (_, x) => setF((v) => ({ ...v, [k]: x.value }));
  const pickFile = async (e) => { const file = e.target.files?.[0]; if (file) setF((v) => ({ ...v, csv: "", source: file.name })); if (file) { const t = await file.text(); setF((v) => ({ ...v, csv: t, key: v.key || t.split(/\r?\n/)[0].split(",")[0] })); } };
  const save = async () => {
    try {
      await put(si(rg, ws, `watchlists/${f.alias}`), { properties: { displayName: f.displayName || f.alias, provider: "Custom", source: f.source || "Local file", itemsSearchKey: f.key, rawContent: f.csv, contentType: "text/csv", numberOfLinesToSkip: 0 } });
      notify.success(`Watchlist '${f.alias}' saved. Use it in KQL with _GetWatchlist('${f.alias}').`, "Watchlists"); setDlg(false); d.reload();
    } catch (e) { notify.error(String(e.message || e), "Watchlists"); }
  };
  if (open) return <WatchlistItems rg={rg} ws={ws} alias={open} onBack={() => setOpen(null)} />;
  return (
    <>
      <BrowseGrid resourceName="watchlist" items={d.data || []} loading={d.loading} error={d.error} onRefresh={d.reload} subscriptionLabel="" csvName="watchlists.csv" onCreate={() => setDlg(true)}
        onDelete={async (rows) => { for (const r of rows) await del(si(rg, ws, `watchlists/${r.name}`)); d.reload(); }}
        columns={[{ key: "alias", label: "Alias", render: (r) => <Link as="button" onClick={() => setOpen(r.name)}>{r.properties?.watchlistAlias}</Link>, value: (r) => r.properties?.watchlistAlias },
          { key: "displayName", label: "Name", value: (r) => r.properties?.displayName }, { key: "source", label: "Source", value: (r) => r.properties?.source },
          { key: "searchKey", label: "Search key", value: (r) => r.properties?.itemsSearchKey }]} />
      {dlg && (
        <Modal title="Add watchlist" onClose={() => setDlg(false)} onSubmit={save} submitLabel="Create">
          <Field label="Alias (used in _GetWatchlist)" required><Input value={f.alias} onChange={s("alias")} aria-label="Watchlist alias" /></Field>
          <Field label="Name"><Input value={f.displayName} onChange={s("displayName")} aria-label="Watchlist name" /></Field>
          <Field label="Upload a CSV file"><input type="file" accept=".csv,text/csv" onChange={pickFile} aria-label="Watchlist CSV file" /></Field>
          <Field label="or paste CSV (first line is the header)"><Textarea rows={5} value={f.csv} onChange={s("csv")} aria-label="Watchlist CSV content" /></Field>
          <Field label="SearchKey column" required><Input value={f.key} onChange={s("key")} aria-label="Watchlist search key" /></Field>
        </Modal>)}
    </>
  );
}

function WatchlistItems({ rg, ws, alias, onBack }) {
  const [q, setQ] = useState("");
  const [hits, setHits] = useState(null);
  const d = useAsync(async () => (await get(si(rg, ws, `watchlists/${alias}/watchlistItems`))).value || [], [rg, ws, alias]);
  const search = async (text) => { setQ(text); setHits(text ? (await post(si(rg, ws, `watchlists/${alias}/vyomiSearch`), { text })).value : null); };
  const rows = hits || d.data || [];
  const cols = [...new Set(rows.flatMap((r) => Object.keys(r.properties?.itemsKeyValue || {})))];
  return (
    <>
      <Button size="small" onClick={onBack}>Back to watchlists</Button>
      <h4 style={{ margin: "8px 0" }}>{alias}</h4>
      <Input aria-label="Search watchlist items" placeholder="Search items" value={q} onChange={(_, x) => search(x.value)} />
      <BrowseGrid resourceName="watchlist item" items={rows} loading={d.loading} error={d.error} onRefresh={d.reload} subscriptionLabel="" csvName={`${alias}.csv`}
        columns={cols.map((c) => ({ key: c, label: c, value: (r) => r.properties?.itemsKeyValue?.[c] }))} />
    </>
  );
}

/* ───────────────────────────── data connectors (connect / disconnect) ───────────────────────────── */
const CONNECTOR_KINDS = ["AzureActiveDirectory", "AzureSecurityCenter", "Office365", "AzureAdvancedThreatProtection", "MicrosoftCloudAppSecurity", "ThreatIntelligence", "AmazonWebServicesCloudTrail", "Dynamics365", "MicrosoftThreatProtection"];
function Connectors({ rg, ws }) {
  const notify = useNotify();
  const [dlg, setDlg] = useState(false);
  const [f, setF] = useState({ name: "", kind: "AzureActiveDirectory" });
  const d = useAsync(async () => (await get(si(rg, ws, "dataConnectors"))).value || [], [rg, ws]);
  const act = async (row, what) => {
    try { await post(si(rg, ws, `dataConnectors/${row.name}/${what}`)); notify.success(`${row.name} ${what}ed.`, "Data connectors"); d.reload(); }
    catch (e) { notify.error(String(e.message || e), "Data connectors"); }
  };
  const save = async () => {
    try { await put(si(rg, ws, `dataConnectors/${f.name}`), { kind: f.kind, properties: { tenantId: getSubscription(), dataTypes: { alerts: { state: "Disabled" } } } }); setDlg(false); d.reload(); notify.success("Connector added. Open it and press Connect.", "Data connectors"); }
    catch (e) { notify.error(String(e.message || e), "Data connectors"); }
  };
  return (
    <>
      <InfoBar>Connector state is configuration only: the simulator has no tenant telemetry to ingest. Post rows with vyomiIngest to feed rules.</InfoBar>
      <BrowseGrid resourceName="data connector" items={d.data || []} loading={d.loading} error={d.error} onRefresh={d.reload} subscriptionLabel="" csvName="dataConnectors.csv" onCreate={() => setDlg(true)}
        onDelete={async (rows) => { for (const r of rows) await del(si(rg, ws, `dataConnectors/${r.name}`)); d.reload(); }}
        columns={[{ key: "name", label: "Name", value: (r) => r.name }, { key: "kind", label: "Kind", value: (r) => r.kind }, { key: "state", label: "Status", value: (r) => r.properties?.vyomiConnectionState },
          { key: "act", label: "", render: (r) => r.properties?.vyomiConnectionState === "Connected"
            ? <Link as="button" onClick={() => act(r, "disconnect")}>Disconnect</Link> : <Link as="button" onClick={() => act(r, "connect")}>Connect</Link> }]} />
      {dlg && (
        <Modal title="Add data connector" onClose={() => setDlg(false)} onSubmit={save} submitLabel="Create">
          <Field label="Connector name" required><Input value={f.name} onChange={(_, x) => setF({ ...f, name: x.value })} aria-label="Connector name" /></Field>
          <Field label="Connector"><Select value={f.kind} onChange={(_, x) => setF({ ...f, kind: x.value })} aria-label="Connector kind">{CONNECTOR_KINDS.map((k) => <option key={k}>{k}</option>)}</Select></Field>
        </Modal>)}
    </>
  );
}

function Modal({ title, onClose, onSubmit, submitLabel = "Save", busy, children }) {
  return (
    <Dialog open onOpenChange={(_, d) => !d.open && onClose()}>
      <DialogSurface aria-label={title}>
        <DialogBody>
          <DialogTitle>{title}</DialogTitle>
          <DialogContent><div style={{ display: "flex", flexDirection: "column", gap: 12 }}>{children}</div></DialogContent>
          <DialogActions>
            <Button onClick={onClose}>Cancel</Button>
            <Button appearance="primary" disabled={busy} onClick={onSubmit}>{submitLabel}</Button>
          </DialogActions>
        </DialogBody>
      </DialogSurface>
    </Dialog>
  );
}

/* ───────────────────────────── incidents + detail ───────────────────────────── */
function Incidents({ rg, ws }) {
  const notify = useNotify();
  const [open, setOpen] = useState(null);
  const d = useAsync(async () => (await get(si(rg, ws, "incidents"))).value || [], [rg, ws]);
  const set = async (row, status) => {
    const p = row.properties;
    const body = { properties: { title: p.title, severity: p.severity, status, ...(status === "Closed" ? { classification: "Undetermined" } : {}) } };
    try { await put(si(rg, ws, `incidents/${row.name}`), body); notify.success(`Incident #${p.incidentNumber} is now ${status}.`, "Update incident"); d.reload(); }
    catch (e) { notify.error(String(e.message || e), "Update incident"); }
  };
  if (open) return <IncidentDetail rg={rg} ws={ws} name={open} onBack={() => { setOpen(null); d.reload(); }} />;
  return <BrowseGrid resourceName="incident" items={d.data || []} loading={d.loading} error={d.error} onRefresh={d.reload} subscriptionLabel="" csvName="incidents.csv"
    columns={[{ key: "number", label: "No.", value: (r) => r.properties.incidentNumber },
      { key: "title", label: "Title", value: (r) => r.properties.title, render: (r) => <Link as="button" onClick={() => setOpen(r.name)}>{r.properties.title}</Link> },
      { key: "severity", label: "Severity", value: (r) => r.properties.severity }, { key: "status", label: "Status", value: (r) => r.properties.status },
      { key: "owner", label: "Owner", value: (r) => r.properties.owner?.assignedTo || "Unassigned" },
      { key: "alerts", label: "Alerts", value: (r) => r.properties.additionalData?.alertsCount },
      { key: "act", label: "Actions", render: (r) => <span style={{ display: "flex", gap: 8 }}>
        <Link as="button" onClick={() => set(r, "Active")}>Activate</Link><Link as="button" onClick={() => set(r, "Closed")}>Close</Link></span> }]} />;
}

function IncidentDetail({ rg, ws, name, onBack }) {
  const notify = useNotify();
  const [tab, setTab] = useState("comments");
  const [text, setText] = useState("");
  const [owner, setOwner] = useState("");
  const inc = useAsync(async () => get(si(rg, ws, `incidents/${name}`)), [rg, ws, name]);
  const comments = useAsync(async () => (await get(si(rg, ws, `incidents/${name}/comments`))).value || [], [rg, ws, name]);
  const tasks = useAsync(async () => (await get(si(rg, ws, `incidents/${name}/tasks`))).value || [], [rg, ws, name]);
  const ents = useAsync(async () => await post(si(rg, ws, `incidents/${name}/entities`)), [rg, ws, name]);
  const alerts = useAsync(async () => (await post(si(rg, ws, `incidents/${name}/alerts`))).value || [], [rg, ws, name]);
  const bms = useAsync(async () => (await post(si(rg, ws, `incidents/${name}/bookmarks`))).value || [], [rg, ws, name]);
  const p = inc.data?.properties;
  const fail = (t) => (e) => notify.error(String(e.message || e), t);
  const patch = (extra, label) => put(si(rg, ws, `incidents/${name}`), { properties: { title: p.title, severity: p.severity, status: p.status, ...extra } })
    .then(() => { notify.success(label, "Update incident"); inc.reload(); }).catch(fail("Update incident"));
  const addComment = () => put(si(rg, ws, `incidents/${name}/comments/${uid("c")}`), { properties: { message: text } })
    .then(() => { setText(""); comments.reload(); inc.reload(); }).catch(fail("Add comment"));
  const addTask = () => put(si(rg, ws, `incidents/${name}/tasks/${uid("t")}`), { properties: { title: text, status: "New" } })
    .then(() => { setText(""); tasks.reload(); inc.reload(); }).catch(fail("Add task"));
  const doneTask = (t) => put(si(rg, ws, `incidents/${name}/tasks/${t.name}`), { properties: { title: t.properties.title, description: t.properties.description, status: t.properties.status === "Completed" ? "New" : "Completed" } })
    .then(tasks.reload).catch(fail("Update task"));
  if (inc.loading || !p) return <Loading />;
  return (
    <div style={{ marginTop: 12 }}>
      <Button appearance="subtle" onClick={onBack}>Back to incidents</Button>
      <h3 style={{ margin: "8px 0" }}>#{p.incidentNumber} {p.title}</h3>
      <div style={{ display: "flex", gap: 16, flexWrap: "wrap", alignItems: "center", marginBottom: 12 }}>
        <span>Severity: <b>{p.severity}</b></span><span>Status: <b>{p.status}</b></span><span>Alerts: <b>{p.additionalData?.alertsCount}</b></span>
        <span>Comments: <b>{p.additionalData?.commentsCount}</b></span><span>Bookmarks: <b>{p.additionalData?.bookmarksCount}</b></span>
        <span>Labels: <b>{(p.labels || []).map((l) => l.labelName).join(", ") || "none"}</b></span>
        <Button size="small" onClick={() => patch({ status: "Active" }, "Incident activated.")}>Activate</Button>
        <Button size="small" onClick={() => patch({ status: "Closed", classification: "Undetermined" }, "Incident closed.")}>Close</Button>
        <Input size="small" placeholder="Assign to (email)" value={owner} onChange={(_, d) => setOwner(d.value)} />
        <Button size="small" disabled={!owner} onClick={() => patch({ owner: { assignedTo: owner } }, "Owner updated.")}>Assign</Button>
      </div>
      <TabList selectedValue={tab} onTabSelect={(_, d) => setTab(d.value)}>
        <Tab value="comments">Comments</Tab><Tab value="tasks">Tasks</Tab><Tab value="entities">Entities</Tab><Tab value="alerts">Alerts</Tab><Tab value="bookmarks">Bookmarks</Tab>
      </TabList>
      <div style={{ marginTop: 12 }}>
        {(tab === "comments" || tab === "tasks") && (
          <div style={{ display: "flex", gap: 8, marginBottom: 12 }}>
            <Input style={{ flex: 1 }} aria-label={tab === "comments" ? "New comment" : "New task title"} placeholder={tab === "comments" ? "Add a comment" : "Add a task"} value={text} onChange={(_, d) => setText(d.value)} />
            <Button appearance="primary" disabled={!text.trim()} onClick={tab === "comments" ? addComment : addTask}>{tab === "comments" ? "Comment" : "Add task"}</Button>
          </div>
        )}
        {tab === "comments" && ((comments.data || []).length ? comments.data.map((c) => <p key={c.name}><b>{c.properties.author?.name}</b> {c.properties.createdTimeUtc}: {c.properties.message}</p>) : <p>No comments yet.</p>)}
        {tab === "tasks" && ((tasks.data || []).length ? tasks.data.map((t) => (
          <div key={t.name}><Checkbox checked={t.properties.status === "Completed"} onChange={() => doneTask(t)} label={`${t.properties.title} (${t.properties.status})`} /></div>)) : <p>No tasks.</p>)}
        {tab === "entities" && ((ents.data?.entities || []).length ? ents.data.entities.map((e) => <p key={e.name}><b>{e.kind}</b> {e.properties.friendlyName}</p>) : <p>No entities mapped on the incident's alerts.</p>)}
        {tab === "alerts" && ((alerts.data || []).length ? alerts.data.map((a) => <p key={a.name}><b>{a.properties.severity}</b> {a.properties.alertDisplayName} ({a.properties.resultCount} result rows)</p>) : <p>No alerts.</p>)}
        {tab === "bookmarks" && ((bms.data || []).length ? bms.data.map((b) => <p key={b.name}><b>{b.properties.displayName}</b>: {b.properties.query}</p>) : <p>No bookmarks linked.</p>)}
      </div>
    </div>
  );
}

/* ───────────────────────────── analytics rules + wizard ───────────────────────────── */
const DEFAULT_RULE = { name: "", displayName: "", description: "", severity: "Medium", kind: "NRT", enabled: true, tactic: "", query: 'AzureActivity\n| where Tags has "storage-public"\n| project TimeGenerated, Caller, ResourceId, Detail',
  frequency: "PT5H", period: "PT5H", threshold: 0, createIncident: true, grouping: false, entityType: "AzureResource", entityIdentifier: "ResourceId", entityColumn: "ResourceId" };

function Rules({ rg, ws }) {
  const notify = useNotify();
  const [wizard, setWizard] = useState(false);
  const d = useAsync(async () => (await get(si(rg, ws, "alertRules"))).value || [], [rg, ws]);
  const runNow = async (row) => {
    try { const r = await post(si(rg, ws, "vyomiRunAnalytics"), row ? { rule: row.name } : {}); notify.success(`${(r.results || []).length} rule(s) evaluated; ${(r.results || []).filter((x) => x.triggered).length} triggered.`, "Run analytics"); d.reload(); }
    catch (e) { notify.error(String(e.message || e), "Run analytics"); }
  };
  if (wizard) return <RuleWizard rg={rg} ws={ws} onDone={() => { setWizard(false); d.reload(); }} onCancel={() => setWizard(false)} />;
  return <BrowseGrid resourceName="analytics rule" items={d.data || []} loading={d.loading} error={d.error} onRefresh={d.reload} subscriptionLabel="" csvName="alertRules.csv" onCreate={() => setWizard(true)}
    onDelete={async (rows) => { for (const r of rows) await del(si(rg, ws, `alertRules/${r.name}`)); d.reload(); }}
    extraCommands={<Button size="small" onClick={() => runNow(null)}>Run all now</Button>}
    columns={[{ key: "displayName", label: "Name", value: (r) => r.properties?.displayName }, { key: "kind", label: "Type", value: (r) => r.kind }, { key: "severity", label: "Severity", value: (r) => r.properties?.severity },
      { key: "enabled", label: "Status", value: (r) => (r.properties?.enabled ? "Enabled" : "Disabled") }, { key: "frequency", label: "Frequency", value: (r) => r.properties?.queryFrequency || (r.kind === "NRT" ? "near real time" : "") },
      { key: "run", label: "", render: (r) => (r.kind === "Scheduled" || r.kind === "NRT") ? <Link as="button" onClick={() => runNow(r)}>Run now</Link> : null }]} />;
}

function RuleWizard({ rg, ws, onDone, onCancel }) {
  const notify = useNotify();
  const [f, setF] = useState(DEFAULT_RULE);
  const [test, setTest] = useState(null);
  const set = (k) => (_, d) => setF((x) => ({ ...x, [k]: d.value ?? d.checked }));
  const body = () => ({ kind: f.kind, properties: {
    displayName: f.displayName, description: f.description, severity: f.severity, enabled: f.enabled, query: f.query, tactics: f.tactic ? [f.tactic] : [],
    ...(f.kind === "Scheduled" ? { queryFrequency: f.frequency, queryPeriod: f.period, triggerOperator: "GreaterThan", triggerThreshold: Number(f.threshold) } : {}),
    incidentConfiguration: { createIncident: f.createIncident, ...(f.grouping ? { groupingConfiguration: { enabled: true, lookbackDuration: "PT5H", reopenClosedIncident: false } } : {}) },
    entityMappings: f.entityColumn ? [{ entityType: f.entityType, fieldMappings: [{ identifier: f.entityIdentifier, columnName: f.entityColumn }] }] : [] } });
  const runTest = async () => {
    try { setTest(await post(si(rg, ws, "vyomiQuery"), { query: f.query })); } catch (e) { setTest({ error: String(e.message || e) }); }
  };
  const create = async () => {
    try { await put(si(rg, ws, `alertRules/${f.name}`), body()); notify.success(`Analytics rule '${f.displayName}' created.`, "Create analytics rule"); onDone(); }
    catch (e) { notify.error(String(e.message || e), "Create analytics rule"); }
  };
  return (
    <CreateWizard title="Analytics rule wizard" subtitle="Create a new scheduled or near-real-time rule" closeHref="#/sentinel" onCreate={create}
      tabs={[
        { id: "general", label: "General", validate: () => [!f.name && "Rule id is required", !f.displayName && "Name is required"].filter(Boolean), content: (
          <FormSection title="General">
            <FormRow label="Rule id" required><Input value={f.name} onChange={set("name")} /></FormRow>
            <FormRow label="Name" required><Input value={f.displayName} onChange={set("displayName")} /></FormRow>
            <FormRow label="Description"><Textarea value={f.description} onChange={set("description")} /></FormRow>
            <FormRow label="Rule type"><Select value={f.kind} onChange={set("kind")}><option value="NRT">NRT (near real time, fires on events)</option><option value="Scheduled">Scheduled</option></Select></FormRow>
            <FormRow label="Severity"><Select value={f.severity} onChange={set("severity")}>{SEVERITIES.map((s) => <option key={s}>{s}</option>)}</Select></FormRow>
            <FormRow label="Tactic"><Input value={f.tactic} placeholder="e.g. Exfiltration" onChange={set("tactic")} /></FormRow>
            <FormRow label="Status"><Checkbox checked={f.enabled} onChange={set("enabled")} label="Enabled" /></FormRow>
          </FormSection>) },
        { id: "logic", label: "Set rule logic", validate: () => [!f.query.trim() && "A query is required"].filter(Boolean), content: (
          <FormSection title="Rule query" description="KQL subset: where, extend, project, project-away, summarize (by bin()), join, union, let, parse, sort, take.">
            <FormRow label="Query" required><Textarea rows={7} value={f.query} onChange={set("query")} style={{ fontFamily: "monospace", width: "100%" }} /></FormRow>
            <FormRow label="Test"><Button onClick={runTest}>View query results</Button></FormRow>
            {test && (test.error ? <ErrorBar error={test.error} title="Query error" /> : <p>{test.rows?.length ?? 0} row(s); columns: {(test.columns || []).join(", ") || "none"}</p>)}
            {f.kind === "Scheduled" && <>
              <FormRow label="Run query every (ISO-8601)"><Input value={f.frequency} onChange={set("frequency")} /></FormRow>
              <FormRow label="Look up data from the last"><Input value={f.period} onChange={set("period")} /></FormRow>
              <FormRow label="Alert when results are greater than"><Input type="number" value={String(f.threshold)} onChange={set("threshold")} /></FormRow></>}
            <FormRow label="Entity mapping">
              <span style={{ display: "flex", gap: 8 }}>
                <Select value={f.entityType} onChange={(_, d) => setF((x) => ({ ...x, entityType: d.value, entityIdentifier: ENTITY_FIELDS[d.value][0] }))}>{Object.keys(ENTITY_FIELDS).map((k) => <option key={k}>{k}</option>)}</Select>
                <Select value={f.entityIdentifier} onChange={set("entityIdentifier")}>{ENTITY_FIELDS[f.entityType].map((k) => <option key={k}>{k}</option>)}</Select>
                <Input placeholder="column" value={f.entityColumn} onChange={set("entityColumn")} />
              </span>
            </FormRow>
          </FormSection>) },
        { id: "incident", label: "Incident settings", content: (
          <FormSection title="Incident settings">
            <FormRow label="Create incidents"><Checkbox checked={f.createIncident} onChange={set("createIncident")} label="Create incidents from alerts triggered by this rule" /></FormRow>
            <FormRow label="Alert grouping"><Checkbox checked={f.grouping} onChange={set("grouping")} label="Group related alerts into one incident (5 hours)" /></FormRow>
          </FormSection>) },
      ]}
      review={() => <pre style={{ whiteSpace: "pre-wrap" }}>{JSON.stringify(body(), null, 2)}</pre>} />
  );
}

/* ───────────────────────────── automation rules ───────────────────────────── */
function Automation({ rg, ws }) {
  const notify = useNotify();
  const [dlg, setDlg] = useState(false);
  const [f, setF] = useState({ name: "", displayName: "", order: 1, when: "Created", contains: "", severity: "", task: "", owner: "" });
  const d = useAsync(async () => (await get(si(rg, ws, "automationRules"))).value || [], [rg, ws]);
  const runs = useAsync(async () => (await get(si(rg, ws, "vyomiAutomationRuns"))).value || [], [rg, ws]);
  const s = (k) => (_, x) => setF((v) => ({ ...v, [k]: x.value }));
  const save = async () => {
    const actions = [];
    if (f.severity || f.owner) actions.push({ order: actions.length + 1, actionType: "ModifyProperties", actionConfiguration: { ...(f.severity ? { severity: f.severity } : {}), ...(f.owner ? { owner: { assignedTo: f.owner } } : {}) } });
    if (f.task) actions.push({ order: actions.length + 1, actionType: "AddIncidentTask", actionConfiguration: { title: f.task } });
    const body = { properties: { displayName: f.displayName, order: Number(f.order), triggeringLogic: { isEnabled: true, triggersOn: "Incidents", triggersWhen: f.when,
      conditions: f.contains ? [{ conditionType: "Property", conditionProperties: { propertyName: "IncidentTitle", operator: "Contains", propertyValues: [f.contains] } }] : [] }, actions } };
    try { await put(si(rg, ws, `automationRules/${f.name}`), body); notify.success("Automation rule saved.", "Automation"); setDlg(false); d.reload(); }
    catch (e) { notify.error(String(e.message || e), "Automation"); }
  };
  return (
    <>
      <BrowseGrid resourceName="automation rule" items={d.data || []} loading={d.loading} error={d.error} onRefresh={() => { d.reload(); runs.reload(); }} subscriptionLabel="" csvName="automationRules.csv" onCreate={() => setDlg(true)}
        onDelete={async (rows) => { for (const r of rows) await del(si(rg, ws, `automationRules/${r.name}`)); d.reload(); }}
        columns={[{ key: "order", label: "Order", value: (r) => r.properties.order }, { key: "name", label: "Name", value: (r) => r.properties.displayName },
          { key: "trigger", label: "Trigger", value: (r) => `${r.properties.triggeringLogic?.triggersOn} ${r.properties.triggeringLogic?.triggersWhen}` },
          { key: "actions", label: "Actions", value: (r) => (r.properties.actions || []).map((a) => a.actionType).join(", ") },
          { key: "enabled", label: "Status", value: (r) => (r.properties.triggeringLogic?.isEnabled ? "Enabled" : "Disabled") }]} />
      <h4 style={{ margin: "16px 0 4px" }}>Recent automation activity</h4>
      {(runs.data || []).length ? (runs.data || []).slice(-8).reverse().map((r, i) => <p key={i} style={{ margin: 0 }}>{r.time} {r.automationRule}: {r.action} on {r.incident || r.alert} ({r.result})</p>) : <p>No automation has run yet.</p>}
      {dlg && (
        <Modal title="Create automation rule" onClose={() => setDlg(false)} onSubmit={save} submitLabel="Apply">
          <Field label="Rule id" required><Input value={f.name} onChange={s("name")} /></Field>
          <Field label="Name" required><Input value={f.displayName} onChange={s("displayName")} /></Field>
          <Field label="Order (1-1000)"><Input type="number" value={String(f.order)} onChange={s("order")} /></Field>
          <Field label="Trigger"><Select value={f.when} onChange={s("when")}><option value="Created">When incident is created</option><option value="Updated">When incident is updated</option></Select></Field>
          <Field label="If incident title contains"><Input value={f.contains} onChange={s("contains")} /></Field>
          <Field label="Then set severity"><Select value={f.severity} onChange={s("severity")}><option value="">(unchanged)</option>{SEVERITIES.map((v) => <option key={v}>{v}</option>)}</Select></Field>
          <Field label="Then assign owner (email)"><Input value={f.owner} onChange={s("owner")} /></Field>
          <Field label="Then add task"><Input value={f.task} onChange={s("task")} /></Field>
        </Modal>)}
    </>
  );
}

/* ───────────────────────────── hunting ───────────────────────────── */
function Hunting({ rg, ws }) {
  const notify = useNotify();
  const [res, setRes] = useState(null);
  const d = useAsync(async () => (await get(si(rg, ws, "vyomiHuntingQueries"))).value || [], [rg, ws]);
  const run = async (q) => {
    try { setRes({ q, ...(await post(si(rg, ws, `vyomiHuntingQueries/${encodeURIComponent(q.name)}/run`))) }); }
    catch (e) { notify.error(String(e.message || e), "Run hunting query"); }
  };
  const bookmark = async (q) => {
    try { await put(si(rg, ws, `bookmarks/${uid("bm")}`), { properties: { displayName: q.properties.displayName, query: q.properties.query, notes: `from hunting query ${q.name}` } }); notify.success("Bookmark added.", "Bookmarks"); }
    catch (e) { notify.error(String(e.message || e), "Bookmarks"); }
  };
  return (
    <>
      <BrowseGrid resourceName="hunting query" items={d.data || []} loading={d.loading} error={d.error} onRefresh={d.reload} subscriptionLabel="" csvName="hunting.csv"
        columns={[{ key: "name", label: "Query", value: (r) => r.properties.displayName }, { key: "tactics", label: "Tactics", value: (r) => (r.properties.tactics || []).join(", ") },
          { key: "source", label: "Source", value: (r) => r.properties.source },
          { key: "act", label: "Actions", render: (r) => <span style={{ display: "flex", gap: 8 }}><Link as="button" onClick={() => run(r)}>Run query</Link><Link as="button" onClick={() => bookmark(r)}>Add bookmark</Link></span> }]} />
      {res && (
        <div style={{ marginTop: 12 }}>
          <h4>{res.q.properties.displayName}: {res.resultCount} result(s)</h4>
          <pre style={{ maxHeight: 240, overflow: "auto" }}>{JSON.stringify(res.rows.slice(0, 20), null, 2)}</pre>
        </div>)}
    </>
  );
}
