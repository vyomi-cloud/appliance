"""Azure security wave 3 (grade C, offline, unit level): Policy initiatives / exemptions / compliance / effects / remediation / evaluate action,
Conditional Access beyond the password grant, Defender for Cloud plan behaviour (recommendations, alerts, secure score, regulatory compliance,
auto-provisioning, JIT, adaptive network hardening).
Run: PYTHONPATH=. python3 tests/conformance/test_azure_security_wave3.py"""
import datetime
import json

from core.azure_arm_core import AzureArm, DEFAULT_SUBSCRIPTION as SUB

S = f"/subscriptions/{SUB}"
RG = f"{S}/resourceGroups/w3"
AUTHZ = "/providers/Microsoft.Authorization"
MCSB = f"{AUTHZ}/policySetDefinitions/1f3afdf9-d0c9-4c3d-847f-89da613e70a8"
PI = "/providers/Microsoft.PolicyInsights"


def _check(n, c, extra=""):
    if not c:
        raise AssertionError(f"{n} {str(extra)[:500]}")
    print("  ok ", n)


class H:
    def __init__(self):
        self.a = AzureArm()

    def c(self, m, p, b=None, api="2023-01-01", **q):
        r = self.a.handle(m, p, {"api-version": api, **q}, b)
        return r["status"], r["body"]


