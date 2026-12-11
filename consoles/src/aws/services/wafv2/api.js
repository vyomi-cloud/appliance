/* AWS WAFv2 over its native JSON 1.1 wire (SigV4 scope `wafv2`, X-Amz-Target AWSWAF_20190729.*) -> core/waf_core.py. */
import { awsJson } from "../../../common/wire.js";

const J = (op, body) => awsJson("wafv2", `AWSWAF_20190729.${op}`, body || {}, { version: "1.1" });
export const call = J;
export const SCOPES = [{ label: "Regional resources (ALB, API Gateway, ...)", value: "REGIONAL" }, { label: "CloudFront distributions (global)", value: "CLOUDFRONT" }];

export async function listAll(op, key, scope) {
  const out = []; let marker;
  do { const r = await J(op, { Scope: scope, Limit: 100, ...(marker ? { NextMarker: marker } : {}) }); out.push(...(r[key] || [])); marker = r.NextMarker; } while (marker);
  return out;
}
export const vis = (n) => ({ SampledRequestsEnabled: true, CloudWatchMetricsEnabled: true, MetricName: n });
export const b64 = (s) => btoa(unescape(encodeURIComponent(s)));

export const webAcls = (scope) => listAll("ListWebACLs", "WebACLs", scope);
export const getAcl = (scope, name, id) => J("GetWebACL", { Scope: scope, Name: name, Id: id });
export const createAcl = (scope, name, description, defaultAction) =>
  J("CreateWebACL", { Scope: scope, Name: name, Description: description || undefined, DefaultAction: { [defaultAction]: {} }, VisibilityConfig: vis(name), Rules: [] });
export const updateAcl = (scope, acl, lock, patch) => J("UpdateWebACL", { Scope: scope, Name: acl.Name, Id: acl.Id, LockToken: lock, DefaultAction: acl.DefaultAction, Description: acl.Description || undefined,
  VisibilityConfig: acl.VisibilityConfig, Rules: acl.Rules, CustomResponseBodies: acl.CustomResponseBodies, ...patch });
export const deleteAcl = async (scope, a) => J("DeleteWebACL", { Scope: scope, Name: a.Name, Id: a.Id, LockToken: (await getAcl(scope, a.Name, a.Id)).LockToken });
export const checkCapacity = (scope, rules) => J("CheckCapacity", { Scope: scope, Rules: rules }).then((r) => r.Capacity);
export const associations = (scope) => J("VyomiAssociations", { Scope: scope }).then((r) => r.Associations);
export const associate = (WebACLArn, ResourceArn) => J("AssociateWebACL", { WebACLArn, ResourceArn });
export const disassociate = (ResourceArn) => J("DisassociateWebACL", { ResourceArn });
export const logging = (arn) => J("GetLoggingConfiguration", { ResourceArn: arn }).then((r) => r.LoggingConfiguration, (e) => (e.code === "WAFNonexistentItemException" ? null : Promise.reject(e)));
export const putLogging = (c) => J("PutLoggingConfiguration", { LoggingConfiguration: c });
export const deleteLogging = (arn) => J("DeleteLoggingConfiguration", { ResourceArn: arn });
export const logRecords = (arn) => J("VyomiListLogRecords", { WebAclArn: arn, Limit: 50 }).then((r) => r.Records || []);
export const sampled = (arn, metric, scope) => { const now = Date.now() / 1000; return J("GetSampledRequests", { WebAclArn: arn, RuleMetricName: metric, Scope: scope, TimeWindow: { StartTime: now - 10800, EndTime: now + 60 }, MaxItems: 100 }); };
/* Vyomi-only: evaluate a sample HTTP request against a web ACL -> terminating rule, action, labels. */
export const evaluate = (body) => J("VyomiEvaluateRequest", body);

export const ipSets = (scope) => listAll("ListIPSets", "IPSets", scope);
export const getIpSet = (scope, s) => J("GetIPSet", { Scope: scope, Name: s.Name, Id: s.Id });
export const createIpSet = (scope, Name, IPAddressVersion, Addresses, Description) => J("CreateIPSet", { Scope: scope, Name, IPAddressVersion, Addresses, Description: Description || undefined });
export const updateIpSet = (scope, s, lock, Addresses) => J("UpdateIPSet", { Scope: scope, Name: s.Name, Id: s.Id, LockToken: lock, Addresses });
export const deleteIpSet = async (scope, s) => J("DeleteIPSet", { Scope: scope, Name: s.Name, Id: s.Id, LockToken: (await getIpSet(scope, s)).LockToken });

export const regexSets = (scope) => listAll("ListRegexPatternSets", "RegexPatternSets", scope);
export const getRegexSet = (scope, s) => J("GetRegexPatternSet", { Scope: scope, Name: s.Name, Id: s.Id });
export const createRegexSet = (scope, Name, patterns, Description) => J("CreateRegexPatternSet", { Scope: scope, Name, Description: Description || undefined, RegularExpressionList: patterns.map((RegexString) => ({ RegexString })) });
export const updateRegexSet = (scope, s, lock, patterns) => J("UpdateRegexPatternSet", { Scope: scope, Name: s.Name, Id: s.Id, LockToken: lock, RegularExpressionList: patterns.map((RegexString) => ({ RegexString })) });
export const deleteRegexSet = async (scope, s) => J("DeleteRegexPatternSet", { Scope: scope, Name: s.Name, Id: s.Id, LockToken: (await getRegexSet(scope, s)).LockToken });

export const ruleGroups = (scope) => listAll("ListRuleGroups", "RuleGroups", scope);
export const getRuleGroup = (scope, s) => J("GetRuleGroup", { Scope: scope, Name: s.Name, Id: s.Id });
export const createRuleGroup = (scope, Name, Capacity, Rules, Description) => J("CreateRuleGroup", { Scope: scope, Name, Capacity, Description: Description || undefined, Rules, VisibilityConfig: vis(Name) });
export const deleteRuleGroup = async (scope, s) => J("DeleteRuleGroup", { Scope: scope, Name: s.Name, Id: s.Id, LockToken: (await getRuleGroup(scope, s)).LockToken });

export const managedGroups = (scope) => J("ListAvailableManagedRuleGroups", { Scope: scope, Limit: 100 }).then((r) => r.ManagedRuleGroups || []);
export const describeManaged = (scope, Name) => J("DescribeManagedRuleGroup", { Scope: scope, VendorName: "AWS", Name });
export const apiKeys = (scope) => J("ListAPIKeys", { Scope: scope, Limit: 100 }).then((r) => r.APIKeySummaries || []);
export const createApiKey = (scope, TokenDomains) => J("CreateAPIKey", { Scope: scope, TokenDomains });
export const deleteApiKey = (scope, APIKey) => J("DeleteAPIKey", { Scope: scope, APIKey });
