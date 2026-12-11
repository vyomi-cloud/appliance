# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""Azure Policy behaviour beyond single definitions (substrate-free; Nano / dev_server / unified-ingress).

Builds on ``core/azure_policy_core.py`` (rule engine + effects) and ``core/azure_policy_builtins.py`` (labelled Vyomi subset of built-ins).

  * initiatives            ``Microsoft.Authorization/policySetDefinitions`` (parameters, ``policyDefinitionGroups``, per-reference parameters),
                           built-in sets by GUID; assignments of an initiative expand to one item per referenced definition
  * exemptions             ``Microsoft.Authorization/policyExemptions`` (Waiver / Mitigated, ``expiresOn``, reference ids; subscription, resource group
                           and resource scope); an unexpired exemption turns the row ``Exempt`` and lifts enforcement
  * compliance             ``Microsoft.PolicyInsights/policyStates`` ``latest|default`` ``queryResults`` (``$filter`` ``$top`` ``$select``
                           ``$expand=PolicyEvaluationDetails``), ``summarize``, ``triggerEvaluation``, ``policyEvents``; per-assignment and per-resource scopes;
                           non-compliance reasons from the evaluation trace, assignment ``nonComplianceMessages``
  * enforcement            ``append`` / ``modify`` change the PUT payload, ``deny`` blocks, ``denyAction`` blocks DELETE
  * remediation tasks      ``Microsoft.PolicyInsights/remediations`` (create/list/get/delete/cancel): ``modify`` edits the resource, ``deployIfNotExists`` PUTs
                           the resources of the recorded deployment template (the template + per-resource status are kept on the task: ``listDeployments``)
  * Vyomi evaluate action  ``POST .../policyDefinitions|policySetDefinitions/{name}/vyomiEvaluate`` tests a policy against a sample resource

