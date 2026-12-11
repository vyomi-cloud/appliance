/* Managed HSM pools: list + create, then per pool: overview and security domain activation, keys, local RBAC. */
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

function Table({ head, rows, empty }) {
  if (!rows.length) return <p style={{ opacity: 0.7 }}>{empty}</p>;
  return <table style={{ borderCollapse: "collapse", minWidth: 480 }}><thead><tr>{head.map((h) => <th key={h} style={th}>{h}</th>)}</tr></thead>
    <tbody>{rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j} style={td}>{c}</td>)}</tr>)}</tbody></table>;
}

function Pool({ rg, name }) {
  const pool = useAsync(() => api.getPool(rg, name), [rg, name]);
  const keys = useAsync(() => api.listKeys(name).catch((e) => { if (e.status === 403) return []; throw e; }), [name, pool.data?.properties?.provisioningState]);
  const dkeys = useAsync(() => api.listDeletedKeys(name).catch((e) => { if (e.status === 403) return []; throw e; }), [name, pool.data?.properties?.provisioningState]);
  const [bk, setBk] = useState("");
  const roles = useAsync(() => api.listRoleDefinitions(name), [name]);
  const assigns = useAsync(() => api.listAssignments(name), [name]);
  const [tab, setTab] = useState("overview");
  const [err, setErr] = useState(null);
  const [kn, setKn] = useState({ name: "", kty: "RSA-HSM" });
  const [ra, setRa] = useState({ role: "", principal: api.CALLER, scope: "/" });
  const p = pool.data?.properties;
  const active = p?.securityDomainProperties?.activationStatus === "Active";
  const run = async (fn) => { setErr(null); try { await fn(); } catch (e) { setErr(e); } pool.reload(); keys.reload(); dkeys.reload(); assigns.reload(); };
  const roleName = (id) => (roles.data || []).find((r) => id.endsWith(r.name))?.properties.roleName || id.split("/").pop();
  return (
    <>
      <ErrorBar error={err || pool.error} title="Managed HSM" />
      {pool.loading && !pool.data ? <Loading /> : p && <>
        <TabList selectedValue={tab} onTabSelect={(_, d) => setTab(d.value)}><Tab value="overview">Overview</Tab><Tab value="keys">Keys</Tab><Tab value="rbac">Local RBAC</Tab></TabList>
        {tab === "overview" && (
          <CapabilityContainer id="azure.managedhsm.security_domain" title="Security domain">
            <p>HSM URI: <code>{p.hsmUri}</code></p>
            <p>State: <Badge appearance="filled" color={active ? "success" : "warning"}>{p.securityDomainProperties?.activationStatus}</Badge> {p.provisioningState}</p>
            <p>{p.securityDomainProperties?.activationStatusMessage}</p>
            {!active && <Button appearance="primary" onClick={() => run(() => api.activate(name))}>Download security domain (activate)</Button>}
            {active && <p>Quorum {p.securityDomainProperties.quorum} of {p.securityDomainProperties.shares}.</p>}
          </CapabilityContainer>)}
        {tab === "keys" && (
          <CapabilityContainer id="azure.managedhsm.keys" title="Keys">
            {!active && <p>Activate the security domain first: key operations are refused until then.</p>}
            <div style={{ display: "flex", gap: 8, alignItems: "flex-end", marginBottom: 10 }}>
              <Field label="Key name"><Input value={kn.name} onChange={(_, d) => setKn({ ...kn, name: d.value })} aria-label="Key name" /></Field>
              <Field label="Type"><Select value={kn.kty} onChange={(_, d) => setKn({ ...kn, kty: d.value })} aria-label="Key type"><option>RSA-HSM</option><option>EC-HSM</option><option>oct-HSM</option></Select></Field>
              <Button appearance="primary" disabled={!kn.name || !active} onClick={() => run(() => api.createKey(name, kn.name, kn.kty))}>Create key</Button>
              <Button disabled={!kn.name || !active} onClick={() => run(() => api.createExchangeKey(name, kn.name))}>Create key-exchange key (BYOK)</Button>
              <Button disabled={!active} onClick={() => run(() => api.assignRole(name, api.CRYPTO_USER, api.CALLER, "/"))}>Grant me Managed HSM Crypto User</Button>
            </div>
            <Table head={["Name", "Enabled", ""]} empty="No keys (the initial administrators manage roles, not keys: grant yourself Crypto User)." rows={(keys.data || []).map((k) => { const n = k.kid.split("/keys/")[1].split("/")[0];
              return [n, String(k.attributes?.enabled), <span><Button size="small" onClick={() => run(async () => setBk(await api.backupKey(name, n)))}>Backup</Button> <Button size="small" onClick={() => run(() => api.deleteKey(name, n))}>Delete</Button></span>]; })} />
            {bk && <Field label="Key backup (restorable only on pools sharing this security domain)"><Input value={bk} readOnly aria-label="Key backup blob" /></Field>}
            <h4>Deleted keys</h4>
            <Table head={["Name", "Scheduled purge", ""]} empty="No deleted keys." rows={(dkeys.data || []).map((k) => { const n = k.kid.split("/deletedkeys/")[1].split("/")[0];
              return [n, new Date(k.scheduledPurgeDate * 1000).toLocaleDateString(), <span><Button size="small" onClick={() => run(() => api.recoverKey(name, n))}>Recover</Button> <Button size="small" onClick={() => run(() => api.purgeKey(name, n))}>Purge</Button></span>]; })} />
          </CapabilityContainer>)}
        {tab === "rbac" && (
          <CapabilityContainer id="azure.managedhsm.rbac" title="Local RBAC">
            <div style={{ display: "flex", gap: 8, alignItems: "flex-end", marginBottom: 10, flexWrap: "wrap" }}>
              <Field label="Role"><Select value={ra.role || (roles.data?.[0]?.name || "")} onChange={(_, d) => setRa({ ...ra, role: d.value })} aria-label="Role">
                {(roles.data || []).map((r) => <option key={r.name} value={r.name}>{r.properties.roleName}</option>)}</Select></Field>
              <Field label="Principal object id"><Input value={ra.principal} onChange={(_, d) => setRa({ ...ra, principal: d.value })} aria-label="Principal object id" style={{ minWidth: 300 }} /></Field>
              <Field label="Scope"><Select value={ra.scope} onChange={(_, d) => setRa({ ...ra, scope: d.value })} aria-label="Scope"><option value="/">/ (all)</option><option value="/keys">/keys</option></Select></Field>
              <Button appearance="primary" onClick={() => run(() => api.assignRole(name, ra.role || roles.data[0].name, ra.principal, ra.scope))}>Add assignment</Button>
            </div>
            <Table head={["Role", "Principal", "Scope", ""]} empty="No local role assignments (the initial administrators hold Managed HSM Administrator implicitly: role and security-domain management only, no key access)."
              rows={(assigns.data || []).map((a) => [roleName(a.properties.roleDefinitionId), a.properties.principalId, a.properties.scope, <Button size="small" onClick={() => run(() => api.removeAssignment(name, a))}>Remove</Button>])} />
          </CapabilityContainer>)}
      </>}
    </>
  );
}

