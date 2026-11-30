# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""Azure managed disks (Microsoft.Compute/disks) + 'attach existing disk' on virtual machines, substrate-free (Nano / dev_server / offline ARM).

Real ARM resources with real validation and cross-resource checks, in the flat ARM state map used by azure_arm_core (hooks: handles /
validate / after_put / before_delete / on_delete, like azure_lb_core).

* ``disks`` -- sku (Standard_LRS, StandardSSD_LRS, Premium_LRS, StandardSSD_ZRS, Premium_ZRS, UltraSSD_LRS, PremiumV2_LRS),
  ``creationData.createOption`` Empty (needs diskSizeGB 1..32767) | Copy / Restore (``sourceResourceId`` must be an existing disk or
  snapshot, size defaults from it) | FromImage | Import | Upload; the size can only grow (shrinking is rejected), and growing a disk that
  is attached to a VM needs that VM stopped/deallocated; the SKU of an attached disk cannot change. Derived: ``diskState``
  (Unattached | Attached), ``managedBy`` / ``managedByExtended``, ``timeCreated``, ``uniqueId``, provisioned IOPS / MBps from the SKU+size tier.
* VM ``storageProfile.dataDisks`` with ``createOption: Attach`` + ``managedDisk.id`` -- the disk must exist, be in the VM's region, not be
  attached to another VM (409 ``DiskAlreadyAttached``), LUNs unique in 0..63; the disk's ``managedBy`` / ``diskState`` follow the VM list.
  A disk that is attached cannot be deleted (409 ``OperationNotAllowed``); deleting a VM detaches (never deletes) its attached data disks.

* ``snapshots`` (``Microsoft.Compute/snapshots``, azure.vms.disk_snapshots) -- a real ARM resource at resource-group and subscription scope.
  ``sku`` Standard_LRS | Premium_LRS | Standard_ZRS (incremental snapshots: Standard_* only); ``creationData.createOption`` Copy (``sourceResourceId`` =
  an existing managed disk or snapshot, SAME region) | CopyStart (cross-region copy of an incremental snapshot) | Import (``storageAccountId`` +
  ``sourceUri``) | Upload (``uploadSizeBytes``) | Empty (``diskSizeGB``); ``incremental``; ``diskSizeGB`` derived from the source (a snapshot
  cannot be shrunk and its creationData is immutable: 409 ``PropertyChangeNotAllowed``); derived ``timeCreated`` / ``uniqueId`` / ``diskState`` /
  ``incrementalSnapshotFamilyId`` / ``supportsHibernation`` / ``osType`` / ``hyperVGeneration`` (inherited from the source) / ``completionPercent``.
  ``POST .../beginGetAccess`` (``{access: Read, durationInSeconds}``) returns an ``accessSAS`` URL and puts the snapshot (or disk) in ``ActiveSAS``;
  ``POST .../endGetAccess`` revokes it; a snapshot/disk in ``ActiveSAS`` cannot be deleted (409 ``OperationNotAllowed``).
  A disk created with createOption Copy/Restore from a snapshot really works: it is created in the snapshot's region, takes the snapshot's size, and
  (when the request names no sku) the captured source disk's sku, osType and hyperVGeneration.
  REAL ARTIFACT: creating a snapshot freezes the source disk's ARM record (sku, size, zones, osType, encryption, tags, content digest) in the snapshot
  record (``_capture``) so that later edits to / deletion of the source disk do not change what a restore produces. DISK BLOCKS ARE NOT MODELLED
  in this simulator, so a snapshot carries the disk's record and metadata but no block data; the SAS URL has the real shape but serves no bytes.
  Copy/CopyStart complete instantly (``completionPercent`` 100, ``copyCompletionError`` is never set).

