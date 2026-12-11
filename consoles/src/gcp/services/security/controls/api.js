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
