/* AWS Security Incident Response over its native rest-json wire (SigV4 scope `security-ir`, /v1/...) -> core/securityir_core.py. */
import { awsRest } from "../../../common/wire.js";

const R = (m, p, o) => awsRest("security-ir", m, p, o);
const enc = encodeURIComponent;
export const STATUS_FLOW = ["Submitted", "Detection and Analysis", "Containment, Eradication and Recovery", "Post-incident Activities"];

export const memberships = () => R("POST", "/v1/memberships", { body: {} }).then((r) => r.items || []);
export const membership = (id) => R("GET", `/v1/membership/${enc(id)}`);
export const activeMembership = async () => { const m = (await memberships()).find((x) => x.membershipStatus === "Active"); return m ? membership(m.membershipId) : null; };
export const createMembership = (body) => R("POST", "/v1/membership", { body });
export const updateMembership = (id, body) => R("PUT", `/v1/membership/${enc(id)}/update-membership`, { body });
export const cancelMembership = (id) => R("PUT", `/v1/membership/${enc(id)}`, { body: {} });

export const cases = async () => { const out = []; let t; do { const r = await R("POST", "/v1/list-cases", { body: { maxResults: 25, ...(t ? { nextToken: t } : {}) } }); out.push(...(r.items || [])); t = r.nextToken; } while (t); return out; };
export const getCase = (id) => R("GET", `/v1/cases/${enc(id)}/get-case`);
export const createCase = (body) => R("POST", "/v1/create-case", { body });
export const updateCase = (id, body) => R("POST", `/v1/cases/${enc(id)}/update-case`, { body });
export const setStatus = (id, caseStatus) => R("POST", `/v1/cases/${enc(id)}/update-case-status`, { body: { caseStatus } });
export const closeCase = (id) => R("POST", `/v1/cases/${enc(id)}/close-case`, { body: {} });
export const setResolver = (id, resolverType) => R("POST", `/v1/cases/${enc(id)}/update-resolver-type`, { body: { resolverType } });
export const comments = (id) => R("POST", `/v1/cases/${enc(id)}/list-comments`, { body: { maxResults: 100 } }).then((r) => r.items || []);
export const addComment = (id, body) => R("POST", `/v1/cases/${enc(id)}/create-comment`, { body: { body } });
export const editComment = (id, cid, body) => R("PUT", `/v1/cases/${enc(id)}/update-case-comment/${enc(cid)}`, { body: { body } });
export const edits = (id) => R("POST", `/v1/cases/${enc(id)}/list-case-edits`, { body: { maxResults: 100 } }).then((r) => r.items || []);
export const uploadUrl = (id, fileName, contentLength) => R("POST", `/v1/cases/${enc(id)}/get-presigned-url`, { body: { fileName, contentLength } });
export const downloadUrl = (id, att) => R("GET", `/v1/cases/${enc(id)}/get-presigned-url/${enc(att)}`);
/* Vyomi-only: the simulator has no AWS responders; this records a labelled, simulated acknowledgement of an AWS-resolved case. */
export const acknowledge = (id) => R("POST", `/v1/vyomi/cases/${enc(id)}/acknowledge`, { body: {} });
