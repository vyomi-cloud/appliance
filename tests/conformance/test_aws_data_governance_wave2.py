"""Wave 2 of Macie2 / Detective / Audit Manager / Signer (offline, in-memory AwsWireRouter).

Run: PYTHONPATH=. python3 tests/conformance/test_aws_data_governance_wave2.py
Signer asymmetric checks run only where `cryptography` is importable; the HMAC fallback is exercised by forcing HAVE_CRYPTO off.
"""
import base64
import gzip
import io
import json
import shutil
import subprocess
import tarfile
import tempfile
import zipfile

from core import auditmanager_core, detective_core, macie_core, signer_core
from core.aws_wire_router import AwsWireRouter
AwsWireRouter.STRICT_GCP_PROJECT = False


def _check(name, cond):
    if not cond:
        raise AssertionError(name)
    print(f"  ok  {name}")


def call(r, svc, method, path, body=None, data=None):
    h = {"authorization": f"AWS4-HMAC-SHA256 Credential=T/20261104/us-east-1/{svc}/aws4_request, SignedHeaders=host, Signature=0"}
    p, _, qs = path.partition("?")
    q = {k: v for k, _, v in (x.partition("=") for x in qs.split("&") if x)}
    out = r.handle(method, p, q, h, data if data is not None else (json.dumps(body).encode() if body is not None else b""))
    try:
        return out["status"], json.loads(out["body"]) if out["body"] else {}
    except ValueError:
        return out["status"], out["body"]


def put(r, path, data):
    return call(r, "s3", "PUT", path, data=data)


def zipb(files):
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w") as z:
        for n, d in files.items():
            z.writestr(n, d)
    return bio.getvalue()


def tarb(files):
    bio = io.BytesIO()
    with tarfile.open(fileobj=bio, mode="w:gz") as t:
        for n, d in files.items():
            ti = tarfile.TarInfo(n)
            ti.size = len(d)
            t.addfile(ti, io.BytesIO(d))
    return bio.getvalue()


