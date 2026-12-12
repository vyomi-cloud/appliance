"""The Docker (offline appliance) ROUTING layer reaches the security-wave engines: not the S3 catch-all, not a generic store.

Drives the REAL app (server.app: routes/*.py + providers/azure_services.py + core/wire_ingress.py) with a FastAPI TestClient, the path the
Docker container serves; the engines themselves are covered by their own suites (test_gcp_security_*, test_azure_security_*, ...).
  AWS   macie2 / detective / auditmanager / signer / securitylake / security-ir / inspector2 / fms are told apart from S3 buckets by SigV4 scope
        (routes/aws_s3._ROUTER_REST_SERVICES); Macie2's /findings shares its path with Security Hub's.
  GCP   /compute/v1 securityPolicies, backendServices, setSecurityPolicy reach gcp_security_core / the router's gap-filler; /_gclb and /_privateca
        are not bucket names; Org Policy v2 evaluateRequest and Binary Authorization admission answer.
  Azure Sentinel (SecurityInsights under a workspace) is core/azure_sentinel_core's (KQL validation, kind/etag/lastModifiedUtc, NRT fire-on-event),
        not the generic extension store; public-IP DDoS validation, policy denyAction(delete), Managed HSM + Purview ARM and data planes.
Run: PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python3 tests/conformance/test_security_docker_routing.py"""
import json
import os
import sys
import uuid

os.environ.setdefault("CLOUDLEARN_TIER_ENFORCE", "0")   # the Docker image runs unthrottled; the free-tier rate limit would 429 this burst

from fastapi.testclient import TestClient

import server
from routes import aws_s3

c = TestClient(server.app)
fails = []
N = 0


def check(label, ok, extra=""):
    global N
    N += 1
    if not ok:
        fails.append(label)
    print(("PASS: " if ok else "FAIL: ") + label + ("" if ok else "  " + str(extra)[:400]))


def sigv4(service):
    return {"authorization": f"AWS4-HMAC-SHA256 Credential=AKIAFAKE/20261212/us-east-1/{service}/aws4_request, SignedHeaders=host, Signature=00"}


def not_s3(r):
    """The S3 catch-all answers XML errors (NoSuchBucket / MethodNotAllowed); a router service answers JSON."""
    return not r.text.lstrip().startswith("<?xml") and r.status_code != 405 and "NoSuchBucket" not in r.text


# ── AWS: the route table + real signed requests ──────────────────────────────────────────────────
for svc in ("macie2", "detective", "auditmanager", "signer", "securitylake", "security-ir", "fms", "inspector2"):
    check(f"_ROUTER_REST_SERVICES lists {svc}", svc in aws_s3._ROUTER_REST_SERVICES)
from core import aws_wire_router as _awr  # noqa: E402
for svc in aws_s3._ROUTER_REST_SERVICES:   # every entry is a signing name the router really serves (no typo goes unnoticed)
    check(f"router knows the SigV4 name {svc}", svc in _awr._SIGNING, svc)

for label, svc, method, path, body in (
        ("macie2 GetMacieSession", "macie2", "GET", "/macie", None),
        ("macie2 ListFindings", "macie2", "POST", "/findings", {}),
        ("macie2 ListCustomDataIdentifiers", "macie2", "POST", "/custom-data-identifiers/list", {}),
        ("detective ListGraphs", "detective", "POST", "/graphs/list", {}),
        ("auditmanager GetAccountStatus", "auditmanager", "GET", "/account/status", None),
        ("signer ListSigningProfiles", "signer", "GET", "/signing-profiles", None),
        ("securitylake ListDataLakes", "securitylake", "GET", "/v1/datalakes", None),
        ("security-ir ListCases", "security-ir", "POST", "/v1/list-cases", {}),
        ("inspector2 ListFindings", "inspector2", "POST", "/findings/list", {}),
        ("fms rpc-v2-cbor path", "fms", "POST", "/service/AWSFMS_20180101/operation/ListPolicies", None)):
    r = c.request(method, path, headers=sigv4(svc), json=body)
    check(f"{label} reaches its engine, not an S3 bucket ({r.status_code})", not_s3(r), r.text[:200])

