/* AWS Security Incident Response console: Overview / Get started (membership), Cases (create, list), Case detail (status transitions, comments,
 * attachments, activity log), Membership settings. Every control is a real security-ir API call against core/securityir_core.py. The simulator
 * has NO AWS incident responders: AWS-resolved cases stay "Submitted" until you record a Vyomi-simulated acknowledgement. */
import { useState } from "react";
import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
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
import Table from "@cloudscape-design/components/table";
import Tabs from "@cloudscape-design/components/tabs";
import Textarea from "@cloudscape-design/components/textarea";
import ResourceTable from "../../kit/ResourceTable.jsx";
import { ErrorAlert, fmtDate, KeyValue } from "../../kit/common.jsx";
import { useAsync } from "../../../common/useAsync.js";
import { useNotify } from "../../../common/notify.jsx";
import { follow, href, navigate } from "../../../common/router.js";
import * as api from "./api.js";

const Banner = () => <Alert type="info" header="Simulated service">Vyomi simulates the Security Incident Response API and its case workflow. There are no AWS incident responders and no triage or investigation engine: cases resolved by AWS stay Submitted until you record a Vyomi-simulated acknowledgement, and attachments are metadata only.</Alert>;
const statusType = (s) => (s === "Closed" ? "stopped" : s === "Submitted" ? "pending" : s === "Acknowledged" ? "info" : "in-progress");
const Status = ({ s }) => <StatusIndicator type={statusType(s)}>{s}</StatusIndicator>;

function useMembership() {
  return useAsync(() => api.activeMembership(), []);
}

function CreateMembership({ onDone }) {
  const notify = useNotify();
  const [f, setF] = useState({ name: "", a: "", ae: "", b: "", be: "" });
  const [err, setErr] = useState(null);
  return (
    <Container header={<Header variant="h2" description="A membership activates the service in this account and Region; cases need an active membership.">Create membership</Header>}>
      <SpaceBetween size="m"><ErrorAlert error={err} />
        <FormField label="Membership name"><Input ariaLabel="Membership name" value={f.name} onChange={({ detail }) => setF({ ...f, name: detail.value })} /></FormField>
        <FormField label="Incident response team" description="At least two responders.">
          <SpaceBetween size="xs" direction="horizontal">
            <Input ariaLabel="Responder 1 name" placeholder="Name" value={f.a} onChange={({ detail }) => setF({ ...f, a: detail.value })} /><Input ariaLabel="Responder 1 email" placeholder="Email" value={f.ae} onChange={({ detail }) => setF({ ...f, ae: detail.value })} />
            <Input ariaLabel="Responder 2 name" placeholder="Name" value={f.b} onChange={({ detail }) => setF({ ...f, b: detail.value })} /><Input ariaLabel="Responder 2 email" placeholder="Email" value={f.be} onChange={({ detail }) => setF({ ...f, be: detail.value })} />
          </SpaceBetween></FormField>
        <Button variant="primary" onClick={async () => { try { setErr(null);
          await api.createMembership({ membershipName: f.name, incidentResponseTeam: [{ name: f.a, jobTitle: "Responder", email: f.ae }, { name: f.b, jobTitle: "Responder", email: f.be }], optInFeatures: [{ featureName: "Triage", isEnabled: false }] });
          notify.success("Membership created."); onDone(); } catch (e) { setErr(e); } }}>Create membership</Button>
      </SpaceBetween>
    </Container>
  );
}

export function Overview() {
  const m = useMembership();
  const c = useAsync(() => (m.data ? api.cases() : Promise.resolve([])), [m.data?.membershipId]);
  const open = (c.data || []).filter((x) => x.caseStatus !== "Closed");
  return (
    <ContentLayout header={<Header variant="h1" description="Prepare for, respond to and recover from security events">Security Incident Response</Header>}>
      <SpaceBetween size="l"><Banner /><ErrorAlert error={m.error} />
        {m.data === null && !m.loading ? <CreateMembership onDone={m.reload} /> : m.data && <>
          <KeyValue title="Membership" columns={3} items={[["Name", m.data.membershipName], ["Status", <StatusIndicator type="success">{m.data.membershipStatus}</StatusIndicator>], ["Customer type", m.data.customerType], ["Region", m.data.region], ["Responders", m.data.incidentResponseTeam.length], ["Activated", fmtDate(m.data.membershipActivationTimestamp)]]} />
          <KeyValue title="Cases" columns={3} actions={<Button variant="primary" onClick={() => navigate("securityir", "cases")}>Go to cases</Button>} items={[["Open cases", open.length], ["Closed cases", (c.data || []).length - open.length], ["Awaiting customer", open.filter((x) => x.pendingAction === "Customer").length]]} />
        </>}
      </SpaceBetween>
    </ContentLayout>
  );
}

