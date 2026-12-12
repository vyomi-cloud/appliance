# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""GCP Resource Manager core — substrate-independent. Speaks a faithful slice of the
native **Cloud Resource Manager v3** (`cloudresourcemanager.googleapis.com`), **Resource
Manager Tags v3** (`tagKeys`) and **Essential Contacts v1** (`essentialcontacts.googleapis.com`)
and **Org Policy v2** (`orgpolicy.googleapis.com`) REST APIs, so the native
`google-cloud-resource-manager` / `google-cloud-resource-settings` SDKs and `gcloud` work
unchanged against it. It also hosts the org-scoped resources every Vyomi project's
single backing organization makes real: Cloud Identity Groups, Workforce Identity
Federation pools and Principal Access Boundary policies/bindings.

NO fastapi / google-cloud / socket / subprocess imports -> loads under Pyodide.

Wire shapes:
    Project
      GET    /v3/projects/{projectId}                 -> Project (parent: this project's
                                                          real backing organization, auto-created)
      PATCH  /v3/projects/{projectId}                  body {displayName?, labels?} -> Project
      POST   /v3/projects                              body {projectId,displayName?,parent?} -> Project
      GET    /v3/projects:search?query=                -> {projects:[...]}  (name/ID substring match)
      DELETE /v3/projects/{projectId}                  -> {}  (immediate delete; Vyomi has no
                                                          30-day recoverable soft-delete / folders)
    Organizations (every project belongs to the one Vyomi-wide organization)
      GET    /v3/organizations/{id}                   -> Organization
      GET    /v3/organizations[:search]                -> {organizations:[the one org]}
    Tag keys
      POST   /v3/tagKeys          body {parent,shortName,description} -> TagKey
      GET    /v3/tagKeys?parent=projects/{p}          -> {tagKeys:[...]}
      GET    /v3/tagKeys/{id}
      DELETE /v3/tagKeys/{id}
    Tag values (nested under a tag key)
      POST   /v3/tagValues        body {parent: "tagKeys/{id}", shortName, description} -> TagValue
      GET    /v3/tagValues?parent=tagKeys/{id}        -> {tagValues:[...]}
      GET    /v3/tagValues/{id}
      DELETE /v3/tagValues/{id}
    Tag bindings (attach a tag value to ANY resource by its full resource name — the
    GCP-wide tags other services, like gcp.storage.tags, attach to a bucket/instance/…)
      POST   /v3/tagBindings      body {parent: "<full resource name>", tagValue: "tagValues/{id}"} -> TagBinding
      GET    /v3/tagBindings?parent=<full resource name>  -> {tagBindings:[...]}
      DELETE /v3/tagBindings/{id}
    Essential contacts
      POST   projects/{p}/contacts   body {email,notificationCategorySubscriptions,languageTag}
      GET    projects/{p}/contacts   -> {contacts:[...]}
      DELETE projects/{p}/contacts/{id}
    Org policies
      POST   {parent}/policies?policyId=constraints/x   body {spec:{rules:[...]}} -> Policy
      GET    {parent}/policies        -> {policies:[...]}
      GET    {name}
      DELETE {name}
    Cloud Identity Groups (Cloud Identity Groups v1)
      POST   /v1/groups   body {groupKey:{id:email},displayName?,parent?} -> Group
      GET    /v1/groups[?parent=organizations/{id}]  -> {groups:[...]}
      GET/DELETE /v1/groups/{id}
      POST   /v1/{group}/memberships   body {preferredMemberKey:{id}}   -> Membership
      GET/DELETE /v1/{group}/memberships[/{id}]
    Workforce Identity Federation pools
      POST   /v1/locations/global/workforcePools?workforcePoolId=X  body {displayName?,parent?}
      GET    /v1/locations/global/workforcePools[?parent=]   -> {workforcePools:[...]}
      GET/DELETE /v1/locations/global/workforcePools/{id}
    Principal Access Boundary policies + bindings (ENFORCED by gcp_iam_core.py's
    testIamPermissions, which this module's `pab_bindings`/`pab_policies` back)
      POST   /v3/{org}/locations/global/principalAccessBoundaryPolicies?principalAccessBoundaryPolicyId=X
             body {displayName?,details:{rules:[{resources:[...]}]}}
      GET    /v3/{org}/locations/global/principalAccessBoundaryPolicies[/{id}]
      DELETE /v3/{org}/locations/global/principalAccessBoundaryPolicies/{id}
      POST   /v3/{org}/locations/global/policyBindings?policyBindingId=X
             body {policy,target:{principal}}
      GET/DELETE /v3/{org}/locations/global/policyBindings[/{id}]

Errors use the native GCP shape {"error":{"code","message","status"}}.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import uuid
from core import gcp_wif_core as wif   # provider validation / attribute mapping (shared with the IAM core)
from datetime import datetime, timezone
from dataclasses import dataclass, field
from urllib.parse import unquote


@dataclass
class RmResponse:
    status: int = 200
    headers: dict = field(default_factory=dict)
    body: bytes = b""
    media_type: str | None = "application/json"


class ResourceManagerStore:
    """Public dict attrs only -> persisted/synced by core/nano_persist."""

    def __init__(self):
        self.projects: dict = {}       # projectId -> Project
        self.tag_keys: dict = {}       # name "tagKeys/{id}" -> TagKey
        self.tag_values: dict = {}     # name "tagValues/{id}" -> TagValue
        self.tag_bindings: dict = {}   # name "tagBindings/{id}" -> TagBinding
        self.contacts: dict = {}       # "projects/{p}/contacts/{id}" -> Contact
        self.org_policies: dict = {}   # policy name -> Policy
        self.organizations: dict = {}  # "organizations/{id}" -> Organization
        self.groups: dict = {}         # "groups/{id}" -> Group (Cloud Identity)
        self.group_memberships: dict = {}  # "groups/{id}/memberships/{id}" -> Membership
        self.workforce_pools: dict = {}    # "locations/global/workforcePools/{id}" -> WorkforcePool
        self.pab_policies: dict = {}       # PAB policy name -> PrincipalAccessBoundaryPolicy
        self.pab_bindings: dict = {}       # PolicyBinding name -> PolicyBinding
        self.workforce_providers: dict = {}   # full workforce provider name -> WorkforcePoolProvider
        self.folders: dict = {}        # "folders/{id}" -> Folder (resource hierarchy)
        self.org_policy_simulations: dict = {}   # "projects/{p}/simulations/{id}" -> constraint simulation report (history)
        self.custom_constraints: dict = {}       # "organizations/{id}/customConstraints/custom.X" -> CustomConstraint (Org Policy v2)


def _json(status: int, obj: dict) -> RmResponse:
    return RmResponse(status=status, body=json.dumps(obj).encode())


def _err(status: int, message: str, gstatus: str) -> RmResponse:
    body = {"error": {"code": status, "message": message, "status": gstatus}}
    return RmResponse(status=status, body=json.dumps(body).encode())


def _project_number(project_id: str) -> str:
    # Stable 12-digit numeric project number derived from the project id (GCP's are
    # globally-unique random numbers; determinism here just keeps re-reads stable).
    try:   # the GCP space's own project has ONE number (core/gcp_project), whatever spelling is asked for
        from core import gcp_project as _gp
        n = _gp.number_of(project_id)
        if n:
            return n
    except Exception:
        pass
    return str(int(hashlib.sha1(project_id.encode()).hexdigest(), 16) % (10 ** 12)).zfill(12)


# ── organizations ─────────────────────────────────────────────────────────────
# Vyomi's GCP lens is single-customer: every project it hosts belongs to the SAME
# backing organization (a Google Workspace / Cloud Identity account normally owns
# every project under it, same as this). This is what lets the org-scoped IAM & Admin
# pages (Groups, Workforce Identity Federation, Principal Access Boundary, Identity &
# Organization) be real instead of "requires an organization" — the organization
# always exists, a project's `parent` always points at it unless the caller supplies
# a different one explicitly at creation.
_DEFAULT_ORG_ID = "908614232548"


def get_or_create_default_org(store: ResourceManagerStore) -> dict:
    name = f"organizations/{_DEFAULT_ORG_ID}"
    org = store.organizations.get(name)
    if org is None:
        customer_id = "C" + hashlib.sha1(name.encode()).hexdigest()[:8].upper()
        org = {
            "name": name,
            "displayName": "vyomi.example.com",
            "directoryCustomerId": customer_id,
            "state": "ACTIVE",
            "createTime": "2026-01-01T00:00:00Z",
            "owner": {"directoryCustomerId": customer_id},
        }
        store.organizations[name] = org
    return org


def _get_organization(store, name) -> RmResponse:
    org = store.organizations.get(name)
    if org is None and name == f"organizations/{_DEFAULT_ORG_ID}":
        org = get_or_create_default_org(store)
    if org is None:
        return _err(404, f"Organization {name} not found.", "NOT_FOUND")
    return _json(200, dict(org))


def _search_organizations(store) -> RmResponse:
    return _json(200, {"organizations": [dict(get_or_create_default_org(store))]})


# ── project ───────────────────────────────────────────────────────────────────
def _get_or_create_project(store: ResourceManagerStore, project_id: str) -> dict:
    p = store.projects.get(project_id)
    if p is None:
        org = get_or_create_default_org(store)
        p = {
            "name": f"projects/{_project_number(project_id)}",
            "projectId": project_id,
            "displayName": project_id,
            "state": "ACTIVE",
            "createTime": "2026-01-01T00:00:00Z",
            "etag": base64.b64encode(uuid.uuid4().bytes[:8]).decode(),
            "labels": {},
            "parent": {"type": "organization", "id": org["name"].split("/", 1)[1]},
        }
        store.projects[project_id] = p
    return p


def _get_project(store, project_id) -> RmResponse:
    return _json(200, dict(_get_or_create_project(store, project_id)))


def _patch_project(store, project_id, body) -> RmResponse:
    p = _get_or_create_project(store, project_id)
    if "displayName" in body:
        p["displayName"] = body["displayName"]
    if "labels" in body:
        p["labels"] = dict(body["labels"] or {})
    p["etag"] = base64.b64encode(uuid.uuid4().bytes[:8]).decode()
    return _json(200, dict(p))


_PROJECT_ID_RE = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$")


def _create_project(store, body) -> RmResponse:
    project_id = str(body.get("projectId", "")).strip()
    if not _PROJECT_ID_RE.match(project_id):
        return _err(400, "projectId must be 6-30 characters: lowercase letters, digits and "
                          "hyphens, starting with a letter and not ending with a hyphen.", "INVALID_ARGUMENT")
    if project_id in store.projects:
        return _err(409, f"Project {project_id} already exists.", "ALREADY_EXISTS")
    parent = None
    if body.get("parent"):
        parent, perr = _norm_parent(store, body["parent"])
        if perr:
            return perr
    p = _get_or_create_project(store, project_id)
    if body.get("displayName"):
        p["displayName"] = body["displayName"]
    if parent:
        p["parent"] = parent
    return _json(200, dict(p))


def _search_projects(store, query_str) -> RmResponse:
    q = (query_str or "").strip().lower()
    out = []
    for pid, p in sorted(store.projects.items()):
        if q and q not in pid.lower() and q not in str(p.get("displayName", "")).lower():
            continue
        out.append(dict(p))
    return _json(200, {"projects": out})


def _delete_project(store, project_id) -> RmResponse:
    if project_id not in store.projects:
        return _err(404, f"Project {project_id} not found.", "NOT_FOUND")
    del store.projects[project_id]
    return _json(200, {})


# ── folders (resource hierarchy: organization > folder* > project) ───────────────
_FOLDER_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _-]{1,28}[A-Za-z0-9]$")
MAX_FOLDER_DEPTH = 10


