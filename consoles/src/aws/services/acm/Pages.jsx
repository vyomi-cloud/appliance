/* AWS Certificate Manager console: Dashboard (expiration timeline + cryptographic strength), Certificates (request, import, delete, detail with
 * validation records, renewal, tags) and Settings (expiration events). Every control is a real ACM API call against core/acm_core.py. */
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
import RadioGroup from "@cloudscape-design/components/radio-group";
import Select from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import Tabs from "@cloudscape-design/components/tabs";
import Textarea from "@cloudscape-design/components/textarea";
import Table from "@cloudscape-design/components/table";
import ResourceTable from "../../kit/ResourceTable.jsx";
import DeleteModal from "../../kit/DeleteModal.jsx";
import { ErrorAlert, fmtDate, KeyValue } from "../../kit/common.jsx";
import { useAsync } from "../../../common/useAsync.js";
import { useNotify } from "../../../common/notify.jsx";
import { follow, navigate, useRoute } from "../../../common/router.js";
import * as api from "./api.js";

const when = (t) => (t ? fmtDate(new Date(t * 1000).toISOString()) : "-");
const certId = (arn) => (arn || "").split("/").pop();
const STATUS = { ISSUED: "success", PENDING_VALIDATION: "pending", INACTIVE: "stopped", EXPIRED: "error", VALIDATION_TIMED_OUT: "error", REVOKED: "error", FAILED: "error" };
const Status = ({ s }) => <StatusIndicator type={STATUS[s] || "info"}>{(s || "-").replace(/_/g, " ").toLowerCase().replace(/^./, (x) => x.toUpperCase())}</StatusIndicator>;
const TYPE = { AMAZON_ISSUED: "Amazon issued", IMPORTED: "Imported", PRIVATE: "Private" };
const KEY_ALGS = [["RSA_2048", "RSA 2048"], ["RSA_3072", "RSA 3072"], ["RSA_4096", "RSA 4096"], ["EC_prime256v1", "ECDSA P 256"], ["EC_secp384r1", "ECDSA P 384"], ["EC_secp521r1", "ECDSA P 521"]];

function Dlg({ title, visible, onDismiss, onSubmit, children, cta, size }) {
  const [err, setErr] = useState(null);
  return (
    <Modal visible={visible} onDismiss={onDismiss} header={title} size={size}
      footer={<Box float="right"><SpaceBetween direction="horizontal" size="xs"><Button variant="link" onClick={onDismiss}>Cancel</Button>
        <Button variant="primary" onClick={async () => { try { setErr(null); await onSubmit(); } catch (e) { setErr(e); } }}>{cta || title}</Button></SpaceBetween></Box>}>
      <SpaceBetween size="m"><ErrorAlert error={err} />{children}</SpaceBetween>
    </Modal>
  );
}

/* ── Dashboard ───────────────────────────────────────────────────────────── */
const BUCKETS = [["Expired", (d) => d < 0], ["0-7 days", (d) => d >= 0 && d < 7], ["7-30 days", (d) => d >= 7 && d < 30], ["30-90 days", (d) => d >= 30 && d < 90], ["90-365 days", (d) => d >= 90 && d < 365], ["Over a year", (d) => d >= 365]];
const STRENGTH = { "RSA-1024": 1, "RSA-2048": 2, "RSA-3072": 3, "RSA-4096": 4, "EC-prime256v1": 3, "EC-secp384r1": 4, "EC-secp521r1": 5 };