function NewCase({ visible, onDismiss, onCreated }) {
  const notify = useNotify();
  const [f, setF] = useState({ title: "", description: "", type: "Security Incident", resolver: "Self", ip: "", watcher: "" });
  const [err, setErr] = useState(null);
  return (
    <Modal visible={visible} onDismiss={onDismiss} header="Create case" size="large"
      footer={<Box float="right"><SpaceBetween direction="horizontal" size="xs"><Button variant="link" onClick={onDismiss}>Cancel</Button>
        <Button variant="primary" onClick={async () => { try { setErr(null);
          const r = await api.createCase({ title: f.title, description: f.description, engagementType: f.type, resolverType: f.resolver, reportedIncidentStartDate: Date.now() / 1000, impactedAccounts: ["123456789012"],
            watchers: f.watcher ? [{ email: f.watcher, name: f.watcher.split("@")[0] }] : [{ email: "security@example.com", name: "security" }], threatActorIpAddresses: f.ip ? [{ ipAddress: f.ip }] : [] });
          notify.success(`Created case ${r.caseId}.`); onDismiss(); onCreated(r.caseId); } catch (e) { setErr(e); } }}>Create case</Button></SpaceBetween></Box>}>
      <SpaceBetween size="m"><ErrorAlert error={err} />
        <FormField label="Title"><Input ariaLabel="Case title" value={f.title} onChange={({ detail }) => setF({ ...f, title: detail.value })} /></FormField>
        <FormField label="Description"><Textarea ariaLabel="Case description" rows={5} value={f.description} onChange={({ detail }) => setF({ ...f, description: detail.value })} /></FormField>
        <SpaceBetween size="m" direction="horizontal">
          <FormField label="Engagement type"><Select ariaLabel="Engagement type" selectedOption={{ label: f.type, value: f.type }} options={["Security Incident", "Investigation"].map((x) => ({ label: x, value: x }))} onChange={({ detail }) => setF({ ...f, type: detail.selectedOption.value })} /></FormField>
          <FormField label="Resolver" description="Self: you manage the status. AWS: AWS responders (simulated)."><Select ariaLabel="Resolver" selectedOption={{ label: f.resolver, value: f.resolver }} options={["Self", "AWS"].map((x) => ({ label: x, value: x }))} onChange={({ detail }) => setF({ ...f, resolver: detail.selectedOption.value })} /></FormField>
        </SpaceBetween>
        <FormField label="Threat actor IP address - optional"><Input ariaLabel="Threat actor IP" value={f.ip} onChange={({ detail }) => setF({ ...f, ip: detail.value })} /></FormField>
        <FormField label="Watcher email - optional"><Input ariaLabel="Watcher email" value={f.watcher} onChange={({ detail }) => setF({ ...f, watcher: detail.value })} /></FormField>
      </SpaceBetween>
    </Modal>
  );
}

export function Cases() {
  const m = useMembership();
  const t = useAsync(() => (m.data ? api.cases() : Promise.resolve([])), [m.data?.membershipId]);
  const [dlg, setDlg] = useState(false);
  if (m.data === null && !m.loading) return <SpaceBetween size="m"><Banner /><Alert type="warning" header="Security Incident Response is not active">Create a membership on the <Link href="#/securityir/overview" onFollow={follow}>Overview</Link> page first.</Alert></SpaceBetween>;
  return (
    <SpaceBetween size="m"><Banner />
      <ResourceTable resourceName="Cases" items={t.data || []} loading={t.loading || m.loading} error={t.error || m.error} onRefresh={t.reload} trackBy="caseId" filterPlaceholder="Find cases"
        empty={{ title: "No cases", description: "Create a case to start tracking a security event." }}
        columns={[{ id: "i", header: "Case ID", isRowHeader: true, sortingField: "caseId", cell: (c) => <Link href={href("securityir", "case", c.caseId)} onFollow={follow}>{c.caseId}</Link> }, { id: "t", header: "Title", cell: (c) => c.title },
          { id: "s", header: "Status", cell: (c) => <Status s={c.caseStatus} /> }, { id: "e", header: "Type", cell: (c) => c.engagementType }, { id: "r", header: "Resolver", cell: (c) => c.resolverType },
          { id: "p", header: "Pending action", cell: (c) => c.pendingAction }, { id: "d", header: "Created", cell: (c) => fmtDate(c.createdDate) }]}
        actions={<Button variant="primary" onClick={() => setDlg(true)}>Create case</Button>} />
      <NewCase visible={dlg} onDismiss={() => setDlg(false)} onCreated={(id) => navigate("securityir", "case", id)} />
    </SpaceBetween>
  );
}

