/* AWS Shield console: Overview (Standard is implicit; Advanced subscription), Protected resources (CreateProtection / ListProtections / DeleteProtection),
 * Events (attack list). Every control is a real Shield API call against core/shield_core.py. No traffic is mitigated and no attack is ever detected. */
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
import SpaceBetween from "@cloudscape-design/components/space-between";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import ResourceTable from "../../kit/ResourceTable.jsx";
import DeleteModal from "../../kit/DeleteModal.jsx";
import { ErrorAlert, fmtDate, KeyValue } from "../../kit/common.jsx";
import { useAsync } from "../../../common/useAsync.js";
import { useNotify } from "../../../common/notify.jsx";
import * as api from "./api.js";

const when = (t) => (t ? fmtDate(new Date(t * 1000).toISOString()) : "-");

export function Overview() {
  const notify = useNotify();
  const s = useAsync(() => api.subscription(), []);
  const [confirm, setConfirm] = useState(false);
  const sub = s.data;
  return (
    <ContentLayout header={<Header variant="h1" description="Managed DDoS protection">AWS Shield</Header>}>
      <SpaceBetween size="l">
        <ErrorAlert error={s.error} />
        <Container header={<Header variant="h2">AWS Shield Standard</Header>}><StatusIndicator type="success">Active - automatic, at no additional cost, for every AWS account</StatusIndicator></Container>
        {sub ? <>
          <KeyValue title="AWS Shield Advanced subscription" columns={3} actions={<Button onClick={async () => { try { await api.setAutoRenew(sub.AutoRenew === "ENABLED" ? "DISABLED" : "ENABLED"); notify.success("Updated auto-renew."); s.reload(); } catch (e) { notify.error(e.message); } }}>{sub.AutoRenew === "ENABLED" ? "Disable auto-renew" : "Enable auto-renew"}</Button>}
            items={[["Status", <StatusIndicator type="success">Subscribed</StatusIndicator>], ["Start", when(sub.StartTime)], ["End", when(sub.EndTime)], ["Commitment", `${Math.round(sub.TimeCommitmentInSeconds / 86400)} days`],
              ["Auto-renew", sub.AutoRenew === "ENABLED" ? "Enabled" : "Disabled"], ["Proactive engagement", sub.ProactiveEngagementStatus]]} />
        </> : <Container header={<Header variant="h2" actions={<Button variant="primary" onClick={() => setConfirm(true)}>Subscribe to Shield Advanced</Button>}>AWS Shield Advanced</Header>}>
          <Box>Shield Advanced adds protections for specific resources, protection groups, health-based detection, and DDoS response team access. Subscribing here starts a 1-year commitment in the simulator; nothing is billed.</Box>
        </Container>}
        <Alert type="info">Vyomi simulates the Shield API and its state. It does not mitigate traffic or detect attacks, so the Events list is always empty.</Alert>
      </SpaceBetween>
      <Modal visible={confirm} onDismiss={() => setConfirm(false)} header="Subscribe to Shield Advanced"
        footer={<Box float="right"><SpaceBetween direction="horizontal" size="xs"><Button variant="link" onClick={() => setConfirm(false)}>Cancel</Button>
          <Button variant="primary" onClick={async () => { try { await api.subscribe(); notify.success("Subscribed to Shield Advanced."); setConfirm(false); s.reload(); } catch (e) { notify.error(e.message); } }}>Subscribe</Button></SpaceBetween></Box>}>
        Shield Advanced has a 1-year subscription commitment with auto-renew. The simulator does not charge for it.
      </Modal>
    </ContentLayout>
  );
}

export function ProtectedResources() {
  const notify = useNotify();
  const t = useAsync(() => api.listProtections(), []);
  const [sel, setSel] = useState([]);
  const [dlg, setDlg] = useState(false);
  const [del, setDel] = useState(false);
  const [f, setF] = useState({ name: "", arn: "" });
  const [err, setErr] = useState(null);
  return (
    <>
      <ResourceTable resourceName="Protected resources" items={t.data || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="Id" selectionType="single" selectedItems={sel} onSelectionChange={setSel}
        filterPlaceholder="Find protected resources" empty={{ title: "No protected resources", description: "Subscribe to Shield Advanced, then protect a CloudFront distribution, load balancer, Elastic IP, Global Accelerator accelerator or Route 53 hosted zone." }}
        columns={[{ id: "n", header: "Name", isRowHeader: true, sortingField: "Name", cell: (p) => p.Name }, { id: "r", header: "Resource ARN", cell: (p) => p.ResourceArn },
          { id: "h", header: "Health check", cell: (p) => (p.HealthCheckIds || []).join(", ") || "-" }, { id: "i", header: "Protection ID", cell: (p) => p.Id }]}
        actions={<SpaceBetween direction="horizontal" size="xs"><Button disabled={!sel.length} onClick={() => setDel(true)}>Delete</Button><Button variant="primary" onClick={() => { setErr(null); setDlg(true); }}>Add protection</Button></SpaceBetween>} />
      <Modal visible={dlg} onDismiss={() => setDlg(false)} header="Add protection"
        footer={<Box float="right"><SpaceBetween direction="horizontal" size="xs"><Button variant="link" onClick={() => setDlg(false)}>Cancel</Button>
          <Button variant="primary" onClick={async () => { try { setErr(null); await api.createProtection(f.name, f.arn); notify.success("Added protection."); setDlg(false); setF({ name: "", arn: "" }); t.reload(); } catch (e) { setErr(e); } }}>Add protection</Button></SpaceBetween></Box>}>
        <SpaceBetween size="m"><ErrorAlert error={err} />
          <FormField label="Protection name"><Input ariaLabel="Protection name" value={f.name} onChange={({ detail }) => setF({ ...f, name: detail.value })} /></FormField>
          <FormField label="Resource ARN" description="CloudFront distribution, Route 53 hosted zone, Elastic IP allocation, classic or application load balancer, or Global Accelerator accelerator."><Input ariaLabel="Resource ARN" value={f.arn} placeholder="arn:aws:cloudfront::123456789012:distribution/E1ABCDEF" onChange={({ detail }) => setF({ ...f, arn: detail.value })} /></FormField>
        </SpaceBetween>
      </Modal>
      <DeleteModal visible={del} onDismiss={() => setDel(false)} resourceType="protection" names={sel.map((p) => p.Name)}
        onConfirm={async () => { await api.deleteProtection(sel[0].Id); notify.success("Deleted protection."); setSel([]); t.reload(); }} />
    </>
  );
}

export function Attacks() {
  const t = useAsync(() => api.listAttacks(), []);
  return (
    <ResourceTable resourceName="Events" items={t.data || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="AttackId"
      empty={{ title: "No events", description: "Vyomi does not detect DDoS events: there is no traffic to attack." }}
      columns={[{ id: "i", header: "Event ID", isRowHeader: true, cell: (a) => a.AttackId }, { id: "r", header: "Resource", cell: (a) => a.ResourceArn }, { id: "s", header: "Start", cell: (a) => when((a.StartTime || 0) / 1000) }]} />
  );
}
