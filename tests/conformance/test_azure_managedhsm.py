"""Azure Managed HSM: ARM management plane (create/get/list/soft-delete/recover/purge), security-domain activation, local RBAC,
and HSM-backed keys through the Key Vault key engine, over the real AwsWireRouter.
Run: PYTHONPATH=. python3 tests/conformance/test_azure_managedhsm.py"""
import json
import sys

from core.aws_wire_router import AwsWireRouter
from core.azure_arm_core import DEFAULT_SUBSCRIPTION as SUB

n = 0


def check(c, m):
    global n
    if not c:
        print("FAIL:", m)
        sys.exit(1)
    n += 1


r = AwsWireRouter()
RG = "hsm-rg"
CALLER = "11111111-1111-1111-1111-111111111111"
OTHER = "22222222-2222-2222-2222-222222222222"


def arm(method, path, body=None, av="2023-07-01"):
    x = r.az_arm.handle(method, path, {"api-version": av}, body)
    return x["status"], x["body"]


def dp(method, path, body=None, principal=None, hsm="hsm1"):
    h = {"host": "%s.managedhsm.azure.net" % hsm, "authorization": "Bearer x"}
    if principal:
        h["x-vyomi-principal"] = principal
    out = r.handle(method, path, {"api-version": "7.4"}, h, json.dumps(body).encode() if body is not None else b"")
    try:
        return out["status"], json.loads(out["body"] or b"{}")
    except ValueError:
        return out["status"], out["body"]


arm("PUT", f"/subscriptions/{SUB}/resourcegroups/{RG}", {"location": "eastus"}, "2021-04-01")
base = f"/subscriptions/{SUB}/resourceGroups/{RG}/providers/Microsoft.KeyVault/managedHSMs"
body = {"location": "eastus", "sku": {"family": "B", "name": "Standard_B1"},
        "properties": {"tenantId": "00000000-0000-0000-0000-000000000001", "initialAdminObjectIds": [CALLER]}}
check(arm("PUT", base + "/hsm1", {**body, "sku": {"name": "Gold"}})[0] == 400, "bad sku 400")
check(arm("PUT", base + "/hsm1", {"location": "eastus", "sku": body["sku"], "properties": {"tenantId": "t"}})[0] == 400, "admins required")
st, h = arm("PUT", base + "/hsm1", body)
check(st == 201 and h["type"] == "Microsoft.KeyVault/managedHSMs" and h["properties"]["securityDomainProperties"]["activationStatus"] == "NotActivated", "create NotActivated")
check(h["properties"]["hsmUri"].endswith("/hsm1/") or "managedhsm" in h["properties"]["hsmUri"], "hsmUri")
check(arm("GET", base + "/hsm1")[1]["name"] == "hsm1" and len(arm("GET", base)[1]["value"]) == 1, "get + list")
check(len(arm("GET", f"/subscriptions/{SUB}/providers/Microsoft.KeyVault/managedHSMs")[1]["value"]) == 1, "subscription list")
check(arm("POST", f"/subscriptions/{SUB}/providers/Microsoft.KeyVault/checkMhsmNameAvailability", {"name": "hsm1"})[1]["nameAvailable"] is False, "name taken")
check(arm("PATCH", base + "/hsm1", {"tags": {"a": "b"}})[1]["tags"] == {"a": "b"}, "patch tags")

# not activated -> data plane refuses keys
st, d = dp("POST", "/keys/k1/create", {"kty": "RSA-HSM"})
check(st == 403 and "not activated" in d["error"]["message"], "keys refused before activation")
check(dp("GET", "/keys", hsm="nosuch")[0] == 404, "unknown hsm 404")
certs = [{"x5c": ["MIIBcert%d" % i]} for i in range(3)]
check(dp("POST", "/securitydomain/download", {"certificates": certs[:2], "required": 2})[0] == 400, "needs 3 certs")
check(dp("POST", "/securitydomain/download", {"certificates": certs, "required": 5})[0] == 400, "quorum <= certs")
check(dp("POST", "/securitydomain/download", {"certificates": certs, "required": 2}, principal=OTHER)[0] == 403, "download needs securitydomain/download/action")
check(dp("GET", "/securitydomain/download/pending")[0] == 404, "no download pending before one starts")
raw = r.handle("POST", "/securitydomain/download", {"api-version": "7.6"}, {"host": "hsm1.managedhsm.azure.net", "authorization": "Bearer x"}, json.dumps({"certificates": certs, "required": 2}).encode())
check(raw["status"] == 202 and json.loads(raw["body"])["value"], "security domain download answers 202 with {value} (REST spec: HSMSecurityDomain_Download)")
hdrs = {k.lower(): v for k, v in raw["headers"].items()}
check(hdrs["azure-asyncoperation"].endswith("/securitydomain/download/pending") and "retry-after" in hdrs, "Azure-AsyncOperation + Retry-After headers")
token = json.loads(raw["body"])["value"]
check(dp("GET", "/securitydomain/download/pending")[1] == {"status": "Success", "status_details": "The security domain was downloaded."}, "pending status uses status/status_details")
st, tk = dp("GET", "/securitydomain/upload")
check(st == 200 and tk["key_format"] == "jwk" and {"kid", "kty", "key_ops", "n", "e", "x5c", "x5t#S256", "alg"} <= set(tk["transfer_key"]), "GET /securitydomain/upload is the transfer key")
check(dp("GET", "/securitydomain/transferkey")[0] == 404, "no /securitydomain/transferkey route in the REST spec")
check(dp("POST", "/securitydomain/download", {"CertificateInfo": {"certificates": certs, "required": 2}})[0] == 202, "legacy CertificateInfo wrapper still accepted")
st, g = arm("GET", base + "/hsm1")
check(g["properties"]["securityDomainProperties"]["activationStatus"] == "Active" and g["properties"]["provisioningState"] == "Activated", "ARM shows Active")

