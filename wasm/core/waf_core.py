# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""AWS WAFv2 (JSON 1.1, X-Amz-Target ``AWSWAF_20190729.*``, SigV4 signing name ``wafv2``) - ONE engine for both substrates.

Before this module the appliance served WAFv2 with moto and Nano with ``core/identity_native``; moto and the native engine each missed
operations and they disagreed on behaviour. This core serves every botocore ``wafv2`` operation on both (pure Python, no third-party
imports, loads in Pyodide); ``core/identity_core`` routes wafv2 here and keeps only the Cognito engines. State lives in
``store.account["wafv2"]`` of the S3 ObjectStore when bound (``bind``), else in a module dict (unit tests).

Resources: web ACLs, rule groups, IP sets, regex pattern sets (scope REGIONAL | CLOUDFRONT, lock tokens, WCU capacity), associations
(ALB, API Gateway REST/HTTP stage, AppSync, Cognito user pool, App Runner, Verified Access; CloudFront is associated by the
distribution's WebACLId, read from the CloudFront store), logging configurations (S3 / CloudWatch Logs / Firehose destination ARNs with
real naming checks, redacted fields, logging filter), permission policies, API keys, tags, mobile SDK releases, managed rule groups.

Evaluation (``evaluate``): rules in priority order; statements: byte match, geo match, IP set reference (+forwarded IP), size, SQLi,
XSS, regex, regex pattern set, label match, rate-based (IP / forwarded IP / constant / custom keys, scope-down), And/Or/Not, managed
rule group reference and rule group reference (with RuleActionOverrides / OverrideAction Count). Actions: Allow, Block (custom
response), Count (custom request headers), CAPTCHA, Challenge (a request carrying an ``aws-waf-token`` cookie / header whose value starts
with ``vyomi-`` counts as having solved it). Rule labels and managed labels feed LabelMatch statements of later rules.
Enforced on API Gateway stage invokes (``waf_check``, hooked by AwsWireRouter) and on the local ALB forward path (``/elb/<name>/``); the
Vyomi-only ``VyomiEvaluateRequest`` evaluates a sample request against any ACL and returns the terminating rule, action and labels.

