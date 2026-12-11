/* Policy initiatives, exemptions, remediation tasks and the Vyomi "Test a policy" action
 * (core/azure_policy_ext_core.py). Used as extra tabs of PolicyPanel. */
import { useState } from "react";
import { Button, Field, Input, Select, Spinner, Textarea } from "@fluentui/react-components";
import { useNotify } from "../../common/notify.jsx";
import { useAsync } from "../../common/useAsync.js";
import { restJson } from "../../common/wire.js";
import { ErrorBar } from "./common.jsx";
import { getSubscription } from "./arm.js";

const sub = () => `/subscriptions/${getSubscription()}`;
const scopePath = (rg) => (rg ? `${sub()}/resourceGroups/${rg}` : sub());
const AUTH = "/providers/Microsoft.Authorization";
const PI = "/providers/Microsoft.PolicyInsights";

export const listSets = async () => (await restJson("GET", `${sub()}${AUTH}/policySetDefinitions`, { query: { "api-version": "2021-06-01" } })).value || [];

export function InitiativesTab({ sets }) {
  return (
    <>
      <p className="vy-muted" style={{ fontSize: 12 }}>Initiatives (policy sets) group definitions with shared parameters and control groups. The built-ins are a labelled Vyomi subset.</p>
      <table className="vy-grid" data-testid="policy-initiatives">
        <thead><tr><th>Name</th><th>Type</th><th>Category</th><th>Definitions</th><th>Groups</th></tr></thead>
        <tbody>{(sets.data || []).map((s) => (
          <tr key={s.name}><td>{s.properties?.displayName || s.name}</td><td>{s.properties?.policyType || "Custom"}</td><td>{s.properties?.metadata?.category || "--"}</td>
            <td>{(s.properties?.policyDefinitions || []).length}</td><td>{(s.properties?.policyDefinitionGroups || []).length}</td></tr>
        ))}</tbody>
      </table>
    </>
  );
}

