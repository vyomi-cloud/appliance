"""Cloud-provider plugin registry for the WASM (Nano) substrate.

ADDING A NEW CLOUD (Oracle, IBM, Alibaba, DigitalOcean, ...) is additive:
write a module that subclasses CloudProvider, map its API operations to the
shared generic backends (object-store / nosql / queue / ...), and call
`register(MyCloud())`. No core change, no new storage logic, no fork — exactly
the ADR-001 model carried into the browser.

The service worker (sw.js) hands each intercepted SDK request to `dispatch()`,
which routes (provider, service, operation, params) to the right plugin.
"""
from __future__ import annotations

from typing import Any, Callable

from ..backends.store import Backends

# An operation handler: (backends, account, params) -> response dict
Handler = Callable[[Backends, str, dict], dict]


class CloudProvider:
    """Base class. A cloud declares its id + a map of (service, op) -> handler."""
    id: str = ""           # "aws" | "gcp" | "azure" | "oracle" | ...
    label: str = ""
    # how the SW recognises this cloud's requests (host suffix / path prefix /
    # x-amz-target style). Kept declarative so the SW stays provider-agnostic.
    match_hosts: tuple[str, ...] = ()
    match_paths: tuple[str, ...] = ()

    def handlers(self) -> dict[tuple[str, str], Handler]:
        """Return {(service, operation): handler}. Override in each cloud."""
        return {}


_REGISTRY: dict[str, CloudProvider] = {}

# ── Per-resource cloudsim event/activity log ────────────────────────────────
# Which operations count as "mutating" → recorded in the activity log. Keyed by
# the operation name the console dispatches (catalog CRUD + lifecycle + the few
# native sub-resource ops GCP/Azure funnel through _resource_dispatch). Reads
# (List/Get/Query/Scan/…) are intentionally NOT logged — only state changes.
_MUTATING_OPS = {
    "Create", "Update", "Delete", "Terminate", "Start", "Stop", "Reboot", "Modify",
    # native sub-resource ops seen on the _resource path (GCP cores)
    "CreateSubscription", "CreateDatabase", "DeleteObject", "PutObject", "Pause", "Resume", "Run", "Enable", "Disable", "Resize", "Upgrade", "Failover",
}
# GCP resource-detail tab writes (/api/gcp/sub/{service}/{op}/{name}) — logged on the parent.
_GCP_TAB_WRITES = ("Set", "Attach", "Detach", "Create", "Delete", "Grant", "Revoke", "Add", "Update", "Destroy",
                   "Restore", "Publish", "Seek", "Rotate", "Import", "Export", "Patch", "Promote", "Test")


def _emit_event(provider: str, service: str, resource: str, action: str,
                result: dict | None = None) -> None:
    """Best-effort: append one cloudsim event for a mutating op. NEVER raises —
    event logging must not break a request (that's a hard rule of the boundary)."""
    try:
        from core import nano_events
        ok = True
        if isinstance(result, dict) and result.get("ok") is False:
            ok = False
        status = "ok" if ok else (str(result.get("code")) if isinstance(result, dict) and result.get("code") else "error")
        detail = f"{action} {service}" + (f"/{resource}" if resource else "") + " " + (
            "completed" if ok else "failed: " + str((result or {}).get("message") or status))
        nano_events.record(provider=provider, service=service, resource=resource or "",
                           action=action, status=status, detail=detail)
    except Exception:
        pass


def _events_query(params: dict) -> dict:
    """Serve the console's resource-events fetch. params may carry
    {resource, provider, service, limit}. Returns {ok, events:[…]} newest-first."""
    try:
        from core import nano_events
        evs = nano_events.list_events(
            resource=params.get("resource") or None,
            provider=params.get("provider") or None,
            service=params.get("service") or None,
            limit=int(params.get("limit") or 200),
        )
        # The console's Activity tab reads the offline appliance's shape:
        # {at, event, detail:{name, …}} — project the store's events onto it so the
        # tab is filtered by resource and its Detail column is filled, like offline.
        out = []
        for e in evs:
            d = e.get("detail")
            d = dict(d) if isinstance(d, dict) else ({"note": d} if d else {})
            d.setdefault("name", e.get("resource", ""))
            d.setdefault("service", e.get("service", ""))
            d.setdefault("status", e.get("status", ""))
            out.append({**e, "at": e.get("ts", ""), "event": e.get("action", ""), "detail": d})
        return {"ok": True, "events": out}
    except Exception as e:
        return {"ok": True, "events": [], "error": str(e)}


def register(provider: CloudProvider) -> None:
    if not provider.id:
        raise ValueError("provider.id is required")
    _REGISTRY[provider.id] = provider


def providers() -> list[str]:
    return sorted(_REGISTRY)


def _resource_dispatch(backends: Backends, provider: str, operation: str,
                       account: str, params: dict) -> dict:
    """Generic catalog-driven CRUD, cloud-agnostic. The console drives every
    service the same way (list/create on collection_path, get/update/delete on
    resource_path), so one handler backs them all. `params.service` is the
    catalog service key (ec2, s3, iam, …); `params.name` the resource id."""
    svc = params.get("service", "")
    name = params.get("name", "")
    body = params.get("body") or {}
    out = _resource_dispatch_inner(backends, provider, operation, account, svc, name, body)
    if provider == "gcp":
        out = _gcp_fill_out(svc, operation, out)
    # cloudsim event: record mutating ops (best-effort). For a sub-resource op the
    # "resource" is the CHILD's name (body.name) when present, else the parent name.
    if operation in _MUTATING_OPS or (provider == "gcp" and operation.startswith(_GCP_TAB_WRITES)):
        res_name = str(body.get("name") or name or "") if operation in (
            "CreateSubscription", "CreateDatabase") else str(name or body.get("name") or "")
        _emit_event(provider, svc, res_name, operation, out)
    return out


