# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""Organization Policy Service (orgpolicy.googleapis.com v2): constraint catalog, policy inheritance over the resource hierarchy,
effective policy, dry-run, and the request gate that enforces the constraints Vyomi has a hook for.

Pure stdlib; operates on the Resource Manager store (core/gcp_resourcemanager_core.ResourceManagerStore: projects, folders,
organizations, org_policies) so it loads under Pyodide (Nano) and on Mesh.

Policy document (v2): {"name": "<parent>/policies/<constraint>", "spec": {...}, "dryRunSpec": {...}, "etag"}
  spec = {"rules": [{"enforce": bool} | {"allowAll": true} | {"denyAll": true} | {"values": {"allowedValues": [...], "deniedValues": [...]}}],
          "inheritFromParent": bool, "reset": bool, "etag", "updateTime"}
Constraint ids are accepted as "iam.x" and "constraints/iam.x" (the store keeps whichever form the caller used; lookups try both).

Inheritance (documented behaviour, evaluated top-down org -> folders -> project):
  * no policy on a node            -> the node inherits its parent's effective policy;
  * `reset: true`                  -> parent policies are ignored, the constraint's default applies;
  * boolean constraints            -> the nearest policy decides (booleans never merge);
  * list constraints               -> `inheritFromParent: false` replaces the parent's policy; `true` merges: allowed and denied
                                      value sets are unioned, `allowAll`/`denyAll` from the child win over the parent's.
