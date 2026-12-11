/* AWS Signer over its native REST-JSON wire (SigV4 scope `signer`) -> core/signer_core.py. The signature is a labelled HMAC stand-in. */
import { awsRest } from "../../../common/wire.js";

const R = (method, path, opts) => awsRest("signer", method, path, opts);
const enc = encodeURIComponent;

export const listPlatforms = () => R("GET", "/signing-platforms").then((r) => r.platforms || []);
export const listProfiles = () => R("GET", "/signing-profiles", { query: { includeCanceled: "true" } }).then((r) => r.profiles || []);
export const getProfile = (n) => R("GET", `/signing-profiles/${enc(n)}`);
export const putProfile = (n, b) => R("PUT", `/signing-profiles/${enc(n)}`, { body: b });
export const cancelProfile = (n) => R("DELETE", `/signing-profiles/${enc(n)}`);
export const revokeProfile = (n, reason) => R("PUT", `/signing-profiles/${enc(n)}/revoke`, { body: { reason, effectiveTime: Math.floor(Date.now() / 1000) } });
export const listJobs = () => R("GET", "/signing-jobs").then((r) => r.jobs || []);
export const getJob = (id) => R("GET", `/signing-jobs/${enc(id)}`);
export const startJob = (b) => R("POST", "/signing-jobs", { body: { clientRequestToken: `console-${Date.now()}`, ...b } });
export const revokeJob = (id, reason) => R("PUT", `/signing-jobs/${enc(id)}/revoke`, { body: { reason } });
export const listPermissions = (n) => R("GET", `/signing-profiles/${enc(n)}/permissions`);
export const addPermission = (n, b) => R("POST", `/signing-profiles/${enc(n)}/permissions`, { body: b });
export const removePermission = (n, id, revisionId) => R("DELETE", `/signing-profiles/${enc(n)}/permissions/${enc(id)}`, { query: { revisionId } });
export const codeSigningConfigs = (n) => R("GET", `/vyomi/signing-profiles/${enc(n)}/code-signing-configs`);
