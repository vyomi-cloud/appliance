"""Wave 3 of the GCP security layer: Org Policy (catalog hooks, tag conditions, custom constraints, dry-run, audit + SCC) and Binary Authorization
(GKE admission, continuous validation, breakglass, dry-run, KMS-backed attestors, audit logs).
Run: PYTHONPATH=. python3 tests/conformance/test_gcp_security_wave3.py"""
import base64
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
from core.aws_wire_router import AwsWireRouter  # noqa: E402
from core import gcp_binauthz_core as ba  # noqa: E402
from core import gcp_orgpolicy_core as op  # noqa: E402

AwsWireRouter.STRICT_GCP_PROJECT = False
R = AwsWireRouter()
PASS = FAIL = 0


def check(name, ok, detail=""):
    global PASS, FAIL
    PASS, FAIL = PASS + (1 if ok else 0), FAIL + (0 if ok else 1)
    print(f"[{'PASS' if ok else 'FAIL'}] {name}{' - ' + str(detail)[:500] if detail and not ok else ''}")


def call(method, path, body=None, query=None, headers=None):
    out = R.handle(method, path, query or {}, headers or {}, json.dumps(body).encode() if body is not None else b"")
    try:
        return out["status"], json.loads(out["body"] or b"{}")
    except Exception:
        return out["status"], {"_raw": (out.get("body") or b"")[:200]}


def logs(log_id, proj, flt=""):
    f = 'logName="projects/%s/logs/%s"' % (proj, log_id.replace("/", "%2F")) + (" AND " + flt if flt else "")
    return call("POST", "/v2/entries:list", {"resourceNames": ["projects/" + proj], "filter": f})[1].get("entries", [])


def findings(proj, category):
    out = []
    for f in R.s3.account.get("gcp_scc", {}).get("custom", {}).values():
        if f.get("category") == category and ("projects/%s/" % proj) in f.get("name", ""):
            out.append(f)
    return out


def policy(proj, constraint, spec=None, dry=None, org=False):
    parent = proj if org else "projects/" + proj
    body = {"name": f"{parent}/policies/" + (constraint if constraint.startswith("custom.") else "constraints/" + constraint)}
    if spec is not None:
        body["spec"] = spec
    if dry is not None:
        body["dryRunSpec"] = dry
    return call("POST", f"/v2/{parent}/policies", body)


def enforce(proj, constraint):
    st, _ = policy(proj, constraint, {"rules": [{"enforce": True}]})
    assert st == 200, (constraint, st)


def denied(st, d, constraint):
    return st == 412 and constraint in json.dumps(d)


# ═══ Org Policy ═════════════════════════════════════════════════════════════════════════
P = "w3-org"
check("catalog: >= 30 constraints have a real enforcement hook", sum(1 for v in op.CATALOG.values() if v["vyomi"]["enforcedBy"]) >= 30, sum(1 for v in op.CATALOG.values() if v["vyomi"]["enforcedBy"]))

# storage: UBLA, PAP, locations
enforce(P, "storage.uniformBucketLevelAccess")
st, d = call("POST", "/storage/v1/b", {"name": "w3-b1"}, query={"project": P})
check("storage.uniformBucketLevelAccess denies a bucket without UBLA", denied(st, d, "storage.uniformBucketLevelAccess"), d)
st, d = call("POST", "/storage/v1/b", {"name": "w3-b1", "iamConfiguration": {"uniformBucketLevelAccess": {"enabled": True}}}, query={"project": P})
check("...and allows one with UBLA", st == 200, d)
st, d = call("PATCH", "/storage/v1/b/w3-b1", {"iamConfiguration": {"uniformBucketLevelAccess": {"enabled": False}}}, query={"project": P})
check("storage.uniformBucketLevelAccess also blocks turning UBLA off (update)", denied(st, d, "storage.uniformBucketLevelAccess"), d)
enforce(P, "storage.publicAccessPrevention")
st, d = call("PUT", "/storage/v1/b/w3-b1/iam", {"bindings": [{"role": "roles/storage.objectViewer", "members": ["allUsers"]}]}, query={"project": P})
check("storage.publicAccessPrevention blocks granting allUsers on a bucket", denied(st, d, "storage.publicAccessPrevention"), d)
policy(P, "gcp.resourceLocations", {"rules": [{"values": {"allowedValues": ["in:us-locations"]}}]})
st, d = call("POST", "/storage/v1/b", {"name": "w3-eu", "location": "EU", "iamConfiguration": {"uniformBucketLevelAccess": {"enabled": True}, "publicAccessPrevention": "enforced"}}, query={"project": P})
check("gcp.resourceLocations denies a bucket in EU", denied(st, d, "gcp.resourceLocations"), d)
st, d = call("POST", "/storage/v1/b", {"name": "w3-us", "location": "US-CENTRAL1", "iamConfiguration": {"uniformBucketLevelAccess": {"enabled": True}, "publicAccessPrevention": "enforced"}}, query={"project": P})
check("...allows us-central1 (value group in:us-locations)", st == 200, d)
st, d = call("POST", f"/v2/projects/{P}/locations/europe-west1/services", {"template": {"containers": [{"image": "gcr.io/x/y"}]}}, query={"serviceId": "eu-svc"})
check("gcp.resourceLocations also covers Cloud Run services", denied(st, d, "gcp.resourceLocations"), d)
st, d = call("POST", f"/v1/projects/{P}/locations/europe-west4/keyRings", {}, query={"keyRingId": "eu-ring"})
check("gcp.resourceLocations also covers KMS key rings", denied(st, d, "gcp.resourceLocations"), d)
st, d = call("POST", f"/bigquery/v2/projects/{P}/datasets", {"datasetReference": {"datasetId": "eu_ds"}, "location": "EU"})
check("gcp.resourceLocations also covers BigQuery datasets", denied(st, d, "gcp.resourceLocations"), d)
st, d = call("POST", f"/v1/projects/{P}/locations/europe-west1/repositories", {"format": "DOCKER"}, query={"repositoryId": "eu-repo"})
check("gcp.resourceLocations also covers Artifact Registry repositories", denied(st, d, "gcp.resourceLocations"), d)
st, d = call("POST", f"/v1/projects/{P}/locations/europe-west1/clusters", {"cluster": {"name": "eu-gke"}})
check("gcp.resourceLocations also covers GKE clusters", denied(st, d, "gcp.resourceLocations"), d)

