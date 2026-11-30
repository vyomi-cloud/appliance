# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""Azure data-protection backups beyond VMs/files: AKS, Azure Blobs, Azure Disks and Resource Guards (Microsoft.DataProtection), Cosmos DB restore, App Service backups and
deleted storage account restore (Nano / dev_server / unified-ingress core, substrate-free; state in the flat ARM state map,
artifacts in the simulator's Blob store).

* ``Microsoft.DataProtection/backupVaults/{v}`` (+ ``backupPolicies``, ``backupInstances``, ``backupJobs``) for AKS clusters
  (datasourceType ``Microsoft.ContainerService/managedClusters``). A backup instance needs the cluster to exist in the vault's
  region, the backup extension (``microsoft.dataprotection.kubernetes``) installed on it, a policy whose schedule is one of the
  intervals AKS backup supports (4/6/8/12/24 h) with a ``Default`` retention rule, existing included namespaces and no namespace
  in both include and exclude. A backup takes a REAL snapshot of the cluster's Kubernetes object store
  (core/azure_aks_k8s_core.py: namespaces + every stored object, filtered by namespace / kind / label selector, Events never
  captured) written as a JSON artifact into the Blob store (account ``vyomidpbackup``); ``restore`` re-applies those objects into
  the same or another cluster with namespace mapping and ``Skip`` | ``Patch`` conflict policy.
* Azure Blobs (datasourceType ``Microsoft.Storage/storageAccounts/blobServices``): OPERATIONAL (continuous) policies (a Default
  retention rule on the OperationalStore, 1-360 days) and VAULTED policies (a Discrete backup rule on the VaultStore, daily/weekly,
  with VaultStore retention). A backup instance needs the account to exist in the vault's region (StorageV2 / BlockBlobStorage), the
  vault's system identity to hold ``Storage Account Backup Contributor`` on the account (``UserErrorMissingRequiredPermissions``
  otherwise), the operational prerequisites (blob soft delete, container soft delete, versioning, change feed, point-in-time
  restore) and, for vaulted, a non-empty ``containersList``. A vaulted backup captures every listed container (properties + every blob's
  bytes, content type, metadata, tier) as REAL objects in the Blob store (account ``vyomidpbackup``); restore (``validateForRestore`` /
  ``restore``) recreates them in the same or another account: whole recovery point, container-range (``RangeBasedItemLevelRestoreCriteria``)
  or container + prefix (``ItemPathBasedRestoreCriteria``). Operational protection keeps checkpoints (at configuration and on the
  scheduler tick) and restores in place to a point in time (``AzureBackupRecoveryTimeBasedRestoreRequest``): blobs in scope are
  reverted to the checkpoint and blobs created after it are removed.
* Azure Disks (``Microsoft.Compute/disks``): policy (snapshot schedule every 1/2/4/6/8/12/24 h, Default retention 1-450 days), instance
  (disk in the vault's region, not Ultra / Premium SSD v2, snapshot resource group required in the same subscription, Disk Backup
  Reader on the disk + Disk Snapshot Contributor on the snapshot RG for the vault identity), backup job whose recovery point is a REAL
  artifact of the disk's ARM record, and restore creating a NEW managed disk through ``azure_disks_core`` (Copy from the source disk
  while it exists, otherwise Empty with the captured size).
* Resource Guard (multi-user authorisation): ``Microsoft.DataProtection/resourceGuards`` CRUD + ``{operation}Requests/default`` reads,
  linked to a vault by ``backupResourceGuardProxies/DppResourceGuardProxy``. A linked vault refuses delete backup instance, stop /
  modify protection, modify or delete policy, disable soft delete and unlinking unless the request names the guard operation
  (``resourceGuardOperationRequests``).
* PostgreSQL datasources are rejected (no PostgreSQL server model to protect).
* Cosmos DB: ``locations/{loc}/restorableDatabaseAccounts`` (live continuous-backup accounts AND deleted accounts, with the
  oldest restorable time derived from the Continuous7Days/30Days tier), ``restorableSqlDatabases`` / ``restorableSqlContainers`` /
  ``restorableSqlResources`` (a real timeline of database/container create+delete events kept on the ARM state), and account PUT
  with ``createMode: Restore`` + ``restoreParameters`` recreating the databases and containers that existed at the timestamp in a
  NEW account.
* App Service: ``config/backup`` (needs a Standard+ plan and a reachable blob container SAS URL), ``backup`` (a real ``.zip``
  containing site config, app settings, connection strings, slots and function code written to the customer container),
  ``backups`` / ``listbackups`` / ``backups/{id}/restore`` into the same site, a deployment slot or another site, and
  ``discoverbackup`` for a blob zip.
* Deleted storage accounts: ``locations/{loc}/deletedAccounts`` list/get and the restore action (14-day window, name must be free).