function OverviewTab({ id, c, reload }) {
  const notify = useNotify();
  const run = async (fn, ok) => { try { await fn(); notify.success(ok); reload(); } catch (e) { notify.error(e); } };
  const closed = c.caseStatus === "Closed";
  const idx = api.STATUS_FLOW.indexOf(c.caseStatus);
  return (
    <SpaceBetween size="m">
      {c.resolverType === "AWS" && !closed && <Alert type="info" header="Resolved by AWS (simulated)">There are no AWS responders in this simulator. {c.caseStatus === "Submitted" ? "Record a simulated acknowledgement to continue the flow." : ""}</Alert>}
      <KeyValue title="Case details" columns={3} items={[["Case ID", c.caseId ?? id], ["Status", <Status s={c.caseStatus} />], ["Pending action", c.pendingAction], ["Engagement type", c.engagementType], ["Resolver", c.resolverType], ["Closure code", c.closureCode],
        ["Created", fmtDate(c.createdDate)], ["Last updated", fmtDate(c.lastUpdatedDate)], ["Closed", fmtDate(c.closedDate)], ["Impacted accounts", (c.impactedAccounts || []).join(", ")],
        ["Impacted services", (c.impactedServices || []).join(", ")], ["Impacted Regions", (c.impactedAwsRegions || []).map((r) => r.region).join(", ")],
        ["Threat actor IPs", (c.threatActorIpAddresses || []).map((x) => x.ipAddress).join(", ")], ["Watchers", (c.watchers || []).map((w) => w.email).join(", ")], ["ARN", c.caseArn]]} />
      <Container header={<Header variant="h2">Description</Header>}><Box>{c.description}</Box></Container>
      {!closed && <Container header={<Header variant="h2">Workflow</Header>}><SpaceBetween direction="horizontal" size="xs">
        {c.resolverType === "Self" && api.STATUS_FLOW.map((s, i) => <Button key={s} disabled={i === idx} onClick={() => run(() => api.setStatus(id, s), `Status set to ${s}.`)}>{s}</Button>)}
        {c.resolverType === "AWS" && c.caseStatus === "Submitted" && <Button onClick={() => run(() => api.acknowledge(id), "Simulated acknowledgement recorded.")}>Simulate AWS acknowledgement</Button>}
        <Button onClick={() => run(() => api.setResolver(id, c.resolverType === "Self" ? "AWS" : "Self"), "Resolver changed.")}>{c.resolverType === "Self" ? "Hand to AWS responders" : "Manage myself"}</Button>
        <Button variant="primary" onClick={() => run(() => api.closeCase(id), "Case closed.")}>Close case</Button></SpaceBetween></Container>}
    </SpaceBetween>
  );
}

function CommentsTab({ id, closed }) {
  const notify = useNotify();
  const t = useAsync(() => api.comments(id), [id]);
  const [body, setBody] = useState("");
  return (
    <SpaceBetween size="m">
      <Table items={t.data || []} loading={t.loading} variant="container" header={<Header variant="h2" counter={`(${(t.data || []).length})`}>Comments</Header>} empty={<Box textAlign="center">No comments.</Box>}
        columnDefinitions={[{ id: "c", header: "Author", cell: (x) => x.creator.split("/").pop() }, { id: "b", header: "Comment", cell: (x) => x.body }, { id: "d", header: "Date", cell: (x) => fmtDate(x.lastUpdatedDate) }]} />
      {!closed && <Container header={<Header variant="h2">Add comment</Header>}><SpaceBetween size="s">
        <Textarea ariaLabel="Comment" rows={3} value={body} onChange={({ detail }) => setBody(detail.value)} />
        <Button variant="primary" disabled={!body} onClick={async () => { try { await api.addComment(id, body); setBody(""); t.reload(); } catch (e) { notify.error(e); } }}>Add comment</Button></SpaceBetween></Container>}
    </SpaceBetween>
  );
}

