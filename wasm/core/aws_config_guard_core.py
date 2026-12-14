# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""AWS CloudFormation Guard 2.x SUBSET evaluator for AWS Config custom policy rules (Source.Owner = CUSTOM_POLICY).

Real AWS Config runs the full cfn-guard engine over each configuration item. Vyomi implements the documented common subset and REJECTS the rest at
PutConfigRule time with InvalidParameterValueException naming the unsupported construct (never a silent pass).

Supported
  * `let name = <literal | query>`           (file level and inside rule / block bodies)
  * `rule name [when <conditions>] { ... }`  named rule references as clauses (`name`, `!name`, `name or other`); rule `when` guards
  * clauses  `<query> <op> <value|query> [<<message>>]`  with ops == != > >= < <= in !in `not in` and the unary
    exists / !exists / empty / !empty / is_string / is_list / is_struct / is_bool / is_int / is_float (and their `not` / `!` forms)
  * `some <query> ...` (any value passes; the default is ALL values must pass), `or` / `|OR|` disjunction, `and`, implicit newline conjunction
  * query blocks `<query> { clauses }`, `when <conds> { clauses }`, `this`, `%variable`, `*` / `[*]` / `[n]` / `[ filter-clauses ]`
  * literals: strings, ints, floats, true / false / null, lists, maps, ranges r[1,5] r(1,5) r[1,5) r(1,5], regexes /pattern/
Not supported (rejected): functions (count, join, regex_replace, ...), parameterized rules, `keys` / key filters, `%` in filter keys, `rule ... when` on
  other files, multi-file test syntax.

Input document: the configuration item with the `configuration` / `supplementaryConfiguration` parsed to objects:
  {resourceType, resourceId, resourceName, arn, awsRegion, accountId, configurationItemStatus, configuration, supplementaryConfiguration, tags, relationships}.

