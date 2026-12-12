/* Defender for Cloud wave 3 (core/azure_defender_ext_core.py): regulatory compliance standards from the assigned
 * Policy initiatives, just-in-time VM access, auto-provisioning and security contacts. */
import { useState } from "react";
import { Badge, Button, Field, Input, Select } from "@fluentui/react-components";
import { useAsync } from "../../../common/useAsync.js";
import { useNotify } from "../../../common/notify.jsx";
import { restJson } from "../../../common/wire.js";
import { CapabilityContainer } from "../../kit/Capability.jsx";
import { ErrorBar, InfoBar, Loading } from "../../kit/common.jsx";
import { getSubscription } from "../../kit/arm.js";
import DefenderShell, { LABEL } from "./DefenderShell.jsx";

const SEC = () => `/subscriptions/${getSubscription()}/providers/Microsoft.Security`;
const RC = "2019-01-01-preview";

export function RegulatoryStandards() {
  const [std, setStd] = useState("");
  const [ctl, setCtl] = useState("");
  const list = useAsync(async () => (await restJson("GET", `${SEC()}/regulatoryComplianceStandards`, { query: { "api-version": RC } })).value || [], []);
  const controls = useAsync(async () => (std ? (await restJson("GET", `${SEC()}/regulatoryComplianceStandards/${std}/regulatoryComplianceControls`, { query: { "api-version": RC } })).value || [] : []), [std]);
  const assess = useAsync(async () => (std && ctl ? (await restJson("GET", `${SEC()}/regulatoryComplianceStandards/${std}/regulatoryComplianceControls/${ctl}/regulatoryComplianceAssessments`, { query: { "api-version": RC } })).value || [] : []), [std, ctl]);
  const tone = (s) => (s === "Passed" ? "success" : s === "Failed" ? "danger" : "informative");
  return (
    <CapabilityContainer id="azure.defender.compliance" title="Policy initiatives (regulatory standards)">
      <ErrorBar error={list.error} />
      {list.loading && !list.data ? <Loading /> : (
        <table className="vy-grid" data-testid="reg-standards"><thead><tr><th>Standard</th><th>State</th><th>Passed controls</th><th>Failed controls</th><th>Skipped</th></tr></thead>
          <tbody>{(list.data || []).map((s) => (
            <tr key={s.name} onClick={() => { setStd(s.name); setCtl(""); }} style={{ cursor: "pointer", fontWeight: s.name === std ? 600 : 400 }}>
              <td>{s.name}{s.properties?.vyomiDefaultAssignment ? " (assigned by default)" : ""}</td><td><Badge appearance="tint" color={tone(s.properties?.state)}>{s.properties?.state}</Badge></td>
              <td>{s.properties?.passedControls}</td><td>{s.properties?.failedControls}</td><td>{s.properties?.skippedControls}</td></tr>))}</tbody></table>)}
      {std && (<><div className="vy-panel-title" style={{ marginTop: 12 }}>{std}: controls</div>
        <table className="vy-grid"><thead><tr><th>Control</th><th>State</th><th>Passed</th><th>Failed</th></tr></thead>
          <tbody>{(controls.data || []).map((c) => (<tr key={c.name} onClick={() => setCtl(c.name)} style={{ cursor: "pointer", fontWeight: c.name === ctl ? 600 : 400 }}>
            <td>{c.name}</td><td>{c.properties?.state}</td><td>{c.properties?.passedAssessments}</td><td>{c.properties?.failedAssessments}</td></tr>))}</tbody></table></>)}
      {ctl && (<><div className="vy-panel-title" style={{ marginTop: 12 }}>{ctl}: assessments</div>
        <table className="vy-grid"><thead><tr><th>Assessment</th><th>Description</th><th>State</th></tr></thead>
          <tbody>{(assess.data || []).map((a) => (<tr key={a.name}><td>{a.name}</td><td>{a.properties?.description}</td><td>{a.properties?.state}</td></tr>))}</tbody></table></>)}
      <InfoBar>Standards come from the Policy initiatives assigned in this subscription (Vyomi subsets); assign more under Policy. States are computed from live policy compliance.</InfoBar>
    </CapabilityContainer>
  );
}