export function Dashboard() {
  const t = useAsync(() => api.listCertificates(), []);
  const certs = (t.data || []).filter((c) => c.NotAfter);
  const days = (c) => (c.NotAfter * 1000 - Date.now()) / 86400000;
  const algs = {};
  certs.forEach((c) => { algs[c.KeyAlgorithm] = (algs[c.KeyAlgorithm] || 0) + 1; });
  const score = certs.length ? Math.round((certs.reduce((a, c) => a + (STRENGTH[c.KeyAlgorithm] || 1), 0) / certs.length / 5) * 100) : null;
  return (
    <ContentLayout header={<Header variant="h1" info={<Link variant="info">Info</Link>}>Dashboard</Header>}>
      <SpaceBetween size="l">
        <ErrorAlert error={t.error} />
        <Alert type="info" header="Get notified instead of checking">Create an Amazon EventBridge rule for the "ACM Certificate Approaching Expiration" event (source aws.acm), so your team is alerted as soon as a certificate nears expiry. Vyomi publishes it to the default event bus once per simulated day, starting at the days-before-expiry set under Settings.</Alert>
        <Container header={<Header variant="h2" description="Certificates by how long until they expire.">Expiration timeline</Header>}>
          {certs.length === 0 ? <Box textAlign="center" color="inherit"><b>No certificates</b><Box variant="p" color="inherit">Certificates appear here after ACM issues them or you import them in this Region.</Box></Box> :
            <Table variant="embedded" items={BUCKETS.map(([label, f]) => ({ label, n: certs.filter((c) => f(days(c))).length }))} columnDefinitions={[{ id: "l", header: "Time until expiration", cell: (r) => r.label }, { id: "n", header: "Certificates", cell: (r) => r.n }]} />}
        </Container>
        <Container header={<Header variant="h2" description="Weighted by the cryptographic strength of each certificate's key algorithm." info={<Link variant="info">Info</Link>}>Cryptographic strength</Header>}>
          <ColumnLayout columns={2}>
            <div><Box variant="awsui-key-label">Secure score</Box><Box variant="awsui-value-large">{score === null ? "-" : `${score}%`}</Box></div>
            {certs.length === 0 ? <Box color="inherit"><b>No certificates</b></Box> :
              <Table variant="embedded" items={Object.entries(algs).map(([k, n]) => ({ k, n }))} columnDefinitions={[{ id: "k", header: "Key algorithm", cell: (r) => r.k }, { id: "n", header: "Certificates", cell: (r) => r.n }]} />}
          </ColumnLayout>
        </Container>
      </SpaceBetween>
    </ContentLayout>
  );
}

/* ── Certificates ────────────────────────────────────────────────────────── */
function RequestDlg({ visible, onDismiss, done }) {
  const [f, setF] = useState({ domains: "", method: "DNS", alg: "RSA_2048", exportable: false, tag: "" });
  return (
    <Dlg title="Request a public certificate" cta="Request" size="large" visible={visible} onDismiss={onDismiss} onSubmit={async () => {
      const names = f.domains.split(/[\s,]+/).filter(Boolean);
      if (!names.length) throw new Error("Enter at least one fully qualified domain name.");
      const arn = await api.request({ DomainName: names[0], SubjectAlternativeNames: names.slice(1), ValidationMethod: f.method, KeyAlgorithm: f.alg,
        ...(f.exportable ? { Options: { Export: "ENABLED" } } : {}), ...(f.tag ? { Tags: [{ Key: "Name", Value: f.tag }] } : {}) });
      done(`Requested certificate ${certId(arn)}.`, arn); }}>
      <FormField label="Domain names" description="Fully qualified domain names, separated by spaces or commas. Use *.example.com for a wildcard."><Textarea ariaLabel="Domain names" rows={3} value={f.domains} placeholder="example.com *.example.com" onChange={({ detail }) => setF({ ...f, domains: detail.value })} /></FormField>
      <FormField label="Validation method"><RadioGroup value={f.method} onChange={({ detail }) => setF({ ...f, method: detail.value })}
        items={[{ value: "DNS", label: "DNS validation - recommended", description: "Add the CNAME record ACM gives you to your DNS configuration." }, { value: "EMAIL", label: "Email validation", description: "ACM sends validation email to the domain's registered and standard addresses." }]} /></FormField>
      <FormField label="Key algorithm"><Select ariaLabel="Key algorithm" selectedOption={{ value: f.alg, label: KEY_ALGS.find((k) => k[0] === f.alg)[1] }} options={KEY_ALGS.map(([value, label]) => ({ value, label }))} onChange={({ detail }) => setF({ ...f, alg: detail.selectedOption.value })} /></FormField>
      <FormField label="Export" description="Allow the certificate and private key to be exported."><RadioGroup value={f.exportable ? "on" : "off"} onChange={({ detail }) => setF({ ...f, exportable: detail.value === "on" })} items={[{ value: "off", label: "Disable export" }, { value: "on", label: "Enable export" }]} /></FormField>
      <FormField label="Tag (Name)"><Input ariaLabel="Name tag" value={f.tag} onChange={({ detail }) => setF({ ...f, tag: detail.value })} /></FormField>
    </Dlg>
  );
}

