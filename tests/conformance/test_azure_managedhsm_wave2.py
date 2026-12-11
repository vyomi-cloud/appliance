"""Azure Managed HSM wave 2: BYOK key import, single-key backup/restore bound to the security domain, soft-delete recover/purge with retention
and purge protection, role/data-action fidelity, private endpoint connections. Over the real AwsWireRouter.
Run: PYTHONPATH=. python3 tests/conformance/test_azure_managedhsm_wave2.py"""
import base64
import json
import sys

from core import azure_managedhsm_core as mh
from core import azure_keyvault_keys_core as kvk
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
RG = "hsm2-rg"
CALLER = "11111111-1111-1111-1111-111111111111"
OTHER = "22222222-2222-2222-2222-222222222222"
USER, OFFICER, AUDITOR = "21dbd100-6940-42c2-9190-5d6cb909625b", "515eb02d-2335-4d2d-92f2-b1cbdf9c3778", "2c18b078-7c48-4d3a-af88-5a3a1b3f82b3"
arm = lambda m, p, b=None, av="2023-07-01": (lambda x: (x["status"], x["body"]))(r.az_arm.handle(m, p, {"api-version": av}, b))
arm("PUT", f"/subscriptions/{SUB}/resourcegroups/{RG}", {"location": "eastus"}, "2021-04-01")
BASE = f"/subscriptions/{SUB}/resourceGroups/{RG}/providers/Microsoft.KeyVault/managedHSMs"
BODY = {"location": "eastus", "sku": {"family": "B", "name": "Standard_B1"}, "properties": {"tenantId": "00000000-0000-0000-0000-000000000001", "initialAdminObjectIds": [CALLER]}}


def dp(method, path, body=None, principal=None, hsm="hsma", extra=None):
    h = {"host": "%s.managedhsm.azure.net" % hsm, "authorization": "Bearer x", **(extra or {})}
    if principal:
        h["x-vyomi-principal"] = principal
    out = r.handle(method, path, {"api-version": "7.6"}, h, json.dumps(body).encode() if body is not None else b"")
    try:
        return out["status"], json.loads(out["body"] or b"{}")
    except ValueError:
        return out["status"], out["body"]


CERTS = [{"x5c": ["MIIBcert%d" % i]} for i in range(3)]
RA = "/providers/Microsoft.Authorization/roleAssignments/"


def activate(name, **props):
    arm("PUT", f"{BASE}/{name}", {**BODY, "properties": {**BODY["properties"], **props}})
    st, d = dp("POST", "/securitydomain/download", {"certificates": CERTS, "required": 2}, hsm=name)
    check(st == 202, "activate " + name)
    for i, role in enumerate((USER, OFFICER)):
        check(dp("PUT", RA + "self%d" % i, {"properties": {"roleDefinitionId": role, "principalId": CALLER}}, hsm=name)[0] == 200, "assign self")
    return d["value"]


token = activate("hsma")
b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()

# ---- role fidelity (Microsoft Learn table)
rd = {x["name"]: x["properties"]["permissions"][0]["dataActions"] for x in dp("GET", RA.replace("roleAssignments", "roleDefinitions"))[1]["value"]}
P = "Microsoft.KeyVault/managedHsm/"
check(P + "keys/deletedKeys/recover/action" in rd[OFFICER] and P + "keys/create" not in rd[OFFICER], "Crypto Officer: deleted keys + role mgmt, no key create")
check(P + "keys/import/action" in rd[USER] and P + "keys/deletedKeys/recover/action" not in rd[USER], "Crypto User imports but cannot recover deleted keys")
check(P + "securitydomain/upload/read" in rd["a290e904-7015-4bba-90c8-60543313cdb4"], "Administrator has the securitydomain actions")

