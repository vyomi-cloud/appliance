# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""Azure WAF policy CUSTOM-RULE evaluation (substrate-free, pure Python; Pyodide-loadable).

The WAF policy resources themselves are plain ARM CRUD (``Microsoft.Network/FrontDoorWebApplicationFirewallPolicies``,
``Microsoft.Network/ApplicationGatewayWebApplicationFirewallPolicies``, ``Microsoft.Cdn/cdnWebApplicationFirewallPolicies``; see
core/azure_arm_data.py). This module evaluates the policy's ``customRules`` against one request on the gateway path the simulator serves
(the APIM gateway, core/azure_apim_gateway_core.py), in priority order, with the real semantics:

* Front Door shape ``properties.customRules.rules[]`` (``matchConditions[].matchVariable/selector/operator/negateCondition/matchValue``) and the Application Gateway
  shape ``properties.customRules[]`` (``matchConditions[].matchVariables[]/operator/negationConditon/matchValues``) are both read;
* ``ruleType`` MatchRule (all conditions must match) and RateLimitRule (``rateLimitThreshold`` per ``rateLimitDurationInMinutes`` per client IP);
* variables RemoteAddr, SocketAddr, RequestMethod, QueryString, RequestUri, RequestHeader(s), RequestBody, PostArgs, Cookies;
  operators Any, IPMatch (address / CIDR), Equal, Contains, BeginsWith, EndsWith, RegEx, LessThan, GreaterThan, LessThanOrEqual, GreaterThanOrEqual, Wildcard;
  transforms Lowercase, Uppercase, Trim, UrlDecode;
