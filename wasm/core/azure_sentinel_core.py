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
no Fusion/ML detection, no UEBA, no playbooks/automation rules, no hunting queries and no entity mapping.

KQL subset: ``Table | where <expr> | extend c = <expr> | project a,b | summarize [n=]count()|dcount(c)|sum|min|max|avg|countif(expr) [by c, bin(c, 5m)] |
distinct a | sort|order by c [asc|desc] | take|limit N | count``; expressions: and/or/not, ==, !=, =~, !~, <, <=, >, >=, contains, !contains,
startswith, endswith, has, !has, has_any, in, !in, +,-, literals (strings, numbers, timespans 5m/1h/7d, true/false), ago(), now(), datetime(), tostring(),
tolower(), toupper(), strlen(), isempty(), isnotempty(), toint(). Everything else (join, union, let, mv-expand, parse, regex, make_series ...) is rejected.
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
    (?P<span>\d+(?:\.\d+)?(?:ms|m|h|d|s)\b)|
    (?P<num>\d+(?:\.\d+)?)|
    (?P<neg>!(?:contains|has|in|startswith|endswith)\b)|
    (?P<op>==|=~|!=|!~|<>|<=|>=|<|>|=|\(|\)|,|\||\+|-|\*|/)|
    (?P<id>[A-Za-z_][A-Za-z0-9_.]*))""", re.X)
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
        if kind == "str":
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


def parse_query(q: str):
    """-> (source, stages). Raises _E(400) for anything outside the subset."""
    toks = _tokens(q or "")
    if not toks:
        raise _E(400, "InvalidQuery", "KQL: the query is empty")
    stages_toks, cur, depth = [], [], 0
    for t in toks:
        if t == ("op", "("):
            depth += 1
        elif t == ("op", ")"):
            depth -= 1
        if t == ("op", "|") and depth == 0:
            stages_toks.append(cur)
            cur = []
        else:
            cur.append(t)
    stages_toks.append(cur)
    head = _P(stages_toks[0])
    k, v = head.next()
    if k != "id":
        raise _E(400, "InvalidQuery", "KQL: the query must start with a table name")
    if v.lower() == "_getwatchlist":
        head.expect("op", "(")
        kk, alias = head.next()
        head.expect("op", ")")
        source = ("watchlist", str(alias))
    else:
        if v.lower() in ("let", "union", "join", "datatable", "print", "range", "externaldata", "search", "find"):
            raise _E(400, "InvalidQuery", f"KQL: '{v}' is not supported by the Vyomi Sentinel engine")
        source = ("table", v)
    if head.peek()[0] is not None:
        raise _E(400, "InvalidQuery", "KQL: unexpected tokens after the table name")
    stages = []
    for st in stages_toks[1:]:
        p = _P(st)
        _, name = p.next()
        name = str(name).lower()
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
        elif name == "summarize":
            aggs, by = [], []
            while True:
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
                    e = _p_or(p)
                    by.append((e[1] if e[0] == "col" else "bin_" + (e[2][0][1] if e[2] and e[2][0][0] == "col" else "x"), e))
                    if not p.accept("op", ","):
                        break
            stages.append(("summarize", aggs, by))
        elif name in ("take", "limit"):
            stages.append(("take", int(p.next()[1])))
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
        else:
            raise _E(400, "InvalidQuery", f"KQL: operator '{name}' is not supported by the Vyomi Sentinel engine")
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


def run_query(query: str, tables: dict, now=None, watchlists: dict | None = None, min_time=None) -> dict:
    """Run the KQL subset over ``tables`` ({name_lower: [row dicts]}) -> {columns, rows}. ``min_time`` restricts TimeGenerated (the rule's queryPeriod)."""
    source, stages = parse_query(query)
    env = {"now": now or _now_dt()}
    if source[0] == "watchlist":
        rows = [dict(r) for r in (watchlists or {}).get(source[1].lower(), [])]
    else:
        rows = [dict(r) for r in tables.get(source[1].lower(), [])]
        if source[1].lower() not in tables:
            raise _E(400, "SemanticError", f"KQL: failed to resolve table or column expression named '{source[1]}'")
    if min_time is not None:
        rows = [r for r in rows if (_parse_dt(r.get("TimeGenerated")) or min_time) >= min_time]
    for st in stages:
        if st[0] == "where":
            rows = [r for r in rows if _eval(st[1], r, env)]
        elif st[0] == "extend":
            for r in rows:
                for name, e in st[1]:
                    r[name] = _eval(e, r, env)
        elif st[0] == "project":
            rows = [{(n or f"Column{i + 1}"): _eval(e, r, env) for i, (n, e) in enumerate(st[1])} for r in rows]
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
    res = run_query(p.get("query") or "", tables, now=now, watchlists=wl, min_time=now - datetime.timedelta(seconds=period))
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
             "sampleRows": res["rows"][:5]}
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
    return out


