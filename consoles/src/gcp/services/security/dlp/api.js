/* Sensitive Data Protection over the NATIVE dlp.googleapis.com v2 REST API (core/gcp_dlp_core.py). */
import { restJson } from "../../../../common/wire.js";
import { getProject } from "../../../project.js";

const p = () => `/v2/projects/${encodeURIComponent(getProject())}`;
export const inspect = (item, inspectConfig) => restJson("POST", `${p()}/content:inspect`, { body: { item, inspectConfig } });
export const deidentify = (item, deidentifyConfig, inspectConfig) => restJson("POST", `${p()}/content:deidentify`, { body: { item, deidentifyConfig, inspectConfig } });
export const listInfoTypes = async () => (await restJson("GET", "/v2/infoTypes")).infoTypes || [];
export const listInspectTemplates = async () => (await restJson("GET", `${p()}/inspectTemplates`)).inspectTemplates || [];
export const createInspectTemplate = (templateId, inspectTemplate) => restJson("POST", `${p()}/inspectTemplates`, { body: { templateId, inspectTemplate } });
export const listDeidentifyTemplates = async () => (await restJson("GET", `${p()}/deidentifyTemplates`)).deidentifyTemplates || [];
export const deleteTemplate = (name) => restJson("DELETE", `/v2/${name}`);
export const listJobs = async () => (await restJson("GET", `${p()}/dlpJobs`)).jobs || [];
export const createJob = (jobId, inspectJob) => restJson("POST", `${p()}/dlpJobs`, { body: { jobId, inspectJob } });
export const jobFindings = async (name) => (await restJson("GET", `/v2/${name}/vyomiFindings`)).findings || [];
export const deleteJob = (name) => restJson("DELETE", `/v2/${name}`);
export const listTriggers = async () => (await restJson("GET", `${p()}/jobTriggers`)).jobTriggers || [];
export const activateTrigger = (name) => restJson("POST", `/v2/${name}:activate`, { body: {} });
export const deleteTrigger = (name) => restJson("DELETE", `/v2/${name}`);