c.post("/macie", headers=sigv4("macie2"), json={})                      # EnableMacie
r = c.post("/findings", headers=sigv4("macie2"), json={})
check("macie2 /findings (SigV4 scope macie2) is Macie's ListFindings, not Security Hub's", r.status_code == 200 and "findingIds" in r.json(), r.text)
r = c.post("/findings", headers=sigv4("securityhub"), json={})
check("securityhub /findings still goes to Security Hub", not_s3(r) and "findingIds" not in r.text and "Security Hub" in r.text, r.text)
r = c.post("/", headers={**sigv4("fms"), "x-amz-target": "AWSFMS_20180101.ListPolicies", "content-type": "application/x-amz-json-1.1"}, content=b"{}")
check("fms JSON 1.1 on POST / reaches Firewall Manager", not_s3(r) and "InvalidOperationException" in r.text or r.status_code == 200, r.text)

# ── GCP ──────────────────────────────────────────────────────────────────────────────────────────
P = "vyomi-project"
run = uuid.uuid4().hex[:6]
pol, be = f"armor-{run}", f"be-{run}"
r = c.post(f"/compute/v1/projects/{P}/global/securityPolicies", json={"name": pol})
check("compute securityPolicies.insert (Docker /compute/v1 -> gcp_security_core)", r.status_code == 200, r.text)
r = c.post(f"/compute/v1/projects/{P}/global/securityPolicies/{pol}/addRule", json={"priority": 100, "action": "deny(403)",
           "match": {"versionedExpr": "SRC_IPS_V1", "config": {"srcIpRanges": ["203.0.113.0/24"]}}})
check("securityPolicies.addRule", r.status_code == 200, r.text)
r = c.get(f"/compute/v1/projects/{P}/global/securityPolicies/{pol}")
check("securityPolicies.get lists the rule", r.status_code == 200 and 100 in [x["priority"] for x in r.json().get("rules", [])], r.text)
r = c.post(f"/compute/v1/projects/{P}/global/securityPolicies/{pol}/evaluate", json={"request": {"ip": "203.0.113.9", "path": "/"}})
check("securityPolicies evaluate -> DENY", r.status_code == 200 and r.json().get("decision") == "DENY", r.text)
r = c.post(f"/compute/v1/projects/{P}/global/backendServices", json={"name": be, "protocol": "HTTP"})
check("compute backendServices.insert (router gap-filler on the compute path)", r.status_code == 200, r.text)
r = c.post(f"/compute/v1/projects/{P}/global/backendServices/{be}/setSecurityPolicy", json={"securityPolicy": f"projects/{P}/global/securityPolicies/{pol}"})
check("backendServices.setSecurityPolicy", r.status_code == 200, r.text)
r = c.get(f"/compute/v1/projects/{P}/global/backendServices/{be}")
check("backendServices.get shows the attached policy", r.status_code == 200 and pol in json.dumps(r.json()), r.text)
r = c.get(f"/_gclb/{P}/{be}/", headers={"x-vyomi-source-ip": "203.0.113.9"})
check("/_gclb front door: Armor denies the blocked range (403, not NoSuchBucket)", r.status_code == 403 and "x-vyomi-lb-trace" in r.headers, r.text[:200])
r = c.get(f"/_gclb/{P}/{be}/", headers={"x-vyomi-source-ip": "8.8.8.8"})
check("/_gclb front door: another client is allowed", r.status_code == 200 and "NoSuchBucket" not in r.text, r.text[:200])
r = c.get("/_privateca/p/l/ca/ca.crt")
check("/_privateca file path is Private CA's (JSON 404, not an S3 bucket)", r.status_code == 404 and "NoSuchBucket" not in r.text and "No published" in r.text, r.text)
# the compute engine itself is untouched
r = c.get(f"/compute/v1/projects/{P}/zones/us-central1-a/instances")
check("compute instances.list unchanged", r.status_code == 200 and r.json().get("kind") == "compute#instanceList", r.text[:200])
r = c.get(f"/compute/v1/projects/{P}/global/networks")
check("compute networks.list unchanged", r.status_code == 200, r.text[:200])
r = c.get(f"/compute/v1/projects/{P}/zones/us-central1-a/instances/nope-{run}")
check("a real compute 404 stays the compute engine's 404", r.status_code == 404 and "NoSuchBucket" not in r.text, r.text[:200])
r = c.post(f"/v2/projects/{P}/policies:evaluateRequest", json={"method": "POST", "path": "/storage/v1/b", "body": {"name": "x"}})
check("Org Policy v2 policies:evaluateRequest answers", r.status_code == 200 and "decision" in r.json(), r.text[:200])
r = c.post(f"/v1/projects/{P}/policy:evaluate", json={"image": "gcr.io/x/y@sha256:" + "a" * 64})
check("Binary Authorization policy:evaluate answers", r.status_code == 200, r.text[:200])
r = c.get(f"/v1/projects/{P}/attestors")
check("Binary Authorization attestors list", r.status_code == 200, r.text[:200])

