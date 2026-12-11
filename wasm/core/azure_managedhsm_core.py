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

Security-domain shapes follow the Key Vault REST spec (SecurityDomain stable 7.6 / 2026-04-01): download takes {"certificates": [JWK...], "required": N}
(the legacy {"CertificateInfo": {...}} wrapper is still accepted) and answers 202 {"value"} + Azure-AsyncOperation/Retry-After, polled at
/securitydomain/download/pending ({"status","status_details"}); GET /securitydomain/upload is the transfer key ({"key_format","transfer_key"}),
POST upload answers 202, polled at /securitydomain/upload/pending. Built-in local RBAC roles and data actions are those on Microsoft Learn
("Managed HSM local RBAC built-in roles"); initial administrators hold only the Administrator role (no key operations) until granted more.
Keys: import is PUT /keys/{name} (BYOK `key_hsm` transfer blob wrapped for an RSA-HSM key-exchange key with key_ops ["import"], or an oct key `k`);
single-key backup/restore blobs are bound to the pool's security domain (a pool restored from the same security domain accepts them); deleted keys
are soft-deleted for softDeleteRetentionInDays (purge refused while the pool has purge protection, expired entries purge lazily); private endpoint
connections / private link resources for the pool go through core/azure_netsvc_core and gate the data plane with publicNetworkAccess and
x-vyomi-private-endpoint.