NOT modelled (honest limits, blobs/disks/guard): disk blocks (the disk artifact is the ARM record, no ``Microsoft.Compute/snapshots``
resource is created in the snapshot RG); blob versions / soft-deleted blobs are not captured (current blobs only); capture is capped
at 64 MiB per recovery point; operational point-in-time resolution is the checkpoint interval, not every write; the guard check trusts the
named operation request (the ``x-ms-authorization-auxiliary`` header and the approver's PIM role do not reach this core); schedules
run on the ``core/schedule_core`` tick (offline loop; a closed Nano tab runs nothing).

NOT modelled (honest limits): AKS PersistentVolume ``snapshotVolumes`` records the volumes in the artifact but Vyomi PVs hold no
block bytes, so a restore re-creates PV/PVC objects, not disk contents; AKS schedules/retention
are validated and stored, backups run on demand (``backup`` action) and expired recovery points are removed lazily on listing;
Cosmos restores recreate account metadata (databases, containers, throughput, indexing); for Continuous-backup accounts the
documents are replayed too, up to the restore instant, from the per-container change log kept by azure_cosmos_core (Periodic
accounts keep no log and are not restorable sources); the App Service archive holds configuration and
function code, not a file-system image or databases (Vyomi sites have no content share); deleted storage accounts come back with
their configuration and the containers still present in the Blob store.
"""
from __future__ import annotations

import datetime
import io
import json
import re
import uuid
import zipfile

DP = "Microsoft.DataProtection"
VAULT_T = "microsoft.dataprotection/backupvaults"
ART_ACCOUNT = "vyomidpbackup"
AKS_T = "microsoft.containerservice/managedclusters"
AKS_DS = "Microsoft.ContainerService/managedClusters"
EXT_TYPE = "microsoft.dataprotection.kubernetes"
COSMOS_T = "microsoft.documentdb/databaseaccounts"
SITE_T = "microsoft.web/sites"
STORAGE_T = "microsoft.storage/storageaccounts"
BLOB_CONTAINER_T = "microsoft.storage/storageaccounts/blobservices/containers"
NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9\-]{1,49}$")
STORAGE_TYPES = ("LocallyRedundant", "GeoRedundant", "ZoneRedundant")
AKS_INTERVAL_HOURS = (4, 6, 8, 12, 24)
SKIP_KINDS = ("Event",)
SYSTEM_NS = ("kube-system", "kube-public", "kube-node-lease")
BLOB_DS = "Microsoft.Storage/storageAccounts/blobServices"
DISK_DS = "Microsoft.Compute/disks"
DISK_T = "microsoft.compute/disks"
PG_DS_PREFIX = "microsoft.dbforpostgresql/"
SUPPORTED_DS = (AKS_DS, BLOB_DS, DISK_DS)
GUARD_T = "microsoft.dataprotection/resourceguards"
GUARD_PROXY = "DppResourceGuardProxy"
GUARD_OPS = {"deleteProtectedItem": "Microsoft.DataProtection/backupVaults/backupInstances/delete",
             "updateProtectedItem": "Microsoft.DataProtection/backupVaults/backupInstances/write",
             "updatePolicy": "Microsoft.DataProtection/backupVaults/backupPolicies/write",
             "disableSoftDelete": "Microsoft.DataProtection/backupVaults/securitySettings/softDelete/write",
             "deleteResourceGuardProxy": "Microsoft.DataProtection/backupVaults/backupResourceGuardProxies/delete"}
ROLE_BLOB = ("e5e2a7ff-d759-4cd2-bb51-3152d37e2eb1", "Storage Account Backup Contributor")
ROLE_DISK_READ = ("3e5e47e6-65f7-47ef-90b5-e5dd4d455f24", "Disk Backup Reader")
ROLE_SNAP = ("7efff54f-a5b4-42b5-a1c5-5411624893ce", "Disk Snapshot Contributor")
DISK_INTERVAL_HOURS = (1, 2, 4, 6, 8, 12, 24)
MAX_CAPTURE_BYTES = 64 * 1024 * 1024
BLOB = {"store": None}            # set by AzureArm before each dispatch (the substrate's AzureBlobStore)


class _LazyBlob:
    def __getattr__(self, name):
        try:
            from core import azure_blob_core as m
        except ImportError:
            import azure_blob_core as m           # type: ignore
        return getattr(m, name)


_blob = _LazyBlob()


def _k8s():
    try:
        from core import azure_aks_k8s_core as m
    except ImportError:
        import azure_aks_k8s_core as m            # type: ignore
    return m


def _real_backend(cluster):
    """The cluster's REAL Kubernetes backend (k3s, installed by the offline appliance via kube_state_core.CLUSTER_RUNTIME), or None for the
    stored-object cluster (Nano / default offline). Backups of a real cluster export through the KubeBackend seam, never the stored tree."""
    try:
        from core import kube_state_core as ks
    except ImportError:
        import kube_state_core as ks               # type: ignore
    rt = ks.CLUSTER_RUNTIME
    if rt is None or not rt.exists("azure", cluster["id"]):
        return None
    return ks.backend_for({}, "azure", cluster["id"], cluster, ks.BACKEND_FACTORY)


def _now(delta_days: float = 0, delta_s: float = 0):
    t = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=delta_days, seconds=delta_s)
    return t.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _parse_ts(s):
    if not isinstance(s, str):
        return None
    try:
        t = datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=datetime.timezone.utc)


def _err(status, code, msg):
    return {"status": status, "body": {"error": {"code": code, "message": msg}}}


def _ok(body, status=200):
    return {"status": status, "body": body}


def _view(rec):
    return {k: v for k, v in rec.items() if not k.startswith("_")}


def _kids(state, parent_id, kind):
    pre = parent_id.lower() + "/" + kind + "/"
    return [r for k, r in state.items() if isinstance(r, dict) and k.startswith(pre) and "/" not in k[len(pre):]]


def _rg_of(rid):
    p = [x for x in rid.split("/") if x]
    low = [x.lower() for x in p]
    return p[low.index("resourcegroups") + 1] if "resourcegroups" in low else None


# ── artifacts ────────────────────────────────────────────────────────────────────────────
def _art_put(container, path, data, ctype="application/json"):
    bs = BLOB["store"]
    if isinstance(data, (dict, list)):
        data = json.dumps(data).encode()
    if bs is None:
        return None
    key = f"{ART_ACCOUNT}/{container}"
    if not bs.container_exists(key):
        bs.create_container(key)
    r = _blob.dispatch(bs, "PUT", f"/{container}/{path}", {}, {"x-ms-blob-type": "BlockBlob", "content-type": ctype}, data, account=ART_ACCOUNT)
    return None if r.status >= 300 else {"container": container, "path": path, "account": ART_ACCOUNT}


def _art_get(art):
    bs = BLOB["store"]
    if not art or bs is None:
        return None
    r = _blob.dispatch(bs, "GET", f"/{art['container']}/{art['path']}", {}, {}, b"", account=art.get("account") or ART_ACCOUNT)
    return r.body if r.status == 200 else None


def _art_del(art):
    bs = BLOB["store"]
    if art and bs is not None:
        _blob.dispatch(bs, "DELETE", f"/{art['container']}/{art['path']}", {}, {}, b"", account=art.get("account") or ART_ACCOUNT)


# ═══════════════════════════ Microsoft.DataProtection (AKS) ═══════════════════════════════
def handles(namespace, chain=None):
    n = namespace.lower()
    if n == "microsoft.dataprotection":
        return True
    c = [x.lower() for x in (chain or [])]
    if n == "microsoft.documentdb" and len(c) >= 3 and c[0] == "locations" and c[2] == "restorabledatabaseaccounts":
        return True
    if n == "microsoft.storage" and len(c) >= 3 and c[0] == "locations" and c[2] == "deletedaccounts":
        return True
    return False


def dispatch(state, method, sub, rg, namespace, chain, payload, query, arm_put=None, arm_get=None):
    n = namespace.lower()
    if n == "microsoft.documentdb":
        return cosmos_locations(state, method, sub, chain, payload)
    if n == "microsoft.storage":
        return deleted_accounts(state, method, sub, chain, payload, arm_put)
    return _dp(state, method, sub, rg, chain, payload, query, arm_put)


def _dp(state, method, sub, rg, chain, payload, query, arm_put=None):
    if chain and chain[0].lower() == "resourceguards":
        return _guards(state, method, sub, rg, chain, payload)
    if not chain or chain[0].lower() != "backupvaults":
        return _err(404, "ResourceTypeNotSupported", "Unknown Microsoft.DataProtection resource type.")
    if len(chain) == 1:
        if method != "GET":
            return _err(405, "MethodNotAllowed", "Collection supports GET only.")
        return _ok({"value": [_view(r) for r in state.values() if isinstance(r, dict) and r.get("_type") == VAULT_T and r.get("_sub") == sub
                              and (rg is None or (r.get("_rg") or "").lower() == rg.lower())]})
    if rg is None:
        return _err(400, "InvalidRequest", "A backup vault path needs a resource group.")
    vid = f"/subscriptions/{sub}/resourceGroups/{rg}/providers/{DP}/backupVaults/{chain[1]}"
    vault = state.get(vid.lower())
    if len(chain) == 2:
        return _vault(state, method, sub, rg, chain[1], vid, vault, payload, query)
    if vault is None:
        return _err(404, "ResourceNotFound", f"The Resource '{DP}/backupVaults/{chain[1]}' under resource group '{rg}' was not found.")
    k = chain[2].lower()
    if k == "backuppolicies":
        return _policies(state, method, vault, chain[3:], payload, query)
    if k == "backupinstances":
        return _instances(state, method, sub, vault, chain[3:], payload, query, arm_put)
    if k == "backupresourceguardproxies":
        return _guard_proxies(state, method, vault, chain[3:], payload, query)
    if k == "validateforbackup" and method == "POST":
        return _validate_for_backup(state, sub, vault, payload)
    if k == "backupjobs":
        jobs = sorted(_kids(state, vault["id"], "backupjobs"), key=lambda j: j["properties"]["startTime"], reverse=True)
        if len(chain) == 3:
            return _ok({"value": [_view(j) for j in jobs]})
        j = state.get(f"{vault['id']}/backupJobs/{chain[3]}".lower())
        return _ok(_view(j)) if j else _err(404, "ResourceNotFound", f"The job '{chain[3]}' was not found.")
    return _err(404, "ResourceNotFound", f"Unknown backup vault operation '{'/'.join(chain[2:])}'.")


def _vault(state, method, sub, rg, name, vid, rec, payload, query=None):
    if method == "GET":
        return _ok(_view(rec)) if rec else _err(404, "ResourceNotFound", f"The Resource '{DP}/backupVaults/{name}' under resource group '{rg}' was not found.")
    if method == "DELETE":
        if rec is None:
            return _ok(None, 204)
        if _kids_deep(state, vid, "backupinstances"):
            return _err(409, "UserErrorVaultHasBackupInstances", f"The vault '{name}' cannot be deleted while it has backup instances; stop protection and delete them first.")
        for k in [k for k in state if k.startswith(vid.lower() + "/")]:
            state.pop(k, None)
        state.pop(vid.lower(), None)
        return _ok(None, 200)
    if method not in ("PUT", "PATCH"):
        return _err(405, "MethodNotAllowed", f"{method} is not supported on a backup vault.")
    p = (payload or {}).get("properties") or {}
    if rec is None:
        if method == "PATCH":
            return _err(404, "ResourceNotFound", f"The Resource '{DP}/backupVaults/{name}' under resource group '{rg}' was not found.")
        if not NAME_RE.match(name):
            return _err(400, "InvalidResourceName", "A backup vault name is 2-50 characters: letters, digits and hyphens, starting with a letter.")
        if not (payload or {}).get("location"):
            return _err(400, "LocationRequired", "The location property is required for a backup vault.")
    ss = p.get("storageSettings")
    if ss is not None:
        if not isinstance(ss, list) or not ss or any(s.get("datastoreType") != "VaultStore" or s.get("type") not in STORAGE_TYPES for s in ss):
            return _err(400, "UserErrorInvalidStorageSettings", f"storageSettings must be [{{datastoreType: VaultStore, type: one of {', '.join(STORAGE_TYPES)}}}].")
        if rec and rec["properties"].get("storageSettings") != ss and _kids_deep(state, vid, "backupinstances"):
            return _err(400, "UserErrorStorageRedundancyLocked", "Storage redundancy cannot change once a backup instance has been protected.")
    if rec is None:
        rec = {"id": vid, "name": name, "type": f"{DP}/backupVaults", "location": payload["location"], "tags": dict(payload.get("tags") or {}),
               "identity": _vault_identity(payload.get("identity")),
               "properties": {"provisioningState": "Succeeded", "storageSettings": ss or [{"datastoreType": "VaultStore", "type": "GeoRedundant"}],
                              "isVaultProtectedByResourceGuard": False, "securitySettings": {"softDeleteSettings": {"state": "On", "retentionDurationInDays": 14}}},
               "_type": VAULT_T, "_sub": sub, "_rg": rg, "_created": _now()}
        state[vid.lower()] = rec
        _seed_policies(state, rec)
        return _ok(_view(rec), 201)
    if ss is not None:
        rec["properties"]["storageSettings"] = ss
    sd = (p.get("securitySettings") or {}).get("softDeleteSettings")
    if sd:
        if sd.get("state") not in ("On", "Off", "AlwaysOn"):
            return _err(400, "UserErrorInvalidSoftDelete", "softDeleteSettings.state must be On, Off or AlwaysOn.")
        if rec["properties"]["securitySettings"]["softDeleteSettings"]["state"] == "AlwaysOn" and sd["state"] != "AlwaysOn":
            return _err(400, "UserErrorSoftDeleteAlwaysOn", "Soft delete is AlwaysOn and cannot be relaxed.")
        if sd["state"] == "Off" and rec["properties"]["securitySettings"]["softDeleteSettings"]["state"] != "Off":
            bad = _mua(state, rec, "disableSoftDelete", payload, query)
            if bad:
                return bad
        rec["properties"]["securitySettings"]["softDeleteSettings"].update(sd)
    if payload.get("tags") is not None:
        rec["tags"] = dict(payload["tags"])
    return _ok(_view(rec))


def _vault_identity(ident):
    ident = dict(ident or {"type": "SystemAssigned"})
    if "SystemAssigned" in str(ident.get("type")):
        ident.setdefault("principalId", str(uuid.uuid4()))
        ident.setdefault("tenantId", "00000000-0000-0000-0000-000000000000")
    return ident


def _kids_deep(state, vid, kind):
    return _kids(state, vid, kind)


def _iso_dur(d):
    m = re.fullmatch(r"P(\d+)([DWMY])", str(d or ""))
    return (int(m.group(1)), m.group(2)) if m else None


def _dur_days(d):
    n, u = _iso_dur(d)
    return n * {"D": 1, "W": 7, "M": 30, "Y": 365}[u]


def _seed_policies(state, vault):
    pol = default_aks_policy(vault)
    state[pol["id"].lower()] = pol


def default_aks_policy(vault):
    return {"id": f"{vault['id']}/backupPolicies/aks-default", "name": "aks-default", "type": f"{DP}/backupVaults/backupPolicies",
            "properties": {"objectType": "BackupPolicy", "datasourceTypes": [AKS_DS], "policyRules": [
                {"objectType": "AzureBackupRule", "name": "BackupDaily", "backupParameters": {"objectType": "AzureBackupParams", "backupType": "Incremental"},
                 "dataStore": {"dataStoreType": "OperationalStore", "objectType": "DataStoreInfoBase"},
                 "trigger": {"objectType": "ScheduleBasedTriggerContext", "schedule": {"repeatingTimeIntervals": ["R/2026-01-01T02:00:00+00:00/PT24H"]},
                             "taggingCriteria": [{"isDefault": True, "taggingPriority": 99, "tagInfo": {"tagName": "Default"}}]}},
                {"objectType": "AzureRetentionRule", "name": "Default", "isDefault": True,
                 "lifecycles": [{"deleteAfter": {"objectType": "AbsoluteDeleteOption", "duration": "P7D"},
                                 "sourceDataStore": {"dataStoreType": "OperationalStore", "objectType": "DataStoreInfoBase"}}]}]},
            "_kind": "policy"}


def _validate_policy(p):
    rules = p.get("policyRules")
    if p.get("objectType") != "BackupPolicy":
        return "properties.objectType must be 'BackupPolicy'."
    dts = p.get("datasourceTypes")
    if isinstance(dts, list) and any(str(d).lower().startswith(PG_DS_PREFIX) for d in dts):
        return _PG_MSG
    if dts == [BLOB_DS]:
        return _validate_blob_policy(p)
    if dts == [DISK_DS]:
        return _validate_disk_policy(p)
    if dts != [AKS_DS]:
        return f"datasourceTypes must be exactly one of {', '.join(SUPPORTED_DS)}."
    if not isinstance(rules, list) or not rules:
        return "policyRules must contain at least one AzureBackupRule and the Default AzureRetentionRule."
    names = [r.get("name") for r in rules]
    if len(set(names)) != len(names):
        return "policyRules names must be unique."
    ret = [r for r in rules if r.get("objectType") == "AzureRetentionRule"]
    bk = [r for r in rules if r.get("objectType") == "AzureBackupRule"]
    if not bk:
        return "A policy needs at least one AzureBackupRule."
    if not any(r.get("isDefault") and r.get("name") == "Default" for r in ret):
        return "A policy needs a retention rule named 'Default' with isDefault true."
    for r in ret:
        for lc in r.get("lifecycles") or []:
            d = (lc.get("deleteAfter") or {}).get("duration")
            if _iso_dur(d) is None:
                return f"Retention duration '{d}' is not a valid ISO-8601 duration (P7D, P4W, P3M, P1Y)."
            days = _dur_days(d)
            store = (lc.get("sourceDataStore") or {}).get("dataStoreType")
            if store == "OperationalStore" and not 1 <= days <= 360:
                return "Operational-tier retention must be between 1 and 360 days."
            if store not in ("OperationalStore", "VaultStore"):
                return "sourceDataStore.dataStoreType must be OperationalStore or VaultStore."
    for r in bk:
        if (r.get("backupParameters") or {}).get("backupType") not in ("Incremental", "Full"):
            return f"Backup rule '{r.get('name')}' needs backupParameters.backupType Incremental or Full."
        sched = ((r.get("trigger") or {}).get("schedule") or {}).get("repeatingTimeIntervals") or []
        if not sched:
            return f"Backup rule '{r.get('name')}' needs trigger.schedule.repeatingTimeIntervals."
        for iv in sched:
            m = re.fullmatch(r"R/(\d{4}-\d\d-\d\dT[\d:.]+(?:Z|[+-]\d\d:\d\d))/PT(\d+)H", iv) or re.fullmatch(r"R/(\d{4}-\d\d-\d\dT[\d:.]+(?:Z|[+-]\d\d:\d\d))/P(\d+)D", iv)
            if not m:
                return f"Schedule '{iv}' is not valid; use R/<start>/PT<n>H (hours) or R/<start>/P<n>D."
            n = int(m.group(2))
            ok = (n in AKS_INTERVAL_HOURS) if iv.endswith("H") else (n in (1, 7))
            if not ok:
                return f"AKS backup supports schedules every 4, 6, 8, 12 or 24 hours (or weekly, P7D); '{iv}' is not supported."
        for tc in (r.get("trigger") or {}).get("taggingCriteria") or []:
            if (tc.get("tagInfo") or {}).get("tagName") not in names + ["Default"]:
                return f"taggingCriteria tag '{(tc.get('tagInfo') or {}).get('tagName')}' has no matching retention rule."
    return None


def _policies(state, method, vault, rest, payload, query=None):
    base = f"{vault['id']}/backupPolicies"
    if not rest:
        return _ok({"value": [_view(r) for r in _kids(state, vault["id"], "backuppolicies")]}) if method == "GET" else _err(405, "MethodNotAllowed", "Collection supports GET only.")
    name = rest[0]
    key = f"{base}/{name}".lower()
    rec = state.get(key)
    if method == "GET":
        return _ok(_view(rec)) if rec else _err(404, "ResourceNotFound", f"The backup policy '{name}' was not found.")
    if method == "DELETE":
        if rec is None:
            return _ok(None, 204)
        users = [i["name"] for i in _kids(state, vault["id"], "backupinstances") if i["properties"]["policyInfo"]["policyId"].lower() == rec["id"].lower()]
        if users:
            return _err(409, "UserErrorPolicyInUse", f"The backup policy '{name}' is used by backup instance(s) {', '.join(users)} and cannot be deleted.")
        bad = _mua(state, vault, "updatePolicy", payload, query)
        if bad:
            return bad
        state.pop(key, None)
        return _ok(None, 200)
    if method != "PUT":
        return _err(405, "MethodNotAllowed", f"{method} is not supported on a backup policy.")
    p = (payload or {}).get("properties") or {}
    bad = _validate_policy(p)
    if bad:
        return _err(400, "UserErrorInvalidBackupPolicy", bad)
    if rec is not None:
        bad = _mua(state, vault, "updatePolicy", payload, query)
        if bad:
            return bad
        if rec["properties"].get("datasourceTypes") != p.get("datasourceTypes") and _kids(state, vault["id"], "backupinstances"):
            return _err(400, "UserErrorPolicyDatasourceImmutable", "The datasource type of an existing policy cannot change.")
    new = {"id": f"{base}/{name}", "name": name, "type": f"{DP}/backupVaults/backupPolicies", "properties": p, "_kind": "policy"}
    state[key] = new
    return _ok(_view(new), 200 if rec else 201)


def _ns_names(cluster):
    return [n.get("name") for n in (cluster.get("properties") or {}).get("namespaces") or []] or ["default", "kube-system"]


def _extension_ok(state, cluster):
    pre = cluster["id"].lower() + "/providers/microsoft.kubernetesconfiguration/extensions/"
    return any(k.startswith(pre) and str((r.get("properties") or {}).get("extensionType", "")).lower() == EXT_TYPE
               and (r.get("properties") or {}).get("provisioningState", "Succeeded") == "Succeeded" for k, r in state.items() if isinstance(r, dict))


def _params(p):
    lst = p.get("backupDatasourceParametersList") or []
    if not lst:
        return {"includedNamespaces": [], "excludedNamespaces": [], "includedResourceTypes": [], "excludedResourceTypes": [],
                "labelSelectors": [], "snapshotVolumes": True, "includeClusterScopeResources": True, "objectType": "KubernetesClusterBackupDatasourceParameters"}
    d = dict(lst[0])
    d.setdefault("objectType", "KubernetesClusterBackupDatasourceParameters")
    for k in ("includedNamespaces", "excludedNamespaces", "includedResourceTypes", "excludedResourceTypes", "labelSelectors"):
        d.setdefault(k, [])
    d.setdefault("snapshotVolumes", True)
    d.setdefault("includeClusterScopeResources", True)
    return d


def _instances(state, method, sub, vault, rest, payload, query, arm_put=None):
    vid = vault["id"]
    if not rest:
        if method != "GET":
            return _err(405, "MethodNotAllowed", "Collection supports GET only.")
        return _ok({"value": [_view(r) for r in _kids(state, vid, "backupinstances")]})
    name = rest[0]
    iid = f"{vid}/backupInstances/{name}"
    rec = state.get(iid.lower())
    tail = [t.lower() for t in rest[1:]]
    if not tail:
        return _instance_crud(state, method, sub, vault, name, iid, rec, payload, query)
    if rec is None:
        return _err(404, "ResourceNotFound", f"The backup instance '{name}' was not found.")
    if tail == ["backup"] and method == "POST":
        return _adhoc_backup(state, vault, rec, payload)
    if tail == ["recoverypoints"] and method == "GET":
        _expire(state, vault, rec)
        return _ok({"value": [_view(r) for r in sorted(_kids(state, iid, "recoverypoints"), key=lambda x: x["properties"]["recoveryPointTime"], reverse=True)]})
    if tail == ["findrestorabletimeranges"] and method == "POST":
        return _time_ranges(state, vault, rec, payload)
    if len(tail) == 2 and tail[0] == "recoverypoints" and method in ("GET", "DELETE"):
        rp = state.get(f"{iid}/recoveryPoints/{rest[2]}".lower())
        if rp is None:
            return _err(404, "ResourceNotFound", f"The recovery point '{rest[2]}' was not found.")
        if method == "GET":
            return _ok(_view(rp))
        return _err(400, "UserErrorRecoveryPointDeleteNotAllowed", "A recovery point cannot be deleted directly; it expires with the policy retention.")
    if tail in (["validateforrestore"], ["restore"]) and method == "POST":
        return _restore(state, sub, vault, rec, payload, validate_only=tail[0] == "validateforrestore", arm_put=arm_put)
    if tail in (["suspendbackups"], ["resumebackups"], ["stopprotection"], ["resumeprotection"]) and method == "POST":
        st = rec["properties"]
        if tail[0] == "stopprotection":
            bad = _mua(state, vault, "updateProtectedItem", payload, query)
            if bad:
                return bad
        if tail[0] == "suspendbackups":
            st["currentProtectionState"] = "BackupSchedulesSuspended"
        elif tail[0] == "stopprotection":
            st["currentProtectionState"] = "ProtectionStopped"
        else:
            if st["currentProtectionState"] not in ("BackupSchedulesSuspended", "ProtectionStopped"):
                return _err(400, "UserErrorNotSuspended", f"Protection is '{st['currentProtectionState']}'; there is nothing to resume.")
            st["currentProtectionState"] = "ProtectionConfigured"
        _job(state, vault, rec, tail[0], "Completed")
        return _ok(None, 202)
    if tail == ["validateforbackup"] and method == "POST":
        return _ok({"objectType": "OperationJobExtendedInfo", "jobId": None})
    return _err(404, "ResourceNotFound", f"Unknown backup instance operation '{'/'.join(rest[1:])}'.")


def _instance_crud(state, method, sub, vault, name, iid, rec, payload, query=None):
    if method == "GET":
        return _ok(_view(rec)) if rec else _err(404, "ResourceNotFound", f"The backup instance '{name}' was not found.")
    if method == "DELETE":
        if rec is None:
            return _ok(None, 204)
        bad = _mua(state, vault, "deleteProtectedItem", payload, query)
        if bad:
            return bad
        for rp in _kids(state, iid, "recoverypoints") + _kids(state, iid, "checkpoints"):
            _art_purge(rp)
        for k in [k for k in state if k.startswith(iid.lower() + "/")]:
            state.pop(k, None)
        state.pop(iid.lower(), None)
        _job(state, vault, rec, "DeleteBackupInstance", "Completed")
        return _ok(None, 200)
    if method != "PUT":
        return _err(405, "MethodNotAllowed", f"{method} is not supported on a backup instance.")
    p = (payload or {}).get("properties") or {}
    if p.get("objectType") != "BackupInstance":
        return _err(400, "UserErrorInvalidObjectType", "properties.objectType must be 'BackupInstance'.")
    di = p.get("dataSourceInfo") or {}
    if str(di.get("datasourceType") or "").lower().startswith(PG_DS_PREFIX):
        return _err(400, "UserErrorUnsupportedDatasourceType", _PG_MSG)
    if di.get("datasourceType") in (BLOB_DS, DISK_DS):
        if rec is not None:
            bad = _mua(state, vault, "updateProtectedItem", payload, query)
            if bad:
                return bad
        return _dp_instance_put(state, sub, vault, name, iid, rec, p, di)
    if di.get("datasourceType") != AKS_DS:
        return _err(400, "UserErrorUnsupportedDatasourceType", f"datasourceType '{di.get('datasourceType')}' is not supported; this engine protects {', '.join(SUPPORTED_DS)}.")
    if rec is not None:
        bad = _mua(state, vault, "updateProtectedItem", payload, query)
        if bad:
            return bad
    cluster = state.get(str(di.get("resourceID") or "").lower())
    if cluster is None or (cluster.get("_type") or "").lower() != AKS_T:
        return _err(404, "UserErrorDatasourceNotFound", f"The datasource '{di.get('resourceID')}' was not found.")
    if str(cluster.get("location", "")).lower().replace(" ", "") != str(vault.get("location", "")).lower().replace(" ", ""):
        return _err(400, "UserErrorDatasourceLocationMismatch", f"The cluster is in '{cluster.get('location')}' but the vault is in '{vault.get('location')}'; AKS backup is same-region only.")
    pid = str((p.get("policyInfo") or {}).get("policyId") or "")
    pol = state.get(pid.lower())
    if pol is None or pol.get("_kind") != "policy" or not pid.lower().startswith(vault["id"].lower() + "/backuppolicies/"):
        return _err(404, "UserErrorPolicyNotFound", f"The backup policy '{pid}' was not found in vault '{vault['name']}'.")
    if not _extension_ok(state, cluster):
        return _err(400, "UserErrorBackupExtensionNotInstalled",
                    f"The AKS backup extension ({EXT_TYPE}) is not installed on cluster '{cluster['name']}'. Install it (Backup blade > Install extension) before configuring protection.")
    prm = _params(p.get("policyInfo", {}).get("policyParameters") or {})
    ns = set(_ns_names(cluster))
    for n in prm["includedNamespaces"] + prm["excludedNamespaces"]:
        if n not in ns:
            return _err(400, "UserErrorInvalidNamespace", f"Namespace '{n}' does not exist on cluster '{cluster['name']}'.")
    both = set(prm["includedNamespaces"]) & set(prm["excludedNamespaces"])
    if both:
        return _err(400, "UserErrorNamespaceConflict", f"Namespace(s) {', '.join(sorted(both))} are in both includedNamespaces and excludedNamespaces.")
    for sel in prm["labelSelectors"]:
        if not re.fullmatch(r"[\w./-]+=[\w./-]*", str(sel)):
            return _err(400, "UserErrorInvalidLabelSelector", f"Label selector '{sel}' must be key=value.")
    for r2 in state.values():
        if isinstance(r2, dict) and r2.get("_kind") == "dpinstance" and r2["properties"]["dataSourceInfo"]["resourceID"].lower() == cluster["id"].lower() \
                and r2["id"].lower() != iid.lower():
            return _err(409, "UserErrorDatasourceAlreadyProtected", f"Cluster '{cluster['name']}' is already protected by backup instance '{r2['name']}'.")
    props = {"friendlyName": p.get("friendlyName") or f"{cluster['name']}", "objectType": "BackupInstance",
             "dataSourceInfo": {"objectType": "Datasource", "resourceID": cluster["id"], "resourceName": cluster["name"], "resourceType": AKS_DS,
                                "resourceUri": cluster["id"], "resourceLocation": cluster.get("location"), "datasourceType": AKS_DS},
             "policyInfo": {"policyId": pol["id"], "policyParameters": {"backupDatasourceParametersList": [prm]}},
             "currentProtectionState": (rec or {}).get("properties", {}).get("currentProtectionState", "ProtectionConfigured"),
             "protectionStatus": {"status": "ProtectionConfigured"}, "provisioningState": "Succeeded"}
    new = {"id": iid, "name": name, "type": f"{DP}/backupVaults/backupInstances", "properties": props, "_kind": "dpinstance", "_sub": sub}
    state[iid.lower()] = new
    if rec is None:
        _job(state, vault, new, "ConfigureBackup", "Completed")
    return _ok(_view(new), 200 if rec else 201)


def _job(state, vault, inst, operation, status, extra=None, error=None):
    jid = str(uuid.uuid4())
    t = _now()
    props = {"activityID": str(uuid.uuid4()), "backupInstanceFriendlyName": inst["properties"]["friendlyName"], "backupInstanceId": inst["id"],
             "dataSourceId": inst["properties"]["dataSourceInfo"]["resourceID"], "dataSourceName": inst["properties"]["dataSourceInfo"]["resourceName"],
             "dataSourceType": inst["properties"]["dataSourceInfo"].get("datasourceType") or AKS_DS, "dataSourceLocation": inst["properties"]["dataSourceInfo"]["resourceLocation"],
             "operation": operation, "status": status, "startTime": t, "endTime": t, "isUserTriggered": True,
             "policyName": inst["properties"]["policyInfo"]["policyId"].rsplit("/", 1)[-1], "vaultName": vault["name"], "subscriptionId": vault["_sub"],
             "sourceResourceGroup": _rg_of(inst["id"]), "supportedActions": [], "extendedInfo": extra or {}}
    if error:
        props["errorDetails"] = [{"code": error[0], "message": error[1]}]
    rec = {"id": f"{vault['id']}/backupJobs/{jid}", "name": jid, "type": f"{DP}/backupVaults/backupJobs", "properties": props, "_kind": "dpjob"}
    state[rec["id"].lower()] = rec
    return rec


def _matches(obj, labels):
    ol = (obj.get("metadata") or {}).get("labels") or {}
    for sel in labels:
        k, _, v = str(sel).partition("=")
        if ol.get(k) != v:
            return False
    return True


def snapshot_cluster(cluster, prm):
    """Capture the cluster's stored Kubernetes objects subject to the datasource parameters."""
    k8s = _k8s()
    inc, exc = set(prm["includedNamespaces"]), set(prm["excludedNamespaces"])
    inc_t, exc_t = set(prm["includedResourceTypes"]), set(prm["excludedResourceTypes"])
    objs, nss = [], []
    real = _real_backend(cluster)
    exp = real.export_resources() if real is not None else None
    if exp is not None and "default" not in [n["name"] for n in exp["namespaces"]]:
        exp["namespaces"] = [{"name": "default", "labels": {}}] + exp["namespaces"]      # the in-memory tree lists `default` as a normal namespace
    for ns in (exp["namespaces"] if exp is not None else (cluster.get("properties") or {}).get("namespaces") or []):
        n = ns.get("name")
        if (inc and n not in inc) or n in exc or n in SYSTEM_NS:
            continue
        nss.append({"name": n, "labels": dict(ns.get("labels") or {})})
    keep_ns = {n["name"] for n in nss}
    for o in (exp["objects"] if exp is not None else k8s.export_objects(cluster)):
        kind = o.get("kind")
        if kind == "Namespace" or kind in SKIP_KINDS:
            continue
        mdn = (o.get("metadata") or {}).get("namespace")
        if mdn is None:
            if not prm["includeClusterScopeResources"] and inc:
                continue
            if inc and not prm["includeClusterScopeResources"]:
                continue
        elif mdn not in keep_ns:
            continue
        if inc_t and kind not in inc_t:
            continue
        if kind in exc_t:
            continue
        if not _matches(o, prm["labelSelectors"]):
            continue
        objs.append(o)
    pvs = [o["metadata"]["name"] for o in objs if o["kind"] == "PersistentVolume"]
    return {"namespaces": nss, "objects": objs, "volumeSnapshots": ([{"persistentVolume": n, "snapshot": "metadata-only"} for n in pvs] if prm["snapshotVolumes"] else [])}


def _adhoc_backup(state, vault, inst, payload):
    st = inst["properties"]["currentProtectionState"]
    if st != "ProtectionConfigured":
        return _err(400, "UserErrorBackupNotAllowed", f"Backups cannot run while protection is '{st}'.")
    if inst["properties"]["dataSourceInfo"].get("datasourceType") in (BLOB_DS, DISK_DS):
        return _dp_adhoc(state, vault, inst, payload)
    cluster = state.get(inst["properties"]["dataSourceInfo"]["resourceID"].lower())
    if cluster is None:
        _job(state, vault, inst, "OnDemandBackup", "Failed", error=("UserErrorDatasourceNotFound", "The AKS cluster no longer exists."))
        return _err(404, "UserErrorDatasourceNotFound", "The AKS cluster no longer exists.")
    opt = ((payload or {}).get("backupRuleOptions") or {})
    rule = opt.get("ruleName") or "BackupDaily"
    pol = state.get(inst["properties"]["policyInfo"]["policyId"].lower())
    rules = {r["name"]: r for r in (pol["properties"]["policyRules"] if pol else [])}
    if rule not in rules or rules[rule].get("objectType") != "AzureBackupRule":
        return _err(400, "UserErrorBackupRuleNotFound", f"The policy has no backup rule '{rule}'.")
    tag = ((opt.get("triggerOption") or {}).get("retentionTagOverride")) or "Default"
    ret = next((r for r in rules.values() if r.get("objectType") == "AzureRetentionRule" and r["name"] == tag), None)
    if ret is None:
        return _err(400, "UserErrorRetentionTagNotFound", f"The policy has no retention rule '{tag}'.")
    prm = inst["properties"]["policyInfo"]["policyParameters"]["backupDatasourceParametersList"][0]
    snap = snapshot_cluster(cluster, prm)
    rpid = uuid.uuid4().hex
    doc = {"kind": "aks", "cluster": cluster["name"], "clusterId": cluster["id"], "kubernetesVersion": (cluster.get("properties") or {}).get("kubernetesVersion"),
           "takenAt": _now(), "parameters": prm, **snap}
    art = _art_put("dp-" + re.sub(r"[^a-z0-9-]", "-", vault["name"].lower()), f"{inst['name']}/{rpid}.json", doc)
    days = _dur_days(ret["lifecycles"][0]["deleteAfter"]["duration"])
    counts = {}
    for o in snap["objects"]:
        counts[o["kind"]] = counts.get(o["kind"], 0) + 1
    rp = {"id": f"{inst['id']}/recoveryPoints/{rpid}", "name": rpid, "type": f"{DP}/backupVaults/backupInstances/recoveryPoints",
          "properties": {"objectType": "AzureBackupDiscreteRecoveryPoint", "recoveryPointTime": _now(), "recoveryPointType": "Full",
                         "friendlyName": f"{cluster['name']}-{rpid[:8]}", "policyName": pol["name"] if pol else None, "retentionTagName": tag,
                         "expiryTime": _now(days), "recoveryPointDataStoresDetails": [{"type": "Snapshot", "id": rpid, "creationTime": _now(), "expiryTime": _now(days)}],
                         "sizeBytes": len(json.dumps(doc)), "namespaceCount": len(snap["namespaces"]), "objectCounts": counts,
                         "artifact": (art or {}).get("path")},
          "_kind": "dprp", "_artifact": art, "_doc": None if art else doc}
    state[rp["id"].lower()] = rp
    _job(state, vault, inst, "Backup", "Completed", {"recoveryPointId": rpid, "objectCount": len(snap["objects"])})
    inst["properties"]["protectionStatus"] = {"status": "ProtectionConfigured", "lastBackupTime": rp["properties"]["recoveryPointTime"]}
    return _ok({"objectType": "OperationJobExtendedInfo", "jobId": state_job_id(state, vault), "recoveryPointId": rpid}, 202)


def state_job_id(state, vault):
    js = sorted(_kids(state, vault["id"], "backupjobs"), key=lambda j: j["properties"]["startTime"])
    return js[-1]["name"] if js else None


def _expire(state, vault, inst):
    now = _parse_ts(_now())
    for rp in _kids(state, inst["id"], "recoverypoints") + _kids(state, inst["id"], "checkpoints"):
        t = _parse_ts(rp["properties"].get("expiryTime"))
        if t and t < now:
            _art_purge(rp)
            state.pop(rp["id"].lower(), None)


def _restore(state, sub, vault, inst, payload, validate_only=False, arm_put=None):
    if inst["properties"]["dataSourceInfo"].get("datasourceType") in (BLOB_DS, DISK_DS):
        return _dp_restore(state, sub, vault, inst, payload, validate_only, arm_put)
    pl = (payload or {}).get("restoreRequestObject") or payload or {}
    rpid = pl.get("recoveryPointId")
    rp = state.get(f"{inst['id']}/recoveryPoints/{rpid}".lower()) if rpid else None
    if pl.get("objectType") != "AzureBackupRecoveryPointBasedRestoreRequest":
        return _err(400, "UserErrorInvalidRestoreRequest", "restoreRequestObject.objectType must be AzureBackupRecoveryPointBasedRestoreRequest.")
    if rp is None:
        return _err(404, "UserErrorRecoveryPointNotFound", f"The recovery point '{rpid}' was not found.")
    tgt = pl.get("restoreTargetInfo") or {}
    if tgt.get("objectType") != "RestoreTargetInfo":
        return _err(400, "UserErrorInvalidRestoreTarget", "restoreTargetInfo.objectType must be RestoreTargetInfo.")
    if tgt.get("recoveryOption") != "FailIfExists":
        return _err(400, "UserErrorInvalidRecoveryOption", "recoveryOption must be FailIfExists (AKS backup restores into a target cluster; conflicts are resolved by conflictPolicy).")
    target = state.get(str((tgt.get("datasourceInfo") or {}).get("resourceID") or "").lower())
    if target is None or (target.get("_type") or "").lower() != AKS_T:
        return _err(404, "UserErrorTargetClusterNotFound", "The target AKS cluster was not found.")
    if str(target.get("location", "")).lower() != str(vault.get("location", "")).lower():
        return _err(400, "UserErrorTargetLocationMismatch", f"The target cluster is in '{target.get('location')}' but the vault is in '{vault.get('location')}'.")
    if not _extension_ok(state, target):
        return _err(400, "UserErrorBackupExtensionNotInstalled", f"The backup extension is not installed on target cluster '{target['name']}'.")
    crit = (tgt.get("restoreCriteria") or [{}])[0]
    policy = crit.get("conflictPolicy", "Skip")
    if policy not in ("Skip", "Patch"):
        return _err(400, "UserErrorInvalidConflictPolicy", "conflictPolicy must be Skip or Patch.")
    mode = crit.get("persistentVolumeRestoreMode", "RestoreWithVolumeData")
    if mode not in ("RestoreWithVolumeData", "RestoreWithoutVolumeData"):
        return _err(400, "UserErrorInvalidVolumeMode", "persistentVolumeRestoreMode must be RestoreWithVolumeData or RestoreWithoutVolumeData.")
    doc = rp.get("_doc") or json.loads(_art_get(rp.get("_artifact")) or "null")
    if not doc:
        return _err(500, "InternalError", "The recovery point artifact could not be read from the Blob store.")
    mapping = crit.get("namespaceMappings") or {}
    inc = set(crit.get("includedNamespaces") or [])
    exc = set(crit.get("excludedNamespaces") or [])
    inc_t, exc_t = set(crit.get("includedResourceTypes") or []), set(crit.get("excludedResourceTypes") or [])
    have = {n["name"] for n in doc["namespaces"]}
    for n in inc | exc | set(mapping):
        if n not in have:
            return _err(400, "UserErrorNamespaceNotInRecoveryPoint", f"Namespace '{n}' is not part of this recovery point.")
    plan = []
    for n in doc["namespaces"]:
        if (inc and n["name"] not in inc) or n["name"] in exc:
            continue
        plan.append(("ns", mapping.get(n["name"], n["name"]), n))
    kept = {p[2]["name"] for p in plan}
    for o in doc["objects"]:
        mdn = o["metadata"].get("namespace")
        if mdn is not None and mdn not in kept:
            continue
        if mdn is None and inc and not crit.get("includeClusterScopeResources", True):
            continue
        if (inc_t and o["kind"] not in inc_t) or o["kind"] in exc_t:
            continue
        if mode == "RestoreWithoutVolumeData" and o["kind"] in ("PersistentVolume", "PersistentVolumeClaim"):
            continue
        if not _matches(o, crit.get("labelSelectors") or []):
            continue
        plan.append(("obj", mapping.get(mdn, mdn), o))
    if validate_only:
        return _ok({"objectType": "OperationJobExtendedInfo", "validated": True, "objectsToRestore": sum(1 for p in plan if p[0] == "obj")})
    k8s = _k8s()
    real = _real_backend(target)
    existing_ns = set(real.list_namespaces()) if real is not None else {n.get("name") for n in (target.get("properties") or {}).get("namespaces") or []}
    created, skipped, patched, failed = [], [], [], []
    tprops = target.setdefault("properties", {})
    for kind, ns, item in plan:
        if kind == "ns":
            if real is not None and (ns not in existing_ns or policy == "Patch"):
                try:
                    real.apply([{"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": ns, "labels": dict(item.get("labels") or {})}}])
                    (created if ns not in existing_ns else patched).append(f"namespace/{ns}")
                    existing_ns.add(ns)
                except Exception as e:
                    failed.append(f"namespace/{ns}: {e}")
            elif real is not None:
                skipped.append(f"namespace/{ns}")
            elif ns not in existing_ns:
                tprops.setdefault("namespaces", []).append({"name": ns, "labels": item.get("labels") or {}})
                existing_ns.add(ns)
                created.append(f"namespace/{ns}")
            elif policy == "Patch":
                for n in tprops["namespaces"]:
                    if n.get("name") == ns:
                        n["labels"] = dict(item.get("labels") or {})
                patched.append(f"namespace/{ns}")
            else:
                skipped.append(f"namespace/{ns}")
    objs = [p for p in plan if p[0] == "obj"]
    ordered = sorted(objs, key=lambda p: 0 if p[2]["kind"] in ("StorageClass", "PersistentVolume", "CustomResourceDefinition") else 1)
    for _, ns, o in ordered:
        md = o["metadata"]
        name = md["name"]
        have_obj = [x for x in (real.list(o["kind"], ns if md.get("namespace") else None) if real is not None
                                else k8s.list_objects(target, o["kind"], ns if md.get("namespace") else None)) if x["metadata"]["name"] == name]
        label = f"{o['kind'].lower()}/{name}"
        if have_obj and policy == "Skip":
            skipped.append(label)
            continue
        manifest = json.loads(json.dumps({k: v for k, v in o.items() if k != "status"}))
        for junk in ("uid", "resourceVersion", "creationTimestamp", "generation", "selfLink", "managedFields"):
            manifest["metadata"].pop(junk, None)
        if md.get("namespace"):
            manifest["metadata"]["namespace"] = ns
        try:
            if real is not None:
                real.apply([manifest])
            else:
                k8s.apply_manifests(target, [manifest], default_ns=ns or "default")
            (patched if have_obj else created).append(label)
        except Exception as e:                      # one bad object does not abort the rest (Velero partial failure)
            failed.append(f"{label}: {e}")
    status = "Completed" if not failed else "CompletedWithWarnings"
    job = _job(state, vault, inst, "Restore", status, {"recoveryPointId": rpid, "created": created, "patched": patched, "skipped": skipped, "failed": failed,
                                                       "targetCluster": target["name"]})
    return _ok({"objectType": "OperationJobExtendedInfo", "jobId": job["name"], "created": len(created), "patched": len(patched),
                "skipped": len(skipped), "failed": failed}, 202)