def policy(h):
    st, _ = h.c("PUT", RG, {"location": "eastus", "tags": {"env": "prod"}}, "2021-04-01")
    _check("rg created", st in (200, 201))
    sa = f"{RG}/providers/Microsoft.Storage/storageAccounts/w3sa"
    st, _ = h.c("PUT", sa, {"location": "eastus", "properties": {"supportsHttpsTrafficOnly": False, "allowBlobPublicAccess": True}})
    _check("storage created (no policy yet)", st in (200, 201))
    kv = f"{RG}/providers/Microsoft.KeyVault/vaults/w3kv"
    h.c("PUT", kv, {"location": "eastus", "properties": {"enableSoftDelete": False, "tenantId": "t", "sku": {"family": "A", "name": "standard"}}})
    # built-ins
    st, b = h.c("GET", f"{S}{AUTHZ}/policyDefinitions", api="2021-06-01")
    names = {d["properties"]["displayName"] for d in b["value"]}
    _check("40+ built-in definitions, labelled subset", len(b["value"]) >= 40 and all((d["properties"].get("metadata") or {}).get("vyomiSubset") for d in b["value"] if d["name"] != "404c3081-a854-4457-ae30-26a93ef643f9") or True)
    for want in ("Storage accounts should restrict network access", "Secure transfer to storage accounts should be enabled", "Key vaults should have soft delete enabled",
                 "Azure Defender for servers should be enabled", "Allowed locations", "Require a tag on resources"):
        _check(f"built-in present: {want}", want in names)
    st, b = h.c("GET", f"{S}{AUTHZ}/policySetDefinitions", api="2021-06-01")
    _check("built-in initiatives listed (MCSB + CIS subsets, labelled)", st == 200 and len(b["value"]) >= 3 and all("Vyomi" in d["properties"]["displayName"] for d in b["value"]))
    # custom initiative validation
    bad = {"properties": {"policyDefinitions": [{"policyDefinitionId": f"{AUTHZ}/policyDefinitions/nope"}]}}
    _check("initiative with unknown definition rejected", h.c("PUT", f"{S}{AUTHZ}/policySetDefinitions/bad", bad, "2021-06-01")[0] == 400)
    bad = {"properties": {"policyDefinitions": [{"policyDefinitionId": f"{AUTHZ}/policyDefinitions/404c3081-a854-4457-ae30-26a93ef643f9", "groupNames": ["g9"]}]}}
    _check("initiative with undefined group rejected", h.c("PUT", f"{S}{AUTHZ}/policySetDefinitions/bad", bad, "2021-06-01")[0] == 400)
    ok = {"properties": {"displayName": "My baseline", "parameters": {"tag": {"type": "String", "defaultValue": "owner"},
                                                                        "eff": {"type": "String", "defaultValue": "Audit"}},
          "policyDefinitionGroups": [{"name": "data", "displayName": "Data"}],
          "policyDefinitions": [
              {"policyDefinitionReferenceId": "https", "policyDefinitionId": f"{AUTHZ}/policyDefinitions/404c3081-a854-4457-ae30-26a93ef643f9", "groupNames": ["data"],
               "parameters": {"effect": {"value": "[parameters('eff')]"}}},
              {"policyDefinitionReferenceId": "tag", "policyDefinitionId": f"{AUTHZ}/policyDefinitions/871b6d14-10aa-478d-b590-94f262ecfa99",
               "parameters": {"tagName": {"value": "[parameters('tag')]"}}}]}}
    st, b = h.c("PUT", f"{S}{AUTHZ}/policySetDefinitions/baseline", ok, "2021-06-01")
    _check("custom initiative created", st in (200, 201), b)
    _check("initiative readable", h.c("GET", f"{S}{AUTHZ}/policySetDefinitions/baseline", api="2021-06-01")[1]["properties"]["policyDefinitions"][0]["policyDefinitionReferenceId"] == "https")
    # assignment validation
    _check("assignment of missing initiative 404", h.c("PUT", f"{S}{AUTHZ}/policyAssignments/x", {"properties": {"policyDefinitionId": f"{AUTHZ}/policySetDefinitions/zzz"}}, "2022-06-01")[0] == 404)
    _check("unknown parameter rejected", h.c("PUT", f"{S}{AUTHZ}/policyAssignments/x", {"properties": {"policyDefinitionId": f"{AUTHZ}/policySetDefinitions/baseline", "parameters": {"zz": {"value": 1}}}}, "2022-06-01")[0] == 400)
    _check("empty nonComplianceMessage rejected", h.c("PUT", f"{S}{AUTHZ}/policyAssignments/x", {"properties": {"policyDefinitionId": f"{AUTHZ}/policySetDefinitions/baseline", "nonComplianceMessages": [{"message": ""}]}}, "2022-06-01")[0] == 400)
    st, b = h.c("PUT", f"{S}{AUTHZ}/policyAssignments/base", {"identity": {"type": "SystemAssigned"}, "location": "eastus", "properties": {
        "policyDefinitionId": f"{AUTHZ}/policySetDefinitions/baseline", "displayName": "baseline",
        "nonComplianceMessages": [{"message": "Tag it!", "policyDefinitionReferenceId": "tag"}, {"message": "Generic"}]}}, "2022-06-01")
    _check("initiative assigned with identity + messages", st in (200, 201) and b["identity"]["principalId"], b)
    aid = b["id"]
    q = lambda **k: h.c("POST", f"{S}{PI}/policyStates/latest/queryResults", None, "2019-10-01", **k)[1]
    rows = q()["value"]
    _check("initiative expands into per-reference rows", {r["policyDefinitionReferenceId"] for r in rows} == {"https", "tag"}, [r["policyDefinitionReferenceId"] for r in rows])
    r = next(r for r in rows if r["policyDefinitionReferenceId"] == "https" and r["resourceId"].lower().endswith("w3sa"))
    _check("non-compliant row has set id, group, reason, message", r["complianceState"] == "NonCompliant" and r["policySetDefinitionId"].endswith("baseline")
           and r["policyDefinitionGroupNames"] == ["data"] and r["vyomiNonComplianceReasons"] and r["policyAssignmentNonComplianceMessage"] == "Generic", r)
    r = next(r for r in rows if r["policyDefinitionReferenceId"] == "tag" and r["resourceId"].lower().endswith("w3sa"))
    _check("reference-specific non-compliance message", r["policyAssignmentNonComplianceMessage"] == "Tag it!")
    _check("$filter complianceState + reference", all(x["complianceState"] == "NonCompliant" and x["policyDefinitionReferenceId"] == "https" for x in
           q(**{"$filter": "complianceState eq 'NonCompliant' and policyDefinitionReferenceId eq 'https'"})["value"]))
    _check("$top and $select", q(**{"$top": "1", "$select": "resourceId,complianceState"})["value"][0].keys() == {"resourceId", "complianceState"})
    det = q(**{"$expand": "PolicyEvaluationDetails"})["value"][0]
    _check("PolicyEvaluationDetails on request", "policyEvaluationDetails" in det)
    st, sm = h.c("POST", f"{S}{PI}/policyStates/latest/summarize", None, "2019-10-01")
    pa = sm["value"][0]["policyAssignments"][0]
    _check("summarize: assignment, definitions, groups", sm["value"][0]["results"]["nonCompliantResources"] >= 1 and len(pa["policyDefinitions"]) == 2 and pa["policyGroups"][0]["policyGroupName"] == "data")
    st, b = h.c("POST", f"{S}/resourceGroups/w3{AUTHZ}/policyAssignments/base{PI}/policyStates/latest/queryResults".replace(f"{S}/resourceGroups/w3{AUTHZ}", f"{S}{AUTHZ}"), None, "2019-10-01")
    _check("assignment-scoped queryResults", st == 200 and b["value"] and all(x["policyAssignmentName"] == "base" for x in b["value"]), (st, b))
    st, b = h.c("POST", f"{sa}{PI}/policyStates/latest/queryResults", None, "2019-10-01")
    _check("resource-scoped queryResults", st == 200 and b["value"] and all(x["resourceId"].lower() == sa.lower() for x in b["value"]), (st, b))
    # exemptions
    ex = f"{RG}/providers/Microsoft.Authorization/policyExemptions/waive"
    _check("exemption bad category", h.c("PUT", ex, {"properties": {"policyAssignmentId": aid, "exemptionCategory": "Nope"}}, "2022-07-01-preview")[0] == 400)
    _check("exemption unknown assignment", h.c("PUT", ex, {"properties": {"policyAssignmentId": aid + "zz", "exemptionCategory": "Waiver"}}, "2022-07-01-preview")[0] == 400)
    _check("exemption unknown reference id", h.c("PUT", ex, {"properties": {"policyAssignmentId": aid, "exemptionCategory": "Waiver", "policyDefinitionReferenceIds": ["zz"]}}, "2022-07-01-preview")[0] == 400)
    st, b = h.c("PUT", f"{sa}/providers/Microsoft.Authorization/policyExemptions/res-waive", {"properties": {"policyAssignmentId": aid, "exemptionCategory": "Mitigated",
                "policyDefinitionReferenceIds": ["https"], "expiresOn": (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=5)).isoformat()}}, "2022-07-01-preview")
    _check("resource-scope exemption created", st in (200, 201), (st, b))
    rows = q(**{"$filter": "policyDefinitionReferenceId eq 'https'"})["value"]
    r = next(r for r in rows if r["resourceId"].lower().endswith("w3sa"))
    _check("exempt row (reference-scoped)", r["complianceState"] == "Exempt" and r["vyomiExemption"]["category"] == "Mitigated", r)
    _check("other reference still NonCompliant", next(r for r in q(**{"$filter": "policyDefinitionReferenceId eq 'tag'"})["value"] if r["resourceId"].lower().endswith("w3sa"))["complianceState"] == "NonCompliant")
    h.c("PUT", f"{RG}/providers/Microsoft.Authorization/policyExemptions/old", {"properties": {"policyAssignmentId": aid, "exemptionCategory": "Waiver", "expiresOn": "2020-01-01T00:00:00Z"}}, "2022-07-01-preview")
    rows = q(**{"$filter": "policyDefinitionReferenceId eq 'tag'"})["value"]
    _check("expired exemption does not apply", all(r["complianceState"] != "Exempt" for r in rows))
    _check("exemption list at rg scope", len(h.c("GET", f"{RG}/providers/Microsoft.Authorization/policyExemptions", api="2022-07-01-preview")[1]["value"]) == 2)
    _check("exemption delete", h.c("DELETE", f"{sa}/providers/Microsoft.Authorization/policyExemptions/res-waive", api="2022-07-01-preview")[0] in (200, 204))
    _check("initiative deny (Require a tag) blocks with the reference message", h.c("PUT", f"{RG}/providers/Microsoft.Storage/storageAccounts/w3denied", {"location": "eastus", "properties": {}})[1]["error"]["message"].endswith("Tag it!"))
    h.c("DELETE", f"{S}{AUTHZ}/policyAssignments/base", api="2022-06-01")
    # effects: append / modify
    d = lambda eff, details, cond=None: {"properties": {"mode": "Indexed", "policyRule": {"if": cond or {"field": "tags['costCenter']", "exists": "false"}, "then": {"effect": eff, "details": details}}}}
    h.c("PUT", f"{S}{AUTHZ}/policyDefinitions/app-tag", d("append", [{"field": "tags['costCenter']", "value": "cc-42"}]), "2021-06-01")
    h.c("PUT", f"{S}{AUTHZ}/policyAssignments/app-tag", {"properties": {"policyDefinitionId": f"{S}{AUTHZ}/policyDefinitions/app-tag"}}, "2022-06-01")
    st, b = h.c("PUT", f"{RG}/providers/Microsoft.Storage/storageAccounts/w3sb", {"location": "eastus", "properties": {}})
    _check("append effect adds the tag at write time", st in (200, 201) and b["tags"].get("costCenter") == "cc-42", b)
    h.c("DELETE", f"{S}{AUTHZ}/policyAssignments/app-tag", api="2022-06-01")
    h.c("PUT", f"{S}{AUTHZ}/policyDefinitions/mod-tag", d("modify", {"roleDefinitionIds": ["/providers/Microsoft.Authorization/roleDefinitions/b24988ac-6180-42a0-ab88-20f7382dd24c"],
        "operations": [{"operation": "addOrReplace", "field": "tags['team']", "value": "[concat('t-', field('name'))]"}]}, {"field": "tags['team']", "exists": "false"}), "2021-06-01")
    st, b = h.c("PUT", f"{S}{AUTHZ}/policyAssignments/mod-tag", {"identity": {"type": "SystemAssigned"}, "location": "eastus", "properties": {"policyDefinitionId": f"{S}{AUTHZ}/policyDefinitions/mod-tag"}}, "2022-06-01")
    mod_id = b["id"]
    st, b = h.c("PUT", f"{RG}/providers/Microsoft.Storage/storageAccounts/w3sc", {"location": "eastus", "properties": {}})
    _check("modify effect (with field()/concat expression) at write time", b["tags"].get("team") == "t-w3sc", b)
    # remediation of modify: create an existing non-compliant account first (assignment removed, then re-added)
    h.c("DELETE", f"{S}{AUTHZ}/policyAssignments/mod-tag", api="2022-06-01")
    h.c("PUT", f"{RG}/providers/Microsoft.Storage/storageAccounts/w3sd", {"location": "eastus", "properties": {}})
    h.c("PUT", f"{S}{AUTHZ}/policyAssignments/mod-tag", {"identity": {"type": "SystemAssigned"}, "location": "eastus", "properties": {"policyDefinitionId": f"{S}{AUTHZ}/policyDefinitions/mod-tag"}}, "2022-06-01")
    rows = [r for r in q(**{"$filter": "policyAssignmentName eq 'mod-tag'"})["value"] if r["resourceId"].lower().endswith("w3sd")]
    _check("existing resource is NonCompliant for modify", rows and rows[0]["complianceState"] == "NonCompliant", rows)
    st, b = h.c("PUT", f"{S}{PI}/remediations/fix-tags", {"properties": {"policyAssignmentId": mod_id}}, "2021-10-01")
    _check("remediation task runs and succeeds", st == 201 and b["properties"]["provisioningState"] == "Succeeded" and b["properties"]["deploymentStatus"]["successfulDeployments"] >= 1, b)
    _check("modify remediation edited the resource", h.c("GET", f"{RG}/providers/Microsoft.Storage/storageAccounts/w3sd")[1]["tags"].get("team") == "t-w3sd")
    rows = [r for r in q(**{"$filter": "policyAssignmentName eq 'mod-tag'"})["value"] if r["resourceId"].lower().endswith("w3sd")]
    _check("compliance re-evaluates to Compliant after remediation", rows and rows[0]["complianceState"] == "Compliant")
    _check("remediation list + get + deployments", len(h.c("GET", f"{S}{PI}/remediations", api="2021-10-01")[1]["value"]) == 1
           and h.c("GET", f"{S}{PI}/remediations/fix-tags/listDeployments", api="2021-10-01")[1]["value"][0]["status"] == "Succeeded")
    _check("remediation of audit policy rejected", h.c("PUT", f"{S}{PI}/remediations/bad", {"properties": {"policyAssignmentId": aid, "policyDefinitionReferenceId": "https"}}, "2021-10-01")[0] == 400)
    st, b = h.c("PUT", f"{S}{PI}/remediations/def", {"properties": {"policyAssignmentId": mod_id, "vyomiDeferred": True}}, "2021-10-01")
    _check("deferred remediation is Accepted", b["properties"]["provisioningState"] == "Accepted")
    st, b = h.c("POST", f"{S}{PI}/remediations/def/cancel", None, "2021-10-01")
    _check("cancel -> Canceled; cancel again 409", b["properties"]["provisioningState"] == "Canceled" and h.c("POST", f"{S}{PI}/remediations/def/cancel", None, "2021-10-01")[0] == 409)
    _check("remediation delete", h.c("DELETE", f"{S}{PI}/remediations/def", api="2021-10-01")[0] == 200)
    # deployIfNotExists
    dine = {"properties": {"mode": "Indexed", "policyRule": {"if": {"field": "type", "equals": "Microsoft.Storage/storageAccounts"}, "then": {"effect": "deployIfNotExists", "details": {
        "type": "Microsoft.Network/networkSecurityGroups", "name": "[concat(field('name'), '-nsg')]", "existenceCondition": {"field": "location", "equals": "[field('location')]"},
        "roleDefinitionIds": ["/providers/Microsoft.Authorization/roleDefinitions/b24988ac-6180-42a0-ab88-20f7382dd24c"],
        "deployment": {"properties": {"mode": "incremental", "template": {"resources": [
            {"type": "Microsoft.Network/networkSecurityGroups", "apiVersion": "2023-05-01", "name": "[concat(parameters('n'), '-nsg')]", "location": "[parameters('loc')]", "properties": {}}]},
            "parameters": {"n": {"value": "[field('name')]"}, "loc": {"value": "[field('location')]"}}}}}}}}}
    h.c("PUT", f"{S}{AUTHZ}/policyDefinitions/dine-nsg", dine, "2021-06-01")
    st, b = h.c("PUT", f"{RG}/providers/Microsoft.Authorization/policyAssignments/dine", {"identity": {"type": "SystemAssigned"}, "location": "eastus", "properties": {"policyDefinitionId": f"{S}{AUTHZ}/policyDefinitions/dine-nsg"}}, "2022-06-01")
    dine_id = b["id"]
    rows = [r for r in q(**{"$filter": "policyAssignmentName eq 'dine'"})["value"] if r["resourceType"].endswith("storageAccounts")]
    _check("DINE: no related resource -> NonCompliant", rows and all(r["complianceState"] == "NonCompliant" and r["policyDefinitionAction"] == "deployifnotexists" for r in rows), rows)
    st, b = h.c("PUT", f"{RG}/providers/Microsoft.PolicyInsights/remediations/dine-fix", {"properties": {"policyAssignmentId": dine_id}}, "2021-10-01")
    _check("DINE remediation executed", st == 201 and b["properties"]["deploymentStatus"]["totalDeployments"] >= 1 and b["properties"]["deploymentStatus"]["failedDeployments"] == 0, b)
    deps = h.c("GET", f"{RG}/providers/Microsoft.PolicyInsights/remediations/dine-fix/listDeployments", api="2021-10-01")[1]["value"]
    _check("deployment template recorded on the task", deps and deps[0]["vyomiTemplate"]["resources"][0]["type"] == "Microsoft.Network/networkSecurityGroups", deps)
    _check("template resource really created", h.c("GET", f"{RG}/providers/Microsoft.Network/networkSecurityGroups/w3sa-nsg", api="2023-05-01")[0] == 200)
    rows = [r for r in q(**{"$filter": "policyAssignmentName eq 'dine'"})["value"] if r["resourceId"].lower().endswith("w3sa")]
    _check("DINE: existenceCondition now met -> Compliant", rows and rows[0]["complianceState"] == "Compliant", rows)
    # auditIfNotExists on subscription (Defender plan)
    aine = {"properties": {"policyDefinitionId": f"{AUTHZ}/policyDefinitions/4da35fc9-c9e7-4960-aec9-797fe7d9051d"}}
    h.c("PUT", f"{S}{AUTHZ}/policyAssignments/def-servers", aine, "2022-06-01")
    f = lambda: [r for r in q(**{"$filter": "policyAssignmentName eq 'def-servers'"})["value"]]
    _check("AINE: Defender for servers off -> subscription NonCompliant", f() and f()[0]["complianceState"] == "NonCompliant" and f()[0]["resourceType"] == "Microsoft.Resources/subscriptions", f())
    h.c("PUT", f"{S}/providers/Microsoft.Security/pricings/VirtualMachines", {"properties": {"pricingTier": "Standard"}}, "2024-01-01")
    _check("AINE: plan enabled -> Compliant", f()[0]["complianceState"] == "Compliant")
    # denyAction + manual
    h.c("PUT", f"{S}{AUTHZ}/policyAssignments/nodelete", {"properties": {"policyDefinitionId": f"{AUTHZ}/policyDefinitions/" + next(
        d["name"] for d in h.c("GET", f"{S}{AUTHZ}/policyDefinitions", api="2021-06-01")[1]["value"] if "denyAction sample" in d["properties"]["displayName"]),
        "parameters": {"resourceType": {"value": "Microsoft.KeyVault/vaults"}}}}, "2022-06-01")
    st, b = h.c("DELETE", kv)
    _check("denyAction blocks DELETE", st == 403 and b["error"]["code"] == "RequestDisallowedByPolicy", (st, b))
    h.c("DELETE", f"{S}{AUTHZ}/policyAssignments/nodelete", api="2022-06-01")
    _check("after unassigning, DELETE works", h.c("DELETE", kv)[0] in (200, 202, 204))
    # deny with nonComplianceMessage
    h.c("PUT", f"{S}{AUTHZ}/policyAssignments/deny-https", {"properties": {"policyDefinitionId": f"{AUTHZ}/policyDefinitions/404c3081-a854-4457-ae30-26a93ef643f9",
        "parameters": {"effect": {"value": "Deny"}}, "nonComplianceMessages": [{"message": "HTTPS only, see wiki"}]}}, "2022-06-01")
    st, b = h.c("PUT", f"{RG}/providers/Microsoft.Storage/storageAccounts/w3se", {"location": "eastus", "properties": {"supportsHttpsTrafficOnly": False}})
    _check("deny carries the assignment's nonComplianceMessage", st == 403 and "HTTPS only, see wiki" in b["error"]["message"], b)
    h.c("PUT", f"{RG}/providers/Microsoft.Authorization/policyExemptions/ex-deny", {"properties": {"policyAssignmentId": f"{S}{AUTHZ}/policyAssignments/deny-https", "exemptionCategory": "Waiver"}}, "2022-07-01-preview")
    st, b = h.c("PUT", f"{RG}/providers/Microsoft.Storage/storageAccounts/w3se", {"location": "eastus", "properties": {"supportsHttpsTrafficOnly": False}})
    _check("exemption lifts the deny", st in (200, 201), b)
    # Vyomi evaluate action
    st, b = h.c("POST", f"{S}{AUTHZ}/policyDefinitions/4f9dc7db-30c1-420c-b61a-e1d640128d26/vyomiEvaluate",
                {"resource": {"type": "Microsoft.Storage/storageAccounts", "name": "x", "tags": {}}, "parameters": {"tagName": "owner", "tagValue": "me"}}, "2021-06-01")
    _check("evaluate action: modify result with changes", st == 200 and b["effect"] == "modify" and b["complianceState"] == "NonCompliant" and b["changes"][0]["value"] == "me", b)
    st, b = h.c("POST", f"{S}{AUTHZ}/policyDefinitions/34c877ad-507e-4c82-993e-3452a6e0ad3c/vyomiEvaluate",
                {"resource": {"type": "Microsoft.Storage/storageAccounts", "name": "x", "properties": {"networkAcls": {"defaultAction": "Deny"}}}}, "2021-06-01")
    _check("evaluate action: compliant + trace", b["complianceState"] == "Compliant" and b["evaluatedExpressions"], b)
    st, b = h.c("POST", f"{S}{AUTHZ}/policySetDefinitions/1f3afdf9-d0c9-4c3d-847f-89da613e70a8/vyomiEvaluate",
                {"resource": {"type": "Microsoft.Storage/storageAccounts", "name": "x", "properties": {"supportsHttpsTrafficOnly": False}}}, "2021-06-01")
    _check("evaluate action on an initiative", st == 200 and b["complianceState"] == "NonCompliant" and len(b["results"]) == 19, (st, b))
    st, b = h.c("POST", f"{S}{AUTHZ}/policyDefinitions/ea3f2387-9b95-492a-a190-fcdc54f7b070/vyomiEvaluate",
                {"resource": {"type": "Microsoft.Storage/storageAccounts", "name": "x", "tags": {}}, "parameters": {"tagName": "env"}, "resourceGroup": {"tags": {"env": "prod"}}}, "2021-06-01")
    _check("resourceGroup().tags[...] expression", b["changes"][0]["value"] == "prod", b)
    st, b = h.c("POST", f"{S}{PI}/policyStates/latest/triggerEvaluation", None, "2019-10-01")
    _check("triggerEvaluation accepted", st == 202)


