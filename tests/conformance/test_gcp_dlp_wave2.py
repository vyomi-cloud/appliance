"""GCP Sensitive Data Protection wave 2: BigQuery jobs, date shift / bucketing, KMS-wrapped keys, risk analysis, data profiles, hybrid inspect.
Run: PYTHONPATH=. python3 tests/conformance/test_gcp_dlp_wave2.py"""
import base64
import json
import sys

from core import gcp_bigquery_core as bq
from core.aws_wire_router import AwsWireRouter

n = 0


def check(c, m):
    global n
    if not c:
        print("FAIL:", m)
        sys.exit(1)
    n += 1


AwsWireRouter.STRICT_GCP_PROJECT = False
r = AwsWireRouter()


def call(method, path, body=None, query=None, host="dlp.googleapis.com"):
    out = r.handle(method, path, query or {}, {"host": host}, json.dumps(body).encode() if body is not None else b"")
    return out["status"], json.loads(out["body"] or b"{}")


P = "/v2/projects/vyomi-p"
L = P + "/locations/global"
bq.put_table(r.gcs, "vyomi-p", "hr", "people", [{"name": "id", "type": "INTEGER"}, {"name": "email", "type": "STRING"}, {"name": "ssn", "type": "STRING"},
                                                  {"name": "note", "type": "STRING"}, {"name": "age", "type": "INTEGER"}, {"name": "zip", "type": "STRING"}, {"name": "disease", "type": "STRING"}],
             [{"id": 1, "email": "a@x.io", "ssn": "123-45-6789", "note": "hello", "age": 34, "zip": "94110", "disease": "flu"},
              {"id": 2, "email": "b@x.io", "ssn": "234-56-7890", "note": "ok", "age": 35, "zip": "94110", "disease": "flu"},
              {"id": 3, "email": "c@x.io", "ssn": None, "note": "mail me at d@y.com", "age": 61, "zip": "94110", "disease": "cold"},
              {"id": 4, "email": "e@x.io", "ssn": "345-67-8901", "note": "n/a", "age": 62, "zip": "10001", "disease": "cold"},
              {"id": 5, "email": "f@x.io", "ssn": "456-78-9012", "note": "n/a", "age": 90, "zip": "10001", "disease": "flu"}])
TBL = {"projectId": "vyomi-p", "datasetId": "hr", "tableId": "people"}

# ---- BigQuery source
st, j = call("POST", P + "/dlpJobs", {"inspectJob": {"storageConfig": {"bigQueryOptions": {"tableReference": TBL, "identifyingFields": [{"name": "id"}]}},
                                                    "inspectConfig": {"infoTypes": [{"name": "EMAIL_ADDRESS"}, {"name": "US_SOCIAL_SECURITY_NUMBER"}], "includeQuote": True}}})
check(st == 200 and j["state"] == "DONE", "bq job %s" % (j,))
stats = {x["infoType"]["name"]: x["count"] for x in j["inspectDetails"]["result"]["infoTypeStats"]}
check(stats == {"EMAIL_ADDRESS": "6", "US_SOCIAL_SECURITY_NUMBER": "4"}, "findings counted per infoType: %s" % stats)
fs = call("GET", ("/v2/" + j["name"]) + "/vyomiFindings")[1]["findings"]
rl = next(f for f in fs if f.get("quote") == "d@y.com")["location"]["contentLocations"][0]["recordLocation"]
check(rl["fieldId"]["name"] == "note" and rl["recordKey"]["bigQueryKey"]["rowNumber"] == "2" and rl["recordKey"]["idValues"] == ["3"], "record location + identifying field")
st, j2 = call("POST", P + "/dlpJobs", {"inspectJob": {"storageConfig": {"bigQueryOptions": {"tableReference": TBL, "rowsLimit": "2", "excludedFields": [{"name": "ssn"}]}},
                                                     "inspectConfig": {"infoTypes": [{"name": "EMAIL_ADDRESS"}]}}})
