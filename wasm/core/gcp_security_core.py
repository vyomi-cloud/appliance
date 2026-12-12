# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""GCP security controls with real behavior: Cloud Armor, VPC Service Controls (Access Context Manager) and Identity-Aware Proxy.

Substrate-independent (stdlib; optional `cryptography` for ES256 IAP JWTs). Deterministic rule engines: every verdict is
computed from the policy objects the caller stored. They are NOT Google's managed engines (grade C: unit-tested, not
differential-tested against the real services). Limits are listed in core/capabilities/gcp/security-controls.json.

Cloud Armor   compute securityPolicies insert/addRule/patchRule/removeRule/getRule/listPreconfiguredExpressionSets are
              validated here (priority, action, expression); the policy itself lives in the schema-driven compute store
              (gcp_wire_ext). Vyomi extension: POST .../global/securityPolicies/{name}/evaluate
VPC-SC        accesscontextmanager v1: accessPolicies, accessLevels (basic + custom CEL), servicePerimeters (regular/bridge,
              ingress/egress rules, dry-run spec vs enforced status, :commit). Vyomi extension:
              POST /v1/accessPolicies/{id}:evaluateAccess  -> allow or a VPC_SERVICE_CONTROLS violation.
IAP           iap.googleapis.com v1: {resource}:iapSettings get/patch, brands, identityAwareProxyClients, plus Vyomi
              extensions POST /v1/projects/{p}/iap_web[/...]:evaluate (IAM roles/iap.httpsResourceAccessor from the
              existing gcp_iam_core policy store + access levels -> allow/deny + signed JWT headers) and GET /v1/vyomi/iap/jwks.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import re
import time
from urllib.parse import unquote_plus

try:
    from core import gcp_cel_core as cel
except ImportError:   # Pyodide flat layout
    import gcp_cel_core as cel  # type: ignore

PRIORITY_MAX = 2147483647
_NOW = lambda: time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())


class _Err(Exception):
    def __init__(self, status, code, msg):
        super().__init__(msg)
        self.status, self.code, self.msg = status, code, msg


def _resp(status, obj):
    return {"status": status, "headers": {"content-type": "application/json"}, "body": json.dumps(obj).encode()}


def _error(status, code, msg):
    return _resp(status, {"error": {"code": status, "message": msg, "status": code}})


def _state(bag):
    s = bag.setdefault("gcp_security", {})
    s.setdefault("seq", 0)
    for k in ("acm_policies", "acm_levels", "acm_perimeters", "ops", "brands", "clients", "rl"):
        s.setdefault(k, {})
    return s


def _ip_in(ip, cidr):
    try:
        if cidr == "*":
            return True
        return ipaddress.ip_address(ip) in ipaddress.ip_network(cidr, strict=False)
    except ValueError:
        return False


# ═════════════════════════════════════════════════════════════════════════════════════════
# Cloud Armor
# ═════════════════════════════════════════════════════════════════════════════════════════
# Preconfigured WAF sets: (signature id, paranoia level, regex, targets). Vyomi pattern checks modelled on the OWASP CRS 3.3
# rule families Cloud Armor names (sqli-v33-stable ...); NOT the full CRS rule bodies.
_SIG = {
    "sqli-v33-stable": [
        ("942100", 1, r"\bunion\b[\s/*()]+(all[\s/*()]+)?select\b", "args"),
        ("942190", 1, r"\b(sleep|benchmark|pg_sleep)\s*\(|waitfor\s+delay\b", "args"),
        ("942110", 1, r"['\"`]\s*(or|and)\s+['\"`(]?\w", "args"),
        ("942140", 1, r"\b(information_schema|mysql\.user|pg_catalog|sys\.databases|sqlite_master)\b", "args"),
        ("942130", 2, r"\b(or|and)\s+(\d+)\s*=\s*\2\b|\b(or|and)\s+(['\"])(\w+)\4\s*=\s*\4\5\4", "args"),
        ("942150", 2, r"\b(concat|char|load_file|group_concat|extractvalue|updatexml)\s*\(", "args"),
        ("942180", 2, r"['\"]\s*(--|#|/\*)|;\s*--", "args"),
        ("942260", 2, r";\s*(drop|insert|update|delete|alter|create|truncate|exec)\b", "args"),
        ("942200", 3, r"/\*.*?\*/", "args"),
        ("942210", 3, r"\b(having|order\s+by|group\s+by)\s+\d+", "args"),
    ],
    "xss-v33-stable": [
        ("941100", 1, r"<\s*script\b", "args"),
        ("941110", 1, r"\bon(error|load|click|mouseover|focus|toggle|begin)\s*=", "args"),
        ("941120", 1, r"\bjavascript\s*:", "args"),
        ("941130", 2, r"<\s*(img|svg|iframe|body|object|embed|video|audio)\b[^>]*\b(src|on\w+|href)\s*=", "args"),
        ("941140", 2, r"<\s*iframe\b", "args"),
        ("941180", 2, r"\bdocument\s*\.\s*(cookie|location|write)", "args"),
        ("941190", 3, r"\bexpression\s*\(|\bvbscript\s*:", "args"),
    ],
    "lfi-v33-stable": [
        ("930100", 1, r"\.\.[/\\]", "args"),
        ("930120", 1, r"/etc/(passwd|shadow|hosts)|/proc/self|\b(boot|win)\.ini\b", "args"),
        ("930130", 2, r"\.(htaccess|htpasswd|env)\b|/\.git/", "args"),
    ],
    "rce-v33-stable": [
        ("932100", 1, r"[;|&`]\s*(cat|ls|id|whoami|uname|wget|curl|nc|netcat|bash|sh|ping)\b", "args"),
        ("932110", 1, r"\$\([^)]*\)|`[^`]+`", "args"),
        ("932160", 2, r"/bin/(ba)?sh\b|\bcmd(\.exe)?\s*/c\b", "args"),
        ("932120", 2, r"\bpowershell(\.exe)?\b|\binvoke-expression\b", "args"),
    ],
    "rfi-v33-stable": [
        ("931100", 1, r"=\s*(https?|ftp)://\d{1,3}(\.\d{1,3}){3}", "args"),
        ("931110", 1, r"\b(include|require|file|path|page|url|template|load)=\s*(https?|ftp|php|data)://", "args"),
    ],
    "scannerdetection-v33-stable": [
        ("913100", 1, r"\b(sqlmap|nikto|nessus|acunetix|havij|nmap|masscan|dirbuster|wpscan|zgrab|gobuster|openvas)\b", "ua"),
        ("913120", 2, r"/(phpmyadmin|\.git/config|\.svn/entries|wp-login\.php|xmlrpc\.php)", "path"),
    ],
    "protocolattack-v33-stable": [
        ("921110", 1, r"[\r\n]\s*(get|post|put|delete|head)\s+/\S*\s+http/", "raw"),
        ("921120", 1, r"[\r\n]\s*(content-(length|type)|set-cookie|location)\s*:", "raw"),
        ("921130", 2, r"%0d|%0a|[\r\n]", "raw"),
    ],
    "php-v33-stable": [
        ("933100", 1, r"<\?(php|=)", "args"),
        ("933110", 1, r"\b(eval|assert|system|shell_exec|passthru|base64_decode|proc_open)\s*\(", "args"),
        ("933130", 2, r"\$_(get|post|request|cookie|server|files)\b", "args"),
    ],
    "java-v33-stable": [
        ("944100", 1, r"java\.lang\.(runtime|processbuilder|class)", "args"),
        ("944110", 1, r"\$\{\s*jndi\s*:\s*(ldap|ldaps|rmi|dns|iiop)", "args"),
        ("944130", 2, r"\bclass\.module\.classloader\b|\bgetruntime\s*\(\)\s*\.\s*exec\b", "args"),
    ],
    "cve-canary": [
        ("044228", 1, r"\$\{[^}]{0,40}(jndi|lower|upper|env|sys)[^}]{0,40}:", "args"),
    ],
}
for _alias in ("sessionfixation-v33-stable", "nodejs-v33-stable"):
    _SIG.setdefault(_alias, [])


def waf_set_names():
    return sorted(_SIG)


def _sig_id(set_name, num):
    base = set_name.split("-")[0]
    return "owasp-crs-v030301-id%s-%s" % (num, base) if set_name != "cve-canary" else "owasp-crs-id%s-cve-canary" % num


def _decoded(s):
    for _ in range(2):
        d = unquote_plus(s)
        if d == s:
            break
        s = d
    return s


def _inspection(request):
    """Strings a WAF signature may inspect, per target."""
    hdrs = {str(k).lower(): str(v) for k, v in (request.get("headers") or {}).items()}
    path, query, body = str(request.get("path", "")), str(request.get("query", "")), str(request.get("body", ""))
    raw = "\n".join([path, query, body] + list(hdrs.values()))
    args = " ".join(_decoded(x) for x in [path, query, body, hdrs.get("cookie", "")] + [v for k, v in hdrs.items() if k not in ("host", "user-agent")])
    return {"args": args, "path": _decoded(path), "ua": hdrs.get("user-agent", ""), "raw": raw + "\n" + _decoded(raw)}


