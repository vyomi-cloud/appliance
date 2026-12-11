/* Microsoft Purview: accounts, then per account: collections, data sources + scans, classification rules, glossary, catalog search. */
import { useState } from "react";
import { Badge, Button, Field, Input, Select, Tab, TabList } from "@fluentui/react-components";
import { useAsync } from "../../../common/useAsync.js";
import { ErrorBar, Glyph, Loading } from "../../kit/common.jsx";
import { TitleRow } from "../../kit/ResourceBlade.jsx";
import { CapabilityContainer } from "../../kit/Capability.jsx";
import { DEFAULT_RG, LOCATIONS, locationLabel } from "../../kit/arm.js";
import * as api from "./api.js";

const th = { textAlign: "left", padding: "6px 10px", borderBottom: "1px solid var(--colorNeutralStroke2)" };
const td = { padding: "6px 10px", borderBottom: "1px solid var(--colorNeutralStroke3)" };
const row = { display: "flex", gap: 8, alignItems: "flex-end", marginBottom: 10, flexWrap: "wrap" };

function Table({ head, rows, empty }) {
  if (!rows.length) return <p style={{ opacity: 0.7 }}>{empty}</p>;
  return <table style={{ borderCollapse: "collapse", minWidth: 480 }}><thead><tr>{head.map((h) => <th key={h} style={th}>{h}</th>)}</tr></thead>
    <tbody>{rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j} style={td}>{c}</td>)}</tr>)}</tbody></table>;
}

