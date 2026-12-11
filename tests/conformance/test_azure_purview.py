"""Microsoft Purview: ARM account plane, collection tree, data sources, scans + rulesets + custom rules, scan runs over the
simulator Blob store with classification results, glossary, catalog search; routed through the real AwsWireRouter.
Run: PYTHONPATH=. python3 tests/conformance/test_azure_purview.py"""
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
RG = "pv-rg"
arm0 = lambda m, p, b=None, av="2021-07-01": (lambda x: (x["status"], x["body"]))(r.az_arm.handle(m, p, {"api-version": av}, b))
arm0("PUT", f"/subscriptions/{SUB}/resourcegroups/{RG}", {"location": "eastus"}, "2021-04-01")
AB = f"/subscriptions/{SUB}/resourceGroups/{RG}/providers/Microsoft.Purview/accounts"

# ---- ARM plane
s, b = arm0("PUT", f"{AB}/pv1", {"location": "eastus"})
check(s == 201 and b["type"] == "Microsoft.Purview/accounts" and b["properties"]["provisioningState"] == "Succeeded", "create account")
check({"catalog", "scan", "guardian"} <= set(b["properties"]["endpoints"]), "endpoints catalog/scan/guardian")
check(b["properties"]["managedResourceGroupName"] == "managed-rg-pv1" and b["properties"]["managedResources"]["storageAccount"], "managed resource group fields")
check(b["identity"]["type"] == "SystemAssigned", "identity")
check(arm0("GET", f"{AB}/pv1")[1]["name"] == "pv1", "get")
check(len(arm0("GET", AB)[1]["value"]) == 1 and len(arm0("GET", f"/subscriptions/{SUB}/providers/Microsoft.Purview/accounts")[1]["value"]) == 1, "list rg + sub")
s, b = arm0("PATCH", f"{AB}/pv1", {"tags": {"env": "t"}, "properties": {"publicNetworkAccess": "Disabled"}})
check(s == 200 and b["tags"] == {"env": "t"} and b["properties"]["publicNetworkAccess"] == "Disabled", "patch")
check(arm0("PATCH", f"{AB}/pv1", {"properties": {"managedResourceGroupName": "x"}})[0] == 400, "managed rg immutable")
check(arm0("PUT", f"{AB}/p", {"location": "eastus"})[0] == 400, "short name rejected")
check(arm0("PATCH", f"{AB}/ghost", {})[0] == 404 and arm0("GET", f"{AB}/ghost")[0] == 404, "missing account 404")
check(arm0("POST", f"/subscriptions/{SUB}/providers/Microsoft.Purview/checkNameAvailability", {"name": "pv1", "type": "Microsoft.Purview/accounts"})[1]["nameAvailable"] is False, "name taken")
check(arm0("POST", f"/subscriptions/{SUB}/providers/Microsoft.Purview/checkNameAvailability", {"name": "pv-free"})[1]["nameAvailable"] is True, "name free")


def dp(method, path, body=None, acct="pv1", host=None, extra=None):
    h = {"host": host or f"{acct}.purview.azure.com", "authorization": "Bearer x", **(extra or {})}
    out = r.handle(method, path, {"api-version": "2022-07-01-preview"}, h, json.dumps(body).encode() if body is not None else b"")
    try:
        return out["status"], json.loads(out["body"] or b"null")
    except ValueError:
        return out["status"], out["body"]


# ---- public network access: Disabled blocks the data plane; Enabled again for the rest of the run
s0 = dp("GET", "/account/collections")
check(s0[0] == 403, "publicNetworkAccess=Disabled blocks the data plane: %s" % (s0,))
check(arm0("PATCH", f"{AB}/pv1", {"properties": {"publicNetworkAccess": "Enabled"}})[0] == 200, "re-enable public access")

# ---- routing variants
check(dp("GET", "/account/collections", host="pv1.catalog.purview.azure.com")[0] == 200, "catalog host routes")
check(dp("GET", "/account/collections", host="pv1.scan.purview.azure.com")[0] == 200, "scan host routes")
check(dp("GET", "/azure-data/purview/pv1/account/collections", host="relay")[0] == 200, "path prefix routes")
check(dp("GET", "/account/collections", acct="nope")[0] == 404, "unknown account 404")

