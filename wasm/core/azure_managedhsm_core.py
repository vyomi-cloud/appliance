# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""Azure Key Vault Managed HSM (Microsoft.KeyVault/managedHSMs) - substrate-independent (stdlib only; Pyodide-loadable).

Two planes, one module:

ARM management plane (`handle_arm`, hooked in core/azure_arm_core.py before the generic engine)
  PUT/PATCH/GET/DELETE  .../providers/Microsoft.KeyVault/managedHSMs/{name}     (create needs sku + initialAdminObjectIds + tenantId)
  GET                   .../providers/Microsoft.KeyVault/managedHSMs            (resource group / subscription lists)
  GET                   /subscriptions/{s}/providers/Microsoft.KeyVault/deletedManagedHSMs   (soft-deleted pools; DELETE = soft delete)
  GET/POST              /subscriptions/{s}/providers/Microsoft.KeyVault/locations/{l}/deletedManagedHSMs/{name}[/purge]
  PUT  with properties.createMode = "recover" restores a soft-deleted pool (its keys and role assignments come back)
  POST /subscriptions/{s}/providers/Microsoft.KeyVault/checkMhsmNameAvailability
  A new pool is `NotActivated` (properties.securityDomainProperties.activationStatus, provisioningState `Provisioned`):
  no key operation works until its security domain has been downloaded.

Data plane (`dispatch`; `{name}.managedhsm.azure.net` host, `x-vyomi-hsm` header or `/azure-data/managedhsm/{name}/` prefix)
  POST /securitydomain/download            body {"CertificateInfo": {"certificates": [{"x5c": [...]}, ...], "required": N}}
                                            -> {"value": <security-domain token>}; activates the pool
  POST /securitydomain/upload              restore a downloaded token onto a NotActivated pool (activates it)
  GET  /securitydomain/upload/pending | /securitydomain/download/pending | /securitydomain/transferkey
  GET/PUT/DELETE /{scope}/providers/Microsoft.Authorization/roleAssignments[/{name}]       local RBAC (scope "/" , "/keys", "/keys/{k}")
  GET/PUT/DELETE /{scope}/providers/Microsoft.Authorization/roleDefinitions[/{id}]         built-in + custom local roles
  /keys ...                                 the SAME key engine as Key Vault (core/azure_keyvault_keys_core.py), keys scoped to the
                                            pool, kty reported as RSA-HSM / EC-HSM / oct-HSM, RBAC-enforced per request