NOT modelled: the disk's blocks (no filesystem is ever exposed to a guest), disk encryption sets / CMK, shared disks (maxShares),
zone-redundant replication, snapshot block data, incremental block diffs (``incremental`` is a flag + family id + sku rule, not a delta chain).
"""
from __future__ import annotations

import datetime
import hashlib
import json
import re
import uuid

DISK = "microsoft.compute/disks"
VM = "microsoft.compute/virtualmachines"
SNAP = "microsoft.compute/snapshots"
SNAP_SKUS = ("Standard_LRS", "Premium_LRS", "Standard_ZRS")
SNAP_CREATE = ("Copy", "CopyStart", "Import", "Upload", "Empty")
_SNAP_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,78}[A-Za-z0-9_]$|^[A-Za-z0-9]$")
SKUS = ("Standard_LRS", "StandardSSD_LRS", "Premium_LRS", "StandardSSD_ZRS", "Premium_ZRS", "UltraSSD_LRS", "PremiumV2_LRS")
CREATE = ("Empty", "Copy", "Restore", "FromImage", "Import", "Upload", "ImportSecure", "UploadPreparedSecure")


def _err(status, code, message):
    return {"status": status, "headers": {}, "body": {"error": {"code": code, "message": message}}}


def handles(full_type: str) -> bool:
    return (full_type or "").lower() in (DISK, VM, SNAP)


def _perf(sku: str, gb: int):
    tiers = [(4, 120, 25), (8, 120, 25), (16, 500, 100), (32, 120, 25), (64, 240, 50), (128, 500, 100), (256, 1100, 125), (512, 2300, 150), (1024, 5000, 200), (2048, 7500, 250), (4096, 7500, 250), (8192, 16000, 500), (16384, 18000, 750), (32767, 20000, 900)]
    if sku.startswith("Premium_"):
        tiers = [(4, 120, 25), (8, 120, 25), (16, 120, 25), (32, 120, 25), (64, 240, 50), (128, 500, 100), (256, 1100, 125), (512, 2300, 150), (1024, 5000, 200), (2048, 7500, 250), (4096, 7500, 250), (8192, 16000, 500), (16384, 18000, 750), (32767, 20000, 900)]
        for cap, iops, mbps in tiers:
            if gb <= cap:
                return {"diskIOPSReadWrite": {4: 120, 8: 120, 16: 120, 32: 120, 64: 240, 128: 500, 256: 1100, 512: 2300, 1024: 5000, 2048: 7500}.get(cap, iops), "diskMBpsReadWrite": mbps}
    if sku.startswith("Standard_"):
        return {"diskIOPSReadWrite": 500, "diskMBpsReadWrite": 60}
    for cap, iops, mbps in tiers:
        if gb <= cap:
            return {"diskIOPSReadWrite": min(iops, 6000), "diskMBpsReadWrite": min(mbps, 750)}
    return {"diskIOPSReadWrite": 500, "diskMBpsReadWrite": 60}


def _vm_attachments(state: dict) -> dict:
    """{disk id lower: vm record} for every managed data disk referenced by a VM."""
    out = {}
    for rec in state.values():
        if (rec.get("_type") or "").lower() != VM:
            continue
        _sp = (rec.get("properties") or {}).get("storageProfile") or {}
        for d in list(_sp.get("dataDisks") or []) + [_sp.get("osDisk") or {}]:
            mid = str(((d or {}).get("managedDisk") or {}).get("id") or "").lower()
            if mid:
                out[mid] = rec
    return out


def _vm_stopped(vm: dict) -> bool:
    ps = str((vm.get("properties") or {}).get("powerState") or "PowerState/running").lower()
    return "deallocated" in ps or "stopped" in ps


def _norm_loc(v) -> str:
    return str(v or "").lower().replace(" ", "")


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def _validate_disk(state, rid, payload, existing):
    p = (payload or {}).get("properties") or {}
    sku = ((payload or {}).get("sku") or (existing or {}).get("sku") or {}).get("name") or "Standard_LRS"
    if sku not in SKUS:
        return _err(400, "InvalidParameter", f"sku.name must be one of {', '.join(SKUS)}.")
    cd = p.get("creationData") or (existing or {}).get("properties", {}).get("creationData") or {}
    opt = cd.get("createOption") or ("Empty" if not existing else None)
    if opt not in CREATE:
        return _err(400, "InvalidParameter", f"creationData.createOption is required and must be one of {', '.join(CREATE)}.")
    size = p.get("diskSizeGB", (existing or {}).get("properties", {}).get("diskSizeGB"))
    src = None
    if opt in ("Copy", "Restore"):
        src = state.get(str(cd.get("sourceResourceId") or "").lower())
        if src is None or (src.get("_type") or "").lower() not in (DISK, SNAP):
            return _err(400, "ReferencedResourceNotFound", f"creationData.sourceResourceId '{cd.get('sourceResourceId')}' does not name an existing disk or snapshot.")
        _dl = _norm_loc((payload or {}).get("location") or (existing or {}).get("location"))
        _sl = _norm_loc(src.get("location"))
        if _dl and _sl and _dl != _sl:
            return _err(400, "OperationNotAllowed", f"The source '{src.get('name')}' is in '{_sl}' but the disk is in '{_dl}'; a disk can only be created from a disk or snapshot in its own region.")
        if (src.get("_type") or "").lower() == SNAP and (src.get("properties") or {}).get("completionPercent", 100) < 100:
            return _err(409, "OperationNotAllowed", f"Snapshot '{src.get('name')}' is still being copied (completionPercent < 100).")
        if size is None:
            size = (src.get("properties") or {}).get("diskSizeGB")
        elif size < ((src.get("properties") or {}).get("diskSizeGB") or 0):
            return _err(400, "InvalidParameter", "diskSizeGB cannot be smaller than the source disk.")
    if opt == "Empty" and size is None:
        return _err(400, "InvalidParameter", "diskSizeGB is required when creationData.createOption is Empty.")
    if size is not None and (not isinstance(size, int) or isinstance(size, bool) or not 1 <= size <= 32767):
        return _err(400, "InvalidParameter", "diskSizeGB must be an integer between 1 and 32767.")
    if existing:
        old = (existing.get("properties") or {}).get("diskSizeGB")
        att = _vm_attachments(state).get((existing.get("id") or rid).lower())
        if size is not None and old and size < old:
            return _err(400, "OperationNotAllowed", f"Disk size cannot be reduced (current {old} GiB, requested {size} GiB).")
        if att is not None and size is not None and old and size > old and not _vm_stopped(att):
            return _err(409, "OperationNotAllowed", f"Cannot resize a disk attached to the running VM '{att.get('name')}': deallocate it first.")
        if att is not None and (existing.get("sku") or {}).get("name") not in (None, sku):
            return _err(409, "OperationNotAllowed", f"The SKU of a disk attached to VM '{att.get('name')}' cannot be changed; detach it first.")
    zones = (payload or {}).get("zones")
    if zones is not None and (not isinstance(zones, list) or any(str(z) not in ("1", "2", "3") for z in zones)):
        return _err(400, "InvalidParameter", "zones must be a list of '1', '2' or '3'.")
    return None


# ── snapshots ────────────────────────────────────────────────────────────────
def _validate_snapshot(state, rid, payload, existing):
    name = rid.rstrip("/").rsplit("/", 1)[-1]
    if not existing and not _SNAP_NAME.match(name):
        return _err(400, "InvalidParameter", f"The snapshot name '{name}' is invalid: 1-80 characters, letters, digits, underscores, periods and hyphens, starting with a letter or digit and ending with a letter, digit or underscore.")
    pl = payload or {}
    p = pl.get("properties") or {}
    ex = (existing or {}).get("properties") or {}
    loc = pl.get("location") or (existing or {}).get("location")
    if not loc:
        return _err(400, "LocationRequired", "The location property is required for this definition.")
    sku = (pl.get("sku") or (existing or {}).get("sku") or {}).get("name") or "Standard_LRS"
    if sku not in SNAP_SKUS:
        return _err(400, "InvalidParameter", f"sku.name must be one of {', '.join(SNAP_SKUS)}.")
    incremental = p.get("incremental", ex.get("incremental", False))
    if not isinstance(incremental, bool):
        return _err(400, "InvalidParameter", "incremental must be a boolean.")
    if incremental and sku == "Premium_LRS":
        return _err(400, "InvalidParameter", "Incremental snapshots support only the Standard_LRS and Standard_ZRS SKUs.")
    cd = p.get("creationData") or ex.get("creationData") or {}
    opt = cd.get("createOption")
    if opt not in SNAP_CREATE:
        return _err(400, "InvalidParameter", f"creationData.createOption is required and must be one of {', '.join(SNAP_CREATE)}.")
    if existing:
        old = ex.get("creationData") or {}
        for k in ("createOption", "sourceResourceId", "sourceUri", "storageAccountId"):
            if k in (p.get("creationData") or {}) and (p["creationData"][k] or None) != (old.get(k) or None):
                return _err(409, "PropertyChangeNotAllowed", f"Changing property 'creationData.{k}' is not allowed.")
        if "incremental" in p and p["incremental"] != ex.get("incremental", False):
            return _err(409, "PropertyChangeNotAllowed", "Changing property 'incremental' is not allowed.")
        osz = ex.get("diskSizeGB")
        if p.get("diskSizeGB") is not None and osz and p["diskSizeGB"] < osz:
            return _err(400, "OperationNotAllowed", f"Snapshot size cannot be reduced (current {osz} GiB, requested {p['diskSizeGB']} GiB).")
        return None
    size = p.get("diskSizeGB")
    if size is not None and (not isinstance(size, int) or isinstance(size, bool) or not 1 <= size <= 65536):
        return _err(400, "InvalidParameter", "diskSizeGB must be an integer between 1 and 65536.")
    if opt in ("Copy", "CopyStart"):
        sid = str(cd.get("sourceResourceId") or "")
        src = state.get(sid.lower())
        if not sid or src is None or (src.get("_type") or "").lower() not in (DISK, SNAP):
            return _err(400, "ReferencedResourceNotFound", f"creationData.sourceResourceId '{sid}' does not name an existing managed disk or snapshot.")
        sloc, dloc = _norm_loc(src.get("location")), _norm_loc(loc)
        stype = (src.get("_type") or "").lower()
        if opt == "Copy" and sloc != dloc:
            return _err(400, "OperationNotAllowed", f"Snapshot '{name}' is in '{dloc}' but the source '{src.get('name')}' is in '{sloc}'. Use createOption CopyStart (incremental source snapshot) to copy across regions.")
        if opt == "CopyStart":
            if stype != SNAP or not (src.get("properties") or {}).get("incremental"):
                return _err(400, "OperationNotAllowed", "createOption CopyStart requires an incremental snapshot as the source.")
            if not incremental:
                return _err(400, "InvalidParameter", "A CopyStart snapshot must be incremental.")
            if sloc == dloc:
                return _err(400, "OperationNotAllowed", "createOption CopyStart copies to a different region; use Copy within the same region.")
        if incremental and stype == SNAP and not (src.get("properties") or {}).get("incremental"):
            return _err(400, "OperationNotAllowed", "An incremental snapshot can only be created from a managed disk or another incremental snapshot.")
        if stype == DISK and (src.get("properties") or {}).get("diskState") == "ActiveUpload":
            return _err(409, "OperationNotAllowed", f"Disk '{src.get('name')}' has an upload in progress.")
        ssz = (src.get("properties") or {}).get("diskSizeGB") or 0
        if size is not None and size < ssz:
            return _err(400, "InvalidParameter", "diskSizeGB cannot be smaller than the source.")
    elif opt == "Import":
        if not cd.get("storageAccountId") or not cd.get("sourceUri"):
            return _err(400, "InvalidParameter", "createOption Import requires creationData.storageAccountId and creationData.sourceUri.")
        if size is None:
            return _err(400, "InvalidParameter", "diskSizeGB is required for createOption Import: the simulator cannot read the VHD to derive it.")
    elif opt == "Upload":
        ub = cd.get("uploadSizeBytes")
        if not isinstance(ub, int) or isinstance(ub, bool) or ub < 1:
            return _err(400, "InvalidParameter", "creationData.uploadSizeBytes is required for createOption Upload.")
    elif opt == "Empty" and size is None:
        return _err(400, "InvalidParameter", "diskSizeGB is required when creationData.createOption is Empty.")
    return None


def _capture_source(src: dict) -> dict:
    """Freeze the source disk/snapshot ARM record: this is the snapshot's real artifact (no block data in this simulator)."""
    sp = src.get("properties") or {}
    keep = {k: sp.get(k) for k in ("diskSizeGB", "osType", "hyperVGeneration", "encryption", "supportsHibernation", "networkAccessPolicy",
                                   "publicNetworkAccess", "purchasePlan", "securityProfile", "diskIOPSReadWrite", "diskMBpsReadWrite") if sp.get(k) is not None}
    cap = {"sourceId": src.get("id"), "sourceType": src.get("type"), "sourceUniqueId": sp.get("uniqueId"), "capturedAt": _now(),
           "sku": dict(src.get("sku") or {}), "zones": list(src.get("zones") or []), "tags": dict(src.get("tags") or {}), "properties": keep,
           "blockData": "not_modelled"}
    cap["digest"] = "sha256:" + hashlib.sha256(json.dumps({k: v for k, v in cap.items() if k != "capturedAt"}, sort_keys=True, default=str).encode()).hexdigest()
    return cap


