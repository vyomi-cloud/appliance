"""GCP Sensitive Data Protection (Cloud DLP v2) over the real AwsWireRouter: inspect, de-identify, templates, GCS jobs.
Run: PYTHONPATH=. python3 tests/conformance/test_gcp_dlp_core.py"""
import json
import sys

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


def call(method, path, body=None, query=None):
    out = r.handle(method, path, query or {}, {"host": "dlp.googleapis.com"}, json.dumps(body).encode() if body is not None else b"")
    return out["status"], json.loads(out["body"] or b"{}")


P = "/v2/projects/vyomi-p"
TEXT = ("Mail bob@example.com. Card 4111 1111 1111 1111 but 4111 1111 1111 1112 is not. SSN 123-45-6789 and 000-12-3456. "
        "Call (415) 555-2671. ip 203.0.113.7 not 999.1.1.1. key AKIAIOSFODNN7EXAMPLE")
st, d = call("POST", P + "/content:inspect", {"item": {"value": TEXT}, "inspectConfig": {"includeQuote": True}})
f = d["result"]["findings"]
q = {(x["infoType"]["name"], x["quote"]) for x in f}
check(st == 200, "inspect 200")
check(("EMAIL_ADDRESS", "bob@example.com") in q, "email")
check(("CREDIT_CARD_NUMBER", "4111 1111 1111 1111") in q and not any(x[1].endswith("1112") for x in q), "Luhn: valid card found, invalid skipped")
check(("US_SOCIAL_SECURITY_NUMBER", "123-45-6789") in q and not any(x[1] == "000-12-3456" for x in q), "SSN area rule")
check(("PHONE_NUMBER", "(415) 555-2671") in q, "phone")
check(("IP_ADDRESS", "203.0.113.7") in q and not any(x[1].startswith("999") for x in q), "ip octets")
check(("AWS_CREDENTIALS", "AKIAIOSFODNN7EXAMPLE") in q, "aws key")
ssn = next(x for x in f if x["infoType"]["name"] == "US_SOCIAL_SECURITY_NUMBER")
check(ssn["likelihood"] == "VERY_LIKELY" and ssn["location"]["codepointRange"]["start"] == str(TEXT.index("123-45-6789")), "SSN hotword -> VERY_LIKELY + offset")
check(all("quote" in x for x in f) and "quote" not in call("POST", P + "/content:inspect", {"item": {"value": "a@b.com"}})[1]["result"]["findings"][0], "quote only with includeQuote")
st, d = call("POST", P + "/content:inspect", {"item": {"value": "id 123-45-6789"}, "inspectConfig": {"minLikelihood": "LIKELY"}})
check(d["result"] == {} or d["result"].get("findings", []) == [], "minLikelihood filters POSSIBLE SSN")
st, d = call("POST", P + "/content:inspect", {"item": {"value": TEXT}, "inspectConfig": {"infoTypes": [{"name": "EMAIL_ADDRESS"}, {"name": "PHONE_NUMBER"}], "limits": {"maxFindingsPerRequest": 1}}})
check(len(d["result"]["findings"]) == 1, "maxFindingsPerRequest")
check(call("POST", P + "/content:inspect", {"item": {"value": "x"}, "inspectConfig": {"infoTypes": [{"name": "NOPE"}]}})[0] == 400, "unknown infoType 400")
sa = json.dumps({"type": "service_account", "project_id": "p", "private_key": "-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----\n", "client_email": "x@p.iam.gserviceaccount.com"})
st, d = call("POST", P + "/content:inspect", {"item": {"value": "creds: " + sa}, "inspectConfig": {"infoTypes": [{"name": "GCP_CREDENTIALS"}]}})
check([x["infoType"]["name"] for x in d["result"]["findings"]] == ["GCP_CREDENTIALS"], "GCP_CREDENTIALS service account json")
st, d = call("POST", P + "/content:inspect", {"item": {"value": "order ZX-9981 shipped"}, "inspectConfig": {"customInfoTypes": [
    {"infoType": {"name": "ORDER_ID"}, "regex": {"pattern": r"[A-Z]{2}-\d{4}"}}, {"infoType": {"name": "CODEWORD"}, "dictionary": {"wordList": {"words": ["shipped"]}}}]}})
