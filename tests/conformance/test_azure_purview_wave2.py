"""Microsoft Purview wave 2: SQL / PostgreSQL scanning with per-column percentage thresholds, more system classifications, lineage (Atlas
entities, relationships, Process), insights, metadata policies, private endpoint connections. Routed through the real AwsWireRouter.
Run: PYTHONPATH=. python3 tests/conformance/test_azure_purview_wave2.py"""
import json
import sys

from core import azure_purview_core as pv
from core import azure_sql_core as az_sql
from core.aws_wire_router import AwsWireRouter
from core.azure_arm_core import DEFAULT_SUBSCRIPTION as SUB

n = 0


def check(c, m):
    global n
    if not c:
        print("FAIL:", m)
        sys.exit(1)
    n += 1


# ---- new system classifications (unit)
def verhoeff_ok():
    base = "23456789012"
    for d in "0123456789":
        if pv._verhoeff(base + d):
            return base + d
aad = verhoeff_ok()
sc = lambda t: pv.scan_text(t)
check("MICROSOFT.GOVERNMENT.INDIA.AADHAAR" in sc("aadhaar " + aad), "aadhaar with a valid Verhoeff digit")
bad = aad[:-1] + str((int(aad[-1]) + 1) % 10)
check("MICROSOFT.GOVERNMENT.INDIA.AADHAAR" not in sc("aadhaar " + bad), "aadhaar with a wrong check digit rejected")
check("MICROSOFT.GOVERNMENT.INDIA.PERMANENT_ACCOUNT_NUMBER" in sc("PAN ABCPE1234F") and "MICROSOFT.GOVERNMENT.INDIA.PERMANENT_ACCOUNT_NUMBER" not in sc("PAN ABCXE1234F"), "PAN holder-type letter")
check("MICROSOFT.GOVERNMENT.UK.NATIONAL_INSURANCE_NUMBER" in sc("NI AB 12 34 56 C") and "MICROSOFT.GOVERNMENT.UK.NATIONAL_INSURANCE_NUMBER" not in sc("NI BG 12 34 56 C"), "NINO prefixes")
check("MICROSOFT.GOVERNMENT.US.INDIVIDUAL_TAXPAYER_IDENTIFICATION_NUMBER" in sc("itin 912-70-1234") and "MICROSOFT.GOVERNMENT.US.INDIVIDUAL_TAXPAYER_IDENTIFICATION_NUMBER" not in sc("912-93-1234"), "ITIN group range")
check("MICROSOFT.FINANCIAL.US.ABA_ROUTING_NUMBER" in sc("routing number 021000021") and "MICROSOFT.FINANCIAL.US.ABA_ROUTING_NUMBER" not in sc("routing number 021000022") and
      "MICROSOFT.FINANCIAL.US.ABA_ROUTING_NUMBER" not in sc("order 021000021"), "ABA checksum + context")
check("MICROSOFT.FINANCIAL.SWIFT_CODE" in sc("SWIFT: DEUTDEFF500") and "MICROSOFT.FINANCIAL.SWIFT_CODE" not in sc("DEUTDEFF500"), "SWIFT needs context")
check("MICROSOFT.GOVERNMENT.US.PASSPORT_NUMBER" in sc("passport 123456789") and "MICROSOFT.GOVERNMENT.US.PASSPORT_NUMBER" not in sc("order 123456789"), "passport needs context")
check("MICROSOFT.SECURITY.AZURE_SQL_CONNECTION_STRING" in sc("Server=tcp:s.database.windows.net,1433;Database=d;User ID=u;Password=Sup3rSecret!;"), "SQL connection string")

r = AwsWireRouter()
RG = "pv2-rg"
arm0 = lambda m, p, b=None, av="2021-07-01": (lambda x: (x["status"], x["body"]))(r.az_arm.handle(m, p, {"api-version": av}, b))
arm0("PUT", f"/subscriptions/{SUB}/resourcegroups/{RG}", {"location": "eastus"}, "2021-04-01")
AB = f"/subscriptions/{SUB}/resourceGroups/{RG}/providers/Microsoft.Purview/accounts"
check(arm0("PUT", f"{AB}/pwave", {"location": "eastus"})[0] == 201, "account")