def waf_matches(request, set_name, sensitivity=4, opt_out=(), opt_in=()):
    """Signature ids of `set_name` that match `request` at `sensitivity` (0-4; opt-in ids override the level)."""
    if set_name not in _SIG:
        raise cel.CelError("unknown preconfigured expression set '%s'" % set_name)
    insp = _inspection(request)
    hits = []
    for num, level, rx, target in _SIG[set_name]:
        sid = _sig_id(set_name, num)
        if sid in opt_out or (level > sensitivity and sid not in opt_in):
            continue
        if re.search(rx, insp[target], re.I | re.S):
            hits.append(sid)
    return hits


def preconfigured_expression_sets():
    return {"preconfiguredExpressionSets": {"wafRules": {"expressionSets": [
        {"id": n, "sensitivity": 4, "aliases": [n.replace("-v33-stable", "-stable")] if "v33" in n else [],
         "expressions": [{"id": _sig_id(n, num), "sensitivity": lvl} for num, lvl, _r, _t in _SIG[n]]} for n in sorted(_SIG)]}}}


_ACTION_RE = re.compile(r"^(allow|throttle|rate_based_ban|redirect|deny\((403|404|502)\)|deny\((403|404|502|429)\))$")


def validate_rule(rule, partial=False):
    """Raise _Err(400) for what Compute rejects: priority range, action, match shape, a CEL expression that does not parse."""
    pr = rule.get("priority")
    if not partial or "priority" in rule:
        if not isinstance(pr, int) or isinstance(pr, bool) or not 0 <= pr <= PRIORITY_MAX:
            raise _Err(400, "INVALID_ARGUMENT", "Invalid value for field 'resource.priority': '%s'. Priority must be between 0 and %d." % (pr, PRIORITY_MAX))
    act = rule.get("action")
    if not partial or "action" in rule:
        if not isinstance(act, str) or not _ACTION_RE.match(act) or act in ("deny(429)",):
            raise _Err(400, "INVALID_ARGUMENT", "Invalid value for field 'resource.action': '%s'. Must be one of allow, deny(403), deny(404), deny(502), throttle, rate_based_ban, redirect." % act)
    m = rule.get("match")
    if not partial or "match" in rule:
        if not isinstance(m, dict) or not (m.get("expr") or m.get("versionedExpr")):
            raise _Err(400, "INVALID_ARGUMENT", "Invalid value for field 'resource.match': a match needs 'versionedExpr' + 'config' or 'expr'.")
        if m.get("expr"):
            expr = (m["expr"] or {}).get("expression", "")
            try:
                cel.compile_expr(expr)
            except cel.CelError as e:
                raise _Err(400, "INVALID_ARGUMENT", "Invalid expression: %s" % e)
            for setname in re.findall(r"evaluatePreconfigured(?:Expr|Waf)\(\s*['\"]([^'\"]+)['\"]", expr):
                if setname not in _SIG:
                    raise _Err(400, "INVALID_ARGUMENT", "Invalid expression: unknown preconfigured expression set '%s'." % setname)
        else:
            if m["versionedExpr"] != "SRC_IPS_V1":
                raise _Err(400, "INVALID_ARGUMENT", "Invalid value for field 'resource.match.versionedExpr': only SRC_IPS_V1 is supported.")
            rngs = (m.get("config") or {}).get("srcIpRanges")
            if not rngs:
                raise _Err(400, "INVALID_ARGUMENT", "config.srcIpRanges is required for SRC_IPS_V1.")
            for r in rngs:
                if r != "*":
                    try:
                        ipaddress.ip_network(r, strict=False)
                    except ValueError:
                        raise _Err(400, "INVALID_ARGUMENT", "Invalid IP range '%s'." % r)
    if act in ("throttle", "rate_based_ban") and not partial:
        rl = rule.get("rateLimitOptions") or {}
        th = rl.get("rateLimitThreshold") or {}
        if not th.get("count") or not th.get("intervalSec"):
            raise _Err(400, "INVALID_ARGUMENT", "rateLimitOptions.rateLimitThreshold.count and intervalSec are required for %s." % act)
        if act == "rate_based_ban" and not (rl.get("banThreshold") or {}).get("count"):
            raise _Err(400, "INVALID_ARGUMENT", "rateLimitOptions.banThreshold is required for rate_based_ban.")
        if rl.get("exceedAction") and not re.match(r"^(deny\((403|404|429|502)\)|redirect)$", rl["exceedAction"]):
            raise _Err(400, "INVALID_ARGUMENT", "Invalid rateLimitOptions.exceedAction '%s'." % rl["exceedAction"])


def default_rule():
    return {"kind": "compute#securityPolicyRule", "description": "Default rule, higher priority overrides it", "priority": PRIORITY_MAX,
            "match": {"versionedExpr": "SRC_IPS_V1", "config": {"srcIpRanges": ["*"]}}, "action": "allow", "preview": False}


def _armor_env(request, now):
    hdrs = {str(k).lower(): str(v) for k, v in (request.get("headers") or {}).items()}
    ip = str(request.get("ip") or request.get("clientIp") or "")
    return {"origin": {"ip": ip, "region_code": str(request.get("regionCode", request.get("region_code", ""))).upper(),
                       "asn": int(request.get("asn", 0) or 0), "user_ip": str(request.get("userIp") or ip)},
            "request": {"headers": hdrs, "method": str(request.get("method", "GET")).upper(), "path": str(request.get("path", "/")),
                        "query": str(request.get("query", "")), "scheme": str(request.get("scheme", "https")), "body": str(request.get("body", ""))}}


def _armor_fns(request, hits):
    def in_range(ip, cidr):
        return _ip_in(str(ip), str(cidr))

    def waf_expr(set_name, opt_out=None):
        ids = waf_matches(request, set_name, 4, set(opt_out or []))
        hits.extend(ids)
        return bool(ids)

    def waf(set_name, cfg=None):
        cfg = cfg or {}
        ids = waf_matches(request, set_name, int(cfg.get("sensitivity", 4)), set(cfg.get("opt_out_rule_ids") or []), set(cfg.get("opt_in_rule_ids") or []))
        hits.extend(ids)
        return bool(ids)
    return {"inIpRange": in_range, "evaluatePreconfiguredExpr": waf_expr, "evaluatePreconfiguredWaf": waf}


def _rule_matches(rule, request, env, hits):
    m = rule.get("match") or {}
    if m.get("expr"):
        return bool(cel.evaluate((m["expr"] or {}).get("expression", ""), env, _armor_fns(request, hits), default=False))
    rngs = (m.get("config") or {}).get("srcIpRanges") or []
    ip = env["origin"]["ip"]
    return any(r == "*" or (ip and _ip_in(ip, r)) for r in rngs)


def _rl_key(rl, request, env):
    kind = rl.get("enforceOnKey") or "ALL"
    if kind == "ALL":
        return "all"
    if kind == "IP":
        return "ip:" + env["origin"]["ip"]
    if kind == "XFF_IP":
        return "xff:" + (env["request"]["headers"].get("x-forwarded-for", "").split(",")[0].strip() or env["origin"]["ip"])
    if kind == "HTTP_HEADER":
        return "h:" + env["request"]["headers"].get(str(rl.get("enforceOnKeyName", "")).lower(), "")
    if kind == "HTTP_COOKIE":
        ck = env["request"]["headers"].get("cookie", "")
        mm = re.search(r"(?:^|;\s*)%s=([^;]*)" % re.escape(str(rl.get("enforceOnKeyName", ""))), ck)
        return "c:" + (mm.group(1) if mm else "")
    if kind == "HTTP_PATH":
        return "p:" + env["request"]["path"]
    if kind == "REGION_CODE":
        return "r:" + env["origin"]["region_code"]
    return kind.lower()


def _status_of(action):
    m = re.match(r"deny\((\d+)\)", action or "")
    return int(m.group(1)) if m else None