Honest limits: the AWS managed rule groups are small Vyomi signature APPROXIMATIONS (they are not the AWS rule sets; every managed rule
carries the real label name so label-based logic can be exercised); ASN / JA3 / JA4 / bot control / ATP / ACFP are not evaluated; CAPTCHA
and Challenge tokens are a Vyomi convention; CloudWatch metrics are not emitted; sampled requests and the log ring are in memory (not
persisted) and S3 log objects are written one per request (real WAF batches and gzips); the events / revenue / settlement operations
answer the real shapes with empty data.
"""
from __future__ import annotations

import base64
import binascii
import html
import ipaddress
import json
import re
import secrets
import time
import uuid
from collections import deque
from urllib.parse import parse_qsl, unquote

ACCOUNT = "123456789012"
DEFAULT_REGION = "us-east-1"
MAX_WCU = 5000
_BOUND = None
_FALLBACK: dict = {}
_RATE: dict = {}
_RATE_BLOCKED: dict = {}
_SAMPLES: deque = deque(maxlen=2000)
_LOGS: deque = deque(maxlen=500)


class Err(Exception):
    def __init__(self, code, msg, status=400):
        super().__init__(msg)
        self.code, self.msg, self.status = code, msg, status


def bind(store):
    """Attach the S3 ObjectStore whose ``account`` bag carries the WAF state (and receives S3 log objects)."""
    global _BOUND
    _BOUND = store


def _st():
    root = _BOUND.account if _BOUND is not None else _FALLBACK
    s = root.setdefault("wafv2", {})
    for k in ("acls", "groups", "ipsets", "regexsets", "assoc", "logging", "policies", "apikeys", "tags", "managed_sets"):
        s.setdefault(k, {})
    return s


_CW = [None]   # the CloudWatch store evaluations publish AWS/WAFV2 metrics into (bound by the router; None -> no metrics)


def bind_cloudwatch(cw_store):
    _CW[0] = cw_store


def _publish_metrics(st, acl, samples, now):
    """AWS/WAFV2 AllowedRequests / BlockedRequests / CountedRequests / CaptchaRequests / ChallengeRequests, dimensioned WebACL + Rule + Region
    (Region=Global for CLOUDFRONT scope), one data point per evaluated request: per rule (its VisibilityConfig MetricName), the Default_Action
    pseudo-rule and the web-ACL-wide Rule=ALL series. Honours CloudWatchMetricsEnabled on the web ACL and on each rule; never fails a request."""
    cw_store = _CW[0]
    if cw_store is None or not samples:
        return
    try:
        from core import cloudwatch_core as _cw
        acl_vis = acl.get("VisibilityConfig") or {}
        off = set()
        rules = list(acl.get("Rules") or [])
        for ru in list(rules):
            rg = (ru.get("Statement") or {}).get("RuleGroupReferenceStatement")
            if rg and rg["ARN"] in st["groups"]:
                rules += st["groups"][rg["ARN"]].get("Rules") or []
        for ru in rules:
            v = ru.get("VisibilityConfig") or {}
            if v.get("CloudWatchMetricsEnabled") is False:
                off.add(v.get("MetricName"))
        region = "Global" if ":global/" in acl["ARN"] else acl["ARN"].split(":")[3]
        web = acl_vis.get("MetricName") or acl["Name"]
        name_of = {"ALLOW": "AllowedRequests", "BLOCK": "BlockedRequests", "COUNT": "CountedRequests", "CAPTCHA": "CaptchaRequests", "CHALLENGE": "ChallengeRequests"}
        for sm in samples:
            mn = name_of.get(sm["action"])
            if not mn:
                continue
            series = []
            if acl_vis.get("CloudWatchMetricsEnabled", True):
                series.append("ALL")
            if sm["metric"] not in off and (sm["metric"] != "Default_Action" or acl_vis.get("CloudWatchMetricsEnabled", True)):
                series.append(sm["metric"])
            for rule in dict.fromkeys(series):
                _cw.ingest_internal_metric(cw_store, "AWS/WAFV2", mn, [{"Name": "Region", "Value": region}, {"Name": "Rule", "Value": rule},
                                                                      {"Name": "WebACL", "Value": web}], 1.0, unit="Count", ts=now)
    except Exception:
        pass


def reset_runtime():
    """Forget the in-memory rate counters, sampled requests and log ring (tests)."""
    _RATE.clear()
    _RATE_BLOCKED.clear()
    _SAMPLES.clear()
    _LOGS.clear()


def _persist():
    try:
        if _BOUND is not None:
            _BOUND.persist()
    except Exception:
        pass


# ── managed rule groups (Vyomi approximations; real label names) ─────────────────────────────────────────────────────
_XSS = r"(?i)<\s*script|javascript:|on(error|load|click|mouseover)\s*=|<\s*img[^>]+src\s*=|<\s*iframe"
_SQLI = r"(?i)('|%27)\s*(or|and)\s+['\"\d]|union\s+(all\s+)?select|;\s*drop\s+table|--\s*$|/\*.*\*/|\bsleep\s*\(|\bbenchmark\s*\("
_LOG4J = r"(?i)\$\{(jndi|lower|upper|env|sys|java|date|ctx|main|bundle):|\$\{\$\{"
MANAGED = {
    "AWSManagedRulesCommonRuleSet": {"ns": "core-rule-set", "wcu": 700, "desc": "Rules generally applicable to web applications (Vyomi signature approximation of the AWS group).", "rules": [
        ("NoUserAgent_HEADER", "nouseragent", ""),
        ("UserAgent_BadBots_HEADER", "header:user-agent", r"(?i)sqlmap|nikto|masscan|nmap|acunetix|nessus"),
        ("SizeRestrictions_QUERYSTRING", "qslen", "2048"),
        ("SizeRestrictions_Cookie_HEADER", "header:cookie-len", "10240"),
        ("SizeRestrictions_BODY", "bodylen", "8192"),
        ("EC2MetaDataSSRF_BODY", "body", r"169\.254\.169\.254|fd00:ec2::254"),
        ("EC2MetaDataSSRF_QUERYARGUMENTS", "query", r"169\.254\.169\.254|fd00:ec2::254"),
        ("GenericLFI_QUERYARGUMENTS", "query", r"\.\./|\.\.%2f|/etc/passwd"),
        ("GenericLFI_URIPATH", "uri", r"\.\./|/etc/passwd"),
        ("GenericLFI_BODY", "body", r"\.\./|/etc/passwd"),
        ("RestrictedExtensions_URIPATH", "uri", r"(?i)\.(log|ini|bak|sql|conf|cfg|env|git|htaccess)$"),
        ("RestrictedExtensions_QUERYARGUMENTS", "query", r"(?i)\.(log|ini|bak|sql|conf|cfg|env|htaccess)(\?|&|$)"),
        ("GenericRFI_QUERYARGUMENTS", "query", r"(?i)=\s*(https?|ftp)://"),
        ("GenericRFI_BODY", "body", r"(?i)=\s*(https?|ftp)://"),
        ("CrossSiteScripting_COOKIE", "header:cookie", _XSS),
        ("CrossSiteScripting_QUERYARGUMENTS", "query", _XSS),
        ("CrossSiteScripting_BODY", "body", _XSS),
        ("CrossSiteScripting_URIPATH", "uri", r"(?i)<\s*script|javascript:")]},
    "AWSManagedRulesSQLiRuleSet": {"ns": "sql-database", "wcu": 200, "desc": "Rules that block request patterns associated with SQL injection (Vyomi approximation).", "rules": [
        ("SQLiExtendedPatterns_QUERYARGUMENTS", "query", r"(?i)\bselect\b.+\bfrom\b|\binsert\s+into\b|\bdelete\s+from\b|\bexec(ute)?\s*\("),
        ("SQLi_QUERYARGUMENTS", "query", _SQLI),
        ("SQLiExtendedPatterns_BODY", "body", r"(?i)\bselect\b.+\bfrom\b|\binsert\s+into\b|\bdelete\s+from\b|\bexec(ute)?\s*\("),
        ("SQLi_BODY", "body", _SQLI),
        ("SQLi_COOKIE", "header:cookie", _SQLI),
        ("SQLi_URIPATH", "uri", r"(?i)union\s+(all\s+)?select|;\s*drop\s+table")]},
    "AWSManagedRulesKnownBadInputsRuleSet": {"ns": "known-bad-inputs", "wcu": 200, "desc": "Rules that block request patterns known to be invalid and associated with exploitation (Vyomi approximation).", "rules": [
        ("JavaDeserializationRCE_BODY", "body", r"(?i)java\.lang\.(runtime|processbuilder)|ognl\.|rO0AB"),
        ("JavaDeserializationRCE_URIPATH", "uri", r"(?i)java\.lang\.(runtime|processbuilder)"),
        ("JavaDeserializationRCE_QUERYSTRING", "query", r"(?i)java\.lang\.(runtime|processbuilder)"),
        ("JavaDeserializationRCE_HEADER", "header:*", r"(?i)java\.lang\.(runtime|processbuilder)"),
        ("Host_localhost_HEADER", "header:host", r"(?i)^(localhost|127\.0\.0\.1)(:\d+)?$"),
        ("PROPFIND_METHOD", "method", r"^PROPFIND$"),
        ("ExploitablePaths_URIPATH", "uri", r"(?i)/(_ignition/execute-solution|actuator/(env|heapdump)|vendor/phpunit)"),
        ("Log4JRCE_QUERYSTRING", "query", _LOG4J),
        ("Log4JRCE_BODY", "body", _LOG4J),
        ("Log4JRCE_URIPATH", "uri", _LOG4J),
        ("Log4JRCE_HEADER", "header:*", _LOG4J)]},
    "AWSManagedRulesAdminProtectionRuleSet": {"ns": "admin-protection", "wcu": 100, "desc": "Rules that block external access to exposed admin pages (Vyomi approximation).", "rules": [
        ("AdminProtection_URIPATH", "uri", r"(?i)^/(admin|manager/html|phpmyadmin|wp-admin|server-status|solr/admin)(/|$)")]},
    "AWSManagedRulesLinuxRuleSet": {"ns": "linux-os", "wcu": 200, "desc": "Rules that block request patterns associated with Linux-specific local file inclusion (Vyomi approximation).", "rules": [
        ("LFI_URIPATH", "uri", r"\.\./|/etc/(passwd|shadow)|/proc/self"),
        ("LFI_QUERYSTRING", "query", r"\.\./|/etc/(passwd|shadow)|/proc/self"),
        ("LFI_HEADER", "header:*", r"\.\./|/etc/(passwd|shadow)|/proc/self")]},
    "AWSManagedRulesAmazonIpReputationList": {"ns": "amazon-ip-list", "wcu": 25, "desc": "Rules based on Amazon threat intelligence. Vyomi approximation: only the RFC 5737 documentation range 198.51.100.0/24 is treated as a bad IP.", "rules": [
        ("AWSManagedIPReputationList", "ip", "198.51.100.0/24"),
        ("AWSManagedReconnaissanceList", "ip", "203.0.113.0/24"),
        ("AWSManagedIPDDoSList", "ip", "192.0.2.0/24")]},
    "AWSManagedRulesAnonymousIpList": {"ns": "anonymous-ip-list", "wcu": 50, "desc": "Rules that block requests from services that obfuscate viewer identity. Vyomi approximation: never matches.", "rules": []},
}
# the AWS managed groups: default action Block for every rule except these (size / no-UA rules are Block too in the real Common set)
_VER = "Version_1.0"


def _managed_labels(group, rule):
    return "awswaf:managed:aws:%s:%s" % (MANAGED[group]["ns"], rule)


# ── generic helpers ──────────────────────────────────────────────────────────────────────────────────────────────────
def _bad(msg, field="", param="null"):
    return Err("WAFInvalidParameterException", "Error reason: %s, field: %s, parameter: %s" % (msg, field or "PARAMETER", param))


def _nonexistent():
    return Err("WAFNonexistentItemException", "AWS WAF couldn't perform the operation because your resource doesn't exist.")


def _dup():
    return Err("WAFDuplicateItemException", "AWS WAF couldn't perform the operation because the resource that you tried to save is a duplicate of an existing one.")


def _assoc_err():
    return Err("WAFAssociatedItemException", "AWS WAF couldn't perform the operation because your resource is being used by another resource or it's associated with another resource.")


def _lockerr():
    return Err("WAFOptimisticLockException", "AWS WAF couldn't save your changes because someone changed the resource after you started to edit it. Reapply your changes.")


def _scope(r):
    s = r.get("Scope")
    if s not in ("REGIONAL", "CLOUDFRONT"):
        raise _bad("The scope is not valid.", "SCOPE_VALUE", s)
    return s


def _need(r, *names):
    for n in names:
        if r.get(n) in (None, ""):
            raise _bad("%s is required" % n, n.upper())


def _arn(region, scope, kind, name, id_):
    return "arn:aws:wafv2:%s:%s:%s/%s/%s/%s" % ("us-east-1" if scope == "CLOUDFRONT" else region, ACCOUNT, "global" if scope == "CLOUDFRONT" else "regional", kind, name, id_)


def _name_ok(n, field):
    if not isinstance(n, str) or not re.fullmatch(r"[\w\-]{1,128}", n):
        raise _bad("The name is not valid (1-128 characters: letters, digits, _ and -)", field, n)


def _page(items, r, key, default=100):
    n = int(r.get("Limit") or default)
    if n < 1 or n > 100:
        raise _bad("Limit must be between 1 and 100", "LIMIT", n)
    start = int(r["NextMarker"]) if str(r.get("NextMarker") or "").isdigit() else 0
    out = {key: items[start:start + n]}
    if start + n < len(items):
        out["NextMarker"] = str(start + n)
    return out


def _strip(o):
    return {k: v for k, v in o.items() if not k.startswith("_") and k != "LockToken"}


def _summary(o):
    return {"Name": o["Name"], "Id": o["Id"], "Description": o.get("Description", ""), "LockToken": o["LockToken"], "ARN": o["ARN"]}


def _find(store, r):
    scope = _scope(r)
    for o in store.values():
        if o["Id"] == r.get("Id") and o["Name"] == r.get("Name") and o["_scope"] == scope:
            return o
    raise _nonexistent()


def _lock(o, r):
    if r.get("LockToken") != o["LockToken"]:
        raise _lockerr()


def _acl_by_arn(st, arn):
    a = st["acls"].get(arn)
    if not a:
        raise _nonexistent()
    return a


def _vis(v, field="VISIBILITY_CONFIG"):
    if not isinstance(v, dict) or not isinstance(v.get("SampledRequestsEnabled"), bool) or not isinstance(v.get("CloudWatchMetricsEnabled"), bool) or not v.get("MetricName"):
        raise _bad("VisibilityConfig needs SampledRequestsEnabled, CloudWatchMetricsEnabled and MetricName", field, "null")
    if not re.fullmatch(r"[\w#:\.\-/]{1,128}", v["MetricName"]):
        raise _bad("The metric name is not valid", field, v["MetricName"])


# ── capacity (WCU) ──────────────────────────────────────────────────────────────────────────────────────────────────
def _tr_cost(node):
    return 10 * sum(1 for t in node.get("TextTransformations") or [] if t.get("Type") != "NONE")


def _wcu(st, stmt):
    if not isinstance(stmt, dict):
        return 1
    n = 0
    for k, v in stmt.items():
        if k in ("AndStatement", "OrStatement"):
            n += 1 + sum(_wcu(st, s) for s in v.get("Statements", []))
        elif k == "NotStatement":
            n += 1 + _wcu(st, v.get("Statement"))
        elif k == "ByteMatchStatement":
            n += (10 if v.get("PositionalConstraint") in ("CONTAINS", "CONTAINS_WORD") else 2) + _tr_cost(v)
        elif k == "SqliMatchStatement":
            n += 20 + _tr_cost(v) + (10 if v.get("SensitivityLevel") == "HIGH" else 0)
        elif k == "XssMatchStatement":
            n += 40 + _tr_cost(v)
        elif k == "RegexMatchStatement":
            n += 3 + _tr_cost(v)
        elif k == "RegexPatternSetReferenceStatement":
            n += 25 + _tr_cost(v)
        elif k == "SizeConstraintStatement":
            n += 1 + _tr_cost(v)
        elif k == "RateBasedStatement":
            n += 2 + (_wcu(st, v["ScopeDownStatement"]) if v.get("ScopeDownStatement") else 0) + 30 * len(v.get("CustomKeys") or [])
        elif k == "ManagedRuleGroupStatement":
            n += (MANAGED.get(v.get("Name"), {}).get("wcu", 100) if v.get("VendorName") == "AWS" else 100)
        elif k == "RuleGroupReferenceStatement":
            g = st["groups"].get(v.get("ARN"))
            n += g["Capacity"] if g else 1
        else:   # geo, ip set, label match, asn, ...
            n += 1
    return n or 1


def _rules_wcu(st, rules):
    return sum(_wcu(st, ru.get("Statement")) for ru in rules or [])


# ── rule validation ─────────────────────────────────────────────────────────────────────────────────────────────────
_ACTIONS = ("Allow", "Block", "Count", "Captcha", "Challenge")


def _check_stmt(st, stmt, scope, in_group):
    if not isinstance(stmt, dict) or len(stmt) != 1:
        raise _bad("A statement must contain exactly one statement type", "STATEMENT")
    (k, v), = stmt.items()
    if k in ("AndStatement", "OrStatement"):
        if len(v.get("Statements") or []) < 2:
            raise _bad("%s needs at least two statements" % k, "STATEMENT")
        for s in v["Statements"]:
            _check_stmt(st, s, scope, in_group)
    elif k == "NotStatement":
        _check_stmt(st, v.get("Statement"), scope, in_group)
    elif k == "RateBasedStatement":
        if not (10 <= int(v.get("Limit", 0)) <= 2000000000):
            raise _bad("The rate limit must be between 10 and 2000000000", "RATE_BASED_STATEMENT", v.get("Limit"))
        if v.get("EvaluationWindowSec", 300) not in (60, 120, 300, 600):
            raise _bad("EvaluationWindowSec must be 60, 120, 300 or 600", "RATE_BASED_STATEMENT", v.get("EvaluationWindowSec"))
        if v.get("AggregateKeyType", "IP") not in ("IP", "FORWARDED_IP", "CONSTANT", "CUSTOM_KEYS"):
            raise _bad("AggregateKeyType is not valid", "RATE_BASED_STATEMENT", v.get("AggregateKeyType"))
        if v.get("AggregateKeyType") == "CUSTOM_KEYS" and not v.get("CustomKeys"):
            raise _bad("CUSTOM_KEYS needs CustomKeys", "RATE_BASED_STATEMENT")
        if v.get("ScopeDownStatement"):
            _check_stmt(st, v["ScopeDownStatement"], scope, in_group)
    elif k == "IPSetReferenceStatement":
        if v.get("ARN") not in st["ipsets"]:
            raise _nonexistent()
    elif k == "RegexPatternSetReferenceStatement":
        if v.get("ARN") not in st["regexsets"]:
            raise _nonexistent()
    elif k == "RuleGroupReferenceStatement":
        if in_group:
            raise _bad("A rule group cannot reference another rule group", "RULE_GROUP_REFERENCE_STATEMENT")
        if v.get("ARN") not in st["groups"]:
            raise _nonexistent()
    elif k == "ManagedRuleGroupStatement":
        if in_group:
            raise _bad("A rule group cannot contain a managed rule group", "MANAGED_RULE_GROUP_STATEMENT")
        if v.get("VendorName") == "AWS" and v.get("Name") not in MANAGED:
            raise _nonexistent()
    elif k == "LabelMatchStatement":
        if v.get("Scope") not in ("LABEL", "NAMESPACE") or not v.get("Key"):
            raise _bad("LabelMatchStatement needs Scope (LABEL | NAMESPACE) and Key", "LABEL_MATCH_STATEMENT")
    elif k == "ByteMatchStatement":
        if v.get("PositionalConstraint") not in ("EXACTLY", "STARTS_WITH", "ENDS_WITH", "CONTAINS", "CONTAINS_WORD") or "SearchString" not in v:
            raise _bad("ByteMatchStatement needs SearchString and a PositionalConstraint", "BYTE_MATCH_STATEMENT")
    elif k == "GeoMatchStatement":
        if not v.get("CountryCodes"):
            raise _bad("GeoMatchStatement needs CountryCodes", "GEO_MATCH_STATEMENT")
    elif k in ("SqliMatchStatement", "XssMatchStatement", "SizeConstraintStatement", "RegexMatchStatement", "AsnMatchStatement"):
        pass
    else:
        raise _bad("Unsupported statement %s" % k, "STATEMENT")


def _validate_rules(st, rules, scope, in_group=False):
    seen, prios = set(), set()
    for ru in rules or []:
        for k in ("Name", "Priority", "Statement", "VisibilityConfig"):
            if ru.get(k) is None:
                raise _bad("Rule is missing %s" % k, "RULE", ru.get("Name"))
        _name_ok(ru["Name"], "RULE")
        if ru["Name"] in seen or ru["Priority"] in prios:
            raise _bad("Duplicate rule name or priority", "RULE", ru["Name"])
        seen.add(ru["Name"])
        prios.add(ru["Priority"])
        _vis(ru["VisibilityConfig"], "RULE_VISIBILITY_CONFIG")
        a, o = ru.get("Action"), ru.get("OverrideAction")
        if (a is None) == (o is None):
            raise _bad("A rule must have exactly one of Action or OverrideAction", "RULE", ru["Name"])
        if a is not None and (len(a) != 1 or next(iter(a)) not in _ACTIONS):
            raise _bad("The rule action is not valid", "RULE_ACTION", ru["Name"])
        if o is not None and (len(o) != 1 or next(iter(o)) not in ("Count", "None")):
            raise _bad("OverrideAction must be Count or None", "OVERRIDE_ACTION", ru["Name"])
        ref = next(iter(ru["Statement"]), "")
        if o is not None and ref not in ("ManagedRuleGroupStatement", "RuleGroupReferenceStatement"):
            raise _bad("OverrideAction is only valid for rule group statements", "OVERRIDE_ACTION", ru["Name"])
        if a is not None and ref in ("ManagedRuleGroupStatement", "RuleGroupReferenceStatement"):
            raise _bad("A rule group statement takes OverrideAction, not Action", "RULE_ACTION", ru["Name"])
        _check_stmt(st, ru["Statement"], scope, in_group)
        for lbl in ru.get("RuleLabels") or []:
            if not re.fullmatch(r"[0-9A-Za-z_\-:]{1,1024}", lbl.get("Name", "")):
                raise _bad("The rule label name is not valid", "RULE_LABEL", lbl.get("Name"))


def _bodies(r):
    cb = r.get("CustomResponseBodies") or {}
    for k, v in cb.items():
        if v.get("ContentType") not in ("TEXT_PLAIN", "TEXT_HTML", "APPLICATION_JSON") or not v.get("Content"):
            raise _bad("A custom response body needs ContentType and Content", "CUSTOM_RESPONSE_BODY", k)
    return cb


def _default_action(r):
    d = r.get("DefaultAction")
    if not isinstance(d, dict) or len(d) != 1 or next(iter(d)) not in ("Allow", "Block"):
        raise _bad("DefaultAction must be Allow or Block", "DEFAULT_ACTION", d)
    return d


# ── request model + statement evaluation ────────────────────────────────────────────────────────────────────────────
def make_request(method="GET", uri="/", query=None, headers=None, body=b"", ip="127.0.0.1", country="", http_version="HTTP/1.1"):
    """Normalise a request for evaluation. ``query`` is a raw query string, or a dict (name -> value | [values]); ``headers`` a dict or a
    list of {Name, Value}."""
    if isinstance(headers, list):
        headers = {h.get("Name", ""): h.get("Value", "") for h in headers}
    hd = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
    path = uri or "/"
    if "?" in path and query in (None, "", {}):
        path, query = path.split("?", 1)
    if isinstance(query, dict):
        args = [(k, x) for k, v in query.items() for x in (v if isinstance(v, list) else [v])]
    else:
        args = parse_qsl(query or "", keep_blank_values=True)
    qs = "&".join("%s=%s" % (k, v) if v != "" else k for k, v in args) if isinstance(query, dict) else (query or "")
    if isinstance(body, str):
        body = body.encode()
    cookies = {}
    for part in hd.get("cookie", "").split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            cookies[k.strip()] = v.strip()
    c = (country or hd.get("x-vyomi-country") or hd.get("cloudfront-viewer-country") or "").upper()
    if not path.startswith("/"):
        path = "/" + path
    return {"method": (method or "GET").upper(), "path": path, "qs": qs, "args": args, "headers": hd, "cookies": cookies, "body": bytes(body or b""),
            "ip": ip or "127.0.0.1", "country": c, "http_version": http_version}


def _xform(vals, transforms):
    out = []
    for v in vals:
        for t in sorted(transforms or [], key=lambda t: t.get("Priority", 0)):
            ty = t.get("Type")
            if ty == "LOWERCASE":
                v = v.lower()
            elif ty in ("URL_DECODE", "URL_DECODE_UNI"):
                v = unquote(v.replace("+", " ") if ty == "URL_DECODE" else v)
            elif ty == "COMPRESS_WHITE_SPACE":
                v = re.sub(r"\s+", " ", v)
            elif ty == "HTML_ENTITY_DECODE":
                v = html.unescape(v)
            elif ty in ("BASE64_DECODE", "BASE64_DECODE_EXT"):
                try:
                    v = base64.b64decode(v + "=" * (-len(v) % 4)).decode("utf-8", "replace")
                except (binascii.Error, ValueError):
                    pass
            elif ty == "HEX_DECODE":
                try:
                    v = bytes.fromhex(v).decode("utf-8", "replace")
                except ValueError:
                    pass
            elif ty == "CMD_LINE":
                v = re.sub(r"[\\\"'^]", "", v)
                v = re.sub(r"\s*([,;])\s*", r"\1", v)
                v = re.sub(r"\s+", " ", v).lower()
            elif ty == "REPLACE_COMMENTS":
                v = re.sub(r"/\*.*?\*/", " ", v, flags=re.S)
            elif ty == "REMOVE_NULLS":
                v = v.replace("\x00", "")
            elif ty == "REPLACE_NULLS":
                v = v.replace("\x00", " ")
            elif ty in ("NORMALIZE_PATH", "NORMALIZE_PATH_WIN"):
                v = re.sub(r"/+", "/", v.replace("\\", "/") if ty.endswith("WIN") else v)
                while "/./" in v:
                    v = v.replace("/./", "/")
                v = re.sub(r"/[^/]+/\.\./", "/", v)
        out.append(v)
    return out


def _json_values(body, pattern):
    try:
        doc = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        return [body.decode("utf-8", "replace")]
    paths = (pattern or {}).get("IncludedPaths")
    if (pattern or {}).get("All") is not None or not paths:
        paths = None
    out = []

    def walk(x, p):
        if isinstance(x, dict):
            for k, v in x.items():
                walk(v, p + "/" + k)
        elif isinstance(x, list):
            for i, v in enumerate(x):
                walk(v, "%s/%d" % (p, i))
        elif paths is None or any(p == q or p.startswith(q + "/") for q in paths):
            out.append(str(x))
    walk(doc, "")
    return out


def _field(sel, req):
    sel = sel or {}
    if "UriPath" in sel:
        return [req["path"]]
    if "QueryString" in sel:
        return [req["qs"]]
    if "Method" in sel:
        return [req["method"]]
    if "Body" in sel:
        return [req["body"].decode("utf-8", "replace")]
    if "JsonBody" in sel:
        return _json_values(req["body"], sel["JsonBody"].get("MatchPattern"))
    if "SingleHeader" in sel:
        return [req["headers"].get(sel["SingleHeader"].get("Name", "").lower(), "")]
    if "SingleQueryArgument" in sel:
        n = sel["SingleQueryArgument"].get("Name", "").lower()
        return [v for k, v in req["args"] if k.lower() == n]
    if "AllQueryArguments" in sel:
        return [x for k, v in req["args"] for x in (k, v)]
    if "Headers" in sel or "Cookies" in sel:
        key = "Headers" if "Headers" in sel else "Cookies"
        node = sel[key]
        items = req["headers"] if key == "Headers" else req["cookies"]
        pat = node.get("MatchPattern") or {}
        names = lambda ks: [k for k in ks]   # noqa: E731
        if pat.get("IncludedHeaders") or pat.get("IncludedCookies"):
            inc = {x.lower() for x in (pat.get("IncludedHeaders") or pat.get("IncludedCookies"))}
            sel_items = {k: v for k, v in items.items() if k.lower() in inc}
        elif pat.get("ExcludedHeaders") or pat.get("ExcludedCookies"):
            exc = {x.lower() for x in (pat.get("ExcludedHeaders") or pat.get("ExcludedCookies"))}
            sel_items = {k: v for k, v in items.items() if k.lower() not in exc}
        else:
            sel_items = dict(items)
        scope = node.get("MatchScope", "ALL")
        return (list(sel_items) if scope == "KEY" else list(sel_items.values()) if scope == "VALUE" else names(sel_items) + list(sel_items.values()))
    if "HeaderOrder" in sel:
        return [",".join(req["headers"])]
    return []


def _cidr_match(ip, cidrs):
    try:
        a = ipaddress.ip_address(ip)
        return any(a in ipaddress.ip_network(c, strict=False) for c in cidrs)
    except ValueError:
        return False


def _fwd_ip(req, cfg):
    """-> the client IP from the forwarded header, or None when absent and the fallback is NO_MATCH."""
    raw = (req["headers"].get((cfg.get("HeaderName") or "x-forwarded-for").lower(), "") or "").split(",")[0].strip()
    if raw:
        return raw
    return None if cfg.get("FallbackBehavior") == "NO_MATCH" else req["ip"]


def _blob(x):
    if isinstance(x, bytes):
        return x.decode("utf-8", "replace")
    if isinstance(x, str):
        try:
            return base64.b64decode(x, validate=True).decode("utf-8", "replace")   # blob members travel base64 on the JSON wire
        except (binascii.Error, ValueError):
            return x
    return str(x)


def _rate_key(node, req, ctx):
    t = node.get("AggregateKeyType", "IP")
    if t == "IP":
        return req["ip"]
    if t == "FORWARDED_IP":
        return _fwd_ip(req, node.get("ForwardedIPConfig") or {})
    if t == "CONSTANT":
        return "*"
    parts = []
    for ck in node.get("CustomKeys") or []:
        (kind, v), = ck.items()
        if kind == "IP":
            parts.append(req["ip"])
        elif kind == "ForwardedIP":
            parts.append(_fwd_ip(req, v) or "")
        elif kind == "HTTPMethod":
            parts.append(req["method"])
        elif kind == "UriPath":
            parts.append((_xform([req["path"]], v.get("TextTransformations")) or [""])[0])
        elif kind == "QueryString":
            parts.append((_xform([req["qs"]], v.get("TextTransformations")) or [""])[0])
        elif kind == "Header":
            parts.append((_xform([req["headers"].get(v.get("Name", "").lower(), "")], v.get("TextTransformations")) or [""])[0])
        elif kind == "Cookie":
            parts.append((_xform([req["cookies"].get(v.get("Name", ""), "")], v.get("TextTransformations")) or [""])[0])
        elif kind == "QueryArgument":
            n = v.get("Name", "").lower()
            parts.append((_xform([next((x for k, x in req["args"] if k.lower() == n), "")], v.get("TextTransformations")) or [""])[0])
        elif kind == "LabelNamespace":
            parts.append(",".join(sorted(x for x in ctx["labels"] if x.startswith(v.get("Namespace", "\0")))))
        else:
            parts.append("")
    if any(p is None for p in parts):
        return None
    return "|".join(parts)


def _ev(st, stmt, req, ctx, rule_key):
    """-> bool. ``ctx`` = {"labels": set, "now": float, "record": bool}."""
    if "NotStatement" in stmt:
        return not _ev(st, stmt["NotStatement"]["Statement"], req, ctx, rule_key)
    if "AndStatement" in stmt:
        return all(_ev(st, s, req, ctx, rule_key) for s in stmt["AndStatement"]["Statements"])
    if "OrStatement" in stmt:
        return any(_ev(st, s, req, ctx, rule_key) for s in stmt["OrStatement"]["Statements"])
    if "ByteMatchStatement" in stmt:
        b = stmt["ByteMatchStatement"]
        needle, pc = _blob(b["SearchString"]), b.get("PositionalConstraint", "CONTAINS")
        for v in _xform(_field(b.get("FieldToMatch"), req), b.get("TextTransformations")):
            if (pc == "CONTAINS" and needle in v) or (pc == "EXACTLY" and v == needle) or (pc == "STARTS_WITH" and v.startswith(needle)) \
               or (pc == "ENDS_WITH" and v.endswith(needle)) or (pc == "CONTAINS_WORD" and re.search(r"(?<![\w])" + re.escape(needle) + r"(?![\w])", v)):
                return True
        return False
    if "GeoMatchStatement" in stmt:
        g = stmt["GeoMatchStatement"]
        fw = g.get("ForwardedIPConfig")
        if fw and _fwd_ip(req, fw) is None:
            return False
        return bool(req["country"]) and req["country"] in {c.upper() for c in g["CountryCodes"]}
    if "IPSetReferenceStatement" in stmt:
        s = stmt["IPSetReferenceStatement"]
        ipset = st["ipsets"].get(s["ARN"])
        if ipset is None:
            return False
        ip = req["ip"]
        fw = s.get("IPSetForwardedIPConfig")
        if fw:
            f = (req["headers"].get((fw.get("HeaderName") or "x-forwarded-for").lower(), "") or "").split(",")
            pos = fw.get("Position", "FIRST")
            cand = f[0].strip() if pos in ("FIRST", "ANY") else f[-1].strip()
            if not cand:
                return fw.get("FallbackBehavior") == "MATCH"
            if pos == "ANY":
                return any(_cidr_match(x.strip(), ipset["Addresses"]) for x in f)
            ip = cand
        return _cidr_match(ip, ipset["Addresses"])
    if "SizeConstraintStatement" in stmt:
        s = stmt["SizeConstraintStatement"]
        vals = _xform(_field(s.get("FieldToMatch"), req), s.get("TextTransformations"))
        n = len(req["body"]) if "Body" in (s.get("FieldToMatch") or {}) else (len(vals[0].encode()) if vals else 0)
        op, sz = s["ComparisonOperator"], int(s["Size"])
        return {"EQ": n == sz, "NE": n != sz, "LE": n <= sz, "LT": n < sz, "GE": n >= sz, "GT": n > sz}[op]
    if "RegexMatchStatement" in stmt:
        s = stmt["RegexMatchStatement"]
        return any(re.search(s["RegexString"], v) for v in _xform(_field(s.get("FieldToMatch"), req), s.get("TextTransformations")))
    if "RegexPatternSetReferenceStatement" in stmt:
        s = stmt["RegexPatternSetReferenceStatement"]
        ps = st["regexsets"].get(s["ARN"])
        pats = [(x.get("RegexString") if isinstance(x, dict) else x) for x in (ps or {}).get("RegularExpressionList", [])]
        vals = _xform(_field(s.get("FieldToMatch"), req), s.get("TextTransformations"))
        return any(re.search(p, v) for p in pats if p for v in vals)
    if "SqliMatchStatement" in stmt:
        s = stmt["SqliMatchStatement"]
        return any(re.search(_SQLI, v) for v in _xform(_field(s.get("FieldToMatch"), req), s.get("TextTransformations") or [{"Priority": 0, "Type": "URL_DECODE"}]))
    if "XssMatchStatement" in stmt:
        s = stmt["XssMatchStatement"]
        return any(re.search(_XSS, v) for v in _xform(_field(s.get("FieldToMatch"), req), s.get("TextTransformations") or [{"Priority": 0, "Type": "URL_DECODE"}]))
    if "LabelMatchStatement" in stmt:
        s = stmt["LabelMatchStatement"]
        k = s["Key"]
        return (k in ctx["labels"]) if s["Scope"] == "LABEL" else any(x.startswith(k) for x in ctx["labels"])
    if "RateBasedStatement" in stmt:
        s = stmt["RateBasedStatement"]
        if s.get("ScopeDownStatement") and not _ev(st, s["ScopeDownStatement"], req, ctx, rule_key):
            return False
        agg = _rate_key(s, req, ctx)
        if agg is None:
            return False
        win = int(s.get("EvaluationWindowSec", 300))
        key = (rule_key, agg)
        hits = [t for t in _RATE.get(key, []) if ctx["now"] - t < win]
        if ctx.get("record", True):
            hits.append(ctx["now"])
        _RATE[key] = hits
        over = len(hits) > int(s["Limit"])
        if over and ctx.get("record", True):
            _RATE_BLOCKED.setdefault(rule_key, set()).add(agg)
        return over
    return False   # asn, ja3, ... not evaluated


def _managed_hit(rx_field, rx, req):
    if rx_field == "nouseragent":
        return not req["headers"].get("user-agent")
    if rx_field == "ip":
        return _cidr_match(req["ip"], [rx])
    if rx_field == "qslen":
        return len(req["qs"]) > int(rx)
    if rx_field == "bodylen":
        return len(req["body"]) > int(rx)
    if rx_field == "header:cookie-len":
        return len(req["headers"].get("cookie", "")) > int(rx)
    if rx_field == "uri":
        vals = [req["path"], unquote(req["path"])]
    elif rx_field == "query":
        vals = [req["qs"], unquote(req["qs"].replace("+", " ")), *[v for _, v in req["args"]]]
    elif rx_field == "body":
        vals = [req["body"].decode("utf-8", "replace")]
    elif rx_field == "method":
        vals = [req["method"]]
    elif rx_field == "header:*":
        vals = list(req["headers"].values())
    else:
        vals = [req["headers"].get(rx_field.split(":", 1)[1], "")]
    return any(re.search(rx, v) for v in vals if v is not None)


def managed_match(group, req, excluded=()):
    """-> the first matching managed rule name or None (kept for identity_core callers)."""
    for name, f, rx in MANAGED.get(group, {}).get("rules", []):
        if name not in excluded and _managed_hit(f, rx, req):
            return name
    return None


# ── ACL evaluation ──────────────────────────────────────────────────────────────────────────────────────────────────
def _kind(action):
    return next(iter(action)).upper() if action else "ALLOW"


def _token_ok(req):
    t = req["cookies"].get("aws-waf-token") or req["headers"].get("x-aws-waf-token") or ""
    return t.startswith("vyomi-")


def _resp_for(kind, node, bodies):
    """-> (status, headers, body) for a terminating action; ``node`` is the action dict value (custom response config)."""
    default = {"BLOCK": 403, "CAPTCHA": 405, "CHALLENGE": 202}[kind]
    cr = (node or {}).get("CustomResponse") or {}
    status = int(cr.get("ResponseCode", default))
    headers = {h["Name"]: h["Value"] for h in cr.get("ResponseHeaders") or []}
    body = b"<html><head><title>%d %s</title></head><body><center><h1>%d %s</h1></center></body></html>" % (
        status, b"Forbidden" if status == 403 else b"Response", status, b"Forbidden" if status == 403 else b"Response")
    ctype = "text/html"
    key = cr.get("CustomResponseBodyKey")
    if key and key in (bodies or {}):
        b = bodies[key]
        body, ctype = b["Content"].encode(), {"TEXT_PLAIN": "text/plain", "TEXT_HTML": "text/html", "APPLICATION_JSON": "application/json"}[b["ContentType"]]
    headers.setdefault("content-type", ctype)
    headers["x-amzn-waf-action"] = kind.lower()
    return status, headers, body


def _run_rule(st, ru, req, ctx, prefix, rg_name, bodies, ov_map, group_override_count, out):
    """Evaluate one plain rule; appends to ``out``; -> terminating decision dict or None."""
    stmt = ru["Statement"]
    rule_key = (out["acl_arn"], rg_name, ru["Name"])
    matched = _ev(st, stmt, req, ctx, rule_key)
    ev = {"Name": ru["Name"], "Matched": matched, "RuleGroup": rg_name}
    if not matched:
        out["RuleEvaluations"].append(ev)
        return None
    for lbl in ru.get("RuleLabels") or []:
        full = prefix + lbl["Name"]
        ctx["labels"].add(full)
        out["_labels_ordered"].append(full)
    action = ov_map.get(ru["Name"]) or ru.get("Action") or {"Count": {}}
    kind = _kind(action)
    node = action[next(iter(action))]
    overridden = None
    if group_override_count and kind != "COUNT":
        overridden, kind, node = kind, "COUNT", {}
    if kind in ("CAPTCHA", "CHALLENGE") and _token_ok(req):
        kind, node = "COUNT", {}
        ev["Note"] = "valid aws-waf-token present"
    ev.update(Action=kind, OverriddenAction=overridden)
    out["RuleEvaluations"].append(ev)
    if kind == "COUNT":
        ins = [h for h in (node or {}).get("CustomRequestHandling", {}).get("InsertHeaders", [])]
        out["RequestHeadersInserted"] += [{"Name": "x-amzn-waf-" + h["Name"], "Value": h["Value"]} for h in ins]
        out["NonTerminatingMatchingRules"].append({"RuleId": ru["Name"], "Action": "COUNT", **({"RuleGroup": rg_name} if rg_name else {})})
        _sample(out, ru, "COUNT", rg_name, 200, req)
        return None
    if kind == "ALLOW":
        ins = (node or {}).get("CustomRequestHandling", {}).get("InsertHeaders", [])
        out["RequestHeadersInserted"] += [{"Name": "x-amzn-waf-" + h["Name"], "Value": h["Value"]} for h in ins]
        return {"Action": "ALLOW", "Rule": ru["Name"], "RuleGroup": rg_name, "Node": node, "Metric": ru["VisibilityConfig"]["MetricName"]}
    return {"Action": kind, "Rule": ru["Name"], "RuleGroup": rg_name, "Node": node, "Metric": ru["VisibilityConfig"]["MetricName"]}


def _sample(out, ru, action, rg_name, code, req, metric=None):
    out["_samples"].append({"acl": out["acl_arn"], "ts": time.time(), "metric": metric or (ru["VisibilityConfig"]["MetricName"] if ru else "Default_Action"),
                            "rule": (ru or {}).get("Name"), "rg": rg_name, "action": action, "code": code, "req": req})


def evaluate(st, acl, req, record=True, now=None):
    """Evaluate ``req`` against the web ACL dict -> result dict (see the module docstring). Pure apart from the rate counters
    (``record=False`` neither counts nor samples)."""
    ctx = {"labels": set(), "now": now if now is not None else time.time(), "record": record}
    out = {"acl_arn": acl["ARN"], "RuleEvaluations": [], "NonTerminatingMatchingRules": [], "RequestHeadersInserted": [], "_labels_ordered": [], "_samples": []}
    bodies = acl.get("CustomResponseBodies") or {}
    term = None
    for ru in sorted(acl.get("Rules") or [], key=lambda r: r.get("Priority", 0)):
        stmt = ru["Statement"]
        if "ManagedRuleGroupStatement" in stmt:
            g = stmt["ManagedRuleGroupStatement"]
            if g.get("VendorName") != "AWS":
                out["RuleEvaluations"].append({"Name": ru["Name"], "Matched": False, "Note": "non-AWS managed rule group is not available in Vyomi"})
                continue
            ov = {x["Name"]: x["ActionToUse"] for x in g.get("RuleActionOverrides") or []}
            excl = {x["Name"] for x in g.get("ExcludedRules") or []}
            grp_count = "Count" in (ru.get("OverrideAction") or {})
            for name, f, rx in MANAGED[g["Name"]]["rules"]:
                if not _managed_hit(f, rx, req):
                    continue
                lbl = _managed_labels(g["Name"], name)
                ctx["labels"].add(lbl)
                out["_labels_ordered"].append(lbl)
                action = {"Count": {}} if name in excl else (ov.get(name) or {"Block": {}})
                kind = _kind(action)
                node = action[next(iter(action))]
                over = None
                if grp_count and kind != "COUNT":
                    over, kind = kind, "COUNT"
                if kind in ("CAPTCHA", "CHALLENGE") and _token_ok(req):
                    kind = "COUNT"
                ev = {"Name": name, "RuleGroup": g["Name"], "Matched": True, "Action": kind, "OverriddenAction": over, "ManagedRuleGroup": True}
                out["RuleEvaluations"].append(ev)
                if kind == "COUNT":
                    out["NonTerminatingMatchingRules"].append({"RuleId": name, "Action": "COUNT", "RuleGroup": g["Name"]})
                    _sample(out, ru, "COUNT", g["Name"], 200, req)
                    continue
                term = {"Action": kind, "Rule": name, "RuleGroup": g["Name"], "Node": node, "Metric": ru["VisibilityConfig"]["MetricName"], "Managed": True, "Bodies": bodies}
                break
            if term:
                break
            continue
        if "RuleGroupReferenceStatement" in stmt:
            rgs = stmt["RuleGroupReferenceStatement"]
            grp = st["groups"].get(rgs["ARN"])
            if not grp:
                continue
            ov = {x["Name"]: x["ActionToUse"] for x in rgs.get("RuleActionOverrides") or []}
            grp_count = "Count" in (ru.get("OverrideAction") or {})
            prefix = "awswaf:%s:rulegroup:%s:" % (ACCOUNT, grp["Name"])
            gctx_bodies = {**bodies, **(grp.get("CustomResponseBodies") or {})}
            for gr in sorted(grp.get("Rules") or [], key=lambda r: r.get("Priority", 0)):
                term = _run_rule(st, gr, req, ctx, prefix, grp["Name"], gctx_bodies, ov, grp_count, out)
                if term:
                    term["Bodies"] = gctx_bodies
                    break
            if term:
                break
            continue
        term = _run_rule(st, ru, req, ctx, "awswaf:%s:webacl:%s:" % (ACCOUNT, acl["Name"]), None, bodies, {}, False, out)
        if term:
            term["Bodies"] = bodies
            break
    res = {"Labels": list(dict.fromkeys(out["_labels_ordered"])), "RuleEvaluations": out["RuleEvaluations"],
           "NonTerminatingMatchingRules": out["NonTerminatingMatchingRules"], "RequestHeadersInserted": out["RequestHeadersInserted"], "WebAclArn": acl["ARN"]}
    if term:
        res.update(Action=term["Action"], DefaultActionUsed=False,
                   TerminatingRule={"Name": term["Rule"], **({"RuleGroup": term["RuleGroup"]} if term.get("RuleGroup") else {}),
                                    "Type": "MANAGED_RULE_GROUP" if term.get("Managed") else "REGULAR" if not term.get("RuleGroup") else "RULE_GROUP", "Action": term["Action"]})
        if term["Action"] == "ALLOW":
            res.update(ResponseCode=200, TerminatingMetric=term["Metric"])
        else:
            code, hdrs, body = _resp_for(term["Action"], term["Node"], term.get("Bodies"))
            res.update(ResponseCode=code, ResponseHeaders=hdrs, ResponseBody=body.decode("utf-8", "replace"), TerminatingMetric=term["Metric"])
        _sample(out, {"Name": term["Rule"], "VisibilityConfig": {"MetricName": term["Metric"]}}, term["Action"], term.get("RuleGroup"), res["ResponseCode"], req)
    else:
        d = acl["DefaultAction"]
        k = _kind(d)
        res.update(Action=k, DefaultActionUsed=True, TerminatingRule=None, TerminatingMetric="Default_Action")
        if k == "BLOCK":
            code, hdrs, body = _resp_for("BLOCK", d["Block"], bodies)
            res.update(ResponseCode=code, ResponseHeaders=hdrs, ResponseBody=body.decode("utf-8", "replace"))
        else:
            ins = (d.get("Allow") or {}).get("CustomRequestHandling", {}).get("InsertHeaders", [])
            res["RequestHeadersInserted"] += [{"Name": "x-amzn-waf-" + h["Name"], "Value": h["Value"]} for h in ins]
            res["ResponseCode"] = 200
        _sample(out, None, k, None, res["ResponseCode"], req)
    res["VyomiApproximation"] = bool(any(e.get("ManagedRuleGroup") for e in out["RuleEvaluations"]) or any(
        "ManagedRuleGroupStatement" in (r.get("Statement") or {}) for r in acl.get("Rules") or []))
    if record:
        _SAMPLES.extend(out["_samples"])
        _publish_metrics(st, acl, out["_samples"], ctx["now"])
        _log(st, acl, req, res, out)
    return res


# ── logging ─────────────────────────────────────────────────────────────────────────────────────────────────────────
def _redact(rec, fields):
    for f in fields or []:
        if "UriPath" in f:
            rec["httpRequest"]["uri"] = "REDACTED"
        elif "QueryString" in f:
            rec["httpRequest"]["args"] = "REDACTED"
        elif "Method" in f:
            rec["httpRequest"]["httpMethod"] = "REDACTED"
        elif "SingleHeader" in f:
            n = f["SingleHeader"]["Name"].lower()
            for h in rec["httpRequest"]["headers"]:
                if h["name"].lower() == n:
                    h["value"] = "REDACTED"
    return rec


def _filter_keeps(cfg, res):
    lf = cfg.get("LoggingFilter")
    if not lf:
        return True
    for flt in lf.get("Filters") or []:
        conds = []
        for c in flt.get("Conditions") or []:
            if "ActionCondition" in c:
                conds.append(c["ActionCondition"]["Action"] == res["Action"] or (c["ActionCondition"]["Action"] == "COUNT" and bool(res["NonTerminatingMatchingRules"])))
            elif "LabelNameCondition" in c:
                conds.append(c["LabelNameCondition"]["LabelName"] in res["Labels"])
        ok = all(conds) if flt.get("Requirement") == "MEETS_ALL" else any(conds)
        if ok:
            return flt["Behavior"] == "KEEP"
    return lf.get("DefaultBehavior") == "KEEP"


def _log(st, acl, req, res, out):
    cfg = st["logging"].get(acl["ARN"])
    if not cfg:
        return
    if not _filter_keeps(cfg, res):
        return
    ts = time.time()
    rec = {"timestamp": int(ts * 1000), "formatVersion": 1, "webaclId": acl["ARN"], "terminatingRuleId": (res["TerminatingRule"] or {}).get("Name", "Default_Action"),
           "terminatingRuleType": (res["TerminatingRule"] or {}).get("Type", "REGULAR"), "action": res["Action"], "terminatingRuleMatchDetails": [],
           "httpSourceName": "VYOMI", "httpSourceId": "-", "ruleGroupList": [], "rateBasedRuleList": [], "nonTerminatingMatchingRules": res["NonTerminatingMatchingRules"],
           "requestHeadersInserted": res["RequestHeadersInserted"] or None, "responseCodeSent": res.get("ResponseCode") if res["Action"] != "ALLOW" else None,
           "httpRequest": {"clientIp": req["ip"], "country": req["country"] or "-", "headers": [{"name": k, "value": v} for k, v in req["headers"].items()],
                           "uri": req["path"], "args": req["qs"], "httpVersion": req["http_version"], "httpMethod": req["method"], "requestId": uuid.uuid4().hex},
           "labels": [{"name": x} for x in res["Labels"]], "vyomi": {"simulated": True, "managedRulesAreApproximations": res["VyomiApproximation"]}}
    _redact(rec, cfg.get("RedactedFields"))
    _LOGS.append({"WebAclArn": acl["ARN"], "Record": rec})
    dest = (cfg.get("LogDestinationConfigs") or [""])[0]
    m = re.match(r"^arn:aws:s3:::([^/]+)(?:/(.*))?$", dest)
    if m and _BOUND is not None:
        try:
            from core import s3_object_core
            if _BOUND.bucket_exists(m.group(1)):
                t = time.gmtime(ts)
                pre = (m.group(2) or "").strip("/")
                key = ("%s/" % pre if pre else "") + "AWSLogs/%s/WAFLogs/%s/%s/%04d/%02d/%02d/%02d/%02d/%s_waflogs_%s_%s_%s_%s.log" % (
                    ACCOUNT, acl["ARN"].split(":")[3], acl["Name"], t.tm_year, t.tm_mon, t.tm_mday, t.tm_hour, t.tm_min, ACCOUNT, acl["ARN"].split(":")[3], acl["Name"],
                    time.strftime("%Y%m%dT%H%MZ", t), secrets.token_hex(4))
                s3_object_core.put_object(_BOUND, m.group(1), key, (json.dumps(rec) + "\n").encode(), {"content-type": "application/json"})
        except Exception:
            pass


_LOG_DEST = [
    (re.compile(r"^arn:aws:s3:::aws-waf-logs-[\w.\-]+(/.*)?$"), "S3 bucket names for WAF logs must start with aws-waf-logs-"),
    (re.compile(r"^arn:aws:logs:[a-z0-9-]+:\d{12}:log-group:aws-waf-logs-[\w.\-/#]+(:\*)?$"), "CloudWatch log group names for WAF logs must start with aws-waf-logs-"),
    (re.compile(r"^arn:aws:firehose:[a-z0-9-]+:\d{12}:deliverystream/aws-waf-logs-[\w.\-]+$"), "Firehose delivery stream names for WAF logs must start with aws-waf-logs-"),
]


def _put_logging(st, r):
    c = r.get("LoggingConfiguration") or {}
    arn = c.get("ResourceArn")
    if arn not in st["acls"]:
        raise _nonexistent()
    dests = c.get("LogDestinationConfigs") or []
    if len(dests) != 1:
        raise _bad("Exactly one log destination is required", "LOG_DESTINATION", dests)
    if not any(rx.match(dests[0]) for rx, _ in _LOG_DEST):
        raise Err("WAFLogDestinationPermissionIssueException", "The log destination is not valid: it must be an S3 bucket, CloudWatch log group or Firehose delivery stream whose name starts with aws-waf-logs-.")
    for f in c.get("RedactedFields") or []:
        if not any(k in f for k in ("UriPath", "QueryString", "Method", "SingleHeader")):
            raise _bad("The redacted field is not valid", "REDACTED_FIELDS", f)
    lf = c.get("LoggingFilter")
    if lf and (lf.get("DefaultBehavior") not in ("KEEP", "DROP") or not lf.get("Filters")):
        raise _bad("LoggingFilter needs Filters and a DefaultBehavior (KEEP | DROP)", "LOGGING_FILTER")
    c = dict(c)
    c.setdefault("ManagedByFirewallManager", False)
    c.setdefault("LogType", "WAF_LOGS")
    c.setdefault("LogScope", "CUSTOMER")
    st["logging"][arn] = c
    return c


# ── associations ────────────────────────────────────────────────────────────────────────────────────────────────────
_ASSOC_RES = [
    ("APPLICATION_LOAD_BALANCER", re.compile(r"^arn:aws:elasticloadbalancing:[a-z0-9-]+:\d{12}:loadbalancer/app/[\w\-]+/[0-9a-f]+$")),
    ("API_GATEWAY", re.compile(r"^arn:aws:apigateway:[a-z0-9-]+::/(?:restapis|apis)/[A-Za-z0-9]+/stages/[^/]+$")),
    ("APPSYNC", re.compile(r"^arn:aws:appsync:[a-z0-9-]+:\d{12}:apis/[A-Za-z0-9]+$")),
    ("COGNITO_USER_POOL", re.compile(r"^arn:aws:cognito-idp:[a-z0-9-]+:\d{12}:userpool/[\w\-]+$")),
    ("APP_RUNNER_SERVICE", re.compile(r"^arn:aws:apprunner:[a-z0-9-]+:\d{12}:service/[\w\-]+/[0-9a-f]+$")),
    ("VERIFIED_ACCESS_INSTANCE", re.compile(r"^arn:aws:ec2:[a-z0-9-]+:\d{12}:verified-access-instance/[\w\-]+$")),
    ("AMPLIFY", re.compile(r"^arn:aws:amplify:[a-z0-9-]+:\d{12}:apps/[\w\-]+$")),
]


def _res_type(arn):
    for t, rx in _ASSOC_RES:
        if rx.match(arn or ""):
            return t
    return None


def _cloudfront_assoc():
    """{web ACL ARN: [distribution ARNs]} read from the CloudFront store's distribution configs (WebACLId)."""
    out = {}
    root = (_BOUND.account if _BOUND is not None else _FALLBACK).get("cloudfront", {}).get("dist", {}).get("dists", {})
    for d in root.values():
        m = re.search(r"<WebACLId>([^<]+)</WebACLId>", d.get("cfg", ""))
        if m:
            out.setdefault(m.group(1), []).append("arn:aws:cloudfront::%s:distribution/%s" % (ACCOUNT, d["id"]))
    return out