# ---- collections
s, b = dp("GET", "/account/collections")
check([c["name"] for c in b["value"]] == ["pv1"], "root collection only")
s, b = dp("PUT", "/account/collections/fin", {"friendlyName": "Finance"})
check(s == 200 and b["parentCollection"]["referenceName"] == "pv1", "child defaults to root")
s, b = dp("PUT", "/account/collections/pay", {"friendlyName": "Payments", "parentCollection": {"referenceName": "fin"}})
check(s == 200 and b["parentCollection"]["referenceName"] == "fin", "grandchild")
check(dp("GET", "/account/collections/pay/getCollectionPath")[1]["parentNameChain"] == ["fin", "pv1"], "collection path")
check(dp("GET", "/account/collections/fin/getChildCollectionNames")[1]["count"] == 1, "child names")
check(dp("PUT", "/account/collections/x1", {"parentCollection": {"referenceName": "zzz"}})[0] == 400, "missing parent rejected")
check(dp("PUT", "/account/collections/fin", {"parentCollection": {"referenceName": "pay"}})[0] == 400, "cycle rejected")
check(dp("PUT", "/account/collections/dup", {"friendlyName": "Finance", "parentCollection": {"referenceName": "pv1"}})[0] == 409, "sibling friendly name unique")
check(dp("DELETE", "/account/collections/fin")[0] == 409, "delete with children refused")
check(dp("DELETE", "/account/collections/pv1")[0] == 400, "root undeletable")
s, b = dp("PATCH", "/account/collections/pay", {"description": "d"})
check(b["description"] == "d" and b["parentCollection"]["referenceName"] == "fin", "update keeps parent")

# ---- storage content
bs = r.az_blob
bs.create_container("data")
bs.create_container("other")
SECRET = "abc8Q~" + "A" * 33
blobs = {
    "data": {
        "customers.csv": b"name,email,phone\nAnn,ann@example.com,(425) 555-0132\nBob,bob@contoso.org,206-555-0100\n",
        "payments/cards.txt": b"visa 4111 1111 1111 1111 exp 12/29\nnot a card 1234 5678 9012 3456\n",
        "hr/ssn.txt": b"SSN: 078-05-1120\nnone: 000-12-3456\n",
        "dev/app.env": ("AZURE_CLIENT_ID=00000000-0000-0000-0000-000000000000\nAZURE_CLIENT_SECRET=%s\n" % SECRET).encode(),
        "notes.txt": b"nothing sensitive here, just the project codename PHOENIX and a 10.1.2.3 host.\n",
        "image.png": b"\x89PNG\r\n" + b"ann@example.com",
    },
    "other": {"o.txt": b"carol@example.net\n"},
}
for c, items in blobs.items():
    for k, v in items.items():
        bs.container_blobs(c)[k] = {"data": v, "size": len(v)}

# ---- data sources, rulesets, rules
check(dp("PUT", "/datasources/bad", {"properties": {}})[0] == 400, "kind required")
check(dp("PUT", "/datasources/bad", {"kind": "AzureStorage", "properties": {"collection": {"referenceName": "nope"}}})[0] == 400, "unknown collection rejected")
SA = f"/subscriptions/{SUB}/resourceGroups/{RG}/providers/Microsoft.Storage/storageAccounts/stg1"
s, b = dp("PUT", "/datasources/stg", {"kind": "AzureStorage", "properties": {"resourceId": SA, "endpoint": "https://stg1.blob.core.windows.net/",
                                                                            "collection": {"referenceName": "pay"}}})
check(s == 201 and b["properties"]["collection"]["referenceName"] == "pay", "register storage")
check(dp("PUT", "/datasources/sqlsrc", {"kind": "AzureSqlDatabase", "properties": {"serverEndpoint": "s.database.windows.net"}})[0] == 201, "register sql")
check(len(dp("GET", "/datasources")[1]["value"]) == 2, "list data sources")
check(dp("DELETE", "/account/collections/pay")[0] == 409, "collection with data source refused")
check(dp("GET", "/systemscanrulesets")[1]["count"] == 4, "system rulesets")
check(dp("PUT", "/classificationrules/bad", {"kind": "Custom", "properties": {"classificationName": "X", "dataPatterns": [{"kind": "Regex", "pattern": "("}]}})[0] == 400, "bad regex rejected")
check(dp("PUT", "/classificationrules/bad", {"kind": "Custom", "properties": {"dataPatterns": [{"pattern": "a"}]}})[0] == 400, "classificationName required")
check(dp("PUT", "/classificationrules/proj", {"kind": "Custom", "properties": {"classificationName": "Project Codename", "classificationAction": "Keep",
      "dataPatterns": [{"kind": "Dictionary", "words": ["phoenix", "Dragon"]}]}})[0] == 201, "dictionary rule")
check(dp("PUT", "/classificationrules/emp", {"kind": "Custom", "properties": {"classificationName": "Employee ID",
      "dataPatterns": [{"kind": "Regex", "pattern": r"EMP-\d{5}"}]}})[0] == 201, "regex rule")