def evaluate_policy(policy, request, state=None, now=None, record=True):
    """First non-preview rule (lowest priority number) whose match is true decides. Returns the full trace."""
    now = time.time() if now is None else float(now)
    state = state if state is not None else {}
    rules = sorted(policy.get("rules") or [default_rule()], key=lambda r: int(r.get("priority", PRIORITY_MAX)))
    env = _armor_env(request, now)
    trace, previews, decided = [], [], None
    for r in rules:
        hits = []
        try:
            matched = _rule_matches(r, request, env, hits)
        except cel.CelError as e:
            trace.append({"priority": r.get("priority"), "matched": False, "error": str(e)})
            continue
        row = {"priority": r.get("priority"), "matched": matched, "preview": bool(r.get("preview"))}
        if hits:
            row["wafSignatures"] = sorted(set(hits))
        trace.append(row)
        if not matched:
            continue
        if r.get("preview"):
            previews.append({"priority": r.get("priority"), "action": r.get("action"), "wafSignatures": sorted(set(hits))})
            continue
        decided = (r, sorted(set(hits)))
        break
    if decided is None:   # a policy with no rules at all allows
        return {"decision": "ALLOW", "httpStatus": 200, "matchedRule": None, "previewMatches": previews, "trace": trace}
    r, hits = decided
    act = r.get("action", "allow")
    out = {"matchedRule": {"priority": r.get("priority"), "action": act, "description": r.get("description", "")}, "wafSignatures": hits,
           "previewMatches": previews, "trace": trace}
    if act in ("throttle", "rate_based_ban"):
        verdict = _rate_limit(r, request, env, state, now, record, policy.get("name", ""))
        out.update(verdict)
        out["decision"] = "DENY" if verdict["exceeded"] else "ALLOW"
        out["httpStatus"] = verdict["exceedStatus"] if verdict["exceeded"] else 200
    elif act == "allow":
        out.update(decision="ALLOW", httpStatus=200)
    elif act == "redirect":
        out.update(decision="REDIRECT", httpStatus=302, redirect=r.get("redirectOptions") or {})
    else:
        out.update(decision="DENY", httpStatus=_status_of(act) or 403)
    return out


def _rate_limit(rule, request, env, state, now, record, pname):
    rl = rule.get("rateLimitOptions") or {}
    th = rl["rateLimitThreshold"]
    key = "%s|%s|%s" % (pname, rule.get("priority"), _rl_key(rl, request, env))
    slot = state.setdefault(key, {"hits": [], "bannedUntil": 0})
    window = float(th["intervalSec"])
    slot["hits"] = [t for t in slot["hits"] if now - t < max(window, float((rl.get("banThreshold") or {}).get("intervalSec", 0) or 0))]
    exceed_action = rl.get("exceedAction") or "deny(429)"
    est = _status_of(exceed_action) or 302
    banned = rule.get("action") == "rate_based_ban" and now < slot.get("bannedUntil", 0)
    in_window = len([t for t in slot["hits"] if now - t < window]) + 1
    exceeded = banned or in_window > int(th["count"])
    ban_started = False
    if record:
        slot["hits"].append(now)
        if rule.get("action") == "rate_based_ban" and not banned:
            bt = rl.get("banThreshold") or {}
            over = len([t for t in slot["hits"] if now - t < float(bt.get("intervalSec", window))])
            if over > int(bt["count"]):
                slot["bannedUntil"] = now + float(rl.get("banDurationSec", 300))
                ban_started = True
    return {"exceeded": exceeded, "exceedStatus": est, "exceedAction": exceed_action, "rateLimitKey": key.split("|", 2)[2],
            "requestsInWindow": in_window, "banned": banned or ban_started, "conformAction": rl.get("conformAction", "allow")}


# ── Cloud Armor REST (compute v1) over the schema-driven compute store ────────────────────
_ARMOR_RE = re.compile(r"^/compute/(?:v1|beta)/projects/([^/]+)/global/securityPolicies(?:/([^/:?]+))?(?:/(addRule|patchRule|removeRule|getRule|evaluate))?$")


def _gx():
    try:
        from core import gcp_wire_ext as g
    except ImportError:  # pragma: no cover
        import gcp_wire_ext as g  # type: ignore
    return g


def _armor_key(project, name=""):
    return "/compute/v1/projects/%s/global/securityPolicies%s" % (project, "/" + name if name else "")


def _armor(router, bag, method, path, query, data):
    m = _ARMOR_RE.match(path)
    if not m:
        return None
    project, name, verb = m.groups()
    g = _gx()
    s = g._st(bag)
    res = s["res"]
    q = {k: (v[0] if isinstance(v, list) else v) for k, v in (query or {}).items()}
    if name == "listPreconfiguredExpressionSets" and method == "GET":
        return _resp(200, preconfigured_expression_sets())
    if name is None:
        if method == "POST":
            return _armor_insert(g, s, project, data)
        return None
    key = _armor_key(project, name)
    pol = res.get(key)
    if verb is None:
        return None     # get/list/delete/patch/setLabels stay with the schema-driven store
    if pol is None:
        return g._error(404, "NOT_FOUND", "The resource 'projects/%s/global/securityPolicies/%s' was not found" % (project, name))
    pol.setdefault("rules", [default_rule()])
    try:
        if verb == "evaluate" and method == "POST":
            req = data.get("request") or data
            out = evaluate_policy(pol, req, _state(bag)["rl"], data.get("now"), data.get("record", True))
            out["policy"] = name
            out["note"] = "Vyomi extension: evaluates the stored policy against a sample request (not a Google API)."
            return _resp(200, out)
        if verb == "getRule":
            pr = _prio_q(q)
            r = next((x for x in pol["rules"] if x["priority"] == pr), None)
            if r is None:
                raise _Err(404, "NOT_FOUND", "Rule with priority %s was not found in security policy %s" % (pr, name))
            return _resp(200, r)
        if method != "POST":
            return None
        if verb == "addRule":
            rule = dict(data)
            rule.setdefault("preview", False)
            rule.setdefault("kind", "compute#securityPolicyRule")
            validate_rule(rule)
            if any(x["priority"] == rule["priority"] for x in pol["rules"]):
                raise _Err(400, "INVALID_ARGUMENT", "Invalid value for field 'resource.priority': '%s'. A rule with this priority already exists." % rule["priority"])
            pol["rules"].append(rule)
        elif verb == "patchRule":
            pr = _prio_q(q)
            r = next((x for x in pol["rules"] if x["priority"] == pr), None)
            if r is None:
                raise _Err(404, "NOT_FOUND", "Rule with priority %s was not found in security policy %s" % (pr, name))
            validate_rule(data, partial=True)
            merged = dict(r, **{k: v for k, v in data.items() if k != "priority"})
            validate_rule(merged)
            r.clear()
            r.update(merged)
        elif verb == "removeRule":
            pr = _prio_q(q)
            if pr == PRIORITY_MAX:
                raise _Err(400, "INVALID_ARGUMENT", "The default rule (priority %d) cannot be removed." % PRIORITY_MAX)
            keep = [x for x in pol["rules"] if x["priority"] != pr]
            if len(keep) == len(pol["rules"]):
                raise _Err(404, "NOT_FOUND", "Rule with priority %s was not found in security policy %s" % (pr, name))
            pol["rules"] = keep
    except _Err as e:
        return g._error(e.status, e.code, e.msg)
    pol["rules"].sort(key=lambda x: x["priority"])
    pol["fingerprint"] = hashlib.sha1(json.dumps(pol["rules"], sort_keys=True).encode()).hexdigest()[:12]
    return _resp(200, g._op(s, "compute.securityPolicies." + verb, key, pol, "update", "compute.securityPolicies." + verb, "op"))


def _prio_q(q):
    try:
        return int(q.get("priority"))
    except (TypeError, ValueError):
        raise _Err(400, "INVALID_ARGUMENT", "Required field 'priority' query parameter is missing or not an integer.")


def _armor_insert(g, s, project, data):
    name = data.get("name") or ""
    if not re.match(r"^[a-z]([-a-z0-9]{0,61}[a-z0-9])?$", name):
        return g._error(400, "INVALID_ARGUMENT", "Invalid value for field 'resource.name': '%s'. Must be a match of regex '[a-z]([-a-z0-9]*[a-z0-9])?'" % name)
    key = _armor_key(project, name)
    if key in s["res"]:
        return g._error(409, "ALREADY_EXISTS", "The resource 'projects/%s/global/securityPolicies/%s' already exists" % (project, name))
    rules = [dict(r, kind="compute#securityPolicyRule", preview=bool(r.get("preview"))) for r in data.get("rules") or []]
    try:
        seen = set()
        for r in rules:
            validate_rule(r)
            if r["priority"] in seen:
                raise _Err(400, "INVALID_ARGUMENT", "Duplicate rule priority %s." % r["priority"])
            seen.add(r["priority"])
    except _Err as e:
        return g._error(e.status, e.code, e.msg)
    if PRIORITY_MAX not in {r["priority"] for r in rules}:
        rules.append(default_rule())
    rules.sort(key=lambda r: r["priority"])
    s["seq"] += 1
    pol = {k: v for k, v in data.items() if k != "rules"}
    pol.update({"kind": "compute#securityPolicy", "id": str(4100000000000000000 + s["seq"]), "name": name, "creationTimestamp": _NOW(),
                "selfLink": "https://www.googleapis.com" + key, "type": data.get("type", "CLOUD_ARMOR"), "rules": rules,
                "fingerprint": hashlib.sha1(json.dumps(rules, sort_keys=True).encode()).hexdigest()[:12]})
    s["res"][key] = pol
    return _resp(200, g._op(s, "compute.securityPolicies.insert", key, pol, "create", "compute.securityPolicies.insert", "op"))


