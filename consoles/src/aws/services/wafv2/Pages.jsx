/* AWS WAF console: Web ACLs (rules, associated resources, logging, Vyomi test-request evaluator, sampled requests), IP sets, Regex pattern sets,
 * Rule groups, AWS managed rule groups, Application integration (API keys). Every control is a real WAFv2 API call against core/waf_core.py
 * (one engine for the appliance and Nano). The AWS managed rule groups are Vyomi signature approximations; CloudWatch metrics are not emitted. */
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
import DeleteModal from "../../kit/DeleteModal.jsx";
import { ErrorAlert, KeyValue } from "../../kit/common.jsx";
import { useAsync } from "../../../common/useAsync.js";
import { useNotify } from "../../../common/notify.jsx";
import { follow, href, navigate } from "../../../common/router.js";
import * as api from "./api.js";

const opt = (o) => ({ label: o.label, value: o.value });
const ScopeSelect = ({ scope, setScope }) => (
  <FormField label="Scope"><Select selectedOption={api.SCOPES.map(opt).find((s) => s.value === scope)} onChange={({ detail }) => setScope(detail.selectedOption.value)} options={api.SCOPES.map(opt)} ariaLabel="Scope" /></FormField>);
const actionOf = (r) => (r.Action ? Object.keys(r.Action)[0] : r.OverrideAction ? `Override: ${Object.keys(r.OverrideAction)[0]}` : "-");
const stmtOf = (r) => Object.keys(r.Statement || {})[0]?.replace("Statement", "") || "-";
const Approx = () => <Alert type="info">Vyomi evaluates web ACL rules in process. The AWS managed rule groups are small Vyomi signature approximations (not the AWS rule sets); CloudWatch metrics are not emitted; bot control, ATP and ACFP are not simulated.</Alert>;