check(dp("PUT", "/scanrulesets/rs", {"kind": "AzureStorage", "properties": {"includedCustomClassificationRuleNames": ["missing"]}})[0] == 400, "ruleset unknown rule rejected")
s, b = dp("PUT", "/scanrulesets/rs", {"kind": "AzureStorage", "properties": {"excludedSystemClassifications": ["MICROSOFT.PERSONAL.IPADDRESS"],
      "includedCustomClassificationRuleNames": ["proj", "emp"], "scanningRule": {"fileExtensions": ["csv", "txt", "env"], "customFileExtensions": []}}})
check(s == 201 and b["scanRulesetType"] == "Custom", "custom ruleset")
check(dp("DELETE", "/classificationrules/proj")[0] == 409, "rule used by ruleset undeletable")

# ---- scans + runs
check(dp("PUT", "/datasources/stg/scans/s1", {"kind": "AzureStorageMsi", "properties": {"scanRulesetName": "nope", "scanRulesetType": "Custom"}})[0] == 400, "unknown ruleset rejected")
check(dp("PUT", "/datasources/ghost/scans/s1", {"kind": "AzureStorageMsi"})[0] == 404, "scan on missing source 404")
s, b = dp("PUT", "/datasources/stg/scans/s1", {"kind": "AzureStorageMsi", "properties": {"scanRulesetName": "AzureStorage", "scanRulesetType": "System", "vyomiContainers": ["data"]}})
check(s == 201 and b["properties"]["collection"]["referenceName"] == "pay", "scan inherits the data source collection")
s, b = dp("PUT", "/datasources/stg/scans/s1/runs/run1")
check(s == 202 and b["status"] == "Accepted" and b["scanResultId"] == "run1", "run accepted")
s, b = dp("GET", "/datasources/stg/scans/s1/runs/run1")
check(b["status"] == "Succeeded" and b["assets"]["discovered"] == 6 and b["assets"]["classified"] == 5, "run result %s" % (b.get("assets"),))
check(dp("PUT", "/datasources/stg/scans/s1/runs/run1")[0] == 409, "duplicate run id")
check(len(dp("GET", "/datasources/stg/scans/s1/runs")[1]["value"]) == 1, "list runs")


def search(kw="*", flt=None, **kw2):
    s, b = dp("POST", "/catalog/api/search/query", {"keywords": kw, **({"filter": flt} if flt else {}), **kw2})
    check(s == 200, "search 200")
    return {h["name"]: h for h in b["value"]}, b["@search.count"]


hits, cnt = search()
check(cnt == 6 and "other" not in " ".join(h["qualifiedName"] for h in hits.values()), "six scoped assets, other container skipped")
check(hits["customers.csv"]["qualifiedName"] == "https://stg1.blob.core.windows.net/data/customers.csv", "qualifiedName")
check("MICROSOFT.PERSONAL.EMAIL" in hits["customers.csv"]["classification"] and "MICROSOFT.PERSONAL.US.PHONE_NUMBER" in hits["customers.csv"]["classification"], "email+phone detected")
check(hits["cards.txt"]["classification"] == ["MICROSOFT.FINANCIAL.CREDIT_CARD_NUMBER"], "Luhn card only: %s" % hits["cards.txt"]["classification"])
check(hits["ssn.txt"]["classification"] == ["MICROSOFT.GOVERNMENT.US.SOCIAL_SECURITY_NUMBER"], "SSN only (000 area rejected)")
check(hits["app.env"]["classification"] == ["MICROSOFT.SECURITY.AZURE_CLIENT_SECRET"], "client secret: %s" % hits["app.env"]["classification"])
check("MICROSOFT.PERSONAL.IPADDRESS" in hits["notes.txt"]["classification"], "ip detected under system ruleset")
check(hits["image.png"]["classification"] == [], "non-text skipped")
check(hits["customers.csv"]["collectionId"] == "pay", "asset collection")
check(search("MICROSOFT.PERSONAL.EMAIL")[1] == 1, "keyword on classification")
check(set(search("customers", {"classification": "MICROSOFT.FINANCIAL.CREDIT_CARD_NUMBER"})[0]) == set(), "keyword AND filter")
check(set(search("*", {"classification": "MICROSOFT.FINANCIAL.CREDIT_CARD_NUMBER"})[0]) == {"cards.txt"}, "classification filter")
check(set(search("*", {"or": [{"classification": "MICROSOFT.GOVERNMENT.US.SOCIAL_SECURITY_NUMBER"}, {"entityType": "azure_blob_path", "name": "app.env"}]})[0]) == {"ssn.txt", "app.env"}, "or filter")
check(search("*", None, limit=2)[0].__len__() == 2 and search("*", None, limit=2)[1] == 6, "limit keeps total count")
guid = hits["customers.csv"]["id"]
e = dp("GET", f"/catalog/api/atlas/v2/entity/guid/{guid}")[1]["entity"]
check(e["typeName"] == "azure_blob_path" and {c["typeName"] for c in e["classifications"]} >= {"MICROSOFT.PERSONAL.EMAIL"}, "entity by guid")
check(dict((c["typeName"], c["attributes"]["count"]) for c in e["classifications"])["MICROSOFT.PERSONAL.EMAIL"] == 2, "match count")