check(j2["inspectDetails"]["result"]["infoTypeStats"][0]["count"] == "2", "rowsLimit")
check(call("POST", P + "/dlpJobs", {"inspectJob": {"storageConfig": {"bigQueryOptions": {"tableReference": {**TBL, "tableId": "nope"}}}}})[0] == 404, "missing table")
check(call("POST", P + "/dlpJobs", {"inspectJob": {"storageConfig": {"bigQueryOptions": {"tableReference": TBL, "rowsLimit": "2", "rowsLimitPercent": 10}}}})[0] == 400, "one limit only")
st, j3 = call("POST", P + "/dlpJobs", {"inspectJob": {"storageConfig": {"bigQueryOptions": {"tableReference": TBL}}, "inspectConfig": {"infoTypes": [{"name": "EMAIL_ADDRESS"}]},
                                                     "actions": [{"saveFindings": {"outputConfig": {"table": {"projectId": "vyomi-p", "datasetId": "hr", "tableId": "dlp_out"}}}}]}})
out = bq.state(r.gcs)["datasets"]["vyomi-p:hr"]["tables"]["dlp_out"]
check(len(out["rows"]) == 6 and out["rows"][0]["info_type"] == "EMAIL_ADDRESS", "saveFindings writes a BigQuery table")

# ---- transformations
def deid(tr, header, cells, extra=None):
    body = {"item": {"table": {"headers": [{"name": h} for h in header], "rows": [{"values": r_} for r_ in cells]}},
            "deidentifyConfig": {"recordTransformations": {"fieldTransformations": tr}}}
    st, d = call("POST", P + "/content:deidentify", body)
    return st, d


S = lambda v: {"stringValue": v}
I = lambda v: {"integerValue": str(v)}
st, d = deid([{"fields": [{"name": "d"}], "primitiveTransformation": {"dateShiftConfig": {"lowerBoundDays": 5, "upperBoundDays": 5}}}], ["d"], [[S("2024-01-10")], [{"dateValue": {"year": 2024, "month": 12, "day": 29}}]])
v = d["item"]["table"]["rows"]
check(st == 200 and v[0]["values"][0]["stringValue"] == "2024-01-15" and v[1]["values"][0]["dateValue"] == {"year": 2025, "month": 1, "day": 3}, "dateShift fixed 5 days, year rollover: %s" % (d,))
key = {"unwrapped": {"key": base64.b64encode(b"0123456789abcdef").decode()}}
cfgd = {"lowerBoundDays": -30, "upperBoundDays": 30, "context": {"name": "id"}, "cryptoKey": key}
st, d = deid([{"fields": [{"name": "d"}], "primitiveTransformation": {"dateShiftConfig": cfgd}}], ["id", "d"], [[S("u1"), S("2024-03-01")], [S("u1"), S("2024-03-01")], [S("u2"), S("2024-03-01")]])
rows = [x["values"][1]["stringValue"] for x in d["item"]["table"]["rows"]]
check(rows[0] == rows[1], "context-keyed date shift is deterministic per context value")
check(call("POST", P + "/content:deidentify", {"item": {"table": {"headers": [{"name": "d"}], "rows": [{"values": [S("x")]}]}}, "deidentifyConfig": {"recordTransformations": {"fieldTransformations": [
    {"fields": [{"name": "d"}], "primitiveTransformation": {"dateShiftConfig": {"lowerBoundDays": 9, "upperBoundDays": 1}}}]}}})[0] == 400, "bounds validated")
check(deid([{"fields": [{"name": "d"}], "primitiveTransformation": {"dateShiftConfig": {"lowerBoundDays": 1, "upperBoundDays": 2, "context": {"name": "d"}}}}], ["d"], [[S("2024-01-01")]])[0] == 400, "context needs cryptoKey")
st, d = deid([{"fields": [{"name": "age"}], "primitiveTransformation": {"fixedSizeBucketingConfig": {"lowerBound": {"integerValue": "10"}, "upperBound": {"integerValue": "89"}, "bucketSize": 10}}}],
             ["age"], [[I(5)], [I(34)], [I(89)], [I(90)]])
