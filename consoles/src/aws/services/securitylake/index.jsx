/* Amazon Security Lake: enable the data lake, AWS and custom log sources with collection status, subscribers, and the OCSF objects
 * written into the lake bucket. Native rest-json wire (core/securitylake_core.py, signing name `securitylake`). Labels follow the
 * console capture console-captures/aws/live/A-securitylake (landing: "Get started", "Enable Security Lake", "Delegate administration"). */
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
import Multiselect from "@cloudscape-design/components/multiselect";
import SpaceBetween from "@cloudscape-design/components/space-between";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import ResourceTable from "../../kit/ResourceTable.jsx";
import { ErrorAlert } from "../../kit/common.jsx";
import { useAsync } from "../../../common/useAsync.js";
import { useNotify } from "../../../common/notify.jsx";
import { awsRest, getRegion } from "../../../common/wire.js";

const S = (m, p, body) => awsRest("securitylake", m, p, { body });
const AWS_SOURCES = ["CLOUD_TRAIL_MGMT", "SH_FINDINGS", "VPC_FLOW", "ROUTE53", "LAMBDA_EXECUTION", "S3_DATA", "EKS_AUDIT", "WAF"];
const META_ROLE = "arn:aws:iam::123456789012:role/AmazonSecurityLakeMetaStoreManager";
const root = { text: "Security Lake", href: "#/securitylake" };
const Status = ({ s }) => <StatusIndicator type={s === "COLLECTING" ? "success" : s === "MISCONFIGURED" ? "error" : "pending"}>{s === "NOT_COLLECTING" ? "Not collecting" : s.charAt(0) + s.slice(1).toLowerCase()}</StatusIndicator>;

function Dashboard() {
  const notify = useNotify();
  const s = useAsync(async () => {
    const [lakes, src] = await Promise.all([S("GET", "/v1/datalakes"), S("POST", "/v1/datalake/sources", {})]);
    return { lakes: lakes.dataLakes || [], src: src.dataLakeSources || [] };
  }, []);
  const d = s.data;
  const region = getRegion() || "us-east-1";
  async function enable() {
    try { await S("POST", "/v1/datalake", { configurations: [{ region }], metaStoreManagerRoleArn: META_ROLE }); notify.success(`Security Lake enabled in ${region}.`); s.reload(); } catch (e) { notify.error(e); }
  }
  if (d && !d.lakes.length) {
    return (
      <ContentLayout header={<Header variant="h1" description="Automatically centralize all your security data with a few clicks">Amazon Security Lake</Header>}>
        <SpaceBetween size="l"><ErrorAlert error={s.error} />
          <Container header={<Header variant="h2">Get started with Amazon Security Lake</Header>}>
            <SpaceBetween size="s"><Box>Creates a data lake bucket in the simulator S3 and lets you normalise CloudTrail and Security Hub data into OCSF.</Box>
              <Button variant="primary" onClick={enable}>Get started</Button></SpaceBetween>
          </Container>
        </SpaceBetween>
      </ContentLayout>);
  }
  return (
    <ContentLayout header={<Header variant="h1" description="OCSF-normalised security data in your own bucket">Amazon Security Lake</Header>}>
      <SpaceBetween size="l"><ErrorAlert error={s.error} />
        <Container header={<Header variant="h2">Data lakes</Header>}>
          {(d?.lakes || []).map((l) => <div key={l.region}><b>{l.region}</b> &middot; <StatusIndicator type="success">{l.createStatus}</StatusIndicator> &middot; {l.s3BucketArn}</div>)}
        </Container>
        <Container header={<Header variant="h2">Sources</Header>}>
          <Box data-testid="sl-sources">{d ? d.src.length : "-"} enabled &middot; <a href="#/securitylake/sources">Manage sources</a> &middot; <a href="#/securitylake/data">Browse lake data</a></Box>
        </Container>
      </SpaceBetween>
    </ContentLayout>);
}