function Account({ rg, name }) {
  const acct = useAsync(() => api.getAccount(rg, name), [rg, name]);
  const colls = useAsync(() => api.listCollections(name), [name]);
  const sources = useAsync(() => api.listSources(name), [name]);
  const rules = useAsync(() => api.listRules(name), [name]);
  const rulesets = useAsync(() => api.listRulesets(name), [name]);
  const terms = useAsync(() => api.listTerms(name), [name]);
  const [tab, setTab] = useState("collections");
  const [err, setErr] = useState(null);
  const [c, setC] = useState({ name: "", friendly: "", parent: name });
  const [ds, setDs] = useState({ name: "", kind: "AzureStorage", resourceId: "", collection: name, serverEndpoint: "" });
  const [sc, setSc] = useState({ source: "", kind: "AzureStorage", name: "", ruleset: "AzureStorage", database: "" });
  const [scans, setScans] = useState([]);
  const [rl, setRl] = useState({ name: "", classification: "", pattern: "" });
  const [rs, setRs] = useState({ name: "", rules: "" });
  const [tm, setTm] = useState({ name: "", description: "" });
  const [q, setQ] = useState({ keywords: "", classification: "" });
  const [hits, setHits] = useState(null);
  const [ln, setLn] = useState({ name: "", qn: "", type: "azure_blob_path", inputs: "", outputs: "", base: "" });
  const [lineage, setLineage] = useState(null);
  const [ents, setEnts] = useState([]);
  const [rep, setRep] = useState({ report: "summary", data: null });
  const [pols, setPols] = useState([]);
  const [pecs, setPecs] = useState([]);
  const run = async (fn) => { setErr(null); try { await fn(); } catch (e) { setErr(e); } colls.reload(); sources.reload(); rules.reload(); rulesets.reload(); terms.reload(); };
  const loadScans = async (src) => setScans(src ? (await Promise.all((await api.listScans(name, src)).map(async (s) => ({ ...s, runs: await api.listRuns(name, src, s.name) })))) : []);
  const p = acct.data?.properties;
  const sources_ = sources.data || [];
  return (
    <>
      <ErrorBar error={err || acct.error} title="Purview account" />
      {acct.loading && !acct.data ? <Loading /> : p && <>
        <p>Catalog endpoint: <code>{p.endpoints?.catalog}</code> | Managed resource group: <code>{p.managedResourceGroupName}</code></p>
        <TabList selectedValue={tab} onTabSelect={(_, d) => setTab(d.value)}>
          <Tab value="collections">Collections</Tab><Tab value="sources">Data sources and scans</Tab><Tab value="rules">Classification rules</Tab><Tab value="glossary">Glossary</Tab><Tab value="search">Catalog search</Tab><Tab value="lineage">Lineage</Tab><Tab value="insights">Insights</Tab><Tab value="policies">Access policies</Tab><Tab value="private">Private access</Tab>
        </TabList>
        {tab === "collections" && (
          <CapabilityContainer id="azure.purview.collections" title="Collections">
            <div style={row}>
              <Field label="Name"><Input value={c.name} onChange={(_, d) => setC({ ...c, name: d.value })} aria-label="Collection name" /></Field>
              <Field label="Friendly name"><Input value={c.friendly} onChange={(_, d) => setC({ ...c, friendly: d.value })} aria-label="Collection friendly name" /></Field>
              <Field label="Parent"><Select value={c.parent} onChange={(_, d) => setC({ ...c, parent: d.value })} aria-label="Parent collection">{(colls.data || []).map((x) => <option key={x.name}>{x.name}</option>)}</Select></Field>
              <Button appearance="primary" disabled={!c.name} onClick={() => run(() => api.putCollection(name, c.name, c.friendly || c.name, c.parent))}>Add collection</Button>
            </div>
            <Table head={["Name", "Friendly name", "Parent", ""]} empty="No collections." rows={(colls.data || []).map((x) => [x.name, x.friendlyName, x.parentCollection?.referenceName || "(root)",
              x.parentCollection ? <Button size="small" onClick={() => run(() => api.deleteCollection(name, x.name))}>Delete</Button> : ""])} />
          </CapabilityContainer>)}
        {tab === "sources" && (
          <CapabilityContainer id="azure.purview.datasources" title="Data sources and scans">
            <div style={row}>
              <Field label="Name"><Input value={ds.name} onChange={(_, d) => setDs({ ...ds, name: d.value })} aria-label="Data source name" /></Field>
              <Field label="Kind"><Select value={ds.kind} onChange={(_, d) => setDs({ ...ds, kind: d.value })} aria-label="Data source kind"><option>AzureStorage</option><option>AdlsGen2</option><option>AzureSqlDatabase</option><option>AzurePostgreSql</option></Select></Field>
              {ds.kind.startsWith("Azure") && ds.kind !== "AzureStorage" && <Field label="Server endpoint"><Input value={ds.serverEndpoint} onChange={(_, d) => setDs({ ...ds, serverEndpoint: d.value })} aria-label="Server endpoint" placeholder="server.database.windows.net" /></Field>}
              <Field label="Resource id"><Input value={ds.resourceId} onChange={(_, d) => setDs({ ...ds, resourceId: d.value })} aria-label="Resource id" style={{ minWidth: 320 }} /></Field>
              <Field label="Collection"><Select value={ds.collection} onChange={(_, d) => setDs({ ...ds, collection: d.value })} aria-label="Collection">{(colls.data || []).map((x) => <option key={x.name}>{x.name}</option>)}</Select></Field>
              <Button appearance="primary" disabled={!ds.name} onClick={() => run(() => api.putSource(name, ds.name, ds.kind, ds.resourceId, ds.collection, ds.serverEndpoint))}>Register</Button>
            </div>
            <Table head={["Name", "Kind", "Collection", ""]} empty="No data sources." rows={sources_.map((s) => [s.name, s.kind, s.properties?.collection?.referenceName,
              <><Button size="small" onClick={() => { setSc({ ...sc, source: s.name, kind: s.kind, ruleset: ["AzureSqlDatabase", "AzurePostgreSql"].includes(s.kind) ? s.kind : "AzureStorage" }); loadScans(s.name); }}>Scans</Button>{" "}<Button size="small" onClick={() => run(() => api.deleteSource(name, s.name))}>Delete</Button></>])} />
            {sc.source && <>
              <h4>Scans of {sc.source}</h4>
              <div style={row}>
                <Field label="Scan name"><Input value={sc.name} onChange={(_, d) => setSc({ ...sc, name: d.value })} aria-label="Scan name" /></Field>
                <Field label="Ruleset"><Select value={sc.ruleset} onChange={(_, d) => setSc({ ...sc, ruleset: d.value })} aria-label="Scan ruleset"><option value={sc.kind}>System: {sc.kind}</option>{(rulesets.data || []).map((r) => <option key={r.name} value={"custom:" + r.name}>Custom: {r.name}</option>)}</Select></Field>
                {sc.kind !== "AzureStorage" && sc.kind !== "AdlsGen2" && <Field label="Database"><Input value={sc.database} onChange={(_, d) => setSc({ ...sc, database: d.value })} aria-label="Database name" /></Field>}
                <Button appearance="primary" disabled={!sc.name} onClick={() => run(async () => { const cu = sc.ruleset.startsWith("custom:"); await api.putScan(name, sc.source, sc.name, cu ? sc.ruleset.slice(7) : sc.ruleset, cu ? "Custom" : "System", sc.kind === "AzureStorage" || sc.kind === "AdlsGen2" ? undefined : sc.database); await loadScans(sc.source); })}>Add scan</Button>
              </div>
              <Table head={["Scan", "Ruleset", "Last run", ""]} empty="No scans." rows={scans.map((s) => [s.name, s.properties?.scanRulesetName, s.runs[0] ? <Badge color={s.runs[0].status === "Succeeded" ? "success" : "danger"}>{s.runs[0].status} ({s.runs[0].assets?.classified}/{s.runs[0].assets?.discovered})</Badge> : "never",
                <Button size="small" onClick={() => run(async () => { await api.runScan(name, sc.source, s.name); await loadScans(sc.source); })}>Run scan</Button>])} />
            </>}
          </CapabilityContainer>)}
        {tab === "rules" && (
          <CapabilityContainer id="azure.purview.classification" title="Classification rules and scan rulesets">
            <div style={row}>
              <Field label="Rule name"><Input value={rl.name} onChange={(_, d) => setRl({ ...rl, name: d.value })} aria-label="Rule name" /></Field>
              <Field label="Classification"><Input value={rl.classification} onChange={(_, d) => setRl({ ...rl, classification: d.value })} aria-label="Classification name" /></Field>
              <Field label="Regex"><Input value={rl.pattern} onChange={(_, d) => setRl({ ...rl, pattern: d.value })} aria-label="Regex pattern" /></Field>
              <Button appearance="primary" disabled={!rl.name || !rl.classification || !rl.pattern} onClick={() => run(() => api.putRegexRule(name, rl.name, rl.classification, rl.pattern))}>Add rule</Button>
            </div>
            <Table head={["Rule", "Classification", "Status", ""]} empty="No custom rules." rows={(rules.data || []).map((r) => [r.name, r.properties.classificationName, r.properties.ruleStatus, <Button size="small" onClick={() => run(() => api.deleteRule(name, r.name))}>Delete</Button>])} />
            <h4>Scan rulesets</h4>
            <div style={row}>
              <Field label="Ruleset name"><Input value={rs.name} onChange={(_, d) => setRs({ ...rs, name: d.value })} aria-label="Ruleset name" /></Field>
              <Field label="Custom rules (comma separated)"><Input value={rs.rules} onChange={(_, d) => setRs({ ...rs, rules: d.value })} aria-label="Included custom rules" /></Field>
              <Button appearance="primary" disabled={!rs.name} onClick={() => run(() => api.putRuleset(name, rs.name, rs.rules.split(",").map((x) => x.trim()).filter(Boolean)))}>Add ruleset</Button>
            </div>
            <Table head={["Ruleset", "Custom rules"]} empty="No custom rulesets." rows={(rulesets.data || []).map((r) => [r.name, (r.properties.includedCustomClassificationRuleNames || []).join(", ")])} />
          </CapabilityContainer>)}
        {tab === "glossary" && (
          <CapabilityContainer id="azure.purview.glossary" title="Glossary terms">
            <div style={row}>
              <Field label="Term"><Input value={tm.name} onChange={(_, d) => setTm({ ...tm, name: d.value })} aria-label="Term name" /></Field>
              <Field label="Description"><Input value={tm.description} onChange={(_, d) => setTm({ ...tm, description: d.value })} aria-label="Term description" style={{ minWidth: 280 }} /></Field>
              <Button appearance="primary" disabled={!tm.name} onClick={() => run(() => api.createTerm(name, tm.name, tm.description))}>Create term</Button>
            </div>
            <Table head={["Term", "Status", "Description", ""]} empty="No terms." rows={(terms.data || []).map((t) => [t.name, t.status, t.longDescription, <Button size="small" onClick={() => run(() => api.deleteTerm(name, t.guid))}>Delete</Button>])} />
          </CapabilityContainer>)}
        {tab === "search" && (
          <CapabilityContainer id="azure.purview.search" title="Catalog search">
            <div style={row}>
              <Field label="Keywords"><Input value={q.keywords} onChange={(_, d) => setQ({ ...q, keywords: d.value })} aria-label="Search keywords" /></Field>
              <Field label="Classification filter"><Input value={q.classification} onChange={(_, d) => setQ({ ...q, classification: d.value })} aria-label="Classification filter" placeholder="MICROSOFT.PERSONAL.EMAIL" style={{ minWidth: 300 }} /></Field>
              <Button appearance="primary" onClick={() => run(async () => setHits((await api.search(name, q.keywords, q.classification)).value))}>Search</Button>
            </div>
            {hits && <Table head={["Asset", "Qualified name", "Classifications"]} empty="No scanned assets match." rows={hits.map((h) => [h.name, h.qualifiedName, (h.classification || []).join(", ")])} />}
          </CapabilityContainer>)}
        {tab === "lineage" && (
          <CapabilityContainer id="azure.purview.lineage" title="Lineage">
            <div style={row}>
              <Field label="Entity name"><Input value={ln.name} onChange={(_, d) => setLn({ ...ln, name: d.value })} aria-label="Entity name" /></Field>
              <Field label="Qualified name"><Input value={ln.qn} onChange={(_, d) => setLn({ ...ln, qn: d.value })} aria-label="Qualified name" style={{ minWidth: 280 }} /></Field>
              <Field label="Type"><Select value={ln.type} onChange={(_, d) => setLn({ ...ln, type: d.value })} aria-label="Entity type"><option>azure_blob_path</option><option>azure_sql_table</option><option>azure_postgresql_table</option><option>Process</option></Select></Field>
              {ln.type === "Process" && <>
                <Field label="Input guids (comma)"><Input value={ln.inputs} onChange={(_, d) => setLn({ ...ln, inputs: d.value })} aria-label="Process inputs" /></Field>
                <Field label="Output guids (comma)"><Input value={ln.outputs} onChange={(_, d) => setLn({ ...ln, outputs: d.value })} aria-label="Process outputs" /></Field></>}
              <Button appearance="primary" disabled={!ln.name || !ln.qn} onClick={() => run(async () => {
                const list = (x) => x.split(",").map((g) => g.trim()).filter(Boolean);
                await (ln.type === "Process" ? api.putProcess(name, ln.name, ln.qn, list(ln.inputs), list(ln.outputs)) : api.putEntity(name, ln.type, ln.name, ln.qn));
                setEnts(await api.listEntities(name)); })}>Save entity</Button>
              <Button onClick={() => run(async () => setEnts(await api.listEntities(name)))}>Refresh</Button>
            </div>
            <Table head={["Entity", "Type", "Guid", ""]} empty="No entities. Scan a source or create one." rows={ents.map((e) => [e.name, e.entityType, <code>{e.id}</code>,
              <><Button size="small" onClick={() => run(async () => { setLn({ ...ln, base: e.id }); setLineage(await api.getLineage(name, e.id)); })}>Lineage</Button>{" "}<Button size="small" onClick={() => run(async () => { await api.deleteEntity(name, e.id); setEnts(await api.listEntities(name)); })}>Delete</Button></>])} />
            {lineage && <>
              <h4>Lineage of {lineage.guidEntityMap?.[lineage.baseEntityGuid]?.displayText}</h4>
              <Table head={["From", "To"]} empty="No lineage edges." rows={(lineage.relations || []).map((r) => [lineage.guidEntityMap[r.fromEntityId]?.displayText, lineage.guidEntityMap[r.toEntityId]?.displayText])} />
            </>}
          </CapabilityContainer>)}
        {tab === "insights" && (
          <CapabilityContainer id="azure.purview.insights" title="Insights">
            <div style={row}>
              <Field label="Report"><Select value={rep.report} onChange={(_, d) => setRep({ report: d.value, data: null })} aria-label="Insights report">{["summary", "assets", "classifications", "scans", "glossary", "sources", "lineage"].map((x) => <option key={x}>{x}</option>)}</Select></Field>
              <Button appearance="primary" onClick={() => run(async () => setRep({ ...rep, data: await api.insights(name, rep.report) }))}>Run</Button>
            </div>
            {rep.data && <pre style={{ maxHeight: 360, overflow: "auto" }}>{JSON.stringify(rep.data, null, 2)}</pre>}
          </CapabilityContainer>)}
        {tab === "policies" && (
          <CapabilityContainer id="azure.purview.policies" title="Access policies (metadata policies)">
            <div style={row}><Button onClick={() => run(async () => setPols(await api.listPolicies(name)))}>Load policies</Button></div>
            <Table head={["Policy", "Collection", "Version", "Decision rules"]} empty="No policies loaded." rows={pols.map((x) => [x.name, x.properties.collection?.referenceName, x.version, (x.properties.decisionRules || []).length])} />
            <p style={{ opacity: 0.7 }}>Stored and validated, not enforced.</p>
          </CapabilityContainer>)}
        {tab === "private" && (
          <CapabilityContainer id="azure.purview.accounts" title="Private endpoint connections">
            <div style={row}><Button onClick={() => run(async () => setPecs(await api.listPrivateConnections(rg, name)))}>Load connections</Button></div>
            <Table head={["Connection", "Private endpoint", "State", ""]} empty="No private endpoint connections loaded." rows={pecs.map((c) => [c.name, (c.properties.privateEndpoint?.id || "").split("/").pop(), c.properties.privateLinkServiceConnectionState?.status,
              <><Button size="small" onClick={() => run(async () => { await api.setPrivateConnection(rg, name, c.name, "Approved", "Approved in the console"); setPecs(await api.listPrivateConnections(rg, name)); })}>Approve</Button>{" "}
                <Button size="small" onClick={() => run(async () => { await api.setPrivateConnection(rg, name, c.name, "Rejected", "Rejected in the console"); setPecs(await api.listPrivateConnections(rg, name)); })}>Reject</Button></>])} />
          </CapabilityContainer>)}
      </>}
    </>
  );
}

