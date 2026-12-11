# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""Azure Policy rule engine (Nano / dev_server / unified-ingress core).

Evaluates real Azure Policy ``policyRule`` JSON (``if`` / ``then.effect``) against a resource's ARM
view. Used by ``AzureArm._policy_block`` (``deny`` effect, at create/update time) and
``AzureArm._policy_states`` (compliance over every existing resource).

Supported: ``allOf`` / ``anyOf`` / ``not``; conditions ``equals notEquals like notLike match
matchInsensitively notMatch contains notContains in notIn containsKey notContainsKey exists less
lessOrEquals greater greaterOrEquals``; ``field`` = type / name / location / kind / id / tags /
``tags['k']`` / ``tags.k`` / a full alias (``Microsoft.Storage/storageAccounts/supportsHttpsTrafficOnly``)
resolved against ``properties`` (``[*]`` = any element); ``value`` with ``[parameters('p')]``;
parameter ``defaultValue``; effects ``deny`` / ``audit`` / ``disabled``.

``count`` over an alias ending in ``[*]`` with an optional ``where`` IS evaluated.

Wave 3: effects ``append`` / ``modify`` / ``denyAction`` / ``manual`` and (with a related-resource lookup)
``auditIfNotExists`` / ``deployIfNotExists``; a small template-expression evaluator (``parameters field concat
toLower toUpper replace substring length if equals not and or empty contains resourceGroup subscription``
plus ``.member`` / ``[index]``); a per-leaf evaluation trace. Initiatives, exemptions, remediation tasks and
compliance rows live in ``core/azure_policy_ext_core.py``; built-ins in ``core/azure_policy_builtins.py``.

NOT modelled (kept honest): the value-count form and ``current()``, template functions outside the list above.