# initial administrators are Administrators only: no key operations until a key role is assigned (Learn: built-in roles)
check(dp("POST", "/keys/hk/create", {"kty": "RSA", "key_size": 2048})[0] == 403, "initial admin can not manage keys")
USER_ID = "21dbd100-6940-42c2-9190-5d6cb909625b"
check(dp("PUT", "/providers/Microsoft.Authorization/roleAssignments/admin-user", {"properties": {"roleDefinitionId": USER_ID, "principalId": CALLER}})[0] == 200, "admin assigns itself Crypto User")

# keys: HSM-backed, same engine
st, k = dp("POST", "/keys/hk/create", {"kty": "RSA", "key_size": 2048})
check(st == 200 and k["key"]["kty"] == "RSA-HSM" and "hsm1.managedhsm.azure.net/keys/hk/" in k["key"]["kid"], "RSA key reported RSA-HSM: %s" % k)
st, e = dp("POST", "/keys/ek/create", {"kty": "EC-HSM", "crv": "P-256"})
check(e["key"]["kty"] == "EC-HSM", "EC-HSM")
st, o = dp("POST", "/keys/ok/create", {"kty": "oct-HSM", "key_size": 256})
check(st == 200 and o["key"]["kty"] == "oct-HSM", "oct-HSM")
import base64
pt = base64.urlsafe_b64encode(b"hello hsm").rstrip(b"=").decode()
st, enc = dp("POST", "/keys/hk/encrypt", {"alg": "RSA-OAEP", "value": pt})
check(st == 200, "encrypt " + str(enc))
st, dec = dp("POST", "/keys/hk/decrypt", {"alg": "RSA-OAEP", "value": enc["value"]})
check(dec.get("value") == pt, "decrypt round trip")
check(len(dp("GET", "/keys")[1]["value"]) == 3, "list keys")
check(dp("GET", "/keys", hsm="hsm2")[0] == 404, "keys are per pool")
check(dp("POST", "/keys/x/create", {"kty": "Weird"})[0] == 400, "bad kty 400")

# principal without role -> 403; assign Crypto User scoped to /keys
st, d = dp("GET", "/keys/hk", principal=OTHER)
check(st == 403 and OTHER in d["error"]["message"], "unassigned principal denied")
USER, AUDITOR = "21dbd100-6940-42c2-9190-5d6cb909625b", "2c18b078-7c48-4d3a-af88-5a3a1b3f82b3"
rd = {x["name"]: x for x in dp("GET", "/providers/Microsoft.Authorization/roleDefinitions")[1]["value"]}
check(len(rd) == 9 and rd["4bd23610-cdcf-4971-bdee-bdc562cc28e4"]["properties"]["roleName"] == "Managed HSM Policy Administrator"
      and rd["21dbd100-6940-42c2-9190-5d6cb909625c"]["properties"]["roleName"] == "Managed HSM Crypto Service Release User"
      and rd["6efe6056-5259-49d2-8b3d-d3d73544b20b"]["properties"]["roleName"] == "Managed HSM Restore", "nine built-in roles with the GUIDs on Microsoft Learn")
check("Microsoft.KeyVault/managedHsm/keys/create" in rd[USER]["properties"]["permissions"][0]["dataActions"]
      and not any("keys/" in a for a in rd["a290e904-7015-4bba-90c8-60543313cdb4"]["properties"]["permissions"][0]["dataActions"]), "Crypto User creates keys; Administrator has no key actions")