def _ec2_launch_defaults(body: dict) -> dict:
    """An EC2 launch comes back fully described, like RunInstances: instance id,
    running state, addresses in the default VPC, AMI, AZ and launch time."""
    import time as _t
    import uuid as _u
    h = _u.uuid4().hex
    o = [int(h[i:i + 2], 16) for i in range(0, 8, 2)]
    out = dict(body or {})
    priv = f"10.0.{o[0] % 16 * 16 + o[1] % 16}.{o[2] % 250 + 4}"
    pub = f"54.{160 + o[0] % 80}.{o[1]}.{o[3] % 250 + 2}"
    out.setdefault("instance_id", "i-" + h[8:25])
    out.setdefault("instance_type", "t3.micro")
    out.setdefault("state", "running")
    out.setdefault("status", out["state"])
    out.setdefault("private_ip", priv)
    out.setdefault("public_ip", pub)
    out.setdefault("public_dns", "ec2-" + out["public_ip"].replace(".", "-") + ".compute-1.amazonaws.com")
    out.setdefault("image_id", "ami-0" + h[25:32] + h[:9])
    out.setdefault("availability_zone", "us-east-1a")
    out.setdefault("az", out["availability_zone"])
    out.setdefault("launch_time", _t.strftime("%Y-%m-%dT%H:%M:%S.000Z", _t.gmtime()))
    # Placement (default VPC + subnet, default / launch-wizard security group),
    # the primary ENI, root volume and IAM profile: core/aws_console_detail.
    from . import aws_core_adapter as _A
    return _A.ec2_apply_launch(out)


def _gcp_fill(svc: str, rec):
    """A GCP resource comes back described the way the real API describes it: the
    fields every grid column reads (state, location, created/updated time, …) are
    filled with provider-shaped defaults when the create form left them out."""
    if not isinstance(rec, dict) or not rec.get("name"):
        return rec
    import time as _t
    now = _t.strftime("%Y-%m-%dT%H:%M:%S.000000Z", _t.gmtime())
    name = str(rec["name"]).rsplit("/", 1)[-1]
    d = {
        "firestore": {"type": "FIRESTORE_NATIVE", "locationId": "us-central1", "state": "READY"},
        "functions": {"state": "ACTIVE", "runtime": "python312", "entryPoint": "handler",
                      "createTime": now, "updateTime": now},
        "apigateway": {"displayName": name, "state": "ACTIVE", "createTime": now},
        "vpc": {"autoCreateSubnetworks": True, "mtu": 1460, "routingConfig": {"routingMode": "REGIONAL"},
                "creationTimestamp": now},
        "eventarc": {"event_provider": "google.cloud.pubsub.topic.v1.messagePublished",
                     "destination": "cloud-run", "region": "us-central1", "state": "ACTIVE"},
        "secretmanager": {"created": rec.get("createTime") or now, "latest_version": "1",
                          "replication": "automatic"},
        "kms": {"keyring": "demo", "algorithm": "GOOGLE_SYMMETRIC_ENCRYPTION",
                "protection": "SOFTWARE", "state": "ENABLED"},
        "compute": {"zone": "us-central1-a", "machineType": "e2-medium"},
    }.get(svc)
    if not d:
        return rec
    out = dict(rec)
    if svc == "kms":
        prim = out.get("primary") if isinstance(out.get("primary"), dict) else {}
        d = {**d, "algorithm": prim.get("algorithm") or d["algorithm"],
             "protection": prim.get("protectionLevel") or d["protection"],
             "state": prim.get("state") or d["state"]}
    if svc == "secretmanager" and isinstance(out.get("replication"), dict):
        d = {k: v for k, v in d.items() if k != "replication"}
        out["replication"] = "automatic" if "automatic" in out["replication"] else "user-managed"
    for k, v in d.items():
        if out.get(k) in (None, "", [], {}):
            out[k] = v
    return out


def _gcp_fill_out(svc: str, operation: str, out):
    if not isinstance(out, dict) or not out.get("ok", True):
        return out
    if operation == "List" and isinstance(out.get("items"), list):
        return {**out, "items": [_gcp_fill(svc, r) for r in out["items"]]}
    if operation in ("Create", "Get", "Update"):
        return _gcp_fill(svc, out)
    return out