def acl_for_resource(arn):
    """-> the web ACL dict associated with a resource ARN, else None. Handles API Gateway stage ARNs of any region, ALB ARNs and
    CloudFront distribution ARNs (via the distribution's WebACLId)."""
    st = _st()
    a = st["assoc"].get(arn)
    if a and a in st["acls"]:
        return st["acls"][a]
    if arn and ":distribution/" in arn:
        for acl_arn, dists in _cloudfront_assoc().items():
            if arn in dists and acl_arn in st["acls"]:
                return st["acls"][acl_arn]
    return None


def acl_for_stage(api_id, stage):
    st = _st()
    suffix = re.compile(r"/(?:restapis|apis)/%s/stages/%s$" % (re.escape(api_id), re.escape(stage)))
    for res, acl_arn in st["assoc"].items():
        if suffix.search(res) and acl_arn in st["acls"]:
            return st["acls"][acl_arn]
    return None


def enforce(acl, method, path, query, headers, body, source_ip="127.0.0.1", now=None):
    """-> None to let the request through, else a router response dict for a Block / CAPTCHA / Challenge decision."""
    req = make_request(method, path, query if isinstance(query, str) else {k: v for k, v in (query or {}).items()}, headers, body, source_ip)
    res = evaluate(_st(), acl, req, True, now)
    if res["Action"] == "ALLOW":
        return None
    return {"status": res["ResponseCode"], "headers": dict(res["ResponseHeaders"]), "body": res["ResponseBody"].encode()}


