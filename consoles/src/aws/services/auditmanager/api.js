/* AWS Audit Manager over its native REST-JSON wire (SigV4 scope `auditmanager`) -> core/auditmanager_core.py. */
import { awsRest } from "../../../common/wire.js";

const R = (method, path, opts) => awsRest("auditmanager", method, path, opts);
const enc = encodeURIComponent;

export const status = () => R("GET", "/account/status").then((r) => r.status);
export const register = () => R("POST", "/account/registerAccount", { body: {} });
export const deregister = () => R("POST", "/account/deregisterAccount", { body: {} });
export const listFrameworks = (type) => R("GET", "/assessmentFrameworks", { query: { frameworkType: type } }).then((r) => r.frameworkMetadataList || []);
export const getFramework = (id) => R("GET", `/assessmentFrameworks/${enc(id)}`).then((r) => r.framework);
export const listControls = (type) => R("GET", "/controls", { query: { controlType: type } }).then((r) => r.controlMetadataList || []);
export const getControl = (id) => R("GET", `/controls/${enc(id)}`).then((r) => r.control);
export const listAssessments = () => R("GET", "/assessments").then((r) => r.assessmentMetadata || []);
export const getAssessment = (id) => R("GET", `/assessments/${enc(id)}`).then((r) => r.assessment);
export const createAssessment = (b) => R("POST", "/assessments", { body: b }).then((r) => r.assessment);
export const setAssessmentStatus = (id, s) => R("PUT", `/assessments/${enc(id)}/status`, { body: { status: s } });
export const deleteAssessment = (id) => R("DELETE", `/assessments/${enc(id)}`);
export const evidenceFolders = (id) => R("GET", `/assessments/${enc(id)}/evidenceFolders`).then((r) => r.evidenceFolders || []);
export const evidence = (id, cs, folder) => R("GET", `/assessments/${enc(id)}/controlSets/${enc(cs)}/evidenceFolders/${enc(folder)}/evidence`).then((r) => r.evidence || []);
export const listReports = () => R("GET", "/assessmentReports").then((r) => r.assessmentReports || []);
export const createReport = (id, name) => R("POST", `/assessments/${enc(id)}/reports`, { body: { name } }).then((r) => r.assessmentReport);
export const importManualEvidence = (id, cs, ctl, manualEvidence) => R("POST", `/assessments/${enc(id)}/controlSets/${enc(cs)}/controls/${enc(ctl)}/evidence`, { body: { manualEvidence } });
export const setControlSetStatus = (id, cs, status) => R("PUT", `/assessments/${enc(id)}/controlSets/${enc(cs)}/status`, { body: { status } });
export const listDelegations = () => R("GET", "/delegations").then((r) => r.delegations || []);
export const deleteReport = (id, rid) => R("DELETE", `/assessments/${enc(id)}/reports/${enc(rid)}`);
export const reportUrl = (id, rid) => R("GET", `/assessments/${enc(id)}/reports/${enc(rid)}/url`).then((r) => r.preSignedUrl);