def dp(method, path, body=None, extra=None, q=None):
    h = {"host": "pwave.purview.azure.com", "authorization": "Bearer x", **(extra or {})}
    out = r.handle(method, path, {"api-version": "2022-07-01-preview", **(q or {})}, h, json.dumps(body).encode() if body is not None else b"")
    try:
        return out["status"], json.loads(out["body"] or b"null")
    except ValueError:
        return out["status"], out["body"]


def search(kw="*", flt=None, **kw2):
    s, b = dp("POST", "/catalog/api/search/query", {"keywords": kw, **({"filter": flt} if flt else {}), **kw2})
    check(s == 200, "search 200")
    return {h["qualifiedName"]: h for h in b["value"]}, b["@search.count"]


# ---- SQL database scan with per-column thresholds
st = r.rds
az_sql._create_server(st, "sqlsrv")
az_sql._create_database(st, "sqlsrv", "crm")
X = lambda q: az_sql.execute_sql(st, "sqlsrv", "crm", q)
check(X("create table customers(id integer, email text, phone text, card text, note text, empid text, token blob)")["ok"], "create table")
rows = []
for i in range(10):
    rows.append((i, "user%d@example.com" % i, "(425) 555-01%02d" % i if i < 5 else "n/a", "4111 1111 1111 1111" if i < 7 else "none", "hello %d" % i, "EMP-%05d" % i, b"\x00\x01"))
for rw in rows:
    X("insert into customers values (%s)" % ",".join("NULL" if v is None else ("X'0001'" if isinstance(v, bytes) else repr(v)) for v in rw))
X("create table orders(oid integer, ref text)")
X("insert into orders values (1, 'abc')")
X("create table __vyomi_hidden(x text)")
check(dp("PUT", "/datasources/sqlds", {"kind": "AzureSqlDatabase", "properties": {"serverEndpoint": "sqlsrv.database.windows.net"}})[0] == 201, "register sql source")
check(dp("PUT", "/classificationrules/emp", {"kind": "Custom", "properties": {"classificationName": "Employee ID", "minimumPercentageMatch": 90,
      "dataPatterns": [{"kind": "Regex", "pattern": r"^EMP-\d{5}$"}]}})[0] == 201, "custom rule with threshold")
check(dp("PUT", "/classificationrules/colname", {"kind": "Custom", "properties": {"classificationName": "Free Text Column",
      "columnPatterns": [{"kind": "Regex", "pattern": "^note$"}]}})[0] == 201, "column-name-only rule")
check(dp("PUT", "/classificationrules/bad", {"kind": "Custom", "properties": {"classificationName": "X", "minimumPercentageMatch": 150, "dataPatterns": [{"kind": "Regex", "pattern": "a"}]}})[0] == 400,
      "threshold out of range rejected")