# ═══════════════════════════ Cosmos DB: restorable accounts + restore ═════════════════════
def cosmos_tier_days(acct):
    bp = (acct.get("properties") or {}).get("backupPolicy") or {}
    return 30 if (bp.get("continuousModeProperties") or {}).get("tier") == "Continuous30Days" else 7


def _acct_instance(acct):
    return (acct.get("properties") or {}).get("instanceId") or str(uuid.uuid5(uuid.NAMESPACE_URL, acct["id"].lower()))


def cosmos_before_delete(state, rec):
    """Called with the account (or database/container) record right after it left the ARM state, BEFORE children cascade."""
    t = str(rec.get("_type", "")).lower()
    if t == COSMOS_T:
        bp = (rec.get("properties") or {}).get("backupPolicy") or {}
        if bp.get("type") != "Continuous":
            return
        dbs = []
        pre = rec["id"].lower() + "/"
        for k, r in list(state.items()):
            if isinstance(r, dict) and k.startswith(pre) and "/__event__/" not in k and str(r.get("_type", "")).lower() in (
                    COSMOS_T + "/sqldatabases", COSMOS_T + "/sqldatabases/containers", COSMOS_T + "/sqldatabases/containers/throughputsettings", COSMOS_T + "/sqldatabases/throughputsettings"):
                dbs.append(json.loads(json.dumps(_view_full(r))))
        state[f"/subscriptions/{rec.get('_sub')}/__cosmosdeleted__/{_acct_instance(rec)}".lower()] = {
            "_kind": "cosmos_deleted", "_s": rec.get("_sub"), "account": json.loads(json.dumps(_view_full(rec))), "children": dbs,
            "deletionTime": _now(), "instanceId": _acct_instance(rec)}
    elif t in (COSMOS_T + "/sqldatabases", COSMOS_T + "/sqldatabases/containers"):
        acct = rec["id"].lower().split("/sqldatabases/")[0]
        a = state.get(acct)
        if a is not None and ((a.get("properties") or {}).get("backupPolicy") or {}).get("type") == "Continuous":
            now = _now()
            for r in [rec] + [r for k, r in list(state.items()) if isinstance(r, dict) and k.startswith(rec["id"].lower() + "/") and "/__" not in k]:
                state[f"/subscriptions/{a.get('_sub')}/__cosmostomb__/{uuid.uuid4().hex}"] = {"_kind": "cosmos_tomb", "_acct": acct, "rid": r["id"], "deletedAt": now,
                                                                 "snapshot": json.loads(json.dumps(_view_full(r)))}


def _view_full(r):
    return {k: v for k, v in r.items() if not k.startswith("_") or k in ("_type", "_sub", "_rg", "_created")}


def _events_for(state, acct_low):
    ev = []
    for k, r in state.items():
        if isinstance(r, dict) and r.get("_kind") == "cosmos_tomb" and r["_acct"] == acct_low:
            ev.append(r)
    return ev


def _resources_at(state, acct, when):
    """Databases and containers that existed in ``acct`` at instant ``when`` (a datetime): live ones created before it, plus tombstoned ones
    deleted after it."""
    out = {}
    pre = acct["id"].lower() + "/"
    for k, r in state.items():
        if isinstance(r, dict) and k.startswith(pre) and str(r.get("_type", "")).lower() in (COSMOS_T + "/sqldatabases", COSMOS_T + "/sqldatabases/containers") \
                and "/__" not in k:
            c = _parse_ts(r.get("_created") or "") or _parse_ts("2000-01-01T00:00:00Z")
            if c <= when:
                out[k] = r
    for tb in _events_for(state, acct["id"].lower()):
        snap = tb["snapshot"]
        if str(snap.get("_type", "")).lower() not in (COSMOS_T + "/sqldatabases", COSMOS_T + "/sqldatabases/containers"):
            continue
        c = _parse_ts(snap.get("_created") or "") or _parse_ts("2000-01-01T00:00:00Z")
        if c <= when < _parse_ts(tb["deletedAt"]):
            out[snap["id"].lower()] = snap
    return out