def _resource_dispatch_inner(backends: Backends, provider: str, operation: str,
                             account: str, svc: str, name: str, body: dict) -> dict:
    # GCP: the 7 conformance-core services are served by the proven cores (the
    # same ones the relay serves over native google-cloud-* wire), not the
    # generic store. Lazy import to avoid load-order coupling (like _arm_dispatch).
    if provider == "gcp":
        from . import gcp_core_adapter as _gca
        if svc in _gca.GCP_CORE_SERVICES:
            return _gca.resource_op(svc, operation, name, body)
        # Resource-detail tab ops on generic-store parents (compute, vpc, functions, …).
        if _gca.is_tab_op(svc, operation):
            return _gca.tab_dispatch(svc, operation, name, body, backends.resources, account)
        _gca.bridge_pre(svc, operation, account, backends.resources, _gcp_fill)   # console <-> native store (VPC)
    if provider == "azure":
        from . import azure_core_adapter as _aca
        if svc in _aca.AZURE_DP_SERVICES:
            return _aca.resource_op(svc, operation, name, body)
    r = backends.resources
    if name and provider == "aws" and svc == "ec2" and r.get(provider, account, svc, name) is None:
        # The grid links an instance by its i-… id, the store keys it by Name tag.
        name = next((k for k, v in r.collections.get(provider + "/" + account + "/" + svc, {}).items()
                     if v.get("instance_id") == name), name)
    if operation == "List":
        return {"ok": True, "items": r.list(provider, account, svc)}
    if operation == "Create":
        if provider == "aws" and svc == "ec2":
            body = _ec2_launch_defaults(body)
        if provider == "gcp":   # stored described, so created/updated times stay fixed
            body = _gcp_fill(svc, body)
            if svc in ("compute", "functions"):   # described like instances.get / functions.get
                from core import gcp_console_tabs as _gct
                body = (_gct.describe_instance(body, "demo", body.get("zone") or "us-central1-a") if svc == "compute"
                        else _gct.describe_function(body, "nano-project", "us-central1"))
        created = r.create(provider, account, svc, body)
        if provider == "gcp":
            from . import gcp_core_adapter as _gca
            _gca.bridge_post_create(svc, account, r, created)
        return {"ok": True, **created}
    if operation == "Get":
        rec = r.get(provider, account, svc, name)
        if rec and provider == "aws" and svc == "ec2":
            from . import aws_core_adapter as _A   # instances launched before placement was modeled
            rec = _A._ec2_rec(backends, account, {"name": name}) or rec
        if not rec and name == "_settings":
            # Detail-tab settings that were never saved: an empty record, so the
            # tab renders each field's default (not a 404 for a normal state).
            return {"ok": True, "name": name}
        return {"ok": True, **rec} if rec else {"ok": False, "code": "NotFound", "name": name}
    if operation == "Update":
        rec = r.update(provider, account, svc, name, body)
        return {"ok": True, **rec} if rec else {"ok": False, "code": "NotFound", "name": name}
    if provider == "aws" and svc == "ec2" and operation in ("Delete", "Terminate", "Stop", "Start"):
        # Termination / stop protection and the state-transition reason (core/aws_console_detail).
        rec = r.get(provider, account, svc, name)
        if rec is not None:
            from . import aws_core_adapter as _A
            err = _A.ec2_guard(rec, "Terminate" if operation == "Delete" else operation)
            if err:
                return err
    if operation == "Delete":
        ok = r.delete(provider, account, svc, name)
        if provider == "gcp":
            from . import gcp_core_adapter as _gca
            _gca.bridge_post_delete(svc, name)
        return {"ok": ok, "code": None if ok else "NotFound", "name": name}
    # Lifecycle actions for compute-like resources (EC2 instances, GCE VMs, RDS
    # DBs, …). The console POSTs collection/{name}/{start,stop,reboot,terminate};
    # flip the in-store record's state/status so the grid reflects it. EC2 reads
    # `state` (running/stopped); RDS/most others read `status` — patch both.
    if operation in ("Start", "Stop", "Reboot"):
        rec = r.get(provider, account, svc, name)
        if not rec:
            return {"ok": False, "code": "NotFound", "name": name}
        st, status = {
            "Start":  ("running", "available"),
            "Stop":   ("stopped", "stopped"),
            "Reboot": ("running", "available"),
        }[operation]
        if provider == "gcp" and svc == "compute":   # GCE instance status values
            status = "TERMINATED" if operation == "Stop" else "RUNNING"
        updated = r.update(provider, account, svc, name, {"state": st, "status": status})
        return {"ok": True, **(updated or {"name": name, "state": st, "status": status})}
    if operation == "Terminate":
        # EC2 terminate == remove the instance (console then refetches the list).
        ok = r.delete(provider, account, svc, name)
        return {"ok": ok, "code": None if ok else "NotFound", "name": name}
    return {"ok": False, "code": "UnsupportedOperation", "operation": operation}


def _arm_event(method: str, scope: str, typ: str, name: str) -> None:
    """Activity log for an ARM write: recorded against the resource it belongs to
    (``scope``'s name), with the ARM operation name (``<type>/write|delete|action``)."""
    try:
        from core import nano_events
        verb = {"DELETE": "delete", "POST": "action"}.get(method.upper(), "write")
        top = scope.rstrip("/").split("/")[-1]
        nano_events.record(provider="azure", service=typ, resource=top, action=f"{typ}/{verb}",
                           status="ok", detail=f"{method.upper()} {typ} {name}".strip())
    except Exception:
        pass


class _NanoBlobHook:
    """The in-browser blob core (shared registry store) for ARM operations that read or
    write blobs (API Management backup/restore). Nano's blob store is one account."""

    def _store(self):
        from core import nano_registry
        return nano_registry.get()["az_blob"]

    def exists(self, account, container):
        return self._store().container_exists(container)

    def put(self, account, container, name, data, content_type):
        from core import azure_blob_core as bc
        bc.dispatch(self._store(), "PUT", f"/{container}/{name}", {}, {"x-ms-blob-type": "BlockBlob",
                    "content-type": content_type, "x-ms-blob-content-type": content_type}, data)

    def get(self, account, container, name):
        from core import azure_blob_core as bc
        r = bc.dispatch(self._store(), "GET", f"/{container}/{name}", {}, {}, b"")
        return r.body if getattr(r, "status", 404) == 200 else None