# iam
enforce(P, "iam.disableServiceAccountKeyCreation")
call("POST", f"/v1/projects/{P}/serviceAccounts", {"accountId": "w3-sa-one", "serviceAccount": {"displayName": "x"}})
st, d = call("POST", f"/v1/projects/{P}/serviceAccounts/w3-sa-one@{P}.iam.gserviceaccount.com/keys", {})
check("iam.disableServiceAccountKeyCreation denies key creation", denied(st, d, "iam.disableServiceAccountKeyCreation"), d)
enforce(P, "iam.disableServiceAccountKeyUpload")
st, d = call("POST", f"/v1/projects/{P}/serviceAccounts/w3-sa-one@{P}.iam.gserviceaccount.com/keys:upload", {"publicKeyData": "AAAA"})
check("iam.disableServiceAccountKeyUpload denies key upload", denied(st, d, "iam.disableServiceAccountKeyUpload"), d)
enforce(P, "iam.disableServiceAccountCreation")
st, d = call("POST", f"/v1/projects/{P}/serviceAccounts", {"accountId": "w3-sa-two"})
check("iam.disableServiceAccountCreation denies SA creation", denied(st, d, "iam.disableServiceAccountCreation"), d)
org = sorted(R.gcp_rm.organizations)[0] if R.gcp_rm.organizations else None
st, od = call("GET", "/v3/organizations/908614232548")
org = od.get("name") or "organizations/908614232548"
cust = (od.get("directoryCustomerId") or "")
check("setup: organization has a customer id", bool(cust), od)
pdom = "w3-dom"
policy(pdom, "iam.allowedPolicyMemberDomains", {"rules": [{"values": {"allowedValues": [cust]}}]})
st, d = call("POST", f"/v3/projects/{pdom}:setIamPolicy", {"policy": {"bindings": [{"role": "roles/viewer", "members": ["user:eve@evil.example"]}]}})
check("iam.allowedPolicyMemberDomains denies a member outside the customer's domain", denied(st, d, "iam.allowedPolicyMemberDomains"), d)
st, d = call("POST", f"/v1/projects/{pdom}:setIamPolicy", {"policy": {"bindings": [{"role": "roles/viewer", "members": ["user:ann@" + (od.get("displayName") or "vyomi.example.com"), "serviceAccount:x@%s.iam.gserviceaccount.com" % pdom]}]}})
check("...allows a member of the organization's domain and a project service account", st == 200, d)
st, d = call("POST", f"/v3/projects/{pdom}:setIamPolicy", {"policy": {"bindings": [{"role": "roles/viewer", "members": ["allUsers"]}]}})
check("...and denies allUsers", denied(st, d, "iam.allowedPolicyMemberDomains"), d)

# compute
C = "w3-compute"
ip = f"/compute/v1/projects/{C}/zones/us-central1-a/instances"
enforce(C, "compute.requireOsLogin")
st, d = call("POST", ip, {"name": "vm-os", "machineType": "e2-micro", "metadata": {"items": [{"key": "enable-oslogin", "value": "FALSE"}]}})
check("compute.requireOsLogin denies enable-oslogin=FALSE", denied(st, d, "compute.requireOsLogin"), d)
st, d = call("POST", f"/compute/v1/projects/{C}/setCommonInstanceMetadata", {"items": [{"key": "enable-oslogin", "value": "FALSE"}]})
check("...and project-wide metadata setting it to FALSE", denied(st, d, "compute.requireOsLogin"), d)
enforce(C, "compute.requireShieldedVm")
st, d = call("POST", ip, {"name": "vm-sh", "machineType": "e2-micro", "shieldedInstanceConfig": {"enableVtpm": False}})
check("compute.requireShieldedVm denies a VM with vTPM off", denied(st, d, "compute.requireShieldedVm"), d)
enforce(C, "compute.disableNestedVirtualization")
st, d = call("POST", ip, {"name": "vm-nv", "machineType": "e2-micro", "advancedMachineFeatures": {"enableNestedVirtualization": True}})
check("compute.disableNestedVirtualization denies nested virtualization", denied(st, d, "compute.disableNestedVirtualization"), d)
policy(C, "compute.trustedImageProjects", {"rules": [{"values": {"allowedValues": ["projects/debian-cloud"]}}]})
st, d = call("POST", ip, {"name": "vm-im", "machineType": "e2-micro", "disks": [{"boot": True, "initializeParams": {"sourceImage": "projects/evil-images/global/images/x"}}]})
check("compute.trustedImageProjects denies an image from an untrusted project", denied(st, d, "compute.trustedImageProjects"), d)
policy(C, "compute.restrictLoadBalancerCreationForTypes", {"rules": [{"values": {"allowedValues": ["in:INTERNAL"]}}]})
st, d = call("POST", f"/compute/v1/projects/{C}/global/forwardingRules", {"name": "fr1", "loadBalancingScheme": "EXTERNAL", "target": f"projects/{C}/global/targetHttpProxies/p"})
check("compute.restrictLoadBalancerCreationForTypes denies an external HTTP(S) LB when only INTERNAL is allowed", denied(st, d, "compute.restrictLoadBalancerCreationForTypes"), d)
st, d = call("POST", f"/compute/v1/projects/{C}/regions/us-central1/forwardingRules", {"name": "fr2", "loadBalancingScheme": "INTERNAL", "backendService": "x"})
check("...and allows an internal TCP/UDP LB", st != 412, d)
policy(C, "compute.restrictVpnPeerIPs", {"rules": [{"values": {"allowedValues": ["203.0.113.9"]}}]})
st, d = call("POST", f"/compute/v1/projects/{C}/regions/us-central1/vpnTunnels", {"name": "t1", "peerIp": "198.51.100.1"})
check("compute.restrictVpnPeerIPs denies an unlisted peer", denied(st, d, "compute.restrictVpnPeerIPs"), d)

