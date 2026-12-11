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