def _parent_str(parent) -> str:
    """Parent as the v3 string ("organizations/N" | "folders/N"); accepts the stored {type,id} form too."""
    if isinstance(parent, dict):
        t, i = parent.get("type"), parent.get("id")
        return f"{'organizations' if t == 'organization' else 'folders'}/{i}"
    return str(parent or "")


def _parent_dict(parent: str) -> dict:
    kind, _, i = parent.partition("/")
    return {"type": "organization" if kind == "organizations" else "folder", "id": i}


def _norm_parent(store, parent):
    """Validate a parent reference. -> (stored {type,id} dict | None, error RmResponse | None)."""
    ps = _parent_str(parent)
    if ps.startswith("organizations/"):
        get_or_create_default_org(store)
        if ps not in store.organizations:
            return None, _err(404, f"Organization {ps} not found.", "NOT_FOUND")
    elif ps.startswith("folders/"):
        f = store.folders.get(ps)
        if f is None:
            return None, _err(404, f"Folder {ps} not found.", "NOT_FOUND")
        if f["state"] != "ACTIVE":
            return None, _err(400, f"Folder {ps} is not in the ACTIVE state.", "FAILED_PRECONDITION")
    else:
        return None, _err(400, "Parent must be of the form organizations/{id} or folders/{id}.", "INVALID_ARGUMENT")
    return _parent_dict(ps), None


def _folder_depth(store, parent: str) -> int:
    d = 0
    while parent.startswith("folders/"):
        d += 1
        parent = _parent_str(store.folders[parent]["parent"]) if parent in store.folders else ""
    return d


def _is_descendant(store, folder_name: str, candidate: str) -> bool:
    """True if `candidate` is `folder_name` or inside it."""
    cur = candidate
    while cur.startswith("folders/"):
        if cur == folder_name:
            return True
        cur = _parent_str(store.folders[cur]["parent"]) if cur in store.folders else ""
    return False


def _children(store, parent: str, include_deleted=False):
    fs = [f for f in store.folders.values() if _parent_str(f["parent"]) == parent and (include_deleted or f["state"] == "ACTIVE")]
    ps = [p for p in store.projects.values() if _parent_str(p.get("parent")) == parent and p.get("state", "ACTIVE") == "ACTIVE"]
    return fs, ps


def _name_taken(store, parent: str, display: str, ignore: str = "") -> bool:
    return any(f["name"] != ignore and f["state"] == "ACTIVE" and _parent_str(f["parent"]) == parent
               and f["displayName"].lower() == display.lower() for f in store.folders.values())


def _op(response: dict) -> RmResponse:
    return _json(200, {"name": "operations/" + uuid.uuid4().hex[:16], "done": True,
                       "metadata": {"@type": "type.googleapis.com/google.cloud.resourcemanager.v3.FolderOperation"},
                       "response": {"@type": "type.googleapis.com/google.cloud.resourcemanager.v3.Folder", **response}})


def _now() -> str:
    import datetime
    return datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _check_folder_display(display: str):
    if not _FOLDER_NAME_RE.match(display or ""):
        return _err(400, "Folder displayName must be 3-30 characters: letters, digits, spaces, hyphens and underscores, "
                         "starting and ending with a letter or digit.", "INVALID_ARGUMENT")
    return None


def _create_folder(store, body) -> RmResponse:
    display = str(body.get("displayName") or "").strip()
    bad = _check_folder_display(display)
    if bad:
        return bad
    parent_d, perr = _norm_parent(store, body.get("parent"))
    if perr:
        return perr
    parent = _parent_str(parent_d)
    if _folder_depth(store, parent) >= MAX_FOLDER_DEPTH:
        return _err(400, f"Folder nesting is limited to {MAX_FOLDER_DEPTH} levels.", "FAILED_PRECONDITION")
    if _name_taken(store, parent, display):
        return _err(409, f"A folder named '{display}' already exists under {parent}.", "ALREADY_EXISTS")
    fid = str(int(uuid.uuid4().hex[:12], 16) % (10 ** 12)).zfill(12)
    now = _now()
    f = {"name": f"folders/{fid}", "parent": parent, "displayName": display, "state": "ACTIVE",
         "createTime": now, "updateTime": now, "etag": base64.b64encode(uuid.uuid4().bytes[:8]).decode()}
    store.folders[f["name"]] = f
    return _op(dict(f))


def _get_folder(store, name) -> RmResponse:
    f = store.folders.get(name)
    if f is None:
        return _err(404, f"Folder {name} not found.", "NOT_FOUND")
    return _json(200, dict(f))


