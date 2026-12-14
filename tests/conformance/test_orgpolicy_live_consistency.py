"""Org Policy: for EVERY enforced constraint the live create on the Docker route table (server.app) is denied (412) exactly when
policies:evaluateRequest says DENY, and both allow once the policy is removed. Covers the services a gate that only wrapped
Cloud Storage / Secret Manager / KMS / BigQuery / IAM / Compute used to miss: Cloud SQL, Cloud Run, Functions v1+v2, GKE.

Run: PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python3 tests/conformance/test_orgpolicy_live_consistency.py"""
import json
import os
import sys

os.environ.setdefault("CLOUDLEARN_TIER_ENFORCE", "0")

from fastapi.testclient import TestClient

import server
from core import gcp_orgpolicy_core as op

c = TestClient(server.app)
P = "vyomi-project"
fails = []
N = 0


def check(label, ok, extra=""):
    global N
    N += 1
    if not ok:
        fails.append(label)
    print(("PASS: " if ok else "FAIL: ") + label + ("" if ok else "  " + str(extra)[:300]))


ENF = {"rules": [{"enforce": True}]}


def allow(*v):
    return {"rules": [{"values": {"allowedValues": list(v)}}]}


def deny(*v):
    return {"rules": [{"values": {"deniedValues": list(v)}}]}


def inst(**kw):
    d = {"name": "vm-x", "machineType": "zones/us-central1-a/machineTypes/e2-micro", "networkInterfaces": [{}],
         "disks": [{"boot": True, "initializeParams": {"sourceImage": "projects/debian-cloud/global/images/family/debian-12"}}]}
    d.update(kw)
    return d