def _arm_child_deleted(full_type: str, rec: dict, state: dict) -> None:
    """A resource left ARM state (DELETE or resource-group cascade). Nano's Key Vault
    data plane is ONE store shared by all vaults (the SW route carries no vault name),
    so once the LAST vault is gone nothing may stay readable: purge secrets + keys."""
    if full_type.lower() != "microsoft.keyvault/vaults":
        return
    if any(isinstance(r, dict) and str(r.get("type", "")).lower() == "microsoft.keyvault/vaults"
           for r in state.values()):
        return
    from core import nano_registry
    reg = nano_registry.get()
    sec, keys = reg["az_kvsec"], reg["az_kvkeys"]
    for n in list(sec.names()):
        sec.drop_secret(n)
    sec.persist()
    for k in list(keys.key_ids()):
        keys.drop_key(k)


def _arm_dispatch(backends: Backends, method: str, params: dict) -> dict:
    """Native Azure Resource Manager control plane. Unlike the generic
    catalog CRUD (which rides /api/{cloud}/{service} paths), the Azure console
    speaks real ARM — /subscriptions/{sub}/resourceGroups/{rg}/providers/
    Microsoft.X/{type}/{name}?api-version= — served verbatim by the substrate-
    free AzureArm core (the in-WASM analogue of azure_services.handle_arm).
    `operation` carries the HTTP method; params carries {path, query, body}.
    Returns the raw HTTP envelope under __http so the SW can honour the real
    ARM status code, headers (Azure-AsyncOperation/Location) and body."""
    # The native-wire router wires the ARM state to its sibling stores (ACR, Key Vault secrets, SQL/Blob stores) and installs the
    # Azure Monitor hooks (request telemetry, per-resource metric definitions/series). Build it before ARM serves anything so
    # ARM-only sessions behave like /_wire ones (otherwise metricDefinitions lack the measured request metrics).
    try:
        from wasm.providers import wire_adapter
        wire_adapter.router()
    except Exception:
        import traceback; traceback.print_exc()
    arm = getattr(backends, "_azure_arm", None)
    if arm is None:
        # Prefer the SHARED registry instance (the one nano_persist captures/
        # restores) so ARM resources + children are reload-durable; only build a
        # standalone one if the registry is unavailable (isolated tests).
        try:
            from core import nano_registry
            arm = nano_registry.get().get("az_arm")
        except Exception:
            arm = None
        if arm is None:
            from core.azure_arm_core import AzureArm
            arm = AzureArm()
        backends._azure_arm = arm
    if getattr(arm, "on_event", None) is None:
        arm.on_event = _arm_event
    if getattr(arm, "blob_hook", None) is None:
        arm.blob_hook = _NanoBlobHook()
    if getattr(arm, "on_child_delete", None) is None:
        arm.on_child_delete = _arm_child_deleted
    if params.get("origin"):
        arm._public_base = params["origin"]      # shown endpoints point at THIS Nano origin
    resp = arm.handle(method, params.get("path", ""),
                      params.get("query") or {}, params.get("body"))
    if params.get("origin"):   # endpoints shown to the user are on the local relay (what their SDK/CLI reaches), not the real cloud host
        from core import public_origin
        resp = dict(resp); resp["body"] = public_origin.patch_arm_response(params.get("path", ""), resp["status"], resp.get("body"), params["origin"])
    return {"ok": resp["status"] < 400, "__http": resp}


# Per-resource weights — kept identical to the appliance's host-distribution
# (server.py) so the Nano dashboard reports the SAME footprint the full appliance
# would: a VM ~ 2 vCPU / 2 GiB / 8 GB, a light resource (bucket, table, key, …) ~ 1/4 VM.
_PER_VM = {"vcpu": 2.0, "ram_mb": 2048, "disk_mb": 8192}
_PER_LIGHT = {"vcpu": 0.5, "ram_mb": 512, "disk_mb": 2048}
# Which catalog/ARM service keys count as a VM (heavier weight) per cloud.
_VM_SERVICES = {
    "aws": {"ec2", "rds"},
    "gcp": {"compute", "gce", "instances", "computeengine"},
    "azure": {"microsoft.compute/virtualmachines"},
}


def _weigh(resources: int, vms: int) -> dict:
    light = max(0, resources - vms)
    return {
        "vcpus":   round(vms * _PER_VM["vcpu"]   + light * _PER_LIGHT["vcpu"],   2),
        "ram_mb":  int(vms * _PER_VM["ram_mb"]   + light * _PER_LIGHT["ram_mb"]),
        "disk_mb": int(vms * _PER_VM["disk_mb"]  + light * _PER_LIGHT["disk_mb"]),
    }


def _logs_group_count() -> int:
    """CloudWatch Logs groups held by the shared in-browser store (core/logs_core.py)."""
    try:
        from core import nano_registry
        return len(nano_registry.get()["logs"].log_groups)
    except Exception:
        return 0


def _elb_census():
    from core import nano_registry
    return nano_registry.get()["elbv2"].load_balancers


