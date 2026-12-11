/* AWS Firewall Manager: administrator account, security policies and per-account compliance over the simulated Organization.
 * JSON 1.1 wire (core/fms_core.py, X-Amz-Target AWSFMS_20180101.*). Firewall Manager deploys nothing here; see the capability notes.
 * No console capture exists for Firewall Manager, so labels follow the AWS console from the API model. */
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
import Toggle from "@cloudscape-design/components/toggle";
import ResourceTable from "../../kit/ResourceTable.jsx";
import { ErrorAlert } from "../../kit/common.jsx";
import { useAsync } from "../../../common/useAsync.js";
import { useNotify } from "../../../common/notify.jsx";
import { awsJson } from "../../../common/wire.js";

const F = (op, p) => awsJson("fms", `AWSFMS_20180101.${op}`, p || {}, { version: "1.1" });
const TYPES = ["WAFV2", "WAF", "SHIELD_ADVANCED", "SECURITY_GROUPS_COMMON", "SECURITY_GROUPS_CONTENT_AUDIT", "SECURITY_GROUPS_USAGE_AUDIT", "NETWORK_FIREWALL", "DNS_FIREWALL", "NETWORK_ACL_COMMON"];
const RTYPES = ["AWS::EC2::SecurityGroup", "AWS::EC2::Instance", "AWS::EC2::VPC", "AWS::ElasticLoadBalancingV2::LoadBalancer", "AWS::CloudFront::Distribution", "AWS::ApiGateway::Stage"];
const root = { text: "AWS Firewall Manager", href: "#/fms" };
const Verdict = ({ s }) => <StatusIndicator type={s === "COMPLIANT" ? "success" : "error"}>{s === "COMPLIANT" ? "Compliant" : "Non-compliant"}</StatusIndicator>;

function Getting() {
  const notify = useNotify();
  const s = useAsync(async () => {
    const a = await F("GetAdminAccount");
    const members = a.AdminAccount ? (await F("ListMemberAccounts")).MemberAccounts : [];
    return { admin: a.AdminAccount, members };
  }, []);
  const [acct, setAcct] = useState("");
  const d = s.data;
  return (
    <ContentLayout header={<Header variant="h1" description="Centrally configure and manage firewall rules across your accounts">AWS Firewall Manager</Header>}>
      <SpaceBetween size="l"><ErrorAlert error={s.error} />
        <Alert>Firewall Manager needs an AWS Organization. Policies are stored and evaluated; nothing is deployed to member accounts.</Alert>
        <Container header={<Header variant="h2">Administrator account</Header>}>
          {d?.admin ? <SpaceBetween size="s"><div data-testid="fms-admin">{d.admin}</div><Box>Member accounts: {d.members.join(", ")}</Box>
              <Button onClick={async () => { try { await F("DisassociateAdminAccount"); notify.success("Administrator removed."); s.reload(); } catch (e) { notify.error(e); } }}>Remove administrator</Button></SpaceBetween>
            : <SpaceBetween size="s"><FormField label="Account ID"><Input value={acct} onChange={({ detail }) => setAcct(detail.value)} placeholder="Organization member account" /></FormField>
              <Button variant="primary" disabled={!acct} onClick={async () => { try { await F("AssociateAdminAccount", { AdminAccount: acct }); notify.success("Administrator set."); s.reload(); } catch (e) { notify.error(e); } }}>Set administrator account</Button></SpaceBetween>}
        </Container>
      </SpaceBetween>
    </ContentLayout>);
}

function CreatePolicy({ visible, onDismiss, onDone }) {
  const notify = useNotify();
  const [name, setName] = useState("");
  const [type, setType] = useState({ label: "SECURITY_GROUPS_COMMON", value: "SECURITY_GROUPS_COMMON" });
  const [rt, setRt] = useState({ label: RTYPES[0], value: RTYPES[0] });
  const [rem, setRem] = useState(false);
  return (
    <Modal visible={visible} onDismiss={onDismiss} header="Create policy"
      footer={<Box float="right"><SpaceBetween direction="horizontal" size="xs"><Button onClick={onDismiss}>Cancel</Button>
        <Button variant="primary" disabled={!name} onClick={async () => { try {
          const msd = type.value === "WAFV2" ? { type: "WAFV2", preProcessRuleGroups: [], postProcessRuleGroups: [], defaultAction: { type: "ALLOW" }, overrideCustomerWebACLAssociation: false } : { type: type.value };
          await F("PutPolicy", { Policy: { PolicyName: name, SecurityServicePolicyData: { Type: type.value, ManagedServiceData: JSON.stringify(msd) }, ResourceType: rt.value, ExcludeResourceTags: false, RemediationEnabled: rem } }); notify.success("Policy created."); onDone(); } catch (e) { notify.error(e); } }}>Create policy</Button></SpaceBetween></Box>}>
      <SpaceBetween size="m">
        <FormField label="Policy name"><Input value={name} onChange={({ detail }) => setName(detail.value)} /></FormField>
        <FormField label="Policy type"><Select selectedOption={type} onChange={({ detail }) => setType(detail.selectedOption)} options={TYPES.map((x) => ({ label: x, value: x }))} /></FormField>
        <FormField label="Resource type"><Select selectedOption={rt} onChange={({ detail }) => setRt(detail.selectedOption)} options={RTYPES.map((x) => ({ label: x, value: x }))} /></FormField>
        <Toggle checked={rem} onChange={({ detail }) => setRem(detail.checked)}>Auto remediate any noncompliant resources</Toggle>
      </SpaceBetween>
    </Modal>);
}