def macie(r):
    print("-- Macie")
    for b in ("lake", "other"):
        call(r, "s3", "PUT", f"/{b}")
    put(r, "/lake/people.csv", b"id,contact,note\n1,ann@example.com,hello\n2,bob@example.org,4111 1111 1111 1111\n")
    put(r, "/lake/rec.json", json.dumps({"user": {"email": "z@example.com"}, "items": [{"cc": "4111111111111111"}]}).encode())
    put(r, "/lake/bundle.zip", zipb({"a.txt": "mail me at q@example.com", "sub/b.txt": "nothing", "c.csv": "x,y\n123-45-6789,k\n"}))
    put(r, "/lake/logs.txt.gz", gzip.compress(b"key AKIAIOSFODNN7EXAMPLE leaked"))
    put(r, "/lake/arch.tgz", tarb({"in.txt": b"jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghij"}))
    put(r, "/lake/bin.dat", bytes(range(200, 256)))
    call(r, "macie2", "POST", "/macie", {})
    st, j = call(r, "macie2", "POST", "/jobs", {"jobType": "ONE_TIME", "name": "all", "s3JobDefinition": {"bucketDefinitions": [{"accountId": "1", "buckets": ["lake"]}]}})
    _check("job RUNNING", call(r, "macie2", "GET", f"/jobs/{j['jobId']}")[1]["jobStatus"] == "RUNNING")
    _check("pause job", call(r, "macie2", "PATCH", f"/jobs/{j['jobId']}", {"jobStatus": "PAUSED"})[0] == 200)
    call(r, "macie2", "POST", "/vyomi/clock/advance", {"seconds": 100})
    _check("paused job does not progress", call(r, "macie2", "GET", f"/jobs/{j['jobId']}")[1]["jobStatus"] == "PAUSED")
    call(r, "macie2", "PATCH", f"/jobs/{j['jobId']}", {"jobStatus": "RUNNING"})
    st, adv = call(r, "macie2", "POST", "/vyomi/clock/advance", {"seconds": 31})
    _check("advance completes job", j["jobId"] in adv["jobsCompleted"] and call(r, "macie2", "GET", f"/jobs/{j['jobId']}")[1]["jobStatus"] == "COMPLETE")
    _check("bad advance 400", call(r, "macie2", "POST", "/vyomi/clock/advance", {"seconds": -1})[0] == 400)
    ids = call(r, "macie2", "POST", "/findings", {"findingCriteria": {"criterion": {"category": {"eq": ["CLASSIFICATION"]}}}})[1]["findingIds"]
    fs = {f["resourcesAffected"]["s3Object"]["key"]: f for f in call(r, "macie2", "POST", "/findings/describe", {"findingIds": ids})[1]["findings"]}
    _check("csv/json/zip/gz/tgz found, binary skipped", set(fs) == {"people.csv", "rec.json", "bundle.zip", "logs.txt.gz", "arch.tgz"})
    det = lambda f: {d["type"]: d for c in f["classificationDetails"]["result"]["sensitiveData"] for d in c["detections"]}  # noqa: E731
    cells = det(fs["people.csv"])["EMAIL_ADDRESS"]["occurrences"]["cells"]
    _check("csv cell occurrences (row/column/columnName)", {(c["row"], c["columnName"]) for c in cells} == {(2, "contact"), (3, "contact")} and fs["people.csv"]["classificationDetails"]["result"]["mimeType"] == "text/csv")
    _check("csv card in note column", det(fs["people.csv"])["CREDIT_CARD_NUMBER"]["occurrences"]["cells"][0]["columnName"] == "note")
    recs = {d["occurrences"]["records"][0]["jsonPath"] for d in det(fs["rec.json"]).values()}
    _check("json record jsonPath occurrences", recs == {"$.user.email", "$.items[0].cc"})
    zd = det(fs["bundle.zip"])
    _check("zip members scanned", set(zd) == {"EMAIL_ADDRESS", "USA_SOCIAL_SECURITY_NUMBER"} and zd["EMAIL_ADDRESS"]["occurrences"]["vyomiArchiveMembers"] == ["a.txt"]
           and zd["USA_SOCIAL_SECURITY_NUMBER"]["occurrences"]["vyomiArchiveMembers"] == ["c.csv"] and fs["bundle.zip"]["classificationDetails"]["result"]["mimeType"] == "application/zip")
    _check("gzip expanded", "AWS_CREDENTIALS" in det(fs["logs.txt.gz"]))
    _check("tar.gz expanded", "JSON_WEB_TOKEN" in det(fs["arch.tgz"]))
    _check("origin type recorded", fs["people.csv"]["classificationDetails"]["originType"] == "SENSITIVE_DATA_DISCOVERY_JOB")
    # zip bomb guard
    put(r, "/other/bomb.zip", zipb({f"f{i}.txt": "a@b.co" for i in range(300)}))
    cr = call(r, "macie2", "POST", "/jobs", {"jobType": "ONE_TIME", "name": "bomb", "s3JobDefinition": {"bucketDefinitions": [{"accountId": "1", "buckets": ["other"]}]}})[1]
    call(r, "macie2", "POST", "/vyomi/clock/advance", {"seconds": 31})
    bomb = [f for f in call(r, "macie2", "POST", "/findings/describe", {"findingIds": call(r, "macie2", "POST", "/findings", {"findingCriteria": {"criterion": {"resourcesAffected.s3Bucket.name": {"eq": ["other"]}, "category": {"eq": ["CLASSIFICATION"]}}}})[1]["findingIds"]})[1]["findings"]]
    _check("archive member cap (200)", bomb and bomb[0]["classificationDetails"]["result"]["sensitiveData"][0]["detections"][0]["count"] == 200)
    # cancelled job never scans
    cj = call(r, "macie2", "POST", "/jobs", {"jobType": "ONE_TIME", "name": "c", "s3JobDefinition": {"bucketDefinitions": [{"accountId": "1", "buckets": ["lake"]}]}})[1]
    call(r, "macie2", "PATCH", f"/jobs/{cj['jobId']}", {"jobStatus": "CANCELLED"})
    call(r, "macie2", "POST", "/vyomi/clock/advance", {"seconds": 100})
    _check("cancelled job stays cancelled", call(r, "macie2", "GET", f"/jobs/{cj['jobId']}")[1]["jobStatus"] == "CANCELLED")
    # scheduled job runs again after its period
    sj = call(r, "macie2", "POST", "/jobs", {"jobType": "SCHEDULED", "name": "daily", "scheduleFrequency": {"dailySchedule": {}}, "initialRun": True,
                                             "s3JobDefinition": {"bucketDefinitions": [{"accountId": "1", "buckets": ["lake"]}]}})[1]
    call(r, "macie2", "POST", "/vyomi/clock/advance", {"seconds": 31})
    d1 = call(r, "macie2", "GET", f"/jobs/{sj['jobId']}")[1]
    _check("scheduled job IDLE after first run", d1["jobStatus"] == "IDLE" and d1["statistics"]["numberOfRuns"] == 1.0)
    call(r, "macie2", "POST", "/vyomi/clock/advance", {"seconds": 86431})
    d2 = call(r, "macie2", "GET", f"/jobs/{sj['jobId']}")[1]
    _check("scheduled job re-ran after a day", d2["statistics"]["numberOfRuns"] == 2.0 and d2["jobStatus"] == "IDLE")

    # findings filters = archive rules
    cid = call(r, "macie2", "POST", "/findingsfilters", {"name": "mute-csv", "action": "ARCHIVE", "findingCriteria": {"criterion": {"resourcesAffected.s3Object.extension": {"eq": ["csv"]}}}})
    _check("create filter", cid[0] == 200 and cid[1]["id"])
    _check("dup filter 409", call(r, "macie2", "POST", "/findingsfilters", {"name": "mute-csv", "action": "NOOP", "findingCriteria": {"criterion": {"type": {"eq": ["x"]}}}})[0] == 409)
    _check("bad filter 400", call(r, "macie2", "POST", "/findingsfilters", {"name": "z", "action": "BAD", "findingCriteria": {}})[0] == 400)
    arch = lambda: call(r, "macie2", "POST", "/findings", {"findingCriteria": {"criterion": {"archived": {"eq": ["true"]}}}})[1]["findingIds"]  # noqa: E731
    _check("matching findings archived", {call(r, "macie2", "POST", "/findings/describe", {"findingIds": [i]})[1]["findings"][0]["resourcesAffected"]["s3Object"]["key"] for i in arch()} == {"people.csv"})
    _check("filter listed + got", call(r, "macie2", "GET", "/findingsfilters")[1]["findingsFilterListItems"][0]["name"] == "mute-csv" and call(r, "macie2", "GET", f"/findingsfilters/{cid[1]['id']}")[1]["action"] == "ARCHIVE")
    _check("archived flag not leaking internals", "_archivedBy" not in call(r, "macie2", "POST", "/findings/describe", {"findingIds": arch()})[1]["findings"][0])
    call(r, "macie2", "PATCH", f"/findingsfilters/{cid[1]['id']}", {"action": "NOOP"})
    _check("ARCHIVE->NOOP unarchives", arch() == [])
    call(r, "macie2", "PATCH", f"/findingsfilters/{cid[1]['id']}", {"action": "ARCHIVE"})
    _check("NOOP->ARCHIVE archives again", len(arch()) >= 1)
    call(r, "macie2", "DELETE", f"/findingsfilters/{cid[1]['id']}")
    _check("delete filter unarchives", arch() == [])
    _check("filter 404", call(r, "macie2", "GET", f"/findingsfilters/{cid[1]['id']}")[0] == 404)
    one = call(r, "macie2", "POST", "/findings", {})[1]["findingIds"][0]
    call(r, "macie2", "POST", "/vyomi/findings/archive", {"findingIds": [one], "archived": True})
    _check("manual archive", arch() == [one])
    call(r, "macie2", "POST", "/vyomi/findings/archive", {"findingIds": [one], "archived": False})
    _check("manual unarchive", arch() == [])

    # custom identifier test
    t = call(r, "macie2", "POST", "/custom-data-identifiers/test", {"regex": "EMP-[0-9]{3}", "sampleText": "EMP-111 EMP-222 x EMP-333", "ignoreWords": ["emp-222"]})
    _check("test CDI ignoreWords", t[0] == 200 and t[1]["matchCount"] == 2)
    t = call(r, "macie2", "POST", "/custom-data-identifiers/test", {"regex": "EMP-[0-9]{3}", "sampleText": "badge EMP-111 and EMP-222 far away", "keywords": ["badge"], "maximumMatchDistance": 5})
    _check("test CDI keyword proximity", t[1]["matchCount"] == 1)
    _check("test CDI bad regex", call(r, "macie2", "POST", "/custom-data-identifiers/test", {"regex": "([", "sampleText": "x"})[0] == 400)

    # automated discovery + sensitivity score
    _check("no profile before discovery", call(r, "macie2", "GET", "/resource-profiles?resourceArn=arn:aws:s3:::lake")[0] == 404)
    _check("discovery default DISABLED", call(r, "macie2", "GET", "/automated-discovery/configuration")[1]["status"] == "DISABLED")
    _check("enable discovery", call(r, "macie2", "PUT", "/automated-discovery/configuration", {"status": "ENABLED"})[0] == 200)
    _check("bad status", call(r, "macie2", "PUT", "/automated-discovery/configuration", {"status": "X"})[0] == 400)
    cfg = call(r, "macie2", "GET", "/automated-discovery/configuration")[1]
    _check("discovery enabled", cfg["status"] == "ENABLED" and cfg["firstEnabledAt"])
    st, adv = call(r, "macie2", "POST", "/vyomi/clock/advance", {"seconds": 61})
    _check("clock runs the discovery pass", adv["automatedDiscoveryRan"] is True)
    prof = call(r, "macie2", "GET", "/resource-profiles?resourceArn=arn:aws:s3:::lake")[1]
    _check("lake scored high", prof["sensitivityScore"] > 30 and prof["statistics"]["totalItemsSensitive"] >= 5 and prof["sensitivityScoreOverridden"] is False)
    clean = call(r, "macie2", "GET", "/resource-profiles?resourceArn=arn:aws:s3:::other")[1]
    _check("bucket with only bomb scores > clean", clean["sensitivityScore"] >= 1)
    bk = {x["bucketName"]: x for x in call(r, "macie2", "POST", "/datasources/s3", {})[1]["buckets"]}
    _check("DescribeBuckets carries the score", bk["lake"]["sensitivityScore"] == prof["sensitivityScore"])
    dets = call(r, "macie2", "GET", "/resource-profiles/detections?resourceArn=arn:aws:s3:::lake")[1]["detections"]
    _check("profile detections", {d["id"] for d in dets} >= {"EMAIL_ADDRESS", "CREDIT_CARD_NUMBER", "AWS_CREDENTIALS"})
    call(r, "macie2", "PATCH", "/resource-profiles/detections?resourceArn=arn:aws:s3:::lake", {"suppressDataIdentifiers": [{"id": d["id"], "type": "MANAGED"} for d in dets if d["id"] != "EMAIL_ADDRESS"]})
    _check("suppressing detections lowers score", call(r, "macie2", "GET", "/resource-profiles?resourceArn=arn:aws:s3:::lake")[1]["sensitivityScore"] < prof["sensitivityScore"])
    call(r, "macie2", "PATCH", "/resource-profiles?resourceArn=arn:aws:s3:::lake", {"sensitivityScoreOverride": 7})
    _check("score override", call(r, "macie2", "GET", "/resource-profiles?resourceArn=arn:aws:s3:::lake")[1]["sensitivityScore"] == 7)
    _check("bad override", call(r, "macie2", "PATCH", "/resource-profiles?resourceArn=arn:aws:s3:::lake", {"sensitivityScoreOverride": 500})[0] == 400)
    _check("artifacts", len(call(r, "macie2", "GET", "/resource-profiles/artifacts?resourceArn=arn:aws:s3:::lake")[1]["artifacts"]) >= 5)
    sc = call(r, "macie2", "GET", "/classification-scopes")[1]["classificationScopes"][0]["id"]
    call(r, "macie2", "PATCH", f"/classification-scopes/{sc}", {"s3": {"excludes": {"bucketNames": ["other"], "operation": "ADD"}}})
    _check("scope exclusion stored", call(r, "macie2", "GET", f"/classification-scopes/{sc}")[1]["s3"]["excludes"]["bucketNames"] == ["other"])
    tid = call(r, "macie2", "GET", "/templates/sensitivity-inspections")[1]["sensitivityInspectionTemplates"][0]["id"]
    call(r, "macie2", "PUT", f"/templates/sensitivity-inspections/{tid}", {"excludes": {"managedDataIdentifierIds": ["EMAIL_ADDRESS"]}})
    _check("template stored", call(r, "macie2", "GET", f"/templates/sensitivity-inspections/{tid}")[1]["excludes"]["managedDataIdentifierIds"] == ["EMAIL_ADDRESS"])
    call(r, "macie2", "POST", "/vyomi/clock/advance", {"seconds": 86400})
    _check("excluded bucket loses its profile", call(r, "macie2", "GET", "/resource-profiles?resourceArn=arn:aws:s3:::other")[0] == 404)
    _check("search resources", len(call(r, "macie2", "POST", "/datasources/search-resources", {})[1]["matchingResources"]) == 2)
    arn = f"arn:aws:macie2:us-east-1:123456789012:classification-job/{j['jobId']}"
    call(r, "macie2", "POST", f"/tags/{arn}", {"tags": {"a": "1", "b": "2"}})
    call(r, "macie2", "DELETE", f"/tags/{arn}?tagKeys=a")
    _check("untag", call(r, "macie2", "GET", f"/tags/{arn}")[1]["tags"] == {"b": "2"})


