/* AWS Config: rules with live compliance and remediation, resources in scope, resource history, advanced queries (SQL subset), aggregators,
 * conformance packs (built-in Vyomi subsets, template parameters) and the recorder/delivery channel over the native JSON 1.1 wire
 * (core/aws_config_*_core.py, signing name `config`). Evaluation is Vyomi's own deterministic rule engine over the simulated resources;
 * custom rules are stored but never evaluated; aggregators/organization rules see one account (core/capabilities/aws/config.json). */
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
import Textarea from "@cloudscape-design/components/textarea";
import Toggle from "@cloudscape-design/components/toggle";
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
    <ContentLayout header={<Header variant="h1" description="Vyomi evaluates its managed rules over the simulated resources. History is captured while the recorder is recording.">AWS Config</Header>}>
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
          {d?.rec ? <StatusIndicator type={d.rec.recording ? "success" : "stopped"}>{d.rec.recording ? "Recording" : "Stopped"} ({d.rec.name})</StatusIndicator> : <Box>No configuration recorder. Rules evaluate regardless; resource history needs a recorder that is recording.</Box>}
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
  const [params, setParams] = useState("");
  const opts = (ids.data || []).map((m) => ({ label: m.SourceIdentifier, value: m.SourceIdentifier, description: `${m.ResourceType}${m.Parameters?.length ? " | parameters: " + m.Parameters.join(", ") : ""}`, tags: m.Note ? [m.Note] : [] }));
  return (
    <Modal visible={visible} onDismiss={onDismiss} header="Add managed rule"
      footer={<Box float="right"><SpaceBetween direction="horizontal" size="xs"><Button onClick={onDismiss}>Cancel</Button>
        <Button variant="primary" disabled={!name || !ident} onClick={async () => { try { await C("PutConfigRule", { ConfigRule: { ConfigRuleName: name, Source: { Owner: "AWS", SourceIdentifier: ident.value }, ...(params.trim() ? { InputParameters: params.trim() } : {}) } }); notify.success(`Rule ${name} added.`); onDone(); } catch (e) { notify.error(e); } }}>Add rule</Button></SpaceBetween></Box>}>
      <SpaceBetween size="m">
        <FormField label="Rule name"><Input value={name} onChange={({ detail }) => setName(detail.value)} placeholder="s3-bucket-public-read-prohibited" /></FormField>
        <FormField label="Managed rule" description="Only rules Vyomi can evaluate are listed."><Select selectedOption={ident} onChange={({ detail }) => setIdent(detail.selectedOption)} options={opts} placeholder="Choose a managed rule" filteringType="auto" /></FormField>
        <FormField label="Input parameters (JSON, optional)" description="For example {&quot;maxAccessKeyAge&quot;: &quot;60&quot;}. Parameter names are listed under each rule."><Input value={params} onChange={({ detail }) => setParams(detail.value)} placeholder='{"maxAccessKeyAge": "60"}' /></FormField>
      </SpaceBetween>
    </Modal>);
}

const DOCS = [{ label: "AWS-ConfigureS3BucketVersioning", value: "AWS-ConfigureS3BucketVersioning", param: "BucketName", extra: { VersioningState: { StaticValue: { Values: ["Enabled"] } } } },
  { label: "AWS-EnableS3BucketEncryption", value: "AWS-EnableS3BucketEncryption", param: "BucketName", extra: { SSEAlgorithm: { StaticValue: { Values: ["AES256"] } } } },
  { label: "AWS-DisablePublicAccessForSecurityGroup", value: "AWS-DisablePublicAccessForSecurityGroup", param: "GroupId", extra: {} }];