def _census_dispatch(backends: Backends, provider: str) -> dict:
    """Count the LIVE in-memory resources this page's backend holds for `provider`,
    across every core store, and weight them the same way the appliance does. The
    console page runs this and persists the result so the (Pyodide-less) dashboard
    can show a REAL per-cloud footprint instead of a nominal per-space estimate."""
    provider = (provider or "").lower()
    by_service: dict[str, int] = {}
    vms = 0
    try:
        # AWS data-plane services are served by the proven cores (module-level
        # singletons in aws_core_adapter), not the generic ResourceStore — count
        # them via the same list handlers the console uses.
        if provider == "aws":
            from . import aws_core_adapter as A
            aws_counts = {
                "s3":             len(A.s3_list_buckets().get("buckets", [])),
                "dynamodb":       len(A.ddb_list_tables().get("tables", [])),
                "kms":            len(A.kms_list_keys().get("value", [])),
                "secretsmanager": len(A.secrets_list().get("value", [])),
                "sqs":            len(A.sqs_list_queues().get("queues", [])),
                "cloudwatch":     len(A.cw_list().get("items", [])),
                "iam": (len(A.iam_list_users().get("users", [])) +
                        len(A.iam_list_roles().get("roles", [])) +
                        len(A.iam_list_policies().get("policies", [])) +
                        len(A.iam_list_groups().get("groups", []))),
                "rds":            len(A.rds_list().get("databases", [])),
                "logs":           _logs_group_count(),
                "elbv2":          len(_elb_census()),
                "sns":            len(A.MSG.topics),
            }
            try:   # API Gateway V2 lives in the shared registry store (console + relay wire)
                from core import nano_registry
                aws_counts["apigatewayv2"] = len(nano_registry.get()["apigwv2"].apis)
            except Exception:
                pass
            try:   # Systems Manager parameters live in the shared registry store
                from core import nano_registry
                aws_counts["ssm"] = len(nano_registry.get()["ssm"].parameters)
            except Exception:
                pass
            try:   # Step Functions lives in the shared registry store (console + relay wire)
                from core import nano_registry
                aws_counts["stepfunctions"] = len(nano_registry.get()["sfn"].machines)
            except Exception:
                pass
            try:   # Lambda + API Gateway + VPC live in the shared registry's compute store
                from . import dataplane_adapter as DP
                aws_counts["lambda"] = len(DP.lambda_list().get("functions", []))
                aws_counts["apigateway"] = len(DP.apigw_list().get("apis", []))
                aws_counts["vpc"] = len(DP.vpc_list().get("vpcs", []))
                aws_counts["eventbridge"] = len(DP.extras_list({"key": "eventbridge/rules"}).get("value", []))
            except Exception:
                pass
            try:   # Kinesis Data Streams live in the shared registry store (console + relay wire)
                from core import nano_registry
                aws_counts["kinesis"] = len(nano_registry.get()["kinesis"].streams)
            except Exception:
                pass
            for svc, n in aws_counts.items():
                if n:
                    by_service[svc] = by_service.get(svc, 0) + n
            vms += aws_counts["rds"]  # DB instances are VM-like

            # Console compute/network models (dataplane_adapter, persisted registry):
            # Lambda functions, API Gateway APIs, VPCs, and the generic "extras" CRUD
            # (EventBridge rules, EBS volumes, snapshots, …) keyed "service/kind".
            from . import dataplane_adapter as DP
            dp_counts = {
                "lambda":     len(DP.lambda_list().get("functions", [])),
                "apigateway": len(DP.apigw_list().get("apis", [])),
                "vpc":        len(DP.vpc_list().get("vpcs", [])),
            }
            for key, coll in DP._EXTRAS.items():
                dp_counts[key.split("/")[0]] = dp_counts.get(key.split("/")[0], 0) + len(coll)
            for svc, n in dp_counts.items():
                if n:
                    by_service[svc] = by_service.get(svc, 0) + n

        # Generic catalog CRUD collections (EC2, Lambda, and every GCP service)
        # live in the shared ResourceStore, namespaced "provider/account/service".
        vm_svcs = _VM_SERVICES.get(provider, set())
        prefix = provider + "/"
        for key, coll in getattr(backends.resources, "collections", {}).items():
            if not key.startswith(prefix):
                continue
            svc = key.rsplit("/", 1)[-1]
            n = len(coll)
            if not n:
                continue
            by_service[svc] = by_service.get(svc, 0) + n
            if svc.lower() in vm_svcs:
                vms += n

        # Data-plane cores (Azure blob/queue/cosmos/key vault/service bus/sql/rbac and
        # GCP storage/firestore/kms/secrets/pubsub/iam/cloudsql) hold their resources in
        # the cores' own stores, not the ResourceStore — count them via the same list
        # handlers the console uses so created resources reach the savings metrics.
        if provider == "azure":
            from . import azure_core_adapter as AZ
            from . import dataplane_adapter as DP
            for svc in ("blobcontainers", "cosmosdbs", "kvsecrets", "kvkeys", "queues"):
                n = len(AZ.resource_op(svc, "List").get("items", []))
                if n:
                    by_service[svc] = by_service.get(svc, 0) + n
            dp_counts = {
                "servicebus": len(DP.sb_list().get("topics", [])),
                "azuresql":   len(DP.sql_list().get("servers", [])),
                "azurerbac":  len(DP.rbac_list().get("assignments", [])),
            }
            for svc, n in dp_counts.items():
                if n:
                    by_service[svc] = by_service.get(svc, 0) + n
        if provider == "gcp":
            from . import gcp_core_adapter as GC
            for svc in ("storage", "firestore", "kms", "secretmanager", "pubsub", "iam", "cloudsql", "cloudscheduler", "container", "iamcredentials", "monitoring", "redis", "artifactregistry"):
                n = len(GC.resource_op(svc, "List").get("items", []))
                if n:
                    by_service[svc] = by_service.get(svc, 0) + n

        # Azure resources live in the ARM core's flat state, keyed by resource id.
        if provider == "azure":
            arm = getattr(backends, "_azure_arm", None)
            # AzureArm keeps its flat map in `state` (lower-cased resource ids). Count
            # top-level resources only (<ns>/<type>/<name>); children (subnets, APIs, …)
            # have longer ids and are not separately billed resources.
            for rid in getattr(arm, "state", {}) or {}:
                i = rid.find("/providers/")
                if i < 0:
                    continue  # resource groups etc. have no /providers/ segment
                tail = rid[i + len("/providers/"):].split("/")
                if len(tail) != 3:
                    continue
                rtype = (tail[0] + "/" + tail[1]).lower()
                # Locks, auto-shutdown schedules and NICs are configuration, not billed resources.
                if rtype in ("microsoft.authorization/locks", "microsoft.devtestlab/schedules",
                             "microsoft.network/networkinterfaces"):
                    continue
                by_service[rtype] = by_service.get(rtype, 0) + 1
                if rtype in _VM_SERVICES["azure"]:
                    vms += 1
    except Exception as e:  # census is best-effort — never break a console
        return {"ok": True, "provider": provider, "resources": 0, "vms": 0,
                "by_service": {}, "error": str(e), **_weigh(0, 0)}

    resources = sum(by_service.values())
    return {"ok": True, "provider": provider, "resources": resources, "vms": vms,
            "by_service": by_service, **_weigh(resources, vms)}