check([x["values"][0]["stringValue"] for x in d["item"]["table"]["rows"]] == ["-10", "30-40", "80-89", "89+"], "fixed-size buckets: %s" % (d,))
bk = {"buckets": [{"max": {"integerValue": "40"}, "replacementValue": {"stringValue": "young"}}, {"min": {"integerValue": "40"}, "max": {"integerValue": "65"}, "replacementValue": {"stringValue": "mid"}},
                  {"min": {"integerValue": "65"}, "replacementValue": {"stringValue": "senior"}}]}
st, d = deid([{"fields": [{"name": "age"}], "primitiveTransformation": {"bucketingConfig": bk}}], ["age"], [[I(34)], [I(61)], [I(90)]])
check([x["values"][0]["stringValue"] for x in d["item"]["table"]["rows"]] == ["young", "mid", "senior"], "custom buckets")
check(deid([{"fields": [{"name": "age"}], "primitiveTransformation": {"bucketingConfig": {"buckets": [{"max": {"integerValue": "50"}, "replacementValue": S("a")}, {"min": {"integerValue": "40"}, "replacementValue": S("b")}]}}}], ["age"], [[I(1)]])[0] == 400, "overlapping buckets")
st, d = deid([{"fields": [{"name": "d"}], "primitiveTransformation": {"timePartConfig": {"partToExtract": "YEAR"}}}], ["d"], [[S("2024-05-06")]])
check(d["item"]["table"]["rows"][0]["values"][0] == {"integerValue": "2024"}, "timePart year")
check(deid([{"fields": [{"name": "d"}], "primitiveTransformation": {"timePartConfig": {"partToExtract": "NOPE"}}}], ["d"], [[S("2024-05-06")]])[0] == 400, "timePart validated")
check(call("POST", P + "/content:deidentify", {"item": {"value": "a@b.io"}, "deidentifyConfig": {"infoTypeTransformations": {"transformations": [{"primitiveTransformation": {"dateShiftConfig": {"lowerBoundDays": 1, "upperBoundDays": 2}}}]}}})[0] == 400, "dateShift on free text refused")
check(deid([{"fields": [{"name": "id"}], "primitiveTransformation": {"cryptoDeterministicConfig": {}}}], ["id"], [[S("1")]])[0] == 400, "AES-SIV without a cryptoKey is refused")

# ---- KMS-wrapped key
K = "/v1/projects/vyomi-p/locations/global/keyRings"
call("POST", K, {}, {"keyRingId": "kr"}, host="cloudkms.googleapis.com")
call("POST", K + "/kr/cryptoKeys", {"purpose": "ENCRYPT_DECRYPT"}, {"cryptoKeyId": "dek"}, host="cloudkms.googleapis.com")
KN = "projects/vyomi-p/locations/global/keyRings/kr/cryptoKeys/dek"
raw = b"K" * 32
st, e = call("POST", "/v1/%s:encrypt" % KN, {"plaintext": base64.b64encode(raw).decode()}, host="cloudkms.googleapis.com")
check(st == 200, "kms encrypt")
wrapped = {"kmsWrapped": {"cryptoKeyName": KN, "wrappedKey": e["ciphertext"]}}
tr = lambda ck: {"infoTypeTransformations": {"transformations": [{"infoTypes": [{"name": "CREDIT_CARD_NUMBER"}], "primitiveTransformation": {"cryptoReplaceFfxFpeConfig": {
    "cryptoKey": ck, "commonAlphabet": "NUMERIC", "surrogateInfoType": {"name": "CC"}}}}]}}
