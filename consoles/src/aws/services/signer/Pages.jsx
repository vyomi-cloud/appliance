/* AWS Signer console: signing profiles, permissions, signing jobs over S3 objects, revocation. Signatures are real ECDSA/RSA when the
 * runtime has the cryptography library (no certificate chain) and a labelled HMAC stand-in otherwise; every page says so. */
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
import ResourceTable from "../../kit/ResourceTable.jsx";
import { ErrorAlert, fmtDate, KeyValue } from "../../kit/common.jsx";
import { useAsync } from "../../../common/useAsync.js";
import { useNotify } from "../../../common/notify.jsx";
import { follow, navigate, useRoute } from "../../../common/router.js";
import * as api from "./api.js";

const NOTE = "Signatures use a per-profile key: real ECDSA/RSA where the runtime has the cryptography library (verifiable with the profile public key, but with no certificate chain), otherwise a labelled HMAC-SHA256 stand-in (vyomi-hmac-sha256-standin) that verifies only inside the simulator. The profile scheme is shown on its page.";
const pstat = (s) => <StatusIndicator type={s === "Active" ? "success" : s === "Revoked" ? "error" : "stopped"}>{s}</StatusIndicator>;
const jstat = (j) => (j.isRevoked ? <StatusIndicator type="error">Revoked</StatusIndicator> : <StatusIndicator type={j.status === "Succeeded" ? "success" : j.status === "Failed" ? "error" : "in-progress"}>{j.status}</StatusIndicator>);
const epoch = (n) => (n ? fmtDate(new Date(n * 1000).toISOString()) : "-");

