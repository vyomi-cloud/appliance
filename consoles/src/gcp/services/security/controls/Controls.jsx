/* Security controls (Cloud Armor, VPC-SC, IAP, live enforcement, Private CA): Cloud Armor policies + a sample-request evaluator, VPC Service Controls perimeters + a call evaluator, and an
 * Identity-Aware Proxy request evaluator. The evaluators are Vyomi extensions (not Google APIs) that let a team validate a policy. */
import { useEffect, useState } from "react";
import { Alert, Button, Chip, Stack, Tab, Tabs, TextField, Typography } from "@mui/material";
import { useAsync } from "../../../../common/useAsync.js";
import ResourceTable from "../../../kit/ResourceTable.jsx";
import { PageHeader } from "../../../kit/common.jsx";
import { CapabilityContainer } from "../../../kit/Capability.jsx";
import { useProject } from "../../../project.js";
import * as api from "./api.js";

const TABS = ["armor", "vpcsc", "iap", "enforcement", "privateca", "orgpolicy", "binauthz"];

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

function useEvaluate(fn, need) {
  const [state, setState] = useState({});
  // never a dead button: with nothing chosen the click explains what to choose (`need`), instead of being disabled with no hint
  const run = async () => { try { if (need && !need.value) throw new Error(need.message); setState({ data: await fn() }); } catch (e) { setState({ error: e.message || String(e) }); } };
  return [state, run];
}

/** Preselect the first listed resource so the evaluators work on a first click. */
function useFirst(items, value, set, key = "name") {
  useEffect(() => { if (!value && items && items.length) set(items[0][key]); }, [items, value]);
}