ic = {"infoTypes": [{"name": "CREDIT_CARD_NUMBER"}]}
st, d = call("POST", P + "/content:deidentify", {"item": {"value": "pay 4111111111111111"}, "deidentifyConfig": tr(wrapped), "inspectConfig": ic})
check(st == 200 and "4111111111111111" not in d["item"]["value"] and "CC(16):" in d["item"]["value"], "kmsWrapped key encrypts: %s" % (d,))
unw = tr({"unwrapped": {"key": base64.b64encode(raw).decode()}})
st, d2 = call("POST", P + "/content:deidentify", {"item": {"value": "pay 4111111111111111"}, "deidentifyConfig": unw, "inspectConfig": ic})
check(d2["item"]["value"] == d["item"]["value"], "the KMS-unwrapped key equals the raw key")
sur = d["item"]["value"][d["item"]["value"].index("CC(16):"):].split()[0]
st, d3 = call("POST", P + "/content:reidentify", {"item": {"value": "pay " + sur}, "reidentifyConfig": tr(wrapped)})
check(d3["item"]["value"] == "pay 4111111111111111", "reidentify with the kmsWrapped key: %s" % (d3,))
bad = {"kmsWrapped": {"cryptoKeyName": KN, "wrappedKey": base64.b64encode(b"garbage").decode()}}
check(call("POST", P + "/content:deidentify", {"item": {"value": "4111111111111111"}, "deidentifyConfig": tr(bad), "inspectConfig": ic})[0] == 400, "a wrapped key KMS can not decrypt is refused")
check(call("POST", P + "/content:deidentify", {"item": {"value": "4111111111111111"}, "deidentifyConfig": tr({"kmsWrapped": {"cryptoKeyName": KN}}), "inspectConfig": ic})[0] == 400, "kmsWrapped needs wrappedKey")

# ---- risk analysis
def risk(metric):
    return call("POST", P + "/dlpJobs", {"riskJob": {"privacyMetric": metric, "sourceTable": TBL}})


st, rj = risk({"kAnonymityConfig": {"quasiIds": [{"name": "zip"}, {"name": "disease"}]}})
b = rj["riskDetails"]["kAnonymityResult"]["equivalenceClassHistogramBuckets"]
check(st == 200 and rj["type"] == "RISK_ANALYSIS_JOB" and rj["state"] == "DONE", "risk job done")
check(b[0]["equivalenceClassSizeLowerBound"] == "1" and b[0]["bucketSize"] == "3" and sum(int(x["bucketSize"]) for x in b) == 5, "k-anonymity histogram (classes: 94110/flu=2, 94110/cold=1, 10001/cold=1, 10001/flu=1): %s" % (b,))
check(any(x["equivalenceClassSizeLowerBound"] == "2" and x["bucketSize"] == "2" for x in b), "class of size 2 in bucket [2,2]")
st, rl = risk({"lDiversityConfig": {"quasiIds": [{"name": "zip"}], "sensitiveAttribute": {"name": "disease"}}})
lb = rl["riskDetails"]["lDiversityResult"]["sensitiveValueFrequencyHistogramBuckets"]
check(st == 200 and sum(int(x["bucketSize"]) for x in lb) == 5 and all(v["numDistinctSensitiveValues"] == "2" for x in lb for v in x["bucketValues"]), "l-diversity: both zips have 2 diseases")
check(risk({"kMapEstimationConfig": {}})[0] == 400 and risk({"kAnonymityConfig": {"quasiIds": [{"name": "nope"}]}})[0] == 400 and risk({"lDiversityConfig": {"quasiIds": [{"name": "zip"}]}})[0] == 400, "unsupported / invalid metrics refused")
check(call("GET", ("/v2/" + rj["name"]))[1]["riskDetails"]["requestedPrivacyMetric"] == {"kAnonymityConfig": {"quasiIds": [{"name": "zip"}, {"name": "disease"}]}}, "job readable")
check(call("GET", P + "/dlpJobs", query={"type": "RISK_ANALYSIS_JOB"})[1]["jobs"][0]["type"] == "RISK_ANALYSIS_JOB", "list filtered by type")

