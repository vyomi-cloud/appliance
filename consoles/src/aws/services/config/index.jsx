/* AWS Config: rules with live compliance, resources in scope, conformance packs (built-in templates) and the recorder/delivery
 * channel over the native JSON 1.1 wire (core/aws_config_core.py, signing name `config`). Evaluation is Vyomi's own deterministic
 * rule engine over the simulated resources; custom rules are stored but never evaluated (see core/capabilities/aws/config.json). */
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
import Modal from "@cloudscape-design/components/modal";
import Select from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import ResourceTable from "../../kit/ResourceTable.jsx";
import { ErrorAlert } from "../../kit/common.jsx";
import { useAsync } from "../../../common/useAsync.js";
import { useNotify } from "../../../common/notify.jsx";
import { awsJson } from "../../../common/wire.js";

const C = (op, p) => awsJson("config", `StarlingDoveService.${op}`, p || {}, { version: "1.1" });
const Verdict = ({ t }) => (
  <StatusIndicator type={t === "COMPLIANT" ? "success" : t === "NON_COMPLIANT" ? "error" : "pending"}>{t === "INSUFFICIENT_DATA" ? "No data / not evaluated" : t.replace("_", "-").toLowerCase()}</StatusIndicator>);
const ruleKind = (r) => (r.Source.Owner === "AWS" ? r.Source.SourceIdentifier : `${r.Source.Owner} (not evaluated)`);

async function loadRules() {
  const [rules, comp] = await Promise.all([C("DescribeConfigRules").then((r) => r.ConfigRules || []), C("DescribeComplianceByConfigRule").then((r) => r.ComplianceByConfigRules || [])]);
  const by = Object.fromEntries(comp.map((c) => [c.ConfigRuleName, c.Compliance.ComplianceType]));
  return rules.map((r) => ({ ...r, compliance: by[r.ConfigRuleName] || "INSUFFICIENT_DATA" }));
}

function Dashboard() {
  const s = useAsync(async () => {
    const [rules, rec, packs] = await Promise.all([loadRules(), C("DescribeConfigurationRecorderStatus").catch(() => ({ ConfigurationRecordersStatus: [] })), C("DescribeConformancePacks")]);
    return { rules, rec: rec.ConfigurationRecordersStatus[0], packs: packs.ConformancePackDetails || [] };
  }, []);
  const d = s.data;
  const n = (t) => (d ? d.rules.filter((r) => r.compliance === t).length : "-");
  return (
    <ContentLayout header={<Header variant="h1" description="Vyomi evaluates a fixed set of managed rules over the simulated resources. No configuration history is recorded.">AWS Config</Header>}>
      <SpaceBetween size="l"><ErrorAlert error={s.error} />
        <Container header={<Header variant="h2">Rule compliance</Header>}>
          <ColumnLayout columns={4} variant="text-grid">
            <div><Box variant="awsui-key-label">Non-compliant rules</Box><Box variant="awsui-value-large" data-testid="cfg-nc">{n("NON_COMPLIANT")}</Box></div>
            <div><Box variant="awsui-key-label">Compliant rules</Box><Box variant="awsui-value-large" data-testid="cfg-c">{n("COMPLIANT")}</Box></div>
            <div><Box variant="awsui-key-label">No data</Box><Box variant="awsui-value-large">{n("INSUFFICIENT_DATA")}</Box></div>
            <div><Box variant="awsui-key-label">Conformance packs</Box><Box variant="awsui-value-large">{d ? d.packs.length : "-"}</Box></div>
          </ColumnLayout>
        </Container>
        <Container header={<Header variant="h2">Recorder</Header>}>
          {d?.rec ? <StatusIndicator type={d.rec.recording ? "success" : "stopped"}>{d.rec.recording ? "Recording" : "Stopped"} ({d.rec.name})</StatusIndicator> : <Box>No configuration recorder. Rules evaluate regardless; the recorder only holds settings.</Box>}
          <Box margin={{ top: "s" }}><a href="#/config/rules">Go to rules</a></Box>
        </Container>
      </SpaceBetween>
    </ContentLayout>);
}

function AddRule({ visible, onDismiss, onDone }) {
  const notify = useNotify();
  const ids = useAsync(() => C("VyomiListManagedRules").then((r) => r.ManagedRules || []), []);
  const [name, setName] = useState("");
  const [ident, setIdent] = useState(null);
  const opts = (ids.data || []).map((m) => ({ label: m.SourceIdentifier, value: m.SourceIdentifier, description: m.ResourceType }));
  return (
    <Modal visible={visible} onDismiss={onDismiss} header="Add managed rule"
      footer={<Box float="right"><SpaceBetween direction="horizontal" size="xs"><Button onClick={onDismiss}>Cancel</Button>
        <Button variant="primary" disabled={!name || !ident} onClick={async () => { try { await C("PutConfigRule", { ConfigRule: { ConfigRuleName: name, Source: { Owner: "AWS", SourceIdentifier: ident.value } } }); notify.success(`Rule ${name} added.`); onDone(); } catch (e) { notify.error(e); } }}>Add rule</Button></SpaceBetween></Box>}>
      <SpaceBetween size="m">
        <FormField label="Rule name"><Input value={name} onChange={({ detail }) => setName(detail.value)} placeholder="s3-bucket-public-read-prohibited" /></FormField>
        <FormField label="Managed rule" description="Only rules Vyomi can evaluate are listed."><Select selectedOption={ident} onChange={({ detail }) => setIdent(detail.selectedOption)} options={opts} placeholder="Choose a managed rule" /></FormField>
      </SpaceBetween>
    </Modal>);
}

