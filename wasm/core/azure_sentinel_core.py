# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""Microsoft Sentinel (``Microsoft.SecurityInsights``) behaviour engine -- substrate-free, pure Python, Pyodide-loadable. Grade C.

Real Sentinel is a workspace extension: every resource lives under
``.../providers/Microsoft.OperationalInsights/workspaces/{ws}/providers/Microsoft.SecurityInsights/...``. Served by the shared ARM engine
(core/azure_arm_core.AzureArm) on both substrates, stored in the same flat state map (extension resources are hidden from the resource lists).

Built:
* ``onboardingStates/default``  PUT enables Sentinel on the workspace (workspace must exist), DELETE disables it; every other resource below
  needs the workspace onboarded (400 ``WorkspaceNotOnboarded`` otherwise).
* ``alertRules``  kinds Scheduled / NRT / MicrosoftSecurityIncidentCreation (Fusion is stored). A Scheduled/NRT rule's ``query`` is parsed on PUT
  by the KQL subset below (an unsupported operator is a 400, never silently ignored); queryFrequency / queryPeriod are ISO-8601 durations,
  severity Informational|Low|Medium|High, triggerOperator GreaterThan|LessThan|Equal|NotEqual + triggerThreshold, suppression, incidentConfiguration
  (createIncident, groupingConfiguration).
* Analytics run: lazily when incidents are listed (a rule is due when never run or ``queryFrequency`` elapsed) and on demand through the Vyomi
  action ``POST .../vyomiRunAnalytics``. The query sees only rows newer than ``queryPeriod``. Result row count vs trigger -> alert -> incident.
  The same result set never opens a second incident (content digest), suppression is honoured, and with ``groupingConfiguration.enabled`` an
  open incident of the same rule absorbs the new alert instead.
* ``incidents``  list / get / PUT (create manual or update: status New|Active|Closed, Closed needs ``classification`` Undetermined|TruePositive|
  BenignPositive|FalsePositive, severity, owner, labels) / DELETE, ``POST incidents/{id}/alerts`` lists the alerts behind an incident.
* ``watchlists`` (+ ``watchlistItems``): CSV ``rawContent`` is parsed into items keyed by ``itemsSearchKey``; the KQL function
  ``_GetWatchlist('alias')`` returns them.
* ``dataConnectors``: kinds are validated and stored; ``properties.dataTypes.*.state`` drives a computed ``vyomiConnectionState``
  (Connected when any data type is Enabled, else Disconnected). No data flows through a connector: the simulator has no tenant telemetry.
* Vyomi actions: ``POST .../vyomiIngest`` ({table, rows}: rows for any table so rules have data), ``POST .../vyomiQuery`` ({query}).

Data the KQL sees (honest limits): ``VyomiAuditEvents`` (alias ``AzureActivity``) = the simulator's ARM control-plane audit feed (core/secscan_core:
TimeGenerated, Caller, Service, OperationName, ResourceId, StatusCode, Tags, Detail), ``SecurityAlert`` = the deterministic Defender detector's alerts,
``SecurityIncident`` = this workspace's incidents, ``_GetWatchlist()``, and any table filled with vyomiIngest. There is NO real tenant telemetry,
no Fusion/ML detection, no UEBA and no Logic Apps playbooks (RunPlaybook actions are recorded, never executed). Automation rules, hunting queries and
entity mapping are built (see the sections below).