Pure python, no framework imports.
"""
from __future__ import annotations

import fnmatch
import re
import threading

_CTX = threading.local()          # the array element a ``count.where`` condition is currently evaluated against: (field prefix, element)

ALLOWED_LOCATIONS_ID = "e56962a6-4747-49cd-b67b-bf8b01975c4c"
ALLOWED_TYPES_ID = "a08ec900-254a-4555-9bf5-e42af04b5c5c"
NOT_ALLOWED_TYPES_ID = "6c112d4e-5bc7-47ae-a041-ea2d9dccd749"
REQUIRE_TAG_ID = "871b6d14-10aa-478d-b590-94f262ecfa99"
REQUIRE_TAG_VALUE_ID = "1e30110a-5ceb-460c-a204-c1c3969c6d62"
SECURE_TRANSFER_ID = "404c3081-a854-4457-ae30-26a93ef643f9"

SUPPORTED_EFFECTS = ("deny", "audit", "disabled", "append", "modify", "denyaction", "manual")
RELATED_EFFECTS = ("auditifnotexists", "deployifnotexists")


class Unsupported(Exception):
    pass


def _builtin(guid, name, desc, params, rule, mode="Indexed"):
    return {
        "id": f"/providers/Microsoft.Authorization/policyDefinitions/{guid}", "name": guid,
        "type": "Microsoft.Authorization/policyDefinitions",
        "properties": {"policyType": "BuiltIn", "mode": mode, "displayName": name, "description": desc,
                       "parameters": params, "policyRule": rule},
    }


BUILTINS = {b["name"]: b for b in [
    _builtin(ALLOWED_LOCATIONS_ID, "Allowed locations", "Restricts the locations your organization can specify when deploying resources.",
             {"listOfAllowedLocations": {"type": "Array", "metadata": {"displayName": "Allowed locations"}}},
             {"if": {"not": {"field": "location", "in": "[parameters('listOfAllowedLocations')]"}}, "then": {"effect": "deny"}}),
    _builtin(ALLOWED_TYPES_ID, "Allowed resource types", "Restricts the resource types that can be deployed.",
             {"listOfResourceTypesAllowed": {"type": "Array", "metadata": {"displayName": "Allowed resource types"}}},
             {"if": {"not": {"field": "type", "in": "[parameters('listOfResourceTypesAllowed')]"}}, "then": {"effect": "deny"}}),
    _builtin(NOT_ALLOWED_TYPES_ID, "Not allowed resource types", "Restricts the resource types that cannot be deployed.",
             {"listOfResourceTypesNotAllowed": {"type": "Array", "metadata": {"displayName": "Not allowed resource types"}}},
             {"if": {"field": "type", "in": "[parameters('listOfResourceTypesNotAllowed')]"}, "then": {"effect": "deny"}}),
    _builtin(REQUIRE_TAG_ID, "Require a tag on resources", "Enforces existence of a tag.",
             {"tagName": {"type": "String", "metadata": {"displayName": "Tag name"}}},
             {"if": {"field": "[concat('tags[', parameters('tagName'), ']')]", "exists": "false"}, "then": {"effect": "deny"}}),
    _builtin(REQUIRE_TAG_VALUE_ID, "Require a tag and its value on resources", "Enforces a required tag and its value.",
             {"tagName": {"type": "String", "metadata": {"displayName": "Tag name"}},
              "tagValue": {"type": "String", "metadata": {"displayName": "Tag value"}}},
             {"if": {"not": {"field": "[concat('tags[', parameters('tagName'), ']')]", "equals": "[parameters('tagValue')]"}},
              "then": {"effect": "deny"}}),
    _builtin(SECURE_TRANSFER_ID, "Secure transfer to storage accounts should be enabled",
             "Audit requirement of Secure transfer in your storage account.",
             {"effect": {"type": "String", "defaultValue": "Audit", "allowedValues": ["Audit", "Deny", "Disabled"]}},
             {"if": {"allOf": [{"field": "type", "equals": "Microsoft.Storage/storageAccounts"},
                               {"field": "Microsoft.Storage/storageAccounts/supportsHttpsTrafficOnly", "equals": "false"}]},
              "then": {"effect": "[parameters('effect')]"}}),
]}


try:                                                    # wave 3: the labelled Vyomi subset of built-ins (core/azure_policy_builtins.py)
    from core import azure_policy_builtins as _bi
except ImportError:                                     # Pyodide flat layout
    import azure_policy_builtins as _bi                 # type: ignore
for _k, _v in _bi.definitions().items():
    BUILTINS.setdefault(_k, _v)
BUILTIN_SETS = _bi.sets()


def guid_of(definition_id: str) -> str:
    return str(definition_id or "").rstrip("/").split("/")[-1].lower()


def find_definition(state: dict, sub: str, definition_id: str):
    """Built-in by GUID, else a custom definition stored in ARM state. ``None`` if unknown."""
    g = guid_of(definition_id)
    for k, v in BUILTINS.items():
        if k.lower() == g:
            return v
    for r in state.values():
        if r.get("_type", "").lower() == "microsoft.authorization/policydefinitions" and r.get("name", "").lower() == g \
                and r.get("_sub") in (sub, None):
            return r
    return None


def _params(defn: dict, assignment: dict) -> dict:
    out = {}
    for n, spec in ((defn.get("properties") or {}).get("parameters") or {}).items():
        if isinstance(spec, dict) and "defaultValue" in spec:
            out[n.lower()] = spec["defaultValue"]
    for n, spec in ((assignment.get("properties") or {}).get("parameters") or {}).items():
        out[n.lower()] = spec.get("value") if isinstance(spec, dict) else spec
    return out


_TOK = re.compile(r"\s*(?:('(?:[^']|'')*')|(-?\d+(?:\.\d+)?)|([A-Za-z_][A-Za-z0-9_]*)|(.))")


def _tokens(src):
    out, i = [], 0
    while i < len(src):
        m = _TOK.match(src, i)
        if not m:
            break
        i = m.end()
        if m.group(1) is not None:
            out.append(("s", m.group(1)[1:-1].replace("''", "'")))
        elif m.group(2) is not None:
            out.append(("n", float(m.group(2)) if "." in m.group(2) else int(m.group(2))))
        elif m.group(3) is not None:
            out.append(("id", m.group(3)))
        elif m.group(4).strip():
            out.append(("p", m.group(4)))
    return out


def _fn_call(name, args, params):
    n = name.lower()
    ctx_res = getattr(_CTX, "res", None) or {}
    if n == "parameters":
        return params.get(str(args[0]).lower())
    if n == "field":
        return _resolve(str(args[0]), ctx_res)[1]
    if n == "concat":
        if args and all(isinstance(a, list) for a in args):
            return [x for a in args for x in a]
        return "".join("" if a is None else str(a) for a in args)
    if n == "tolower":
        return str(args[0]).lower()
    if n == "toupper":
        return str(args[0]).upper()
    if n == "replace":
        return str(args[0]).replace(str(args[1]), str(args[2]))
    if n == "substring":
        a = str(args[0])
        st = int(args[1])
        return a[st:] if len(args) < 3 else a[st:st + int(args[2])]
    if n == "length":
        return len(args[0] or "")
    if n == "empty":
        return not args[0]
    if n == "contains":
        if isinstance(args[0], list):
            return str(args[1]).lower() in [str(x).lower() for x in args[0]]
        if isinstance(args[0], dict):
            return any(k.lower() == str(args[1]).lower() for k in args[0])
        return str(args[1]).lower() in str(args[0]).lower()
    if n == "if":
        return args[1] if args[0] else args[2]
    if n == "equals":
        return args[0] == args[1]
    if n == "not":
        return not args[0]
    if n == "and":
        return all(args)
    if n == "or":
        return any(args)
    if n == "string":
        return str(args[0])
    if n == "int":
        return int(args[0])
    if n == "split":
        return str(args[0]).split(str(args[1]))
    if n == "first":
        return (args[0] or [None])[0]
    if n == "resourcegroup":
        return getattr(_CTX, "rg", None) or {"name": ctx_res.get("_rg") or "", "tags": {}, "location": ""}
    if n == "subscription":
        return {"subscriptionId": getattr(_CTX, "sub", "") or "", "displayName": "Vyomi subscription"}
    raise Unsupported(f"template function {name}()")


def _eval_expr(tokens, params):
    pos = [0]

    def peek():
        return tokens[pos[0]] if pos[0] < len(tokens) else (None, None)

    def take():
        t = peek()
        pos[0] += 1
        return t

    def primary():
        k, v = take()
        if k in ("s", "n"):
            val = v
        elif k == "id":
            if peek() == ("p", "("):
                take()
                args = []
                while peek() != ("p", ")"):
                    if peek() == (None, None):
                        raise Unsupported("unbalanced template expression")
                    args.append(primary())
                    if peek() == ("p", ","):
                        take()
                take()
                val = _fn_call(v, args, params)
            elif v.lower() in ("true", "false"):
                val = v.lower() == "true"
            else:
                raise Unsupported(f"template expression term {v}")
        else:
            raise Unsupported("template expression")
        while peek() in (("p", "."), ("p", "[")):
            if take()[1] == ".":
                _, name = take()
                val = next((x for kk, x in val.items() if kk.lower() == str(name).lower()), None) if isinstance(val, dict) else None
            else:
                idx = primary()
                take()
                if isinstance(val, dict):
                    val = next((x for kk, x in val.items() if kk.lower() == str(idx).lower()), None)
                elif isinstance(val, list) and isinstance(idx, int) and -len(val) <= idx < len(val):
                    val = val[idx]
                else:
                    val = None
        return val
    out = primary()
    if pos[0] != len(tokens):
        raise Unsupported("template expression")
    return out


def _subst(v, params):
    if isinstance(v, str) and v.startswith("[") and v.endswith("]"):
        if v.startswith("[["):
            return v[1:]
        return _eval_expr(_tokens(v[1:-1]), params)
    return v


def _tag_lookup(tags: dict, name: str):
    for k, val in (tags or {}).items():
        if k.lower() == name.lower():
            return True, val
    return False, None


def _resolve(field: str, res: dict):
    """-> (exists, value-or-list). ``[*]`` aliases return a list of values."""
    f = field.strip()
    low = f.lower()
    el = getattr(_CTX, "elem", None)
    if el is not None and low.startswith(el[0].lower() + "."):       # inside count.where: fields of the element being counted
        cur = el[1]
        for seg in f[len(el[0]) + 1:].split("."):
            hit = next((k for k in cur if k.lower() == seg.lower()), None) if isinstance(cur, dict) else None
            if hit is None and isinstance(cur, dict) and isinstance(cur.get("properties"), dict):       # ARM nests child fields under properties
                hit, cur = next((k for k in cur["properties"] if k.lower() == seg.lower()), None), cur["properties"]
            if hit is None:
                return False, None
            cur = cur[hit]
        return True, cur
    props = res.get("properties") or {}
    if low in ("type", "name", "location", "kind", "id"):
        v = res.get(low)
        return (v is not None), v
    if low == "fullname":
        return True, res.get("name")
    if low == "tags":
        return True, res.get("tags") or {}
    m = re.match(r"^tags(?:\['([^']+)'\]|\[\"([^\"]+)\"\]|\.(.+))$", f, re.I)
    if m:
        return _tag_lookup(res.get("tags"), m.group(1) or m.group(2) or m.group(3))
    if low.startswith("identity."):
        cur = res.get("identity") or {}
        path = f.split(".")[1:]
    else:
        # Full alias: Namespace/type[/sub]/path.to.prop -> strip leading Namespace/type segments.
        rest = f
        if "/" in f:
            segs = f.split("/")
            # namespace + type segment(s) + final property path
            rest = segs[-1]
        elif low.startswith("properties."):
            rest = f[len("properties."):]
        cur = props
        path = rest.split(".")
    vals = [cur]
    exists = True
    for seg in path:
        nxt = []
        star = seg.endswith("[*]")
        key = seg[:-3] if star else seg
        for c in vals:
            if isinstance(c, dict):
                hit = next((k for k in c if k.lower() == key.lower()), None)
                if hit is None:
                    continue
                v = c[hit]
                if star and isinstance(v, list):
                    nxt.extend(v)
                else:
                    nxt.append(v)
        if not nxt:
            exists = False
            vals = []
            break
        vals = nxt
    if not exists:
        return False, None
    if any(s.endswith("[*]") for s in path):
        return True, vals
    return True, vals[0]


def _norm(v):
    if isinstance(v, str):
        lv = v.lower()
        if lv in ("true", "false"):
            return lv == "true"
    return v


def _cmp(op: str, lhs, rhs, exists=True):
    if op == "exists":
        want = str(rhs).lower() == "true" if not isinstance(rhs, bool) else rhs
        return bool(exists) == want
    if op in ("equals", "notequals"):
        a, b = _norm(lhs), _norm(rhs)
        eq = (a.lower() == b.lower()) if isinstance(a, str) and isinstance(b, str) else a == b
        return eq if op == "equals" else not eq
    if op in ("like", "notlike"):
        hit = isinstance(lhs, str) and fnmatch.fnmatchcase(lhs.lower(), str(rhs).lower())
        return hit if op == "like" else not hit
    if op in ("match", "matchinsensitively", "notmatch", "notmatchinsensitively"):
        pat = "^" + "".join("[0-9]" if c == "#" else "[A-Za-z]" if c == "?" else "." if c == "." else re.escape(c) for c in str(rhs)) + "$"
        hit = bool(re.match(pat, str(lhs), re.I if "insens" in op else 0))
        return not hit if op.startswith("not") else hit
    if op in ("contains", "notcontains"):
        if isinstance(lhs, (list, tuple)):
            hit = any(str(x).lower() == str(rhs).lower() for x in lhs)
        else:
            hit = str(rhs).lower() in str(lhs).lower()
        return hit if op == "contains" else not hit
    if op in ("in", "notin"):
        coll = rhs if isinstance(rhs, list) else []
        hit = any(str(x).lower() == str(lhs).lower() for x in coll)
        return hit if op == "in" else not hit
    if op in ("containskey", "notcontainskey"):
        hit = isinstance(lhs, dict) and any(k.lower() == str(rhs).lower() for k in lhs)
        return hit if op == "containskey" else not hit
    if op in ("less", "lessorequals", "greater", "greaterorequals"):
        try:
            a, b = float(lhs), float(rhs)
        except (TypeError, ValueError):
            a, b = str(lhs), str(rhs)
        return {"less": a < b, "lessorequals": a <= b, "greater": a > b, "greaterorequals": a >= b}[op]
    raise Unsupported(f"operator {op}")


_OPS = ("equals", "notEquals", "like", "notLike", "match", "matchInsensitively", "notMatch", "notMatchInsensitively",
        "contains", "notContains", "in", "notIn", "containsKey", "notContainsKey", "exists", "less", "lessOrEquals",
        "greater", "greaterOrEquals")


def _count(spec, res: dict, params: dict) -> int:
    """``count`` expression, field form: {"field": "<alias>[*]", "where": <condition>} -> number of array elements satisfying ``where``."""
    if not isinstance(spec, dict) or not isinstance(spec.get("field"), str) or not spec["field"].endswith("[*]"):
        raise Unsupported("count (only the field form over an alias ending in [*] is evaluated)")
    exists, vals = _resolve(spec["field"], res)
    if not exists:
        return 0
    n = 0
    for e in vals if isinstance(vals, list) else [vals]:
        if "where" not in spec:
            n += 1
            continue
        prev = getattr(_CTX, "elem", None)
        _CTX.elem = (spec["field"], e)
        try:
            if eval_condition(spec["where"], res, params):
                n += 1
        finally:
            _CTX.elem = prev
    return n


def _leaf(trace_item, result):
    t = getattr(_CTX, "trace", None)
    if t is not None:
        t.append({**trace_item, "result": "True" if result else "False"})
    return result


def eval_condition(cond, res: dict, params: dict) -> bool:
    if not isinstance(cond, dict):
        raise Unsupported("condition")
    if "allOf" in cond:
        return all([eval_condition(c, res, params) for c in cond["allOf"]]) if getattr(_CTX, "trace", None) is not None \
            else all(eval_condition(c, res, params) for c in cond["allOf"])
    if "anyOf" in cond:
        return any([eval_condition(c, res, params) for c in cond["anyOf"]]) if getattr(_CTX, "trace", None) is not None \
            else any(eval_condition(c, res, params) for c in cond["anyOf"])
    if "not" in cond:
        return not eval_condition(cond["not"], res, params)
    op = next((o for o in _OPS if o in cond), None)
    if op is None:
        raise Unsupported("condition operator")
    if "count" in cond:
        n = _count(cond["count"], res, params)
        rhs = _subst(cond[op], params)
        return _leaf({"expressionKind": "Count", "expression": f"count({cond['count'].get('field')})", "expressionValue": n,
                      "targetValue": rhs, "operator": op}, _cmp(op.lower(), n, rhs))
    if isinstance(cond.get("field"), dict):
        raise Unsupported("count")
    rhs = _subst(cond[op], params)
    if "field" in cond:
        fld = _subst(cond["field"], params)
        exists, lhs = _resolve(str(fld), res)
        info = {"expressionKind": "Field", "expression": str(fld), "path": str(fld), "expressionValue": lhs, "targetValue": rhs, "operator": op}
        if isinstance(lhs, list) and op not in ("contains", "notContains", "in", "notIn") and "[*]" in str(fld):
            # alias[*] with a scalar operator: every element must satisfy (Azure semantics for [*])
            return _leaf(info, all(_cmp(op.lower(), x, rhs) for x in lhs) if lhs else _cmp(op.lower(), None, rhs, False))
        return _leaf(info, _cmp(op.lower(), lhs, rhs, exists))
    if "value" in cond:
        val = _subst(cond["value"], params)
        return _leaf({"expressionKind": "Value", "expression": str(cond["value"]), "expressionValue": val, "targetValue": rhs, "operator": op},
                     _cmp(op.lower(), val, rhs))
    raise Unsupported("condition without field/value")


def effect_of(rule: dict, params: dict) -> str:
    eff = _subst(((rule or {}).get("then") or {}).get("effect"), params)
    return str(eff or "").lower()


def evaluate(defn: dict, assignment: dict, res: dict, related=None, ctx: dict | None = None):
    """-> (state, effect), state in 'Compliant' | 'NonCompliant' | 'Unsupported' | 'Disabled' | 'Unknown' (manual).

    ``related(details, res) -> [resource views]`` lets ``auditIfNotExists`` / ``deployIfNotExists`` look up the related resources
    (supplied by core/azure_policy_ext_core.py); without it those effects stay ``Unsupported``. ``ctx`` = {"rg": {...}, "sub": id, "trace": [] }."""
    rule = (defn.get("properties") or {}).get("policyRule") or {}
    params = _params(defn, assignment)
    ctx = ctx or {}
    prev = (getattr(_CTX, "res", None), getattr(_CTX, "rg", None), getattr(_CTX, "sub", None), getattr(_CTX, "trace", None))
    _CTX.res, _CTX.rg, _CTX.sub, _CTX.trace = res, ctx.get("rg"), ctx.get("sub"), ctx.get("trace")
    try:
        eff = effect_of(rule, params)
        if eff == "disabled":
            return "Disabled", eff
        if eff in RELATED_EFFECTS and related is None:
            return "Unsupported", eff
        if eff not in SUPPORTED_EFFECTS and eff not in RELATED_EFFECTS:
            return "Unsupported", eff
        matched = eval_condition(rule.get("if") or {}, res, params)
        if eff == "manual":
            return ("Unknown" if matched else "Compliant"), eff
        if eff in ("append", "modify") and matched:
            return ("NonCompliant" if write_changes(rule, params, res, eff) else "Compliant"), eff
        if eff == "denyaction":
            return "Compliant", eff            # denyAction never reports non-compliance; it blocks the action (see delete_denied)
        if eff in RELATED_EFFECTS and matched:
            details = _details(rule, params)
            exist = related(details, res)
            ok = False
            cond = details.get("existenceCondition")
            for r in exist:
                _CTX.trace = None              # the related resource's own trace is not the outer one
                if cond is None or _eval_related(cond, r, res, params):
                    ok = True
                    break
            _CTX.trace = ctx.get("trace")
            return ("Compliant" if ok else "NonCompliant"), eff
    except Unsupported:
        return "Unsupported", ""
    finally:
        _CTX.res, _CTX.rg, _CTX.sub, _CTX.trace = prev
    return ("NonCompliant" if matched else "Compliant"), eff


def _details(rule, params):
    d = (rule.get("then") or {}).get("details")
    return _deep_subst(d, params) if isinstance(d, dict) else {}


def _deep_subst(v, params):
    """Substitute ``[parameters(...)]`` / ``[field(...)]`` expressions inside details (existenceCondition keeps its expressions)."""
    if isinstance(v, dict):
        return {k: (x if k in ("existenceCondition", "deployment", "operations") else _deep_subst(x, params)) for k, x in v.items()}
    if isinstance(v, list):
        return [_deep_subst(x, params) for x in v]
    try:
        return _subst(v, params)
    except Unsupported:
        return v


def _eval_related(cond, related_res, outer, params):
    """existenceCondition: ``field`` resolves against the related resource, ``[field()]`` on the right against the evaluated resource."""
    res_prev = getattr(_CTX, "res", None)
    _CTX.res = outer
    try:
        return eval_condition(cond, related_res, params)
    finally:
        _CTX.res = res_prev


def write_changes(rule, params, res, eff):
    """The write-time changes an ``append`` / ``modify`` effect asks for and the resource does not yet have:
    [{"field"/"operation", "value"}]. Empty when already satisfied."""
    prev = getattr(_CTX, "res", None)
    _CTX.res = res
    out = []
    try:
        details = (rule.get("then") or {}).get("details")
        if eff == "append":
            for d in details if isinstance(details, list) else []:
                f, v = _subst(d.get("field"), params), _subst(d.get("value"), params)
                exists, cur = _resolve(str(f), res)
                if not exists or _norm(cur) != _norm(v):
                    out.append({"operation": "append", "field": str(f), "value": v})
        else:
            for o in (details or {}).get("operations") or []:
                f, v = _subst(o.get("field"), params), _subst(o.get("value"), params) if "value" in o else None
                op = str(o.get("operation") or "addOrReplace").lower()
                exists, cur = _resolve(str(f), res)
                if op == "add" and not exists or op == "addorreplace" and (not exists or _norm(cur) != _norm(v)) or op == "remove" and exists:
                    out.append({"operation": o.get("operation") or "addOrReplace", "field": str(f), "value": v})
    finally:
        _CTX.res = prev
    return out


def apply_changes(payload: dict, changes: list):
    """Write ``write_changes`` results into an ARM PUT payload (tags / location / properties via the alias's last path)."""
    for c in changes:
        f, op, v = c["field"], str(c["operation"]).lower(), c.get("value")
        m = re.match(r"^tags(?:\['([^']+)'\]|\[\"([^\"]+)\"\]|\.(.+))$", f, re.I)
        if m:
            tag = m.group(1) or m.group(2) or m.group(3)
            tags = payload.setdefault("tags", {})
            if op == "remove":
                tags.pop(tag, None)
            else:
                tags[tag] = v
            continue
        if f.lower() in ("location", "kind"):
            payload[f.lower()] = v
            continue
        path = (f.split("/")[-1] if "/" in f else f).replace("properties.", "", 1).split(".")
        cur = payload.setdefault("properties", {})
        for seg in path[:-1]:
            cur = cur.setdefault(seg, {})
        if op == "remove":
            cur.pop(path[-1], None)
        else:
            cur[path[-1]] = v


def validate_definition(payload: dict):
    """-> error message or None. Rejects structurally invalid rules at PUT time."""
    props = (payload or {}).get("properties") or {}
    rule = props.get("policyRule")
    if rule is None:
        return None
    if not isinstance(rule, dict) or "if" not in rule or "then" not in ((rule or {})) or "effect" not in (rule.get("then") or {}):
        return "The policy definition 'policyRule' must contain 'if' and 'then.effect'."
    return None


def scope_of(rec: dict):
    return rec.get("_sub"), rec.get("_rg")


def resource_view(rec: dict) -> dict:
    return {k: v for k, v in rec.items() if not k.startswith("_")} | {"type": rec.get("_type") or rec.get("type")}
