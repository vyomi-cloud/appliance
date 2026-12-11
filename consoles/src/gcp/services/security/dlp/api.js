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
// "project.dataset.table" -> BigQuery source; anything else is a gs:// location
export const sourceConfig = (src) => {
  if (/^gs:\/\//.test(src)) return { cloudStorageOptions: { fileSet: { url: src } } };
  const [projectId, datasetId, tableId] = src.split(".");
  return { bigQueryOptions: { tableReference: { projectId, datasetId, tableId } } };
};
export const createRiskJob = (jobId, kind, table, quasi, sensitive) => {
  const [projectId, datasetId, tableId] = table.split(".");
  const quasiIds = quasi.split(",").map((s) => s.trim()).filter(Boolean).map((name) => ({ name }));
  const privacyMetric = kind === "l" ? { lDiversityConfig: { quasiIds, sensitiveAttribute: { name: sensitive } } } : { kAnonymityConfig: { quasiIds } };
  return restJson("POST", `${p()}/dlpJobs`, { body: { jobId, riskJob: { privacyMetric, sourceTable: { projectId, datasetId, tableId } } } });
};
const L = () => `${p()}/locations/global`;
export const listDiscoveryConfigs = async () => (await restJson("GET", `${L()}/discoveryConfigs`)).discoveryConfigs || [];
export const createDiscoveryConfig = (configId, targets) => restJson("POST", `${L()}/discoveryConfigs`, { body: { configId, discoveryConfig: { targets } } });
export const setDiscoveryStatus = (name, status) => restJson("PATCH", `/v2/${name}`, { body: { discoveryConfig: { status }, updateMask: "status" } });
export const deleteDiscoveryConfig = (name) => restJson("DELETE", `/v2/${name}`);
export const listTableProfiles = async () => (await restJson("GET", `${L()}/tableDataProfiles`)).tableDataProfiles || [];
export const listColumnProfiles = async () => (await restJson("GET", `${L()}/columnDataProfiles`)).columnDataProfiles || [];
export const listFileStoreProfiles = async () => (await restJson("GET", `${L()}/fileStoreDataProfiles`)).fileStoreDataProfiles || [];
export const finishJob = (name) => restJson("POST", `/v2/${name}:finish`, { body: {} });
export const jobFindings = async (name) => (await restJson("GET", `/v2/${name}/vyomiFindings`)).findings || [];
export const deleteJob = (name) => restJson("DELETE", `/v2/${name}`);
export const listTriggers = async () => (await restJson("GET", `${p()}/jobTriggers`)).jobTriggers || [];
export const activateTrigger = (name) => restJson("POST", `/v2/${name}:activate`, { body: {} });
export const deleteTrigger = (name) => restJson("DELETE", `/v2/${name}`);
