# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""Amazon Verified Permissions (JSON 1.0, X-Amz-Target ``VerifiedPermissions.*``, SigV4 signing name ``verifiedpermissions``) - substrate-independent.

State lives in ``store.account["avp"]`` of the S3 ObjectStore (persisted with the buckets, carried by Nano's generic store snapshot).

  * Policy stores (validation mode OFF/STRICT, deletion protection, tags, aliases), static policies, policy templates and template-linked
    policies (``?principal`` / ``?resource`` are linked by substitution), schemas (cedarJson), identity sources (Cognito user pool / OIDC).
  * IsAuthorized / BatchIsAuthorized / IsAuthorizedWithToken / BatchIsAuthorizedWithToken are evaluated by the REAL Cedar engine, not a
    hand-written one: ``cedarpy`` (Rust) on the appliance / Mesh, the same Cedar core as WebAssembly on Nano (core/cedar_wasm_shim.py).
    A permit that matches and no matching forbid -> ALLOW, else DENY (default deny, also with no policies), ``determiningPolicies`` are
    this store's policy ids, per-policy evaluation errors are returned in ``errors``.
  * STRICT validation runs the Cedar validator against the stored schema when the engine exposes it (cedarpy does; the Nano wasm facade
    only checks syntax, so STRICT is syntax-only there). OFF skips schema validation. Syntax is always checked.
  * IsAuthorizedWithToken decodes the JWT and matches its issuer / audience (or client_id) to an identity source. The signature is NOT
    verified (the simulator has no trust path to a real IdP); expiry and token_use are checked. Cognito principal id is
    ``<userPoolId>|<sub>``; token claims become attributes of the principal entity and ``cognito:groups`` become parents when the identity
    source maps a group entity type.

Honest limits: no data-plane request is validated against the schema (the real service does so in STRICT mode); policy store encryption
(KMS) is accepted and echoed only; policy evaluation is bounded to this store; Cedar entity slices are the request ``entities`` only
(there is no persisted entity store, as in the real service). NO fastapi/boto3.
"""
from __future__ import annotations

import base64
import json
import re
import time
import uuid

try:
    from core.cedar_wasm_shim import cedarpy  # real cedarpy (host/Mesh) or the cedar-wasm facade (Nano)
except ImportError:  # pragma: no cover
    try:
        from cedar_wasm_shim import cedarpy  # type: ignore
    except ImportError:
        cedarpy = None  # type: ignore

_ACCOUNT = "123456789012"
_ALPHA = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz23456789"
_MAX_PAGE = 50


class _Err(Exception):
    def __init__(self, code, msg, status=400, extra=None):
        self.code, self.msg, self.status, self.extra = code, msg, status, extra or {}


def _json(doc):
    return {"status": 200, "headers": {"content-type": "application/x-amz-json-1.0", "x-amzn-requestid": "vyomi-avp"}, "body": json.dumps(doc).encode()}


def _fail(e):
    return {"status": e.status, "headers": {"content-type": "application/x-amz-json-1.0", "x-amzn-errortype": e.code, "x-amzn-requestid": "vyomi-avp"},
            "body": json.dumps({"__type": e.code, "message": e.msg, **e.extra}).encode()}


def _st(store) -> dict:
    s = store.account.setdefault("avp", {})
    s.setdefault("stores", {})
    s.setdefault("aliases", {})
    return s


def _iso(t=None):
    t = time.time() if t is None else t
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + ".%06dZ" % int((t % 1) * 1e6)


def _rid():
    n = uuid.uuid4().int
    out = ""
    for _ in range(22):
        n, r = divmod(n, len(_ALPHA))
        out += _ALPHA[r]
    return out


def _arn(sid):
    return f"arn:aws:verifiedpermissions::{_ACCOUNT}:policy-store/{sid}"


def _need(p, *names):
    for n in names:
        if p.get(n) in (None, ""):
            raise _Err("ValidationException", f"1 validation error detected: Value null at '{n}' failed to satisfy constraint: Member must not be null")


def _store_of(st, p, key="policyStoreId"):
    _need(p, key)
    sid = p[key]
    if sid in st["aliases"] and st["aliases"][sid]["state"] == "Active":
        sid = st["aliases"][sid]["policyStoreId"]
    if not re.fullmatch(r"[a-zA-Z0-9-]{1,64}", str(sid)) :
        raise _Err("ValidationException", f"Invalid policy store id {sid!r}.")
    s = st["stores"].get(sid)
    if not s:
        raise _Err("ResourceNotFoundException", f"Policy store {sid} not found.", 404, {"resourceId": sid, "resourceType": "AWS::VerifiedPermissions::PolicyStore"})
    return s


def _sub(s, kind, key, rtype):
    rec = s[kind].get(key)
    if not rec:
        raise _Err("ResourceNotFoundException", f"{rtype} {key} not found.", 404, {"resourceId": key, "resourceType": f"AWS::VerifiedPermissions::{rtype}"})
    return rec


def _page(items, p, key):
    mx = int(p.get("maxResults") or _MAX_PAGE)
    if mx < 1 or mx > 100:
        raise _Err("ValidationException", "maxResults must be between 1 and 100.")
    try:
        off = int(p.get("nextToken") or 0)
    except ValueError:
        raise _Err("ValidationException", "Invalid nextToken.")
    out = {key: items[off:off + mx]}
    if off + mx < len(items):
        out["nextToken"] = str(off + mx)
    return out


# ── Cedar text helpers ────────────────────────────────────────────────────────────────────────
_HEAD = re.compile(r"(?m)^\s*(?:@[\w.]+\s*\([^)]*\)\s*)*(permit|forbid)\s*\(")
_UID_RX = r'((?:[A-Za-z_]\w*::)*[A-Za-z_]\w*)::"((?:[^"\\]|\\.)*)"'


def _strip(text):
    return re.sub(r'"(?:[^"\\]|\\.)*"|//[^\n]*', lambda m: m.group(0) if m.group(0).startswith('"') else "", text)


def _count_policies(text):
    t = re.sub(r'"(?:[^"\\]|\\.)*"', '""', _strip(text))
    return len(re.findall(r"\b(?:permit|forbid)\s*\(", t))


def _scope(text):
    """-> (effect, principal, resource, actions) read from the policy head; unconstrained scopes -> None."""
    t = _strip(text)
    m = _HEAD.search(t)
    eff = m.group(1).capitalize() if m else "Permit"
    head = t[m.end():] if m else t
    depth, end = 1, 0
    for i, ch in enumerate(head):
        depth += ch == "("
        depth -= ch == ")"
        if depth == 0:
            end = i
            break
    scope = head[:end]

    def uid(slot):
        mm = re.search(rf"\b{slot}\s*(?:==|in)\s*{_UID_RX}", scope)
        return {"entityType": mm.group(1), "entityId": mm.group(2)} if mm else None
    acts = [{"actionType": a, "actionId": b} for a, b in re.findall(_UID_RX, (re.search(r"\baction\s*(?:==|in)\s*(\[[^\]]*\]|[^,]+)", scope) or [None, ""])[1])]
    return eff, uid("principal"), uid("resource"), acts


def _substitute(stmt, principal, resource):
    def q(u):
        return '%s::"%s"' % (u["entityType"], str(u["entityId"]).replace("\\", "\\\\").replace('"', '\\"'))
    if principal:
        stmt = stmt.replace("?principal", q(principal))
    if resource:
        stmt = stmt.replace("?resource", q(resource))
    return stmt


def _syntax(text, what="Policy"):
    if cedarpy is None:
        return
    try:
        if hasattr(cedarpy, "PolicySet"):   # real cedarpy: parse only (is_authorized would swallow a syntax error into a DENY)
            cedarpy.PolicySet.from_str(text)
            return
        cedarpy.is_authorized({"principal": {"type": "P", "id": "x"}, "action": {"type": "Action", "id": "x"}, "resource": {"type": "R", "id": "x"}, "context": {}},
                              text, [])
    except Exception as exc:  # noqa: BLE001
        raise _Err("ValidationException", f"{what} syntax error: {str(exc)[:300]}")


def _schema_obj(s):
    sc = s.get("schema")
    if not sc:
        return None
    try:
        return json.loads(sc)
    except ValueError:
        return None


def _validate_against_schema(s, text):
    if s["validationSettings"]["mode"] != "STRICT":
        return
    schema = _schema_obj(s)
    if schema is None:
        raise _Err("ValidationException", "Validation mode is STRICT but the policy store has no schema.")
    fn = getattr(cedarpy, "validate_policies", None) if cedarpy else None
    if fn is None:
        return   # the Nano wasm facade only checks syntax
    res = fn(text, schema)
    if not getattr(res, "validation_passed", True):
        errs = "; ".join(getattr(e, "error", str(e)) for e in (getattr(res, "errors", None) or getattr(res, "_errors", []) or []))
        raise _Err("ValidationException", f"Policy does not validate against the schema: {errs[:400]}")


# ── Policy / template views ───────────────────────────────────────────────────────────────────
def _policy_text(s, pol):
    d = pol["definition"]
    if "static" in d:
        return d["static"]["statement"]
    tl = d["templateLinked"]
    tpl = s["templates"].get(tl["policyTemplateId"])
    return _substitute(tpl["statement"], tl.get("principal"), tl.get("resource")) if tpl else ""


def _pol_view(s, pol, full):
    d = pol["definition"]
    eff, pr, rs, acts = _scope(_policy_text(s, pol))
    out = {"policyStoreId": s["policyStoreId"], "policyId": pol["policyId"], "policyType": "STATIC" if "static" in d else "TEMPLATE_LINKED",
           "createdDate": pol["createdDate"], "lastUpdatedDate": pol["lastUpdatedDate"], "effect": eff, "actions": acts}
    if pr:
        out["principal"] = pr
    if rs:
        out["resource"] = rs
    if pol.get("name"):
        out["name"] = pol["name"]
    view = {"static": {"description": d["static"].get("description", "")}} if "static" in d else {"templateLinked": {k: v for k, v in d["templateLinked"].items() if v}}
    if full and "static" in d:
        view = {"static": {"description": d["static"].get("description", ""), "statement": d["static"]["statement"]}}
    out["definition"] = view
    return out


def _check_definition(s, d, link_ok=True):
    if not isinstance(d, dict) or len(d) != 1 or not ({"static", "templateLinked"} & set(d)):
        raise _Err("ValidationException", "definition must be exactly one of static or templateLinked.")
    if "static" in d:
        stmt = d["static"].get("statement")
        if not isinstance(stmt, str) or not stmt.strip():
            raise _Err("ValidationException", "static.statement is required.")
        if _count_policies(stmt) != 1:
            raise _Err("ValidationException", "A static policy must contain exactly one Cedar policy.")
        _syntax(stmt)
        _validate_against_schema(s, stmt)
        return stmt
    tl = d["templateLinked"]
    tpl = _sub(s, "templates", tl.get("policyTemplateId") or "", "PolicyTemplate")
    for slot, need in (("principal", "?principal"), ("resource", "?resource")):
        if need in tpl["statement"] and not tl.get(slot):
            raise _Err("ValidationException", f"The template has a {need} slot; templateLinked.{slot} is required.")
        if need not in tpl["statement"] and tl.get(slot):
            raise _Err("ValidationException", f"The template has no {need} slot; templateLinked.{slot} must not be set.")
    text = _substitute(tpl["statement"], tl.get("principal"), tl.get("resource"))
    _validate_against_schema(s, text)
    return text


# ── Handlers: stores ──────────────────────────────────────────────────────────────────────────
def _store_view(s, full=False):
    out = {"policyStoreId": s["policyStoreId"], "arn": s["arn"], "createdDate": s["createdDate"], "lastUpdatedDate": s["lastUpdatedDate"]}
    if full:
        out.update({"validationSettings": s["validationSettings"], "deletionProtection": s["deletionProtection"], "cedarVersion": "CEDAR_4",
                    "encryptionState": s.get("encryption", {"default": {}}), "tags": s["tags"]})
    if s.get("description"):
        out["description"] = s["description"]
    return out


def _mode(vs):
    m = (vs or {}).get("mode")
    if m not in ("OFF", "STRICT"):
        raise _Err("ValidationException", "validationSettings.mode must be OFF or STRICT.")
    return {"mode": m}


def _create_store(st, p):
    _need(p, "validationSettings")
    tok = p.get("clientToken")
    if tok:
        for s in st["stores"].values():
            if s.get("clientToken") == tok:
                return _store_view(s)
    s = {"policyStoreId": _rid(), "validationSettings": _mode(p["validationSettings"]), "description": p.get("description", ""),
         "deletionProtection": {"mode": ((p.get("deletionProtection") or {}).get("mode") or "DISABLED")}, "tags": dict(p.get("tags") or {}),
         "createdDate": _iso(), "lastUpdatedDate": _iso(), "policies": {}, "templates": {}, "sources": {}, "schema": None, "schemaDates": None,
         "clientToken": tok, "encryption": p.get("encryptionSettings") and {"kmsEncryptionState": p["encryptionSettings"].get("kmsEncryptionSettings", {})} or {"default": {}}}
    if s["deletionProtection"]["mode"] not in ("ENABLED", "DISABLED"):
        raise _Err("ValidationException", "deletionProtection.mode must be ENABLED or DISABLED.")
    s["arn"] = _arn(s["policyStoreId"])
    st["stores"][s["policyStoreId"]] = s
    return _store_view(s)


def _update_store(st, p):
    s = _store_of(st, p)
    _need(p, "validationSettings")
    new = _mode(p["validationSettings"])
    if new["mode"] == "STRICT" and s["validationSettings"]["mode"] != "STRICT":
        schema = _schema_obj(s)
        if schema is None:
            raise _Err("ValidationException", "Cannot switch to STRICT validation: the policy store has no schema.")
        for pol in s["policies"].values():
            saved = s["validationSettings"]
            s["validationSettings"] = new
            try:
                _validate_against_schema(s, _policy_text(s, pol))
            except _Err as e:
                s["validationSettings"] = saved
                raise _Err("ValidationException", f"Existing policy {pol['policyId']} fails STRICT validation: {e.msg}")
            s["validationSettings"] = saved
    s["validationSettings"] = new
    if p.get("deletionProtection"):
        s["deletionProtection"] = {"mode": p["deletionProtection"].get("mode", "DISABLED")}
    if "description" in p:
        s["description"] = p["description"]
    s["lastUpdatedDate"] = _iso()
    return _store_view(s)


def _delete_store(st, p):
    s = _store_of(st, p)
    if s["deletionProtection"]["mode"] == "ENABLED":
        raise _Err("InvalidStateException", f"Policy store {s['policyStoreId']} has deletion protection enabled.")
    del st["stores"][s["policyStoreId"]]
    for k in [k for k, a in st["aliases"].items() if a["policyStoreId"] == s["policyStoreId"]]:
        st["aliases"][k]["state"] = "PendingDeletion"
    return {}


# ── Handlers: policies, templates, schema, sources ────────────────────────────────────────────
def _touch(s):
    s["lastUpdatedDate"] = _iso()


def _create_policy(st, p):
    s = _store_of(st, p)
    _need(p, "definition")
    if len(s["policies"]) >= 10000:
        raise _Err("ServiceQuotaExceededException", "Policy store policy quota reached.", 400)
    _check_definition(s, p["definition"])
    tok = p.get("clientToken")
    if tok:
        for x in s["policies"].values():
            if x.get("clientToken") == tok:
                return {k: v for k, v in _pol_view(s, x, False).items() if k in ("policyStoreId", "policyId", "policyType", "principal", "resource", "actions", "createdDate", "lastUpdatedDate", "effect")}
    now = _iso()
    pol = {"policyId": _rid(), "definition": p["definition"], "name": p.get("name"), "createdDate": now, "lastUpdatedDate": now, "clientToken": tok}
    s["policies"][pol["policyId"]] = pol
    _touch(s)
    v = _pol_view(s, pol, False)
    return {k: v[k] for k in ("policyStoreId", "policyId", "policyType", "principal", "resource", "actions", "createdDate", "lastUpdatedDate", "effect") if k in v}


def _update_policy(st, p):
    s = _store_of(st, p)
    _need(p, "policyId")
    pol = _sub(s, "policies", p["policyId"], "Policy")
    d = p.get("definition")
    if d:
        if "static" in pol["definition"] and "static" not in d:
            raise _Err("ValidationException", "A static policy can only be updated with a static definition.")
        if "templateLinked" in pol["definition"]:
            raise _Err("ValidationException", "Template-linked policies cannot be updated.")
        _check_definition(s, d)
        pol["definition"] = d
    if "name" in p:
        pol["name"] = p["name"]
    pol["lastUpdatedDate"] = _iso()
    _touch(s)
    v = _pol_view(s, pol, False)
    return {k: v[k] for k in ("policyStoreId", "policyId", "policyType", "principal", "resource", "actions", "createdDate", "lastUpdatedDate", "effect") if k in v}


def _create_template(st, p):
    s = _store_of(st, p)
    _need(p, "statement")
    stmt = p["statement"]
    if _count_policies(stmt) != 1 or ("?principal" not in stmt and "?resource" not in stmt):
        raise _Err("ValidationException", "A template must hold exactly one policy with a ?principal and/or ?resource slot.")
    _syntax(_substitute(stmt, {"entityType": "Probe", "entityId": "p"}, {"entityType": "Probe", "entityId": "r"}), "Template")
    now = _iso()
    t = {"policyTemplateId": _rid(), "statement": stmt, "description": p.get("description", ""), "name": p.get("name"), "createdDate": now, "lastUpdatedDate": now}
    s["templates"][t["policyTemplateId"]] = t
    _touch(s)
    return {"policyStoreId": s["policyStoreId"], "policyTemplateId": t["policyTemplateId"], "createdDate": now, "lastUpdatedDate": now}


def _update_template(st, p):
    s = _store_of(st, p)
    t = _sub(s, "templates", p.get("policyTemplateId") or "", "PolicyTemplate")
    _need(p, "statement")
    stmt = p["statement"]
    if _count_policies(stmt) != 1 or ("?principal" not in stmt and "?resource" not in stmt):
        raise _Err("ValidationException", "A template must hold exactly one policy with a ?principal and/or ?resource slot.")
    for pol in s["policies"].values():   # linked policies keep their slots: the new statement must still carry them
        tl = pol["definition"].get("templateLinked")
        if tl and tl["policyTemplateId"] == t["policyTemplateId"]:
            if (tl.get("principal") and "?principal" not in stmt) or (tl.get("resource") and "?resource" not in stmt):
                raise _Err("ValidationException", "The new statement drops a slot used by a template-linked policy.")
    _syntax(_substitute(stmt, {"entityType": "Probe", "entityId": "p"}, {"entityType": "Probe", "entityId": "r"}), "Template")
    t.update(statement=stmt, lastUpdatedDate=_iso())
    for k in ("description", "name"):
        if k in p:
            t[k] = p[k]
    _touch(s)
    return {"policyStoreId": s["policyStoreId"], "policyTemplateId": t["policyTemplateId"], "createdDate": t["createdDate"], "lastUpdatedDate": t["lastUpdatedDate"]}


def _delete_template(st, p):
    s = _store_of(st, p)
    t = _sub(s, "templates", p.get("policyTemplateId") or "", "PolicyTemplate")
    for pol in s["policies"].values():
        tl = pol["definition"].get("templateLinked")
        if tl and tl["policyTemplateId"] == t["policyTemplateId"]:
            raise _Err("ConflictException", f"Template {t['policyTemplateId']} is used by policy {pol['policyId']}.", 409,
                       {"resources": [{"resourceId": pol["policyId"], "resourceType": "AWS::VerifiedPermissions::Policy"}]})
    del s["templates"][t["policyTemplateId"]]
    _touch(s)
    return {}


def _ns_of(schema):
    return sorted(k for k in schema if k)


def _put_schema(st, p):
    s = _store_of(st, p)
    _need(p, "definition")
    raw = (p["definition"] or {}).get("cedarJson")
    if not isinstance(raw, str) or not raw.strip():
        raise _Err("ValidationException", "definition.cedarJson (a Cedar JSON schema string) is required.")
    try:
        doc = json.loads(raw)
        if not isinstance(doc, dict) or not doc:
            raise ValueError("must be a JSON object keyed by namespace")
    except ValueError as exc:
        raise _Err("ValidationException", f"Schema is not valid Cedar JSON: {exc}")
    for ns, body in doc.items():
        if not isinstance(body, dict) or not ({"entityTypes", "actions"} <= set(body)):
            raise _Err("ValidationException", f"Namespace {ns!r} must define entityTypes and actions.")
    if cedarpy is not None and hasattr(cedarpy, "Schema"):
        try:
            cedarpy.Schema.from_json_str(raw) if hasattr(cedarpy.Schema, "from_json_str") else None
        except Exception as exc:  # noqa: BLE001
            raise _Err("ValidationException", f"Schema rejected by the Cedar engine: {str(exc)[:300]}")
    if s["validationSettings"]["mode"] == "STRICT":
        old = s["schema"]
        s["schema"] = raw
        try:
            for pol in s["policies"].values():
                _validate_against_schema(s, _policy_text(s, pol))
        except _Err as e:
            s["schema"] = old
            raise _Err("ValidationException", f"Existing policy fails the new schema: {e.msg}")
    s["schema"] = raw
    now = _iso()
    s["schemaDates"] = [(s["schemaDates"] or [now])[0], now]
    _touch(s)
    return {"policyStoreId": s["policyStoreId"], "namespaces": _ns_of(doc), "createdDate": s["schemaDates"][0], "lastUpdatedDate": now}


def _get_schema(st, p):
    s = _store_of(st, p)
    if not s["schema"]:
        raise _Err("ResourceNotFoundException", f"Policy store {s['policyStoreId']} has no schema.", 404, {"resourceId": s["policyStoreId"], "resourceType": "AWS::VerifiedPermissions::Schema"})
    return {"policyStoreId": s["policyStoreId"], "schema": s["schema"], "createdDate": s["schemaDates"][0], "lastUpdatedDate": s["schemaDates"][1],
            "namespaces": _ns_of(json.loads(s["schema"]))}


_POOL_ARN = re.compile(r"^arn:aws:cognito-idp:([a-z0-9-]+):\d{12}:userpool/([\w-]+_[0-9a-zA-Z]+)$")


def _source_config(c):
    if not isinstance(c, dict) or len(c) != 1:
        raise _Err("ValidationException", "configuration must be exactly one of cognitoUserPoolConfiguration or openIdConnectConfiguration.")
    if "cognitoUserPoolConfiguration" in c:
        cc = c["cognitoUserPoolConfiguration"]
        if not _POOL_ARN.match(str(cc.get("userPoolArn", ""))):
            raise _Err("ValidationException", "cognitoUserPoolConfiguration.userPoolArn is not a valid Cognito user pool ARN.")
        return {"cognitoUserPoolConfiguration": {"userPoolArn": cc["userPoolArn"], "clientIds": list(cc.get("clientIds") or []),
                                                 **({"groupConfiguration": cc["groupConfiguration"]} if cc.get("groupConfiguration") else {})}}
    if "openIdConnectConfiguration" in c:
        oc = c["openIdConnectConfiguration"]
        if not str(oc.get("issuer", "")).startswith("https://"):
            raise _Err("ValidationException", "openIdConnectConfiguration.issuer must be an https URL.")
        ts = oc.get("tokenSelection") or {}
        if len(ts) != 1 or not ({"accessTokenOnly", "identityTokenOnly"} & set(ts)):
            raise _Err("ValidationException", "openIdConnectConfiguration.tokenSelection must be accessTokenOnly or identityTokenOnly.")
        return {"openIdConnectConfiguration": {k: v for k, v in oc.items() if v}}
    raise _Err("ValidationException", "Unknown identity source configuration.")


def _source_details(cfg):
    if "cognitoUserPoolConfiguration" in cfg:
        cc = cfg["cognitoUserPoolConfiguration"]
        m = _POOL_ARN.match(cc["userPoolArn"])
        return {"clientIds": cc["clientIds"], "userPoolArn": cc["userPoolArn"], "discoveryUrl": f"https://cognito-idp.{m.group(1)}.amazonaws.com/{m.group(2)}",
                "openIdIssuer": "COGNITO"}
    oc = cfg["openIdConnectConfiguration"]
    return {"openIdIssuer": "OIDC", "discoveryUrl": oc["issuer"].rstrip("/") + "/.well-known/openid-configuration", "clientIds": []}


def _src_view(s, src, with_cfg=True):
    out = {"createdDate": src["createdDate"], "lastUpdatedDate": src["lastUpdatedDate"], "identitySourceId": src["identitySourceId"],
           "policyStoreId": s["policyStoreId"], "principalEntityType": src["principalEntityType"], "details": _source_details(src["configuration"])}
    if with_cfg:
        out["configuration"] = src["configuration"]
    return out


def _create_source(st, p):
    s = _store_of(st, p)
    _need(p, "configuration")
    cfg = _source_config(p["configuration"])
    if len(s["sources"]) >= 10:
        raise _Err("ServiceQuotaExceededException", "At most 10 identity sources per policy store.")
    now = _iso()
    pet = p.get("principalEntityType") or ("AWS::Cognito::User" if "cognitoUserPoolConfiguration" in cfg else "User")
    src = {"identitySourceId": _rid(), "configuration": cfg, "principalEntityType": pet, "createdDate": now, "lastUpdatedDate": now}
    s["sources"][src["identitySourceId"]] = src
    _touch(s)
    return {"createdDate": now, "identitySourceId": src["identitySourceId"], "lastUpdatedDate": now, "policyStoreId": s["policyStoreId"]}


def _update_source(st, p):
    s = _store_of(st, p)
    src = _sub(s, "sources", p.get("identitySourceId") or "", "IdentitySource")
    _need(p, "updateConfiguration")
    u = p["updateConfiguration"]
    cur = src["configuration"]
    if "cognitoUserPoolConfiguration" in u and "cognitoUserPoolConfiguration" in cur:
        cc = dict(cur["cognitoUserPoolConfiguration"])
        cc.update({k: v for k, v in u["cognitoUserPoolConfiguration"].items() if v is not None})
        src["configuration"] = _source_config({"cognitoUserPoolConfiguration": cc})
    elif "openIdConnectConfiguration" in u and "openIdConnectConfiguration" in cur:
        oc = dict(cur["openIdConnectConfiguration"])
        oc.update({k: v for k, v in u["openIdConnectConfiguration"].items() if v is not None})
        src["configuration"] = _source_config({"openIdConnectConfiguration": oc})
    else:
        raise _Err("ValidationException", "updateConfiguration must match the identity source type.")
    if p.get("principalEntityType"):
        src["principalEntityType"] = p["principalEntityType"]
    src["lastUpdatedDate"] = _iso()
    _touch(s)
    return {"createdDate": src["createdDate"], "identitySourceId": src["identitySourceId"], "lastUpdatedDate": src["lastUpdatedDate"], "policyStoreId": s["policyStoreId"]}


# ── Authorization ─────────────────────────────────────────────────────────────────────────────
def _ident(v, tk, ik, what):
    if not isinstance(v, dict) or not v.get(tk) or v.get(ik) in (None, ""):
        raise _Err("ValidationException", f"{what} must carry {tk} and {ik}.")
    return {"type": v[tk], "id": v[ik]}


def _attr(v):
    """AVP AttributeValue union -> Cedar JSON value."""
    if not isinstance(v, dict) or len(v) != 1:
        raise _Err("ValidationException", "An attribute value must be a union with exactly one member.")
    k, x = next(iter(v.items()))
    if k in ("boolean", "long", "string"):
        return x
    if k == "entityIdentifier":
        return {"__entity": {"type": x["entityType"], "id": x["entityId"]}}
    if k == "set":
        return [_attr(i) for i in x]
    if k == "record":
        return {a: _attr(b) for a, b in x.items()}
    if k == "ipaddr":
        return {"__extn": {"fn": "ip", "arg": x}}
    if k == "decimal":
        return {"__extn": {"fn": "decimal", "arg": x}}
    raise _Err("ValidationException", f"Unsupported attribute value type {k!r}.")


def _context(c):
    if not c:
        return {}
    if "cedarJson" in c:
        try:
            return json.loads(c["cedarJson"])
        except ValueError:
            raise _Err("ValidationException", "context.cedarJson is not valid JSON.")
    return {a: _attr(b) for a, b in (c.get("contextMap") or {}).items()}


def _entities(e):
    if not e:
        return []
    if "cedarJson" in e:
        try:
            doc = json.loads(e["cedarJson"])
        except ValueError:
            raise _Err("ValidationException", "entities.cedarJson is not valid JSON.")
        return doc if isinstance(doc, list) else [doc]
    out = []
    for it in e.get("entityList") or []:
        i = it["identifier"]
        out.append({"uid": {"type": i["entityType"], "id": i["entityId"]}, "attrs": {a: _attr(b) for a, b in (it.get("attributes") or {}).items()},
                    "parents": [{"type": q["entityType"], "id": q["entityId"]} for q in it.get("parents") or []]})
    return out


def _policy_set(s):
    ids, texts = [], []
    for pol in s["policies"].values():
        t = _policy_text(s, pol).strip()
        if t:
            ids.append(pol["policyId"])
            texts.append(t)
    return ids, "\n".join(texts)


def _evaluate(s, principal, action, resource, context, entities):
    if cedarpy is None:
        raise _Err("ValidationException", "No Cedar engine is available in this context (cedarpy / cedar-wasm).", 500)
    ids, text = _policy_set(s)
    req = {"principal": principal, "action": action, "resource": resource, "context": context}
    try:
        r = cedarpy.is_authorized(req, text, entities)
    except Exception as exc:  # noqa: BLE001
        if "CedarUnavailable" in type(exc).__name__:
            raise _Err("InternalServerException", str(exc), 500)
        raise _Err("ValidationException", f"Authorization request is invalid: {str(exc)[:300]}")
    diag = r.diagnostics
    reasons = list(getattr(diag, "reasons", None) or getattr(diag, "reason", None) or [])
    errs = list(getattr(diag, "errors", None) or [])
    # cedar names policies policy0..N in statement order; map them back to this store's ids
    def pid(c):
        m = re.fullmatch(r"policy(\d+)", str(c))
        return ids[int(m.group(1))] if m and int(m.group(1)) < len(ids) else str(c)
    errors = []
    for e in errs:
        msg = str(getattr(e, "error", e))
        errors.append({"errorDescription": re.sub(r"`policy(\d+)`", lambda m: "`%s`" % (ids[int(m.group(1))] if int(m.group(1)) < len(ids) else m.group(0)), msg)})
    allowed = getattr(r, "allowed", None)
    if allowed is None:
        allowed = str(r.decision).endswith("Allow")
    return {"decision": "ALLOW" if allowed else "DENY", "determiningPolicies": [{"policyId": pid(c)} for c in reasons], "errors": errors}


def _is_authorized(st, p):
    s = _store_of(st, p)
    a = _ident(p.get("action"), "actionType", "actionId", "action")
    pr = _ident(p.get("principal"), "entityType", "entityId", "principal")
    rs = _ident(p.get("resource"), "entityType", "entityId", "resource")
    return _evaluate(s, pr, a, rs, _context(p.get("context")), _entities(p.get("entities")))


def _batch_authorized(st, p):
    s = _store_of(st, p)
    reqs = p.get("requests") or []
    if not 1 <= len(reqs) <= 30:
        raise _Err("ValidationException", "requests must hold between 1 and 30 items.")
    ents = _entities(p.get("entities"))
    out = []
    for r in reqs:
        a = _ident(r.get("action"), "actionType", "actionId", "action")
        pr = _ident(r.get("principal"), "entityType", "entityId", "principal")
        rs = _ident(r.get("resource"), "entityType", "entityId", "resource")
        out.append({"request": {k: r[k] for k in ("principal", "action", "resource", "context") if k in r}, **_evaluate(s, pr, a, rs, _context(r.get("context")), ents)})
    return {"results": out}


def _jwt_claims(tok, what):
    try:
        h, b, _sig = str(tok).split(".")
        return json.loads(base64.urlsafe_b64decode(b + "=" * (-len(b) % 4)))
    except Exception:  # noqa: BLE001
        raise _Err("ValidationException", f"{what} is not a well-formed JWT.")


def _claim_val(v):
    if isinstance(v, bool) or isinstance(v, (int, str)):
        return v
    if isinstance(v, float):
        return int(v)
    if isinstance(v, list):
        return [_claim_val(x) for x in v]
    if isinstance(v, dict):
        return {k: _claim_val(x) for k, x in v.items()}
    return str(v)


def _token_principal(s, p):
    """-> (principal uid, extra entity dicts) from the identity / access token and the matching identity source."""
    tok = p.get("identityToken") or p.get("accessToken")
    if not tok:
        raise _Err("ValidationException", "identityToken or accessToken is required.")
    if p.get("identityToken") and p.get("accessToken"):
        raise _Err("ValidationException", "Provide identityToken or accessToken, not both.")
    claims = _jwt_claims(tok, "The token")
    if "exp" in claims and float(claims["exp"]) < time.time():
        raise _Err("ValidationException", "The token has expired.")
    iss = str(claims.get("iss", "")).rstrip("/")
    use = claims.get("token_use")
    is_id = bool(p.get("identityToken"))
    if use and use != ("id" if is_id else "access"):
        raise _Err("ValidationException", f"token_use is {use!r} but the {'identityToken' if is_id else 'accessToken'} parameter was used.")
    for src in s["sources"].values():
        cfg = src["configuration"]
        if "cognitoUserPoolConfiguration" in cfg:
            cc = cfg["cognitoUserPoolConfiguration"]
            m = _POOL_ARN.match(cc["userPoolArn"])
            if not iss.endswith("/" + m.group(2)):
                continue
            cid = claims.get("aud") if is_id else claims.get("client_id")
            if cc["clientIds"] and cid not in cc["clientIds"]:
                raise _Err("ValidationException", "The token's client is not one of the identity source's clientIds.")
            sub = claims.get("sub")
            if not sub:
                raise _Err("ValidationException", "The token has no sub claim.")
            uid = {"type": src["principalEntityType"], "id": f"{m.group(2)}|{sub}"}
            parents, extra = [], []
            gc = cc.get("groupConfiguration")
            if gc and claims.get("cognito:groups"):
                for g in claims["cognito:groups"]:
                    gid = {"type": gc["groupEntityType"], "id": f"{m.group(2)}|{g}"}
                    parents.append(gid)
                    extra.append({"uid": gid, "attrs": {}, "parents": []})
            attrs = {k: _claim_val(v) for k, v in claims.items() if k not in ("cognito:groups",)}
            return uid, [{"uid": uid, "attrs": attrs, "parents": parents}] + extra
        oc = cfg["openIdConnectConfiguration"]
        if iss != oc["issuer"].rstrip("/"):
            continue
        sel = oc["tokenSelection"]
        sc = sel.get("identityTokenOnly") if is_id else sel.get("accessTokenOnly")
        if sc is None:
            continue
        claim = sc.get("principalIdClaim") or "sub"
        want = sc.get("clientIds") if is_id else sc.get("audiences")
        aud = claims.get("aud")
        auds = aud if isinstance(aud, list) else [aud]
        if want and not set(want) & set(auds):
            raise _Err("ValidationException", "The token's audience is not accepted by the identity source.")
        if claims.get(claim) in (None, ""):
            raise _Err("ValidationException", f"The token has no {claim} claim.")
        prefix = oc.get("entityIdPrefix")
        uid = {"type": src["principalEntityType"], "id": (prefix + "|" if prefix else "") + str(claims[claim])}
        parents, extra = [], []
        gc = oc.get("groupConfiguration")
        if gc and isinstance(claims.get(gc.get("groupClaim")), list):
            for g in claims[gc["groupClaim"]]:
                gid = {"type": gc["groupEntityType"], "id": (prefix + "|" if prefix else "") + str(g)}
                parents.append(gid)
                extra.append({"uid": gid, "attrs": {}, "parents": []})
        return uid, [{"uid": uid, "attrs": {k: _claim_val(v) for k, v in claims.items()}, "parents": parents}] + extra
    raise _Err("ValidationException", "The token's issuer does not match any identity source of this policy store.")


def _is_authorized_token(st, p):
    s = _store_of(st, p)
    uid, ents = _token_principal(s, p)
    a = _ident(p.get("action"), "actionType", "actionId", "action") if p.get("action") else None
    rs = _ident(p.get("resource"), "entityType", "entityId", "resource") if p.get("resource") else None
    if not a or not rs:
        raise _Err("ValidationException", "action and resource are required.")
    allents = _entities(p.get("entities")) + ents
    out = _evaluate(s, uid, a, rs, _context(p.get("context")), allents)
    out["principal"] = {"entityType": uid["type"], "entityId": uid["id"]}
    return out


def _batch_authorized_token(st, p):
    s = _store_of(st, p)
    uid, ents = _token_principal(s, p)
    reqs = p.get("requests") or []
    if not 1 <= len(reqs) <= 30:
        raise _Err("ValidationException", "requests must hold between 1 and 30 items.")
    base = _entities(p.get("entities")) + ents
    res = []
    for r in reqs:
        a = _ident(r.get("action"), "actionType", "actionId", "action")
        rs = _ident(r.get("resource"), "entityType", "entityId", "resource")
        res.append({"request": {k: r[k] for k in ("action", "resource", "context") if k in r}, **_evaluate(s, uid, a, rs, _context(r.get("context")), base)})
    return {"principal": {"entityType": uid["type"], "entityId": uid["id"]}, "results": res}


# ── Aliases, tags ─────────────────────────────────────────────────────────────────────────────
def _alias_name(n):
    if not re.fullmatch(r"policy-store-alias/[a-zA-Z0-9-_]{1,128}", str(n or "")):
        raise _Err("ValidationException", "aliasName must be policy-store-alias/<name> (letters, digits, - and _).")
    return n


def _alias_view(a):
    return {"aliasName": a["aliasName"], "policyStoreId": a["policyStoreId"], "aliasArn": f"arn:aws:verifiedpermissions::{_ACCOUNT}:{a['aliasName']}",
            "createdAt": a["createdAt"], "state": a["state"]}


def _tag_target(st, arn):
    m = re.fullmatch(r"arn:aws:verifiedpermissions::\d{12}:policy-store/([\w-]+)", str(arn or ""))
    if not m or m.group(1) not in st["stores"]:
        raise _Err("ResourceNotFoundException", f"Resource {arn} not found.", 404, {"resourceId": str(arn), "resourceType": "AWS::VerifiedPermissions::PolicyStore"})
    return st["stores"][m.group(1)]


def _tag(st, p):
    s = _tag_target(st, p.get("resourceArn"))
    tags = p.get("tags") or {}
    if len(s["tags"]) + len([k for k in tags if k not in s["tags"]]) > 50:
        raise _Err("ValidationException", "A resource can have at most 50 tags.")
    s["tags"].update({str(k): str(v) for k, v in tags.items()})
    return {}


def _untag(st, p):
    s = _tag_target(st, p.get("resourceArn"))
    for k in p.get("tagKeys") or []:
        s["tags"].pop(k, None)
    return {}


def _op_table():
    def gp(st, p):
        s = _store_of(st, p)
        return _pol_view(s, _sub(s, "policies", p.get("policyId") or "", "Policy"), True)

    def dp(st, p):
        s = _store_of(st, p)
        _sub(s, "policies", p.get("policyId") or "", "Policy")
        del s["policies"][p["policyId"]]
        _touch(s)
        return {}

    def lp(st, p):
        s = _store_of(st, p)
        items = list(s["policies"].values())
        f = p.get("filter") or {}
        if f.get("policyType"):
            items = [x for x in items if ("STATIC" if "static" in x["definition"] else "TEMPLATE_LINKED") == f["policyType"]]
        if f.get("policyTemplateId"):
            items = [x for x in items if x["definition"].get("templateLinked", {}).get("policyTemplateId") == f["policyTemplateId"]]
        for slot in ("principal", "resource"):
            ref = (f.get(slot) or {}).get("identifier")
            if ref:
                items = [x for x in items if _pol_view(s, x, False).get(slot) == ref]
        r = _page([_pol_view(s, x, False) for x in items], p, "policies")
        return r

    def gt(st, p):
        s = _store_of(st, p)
        t = _sub(s, "templates", p.get("policyTemplateId") or "", "PolicyTemplate")
        return {"policyStoreId": s["policyStoreId"], "policyTemplateId": t["policyTemplateId"], "statement": t["statement"], "description": t["description"],
                "createdDate": t["createdDate"], "lastUpdatedDate": t["lastUpdatedDate"], **({"name": t["name"]} if t.get("name") else {})}

    def lt(st, p):
        s = _store_of(st, p)
        return _page([{"policyStoreId": s["policyStoreId"], "policyTemplateId": t["policyTemplateId"], "description": t["description"], "createdDate": t["createdDate"],
                       "lastUpdatedDate": t["lastUpdatedDate"], **({"name": t["name"]} if t.get("name") else {})} for t in s["templates"].values()], p, "policyTemplates")

    def gs(st, p):
        s = _store_of(st, p)
        return _src_view(s, _sub(s, "sources", p.get("identitySourceId") or "", "IdentitySource"))

    def ds(st, p):
        s = _store_of(st, p)
        _sub(s, "sources", p.get("identitySourceId") or "", "IdentitySource")
        del s["sources"][p["identitySourceId"]]
        _touch(s)
        return {}

    def ls(st, p):
        s = _store_of(st, p)
        items = list(s["sources"].values())
        for f in p.get("filters") or []:
            if f.get("principalEntityType"):
                items = [x for x in items if x["principalEntityType"] == f["principalEntityType"]]
        return _page([_src_view(s, x) for x in items], p, "identitySources")

    def get_store(st, p):
        return _store_view(_store_of(st, p), True)

    def lstores(st, p):
        return _page([_store_view(s) for s in st["stores"].values()], p, "policyStores")

    def bgp(st, p):
        res, errs = [], []
        reqs = p.get("requests") or []
        if not 1 <= len(reqs) <= 100:
            raise _Err("ValidationException", "requests must hold between 1 and 100 items.")
        for r in reqs:
            try:
                s = _store_of(st, r)
                v = _pol_view(s, _sub(s, "policies", r.get("policyId") or "", "Policy"), True)
                v.pop("definition", None)
                res.append({**v, "definition": _pol_view(s, s["policies"][r["policyId"]], True)["definition"]})
            except _Err as e:
                errs.append({"code": "POLICY_NOT_FOUND" if e.code == "ResourceNotFoundException" else "POLICY_STORE_NOT_FOUND", "policyStoreId": r.get("policyStoreId", ""),
                             "policyId": r.get("policyId", ""), "message": e.msg})
        return {"results": res, "errors": errs}

    def calias(st, p):
        _need(p, "policyStoreId")
        name = _alias_name(p.get("aliasName"))
        s = _store_of(st, p)
        if name in st["aliases"] and st["aliases"][name]["state"] == "Active":
            raise _Err("ConflictException", f"Alias {name} already exists.", 409, {"resources": [{"resourceId": name, "resourceType": "AWS::VerifiedPermissions::PolicyStoreAlias"}]})
        st["aliases"][name] = {"aliasName": name, "policyStoreId": s["policyStoreId"], "createdAt": _iso(), "state": "Active"}
        a = _alias_view(st["aliases"][name])
        return {k: a[k] for k in ("aliasName", "aliasArn", "policyStoreId", "createdAt")}

    def galias(st, p):
        a = st["aliases"].get(_alias_name(p.get("aliasName")))
        if not a:
            raise _Err("ResourceNotFoundException", f"Alias {p['aliasName']} not found.", 404, {"resourceId": p["aliasName"], "resourceType": "AWS::VerifiedPermissions::PolicyStoreAlias"})
        return _alias_view(a)

    def dalias(st, p):
        a = st["aliases"].get(_alias_name(p.get("aliasName")))
        if not a:
            raise _Err("ResourceNotFoundException", f"Alias {p['aliasName']} not found.", 404, {"resourceId": p["aliasName"], "resourceType": "AWS::VerifiedPermissions::PolicyStoreAlias"})
        del st["aliases"][a["aliasName"]]
        return {}

    def lalias(st, p):
        items = list(st["aliases"].values())
        sid = (p.get("filter") or {}).get("policyStoreId")
        if sid:
            items = [a for a in items if a["policyStoreId"] == sid]
        return _page([_alias_view(a) for a in items], p, "policyStoreAliases")

    def ltags(st, p):
        return {"tags": dict(_tag_target(st, p.get("resourceArn"))["tags"])}

    return {
        "CreatePolicyStore": _create_store, "GetPolicyStore": get_store, "UpdatePolicyStore": _update_store, "DeletePolicyStore": _delete_store, "ListPolicyStores": lstores,
        "CreatePolicy": _create_policy, "GetPolicy": gp, "UpdatePolicy": _update_policy, "DeletePolicy": dp, "ListPolicies": lp, "BatchGetPolicy": bgp,
        "CreatePolicyTemplate": _create_template, "GetPolicyTemplate": gt, "UpdatePolicyTemplate": _update_template, "DeletePolicyTemplate": _delete_template, "ListPolicyTemplates": lt,
        "PutSchema": _put_schema, "GetSchema": _get_schema,
        "CreateIdentitySource": _create_source, "GetIdentitySource": gs, "UpdateIdentitySource": _update_source, "DeleteIdentitySource": ds, "ListIdentitySources": ls,
        "IsAuthorized": _is_authorized, "BatchIsAuthorized": _batch_authorized, "IsAuthorizedWithToken": _is_authorized_token, "BatchIsAuthorizedWithToken": _batch_authorized_token,
        "CreatePolicyStoreAlias": calias, "GetPolicyStoreAlias": galias, "DeletePolicyStoreAlias": dalias, "ListPolicyStoreAliases": lalias,
        "TagResource": _tag, "UntagResource": _untag, "ListTagsForResource": ltags,
    }


_OPS = _op_table()
_MUTATING = {n for n in _OPS if n.startswith(("Create", "Update", "Delete", "Put")) or n in ("TagResource", "UntagResource")}


def handle(store, target: str, body: bytes) -> dict:
    """Serve one ``VerifiedPermissions.<Operation>`` JSON 1.0 call -> router response dict."""
    op = (target or "").rsplit(".", 1)[-1]
    fn = _OPS.get(op)
    if fn is None:
        return _fail(_Err("UnknownOperationException", f"Unknown operation {op!r}.", 400))
    try:
        p = json.loads(body) if body else {}
        if not isinstance(p, dict):
            raise _Err("SerializationException", "The request body must be a JSON object.")
    except ValueError:
        return _fail(_Err("SerializationException", "The request body is not valid JSON."))
    try:
        out = fn(_st(store), p)
    except _Err as e:
        return _fail(e)
    if op in _MUTATING:
        try:
            store.persist()
        except Exception:  # noqa: BLE001
            pass
    return _json(out)