check(dp("PUT", "/scanrulesets/sqlrs", {"kind": "AzureSqlDatabase", "properties": {"includedCustomClassificationRuleNames": ["emp", "colname"]}})[0] == 201, "ruleset")
check(dp("PUT", "/datasources/sqlds/scans/s", {"kind": "AzureSqlDatabaseMsi", "properties": {"databaseName": "crm", "scanRulesetName": "sqlrs", "scanRulesetType": "Custom"}})[0] == 201, "sql scan")
dp("PUT", "/datasources/sqlds/scans/s/runs/r1")
run = dp("GET", "/datasources/sqlds/scans/s/runs/r1")[1]
check(run["status"] == "Succeeded" and run["assets"]["discovered"] == 2 and run["assets"]["columnsDiscovered"] == 9 and run["assets"]["classified"] == 1, "run %s" % (run,))
hits, cnt = search()
T = "mssql://sqlsrv.database.windows.net/crm/dbo/customers"
check(cnt == 12 and T in hits and hits[T]["entityType"] == "azure_sql_table" and "mssql://sqlsrv.database.windows.net/crm" in hits, "db + tables + columns indexed (%d)" % cnt)
check(not any("__vyomi" in k for k in hits), "internal tables skipped")
col = lambda c: hits[T + "#" + c]["classification"]
check(col("email") == ["MICROSOFT.PERSONAL.EMAIL"], "email column 100%%: %s" % col("email"))
check(col("card") == ["MICROSOFT.FINANCIAL.CREDIT_CARD_NUMBER"], "card column at 70%% >= 60: %s" % col("card"))
check(col("phone") == [], "phone column at 50%% < 60 is not classified: %s" % col("phone"))
check(col("empid") == ["Employee ID"], "custom regex at 100%% >= 90: %s" % col("empid"))
check(col("note") == ["Free Text Column"] and col("id") == [], "column-name pattern rule")
check(hits[T]["classification"] and "MICROSOFT.PERSONAL.EMAIL" in hits[T]["classification"], "table carries its columns' classifications")
ent = dp("GET", "/catalog/api/atlas/v2/entity/guid/" + hits[T + "#card"]["id"])[1]["entity"]
ca = ent["classifications"][0]["attributes"]
check(ca["matchedRows"] == 7 and ca["sampledRows"] == 10 and ca["percentage"] == 70.0 and ent["relationshipAttributes"]["table"]["displayText"] == "customers", "column entity: percentage + table")
tent = dp("GET", "/catalog/api/atlas/v2/entity/guid/" + hits[T]["id"])[1]["entity"]
check(len(tent["relationshipAttributes"]["columns"]) == 7 and tent["attributes"]["rowsSampled"] == 10, "table entity lists columns")
# raise the phone threshold below its share via a ruleset-wide threshold, and lower the sample size
dp("PUT", "/scanrulesets/lowpct", {"kind": "AzureSqlDatabase", "properties": {"minimumPercentageMatch": 40}})
dp("PUT", "/datasources/sqlds/scans/s2", {"kind": "AzureSqlDatabaseMsi", "properties": {"databaseName": "crm", "scanRulesetName": "lowpct", "scanRulesetType": "Custom", "vyomiSampleRows": 4}})
dp("PUT", "/datasources/sqlds/scans/s2/runs/r2")
hits, _ = search()
check(col("phone") == ["MICROSOFT.PERSONAL.US.PHONE_NUMBER"], "phone classified once the threshold is 40%%: %s" % col("phone"))
check(dp("GET", "/catalog/api/atlas/v2/entity/guid/" + hits[T]["id"])[1]["entity"]["attributes"]["rowsSampled"] == 4, "sample size honoured")
check(search("*", {"entityType": "azure_sql_column", "classification": "MICROSOFT.PERSONAL.EMAIL"})[1] == 1, "filter columns by classification")
# server-wide scan with no databaseName, missing database
dp("PUT", "/datasources/sqlds/scans/all", {"kind": "AzureSqlDatabaseMsi", "properties": {"scanRulesetName": "AzureSqlDatabase"}})
dp("PUT", "/datasources/sqlds/scans/all/runs/ra")
check(dp("GET", "/datasources/sqlds/scans/all/runs/ra")[1]["status"] == "Succeeded", "no databaseName scans every database of the server")
dp("PUT", "/datasources/sqlds/scans/miss", {"kind": "AzureSqlDatabaseMsi", "properties": {"databaseName": "ghost"}})
dp("PUT", "/datasources/sqlds/scans/miss/runs/rm")
check(dp("GET", "/datasources/sqlds/scans/miss/runs/rm")[1]["error"]["code"] == "DatabaseNotFound", "missing database fails honestly")