Conditional rules (`condition.expression`, tag based: resource.matchTag/matchTagId/hasTagKey/hasTagKeyId) are evaluated against the tag
bindings on the node and its ancestors: the first conditional rule whose condition is true applies, otherwise the unconditional rule.
Custom constraints (`organizations/N/customConstraints/custom.X`: resourceTypes, methodTypes CREATE|UPDATE, CEL `condition` over the request
body as `resource`, actionType ALLOW|DENY) are evaluated by the request gate wherever a policy enforces them.
"""
from __future__ import annotations

import re

try:
    from core import gcp_cel_core as _cel
except ImportError:  # pragma: no cover - Pyodide flat layout
    import gcp_cel_core as _cel  # type: ignore

# ------------------------------------------------------------------ constraint catalog
# name, kind (boolean|list), constraintDefault, displayName, description, service, hook (engine enforcement in Vyomi)
_C = [
    ("iam.disableServiceAccountCreation", "boolean", "Disable service account creation", "When enforced, service accounts cannot be created in the affected projects.", "iam", "gate"),
    ("iam.disableServiceAccountKeyCreation", "boolean", "Disable service account key creation", "When enforced, user-managed service account keys cannot be created.", "iam", "gate"),
    ("iam.disableServiceAccountKeyUpload", "boolean", "Disable service account key upload", "When enforced, uploading external public keys to service accounts is blocked.", "iam", "gate"),
    ("iam.automaticIamGrantsForDefaultServiceAccounts", "boolean", "Disable automatic IAM grants for default service accounts", "When enforced, default service accounts are not granted the Editor role on creation.", "iam", ""),
    ("iam.disableCrossProjectServiceAccountUsage", "boolean", "Disable cross-project service account usage", "When enforced, service accounts cannot be attached to resources in other projects.", "iam", "gate"),
    ("iam.allowedPolicyMemberDomains", "list", "Domain restricted sharing", "Restricts which principals (by Cloud Identity / Workspace customer ID) can be granted IAM roles.", "iam", "gate"),
    ("iam.workloadIdentityPoolProviders", "list", "Allow external identity providers for workloads", "Restricts which external identity provider URLs can be used by workload identity pools.", "iam", "gate"),
    ("iam.workloadIdentityPoolAwsAccounts", "list", "Allow AWS accounts for workloads", "Restricts which AWS account IDs can be used by workload identity pools.", "iam", "gate"),
    ("storage.uniformBucketLevelAccess", "boolean", "Enforce uniform bucket-level access", "When enforced, new buckets must use uniform bucket-level access (no object ACLs).", "storage", "gate"),
    ("storage.publicAccessPrevention", "boolean", "Enforce public access prevention", "When enforced, new buckets have public access prevention enforced.", "storage", "gate"),
    ("storage.secureHttpTransport", "boolean", "Restrict unencrypted HTTP access", "When enforced, requests to Cloud Storage over plain HTTP are denied.", "storage", "gate"),
    ("storage.restrictAuthTypes", "list", "Restrict authentication types", "Restricts the authentication types (e.g. USER_ACCOUNT_HMAC_SIGNED_REQUESTS) accepted by Cloud Storage.", "storage", "gate"),
    ("gcp.resourceLocations", "list", "Google Cloud Platform - Resource Location Restriction", "Restricts the locations (regions, multi-regions, value groups such as in:us-locations) where location-based resources can be created.", "gcp", "gate"),
    ("gcp.restrictServiceUsage", "list", "Restrict resource service usage", "Restricts which services can be used by resources in the affected projects.", "gcp", "gate"),
    ("gcp.restrictCmekCryptoKeyProjects", "list", "Restrict which projects may supply KMS CryptoKeys for CMEK", "Restricts the projects that can provide customer-managed encryption keys.", "gcp", "gate"),
    ("gcp.restrictNonCmekServices", "list", "Restrict which services may create resources without CMEK", "Services listed here must use customer-managed encryption keys.", "gcp", "gate"),
    ("gcp.detailedAuditLoggingMode", "boolean", "Detailed audit logging mode", "When enforced, audit logs include the request and response for supported services.", "gcp", "gate"),
    ("compute.disableSerialPortAccess", "boolean", "Disable VM serial port access", "When enforced, interactive serial port access to VMs is disabled.", "compute", "gate"),
    ("compute.disableSerialPortLogging", "boolean", "Disable VM serial port logging to Stackdriver", "When enforced, serial port output is not written to Cloud Logging.", "compute", "gate"),
    ("compute.requireOsLogin", "boolean", "Require OS Login", "When enforced, new projects have OS Login enabled by default.", "compute", "gate"),
    ("compute.requireShieldedVm", "boolean", "Shielded VMs", "When enforced, Compute Engine VMs must use Shielded VM images.", "compute", "gate"),
    ("compute.skipDefaultNetworkCreation", "boolean", "Skip default network creation", "When enforced, the default VPC network and its firewall rules are not created in new projects.", "compute", ""),
    ("compute.disableNestedVirtualization", "boolean", "Disable VM nested virtualization", "When enforced, nested virtualization is disabled for Compute Engine VMs.", "compute", "gate"),
    ("compute.disableGuestAttributesAccess", "boolean", "Disable guest attributes of Compute Engine metadata", "When enforced, applications cannot query guest attributes.", "compute", "gate"),
    ("compute.disableVpcExternalIpv6", "boolean", "Disable VPC external IPv6 usage", "When enforced, subnets cannot be configured with external IPv6.", "compute", "gate"),
    ("compute.vmExternalIpAccess", "list", "Define allowed external IPs for VM instances", "Defines the VM instances (by full resource name) allowed to use external IP addresses. Default: all denied when a policy exists.", "compute", "gate"),
    ("compute.vmCanIpForward", "list", "Define allowed VM instances for IP forwarding", "Defines the VM instances that can enable IP forwarding.", "compute", "gate"),
    ("compute.trustedImageProjects", "list", "Define trusted image projects", "Restricts the projects whose images can be used to create disks and instances.", "compute", "gate"),
    ("compute.restrictSharedVpcHostProjects", "list", "Restrict shared VPC host projects", "Restricts the host projects that service projects can attach to.", "compute", "gate"),
    ("compute.restrictSharedVpcSubnetworks", "list", "Restrict shared VPC subnetworks", "Restricts the subnetworks that resources in a service project can use.", "compute", "gate"),
    ("compute.restrictLoadBalancerCreationForTypes", "list", "Restrict load balancer creation for types", "Restricts the load balancer types that can be created.", "compute", "gate"),
    ("compute.restrictProtocolForwardingCreationForTypes", "list", "Restrict protocol forwarding based on type of IP address", "Restricts forwarding rules by IP type (INTERNAL, EXTERNAL).", "compute", "gate"),
    ("compute.restrictVpnPeerIPs", "list", "Restrict VPN peer IPs", "Restricts the VPN peer IP addresses that Cloud VPN tunnels can connect to.", "compute", "gate"),
    ("sql.restrictPublicIp", "boolean", "Restrict public IP access on Cloud SQL instances", "When enforced, Cloud SQL instances cannot have public IP addresses.", "sql", "gate"),
    ("sql.restrictAuthorizedNetworks", "boolean", "Restrict authorized networks on Cloud SQL instances", "When enforced, authorized networks cannot be added to Cloud SQL instances.", "sql", "gate"),
    ("run.allowedIngress", "list", "Allowed ingress settings (Cloud Run)", "Restricts the ingress settings Cloud Run services can use (all, internal, internal-and-cloud-load-balancing).", "run", "gate"),
    ("run.allowedVPCEgress", "list", "Allowed VPC egress settings (Cloud Run)", "Restricts the VPC egress settings Cloud Run services can use.", "run", "gate"),
    ("run.requireInvokerIam", "boolean", "Require IAM invoker check for Cloud Run services", "When enforced, Cloud Run services must require the IAM invoker permission.", "run", "gate"),
    ("cloudfunctions.allowedIngressSettings", "list", "Allowed ingress settings (Cloud Functions)", "Restricts the ingress settings Cloud Functions can use.", "cloudfunctions", "gate"),
    ("cloudfunctions.requireVPCConnector", "boolean", "Require VPC Connector (Cloud Functions)", "When enforced, Cloud Functions must use a Serverless VPC Access connector.", "cloudfunctions", "gate"),
    ("essentialcontacts.allowedContactDomains", "list", "Domain restricted contacts", "Restricts the email domains that can be set as Essential Contacts.", "essentialcontacts", "gate"),
    ("cloudbuild.allowedIntegrations", "list", "Allowed integrations (Cloud Build)", "Restricts the external integrations Cloud Build can use.", "cloudbuild", "gate"),
    ("ainotebooks.restrictPublicIp", "boolean", "Restrict public IP access on new Vertex AI Workbench notebooks and instances", "When enforced, new Workbench instances cannot have public IPs.", "ainotebooks", "gate"),
    ("ainotebooks.accessMode", "list", "Restrict Vertex AI Workbench access mode", "Restricts the access modes (single-user, service-account) for Workbench instances.", "ainotebooks", "gate"),
    ("container.restrictNoncompliantDiagnosticDataAccess", "boolean", "Restrict non-compliant diagnostic data access", "When enforced, GKE diagnostic data collection follows the restricted policy.", "container", ""),
    ("bigquery.disableBQOmniAWS", "boolean", "Disable BigQuery Omni AWS", "When enforced, BigQuery Omni on AWS cannot be used.", "bigquery", "gate"),
    ("bigquery.disableBQOmniAzure", "boolean", "Disable BigQuery Omni Azure", "When enforced, BigQuery Omni on Azure cannot be used.", "bigquery", "gate"),
    ("container.managed.enableWorkloadIdentityFederation", "boolean", "Enable Workload Identity Federation for GKE", "When enforced, GKE clusters must enable Workload Identity Federation (workloadIdentityConfig.workloadPool).", "container", "gate"),
    ("container.managed.enableShieldedNodes", "boolean", "Enable Shielded GKE Nodes", "When enforced, GKE clusters must keep Shielded GKE Nodes enabled.", "container", "gate"),
    ("container.managed.enableNetworkPolicy", "boolean", "Enable network policy", "When enforced, GKE clusters must enable network policy enforcement.", "container", "gate"),
    ("container.managed.disableLegacyAbac", "boolean", "Disable legacy ABAC", "When enforced, GKE clusters cannot enable legacy attribute-based access control.", "container", "gate"),
    ("container.managed.enablePrivateNodes", "boolean", "Enable private nodes", "When enforced, GKE clusters must use private nodes (privateClusterConfig.enablePrivateNodes).", "container", "gate"),
    ("container.managed.enableBinaryAuthorization", "boolean", "Enable Binary Authorization", "When enforced, GKE clusters must have binaryAuthorization.evaluationMode other than DISABLED.", "container", "gate"),
]
# Constraints Vyomi cannot enforce, with the real reason (shown in the constraint's `vyomi.limit`; test_orgpolicy_live_consistency asserts this list is exhaustive).
NOT_ENFORCEABLE = {
    "iam.automaticIamGrantsForDefaultServiceAccounts": "Vyomi never auto-grants roles/editor to default service accounts when an API is enabled, so the not-enforced behaviour does not exist to switch off; the simulator always behaves as if the constraint were enforced.",
    "compute.skipDefaultNetworkCreation": "Vyomi projects are created lazily with no default VPC network (and no default firewall rules), so there is no default-network auto-creation to skip; it always behaves as if the constraint were enforced.",
    "container.restrictNoncompliantDiagnosticDataAccess": "Governs whether Google operators may read diagnostic data from non-compliant GKE clusters; no customer API request carries it and Vyomi has no Google-operator access path to gate.",
}
CATALOG = {n: {"name": "constraints/" + n, "displayName": d, "description": desc, "constraintDefault": "ALLOW",
               ("booleanConstraint" if k == "boolean" else "listConstraint"): ({} if k == "boolean" else {"supportsUnder": True, "supportsIn": True}),
               "supportsDryRun": True, "supportsSimulation": k == "boolean",
               "vyomi": dict({"service": svc, "enforcedBy": hook or None, "kind": k}, **({"limit": NOT_ENFORCEABLE[n]} if n in NOT_ENFORCEABLE else {}))}
           for n, k, d, desc, svc, hook in _C}
# list constraints whose default (no policy) is DENY ALL values in the real service
for _n in ("compute.vmExternalIpAccess", "compute.vmCanIpForward"):
    CATALOG[_n]["constraintDefault"] = "ALLOW"


def cid(c):
    return str(c or "").replace("constraints/", "", 1)


def list_constraints(parent=""):
    return [dict(v) for _, v in sorted(CATALOG.items())]


def get_constraint(c, store=None):
    k = CATALOG.get(cid(c))
    if k is None and store is not None and cid(c).startswith("custom."):
        for n, cc in (getattr(store, "custom_constraints", None) or {}).items():
            if n.rsplit("/", 1)[-1] == cid(c):
                return custom_constraint_view(cc)
    return k


def custom_constraint_view(cc):
    """The constraint-catalog shape of a CustomConstraint (always a boolean constraint)."""
    return {"name": "constraints/" + cc["name"].rsplit("/", 1)[-1], "displayName": cc.get("displayName", ""), "description": cc.get("description", ""),
            "constraintDefault": "ALLOW", "booleanConstraint": {}, "supportsDryRun": True, "supportsSimulation": False,
            "vyomi": {"service": cc["resourceTypes"][0].split(".")[0], "enforcedBy": "custom", "kind": "boolean", "custom": True}}


def _custom(store):
    return {n.rsplit("/", 1)[-1]: c for n, c in (getattr(store, "custom_constraints", None) or {}).items()}


# ------------------------------------------------------------------ hierarchy
def _pstr(p):
    if isinstance(p, dict):
        t, i = p.get("type"), p.get("id")
        return ("organizations/" if t == "organization" else "folders/") + str(i)
    return str(p or "")


def _find_project(store, ref):
    ref = str(ref)
    if ref in store.projects:
        return store.projects[ref]
    for p in store.projects.values():
        if str(p.get("name", "")).endswith("/" + ref) or p.get("projectId") == ref:
            return p
    return None


def chain(store, node):
    """[node, parent, ..., organization] as 'projects/<id>' | 'folders/N' | 'organizations/N' (nearest first)."""
    node = str(node)
    out, seen = [], set()
    if node.startswith("projects/"):
        p = _find_project(store, node.split("/", 1)[1])
        out.append("projects/" + (p["projectId"] if p else node.split("/", 1)[1]))
        node = _pstr(p.get("parent")) if p else ""
    while node and node not in seen:
        seen.add(node)
        out.append(node)
        if node.startswith("folders/"):
            f = store.folders.get(node)
            node = _pstr(f.get("parent")) if f else ""
        else:
            break
    if out and not out[-1].startswith("organizations/") and store.organizations:
        out.append(sorted(store.organizations)[0])      # an orphan chain hangs off the (single) organization
    return out


def _policy(store, node, constraint):
    pols = store.org_policies
    for suffix in ("constraints/" + cid(constraint), cid(constraint)):
        p = pols.get(f"{node}/policies/{suffix}")
        if p is not None:
            return p
    if node.startswith("projects/"):                       # stored under the project number
        pr = _find_project(store, node.split("/", 1)[1])
        if pr:
            num = str(pr.get("name", "")).split("/")[-1]
            for suffix in ("constraints/" + cid(constraint), cid(constraint)):
                p = pols.get(f"projects/{num}/policies/{suffix}")
                if p is not None:
                    return p
    return None


def tag_context(store, node):
    """Tags bound to `node` and its ancestors (tags inherit down the hierarchy): [{keyId, keyShort, keyNs, valueId, valueShort}]."""
    out = []
    names = set()
    for n in chain(store, node):
        names.add(n)
        if n.startswith("projects/"):
            pr = _find_project(store, n.split("/", 1)[1])
            if pr:
                names.add("projects/" + str(pr.get("name", "")).split("/")[-1])
                names.add("projects/" + str(pr.get("projectId", "")))
            try:        # projects the store has not materialised yet still have a deterministic number
                from core import gcp_resourcemanager_core as _rm
                names.add("projects/" + _rm._project_number(n.split("/", 1)[1]))
            except Exception:
                pass
    for b in (getattr(store, "tag_bindings", None) or {}).values():
        par = str(b.get("parent", ""))
        tail = "/".join(par.rstrip("/").split("/")[-2:])
        if tail not in names and par not in names:
            continue
        tv = (getattr(store, "tag_values", None) or {}).get(b.get("tagValue"))
        tk = (getattr(store, "tag_keys", None) or {}).get((tv or {}).get("parent"))
        if tv and tk:
            out.append({"keyId": tk["name"], "keyShort": tk["shortName"], "keyNs": tk.get("namespacedName", ""), "valueId": tv["name"], "valueShort": tv["shortName"]})
    return out


def _cond_fns(store, tags):
    orgs = [o.get("displayName", "") for o in (getattr(store, "organizations", None) or {}).values()]

    def key_ok(t, k):
        k = str(k)
        return k in (t["keyNs"], t["keyId"]) or ("/" in k and k.rsplit("/", 1)[-1] == t["keyShort"] and (k.rsplit("/", 1)[0] in orgs or k.rsplit("/", 1)[0] == t["keyNs"].rsplit("/", 1)[0]))
    return {".matchTag": lambda r, k, v: any(key_ok(t, k) and t["valueShort"] == str(v) for t in tags),
            ".matchTagId": lambda r, k, v: any(t["keyId"] == str(k) and t["valueId"] == str(v) for t in tags),
            ".hasTagKey": lambda r, k: any(key_ok(t, k) for t in tags),
            ".hasTagKeyId": lambda r, k: any(t["keyId"] == str(k) for t in tags)}


def condition_true(store, tags, expression):
    try:
        return _cel.evaluate(str(expression), {"resource": {}}, _cond_fns(store, tags or []), default=False) is True
    except Exception:
        return False


def _rules(spec, cond=None):
    """Applicable rules of a spec. `cond` None: unconditional rules only (listing). `cond` = (store, tags): the first conditional rule whose
    condition is true wins, else the unconditional rules."""
    rs = (spec or {}).get("rules") or []
    if cond is None:
        return [r for r in rs if not r.get("condition")]
    store, tags = cond
    for r in rs:
        c = r.get("condition")
        if c and condition_true(store, tags, c.get("expression", "")):
            return [r]
    return [r for r in rs if not r.get("condition")]


def _merge_list(parent, spec, cond=None):
    """parent: effective {"allowAll","denyAll","allowed","denied"} ; spec: this node's spec -> new effective."""
    cur = {"allowAll": False, "denyAll": False, "allowed": [], "denied": []}
    for r in _rules(spec, cond):
        if r.get("allowAll"):
            cur["allowAll"] = True
        if r.get("denyAll"):
            cur["denyAll"] = True
        v = r.get("values") or {}
        cur["allowed"] += list(v.get("allowedValues") or [])
        cur["denied"] += list(v.get("deniedValues") or [])
    if parent is not None and (spec or {}).get("inheritFromParent"):
        cur = {"allowAll": cur["allowAll"] or (parent["allowAll"] and not cur["denyAll"] and not cur["allowed"]),
               "denyAll": cur["denyAll"] or (parent["denyAll"] and not cur["allowAll"] and not cur["allowed"]),
               "allowed": sorted(set(parent["allowed"]) | set(cur["allowed"])),
               "denied": sorted(set(parent["denied"]) | set(cur["denied"]))}
    cur["allowed"], cur["denied"] = sorted(set(cur["allowed"])), sorted(set(cur["denied"]))
    return cur


