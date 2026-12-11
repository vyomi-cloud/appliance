/* Microsoft Purview over the native wire (core/azure_purview_core.py).
 *   Control plane: ARM  Microsoft.Purview/accounts
 *   Data plane:    {acct}.[catalog|scan.]purview.azure.com  /account/collections, /datasources, /scanrulesets, /classificationrules,
 *                  /catalog/api/atlas/v2/glossary, /catalog/api/search/query; the account is named by the x-vyomi-purview header. */
import { restJson } from "../../../common/wire.js";
import { armType, parseId } from "../../kit/arm.js";

export const ARM = armType("Microsoft.Purview", "accounts", "2021-12-01");
const shape = (v) => ({ ...v, resourceGroup: parseId(v.id).resourceGroup });
export const listAccounts = async () => (await ARM.list()).map(shape);
export const getAccount = async (rg, name) => shape(await ARM.get(rg, name));
export const createAccount = (rg, name, location) => ARM.put(rg, name, { location });
export const deleteAccount = (rg, name) => ARM.remove(rg, name);

const dp = (acct, method, path, body, query) => restJson(method, path, { query: { "api-version": "2022-07-01-preview", ...(query || {}) }, body, headers: { "x-vyomi-purview": acct } });
export const listCollections = async (a) => (await dp(a, "GET", "/account/collections")).value || [];
export const putCollection = (a, name, friendlyName, parent) => dp(a, "PUT", `/account/collections/${encodeURIComponent(name)}`, { friendlyName, parentCollection: { referenceName: parent } });
export const deleteCollection = (a, name) => dp(a, "DELETE", `/account/collections/${encodeURIComponent(name)}`);
export const listSources = async (a) => (await dp(a, "GET", "/datasources")).value || [];
export const putSource = (a, name, kind, resourceId, collection) => dp(a, "PUT", `/datasources/${encodeURIComponent(name)}`, { kind, properties: { resourceId, collection: { referenceName: collection } } });
export const deleteSource = (a, name) => dp(a, "DELETE", `/datasources/${encodeURIComponent(name)}`);
export const listScans = async (a, ds) => (await dp(a, "GET", `/datasources/${encodeURIComponent(ds)}/scans`)).value || [];
export const putScan = (a, ds, name, rulesetName, rulesetType) => dp(a, "PUT", `/datasources/${encodeURIComponent(ds)}/scans/${encodeURIComponent(name)}`, { kind: "AzureStorageMsi", properties: { scanRulesetName: rulesetName, scanRulesetType: rulesetType } });
export const runScan = (a, ds, scan) => dp(a, "PUT", `/datasources/${encodeURIComponent(ds)}/scans/${encodeURIComponent(scan)}/runs/${crypto.randomUUID()}`);
export const listRuns = async (a, ds, scan) => (await dp(a, "GET", `/datasources/${encodeURIComponent(ds)}/scans/${encodeURIComponent(scan)}/runs`)).value || [];
export const listRules = async (a) => (await dp(a, "GET", "/classificationrules")).value || [];
export const putRegexRule = (a, name, classificationName, pattern) => dp(a, "PUT", `/classificationrules/${encodeURIComponent(name)}`, { kind: "Custom", properties: { classificationName, classificationAction: "Keep", dataPatterns: [{ kind: "Regex", pattern }] } });
export const deleteRule = (a, name) => dp(a, "DELETE", `/classificationrules/${encodeURIComponent(name)}`);
export const listRulesets = async (a) => (await dp(a, "GET", "/scanrulesets")).value || [];
export const putRuleset = (a, name, ruleNames) => dp(a, "PUT", `/scanrulesets/${encodeURIComponent(name)}`, { kind: "AzureStorage", properties: { includedCustomClassificationRuleNames: ruleNames } });
export const listTerms = async (a) => { const g = await dp(a, "GET", "/catalog/api/atlas/v2/glossary"); return g[0] ? dp(a, "GET", `/catalog/api/atlas/v2/glossary/${g[0].guid}/terms`) : []; };
export const createTerm = async (a, name, description) => { const g = await dp(a, "GET", "/catalog/api/atlas/v2/glossary"); return dp(a, "POST", "/catalog/api/atlas/v2/glossary/term", { name, longDescription: description, anchor: { glossaryGuid: g[0].guid } }); };
export const deleteTerm = (a, guid) => dp(a, "DELETE", `/catalog/api/atlas/v2/glossary/term/${guid}`);
export const search = (a, keywords, classification) => dp(a, "POST", "/catalog/api/search/query", { keywords: keywords || "*", limit: 100, ...(classification ? { filter: { classification } } : {}) });