export default function ManagedHsm({ params = {} }) {
  const list = useAsync(api.listPools, []);
  const [form, setForm] = useState({ name: "", rg: DEFAULT_RG, location: "eastus", admin: api.CALLER });
  const [err, setErr] = useState(null);
  const run = async (fn) => { setErr(null); try { await fn(); } catch (e) { setErr(e); } list.reload(); };
  const sel = params.rg && params.name ? { rg: decodeURIComponent(params.rg), name: decodeURIComponent(params.name) } : null;
  return (
    <>
      <TitleRow title="Managed HSMs" subtitle="Vyomi simulator (default directory)" glyph={<Glyph id="keyvaults" />} closeHref="#/" />
      <div className="vy-page">
        <ErrorBar error={err || list.error} title="Managed HSMs" />
        {sel ? <Pool rg={sel.rg} name={sel.name} /> : (
          <CapabilityContainer id="azure.managedhsm.arm" title="Managed HSM pools">
            <div style={{ display: "flex", gap: 8, alignItems: "flex-end", marginBottom: 12, flexWrap: "wrap" }}>
              <Field label="Name"><Input value={form.name} onChange={(_, d) => setForm({ ...form, name: d.value })} aria-label="Managed HSM name" /></Field>
              <Field label="Resource group"><Input value={form.rg} onChange={(_, d) => setForm({ ...form, rg: d.value })} aria-label="Resource group" /></Field>
              <Field label="Location"><Select value={form.location} onChange={(_, d) => setForm({ ...form, location: d.value })} aria-label="Location">{LOCATIONS.map(([id, l]) => <option key={id} value={id}>{l}</option>)}</Select></Field>
              <Field label="Initial administrator object id"><Input value={form.admin} onChange={(_, d) => setForm({ ...form, admin: d.value })} aria-label="Administrator object id" style={{ minWidth: 300 }} /></Field>
              <Button appearance="primary" disabled={!form.name} onClick={() => run(() => api.createPool(form.rg, form.name, form.location, form.admin))}>Create</Button>
            </div>
            {list.loading && !list.data ? <Loading /> : <Table head={["Name", "Resource group", "Location", "State", ""]} empty="No managed HSMs."
              rows={(list.data || []).map((r) => [<a href={`#/managedhsm/${encodeURIComponent(r.resourceGroup)}/${encodeURIComponent(r.name)}`}>{r.name}</a>, r.resourceGroup, locationLabel(r.location),
                r.properties?.securityDomainProperties?.activationStatus, <Button size="small" onClick={() => run(() => api.deletePool(r.resourceGroup, r.name))}>Delete</Button>])} />}
          </CapabilityContainer>)}
      </div>
    </>
  );
}