function AttachmentsTab({ id, c, reload }) {
  const notify = useNotify();
  const [name, setName] = useState("");
  const [size, setSize] = useState("1024");
  return (
    <SpaceBetween size="m">
      <Alert type="info">Attachments are metadata only in Vyomi: the file name and size are recorded and a placeholder presigned URL is issued; no bytes are stored.</Alert>
      <Table items={c.caseAttachments || []} variant="container" header={<Header variant="h2" counter={`(${(c.caseAttachments || []).length})`}>Attachments</Header>} empty={<Box textAlign="center">No attachments.</Box>}
        columnDefinitions={[{ id: "f", header: "File name", cell: (x) => x.fileName }, { id: "s", header: "Status", cell: (x) => x.attachmentStatus }, { id: "i", header: "Attachment ID", cell: (x) => x.attachmentId }, { id: "d", header: "Added", cell: (x) => fmtDate(x.createdDate) },
          { id: "u", header: "", cell: (x) => <Button variant="inline-link" onClick={async () => { try { notify.info((await api.downloadUrl(id, x.attachmentId)).attachmentPresignedUrl); } catch (e) { notify.error(e); } }}>Download URL</Button> }]} />
      {c.caseStatus !== "Closed" && <Container header={<Header variant="h2">Add attachment</Header>}><SpaceBetween size="s" direction="horizontal">
        <FormField label="File name"><Input ariaLabel="File name" value={name} onChange={({ detail }) => setName(detail.value)} /></FormField>
        <FormField label="Size (bytes)"><Input ariaLabel="Size" type="number" value={size} onChange={({ detail }) => setSize(detail.value)} /></FormField>
        <Box padding={{ top: "xl" }}><Button variant="primary" disabled={!name} onClick={async () => { try { await api.uploadUrl(id, name, Number(size)); setName(""); reload(); } catch (e) { notify.error(e); } }}>Add attachment</Button></Box></SpaceBetween></Container>}
    </SpaceBetween>
  );
}

function ActivityTab({ id }) {
  const t = useAsync(() => api.edits(id), [id]);
  return <Table items={t.data || []} loading={t.loading} variant="container" header={<Header variant="h2" counter={`(${(t.data || []).length})`}>Activity log</Header>}
    columnDefinitions={[{ id: "t", header: "Time", cell: (x) => fmtDate(x.eventTimestamp) }, { id: "a", header: "Action", cell: (x) => x.action }, { id: "p", header: "Principal", cell: (x) => x.principal.split(/[/:]/).pop() }, { id: "m", header: "Message", cell: (x) => x.message }]} />;
}

export function CaseDetail({ params }) {
  const id = params.id;
  const d = useAsync(() => api.getCase(id), [id]);
  if (d.error) return <ErrorAlert error={d.error} />;
  if (d.loading && !d.data) return null;
  const c = d.data;
  return (
    <ContentLayout header={<Header variant="h1" description={<Status s={c.caseStatus} />} actions={<Button onClick={() => navigate("securityir", "cases")}>Back to cases</Button>}>{c.title}</Header>}>
      <SpaceBetween size="l"><Banner />
        <Tabs tabs={[{ id: "o", label: "Overview", content: <OverviewTab id={id} c={c} reload={d.reload} /> }, { id: "c", label: "Comments", content: <CommentsTab id={id} closed={c.caseStatus === "Closed"} /> },
          { id: "a", label: "Attachments", content: <AttachmentsTab id={id} c={c} reload={d.reload} /> }, { id: "l", label: "Activity log", content: <ActivityTab id={id} /> }]} />
      </SpaceBetween>
    </ContentLayout>
  );
}

export function Settings() {
  const notify = useNotify();
  const m = useMembership();
  const [name, setName] = useState(null);
  if (m.loading) return null;
  if (m.data === null) return <SpaceBetween size="m"><Banner /><CreateMembership onDone={m.reload} /></SpaceBetween>;
  const d = m.data;
  return (
    <ContentLayout header={<Header variant="h1">Membership settings</Header>}>
      <SpaceBetween size="l"><Banner /><ErrorAlert error={m.error} />
        <KeyValue title="Membership" columns={3} items={[["Membership ID", d.membershipId], ["Status", d.membershipStatus], ["Customer type", d.customerType], ["Account", d.accountId], ["Region", d.region], ["ARN", d.membershipArn]]} />
        <Container header={<Header variant="h2">Membership name</Header>}><SpaceBetween size="s" direction="horizontal">
          <Input ariaLabel="Membership name" value={name ?? d.membershipName} onChange={({ detail }) => setName(detail.value)} />
          <Button onClick={async () => { try { await api.updateMembership(d.membershipId, { membershipName: name ?? d.membershipName }); notify.success("Updated."); m.reload(); } catch (e) { notify.error(e); } }}>Save</Button></SpaceBetween></Container>
        <Table items={d.incidentResponseTeam} variant="container" header={<Header variant="h2">Incident response team</Header>}
          columnDefinitions={[{ id: "n", header: "Name", cell: (x) => x.name }, { id: "j", header: "Job title", cell: (x) => x.jobTitle }, { id: "e", header: "Email", cell: (x) => x.email }]} />
        <Container header={<Header variant="h2">Cancel membership</Header>}><Button onClick={async () => { try { await api.cancelMembership(d.membershipId); notify.success("Membership cancelled."); m.reload(); } catch (e) { notify.error(e); } }}>Cancel membership</Button></Container>
      </SpaceBetween>
    </ContentLayout>
  );
}
