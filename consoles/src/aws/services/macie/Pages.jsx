/* Amazon Macie console: summary, S3 bucket inventory, classification jobs, findings, custom data identifiers, settings.
 * Every call is on the macie2 wire. Detections are Vyomi rules (grade C), said so on the pages. */
import { useState } from "react";
import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import ColumnLayout from "@cloudscape-design/components/column-layout";
import Container from "@cloudscape-design/components/container";
import ContentLayout from "@cloudscape-design/components/content-layout";
import FormField from "@cloudscape-design/components/form-field";
import Header from "@cloudscape-design/components/header";
import Input from "@cloudscape-design/components/input";
import Link from "@cloudscape-design/components/link";
import Modal from "@cloudscape-design/components/modal";
import Select from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import Textarea from "@cloudscape-design/components/textarea";
import ResourceTable from "../../kit/ResourceTable.jsx";
import DeleteModal from "../../kit/DeleteModal.jsx";
import { ErrorAlert, fmtBytes, fmtDate, KeyValue } from "../../kit/common.jsx";
import { useAsync } from "../../../common/useAsync.js";
import { useNotify } from "../../../common/notify.jsx";
import { follow, navigate, useRoute } from "../../../common/router.js";
import * as api from "./api.js";

const RULES_NOTE = "Detections are Vyomi rules (grade C): regex plus checksum over text, CSV, JSON and archive (zip/tar/gzip) objects in the simulator S3. They are not Macie's managed engine or machine learning. Jobs and automated discovery are asynchronous: they progress when the Vyomi clock is advanced.";
const sev = (s) => <StatusIndicator type={s === "High" ? "error" : s === "Medium" ? "warning" : "info"}>{s}</StatusIndicator>;
const jstat = (s) => <StatusIndicator type={s === "COMPLETE" ? "success" : s === "CANCELLED" ? "stopped" : s === "PAUSED" ? "pending" : "in-progress"}>{s}</StatusIndicator>;

function useSession() {
  const s = useAsync(() => api.getSession(), []);
  return s;
}

function Gate({ s, children }) {
  const notify = useNotify();
  if (s.loading) return <Box>Loading...</Box>;
  if (s.error) return <ErrorAlert error={s.error} />;
  if (!s.data) {
    return (
      <ContentLayout header={<Header variant="h1">Amazon Macie</Header>}>
        <Container header={<Header variant="h2" description="Discover and protect your sensitive data at scale.">Get started with Macie</Header>}>
          <SpaceBetween size="m">
            <Box>Macie evaluates the simulator's S3 buckets, runs sensitive data discovery jobs and raises policy findings for risky bucket configuration.</Box>
            <Alert type="info">{RULES_NOTE}</Alert>
            <Button variant="primary" onClick={async () => { await api.enable({ status: "ENABLED" }); notify.success("Macie is enabled."); s.reload(); }}>Enable Macie</Button>
          </SpaceBetween>
        </Container>
      </ContentLayout>
    );
  }
  return children;
}

export function Summary() {
  const s = useSession();
  return <Gate s={s}><SummaryBody /></Gate>;
}
function SummaryBody() {
  const st = useAsync(() => api.bucketStats(), []);
  const f = useAsync(() => api.findingStats("severity.description"), []);
  const j = useAsync(() => api.listJobs(), []);
  const fs = f.data || [];
  const n = (k) => fs.find((x) => x.groupKey === k)?.count || 0;
  return (
    <ContentLayout header={<Header variant="h1" actions={<Button variant="primary" onClick={() => navigate("macie", "jobs", "create")}>Create job</Button>}>Summary</Header>}>
      <SpaceBetween size="l">
        <Alert type="info">{RULES_NOTE}</Alert>
        <Container header={<Header variant="h2">S3 buckets</Header>}>
          <ColumnLayout columns={4} variant="text-grid">
            {[["Buckets", st.data?.bucketCount], ["Publicly accessible", st.data?.bucketCountByEffectivePermission?.publiclyAccessible], ["Objects", st.data?.objectCount], ["Storage", st.data ? fmtBytes(st.data.sizeInBytes) : "-"]].map(([l, v]) => (
              <div key={l}><Box variant="awsui-key-label">{l}</Box><Box variant="awsui-value-large">{v ?? "-"}</Box></div>))}
          </ColumnLayout>
        </Container>
        <Container header={<Header variant="h2" actions={<Link href="#/macie/findings" onFollow={follow}>View findings</Link>}>Findings by severity</Header>}>
          <ColumnLayout columns={3} variant="text-grid">
            {["High", "Medium", "Low"].map((k) => <div key={k}><Box variant="awsui-key-label">{sev(k)}</Box><Box variant="awsui-value-large">{n(k)}</Box></div>)}
          </ColumnLayout>
        </Container>
        <Container header={<Header variant="h2">Jobs</Header>}><Box variant="awsui-value-large">{(j.data || []).length}</Box></Container>
      </SpaceBetween>
    </ContentLayout>
  );
}