def effective(store, node, constraint, dry_run=False, tags=None):
    """-> {"constraint", "kind", "source": node whose policy decides (or None = default), "enforce"|(allowAll,denyAll,allowed,denied),
    "path": [{"node","has_policy","reset","inheritFromParent"}...] (root first), "default": bool}"""
    c = get_constraint(constraint, store)
    kind = (c or {}).get("vyomi", {}).get("kind") or ("boolean" if _is_bool_name(constraint) else "list")
    cond = (store, tags) if tags is not None else None
    nodes = list(reversed(chain(store, node)))                 # root first
    state, source, path = None, None, []
    for n in nodes:
        pol = _policy(store, n, constraint)
        spec = (pol or {}).get("dryRunSpec" if dry_run else "spec") if pol else None
        if dry_run and pol and not spec:
            spec = (pol or {}).get("spec")                       # a dry run changes only the nodes that carry a dryRunSpec
        path.append({"node": n, "hasPolicy": bool(spec), "reset": bool((spec or {}).get("reset")), "inheritFromParent": bool((spec or {}).get("inheritFromParent"))})
        if not spec:
            continue
        if spec.get("reset"):
            state, source = None, None
            continue
        if kind == "boolean":
            rs = _rules(spec, cond)
            state = {"enforce": any(bool(r.get("enforce")) for r in rs) if rs else False}
        else:
            state = _merge_list(state, spec, cond)
        source = n
    out = {"constraint": "constraints/" + cid(constraint), "kind": kind, "source": source, "path": path, "default": state is None}
    if kind == "boolean":
        out["enforce"] = bool((state or {}).get("enforce", False))
    else:
        s = state or {"allowAll": False, "denyAll": False, "allowed": [], "denied": []}
        out.update(allowAll=s["allowAll"], denyAll=s["denyAll"], allowedValues=s["allowed"], deniedValues=s["denied"])
    return out


def _is_bool_name(c):
    return bool(get_constraint(c) and "booleanConstraint" in get_constraint(c))


def effective_policy_doc(store, node, constraint):
    """The GetEffectivePolicy answer: a Policy with the merged spec."""
    e = effective(store, node, constraint)
    spec = {"updateTime": None}
    if e["kind"] == "boolean":
        spec["rules"] = [{"enforce": e["enforce"]}] if not e["default"] else []
    else:
        rules = []
        if e["allowAll"]:
            rules.append({"allowAll": True})
        if e["denyAll"]:
            rules.append({"denyAll": True})
        if e["allowedValues"] or e["deniedValues"]:
            rules.append({"values": {k: v for k, v in (("allowedValues", e["allowedValues"]), ("deniedValues", e["deniedValues"])) if v}})
        spec["rules"] = rules
    spec.pop("updateTime")
    return {"name": f"{node}/policies/{cid(constraint)}", "spec": spec}


# ------------------------------------------------------------------ evaluation of a value
def value_matches(pattern, value, store=None, node=None):
    """Org Policy value syntax: exact, `is:x`, `under:folders/N` / `under:organizations/N` / `under:projects/p` (hierarchy), `in:group` value groups."""
    pattern, value = str(pattern), str(value)
    if pattern.startswith("is:"):
        pattern = pattern[3:]
    if pattern.startswith("under:"):
        target = pattern[6:]
        return value == target or (store is not None and target in chain(store, value))
    if pattern.startswith("in:"):
        group = _VALUE_GROUPS.get(pattern[3:])
        return bool(group) and any(value_matches(g, value) for g in group)
    return pattern == value or (pattern.endswith("*") and value.startswith(pattern[:-1]))


_VALUE_GROUPS = {   # a subset of Google's value groups (resource locations)
    "us-locations": ["us", "us-central1", "us-east1", "us-east4", "us-east5", "us-south1", "us-west1", "us-west2", "us-west3", "us-west4"],
    "eu-locations": ["eu", "europe-central2", "europe-north1", "europe-southwest1", "europe-west1", "europe-west2", "europe-west3", "europe-west4", "europe-west6", "europe-west8", "europe-west9", "europe-west10", "europe-west12"],
    "asia-locations": ["asia", "asia-east1", "asia-east2", "asia-northeast1", "asia-northeast2", "asia-northeast3", "asia-south1", "asia-south2", "asia-southeast1", "asia-southeast2"],
}