export function Profiles() {
  const t = useAsync(() => api.listProfiles(), []);
  const [sel, setSel] = useState([]);
  return (
    <>
      <Alert type="info">{NOTE}</Alert>
      <ResourceTable resourceName="Signing profiles" items={t.data || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="profileName" selectionType="single"
        selectedItems={sel} onSelectionChange={setSel} filterPlaceholder="Search signing profiles" empty={{ title: "No signing profiles" }}
        columns={[
          { id: "n", header: "Profile name", isRowHeader: true, sortingField: "profileName", cell: (p) => <Link href={`#/signer/profiles/view?name=${encodeURIComponent(p.profileName)}`} onFollow={follow}>{p.profileName}</Link> },
          { id: "pl", header: "Platform", cell: (p) => p.platformDisplayName },
          { id: "v", header: "Signature validity", cell: (p) => `${p.signatureValidityPeriod.value} ${p.signatureValidityPeriod.type.toLowerCase()}` },
          { id: "s", header: "Status", cell: (p) => pstat(p.status) },
        ]}
        actions={<Button variant="primary" onClick={() => navigate("signer", "create-profile")}>Create signing profile</Button>} />
    </>
  );
}

export function CreateProfile() {
  const notify = useNotify();
  const p = useAsync(() => api.listPlatforms(), []);
  const [name, setName] = useState("");
  const [plat, setPlat] = useState(null);
  const [days, setDays] = useState("135");
  const [err, setErr] = useState(null);
  return (
    <ContentLayout header={<Header variant="h1">Create signing profile</Header>}>
      <Container><SpaceBetween size="m"><ErrorAlert error={err} /><Alert type="info">{NOTE}</Alert>
        <FormField label="Profile name" description="Letters, digits and underscores."><Input value={name} onChange={({ detail }) => setName(detail.value)} /></FormField>
        <FormField label="Signing platform"><Select selectedOption={plat} onChange={({ detail }) => setPlat(detail.selectedOption)} placeholder="Choose a platform"
          options={(p.data || []).map((x) => ({ label: x.displayName, value: x.platformId, description: x.platformId }))} /></FormField>
        <FormField label="Signature validity (months)"><Input value={days} onChange={({ detail }) => setDays(detail.value)} type="number" /></FormField>
        <Button variant="primary" disabled={!name || !plat} onClick={async () => { try {
          await api.putProfile(name, { platformId: plat.value, signatureValidityPeriod: { type: "MONTHS", value: Number(days) || 135 } });
          notify.success(`Created signing profile "${name}".`); location.hash = `#/signer/profiles/view?name=${encodeURIComponent(name)}`;
        } catch (e) { setErr(e); } }}>Create signing profile</Button></SpaceBetween></Container>
    </ContentLayout>
  );
}

export function ProfileDetail() {
  const { query } = useRoute();
  const notify = useNotify();
  const p = useAsync(() => api.getProfile(query.name), [query.name]);
  const x = p.data;
  const pm = useAsync(() => api.listPermissions(query.name), [query.name]);
  const cc = useAsync(() => api.codeSigningConfigs(query.name), [query.name]);
  const [np, setNp] = useState({ principal: "", action: "signer:StartSigningJob" });
  return (
    <ContentLayout header={<Header variant="h1" actions={x && <SpaceBetween direction="horizontal" size="xs">
      <Button disabled={x.status !== "Active"} onClick={async () => { await api.cancelProfile(x.profileName); notify.success("Profile canceled."); p.reload(); }}>Cancel profile</Button>
      <Button disabled={x.status === "Revoked"} onClick={async () => { await api.revokeProfile(x.profileName, "Revoked from the console"); notify.success("Profile revoked."); p.reload(); }}>Revoke profile</Button></SpaceBetween>}>{query.name}</Header>}>
      <SpaceBetween size="l"><ErrorAlert error={p.error} /><Alert type="info">{NOTE}</Alert>
        {x && <KeyValue title="Profile details" items={[["ARN", x.arn], ["Status", pstat(x.status)], ["Platform", x.platformDisplayName], ["Platform ID", x.platformId], ["Version", x.profileVersion],
          ["Signature validity", `${x.signatureValidityPeriod.value} ${x.signatureValidityPeriod.type.toLowerCase()}`], ["Signature scheme", x.vyomiSignatureScheme], ["Status reason", x.statusReason]]} />}
        <ResourceTable resourceName="Profile permissions" items={pm.data?.permissions || []} loading={pm.loading} error={pm.error} onRefresh={pm.reload} trackBy="statementId" empty={{ title: "No permissions" }}
          columns={[{ id: "s", header: "Statement ID", isRowHeader: true, cell: (r) => r.statementId }, { id: "p", header: "Principal", cell: (r) => r.principal }, { id: "a", header: "Action", cell: (r) => r.action },
            { id: "x", header: "", cell: (r) => <Button variant="inline-link" onClick={async () => { await api.removePermission(query.name, r.statementId, pm.data.revisionId); notify.success("Permission removed."); pm.reload(); }}>Remove</Button> }]}
          actions={<SpaceBetween direction="horizontal" size="xs"><Input placeholder="Account ID or *" value={np.principal} onChange={({ detail }) => setNp({ ...np, principal: detail.value })} />
            <Button onClick={async () => { await api.addPermission(query.name, { ...np, statementId: `s-${Date.now()}`, revisionId: pm.data?.revisionId }); notify.success("Permission added."); pm.reload(); }}>Grant StartSigningJob</Button></SpaceBetween>} />
        <ResourceTable resourceName="Lambda code signing configurations that trust this profile" items={cc.data?.codeSigningConfigs || []} loading={cc.loading} error={cc.error} trackBy="CodeSigningConfigArn" empty={{ title: "None" }}
          columns={[{ id: "a", header: "ARN", isRowHeader: true, cell: (r) => r.CodeSigningConfigArn }, { id: "p", header: "Policy", cell: (r) => r.CodeSigningPolicies?.UntrustedArtifactOnDeployment }]} />
        <Link href="#/signer/jobs/start" onFollow={follow}>Start a signing job</Link>
      </SpaceBetween>
    </ContentLayout>
  );
}

export function Jobs() {
  const t = useAsync(() => api.listJobs(), []);
  return (
    <>
      <Alert type="info">{NOTE}</Alert>
      <ResourceTable resourceName="Signing jobs" items={t.data || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="jobId" filterPlaceholder="Search signing jobs"
        empty={{ title: "No signing jobs" }}
        columns={[
          { id: "i", header: "Job ID", isRowHeader: true, cell: (j) => <Link href={`#/signer/jobs/view?id=${j.jobId}`} onFollow={follow}>{j.jobId}</Link> },
          { id: "p", header: "Profile", cell: (j) => j.profileName },
          { id: "s", header: "Status", cell: jstat },
          { id: "src", header: "Source", cell: (j) => `s3://${j.source?.s3?.bucketName || ""}/${j.source?.s3?.key || ""}` },
          { id: "c", header: "Created", cell: (j) => epoch(j.createdAt) },
        ]}
        actions={<Button variant="primary" onClick={() => navigate("signer", "jobs", "start")}>Start signing job</Button>} />
    </>
  );
}

export function StartJob() {
  const notify = useNotify();
  const pr = useAsync(() => api.listProfiles(), []);
  const [f, setF] = useState({ profile: null, sb: "", sk: "", db: "", dp: "" });
  const [err, setErr] = useState(null);
  return (
    <ContentLayout header={<Header variant="h1">Start signing job</Header>}>
      <Container><SpaceBetween size="m"><ErrorAlert error={err} /><Alert type="info">{NOTE}</Alert>
        <FormField label="Signing profile"><Select selectedOption={f.profile} onChange={({ detail }) => setF({ ...f, profile: detail.selectedOption })} placeholder="Choose a profile"
          options={(pr.data || []).filter((p) => p.status === "Active").map((p) => ({ label: p.profileName, value: p.profileName }))} /></FormField>
        <FormField label="Source S3 bucket"><Input value={f.sb} onChange={({ detail }) => setF({ ...f, sb: detail.value })} /></FormField>
        <FormField label="Source object key"><Input value={f.sk} onChange={({ detail }) => setF({ ...f, sk: detail.value })} /></FormField>
        <FormField label="Destination S3 bucket"><Input value={f.db} onChange={({ detail }) => setF({ ...f, db: detail.value })} /></FormField>
        <FormField label="Destination prefix" description="Optional, for example signed/."><Input value={f.dp} onChange={({ detail }) => setF({ ...f, dp: detail.value })} /></FormField>
        <Button variant="primary" disabled={!f.profile || !f.sb || !f.sk || !f.db} onClick={async () => { try {
          const r = await api.startJob({ profileName: f.profile.value, source: { s3: { bucketName: f.sb, key: f.sk, version: "null" } }, destination: { s3: { bucketName: f.db, prefix: f.dp } } });
          notify.success("Signing job succeeded."); location.hash = `#/signer/jobs/view?id=${r.jobId}`;
        } catch (e) { setErr(e); } }}>Start signing job</Button></SpaceBetween></Container>
    </ContentLayout>
  );
}

export function JobDetail() {
  const { query } = useRoute();
  const notify = useNotify();
  const j = useAsync(() => api.getJob(query.id), [query.id]);
  const x = j.data;
  return (
    <ContentLayout header={<Header variant="h1" actions={x && <Button disabled={x.isRevoked} onClick={async () => { await api.revokeJob(x.jobId, "Revoked from the console"); notify.success("Signature revoked."); j.reload(); }}>Revoke signature</Button>}>Signing job</Header>}>
      <SpaceBetween size="l"><ErrorAlert error={j.error} /><Alert type="info">{NOTE}</Alert>
        {x && <KeyValue title="Job details" items={[["Job ID", x.jobId], ["Status", jstat(x)], ["Profile", `${x.profileName} (${x.profileVersion})`], ["Platform", x.platformDisplayName],
          ["Source", `s3://${x.source?.s3?.bucketName}/${x.source?.s3?.key}`], ["Signed object", x.signedObject?.s3 ? `s3://${x.signedObject.s3.bucketName}/${x.signedObject.s3.key}` : "-"],
          ["Created", epoch(x.createdAt)], ["Signature expires", epoch(x.signatureExpiresAt)], ["Signature scheme", x.signatureScheme], ["Revocation", x.revocationRecord?.reason]]} />}
      </SpaceBetween>
    </ContentLayout>
  );
}