# serverless + gke + bigquery
S = "w3-serverless"
policy(S, "run.allowedIngress", {"rules": [{"values": {"allowedValues": ["internal", "internal-and-cloud-load-balancing"]}}]})
sv = f"/v2/projects/{S}/locations/us-central1/services"
st, d = call("POST", sv, {"template": {"containers": [{"image": "gcr.io/x/y"}]}, "ingress": "INGRESS_TRAFFIC_ALL"}, query={"serviceId": "open"})
check("run.allowedIngress denies INGRESS_TRAFFIC_ALL", denied(st, d, "run.allowedIngress"), d)
st, d = call("POST", sv, {"template": {"containers": [{"image": "gcr.io/x/y"}]}}, query={"serviceId": "dflt"})
check("...and the default (all) ingress when none is given", denied(st, d, "run.allowedIngress"), d)
st, d = call("POST", sv, {"template": {"containers": [{"image": "gcr.io/x/y"}]}, "ingress": "INGRESS_TRAFFIC_INTERNAL_ONLY"}, query={"serviceId": "inner"})
check("...allows internal-only", st == 200, d)
enforce(S, "run.requireInvokerIam")
st, d = call("POST", sv, {"template": {"containers": [{"image": "gcr.io/x/y"}]}, "ingress": "INGRESS_TRAFFIC_INTERNAL_ONLY", "invokerIamDisabled": True}, query={"serviceId": "noiam"})
check("run.requireInvokerIam denies invokerIamDisabled", denied(st, d, "run.requireInvokerIam"), d)
policy(S, "cloudfunctions.allowedIngressSettings", {"rules": [{"values": {"allowedValues": ["ALLOW_INTERNAL_ONLY"]}}]})
enforce(S, "cloudfunctions.requireVPCConnector")
fn = f"/v2/projects/{S}/locations/us-central1/functions"
st, d = call("POST", fn, {"buildConfig": {"runtime": "python312", "entryPoint": "f", "source": {"storageSource": {"bucket": "b", "object": "o"}}}, "serviceConfig": {"ingressSettings": "ALLOW_ALL"}}, query={"functionId": "f1"})
check("cloudfunctions.allowedIngressSettings denies ALLOW_ALL", denied(st, d, "cloudfunctions.allowedIngressSettings"), d)
st, d = call("POST", fn, {"buildConfig": {"runtime": "python312", "entryPoint": "f", "source": {"storageSource": {"bucket": "b", "object": "o"}}}, "serviceConfig": {"ingressSettings": "ALLOW_INTERNAL_ONLY"}}, query={"functionId": "f2"})
check("cloudfunctions.requireVPCConnector denies a function without a connector", denied(st, d, "cloudfunctions.requireVPCConnector"), d)

G = "w3-gke"
for c in ("container.managed.enablePrivateNodes", "container.managed.enableBinaryAuthorization", "container.managed.enableShieldedNodes", "container.managed.disableLegacyAbac"):
    enforce(G, c)
st, d = call("POST", f"/v1/projects/{G}/locations/us-central1-a/clusters", {"cluster": {"name": "plain", "legacyAbac": {"enabled": True}, "shieldedNodes": {"enabled": False}}})
j = json.dumps(d)
check("container.managed.* deny a public, non-BinAuthz, legacy-ABAC cluster", st == 412 and "container.managed." in j, d)
BQ = "w3-bq"
enforce(BQ, "bigquery.disableBQOmniAWS")
st, d = call("POST", f"/bigquery/v2/projects/{BQ}/datasets", {"datasetReference": {"datasetId": "omni"}, "location": "aws-us-east-1"})
check("bigquery.disableBQOmniAWS denies an AWS Omni dataset", denied(st, d, "bigquery.disableBQOmniAWS"), d)
policy(BQ, "gcp.restrictNonCmekServices", {"rules": [{"values": {"deniedValues": ["bigquery.googleapis.com"]}}]})
st, d = call("POST", f"/bigquery/v2/projects/{BQ}/datasets", {"datasetReference": {"datasetId": "plain"}, "location": "US"})
check("gcp.restrictNonCmekServices denies a dataset without a CMEK key", denied(st, d, "gcp.restrictNonCmekServices"), d)
policy(BQ, "gcp.restrictCmekCryptoKeyProjects", {"rules": [{"values": {"allowedValues": ["under:projects/w3-keys"]}}]})
st, d = call("POST", f"/bigquery/v2/projects/{BQ}/datasets", {"datasetReference": {"datasetId": "badkey"}, "location": "US", "defaultEncryptionConfiguration": {"kmsKeyName": "projects/other/locations/us/keyRings/r/cryptoKeys/k"}})
check("gcp.restrictCmekCryptoKeyProjects denies a key from another project", denied(st, d, "gcp.restrictCmekCryptoKeyProjects"), d)
st, d = call("POST", f"/bigquery/v2/projects/{BQ}/datasets", {"datasetReference": {"datasetId": "goodkey"}, "location": "US", "defaultEncryptionConfiguration": {"kmsKeyName": "projects/w3-keys/locations/us/keyRings/r/cryptoKeys/k"}})
check("...and allows one from the allowed project", st != 412, d)
policy(S, "gcp.restrictServiceUsage", {"rules": [{"values": {"allowedValues": ["run.googleapis.com"]}}]})
st, d = call("POST", f"/v1/projects/{S}/services/compute.googleapis.com:enable", {})
check("gcp.restrictServiceUsage denies enabling an unlisted service", denied(st, d, "gcp.restrictServiceUsage"), d)
policy("w3-http", "storage.secureHttpTransport", {"rules": [{"enforce": True}]})
st, d = call("POST", "/storage/v1/b", {"name": "w3-http-b"}, query={"project": "w3-http"}, headers={"x-forwarded-proto": "http"})
check("storage.secureHttpTransport denies plain-HTTP requests", denied(st, d, "storage.secureHttpTransport"), d)
policy("w3-hmac", "storage.restrictAuthTypes", {"rules": [{"values": {"deniedValues": ["USER_ACCOUNT_HMAC_SIGNED_REQUESTS"]}}]})
st, d = call("POST", "/storage/v1/b", {"name": "w3-hmac-b"}, query={"project": "w3-hmac"}, headers={"authorization": "AWS4-HMAC-SHA256 Credential=x"})
check("storage.restrictAuthTypes denies HMAC-signed user requests", denied(st, d, "storage.restrictAuthTypes"), d)

# sql
Q = "w3-sql"
enforce(Q, "sql.restrictPublicIp")
st, d = call("PATCH", f"/sql/v1beta4/projects/{Q}/instances/db1", {"settings": {"ipConfiguration": {"ipv4Enabled": True}}})
check("sql.restrictPublicIp also denies enabling a public IP on update", denied(st, d, "sql.restrictPublicIp"), d)