# ---- PostgreSQL source (an RDS-style instance in the same store)
st.put_instance("pgcust", {"db_instance_identifier": "pgcust", "engine": "postgres", "db_instance_status": "available"})
st.execute_sql("pgcust", "create table people(name text, mail text)")
st.execute_sql("pgcust", "insert into people values ('a','a@example.com')")
dp("PUT", "/datasources/pgds", {"kind": "AzurePostgreSql", "properties": {"serverEndpoint": "pgcust.postgres.database.azure.com"}})
dp("PUT", "/datasources/pgds/scans/p", {"kind": "AzurePostgreSqlMsi", "properties": {}})
dp("PUT", "/datasources/pgds/scans/p/runs/rp")
check(dp("GET", "/datasources/pgds/scans/p/runs/rp")[1]["status"] == "Succeeded", "postgres scan runs")
h2, _ = search("people")
pt = [k for k in h2 if k.endswith("/people#mail")]
check(pt and h2[pt[0]]["classification"] == ["MICROSOFT.PERSONAL.EMAIL"] and h2[pt[0]]["entityType"] == "azure_postgresql_column", "postgres column classified")

# ---- lineage
LA = "/catalog/api/atlas/v2"
sql_t = hits[T]["id"]
s, b = dp("POST", LA + "/entity", {"entity": {"typeName": "azure_blob_path", "attributes": {"name": "raw.csv", "qualifiedName": "https://acct.blob.core.windows.net/raw/raw.csv"}}})
check(s == 200 and b["mutatedEntities"]["CREATE"][0]["typeName"] == "azure_blob_path", "create dataset entity")
raw = b["mutatedEntities"]["CREATE"][0]["guid"]
check(dp("POST", LA + "/entity", {"entity": {"typeName": "nope", "attributes": {"qualifiedName": "x"}}})[0] == 404, "unknown type")
check(dp("POST", LA + "/entity", {"entity": {"typeName": "Process", "attributes": {"name": "p"}}})[0] == 400, "qualifiedName required")
s, b = dp("POST", LA + "/entity/bulk", {"entities": [
    {"typeName": "Process", "guid": "-1", "attributes": {"name": "copy raw to crm", "qualifiedName": "adf/copy1", "inputs": [{"guid": raw}], "outputs": [{"guid": sql_t}]}},
    {"typeName": "azure_blob_path", "guid": "-2", "attributes": {"name": "export.csv", "qualifiedName": "https://acct.blob.core.windows.net/out/export.csv"}},
    {"typeName": "Process", "guid": "-3", "attributes": {"name": "export", "qualifiedName": "adf/export", "inputs": [{"guid": sql_t}], "outputs": [{"guid": "-2"}]}}]})