def _snap_after_put(state, rec, payload, prev):
    p = rec.setdefault("properties", {})
    cd = p.get("creationData") or {}
    opt = cd.get("createOption")
    rec.setdefault("sku", {"name": "Standard_LRS"})
    rec["sku"].setdefault("tier", "Standard")
    if prev is None:
        p["uniqueId"] = str(uuid.uuid4())
        p["timeCreated"] = _now()
        p.setdefault("incremental", False)
        if opt in ("Copy", "CopyStart"):
            src = state.get(str(cd.get("sourceResourceId") or "").lower())
            if src is not None:
                sp = src.get("properties") or {}
                rec["_capture"] = _capture_source(src)
                if p.get("diskSizeGB") is None:
                    p["diskSizeGB"] = sp.get("diskSizeGB")
                for k in ("osType", "hyperVGeneration", "supportsHibernation"):
                    if p.get(k) in (None, "") and sp.get(k) is not None:
                        p[k] = sp[k]
                cd["sourceUniqueId"] = sp.get("uniqueId")
                p["creationData"] = cd
                if p.get("incremental"):
                    p["incrementalSnapshotFamilyId"] = sp.get("incrementalSnapshotFamilyId") or str(uuid.uuid5(uuid.NAMESPACE_URL, (src.get("id") or "").lower() if (src.get("_type") or "").lower() == DISK else str(sp.get("incrementalSnapshotFamilyId"))))
        elif opt == "Upload":
            p["diskSizeGB"] = p.get("diskSizeGB") or -(-int(cd["uploadSizeBytes"]) // 1024 ** 3)
            rec["_capture"] = {"sourceId": None, "capturedAt": _now(), "blockData": "not_modelled", "properties": {}}
        else:
            rec["_capture"] = {"sourceId": cd.get("sourceUri"), "capturedAt": _now(), "blockData": "not_modelled", "properties": {}}
        if opt in ("Import", "Empty", "Upload") and p.get("incremental"):
            p["incrementalSnapshotFamilyId"] = str(uuid.uuid4())
        p["completionPercent"] = 100.0 if opt == "CopyStart" else p.get("completionPercent", 100.0)
        if opt != "CopyStart":
            p.pop("completionPercent", None)
        p.setdefault("supportsHibernation", False)
        p.setdefault("networkAccessPolicy", "AllowAll")
        p.setdefault("publicNetworkAccess", "Enabled")
    gb = int(p.get("diskSizeGB") or 0)
    p["diskSizeBytes"] = gb * 1024 ** 3
    p["diskState"] = "ActiveSAS" if rec.get("_sas") else "Unattached"
    p["provisioningState"] = "Succeeded"


def access_action(state, rec, action, payload):
    """POST .../{disks|snapshots}/{name}/beginGetAccess | endGetAccess (grant / revoke a SAS)."""
    is_snap = (rec.get("_type") or "").lower() == SNAP
    p = rec.setdefault("properties", {})
    if action == "begingetaccess":
        acc = (payload or {}).get("access")
        dur = (payload or {}).get("durationInSeconds")
        if acc not in ("None", "Read", "Write"):
            return _err(400, "InvalidParameter", "access must be one of None, Read, Write.")
        if acc == "Write" and is_snap:
            return _err(400, "InvalidParameter", "A snapshot can only be granted Read access.")
        if not isinstance(dur, int) or isinstance(dur, bool) or dur < 1:
            return _err(400, "InvalidParameter", "durationInSeconds is required and must be a positive integer.")
        if dur > 365 * 86400:
            return _err(400, "InvalidParameter", "durationInSeconds cannot exceed 365 days.")
        if not is_snap and p.get("diskState") == "Attached" and acc == "Write":
            return _err(409, "OperationNotAllowed", f"Disk '{rec.get('name')}' is attached; detach it before granting Write access.")
        exp = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=dur)
        sig = hashlib.sha256(f"{rec.get('id')}{uuid.uuid4()}".encode()).hexdigest()[:43]
        host = "md-" + hashlib.sha256((rec.get("id") or "").lower().encode()).hexdigest()[:12] + ".z1.blob.storage.azure.net"
        sas = (f"https://{host}/{p.get('uniqueId') or uuid.uuid4()}/abcd?sv=2018-03-28&sr=b&si={uuid.uuid4()}&sig={sig}"
               f"&se={exp.strftime('%Y-%m-%dT%H:%M:%SZ')}&sp={'r' if acc == 'Read' else 'rw'}")
        rec["_sas"] = {"access": acc, "expires": exp.isoformat().replace("+00:00", "Z")}
        p["diskState"] = "ActiveSAS" if acc == "Read" else "ActiveUpload"
        return {"status": 200, "headers": {}, "body": {"accessSAS": sas}}
    if action == "endgetaccess":
        rec.pop("_sas", None)
        p["diskState"] = "Attached" if rec.get("managedBy") else "Unattached"
        return {"status": 200, "headers": {}, "body": {}}
    return None