# Verbs that begin a mutating per-cloud handler op (CreateBucket, DeleteTable,
# PutObject, PutItem, Invoke, …). Used to decide whether to log a handler-path op.
_MUTATING_PREFIXES = ("Create", "Delete", "Put", "Update", "Modify", "Start",
                      "Stop", "Reboot", "Terminate", "Invoke", "Send", "Purge",
                      "Authorize", "PutEvent")
# Common param keys that carry a resource name, in priority order.
_NAME_KEYS = ("name", "bucket", "table", "queue", "key", "id", "function", "topic")


def _handler_resource_name(params: dict) -> str:
    for k in _NAME_KEYS:
        v = params.get(k)
        if v:
            return str(v)
    return ""


# ── In-browser VM compute (wasm/vm): the instances that should have a VM ──────
# The page-side VM host (wasm/vm/nano-vm-host.js) reconciles real v86 VMs against
# this list: one entry per EC2 instance / Compute Engine instance / Azure VM in the
# stores, with the state it should be in and the cloud-specific login user + the
# public keys the user asked for at launch (GCE metadata ssh-keys, Azure osProfile).
# The VM's root filesystem lives in RAM, so memory is also the disk for `apk add` (OpenJDK 8 alone is ~100 MB).
_VM_MEM_MB = {"nano": 256, "micro": 512, "small": 512, "medium": 768, "large": 1024}


def _vm_mem(itype: str) -> int:
    from core import compute_sizes   # one source: the size's real RAM (capped at 1024) when Nano offers it, else the legacy mapping
    n = compute_sizes.nano_vm_mem_mb(itype)
    if n:
        return n
    t = str(itype or "").lower()
    for k, v in _VM_MEM_MB.items():
        if k in t:
            return v
    return 1024 if any(x in t for x in ("xlarge", "standard_b2", "standard_d", "e2-standard", "n2-")) else 512


def _aws_image_key(model: dict, inst: dict) -> str:
    """Which Nano catalog image (core/compute_sizes.py NANO_CATALOG) an EC2 instance's AMI is; Alpine (the default) when it is none of them."""
    from core import compute_sizes as cs
    img = (model.get("images") or {}).get(str(inst.get("image_id") or "")) or {}
    return img.get("nano_key") or cs.nano_image_key(img.get("name")) or cs.NANO_DEFAULT_KEY


def _gcp_image_key(store, inst: dict) -> str:
    from core import compute_sizes as cs
    try:
        from core import gcp_compute_instances_core as g
        return g.nano_image_key_of(store, inst)
    except Exception:
        return cs.NANO_DEFAULT_KEY


def _azure_image_key(props: dict) -> str:
    from core import compute_sizes as cs
    ref = (props.get("storageProfile") or {}).get("imageReference") or {}
    return cs.nano_image_key(":".join(str(ref.get(k) or "") for k in ("publisher", "offer", "sku"))) or cs.NANO_DEFAULT_KEY