Honest limits: the security-domain token proves identity of the pool (HMAC-signed, shares + quorum recorded) but does NOT wrap the pool's key material;
there is no real HSM hardware or FIPS 140-3 boundary; the BYOK blob is a Vyomi package bound to the key-exchange key's public modulus - it carries the
target key unencrypted (a real blob is RSA-wrapped by the customer's HSM vendor tool; use make_byok_blob() to produce one); software-key (RSA/EC `d`)
import, key release, full-HSM backup/restore (`/backup`, `/restore`) and `recoveryLevel` edge cases are not implemented; the data plane acts as one
principal (`x-vyomi-principal` header, default 11111111-1111-1111-1111-111111111111).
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

MH = "Microsoft.KeyVault/managedHsm/"


def _a(*xs):
    return [MH + x for x in xs]


(ADMIN, OFFICER, USER, POLICY, AUDITOR, ENC_USER, RELEASE, BACKUP, RESTORE) = (
    "a290e904-7015-4bba-90c8-60543313cdb4", "515eb02d-2335-4d2d-92f2-b1cbdf9c3778", "21dbd100-6940-42c2-9190-5d6cb909625b",
    "4bd23610-cdcf-4971-bdee-bdc562cc28e4", "2c18b078-7c48-4d3a-af88-5a3a1b3f82b3", "33413926-3206-4cdd-b39a-83574fe37a17",
    "21dbd100-6940-42c2-9190-5d6cb909625c", "7b127d3c-77bd-4e3e-bbe0-dbb8971fa7f8", "6efe6056-5259-49d2-8b3d-d3d73544b20b")
_ROLE_MGMT = _a("roleAssignments/read/action", "roleAssignments/write/action", "roleAssignments/delete/action",
                "roleDefinitions/read/action", "roleDefinitions/write/action", "roleDefinitions/delete/action")
# IDs and data actions: https://learn.microsoft.com/azure/key-vault/managed-hsm/built-in-roles (fetched 2026-12-12)
BUILTIN_ROLES = {
    ADMIN: ("Managed HSM Administrator", _a("securitydomain/download/action", "securitydomain/upload/action", "securitydomain/upload/read", "securitydomain/transferkey/read",
                                           "backup/start/action", "backup/status/action", "restore/start/action", "restore/status/action") + _ROLE_MGMT),
    OFFICER: ("Managed HSM Crypto Officer", _a("keys/deletedKeys/read/action", "keys/deletedKeys/recover/action", "keys/deletedKeys/delete") + _ROLE_MGMT),
    USER: ("Managed HSM Crypto User", _a("keys/read/action", "keys/write/action", "keys/rotate/action", "keys/create", "keys/delete", "keys/backup/action",
                                         "keys/restore/action", "keys/release/action", "keys/import/action", "keys/encrypt/action", "keys/decrypt/action",
                                         "keys/wrap/action", "keys/unwrap/action", "keys/sign/action", "keys/verify/action",
                                         "roleAssignments/read/action", "roleDefinitions/read/action")),
    POLICY: ("Managed HSM Policy Administrator", list(_ROLE_MGMT)),
    AUDITOR: ("Managed HSM Crypto Auditor", _a("keys/read/action", "keys/deletedKeys/delete", "roleAssignments/read/action", "roleDefinitions/read/action")),
    ENC_USER: ("Managed HSM Crypto Service Encryption User", _a("keys/read/action", "keys/wrap/action", "keys/unwrap/action")),
    RELEASE: ("Managed HSM Crypto Service Release User", _a("keys/release/action")),
    BACKUP: ("Managed HSM Backup", _a("keys/backup/action", "backup/start/action", "backup/status/action")),
    RESTORE: ("Managed HSM Restore", _a("keys/restore/action", "restore/start/action", "restore/status/action")),
}
_KP = MH + "keys/"


def _now():
    return _dt.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S.0000000Z")


def _err(status, code, message):
    return {"status": status, "headers": {}, "body": {"error": {"code": code, "message": message}}}


def _ok(body, status=200):
    return {"status": status, "headers": {}, "body": body}


# ───────────────────────────── ARM management plane ─────────────────────────────
_ARM_RE = re.compile(r"^/subscriptions/([^/]+)(?:/resourcegroups/([^/]+))?/providers/microsoft\.keyvault/"
                     r"(managedhsms|deletedmanagedhsms|checkmhsmnameavailability|locations/([^/]+)/deletedmanagedhsms)(?:/([^/]+))?(?:/([^/]+))?(?:/([^/]+))?$", re.I)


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
    sub, rg, coll, loc, a, b, c = m.group(1), m.group(2), m.group(3).lower(), m.group(4), m.group(5), m.group(6), m.group(7)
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
        return _arm_sub(state, method, sub, rg, name, rec, b, c, body)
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


PRIVATE_LINK_RESOURCES = {"managedhsm": "privatelink.managedhsm.azure.net"}


def _arm_sub(state, method, sub, rg, name, rec, b, c, body):
    if rec is None or (rec.get("_rg") or "").lower() != str(rg).lower():
        return _err(404, "ResourceNotFound", "The Resource 'Microsoft.KeyVault/managedHSMs/%s' under resource group '%s' was not found." % (name, rg))
    kind = b.lower()
    if kind == "privatelinkresources":
        if method != "GET":
            return _err(405, "MethodNotAllowed", "Use GET.")
        items = [{"id": "%s/privateLinkResources/%s" % (rec["id"], g), "name": g, "type": "Microsoft.KeyVault/managedHSMs/privateLinkResources",
                  "properties": {"groupId": g, "requiredMembers": [g], "requiredZoneNames": [z]}} for g, z in PRIVATE_LINK_RESOURCES.items()]
        if c:
            hit = next((i for i in items if i["name"].lower() == c.lower()), None)
            return _ok(hit) if hit else _err(404, "ResourceNotFound", "The private link resource '%s' was not found." % c)
        return _ok({"value": items})
    if kind == "privateendpointconnections":
        try:
            from core import azure_netsvc_core as _ns
        except ImportError:                              # pragma: no cover - Pyodide flat layout
            import azure_netsvc_core as _ns              # type: ignore
        r = _ns.pec_request(state, method, rec["_sub"], rec["_rg"], ["managedHSMs", name, "privateEndpointConnections"] + ([c] if c else []), body)
        if r is not None:
            return r
    return _err(404, "NotFound", "Unsupported managed HSM sub-resource '%s'." % b)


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
        pre = (d["properties"]["mhsmId"] or "").lower() + "/privateendpointconnections/"
        for k in [k for k in state if isinstance(k, str) and k.startswith(pre)]:
            state.pop(k, None)                          # a purged pool takes its private endpoint connections with it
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


_OPS = {"encrypt": "encrypt", "decrypt": "decrypt", "sign": "sign", "verify": "verify", "wrapkey": "wrap", "unwrapkey": "unwrap"}


def _key_action(method, p):
    """The managedHsm data action a key-plane request needs (Microsoft Learn: Managed HSM local RBAC built-in roles), or None for an unknown route."""
    segs = [s for s in p.split("/") if s]
    if not segs:
        return None
    if segs[0] == "deletedkeys":
        if method == "GET":
            return _KP + "deletedKeys/read/action"
        if method == "DELETE":
            return _KP + "deletedKeys/delete"
        return _KP + "deletedKeys/recover/action" if method == "POST" and segs[-1] == "recover" else None
    if segs[0] != "keys":
        return None
    if len(segs) == 1:
        return _KP + "read/action" if method == "GET" else None
    if len(segs) == 2:
        if segs[1] == "restore" and method == "POST":
            return _KP + "restore/action"
        return {"GET": _KP + "read/action", "DELETE": _KP + "delete", "PUT": _KP + "import/action", "PATCH": _KP + "write/action"}.get(method)
    last = segs[-1]
    if method == "POST" and last in _OPS and len(segs) in (3, 4):
        return _KP + _OPS[last] + "/action"
    if len(segs) == 3 and method == "POST":
        return {"create": _KP + "create", "rotate": _KP + "rotate/action", "backup": _KP + "backup/action"}.get(last)
    if len(segs) == 3 and last == "rotationpolicy":
        return _KP + ("read/action" if method == "GET" else "write/action") if method in ("GET", "PUT") else None
    if len(segs) == 3:
        return {"GET": _KP + "read/action", "PATCH": _KP + "write/action"}.get(method)
    return None


def _allowed(rec, principal, action, scope="/"):
    """Local RBAC verdict. Initial administrators hold only the Administrator role at '/' (no key operations), as on a real pool."""
    roles = _roles(rec)
    grants = []
    if str(principal).lower() in [str(x).lower() for x in rec["properties"].get("initialAdminObjectIds") or []]:
        grants.append(("/", ADMIN))
    for a in (rec.get("_rbac") or {}).values():
        if a["properties"]["principalId"].lower() == str(principal).lower():
            grants.append((a["properties"]["scope"].rstrip("/") or "/", a["properties"]["roleDefinitionId"].rsplit("/", 1)[-1]))
    for s, rid in grants:
        if not (s == "/" or scope == s or scope.startswith(s + "/")):
            continue
        r = roles.get(rid)
        for pat in (r or {}).get("dataActions") or []:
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
    try:
        from core import azure_netaccess as _na
    except ImportError:                                  # pragma: no cover - Pyodide flat layout
        import azure_netaccess as _na                    # type: ignore
    pr = rec["properties"]
    denied = _na.check_service(arm_state, rec["id"], "cognitive", {"publicNetworkAccess": pr.get("publicNetworkAccess"), "networkAcls": pr.get("networkAcls")}, _na.caller_context(headers, query))
    if denied:
        return _kv_err(denied[0], denied[1], denied[2].replace("this resource", "this managed HSM"))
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
        return _security_domain(rec, principal, method, pl, payload)

    ra = re.match(r"^(.*?)/providers/microsoft\.authorization/(roleassignments|roledefinitions)(?:/([^/]+))?$", p, re.I)
    if ra:
        return _rbac(rec, principal, method, ra.group(1) or "/", ra.group(2).lower(), ra.group(3), payload)

    if pl == "/keys" or pl.startswith("/keys/") or pl.startswith("/deletedkeys"):
        if not active:
            return _kv_err(403, "Forbidden", "The managed HSM '%s' is not activated. Download its security domain first." % rec["name"])
        action = _key_action(method, p)
        segs = [x for x in p.split("/") if x]
        scope = "/keys" + ("/" + segs[1] if len(segs) > 1 and segs[0] == "keys" and segs[1] != "restore" else "")
        if action is None or not _allowed(rec, principal, action, scope):
            return _kv_err(403, "Forbidden", "Caller is not authorized to perform action on resource.\nIf role assignments, deny assignments or role definitions were changed recently, please observe propagation time.\nCaller: oid:%s\nAction: %s\nResource: %s\nAssignment: (not found)" % (
                principal, action or "(unknown)", scope))
        view = kvkeys.scoped(key_store, "mhsm:%s:%s" % (rec["name"].lower(), rec["_gen"]))
        retention = int(rec["properties"].get("softDeleteRetentionInDays") or RETENTION_DEFAULT)
        grave = kvkeys._graveyard(view)
        for dn in [n for n, g in grave.items() if g["deletedDate"] + retention * 86400 < kvkeys._now()]:
            del grave[dn]                                      # soft-delete retention elapsed: the key purges itself
        if method == "DELETE" and segs[0] == "deletedkeys" and len(segs) == 2 and rec["properties"].get("enablePurgeProtection"):
            return _kv_err(403, "Forbidden", "Purge is not allowed: the managed HSM '%s' has purge protection enabled; a deleted key is purged when its retention (%d days) ends." % (rec["name"], retention))
        pb = payload
        if method == "POST" and segs[-1] == "create":
            k = str(pb.get("kty") or "RSA-HSM")
            if k.upper() in ("RSA", "EC", "OCT"):
                k += "-HSM"
            if not k.upper().endswith("-HSM"):
                return _kv_err(400, "BadParameter", "Key type '%s' is not supported by a Managed HSM." % k)
            pb = {**pb, "kty": k}
        if method == "PUT" and len(segs) == 2 and segs[0] == "keys":
            return _import_key(view, rec, segs[1], payload)
        sdid = rec.get("_sdid") or rec["_gen"]
        if method == "POST" and segs[0] == "keys" and len(segs) == 2 and segs[1] == "restore":
            doc = _open_hsm_backup(payload.get("value") or "")
            if doc is None:
                return _kv_err(400, "BadParameter", "The backup blob contains invalid or corrupt data (it was not produced by a Managed HSM key backup).")
            if doc["sdid"] != sdid:
                return _kv_err(400, "BadParameter", "The key backup was made by a managed HSM with a different security domain; it can only be restored to a pool that shares that security domain.")
            pb = {"value": doc["inner"]}
        r = kvkeys.dispatch(view, method, p, query or {}, headers or {}, json.dumps(pb).encode() if pb is not payload else bytes(body))
        out = r.body
        if r.media_type == "application/json" and out:
            try:
                o = json.loads(out)
                if method == "POST" and segs[-1] == "backup" and r.status == 200 and "value" in o:
                    o = {"value": _seal_hsm_backup(sdid, o["value"])}
                _hsmify(o, rec["name"])
                _recovery(o, rec["properties"])
                out = json.dumps(o).encode()
            except Exception:
                pass
        return {"status": r.status, "headers": {"content-type": r.media_type or "application/json", **(r.headers or {})}, "body": out}
    return _kv_err(404, "NotFound", "Unknown path: %s" % p)


def _recovery(o, props):
    """Soft-delete facts of a Managed HSM key: recoverableDays + recoveryLevel, scheduledPurgeDate from the pool's retention."""
    days = int(props.get("softDeleteRetentionInDays") or RETENTION_DEFAULT)
    level = "Recoverable" if props.get("enablePurgeProtection") else "Recoverable+Purgeable"
    if isinstance(o, dict):
        if "recoveryLevel" in o:
            o["recoveryLevel"] = level
            o["recoverableDays"] = days
        if isinstance(o.get("deletedDate"), int):
            o["scheduledPurgeDate"] = o["deletedDate"] + days * 86400
        for v in o.values():
            _recovery(v, props)
    elif isinstance(o, list):
        for x in o:
            _recovery(x, props)


# single-key backups are bound to the pool's security domain
def _seal_hsm_backup(sdid, inner):
    raw = json.dumps({"sdid": sdid, "inner": inner}, sort_keys=True).encode()
    mac = hmac.new(SD_SECRET, b"backup|" + raw, hashlib.sha256).hexdigest().encode()
    return kvkeys._b64url_encode(b"vyomi-mhsm-backup/1:" + mac + b"." + raw)


def _open_hsm_backup(value):
    try:
        blob = kvkeys._b64url_decode(value)
        assert blob.startswith(b"vyomi-mhsm-backup/1:")
        mac, raw = blob[len(b"vyomi-mhsm-backup/1:"):].split(b".", 1)
        assert hmac.compare_digest(mac, hmac.new(SD_SECRET, b"backup|" + raw, hashlib.sha256).hexdigest().encode())
        return json.loads(raw)
    except Exception:
        return None


# BYOK: the customer's HSM wraps the target key to the pool's key-exchange key (an RSA-HSM key with key_ops ["import"])
def _byok_secret(kek_n):
    return hashlib.sha256(b"vyomi-byok|" + str(kek_n).encode()).digest()


def make_byok_blob(kek_jwk, kty="RSA-HSM", key_size=2048, crv="P-256"):
    """The 'on-premises HSM vendor tool' of a BYOK flow: generate a target key and package it for `kek_jwk` (the KEK as returned by
    GET /keys/{kek}). Vyomi package, NOT encrypted (see the module docstring). -> the `key_hsm` string for PUT /keys/{name}."""
    import os
    base = str(kty).split("-")[0].upper()
    doc = {"v": 1, "kek": kek_jwk["kid"], "kty": str(kty), "key_size": key_size}
    if base == "EC":
        if not kvkeys._rsa_mod():
            raise ValueError("EC key packages need the `cryptography` package (absent on this substrate).")
        mat, x, y = kvkeys._ec_new(crv)
        doc.update(material=kvkeys._b64url_encode(mat), crv=crv, x=kvkeys._b64url_encode(x), y=kvkeys._b64url_encode(y), ec=True)
    elif base == "OCT":
        doc.update(material=kvkeys._b64url_encode(os.urandom(key_size // 8)), aes=True)
    else:
        if kvkeys._rsa_mod():
            mat, n, e = kvkeys._rsa_new(key_size)
            doc["rsa"] = True
        else:
            mat = os.urandom(32)
            n, e = kvkeys._rsa_public_numbers(mat, key_size)
        doc.update(material=kvkeys._b64url_encode(mat), n=kvkeys._b64url_encode(n), e=kvkeys._b64url_encode(e))
    raw = json.dumps(doc, sort_keys=True).encode()
    mac = hmac.new(_byok_secret(kek_jwk.get("n")), raw, hashlib.sha256).hexdigest().encode()
    return kvkeys._b64url_encode(b"vyomi-byok/1:" + mac + b"." + raw)


def _import_key(view, rec, name, payload):
    """PUT /keys/{name} (KeyImportParameters). BYOK `key_hsm` blobs and oct keys (`k`) are supported."""
    key = payload.get("key") if isinstance(payload.get("key"), dict) else {}
    kty = str(key.get("kty") or "")
    now = kvkeys._now()
    ops = key.get("key_ops") or ["encrypt", "decrypt", "sign", "verify", "wrapKey", "unwrapKey"]
    meta = {"name": name, "enabled": True, "created": now, "updated": now, "key_ops": list(ops), "imported": True}
    if key.get("key_hsm"):
        try:
            blob = kvkeys._b64url_decode(key["key_hsm"])
            assert blob.startswith(b"vyomi-byok/1:")
            mac, raw = blob[len(b"vyomi-byok/1:"):].split(b".", 1)
            doc = json.loads(raw)
        except Exception:
            return _kv_err(400, "BadParameter", "key_hsm is not a valid BYOK key transfer blob.")
        kek_name = [x for x in str(doc.get("kek") or "").split("/") if x][3:4]
        kek = kvkeys._latest(view, kek_name[0]) if kek_name else None
        if kek is None or "import" not in [str(o).lower() for o in kek.get("key_ops") or []] or not str(kek.get("kty", "")).upper().startswith("RSA"):
            return _kv_err(400, "BadParameter", "The BYOK blob references a key-exchange key that does not exist in this pool or is not an RSA-HSM key with key_ops ['import'].")
        if not hmac.compare_digest(mac, hmac.new(_byok_secret(kek["n"]), raw, hashlib.sha256).hexdigest().encode()):
            return _kv_err(400, "BadParameter", "The BYOK blob was not wrapped for this pool's key-exchange key.")
        material = kvkeys._b64url_decode(doc["material"])
        meta.update(kty=doc["kty"] if str(doc["kty"]).upper().endswith("-HSM") else doc["kty"] + "-HSM", key_size=doc.get("key_size"))
        if doc.get("ec"):
            meta.update(ec=True, crv=doc["crv"], x=doc["x"], y=doc["y"])
        elif doc.get("aes"):
            meta.update(aes=True)
        else:
            meta.update(n=doc["n"], e=doc["e"])
            if doc.get("rsa"):
                meta["rsa"] = True
    elif kty.lower().startswith("oct") and key.get("k"):
        material = kvkeys._b64url_decode(key["k"])
        if len(material) not in (16, 24, 32):
            return _kv_err(400, "BadParameter", "An oct key must be 128, 192 or 256 bits.")
        meta.update(kty="oct-HSM", key_size=len(material) * 8, aes=True)
    else:
        return _kv_err(400, "BadParameter", "Vyomi imports BYOK transfer blobs (key.key_hsm) and oct keys (key.k); software RSA/EC private-key import is not supported.")
    attrs = payload.get("attributes") or {}
    if "enabled" in attrs:
        meta["enabled"] = bool(attrs["enabled"])
    kvkeys._time_attrs(meta, attrs)
    if payload.get("tags") is not None:
        meta["tags"] = dict(payload["tags"] or {})
    meta["version"] = kvkeys._new_version()
    meta["seq"] = kvkeys._next_seq(view)
    view.put_key(kvkeys._kid_key(name, meta["version"]), meta, material)
    view.persist()
    o = kvkeys._key_bundle(meta)
    _hsmify(o, rec["name"])
    _recovery(o, rec["properties"])
    return {"status": 200, "headers": {"content-type": "application/json"}, "body": json.dumps(o).encode()}


def _security_domain(rec, principal, method, pl, payload):
    sdp = rec["properties"]["securityDomainProperties"]
    active = sdp["activationStatus"] == "Active"
    uri = (rec["properties"].get("hsmUri") or "").rstrip("/")

    def deny(action):
        return _kv_err(403, "Forbidden", "Principal '%s' is not authorized to perform %s on '%s'." % (principal, action, rec["name"]))

    def accepted(body, poll):
        return {"status": 202, "headers": {"content-type": "application/json", "azure-asyncoperation": uri + poll, "retry-after": "0"}, "body": json.dumps(body).encode()}
    if pl == "/securitydomain/download" and method == "POST":
        if not _allowed(rec, principal, MH + "securitydomain/download/action"):
            return deny("securitydomain/download/action")
        ci = next((v for k, v in payload.items() if k.lower() == "certificateinfo"), None) or payload      # spec body is the object itself
        certs = next((v for k, v in ci.items() if k.lower() == "certificates"), None) or []
        req = next((v for k, v in ci.items() if k.lower() == "required"), 2)
        if not isinstance(certs, list) or not 3 <= len(certs) <= 10:
            return _kv_err(400, "BadParameter", "The security domain needs between 3 and 10 RSA public key certificates.")
        if not isinstance(req, int) or isinstance(req, bool) or not 2 <= req <= len(certs):
            return _kv_err(400, "BadParameter", "The quorum 'required' must be at least 2 and at most the number of certificates.")
        shares = []
        for c in certs:
            x5c = (c or {}).get("x5c") if isinstance(c, dict) else None
            if not x5c or not isinstance(x5c, list):
                return _kv_err(400, "BadParameter", "Every certificate needs an x5c chain.")
            shares.append(hashlib.sha256(str(x5c[0]).encode()).hexdigest()[:32])
        sdp.update(activationStatus="Active", activationStatusMessage="Security domain downloaded; the pool is activated.", quorum=req, shares=len(certs), downloaded=True)
        rec["_sdid"] = rec.get("_sdid") or rec["_gen"]
        rec["properties"]["provisioningState"] = "Activated"
        rec["properties"]["statusMessage"] = "The Managed HSM is provisioned and activated."
        return accepted({"value": _sd_token(rec, req, shares)}, "/securitydomain/download/pending")
    if pl == "/securitydomain/download/pending" and method == "GET":
        if not _allowed(rec, principal, MH + "securitydomain/download/action"):
            return deny("securitydomain/download/action")
        if not sdp.get("downloaded"):
            return _kv_err(404, "NotFound", "No security domain download was started on this managed HSM.")
        return _resp(_ok({"status": "Success", "status_details": "The security domain was downloaded."}))
    if pl == "/securitydomain/upload" and method == "GET":        # the transfer key (HSMSecurityDomain_TransferKey)
        if not _allowed(rec, principal, MH + "securitydomain/transferkey/read"):
            return deny("securitydomain/transferkey/read")
        n = kvkeys._b64url_encode(hashlib.sha256(rec["_gen"].encode()).digest() * 8)
        return _resp(_ok({"key_format": "jwk", "transfer_key": {"kid": uri + "/securitydomain/upload", "kty": "RSA", "key_ops": ["verify", "encrypt"], "n": n, "e": "AQAB",
                                                              "x5c": [base64.b64encode(hashlib.sha256(n.encode()).digest()).decode()],
                                                              "x5t#S256": kvkeys._b64url_encode(hashlib.sha256(n.encode()).digest()), "alg": "RSA-OAEP-256", "use": "enc"}}))
    if pl == "/securitydomain/upload" and method == "POST":
        if not _allowed(rec, principal, MH + "securitydomain/upload/action"):
            return deny("securitydomain/upload/action")
        wrapped = next((v for k, v in payload.items() if k.lower() == "securitydomain"), None)
        sd = _sd_open((wrapped.get("value") if isinstance(wrapped, dict) else None) or payload.get("value") or "")
        if sd is None:
            return _kv_err(400, "BadParameter", "The security domain token is not valid.")
        if active:
            return _kv_err(409, "Conflict", "The managed HSM is already activated.")
        sdp.update(activationStatus="Active", activationStatusMessage="Security domain restored; the pool is activated.", quorum=sd["required"], shares=len(sd["shares"]), uploaded=True)
        rec["_sdid"] = sd["gen"]                                      # the pool now shares the restored security domain
        rec["properties"]["provisioningState"] = "Activated"
        return accepted({"status": "Success", "status_details": "The security domain was restored."}, "/securitydomain/upload/pending")
    if pl == "/securitydomain/upload/pending" and method == "GET":
        if not _allowed(rec, principal, MH + "securitydomain/upload/read"):
            return deny("securitydomain/upload/read")
        if not sdp.get("uploaded"):
            return _kv_err(404, "NotFound", "No security domain upload was started on this managed HSM.")
        return _resp(_ok({"status": "Success", "status_details": "The security domain was restored."}))
    return _kv_err(404, "NotFound", "Unknown security domain operation: %s %s" % (method, pl))


def _rbac(rec, principal, method, scope, kind, ident, payload):
    scope = ("/" + scope.strip("/")) if scope.strip("/") else "/"
    if method == "GET" and not _allowed(rec, principal, MH + ("roleDefinitions" if kind == "roledefinitions" else "roleAssignments") + "/read/action"):
        return _kv_err(403, "Forbidden", "Principal '%s' can not read %s on '%s'." % (principal, kind, rec["name"]))
    if kind == "roledefinitions":
        roles = _roles(rec)
        if ident is None:
            if method != "GET":
                return _kv_err(405, "MethodNotAllowed", "Use GET.")
            return _resp(_ok({"value": [_role_view(g, r) for g, r in roles.items()]}))
        if method == "GET":
            r = roles.get(ident)
            return _resp(_ok(_role_view(ident, r))) if r else _kv_err(404, "RoleDefinitionNotFound", "The role definition '%s' was not found." % ident)
        if not _allowed(rec, principal, MH + ("roleDefinitions/delete/action" if method == "DELETE" else "roleDefinitions/write/action")):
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
    if not _allowed(rec, principal, MH + ("roleAssignments/delete/action" if method == "DELETE" else "roleAssignments/write/action")):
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