def _validate_vm(state, rid, payload, existing):
    dd = (((payload or {}).get("properties") or {}).get("storageProfile") or {}).get("dataDisks")
    if dd is None:
        return None
    loc = ((payload or {}).get("location") or (existing or {}).get("location") or "").lower().replace(" ", "")
    att = _vm_attachments(state)
    luns = set()
    for d in dd:
        lun = (d or {}).get("lun")
        if not isinstance(lun, int) or isinstance(lun, bool) or not 0 <= lun <= 63:
            return _err(400, "InvalidParameter", "Every data disk needs an integer lun between 0 and 63.")
        if lun in luns:
            return _err(400, "InvalidParameter", f"Data disk LUN {lun} is used more than once.")
        luns.add(lun)
        mid = str(((d or {}).get("managedDisk") or {}).get("id") or "")
        if not mid:
            continue                                   # an inline (create-and-attach) disk
        disk = state.get(mid.lower())
        if disk is None or (disk.get("_type") or "").lower() != DISK:
            return _err(400, "ReferencedResourceNotFound", f"Managed disk '{mid}' (LUN {lun}) was not found.")
        dloc = (disk.get("location") or "").lower().replace(" ", "")
        if loc and dloc and loc != dloc:
            return _err(400, "OperationNotAllowed", f"Disk '{disk.get('name')}' is in '{dloc}' but the VM is in '{loc}'; a disk can only be attached to a VM in its own region.")
        other = att.get(mid.lower())
        if other is not None and (other.get("id") or "").lower() != rid.lower():
            return _err(409, "DiskAlreadyAttached", f"Disk '{disk.get('name')}' is already attached to virtual machine '{other.get('name')}'; detach it before attaching it elsewhere.")
    return None