# First-segment audit (final smoke fix): every REST family the security services use must reach its engine, never the S3 catch-all
# (routes/aws_s3._serve reads an unknown first path segment as a bucket -> XML NoSuchBucket / 405).
GP = "vyomi-project"
for label, method, path in (
        ("BigQuery datasets (/bigquery/v2)", "GET", f"/bigquery/v2/projects/{GP}/datasets"),
        ("BigQuery jobs (/bigquery/v2)", "GET", f"/bigquery/v2/projects/{GP}/jobs"),
        ("BigQuery upload (/upload/bigquery/v2)", "POST", f"/upload/bigquery/v2/projects/{GP}/jobs"),
        ("Access Context Manager (/v1/accessPolicies)", "GET", "/v1/accessPolicies?parent=organizations/908614232548"),
        ("Org Policy v2 (/v2/projects/.../policies)", "GET", f"/v2/projects/{GP}/policies"),
        ("Cloud Run v2 services", "GET", f"/v2/projects/{GP}/locations/us-central1/services"),
        ("Cloud SQL (/sql/v1beta4)", "GET", f"/sql/v1beta4/projects/{GP}/instances"),
        ("Cloud Storage (/storage/v1)", "GET", f"/storage/v1/b?project={GP}"),
        ("Compute securityPolicies", "GET", f"/compute/v1/projects/{GP}/global/securityPolicies"),
        ("Cloud KMS (/v1/projects/../keyRings)", "GET", f"/v1/projects/{GP}/locations/global/keyRings"),
        ("DLP (/v2/projects/../dlpJobs)", "GET", f"/v2/projects/{GP}/locations/global/dlpJobs"),
        ("Security Command Center v2", "GET", f"/v2/projects/{GP}/sources"),
        ("Resource Manager (/v1/projects)", "GET", f"/v1/projects/{GP}"),
        ("Cloud Functions v1 / v2", "GET", f"/v2/projects/{GP}/locations/us-central1/functions"),
        ("Org Policy evaluateRequest", "POST", f"/v2/projects/{GP}/policies:evaluateRequest"),
        ("Private CA published file (/_privateca)", "GET", "/_privateca/p/l/ca/ca.crt")):
    r = c.request(method, path, json={} if method == "POST" else None)
    check(f"{label} is not read as an S3 bucket", not (r.text.lstrip().startswith("<?xml") and "NoSuchBucket" in r.text) and r.status_code != 405, f"{r.status_code} {r.text[:120]}")
r = c.get(f"/bigquery/v2/projects/{GP}/datasets")
check("BigQuery REST is the BigQuery engine's (datasetList)", r.status_code == 200 and r.json().get("kind") == "bigquery#datasetList", r.text[:200])
from core import gcp_bigquery_core as _bqc  # noqa: E402
check("the S3 catch-all's GCP first-segment list names every prefix the BigQuery core owns", all(_bqc.handles(x) for x in ("/bigquery/v2/projects/p", "/upload/bigquery/v2/projects/p")))
import inspect  # noqa: E402
_src = inspect.getsource(aws_s3._register_unified_s3) if hasattr(aws_s3, "_register_unified_s3") else open(aws_s3.__file__).read()
check("catch-all first-segment list includes bigquery and upload", '"bigquery", "upload"' in _src)

# ── Azure ────────────────────────────────────────────────────────────────────────────────────────
SUB = "00000000-0000-0000-0000-cloudlearn01"
RG = f"/subscriptions/{SUB}/resourceGroups/dock{run}"
WS = f"{RG}/providers/Microsoft.OperationalInsights/workspaces/law{run}"
SI = f"{WS}/providers/Microsoft.SecurityInsights"


def arm(method, path, body=None, api="2023-11-01"):
    return c.request(method, path, params={"api-version": api}, json=body)