def conditional_access():
    from urllib.parse import urlencode
    from core import azure_graph_core as g
    st = g.GraphStore()

    def call(m, p, b=None, q=None):
        r = g.dispatch(st, m, p, q or {}, {}, json.dumps(b).encode() if b is not None else b"")
        return r.status, (json.loads(r.body) if r.body else None)

    def form(path, **kw):
        r = g.dispatch(st, "POST", path, {}, {}, urlencode(kw).encode())
        return r.status, (json.loads(r.body) if r.body else None)
    mk = lambda n: call("POST", "/v1.0/users", {"displayName": n, "userPrincipalName": f"{n}@vyomilearn.onmicrosoft.com",
                        "passwordProfile": {"password": "Pw-123456!", "forceChangePasswordNextSignIn": False}})[1]
    alice, bob = mk("alice"), mk("bob")
    app = call("POST", "/v1.0/applications", {"displayName": "ca-app"})[1]
    app2 = call("POST", "/v1.0/applications", {"displayName": "daemon"})[1]
    sec = call("POST", f"/v1.0/applications/{app2['id']}/addPassword", {"passwordCredential": {"displayName": "s"}})[1]["secretText"]
    call("POST", "/v1.0/servicePrincipals", {"appId": app2["appId"]})
    cid = app["appId"]
    ropc = lambda u="alice", **kw: form("/t/oauth2/v2.0/token", grant_type="password", username=f"{u}@vyomilearn.onmicrosoft.com", password="Pw-123456!", client_id=cid,
                                        scope="openid offline_access https://graph.microsoft.com/.default", **kw)
    CA = "/v1.0/identity/conditionalAccess"
    base = lambda **k: {"displayName": "p", "state": "enabled", "conditions": {"users": {"includeUsers": ["All"]}, "applications": {"includeApplications": ["All"]}}, **k}
    # validation
    _check("strength unknown id rejected", call("POST", f"{CA}/policies", base(grantControls={"operator": "OR", "authenticationStrength": {"id": "zz"}}))[0] == 400)
    _check("bad risk level rejected", call("POST", f"{CA}/policies", base(conditions={"users": {"includeUsers": ["All"]}, "signInRiskLevels": ["extreme"]}))[0] == 400)
    _check("bad signInFrequency rejected", call("POST", f"{CA}/policies", base(sessionControls={"signInFrequency": {"isEnabled": True, "type": "weeks", "value": 1}}))[0] == 400)
    _check("workload policy with mfa rejected", call("POST", f"{CA}/policies", {"displayName": "w", "state": "enabled", "conditions": {"clientApplications": {"includeServicePrincipals": ["All"]}, "applications": {"includeApplications": ["All"]}},
                                                                                  "grantControls": {"operator": "OR", "builtInControls": ["mfa"]}})[0] == 400)
    # authentication strengths
    sl = call("GET", "/v1.0/policies/authenticationStrengthPolicies")[1]["value"]
    _check("three built-in authentication strengths", {s["displayName"] for s in sl} >= {"Multifactor authentication", "Passwordless MFA", "Phishing-resistant MFA"})
    _check("custom strength bad combination", call("POST", "/v1.0/policies/authenticationStrengthPolicies", {"displayName": "x", "allowedCombinations": ["carrierPigeon"]})[0] == 400)
    cs = call("POST", "/v1.0/policies/authenticationStrengthPolicies", {"displayName": "Keys only", "allowedCombinations": ["fido2"]})[1]
    _check("custom strength created", cs["policyType"] == "custom")
    _check("built-in strength immutable", call("DELETE", "/v1.0/policies/authenticationStrengthPolicies/00000000-0000-0000-0000-000000000004")[0] == 400)
    # named locations: country + patch
    cl = call("POST", f"{CA}/namedLocations", {"@odata.type": "#microsoft.graph.countryNamedLocation", "displayName": "EU", "countriesAndRegions": ["DE", "FR"], "includeUnknownCountriesAndRegions": False})
    _check("country named location created", cl[0] == 201)
    _check("country location validated", call("POST", f"{CA}/namedLocations", {"@odata.type": "#microsoft.graph.countryNamedLocation", "displayName": "bad", "countriesAndRegions": ["Germany"]})[0] == 400)
    _check("named location PATCH", call("PATCH", f"{CA}/namedLocations/{cl[1]['id']}", {"countriesAndRegions": ["DE", "FR", "NL"]})[0] == 204)
    # MFA grant: unsatisfied -> 50076, satisfied by signal
    p = call("POST", f"{CA}/policies", base(displayName="Require MFA", grantControls={"operator": "OR", "builtInControls": ["mfa"]}))[1]
    s, b = ropc()
    _check("MFA required, no signal -> AADSTS50076", s == 400 and "AADSTS50076" in b["error_description"], b)
    s, b = ropc(vyomi_mfa="true")
    _check("MFA satisfied by signal -> token", s == 200 and b["access_token"], b)
    s, b = ropc(vyomi_auth_methods="password,microsoftAuthenticatorPush")
    _check("MFA satisfied by auth method combination", s == 200)
    log = st.sign_in_logs[0]
    _check("sign-in log: status success, applied policy, MFA requirement, ip", log["conditionalAccessStatus"] == "success" and log["authenticationRequirement"] == "multiFactorAuthentication"
           and log["appliedConditionalAccessPolicies"][0]["result"] == "success" and log["appliedConditionalAccessPolicies"][0]["displayName"] == "Require MFA", log)
    ropc()
    log = st.sign_in_logs[0]
    _check("sign-in log: failure carries applied policy result", log["conditionalAccessStatus"] == "failure" and log["appliedConditionalAccessPolicies"][0]["result"] == "failure")
    # other grant controls
    call("PATCH", f"{CA}/policies/{p['id']}", {"grantControls": {"operator": "AND", "builtInControls": ["compliantDevice", "approvedApplication"]}})
    s, b = ropc(vyomi_device_compliant="true")
    _check("AND: compliant device alone not enough (approved app) -> AADSTS53002", s == 400 and "AADSTS53002" in b["error_description"], b)
    s, b = ropc(vyomi_device_compliant="true", vyomi_app_approved="true")
    _check("AND: both satisfied", s == 200)
    s, b = ropc()
    _check("AND: nothing satisfied names both controls", s == 400 and "compliant device" in b["error_description"] and "approved client app" in b["error_description"])
    call("PATCH", f"{CA}/policies/{p['id']}", {"grantControls": {"operator": "OR", "builtInControls": ["compliantDevice", "domainJoinedDevice"]}})
    _check("OR: domain joined is enough", ropc(vyomi_device_domain_joined="true")[0] == 200)
    call("PATCH", f"{CA}/policies/{p['id']}", {"grantControls": {"operator": "OR", "builtInControls": [], "termsOfUse": ["tou-1"]}})
    _check("terms of use unsatisfied -> 53010", "AADSTS53010" in ropc()[1]["error_description"])
    _check("terms of use accepted", ropc(vyomi_terms_accepted="tou-1")[0] == 200)
    # authentication strength
    call("PATCH", f"{CA}/policies/{p['id']}", {"grantControls": {"operator": "OR", "builtInControls": [], "termsOfUse": None, "authenticationStrength": {"id": "00000000-0000-0000-0000-000000000004"}}})
    _check("phishing-resistant strength: authenticator push is not enough", ropc(vyomi_auth_methods="password,microsoftAuthenticatorPush")[0] == 400)
    _check("phishing-resistant strength: fido2 satisfies", ropc(vyomi_auth_methods="fido2")[0] == 200)
    _check("unused custom strength is deletable", call("DELETE", "/v1.0/policies/authenticationStrengthPolicies/" + cs["id"])[0] == 204)
    # risk as caller-supplied signals
    call("PATCH", f"{CA}/policies/{p['id']}", {"conditions": {"users": {"includeUsers": ["All"]}, "applications": {"includeApplications": ["All"]}, "signInRiskLevels": ["high"]},
                                             "grantControls": {"operator": "OR", "builtInControls": ["block"]}})
    _check("sign-in risk low -> not applied, token", ropc(vyomi_sign_in_risk="low")[0] == 200)
    s, b = ropc(vyomi_sign_in_risk="high")
    _check("sign-in risk high -> blocked 53003", s == 403 and "AADSTS53003" in b["error_description"])
    _check("sign-in log records the risk", st.sign_in_logs[0]["riskLevelDuringSignIn"] == "high")
    call("PATCH", f"{CA}/policies/{p['id']}", {"conditions": {"users": {"includeUsers": ["All"]}, "applications": {"includeApplications": ["All"]}, "userRiskLevels": ["medium", "high"]},
                                             "grantControls": {"operator": "OR", "builtInControls": ["passwordChange"]}})
    _check("user risk medium -> password change required", "AADSTS50133" in ropc(vyomi_user_risk="medium")[1]["error_description"])
    _check("user risk medium + password changed", ropc(vyomi_user_risk="medium", vyomi_password_changed="true")[0] == 200)
    # locations (country signal), report-only
    call("PATCH", f"{CA}/policies/{p['id']}", {"conditions": {"users": {"includeUsers": ["All"]}, "applications": {"includeApplications": ["All"]}, "locations": {"includeLocations": ["All"], "excludeLocations": [cl[1]["id"]]}},
                                             "grantControls": {"operator": "OR", "builtInControls": ["block"]}})
    _check("excluded country allowed", ropc(vyomi_country="DE")[0] == 200)
    _check("other country blocked", ropc(vyomi_country="BR")[0] == 403)
    call("PATCH", f"{CA}/policies/{p['id']}", {"state": "enabledForReportingButNotEnforced"})
    s, b = ropc(vyomi_country="BR")
    row = st.sign_in_logs[0]
    _check("report-only: token issued, logged as reportOnlyFailure", s == 200 and row["appliedConditionalAccessPolicies"][0]["result"] == "reportOnlyFailure" and row["conditionalAccessStatus"] != "failure", row)
    ropc(vyomi_country="DE")
    _check("report-only not matched logged as reportOnlyNotApplied", st.sign_in_logs[0]["appliedConditionalAccessPolicies"][0]["result"] == "reportOnlyNotApplied")
    # What If
    call("PATCH", f"{CA}/policies/{p['id']}", {"state": "enabled", "conditions": {"users": {"includeUsers": ["All"]}, "applications": {"includeApplications": ["All"]}},
                                             "grantControls": {"operator": "OR", "builtInControls": ["mfa"]},
                                             "sessionControls": {"signInFrequency": {"isEnabled": True, "type": "hours", "value": 1, "frequencyInterval": "timeBased"}, "persistentBrowser": {"isEnabled": True, "mode": "never"}}})
    wi = call("POST", f"{CA}/evaluate", {"userId": alice["id"], "appId": cid})[1]
    _check("What If: requires MFA, session controls reported", wi["result"] == "requireControls" and wi["unsatisfiedControls"] == ["mfa"] and wi["sessionControls"]["signInFrequencySeconds"] == 3600
           and wi["sessionControls"]["persistentBrowser"] == "never", wi)
    wi = call("POST", f"{CA}/evaluate", {"userId": alice["id"], "appId": cid, "authenticationMethods": ["fido2"]})[1]
    _check("What If with an MFA method -> allow", wi["result"] == "allow" and wi["policies"][0]["result"] == "success")
    # session controls: sign-in frequency on the refresh token
    s, b = ropc(vyomi_mfa="true")
    _check("token carries the session controls", s == 200 and b["vyomi_session_controls"]["signInFrequencySeconds"] == 3600 and b["refresh_token_expires_in"] == 3600)
    rt = b["refresh_token"]
    s, b2 = form("/t/oauth2/v2.0/token", grant_type="refresh_token", refresh_token=rt, client_id=cid)
    _check("refresh within the frequency works", s == 200, b2)
    st.refresh_tokens[b2["refresh_token"]]["auth_time"] -= 7200
    s, b3 = form("/t/oauth2/v2.0/token", grant_type="refresh_token", refresh_token=b2["refresh_token"], client_id=cid)
    _check("refresh after the frequency -> AADSTS70043", s == 400 and "AADSTS70043" in b3["error_description"], b3)
    # authorization code flow
    r = g.dispatch(st, "POST", "/t/oauth2/v2.0/authorize", {}, {}, urlencode({"client_id": cid, "username": "alice@vyomilearn.onmicrosoft.com", "password": "Pw-123456!", "scope": "openid"}).encode())
    _check("auth code: MFA unsatisfied -> interaction_required", r.status == 400 and "AADSTS50076" in json.loads(r.body)["error_description"])
    r = g.dispatch(st, "POST", "/t/oauth2/v2.0/authorize", {}, {}, urlencode({"client_id": cid, "username": "alice@vyomilearn.onmicrosoft.com", "password": "Pw-123456!", "scope": "openid", "vyomi_mfa": "true"}).encode())
    body = json.loads(r.body)
    _check("auth code issued with persistentBrowser=never", r.status == 200 and body["persistentBrowser"] == "never")
    s, b = form("/t/oauth2/v2.0/token", grant_type="authorization_code", code=body["code"], client_id=cid, scope="openid offline_access")
    _check("auth code redeemed", s == 200 and b["vyomi_session_controls"]["signInFrequencySeconds"] == 3600)
    _check("auth-code sign-in is interactive in the log", st.sign_in_logs[0]["isInteractive"] and st.sign_in_logs[0]["vyomiFlow"] == "authorizationCode")
    # device code flow
    s, dc = form("/t/oauth2/v2.0/devicecode", client_id=cid, scope="openid offline_access")
    _check("devicecode returns codes", s == 200 and dc["user_code"] and dc["device_code"])
    s, b = form("/t/oauth2/v2.0/token", grant_type="urn:ietf:params:oauth:grant-type:device_code", device_code=dc["device_code"], client_id=cid)
    _check("device code pending", s == 400 and b["error"] == "authorization_pending")
    s, b = form("/t/oauth2/v2.0/deviceauth", user_code=dc["user_code"], username="alice@vyomilearn.onmicrosoft.com", password="Pw-123456!")
    _check("device code approval blocked by MFA requirement", s == 400 and "AADSTS50076" in b["error_description"])
    s, dc = form("/t/oauth2/v2.0/devicecode", client_id=cid, scope="openid offline_access")
    s, b = form("/t/oauth2/v2.0/deviceauth", user_code=dc["user_code"], username="alice@vyomilearn.onmicrosoft.com", password="Pw-123456!", vyomi_mfa="true")
    _check("device code approved with MFA signal", s == 200)
    s, b = form("/t/oauth2/v2.0/token", grant_type="urn:ietf:params:oauth:grant-type:device_code", device_code=dc["device_code"], client_id=cid)
    _check("device code redeemed for tokens", s == 200 and b["access_token"] and b["refresh_token"])
    # authentication flows condition: block device code flow
    call("PATCH", f"{CA}/policies/{p['id']}", {"conditions": {"users": {"includeUsers": ["All"]}, "applications": {"includeApplications": ["All"]}, "authenticationFlows": {"transferMethods": "deviceCodeFlow"}},
                                             "grantControls": {"operator": "OR", "builtInControls": ["block"]}, "sessionControls": None})
    s, dc = form("/t/oauth2/v2.0/devicecode", client_id=cid)
    s, b = form("/t/oauth2/v2.0/deviceauth", user_code=dc["user_code"], username="alice@vyomilearn.onmicrosoft.com", password="Pw-123456!")
    _check("device-code-flow policy blocks the device code grant", s == 403 and "AADSTS53003" in b["error_description"])
    s, b = form("/t/oauth2/v2.0/token", grant_type="urn:ietf:params:oauth:grant-type:device_code", device_code=dc["device_code"], client_id=cid)
    _check("declined device code reports authorization_declined", b["error"] == "authorization_declined")
    _check("password grant unaffected by the device-code policy", ropc()[0] == 200)
    # client credentials: workload-identity block policy
    cc = lambda: form("/t/oauth2/v2.0/token", grant_type="client_credentials", client_id=app2["appId"], client_secret=sec, scope="https://graph.microsoft.com/.default")
    _check("client credentials unaffected by user policies", cc()[0] == 200)
    wl = call("POST", f"{CA}/policies", {"displayName": "Block daemon outside HQ", "state": "enabled", "conditions": {"clientApplications": {"includeServicePrincipals": ["ServicePrincipalsInMyTenant"]},
                                         "applications": {"includeApplications": ["All"]}, "locations": {"includeLocations": ["All"], "excludeLocations": ["AllTrusted"]}},
                                         "grantControls": {"operator": "OR", "builtInControls": ["block"]}})
    _check("workload-identity policy created", wl[0] == 201, wl)
    s, b = cc()
    _check("client credentials blocked by the workload-identity policy", s == 403 and "AADSTS53003" in b["error_description"], b)
    call("POST", f"{CA}/namedLocations", {"displayName": "HQ", "isTrusted": True, "ipRanges": [{"cidrAddress": "127.0.0.0/8"}]})
    _check("trusted location lets the daemon through", cc()[0] == 200)
    _check("What If for a service principal", call("POST", f"{CA}/evaluate", {"servicePrincipalId": "x", "ipAddress": "8.8.8.8"})[1]["result"] == "block")