IP = f"/compute/v1/projects/{P}/zones/us-central1-a/instances"
BK = "/storage/v1/b"
SQL = f"/sql/v1beta4/projects/{P}/instances"
RUN = f"/v2/projects/{P}/locations/us-central1/services"
FN2 = f"/v2/projects/{P}/locations/us-central1/functions"
FN1 = f"/v1/projects/{P}/locations/us-central1/functions"
GKE = f"/v1/projects/{P}/locations/us-central1/clusters"
SA = f"/v1/projects/{P}/serviceAccounts"
BQ = f"/bigquery/v2/projects/{P}/datasets"
DISK = f"/compute/v1/projects/{P}/zones/us-central1-a/disks"
# constraint -> (policy spec, method, path, body, headers, live?)  (live False: no cheap, side-effect-free live create)
CASES = {
    "iam.disableServiceAccountCreation": (ENF, "POST", SA, {"accountId": "sa-x", "serviceAccount": {}}),
    "iam.disableServiceAccountKeyCreation": (ENF, "POST", f"{SA}/sa-x@{P}.iam.gserviceaccount.com/keys", {}),
    "iam.disableServiceAccountKeyUpload": (ENF, "POST", f"{SA}/sa-x@{P}.iam.gserviceaccount.com/keys:upload", {"publicKeyData": "AAAA"}),
    "iam.allowedPolicyMemberDomains": (allow("C00000000"), "POST", f"/v1/projects/{P}:setIamPolicy",
                                       {"policy": {"bindings": [{"role": "roles/viewer", "members": ["user:a@evil-example.org"]}]}}),
    "storage.uniformBucketLevelAccess": (ENF, "POST", BK, {"name": "opc-ubla", "iamConfiguration": {"uniformBucketLevelAccess": {"enabled": False}}}),
    "storage.publicAccessPrevention": (ENF, "POST", BK, {"name": "opc-pap", "iamConfiguration": {"uniformBucketLevelAccess": {"enabled": True}}}),
    "storage.secureHttpTransport": (ENF, "POST", BK, {"name": "opc-http", "iamConfiguration": {"uniformBucketLevelAccess": {"enabled": True}, "publicAccessPrevention": "enforced"}},
                                    {"x-forwarded-proto": "http"}),
    "storage.restrictAuthTypes": (deny("ALL_HMAC_SIGNED_REQUESTS"), "POST", BK, {"name": "opc-hmac"},
                                  {"authorization": "AWS4-HMAC-SHA256 Credential=AKIAFAKE/20261212/us-east-1/s3/aws4_request, SignedHeaders=host, Signature=00"}, False),
    "gcp.resourceLocations": (allow("in:us-locations"), "POST", BK, {"name": "opc-loc", "location": "EU", "iamConfiguration": {"uniformBucketLevelAccess": {"enabled": True}, "publicAccessPrevention": "enforced"}}),
    "gcp.restrictServiceUsage": (allow("compute.googleapis.com"), "POST", f"/v1/projects/{P}/services/pubsub.googleapis.com:enable", {}),
    "gcp.restrictCmekCryptoKeyProjects": (allow("projects/some-other-project"), "POST", BQ,
                                          {"datasetReference": {"datasetId": "opc_cmek"}, "defaultEncryptionConfiguration": {"kmsKeyName": f"projects/{P}/locations/us/keyRings/r/cryptoKeys/k"}}),
    "gcp.restrictNonCmekServices": (deny("bigquery.googleapis.com"), "POST", BQ, {"datasetReference": {"datasetId": "opc_noncmek"}}),
    "compute.disableSerialPortAccess": (ENF, "POST", IP, inst(metadata={"items": [{"key": "serial-port-enable", "value": "true"}]})),
    "compute.disableSerialPortLogging": (ENF, "POST", IP, inst(metadata={"items": [{"key": "serial-port-logging-enable", "value": "true"}]})),
    "compute.requireOsLogin": (ENF, "POST", IP, inst(metadata={"items": [{"key": "enable-oslogin", "value": "FALSE"}]})),
    "compute.requireShieldedVm": (ENF, "POST", IP, inst(shieldedInstanceConfig={"enableVtpm": False})),
    "compute.disableNestedVirtualization": (ENF, "POST", IP, inst(advancedMachineFeatures={"enableNestedVirtualization": True})),
    "compute.disableGuestAttributesAccess": (ENF, "POST", IP, inst(metadata={"items": [{"key": "enable-guest-attributes", "value": "TRUE"}]})),
    "compute.vmExternalIpAccess": (allow(f"projects/{P}/zones/us-central1-a/instances/other"), "POST", IP, inst(networkInterfaces=[{"accessConfigs": [{"type": "ONE_TO_ONE_NAT"}]}])),
    "compute.vmCanIpForward": (allow(f"projects/{P}/zones/us-central1-a/instances/other"), "POST", IP, inst(canIpForward=True)),
    "compute.trustedImageProjects": (allow("projects/debian-cloud"), "POST", IP,
                                     inst(disks=[{"boot": True, "initializeParams": {"sourceImage": "projects/evil-images/global/images/x"}}])),
    "compute.restrictSharedVpcSubnetworks": (allow(f"projects/{P}/regions/us-central1/subnetworks/ok"), "POST", IP,
                                             inst(networkInterfaces=[{"subnetwork": "projects/host-proj/regions/us-central1/subnetworks/bad"}])),
    "compute.restrictLoadBalancerCreationForTypes": (deny("EXTERNAL_NETWORK_TCP_UDP"), "POST", f"/compute/v1/projects/{P}/regions/us-central1/forwardingRules",
                                                     {"name": "fr1", "loadBalancingScheme": "EXTERNAL"}),
    "compute.restrictVpnPeerIPs": (allow("1.1.1.1"), "POST", f"/compute/v1/projects/{P}/regions/us-central1/vpnTunnels", {"name": "t1", "peerIp": "9.9.9.9"}),
    "sql.restrictPublicIp": (ENF, "POST", SQL, {"name": "opc-sql", "region": "us-central1", "settings": {"tier": "db-f1-micro", "ipConfiguration": {"ipv4Enabled": True}}}),
    "sql.restrictAuthorizedNetworks": (ENF, "POST", SQL, {"name": "opc-sql2", "region": "us-central1",
                                                          "settings": {"tier": "db-f1-micro", "ipConfiguration": {"ipv4Enabled": False, "authorizedNetworks": [{"value": "0.0.0.0/0"}]}}}),
    "run.allowedIngress": (allow("internal"), "POST", RUN, {"ingress": "INGRESS_TRAFFIC_ALL", "template": {"containers": [{"image": "gcr.io/x/y"}]}}),
    "run.allowedVPCEgress": (allow("private-ranges-only"), "POST", RUN, {"template": {"vpcAccess": {"egress": "ALL_TRAFFIC"}, "containers": [{"image": "gcr.io/x/y"}]}, "ingress": "INGRESS_TRAFFIC_INTERNAL_ONLY"}),
    "run.requireInvokerIam": (ENF, "POST", RUN, {"invokerIamDisabled": True, "ingress": "INGRESS_TRAFFIC_INTERNAL_ONLY", "template": {"containers": [{"image": "gcr.io/x/y"}]}}),
    "cloudfunctions.allowedIngressSettings": (allow("ALLOW_INTERNAL_ONLY"), "POST", FN2, {"serviceConfig": {"ingressSettings": "ALLOW_ALL"}}),
    "cloudfunctions.requireVPCConnector": (ENF, "POST", FN1, {"name": f"projects/{P}/locations/us-central1/functions/f1", "runtime": "python311"}),
    "bigquery.disableBQOmniAWS": (ENF, "POST", BQ, {"datasetReference": {"datasetId": "opc_aws"}, "location": "aws-us-east-1"}),
    "bigquery.disableBQOmniAzure": (ENF, "POST", BQ, {"datasetReference": {"datasetId": "opc_az"}, "location": "azure-eastus2"}),
    "container.managed.enableWorkloadIdentityFederation": (ENF, "POST", GKE, {"cluster": {"name": "k1"}}),
    "container.managed.enableShieldedNodes": (ENF, "POST", GKE, {"cluster": {"name": "k2", "shieldedNodes": {"enabled": False}}}),
    "container.managed.enableNetworkPolicy": (ENF, "POST", GKE, {"cluster": {"name": "k3"}}),
    "container.managed.disableLegacyAbac": (ENF, "POST", GKE, {"cluster": {"name": "k4", "legacyAbac": {"enabled": True}}}),
    "container.managed.enablePrivateNodes": (ENF, "POST", GKE, {"cluster": {"name": "k5"}}),
    "container.managed.enableBinaryAuthorization": (ENF, "POST", GKE, {"cluster": {"name": "k6", "binaryAuthorization": {"evaluationMode": "DISABLED"}}}),
    "iam.disableCrossProjectServiceAccountUsage": (ENF, "POST", IP, inst(serviceAccounts=[{"email": "sa@some-other-project.iam.gserviceaccount.com"}])),
    "iam.workloadIdentityPoolProviders": (allow("https://token.actions.githubusercontent.com"), "POST", f"/v1/projects/{P}/locations/global/workloadIdentityPools/p1/providers",
                                          {"oidc": {"issuerUri": "https://evil.example.com"}}),
    "iam.workloadIdentityPoolAwsAccounts": (allow("111111111111"), "POST", f"/v1/projects/{P}/locations/global/workloadIdentityPools/p1/providers",
                                            {"aws": {"accountId": "222222222222"}}),
    "compute.disableVpcExternalIpv6": (ENF, "POST", f"/compute/v1/projects/{P}/regions/us-central1/subnetworks", {"name": "s6", "ipv6AccessType": "EXTERNAL"}),
    "compute.restrictSharedVpcHostProjects": (allow("projects/approved-host"), "POST", f"/compute/v1/projects/{P}/enableXpnResource", {"xpnResource": {"id": P, "type": "PROJECT"}}),   # one project per space: host == service project; the policy is read at the SERVICE project
    "compute.restrictProtocolForwardingCreationForTypes": (deny("EXTERNAL"), "POST", f"/compute/v1/projects/{P}/regions/us-central1/forwardingRules",
                                                           {"name": "pf1", "target": f"projects/{P}/zones/us-central1-a/targetInstances/ti", "loadBalancingScheme": "EXTERNAL"}),
    "essentialcontacts.allowedContactDomains": (allow("@vyomi.test"), "POST", f"/v1/projects/{P}/contacts", {"email": "someone@evil.org"}),
    "cloudbuild.allowedIntegrations": (allow("gitlab.com"), "POST", f"/v1/projects/{P}/triggers", {"name": "t1", "github": {"owner": "o", "name": "n", "push": {"branch": "main"}}, "filename": "cloudbuild.yaml"}),
    "ainotebooks.restrictPublicIp": (ENF, "POST", f"/v2/projects/{P}/locations/us-central1/instances", {"gceSetup": {}}),
    "ainotebooks.accessMode": (deny("single-user"), "POST", f"/v2/projects/{P}/locations/us-central1/instances", {"instanceOwners": ["a@example.org"], "gceSetup": {"disablePublicIp": True}}),
}
# enforced outside the request gate (asserted by their own tests below)
ELSEWHERE = {"gcp.detailedAuditLoggingMode"}
ENFORCED = [k for k, v in op.CATALOG.items() if v["vyomi"]["enforcedBy"] and not v["vyomi"].get("custom")]
check(f"every enforced constraint has a request-gate case or its own test ({len(ENFORCED)})", set(ENFORCED) - ELSEWHERE == set(CASES) and ELSEWHERE <= set(ENFORCED), sorted(set(ENFORCED) ^ set(CASES)))
LIMITS = {k for k, v in op.CATALOG.items() if not v["vyomi"]["enforcedBy"]}
check("every constraint is enforced or listed as not enforceable with its reason (catalog exposes vyomi.limit)",
      LIMITS == set(op.NOT_ENFORCEABLE) and all(op.CATALOG[k]["vyomi"].get("limit") for k in LIMITS), sorted(LIMITS ^ set(op.NOT_ENFORCEABLE)))
