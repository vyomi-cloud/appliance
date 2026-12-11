# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""Microsoft Graph core — the Azure peer of GCP's resourcemanager/iam REST cores, backing
Microsoft Entra ID (Azure AD): users, groups (+members), app registrations (applications),
enterprise applications (servicePrincipals), verified domains, administrative units, the
tenant (organization) record, and a directory audit log that the simulator appends to on
every mutation (the native console's "Audit logs" page, driven by real activity rather than
sample data).

NO fastapi / azure-sdk / socket imports → loads under Pyodide. State lives in a
self-contained in-memory `GraphStore` (no external seam — the resource model is Graph-
specific, parallel to core/azure_cosmos_core.py's CosmosStore).

Wire is Microsoft Graph v1.0 JSON (collections as {"value": [...]}, singletons as a bare
object). Routed by the `/v1.0/...` (or `/beta/...`) path prefix — core/aws_wire_router.py's
_azure_service() sends anything under that prefix here before any other Azure data-plane
check runs, so it can never collide with ARM / Blob / Cosmos / Key Vault paths.

  GET/POST          /v1.0/users                                  list / create
  GET/PATCH/DELETE  /v1.0/users/{id}
  GET/POST          /v1.0/groups                                 list / create
  GET/PATCH/DELETE  /v1.0/groups/{id}
  GET               /v1.0/groups/{id}/members
  POST              /v1.0/groups/{id}/members/$ref                add ({"@odata.id": ".../users/{id}"})
  DELETE            /v1.0/groups/{id}/members/{id}/$ref           remove
  GET               /v1.0/users/{id}/memberOf                     groups the user belongs to
  GET/POST          /v1.0/applications                            list / create (app registration)
  GET/PATCH/DELETE  /v1.0/applications/{id}
  POST              /v1.0/applications/{id}/addPassword           -> {secretText, keyId, ...}
  POST              /v1.0/applications/{id}/removePassword
  GET/POST          /v1.0/servicePrincipals                       list / create (enterprise app)
  GET/DELETE        /v1.0/servicePrincipals/{id}
  GET/POST          /v1.0/domains                                 list / add custom domain
  DELETE            /v1.0/domains/{name}
  GET/POST          /v1.0/directory/administrativeUnits           list / create
  GET/DELETE        /v1.0/directory/administrativeUnits/{id}
  GET/PATCH         /v1.0/organization/{id}                        tenant record (Properties page)
  GET               /v1.0/organization                             -> {"value": [the one tenant]}
  GET/DELETE        /v1.0/devices/{id}
  GET               /v1.0/devices                                  every registered device, any owner
  GET/POST          /v1.0/users/{id}/registeredDevices             a user's own devices / register one
                                                                     (Vyomi has no OS-level join client,
                                                                     so this admin-facing POST stands in
                                                                     for the real device-registration
                                                                     service — the resulting object is a
                                                                     real device/{id}, not stored config)
  GET               /v1.0/auditLogs/directoryAudits                real, appended on every mutation
  GET               /v1.0/auditLogs/signIns                        real: every /oauth2/v2.0/token call
                                                                     below appends a row (service
                                                                     principal sign-ins only — Vyomi has
                                                                     no interactive browser sign-in flow)
  POST              /{tenant}/oauth2/v2.0/token                    client_credentials grant: validates
                                                                     the caller's real client secret
                                                                     (core/azure_graph_core.py's own
                                                                     store, set by addPassword/
                                                                     removePassword) -> access_token or
                                                                     invalid_client, never synthetic
  GET/PATCH         /v1.0/policies/identitySecurityDefaultsEnforcementPolicy
                                                                     stored/returned as set, not enforced

Errors: Graph-shaped JSON {"error": {"code": ..., "message": ...}} with the matching HTTP
status (400 Request_BadRequest, 403 Authorization_RequestDenied, 404 Request_ResourceNotFound,
409 Request_Conflict). 403 is raised for security-group / application creation when the
matching "User settings" toggle (directory_settings) disables it. The OAuth2 token endpoint
returns AAD's own shape instead: {"error": "invalid_client", "error_description": ...}.
"""
from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass, field

try:
    from core import azure_graph_ext_core as ext
except ImportError:                                    # Pyodide flat layout
    import azure_graph_ext_core as ext                 # type: ignore


@dataclass
class Response:
    status: int = 200
    headers: dict = field(default_factory=dict)
    body: bytes = b""
    media_type: str | None = "application/json"


DEFAULT_TENANT_ID = "00000000-0000-0000-0000-cloudlearn01"
DEFAULT_DOMAIN = "vyomilearn.onmicrosoft.com"


def _guid() -> str:
    return str(uuid.uuid4())


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _json(status: int, obj: dict) -> Response:
    return Response(status=status, body=json.dumps(obj).encode("utf-8"))


def _err(status: int, code: str, message: str) -> Response:
    return Response(status=status, body=json.dumps({"error": {"code": code, "message": message}}).encode("utf-8"))


def _collection(items: list) -> Response:
    return _json(200, {"value": items})


# ── store ────────────────────────────────────────────────────────────────────
class GraphStore:
    """Self-contained in-memory directory. Every dict is keyed by object id (a GUID)
    except `domains`, keyed by the domain name itself."""

    def __init__(self) -> None:
        self.users: dict[str, dict] = {}
        self.groups: dict[str, dict] = {}
        self.group_members: dict[str, set] = {}     # group id -> set of member ids (users or groups)
        self.applications: dict[str, dict] = {}
        self.service_principals: dict[str, dict] = {}
        self.domains: dict[str, dict] = {
            DEFAULT_DOMAIN: {"id": DEFAULT_DOMAIN, "isDefault": True, "isVerified": True,
                             "isInitial": True, "authenticationType": "Managed",
                             "supportedServices": ["Email", "OfficeCommunicationsOnline"]},
        }
        self.administrative_units: dict[str, dict] = {}
        self.devices: dict[str, dict] = {}
        # keyId -> {"appId": ..., "secret": plaintext}. Separate from the application's own
        # passwordCredentials (which only ever expose the 3-char "hint", matching real Graph)
        # so the oauth2/v2.0/token endpoint can validate a real caller-supplied secret without
        # ever returning it again. Removed on removePassword — a revoked secret stops signing in.
        self.app_secrets: dict[str, dict] = {}
        self.organization: dict = {
            "id": DEFAULT_TENANT_ID,
            "displayName": "Default Directory",
            "verifiedDomains": [{"name": DEFAULT_DOMAIN, "isDefault": True, "isInitial": True, "capabilities": "Email, OfficeCommunicationsOnline"}],
            "technicalNotificationMails": [],
            "privacyProfile": {"contactEmail": "", "statementUrl": ""},
            "createdDateTime": _now(),
        }
        # User settings (Default Directory | User settings). usersCanCreateSecurityGroups
        # and usersCanRegisterApplications are ENFORCED (azure.entra.directory_settings:
        # limited) — see _create_group / _create_application. The real console only applies
        # them to non-admin members; Vyomi has no signed-in-identity model to tell members
        # from admins apart, so the toggle gates every caller tenant-wide. The remaining
        # toggles (guest access, tenant creation, admin-center access, LinkedIn, keep-signed-
        # in) are stored and returned exactly as set but have no subsystem to enforce them
        # against.
        self.directory_settings: dict = {
            "usersCanRegisterApplications": True,
            "usersCanRegisterAgentIdentityBlueprints": True,
            "restrictNonAdminUsersFromCreatingTenants": False,
            "usersCanCreateSecurityGroups": True,
            "guestUserAccess": "Guest users have the same access as members (most inclusive)",
            "restrictAccessToAdminCenter": False,
            "linkedInConnections": "Yes",
            "showKeepUserSignedIn": True,
        }
        self.audit_logs: list[dict] = []
        self.sign_in_logs: list[dict] = []
        self.auth_codes: dict[str, dict] = {}      # one-time authorization codes minted by /oauth2/v2.0/authorize (interactive sign-in)
        self.refresh_tokens: dict[str, dict] = {}  # opaque refresh tokens issued by the delegated grants (rotated on every use)
        # Security defaults (Entra ID | Properties' "Manage security defaults" panel,
        # azure.entra.security_defaults): a real Graph policy document, stored and
        # returned exactly as set — Vyomi has no interactive sign-in flow to enforce the
        # MFA/legacy-auth requirements it describes against.
        self.security_defaults: dict = {
            "id": "00000000-0000-0000-0000-securitydflt",
            "displayName": "Security Defaults",
            "description": "Security defaults is a set of basic identity security mechanisms recommended by Microsoft.",
            "isEnabled": True,
        }

    def persist(self) -> None:
        """Write-through hook (no-op in-memory; a backed subclass overrides it)."""

    def audit(self, activity: str, category: str, target: str, result: str = "success") -> None:
        self.audit_logs.insert(0, {
            "id": _guid(), "activityDateTime": _now(), "activityDisplayName": activity,
            "category": category, "loggedByService": "Core Directory",
            "result": result, "resultReason": "",
            "initiatedBy": {"user": {"displayName": "Vyomi Console", "userPrincipalName": "console@" + DEFAULT_DOMAIN}},
            "targetResources": [{"displayName": target, "type": category}],
        })

    def sign_in(self, app: dict | None, app_id: str, success: bool, error_code: int, failure_reason: str | None, extra: dict | None = None) -> None:
        """Append a real "Service principal sign-ins" row — called only from the
        oauth2/v2.0/token client_credentials grant below, so every entry here reflects an
        actual client-secret check (never sample/random data)."""
        self.sign_in_logs.insert(0, {
            "id": _guid(), "createdDateTime": _now(),
            "userDisplayName": None, "userPrincipalName": None,
            "appDisplayName": (app or {}).get("displayName") or "Unknown application",
            "appId": app_id,
            "ipAddress": "127.0.0.1", "location": {"city": None, "state": None, "countryOrRegion": None},
            "clientAppUsed": "Other clients",
            "signInEventTypes": ["servicePrincipal"],
            "isInteractive": False,
            "conditionalAccessStatus": "notApplied",
            "authenticationRequirement": "singleFactorAuthentication",
            "status": {"errorCode": 0 if success else error_code, "failureReason": None if success else failure_reason, "additionalDetails": None},
            **(extra or {}),
        })


    def user_sign_in(self, user: dict | None, upn: str, app_id: str, success: bool, error_code: int, failure_reason: str | None, ca: str = "notApplied",
                     extra: dict | None = None) -> None:
        """A real "User sign-ins (non-interactive)" row — appended only by the oauth2 token
        endpoint's resource-owner-password grant (what MSAL ``acquire_token_by_username_password``
        sends), after the password was really checked against the directory user."""
        app = next((a for a in self.applications.values() if a["appId"] == app_id), None)
        self.sign_in_logs.insert(0, {
            "id": _guid(), "createdDateTime": _now(),
            "userDisplayName": (user or {}).get("displayName"), "userPrincipalName": (user or {}).get("userPrincipalName") or upn,
            "userId": (user or {}).get("id"),
            "appDisplayName": (app or {}).get("displayName") or "Public client",
            "appId": app_id,
            "ipAddress": "127.0.0.1", "location": {"city": None, "state": None, "countryOrRegion": None},
            "clientAppUsed": "Other clients",
            "signInEventTypes": ["nonInteractiveUser"],
            "isInteractive": False,
            "conditionalAccessStatus": ca,
            "authenticationRequirement": "singleFactorAuthentication",
            "status": {"errorCode": 0 if success else error_code, "failureReason": None if success else failure_reason, "additionalDetails": None},
            **(extra or {}),
        })


    def managed_identity_sign_in(self, principal_id: str, name: str, resource: str, app_id: str = "") -> None:
        """A real "Managed identity sign-ins" row — appended only when Vyomi's IMDS simulation
        (the ARM core's VM Run command, ``169.254.169.254/metadata/identity/oauth2/token``) hands a
        managed identity a token, so every row reflects an actual token issued to a resource."""
        self.sign_in_logs.insert(0, {
            "id": _guid(), "createdDateTime": _now(),
            "userDisplayName": None, "userPrincipalName": None,
            "servicePrincipalId": principal_id, "servicePrincipalName": name,
            "appDisplayName": name, "appId": app_id or principal_id,
            "resourceDisplayName": resource, "resourceId": resource,
            "ipAddress": "127.0.0.1", "location": {"city": None, "state": None, "countryOrRegion": None},
            "clientAppUsed": "Other clients",
            "signInEventTypes": ["managedIdentity"],
            "isInteractive": False,
            "conditionalAccessStatus": "notApplied",
            "authenticationRequirement": "singleFactorAuthentication",
            "status": {"errorCode": 0, "failureReason": None, "additionalDetails": None},
        })

    def interactive_sign_in(self, user: dict | None, upn: str, app_id: str, success: bool, error_code: int, failure_reason: str | None, ca: str = "notApplied",
                            extra: dict | None = None) -> None:
        """A real "User sign-ins (interactive)" row — appended only by /oauth2/v2.0/authorize
        (the authorization-code request an interactive sign-in page posts), after the password was
        really checked against the directory user."""
        app = next((a for a in self.applications.values() if a["appId"] == app_id), None)
        self.sign_in_logs.insert(0, {
            "id": _guid(), "createdDateTime": _now(),
            "userDisplayName": (user or {}).get("displayName"), "userPrincipalName": (user or {}).get("userPrincipalName") or upn,
            "userId": (user or {}).get("id"),
            "appDisplayName": (app or {}).get("displayName") or "Public client",
            "appId": app_id,
            "ipAddress": "127.0.0.1", "location": {"city": None, "state": None, "countryOrRegion": None},
            "clientAppUsed": "Browser",
            "signInEventTypes": ["interactiveUser"],
            "isInteractive": True,
            "conditionalAccessStatus": ca,
            "authenticationRequirement": "singleFactorAuthentication",
            "status": {"errorCode": 0 if success else error_code, "failureReason": None if success else failure_reason, "additionalDetails": None},
            **(extra or {}),
        })


# ── users ────────────────────────────────────────────────────────────────────
def _user_view(u: dict) -> dict:
    return {k: v for k, v in u.items() if not k.startswith("_")}


def _create_user(store: GraphStore, body: dict) -> Response:
    upn = body.get("userPrincipalName") or ""
    if not upn or not body.get("displayName"):
        return _err(400, "Request_BadRequest", "userPrincipalName and displayName are required.")
    if any(u["userPrincipalName"].lower() == upn.lower() for u in store.users.values()):
        return _err(409, "Request_Conflict", f"Another object with the same value for property userPrincipalName already exists.")
    uid = _guid()
    pwd = body.get("passwordProfile") or {}
    user = {
        "id": uid,
        "displayName": body["displayName"],
        "userPrincipalName": upn,
        "mailNickname": body.get("mailNickname") or upn.split("@")[0],
        "accountEnabled": body.get("accountEnabled", True),
        "userType": body.get("userType", "Member"),
        "givenName": body.get("givenName"),
        "surname": body.get("surname"),
        "jobTitle": body.get("jobTitle"),
        "companyName": body.get("companyName"),
        "department": body.get("department"),
        "mail": body.get("mail"),
        "mobilePhone": body.get("mobilePhone"),
        "usageLocation": body.get("usageLocation"),
        "onPremisesSyncEnabled": None,
        "creationType": None if body.get("userType") != "Guest" else "Invitation",
        "isAgent": False,
        "createdDateTime": _now(),
        "passwordProfile": {"forceChangePasswordNextSignIn": pwd.get("forceChangePasswordNextSignIn", True)},
        "_password": pwd.get("password"),     # never serialised (_user_view drops "_" keys); checked by the ROPC grant
    }
    store.users[uid] = user
    store.audit("Add user", "UserManagement", user["displayName"])
    return _json(201, _user_view(user))


def _list_users(store: GraphStore) -> Response:
    return _collection([_user_view(u) for u in store.users.values()])


def _get_user(store: GraphStore, uid: str) -> Response:
    u = store.users.get(uid) or next((x for x in store.users.values()
                                      if x["userPrincipalName"].lower() == uid.lower() or x["displayName"].lower() == uid.lower()), None)
    if not u:
        return _err(404, "Request_ResourceNotFound", f"Resource '{uid}' does not exist.")
    return _json(200, _user_view(u))


def _patch_user(store: GraphStore, uid: str, body: dict) -> Response:
    u = store.users.get(uid)
    if not u:
        return _err(404, "Request_ResourceNotFound", f"Resource '{uid}' does not exist.")
    body = dict(body)
    if "customSecurityAttributes" in body:
        bad = ext.csa_apply(store, u, body.pop("customSecurityAttributes"))
        if bad:
            return _json(*bad)
    body.pop("assignedLicenses", None)           # licenses change only through assignLicense (consumes SKU units)
    newpwd = (body.get("passwordProfile") or {}).get("password")
    if newpwd:
        u["_password"] = newpwd
        body["passwordProfile"] = {"forceChangePasswordNextSignIn": (body["passwordProfile"] or {}).get("forceChangePasswordNextSignIn", False)}
    u.update({k: v for k, v in body.items() if k not in ("id",)})
    store.audit("Update user", "UserManagement", u["displayName"])
    return Response(status=204)


def _delete_user(store: GraphStore, uid: str) -> Response:
    u = store.users.pop(uid, None)
    if not u:
        return _err(404, "Request_ResourceNotFound", f"Resource '{uid}' does not exist.")
    for members in store.group_members.values():
        members.discard(uid)
    store.audit("Delete user", "UserManagement", u["displayName"])
    return Response(status=204)


def _member_of(store: GraphStore, uid: str) -> Response:
    groups = [g for gid, g in store.groups.items() if uid in store.group_members.get(gid, set())]
    return _collection([{"id": g["id"], "displayName": g["displayName"], "@odata.type": "#microsoft.graph.group"} for g in groups])


# ── groups ───────────────────────────────────────────────────────────────────
def _group_view(g: dict) -> dict:
    return {k: v for k, v in g.items() if not k.startswith("_")}


def _create_group(store: GraphStore, body: dict) -> Response:
    name = body.get("displayName")
    if not name:
        return _err(400, "Request_BadRequest", "displayName is required.")
    unified = "Unified" in (body.get("groupTypes") or [])
    if not unified and not store.directory_settings.get("usersCanCreateSecurityGroups", True):
        return _err(403, "Authorization_RequestDenied",
                     "Insufficient privileges to complete the operation. "
                     "Security group creation is disabled by the 'Users can create security groups' tenant setting.")
    gid = _guid()
    mail_nickname = body.get("mailNickname") or re.sub(r"[^a-zA-Z0-9-]", "", name).lower() or gid[:8]
    group = {
        "id": gid,
        "displayName": name,
        "description": body.get("description"),
        "mailNickname": mail_nickname,
        "mailEnabled": bool(body.get("mailEnabled", unified)),
        "securityEnabled": bool(body.get("securityEnabled", not unified)),
        "groupTypes": body.get("groupTypes") or [],
        "isAssignableToRole": body.get("isAssignableToRole", False),
        "membershipType": "Dynamic" if body.get("membershipRule") else "Assigned",
        "mail": (mail_nickname + "@" + DEFAULT_DOMAIN) if unified else None,
        "onPremisesSyncEnabled": None,
        "createdDateTime": _now(),
    }
    store.groups[gid] = group
    store.group_members[gid] = set(body.get("_initial_members") or [])
    store.audit("Add group", "GroupManagement", group["displayName"])
    return _json(201, _group_view(group))


def _list_groups(store: GraphStore) -> Response:
    return _collection([_group_view(g) for g in store.groups.values()])


def _get_group(store: GraphStore, gid: str) -> Response:
    g = store.groups.get(gid) or next((x for x in store.groups.values() if x["displayName"].lower() == gid.lower()), None)
    if not g:
        return _err(404, "Request_ResourceNotFound", f"Resource '{gid}' does not exist.")
    return _json(200, _group_view(g))


def _delete_group(store: GraphStore, gid: str) -> Response:
    g = store.groups.pop(gid, None)
    if not g:
        return _err(404, "Request_ResourceNotFound", f"Resource '{gid}' does not exist.")
    store.group_members.pop(gid, None)
    store.audit("Delete group", "GroupManagement", g["displayName"])
    return Response(status=204)


def _list_members(store: GraphStore, gid: str) -> Response:
    if gid not in store.groups:
        return _err(404, "Request_ResourceNotFound", f"Resource '{gid}' does not exist.")
    ids = store.group_members.get(gid, set())
    out = []
    for mid in ids:
        if mid in store.users:
            out.append({**_user_view(store.users[mid]), "@odata.type": "#microsoft.graph.user"})
        elif mid in store.groups:
            out.append({**_group_view(store.groups[mid]), "@odata.type": "#microsoft.graph.group"})
    return _collection(out)


def _add_member(store: GraphStore, gid: str, body: dict) -> Response:
    if gid not in store.groups:
        return _err(404, "Request_ResourceNotFound", f"Resource '{gid}' does not exist.")
    ref = body.get("@odata.id", "")
    mid = ref.rstrip("/").rsplit("/", 1)[-1]
    if not mid or (mid not in store.users and mid not in store.groups):
        return _err(400, "Request_BadRequest", "@odata.id must reference an existing directoryObject.")
    store.group_members.setdefault(gid, set()).add(mid)
    return Response(status=204)


def _remove_member(store: GraphStore, gid: str, mid: str) -> Response:
    if gid not in store.group_members or mid not in store.group_members[gid]:
        return _err(404, "Request_ResourceNotFound", "Member not found.")
    store.group_members[gid].discard(mid)
    return Response(status=204)


# ── applications (app registrations) + service principals (enterprise apps) ──
def _app_view(a: dict) -> dict:
    return {k: v for k, v in a.items() if not k.startswith("_")}


def _create_application(store: GraphStore, body: dict) -> Response:
    name = body.get("displayName")
    if not name:
        return _err(400, "Request_BadRequest", "displayName is required.")
    if not store.directory_settings.get("usersCanRegisterApplications", True):
        return _err(403, "Authorization_RequestDenied",
                     "Insufficient privileges to complete the operation. "
                     "Application registration is disabled by the 'Users can register applications' tenant setting.")
    oid, app_id, tenant = _guid(), _guid(), DEFAULT_TENANT_ID
    app = {
        "id": oid,
        "appId": app_id,
        "displayName": name,
        "signInAudience": body.get("signInAudience", "AzureADMyOrg"),
        "web": body.get("web") or {"redirectUris": []},
        "spa": body.get("spa") or {"redirectUris": []},
        "publicClient": body.get("publicClient") or {"redirectUris": []},
        "identifierUris": body.get("identifierUris") or [],
        "passwordCredentials": [],
        "requiredResourceAccess": body.get("requiredResourceAccess") or [{
            "resourceAppId": "00000003-0000-0000-c000-000000000000",   # Microsoft Graph
            "resourceAccess": [{"id": "e1fe6dd8-ba31-4d61-89e7-88639da4683d", "type": "Scope"}],   # User.Read
        }],
        "appRoles": body.get("appRoles") or [],          # roles this API exposes: granted ones become the `roles` claim of app-only tokens
        "api": body.get("api") or {"oauth2PermissionScopes": []},   # delegated scopes this API exposes: the `scp` claim of user tokens
        "createdDateTime": _now(),
    }
    store.applications[oid] = app
    sp_id = _guid()
    store.service_principals[sp_id] = {
        "id": sp_id, "appId": app_id, "displayName": name,
        "homepage": (body.get("web") or {}).get("homePageUrl"),
        "servicePrincipalType": "Application", "accountEnabled": True,
        "appOwnerOrganizationId": tenant, "tags": [],
        "createdDateTime": _now(),
    }
    store.audit("Add application", "ApplicationManagement", name)
    return _json(201, _app_view(app))


def _list_applications(store: GraphStore) -> Response:
    return _collection([_app_view(a) for a in store.applications.values()])


def _get_application(store: GraphStore, oid: str) -> Response:
    a = store.applications.get(oid) or next((x for x in store.applications.values() if x["displayName"].lower() == oid.lower()), None)
    if not a:
        return _err(404, "Request_ResourceNotFound", f"Resource '{oid}' does not exist.")
    return _json(200, _app_view(a))


def _patch_application(store: GraphStore, oid: str, body: dict) -> Response:
    a = store.applications.get(oid)
    if not a:
        return _err(404, "Request_ResourceNotFound", f"Resource '{oid}' does not exist.")
    a.update({k: v for k, v in body.items() if k not in ("id", "appId", "passwordCredentials")})
    store.audit("Update application", "ApplicationManagement", a["displayName"])
    return Response(status=204)


def _delete_application(store: GraphStore, oid: str) -> Response:
    a = store.applications.pop(oid, None)
    if not a:
        return _err(404, "Request_ResourceNotFound", f"Resource '{oid}' does not exist.")
    for sid, sp in list(store.service_principals.items()):
        if sp.get("appId") == a["appId"]:
            store.service_principals.pop(sid, None)
    for c in a.get("passwordCredentials", []):
        store.app_secrets.pop(c["keyId"], None)
    store.audit("Delete application", "ApplicationManagement", a["displayName"])
    return Response(status=204)


def _add_password(store: GraphStore, oid: str, body: dict) -> Response:
    a = store.applications.get(oid)
    if not a:
        return _err(404, "Request_ResourceNotFound", f"Resource '{oid}' does not exist.")
    cred = body.get("passwordCredential") or {}
    key_id = _guid()
    secret = uuid.uuid4().hex + uuid.uuid4().hex[:10]
    entry = {
        "keyId": key_id, "displayName": cred.get("displayName") or "",
        "startDateTime": _now(), "endDateTime": cred.get("endDateTime") or "",
        "hint": secret[:3],
    }
    a["passwordCredentials"].append(entry)
    store.app_secrets[key_id] = {"appId": a["appId"], "secret": secret}
    store.audit("Add application password", "ApplicationManagement", a["displayName"])
    return _json(200, {**entry, "secretText": secret})


def _remove_password(store: GraphStore, oid: str, body: dict) -> Response:
    a = store.applications.get(oid)
    if not a:
        return _err(404, "Request_ResourceNotFound", f"Resource '{oid}' does not exist.")
    key_id = body.get("keyId")
    a["passwordCredentials"] = [c for c in a["passwordCredentials"] if c["keyId"] != key_id]
    store.app_secrets.pop(key_id, None)   # revoked — oauth2/v2.0/token rejects it from now on
    return Response(status=204)


def _list_service_principals(store: GraphStore) -> Response:
    return _collection(list(store.service_principals.values()))


def _get_service_principal(store: GraphStore, sid: str) -> Response:
    sp = store.service_principals.get(sid)
    if not sp:
        return _err(404, "Request_ResourceNotFound", f"Resource '{sid}' does not exist.")
    return _json(200, sp)


def _delete_service_principal(store: GraphStore, sid: str) -> Response:
    if store.service_principals.pop(sid, None) is None:
        return _err(404, "Request_ResourceNotFound", f"Resource '{sid}' does not exist.")
    return Response(status=204)


# ── domains ──────────────────────────────────────────────────────────────────
def _list_domains(store: GraphStore) -> Response:
    return _collection(list(store.domains.values()))


def _add_domain(store: GraphStore, body: dict) -> Response:
    name = body.get("id")
    if not name:
        return _err(400, "Request_BadRequest", "id (the domain name) is required.")
    if name in store.domains:
        return _err(409, "Request_Conflict", f"Domain '{name}' already exists.")
    d = {"id": name, "isDefault": False, "isVerified": False, "isInitial": False,
         "authenticationType": "Managed", "supportedServices": []}
    store.domains[name] = d
    store.audit("Add domain", "DirectoryManagement", name)
    return _json(201, d)


def _delete_domain(store: GraphStore, name: str) -> Response:
    d = store.domains.get(name)
    if not d:
        return _err(404, "Request_ResourceNotFound", f"Resource '{name}' does not exist.")
    if d.get("isInitial"):
        return _err(400, "Request_BadRequest", "The initial (default) domain cannot be removed.")
    store.domains.pop(name)
    store.audit("Remove domain", "DirectoryManagement", name)
    return Response(status=204)


# ── administrative units ─────────────────────────────────────────────────────
def _create_au(store: GraphStore, body: dict) -> Response:
    name = body.get("displayName")
    if not name:
        return _err(400, "Request_BadRequest", "displayName is required.")
    auid = _guid()
    au = {"id": auid, "displayName": name, "description": body.get("description"),
          "membershipType": "Dynamic" if body.get("membershipRule") else "Assigned",
          "isMemberManagementRestricted": bool(body.get("isMemberManagementRestricted", False))}
    store.administrative_units[auid] = au
    store.audit("Add administrative unit", "DirectoryManagement", name)
    return _json(201, au)


def _list_aus(store: GraphStore) -> Response:
    return _collection(list(store.administrative_units.values()))


def _delete_au(store: GraphStore, auid: str) -> Response:
    au = store.administrative_units.pop(auid, None)
    if not au:
        return _err(404, "Request_ResourceNotFound", f"Resource '{auid}' does not exist.")
    store.audit("Delete administrative unit", "DirectoryManagement", au["displayName"])
    return Response(status=204)


# ── devices (Devices blade; a user's own "Devices" tab registers/lists them) ──
# Real Entra ID devices self-register through an OS-level join client (Azure AD Join,
# Hybrid Join, workplace join) or the AADLoginForWindows/AADSSHLoginForLinux VM
# extension — Vyomi has no OS or VM client to drive that protocol. What IS reasonable to
# model directly: Microsoft Graph's own device object (POST /devices is real, used by
# sync/MDM agents) and its owner relationship, so a real device/{id} exists, is listed,
# and is deletable — not stored config, an actual directory object other calls can see.
def _device_view(d: dict) -> dict:
    return {k: v for k, v in d.items() if not k.startswith("_")}


def _create_device(store: GraphStore, uid: str, body: dict) -> Response:
    owner = store.users.get(uid)
    if not owner:
        return _err(404, "Request_ResourceNotFound", f"Resource '{uid}' does not exist.")
    name = body.get("displayName")
    os_name = body.get("operatingSystem")
    if not name or not os_name:
        return _err(400, "Request_BadRequest", "displayName and operatingSystem are required.")
    did = _guid()
    now = _now()
    device = {
        "id": did, "deviceId": str(uuid.uuid4()),
        "displayName": name, "operatingSystem": os_name,
        "operatingSystemVersion": body.get("operatingSystemVersion") or "",
        "trustType": body.get("trustType") or "AzureAd",
        "profileType": "RegisteredDevice", "accountEnabled": True,
        "isCompliant": bool(body.get("isCompliant", False)),
        "isManaged": bool(body.get("isManaged", False)),
        "registrationDateTime": now, "approximateLastSignInDateTime": now,
        "registeredOwnerId": uid,
    }
    store.devices[did] = device
    store.audit("Register device", "DeviceManagement", name)
    return _json(201, _device_view(device))


def _list_devices(store: GraphStore) -> Response:
    return _collection([_device_view(d) for d in store.devices.values()])


def _list_registered_devices(store: GraphStore, uid: str) -> Response:
    if uid not in store.users:
        return _err(404, "Request_ResourceNotFound", f"Resource '{uid}' does not exist.")
    return _collection([_device_view(d) for d in store.devices.values() if d["registeredOwnerId"] == uid])


def _get_device(store: GraphStore, did: str) -> Response:
    d = store.devices.get(did)
    if not d:
        return _err(404, "Request_ResourceNotFound", f"Resource '{did}' does not exist.")
    return _json(200, _device_view(d))


def _delete_device(store: GraphStore, did: str) -> Response:
    d = store.devices.pop(did, None)
    if not d:
        return _err(404, "Request_ResourceNotFound", f"Resource '{did}' does not exist.")
    store.audit("Delete device", "DeviceManagement", d["displayName"])
    return Response(status=204)


# ── organization (tenant) ─────────────────────────────────────────────────────
def _get_organization(store: GraphStore) -> Response:
    return _collection([store.organization])


def _patch_organization(store: GraphStore, body: dict) -> Response:
    org = store.organization
    for k in ("displayName", "technicalNotificationMails"):
        if k in body:
            org[k] = body[k]
    if "privacyProfile" in body:
        org["privacyProfile"] = {**org["privacyProfile"], **body["privacyProfile"]}
    store.audit("Update company information", "DirectoryManagement", org["displayName"])
    return Response(status=204)


# ── directory settings (User settings page) ───────────────────────────────────
def _get_directory_settings(store: GraphStore) -> Response:
    return _json(200, store.directory_settings)


def _patch_directory_settings(store: GraphStore, body: dict) -> Response:
    store.directory_settings.update(body)
    store.audit("Update user settings", "DirectoryManagement", "Default Directory")
    return Response(status=204)


# ── security defaults policy (Properties | Security defaults panel) ──────────
def _get_security_defaults(store: GraphStore) -> Response:
    return _json(200, store.security_defaults)


def _patch_security_defaults(store: GraphStore, body: dict) -> Response:
    if "isEnabled" in body:
        store.security_defaults["isEnabled"] = bool(body["isEnabled"])
    store.audit("Update security defaults", "Policy", "Security Defaults")
    return Response(status=204)


# ── audit / sign-in logs ───────────────────────────────────────────────────────
def _list_audit_logs(store: GraphStore) -> Response:
    return _collection(store.audit_logs)


def _list_sign_in_logs(store: GraphStore) -> Response:
    return _collection(store.sign_in_logs)   # real rows, appended by _token() below


# ── oauth2 token endpoint (POST /{tenant}/oauth2/v2.0/token) ─────────────────
# The one piece of real authentication Vyomi can model without an interactive browser:
# an app proving it holds a REAL client secret (the one addPassword returned) to get an
# access token, the "service principal sign-in" telemetry real Entra ID also records for
# this grant. Every outcome below — success, wrong secret, revoked secret, disabled
# enterprise app, unknown client — both decides the HTTP response AND appends the sign-in
# log row; nothing here is sample data layered on top of a stored flag.
def _oauth_err(status: int, code: str, description: str) -> Response:
    return _json(status, {"error": code, "error_description": description})


def _origin(headers: dict | None) -> str:
    """Externally visible origin of this simulator (for the endpoints inside OIDC discovery documents)."""
    h = {str(k).lower(): v for k, v in (headers or {}).items()}
    host = h.get("x-forwarded-host") or h.get("host") or "localhost"
    proto = h.get("x-forwarded-proto") or ("https" if str(h.get("x-forwarded-ssl", "")).lower() == "on" else "http")
    return f"{proto}://{host}"


def _basic_auth(headers: dict | None, form: dict) -> None:
    """client_secret_basic: ``Authorization: Basic base64(client_id:secret)``."""
    h = {str(k).lower(): v for k, v in (headers or {}).items()}
    a = h.get("authorization", "")
    if a.lower().startswith("basic ") and not form.get("client_id"):
        import base64
        from urllib.parse import unquote
        try:
            cid, _, sec = base64.b64decode(a[6:]).decode().partition(":")
            form["client_id"] = unquote(cid)
            form.setdefault("client_secret", unquote(sec))
        except Exception:
            pass


def _token(store: GraphStore, method: str, body: bytes, path: str = "", headers: dict | None = None) -> Response:
    _hdrs = headers
    if method != "POST":
        return _err(405, "Request_UnsupportedQuery", method)
    from urllib.parse import parse_qs
    form = {k: v[0] for k, v in parse_qs((body or b"").decode("utf-8")).items()}
    _basic_auth(headers, form)
    form["_v2"] = "v2.0" in path.split("/")
    client_id = form.get("client_id", "")
    if form.get("grant_type") == "password":
        return _token_password(store, form, client_id, headers)
    if form.get("grant_type") == "authorization_code":
        return _token_auth_code(store, form, client_id)
    if form.get("grant_type") == "refresh_token":
        return _token_refresh(store, form, client_id)
    if form.get("grant_type") == "urn:ietf:params:oauth:grant-type:device_code":
        return _token_device_code(store, form, client_id)
    if form.get("grant_type") != "client_credentials":
        return _oauth_err(400, "unsupported_grant_type", "Vyomi simulates the client_credentials, password (ROPC), authorization_code, device_code and refresh_token grants (code from /oauth2/v2.0/authorize, /oauth2/v2.0/devicecode).")
    app = next((a for a in store.applications.values() if a["appId"] == client_id), None)
    if not app:
        store.sign_in(None, client_id, False, 700016, "Application not found in the directory.")
        return _oauth_err(400, "invalid_client", f"AADSTS700016: Application with identifier '{client_id}' was not found in the directory.")
    sp = next((s for s in store.service_principals.values() if s["appId"] == client_id), None)
    if sp is not None and not sp.get("accountEnabled", True):
        store.sign_in(app, client_id, False, 700016, "The enterprise application is disabled.")
        return _oauth_err(400, "unauthorized_client", "AADSTS700016: The application is disabled.")
    client_secret = form.get("client_secret", "")
    live_key_ids = {c["keyId"] for c in app.get("passwordCredentials", [])}
    valid = bool(client_secret) and any(
        kid in live_key_ids and entry.get("secret") == client_secret
        for kid, entry in store.app_secrets.items() if entry.get("appId") == client_id
    )
    if not valid:
        store.sign_in(app, client_id, False, 7000215, "Invalid client secret is provided.")
        return _oauth_err(401, "invalid_client", "AADSTS7000215: Invalid client secret is provided.")
    sig = ext.signals_from(form, headers, "clientCredentials")
    d = ext.decide(store, {"id": None}, client_id, sig, workload=True, sp_id=(sp or {}).get("id")) if getattr(store, "ca_policies", None) else None
    if d and d["blocked"]:
        code, msg, _ = d["blocked"]
        store.sign_in(app, client_id, False, code, msg.split(": ", 1)[-1], extra=_ca_extra(d, sig))
        return _oauth_err(403 if code == 53003 else 400, "access_denied" if code == 53003 else "interaction_required", msg)
    store.sign_in(app, client_id, True, 0, None, extra=_ca_extra(d, sig) if d else None)
    return _issue(store, form, client_id, app=app, sp=sp)


def _ca_extra(d: dict, sig: dict) -> dict:
    """Sign-in log columns the Conditional Access decision fills in (appliedConditionalAccessPolicies, risk, device, location, auth requirement)."""
    return {"ipAddress": sig.get("ip") or "127.0.0.1",
            "location": {"city": None, "state": None, "countryOrRegion": sig.get("country")},
            "appliedConditionalAccessPolicies": d.get("applied") or [],
            "riskLevelDuringSignIn": sig.get("signInRisk") or "none", "riskLevelAggregated": sig.get("signInRisk") or "none",
            "riskState": "atRisk" if sig.get("signInRisk") in ("low", "medium", "high") else "none",
            "deviceDetail": {"isCompliant": sig.get("deviceCompliant"), "trustType": "domainJoined" if sig.get("deviceDomainJoined") else None,
                             "operatingSystem": sig.get("platform")},
            "authenticationRequirement": "multiFactorAuthentication" if d.get("mfa") else "singleFactorAuthentication",
            "authenticationMethodsUsed": sig.get("authMethods") or [],
            "vyomiFlow": sig.get("flow")}


def _ca_log(d: dict, sig: dict, flow: str) -> dict:
    sig["flow"] = flow
    return _ca_extra(d, sig)


def _token_password(store: GraphStore, form: dict, client_id: str, headers: dict | None = None) -> Response:
    """Resource-owner password credentials grant: the user's password is checked against the
    directory user (set at create / by passwordProfile PATCH). Failure codes follow Entra ID:
    50034 user not found, 50057 account disabled, 50126 wrong password."""
    upn = form.get("username", "")
    user = next((u for u in store.users.values() if u["userPrincipalName"].lower() == upn.lower()), None)
    if user is None:
        store.user_sign_in(None, upn, client_id, False, 50034, "The user does not exist in the directory.")
        return _oauth_err(400, "invalid_grant", f"AADSTS50034: The user account {upn} does not exist in the directory.")
    if user.get("accountEnabled") is False:
        store.user_sign_in(user, upn, client_id, False, 50057, "The user account is disabled.")
        return _oauth_err(400, "invalid_grant", "AADSTS50057: The user account is disabled.")
    if not form.get("password") or user.get("_password") != form.get("password"):
        store.user_sign_in(user, upn, client_id, False, 50126, "Error validating credentials due to invalid username or password.")
        return _oauth_err(400, "invalid_grant", "AADSTS50126: Error validating credentials due to invalid username or password.")
    sig = ext.signals_from(form, headers, "password")
    d = ext.decide(store, user, client_id, sig)
    if d["blocked"]:
        code, msg, _ = d["blocked"]
        store.user_sign_in(user, upn, client_id, False, code, msg.split(": ", 1)[-1], ca="failure", extra=_ca_log(d, sig, "password"))
        return _oauth_err(400 if code != 53003 else 403, "access_denied" if code == 53003 else "interaction_required", msg)
    store.user_sign_in(user, upn, client_id, True, 0, None, ca=d["status"], extra=_ca_log(d, sig, "password"))
    return _issue(store, form, client_id, user=user, ca=d)


def _authorize(store: GraphStore, method: str, body: bytes, headers: dict | None = None) -> Response:
    """Interactive sign-in: the authorization-code request an Entra sign-in page posts. There is no
    HTML sign-in page here, so the credentials arrive as form fields (client_id, username, password,
    scope, redirect_uri, state) and the one-time ``code`` is returned as JSON instead of a 302. The
    password is really checked and the attempt is recorded as an *interactive* user sign-in; the
    code is then redeemed at /oauth2/v2.0/token with grant_type=authorization_code."""
    if method != "POST":
        return _err(405, "Request_UnsupportedQuery", method)
    from urllib.parse import parse_qs
    form = {k: v[0] for k, v in parse_qs((body or b"").decode("utf-8")).items()}
    client_id, upn = form.get("client_id", ""), form.get("username", "")
    user = next((u for u in store.users.values() if u["userPrincipalName"].lower() == upn.lower()), None)
    if user is None:
        store.interactive_sign_in(None, upn, client_id, False, 50034, "The user does not exist in the directory.")
        return _oauth_err(400, "invalid_grant", f"AADSTS50034: The user account {upn} does not exist in the directory.")
    if user.get("accountEnabled") is False:
        store.interactive_sign_in(user, upn, client_id, False, 50057, "The user account is disabled.")
        return _oauth_err(400, "invalid_grant", "AADSTS50057: The user account is disabled.")
    if not form.get("password") or user.get("_password") != form.get("password"):
        store.interactive_sign_in(user, upn, client_id, False, 50126, "Error validating credentials due to invalid username or password.")
        return _oauth_err(400, "invalid_grant", "AADSTS50126: Error validating credentials due to invalid username or password.")
    sig = ext.signals_from(form, headers, "authorizationCode")
    sig["clientAppType"] = form.get("vyomi_client_app_type") or "browser"
    d = ext.decide(store, user, client_id, sig)
    if d["blocked"]:
        code, msg, _ = d["blocked"]
        store.interactive_sign_in(user, upn, client_id, False, code, msg.split(": ", 1)[-1], ca="failure", extra=_ca_log(d, sig, "authorizationCode"))
        return _oauth_err(400 if code != 53003 else 403, "access_denied" if code == 53003 else "interaction_required", msg)
    store.interactive_sign_in(user, upn, client_id, True, 0, None, ca=d["status"], extra=_ca_log(d, sig, "authorizationCode"))
    code = "vyomi.code." + uuid.uuid4().hex
    store.auth_codes[code] = {"client_id": client_id, "upn": user["userPrincipalName"], "scope": form.get("scope", ""), "at": time.time(),
                              "ca": {"session": d["session"], "mfa": d["mfa"], "sig": sig}}
    for k in [k for k, v in store.auth_codes.items() if time.time() - v["at"] > 600]:
        store.auth_codes.pop(k, None)
    out = {"code": code, "state": form.get("state", ""), "redirect_uri": form.get("redirect_uri", "")}
    if d["session"]:
        out["vyomi_session_controls"] = d["session"]
        if d["session"].get("persistentBrowser"):
            out["persistentBrowser"] = d["session"]["persistentBrowser"]
    return _json(200, out)


def _token_auth_code(store: GraphStore, form: dict, client_id: str) -> Response:
    """Redeem a one-time authorization code (single use, 10 minutes, bound to the client_id)."""
    entry = store.auth_codes.pop(form.get("code", ""), None)
    if not entry or time.time() - entry["at"] > 600:
        return _oauth_err(400, "invalid_grant", "AADSTS70000: The provided authorization code is invalid, expired or already redeemed.")
    if entry["client_id"] != client_id:
        return _oauth_err(400, "invalid_grant", "AADSTS70000: The authorization code was issued to a different client.")
    user = next((u for u in store.users.values() if u["userPrincipalName"].lower() == entry["upn"].lower()), None)
    return _issue(store, form, client_id, user=user, scope=entry["scope"] or form.get("scope", ""), ca=entry.get("ca"))


def _devicecode(store: GraphStore, method: str, body: bytes, headers: dict | None, path: str) -> Response:
    """POST /{tenant}/oauth2/v2.0/devicecode: starts the device authorization grant (returns device_code + user_code)."""
    if method != "POST":
        return _err(405, "Request_UnsupportedQuery", method)
    from urllib.parse import parse_qs
    form = {k: v[0] for k, v in parse_qs((body or b"").decode("utf-8")).items()}
    cid = form.get("client_id", "")
    if not any(a["appId"] == cid for a in store.applications.values()):
        return _oauth_err(400, "unauthorized_client", f"AADSTS700016: Application with identifier '{cid}' was not found in the directory.")
    return _json(200, ext.new_device_code(store, cid, form.get("scope", ""), _origin(headers)))


def _deviceauth(store: GraphStore, method: str, body: bytes, headers: dict | None) -> Response:
    """POST /{tenant}/oauth2/v2.0/deviceauth (Vyomi's stand-in for the device-login web page): user_code + username + password (+ vyomi_* signals)."""
    if method != "POST":
        return _err(405, "Request_UnsupportedQuery", method)
    from urllib.parse import parse_qs
    form = {k: v[0] for k, v in parse_qs((body or b"").decode("utf-8")).items()}
    dc, entry = ext.find_by_user_code(store, form.get("user_code"))
    if entry is None or time.time() - entry["at"] > ext.DEVICE_CODE_TTL:
        return _oauth_err(400, "invalid_request", "AADSTS70019: The code has expired or the user code is not valid.")
    upn = form.get("username", "")
    user = next((u for u in store.users.values() if u["userPrincipalName"].lower() == upn.lower()), None)
    cid = entry["client_id"]
    if user is None or user.get("accountEnabled") is False or not form.get("password") or user.get("_password") != form.get("password"):
        code, why = (50034, "The user does not exist in the directory.") if user is None else (50057, "The user account is disabled.") if user.get("accountEnabled") is False \
            else (50126, "Error validating credentials due to invalid username or password.")
        store.interactive_sign_in(user, upn, cid, False, code, why)
        return _oauth_err(400, "invalid_grant", f"AADSTS{code}: {why}")
    sig = ext.signals_from(form, headers, "deviceCode")
    sig["clientAppType"] = "mobileAppsAndDesktopClients"
    d = ext.decide(store, user, cid, sig)
    if d["blocked"]:
        code, msg, _ = d["blocked"]
        entry["state"] = "declined"
        entry["error"] = (code, msg)
        store.interactive_sign_in(user, upn, cid, False, code, msg.split(": ", 1)[-1], ca="failure", extra=_ca_log(d, sig, "deviceCode"))
        return _oauth_err(400 if code != 53003 else 403, "access_denied" if code == 53003 else "interaction_required", msg)
    store.interactive_sign_in(user, upn, cid, True, 0, None, ca=d["status"], extra=_ca_log(d, sig, "deviceCode"))
    entry.update(state="approved", upn=user["userPrincipalName"], ca={"session": d["session"], "mfa": d["mfa"], "sig": sig})
    return _json(200, {"status": "approved", "message": "You have signed in; return to the device."})


def _token_device_code(store: GraphStore, form: dict, client_id: str) -> Response:
    codes = ext.device_codes(store)
    entry = codes.get(form.get("device_code", ""))
    if entry is None or entry["client_id"] != client_id:
        return _oauth_err(400, "invalid_grant", "AADSTS70000: The device code is invalid or was issued to a different client.")
    if time.time() - entry["at"] > ext.DEVICE_CODE_TTL:
        codes.pop(form["device_code"], None)
        return _oauth_err(400, "expired_token", "AADSTS70019: The device code has expired.")
    if entry["state"] == "pending":
        return _oauth_err(400, "authorization_pending", "AADSTS70016: OAuth 2.0 device flow error. Authorization is pending. Continue polling.")
    if entry["state"] == "declined":
        codes.pop(form["device_code"], None)
        return _oauth_err(400, "authorization_declined", entry["error"][1])
    codes.pop(form["device_code"], None)
    user = next((u for u in store.users.values() if u["userPrincipalName"].lower() == entry["upn"].lower()), None)
    return _issue(store, form, client_id, user=user, scope=entry["scope"] or form.get("scope", ""), ca=entry.get("ca"))


# ── real JWT issuance (core/azure_entra_tokens_core) + OIDC discovery ─────────────────────────────────
def _tokens():
    try:
        from core import azure_entra_tokens_core as m
    except ImportError:   # pragma: no cover - Pyodide flat layout
        import azure_entra_tokens_core as m  # type: ignore
    return m


def _resource_app(store: GraphStore, resource: str):
    """The application registration that owns ``resource`` (an identifierUri, ``api://<appId>`` or the bare appId), else None."""
    r = (resource or "").rstrip("/").lower()
    for a in store.applications.values():
        if r in {u.rstrip("/").lower() for u in a.get("identifierUris", [])} or r in (a["appId"].lower(), "api://" + a["appId"].lower()):
            return a
    return None


def _granted_roles(app: dict | None, client: dict | None) -> list:
    """App roles of ``app`` that ``client`` holds: the client's requiredResourceAccess entries of type Role (an admin-consented grant)."""
    if not app or not client:
        return []
    ids = {x["id"] for rra in client.get("requiredResourceAccess", []) if rra.get("resourceAppId") == app["appId"]
           for x in rra.get("resourceAccess", []) if x.get("type") == "Role"}
    return [r["value"] for r in app.get("appRoles", []) if r.get("id") in ids and r.get("isEnabled", True) and r.get("value")]


def _issue(store: GraphStore, form: dict, client_id: str, *, app: dict | None = None, sp: dict | None = None, user: dict | None = None,
           scope: str | None = None, resource: str | None = None, ca: dict | None = None, auth_time: float | None = None) -> Response:
    """Build the token response of any grant: a signed RS256 access token (+ id_token / client_info / refresh_token for delegated grants)."""
    T = _tokens()
    v2 = bool(form.get("_v2"))
    tid = store.organization["id"]
    scope = form.get("scope", "") if scope is None else scope
    res, names, oidc = T.split_scope(scope)
    if not v2:
        res = resource or form.get("resource", "") or "https://graph.microsoft.com"
    res = res or "https://graph.microsoft.com"
    client = app or next((a for a in store.applications.values() if a["appId"] == client_id), None)
    rapp = _resource_app(store, res)
    out = {"token_type": "Bearer", "expires_in": T.LIFETIME, "ext_expires_in": T.LIFETIME}
    if user is None:
        oid = (sp or {}).get("id") or (client or {}).get("id") or client_id
        tok, claims = T.access_token(tid=tid, v2=v2, aud=res, client_id=client_id, oid=oid, roles=_granted_roles(rapp, client))
        out["access_token"] = tok
        if v2:
            out["scope"] = scope
    else:
        scp = [n for n in names if n != ".default"]
        if not scp:
            scp = [x["value"] for x in ((rapp or {}).get("api") or {}).get("oauth2PermissionScopes", []) if x.get("isEnabled", True) and x.get("value")] \
                or (["User.Read"] if "graph.microsoft.com" in res else ["user_impersonation"])
        u = {"id": user["id"], "upn": user["userPrincipalName"], "name": user.get("displayName"),
             "given_name": user.get("givenName") or "", "family_name": user.get("surname") or ""}
        tok, claims = T.access_token(tid=tid, v2=v2, aud=res, client_id=client_id, user=u, scp=scp, nonce=form.get("nonce"))
        out["access_token"] = tok
        if v2:
            out["scope"] = " ".join(scp)
        if "openid" in oidc or not v2:
            out["id_token"] = T.id_token(tid=tid, client_id=client_id, user=u, nonce=form.get("nonce"))
            out["client_info"] = T.client_info(user["id"], tid)
        if "offline_access" in oidc or not v2:
            rt = "1." + T.b64u(uuid.uuid4().bytes + uuid.uuid4().bytes + uuid.uuid4().bytes)
            store.refresh_tokens[rt] = {"client_id": client_id, "upn": user["userPrincipalName"], "scope": scope, "resource": res,
                                        "v2": v2, "at": time.time(), "auth_time": auth_time or time.time(), "ca": ca}
            for k in [k for k, v in store.refresh_tokens.items() if time.time() - v["at"] > 90 * 86400]:
                store.refresh_tokens.pop(k, None)
            out["refresh_token"] = rt
        if ca and ca.get("session"):
            out["vyomi_session_controls"] = ca["session"]
            sif = ca["session"].get("signInFrequencySeconds")
            if sif is not None:
                out["refresh_token_expires_in"] = sif
    if not v2:
        out.update(resource=res, expires_on=str(claims["exp"]), not_before=str(claims["nbf"]))
    return _json(200, out)


def _token_refresh(store: GraphStore, form: dict, client_id: str) -> Response:
    """Redeem (and rotate) a refresh token: bound to the client_id; the user must still exist and be enabled. The endpoint version
    (v1/v2) is the one the request used, so a token obtained at v2 can be refreshed at v2 only as real Entra requires of msal."""
    entry = store.refresh_tokens.pop(form.get("refresh_token", ""), None)
    if not entry or time.time() - entry["at"] > 90 * 86400:
        return _oauth_err(400, "invalid_grant", "AADSTS70000: The refresh token is invalid, expired or was already redeemed.")
    if entry["client_id"] != client_id:
        return _oauth_err(400, "invalid_grant", "AADSTS70000: The refresh token was issued to a different client.")
    user = next((u for u in store.users.values() if u["userPrincipalName"].lower() == entry["upn"].lower()), None)
    if user is None or user.get("accountEnabled") is False:
        return _oauth_err(400, "invalid_grant", "AADSTS50057: The user account is disabled or no longer exists.")
    ca = entry.get("ca") or None
    sif = ((ca or {}).get("session") or {}).get("signInFrequencySeconds")
    if sif is not None and time.time() - entry.get("auth_time", entry["at"]) >= sif:
        store.user_sign_in(user, user["userPrincipalName"], client_id, False, 70043, "The refresh token has expired due to sign-in frequency checks by conditional access.", ca="failure")
        return _oauth_err(400, "invalid_grant", "AADSTS70043: The refresh token has expired or is invalid due to sign-in frequency checks by conditional access. "
                                                  "The token was issued on a previous sign-in; the user must reauthenticate.")
    d = ext.decide(store, user, client_id, dict((ca or {}).get("sig") or {}, flow="refreshToken")) if getattr(store, "ca_policies", None) else None
    if d and d["blocked"]:
        code, msg, _ = d["blocked"]
        store.user_sign_in(user, user["userPrincipalName"], client_id, False, code, msg.split(": ", 1)[-1], ca="failure", extra=_ca_extra(d, d["sig"]))
        return _oauth_err(400 if code != 53003 else 403, "access_denied" if code == 53003 else "interaction_required", msg)
    store.user_sign_in(user, user["userPrincipalName"], client_id, True, 0, None, ca=(d or {}).get("status", "notApplied"), extra=_ca_extra(d, d["sig"]) if d else None)
    return _issue(store, form, client_id, user=user, scope=form.get("scope") or entry["scope"], resource=form.get("resource") or entry["resource"],
                  ca=({**ca, "session": d["session"]} if d and ca else ca), auth_time=entry.get("auth_time"))


def _discovery(store: GraphStore, method: str, segs: list, headers: dict | None):
    """OIDC discovery + JWKS the way login.microsoftonline.com serves them. None = not a discovery path."""
    if method != "GET":
        return None
    T, base, tid = _tokens(), _origin(headers), store.organization["id"]
    if segs[-2:] == [".well-known", "openid-configuration"] and len(segs) in (3, 4) and segs[0] not in ("v1.0", "beta"):
        v2 = len(segs) == 4 and segs[1] == "v2.0"
        if len(segs) == 4 and not v2:
            return None
        return _json(200, T.openid_config(base, tid, v2=v2))
    if segs and segs[-1] == "keys" and "discovery" in segs and len(segs) <= 4 and segs[0] not in ("v1.0", "beta"):
        return _json(200, T.jwks())
    if len(segs) == 3 and segs[0] == "common" and segs[1].lower() == "userrealm":   # msal ROPC realm discovery (it drops the port, see azure_tls_front)
        upn = segs[2]
        dom = upn.split("@", 1)[-1]
        return _json(200, {"ver": "1.0", "account_type": "Managed", "domain_name": dom, "cloud_instance_name": "microsoftonline.com", "cloud_audience_urn": "urn:federation:MicrosoftOnline"})
    if segs[-2:] == ["discovery", "instance"]:
        return _json(200, T.instance_discovery(base, "common"))
    return None


def _ext(res) -> Response:
    status, obj = res
    return Response(status=status) if obj is None else _json(status, obj)


# ── dispatch ────────────────────────────────────────────────────────────────
def dispatch(store: GraphStore, method: str, path: str,
             query: dict | None = None, headers: dict | None = None,
             body: bytes = b"") -> Response:
    method = (method or "GET").upper()
    p = path.split("?", 1)[0]
    # oauth2/v2.0/token carries no /v1.0 or /beta prefix (it's not a Graph path at all in
    # real Azure — a different host, login.microsoftonline.com — but this relay routes by
    # path shape alone), so it's checked before the Graph-version prefix is stripped below.
    raw_segs = [s for s in p.split("/") if s != ""]
    if raw_segs and raw_segs[-1] == "token" and "oauth2" in raw_segs:
        return _token(store, method, body, p, headers)
    disc = _discovery(store, method, raw_segs, headers)
    if disc is not None:
        return disc
    if raw_segs and raw_segs[-1] == "devicecode" and "oauth2" in raw_segs:
        return _devicecode(store, method, body, headers, path)
    if raw_segs and raw_segs[-1] == "deviceauth" and "oauth2" in raw_segs:
        return _deviceauth(store, method, body, headers)
    if raw_segs and raw_segs[-1] == "authorize" and "oauth2" in raw_segs:
        return _authorize(store, method, body, headers)
    if p.startswith("/v1.0"):
        p = p[len("/v1.0"):]
    elif p.startswith("/beta"):
        p = p[len("/beta"):]
    segs = [s for s in p.split("/") if s != ""]
    try:
        payload = json.loads(body.decode("utf-8")) if body else {}
    except Exception:
        payload = {}

    if not segs:
        return _err(404, "Request_ResourceNotFound", f"Unknown path: {path}")

    head = segs[0].lower()
    q = query or {}

    if head == "$batch" and method == "POST":
        out = []
        for r in (payload.get("requests") or [])[:20]:
            u = str(r.get("url", "")).lstrip("/")
            rb = json.dumps(r.get("body") or {}).encode() if r.get("body") is not None else b""
            from urllib.parse import parse_qsl
            rq = dict(parse_qsl(u.split("?", 1)[1])) if "?" in u else {}
            res = dispatch(store, r.get("method", "GET"), "/v1.0/" + u.split("?", 1)[0], rq, headers, rb)
            try:
                rbody = json.loads(res.body) if res.body else None
            except Exception:
                rbody = None
            out.append({"id": r.get("id"), "status": res.status, "body": rbody})
        return _json(200, {"responses": out})

    if head == "subscribedskus" and method == "GET":
        return _collection([ext.sku_view(store, k) for k in ext.SKUS])
    if head == "identity" and len(segs) >= 3 and segs[1].lower() == "conditionalaccess":
        sub = segs[2].lower()
        if sub == "policies":
            return _ext(ext.ca_policy(store, method, segs[3:], payload))
        if sub == "namedlocations":
            return _ext(ext.named_location(store, method, segs[3:], payload))
        if sub in ("authenticationstrengths", "authenticationstrength"):
            return _ext(ext.auth_strength(store, method, segs[3:] if sub == "authenticationstrengths" else segs[4:], payload))
        if sub == "evaluate" and method == "POST":
            return _ext(ext.what_if(store, payload))
    if head == "policies" and len(segs) >= 2 and segs[1].lower() == "authenticationstrengthpolicies":
        return _ext(ext.auth_strength(store, method, segs[2:], payload))
    if head == "informationprotection" and len(segs) >= 3 and segs[1].lower() == "bitlocker" and segs[2].lower() == "recoverykeys":
        return _ext(ext.bitlocker(store, method, segs[3:], payload, q))
    if head == "directory" and len(segs) >= 2 and segs[1].lower() == "attributesets":
        return _ext(ext.csa_sets(store, method, segs[2:], payload))
    if head == "directory" and len(segs) >= 2 and segs[1].lower() == "customsecurityattributedefinitions":
        return _ext(ext.csa_defs(store, method, segs[2:], payload))
    if head == "directory" and len(segs) >= 4 and segs[1].lower() == "administrativeunits" and segs[3].lower() == "members":
        return _ext(ext.au_members(store, segs[2], method, segs[4:], payload))
    if head == "users" and len(segs) == 3 and segs[2].lower() == "assignlicense" and method == "POST":
        return _ext(ext.assign_license(store, segs[1], payload))
    if head == "users" and len(segs) == 3 and segs[2].lower() == "licensedetails" and method == "GET":
        return _ext(ext.license_details(store, segs[1]))
    if head == "users" and len(segs) == 4 and segs[2].lower() == "authentication" and segs[3].lower() == "requirements":
        return _ext(ext.mfa_requirements(store, segs[1], method, payload))
    if head == "users" and len(segs) == 2 and method == "GET" and "customsecurityattributes" in str(q.get("$select", "")).lower():
        u = store.users.get(segs[1])
        if u:
            return _json(200, {"id": u["id"], "customSecurityAttributes": ext.csa_view(u)})

    if head == "users":
        if len(segs) == 1:
            return _list_users(store) if method == "GET" else _create_user(store, payload) if method == "POST" else _err(405, "Request_UnsupportedQuery", method)
        if len(segs) == 2:
            uid = segs[1]
            if method == "GET":
                return _get_user(store, uid)
            if method == "PATCH":
                return _patch_user(store, uid, payload)
            if method == "DELETE":
                return _delete_user(store, uid)
        if len(segs) == 3 and segs[2] == "memberOf" and method == "GET":
            return _member_of(store, segs[1])
        if len(segs) == 3 and segs[2] == "registeredDevices":
            if method == "GET":
                return _list_registered_devices(store, segs[1])
            if method == "POST":
                return _create_device(store, segs[1], payload)

    if head == "devices":
        if len(segs) == 1 and method == "GET":
            return _list_devices(store)
        if len(segs) == 2:
            if method == "GET":
                return _get_device(store, segs[1])
            if method == "DELETE":
                return _delete_device(store, segs[1])

    if head == "groups":
        if len(segs) == 1:
            return _list_groups(store) if method == "GET" else _create_group(store, payload) if method == "POST" else _err(405, "Request_UnsupportedQuery", method)
        if len(segs) == 2:
            gid = segs[1]
            if method == "GET":
                return _get_group(store, gid)
            if method == "DELETE":
                return _delete_group(store, gid)
        if len(segs) == 3 and segs[2] == "members" and method == "GET":
            return _list_members(store, segs[1])
        if len(segs) == 4 and segs[2] == "members" and segs[3] == "$ref" and method == "POST":
            return _add_member(store, segs[1], payload)
        if len(segs) == 5 and segs[2] == "members" and segs[4] == "$ref" and method == "DELETE":
            return _remove_member(store, segs[1], segs[3])

    if head == "applications":
        if len(segs) == 1:
            return _list_applications(store) if method == "GET" else _create_application(store, payload) if method == "POST" else _err(405, "Request_UnsupportedQuery", method)
        if len(segs) == 2:
            oid = segs[1]
            if method == "GET":
                return _get_application(store, oid)
            if method == "PATCH":
                return _patch_application(store, oid, payload)
            if method == "DELETE":
                return _delete_application(store, oid)
        if len(segs) == 3 and segs[2] == "addPassword" and method == "POST":
            return _add_password(store, segs[1], payload)
        if len(segs) == 3 and segs[2] == "removePassword" and method == "POST":
            return _remove_password(store, segs[1], payload)

    if head == "serviceprincipals":
        if len(segs) == 1:
            return _list_service_principals(store) if method == "GET" else _err(405, "Request_UnsupportedQuery", method)
        if len(segs) == 2:
            sid = segs[1]
            if method == "GET":
                return _get_service_principal(store, sid)
            if method == "DELETE":
                return _delete_service_principal(store, sid)

    if head == "domains":
        if len(segs) == 1:
            return _list_domains(store) if method == "GET" else _add_domain(store, payload) if method == "POST" else _err(405, "Request_UnsupportedQuery", method)
        if len(segs) == 2 and method == "DELETE":
            return _delete_domain(store, segs[1])

    if head == "directory" and len(segs) >= 2 and segs[1].lower() == "administrativeunits":
        if len(segs) == 2:
            return _list_aus(store) if method == "GET" else _create_au(store, payload) if method == "POST" else _err(405, "Request_UnsupportedQuery", method)
        if len(segs) == 3 and method == "DELETE":
            return _delete_au(store, segs[2])

    if head == "organization":
        if len(segs) == 1 and method == "GET":
            return _get_organization(store)
        if len(segs) == 2 and method == "PATCH":
            return _patch_organization(store, payload)

    if head == "settings" and len(segs) == 2 and segs[1].lower() == "directory":
        if method == "GET":
            return _get_directory_settings(store)
        if method == "PATCH":
            return _patch_directory_settings(store, payload)

    if head == "policies" and len(segs) == 2 and segs[1].lower() == "identitysecuritydefaultsenforcementpolicy":
        if method == "GET":
            return _get_security_defaults(store)
        if method == "PATCH":
            return _patch_security_defaults(store, payload)

    if head == "auditlogs" and len(segs) == 2:
        if segs[1].lower() == "directoryaudits" and method == "GET":
            return _list_audit_logs(store)
        if segs[1].lower() == "signins" and method == "GET":
            return _list_sign_in_logs(store)

    return _err(404, "Request_ResourceNotFound", f"Unsupported {method} {path}")
