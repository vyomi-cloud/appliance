/* Cloud Armor (compute v1), Access Context Manager / VPC Service Controls (v1) and IAP (v1) over the NATIVE REST APIs, plus the
 * Vyomi evaluate extensions (core/gcp_security_core.py). */
import { restJson } from "../../../../common/wire.js";
import { getProject } from "../../../project.js";

const e = encodeURIComponent;
const armor = () => `/compute/v1/projects/${e(getProject())}/global/securityPolicies`;

export const listPolicies = async () => (await restJson("GET", armor())).items || [];
export const evaluateArmor = (name, request, now) => restJson("POST", `${armor()}/${e(name)}/evaluate`, { body: { request, ...(now ? { now } : {}) } });
export const listAccessPolicies = async () => (await restJson("GET", "/v1/accessPolicies")).accessPolicies || [];
export const listPerimeters = async (policy) => (await restJson("GET", `/v1/${policy}/servicePerimeters`)).servicePerimeters || [];
export const listLevels = async (policy) => (await restJson("GET", `/v1/${policy}/accessLevels`)).accessLevels || [];
export const evaluateAccess = (policy, call) => restJson("POST", `/v1/${policy}:evaluateAccess`, { body: { call } });
export const evaluateIap = (resource, body) => restJson("POST", `/v1/${resource}:evaluate`, { body });

/* Wave 2: live enforcement output + load-balancer request tester + Private CA (CA Service v1). */
const lb = () => `/v1/vyomi/lb/projects/${e(getProject())}/backendServices`;
export const listBackendServices = async () => (await restJson("GET", `/compute/v1/projects/${e(getProject())}/global/backendServices`)).items || [];
export const lbRequest = (name, request) => restJson("POST", `${lb()}/${e(name)}:request`, { body: { request } });
export const listViolations = async () => {
  const p = getProject();
  const logName = `projects/${p}/logs/cloudaudit.googleapis.com%2Fpolicy`;
  return (await restJson("POST", "/v2/entries:list", { body: { resourceNames: [`projects/${p}`], filter: `logName="${logName}"`, orderBy: "timestamp desc", pageSize: 50 } })).entries || [];
};
const ca = (loc) => `/v1/projects/${e(getProject())}/locations/${e(loc)}`;
export const listCaPools = async (loc) => (await restJson("GET", `${ca(loc)}/caPools`)).caPools || [];
export const listAuthorities = async (pool) => (await restJson("GET", `/v1/${pool}/certificateAuthorities`)).certificateAuthorities || [];
export const listCertificates = async (pool) => (await restJson("GET", `/v1/${pool}/certificates`)).certificates || [];
export const caAction = (name, verb) => restJson("POST", `/v1/${name}:${verb}`, { body: {} });
export const revokeCertificate = (name, reason) => restJson("POST", `/v1/${name}:revoke`, { body: { reason } });