def _list_folders(store, query) -> RmResponse:
    parent = str(query.get("parent", "")).strip()
    if not parent.startswith(("organizations/", "folders/")):
        return _err(400, "parent is required and must be organizations/{id} or folders/{id}.", "INVALID_ARGUMENT")
    show_deleted = str(query.get("showDeleted", "")).lower() == "true"
    out = sorted((dict(f) for f in store.folders.values() if _parent_str(f["parent"]) == parent
                  and (show_deleted or f["state"] == "ACTIVE")), key=lambda f: f["displayName"].lower())
    return _json(200, {"folders": out})


def _search_folders(store, query) -> RmResponse:
    q = str(query.get("query", "")).strip()
    out = []
    for f in store.folders.values():
        if f["state"] != "ACTIVE":
            continue
        ok = True
        for term in [t for t in re.split(r"\s+(?:AND\s+)?", q) if t]:
            k, _, v = term.partition(":") if ":" in term else term.partition("=")
            v = v.strip('"').lower()
            if k == "displayName" or not v:
                ok = ok and (v in f["displayName"].lower() if v else term.lower() in f["displayName"].lower())
            elif k == "parent":
                ok = ok and _parent_str(f["parent"]).lower() == v
            elif k == "state":
                ok = ok and f["state"].lower() == v
            else:
                ok = ok and term.lower() in f["displayName"].lower()
        if ok:
            out.append(dict(f))
    return _json(200, {"folders": sorted(out, key=lambda f: f["displayName"].lower())})


def _patch_folder(store, name, body, query) -> RmResponse:
    f = store.folders.get(name)
    if f is None:
        return _err(404, f"Folder {name} not found.", "NOT_FOUND")
    if f["state"] != "ACTIVE":
        return _err(400, f"Folder {name} is not ACTIVE.", "FAILED_PRECONDITION")
    if "displayName" in body:
        display = str(body["displayName"]).strip()
        bad = _check_folder_display(display)
        if bad:
            return bad
        if _name_taken(store, _parent_str(f["parent"]), display, ignore=name):
            return _err(409, f"A folder named '{display}' already exists under {_parent_str(f['parent'])}.", "ALREADY_EXISTS")
        f["displayName"] = display
    f["updateTime"] = _now()
    f["etag"] = base64.b64encode(uuid.uuid4().bytes[:8]).decode()
    return _op(dict(f))


def _move_folder(store, name, body) -> RmResponse:
    f = store.folders.get(name)
    if f is None:
        return _err(404, f"Folder {name} not found.", "NOT_FOUND")
    if f["state"] != "ACTIVE":
        return _err(400, f"Folder {name} is not ACTIVE.", "FAILED_PRECONDITION")
    dest_d, perr = _norm_parent(store, body.get("destinationParent"))
    if perr:
        return perr
    dest = _parent_str(dest_d)
    if _is_descendant(store, name, dest):
        return _err(400, "A folder cannot be moved into itself or one of its own descendants.", "FAILED_PRECONDITION")
    if dest == _parent_str(f["parent"]):
        return _err(400, "The destination parent is the folder's current parent.", "FAILED_PRECONDITION")
    if _name_taken(store, dest, f["displayName"], ignore=name):
        return _err(409, f"A folder named '{f['displayName']}' already exists under {dest}.", "ALREADY_EXISTS")
    # depth of the deepest descendant chain + destination depth must stay within the limit
    def height(n):
        kids = [c["name"] for c in store.folders.values() if _parent_str(c["parent"]) == n and c["state"] == "ACTIVE"]
        return 1 + max([height(k) for k in kids] or [0])
    if _folder_depth(store, dest) + height(name) > MAX_FOLDER_DEPTH:
        return _err(400, f"Folder nesting is limited to {MAX_FOLDER_DEPTH} levels.", "FAILED_PRECONDITION")
    f["parent"] = dest
    f["updateTime"] = _now()
    return _op(dict(f))


def _delete_folder(store, name) -> RmResponse:
    f = store.folders.get(name)
    if f is None:
        return _err(404, f"Folder {name} not found.", "NOT_FOUND")
    if f["state"] != "ACTIVE":
        return _err(400, f"Folder {name} is already scheduled for deletion.", "FAILED_PRECONDITION")
    fs, ps = _children(store, name)
    if fs or ps:
        return _err(400, f"Folder {name} is not empty: it still contains {len(ps)} active project(s) and {len(fs)} active folder(s). "
                         "Delete or move them first.", "FAILED_PRECONDITION")
    f["state"] = "DELETE_REQUESTED"
    f["deleteTime"] = f["updateTime"] = _now()
    return _op(dict(f))


def _undelete_folder(store, name) -> RmResponse:
    f = store.folders.get(name)
    if f is None:
        return _err(404, f"Folder {name} not found.", "NOT_FOUND")
    if f["state"] != "DELETE_REQUESTED":
        return _err(400, f"Folder {name} is not in the DELETE_REQUESTED state.", "FAILED_PRECONDITION")
    parent = _parent_str(f["parent"])
    if parent.startswith("folders/") and (parent not in store.folders or store.folders[parent]["state"] != "ACTIVE"):
        return _err(400, "The parent folder is not ACTIVE; undelete it first.", "FAILED_PRECONDITION")
    if _name_taken(store, parent, f["displayName"]):
        return _err(409, f"A folder named '{f['displayName']}' already exists under {parent}.", "ALREADY_EXISTS")
    f["state"] = "ACTIVE"
    f.pop("deleteTime", None)
    f["updateTime"] = _now()
    return _op(dict(f))


def _move_project(store, project_id, body) -> RmResponse:
    p = _get_or_create_project(store, project_id)       # like GetProject: the space's project materialises on first use
    dest_d, perr = _norm_parent(store, body.get("destinationParent"))
    if perr:
        return perr
    if _parent_str(p.get("parent")) == _parent_str(dest_d):
        return _err(400, "The destination parent is the project's current parent.", "FAILED_PRECONDITION")
    p["parent"] = dest_d
    p["etag"] = base64.b64encode(uuid.uuid4().bytes[:8]).decode()
    return _json(200, {"name": "operations/" + uuid.uuid4().hex[:16], "done": True,
                       "metadata": {"@type": "type.googleapis.com/google.cloud.resourcemanager.v3.MoveProjectMetadata"},
                       "response": {"@type": "type.googleapis.com/google.cloud.resourcemanager.v3.Project", **p}})


def _resolve_ancestry(store, project_id) -> RmResponse:
    p = _get_or_create_project(store, project_id)
    chain = [{"resourceId": {"type": "project", "id": project_id}}]
    cur = _parent_str(p.get("parent"))
    while cur.startswith("folders/") and cur in store.folders:
        chain.append({"resourceId": {"type": "folder", "id": cur.split("/", 1)[1]}})
        cur = _parent_str(store.folders[cur]["parent"])
    if cur.startswith("organizations/"):
        chain.append({"resourceId": {"type": "organization", "id": cur.split("/", 1)[1]}})
    return _json(200, {"ancestor": chain})


# ── tag keys ──────────────────────────────────────────────────────────────────
def _tagkey_id() -> str:
    return "tagKeys/" + str(int(hashlib.sha1(uuid.uuid4().bytes).hexdigest(), 16) % (10 ** 9))


def _create_tag_key(store, body) -> RmResponse:
    short = str(body.get("shortName", "")).strip()
    parent = str(body.get("parent", "")).strip()
    if not short:
        return _err(400, "shortName is required.", "INVALID_ARGUMENT")
    if not parent:
        return _err(400, "parent is required.", "INVALID_ARGUMENT")
    for tk in store.tag_keys.values():
        if tk["parent"] == parent and tk["shortName"] == short:
            return _err(409, f"TagKey {short} already exists under {parent}.", "ALREADY_EXISTS")
    name = _tagkey_id()
    tk = {
        "name": name,
        "parent": parent,
        "shortName": short,
        "namespacedName": f"{parent.split('/')[-1]}/{short}",
        "description": body.get("description", ""),
        "createTime": "2026-01-01T00:00:00Z",
        "etag": base64.b64encode(uuid.uuid4().bytes[:8]).decode(),
    }
    store.tag_keys[name] = tk
    return _json(200, dict(tk))


