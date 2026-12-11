# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""A small CEL-subset evaluator shared by the GCP security engines (Cloud Armor rules, Access Context Manager custom
access levels, IAP IAM conditions). Substrate-independent: stdlib only, no eval().

Supported: string/int/float/bool/null literals, lists, maps-by-attribute (a.b.c) and index (m['k']), operators
|| && ! == != < <= > >= in, parentheses, global functions (has, size, int, string, plus any the caller registers),
string methods (contains startsWith endsWith matches lower upper size trim), list/map macros exists/all.

Error semantics follow CEL's commutative absorption: `true || <error>` is true, `false && <error>` is false, otherwise an
error propagates. `matches()` returns False for a CelError at the top level via `evaluate(..., default=False)`.
"""
from __future__ import annotations

import re


class CelError(Exception):
    pass


class CelSyntaxError(CelError):
    pass


_TOK = re.compile(r"""\s*(?:
    (?P<num>\d+\.\d+|\d+)
  | (?P<str>'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")
  | (?P<id>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<op>\|\||&&|==|!=|<=|>=|[<>!()\[\]{},.:?])
)""", re.X)


def _tokens(src):
    pos, out = 0, []
    src = src.rstrip()
    while pos < len(src):
        m = _TOK.match(src, pos)
        if not m or m.end() == pos:
            raise CelSyntaxError("unexpected character at %d: %r" % (pos, src[pos:pos + 10]))
        pos = m.end()
        kind = m.lastgroup
        out.append((kind, m.group(kind)))
    return out


def _unescape(s):
    q, body = s[0], s[1:-1]
    return re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t", "r": "\r"}.get(m.group(1), m.group(1)), body)


class _P:
    def __init__(self, toks):
        self.t, self.i = toks, 0

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else (None, None)

    def eat(self, val=None):
        k, v = self.peek()
        if k is None or (val is not None and v != val):
            raise CelSyntaxError("expected %r, found %r" % (val, v))
        self.i += 1
        return k, v

    def parse(self):
        n = self.or_()
        if self.i != len(self.t):
            raise CelSyntaxError("unexpected %r" % (self.peek()[1],))
        return n

    def or_(self):
        n = self.and_()
        while self.peek()[1] == "||":
            self.eat()
            n = ("or", n, self.and_())
        return n

    def and_(self):
        n = self.rel()
        while self.peek()[1] == "&&":
            self.eat()
            n = ("and", n, self.rel())
        return n

    def rel(self):
        n = self.unary()
        k, v = self.peek()
        if v in ("==", "!=", "<", "<=", ">", ">=") or (k == "id" and v == "in"):
            self.eat()
            n = ("bin", v, n, self.unary())
        return n

    def unary(self):
        if self.peek()[1] == "!":
            self.eat()
            return ("not", self.unary())
        return self.postfix()

    def args(self, close):
        out = []
        while self.peek()[1] != close:
            out.append(self.or_())
            if self.peek()[1] == ",":
                self.eat()
        self.eat(close)
        return out

    def postfix(self):
        n = self.primary()
        while True:
            v = self.peek()[1]
            if v == ".":
                self.eat()
                _, name = self.eat()
                if self.peek()[1] == "(":
                    self.eat()
                    n = ("call", name, n, self.args(")"))
                else:
                    n = ("attr", n, name)
            elif v == "[":
                self.eat()
                idx = self.or_()
                self.eat("]")
                n = ("index", n, idx)
            else:
                return n

    def primary(self):
        k, v = self.peek()
        if k == "num":
            self.eat()
            return ("lit", float(v) if "." in v else int(v))
        if k == "str":
            self.eat()
            return ("lit", _unescape(v))
        if v == "(":
            self.eat()
            n = self.or_()
            self.eat(")")
            return n
        if v == "[":
            self.eat()
            return ("list", self.args("]"))
        if v == "{":
            self.eat()
            items = []
            while self.peek()[1] != "}":
                key = self.or_()
                self.eat(":")
                items.append((key, self.or_()))
                if self.peek()[1] == ",":
                    self.eat()
            self.eat("}")
            return ("map", items)
        if k == "id":
            self.eat()
            if v in ("true", "false"):
                return ("lit", v == "true")
            if v == "null":
                return ("lit", None)
            if self.peek()[1] == "(":
                self.eat()
                return ("fn", v, self.args(")"))
            return ("var", v)
        raise CelSyntaxError("unexpected %r" % (v,))


def compile_expr(src):
    """Parse once; raises CelSyntaxError on a malformed expression."""
    if not isinstance(src, str) or not src.strip():
        raise CelSyntaxError("empty expression")
    return _P(_tokens(src)).parse()


_MACROS = ("exists", "all")


def _ev(n, env, fns, local):
    t = n[0]
    if t == "lit":
        return n[1]
    if t == "list":
        return [_ev(x, env, fns, local) for x in n[1]]
    if t == "map":
        return {_ev(k, env, fns, local): _ev(v, env, fns, local) for k, v in n[1]}
    if t == "var":
        if n[1] in local:
            return local[n[1]]
        if n[1] in env:
            return env[n[1]]
        raise CelError("undeclared reference to '%s'" % n[1])
    if t == "attr":
        base = _ev(n[1], env, fns, local)
        if isinstance(base, dict) and n[2] in base:
            return base[n[2]]
        raise CelError("no such key: %s" % n[2])
    if t == "index":
        base, idx = _ev(n[1], env, fns, local), _ev(n[2], env, fns, local)
        if isinstance(base, dict):
            if idx in base:
                return base[idx]
            if isinstance(idx, str) and idx.lower() in base:
                return base[idx.lower()]
            raise CelError("no such key: %s" % (idx,))
        if isinstance(base, list) and isinstance(idx, int) and 0 <= idx < len(base):
            return base[idx]
        raise CelError("index out of range")
    if t == "not":
        v = _ev(n[1], env, fns, local)
        if not isinstance(v, bool):
            raise CelError("! needs a bool")
        return not v
    if t in ("or", "and"):
        want = t == "or"
        err = None
        for side in (n[1], n[2]):
            try:
                v = _ev(side, env, fns, local)
            except CelError as e:
                err = e
                continue
            if not isinstance(v, bool):
                err = CelError("%s needs bools" % t)
                continue
            if v == want:
                return want
        if err:
            raise err
        return not want
    if t == "bin":
        op = n[1]
        a, b = _ev(n[2], env, fns, local), _ev(n[3], env, fns, local)
        if op == "in":
            if isinstance(b, (list, dict, str)):
                return a in b
            raise CelError("'in' needs a list or map")
        if op == "==":
            return a == b
        if op == "!=":
            return a != b
        try:
            return {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]
        except TypeError:
            raise CelError("cannot compare %s and %s" % (type(a).__name__, type(b).__name__))
    if t == "fn":
        name, args = n[1], n[2]
        if name == "has":
            try:
                _ev(args[0], env, fns, local)
                return True
            except CelError:
                return False
        vals = [_ev(a, env, fns, local) for a in args]
        if name == "size":
            return len(vals[0])
        if name == "int":
            return int(vals[0])
        if name == "string":
            return str(vals[0])
        if name in fns:
            return fns[name](*vals)
        raise CelError("undeclared function '%s'" % name)
    if t == "call":
        name, target, args = n[1], n[2], n[3]
        if name in _MACROS and len(args) == 2 and args[0][0] == "var":
            coll = _ev(target, env, fns, local)
            seq = list(coll.keys()) if isinstance(coll, dict) else list(coll)
            hits = [_ev(args[1], env, fns, dict(local, **{args[0][1]: x})) for x in seq]
            return any(hits) if name == "exists" else all(hits)
        s = _ev(target, env, fns, local)
        vals = [_ev(a, env, fns, local) for a in args]
        if isinstance(s, str):
            if name == "contains":
                return vals[0] in s
            if name == "startsWith":
                return s.startswith(vals[0])
            if name == "endsWith":
                return s.endswith(vals[0])
            if name == "matches":
                try:
                    return re.search(vals[0], s) is not None
                except re.error as e:
                    raise CelError("invalid regex: %s" % e)
            if name == "lower":
                return s.lower()
            if name == "upper":
                return s.upper()
            if name == "trim":
                return s.strip()
        if "." + name in fns:           # caller-registered methods on any receiver (Org Policy resource.matchTag(...))
            return fns["." + name](s, *vals)
        if name == "size" and isinstance(s, (str, list, dict)):
            return len(s)
        raise CelError("no such overload: %s.%s" % (type(s).__name__, name))
    raise CelError("bad node %r" % (t,))


def evaluate(src_or_ast, env, fns=None, default=None):
    """Evaluate a compiled or textual expression. With `default` set, a CelError returns it (Cloud Armor: error == no match)."""
    ast = compile_expr(src_or_ast) if isinstance(src_or_ast, str) else src_or_ast
    try:
        return _ev(ast, env, fns or {}, {})
    except CelError:
        if default is not None:
            return default
        raise