def check_resource(resource_arn, method, path, query, headers, body, source_ip="127.0.0.1", now=None):
    """Enforcement hook for non-API-Gateway data planes (the local ALB forward path): the ACL associated with ``resource_arn``."""
    try:
        acl = acl_for_resource(resource_arn)
        return enforce(acl, method, path, query, headers, body, source_ip, now) if acl else None
    except Exception:
        return None


def check_stage(api_id, stage, method, path, query, headers, body, source_ip="127.0.0.1", now=None):
    try:
        acl = acl_for_stage(api_id, stage)
        return enforce(acl, method, path, query, headers, body, source_ip, now) if acl else None
    except Exception:
        return None


# ── operations ──────────────────────────────────────────────────────────────────────────────────────────────────────
_REL_ACL_KEYS = ("Name", "Id", "ARN", "DefaultAction", "Description", "Rules", "VisibilityConfig", "Capacity", "PreProcessFirewallManagerRuleGroups",
                 "PostProcessFirewallManagerRuleGroups", "ManagedByFirewallManager", "LabelNamespace", "CustomResponseBodies", "CaptchaConfig", "ChallengeConfig",
                 "TokenDomains", "AssociationConfig")


def _acl_view(a):
    v = {k: a[k] for k in _REL_ACL_KEYS if k in a}
    return v