Honest limits: ``deployIfNotExists`` is not triggered automatically at create time (a remediation task runs it); the template executor PUTs
literal template resources (no ``dependsOn`` ordering, nested/linked templates); ``manual`` has no attestations (state ``Unknown``);
evaluation is live over the stored state, not a scheduled scan.
"""
from __future__ import annotations

import datetime
import re
import uuid

try:
    from core import azure_policy_core as pe
    from core import azure_security_core as sec
except ImportError:                                     # Pyodide flat layout
    import azure_policy_core as pe                      # type: ignore
    import azure_security_core as sec                   # type: ignore

AUTH = "Microsoft.Authorization"
T_ASSIGN = "microsoft.authorization/policyassignments"
T_SET = "microsoft.authorization/policysetdefinitions"
T_DEF = "microsoft.authorization/policydefinitions"
T_EXEMPT = "microsoft.authorization/policyexemptions"
T_REM = "microsoft.policyinsights/remediations"
HIDDEN_PREFIXES = ("microsoft.policyinsights/", T_EXEMPT)
RG_TYPE = "Microsoft.Resources/subscriptions/resourceGroups"
SUB_TYPE = "Microsoft.Resources/subscriptions"
_NS = uuid.UUID("6f1d5a52-4f0e-4c61-9f6f-76796f6d6964")


def _ok(body, status=200):
    return {"status": status, "headers": {}, "body": body}


def _err(status, code, message):
    return {"status": status, "headers": {}, "body": {"error": {"code": code, "message": message}}}


def _now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _parse_time(v):
    try:
        return datetime.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None


# ── definitions / sets ───────────────────────────────────────────────────────────────────────────
def find_set(state, sub, set_id):
    g = pe.guid_of(set_id)
    for k, v in pe.BUILTIN_SETS.items():
        if k.lower() == g:
            return v
    for r in state.values():
        if isinstance(r, dict) and str(r.get("_type", "")).lower() == T_SET and str(r.get("name", "")).lower() == g and r.get("_sub") in (sub, None):
            return r
    return None


def _is_set_id(i):
    return "/policysetdefinitions/" in str(i or "").lower()


def validate_set(state, sub, payload):
    """-> error message or None."""
    pr = (payload or {}).get("properties") or {}
    refs = pr.get("policyDefinitions")
    if not isinstance(refs, list) or not refs:
        return "The policy set definition must contain a non-empty 'policyDefinitions' array."
    groups = pr.get("policyDefinitionGroups") or []
    gnames = [g.get("name") for g in groups if isinstance(g, dict)]
    if len(set(gnames)) != len(gnames) or any(not n for n in gnames):
        return "'policyDefinitionGroups' names must be unique and non-empty."
    seen, params = set(), {k.lower() for k in (pr.get("parameters") or {})}
    for i, ref in enumerate(refs):
        if not isinstance(ref, dict) or not ref.get("policyDefinitionId"):
            return f"policyDefinitions[{i}] must have a 'policyDefinitionId'."
        if pe.find_definition(state, sub, ref["policyDefinitionId"]) is None:
            return f"The policy definition '{ref['policyDefinitionId']}' referenced by policyDefinitions[{i}] was not found."
        rid = ref.get("policyDefinitionReferenceId") or f"{pe.guid_of(ref['policyDefinitionId'])}_{i}"
        if rid in seen:
            return f"Duplicate policyDefinitionReferenceId '{rid}'."
        seen.add(rid)
        ref.setdefault("policyDefinitionReferenceId", rid)
        for gn in ref.get("groupNames") or []:
            if gn not in gnames:
                return f"policyDefinitions[{i}] references the undefined group '{gn}'."
        for pname, spec in (ref.get("parameters") or {}).items():
            v = spec.get("value") if isinstance(spec, dict) else None
            for used in re.findall(r"parameters\('([^']+)'\)", v) if isinstance(v, str) else []:
                if used.lower() not in params:
                    return f"policyDefinitions[{i}] parameter '{pname}' uses the undefined set parameter '{used}'."
    return None


def validate_assignment(state, sub, payload):
    """-> (status, code, message) or None. Initiative assignments are fully validated; definition assignments only when found."""
    pr = (payload or {}).get("properties") or {}
    did = pr.get("policyDefinitionId")
    if pr.get("enforcementMode") not in (None, "Default", "DoNotEnforce"):
        return 400, "InvalidPolicyAssignment", "enforcementMode must be 'Default' or 'DoNotEnforce'."
    ncm = pr.get("nonComplianceMessages")
    target = None
    if _is_set_id(did):
        target = find_set(state, sub, did)
        if target is None:
            return 404, "PolicySetDefinitionNotFound", f"The policy set definition '{did}' could not be found."
    elif did:
        target = pe.find_definition(state, sub, did)
    if ncm is not None:
        if not isinstance(ncm, list) or any(not isinstance(m, dict) or not str(m.get("message") or "").strip() for m in ncm):
            return 400, "InvalidPolicyAssignment", "nonComplianceMessages must be an array of objects with a non-empty 'message'."
        refs = {r.get("policyDefinitionReferenceId") for r in ((target or {}).get("properties") or {}).get("policyDefinitions") or []}
        for m in ncm:
            if m.get("policyDefinitionReferenceId") and target is not None and m["policyDefinitionReferenceId"] not in refs:
                return 400, "InvalidPolicyAssignment", f"nonComplianceMessages references the unknown policyDefinitionReferenceId '{m['policyDefinitionReferenceId']}'."
    if target is not None:
        declared = {k.lower(): v for k, v in ((target.get("properties") or {}).get("parameters") or {}).items()}
        for k, spec in (pr.get("parameters") or {}).items():
            if k.lower() not in declared:
                return 400, "UnknownPolicyParameter", f"The policy parameter '{k}' is not defined by '{(target.get('properties') or {}).get('displayName') or target.get('name')}'."
            allowed = (declared[k.lower()] or {}).get("allowedValues")
            val = spec.get("value") if isinstance(spec, dict) else spec
            if allowed and not isinstance(val, list) and val not in allowed and str(val).lower() not in [str(a).lower() for a in allowed]:
                return 400, "InvalidPolicyParameter", f"The value '{val}' of parameter '{k}' is not one of the allowed values: {', '.join(map(str, allowed))}."
        if _is_set_id(did):
            for k, spec in declared.items():
                if "defaultValue" not in (spec or {}) and k not in {x.lower() for x in (pr.get("parameters") or {})}:
                    return 400, "MissingPolicyParameter", f"The policy parameter '{k}' has no default value and must be supplied by the assignment."
    return None


# ── expansion: assignment -> items ───────────────────────────────────────────────────────────────
def expand(state, sub, a):
    """-> [{ref, defn, params{name:{value}}, groups, defid, set}]; empty when the target is missing."""
    pr = a.get("properties") or {}
    did = pr.get("policyDefinitionId")
    if _is_set_id(did):
        st = find_set(state, sub, did)
        if st is None:
            return []
        sp = st.get("properties") or {}
        values = {}
        for n, spec in (sp.get("parameters") or {}).items():
            if isinstance(spec, dict) and "defaultValue" in spec:
                values[n.lower()] = spec["defaultValue"]
        for n, spec in (pr.get("parameters") or {}).items():
            values[n.lower()] = spec.get("value") if isinstance(spec, dict) else spec
        out = []
        for ref in sp.get("policyDefinitions") or []:
            d = pe.find_definition(state, sub, ref.get("policyDefinitionId"))
            if d is None:
                continue
            params = {}
            for pn, spec in (ref.get("parameters") or {}).items():
                v = spec.get("value") if isinstance(spec, dict) else spec
                try:
                    v = pe._subst(v, values)
                except pe.Unsupported:
                    pass
                params[pn] = {"value": v}
            out.append({"ref": ref.get("policyDefinitionReferenceId"), "defn": d, "params": params, "groups": list(ref.get("groupNames") or []),
                        "defid": ref.get("policyDefinitionId"), "set": st})
        return out
    d = pe.find_definition(state, sub, did)
    if d is None:
        return []
    return [{"ref": None, "defn": d, "params": pr.get("parameters") or {}, "groups": [], "defid": did, "set": None}]


def _pseudo(it):
    return {"properties": {"parameters": it["params"]}}


def _effect_name(it):
    rule = (it["defn"].get("properties") or {}).get("policyRule") or {}
    try:
        return pe.effect_of(rule, pe._params(it["defn"], _pseudo(it)))
    except pe.Unsupported:
        return ""


# ── resources ────────────────────────────────────────────────────────────────────────────────────
_SKIP_PREFIX = ("microsoft.authorization", "microsoft.security/", "microsoft.securityinsights", "microsoft.policyinsights", "microsoft.resources/")


def view_of(rec):
    return {"id": rec.get("id"), "type": rec.get("_type") or rec.get("type"), "name": rec.get("name"), "location": rec.get("location"),
            "kind": rec.get("kind"), "tags": rec.get("tags") or {}, "properties": rec.get("properties") or {}, "sku": rec.get("sku"),
            "identity": rec.get("identity"), "_rg": rec.get("_rg")}


def candidates(state, sub, rg=None, only_id=None):
    """[(rec_or_None, view, kind)] kind in resource | rg | subscription."""
    out = []
    for key, rec in list(state.items()):
        if not isinstance(rec, dict) or rec.get("_sub") != sub or "/__event__/" in key or key.rsplit("/", 1)[-1].startswith("__"):
            continue
        rtype = str(rec.get("_type") or "").lower()
        if not rtype:
            continue
        if rtype == "microsoft.resources/resourcegroups":
            if rg is None or str(rec.get("name") or "").lower() == rg.lower():
                v = view_of(rec)
                v["type"] = RG_TYPE
                if not only_id or only_id.lower() == str(rec.get("id") or "").lower():
                    out.append((rec, v, "rg"))
            continue
        if rtype.startswith(_SKIP_PREFIX) or (rg and (rec.get("_rg") or "").lower() != rg.lower()):
            continue
        if only_id and not str(rec.get("id") or "").lower().startswith(only_id.lower()):
            continue
        out.append((rec, view_of(rec), "resource"))
    if rg is None and (not only_id or only_id.lower() == f"/subscriptions/{sub}".lower()):
        out.append((None, {"id": f"/subscriptions/{sub}", "type": SUB_TYPE, "name": sub, "location": None, "kind": None, "tags": {}, "properties": {},
                           "sku": None, "identity": None, "_rg": None}, "subscription"))
    return out


def _rg_ctx(state, sub, name):
    rec = state.get(f"/subscriptions/{sub}/resourcegroups/{str(name or '').lower()}")
    if rec is None:
        rec = next((r for r in state.values() if isinstance(r, dict) and str(r.get("_type", "")).lower() == "microsoft.resources/resourcegroups"
                    and str(r.get("name", "")).lower() == str(name or "").lower() and r.get("_sub") == sub), None)
    return {"name": name or "", "tags": (rec or {}).get("tags") or {}, "location": (rec or {}).get("location") or ""}


def make_related(state, sub):
    def fn(details, res):
        rtype = str(details.get("type") or "")
        name = details.get("name")
        lt = rtype.lower()
        if lt == "microsoft.security/pricings":
            cur = sec.plans(state, sub)
            pool = [{"id": f"/subscriptions/{sub}/providers/Microsoft.Security/pricings/{p}", "type": rtype, "name": p,
                     "properties": {"pricingTier": (cur.get(p) or {}).get("pricingTier") or "Free", "subPlan": (cur.get(p) or {}).get("subPlan")}}
                    for p, _ in sec.PLANS] + [{"id": f"/subscriptions/{sub}/providers/Microsoft.Security/pricings/Dns", "type": rtype, "name": "Dns",
                                               "properties": {"pricingTier": (cur.get("Dns") or {}).get("pricingTier") or "Free"}}]
            return [r for r in pool if not name or r["name"].lower() == str(name).lower()]
        out = []
        base = str(res.get("id") or "").lower()
        scope = str(details.get("existenceScope") or "").lower()
        for key, rec in state.items():
            if not isinstance(rec, dict) or str(rec.get("_type") or "").lower() != lt or rec.get("_sub") != sub:
                continue
            if name and not str(rec.get("name") or "").lower().endswith(str(name).lower()):
                continue
            if lt.startswith(str(res.get("type") or "~").lower() + "/"):
                if not key.startswith(base + "/"):
                    continue
            elif scope != "subscription" and res.get("type") not in (SUB_TYPE,) and (rec.get("_rg") or "").lower() != str(res.get("_rg") or "").lower():
                continue
            out.append(view_of(rec))
        return out
    return fn


# ── exemptions ───────────────────────────────────────────────────────────────────────────────────
def exemptions(state, sub):
    return [r for r in state.values() if isinstance(r, dict) and str(r.get("_type", "")).lower() == T_EXEMPT and r.get("_sub") == sub]


def exemption_for(ex_list, a, it, rid, now=None):
    now = now or datetime.datetime.now(datetime.timezone.utc)
    for e in ex_list:
        p = e.get("properties") or {}
        if str(p.get("policyAssignmentId") or "").lower() != str(a.get("id") or "").lower():
            continue
        exp = _parse_time(p.get("expiresOn")) if p.get("expiresOn") else None
        if exp is not None:
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=datetime.timezone.utc)
            if exp <= now:
                continue
        scope = str(e.get("_scope") or "").lower()
        if not (rid.lower() == scope or rid.lower().startswith(scope + "/")):
            continue
        refs = p.get("policyDefinitionReferenceIds")
        if refs and it.get("ref") not in refs:
            continue
        return e
    return None


def validate_exemption(state, sub, name, payload):
    pr = (payload or {}).get("properties") or {}
    if pr.get("exemptionCategory") not in ("Waiver", "Mitigated"):
        return 400, "InvalidPolicyExemption", "properties.exemptionCategory is required and must be 'Waiver' or 'Mitigated'."
    aid = str(pr.get("policyAssignmentId") or "")
    a = next((r for r in state.values() if isinstance(r, dict) and str(r.get("_type", "")).lower() == T_ASSIGN and str(r.get("id", "")).lower() == aid.lower()), None)
    if a is None:
        try:
            from core import azure_mgmt_groups_core as mgc
            a = next((r for r in mgc.policy_assignments_above(state, sub) if str(r.get("id", "")).lower() == aid.lower()), None)
        except Exception:
            a = None
    if a is None:
        return 400, "InvalidPolicyExemption", f"The policy assignment '{aid}' could not be found."
    if pr.get("expiresOn") and _parse_time(pr["expiresOn"]) is None:
        return 400, "InvalidPolicyExemption", "properties.expiresOn must be an ISO 8601 date-time."
    refs = pr.get("policyDefinitionReferenceIds")
    if refs:
        known = {it["ref"] for it in expand(state, sub, a)}
        bad = [x for x in refs if x not in known]
        if bad:
            return 400, "InvalidPolicyExemption", f"policyDefinitionReferenceIds {bad} are not part of the assigned policy set."
    return None


def exemptions_crud(state, sub, rg, scope_rid, method, rest, payload):
    """``rest`` = [] (collection) or [name]. Stored by id; scope = the resource/group/subscription the exemption is created under."""
    base = f"{scope_rid}/providers/Microsoft.Authorization/policyExemptions"
    if not rest:
        if method != "GET":
            return _err(405, "MethodNotAllowed", "Use GET to list policy exemptions.")
        low = scope_rid.lower()
        vals = [pe_view(e) for e in exemptions(state, sub) if str(e.get("_scope", "")).lower() == low or str(e.get("_scope", "")).lower().startswith(low + "/")]
        return _ok({"value": vals})
    name = rest[0]
    key = f"{base}/{name}".lower()
    if method == "GET":
        return _ok(pe_view(state[key])) if key in state else _err(404, "PolicyExemptionNotFound", f"The policy exemption '{name}' could not be found.")
    if method == "DELETE":
        if key not in state:
            return _ok(None, 204)
        del state[key]
        return _ok(None, 200)
    if method not in ("PUT", "PATCH"):
        return _err(405, "MethodNotAllowed", f"{method} is not supported on policy exemptions.")
    payload = payload or {}
    merged = dict(payload)
    if method == "PATCH" and key in state:
        merged = {"properties": {**(state[key].get("properties") or {}), **(payload.get("properties") or {})}}
    bad = validate_exemption(state, sub, name, merged)
    if bad:
        return _err(*bad)
    existed = key in state
    pr = merged.get("properties") or {}
    rec = {"id": f"{base}/{name}", "name": name, "type": "Microsoft.Authorization/policyExemptions",
           "properties": {"policyAssignmentId": pr["policyAssignmentId"], "policyDefinitionReferenceIds": pr.get("policyDefinitionReferenceIds") or [],
                          "exemptionCategory": pr["exemptionCategory"], "expiresOn": pr.get("expiresOn"), "displayName": pr.get("displayName") or name,
                          "description": pr.get("description"), "metadata": pr.get("metadata") or {}, "assignmentScopeValidation": pr.get("assignmentScopeValidation") or "Default"},
           "systemData": {"createdAt": (state.get(key) or {}).get("systemData", {}).get("createdAt") or _now(), "lastModifiedAt": _now()},
           "_type": "Microsoft.Authorization/policyExemptions", "_sub": sub, "_rg": rg, "_scope": scope_rid}
    state[key] = rec
    return _ok(pe_view(rec), 200 if existed else 201)


def pe_view(rec):
    return {k: v for k, v in rec.items() if not k.startswith("_")}


# ── compliance ───────────────────────────────────────────────────────────────────────────────────
def _skip(defn, res):
    loc = str(res.get("location") or "").lower()
    return (defn or {}).get("name", "").lower() == pe.ALLOWED_LOCATIONS_ID and (not loc or loc == "global")


def _mode(defn):
    return str((defn.get("properties") or {}).get("mode") or "Indexed").lower()


def _type_scope(defn, params):
    """Resource types a rule is restricted to by a top-level ``field: type`` equals / in (None = every type): Azure reports compliance only for those."""
    cond = ((defn.get("properties") or {}).get("policyRule") or {}).get("if") or {}
    conds = cond.get("allOf") if isinstance(cond.get("allOf"), list) else [cond]
    for c in conds:
        if isinstance(c, dict) and str(c.get("field", "")).lower() == "type":
            try:
                if "equals" in c:
                    return {str(pe._subst(c["equals"], params)).lower()}
                if "in" in c:
                    return {str(x).lower() for x in (pe._subst(c["in"], params) or [])}
            except pe.Unsupported:
                return None
    return None


def _applies(defn, kind, rtype=None, params=None):
    ts = _type_scope(defn, pe._params(defn, {"properties": {"parameters": params or {}}})) if rtype is not None else None
    if ts is not None:
        return str(rtype).lower() in ts
    return kind == "resource" or _mode(defn) == "all"


def _in_not_scopes(a, rid):
    return any(rid.lower() == str(s).lower().rstrip("/") or rid.lower().startswith(str(s).lower().rstrip("/") + "/")
               for s in (a.get("properties") or {}).get("notScopes") or [])


def evaluate_item(state, sub, a, it, view, related, trace=None):
    ctx = {"rg": _rg_ctx(state, sub, view.get("_rg")), "sub": sub, "trace": trace}
    return pe.evaluate(it["defn"], _pseudo(it), view, related=related, ctx=ctx)


def _reasons(trace):
    out = []
    for t in trace or []:
        if t.get("result") == "True" and t.get("expressionKind") in ("Field", "Value", "Count"):
            out.append(f"{t['expressionKind']} '{t.get('expression')}' (value {t.get('expressionValue')!r}) satisfied '{t['operator']}' {t.get('targetValue')!r}")
    return out


def compute(state, sub, assignments, rg=None, only_id=None, details=False):
    """Compliance rows for every candidate resource x assignment item."""
    rows, related, ex_list = [], make_related(state, sub), exemptions(state, sub)
    now = datetime.datetime.now(datetime.timezone.utc)
    stamp = _now()
    cands = candidates(state, sub, rg, only_id)
    for a in assignments:
        arg = a.get("_rg")
        items = expand(state, sub, a)
        if not items:
            continue
        msgs = (a.get("properties") or {}).get("nonComplianceMessages") or []
        for rec, view, kind in cands:
            rid = str(view.get("id") or "")
            if arg is not None and (view.get("_rg") or "").lower() != str(arg).lower():
                continue
            if kind == "rg" and arg is not None and str(view.get("name") or "").lower() != str(arg).lower():
                pass
            if _in_not_scopes(a, rid):
                continue
            for it in items:
                if not _applies(it["defn"], kind, view.get("type"), it["params"]) or _skip(it["defn"], view):
                    continue
                trace = []
                try:
                    st, eff = evaluate_item(state, sub, a, it, view, related, trace)
                except Exception as e:      # an engine bug never breaks reading compliance
                    st, eff, trace = "Unsupported", "", [{"error": str(e)}]
                if st == "Disabled" or eff == "denyaction":
                    continue
                state_name = {"Compliant": "Compliant", "NonCompliant": "NonCompliant", "Unknown": "Unknown"}.get(st, "NotStarted")
                ex = exemption_for(ex_list, a, it, rid, now) if state_name in ("NonCompliant", "Unknown") else None
                if ex is not None:
                    state_name = "Exempt"
                dp = it["defn"].get("properties") or {}
                msg = next((m["message"] for m in msgs if m.get("policyDefinitionReferenceId") == it["ref"]), None) or \
                    next((m["message"] for m in msgs if not m.get("policyDefinitionReferenceId")), None)
                row = {"timestamp": stamp, "resourceId": rid, "policyAssignmentId": a.get("id"), "policyDefinitionId": it["defn"].get("id") or it["defid"],
                       "policyDefinitionReferenceId": it["ref"], "policySetDefinitionId": (it["set"] or {}).get("id"),
                       "policyAssignmentName": a.get("name"), "policyAssignmentScope": str(a.get("id") or "").split("/providers/")[0],
                       "policyDefinitionName": it["defn"].get("name"), "policyDefinitionDisplayName": dp.get("displayName"),
                       "policyDefinitionAction": eff or None, "policyDefinitionCategory": (dp.get("metadata") or {}).get("category"),
                       "policyDefinitionGroupNames": it["groups"], "complianceState": state_name, "isCompliant": state_name == "Compliant",
                       "resourceType": view.get("type"), "resourceLocation": view.get("location"), "resourceGroup": view.get("_rg"),
                       "resourceTags": view.get("tags") or {}, "subscriptionId": sub, "isExempt": ex is not None}
                if state_name == "NonCompliant":
                    row["vyomiNonComplianceReasons"] = _reasons(trace) or [f"{eff or 'effect'} found no matching related resource"]
                if msg and state_name in ("NonCompliant", "Unknown"):
                    row["policyAssignmentNonComplianceMessage"] = msg
                if ex is not None:
                    row["vyomiExemption"] = {"id": ex["id"], "category": ex["properties"]["exemptionCategory"], "expiresOn": ex["properties"].get("expiresOn")}
                if details:
                    row["policyEvaluationDetails"] = {"evaluatedExpressions": [t for t in trace if "expression" in t]}
                rows.append(row)
    return rows


_FILTER = re.compile(r"\s*(\w+)\s+(eq|ne)\s+'((?:[^']|'')*)'\s*", re.I)


def apply_query(rows, query):
    flt = str((query or {}).get("$filter") or "")
    if flt:
        for part in re.split(r"\s+and\s+", flt, flags=re.I):
            m = _FILTER.fullmatch(part)
            if not m:
                continue            # unsupported predicates (e.g. timestamp ge ...) are ignored, like an unindexed field
            k, op, v = m.group(1), m.group(2).lower(), m.group(3).replace("''", "'")
            col = next((c for c in (rows[0] if rows else {}) if c.lower() == k.lower()), None)
            if col is None:
                rows = [] if op == "eq" else rows
                continue
            rows = [r for r in rows if (str(r.get(col)).lower() == v.lower()) == (op == "eq")]
    top = (query or {}).get("$top")
    if str(top or "").isdigit():
        rows = rows[:int(top)]
    sel = (query or {}).get("$select")
    if sel:
        cols = [c.strip().lower() for c in str(sel).split(",")]
        rows = [{k: v for k, v in r.items() if k.lower() in cols} for r in rows]
    return rows


def _counts(rows):
    c = {"compliant": 0, "nonCompliant": 0, "exempt": 0, "unknown": 0}
    for r in rows:
        k = {"Compliant": "compliant", "NonCompliant": "nonCompliant", "Exempt": "exempt"}.get(r["complianceState"], "unknown")
        c[k] += 1
    return c


def summarize(rows):
    res_nc = {r["resourceId"] for r in rows if r["complianceState"] == "NonCompliant"}
    pol_nc = {(r["policyAssignmentId"], r["policyDefinitionReferenceId"] or r["policyDefinitionId"]) for r in rows if r["complianceState"] == "NonCompliant"}

    def results(rs):
        return {"nonCompliantResources": len({r["resourceId"] for r in rs if r["complianceState"] == "NonCompliant"}),
                "nonCompliantPolicies": len({(r["policyDefinitionReferenceId"] or r["policyDefinitionId"]) for r in rs if r["complianceState"] == "NonCompliant"}),
                "resourceDetails": [{"complianceState": k, "count": v} for k, v in
                                    (("compliant", len({r["resourceId"] for r in rs if r["complianceState"] == "Compliant"})),
                                     ("noncompliant", len({r["resourceId"] for r in rs if r["complianceState"] == "NonCompliant"})),
                                     ("exempt", len({r["resourceId"] for r in rs if r["complianceState"] == "Exempt"})),
                                     ("unknown", len({r["resourceId"] for r in rs if r["complianceState"] in ("Unknown", "NotStarted")})))],
                "policyDetails": [{"complianceState": k, "count": v} for k, v in
                                  (("compliant", len({(r["policyDefinitionReferenceId"] or r["policyDefinitionId"]) for r in rs if r["complianceState"] == "Compliant"})),
                                   ("noncompliant", len({(r["policyDefinitionReferenceId"] or r["policyDefinitionId"]) for r in rs if r["complianceState"] == "NonCompliant"})))]}
    by_a = {}
    for r in rows:
        by_a.setdefault(r["policyAssignmentId"], []).append(r)
    assigns = []
    for aid, rs in by_a.items():
        defs, groups = {}, {}
        for r in rs:
            defs.setdefault((r["policyDefinitionId"], r["policyDefinitionReferenceId"], r["policyDefinitionAction"]), []).append(r)
            for g in r["policyDefinitionGroupNames"]:
                groups.setdefault(g, []).append(r)
        assigns.append({"policyAssignmentId": aid, "policySetDefinitionId": rs[0].get("policySetDefinitionId"), "results": results(rs),
                        "policyDefinitions": [{"policyDefinitionId": d, "policyDefinitionReferenceId": ref, "effect": (eff or "").lower() or None,
                                               "results": results(x)} for (d, ref, eff), x in defs.items()],
                        "policyGroups": [{"policyGroupName": g, "results": results(x)} for g, x in groups.items()]})
    return {"@odata.context": "https://management.azure.com/$metadata#summary", "@odata.count": 1,
            "value": [{"results": {**results(rows), "nonCompliantResources": len(res_nc), "nonCompliantPolicies": len(pol_nc)},
                       "policyAssignments": assigns}]}


def find_marker(chain, ns="microsoft.policyinsights"):
    low = [c.lower() for c in chain]
    for i in range(0, len(low) - 1):
        if low[i] == "providers" and low[i + 1] == ns and i % 2 == 0:
            return i
    return None


def insights(state, sub, assignments, method, rg, rest, query, scope_rid=None, assignment_name=None, put_fn=None, payload=None):
    """``rest`` = segments after providers/Microsoft.PolicyInsights."""
    low = [c.lower() for c in rest]
    if not low:
        return _err(404, "NotFound", "Missing PolicyInsights resource type.")
    if low[0] == "remediations":
        return remediation_dispatch(state, sub, assignments, method, rg, rest[1:], query or {}, scope_rid, put_fn, payload)
    if low[0] == "policystates":
        # policyStates/{latest|default}/{queryResults|summarize|triggerEvaluation}
        if len(low) >= 3 and low[2] == "triggerevaluation":
            return _ok(None, 202) if method == "POST" else _err(405, "MethodNotAllowed", "Use POST.")
        if len(low) == 3 and low[2] in ("queryresults", "summarize") and method in ("POST", "GET"):
            use = [a for a in assignments if not assignment_name or str(a.get("name", "")).lower() == assignment_name.lower()]
            if assignment_name and not use:
                return _err(404, "PolicyAssignmentNotFound", f"The policy assignment '{assignment_name}' could not be found.")
            expand_q = "policyevaluationdetails" in str((query or {}).get("$expand") or "").lower()
            rows = compute(state, sub, use, rg=rg, only_id=scope_rid if scope_rid and "/providers/" in scope_rid.lower() else None, details=expand_q)
            rows = apply_query(rows, query)
            if low[2] == "summarize":
                return _ok(summarize(rows))
            return _ok({"@odata.context": "https://management.azure.com/$metadata#policyStates", "@odata.count": len(rows), "value": rows})
        return _err(404, "NotFound", "Supported: policyStates/{latest|default}/{queryResults|summarize|triggerEvaluation}.")
    if low[0] == "policyevents" and len(low) == 3 and low[2] == "queryresults":
        rows = apply_query(compute(state, sub, assignments, rg=rg), query)
        ev = [{**r, "eventType": "Vyomi.PolicyEvaluation", "tenantId": "vyomi"} for r in rows]
        return _ok({"@odata.count": len(ev), "value": ev})
    return _err(404, "NotFound", f"Microsoft.PolicyInsights/{rest[0]} is not simulated (policyStates, policyEvents, remediations).")


# ── enforcement ──────────────────────────────────────────────────────────────────────────────────
def _write_view(payload, existing, full_type, name):
    pl = payload or {}
    return {"type": full_type, "name": name, "location": pl.get("location") or (existing or {}).get("location"),
            "kind": pl.get("kind") or (existing or {}).get("kind"),
            "tags": dict(pl["tags"]) if "tags" in pl and isinstance(pl["tags"], dict) else dict((existing or {}).get("tags") or {}),
            "properties": {**((existing or {}).get("properties") or {}), **(pl.get("properties") or {})},
            "sku": pl.get("sku") or (existing or {}).get("sku"), "identity": pl.get("identity") or (existing or {}).get("identity")}


def write_effects(state, sub, rg, full_type, payload, name, existing, assignments):
    """append / modify: edit the PUT payload in place. -> list of {assignment, change} applied."""
    applied = []
    if not isinstance(payload, dict) or str(full_type).lower().startswith("microsoft.authorization/"):
        return applied
    ex_list = exemptions(state, sub)
    rid = f"/subscriptions/{sub}" + (f"/resourceGroups/{rg}" if rg else "") + f"/providers/{full_type}/{name}"
    for a in assignments:
        for it in expand(state, sub, a):
            if _effect_name(it) not in ("append", "modify") or exemption_for(ex_list, a, it, rid):
                continue
            res = _write_view(payload, existing, full_type, name)
            res["_rg"] = rg
            res["id"] = rid
            if _skip(it["defn"], res):
                continue
            rule = (it["defn"].get("properties") or {}).get("policyRule") or {}
            _prev = (getattr(pe._CTX, "res", None), getattr(pe._CTX, "rg", None), getattr(pe._CTX, "sub", None), getattr(pe._CTX, "trace", None))
            pe._CTX.res, pe._CTX.rg, pe._CTX.sub, pe._CTX.trace = res, _rg_ctx(state, sub, rg), sub, None
            try:
                params = pe._params(it["defn"], _pseudo(it))
                if not pe.eval_condition(rule.get("if") or {}, res, params):
                    continue
                changes = pe.write_changes(rule, params, res, _effect_name(it))
            except pe.Unsupported:
                continue
            finally:
                pe._CTX.res, pe._CTX.rg, pe._CTX.sub, pe._CTX.trace = _prev
            if changes:
                pe.apply_changes(payload, changes)
                applied += [{"assignment": a.get("name"), **c} for c in changes]
    return applied


def deny_check(state, sub, rg, full_type, payload, name, existing, assignments):
    """-> (assignment, item) of the first enforced ``deny`` that the written resource violates, else None."""
    ex_list = exemptions(state, sub)
    rid = f"/subscriptions/{sub}" + (f"/resourceGroups/{rg}" if rg else "") + f"/providers/{full_type}/{name}"
    res = _write_view(payload, existing, full_type, name)
    res["_rg"], res["id"] = rg, rid
    related = make_related(state, sub)
    for a in assignments:
        if _in_not_scopes(a, rid):
            continue
        for it in expand(state, sub, a):
            if _skip(it["defn"], res) or not _applies(it["defn"], "resource", res.get("type"), it["params"]):
                continue
            st, eff = evaluate_item(state, sub, a, it, res, related)
            if st == "NonCompliant" and eff == "deny" and not exemption_for(ex_list, a, it, rid):
                return a, it
    return None


def delete_denied(state, sub, rec, assignments):
    """denyAction(delete): -> message or None."""
    view = view_of(rec)
    rid = str(view.get("id") or "")
    ex_list = exemptions(state, sub)
    for a in assignments:
        if _in_not_scopes(a, rid):
            continue
        for it in expand(state, sub, a):
            rule = (it["defn"].get("properties") or {}).get("policyRule") or {}
            if _effect_name(it) != "denyaction":
                continue
            names = [str(x).lower() for x in ((rule.get("then") or {}).get("details") or {}).get("actionNames") or ["delete"]]
            if "delete" not in names or exemption_for(ex_list, a, it, rid):
                continue
            ctx = {"rg": _rg_ctx(state, sub, view.get("_rg")), "sub": sub}
            prev = (getattr(pe._CTX, "res", None), getattr(pe._CTX, "rg", None), getattr(pe._CTX, "sub", None), getattr(pe._CTX, "trace", None))
            pe._CTX.res, pe._CTX.rg, pe._CTX.sub, pe._CTX.trace = view, ctx["rg"], sub, None
            try:
                if pe.eval_condition(rule.get("if") or {}, view, pe._params(it["defn"], _pseudo(it))):
                    dn = (it["defn"].get("properties") or {}).get("displayName") or it["defn"].get("name")
                    return (f"The delete action on resource '{rid}' was disallowed by policy. Policy identifiers: "
                            f"'[{{\"policyAssignment\":{{\"name\":\"{a.get('name')}\",\"id\":\"{a.get('id')}\"}},\"policyDefinition\":{{\"name\":\"{dn}\"}}}}]'.")
            except pe.Unsupported:
                pass
            finally:
                pe._CTX.res, pe._CTX.rg, pe._CTX.sub, pe._CTX.trace = prev
    return None


def non_compliance_message(a, it):
    msgs = (a.get("properties") or {}).get("nonComplianceMessages") or []
    return next((m["message"] for m in msgs if m.get("policyDefinitionReferenceId") == it.get("ref") and it.get("ref")), None) or \
        next((m["message"] for m in msgs if not m.get("policyDefinitionReferenceId")), None)


# ── remediation tasks ────────────────────────────────────────────────────────────────────────────
def _scope_rid(sub, rg, scope_rid):
    return scope_rid or (f"/subscriptions/{sub}/resourceGroups/{rg}" if rg else f"/subscriptions/{sub}")


def _rem_view(rec):
    v = {k: x for k, x in rec.items() if not k.startswith("_")}
    return v


def _dmerge(dst, src):
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            _dmerge(dst[k], v)
        else:
            dst[k] = v


def _deploy_path(sub, target_rg, rtype, rname):
    segs = rtype.split("/")
    names = str(rname).split("/")
    ns = segs[0]
    p = f"/subscriptions/{sub}" + (f"/resourceGroups/{target_rg}" if target_rg else "") + f"/providers/{ns}"
    for i, t in enumerate(segs[1:]):
        p += f"/{t}" + (f"/{names[i]}" if i < len(names) else "")
    return p


def _resolve_tpl(v, tparams):
    if isinstance(v, dict):
        return {k: _resolve_tpl(x, tparams) for k, x in v.items()}
    if isinstance(v, list):
        return [_resolve_tpl(x, tparams) for x in v]
    return pe._subst(v, tparams) if isinstance(v, str) else v


def _run_item(state, sub, a, it, row, put_fn):
    """Remediate one non-compliant resource. -> deployment record."""
    rid = row["resourceId"]
    rec = state.get(rid.lower())
    view = view_of(rec) if rec is not None else {"id": rid, "type": row["resourceType"], "name": rid.rsplit("/", 1)[-1], "location": row.get("resourceLocation"),
                                                   "tags": {}, "properties": {}, "_rg": row.get("resourceGroup")}
    if row["resourceType"] == SUB_TYPE:
        view["_rg"] = None
    rule = (it["defn"].get("properties") or {}).get("policyRule") or {}
    eff = _effect_name(it)
    out = {"remediatedResourceId": rid, "status": "Succeeded", "createdOn": _now(), "lastUpdatedOn": _now(), "effect": eff}
    prev = (getattr(pe._CTX, "res", None), getattr(pe._CTX, "rg", None), getattr(pe._CTX, "sub", None), getattr(pe._CTX, "trace", None))
    pe._CTX.res, pe._CTX.rg, pe._CTX.sub, pe._CTX.trace = view, _rg_ctx(state, sub, view.get("_rg")), sub, None
    try:
        params = pe._params(it["defn"], _pseudo(it))
        if eff == "modify":
            changes = pe.write_changes(rule, params, view, "modify")
            patch = {}
            pe.apply_changes(patch, changes)
            if rec is None:
                raise RuntimeError("the resource no longer exists")
            if patch.get("tags"):
                rec.setdefault("tags", {}).update(patch["tags"])
            for k in ("location", "kind"):
                if k in patch:
                    rec[k] = patch[k]
            if patch.get("properties"):
                _dmerge(rec.setdefault("properties", {}), patch["properties"])
            out["operations"] = changes
        else:
            details = pe._details(rule, params)
            dep = (details.get("deployment") or {}).get("properties") or {}
            tpl = dep.get("template") or {}
            tparams = {k.lower(): pe._subst(v.get("value"), params) if isinstance(v, dict) else v for k, v in (dep.get("parameters") or {}).items()}
            tparams.update({k.lower(): v.get("defaultValue") for k, v in (tpl.get("parameters") or {}).items() if k.lower() not in tparams and isinstance(v, dict)})
            out["template"] = tpl
            out["parameters"] = {k: v for k, v in tparams.items()}
            out["deploymentId"] = f"{rid}/providers/Microsoft.Resources/deployments/PolicyDeployment_{str(uuid.uuid5(_NS, rid + str(a.get('id'))))[:8]}"
            target_rg = None if row["resourceType"] == SUB_TYPE else view.get("_rg")
            for tr in tpl.get("resources") or []:
                body = _resolve_tpl({k: v for k, v in tr.items() if k not in ("type", "apiVersion", "name", "dependsOn")}, tparams)
                name = _resolve_tpl(tr.get("name"), tparams)
                typ = tr.get("type")
                is_sub_level = str(typ).lower().startswith(("microsoft.security/", "microsoft.authorization/"))
                path = _deploy_path(sub, None if is_sub_level else target_rg, typ, name)
                if put_fn is None:
                    raise RuntimeError("no ARM executor is attached")
                r = put_fn(path, tr.get("apiVersion") or "2023-01-01", body)
                if r["status"] >= 300:
                    err = (r.get("body") or {}).get("error") or {}
                    raise RuntimeError(f"{err.get('code')}: {err.get('message')}")
    except (pe.Unsupported, RuntimeError, KeyError, ValueError) as e:
        out["status"] = "Failed"
        out["error"] = {"code": "RemediationFailed", "message": str(e)}
    finally:
        pe._CTX.res, pe._CTX.rg, pe._CTX.sub, pe._CTX.trace = prev
    out["lastUpdatedOn"] = _now()
    return out


def _run_remediation(state, sub, assignments, rec, scope_rid, put_fn):
    pr = rec["properties"]
    aid = str(pr.get("policyAssignmentId") or "").lower()
    a = next((x for x in assignments if str(x.get("id", "")).lower() == aid), None)
    its = [it for it in expand(state, sub, a) if not pr.get("policyDefinitionReferenceId") or it["ref"] == pr["policyDefinitionReferenceId"]]
    it = its[0]
    locs = [str(x).lower() for x in ((pr.get("filters") or {}).get("locations") or [])]
    rows = compute(state, sub, [a], only_id=scope_rid if "/providers/" in scope_rid.lower() else None,
                   rg=None if "/resourcegroups/" not in scope_rid.lower() else scope_rid.split("/")[4])
    rows = [r for r in rows if r["complianceState"] == "NonCompliant" and r["policyDefinitionReferenceId"] == it["ref"]
            and r["resourceId"].lower().startswith(scope_rid.lower())
            and (not locs or str(r.get("resourceLocation") or "").lower() in locs)]
    rows = rows[: int(pr.get("resourceCount") or 500)]
    deps = [_run_item(state, sub, a, it, r, put_fn) for r in rows]
    failed = sum(1 for d in deps if d["status"] == "Failed")
    rec["_deployments"] = deps
    pr["deploymentStatus"] = {"totalDeployments": len(deps), "successfulDeployments": len(deps) - failed, "failedDeployments": failed}
    thr = pr.get("failureThreshold") or {}
    allowed = thr.get("percentage")
    over = (failed / len(deps) > float(allowed)) if (deps and allowed is not None) else bool(failed and allowed is None and failed == len(deps))
    pr["provisioningState"] = "Failed" if over else "Succeeded"
    pr["lastUpdatedOn"] = _now()
    if over:
        pr["statusMessage"] = f"{failed} of {len(deps)} deployments failed."


def remediation_dispatch(state, sub, assignments, method, rg, rest, query, scope_rid, put_fn, payload=None):
    scope = _scope_rid(sub, rg, scope_rid)
    base = f"{scope}/providers/Microsoft.PolicyInsights/remediations"
    low = [r.lower() for r in rest]
    if not rest:
        if method != "GET":
            return _err(405, "MethodNotAllowed", "Use GET to list remediations.")
        vals = [_rem_view(r) for r in state.values() if isinstance(r, dict) and str(r.get("_type", "")).lower() == T_REM and r.get("_sub") == sub
                and str(r.get("_scope", "")).lower().startswith(scope.lower())]
        return _ok({"value": vals})
    name = rest[0]
    key = f"{base}/{name}".lower()
    rec = state.get(key)
    if len(rest) == 2:
        if rec is None:
            return _err(404, "RemediationNotFound", f"The remediation '{name}' could not be found.")
        act = low[1]
        pr = rec["properties"]
        if act == "cancel" and method == "POST":
            if pr["provisioningState"] not in ("Accepted", "Running", "Evaluating", "Canceling"):
                return _err(409, "RemediationNotCancellable", f"The remediation is {pr['provisioningState']} and can no longer be canceled.")
            pr["provisioningState"] = "Canceled"
            pr["lastUpdatedOn"] = _now()
            return _ok(_rem_view(rec))
        if act == "listdeployments" and method == "GET":
            return _ok({"value": [{k: v for k, v in d.items() if k not in ("template", "parameters")} | {"vyomiTemplate": d.get("template"), "vyomiParameters": d.get("parameters")}
                                  for d in rec.get("_deployments") or []]})
        if act == "vyomirun" and method == "POST":
            if pr["provisioningState"] != "Accepted":
                return _err(409, "RemediationNotAccepted", "Only a deferred (Accepted) remediation can be run.")
            _run_remediation(state, sub, assignments, rec, rec["_scope_target"], put_fn)
            return _ok(_rem_view(rec))
        return _err(404, "NotFound", f"Unknown remediation action '{rest[1]}'.")
    if len(rest) != 1:
        return _err(404, "NotFound", "Unknown remediation path.")
    if method == "GET":
        return _ok(_rem_view(rec)) if rec is not None else _err(404, "RemediationNotFound", f"The remediation '{name}' could not be found.")
    if method == "DELETE":
        if rec is None:
            return _ok(None, 204)
        if rec["properties"]["provisioningState"] in ("Accepted", "Running", "Evaluating"):
            return _err(409, "RemediationInProgress", "Cancel the remediation before deleting it.")
        del state[key]
        return _ok(_rem_view(rec))
    if method not in ("PUT",):
        return _err(405, "MethodNotAllowed", f"{method} is not supported on remediations.")
    if rec is not None and rec["properties"]["provisioningState"] in ("Accepted", "Running", "Evaluating"):
        return _err(409, "RemediationInProgress", "The remediation is still running.")
    return remediation_put(state, sub, assignments, rg, name, payload, scope_rid, put_fn)


def remediation_put(state, sub, assignments, rg, name, payload, scope_rid, put_fn):
    scope = _scope_rid(sub, rg, scope_rid)
    key = f"{scope}/providers/Microsoft.PolicyInsights/remediations/{name}".lower()
    pr = (payload or {}).get("properties") or {}
    aid = str(pr.get("policyAssignmentId") or "")
    a = next((x for x in assignments if str(x.get("id", "")).lower() == aid.lower()), None)
    if a is None:
        return _err(400, "InvalidRemediation", f"The policy assignment '{aid}' could not be found.")
    its = expand(state, sub, a)
    ref = pr.get("policyDefinitionReferenceId")
    if _is_set_id((a.get("properties") or {}).get("policyDefinitionId")) and not ref:
        return _err(400, "InvalidRemediation", "properties.policyDefinitionReferenceId is required for an initiative assignment.")
    its = [it for it in its if not ref or it["ref"] == ref]
    if not its:
        return _err(400, "InvalidRemediation", f"The policyDefinitionReferenceId '{ref}' is not part of the assignment.")
    if _effect_name(its[0]) not in ("deployifnotexists", "modify"):
        return _err(400, "InvalidRemediation", "Remediation needs a policy with the deployIfNotExists or modify effect.")
    if not a.get("identity"):
        return _err(400, "InvalidRemediation", f"The policy assignment '{a.get('name')}' has no managed identity; remediation tasks run with the assignment identity.")
    mode = pr.get("resourceDiscoveryMode") or "ExistingNonCompliant"
    if mode not in ("ExistingNonCompliant", "ReEvaluateCompliance"):
        return _err(400, "InvalidRemediation", "resourceDiscoveryMode must be ExistingNonCompliant or ReEvaluateCompliance.")
    now = _now()
    rec = {"id": f"{scope}/providers/Microsoft.PolicyInsights/remediations/{name}", "name": name, "type": "Microsoft.PolicyInsights/remediations",
           "properties": {"policyAssignmentId": a["id"], "policyDefinitionReferenceId": ref, "resourceDiscoveryMode": mode, "provisioningState": "Accepted",
                          "createdOn": now, "lastUpdatedOn": now, "filters": pr.get("filters") or {}, "failureThreshold": pr.get("failureThreshold") or {},
                          "parallelDeployments": pr.get("parallelDeployments") or 10, "resourceCount": pr.get("resourceCount") or 500,
                          "deploymentStatus": {"totalDeployments": 0, "successfulDeployments": 0, "failedDeployments": 0}},
           "systemData": {"createdAt": now}, "_type": "Microsoft.PolicyInsights/remediations", "_sub": sub, "_rg": rg, "_scope": scope, "_scope_target": scope, "_deployments": []}
    state[key] = rec
    if pr.get("vyomiDeferred") is True:
        return _ok(_rem_view(rec), 201)
    if mode == "ReEvaluateCompliance":
        rec["properties"]["provisioningState"] = "Succeeded"
        rec["properties"]["statusMessage"] = "Compliance re-evaluated (Vyomi evaluates live; no deployments)."
        return _ok(_rem_view(rec), 201)
    _run_remediation(state, sub, assignments, rec, scope, put_fn)
    return _ok(_rem_view(rec), 201)


# ── Vyomi evaluate action ────────────────────────────────────────────────────────────────────────
def evaluate_action(state, sub, target, kind, body):
    """POST .../vyomiEvaluate on a policy definition or initiative: test it against a sample resource."""
    body = body or {}
    res = body.get("resource")
    if not isinstance(res, dict) or not res.get("type"):
        return _err(400, "InvalidRequest", "Body must contain 'resource' with at least a 'type'.")
    res = {"type": res["type"], "name": res.get("name") or "sample", "location": res.get("location"), "kind": res.get("kind"), "tags": res.get("tags") or {},
           "properties": res.get("properties") or {}, "sku": res.get("sku"), "identity": res.get("identity"),
           "id": res.get("id") or f"/subscriptions/{sub}/resourceGroups/vyomi-sample/providers/{res['type']}/{res.get('name') or 'sample'}", "_rg": res.get("_rg") or "vyomi-sample"}
    given = body.get("relatedResources")
    related = (lambda details, r: [x for x in given if str(x.get("type", "")).lower() == str(details.get("type", "")).lower()
                                   and (not details.get("name") or str(x.get("name", "")).lower().endswith(str(details["name"]).lower()))]) \
        if isinstance(given, list) else make_related(state, sub)
    rgc = body.get("resourceGroup") or {}
    params_in = {k: {"value": v} for k, v in (body.get("parameters") or {}).items()}
    if kind == "set":
        a = {"properties": {"policyDefinitionId": target["id"], "parameters": params_in}, "id": "vyomi-evaluate", "name": "vyomi-evaluate"}
        items = expand(state, sub, a)
    else:
        items = [{"ref": None, "defn": target, "params": params_in, "groups": [], "defid": target.get("id"), "set": None}]
    results = []
    for it in items:
        trace = []
        ctx = {"rg": {"name": res["_rg"], "tags": rgc.get("tags") or {}, "location": rgc.get("location") or res.get("location") or ""}, "sub": sub, "trace": trace}
        try:
            st, eff = pe.evaluate(it["defn"], _pseudo(it), res, related=related, ctx=ctx)
        except Exception as e:
            st, eff = "Unsupported", ""
            trace.append({"error": str(e)})
        rule = (it["defn"].get("properties") or {}).get("policyRule") or {}
        item = {"policyDefinitionId": it["defn"].get("id"), "policyDefinitionReferenceId": it["ref"], "displayName": (it["defn"].get("properties") or {}).get("displayName"),
                "complianceState": st, "effect": eff, "wouldDeny": st == "NonCompliant" and eff == "deny", "evaluatedExpressions": [t for t in trace if "expression" in t],
                "reasons": _reasons(trace)}
        if eff in ("append", "modify") and st == "NonCompliant":
            _p = (getattr(pe._CTX, "res", None), getattr(pe._CTX, "rg", None), getattr(pe._CTX, "sub", None))
            pe._CTX.res, pe._CTX.rg, pe._CTX.sub = res, ctx["rg"], sub
            try:
                item["changes"] = pe.write_changes(rule, pe._params(it["defn"], _pseudo(it)), res, eff)
            finally:
                pe._CTX.res, pe._CTX.rg, pe._CTX.sub = _p
        if eff == "deployifnotexists" and st == "NonCompliant":
            _p = (getattr(pe._CTX, "res", None), getattr(pe._CTX, "rg", None), getattr(pe._CTX, "sub", None))
            pe._CTX.res, pe._CTX.rg, pe._CTX.sub = res, ctx["rg"], sub
            try:
                item["deployment"] = pe._details(rule, pe._params(it["defn"], _pseudo(it))).get("deployment")
            except pe.Unsupported:
                pass
            finally:
                pe._CTX.res, pe._CTX.rg, pe._CTX.sub = _p
        results.append(item)
    if kind == "set":
        order = ["NonCompliant", "Unknown", "Unsupported", "Compliant", "Disabled"]
        worst = min((r["complianceState"] for r in results), key=lambda s: order.index(s) if s in order else 9, default="Compliant")
        return _ok({"complianceState": worst, "results": results, "vyomi": "Evaluated against the sample resource only; no state is changed."})
    r = results[0]
    r["vyomi"] = "Evaluated against the sample resource only; no state is changed."
    return _ok(r)