def _list_tag_keys(store, parent) -> RmResponse:
    out = [dict(tk) for tk in sorted(store.tag_keys.values(), key=lambda t: t["name"]) if tk["parent"] == parent]
    return _json(200, {"tagKeys": out})


def _get_tag_key(store, name) -> RmResponse:
    tk = store.tag_keys.get(name)
    if tk is None:
        return _err(404, f"TagKey {name} not found.", "NOT_FOUND")
    return _json(200, dict(tk))


def _delete_tag_key(store, name) -> RmResponse:
    if name not in store.tag_keys:
        return _err(404, f"TagKey {name} not found.", "NOT_FOUND")
    for vname in [n for n, v in store.tag_values.items() if v["parent"] == name]:
        _delete_tag_value(store, vname)
    del store.tag_keys[name]
    return _json(200, {})


# ── tag values (nested under a tag key) ────────────────────────────────────────
def _tagvalue_id() -> str:
    return "tagValues/" + str(int(hashlib.sha1(uuid.uuid4().bytes).hexdigest(), 16) % (10 ** 9))


def _create_tag_value(store, body) -> RmResponse:
    short = str(body.get("shortName", "")).strip()
    parent = str(body.get("parent", "")).strip()
    if not short:
        return _err(400, "shortName is required.", "INVALID_ARGUMENT")
    tk = store.tag_keys.get(parent)
    if tk is None:
        return _err(404, f"TagKey {parent} not found.", "NOT_FOUND")
    for tv in store.tag_values.values():
        if tv["parent"] == parent and tv["shortName"] == short:
            return _err(409, f"TagValue {short} already exists under {parent}.", "ALREADY_EXISTS")
    name = _tagvalue_id()
    tv = {
        "name": name,
        "parent": parent,
        "shortName": short,
        "namespacedName": f"{tk['namespacedName']}/{short}",
        "description": body.get("description", ""),
        "createTime": "2026-01-01T00:00:00Z",
        "etag": base64.b64encode(uuid.uuid4().bytes[:8]).decode(),
    }
    store.tag_values[name] = tv
    return _json(200, dict(tv))


def _list_tag_values(store, parent) -> RmResponse:
    out = [dict(tv) for tv in sorted(store.tag_values.values(), key=lambda t: t["name"]) if tv["parent"] == parent]
    return _json(200, {"tagValues": out})


def _get_tag_value(store, name) -> RmResponse:
    tv = store.tag_values.get(name)
    if tv is None:
        return _err(404, f"TagValue {name} not found.", "NOT_FOUND")
    return _json(200, dict(tv))


def _delete_tag_value(store, name) -> RmResponse:
    if name not in store.tag_values:
        return _err(404, f"TagValue {name} not found.", "NOT_FOUND")
    for bname in [n for n, b in store.tag_bindings.items() if b["tagValue"] == name]:
        del store.tag_bindings[bname]
    del store.tag_values[name]
    return _json(200, {})


# ── tag bindings (attach a tag value to any resource by its full resource name) ────────
def _create_tag_binding(store, body) -> RmResponse:
    parent = str(body.get("parent", "")).strip()
    tag_value = str(body.get("tagValue", "")).strip()
    if not parent or not tag_value:
        return _err(400, "parent and tagValue are required.", "INVALID_ARGUMENT")
    tv = store.tag_values.get(tag_value)
    if tv is None:
        return _err(404, f"TagValue {tag_value} not found.", "NOT_FOUND")
    # Real API: at most one value of a given tag KEY can be bound to a resource.
    for b in store.tag_bindings.values():
        if b["parent"] != parent:
            continue
        other = store.tag_values.get(b["tagValue"])
        if other and other["parent"] == tv["parent"]:
            return _err(409, f"A value for tag key {tv['parent']} is already bound to {parent}.", "ALREADY_EXISTS")
    bid = uuid.uuid4().hex[:16]
    name = f"tagBindings/{bid}"
    tb = {"name": name, "parent": parent, "tagValue": tag_value, "tagValueNamespacedName": tv["namespacedName"]}
    store.tag_bindings[name] = tb
    return _json(200, dict(tb))


def _list_tag_bindings(store, parent) -> RmResponse:
    out = [dict(b) for n, b in sorted(store.tag_bindings.items()) if b["parent"] == parent]
    return _json(200, {"tagBindings": out})


def _delete_tag_binding(store, name) -> RmResponse:
    if name not in store.tag_bindings:
        return _err(404, f"TagBinding {name} not found.", "NOT_FOUND")
    del store.tag_bindings[name]
    return _json(200, {})


# ── essential contacts ────────────────────────────────────────────────────────
def _create_contact(store, project, body) -> RmResponse:
    email = str(body.get("email", "")).strip()
    if not email or "@" not in email:
        return _err(400, "A valid email is required.", "INVALID_ARGUMENT")
    cid = str(uuid.uuid4().int % (10 ** 10))
    name = f"projects/{project}/contacts/{cid}"
    c = {
        "name": name,
        "email": email,
        "notificationCategorySubscriptions": list(body.get("notificationCategorySubscriptions", ["ALL"])),
        "languageTag": body.get("languageTag", "en-US"),
        "validationState": "VALID",
        "validateTime": "2026-01-01T00:00:00Z",
    }
    store.contacts[name] = c
    return _json(200, dict(c))


def _list_contacts(store, project) -> RmResponse:
    prefix = f"projects/{project}/contacts/"
    out = [dict(c) for n, c in sorted(store.contacts.items()) if n.startswith(prefix)]
    return _json(200, {"contacts": out})


def _delete_contact(store, name) -> RmResponse:
    if name not in store.contacts:
        return _err(404, f"Contact {name} not found.", "NOT_FOUND")
    del store.contacts[name]
    return _json(200, {})


# ── org policy simulation ─────────────────────────────────────────────────────
# "Simulate constraint": evaluate a constraint change against the project's EXISTING resources
# (read from the real sibling stores) without applying it, and report which existing resources
# are non-compliant plus what changes for new ones. Vyomi-specific verb `POST …/policies:simulate`
# (the real Policy Simulator is a different, org-level product); only constraints Vyomi can
# evaluate against real state are supported.
SIMULATABLE = {
    "iam.disableServiceAccountKeyCreation": "boolean",
    "iam.disableServiceAccountCreation": "boolean",
    "storage.uniformBucketLevelAccess": "boolean",
    "storage.publicAccessPrevention": "boolean",
}


def _existing(store, constraint, project):
    """(evaluated_count, violations[{resource, reason}], effect) for `constraint` enforced on `project`."""
    fn = getattr(store, "inputs", None)   # wired by the router: the real sibling stores' state
    data = fn() if callable(fn) else {}
    if constraint == "iam.disableServiceAccountKeyCreation":
        keys = data.get("sa_keys") or {}
        viol = [{"resource": f"projects/{project}/serviceAccounts/{email}/keys/{kid}",
                 "reason": "A user-managed service account key already exists. Enforcing the constraint does not delete it, but no new key can be created."}
                for email, ks in sorted(keys.items()) if f"@{project}." in email
                for kid, k in sorted(ks.items()) if (k or {}).get("keyType", "USER_MANAGED") != "SYSTEM_MANAGED"]
        return len(keys), viol, "Creating a new user-managed service account key will fail with FAILED_PRECONDITION."
    if constraint == "iam.disableServiceAccountCreation":
        sas = data.get("service_accounts") or {}
        mine = [e for e in sas if f"@{project}." in e]
        return len(mine), [], "Creating a new service account will fail with FAILED_PRECONDITION; the %d existing account(s) are unaffected." % len(mine)
    if constraint in ("storage.uniformBucketLevelAccess", "storage.publicAccessPrevention"):
        buckets = data.get("buckets") or {}
        viol = []
        for name, meta in sorted(buckets.items()):
            cfg = (meta or {}).get("iamConfiguration") or {}
            if constraint == "storage.uniformBucketLevelAccess":
                if not (cfg.get("uniformBucketLevelAccess") or {}).get("enabled"):
                    viol.append({"resource": f"//storage.googleapis.com/projects/_/buckets/{name}", "reason": "Uniform bucket-level access is not enabled."})
            elif cfg.get("publicAccessPrevention") != "enforced":
                viol.append({"resource": f"//storage.googleapis.com/projects/_/buckets/{name}", "reason": "Public access prevention is not enforced."})
        return len(buckets), viol, "Buckets created without this setting would be rejected once the constraint is enforced."
    return 0, [], ""