function ImportDlg({ visible, onDismiss, done }) {
  const [f, setF] = useState({ cert: "", key: "", chain: "" });
  const b64 = (s) => btoa(unescape(encodeURIComponent(s.trim() + "\n")));
  return (
    <Dlg title="Import certificate" cta="Import" size="large" visible={visible} onDismiss={onDismiss} onSubmit={async () => {
      if (!f.cert.trim() || !f.key.trim()) throw new Error("Certificate body and certificate private key are required.");
      const arn = await api.importCert({ Certificate: b64(f.cert), PrivateKey: b64(f.key), ...(f.chain.trim() ? { CertificateChain: b64(f.chain) } : {}) });
      done(`Imported certificate ${certId(arn)}.`, arn); }}>
      <FormField label="Certificate body" description="PEM-encoded certificate."><Textarea ariaLabel="Certificate body" rows={5} value={f.cert} placeholder="-----BEGIN CERTIFICATE-----" onChange={({ detail }) => setF({ ...f, cert: detail.value })} /></FormField>
      <FormField label="Certificate private key" description="PEM-encoded, unencrypted private key."><Textarea ariaLabel="Certificate private key" rows={5} value={f.key} placeholder="-----BEGIN PRIVATE KEY-----" onChange={({ detail }) => setF({ ...f, key: detail.value })} /></FormField>
      <FormField label="Certificate chain - optional"><Textarea ariaLabel="Certificate chain" rows={4} value={f.chain} onChange={({ detail }) => setF({ ...f, chain: detail.value })} /></FormField>
    </Dlg>
  );
}