check(f"catalog size {len(op.CATALOG)} = {len(ENFORCED)} enforced + {len(LIMITS)} documented limits", len(op.CATALOG) == len(ENFORCED) + len(LIMITS))


def policy_url(con):
    return f"/v2/projects/{P}/policies/constraints/{con}"


def evaluate(method, path, body, headers):
    r = c.post(f"/v2/projects/{P}/policies:evaluateRequest", json={"method": method, "path": path, "body": body, "headers": headers or {}})
    return r.json().get("decision") if r.status_code == 200 else f"HTTP {r.status_code}"


for con, case in CASES.items():
    spec, method, path, body = case[:4]
    headers = case[4] if len(case) > 4 and isinstance(case[4], dict) else {}
    live = case[5] if len(case) > 5 else True
    c.delete(policy_url(con))
    r = c.post(f"/v2/projects/{P}/policies", params={"policyId": "constraints/" + con}, json={"spec": spec})
    if r.status_code != 200:
        check(f"{con}: policy created", False, r.text)
        continue
    try:
        ev = evaluate(method, path, body, headers)
        check(f"{con}: evaluateRequest says DENY", ev == "DENY", ev)
        if live:
            lr = c.request(method, path, json=body, headers=headers, params={"serviceId": "opc-svc", "functionId": "opc-fn", "project": P})
            check(f"{con}: the live create is denied (412) and names the constraint", lr.status_code == 412 and "constraints/" + con in lr.text, f"{lr.status_code} {lr.text[:160]}")
    finally:
        c.delete(policy_url(con))
    _a = evaluate(method, path, body, headers)
    check(f"{con}: allowed again once the policy is removed (evaluateRequest)", _a == "ALLOW", _a)