# ═════════════════════════════════════════════════════════════════════════════════════════
# Access Context Manager + VPC Service Controls
# ═════════════════════════════════════════════════════════════════════════════════════════
def _pnum(x):
    """projects/{id|number} (or bare) -> 12-digit project number string (the form perimeters store)."""
    s = str(x or "").replace("projects/", "")
    try:   # the GCP space's own project: id, real number (Resource Manager) and the legacy pseudo-numbers are ONE project
        from core import gcp_project as _gp
        n = _gp.number_of(s)
        if n:
            return n
    except Exception:
        pass
    if s.isdigit():
        return s
    try:
        from core.gcp_run_core import project_number
    except ImportError:  # pragma: no cover
        try:
            from gcp_run_core import project_number  # type: ignore
        except ImportError:
            return s
    return project_number(s)


def _own_project_form(r):
    try:
        from core import gcp_project as _gp
        return bool(_gp.number_of(r))
    except Exception:
        return False


def eval_access_level(level, ctx, levels, _seen=None):
    """Basic (conditions + combiningFunction) and custom (CEL) access levels. ctx: identity, ip, regionCode, device."""
    _seen = (_seen or set()) | {level.get("name")}
    if level.get("custom"):
        env = {"origin": {"ip": ctx.get("ip", ""), "region_code": ctx.get("regionCode", "")},
               "request": {"auth": {"principal": ctx.get("identity", "")}}, "device": ctx.get("device") or {}}
        return bool(cel.evaluate(((level["custom"] or {}).get("expr") or {}).get("expression", "false"), env, {"inIpRange": lambda a, b: _ip_in(str(a), str(b))}, default=False))
    basic = level.get("basic") or {}
    conds = basic.get("conditions") or []
    if not conds:
        return False
    results = [_eval_condition(c, ctx, levels, _seen) for c in conds]
    return any(results) if basic.get("combiningFunction") == "OR" else all(results)


def _eval_condition(c, ctx, levels, seen):
    ok = True
    if c.get("ipSubnetworks"):
        ok = ok and any(_ip_in(ctx.get("ip", ""), r) for r in c["ipSubnetworks"]) if ctx.get("ip") else False
    if c.get("members"):
        ok = ok and ctx.get("identity", "") in c["members"]
    if c.get("regions"):
        ok = ok and str(ctx.get("regionCode", "")).upper() in {str(r).upper() for r in c["regions"]}
    if c.get("devicePolicy"):
        ok = ok and bool((ctx.get("device") or {}).get("compliant"))
    for req in c.get("requiredAccessLevels") or []:
        lv = levels.get(req)
        ok = ok and lv is not None and req not in seen and eval_access_level(lv, ctx, levels, seen)
    return (not ok) if c.get("negate") else ok


def _identity_ok(frm, identity):
    ids, typ = frm.get("identities") or [], frm.get("identityType") or "IDENTITY_TYPE_UNSPECIFIED"
    if not ids and typ in ("IDENTITY_TYPE_UNSPECIFIED", "ANY_IDENTITY"):
        return True
    if typ == "ANY_USER_ACCOUNT" and identity.startswith("user:"):
        return True
    if typ == "ANY_SERVICE_ACCOUNT" and identity.startswith("serviceAccount:"):
        return True
    return identity in ids


def _op_ok(ops, call):
    if not ops:
        return True
    svc, meth, perm = call.get("service", ""), call.get("method", ""), call.get("permission", "")
    for op in ops:
        if op.get("serviceName") not in ("*", svc):
            continue
        sel = op.get("methodSelectors") or []
        if not sel or any(x.get("method") in ("*", meth, "google." + meth) or (x.get("permission") and x.get("permission") == perm) for x in sel):
            return True
    return False


def _res_ok(resources, target):
    return not resources or "*" in resources or any(_pnum(r) == target for r in resources if str(r).startswith("projects/"))


def _ingress_matches(rule, call, tgt, src, satisfied):
    frm, to = rule.get("ingressFrom") or {}, rule.get("ingressTo") or {}
    if not _identity_ok(frm, call.get("identity", "")):
        return False
    srcs = frm.get("sources") or []
    if srcs:
        def one(s):
            if "accessLevel" in s:
                return s["accessLevel"] == "*" or s["accessLevel"] in satisfied
            r = s.get("resource", "")
            return (src and r.startswith("projects/") and _pnum(r) == src) or bool(call.get("network") and r == call.get("network"))
        if not any(one(s) for s in srcs):
            return False
    return _op_ok(to.get("operations"), call) and _res_ok(to.get("resources"), tgt)


def _egress_matches(rule, call, tgt, src, satisfied):
    frm, to = rule.get("egressFrom") or {}, rule.get("egressTo") or {}
    if not _identity_ok(frm, call.get("identity", "")):
        return False
    if frm.get("sourceRestriction") == "SOURCE_RESTRICTION_ENABLED" and frm.get("sources"):
        if not any(("accessLevel" in s and (s["accessLevel"] == "*" or s["accessLevel"] in satisfied)) or
                   (s.get("resource", "").startswith("projects/") and _pnum(s["resource"]) == src) for s in frm["sources"]):
            return False
    return _op_ok(to.get("operations"), call) and _res_ok(to.get("resources"), tgt)


def _uid(call, perim, reason):
    return hashlib.sha1(("%s|%s|%s|%s" % (call.get("identity"), call.get("service"), perim, reason)).encode()).hexdigest()[:20]


def decide_vpcsc(perimeters, levels, call, dry_run=False):
    """Evaluate one call against `perimeters` ([{name, perimeterType, cfg}] where cfg is status or spec). Returns a list of violations."""
    tgt, src = _pnum(call.get("targetProject")), (_pnum(call["sourceProject"]) if call.get("sourceProject") else "")
    svc = call.get("service", "")
    ctx = {"identity": call.get("identity", ""), "ip": call.get("ip", ""), "regionCode": call.get("regionCode", ""), "device": call.get("device")}
    satisfied = set(call.get("accessLevels") or []) | {n for n, lv in levels.items() if eval_access_level(lv, ctx, levels)}
    regular = [p for p in perimeters if p["perimeterType"] != "PERIMETER_TYPE_BRIDGE"]
    bridges = [p for p in perimeters if p["perimeterType"] == "PERIMETER_TYPE_BRIDGE"]
    bridged = bool(src) and any(src in {_pnum(r) for r in b["cfg"].get("resources", [])} and tgt in {_pnum(r) for r in b["cfg"].get("resources", [])} for b in bridges)
    viol = []

    def restricted(p):
        return svc in (p["cfg"].get("restrictedServices") or [])

    def add(p, direction, reason):
        viol.append({"type": "VPC_SERVICE_CONTROLS", "reason": reason, "direction": direction, "perimeter": p["name"], "service": svc,
                     "method": call.get("method", ""), "dryRun": dry_run, "vpcServiceControlsUniqueIdentifier": _uid(call, p["name"], reason)})

    def members(p):
        return {_pnum(r) for r in p["cfg"].get("resources", [])}
    # ingress side: perimeters protecting the target project
    for p in regular:
        if tgt not in members(p) or not restricted(p):
            continue
        cfg = p["cfg"]
        vas = cfg.get("vpcAccessibleServices") or {}
        net_in = bool(call.get("network")) and src in members(p)
        if net_in and vas.get("enableRestriction") and svc not in (vas.get("allowedServices") or []) and "RESTRICTED-SERVICES" not in (vas.get("allowedServices") or []):
            add(p, "INGRESS", "SERVICE_NOT_ALLOWED_FROM_VPC")
            continue
        if src and src in members(p):
            continue
        if bridged:
            continue
        pl = {n: levels[n] for n in (cfg.get("accessLevels") or []) if n in levels}
        if any(n in satisfied for n in pl) or any(_ingress_matches(r, call, tgt, src, satisfied) for r in cfg.get("ingressPolicies") or []):
            continue
        if src:
            add(p, "INGRESS", "RESOURCES_NOT_IN_SAME_SERVICE_PERIMETER")
        elif call.get("network"):
            add(p, "INGRESS", "NETWORK_NOT_IN_SAME_SERVICE_PERIMETER")
        else:
            add(p, "INGRESS", "NO_MATCHING_ACCESS_LEVEL")
    # egress side: perimeters containing the caller's project
    if src:
        for p in regular:
            if src not in members(p) or tgt in members(p) or not restricted(p) or bridged:
                continue
            if not any(_egress_matches(r, call, tgt, src, satisfied) for r in p["cfg"].get("egressPolicies") or []):
                add(p, "EGRESS", "RESOURCES_NOT_IN_SAME_SERVICE_PERIMETER")
    return viol