check("resource group", arm("PUT", RG, {"location": "eastus"}, "2021-04-01").status_code in (200, 201))
check("workspace", arm("PUT", WS, {"location": "eastus", "properties": {"sku": {"name": "PerGB2018"}}}, "2022-10-01").status_code in (200, 201))
r = arm("PUT", f"{SI}/alertRules/early", {"kind": "Scheduled", "properties": {}}, "2023-02-01")
check("Sentinel rule before onboarding -> WorkspaceNotOnboarded (engine, not the generic store)", r.status_code == 400 and r.json()["error"]["code"] == "WorkspaceNotOnboarded", r.text)
check("Sentinel onboarding", arm("PUT", f"{SI}/onboardingStates/default", {"properties": {}}, "2023-02-01").status_code in (200, 201))
rule = lambda q: {"kind": "Scheduled", "properties": {"displayName": "d", "enabled": True, "severity": "High", "query": q, "queryFrequency": "PT5M", "queryPeriod": "PT1H",
                                                        "triggerOperator": "GreaterThan", "triggerThreshold": 0, "tactics": ["CredentialAccess"]}}
r = arm("PUT", f"{SI}/alertRules/x", rule("SecurityEvent | frobnicate x"), "2023-02-01")
check("Sentinel invalid KQL -> 400 InvalidQuery", r.status_code == 400 and r.json()["error"]["code"] == "InvalidQuery", r.text)
r = arm("PUT", f"{SI}/alertRules/ok", rule("SecurityEvent | where EventID == 4625"), "2023-02-01")
b = r.json()
check("Sentinel stored rule carries kind / etag / lastModifiedUtc", r.status_code in (200, 201) and b.get("kind") == "Scheduled" and b.get("etag")
      and b.get("properties", {}).get("lastModifiedUtc"), r.text)
r = arm("PUT", f"{SI}/alertRules/nrt-public", {"kind": "NRT", "properties": {"displayName": "Storage made public", "enabled": True, "severity": "High",
        "query": 'AzureActivity | where Tags has "storage-public" | project TimeGenerated, Caller, ResourceId, Detail', "tactics": ["Exfiltration"]}}, "2023-02-01")
check("Sentinel NRT rule created", r.status_code in (200, 201), r.text)
r = arm("PUT", f"{RG}/providers/Microsoft.Storage/storageAccounts/leaky{run}", {"location": "eastus", "sku": {"name": "Standard_LRS"}, "kind": "StorageV2",
        "properties": {"allowBlobPublicAccess": True}}, "2023-01-01")
check("storage account PUT served", r.status_code in (200, 201, 202), r.text[:200])
from providers import azure_services as _az  # noqa: E402
from core import app_context as _ctx  # noqa: E402
_tok = _ctx.REQUEST_PROVIDER.set("azure")   # the ARM state is space-scoped: read it in the Azure space, as the request did
incs = [v for k, v in _az._state.items() if k.startswith((SI + "/incidents/").lower()) and "/" not in k[len((SI + "/incidents/")):]]
_ctx.REQUEST_PROVIDER.reset(_tok)
check("the write itself fired the NRT rule (incident in state, no listing involved)", len(incs) == 1 and incs[0]["properties"]["title"] == "Storage made public", incs)
r = arm("GET", f"{SI}/incidents", None, "2023-02-01")
check("Sentinel incidents list over HTTP", r.status_code == 200 and any(i["properties"]["title"] == "Storage made public" for i in r.json()["value"]), r.text[:300])

N_ = f"{RG}/providers/Microsoft.Network"
r = arm("PUT", f"{N_}/publicIPAddresses/pip{run}", {"location": "eastus", "sku": {"name": "Standard"}, "properties": {"publicIPAllocationMethod": "Static",
        "ddosSettings": {"protectionMode": "Bogus"}}})
check("public IP with a bad ddosSettings.protectionMode -> 400 (netsvc validate before the ext store)", r.status_code == 400, r.text[:200])
r = arm("PUT", f"{N_}/firewallPolicies/fp{run}", {"location": "eastus", "properties": {"sku": {"tier": "Standard"}, "threatIntelMode": "Deny"}})
check("firewall policy created", r.status_code in (200, 201), r.text[:200])
r = arm("POST", f"{N_}/firewallPolicies/fp{run}/evaluate", {"protocol": "TCP", "sourceAddress": "10.0.0.4", "destinationAddress": "8.8.8.8", "destinationPort": 53})
check("firewallPolicies/{p}/evaluate reaches azure_firewall_eval", r.status_code == 200 and r.json().get("action") == "Deny", r.text[:200])
r = arm("PUT", f"{N_}/ApplicationGatewayWebApplicationFirewallPolicies/w{run}", {"location": "eastus", "properties": {"policySettings": {"state": "Enabled", "mode": "Prevention"},
        "managedRules": {"managedRuleSets": [{"ruleSetType": "OWASP", "ruleSetVersion": "3.2"}]}}})