# ---- BYOK import
st, kek = dp("POST", "/keys/kek/create", {"kty": "RSA-HSM", "key_size": 2048, "key_ops": ["import"]})
check(st == 200 and "import" in kek["key"]["key_ops"], "key-exchange key")
kek_jwk = dp("GET", "/keys/kek")[1]["key"]
blob = mh.make_byok_blob(kek_jwk, "RSA-HSM", 2048)
st, imp = dp("PUT", "/keys/target", {"key": {"kty": "RSA-HSM", "key_hsm": blob}, "hsm": True, "tags": {"src": "byok"}})
check(st == 200 and imp["key"]["kty"] == "RSA-HSM" and imp["key"]["kid"].startswith("https://hsma.managedhsm.azure.net/keys/target/") and imp["tags"] == {"src": "byok"}, "BYOK import: %s" % (imp,))
st, e = dp("POST", "/keys/target/encrypt", {"alg": "RSA-OAEP", "value": b64(b"byok")})
check(st == 200 and dp("POST", "/keys/target/decrypt", {"alg": "RSA-OAEP", "value": e["value"]})[1]["value"] == b64(b"byok"), "imported key works")
check(dp("PUT", "/keys/target", {"key": {"kty": "RSA-HSM", "key_hsm": blob}})[0] == 200 and len(dp("GET", "/keys/target/versions")[1]["value"]) == 2, "re-import adds a version")
check(dp("PUT", "/keys/t2", {"key": {"kty": "RSA-HSM", "key_hsm": "garbage"}})[0] == 400, "garbage blob")
forged = blob[:-4] + ("AAAA" if not blob.endswith("AAAA") else "BBBB")
check(dp("PUT", "/keys/t2", {"key": {"kty": "RSA-HSM", "key_hsm": forged}})[0] == 400, "tampered blob")
dp("POST", "/keys/notkek/create", {"kty": "RSA-HSM", "key_ops": ["encrypt"]})
nk = dp("GET", "/keys/notkek")[1]["key"]
check(dp("PUT", "/keys/t2", {"key": {"kty": "RSA-HSM", "key_hsm": mh.make_byok_blob(nk)}})[0] == 400, "a key without the import operation is not a KEK")
check(dp("PUT", "/keys/t2", {"key": {"kty": "RSA", "n": "AQAB", "e": "AQAB", "d": "AQAB"}})[0] == 400, "software private-key import refused honestly")
st, o = dp("PUT", "/keys/aes", {"key": {"kty": "oct-HSM", "k": b64(b"0123456789abcdef0123456789abcdef")}})
check(st == 200 and o["key"]["kty"] == "oct-HSM", "oct import")
check(dp("PUT", "/keys/aes2", {"key": {"kty": "oct-HSM", "k": b64(b"short")}})[0] == 400, "oct size checked")
dp("PUT", RA + "aud", {"properties": {"roleDefinitionId": AUDITOR, "principalId": OTHER}})
check(dp("PUT", "/keys/t3", {"key": {"kty": "RSA-HSM", "key_hsm": blob}}, principal=OTHER)[0] == 403, "import needs keys/import/action")
if kvk._rsa_mod():
    ec_blob = mh.make_byok_blob(kek_jwk, "EC-HSM", crv="P-256")
    check(dp("PUT", "/keys/ecimp", {"key": {"kty": "EC-HSM", "key_hsm": ec_blob}})[1]["key"]["kty"] == "EC-HSM", "EC BYOK blob")
else:
    try:
        mh.make_byok_blob(kek_jwk, "EC-HSM")
        check(False, "EC without cryptography must raise")
    except ValueError:
        check(True, "EC package refused without `cryptography`")