def _create_acl(st, r, region):
    scope = _scope(r)
    _need(r, "Name", "VisibilityConfig")
    _name_ok(r["Name"], "NAME")
    _default_action(r)
    _vis(r["VisibilityConfig"])
    if any(a["Name"] == r["Name"] and a["_scope"] == scope for a in st["acls"].values()):
        raise _dup()
    _validate_rules(st, r.get("Rules"), scope)
    cap = _rules_wcu(st, r.get("Rules"))
    if cap > MAX_WCU:
        raise Err("WAFLimitsExceededException", "AWS WAF couldn't perform the operation because you exceeded your resource limit. The web ACL capacity is %d WCU; this one needs %d." % (MAX_WCU, cap))
    i = str(uuid.uuid4())
    a = {"Name": r["Name"], "Id": i, "ARN": _arn(region, scope, "webacl", r["Name"], i), "DefaultAction": r["DefaultAction"], "Description": r.get("Description", ""),
         "Rules": r.get("Rules") or [], "VisibilityConfig": r["VisibilityConfig"], "Capacity": cap, "ManagedByFirewallManager": False,
         "LabelNamespace": "awswaf:%s:webacl:%s:" % (ACCOUNT, r["Name"]), "CustomResponseBodies": _bodies(r), "LockToken": str(uuid.uuid4()), "_scope": scope}
    for k in ("CaptchaConfig", "ChallengeConfig", "TokenDomains", "AssociationConfig"):
        if r.get(k):
            a[k] = r[k]
    if not a["CustomResponseBodies"]:
        a.pop("CustomResponseBodies")
    st["acls"][a["ARN"]] = a
    st["tags"][a["ARN"]] = {t["Key"]: t["Value"] for t in r.get("Tags") or []}
    return {"Summary": _summary(a)}