check({x["infoType"]["name"] for x in d["result"]["findings"]} == {"ORDER_ID", "CODEWORD"}, "custom regex + dictionary")
st, d = call("POST", P + "/content:inspect", {"item": {"table": {"headers": [{"name": "mail"}, {"name": "n"}], "rows": [{"values": [{"stringValue": "a@b.io"}, {"stringValue": "x"}]}]}}})
check(d["result"]["findings"][0]["location"]["contentLocations"][0]["recordLocation"]["fieldId"]["name"] == "mail", "table record location")

# de-identify
key = {"unwrapped": {"key": "AAAAAAAAAAAAAAAAAAAAAA=="}}
cfg = {"infoTypeTransformations": {"transformations": [
    {"infoTypes": [{"name": "CREDIT_CARD_NUMBER"}], "primitiveTransformation": {"cryptoReplaceFfxFpeConfig": {"cryptoKey": key, "commonAlphabet": "NUMERIC", "surrogateInfoType": {"name": "CC"}}}},
    {"infoTypes": [{"name": "EMAIL_ADDRESS"}], "primitiveTransformation": {"replaceWithInfoTypeConfig": {}}},
    {"infoTypes": [{"name": "US_SOCIAL_SECURITY_NUMBER"}], "primitiveTransformation": {"characterMaskConfig": {"maskingCharacter": "#", "numberToMask": 5, "charactersToIgnore": [{"charactersToSkip": "-"}]}}},
    {"infoTypes": [{"name": "PHONE_NUMBER"}], "primitiveTransformation": {"redactConfig": {}}},
    {"infoTypes": [{"name": "IP_ADDRESS"}], "primitiveTransformation": {"cryptoHashConfig": {"cryptoKey": key}}},
    {"infoTypes": [{"name": "AWS_CREDENTIALS"}], "primitiveTransformation": {"replaceConfig": {"newValue": {"stringValue": "[KEY]"}}}}]}}
TEXT2 = TEXT.replace("4111 1111 1111 1111", "4111111111111111")
st, d = call("POST", P + "/content:deidentify", {"item": {"value": TEXT2}, "deidentifyConfig": cfg})
out = d["item"]["value"]
check(st == 200 and "bob@example.com" not in out and "[EMAIL_ADDRESS]" in out, "replaceWithInfoType")
check("###-##-6789" in out, "characterMask keeps skipped chars + tail")
check("(415)" not in out and "[KEY]" in out and "203.0.113.7" not in out, "redact / replace / hash")
check("4111111111111111" not in out and "CC(16):" in out, "FPE surrogate")
check(d["overview"]["transformationSummaries"], "overview summaries")
sur = out[out.index("CC(16):"):].split()[0]
st, d2 = call("POST", P + "/content:reidentify", {"item": {"value": "pay " + sur}, "reidentifyConfig": {"infoTypeTransformations": {"transformations": [cfg["infoTypeTransformations"]["transformations"][0]]}}})
check(d2["item"]["value"] == "pay 4111111111111111", "reidentify round trip: " + str(d2))
st, d3 = call("POST", P + "/content:deidentify", {"item": {"value": "4111111111111111"}, "deidentifyConfig": cfg})
st, d4 = call("POST", P + "/content:deidentify", {"item": {"value": "4111111111111111"}, "deidentifyConfig": cfg})
check(d3["item"]["value"] == d4["item"]["value"], "FPE deterministic for the same key")
check(call("POST", P + "/content:deidentify", {"item": {"value": "x"}, "deidentifyConfig": {"infoTypeTransformations": {"transformations": [{"primitiveTransformation": {"dateShiftConfig": {}}}]}}})[0] in (200, 400), "dateShift handled")

# templates
st, t = call("POST", P + "/inspectTemplates", {"inspectTemplate": {"displayName": "emails", "inspectConfig": {"infoTypes": [{"name": "EMAIL_ADDRESS"}], "includeQuote": True}}, "templateId": "emails"})
check(st == 200 and t["name"] == P[4:] + "/inspectTemplates/emails", "inspectTemplate create")
check(call("POST", P + "/inspectTemplates", {"inspectTemplate": {"displayName": "x"}, "templateId": "emails"})[0] == 409, "duplicate template 409")
st, d = call("POST", P + "/content:inspect", {"item": {"value": TEXT}, "inspectTemplateName": t["name"]})
check([x["infoType"]["name"] for x in d["result"]["findings"]] == ["EMAIL_ADDRESS"], "inspect via template")
check(call("PATCH", P + "/inspectTemplates/emails", {"inspectTemplate": {"description": "d"}, "updateMask": "description"})[1]["description"] == "d", "template patch")
check(len(call("GET", P + "/inspectTemplates")[1]["inspectTemplates"]) == 1, "template list")
call("POST", P + "/deidentifyTemplates", {"deidentifyTemplate": {"deidentifyConfig": cfg}, "templateId": "mask"})
st, d = call("POST", P + "/content:deidentify", {"item": {"value": "x bob@example.com"}, "deidentifyTemplateName": P[4:] + "/deidentifyTemplates/mask"})
check(d["item"]["value"] == "x [EMAIL_ADDRESS]", "deidentify via template")
check(call("DELETE", P + "/inspectTemplates/emails")[0] == 200 and call("GET", P + "/inspectTemplates/emails")[0] == 404, "template delete")