def detective(r):
    print("-- Detective")
    g = call(r, "detective", "POST", "/graph", {})[1]["GraphArn"]
    call(r, "detective", "POST", f"/tags/{g}", {"Tags": {"a": "1", "b": "2"}})
    call(r, "detective", "DELETE", f"/tags/{g}?tagKeys=a")
    _check("UntagResource", call(r, "detective", "GET", f"/tags/{g}")[1]["Tags"] == {"b": "2"})
    store = AwsWireRouter().s3
    gr = json.loads(detective_core.dispatch(store, "POST", "/graph", b"{}")["body"])["GraphArn"]
    rows = [{"id": "f1", "rule": "audit-log-disabled", "type": "Stealth:IAMUser/CloudTrailLoggingDisabled", "severity": "HIGH", "title": "Audit logging was disabled", "actor": "mallory",
             "resource": "trail", "description": "from 203.0.113.9", "count": 3, "firstSeen": "2026-12-01T00:00:00Z", "lastSeen": "2026-12-02T00:00:00Z"},
            {"id": "f2", "rule": "priv-escalation", "type": "PrivilegeEscalation:IAMUser/AdministrativePermissions", "severity": "MEDIUM", "title": "Admin granted", "actor": "mallory",
             "resource": "identity:mallory", "description": "x", "count": 1, "firstSeen": "2026-12-03T00:00:00Z", "lastSeen": "2026-12-03T00:00:00Z"},
            {"id": "f3", "rule": "storage-public", "type": "Policy:S3/BucketAnonymousAccessGranted", "severity": "LOW", "title": "Public", "actor": "other", "resource": "arn:aws:s3:::pub-bucket",
             "description": "bucket opened", "count": 1, "firstSeen": "2026-12-04T00:00:00Z", "lastSeen": "2026-12-04T00:00:00Z"}]
    th = lambda: rows  # noqa: E731

    def d(path, body, method="POST", threats=th):
        out = detective_core.dispatch(store, method, path, json.dumps(body).encode(), threats=threats)
        return out["status"], json.loads(out["body"]) if out["body"] else {}
    st, inv = d("/investigations/startInvestigation", {"GraphArn": gr, "EntityArn": "arn:aws:iam::123456789012:user/mallory"})
    ind = d("/investigations/listIndicators", {"GraphArn": gr, "InvestigationId": inv["InvestigationId"]})[1]["Indicators"]
    kinds = [i["IndicatorType"] for i in ind]
    _check("enriched indicators", kinds.count("RELATED_FINDING") == 2 and kinds.count("TTP_OBSERVED") == 2 and kinds.count("RELATED_FINDING_GROUP") == 1)
    ttp = {i["IndicatorDetail"]["TTPsObservedDetail"]["Tactic"] for i in ind if i["IndicatorType"] == "TTP_OBSERVED"}
    _check("TTP tactics from the fixed table", ttp == {"Defense Evasion", "Privilege Escalation"})
    _check("indicator type filter", {i["IndicatorType"] for i in d("/investigations/listIndicators", {"GraphArn": gr, "InvestigationId": inv["InvestigationId"], "IndicatorType": "TTP_OBSERVED"})[1]["Indicators"]} == {"TTP_OBSERVED"})
    fg = d("/vyomi/finding-groups", {"GraphArn": gr})[1]["FindingGroups"]
    m = next(x for x in fg if x["Actor"] == "mallory")
    _check("finding groups by actor", len(fg) == 2 and m["FindingCount"] == 2 and m["Severity"] == "HIGH" and set(m["Tactics"]) == ttp)
    pr = d("/vyomi/entity-profile", {"GraphArn": gr, "EntityArn": "arn:aws:iam::123456789012:user/mallory"})[1]
    _check("entity profile", pr["FindingCount"] == 2 and pr["Severity"] == "HIGH" and pr["FirstSeen"] == "2026-12-01T00:00:00Z" and pr["InvestigationIds"] == [inv["InvestigationId"]])
    _check("profile rejects non-IAM", d("/vyomi/entity-profile", {"GraphArn": gr, "EntityArn": "nope"})[0] == 400)
    ip = d("/vyomi/investigate", {"GraphArn": gr, "IpAddress": "203.0.113.9"})[1]
    _check("investigate by IP", ip["EntityType"] == "IP_ADDRESS" and ip["FindingCount"] == 1)
    gi = d("/investigations/getInvestigation", {"GraphArn": gr, "InvestigationId": ip["InvestigationId"]})[1]
    _check("IP investigation readable", gi["EntityArn"] == "203.0.113.9" and gi["Severity"] == "HIGH")
    arn = d("/vyomi/investigate", {"GraphArn": gr, "EntityArn": "arn:aws:s3:::pub-bucket"})[1]
    _check("investigate by ARN", arn["EntityType"] == "ARN" and arn["FindingCount"] == 1)
    _check("investigate needs exactly one subject", d("/vyomi/investigate", {"GraphArn": gr})[0] == 400 and d("/vyomi/investigate", {"GraphArn": gr, "IpAddress": "999.1.1.1"})[0] == 400)
    _check("list includes extension investigations", len(d("/investigations/listInvestigations", {"GraphArn": gr})[1]["InvestigationDetails"]) == 3)