def _restorable_view(sub, loc, iid, name, created, deleted, tier_days, apitype="Sql"):
    created_t = _parse_ts(created) or _parse_ts("2000-01-01T00:00:00Z")
    horizon = _parse_ts(_now(-tier_days))
    oldest = max(created_t, horizon) if not deleted else max(created_t, _parse_ts(deleted) - datetime.timedelta(days=tier_days))
    props = {"accountName": name, "apiType": apitype, "creationTime": created, "oldestRestorableTime": oldest.strftime("%Y-%m-%dT%H:%M:%SZ"),
             "restorableLocations": [{"locationName": loc.replace(" ", "").lower(), "regionalDatabaseAccountInstanceId": iid, "creationTime": created}]}
    if deleted:
        props["deletionTime"] = deleted
        props["restorableLocations"][0]["deletionTime"] = deleted
    return {"id": f"/subscriptions/{sub}/providers/Microsoft.DocumentDB/locations/{loc}/restorableDatabaseAccounts/{iid}", "name": iid,
            "type": "Microsoft.DocumentDB/locations/restorableDatabaseAccounts", "location": loc, "properties": props}


def restorable_accounts(state, sub, loc=None):
    out = []
    for k, r in state.items():
        if not isinstance(r, dict) or (r.get("_sub") or r.get("_s")) != sub:
            continue
        t = str(r.get("_type", "")).lower()
        if t == COSMOS_T and ((r.get("properties") or {}).get("backupPolicy") or {}).get("type") == "Continuous":
            l = str(r.get("location", "")).replace(" ", "").lower()
            if loc is None or l == loc.lower():
                out.append(_restorable_view(sub, l, _acct_instance(r), r["name"], r.get("_created") or _now(), None, cosmos_tier_days(r)))
        elif r.get("_kind") == "cosmos_deleted":
            a = r["account"]
            l = str(a.get("location", "")).replace(" ", "").lower()
            if loc is None or l == loc.lower():
                out.append(_restorable_view(sub, l, r["instanceId"], a["name"], a.get("_created") or _now(), r["deletionTime"], cosmos_tier_days(a)))
    return out


def _source_by_instance(state, sub, iid):
    for r in state.values():
        if not isinstance(r, dict) or (r.get("_sub") or r.get("_s")) != sub:
            continue
        if str(r.get("_type", "")).lower() == COSMOS_T and _acct_instance(r) == iid:
            return r, None
        if r.get("_kind") == "cosmos_deleted" and r["instanceId"] == iid:
            return r["account"], r
    return None, None


def cosmos_locations(state, method, sub, chain, payload):
    """.../providers/Microsoft.DocumentDB/locations/{loc}/restorableDatabaseAccounts[/{id}[/restorableSqlDatabases|restorableSqlContainers|restorableSqlResources]]"""
    if method != "GET":
        return _err(405, "MethodNotAllowed", "Restorable resources support GET only.")
    loc = chain[1]
    accts = restorable_accounts(state, sub, loc)
    if len(chain) == 3:
        return _ok({"value": accts})
    iid = chain[3]
    acct_view = next((a for a in accts if a["name"] == iid), None)
    if acct_view is None:
        return _err(404, "NotFound", f"The restorable database account '{iid}' was not found in '{loc}'.")
    if len(chain) == 4:
        return _ok(acct_view)
    src, dead = _source_by_instance(state, sub, iid)
    sub_kind = chain[4].lower()
    end = _parse_ts(dead["deletionTime"]) if dead else _parse_ts(_now())
    start = _parse_ts(acct_view["properties"]["oldestRestorableTime"])
    items = []
    if dead:
        pool = [(c, None) for c in dead["children"]]
    else:
        pool = [(r, None) for k, r in state.items() if isinstance(r, dict) and k.startswith(src["id"].lower() + "/") and "/__" not in k]
        pool += [(tb["snapshot"], tb["deletedAt"]) for tb in _events_for(state, src["id"].lower())
                 if str(tb["snapshot"].get("_type", "")).lower() in (COSMOS_T + "/sqldatabases", COSMOS_T + "/sqldatabases/containers")]
    for r, deleted in pool:
        t = str(r.get("_type", "")).lower()
        created = r.get("_created") or acct_view["properties"]["creationTime"]
        res = (r.get("properties") or {}).get("resource") or {}
        base = {"id": f"{acct_view['id']}/restorableSqlDatabases/{r['name']}" if t.endswith("sqldatabases") else f"{acct_view['id']}/restorableSqlContainers/{r['name']}",
                "name": r["name"], "properties": {"resource": {"_rid": res.get("_rid"), "operationType": "Create", "eventTimestamp": created,
                                                                "ownerId": res.get("id", r["name"]), "ownerResourceId": res.get("_rid")}}}
        if t.endswith("sqldatabases") and sub_kind in ("restorablesqldatabases", "restorablesqlresources"):
            base["properties"]["resource"]["database"] = {"id": res.get("id", r["name"])}
            if sub_kind == "restorablesqlresources":
                base = {"databaseName": r["name"], "collectionNames": [c["name"] for c, _ in pool if str(c.get("_type", "")).lower().endswith("containers") and "/sqldatabases/" + r["name"].lower() + "/" in c["id"].lower()]}
            items.append(base)
            if deleted:
                items.append({**base, "properties": {"resource": dict(base["properties"]["resource"], operationType="Delete", eventTimestamp=deleted)}} if sub_kind != "restorablesqlresources" else base)
        elif t.endswith("containers") and sub_kind == "restorablesqlcontainers":
            base["properties"]["resource"]["container"] = {"id": res.get("id", r["name"]), "partitionKey": res.get("partitionKey")}
            items.append(base)
    if sub_kind not in ("restorablesqldatabases", "restorablesqlcontainers", "restorablesqlresources"):
        return _err(404, "NotFound", f"Unknown restorable resource '{chain[4]}'.")
    return _ok({"value": items})


def cosmos_validate_restore(state, sub, rg, name, payload):
    """Account PUT with createMode Restore -> error response or None."""
    p = (payload or {}).get("properties") or {}
    if str(p.get("createMode") or "Default") != "Restore":
        return None
    rp = p.get("restoreParameters") or {}
    if rp.get("restoreSource") is None or not rp.get("restoreTimestampInUtc"):
        return _err(400, "BadRequest", "createMode Restore needs restoreParameters.restoreSource and restoreParameters.restoreTimestampInUtc.")
    if (p.get("backupPolicy") or {}).get("type") not in (None, "Continuous"):
        return _err(400, "BadRequest", "A restored account must use the Continuous backup policy.")
    m = re.search(r"/locations/([^/]+)/restorableDatabaseAccounts/([^/]+)$", str(rp["restoreSource"]), re.I)
    if not m:
        return _err(400, "BadRequest", "restoreSource must be /subscriptions/{sub}/providers/Microsoft.DocumentDB/locations/{loc}/restorableDatabaseAccounts/{instanceId}.")
    src, dead = _source_by_instance(state, sub, m.group(2))
    if src is None:
        return _err(404, "NotFound", f"The restorable database account '{m.group(2)}' was not found.")
    ts = _parse_ts(rp["restoreTimestampInUtc"])
    if ts is None:
        return _err(400, "BadRequest", "restoreTimestampInUtc must be an ISO-8601 UTC timestamp.")
    now = _parse_ts(_now())
    if ts > now:
        return _err(400, "BadRequest", "restoreTimestampInUtc cannot be in the future.")
    days = cosmos_tier_days(src)
    created = _parse_ts(src.get("_created") or "") or _parse_ts("2000-01-01T00:00:00Z")
    end = _parse_ts(dead["deletionTime"]) if dead else now
    oldest = max(created, end - datetime.timedelta(days=days))
    if ts < oldest or ts > end:
        return _err(400, "BadRequest", f"restoreTimestampInUtc must be between {oldest.strftime('%Y-%m-%dT%H:%M:%SZ')} (oldest restorable time, {days}-day tier) and {end.strftime('%Y-%m-%dT%H:%M:%SZ')}.")
    if not dead and name.lower() == str(src["name"]).lower():
        return _err(409, "BadRequest", "A live account cannot be restored over itself; restore into a new account name.")
    for d in rp.get("databasesToRestore") or []:
        if not d.get("databaseName"):
            return _err(400, "BadRequest", "databasesToRestore entries need databaseName.")
    return None


def cosmos_after_restore(state, sub, rg, rec, payload):
    """Recreate the databases/containers that existed at the restore timestamp inside the new account."""
    p = (payload or {}).get("properties") or {}
    if str(p.get("createMode") or "") != "Restore":
        return
    rp = p["restoreParameters"]
    iid = re.search(r"/restorableDatabaseAccounts/([^/]+)$", rp["restoreSource"], re.I).group(1)
    src, dead = _source_by_instance(state, sub, iid)
    ts = _parse_ts(rp["restoreTimestampInUtc"])
    if dead:
        pool = {}
        for c in dead["children"]:
            cr = _parse_ts(c.get("_created") or "") or _parse_ts("2000-01-01T00:00:00Z")
            if cr <= ts and "/throughputsettings" not in c["id"].lower() and str(c.get("_type", "")).lower() in (COSMOS_T + "/sqldatabases", COSMOS_T + "/sqldatabases/containers"):
                pool[c["id"].lower()] = c
        for tb in _events_for(state, dead["account"]["id"].lower()):
            sn = tb["snapshot"]
            cr = _parse_ts(sn.get("_created") or "") or _parse_ts("2000-01-01T00:00:00Z")
            if cr <= ts < _parse_ts(tb["deletedAt"]) and str(sn.get("_type", "")).lower() in (COSMOS_T + "/sqldatabases", COSMOS_T + "/sqldatabases/containers"):
                pool[sn["id"].lower()] = sn
        srcid = dead["account"]["id"]
    else:
        pool = dict(_resources_at(state, src, ts))
        srcid = src["id"]
    want = rp.get("databasesToRestore") or []
    wdb = {d["databaseName"]: set(d.get("collectionNames") or []) for d in want}
    restored = []
    for k, r in sorted(pool.items(), key=lambda kv: kv[0].count("/")):
        rel = r["id"][len(srcid):]
        parts = [x for x in rel.split("/") if x]
        dbname = parts[1] if len(parts) > 1 else None
        if wdb and dbname not in wdb:
            continue
        if wdb and len(parts) >= 4 and wdb[dbname] and parts[3] not in wdb[dbname]:
            continue
        nid = rec["id"] + rel
        new = json.loads(json.dumps({kk: vv for kk, vv in r.items() if not kk.startswith("_")}))
        new["id"] = nid
        new.update({"_type": r.get("_type") or ("microsoft.documentdb/databaseaccounts/sqldatabases" if len(parts) == 2 else "microsoft.documentdb/databaseaccounts/sqldatabases/containers"),
                    "_sub": sub, "_rg": rg, "_created": _now()})
        if "properties" in new and "resource" in new["properties"]:
            new["properties"]["resource"].pop("_rid", None)
        state[nid.lower()] = new
        restored.append(nid)
        # throughput settings of the source resource, if any
        tkey = (srcid + rel + "/throughputSettings/default").lower()
        tomb_t = next((tb["snapshot"] for tb in _events_for(state, srcid.lower()) if tb["snapshot"]["id"].lower() == tkey), None)
        if tkey in state or tomb_t or (dead and any(c["id"].lower() == tkey for c in dead["children"])):
            t = state.get(tkey) or tomb_t or next(c for c in dead["children"] if c["id"].lower() == tkey)
            nt = json.loads(json.dumps({kk: vv for kk, vv in t.items() if not kk.startswith("_")}))
            nt["id"] = nid + "/throughputSettings/default"
            nt["_type"] = t.get("_type") or new["_type"] + "/throughputSettings"
            nt["_sub"], nt["_rg"] = sub, rg
            state[nt["id"].lower()] = nt
    rec["_restore"] = {"source": rp["restoreSource"], "timestamp": rp["restoreTimestampInUtc"], "restoredResources": restored}
    rec.setdefault("properties", {})["restoreParameters"] = dict(rp, restoreSource=rp["restoreSource"])
    rec["properties"]["createMode"] = "Restore"


# ═══════════════════════════ deleted storage accounts ═══════════════════════════════════
def storage_before_delete(state, rec):
    if str(rec.get("_type", "")).lower() != STORAGE_T:
        return
    loc = str(rec.get("location", "")).replace(" ", "").lower()
    state[f"/subscriptions/{rec.get('_sub')}/locations/{loc}/deletedaccounts/{rec['name']}".lower()] = {
        "_kind": "deleted_storage", "_s": rec.get("_sub"), "_loc": loc, "name": rec["name"], "deletionTime": _now(),
        "account": json.loads(json.dumps(_view_full(rec))), "_blobs": sorted(_blob_containers(rec["name"]))}


def _blob_containers(acct):
    bs = BLOB["store"]
    out = []
    if bs is None:
        return out
    try:
        for c in getattr(bs, "containers", {}) or {}:
            if str(c).startswith(acct + "/"):
                out.append(str(c))
    except Exception:
        pass
    return out


def _deleted_view(d):
    a = d["account"]
    return {"id": f"/subscriptions/{d['_s']}/providers/Microsoft.Storage/locations/{d['_loc']}/deletedAccounts/{d['name']}", "name": d["name"],
            "type": "Microsoft.Storage/deletedAccounts",
            "properties": {"storageAccountResourceId": a["id"], "location": d["_loc"], "restoreReference": a["id"] + "/deleted", "creationTime": a.get("_created"),
                           "deletionTime": d["deletionTime"], "restorableUntil": _iso(_parse_ts(d["deletionTime"]) + datetime.timedelta(days=14)),
                           "sku": a.get("sku"), "kind": a.get("kind"), "containers": d["_blobs"]}}


def _iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def deleted_accounts(state, method, sub, chain, payload, arm_put):
    loc = chain[1].lower()
    rows = [r for r in state.values() if isinstance(r, dict) and r.get("_kind") == "deleted_storage" and r["_s"] == sub and r["_loc"] == loc]
    now = _parse_ts(_now())
    rows = [r for r in rows if _parse_ts(r["deletionTime"]) + datetime.timedelta(days=14) > now]
    if len(chain) == 3:
        return _ok({"value": [_deleted_view(r) for r in rows]}) if method == "GET" else _err(405, "MethodNotAllowed", "GET only.")
    d = next((r for r in rows if r["name"].lower() == chain[3].lower()), None)
    if d is None:
        return _err(404, "DeletedAccountNotFound", f"No deleted storage account '{chain[3]}' within its 14-day retention window exists in '{loc}'.")
    if len(chain) == 4:
        return _ok(_deleted_view(d)) if method == "GET" else _err(405, "MethodNotAllowed", "GET only.")
    if len(chain) == 5 and chain[4].lower() == "restore" and method == "POST":
        a = d["account"]
        if (state.get(a["id"].lower())) is not None:
            return _err(409, "StorageAccountAlreadyExists", f"A storage account named '{a['name']}' already exists; delete it before restoring the deleted one.")
        for r in state.values():
            if isinstance(r, dict) and str(r.get("_type", "")).lower() == STORAGE_T and r.get("name", "").lower() == a["name"].lower():
                return _err(409, "StorageAccountAlreadyTaken", f"The storage account name '{a['name']}' is already taken.")
        rg_id = a["id"].split("/providers/")[0]
        if rg_id.lower() not in state:
            return _err(404, "ResourceGroupNotFound", f"The original resource group '{_rg_of(a['id'])}' no longer exists; recreate it to restore the account.")
        body = {"location": a.get("location"), "sku": a.get("sku"), "kind": a.get("kind"), "tags": a.get("tags") or {},
                "properties": {k: v for k, v in (a.get("properties") or {}).items() if k in (
                    "accessTier", "allowBlobPublicAccess", "minimumTlsVersion", "supportsHttpsTrafficOnly", "allowSharedKeyAccess", "isHnsEnabled")}}
        r = arm_put(a["id"], "2023-01-01", body) if arm_put else _err(500, "InternalError", "no ARM writer")
        if r["status"] >= 300:
            return r
        state.pop(f"/subscriptions/{sub}/locations/{loc}/deletedaccounts/{d['name']}".lower(), None)
        new = state.get(a["id"].lower())
        if new is not None:
            new["_restored_from_deleted"] = d["deletionTime"]
        return _ok({"id": a["id"], "name": a["name"], "type": "Microsoft.Storage/storageAccounts", "restoredFromDeletionTime": d["deletionTime"],
                    "containersRetained": d["_blobs"]})
    return _err(404, "NotFound", "Unknown deleted account operation.")


# ═══════════════════════════ App Service backups ════════════════════════════════════════
DEFAULT_APP_BACKUP = {"enabled": False, "storageAccountUrl": "", "backupName": None,
                      "backupSchedule": {"frequencyInterval": 1, "frequencyUnit": "Day", "keepAtLeastOneBackup": True, "retentionPeriodInDays": 30}, "databases": []}


def _split_sas(url):
    m = re.fullmatch(r"https://([a-z0-9]{3,24})\.blob\.core\.windows\.net/([a-z0-9-]{3,63})/?\?(.+)", str(url or ""))
    return (m.group(1), m.group(2), m.group(3)) if m else None


def _check_container(state, url):
    parts = _split_sas(url)
    if not parts:
        return None, _err(400, "BadRequest", "storageAccountUrl must be a container SAS URL: https://{account}.blob.core.windows.net/{container}?{sas}.")
    acct, cont, sas = parts
    if "sig=" not in sas:
        return None, _err(400, "BadRequest", "storageAccountUrl SAS token has no signature (sig=).")
    if not any(isinstance(r, dict) and str(r.get("_type", "")).lower() == STORAGE_T and r.get("name", "").lower() == acct for r in state.values()):
        return None, _err(400, "BadRequest", f"The storage account '{acct}' referenced by storageAccountUrl does not exist.")
    bs = BLOB["store"]
    if bs is not None and not bs.container_exists(f"{acct}/{cont}"):
        arm_cont = any(isinstance(r, dict) and str(r.get("_type", "")).lower() == BLOB_CONTAINER_T and f"/storageaccounts/{acct}/" in k and k.endswith("/containers/" + cont)
                       for k, r in state.items())
        if not arm_cont:
            return None, _err(400, "BadRequest", f"The container '{cont}' does not exist in storage account '{acct}'.")
        bs.create_container(f"{acct}/{cont}")      # created through ARM: materialise it in the data plane on first use
    return (acct, cont), None


def _plan_tier(state, site):
    pid = str((site.get("properties") or {}).get("serverFarmId") or "").lower()
    plan = state.get(pid)
    return str(((plan or {}).get("sku") or {}).get("tier") or "").lower(), (plan or {}).get("sku", {}).get("name")


