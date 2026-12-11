/* Amazon Verified Permissions: policy stores, policies (static and template-linked), templates, schema, identity sources and a
 * test bench that calls IsAuthorized. Native JSON 1.0 wire (core/verifiedpermissions_core.py); decisions come from the real Cedar engine. */
import { useState } from "react";
import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import ContentLayout from "@cloudscape-design/components/content-layout";
import FormField from "@cloudscape-design/components/form-field";
import Header from "@cloudscape-design/components/header";
import Input from "@cloudscape-design/components/input";
import Modal from "@cloudscape-design/components/modal";
import Select from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import Textarea from "@cloudscape-design/components/textarea";
import ResourceTable from "../../kit/ResourceTable.jsx";
import { ErrorAlert } from "../../kit/common.jsx";
import { useAsync } from "../../../common/useAsync.js";
import { useNotify } from "../../../common/notify.jsx";
import { awsJson } from "../../../common/wire.js";

const V = (op, p) => awsJson("verifiedpermissions", `VerifiedPermissions.${op}`, p || {}, { version: "1.0" });
const storeHref = (id, tab) => `#/verifiedpermissions/stores/${id}${tab ? "/" + tab : ""}`;
const root = { text: "Amazon Verified Permissions", href: "#/verifiedpermissions" };
const uidText = (u) => (u ? `${u.entityType}::"${u.entityId}"` : "Any");

function CreateStore({ visible, onDismiss, onDone }) {
  const notify = useNotify();
  const [desc, setDesc] = useState("");
  const [mode, setMode] = useState({ label: "Off", value: "OFF" });
  return (
    <Modal visible={visible} onDismiss={onDismiss} header="Create policy store"
      footer={<Box float="right"><SpaceBetween direction="horizontal" size="xs"><Button onClick={onDismiss}>Cancel</Button>
        <Button variant="primary" onClick={async () => { try { await V("CreatePolicyStore", { validationSettings: { mode: mode.value }, description: desc || undefined }); notify.success("Policy store created."); onDone(); } catch (e) { notify.error(e); } }}>Create policy store</Button></SpaceBetween></Box>}>
      <SpaceBetween size="m">
        <FormField label="Description - optional"><Input value={desc} onChange={({ detail }) => setDesc(detail.value)} /></FormField>
        <FormField label="Validation mode" description="Strict validates every policy against the schema; the store needs a schema first.">
          <Select selectedOption={mode} onChange={({ detail }) => setMode(detail.selectedOption)} options={[{ label: "Off", value: "OFF" }, { label: "Strict", value: "STRICT" }]} /></FormField>
      </SpaceBetween>
    </Modal>);
}