def validate(state, full_type, rid, payload, existing, sub, rg):
    ft = full_type.lower()
    if ft == DISK:
        return _validate_disk(state, rid, payload, existing)
    if ft == VM:
        return _validate_vm(state, rid, payload, existing)
    if ft == SNAP:
        return _validate_snapshot(state, rid, payload, existing)
    return None


def _refresh(state):
    att = _vm_attachments(state)
    for rec in state.values():
        if (rec.get("_type") or "").lower() != DISK:
            continue
        p = rec.setdefault("properties", {})
        vm = att.get((rec.get("id") or "").lower())
        cd = p.get("creationData") or {}
        if p.get("diskSizeGB") is None and cd.get("createOption") in ("Copy", "Restore"):
            src = state.get(str(cd.get("sourceResourceId") or "").lower())
            p["diskSizeGB"] = ((src or {}).get("properties") or {}).get("diskSizeGB")
        gb = int(p.get("diskSizeGB") or 0)
        p["diskSizeBytes"] = gb * 1024 ** 3
        p["diskState"] = "ActiveSAS" if rec.get("_sas") and not vm else "Attached" if vm else "Unattached"
        p.setdefault("uniqueId", str(uuid.uuid4()))
        p.setdefault("timeCreated", datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z"))
        p["provisioningState"] = "Succeeded"
        p.update(_perf((rec.get("sku") or {}).get("name") or "Standard_LRS", gb))
        if vm:
            rec["managedBy"] = vm.get("id")
        else:
            rec.pop("managedBy", None)


def _disk_from_snapshot(state, rec, payload, prev):
    """A NEW disk created from a snapshot takes the snapshot's captured source attributes unless the request set them."""
    if prev is not None:
        return
    p = rec.setdefault("properties", {})
    cd = p.get("creationData") or {}
    if cd.get("createOption") not in ("Copy", "Restore"):
        return
    src = state.get(str(cd.get("sourceResourceId") or "").lower())
    if src is None:
        return
    sp = src.get("properties") or {}
    cd["sourceUniqueId"] = sp.get("uniqueId")
    p["creationData"] = cd
    if (src.get("_type") or "").lower() == SNAP:
        cap = src.get("_capture") or {}
        if not (payload or {}).get("sku") and (cap.get("sku") or {}).get("name") in SKUS:
            rec["sku"] = {"name": cap["sku"]["name"], "tier": "Premium" if cap["sku"]["name"].startswith("Premium") else "Standard"}
        if not (payload or {}).get("zones") and cap.get("zones"):
            rec["zones"] = list(cap["zones"])
    for k in ("osType", "hyperVGeneration"):
        if (p.get(k) in (None, "")) and sp.get(k):
            p[k] = sp[k]


def after_put(state, rec, payload, prev=None):
    if (rec.get("_type") or "").lower() == SNAP:
        _snap_after_put(state, rec, payload, prev)
        return
    _disk_from_snapshot(state, rec, payload, prev)
    _refresh(state)
    if (rec.get("_type") or "").lower() == DISK:
        rec.setdefault("sku", {"name": "Standard_LRS"}).setdefault("tier", "Premium" if str(rec["sku"].get("name", "")).startswith("Premium") else "Standard")


def before_delete(state, rec):
    if (rec.get("_type") or "").lower() == SNAP and rec.get("_sas"):
        return _err(409, "OperationNotAllowed", f"Snapshot '{rec.get('name')}' has an active shared access signature (SAS); revoke it (endGetAccess) before deleting.")
    if (rec.get("_type") or "").lower() == DISK and rec.get("_sas"):
        return _err(409, "OperationNotAllowed", f"Disk '{rec.get('name')}' has an active shared access signature (SAS); revoke it (endGetAccess) before deleting.")
    if (rec.get("_type") or "").lower() == DISK:
        vm = _vm_attachments(state).get((rec.get("id") or "").lower())
        if vm is not None:
            return _err(409, "OperationNotAllowed", f"Disk '{rec.get('name')}' is attached to virtual machine '{vm.get('name')}' and cannot be deleted; detach it first.")
    return None


def on_delete(state, rec):
    if (rec.get("_type") or "").lower() == VM:
        _refresh(state)