def app_config_backup(state, rec, method, payload):
    """PUT/PATCH sites/{s}/config/backup validation. Returns error response or None."""
    p = (payload or {}).get("properties") or {}
    cur = dict(rec.get("_backupconfig") or DEFAULT_APP_BACKUP)
    merged = {**cur, **p}
    merged["backupSchedule"] = {**(cur.get("backupSchedule") or {}), **(p.get("backupSchedule") or {})}
    if not merged.get("enabled") and "enabled" not in p and not p:
        return None
    tier, sku = _plan_tier(state, rec)
    if tier in ("free", "shared", "basic", "dynamic", "elasticpremium") and (merged.get("enabled") or p.get("storageAccountUrl")):
        return _err(400, "BadRequest", f"Backup and restore are available for Standard, Premium and Isolated App Service plans; the plan SKU '{sku or tier}' does not support it.")
    sch = merged.get("backupSchedule") or {}
    if merged.get("enabled"):
        if not merged.get("storageAccountUrl"):
            return _err(400, "BadRequest", "storageAccountUrl is required to enable backups.")
        if not isinstance(sch, dict) or not sch:
            return _err(400, "BadRequest", "backupSchedule is required when backups are enabled.")
    if merged.get("storageAccountUrl"):
        _, e = _check_container(state, merged["storageAccountUrl"])
        if e:
            return e
    if sch:
        unit = sch.get("frequencyUnit")
        iv = sch.get("frequencyInterval")
        if unit not in ("Day", "Hour"):
            return _err(400, "BadRequest", "backupSchedule.frequencyUnit must be Day or Hour.")
        if not isinstance(iv, int) or iv < 1 or (unit == "Day" and iv > 30) or (unit == "Hour" and iv > 23):
            return _err(400, "BadRequest", "backupSchedule.frequencyInterval must be 1-30 for Day or 1-23 for Hour.")
        ret = sch.get("retentionPeriodInDays", 30)
        if not isinstance(ret, int) or not 0 <= ret <= 9999:
            return _err(400, "BadRequest", "backupSchedule.retentionPeriodInDays must be 0-9999 (0 keeps backups indefinitely).")
        if sch.get("startTime") and _parse_ts(sch["startTime"]) is None:
            return _err(400, "BadRequest", "backupSchedule.startTime must be an ISO-8601 timestamp.")
    return None


def _site_content(rec):
    fns = {}
    for n, f in (rec.get("_functions") or {}).items():
        fns[n] = {"code": f.get("_code"), "config": (f.get("properties") or {}).get("config"), "entryPoint": f.get("_entry"), "isDisabled": (f.get("properties") or {}).get("isDisabled")}
    return {"siteConfig": (rec.get("properties") or {}).get("siteConfig") or {}, "appsettings": dict(rec.get("_appsettings") or {}),
            "connectionstrings": dict(rec.get("_connectionstrings") or {}), "functions": fns, "slots": json.loads(json.dumps(rec.get("_slots") or {})),
            "hostNames": (rec.get("properties") or {}).get("hostNames") or [], "kind": rec.get("kind")}


def _zip(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n, data in entries.items():
            z.writestr(n, data if isinstance(data, (bytes, str)) else json.dumps(data, indent=1))
    return buf.getvalue()


def app_take_backup(state, rec, payload, scheduled=False):
    p = (payload or {}).get("properties") or {}
    cfg = rec.get("_backupconfig") or DEFAULT_APP_BACKUP
    url = p.get("storageAccountUrl") or cfg.get("storageAccountUrl")
    if not url:
        return None, _err(400, "BadRequest", "storageAccountUrl is required: pass it in the request or configure it in config/backup.")
    target, e = _check_container(state, url)
    if e:
        return None, e
    tier, sku = _plan_tier(state, rec)
    if tier in ("free", "shared", "basic", "dynamic", "elasticpremium"):
        return None, _err(400, "BadRequest", f"Backup and restore are available for Standard, Premium and Isolated App Service plans; the plan SKU '{sku or tier}' does not support it.")
    if (rec.get("properties") or {}).get("state") == "Stopped":
        pass       # a stopped app can still be backed up (real behaviour)
    bname = p.get("backupName") or cfg.get("backupName") or f"{rec['name']}_{_now()[:19].replace('-', '').replace(':', '').replace('T', '')}"
    ts = _now()
    stamp = ts[:19].replace("-", "").replace(":", "").replace("T", "")
    blob = f"{bname}_{stamp}.zip"
    content = _site_content(rec)
    entries = {"siteconfig.json": content["siteConfig"], "appsettings.json": content["appsettings"], "connectionstrings.json": content["connectionstrings"],
               "slots.json": content["slots"], "metadata.json": {"site": rec["name"], "id": rec["id"], "kind": rec.get("kind"), "hostNames": content["hostNames"],
                                                                 "takenAt": ts, "databases": p.get("databases") or cfg.get("databases") or []}}
    for n, f in content["functions"].items():
        entries[f"site/wwwroot/{n}/function.json"] = f["config"] or {}
        entries[f"site/wwwroot/{n}/__init__.py"] = f["code"] or ""
    data = _zip(entries)
    acct, cont = target
    bs = BLOB["store"]
    if bs is not None:
        r = _blob.dispatch(bs, "PUT", f"/{cont}/{blob}", {}, {"x-ms-blob-type": "BlockBlob", "content-type": "application/zip"}, data, account=acct)
        if r.status >= 300:
            return None, _err(500, "InternalError", "Writing the backup to the container failed.")
    bid = uuid.uuid4().int % 100000 + 1
    while str(bid) in (rec.get("_backups") or {}):
        bid += 1
    b = {"id": str(bid), "name": blob, "status": "Succeeded", "created": ts, "finished": ts, "sizeInBytes": len(data), "storageAccountUrl": url.split("?")[0],
         "blobName": blob, "scheduled": scheduled, "log": f"Backup of '{rec['name']}' written to {acct}/{cont}/{blob}: {len(content['functions'])} function(s), "
                                                           f"{len(content['appsettings'])} app setting(s), {len(content['slots'])} slot(s).", "databases": p.get("databases") or cfg.get("databases") or []}
    rec.setdefault("_backups", {})[b["id"]] = b
    _prune_app(state, rec, cfg)
    return b, None


def _prune_app(state, rec, cfg):
    ret = ((cfg or {}).get("backupSchedule") or {}).get("retentionPeriodInDays", 30)
    if not ret:
        return
    now = _parse_ts(_now())
    keep_one = ((cfg or {}).get("backupSchedule") or {}).get("keepAtLeastOneBackup", True)
    items = sorted(rec["_backups"].values(), key=lambda x: x["created"])
    for i, b in enumerate(items):
        if keep_one and i == len(items) - 1:
            break
        if (now - _parse_ts(b["created"])).days >= ret:
            rec["_backups"].pop(b["id"], None)


def app_backup_view(rec_id, b):
    return {"id": f"{rec_id}/backups/{b['id']}", "name": b["name"], "type": "Microsoft.Web/sites/backups",
            "properties": {"id": int(b["id"]), "backupId": int(b["id"]), "storageAccountUrl": b.get("storageAccountUrl", ""), "blobName": b["blobName"],
                           "name": b["name"], "status": b["status"], "sizeInBytes": b["sizeInBytes"], "created": b["created"], "finishedTimeStamp": b["finished"],
                           "log": b.get("log", ""), "databases": b.get("databases", []), "scheduled": b.get("scheduled", False), "correlationId": str(uuid.uuid5(uuid.NAMESPACE_OID, b["id"] + rec_id)),
                           "websiteSizeInBytes": b["sizeInBytes"]}}


def app_restore(state, rec, b_or_blob, payload):
    """Restore a backup (record or blob discovered by name) into the same site, a slot, or another site. -> response"""
    p = (payload or {}).get("properties") or {}
    url = p.get("storageAccountUrl") or (b_or_blob or {}).get("storageAccountUrl")
    blob = p.get("blobName") or (b_or_blob or {}).get("blobName")
    # the container URL may arrive without SAS in a stored backup; the request must carry it
    full = p.get("storageAccountUrl") or ""
    if not _split_sas(full):
        cfg = rec.get("_backupconfig") or {}
        full = cfg.get("storageAccountUrl") or ""
    target, e = _check_container(state, full)
    if e:
        return e
    if not blob:
        return _err(400, "BadRequest", "blobName is required.")
    if p.get("overwrite") is not True:
        return _err(400, "BadRequest", "overwrite must be true: a restore replaces the target app's content and configuration.")
    acct, cont = target
    bs = BLOB["store"]
    raw = None
    if bs is not None:
        r = _blob.dispatch(bs, "GET", f"/{cont}/{blob}", {}, {}, b"", account=acct)
        if r.status != 200:
            return _err(404, "BackupNotFound", f"The backup blob '{blob}' was not found in container '{cont}'.")
        raw = r.body
    try:
        z = zipfile.ZipFile(io.BytesIO(raw)) if raw else None
        names = set(z.namelist()) if z else set()
        if "siteconfig.json" not in names or "metadata.json" not in names:
            raise ValueError("not a Vyomi/App Service backup archive")
        cfg = json.loads(z.read("siteconfig.json"))
        app = json.loads(z.read("appsettings.json"))
        conn = json.loads(z.read("connectionstrings.json"))
        slots = json.loads(z.read("slots.json"))
        funcs = {}
        for n in names:
            m = re.fullmatch(r"site/wwwroot/([^/]+)/function\.json", n)
            if m:
                funcs[m.group(1)] = (json.loads(z.read(n)), z.read(f"site/wwwroot/{m.group(1)}/__init__.py").decode() if f"site/wwwroot/{m.group(1)}/__init__.py" in names else "")
    except Exception as ex:
        return _err(400, "BadRequest", f"The blob is not a valid backup archive: {ex}")
    # target selection: another site (siteName), a slot (targetSlot) or this site
    tgt = rec
    tname = p.get("siteName")
    if tname and tname.lower() != rec["name"].lower():
        tgt = next((r for r in state.values() if isinstance(r, dict) and str(r.get("_type", "")).lower() == SITE_T and r.get("name", "").lower() == tname.lower()
                    and r.get("_sub") == rec.get("_sub") and (r.get("_rg") or "").lower() == (rec.get("_rg") or "").lower()), None)
        if tgt is None:
            return _err(404, "ResourceNotFound", f"The target site '{tname}' was not found in resource group '{rec.get('_rg')}'.")
    slot = p.get("targetSlot")
    if slot and slot.lower() != "production":
        sl = (tgt.get("_slots") or {}).get(slot)
        if sl is None:
            return _err(404, "ResourceNotFound", f"The deployment slot '{slot}' does not exist on site '{tgt['name']}'.")
        sl["siteConfig"], sl["appsettings"], sl["connectionstrings"] = cfg, app, conn
    else:
        tprops = tgt.setdefault("properties", {})
        tprops["siteConfig"] = {**(tprops.get("siteConfig") or {}), **cfg}
        tgt["_appsettings"], tgt["_connectionstrings"] = dict(app), dict(conn)
        if not p.get("ignoreConflictingHostNames"):
            pass
        fnrecs = tgt.setdefault("_functions", {})
        for n, (fcfg, code) in funcs.items():
            if n in fnrecs:
                fnrecs[n]["_code"] = code
                fnrecs[n].setdefault("properties", {})["config"] = fcfg
            else:
                fnrecs[n] = {"id": f"{tgt['id']}/functions/{n}", "name": n, "type": "Microsoft.Web/sites/functions",
                             "properties": {"config": fcfg, "language": "python", "isDisabled": False, "trigger": "httpTrigger"}, "_code": code, "_entry": "main",
                             "_invocations": 0, "_keys": {"default": uuid.uuid4().hex}}
    return _ok({"id": f"{tgt['id']}/restore", "name": "restore", "properties": {"status": "Succeeded", "restoredTo": tgt["name"], "slot": slot or "production",
                                                                               "functions": sorted(funcs), "appSettings": len(app), "connectionStrings": len(conn)}})


def app_ops(state, rec, rest, method, payload):
    """sites/{s}/backups[...] , listbackups, backup, discoverbackup. ``rest`` = tokens after the site name. -> response or None."""
    r0 = rest[0].lower()
    if r0 == "config":
        return None
    backups = rec.setdefault("_backups", {})
    if r0 == "backup" and method == "POST" and len(rest) == 1:
        b, e = app_take_backup(state, rec, payload)
        return e or _ok(app_backup_view(rec["id"], b))
    if r0 == "listbackups" and method == "POST":
        return _ok({"value": [app_backup_view(rec["id"], b) for b in reversed(list(backups.values()))]})
    if r0 == "discoverbackup" and method == "POST":
        p = (payload or {}).get("properties") or {}
        target, e = _check_container(state, p.get("storageAccountUrl"))
        if e:
            return e
        return _ok({"id": f"{rec['id']}/discoverbackup", "name": "discoverbackup", "properties": {"blobName": p.get("blobName"), "storageAccountUrl": p.get("storageAccountUrl", "").split("?")[0],
                                                                                                  "operationType": "Default", "overwrite": False}})
    if r0 != "backups":
        return None
    if len(rest) == 1:
        if method == "GET":
            return _ok({"value": [app_backup_view(rec["id"], b) for b in reversed(list(backups.values()))]})
        if method == "POST":
            b, e = app_take_backup(state, rec, payload)
            return e or _ok(app_backup_view(rec["id"], b))
        return _err(405, "MethodNotAllowed", "Collection supports GET/POST only.")
    b = backups.get(rest[1])
    if b is None:
        return _err(404, "NotFound", f"Backup '{rest[1]}' was not found.")
    if len(rest) == 2:
        if method == "GET":
            return _ok(app_backup_view(rec["id"], b))
        if method == "DELETE":
            parts = None
            if b.get("storageAccountUrl"):
                m = re.fullmatch(r"https://([a-z0-9]+)\.blob\.core\.windows\.net/([a-z0-9-]+)", b["storageAccountUrl"])
                if m and BLOB["store"] is not None:
                    _blob.dispatch(BLOB["store"], "DELETE", f"/{m.group(2)}/{b['blobName']}", {}, {}, b"", account=m.group(1))
            backups.pop(rest[1], None)
            return _ok(None, 200)
        return _err(405, "MethodNotAllowed", f"{method} not allowed.")
    if len(rest) == 3 and rest[2].lower() == "restore" and method == "POST":
        return app_restore(state, rec, b, payload)
    return _err(404, "ResourceTypeNotSupported", f"backups/{'/'.join(rest[1:])} is not supported.")


# ═══════════════════════════ VM boot diagnostics ═══════════════════════════════════════════
VM_T = "microsoft.compute/virtualmachines"
GUEST_LOG = {"fn": None}          # host-injected: fn(vm_record) -> str | None  (offline appliance: the container's real dmesg)


def _png(width=640, height=480, rgb=(24, 28, 36)):
    import struct
    import zlib
    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))

    def chunk(t, d):
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def boot_diag_handles(namespace, chain):
    return namespace.lower() == "microsoft.compute" and len(chain) == 3 and chain[0].lower() == "virtualmachines" and chain[2].lower() == "retrievebootdiagnosticsdata"


def boot_diag(state, method, sub, rg, chain, query):
    """POST .../virtualMachines/{vm}/retrieveBootDiagnosticsData -> serial log + screenshot blob URIs (written to the vyomibootdiag account)."""
    if method != "POST":
        return _err(405, "MethodNotAllowed", "Use POST.")
    if rg is None:
        return _err(400, "InvalidRequest", "A VM path needs a resource group.")
    rid = f"/subscriptions/{sub}/resourceGroups/{rg}/providers/Microsoft.Compute/virtualMachines/{chain[1]}"
    vm = state.get(rid.lower())
    if vm is None:
        return _err(404, "ResourceNotFound", f"The Resource 'Microsoft.Compute/virtualMachines/{chain[1]}' under resource group '{rg}' was not found.")
    bd = (((vm.get("properties") or {}).get("diagnosticsProfile") or {}).get("bootDiagnostics") or {})
    if not bd.get("enabled"):
        return _err(400, "BootDiagnosticsNotEnabled", f"Boot diagnostics is not enabled for virtual machine '{vm['name']}'. Enable it in Configuration or create the VM with diagnosticsProfile.bootDiagnostics.enabled.")
    sas_h = (query or {}).get("sasUriExpirationTimeInMinutes")
    if sas_h is not None and not (str(sas_h).isdigit() and 1 <= int(sas_h) <= 1440):
        return _err(400, "InvalidParameter", "sasUriExpirationTimeInMinutes must be between 1 and 1440.")
    vmid = (vm.get("properties") or {}).get("vmId") or str(uuid.uuid5(uuid.NAMESPACE_URL, vm["id"].lower()))
    guest = None
    try:
        guest = GUEST_LOG["fn"](vm) if GUEST_LOG["fn"] else None
    except Exception:
        guest = None
    state_txt = ((vm.get("properties") or {}).get("instanceView") or {}).get("powerState") or (vm.get("properties") or {}).get("provisioningState")
    if guest:
        log, source = guest, "guest"
    else:
        log = (f"[vyomi] Platform log for {vm['name']} (vmId {vmid})\n[vyomi] provisioningState={(vm.get('properties') or {}).get('provisioningState')} powerState={state_txt}\n"
               f"[vyomi] created {vm.get('_created') or 'unknown'}\n[vyomi] No guest console is reachable on this substrate; this file holds Vyomi's own lifecycle record, not the guest's serial output.\n")
        source = "platform"
    cont = f"bootdiagnostics-{re.sub(r'[^a-z0-9]', '', vm['name'].lower())[:10]}-{vmid}"
    art_log = _art_put_acct("vyomibootdiag", cont, f"{vm['name']}.{vmid}.serialconsole.log", log.encode(), "text/plain")
    art_png = _art_put_acct("vyomibootdiag", cont, f"{vm['name']}.{vmid}.screenshot.png", _png(), "image/png")
    exp = _now(0, int(sas_h or 60) * 60)
    base = f"https://vyomibootdiag.blob.core.windows.net/{cont}"
    sas = f"?sv=2022-11-02&se={exp[:19]}Z&sp=r&sig=vyomi"
    return _ok({"consoleScreenshotBlobUri": f"{base}/{vm['name']}.{vmid}.screenshot.png{sas}", "serialConsoleLogBlobUri": f"{base}/{vm['name']}.{vmid}.serialconsole.log{sas}",
                "properties": {"serialLogSource": source, "screenshotIsPlaceholder": True, "stored": bool(art_log and art_png)}})