check(s == 200 and len(b["mutatedEntities"]["CREATE"]) == 3 and set(b["guidAssignments"]) == {"-1", "-2", "-3"}, "bulk create with placeholders: %s" % (b,))
p1, exp, p2 = b["guidAssignments"]["-1"], b["guidAssignments"]["-2"], b["guidAssignments"]["-3"]
check(dp("POST", LA + "/entity", {"entity": {"typeName": "Process", "attributes": {"name": "x", "qualifiedName": "adf/x", "inputs": [{"guid": "ffffffff-0000-0000-0000-000000000000"}], "outputs": []}}})[0] == 404, "missing input rejected")
check(dp("POST", LA + "/entity", {"entity": {"typeName": "Process", "attributes": {"name": "x", "qualifiedName": "adf/x", "inputs": [{"guid": p1}], "outputs": []}}})[0] == 400, "process as input rejected")
lin = dp("GET", f"{LA}/lineage/{sql_t}", q={"direction": "BOTH", "depth": "3"})[1]
check(set(lin["guidEntityMap"]) == {raw, p1, sql_t, p2, exp} and len(lin["relations"]) == 4, "lineage both ways: %d nodes" % len(lin["guidEntityMap"]))
check({(x["fromEntityId"], x["toEntityId"]) for x in lin["relations"]} >= {(raw, p1), (p1, sql_t), (sql_t, p2), (p2, exp)}, "lineage edges")
up = dp("GET", f"{LA}/lineage/{sql_t}", q={"direction": "INPUT", "depth": "3"})[1]
check(set(up["guidEntityMap"]) == {raw, p1, sql_t}, "INPUT = upstream only")
dn = dp("GET", f"{LA}/lineage/{raw}", q={"direction": "OUTPUT", "depth": "1"})[1]
check(set(dn["guidEntityMap"]) == {raw, p1, sql_t}, "depth 1 = one dataset hop: %s" % set(dn["guidEntityMap"]))
check(set(dp("GET", f"{LA}/lineage/{raw}", q={"direction": "OUTPUT", "depth": "0"})[1]["guidEntityMap"]) == {raw}, "depth 0")
check(dp("GET", f"{LA}/lineage/nope")[0] == 404 and dp("GET", f"{LA}/lineage/{raw}", q={"direction": "SIDEWAYS"})[0] == 400, "lineage errors")
bu = dp("GET", f"{LA}/lineage/uniqueAttribute/type/azure_blob_path", q={"attr:qualifiedName": "https://acct.blob.core.windows.net/raw/raw.csv"})
check(bu[0] == 200 and bu[1]["baseEntityGuid"] == raw, "lineage by unique attribute")
pe = dp("GET", f"{LA}/entity/guid/{p1}")[1]["entity"]
check([x["guid"] for x in pe["attributes"]["inputs"]] == [raw] and pe["relationshipAttributes"]["outputs"][0]["displayText"] == "customers", "process entity inputs/outputs")
check(dp("GET", f"{LA}/entity/guid/{raw}")[1]["entity"]["relationshipAttributes"]["inputToProcesses"][0]["guid"] == p1, "dataset knows its processes")
# update the process: new output replaces the old edge
s, b = dp("POST", LA + "/entity", {"entity": {"typeName": "Process", "attributes": {"name": "copy raw to crm", "qualifiedName": "adf/copy1", "inputs": [{"guid": raw}], "outputs": [{"guid": exp}]}}})
check(s == 200 and b["mutatedEntities"]["UPDATE"][0]["guid"] == p1, "same qualifiedName updates")
check(sql_t not in dp("GET", f"{LA}/lineage/{raw}", q={"direction": "OUTPUT"})[1]["guidEntityMap"], "edges follow the updated process")
bb = dp("GET", LA + "/entity/bulk", q={"guid": "%s,%s" % (raw, exp)})[1]
check(len(bb["entities"]) == 2, "bulk get by guid")
# explicit relationships
s, rel = dp("POST", LA + "/relationship", {"typeName": "dataset_process_inputs", "end1": {"guid": sql_t}, "end2": {"guid": p1}})
check(s == 200 and rel["end1"]["guid"] == sql_t, "create relationship")
check(sql_t in dp("GET", f"{LA}/lineage/{p1}", q={"direction": "INPUT"})[1]["guidEntityMap"], "relationship contributes to lineage")
check(dp("POST", LA + "/relationship", {"typeName": "dataset_process_inputs", "end1": {"guid": p1}, "end2": {"guid": sql_t}})[0] == 400, "ends are type checked")
check(dp("POST", LA + "/relationship", {"typeName": "bogus", "end1": {"guid": sql_t}, "end2": {"guid": p1}})[0] == 404, "unknown relationship type")
check(dp("GET", LA + "/relationship/guid/" + rel["guid"])[1]["relationship"]["typeName"] == "dataset_process_inputs", "get relationship")
check(dp("DELETE", LA + "/relationship/guid/" + rel["guid"])[0] == 204 and dp("GET", LA + "/relationship/guid/" + rel["guid"])[0] == 404, "delete relationship")
s, b = dp("DELETE", f"{LA}/entity/guid/{exp}")
check(s == 200 and b["mutatedEntities"]["DELETE"][0]["guid"] == exp and exp not in dp("GET", f"{LA}/lineage/{p1}")[1]["guidEntityMap"], "delete entity drops its edges")
check(search("raw.csv")[1] == 1 and search("*", {"entityType": "Process"})[1] == 2, "user entities are searchable %s %s" % (search("raw.csv")[1], search("*", {"entityType": "Process"})[1]))