def _wire_vms() -> list:
    """EC2 + GCE instances created through the native wire (v4 consoles, SDK, CLI): the vpc_core model's instances
    and the Compute Engine core's instances, as the same desired-state items the host reconciles."""
    out = []
    try:
        from core import nano_registry, vpc_core
        reg = nano_registry.get()
    except Exception:
        return out
    try:
        _model = vpc_core._model(reg["vpc_net"])
        for iid, r in (_model.get("instances") or {}).items():
            st = str(r.get("state") or "running").lower()
            img = str(r.get("image_id") or "").lower()
            user = "ubuntu" if "ubuntu" in img or "ubuntu" in str(r.get("platform_details") or "").lower() else "ec2-user"
            out.append({"cloud": "aws", "id": iid, "ref": iid, "name": r.get("name") or iid,
                        "desired": "terminate" if st in ("terminated", "shutting-down") else
                                   "stop" if st in ("stopped", "stopping") else "run",
                        "user": user, "mem_mb": _vm_mem(r.get("instance_type")), "keys": [],
                        "image": _aws_image_key(_model, r),
                        "key_name": r.get("key_name") or "", "instance_type": r.get("instance_type") or ""})
    except Exception:
        pass
    try:
        for key, r in (getattr(reg.get("gcp_compute_vm"), "instances", {}) or {}).items():
            n = str(r.get("name") or key).rsplit("/", 1)[-1]
            st = str(r.get("status") or "RUNNING").upper()
            keys, user = [], ""
            md = r.get("metadata")
            for it in (md.get("items") or []) if isinstance(md, dict) else []:
                if isinstance(it, dict) and it.get("key") in ("ssh-keys", "sshKeys"):
                    for line in str(it.get("value") or "").splitlines():
                        u, _, k = line.partition(":")
                        if k.strip().startswith(("ssh-", "ecdsa-")):
                            keys.append(k.strip()); user = user or u.strip()
            mt = str(r.get("machineType") or "").rsplit("/", 1)[-1]
            out.append({"cloud": "gcp", "id": "gce-" + n, "ref": n, "name": n,
                        "desired": "stop" if st in ("TERMINATED", "STOPPED", "STOPPING", "SUSPENDED", "SUSPENDING") else "run",
                        "user": user or "gcpuser", "mem_mb": _vm_mem(mt), "keys": keys, "image": _gcp_image_key(reg.get("gcp_compute_vm"), r),
                        "instance_type": mt, "zone": str(r.get("zone") or "").rsplit("/", 1)[-1]})
    except Exception:
        pass
    return out


def _vms_list(backends: Backends) -> dict:
    items = []
    colls = getattr(backends.resources, "collections", {}) or {}
    for key, coll in colls.items():
        prov, _, svc = key.partition("/")[0], None, key.rsplit("/", 1)[-1]
        if prov == "aws" and svc == "ec2":
            for name, r in coll.items():
                iid = r.get("instance_id") or name
                st = str(r.get("state") or "running").lower()
                img = str(r.get("image_id") or r.get("ami") or "").lower()
                user = "ubuntu" if "ubuntu" in img or "ubuntu" in str(r.get("platform_details") or "").lower() else "ec2-user"
                items.append({"cloud": "aws", "id": iid, "ref": iid, "name": r.get("name") or name,
                              "desired": "terminate" if st in ("terminated", "shutting-down") else
                                         "stop" if st in ("stopped", "stopping") else "run",
                              "user": user, "mem_mb": _vm_mem(r.get("instance_type")), "keys": [],
                              "key_name": r.get("key_name") or "", "instance_type": r.get("instance_type") or ""})
        elif prov == "gcp" and svc == "compute":
            for name, r in coll.items():
                n = str(r.get("name") or name).rsplit("/", 1)[-1]
                st = str(r.get("status") or "RUNNING").upper()
                keys, user = [], ""
                for it in ((r.get("metadata") or {}).get("items") or []) if isinstance(r.get("metadata"), dict) else []:
                    if isinstance(it, dict) and it.get("key") in ("ssh-keys", "sshKeys"):
                        for line in str(it.get("value") or "").splitlines():
                            u, _, k = line.partition(":")
                            if k.strip().startswith(("ssh-", "ecdsa-")):
                                keys.append(k.strip()); user = user or u.strip()
                mt = str(r.get("machineType") or "").rsplit("/", 1)[-1]
                items.append({"cloud": "gcp", "id": "gce-" + n, "ref": n, "name": n,
                              "desired": "stop" if st in ("TERMINATED", "STOPPED", "STOPPING", "SUSPENDED", "SUSPENDING") else "run",
                              "user": user or "gcpuser", "mem_mb": _vm_mem(mt), "keys": keys,
                              "instance_type": mt, "zone": str(r.get("zone") or "").rsplit("/", 1)[-1]})
    # The v4 consoles + the native SDK/CLI wire keep EC2 and Compute Engine instances in the shared core stores
    # (core/nano_registry vpc_net / gcp_compute_vm), not in the legacy console collections above.
    seen = {it["id"] for it in items}
    for it in _wire_vms():
        if it["id"] not in seen:
            items.append(it); seen.add(it["id"])
    arm = getattr(backends, "_azure_arm", None)
    if arm is None:
        try:
            from core import nano_registry
            arm = nano_registry.get().get("az_arm")
        except Exception:
            arm = None
    for rid, rec in (getattr(arm, "state", {}) or {}).items():
        i = rid.find("/providers/")
        tail = rid[i + len("/providers/"):].split("/") if i >= 0 else []
        if len(tail) != 3 or (tail[0] + "/" + tail[1]).lower() != "microsoft.compute/virtualmachines":
            continue
        props = rec.get("properties") or {}
        osp = props.get("osProfile") or {}
        keys = [k.get("keyData") for k in (((osp.get("linuxConfiguration") or {}).get("ssh") or {}).get("publicKeys") or [])
                if isinstance(k, dict) and k.get("keyData")]
        ps = str(props.get("powerState") or "").lower()
        n = rec.get("name") or tail[2]
        size = (props.get("hardwareProfile") or {}).get("vmSize") or ""
        items.append({"cloud": "azure", "id": "az-" + n, "ref": n, "name": n,
                      "desired": "stop" if ps.endswith(("stopped", "deallocated")) else "run",
                      "user": osp.get("adminUsername") or "azureuser", "mem_mb": _vm_mem(size), "keys": keys,
                      "image": _azure_image_key(props),
                      "instance_type": size, "resource_id": rec.get("id") or rid})
    return {"ok": True, "items": items}