# ---- custom ruleset scan
dp("PUT", "/datasources/stg/scans/s2", {"kind": "AzureStorageMsi", "properties": {"scanRulesetName": "rs", "scanRulesetType": "Custom", "vyomiContainers": ["data", "other"],
                                                                             "collection": {"referenceName": "fin"}}})
dp("PUT", "/datasources/stg/scans/s2/runs/r2")
dp("DELETE", "/datasources/stg/scans/s1")
hits, cnt = search()
check("Project Codename" in hits["notes.txt"]["classification"], "dictionary rule hit (case-insensitive)")
check("MICROSOFT.PERSONAL.IPADDRESS" not in hits["notes.txt"]["classification"], "excluded system classification honoured")
check("image.png" not in hits or hits["image.png"]["classification"] == [], "png excluded by extension list")
check("o.txt" in hits and hits["o.txt"]["collectionId"] == "fin", "second container scanned into the scan's collection")
check(dp("DELETE", "/classificationrules/emp")[0] == 409, "emp still referenced")
check(dp("PUT", "/datasources/sqlsrc/scans/q", {"kind": "AzureSqlDatabaseMsi"})[0] == 201, "sql scan created")
dp("PUT", "/datasources/sqlsrc/scans/q/runs/qr")
sr = dp("GET", "/datasources/sqlsrc/scans/q/runs/qr")[1]
check(sr["status"] == "Failed" and sr["error"]["code"] == "DatabaseNotFound", "sql scan of a server with no simulator database fails honestly: %s" % (sr,))
check(dp("PUT", "/datasources/other", {"kind": "Snowflake", "properties": {}})[0] == 201, "other kinds register")
dp("PUT", "/datasources/other/scans/z", {"kind": "SnowflakeCred"})
dp("PUT", "/datasources/other/scans/z/runs/zr")
check(dp("GET", "/datasources/other/scans/z/runs/zr")[1]["error"]["code"] == "UnsupportedDataSource", "unsupported kind fails honestly")
dp("DELETE", "/datasources/other")

# ---- glossary
g = dp("GET", "/catalog/api/atlas/v2/glossary")[1]
check(len(g) == 1 and g[0]["name"] == "Glossary", "default glossary")
gg = g[0]["guid"]
check(dp("POST", "/catalog/api/atlas/v2/glossary/term", {"anchor": {"glossaryGuid": gg}})[0] == 400, "term name required")
s, t = dp("POST", "/catalog/api/atlas/v2/glossary/term", {"name": "Customer PII", "anchor": {"glossaryGuid": gg}, "longDescription": "personal data", "status": "Approved"})
check(s == 200 and t["status"] == "Approved" and t["qualifiedName"] == "Customer PII@Glossary", "create term")
check(dp("POST", "/catalog/api/atlas/v2/glossary/term", {"name": "customer pii"})[0] == 409, "duplicate term")
tg = t["guid"]
check(dp("PUT", f"/catalog/api/atlas/v2/glossary/term/{tg}", {"shortDescription": "sd"})[1]["shortDescription"] == "sd", "update term")
check(dp("GET", f"/catalog/api/atlas/v2/glossary/{gg}/terms")[1][0]["name"] == "Customer PII", "list terms")
check(dp("POST", f"/catalog/api/atlas/v2/glossary/terms/{tg}/assignedEntities", [{"guid": guid}])[0] == 204, "assign term")
check(dp("GET", f"/catalog/api/atlas/v2/glossary/terms/{tg}/assignedEntities")[1][0]["displayText"] == "customers.csv", "assigned entities")
check(search("customer pii")[0].keys() == {"customers.csv"} and search("*", {"term": "Customer PII"})[1] == 1, "search by term")
check(dp("DELETE", f"/catalog/api/atlas/v2/glossary/term/{tg}")[0] == 204 and dp("GET", f"/catalog/api/atlas/v2/glossary/term/{tg}")[0] == 404, "delete term")
check(search("*", {"term": "Customer PII"})[1] == 0, "term removed from assets")

# ---- cleanup and delete
check(dp("DELETE", "/datasources/stg")[0] == 204 and search()[1] == 0, "deleting a data source drops its assets")
check(dp("DELETE", "/account/collections/pay")[0] == 204, "collection deletable once empty")
check(arm0("DELETE", f"{AB}/pv1")[0] == 200 and arm0("GET", f"{AB}/pv1")[0] == 404, "delete account")
check(dp("GET", "/account/collections")[0] == 404, "data plane gone with the account")
print("PASS: %d checks" % n)
