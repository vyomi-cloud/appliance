/* Security controls: Cloud Armor policies + a sample-request evaluator, VPC Service Controls perimeters + a call evaluator, and an
 * Identity-Aware Proxy request evaluator. The evaluators are Vyomi extensions (not Google APIs) that let a team validate a policy. */
import { useState } from "react";
import { Alert, Button, Chip, Stack, Tab, Tabs, TextField, Typography } from "@mui/material";
import { useAsync } from "../../../../common/useAsync.js";
import ResourceTable from "../../../kit/ResourceTable.jsx";
import { PageHeader } from "../../../kit/common.jsx";
import { CapabilityContainer } from "../../../kit/Capability.jsx";
import { useProject } from "../../../project.js";
import * as api from "./api.js";

const TABS = ["armor", "vpcsc", "iap"];

function Result({ data, error }) {
  if (error) return <Alert severity="error" sx={{ mx: 2.5, mt: 1.5 }}>{error}</Alert>;
  if (!data) return null;
  const ok = data.allowed ?? data.decision === "ALLOW";
  return (
    <Stack spacing={1} sx={{ px: 2.5, py: 1.5 }} data-testid="evaluate-result">
      <Chip color={ok ? "success" : "error"} label={data.decision || (ok ? "ALLOW" : "DENY")} sx={{ alignSelf: "flex-start" }} />
      <Typography component="pre" variant="caption" sx={{ m: 0, whiteSpace: "pre-wrap" }}>{JSON.stringify(data, null, 2)}</Typography>
    </Stack>
  );
}

function useEvaluate(fn) {
  const [state, setState] = useState({});
  const run = async () => { try { setState({ data: await fn() }); } catch (e) { setState({ error: e.message || String(e) }); } };
  return [state, run];
}

function Armor() {
  const project = useProject();
  const pol = useAsync(api.listPolicies, [project]);
  const [name, setName] = useState("");
  const [req, setReq] = useState('{"ip": "203.0.113.9", "method": "GET", "path": "/", "query": "", "headers": {"user-agent": "curl/8"}}');
  const [res, run] = useEvaluate(() => api.evaluateArmor(name, JSON.parse(req)));
  return (
    <CapabilityContainer id="gcp.security-controls.cloud-armor" title="Cloud Armor security policies">
      <ResourceTable resourceName="security policies" items={pol.data || []} loading={pol.loading} error={pol.error} onRetry={pol.reload} rowKey={(x) => x.name}
        columns={[
          { id: "n", header: "Policy", cell: (x) => <Button size="small" onClick={() => setName(x.name)}>{x.name}</Button> },
          { id: "t", header: "Type", cell: (x) => x.type },
          { id: "r", header: "Rules", cell: (x) => (x.rules || []).length },
          { id: "p", header: "Preview rules", cell: (x) => (x.rules || []).filter((r) => r.preview).length },
        ]} empty={<Typography variant="body2" color="text.secondary">No security policies. Create one with gcloud compute security-policies create.</Typography>} />
      <Stack spacing={1.5} sx={{ px: 2.5, py: 2 }}>
        <TextField size="small" label="Policy" value={name} onChange={(e) => setName(e.target.value)} />
        <TextField size="small" multiline minRows={3} label="Sample request (JSON)" value={req} onChange={(e) => setReq(e.target.value)} />
        <Button variant="contained" disabled={!name} onClick={run} sx={{ alignSelf: "flex-start" }}>Evaluate request</Button>
      </Stack>
      <Result {...res} />
    </CapabilityContainer>
  );
}

function VpcSc() {
  const project = useProject();
  const pols = useAsync(api.listAccessPolicies, [project]);
  const [policy, setPolicy] = useState("");
  const per = useAsync(() => (policy ? api.listPerimeters(policy) : Promise.resolve([])), [project, policy]);
  const [call, setCall] = useState('{"identity": "user:alice@example.com", "ip": "203.0.113.5", "service": "storage.googleapis.com", "method": "google.storage.objects.get", "targetProject": "projects/111111111111"}');
  const [res, run] = useEvaluate(() => api.evaluateAccess(policy, JSON.parse(call)));
  return (
    <CapabilityContainer id="gcp.security-controls.vpc-service-controls" title="VPC Service Controls">
      <ResourceTable resourceName="access policies" items={pols.data || []} loading={pols.loading} error={pols.error} onRetry={pols.reload} rowKey={(x) => x.name}
        columns={[
          { id: "n", header: "Access policy", cell: (x) => <Button size="small" onClick={() => setPolicy(x.name)}>{x.title} ({x.name})</Button> },
          { id: "p", header: "Parent", cell: (x) => x.parent },
        ]} empty={<Typography variant="body2" color="text.secondary">No access policies.</Typography>} />
      {policy && (
        <ResourceTable resourceName="service perimeters" items={per.data || []} loading={per.loading} rowKey={(x) => x.name}
          columns={[
            { id: "n", header: "Perimeter", cell: (x) => x.name.split("/").pop() },
            { id: "t", header: "Type", cell: (x) => (x.perimeterType || "").replace("PERIMETER_TYPE_", "") },
            { id: "m", header: "Mode", cell: (x) => (x.useExplicitDryRunSpec ? "Dry run" : "Enforced") },
            { id: "s", header: "Restricted services", cell: (x) => ((x.status || x.spec || {}).restrictedServices || []).join(", ") },
          ]} empty={<Typography variant="body2" color="text.secondary">No perimeters.</Typography>} />
      )}
      <Stack spacing={1.5} sx={{ px: 2.5, py: 2 }}>
        <TextField size="small" multiline minRows={3} label="Sample call (JSON)" value={call} onChange={(e) => setCall(e.target.value)} />
        <Button variant="contained" disabled={!policy} onClick={run} sx={{ alignSelf: "flex-start" }}>Evaluate call</Button>
      </Stack>
      <Result {...res} />
    </CapabilityContainer>
  );
}

function Iap() {
  const project = useProject();
  const [resource, setResource] = useState(`projects/${project}/iap_web/compute/services/app`);
  const [body, setBody] = useState('{"identity": "user:alice@example.com", "ip": "203.0.113.5"}');
  const [res, run] = useEvaluate(() => api.evaluateIap(resource, JSON.parse(body)));
  return (
    <CapabilityContainer id="gcp.security-controls.iap" title="Identity-Aware Proxy request evaluator">
      <Stack spacing={1.5} sx={{ px: 2.5, py: 2 }}>
        <TextField size="small" label="IAP resource" value={resource} onChange={(e) => setResource(e.target.value)} />
        <TextField size="small" multiline minRows={3} label="Request (JSON)" value={body} onChange={(e) => setBody(e.target.value)} />
        <Button variant="contained" onClick={run} sx={{ alignSelf: "flex-start" }}>Evaluate request</Button>
      </Stack>
      <Result {...res} />
    </CapabilityContainer>
  );
}

export default function Controls({ query }) {
  const tab = TABS.includes(query.tab) ? query.tab : "armor";
  return (
    <>
      <PageHeader title="Security controls" />
      <Tabs value={tab} onChange={(_, t) => { location.hash = "#/security/controls" + (t === "armor" ? "" : `?tab=${t}`); }} sx={{ borderBottom: 1, borderColor: "divider", mb: 2.5 }}>
        <Tab value="armor" label="Cloud Armor" /><Tab value="vpcsc" label="VPC Service Controls" /><Tab value="iap" label="Identity-Aware Proxy" />
      </Tabs>
      {tab === "armor" && <Armor />}
      {tab === "vpcsc" && <VpcSc />}
      {tab === "iap" && <Iap />}
    </>
  );
}