function Rules() {
  const notify = useNotify();
  const t = useAsync(loadRules, []);
  const [sel, setSel] = useState([]);
  const [add, setAdd] = useState(false);
  const [open, setOpen] = useState(null);
  const det = useAsync(() => (open ? C("GetComplianceDetailsByConfigRule", { ConfigRuleName: open }).then((r) => r.EvaluationResults || []) : Promise.resolve([])), [open]);
  return (
    <SpaceBetween size="l">
      <ResourceTable resourceName="Rules" items={t.data || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="ConfigRuleName" selectionType="single" selectedItems={sel} onSelectionChange={setSel} filterPlaceholder="Filter rules"
        empty={{ title: "No rules", subtitle: "Add a managed rule or deploy a conformance pack." }}
        columns={[{ id: "n", header: "Name", isRowHeader: true, sortingField: "ConfigRuleName", cell: (r) => <Button variant="link" onClick={() => setOpen(r.ConfigRuleName)}>{r.ConfigRuleName}</Button> },
          { id: "c", header: "Compliance", cell: (r) => <Verdict t={r.compliance} /> }, { id: "k", header: "Rule", cell: ruleKind },
          { id: "p", header: "Created by", cell: (r) => r.CreatedBy || "you" }]}
        actions={<SpaceBetween direction="horizontal" size="xs">
          <Button disabled={!sel.length} onClick={async () => { try { await C("StartConfigRulesEvaluation", { ConfigRuleNames: [sel[0].ConfigRuleName] }); notify.success("Evaluation re-run."); t.reload(); } catch (e) { notify.error(e); } }}>Re-evaluate</Button>
          <Button disabled={!sel.length || !!sel[0]?.CreatedBy} onClick={async () => { try { await C("DeleteConfigRule", { ConfigRuleName: sel[0].ConfigRuleName }); setSel([]); notify.success("Rule deleted."); t.reload(); } catch (e) { notify.error(e); } }}>Delete</Button>
          <Button variant="primary" onClick={() => setAdd(true)}>Add rule</Button></SpaceBetween>} />
      <AddRule visible={add} onDismiss={() => setAdd(false)} onDone={() => { setAdd(false); t.reload(); }} />
      <Modal visible={!!open} size="large" onDismiss={() => setOpen(null)} header={open || ""} footer={<Box float="right"><Button onClick={() => setOpen(null)}>Close</Button></Box>}>
        <ResourceTable resourceName="Resources in scope" variant="embedded" items={det.data || []} loading={det.loading} error={det.error} trackBy="ResultToken" empty={{ title: "No resources evaluated" }}
          columns={[{ id: "t", header: "Resource type", cell: (e) => e.EvaluationResultIdentifier.EvaluationResultQualifier.ResourceType },
            { id: "i", header: "Resource ID", isRowHeader: true, cell: (e) => e.EvaluationResultIdentifier.EvaluationResultQualifier.ResourceId },
            { id: "c", header: "Compliance", cell: (e) => <Verdict t={e.ComplianceType} /> }, { id: "a", header: "Annotation", cell: (e) => e.Annotation || "-" }]} />
      </Modal>
    </SpaceBetween>);
}

function Resources() {
  const t = useAsync(() => C("DescribeComplianceByResource").then((r) => r.ComplianceByResources || []), []);
  return (
    <ResourceTable resourceName="Resources" items={t.data || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="ResourceId" filterPlaceholder="Filter resources" empty={{ title: "No evaluated resources" }}
      columns={[{ id: "i", header: "Resource ID", isRowHeader: true, cell: (r) => r.ResourceId }, { id: "t", header: "Resource type", cell: (r) => r.ResourceType },
        { id: "c", header: "Compliance", cell: (r) => <Verdict t={r.Compliance.ComplianceType} /> }]} />);
}

function DeployPack({ visible, onDismiss, onDone }) {
  const notify = useNotify();
  const tpl = useAsync(() => C("VyomiListConformancePackTemplates").then((r) => r.Templates || []), []);
  const [name, setName] = useState("");
  const [pick, setPick] = useState(null);
  return (
    <Modal visible={visible} onDismiss={onDismiss} header="Deploy conformance pack"
      footer={<Box float="right"><SpaceBetween direction="horizontal" size="xs"><Button onClick={onDismiss}>Cancel</Button>
        <Button variant="primary" disabled={!name || !pick} onClick={async () => { try { const b = await C("VyomiGetConformancePackTemplate", { Name: pick.value }); await C("PutConformancePack", { ConformancePackName: name, TemplateBody: b.TemplateBody }); notify.success(`Pack ${name} deployed.`); onDone(); } catch (e) { notify.error(e); } }}>Deploy</Button></SpaceBetween></Box>}>
      <SpaceBetween size="m">
        <Alert>Built-in templates cover the rules Vyomi evaluates; they are not AWS's certified packs. Your own template (PutConformancePack with TemplateBody) works through the CLI/SDK.</Alert>
        <FormField label="Template"><Select selectedOption={pick} onChange={({ detail }) => { setPick(detail.selectedOption); if (!name) setName(detail.selectedOption.value); }} options={(tpl.data || []).map((x) => ({ label: x.Name, value: x.Name, description: `${x.RuleCount} rules` }))} placeholder="Choose a template" /></FormField>
        <FormField label="Conformance pack name"><Input value={name} onChange={({ detail }) => setName(detail.value)} /></FormField>
      </SpaceBetween>
    </Modal>);
}

function Packs() {
  const notify = useNotify();
  const t = useAsync(async () => {
    const packs = await C("DescribeConformancePacks").then((r) => r.ConformancePackDetails || []);
    const names = packs.map((p) => p.ConformancePackName);
    const sum = names.length ? await C("GetConformancePackComplianceSummary", { ConformancePackNames: names }).then((x) => x.ConformancePackComplianceSummaryList) : [];
    const by = Object.fromEntries(sum.map((s) => [s.ConformancePackName, s.ConformancePackComplianceStatus]));
    return packs.map((p) => ({ ...p, status: by[p.ConformancePackName] || "INSUFFICIENT_DATA" }));
  }, []);
  const [sel, setSel] = useState([]);
  const [dep, setDep] = useState(false);
  const [open, setOpen] = useState(null);
  const det = useAsync(() => (open ? C("DescribeConformancePackCompliance", { ConformancePackName: open }).then((r) => r.ConformancePackRuleComplianceList || []) : Promise.resolve([])), [open]);
  return (
    <SpaceBetween size="l">
      <ResourceTable resourceName="Conformance packs" items={t.data || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="ConformancePackName" selectionType="single" selectedItems={sel} onSelectionChange={setSel}
        empty={{ title: "No conformance packs", subtitle: "Deploy a built-in template." }}
        columns={[{ id: "n", header: "Name", isRowHeader: true, cell: (p) => <Button variant="link" onClick={() => setOpen(p.ConformancePackName)}>{p.ConformancePackName}</Button> },
          { id: "c", header: "Compliance", cell: (p) => <Verdict t={p.status} /> }, { id: "a", header: "ARN", cell: (p) => p.ConformancePackArn }]}
        actions={<SpaceBetween direction="horizontal" size="xs">
          <Button disabled={!sel.length} onClick={async () => { try { await C("DeleteConformancePack", { ConformancePackName: sel[0].ConformancePackName }); setSel([]); notify.success("Pack deleted."); t.reload(); } catch (e) { notify.error(e); } }}>Delete</Button>
          <Button variant="primary" onClick={() => setDep(true)}>Deploy conformance pack</Button></SpaceBetween>} />
      <DeployPack visible={dep} onDismiss={() => setDep(false)} onDone={() => { setDep(false); t.reload(); }} />
      <Modal visible={!!open} size="large" onDismiss={() => setOpen(null)} header={open || ""} footer={<Box float="right"><Button onClick={() => setOpen(null)}>Close</Button></Box>}>
        <ResourceTable resourceName="Rules in pack" variant="embedded" items={det.data || []} loading={det.loading} error={det.error} trackBy="ConfigRuleName" empty={{ title: "No rules" }}
          columns={[{ id: "n", header: "Rule", isRowHeader: true, cell: (r) => r.ConfigRuleName }, { id: "c", header: "Compliance", cell: (r) => <Verdict t={r.ComplianceType} /> }]} />
      </Modal>
    </SpaceBetween>);
}

const root = { text: "AWS Config", href: "#/config" };
export default {
  nav: [{ type: "link", text: "Dashboard", href: "#/config" }, { type: "link", text: "Rules", href: "#/config/rules" }, { type: "link", text: "Resources", href: "#/config/resources" },
    { type: "link", text: "Conformance packs", href: "#/config/packs" }],
  routes: [
    { pattern: "/config", component: Dashboard, crumbs: () => [root] },
    { pattern: "/config/rules", component: Rules, crumbs: () => [root, { text: "Rules", href: "#/config/rules" }] },
    { pattern: "/config/resources", component: Resources, crumbs: () => [root, { text: "Resources", href: "#/config/resources" }] },
    { pattern: "/config/packs", component: Packs, crumbs: () => [root, { text: "Conformance packs", href: "#/config/packs" }] },
  ],
};