function Armor() {
  const project = useProject();
  const pol = useAsync(api.listPolicies, [project]);
  const [name, setName] = useState("");
  const [req, setReq] = useState('{"ip": "203.0.113.9", "method": "GET", "path": "/", "query": "", "headers": {"user-agent": "curl/8"}}');
  const [res, run] = useEvaluate(() => api.evaluateArmor(name, JSON.parse(req)), { value: name, message: "Choose a Cloud Armor security policy first (click one in the table or type its name)." });
  useFirst(pol.data, name, setName);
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
        <Button variant="contained" onClick={run} sx={{ alignSelf: "flex-start" }}>Evaluate request</Button>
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
  const [res, run] = useEvaluate(() => api.evaluateAccess(policy, JSON.parse(call)), { value: policy, message: "Choose an access policy first (click one in the table)." });
  useFirst(pols.data, policy, setPolicy);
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
        <Button variant="contained" onClick={run} sx={{ alignSelf: "flex-start" }}>Evaluate call</Button>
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

function Enforcement() {
  const project = useProject();
  const bs = useAsync(api.listBackendServices, [project]);
  const viol = useAsync(api.listViolations, [project]);
  const [name, setName] = useState("");
  const [req, setReq] = useState('{"method": "GET", "path": "/", "clientIp": "203.0.113.9", "identity": "alice@example.com", "headers": {"user-agent": "curl/8"}}');
  const [res, run] = useEvaluate(async () => { const r = await api.lbRequest(name, JSON.parse(req)); viol.reload(); return { ...r, decision: r.status >= 400 ? "DENY" : "ALLOW" }; },
    { value: name, message: "Choose a backend service first (click one in the table or type its name)." });
  useFirst(bs.data, name, setName);
  return (
    <CapabilityContainer id="gcp.security-controls.enforcement" title="Live enforcement: VPC-SC, Cloud Armor and IAP">
      <Typography variant="body2" color="text.secondary" sx={{ px: 2.5, pt: 1.5 }}>
        Calls into Cloud Storage, BigQuery, Cloud KMS and Secret Manager are checked against enforced perimeters (403 VPC_SERVICE_CONTROLS); dry-run perimeters only log.
        Backend services run Cloud Armor, then IAP, on a request sent through the tester below.
      </Typography>
      <ResourceTable resourceName="backend services" items={bs.data || []} loading={bs.loading} error={bs.error} onRetry={bs.reload} rowKey={(x) => x.name}
        columns={[
          { id: "n", header: "Backend service", cell: (x) => <Button size="small" onClick={() => setName(x.name)}>{x.name}</Button> },
          { id: "a", header: "Cloud Armor policy", cell: (x) => (x.securityPolicy || "").split("/").pop() || "none" },
          { id: "i", header: "IAP", cell: (x) => (x.iap && x.iap.enabled ? "enabled" : "off") },
        ]} empty={<Typography variant="body2" color="text.secondary">No backend services. Create one with gcloud compute backend-services create, then attach a policy with --security-policy.</Typography>} />
      <Stack spacing={1.5} sx={{ px: 2.5, py: 2 }}>
        <TextField size="small" label="Backend service" value={name} onChange={(e) => setName(e.target.value)} />
        <TextField size="small" multiline minRows={3} label="Request through the load balancer (JSON)" value={req} onChange={(e) => setReq(e.target.value)} />
        <Button variant="contained" onClick={run} sx={{ alignSelf: "flex-start" }}>Send request</Button>
      </Stack>
      <Result {...res} />
      <ResourceTable resourceName="VPC Service Controls violations" items={viol.data || []} loading={viol.loading} error={viol.error} onRetry={viol.reload} rowKey={(x) => x.insertId}
        columns={[
          { id: "t", header: "Time", cell: (x) => x.timestamp },
          { id: "s", header: "Service", cell: (x) => x.protoPayload.serviceName },
          { id: "m", header: "Method", cell: (x) => x.protoPayload.methodName },
          { id: "w", header: "Principal", cell: (x) => x.protoPayload.authenticationInfo.principalEmail },
          { id: "r", header: "Reason", cell: (x) => x.protoPayload.metadata.violationReason },
          { id: "p", header: "Perimeter", cell: (x) => x.protoPayload.metadata.securityPolicyInfo.servicePerimeterName.split("/").pop() },
          { id: "d", header: "Mode", cell: (x) => (x.protoPayload.metadata.dryRun ? "Dry run" : "Enforced") },
        ]} empty={<Typography variant="body2" color="text.secondary">No violations logged.</Typography>} />
    </CapabilityContainer>
  );
}

function PrivateCa() {
  const project = useProject();
  const [loc, setLoc] = useState("us-central1");
  const pools = useAsync(() => api.listCaPools(loc), [project, loc]);
  const [pool, setPool] = useState("");
  const cas = useAsync(() => (pool ? api.listAuthorities(pool) : Promise.resolve([])), [project, pool]);
  const certs = useAsync(() => (pool ? api.listCertificates(pool).catch(() => []) : Promise.resolve([])), [project, pool]);
  const act = async (name, verb) => { await api.caAction(name, verb); cas.reload(); };
  return (
    <CapabilityContainer id="gcp.security-controls.private-ca" title="Certificate Authority Service">
      <Stack direction="row" spacing={1.5} sx={{ px: 2.5, pt: 1.5 }}><TextField size="small" label="Location" value={loc} onChange={(e) => setLoc(e.target.value)} /></Stack>
      <ResourceTable resourceName="CA pools" items={pools.data || []} loading={pools.loading} error={pools.error} onRetry={pools.reload} rowKey={(x) => x.name}
        columns={[
          { id: "n", header: "CA pool", cell: (x) => <Button size="small" onClick={() => setPool(x.name)}>{x.name.split("/").pop()}</Button> },
          { id: "t", header: "Tier", cell: (x) => x.tier },
          { id: "c", header: "Publish CRL", cell: (x) => String((x.publishingOptions || {}).publishCrl) },
        ]} empty={<Typography variant="body2" color="text.secondary">No CA pools. Create one with gcloud privateca pools create.</Typography>} />
      {pool && (
        <ResourceTable resourceName="certificate authorities" items={cas.data || []} loading={cas.loading} rowKey={(x) => x.name}
          columns={[
            { id: "n", header: "CA", cell: (x) => x.name.split("/").pop() },
            { id: "y", header: "Type", cell: (x) => x.type },
            { id: "s", header: "State", cell: (x) => x.state },
            { id: "a", header: "Key", cell: (x) => (x.keySpec || {}).algorithm },
            { id: "x", header: "", cell: (x) => (x.state === "STAGED" || x.state === "DISABLED" ? <Button size="small" onClick={() => act(x.name, "enable")}>Enable</Button>
              : x.state === "ENABLED" ? <Button size="small" onClick={() => act(x.name, "disable")}>Disable</Button> : null) },
          ]} empty={<Typography variant="body2" color="text.secondary">No certificate authorities in this pool.</Typography>} />
      )}
      {pool && (
        <ResourceTable resourceName="certificates" items={certs.data || []} loading={certs.loading} rowKey={(x) => x.name}
          columns={[
            { id: "n", header: "Certificate", cell: (x) => x.name.split("/").pop() },
            { id: "s", header: "Subject", cell: (x) => ((x.certificateDescription || {}).subjectDescription || {}).subject?.commonName },
            { id: "e", header: "Expires", cell: (x) => ((x.certificateDescription || {}).subjectDescription || {}).notAfterTime },
            { id: "r", header: "Status", cell: (x) => (x.revocationDetails ? `Revoked (${x.revocationDetails.revocationState})` : "Active") },
            { id: "x", header: "", cell: (x) => (x.revocationDetails ? null : <Button size="small" onClick={async () => { await api.revokeCertificate(x.name, "KEY_COMPROMISE"); certs.reload(); }}>Revoke</Button>) },
          ]} empty={<Typography variant="body2" color="text.secondary">No certificates issued (DEVOPS tier pools do not list certificates).</Typography>} />
      )}
    </CapabilityContainer>
  );
}

function OrgPolicy() {
  const project = useProject();
  const cons = useAsync(api.listConstraints, [project]);
  const custom = useAsync(api.listCustomConstraints, [project]);
  const viol = useAsync(api.listOrgPolicyViolations, [project]);
  const [req, setReq] = useState('{"method": "POST", "path": "/storage/v1/b", "body": {"name": "my-bucket", "location": "EU"}, "headers": {}}');
  const [res, run] = useEvaluate(() => api.evaluateOrgPolicy(JSON.parse(req)));
  return (
    <CapabilityContainer id="gcp.security-controls.org-policy" title="Organization Policy">
      <ResourceTable resourceName="constraints" items={cons.data || []} loading={cons.loading} error={cons.error} onRetry={cons.reload} rowKey={(x) => x.name}
        columns={[
          { id: "n", header: "Constraint", cell: (x) => x.name },
          { id: "k", header: "Type", cell: (x) => (x.booleanConstraint ? "Boolean" : "List") },
          { id: "e", header: "Enforced by Vyomi", cell: (x) => (x.vyomi && x.vyomi.enforcedBy ? <Chip size="small" color="success" label="Yes" /> : <Chip size="small" label="Stored only" />) },
        ]} empty={<Typography variant="body2" color="text.secondary">No constraints.</Typography>} />
      <ResourceTable resourceName="custom constraints" items={custom.data || []} loading={custom.loading} error={custom.error} onRetry={custom.reload} rowKey={(x) => x.name}
        columns={[
          { id: "n", header: "Custom constraint", cell: (x) => x.name.split("/").pop() },
          { id: "r", header: "Resource types", cell: (x) => (x.resourceTypes || []).join(", ") },
          { id: "m", header: "Methods", cell: (x) => (x.methodTypes || []).join(", ") },
          { id: "a", header: "Action", cell: (x) => x.actionType },
          { id: "c", header: "Condition (CEL)", cell: (x) => <code>{x.condition}</code> },
        ]} empty={<Typography variant="body2" color="text.secondary">No custom constraints. Create one with gcloud org-policies set-custom-constraint.</Typography>} />
      <Stack spacing={1.5} sx={{ px: 2.5, py: 2 }}>
        <TextField size="small" multiline minRows={4} label="API request to check against the project's policies (JSON: method, path, body, headers)" value={req} onChange={(e) => setReq(e.target.value)} />
        <Button variant="contained" onClick={run} sx={{ alignSelf: "flex-start" }}>Evaluate</Button>
      </Stack>
      <Result {...res} />
      <ResourceTable resourceName="Org Policy violations" items={viol.data || []} loading={viol.loading} error={viol.error} onRetry={viol.reload} rowKey={(x) => x.insertId}
        columns={[
          { id: "t", header: "Time", cell: (x) => x.timestamp },
          { id: "s", header: "Service", cell: (x) => x.protoPayload.serviceName },
          { id: "m", header: "Method", cell: (x) => x.protoPayload.methodName },
          { id: "c", header: "Constraint", cell: (x) => x.protoPayload.metadata.violationInfo[0].constraint },
          { id: "p", header: "Type", cell: (x) => x.protoPayload.metadata.violationInfo[0].policyType },
          { id: "d", header: "Mode", cell: (x) => (x.protoPayload.metadata.dryRun ? "Dry run" : "Enforced") },
        ]} empty={<Typography variant="body2" color="text.secondary">No Org Policy violations logged.</Typography>} />
    </CapabilityContainer>
  );
}

function BinAuthz() {
  const project = useProject();
  const pol = useAsync(api.getBinauthzPolicy, [project]);
  const dec = useAsync(api.listAdmissionDecisions, [project]);
  const cv = useAsync(api.listCvResults, [project]);
  const [req, setReq] = useState('{"images": ["gcr.io/my-project/app:v1"], "namespace": "default", "serviceAccount": "default", "annotations": {}}');
  const [res, run] = useEvaluate(() => api.admissionEvaluate(JSON.parse(req)));
  const [cvRes, runCv] = useEvaluate(async () => { const r = await api.runContinuousValidation(); cv.reload(); return { allowed: r.violations === 0, decision: r.violations === 0 ? "CONFORMANT" : "VIOLATES_POLICY", ...r }; });
  return (
    <CapabilityContainer id="gcp.security-controls.binary-authorization" title="Binary Authorization">
      <Stack spacing={0.5} sx={{ px: 2.5, py: 1.5 }}>
        <Typography variant="subtitle2">Project policy</Typography>
        {pol.data && <Typography variant="body2">Default rule: {pol.data.defaultAdmissionRule.evaluationMode} ({pol.data.defaultAdmissionRule.enforcementMode}); global policy {pol.data.globalPolicyEvaluationMode}</Typography>}
      </Stack>
      <Stack spacing={1.5} sx={{ px: 2.5, py: 2 }}>
        <TextField size="small" multiline minRows={4} label="GKE pod admission (JSON: images, namespace, serviceAccount, cluster, annotations)" value={req} onChange={(e) => setReq(e.target.value)} />
        <Button variant="contained" onClick={run} sx={{ alignSelf: "flex-start" }}>Evaluate admission</Button>
      </Stack>
      <Result {...res} />
      <ResourceTable resourceName="admission decisions" items={[...(dec.data || [])].reverse()} loading={dec.loading} error={dec.error} onRetry={dec.reload} rowKey={(x) => x.time + x.image}
        columns={[
          { id: "t", header: "Time", cell: (x) => x.time },
          { id: "p", header: "Platform", cell: (x) => x.platform || "cloudRun" },
          { id: "i", header: "Image", cell: (x) => x.image },
          { id: "d", header: "Decision", cell: (x) => x.decision || (x.allowed ? "ALLOW" : "DENY") },
          { id: "r", header: "Reason", cell: (x) => x.reason },
        ]} empty={<Typography variant="body2" color="text.secondary">No decisions yet. Deploy to Cloud Run with a binaryAuthorization field, or to a GKE cluster with Binary Authorization enabled.</Typography>} />
      <Stack direction="row" spacing={1.5} sx={{ px: 2.5, pt: 2 }}><Button variant="outlined" onClick={runCv}>Run continuous validation now</Button></Stack>
      <Result {...cvRes} />
      <ResourceTable resourceName="continuous validation violations" items={[...(cv.data || [])].reverse()} loading={cv.loading} error={cv.error} onRetry={cv.reload} rowKey={(x) => x.time + x.pod}
        columns={[
          { id: "t", header: "Time", cell: (x) => x.time },
          { id: "c", header: "Cluster", cell: (x) => x.cluster },
          { id: "n", header: "Pod", cell: (x) => `${x.namespace}/${x.pod}` },
          { id: "p", header: "Policy", cell: (x) => x.policy.split("/").pop() },
          { id: "v", header: "Verdict", cell: (x) => x.verdict },
        ]} empty={<Typography variant="body2" color="text.secondary">No continuous validation violations.</Typography>} />
    </CapabilityContainer>
  );
}

export default function Controls({ query }) {
  const tab = TABS.includes(query.tab) ? query.tab : "armor";
  return (
    <>
      <PageHeader title="Security controls" />
      <Tabs value={tab} onChange={(_, t) => { location.hash = "#/security/controls" + (t === "armor" ? "" : `?tab=${t}`); }} sx={{ borderBottom: 1, borderColor: "divider", mb: 2.5 }}>
        <Tab value="armor" label="Cloud Armor" /><Tab value="vpcsc" label="VPC Service Controls" /><Tab value="iap" label="Identity-Aware Proxy" /><Tab value="enforcement" label="Enforcement" /><Tab value="privateca" label="Private CA" /><Tab value="orgpolicy" label="Org Policy" /><Tab value="binauthz" label="Binary Authorization" />
      </Tabs>
      {tab === "armor" && <Armor />}
      {tab === "vpcsc" && <VpcSc />}
      {tab === "iap" && <Iap />}
      {tab === "enforcement" && <Enforcement />}
      {tab === "privateca" && <PrivateCa />}
      {tab === "orgpolicy" && <OrgPolicy />}
      {tab === "binauthz" && <BinAuthz />}
    </>
  );
}