# conditional (tag) rules
T = "w3-tags"
st, tk = call("POST", "/v3/tagKeys", {"parent": org, "shortName": "env"})
st, tv = call("POST", "/v3/tagValues", {"parent": tk["name"], "shortName": "prod"})
from core import gcp_resourcemanager_core as _rmc  # noqa: E402
num = _rmc._project_number(T)
call("POST", "/v3/tagBindings", {"parent": f"//cloudresourcemanager.googleapis.com/projects/{num}", "tagValue": tv["name"]})
st, d = policy(T, "storage.uniformBucketLevelAccess", {"rules": [{"condition": {"expression": f"resource.matchTagId('{tk['name']}', '{tv['name']}')"}, "enforce": True}, {"enforce": False}]})
check("setup: conditional policy created", st == 200, d)
st, d = call("POST", "/storage/v1/b", {"name": "w3-tag-b"}, query={"project": T})
check("conditional rule: matchTagId true -> constraint enforced", denied(st, d, "storage.uniformBucketLevelAccess"), d)
T2 = "w3-untagged"
policy(T2, "storage.uniformBucketLevelAccess", {"rules": [{"condition": {"expression": f"resource.matchTagId('{tk['name']}', '{tv['name']}')"}, "enforce": True}, {"enforce": False}]})
st, d = call("POST", "/storage/v1/b", {"name": "w3-untag-b"}, query={"project": T2})
check("conditional rule: untagged project falls back to the unconditional rule (not enforced)", st == 200, d)
T3 = "w3-tagns"
call("POST", "/v3/tagBindings", {"parent": f"//cloudresourcemanager.googleapis.com/projects/{_rmc._project_number(T3)}", "tagValue": tv["name"]})
policy(T3, "storage.uniformBucketLevelAccess", {"rules": [{"condition": {"expression": "resource.matchTag('%s/env', 'prod') && !resource.matchTag('%s/env', 'dev')" % (org.split("/")[-1], org.split("/")[-1])}, "enforce": True}]})
st, d = call("POST", "/storage/v1/b", {"name": "w3-tagns-b"}, query={"project": T3})
check("conditional rule: matchTag by namespaced name, && and !", denied(st, d, "storage.uniformBucketLevelAccess"), d)

# custom constraints
st, d = call("POST", f"/v2/{org}/customConstraints", {"name": f"{org}/customConstraints/custom.bucketPrefix", "resourceTypes": ["storage.googleapis.com/Bucket"], "methodTypes": ["CREATE", "UPDATE"],
                                                        "condition": "resource.name.startsWith('projects/_/buckets/team-')", "actionType": "ALLOW", "displayName": "Bucket prefix", "description": "Buckets must be named team-*."})
check("customConstraints.create", st == 200 and d["name"].endswith("custom.bucketPrefix"), d)
check("customConstraints.get / list", call("GET", f"/v2/{org}/customConstraints/custom.bucketPrefix")[0] == 200 and len(call("GET", f"/v2/{org}/customConstraints")[1]["customConstraints"]) == 1)
check("customConstraints.create rejects an unsupported resource type and bad CEL",
      call("POST", f"/v2/{org}/customConstraints", {"name": f"{org}/customConstraints/custom.bad", "resourceTypes": ["nope.googleapis.com/X"], "methodTypes": ["CREATE"], "condition": "true", "actionType": "DENY"})[0] == 400
      and call("POST", f"/v2/{org}/customConstraints", {"name": f"{org}/customConstraints/custom.bad2", "resourceTypes": ["storage.googleapis.com/Bucket"], "methodTypes": ["CREATE"], "condition": "resource.name ==", "actionType": "DENY"})[0] == 400)
CU = "w3-custom"
st, d = policy(CU, "custom.bucketPrefix", {"rules": [{"enforce": True}]})
check("a policy can enforce a custom constraint", st == 200, d)
st, d = call("POST", "/storage/v1/b", {"name": "random-bucket"}, query={"project": CU})
check("custom constraint (ALLOW, CREATE) denies a bucket whose name fails the CEL condition", st == 412 and "customConstraints/custom.bucketPrefix" in json.dumps(d) and "team-" in json.dumps(d), d)
st, d = call("POST", "/storage/v1/b", {"name": "team-ok"}, query={"project": CU})
check("...and allows a matching name", st == 200, d)
call("POST", f"/v2/{org}/customConstraints", {"name": f"{org}/customConstraints/custom.noPublicSql", "resourceTypes": ["sqladmin.googleapis.com/Instance"], "methodTypes": ["CREATE", "UPDATE"],
                                                "condition": "resource.settings.ipConfiguration.ipv4Enabled == true", "actionType": "DENY", "description": "No public IPv4."})
policy(CU, "custom.noPublicSql", {"rules": [{"enforce": True}]})
st, d = call("POST", f"/sql/v1beta4/projects/{CU}/instances", {"name": "pub", "settings": {"ipConfiguration": {"ipv4Enabled": True}}})
check("custom constraint (DENY) on a Cloud SQL instance", st == 412 and "custom.noPublicSql" in json.dumps(d), d)
st, d = call("PATCH", f"/sql/v1beta4/projects/{CU}/instances/pub", {"settings": {"ipConfiguration": {"ipv4Enabled": True}}})
check("custom constraint methodType UPDATE is evaluated on patch", st == 412 and "custom.noPublicSql" in json.dumps(d), d)
check("deleting a referenced custom constraint is refused", call("DELETE", f"/v2/{org}/customConstraints/custom.bucketPrefix")[0] == 400)
check("customConstraints.patch changes the condition", call("PATCH", f"/v2/{org}/customConstraints/custom.noPublicSql", {"description": "changed"})[1].get("description") == "changed")
st, d = call("GET", f"/v2/projects/{CU}/policies/custom.bucketPrefix:getEffectivePolicy")
check("getEffectivePolicy works for a custom constraint", st == 200 and d["spec"]["rules"][0]["enforce"] is True, d)

# dry-run + audit + SCC
DR = "w3-dry"
st, d = policy(DR, "storage.uniformBucketLevelAccess", dry={"rules": [{"enforce": True}]})
check("setup: dry-run-only policy", st == 200, d)
st, d = call("POST", "/storage/v1/b", {"name": "w3-dry-b"}, query={"project": DR})
check("dry-run policy: the request is NOT blocked", st == 200, d)
ents = logs("cloudaudit.googleapis.com/policy", DR)
e = ents[0] if ents else {}
m = (e.get("protoPayload") or {}).get("metadata", {})
check("dry-run policy: a policy audit entry with dryRun=true and OrgPolicyViolationInfo is written", bool(ents) and m.get("dryRun") is True and m["@type"].endswith("OrgPolicyViolationInfo")
      and m["violationInfo"][0]["constraint"] == "constraints/storage.uniformBucketLevelAccess" and m["violationInfo"][0]["policyType"] == "BOOLEAN_CONSTRAINT", ents[:1])
check("dry-run policy: SCC finding ORG_POLICY_DRY_RUN_VIOLATION", bool(findings(DR, "ORG_POLICY_DRY_RUN_VIOLATION")))
ents = logs("cloudaudit.googleapis.com/policy", P, 'protoPayload.serviceName="storage.googleapis.com"')
enf = [x for x in ents if (x["protoPayload"]["metadata"].get("violationInfo") or [{}])[0].get("constraint") == "constraints/gcp.resourceLocations"]
check("enforced violation: policy audit entry with status FAILED_PRECONDITION(9), list policyType and checkedValue", bool(enf) and enf[0]["protoPayload"]["status"]["code"] == 9
      and enf[0]["protoPayload"]["metadata"]["violationInfo"][0]["policyType"] == "LIST_CONSTRAINT" and enf[0]["protoPayload"]["metadata"]["violationInfo"][0]["checkedValue"] == "eu", ents[:1])
