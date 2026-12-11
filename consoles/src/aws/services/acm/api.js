/* AWS Certificate Manager over its native JSON 1.1 wire (SigV4 scope `acm`, X-Amz-Target CertificateManager.*) -> core/acm_core.py. */
import { awsJson } from "../../../common/wire.js";

const J = (op, body) => awsJson("acm", `CertificateManager.${op}`, body || {}, { version: "1.1" });

export const listCertificates = async () => {
  const out = []; let token;
  do { const r = await J("ListCertificates", { MaxItems: 1000, ...(token ? { NextToken: token } : {}) }); out.push(...(r.CertificateSummaryList || [])); token = r.NextToken; } while (token);
  return out;
};
export const describe = (arn) => J("DescribeCertificate", { CertificateArn: arn }).then((r) => r.Certificate);
export const request = (b) => J("RequestCertificate", b).then((r) => r.CertificateArn);
export const importCert = (b) => J("ImportCertificate", b).then((r) => r.CertificateArn);
export const del = (arn) => J("DeleteCertificate", { CertificateArn: arn });
export const listTags = (arn) => J("ListTagsForCertificate", { CertificateArn: arn }).then((r) => r.Tags || []);
export const addTags = (arn, Tags) => J("AddTagsToCertificate", { CertificateArn: arn, Tags });
export const removeTags = (arn, Tags) => J("RemoveTagsFromCertificate", { CertificateArn: arn, Tags });
export const getConfig = () => J("GetAccountConfiguration");
export const putConfig = (days) => J("PutAccountConfiguration", { IdempotencyToken: `c${Date.now()}`, ExpiryEvents: { DaysBeforeExpiry: days } });
export const approve = (arn) => J("VyomiApproveCertificate", { CertificateArn: arn });
export const updateOptions = (arn, Options) => J("UpdateCertificateOptions", { CertificateArn: arn, Options });
export const expiryReport = () => J("VyomiGetExpiryReport").then((r) => r.Certificates || []);

/* AWS Private CA over its native JSON 1.1 wire (SigV4 scope `acm-pca`, X-Amz-Target ACMPrivateCA.*) -> core/acm_pca_core.py. */
const P = (op, body) => awsJson("acm-pca", `ACMPrivateCA.${op}`, body || {}, { version: "1.1" });
export const listCAs = async () => {
  const out = []; let token;
  do { const r = await P("ListCertificateAuthorities", { MaxResults: 1000, ...(token ? { NextToken: token } : {}) }); out.push(...(r.CertificateAuthorities || [])); token = r.NextToken; } while (token);
  return out;
};
export const describeCA = (arn) => P("DescribeCertificateAuthority", { CertificateAuthorityArn: arn }).then((r) => r.CertificateAuthority);
export const caCert = (arn) => P("GetCertificateAuthorityCertificate", { CertificateAuthorityArn: arn }).catch(() => ({}));
export const createCA = (b) => P("CreateCertificateAuthority", b).then((r) => r.CertificateAuthorityArn);
export const caCsr = (arn) => P("GetCertificateAuthorityCsr", { CertificateAuthorityArn: arn }).then((r) => r.Csr);
export const issue = (b) => P("IssueCertificate", b).then((r) => r.CertificateArn);
export const getIssued = (CertificateAuthorityArn, CertificateArn) => P("GetCertificate", { CertificateAuthorityArn, CertificateArn });
export const importCACert = (b) => P("ImportCertificateAuthorityCertificate", b);
export const updateCA = (b) => P("UpdateCertificateAuthority", b);
export const deleteCA = (arn, days) => P("DeleteCertificateAuthority", { CertificateAuthorityArn: arn, PermanentDeletionTimeInDays: days || 7 });
export const restoreCA = (arn) => P("RestoreCertificateAuthority", { CertificateAuthorityArn: arn });
export const revoke = (CertificateAuthorityArn, CertificateSerial, RevocationReason) => P("RevokeCertificate", { CertificateAuthorityArn, CertificateSerial, RevocationReason });
const b64 = (s) => btoa(unescape(encodeURIComponent(s)));
/* Create a ROOT CA and activate it the way AWS does: CSR -> self-issue with RootCACertificate/V1 -> import. */
export async function createAndActivateRoot({ cn, org, alg, sig, years, crlBucket }) {
  const arn = await createCA({ CertificateAuthorityType: "ROOT", CertificateAuthorityConfiguration: { KeyAlgorithm: alg, SigningAlgorithm: sig, Subject: { Organization: org || undefined, CommonName: cn } },
    ...(crlBucket ? { RevocationConfiguration: { CrlConfiguration: { Enabled: true, S3BucketName: crlBucket, ExpirationInDays: 7 } } } : {}) });
  const csr = await caCsr(arn);
  const cert = await issue({ CertificateAuthorityArn: arn, Csr: b64(csr), SigningAlgorithm: sig, TemplateArn: "arn:aws:acm-pca:::template/RootCACertificate/V1", Validity: { Type: "YEARS", Value: years || 10 } });
  const got = await getIssued(arn, cert);
  await importCACert({ CertificateAuthorityArn: arn, Certificate: b64(got.Certificate) });
  return arn;
}