def _simulate_org_policy(store, parent, body) -> RmResponse:
    constraint = str(body.get("constraint") or "").replace("constraints/", "", 1)
    if constraint not in SIMULATABLE:
        return _err(400, "Constraint %r cannot be simulated: Vyomi evaluates %s against real resources." % (constraint, ", ".join(sorted(SIMULATABLE))), "INVALID_ARGUMENT")
    enforce = bool(body.get("enforce", True))
    project = parent.split("/", 1)[1]
    current = store.org_policies.get(f"{parent}/policies/constraints/{constraint}")
    currently = bool(current) and bool((((current.get("spec") or {}).get("rules") or [{}])[0]).get("enforce", True))
    evaluated, viol, effect = _existing(store, constraint, project) if enforce else (_existing(store, constraint, project)[0], [], "Removing enforcement makes new resources unconstrained.")
    sim_id = "sim-%d" % (len(store.org_policy_simulations) + 1)
    report = {"name": f"{parent}/simulations/{sim_id}", "constraint": f"constraints/{constraint}", "enforce": enforce,
              "currentlyEnforced": currently, "createTime": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
              "resourcesEvaluated": evaluated, "violations": viol, "violationCount": len(viol),
              "state": "SUCCEEDED", "effectOnNewResources": effect,
              "summary": ("No change" if enforce == currently else "Enforcing" if enforce else "Removing") + f": {len(viol)} existing resource(s) non-compliant"}
    store.org_policy_simulations[report["name"]] = report
    return _json(200, report)


def _list_org_simulations(store, parent) -> RmResponse:
    items = sorted((v for k, v in store.org_policy_simulations.items() if k.startswith(parent + "/")), key=lambda r: r["createTime"], reverse=True)
    return _json(200, {"simulations": items})


# ── org policies ──────────────────────────────────────────────────────────────
def _create_org_policy(store, parent, policy_id, body) -> RmResponse:
    if not policy_id:
        return _err(400, "policyId is required.", "INVALID_ARGUMENT")
    name = f"{parent}/policies/{policy_id}"
    if name in store.org_policies:
        return _err(409, f"Policy {name} already exists.", "ALREADY_EXISTS")
    pol = {
        "name": name,
        "spec": body.get("spec") or {"rules": [{"enforce": True}]},
        "etag": base64.b64encode(uuid.uuid4().bytes[:8]).decode(),
    }
    store.org_policies[name] = pol
    return _json(200, dict(pol))


def _list_org_policies(store, parent) -> RmResponse:
    prefix = f"{parent}/policies/"
    out = [dict(p) for n, p in sorted(store.org_policies.items()) if n.startswith(prefix)]
    return _json(200, {"policies": out})


def _get_org_policy(store, name) -> RmResponse:
    pol = store.org_policies.get(name)
    if pol is None:
        return _err(404, f"Policy {name} not found.", "NOT_FOUND")
    return _json(200, dict(pol))


def _delete_org_policy(store, name) -> RmResponse:
    if name not in store.org_policies:
        return _err(404, f"Policy {name} not found.", "NOT_FOUND")
    del store.org_policies[name]
    return _json(200, {})


# ── Cloud Identity Groups (org-scoped; console "Groups" page) ────────────────
def _group_id() -> str:
    return "groups/" + str(int(hashlib.sha1(uuid.uuid4().bytes).hexdigest(), 16) % (10 ** 12))


def _create_group(store, body) -> RmResponse:
    key = (body.get("groupKey") or {}).get("id", "").strip()
    if not key or "@" not in key:
        return _err(400, "groupKey.id must be a valid group email.", "INVALID_ARGUMENT")
    for g in store.groups.values():
        if g["groupKey"]["id"] == key:
            return _err(409, f"Group {key} already exists.", "ALREADY_EXISTS")
    name = _group_id()
    get_or_create_default_org(store)
    g = {
        "name": name,
        "groupKey": {"id": key},
        "parent": body.get("parent") or f"organizations/{_DEFAULT_ORG_ID}",
        "displayName": body.get("displayName", key.split("@")[0]),
        "description": body.get("description", ""),
        "createTime": "2026-01-01T00:00:00Z",
        "updateTime": "2026-01-01T00:00:00Z",
        "labels": body.get("labels") or {"cloudidentity.googleapis.com/groups.discussion_forum": ""},
    }
    store.groups[name] = g
    return _json(200, dict(g))


def _list_groups(store, parent) -> RmResponse:
    out = [dict(g) for n, g in sorted(store.groups.items()) if not parent or g["parent"] == parent]
    return _json(200, {"groups": out})


def _get_group(store, name) -> RmResponse:
    g = store.groups.get(name)
    if g is None:
        return _err(404, f"Group {name} not found.", "NOT_FOUND")
    return _json(200, dict(g))


def _delete_group(store, name) -> RmResponse:
    if name not in store.groups:
        return _err(404, f"Group {name} not found.", "NOT_FOUND")
    del store.groups[name]
    for mname in [m for m in store.group_memberships if m.startswith(name + "/memberships/")]:
        del store.group_memberships[mname]
    return _json(200, {})


def _create_membership(store, group_name, body) -> RmResponse:
    if group_name not in store.groups:
        return _err(404, f"Group {group_name} not found.", "NOT_FOUND")
    key = (body.get("preferredMemberKey") or {}).get("id", "").strip()
    if not key:
        return _err(400, "preferredMemberKey.id is required.", "INVALID_ARGUMENT")
    for n, m in store.group_memberships.items():
        if n.startswith(group_name + "/memberships/") and m["preferredMemberKey"]["id"] == key:
            return _err(409, f"{key} is already a member of {group_name}.", "ALREADY_EXISTS")
    mid = str(int(hashlib.sha1(uuid.uuid4().bytes).hexdigest(), 16) % (10 ** 12))
    name = f"{group_name}/memberships/{mid}"
    m = {
        "name": name,
        "preferredMemberKey": {"id": key},
        "roles": body.get("roles") or [{"name": "MEMBER"}],
        "createTime": "2026-01-01T00:00:00Z",
    }
    store.group_memberships[name] = m
    return _json(200, dict(m))


def _list_memberships(store, group_name) -> RmResponse:
    prefix = group_name + "/memberships/"
    out = [dict(m) for n, m in sorted(store.group_memberships.items()) if n.startswith(prefix)]
    return _json(200, {"memberships": out})


def _delete_membership(store, name) -> RmResponse:
    if name not in store.group_memberships:
        return _err(404, f"Membership {name} not found.", "NOT_FOUND")
    del store.group_memberships[name]
    return _json(200, {})


# ── Workforce Identity Federation pools (org-scoped) ─────────────────────────
def _create_workforce_pool(store, pool_id, body) -> RmResponse:
    if not pool_id:
        return _err(400, "workforcePoolId is required.", "INVALID_ARGUMENT")
    name = f"locations/global/workforcePools/{pool_id}"
    if name in store.workforce_pools:
        return _err(409, f"Workforce pool {pool_id} already exists.", "ALREADY_EXISTS")
    get_or_create_default_org(store)
    wp = {
        "name": name,
        "parent": body.get("parent") or f"organizations/{_DEFAULT_ORG_ID}",
        "displayName": body.get("displayName", pool_id),
        "description": body.get("description", ""),
        "state": "ACTIVE",
        "disabled": False,
        "sessionDuration": body.get("sessionDuration", "3600s"),
    }
    store.workforce_pools[name] = wp
    return _json(200, dict(wp))


def _list_workforce_pools(store, parent) -> RmResponse:
    out = [dict(wp) for n, wp in sorted(store.workforce_pools.items()) if not parent or wp["parent"] == parent]
    return _json(200, {"workforcePools": out})


def _get_workforce_pool(store, name) -> RmResponse:
    wp = store.workforce_pools.get(name)
    if wp is None:
        return _err(404, f"Workforce pool {name} not found.", "NOT_FOUND")
    return _json(200, dict(wp))