def _create_group(st, r, region):
    scope = _scope(r)
    _need(r, "Name", "Capacity", "VisibilityConfig")
    _name_ok(r["Name"], "NAME")
    _vis(r["VisibilityConfig"])
    if any(a["Name"] == r["Name"] and a["_scope"] == scope for a in st["groups"].values()):
        raise _dup()
    if not (1 <= int(r["Capacity"]) <= MAX_WCU):
        raise _bad("Capacity must be between 1 and %d" % MAX_WCU, "CAPACITY", r["Capacity"])
    _validate_rules(st, r.get("Rules"), scope, in_group=True)
    if _rules_wcu(st, r.get("Rules")) > int(r["Capacity"]):
        raise Err("WAFLimitsExceededException", "AWS WAF couldn't perform the operation because you exceeded your resource limit: the rules need %d WCU but the rule group capacity is %d." % (_rules_wcu(st, r.get("Rules")), r["Capacity"]))
    i = str(uuid.uuid4())
    g = {"Name": r["Name"], "Id": i, "ARN": _arn(region, scope, "rulegroup", r["Name"], i), "Capacity": int(r["Capacity"]), "Description": r.get("Description", ""), "Rules": r.get("Rules") or [],
         "VisibilityConfig": r["VisibilityConfig"], "LabelNamespace": "awswaf:%s:rulegroup:%s:" % (ACCOUNT, r["Name"]), "CustomResponseBodies": _bodies(r),
         "AvailableLabels": [{"Name": "awswaf:%s:rulegroup:%s:%s" % (ACCOUNT, r["Name"], l["Name"])} for ru in r.get("Rules") or [] for l in ru.get("RuleLabels") or []],
         "ConsumedLabels": [], "LockToken": str(uuid.uuid4()), "_scope": scope}
    if not g["CustomResponseBodies"]:
        g.pop("CustomResponseBodies")
    st["groups"][g["ARN"]] = g
    st["tags"][g["ARN"]] = {t["Key"]: t["Value"] for t in r.get("Tags") or []}
    return {"Summary": _summary(g)}


def _used_by(st, arn):
    return any(arn in json.dumps(a.get("Rules", [])) for a in list(st["acls"].values()) + list(st["groups"].values()))


def _tag_list(st, arn):
    return [{"Key": k, "Value": v} for k, v in st["tags"].get(arn, {}).items()]


def _flat_kv(r, key):
    return {t["Key"]: t["Value"] for t in r.get(key) or []}


def _sampled(st, r):
    acl = _acl_by_arn(st, r.get("WebAclArn"))
    _scope(r)
    tw = r.get("TimeWindow") or {}
    t0, t1 = float(tw.get("StartTime", 0)), float(tw.get("EndTime", time.time() + 1))
    if t1 <= t0:
        raise _bad("EndTime must be after StartTime", "TIME_WINDOW")
    items = [s for s in _SAMPLES if s["acl"] == acl["ARN"] and t0 <= s["ts"] <= t1 and (r.get("RuleMetricName") in (s["metric"], "ALL"))]
    n = int(r.get("MaxItems") or 100)
    vis = {ru["VisibilityConfig"]["MetricName"] for ru in acl.get("Rules", [])} | {"Default_Action", "ALL"}
    if r.get("RuleMetricName") not in vis and not items:
        raise _nonexistent()
    out = []
    for s in items[-n:]:
        q = s["req"]
        out.append({"Request": {"ClientIP": q["ip"], "Country": q["country"] or "-", "URI": q["path"], "Method": q["method"], "HTTPVersion": q["http_version"],
                                "Headers": [{"Name": k, "Value": v} for k, v in q["headers"].items()]},
                    "Weight": 1, "Timestamp": s["ts"], "Action": s["action"], **({"RuleNameWithinRuleGroup": s["rule"]} if s["rule"] else {}), "ResponseCodeSent": s["code"]})
    return {"SampledRequests": out, "PopulationSize": len(items), "TimeWindow": {"StartTime": t0, "EndTime": t1}}


def _vyomi_eval(st, r, region):
    rq = r.get("Request") or {}
    acl = None
    if r.get("WebACLArn"):
        acl = _acl_by_arn(st, r["WebACLArn"])
    elif r.get("ResourceArn"):
        acl = acl_for_resource(r["ResourceArn"])
        if not acl:
            raise _nonexistent()
    elif r.get("Name") and r.get("Id"):
        acl = _find(st["acls"], r)
    else:
        raise _bad("WebACLArn, ResourceArn or Name + Id + Scope is required", "WEB_ACL")
    req = make_request(rq.get("Method", "GET"), rq.get("Uri") or rq.get("URI") or "/", rq.get("QueryString") if rq.get("QueryString") is not None else rq.get("Query"),
                       rq.get("Headers"), rq.get("Body", ""), rq.get("SourceIp") or rq.get("ClientIP") or "127.0.0.1", rq.get("Country", ""), rq.get("HttpVersion", "HTTP/1.1"))
    res = evaluate(st, acl, req, bool(r.get("Record", False)), float(r["Now"]) if r.get("Now") is not None else None)
    res["Vyomi"] = {"simulated": True, "note": "Managed rule groups are Vyomi approximations; Record=false (default) does not feed rate counters, sampled requests or logs."}
    return res