export function ExemptionsTab({ rg, assignments }) {
  const notify = useNotify();
  const list = useAsync(async () => (await restJson("GET", `${scopePath(rg)}${AUTH}/policyExemptions`, { query: { "api-version": "2022-07-01-preview" } })).value || [], [rg]);
  const [name, setName] = useState("");
  const [aid, setAid] = useState("");
  const [cat, setCat] = useState("Waiver");
  const [exp, setExp] = useState("");
  const a = aid || assignments[0]?.id || "";
  const go = async () => {
    try {
      await restJson("PUT", `${scopePath(rg)}${AUTH}/policyExemptions/${encodeURIComponent(name)}`, { query: { "api-version": "2022-07-01-preview" },
        body: { properties: { policyAssignmentId: a, exemptionCategory: cat, ...(exp ? { expiresOn: new Date(exp).toISOString() } : {}) } } });
      notify.success(`Exemption '${name}' was created.`, "Create exemption"); setName(""); list.reload();
    } catch (e) { notify.error(e, "Failed to create exemption"); }
  };
  return (
    <>
      <ErrorBar error={list.error} />
      <div style={{ display: "flex", gap: 8, alignItems: "flex-end", flexWrap: "wrap", margin: "8px 0" }}>
        <Field label="Exemption name"><Input value={name} onChange={(_, x) => setName(x.value)} aria-label="Exemption name" /></Field>
        <Field label="Assignment"><Select value={a} onChange={(_, x) => setAid(x.value)} aria-label="Exemption assignment">{assignments.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</Select></Field>
        <Field label="Category"><Select value={cat} onChange={(_, x) => setCat(x.value)} aria-label="Exemption category"><option>Waiver</option><option>Mitigated</option></Select></Field>
        <Field label="Expires on"><Input type="date" value={exp} onChange={(_, x) => setExp(x.value)} aria-label="Expires on" /></Field>
        <Button appearance="primary" disabled={!name.trim() || !a} onClick={go}>Create exemption</Button>
      </div>
      <table className="vy-grid" data-testid="policy-exemptions">
        <thead><tr><th>Name</th><th>Assignment</th><th>Category</th><th>Expires</th><th /></tr></thead>
        <tbody>{list.loading ? <tr><td colSpan={5}><Spinner size="tiny" /></td></tr> : (list.data || []).length ? list.data.map((e) => (
          <tr key={e.name}><td>{e.name}</td><td>{String(e.properties?.policyAssignmentId || "").split("/").pop()}</td><td>{e.properties?.exemptionCategory}</td><td>{e.properties?.expiresOn || "never"}</td>
            <td><Button size="small" onClick={async () => { try { await restJson("DELETE", `${scopePath(rg)}${AUTH}/policyExemptions/${encodeURIComponent(e.name)}`, { query: { "api-version": "2022-07-01-preview" } }); list.reload(); } catch (x) { notify.error(x, "Delete failed"); } }}>Delete</Button></td></tr>
        )) : <tr><td colSpan={5} className="vy-muted">No exemptions at this scope.</td></tr>}</tbody>
      </table>
    </>
  );
}

export function RemediationTab({ rg, assignments, onDone }) {
  const notify = useNotify();
  const list = useAsync(async () => (await restJson("GET", `${scopePath(rg)}${PI}/remediations`, { query: { "api-version": "2021-10-01" } })).value || [], [rg]);
  const [name, setName] = useState("");
  const [aid, setAid] = useState("");
  const [ref, setRef] = useState("");
  const a = aid || assignments[0]?.id || "";
  const go = async () => {
    try {
      await restJson("PUT", `${scopePath(rg)}${PI}/remediations/${encodeURIComponent(name)}`, { query: { "api-version": "2021-10-01" },
        body: { properties: { policyAssignmentId: a, ...(ref ? { policyDefinitionReferenceId: ref } : {}) } } });
      notify.success(`Remediation task '${name}' ran.`, "Create remediation task"); setName(""); list.reload(); onDone && onDone();
    } catch (e) { notify.error(e, "Failed to create remediation task"); }
  };
  return (
    <>
      <p className="vy-muted" style={{ fontSize: 12 }}>A remediation task runs the modify operations or the deployIfNotExists template of an assignment (it needs the assignment's managed identity) over its non-compliant resources.</p>
      <ErrorBar error={list.error} />
      <div style={{ display: "flex", gap: 8, alignItems: "flex-end", flexWrap: "wrap", margin: "8px 0" }}>
        <Field label="Task name"><Input value={name} onChange={(_, x) => setName(x.value)} aria-label="Remediation task name" /></Field>
        <Field label="Assignment"><Select value={a} onChange={(_, x) => setAid(x.value)} aria-label="Remediation assignment">{assignments.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</Select></Field>
        <Field label="Policy reference id (initiatives)"><Input value={ref} onChange={(_, x) => setRef(x.value)} aria-label="Policy definition reference id" /></Field>
        <Button appearance="primary" disabled={!name.trim() || !a} onClick={go}>Remediate</Button>
      </div>
      <table className="vy-grid" data-testid="policy-remediations">
        <thead><tr><th>Task</th><th>Assignment</th><th>State</th><th>Deployments</th><th /></tr></thead>
        <tbody>{list.loading ? <tr><td colSpan={5}><Spinner size="tiny" /></td></tr> : (list.data || []).length ? list.data.map((r) => (
          <tr key={r.name}><td>{r.name}</td><td>{String(r.properties?.policyAssignmentId || "").split("/").pop()}</td><td>{r.properties?.provisioningState}</td>
            <td>{r.properties?.deploymentStatus?.successfulDeployments}/{r.properties?.deploymentStatus?.totalDeployments}</td>
            <td><Button size="small" onClick={async () => { try { await restJson(["Accepted", "Running", "Evaluating"].includes(r.properties?.provisioningState) ? "POST" : "DELETE",
              `${scopePath(rg)}${PI}/remediations/${encodeURIComponent(r.name)}${["Accepted", "Running", "Evaluating"].includes(r.properties?.provisioningState) ? "/cancel" : ""}`, { query: { "api-version": "2021-10-01" } }); list.reload(); } catch (x) { notify.error(x, "Failed"); } }}>
              {["Accepted", "Running", "Evaluating"].includes(r.properties?.provisioningState) ? "Cancel" : "Delete"}</Button></td></tr>
        )) : <tr><td colSpan={5} className="vy-muted">No remediation tasks at this scope.</td></tr>}</tbody>
      </table>
    </>
  );
}

const SAMPLE = JSON.stringify({ resource: { type: "Microsoft.Storage/storageAccounts", name: "sample", location: "eastus", tags: {}, properties: { supportsHttpsTrafficOnly: false } }, parameters: {} }, null, 2);

export function EvaluateTab({ defs, sets }) {
  const notify = useNotify();
  const [target, setTarget] = useState("");
  const [body, setBody] = useState(SAMPLE);
  const [out, setOut] = useState(null);
  const all = [...(sets || []).map((s) => ({ key: `set:${s.name}`, label: `Initiative: ${s.properties?.displayName || s.name}` })), ...(defs || []).map((d) => ({ key: `def:${d.name}`, label: d.properties?.displayName || d.name }))];
  const t = target || all[0]?.key || "";
  const go = async () => {
    try {
      const [kind, name] = [t.split(":")[0], t.slice(t.indexOf(":") + 1)];
      setOut(await restJson("POST", `${sub()}${AUTH}/${kind === "set" ? "policySetDefinitions" : "policyDefinitions"}/${encodeURIComponent(name)}/vyomiEvaluate`, { query: { "api-version": "2021-06-01" }, body: JSON.parse(body) }));
    } catch (e) { notify.error(e, "Evaluation failed"); }
  };
  return (
    <>
      <p className="vy-muted" style={{ fontSize: 12 }}>Vyomi action: test a definition or initiative against a sample resource. Nothing is created or changed.</p>
      <Field label="Policy or initiative"><Select value={t} onChange={(_, x) => setTarget(x.value)} aria-label="Policy to test">{all.map((x) => <option key={x.key} value={x.key}>{x.label}</option>)}</Select></Field>
      <Field label="Sample resource and parameters (JSON)"><Textarea rows={8} value={body} onChange={(_, x) => setBody(x.value)} aria-label="Sample resource" /></Field>
      <div style={{ margin: "8px 0" }}><Button appearance="primary" onClick={go}>Evaluate</Button></div>
      {out && <pre data-testid="policy-evaluate-result" style={{ fontSize: 12, maxHeight: 280, overflow: "auto" }}>{JSON.stringify(out, null, 2)}</pre>}
    </>
  );
}