def _vms_annotate(backends: Backends, params: dict) -> dict:
    """Stamp the live VM runtime facts (launch status, ssh port/command) onto the
    instance record so grids/describe show them like the offline appliance does."""
    cloud, ref, ann = params.get("cloud"), params.get("ref"), params.get("runtime") or {}
    r = backends.resources
    if cloud == "aws":
        for key, coll in (getattr(r, "collections", {}) or {}).items():
            if key.startswith("aws/") and key.endswith("/ec2"):
                for name, rec in coll.items():
                    if (rec.get("instance_id") or name) == ref:
                        rec.update(ann); return {"ok": True}
    if cloud == "gcp":
        for key, coll in (getattr(r, "collections", {}) or {}).items():
            if key.startswith("gcp/") and key.endswith("/compute"):
                for name, rec in coll.items():
                    if str(rec.get("name") or name).rsplit("/", 1)[-1] == ref:
                        rec.update(ann); return {"ok": True}
    try:   # wire-created instances (v4 consoles / SDK / CLI)
        from core import nano_registry, vpc_core
        reg = nano_registry.get()
        if cloud == "aws":
            rec = (vpc_core._model(reg["vpc_net"]).get("instances") or {}).get(ref)
            if rec is not None:
                rec.update(ann); return {"ok": True}
        if cloud == "gcp":
            for key, rec in (getattr(reg.get("gcp_compute_vm"), "instances", {}) or {}).items():
                if str(rec.get("name") or key).rsplit("/", 1)[-1] == ref:
                    rec.update(ann); return {"ok": True}
    except Exception:
        pass
    return {"ok": False, "code": "NotFound"}


def _vms_terminate(backends: Backends, params: dict) -> dict:
    """Terminate (delete) the instance record of one in-browser/remote VM, through the same cloud core a console Terminate/Delete would use.
    The host calls this for Google Cloud Shell instances when their Cloud Shell session ends (their container is gone, so the record must not
    stay 'pending')."""
    cloud, ref = params.get("cloud"), params.get("ref")
    try:
        from core import nano_registry, vpc_core, gcp_compute_instances_core as gce
        reg = nano_registry.get()
        if cloud == "aws":
            r = vpc_core.dispatch(reg["vpc_net"], {"Action": "TerminateInstances", "InstanceId.1": ref})
            return {"ok": r.status == 200, "code": "" if r.status == 200 else "TerminateFailed"}
        if cloud == "gcp":
            st = reg.get("gcp_compute_vm")
            for key, rec in list((getattr(st, "instances", {}) or {}).items()):
                if str(rec.get("name") or key).rsplit("/", 1)[-1] == ref:
                    r = gce.dispatch(st, "DELETE", "/compute/v1/" + key, {}, {}, b"")
                    return {"ok": r.status < 300, "code": "" if r.status < 300 else "DeleteFailed"}
        if cloud == "azure":
            arm = nano_registry.get().get("az_arm")
            for rid, rec in list((getattr(arm, "state", {}) or {}).items()):
                if "/virtualmachines/" in rid.lower() and (rec.get("name") or rid.rsplit("/", 1)[-1]) == ref:
                    out = _arm_dispatch(backends, "DELETE", {"path": rec.get("id") or rid, "query": {"api-version": "2024-07-01"}, "body": None})
                    return {"ok": True, "result": str(out)[:120]}
    except Exception as e:      # noqa: BLE001
        return {"ok": False, "code": "Error", "message": str(e)[:160]}
    return {"ok": False, "code": "NotFound"}


def dispatch(backends: Backends, provider: str, service: str, operation: str,
             account: str = "default", params: dict | None = None) -> dict:
    """Route one call to the right cloud plugin's handler."""
    # Per-resource cloudsim event/activity log query — provider-neutral pseudo
    # service (the console fetches a resource's events through this). Handled
    # BEFORE the provider lookup so it works even for a neutral provider id.
    if service == "_events":
        return _events_query(params or {})
    p = _REGISTRY.get(provider)
    if p is None:
        return {"ok": False, "code": "UnknownProvider", "provider": provider,
                "available": providers()}
    # Generic catalog-driven CRUD — handled centrally, not per-cloud, so a new
    # cloud's services get list/create/get/update/delete for free.
    if service == "_resource":
        return _resource_dispatch(backends, provider, operation, account, params or {})
    # Native Azure ARM control plane (real /subscriptions/* wire).
    if service == "_arm":
        return _arm_dispatch(backends, operation, params or {})
    # Key Vault secrets/keys data plane for the Azure console (native cores).
    if service == "_kv":
        from . import azure_core_adapter
        return azure_core_adapter.kv_raw(operation, params or {})
    # Live resource census for the dashboard's per-cloud footprint pies.
    if service == "_census":
        return _census_dispatch(backends, provider)
    # In-browser VM compute: which instances should have a running VM (wasm/vm).
    if service == "_vms":
        if operation == "Annotate":
            return _vms_annotate(backends, params or {})
        return _vms_terminate(backends, params or {}) if operation == "Terminate" else _vms_list(backends)
    h = p.handlers().get((service, operation))
    if h is None:
        return {"ok": False, "code": "UnsupportedOperation",
                "provider": provider, "service": service, "operation": operation}
    out = h(backends, account, params or {})
    out.setdefault("ok", True)
    # cloudsim event: record mutating per-cloud handler ops (CreateBucket, PutItem,
    # DeleteQueue, …). Best-effort — never breaks the request.
    if operation.startswith(_MUTATING_PREFIXES):
        _emit_event(provider, service, _handler_resource_name(params or {}), operation, out)
    return out