def wafv2_call(op, r, region):   # noqa: C901 - one dispatch table
    st = _st()
    if op == "CreateWebACL":
        return _create_acl(st, r, region)
    if op == "GetWebACL":
        a = _find(st["acls"], r)
        return {"WebACL": _acl_view(a), "LockToken": a["LockToken"], "ApplicationIntegrationURL": "https://%s.vyomi.local/sdk" % a["Id"][:8]}
    if op == "ListWebACLs":
        scope = _scope(r)
        return _page([_summary(a) for a in st["acls"].values() if a["_scope"] == scope and (scope == "CLOUDFRONT" or ":%s:" % region in a["ARN"])], r, "WebACLs")
    if op == "UpdateWebACL":
        a = _find(st["acls"], r)
        _lock(a, r)
        _default_action(r)
        _need(r, "VisibilityConfig")
        _vis(r["VisibilityConfig"])
        _validate_rules(st, r.get("Rules"), a["_scope"])
        cap = _rules_wcu(st, r.get("Rules"))
        if cap > MAX_WCU:
            raise Err("WAFLimitsExceededException", "AWS WAF couldn't perform the operation because you exceeded your resource limit (web ACL capacity %d)." % MAX_WCU)
        a.update(DefaultAction=r["DefaultAction"], VisibilityConfig=r["VisibilityConfig"], Rules=r.get("Rules") or [], Description=r.get("Description", a.get("Description", "")),
                 Capacity=cap, LockToken=str(uuid.uuid4()))
        cb = _bodies(r)
        a.pop("CustomResponseBodies", None)
        if cb:
            a["CustomResponseBodies"] = cb
        for k in ("CaptchaConfig", "ChallengeConfig", "TokenDomains", "AssociationConfig"):
            a.pop(k, None)
            if r.get(k):
                a[k] = r[k]
        return {"NextLockToken": a["LockToken"]}
    if op == "DeleteWebACL":
        a = _find(st["acls"], r)
        _lock(a, r)
        if any(v == a["ARN"] for v in st["assoc"].values()) or a["ARN"] in _cloudfront_assoc():
            raise _assoc_err()
        st["acls"].pop(a["ARN"])
        st["logging"].pop(a["ARN"], None)
        st["tags"].pop(a["ARN"], None)
        return {}
    if op == "CreateRuleGroup":
        return _create_group(st, r, region)
    if op == "GetRuleGroup":
        if r.get("ARN") and not r.get("Id"):
            g = st["groups"].get(r["ARN"])
            if not g:
                raise _nonexistent()
        else:
            g = _find(st["groups"], r)
        return {"RuleGroup": {k: v for k, v in _strip(g).items()}, "LockToken": g["LockToken"]}
    if op == "ListRuleGroups":
        scope = _scope(r)
        return _page([_summary(g) for g in st["groups"].values() if g["_scope"] == scope], r, "RuleGroups")
    if op == "UpdateRuleGroup":
        g = _find(st["groups"], r)
        _lock(g, r)
        _need(r, "VisibilityConfig")
        _vis(r["VisibilityConfig"])
        _validate_rules(st, r.get("Rules"), g["_scope"], in_group=True)
        if _rules_wcu(st, r.get("Rules")) > g["Capacity"]:
            raise Err("WAFLimitsExceededException", "AWS WAF couldn't perform the operation because the rules exceed the rule group capacity (%d WCU)." % g["Capacity"])
        g.update(Rules=r.get("Rules") or [], VisibilityConfig=r["VisibilityConfig"], Description=r.get("Description", g.get("Description", "")), LockToken=str(uuid.uuid4()),
                 AvailableLabels=[{"Name": "awswaf:%s:rulegroup:%s:%s" % (ACCOUNT, g["Name"], l["Name"])} for ru in r.get("Rules") or [] for l in ru.get("RuleLabels") or []])
        cb = _bodies(r)
        g.pop("CustomResponseBodies", None)
        if cb:
            g["CustomResponseBodies"] = cb
        return {"NextLockToken": g["LockToken"]}
    if op == "DeleteRuleGroup":
        g = _find(st["groups"], r)
        _lock(g, r)
        if _used_by(st, g["ARN"]):
            raise _assoc_err()
        st["groups"].pop(g["ARN"])
        st["policies"].pop(g["ARN"], None)
        return {}
    if op == "CreateIPSet":
        scope = _scope(r)
        _need(r, "Name", "IPAddressVersion")
        _name_ok(r["Name"], "NAME")
        if r["IPAddressVersion"] not in ("IPV4", "IPV6"):
            raise _bad("IPAddressVersion must be IPV4 or IPV6", "IP_ADDRESS_VERSION", r["IPAddressVersion"])
        if any(s["Name"] == r["Name"] and s["_scope"] == scope for s in st["ipsets"].values()):
            raise _dup()
        addrs = _ips(r.get("Addresses"), r["IPAddressVersion"])
        i = str(uuid.uuid4())
        s = {"Name": r["Name"], "Id": i, "ARN": _arn(region, scope, "ipset", r["Name"], i), "Description": r.get("Description", ""), "IPAddressVersion": r["IPAddressVersion"],
             "Addresses": addrs, "LockToken": str(uuid.uuid4()), "_scope": scope}
        st["ipsets"][s["ARN"]] = s
        st["tags"][s["ARN"]] = _flat_kv(r, "Tags")
        return {"Summary": _summary(s)}
    if op == "GetIPSet":
        s = _find(st["ipsets"], r)
        return {"IPSet": _strip(s), "LockToken": s["LockToken"]}
    if op == "ListIPSets":
        scope = _scope(r)
        return _page([_summary(s) for s in st["ipsets"].values() if s["_scope"] == scope], r, "IPSets")
    if op == "UpdateIPSet":
        s = _find(st["ipsets"], r)
        _lock(s, r)
        s.update(Addresses=_ips(r.get("Addresses"), s["IPAddressVersion"]), Description=r.get("Description", s["Description"]), LockToken=str(uuid.uuid4()))
        return {"NextLockToken": s["LockToken"]}
    if op == "DeleteIPSet":
        s = _find(st["ipsets"], r)
        _lock(s, r)
        if _used_by(st, s["ARN"]):
            raise _assoc_err()
        st["ipsets"].pop(s["ARN"])
        return {}
    if op == "CreateRegexPatternSet":
        scope = _scope(r)
        _need(r, "Name", "RegularExpressionList")
        _name_ok(r["Name"], "NAME")
        if any(s["Name"] == r["Name"] and s["_scope"] == scope for s in st["regexsets"].values()):
            raise _dup()
        pats = _regexes(r["RegularExpressionList"])
        i = str(uuid.uuid4())
        s = {"Name": r["Name"], "Id": i, "ARN": _arn(region, scope, "regexpatternset", r["Name"], i), "Description": r.get("Description", ""), "RegularExpressionList": pats,
             "LockToken": str(uuid.uuid4()), "_scope": scope}
        st["regexsets"][s["ARN"]] = s
        st["tags"][s["ARN"]] = _flat_kv(r, "Tags")
        return {"Summary": _summary(s)}
    if op == "GetRegexPatternSet":
        s = _find(st["regexsets"], r)
        return {"RegexPatternSet": _strip(s), "LockToken": s["LockToken"]}
    if op == "ListRegexPatternSets":
        scope = _scope(r)
        return _page([_summary(s) for s in st["regexsets"].values() if s["_scope"] == scope], r, "RegexPatternSets")
    if op == "UpdateRegexPatternSet":
        s = _find(st["regexsets"], r)
        _lock(s, r)
        s.update(RegularExpressionList=_regexes(r.get("RegularExpressionList") or []), Description=r.get("Description", s["Description"]), LockToken=str(uuid.uuid4()))
        return {"NextLockToken": s["LockToken"]}
    if op == "DeleteRegexPatternSet":
        s = _find(st["regexsets"], r)
        _lock(s, r)
        if _used_by(st, s["ARN"]):
            raise _assoc_err()
        st["regexsets"].pop(s["ARN"])
        return {}
    if op == "CheckCapacity":
        scope = _scope(r)
        _validate_rules(st, r.get("Rules"), scope)
        cap = _rules_wcu(st, r.get("Rules"))
        if cap > MAX_WCU:
            raise Err("WAFLimitsExceededException", "AWS WAF couldn't perform the operation because you exceeded your resource limit (%d WCU)." % MAX_WCU)
        return {"Capacity": cap}
    if op == "AssociateWebACL":
        acl = st["acls"].get(r.get("WebACLArn"))
        if not acl:
            raise _nonexistent()
        res = r.get("ResourceArn", "")
        if acl["_scope"] == "CLOUDFRONT":
            raise _bad("A CLOUDFRONT-scope web ACL is associated through the distribution's WebACLId, not AssociateWebACL", "SCOPE_VALUE", "CLOUDFRONT")
        if not _res_type(res):
            raise _bad("The ARN isn't valid. A valid ARN begins with arn: and includes other information separated by colons or slashes", "RESOURCE_ARN", res)
        st["assoc"][res] = acl["ARN"]
        return {}
    if op == "DisassociateWebACL":
        if not _res_type(r.get("ResourceArn", "")):
            raise _bad("The ARN isn't valid", "RESOURCE_ARN", r.get("ResourceArn"))
        st["assoc"].pop(r.get("ResourceArn"), None)
        return {}
    if op == "GetWebACLForResource":
        res = r.get("ResourceArn", "")
        if not _res_type(res) and ":distribution/" not in res:
            raise _bad("The ARN isn't valid", "RESOURCE_ARN", res)
        a = acl_for_resource(res)
        return {"WebACL": _acl_view(a)} if a else {}
    if op == "ListResourcesForWebACL":
        a = st["acls"].get(r.get("WebACLArn"))
        if not a:
            raise _nonexistent()
        rt = r.get("ResourceType")
        arns = sorted(k for k, v in st["assoc"].items() if v == a["ARN"] and (not rt or _res_type(k) == rt))
        return {"ResourceArns": arns}
    if op == "PutLoggingConfiguration":
        return {"LoggingConfiguration": _put_logging(st, r)}
    if op == "GetLoggingConfiguration":
        c = st["logging"].get(r.get("ResourceArn"))
        if not c:
            raise _nonexistent()
        return {"LoggingConfiguration": c}
    if op == "DeleteLoggingConfiguration":
        if r.get("ResourceArn") not in st["logging"]:
            raise _nonexistent()
        st["logging"].pop(r["ResourceArn"])
        return {}
    if op == "ListLoggingConfigurations":
        scope = _scope(r)
        items = [c for a, c in st["logging"].items() if a in st["acls"] and st["acls"][a]["_scope"] == scope and (not r.get("LogScope") or c.get("LogScope") == r["LogScope"])]
        return _page(items, r, "LoggingConfigurations")
    if op == "PutPermissionPolicy":
        _need(r, "ResourceArn", "Policy")
        if r["ResourceArn"] not in st["groups"]:
            raise _nonexistent()
        try:
            doc = json.loads(r["Policy"])
        except ValueError:
            raise Err("WAFInvalidPermissionPolicyException", "The permission policy is not valid JSON.")
        stmts = doc.get("Statement")
        stmts = [stmts] if isinstance(stmts, dict) else stmts or []
        if not stmts or any(not s.get("Principal") or s.get("Effect") != "Allow" for s in stmts):
            raise Err("WAFInvalidPermissionPolicyException", "A rule group permission policy needs Allow statements with a Principal (cross-account sharing).")
        st["policies"][r["ResourceArn"]] = r["Policy"]
        return {}
    if op == "GetPermissionPolicy":
        if r.get("ResourceArn") not in st["groups"]:
            raise _nonexistent()
        if r["ResourceArn"] not in st["policies"]:
            return {}
        return {"Policy": st["policies"][r["ResourceArn"]]}
    if op == "DeletePermissionPolicy":
        if r.get("ResourceArn") not in st["groups"]:
            raise _nonexistent()
        st["policies"].pop(r["ResourceArn"], None)
        return {}
    if op == "CreateAPIKey":
        scope = _scope(r)
        doms = r.get("TokenDomains") or []
        if not doms or any(not re.fullmatch(r"[A-Za-z0-9.\-]{1,253}", d) for d in doms):
            raise _bad("TokenDomains must contain valid domain names", "TOKEN_DOMAINS", doms)
        if sum(1 for k in st["apikeys"].values() if k["Scope"] == scope) >= 5:
            raise Err("WAFLimitsExceededException", "AWS WAF couldn't perform the operation because you exceeded your resource limit (5 API keys per scope).")
        key = base64.b64encode(secrets.token_bytes(48)).decode()
        st["apikeys"][key] = {"Scope": scope, "TokenDomains": list(doms), "CreationTimestamp": time.time(), "Version": 1}
        return {"APIKey": key}
    if op == "ListAPIKeys":
        scope = _scope(r)
        items = [{"TokenDomains": v["TokenDomains"], "APIKey": k, "CreationTimestamp": v["CreationTimestamp"], "Version": v["Version"]} for k, v in st["apikeys"].items() if v["Scope"] == scope]
        out = _page(items, r, "APIKeySummaries")
        out["ApplicationIntegrationURL"] = "https://api.vyomi.local/%s/sdk" % scope.lower()
        return out
    if op == "GetDecryptedAPIKey":
        scope = _scope(r)
        k = st["apikeys"].get(r.get("APIKey"))
        if not k or k["Scope"] != scope:
            raise _nonexistent()
        return {"TokenDomains": k["TokenDomains"], "CreationTimestamp": k["CreationTimestamp"]}
    if op == "DeleteAPIKey":
        scope = _scope(r)
        k = st["apikeys"].get(r.get("APIKey"))
        if not k or k["Scope"] != scope:
            raise _nonexistent()
        st["apikeys"].pop(r["APIKey"])
        return {}
    if op in ("TagResource", "UntagResource", "ListTagsForResource"):
        arn = r.get("ResourceARN", "")
        if arn not in st["acls"] and arn not in st["groups"] and arn not in st["ipsets"] and arn not in st["regexsets"]:
            raise _nonexistent()
        t = st["tags"].setdefault(arn, {})
        if op == "TagResource":
            t.update(_flat_kv(r, "Tags"))
            return {}
        if op == "UntagResource":
            for k in r.get("TagKeys") or []:
                t.pop(k, None)
            return {}
        return {"TagInfoForResource": {"ResourceARN": arn, "TagList": _tag_list(st, arn)}}
    if op == "ListAvailableManagedRuleGroups":
        _scope(r)
        return _page([{"VendorName": "AWS", "Name": n, "VersioningSupported": True, "Description": g["desc"]} for n, g in MANAGED.items()], r, "ManagedRuleGroups")
    if op == "DescribeManagedRuleGroup":
        _scope(r)
        g = MANAGED.get(r.get("Name")) if r.get("VendorName") == "AWS" else None
        if not g:
            raise _nonexistent()
        return {"VersionName": r.get("VersionName") or _VER, "SnsTopicArn": "arn:aws:sns:us-east-1:248400274283:aws-managed-waf-rule-notifications", "Capacity": g["wcu"],
                "Rules": [{"Name": n, "Action": {"Block": {}}} for n, _, _ in g["rules"]], "LabelNamespace": "awswaf:managed:aws:%s:" % g["ns"],
                "AvailableLabels": [{"Name": _managed_labels(r["Name"], n)} for n, _, _ in g["rules"]], "ConsumedLabels": []}
    if op == "ListAvailableManagedRuleGroupVersions":
        _scope(r)
        if r.get("VendorName") != "AWS" or r.get("Name") not in MANAGED:
            raise _nonexistent()
        return {"Versions": [{"Name": _VER, "LastUpdateTimestamp": 1735689600.0}], "CurrentDefaultVersion": _VER}
    if op == "DescribeAllManagedProducts" or op == "DescribeManagedProductsByVendor":
        _scope(r)
        if op.endswith("ByVendor") and r.get("VendorName") != "AWS":
            return {"ManagedProducts": []}
        return {"ManagedProducts": [{"VendorName": "AWS", "ManagedRuleSetName": n, "ProductId": "vyomi-%s" % g["ns"], "ProductLink": "https://docs.aws.amazon.com/waf/latest/developerguide/aws-managed-rule-groups.html",
                                     "ProductTitle": n.replace("AWSManagedRules", "").replace("RuleSet", " rule set"), "ProductDescription": g["desc"], "IsVersioningSupported": True,
                                     "IsAdvancedManagedRuleSet": False} for n, g in MANAGED.items()]}
    if op == "ListManagedRuleSets":
        _scope(r)
        return {"ManagedRuleSets": []}
    if op in ("GetManagedRuleSet", "PutManagedRuleSetVersions", "UpdateManagedRuleSetVersionExpiryDate"):
        _scope(r)
        raise _nonexistent()   # managed rule sets belong to AWS Marketplace sellers; this account has none
    if op == "ListMobileSdkReleases":
        if r.get("Platform") not in ("IOS", "ANDROID"):
            raise _bad("Platform must be IOS or ANDROID", "PLATFORM", r.get("Platform"))
        return {"ReleaseSummaries": [{"ReleaseVersion": v, "Timestamp": 1735689600.0 - i * 2592000} for i, v in enumerate(("1.2.0", "1.1.0", "1.0.0"))]}
    if op in ("GetMobileSdkRelease", "GenerateMobileSdkReleaseUrl"):
        if r.get("Platform") not in ("IOS", "ANDROID") or r.get("ReleaseVersion") not in ("1.2.0", "1.1.0", "1.0.0"):
            raise _nonexistent()
        if op == "GenerateMobileSdkReleaseUrl":
            return {"Url": "https://sdk.vyomi.local/waf/%s/%s/aws-waf-mobile-sdk.zip" % (r["Platform"].lower(), r["ReleaseVersion"])}
        return {"MobileSdkRelease": {"ReleaseVersion": r["ReleaseVersion"], "Timestamp": 1735689600.0, "ReleaseNotes": "Vyomi stub release notes for the AWS WAF %s SDK." % r["Platform"], "Tags": []}}
    if op == "DeleteFirewallManagerRuleGroups":
        a = _acl_by_arn(st, r.get("WebACLArn"))
        if r.get("WebACLLockToken") != a["LockToken"]:
            raise _lockerr()
        a["LockToken"] = str(uuid.uuid4())
        return {"NextWebACLLockToken": a["LockToken"]}
    if op == "GetSampledRequests":
        return _sampled(st, r)
    if op == "GetRateBasedStatementManagedKeys":
        scope = _scope(r)
        a = _find(st["acls"], {"Name": r.get("WebACLName"), "Id": r.get("WebACLId"), "Scope": scope})
        rules = a["Rules"]
        ru = next((x for x in rules if x["Name"] == r.get("RuleName")), None)
        if ru is None and r.get("RuleGroupRuleName"):
            grp = next((st["groups"][x["Statement"]["RuleGroupReferenceStatement"]["ARN"]] for x in rules if x["Name"] == r["RuleName"] and "RuleGroupReferenceStatement" in x["Statement"]), None)
            ru = next((x for x in (grp or {}).get("Rules", []) if x["Name"] == r["RuleGroupRuleName"]), None)
        if ru is None:
            raise _nonexistent()
        rb = ru["Statement"].get("RateBasedStatement")
        if rb is None:
            raise Err("WAFInvalidOperationException", "The rule is not a rate-based rule.")
        if rb.get("AggregateKeyType") not in ("IP", "FORWARDED_IP"):
            raise Err("WAFUnsupportedAggregateKeyTypeException", "Managed keys are only available for IP and FORWARDED_IP aggregation.")
        keys = set()
        for (acl_arn, rg, rn), ks in _RATE_BLOCKED.items():
            if acl_arn == a["ARN"] and rn == (r.get("RuleGroupRuleName") or r["RuleName"]):
                keys |= ks
        v4 = sorted(k for k in keys if ":" not in k)
        v6 = sorted(k for k in keys if ":" in k)
        return {"ManagedKeysIPV4": {"IPAddressVersion": "IPV4", "Addresses": [x + "/32" for x in v4]}, "ManagedKeysIPV6": {"IPAddressVersion": "IPV6", "Addresses": [x + "/128" for x in v6]}}
    if op == "GetTopPathStatisticsByTraffic":
        a = _acl_by_arn(st, r.get("WebAclArn"))
        tw = r.get("TimeWindow") or {}
        t0, t1 = float(tw.get("StartTime", 0)), float(tw.get("EndTime", time.time() + 1))
        counts: dict = {}
        for s in _SAMPLES:
            if s["acl"] == a["ARN"] and t0 <= s["ts"] <= t1 and s["req"]["path"].startswith(r.get("UriPathPrefix") or "/"):
                counts[s["req"]["path"]] = counts.get(s["req"]["path"], 0) + 1
        total = sum(counts.values())
        rows = sorted(counts.items(), key=lambda x: -x[1])[: int(r.get("Limit") or 10)]
        return {"PathStatistics": [{"Path": p, "RequestCount": n, "Percentage": round(100.0 * n / total, 2), "TopBots": []} for p, n in rows], "TotalRequestCount": total, "TopCategories": []}
    if op in ("ListEvents", "ListEventsByWebACL"):
        _scope(r)
        if op == "ListEventsByWebACL":
            _acl_by_arn(st, r.get("WebAclArn"))
        return {"Events": []}
    if op == "GetEvent":
        _scope(r)
        raise _nonexistent()
    if op == "ListEventActors":
        _scope(r)
        return {"EventActors": []}
    if op == "GetEventActor":
        _scope(r)
        raise _nonexistent()
    if op == "GetRevenueStatistics":
        _scope(r)
        return {"SourceStatistics": [], "RevenuePathStatistics": []}
    if op == "GetRevenueStatisticsSummary":
        _scope(r)
        return {"RevenueBreakdown": {"TotalAmount": "0", "VerifiedAmount": "0", "UnverifiedAmount": "0", "Currency": "USDC", "TotalSettled": 0, "TotalMonetizeServed": 0}}
    if op == "GetRevenueStatisticsTimeSeries":
        _scope(r)
        return {"DataPoints": []}
    if op == "ListSettlementRecords":
        _scope(r)
        return {"Settlements": []}
    if op == "VyomiEvaluateRequest":
        return _vyomi_eval(st, r, region)
    if op == "VyomiListLogRecords":
        items = [x for x in _LOGS if not r.get("WebAclArn") or x["WebAclArn"] == r["WebAclArn"]]
        return {"Records": [x["Record"] for x in items[-int(r.get("Limit") or 50):]]}
    if op == "VyomiAssociations":
        _scope(r)
        cf = _cloudfront_assoc()
        return {"Associations": [{"ResourceArn": k, "WebACLArn": v, "ResourceType": _res_type(k)} for k, v in sorted(st["assoc"].items())] +
                [{"ResourceArn": d, "WebACLArn": a, "ResourceType": "CLOUDFRONT_DISTRIBUTION"} for a, ds in sorted(cf.items()) for d in ds]}
    if op == "VyomiResetRuntime":
        reset_runtime()
        return {}
    raise Err("NotImplementedException", "wafv2 %s is not implemented by this simulator" % op, 501)