def allows(store, node, constraint, value, dry_run=False, tags=None):
    """List constraint: is `value` permitted at `node`? -> (bool, reason)."""
    e = effective(store, node, constraint, dry_run, tags)
    if e["kind"] != "list":
        return True, "boolean constraint"
    if e["default"]:
        return True, "no policy: constraint default (ALLOW)"
    if any(value_matches(p, value, store, node) for p in e["deniedValues"]):
        return False, "value is in deniedValues"
    if e["denyAll"]:
        return False, "denyAll"
    if e["allowAll"]:
        return True, "allowAll"
    if e["allowedValues"]:
        ok = any(value_matches(p, value, store, node) for p in e["allowedValues"])
        return ok, "value is in allowedValues" if ok else "value is not in allowedValues"
    return True, "no allowed values listed"


def enforced(store, node, constraint, dry_run=False, tags=None):
    return bool(effective(store, node, constraint, dry_run, tags).get("enforce"))


# ------------------------------------------------------------------ the dry-run report
def check(store, node, constraint, value=None):
    """What the policy does to one operation at `node`: real (spec) vs dry run (dryRunSpec). Used by the console 'dry run' panel."""
    tags = tag_context(store, node)
    kind = effective(store, node, constraint, tags=tags)["kind"]
    real, dry = effective(store, node, constraint, tags=tags), effective(store, node, constraint, dry_run=True, tags=tags)
    if kind == "boolean":
        return {"constraint": real["constraint"], "kind": kind, "wouldBlock": real["enforce"], "dryRunWouldBlock": dry["enforce"],
                "real": real, "dryRun": dry}
    ok, why = allows(store, node, constraint, value, tags=tags)
    dok, dwhy = allows(store, node, constraint, value, True, tags=tags)
    return {"constraint": real["constraint"], "kind": kind, "value": value, "wouldBlock": not ok, "reason": why,
            "dryRunWouldBlock": not dok, "dryRunReason": dwhy, "real": real, "dryRun": dry}


# ------------------------------------------------------------------ request gate (engine enforcement)
class Violation(Exception):
    """One violated constraint. `kind` = BOOLEAN_CONSTRAINT | LIST_CONSTRAINT | CUSTOM_CONSTRAINT (OrgPolicyViolationInfo.policyType)."""

    def __init__(self, constraint, node, what, kind="BOOLEAN_CONSTRAINT", checked="", dry=False, custom=False):
        super().__init__(what)
        self.constraint = ("customConstraints/" if custom else "constraints/") + cid(constraint)
        self.node, self.what, self.kind, self.checked, self.dry, self.custom = node, what, kind, checked, dry, custom

    def message(self):
        if self.custom:
            return f"Operation denied by custom org policy: [{self.constraint}] : {self.what}"
        return f"Constraint {self.constraint} violated for [orgpolicy:{self.node}]: {self.what}"


class Result:
    def __init__(self):
        self.enforced, self.dry = [], []
        self.project, self.resource_type, self.resource_name, self.resource = "", "", "", None

    def __bool__(self):
        return bool(self.enforced or self.dry)


class _Ev:
    """Evaluation context for one request at one node: collects enforced and dry-run violations (spec vs dryRunSpec)."""

    def __init__(self, store, node, ctx):
        self.store, self.node, self.ctx = store, node, ctx or {}
        self.tags = tag_context(store, node)
        self.res = Result()

    def _add(self, v, dry):
        v.dry = dry
        (self.res.dry if dry else self.res.enforced).append(v)

    def boolean(self, constraint, what, applies=True):
        if not applies:
            return
        if enforced(self.store, self.node, constraint, tags=self.tags):
            self._add(Violation(constraint, self.node, what), False)
        elif enforced(self.store, self.node, constraint, True, tags=self.tags):
            self._add(Violation(constraint, self.node, what), True)

    def value(self, constraint, value, what, aliases=()):
        """List constraint: `value` (and equivalent `aliases`) must be permitted."""
        for dry in (False, True):
            if dry and self.res.enforced and self.res.enforced[-1].constraint == "constraints/" + cid(constraint):
                continue
            results = [allows(self.store, self.node, constraint, v, dry, tags=self.tags) for v in (value,) + tuple(aliases)]
            denied = any(not ok and why in ("value is in deniedValues", "denyAll") for ok, why in results)
            if denied or not any(ok for ok, _ in results):
                why = next((w for ok, w in results if not ok), "")
                self._add(Violation(constraint, self.node, "%s (%s)." % (what.rstrip("."), why), "LIST_CONSTRAINT", str(value)), dry)
                if not dry:
                    return


def _project_for(path, query, body, ctx):
    m = re.search(r"/projects/([^/:?]+)", path)
    if m and m.group(1) != "_":
        return m.group(1)
    q = query or {}
    p = q.get("project") or q.get("projectId") or (body or {}).get("project")
    if isinstance(p, list):
        p = p[0] if p else ""
    if p:
        return str(p)
    mb = re.match(r"^(?:/upload)?/storage/v1/b/([^/?]+)", path)
    if mb and ctx.get("bucket_project"):
        try:
            bp = ctx["bucket_project"](mb.group(1))
            if bp:
                return str(bp)
        except Exception:
            pass
    return str(ctx.get("default_project") or "")


def _region_of_zone(z):
    return re.sub(r"-[a-z]$", "", str(z))


_LB_TYPES = {"EXTERNAL_HTTP_HTTPS", "EXTERNAL_MANAGED_HTTP_HTTPS", "EXTERNAL_NETWORK_TCP_UDP", "EXTERNAL_TCP_PROXY", "EXTERNAL_SSL_PROXY",
             "INTERNAL_TCP_UDP", "INTERNAL_HTTP_HTTPS", "INTERNAL_MANAGED_HTTP_HTTPS", "INTERNAL_TCP_PROXY", "INTERNAL_SELF_MANAGED"}
_VALUE_GROUPS["INTERNAL"] = sorted(t for t in _LB_TYPES if t.startswith("INTERNAL"))
_VALUE_GROUPS["EXTERNAL"] = sorted(t for t in _LB_TYPES if t.startswith("EXTERNAL"))


def lb_types(body, is_global):
    """Load balancer type names (Google's, with and without the GLOBAL_/REGIONAL_ prefix) for a forwarding rule body."""
    scheme = str(body.get("loadBalancingScheme") or "EXTERNAL")
    t = str(body.get("target") or "")
    if scheme == "INTERNAL_SELF_MANAGED":
        return ["INTERNAL_SELF_MANAGED"]
    if "targetHttpProxies" in t or "targetHttpsProxies" in t:
        base = {"EXTERNAL": "EXTERNAL_HTTP_HTTPS", "EXTERNAL_MANAGED": "EXTERNAL_MANAGED_HTTP_HTTPS", "INTERNAL_MANAGED": "INTERNAL_MANAGED_HTTP_HTTPS"}.get(scheme, "EXTERNAL_HTTP_HTTPS")
    elif "targetTcpProxies" in t:
        base = "INTERNAL_TCP_PROXY" if scheme.startswith("INTERNAL") else "EXTERNAL_TCP_PROXY"
    elif "targetSslProxies" in t:
        base = "EXTERNAL_SSL_PROXY"
    elif scheme == "INTERNAL" or "backendServices" in t and scheme.startswith("INTERNAL"):
        base = "INTERNAL_TCP_UDP"
    else:
        base = "EXTERNAL_NETWORK_TCP_UDP"
    out = [base]
    if "HTTP_HTTPS" in base or "PROXY" in base:
        out.append(("GLOBAL_" if is_global else "REGIONAL_") + base)
    return out


_INGRESS_RUN = {"INGRESS_TRAFFIC_ALL": "all", "INGRESS_TRAFFIC_INTERNAL_ONLY": "internal", "INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER": "internal-and-cloud-load-balancing"}
_INGRESS_FN = {"ALLOW_ALL": "ALLOW_ALL", "ALLOW_INTERNAL_ONLY": "ALLOW_INTERNAL_ONLY", "ALLOW_INTERNAL_AND_GCLB": "ALLOW_INTERNAL_AND_GCLB"}
_EGRESS_RUN = {"ALL_TRAFFIC": "all-traffic", "PRIVATE_RANGES_ONLY": "private-ranges-only"}
_NON_SHIELDED_FAMILY = re.compile(r"(debian-(8|9)\b|centos-6|centos-7\b|windows-server-2008|ubuntu-1[0-5]04|rhel-6)")