check("enforced violation: SCC finding ORG_POLICY_VIOLATION", bool(findings(P, "ORG_POLICY_VIOLATION")))
ents = logs("cloudaudit.googleapis.com/policy", CU)
cust_e = [x for x in ents if x["protoPayload"]["metadata"]["violationInfo"][0]["policyType"] == "CUSTOM_CONSTRAINT"]
check("custom constraint violation is logged with policyType CUSTOM_CONSTRAINT and the resource payload", bool(cust_e) and cust_e[0]["protoPayload"]["metadata"]["resourceType"] == "storage.googleapis.com/Bucket"
      and cust_e[0]["protoPayload"]["metadata"]["payload"]["name"] == "projects/_/buckets/random-bucket", cust_e[:1])
st, d = call("POST", f"/v2/projects/{DR}/policies/constraints/storage.uniformBucketLevelAccess:check", {})
check("the :check dry-run report sees conditional + dry-run specs", st == 200 and d["dryRunWouldBlock"] is True and d["wouldBlock"] is False, d)

st, d = call("POST", f"/v2/projects/{P}/policies:evaluateRequest", {"method": "POST", "path": "/storage/v1/b", "body": {"name": "x", "location": "EU"}})
check("evaluateRequest extension: reports the violated constraints without sending the request", st == 200 and d["decision"] == "DENY" and {v["constraint"] for v in d["violations"]} >= {"constraints/gcp.resourceLocations"}, d)
st, d = call("POST", f"/v2/projects/{DR}/policies:evaluateRequest", {"method": "POST", "path": "/storage/v1/b", "body": {"name": "x"}})
check("evaluateRequest extension: dry-run violations are listed separately and do not deny", d["decision"] == "ALLOW" and d["dryRunViolations"], d)
print("\nPASS=%d FAIL=%d (org policy part)" % (PASS, FAIL))

# ═══ Cloud KMS asymmetric signing (EC_SIGN_P256_SHA256) ═══════════════════════════════
B = "w3-ba"
KR = f"projects/{B}/locations/us-central1/keyRings/attest"
check("kms: key ring", call("POST", f"/v1/projects/{B}/locations/us-central1/keyRings", {}, query={"keyRingId": "attest"})[0] == 200)
st, d = call("POST", f"/v1/{KR}/cryptoKeys", {"purpose": "ASYMMETRIC_SIGN", "versionTemplate": {"algorithm": "EC_SIGN_P256_SHA256"}}, query={"cryptoKeyId": "signer"})
check("kms: ASYMMETRIC_SIGN key with EC_SIGN_P256_SHA256 is created", st == 200 and d["purpose"] == "ASYMMETRIC_SIGN", d)
KV = f"{KR}/cryptoKeys/signer/cryptoKeyVersions/1"
st, pk = call("GET", f"/v1/{KV}:getPublicKey")
check("kms: getPublicKey returns an EC P-256 PEM", st == 200 and pk["algorithm"] == "EC_SIGN_P256_SHA256" and pk["pem"].startswith("-----BEGIN PUBLIC KEY-----"), pk)
msg = b"hello vyomi"
dg = hashlib.sha256(msg).digest()
st, sg = call("POST", f"/v1/{KV}:asymmetricSign", {"digest": {"sha256": base64.b64encode(dg).decode()}})
check("kms: asymmetricSign signature verifies against the public key (pure-Python ECDSA)", st == 200 and ba.ecdsa_verify(ba.pem_to_point(pk["pem"]), msg, base64.b64decode(sg["signature"])), sg)
check("kms: asymmetricSign refuses a digest of the wrong length", call("POST", f"/v1/{KV}:asymmetricSign", {"digest": {"sha256": "AAAA"}})[0] == 400)
try:
    import subprocess, tempfile
    d_ = tempfile.mkdtemp()
    open(d_ + "/pub.pem", "w").write(pk["pem"])
    open(d_ + "/m", "wb").write(msg)
    open(d_ + "/s", "wb").write(base64.b64decode(sg["signature"]))
    r = subprocess.run(["openssl", "dgst", "-sha256", "-verify", d_ + "/pub.pem", "-signature", d_ + "/s", d_ + "/m"], capture_output=True)
    check("kms: OpenSSL verifies the KMS signature", r.returncode == 0, r.stdout + r.stderr)
except FileNotFoundError:
    print("[SKIP] openssl")
st, d = call("POST", f"/v1/{KR}/cryptoKeys/signer:encrypt", {"plaintext": "AA=="})
check("kms: encrypt on an ASYMMETRIC_SIGN key is refused", st == 400, d)

# ═══ Binary Authorization: attestor with a KMS key, signAndCreate ═════════════════════════
IMG = f"us-docker.pkg.dev/{B}/app/web"
DIG = "sha256:" + "ab" * 32
IMGD = f"{IMG}@{DIG}"
call("POST", f"/v1/projects/{B}/attestors", {"userOwnedGrafeasNote": {"noteReference": f"projects/{B}/notes/prod", "publicKeys": [{"id": "//cloudkms.googleapis.com/v1/" + KV, "pkixPublicKey": {"signatureAlgorithm": "EC_SIGN_P256_SHA256"}}]}}, query={"attestorId": "prod"})
st, at = call("GET", f"/v1/projects/{B}/attestors/prod")
check("attestor: KMS-backed key (no PEM given) is resolved through the KMS core", st == 200 and at["userOwnedGrafeasNote"]["publicKeys"][0]["pkixPublicKey"]["publicKeyPem"] == pk["pem"], at)
check("attestor: unknown KMS key version is rejected", call("POST", f"/v1/projects/{B}/attestors", {"userOwnedGrafeasNote": {"noteReference": f"projects/{B}/notes/x", "publicKeys": [{"id": "//cloudkms.googleapis.com/v1/" + KR + "/cryptoKeys/none/cryptoKeyVersions/1", "pkixPublicKey": {"signatureAlgorithm": "EC_SIGN_P256_SHA256"}}]}}, query={"attestorId": "bad"})[0] == 400)
st, d = call("POST", f"/v1/projects/{B}/policy:evaluate", {"image": IMGD})   # default ALWAYS_ALLOW
check("policy: default project policy allows (decision field present)", st == 200 and d["decision"] == "ALLOW", d)
call("PUT", f"/v1/projects/{B}/policy", {"globalPolicyEvaluationMode": "ENABLE", "admissionWhitelistPatterns": [{"namePattern": "gcr.io/exempt/*"}],
                                       "defaultAdmissionRule": {"evaluationMode": "REQUIRE_ATTESTATION", "enforcementMode": "ENFORCED_BLOCK_AND_AUDIT_LOG", "requireAttestationsBy": [f"projects/{B}/attestors/prod"]},
                                       "kubernetesNamespaceAdmissionRules": {"sandbox": {"evaluationMode": "ALWAYS_ALLOW", "enforcementMode": "ENFORCED_BLOCK_AND_AUDIT_LOG"},
                                                                              "dry": {"evaluationMode": "ALWAYS_DENY", "enforcementMode": "DRYRUN_AUDIT_LOG_ONLY"}},
                                       "kubernetesServiceAccountAdmissionRules": {"sandbox:locked": {"evaluationMode": "ALWAYS_DENY", "enforcementMode": "ENFORCED_BLOCK_AND_AUDIT_LOG"}}})