export function Jit() {
  const notify = useNotify();
  const d = useAsync(async () => (await restJson("GET", `${SEC()}/jitNetworkAccessPolicies`, { query: { "api-version": "2020-01-01" } })).value || [], []);
  const vms = useAsync(async () => (await restJson("GET", `/subscriptions/${getSubscription()}/providers/Microsoft.Compute/virtualMachines`, { query: { "api-version": "2023-09-01" } })).value || [], []);
  const [vm, setVm] = useState("");
  const [port, setPort] = useState("22");
  const [src, setSrc] = useState("*");
  const v = vm || vms.data?.[0]?.id || "";
  const rgOf = (id) => String(id).split("/")[4];
  const locOf = (id) => (vms.data || []).find((x) => x.id === id)?.location || "eastus";
  const enable = async () => {
    try {
      if (!v) throw new Error("Create a virtual machine first (just-in-time access protects a VM's management ports).");
      await restJson("PUT", `/subscriptions/${getSubscription()}/resourceGroups/${rgOf(v)}/providers/Microsoft.Security/locations/${locOf(v)}/jitNetworkAccessPolicies/default`, { query: { "api-version": "2020-01-01" },
        body: { kind: "Basic", properties: { virtualMachines: [{ id: v, ports: [{ number: Number(port), protocol: "*", allowedSourceAddressPrefix: src, maxRequestAccessDuration: "PT3H" }] }] } } });
      notify.success("JIT policy saved.", "Enable JIT"); d.reload();
    } catch (e) { notify.error(e, "Failed to enable JIT"); }
  };
  const request = async (p) => {
    try {
      const vmr = p.properties.virtualMachines[0];
      await restJson("POST", `${p.id}/initiate`, { query: { "api-version": "2020-01-01" }, body: { virtualMachines: [{ id: vmr.id, ports: [{ number: vmr.ports[0].number, duration: "PT1H", allowedSourceAddressPrefix: vmr.ports[0].allowedSourceAddressPrefix === "*" ? "0.0.0.0/0" : vmr.ports[0].allowedSourceAddressPrefix }] }] } });
      notify.success("Access requested for 1 hour.", "Request access"); d.reload();
    } catch (e) { notify.error(e, "Request failed"); }
  };
  return (
    <DefenderShell active="jit">
      <div className="vy-panel-title">{LABEL.jit}</div>
      <CapabilityContainer id="azure.defender.jit" title="Just-in-time VM access">
        <ErrorBar error={d.error} />
        <div style={{ display: "flex", gap: 8, alignItems: "flex-end", flexWrap: "wrap", margin: "8px 0" }}>
          <Field label="Virtual machine"><Select value={v} onChange={(_, x) => setVm(x.value)} aria-label="JIT virtual machine">{(vms.data || []).map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</Select></Field>
          <Field label="Port"><Input value={port} onChange={(_, x) => setPort(x.value)} aria-label="JIT port" /></Field>
          <Field label="Allowed source"><Input value={src} onChange={(_, x) => setSrc(x.value)} aria-label="JIT allowed source" /></Field>
          <Button appearance="primary" onClick={enable}>Enable JIT</Button>
        </div>
        {d.loading && !d.data ? <Loading /> : (
          <table className="vy-grid" data-testid="jit-policies"><thead><tr><th>Policy</th><th>VM</th><th>Ports</th><th>Requests</th><th /></tr></thead>
            <tbody>{(d.data || []).length ? d.data.map((p) => (<tr key={p.id}><td>{p.name}</td><td>{String(p.properties?.virtualMachines?.[0]?.id || "").split("/").pop()}</td>
              <td>{(p.properties?.virtualMachines?.[0]?.ports || []).map((x) => x.number).join(", ")}</td><td>{(p.properties?.requests || []).length}</td>
              <td><Button size="small" onClick={() => request(p)}>Request access</Button>{" "}<Button size="small" onClick={async () => { await restJson("DELETE", p.id, { query: { "api-version": "2020-01-01" } }); d.reload(); }}>Delete</Button></td></tr>))
              : <tr><td colSpan={5} className="vy-muted">No JIT policies. Needs the Defender for Servers plan.</td></tr>}</tbody></table>)}
        <InfoBar>Vyomi: JIT edits the VM's network security group (Deny rule, plus a time-boxed Allow rule per request); expiry is applied the next time Defender is queried. Adaptive network hardening is a stub.</InfoBar>
      </CapabilityContainer>
    </DefenderShell>
  );
}

export function SecuritySettings() {
  const notify = useNotify();
  const ap = useAsync(async () => await restJson("GET", `${SEC()}/autoProvisioningSettings/default`, { query: { "api-version": "2017-08-01-preview" } }), []);
  const ct = useAsync(async () => (await restJson("GET", `${SEC()}/securityContacts`, { query: { "api-version": "2020-01-01-preview" } })).value || [], []);
  const [email, setEmail] = useState("");
  const [sev, setSev] = useState("High");
  const setAp = async (autoProvision) => { try { await restJson("PUT", `${SEC()}/autoProvisioningSettings/default`, { query: { "api-version": "2017-08-01-preview" }, body: { properties: { autoProvision } } }); ap.reload(); } catch (e) { notify.error(e, "Failed"); } };
  const save = async () => {
    try {
      if (!email.trim()) throw new Error("Enter at least one email address.");
      await restJson("PUT", `${SEC()}/securityContacts/default`, { query: { "api-version": "2020-01-01-preview" }, body: { properties: { emails: email, alertNotifications: { state: "On", minimalSeverity: sev }, notificationsByRole: { state: "On", roles: ["Owner"] } } } });
      notify.success("Security contact saved.", "Security contacts"); ct.reload();
    } catch (e) { notify.error(e, "Failed to save contact"); }
  };
  const on = ap.data?.properties?.autoProvision === "On";
  return (
    <DefenderShell active="securitysettings">
      <div className="vy-panel-title">{LABEL.securitysettings}</div>
      <CapabilityContainer id="azure.defender.jit" title="Auto-provisioning and email notifications">
        <ErrorBar error={ap.error || ct.error} />
        <p style={{ fontSize: 13 }}>Auto-provisioning of the monitoring agent: <b data-testid="autoprov-state">{ap.data?.properties?.autoProvision || "..."}</b>{" "}
          <Button size="small" onClick={() => setAp(on ? "Off" : "On")}>{on ? "Turn off" : "Turn on"}</Button></p>
        <div style={{ display: "flex", gap: 8, alignItems: "flex-end", flexWrap: "wrap", margin: "8px 0" }}>
          <Field label="Email addresses (semicolon separated)"><Input value={email} onChange={(_, x) => setEmail(x.value)} aria-label="Security contact emails" /></Field>
          <Field label="Minimal severity"><Select value={sev} onChange={(_, x) => setSev(x.value)} aria-label="Minimal severity"><option>High</option><option>Medium</option><option>Low</option></Select></Field>
          <Button appearance="primary" onClick={save}>Save contact</Button>
        </div>
        <table className="vy-grid"><thead><tr><th>Contact</th><th>Emails</th><th>Alert notifications</th></tr></thead>
          <tbody>{(ct.data || []).length ? ct.data.map((c) => (<tr key={c.name}><td>{c.name}</td><td>{c.properties?.emails}</td><td>{c.properties?.alertNotifications?.state} {c.properties?.alertNotifications?.minimalSeverity}</td></tr>)) : <tr><td colSpan={3} className="vy-muted">No security contacts.</td></tr>}</tbody></table>
        <InfoBar>Vyomi: auto-provisioning installs no agent (it satisfies the monitoring-agent recommendation); no email is ever sent.</InfoBar>
      </CapabilityContainer>
    </DefenderShell>
  );
}