def _meta(body):
    return {i.get("key"): str(i.get("value", "")).strip().lower() for i in ((body.get("metadata") or {}).get("items") or body.get("items") or [])}


def _cmek(ev, service, key, what):
    if key:
        mp = re.match(r"projects/([^/]+)/", str(key))
        if mp:
            ev.value("gcp.restrictCmekCryptoKeyProjects", "projects/" + mp.group(1), "%s uses a CryptoKey from project '%s'" % (what, mp.group(1)))
    else:
        ev.value("gcp.restrictNonCmekServices", service, "%s must use a customer-managed encryption key" % what)


def _locs(ev, loc, what):
    if loc:
        ev.value("gcp.resourceLocations", str(loc).lower(), "attempting to create %s in location '%s'" % (what, loc))


# ---- handlers: (ev, match, query, body, headers) --------------------------------------------------------------------
def _h_bucket_create(ev, m, q, b, h):
    _locs(ev, b.get("location") or "US", "a bucket")
    iam = b.get("iamConfiguration") or {}
    ubla = bool((iam.get("uniformBucketLevelAccess") or iam.get("bucketPolicyOnly") or {}).get("enabled"))
    ev.boolean("storage.uniformBucketLevelAccess", "bucket creation requires uniform bucket-level access to be enabled.", not ubla)
    ev.boolean("storage.publicAccessPrevention", "bucket creation requires publicAccessPrevention to be 'enforced'.", iam.get("publicAccessPrevention") != "enforced")
    _cmek(ev, "storage.googleapis.com", (b.get("encryption") or {}).get("defaultKmsKeyName"), "the bucket")


def _h_bucket_update(ev, m, q, b, h):
    iam = b.get("iamConfiguration") or {}
    if "uniformBucketLevelAccess" in iam or "bucketPolicyOnly" in iam:
        on = bool((iam.get("uniformBucketLevelAccess") or iam.get("bucketPolicyOnly") or {}).get("enabled"))
        ev.boolean("storage.uniformBucketLevelAccess", "uniform bucket-level access cannot be disabled.", not on)
    if "publicAccessPrevention" in iam:
        ev.boolean("storage.publicAccessPrevention", "publicAccessPrevention cannot be set to 'inherited'.", iam.get("publicAccessPrevention") != "enforced")


def _h_bucket_iam(ev, m, q, b, h):
    pub = [x for bd in (b.get("bindings") or []) for x in (bd.get("members") or []) if x in ("allUsers", "allAuthenticatedUsers")]
    ev.boolean("storage.publicAccessPrevention", "the policy grants access to %s while public access prevention is enforced." % pub[0] if pub else "", bool(pub))


def _h_instance_insert(ev, m, q, b, h):
    project, zone = m.group(1), m.group(2)
    full = "projects/%s/zones/%s/instances/%s" % (project, zone, b.get("name", ""))
    if any(ni.get("accessConfigs") for ni in b.get("networkInterfaces") or []):
        ev.value("compute.vmExternalIpAccess", full, "external IP access is not allowed for instance '%s'" % full)
    if b.get("canIpForward"):
        ev.value("compute.vmCanIpForward", full, "IP forwarding is not allowed for instance '%s'" % full)
    _h_metadata(ev, m, q, b, h)
    for sa in b.get("serviceAccounts") or []:
        _cross_project_sa(ev, project, sa.get("email"), "an instance")
    ev.boolean("compute.disableVpcExternalIpv6", "external IPv6 is not allowed on instances (ipv6AccessConfigs).",
               any(ni.get("ipv6AccessConfigs") or str(ni.get("ipv6AccessType") or "").upper() == "EXTERNAL" for ni in b.get("networkInterfaces") or []))
    if (b.get("advancedMachineFeatures") or {}).get("enableNestedVirtualization"):
        ev.boolean("compute.disableNestedVirtualization", "nested virtualization cannot be enabled on this instance.")
    sic = b.get("shieldedInstanceConfig") or {}
    disks = b.get("disks") or []
    images = [(d.get("initializeParams") or {}).get("sourceImage", "") for d in disks if d.get("boot") or d.get("initializeParams")]
    for img in images:
        mp = re.match(r"(?:https://www\.googleapis\.com/compute/[^/]+/)?projects/([^/]+)/", str(img))
        if mp:
            ev.value("compute.trustedImageProjects", "projects/" + mp.group(1), "image project '%s' is not trusted" % mp.group(1))
    ev.boolean("compute.requireShieldedVm", "the instance must use a Shielded VM image with vTPM and integrity monitoring enabled.",
               sic.get("enableVtpm") is False or sic.get("enableIntegrityMonitoring") is False or any(_NON_SHIELDED_FAMILY.search(str(i)) for i in images))
    for ni in b.get("networkInterfaces") or []:
        sn = str(ni.get("subnetwork") or "")
        mp = re.search(r"projects/([^/]+)/regions/[^/]+/subnetworks/", sn)
        if mp and mp.group(1) != project:
            ev.value("compute.restrictSharedVpcSubnetworks", re.search(r"(projects/.+)$", sn).group(1), "subnetwork '%s' is not allowed" % sn)


def _h_metadata(ev, m, q, b, h):
    md = _meta(b)
    ev.boolean("compute.requireOsLogin", "OS Login cannot be disabled (enable-oslogin=FALSE).", md.get("enable-oslogin") in ("false", "0"))
    ev.boolean("compute.disableSerialPortAccess", "interactive serial port access cannot be enabled.", md.get("serial-port-enable") in ("true", "1", "y", "yes"))
    ev.boolean("compute.disableSerialPortLogging", "serial port logging to Cloud Logging cannot be enabled.", md.get("serial-port-logging-enable") in ("true", "1", "y", "yes"))
    ev.boolean("compute.disableGuestAttributesAccess", "guest attributes cannot be enabled.", md.get("enable-guest-attributes") in ("true", "1", "y", "yes"))


def _h_disk_insert(ev, m, q, b, h):
    _locs(ev, _region_of_zone(m.group(2)), "a disk")
    _cmek(ev, "compute.googleapis.com", (b.get("diskEncryptionKey") or {}).get("kmsKeyName"), "the disk")


def _h_forwarding_rule(ev, m, q, b, h):
    is_global = m.group(2) == "global"
    t = lb_types(b, is_global)
    pf = _protocol_forwarding_type(b)
    if pf:
        ev.value("compute.restrictProtocolForwardingCreationForTypes", pf, "protocol forwarding of type '%s' is not allowed" % pf)
    if not pf:   # a target-instance rule is protocol forwarding, not a load balancer
        ev.value("compute.restrictLoadBalancerCreationForTypes", t[-1], "load balancer type '%s' is not allowed" % t[-1], tuple(t[:-1]))


def _h_vpn(ev, m, q, b, h):
    if b.get("peerIp"):
        ev.value("compute.restrictVpnPeerIPs", b["peerIp"], "VPN peer IP '%s' is not allowed" % b["peerIp"])


def _h_sql_insert(ev, m, q, b, h):
    ipc = (b.get("settings") or {}).get("ipConfiguration") or {}
    ev.boolean("sql.restrictPublicIp", "Cloud SQL instances cannot have a public IP address (set settings.ipConfiguration.ipv4Enabled to false).", ipc.get("ipv4Enabled") is not False)
    ev.boolean("sql.restrictAuthorizedNetworks", "authorized networks cannot be added to Cloud SQL instances.", bool(ipc.get("authorizedNetworks")))
    _locs(ev, b.get("region") or "us-central1", "a Cloud SQL instance")
    _cmek(ev, "sqladmin.googleapis.com", (b.get("diskEncryptionConfiguration") or {}).get("kmsKeyName"), "the instance")


def _h_sql_update(ev, m, q, b, h):
    ipc = (b.get("settings") or {}).get("ipConfiguration") or {}
    ev.boolean("sql.restrictPublicIp", "Cloud SQL instances cannot have a public IP address.", ipc.get("ipv4Enabled") is True)
    ev.boolean("sql.restrictAuthorizedNetworks", "authorized networks cannot be added to Cloud SQL instances.", bool(ipc.get("authorizedNetworks")))