function Sources() {
  const notify = useNotify();
  const t = useAsync(async () => {
    const [src, custom] = await Promise.all([S("POST", "/v1/datalake/sources", {}), S("POST", "/v1/datalake/logsources/list", {})]);
    return src.dataLakeSources || [];
  }, []);
  const [add, setAdd] = useState(false);
  const [pick, setPick] = useState([]);
  const [sel, setSel] = useState([]);
  const region = getRegion() || "us-east-1";
  return (
    <SpaceBetween size="l">
      <ResourceTable resourceName="Log sources" items={t.data || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="sourceName" selectionType="single" selectedItems={sel} onSelectionChange={setSel} empty={{ title: "No sources enabled", subtitle: "Enable an AWS log source." }}
        columns={[{ id: "n", header: "Source", isRowHeader: true, cell: (r) => r.sourceName }, { id: "a", header: "Account", cell: (r) => r.account }, { id: "k", header: "Type", cell: (r) => (r.eventClasses ? "Custom" : "AWS") },
          { id: "r", header: "Region", cell: (r) => r.sourceStatuses.map((x) => x.resource).join(", ") }, { id: "s", header: "Status", cell: (r) => <Status s={r.sourceStatuses[0].status} /> }]}
        actions={<SpaceBetween direction="horizontal" size="xs">
          <Button disabled={!sel.length} onClick={async () => { try { const n = sel[0].sourceName; if (sel[0].eventClasses) await S("DELETE", `/v1/datalake/logsources/custom/${encodeURIComponent(n)}`); else await S("POST", "/v1/datalake/logsources/aws/delete", { sources: [{ regions: [region], sourceName: n }] }); setSel([]); notify.success("Source removed."); t.reload(); } catch (e) { notify.error(e); } }}>Disable</Button>
          <Button variant="primary" onClick={() => setAdd(true)}>Enable AWS log source</Button></SpaceBetween>} />
      <Modal visible={add} onDismiss={() => setAdd(false)} header="Enable AWS log sources"
        footer={<Box float="right"><SpaceBetween direction="horizontal" size="xs"><Button onClick={() => setAdd(false)}>Cancel</Button>
          <Button variant="primary" disabled={!pick.length} onClick={async () => { try { await S("POST", "/v1/datalake/logsources/aws", { sources: pick.map((p) => ({ regions: [region], sourceName: p.value })) }); setAdd(false); setPick([]); notify.success("Sources enabled."); t.reload(); } catch (e) { notify.error(e); } }}>Enable</Button></SpaceBetween></Box>}>
        <SpaceBetween size="m">
          <Alert>The simulator only holds data for CloudTrail management events and Security Hub findings; the other sources collect only records you submit.</Alert>
          <FormField label="Sources"><Multiselect selectedOptions={pick} onChange={({ detail }) => setPick(detail.selectedOptions)} options={AWS_SOURCES.map((x) => ({ label: x, value: x }))} placeholder="Choose sources" /></FormField>
        </SpaceBetween>
      </Modal>
    </SpaceBetween>);
}

function Subscribers() {
  const notify = useNotify();
  const t = useAsync(() => S("GET", "/v1/subscribers").then((r) => r.subscribers || []), []);
  const [add, setAdd] = useState(false);
  const [name, setName] = useState("");
  const [acct, setAcct] = useState("");
  const [ext, setExt] = useState("");
  const [sel, setSel] = useState([]);
  return (
    <SpaceBetween size="l">
      <ResourceTable resourceName="Subscribers" items={t.data || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="subscriberId" selectionType="single" selectedItems={sel} onSelectionChange={setSel} empty={{ title: "No subscribers", subtitle: "Create a subscriber to share lake data." }}
        columns={[{ id: "n", header: "Subscriber name", isRowHeader: true, cell: (s) => s.subscriberName }, { id: "p", header: "Principal", cell: (s) => s.subscriberIdentity.principal }, { id: "a", header: "Access", cell: (s) => s.accessTypes.join(", ") },
          { id: "s", header: "Sources", cell: (s) => s.sources.map((x) => (x.awsLogSource || x.customLogSource).sourceName).join(", ") }, { id: "t", header: "Status", cell: (s) => s.subscriberStatus }]}
        actions={<SpaceBetween direction="horizontal" size="xs">
          <Button disabled={!sel.length} onClick={async () => { try { await S("DELETE", `/v1/subscribers/${sel[0].subscriberId}`); setSel([]); notify.success("Subscriber deleted."); t.reload(); } catch (e) { notify.error(e); } }}>Delete</Button>
          <Button variant="primary" onClick={() => setAdd(true)}>Create subscriber</Button></SpaceBetween>} />
      <Modal visible={add} onDismiss={() => setAdd(false)} header="Create subscriber"
        footer={<Box float="right"><SpaceBetween direction="horizontal" size="xs"><Button onClick={() => setAdd(false)}>Cancel</Button>
          <Button variant="primary" disabled={!name || !/^\d{12}$/.test(acct) || !ext} onClick={async () => { try {
            const src = await S("POST", "/v1/datalake/sources", {});
            const srcs = [...new Set((src.dataLakeSources || []).filter((x) => !x.eventClasses).map((x) => x.sourceName))].map((n) => ({ awsLogSource: { sourceName: n } }));
            await S("POST", "/v1/subscribers", { subscriberName: name, subscriberIdentity: { principal: acct, externalId: ext }, sources: srcs, accessTypes: ["S3"] }); setAdd(false); notify.success("Subscriber created."); t.reload(); } catch (e) { notify.error(e); } }}>Create</Button></SpaceBetween></Box>}>
        <SpaceBetween size="m">
          <Alert>Subscribes to every enabled AWS source. Access is recorded, not enforced.</Alert>
          <FormField label="Subscriber name"><Input value={name} onChange={({ detail }) => setName(detail.value)} /></FormField>
          <FormField label="Account ID" constraintText="12 digits"><Input value={acct} onChange={({ detail }) => setAcct(detail.value)} /></FormField>
          <FormField label="External ID"><Input value={ext} onChange={({ detail }) => setExt(detail.value)} /></FormField>
        </SpaceBetween>
      </Modal>
    </SpaceBetween>);
}

function Data() {
  const notify = useNotify();
  const t = useAsync(() => S("POST", "/vyomi/securitylake/query", { limit: 50 }), []);
  const d = t.data;
  return (
    <SpaceBetween size="l">
      <Container header={<Header variant="h2" actions={<Button variant="primary" onClick={async () => { try { const r = await S("POST", "/vyomi/securitylake/ingest", {}); notify.success(`Ingested: ${JSON.stringify(r.ingested)}`); t.reload(); } catch (e) { notify.error(e); } }}>Ingest now</Button>}>Normalised data</Header>}>
        <Box>Writer: {d?.writer || "-"}. Records by source: {d ? JSON.stringify(d.recordsBySource) : "-"}</Box>
      </Container>
      <ResourceTable resourceName="Lake objects" items={d?.objects || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="key" empty={{ title: "No objects yet", subtitle: "Enable CLOUD_TRAIL_MGMT or SH_FINDINGS, then ingest." }}
        columns={[{ id: "k", header: "Key", isRowHeader: true, cell: (o) => o.key }, { id: "b", header: "Bucket", cell: (o) => o.bucket }, { id: "f", header: "Format", cell: (o) => o.format }, { id: "r", header: "Rows", cell: (o) => o.rows }, { id: "z", header: "Bytes", cell: (o) => o.bytes }]} />
      <ResourceTable resourceName="Sample OCSF records" items={(d?.sampleRecords || []).map((r, i) => ({ ...r, _i: i }))} loading={t.loading} trackBy="_i" empty={{ title: "No records" }}
        columns={[{ id: "c", header: "Class", isRowHeader: true, cell: (r) => `${r.class_name} (${r.class_uid})` }, { id: "a", header: "Activity", cell: (r) => r.activity_name }, { id: "m", header: "Message", cell: (r) => r.message || "-" }, { id: "s", header: "Severity", cell: (r) => r.severity }]} />
    </SpaceBetween>);
}

export default {
  nav: [{ type: "link", text: "Dashboard", href: "#/securitylake" }, { type: "link", text: "Sources", href: "#/securitylake/sources" }, { type: "link", text: "Subscribers", href: "#/securitylake/subscribers" }, { type: "link", text: "Lake data", href: "#/securitylake/data" }],
  routes: [
    { pattern: "/securitylake", component: Dashboard, crumbs: () => [root] },
    { pattern: "/securitylake/sources", component: Sources, crumbs: () => [root, { text: "Sources", href: "#/securitylake/sources" }] },
    { pattern: "/securitylake/subscribers", component: Subscribers, crumbs: () => [root, { text: "Subscribers", href: "#/securitylake/subscribers" }] },
    { pattern: "/securitylake/data", component: Data, crumbs: () => [root, { text: "Lake data", href: "#/securitylake/data" }] },
  ],
};