def audit(r):
    print("-- Audit Manager")
    call(r, "auditmanager", "POST", "/account/registerAccount", {})
    fw = call(r, "auditmanager", "GET", "/assessmentFrameworks?frameworkType=Standard")[1]["frameworkMetadataList"]
    names = {f["complianceType"]: f for f in fw}
    _check("PCI/HIPAA/SOC2 present and labelled subsets", {"PCI DSS", "HIPAA", "SOC 2"} <= set(names) and all("Vyomi subset" in f["name"] for f in names.values()))
    full = call(r, "auditmanager", "GET", f"/assessmentFrameworks/{names['PCI DSS']['id']}")[1]["framework"]
    kws = {c["controlMappingSources"][0]["sourceKeyword"]["keywordValue"] for cs in full["controlSets"] for c in cs["controls"]}
    _check("controls map to Config rule identifiers", {"S3_BUCKET_SSL_REQUESTS_ONLY", "RESTRICTED_INCOMING_TRAFFIC", "ENCRYPTED_VOLUMES"} <= kws)
    call(r, "s3", "PUT", "/secure")
    call(r, "s3", "PUT", "/insecure")
    call(r, "s3", "PUT", "/secure?policy", data=json.dumps({"Version": "2012-10-17", "Statement": [{"Effect": "Deny", "Principal": "*", "Action": "s3:*", "Resource": ["arn:aws:s3:::secure", "arn:aws:s3:::secure/*"],
                                                                                                "Condition": {"Bool": {"aws:SecureTransport": "false"}}}]}).encode())
    call(r, "s3", "PUT", "/audit-reports")
    ab = {"name": "pci-q4", "frameworkId": names["PCI DSS"]["id"], "assessmentReportsDestination": {"destinationType": "S3", "destination": "s3://audit-reports/out"},
          "scope": {"awsAccounts": [{"id": "123456789012"}]}, "roles": [{"roleType": "PROCESS_OWNER", "roleArn": "arn:aws:iam::123456789012:role/owner"}]}
    asm = call(r, "auditmanager", "POST", "/assessments", ab)[1]["assessment"]
    aid = asm["metadata"]["id"]
    folders = call(r, "auditmanager", "GET", f"/assessments/{aid}/evidenceFolders")[1]["evidenceFolders"]
    ssl = next(f for f in folders if f["controlName"] == "Ensure S3 buckets require TLS")
    ev = call(r, "auditmanager", "GET", f"/assessments/{aid}/controlSets/{ssl['controlSetId']}/evidenceFolders/{ssl['id']}/evidence")[1]["evidence"]
    res = {e["resourcesIncluded"][0]["arn"]: e["complianceCheck"] for e in ev}
    _check("SSL-only evidence from the bucket policy", res.get("arn:aws:s3:::secure") == "COMPLIANT" and res.get("arn:aws:s3:::insecure") == "NON_COMPLIANT")
    _check("config-only checks carry no evidence without the Config core", not any(f["controlName"] == "Ensure EBS volumes are encrypted" for f in folders))
    one = call(r, "auditmanager", "GET", f"/assessments/{aid}/controlSets/{ssl['controlSetId']}/evidenceFolders/{ssl['id']}/evidence/{ev[0]['id']}")
    _check("GetEvidence", one[0] == 200 and one[1]["evidence"]["id"] == ev[0]["id"])
    _check("GetEvidenceFolder", call(r, "auditmanager", "GET", f"/assessments/{aid}/controlSets/{ssl['controlSetId']}/evidenceFolders/{ssl['id']}")[1]["evidenceFolder"]["id"] == ssl["id"])

    # Config core bridge (fake config_eval standing in for core/aws_config_core)
    store = AwsWireRouter().s3
    store.account.clear()
    auditmanager_core.dispatch(store, "POST", "/account/registerAccount", b"{}")
    bridge = lambda ident: [("AWS::EC2::Volume", "vol-1", "NON_COMPLIANT", "unencrypted"), ("AWS::EC2::Volume", "vol-2", "COMPLIANT", ""), ("AWS::EC2::Volume", "vol-3", "NOT_APPLICABLE", "")] if ident == "ENCRYPTED_VOLUMES" else None  # noqa: E731

    def am(method, path, body=None, cfg=bridge):
        o = auditmanager_core.dispatch(store, method, path, json.dumps(body).encode() if body is not None else b"", inventory=lambda: {"buckets": {}}, config_eval=cfg)
        return o["status"], json.loads(o["body"]) if o["body"] else {}
    pci = next(f for f in am("GET", "/assessmentFrameworks?frameworkType=Standard")[1]["frameworkMetadataList"] if f["complianceType"] == "PCI DSS")
    a2 = am("POST", "/assessments", {**ab, "frameworkId": pci["id"]})[1]["assessment"]["metadata"]["id"]
    fo = next(f for f in am("GET", f"/assessments/{a2}/evidenceFolders")[1]["evidenceFolders"] if f["controlName"] == "Ensure EBS volumes are encrypted")
    ev2 = am("GET", f"/assessments/{a2}/controlSets/{fo['controlSetId']}/evidenceFolders/{fo['id']}/evidence")[1]["evidence"]
    _check("bridge evidence (NOT_APPLICABLE dropped, volumes as ARNs, source labelled)", len(ev2) == 2 and {e["resourcesIncluded"][0]["arn"] for e in ev2} == {"arn:aws:ec2:us-east-1:123456789012:volume/vol-1", "arn:aws:ec2:us-east-1:123456789012:volume/vol-2"}
           and {e["attributes"]["vyomiEvidenceSource"] for e in ev2} == {"aws-config-core"})

    # updates
    a = call(r, "auditmanager", "GET", f"/assessments/{aid}")[1]["assessment"]
    cs = a["framework"]["controlSets"][0]
    _check("UpdateAssessment", call(r, "auditmanager", "PUT", f"/assessments/{aid}", {"assessmentName": "renamed", "assessmentDescription": "d", "scope": ab["scope"]})[1]["assessment"]["metadata"]["name"] == "renamed")
    ctl = cs["controls"][0]
    uc = call(r, "auditmanager", "PUT", f"/assessments/{aid}/controlSets/{cs['id']}/controls/{ctl['id']}", {"controlStatus": "REVIEWED", "commentBody": "looks fine"})[1]["control"]
    _check("UpdateAssessmentControl", uc["status"] == "REVIEWED" and uc["comments"][0]["commentBody"] == "looks fine")
    _check("UpdateAssessmentControlSetStatus", call(r, "auditmanager", "PUT", f"/assessments/{aid}/controlSets/{cs['id']}/status", {"status": "REVIEWED"})[1]["controlSet"]["status"] == "REVIEWED")
    _check("bad control set status", call(r, "auditmanager", "PUT", f"/assessments/{aid}/controlSets/{cs['id']}/status", {"status": "X"})[0] == 400)
    c1 = call(r, "auditmanager", "POST", "/controls", {"name": "mine", "controlMappingSources": []})[1]["control"]
    uc2 = call(r, "auditmanager", "PUT", f"/controls/{c1['id']}", {"name": "mine2", "testingInformation": "ti"})
    _check("UpdateControl custom", uc2[1]["control"]["name"] == "mine2" and uc2[1]["control"]["testingInformation"] == "ti")
    std = call(r, "auditmanager", "GET", "/controls?controlType=Standard")[1]["controlMetadataList"][0]["id"]
    _check("UpdateControl standard refused", call(r, "auditmanager", "PUT", f"/controls/{std}", {"name": "x"})[0] == 400)
    cf = call(r, "auditmanager", "POST", "/assessmentFrameworks", {"name": "own", "controlSets": [{"name": "s", "controls": [{"id": c1["id"]}]}]})[1]["framework"]
    uf = call(r, "auditmanager", "PUT", f"/assessmentFrameworks/{cf['id']}", {"name": "own2", "controlSets": [{"id": cf["controlSets"][0]["id"], "name": "s2", "controls": [{"id": c1["id"]}, {"id": std}]}]})
    _check("UpdateAssessmentFramework", uf[1]["framework"]["name"] == "own2" and len(uf[1]["framework"]["controlSets"][0]["controls"]) == 2)
    _check("UpdateAssessmentFramework standard refused", call(r, "auditmanager", "PUT", f"/assessmentFrameworks/{names['PCI DSS']['id']}", {"name": "x"})[0] == 400)
    _check("UpdateSettings", call(r, "auditmanager", "PUT", "/settings", {"defaultProcessOwners": [{"roleType": "PROCESS_OWNER", "roleArn": "arn:aws:iam::1:role/x"}]})[0] == 200)
    arn = f"arn:aws:auditmanager:us-east-1:123456789012:assessment/{aid}"
    call(r, "auditmanager", "POST", f"/tags/{arn}", {"tags": {"k": "v", "j": "w"}})
    call(r, "auditmanager", "DELETE", f"/tags/{arn}?tagKeys=k")
    _check("UntagResource", call(r, "auditmanager", "GET", f"/tags/{arn}")[1]["tags"] == {"j": "w"})

    # delegations
    dl = call(r, "auditmanager", "POST", f"/assessments/{aid}/delegations", {"createDelegationRequests": [
        {"comment": "please review", "controlSetId": cs["id"], "roleArn": "arn:aws:iam::123456789012:role/rev", "roleType": "RESOURCE_OWNER"},
        {"controlSetId": "nope", "roleArn": "arn:aws:iam::1:role/r", "roleType": "RESOURCE_OWNER"}, {"controlSetId": cs["id"], "roleArn": "x", "roleType": "BAD"}]})
    _check("BatchCreateDelegation (1 ok, 2 errors)", len(dl[1]["delegations"]) == 1 and len(dl[1]["errors"]) == 2)
    _check("GetDelegations", call(r, "auditmanager", "GET", "/delegations")[1]["delegations"][0]["assessmentId"] == aid)
    _check("assessment lists delegation", len(call(r, "auditmanager", "GET", f"/assessments/{aid}")[1]["assessment"]["metadata"]["delegations"]) == 1)
    did = dl[1]["delegations"][0]["id"]
    bd = call(r, "auditmanager", "PUT", f"/assessments/{aid}/delegations", {"delegationIds": [did, "ghost"]})
    _check("BatchDeleteDelegation", len(bd[1]["errors"]) == 1 and call(r, "auditmanager", "GET", "/delegations")[1]["delegations"] == [])

    # manual evidence
    up = call(r, "auditmanager", "GET", "/evidenceFileUploadUrl?fileName=scan.txt")[1]
    _check("upload url", up["evidenceFileName"].endswith("-scan.txt") and up["uploadUrl"].startswith("/vyomi-auditmanager-evidence/"))
    call(r, "s3", "PUT", "/vyomi-auditmanager-evidence")
    put(r, "/vyomi-auditmanager-evidence/scan.txt", b"pen test passed")
    ctl2 = cs["controls"][-1]
    mi = call(r, "auditmanager", "POST", f"/assessments/{aid}/controlSets/{cs['id']}/controls/{ctl2['id']}/evidence",
              {"manualEvidence": [{"textResponse": "Reviewed firewall policy 2026-12-01"}, {"s3ResourcePath": "s3://vyomi-auditmanager-evidence/scan.txt"}, {"s3ResourcePath": "s3://vyomi-auditmanager-evidence/missing"}]})
    _check("manual import: 2 ok, 1 error", mi[0] == 200 and len(mi[1]["errors"]) == 1 and mi[1]["errors"][0]["errorCode"] == "ResourceNotFoundException")
    mf = [f for f in call(r, "auditmanager", "GET", f"/assessments/{aid}/evidenceFolders")[1]["evidenceFolders"] if f["evidenceByTypeManualCount"]]
    _check("manual evidence folder", len(mf) == 1 and mf[0]["evidenceByTypeManualCount"] == 2 and mf[0]["dataSource"] == "Manual")
    mev = call(r, "auditmanager", "GET", f"/assessments/{aid}/controlSets/{mf[0]['controlSetId']}/evidenceFolders/{mf[0]['id']}/evidence")[1]["evidence"]
    _check("manual evidence content", {e["evidenceByType"] for e in mev} == {"Manual"} and any("firewall" in e["resourcesIncluded"][0]["value"] for e in mev))
    _check("manual counts on the control set", call(r, "auditmanager", "GET", f"/assessments/{aid}")[1]["assessment"]["framework"]["controlSets"][0]["manualEvidenceCount"] == 2)
    _check("manual evidence validation", call(r, "auditmanager", "POST", f"/assessments/{aid}/controlSets/{cs['id']}/controls/{ctl2['id']}/evidence", {"manualEvidence": []})[0] == 400)

    # report: PDF + HTML in simulator S3
    st, rep = call(r, "auditmanager", "POST", f"/assessments/{aid}/reports", {"name": "q4 report", "description": "for the auditor"})
    rr = rep["assessmentReport"]
    _check("report COMPLETE with object refs", st == 200 and rr["status"] == "COMPLETE" and rr["vyomiObjects"]["pdf"].startswith("s3://audit-reports/out/" + aid + "/"))
    key = rr["vyomiObjects"]["pdf"][len("s3://audit-reports/"):]
    pdf = call(r, "s3", "GET", f"/audit-reports/{key}")[1]
    _check("report is a real PDF", pdf.startswith(b"%PDF-1.4") and pdf.rstrip().endswith(b"%%EOF") and b"/Type /Catalog" in pdf)
    # xref offsets must point at "<n> 0 obj"
    xs = int(pdf.rsplit(b"startxref\n", 1)[1].split(b"\n")[0])
    lines = pdf[xs:].split(b"\n")
    n = int(lines[1].split()[1])
    offs = [int(x.split()[0]) for x in lines[3:2 + n]]
    _check("PDF xref table is consistent", all(pdf[o:].startswith(f"{i + 1} 0 obj".encode()) for i, o in enumerate(offs)))
    if shutil.which("pdftotext"):
        with tempfile.NamedTemporaryFile(suffix=".pdf") as t:
            t.write(pdf)
            t.flush()
            txt = subprocess.run(["pdftotext", t.name, "-"], capture_output=True, text=True).stdout
        _check("pdftotext reads the report", "renamed" in txt and "Req 4" in txt)
    _check("PDF carries the assessment text", b"Req 4 Protect data in transit" in pdf and b"NON-COMPLIANT" in pdf and b"Vyomi simulator" in pdf)
    html = call(r, "s3", "GET", f"/audit-reports/{key[:-4]}.html")[1]
    _check("HTML twin", html.startswith(b"<!doctype html>") and b"Req 4 Protect data in transit" in html and b"manual" in html)
    _check("report url", call(r, "auditmanager", "GET", f"/assessments/{aid}/reports/{rr['id']}/url")[1]["preSignedUrl"]["link"] == "/" + rr["vyomiObjects"]["pdf"][len("s3://"):])
    _check("list reports (no internals)", "_pdf" not in call(r, "auditmanager", "GET", "/assessmentReports")[1]["assessmentReports"][0])
    bad = call(r, "auditmanager", "POST", f"/assessments/{aid}/reports", {"name": "x"})
    _check("report generation works again", bad[1]["assessmentReport"]["status"] == "COMPLETE")
    call(r, "auditmanager", "PUT", f"/assessments/{aid}", {"scope": ab["scope"], "assessmentReportsDestination": {"destinationType": "S3", "destination": "s3://no-such-bucket"}})
    fr = call(r, "auditmanager", "POST", f"/assessments/{aid}/reports", {"name": "y"})[1]["assessmentReport"]
    _check("missing destination bucket -> FAILED with a note", fr["status"] == "FAILED" and "does not exist" in fr["vyomiNote"])
    _check("delete report removes the objects", call(r, "auditmanager", "DELETE", f"/assessments/{aid}/reports/{rr['id']}")[0] == 200 and call(r, "s3", "GET", f"/audit-reports/{key}")[0] == 404)
    _check("report url after delete 404", call(r, "auditmanager", "GET", f"/assessments/{aid}/reports/{rr['id']}/url")[0] == 404)


