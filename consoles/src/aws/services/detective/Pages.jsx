/* Amazon Detective console: enable (behavior graph), investigations over IAM users/roles derived from the Vyomi rule-engine
 * (GuardDuty-style) findings, member accounts. There is no behavior graph or ML baseline; the pages say so. */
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
import SpaceBetween from "@cloudscape-design/components/space-between";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import ResourceTable from "../../kit/ResourceTable.jsx";
import { ErrorAlert, fmtDate, KeyValue } from "../../kit/common.jsx";
import { useAsync } from "../../../common/useAsync.js";
import { useNotify } from "../../../common/notify.jsx";
import { follow, useRoute } from "../../../common/router.js";
import * as api from "./api.js";

const NOTE = "Vyomi has no behavior graph or ML baselines. An investigation joins the findings of the Vyomi rule engine (detector vyomi-rules, grade C) for the IAM user or role; enter an IP address or any ARN to investigate it through the Vyomi extension (a text match, the rule engine records no source IPs). Tactics are fixed Vyomi labels.";
const sev = (s) => <StatusIndicator type={s === "CRITICAL" || s === "HIGH" ? "error" : s === "MEDIUM" ? "warning" : "info"}>{s}</StatusIndicator>;

function useGraph() {
  const g = useAsync(() => api.listGraphs(), []);
  return { ...g, graph: (g.data || [])[0] };
}

function Gate({ g, children }) {
  const notify = useNotify();
  if (g.loading) return <Box>Loading...</Box>;
  if (g.error) return <ErrorAlert error={g.error} />;
  if (!g.graph) {
    return (
      <ContentLayout header={<Header variant="h1">Amazon Detective</Header>}>
        <Container header={<Header variant="h2" description="Investigate potential security issues.">Get started with Detective</Header>}>
          <SpaceBetween size="m"><Alert type="info">{NOTE}</Alert>
            <Button variant="primary" onClick={async () => { await api.createGraph(); notify.success("Detective is enabled."); g.reload(); }}>Enable Detective</Button></SpaceBetween>
        </Container>
      </ContentLayout>
    );
  }
  return children(g.graph);
}

export function Summary() {
  const g = useGraph();
  return <Gate g={g}>{(graph) => <SummaryBody graph={graph} />}</Gate>;
}
function SummaryBody({ graph }) {
  const inv = useAsync(() => api.listInvestigations(graph.Arn), [graph.Arn]);
  const m = useAsync(() => api.listMembers(graph.Arn), [graph.Arn]);
  return (
    <ContentLayout header={<Header variant="h1">Summary</Header>}>
      <SpaceBetween size="l"><Alert type="info">{NOTE}</Alert>
        <KeyValue title="Behavior graph" items={[["Graph ARN", graph.Arn], ["Created", fmtDate(graph.CreatedTime)], ["Investigations", String((inv.data || []).length)], ["Accounts", String((m.data || []).length)]]} />
      </SpaceBetween>
    </ContentLayout>
  );
}

