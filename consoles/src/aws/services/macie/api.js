/* Amazon Macie2 over its native REST-JSON wire (SigV4 scope `macie2`) -> core/macie_core.py. */
import { awsRest } from "../../../common/wire.js";

const R = (method, path, opts) => awsRest("macie2", method, path, opts);
const enc = encodeURIComponent;

export const getSession = () => R("GET", "/macie").catch((e) => (e.status === 403 || /not enabled/i.test(e.message || "") ? null : Promise.reject(e)));
export const enable = (b = {}) => R("POST", "/macie", { body: b });
export const disable = () => R("DELETE", "/macie");
export const listBuckets = (criteria) => R("POST", "/datasources/s3", { body: { criteria, maxResults: 500 } }).then((r) => r.buckets || []);
export const bucketStats = () => R("POST", "/datasources/s3/statistics", { body: {} });
export const listJobs = () => R("POST", "/jobs/list", { body: {} }).then((r) => r.items || []);
export const getJob = (id) => R("GET", `/jobs/${enc(id)}`);
export const createJob = (b) => R("POST", "/jobs", { body: b });
export const updateJob = (id, jobStatus) => R("PATCH", `/jobs/${enc(id)}`, { body: { jobStatus } });
export const listFindings = (criterion) => R("POST", "/findings", { body: { findingCriteria: { criterion: criterion || {} }, maxResults: 200 } })
  .then((r) => (r.findingIds?.length ? R("POST", "/findings/describe", { body: { findingIds: r.findingIds } }).then((d) => d.findings || []) : []));
export const findingStats = (groupBy) => R("POST", "/findings/statistics", { body: { groupBy } }).then((r) => r.countsByGroup || []);
export const sampleFindings = () => R("POST", "/findings/sample", { body: {} });
export const listCdis = () => R("POST", "/custom-data-identifiers/list", { body: {} }).then((r) => r.items || []);
export const getCdi = (id) => R("GET", `/custom-data-identifiers/${enc(id)}`);
export const createCdi = (b) => R("POST", "/custom-data-identifiers", { body: b });
export const deleteCdi = (id) => R("DELETE", `/custom-data-identifiers/${enc(id)}`);
export const managedIds = () => R("POST", "/managed-data-identifiers/list", { body: {} }).then((r) => r.items || []);
export const advanceClock = (seconds = 60) => R("POST", "/vyomi/clock/advance", { body: { seconds } });
export const archiveFindings = (findingIds, archived) => R("POST", "/vyomi/findings/archive", { body: { findingIds, archived } });
export const listFilters = () => R("GET", "/findingsfilters").then((r) => r.findingsFilterListItems || []);
export const getFilter = (id) => R("GET", `/findingsfilters/${enc(id)}`);
export const createFilter = (b) => R("POST", "/findingsfilters", { body: b });
export const updateFilter = (id, b) => R("PATCH", `/findingsfilters/${enc(id)}`, { body: b });
export const deleteFilter = (id) => R("DELETE", `/findingsfilters/${enc(id)}`);
export const discovery = () => R("GET", "/automated-discovery/configuration");
export const setDiscovery = (status) => R("PUT", "/automated-discovery/configuration", { body: { status } });
export const testCdi = (b) => R("POST", "/custom-data-identifiers/test", { body: b });