def _delete_workforce_pool(store, name) -> RmResponse:
    if name not in store.workforce_pools:
        return _err(404, f"Workforce pool {name} not found.", "NOT_FOUND")
    del store.workforce_pools[name]
    for pn in [n for n in store.workforce_providers if n.startswith(name + "/providers/")]:
        del store.workforce_providers[pn]
    return _json(200, {})


# ── Principal Access Boundary policies + bindings (org-scoped, ENFORCED) ────
# A PAB binding ties a principal to a policy whose rules enumerate the ONLY
# resources that principal may be granted access to; core/gcp_iam_core.py's
# testIamPermissions consults store.pab_policies/pab_bindings (via the rm_store it
# already receives) on every call, so this narrows real access decisions — it is
# not stored-but-unevaluated config.
def _create_pab_policy(store, parent, policy_id, body) -> RmResponse:
    if not policy_id:
        return _err(400, "principalAccessBoundaryPolicyId is required.", "INVALID_ARGUMENT")
    name = f"{parent}/locations/global/principalAccessBoundaryPolicies/{policy_id}"
    if name in store.pab_policies:
        return _err(409, f"Policy {policy_id} already exists.", "ALREADY_EXISTS")
    pol = {
        "name": name,
        "displayName": body.get("displayName", policy_id),
        "details": body.get("details") or {"rules": []},
        "etag": base64.b64encode(uuid.uuid4().bytes[:8]).decode(),
        "createTime": "2026-01-01T00:00:00Z",
    }
    store.pab_policies[name] = pol
    return _json(200, dict(pol))


def _list_pab_policies(store, parent) -> RmResponse:
    prefix = f"{parent}/locations/global/principalAccessBoundaryPolicies/"
    out = [dict(p) for n, p in sorted(store.pab_policies.items()) if n.startswith(prefix)]
    return _json(200, {"principalAccessBoundaryPolicies": out})


def _get_pab_policy(store, name) -> RmResponse:
    pol = store.pab_policies.get(name)
    if pol is None:
        return _err(404, f"Policy {name} not found.", "NOT_FOUND")
    return _json(200, dict(pol))


def _delete_pab_policy(store, name) -> RmResponse:
    if name not in store.pab_policies:
        return _err(404, f"Policy {name} not found.", "NOT_FOUND")
    del store.pab_policies[name]
    for bname in [b for b, bind in store.pab_bindings.items() if bind.get("policy") == name]:
        del store.pab_bindings[bname]
    return _json(200, {})


def _create_pab_binding(store, parent, binding_id, body) -> RmResponse:
    if not binding_id:
        return _err(400, "policyBindingId is required.", "INVALID_ARGUMENT")
    policy = str(body.get("policy", "")).strip()
    if policy not in store.pab_policies:
        return _err(400, f"policy {policy} does not exist.", "INVALID_ARGUMENT")
    target = body.get("target") or {}
    if not target.get("principal"):
        return _err(400, "target.principal is required.", "INVALID_ARGUMENT")
    name = f"{parent}/locations/global/policyBindings/{binding_id}"
    if name in store.pab_bindings:
        return _err(409, f"Policy binding {binding_id} already exists.", "ALREADY_EXISTS")
    b = {
        "name": name,
        "policy": policy,
        "policyKind": "PRINCIPAL_ACCESS_BOUNDARY",
        "target": target,
        "createTime": "2026-01-01T00:00:00Z",
    }
    store.pab_bindings[name] = b
    return _json(200, dict(b))


def _list_pab_bindings(store, parent) -> RmResponse:
    prefix = f"{parent}/locations/global/policyBindings/"
    out = [dict(b) for n, b in sorted(store.pab_bindings.items()) if n.startswith(prefix)]
    return _json(200, {"policyBindings": out})


def _delete_pab_binding(store, name) -> RmResponse:
    if name not in store.pab_bindings:
        return _err(404, f"Policy binding {name} not found.", "NOT_FOUND")
    del store.pab_bindings[name]
    return _json(200, {})