function Stores() {
  const notify = useNotify();
  const t = useAsync(() => V("ListPolicyStores").then((r) => r.policyStores || []), []);
  const [sel, setSel] = useState([]);
  const [add, setAdd] = useState(false);
  return (
    <SpaceBetween size="l">
      <ResourceTable resourceName="Policy stores" items={t.data || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="policyStoreId" selectionType="single" selectedItems={sel} onSelectionChange={setSel}
        filterPlaceholder="Filter policy stores" empty={{ title: "No policy stores", subtitle: "Create a policy store to hold your Cedar policies." }}
        columns={[{ id: "id", header: "Policy store ID", isRowHeader: true, sortingField: "policyStoreId", cell: (s) => <a href={storeHref(s.policyStoreId)}>{s.policyStoreId}</a> },
          { id: "d", header: "Description", cell: (s) => s.description || "-" }, { id: "c", header: "Created", cell: (s) => s.createdDate }]}
        actions={<SpaceBetween direction="horizontal" size="xs">
          <Button disabled={!sel.length} onClick={async () => { try { await V("DeletePolicyStore", { policyStoreId: sel[0].policyStoreId }); setSel([]); notify.success("Policy store deleted."); t.reload(); } catch (e) { notify.error(e); } }}>Delete</Button>
          <Button variant="primary" onClick={() => setAdd(true)}>Create policy store</Button></SpaceBetween>} />
      <CreateStore visible={add} onDismiss={() => setAdd(false)} onDone={() => { setAdd(false); t.reload(); }} />
    </SpaceBetween>);
}

const useStoreId = (p) => p?.params?.id || p?.id || decodeURIComponent((window.location.hash.match(/stores\/([^/?]+)/) || [])[1] || "");

function Overview(props) {
  const id = useStoreId(props);
  const s = useAsync(async () => {
    const [st, pol, tpl, src] = await Promise.all([V("GetPolicyStore", { policyStoreId: id }), V("ListPolicies", { policyStoreId: id }), V("ListPolicyTemplates", { policyStoreId: id }), V("ListIdentitySources", { policyStoreId: id })]);
    return { st, pol: pol.policies, tpl: tpl.policyTemplates, src: src.identitySources };
  }, [id]);
  const d = s.data;
  return (
    <ContentLayout header={<Header variant="h1" description={d?.st.arn}>{id}</Header>}>
      <SpaceBetween size="l"><ErrorAlert error={s.error} />
        <Container header={<Header variant="h2">Details</Header>}>
          <SpaceBetween size="xs">
            <div><Box variant="awsui-key-label">Validation mode</Box>{d?.st.validationSettings.mode}</div>
            <div><Box variant="awsui-key-label">Policies</Box>{d ? d.pol.length : "-"} &middot; templates {d ? d.tpl.length : "-"} &middot; identity sources {d ? d.src.length : "-"}</div>
            <div><Box variant="awsui-key-label">Deletion protection</Box>{d?.st.deletionProtection?.mode || d?.st.deletionProtection}</div>
          </SpaceBetween>
          <Box margin={{ top: "s" }}><SpaceBetween direction="horizontal" size="s"><a href={storeHref(id, "policies")}>Policies</a><a href={storeHref(id, "templates")}>Templates</a><a href={storeHref(id, "schema")}>Schema</a><a href={storeHref(id, "sources")}>Identity sources</a><a href={storeHref(id, "test")}>Test bench</a></SpaceBetween></Box>
        </Container>
      </SpaceBetween>
    </ContentLayout>);
}

const SAMPLE = 'permit(\n  principal == User::"alice",\n  action == Action::"view",\n  resource\n);';

function Policies(props) {
  const id = useStoreId(props);
  const notify = useNotify();
  const t = useAsync(() => V("ListPolicies", { policyStoreId: id }).then((r) => r.policies || []), [id]);
  const [sel, setSel] = useState([]);
  const [open, setOpen] = useState(false);
  const [stmt, setStmt] = useState(SAMPLE);
  const [desc, setDesc] = useState("");
  const [view, setView] = useState(null);
  return (
    <SpaceBetween size="l">
      <ResourceTable resourceName="Policies" items={t.data || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="policyId" selectionType="single" selectedItems={sel} onSelectionChange={setSel}
        filterPlaceholder="Filter policies" empty={{ title: "No policies", subtitle: "Create a static policy or link a template." }}
        columns={[{ id: "i", header: "Policy ID", isRowHeader: true, cell: (p) => <Button variant="link" onClick={async () => setView(await V("GetPolicy", { policyStoreId: id, policyId: p.policyId }))}>{p.policyId}</Button> },
          { id: "t", header: "Type", cell: (p) => p.policyType === "STATIC" ? "Static" : "Template-linked" }, { id: "e", header: "Effect", cell: (p) => p.effect },
          { id: "pr", header: "Principal", cell: (p) => uidText(p.principal) }, { id: "a", header: "Actions", cell: (p) => (p.actions || []).map((a) => a.actionId).join(", ") || "Any" },
          { id: "r", header: "Resource", cell: (p) => uidText(p.resource) }]}
        actions={<SpaceBetween direction="horizontal" size="xs">
          <Button disabled={!sel.length} onClick={async () => { try { await V("DeletePolicy", { policyStoreId: id, policyId: sel[0].policyId }); setSel([]); notify.success("Policy deleted."); t.reload(); } catch (e) { notify.error(e); } }}>Delete</Button>
          <Button variant="primary" onClick={() => setOpen(true)}>Create static policy</Button></SpaceBetween>} />
      <Modal visible={open} size="large" onDismiss={() => setOpen(false)} header="Create static policy"
        footer={<Box float="right"><SpaceBetween direction="horizontal" size="xs"><Button onClick={() => setOpen(false)}>Cancel</Button>
          <Button variant="primary" onClick={async () => { try { await V("CreatePolicy", { policyStoreId: id, definition: { static: { statement: stmt, description: desc || undefined } } }); setOpen(false); notify.success("Policy created."); t.reload(); } catch (e) { notify.error(e); } }}>Create policy</Button></SpaceBetween></Box>}>
        <SpaceBetween size="m">
          <FormField label="Policy (Cedar)" description="Exactly one permit or forbid policy."><Textarea rows={9} value={stmt} onChange={({ detail }) => setStmt(detail.value)} /></FormField>
          <FormField label="Description - optional"><Input value={desc} onChange={({ detail }) => setDesc(detail.value)} /></FormField>
        </SpaceBetween>
      </Modal>
      <Modal visible={!!view} size="large" onDismiss={() => setView(null)} header={view?.policyId || ""} footer={<Box float="right"><Button onClick={() => setView(null)}>Close</Button></Box>}>
        <pre style={{ whiteSpace: "pre-wrap" }}>{view?.definition?.static?.statement || JSON.stringify(view?.definition?.templateLinked, null, 2)}</pre>
      </Modal>
    </SpaceBetween>);
}

function Templates(props) {
  const id = useStoreId(props);
  const notify = useNotify();
  const t = useAsync(() => V("ListPolicyTemplates", { policyStoreId: id }).then((r) => r.policyTemplates || []), [id]);
  const [open, setOpen] = useState(false);
  const [stmt, setStmt] = useState('permit(\n  principal == ?principal,\n  action == Action::"view",\n  resource == ?resource\n);');
  return (
    <SpaceBetween size="l">
      <ResourceTable resourceName="Policy templates" items={t.data || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="policyTemplateId" empty={{ title: "No policy templates" }}
        columns={[{ id: "i", header: "Template ID", isRowHeader: true, cell: (p) => p.policyTemplateId }, { id: "d", header: "Description", cell: (p) => p.description || "-" }, { id: "c", header: "Created", cell: (p) => p.createdDate }]}
        actions={<Button variant="primary" onClick={() => setOpen(true)}>Create policy template</Button>} />
      <Modal visible={open} size="large" onDismiss={() => setOpen(false)} header="Create policy template"
        footer={<Box float="right"><SpaceBetween direction="horizontal" size="xs"><Button onClick={() => setOpen(false)}>Cancel</Button>
          <Button variant="primary" onClick={async () => { try { await V("CreatePolicyTemplate", { policyStoreId: id, statement: stmt }); setOpen(false); notify.success("Template created."); t.reload(); } catch (e) { notify.error(e); } }}>Create template</Button></SpaceBetween></Box>}>
        <FormField label="Template (Cedar)" description="Use ?principal and/or ?resource placeholders."><Textarea rows={9} value={stmt} onChange={({ detail }) => setStmt(detail.value)} /></FormField>
      </Modal>
    </SpaceBetween>);
}

function Schema(props) {
  const id = useStoreId(props);
  const notify = useNotify();
  const s = useAsync(() => V("GetSchema", { policyStoreId: id }).then((r) => r.schema).catch((e) => { if (e.code === "ResourceNotFoundException") return ""; throw e; }), [id]);
  const [text, setText] = useState(null);
  const cur = text ?? (s.data ? JSON.stringify(JSON.parse(s.data), null, 2) : '{\n  "MyApp": {\n    "entityTypes": { "User": {} },\n    "actions": { "view": { "appliesTo": { "principalTypes": ["User"], "resourceTypes": ["User"] } } }\n  }\n}');
  return (
    <Container header={<Header variant="h2" actions={<Button variant="primary" onClick={async () => { try { await V("PutSchema", { policyStoreId: id, definition: { cedarJson: cur } }); notify.success("Schema saved."); s.reload(); } catch (e) { notify.error(e); } }}>Save schema</Button>}>Schema (Cedar JSON)</Header>}>
      <SpaceBetween size="s"><ErrorAlert error={s.error} /><Textarea rows={16} value={cur} onChange={({ detail }) => setText(detail.value)} /></SpaceBetween>
    </Container>);
}

function Sources(props) {
  const id = useStoreId(props);
  const notify = useNotify();
  const t = useAsync(() => V("ListIdentitySources", { policyStoreId: id }).then((r) => r.identitySources || []), [id]);
  const [open, setOpen] = useState(false);
  const [arn, setArn] = useState("");
  const [cid, setCid] = useState("");
  return (
    <SpaceBetween size="l">
      <ResourceTable resourceName="Identity sources" items={t.data || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="identitySourceId" empty={{ title: "No identity sources", subtitle: "Connect a Cognito user pool." }}
        columns={[{ id: "i", header: "Identity source ID", isRowHeader: true, cell: (s) => s.identitySourceId }, { id: "t", header: "Provider", cell: (s) => s.details?.openIdIssuer }, { id: "p", header: "User pool", cell: (s) => s.details?.userPoolArn || s.details?.discoveryUrl },
          { id: "e", header: "Principal entity type", cell: (s) => s.principalEntityType }]}
        actions={<Button variant="primary" onClick={() => setOpen(true)}>Create identity source</Button>} />
      <Modal visible={open} onDismiss={() => setOpen(false)} header="Create identity source"
        footer={<Box float="right"><SpaceBetween direction="horizontal" size="xs"><Button onClick={() => setOpen(false)}>Cancel</Button>
          <Button variant="primary" disabled={!arn} onClick={async () => { try { await V("CreateIdentitySource", { policyStoreId: id, configuration: { cognitoUserPoolConfiguration: { userPoolArn: arn, clientIds: cid ? cid.split(",").map((x) => x.trim()) : [] } } }); setOpen(false); notify.success("Identity source created."); t.reload(); } catch (e) { notify.error(e); } }}>Create</Button></SpaceBetween></Box>}>
        <SpaceBetween size="m">
          <Alert>Token signatures are not verified in the simulator; issuer, client and expiry are.</Alert>
          <FormField label="Cognito user pool ARN"><Input value={arn} onChange={({ detail }) => setArn(detail.value)} placeholder="arn:aws:cognito-idp:us-east-1:123456789012:userpool/us-east-1_abc" /></FormField>
          <FormField label="Client IDs - comma separated"><Input value={cid} onChange={({ detail }) => setCid(detail.value)} /></FormField>
        </SpaceBetween>
      </Modal>
    </SpaceBetween>);
}

function TestBench(props) {
  const id = useStoreId(props);
  const [f, setF] = useState({ pt: "User", pi: "alice", at: "Action", ai: "view", rt: "Photo", ri: "p1", ctx: "{}" });
  const [out, setOut] = useState(null);
  const set = (k) => ({ value: f[k], onChange: ({ detail }) => setF({ ...f, [k]: detail.value }) });
  async function run() {
    try {
      const ctx = JSON.parse(f.ctx || "{}");
      const r = await V("IsAuthorized", { policyStoreId: id, principal: { entityType: f.pt, entityId: f.pi }, action: { actionType: f.at, actionId: f.ai }, resource: { entityType: f.rt, entityId: f.ri }, context: { cedarJson: JSON.stringify(ctx) } });
      setOut(r);
    } catch (e) { setOut({ error: e.message }); }
  }
  return (
    <Container header={<Header variant="h2" actions={<Button variant="primary" onClick={run}>Run authorization request</Button>}>Test bench (IsAuthorized)</Header>}>
      <SpaceBetween size="m">
        <SpaceBetween direction="horizontal" size="s"><FormField label="Principal type"><Input {...set("pt")} /></FormField><FormField label="Principal ID"><Input {...set("pi")} /></FormField></SpaceBetween>
        <SpaceBetween direction="horizontal" size="s"><FormField label="Action type"><Input {...set("at")} /></FormField><FormField label="Action ID"><Input {...set("ai")} /></FormField></SpaceBetween>
        <SpaceBetween direction="horizontal" size="s"><FormField label="Resource type"><Input {...set("rt")} /></FormField><FormField label="Resource ID"><Input {...set("ri")} /></FormField></SpaceBetween>
        <FormField label="Context (JSON, Cedar format)"><Textarea rows={3} {...set("ctx")} /></FormField>
        {out && (out.error ? <Alert type="error">{out.error}</Alert> :
          <Box><StatusIndicator type={out.decision === "ALLOW" ? "success" : "error"}>{out.decision}</StatusIndicator>
            <div>Determining policies: {out.determiningPolicies.map((p) => p.policyId).join(", ") || "none (default deny)"}</div>
            {out.errors.map((e, i) => <div key={i}>{e.errorDescription}</div>)}</Box>)}
      </SpaceBetween>
    </Container>);
}

export default {
  nav: [{ type: "link", text: "Policy stores", href: "#/verifiedpermissions" }],
  routes: [
    { pattern: "/verifiedpermissions", component: Stores, crumbs: () => [root] },
    { pattern: "/verifiedpermissions/stores/:id", component: Overview, crumbs: () => [root, { text: "Policy store", href: "#" }] },
    { pattern: "/verifiedpermissions/stores/:id/policies", component: Policies, crumbs: () => [root, { text: "Policies", href: "#" }] },
    { pattern: "/verifiedpermissions/stores/:id/templates", component: Templates, crumbs: () => [root, { text: "Policy templates", href: "#" }] },
    { pattern: "/verifiedpermissions/stores/:id/schema", component: Schema, crumbs: () => [root, { text: "Schema", href: "#" }] },
    { pattern: "/verifiedpermissions/stores/:id/sources", component: Sources, crumbs: () => [root, { text: "Identity sources", href: "#" }] },
    { pattern: "/verifiedpermissions/stores/:id/test", component: TestBench, crumbs: () => [root, { text: "Test bench", href: "#" }] },
  ],
};