st, d = call("POST", f"/v1/projects/{B}/platforms/gke:admissionEvaluate", {"images": [IMGD], "namespace": "prod"})
check("admissionEvaluate: an unattested image is denied in namespace prod", st == 200 and not d["allowed"] and d["decisions"][0]["decision"] == "DENY", d)
st, d = call("POST", f"/v1/projects/{B}/platforms/gke:admissionEvaluate", {"images": [IMGD], "namespace": "sandbox"})
check("admissionEvaluate: namespace rule overrides the default rule", d["allowed"] and d["decisions"][0]["ruleSource"] == "kubernetesNamespaceAdmissionRules", d)
st, d = call("POST", f"/v1/projects/{B}/platforms/gke:admissionEvaluate", {"images": [IMGD], "namespace": "sandbox", "serviceAccount": "locked"})
check("admissionEvaluate: service-account rule beats the namespace rule", not d["allowed"] and d["decisions"][0]["ruleSource"] == "kubernetesServiceAccountAdmissionRules", d)
st, d = call("POST", f"/v1/projects/{B}/platforms/gke:admissionEvaluate", {"images": [IMGD], "namespace": "dry"})
check("admissionEvaluate: DRYRUN_AUDIT_LOG_ONLY allows but reports DRYRUN_DENY", d["allowed"] and d["decisions"][0]["decision"] == "DRYRUN_DENY", d)
st, d = call("POST", f"/v1/projects/{B}/platforms/gke:admissionEvaluate", {"images": ["gcr.io/exempt/tool:1"], "namespace": "prod"})
check("admissionEvaluate: an allowlisted (exempt) image passes", d["allowed"] and d["decisions"][0].get("exempt"), d)
st, d = call("POST", f"/v1/projects/{B}/platforms/gke:admissionEvaluate", {"images": [IMGD], "namespace": "prod", "annotations": {ba.BREAKGLASS_POD: "true"}})
check("admissionEvaluate: breakglass pod annotation bypasses the policy", d["allowed"] and d["decisions"][0]["decision"] == "BREAKGLASS", d)
st, occ = call("POST", f"/v1/projects/{B}/attestations:signAndCreate", {"attestor": f"projects/{B}/attestors/prod", "artifactUrl": IMGD, "keyVersion": KV})
check("signAndCreate: KMS signs the container payload and an ATTESTATION occurrence is stored", st == 200 and occ["kind"] == "ATTESTATION", occ)
st, d = call("POST", f"/v1/projects/{B}/platforms/gke:admissionEvaluate", {"images": [IMGD], "namespace": "prod"})
check("admissionEvaluate: ...the KMS-signed attestation now admits the image", d["allowed"] and d["decisions"][0]["decision"] == "ALLOW", d)
call("PATCH", f"/v1/{KV}", {"state": "DISABLED"})
st, d = call("POST", f"/v1/projects/{B}/platforms/gke:admissionEvaluate", {"images": [IMGD], "namespace": "prod"})
check("admission: disabling the KMS key version invalidates its attestations", not d["allowed"], d)
call("PATCH", f"/v1/{KV}", {"state": "ENABLED"})
check("admission: re-enabling the key version restores them", call("POST", f"/v1/projects/{B}/platforms/gke:admissionEvaluate", {"images": [IMGD], "namespace": "prod"})[1]["allowed"])