# ── dispatch ────────────────────────────────────────────────────────────────
def dispatch(store: ResourceManagerStore, method: str, path: str,
             query: dict | None = None, headers: dict | None = None,
             body: bytes = b"") -> RmResponse:
    query = query or {}
    method = method.upper()

    def _body() -> dict:
        if not body:
            return {}
        try:
            return json.loads(body.decode("utf-8"))
        except Exception:
            return {}

    p = path.split("?", 1)[0]
    for pre in ("/v1", "/v2", "/v3"):
        if p.startswith(pre + "/") or p == pre:
            p = p[len(pre):]
            break
    p = p.strip("/")
    segs = [unquote(s) for s in p.split("/") if s != ""]

    # ---- tag keys: tagKeys[/{id}] ----
    if segs and segs[0] == "tagKeys":
        if len(segs) == 1:
            if method == "POST":
                return _create_tag_key(store, _body())
            if method == "GET":
                return _list_tag_keys(store, str(query.get("parent", "")).strip())
            return _err(400, f"Unsupported method {method} on tagKeys", "INVALID_ARGUMENT")
        name = f"tagKeys/{segs[1]}"
        if method == "GET":
            return _get_tag_key(store, name)
        if method == "DELETE":
            return _delete_tag_key(store, name)
        return _err(400, f"Unsupported method {method} on tagKey", "INVALID_ARGUMENT")

    # ---- tag values: tagValues[/{id}] ----
    if segs and segs[0] == "tagValues":
        if len(segs) == 1:
            if method == "POST":
                return _create_tag_value(store, _body())
            if method == "GET":
                return _list_tag_values(store, str(query.get("parent", "")).strip())
            return _err(400, f"Unsupported method {method} on tagValues", "INVALID_ARGUMENT")
        name = f"tagValues/{segs[1]}"
        if method == "GET":
            return _get_tag_value(store, name)
        if method == "DELETE":
            return _delete_tag_value(store, name)
        return _err(400, f"Unsupported method {method} on tagValue", "INVALID_ARGUMENT")

    # ---- tag bindings: tagBindings[/{id}] ----
    if segs and segs[0] == "tagBindings":
        if len(segs) == 1:
            if method == "POST":
                return _create_tag_binding(store, _body())
            if method == "GET":
                return _list_tag_bindings(store, str(query.get("parent", "")).strip())
            return _err(400, f"Unsupported method {method} on tagBindings", "INVALID_ARGUMENT")
        name = f"tagBindings/{segs[1]}"
        if method == "DELETE":
            return _delete_tag_binding(store, name)
        return _err(400, f"Unsupported method {method} on tagBinding", "INVALID_ARGUMENT")

    # ---- essential contacts: projects/{p}/contacts[/{id}] ----
    if len(segs) >= 3 and segs[0] == "projects" and segs[2] == "contacts":
        project = segs[1]
        if len(segs) == 3:
            if method == "POST":
                return _create_contact(store, project, _body())
            if method == "GET":
                return _list_contacts(store, project)
            return _err(400, f"Unsupported method {method} on contacts", "INVALID_ARGUMENT")
        name = f"projects/{project}/contacts/{segs[3]}"
        if method == "DELETE":
            return _delete_contact(store, name)
        return _err(400, f"Unsupported method {method} on contact", "INVALID_ARGUMENT")

    # ---- Org Policy v2 on every hierarchy level: {organizations|folders|projects}/{id}/{constraints|policies[/{constraint}][:getEffectivePolicy]} ----
    if len(segs) >= 3 and segs[0] in ("organizations", "folders", "projects") and (
            segs[2] in ("constraints", "customConstraints")
            or (segs[2] == "policies" and (segs[0] != "projects" or method == "PATCH" or ":" in "/".join(segs[3:])
                                      or (method == "POST" and len(segs) == 3 and not query.get("policyId") and isinstance(_body(), dict) and _body().get("name"))))):
        r = _orgpolicy(store, method, segs, query, _body())
        if r is not None:
            return r
    # ---- org policies: projects/{p}/policies[/{constraint}] ----
    if len(segs) == 3 and segs[0] == "projects" and segs[2] == "policies:evaluateRequest" and method == "POST":
        # Vyomi extension: what the project's policies (enforced + dry-run + custom constraints + tag conditions) do to one API request
        from core import gcp_orgpolicy_core as _op
        b = _body()
        r = _op.evaluate_request(store, str(b.get("method") or "POST"), str(b.get("path") or ""), b.get("query") or {}, b.get("body") or {}, b.get("headers") or {},
                                 {"default_project": segs[1], "svc": "gcp-gcs" if str(b.get("path") or "").startswith(("/storage/", "/upload/storage/")) else ""})
        dump = lambda vs: [{"constraint": v.constraint, "policyType": v.kind, "checkedValue": v.checked, "message": v.message()} for v in vs]
        return _json(200, {"allowed": not r.enforced, "decision": "DENY" if r.enforced else "ALLOW", "violations": dump(r.enforced), "dryRunViolations": dump(r.dry),
                           "resourceType": r.resource_type or "", "project": r.project or segs[1]})
    if len(segs) == 3 and segs[0] == "projects" and segs[2] in ("policies:simulate", "simulations"):
        parent = f"projects/{segs[1]}"
        if segs[2] == "simulations" and method == "GET":
            return _list_org_simulations(store, parent)
        if segs[2] == "policies:simulate" and method == "POST":
            return _simulate_org_policy(store, parent, _body())
        return _err(400, f"Unsupported method {method} on {segs[2]}", "INVALID_ARGUMENT")
    if len(segs) >= 3 and segs[0] == "projects" and segs[2] == "policies":
        parent = f"projects/{segs[1]}"
        if len(segs) == 3:
            if method == "POST":
                return _create_org_policy(store, parent, str(query.get("policyId", "")).strip(), _body())
            if method == "GET":
                return _list_org_policies(store, parent)
            return _err(400, f"Unsupported method {method} on policies", "INVALID_ARGUMENT")
        # The constraint id itself may carry a slash (predefined constraints are named
        # "constraints/iam.xxx"), so the policy name is everything after ".../policies/".
        name = f"{parent}/policies/{'/'.join(segs[3:])}"
        if method == "GET":
            return _get_org_policy(store, name)
        if method == "DELETE":
            return _delete_org_policy(store, name)
        return _err(400, f"Unsupported method {method} on policy", "INVALID_ARGUMENT")

    # ---- organizations: organizations[/{id}|:search] ----
    if segs == ["organizations:search"] and method == "GET":
        return _search_organizations(store)
    if segs and segs[0] == "organizations":
        if len(segs) == 1 and method == "GET":
            return _search_organizations(store)
        if len(segs) >= 2 and ":" in segs[1]:
            org_id, verb = segs[1].split(":", 1)
            if verb == "search" and method == "GET":
                return _search_organizations(store)
            return _err(400, f"Unsupported organizations verb '{verb}'", "INVALID_ARGUMENT")
        if len(segs) == 2:
            if method == "GET":
                return _get_organization(store, f"organizations/{segs[1]}")
            return _err(400, f"Unsupported method {method} on organization", "INVALID_ARGUMENT")
        org_name = f"organizations/{segs[1]}"
        # ---- Principal Access Boundary: organizations/{org}/locations/global/{principalAccessBoundaryPolicies|policyBindings}[/{id}] ----
        if len(segs) >= 5 and segs[2] == "locations" and segs[3] == "global" and segs[4] == "principalAccessBoundaryPolicies":
            if len(segs) == 5:
                if method == "POST":
                    return _create_pab_policy(store, org_name, str(query.get("principalAccessBoundaryPolicyId", "")).strip(), _body())
                if method == "GET":
                    return _list_pab_policies(store, org_name)
                return _err(400, f"Unsupported method {method} on principalAccessBoundaryPolicies", "INVALID_ARGUMENT")
            name = f"{org_name}/locations/global/principalAccessBoundaryPolicies/{segs[5]}"
            if method == "GET":
                return _get_pab_policy(store, name)
            if method == "DELETE":
                return _delete_pab_policy(store, name)
            return _err(400, f"Unsupported method {method} on principalAccessBoundaryPolicy", "INVALID_ARGUMENT")
        if len(segs) >= 5 and segs[2] == "locations" and segs[3] == "global" and segs[4] == "policyBindings":
            if len(segs) == 5:
                if method == "POST":
                    return _create_pab_binding(store, org_name, str(query.get("policyBindingId", "")).strip(), _body())
                if method == "GET":
                    return _list_pab_bindings(store, org_name)
                return _err(400, f"Unsupported method {method} on policyBindings", "INVALID_ARGUMENT")
            name = f"{org_name}/locations/global/policyBindings/{segs[5]}"
            if method == "DELETE":
                return _delete_pab_binding(store, name)
            return _err(400, f"Unsupported method {method} on policyBinding", "INVALID_ARGUMENT")
        return _err(404, f"Unknown path: {path}", "NOT_FOUND")

    # ---- Cloud Identity groups: groups[/{id}[/memberships[/{id}]]] ----
    if segs and segs[0] == "groups":
        if len(segs) == 1:
            if method == "POST":
                return _create_group(store, _body())
            if method == "GET":
                return _list_groups(store, str(query.get("parent", "")).strip())
            return _err(400, f"Unsupported method {method} on groups", "INVALID_ARGUMENT")
        group_name = f"groups/{segs[1]}"
        if len(segs) == 2:
            if method == "GET":
                return _get_group(store, group_name)
            if method == "DELETE":
                return _delete_group(store, group_name)
            return _err(400, f"Unsupported method {method} on group", "INVALID_ARGUMENT")
        if len(segs) >= 3 and segs[2] == "memberships":
            if len(segs) == 3:
                if method == "POST":
                    return _create_membership(store, group_name, _body())
                if method == "GET":
                    return _list_memberships(store, group_name)
                return _err(400, f"Unsupported method {method} on memberships", "INVALID_ARGUMENT")
            if method == "DELETE":
                return _delete_membership(store, f"{group_name}/memberships/{segs[3]}")
            return _err(400, f"Unsupported method {method} on membership", "INVALID_ARGUMENT")
        return _err(404, f"Unknown path: {path}", "NOT_FOUND")

    # ---- Workforce Identity Federation pools: locations/global/workforcePools[/{id}] ----
    if len(segs) >= 3 and segs[0] == "locations" and segs[1] == "global" and segs[2] == "workforcePools":
        if len(segs) == 3:
            if method == "POST":
                return _create_workforce_pool(store, str(query.get("workforcePoolId", "")).strip(), _body())
            if method == "GET":
                return _list_workforce_pools(store, str(query.get("parent", "")).strip())
            return _err(400, f"Unsupported method {method} on workforcePools", "INVALID_ARGUMENT")
        name = f"locations/global/workforcePools/{segs[3]}"
        if len(segs) >= 5 and segs[4] == "providers":
            if name not in store.workforce_pools:
                return _err(404, f"Workforce pool {name} not found.", "NOT_FOUND")
            st, out = wif.dispatch_providers(store.workforce_providers, name, segs[5:], method, query, _body())
            return _err(st, out[1], out[0]) if isinstance(out, tuple) else _json(st, out)
        if method == "GET":
            return _get_workforce_pool(store, name)
        if method == "DELETE":
            return _delete_workforce_pool(store, name)
        return _err(400, f"Unsupported method {method} on workforcePool", "INVALID_ARGUMENT")

    # ---- folders: folders[/{id}[:move|:undelete]], folders:search ----
    if segs and (segs[0] == "folders" or segs[0].startswith("folders:")):
        if segs[0] == "folders:search" and method == "GET":
            return _search_folders(store, query)
        if segs == ["folders"]:
            if method == "POST":
                return _create_folder(store, _body())
            if method == "GET":
                return _list_folders(store, query)
            return _err(400, f"Unsupported method {method} on folders", "INVALID_ARGUMENT")
        if len(segs) == 2 and segs[0] == "folders":
            fid, _, verb = segs[1].partition(":")
            name = f"folders/{fid}"
            if verb == "move" and method == "POST":
                return _move_folder(store, name, _body())
            if verb == "undelete" and method == "POST":
                return _undelete_folder(store, name)
            if not verb:
                if method == "GET":
                    return _get_folder(store, name)
                if method == "PATCH":
                    return _patch_folder(store, name, _body(), query)
                if method == "DELETE":
                    return _delete_folder(store, name)
        return _err(404, f"Unknown folders path: {path}", "NOT_FOUND")

    # ---- project verbs: projects/{id}:move, projects/{id}:getAncestry ----
    if len(segs) == 2 and segs[0] == "projects" and ":" in segs[1]:
        pid, verb = segs[1].split(":", 1)
        if verb == "move" and method == "POST":
            return _move_project(store, pid, _body())
        if verb == "getAncestry" and method == "POST":
            return _resolve_ancestry(store, pid)
        return _err(400, f"Unsupported project verb '{verb}'", "INVALID_ARGUMENT")

    # ---- projects collection: POST creates, GET "projects:search" lists ----
    if segs == ["projects"] and method == "POST":
        return _create_project(store, _body())
    if len(segs) == 1 and segs[0].startswith("projects:"):
        verb = segs[0].split(":", 1)[1]
        if verb == "search" and method == "GET":
            return _search_projects(store, str(query.get("query", "")).strip())
        return _err(400, f"Unsupported projects verb '{verb}'", "INVALID_ARGUMENT")

    # ---- project: projects/{id} ----
    if len(segs) == 2 and segs[0] == "projects":
        project_id = segs[1]
        if method == "GET":
            return _get_project(store, project_id)
        if method == "PATCH":
            return _patch_project(store, project_id, _body())
        if method == "DELETE":
            return _delete_project(store, project_id)
        return _err(400, f"Unsupported method {method} on project", "INVALID_ARGUMENT")

    return _err(404, f"Unknown path: {path}", "NOT_FOUND")