# ---- insights from real scan state
ins = dp("GET", "/insights/assets")[1]
check(ins["total"] >= 14 and ins["byType"]["azure_sql_column"] >= 9 and ins["userEntities"] == 3, "assets insight: %s" % ins["byType"])
cl = {c["classification"]: c for c in dp("GET", "/insights/classifications")[1]}
check(cl["MICROSOFT.PERSONAL.EMAIL"]["assets"] >= 2, "classification insight counts assets")
sc_ = dp("GET", "/insights/scans")[1]
check(sc_["runs"] == 5 and sc_["byStatus"]["Failed"] == 1 and sc_["byStatus"]["Succeeded"] == 4, "scan insight: %s" % sc_["byStatus"])
check([s_["name"] for s_ in dp("GET", "/insights/sources")[1]] == ["pgds", "sqlds"], "sources insight")
check(dp("GET", "/insights/summary")[1]["lineage"]["processes"] == 2 and dp("GET", "/insights/nope")[0] == 404, "summary + unknown report")

# ---- metadata policies
pl = dp("GET", "/policystore/metadataPolicies")[1]
check(pl["count"] == 1 and pl["values"][0]["properties"]["collection"]["referenceName"] == "pwave", "default policy per collection")
dp("PUT", "/account/collections/team", {"friendlyName": "Team"})
pol = dp("GET", "/policystore/collections/team/metadataPolicy")[1]
check(pol["properties"]["collection"]["referenceName"] == "team" and len(pol["properties"]["attributeRules"]) == 4, "collection policy appears with the collection")
rule = {"kind": "decisionrule", "effect": "Permit", "dnfCondition": [[{"attributeName": "resource.purview.collection", "attributeValueIncludedIn": ["team"]},
        {"fromRule": "permission:purviewmetadatarole_builtin_data-reader", "attributeName": "principal.microsoft.id", "attributeValueIncludes": "u1"}]]}
s, b = dp("PUT", "/policystore/metadataPolicies/" + pol["id"], {**pol, "properties": {**pol["properties"], "decisionRules": [rule]}})
check(s == 200 and b["version"] == 1 and b["properties"]["decisionRules"][0]["effect"] == "Permit", "update policy bumps the version")
check(dp("PUT", "/policystore/metadataPolicies/" + pol["id"], {**pol, "properties": pol["properties"]})[0] == 409, "stale version rejected")
check(dp("PUT", "/policystore/metadataPolicies/" + pol["id"], {"version": 1, "properties": {"collection": {"referenceName": "pwave"}}})[0] == 400, "policy can not change collection")
check(dp("PUT", "/policystore/metadataPolicies/" + pol["id"], {"version": 1, "properties": {"collection": {"referenceName": "team"}, "decisionRules": [{"kind": "x"}]}})[0] == 400, "bad rule rejected")
check(dp("GET", "/policystore/dataPolicies")[0] == 200 and dp("GET", "/policystore/selfServicePolicies")[0] == 404, "data policies are modelled (Vyomi, see test_azure_purview_access_policies); self-service policies are not")