export default function Purview({ params = {} }) {
  const list = useAsync(api.listAccounts, []);
  const [form, setForm] = useState({ name: "", rg: DEFAULT_RG, location: "eastus" });
  const [err, setErr] = useState(null);
  const run = async (fn) => { setErr(null); try { await fn(); } catch (e) { setErr(e); } list.reload(); };
  const sel = params.rg && params.name ? { rg: decodeURIComponent(params.rg), name: decodeURIComponent(params.name) } : null;
  return (
    <>
      <TitleRow title="Microsoft Purview" subtitle="Vyomi simulator (default directory)" glyph={<Glyph id="keyvaults" />} closeHref="#/" />
      <div className="vy-page">
        <ErrorBar error={err || list.error} title="Microsoft Purview" />
        {sel ? <Account rg={sel.rg} name={sel.name} /> : (
          <CapabilityContainer id="azure.purview.accounts" title="Purview accounts">
            <div style={row}>
              <Field label="Name"><Input value={form.name} onChange={(_, d) => setForm({ ...form, name: d.value })} aria-label="Purview account name" /></Field>
              <Field label="Resource group"><Input value={form.rg} onChange={(_, d) => setForm({ ...form, rg: d.value })} aria-label="Resource group" /></Field>
              <Field label="Location"><Select value={form.location} onChange={(_, d) => setForm({ ...form, location: d.value })} aria-label="Location">{LOCATIONS.map(([id, l]) => <option key={id} value={id}>{l}</option>)}</Select></Field>
              <Button appearance="primary" disabled={!form.name} onClick={() => run(() => api.createAccount(form.rg, form.name, form.location))}>Create</Button>
            </div>
            {list.loading && !list.data ? <Loading /> : <Table head={["Name", "Resource group", "Location", "State", ""]} empty="No Purview accounts."
              rows={(list.data || []).map((r) => [<a href={`#/purview/${encodeURIComponent(r.resourceGroup)}/${encodeURIComponent(r.name)}`}>{r.name}</a>, r.resourceGroup, locationLabel(r.location),
                r.properties?.provisioningState, <Button size="small" onClick={() => run(() => api.deleteAccount(r.resourceGroup, r.name))}>Delete</Button>])} />}
          </CapabilityContainer>)}
      </div>
    </>
  );
}