check(dp("PUT", "/providers/Microsoft.Authorization/roleAssignments/ra1", {"properties": {"roleDefinitionId": "/providers/Microsoft.Authorization/roleDefinitions/" + AUDITOR, "principalId": OTHER}}, principal=OTHER)[0] == 403, "non-admin can not assign")
st, a = dp("PUT", "/keys/providers/Microsoft.Authorization/roleAssignments/ra1", {"properties": {"roleDefinitionId": "/providers/Microsoft.Authorization/roleDefinitions/" + AUDITOR, "principalId": OTHER}})
check(st == 200 and a["properties"]["scope"] == "/keys", "assign auditor at /keys")
check(dp("GET", "/keys/hk", principal=OTHER)[0] == 200, "auditor reads")
check(dp("POST", "/keys/hk/encrypt", {"alg": "RSA-OAEP", "value": pt}, principal=OTHER)[0] == 403, "auditor can not use key")
check(dp("DELETE", "/keys/hk", principal=OTHER)[0] == 403, "auditor can not delete")
dp("PUT", "/keys/providers/Microsoft.Authorization/roleAssignments/ra2", {"properties": {"roleDefinitionId": USER, "principalId": OTHER}})
check(dp("POST", "/keys/hk/encrypt", {"alg": "RSA-OAEP", "value": pt}, principal=OTHER)[0] == 200, "crypto user can use key")
check(dp("PUT", "/keys/providers/Microsoft.Authorization/roleAssignments/ra2", {"properties": {"roleDefinitionId": USER, "principalId": OTHER}})[0] == 409, "duplicate assignment")
check(len(dp("GET", "/keys/providers/Microsoft.Authorization/roleAssignments")[1]["value"]) == 2, "list assignments")
check(dp("DELETE", "/keys/providers/Microsoft.Authorization/roleAssignments/ra2")[0] == 200 and dp("POST", "/keys/hk/encrypt", {"alg": "RSA-OAEP", "value": pt}, principal=OTHER)[0] == 403, "delete assignment revokes")
st, cr = dp("PUT", "/providers/Microsoft.Authorization/roleDefinitions/aaaaaaaa-0000-0000-0000-000000000001", {"properties": {"roleName": "signer", "permissions": [{"dataActions": ["Microsoft.KeyVault/managedHsm/keys/sign/action", "Microsoft.KeyVault/managedHsm/keys/read/action"]}]}})
check(st == 200 and cr["properties"]["roleType"] == "CustomRole", "custom role")

# security domain restore refused when already active; token is signed
check(dp("POST", "/securitydomain/upload", {"value": token})[0] == 409, "already activated")
check(dp("GET", "/securitydomain/upload/pending")[0] == 404, "no upload pending")
check(dp("POST", "/securitydomain/upload", {"value": "garbage"})[0] == 400, "garbage token")

# soft delete / recover / purge
check(arm("DELETE", base + "/hsm1")[0] == 200, "delete")
check(arm("GET", base + "/hsm1")[0] == 404 and dp("GET", "/keys")[0] == 404, "gone from both planes")
dl = arm("GET", f"/subscriptions/{SUB}/providers/Microsoft.KeyVault/deletedManagedHSMs")[1]["value"]
check(len(dl) == 1 and dl[0]["properties"]["scheduledPurgeDate"], "soft-deleted listed")
check(arm("PUT", base + "/hsm1", body)[0] == 409, "name held by soft-deleted pool")
st, rec = arm("PUT", base + "/hsm1", {"location": "eastus", "properties": {"createMode": "recover"}})
check(st == 200 and rec["properties"]["securityDomainProperties"]["activationStatus"] == "Active", "recover restores Active")
check(len(dp("GET", "/keys")[1]["value"]) == 3, "keys come back on recover")
arm("DELETE", base + "/hsm1")
loc = f"/subscriptions/{SUB}/providers/Microsoft.KeyVault/locations/eastus/deletedManagedHSMs/hsm1"
check(arm("POST", loc + "/purge")[0] == 200 and arm("GET", loc)[0] == 404, "purge")
st, again = arm("PUT", base + "/hsm1", body)
check(st == 201, "recreate after purge")
dp("POST", "/securitydomain/download", {"certificates": certs, "required": 2})
dp("PUT", "/providers/Microsoft.Authorization/roleAssignments/admin-user", {"properties": {"roleDefinitionId": USER_ID, "principalId": CALLER}})
check(dp("GET", "/keys")[1]["value"] == [], "recreated pool starts with no keys (new generation)")
# purge protection
arm("PUT", base + "/hsm2", {**body, "properties": {**body["properties"], "enablePurgeProtection": True}})
arm("DELETE", base + "/hsm2")
check(arm("POST", f"/subscriptions/{SUB}/providers/Microsoft.KeyVault/locations/eastus/deletedManagedHSMs/hsm2/purge")[0] == 409, "purge protection")
print("OK managed hsm:", n, "checks")