def _h_bq_dataset(ev, m, q, b, h):
    loc = str(b.get("location") or "US")
    ev.boolean("bigquery.disableBQOmniAWS", "BigQuery Omni on AWS cannot be used (location '%s')." % loc, loc.lower().startswith("aws-"))
    ev.boolean("bigquery.disableBQOmniAzure", "BigQuery Omni on Azure cannot be used (location '%s')." % loc, loc.lower().startswith("azure-"))
    _locs(ev, loc, "a dataset")
    _cmek(ev, "bigquery.googleapis.com", (b.get("defaultEncryptionConfiguration") or {}).get("kmsKeyName"), "the dataset")


def _h_location_only(what):
    def f(ev, m, q, b, h):
        _locs(ev, m.group(2), what)
    return f


def _h_secret(ev, m, q, b, h):
    reps = ((b.get("replication") or {}).get("userManaged") or {}).get("replicas") or []
    for r in reps:
        _locs(ev, r.get("location"), "a secret replica")
        _cmek(ev, "secretmanager.googleapis.com", (r.get("customerManagedEncryption") or {}).get("kmsKeyName"), "the secret replica")
    if not reps and (b.get("replication") or {}).get("automatic") is not None:
        _cmek(ev, "secretmanager.googleapis.com", ((b.get("replication") or {}).get("automatic") or {}).get("customerManagedEncryption", {}).get("kmsKeyName"), "the secret")


def _h_run_service(ev, m, q, b, h):
    _locs(ev, m.group(2), "a Cloud Run service")
    ing = b.get("ingress")
    if ing:
        ev.value("run.allowedIngress", _INGRESS_RUN.get(ing, str(ing).lower()), "ingress setting '%s' is not allowed" % ing)
    elif h.get("_create"):
        ev.value("run.allowedIngress", "all", "the default ingress setting 'all' is not allowed")
    ev.boolean("run.requireInvokerIam", "the service must require the IAM invoker check (invokerIamDisabled must be false).", bool(b.get("invokerIamDisabled")))
    _cross_project_sa(ev, m.group(1), (b.get("template") or {}).get("serviceAccount") or b.get("serviceAccount"), "a Cloud Run service")
    eg = ((b.get("template") or {}).get("vpcAccess") or {}).get("egress")
    if eg:
        ev.value("run.allowedVPCEgress", _EGRESS_RUN.get(eg, str(eg).lower()), "VPC egress setting '%s' is not allowed" % eg)


def _h_function(ev, m, q, b, h):
    _locs(ev, m.group(2), "a function")
    _cross_project_sa(ev, m.group(1), (b.get("serviceConfig") or {}).get("serviceAccountEmail") or b.get("serviceAccountEmail"), "a function")
    sc = b.get("serviceConfig") or {k: b[k] for k in ("ingressSettings", "vpcConnector") if k in b}   # v2 nests them; v1 CloudFunction is flat
    ev.value("cloudfunctions.allowedIngressSettings", sc.get("ingressSettings") or "ALLOW_ALL", "ingress setting '%s' is not allowed" % (sc.get("ingressSettings") or "ALLOW_ALL"))
    ev.boolean("cloudfunctions.requireVPCConnector", "the function must use a Serverless VPC Access connector.", not (sc.get("vpcConnector") or ""))


def _h_cluster(ev, m, q, b, h):
    c = b.get("cluster") or {}
    _locs(ev, m.group(2), "a GKE cluster")
    for nc in [c.get("nodeConfig") or {}] + [(np_.get("config") or {}) for np_ in c.get("nodePools") or []]:
        _cross_project_sa(ev, m.group(1), nc.get("serviceAccount"), "a GKE node pool")
    auto = bool((c.get("autopilot") or {}).get("enabled"))
    ev.boolean("container.managed.enableWorkloadIdentityFederation", "workloadIdentityConfig.workloadPool must be set.", not (c.get("workloadIdentityConfig") or {}).get("workloadPool") and not auto)
    ev.boolean("container.managed.enableShieldedNodes", "Shielded GKE Nodes cannot be disabled.", (c.get("shieldedNodes") or {}).get("enabled") is False)
    ev.boolean("container.managed.enableNetworkPolicy", "network policy must be enabled.", not (c.get("networkPolicy") or {}).get("enabled") and not auto)
    ev.boolean("container.managed.disableLegacyAbac", "legacy ABAC cannot be enabled.", bool((c.get("legacyAbac") or {}).get("enabled")))
    ev.boolean("container.managed.enablePrivateNodes", "privateClusterConfig.enablePrivateNodes must be true.", not (c.get("privateClusterConfig") or {}).get("enablePrivateNodes"))
    ev.boolean("container.managed.enableBinaryAuthorization", "binaryAuthorization.evaluationMode must not be DISABLED.",
               (c.get("binaryAuthorization") or {}).get("evaluationMode", "DISABLED" if not (c.get("binaryAuthorization") or {}).get("enabled") else "PROJECT_SINGLETON_POLICY_ENFORCE") in ("DISABLED", "EVALUATION_MODE_UNSPECIFIED"))


def _h_sa_create(ev, m, q, b, h):
    ev.boolean("iam.disableServiceAccountCreation", "service accounts cannot be created in this project.")


def _h_sa_key(ev, m, q, b, h):
    ev.boolean("iam.disableServiceAccountKeyCreation", "user-managed service account keys cannot be created.")


def _h_sa_key_upload(ev, m, q, b, h):
    ev.boolean("iam.disableServiceAccountKeyUpload", "uploading public keys to service accounts is blocked.")


def _customer_of(store, member, node):
    kind, _, ident = str(member).partition(":")
    orgs = list((getattr(store, "organizations", None) or {}).values())
    if kind in ("user", "group", "domain"):
        dom = (ident.rsplit("@", 1)[-1] if kind != "domain" else ident).lower()
        for o in orgs:
            if str(o.get("displayName", "")).lower() == dom:
                return o.get("directoryCustomerId") or (o.get("owner") or {}).get("directoryCustomerId") or ""
        return "domain:" + dom
    if kind in ("serviceAccount", "projectOwner", "projectEditor", "projectViewer"):
        top = chain(store, node)[-1]
        o = (getattr(store, "organizations", None) or {}).get(top) or (orgs[0] if orgs else {})
        return o.get("directoryCustomerId") or ""
    if kind in ("allUsers", "allAuthenticatedUsers"):
        return kind
    return None


def _h_set_iam(ev, m, q, b, h):
    pol = b.get("policy") if isinstance(b.get("policy"), dict) else b
    seen = set()
    for bd in (pol or {}).get("bindings") or []:
        for mem in bd.get("members") or []:
            if mem in seen:
                continue
            seen.add(mem)
            cust = _customer_of(ev.store, mem, ev.node)
            if cust is None:
                continue
            ev.value("iam.allowedPolicyMemberDomains", cust, "principal '%s' is not in an allowed domain/customer" % mem)


def _h_service_enable(ev, m, q, b, h):
    ids = list(b.get("serviceIds") or [])
    if m.groupdict().get("svc"):
        ids.append(m.group("svc"))
    for sv in ids:
        ev.value("gcp.restrictServiceUsage", sv, "service '%s' cannot be used in this project" % sv)


def _sa_project(email):
    """Project id (or number for a default compute SA) that owns a service-account email; "" when not a project SA."""
    m = re.match(r"^[^@]+@([a-z][a-z0-9-]{4,28}[a-z0-9])\.iam\.gserviceaccount\.com$", str(email or ""))
    if m:
        return m.group(1)
    m = re.match(r"^(\d+)-compute@developer\.gserviceaccount\.com$", str(email or ""))
    return m.group(1) if m else ""


def _same_project(owner, project):
    if not owner or owner == project:
        return True
    if owner.isdigit():
        try:
            try:
                from core.gcp_run_core import project_number
            except ImportError:  # pragma: no cover
                from gcp_run_core import project_number  # type: ignore
            return str(project_number(project)) == owner
        except Exception:
            return True
    return False


def _cross_project_sa(ev, project, email, what):
    ev.boolean("iam.disableCrossProjectServiceAccountUsage",
               "service account '%s' belongs to another project and cannot be attached to %s in project '%s'." % (email, what, project),
               not _same_project(_sa_project(email), project))


