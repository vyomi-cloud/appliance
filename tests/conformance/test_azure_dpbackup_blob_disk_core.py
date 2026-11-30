"""Backup vault (Microsoft.DataProtection) for Azure Blobs + Azure Disks + Resource Guard (multi-user authorisation).
Run: PYTHONPATH=. python tests/conformance/test_azure_dpbackup_blob_disk_core.py"""
import json
import time
from core.azure_arm_core import AzureArm, DEFAULT_SUBSCRIPTION as S
from core.azure_blob_core import AzureBlobStore, dispatch as blob
from core import azure_dpbackup_core as dpb
from core import schedule_core


def _check(n, c):
    if not c:
        raise AssertionError(n)
    print("  ok ", n)


BLOB_DS = "Microsoft.Storage/storageAccounts/blobServices"
DISK_DS = "Microsoft.Compute/disks"
ROLE = {"blob": "e5e2a7ff-d759-4cd2-bb51-3152d37e2eb1", "dread": "3e5e47e6-65f7-47ef-90b5-e5dd4d455f24",
        "snap": "7efff54f-a5b4-42b5-a1c5-5411624893ce", "drestore": "b50d9833-a0cb-478e-945f-707fcc997c13"}


def run():
    a = AzureArm()
    a.blob_store = bs = AzureBlobStore()
    h = lambda m, p, b=None, q=None: a.handle(m, p, dict({"api-version": "2024-05-01"}, **(q or {})), b)
    code = lambda r: (r["body"].get("error") or {}).get("code")
    R = f"/subscriptions/{S}/resourceGroups/bk"
    h("PUT", R, {"location": "eastus"}, {"api-version": "2021-04-01"})
    h("PUT", f"/subscriptions/{S}/resourceGroups/snaprg", {"location": "eastus"}, {"api-version": "2021-04-01"})
    SA = f"{R}/providers/Microsoft.Storage/storageAccounts"
    for n, loc, kind in (("srcacct", "eastus", "StorageV2"), ("dstacct", "eastus", "StorageV2"), ("faracct", "westus", "StorageV2"), ("v1acct", "eastus", "Storage")):
        r = h("PUT", f"{SA}/{n}", {"location": loc, "kind": kind, "sku": {"name": "Standard_LRS"}, "properties": {}}, {"api-version": "2023-01-01"})
        _check(f"account {n}", r["status"] in (200, 201, 202))
    put = lambda acct, c, b, data, ct="text/plain", meta=None: blob(bs, "PUT", f"/{c}/{b}", {}, dict({"x-ms-blob-type": "BlockBlob", "content-type": ct}, **{"x-ms-meta-" + k: v for k, v in (meta or {}).items()}), data, account=acct, arm_state=a.state)
    get = lambda acct, c, b: blob(bs, "GET", f"/{c}/{b}", {}, {}, b"", account=acct, arm_state=a.state)
    blob(bs, "PUT", "/photos", {"restype": "container"}, {}, b"", account="srcacct", arm_state=a.state)
    blob(bs, "PUT", "/docs", {"restype": "container"}, {}, b"", account="srcacct", arm_state=a.state)
    payload_a = bytes(range(256)) * 40
    put("srcacct", "photos", "2024/a.bin", payload_a, "application/octet-stream", {"owner": "ann"})
    put("srcacct", "photos", "2024/b.txt", b"hello b")
    put("srcacct", "photos", "2025/c.txt", b"hello c")
    put("srcacct", "docs", "readme.md", b"# readme")

    V = f"{R}/providers/Microsoft.DataProtection/backupVaults"
    r = h("PUT", f"{V}/bv", {"location": "eastus", "identity": {"type": "SystemAssigned"}, "properties": {"storageSettings": [{"datastoreType": "VaultStore", "type": "LocallyRedundant"}]}})
    _check("vault created", r["status"] == 201)
    pid = r["body"]["identity"]["principalId"]
    ra = lambda role, scope, n: h("PUT", f"{scope}/providers/Microsoft.Authorization/roleAssignments/{n}", {"properties": {
        "principalId": pid, "roleDefinitionId": f"/subscriptions/{S}/providers/Microsoft.Authorization/roleDefinitions/{ROLE[role]}", "principalType": "ServicePrincipal"}}, {"api-version": "2022-04-01"})

    # ───────── blob policies ─────────
    ret = lambda days, store="OperationalStore", name="Default", dflt=True: {"objectType": "AzureRetentionRule", "name": name, "isDefault": dflt, "lifecycles": [
        {"deleteAfter": {"objectType": "AbsoluteDeleteOption", "duration": f"P{days}D"}, "sourceDataStore": {"dataStoreType": store, "objectType": "DataStoreInfoBase"}}]}
    bkrule = lambda iv="R/2026-01-04T02:00:00+00:00/P1W": {"objectType": "AzureBackupRule", "name": "BackupWeekly", "backupParameters": {"objectType": "AzureBackupParams", "backupType": "Discrete"},
                                                          "dataStore": {"dataStoreType": "VaultStore", "objectType": "DataStoreInfoBase"},
                                                          "trigger": {"objectType": "ScheduleBasedTriggerContext", "schedule": {"repeatingTimeIntervals": [iv]},
                                                                      "taggingCriteria": [{"isDefault": True, "taggingPriority": 99, "tagInfo": {"tagName": "Default"}}]}}
    pol = lambda rules, ds=BLOB_DS: {"properties": {"objectType": "BackupPolicy", "datasourceTypes": [ds], "policyRules": rules}}
    P = lambda n: f"{V}/bv/backupPolicies/{n}"
    _check("operational retention 0d rejected", code(h("PUT", P("op"), pol([ret(0)]))) == "UserErrorInvalidBackupPolicy")
    _check("operational retention 361d rejected", code(h("PUT", P("op"), pol([ret(361)]))) == "UserErrorInvalidBackupPolicy")
    _check("operational 1d accepted + 360d accepted", h("PUT", P("op1"), pol([ret(1)]))["status"] == 201 and h("PUT", P("op360"), pol([ret(360)]))["status"] == 201)
    _check("vaulted: store retention without backup rule rejected", code(h("PUT", P("v"), pol([ret(30, "VaultStore")]))) == "UserErrorInvalidBackupPolicy")
    _check("vaulted: backup rule must be Discrete", code(h("PUT", P("v"), pol([dict(bkrule(), backupParameters={"backupType": "Full"}), ret(30, "VaultStore")]))) == "UserErrorInvalidBackupPolicy")
    _check("vaulted: 6h schedule rejected (daily/weekly only)", code(h("PUT", P("v"), pol([bkrule("R/2026-01-04T02:00:00+00:00/PT6H"), ret(30, "VaultStore")]))) == "UserErrorInvalidBackupPolicy")
    _check("operational policy without Default rejected", code(h("PUT", P("v"), pol([ret(5, name="Other", dflt=False)]))) == "UserErrorInvalidBackupPolicy")
    _check("vaulted weekly policy accepted", h("PUT", P("vault"), pol([bkrule(), ret(30, "VaultStore")]))["status"] == 201)
    _check("PostgreSQL policy rejected with precise message", "PostgreSQL" in h("PUT", P("pg"), pol([ret(5)], "Microsoft.DBforPostgreSQL/servers/databases"))["body"]["error"]["message"])

    # ───────── blob instances ─────────
    I = lambda n: f"{V}/bv/backupInstances/{n}"
    inst = lambda acct, policy, conts=None, ds=BLOB_DS: {"properties": {"objectType": "BackupInstance", "friendlyName": acct, "dataSourceInfo": {
        "objectType": "Datasource", "resourceID": f"{SA}/{acct}", "datasourceType": ds},
        "dataSourceSetInfo": {"objectType": "DatasourceSet", "resourceID": f"{SA}/{acct}", "datasourceType": "Microsoft.Storage/storageAccounts"},
        "policyInfo": {"policyId": P(policy), "policyParameters": {"backupDatasourceParametersList": [{"objectType": "BlobBackupDatasourceParameters", "containersList": conts or []}]}}}}
    _check("role missing -> UserErrorMissingRequiredPermissions", code(h("PUT", I("src-bi"), inst("srcacct", "vault", ["photos"]))) == "UserErrorMissingRequiredPermissions")
    _check("role assigned", ra("blob", f"{SA}/srcacct", "ra1")["status"] in (200, 201))
    ra("blob", f"{SA}/dstacct", "ra2")
    _check("cross-region account rejected", code(h("PUT", I("far-bi"), inst("faracct", "vault", ["x"]))) == "UserErrorDatasourceLocationMismatch")
    _check("v1 account kind rejected", code(h("PUT", I("v1-bi"), inst("v1acct", "vault", ["x"]))) == "UserErrorUnsupportedStorageAccount")
    _check("missing account", code(h("PUT", I("g-bi"), inst("ghost", "vault", ["x"]))) == "UserErrorDatasourceNotFound")
    _check("vaulted needs containersList", code(h("PUT", I("src-bi"), inst("srcacct", "vault"))) == "UserErrorContainersListRequired")
    _check("unknown container rejected", code(h("PUT", I("src-bi"), inst("srcacct", "vault", ["nope"]))) == "UserErrorContainerNotFound")
    _check("policy datasource mismatch", code(h("PUT", I("src-bi"), dict(inst("srcacct", "vault", ["photos"]), properties=dict(inst("srcacct", "vault", ["photos"])["properties"], policyInfo={"policyId": f"{V}/bv/backupPolicies/aks-default"})))) == "UserErrorPolicyDatasourceMismatch")
    _check("operational prerequisites enforced", code(h("PUT", I("op-bi"), inst("srcacct", "op1"))) == "UserErrorOperationalBackupPrerequisitesNotMet")
    r = h("PUT", I("src-bi"), inst("srcacct", "vault", ["photos", "docs"]))
    _check("vaulted instance configured", r["status"] == 201 and r["body"]["properties"]["currentProtectionState"] == "ProtectionConfigured")
    _check("one instance per account", code(h("PUT", I("dup"), inst("srcacct", "vault", ["photos"]))) == "UserErrorDatasourceAlreadyProtected")
    _check("vault-level validateForBackup runs the instance validation", code(h("POST", f"{V}/bv/validateForBackup", {"backupInstance": inst("dstacct", "vault", ["photos"])["properties"]})) == "UserErrorContainerNotFound"
           and code(h("POST", f"{V}/bv/validateForBackup", {"backupInstance": inst("srcacct", "vault", ["photos"])["properties"]})) == "UserErrorDatasourceAlreadyProtected")

    # backup
    r = h("POST", f"{I('src-bi')}/backup", {"backupRuleOptions": {"ruleName": "Nope", "triggerOption": {"retentionTagOverride": "Default"}}})
    _check("unknown rule", code(r) == "UserErrorBackupRuleNotFound")
    r = h("POST", f"{I('src-bi')}/backup", {"backupRuleOptions": {"ruleName": "BackupWeekly", "triggerOption": {"retentionTagOverride": "Default"}}})
    _check("backup accepted", r["status"] == 202 and r["body"]["recoveryPointId"])
    rps = h("GET", f"{I('src-bi')}/recoveryPoints")["body"]["value"]
    rp = rps[0]
    _check("recovery point counts", len(rps) == 1 and rp["properties"]["objectCounts"] == {"containers": 2, "blobs": 4} and rp["properties"]["recoveryPointType"] == "Full")
    arts = [k for k in bs.containers if k.startswith("vyomidpbackup/dp-bv")]
    stored = {n: e for c in arts for n, e in bs.blobs[c].items()}
    _check("REAL artifact objects in the Blob store (manifest + 4 data blobs)", len(stored) == 5 and any(e["data"] == payload_a for e in stored.values()))
    jobs = h("GET", f"{V}/bv/backupJobs")["body"]["value"]
    _check("backup job lists the blob datasource type", any(j["properties"]["operation"] == "Backup" and j["properties"]["dataSourceType"] == BLOB_DS for j in jobs))

    # mutate the source then restore variants
    put("srcacct", "photos", "2024/b.txt", b"CHANGED")
    blob(bs, "DELETE", "/docs/readme.md", {}, {}, b"", account="srcacct", arm_state=a.state)
    RS = f"{I('src-bi')}/restore"
    rq = lambda target="dstacct", otype="RestoreTargetInfo", crit=None: {"restoreRequestObject": {"objectType": "AzureBackupRecoveryPointBasedRestoreRequest", "recoveryPointId": rp["name"],
        "sourceDataStoreType": "VaultStore", "restoreTargetInfo": dict({"objectType": otype, "recoveryOption": "FailIfExists", "restoreLocation": "eastus",
            "datasourceInfo": {"objectType": "Datasource", "resourceID": f"{SA}/{target}", "datasourceType": BLOB_DS}}, **({"restoreCriteria": crit} if crit else {}))}}
    _check("bad restore object type", code(h("POST", RS, {"restoreRequestObject": {"objectType": "X"}})) == "UserErrorInvalidRestoreRequest")
    _check("unknown recovery point", code(h("POST", RS, {"restoreRequestObject": dict(rq()["restoreRequestObject"], recoveryPointId="nope")})) == "UserErrorRecoveryPointNotFound")
    _check("target region pinned to the vault", code(h("POST", RS, rq("faracct"))) == "UserErrorTargetLocationMismatch")
    _check("restore to unknown account", code(h("POST", RS, rq("ghost"))) == "UserErrorTargetNotFound")
    _check("validateForRestore ok", h("POST", f"{I('src-bi')}/validateForRestore", rq())["body"].get("blobsToRestore") == 4)
    r = h("POST", RS, rq())
    _check("restore to ANOTHER account accepted", r["status"] == 202 and r["body"]["created"] == 4)
    g = get("dstacct", "photos", "2024/a.bin")
    _check("bytes identical in the other account", g.status == 200 and g.body == payload_a)
    _check("original contents restored (b.txt)", get("dstacct", "photos", "2024/b.txt").body == b"hello b")
    _check("metadata restored", get("dstacct", "photos", "2024/a.bin").headers.get("x-ms-meta-owner") == "ann")
    _check("second container restored", get("dstacct", "docs", "readme.md").body == b"# readme")
    _check("restore conflict -> FailIfExists on a differing blob", code(h("POST", RS, rq("srcacct"))) == "UserErrorRestoreConflict")
    # item-level: prefix and range
    r = h("POST", RS, rq("srcacct", "ItemLevelRestoreTargetInfo", [{"objectType": "ItemPathBasedRestoreCriteria", "itemPath": "docs", "isPathRelativeToBackupItem": True, "subItemPathPrefix": ["readme"]}]))
    _check("prefix-level restore into the SAME account", r["status"] == 202 and r["body"]["created"] == 1 and get("srcacct", "docs", "readme.md").body == b"# readme")
    blob(bs, "DELETE", "/photos/2025/c.txt", {}, {}, b"", account="srcacct", arm_state=a.state)
    r = h("POST", RS, rq("srcacct", "ItemLevelRestoreTargetInfo", [{"objectType": "ItemPathBasedRestoreCriteria", "itemPath": "photos", "subItemPathPrefix": ["2025/"]}]))
    _check("2025/ prefix restores only c.txt", r["status"] == 202 and r["body"]["created"] == 1 and get("srcacct", "photos", "2025/c.txt").body == b"hello c" and get("srcacct", "photos", "2024/b.txt").body == b"CHANGED")
    r = h("POST", RS, rq("dstacct", "ItemLevelRestoreTargetInfo", [{"objectType": "RangeBasedItemLevelRestoreCriteria", "minMatchingValue": "docs", "maxMatchingValue": "docs-0"}]))
    _check("container-range restore (no-op: already identical)", r["status"] == 202 and r["body"]["created"] == 0 and r["body"]["unchanged"] == 1)
    r = h("POST", RS, rq("dstacct", "ItemLevelRestoreTargetInfo", [{"objectType": "RangeBasedItemLevelRestoreCriteria", "minMatchingValue": "photos/2025", "maxMatchingValue": "photos/2026"}]))
    _check("path-range restore", r["status"] == 202 and r["body"]["unchanged"] == 1)
    _check("criteria require item-level target", code(h("POST", RS, rq("dstacct", "RestoreTargetInfo", [{"objectType": "RangeBasedItemLevelRestoreCriteria", "minMatchingValue": "a"}]))) == "UserErrorInvalidRestoreTarget")
    _check("ItemLevel needs criteria", code(h("POST", RS, rq("dstacct", "ItemLevelRestoreTargetInfo"))) == "UserErrorInvalidRestoreTarget")

    # operational (continuous) protection
    h("PUT", f"{SA}/dstacct/blobServices/default", {"properties": {"deleteRetentionPolicy": {"enabled": True, "days": 7}, "containerDeleteRetentionPolicy": {"enabled": True, "days": 7},
                                                                     "isVersioningEnabled": True, "changeFeed": {"enabled": True}, "restorePolicy": {"enabled": True, "days": 6}}}, {"api-version": "2023-01-01"})
    r = h("PUT", I("op-bi"), inst("dstacct", "op1"))
    _check("operational instance configured once prerequisites hold", r["status"] == 201)
    _check("operational on-demand backup not supported", code(h("POST", f"{I('op-bi')}/backup", {})) == "UserErrorAdhocBackupNotSupported")
    rng = h("POST", f"{I('op-bi')}/findRestorableTimeRanges", {"sourceDataStoreType": "OperationalStore"})
    _check("restorable time range starts at the baseline checkpoint", len(rng["body"]["properties"]["restorableTimeRanges"]) == 1)
    put("dstacct", "photos", "2024/b.txt", b"later change")
    put("dstacct", "photos", "new-after-checkpoint.txt", b"x")
    t0 = dpb._now(delta_s=1)
    RT = lambda t, target="dstacct", crit=None: {"restoreRequestObject": {"objectType": "AzureBackupRecoveryTimeBasedRestoreRequest", "recoveryPointTime": t, "sourceDataStoreType": "OperationalStore",
        "restoreTargetInfo": dict({"objectType": "ItemLevelRestoreTargetInfo" if crit else "RestoreTargetInfo", "recoveryOption": "FailIfExists", "restoreLocation": "eastus",
            "datasourceInfo": {"objectType": "Datasource", "resourceID": f"{SA}/{target}", "datasourceType": BLOB_DS}}, **({"restoreCriteria": crit} if crit else {}))}}
    _check("time before the first checkpoint rejected", code(h("POST", f"{I('op-bi')}/restore", RT("2020-01-01T00:00:00Z"))) == "UserErrorRestoreTimeOutOfRange")
    _check("operational restore is in place only", code(h("POST", f"{I('op-bi')}/restore", RT(t0, "srcacct"))) == "UserErrorOperationalRestoreSameAccount")
    r = h("POST", f"{I('op-bi')}/restore", RT(t0))
    got = get("dstacct", "photos", "2024/b.txt")
    _check("point-in-time restore reverts blobs and removes later ones", r["status"] == 202 and got.status == 200 and got.body == b"hello b"
           and get("dstacct", "photos", "new-after-checkpoint.txt").status == 404 and r["body"]["removed"] >= 1)

    # ───────── disks ─────────
    DK = f"{R}/providers/Microsoft.Compute/disks"
    mkdisk = lambda n, loc="eastus", sku="Premium_LRS": h("PUT", f"{DK}/{n}", {"location": loc, "sku": {"name": sku}, "tags": {"app": "db"}, "properties": {"creationData": {"createOption": "Empty"}, "diskSizeGB": 64}}, {"api-version": "2023-10-02"})
    for n, loc, sku in (("d1", "eastus", "Premium_LRS"), ("dfar", "westus", "Premium_LRS"), ("dultra", "eastus", "UltraSSD_LRS")):
        _check(f"disk {n}", mkdisk(n, loc, sku)["status"] in (200, 201, 202))
    drule = lambda iv="R/2026-01-01T02:00:00+00:00/PT4H": {"objectType": "AzureBackupRule", "name": "BackupHourly", "backupParameters": {"objectType": "AzureBackupParams", "backupType": "Incremental"},
        "dataStore": {"dataStoreType": "OperationalStore", "objectType": "DataStoreInfoBase"},
        "trigger": {"objectType": "ScheduleBasedTriggerContext", "schedule": {"repeatingTimeIntervals": [iv]}, "taggingCriteria": [{"isDefault": True, "taggingPriority": 99, "tagInfo": {"tagName": "Default"}}]}}
    _check("disk 5h schedule rejected", code(h("PUT", P("dp"), pol([drule("R/2026-01-01T02:00:00+00:00/PT5H"), ret(7)], DISK_DS))) == "UserErrorInvalidBackupPolicy")
    _check("disk retention 451d rejected", code(h("PUT", P("dp"), pol([drule(), ret(451)], DISK_DS))) == "UserErrorInvalidBackupPolicy")
    _check("disk policy needs a schedule rule", code(h("PUT", P("dp"), pol([ret(7)], DISK_DS))) == "UserErrorInvalidBackupPolicy")
    _check("disk policy accepted (450d)", h("PUT", P("dpol"), pol([drule(), ret(450)], DISK_DS))["status"] == 201)
    snaprg = f"/subscriptions/{S}/resourceGroups/snaprg"
    dinst = lambda disk, rgid=snaprg, policy="dpol": {"properties": {"objectType": "BackupInstance", "friendlyName": disk, "dataSourceInfo": {"objectType": "Datasource", "resourceID": f"{DK}/{disk}", "datasourceType": DISK_DS},
        "policyInfo": {"policyId": P(policy), "policyParameters": {"dataStoreParametersList": [{"objectType": "AzureOperationalStoreParameters", "dataStoreType": "OperationalStore", "resourceGroupId": rgid}]
                                                                    if rgid else []}}}}
    _check("snapshot RG required", code(h("PUT", I("d1-bi"), dinst("d1", None))) == "UserErrorSnapshotResourceGroupRequired")
    _check("snapshot RG must exist", code(h("PUT", I("d1-bi"), dinst("d1", f"/subscriptions/{S}/resourceGroups/ghostrg"))) == "UserErrorSnapshotResourceGroupNotFound")
    _check("disk roles missing", code(h("PUT", I("d1-bi"), dinst("d1"))) == "UserErrorMissingRequiredPermissions")
    ra("dread", f"{DK}/d1", "ra3")
    _check("snapshot RG role still missing", code(h("PUT", I("d1-bi"), dinst("d1"))) == "UserErrorMissingRequiredPermissions")
    ra("snap", snaprg, "ra4")
    _check("cross-region disk rejected", code(h("PUT", I("df-bi"), dinst("dfar"))) == "UserErrorDatasourceLocationMismatch")
    _check("ultra disk unsupported", code(h("PUT", I("du-bi"), dinst("dultra"))) == "UserErrorUnsupportedDisk")
    _check("missing disk", code(h("PUT", I("dg-bi"), dinst("ghost"))) == "UserErrorDatasourceNotFound")
    r = h("PUT", I("d1-bi"), dinst("d1"))
    _check("disk instance configured", r["status"] == 201 and r["body"]["properties"]["policyInfo"]["policyParameters"]["dataStoreParametersList"][0]["resourceGroupId"] == snaprg)
    r = h("POST", f"{I('d1-bi')}/backup", {"backupRuleOptions": {"ruleName": "BackupHourly", "triggerOption": {"retentionTagOverride": "Default"}}})
    _check("disk backup accepted", r["status"] == 202)
    drp = h("GET", f"{I('d1-bi')}/recoveryPoints")["body"]["value"][0]
    _check("disk recovery point is a snapshot-type point with size", drp["properties"]["recoveryPointDataStoresDetails"][0]["type"] == "Snapshot" and drp["properties"]["diskSizeGB"] == 64)
    dart = [e for c in bs.containers if c.startswith("vyomidpbackup/dp-bv") for n, e in bs.blobs[c].items() if n.endswith(drp["name"] + ".json")]
    _check("disk ARM record artifact in the Blob store", len(dart) == 1 and json.loads(dart[0]["data"])["disk"]["properties"]["diskSizeGB"] == 64)
    ND = f"{R}/providers/Microsoft.Compute/disks/restored1"
    drq = lambda rid=ND, loc="eastus": {"restoreRequestObject": {"objectType": "AzureBackupRecoveryPointBasedRestoreRequest", "recoveryPointId": drp["name"], "sourceDataStoreType": "OperationalStore",
        "restoreTargetInfo": {"objectType": "RestoreTargetInfo", "recoveryOption": "FailIfExists", "restoreLocation": loc, "datasourceInfo": {"objectType": "Datasource", "resourceID": rid, "datasourceType": DISK_DS, "resourceLocation": loc}}}}
    _check("disk restore needs Disk Restore Operator", code(h("POST", f"{I('d1-bi')}/restore", drq())) == "UserErrorMissingRequiredPermissions")
    ra("drestore", R, "ra5")
    _check("disk restore target RG must exist", code(h("POST", f"{I('d1-bi')}/restore", drq(f"/subscriptions/{S}/resourceGroups/ghost/providers/Microsoft.Compute/disks/x"))) == "UserErrorTargetResourceGroupNotFound")
    _check("disk restore FailIfExists on existing disk", code(h("POST", f"{I('d1-bi')}/restore", drq(f"{DK}/d1"))) == "UserErrorTargetDiskExists")
    _check("disk restore location pinned to the vault", code(h("POST", f"{I('d1-bi')}/restore", drq(loc="westus"))) == "UserErrorTargetLocationMismatch")
    _check("disk validateForRestore", h("POST", f"{I('d1-bi')}/validateForRestore", drq())["body"].get("validated") is True)
    r = h("POST", f"{I('d1-bi')}/restore", drq())
    nd = h("GET", ND, None, {"api-version": "2023-10-02"})
    _check("restore created a NEW managed disk with the captured shape", r["status"] == 202 and nd["status"] == 200 and nd["body"]["sku"]["name"] == "Premium_LRS"
           and nd["body"]["properties"]["diskSizeGB"] == 64 and nd["body"]["tags"].get("app") == "db" and nd["body"]["properties"]["creationData"]["createOption"] == "Copy")
    h("DELETE", f"{DK}/d1", None, {"api-version": "2023-10-02"})
    r = h("POST", f"{I('d1-bi')}/restore", drq(f"{DK}/restored2"))
    nd2 = h("GET", f"{DK}/restored2", None, {"api-version": "2023-10-02"})
    _check("restore still works after the source disk is gone (Empty, captured size)", r["status"] == 202 and nd2["body"]["properties"]["diskSizeGB"] == 64)

    # ───────── scheduler seam ─────────
    class Router:                      # the slice of the router the seam needs
        pass
    rt = Router(); rt.az_arm = a
    bag = {}
    tk = schedule_core.Ticker(bag)
    t = time.time()
    before = len(h("GET", f"{I('src-bi')}/recoveryPoints")["body"]["value"])
    log = []
    dpb.tick(a, t, tk, log)                       # baseline sighting only
    n = dpb.tick(a, t + 8 * 86400, tk, log)       # a week later: the weekly vaulted rule + the daily operational checkpoint fire
    after = len(h("GET", f"{I('src-bi')}/recoveryPoints")["body"]["value"])
    _check("schedule seam: first sighting records a baseline, a later tick takes a real weekly backup", after == before + 1 and n >= 1)
    _check("schedule_core registers the provider", any(nm == "azure-dpbackup" for nm, _ in schedule_core.PROVIDERS))

    # ───────── Resource Guard ─────────
    RG_ = f"{R}/providers/Microsoft.DataProtection/resourceGuards"
    _check("guard needs a location", h("PUT", f"{RG_}/guard1", {"properties": {}})["status"] == 400)
    _check("guard bad exclusion", code(h("PUT", f"{RG_}/guard1", {"location": "eastus", "properties": {"vaultCriticalOperationExclusionList": ["nope"]}})) == "UserErrorInvalidExclusionList")
    r = h("PUT", f"{RG_}/guard1", {"location": "eastus", "properties": {"vaultCriticalOperationExclusionList": ["updateProtectedItem"]}})
    gid = r["body"]["id"]
    _check("guard created with its protected operations", r["status"] == 201 and len(r["body"]["properties"]["resourceGuardOperations"]) == 4)
    _check("guard operation request readable", h("GET", f"{RG_}/guard1/deleteProtectedItemRequests/default")["status"] == 200 and h("GET", f"{RG_}/guard1/updateProtectedItemRequests/default")["status"] == 404)
    _check("guard listed", len(h("GET", RG_)["body"]["value"]) == 1)
    PX = f"{V}/bv/backupResourceGuardProxies/DppResourceGuardProxy"
    _check("proxy to unknown guard", code(h("PUT", PX, {"properties": {"resourceGuardResourceId": gid + "x"}})) == "UserErrorResourceGuardNotFound")
    _check("proxy name fixed", code(h("PUT", f"{V}/bv/backupResourceGuardProxies/other", {"properties": {"resourceGuardResourceId": gid}})) == "UserErrorInvalidProxyName")
    _check("vault linked to the guard", h("PUT", PX, {"properties": {"resourceGuardResourceId": gid}})["status"] == 201 and h("GET", f"{V}/bv")["body"]["properties"]["isVaultProtectedByResourceGuard"] is True)
    ref = lambda op: f"{gid}/{op}Requests/default"
    _check("guard in use cannot be deleted", code(h("DELETE", f"{RG_}/guard1")) == "UserErrorResourceGuardInUse")
    _check("delete instance refused without authorisation", code(h("DELETE", I("op-bi"))) == "UserErrorResourceGuardAuthorizationRequired" and h("GET", I("op-bi"))["status"] == 200)
    _check("wrong operation request refused", code(h("DELETE", I("op-bi"), None, {"resourceGuardOperationRequests": ref("updatePolicy")})) == "UserErrorInvalidResourceGuardOperationRequest")
    _check("other guard refused", code(h("DELETE", I("op-bi"), None, {"resourceGuardOperationRequests": gid + "z/deleteProtectedItemRequests/default"})) == "UserErrorInvalidResourceGuardOperationRequest")
    _check("modify policy refused", code(h("PUT", P("op1"), pol([ret(2)]))) == "UserErrorResourceGuardAuthorizationRequired")
    _check("modify policy with authorisation", h("PUT", P("op1"), dict(pol([ret(2)]), resourceGuardOperationRequests=[ref("updatePolicy")]))["status"] == 200)
    _check("delete policy refused", code(h("DELETE", P("op360"))) == "UserErrorResourceGuardAuthorizationRequired")
    _check("disable soft delete refused", code(h("PATCH", f"{V}/bv", {"properties": {"securitySettings": {"softDeleteSettings": {"state": "Off"}}}})) == "UserErrorResourceGuardAuthorizationRequired")
    _check("disable soft delete with authorisation", h("PATCH", f"{V}/bv", {"properties": {"securitySettings": {"softDeleteSettings": {"state": "Off"}}, "resourceGuardOperationRequests": [ref("disableSoftDelete")]}})["status"] == 200)
    _check("excluded operation (modify protection) is not gated", h("PUT", I("op-bi"), inst("dstacct", "op1"))["status"] == 200)
    _check("stop protection refused only if guarded op: updateProtectedItem excluded", h("POST", f"{I('op-bi')}/stopProtection", {})["status"] == 202)
    _check("unlink refused", code(h("DELETE", PX)) == "UserErrorResourceGuardAuthorizationRequired")
    _check("delete instance with authorisation", h("DELETE", I("op-bi"), None, {"resourceGuardOperationRequests": ref("deleteProtectedItem")})["status"] == 200)
    _check("delete via body authorisation shape also accepted (src-bi)", h("DELETE", I("src-bi"), {"resourceGuardOperationRequests": [ref("deleteProtectedItem")]})["status"] == 200)
    _check("recovery-point artifacts removed with the instance", not [n for c in bs.containers if c.startswith("vyomidpbackup/dp-bv") for n in bs.blobs[c] if n.startswith("src-bi/")])
    _check("unlink with authorisation", h("DELETE", PX, {"resourceGuardOperationRequests": [ref("deleteResourceGuardProxy")]})["status"] == 200 and h("GET", f"{V}/bv")["body"]["properties"]["isVaultProtectedByResourceGuard"] is False)
    _check("unguarded vault no longer gates", h("DELETE", I("d1-bi"))["status"] == 200)
    _check("guard deletable once unlinked", h("DELETE", f"{RG_}/guard1")["status"] == 200)

    # PostgreSQL instance
    _check("PostgreSQL instance rejected precisely", "PostgreSQL" in h("PUT", I("pgi"), {"properties": {"objectType": "BackupInstance", "dataSourceInfo": {"resourceID": "/x", "datasourceType": "Microsoft.DBforPostgreSQL/servers/databases"}, "policyInfo": {"policyId": P("op1")}}})["body"]["error"]["message"])
    print("ALL OK")


if __name__ == "__main__":
    run()