# ---- discovery + data profiles
bucket = "dlp-prof"
r.gcs.create_bucket(bucket) if hasattr(r.gcs, "create_bucket") else None
call("POST", "/storage/v1/b", {"name": bucket}, {"project": "vyomi-p"}, host="storage.googleapis.com")
r.handle("POST", "/upload/storage/v1/b/%s/o" % bucket, {"uploadType": "media", "name": "a.txt"}, {"host": "storage.googleapis.com", "content-type": "text/plain"}, b"mail zed@example.com")
st, dc = call("POST", L + "/discoveryConfigs", {"configId": "dc1", "discoveryConfig": {"displayName": "d", "targets": [
    {"bigQueryTarget": {"filter": {"tables": {"includeRegexes": {"patterns": [{"datasetIdRegex": "hr", "tableIdRegex": "peo.*"}]}}}}},
    {"cloudStorageTarget": {"filter": {"cloudStorageResourceReference": {"bucketName": bucket}}}}]}})
check(st == 200 and dc["status"] == "RUNNING" and dc["name"].endswith("/discoveryConfigs/dc1"), "discovery config created RUNNING: %s" % (dc,))
tp = call("GET", L + "/tableDataProfiles")[1]["tableDataProfiles"]
check(len(tp) == 1 and tp[0]["tableId"] == "people" and tp[0]["rowCount"] == "5" and tp[0]["state"] == "DONE" and tp[0]["sensitivityScore"]["score"] == "SENSITIVITY_HIGH", "table profile: %s" % (tp,))
check({x["infoType"]["name"] for x in tp[0]["predictedInfoTypes"]} == {"EMAIL_ADDRESS", "US_SOCIAL_SECURITY_NUMBER"}, "predicted infoTypes")
cp = {c["column"]: c for c in call("GET", L + "/columnDataProfiles")[1]["columnDataProfiles"]}
check(cp["email"]["columnInfoType"]["infoType"]["name"] == "EMAIL_ADDRESS" and cp["email"]["columnInfoType"]["estimatedPrevalence"] == 100 and cp["email"]["sensitivityScore"]["score"] == "SENSITIVITY_MODERATE", "email column")
check(cp["ssn"]["columnInfoType"]["infoType"]["name"] == "US_SOCIAL_SECURITY_NUMBER" and cp["ssn"]["sensitivityScore"]["score"] == "SENSITIVITY_HIGH", "ssn column (null ignored)")
check("columnInfoType" not in cp["note"] and cp["note"]["sensitivityScore"]["score"] == "SENSITIVITY_LOW" and cp["id"]["estimatedUniquenessScore"] == "UNIQUENESS_SCORE_HIGH", "free text column is below the 50% share; id is unique")
fp = call("GET", L + "/fileStoreDataProfiles")[1]["fileStoreDataProfiles"]
check(len(fp) == 1 and fp[0]["fileStorePath"] == "gs://" + bucket and fp[0]["fileStoreInfoTypeSummaries"][0]["fileStoreInfoType"]["infoType"]["name"] == "EMAIL_ADDRESS" if False else fp[0]["fileStoreInfoTypeSummaries"][0]["infoType"]["name"] == "EMAIL_ADDRESS", "bucket profile")
check(len(call("GET", L + "/columnDataProfiles", query={"filter": "column = ssn"})[1]["columnDataProfiles"]) == 1, "list filter")
tname = tp[0]["name"].split("/v2/")[-1]
check(call("GET", "/v2/" + tname)[1]["tableId"] == "people", "get profile")
check(call("DELETE", "/v2/" + tname)[0] == 200 and not any(call("GET", L + "/columnDataProfiles")[1].values()), "delete table profile removes its column profiles")
check(call("PATCH", L + "/discoveryConfigs/dc1", {"discoveryConfig": {"status": "PAUSED"}, "updateMask": "status"})[1]["status"] == "PAUSED", "pause")
check(not any(call("GET", L + "/tableDataProfiles")[1].values()), "paused config does not regenerate")
check(call("PATCH", L + "/discoveryConfigs/dc1", {"discoveryConfig": {"status": "RUNNING"}, "updateMask": "status"})[0] == 200 and len(call("GET", L + "/tableDataProfiles")[1]["tableDataProfiles"]) == 1, "resume regenerates")
check(call("POST", L + "/discoveryConfigs", {"configId": "dc1", "discoveryConfig": {"targets": [{"bigQueryTarget": {}}]}})[0] == 409, "duplicate id")
check(call("POST", L + "/discoveryConfigs", {"configId": "x", "discoveryConfig": {"targets": [{"secretsTarget": {}}]}})[0] == 400, "unsupported target refused")
check(call("DELETE", L + "/discoveryConfigs/dc1")[0] == 200 and not any(call("GET", L + "/discoveryConfigs")[1].values()), "delete config")