def _art_put_acct(account, container, path, data, ctype):
    bs = BLOB["store"]
    if bs is None:
        return None
    key = f"{account}/{container}"
    if not bs.container_exists(key):
        bs.create_container(key)
    r = _blob.dispatch(bs, "PUT", f"/{container}/{path}", {}, {"x-ms-blob-type": "BlockBlob", "content-type": ctype}, data, account=account)
    return None if r.status >= 300 else {"container": container, "path": path, "account": account}


# ═══════════════════════ Azure Blobs + Azure Disks datasources, Resource Guard ═══════════════════════
_PG_MSG = ("The PostgreSQL datasource is not available: Vyomi has no Azure Database for PostgreSQL server model, so there is nothing "
           f"to protect. This engine protects {', '.join(SUPPORTED_DS)}.")


def _art_purge(rp):
    """Remove every artifact object a recovery point / checkpoint owns (blob + disk captures own several)."""
    for a in (rp.get("_artifacts") or []) + ([rp["_artifact"]] if rp.get("_artifact") else []):
        _art_del(a)


def _norm_loc(x):
    return str(x or "").lower().replace(" ", "")


def _vault_container(vault):
    return "dp-" + re.sub(r"[^a-z0-9-]", "-", vault["name"].lower())


def _in_scope(scope, target):
    s, t = scope.lower().rstrip("/"), target.lower()
    return s in ("", "/") or t == s or t.startswith(s + "/")


def _has_role(state, principal, role, target):
    guid = role[0]
    for r in state.values():
        if not isinstance(r, dict) or str(r.get("_type", "")).lower() != "microsoft.authorization/roleassignments":
            continue
        p = r.get("properties") or {}
        if str(p.get("principalId", "")).lower() != str(principal).lower() or not str(p.get("roleDefinitionId", "")).lower().endswith(guid):
            continue
        scope = p.get("scope") or r.get("id", "").lower().split("/providers/microsoft.authorization/roleassignments/")[0]
        if _in_scope(scope, target):
            return True
    return False


def _need_role(state, vault, role, target, label):
    pid = (vault.get("identity") or {}).get("principalId")
    if not pid:
        return _err(400, "UserErrorSystemIdentityRequired", f"Vault '{vault['name']}' has no system-assigned identity; enable it and grant '{role[1]}' on {label}.")
    if not _has_role(state, pid, role, target):
        return _err(400, "UserErrorMissingRequiredPermissions",
                    f"The vault's managed identity ({pid}) lacks the '{role[1]}' role on {label} '{target}'. Assign it before configuring or restoring backups.")
    return None


# ── policy validation ──────────────────────────────────────────────────────────────────
def _retention_rules(p):
    rules = p.get("policyRules")
    if not isinstance(rules, list) or not rules:
        return None, None, "policyRules must contain the Default AzureRetentionRule (and, for vaulted backup, an AzureBackupRule)."
    names = [r.get("name") for r in rules]
    if len(set(names)) != len(names):
        return None, None, "policyRules names must be unique."
    ret = [r for r in rules if r.get("objectType") == "AzureRetentionRule"]
    bk = [r for r in rules if r.get("objectType") == "AzureBackupRule"]
    if len(ret) + len(bk) != len(rules):
        return None, None, "policyRules may only contain AzureBackupRule and AzureRetentionRule."
    if not any(r.get("isDefault") and r.get("name") == "Default" for r in ret):
        return None, None, "A policy needs a retention rule named 'Default' with isDefault true."
    return ret, bk, None


def _lifecycle_days(r, stores, limit_by_store):
    for lc in r.get("lifecycles") or []:
        d = (lc.get("deleteAfter") or {}).get("duration")
        if _iso_dur(d) is None:
            return f"Retention duration '{d}' is not a valid ISO-8601 duration (P7D, P4W, P3M, P1Y)."
        store = (lc.get("sourceDataStore") or {}).get("dataStoreType")
        if store not in stores:
            return f"sourceDataStore.dataStoreType must be one of {', '.join(stores)}."
        lo, hi = limit_by_store[store]
        if not lo <= _dur_days(d) <= hi:
            return f"{store.replace('Store', '')} retention must be between {lo} and {hi} days."
    return None


def _schedule_ok(r, allowed):
    sched = ((r.get("trigger") or {}).get("schedule") or {}).get("repeatingTimeIntervals") or []
    if not sched:
        return f"Backup rule '{r.get('name')}' needs trigger.schedule.repeatingTimeIntervals."
    for iv in sched:
        m = re.fullmatch(r"R/(\d{4}-\d\d-\d\dT[\d:.]+(?:Z|[+-]\d\d:\d\d))/(PT\d+H|P\d+[DW])", iv)
        if not m or m.group(2) not in allowed:
            return f"Schedule '{iv}' is not supported; use R/<start>/<interval> with interval one of {', '.join(allowed)}."
    return None


def _validate_blob_policy(p):
    ret, bk, bad = _retention_rules(p)
    if bad:
        return bad
    limits = {"OperationalStore": (1, 360), "VaultStore": (1, 3650)}
    vault_used = False
    for r in ret:
        bad = _lifecycle_days(r, ("OperationalStore", "VaultStore"), limits)
        if bad:
            return bad
        stores = {(lc.get("sourceDataStore") or {}).get("dataStoreType") for lc in r.get("lifecycles") or []}
        vault_used = vault_used or "VaultStore" in stores
        if r.get("isDefault") and r.get("name") == "Default" and not r.get("lifecycles"):
            return "The Default retention rule needs at least one lifecycle."
    dflt = next(r for r in ret if r.get("name") == "Default")
    if "OperationalStore" not in {(lc.get("sourceDataStore") or {}).get("dataStoreType") for lc in dflt.get("lifecycles") or []} and not bk:
        return "A blob policy needs operational retention (Default rule, OperationalStore) and/or a vaulted AzureBackupRule."
    if vault_used and not bk:
        return "VaultStore retention needs an AzureBackupRule (vaulted backup schedule)."
    if bk and not vault_used:
        return "A vaulted AzureBackupRule needs a retention rule with sourceDataStore VaultStore."
    if len(bk) > 1:
        return "A blob policy supports a single vaulted AzureBackupRule."
    names = [r.get("name") for r in ret]
    for r in bk:
        if (r.get("backupParameters") or {}).get("backupType") != "Discrete":
            return f"Blob backup rule '{r.get('name')}' needs backupParameters.backupType Discrete."
        if (r.get("dataStore") or {}).get("dataStoreType") != "VaultStore":
            return f"Blob backup rule '{r.get('name')}' must target dataStore VaultStore (operational backup is continuous and has no backup rule)."
        bad = _schedule_ok(r, ("P1D", "P1W", "P7D"))
        if bad:
            return bad
        for tc in (r.get("trigger") or {}).get("taggingCriteria") or []:
            if (tc.get("tagInfo") or {}).get("tagName") not in names:
                return f"taggingCriteria tag '{(tc.get('tagInfo') or {}).get('tagName')}' has no matching retention rule."
    return None


def _validate_disk_policy(p):
    ret, bk, bad = _retention_rules(p)
    if bad:
        return bad
    for r in ret:
        bad = _lifecycle_days(r, ("OperationalStore",), {"OperationalStore": (1, 450)})
        if bad:
            return bad
    if len(bk) != 1:
        return "A disk policy needs exactly one AzureBackupRule (the snapshot schedule)."
    r = bk[0]
    if (r.get("backupParameters") or {}).get("backupType") != "Incremental":
        return f"Disk backup rule '{r.get('name')}' needs backupParameters.backupType Incremental."
    if (r.get("dataStore") or {}).get("dataStoreType") != "OperationalStore":
        return f"Disk backup rule '{r.get('name')}' must target dataStore OperationalStore (snapshots live in the snapshot resource group)."
    bad = _schedule_ok(r, tuple(f"PT{h}H" for h in DISK_INTERVAL_HOURS))
    if bad:
        return bad + " Disk snapshots run every 1, 2, 4, 6, 8, 12 or 24 hours."
    names = [x.get("name") for x in ret]
    for tc in (r.get("trigger") or {}).get("taggingCriteria") or []:
        if (tc.get("tagInfo") or {}).get("tagName") not in names:
            return f"taggingCriteria tag '{(tc.get('tagInfo') or {}).get('tagName')}' has no matching retention rule."
    return None


def _policy_kind(pol):
    """'blob-vaulted' | 'blob-operational' | 'blob-both' | 'disk' | 'aks'."""
    dts = pol["properties"].get("datasourceTypes")
    if dts == [DISK_DS]:
        return "disk"
    if dts != [BLOB_DS]:
        return "aks"
    has_bk = any(r.get("objectType") == "AzureBackupRule" for r in pol["properties"]["policyRules"])
    has_op = any(lc.get("sourceDataStore", {}).get("dataStoreType") == "OperationalStore"
                 for r in pol["properties"]["policyRules"] if r.get("objectType") == "AzureRetentionRule" for lc in r.get("lifecycles") or [])
    return "blob-both" if has_bk and has_op else ("blob-vaulted" if has_bk else "blob-operational")


def _retention_days(pol, tag, store):
    for r in pol["properties"]["policyRules"]:
        if r.get("objectType") == "AzureRetentionRule" and r.get("name") == tag:
            for lc in r.get("lifecycles") or []:
                if (lc.get("sourceDataStore") or {}).get("dataStoreType") == store:
                    return _dur_days(lc["deleteAfter"]["duration"])
    return None


# ── backup instances ────────────────────────────────────────────────────────────────────
def _blob_containers_of(acct):
    bs = BLOB["store"]
    if bs is None:
        return []
    pre = acct.lower() + "/"
    return sorted(k[len(pre):] for k in bs.containers if k.startswith(pre))


def _build_instance(state, sub, vault, iid, rec, p, di):
    """Validate a blob/disk backup instance like the RP. Returns (props, None) or (None, error response)."""
    ds = di.get("datasourceType")
    src = state.get(str(di.get("resourceID") or "").lower())
    want_t = STORAGE_T if ds == BLOB_DS else DISK_T
    if ds == BLOB_DS:
        sset = p.get("dataSourceSetInfo") or {}
        if sset and str(sset.get("resourceID", "")).lower() != str(di.get("resourceID", "")).lower():
            return None, _err(400, "UserErrorInvalidDatasourceSet", "dataSourceSetInfo.resourceID must be the storage account of the datasource.")
    if src is None or str(src.get("_type", "")).lower() != want_t:
        return None, _err(404, "UserErrorDatasourceNotFound", f"The datasource '{di.get('resourceID')}' was not found.")
    if _norm_loc(src.get("location")) != _norm_loc(vault.get("location")):
        return None, _err(400, "UserErrorDatasourceLocationMismatch",
                          f"The {'storage account' if ds == BLOB_DS else 'disk'} is in '{src.get('location')}' but the vault is in '{vault.get('location')}'; backup is same-region only.")
    pid = str((p.get("policyInfo") or {}).get("policyId") or "")
    pol = state.get(pid.lower())
    if pol is None or pol.get("_kind") != "policy" or not pid.lower().startswith(vault["id"].lower() + "/backuppolicies/"):
        return None, _err(404, "UserErrorPolicyNotFound", f"The backup policy '{pid}' was not found in vault '{vault['name']}'.")
    if pol["properties"].get("datasourceTypes") != [ds]:
        return None, _err(400, "UserErrorPolicyDatasourceMismatch", f"Policy '{pol['name']}' protects {pol['properties'].get('datasourceTypes')}, not '{ds}'.")
    for r2 in state.values():
        if isinstance(r2, dict) and r2.get("_kind") == "dpinstance" and r2["properties"]["dataSourceInfo"]["resourceID"].lower() == src["id"].lower() \
                and r2["id"].lower() != iid.lower() and (ds == DISK_DS or r2["properties"]["dataSourceInfo"].get("datasourceType") == BLOB_DS):
            return None, _err(409, "UserErrorDatasourceAlreadyProtected", f"'{src['name']}' is already protected by backup instance '{r2['name']}'.")
    pparams = (p.get("policyInfo") or {}).get("policyParameters") or {}
    kind = _policy_kind(pol)
    policy_params = {}
    if ds == BLOB_DS:
        kindv = (src.get("kind") or "StorageV2")
        if kindv not in ("StorageV2", "BlockBlobStorage"):
            return None, _err(400, "UserErrorUnsupportedStorageAccount", f"Storage account kind '{kindv}' does not support blob backup; use StorageV2 or BlockBlobStorage.")
        bad = _need_role(state, vault, ROLE_BLOB, src["id"], "storage account")
        if bad:
            return None, bad
        lst = pparams.get("backupDatasourceParametersList") or []
        conts = []
        if lst:
            if lst[0].get("objectType") != "BlobBackupDatasourceParameters":
                return None, _err(400, "UserErrorInvalidDatasourceParameters", "backupDatasourceParametersList[0].objectType must be BlobBackupDatasourceParameters.")
            conts = list(lst[0].get("containersList") or [])
        if kind in ("blob-vaulted", "blob-both"):
            if not conts:
                return None, _err(400, "UserErrorContainersListRequired", "Vaulted blob backup needs BlobBackupDatasourceParameters.containersList with at least one container.")
            have = set(_blob_containers_of(src["name"]))
            for c in conts:
                if c not in have:
                    return None, _err(400, "UserErrorContainerNotFound", f"Container '{c}' does not exist in storage account '{src['name']}'.")
            if len(set(conts)) != len(conts):
                return None, _err(400, "UserErrorDuplicateContainer", "containersList contains duplicates.")
        if kind in ("blob-operational", "blob-both"):
            miss = _operational_prereqs(state, src)
            if miss:
                return None, _err(400, "UserErrorOperationalBackupPrerequisitesNotMet",
                                  f"Operational backup of '{src['name']}' needs {', '.join(miss)} enabled on the storage account (blob service properties).")
        policy_params = {"backupDatasourceParametersList": [{"objectType": "BlobBackupDatasourceParameters", "containersList": conts}]} if conts else {}
    else:
        if (src.get("sku") or {}).get("name") in ("UltraSSD_LRS", "PremiumV2_LRS"):
            return None, _err(400, "UserErrorUnsupportedDisk", f"Azure Disk Backup does not support {(src.get('sku') or {}).get('name')} disks.")
        dsp = (pparams.get("dataStoreParametersList") or [{}])[0]
        rgid = str(dsp.get("resourceGroupId") or "")
        if dsp.get("objectType") != "AzureOperationalStoreParameters" or dsp.get("dataStoreType") != "OperationalStore" or not rgid:
            return None, _err(400, "UserErrorSnapshotResourceGroupRequired",
                              "Disk backup needs policyParameters.dataStoreParametersList[0] = {objectType: AzureOperationalStoreParameters, dataStoreType: OperationalStore, resourceGroupId}.")
        rgrec = state.get(rgid.lower())
        if rgrec is None or not rgid.lower().startswith(f"/subscriptions/{sub}/resourcegroups/".lower()):
            return None, _err(400, "UserErrorSnapshotResourceGroupNotFound", f"The snapshot resource group '{rgid}' was not found in subscription '{sub}'.")
        bad = _need_role(state, vault, ROLE_DISK_READ, src["id"], "disk") or _need_role(state, vault, ROLE_SNAP, rgid, "snapshot resource group")
        if bad:
            return None, bad
        policy_params = {"dataStoreParametersList": [{"objectType": "AzureOperationalStoreParameters", "dataStoreType": "OperationalStore", "resourceGroupId": rgid}]}
    props = {"friendlyName": p.get("friendlyName") or src["name"], "objectType": "BackupInstance",
             "dataSourceInfo": {"objectType": "Datasource", "resourceID": src["id"], "resourceName": src["name"], "resourceType": ds,
                                "resourceUri": src["id"], "resourceLocation": src.get("location"), "datasourceType": ds},
             "policyInfo": {"policyId": pol["id"], "policyParameters": policy_params},
             "currentProtectionState": (rec or {}).get("properties", {}).get("currentProtectionState", "ProtectionConfigured"),
             "protectionStatus": {"status": "ProtectionConfigured"}, "provisioningState": "Succeeded"}
    if ds == BLOB_DS:
        props["dataSourceSetInfo"] = {"objectType": "DatasourceSet", "resourceID": src["id"], "resourceName": src["name"], "resourceType": "Microsoft.Storage/storageAccounts",
                                      "resourceLocation": src.get("location"), "datasourceType": "Microsoft.Storage/storageAccounts/blobServices"}
    return props, None


def _blob_service(state, acct_rec):
    return state.get(f"{acct_rec['id']}/blobServices/default".lower()) or {}


def _operational_prereqs(state, acct_rec):
    pr = (_blob_service(state, acct_rec).get("properties") or {})
    miss = []
    if not (pr.get("deleteRetentionPolicy") or {}).get("enabled"):
        miss.append("blob soft delete")
    if not (pr.get("containerDeleteRetentionPolicy") or {}).get("enabled"):
        miss.append("container soft delete")
    if not pr.get("isVersioningEnabled"):
        miss.append("blob versioning")
    if not (pr.get("changeFeed") or {}).get("enabled"):
        miss.append("change feed")
    if not (pr.get("restorePolicy") or {}).get("enabled"):
        miss.append("point-in-time restore")
    return miss


def _dp_instance_put(state, sub, vault, name, iid, rec, p, di):
    props, bad = _build_instance(state, sub, vault, iid, rec, p, di)
    if bad:
        return bad
    new = {"id": iid, "name": name, "type": f"{DP}/backupVaults/backupInstances", "properties": props, "_kind": "dpinstance", "_sub": sub}
    state[iid.lower()] = new
    if rec is None:
        _job(state, vault, new, "ConfigureBackup", "Completed")
        pol = state.get(props["policyInfo"]["policyId"].lower())
        if _policy_kind(pol) in ("blob-operational", "blob-both"):
            _checkpoint(state, vault, new, "configure")           # the continuous-protection baseline
    return _ok(_view(new), 200 if rec else 201)


def _validate_for_backup(state, sub, vault, payload):
    bi = ((payload or {}).get("backupInstance") or {})
    di = bi.get("dataSourceInfo") or {}
    if str(di.get("datasourceType") or "").lower().startswith(PG_DS_PREFIX):
        return _err(400, "UserErrorUnsupportedDatasourceType", _PG_MSG)
    if di.get("datasourceType") not in (BLOB_DS, DISK_DS):
        return _ok({"objectType": "OperationJobExtendedInfo", "jobId": None})
    props, bad = _build_instance(state, sub, vault, f"{vault['id']}/backupInstances/__validate__", None, bi, di)
    return bad or _ok({"objectType": "OperationJobExtendedInfo", "jobId": None}, 200)