def run_analytics(state: dict, sub: str, rg: str, ws: str, events=None, now=None, force=False, only: str | None = None) -> list:
    """Evaluate the workspace's analytics rules; returns one result dict per rule that ran."""
    onboard = _onboard(state, sub, rg, ws)
    now = now or _now_dt()
    tables = _tables(state, sub, rg, ws, events, onboard)
    wl = _watchlist_rows(state, sub, rg, ws)
    out = []
    for rule in _children(state, sub, rg, ws, "alertrules"):
        if only and rule["name"].lower() != only.lower():
            continue
        if force and rule["properties"].get("enabled", True) and rule.get("kind") in ("Scheduled", "NRT") or _rule_due(rule, now):
            try:
                out.append(_run_rule(state, sub, rg, ws, rule, tables, wl, onboard, now))
            except _E as e:
                out.append({"rule": rule["name"], "error": e.msg})
            tables["securityincident"] = _incident_rows(state, sub, rg, ws)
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
        if typ == "alertrules":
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


def _rules(state, method, sub, rg, ws, rest, payload):
    if len(rest) == 1:
        return _ok({"value": [_view(r) for r in _children(state, sub, rg, ws, "alertrules")]})
    name = rest[1]
    rid = _rid(sub, rg, ws, "alertRules", name)
    rec = state.get(rid.lower())
    if method == "GET":
        if rec is None:
            raise _E(404, "ResourceNotFound", f"Alert rule '{name}' was not found.")
        return _ok(_view(rec))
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
    if len(rest) == 3 and rest[2].lower() == "alerts" and method == "POST":
        if rec is None:
            raise _E(404, "ResourceNotFound", f"Incident '{name}' was not found.")
        al = [a for a in _onboard(state, sub, rg, ws).get("_alerts", []) if a.get("incidentId") == name]
        return _ok({"value": [{"id": f"{rid}/alerts/{a['systemAlertId']}", "name": a["systemAlertId"], "type": "Microsoft.SecurityInsights/Entities",
                               "kind": "SecurityAlert", "properties": {k: v for k, v in a.items() if k not in ("incidentId", "systemAlertId")} | {"systemAlertId": a["systemAlertId"]}}
                              for a in al]})
    if len(rest) != 2:
        raise _E(404, "ResourceTypeNotSupported", f"incidents/{'/'.join(rest[2:])} is not simulated.")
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
        return _ok(_view(new), 201)
    if method == "DELETE":
        state.pop(rid.lower(), None)
        return _ok({}, 200 if rec else 204)
    raise _E(405, "MethodNotAllowed", "Unsupported method.")


def _watchlists(state, method, sub, rg, ws, rest, payload):
    if len(rest) == 1:
        return _ok({"value": [_view(r) for r in _children(state, sub, rg, ws, "watchlists")]})
    alias = rest[1]
    rid = _rid(sub, rg, ws, "watchlists", alias)
    rec = state.get(rid.lower())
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
