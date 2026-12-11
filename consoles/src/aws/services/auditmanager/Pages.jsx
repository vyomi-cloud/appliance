/* AWS Audit Manager console: dashboard, assessments (+control sets, evidence collected from simulator state, reports),
 * framework + control libraries. Frameworks are Vyomi subsets and evidence comes from Vyomi rules (grade C); pages say so. */
import { useState } from "react";
import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import ColumnLayout from "@cloudscape-design/components/column-layout";
import Container from "@cloudscape-design/components/container";
import ContentLayout from "@cloudscape-design/components/content-layout";
import ExpandableSection from "@cloudscape-design/components/expandable-section";
import FormField from "@cloudscape-design/components/form-field";
import Header from "@cloudscape-design/components/header";
import Input from "@cloudscape-design/components/input";
import Link from "@cloudscape-design/components/link";
import Select from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import Tabs from "@cloudscape-design/components/tabs";
import ResourceTable from "../../kit/ResourceTable.jsx";
import DeleteModal from "../../kit/DeleteModal.jsx";
import { ErrorAlert, fmtDate, KeyValue } from "../../kit/common.jsx";
import { useAsync } from "../../../common/useAsync.js";
import { useNotify } from "../../../common/notify.jsx";
import { follow, navigate, useRoute } from "../../../common/router.js";
import * as api from "./api.js";

const NOTE = "The standard frameworks are small Vyomi subsets and evidence is collected by Vyomi rules over the simulator's own resources (grade C). There is no Security Hub or CloudTrail evidence source; reports are a Vyomi PDF/HTML summary written to the report destination bucket in the simulator S3.";
const epoch = (n) => (n ? fmtDate(new Date(n * 1000).toISOString()) : "-");
const astat = (s) => <StatusIndicator type={s === "ACTIVE" ? "success" : "stopped"}>{s}</StatusIndicator>;

function Gate({ children }) {
  const notify = useNotify();
  const s = useAsync(() => api.status(), []);
  if (s.loading) return <Box>Loading...</Box>;
  if (s.error) return <ErrorAlert error={s.error} />;
  if (s.data !== "ACTIVE") {
    return (
      <ContentLayout header={<Header variant="h1">AWS Audit Manager</Header>}>
        <Container header={<Header variant="h2" description="Continuously audit your AWS usage to simplify how you assess risk and compliance.">Set up AWS Audit Manager</Header>}>
          <SpaceBetween size="m"><Alert type="info">{NOTE}</Alert>
            <Button variant="primary" onClick={async () => { await api.register(); notify.success("Audit Manager is set up."); s.reload(); }}>Set up AWS Audit Manager</Button></SpaceBetween>
        </Container>
      </ContentLayout>
    );
  }
  return children;
}

export function Dashboard() { return <Gate><DashBody /></Gate>; }
function DashBody() {
  const a = useAsync(() => api.listAssessments(), []);
  const f = useAsync(() => api.listFrameworks("Standard"), []);
  const items = a.data || [];
  return (
    <ContentLayout header={<Header variant="h1" actions={<Button variant="primary" onClick={() => navigate("auditmanager", "assessments", "create")}>Create assessment</Button>}>Dashboard</Header>}>
      <SpaceBetween size="l"><Alert type="info">{NOTE}</Alert>
        <Container header={<Header variant="h2">Assessments</Header>}>
          <ColumnLayout columns={3} variant="text-grid">
            {[["Active", items.filter((x) => x.status === "ACTIVE").length], ["Inactive", items.filter((x) => x.status !== "ACTIVE").length], ["Standard frameworks", (f.data || []).length]].map(([l, v]) => (
              <div key={l}><Box variant="awsui-key-label">{l}</Box><Box variant="awsui-value-large">{v}</Box></div>))}
          </ColumnLayout>
        </Container>
      </SpaceBetween>
    </ContentLayout>
  );
}