export function Buckets() {
  const s = useSession();
  return <Gate s={s}><BucketsBody /></Gate>;
}
function BucketsBody() {
  const t = useAsync(() => api.listBuckets(), []);
  return (
    <ResourceTable resourceName="S3 buckets" items={t.data || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="bucketName"
      filterPlaceholder="Search buckets" empty={{ title: "No S3 buckets" }}
      columns={[
        { id: "n", header: "Bucket", isRowHeader: true, sortingField: "bucketName", cell: (b) => b.bucketName },
        { id: "pub", header: "Public access", cell: (b) => <StatusIndicator type={b.publicAccess.effectivePermission === "PUBLIC" ? "error" : "success"}>{b.publicAccess.effectivePermission === "PUBLIC" ? "Public" : "Not public"}</StatusIndicator> },
        { id: "sh", header: "Shared access", cell: (b) => b.sharedAccess },
        { id: "enc", header: "Unencrypted objects", cell: (b) => b.objectCountByEncryptionType.unencrypted },
        { id: "sc", header: "Sensitivity score", cell: (b) => (b.sensitivityScore > 0 ? b.sensitivityScore : "-") },
        { id: "o", header: "Objects", cell: (b) => b.objectCount },
        { id: "sz", header: "Size", cell: (b) => fmtBytes(b.sizeInBytes) },
        { id: "j", header: "Defined in a job", cell: (b) => (b.jobDetails.isDefinedInJob === "TRUE" ? "Yes" : "No") },
      ]} />
  );
}

export function Jobs() {
  const s = useSession();
  return <Gate s={s}><JobsBody /></Gate>;
}
function JobsBody() {
  const notify = useNotify();
  const t = useAsync(() => api.listJobs(), []);
  const [sel, setSel] = useState([]);
  return (
    <ResourceTable resourceName="Jobs" items={t.data || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="jobId" selectionType="single"
      selectedItems={sel} onSelectionChange={setSel} filterPlaceholder="Search jobs" empty={{ title: "No jobs" }}
      columns={[
        { id: "n", header: "Job name", isRowHeader: true, sortingField: "name", cell: (j) => <Link href={`#/macie/jobs/view?id=${j.jobId}`} onFollow={follow}>{j.name}</Link> },
        { id: "st", header: "Status", cell: (j) => jstat(j.jobStatus) },
        { id: "ty", header: "Type", cell: (j) => j.jobType },
        { id: "b", header: "Buckets", cell: (j) => (j.bucketDefinitions || []).flatMap((d) => d.buckets).join(", ") },
        { id: "c", header: "Created", cell: (j) => fmtDate(j.createdAt) },
      ]}
      actions={<SpaceBetween direction="horizontal" size="xs">
        <Button onClick={async () => { const r = await api.advanceClock(60); notify.success(`Vyomi clock advanced 60 s; ${r.jobsCompleted.length} job(s) completed.`); t.reload(); }}>Advance Vyomi clock (+60 s)</Button>
        <Button disabled={!sel.length || ["RUNNING", "IDLE"].every((x) => sel[0].jobStatus !== x)} onClick={async () => { await api.updateJob(sel[0].jobId, "PAUSED"); notify.success("Job paused."); t.reload(); }}>Pause</Button>
        <Button disabled={!sel.length || sel[0].jobStatus !== "PAUSED"} onClick={async () => { await api.updateJob(sel[0].jobId, "RUNNING"); notify.success("Job resumed."); t.reload(); }}>Resume</Button>
        <Button disabled={!sel.length || ["COMPLETE", "CANCELLED"].includes(sel[0].jobStatus)} onClick={async () => { await api.updateJob(sel[0].jobId, "CANCELLED"); notify.success("Job cancelled."); t.reload(); }}>Cancel job</Button>
        <Button variant="primary" onClick={() => navigate("macie", "jobs", "create")}>Create job</Button>
      </SpaceBetween>} />
  );
}

export function CreateJob() {
  const notify = useNotify();
  const b = useAsync(() => api.listBuckets(), []);
  const c = useAsync(() => api.listCdis(), []);
  const [name, setName] = useState("");
  const [bucket, setBucket] = useState(null);
  const [ext, setExt] = useState("");
  const [cdi, setCdi] = useState(null);
  const [err, setErr] = useState(null);
  return (
    <ContentLayout header={<Header variant="h1">Create job</Header>}>
      <Container>
        <SpaceBetween size="m">
          <ErrorAlert error={err} />
          <Alert type="info">{RULES_NOTE} The job runs when it is created.</Alert>
          <FormField label="Job name"><Input value={name} onChange={({ detail }) => setName(detail.value)} /></FormField>
          <FormField label="S3 bucket"><Select selectedOption={bucket} onChange={({ detail }) => setBucket(detail.selectedOption)} placeholder="Choose a bucket"
            options={(b.data || []).map((x) => ({ label: x.bucketName, value: x.bucketName }))} /></FormField>
          <FormField label="Object extension filter" description="Optional, for example csv."><Input value={ext} onChange={({ detail }) => setExt(detail.value)} /></FormField>
          <FormField label="Custom data identifier" description="Optional."><Select selectedOption={cdi} onChange={({ detail }) => setCdi(detail.selectedOption)} placeholder="None" selectedAriaLabel="Selected"
            options={[{ label: "None", value: "" }, ...(c.data || []).map((x) => ({ label: x.name, value: x.id }))]} /></FormField>
          <Button variant="primary" disabled={!name || !bucket} onClick={async () => {
            try {
              const def = { bucketDefinitions: [{ accountId: "123456789012", buckets: [bucket.value] }] };
              if (ext) def.scoping = { includes: { and: [{ simpleScopeTerm: { comparator: "EQ", key: "OBJECT_EXTENSION", values: [ext] } }] } };
              const r = await api.createJob({ jobType: "ONE_TIME", name, s3JobDefinition: def, managedDataIdentifierSelector: "ALL", customDataIdentifierIds: cdi?.value ? [cdi.value] : [] });
              notify.success(`Created job "${name}".`);
              location.hash = `#/macie/jobs/view?id=${r.jobId}`;
            } catch (e) { setErr(e); }
          }}>Submit</Button>
        </SpaceBetween>
      </Container>
    </ContentLayout>
  );
}

export function JobDetail() {
  const { query } = useRoute();
  const j = useAsync(() => api.getJob(query.id), [query.id]);
  const x = j.data;
  return (
    <ContentLayout header={<Header variant="h1">{x?.name || "Job"}</Header>}>
      <SpaceBetween size="l"><ErrorAlert error={j.error} />
        {x && <KeyValue title="Job details" items={[["Job ID", x.jobId], ["Status", jstat(x.jobStatus)], ["Type", x.jobType], ["Created", fmtDate(x.createdAt)],
          ["Objects processed", String(x.statistics?.approximateNumberOfObjectsToProcess ?? 0)], ["Managed identifiers", x.managedDataIdentifierSelector],
          ["Custom identifiers", String((x.customDataIdentifierIds || []).length)], ["Sampling", `${x.samplingPercentage}%`]]} />}
        <Link href={`#/macie/findings`} onFollow={follow}>View findings</Link>
      </SpaceBetween>
    </ContentLayout>
  );
}

export function Findings() {
  const s = useSession();
  return <Gate s={s}><FindingsBody /></Gate>;
}
function FindingsBody() {
  const notify = useNotify();
  const t = useAsync(() => api.listFindings(), []);
  const [sel, setSel] = useState([]);
  return (
    <ResourceTable resourceName="Findings" items={t.data || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="id" filterPlaceholder="Search findings"
      selectionType="single" selectedItems={sel} onSelectionChange={setSel}
      empty={{ title: "No findings" }}
      columns={[
        { id: "t", header: "Finding type", isRowHeader: true, sortingField: "type", cell: (f) => <Link href={`#/macie/findings/view?id=${f.id}`} onFollow={follow}>{f.type}</Link> },
        { id: "sv", header: "Severity", sortingField: "severity.score", cell: (f) => sev(f.severity.description) },
        { id: "r", header: "Resource", cell: (f) => f.resourcesAffected.s3Object ? `${f.resourcesAffected.s3Bucket.name}/${f.resourcesAffected.s3Object.key}` : f.resourcesAffected.s3Bucket.name },
        { id: "cat", header: "Category", cell: (f) => f.category },
        { id: "u", header: "Updated", cell: (f) => fmtDate(f.updatedAt) },
        { id: "ar", header: "Status", cell: (f) => (f.archived ? <StatusIndicator type="stopped">Archived</StatusIndicator> : <StatusIndicator type="success">Current</StatusIndicator>) },
        { id: "s", header: "Sample", cell: (f) => (f.sample ? "Sample" : "") },
      ]}
      actions={<SpaceBetween direction="horizontal" size="xs">
        <Button disabled={!sel.length} onClick={async () => { await api.archiveFindings([sel[0].id], !sel[0].archived); notify.success(sel[0].archived ? "Unarchived." : "Archived."); setSel([]); t.reload(); }}>{sel[0]?.archived ? "Unarchive" : "Archive"}</Button>
        <Button onClick={async () => { await api.sampleFindings(); notify.success("Sample findings created."); t.reload(); }}>Create sample findings</Button></SpaceBetween>} />
  );
}

export function FindingDetail() {
  const { query } = useRoute();
  const t = useAsync(() => api.listFindings(), []);
  const f = (t.data || []).find((x) => x.id === query.id);
  return (
    <ContentLayout header={<Header variant="h1">{f?.title || "Finding"}</Header>}>
      <SpaceBetween size="l"><ErrorAlert error={t.error} />
        {f && <>
          <KeyValue title="Finding details" items={[["Type", f.type], ["Severity", sev(f.severity.description)], ["Category", f.category], ["Created", fmtDate(f.createdAt)],
            ["Detector", `${f.vyomiDetector} (grade ${f.vyomiGrade})`], ["Description", f.description]]} />
          <Container header={<Header variant="h2">Affected resource</Header>}><Box>{f.resourcesAffected.s3Bucket.arn}{f.resourcesAffected.s3Object ? ` / ${f.resourcesAffected.s3Object.key}` : ""}</Box></Container>
          {f.classificationDetails && <Container header={<Header variant="h2">Sensitive data</Header>}>
            <SpaceBetween size="xs">{(f.classificationDetails.result.sensitiveData || []).flatMap((c) => c.detections.map((d) => (
              <Box key={d.type}>{c.category}: {d.type} x {d.count}{d.occurrences?.lineRanges?.length ? ` (lines ${d.occurrences.lineRanges.map((l) => l.start).join(", ")})` : ""}
                {d.occurrences?.cells?.length ? ` (cells ${d.occurrences.cells.map((x) => `${x.columnName || x.column}@row ${x.row}`).join(", ")})` : ""}
                {d.occurrences?.records?.length ? ` (records ${d.occurrences.records.map((x) => x.jsonPath).join(", ")})` : ""}
                {d.occurrences?.vyomiArchiveMembers?.length ? ` (archive members ${d.occurrences.vyomiArchiveMembers.join(", ")})` : ""}</Box>)))}
              {(f.classificationDetails.result.customDataIdentifiers?.detections || []).map((d) => <Box key={d.id}>Custom: {d.name} x {d.count}</Box>)}</SpaceBetween>
          </Container>}
        </>}
      </SpaceBetween>
    </ContentLayout>
  );
}

export function Filters() {
  const s = useSession();
  return <Gate s={s}><FiltersBody /></Gate>;
}
function FiltersBody() {
  const notify = useNotify();
  const t = useAsync(() => api.listFilters(), []);
  const [sel, setSel] = useState([]);
  const [create, setCreate] = useState(false);
  const [f, setF] = useState({ name: "", key: "type", value: "", action: "ARCHIVE" });
  const [err, setErr] = useState(null);
  return (
    <>
      <Alert type="info">Archive (suppression) rules: an ARCHIVE filter archives every matching finding now and for later findings; switching it to NOOP or deleting it unarchives them.</Alert>
      <ResourceTable resourceName="Findings filters" items={t.data || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="id" selectionType="single"
        selectedItems={sel} onSelectionChange={setSel} filterPlaceholder="Search filters" empty={{ title: "No findings filters" }}
        columns={[{ id: "n", header: "Name", isRowHeader: true, cell: (x) => x.name }, { id: "a", header: "Action", cell: (x) => x.action }, { id: "id", header: "ID", cell: (x) => x.id }]}
        actions={<SpaceBetween direction="horizontal" size="xs">
          <Button disabled={!sel.length} onClick={async () => { await api.updateFilter(sel[0].id, { action: sel[0].action === "ARCHIVE" ? "NOOP" : "ARCHIVE" }); notify.success("Filter updated."); setSel([]); t.reload(); }}>Toggle archive / no action</Button>
          <Button disabled={!sel.length} onClick={async () => { await api.deleteFilter(sel[0].id); notify.success("Filter deleted."); setSel([]); t.reload(); }}>Delete</Button>
          <Button variant="primary" onClick={() => { setErr(null); setCreate(true); }}>Create filter</Button></SpaceBetween>} />
      <Modal visible={create} onDismiss={() => setCreate(false)} header="Create findings filter"
        footer={<Box float="right"><SpaceBetween direction="horizontal" size="xs"><Button variant="link" onClick={() => setCreate(false)}>Cancel</Button>
          <Button variant="primary" onClick={async () => { try {
            await api.createFilter({ name: f.name, action: f.action, findingCriteria: { criterion: { [f.key]: { eq: f.value.split(",").map((v) => v.trim()).filter(Boolean) } } } });
            notify.success(`Created "${f.name}".`); setCreate(false); t.reload();
          } catch (e) { setErr(e); } }}>Submit</Button></SpaceBetween></Box>}>
        <SpaceBetween size="m"><ErrorAlert error={err} />
          <FormField label="Name"><Input value={f.name} onChange={({ detail }) => setF({ ...f, name: detail.value })} /></FormField>
          <FormField label="Finding field" description="For example type, severity.description, resourcesAffected.s3Bucket.name, resourcesAffected.s3Object.extension."><Input value={f.key} onChange={({ detail }) => setF({ ...f, key: detail.value })} /></FormField>
          <FormField label="Equals (comma separated)"><Input value={f.value} onChange={({ detail }) => setF({ ...f, value: detail.value })} /></FormField>
          <FormField label="Action"><Select selectedOption={{ value: f.action, label: f.action === "ARCHIVE" ? "Archive" : "No action" }} options={[{ value: "ARCHIVE", label: "Archive" }, { value: "NOOP", label: "No action" }]}
            onChange={({ detail }) => setF({ ...f, action: detail.selectedOption.value })} /></FormField></SpaceBetween>
      </Modal>
    </>
  );
}

export function Discovery() {
  const s = useSession();
  return <Gate s={s}><DiscoveryBody /></Gate>;
}
function DiscoveryBody() {
  const notify = useNotify();
  const d = useAsync(() => api.discovery(), []);
  const b = useAsync(() => api.listBuckets(), []);
  const x = d.data;
  return (
    <ContentLayout header={<Header variant="h1" actions={<SpaceBetween direction="horizontal" size="xs">
      <Button onClick={async () => { const r = await api.advanceClock(60); notify.success(r.automatedDiscoveryRan ? "Discovery ran." : "Vyomi clock advanced 60 s."); d.reload(); b.reload(); }}>Advance Vyomi clock (+60 s)</Button>
      {x && <Button variant="primary" onClick={async () => { await api.setDiscovery(x.status === "ENABLED" ? "DISABLED" : "ENABLED"); notify.success("Updated."); d.reload(); }}>{x.status === "ENABLED" ? "Disable" : "Enable"}</Button>}</SpaceBetween>}>Automated sensitive data discovery</Header>}>
      <SpaceBetween size="l"><ErrorAlert error={d.error} /><Alert type="info">Discovery classifies every object of every bucket on a Vyomi clock (first pass 60 virtual seconds after enabling, then daily). The sensitivity score is a Vyomi formula (1 = clean, up to 100), not Macie's.</Alert>
        {x && <KeyValue title="Configuration" items={[["Status", x.status], ["Classification scope", x.classificationScopeId], ["Inspection template", x.sensitivityInspectionTemplateId], ["First enabled", fmtDate(x.firstEnabledAt)]]} />}
        <ResourceTable resourceName="Bucket sensitivity" items={b.data || []} loading={b.loading} error={b.error} trackBy="bucketName" empty={{ title: "No buckets" }}
          columns={[{ id: "n", header: "Bucket", isRowHeader: true, cell: (r) => r.bucketName }, { id: "s", header: "Sensitivity score", cell: (r) => (r.sensitivityScore > 0 ? r.sensitivityScore : "-") },
            { id: "o", header: "Objects", cell: (r) => r.objectCount }]} />
      </SpaceBetween>
    </ContentLayout>
  );
}

export function Cdis() {
  const s = useSession();
  return <Gate s={s}><CdisBody /></Gate>;
}
function CdisBody() {
  const notify = useNotify();
  const t = useAsync(() => api.listCdis(), []);
  const [sel, setSel] = useState([]);
  const [del, setDel] = useState(false);
  const [create, setCreate] = useState(false);
  const [f, setF] = useState({ name: "", regex: "", keywords: "", description: "" });
  const [err, setErr] = useState(null);
  return (
    <>
      <ResourceTable resourceName="Custom data identifiers" items={t.data || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="id" selectionType="single"
        selectedItems={sel} onSelectionChange={setSel} filterPlaceholder="Search identifiers" empty={{ title: "No custom data identifiers" }}
        columns={[{ id: "n", header: "Name", isRowHeader: true, sortingField: "name", cell: (c) => c.name }, { id: "d", header: "Description", cell: (c) => c.description }, { id: "id", header: "ID", cell: (c) => c.id }]}
        actions={<SpaceBetween direction="horizontal" size="xs"><Button disabled={!sel.length} onClick={() => setDel(true)}>Delete</Button>
          <Button variant="primary" onClick={() => { setErr(null); setCreate(true); }}>Create</Button></SpaceBetween>} />
      <DeleteModal visible={del} onDismiss={() => setDel(false)} resourceType="custom data identifier" names={sel.map((s) => s.name)}
        onConfirm={async () => { await api.deleteCdi(sel[0].id); notify.success("Deleted."); setSel([]); t.reload(); }} />
      <Modal visible={create} onDismiss={() => setCreate(false)} header="Create custom data identifier"
        footer={<Box float="right"><SpaceBetween direction="horizontal" size="xs"><Button variant="link" onClick={() => setCreate(false)}>Cancel</Button>
          <Button variant="primary" onClick={async () => { try {
            await api.createCdi({ name: f.name, regex: f.regex, description: f.description, keywords: f.keywords ? f.keywords.split(",").map((k) => k.trim()).filter(Boolean) : [] });
            notify.success(`Created "${f.name}".`); setCreate(false); setF({ name: "", regex: "", keywords: "", description: "" }); t.reload();
          } catch (e) { setErr(e); } }}>Submit</Button></SpaceBetween></Box>}>
        <SpaceBetween size="m"><ErrorAlert error={err} />
          <FormField label="Name"><Input value={f.name} onChange={({ detail }) => setF({ ...f, name: detail.value })} /></FormField>
          <FormField label="Regular expression" description="Up to 500 characters (Python regex dialect in the simulator)."><Textarea value={f.regex} onChange={({ detail }) => setF({ ...f, regex: detail.value })} /></FormField>
          <FormField label="Keywords" description="Comma separated; a match must appear within 50 characters after one."><Input value={f.keywords} onChange={({ detail }) => setF({ ...f, keywords: detail.value })} /></FormField>
          <FormField label="Description"><Input value={f.description} onChange={({ detail }) => setF({ ...f, description: detail.value })} /></FormField></SpaceBetween>
      </Modal>
    </>
  );
}

export function Settings() {
  const notify = useNotify();
  const s = useSession();
  const m = useAsync(() => api.managedIds(), []);
  return (
    <Gate s={s}>
      <ContentLayout header={<Header variant="h1">Settings</Header>}>
        <SpaceBetween size="l">
          {s.data && <KeyValue title="Macie session" items={[["Status", s.data.status], ["Finding publishing frequency", s.data.findingPublishingFrequency], ["Service role", s.data.serviceRole], ["Enabled", fmtDate(s.data.createdAt)]]} />}
          <ResourceTable resourceName="Managed data identifiers (Vyomi subset)" items={m.data || []} loading={m.loading} error={m.error} trackBy="id" empty={{ title: "None" }}
            columns={[{ id: "i", header: "Identifier", isRowHeader: true, cell: (x) => x.id }, { id: "c", header: "Category", cell: (x) => x.category }]} />
          <Button onClick={async () => { await api.disable(); notify.success("Macie is disabled."); s.reload(); }}>Disable Macie</Button>
        </SpaceBetween>
      </ContentLayout>
    </Gate>
  );
}