/* ── Web ACLs ──────────────────────────────────────────────────────────────────────────────────────────────────── */
export function WebAcls() {
  const notify = useNotify();
  const [scope, setScope] = useState("REGIONAL");
  const t = useAsync(() => api.webAcls(scope), [scope]);
  const [sel, setSel] = useState([]);
  const [dlg, setDlg] = useState(false);
  const [del, setDel] = useState(false);
  const [f, setF] = useState({ name: "", desc: "", action: "Allow" });
  const [err, setErr] = useState(null);
  return (
    <SpaceBetween size="m">
      <ScopeSelect scope={scope} setScope={(s) => { setScope(s); setSel([]); }} />
      <ResourceTable resourceName="Web ACLs" items={t.data || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="Id" selectionType="single" selectedItems={sel} onSelectionChange={setSel}
        filterPlaceholder="Find web ACLs" empty={{ title: "No web ACLs", description: "Create a web ACL, add rules, then associate it with a load balancer or API Gateway stage." }}
        columns={[{ id: "n", header: "Name", isRowHeader: true, sortingField: "Name", cell: (a) => <Link href={href("wafv2", "webacl", scope, a.Name, a.Id)} onFollow={follow}>{a.Name}</Link> },
          { id: "d", header: "Description", cell: (a) => a.Description || "-" }, { id: "i", header: "ID", cell: (a) => a.Id }]}
        actions={<SpaceBetween direction="horizontal" size="xs"><Button disabled={!sel.length} onClick={() => setDel(true)}>Delete</Button><Button variant="primary" onClick={() => { setErr(null); setDlg(true); }}>Create web ACL</Button></SpaceBetween>} />
      <Modal visible={dlg} onDismiss={() => setDlg(false)} header="Create web ACL"
        footer={<Box float="right"><SpaceBetween direction="horizontal" size="xs"><Button variant="link" onClick={() => setDlg(false)}>Cancel</Button>
          <Button variant="primary" onClick={async () => { try { setErr(null); await api.createAcl(scope, f.name, f.desc, f.action); notify.success(`Created web ACL ${f.name}.`); setDlg(false); setF({ name: "", desc: "", action: "Allow" }); t.reload(); } catch (e) { setErr(e); } }}>Create web ACL</Button></SpaceBetween></Box>}>
        <SpaceBetween size="m"><ErrorAlert error={err} />
          <FormField label="Name"><Input ariaLabel="Web ACL name" value={f.name} onChange={({ detail }) => setF({ ...f, name: detail.value })} /></FormField>
          <FormField label="Description - optional"><Input ariaLabel="Description" value={f.desc} onChange={({ detail }) => setF({ ...f, desc: detail.value })} /></FormField>
          <FormField label="Default action" description="Applied to requests that match no rule."><Select ariaLabel="Default action" selectedOption={{ label: f.action, value: f.action }} options={[{ label: "Allow", value: "Allow" }, { label: "Block", value: "Block" }]} onChange={({ detail }) => setF({ ...f, action: detail.selectedOption.value })} /></FormField>
        </SpaceBetween>
      </Modal>
      <DeleteModal visible={del} onDismiss={() => setDel(false)} resourceType="web ACL" names={sel.map((a) => a.Name)}
        onConfirm={async () => { await api.deleteAcl(scope, sel[0]); notify.success("Deleted web ACL."); setSel([]); t.reload(); }} />
    </SpaceBetween>
  );
}

const RULE_KINDS = [
  { label: "IP set match", value: "ip" }, { label: "Geo match (country codes)", value: "geo" }, { label: "Rate-based (per IP)", value: "rate" },
  { label: "URI path starts with (byte match)", value: "uri" }, { label: "Label match", value: "label" }, { label: "AWS managed rule group", value: "managed" }, { label: "Rule group reference", value: "group" },
];
const MANAGED = ["AWSManagedRulesCommonRuleSet", "AWSManagedRulesSQLiRuleSet", "AWSManagedRulesKnownBadInputsRuleSet", "AWSManagedRulesAmazonIpReputationList", "AWSManagedRulesAdminProtectionRuleSet", "AWSManagedRulesLinuxRuleSet"];

function AddRule({ visible, onDismiss, scope, acl, onAdd }) {
  const ipsets = useAsync(() => api.ipSets(scope), [scope]);
  const groups = useAsync(() => api.ruleGroups(scope), [scope]);
  const [f, setF] = useState({ name: "", kind: "uri", value: "", action: "Block", target: "" });
  const [err, setErr] = useState(null);
  const build = () => {
    const name = f.name.trim();
    const prio = Math.max(-1, ...acl.Rules.map((r) => r.Priority)) + 1;
    let st, over = false;
    if (f.kind === "ip") st = { IPSetReferenceStatement: { ARN: f.target } };
    else if (f.kind === "geo") st = { GeoMatchStatement: { CountryCodes: f.value.split(/[,\s]+/).filter(Boolean).map((c) => c.toUpperCase()) } };
    else if (f.kind === "rate") st = { RateBasedStatement: { Limit: Number(f.value || 100), EvaluationWindowSec: 300, AggregateKeyType: "IP" } };
    else if (f.kind === "uri") st = { ByteMatchStatement: { SearchString: api.b64(f.value), FieldToMatch: { UriPath: {} }, TextTransformations: [{ Priority: 0, Type: "NONE" }], PositionalConstraint: "STARTS_WITH" } };
    else if (f.kind === "label") st = { LabelMatchStatement: { Scope: "LABEL", Key: f.value } };
    else if (f.kind === "managed") { st = { ManagedRuleGroupStatement: { VendorName: "AWS", Name: f.target } }; over = true; }
    else { st = { RuleGroupReferenceStatement: { ARN: f.target } }; over = true; }
    return { Name: name, Priority: prio, Statement: st, VisibilityConfig: api.vis(name), ...(over ? { OverrideAction: { [f.action === "Count" ? "Count" : "None"]: {} } } : { Action: { [f.action]: {} } }) };
  };
  const targets = f.kind === "ip" ? (ipsets.data || []).map((s) => ({ label: s.Name, value: s.ARN })) : f.kind === "group" ? (groups.data || []).map((s) => ({ label: s.Name, value: s.ARN })) : MANAGED.map((n) => ({ label: n, value: n }));
  return (
    <Modal visible={visible} onDismiss={onDismiss} header="Add rule"
      footer={<Box float="right"><SpaceBetween direction="horizontal" size="xs"><Button variant="link" onClick={onDismiss}>Cancel</Button>
        <Button variant="primary" onClick={async () => { try { setErr(null); await onAdd(build()); setF({ name: "", kind: "uri", value: "", action: "Block", target: "" }); onDismiss(); } catch (e) { setErr(e); } }}>Add rule</Button></SpaceBetween></Box>}>
      <SpaceBetween size="m"><ErrorAlert error={err} />
        <FormField label="Rule name"><Input ariaLabel="Rule name" value={f.name} onChange={({ detail }) => setF({ ...f, name: detail.value })} /></FormField>
        <FormField label="Rule type"><Select ariaLabel="Rule type" selectedOption={RULE_KINDS.find((k) => k.value === f.kind)} options={RULE_KINDS} onChange={({ detail }) => setF({ ...f, kind: detail.selectedOption.value, target: "", value: "" })} /></FormField>
        {["ip", "managed", "group"].includes(f.kind) && <FormField label={f.kind === "ip" ? "IP set" : f.kind === "managed" ? "Managed rule group" : "Rule group"}>
          <Select ariaLabel="Target" selectedOption={targets.find((o) => o.value === f.target) || null} options={targets} placeholder="Choose" onChange={({ detail }) => setF({ ...f, target: detail.selectedOption.value })} /></FormField>}
        {["geo", "rate", "uri", "label"].includes(f.kind) && <FormField label={{ geo: "Country codes (comma separated)", rate: "Requests per 5 minutes per IP", uri: "Path prefix", label: "Label (full name)" }[f.kind]}>
          <Input ariaLabel="Value" value={f.value} onChange={({ detail }) => setF({ ...f, value: detail.value })} /></FormField>}
        <FormField label={["managed", "group"].includes(f.kind) ? "Override" : "Action"} description={["managed", "group"].includes(f.kind) ? "Block uses the group's own rule actions; Count only counts matches." : undefined}>
          <Select ariaLabel="Action" selectedOption={{ label: f.action, value: f.action }} options={["Block", "Allow", "Count", "Captcha", "Challenge"].map((a) => ({ label: a, value: a }))} onChange={({ detail }) => setF({ ...f, action: detail.selectedOption.value })} /></FormField>
      </SpaceBetween>
    </Modal>
  );
}

function RulesTab({ scope, d, reload }) {
  const notify = useNotify();
  const acl = d.WebACL;
  const [dlg, setDlg] = useState(false);
  const [json, setJson] = useState(null);
  const [err, setErr] = useState(null);
  const save = async (rules) => { await api.updateAcl(scope, acl, d.LockToken, { Rules: rules }); notify.success("Updated web ACL rules."); reload(); };
  return (
    <SpaceBetween size="m"><ErrorAlert error={err} />
      <Table items={[...acl.Rules].sort((a, b) => a.Priority - b.Priority)} trackBy="Name" variant="container" header={<Header variant="h2" counter={`(${acl.Rules.length})`} description={`Capacity ${acl.Capacity} of 5000 web ACL capacity units`}
        actions={<SpaceBetween direction="horizontal" size="xs"><Button onClick={() => setJson(JSON.stringify(acl.Rules, null, 2))}>Edit as JSON</Button><Button variant="primary" onClick={() => setDlg(true)}>Add rule</Button></SpaceBetween>}>Rules</Header>}
        empty={<Box textAlign="center">No rules. Requests get the default action ({Object.keys(acl.DefaultAction)[0]}).</Box>}
        columnDefinitions={[{ id: "p", header: "Priority", cell: (r) => r.Priority }, { id: "n", header: "Name", cell: (r) => r.Name }, { id: "s", header: "Statement", cell: stmtOf }, { id: "a", header: "Action", cell: actionOf },
          { id: "x", header: "", cell: (r) => <Button variant="inline-link" onClick={async () => { try { await save(acl.Rules.filter((x) => x.Name !== r.Name)); } catch (e) { setErr(e); } }}>Remove</Button> }]} />
      <AddRule visible={dlg} onDismiss={() => setDlg(false)} scope={scope} acl={acl} onAdd={(rule) => save([...acl.Rules, rule])} />
      <Modal visible={json !== null} size="large" onDismiss={() => setJson(null)} header="Edit rules as JSON"
        footer={<Box float="right"><SpaceBetween direction="horizontal" size="xs"><Button variant="link" onClick={() => setJson(null)}>Cancel</Button>
          <Button onClick={async () => { try { notify.info(`Capacity: ${await api.checkCapacity(scope, JSON.parse(json))} WCU`); } catch (e) { setErr(e); } }}>Check capacity</Button>
          <Button variant="primary" onClick={async () => { try { await save(JSON.parse(json)); setJson(null); } catch (e) { setErr(e); } }}>Save rules</Button></SpaceBetween></Box>}>
        <Textarea rows={22} value={json || ""} onChange={({ detail }) => setJson(detail.value)} ariaLabel="Rules JSON" spellcheck={false} />
      </Modal>
    </SpaceBetween>
  );
}

const ARN_HINT = "arn:aws:elasticloadbalancing:us-east-1:123456789012:loadbalancer/app/<name>/<id>  or  arn:aws:apigateway:us-east-1::/restapis/<api-id>/stages/<stage>";
function ResourcesTab({ scope, acl }) {
  const notify = useNotify();
  const a = useAsync(() => api.associations(scope), [scope]);
  const [arn, setArn] = useState("");
  const mine = (a.data || []).filter((x) => x.WebACLArn === acl.ARN);
  return (
    <SpaceBetween size="m"><ErrorAlert error={a.error} />
      <ResourceTable resourceName="Associated AWS resources" items={mine} loading={a.loading} onRefresh={a.reload} trackBy="ResourceArn" filterPlaceholder="Find resources"
        empty={{ title: "No associated resources", description: scope === "CLOUDFRONT" ? "A CloudFront web ACL is associated through the distribution's WebACLId (CloudFront console)." : "Associate an Application Load Balancer or an API Gateway stage." }}
        columns={[{ id: "r", header: "Resource ARN", isRowHeader: true, cell: (x) => x.ResourceArn }, { id: "t", header: "Type", cell: (x) => x.ResourceType },
          { id: "d", header: "", cell: (x) => x.ResourceType === "CLOUDFRONT_DISTRIBUTION" ? "" : <Button variant="inline-link" onClick={async () => { try { await api.disassociate(x.ResourceArn); a.reload(); } catch (e) { notify.error(e); } }}>Disassociate</Button> }]} />
      {scope === "REGIONAL" && <Container header={<Header variant="h2">Associate AWS resource</Header>}><SpaceBetween size="s">
        <FormField label="Resource ARN" description={ARN_HINT}><Input ariaLabel="Resource ARN" value={arn} onChange={({ detail }) => setArn(detail.value)} placeholder="arn:aws:..." /></FormField>
        <Button variant="primary" disabled={!arn} onClick={async () => { try { await api.associate(acl.ARN, arn); notify.success("Associated."); setArn(""); a.reload(); } catch (e) { notify.error(e); } }}>Associate</Button>
        <Box variant="small">API Gateway stages and the local ALB path (/elb/&lt;name&gt;/) enforce the ACL; other resource types record the association only.</Box></SpaceBetween></Container>}
    </SpaceBetween>
  );
}

function LoggingTab({ acl }) {
  const notify = useNotify();
  const l = useAsync(() => api.logging(acl.ARN), [acl.ARN]);
  const recs = useAsync(() => api.logRecords(acl.ARN), [acl.ARN]);
  const [f, setF] = useState({ dest: "", redact: "" });
  const c = l.data;
  return (
    <SpaceBetween size="m"><ErrorAlert error={l.error} />
      {c ? <KeyValue title="Logging" columns={2} actions={<Button onClick={async () => { await api.deleteLogging(acl.ARN); notify.success("Logging disabled."); l.reload(); }}>Disable logging</Button>}
        items={[["Log destination", c.LogDestinationConfigs.join(", ")], ["Redacted fields", (c.RedactedFields || []).map((x) => Object.keys(x)[0] + (x.SingleHeader ? `:${x.SingleHeader.Name}` : "")).join(", ") || "none"]]} />
        : <Container header={<Header variant="h2">Enable logging</Header>}><SpaceBetween size="s">
          <FormField label="Log destination ARN" description="S3 bucket, CloudWatch Logs log group or Firehose delivery stream whose name starts with aws-waf-logs-"><Input ariaLabel="Log destination" value={f.dest} onChange={({ detail }) => setF({ ...f, dest: detail.value })} placeholder="arn:aws:s3:::aws-waf-logs-mybucket" /></FormField>
          <FormField label="Redacted fields" description="Comma separated: uri, query, method, or header:<name>"><Input ariaLabel="Redacted fields" value={f.redact} onChange={({ detail }) => setF({ ...f, redact: detail.value })} /></FormField>
          <Button variant="primary" disabled={!f.dest} onClick={async () => { try {
            const RedactedFields = f.redact.split(",").map((s) => s.trim()).filter(Boolean).map((s) => (s === "uri" ? { UriPath: {} } : s === "query" ? { QueryString: {} } : s === "method" ? { Method: {} } : { SingleHeader: { Name: s.replace(/^header:/, "") } }));
            await api.putLogging({ ResourceArn: acl.ARN, LogDestinationConfigs: [f.dest], RedactedFields }); notify.success("Logging enabled."); l.reload(); } catch (e) { notify.error(e); } }}>Enable logging</Button></SpaceBetween></Container>}
      <Table items={recs.data || []} variant="container" header={<Header variant="h2" actions={<Button iconName="refresh" onClick={recs.reload} ariaLabel="Refresh" />} description="Recent log records Vyomi delivered (S3 destinations also receive an object per request)">Recent log records</Header>}
        empty={<Box textAlign="center">No records yet. Send a request through an associated resource, or evaluate one with Record enabled.</Box>}
        columnDefinitions={[{ id: "t", header: "Time", cell: (r) => new Date(r.Record.timestamp).toLocaleTimeString() }, { id: "a", header: "Action", cell: (r) => r.Record.action }, { id: "r", header: "Terminating rule", cell: (r) => r.Record.terminatingRuleId },
          { id: "u", header: "Request", cell: (r) => `${r.Record.httpRequest.httpMethod} ${r.Record.httpRequest.uri}` }, { id: "i", header: "Client IP", cell: (r) => r.Record.httpRequest.clientIp }]} />
    </SpaceBetween>
  );
}

const SAMPLE = { Method: "GET", Uri: "/", QueryString: "", Headers: { "user-agent": "curl/8.0" }, Body: "", SourceIp: "203.0.113.50", Country: "" };
function TestTab({ acl }) {
  const [req, setReq] = useState(JSON.stringify(SAMPLE, null, 2));
  const [record, setRecord] = useState(false);
  const [res, setRes] = useState(null);
  const [err, setErr] = useState(null);
  return (
    <SpaceBetween size="m"><Approx />
      <Container header={<Header variant="h2" description="Vyomi-only: VyomiEvaluateRequest runs a sample HTTP request through this web ACL and reports the terminating rule, action and labels.">Test request</Header>}>
        <SpaceBetween size="s"><ErrorAlert error={err} />
          <FormField label="Sample request (JSON)"><Textarea rows={11} value={req} onChange={({ detail }) => setReq(detail.value)} ariaLabel="Sample request" spellcheck={false} /></FormField>
          <Button variant="primary" onClick={async () => { try { setErr(null); setRes(await api.evaluate({ WebACLArn: acl.ARN, Record: record, Request: JSON.parse(req) })); } catch (e) { setErr(e); } }}>Evaluate request</Button></SpaceBetween></Container>
      {res && <KeyValue title="Result" columns={3} items={[["Action", <StatusIndicator type={res.Action === "ALLOW" ? "success" : res.Action === "BLOCK" ? "error" : "warning"}>{res.Action}</StatusIndicator>],
        ["Terminating rule", res.TerminatingRule ? `${res.TerminatingRule.RuleGroup ? res.TerminatingRule.RuleGroup + " / " : ""}${res.TerminatingRule.Name}` : "Default action"], ["Response code", res.ResponseCode],
        ["Labels", (res.Labels || []).join(", ") || "none"], ["Counted rules", (res.NonTerminatingMatchingRules || []).map((x) => x.RuleId).join(", ") || "none"], ["Matched rules", (res.RuleEvaluations || []).filter((x) => x.Matched).map((x) => x.Name).join(", ") || "none"]]} />}
    </SpaceBetween>
  );
}

function SampledTab({ scope, acl }) {
  const metrics = [...new Set([...acl.Rules.map((r) => r.VisibilityConfig.MetricName), "Default_Action"])];
  const [m, setM] = useState(metrics[0]);
  const s = useAsync(() => api.sampled(acl.ARN, m, scope), [m]);
  return (
    <Table items={s.data?.SampledRequests || []} loading={s.loading} variant="container" header={<Header variant="h2" counter={`(${s.data?.PopulationSize ?? 0})`} actions={<SpaceBetween direction="horizontal" size="xs">
      <Select ariaLabel="Rule metric" selectedOption={{ label: m, value: m }} options={metrics.map((x) => ({ label: x, value: x }))} onChange={({ detail }) => setM(detail.selectedOption.value)} /><Button iconName="refresh" onClick={s.reload} ariaLabel="Refresh" /></SpaceBetween>}>Sampled requests (last 3 hours)</Header>}
      empty={<Box textAlign="center">No sampled requests for this rule.</Box>}
      columnDefinitions={[{ id: "t", header: "Time", cell: (r) => new Date(r.Timestamp * 1000).toLocaleTimeString() }, { id: "a", header: "Action", cell: (r) => r.Action }, { id: "r", header: "Rule", cell: (r) => r.RuleNameWithinRuleGroup || "Default" },
        { id: "u", header: "Request", cell: (r) => `${r.Request.Method} ${r.Request.URI}` }, { id: "i", header: "Client IP", cell: (r) => r.Request.ClientIP }]} />
  );
}

export function AclDetail({ params }) {
  const { scope, name, id } = params;
  const d = useAsync(() => api.getAcl(scope, name, id), [scope, name, id]);
  if (d.error) return <ErrorAlert error={d.error} />;
  if (d.loading || !d.data) return null;
  const acl = d.data.WebACL;
  return (
    <ContentLayout header={<Header variant="h1" actions={<Button onClick={() => navigate("wafv2", "webacls")}>Back to web ACLs</Button>}>{acl.Name}</Header>}>
      <SpaceBetween size="l">
        <KeyValue title="General" columns={3} items={[["Name", acl.Name], ["Scope", scope], ["Default action", Object.keys(acl.DefaultAction)[0]], ["Capacity", `${acl.Capacity} WCU`], ["ARN", acl.ARN], ["Label namespace", acl.LabelNamespace]]} />
        <Tabs tabs={[
          { id: "rules", label: "Rules", content: <RulesTab scope={scope} d={d.data} reload={d.reload} /> },
          { id: "res", label: "Associated AWS resources", content: <ResourcesTab scope={scope} acl={acl} /> },
          { id: "log", label: "Logging and metrics", content: <LoggingTab acl={acl} /> },
          { id: "test", label: "Test request", content: <TestTab acl={acl} /> },
          { id: "sampled", label: "Sampled requests", content: <SampledTab scope={scope} acl={acl} /> },
        ]} />
      </SpaceBetween>
    </ContentLayout>
  );
}

/* ── IP sets / Regex pattern sets / Rule groups ─────────────────────────────────────────────────────────────────── */
const KINDS = {
  ipset: { title: "IP sets", one: "IP set", list: api.ipSets, get: api.getIpSet, del: api.deleteIpSet, valueLabel: "Addresses (CIDR, one per line)", read: (d) => d.IPSet.Addresses.join("\n"), lock: (d) => d.LockToken },
  regex: { title: "Regex pattern sets", one: "regex pattern set", list: api.regexSets, get: api.getRegexSet, del: api.deleteRegexSet, valueLabel: "Regular expressions (one per line)", read: (d) => d.RegexPatternSet.RegularExpressionList.map((x) => x.RegexString).join("\n"), lock: (d) => d.LockToken },
  group: { title: "Rule groups", one: "rule group", list: api.ruleGroups, get: api.getRuleGroup, del: api.deleteRuleGroup, valueLabel: "Rules (JSON array)", read: (d) => JSON.stringify(d.RuleGroup.Rules, null, 2), lock: (d) => d.LockToken },
};

export function SimpleSets({ kind }) {
  const K = KINDS[kind];
  const notify = useNotify();
  const [scope, setScope] = useState("REGIONAL");
  const t = useAsync(() => K.list(scope), [scope, kind]);
  const [sel, setSel] = useState([]);
  const [dlg, setDlg] = useState(false);
  const [del, setDel] = useState(false);
  const [edit, setEdit] = useState(null);
  const [f, setF] = useState({ name: "", desc: "", ver: "IPV4", cap: "100", value: "" });
  const [err, setErr] = useState(null);
  const lines = (s) => s.split("\n").map((x) => x.trim()).filter(Boolean);
  const create = async () => {
    if (kind === "ipset") await api.createIpSet(scope, f.name, f.ver, lines(f.value), f.desc);
    else if (kind === "regex") await api.createRegexSet(scope, f.name, lines(f.value), f.desc);
    else await api.createRuleGroup(scope, f.name, Number(f.cap), f.value.trim() ? JSON.parse(f.value) : [], f.desc);
  };
  const open = async (s) => { const d = await K.get(scope, s); setEdit({ s, d, value: K.read(d) }); };
  const saveEdit = async () => {
    const { s, d, value } = edit;
    if (kind === "ipset") await api.updateIpSet(scope, s, K.lock(d), lines(value));
    else if (kind === "regex") await api.updateRegexSet(scope, s, K.lock(d), lines(value));
    else await api.call("UpdateRuleGroup", { Scope: scope, Name: s.Name, Id: s.Id, LockToken: K.lock(d), Rules: JSON.parse(value || "[]"), VisibilityConfig: d.RuleGroup.VisibilityConfig });
  };
  return (
    <SpaceBetween size="m">
      <ScopeSelect scope={scope} setScope={(s) => { setScope(s); setSel([]); }} />
      <ResourceTable resourceName={K.title} items={t.data || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="Id" selectionType="single" selectedItems={sel} onSelectionChange={setSel}
        filterPlaceholder={`Find ${K.title.toLowerCase()}`} empty={{ title: `No ${K.title.toLowerCase()}`, description: `Create a ${K.one} to reference it from web ACL rules.` }}
        columns={[{ id: "n", header: "Name", isRowHeader: true, sortingField: "Name", cell: (s) => s.Name }, { id: "d", header: "Description", cell: (s) => s.Description || "-" }, { id: "i", header: "ID", cell: (s) => s.Id }]}
        actions={<SpaceBetween direction="horizontal" size="xs"><Button disabled={!sel.length} onClick={async () => { try { await open(sel[0]); } catch (e) { notify.error(e); } }}>Edit</Button>
          <Button disabled={!sel.length} onClick={() => setDel(true)}>Delete</Button><Button variant="primary" onClick={() => { setErr(null); setDlg(true); }}>Create {K.one}</Button></SpaceBetween>} />
      <Modal visible={dlg} onDismiss={() => setDlg(false)} header={`Create ${K.one}`} size="large"
        footer={<Box float="right"><SpaceBetween direction="horizontal" size="xs"><Button variant="link" onClick={() => setDlg(false)}>Cancel</Button>
          <Button variant="primary" onClick={async () => { try { setErr(null); await create(); notify.success(`Created ${K.one} ${f.name}.`); setDlg(false); t.reload(); } catch (e) { setErr(e); } }}>Create</Button></SpaceBetween></Box>}>
        <SpaceBetween size="m"><ErrorAlert error={err} />
          <FormField label="Name"><Input ariaLabel="Name" value={f.name} onChange={({ detail }) => setF({ ...f, name: detail.value })} /></FormField>
          <FormField label="Description - optional"><Input ariaLabel="Description" value={f.desc} onChange={({ detail }) => setF({ ...f, desc: detail.value })} /></FormField>
          {kind === "ipset" && <FormField label="IP version"><Select ariaLabel="IP version" selectedOption={{ label: f.ver, value: f.ver }} options={[{ label: "IPV4", value: "IPV4" }, { label: "IPV6", value: "IPV6" }]} onChange={({ detail }) => setF({ ...f, ver: detail.selectedOption.value })} /></FormField>}
          {kind === "group" && <FormField label="Capacity (WCU)" description="Fixed at creation; the rules' capacity must fit."><Input ariaLabel="Capacity" type="number" value={f.cap} onChange={({ detail }) => setF({ ...f, cap: detail.value })} /></FormField>}
          <FormField label={K.valueLabel}><Textarea rows={8} ariaLabel={K.valueLabel} value={f.value} onChange={({ detail }) => setF({ ...f, value: detail.value })} spellcheck={false} /></FormField>
        </SpaceBetween>
      </Modal>
      <Modal visible={!!edit} onDismiss={() => setEdit(null)} header={edit ? `Edit ${edit.s.Name}` : ""} size="large"
        footer={<Box float="right"><SpaceBetween direction="horizontal" size="xs"><Button variant="link" onClick={() => setEdit(null)}>Cancel</Button>
          <Button variant="primary" onClick={async () => { try { await saveEdit(); notify.success("Saved."); setEdit(null); t.reload(); } catch (e) { notify.error(e); } }}>Save changes</Button></SpaceBetween></Box>}>
        {edit && <FormField label={K.valueLabel}><Textarea rows={12} ariaLabel={K.valueLabel} value={edit.value} onChange={({ detail }) => setEdit({ ...edit, value: detail.value })} spellcheck={false} /></FormField>}
      </Modal>
      <DeleteModal visible={del} onDismiss={() => setDel(false)} resourceType={K.one} names={sel.map((s) => s.Name)}
        onConfirm={async () => { await K.del(scope, sel[0]); notify.success(`Deleted ${K.one}.`); setSel([]); t.reload(); }} />
    </SpaceBetween>
  );
}

/* ── AWS managed rule groups ───────────────────────────────────────────────────────────────────────────────────── */
export function ManagedGroups() {
  const g = useAsync(() => api.managedGroups("REGIONAL"), []);
  const [sel, setSel] = useState([]);
  const dd = useAsync(() => (sel.length ? api.describeManaged("REGIONAL", sel[0].Name) : Promise.resolve(null)), [sel[0]?.Name]);
  return (
    <SpaceBetween size="m"><Approx />
      <ResourceTable resourceName="AWS managed rule groups" items={g.data || []} loading={g.loading} error={g.error} onRefresh={g.reload} trackBy="Name" selectionType="single" selectedItems={sel} onSelectionChange={setSel}
        filterPlaceholder="Find managed rule groups" columns={[{ id: "n", header: "Name", isRowHeader: true, cell: (x) => x.Name }, { id: "v", header: "Vendor", cell: (x) => x.VendorName }, { id: "d", header: "Description", cell: (x) => x.Description }]} />
      {dd.data && <KeyValue title={`${sel[0].Name} - rules and labels`} columns={2} items={[["Capacity", `${dd.data.Capacity} WCU`], ["Label namespace", dd.data.LabelNamespace], ["Rules", dd.data.Rules.map((r) => r.Name).join(", ") || "none (never matches in Vyomi)"], ["Version", dd.data.VersionName]]} />}
    </SpaceBetween>
  );
}

/* ── Application integration: API keys ──────────────────────────────────────────────────────────────────────────── */
export function ApiKeys() {
  const notify = useNotify();
  const [scope, setScope] = useState("REGIONAL");
  const t = useAsync(() => api.apiKeys(scope), [scope]);
  const [dlg, setDlg] = useState(false);
  const [domains, setDomains] = useState("");
  const [err, setErr] = useState(null);
  const [sel, setSel] = useState([]);
  return (
    <SpaceBetween size="m">
      <ScopeSelect scope={scope} setScope={(s) => { setScope(s); setSel([]); }} />
      <ResourceTable resourceName="API keys" items={t.data || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="APIKey" selectionType="single" selectedItems={sel} onSelectionChange={setSel}
        description="CAPTCHA / Challenge API keys authorise the JavaScript integration on your token domains." filterPlaceholder="Find API keys"
        empty={{ title: "No API keys", description: "Create an API key for the AWS WAF JavaScript integration." }}
        columns={[{ id: "k", header: "API key", isRowHeader: true, cell: (k) => `${k.APIKey.slice(0, 12)}...` }, { id: "d", header: "Token domains", cell: (k) => k.TokenDomains.join(", ") }, { id: "c", header: "Created", cell: (k) => new Date(k.CreationTimestamp * 1000).toLocaleString() }]}
        actions={<SpaceBetween direction="horizontal" size="xs"><Button disabled={!sel.length} onClick={async () => { try { await api.deleteApiKey(scope, sel[0].APIKey); setSel([]); t.reload(); } catch (e) { notify.error(e); } }}>Delete</Button><Button variant="primary" onClick={() => { setErr(null); setDlg(true); }}>Create API key</Button></SpaceBetween>} />
      <Modal visible={dlg} onDismiss={() => setDlg(false)} header="Create API key"
        footer={<Box float="right"><SpaceBetween direction="horizontal" size="xs"><Button variant="link" onClick={() => setDlg(false)}>Cancel</Button>
          <Button variant="primary" onClick={async () => { try { setErr(null); await api.createApiKey(scope, domains.split(/[,\s]+/).filter(Boolean)); notify.success("Created API key."); setDlg(false); setDomains(""); t.reload(); } catch (e) { setErr(e); } }}>Create</Button></SpaceBetween></Box>}>
        <SpaceBetween size="m"><ErrorAlert error={err} />
          <FormField label="Token domains" description="Comma separated, for example example.com"><Input ariaLabel="Token domains" value={domains} onChange={({ detail }) => setDomains(detail.value)} /></FormField></SpaceBetween>
      </Modal>
    </SpaceBetween>
  );
}
