"""Managed-disk snapshots (Microsoft.Compute/snapshots): CRUD at RG + subscription scope, validation, SAS grant/revoke, restore to a new disk.
Run: PYTHONPATH=. python tests/conformance/test_azure_disk_snapshots.py"""
try:
    from core.azure_arm_core import AzureArm, DEFAULT_SUBSCRIPTION as SUB
except ImportError:  # pragma: no cover
    from azure_arm_core import AzureArm, DEFAULT_SUBSCRIPTION as SUB  # type: ignore


def _check(n, c):
    if not c:
        raise AssertionError(n)
    print("  ok ", n)


def run():
    a = AzureArm()
    Q = {"api-version": "2023-04-02"}
    RG = f"/subscriptions/{SUB}/resourceGroups/snap-rg"
    C = RG + "/providers/Microsoft.Compute"
    code = lambda r: (r["body"].get("error") or {}).get("code")
    put = lambda p, b: a.handle("PUT", p, Q, b)
    post = lambda p, b=None: a.handle("POST", p, Q, b or {})
    a.handle("PUT", RG, {"api-version": "2021-04-01"}, {"location": "eastus"})
    a.handle("PUT", f"/subscriptions/{SUB}/resourceGroups/other", {"api-version": "2021-04-01"}, {"location": "eastus"})
    mk = lambda n, **kw: put(C + f"/snapshots/{n}", {"location": kw.pop("location", "eastus"), **kw})
    cp = lambda src: {"properties": {"creationData": {"createOption": "Copy", "sourceResourceId": src}}}

    r = put(C + "/disks/src", {"location": "eastus", "sku": {"name": "Premium_LRS"}, "tags": {"app": "x"},
                               "properties": {"diskSizeGB": 64, "osType": "Linux", "creationData": {"createOption": "Empty"}}})
    _check("source disk created", r["status"] in (200, 201))
    src_id = r["body"]["id"]

    # validation
    _check("bad name", code(mk("-bad", **cp(src_id))) == "InvalidParameter")
    _check("name may not end with a hyphen", code(mk("bad-", **cp(src_id))) == "InvalidParameter")
    _check("bad sku", code(mk("s0", sku={"name": "Gold"}, **cp(src_id))) == "InvalidParameter")
    _check("createOption required", code(mk("s0", properties={})) == "InvalidParameter")
    _check("copy source must exist", code(mk("s0", **cp(C + "/disks/ghost"))) == "ReferencedResourceNotFound")
    _check("location required", code(put(C + "/snapshots/s0", cp(src_id))) == "LocationRequired")
    _check("copy needs same region", code(mk("s0", location="westus", **cp(src_id))) == "OperationNotAllowed")
    _check("incremental needs Standard sku", code(mk("s0", sku={"name": "Premium_LRS"}, properties={"incremental": True, **cp(src_id)["properties"]})) == "InvalidParameter")
    _check("import needs storage account + uri", code(mk("s0", properties={"creationData": {"createOption": "Import"}, "diskSizeGB": 4})) == "InvalidParameter")
    _check("upload needs uploadSizeBytes", code(mk("s0", properties={"creationData": {"createOption": "Upload"}})) == "InvalidParameter")
    _check("empty needs size", code(mk("s0", properties={"creationData": {"createOption": "Empty"}})) == "InvalidParameter")

    # create from disk
    r = mk("s1", sku={"name": "Standard_LRS"}, tags={"k": "v"}, **cp(src_id))
    p = r["body"]["properties"]
    _check("snapshot created from disk (derived size/os/time/state)", r["status"] in (200, 201) and p["diskSizeGB"] == 64 and p["osType"] == "Linux"
           and p["diskState"] == "Unattached" and p["timeCreated"] and p["uniqueId"] and p["provisioningState"] == "Succeeded" and p["incremental"] is False)
    _check("type + id shape", r["body"]["type"] == "Microsoft.Compute/snapshots" and r["body"]["id"].endswith("/snapshots/s1"))
    _check("artifact is not exposed on the wire", not any(k.startswith("_") for k in r["body"]))
    _check("get", a.handle("GET", C + "/snapshots/s1", Q)["body"]["properties"]["diskSizeBytes"] == 64 * 1024 ** 3)
    _check("list at RG scope", [x["name"] for x in a.handle("GET", C + "/snapshots", Q)["body"]["value"]] == ["s1"])
    put(f"/subscriptions/{SUB}/resourceGroups/other/providers/Microsoft.Compute/snapshots/s9", {"location": "eastus", **cp(src_id)})
    sl = a.handle("GET", f"/subscriptions/{SUB}/providers/Microsoft.Compute/snapshots", Q)
    _check("list at subscription scope sees both RGs", sl["status"] == 200 and sorted(x["name"] for x in sl["body"]["value"]) == ["s1", "s9"])
    _check("immutable creationData", code(put(C + "/snapshots/s1", {"location": "eastus", "properties": {"creationData": {"createOption": "Empty"}}})) == "PropertyChangeNotAllowed")
    _check("cannot shrink", code(put(C + "/snapshots/s1", {"location": "eastus", "properties": {"diskSizeGB": 8}})) == "OperationNotAllowed")
    _check("tags patch", a.handle("PATCH", C + "/snapshots/s1", Q, {"tags": {"k": "v2"}})["body"]["tags"]["k"] == "v2")

    # incremental chain
    r = mk("inc1", sku={"name": "Standard_ZRS"}, properties={"incremental": True, **cp(src_id)["properties"]})
    _check("incremental snapshot + family id", r["body"]["properties"]["incremental"] is True and r["body"]["properties"]["incrementalSnapshotFamilyId"])
    fam = r["body"]["properties"]["incrementalSnapshotFamilyId"]
    r = mk("inc2", sku={"name": "Standard_LRS"}, properties={"incremental": True, **cp(C + "/snapshots/inc1")["properties"]})
    _check("incremental from incremental keeps the family", r["body"]["properties"]["incrementalSnapshotFamilyId"] == fam)
    _check("incremental from a full snapshot rejected", code(mk("inc3", properties={"incremental": True, **cp(C + "/snapshots/s1")["properties"]})) == "OperationNotAllowed")
    _check("CopyStart to another region", mk("inc-w", location="westus", properties={"incremental": True, "creationData": {"createOption": "CopyStart", "sourceResourceId": C + "/snapshots/inc1"}})["body"]["properties"]["completionPercent"] == 100.0)
    _check("CopyStart needs an incremental source", code(mk("cs2", location="westus", properties={"incremental": True, "creationData": {"createOption": "CopyStart", "sourceResourceId": C + "/snapshots/s1"}})) == "OperationNotAllowed")
    _check("import + upload accepted", mk("imp", properties={"diskSizeGB": 4, "creationData": {"createOption": "Import", "storageAccountId": "/subscriptions/x/sa", "sourceUri": "https://x.blob.core.windows.net/v/a.vhd"}})["status"] in (200, 201)
           and mk("upl", properties={"creationData": {"createOption": "Upload", "uploadSizeBytes": 3 * 1024 ** 3 + 512}})["body"]["properties"]["diskSizeGB"] == 4)

    # grant / revoke access
    _check("grant needs duration", code(post(C + "/snapshots/s1/beginGetAccess", {"access": "Read"})) == "InvalidParameter")
    _check("snapshot is Read-only", code(post(C + "/snapshots/s1/beginGetAccess", {"access": "Write", "durationInSeconds": 60})) == "InvalidParameter")
    _check("grant on a missing snapshot -> 404", post(C + "/snapshots/ghost/beginGetAccess", {"access": "Read", "durationInSeconds": 60})["status"] == 404)
    g = post(C + "/snapshots/s1/beginGetAccess", {"access": "Read", "durationInSeconds": 3600})
    sas = g["body"].get("accessSAS", "")
    _check("accessSAS shape", g["status"] == 200 and sas.startswith("https://md-") and "sv=" in sas and "sp=r" in sas and "se=" in sas)
    _check("ActiveSAS state", a.handle("GET", C + "/snapshots/s1", Q)["body"]["properties"]["diskState"] == "ActiveSAS")
    _check("ActiveSAS snapshot cannot be deleted", a.handle("DELETE", C + "/snapshots/s1", Q)["status"] == 409)
    _check("revoke", post(C + "/snapshots/s1/endGetAccess")["status"] == 200)
    _check("state back to Unattached", a.handle("GET", C + "/snapshots/s1", Q)["body"]["properties"]["diskState"] == "Unattached")
    dg = post(C + "/disks/src/beginGetAccess", {"access": "Read", "durationInSeconds": 60})
    _check("disk grant works too", "accessSAS" in dg["body"] and a.handle("DELETE", C + "/disks/src", Q)["status"] == 409)
    post(C + "/disks/src/endGetAccess")

    # restore to a new disk: end to end, and independence from the source
    put(C + "/disks/src", {"location": "eastus", "sku": {"name": "Premium_LRS"}, "properties": {"diskSizeGB": 128, "creationData": {"createOption": "Empty"}}})
    r = put(C + "/disks/restored", {"location": "eastus", "properties": {"creationData": {"createOption": "Copy", "sourceResourceId": C + "/snapshots/s1"}}})
    p = r["body"]["properties"]
    _check("restored disk takes the snapshot size (not the grown source)", p["diskSizeGB"] == 64 and p["osType"] == "Linux" and p["diskState"] == "Unattached")
    _check("restored disk takes the captured sku (Premium_LRS)", r["body"]["sku"]["name"] == "Premium_LRS")
    _check("restore links the snapshot", p["creationData"]["sourceUniqueId"] == a.handle("GET", C + "/snapshots/s1", Q)["body"]["properties"]["uniqueId"])
    r = put(C + "/disks/r2", {"location": "eastus", "sku": {"name": "Standard_LRS"}, "properties": {"diskSizeGB": 100, "creationData": {"createOption": "Restore", "sourceResourceId": C + "/snapshots/s1"}}})
    _check("explicit sku/size win; Restore works", r["body"]["sku"]["name"] == "Standard_LRS" and r["body"]["properties"]["diskSizeGB"] == 100)
    _check("restore cannot shrink", code(put(C + "/disks/r3", {"location": "eastus", "properties": {"diskSizeGB": 8, "creationData": {"createOption": "Copy", "sourceResourceId": C + "/snapshots/s1"}}})) == "InvalidParameter")
    _check("restore needs the same region", code(put(C + "/disks/r4", {"location": "westus", "properties": {"creationData": {"createOption": "Copy", "sourceResourceId": C + "/snapshots/s1"}}})) == "OperationNotAllowed")
    a.handle("DELETE", C + "/disks/src", Q)
    _check("snapshot survives deleting its source disk and still restores", put(C + "/disks/r5", {"location": "eastus", "properties": {"creationData": {"createOption": "Copy", "sourceResourceId": C + "/snapshots/s1"}}})["body"]["sku"]["name"] == "Premium_LRS")
    _check("delete snapshot", a.handle("DELETE", C + "/snapshots/s1", Q)["status"] in (200, 204) and a.handle("GET", C + "/snapshots/s1", Q)["status"] == 404)
    _check("disk from a deleted snapshot rejected", code(put(C + "/disks/r6", {"location": "eastus", "properties": {"creationData": {"createOption": "Copy", "sourceResourceId": C + "/snapshots/s1"}}})) == "ReferencedResourceNotFound")

    # VM restore points still work
    put(C + "/virtualMachines/vm1", {"location": "eastus", "properties": {"hardwareProfile": {"vmSize": "Standard_B1s"}}})
    rc = put(C + "/restorePointCollections/c1", {"location": "eastus", "properties": {"source": {"id": C + "/virtualMachines/vm1"}}})
    rp = put(C + "/restorePointCollections/c1/restorePoints/p1", {"properties": {}})
    _check("VM restore point still created", rc["status"] in (200, 201) and rp["status"] in (200, 201))
    print("disk snapshots: all checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
