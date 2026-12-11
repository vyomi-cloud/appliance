/* Microsoft Sentinel (Microsoft.SecurityInsights) over native ARM (core/azure_sentinel_core.py): pick a Log Analytics workspace, enable Sentinel, then
 * Incidents (status / classification updates), Analytics rules (scheduled KQL over the simulator audit feed or ingested rows), Watchlists and Data connectors.
 * Grade C: the simulator has no tenant telemetry; rules run over the ARM audit feed and rows posted with vyomiIngest. */
import { useState } from "react";
import { Button, Link, Select, Tab, TabList } from "@fluentui/react-components";
import { useNotify } from "../../../common/notify.jsx";
import { useAsync } from "../../../common/useAsync.js";
import { restJson } from "../../../common/wire.js";
import { getSubscription } from "../../kit/arm.js";
import BrowseGrid from "../../kit/BrowseGrid.jsx";
import { TitleRow } from "../../kit/ResourceBlade.jsx";
import { ErrorBar, Glyph, InfoBar, Loading } from "../../kit/common.jsx";

const V = "2023-02-01";
const sub = () => `/subscriptions/${getSubscription()}`;
const rgOf = (id = "") => (id.split("/resourceGroups/")[1] || "").split("/")[0];
const wsPath = (rg, ws) => `${sub()}/resourceGroups/${encodeURIComponent(rg)}/providers/Microsoft.OperationalInsights/workspaces/${encodeURIComponent(ws)}`;
const si = (rg, ws, tail = "") => `${wsPath(rg, ws)}/providers/Microsoft.SecurityInsights/${tail}`;
const get = (path) => restJson("GET", path, { query: { "api-version": V } });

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
    try { await restJson("PUT", si(rg, ws, "onboardingStates/default"), { query: { "api-version": V }, body: { properties: {} } }); notify.success("Microsoft Sentinel enabled.", "Add Microsoft Sentinel"); state.reload(); }
    catch (e) { notify.error(String(e.message || e), "Add Microsoft Sentinel"); }
  };
  return (
    <>
      <TitleRow title="Microsoft Sentinel" subtitle="Vyomi simulator (default directory)" glyph={<Glyph id="defender" />} closeHref="#/" />
      <div className="vy-page">
        <InfoBar>Grade C: analytics rules run over the simulator's ARM audit feed and rows you ingest. There is no tenant telemetry, Fusion/ML detection, UEBA or playbooks.</InfoBar>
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
              <Tab value="incidents">Incidents</Tab><Tab value="rules">Analytics</Tab><Tab value="watchlists">Watchlists</Tab><Tab value="connectors">Data connectors</Tab>
            </TabList>
            {tab === "incidents" && <Incidents rg={rg} ws={ws} />}
            {tab === "rules" && <Simple rg={rg} ws={ws} tail="alertRules" name="analytics rule" cols={[["displayName", (r) => r.properties?.displayName], ["kind", (r) => r.kind], ["severity", (r) => r.properties?.severity], ["enabled", (r) => String(r.properties?.enabled)], ["frequency", (r) => r.properties?.queryFrequency]]} />}
            {tab === "watchlists" && <Simple rg={rg} ws={ws} tail="watchlists" name="watchlist" cols={[["alias", (r) => r.properties?.watchlistAlias], ["displayName", (r) => r.properties?.displayName], ["searchKey", (r) => r.properties?.itemsSearchKey]]} />}
            {tab === "connectors" && <Simple rg={rg} ws={ws} tail="dataConnectors" name="data connector" cols={[["name", (r) => r.name], ["kind", (r) => r.kind], ["state", (r) => r.properties?.vyomiConnectionState]]} />}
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

function Incidents({ rg, ws }) {
  const notify = useNotify();
  const d = useAsync(async () => (await get(si(rg, ws, "incidents"))).value || [], [rg, ws]);
  const set = async (row, status) => {
    const p = row.properties;
    const body = { properties: { title: p.title, severity: p.severity, status, ...(status === "Closed" ? { classification: "Undetermined" } : {}) } };
    try { await restJson("PUT", si(rg, ws, `incidents/${row.name}`), { query: { "api-version": V }, body }); notify.success(`Incident #${p.incidentNumber} is now ${status}.`, "Update incident"); d.reload(); }
    catch (e) { notify.error(String(e.message || e), "Update incident"); }
  };
  return <BrowseGrid resourceName="incident" items={d.data || []} loading={d.loading} error={d.error} onRefresh={d.reload} subscriptionLabel="" csvName="incidents.csv"
    columns={[{ key: "number", label: "No.", value: (r) => r.properties.incidentNumber }, { key: "title", label: "Title", value: (r) => r.properties.title },
      { key: "severity", label: "Severity", value: (r) => r.properties.severity }, { key: "status", label: "Status", value: (r) => r.properties.status },
      { key: "alerts", label: "Alerts", value: (r) => r.properties.additionalData?.alertsCount },
      { key: "act", label: "Actions", render: (r) => <span style={{ display: "flex", gap: 8 }}>
        <Link as="button" onClick={() => set(r, "Active")}>Activate</Link><Link as="button" onClick={() => set(r, "Closed")}>Close</Link></span> }]} />;
}