# ── capture ─────────────────────────────────────────────────────────────────────────────
def _capture_blobs(state, acct_rec, conts):
    """REAL capture: container properties + every blob's bytes written as separate objects into the artifact account. Returns (manifest, artifacts)."""
    bs = BLOB["store"]
    if bs is None:
        raise RuntimeError("no Blob store")
    acct = acct_rec["name"].lower()
    manifest, total = [], 0
    for c in conts:
        key = f"{acct}/{c}"
        if not bs.container_exists(key):
            raise KeyError(f"Container '{c}' no longer exists.")
        cm = bs.containers.get(key) or {}
        blobs = []
        for bn, e in sorted(bs.container_blobs(key).items()):
            data = _blob._entry_bytes(bs, key, bn, e)
            total += len(data)
            if total > MAX_CAPTURE_BYTES:
                raise OverflowError(f"Capture exceeds the {MAX_CAPTURE_BYTES // (1024 * 1024)} MiB per-recovery-point limit.")
            blobs.append({"name": bn, "size": len(data), "contentType": e.get("content_type"), "metadata": dict(e.get("metadata") or {}),
                          "accessTier": e.get("access_tier"), "md5": e.get("md5"), "blobType": e.get("blob_type", "BlockBlob"), "_data": data})
        manifest.append({"name": c, "publicAccess": cm.get("public_access", ""), "blobs": blobs})
    return manifest, total


def _store_capture(vault, inst, rpid, manifest):
    cont = _vault_container(vault)
    arts = []
    for ci, c in enumerate(manifest):
        for bi, b in enumerate(c["blobs"]):
            a = _art_put(cont, f"{inst['name']}/{rpid}/data/{ci}/{bi}", b.pop("_data"), "application/octet-stream")
            if a is None:
                raise RuntimeError("The artifact could not be written to the Blob store.")
            b["artifact"] = a
            arts.append(a)
    return arts


def _read_capture(rp):
    doc = json.loads(_art_get(rp.get("_artifact")) or "null")
    return doc


def _blob_backup(state, vault, inst, pol, tag, store, trigger):
    """One blob capture -> a recovery point (vaulted) or checkpoint (operational). Returns the record."""
    src = state.get(inst["properties"]["dataSourceInfo"]["resourceID"].lower())
    if store == "VaultStore":
        lst = inst["properties"]["policyInfo"]["policyParameters"].get("backupDatasourceParametersList") or [{}]
        conts = lst[0].get("containersList") or []
    else:
        conts = _blob_containers_of(src["name"])
    rpid = uuid.uuid4().hex
    manifest, total = _capture_blobs(state, src, conts)
    arts = _store_capture(vault, inst, rpid, manifest)
    doc = {"kind": "blob", "account": src["name"], "accountId": src["id"], "store": store, "takenAt": _now(), "trigger": trigger, "containers": manifest}
    cont = _vault_container(vault)
    man = _art_put(cont, f"{inst['name']}/{rpid}/manifest.json", doc)
    if man is None:
        for a in arts:
            _art_del(a)
        raise RuntimeError("The manifest could not be written to the Blob store.")
    days = _retention_days(pol, tag, store) or 30
    counts = {"containers": len(manifest), "blobs": sum(len(c["blobs"]) for c in manifest)}
    t = _now()
    props = {"objectType": "AzureBackupDiscreteRecoveryPoint", "recoveryPointTime": t, "recoveryPointType": "Full" if store == "VaultStore" else "Continuous",
             "friendlyName": f"{src['name']}-{rpid[:8]}", "policyName": pol["name"], "retentionTagName": tag, "expiryTime": _now(days),
             "recoveryPointDataStoresDetails": [{"type": "VaultStore" if store == "VaultStore" else "OperationalStore", "id": rpid, "creationTime": t, "expiryTime": _now(days)}],
             "sizeBytes": total, "objectCounts": counts, "artifact": man["path"]}
    kind = "recoverypoints" if store == "VaultStore" else "checkpoints"
    rec = {"id": f"{inst['id']}/{kind}/{rpid}", "name": rpid, "type": f"{DP}/backupVaults/backupInstances/recoveryPoints", "properties": props,
           "_kind": "dprp", "_artifact": man, "_artifacts": arts}
    state[rec["id"].lower()] = rec
    return rec, total


def _checkpoint(state, vault, inst, trigger):
    pol = state.get(inst["properties"]["policyInfo"]["policyId"].lower())
    try:
        rec, total = _blob_backup(state, vault, inst, pol, "Default", "OperationalStore", trigger)
    except (KeyError, OverflowError, RuntimeError) as e:
        _job(state, vault, inst, "Backup", "Failed", error=("UserErrorBackupFailed", str(e).strip("'\"")))
        return None
    _job(state, vault, inst, "Backup", "Completed", {"recoveryPointId": rec["name"], "operational": True, "blobCount": rec["properties"]["objectCounts"]["blobs"]})
    inst["properties"]["protectionStatus"] = {"status": "ProtectionConfigured", "lastBackupTime": rec["properties"]["recoveryPointTime"]}
    return rec


def _disk_backup(state, vault, inst, pol, tag):
    disk = state.get(inst["properties"]["dataSourceInfo"]["resourceID"].lower())
    rpid = uuid.uuid4().hex
    rgid = inst["properties"]["policyInfo"]["policyParameters"]["dataStoreParametersList"][0]["resourceGroupId"]
    doc = {"kind": "disk", "diskId": disk["id"], "snapshotResourceGroupId": rgid, "takenAt": _now(),
           "disk": json.loads(json.dumps({k: v for k, v in disk.items() if not k.startswith("_") or k in ("_type", "_sub", "_rg")})),
           "blocks": "not-modelled"}
    art = _art_put(_vault_container(vault), f"{inst['name']}/{rpid}.json", doc)
    if art is None:
        raise RuntimeError("The artifact could not be written to the Blob store.")
    days = _retention_days(pol, tag, "OperationalStore") or 7
    t = _now()
    snap = f"{rgid}/providers/Microsoft.Compute/snapshots/ase_{disk['name']}_{rpid[:12]}"
    props = {"objectType": "AzureBackupDiscreteRecoveryPoint", "recoveryPointTime": t, "recoveryPointType": "Incremental", "friendlyName": f"{disk['name']}-{rpid[:8]}",
             "policyName": pol["name"], "retentionTagName": tag, "expiryTime": _now(days),
             "recoveryPointDataStoresDetails": [{"type": "Snapshot", "id": snap, "creationTime": t, "expiryTime": _now(days)}],
             "sizeBytes": len(json.dumps(doc)), "diskSizeGB": (disk.get("properties") or {}).get("diskSizeGB"), "artifact": art["path"]}
    rec = {"id": f"{inst['id']}/recoveryPoints/{rpid}", "name": rpid, "type": f"{DP}/backupVaults/backupInstances/recoveryPoints", "properties": props,
           "_kind": "dprp", "_artifact": art, "_artifacts": []}
    state[rec["id"].lower()] = rec
    return rec, props["sizeBytes"]


def _dp_adhoc(state, vault, inst, payload):
    ds = inst["properties"]["dataSourceInfo"]["resourceID"]
    src = state.get(ds.lower())
    if src is None:
        _job(state, vault, inst, "OnDemandBackup", "Failed", error=("UserErrorDatasourceNotFound", "The datasource no longer exists."))
        return _err(404, "UserErrorDatasourceNotFound", "The datasource no longer exists.")
    pol = state.get(inst["properties"]["policyInfo"]["policyId"].lower())
    kind = _policy_kind(pol)
    if kind == "blob-operational":
        return _err(400, "UserErrorAdhocBackupNotSupported", "Operational blob backup is continuous; on-demand backups are supported only for vaulted policies.")
    opt = (payload or {}).get("backupRuleOptions") or {}
    rules = {r["name"]: r for r in pol["properties"]["policyRules"]}
    bkrules = [n for n, r in rules.items() if r.get("objectType") == "AzureBackupRule"]
    rule = opt.get("ruleName") or (bkrules[0] if bkrules else None)
    if rule not in rules or rules[rule].get("objectType") != "AzureBackupRule":
        return _err(400, "UserErrorBackupRuleNotFound", f"The policy has no backup rule '{rule}'.")
    tag = (opt.get("triggerOption") or {}).get("retentionTagOverride") or "Default"
    if not any(r.get("objectType") == "AzureRetentionRule" and r["name"] == tag for r in rules.values()):
        return _err(400, "UserErrorRetentionTagNotFound", f"The policy has no retention rule '{tag}'.")
    store = "OperationalStore" if kind == "disk" else "VaultStore"
    if _retention_days(pol, tag, store) is None:
        return _err(400, "UserErrorRetentionTagNotFound", f"Retention rule '{tag}' has no {store} lifecycle.")
    try:
        rec, total = _disk_backup(state, vault, inst, pol, tag) if kind == "disk" else _blob_backup(state, vault, inst, pol, tag, "VaultStore", "OnDemand")
    except (KeyError, OverflowError, RuntimeError) as e:
        msg = str(e).strip("'\"")
        _job(state, vault, inst, "OnDemandBackup", "Failed", error=("UserErrorBackupFailed", msg))
        return _err(400, "UserErrorBackupFailed", msg)
    _job(state, vault, inst, "Backup", "Completed", {"recoveryPointId": rec["name"], "sizeBytes": total})
    inst["properties"]["protectionStatus"] = {"status": "ProtectionConfigured", "lastBackupTime": rec["properties"]["recoveryPointTime"]}
    return _ok({"objectType": "OperationJobExtendedInfo", "jobId": state_job_id(state, vault), "recoveryPointId": rec["name"]}, 202)


def _time_ranges(state, vault, inst, payload):
    pol = state.get(inst["properties"]["policyInfo"]["policyId"].lower())
    if inst["properties"]["dataSourceInfo"].get("datasourceType") != BLOB_DS or _policy_kind(pol) not in ("blob-operational", "blob-both"):
        return _err(400, "UserErrorNoContinuousBackup", "findRestorableTimeRanges applies to blob instances with operational (continuous) protection.")
    if (payload or {}).get("sourceDataStoreType") not in ("OperationalStore", None):
        return _err(400, "UserErrorInvalidDataStore", "sourceDataStoreType must be OperationalStore.")
    _expire(state, vault, inst)
    cps = sorted(_kids(state, inst["id"], "checkpoints"), key=lambda x: x["properties"]["recoveryPointTime"])
    rngs = [{"startTime": cps[0]["properties"]["recoveryPointTime"], "endTime": _now(), "objectType": "RestorableTimeRange"}] if cps else []
    return _ok({"objectType": "AzureBackupFindRestorableTimeRangesResponseResource", "properties": {"restorableTimeRanges": rngs, "objectType": "AzureBackupFindRestorableTimeRangesResponse"}})


# ── restore ─────────────────────────────────────────────────────────────────────────────
def _range_match(crit, container, blob):
    """True when container/blob is inside the item-level restore criteria."""
    if not crit:
        return True
    ok_any = False
    for c in crit:
        ot = c.get("objectType")
        if ot == "RangeBasedItemLevelRestoreCriteria":
            lo, hi = c.get("minMatchingValue") or "", c.get("maxMatchingValue")
            key = f"{container}/{blob}" if ("/" in lo or "/" in str(hi or "")) else container
            ok_any = ok_any or (key >= lo and (hi is None or key < hi))
        elif ot == "ItemPathBasedRestoreCriteria":
            if (c.get("itemPath") or "").strip("/") != container:
                continue
            pre = c.get("subItemPathPrefix") or []
            ok_any = ok_any or (not pre or any(blob.startswith(x) for x in pre))
    return ok_any


def _dp_restore(state, sub, vault, inst, payload, validate_only, arm_put):
    pl = (payload or {}).get("restoreRequestObject") or payload or {}
    ds = inst["properties"]["dataSourceInfo"]["datasourceType"]
    pol = state.get(inst["properties"]["policyInfo"]["policyId"].lower())
    kind = _policy_kind(pol)
    ot = pl.get("objectType")
    timebased = ot == "AzureBackupRecoveryTimeBasedRestoreRequest"
    if ot not in ("AzureBackupRecoveryPointBasedRestoreRequest", "AzureBackupRecoveryTimeBasedRestoreRequest"):
        return _err(400, "UserErrorInvalidRestoreRequest", "restoreRequestObject.objectType must be AzureBackupRecoveryPointBasedRestoreRequest or AzureBackupRecoveryTimeBasedRestoreRequest.")
    tgt = pl.get("restoreTargetInfo") or {}
    if tgt.get("objectType") not in ("RestoreTargetInfo", "ItemLevelRestoreTargetInfo"):
        return _err(400, "UserErrorInvalidRestoreTarget", "restoreTargetInfo.objectType must be RestoreTargetInfo or ItemLevelRestoreTargetInfo.")
    if tgt.get("recoveryOption") != "FailIfExists":
        return _err(400, "UserErrorInvalidRecoveryOption", "recoveryOption must be FailIfExists.")
    if timebased:
        if ds != BLOB_DS or kind not in ("blob-operational", "blob-both"):
            return _err(400, "UserErrorTimeBasedRestoreNotSupported", "Time-based restore applies to blob instances with operational (continuous) protection.")
        want_t = _parse_ts(pl.get("recoveryPointTime"))
        if want_t is None:
            return _err(400, "UserErrorInvalidRecoveryPointTime", "recoveryPointTime must be an ISO-8601 timestamp.")
        _expire(state, vault, inst)
        cps = sorted(_kids(state, inst["id"], "checkpoints"), key=lambda x: x["properties"]["recoveryPointTime"])
        if not cps or want_t < _parse_ts(cps[0]["properties"]["recoveryPointTime"]) or want_t > _parse_ts(_now(delta_s=5)):
            return _err(400, "UserErrorRestoreTimeOutOfRange", "recoveryPointTime is outside the restorable time ranges (see findRestorableTimeRanges).")
        rp = [c for c in cps if _parse_ts(c["properties"]["recoveryPointTime"]) <= want_t][-1]
    else:
        rpid = pl.get("recoveryPointId")
        rp = state.get(f"{inst['id']}/recoveryPoints/{rpid}".lower()) if rpid else None
        if rp is None:
            return _err(404, "UserErrorRecoveryPointNotFound", f"The recovery point '{rpid}' was not found.")
    di = tgt.get("datasourceInfo") or {}
    if ds == DISK_DS:
        return _restore_disk(state, sub, vault, inst, rp, tgt, di, validate_only, arm_put)
    # ── blobs ──
    target = state.get(str(di.get("resourceID") or "").lower())
    if target is None or str(target.get("_type", "")).lower() != STORAGE_T:
        return _err(404, "UserErrorTargetNotFound", "The target storage account was not found.")
    if di.get("datasourceType") not in (None, BLOB_DS):
        return _err(400, "UserErrorInvalidRestoreTarget", f"The target datasourceType must be {BLOB_DS}.")
    src_acct = inst["properties"]["dataSourceInfo"]["resourceID"].lower()
    if timebased and target["id"].lower() != src_acct:
        return _err(400, "UserErrorOperationalRestoreSameAccount", "Operational (point-in-time) blob restore is in place: the target must be the protected storage account. Use a vaulted recovery point to restore to another account.")
    if _norm_loc(target.get("location")) != _norm_loc(vault.get("location")):
        return _err(400, "UserErrorTargetLocationMismatch", f"The target account is in '{target.get('location')}' but the vault is in '{vault.get('location')}'.")
    bad = _need_role(state, vault, ROLE_BLOB, target["id"], "target storage account")
    if bad:
        return bad
    crit = tgt.get("restoreCriteria") or []
    if crit and tgt["objectType"] != "ItemLevelRestoreTargetInfo":
        return _err(400, "UserErrorInvalidRestoreTarget", "restoreCriteria is only valid with ItemLevelRestoreTargetInfo (container-range or prefix restore).")
    if tgt["objectType"] == "ItemLevelRestoreTargetInfo" and not crit:
        return _err(400, "UserErrorInvalidRestoreTarget", "ItemLevelRestoreTargetInfo needs restoreCriteria (RangeBasedItemLevelRestoreCriteria or ItemPathBasedRestoreCriteria).")
    for c in crit:
        if c.get("objectType") not in ("RangeBasedItemLevelRestoreCriteria", "ItemPathBasedRestoreCriteria"):
            return _err(400, "UserErrorInvalidRestoreCriteria", f"Unsupported restore criteria '{c.get('objectType')}'.")
    doc = _read_capture(rp)
    if not doc:
        return _err(500, "InternalError", "The recovery point artifact could not be read from the Blob store.")
    bs = BLOB["store"]
    tacct = target["name"].lower()
    plan, conflicts = [], []
    for c in doc["containers"]:
        for b in c["blobs"]:
            if not _range_match(crit, c["name"], b["name"]):
                continue
            plan.append((c["name"], b))
            ex = (bs.container_blobs(f"{tacct}/{c['name']}") if bs and bs.container_exists(f"{tacct}/{c['name']}") else {}).get(b["name"])
            if ex is not None and ex.get("md5") != b.get("md5") and not timebased:
                conflicts.append(f"{c['name']}/{b['name']}")
    if crit and not plan and not any(_range_match(crit, c["name"], "") for c in doc["containers"]):
        return _err(400, "UserErrorNothingToRestore", "The restore criteria match nothing in this recovery point.")
    if conflicts:
        return _err(409, "UserErrorRestoreConflict", f"FailIfExists: {len(conflicts)} blob(s) already exist in the target with different content: {', '.join(conflicts[:5])}.")
    if validate_only:
        return _ok({"objectType": "OperationJobExtendedInfo", "validated": True, "blobsToRestore": len(plan)})
    created, same, removed, failed = [], [], [], []
    done_c = set()
    for c in doc["containers"]:
        if not any(n == c["name"] for n, _ in plan) and not (crit and _range_match(crit, c["name"], "")) and crit:
            continue
        key = f"{tacct}/{c['name']}"
        if bs is not None and not bs.container_exists(key):
            r = _blob.dispatch(bs, "PUT", f"/{c['name']}", {"restype": "container"}, {"x-ms-blob-public-access": c.get("publicAccess") or ""} if c.get("publicAccess") else {}, b"", account=tacct, arm_state=state)
            if r.status >= 300:
                failed.append(f"container/{c['name']}: HTTP {r.status}")
                continue
        done_c.add(c["name"])
    for cname, b in plan:
        if cname not in done_c:
            continue
        data = _art_get(b.get("artifact"))
        if data is None:
            failed.append(f"{cname}/{b['name']}: artifact unreadable")
            continue
        ex = bs.container_blobs(f"{tacct}/{cname}").get(b["name"])
        if ex is not None and ex.get("md5") == b.get("md5"):
            same.append(f"{cname}/{b['name']}")
            continue
        hdrs = {"x-ms-blob-type": b.get("blobType") or "BlockBlob", "content-type": b.get("contentType") or "application/octet-stream"}
        if b.get("accessTier"):
            hdrs["x-ms-access-tier"] = b["accessTier"]
        for k, v in (b.get("metadata") or {}).items():
            hdrs["x-ms-meta-" + k] = v
        r = _blob.dispatch(bs, "PUT", f"/{cname}/{b['name']}", {}, hdrs, data, account=tacct, arm_state=state)
        (created if r.status < 300 else failed).append(f"{cname}/{b['name']}" if r.status < 300 else f"{cname}/{b['name']}: HTTP {r.status}")
    if timebased:                    # point-in-time restore reverts the scope: blobs created after the checkpoint are removed
        keep = {(cn, b["name"]) for cn, b in plan}
        for c in doc["containers"]:
            if c["name"] not in done_c:
                continue
            for bn in sorted(bs.container_blobs(f"{tacct}/{c['name']}")):
                if (c["name"], bn) not in keep and _range_match(crit, c["name"], bn):
                    r = _blob.dispatch(bs, "DELETE", f"/{c['name']}/{bn}", {}, {}, b"", account=tacct, arm_state=state)
                    (removed if r.status < 300 else failed).append(f"{c['name']}/{bn}")
    status = "Completed" if not failed else "CompletedWithWarnings"
    job = _job(state, vault, inst, "Restore", status, {"recoveryPointId": rp["name"], "created": created, "unchanged": same, "removed": removed, "failed": failed,
                                                        "targetAccount": target["name"]})
    return _ok({"objectType": "OperationJobExtendedInfo", "jobId": job["name"], "created": len(created), "unchanged": len(same), "removed": len(removed), "failed": failed}, 202)