# ---- single-key backup / restore, bound to the security domain
st, bk = dp("POST", "/keys/target/backup")
check(st == 200 and bk["value"], "backup")
check(dp("POST", "/keys/restore", {"value": bk["value"]})[0] == 409, "restore refuses an existing key")
check(dp("POST", "/keys/target/backup", principal=OTHER)[0] == 403, "backup needs keys/backup/action")
dp("DELETE", "/keys/target")
check(dp("DELETE", "/deletedkeys/target")[0] == 204, "purge")
st, rs = dp("POST", "/keys/restore", {"value": bk["value"]})
check(st == 200 and rs["key"]["kid"].split("/")[4] == "target", "restore after purge")
check(dp("POST", "/keys/restore", {"value": "junk"})[0] == 400, "junk backup")
# a pool restored from the same security domain accepts the backup, an independent pool does not
arm("PUT", f"{BASE}/hsmb", BODY)
check(dp("POST", "/keys/restore", {"value": bk["value"]}, hsm="hsmb")[0] == 403, "not activated yet")
st, up = dp("POST", "/securitydomain/upload", {"value": token}, hsm="hsmb")
check(st == 202 and up["status"] == "Success", "security domain upload answers 202: %s" % (up,))
check(dp("GET", "/securitydomain/upload/pending", hsm="hsmb")[1]["status"] == "Success", "upload pending status")
for i, role in enumerate((USER, OFFICER)):
    dp("PUT", RA + "self%d" % i, {"properties": {"roleDefinitionId": role, "principalId": CALLER}}, hsm="hsmb")
st, rb = dp("POST", "/keys/restore", {"value": bk["value"]}, hsm="hsmb")
check(st == 200, "same security domain restores the key: %s" % (rb,))
activate("hsmc")
st, bad = dp("POST", "/keys/restore", {"value": bk["value"]}, hsm="hsmc")
check(st == 400 and "security domain" in bad["error"]["message"], "different security domain refused")

# ---- soft delete / recover / purge
st, d = dp("DELETE", "/keys/aes")
check(st == 200 and d["attributes"]["recoverableDays"] == 90 and d["attributes"]["recoveryLevel"] == "Recoverable+Purgeable" and d["scheduledPurgeDate"] == d["deletedDate"] + 90 * 86400, "delete: retention facts %s" % (d,))
check(dp("GET", "/deletedkeys", principal=OTHER)[0] == 403, "deleted keys need deletedKeys/read")
dl = dp("GET", "/deletedkeys")[1]["value"]
check([x["kid"].split("/")[4] for x in dl] == ["aes"] and dl[0]["attributes"]["recoverableDays"] == 90, "deleted keys listed")
check(dp("GET", "/keys/aes")[0] == 404, "deleted key is gone from /keys")
st, rc = dp("POST", "/deletedkeys/aes/recover")
check(st == 200 and dp("GET", "/keys/aes")[0] == 200, "recover")
dp("PUT", RA + "u2", {"properties": {"roleDefinitionId": USER, "principalId": OTHER}})
dp("DELETE", "/keys/aes")
check(dp("POST", "/deletedkeys/aes/recover", principal=OTHER)[0] == 403, "Crypto User cannot recover")
dp("POST", "/deletedkeys/aes/recover")
# retention expiry purges lazily
arm("PATCH", f"{BASE}/hsma", {"properties": {"softDeleteRetentionInDays": 7}})
st, d7 = dp("DELETE", "/keys/aes")
check(d7["scheduledPurgeDate"] == d7["deletedDate"] + 7 * 86400, "retention follows the pool setting")
rec = next(x for x in r.az_arm.state.values() if isinstance(x, dict) and x.get("name") == "hsma" and x.get("_type") == "Microsoft.KeyVault/managedHSMs")
grave = kvk._graveyard(kvk.scoped(r.az_kvkeys, "mhsm:hsma:%s" % rec["_gen"]))
check("aes" in grave, "deleted key waits in the graveyard")
grave["aes"]["deletedDate"] -= 8 * 86400
check(dp("GET", "/deletedkeys")[1]["value"] == [], "an entry past its retention purges itself")
# purge protection
activate("hsmp", enablePurgeProtection=True)
dp("POST", "/keys/pk/create", {"kty": "RSA-HSM"}, hsm="hsmp")
dp("DELETE", "/keys/pk", hsm="hsmp")
st, e = dp("DELETE", "/deletedkeys/pk", hsm="hsmp")
check(st == 403 and "purge protection" in e["error"]["message"], "purge protection blocks purging a deleted key")
check(dp("POST", "/deletedkeys/pk/recover", hsm="hsmp")[0] == 200, "recover works under purge protection")
check(dp("GET", "/keys/pk", hsm="hsmp")[1]["attributes"]["recoveryLevel"] == "Recoverable", "purge-protected pool reports Recoverable")