def _perimeter_views(perims):
    """(enforced view from `status`, dry-run view from `spec` when useExplicitDryRunSpec else `status`)."""
    enforced, dry = [], []
    for p in perims:
        typ = p.get("perimeterType", "PERIMETER_TYPE_REGULAR")
        if p.get("status"):
            enforced.append({"name": p["name"], "perimeterType": typ, "cfg": p["status"]})
        if p.get("useExplicitDryRunSpec"):
            if p.get("spec"):
                dry.append({"name": p["name"], "perimeterType": typ, "cfg": p["spec"]})
        elif p.get("status"):
            dry.append({"name": p["name"], "perimeterType": typ, "cfg": p["status"]})
    return enforced, dry


def evaluate_access(policy_id, st, call):
    perims = [p for n, p in sorted(st["acm_perimeters"].items()) if n.startswith("accessPolicies/%s/" % policy_id)]
    levels = {n: lv for n, lv in st["acm_levels"].items() if n.startswith("accessPolicies/%s/" % policy_id)}
    enf_v, dry_v = _perimeter_views(perims)
    enforced = decide_vpcsc(enf_v, levels, call)
    dry = decide_vpcsc(dry_v, levels, call, dry_run=True)
    ctx = {"identity": call.get("identity", ""), "ip": call.get("ip", ""), "regionCode": call.get("regionCode", ""), "device": call.get("device")}
    out = {"allowed": not enforced, "violations": enforced, "dryRunViolations": dry, "dryRunAllowed": not dry,
           "accessLevelsSatisfied": sorted(n for n, lv in levels.items() if eval_access_level(lv, ctx, levels)),
           "perimetersEvaluated": [p["name"] for p in enf_v]}
    if enforced:
        uid = enforced[0]["vpcServiceControlsUniqueIdentifier"]
        out["httpStatus"] = 403
        out["error"] = {"code": 403, "status": "PERMISSION_DENIED",
                        "message": "Request is prohibited by organization's policy. vpcServiceControlsUniqueIdentifier: %s" % uid,
                        "details": [{"@type": "type.googleapis.com/google.rpc.PreconditionFailure",
                                     "violations": [{"type": "VPC_SERVICE_CONTROLS", "subject": "%s:%s" % (v["reason"], uid)} for v in enforced]}]}
    else:
        out["httpStatus"] = 200
    return out


def _validate_perimeter(st, policy_id, body):
    typ = body.get("perimeterType") or "PERIMETER_TYPE_REGULAR"
    if typ not in ("PERIMETER_TYPE_REGULAR", "PERIMETER_TYPE_BRIDGE"):
        raise _Err(400, "INVALID_ARGUMENT", "Invalid perimeterType '%s'." % typ)
    for label in ("status", "spec"):
        cfg = body.get(label)
        if not cfg:
            continue
        for r in cfg.get("resources") or []:
            if not re.match(r"^projects/\d+$", r) and not _own_project_form(r):   # the space's own project may also be written as projects/{project_id}
                raise _Err(400, "INVALID_ARGUMENT", "%s.resources: '%s' must be projects/{project_number}." % (label, r))
        for svc in cfg.get("restrictedServices") or []:
            if not re.match(r"^[a-z0-9-]+\.googleapis\.com$", svc):
                raise _Err(400, "INVALID_ARGUMENT", "%s.restrictedServices: '%s' is not a Google API service name." % (label, svc))
        if typ == "PERIMETER_TYPE_BRIDGE" and (cfg.get("restrictedServices") or cfg.get("ingressPolicies") or cfg.get("egressPolicies") or cfg.get("accessLevels")):
            raise _Err(400, "INVALID_ARGUMENT", "A bridge perimeter cannot define restrictedServices, accessLevels or ingress/egress policies.")
        for lvl in cfg.get("accessLevels") or []:
            if lvl not in st["acm_levels"]:
                raise _Err(400, "INVALID_ARGUMENT", "%s.accessLevels: access level '%s' does not exist." % (label, lvl))
        for r in (cfg.get("ingressPolicies") or []) + (cfg.get("egressPolicies") or []):
            if not (r.get("ingressFrom") or r.get("egressFrom")) or not (r.get("ingressTo") or r.get("egressTo")):
                raise _Err(400, "INVALID_ARGUMENT", "An ingress/egress rule needs both a from and a to block.")
    if typ == "PERIMETER_TYPE_REGULAR":   # a project belongs to at most one regular perimeter per policy
        mine = {_pnum(r) for r in (body.get("status") or {}).get("resources", [])}
        for n, p in st["acm_perimeters"].items():
            if n.startswith("accessPolicies/%s/" % policy_id) and n != body.get("name") and p.get("perimeterType", "PERIMETER_TYPE_REGULAR") == "PERIMETER_TYPE_REGULAR":
                clash = mine & {_pnum(r) for r in (p.get("status") or {}).get("resources", [])}
                if clash:
                    raise _Err(400, "INVALID_ARGUMENT", "Project(s) %s already belong to regular perimeter %s." % (", ".join(sorted("projects/" + c for c in clash)), n))
    return typ


def _validate_level(body):
    if bool(body.get("basic")) == bool(body.get("custom")):
        raise _Err(400, "INVALID_ARGUMENT", "An access level needs exactly one of 'basic' or 'custom'.")
    if body.get("custom"):
        try:
            cel.compile_expr(((body["custom"] or {}).get("expr") or {}).get("expression", ""))
        except cel.CelError as e:
            raise _Err(400, "INVALID_ARGUMENT", "custom.expr: %s" % e)
    for c in (body.get("basic") or {}).get("conditions") or []:
        for r in c.get("ipSubnetworks") or []:
            try:
                ipaddress.ip_network(r, strict=False)
            except ValueError:
                raise _Err(400, "INVALID_ARGUMENT", "Invalid ipSubnetworks entry '%s'." % r)
        for m in c.get("members") or []:
            if not re.match(r"^(user|serviceAccount):.+", m):
                raise _Err(400, "INVALID_ARGUMENT", "members entry '%s' must be user:... or serviceAccount:..." % m)
        if not any(c.get(k) for k in ("ipSubnetworks", "members", "regions", "devicePolicy", "requiredAccessLevels")):
            raise _Err(400, "INVALID_ARGUMENT", "A condition needs at least one attribute.")


_ACM_RE = re.compile(r"^/v1/(accessPolicies)(?:/([^/:]+))?(?:/(accessLevels|servicePerimeters)(?:/([^/:]+))?)?(?::(\w+))?$")
_ACM_COLL = re.compile(r"^/v1/accessPolicies/([^/:]+)/(accessLevels|servicePerimeters):(commit|replaceAll)$")


def _lro(st, name, body, typ):
    st["seq"] += 1
    oid = "operations/accessPolicies/%d" % (st["seq"])
    op = {"name": oid, "metadata": {"@type": "type.googleapis.com/google.identity.accesscontextmanager.v1.AccessContextManagerOperationMetadata"},
          "done": True, "response": dict(body, **{"@type": "type.googleapis.com/google.identity.accesscontextmanager.v1." + typ})}
    st["ops"][oid] = op
    return op


def _acm(bag, method, path, query, data):
    mc = _ACM_COLL.match(path)
    if mc:
        return _acm_collection_verb(bag, method, mc, data)
    me = re.match(r"^/v1/accessPolicies/([^/:]+):evaluateAccess$", path)
    if me:
        st = _state(bag)
        if method != "POST":
            return _error(405, "UNIMPLEMENTED", "POST only")
        if me.group(1) not in st["acm_policies"] and me.group(1) != "-":
            return _error(404, "NOT_FOUND", "Access policy accessPolicies/%s not found." % me.group(1))
        call = data.get("call") or data
        if not call.get("service") or not call.get("targetProject"):
            return _error(400, "INVALID_ARGUMENT", "call.service and call.targetProject are required.")
        out = evaluate_access(me.group(1), st, call)
        out["note"] = "Vyomi extension: evaluates stored perimeters for a sample call (not a Google API)."
        return _resp(200, out)
    m = _ACM_RE.match(path)
    if not m:
        return None
    st = _state(bag)
    top, pid, sub, sid, verb = m.groups()
    q = {k: (v[0] if isinstance(v, list) else v) for k, v in (query or {}).items()}
    try:
        if sub is None:
            return _acm_policy(st, method, pid, verb, q, data)
        if pid not in st["acm_policies"]:
            raise _Err(404, "NOT_FOUND", "Access policy accessPolicies/%s not found." % pid)
        if verb:
            return None
        return _acm_child(st, method, pid, sub, sid, q, data)
    except _Err as e:
        return _error(e.status, e.code, e.msg)