export function Investigations() {
  const g = useGraph();
  return <Gate g={g}>{(graph) => <InvBody graph={graph} />}</Gate>;
}
function InvBody({ graph }) {
  const notify = useNotify();
  const t = useAsync(() => api.listInvestigations(graph.Arn), [graph.Arn]);
  const [open, setOpen] = useState(false);
  const [arn, setArn] = useState("arn:aws:iam::123456789012:user/");
  const [err, setErr] = useState(null);
  return (
    <>
      <Alert type="info">{NOTE}</Alert>
      <ResourceTable resourceName="Investigations" items={t.data || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="InvestigationId" filterPlaceholder="Search investigations"
        empty={{ title: "No investigations" }}
        columns={[
          { id: "i", header: "Investigation ID", isRowHeader: true, cell: (x) => <Link href={`#/detective/investigations/view?id=${x.InvestigationId}`} onFollow={follow}>{x.InvestigationId}</Link> },
          { id: "e", header: "Entity", cell: (x) => x.EntityArn },
          { id: "s", header: "Severity", cell: (x) => sev(x.Severity) },
          { id: "st", header: "Status", cell: (x) => x.Status },
          { id: "state", header: "State", cell: (x) => x.State },
          { id: "c", header: "Created", cell: (x) => fmtDate(x.CreatedTime) },
        ]}
        actions={<Button variant="primary" onClick={() => { setErr(null); setOpen(true); }}>Run investigation</Button>} />
      <Modal visible={open} onDismiss={() => setOpen(false)} header="Run investigation"
        footer={<Box float="right"><SpaceBetween direction="horizontal" size="xs"><Button variant="link" onClick={() => setOpen(false)}>Cancel</Button>
          <Button variant="primary" onClick={async () => { try { if (/^\d+\.\d+\.\d+\.\d+$/.test(arn)) await api.investigate(graph.Arn, { IpAddress: arn }); else if (/^arn:aws:iam::\d{12}:(user|role)\//.test(arn)) await api.startInvestigation(graph.Arn, arn); else await api.investigate(graph.Arn, { EntityArn: arn }); notify.success("Investigation completed."); setOpen(false); t.reload(); } catch (e) { setErr(e); } }}>Run</Button></SpaceBetween></Box>}>
        <SpaceBetween size="m"><ErrorAlert error={err} />
          <FormField label="IAM user or role ARN, other ARN, or IPv4 address"><Input value={arn} onChange={({ detail }) => setArn(detail.value)} /></FormField></SpaceBetween>
      </Modal>
    </>
  );
}

export function InvestigationDetail() {
  const { query } = useRoute();
  const notify = useNotify();
  const g = useGraph();
  return (
    <Gate g={g}>{(graph) => <InvDetail graph={graph} id={query.id} notify={notify} />}</Gate>
  );
}
function InvDetail({ graph, id, notify }) {
  const i = useAsync(() => api.getInvestigation(graph.Arn, id), [id]);
  const ind = useAsync(() => api.listIndicators(graph.Arn, id), [id]);
  const x = i.data;
  return (
    <ContentLayout header={<Header variant="h1" actions={x && <Button onClick={async () => { await api.setState(graph.Arn, id, x.State === "ACTIVE" ? "ARCHIVED" : "ACTIVE"); notify.success("Updated."); i.reload(); }}>{x.State === "ACTIVE" ? "Archive" : "Reactivate"}</Button>}>Investigation {id}</Header>}>
      <SpaceBetween size="l"><ErrorAlert error={i.error} />
        {x && <KeyValue title="Details" items={[["Entity", x.EntityArn], ["Entity type", x.EntityType], ["Severity", sev(x.Severity)], ["Status", x.Status], ["State", x.State], ["Created", fmtDate(x.CreatedTime)]]} />}
        <ResourceTable resourceName="Indicators" items={ind.data || []} loading={ind.loading} error={ind.error} trackBy={(x) => JSON.stringify(x)} empty={{ title: "No indicators of compromise" }}
          columns={[{ id: "t", header: "Indicator type", isRowHeader: true, cell: (x) => x.IndicatorType }, { id: "a", header: "Related finding / tactic", cell: (x) => x.IndicatorDetail?.RelatedFindingDetail?.Type || (x.IndicatorDetail?.TTPsObservedDetail ? `${x.IndicatorDetail.TTPsObservedDetail.Tactic}: ${x.IndicatorDetail.TTPsObservedDetail.Technique}` : x.IndicatorDetail?.RelatedFindingGroupDetail?.Id) }, { id: "arn", header: "Finding ARN", cell: (x) => x.IndicatorDetail?.RelatedFindingDetail?.Arn }]} />
      </SpaceBetween>
    </ContentLayout>
  );
}

export function FindingGroups() {
  const g = useGraph();
  return <Gate g={g}>{(graph) => <GroupsBody graph={graph} />}</Gate>;
}
function GroupsBody({ graph }) {
  const t = useAsync(() => api.findingGroups(graph.Arn), [graph.Arn]);
  return (
    <>
      <Alert type="info">Finding groups (a Vyomi extension): the rule-engine findings grouped by actor, with the fixed MITRE tactic labels. Not an AWS API.</Alert>
      <ResourceTable resourceName="Finding groups" items={t.data || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="GroupId" empty={{ title: "No findings" }}
        columns={[{ id: "a", header: "Actor", isRowHeader: true, cell: (x) => x.Actor }, { id: "s", header: "Severity", cell: (x) => sev(x.Severity) }, { id: "n", header: "Findings", cell: (x) => x.FindingCount },
          { id: "t", header: "Tactics", cell: (x) => x.Tactics.join(", ") }, { id: "l", header: "Last seen", cell: (x) => fmtDate(x.LastSeen) }]} />
    </>
  );
}

export function Members() {
  const g = useGraph();
  return <Gate g={g}>{(graph) => <MembersBody graph={graph} />}</Gate>;
}
function MembersBody({ graph }) {
  const notify = useNotify();
  const t = useAsync(() => api.listMembers(graph.Arn), [graph.Arn]);
  const [sel, setSel] = useState([]);
  const [open, setOpen] = useState(false);
  const [f, setF] = useState({ id: "", email: "" });
  const [err, setErr] = useState(null);
  return (
    <>
      <ResourceTable resourceName="Accounts" items={t.data || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="AccountId" selectionType="single" selectedItems={sel} onSelectionChange={setSel}
        empty={{ title: "No accounts" }} description="Invited accounts stay Invited: the simulator has no second account to accept."
        columns={[{ id: "a", header: "Account ID", isRowHeader: true, cell: (m) => m.AccountId }, { id: "e", header: "Email", cell: (m) => m.EmailAddress }, { id: "s", header: "Status", cell: (m) => m.Status }, { id: "u", header: "Updated", cell: (m) => fmtDate(m.UpdatedTime) }]}
        actions={<SpaceBetween direction="horizontal" size="xs"><Button disabled={!sel.length || sel[0].AccountId === "123456789012"} onClick={async () => { await api.deleteMembers(graph.Arn, [sel[0].AccountId]); notify.success("Removed."); setSel([]); t.reload(); }}>Remove</Button>
          <Button variant="primary" onClick={() => { setErr(null); setOpen(true); }}>Add accounts</Button></SpaceBetween>} />
      <Modal visible={open} onDismiss={() => setOpen(false)} header="Add account"
        footer={<Box float="right"><SpaceBetween direction="horizontal" size="xs"><Button variant="link" onClick={() => setOpen(false)}>Cancel</Button>
          <Button variant="primary" onClick={async () => { try { const r = await api.createMembers(graph.Arn, [{ AccountId: f.id, EmailAddress: f.email }]);
            if (r.UnprocessedAccounts?.length) throw new Error(r.UnprocessedAccounts[0].Reason); notify.success("Invited."); setOpen(false); t.reload(); } catch (e) { setErr(e); } }}>Send invitation</Button></SpaceBetween></Box>}>
        <SpaceBetween size="m"><ErrorAlert error={err} />
          <FormField label="Account ID"><Input value={f.id} onChange={({ detail }) => setF({ ...f, id: detail.value })} /></FormField>
          <FormField label="Email address"><Input value={f.email} onChange={({ detail }) => setF({ ...f, email: detail.value })} /></FormField></SpaceBetween>
      </Modal>
    </>
  );
}