# Cloud Storage jobs
H = {"host": "storage.googleapis.com"}
r.handle("POST", "/storage/v1/b", {"project": "vyomi-p"}, H, json.dumps({"name": "pii-bucket"}).encode())
r.handle("POST", "/upload/storage/v1/b/pii-bucket/o", {"uploadType": "media", "name": "a/customers.csv"}, {**H, "content-type": "text/csv"}, b"name,mail\nann,ann@corp.io\nbo,bo@corp.io\n")
r.handle("POST", "/upload/storage/v1/b/pii-bucket/o", {"uploadType": "media", "name": "a/note.txt"}, {**H, "content-type": "text/plain"}, b"ssn 123-45-6789")
r.handle("POST", "/upload/storage/v1/b/pii-bucket/o", {"uploadType": "media", "name": "z/other.txt"}, {**H, "content-type": "text/plain"}, b"mail zed@corp.io")
job = {"inspectJob": {"storageConfig": {"cloudStorageOptions": {"fileSet": {"url": "gs://pii-bucket/a/*"}}},
                      "inspectConfig": {"infoTypes": [{"name": "EMAIL_ADDRESS"}, {"name": "US_SOCIAL_SECURITY_NUMBER"}]}}, "jobId": "scan1"}
st, j = call("POST", P + "/dlpJobs", job)
check(st == 200 and j["state"] == "DONE" and j["name"].endswith("/dlpJobs/scan1"), "job runs")
stats = {s["infoType"]["name"]: s["count"] for s in j["inspectDetails"]["result"]["infoTypeStats"]}
check(stats == {"EMAIL_ADDRESS": "2", "US_SOCIAL_SECURITY_NUMBER": "1"}, "job stats only under a/: %s" % stats)
fnd = call("GET", P + "/dlpJobs/scan1/vyomiFindings")[1]["findings"]
check({x["resourceName"] for x in fnd} == {"gs://pii-bucket/a/customers.csv", "gs://pii-bucket/a/note.txt"}, "findings name objects")
check(call("POST", P + "/dlpJobs", job)[0] == 409, "duplicate job id")
check(call("POST", P + "/dlpJobs", {"inspectJob": {"storageConfig": {"cloudStorageOptions": {"fileSet": {"url": "gs://nobucket/*"}}}}})[0] == 404, "missing bucket 404")
check(call("POST", P + "/dlpJobs", {"inspectJob": {"storageConfig": {"bigQueryOptions": {}}}})[0] == 400, "BigQuery source refused")
check(len(call("GET", P + "/dlpJobs", query={"filter": "state=DONE"})[1]["jobs"]) == 1, "job list filter")
st, tr = call("POST", P + "/jobTriggers", {"jobTrigger": {"displayName": "nightly", "inspectJob": job["inspectJob"], "triggers": [{"schedule": {"recurrencePeriodDuration": "86400s"}}]}, "triggerId": "nightly"})
check(st == 200 and tr["status"] == "HEALTHY", "trigger create")
st, j2 = call("POST", P + "/jobTriggers/nightly:activate", {})
check(st == 200 and j2["jobTriggerName"].endswith("/jobTriggers/nightly") and j2["state"] == "DONE", "trigger activate runs a job")
check(call("POST", P + "/jobTriggers", {"jobTrigger": {"inspectJob": job["inspectJob"]}})[0] == 400, "trigger needs triggers[]")
check(call("DELETE", P + "/jobTriggers/nightly")[0] == 200 and call("GET", P + "/jobTriggers/nightly")[0] == 404, "trigger delete")
check(call("DELETE", P + "/dlpJobs/scan1")[0] == 200, "job delete")
check(len(call("GET", "/v2/infoTypes")[1]["infoTypes"]) >= 10, "infoTypes list")
print("OK gcp dlp:", n, "checks")