Honest limits: the security-domain token proves identity of the pool (HMAC-signed, shares + quorum recorded) but does NOT wrap the pool's key
material, so restoring it onto a different pool does not bring keys across; there is no real HSM hardware or FIPS 140-3 boundary; key release,
BYOK transfer and full-HSM backup/restore (`/backup`, `/restore`) are not implemented; the data plane acts as one principal
(`x-vyomi-principal` header, default 11111111-1111-1111-1111-111111111111) - a pool whose initialAdminObjectIds omit that principal answers
403 until a role assignment grants it (as a real pool does). Built-in role GUIDs are those published by Microsoft; verify before relying on them.
"""
from __future__ import annotations

import base64
import datetime as _dt
import hashlib
import hmac
import json
import re
import uuid
from urllib.parse import unquote

try:
    from core import azure_keyvault_keys_core as kvkeys
except ImportError:                                    # pragma: no cover - Pyodide flat layout
    import azure_keyvault_keys_core as kvkeys          # type: ignore

HSM_T = "Microsoft.KeyVault/managedHSMs"
DEL_T = "Microsoft.KeyVault/locations/deletedManagedHSMs"
CALLER = "11111111-1111-1111-1111-111111111111"
API = "7.4"
SD_SECRET = b"vyomi-managedhsm-security-domain"
NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9-]{1,22}[A-Za-z0-9]$")
SKUS = {"Standard_B1": "B", "Custom_B32": "B", "Custom_B6": "B"}
RETENTION_DEFAULT = 90

ADMIN, OFFICER, USER, AUDITOR, ENC_USER, BACKUP = (
    "a290e904-7015-4bba-90c8-60543313cdb4", "515eb02d-2335-4d2d-92f2-b1cbdf9c3778", "21dbd100-6940-42c2-9190-5d6cb909625b",
    "2c18b078-7c48-4d3a-af88-5a3a1b3f82b3", "33413926-3206-4cdd-b39a-83574fe37a17", "7b127d3c-77bd-4e3e-bbe0-dbb8971fa7f8")
_KP = "Microsoft.KeyVault/managedHsm/keys/"
BUILTIN_ROLES = {
    ADMIN: ("Managed HSM Administrator", ["Microsoft.KeyVault/managedHsm/*"]),
    OFFICER: ("Managed HSM Crypto Officer", [_KP + x for x in ("read/action", "write/action", "delete", "import/action", "backup/action", "restore/action", "recover/action", "purge/action")]),
    USER: ("Managed HSM Crypto User", [_KP + x for x in ("read/action", "write/action", "encrypt/action", "decrypt/action", "sign/action", "verify/action", "wrap/action", "unwrap/action")]),
    AUDITOR: ("Managed HSM Crypto Auditor", [_KP + "read/action"]),
    ENC_USER: ("Managed HSM Crypto Service Encryption User", [_KP + x for x in ("read/action", "wrap/action", "unwrap/action")]),
    BACKUP: ("Managed HSM Backup", [_KP + x for x in ("backup/action", "restore/action")]),
}


def _now():
    return _dt.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S.0000000Z")


def _err(status, code, message):
    return {"status": status, "headers": {}, "body": {"error": {"code": code, "message": message}}}


def _ok(body, status=200):
    return {"status": status, "headers": {}, "body": body}


# ───────────────────────────── ARM management plane ─────────────────────────────
_ARM_RE = re.compile(r"^/subscriptions/([^/]+)(?:/resourcegroups/([^/]+))?/providers/microsoft\.keyvault/"
                     r"(managedhsms|deletedmanagedhsms|checkmhsmnameavailability|locations/([^/]+)/deletedmanagedhsms)(?:/([^/]+))?(?:/([^/]+))?$", re.I)


def handles_arm(path):
    return bool(_ARM_RE.match(str(path).split("?", 1)[0].rstrip("/")))


def _key(sub, rg, name):
    return "/subscriptions/%s/resourcegroups/%s/providers/microsoft.keyvault/managedhsms/%s" % (sub, rg, name)


def _dkey(sub, loc, name):
    return "/subscriptions/%s/providers/microsoft.keyvault/locations/%s/deletedmanagedhsms/%s" % (sub, loc, name)


def _is(r, t):
    return isinstance(r, dict) and str(r.get("_type") or "").lower() == t.lower()


def _live(state):
    return [r for r in state.values() if _is(r, HSM_T)]


def _deleted(state):
    return [r for r in state.values() if _is(r, DEL_T)]


def _find(state, sub, name):
    return next((r for r in _live(state) if r.get("_sub", "").lower() == sub.lower() and r["name"].lower() == name.lower()), None)


def _view(rec):
    return {k: v for k, v in rec.items() if not k.startswith("_")}


def _del_view(rec):
    return {k: v for k, v in rec.items() if not k.startswith("_")}


def _rg_exists(state, sub, rg):
    return ("/subscriptions/%s/resourcegroups/%s" % (sub, rg)).lower() in state or not any(
        isinstance(k, str) and k.count("/") == 4 and k.startswith("/subscriptions/") for k in state)   # an engine without RG records: lenient


def _validate_create(body, name):
    if not NAME_RE.match(name):
        return "The name must be 3-24 characters: letters, digits and hyphens, starting with a letter, ending with a letter or digit."
    if not body.get("location"):
        return "The 'location' property is required."
    sku = body.get("sku") or {}
    if sku.get("name") not in SKUS:
        return "The sku.name must be one of: %s." % ", ".join(sorted(SKUS))
    p = body.get("properties") or {}
    if p.get("createMode") != "recover":
        if not p.get("tenantId"):
            return "properties.tenantId is required."
        admins = p.get("initialAdminObjectIds")
        if not isinstance(admins, list) or not admins:
            return "properties.initialAdminObjectIds must hold at least one object id."
    ret = p.get("softDeleteRetentionInDays")
    if ret is not None and not (7 <= int(ret) <= 90):
        return "softDeleteRetentionInDays must be between 7 and 90."
    return None


def handle_arm(state, method, path, query=None, body=None, base=""):
    """-> ARM response dict, or None when `path` is not a Managed HSM path."""
    p = str(path).split("?", 1)[0].rstrip("/")
    m = _ARM_RE.match(p)
    if not m:
        return None
    method = (method or "GET").upper()
    body = body if isinstance(body, dict) else {}
    sub, rg, coll, loc, a, b = m.group(1), m.group(2), m.group(3).lower(), m.group(4), m.group(5), m.group(6)
    if coll == "checkmhsmnameavailability":
        if method != "POST":
            return _err(405, "MethodNotAllowed", "Use POST.")
        n = str(body.get("name") or "")
        if not NAME_RE.match(n):
            return _ok({"nameAvailable": False, "reason": "Invalid", "message": "The name is invalid."})
        taken = _find(state, sub, n) is not None or any(d["name"].lower() == n.lower() for d in _deleted(state))
        return _ok({"nameAvailable": not taken, "reason": "AlreadyExists" if taken else None,
                    "message": "The name '%s' is already in use." % n if taken else None})
    if coll == "deletedmanagedhsms" or loc:
        return _deleted_plane(state, method, sub, loc, a, b)
    if a is None:
        if method != "GET":
            return _err(405, "MethodNotAllowed", "Use GET to list managed HSMs.")
        items = [r for r in _live(state) if r.get("_sub", "").lower() == sub.lower() and (rg is None or (r.get("_rg") or "").lower() == rg.lower())]
        return _ok({"value": [_view(r) for r in sorted(items, key=lambda x: x["name"].lower())]})
    if rg is None:
        return _err(400, "InvalidResourceId", "A resource group is required.")
    name = a
    rec = _find(state, sub, name)
    if b is not None:
        return _err(404, "NotFound", "Unsupported managed HSM sub-resource '%s'." % b)
    if method == "GET":
        if rec is None or (rec.get("_rg") or "").lower() != rg.lower():
            return _err(404, "ResourceNotFound", "The Resource 'Microsoft.KeyVault/managedHSMs/%s' under resource group '%s' was not found." % (name, rg))
        return _ok(_view(rec))
    if method in ("PUT", "PATCH"):
        if method == "PATCH" and rec is None:
            return _err(404, "ResourceNotFound", "The Resource 'Microsoft.KeyVault/managedHSMs/%s' was not found." % name)
        if rec is None:
            if not _rg_exists(state, sub, rg):
                return _err(404, "ResourceGroupNotFound", "Resource group '%s' could not be found." % rg)
            props = body.get("properties") or {}
            gone = next((d for d in _deleted(state) if d["name"].lower() == name.lower() and d["_sub"].lower() == sub.lower()), None)
            if props.get("createMode") == "recover":
                if gone is None:
                    return _err(404, "DeletedManagedHsmNotFound", "A soft-deleted managed HSM named '%s' was not found." % name)
                rec = gone["_record"]
                rec["properties"]["provisioningState"] = "Succeeded" if rec["properties"].get("securityDomainProperties", {}).get("activationStatus") != "Active" else "Activated"
                state.pop(_dkey(sub, gone["properties"]["location"], name).lower(), None)
                state[_key(sub, rg, name)] = rec
                return _ok(_view(rec), 200)
            if gone is not None:
                return _err(409, "ConflictError", "A managed HSM named '%s' is soft-deleted; recover it (createMode=recover) or purge it first." % name)
            bad = _validate_create(body, name)
            if bad:
                return _err(400, "BadRequest", bad)
            rid = "/subscriptions/%s/resourceGroups/%s/providers/Microsoft.KeyVault/managedHSMs/%s" % (sub, rg, name)
            hsm_uri = (base or "") + "/azure-data/managedhsm/%s/" % name if base is not None and base != "" else "https://%s.managedhsm.azure.net/" % name
            rec = {"id": rid, "name": name, "type": HSM_T, "location": body["location"], "tags": dict(body.get("tags") or {}),
                   "sku": {"family": "B", "name": body["sku"]["name"]},
                   "properties": {
                       "tenantId": props["tenantId"], "initialAdminObjectIds": list(props["initialAdminObjectIds"]),
                       "hsmUri": hsm_uri, "enableSoftDelete": True,
                       "softDeleteRetentionInDays": int(props.get("softDeleteRetentionInDays") or RETENTION_DEFAULT),
                       "enablePurgeProtection": bool(props.get("enablePurgeProtection", False)),
                       "publicNetworkAccess": props.get("publicNetworkAccess") or "Enabled",
                       "networkAcls": props.get("networkAcls") or {"bypass": "AzureServices", "defaultAction": "Allow"},
                       "provisioningState": "Provisioned",
                       "statusMessage": "The Managed HSM is provisioned and not yet activated. Download its security domain to activate it.",
                       "securityDomainProperties": {"activationStatus": "NotActivated", "activationStatusMessage": "Security domain has not been downloaded."},
                       "createMode": None},
                   "systemData": {"createdAt": _now(), "lastModifiedAt": _now()},
                   "_type": HSM_T, "_sub": sub, "_rg": rg, "_gen": uuid.uuid4().hex[:12], "_rbac": {}, "_roles": {}, "_created": _now()}
            rec["properties"].pop("createMode")
            state[_key(sub, rg, name)] = rec
            return _ok(_view(rec), 201)
        if (rec.get("_rg") or "").lower() != rg.lower():
            return _err(404, "ResourceNotFound", "The managed HSM '%s' was not found in resource group '%s'." % (name, rg))
        props = body.get("properties") or {}
        if "initialAdminObjectIds" in props and list(props["initialAdminObjectIds"]) != rec["properties"]["initialAdminObjectIds"] and method == "PUT":
            return _err(400, "BadRequest", "initialAdminObjectIds can not be changed after creation; use local role assignments.")
        if props.get("enablePurgeProtection") is False and rec["properties"].get("enablePurgeProtection"):
            return _err(400, "BadRequest", "Purge protection can not be disabled once enabled.")
        for k in ("enablePurgeProtection", "publicNetworkAccess", "networkAcls", "softDeleteRetentionInDays"):
            if k in props:
                rec["properties"][k] = props[k]
        if isinstance(body.get("tags"), dict):
            rec["tags"] = dict(body["tags"]) if method == "PUT" else {**rec["tags"], **body["tags"]}
        rec["systemData"]["lastModifiedAt"] = _now()
        return _ok(_view(rec))
    if method == "DELETE":
        if rec is None or (rec.get("_rg") or "").lower() != rg.lower():
            return _ok({}, 204)
        state.pop(_key(sub, rg, name), None)
        days = int(rec["properties"].get("softDeleteRetentionInDays") or RETENTION_DEFAULT)
        purge = (_dt.datetime.utcnow() + _dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        state[_dkey(sub, rec["location"], name)] = {
            "id": "/subscriptions/%s/providers/Microsoft.KeyVault/locations/%s/deletedManagedHSMs/%s" % (sub, rec["location"], name),
            "name": name, "type": "Microsoft.KeyVault/deletedManagedHSMs",
            "properties": {"mhsmId": rec["id"], "location": rec["location"], "deletionDate": _now(), "scheduledPurgeDate": purge,
                           "purgeProtectionEnabled": bool(rec["properties"].get("enablePurgeProtection")), "tags": rec.get("tags") or {}},
            "_type": DEL_T, "_sub": sub, "_record": rec}
        return _ok({}, 200)
    return _err(405, "MethodNotAllowed", "Unsupported method %s." % method)


def _deleted_plane(state, method, sub, loc, name, verb):
    items = [d for d in _deleted(state) if d["_sub"].lower() == sub.lower() and (loc is None or d["properties"]["location"].lower() == loc.lower())]
    if name is None:
        return _ok({"value": [_del_view(d) for d in items]})
    d = next((x for x in items if x["name"].lower() == name.lower()), None)
    if verb is None:
        if method != "GET":
            return _err(405, "MethodNotAllowed", "Use GET.")
        return _ok(_del_view(d)) if d else _err(404, "ResourceNotFound", "The soft-deleted managed HSM '%s' was not found." % name)
    if verb.lower() == "purge" and method == "POST":
        if d is None:
            return _err(404, "ResourceNotFound", "The soft-deleted managed HSM '%s' was not found." % name)
        if d["properties"]["purgeProtectionEnabled"]:
            return _err(409, "PurgeProtected", "The managed HSM has purge protection enabled and can not be purged before %s." % d["properties"]["scheduledPurgeDate"])
        state.pop(_dkey(sub, d["properties"]["location"], d["name"]), None)
        return _ok({}, 200)
    return _err(404, "NotFound", "Unsupported operation.")


# ───────────────────────────── data plane ─────────────────────────────
def hsm_of(path="", headers=None):
    """Managed HSM name a data-plane request addresses ('' = not a Managed HSM request)."""
    segs = [x for x in str(path or "").split("?", 1)[0].split("/") if x]
    if len(segs) >= 3 and segs[0] == "azure-data" and segs[1] == "managedhsm" and segs[2] != "_":
        return unquote(segs[2]).lower()
    lh = {str(k).lower(): v for k, v in (headers or {}).items()}
    v = str(lh.get("x-vyomi-hsm") or "").strip()
    if v:
        return v.lower()
    host = str(lh.get("x-forwarded-host") or lh.get("host") or "").split(":")[0].lower()
    if host.endswith(".managedhsm.azure.net") and host.count(".") >= 4:
        return host.split(".")[0]
    if ".managedhsm." in host and not host.startswith("."):
        return host.split(".managedhsm.")[0].split(".")[-1]
    return ""


def _strip(path):
    p = str(path).split("?", 1)[0]
    m = re.match(r"^/azure-data/managedhsm/[^/]+", p)
    return (p[m.end():] if m else p) or "/"


def _hsm_rec(state, name):
    return next((r for r in _live(state) if r["name"].lower() == name.lower()), None)


def _roles(rec):
    out = {g: {"name": n, "type": "AKVBuiltInRole", "dataActions": list(a)} for g, (n, a) in BUILTIN_ROLES.items()}
    out.update(rec.get("_roles") or {})
    return out


def _bucket_action(bucket, path):
    """(resource, bucket) from core/azure_arm_core.classify_keyvault_operation semantics -> the managedHsm data action."""
    if bucket in ("get", "list"):
        return _KP + "read/action"
    if bucket == "create":
        return _KP + "write/action"
    if bucket == "delete":
        return _KP + "delete"
    op = [s for s in str(path).split("?", 1)[0].split("/") if s][-1].lower()
    return _KP + {"wrapkey": "wrap", "unwrapkey": "unwrap"}.get(op, op) + "/action"


def _classify(method, p):
    segs = [s for s in p.split("/") if s]
    ops = ("encrypt", "decrypt", "sign", "verify", "wrapkey", "unwrapkey")
    if not segs:
        return None
    if segs[0] == "deletedkeys":
        return "delete" if method == "DELETE" or (len(segs) == 3 and segs[2] in ("recover",)) else "get"
    if len(segs) == 1:
        return "list" if method == "GET" else None
    t = segs[2] if len(segs) >= 3 else ""
    if t in ("create", "import", "rotate", "restore") and method == "POST":
        return "create"
    if len(segs) == 2 and segs[1] == "restore":
        return "create"
    if t == "versions" or (len(segs) == 3 and t == "backup"):
        return "list" if t == "versions" else "get"
    if len(segs) in (3, 4) and method == "POST" and segs[-1] in ops:
        return "use"
    if len(segs) == 2:
        return {"GET": "get", "DELETE": "delete", "PUT": "create", "PATCH": "create"}.get(method)
    if len(segs) == 3:
        return {"GET": "get", "PATCH": "create"}.get(method)
    return None


def _allowed(rec, principal, action, scope="/"):
    props = rec["properties"]
    if principal in (props.get("initialAdminObjectIds") or []):
        return True
    roles = _roles(rec)
    for a in (rec.get("_rbac") or {}).values():
        if a["properties"]["principalId"].lower() != principal.lower():
            continue
        s = a["properties"]["scope"].rstrip("/") or "/"
        if not (s == "/" or scope == s or scope.startswith(s + "/")):
            continue
        r = roles.get(a["properties"]["roleDefinitionId"].rsplit("/", 1)[-1])
        if not r:
            continue
        for pat in r.get("dataActions") or []:
            if pat == action or (pat.endswith("*") and action.startswith(pat[:-1])):
                return True
    return False


def _sd_token(rec, req, shares):
    doc = {"hsm": rec["name"].lower(), "gen": rec["_gen"], "required": req, "shares": shares, "issued": _now()}
    raw = json.dumps(doc, sort_keys=True).encode()
    mac = hmac.new(SD_SECRET, raw, hashlib.sha256).hexdigest()
    return kvkeys._b64url_encode(json.dumps({"sd": doc, "mac": mac}).encode())


def _sd_open(token):
    try:
        o = json.loads(kvkeys._b64url_decode(token))
        raw = json.dumps(o["sd"], sort_keys=True).encode()
        if hmac.compare_digest(o["mac"], hmac.new(SD_SECRET, raw, hashlib.sha256).hexdigest()):
            return o["sd"]
    except Exception:
        pass
    return None


def _resp(r):
    return {"status": r["status"], "headers": r.get("headers") or {"content-type": "application/json"}, "body": json.dumps(r["body"]).encode() if r.get("body") is not None else b""}


def _kv_err(status, code, msg):
    return _resp(_err(status, code, msg))


def _hsmify(o, name):
    if isinstance(o, dict):
        for k, v in list(o.items()):
            if k == "kty" and isinstance(v, str) and not v.upper().endswith("-HSM"):
                o[k] = v + "-HSM"
            elif isinstance(v, str) and v.startswith(kvkeys.VAULT_HOST + "/"):
                o[k] = "https://%s.managedhsm.azure.net/%s" % (name, v[len(kvkeys.VAULT_HOST) + 1:])
            else:
                _hsmify(v, name)
    elif isinstance(o, list):
        for x in o:
            _hsmify(x, name)


def dispatch(arm_state, key_store, method, path, query=None, headers=None, body=b""):
    """Data plane. -> {"status", "headers", "body": bytes}."""
    method = (method or "GET").upper()
    lh = {str(k).lower(): v for k, v in (headers or {}).items()}
    name = hsm_of(path, headers)
    rec = _hsm_rec(arm_state, name) if name else None
    if rec is None:
        return _kv_err(404, "ManagedHsmNotFound", "A managed HSM with name '%s' was not found in this subscription." % name)
    if ("x-ms-client-request-id" in lh or "azsdk" in lh.get("user-agent", "").lower()) and "authorization" not in lh:
        return {"status": 401, "headers": {"www-authenticate": 'Bearer authorization="https://login.microsoftonline.com/common", resource="https://managedhsm.azure.net"'}, "body": b""}
    p = _strip(path).rstrip("/") or "/"
    pl = p.lower()
    principal = lh.get("x-vyomi-principal") or CALLER
    try:
        payload = json.loads(body.decode("utf-8")) if body else {}
    except Exception:
        payload = {}
    payload = payload if isinstance(payload, dict) else {}
    sdp = rec["properties"]["securityDomainProperties"]
    active = sdp["activationStatus"] == "Active"

    if pl.startswith("/securitydomain"):
        if not _allowed(rec, principal, "Microsoft.KeyVault/managedHsm/securitydomain/download/action" if "download" in pl else "Microsoft.KeyVault/managedHsm/securitydomain/upload/action"):
            return _kv_err(403, "Forbidden", "Principal '%s' is not authorized to manage the security domain of '%s'." % (principal, rec["name"]))
        if pl == "/securitydomain/download" and method == "POST":
            ci = next((v for k, v in payload.items() if k.lower() == "certificateinfo"), None) or {}
            certs = next((v for k, v in ci.items() if k.lower() == "certificates"), None) or []
            req = next((v for k, v in ci.items() if k.lower() == "required"), None)
            if not isinstance(certs, list) or not 3 <= len(certs) <= 10:
                return _kv_err(400, "BadParameter", "The security domain needs between 3 and 10 RSA public key certificates.")
            if not isinstance(req, int) or not 2 <= req <= len(certs):
                return _kv_err(400, "BadParameter", "The quorum 'required' must be at least 2 and at most the number of certificates.")
            shares = []
            for c in certs:
                x5c = (c or {}).get("x5c") if isinstance(c, dict) else None
                if not x5c or not isinstance(x5c, list):
                    return _kv_err(400, "BadParameter", "Every certificate needs an x5c chain.")
                shares.append(hashlib.sha256(str(x5c[0]).encode()).hexdigest()[:32])
            sdp.update(activationStatus="Active", activationStatusMessage="Security domain downloaded; the pool is activated.", quorum=req, shares=len(certs))
            rec["properties"]["provisioningState"] = "Activated"
            rec["properties"]["statusMessage"] = "The Managed HSM is provisioned and activated."
            return _resp(_ok({"value": _sd_token(rec, req, shares)}))
        if pl == "/securitydomain/upload" and method == "POST":
            wrapped = next((v for k, v in payload.items() if k.lower() == "securitydomain"), None)
            sd = _sd_open((wrapped.get("value") if isinstance(wrapped, dict) else None) or payload.get("value") or "")
            if sd is None:
                return _kv_err(400, "BadParameter", "The security domain token is not valid.")
            if active:
                return _kv_err(409, "Conflict", "The managed HSM is already activated.")
            sdp.update(activationStatus="Active", activationStatusMessage="Security domain restored; the pool is activated.", quorum=sd["required"], shares=len(sd["shares"]))
            rec["properties"]["provisioningState"] = "Activated"
            return _resp(_ok({"status": "Success"}, 200))
        if pl in ("/securitydomain/upload/pending", "/securitydomain/download/pending") and method == "GET":
            return _resp(_ok({"status": "Success", "statusDetails": "completed"}))
        if pl == "/securitydomain/transferkey" and method == "GET":
            return _resp(_ok({"transfer_key": {"kid": "https://%s.managedhsm.azure.net/securitydomain/transferkey" % rec["name"], "kty": "RSA", "key_ops": ["encrypt"],
                                                "n": kvkeys._b64url_encode(hashlib.sha256(rec["_gen"].encode()).digest() * 8), "e": "AQAB"}}))
        return _kv_err(404, "NotFound", "Unknown security domain operation: %s %s" % (method, p))

    ra = re.match(r"^(.*?)/providers/microsoft\.authorization/(roleassignments|roledefinitions)(?:/([^/]+))?$", p, re.I)
    if ra:
        return _rbac(rec, principal, method, ra.group(1) or "/", ra.group(2).lower(), ra.group(3), payload)

    if pl == "/keys" or pl.startswith("/keys/") or pl.startswith("/deletedkeys"):
        if not active:
            return _kv_err(403, "Forbidden", "The managed HSM '%s' is not activated. Download its security domain first." % rec["name"])
        bucket = _classify(method, p)
        scope = "/keys" + ("/" + p.split("/")[2] if pl.startswith("/keys/") and len(p.split("/")) > 2 else "")
        if bucket is None or not _allowed(rec, principal, _bucket_action(bucket, p), scope):
            return _kv_err(403, "Forbidden", "Caller is not authorized to perform action on resource.\nIf role assignments, deny assignments or role definitions were changed recently, please observe propagation time.\nCaller: oid:%s\nAction: %s\nResource: %s\nAssignment: (not found)" % (
                principal, _bucket_action(bucket or "get", p), scope))
        pb = payload
        if method == "POST" and p.rstrip("/").endswith("/create") or pl.endswith("/import"):
            k = str(pb.get("kty") or "RSA-HSM")
            if k.upper() in ("RSA", "EC", "OCT"):
                k += "-HSM"
            if not k.upper().endswith("-HSM"):
                return _kv_err(400, "BadParameter", "Key type '%s' is not supported by a Managed HSM." % k)
            pb = {**pb, "kty": k}
        view = kvkeys.scoped(key_store, "mhsm:%s:%s" % (rec["name"].lower(), rec["_gen"]))
        r = kvkeys.dispatch(view, method, p, query or {}, headers or {}, json.dumps(pb).encode() if pb is not payload else bytes(body))
        out = r.body
        if r.media_type == "application/json" and out:
            try:
                o = json.loads(out)
                _hsmify(o, rec["name"])
                out = json.dumps(o).encode()
            except Exception:
                pass
        return {"status": r.status, "headers": {"content-type": r.media_type or "application/json", **(r.headers or {})}, "body": out}
    return _kv_err(404, "NotFound", "Unknown path: %s" % p)


def _rbac(rec, principal, method, scope, kind, ident, payload):
    scope = ("/" + scope.strip("/")) if scope.strip("/") else "/"
    if kind == "roledefinitions":
        roles = _roles(rec)
        if ident is None:
            if method != "GET":
                return _kv_err(405, "MethodNotAllowed", "Use GET.")
            return _resp(_ok({"value": [_role_view(g, r) for g, r in roles.items()]}))
        if method == "GET":
            r = roles.get(ident)
            return _resp(_ok(_role_view(ident, r))) if r else _kv_err(404, "RoleDefinitionNotFound", "The role definition '%s' was not found." % ident)
        if not _allowed(rec, principal, "Microsoft.KeyVault/managedHsm/roleDefinitions/write/action"):
            return _kv_err(403, "Forbidden", "Principal '%s' can not manage role definitions." % principal)
        if method == "PUT":
            if ident in BUILTIN_ROLES:
                return _kv_err(409, "Conflict", "A built-in role can not be changed.")
            props = payload.get("properties") or {}
            das = [a for pm in props.get("permissions") or [] for a in pm.get("dataActions") or []]
            rec["_roles"][ident] = {"name": props.get("roleName") or ident, "type": "CustomRole", "dataActions": das}
            return _resp(_ok(_role_view(ident, rec["_roles"][ident])))
        if method == "DELETE":
            if ident in BUILTIN_ROLES or ident not in rec["_roles"]:
                return _kv_err(404, "RoleDefinitionNotFound", "The custom role definition '%s' was not found." % ident)
            rec["_roles"].pop(ident)
            return _resp(_ok({}))
        return _kv_err(405, "MethodNotAllowed", "Unsupported method.")
    store = rec["_rbac"]
    if ident is None:
        if method != "GET":
            return _kv_err(405, "MethodNotAllowed", "Use GET.")
        return _resp(_ok({"value": [a for a in store.values() if scope == "/" or a["properties"]["scope"].rstrip("/") == scope.rstrip("/")]}))
    if method == "GET":
        a = store.get(ident.lower())
        return _resp(_ok(a)) if a else _kv_err(404, "RoleAssignmentNotFound", "The role assignment '%s' was not found." % ident)
    if not _allowed(rec, principal, "Microsoft.KeyVault/managedHsm/roleAssignments/write/action"):
        return _kv_err(403, "Forbidden", "Principal '%s' can not manage role assignments on '%s'." % (principal, rec["name"]))
    if method == "PUT":
        props = payload.get("properties") or {}
        rdid = str(props.get("roleDefinitionId") or "")
        pid = str(props.get("principalId") or "")
        if not rdid or not re.match(r"^[0-9a-fA-F-]{36}$", pid):
            return _kv_err(400, "BadParameter", "properties.roleDefinitionId and a GUID properties.principalId are required.")
        if rdid.rsplit("/", 1)[-1] not in _roles(rec):
            return _kv_err(400, "RoleDefinitionNotFound", "The role definition '%s' does not exist on this pool." % rdid)
        if ident.lower() in store:
            return _kv_err(409, "RoleAssignmentExists", "The role assignment already exists.")
        a = {"id": "%s/providers/Microsoft.Authorization/roleAssignments/%s" % (scope.rstrip("/"), ident), "name": ident,
             "type": "Microsoft.Authorization/roleAssignments", "properties": {"roleDefinitionId": rdid, "principalId": pid.lower(), "scope": scope}}
        store[ident.lower()] = a
        return _resp(_ok(a))
    if method == "DELETE":
        a = store.pop(ident.lower(), None)
        return _resp(_ok(a)) if a else _kv_err(404, "RoleAssignmentNotFound", "The role assignment '%s' was not found." % ident)
    return _kv_err(405, "MethodNotAllowed", "Unsupported method.")


def _role_view(gid, r):
    return {"id": "/providers/Microsoft.Authorization/roleDefinitions/" + gid, "name": gid, "type": "Microsoft.Authorization/roleDefinitions",
            "properties": {"roleName": r["name"], "roleType": "BuiltInRole" if r["type"] == "AKVBuiltInRole" else "CustomRole",
                           "permissions": [{"dataActions": list(r["dataActions"]), "notDataActions": []}], "assignableScopes": ["/"]}}