function Remediation({ rule, results, onChanged }) {
  const notify = useNotify();
  const rem = useAsync(() => C("DescribeRemediationConfigurations", { ConfigRuleNames: [rule] }).then((r) => r.RemediationConfigurations?.[0] || null), [rule]);
  const ex = useAsync(() => C("DescribeRemediationExecutionStatus", { ConfigRuleName: rule }).then((r) => r.RemediationExecutionStatuses || []), [rule]);
  const [doc, setDoc] = useState(null);
  const [auto, setAuto] = useState(false);
  const bad = (results || []).filter((e) => e.ComplianceType === "NON_COMPLIANT");
  const save = async () => {
    try {
      const d = DOCS.find((x) => x.value === doc.value);
      const r = await C("PutRemediationConfigurations", { RemediationConfigurations: [{ ConfigRuleName: rule, TargetType: "SSM_DOCUMENT", TargetId: d.value, Parameters: { [d.param]: { ResourceValue: { Value: "RESOURCE_ID" } }, ...d.extra }, Automatic: auto, ...(auto ? { MaximumAutomaticAttempts: 3, RetryAttemptSeconds: 60 } : {}) }] });
      if (r.FailedBatches?.length) throw new Error(r.FailedBatches[0].FailureMessage);
      notify.success("Remediation saved."); rem.reload();
    } catch (e) { notify.error(e); }
  };
  const run = async () => {
    try {
      const r = await C("StartRemediationExecution", { ConfigRuleName: rule, ResourceKeys: bad.map((e) => ({ resourceType: e.EvaluationResultIdentifier.EvaluationResultQualifier.ResourceType, resourceId: e.EvaluationResultIdentifier.EvaluationResultQualifier.ResourceId })) });
      r.FailedItems?.length ? notify.error(r.FailureMessage) : notify.success("Remediation executed."); ex.reload(); onChanged();
    } catch (e) { notify.error(e); }
  };
  return (
    <Container header={<Header variant="h3" description="Runs a Vyomi-implemented Automation document against the simulated resource.">Remediation</Header>}>
      <SpaceBetween size="s">
        {rem.data ? <Box>Configured: {rem.data.TargetId}{rem.data.Automatic ? " (automatic)" : " (manual)"}</Box> : <Box>No remediation configured.</Box>}
        <SpaceBetween direction="horizontal" size="xs">
          <Select selectedOption={doc} onChange={({ detail }) => setDoc(detail.selectedOption)} options={DOCS} placeholder="Choose a document" />
          <Toggle checked={auto} onChange={({ detail }) => setAuto(detail.checked)}>Automatic</Toggle>
          <Button disabled={!doc} onClick={save}>Save remediation</Button>
          <Button variant="primary" disabled={!rem.data || !bad.length} onClick={run}>Remediate {bad.length} non-compliant</Button>
        </SpaceBetween>
        {(ex.data || []).slice(0, 5).map((e, i) => <StatusIndicator key={i} type={e.State === "SUCCEEDED" ? "success" : "error"}>{e.ResourceKey.resourceId}: {e.State}{e.StepDetails?.[0]?.ErrorMessage ? ` (${e.StepDetails[0].ErrorMessage})` : ""}</StatusIndicator>)}
      </SpaceBetween>
    </Container>);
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
        <SpaceBetween size="m">
        {open && !String(open).includes("-conformance-pack-") ? <Remediation rule={open} results={det.data} onChanged={() => { det.reload(); t.reload(); }} /> : null}
        <ResourceTable resourceName="Resources in scope" variant="embedded" items={det.data || []} loading={det.loading} error={det.error} trackBy="ResultToken" empty={{ title: "No resources evaluated" }}
          columns={[{ id: "t", header: "Resource type", cell: (e) => e.EvaluationResultIdentifier.EvaluationResultQualifier.ResourceType },
            { id: "i", header: "Resource ID", isRowHeader: true, cell: (e) => e.EvaluationResultIdentifier.EvaluationResultQualifier.ResourceId },
            { id: "c", header: "Compliance", cell: (e) => <Verdict t={e.ComplianceType} /> }, { id: "a", header: "Annotation", cell: (e) => e.Annotation || "-" }]} />
        </SpaceBetween>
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
  const [vals, setVals] = useState({});
  const tparams = (tpl.data || []).find((x) => x.Name === pick?.value)?.Parameters || [];
  return (
    <Modal visible={visible} onDismiss={onDismiss} header="Deploy conformance pack"
      footer={<Box float="right"><SpaceBetween direction="horizontal" size="xs"><Button onClick={onDismiss}>Cancel</Button>
        <Button variant="primary" disabled={!name || !pick} onClick={async () => { try { const b = await C("VyomiGetConformancePackTemplate", { Name: pick.value }); await C("PutConformancePack", { ConformancePackName: name, TemplateBody: b.TemplateBody, ConformancePackInputParameters: tparams.filter((p) => vals[p.Name] !== undefined && vals[p.Name] !== "").map((p) => ({ ParameterName: p.Name, ParameterValue: String(vals[p.Name]) })) }); notify.success(`Pack ${name} deployed.`); onDone(); } catch (e) { notify.error(e); } }}>Deploy</Button></SpaceBetween></Box>}>
      <SpaceBetween size="m">
        <Alert>Built-in templates are Vyomi-written subsets of the rules Vyomi evaluates; they are not AWS's sample packs or certified CIS / PCI DSS / NIST packs. Your own template (PutConformancePack with TemplateBody, Parameters and intrinsic functions) works through the CLI/SDK.</Alert>
        <FormField label="Template"><Select selectedOption={pick} onChange={({ detail }) => { setPick(detail.selectedOption); if (!name) setName(detail.selectedOption.value); }} options={(tpl.data || []).map((x) => ({ label: x.Name, value: x.Name, description: `${x.RuleCount} rules` }))} placeholder="Choose a template" /></FormField>
        <FormField label="Conformance pack name"><Input value={name} onChange={({ detail }) => setName(detail.value)} /></FormField>
        {tparams.map((p) => (
          <FormField key={p.Name} label={p.Name} description={p.AllowedValues ? `One of: ${p.AllowedValues.join(", ")}` : p.Description || p.Type}>
            <Input value={vals[p.Name] ?? String(p.Default ?? "")} onChange={({ detail }) => setVals({ ...vals, [p.Name]: detail.value })} /></FormField>))}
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

const RTYPES = ["AWS::S3::Bucket", "AWS::IAM::User", "AWS::IAM::Policy", "AWS::EC2::SecurityGroup", "AWS::EC2::Instance", "AWS::EC2::Volume", "AWS::EC2::VPC", "AWS::RDS::DBInstance",
  "AWS::KMS::Key", "AWS::CloudTrail::Trail", "AWS::Lambda::Function", "AWS::SNS::Topic", "AWS::SQS::Queue", "AWS::ElasticLoadBalancingV2::LoadBalancer"].map((x) => ({ label: x, value: x }));

function History() {
  const [type, setType] = useState(RTYPES[0]);
  const [rid, setRid] = useState(null);
  const ids = useAsync(() => C("ListDiscoveredResources", { resourceType: type.value }).then((r) => (r.resourceIdentifiers || []).map((x) => ({ label: x.resourceId, value: x.resourceId }))), [type]);
  const h = useAsync(() => (rid ? C("GetResourceConfigHistory", { resourceType: type.value, resourceId: rid.value }).then((r) => r.configurationItems || []) : Promise.resolve([])), [type, rid]);
  return (
    <SpaceBetween size="l">
      <Alert>History is captured while a configuration recorder is recording, each time a Config call observes a change. Start a recorder first (Recorder is managed with the CLI/SDK).</Alert>
      <Container header={<Header variant="h2">Resource</Header>}>
        <SpaceBetween direction="horizontal" size="xs">
          <Select selectedOption={type} onChange={({ detail }) => { setType(detail.selectedOption); setRid(null); }} options={RTYPES} />
          <Select selectedOption={rid} onChange={({ detail }) => setRid(detail.selectedOption)} options={ids.data || []} placeholder="Choose a resource" statusType={ids.loading ? "loading" : "finished"} />
        </SpaceBetween>
      </Container>
      <ResourceTable resourceName="Configuration items" items={h.data || []} loading={h.loading} error={h.error} onRefresh={h.reload} trackBy="configurationStateId" empty={{ title: rid ? "No history for this resource" : "Choose a resource" }}
        columns={[{ id: "t", header: "Captured", isRowHeader: true, cell: (c) => new Date(c.configurationItemCaptureTime * 1000).toLocaleString() }, { id: "s", header: "Status", cell: (c) => c.configurationItemStatus },
          { id: "c", header: "Configuration", cell: (c) => <code>{c.configuration.length > 140 ? c.configuration.slice(0, 140) + "..." : c.configuration}</code> }]} />
    </SpaceBetween>);
}

function Query() {
  const notify = useNotify();
  const [sql, setSql] = useState("SELECT resourceId, resourceType, configuration.versioning WHERE resourceType = 'AWS::S3::Bucket'");
  const [out, setOut] = useState(null);
  const run = async () => { try { const r = await C("SelectResourceConfig", { Expression: sql, Limit: 100 }); setOut(r.Results.map((x, i) => ({ i, ...JSON.parse(x) }))); } catch (e) { setOut(null); notify.error(e); } };
  return (
    <SpaceBetween size="l">
      <Container header={<Header variant="h2" description="SQL subset: SELECT / WHERE (= != < > IN LIKE BETWEEN AND OR NOT) / GROUP BY / ORDER BY / LIMIT, COUNT SUM AVG MIN MAX. No JOIN or sub-selects.">Advanced query</Header>}>
        <SpaceBetween size="s"><Textarea value={sql} rows={4} onChange={({ detail }) => setSql(detail.value)} /><Button variant="primary" onClick={run}>Run query</Button></SpaceBetween>
      </Container>
      {out ? <Container header={<Header variant="h2" counter={`(${out.length})`}>Results</Header>}>
        <Box><pre style={{ margin: 0, whiteSpace: "pre-wrap" }}>{out.map((r) => JSON.stringify(Object.fromEntries(Object.entries(r).filter(([k]) => k !== "i")))).join("\n")}</pre></Box></Container> : null}
    </SpaceBetween>);
}

function Aggregators() {
  const notify = useNotify();
  const t = useAsync(async () => {
    const aggs = await C("DescribeConfigurationAggregators").then((r) => r.ConfigurationAggregators || []);
    const orgs = await C("DescribeOrganizationConfigRules").then((r) => r.OrganizationConfigRules || []).catch(() => []);
    return { aggs, orgs };
  }, []);
  const [sel, setSel] = useState([]);
  const [add, setAdd] = useState(false);
  const [name, setName] = useState("");
  const [accts, setAccts] = useState("123456789012");
  const cnt = useAsync(() => (sel.length ? C("GetAggregateDiscoveredResourceCounts", { ConfigurationAggregatorName: sel[0].ConfigurationAggregatorName, GroupByKey: "RESOURCE_TYPE" }) : Promise.resolve(null)), [sel]);
  const src = useAsync(() => (sel.length ? C("DescribeConfigurationAggregatorSourcesStatus", { ConfigurationAggregatorName: sel[0].ConfigurationAggregatorName }).then((r) => r.AggregatedSourceStatusList || []) : Promise.resolve([])), [sel]);
  return (
    <SpaceBetween size="l">
      <Alert>Vyomi holds resources for one account (123456789012) in one Region. Other accounts in an aggregator are listed but contribute no data.</Alert>
      <ResourceTable resourceName="Aggregators" items={t.data?.aggs || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="ConfigurationAggregatorName" selectionType="single" selectedItems={sel} onSelectionChange={setSel}
        empty={{ title: "No aggregators", subtitle: "Create an account aggregator." }}
        columns={[{ id: "n", header: "Name", isRowHeader: true, cell: (a) => a.ConfigurationAggregatorName }, { id: "k", header: "Source", cell: (a) => (a.OrganizationAggregationSource ? "Organization" : `Accounts: ${a.AccountAggregationSources[0].AccountIds.join(", ")}`) }]}
        actions={<SpaceBetween direction="horizontal" size="xs">
          <Button disabled={!sel.length} onClick={async () => { try { await C("DeleteConfigurationAggregator", { ConfigurationAggregatorName: sel[0].ConfigurationAggregatorName }); setSel([]); notify.success("Aggregator deleted."); t.reload(); } catch (e) { notify.error(e); } }}>Delete</Button>
          <Button variant="primary" onClick={() => setAdd(true)}>Create aggregator</Button></SpaceBetween>} />
      {sel.length ? <Container header={<Header variant="h2">{sel[0].ConfigurationAggregatorName}</Header>}>
        <ColumnLayout columns={2} variant="text-grid">
          <div><Box variant="awsui-key-label">Aggregated resources</Box><Box variant="awsui-value-large">{cnt.data ? cnt.data.TotalDiscoveredResources : "-"}</Box></div>
          <div><Box variant="awsui-key-label">Sources</Box>{(src.data || []).map((s) => <StatusIndicator key={s.SourceId + s.AwsRegion} type={s.LastUpdateStatus === "SUCCEEDED" ? "success" : "warning"}>{s.SourceId} {s.AwsRegion}{s.LastErrorMessage ? " (no data)" : ""}</StatusIndicator>)}</div>
        </ColumnLayout></Container> : null}
      <ResourceTable resourceName="Organization config rules" items={t.data?.orgs || []} loading={t.loading} trackBy="OrganizationConfigRuleName" empty={{ title: "No organization rules", subtitle: "Needs an organization with trusted access for config-multiaccountsetup.amazonaws.com; manage with the CLI/SDK." }}
        columns={[{ id: "n", header: "Name", isRowHeader: true, cell: (r) => r.OrganizationConfigRuleName }, { id: "a", header: "ARN", cell: (r) => r.OrganizationConfigRuleArn }]} />
      <Modal visible={add} onDismiss={() => setAdd(false)} header="Create aggregator"
        footer={<Box float="right"><SpaceBetween direction="horizontal" size="xs"><Button onClick={() => setAdd(false)}>Cancel</Button>
          <Button variant="primary" disabled={!name} onClick={async () => { try { await C("PutConfigurationAggregator", { ConfigurationAggregatorName: name, AccountAggregationSources: [{ AccountIds: accts.split(",").map((x) => x.trim()).filter(Boolean), AllAwsRegions: true }] }); setAdd(false); setName(""); notify.success("Aggregator created."); t.reload(); } catch (e) { notify.error(e); } }}>Create</Button></SpaceBetween></Box>}>
        <SpaceBetween size="m"><FormField label="Name"><Input value={name} onChange={({ detail }) => setName(detail.value)} /></FormField>
          <FormField label="Account IDs (comma separated)"><Input value={accts} onChange={({ detail }) => setAccts(detail.value)} /></FormField></SpaceBetween>
      </Modal>
    </SpaceBetween>);
}

const root = { text: "AWS Config", href: "#/config" };
export default {
  nav: [{ type: "link", text: "Dashboard", href: "#/config" }, { type: "link", text: "Rules", href: "#/config/rules" }, { type: "link", text: "Resources", href: "#/config/resources" },
    { type: "link", text: "Conformance packs", href: "#/config/packs" }, { type: "link", text: "Resource history", href: "#/config/history" },
    { type: "link", text: "Advanced query", href: "#/config/query" }, { type: "link", text: "Aggregators", href: "#/config/aggregators" }],
  routes: [
    { pattern: "/config", component: Dashboard, crumbs: () => [root] },
    { pattern: "/config/rules", component: Rules, crumbs: () => [root, { text: "Rules", href: "#/config/rules" }] },
    { pattern: "/config/resources", component: Resources, crumbs: () => [root, { text: "Resources", href: "#/config/resources" }] },
    { pattern: "/config/packs", component: Packs, crumbs: () => [root, { text: "Conformance packs", href: "#/config/packs" }] },
    { pattern: "/config/history", component: History, crumbs: () => [root, { text: "Resource history", href: "#/config/history" }] },
    { pattern: "/config/query", component: Query, crumbs: () => [root, { text: "Advanced query", href: "#/config/query" }] },
    { pattern: "/config/aggregators", component: Aggregators, crumbs: () => [root, { text: "Aggregators", href: "#/config/aggregators" }] },
  ],
};