# ═══ GKE: real pod admission path + audit logs ═══════════════════════════════════════════
GL = "us-central1-a"
CL = f"/v1/projects/{B}/locations/{GL}/clusters"
st, d = call("POST", CL, {"cluster": {"name": "gate", "binaryAuthorization": {"evaluationMode": "PROJECT_SINGLETON_POLICY_ENFORCE"}}})
check("gke: cluster with binaryAuthorization.evaluationMode is created and the field is kept", st == 200, d)
st, d = call("GET", CL + "/gate")
check("gke: binaryAuthorization is stored on the cluster", d.get("binaryAuthorization", {}).get("evaluationMode") == "PROJECT_SINGLETON_POLICY_ENFORCE", d)
check("gke: an invalid evaluationMode is rejected", call("POST", CL, {"cluster": {"name": "bad", "binaryAuthorization": {"evaluationMode": "NOPE"}}})[0] == 400)
K8S = CL + "/gate/k8s"
call("POST", K8S + "/api/v1/namespaces", {"metadata": {"name": "prod"}})
call("POST", K8S + "/api/v1/namespaces", {"metadata": {"name": "sandbox"}})
OTHER = f"{IMG}@sha256:" + "cd" * 32
pod = lambda name, image, ann=None, ns="prod": {"metadata": {"name": name, "namespace": ns, "annotations": ann or {}}, "spec": {"containers": [{"name": "c", "image": image}]}}
st, d = call("POST", K8S + "/api/v1/namespaces/prod/pods", pod("p-bad", OTHER))
check("gke: a bare Pod with an unattested image is rejected (403, imagepolicywebhook)", st == 403 and "imagepolicywebhook.image-policy.k8s.io" in d.get("message", "") and "denied by" in d.get("message", ""), d)
st, d = call("POST", K8S + "/api/v1/namespaces/prod/pods", pod("p-ok", IMGD))
check("gke: a Pod whose image is attested (KMS signature) is admitted", st == 200, d)
st, d = call("POST", K8S + "/api/v1/namespaces/prod/pods", pod("p-bg", OTHER, {ba.BREAKGLASS_POD: "true"}))
check("gke: breakglass annotation admits an otherwise denied pod", st == 200, d)
dep = lambda name, image, ns="prod", ann=None: {"metadata": {"name": name}, "spec": {"replicas": 2, "selector": {"matchLabels": {"app": name}}, "template": {"metadata": {"labels": {"app": name}, "annotations": ann or {}}, "spec": {"containers": [{"name": "c", "image": image}]}}}}
st, d = call("POST", K8S + "/apis/apps/v1/namespaces/prod/deployments", dep("web-bad", OTHER))
cond = (d.get("status") or {}).get("conditions") or [{}]
check("gke: a Deployment is created but its pods are refused (ReplicaFailure, zero pods)", st == 200 and cond[0].get("type") == "ReplicaFailure" and d["status"]["readyReplicas"] == 0, d)
st, pods = call("GET", K8S + "/api/v1/namespaces/prod/pods")
check("gke: no pod exists for the refused Deployment", not [p for p in pods["items"] if p["metadata"]["name"].startswith("web-bad")], pods)
st, evs = call("GET", K8S + "/api/v1/namespaces/prod/events")
check("gke: a FailedCreate event carries the Binary Authorization denial", any(e["reason"] == "FailedCreate" and "denied" in e["message"] for e in evs.get("items", [])), evs)
st, d = call("POST", K8S + "/apis/apps/v1/namespaces/sandbox/deployments", dep("web-sb", OTHER, "sandbox"))
check("gke: the sandbox namespace rule (ALWAYS_ALLOW) lets the same image in", st == 200 and d["status"]["readyReplicas"] == 2, d)
st, d = call("POST", K8S + "/apis/apps/v1/namespaces/prod/deployments", dep("web-ok", IMGD))
check("gke: attested Deployment runs 2 replicas", st == 200 and d["status"]["readyReplicas"] == 2, d)
call("PUT", f"/v1/projects/{B}/policy", {"globalPolicyEvaluationMode": "ENABLE", "defaultAdmissionRule": {"evaluationMode": "ALWAYS_DENY", "enforcementMode": "DRYRUN_AUDIT_LOG_ONLY"}})
st, d = call("POST", K8S + "/api/v1/namespaces/prod/pods", pod("p-dry", OTHER))
check("gke: a dry-run policy admits the pod", st == 200, d)
a = logs("cloudaudit.googleapis.com/activity", B, 'protoPayload.serviceName="binaryauthorization.googleapis.com"')
decs = [e["protoPayload"]["metadata"]["decision"] for e in a]
check("audit: binaryauthorization.googleapis.com entries for DENY, DRYRUN_DENY and BREAKGLASS (activity log)", {"DENY", "DRYRUN_DENY", "BREAKGLASS"} <= set(decs), decs)
den = next(e for e in a if e["protoPayload"]["metadata"]["decision"] == "DENY")
check("audit: a DENY entry has ERROR severity, status 9, platform gke and the pod", den["severity"] == "ERROR" and den["protoPayload"]["status"]["code"] == 9 and den["protoPayload"]["metadata"]["platform"] == "gke" and den["protoPayload"]["metadata"]["pod"], den)
da = logs("cloudaudit.googleapis.com/data_access", B, 'protoPayload.serviceName="binaryauthorization.googleapis.com"')
check("audit: ALLOW decisions go to the data_access log", any(e["protoPayload"]["metadata"]["decision"] == "ALLOW" for e in da), len(da))
check("scc: BINARY_AUTHORIZATION_DENIED and _DRY_RUN_VIOLATION findings", bool(findings(B, "BINARY_AUTHORIZATION_DENIED")) and bool(findings(B, "BINARY_AUTHORIZATION_DRY_RUN_VIOLATION")))
st, dec = call("GET", f"/v1/projects/{B}/policy:decisions")
check("decisions endpoint lists GKE decisions", any(x.get("platform") == "gke" for x in dec["decisions"]), dec)

# ═══ Continuous validation ═══════════════════════════════════════════════════════════════
call("PUT", f"/v1/projects/{B}/policy", {"globalPolicyEvaluationMode": "ENABLE", "defaultAdmissionRule": {"evaluationMode": "ALWAYS_ALLOW", "enforcementMode": "ENFORCED_BLOCK_AND_AUDIT_LOG"}})
CVP = f"/v1/projects/{B}/platforms/gke/policies"
st, d = call("POST", CVP, {"gkePolicy": {"imageAllowlist": {"allowPattern": ["gcr.io/exempt/*"]}, "checkSets": [{"displayName": "trusted-registry", "checks": [{"displayName": "dir", "trustedDirectoryCheck": {"trustedDirPatterns": [f"{IMG}*"]}}]},
                                                            {"displayName": "sandbox-only", "scope": {"kubernetesNamespace": "sandbox"}, "checks": [{"displayName": "fresh", "imageFreshnessCheck": {"maxUploadAgeDays": 30}}]}]}}, query={"policyId": "cv"})
check("cv: GKE platform policy (gkePolicy checkSets) is created", st == 200 and "gkePolicy" in d, d)
check("cv: slsaCheck without rules is refused (rules are required)", call("POST", CVP, {"gkePolicy": {"checkSets": [{"checks": [{"slsaCheck": {}}]}]}}, query={"policyId": "slsa"})[0] == 400)
check("cv: a cluster policyBinding must be a gke platform policy", call("POST", CL, {"cluster": {"name": "badbind", "binaryAuthorization": {"evaluationMode": "POLICY_BINDINGS", "policyBindings": [{"name": "nope"}]}}})[0] == 400)
st, d = call("POST", CL, {"cluster": {"name": "cvc", "binaryAuthorization": {"evaluationMode": "POLICY_BINDINGS", "policyBindings": [{"name": f"projects/{B}/platforms/gke/policies/cv"}]}}})
check("cv: cluster with POLICY_BINDINGS created", st == 200, d)
CK = CL + "/cvc/k8s"
call("POST", CK + "/api/v1/namespaces", {"metadata": {"name": "apps"}})
st, d = call("POST", CK + "/apis/apps/v1/namespaces/apps/deployments", dep("evil", "docker.io/library/nginx:1.25", "apps"))
check("cv: POLICY_BINDINGS mode does not block admission (CV only)", st == 200 and d["status"]["readyReplicas"] == 2, d)
cvl = logs("binaryauthorization.googleapis.com/continuous_validation", B)
check("cv: a violating pod writes a continuous_validation log with podEvent.verdict VIOLATES_POLICY", bool(cvl) and cvl[0]["jsonPayload"]["podEvent"]["verdict"] == "VIOLATES_POLICY"
      and cvl[0]["jsonPayload"]["podEvent"]["images"][0]["checkResults"][0]["checkName"] == "dir", cvl[:1])