Semantics notes (documented limits): a query that hits a missing key or an empty collection is *unresolved*: comparison clauses FAIL, `!exists` / `empty`
PASS; a query block / filter that selects nothing is SKIPped. A rule file evaluates COMPLIANT when at least one rule PASSes and none FAIL, NON_COMPLIANT on
any FAIL, NOT_APPLICABLE when every rule is SKIPped; the annotation carries the failed clause messages (<<...>>) truncated to 256 characters.
"""
from __future__ import annotations

import re

PASS, FAIL, SKIP = "PASS", "FAIL", "SKIP"
_UNARY = {"exists", "empty", "is_string", "is_list", "is_struct", "is_bool", "is_int", "is_float"}
_FUNCS = {"count", "join", "json_parse", "regex_replace", "substring", "to_lower", "to_upper", "url_decode", "parse_string", "parse_int", "parse_float",
          "parse_boolean", "parse_char", "now", "keys", "this_"}


class GuardError(Exception):
    pass


def _unsupported(what):
    return GuardError("unsupported Guard syntax (%s). Vyomi implements a documented subset of Guard 2.x" % what)


# ───────────────────────────── lexer ─────────────────────────────
_TOK = re.compile(r"""
  (?P<ws>\s+)|(?P<comment>\#[^\n]*)|(?P<msg><<.*?>>)|(?P<orop>\|OR\||\|or\|)
 |(?P<str>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')
 |(?P<num>-?\d+(?:\.\d+)?)
 |(?P<op>==|!=|>=|<=|>|<)
 |(?P<ident>[A-Za-z_][A-Za-z0-9_\-]*)
 |(?P<punct>[{}\[\]().,=*!%:/])""", re.S | re.X)


def _lex(src):
    out, i, n = [], 0, len(src)
    while i < n:
        c = src[i]
        if c == "/" and out and (out[-1][0] in ("op",) or out[-1][1] in ("in",)):   # regex literal after an operator
            j = i + 1
            while j < n and src[j] != "/":
                j += 2 if src[j] == "\\" else 1
            if j >= n:
                raise GuardError("unterminated regular expression")
            out.append(("regex", src[i + 1:j]))
            i = j + 1
            continue
        m = _TOK.match(src, i)
        if not m:
            raise GuardError("unexpected character %r at offset %d" % (c, i))
        i = m.end()
        k = m.lastgroup
        if k in ("ws", "comment"):
            continue
        t = m.group(k)
        if k == "str":
            body = t[1:-1]
            t = re.sub(r"\\(.)", lambda x: {"n": "\n", "t": "\t"}.get(x.group(1), x.group(1)), body)
        elif k == "num":
            t = float(t) if "." in t else int(t)
        elif k == "msg":
            t = t[2:-2].strip()
        out.append((k, t))
    out.append(("eof", None))
    return out


# ───────────────────────────── parser ─────────────────────────────
class _P:
    def __init__(self, src):
        self.t = _lex(src)
        self.i = 0

    def peek(self, k=0):
        return self.t[min(self.i + k, len(self.t) - 1)]

    def next(self):
        x = self.t[self.i]
        self.i += 1
        return x

    def is_(self, kind, val=None, k=0):
        t = self.peek(k)
        return t[0] == kind and (val is None or t[1] == val)

    def eat(self, kind, val=None):
        if self.is_(kind, val):
            return self.next()
        raise GuardError("expected %s but found %r" % (val or kind, self.peek()[1]))

    # file := (let | rule)*
    def file(self):
        lets, rules = [], []
        while not self.is_("eof"):
            if self.is_("ident", "let"):
                lets.append(self.let())
            elif self.is_("ident", "rule"):
                rules.append(self.rule())
            else:
                # a bare clause group at file level behaves as an anonymous default rule
                rules.append({"name": "default", "when": [], "body": self.cnf(until=("eof",))})
        return {"lets": lets, "rules": rules}

    def let(self):
        self.eat("ident", "let")
        name = self.eat("ident")[1]
        self.eat("punct", "=")
        if self.is_("ident") and self.peek()[1] not in ("true", "false", "null") or self.is_("punct", "%"):
            return {"k": "let", "let": name, "query": self.query()}
        return {"k": "let", "let": name, "value": self.value()}

    def rule(self):
        self.eat("ident", "rule")
        name = self.eat("ident")[1]
        if self.is_("punct", "("):
            raise _unsupported("parameterized rule '%s'" % name)
        when = []
        if self.is_("ident", "when"):
            self.next()
            when = self.cnf(until=("{",))
        self.eat("punct", "{")
        body = self.cnf(until=("}",))
        self.eat("punct", "}")
        return {"name": name, "when": when, "body": body}

    def at_end(self, until):
        t = self.peek()
        if t[0] == "eof":
            return True
        return t[0] == "punct" and t[1] in [u for u in until if u != "eof"]

    # conjunctive normal form: list (AND) of lists (OR) of clause nodes
    def cnf(self, until):
        out = []
        while not self.at_end(until):
            if self.is_("ident", "let"):
                out.append([self.let()])
                continue
            disj = [self.clause("{" in until)]
            while self.is_("ident", "or") or self.is_("orop"):
                self.next()
                disj.append(self.clause("{" in until))
            out.append(disj)
            if self.is_("ident", "and"):
                self.next()
        return out

    def clause(self, no_block=False):
        if self.is_("ident", "when"):
            self.next()
            cond = self.cnf(until=("{",))
            self.eat("punct", "{")
            body = self.cnf(until=("}",))
            self.eat("punct", "}")
            return {"k": "when", "cond": cond, "body": body}
        neg = False
        if self.is_("punct", "!") or self.is_("ident", "not"):       # `!rule_name` / `not rule_name`
            self.next()
            neg = True
            name = self.eat("ident")[1]
            return {"k": "ref", "name": name, "not": True}
        some = False
        if self.is_("ident", "some"):
            self.next()
            some = True
        if self.is_("ident") and self.peek(1)[0] == "punct" and self.peek(1)[1] == "(":
            raise _unsupported("function '%s'" % self.peek()[1])
        q = self.query()
        # bare named-rule reference: identifier alone (no operator follows)
        nt = self.peek()
        if len(q["parts"]) == 0 and q.get("var") and not (nt[0] == "op" or (nt[0] == "ident" and nt[1] in _UNARY | {"in", "not"}) or (nt[0] == "punct" and (nt[1] == "!" or (nt[1] == "{" and not no_block)))):
            return {"k": "ref", "name": q["var"], "not": neg}
        if self.is_("punct", "{") and not no_block:
            self.next()
            body = self.cnf(until=("}",))
            self.eat("punct", "}")
            return {"k": "block", "query": q, "body": body, "some": some, "not": False}
        # operator
        negop = False
        if self.is_("ident", "not") or self.is_("punct", "!"):
            self.next()
            negop = True
        t = self.next()
        if t[0] == "op":
            op = t[1]
        elif t[0] == "ident" and t[1] in _UNARY:
            op = t[1]
        elif t[0] == "ident" and t[1] == "in":
            op = "in"
        else:
            if t[0] == "ident" and t[1] in _FUNCS:
                raise _unsupported("function '%s'" % t[1])
            raise GuardError("expected a comparison operator after the query but found %r" % (t[1],))
        if op in ("==", "!=", ">", ">=", "<", "<=", "in"):
            rhs = self.rhs()
        else:
            rhs = None
        msg = ""
        if self.is_("msg"):
            msg = self.next()[1]
        return {"k": "cmp", "query": q, "op": op, "not": negop, "rhs": rhs, "some": some, "msg": msg}

    def rhs(self):
        t = self.peek()
        is_range = t[0] == "ident" and t[1] == "r" and self.peek(1)[0] == "punct" and self.peek(1)[1] in "[("
        if (t[0] == "ident" and t[1] not in ("true", "false", "null") and not is_range) or (t[0] == "punct" and t[1] == "%"):
            if t[0] == "ident" and self.peek(1)[0] == "punct" and self.peek(1)[1] == "(":
                raise _unsupported("function '%s'" % t[1])
            return {"query": self.query()}
        return {"value": self.value()}

    def query(self):
        parts, var = [], None
        if self.is_("punct", "%"):
            self.next()
            var = self.eat("ident")[1]
        elif self.is_("ident"):
            first = self.next()[1]
            if first == "this":
                var = "this"
            else:
                var = None
                parts.append(("key", first))
                # an identifier that is a declared variable is decided at evaluation time
        else:
            raise GuardError("expected a query but found %r" % (self.peek()[1],))
        while True:
            if self.is_("punct", ".") and self.peek(1)[0] in ("ident", "punct", "str", "num"):
                self.next()
                t = self.next()
                if t[0] == "ident":
                    if t[1] == "keys":
                        raise _unsupported("keys")
                    parts.append(("key", t[1]))
                elif t[0] == "punct" and t[1] == "*":
                    parts.append(("all",))
                elif t[0] == "str":
                    parts.append(("key", t[1]))
                elif t[0] == "num":
                    parts.append(("idx", int(t[1])))
                else:
                    raise GuardError("bad path segment %r" % (t[1],))
            elif self.is_("punct", "["):
                self.next()
                if self.is_("punct", "*"):
                    self.next()
                    self.eat("punct", "]")
                    parts.append(("all",))
                elif self.is_("num"):
                    n = self.next()[1]
                    self.eat("punct", "]")
                    parts.append(("idx", int(n)))
                else:
                    if self.is_("ident", "keys"):
                        raise _unsupported("key filter")
                    cond = self.cnf(until=("]",))
                    self.eat("punct", "]")
                    parts.append(("filter", cond))
            else:
                break
        if var is None and parts and parts[0][0] == "key":
            return {"var": parts[0][1], "implicit": True, "parts": parts[1:]}
        return {"var": var, "implicit": False, "parts": parts}

    def value(self):
        t = self.next()
        k, v = t
        if k in ("str", "num"):
            return v
        if k == "regex":
            return re.compile(v)
        if k == "ident":
            if v in ("true", "false"):
                return v == "true"
            if v == "null":
                return None
            if v == "r" and self.is_("punct") and self.peek()[1] in "[(":
                lo_open = self.next()[1] == "["
                lo = self.value()
                self.eat("punct", ",")
                hi = self.value()
                hi_close = self.next()[1] == "]"
                return ("range", lo, hi, lo_open, hi_close)
            raise GuardError("unexpected bare word %r" % v)
        if k == "punct" and v == "[":
            items = []
            while not self.is_("punct", "]"):
                items.append(self.value())
                if self.is_("punct", ","):
                    self.next()
            self.next()
            return items
        if k == "punct" and v == "{":
            m = {}
            while not self.is_("punct", "}"):
                key = self.next()[1]
                self.eat("punct", ":")
                m[str(key)] = self.value()
                if self.is_("punct", ","):
                    self.next()
            self.next()
            return m
        raise GuardError("unexpected %r while reading a value" % (v,))


def parse(text: str) -> dict:
    """Parse a Guard rule file; raises GuardError for anything outside the supported subset."""
    if not isinstance(text, str) or not text.strip():
        raise GuardError("the policy text is empty")
    ast = _P(text).file()
    if not ast["rules"]:
        raise GuardError("the policy text contains no rule")
    return ast


# ───────────────────────────── evaluator ─────────────────────────────
class _Scope:
    def __init__(self, this, vars_, rules):
        self.this, self.vars, self.rules = this, vars_, rules

    def child(self, this):
        return _Scope(this, dict(self.vars), self.rules)


def _walk(values, parts, scope):
    """-> (resolved list, missing flag, empty-selection flag)."""
    missing, cur = False, list(values)
    for p in parts:
        nxt = []
        kind = p[0]
        if kind == "key":
            for v in cur:
                if isinstance(v, dict) and p[1] in v:
                    nxt.append(v[p[1]])
                elif isinstance(v, list):                      # implicit traversal of a list
                    for e in v:
                        if isinstance(e, dict) and p[1] in e:
                            nxt.append(e[p[1]])
                        else:
                            missing = True
                else:
                    missing = True
        elif kind == "all":
            for v in cur:
                if isinstance(v, dict):
                    nxt.extend(v.values())
                elif isinstance(v, list):
                    nxt.extend(v)
                else:
                    missing = True
        elif kind == "idx":
            for v in cur:
                if isinstance(v, list) and -len(v) <= p[1] < len(v):
                    nxt.append(v[p[1]])
                else:
                    missing = True
        elif kind == "filter":
            for v in cur:
                items = v if isinstance(v, list) else list(v.values()) if isinstance(v, dict) else None
                if items is None:
                    missing = True
                    continue
                for e in items:
                    if _cnf(p[1], scope.child(e)) == PASS:
                        nxt.append(e)
        cur = nxt
    return cur, missing


def _resolve(q, scope):
    if q["var"] is None:
        start = [scope.this]
    elif q["var"] == "this":
        start = [scope.this]
    elif q["var"] in scope.vars:
        start = scope.vars[q["var"]]
    elif q.get("implicit"):
        start = [scope.this]
        vals, missing = _walk(start, [("key", q["var"])] + q["parts"], scope)
        return vals, missing
    else:
        raise GuardError("variable '%s' is not defined" % q["var"])
    return _walk(start, q["parts"], scope)


def _cmp_scalar(op, a, b):
    if isinstance(b, re.Pattern):
        ok = isinstance(a, str) and b.search(a) is not None
        return ok
    if isinstance(b, tuple) and b and b[0] == "range":
        if isinstance(a, bool) or not isinstance(a, (int, float)):
            return False
        _, lo, hi, lo_in, hi_in = b
        return (a >= lo if lo_in else a > lo) and (a <= hi if hi_in else a < hi)
    if op == "==":
        if isinstance(a, bool) != isinstance(b, bool):
            return False
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            return a == b
        return a == b and type(a) == type(b) if not isinstance(a, (list, dict)) else a == b
    num = (int, float)
    if isinstance(a, num) and isinstance(b, num) and not isinstance(a, bool) and not isinstance(b, bool):
        return {">": a > b, ">=": a >= b, "<": a < b, "<=": a <= b}[op]
    if isinstance(a, str) and isinstance(b, str):
        return {">": a > b, ">=": a >= b, "<": a < b, "<=": a <= b}[op]
    return False


def _in(a, b):
    if isinstance(b, list):
        if isinstance(a, list):
            return all(any(_cmp_scalar("==", x, y) for y in b) for x in a)
        return any(_cmp_scalar("==", a, y) for y in b)
    if isinstance(b, tuple):
        return _cmp_scalar("==", a, b)
    if isinstance(a, str) and isinstance(b, str):
        return a in b
    return _cmp_scalar("==", a, b)


def _type_ok(op, v):
    return {"is_string": isinstance(v, str), "is_list": isinstance(v, list), "is_struct": isinstance(v, dict), "is_bool": isinstance(v, bool),
            "is_int": isinstance(v, int) and not isinstance(v, bool), "is_float": isinstance(v, float)}[op]


def _clause(c, scope, fails):
    k = c["k"]
    if k == "let":
        if "query" in c:
            vals, _ = _resolve(c["query"], scope)
            scope.vars[c["let"]] = vals
        else:
            scope.vars[c["let"]] = [c["value"]]
        return SKIP
    if k == "ref":
        if c["name"] not in scope.rules:
            raise GuardError("rule '%s' is not defined" % c["name"])
        st = scope.rules[c["name"]](scope)
        if c["not"]:
            st = {PASS: FAIL, FAIL: PASS, SKIP: SKIP}[st]
        if st == FAIL:
            fails.append("rule %s%s failed" % ("not " if c["not"] else "", c["name"]))
        return st
    if k == "when":
        if _cnf(c["cond"], scope) != PASS:
            return SKIP
        return _cnf(c["body"], scope, fails)
    if k == "block":
        vals, missing = _resolve(c["query"], scope)
        if not vals:
            if missing:
                fails.append("%s: path not found" % _qname(c["query"]))
                return FAIL
            return SKIP
        res = [_cnf(c["body"], scope.child(v), fails) for v in vals]
        res = [r for r in res if r != SKIP] or [SKIP]
        st = PASS if (any(r == PASS for r in res) if c["some"] else all(r == PASS for r in res)) else FAIL
        if res == [SKIP]:
            st = SKIP
        return st
    # comparison
    vals, missing = _resolve(c["query"], scope)
    op, neg = c["op"], c["not"]
    rhs = None
    if c["rhs"] is not None:
        if "value" in c["rhs"]:
            rhs = c["rhs"]["value"]
        else:
            rv, _m = _resolve(c["rhs"]["query"], scope)
            rhs = rv[0] if len(rv) == 1 else rv

    def one(v):
        if op in _UNARY:
            r = (True if op == "exists" else (v in ("", [], {}) and v is not None) if op == "empty" else _type_ok(op, v))
        elif op == "in":
            r = _in(v, rhs)
        elif op == "!=":
            r = not _cmp_scalar("==", v, rhs) if not isinstance(rhs, (re.Pattern, tuple)) else not _cmp_scalar("==", v, rhs)
        else:
            r = _cmp_scalar(op, v, rhs)
        return (not r) if neg else r
    if not vals:                                              # unresolved / empty query
        r = (op == "exists" and neg) or (op == "empty" and not neg)
        if op in ("empty",) and neg:
            r = False
        if not r:
            fails.append(c["msg"] or "%s: no value to evaluate" % _qname(c["query"]))
        return PASS if r else FAIL
    results = [one(v) for v in vals]
    if missing and op not in _UNARY:
        results.append(False)
    ok = any(results) if c["some"] else all(results)
    if not ok:
        fails.append(c["msg"] or "%s %s%s check failed" % (_qname(c["query"]), "not " if neg else "", op))
    return PASS if ok else FAIL


def _qname(q):
    s = q["var"] or ""
    for p in q["parts"]:
        s += ".%s" % (p[1] if p[0] in ("key", "idx") else "*" if p[0] == "all" else "[filter]")
    return s or "this"


def _cnf(cnf, scope, fails=None):
    fails = fails if fails is not None else []
    seen_pass = False
    for disj in cnf:
        best = SKIP
        local = []
        for c in disj:
            st = _clause(c, scope, local)
            if st == PASS:
                best = PASS
                break
            if st == FAIL:
                best = FAIL
        if best == FAIL:
            fails.extend(local)
            return FAIL
        seen_pass = seen_pass or best == PASS
    return PASS if seen_pass else SKIP


def evaluate(ast: dict, doc: dict) -> dict:
    """-> {"status": PASS|FAIL|SKIP, "rules": {name: status}, "messages": [..]} for one input document."""
    rules_ast = {r["name"]: r for r in ast["rules"]}
    memo: dict = {}
    fails_all: list = []

    def make(name):
        def run(scope):
            if name in memo:
                return memo[name]
            r = rules_ast[name]
            sc = _Scope(scope.this, dict(scope.vars), scope.rules)
            if r["when"] and _cnf(r["when"], sc) != PASS:
                memo[name] = SKIP
                return SKIP
            f: list = []
            st = _cnf(r["body"], sc, f)
            if st == FAIL:
                fails_all.extend(f or ["rule %s failed" % name])
            memo[name] = st
            return st
        return run
    scope = _Scope(doc, {}, {n: make(n) for n in rules_ast})
    for l in ast["lets"]:
        _clause(l, scope, [])
    per = {n: scope.rules[n](scope) for n in rules_ast}
    st = FAIL if FAIL in per.values() else PASS if PASS in per.values() else SKIP
    return {"status": st, "rules": per, "messages": fails_all}


def compliance(ast: dict, doc: dict):
    """-> (ComplianceType, annotation) for the Config evaluation of one configuration item."""
    r = evaluate(ast, doc)
    if r["status"] == FAIL:
        return "NON_COMPLIANT", ("; ".join(dict.fromkeys(r["messages"])) or "Guard policy failed")[:256]
    if r["status"] == PASS:
        return "COMPLIANT", ""
    return "NOT_APPLICABLE", ""