def _restore_disk(state, sub, vault, inst, rp, tgt, di, validate_only, arm_put):
    if tgt.get("objectType") != "RestoreTargetInfo":
        return _err(400, "UserErrorInvalidRestoreTarget", "Disk restore takes restoreTargetInfo.objectType RestoreTargetInfo (item-level restore is not applicable).")
    rid = str(di.get("resourceID") or "")
    parts = [x for x in rid.split("/") if x]
    low = [x.lower() for x in parts]
    if len(parts) != 8 or low[0] != "subscriptions" or low[2] != "resourcegroups" or low[4] != "providers" or low[5] != "microsoft.compute" or low[6] != "disks":
        return _err(400, "UserErrorInvalidRestoreTarget", "datasourceInfo.resourceID must be /subscriptions/{sub}/resourceGroups/{rg}/providers/Microsoft.Compute/disks/{name}.")
    if parts[1].lower() != sub.lower():
        return _err(400, "UserErrorTargetSubscriptionMismatch", "The restored disk must be created in the vault's subscription.")
    if state.get(f"/subscriptions/{parts[1]}/resourceGroups/{parts[3]}".lower()) is None:
        return _err(404, "UserErrorTargetResourceGroupNotFound", f"Resource group '{parts[3]}' was not found.")
    if state.get(rid.lower()) is not None:
        return _err(409, "UserErrorTargetDiskExists", f"FailIfExists: the disk '{parts[7]}' already exists in resource group '{parts[3]}'.")
    loc = di.get("resourceLocation") or tgt.get("restoreLocation") or vault.get("location")
    if _norm_loc(loc) != _norm_loc(vault.get("location")):
        return _err(400, "UserErrorTargetLocationMismatch", f"The restored disk must be in the vault's region '{vault.get('location')}'.")
    doc = json.loads(_art_get(rp.get("_artifact")) or "null")
    if not doc:
        return _err(500, "InternalError", "The recovery point artifact could not be read from the Blob store.")
    bad = _need_role(state, vault, ("b50d9833-a0cb-478e-945f-707fcc997c13", "Disk Restore Operator"), f"/subscriptions/{sub}/resourceGroups/{parts[3]}", "target resource group")
    if bad:
        return bad
    d = doc["disk"]
    dp = d.get("properties") or {}
    src_alive = state.get(doc["diskId"].lower()) is not None
    cd = {"createOption": "Copy", "sourceResourceId": doc["diskId"]} if src_alive else {"createOption": "Empty"}
    body = {"location": vault["location"], "sku": d.get("sku") or {"name": "Standard_LRS"}, "tags": dict(d.get("tags") or {}, **{"vyomi:restoredFrom": rp["name"]}),
            "properties": {"creationData": cd, "diskSizeGB": dp.get("diskSizeGB") or 1}}
    if d.get("zones"):
        body["zones"] = d["zones"]
    if validate_only:
        return _ok({"objectType": "OperationJobExtendedInfo", "validated": True, "createOption": cd["createOption"]})
    if arm_put is None:
        return _err(500, "InternalError", "No ARM write hook is available to create the restored disk.")
    r = arm_put(rid, "2023-10-02", body)
    if r["status"] >= 300:
        _job(state, vault, inst, "Restore", "Failed", error=((r["body"].get("error") or {}).get("code", "RestoreFailed"), (r["body"].get("error") or {}).get("message", "")))
        return _err(r["status"], (r["body"].get("error") or {}).get("code", "RestoreFailed"), (r["body"].get("error") or {}).get("message", "The restored disk could not be created."))
    job = _job(state, vault, inst, "Restore", "Completed", {"recoveryPointId": rp["name"], "restoredDiskId": rid, "createOption": cd["createOption"]})
    return _ok({"objectType": "OperationJobExtendedInfo", "jobId": job["name"], "restoredDiskId": rid}, 202)


# ── scheduler seam (core/schedule_core PROVIDERS) ──────────────────────────────────────
def _spec_of(iv):
    m = re.fullmatch(r"R/\d{4}-\d\d-\d\dT(\d\d):(\d\d)[\d:.]*(?:Z|[+-]\d\d:\d\d)?/(PT(\d+)H|P1D|P1W|P7D)", iv)
    if not m:
        return None
    if m.group(4):
        return f"hourly@{int(m.group(4))}"
    if m.group(3) == "P1D":
        return f"daily@{m.group(1)}:{m.group(2)}"
    dow = datetime.datetime.fromisoformat(iv.split("/")[1].replace("Z", "+00:00")).weekday()
    return f"weekly@{m.group(1)}:{m.group(2)}@{['MON', 'TUE', 'WED', 'THU', 'FRI', 'SAT', 'SUN'][dow]}"


def tick(arm, now, tk, log):
    """Run due blob/disk policies (vaulted + disk schedules; operational checkpoints daily) and expire recovery points."""
    state = arm.state
    BLOB["store"] = getattr(arm, "blob_store", None)
    ran = 0
    live = set()
    for inst in [r for r in list(state.values()) if isinstance(r, dict) and r.get("_kind") == "dpinstance"]:
        ds = inst["properties"]["dataSourceInfo"].get("datasourceType")
        if ds not in (BLOB_DS, DISK_DS):
            continue
        vault = state.get(inst["id"].lower().split("/backupinstances/")[0])
        pol = state.get(inst["properties"]["policyInfo"]["policyId"].lower())
        if vault is None or pol is None:
            continue
        _expire(state, vault, inst)
        if inst["properties"]["currentProtectionState"] != "ProtectionConfigured" or state.get(inst["properties"]["dataSourceInfo"]["resourceID"].lower()) is None:
            continue
        kind = _policy_kind(pol)
        jobs = []
        for r in pol["properties"]["policyRules"]:
            if r.get("objectType") == "AzureBackupRule":
                spec = _spec_of(((r.get("trigger") or {}).get("schedule") or {}).get("repeatingTimeIntervals", [""])[0])
                if spec:
                    jobs.append(("rule:" + r["name"], spec, r))
        if kind in ("blob-operational", "blob-both"):
            jobs.append(("checkpoint", "hourly@24", None))
        for nm, spec, r in jobs:
            k = f"dpbackup:{inst['id'].lower()}:{nm}"
            live.add(k)
            if not tk.due(k, spec, now):
                continue
            if r is None:
                if _checkpoint(state, vault, inst, "Scheduled"):
                    ran += 1
                    log.append({"provider": "azure-dpbackup", "instance": inst["name"], "checkpoint": True})
                continue
            try:
                tag = next((((tc.get("tagInfo") or {}).get("tagName")) for tc in (r.get("trigger") or {}).get("taggingCriteria") or [] if tc.get("isDefault")), "Default") or "Default"
                if kind == "disk":
                    rec, _ = _disk_backup(state, vault, inst, pol, tag)
                else:
                    rec, _ = _blob_backup(state, vault, inst, pol, tag, "VaultStore", "Scheduled")
            except (KeyError, OverflowError, RuntimeError) as e:
                _job(state, vault, inst, "Backup", "Failed", error=("UserErrorBackupFailed", str(e).strip("'\"")))
                continue
            _job(state, vault, inst, "Backup", "Completed", {"recoveryPointId": rec["name"], "scheduled": True}).get("properties", {})["isUserTriggered"] = False
            inst["properties"]["protectionStatus"] = {"status": "ProtectionConfigured", "lastBackupTime": rec["properties"]["recoveryPointTime"]}
            ran += 1
            log.append({"provider": "azure-dpbackup", "instance": inst["name"], "recoveryPoint": rec["name"]})
    tk.forget_missing("dpbackup:", live)
    return ran


# ── Resource Guard (multi-user authorisation) ─────────────────────────────────────────────
def _guard_view(g):
    return _view(g)


def _guards(state, method, sub, rg, chain, payload):
    if len(chain) == 1:
        if method != "GET":
            return _err(405, "MethodNotAllowed", "Collection supports GET only.")
        return _ok({"value": [_view(r) for r in state.values() if isinstance(r, dict) and r.get("_type") == GUARD_T and r.get("_sub") == sub
                              and (rg is None or (r.get("_rg") or "").lower() == rg.lower())]})
    if rg is None:
        return _err(400, "InvalidRequest", "A resource guard path needs a resource group.")
    gid = f"/subscriptions/{sub}/resourceGroups/{rg}/providers/{DP}/resourceGuards/{chain[1]}"
    rec = state.get(gid.lower())
    name = chain[1]
    if len(chain) == 2:
        if method == "GET":
            return _ok(_view(rec)) if rec else _err(404, "ResourceNotFound", f"The Resource '{DP}/resourceGuards/{name}' under resource group '{rg}' was not found.")
        if method == "DELETE":
            if rec is None:
                return _ok(None, 204)
            linked = [v["name"] for v in state.values() if isinstance(v, dict) and v.get("_kind") == "guardproxy" and v["properties"]["resourceGuardResourceId"].lower() == gid.lower()]
            if linked:
                return _err(409, "UserErrorResourceGuardInUse", f"The resource guard '{name}' protects vault(s) {', '.join(linked)}; unlink it first.")
            state.pop(gid.lower(), None)
            return _ok(None, 200)
        if method not in ("PUT", "PATCH"):
            return _err(405, "MethodNotAllowed", f"{method} is not supported on a resource guard.")
        if rec is None and method == "PATCH":
            return _err(404, "ResourceNotFound", f"The Resource '{DP}/resourceGuards/{name}' under resource group '{rg}' was not found.")
        if rec is None and not NAME_RE.match(name):
            return _err(400, "InvalidResourceName", "A resource guard name is 2-50 characters: letters, digits and hyphens, starting with a letter.")
        if rec is None and not (payload or {}).get("location"):
            return _err(400, "LocationRequired", "The location property is required for a resource guard.")
        p = (payload or {}).get("properties") or {}
        excl = p.get("vaultCriticalOperationExclusionList", (rec or {}).get("properties", {}).get("vaultCriticalOperationExclusionList", []))
        if not isinstance(excl, list) or any(x not in GUARD_OPS for x in excl):
            return _err(400, "UserErrorInvalidExclusionList", f"vaultCriticalOperationExclusionList entries must be among {', '.join(GUARD_OPS)}.")
        if rec is None:
            rec = {"id": gid, "name": name, "type": f"{DP}/resourceGuards", "location": payload["location"], "tags": dict(payload.get("tags") or {}),
                   "etag": uuid.uuid4().hex, "properties": {"provisioningState": "Succeeded", "allowAutoApprovals": False, "description": p.get("description", "")},
                   "_type": GUARD_T, "_sub": sub, "_rg": rg, "_created": _now()}
            state[gid.lower()] = rec
            status = 201
        else:
            status = 200
            if payload.get("tags") is not None:
                rec["tags"] = dict(payload["tags"])
            if "description" in p:
                rec["properties"]["description"] = p["description"]
        rec["properties"]["vaultCriticalOperationExclusionList"] = excl
        rec["properties"]["resourceGuardOperations"] = [{"vaultCriticalOperation": op, "requestResourceType": f"{k}Requests"} for k, op in GUARD_OPS.items() if k not in excl]
        return _ok(_view(rec), status)
    if rec is None:
        return _err(404, "ResourceNotFound", f"The Resource '{DP}/resourceGuards/{name}' under resource group '{rg}' was not found.")
    req = chain[2]
    op = req[:-len("Requests")] if req.endswith("Requests") else None
    if op not in GUARD_OPS or op in rec["properties"]["vaultCriticalOperationExclusionList"] or len(chain) not in (3, 4):
        return _err(404, "ResourceNotFound", f"The resource guard '{name}' has no protected operation '{req}'.")
    if len(chain) == 3:
        return _ok({"value": [_guard_op(rec, op)]}) if method == "GET" else _err(405, "MethodNotAllowed", "Collection supports GET only.")
    if chain[3] != "default":
        return _err(404, "ResourceNotFound", f"The request '{chain[3]}' was not found; use 'default'.")
    return _ok(_guard_op(rec, op)) if method == "GET" else _err(405, "MethodNotAllowed", "A guard operation request supports GET only.")


def _guard_op(guard, op):
    return {"id": f"{guard['id']}/{op}Requests/default", "name": "default", "type": f"{DP}/resourceGuards/{op}Requests",
            "properties": {"objectType": "DppBaseResource", "vaultCriticalOperation": GUARD_OPS[op]}}


def _guard_proxies(state, method, vault, rest, payload, query):
    base = f"{vault['id']}/backupResourceGuardProxies"
    if not rest:
        return _ok({"value": [_view(r) for r in _kids(state, vault["id"], "backupresourceguardproxies")]}) if method == "GET" else _err(405, "MethodNotAllowed", "Collection supports GET only.")
    if rest[0] != GUARD_PROXY:
        return _err(400, "UserErrorInvalidProxyName", f"The resource guard proxy of a vault must be named '{GUARD_PROXY}'.")
    key = f"{base}/{GUARD_PROXY}".lower()
    rec = state.get(key)
    if method == "GET":
        return _ok(_view(rec)) if rec else _err(404, "ResourceNotFound", f"The resource guard proxy '{rest[0]}' was not found.")
    if method == "DELETE":
        if rec is None:
            return _ok(None, 204)
        bad = _mua(state, vault, "deleteResourceGuardProxy", payload, query)
        if bad:
            return bad
        state.pop(key, None)
        vault["properties"]["isVaultProtectedByResourceGuard"] = False
        return _ok(None, 200)
    if method != "PUT":
        return _err(405, "MethodNotAllowed", f"{method} is not supported on a resource guard proxy.")
    gid = str(((payload or {}).get("properties") or {}).get("resourceGuardResourceId") or "")
    g = state.get(gid.lower())
    if g is None or str(g.get("_type", "")).lower() != GUARD_T:
        return _err(404, "UserErrorResourceGuardNotFound", f"The resource guard '{gid}' was not found.")
    if rec is not None and rec["properties"]["resourceGuardResourceId"].lower() != gid.lower():
        bad = _mua(state, vault, "deleteResourceGuardProxy", payload, query)
        if bad:
            return bad
    new = {"id": f"{base}/{GUARD_PROXY}", "name": GUARD_PROXY, "type": f"{DP}/backupVaults/backupResourceGuardProxies",
           "properties": {"resourceGuardResourceId": g["id"], "lastUpdatedTime": _now(),
                          "resourceGuardOperationDetails": [{"vaultCriticalOperation": op, "defaultResourceRequest": f"{g['id']}/{k}Requests/default"}
                                                            for k, op in GUARD_OPS.items() if k not in g["properties"]["vaultCriticalOperationExclusionList"]]},
           "_kind": "guardproxy"}
    state[key] = new
    vault["properties"]["isVaultProtectedByResourceGuard"] = True
    return _ok(_view(new), 200 if rec else 201)


def _mua(state, vault, op, payload, query):
    """Gate a critical operation when the vault is linked to a Resource Guard. None = allowed, else the refusal."""
    proxy = state.get(f"{vault['id']}/backupResourceGuardProxies/{GUARD_PROXY}".lower())
    if proxy is None:
        return None
    gid = proxy["properties"]["resourceGuardResourceId"]
    g = state.get(gid.lower())
    if g is None or op in g["properties"]["vaultCriticalOperationExclusionList"]:
        return None
    reqs = []
    for src in ((payload or {}), (payload or {}).get("properties") or {}):
        v = src.get("resourceGuardOperationRequests") if isinstance(src, dict) else None
        reqs += v if isinstance(v, list) else ([v] if isinstance(v, str) else [])
    q = (query or {}).get("resourceGuardOperationRequests")
    reqs += [x for x in str(q).split(",") if x] if q else []
    want = f"{gid}/{op}Requests/default".lower()
    if not reqs:
        return _err(403, "UserErrorResourceGuardAuthorizationRequired",
                    f"Vault '{vault['name']}' is protected by Resource Guard '{g['name']}': '{GUARD_OPS[op]}' needs multi-user authorisation. "
                    f"Send resourceGuardOperationRequests: ['{gid}/{op}Requests/default'] approved by the guard owner.")
    if want not in [str(x).lower() for x in reqs]:
        return _err(400, "UserErrorInvalidResourceGuardOperationRequest",
                    f"The authorisation does not name this vault's guard operation '{gid}/{op}Requests/default'.")
    return None
