"""Purview access policies (data-owner / DevOps) enforced on the Blob data plane for Data-use-management sources; SQL = stored-only (documented limit).
Run: PYTHONPATH=. python3 tests/conformance/test_azure_purview_access_policies.py"""
import json
import sys

from core import azure_blob_core as bc
from core import azure_entra_tokens_core as tok
from core.aws_wire_router import AwsWireRouter
from core.azure_arm_core import DEFAULT_SUBSCRIPTION as SUB

n = 0


def check(c, m):
    global n
    if not c:
        print("FAIL:", m)
        sys.exit(1)
    n += 1
    print("  ok ", m)


r = AwsWireRouter()
RG = "pap-rg"
r.az_arm.handle("PUT", f"/subscriptions/{SUB}/resourcegroups/{RG}", {"api-version": "2021-04-01"}, {"location": "eastus"})
r.az_arm.handle("PUT", f"/subscriptions/{SUB}/resourceGroups/{RG}/providers/Microsoft.Purview/accounts/pap", {"api-version": "2021-07-01"}, {"location": "eastus"})
SA = f"/subscriptions/{SUB}/resourceGroups/{RG}/providers/Microsoft.Storage/storageAccounts/govstg"
r.az_arm.handle("PUT", SA, {"api-version": "2023-01-01"}, {"location": "eastus", "kind": "StorageV2", "sku": {"name": "Standard_LRS"}})


def dp(method, path, body=None):
    out = r.handle(method, path, {"api-version": "2022-07-01-preview"}, {"host": "pap.purview.azure.com", "authorization": "Bearer x"}, json.dumps(body).encode() if body is not None else b"")
    try:
        return out["status"], json.loads(out["body"] or b"null")
    except ValueError:
        return out["status"], out["body"]


def blob(method, path, token=None, data=b"", extra=None):
    h = {"x-ms-version": "2023-11-03", "x-ms-blob-type": "BlockBlob"}
    if token:
        h["authorization"] = "Bearer " + token
    h.update(extra or {})
    q = {"restype": "container"} if method == "PUT" and path.count("/") == 1 else {}
    out = bc.dispatch(r.az_blob, method, path, q, h, data, account="govstg", arm_state=r.az_arm.state)
    return out["status"] if isinstance(out, dict) else out.status


def jwt(oid, **kw):
    return tok.access_token(tid="t", v2=True, aud="https://storage.azure.com", client_id="app", oid=oid, user={"id": oid, "upn": oid + "@c.com", "name": oid})[0]


# a Bearer request to an account that is not a Purview source is unaffected
check(blob("PUT", "/stage", jwt("alice")) in (200, 201), "ungoverned account: bearer request allowed (no Purview source)")
check(dp("PUT", "/datasources/stg", {"kind": "AzureStorage", "properties": {"resourceId": SA, "endpoint": "https://govstg.blob.core.windows.net/"}})[0] == 201, "register storage source (DUM off)")
check(blob("PUT", "/gov1", jwt("alice")) in (200, 201), "DUM disabled: bearer request still allowed")
dp("PUT", "/datasources/stg", {"kind": "AzureStorage", "properties": {"resourceId": SA, "endpoint": "https://govstg.blob.core.windows.net/", "dataUseGovernance": "Enabled"}})
check(blob("GET", "/gov1/a.txt", jwt("alice")) == 403, "DUM enabled, no policy, no RBAC: 403")
s, b = dp("PUT", "/policystore/dataPolicies/readers", {"kind": "data-owner", "properties": {"dataSource": "stg", "roles": ["Read"], "principals": [{"id": "alice"}], "resourceScope": [SA + "/blobServices/default/containers/gov1"]}})
check(s == 201 and b["properties"]["vyomiEnforcement"] == "enforced-blob", "data-owner policy created, reports enforced-blob")
check(blob("GET", "/gov1/a.txt", jwt("alice")) != 403, "Read policy lets alice read gov1")
check(blob("PUT", "/gov1/a.txt", jwt("alice"), b"x") == 403, "Read policy does not grant writes")
check(blob("GET", "/gov1/a.txt", jwt("bob")) == 403, "another principal still denied")
check(blob("GET", "/gov2/a.txt", jwt("alice")) == 403, "policy scoped to container gov1 does not cover gov2")
check(blob("GET", "/gov1/a.txt", None, extra={"authorization": "SharedKey govstg:c2ln"}) != 403, "SharedKey bypasses Purview policies (as in real Azure)")
dp("PUT", "/policystore/dataPolicies/writers", {"kind": "data-owner", "properties": {"dataSource": "stg", "roles": ["Modify"], "principals": [{"id": "bob@c.com"}]}})
check(blob("PUT", "/gov1/b.txt", jwt("bob"), b"x") in (200, 201), "Modify policy by UPN, account scope, allows writes")
check(blob("GET", "/gov1/b.txt", jwt("bob")) != 403, "Modify implies Read")
check(dp("DELETE", "/policystore/dataPolicies/writers")[0] == 204 and blob("PUT", "/gov1/c.txt", jwt("bob"), b"x") == 403, "deleting the policy revokes access")
check(blob("GET", "/gov1/a.txt", "not.a.jwt") == 401, "unparseable bearer token -> 401")
r.az_arm.handle("PUT", SA + "/providers/Microsoft.Authorization/roleAssignments/11111111-1111-1111-1111-111111111111", {"api-version": "2022-04-01"},
                {"properties": {"principalId": "dave", "roleDefinitionId": f"/subscriptions/{SUB}/providers/Microsoft.Authorization/roleDefinitions/2a2b9908-6ea1-4ae2-8e65-a410df84e7d1"}})
check(blob("GET", "/gov1/a.txt", jwt("dave")) != 403, "Azure RBAC data role (Blob Data Reader) alone still grants read (policies are additive)")
check(blob("PUT", "/gov1/d.txt", jwt("dave"), b"x") == 403, "Blob Data Reader has no write")
# validation
check(dp("PUT", "/policystore/dataPolicies/d", {"kind": "data-owner", "properties": {"dataSource": "stg", "effect": "Deny", "roles": ["Read"], "principals": ["x"]}})[0] == 400, "Deny effect rejected")
check(dp("PUT", "/policystore/dataPolicies/d", {"kind": "data-owner", "properties": {"dataSource": "stg", "roles": ["Admin"], "principals": ["x"]}})[0] == 400, "unknown role rejected")
check(dp("PUT", "/policystore/dataPolicies/d", {"kind": "devops", "properties": {"dataSource": "stg", "roles": ["SQL Performance Monitor"], "principals": ["x"]}})[0] == 400, "DevOps policy on a storage source rejected")
check(dp("PUT", "/policystore/dataPolicies/d", {"kind": "data-owner", "properties": {"dataSource": "ghost", "roles": ["Read"], "principals": ["x"]}})[0] == 400, "unknown data source rejected")
# SQL: stored only
dp("PUT", "/datasources/sqlsrc", {"kind": "AzureSqlDatabase", "properties": {"serverEndpoint": "s.database.windows.net", "dataUseGovernance": "Enabled"}})
s, b = dp("PUT", "/policystore/dataPolicies/ops", {"kind": "devops", "properties": {"dataSource": "sqlsrc", "roles": ["SQL Security Auditor"], "principals": ["carol"]}})
check(s == 201 and b["properties"]["vyomiEnforcement"] == "stored-only", "SQL DevOps policy is stored-only (documented limit, not faked)")
check(len(dp("GET", "/policystore/dataPolicies")[1]["values"]) == 2, "list data policies")
print("purview access policies: %d checks passed" % n)