def _h_xpn_enable_resource(ev, m, q, b, h):
    """compute.restrictSharedVpcHostProjects is evaluated at the SERVICE project being attached (the node whose policy applies), against the host project."""
    host = m.group(1)
    svc = str((b.get("xpnResource") or {}).get("id") or "")
    if not svc:
        return
    sub = _Ev(ev.store, "projects/" + svc, ev.ctx)
    sub.value("compute.restrictSharedVpcHostProjects", "projects/" + host, "service project '%s' cannot be attached to host project '%s'" % (svc, host))
    ev.res.enforced.extend(sub.res.enforced)
    ev.res.dry.extend(sub.res.dry)


def _h_subnet(ev, m, q, b, h):
    ev.boolean("compute.disableVpcExternalIpv6", "external IPv6 is not allowed on subnetworks (ipv6AccessType EXTERNAL).", str(b.get("ipv6AccessType") or "").upper() == "EXTERNAL")


def _protocol_forwarding_type(b):
    if "/targetInstances/" not in str(b.get("target") or ""):
        return ""
    return "INTERNAL" if str(b.get("loadBalancingScheme") or "EXTERNAL").upper().startswith("INTERNAL") else "EXTERNAL"


def _h_contact(ev, m, q, b, h):
    em = str(b.get("email") or "")
    if "@" in em:
        ev.value("essentialcontacts.allowedContactDomains", "@" + em.rsplit("@", 1)[1].lower(), "the email domain of '%s' is not allowed for Essential Contacts" % em)


def _h_wif_provider(ev, m, q, b, h):
    if b.get("aws"):
        ev.value("iam.workloadIdentityPoolProviders", "https://sts.amazonaws.com", "AWS workload identity providers are not allowed")
        acct = str((b.get("aws") or {}).get("accountId") or "")
        if acct:
            ev.value("iam.workloadIdentityPoolAwsAccounts", acct, "AWS account '%s' is not allowed" % acct)
    elif (b.get("oidc") or {}).get("issuerUri"):
        iss = b["oidc"]["issuerUri"]
        ev.value("iam.workloadIdentityPoolProviders", iss, "OIDC issuer '%s' is not allowed" % iss)
    elif b.get("saml"):
        mm = re.search(r'entityID="([^"]+)"', str((b["saml"] or {}).get("idpMetadataXml") or ""))
        if mm:
            ev.value("iam.workloadIdentityPoolProviders", mm.group(1), "SAML identity provider '%s' is not allowed" % mm.group(1))


def _h_trigger(ev, m, q, b, h):
    if b.get("github"):
        ev.value("cloudbuild.allowedIntegrations", "github.com", "the GitHub integration is not allowed for Cloud Build triggers")


def _h_workbench(ev, m, q, b, h):
    _locs(ev, m.group(2), "a Workbench instance")
    gs = b.get("gceSetup") or {}
    public = gs.get("disablePublicIp") is not True or any(ni.get("accessConfigs") for ni in gs.get("networkInterfaces") or [])
    ev.boolean("ainotebooks.restrictPublicIp", "Workbench instances cannot have a public IP address (set gceSetup.disablePublicIp to true).", public)
    mode = "single-user" if b.get("instanceOwners") else "service-account"
    ev.value("ainotebooks.accessMode", mode, "access mode '%s' is not allowed" % mode)
    for sa in gs.get("serviceAccounts") or []:
        _cross_project_sa(ev, m.group(1), sa.get("email"), "a Workbench instance")



_C = "(?:/[^/]+)?"
_ROUTES = [
    # (methods, regex, handler, (resourceType, methodType, name-fn) for custom constraints)
    (("POST",), r"^/storage/v1/b/?$", _h_bucket_create, ("storage.googleapis.com/Bucket", "CREATE")),
    (("PATCH", "PUT"), r"^/storage/v1/b/([^/]+)/?$", _h_bucket_update, ("storage.googleapis.com/Bucket", "UPDATE")),
    (("PUT", "POST"), r"^/storage/v1/b/([^/]+)/iam/?$", _h_bucket_iam, None),
    (("POST",), r"^/compute/[^/]+/projects/([^/]+)/zones/([^/]+)/instances/?$", _h_instance_insert, ("compute.googleapis.com/Instance", "CREATE")),
    (("POST",), r"^/compute/[^/]+/projects/([^/]+)/zones/([^/]+)/instances/[^/]+/setMetadata$", _h_metadata, None),
    (("POST",), r"^/compute/[^/]+/projects/([^/]+)/setCommonInstanceMetadata$", _h_metadata, None),
    (("POST",), r"^/compute/[^/]+/projects/([^/]+)/zones/([^/]+)/disks/?$", _h_disk_insert, ("compute.googleapis.com/Disk", "CREATE")),
    (("POST",), r"^/compute/[^/]+/projects/([^/]+)/(global|regions/[^/]+)/forwardingRules/?$", _h_forwarding_rule, None),
    (("POST",), r"^/compute/[^/]+/projects/([^/]+)/regions/([^/]+)/vpnTunnels/?$", _h_vpn, None),
    (("POST",), r"^/sql/v1(?:beta4)?/projects/([^/]+)/instances/?$", _h_sql_insert, ("sqladmin.googleapis.com/Instance", "CREATE")),
    (("PATCH", "PUT"), r"^/sql/v1(?:beta4)?/projects/([^/]+)/instances/([^/]+)/?$", _h_sql_update, ("sqladmin.googleapis.com/Instance", "UPDATE")),
    (("POST",), r"^/bigquery/v2/projects/([^/]+)/datasets/?$", _h_bq_dataset, ("bigquery.googleapis.com/Dataset", "CREATE")),
    (("POST",), r"^/v1/projects/([^/]+)/locations/([^/]+)/keyRings/?$", _h_location_only("a key ring"), None),
    (("POST",), r"^/v1/projects/([^/]+)/locations/([^/]+)/repositories/?$", _h_location_only("an Artifact Registry repository"), ("artifactregistry.googleapis.com/Repository", "CREATE")),
    (("POST",), r"^/v1/projects/([^/]+)/locations/([^/]+)/clusters/?$", _h_cluster, ("container.googleapis.com/Cluster", "CREATE")),
    (("POST",), r"^/v1/projects/([^/]+)/secrets/?$", _h_secret, ("secretmanager.googleapis.com/Secret", "CREATE")),
    (("POST",), r"^/v2/projects/([^/]+)/locations/([^/]+)/services/?$", _h_run_service, ("run.googleapis.com/Service", "CREATE")),
    (("PATCH",), r"^/v2/projects/([^/]+)/locations/([^/]+)/services/([^/]+)/?$", _h_run_service, ("run.googleapis.com/Service", "UPDATE")),
    (("POST",), r"^/v[12]/projects/([^/]+)/locations/([^/]+)/functions/?$", _h_function, ("cloudfunctions.googleapis.com/CloudFunction", "CREATE")),
    (("POST",), r"^/compute/[^/]+/projects/([^/]+)/enableXpnResource/?$", _h_xpn_enable_resource, None),
    (("POST", "PATCH", "PUT"), r"^/compute/[^/]+/projects/([^/]+)/regions/([^/]+)/subnetworks(?:/[^/]+)?/?$", _h_subnet, None),
    (("POST",), r"^/v1/projects/([^/]+)/contacts/?$", _h_contact, None),
    (("POST",), r"^/v1/projects/([^/]+)/locations/[^/]+/workloadIdentityPools/[^/]+/providers/?$", _h_wif_provider, None),
    (("POST",), r"^/v1/projects/([^/]+)/(?:locations/[^/]+/)?triggers/?$", _h_trigger, None),
    (("POST",), r"^/v2/projects/([^/]+)/locations/([^/]+)/instances/?$", _h_workbench, None),
    (("POST",), r"^/v1/projects/([^/]+)/serviceAccounts/?$", _h_sa_create, None),
    (("POST",), r"^/v1/projects/([^/]+)/serviceAccounts/([^/]+)/keys/?$", _h_sa_key, None),
    (("POST",), r"^/v1/projects/([^/]+)/serviceAccounts/([^/]+)/keys:upload$", _h_sa_key_upload, None),
    (("POST",), r"^/v1/projects/([^/]+)/services/(?P<svc>[^/:]+):enable$", _h_service_enable, None),
    (("POST",), r"^/v1/projects/([^/]+)/services:batchEnable$", _h_service_enable, None),
    (("POST",), r"^/v[13]/(?:projects/[^/]+)(?:/[^:]+)?:setIamPolicy$", _h_set_iam, None),
]
_ROUTES = [(mt, re.compile(rx), fn, cu) for mt, rx, fn, cu in _ROUTES]
_RT_FULLNAME = {"storage.googleapis.com/Bucket": lambda m, b: "projects/_/buckets/%s" % (b.get("name") or (m.group(1) if m.re.groups and "/b/" in m.string else "")),
                "sqladmin.googleapis.com/Instance": lambda m, b: "projects/%s/instances/%s" % (m.group(1), b.get("name") or (m.group(2) if m.re.groups > 1 else "")),
                "compute.googleapis.com/Instance": lambda m, b: "projects/%s/zones/%s/instances/%s" % (m.group(1), m.group(2), b.get("name", "")),
                "compute.googleapis.com/Disk": lambda m, b: "projects/%s/zones/%s/disks/%s" % (m.group(1), m.group(2), b.get("name", "")),
                "run.googleapis.com/Service": lambda m, b: "projects/%s/locations/%s/services/%s" % (m.group(1), m.group(2), b.get("name") or (m.group(3) if m.re.groups > 2 else "")),
                "container.googleapis.com/Cluster": lambda m, b: "projects/%s/locations/%s/clusters/%s" % (m.group(1), m.group(2), (b.get("cluster") or {}).get("name", ""))}