def _acm_policy(st, method, pid, verb, q, data):
    coll = st["acm_policies"]
    if pid is None:
        if method == "GET":
            parent = q.get("parent", "")
            rows = [p for p in coll.values() if not parent or p["parent"] == parent]
            return _resp(200, {"accessPolicies": rows})
        if method == "POST":
            if not re.match(r"^organizations/\d+$", data.get("parent", "")) or not data.get("title"):
                raise _Err(400, "INVALID_ARGUMENT", "parent (organizations/{id}) and title are required.")
            if any(p["parent"] == data["parent"] and not data.get("scopes") and not p.get("scopes") for p in coll.values()):
                raise _Err(409, "ALREADY_EXISTS", "An organization-level access policy already exists for %s." % data["parent"])
            st["seq"] += 1
            nid = str(100000000 + st["seq"] * 7919)
            pol = {"name": "accessPolicies/" + nid, "parent": data["parent"], "title": data["title"], "scopes": data.get("scopes") or [],
                   "createTime": _NOW(), "updateTime": _NOW(), "etag": "W/\"%s\"" % hashlib.md5(nid.encode()).hexdigest()[:8]}
            coll[nid] = pol
            return _resp(200, _lro(st, pol["name"], pol, "AccessPolicy"))
        return None
    pol = coll.get(pid)
    if pol is None:
        raise _Err(404, "NOT_FOUND", "Access policy accessPolicies/%s not found." % pid)
    if method == "GET":
        return _resp(200, pol)
    if method == "PATCH":
        if "title" in data:
            pol["title"] = data["title"]
        pol["updateTime"] = _NOW()
        return _resp(200, _lro(st, pol["name"], pol, "AccessPolicy"))
    if method == "DELETE":
        coll.pop(pid)
        for store in ("acm_levels", "acm_perimeters"):
            for k in [k for k in st[store] if k.startswith("accessPolicies/%s/" % pid)]:
                del st[store][k]
        return _resp(200, {"name": "operations/accessPolicies/del-%s" % pid, "done": True, "response": {"@type": "type.googleapis.com/google.protobuf.Empty"}})
    return None


def _acm_child(st, method, pid, sub, sid, q, data):
    store = st["acm_levels" if sub == "accessLevels" else "acm_perimeters"]
    typ = "AccessLevel" if sub == "accessLevels" else "ServicePerimeter"
    if sid is None:
        prefix = "accessPolicies/%s/%s/" % (pid, sub)
        if method == "GET":
            rows = [v for k, v in sorted(store.items()) if k.startswith(prefix)]
            return _resp(200, {("accessLevels" if sub == "accessLevels" else "servicePerimeters"): rows})
        if method == "POST":
            name = data.get("name", "")
            if not name.startswith(prefix) or "/" in name[len(prefix):] or not name[len(prefix):]:
                raise _Err(400, "INVALID_ARGUMENT", "name must be %s{id}." % prefix)
            if not re.match(r"^[A-Za-z][A-Za-z0-9_]{0,49}$", name[len(prefix):]):
                raise _Err(400, "INVALID_ARGUMENT", "Invalid resource id '%s' (letters, digits, underscore; start with a letter)." % name[len(prefix):])
            if name in store:
                raise _Err(409, "ALREADY_EXISTS", "%s already exists." % name)
            obj = dict(data)
            obj["createTime"] = obj["updateTime"] = _NOW()
            if sub == "accessLevels":
                _validate_level(obj)
            else:
                obj["perimeterType"] = _validate_perimeter(st, pid, obj)
                obj.setdefault("useExplicitDryRunSpec", False)
            store[name] = obj
            return _resp(200, _lro(st, name, obj, typ))
        return None
    name = "accessPolicies/%s/%s/%s" % (pid, sub, sid)
    obj = store.get(name)
    if obj is None:
        raise _Err(404, "NOT_FOUND", "%s %s not found." % (typ, name))
    if method == "GET":
        return _resp(200, obj)
    if method == "PATCH":
        mask = [x for x in (q.get("updateMask") or "").split(",") if x]
        new = dict(obj)
        for k, v in data.items():
            if k in ("name", "createTime"):
                continue
            if not mask or k in {m.split(".")[0] for m in mask}:
                new[k] = v
        if sub == "accessLevels":
            _validate_level(new)
        else:
            new["perimeterType"] = _validate_perimeter(st, pid, new)
        new["updateTime"] = _NOW()
        store[name] = new
        return _resp(200, _lro(st, name, new, typ))
    if method == "DELETE":
        if sub == "accessLevels":
            for pn, p in st["acm_perimeters"].items():
                if any(name in (p.get(c) or {}).get("accessLevels", []) for c in ("status", "spec")):
                    raise _Err(400, "FAILED_PRECONDITION", "Access level %s is used by perimeter %s." % (name, pn))
            for ln, lv in st["acm_levels"].items():
                if any(name in c.get("requiredAccessLevels", []) for c in (lv.get("basic") or {}).get("conditions", [])):
                    raise _Err(400, "FAILED_PRECONDITION", "Access level %s is required by %s." % (name, ln))
        del store[name]
        return _resp(200, {"name": "operations/accessPolicies/del-%d" % st["seq"], "done": True, "response": {"@type": "type.googleapis.com/google.protobuf.Empty"}})
    return None


def _acm_collection_verb(bag, method, m, data):
    st = _state(bag)
    pid, sub, verb = m.groups()
    if pid not in st["acm_policies"]:
        return _error(404, "NOT_FOUND", "Access policy accessPolicies/%s not found." % pid)
    if method != "POST":
        return _error(405, "UNIMPLEMENTED", "POST only")
    if sub == "servicePerimeters" and verb == "commit":   # dry-run spec -> enforced status
        n = 0
        for name, p in st["acm_perimeters"].items():
            if name.startswith("accessPolicies/%s/" % pid) and p.get("useExplicitDryRunSpec"):
                p["status"], p["spec"], p["useExplicitDryRunSpec"] = p.get("spec") or {}, None, False
                p["updateTime"] = _NOW()
                n += 1
        out = _lro(st, "accessPolicies/%s" % pid, {"servicePerimeters": [p for k, p in sorted(st["acm_perimeters"].items()) if k.startswith("accessPolicies/%s/" % pid)]}, "CommitServicePerimetersResponse")
        return _resp(200, out)
    return _error(501, "UNIMPLEMENTED", "%s:%s is not simulated." % (sub, verb))


# ═════════════════════════════════════════════════════════════════════════════════════════
# Identity-Aware Proxy
# ═════════════════════════════════════════════════════════════════════════════════════════
_IAP_ROLE = "roles/iap.httpsResourceAccessor"
_IAP_ROLES = {_IAP_ROLE, "roles/owner"}   # roles/owner kept for parity with gcp_iam_core's existing checkAccess


def _b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _iap_key(st):
    """ES256 keypair when `cryptography` exists (what IAP really signs with), else an HS256 secret (clearly flagged in the header)."""
    k = st.setdefault("iap_key", {})
    if k:
        return k
    seed = "vyomi-iap-%d" % int(time.time() * 1000)
    try:
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives import serialization
        priv = ec.generate_private_key(ec.SECP256R1())
        k.update(alg="ES256", kid=hashlib.sha1(seed.encode()).hexdigest()[:16],
                 pem=priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode())
    except Exception:
        k.update(alg="HS256", kid=hashlib.sha1(seed.encode()).hexdigest()[:16], secret=hashlib.sha256(seed.encode()).hexdigest())
    return k


def sign_jwt(st, claims):
    k = _iap_key(st)
    head = {"alg": k["alg"], "typ": "JWT", "kid": k["kid"]}
    signing = _b64(json.dumps(head, separators=(",", ":")).encode()) + "." + _b64(json.dumps(claims, separators=(",", ":")).encode())
    if k["alg"] == "ES256":
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
        from cryptography.hazmat.primitives import hashes, serialization
        priv = serialization.load_pem_private_key(k["pem"].encode(), None)
        r, s = decode_dss_signature(priv.sign(signing.encode(), ec.ECDSA(hashes.SHA256())))
        sig = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    else:
        sig = hmac.new(k["secret"].encode(), signing.encode(), hashlib.sha256).digest()
    return signing + "." + _b64(sig)