function Policies() {
  const notify = useNotify();
  const t = useAsync(() => F("ListPolicies").then((r) => r.PolicyList || []), []);
  const [sel, setSel] = useState([]);
  const [add, setAdd] = useState(false);
  return (
    <SpaceBetween size="l">
      <ResourceTable resourceName="Policies" items={t.data || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="PolicyId" selectionType="single" selectedItems={sel} onSelectionChange={setSel} empty={{ title: "No policies", subtitle: "Set an administrator account first, then create a policy." }}
        columns={[{ id: "n", header: "Policy name", isRowHeader: true, cell: (p) => <a href={`#/fms/policies/${p.PolicyId}`}>{p.PolicyName}</a> }, { id: "t", header: "Policy type", cell: (p) => p.SecurityServiceType }, { id: "r", header: "Resource type", cell: (p) => p.ResourceType },
          { id: "m", header: "Remediation", cell: (p) => (p.RemediationEnabled ? "Enabled" : "Disabled") }, { id: "s", header: "Status", cell: (p) => p.PolicyStatus }]}
        actions={<SpaceBetween direction="horizontal" size="xs">
          <Button disabled={!sel.length} onClick={async () => { try { await F("DeletePolicy", { PolicyId: sel[0].PolicyId }); setSel([]); notify.success("Policy deleted."); t.reload(); } catch (e) { notify.error(e); } }}>Delete</Button>
          <Button variant="primary" onClick={() => setAdd(true)}>Create policy</Button></SpaceBetween>} />
      <CreatePolicy visible={add} onDismiss={() => setAdd(false)} onDone={() => { setAdd(false); t.reload(); }} />
    </SpaceBetween>);
}

function PolicyDetail({ params }) {
  const id = params?.id;
  const t = useAsync(async () => {
    const [p, c] = await Promise.all([F("GetPolicy", { PolicyId: id }), F("ListComplianceStatus", { PolicyId: id })]);
    return { p: p.Policy, c: c.PolicyComplianceStatusList };
  }, [id]);
  return (
    <SpaceBetween size="l">
      <Header variant="h1" description={t.data?.p.ResourceType}>{t.data?.p.PolicyName || id}</Header>
      <ResourceTable resourceName="Compliance by account" items={t.data?.c || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="MemberAccount" empty={{ title: "No accounts in scope" }}
        columns={[{ id: "a", header: "Account", isRowHeader: true, cell: (r) => r.MemberAccount }, { id: "s", header: "Compliance", cell: (r) => <Verdict s={r.EvaluationResults[0].ComplianceStatus} /> },
          { id: "v", header: "Violators", cell: (r) => r.EvaluationResults[0].ViolatorCount }]} />
    </SpaceBetween>);
}

function Lists() {
  const a = useAsync(() => F("ListAppsLists", { MaxResults: 100 }).then((r) => r.AppsLists || []), []);
  const p = useAsync(() => F("ListProtocolsLists", { MaxResults: 100 }).then((r) => r.ProtocolsLists || []), []);
  return (
    <SpaceBetween size="l">
      <ResourceTable resourceName="Applications lists" items={a.data || []} loading={a.loading} error={a.error} onRefresh={a.reload} trackBy="ListId" empty={{ title: "No applications lists" }}
        columns={[{ id: "n", header: "Name", isRowHeader: true, cell: (l) => l.ListName }, { id: "c", header: "Apps", cell: (l) => l.AppsList.map((x) => `${x.AppName} ${x.Protocol}/${x.Port}`).join(", ") }]} />
      <ResourceTable resourceName="Protocols lists" items={p.data || []} loading={p.loading} error={p.error} onRefresh={p.reload} trackBy="ListId" empty={{ title: "No protocols lists" }}
        columns={[{ id: "n", header: "Name", isRowHeader: true, cell: (l) => l.ListName }, { id: "c", header: "Protocols", cell: (l) => l.ProtocolsList.join(", ") }]} />
    </SpaceBetween>);
}

export default {
  nav: [{ type: "link", text: "Getting started", href: "#/fms" }, { type: "link", text: "Security policies", href: "#/fms/policies" }, { type: "link", text: "Application and protocol lists", href: "#/fms/lists" }],
  routes: [
    { pattern: "/fms", component: Getting, crumbs: () => [root] },
    { pattern: "/fms/policies", component: Policies, crumbs: () => [root, { text: "Security policies", href: "#/fms/policies" }] },
    { pattern: "/fms/policies/:id", component: PolicyDetail, crumbs: () => [root, { text: "Security policies", href: "#/fms/policies" }, { text: "Policy", href: "#" }] },
    { pattern: "/fms/lists", component: Lists, crumbs: () => [root, { text: "Application and protocol lists", href: "#/fms/lists" }] },
  ],
};