# ---- private endpoint connections
VN = f"/subscriptions/{SUB}/resourceGroups/{RG}/providers/Microsoft.Network/virtualNetworks/vn"
arm("PUT", VN, {"location": "eastus", "properties": {"addressSpace": {"addressPrefixes": ["10.7.0.0/16"]}, "subnets": [{"name": "sn", "properties": {"addressPrefix": "10.7.1.0/24"}}]}}, "2023-04-01")
HID = arm("GET", f"{BASE}/hsma")[1]["id"]
PE = f"/subscriptions/{SUB}/resourceGroups/{RG}/providers/Microsoft.Network/privateEndpoints/pe1"
pb = lambda g: {"location": "eastus", "properties": {"subnet": {"id": VN + "/subnets/sn"}, "privateLinkServiceConnections": [{"name": "c1", "properties": {"privateLinkServiceId": HID, "groupIds": [g]}}]}}
check(arm("PUT", PE, pb("vault"), "2023-04-01")[0] == 400, "wrong groupId")
st, pe = arm("PUT", PE, pb("managedhsm"), "2023-04-01")
check(st in (200, 201) and pe["properties"]["customDnsConfigs"][0]["fqdn"] == "hsma.privatelink.managedhsm.azure.net", "private endpoint to the HSM")
conns = arm("GET", f"{BASE}/hsma/privateEndpointConnections")[1]["value"]
check(len(conns) == 1 and conns[0]["properties"]["privateLinkServiceConnectionState"]["status"] == "Approved", "connection listed")
check(arm("GET", f"{BASE}/hsma")[1]["properties"]["privateEndpointConnections"], "connections in the pool properties")
check(arm("GET", f"{BASE}/hsma/privateLinkResources")[1]["value"][0]["name"] == "managedhsm", "private link resources")
cname = conns[0]["name"]
arm("PATCH", f"{BASE}/hsma", {"properties": {"publicNetworkAccess": "Disabled"}})
check(dp("GET", "/keys")[0] == 403, "public access disabled blocks the key plane")
arm("PUT", f"{BASE}/hsma/privateEndpointConnections/{cname}", {"properties": {"privateLinkServiceConnectionState": {"status": "Rejected", "description": "no"}}})
check(dp("GET", "/keys", extra={"x-vyomi-private-endpoint": pe["id"]})[0] == 403, "rejected endpoint cannot reach the pool")
arm("PUT", f"{BASE}/hsma/privateEndpointConnections/{cname}", {"properties": {"privateLinkServiceConnectionState": {"status": "Approved", "description": "ok"}}})
check(dp("GET", "/keys", extra={"x-vyomi-private-endpoint": pe["id"]})[0] == 200, "approved endpoint reaches the pool")
arm("PATCH", f"{BASE}/hsma", {"properties": {"publicNetworkAccess": "Enabled"}})
arm("DELETE", f"{BASE}/hsma")
loc = f"/subscriptions/{SUB}/providers/Microsoft.KeyVault/locations/eastus/deletedManagedHSMs/hsma"
check(arm("POST", loc + "/purge")[0] == 200 and not any("privateendpointconnections" in k for k in r.az_arm.state), "purging the pool removes its connections")
print("OK managed hsm wave 2:", n, "checks")