Schedule: there is no background timer (the engine is request-driven on both substrates). A Scheduled rule advances whenever the workspace's incidents or analytics
rules are listed (and on ``vyomiRunAnalytics``); a due rule runs once per elapsed ``queryFrequency`` window, NOT once per missed window. NRT rules run on every
security-relevant control-plane event. ``properties.vyomiLastRunUtc`` on a rule shows its last evaluation.
* ``watchlists``: also ``POST watchlists/{alias}/vyomiSearch`` ({text, column?}) searches the items (case-insensitive substring, like the portal's search box).
* ``dataConnectors``: ``POST dataConnectors/{id}/connect`` / ``disconnect`` (the real ARM actions) enable / disable every data type, ``vyomiStatus`` reports the state.
  A connector of a kind that needs credentials (APIPolling, GenericUI) cannot connect without ``properties.connectorUiConfig`` / auth: real Sentinel 400s, so does this.

KQL subset: ``Table | where <expr> | extend c = <expr> | project a,b | summarize [n=]count()|dcount(c)|sum|min|max|avg|countif(expr) [by c, bin(c, 5m)] |
distinct a | sort|order by c [asc|desc] | take|limit N | count``; expressions: and/or/not, ==, !=, =~, !~, <, <=, >, >=, contains, !contains,
startswith, endswith, has, !has, has_any, in, !in, +,-, literals (strings, numbers, timespans 5m/1h/7d, true/false), ago(), now(), datetime(), tostring(),
tolower(), toupper(), strlen(), isempty(), isnotempty(), toint(). Everything else (mv-expand, regex, make_series, render, evaluate ...) is rejected with an explicit "not supported" error.
"""
from __future__ import annotations

import csv
import datetime
import hashlib
import io
import json
import re
import uuid

NS = "microsoft.securityinsights"
TYPE_PREFIX = NS + "/"
_UUID_NS = uuid.UUID("5e1a7d33-6a31-4a6a-9d0f-76796f6d6973")

SEVERITIES = ("Informational", "Low", "Medium", "High")
STATUSES = ("New", "Active", "Closed")
CLASSIFICATIONS = ("Undetermined", "TruePositive", "BenignPositive", "FalsePositive")
REASONS = ("SuspiciousActivity", "SuspiciousButExpected", "IncorrectAlertLogic", "InaccurateData")
RULE_KINDS = ("Scheduled", "NRT", "Fusion", "MicrosoftSecurityIncidentCreation", "MLBehaviorAnalytics", "ThreatIntelligence")
CONNECTOR_KINDS = ("AzureActiveDirectory", "AzureSecurityCenter", "Office365", "AzureAdvancedThreatProtection", "MicrosoftCloudAppSecurity",
                   "ThreatIntelligence", "AmazonWebServicesCloudTrail", "AmazonWebServicesS3", "Dynamics365", "OfficeATP", "OfficeIRM",
                   "MicrosoftThreatProtection", "MicrosoftThreatIntelligence", "GenericUI", "APIPolling", "IOT")
OPERATORS = {"GreaterThan": lambda a, b: a > b, "LessThan": lambda a, b: a < b, "Equal": lambda a, b: a == b, "NotEqual": lambda a, b: a != b}
ENTITY_IDENTIFIERS = {"Account": {"Name", "FullName", "NTDomain", "DnsDomain", "UPNSuffix", "Sid", "AadUserId", "AadTenantId", "ObjectGuid", "PUID", "CloudAppAccountId"},
                      "Host": {"HostName", "NetBiosName", "AzureID", "OMSAgentID", "NTDomain", "DnsDomain", "FullName"}, "IP": {"Address"}, "URL": {"Url"},
                      "FileHash": {"Algorithm", "Value"}, "Process": {"ProcessId", "CommandLine"}, "AzureResource": {"ResourceId"},
                      "CloudApplication": {"AppId", "Name", "InstanceName"}, "DNS": {"DomainName"}, "File": {"Name", "Directory"}}
ENTITY_KIND = {"IP": "Ip", "DNS": "DnsResolution"}
AUTOMATION_PROPS = ("IncidentTitle", "IncidentDescription", "IncidentSeverity", "IncidentStatus", "IncidentTactics", "IncidentLabel", "IncidentProviderName",
                    "IncidentRelatedAnalyticRuleIds", "IncidentUpdatedBySource")
AUTOMATION_ALERT_PROPS = ("AlertAnalyticRuleIds", "AlertProductNames")
AUTOMATION_OPS = ("Equals", "NotEquals", "Contains", "NotContains", "StartsWith", "NotStartsWith", "EndsWith", "NotEndsWith")
TASK_STATUSES = ("New", "Active", "Completed")
# Vyomi's own hunting-query templates over the ARM audit feed (labelled; not Microsoft's content hub queries)
HUNTING_TEMPLATES = [
    {"id": "vyomi-hunt-storage-public", "displayName": "Storage exposed to the public", "tactics": ["Exfiltration"],
     "query": 'VyomiAuditEvents | where Tags has "storage-public" | project TimeGenerated, Caller, ResourceId, Detail'},
    {"id": "vyomi-hunt-priv-escalation", "displayName": "Privileged role assignments", "tactics": ["PrivilegeEscalation"],
     "query": 'VyomiAuditEvents | where Tags has "priv-escalation" | project TimeGenerated, Caller, ResourceId, Detail'},
    {"id": "vyomi-hunt-audit-disabled", "displayName": "Audit logging switched off", "tactics": ["DefenseEvasion"],
     "query": 'VyomiAuditEvents | where Tags has "audit-log-disabled" | project TimeGenerated, Caller, ResourceId, Detail'},
    {"id": "vyomi-hunt-network-exposed", "displayName": "Management ports opened to the internet", "tactics": ["InitialAccess"],
     "query": 'VyomiAuditEvents | where Tags has "network-exposed" | project TimeGenerated, Caller, ResourceId, Detail'},
    {"id": "vyomi-hunt-rare-callers", "displayName": "Callers ranked by control-plane activity", "tactics": ["Discovery"],
     "query": "VyomiAuditEvents | summarize Operations = count() by Caller | sort by Operations asc | take 10"},
    {"id": "vyomi-hunt-failed-calls", "displayName": "Failed control-plane calls", "tactics": ["CredentialAccess"],
     "query": "VyomiAuditEvents | where StatusCode >= 400 | project TimeGenerated, Caller, OperationName, ResourceId, StatusCode"},
]
INCIDENT_TYPES = {"onboardingstates": "onboardingStates", "alertrules": "alertRules", "incidents": "incidents", "watchlists": "watchlists",
                  "datakonnectors": "dataConnectors", "dataconnectors": "dataConnectors"}


class _E(Exception):
    def __init__(self, status, code, msg):
        super().__init__(msg)
        self.status, self.code, self.msg = status, code, msg


def _err(status, code, msg):
    return {"status": status, "headers": {}, "body": {"error": {"code": code, "message": msg}}}


def _ok(body, status=200):
    return {"status": status, "headers": {}, "body": body}


def _now_dt() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _iso(dt) -> str:
    return dt.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _parse_dt(v):
    if isinstance(v, datetime.datetime):
        return v if v.tzinfo else v.replace(tzinfo=datetime.timezone.utc)
    if isinstance(v, str):
        try:
            d = datetime.datetime.fromisoformat(v.strip().replace("Z", "+00:00"))
            return d if d.tzinfo else d.replace(tzinfo=datetime.timezone.utc)
        except ValueError:
            return None
    return None


_DUR = re.compile(r"^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$")


def parse_duration(s) -> float | None:
    """ISO-8601 duration (P1D, PT5H, PT30M) -> seconds."""
    m = _DUR.match(str(s or ""))
    if not m or not any(m.groups()):
        return None
    d, h, mi, sec = (int(x or 0) for x in m.groups())
    return float(d * 86400 + h * 3600 + mi * 60 + sec)


# ══════════════════════════════════ KQL subset ══════════════════════════════════
_TOK = re.compile(r"""\s*(?:
    (?P<str>'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")|
    (?P<dt>datetime\(\s*\d[0-9T:\-.Z+ ]*\))|
    (?P<span>\d+(?:\.\d+)?(?:ms|m|h|d|s)\b)|
    (?P<num>\d+(?:\.\d+)?)|
    (?P<neg>!(?:contains|has|in|startswith|endswith)\b)|
    (?P<op>==|=~|!=|!~|<>|<=|>=|<|>|=|\(|\)|,|\||\+|-|\*|/|;|:|\{|\})|
    (?P<id>[A-Za-z_$][A-Za-z0-9_.$]*))""", re.X)
_UNITS = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86400}


def _tokens(q: str):
    out, i = [], 0
    q = q.strip()
    while i < len(q):
        m = _TOK.match(q, i)
        if not m or m.end() == i:
            raise _E(400, "InvalidQuery", f"KQL: unexpected character at '{q[i:i + 12]}'")
        i = m.end()
        kind = m.lastgroup
        v = m.group(kind)
        if kind == "dt":
            out.extend([("id", "datetime"), ("op", "("), ("str", v[v.index("(") + 1:-1].strip()), ("op", ")")])
        elif kind == "str":
            body = v[1:-1]
            out.append(("str", re.sub(r"\\(.)", r"\1", body)))
        elif kind == "span":
            n = re.match(r"(\d+(?:\.\d+)?)(ms|m|h|d|s)", v)
            out.append(("span", float(n.group(1)) * _UNITS[n.group(2)]))
        elif kind == "num":
            out.append(("num", float(v) if "." in v else int(v)))
        else:
            out.append((kind, v))
    return out


class _P:
    def __init__(self, toks):
        self.t, self.i = toks, 0

    def peek(self, k=0):
        return self.t[self.i + k] if self.i + k < len(self.t) else (None, None)

    def next(self):
        tok = self.peek()
        self.i += 1
        return tok

    def accept(self, kind, val=None):
        k, v = self.peek()
        if k == kind and (val is None or (isinstance(v, str) and v.lower() == val)):
            self.i += 1
            return True
        return False

    def expect(self, kind, val=None):
        if not self.accept(kind, val):
            raise _E(400, "InvalidQuery", f"KQL: expected {val or kind} near token {self.i}")


_CMP = {"==", "=~", "!=", "!~", "<>", "<", "<=", ">", ">="}
_STROPS = {"contains", "!contains", "startswith", "!startswith", "endswith", "!endswith", "has", "!has", "has_any", "in", "!in"}
_FUNCS = {"ago", "now", "datetime", "tostring", "tolower", "toupper", "strlen", "isempty", "isnotempty", "toint", "bin", "count", "dcount", "sum", "min", "max", "avg", "countif", "_getwatchlist", "strcat"}


def _p_or(p):
    left = _p_and(p)
    while p.accept("id", "or"):
        left = ("or", left, _p_and(p))
    return left


def _p_and(p):
    left = _p_not(p)
    while p.accept("id", "and"):
        left = ("and", left, _p_not(p))
    return left


def _p_not(p):
    if p.accept("id", "not"):
        p.expect("op", "(")
        e = _p_or(p)
        p.expect("op", ")")
        return ("not", e)
    return _p_cmp(p)


def _p_cmp(p):
    left = _p_add(p)
    k, v = p.peek()
    lv = str(v).lower() if isinstance(v, str) else v
    if (k == "op" and v in _CMP) or (k == "neg") or (k == "id" and lv in _STROPS):
        p.next()
        op = lv
        if op in ("in", "!in", "has_any"):
            p.expect("op", "(")
            items = [_p_add(p)]
            while p.accept("op", ","):
                items.append(_p_add(p))
            p.expect("op", ")")
            return ("cmp", op, left, ("list", items))
        return ("cmp", op, left, _p_add(p))
    return left


def _p_add(p):
    left = _p_atom(p)
    while p.peek()[0] == "op" and p.peek()[1] in ("+", "-", "*", "/"):
        op = p.next()[1]
        left = ("arith", op, left, _p_atom(p))
    return left


def _p_atom(p):
    k, v = p.next()
    if k in ("str", "num", "span"):
        return ("lit", v)
    if k == "op" and v == "(":
        e = _p_or(p)
        p.expect("op", ")")
        return e
    if k == "op" and v == "-":
        return ("arith", "-", ("lit", 0), _p_atom(p))
    if k == "id":
        low = v.lower()
        if low in ("true", "false"):
            return ("lit", low == "true")
        if p.peek() == ("op", "("):
            if low not in _FUNCS:
                raise _E(400, "InvalidQuery", f"KQL: function '{v}' is not supported by the Vyomi Sentinel engine")
            p.next()
            args = []
            if not p.accept("op", ")"):
                if low in ("count",):
                    p.expect("op", ")")
                else:
                    args.append(_p_or(p))
                    while p.accept("op", ","):
                        args.append(_p_or(p))
                    p.expect("op", ")")
            return ("fn", low, args)
        return ("col", v)
    raise _E(400, "InvalidQuery", f"KQL: unexpected token {v!r}")


def _cv(a, b):
    """Coerce a pair for comparison: datetimes, numbers, then lower-cased strings."""
    da, db = (_parse_dt(a) if isinstance(b, datetime.datetime) else None), (_parse_dt(b) if isinstance(a, datetime.datetime) else None)
    if isinstance(a, datetime.datetime) or isinstance(b, datetime.datetime):
        return (da or a), (db or b)
    return a, b


def _eval(e, row, env):
    k = e[0]
    if k == "lit":
        return e[1]
    if k == "col":
        return row.get(e[1])
    if k == "list":
        return [_eval(x, row, env) for x in e[1]]
    if k == "and":
        return bool(_eval(e[1], row, env)) and bool(_eval(e[2], row, env))
    if k == "or":
        return bool(_eval(e[1], row, env)) or bool(_eval(e[2], row, env))
    if k == "not":
        return not _eval(e[1], row, env)
    if k == "arith":
        a, b = _eval(e[2], row, env), _eval(e[3], row, env)
        if isinstance(a, datetime.datetime) and isinstance(b, (int, float)) and e[1] in "+-":
            return a + datetime.timedelta(seconds=b) if e[1] == "+" else a - datetime.timedelta(seconds=b)
        try:
            return {"+": lambda: a + b, "-": lambda: a - b, "*": lambda: a * b, "/": lambda: a / b}[e[1]]()
        except Exception:
            return None
    if k == "fn":
        return _fn(e[1], [_eval(a, row, env) for a in e[2]], env)
    if k == "cmp":
        return _cmp(e[1], _eval(e[2], row, env), _eval(e[3], row, env))
    raise _E(400, "InvalidQuery", "KQL: bad expression")


def _s(x):
    return "" if x is None else str(x)


def _fn(name, a, env):
    if name == "ago":
        return env["now"] - datetime.timedelta(seconds=float(a[0] or 0))
    if name == "now":
        return env["now"]
    if name == "datetime":
        return _parse_dt(_s(a[0])) if a else None
    if name == "tostring":
        return _s(a[0])
    if name == "tolower":
        return _s(a[0]).lower()
    if name == "toupper":
        return _s(a[0]).upper()
    if name == "strlen":
        return len(_s(a[0]))
    if name == "isempty":
        return a[0] in (None, "")
    if name == "isnotempty":
        return a[0] not in (None, "")
    if name == "toint":
        try:
            return int(float(a[0]))
        except (TypeError, ValueError):
            return None
    if name == "strcat":
        return "".join(_s(x) for x in a)
    if name == "bin":
        v, w = a[0], float(a[1])
        d = _parse_dt(v)
        if d is not None and not isinstance(v, (int, float)):
            ts = d.timestamp()
            return _iso(datetime.datetime.fromtimestamp(ts - ts % w, datetime.timezone.utc))
        return v - (v % w) if isinstance(v, (int, float)) else v
    raise _E(400, "InvalidQuery", f"KQL: function '{name}' is only valid in summarize")


def _cmp(op, a, b):
    if op in ("in", "!in"):
        r = any(_cmp("==", a, x) for x in b)
        return r if op == "in" else not r
    if op == "has_any":
        return any(_cmp("has", a, x) for x in b)
    if op.startswith("!") and op not in ("!=", "!~"):
        return not _cmp(op[1:], a, b)
    if op in ("contains", "startswith", "endswith", "has", "=~", "!~"):
        x, y = _s(a).lower(), _s(b).lower()
        if op == "contains":
            return y in x
        if op == "startswith":
            return x.startswith(y)
        if op == "endswith":
            return x.endswith(y)
        if op == "has":
            return re.search(r"(?<![A-Za-z0-9])" + re.escape(y) + r"(?![A-Za-z0-9])", x) is not None
        return (x == y) if op == "=~" else (x != y)
    a, b = _cv(a, b)
    if isinstance(a, datetime.datetime) and not isinstance(b, datetime.datetime):
        b = _parse_dt(b) or b
    if isinstance(b, datetime.datetime) and not isinstance(a, datetime.datetime):
        a = _parse_dt(a) or a
    if op == "==":
        return a == b
    if op in ("!=", "<>"):
        return a != b
    try:
        return {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]
    except TypeError:
        return False


_UNSUPPORTED_OPS = {"mv": "mv-expand", "make": "make-series", "render": "render", "evaluate": "evaluate", "invoke": "invoke", "lookup": "lookup",
                    "search": "search", "find": "find", "getschema": "getschema", "fork": "fork", "facet": "facet", "scan": "scan", "sample": "sample",
                    "top": "top-nested", "serialize": "serialize", "as": "as", "materialize": "materialize"}
_SUPPORTED_OPS = ("where, extend, project, project-away, project-rename, project-keep, summarize, distinct, sort/order by, take/limit, top, count, "
                  "join (inner/innerunique/leftouter/leftanti/leftsemi), union, let, parse")
_JOIN_KINDS = ("inner", "innerunique", "leftouter", "leftanti", "leftsemi")
_TYPES = ("string", "int", "long", "real", "double", "bool", "datetime")


def _unsupported(what):
    return _E(400, "InvalidQuery", f"KQL: {what} is not supported by the Vyomi Sentinel engine (supported: {_SUPPORTED_OPS})")


def _split_depth0(toks, sep):
    out, cur, depth = [], [], 0
    for t in toks:
        if t == ("op", "("):
            depth += 1
        elif t == ("op", ")"):
            depth -= 1
        if t == ("op", sep) and depth == 0:
            out.append(cur)
            cur = []
        else:
            cur.append(t)
    out.append(cur)
    return out


def _subst_scalars(toks, lets):
    scalars = {k: v[1] for k, v in lets.items() if v[0] == "scalar"}
    if not scalars:
        return toks
    out = []
    for i, t in enumerate(toks):
        nxt = toks[i + 1] if i + 1 < len(toks) else (None, None)
        if t[0] == "id" and t[1].lower() in scalars and nxt != ("op", "("):
            out.extend([("op", "(")] + list(scalars[t[1].lower()]) + [("op", ")")])
        else:
            out.append(t)
    return out


def parse_query(q: str, _lets: dict | None = None):
    """-> (source, stages). ``let`` statements are resolved (scalar lets substituted, tabular lets become sub-queries). Raises _E(400) for anything outside the subset."""
    toks = _tokens(q or "")
    if not toks:
        raise _E(400, "InvalidQuery", "KQL: the query is empty")
    stmts = [s_ for s_ in _split_depth0(toks, ";")]
    while len(stmts) > 1 and not stmts[-1]:
        stmts.pop()
    lets = dict(_lets or {})
    for st in stmts[:-1]:
        if not st or st[0][0] != "id" or st[0][1].lower() != "let":
            raise _E(400, "InvalidQuery", "KQL: only 'let' statements may precede the query")
        if len(st) < 4 or st[1][0] != "id" or st[2] != ("op", "="):
            raise _E(400, "InvalidQuery", "KQL: malformed let statement (expected: let name = value;)")
        name, body = st[1][1].lower(), st[3:]
        if body[0] == ("op", "(") and len(body) > 2 and body[1][0] == "id" and body[2] == ("op", ":"):
            raise _unsupported("let functions with parameters")
        if body[0][0] == "id" and body[0][1].lower() in ("dynamic", "datatable", "externaldata"):
            raise _unsupported(f"'{body[0][1]}' in let")
        tabular = len(_split_depth0(body, "|")) > 1 or (len(body) == 1 and body[0][0] == "id" and body[0][1].lower() not in ("true", "false"))
        if tabular:
            lets[name] = ("table", _parse_tokens(_subst_scalars(body, lets), lets))
        else:
            lets[name] = ("scalar", _subst_scalars(body, lets))
    last = stmts[-1]
    if last and last[0][0] == "id" and last[0][1].lower() == "let":
        raise _E(400, "InvalidQuery", "KQL: a query must end with a tabular expression, not a let statement")
    return _parse_tokens(_subst_scalars(last, lets), lets)


def _sub_query(toks, lets):
    """A parenthesised sub-query or a bare table / tabular-let name."""
    if toks and toks[0] == ("op", "(") and toks[-1] == ("op", ")"):
        return _parse_tokens(_subst_scalars(toks[1:-1], lets), lets)
    if len(toks) == 1 and toks[0][0] == "id":
        return _parse_tokens(toks, lets)
    raise _E(400, "InvalidQuery", "KQL: expected a table name or a parenthesised sub-query")


def _parse_tokens(toks, lets):
    stages_toks = _split_depth0(toks, "|")
    head = _P(stages_toks[0])
    k, v = head.next()
    if k != "id":
        raise _E(400, "InvalidQuery", "KQL: the query must start with a table name")
    low = v.lower()
    if low == "_getwatchlist":
        head.expect("op", "(")
        kk, alias = head.next()
        head.expect("op", ")")
        source = ("watchlist", str(alias))
    elif low == "union":
        rest = stages_toks[0][1:]
        withsource = None
        while len(rest) >= 3 and rest[0][0] == "id" and rest[1] == ("op", "=") and rest[0][1].lower() in ("kind", "withsource", "isfuzzy"):
            if rest[0][1].lower() == "withsource":
                withsource = rest[2][1]
            elif rest[0][1].lower() == "kind" and str(rest[2][1]).lower() not in ("inner", "outer"):
                raise _E(400, "InvalidQuery", "KQL: union kind must be inner or outer")
            rest = rest[3:]
        items = [x for x in _split_depth0(rest, ",") if x]
        if len(items) < 2:
            raise _E(400, "InvalidQuery", "KQL: union needs at least two tables or sub-queries")
        for it in items:
            if any(t == ("op", "*") for t in it):
                raise _unsupported("union with wildcard table names")
        source = ("union", [(_sub_query(it, lets), it[0][1] if it[0][0] == "id" else "subquery") for it in items], withsource)
        head = _P([])
    elif low in lets and lets[low][0] == "table":
        source = ("sub", lets[low][1])
    elif low in ("datatable", "print", "range", "externaldata", "search", "find", "let"):
        raise _unsupported(f"'{v}'")
    else:
        source = ("table", v)
    if head.peek()[0] is not None:
        raise _E(400, "InvalidQuery", "KQL: unexpected tokens after the table name")
    stages = []
    for st in stages_toks[1:]:
        if not st:
            raise _E(400, "InvalidQuery", "KQL: empty operator after '|'")
        p = _P(st)
        _, name = p.next()
        name = str(name).lower()
        if name == "project" and p.peek() == ("op", "-"):
            p.next()
            _, sub = p.next()
            name = "project-" + str(sub).lower()
        if name == "where":
            stages.append(("where", _p_or(p)))
        elif name == "extend":
            items = []
            while True:
                k, v = p.next()
                p.expect("op", "=")
                items.append((v, _p_or(p)))
                if not p.accept("op", ","):
                    break
            stages.append(("extend", items))
        elif name == "project":
            items = []
            while True:
                if p.peek(1) == ("op", "="):
                    _, alias = p.next()
                    p.next()
                    items.append((alias, _p_or(p)))
                else:
                    e = _p_or(p)
                    items.append((e[1] if e[0] == "col" else None, e))
                if not p.accept("op", ","):
                    break
            stages.append(("project", items))
        elif name in ("project-away", "project-keep"):
            cols = []
            while True:
                kk, cn = p.next()
                if kk != "id":
                    raise _E(400, "InvalidQuery", f"KQL: {name} expects column names")
                cols.append(cn + "*" if p.accept("op", "*") else cn)
                if not p.accept("op", ","):
                    break
            stages.append((name, cols))
        elif name == "project-rename":
            pairs = []
            while True:
                _, new = p.next()
                p.expect("op", "=")
                _, old = p.next()
                pairs.append((new, old))
                if not p.accept("op", ","):
                    break
            stages.append(("project-rename", pairs))
        elif name == "summarize":
            aggs, by = [], []
            while p.peek()[0] is not None and not (p.peek()[0] == "id" and str(p.peek()[1]).lower() == "by"):
                alias = None
                if p.peek(1) == ("op", "=") and p.peek()[0] == "id":
                    alias = p.next()[1]
                    p.next()
                e = _p_or(p)
                if e[0] != "fn" or e[1] not in ("count", "dcount", "sum", "min", "max", "avg", "countif"):
                    raise _E(400, "InvalidQuery", "KQL: summarize supports count(), dcount(), sum(), min(), max(), avg(), countif()")
                aggs.append((alias, e))
                if not p.accept("op", ","):
                    break
            if p.accept("id", "by"):
                while True:
                    alias = None
                    if p.peek(1) == ("op", "=") and p.peek()[0] == "id":
                        alias = p.next()[1]
                        p.next()
                    e = _p_or(p)
                    if alias:
                        nm = alias
                    elif e[0] == "col":
                        nm = e[1]
                    elif e[0] == "fn" and e[1] == "bin" and e[2] and e[2][0][0] == "col":
                        nm = e[2][0][1]                      # bin(TimeGenerated, 5m) is named TimeGenerated, like KQL
                    else:
                        nm = f"Column{len(by) + 1}"
                    by.append((nm, e))
                    if not p.accept("op", ","):
                        break
            if not aggs and not by:
                raise _E(400, "InvalidQuery", "KQL: summarize needs an aggregation or a by clause")
            stages.append(("summarize", aggs, by))
        elif name in ("take", "limit"):
            stages.append(("take", int(p.next()[1])))
        elif name == "top":
            n = int(p.next()[1])
            p.expect("id", "by")
            col = p.next()[1]
            desc = not p.accept("id", "asc")
            if desc:
                p.accept("id", "desc")
            stages.append(("sort", [(col, desc)]))
            stages.append(("take", n))
        elif name == "count":
            stages.append(("count",))
        elif name == "distinct":
            cols = [p.next()[1]]
            while p.accept("op", ","):
                cols.append(p.next()[1])
            stages.append(("distinct", cols))
        elif name in ("sort", "order"):
            p.expect("id", "by")
            keys = []
            while True:
                col = p.next()[1]
                desc = True
                if p.accept("id", "asc"):
                    desc = False
                else:
                    p.accept("id", "desc")
                keys.append((col, desc))
                if not p.accept("op", ","):
                    break
            stages.append(("sort", keys))
        elif name == "join":
            kind = "innerunique"
            if p.peek()[0] == "id" and str(p.peek()[1]).lower() == "kind":
                p.next()
                p.expect("op", "=")
                kind = str(p.next()[1]).lower()
                if kind not in _JOIN_KINDS:
                    raise _unsupported(f"join kind '{kind}'")
            rest = st[p.i:]
            if rest and rest[0] == ("op", "("):
                depth, j = 0, 0
                for j, t in enumerate(rest):
                    depth += (t == ("op", "(")) - (t == ("op", ")"))
                    if depth == 0:
                        break
                sub, after = _sub_query(rest[: j + 1], lets), rest[j + 1:]
            elif rest and rest[0][0] == "id":
                sub, after = _sub_query(rest[:1], lets), rest[1:]
            else:
                raise _E(400, "InvalidQuery", "KQL: join needs a right-hand table or (sub-query)")
            if not after or after[0][0] != "id" or str(after[0][1]).lower() != "on":
                raise _E(400, "InvalidQuery", "KQL: join needs an 'on' clause with simple key columns (e.g. on Caller  or  on $left.A == $right.B)")
            keys, cur = [], after[1:]
            for part in _split_depth0(cur, ","):
                if len(part) == 1 and part[0][0] == "id" and not part[0][1].startswith("$"):
                    keys.append((part[0][1], part[0][1]))
                elif (len(part) == 3 and part[1] == ("op", "==") and part[0][0] == "id" and part[2][0] == "id"
                      and part[0][1].lower().startswith("$left.") and part[2][1].lower().startswith("$right.")):
                    keys.append((part[0][1][6:], part[2][1][7:]))
                else:
                    raise _unsupported("join conditions other than simple key columns (on A, B  or  on $left.A == $right.B)")
            if not keys:
                raise _E(400, "InvalidQuery", "KQL: join needs at least one key column")
            stages.append(("join", kind, sub, keys))
            continue
        elif name == "parse":
            if p.peek()[0] == "id" and str(p.peek()[1]).lower() == "kind":
                p.next()
                p.expect("op", "=")
                if str(p.next()[1]).lower() != "simple":
                    raise _unsupported("parse kind other than simple")
            _, col = p.next()
            p.expect("id", "with")
            pat, caps = [], []
            while p.peek()[0] is not None:
                k, v = p.next()
                if k == "str":
                    pat.append(("lit", v))
                elif k == "op" and v == "*":
                    pat.append(("any", None))
                elif k == "id":
                    typ = "string"
                    if p.accept("op", ":"):
                        typ = str(p.next()[1]).lower()
                        if typ not in _TYPES:
                            raise _E(400, "InvalidQuery", f"KQL: parse column type '{typ}' is not supported")
                    pat.append(("cap", v, typ))
                    caps.append(v)
                else:
                    raise _E(400, "InvalidQuery", "KQL: parse pattern may contain string literals, *, and name[:type] captures")
            for a_, b_ in zip(pat, pat[1:]):
                if a_[0] == "cap" and b_[0] == "cap":
                    raise _E(400, "InvalidQuery", "KQL: two parse captures need a literal between them")
            if not caps:
                raise _E(400, "InvalidQuery", "KQL: parse needs at least one column to extract")
            stages.append(("parse", col, pat))
            continue
        else:
            if name in _UNSUPPORTED_OPS:
                raise _unsupported(f"operator '{_UNSUPPORTED_OPS[name]}'")
            raise _unsupported(f"operator '{name}'")
        if p.peek()[0] is not None:
            raise _E(400, "InvalidQuery", f"KQL: unexpected tokens in the '{name}' operator")
    return source, stages


def _agg(name, args, rows, env):
    if name == "count":
        return len(rows)
    if name == "countif":
        return sum(1 for r in rows if _eval(args[0], r, env))
    vals = [_eval(args[0], r, env) for r in rows]
    if name == "dcount":
        return len({json.dumps(v, default=str) for v in vals})
    nums = [v for v in vals if isinstance(v, (int, float)) and not isinstance(v, bool)]
    if name == "sum":
        return sum(nums)
    if name == "min":
        return min((v for v in vals if v is not None), default=None, key=lambda x: (isinstance(x, str), x))
    if name == "max":
        return max((v for v in vals if v is not None), default=None, key=lambda x: (isinstance(x, str), x))
    return (sum(nums) / len(nums)) if nums else None


def _cast(v, typ):
    if v is None:
        return None
    try:
        if typ in ("int", "long"):
            return int(float(v))
        if typ in ("real", "double"):
            return float(v)
        if typ == "bool":
            return str(v).lower() == "true"
        if typ == "datetime":
            return _iso(_parse_dt(v)) if _parse_dt(v) else None
    except (TypeError, ValueError):
        return None
    return str(v)


def _parse_regex(pat):
    parts = ["(?s)"]
    for i, it in enumerate(pat):
        nxt = pat[i + 1] if i + 1 < len(pat) else None
        if it[0] == "lit":
            parts.append(re.escape(it[1]))
        elif it[0] == "any":
            parts.append(".*?")
        else:
            parts.append("(.*?)" if nxt is not None else "(.*)")
    return re.compile("".join(parts))


def _key(r, cols):
    return tuple(json.dumps(r.get(c), default=str) for c in cols)


def _run_parsed(source, stages, ctx):
    env = ctx["env"]
    tables = ctx["tables"]
    if source[0] == "watchlist":
        rows = [dict(r) for r in (ctx["watchlists"] or {}).get(source[1].lower(), [])]
    elif source[0] == "sub":
        rows = _run_parsed(source[1][0], source[1][1], ctx)
    elif source[0] == "union":
        rows = []
        for (sq, label) in source[1]:
            part = _run_parsed(sq[0], sq[1], ctx)
            if source[2]:
                part = [dict(r, **{source[2]: label}) for r in part]
            rows.extend(part)
    else:
        if source[1].lower() not in tables:
            raise _E(400, "SemanticError", f"KQL: failed to resolve table or column expression named '{source[1]}'")
        rows = [dict(r) for r in tables[source[1].lower()]]
        mt = ctx["min_time"]
        if mt is not None:
            rows = [r for r in rows if (_parse_dt(r.get("TimeGenerated")) or mt) >= mt]
    ctx["budget"] = ctx.get("budget", 0) + 1
    if ctx["budget"] > 40:
        raise _E(400, "InvalidQuery", "KQL: the query nests too many sub-queries")
    for st in stages:
        if st[0] == "where":
            rows = [r for r in rows if _eval(st[1], r, env)]
        elif st[0] == "extend":
            for r in rows:
                for name, e in st[1]:
                    r[name] = _eval(e, r, env)
        elif st[0] == "project":
            rows = [{(n or f"Column{i + 1}"): _eval(e, r, env) for i, (n, e) in enumerate(st[1])} for r in rows]
        elif st[0] in ("project-away", "project-keep"):
            def hit(c, pats=st[1]):
                return any(c.startswith(x[:-1]) if x.endswith("*") else c == x for x in pats)
            rows = [{c: v for c, v in r.items() if hit(c) == (st[0] == "project-keep")} for r in rows]
        elif st[0] == "project-rename":
            ren = {old: new for new, old in st[1]}
            rows = [{ren.get(c, c): v for c, v in r.items()} for r in rows]
        elif st[0] == "parse":
            rx = _parse_regex(st[2])
            caps = [(it[1], it[2]) for it in st[2] if it[0] == "cap"]
            for r in rows:
                m = rx.search(_s(r.get(st[1])))
                for i, (cn, typ) in enumerate(caps):
                    r[cn] = _cast(m.group(i + 1), typ) if m else None
        elif st[0] == "join":
            kind, (rsrc, rstages), keys = st[1], st[2], st[3]
            right = _run_parsed(rsrc, rstages, dict(ctx, budget=ctx["budget"]))
            lcols, rcols = [k[0] for k in keys], [k[1] for k in keys]
            idx: dict = {}
            for rr in right:
                idx.setdefault(_key(rr, rcols), []).append(rr)
            rnames = []
            for rr in right:
                for c in rr:
                    if c not in rnames:
                        rnames.append(c)
            out, seen_keys = [], set()
            for lr in rows:
                k = _key(lr, lcols)
                matches = idx.get(k, [])
                if kind == "leftanti":
                    if not matches:
                        out.append(lr)
                    continue
                if kind == "leftsemi":
                    if matches:
                        out.append(lr)
                    continue
                if kind == "innerunique":
                    if k in seen_keys:
                        continue
                    seen_keys.add(k)
                if not matches and kind == "leftouter":
                    matches = [{}]
                for rr in matches:
                    o = dict(lr)
                    for c in rnames:
                        o[c + "1" if c in lr else c] = rr.get(c)
                    out.append(o)
            rows = out
        elif st[0] == "summarize":
            groups: dict = {}
            for r in rows:
                key = tuple(json.dumps(_eval(e, r, env), default=str) for _, e in st[2])
                groups.setdefault(key, []).append(r)
            if not st[2] and not groups:
                groups[()] = []
            out = []
            for key, grp in groups.items():
                o = {}
                for (n, e), _k in zip(st[2], key):
                    o[n] = _eval(e, grp[0], env)
                for alias, e in st[1]:
                    col = alias or (e[1] + "_" + (e[2][0][1] if e[2] and e[2][0][0] == "col" else "")).rstrip("_") + ("_" if e[1] == "count" and not e[2] else "")
                    o[col] = _agg(e[1], e[2], grp, env)
                out.append(o)
            rows = out
        elif st[0] == "take":
            rows = rows[: st[1]]
        elif st[0] == "count":
            rows = [{"Count": len(rows)}]
        elif st[0] == "distinct":
            seen, out = set(), []
            for r in rows:
                t = tuple(json.dumps(r.get(c), default=str) for c in st[1])
                if t not in seen:
                    seen.add(t)
                    out.append({c: r.get(c) for c in st[1]})
            rows = out
        elif st[0] == "sort":
            for col, desc in reversed(st[1]):
                rows.sort(key=lambda r: (r.get(col) is None, _s(r.get(col)) if not isinstance(r.get(col), (int, float)) else r.get(col)), reverse=desc)
    return rows


def run_query(query: str, tables: dict, now=None, watchlists: dict | None = None, min_time=None) -> dict:
    """Run the KQL subset over ``tables`` ({name_lower: [row dicts]}) -> {columns, rows}. ``min_time`` restricts TimeGenerated (the rule's queryPeriod)."""
    source, stages = parse_query(query)
    ctx = {"env": {"now": now or _now_dt()}, "tables": tables, "watchlists": watchlists, "min_time": min_time}
    rows = _run_parsed(source, stages, ctx)
    cols = []
    for r in rows:
        for c in r:
            if c not in cols:
                cols.append(c)
    return {"columns": cols, "rows": rows}


# ══════════════════════════════════ store ══════════════════════════════════
def handles(chain) -> bool:
    """``chain`` after providers/Microsoft.OperationalInsights/: workspaces/{ws}/providers/Microsoft.SecurityInsights/..."""
    return len(chain) >= 4 and chain[0].lower() == "workspaces" and chain[2].lower() == "providers" and chain[3].lower() == NS


def _ws_id(sub, rg, ws):
    return f"/subscriptions/{sub}/resourceGroups/{rg}/providers/Microsoft.OperationalInsights/workspaces/{ws}"


def _rid(sub, rg, ws, kind, name, *tail):
    return "/".join([_ws_id(sub, rg, ws), "providers/Microsoft.SecurityInsights", kind, name, *tail])


def _list_prefix(sub, rg, ws, kind):
    return (_ws_id(sub, rg, ws) + "/providers/Microsoft.SecurityInsights/" + kind + "/").lower()


def _view(rec):
    out = {k: v for k, v in rec.items() if not k.startswith("_")}
    return out


def _etag():
    return '"' + str(uuid.uuid4()) + '"'


def _onboard(state, sub, rg, ws):
    rec = state.get(_rid(sub, rg, ws, "onboardingStates", "default").lower())
    if rec is None:
        raise _E(400, "WorkspaceNotOnboarded", f"Microsoft Sentinel is not enabled on workspace '{ws}'. PUT onboardingStates/default first.")
    return rec


def _children(state, sub, rg, ws, kind):
    pre = _list_prefix(sub, rg, ws, kind)
    return sorted((r for k, r in state.items() if k.startswith(pre) and "/" not in k[len(pre):] and isinstance(r, dict)), key=lambda r: r["name"].lower())


def _put_rec(state, rid, kind_type, name, props, extra=None, prev=None):
    rec = {"id": rid, "name": name, "type": "Microsoft.SecurityInsights/" + kind_type, "etag": _etag(), "properties": props,
           "_type": TYPE_PREFIX + kind_type.lower()}
    rec.update(extra or {})
    for k in ("_sub", "_rg"):
        if prev and k in prev:
            rec[k] = prev[k]
    m = re.match(r"/subscriptions/([^/]+)/resourceGroups/([^/]+)/", rid, re.I)
    if m:
        rec["_sub"], rec["_rg"] = m.group(1), m.group(2)
    state[rid.lower()] = rec
    return rec


# ══════════════════════════════════ tables ══════════════════════════════════
def _audit_rows(events) -> list:
    return [{"TimeGenerated": e.get("ts"), "Caller": e.get("actor"), "Service": e.get("service"), "OperationName": e.get("action"),
             "ResourceId": e.get("resource"), "StatusCode": e.get("status"), "Tags": ",".join(e.get("tags") or []), "Detail": e.get("detail", ""),
             "Category": "Administrative"} for e in events or []]


def _alert_rows(events) -> list:
    try:
        try:
            from core import secscan_core as sc
        except ImportError:
            import secscan_core as sc                        # type: ignore
        return [{"TimeGenerated": t["lastSeen"], "AlertName": t["title"], "AlertSeverity": t["severity"].capitalize(), "Description": t["description"],
                 "CompromisedEntity": t["resource"], "Caller": t["actor"], "ProviderName": "Vyomi", "SystemAlertId": t["id"], "RuleName": t["rule"]}
                for t in sc.detect("azure", events or [])]
    except Exception:
        return []


def _incident_rows(state, sub, rg, ws) -> list:
    out = []
    for r in _children(state, sub, rg, ws, "incidents"):
        p = r["properties"]
        out.append({"TimeGenerated": p.get("lastModifiedTimeUtc"), "IncidentName": r["name"], "IncidentNumber": p.get("incidentNumber"), "Title": p.get("title"),
                    "Severity": p.get("severity"), "Status": p.get("status"), "Classification": p.get("classification"), "Owner": (p.get("owner") or {}).get("assignedTo")})
    return out


def _watchlist_rows(state, sub, rg, ws) -> dict:
    out = {}
    for w in _children(state, sub, rg, ws, "watchlists"):
        alias = w["properties"].get("watchlistAlias") or w["name"]
        pre = w["id"].lower() + "/watchlistitems/"
        out[alias.lower()] = [dict(r["properties"].get("itemsKeyValue") or {}) for k, r in state.items() if k.startswith(pre) and isinstance(r, dict)]
    return out


def _tables(state, sub, rg, ws, events, onboard) -> dict:
    t = {k.lower(): [dict(r) for r in rows] for k, rows in (onboard.get("_tables") or {}).items()}
    audit = _audit_rows(events)
    t.setdefault("vyomiauditevents", audit)
    t.setdefault("azureactivity", audit)
    t.setdefault("securityalert", _alert_rows(events))
    t.setdefault("securityincident", _incident_rows(state, sub, rg, ws))
    return t


# ══════════════════════════════════ analytics ══════════════════════════════════
def _rule_due(rule, now) -> bool:
    p = rule["properties"]
    if not p.get("enabled", True) or rule.get("kind") not in ("Scheduled", "NRT"):
        return False
    last = _parse_dt(rule.get("_last_run"))
    if last is None:
        return True
    freq = 60.0 if rule.get("kind") == "NRT" else (parse_duration(p.get("queryFrequency")) or 3600.0)
    return (now - last).total_seconds() >= freq


def _run_rule(state, sub, rg, ws, rule, tables, wl, onboard, now) -> dict:
    p = rule["properties"]
    period = parse_duration(p.get("queryPeriod")) or 3600.0
    min_time = now - datetime.timedelta(seconds=period)
    prev = _parse_dt(rule.get("_last_run"))
    if rule.get("kind") == "NRT" and prev is not None and prev > min_time:
        min_time = prev                      # near-real-time: each run only sees events since the previous run
    res = run_query(p.get("query") or "", tables, now=now, watchlists=wl, min_time=min_time)
    rule["_last_run"] = _iso(now)
    n = len(res["rows"])
    op = OPERATORS.get(p.get("triggerOperator") or "GreaterThan")
    fired = op(n, int(p.get("triggerThreshold", 0))) if rule.get("kind") == "Scheduled" else n > 0
    out = {"rule": rule["name"], "resultCount": n, "triggered": bool(fired), "incident": None}
    if not fired:
        return out
    digest = hashlib.sha1(json.dumps(res["rows"], sort_keys=True, default=str).encode()).hexdigest()[:20]
    seen = rule.setdefault("_digests", [])
    if digest in seen:
        out["deduplicated"] = True
        return out
    # suppression
    sup = parse_duration(p.get("suppressionDuration"))
    last_fire = _parse_dt(rule.get("_last_fire"))
    if p.get("suppressionEnabled") and sup and last_fire and (now - last_fire).total_seconds() < sup:
        out["suppressed"] = True
        return out
    seen.append(digest)
    rule["_last_fire"] = _iso(now)
    alert = {"systemAlertId": str(uuid.uuid5(_UUID_NS, rule["id"].lower() + "|" + digest)), "alertDisplayName": p.get("displayName") or rule["name"],
             "severity": p.get("severity") or "Medium", "timeGenerated": _iso(now), "productName": "Azure Sentinel", "vendorName": "Vyomi",
             "description": p.get("description") or "", "resultCount": n, "tactics": p.get("tactics") or [], "ruleId": rule["id"],
             "sampleRows": res["rows"][:5], "ruleName": rule["name"], "entities": _extract_entities(res["rows"], p.get("entityMappings"), alert_scope=rule["id"])}
    _automation_on_alert(state, sub, rg, ws, alert, onboard, now)
    cfg = p.get("incidentConfiguration") or {"createIncident": True}
    if not cfg.get("createIncident", True):
        onboard.setdefault("_alerts", []).append(dict(alert, incidentId=None))
        out["alert"] = alert["systemAlertId"]
        return out
    grouping = cfg.get("groupingConfiguration") or {}
    target = None
    if grouping.get("enabled"):
        look = parse_duration(grouping.get("lookbackDuration")) or 18000.0
        for inc in _children(state, sub, rg, ws, "incidents"):
            ip = inc["properties"]
            if rule["id"].lower() in [x.lower() for x in ip.get("relatedAnalyticRuleIds") or []]:
                reopen = grouping.get("reopenClosedIncident")
                lm = _parse_dt(ip.get("lastModifiedTimeUtc")) or now
                if (ip.get("status") != "Closed" or reopen) and (now - lm).total_seconds() <= look:
                    target = inc
    if target is not None:
        tp = target["properties"]
        tp["additionalData"]["alertsCount"] += 1
        tp["lastActivityTimeUtc"] = _iso(now)
        tp["lastModifiedTimeUtc"] = _iso(now)
        if tp["status"] == "Closed":
            tp["status"] = "Active"
        target["_alerts"].append(alert["systemAlertId"])
        target["etag"] = _etag()
        onboard.setdefault("_alerts", []).append(dict(alert, incidentId=target["name"]))
        out["incident"] = target["name"]
        out["grouped"] = True
        _apply_automation(state, sub, rg, ws, target, "Updated", onboard, now)
        return out
    onboard["_next_incident"] = int(onboard.get("_next_incident", 0)) + 1
    num = onboard["_next_incident"]
    name = str(uuid.uuid5(_UUID_NS, rule["id"].lower() + "|inc|" + digest))
    rid = _rid(sub, rg, ws, "incidents", name)
    props = {"incidentNumber": num, "title": alert["alertDisplayName"], "description": alert["description"], "severity": alert["severity"], "status": "New",
             "classification": None, "owner": {"assignedTo": None, "objectId": None, "email": None, "userPrincipalName": None}, "labels": [],
             "firstActivityTimeUtc": _iso(now), "lastActivityTimeUtc": _iso(now), "lastModifiedTimeUtc": _iso(now), "createdTimeUtc": _iso(now),
             "incidentUrl": f"https://portal.azure.com/#asset/Microsoft_Azure_Security_Insights/Incident{rid}", "providerName": "Azure Sentinel",
             "providerIncidentId": str(num), "relatedAnalyticRuleIds": [rule["id"]],
             "additionalData": {"alertsCount": 1, "bookmarksCount": 0, "commentsCount": 0, "alertProductNames": ["Azure Sentinel"], "tactics": p.get("tactics") or [],
                                "techniques": p.get("techniques") or []}}
    _put_rec(state, rid, "incidents", name, props, {"_alerts": [alert["systemAlertId"]]})
    onboard.setdefault("_alerts", []).append(dict(alert, incidentId=name))
    out["incident"] = name
    _apply_automation(state, sub, rg, ws, state[rid.lower()], "Created", onboard, now)
    return out


def run_analytics(state: dict, sub: str, rg: str, ws: str, events=None, now=None, force=False, only: str | None = None, kinds=None) -> list:
    """Evaluate the workspace's analytics rules; returns one result dict per rule that ran."""
    onboard = _onboard(state, sub, rg, ws)
    now = now or _now_dt()
    tables = _tables(state, sub, rg, ws, events, onboard)
    wl = _watchlist_rows(state, sub, rg, ws)
    out = []
    for rule in _children(state, sub, rg, ws, "alertrules"):
        if only and rule["name"].lower() != only.lower():
            continue
        if kinds is not None:
            if rule.get("kind") not in kinds or not rule["properties"].get("enabled", True):
                continue
            force = True
        if force and rule["properties"].get("enabled", True) and rule.get("kind") in ("Scheduled", "NRT") or _rule_due(rule, now):
            try:
                out.append(_run_rule(state, sub, rg, ws, rule, tables, wl, onboard, now))
            except _E as e:
                out.append({"rule": rule["name"], "error": e.msg})
            tables["securityincident"] = _incident_rows(state, sub, rg, ws)
    return out


# ══════════════════════════════════ entities / automation / hunting ══════════════════════════════════
def _camel(x):
    return x[:1].lower() + x[1:]


def _extract_entities(rows, mappings, alert_scope=""):
    """Entities for an alert from its result rows: the rule's ``entityMappings`` or, without mappings, the audit-feed defaults."""
    if not mappings:
        mappings = [{"entityType": "Account", "fieldMappings": [{"identifier": "FullName", "columnName": "UserPrincipalName"}]},
                    {"entityType": "Account", "fieldMappings": [{"identifier": "Name", "columnName": "Caller"}]},
                    {"entityType": "AzureResource", "fieldMappings": [{"identifier": "ResourceId", "columnName": "ResourceId"}]},
                    {"entityType": "AzureResource", "fieldMappings": [{"identifier": "ResourceId", "columnName": "CompromisedEntity"}]},
                    {"entityType": "IP", "fieldMappings": [{"identifier": "Address", "columnName": "IPAddress"}]}]
    out, seen = [], set()
    for row in rows[:50]:
        for m in mappings:
            vals = {fm["identifier"]: row.get(fm["columnName"]) for fm in m.get("fieldMappings") or []}
            vals = {k: str(v) for k, v in vals.items() if v not in (None, "")}
            if not vals:
                continue
            kind = ENTITY_KIND.get(m["entityType"], m["entityType"])
            key = (kind, tuple(sorted(vals.items())))
            if key in seen:
                continue
            seen.add(key)
            eid = str(uuid.uuid5(_UUID_NS, alert_scope + "|" + json.dumps(key, default=str)))
            props = {"friendlyName": next(iter(vals.values()))}
            props.update({_camel(k): v for k, v in vals.items()})
            out.append({"name": eid, "type": "Microsoft.SecurityInsights/Entities", "kind": kind, "properties": props})
    return out


def _cond_match(op, actual, wanted):
    vals = actual if isinstance(actual, list) else [actual]
    vals = [str(v or "").lower() for v in vals]
    wanted = [str(w).lower() for w in wanted or []]
    base = op[3:] if op.startswith("Not") else op
    base = base.lower()
    if base == "equals":
        hit = any(v == w for v in vals for w in wanted)
    elif base == "contains":
        hit = any(w in v for v in vals for w in wanted)
    elif base == "startswith":
        hit = any(v.startswith(w) for v in vals for w in wanted)
    else:
        hit = any(v.endswith(w) for v in vals for w in wanted)
    return (not hit) if op.startswith("Not") else hit


def _incident_prop(inc, name):
    p = inc["properties"]
    return {"IncidentTitle": p.get("title"), "IncidentDescription": p.get("description"), "IncidentSeverity": p.get("severity"), "IncidentStatus": p.get("status"),
            "IncidentTactics": (p.get("additionalData") or {}).get("tactics") or [], "IncidentLabel": [lb.get("labelName") for lb in p.get("labels") or []],
            "IncidentProviderName": p.get("providerName"), "IncidentRelatedAnalyticRuleIds": p.get("relatedAnalyticRuleIds") or [],
            "IncidentUpdatedBySource": ""}.get(name)


def _conds_ok(conds, getter):
    for c in conds or []:
        cp = c.get("conditionProperties") or {}
        if not _cond_match(cp.get("operator"), getter(cp.get("propertyName")), cp.get("propertyValues")):
            return False
    return True


def _automation_rules(state, sub, rg, ws):
    return sorted(_children(state, sub, rg, ws, "automationrules"), key=lambda r: int(r["properties"].get("order", 1000)))


def _active(rule, now):
    tl = rule["properties"].get("triggeringLogic") or {}
    exp = _parse_dt(tl.get("expirationTimeUtc"))
    return bool(tl.get("isEnabled", True)) and not (exp and exp <= now)


def _apply_automation(state, sub, rg, ws, inc, when, onboard, now):
    for rule in _automation_rules(state, sub, rg, ws):
        tl = rule["properties"].get("triggeringLogic") or {}
        if tl.get("triggersOn") != "Incidents" or tl.get("triggersWhen") != when or not _active(rule, now):
            continue
        if not _conds_ok(tl.get("conditions"), lambda n: _incident_prop(inc, n)):
            continue
        for act in sorted(rule["properties"].get("actions") or [], key=lambda a: int(a.get("order", 1))):
            cfg = act.get("actionConfiguration") or {}
            ip = inc["properties"]
            run = {"time": _iso(now), "automationRule": rule["name"], "trigger": f"Incidents/{when}", "incident": inc["name"], "action": act.get("actionType")}
            if act.get("actionType") == "ModifyProperties":
                for k in ("severity", "status", "classification", "classificationReason", "classificationComment"):
                    if cfg.get(k) is not None:
                        ip[k] = cfg[k]
                if cfg.get("owner"):
                    ip["owner"] = dict(ip.get("owner") or {}, **cfg["owner"])
                if cfg.get("labels"):
                    have = {lb.get("labelName") for lb in ip.get("labels") or []}
                    ip["labels"] = list(ip.get("labels") or []) + [{"labelName": lb["labelName"], "labelType": "AutoAssigned"} for lb in cfg["labels"] if lb["labelName"] not in have]
                if ip.get("status") != "Closed":
                    ip.pop("classificationReason", None)
                run["result"] = "properties modified"
            elif act.get("actionType") == "AddIncidentTask":
                _add_task(state, inc, {"title": cfg.get("title"), "description": cfg.get("description"), "status": "New", "createdBy": {"name": f"automation rule {rule['name']}"}}, now)
                run["result"] = "task added"
            elif act.get("actionType") == "RunPlaybook":
                la = cfg.get("logicAppResourceId") or ""
                run.update(logicAppResourceId=la, logicAppFound=state.get(la.lower()) is not None,
                           result="recorded: the playbook (Logic App) is not executed by the simulator")
            ip["lastModifiedTimeUtc"] = _iso(now)
            inc["etag"] = _etag()
            onboard.setdefault("_automation_runs", []).append(run)


def _automation_on_alert(state, sub, rg, ws, alert, onboard, now):
    for rule in _automation_rules(state, sub, rg, ws):
        tl = rule["properties"].get("triggeringLogic") or {}
        if tl.get("triggersOn") != "Alerts" or tl.get("triggersWhen") != "Created" or not _active(rule, now):
            continue
        if not _conds_ok(tl.get("conditions"), lambda n: [alert["ruleId"]] if n == "AlertAnalyticRuleIds" else [alert["productName"]]):
            continue
        for act in rule["properties"].get("actions") or []:
            la = (act.get("actionConfiguration") or {}).get("logicAppResourceId") or ""
            onboard.setdefault("_automation_runs", []).append({"time": _iso(now), "automationRule": rule["name"], "trigger": "Alerts/Created", "alert": alert["systemAlertId"],
                                                               "action": act.get("actionType"), "logicAppResourceId": la, "logicAppFound": state.get(la.lower()) is not None,
                                                               "result": "recorded: the playbook (Logic App) is not executed by the simulator"})


def _add_task(state, inc, props, now):
    tid = str(uuid.uuid5(_UUID_NS, inc["id"].lower() + "|task|" + str(props.get("title")) + "|" + str(len(_sub_children(state, inc["id"], "tasks")))))
    p = {"title": props.get("title"), "description": props.get("description"), "status": props.get("status") or "New", "createdBy": props.get("createdBy") or {},
         "createdTimeUtc": _iso(now), "lastModifiedTimeUtc": _iso(now)}
    return _put_rec(state, f"{inc['id']}/tasks/{tid}", "incidents/tasks", tid, p)


def _sub_children(state, parent_id, kind):
    pre = parent_id.lower() + "/" + kind.lower() + "/"
    return sorted((r for k, r in state.items() if k.startswith(pre) and "/" not in k[len(pre):] and isinstance(r, dict)), key=lambda r: r["properties"].get("createdTimeUtc") or r["name"])


def on_event(state: dict, sub: str, events=None, now=None) -> list:
    """Fire-on-event: called by the ARM engine after a security-relevant control-plane call has been appended to the audit feed. Runs every enabled
    NRT (near-real-time) analytics rule of every Sentinel-enabled workspace in the subscription right away, over the events newer than its last run."""
    out = []
    pre = f"/subscriptions/{sub}/resourcegroups/".lower()
    for k in [k for k in state if k.startswith(pre) and k.endswith("/providers/microsoft.securityinsights/onboardingstates/default")]:
        m = re.match(r"/subscriptions/([^/]+)/resourcegroups/([^/]+)/providers/microsoft\.operationalinsights/workspaces/([^/]+)/", k)
        if not m:
            continue
        rec = state[k]
        sub_, rg, ws = rec.get("_sub") or sub, rec.get("_rg") or m.group(2), re.search(r"/workspaces/([^/]+)/", rec["id"]).group(1)
        for res in run_analytics(state, sub_, rg, ws, events, now, kinds=("NRT",)):
            out.append(dict(res, workspace=ws))
    return out


def _hunting_queries(state, sub, rg, ws):
    out = [{"id": h["id"], "name": h["id"], "properties": {"displayName": h["displayName"], "category": "Hunting Queries", "query": h["query"], "tactics": h["tactics"],
                                                          "source": "Vyomi template"}} for h in HUNTING_TEMPLATES]
    wsrec = state.get(_ws_id(sub, rg, ws).lower()) or {}
    for key, ss in sorted((wsrec.get("_saved") or {}).items()):
        sp = ss.get("properties") or {}
        if str(sp.get("category", "")).lower() == "hunting queries":
            out.append({"id": ss.get("id") or key, "name": ss.get("name") or key, "properties": {"displayName": sp.get("displayName"), "category": "Hunting Queries",
                                                                                              "query": sp.get("query"), "tactics": [], "source": "workspace saved search"}})
    return out


# ══════════════════════════════════ validation ══════════════════════════════════
def _validate_rule(kind, props):
    if kind not in RULE_KINDS:
        raise _E(400, "InvalidRequestContent", f"alert rule kind must be one of {', '.join(RULE_KINDS)}.")
    if kind in ("Scheduled", "NRT"):
        if not props.get("displayName"):
            raise _E(400, "InvalidRequestContent", "properties.displayName is required.")
        if props.get("severity") not in SEVERITIES:
            raise _E(400, "InvalidRequestContent", f"properties.severity must be one of {', '.join(SEVERITIES)}.")
        parse_query(props.get("query") or "")
        ems = props.get("entityMappings")
        if ems is not None:
            if not isinstance(ems, list) or len(ems) > 10:
                raise _E(400, "InvalidRequestContent", "properties.entityMappings must be a list of at most 10 mappings.")
            for m in ems:
                et = (m or {}).get("entityType")
                if et not in ENTITY_IDENTIFIERS:
                    raise _E(400, "InvalidRequestContent", f"entityMappings entityType must be one of {', '.join(ENTITY_IDENTIFIERS)}.")
                fms = m.get("fieldMappings") or []
                if not 1 <= len(fms) <= 3:
                    raise _E(400, "InvalidRequestContent", f"entityMappings for {et} need 1 to 3 fieldMappings.")
                for fm in fms:
                    if fm.get("identifier") not in ENTITY_IDENTIFIERS[et] or not fm.get("columnName"):
                        raise _E(400, "InvalidRequestContent", f"fieldMappings identifier for {et} must be one of {', '.join(sorted(ENTITY_IDENTIFIERS[et]))} with a columnName.")
        if "enabled" not in props:
            raise _E(400, "InvalidRequestContent", "properties.enabled is required.")
    if kind == "Scheduled":
        for f in ("queryFrequency", "queryPeriod"):
            if parse_duration(props.get(f)) is None:
                raise _E(400, "InvalidRequestContent", f"properties.{f} must be an ISO-8601 duration such as PT5H or P1D.")
        if (props.get("triggerOperator") or "GreaterThan") not in OPERATORS or "triggerThreshold" not in props:
            raise _E(400, "InvalidRequestContent", "properties.triggerOperator (GreaterThan|LessThan|Equal|NotEqual) and triggerThreshold are required.")
        if parse_duration(props.get("queryFrequency")) < 300:
            raise _E(400, "InvalidRequestContent", "queryFrequency must be at least 5 minutes.")
        if parse_duration(props.get("queryPeriod")) > 14 * 86400:
            raise _E(400, "InvalidRequestContent", "queryPeriod can be at most 14 days.")
        if props.get("suppressionEnabled") and parse_duration(props.get("suppressionDuration")) is None:
            raise _E(400, "InvalidRequestContent", "suppressionDuration is required (ISO-8601) when suppressionEnabled is true.")
    if kind == "MicrosoftSecurityIncidentCreation" and not props.get("productFilter"):
        raise _E(400, "InvalidRequestContent", "properties.productFilter is required.")


def _validate_incident(props, existing):
    merged = dict((existing or {}).get("properties") or {}, **props)
    if not merged.get("title"):
        raise _E(400, "InvalidRequestContent", "properties.title is required.")
    if merged.get("severity") not in SEVERITIES:
        raise _E(400, "InvalidRequestContent", f"properties.severity must be one of {', '.join(SEVERITIES)}.")
    if merged.get("status") not in STATUSES:
        raise _E(400, "InvalidRequestContent", f"properties.status must be one of {', '.join(STATUSES)}.")
    cl = merged.get("classification")
    if merged["status"] == "Closed":
        if cl not in CLASSIFICATIONS:
            raise _E(400, "InvalidRequestContent", f"A Closed incident needs properties.classification ({', '.join(CLASSIFICATIONS)}).")
        if cl in ("TruePositive", "BenignPositive", "FalsePositive") and merged.get("classificationReason") not in REASONS:
            raise _E(400, "InvalidRequestContent", f"classification {cl} needs properties.classificationReason ({', '.join(REASONS)}).")
    elif cl is not None and merged["status"] != "Closed" and "classification" in props and props.get("classification"):
        raise _E(400, "InvalidRequestContent", "classification can only be set when the incident is Closed.")


# ══════════════════════════════════ dispatch ══════════════════════════════════
def dispatch(state, method, sub, rg, chain, payload=None, query=None, events=None, now=None):
    """``chain`` = ['workspaces', ws, 'providers', 'Microsoft.SecurityInsights', type, name, ...]. ``events`` = the ARM audit feed rows (list of dicts)."""
    method = (method or "GET").upper()
    payload = payload or {}
    ws = chain[1]
    try:
        if rg is None:
            raise _E(400, "InvalidResourceId", "Sentinel resources are addressed within a resource group.")
        if state.get(_ws_id(sub, rg, ws).lower()) is None:
            raise _E(404, "ResourceNotFound", f"The Resource 'Microsoft.OperationalInsights/workspaces/{ws}' under resource group '{rg}' was not found.")
        rest = chain[4:]
        if not rest:
            raise _E(404, "NotFound", "No Sentinel resource type in the path.")
        typ = rest[0].lower()
        if typ == "onboardingstates":
            return _onboarding(state, method, sub, rg, ws, rest, payload)
        onboard = _onboard(state, sub, rg, ws)
        if typ == "vyomiingest" and method == "POST":
            t, rows = str(payload.get("table") or ""), payload.get("rows")
            if not t or not isinstance(rows, list):
                raise _E(400, "InvalidRequestContent", "vyomiIngest needs {table, rows:[...]}.")
            onboard.setdefault("_tables", {}).setdefault(t, []).extend(
                dict(r, TimeGenerated=r.get("TimeGenerated") or _iso(now or _now_dt())) for r in rows if isinstance(r, dict))
            return _ok({"table": t, "ingested": len(rows)})
        if typ == "vyomiquery" and method == "POST":
            res = run_query(str(payload.get("query") or ""), _tables(state, sub, rg, ws, events, onboard), now=now or _now_dt(), watchlists=_watchlist_rows(state, sub, rg, ws))
            return _ok(res)
        if typ == "vyomirunanalytics" and method == "POST":
            return _ok({"results": run_analytics(state, sub, rg, ws, events, now, force=True, only=payload.get("rule"))})
        if typ == "vyomihuntingqueries":
            return _hunting(state, method, sub, rg, ws, rest, events, now)
        if typ == "vyomiautomationruns" and method == "GET":
            return _ok({"value": list(onboard.get("_automation_runs", []))})
        if typ == "automationrules":
            return _automation(state, method, sub, rg, ws, rest, payload)
        if typ == "bookmarks":
            return _bookmarks(state, method, sub, rg, ws, rest, payload)
        if typ == "alertrules":
            if method == "GET":
                run_analytics(state, sub, rg, ws, events, now)           # lazily advance the scheduled rules that are due
            return _rules(state, method, sub, rg, ws, rest, payload)
        if typ == "incidents":
            return _incidents(state, method, sub, rg, ws, rest, payload, events, now)
        if typ == "watchlists":
            return _watchlists(state, method, sub, rg, ws, rest, payload)
        if typ == "dataconnectors":
            return _connectors(state, method, sub, rg, ws, rest, payload)
        raise _E(404, "ResourceTypeNotSupported", f"Microsoft.SecurityInsights/{rest[0]} is not simulated.")
    except _E as e:
        return _err(e.status, e.code, e.msg)


def _onboarding(state, method, sub, rg, ws, rest, payload):
    rid = _rid(sub, rg, ws, "onboardingStates", "default")
    if len(rest) == 1:
        if method != "GET":
            raise _E(405, "MethodNotAllowed", "Collection supports GET only.")
        rec = state.get(rid.lower())
        return _ok({"value": [_view(rec)] if rec else []})
    if rest[1].lower() != "default":
        raise _E(400, "InvalidRequestContent", "The only onboarding state name is 'default'.")
    rec = state.get(rid.lower())
    if method == "GET":
        if rec is None:
            raise _E(404, "ResourceNotFound", "Microsoft Sentinel is not enabled on this workspace.")
        return _ok(_view(rec))
    if method == "PUT":
        props = {"customerManagedKey": bool((payload.get("properties") or {}).get("customerManagedKey", False))}
        new = _put_rec(state, rid, "onboardingStates", "default", props, {"_tables": (rec or {}).get("_tables", {}), "_next_incident": (rec or {}).get("_next_incident", 0),
                                                                         "_alerts": (rec or {}).get("_alerts", [])})
        return _ok(_view(new), 200 if rec else 201)
    if method == "DELETE":
        if rec is not None:
            pre = (_ws_id(sub, rg, ws) + "/providers/Microsoft.SecurityInsights/").lower()
            for k in [k for k in state if k.startswith(pre)]:
                state.pop(k, None)
        return _ok({}, 200 if rec else 204)
    raise _E(405, "MethodNotAllowed", "Unsupported method.")


def _rule_view(rec):
    v = _view(rec)
    if rec.get("kind") in ("Scheduled", "NRT"):
        v["properties"] = dict(v["properties"], vyomiLastRunUtc=rec.get("_last_run"))
    return v


def _rules(state, method, sub, rg, ws, rest, payload):
    if len(rest) == 1:
        return _ok({"value": [_rule_view(r) for r in _children(state, sub, rg, ws, "alertrules")]})
    name = rest[1]
    rid = _rid(sub, rg, ws, "alertRules", name)
    rec = state.get(rid.lower())
    if method == "GET":
        if rec is None:
            raise _E(404, "ResourceNotFound", f"Alert rule '{name}' was not found.")
        return _ok(_rule_view(rec))
    if method == "PUT":
        kind = payload.get("kind") or (rec or {}).get("kind")
        props = payload.get("properties") or {}
        _validate_rule(kind, props)
        if kind in ("Scheduled", "NRT"):
            props.setdefault("incidentConfiguration", {"createIncident": True})
            props["lastModifiedUtc"] = _iso(_now_dt())
        new = _put_rec(state, rid, "alertRules", name, props, {"kind": kind, "_last_run": None, "_digests": [], "_last_fire": None}, prev=rec)
        return _ok(_view(new), 200 if rec else 201)
    if method == "DELETE":
        state.pop(rid.lower(), None)
        return _ok({}, 200 if rec else 204)
    raise _E(405, "MethodNotAllowed", "Unsupported method.")


def _incidents(state, method, sub, rg, ws, rest, payload, events, now):
    if len(rest) == 1:
        if method != "GET":
            raise _E(405, "MethodNotAllowed", "Collection supports GET only.")
        run_analytics(state, sub, rg, ws, events, now)               # lazily advance the scheduled rules that are due
        items = _children(state, sub, rg, ws, "incidents")
        return _ok({"value": [_view(r) for r in sorted(items, key=lambda r: -int(r["properties"].get("incidentNumber") or 0))]})
    name = rest[1]
    rid = _rid(sub, rg, ws, "incidents", name)
    rec = state.get(rid.lower())
    if len(rest) >= 3:
        if rec is None:
            raise _E(404, "ResourceNotFound", f"Incident '{name}' was not found.")
        return _incident_sub(state, method, sub, rg, ws, rec, rest, payload, now)
    if method == "GET":
        if rec is None:
            raise _E(404, "ResourceNotFound", f"Incident '{name}' was not found.")
        return _ok(_view(rec))
    if method == "PUT":
        props = dict(payload.get("properties") or {})
        if rec is None:
            props.setdefault("status", "New")
        _validate_incident(props, rec)
        now_s = _iso(now or _now_dt())
        if rec is not None:
            merged = dict(rec["properties"])
            merged.update(props)
            if merged.get("status") != "Closed":
                merged.pop("classificationReason", None)
                merged["classification"] = None if "classification" not in props else merged.get("classification")
            merged["lastModifiedTimeUtc"] = now_s
            rec["properties"], rec["etag"] = merged, _etag()
            _apply_automation(state, sub, rg, ws, rec, "Updated", _onboard(state, sub, rg, ws), now or _now_dt())
            return _ok(_view(rec))
        onboard = _onboard(state, sub, rg, ws)
        onboard["_next_incident"] = int(onboard.get("_next_incident", 0)) + 1
        props.update({"incidentNumber": onboard["_next_incident"], "createdTimeUtc": now_s, "lastModifiedTimeUtc": now_s, "firstActivityTimeUtc": now_s,
                      "lastActivityTimeUtc": now_s, "providerName": "Azure Sentinel", "relatedAnalyticRuleIds": [],
                      "incidentUrl": f"https://portal.azure.com/#asset/Microsoft_Azure_Security_Insights/Incident{rid}",
                      "additionalData": {"alertsCount": 0, "bookmarksCount": 0, "commentsCount": 0, "alertProductNames": [], "tactics": []}})
        props.setdefault("owner", {"assignedTo": None})
        props.setdefault("labels", [])
        new = _put_rec(state, rid, "incidents", name, props, {"_alerts": []})
        _apply_automation(state, sub, rg, ws, new, "Created", onboard, now or _now_dt())
        return _ok(_view(new), 201)
    if method == "DELETE":
        for k in [k for k in state if k.startswith(rid.lower() + "/")]:
            state.pop(k, None)
        state.pop(rid.lower(), None)
        return _ok({}, 200 if rec else 204)
    raise _E(405, "MethodNotAllowed", "Unsupported method.")


def _incident_sub(state, method, sub, rg, ws, inc, rest, payload, now):
    """incidents/{id}/alerts|entities|bookmarks (POST lists), comments, tasks, relations (CRUD)."""
    kind = rest[2].lower()
    rid = inc["id"]
    onboard = _onboard(state, sub, rg, ws)
    now_s = _iso(now or _now_dt())
    ad = inc["properties"].setdefault("additionalData", {})
    if kind in ("alerts", "entities", "bookmarks"):
        if method != "POST" or len(rest) != 3:
            raise _E(405, "MethodNotAllowed", f"incidents/{rest[2]} supports POST (list) only.")
        al = [a for a in onboard.get("_alerts", []) if a.get("incidentId") == inc["name"]]
        if kind == "alerts":
            return _ok({"value": [{"id": f"{rid}/alerts/{a['systemAlertId']}", "name": a["systemAlertId"], "type": "Microsoft.SecurityInsights/Entities", "kind": "SecurityAlert",
                                   "properties": {k: v for k, v in a.items() if k not in ("incidentId", "systemAlertId")} | {"systemAlertId": a["systemAlertId"]}} for a in al]})
        if kind == "entities":
            ents, seen = [], set()
            for a in al:
                for e in a.get("entities") or []:
                    if e["name"] not in seen:
                        seen.add(e["name"])
                        ents.append(dict(e, id=f"{rid}/entities/{e['name']}"))
            counts: dict = {}
            for e in ents:
                counts[e["kind"]] = counts.get(e["kind"], 0) + 1
            return _ok({"entities": ents, "metaData": [{"entityKind": k, "count": n} for k, n in sorted(counts.items())]})
        bms = []
        for rel in _sub_children(state, rid, "relations"):
            b = state.get((rel["properties"].get("relatedResourceId") or "").lower())
            if b is not None:
                bms.append(_view(b))
        return _ok({"value": bms})
    if kind not in ("comments", "tasks", "relations"):
        raise _E(404, "ResourceTypeNotSupported", f"incidents/{rest[2]} is not simulated.")
    if len(rest) == 3:
        if method != "GET":
            raise _E(405, "MethodNotAllowed", "Collection supports GET only.")
        return _ok({"value": [_view(r) for r in _sub_children(state, rid, kind)]})
    cid = rest[3]
    crid = f"{rid}/{rest[2]}/{cid}"
    cur = state.get(crid.lower())
    if method == "GET":
        if cur is None:
            raise _E(404, "ResourceNotFound", f"{rest[2]}/{cid} was not found on incident '{inc['name']}'.")
        return _ok(_view(cur))
    if method == "DELETE":
        state.pop(crid.lower(), None)
        _recount(state, inc)
        return _ok({}, 200 if cur else 204)
    if method != "PUT":
        raise _E(405, "MethodNotAllowed", "Unsupported method.")
    props = dict(payload.get("properties") or {})
    if kind == "comments":
        msg = props.get("message")
        if not isinstance(msg, str) or not msg.strip():
            raise _E(400, "InvalidRequestContent", "properties.message is required.")
        if len(msg) > 30000:
            raise _E(400, "InvalidRequestContent", "A comment can be at most 30000 characters.")
        np_ = {"message": msg, "author": props.get("author") or {"name": "Vyomi console", "userPrincipalName": "console@vyomi.local"},
               "createdTimeUtc": (cur or {}).get("properties", {}).get("createdTimeUtc") or now_s}
        new = _put_rec(state, crid, "incidents/comments", cid, np_)
    elif kind == "tasks":
        if not props.get("title"):
            raise _E(400, "InvalidRequestContent", "properties.title is required.")
        st = props.get("status") or "New"
        if st not in TASK_STATUSES:
            raise _E(400, "InvalidRequestContent", f"properties.status must be one of {', '.join(TASK_STATUSES)}.")
        if cur is None and len(_sub_children(state, rid, "tasks")) >= 100:
            raise _E(400, "InvalidRequestContent", "An incident can have at most 100 tasks.")
        np_ = {"title": props["title"], "description": props.get("description"), "status": st, "createdBy": (cur or {}).get("properties", {}).get("createdBy") or {"name": "Vyomi console"},
               "createdTimeUtc": (cur or {}).get("properties", {}).get("createdTimeUtc") or now_s, "lastModifiedTimeUtc": now_s}
        new = _put_rec(state, crid, "incidents/tasks", cid, np_)
    else:
        target = state.get(str(props.get("relatedResourceId") or "").lower())
        if target is None or target.get("_type") != TYPE_PREFIX + "bookmarks":
            raise _E(400, "InvalidRequestContent", "properties.relatedResourceId must be the id of an existing Sentinel bookmark.")
        np_ = {"relatedResourceId": target["id"], "relatedResourceName": target["name"], "relatedResourceType": "Microsoft.SecurityInsights/Bookmarks", "relatedResourceKind": "Bookmark"}
        new = _put_rec(state, crid, "incidents/relations", cid, np_)
    _recount(state, inc)
    return _ok(_view(new), 200 if cur else 201)


def _recount(state, inc):
    ad = inc["properties"].setdefault("additionalData", {})
    ad["commentsCount"] = len(_sub_children(state, inc["id"], "comments"))
    ad["bookmarksCount"] = len(_sub_children(state, inc["id"], "relations"))
    ad["tasksCount"] = len(_sub_children(state, inc["id"], "tasks"))


def _automation(state, method, sub, rg, ws, rest, payload):
    if len(rest) == 1:
        return _ok({"value": [_view(r) for r in _automation_rules(state, sub, rg, ws)]})
    name = rest[1]
    rid = _rid(sub, rg, ws, "automationRules", name)
    rec = state.get(rid.lower())
    if method == "GET":
        if rec is None:
            raise _E(404, "ResourceNotFound", f"Automation rule '{name}' was not found.")
        return _ok(_view(rec))
    if method == "DELETE":
        state.pop(rid.lower(), None)
        return _ok({}, 200 if rec else 204)
    if method != "PUT":
        raise _E(405, "MethodNotAllowed", "Unsupported method.")
    p = dict(payload.get("properties") or {})
    if not p.get("displayName"):
        raise _E(400, "InvalidRequestContent", "properties.displayName is required.")
    order = p.get("order")
    if not isinstance(order, int) or not 1 <= order <= 1000:
        raise _E(400, "InvalidRequestContent", "properties.order must be an integer between 1 and 1000.")
    for o in _children(state, sub, rg, ws, "automationrules"):
        if o["name"].lower() != name.lower() and o["properties"].get("order") == order:
            raise _E(400, "InvalidRequestContent", f"Another automation rule already uses order {order}.")
    tl = p.get("triggeringLogic") or {}
    if tl.get("triggersOn") not in ("Incidents", "Alerts") or tl.get("triggersWhen") not in ("Created", "Updated") or (tl["triggersOn"] == "Alerts" and tl["triggersWhen"] != "Created"):
        raise _E(400, "InvalidRequestContent", "triggeringLogic.triggersOn must be Incidents (Created|Updated) or Alerts (Created).")
    if "isEnabled" not in tl:
        raise _E(400, "InvalidRequestContent", "triggeringLogic.isEnabled is required.")
    if tl.get("expirationTimeUtc") and _parse_dt(tl["expirationTimeUtc"]) is None:
        raise _E(400, "InvalidRequestContent", "triggeringLogic.expirationTimeUtc must be an ISO-8601 time.")
    allowed = AUTOMATION_PROPS if tl["triggersOn"] == "Incidents" else AUTOMATION_ALERT_PROPS
    for c in tl.get("conditions") or []:
        cp = (c or {}).get("conditionProperties") or {}
        if (c or {}).get("conditionType") != "Property" or cp.get("propertyName") not in allowed or cp.get("operator") not in AUTOMATION_OPS or not cp.get("propertyValues"):
            raise _E(400, "InvalidRequestContent", f"Each condition needs conditionType Property, a propertyName ({', '.join(allowed)}), an operator ({', '.join(AUTOMATION_OPS)}) and propertyValues.")
    acts = p.get("actions") or []
    if not acts or len(acts) > 20:
        raise _E(400, "InvalidRequestContent", "properties.actions must hold 1 to 20 actions.")
    orders = set()
    for a in acts:
        t, cfg = a.get("actionType"), a.get("actionConfiguration") or {}
        if not isinstance(a.get("order"), int) or a["order"] in orders:
            raise _E(400, "InvalidRequestContent", "Each action needs a unique integer order.")
        orders.add(a["order"])
        if t == "ModifyProperties":
            if tl["triggersOn"] != "Incidents":
                raise _E(400, "InvalidRequestContent", "ModifyProperties applies to incident triggers only.")
            if cfg.get("severity") is not None and cfg["severity"] not in SEVERITIES:
                raise _E(400, "InvalidRequestContent", f"severity must be one of {', '.join(SEVERITIES)}.")
            if cfg.get("status") is not None and cfg["status"] not in STATUSES:
                raise _E(400, "InvalidRequestContent", f"status must be one of {', '.join(STATUSES)}.")
            if cfg.get("status") == "Closed" and cfg.get("classification") not in CLASSIFICATIONS:
                raise _E(400, "InvalidRequestContent", "Closing an incident needs a classification.")
            if not any(cfg.get(k) is not None for k in ("severity", "status", "owner", "labels", "classification")):
                raise _E(400, "InvalidRequestContent", "ModifyProperties must change at least one property.")
        elif t == "RunPlaybook":
            if not cfg.get("logicAppResourceId"):
                raise _E(400, "InvalidRequestContent", "RunPlaybook needs actionConfiguration.logicAppResourceId.")
        elif t == "AddIncidentTask":
            if tl["triggersOn"] != "Incidents" or not cfg.get("title"):
                raise _E(400, "InvalidRequestContent", "AddIncidentTask needs an incident trigger and actionConfiguration.title.")
        else:
            raise _E(400, "InvalidRequestContent", "actionType must be ModifyProperties, RunPlaybook or AddIncidentTask.")
    p["lastModifiedTimeUtc"] = _iso(_now_dt())
    p.setdefault("createdTimeUtc", p["lastModifiedTimeUtc"])
    new = _put_rec(state, rid, "automationRules", name, p, prev=rec)
    return _ok(_view(new), 200 if rec else 201)


def _bookmarks(state, method, sub, rg, ws, rest, payload):
    if len(rest) == 1:
        return _ok({"value": [_view(r) for r in _children(state, sub, rg, ws, "bookmarks")]})
    name = rest[1]
    rid = _rid(sub, rg, ws, "bookmarks", name)
    rec = state.get(rid.lower())
    if method == "GET":
        if rec is None:
            raise _E(404, "ResourceNotFound", f"Bookmark '{name}' was not found.")
        return _ok(_view(rec))
    if method == "DELETE":
        for k in [k for k, v in state.items() if isinstance(v, dict) and v.get("_type") == TYPE_PREFIX + "incidents/relations"
                  and str((v.get("properties") or {}).get("relatedResourceId", "")).lower() == rid.lower()]:
            inc = state.get(k.rsplit("/relations/", 1)[0])
            state.pop(k, None)
            if inc:
                _recount(state, inc)
        state.pop(rid.lower(), None)
        return _ok({}, 200 if rec else 204)
    if method != "PUT":
        raise _E(405, "MethodNotAllowed", "Unsupported method.")
    p = dict(payload.get("properties") or {})
    if not p.get("displayName") or not p.get("query"):
        raise _E(400, "InvalidRequestContent", "properties.displayName and properties.query are required.")
    parse_query(p["query"])
    now_s = _iso(_now_dt())
    p.setdefault("labels", [])
    p["created"] = (rec or {}).get("properties", {}).get("created") or now_s
    p["updated"] = now_s
    new = _put_rec(state, rid, "bookmarks", name, p, prev=rec)
    return _ok(_view(new), 200 if rec else 201)


def _hunting(state, method, sub, rg, ws, rest, events, now):
    onboard = _onboard(state, sub, rg, ws)
    qs = _hunting_queries(state, sub, rg, ws)
    if len(rest) == 1 and method == "GET":
        return _ok({"value": qs})
    q = next((x for x in qs if x["name"].lower() == rest[1].lower()), None) if len(rest) >= 2 else None
    if q is None:
        raise _E(404, "ResourceNotFound", f"Hunting query '{rest[1] if len(rest) > 1 else ''}' was not found.")
    if len(rest) == 2 and method == "GET":
        return _ok(q)
    if len(rest) == 3 and rest[2].lower() == "run" and method == "POST":
        res = run_query(q["properties"]["query"], _tables(state, sub, rg, ws, events, onboard), now=now or _now_dt(), watchlists=_watchlist_rows(state, sub, rg, ws))
        return _ok(dict(res, resultCount=len(res["rows"]), huntingQuery=q["name"]))
    raise _E(405, "MethodNotAllowed", "Hunting queries support GET and POST .../run.")


def _watchlists(state, method, sub, rg, ws, rest, payload):
    if len(rest) == 1:
        return _ok({"value": [_view(r) for r in _children(state, sub, rg, ws, "watchlists")]})
    alias = rest[1]
    rid = _rid(sub, rg, ws, "watchlists", alias)
    rec = state.get(rid.lower())
    if len(rest) == 3 and rest[2].lower() == "vyomisearch" and method == "POST":
        if rec is None:
            raise _E(404, "ResourceNotFound", f"Watchlist '{alias}' was not found.")
        text, col = str(payload.get("text") or "").lower(), payload.get("column")
        pre = rid.lower() + "/watchlistitems/"
        hits = [r for k, r in sorted(state.items()) if k.startswith(pre) and isinstance(r, dict)
                and any(text in str(v).lower() for c, v in r["properties"]["itemsKeyValue"].items() if not col or c == col)]
        return _ok({"value": [_view(r) for r in hits], "count": len(hits)})
    if len(rest) >= 3 and rest[2].lower() == "watchlistitems":
        if rec is None:
            raise _E(404, "ResourceNotFound", f"Watchlist '{alias}' was not found.")
        pre = rid.lower() + "/watchlistitems/"
        if len(rest) == 3:
            return _ok({"value": [_view(r) for k, r in sorted(state.items()) if k.startswith(pre) and isinstance(r, dict)]})
        iid = rest[3]
        irid = f"{rid}/watchlistItems/{iid}"
        item = state.get(irid.lower())
        if method == "GET":
            if item is None:
                raise _E(404, "ResourceNotFound", f"Watchlist item '{iid}' was not found.")
            return _ok(_view(item))
        if method == "PUT":
            kv = (payload.get("properties") or {}).get("itemsKeyValue")
            if not isinstance(kv, dict) or not kv:
                raise _E(400, "InvalidRequestContent", "properties.itemsKeyValue is required.")
            key = rec["properties"].get("itemsSearchKey")
            if key and key not in kv:
                raise _E(400, "InvalidRequestContent", f"The item must carry the watchlist search key column '{key}'.")
            new = _put_rec(state, irid, "watchlists/watchlistItems", iid, {"watchlistItemId": iid, "watchlistItemType": "watchlist-item", "itemsKeyValue": kv,
                                                                          "created": _iso(_now_dt()), "updated": _iso(_now_dt())})
            return _ok(_view(new), 200 if item else 201)
        if method == "DELETE":
            state.pop(irid.lower(), None)
            return _ok({}, 200 if item else 204)
        raise _E(405, "MethodNotAllowed", "Unsupported method.")
    if method == "GET":
        if rec is None:
            raise _E(404, "ResourceNotFound", f"Watchlist '{alias}' was not found.")
        return _ok(_view(rec))
    if method == "PUT":
        props = dict(payload.get("properties") or {})
        for f in ("displayName", "provider", "source", "itemsSearchKey"):
            if not props.get(f):
                raise _E(400, "InvalidRequestContent", f"properties.{f} is required.")
        props["watchlistAlias"] = alias
        props.setdefault("created", _iso(_now_dt()))
        props["updated"] = _iso(_now_dt())
        raw = props.get("rawContent")
        rows = []
        if raw:
            rd = list(csv.reader(io.StringIO(str(raw).strip())))
            n = int(props.get("numberOfLinesToSkip") or 0)
            rd = rd[n:]
            if not rd or props["itemsSearchKey"] not in rd[0]:
                raise _E(400, "InvalidRequestContent", f"rawContent header must contain the itemsSearchKey column '{props['itemsSearchKey']}'.")
            hdr = rd[0]
            rows = [dict(zip(hdr, r)) for r in rd[1:] if r]
        props["numberOfLinesToSkip"] = int(props.get("numberOfLinesToSkip") or 0)
        props["provisioningState"] = "Succeeded"
        new = _put_rec(state, rid, "watchlists", alias, props)
        if raw:
            pre = rid.lower() + "/watchlistitems/"
            for k in [k for k in state if k.startswith(pre)]:
                state.pop(k)
            for r in rows:
                iid = str(uuid.uuid5(_UUID_NS, rid.lower() + "|" + r.get(props["itemsSearchKey"], "")))
                _put_rec(state, f"{rid}/watchlistItems/{iid}", "watchlists/watchlistItems", iid,
                         {"watchlistItemId": iid, "watchlistItemType": "watchlist-item", "itemsKeyValue": r, "created": props["updated"], "updated": props["updated"]})
        return _ok(_view(new), 200 if rec else 201)
    if method == "DELETE":
        pre = rid.lower() + "/"
        for k in [k for k in state if k.startswith(pre)]:
            state.pop(k)
        state.pop(rid.lower(), None)
        return _ok({}, 200 if rec else 204)
    raise _E(405, "MethodNotAllowed", "Unsupported method.")


def _connectors(state, method, sub, rg, ws, rest, payload):
    if len(rest) == 1:
        return _ok({"value": [_conn_view(r) for r in _children(state, sub, rg, ws, "dataconnectors")]})
    name = rest[1]
    rid = _rid(sub, rg, ws, "dataConnectors", name)
    rec = state.get(rid.lower())
    if len(rest) == 3:
        act = rest[2].lower()
        if rec is None:
            raise _E(404, "ResourceNotFound", f"Data connector '{name}' was not found.")
        if act == "vyomistatus" and method == "GET":
            return _ok(_conn_view(rec)["properties"] | {"kind": rec.get("kind")})
        if act in ("connect", "disconnect") and method == "POST":
            if act == "connect" and rec.get("kind") in ("APIPolling", "GenericUI") and not (rec["properties"].get("connectorUiConfig") or payload.get("apiKey") or payload.get("kind")):
                raise _E(400, "InvalidRequestContent", f"Connector kind {rec.get('kind')} needs connectorUiConfig / credentials to connect.")
            dts = rec["properties"].setdefault("dataTypes", {})
            if not dts:
                dts["default"] = {}
            for dt in dts:
                dts[dt] = dict(dts[dt] or {}, state="Enabled" if act == "connect" else "Disabled")
            rec["etag"] = _etag()
            return _ok({})
        raise _E(405, "MethodNotAllowed", "Unsupported data connector action.")
    if method == "GET":
        if rec is None:
            raise _E(404, "ResourceNotFound", f"Data connector '{name}' was not found.")
        return _ok(_conn_view(rec))
    if method == "PUT":
        kind = payload.get("kind")
        if kind not in CONNECTOR_KINDS:
            raise _E(400, "InvalidRequestContent", f"Data connector kind must be one of {', '.join(CONNECTOR_KINDS)}.")
        props = payload.get("properties") or {}
        for dt, v in (props.get("dataTypes") or {}).items():
            if (v or {}).get("state") not in ("Enabled", "Disabled", None):
                raise _E(400, "InvalidRequestContent", f"dataTypes.{dt}.state must be Enabled or Disabled.")
        new = _put_rec(state, rid, "dataConnectors", name, props, {"kind": kind}, prev=rec)
        return _ok(_conn_view(new), 200 if rec else 201)
    if method == "DELETE":
        state.pop(rid.lower(), None)
        return _ok({}, 200 if rec else 204)
    raise _E(405, "MethodNotAllowed", "Unsupported method.")


def _conn_view(rec):
    v = _view(rec)
    on = any((x or {}).get("state") == "Enabled" for x in (rec["properties"].get("dataTypes") or {}).values())
    v["properties"] = dict(rec["properties"], vyomiConnectionState="Connected" if on else "Disconnected",
                           vyomiNote="configuration state only; the simulator has no tenant telemetry to ingest")
    return v