def signer(r):
    print("-- Signer")
    call(r, "s3", "PUT", "/src")
    call(r, "s3", "PUT", "/dst")
    put(r, "/src/fn.zip", b"PK-lambda-package")
    st, pr = call(r, "signer", "PUT", "/signing-profiles/p384", {"platformId": "AWSLambda-SHA384-ECDSA"})
    jb = {"source": {"s3": {"bucketName": "src", "key": "fn.zip", "version": "null"}}, "destination": {"s3": {"bucketName": "dst", "prefix": "o/"}}, "profileName": "p384", "clientRequestToken": "t1"}
    job = call(r, "signer", "POST", "/signing-jobs", jb)[1]
    signed = call(r, "s3", "GET", f"/dst/o/{job['jobId']}")[1]
    hdr = json.loads(signed[len(signer_core.MAGIC):].split(b"\n", 1)[0])
    if signer_core.HAVE_CRYPTO:
        _check("profile scheme is a real ECDSA P-384", hdr["signatureScheme"] == "vyomi-ecdsa-p384-sha384" and call(r, "signer", "GET", "/signing-profiles/p384")[1]["vyomiSignatureScheme"] == "vyomi-ecdsa-p384-sha384")
        _check("envelope says no certificate chain", "no certificate chain" in hdr["notice"])
        pk = call(r, "signer", "GET", "/vyomi/signing-profiles/p384/public-key")[1]
        _check("public key PEM", pk["publicKeyPem"].startswith("-----BEGIN PUBLIC KEY-----"))
        payload = signed.split(b"\n", 2)[2]
        _check("signature verifies in-simulator", signer_core.verify_signed_object(r.s3, signed)["valid"])
        _check("tamper detected", not signer_core.verify_signed_object(r.s3, signed.replace(b"PK-lambda", b"PK-evil!!"))["valid"])
        _check("verify endpoint", call(r, "signer", "POST", "/vyomi/verify", {"bucketName": "dst", "key": f"o/{job['jobId']}"})[1]["valid"] is True)
        if shutil.which("openssl"):
            with tempfile.TemporaryDirectory() as d:
                open(d + "/pub.pem", "w").write(pk["publicKeyPem"])
                open(d + "/sig", "wb").write(bytes.fromhex(hdr["signature"]))
                open(d + "/payload", "wb").write(payload)
                out = subprocess.run(["openssl", "dgst", "-sha384", "-verify", d + "/pub.pem", "-signature", d + "/sig", d + "/payload"], capture_output=True, text=True)
            _check("openssl verifies the signature outside the simulator", "Verified OK" in out.stdout)
        sp = call(r, "signer", "POST", "/signing-jobs/with-payload", {"profileName": "p384", "payload": base64.b64encode(b"hello").decode()})[1]
        _check("SignPayload asymmetric", sp["metadata"]["signatureScheme"] == "vyomi-ecdsa-p384-sha384")
        call(r, "signer", "PUT", "/signing-profiles/rsa", {"platformId": "AmazonFreeRTOS-TI-CC3220SF"})
        call(r, "signer", "PUT", "/signing-profiles/p256", {"platformId": "AmazonFreeRTOS-Default"})
        _check("RSA + P-256 schemes", call(r, "signer", "GET", "/signing-profiles/rsa")[1]["vyomiSignatureScheme"] == "vyomi-rsa2048-sha256" and call(r, "signer", "GET", "/signing-profiles/p256")[1]["vyomiSignatureScheme"] == "vyomi-ecdsa-p256-sha256")
        rj = call(r, "signer", "POST", "/signing-jobs", {**jb, "profileName": "rsa", "clientRequestToken": "t2"})[1]
        _check("RSA signed object verifies", signer_core.verify_signed_object(r.s3, call(r, "s3", "GET", f"/dst/o/{rj['jobId']}")[1])["valid"])
    saved = signer_core.HAVE_CRYPTO
    signer_core.HAVE_CRYPTO = False
    try:
        call(r, "signer", "PUT", "/signing-profiles/legacy", {"platformId": "AWSLambda-SHA384-ECDSA"})
        lj = call(r, "signer", "POST", "/signing-jobs", {**jb, "profileName": "legacy", "clientRequestToken": "t3"})[1]
        ls = call(r, "s3", "GET", f"/dst/o/{lj['jobId']}")[1]
        _check("fallback is the labelled HMAC stand-in", json.loads(ls[len(signer_core.MAGIC):].split(b"\n", 1)[0])["signatureScheme"] == signer_core.SCHEME
               and call(r, "signer", "GET", "/signing-profiles/legacy")[1]["vyomiSignatureScheme"] == signer_core.SCHEME)
        _check("stand-in verifies", signer_core.verify_signed_object(r.s3, ls)["valid"])
        _check("no public key for a stand-in profile", call(r, "signer", "GET", "/vyomi/signing-profiles/legacy/public-key")[0] == 404)
        if saved:
            _check("asymmetric artifact is not verified without the library", not signer_core.verify_signed_object(r.s3, signed)["valid"])
    finally:
        signer_core.HAVE_CRYPTO = saved

    # permissions
    pm = "/signing-profiles/p384/permissions"
    ls0 = call(r, "signer", "GET", pm)[1]
    _check("empty permissions + revision", ls0["permissions"] == [] and ls0["revisionId"])
    a1 = call(r, "signer", "POST", pm, {"action": "signer:StartSigningJob", "principal": "111122223333", "statementId": "s1"})
    _check("AddProfilePermission", a1[0] == 200 and a1[1]["revisionId"] != ls0["revisionId"])
    _check("dup statement 409", call(r, "signer", "POST", pm, {"action": "signer:StartSigningJob", "principal": "111122223333", "statementId": "s1"})[0] == 409)
    _check("stale revision 409", call(r, "signer", "POST", pm, {"action": "signer:GetSigningProfile", "principal": "111122223333", "statementId": "s2", "revisionId": ls0["revisionId"]})[0] == 409)
    _check("bad action/principal 400", call(r, "signer", "POST", pm, {"action": "signer:Nope", "principal": "111122223333", "statementId": "s3"})[0] == 400
           and call(r, "signer", "POST", pm, {"action": "signer:StartSigningJob", "principal": "abc", "statementId": "s3"})[0] == 400)
    a2 = call(r, "signer", "POST", pm, {"action": "signer:GetSigningProfile", "principal": "*", "statementId": "s2", "revisionId": a1[1]["revisionId"]})
    _check("list permissions", {x["statementId"] for x in call(r, "signer", "GET", pm)[1]["permissions"]} == {"s1", "s2"})
    foreign = {**jb, "clientRequestToken": "x1", "vyomiCallerAccount": "111122223333"}
    _check("cross-account StartSigningJob allowed by statement", call(r, "signer", "POST", "/signing-jobs", foreign)[0] == 200)
    fj = call(r, "signer", "GET", "/signing-jobs")[1]["jobs"]
    _check("job invoker is the foreign account", any(j["jobInvoker"] == "arn:aws:iam::111122223333:root" for j in fj))
    _check("other account denied", call(r, "signer", "POST", "/signing-jobs", {**foreign, "clientRequestToken": "x2", "vyomiCallerAccount": "999988887777"})[0] == 403)
    _check("GetSigningProfile via wildcard statement", call(r, "signer", "GET", "/signing-profiles/p384?vyomiCallerAccount=999988887777")[0] == 200)
    _check("SignPayload denied cross-account", call(r, "signer", "POST", "/signing-jobs/with-payload", {"profileName": "p384", "payload": "aGk=", "vyomiCallerAccount": "111122223333"})[0] == 403)
    _check("profileOwner of another account 404", call(r, "signer", "POST", "/signing-jobs", {**jb, "clientRequestToken": "x3", "profileOwner": "111122223333"})[0] == 404
           and call(r, "signer", "GET", "/signing-profiles/p384?profileOwner=111122223333")[0] == 404)
    _check("RemoveProfilePermission stale revision", call(r, "signer", "DELETE", f"{pm}/s1?revisionId=old")[0] == 409)
    rm = call(r, "signer", "DELETE", f"{pm}/s1?revisionId={a2[1]['revisionId']}")
    _check("RemoveProfilePermission", rm[0] == 200 and rm[1]["revisionId"] != a2[1]["revisionId"])
    _check("removed statement denies again", call(r, "signer", "POST", "/signing-jobs", {**foreign, "clientRequestToken": "x4"})[0] == 403)
    _check("remove unknown 404", call(r, "signer", "DELETE", f"{pm}/zzz")[0] == 404)
    _check("permissions of unknown profile 404", call(r, "signer", "GET", "/signing-profiles/ghost/permissions")[0] == 404)

    # Lambda code signing config link
    pva = pr["profileVersionArn"]
    st, csc = call(r, "lambda", "POST", "/2020-04-22/code-signing-configs", {"AllowedPublishers": {"SigningProfileVersionArns": [pva]}, "CodeSigningPolicies": {"UntrustedArtifactOnDeployment": "Enforce"}})
    _check("lambda CSC created", st in (200, 201) and csc["CodeSigningConfig"]["CodeSigningConfigArn"] if "CodeSigningConfig" in csc else st in (200, 201))
    link = call(r, "signer", "GET", "/vyomi/signing-profiles/p384/code-signing-configs")[1]
    _check("signer lists the Lambda code signing config that trusts the profile", link["profileVersionArn"] == pva and len(link["codeSigningConfigs"]) == 1
           and link["codeSigningConfigs"][0]["CodeSigningPolicies"]["UntrustedArtifactOnDeployment"] == "Enforce")
    _check("unrelated profile has no link", call(r, "signer", "GET", "/vyomi/signing-profiles/legacy/code-signing-configs")[1]["codeSigningConfigs"] == [])


def main():
    r = AwsWireRouter()
    r._sched_last = 1e18
    macie(r)
    detective(r)
    audit(r)
    signer(r)
    print("ALL OK")


if __name__ == "__main__":
    main()