CUSTOM_RESOURCE_TYPES = sorted({cu[0] for _m, _r, _f, cu in _ROUTES if cu})


def _gcs_wide(ev, path, headers):
    """Checks that apply to every Cloud Storage request: storage.secureHttpTransport, storage.restrictAuthTypes."""
    h = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
    ev.boolean("storage.secureHttpTransport", "requests over plain HTTP are denied.", h.get("x-forwarded-proto", "").lower() == "http")
    auth = h.get("authorization", "")
    if auth.startswith(("AWS4-HMAC-SHA256", "AWS ", "GOOG4-HMAC-SHA256")):
        who = h.get("x-vyomi-principal", "")
        ev.value("storage.restrictAuthTypes", "SERVICE_ACCOUNT_HMAC_SIGNED_REQUESTS" if who.endswith("gserviceaccount.com") else "USER_ACCOUNT_HMAC_SIGNED_REQUESTS",
                 "HMAC-signed requests are not allowed", ("ALL_HMAC_SIGNED_REQUESTS",))


_INT64_KEY = re.compile(r"(?:Gb|Gib|Mb|Mib|Kb|Count|Size|Seconds|Concurrency|Port|Days|Bytes|Replicas|Instances)$|^(?:size|count|port|ttl|capacity)$", re.I)
_INT64_VAL = re.compile(r"^-?\d{1,18}$")


def _int64ify(v, key=""):
    """REST clients emit int64 as a JSON string (\"sizeGb\": \"500\"); the CEL a custom constraint runs sees the typed proto field, so
    `resource.sizeGb > 100` must treat \"500\" as 500. Only int64-looking field names are coerced, never names / ids / labels."""
    if isinstance(v, dict):
        return {k: _int64ify(x, str(k)) for k, x in v.items()}
    if isinstance(v, list):
        return [_int64ify(x, key) for x in v]
    if isinstance(v, str) and _INT64_VAL.match(v) and _INT64_KEY.search(key):
        return int(v)
    return v


def _custom_checks(ev, rtype, mtype, resource, fullname):
    resource = _int64ify(resource)
    store = ev.store
    for short, c in sorted(_custom(store).items()):
        if rtype not in c.get("resourceTypes", []) or mtype not in c.get("methodTypes", []):
            continue
        for dry in (False, True):
            if not enforced(store, ev.node, "custom." + short.replace("custom.", "", 1), dry, tags=ev.tags):
                continue
            try:
                hit = _cel.evaluate(c["condition"], {"resource": resource}, {}, default=False) is True
            except Exception:
                hit = False
            bad = hit if c.get("actionType") == "DENY" else not hit
            if bad:
                cons = c["name"].rsplit("/", 1)[-1]
                ev._add(Violation(cons, ev.node, c.get("description") or c.get("displayName") or "the request violates the constraint", "CUSTOM_CONSTRAINT", fullname, custom=True), dry)
            if not dry and ev.res.enforced and ev.res.enforced[-1].custom and bad:
                break


def evaluate_request(store, method, path, query=None, body=None, headers=None, ctx=None):
    """Evaluate every Org Policy hook against one request. -> Result (enforced violations, dry-run violations). Pure; no side effects."""
    res = Result()
    if store is None or not (getattr(store, "org_policies", None)):
        return res
    method = str(method).upper()
    p = str(path).split("?", 1)[0]
    ctx = ctx or {}
    b = body if isinstance(body, dict) else {}
    q = query or {}
    project = _project_for(p, q, b, ctx)
    if not project:
        return res
    ev = _Ev(store, "projects/" + project, ctx)
    ev.res.project = project
    if ctx.get("svc") == "gcp-gcs":
        _gcs_wide(ev, p, headers)
    for methods, rx, fn, cu in _ROUTES:
        if method not in methods:
            continue
        mt = rx.match(p)
        if not mt:
            continue
        hh = {"_create": method == "POST"}
        try:
            fn(ev, mt, q, b, dict(hh, **{str(k).lower(): v for k, v in (headers or {}).items()}))
        except Exception:
            pass
        if cu:
            rtype, mtype = cu
            fullname = _RT_FULLNAME.get(rtype, lambda m_, b_: b_.get("name", ""))(mt, b)
            r = dict(b.get("cluster") or b) if rtype == "container.googleapis.com/Cluster" else dict(b)
            if fullname and (rtype in _RT_FULLNAME or "name" not in r):
                r["name"] = fullname
            ev.res.resource_type, ev.res.resource_name, ev.res.resource = rtype, fullname, r
            try:
                _custom_checks(ev, rtype, mtype, r, fullname)
            except Exception:
                pass
        break
    return ev.res


def request_gate(store, method, path, query=None, body=None, headers=None, ctx=None):
    """Raise the first enforced Violation (dry-run ones never block). Kept for callers that only need the verdict."""
    r = evaluate_request(store, method, path, query, body, headers, ctx)
    if r.enforced:
        raise r.enforced[0]
    return None


def violation_response(v):
    import json
    msg = v.message()
    return {"status": 412, "headers": {"content-type": "application/json; charset=UTF-8"},
            "body": json.dumps({"error": {"code": 412, "message": msg, "status": "FAILED_PRECONDITION",
                                          "errors": [{"message": msg, "domain": "global", "reason": "conditionNotMet"}]}}).encode()}


# ------------------------------------------------------------------ custom constraints (orgpolicy v2 customConstraints)
_CC_NAME = re.compile(r"^custom\.[A-Za-z0-9_.]{1,60}$")


def validate_custom_constraint(store, parent, body, name_hint=""):
    """-> (normalised constraint, None) | (None, message)."""
    name = str(body.get("name") or name_hint or "")
    short = name.rsplit("/", 1)[-1]
    if not _CC_NAME.match(short):
        return None, "Custom constraint name must be custom.<id> (letters, digits, '_' and '.')."
    rts = list(body.get("resourceTypes") or [])
    if not rts:
        return None, "resourceTypes is required."
    for r in rts:
        if r not in CUSTOM_RESOURCE_TYPES:
            return None, "Resource type %s is not supported by this simulator (supported: %s)." % (r, ", ".join(CUSTOM_RESOURCE_TYPES))
    mts = list(body.get("methodTypes") or [])
    if not mts or any(m not in ("CREATE", "UPDATE") for m in mts):
        return None, "methodTypes must list CREATE and/or UPDATE."
    if body.get("actionType") not in ("ALLOW", "DENY"):
        return None, "actionType must be ALLOW or DENY."
    cond = str(body.get("condition") or "").strip()
    if not cond:
        return None, "condition (a CEL expression over `resource`) is required."
    try:
        _cel.compile_expr(cond)
    except Exception as e:  # noqa: BLE001
        return None, "condition is not a valid CEL expression: %s" % e
    return {"name": "%s/customConstraints/%s" % (parent, short), "resourceTypes": rts, "methodTypes": mts, "condition": cond, "actionType": body["actionType"],
            "displayName": str(body.get("displayName") or ""), "description": str(body.get("description") or "")}, None