call("POST", CK + "/apis/apps/v1/namespaces/apps/deployments", dep("good", IMG + ":v1", "apps"))
st, run = call("POST", f"/v1/projects/{B}/continuousValidation:run", {})
byname = {r["pod"].rsplit("-", 1)[0]: r["verdict"] for r in run["results"]}
check("cv: :run re-evaluates running pods (evil violates, trusted-directory image conforms)", byname.get("evil") == "VIOLATES_POLICY" and byname.get("good") == "CONFORMANT", byname)
st, d = call("POST", CK + "/apis/apps/v1/namespaces/apps/deployments", dep("allow", "gcr.io/exempt/tool:1", "apps"))
st, run = call("POST", f"{CVP}/cv:runContinuousValidation", {})
check("cv: imageAllowlist exempts an image from every check set", all(r["verdict"] == "CONFORMANT" for r in run["results"] if r["pod"].startswith("allow")) and any(r["pod"].startswith("allow") for r in run["results"]), run)
check("cv: scoped check set (sandbox only) is skipped in other namespaces", all(not any(c["checkSetName"] == "sandbox-only" for im in r["images"] for c in im["checkResults"]) for r in run["results"]))
st, res = call("GET", f"/v1/projects/{B}/continuousValidation")
check("cv: GET continuousValidation lists the violations", st == 200 and any(r["verdict"] == "VIOLATES_POLICY" for r in res["results"]), res)
check("scc: BINARY_AUTHORIZATION_CV_VIOLATION finding", bool(findings(B, "BINARY_AUTHORIZATION_CV_VIOLATION")))
# vulnerability + freshness + attestation checks (unit level)
st, d = call("POST", CVP, {"gkePolicy": {"checkSets": [{"displayName": "att", "checks": [{"displayName": "sig", "simpleSigningAttestationCheck": {"containerAnalysisAttestationProjects": [B], "attestationAuthenticators": [{"displayName": "kms", "pkixPublicKeySet": {"pkixPublicKeys": [{"publicKeyPem": pk["pem"]}]}}]}}]}]}}, query={"policyId": "att"})
check("cv: simpleSigningAttestationCheck policy accepted", st == 200, d)
v = ba.validate_pod(R.gcp_run, B, f"projects/{B}/platforms/gke/policies/att", "apps", "default", [IMGD, OTHER], {"resolver": None, "kms": None})
check("cv: simpleSigningAttestationCheck verifies the KMS-made attestation (and rejects the unsigned image)", [i["result"] for i in v["images"]] == ["ALLOW", "DENY"], v)
fresh = ba.validate_pod(R.gcp_run, B, f"projects/{B}/platforms/gke/policies/cv", "sandbox", "default", [IMG + ":v1"], {"upload_time": lambda i: "2020-01-01T00:00:00Z"})
check("cv: imageFreshnessCheck fails for an old image", fresh["verdict"] == "VIOLATES_POLICY" and any(c["checkType"] == "imageFreshnessCheck" and c["verdict"] == "NON_CONFORMANT" for c in fresh["images"][0]["checkResults"]), fresh)
vulnp = ba._check_image(R.gcp_run.binauthz, "vulnerabilityCheck", {"maximumFixableSeverity": "MEDIUM", "maximumUnfixableSeverity": "HIGH", "allowedCves": ["CVE-2"]}, "x/y:1", "sha256:" + "ee" * 32,
                        {"vuln": lambda _p: [{"resourceUri": "https://x/y@sha256:" + "ee" * 32, "vulnerability": {"severity": "CRITICAL", "shortDescription": "CVE-1", "packageIssue": [{"fixAvailable": True}]}}]})
okv = ba._check_image(R.gcp_run.binauthz, "vulnerabilityCheck", {"maximumFixableSeverity": "MEDIUM", "allowedCves": ["CVE-1"]}, "x/y:1", "sha256:" + "ee" * 32,
                      {"vuln": lambda _p: [{"resourceUri": "https://x/y@sha256:" + "ee" * 32, "vulnerability": {"severity": "CRITICAL", "shortDescription": "CVE-1", "packageIssue": [{"fixAvailable": True}]}}]})
check("cv: vulnerabilityCheck blocks a fixable CRITICAL, an allowedCves entry passes", vulnp[0] is False and okv[0] is True, (vulnp, okv))

# ═══ Cloud Run: enforcement preserved + breakglass ═══════════════════════════════════════
call("PUT", f"/v1/projects/{B}/policy", {"globalPolicyEvaluationMode": "ENABLE", "defaultAdmissionRule": {"evaluationMode": "ALWAYS_DENY", "enforcementMode": "ENFORCED_BLOCK_AND_AUDIT_LOG"}})
rs = f"/v2/projects/{B}/locations/us-central1/services"
st, d = call("POST", rs, {"template": {"containers": [{"image": "docker.io/library/nginx:1"}]}, "binaryAuthorization": {"useDefault": True}}, query={"serviceId": "denied"})
check("run: Cloud Run revision create is still denied by ALWAYS_DENY", st == 400 and "Binary Authorization denied" in json.dumps(d), d)
st, d = call("POST", rs, {"template": {"containers": [{"image": "docker.io/library/nginx:1"}]}, "binaryAuthorization": {"useDefault": True, "breakglassJustification": "incident INC-1"}}, query={"serviceId": "bg1"})
check("run: breakglassJustification bypasses the policy", st == 200, d)
st, d = call("POST", rs, {"template": {"containers": [{"image": "docker.io/library/nginx:1"}]}, "annotations": {ba.BREAKGLASS_RUN: "hotfix"}, "binaryAuthorization": {"useDefault": True}}, query={"serviceId": "bg2"})
check("run: run.googleapis.com/binary-authorization-breakglass annotation bypasses the policy", st == 200, d)
a = logs("cloudaudit.googleapis.com/activity", B, 'protoPayload.serviceName="binaryauthorization.googleapis.com"')
check("audit: Cloud Run DENY and BREAKGLASS decisions are logged", {"DENY", "BREAKGLASS"} <= {e["protoPayload"].get("metadata", {}).get("decision") for e in a}, [e["protoPayload"].get("metadata", {}).get("decision") for e in a])
call("PUT", f"/v1/projects/{B}/policy", {"globalPolicyEvaluationMode": "ENABLE", "defaultAdmissionRule": {"evaluationMode": "ALWAYS_DENY", "enforcementMode": "DRYRUN_AUDIT_LOG_ONLY"}})
st, d = call("POST", rs, {"template": {"containers": [{"image": "docker.io/library/nginx:1"}]}, "binaryAuthorization": {"useDefault": True}}, query={"serviceId": "dryrun"})
check("run: dry-run policy admits and logs DRYRUN_DENY", st == 200 and any(e["protoPayload"].get("metadata", {}).get("decision") == "DRYRUN_DENY" and e["protoPayload"]["metadata"]["platform"] == "cloudRun" for e in logs("cloudaudit.googleapis.com/activity", B)), d)

print("\nPASS=%d FAIL=%d" % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