* actions Allow (stop, request passes), Block (403 or the policy's customBlockResponseStatusCode/Body), Log (continue, recorded), Redirect (302);
  AnomalyScoring/JSChallenge/CAPTCHA are treated as Log (no managed-rule scoring or challenge engine);
* mode Detection records a would-be block as ``logged`` and lets the request through; ``enabledState/state`` Disabled skips the policy.

Managed rule sets (grade C, built from the documented semantics; NOT Microsoft's or OWASP's real rule content):
* OWASP 3.x (Application Gateway) and Microsoft_DefaultRuleSet 2.x / DefaultRuleSet 1.x (Front Door) run a SMALL Vyomi approximation of the
  CRS rules (MANAGED_RULES below: SQLi 942xxx, XSS 941xxx, LFI 930xxx, RCE 932xxx, scanner 913xxx, protocol 920xxx) -- each rule keeps its real id
  and group name but its pattern is a simplified Vyomi regex, so it is NOT a substitute for the real rule set;
* anomaly scoring (OWASP 3.x, DRS 2.x): Critical 5 / Error 4 / Warning 3 / Notice 2 are summed per request and the request is blocked (rule 949110)
  when the total reaches the threshold of 5; DefaultRuleSet 1.x blocks per matching rule; a rule's ``action`` override Log records it without scoring;
* ``ruleGroupOverrides`` disable rules (``enabledState`` / ``state`` Disabled) or change their action; ``exclusions`` (Front Door at the managedRules,
  rule-set, group or rule level; Application Gateway with ``exclusionManagedRuleSets`` scoping) skip headers / cookies / args by name
  (Equals, EqualsAny, Contains, StartsWith, EndsWith);
* Microsoft_BotManagerRuleSet: BadBots (Block), GoodBots (Allow), UnknownBots (Log) from the user agent, with per-rule action overrides.
The result is exposed as the simulator action POST .../{policy}/vyomiEvaluate and is also applied on the APIM gateway path.
"""
from __future__ import annotations

import base64
import ipaddress
import re
from urllib.parse import unquote


def _settings(props):
    ps = props.get("policySettings") or {}
    state = str(ps.get("enabledState") or ps.get("state") or "Enabled").lower()
    return state == "enabled", str(ps.get("mode") or "Prevention").lower(), ps


def _rules(props):
    cr = props.get("customRules") or []
    if isinstance(cr, dict):
        cr = cr.get("rules") or []
    out = []
    for r in cr:
        if str(r.get("enabledState") or r.get("state") or "Enabled").lower() != "enabled":
            continue
        out.append(r)
    return sorted(out, key=lambda r: int(r.get("priority", 100)))


def _values(var, sel, ctx):
    v = str(var or "").lower()
    q = ctx["query"]
    if v == "remoteaddr" or v == "socketaddr":
        return [ctx["ip"]]
    if v == "requestmethod":
        return [ctx["method"]]
    if v == "querystring":
        return ["&".join(f"{k}={x}" for k, x in q.items())]
    if v == "requesturi":
        return [ctx["path"] + (("?" + "&".join(f"{k}={x}" for k, x in q.items())) if q else "")]
    if v in ("requestheader", "requestheaders"):
        h = ctx["headers"]
        return [h[sel.lower()]] if sel and sel.lower() in h else ([] if sel else list(h.values()))
    if v == "requestbody":
        return [ctx["body"].decode("utf-8", "replace")]
    if v == "postargs":
        from urllib.parse import parse_qs
        pa = {k: x[0] for k, x in parse_qs(ctx["body"].decode("utf-8", "replace")).items()}
        return [pa[sel]] if sel and sel in pa else ([] if sel else list(pa.values()))
    if v == "cookies":
        ck = {}
        for part in ctx["headers"].get("cookie", "").split(";"):
            if "=" in part:
                a, _, b = part.strip().partition("=")
                ck[a] = b
        return [ck[sel]] if sel and sel in ck else ([] if sel else list(ck.values()))
    return []


def _tx(val, transforms):
    for t in transforms or []:
        t = str(t).lower()
        val = val.lower() if t == "lowercase" else val.upper() if t == "uppercase" else val.strip() if t == "trim" else unquote(val) if t == "urldecode" else val
    return val


def _op(op, val, matches):
    op = str(op or "").lower()
    if op == "any":
        return True
    for m in matches:
        m = str(m)
        if op == "ipmatch":
            try:
                if ipaddress.ip_address(val) in ipaddress.ip_network(m, strict=False):
                    return True
            except ValueError:
                pass
        elif op == "equal" and val == m:
            return True
        elif op == "contains" and m in val:
            return True
        elif op == "beginswith" and val.startswith(m):
            return True
        elif op == "endswith" and val.endswith(m):
            return True
        elif op == "regex":
            try:
                if re.search(m, val):
                    return True
            except re.error:
                pass
        elif op == "wildcard" and re.fullmatch(".*".join(re.escape(p) for p in m.split("*")), val):
            return True
        elif op in ("lessthan", "greaterthan", "lessthanorequal", "greaterthanorequal"):
            try:
                a, b = float(val), float(m)
                if {"lessthan": a < b, "greaterthan": a > b, "lessthanorequal": a <= b, "greaterthanorequal": a >= b}[op]:
                    return True
            except ValueError:
                pass
    return False


def _cond(c, ctx):
    neg = bool(c.get("negateCondition") or c.get("negationConditon") or c.get("negationCondition"))
    matches = c.get("matchValue") or c.get("matchValues") or []
    vars_ = c.get("matchVariables") or [{"variableName": c.get("matchVariable"), "selector": c.get("selector")}]
    hit = False
    for mv in vars_:
        name = mv.get("variableName") or mv.get("matchVariable")
        for val in _values(name, mv.get("selector"), ctx) or ([] if str(c.get("operator", "")).lower() != "any" else [""]):
            if _op(c.get("operator"), _tx(val, c.get("transforms")), matches):
                hit = True
    return hit != neg


# ───────────────────────── managed rule sets ─────────────────────────
_SCORE = {"critical": 5, "error": 4, "warning": 3, "notice": 2}
ANOMALY_THRESHOLD = 5
# (group aliases) -> rules: id, severity, regex, targets ("args", "headers", "cookies", "uri", "body", "ua"). Simplified Vyomi patterns (labelled).
MANAGED_RULES = [
    {"group": "SQLI", "owasp": "REQUEST-942-APPLICATION-ATTACK-SQLI", "id": "942100", "severity": "critical", "targets": ("args", "cookies", "body"),
     "regex": r"(?i)(\bunion\b.{0,20}\bselect\b|'\s*or\s*'?1'?\s*=\s*'?1|;\s*drop\s+table|\bsleep\s*\(\s*\d+\s*\)|--\s*$)", "message": "SQL injection attack detected (Vyomi approximation)"},
    {"group": "SQLI", "owasp": "REQUEST-942-APPLICATION-ATTACK-SQLI", "id": "942130", "severity": "critical", "targets": ("args", "cookies", "body"),
     "regex": r"(?i)(\b(\d+)\s*=\s*\2\b|'\s*=\s*')", "message": "SQL tautology detected (Vyomi approximation)"},
    {"group": "XSS", "owasp": "REQUEST-941-APPLICATION-ATTACK-XSS", "id": "941100", "severity": "critical", "targets": ("args", "cookies", "body", "uri"),
     "regex": r"(?i)(<\s*script\b|javascript\s*:|\bon(error|load|click|mouseover)\s*=|<\s*img[^>]+src\s*=)", "message": "XSS attack detected (Vyomi approximation)"},
    {"group": "LFI", "owasp": "REQUEST-930-APPLICATION-ATTACK-LFI", "id": "930100", "severity": "critical", "targets": ("args", "uri", "body"),
     "regex": r"(?i)(\.\./|\.\.\\|%2e%2e%2f|/etc/passwd|boot\.ini)", "message": "Path traversal attack (/../) detected (Vyomi approximation)"},
    {"group": "RCE", "owasp": "REQUEST-932-APPLICATION-ATTACK-RCE", "id": "932100", "severity": "critical", "targets": ("args", "cookies", "body"),
     "regex": r"(?i)(;|\||`|\$\()\s*(cat|ls|id|wget|curl|nc|bash|sh|whoami)\b", "message": "Remote command execution detected (Vyomi approximation)"},
    {"group": "RCE", "owasp": "REQUEST-932-APPLICATION-ATTACK-RCE", "id": "932130", "severity": "critical", "targets": ("args", "headers", "body"),
     "regex": r"(?i)\$\{jndi:(ldap|rmi|dns)", "message": "Log4Shell JNDI lookup detected (Vyomi approximation)"},
    {"group": "PROTOCOL-ENFORCEMENT", "owasp": "REQUEST-913-SCANNER-DETECTION", "id": "913100", "severity": "critical", "targets": ("ua",),
     "regex": r"(?i)(sqlmap|nikto|masscan|nessus|acunetix|havij)", "message": "Found User-Agent associated with security scanner (Vyomi approximation)"},
    {"group": "PROTOCOL-ENFORCEMENT", "owasp": "REQUEST-920-PROTOCOL-ENFORCEMENT", "id": "920350", "severity": "warning", "targets": ("host",),
     "regex": r"^\d{1,3}(\.\d{1,3}){3}(:\d+)?$", "message": "Host header is a numeric IP address (Vyomi approximation)"},
]
BOT_RULES = [
    {"group": "BadBots", "id": "Bot100100", "regex": r"(?i)(sqlmap|nikto|masscan|zgrab|python-requests/0|curl/7\.[0-3]\b)", "action": "Block", "message": "Malicious bots (Vyomi approximation)"},
    {"group": "GoodBots", "id": "Bot200100", "regex": r"(?i)(googlebot|bingbot|duckduckbot|slurp)", "action": "Allow", "message": "Verified search engine crawler (user agent only; not verified by IP)"},
    {"group": "UnknownBots", "id": "Bot300100", "regex": r"^$", "action": "Log", "message": "Unspecified identity (empty user agent)"},
]
_OPS = {"equals": lambda n, sel: n == sel, "equalsany": lambda n, sel: True, "contains": lambda n, sel: sel in n, "startswith": lambda n, sel: n.startswith(sel),
        "endswith": lambda n, sel: n.endswith(sel)}
_VARKIND = {"requestheadernames": "headers", "requestheaderkeys": "headers", "requestheadervalues": "headers", "requestcookienames": "cookies", "requestcookiekeys": "cookies",
            "requestcookievalues": "cookies", "requestargnames": "args", "requestargkeys": "args", "requestargvalues": "args", "querystringargnames": "args",
            "requestbodypostargnames": "args", "requestbodyjsonargnames": "args"}
RULE_SET_TYPES = ("OWASP", "Microsoft_DefaultRuleSet", "DefaultRuleSet", "Microsoft_BotManagerRuleSet", "BotProtection", "Microsoft_HTTPDDoSRuleSet")


def validate_managed_rules(props):
    """-> error message or None (used by the ARM PUT validation)."""
    mr = props.get("managedRules") or {}
    sets = mr.get("managedRuleSets") or []
    if not isinstance(sets, list):
        return "managedRules.managedRuleSets must be a list."
    seen = set()
    for ms in sets:
        t, v = ms.get("ruleSetType"), str(ms.get("ruleSetVersion") or "")
        if t not in RULE_SET_TYPES:
            return f"ruleSetType must be one of {', '.join(RULE_SET_TYPES)}."
        if not v:
            return f"ruleSetVersion is required for {t}."
        if (t, v) in seen:
            return f"Rule set {t} {v} is listed twice."
        seen.add((t, v))
        for g in ms.get("ruleGroupOverrides") or []:
            if not g.get("ruleGroupName"):
                return "Each ruleGroupOverride needs ruleGroupName."
            for r in g.get("rules") or []:
                if not r.get("ruleId"):
                    return "Each rule override needs ruleId."
                st = str(r.get("enabledState") or r.get("state") or "Enabled")
                if st not in ("Enabled", "Disabled"):
                    return "Rule override state must be Enabled or Disabled."
                if r.get("action") not in (None, "Allow", "Block", "Log", "Redirect", "AnomalyScoring", "JSChallenge", "CAPTCHA"):
                    return "Rule override action is not valid."
    for ex in list(mr.get("exclusions") or []) + [e for ms in sets for e in ms.get("exclusions") or []]:
        e = _check_exclusion(ex)
        if e:
            return e
    return None


def _check_exclusion(ex):
    if str(ex.get("matchVariable") or "").lower() not in _VARKIND:
        return f"exclusion matchVariable must be one of {', '.join(sorted(set(_VARKIND)))}."
    if str(ex.get("selectorMatchOperator") or "").lower() not in _OPS:
        return "exclusion selectorMatchOperator must be Equals, EqualsAny, Contains, StartsWith or EndsWith."
    if str(ex.get("selectorMatchOperator")).lower() != "equalsany" and not ex.get("selector"):
        return "exclusion selector is required unless the operator is EqualsAny."
    return None


def _excluded(ex_list, kind, name):
    for ex in ex_list:
        if _VARKIND.get(str(ex.get("matchVariable") or "").lower()) != kind:
            continue
        if _OPS[str(ex.get("selectorMatchOperator") or "equals").lower()](name.lower(), str(ex.get("selector") or "").lower()):
            return True
    return False


def _inputs(ctx):
    from urllib.parse import parse_qs
    args = {k: x[0] if x else "" for k, x in parse_qs("&".join(f"{k}={v}" for k, v in ctx["query"].items()), keep_blank_values=True).items()} if ctx["query"] else {}
    body = ctx["body"].decode("utf-8", "replace")
    if "=" in body and "{" not in body[:2]:
        args.update({k: x[0] if x else "" for k, x in parse_qs(body, keep_blank_values=True).items()})
    ck = {}
    for part in ctx["headers"].get("cookie", "").split(";"):
        if "=" in part:
            a, _, b = part.strip().partition("=")
            ck[a] = b
    return {"args": args, "headers": {k: v for k, v in ctx["headers"].items() if k != "cookie"}, "cookies": ck, "uri": [("uri", unquote(ctx["path"]))],
            "body": [("body", body)] if body and not args else [], "ua": [("user-agent", ctx["headers"].get("user-agent", ""))], "host": [("host", ctx["headers"].get("host", ""))]}


def _targets(inp, target):
    if target in ("args", "headers", "cookies"):
        return [(k, unquote(v)) for k, v in inp[target].items()]
    return inp[target]


def _applicable_exclusions(policy_mr, ms, group, rule_id, stype):
    """All exclusions in force for one rule: FD levels (policy, set, group, rule) + AppGW exclusionManagedRuleSets scoping."""
    out = []
    for ex in policy_mr.get("exclusions") or []:
        scoped = ex.get("exclusionManagedRuleSets")
        if not scoped:
            out.append(ex)
            continue
        for sc in scoped:
            if sc.get("ruleSetType") != stype:
                continue
            groups = sc.get("ruleGroups") or []
            if not groups:
                out.append(ex)
            for g in groups:
                if g.get("ruleGroupName") in (group["group"], group.get("owasp")) and (not g.get("rules") or any(str(r.get("ruleId")) == rule_id for r in g.get("rules"))):
                    out.append(ex)
    out += list(ms.get("exclusions") or [])
    for g in ms.get("ruleGroupOverrides") or []:
        if g.get("ruleGroupName") in (group["group"], group.get("owasp")):
            out += list(g.get("exclusions") or [])
            for r in g.get("rules") or []:
                if str(r.get("ruleId")) == rule_id:
                    out += list(r.get("exclusions") or [])
    return out


def _override(ms, group, rule_id):
    for g in ms.get("ruleGroupOverrides") or []:
        if g.get("ruleGroupName") in (group["group"], group.get("owasp")):
            for r in g.get("rules") or []:
                if str(r.get("ruleId")) == rule_id:
                    return r
    return None


def managed_evaluate(props, ctx, mode):
    """Run the policy's managed rule sets over one request -> {"matches": [...], "score": n, "block": bool, "action": str, "notes": [...]}."""
    mr = props.get("managedRules") or {}
    inp = _inputs(ctx)
    matches, notes, score = [], [], 0
    scoring = False
    allow = None
    for ms in mr.get("managedRuleSets") or []:
        stype, ver = ms.get("ruleSetType"), str(ms.get("ruleSetVersion") or "")
        if stype in ("Microsoft_BotManagerRuleSet", "BotProtection"):
            ua = ctx["headers"].get("user-agent", "")
            for br in BOT_RULES:
                ov = _override(ms, {"group": br["group"]}, br["id"])
                if ov and str(ov.get("enabledState") or ov.get("state") or "Enabled") == "Disabled":
                    continue
                if re.search(br["regex"], ua):
                    act = (ov or {}).get("action") or br["action"]
                    matches.append({"ruleSet": f"{stype} {ver}", "ruleId": br["id"], "group": br["group"], "action": act, "message": br["message"], "matchedValue": ua[:80]})
                    if act == "Allow":
                        allow = br["id"]
                    break
            continue
        if stype not in ("OWASP", "Microsoft_DefaultRuleSet", "DefaultRuleSet"):
            notes.append(f"rule set {stype} {ver}: stored only, no engine")
            continue
        anomaly = (stype == "OWASP" and not ver.startswith("2")) or (stype == "Microsoft_DefaultRuleSet") or (stype == "DefaultRuleSet" and not ver.startswith("1"))
        scoring = scoring or anomaly
        for rule in MANAGED_RULES:
            ov = _override(ms, rule, rule["id"])
            if ov and str(ov.get("enabledState") or ov.get("state") or "Enabled") == "Disabled":
                continue
            excl = _applicable_exclusions(mr, ms, rule, rule["id"], stype)
            hit = None
            for tgt in rule["targets"]:
                for name, val in _targets(inp, tgt):
                    if tgt in ("args", "headers", "cookies") and _excluded(excl, tgt, name):
                        notes.append(f"rule {rule['id']}: {tgt[:-1]} '{name}' skipped by an exclusion")
                        continue
                    if re.search(rule["regex"], str(val)):
                        hit = {"ruleSet": f"{stype} {ver}", "ruleId": rule["id"], "group": rule["owasp"] if stype == "OWASP" else rule["group"], "severity": rule["severity"].capitalize(),
                               "matchVariable": tgt, "matchedName": name, "matchedValue": str(val)[:80], "message": rule["message"]}
                        break
                if hit:
                    break
            if not hit:
                continue
            act = str((ov or {}).get("action") or ms.get("ruleSetAction") or ("AnomalyScoring" if anomaly else "Block"))
            hit["action"] = act
            if anomaly and act == "AnomalyScoring":
                hit["score"] = _SCORE[rule["severity"]]
                score += hit["score"]
            matches.append(hit)
    blocking = [m for m in matches if m["action"] in ("Block", "Redirect")]
    decision = "Allow"
    if allow:
        decision = "Allow"
    elif blocking:
        decision = "Block"
    elif scoring and score >= ANOMALY_THRESHOLD:
        matches.append({"ruleSet": "anomaly scoring", "ruleId": "949110", "group": "BLOCKING-EVALUATION", "action": "Block", "severity": "Critical",
                        "message": f"Inbound Anomaly Score Exceeded (Total Score: {score})"})
        decision = "Block"
    elif any(m["action"] in ("Log",) for m in matches):
        decision = "Log"
    if decision == "Block" and mode == "detection":
        decision = "Log"
    return {"matches": matches, "score": score, "threshold": ANOMALY_THRESHOLD if scoring else None, "action": decision, "notes": notes}


def evaluate_request(policy, req, bag=None, now=0.0):
    """Vyomi action: evaluate one sample request against a WAF policy (custom rules then managed rule sets) -> a detailed decision."""
    import time
    props = (policy or {}).get("properties") or {}
    enabled, mode, ps = _settings(props)
    base = {"policy": (policy or {}).get("name"), "mode": mode.capitalize(), "enabled": enabled}
    if not enabled:
        return dict(base, action="Allow", reason="policy is disabled")
    path = str(req.get("path") or req.get("uri") or "/")
    query = dict(req.get("query") or {})
    if "?" in path:
        from urllib.parse import parse_qsl
        path, _, qs = path.partition("?")
        query.update(dict(parse_qsl(qs, keep_blank_values=True)))
    body = req.get("body") or ""
    body = body.encode() if isinstance(body, str) else bytes(body)
    headers = {str(k): str(v) for k, v in (req.get("headers") or {}).items()}
    ip = str(req.get("clientIp") or req.get("ip") or "203.0.113.9")
    method = str(req.get("method") or "GET")
    now = now or time.time()
    out = dict(base, customRule=None, managed=None)
    v = evaluate(policy, method, path, query, headers, body, ip, now, bag if bag is not None else {}, managed=False)
    if v and v["action"] in ("allow",):
        return dict(out, action="Allow", customRule=v["rule"], reason=f"custom rule {v['rule']} allowed the request (managed rules skipped)")
    if v and v["action"] in ("block", "redirect"):
        return dict(out, action="Block", status=v["status"], customRule=v["rule"], reason=f"blocked by custom rule {v['rule']}")
    if v and v["logged"]:
        out["customRule"] = v["rule"]
        out["customRuleLogged"] = True
    ctx = {"method": method.upper(), "path": path, "query": query, "headers": {k.lower(): x for k, x in headers.items()}, "body": body, "ip": ip}
    m = managed_evaluate(props, ctx, mode)
    out["managed"] = m
    if m["action"] == "Block":
        top = next((x for x in m["matches"] if x["action"] in ("Block", "Redirect")), m["matches"][-1])
        return dict(out, action="Block", status=int(ps.get("customBlockResponseStatusCode") or 403), reason=f"blocked by managed rule {top['ruleId']}: {top['message']}")
    if m["action"] == "Log":
        return dict(out, action="Log", reason="matches recorded; Detection mode or Log action lets the request through")
    return dict(out, action="Allow", reason="no rule blocked the request")


def evaluate(policy, method, path, query, headers, body, ip, now, bag, managed=True):
    """-> None (no policy effect) or a dict {"action": "allow"|"block"|"log"|"redirect", "rule": name, "status": int, "body": str, "logged": bool}.
    ``policy`` is the ARM record; ``bag`` a dict that keeps the rate-limit windows."""
    props = (policy or {}).get("properties") or {}
    enabled, mode, ps = _settings(props)
    if not enabled:
        return None
    ctx = {"method": method.upper(), "path": path, "query": query or {}, "headers": {str(k).lower(): str(v) for k, v in (headers or {}).items()},
           "body": body or b"", "ip": ip}
    for r in _rules(props):
        conds = r.get("matchConditions") or []
        if not conds or not all(_cond(c, ctx) for c in conds):
            continue
        if str(r.get("ruleType", "MatchRule")).lower() == "ratelimitrule":
            win = max(1, int(r.get("rateLimitDurationInMinutes") or 1)) * 60
            thr = int(r.get("rateLimitThreshold") or 0)
            k = f"{policy.get('name','')}/{r.get('name','')}/{ip}"
            hits = [t for t in bag.get(k, []) if now - t < win]
            hits.append(now)
            bag[k] = hits
            if len(hits) <= thr:
                continue
        act = str(r.get("action") or "Block").lower()
        if act == "allow":
            return {"action": "allow", "rule": r.get("name"), "status": 200, "body": "", "logged": False}
        if act in ("log", "anomalyscoring", "jschallenge", "captcha"):
            ctx.setdefault("_log", []).append(r.get("name"))
            continue
        status = 302 if act == "redirect" else int(ps.get("customBlockResponseStatusCode") or 403)
        body_ = ps.get("customBlockResponseBody")
        try:
            body_ = base64.b64decode(body_).decode() if body_ else ""
        except Exception:
            body_ = str(body_ or "")
        if mode == "detection":
            return {"action": "log", "rule": r.get("name"), "status": status, "body": "", "logged": True}
        return {"action": "redirect" if act == "redirect" else "block", "rule": r.get("name"), "status": status,
                "body": body_ or "The request is blocked.", "logged": False, "redirect": (r.get("redirectUrl") or "")}
    if managed and (props.get("managedRules") or {}).get("managedRuleSets"):
        m = managed_evaluate(props, ctx, mode)
        top = next((x for x in m["matches"] if x["action"] in ("Block", "Redirect")), m["matches"][-1] if m["matches"] else None)
        if m["action"] == "Block" and top:
            body_ = ps.get("customBlockResponseBody")
            try:
                body_ = base64.b64decode(body_).decode() if body_ else ""
            except Exception:
                body_ = str(body_ or "")
            return {"action": "block", "rule": str(top["ruleId"]), "status": int(ps.get("customBlockResponseStatusCode") or 403),
                    "body": body_ or "The request is blocked.", "logged": False, "redirect": ""}
        if m["action"] == "Log" and top:
            return {"action": "log", "rule": str(top["ruleId"]), "status": 200, "body": "", "logged": True}
    return None