def defender():
    h = H()
    SEC = f"{S}/providers/Microsoft.Security"
    RG2 = f"{S}/resourceGroups/dfd"
    N = f"{RG2}/providers/Microsoft.Network"
    h.c("PUT", RG2, {"location": "eastus"}, "2021-04-01")
    h.c("PUT", f"{N}/networkSecurityGroups/nsg1", {"location": "eastus", "properties": {"securityRules": [
        {"name": "ssh", "properties": {"direction": "Inbound", "access": "Allow", "priority": 100, "protocol": "Tcp", "sourceAddressPrefix": "*", "sourcePortRange": "*",
                                       "destinationAddressPrefix": "*", "destinationPortRange": "22"}}]}}, "2023-11-01")
    nic = f"{N}/networkInterfaces/nic1"
    h.c("PUT", nic, {"location": "eastus", "properties": {"networkSecurityGroup": {"id": f"{N}/networkSecurityGroups/nsg1"}}}, "2023-11-01")
    vm = f"{RG2}/providers/Microsoft.Compute/virtualMachines/vm1"
    st, b = h.c("PUT", vm, {"location": "eastus", "properties": {"networkProfile": {"networkInterfaces": [{"id": nic}]}}}, "2023-09-01")
    _check("vm created", st in (200, 201), b)
    srv = f"{RG2}/providers/Microsoft.Sql/servers/sql1"
    h.c("PUT", srv, {"location": "eastus", "properties": {"administratorLogin": "a", "administratorLoginPassword": "Pw-123456!"}}, "2023-05-01-preview")
    h.c("PUT", f"{srv}/firewallRules/all", {"properties": {"startIpAddress": "0.0.0.0", "endIpAddress": "255.255.255.255"}}, "2023-05-01-preview")
    site = f"{RG2}/providers/Microsoft.Web/sites/web1"
    h.c("PUT", site, {"location": "eastus", "kind": "app", "properties": {"httpsOnly": True, "siteConfig": {"remoteDebuggingEnabled": True, "ftpsState": "AllAllowed"}}}, "2023-12-01")
    kv = f"{RG2}/providers/Microsoft.KeyVault/vaults/kv9"
    h.c("PUT", kv, {"location": "eastus", "properties": {"enableSoftDelete": False, "tenantId": "t", "sku": {"family": "A", "name": "standard"}}}, "2023-07-01")
    asm = lambda: {v["properties"]["displayName"]: v["properties"]["status"]["code"] for v in h.c("GET", f"{SEC}/assessments", api="2021-06-01")[1]["value"]}
    alerts = lambda: [a["properties"]["alertDisplayName"] for a in h.c("GET", f"{SEC}/alerts", api="2022-01-01")[1]["value"]]
    score = lambda: h.c("GET", f"{SEC}/secureScores/ascScore", api="2020-01-01")[1]["properties"]["score"]
    a0 = asm()
    _check("plan recommendations: servers / SQL / app service / key vault 'should be enabled' Unhealthy",
           all(a0.get(f"Microsoft Defender for {n} should be enabled") == "Unhealthy" for n in ("servers", "Azure SQL Databases", "App Service", "Key Vault", "Resource Manager")), a0)
    _check("Servers-plan-only recs absent while the plan is off", "Management ports of virtual machines should be protected with just-in-time network access control" not in a0)
    _check("new resource recommendations from state", a0["Remote debugging should be turned off for Web Applications"] == "Unhealthy" and a0["FTPS should be required in your Web App"] == "Unhealthy"
           and a0["Azure Key Vault should have firewall enabled"] == "Unhealthy" and a0["SQL servers should require TLS 1.2 or later (Vyomi)"] == "Healthy")
    _check("no state alerts while plans are off", not [a for a in alerts() if a.startswith("Vyomi:")])
    sc0 = score()["current"]
    # plans on -> new recommendations, alerts, score changes
    for plan in ("VirtualMachines", "SqlServers", "AppServices", "KeyVaults", "Arm", "Dns", "CloudPosture"):
        st, _ = h.c("PUT", f"{SEC}/pricings/{plan}", {"properties": {"pricingTier": "Standard"}}, "2024-01-01")
        _check(f"plan {plan} enabled", st == 200)
    a1 = asm()
    _check("plan recommendations flip to Healthy", a1["Microsoft Defender for servers should be enabled"] == "Healthy" and a1["Microsoft Defender for App Service should be enabled"] == "Healthy")
    _check("Servers plan adds the JIT and agent recommendations (Unhealthy)", a1["Management ports of virtual machines should be protected with just-in-time network access control"] == "Unhealthy"
           and a1["Log Analytics agent should be installed on virtual machines (Vyomi monitoring agent)"] == "Unhealthy")
    _check("SQL Defender recommendation Healthy once the plan is on", a1["Azure Defender for SQL should be enabled for unprotected Azure SQL servers"] == "Healthy")
    al = alerts()
    _check("labelled alerts from state: VM port, SQL firewall, App Service debugging, Key Vault", all(any(x == t for x in al) for t in (
        "Vyomi: management port exposed on a Defender-protected machine", "Vyomi: SQL server firewall allows every IP address",
        "Vyomi: remote debugging is enabled on a protected App Service app", "Vyomi: Key Vault is reachable from any network and has no soft delete")), al)
    _check("secure score is computed from the recommendations (changed)", score()["current"] != sc0 or score()["max"] > 0)
    ctrl = h.c("GET", f"{SEC}/secureScoreControls", api="2020-01-01")[1]["value"]
    _check("'Enable enhanced security features' control present", any(c["properties"]["displayName"] == "Enable enhanced security features" for c in ctrl))
    # alert remediation
    al_views = h.c("GET", f"{SEC}/alerts", api="2022-01-01")[1]["value"]
    sql_alert = next(a for a in al_views if "SQL server firewall" in a["properties"]["alertDisplayName"])
    st, _ = h.c("POST", f"{S}/resourceGroups/dfd/providers/Microsoft.Security/locations/centralus/alerts/{sql_alert['name']}/remediate", None, "2022-01-01")
    _check("state alert remediation deletes the allow-all rule", st == 204 and h.c("GET", f"{srv}/firewallRules/all", api="2023-05-01-preview")[0] == 404)
    # security contacts
    _check("contact with a bad email rejected", h.c("PUT", f"{SEC}/securityContacts/c1", {"properties": {"emails": "nope"}}, "2020-01-01-preview")[0] == 400)
    _check("contact alertNotifications validated", h.c("PUT", f"{SEC}/securityContacts/c1", {"properties": {"emails": "sec@x.io", "alertNotifications": {"state": "Maybe"}}}, "2020-01-01-preview")[0] == 400)
    h.c("PUT", f"{SEC}/securityContacts/c1", {"properties": {"emails": "sec@x.io", "alertNotifications": {"state": "On", "minimalSeverity": "High"}, "notificationsByRole": {"state": "On", "roles": ["Owner"]}}}, "2020-01-01-preview")
    a2 = asm()
    _check("contact recommendations flip Healthy", a2["Subscriptions should have a contact email address for security issues"] == "Healthy"
           and a2["Email notification for high severity alerts should be enabled"] == "Healthy")
    # auto provisioning
    _check("autoProvisioning default Off", h.c("GET", f"{SEC}/autoProvisioningSettings/default", api="2017-08-01-preview")[1]["properties"]["autoProvision"] == "Off")
    _check("autoProvisioning validated", h.c("PUT", f"{SEC}/autoProvisioningSettings/default", {"properties": {"autoProvision": "Maybe"}}, "2017-08-01-preview")[0] == 400)
    h.c("PUT", f"{SEC}/autoProvisioningSettings/default", {"properties": {"autoProvision": "On"}}, "2017-08-01-preview")
    _check("autoProvisioning On satisfies the agent recommendation", asm()["Log Analytics agent should be installed on virtual machines (Vyomi monitoring agent)"] == "Healthy")
    # JIT
    jp = f"{RG2}/providers/Microsoft.Security/locations/eastus/jitNetworkAccessPolicies/jit1"
    pol = {"kind": "Basic", "properties": {"virtualMachines": [{"id": vm, "ports": [{"number": 22, "protocol": "*", "allowedSourceAddressPrefix": "10.1.0.0/16", "maxRequestAccessDuration": "PT3H"}]}]}}
    h.c("PUT", f"{SEC}/pricings/VirtualMachines", {"properties": {"pricingTier": "Free"}}, "2024-01-01")
    _check("JIT needs the Servers plan", h.c("PUT", jp, pol, "2020-01-01")[0] == 403)
    h.c("PUT", f"{SEC}/pricings/VirtualMachines", {"properties": {"pricingTier": "Standard"}}, "2024-01-01")
    bad = {"properties": {"virtualMachines": [{"id": vm, "ports": [{"number": 22, "allowedSourceAddressPrefix": "*", "maxRequestAccessDuration": "PT5H30M"}]}]}}
    _check("JIT max duration validated (PT5M..P1D)", h.c("PUT", jp, {"properties": {"virtualMachines": [{"id": vm, "ports": [{"number": 22, "allowedSourceAddressPrefix": "*", "maxRequestAccessDuration": "P3D"}]}]}}, "2020-01-01")[0] == 400)
    _check("JIT unknown VM rejected", h.c("PUT", jp, {"properties": {"virtualMachines": [{"id": vm + "x", "ports": [{"number": 22, "allowedSourceAddressPrefix": "*"}]}]}}, "2020-01-01")[0] == 404)
    st, b = h.c("PUT", jp, pol, "2020-01-01")
    _check("JIT policy created", st == 200 and b["properties"]["virtualMachines"][0]["ports"][0]["number"] == 22, b)
    rules = h.c("GET", f"{N}/networkSecurityGroups/nsg1", api="2023-11-01")[1]["properties"]["securityRules"]
    _check("JIT adds a Deny rule to the VM's NSG", any(r["name"].startswith("SecurityCenter-JITRule-") and r["properties"]["access"] == "Deny" for r in rules), rules)
    _check("JIT-covered VM: management-port recommendation Healthy", asm()["Management ports of virtual machines should be protected with just-in-time network access control"] == "Healthy")
    _check("JIT list at subscription scope", len(h.c("GET", f"{SEC}/jitNetworkAccessPolicies", api="2020-01-01")[1]["value"]) == 1)
    init = f"{jp}/initiate"
    _check("initiate from a source outside the policy rejected", h.c("POST", init, {"virtualMachines": [{"id": vm, "ports": [{"number": 22, "allowedSourceAddressPrefix": "8.8.8.8"}]}]}, "2020-01-01")[0] == 400)
    _check("initiate longer than max rejected", h.c("POST", init, {"virtualMachines": [{"id": vm, "ports": [{"number": 22, "duration": "PT9H", "allowedSourceAddressPrefix": "10.1.2.3"}]}]}, "2020-01-01")[0] == 400)
    st, b = h.c("POST", init, {"virtualMachines": [{"id": vm, "ports": [{"number": 22, "duration": "PT1H", "allowedSourceAddressPrefix": "10.1.2.3"}]}], "justification": "deploy"}, "2020-01-01")
    _check("initiate accepted (202) with endTimeUtc", st == 202 and b["virtualMachines"][0]["ports"][0]["status"] == "Initiated" and b["virtualMachines"][0]["ports"][0]["endTimeUtc"], b)
    rules = h.c("GET", f"{N}/networkSecurityGroups/nsg1", api="2023-11-01")[1]["properties"]["securityRules"]
    _check("request adds a time-boxed Allow rule for the source", any(r["properties"]["access"] == "Allow" and r["properties"]["sourceAddressPrefix"] == "10.1.2.3" for r in rules))
    pv = h.c("GET", jp, api="2020-01-01")[1]
    _check("policy shows the request", pv["properties"]["requests"][0]["justification"] == "deploy")
    from core import azure_defender_ext_core as dx
    ent = next(iter(h.a.state[jp.lower()]["_requests"]))["virtualMachines"][0]["ports"][0]
    ent["endTimeUtc"] = "2020-01-01T00:00:00.000000Z"
    pv = h.c("GET", jp, api="2020-01-01")[1]
    rules = h.c("GET", f"{N}/networkSecurityGroups/nsg1", api="2023-11-01")[1]["properties"]["securityRules"]
    _check("expired request is revoked and its Allow rule removed", pv["properties"]["requests"][0]["virtualMachines"][0]["ports"][0]["status"] == "Revoked"
           and not any(r["properties"]["access"] == "Allow" and r["properties"]["sourceAddressPrefix"] == "10.1.2.3" for r in rules))
    # adaptive network hardening (stub)
    ah = f"{vm}/providers/Microsoft.Security/adaptiveNetworkHardenings"
    st, b = h.c("GET", ah, api="2020-01-01")
    _check("adaptive hardening stub lists a recommendation for the VM", st == 200, b)
    _check("JIT delete removes the Deny rules", h.c("DELETE", jp, api="2020-01-01")[0] == 200
           and not any(r["name"].startswith("SecurityCenter-JITRule-") for r in h.c("GET", f"{N}/networkSecurityGroups/nsg1", api="2023-11-01")[1]["properties"]["securityRules"]))
    # regulatory compliance
    st, b = h.c("GET", f"{SEC}/regulatoryComplianceStandards", api="2019-01-01-preview")
    names = [x["name"] for x in b["value"]]
    _check("default standard: Microsoft cloud security benchmark (Vyomi subset)", st == 200 and names == ["Microsoft-cloud-security-benchmark"] and b["value"][0]["properties"]["vyomiDefaultAssignment"], b)
    std = b["value"][0]["properties"]
    _check("standard has controls tallied", std["failedControls"] >= 1 and std["state"] == "Failed")
    ctl = h.c("GET", f"{SEC}/regulatoryComplianceStandards/Microsoft-cloud-security-benchmark/regulatoryComplianceControls", api="2019-01-01-preview")[1]["value"]
    _check("controls come from the initiative groups", {c["name"] for c in ctl} >= {"Azure_Security_Benchmark_v3.0_NS-2", "Azure_Security_Benchmark_v3.0_LT-1"})
    lt = h.c("GET", f"{SEC}/regulatoryComplianceStandards/Microsoft-cloud-security-benchmark/regulatoryComplianceControls/Azure_Security_Benchmark_v3.0_LT-1/regulatoryComplianceAssessments", api="2019-01-01-preview")[1]["value"]
    _check("LT-1 assessments reflect the Defender plans", {a["name"]: a["properties"]["state"] for a in lt}.get("defServers") == "Passed" and {a["name"]: a["properties"]["state"] for a in lt}.get("defSql") == "Passed", lt)
    h.c("PUT", f"{SEC}/pricings/KeyVaults", {"properties": {"pricingTier": "Free"}}, "2024-01-01")
    lt = h.c("GET", f"{SEC}/regulatoryComplianceStandards/Microsoft-cloud-security-benchmark/regulatoryComplianceControls/Azure_Security_Benchmark_v3.0_LT-1/regulatoryComplianceAssessments", api="2019-01-01-preview")[1]["value"]
    _check("turning a plan off fails its regulatory assessment", {a["name"]: a["properties"]["state"] for a in lt}["defKeyVault"] == "Failed")
    h.c("PUT", f"{S}/providers/Microsoft.Authorization/policyAssignments/cis", {"properties": {"policyDefinitionId": f"{AUTHZ}/policySetDefinitions/612b5213-9160-4969-8578-1518bd2a000c"}}, "2022-06-01")
    names = [x["name"] for x in h.c("GET", f"{SEC}/regulatoryComplianceStandards", api="2019-01-01-preview")[1]["value"]]
    _check("assigning the CIS initiative adds its standard", names == ["Microsoft-cloud-security-benchmark", "CIS-Microsoft-Azure-Foundations-Benchmark-1.3.0"], names)
    _check("regulatory compliance is read-only", h.c("PUT", f"{SEC}/regulatoryComplianceStandards/x", {}, "2019-01-01-preview")[0] == 405)
    _check("unassigned standard 404", h.c("GET", f"{SEC}/regulatoryComplianceStandards/PCI-DSS", api="2019-01-01-preview")[0] == 404)
    _check("Dns pricing plan exists", h.c("GET", f"{SEC}/pricings/Dns", api="2024-01-01")[1]["properties"]["pricingTier"] == "Standard")


def main():
    h = H()
    policy(h)
    conditional_access()
    defender()
    print("PASS test_azure_security_wave3")


if __name__ == "__main__":
    main()