# ── Org Policy v2 additions (constraints catalog, effective policy, PATCH, dry-run spec) over every hierarchy level ──
def _orgpolicy(store, method, segs, query, body):
    from core import gcp_orgpolicy_core as op
    parent = f"{segs[0]}/{segs[1]}"
    if segs[0] == "folders" and parent not in store.folders:
        return _err(404, f"Folder {parent} not found.", "NOT_FOUND")
    if segs[0] == "organizations":
        get_or_create_default_org(store)
        if parent not in store.organizations:
            return _err(404, f"Organization {parent} not found.", "NOT_FOUND")
    if segs[2] == "customConstraints":
        return _custom_constraints(store, method, segs, query, body, op)
    if segs[2] == "constraints":
        if method != "GET" or len(segs) != 3:
            return _err(400, f"Unsupported method {method} on constraints", "INVALID_ARGUMENT")
        return _json(200, {"constraints": op.list_constraints(parent)})
    last = "/".join(segs[3:])
    verb = ""
    if ":" in last:
        last, verb = last.rsplit(":", 1)
    if verb == "getEffectivePolicy" and method == "GET":
        if op.get_constraint(last, store) is None:
            return _err(404, f"Constraint constraints/{op.cid(last)} not found.", "NOT_FOUND")
        return _json(200, op.effective_policy_doc(store, parent, last))
    if verb == "check" and method == "POST":           # Vyomi extension: what this policy does to one value (real spec vs dry run)
        return _json(200, op.check(store, parent, last, body.get("value")))
    if segs[2] != "policies" or verb:
        return None
    if len(segs) == 3:
        if method == "GET":
            return _list_org_policies(store, parent)
        if method == "POST":
            pid = str(query.get("policyId", "")).strip() or op.cid((body.get("name") or "").rsplit("/policies/", 1)[-1])
            return _create_orgpolicy_v2(store, parent, pid, body, op)
        return _err(400, f"Unsupported method {method} on policies", "INVALID_ARGUMENT")
    name = f"{parent}/policies/{last}"
    key = next((k for k in (name, f"{parent}/policies/constraints/{op.cid(last)}") if k in store.org_policies), name)
    if method == "GET":
        return _get_org_policy(store, key)
    if method == "DELETE":
        return _delete_org_policy(store, key)
    if method == "PATCH":
        if key not in store.org_policies:
            return _err(404, f"Policy {key} not found.", "NOT_FOUND")
        pol = store.org_policies[key]
        for f in ("spec", "dryRunSpec"):
            if f in body:
                if body[f] is None:
                    pol.pop(f, None)
                else:
                    pol[f] = _spec_checked(body[f])
        pol["etag"] = base64.b64encode(uuid.uuid4().bytes[:8]).decode()
        return _json(200, dict(pol))
    return _err(400, f"Unsupported method {method} on policy", "INVALID_ARGUMENT")


def _custom_constraints(store, method, segs, query, body, op):
    """organizations/{id}/customConstraints[/{custom.X}] : create (POST, body is the CustomConstraint), get, list, patch, delete."""
    if segs[0] != "organizations":
        return _err(400, "Custom constraints are defined on an organization.", "INVALID_ARGUMENT")
    parent = f"{segs[0]}/{segs[1]}"
    cc = getattr(store, "custom_constraints", None)
    if cc is None:
        cc = store.custom_constraints = {}
    if len(segs) == 3:
        if method == "GET":
            return _json(200, {"customConstraints": [dict(v) for k, v in sorted(cc.items()) if k.startswith(parent + "/")]})
        if method == "POST":
            c, why = op.validate_custom_constraint(store, parent, body)
            if c is None:
                return _err(400, why, "INVALID_ARGUMENT")
            if c["name"] in cc:
                return _err(409, f"CustomConstraint {c['name']} already exists.", "ALREADY_EXISTS")
            c["updateTime"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000000Z")
            cc[c["name"]] = c
            return _json(200, dict(c))
        return _err(400, f"Unsupported method {method} on customConstraints", "INVALID_ARGUMENT")
    name = f"{parent}/customConstraints/{segs[3]}"
    cur = cc.get(name)
    if cur is None:
        return _err(404, f"CustomConstraint {name} not found.", "NOT_FOUND")
    if method == "GET":
        return _json(200, dict(cur))
    if method == "DELETE":
        if any(name.rsplit("/", 1)[-1] == p.rsplit("/policies/", 1)[-1].replace("constraints/", "") for p in store.org_policies):
            return _err(400, f"CustomConstraint {name} is referenced by an org policy; delete the policy first.", "FAILED_PRECONDITION")
        del cc[name]
        return _json(200, {})
    if method == "PATCH":
        merged = dict(cur, **{k: v for k, v in body.items() if k in ("resourceTypes", "methodTypes", "condition", "actionType", "displayName", "description")})
        c, why = op.validate_custom_constraint(store, parent, dict(merged, name=name))
        if c is None:
            return _err(400, why, "INVALID_ARGUMENT")
        c["updateTime"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000000Z")
        cc[name] = c
        return _json(200, dict(c))
    return _err(400, f"Unsupported method {method} on customConstraint", "INVALID_ARGUMENT")


def _spec_checked(spec):
    spec = dict(spec or {})
    spec["updateTime"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000000Z")
    return spec


def _create_orgpolicy_v2(store, parent, policy_id, body, op):
    if not policy_id:
        return _err(400, "policyId is required.", "INVALID_ARGUMENT")
    if op.get_constraint(policy_id, store) is None:
        return _err(400, f"Constraint constraints/{op.cid(policy_id)} does not exist.", "INVALID_ARGUMENT")
    name = f"{parent}/policies/{policy_id}"
    if name in store.org_policies or f"{parent}/policies/constraints/{op.cid(policy_id)}" in store.org_policies:
        return _err(409, f"Policy {name} already exists.", "ALREADY_EXISTS")
    c = op.get_constraint(policy_id, store)
    for f in ("spec", "dryRunSpec"):
        for rule in ((body.get(f) or {}).get("rules") or []):
            has_bool = "enforce" in rule
            if has_bool != ("booleanConstraint" in c):
                return _err(400, f"Rule shape does not match the {'boolean' if 'booleanConstraint' in c else 'list'} constraint {c['name']}.", "INVALID_ARGUMENT")
    pol = {"name": name, "etag": base64.b64encode(uuid.uuid4().bytes[:8]).decode()}
    if body.get("spec") or not body.get("dryRunSpec"):
        pol["spec"] = _spec_checked(body.get("spec") or {"rules": [{"enforce": True}] if "booleanConstraint" in c else []})
    if body.get("dryRunSpec"):
        pol["dryRunSpec"] = _spec_checked(body["dryRunSpec"])
    store.org_policies[name] = pol
    return _json(200, dict(pol))