def verify_jwt(st, token):
    """Round-trip check used by tests and the verify endpoint; returns claims or raises ValueError."""
    k = _iap_key(st)
    h, p, s = token.split(".")
    pad = lambda x: x + "=" * (-len(x) % 4)
    if k["alg"] == "ES256":
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
        from cryptography.hazmat.primitives import hashes, serialization
        raw = base64.urlsafe_b64decode(pad(s))
        pub = serialization.load_pem_private_key(k["pem"].encode(), None).public_key()
        try:
            pub.verify(encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")), (h + "." + p).encode(), ec.ECDSA(hashes.SHA256()))
        except Exception:
            raise ValueError("bad signature")
    elif not hmac.compare_digest(_b64(hmac.new(k["secret"].encode(), (h + "." + p).encode(), hashlib.sha256).digest()), s):
        raise ValueError("bad signature")
    claims = json.loads(base64.urlsafe_b64decode(pad(p)))
    if claims.get("exp", 0) < time.time():
        raise ValueError("expired")
    return claims


def _jwks(st):
    k = _iap_key(st)
    if k["alg"] != "ES256":
        return {"keys": [], "note": "HS256 fallback (no cryptography module): the key is symmetric and not published."}
    from cryptography.hazmat.primitives import serialization
    nums = serialization.load_pem_private_key(k["pem"].encode(), None).public_key().public_numbers()
    return {"keys": [{"kty": "EC", "crv": "P-256", "alg": "ES256", "use": "sig", "kid": k["kid"],
                      "x": _b64(nums.x.to_bytes(32, "big")), "y": _b64(nums.y.to_bytes(32, "big"))}]}


def _iap_settings_default(name):
    return {"name": name, "accessSettings": {"corsSettings": {"allowHttpOptions": False}, "reauthSettings": {"method": "LOGIN", "maxAge": "3600s", "policyType": "MINIMUM"},
                                            "allowedDomainsSettings": {"enable": False, "domains": []}, "oauthSettings": {}, "gcipSettings": {}},
            "applicationSettings": {"csmSettings": {}, "accessDeniedPageSettings": {}, "cookieDomain": "", "attributePropagationSettings": {"enable": False, "outputCredentials": [], "expression": ""}}}


def _merge_mask(base, patch, mask):
    paths = [x for x in (mask or "").split(",") if x]
    if not paths:
        for k, v in patch.items():
            if k != "name":
                base[k] = _deep(base.get(k), v)
        return base
    for p in paths:
        cur_b, cur_p, parts = base, patch, p.split(".")
        for seg in parts[:-1]:
            cur_b = cur_b.setdefault(seg, {})
            cur_p = (cur_p or {}).get(seg, {})
        if isinstance(cur_p, dict) and parts[-1] in cur_p:
            cur_b[parts[-1]] = cur_p[parts[-1]]
    return base


def _deep(a, b):
    if isinstance(a, dict) and isinstance(b, dict):
        out = dict(a)
        for k, v in b.items():
            out[k] = _deep(a.get(k), v)
        return out
    return b


def _iap_ancestors(resource):
    parts = resource.split("/")
    out = []
    for i in range(len(parts), 2, -1):
        out.append("/".join(parts[:i]))
    return out   # most specific first; ends at projects/p/iap_web


def _member_matches(member, identity, groups):
    ident = identity if ":" in identity else "user:" + identity
    email = ident.split(":", 1)[1]
    if member in (ident, "allAuthenticatedUsers") or member == "allUsers":
        return True
    if member.startswith("domain:") and email.endswith("@" + member[7:]):
        return True
    return member.startswith("group:") and member in {g if g.startswith("group:") else "group:" + g for g in groups}


def evaluate_iap(st, iam_policies, iap_resources, resource, req):
    """IAP's per-request decision. iam_policies: {resource: policy}; iap_resources: gcp_iam_core's IAP toggles."""
    identity = req.get("identity", "")
    if not identity:
        return {"allowed": False, "decision": "DENY", "httpStatus": 401, "reason": "No authenticated identity (IAP redirects to Google sign-in)."}
    anc = _iap_ancestors(resource)
    toggle = next((iap_resources[a] for a in anc if a in iap_resources), None)
    if toggle is None or not toggle.get("enabled", True):
        return {"allowed": True, "decision": "NOT_PROTECTED", "httpStatus": 200, "reason": "IAP is not enabled for this resource."}
    settings = st.setdefault("iap_settings", {}).get(resource) or next((st["iap_settings"][a] for a in anc if a in st["iap_settings"]), None) or _iap_settings_default(resource)
    ads = (settings.get("accessSettings") or {}).get("allowedDomainsSettings") or {}
    email = identity.split(":", 1)[-1]
    if ads.get("enable") and email.split("@")[-1].lower() not in [d.lower() for d in ads.get("domains") or []]:
        return {"allowed": False, "decision": "DENY", "httpStatus": 403, "reason": "Identity domain is not in allowedDomainsSettings."}
    # access levels the caller satisfies (every Access Context Manager level this simulator holds)
    ctx = {"identity": identity if ":" in identity else "user:" + identity, "ip": req.get("ip", ""), "regionCode": req.get("regionCode", ""), "device": req.get("device")}
    levels = {n: lv for n, lv in st["acm_levels"].items()}
    satisfied = list(req["accessLevels"]) if "accessLevels" in req else sorted(n for n, lv in levels.items() if eval_access_level(lv, ctx, levels))
    rq = req.get("request") or {}
    env = {"request": {"time": rq.get("time", _NOW()), "path": rq.get("path", "/"), "host": rq.get("host", ""), "auth": {"access_levels": satisfied, "claims": req.get("claims") or {}}},
           "origin": {"ip": ctx["ip"]}}
    for a in anc:
        pol = iam_policies.get(a) or {}
        for b in pol.get("bindings", []):
            if b.get("role") not in _IAP_ROLES or not any(_member_matches(m, identity, req.get("groups") or []) for m in b.get("members", [])):
                continue
            cond = (b.get("condition") or {}).get("expression")
            if cond:
                try:
                    if not cel.evaluate(cond, env, default=False):
                        continue
                except cel.CelError:
                    continue
            return {"allowed": True, "decision": "ALLOW", "httpStatus": 200, "matchedBinding": {"resource": a, "role": b["role"], "condition": b.get("condition")},
                    "accessLevelsSatisfied": satisfied, "reason": "Member holds %s on %s." % (b["role"], a), "settingsName": settings.get("name")}
    return {"allowed": False, "decision": "DENY", "httpStatus": 403, "accessLevelsSatisfied": satisfied,
            "reason": "You don't have access: no %s binding (with a satisfied condition) for this identity on %s or its parents." % (_IAP_ROLE, resource)}


def iap_headers(st, project, resource, identity, satisfied, aud=None, now=None):
    now = int(now or time.time())
    email = identity.split(":", 1)[-1]
    num = _pnum(project)
    sub_id = hashlib.sha256(email.encode()).hexdigest()[:21]
    claims = {"iss": "https://cloud.google.com/iap", "aud": aud or "/projects/%s/apps/%s" % (num, project), "sub": "accounts.google.com:" + sub_id,
              "email": email, "iat": now, "exp": now + 600, "hd": email.split("@")[-1],
              "google": {"access_levels": list(satisfied)}}
    return {"x-goog-iap-jwt-assertion": sign_jwt(st, claims), "x-goog-authenticated-user-email": "accounts.google.com:" + email,
            "x-goog-authenticated-user-id": "accounts.google.com:" + sub_id}


_IAP_RES = re.compile(r"^/v1/(projects/([^/]+)/iap_web(?:/[^:]+)?):(iapSettings|evaluate)$")
_BRAND = re.compile(r"^/v1/projects/([^/]+)/brands(?:/([^/:]+))?(?:/identityAwareProxyClients(?:/([^/:]+))?)?(?::(resetSecret))?$")


def _iap(router, bag, method, path, query, data):
    q = {k: (v[0] if isinstance(v, list) else v) for k, v in (query or {}).items()}
    st = _state(bag)
    if path == "/v1/vyomi/iap/jwks":
        return _resp(200, _jwks(st))
    m = _IAP_RES.match(path)
    if m:
        resource, project, verb = m.groups()
        if verb == "iapSettings":
            cur = st.setdefault("iap_settings", {}).get(resource) or _iap_settings_default(resource)
            if method == "GET":
                return _resp(200, cur)
            if method == "PATCH":
                ads = ((data.get("accessSettings") or {}).get("allowedDomainsSettings") or {})
                if ads.get("enable") and not ads.get("domains"):
                    return _error(400, "INVALID_ARGUMENT", "allowedDomainsSettings.domains is required when enable is true.")
                new = _merge_mask(json.loads(json.dumps(cur)), data, q.get("updateMask"))
                st["iap_settings"][resource] = new
                return _resp(200, new)
            return None
        if method != "POST":
            return _error(405, "UNIMPLEMENTED", "POST only")
        iam = getattr(router, "gcp_iam", None)
        try:
            from core import gcp_iam_core as _gi
        except ImportError:   # pragma: no cover
            import gcp_iam_core as _gi  # type: ignore
        policies = dict(_gi._policy_ns(iam)) if iam is not None else {}
        toggles = dict(_gi._iap_ns(iam)) if iam is not None else {}
        out = evaluate_iap(st, policies, toggles, resource, data)
        if out["allowed"] and out["decision"] == "ALLOW":
            out["headers"] = iap_headers(st, project, resource, data.get("identity", ""), out.get("accessLevelsSatisfied", []), data.get("audience"))
        out["note"] = "Vyomi extension: the decision IAP's proxy makes per request, with the headers it would inject (not a Google API)."
        return _resp(200, out)
    mb = _BRAND.match(path)
    if mb:
        project, brand, client, verb = mb.groups()
        num = _pnum(project)
        try:
            if "/identityAwareProxyClients" not in path:
                return _brand(st, method, project, num, brand, data)
            return _client(st, method, num, brand, client, verb, data)
        except _Err as e:
            return _error(e.status, e.code, e.msg)
    return None


def _brand(st, method, project, num, brand, data):
    key = "projects/%s/brands/%s" % (num, num)
    if brand is None:
        if method == "GET":
            return _resp(200, {"brands": [b for b in st["brands"].values() if b["name"].startswith("projects/%s/" % num)]})
        if method == "POST":
            if key in st["brands"]:
                raise _Err(409, "ALREADY_EXISTS", "A brand already exists for project %s (one brand per project)." % project)
            if not data.get("supportEmail") or not data.get("applicationTitle"):
                raise _Err(400, "INVALID_ARGUMENT", "supportEmail and applicationTitle are required.")
            st["brands"][key] = {"name": key, "supportEmail": data["supportEmail"], "applicationTitle": data["applicationTitle"], "orgInternalOnly": True}
            return _resp(200, st["brands"][key])
        return None
    b = st["brands"].get("projects/%s/brands/%s" % (num, brand))
    if b is None:
        raise _Err(404, "NOT_FOUND", "Brand projects/%s/brands/%s not found." % (num, brand))
    return _resp(200, b) if method == "GET" else None


def _client(st, method, num, brand, client, verb, data):
    bkey = "projects/%s/brands/%s" % (num, brand)
    if bkey not in st["brands"]:
        raise _Err(404, "NOT_FOUND", "Brand %s not found." % bkey)
    if client is None:
        if method == "GET":
            return _resp(200, {"identityAwareProxyClients": [dict(c, secret=c["secret"]) for k, c in sorted(st["clients"].items()) if k.startswith(bkey + "/")]})
        if method == "POST":
            st["seq"] += 1
            cid = "%s-%s.apps.googleusercontent.com" % (num[:12], hashlib.sha1(("c%d" % st["seq"]).encode()).hexdigest()[:32])
            c = {"name": "%s/identityAwareProxyClients/%s" % (bkey, cid), "secret": "GOCSPX-" + hashlib.sha256(("s%d" % st["seq"]).encode()).hexdigest()[:28],
                 "displayName": data.get("displayName", "")}
            st["clients"][c["name"]] = c
            return _resp(200, c)
        return None
    ckey = "%s/identityAwareProxyClients/%s" % (bkey, client)
    c = st["clients"].get(ckey)
    if c is None:
        raise _Err(404, "NOT_FOUND", "Client %s not found." % ckey)
    if verb == "resetSecret" and method == "POST":
        st["seq"] += 1
        c["secret"] = "GOCSPX-" + hashlib.sha256(("r%d" % st["seq"]).encode()).hexdigest()[:28]
        return _resp(200, c)
    if method == "GET":
        return _resp(200, c)
    if method == "DELETE":
        del st["clients"][ckey]
        return _resp(200, {})
    return None


# ═════════════════════════════════════════════════════════════════════════════════════════
# router hook
# ═════════════════════════════════════════════════════════════════════════════════════════
_LB = re.compile(r"^/v1/vyomi/lb/projects/([^/]+)/backendServices/([^/:]+):request$")
_LB_REAL = re.compile(r"^/_gclb/([^/]+)/([^/]+)(/.*)?$")           # real HTTP shape: any method, path after the backend service name is the request path
_PCA_FILE = re.compile(r"^/_privateca/([^/]+)/([^/]+)/([^/]+)/(ca\.crt|crl\.crl)$")


def _pca():
    try:
        from core import gcp_privateca_core as m
    except ImportError:  # pragma: no cover
        import gcp_privateca_core as m  # type: ignore
    return m


def _enf():
    try:
        from core import gcp_security_enforce as m
    except ImportError:  # pragma: no cover
        import gcp_security_enforce as m  # type: ignore
    return m


def handles(path):
    p = path.split("?", 1)[0]
    return bool(_ARMOR_RE.match(p) or p.startswith("/v1/operations/accessPolicies/") or _ACM_RE.match(p) or _ACM_COLL.match(p) or re.match(r"^/v1/accessPolicies/[^/:]+:evaluateAccess$", p)
                or _IAP_RES.match(p) or _BRAND.match(p) or p == "/v1/vyomi/iap/jwks" or _LB.match(p) or _LB_REAL.match(p) or _PCA_FILE.match(p) or _pca().handles(p))


def pre(router, method, path, query, headers, body):
    """Return a router response dict when this core owns the request, else None (falls through to the existing cores)."""
    p = path.split("?", 1)[0]
    if not handles(p):
        return None
    if p.startswith("/v1/operations/"):
        op = _state(router.s3.account)["ops"].get(p[4:])
        return _resp(200, op) if op and method.upper() == "GET" else None   # else another API's operation
    method = method.upper()
    mreal = _LB_REAL.match(p)
    mfile = _PCA_FILE.match(p)
    if mfile:
        pem, crl = _pca().ca_public_files(router.s3.account, mfile.group(1), mfile.group(2), mfile.group(3))
        blob = pem.encode() if mfile.group(4) == "ca.crt" and pem else crl if mfile.group(4) == "crl.crl" else None
        if blob is None:
            return _error(404, "NOT_FOUND", "No published %s for this CA." % mfile.group(4))
        return {"status": 200, "headers": {"content-type": "application/pkix-cert" if mfile.group(4) == "ca.crt" else "application/pkix-crl"}, "body": blob}
    if mreal:
        from urllib.parse import urlencode
        h = {str(k).lower(): v for k, v in (headers or {}).items()}
        req = {"method": method, "path": mreal.group(3) or "/", "headers": h, "query": urlencode({k: (v[0] if isinstance(v, list) else v) for k, v in (query or {}).items()}),
               "clientIp": h.get("x-vyomi-source-ip") or h.get("x-forwarded-for", "").split(",")[0].strip(), "host": h.get("host", ""),
               "identity": h.get("x-vyomi-principal", ""), "regionCode": h.get("x-vyomi-source-region", ""), "body": bytes(body).decode("utf-8", "replace")}
        status, rh, rb, trace = _enf().lb_request(router, mreal.group(1), mreal.group(2), req)
        rh = dict(rh, **{"x-vyomi-lb-trace": json.dumps(trace)[:900]})
        return {"status": status, "headers": rh, "body": rb}
    try:
        data = json.loads(bytes(body).decode("utf-8")) if body else {}
    except ValueError:
        return _error(400, "INVALID_ARGUMENT", "Invalid JSON payload received.")
    if not isinstance(data, dict):
        data = {}
    bag = router.s3.account
    try:
        g = _gx()
        pn = g._norm(router, p) if _ARMOR_RE.match(p) or _IAP_RES.match(p) or _BRAND.match(p) or _pca().handles(p) else p
        qn = g._normq(router, p, query) if pn != p or _ARMOR_RE.match(p) or _pca().handles(p) else query
    except Exception:
        pn, qn = p, query
    ml = _LB.match(p)
    if ml:
        if method != "POST":
            return _error(405, "UNIMPLEMENTED", "POST only")
        rq = dict(data.get("request") or data)
        status, rh, rb, trace = _enf().lb_request(router, ml.group(1), ml.group(2), rq)
        try:
            payload = json.loads(rb.decode("utf-8"))
        except ValueError:
            payload = rb.decode("utf-8", "replace")
        return _resp(200, {"status": status, "headers": rh, "body": payload, "trace": trace,
                           "note": "Vyomi extension: serves one request through the backend service (Cloud Armor, then IAP, then an echo backend); not a Google API."})
    if _pca().handles(p):
        base = _gx()._base(headers)
        r = _pca().dispatch(bag, method, pn, qn, data, base)
        if r is not None:
            try:
                router.s3.persist()
            except Exception:
                pass
        return r
    if _ARMOR_RE.match(pn):
        r = _armor(router, bag, method, pn, qn, data)
    elif _ACM_RE.match(pn) or _ACM_COLL.match(pn) or re.match(r"^/v1/accessPolicies/[^/:]+:evaluateAccess$", pn):
        r = _acm(bag, method, pn, query, data)
    else:
        r = _iap(router, bag, method, pn, qn, data)
    if r is not None:
        try:
            router.s3.persist()
        except Exception:
            pass
    return r