check("WAF policy created", r.status_code in (200, 201), r.text[:200])
r = arm("POST", f"{N_}/ApplicationGatewayWebApplicationFirewallPolicies/w{run}/vyomiEvaluate", {"method": "GET", "path": "/shop", "query": {"id": "1' OR '1'='1"}})
check("WAF vyomiEvaluate blocks SQLi", r.status_code == 200 and r.json().get("action") == "Block", r.text[:200])
r = arm("PUT", f"{N_}/ddosProtectionPlans/plan{run}", {"location": "eastus", "properties": {}})
check("DDoS plan created", r.status_code in (200, 201), r.text[:200])
r = arm("GET", f"{N_}/ddosProtectionPlans/plan{run}/vyomiProtectionState")
check("DDoS vyomiProtectionState reaches netsvc", r.status_code == 200, r.text[:200])

# policy denyAction(delete) on a catalog resource
POLD = f"/subscriptions/{SUB}/providers/Microsoft.Authorization/policyDefinitions/deny-del-{run}"
r = arm("PUT", POLD, {"properties": {"mode": "All", "policyRule": {"if": {"field": "type", "equals": "Microsoft.Storage/storageAccounts"},
        "then": {"effect": "denyAction", "details": {"actionNames": ["delete"]}}}}}, "2021-06-01")
check("denyAction definition created", r.status_code in (200, 201), r.text[:200])
sa = f"{RG}/providers/Microsoft.Storage/storageAccounts/keep{run}"
check("storage account for the delete test", arm("PUT", sa, {"location": "eastus", "sku": {"name": "Standard_LRS"}, "kind": "StorageV2"}, "2023-01-01").status_code in (200, 201, 202))
r = arm("PUT", f"{RG}/providers/Microsoft.Authorization/policyAssignments/deny-del", {"properties": {"policyDefinitionId": POLD, "displayName": "no delete"}}, "2021-06-01")
check("denyAction assignment created", r.status_code in (200, 201), r.text[:200])
r = arm("DELETE", sa, None, "2023-01-01")
check("policy denyAction(delete) blocks the DELETE (403 RequestDisallowedByPolicy)", r.status_code == 403 and "RequestDisallowedByPolicy" in r.text, r.text[:200])

# Managed HSM + Purview: ARM (core engine) and the /azure-data data planes (router, not an S3 bucket "azure-data")
r = arm("PUT", f"{RG}/providers/Microsoft.KeyVault/managedHSMs/hsm{run}", {"location": "eastus", "sku": {"family": "B", "name": "Standard_B1"},
        "properties": {"tenantId": "t", "initialAdminObjectIds": ["11111111-1111-1111-1111-111111111111"]}}, "2023-07-01")
check("Managed HSM ARM create reaches its engine (hsmUri)", r.status_code in (200, 201) and "hsmUri" in r.text, r.text[:200])
r = c.get(f"/azure-data/managedhsm/hsm{run}/keys", params={"api-version": "7.4"}, headers={"authorization": "Bearer x"})
check("Managed HSM data plane is the engine's (not activated yet), not NoSuchBucket", r.status_code == 403 and "not activated" in r.text, r.text[:200])
r = arm("PUT", f"{RG}/providers/Microsoft.Purview/accounts/pv{run}", {"location": "eastus"}, "2021-07-01")
check("Purview ARM create reaches its engine (catalog endpoint)", r.status_code in (200, 201) and "endpoints" in r.text, r.text[:200])
r = c.get(f"/azure-data/purview/pv{run}/account/collections", params={"api-version": "2019-11-01-preview"}, headers={"authorization": "Bearer x"})
check("Purview data plane lists the root collection", r.status_code == 200 and r.json().get("value"), r.text[:200])

print(f"\n{N - len(fails)}/{N} checks passed")
sys.exit(1 if fails else 0)