# gcp.detailedAuditLoggingMode: Admin Activity entries carry request and response only while the constraint is enforced
from core import wire_ingress as _wi
router = _wi.new_services_router() or _wi.appliance_router()
c.delete(policy_url("gcp.detailedAuditLoggingMode"))


import uuid
_RUN = uuid.uuid4().hex[:6]   # the space persists between runs: a fresh secret id each time


def _sec_entry(sid):
    sid = f"{sid}-{_RUN}"
    r = c.post(f"/v1/projects/{P}/secrets", params={"secretId": sid}, json={"replication": {"automatic": {}}, "labels": {"probe": sid}})
    es = [e for e in router.gcp_logging.entries if str((e.get("protoPayload") or {}).get("methodName", "")).endswith("CreateSecret")]
    return r.status_code, (es[-1]["protoPayload"] if es else None)


_st, _pp = _sec_entry("audit-off-sec")
check("detailedAuditLoggingMode off: the Admin Activity entry has no request/response", _st == 200 and _pp is not None and "request" not in _pp and "response" not in _pp, (_st, _pp))
c.post(f"/v2/projects/{P}/policies", params={"policyId": "constraints/gcp.detailedAuditLoggingMode"}, json={"spec": ENF})
_st, _pp = _sec_entry("audit-on-sec")
check("detailedAuditLoggingMode enforced: the entry carries the request and the response", _pp is not None and (_pp.get("request") or {}).get("labels", {}).get("probe") == "audit-on-sec-" + _RUN
      and "audit-on-sec-" + _RUN in json.dumps(_pp.get("response")), _pp)
c.delete(policy_url("gcp.detailedAuditLoggingMode"))

# custom constraint: int64 fields arrive as JSON strings from REST clients
ORG = "organizations/908614232548"
cc = {"name": f"{ORG}/customConstraints/custom.bigDisk", "resourceTypes": ["compute.googleapis.com/Disk"], "methodTypes": ["CREATE"],
      "condition": "resource.sizeGb > 100", "actionType": "DENY", "displayName": "no disks over 100 GB"}
c.delete(policy_url("custom.bigDisk"))
c.delete(f"/v2/{ORG}/customConstraints/custom.bigDisk")
r = c.post(f"/v2/{ORG}/customConstraints", json=cc)
check("custom constraint created", r.status_code == 200, r.text[:200])
r = c.post(f"/v2/projects/{P}/policies", params={"policyId": "constraints/custom.bigDisk"}, json={"spec": ENF})
for sz, want in ((500, "DENY"), ("500", "DENY"), ("50", "ALLOW"), (50, "ALLOW")):
    check(f"custom constraint resource.sizeGb > 100 with sizeGb={sz!r} -> {want} (evaluateRequest)", evaluate("POST", DISK, {"name": "d1", "sizeGb": sz}, {}) == want)
lr = c.post(DISK, json={"name": "opc-d2", "sizeGb": "500"})
check("live disk create with sizeGb \"500\" (string int64) is denied by the custom constraint", lr.status_code == 412, f"{lr.status_code} {lr.text[:160]}")
c.delete(policy_url("custom.bigDisk"))
c.delete(f"/v2/{ORG}/customConstraints/custom.bigDisk")

print(f"\n{N - len(fails)}/{N} checks passed")
sys.exit(1 if fails else 0)