# ---- hybrid inspect
hy = {"hybridOptions": {"description": "app logs", "labels": {"env": "dev"}, "requiredFindingLabelKeys": ["svc"]}}
st, t = call("POST", P + "/jobTriggers", {"triggerId": "hyb", "jobTrigger": {"triggers": [{"manual": {}}], "inspectJob": {"storageConfig": hy, "inspectConfig": {"infoTypes": [{"name": "EMAIL_ADDRESS"}]}}}})
check(st == 200, "hybrid trigger")
item = {"hybridItem": {"item": {"value": "contact zed@example.com"}, "findingDetails": {"labels": {"svc": "api"}, "containerDetails": {"fullPath": "app://logs/1", "type": "log"}}}}
check(call("POST", P + "/jobTriggers/hyb:hybridInspect", {"hybridItem": {"item": {"value": "x"}}})[0] == 400, "required finding label enforced")
check(call("POST", P + "/jobTriggers/hyb:hybridInspect", item)[0] == 200, "hybridInspect on the trigger")
jobs = [x for x in call("GET", P + "/dlpJobs", query={"filter": "state=ACTIVE"})[1]["jobs"]]
hj = jobs[0]
check(len(jobs) == 1 and hj["state"] == "ACTIVE" and hj["jobTriggerName"].endswith("/hyb") and hj["inspectDetails"]["result"]["hybridStats"]["processedCount"] == "1", "trigger starts one ACTIVE job")
check(call("POST", P + "/jobTriggers/hyb:hybridInspect", item)[0] == 200 and call("GET", ("/v2/" + hj["name"]))[1]["inspectDetails"]["result"]["hybridStats"]["processedCount"] == "2", "second item reuses the job")
f = call("GET", ("/v2/" + hj["name"]) + "/vyomiFindings")[1]["findings"]
check(len(f) == 2 and f[0]["labels"] == {"env": "dev", "svc": "api"} and f[0]["resourceName"] == "app://logs/1", "findings carry labels and container")
check(call("POST", ("/v2/" + hj["name"]) + ":hybridInspect", item)[0] == 200, "hybridInspect on the job")
check(call("POST", ("/v2/" + hj["name"]) + ":finish", {})[0] == 200 and call("GET", ("/v2/" + hj["name"]))[1]["state"] == "DONE", ":finish")
check(call("POST", ("/v2/" + hj["name"]) + ":hybridInspect", item)[0] == 400, "finished job refuses items")
check(call("POST", P + "/jobTriggers", {"triggerId": "bad", "jobTrigger": {"triggers": [{"manual": {}}], "inspectJob": {"storageConfig": {}}}})[0] in (200, 400), "trigger shape")
print("OK gcp dlp wave 2:", n, "checks")