def _ips(addrs, version):
    out = []
    for a in addrs or []:
        try:
            n = ipaddress.ip_network(a, strict=False)
        except ValueError:
            raise _bad("The IP address %s is not valid" % a, "IP_ADDRESS", a)
        if "/" not in a or (n.version == 4) != (version == "IPV4"):
            raise _bad("The IP address %s must be in CIDR notation and match IPAddressVersion %s" % (a, version), "IP_ADDRESS", a)
        out.append(a)
    return out


def _regexes(lst):
    out = []
    for x in lst or []:
        s = x.get("RegexString") if isinstance(x, dict) else x
        try:
            re.compile(s)
        except (re.error, TypeError):
            raise Err("WAFInvalidParameterException", "Error reason: The regular expression is not valid, field: REGEX_PATTERN_SET, parameter: %s" % s)
        out.append({"RegexString": s})
    return out


def _resp(status, doc, extra=None):
    h = {"content-type": "application/x-amz-json-1.1"}
    h.update(extra or {})
    return {"status": status, "headers": h, "body": json.dumps(doc).encode()}


def handle(store, lheaders, body):
    """Wire entry: ``lheaders`` lower-cased request headers (X-Amz-Target, Authorization), ``body`` the JSON-1.1 payload."""
    if store is not None and _BOUND is not store:
        bind(store)
    target = (lheaders.get("x-amz-target", "") or "").rsplit(".", 1)[-1]
    m = re.search(r"Credential=[^/]+/\d+/([a-z0-9-]+)/", lheaders.get("authorization", "") or "")
    region = m.group(1) if m else DEFAULT_REGION
    try:
        req = json.loads(body or b"{}") if body else {}
        if not isinstance(req, dict):
            raise ValueError
    except ValueError:
        return _resp(400, {"__type": "SerializationException", "message": "Start of structure or map found where not expected."}, {"x-amzn-errortype": "SerializationException"})
    try:
        out = wafv2_call(target, req, region)
        if target.startswith(("Create", "Update", "Delete", "Put", "Associate", "Disassociate", "Tag", "Untag")):
            _persist()
        return _resp(200, out)
    except Err as e:
        return _resp(e.status, {"__type": e.code, "message": e.msg}, {"x-amzn-errortype": e.code})