export function Certificates() {
  const notify = useNotify();
  const t = useAsync(() => api.listCertificates(), []);
  const [sel, setSel] = useState([]);
  const [req, setReq] = useState(false);
  const [imp, setImp] = useState(false);
  const [del, setDel] = useState(false);
  const open = (m, arn) => { notify.success(m); setReq(false); setImp(false); t.reload(); if (arn) navigate("acm", `certificates/view?arn=${encodeURIComponent(arn)}`); };
  return (
    <>
      <ResourceTable resourceName="Certificates" items={t.data || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="CertificateArn" selectionType="single" selectedItems={sel} onSelectionChange={setSel}
        filterPlaceholder="Find certificates" empty={{ title: "There are no certificates in your account.", description: "Request a public certificate or import one." }}
        columns={[
          { id: "cn", header: "Common name", isRowHeader: true, sortingField: "DomainName", cell: (c) => <Link href={`#/acm/certificates/view?arn=${encodeURIComponent(c.CertificateArn)}`} onFollow={follow}>{c.DomainName}</Link> },
          { id: "st", header: "Status", cell: (c) => <Status s={c.Status} /> }, { id: "ka", header: "Key algorithm", cell: (c) => c.KeyAlgorithm }, { id: "ty", header: "Type", cell: (c) => TYPE[c.Type] || c.Type },
          { id: "iu", header: "In use", cell: (c) => (c.InUse ? "Yes" : "No") }, { id: "re", header: "Renewal eligibility", cell: (c) => (c.RenewalEligibility === "ELIGIBLE" ? "Eligible" : "Ineligible") },
          { id: "na", header: "Not after", cell: (c) => when(c.NotAfter) }, { id: "id", header: "Certificate ID", cell: (c) => certId(c.CertificateArn) }]}
        actions={<SpaceBetween direction="horizontal" size="xs"><Button disabled={!sel.length} onClick={() => setDel(true)}>Delete</Button><Button onClick={() => setImp(true)}>Import</Button><Button variant="primary" onClick={() => setReq(true)}>Request</Button></SpaceBetween>} />
      <RequestDlg visible={req} onDismiss={() => setReq(false)} done={open} />
      <ImportDlg visible={imp} onDismiss={() => setImp(false)} done={open} />
      <DeleteModal visible={del} onDismiss={() => setDel(false)} resourceType="certificate" names={sel.map((c) => c.DomainName)}
        onConfirm={async () => { await api.del(sel[0].CertificateArn); notify.success("Deleted certificate."); setSel([]); t.reload(); }} />
    </>
  );
}

/* ── Private CAs ─────────────────────────────────────────────────────────── */
const CA_ALGS = [["RSA_2048", "SHA256WITHRSA"], ["RSA_4096", "SHA512WITHRSA"], ["EC_prime256v1", "SHA256WITHECDSA"], ["EC_secp384r1", "SHA384WITHECDSA"]];
const CA_STATUS = { ACTIVE: "success", PENDING_CERTIFICATE: "pending", DISABLED: "stopped", DELETED: "stopped", EXPIRED: "error", FAILED: "error", CREATING: "in-progress" };

function CreateCaDlg({ visible, onDismiss, done }) {
  const [f, setF] = useState({ cn: "", org: "", alg: "RSA_2048", years: "10", bucket: "" });
  return (
    <Dlg title="Create and activate a root CA" cta="Create CA" size="large" visible={visible} onDismiss={onDismiss} onSubmit={async () => {
      if (!f.cn.trim()) throw new Error("Common name is required.");
      const arn = await api.createAndActivateRoot({ cn: f.cn.trim(), org: f.org.trim(), alg: f.alg, sig: CA_ALGS.find((a) => a[0] === f.alg)[1], years: Number(f.years) || 10, crlBucket: f.bucket.trim() });
      done(`Created root CA ${certId(arn)}.`); }}>
      <Alert type="info">Vyomi runs the AWS bootstrap in one step: create the CA (pending certificate), read its CSR, issue the root certificate with the RootCACertificate template and import it. Subordinate CAs, other templates and revocation are available through the ACM PCA API and CLI.</Alert>
      <FormField label="Common name (CN)"><Input ariaLabel="Common name" value={f.cn} onChange={({ detail }) => setF({ ...f, cn: detail.value })} /></FormField>
      <FormField label="Organization (O) - optional"><Input ariaLabel="Organization" value={f.org} onChange={({ detail }) => setF({ ...f, org: detail.value })} /></FormField>
      <FormField label="Key algorithm"><Select ariaLabel="Key algorithm" selectedOption={{ value: f.alg, label: f.alg }} options={CA_ALGS.map(([v]) => ({ value: v, label: v }))} onChange={({ detail }) => setF({ ...f, alg: detail.selectedOption.value })} /></FormField>
      <FormField label="Validity (years)"><Input ariaLabel="Validity in years" inputMode="numeric" value={f.years} onChange={({ detail }) => setF({ ...f, years: detail.value })} /></FormField>
      <FormField label="CRL S3 bucket - optional" description="An existing simulator S3 bucket. The CRL is written to crl/<ca-id>.crl on activation and on every revocation."><Input ariaLabel="CRL bucket" value={f.bucket} onChange={({ detail }) => setF({ ...f, bucket: detail.value })} /></FormField>
    </Dlg>
  );
}

export function CertificateAuthorities() {
  const notify = useNotify();
  const t = useAsync(() => api.listCAs(), []);
  const [sel, setSel] = useState([]);
  const [create, setCreate] = useState(false);
  const [del, setDel] = useState(false);
  const [view, setView] = useState(null);
  const ca = sel[0];
  const act = async (fn, msg) => { try { await fn(); notify.success(msg); setSel([]); t.reload(); } catch (e) { notify.error(e.message); } };
  const detail = useAsync(() => (view ? Promise.all([api.describeCA(view), api.caCert(view)]) : Promise.resolve(null)), [view]);
  return (
    <>
      <ResourceTable resourceName="Private certificate authorities" items={t.data || []} loading={t.loading} error={t.error} onRefresh={t.reload} trackBy="Arn" selectionType="single" selectedItems={sel} onSelectionChange={setSel}
        filterPlaceholder="Find private CAs" empty={{ title: "No private certificate authorities", description: "Create a root CA to issue private certificates and sign ACM private certificates." }}
        columns={[
          { id: "n", header: "Subject", isRowHeader: true, cell: (c) => <Button variant="inline-link" onClick={() => setView(c.Arn)}>{c.CertificateAuthorityConfiguration?.Subject?.CommonName || certId(c.Arn)}</Button> },
          { id: "s", header: "Status", cell: (c) => <StatusIndicator type={CA_STATUS[c.Status] || "info"}>{c.Status}</StatusIndicator> }, { id: "t", header: "Type", cell: (c) => c.Type },
          { id: "k", header: "Key algorithm", cell: (c) => c.CertificateAuthorityConfiguration?.KeyAlgorithm }, { id: "na", header: "Not after", cell: (c) => when(c.NotAfter) }, { id: "id", header: "CA ID", cell: (c) => certId(c.Arn) }]}
        actions={<SpaceBetween direction="horizontal" size="xs">
          <Button disabled={!ca || ca.Status !== "ACTIVE"} onClick={() => act(() => api.updateCA({ CertificateAuthorityArn: ca.Arn, CertificateAuthorityStatus: "DISABLED" }), "Disabled the CA.")}>Disable</Button>
          <Button disabled={!ca || ca.Status !== "DISABLED"} onClick={() => act(() => api.updateCA({ CertificateAuthorityArn: ca.Arn, CertificateAuthorityStatus: "ACTIVE" }), "Enabled the CA.")}>Enable</Button>
          <Button disabled={!ca || ca.Status !== "DELETED"} onClick={() => act(() => api.restoreCA(ca.Arn), "Restored the CA.")}>Restore</Button>
          <Button disabled={!ca || !["DISABLED", "PENDING_CERTIFICATE"].includes(ca.Status)} onClick={() => setDel(true)}>Delete</Button>
          <Button variant="primary" onClick={() => setCreate(true)}>Create CA</Button></SpaceBetween>} />
      <CreateCaDlg visible={create} onDismiss={() => setCreate(false)} done={(m) => { notify.success(m); setCreate(false); t.reload(); }} />
      <DeleteModal visible={del} onDismiss={() => setDel(false)} resourceType="certificate authority" names={sel.map((c) => c.CertificateAuthorityConfiguration?.Subject?.CommonName || certId(c.Arn))}
        onConfirm={async () => { await api.deleteCA(ca.Arn, 7); notify.success("Scheduled the CA for deletion (restorable for 7 days)."); setSel([]); t.reload(); }} />
      <Modal visible={!!view} onDismiss={() => setView(null)} size="large" header="Certificate authority" footer={<Box float="right"><Button onClick={() => setView(null)}>Close</Button></Box>}>
        <SpaceBetween size="m"><ErrorAlert error={detail.error} />
          {detail.data && detail.data[0] && <KeyValue title="Details" columns={3} items={[["ARN", detail.data[0].Arn], ["Type", detail.data[0].Type], ["Status", detail.data[0].Status], ["Serial", detail.data[0].Serial || "-"], ["Not before", when(detail.data[0].NotBefore)], ["Not after", when(detail.data[0].NotAfter)],
            ["CRL", detail.data[0].RevocationConfiguration?.CrlConfiguration?.Enabled ? `Enabled (s3://${detail.data[0].RevocationConfiguration.CrlConfiguration.S3BucketName})` : "Disabled"], ["OCSP", detail.data[0].RevocationConfiguration?.OcspConfiguration?.Enabled ? "Enabled" : "Disabled"], ["Key storage", detail.data[0].KeyStorageSecurityStandard]]} />}
          {detail.data && detail.data[1]?.Certificate && <FormField label="CA certificate"><Textarea ariaLabel="CA certificate" readOnly rows={8} value={detail.data[1].Certificate} /></FormField>}
        </SpaceBetween></Modal>
    </>
  );
}

export function CertificateDetail() {
  const { query } = useRoute();
  const notify = useNotify();
  const arn = query.arn;
  const d = useAsync(() => api.describe(arn), [arn]);
  const tags = useAsync(() => api.listTags(arn), [arn]);
  const [tag, setTag] = useState({ k: "", v: "" });
  if (d.error) return <ErrorAlert error={d.error} />;
  const c = d.data;
  const dvo = c?.DomainValidationOptions || [];
  return (
    <ContentLayout header={<Header variant="h1" actions={<Button onClick={() => navigate("acm", "certificates")}>Back to certificates</Button>}>{c ? c.DomainName : certId(arn)}</Header>}>
      {c && <SpaceBetween size="l">
        {c.Status === "PENDING_VALIDATION" && <Alert type="warning" header="Pending validation" action={<Button onClick={async () => { try { await api.approve(arn); notify.success("Validation approved."); d.reload(); } catch (e) { notify.error(e.message); } }}>Approve validation (simulator)</Button>}>
          Create the CNAME records shown under Domains in your DNS configuration (DNS validation), or approve the validation email. ACM issues the certificate once validation succeeds. Vyomi does not query real DNS: DNS-validated certificates issue after a short simulated propagation delay, or use Approve validation.</Alert>}
        <KeyValue title="Certificate status" columns={3} items={[["Identifier", certId(arn)], ["ARN", c.CertificateArn], ["Type", TYPE[c.Type] || c.Type], ["Status", <Status s={c.Status} />], ["Detailed status", c.FailureReason || "-"],
          ["Domain name", c.DomainName], ["Renewal eligibility", c.RenewalEligibility === "ELIGIBLE" ? "Eligible" : "Ineligible"], ["In use", (c.InUseBy || []).length ? (c.InUseBy || []).join(", ") : "No"]]} />
        <KeyValue title="Details" columns={3} items={[["Serial number", c.Serial || "-"], ["Key algorithm", c.KeyAlgorithm], ["Signature algorithm", c.SignatureAlgorithm || "-"], ["Issuer", c.Issuer || "-"],
          ["Requested at", when(c.CreatedAt)], ["Issued at", when(c.IssuedAt || c.ImportedAt)], ["Not before", when(c.NotBefore)], ["Not after", when(c.NotAfter)],
          ["Export", c.Options?.Export === "ENABLED" ? "Enabled" : "Disabled"], ["Certificate transparency logging", c.Options?.CertificateTransparencyLoggingPreference || "-"]]} />
        {c.RenewalSummary && <KeyValue title="Renewal" columns={3} items={[["Renewal status", c.RenewalSummary.RenewalStatus], ["Updated", when(c.RenewalSummary.UpdatedAt)]]} />}
        <Tabs tabs={[
          { id: "domains", label: "Domains", content: <Table variant="container" header={<Header variant="h2">Domains ({dvo.length})</Header>} items={dvo} empty={<Box textAlign="center">No validation records (imported and private certificates need none).</Box>}
            columnDefinitions={[{ id: "d", header: "Domain", cell: (o) => o.DomainName }, { id: "s", header: "Status", cell: (o) => <Status s={o.ValidationStatus} /> }, { id: "m", header: "Validation method", cell: (o) => (o.ValidationMethod === "EMAIL" ? "Email" : "DNS") },
              { id: "n", header: "CNAME name", cell: (o) => o.ResourceRecord?.Name || (o.ValidationEmails || []).join(", ") || "-" }, { id: "v", header: "CNAME value", cell: (o) => o.ResourceRecord?.Value || "-" }]} /> },
          { id: "tags", label: "Tags", content: <Table variant="container" header={<Header variant="h2" actions={<SpaceBetween direction="horizontal" size="xs"><Input ariaLabel="Tag key" placeholder="Key" value={tag.k} onChange={({ detail }) => setTag({ ...tag, k: detail.value })} />
              <Input ariaLabel="Tag value" placeholder="Value" value={tag.v} onChange={({ detail }) => setTag({ ...tag, v: detail.value })} />
              <Button onClick={async () => { try { await api.addTags(arn, [{ Key: tag.k, Value: tag.v }]); setTag({ k: "", v: "" }); tags.reload(); } catch (e) { notify.error(e.message); } }}>Add tag</Button></SpaceBetween>}>Tags</Header>}
            items={tags.data || []} empty={<Box textAlign="center">No tags</Box>}
            columnDefinitions={[{ id: "k", header: "Key", cell: (x) => x.Key }, { id: "v", header: "Value", cell: (x) => x.Value ?? "" },
              { id: "a", header: "", cell: (x) => <Button variant="inline-link" onClick={async () => { await api.removeTags(arn, [{ Key: x.Key }]); tags.reload(); }}>Remove</Button> }]} /> },
        ]} />
      </SpaceBetween>}
    </ContentLayout>
  );
}

/* ── Settings ────────────────────────────────────────────────────────────── */
export function Settings() {
  const notify = useNotify();
  const cfg = useAsync(() => api.getConfig(), []);
  const [edit, setEdit] = useState(false);
  const [days, setDays] = useState("45");
  const cur = cfg.data?.ExpiryEvents?.DaysBeforeExpiry;
  return (
    <ContentLayout header={<Header variant="h1">Settings</Header>}>
      <SpaceBetween size="l">
        <ErrorAlert error={cfg.error} />
        <KeyValue title="Expiration events" columns={3} actions={<Button onClick={() => { setDays(String(cur ?? 45)); setEdit(true); }}>Edit</Button>}
          items={[["Days before expiry", cur === undefined ? "-" : `${cur} days`], ["Frequency", "Daily, until the certificate is renewed, reimported, or expires"], ["Region", "US East (N. Virginia) (us-east-1)"]]} />
        <Alert type="info">Lifecycle management across an AWS Organization and ACME endpoints are not simulated. AWS Private CA is under Private CAs.</Alert>
      </SpaceBetween>
      <Dlg title="Edit expiration events" cta="Save" visible={edit} onDismiss={() => setEdit(false)} onSubmit={async () => { await api.putConfig(Number(days)); notify.success("Saved expiration events."); setEdit(false); cfg.reload(); }}>
        <FormField label="Days before expiry" description="1 to 45 days."><Input ariaLabel="Days before expiry" inputMode="numeric" value={days} onChange={({ detail }) => setDays(detail.value)} /></FormField>
      </Dlg>
    </ContentLayout>
  );
}