export function Assessments() { return <Gate><AssessmentsBody /></Gate>; }
function AssessmentsBody() {
  const notify = useNotify();
  const t = useAsync(() => api.listAssessments(), []);
  const [sel, setSel] = useState([]);
  const [del, setDel] = useState(false);
  return (
    <>
      <ResourceTable resourceName="Assessments" items={t.data || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="id" selectionType="single" selectedItems={sel} onSelectionChange={setSel}
        filterPlaceholder="Search assessments" empty={{ title: "No assessments" }}
        columns={[
          { id: "n", header: "Name", isRowHeader: true, sortingField: "name", cell: (x) => <Link href={`#/auditmanager/assessments/view?id=${x.id}`} onFollow={follow}>{x.name}</Link> },
          { id: "f", header: "Compliance type", cell: (x) => x.complianceType },
          { id: "s", header: "Status", cell: (x) => astat(x.status) },
          { id: "c", header: "Created", cell: (x) => epoch(x.creationTime) },
        ]}
        actions={<SpaceBetween direction="horizontal" size="xs"><Button disabled={!sel.length} onClick={() => setDel(true)}>Delete</Button>
          <Button variant="primary" onClick={() => navigate("auditmanager", "assessments", "create")}>Create assessment</Button></SpaceBetween>} />
      <DeleteModal visible={del} onDismiss={() => setDel(false)} resourceType="assessment" names={sel.map((s) => s.name)}
        onConfirm={async () => { await api.deleteAssessment(sel[0].id); notify.success("Assessment deleted."); setSel([]); t.reload(); }} />
    </>
  );
}

export function CreateAssessment() {
  return <Gate><CreateBody /></Gate>;
}
function CreateBody() {
  const notify = useNotify();
  const fw = useAsync(() => api.listFrameworks(), []);
  const [name, setName] = useState("");
  const [frame, setFrame] = useState(null);
  const [dest, setDest] = useState("s3://");
  const [role, setRole] = useState("arn:aws:iam::123456789012:role/AuditOwner");
  const [err, setErr] = useState(null);
  return (
    <ContentLayout header={<Header variant="h1">Create assessment</Header>}>
      <Container><SpaceBetween size="m"><ErrorAlert error={err} />
        <FormField label="Assessment name"><Input value={name} onChange={({ detail }) => setName(detail.value)} /></FormField>
        <FormField label="Framework"><Select selectedOption={frame} onChange={({ detail }) => setFrame(detail.selectedOption)} placeholder="Choose a framework"
          options={(fw.data || []).map((x) => ({ label: x.name, value: x.id, description: x.type }))} /></FormField>
        <FormField label="Assessment reports destination (S3)"><Input value={dest} onChange={({ detail }) => setDest(detail.value)} /></FormField>
        <FormField label="Process owner role ARN"><Input value={role} onChange={({ detail }) => setRole(detail.value)} /></FormField>
        <Button variant="primary" disabled={!name || !frame} onClick={async () => { try {
          const a = await api.createAssessment({ name, frameworkId: frame.value, assessmentReportsDestination: { destinationType: "S3", destination: dest },
            scope: { awsAccounts: [{ id: "123456789012" }], awsServices: [] }, roles: [{ roleType: "PROCESS_OWNER", roleArn: role }] });
          notify.success(`Created assessment "${name}".`); location.hash = `#/auditmanager/assessments/view?id=${a.metadata.id}`;
        } catch (e) { setErr(e); } }}>Create assessment</Button></SpaceBetween></Container>
    </ContentLayout>
  );
}

export function AssessmentDetail() { return <Gate><DetailBody /></Gate>; }
function DetailBody() {
  const { query } = useRoute();
  const notify = useNotify();
  const a = useAsync(() => api.getAssessment(query.id), [query.id]);
  const fo = useAsync(() => api.evidenceFolders(query.id), [query.id]);
  const [open, setOpen] = useState(null);
  const ev = useAsync(() => (open ? api.evidence(query.id, open.controlSetId, open.id) : Promise.resolve([])), [open?.id]);
  const x = a.data;
  const reload = () => { a.reload(); fo.reload(); };
  return (
    <ContentLayout header={<Header variant="h1" actions={x && <SpaceBetween direction="horizontal" size="xs">
      <Button onClick={reload}>Refresh evidence</Button>
      <Button onClick={async () => { const r = await api.createReport(x.metadata.id, `${x.metadata.name} report`); notify[r.status === "COMPLETE" ? "success" : "error"](r.status === "COMPLETE" ? `Report written: ${r.vyomiObjects.pdf}` : r.vyomiNote); }}>Generate assessment report</Button>
      <Button onClick={async () => { await api.setAssessmentStatus(x.metadata.id, x.metadata.status === "ACTIVE" ? "INACTIVE" : "ACTIVE"); a.reload(); }}>{x.metadata.status === "ACTIVE" ? "Mark inactive" : "Mark active"}</Button></SpaceBetween>}>{x?.metadata.name || "Assessment"}</Header>}>
      <SpaceBetween size="l"><ErrorAlert error={a.error} /><Alert type="info">{NOTE}</Alert>
        {x && <KeyValue title="Assessment details" items={[["Status", astat(x.metadata.status)], ["Framework", x.framework.metadata.name], ["Compliance type", x.metadata.complianceType], ["Created", epoch(x.metadata.creationTime)]]} />}
        <Tabs tabs={[
          { id: "controls", label: "Controls", content: <SpaceBetween size="s">{(x?.framework.controlSets || []).map((cs) => (
            <ExpandableSection key={cs.id} headerText={`${cs.name} (${cs.controls.length})`} defaultExpanded>
              {cs.controls.map((c) => <SpaceBetween key={c.id} direction="horizontal" size="s"><Box>{c.name} - {c.status} - {c.evidenceCount} evidence</Box>
                <Button variant="inline-link" onClick={async () => { const t = window.prompt("Manual evidence (text response)"); if (t) { await api.importManualEvidence(x.metadata.id, cs.id, c.id, [{ textResponse: t }]); notify.success("Evidence added."); reload(); } }}>Add manual evidence</Button></SpaceBetween>)}</ExpandableSection>))}</SpaceBetween> },
          { id: "evidence", label: "Evidence folders", content: <ResourceTable resourceName="Evidence folders" items={fo.data || []} loading={fo.loading} error={fo.error} trackBy="id" empty={{ title: "No evidence" }}
            columns={[{ id: "c", header: "Control", isRowHeader: true, cell: (f) => <Link onFollow={() => setOpen(f)}>{f.controlName}</Link> }, { id: "d", header: "Date", cell: (f) => f.name },
              { id: "t", header: "Compliance checks", cell: (f) => f.evidenceByTypeComplianceCheckCount }, { id: "i", header: "Issues", cell: (f) => f.evidenceByTypeComplianceCheckIssuesCount }]} /> },
        ]} />
        {open && <ResourceTable resourceName={`Evidence: ${open.controlName}`} items={ev.data || []} loading={ev.loading} error={ev.error} trackBy="id" empty={{ title: "No evidence" }}
          columns={[{ id: "r", header: "Resource", isRowHeader: true, cell: (e) => e.resourcesIncluded[0].arn }, { id: "v", header: "Detail", cell: (e) => e.resourcesIncluded[0].value },
            { id: "s", header: "Result", cell: (e) => <StatusIndicator type={e.complianceCheck === "COMPLIANT" ? "success" : "error"}>{e.complianceCheck}</StatusIndicator> }, { id: "t", header: "Time", cell: (e) => epoch(e.time) }]} />}
      </SpaceBetween>
    </ContentLayout>
  );
}

export function Frameworks() { return <Gate><FrameworksBody /></Gate>; }
function FrameworksBody() {
  const t = useAsync(() => api.listFrameworks(), []);
  return (
    <ResourceTable resourceName="Frameworks" items={t.data || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="id" filterPlaceholder="Search frameworks" empty={{ title: "No frameworks" }}
      columns={[{ id: "n", header: "Name", isRowHeader: true, sortingField: "name", cell: (f) => <Link href={`#/auditmanager/frameworks/view?id=${f.id}`} onFollow={follow}>{f.name}</Link> },
        { id: "t", header: "Type", cell: (f) => f.type }, { id: "c", header: "Controls", cell: (f) => f.controlsCount }, { id: "s", header: "Control sets", cell: (f) => f.controlSetsCount }]} />
  );
}
export function FrameworkDetail() { return <Gate><FrameworkBody /></Gate>; }
function FrameworkBody() {
  const { query } = useRoute();
  const f = useAsync(() => api.getFramework(query.id), [query.id]);
  const x = f.data;
  return (
    <ContentLayout header={<Header variant="h1">{x?.name || "Framework"}</Header>}>
      <SpaceBetween size="l"><ErrorAlert error={f.error} />
        {x && <><KeyValue title="Framework details" items={[["Type", x.type], ["Compliance type", x.complianceType], ["Description", x.description]]} />
          {x.controlSets.map((cs) => <ExpandableSection key={cs.id} headerText={`${cs.name} (${cs.controls.length})`} defaultExpanded>{cs.controls.map((c) => <Box key={c.id}>{c.name}</Box>)}</ExpandableSection>)}</>}
      </SpaceBetween>
    </ContentLayout>
  );
}

export function Controls() { return <Gate><ControlsBody /></Gate>; }
function ControlsBody() {
  const t = useAsync(() => api.listControls(), []);
  return (
    <ResourceTable resourceName="Controls" items={t.data || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="id" filterPlaceholder="Search controls" empty={{ title: "No controls" }}
      columns={[{ id: "n", header: "Name", isRowHeader: true, sortingField: "name", cell: (c) => c.name }, { id: "s", header: "Source", cell: (c) => c.controlSources }]} />
  );
}

export function Reports() { return <Gate><ReportsBody /></Gate>; }
function ReportsBody() {
  const t = useAsync(() => api.listReports(), []);
  return (
    <>
      <Alert type="info">Each report is a real PDF and HTML file written to the assessment report destination bucket in the simulator S3 (a Vyomi summary, not AWS's report format). Generate one from an assessment page.</Alert>
      <ResourceTable resourceName="Assessment reports" items={t.data || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="id" empty={{ title: "No reports" }}
        columns={[{ id: "n", header: "Name", isRowHeader: true, cell: (r) => r.name }, { id: "a", header: "Assessment", cell: (r) => r.assessmentName }, { id: "s", header: "Status", cell: (r) => r.status }, { id: "c", header: "Created", cell: (r) => epoch(r.creationTime) }]} />
    </>
  );
}