# ---- private endpoint connections via azure_netsvc_core
VN = f"/subscriptions/{SUB}/resourceGroups/{RG}/providers/Microsoft.Network/virtualNetworks/vn"
check(arm0("PUT", VN, {"location": "eastus", "properties": {"addressSpace": {"addressPrefixes": ["10.5.0.0/16"]}, "subnets": [{"name": "sn", "properties": {"addressPrefix": "10.5.1.0/24"}}]}}, "2023-04-01")[0] in (200, 201), "vnet")
ACC = f"{AB}/pwave"
PE = f"/subscriptions/{SUB}/resourceGroups/{RG}/providers/Microsoft.Network/privateEndpoints/pe1"
acct_id = arm0("GET", ACC)[1]["id"]
pebody = lambda gid, manual=False: {"location": "eastus", "properties": {"subnet": {"id": VN + "/subnets/sn"},
          ("manualPrivateLinkServiceConnections" if manual else "privateLinkServiceConnections"): [{"name": "c1", "properties": {"privateLinkServiceId": acct_id, "groupIds": [gid]}}]}}
check(arm0("PUT", PE, pebody("bogus"), "2023-04-01")[0] == 400, "invalid groupId rejected")
s, pe = arm0("PUT", PE, pebody("account"), "2023-04-01")
check(s in (200, 201) and pe["properties"]["customDnsConfigs"][0]["fqdn"] == "pwave.privatelink.purview.azure.com", "private endpoint to the account: %s" % (pe.get("properties", {}).get("customDnsConfigs"),))
conns = arm0("GET", ACC + "/privateEndpointConnections")[1]["value"]
check(len(conns) == 1 and conns[0]["properties"]["privateLinkServiceConnectionState"]["status"] == "Approved", "auto-approved connection listed on the account")
acct = arm0("GET", ACC)[1]
check(len(acct["properties"]["privateEndpointConnections"]) == 1, "connection also shown in account properties")
cname = conns[0]["name"]
check(arm0("GET", ACC + "/privateLinkResources")[1]["value"][0]["properties"]["requiredZoneNames"] and arm0("GET", ACC + "/privateLinkResources/portal")[1]["name"] == "portal", "private link resources")
s, b = arm0("PUT", ACC + "/privateEndpointConnections/" + cname, {"properties": {"privateLinkServiceConnectionState": {"status": "Rejected", "description": "no"}}})
check(s == 200 and b["properties"]["privateLinkServiceConnectionState"]["status"] == "Rejected", "reject on the account")
check(arm0("GET", PE, None, "2023-04-01")[1]["properties"]["privateLinkServiceConnections"][0]["properties"]["privateLinkServiceConnectionState"]["status"] == "Rejected", "rejection flows back to the endpoint")
arm0("PATCH", ACC, {"properties": {"publicNetworkAccess": "Disabled"}})
check(dp("GET", "/account/collections")[0] == 403, "public access disabled blocks the data plane")
s, b = dp("GET", "/account/collections", extra={"x-vyomi-private-endpoint": pe["id"]})
check(s == 403 and "Rejected" in json.dumps(b), "a rejected private endpoint can not reach the account: %s" % (b,))
arm0("PUT", ACC + "/privateEndpointConnections/" + cname, {"properties": {"privateLinkServiceConnectionState": {"status": "Approved", "description": "ok"}}})
check(dp("GET", "/account/collections", extra={"x-vyomi-private-endpoint": pe["id"]})[0] == 200, "an approved private endpoint reaches the account with public access disabled")
check(arm0("DELETE", ACC + "/privateEndpointConnections/" + cname)[0] == 200 and arm0("GET", PE, None, "2023-04-01")[1]["properties"]["privateLinkServiceConnections"][0]["properties"]["privateLinkServiceConnectionState"]["status"] == "Disconnected",
      "deleting the connection disconnects the endpoint")
arm0("PATCH", ACC, {"properties": {"publicNetworkAccess": "Enabled"}})
check(arm0("PUT", PE, pebody("portal", True), "2023-04-01")[0] in (200, 201) and any(c["properties"]["privateLinkServiceConnectionState"]["status"] == "Pending" for c in arm0("GET", ACC + "/privateEndpointConnections")[1]["value"]), "manual connection is Pending")
check(arm0("DELETE", ACC)[0] == 200 and dp("GET", "/account/collections")[0] == 404, "delete account")
print("PASS: %d checks" % n)
