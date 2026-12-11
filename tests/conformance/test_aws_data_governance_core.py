"""Macie2 + Detective + Audit Manager + Signer over the simulator S3 (offline, in-memory).

Run: PYTHONPATH=. python3 tests/conformance/test_aws_data_governance_core.py
"""
import base64
import json

from core import macie_core, signer_core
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


def main():
    # luhn
    _check("luhn valid", macie_core.luhn_ok("4111111111111111"))
    _check("luhn invalid", not macie_core.luhn_ok("4111111111111112"))
    r = AwsWireRouter()
    r._sched_last = 1e18
    for b in ("data-lake", "public-site", "clean"):
        call(r, "s3", "PUT", f"/{b}")
    call(r, "s3", "PUT", "/data-lake/users.csv", data=b"name,email,ssn\nann,ann@example.com,123-45-6789\nbob,bob@example.org,000-12-3456\n")
    call(r, "s3", "PUT", "/data-lake/pay.txt", data=b"card 4111 1111 1111 1111 and bad 4111 1111 1111 1112")
    call(r, "s3", "PUT", "/data-lake/creds.env", data=b"aws_secret_access_key = wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY\nAKIAIOSFODNN7EXAMPLE\n")
    call(r, "s3", "PUT", "/data-lake/notes.txt", data=b"nothing here, employee id EMP-99812 and project ORBIT")
    call(r, "s3", "PUT", "/clean/readme.txt", data=b"hello")
    call(r, "s3", "PUT", "/public-site/index.html", data=b"<html>hi</html>")
    call(r, "s3", "PUT", "/public-site?policy", data=json.dumps({"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": "*", "Action": "s3:GetObject", "Resource": "arn:aws:s3:::public-site/*"}]}).encode())

    # ── Macie
    st, _ = call(r, "macie2", "POST", "/jobs/list", {})
    _check("macie not enabled -> 403", st == 403)
    _check("enable", call(r, "macie2", "POST", "/macie", {"status": "ENABLED", "findingPublishingFrequency": "ONE_HOUR"})[0] == 200)
    _check("enable twice 409", call(r, "macie2", "POST", "/macie", {})[0] == 409)
    st, s = call(r, "macie2", "GET", "/macie")
    _check("session", s["status"] == "ENABLED" and s["findingPublishingFrequency"] == "ONE_HOUR")
    st, cdi = call(r, "macie2", "POST", "/custom-data-identifiers", {"name": "emp", "regex": "EMP-[0-9]{5}", "keywords": ["employee"], "maximumMatchDistance": 20})
    _check("create cdi", st == 200 and cdi["customDataIdentifierId"])
    _check("bad regex 400", call(r, "macie2", "POST", "/custom-data-identifiers", {"name": "x", "regex": "(["})[0] == 400)
    st, j = call(r, "macie2", "POST", "/jobs", {"jobType": "ONE_TIME", "name": "scan", "customDataIdentifierIds": [cdi["customDataIdentifierId"]],
                                                "s3JobDefinition": {"bucketDefinitions": [{"accountId": "123456789012", "buckets": ["data-lake"]}]}})
    _check("create job", st == 200 and j["jobId"])
    _check("job is RUNNING until the clock advances", call(r, "macie2", "GET", f"/jobs/{j['jobId']}")[1]["jobStatus"] == "RUNNING")
    call(r, "macie2", "POST", "/vyomi/clock/advance", {"seconds": 10})
    _check("still RUNNING after 10s", call(r, "macie2", "GET", f"/jobs/{j['jobId']}")[1]["jobStatus"] == "RUNNING")
    _check("no findings before completion", call(r, "macie2", "POST", "/findings", {"findingCriteria": {"criterion": {"category": {"eq": ["CLASSIFICATION"]}}}})[1]["findingIds"] == [])
    call(r, "macie2", "POST", "/vyomi/clock/advance", {"seconds": 30})
    st, d = call(r, "macie2", "GET", f"/jobs/{j['jobId']}")
    _check("job complete w/ 4 objects", d["jobStatus"] == "COMPLETE" and d["statistics"]["approximateNumberOfObjectsToProcess"] == 4.0)
    _check("list jobs", call(r, "macie2", "POST", "/jobs/list", {})[1]["items"][0]["jobId"] == j["jobId"])
    st, ids = call(r, "macie2", "POST", "/findings", {"findingCriteria": {"criterion": {"category": {"eq": ["CLASSIFICATION"]}}}})
    fs = call(r, "macie2", "POST", "/findings/describe", {"findingIds": ids["findingIds"]})[1]["findings"]
    types = {f["resourcesAffected"]["s3Object"]["key"]: f["type"] for f in fs}
    _check("3 sensitive + 1 custom findings", len(fs) == 4, )
    _check("creds finding", types["creds.env"] == "SensitiveData:S3Object/Credentials")
    _check("card finding financial (luhn: 1 of 2)", types["pay.txt"] == "SensitiveData:S3Object/Financial")
    pay = next(f for f in fs if f["resourcesAffected"]["s3Object"]["key"] == "pay.txt")
    _check("card count is 1", pay["classificationDetails"]["result"]["sensitiveData"][0]["detections"][0]["count"] == 1)
    csv = next(f for f in fs if f["resourcesAffected"]["s3Object"]["key"] == "users.csv")
    det = {x["type"]: x["count"] for c in csv["classificationDetails"]["result"]["sensitiveData"] for x in c["detections"]}
    _check("csv: 2 emails, 1 valid SSN (000- rejected)", det == {"EMAIL_ADDRESS": 2, "USA_SOCIAL_SECURITY_NUMBER": 1})
    _check("csv finding is Personal", csv["type"] == "SensitiveData:S3Object/Personal" and csv["vyomiGrade"] == "C")
    notes = next(f for f in fs if f["resourcesAffected"]["s3Object"]["key"] == "notes.txt")
    _check("custom identifier w/ keyword", notes["type"] == "SensitiveData:S3Object/CustomIdentifier" and notes["classificationDetails"]["result"]["customDataIdentifiers"]["totalCount"] == 1)
    pol = call(r, "macie2", "POST", "/findings", {"findingCriteria": {"criterion": {"type": {"eq": ["Policy:IAMUser/S3BucketPublic"]}}}})[1]["findingIds"]
    _check("public bucket policy finding", len(pol) == 1 and call(r, "macie2", "POST", "/findings/describe", {"findingIds": pol})[1]["findings"][0]["resourcesAffected"]["s3Bucket"]["name"] == "public-site")
    st, stats = call(r, "macie2", "POST", "/findings/statistics", {"groupBy": "type"})
    _check("statistics", {x["groupKey"] for x in stats["countsByGroup"]} >= {"Policy:IAMUser/S3BucketPublic", "SensitiveData:S3Object/Credentials"})
    _check("bad groupBy", call(r, "macie2", "POST", "/findings/statistics", {"groupBy": "nope"})[0] == 400)
    st, bk = call(r, "macie2", "POST", "/datasources/s3", {"criteria": {"bucketName": {"prefix": "p"}}})
    _check("describe buckets filter", [x["bucketName"] for x in bk["buckets"]] == ["public-site"] and bk["buckets"][0]["publicAccess"]["effectivePermission"] == "PUBLIC")
    allb = call(r, "macie2", "POST", "/datasources/s3", {})[1]["buckets"]
    _check("bucket job details", next(x for x in allb if x["bucketName"] == "data-lake")["jobDetails"]["isDefinedInJob"] == "TRUE")
    st, _ = call(r, "macie2", "POST", "/jobs", {"jobType": "ONE_TIME", "name": "x", "s3JobDefinition": {"bucketDefinitions": [{"accountId": "1", "buckets": ["nope"]}]}})
    _check("job unknown bucket 400", st == 400)
    st, j2 = call(r, "macie2", "POST", "/jobs", {"jobType": "ONE_TIME", "name": "scoped", "managedDataIdentifierSelector": "INCLUDE", "managedDataIdentifierIds": ["EMAIL_ADDRESS"],
                                                 "s3JobDefinition": {"bucketDefinitions": [{"accountId": "1", "buckets": ["data-lake"]}],
                                                                     "scoping": {"includes": {"and": [{"simpleScopeTerm": {"comparator": "EQ", "key": "OBJECT_EXTENSION", "values": ["csv"]}}]}}}})
    call(r, "macie2", "POST", "/vyomi/clock/advance", {"seconds": 60})
    _check("scoped job 1 object", call(r, "macie2", "GET", f"/jobs/{j2['jobId']}")[1]["statistics"]["approximateNumberOfObjectsToProcess"] == 1.0)
    _check("sample findings", call(r, "macie2", "POST", "/findings/sample", {})[0] == 200)
    _check("managed list", len(call(r, "macie2", "POST", "/managed-data-identifiers/list", {})[1]["items"]) >= 7)
    # fixing the bucket removes its policy finding
    call(r, "s3", "DELETE", "/public-site?policy")
    pol = call(r, "macie2", "POST", "/findings", {"findingCriteria": {"criterion": {"type": {"eq": ["Policy:IAMUser/S3BucketPublic"]}, "sample": {"eq": ["false"]}}}})[1]["findingIds"]
    _check("policy finding clears when bucket fixed", pol == [])

    # ── Signer
    _check("platforms", "AWSLambda-SHA384-ECDSA" in [p["platformId"] for p in call(r, "signer", "GET", "/signing-platforms")[1]["platforms"]])
    st, pr = call(r, "signer", "PUT", "/signing-profiles/lambda_prof", {"platformId": "AWSLambda-SHA384-ECDSA", "signatureValidityPeriod": {"type": "DAYS", "value": 30}})
    _check("put profile", st == 200 and pr["profileVersionArn"].endswith(pr["profileVersion"]))
    _check("dup profile 409", call(r, "signer", "PUT", "/signing-profiles/lambda_prof", {"platformId": "AWSLambda-SHA384-ECDSA"})[0] == 409)
    _check("bad platform", call(r, "signer", "PUT", "/signing-profiles/x1", {"platformId": "nope"})[0] == 400)
    _check("get profile", call(r, "signer", "GET", "/signing-profiles/lambda_prof")[1]["status"] == "Active")
    _check("list profiles", len(call(r, "signer", "GET", "/signing-profiles")[1]["profiles"]) == 1)
    call(r, "s3", "PUT", "/code")
    call(r, "s3", "PUT", "/signed")
    call(r, "s3", "PUT", "/code/app.zip", data=b"PK-fake-zip-bytes")
    body = {"source": {"s3": {"bucketName": "code", "key": "app.zip", "version": "null"}}, "destination": {"s3": {"bucketName": "signed", "prefix": "out/"}},
            "profileName": "lambda_prof", "clientRequestToken": "tok-1"}
    st, job = call(r, "signer", "POST", "/signing-jobs", body)
    _check("start job", st == 200 and job["jobId"])
    _check("idempotent token", call(r, "signer", "POST", "/signing-jobs", body)[1]["jobId"] == job["jobId"])
    st, dj = call(r, "signer", "GET", f"/signing-jobs/{job['jobId']}")
    _check("describe job", dj["status"] == "Succeeded" and dj["signedObject"]["s3"]["key"] == "out/" + job["jobId"] and dj["signatureScheme"] == call(r, "signer", "GET", "/signing-profiles/lambda_prof")[1]["vyomiSignatureScheme"] == ("vyomi-ecdsa-p384-sha384" if signer_core.HAVE_CRYPTO else signer_core.SCHEME))
    signed = call(r, "s3", "GET", f"/signed/out/{job['jobId']}")[1]
    _check("signed object has payload + stand-in envelope", isinstance(signed, bytes) and signed.endswith(b"PK-fake-zip-bytes") and (b"stand-in" in signed or b"no certificate chain" in signed))
    _check("verify ok", signer_core.verify_signed_object(r.s3, signed)["valid"])
    _check("tamper detected", not signer_core.verify_signed_object(r.s3, signed.replace(b"PK-fake", b"PK-evil"))["valid"])
    _check("missing source 404", call(r, "signer", "POST", "/signing-jobs", {**body, "source": {"s3": {"bucketName": "code", "key": "no"}}, "clientRequestToken": "t2"})[0] == 404)
    _check("list jobs", [j["jobId"] for j in call(r, "signer", "GET", "/signing-jobs")[1]["jobs"]] == [job["jobId"]])
    _check("revoke job", call(r, "signer", "PUT", f"/signing-jobs/{job['jobId']}/revoke", {"reason": "key leaked"})[0] == 200)
    _check("revoked in list/describe", call(r, "signer", "GET", f"/signing-jobs/{job['jobId']}")[1]["isRevoked"] is True)
    _check("verify fails after revoke", signer_core.verify_signed_object(r.s3, signed).get("revoked") is True)
    _check("revocation status", len(call(r, "signer", "GET", "/revocations")[1]["revokedEntities"]) == 1)
    st, sp = call(r, "signer", "POST", "/signing-jobs/with-payload", {"profileName": "lambda_prof", "payload": base64.b64encode(b"hi").decode(), "payloadFormat": "application/octet-stream"})
    _check("sign payload", st == 200 and sp["signature"])
    call(r, "signer", "PUT", "/signing-profiles/lambda_prof/revoke", {"reason": "retired", "effectiveTime": 1})
    _check("revoked profile cannot sign", call(r, "signer", "POST", "/signing-jobs", {**body, "clientRequestToken": "t3"})[0] == 400)
    _check("cancel profile", call(r, "signer", "DELETE", "/signing-profiles/lambda_prof")[0] == 409)   # already revoked

    # ── Detective
    st, g = call(r, "detective", "POST", "/graph", {"Tags": {"env": "t"}})
    _check("create graph", st == 200 and g["GraphArn"].startswith("arn:aws:detective:"))
    _check("list graphs", call(r, "detective", "POST", "/graphs/list", {})[1]["GraphList"][0]["Arn"] == g["GraphArn"])
    st, mem = call(r, "detective", "POST", "/graph/members", {"GraphArn": g["GraphArn"], "Accounts": [{"AccountId": "111122223333", "EmailAddress": "a@b.co"}, {"AccountId": "bad"}]})
    _check("members", st == 200 and mem["Members"][0]["Status"] == "INVITED" and len(mem["UnprocessedAccounts"]) == 1)
    _check("list members", len(call(r, "detective", "POST", "/graph/members/list", {"GraphArn": g["GraphArn"]})[1]["MemberDetails"]) == 2)
    # drive a GuardDuty-style finding for an actor, then investigate it
    call(r, "guardduty", "POST", "/detector", {"Enable": True})
    call(r, "iam", "POST", "/", data=b"Action=CreateUser&UserName=eve&Version=2010-05-08")
    thr = r.secscan_threats()
    st, inv = call(r, "detective", "POST", "/investigations/startInvestigation", {"GraphArn": g["GraphArn"], "EntityArn": "arn:aws:iam::123456789012:user/eve"})
    _check("start investigation", st == 200 and inv["InvestigationId"])
    st, gi = call(r, "detective", "POST", "/investigations/getInvestigation", {"GraphArn": g["GraphArn"], "InvestigationId": inv["InvestigationId"]})
    _check("get investigation", gi["Status"] == "SUCCESSFUL" and gi["EntityType"] == "IAM_USER")
    _check("list investigations", len(call(r, "detective", "POST", "/investigations/listInvestigations", {"GraphArn": g["GraphArn"]})[1]["InvestigationDetails"]) == 1)
    _check("indicators call", call(r, "detective", "POST", "/investigations/listIndicators", {"GraphArn": g["GraphArn"], "InvestigationId": inv["InvestigationId"]})[0] == 200)
    _check("archive", call(r, "detective", "POST", "/investigations/updateInvestigationState", {"GraphArn": g["GraphArn"], "InvestigationId": inv["InvestigationId"], "State": "ARCHIVED"})[0] == 200)
    _check("bad entity", call(r, "detective", "POST", "/investigations/startInvestigation", {"GraphArn": g["GraphArn"], "EntityArn": "nope"})[0] == 400)
    _check("delete graph", call(r, "detective", "POST", "/graph/removal", {"GraphArn": g["GraphArn"]})[0] == 200)
    _check("graph gone", call(r, "detective", "POST", "/graph/members/list", {"GraphArn": g["GraphArn"]})[0] == 404)

    # ── Audit Manager
    _check("not registered 403", call(r, "auditmanager", "GET", "/assessmentFrameworks?frameworkType=Standard")[0] == 403)
    _check("status inactive", call(r, "auditmanager", "GET", "/account/status")[1]["status"] == "INACTIVE")
    _check("register", call(r, "auditmanager", "POST", "/account/registerAccount", {})[1]["status"] == "ACTIVE")
    fw = call(r, "auditmanager", "GET", "/assessmentFrameworks?frameworkType=Standard")[1]["frameworkMetadataList"]
    _check("five standard frameworks", len(fw) == 5 and all(f["controlsCount"] > 0 for f in fw))
    cis = next(f for f in fw if f["complianceType"] == "CIS")
    _check("get framework", len(call(r, "auditmanager", "GET", f"/assessmentFrameworks/{cis['id']}")[1]["framework"]["controlSets"]) == 5)
    _check("standard controls", len(call(r, "auditmanager", "GET", "/controls?controlType=Standard")[1]["controlMetadataList"]) == 14)
    st, ctl = call(r, "auditmanager", "POST", "/controls", {"name": "custom", "controlMappingSources": [{"sourceName": "s", "sourceSetUpOption": "Procedural_Controls_Mapping", "sourceType": "MANUAL"}]})
    _check("custom control", st == 200 and ctl["control"]["type"] == "Custom")
    st, cf = call(r, "auditmanager", "POST", "/assessmentFrameworks", {"name": "mine", "controlSets": [{"name": "set", "controls": [{"id": ctl["control"]["id"]}]}]})
    _check("custom framework", st == 200 and cf["framework"]["type"] == "Custom")
    ab = {"name": "q4", "frameworkId": cis["id"], "assessmentReportsDestination": {"destinationType": "S3", "destination": "s3://reports"},
          "scope": {"awsAccounts": [{"id": "123456789012"}], "awsServices": [{"serviceName": "s3"}]}, "roles": [{"roleType": "PROCESS_OWNER", "roleArn": "arn:aws:iam::123456789012:role/owner"}]}
    st, asm = call(r, "auditmanager", "POST", "/assessments", ab)
    aid = asm["assessment"]["metadata"]["id"]
    _check("create assessment", st == 200 and asm["assessment"]["framework"]["controlSets"])
    _check("list assessments", call(r, "auditmanager", "GET", "/assessments")[1]["assessmentMetadata"][0]["id"] == aid)
    folders = call(r, "auditmanager", "GET", f"/assessments/{aid}/evidenceFolders")[1]["evidenceFolders"]
    _check("evidence folders from simulator state", folders and any(f["evidenceByTypeComplianceCheckIssuesCount"] > 0 for f in folders))
    f0 = next(f for f in folders if f["controlName"] == "Ensure S3 buckets have default encryption")
    ev = call(r, "auditmanager", "GET", f"/assessments/{aid}/controlSets/{f0['controlSetId']}/evidenceFolders/{f0['id']}/evidence")[1]["evidence"]
    _check("evidence resources + NON_COMPLIANT", {e["resourcesIncluded"][0]["arn"] for e in ev} >= {"arn:aws:s3:::data-lake", "arn:aws:s3:::clean"} and all(e["complianceCheck"] == "NON_COMPLIANT" for e in ev))
    call(r, "s3", "PUT", "/clean?encryption", data=b'<ServerSideEncryptionConfiguration><Rule><ApplyServerSideEncryptionByDefault><SSEAlgorithm>AES256</SSEAlgorithm></ApplyServerSideEncryptionByDefault></Rule></ServerSideEncryptionConfiguration>')
    folders2 = call(r, "auditmanager", "GET", f"/assessments/{aid}/evidenceFolders")[1]["evidenceFolders"]
    ev2 = call(r, "auditmanager", "GET", f"/assessments/{aid}/controlSets/{f0['controlSetId']}/evidenceFolders/{f0['id']}/evidence")[1]["evidence"]
    _check("change recorded as new evidence", len(ev2) == len(ev) + 1 and any(e["complianceCheck"] == "COMPLIANT" for e in ev2))
    call(r, "s3", "PUT", "/reports")
    st, rep = call(r, "auditmanager", "POST", f"/assessments/{aid}/reports", {"name": "rep1"})
    _check("report generated", st == 200 and rep["assessmentReport"]["status"] == "COMPLETE")
    _check("list reports", len(call(r, "auditmanager", "GET", "/assessmentReports")[1]["assessmentReports"]) == 1)
    _check("deactivate", call(r, "auditmanager", "PUT", f"/assessments/{aid}/status", {"status": "INACTIVE"})[0] == 200)
    _check("delete assessment", call(r, "auditmanager", "DELETE", f"/assessments/{aid}")[0] == 200)
    _check("bad assessment 404", call(r, "auditmanager", "GET", f"/assessments/{aid}")[0] == 404)
    # Detective investigation derived from findings (injected rule-engine rows)
    from core import detective_core as dc
    store = AwsWireRouter().s3
    gr = json.loads(dc.dispatch(store, "POST", "/graph", b"{}")["body"])["GraphArn"]
    fake = lambda: [{"id": "f1", "type": "Recon:IAMUser/ResourcePermissions", "severity": "HIGH", "actor": "mallory", "resource": "identity:mallory"},
                    {"id": "f2", "type": "Stealth:IAMUser/CloudTrailLoggingDisabled", "severity": "LOW", "actor": "other", "resource": "trail"}]
    iid = json.loads(dc.dispatch(store, "POST", "/investigations/startInvestigation", json.dumps({"GraphArn": gr, "EntityArn": "arn:aws:iam::123456789012:role/mallory"}).encode(), threats=fake)["body"])["InvestigationId"]
    got = json.loads(dc.dispatch(store, "POST", "/investigations/getInvestigation", json.dumps({"GraphArn": gr, "InvestigationId": iid}).encode())["body"])
    ind = json.loads(dc.dispatch(store, "POST", "/investigations/listIndicators", json.dumps({"GraphArn": gr, "InvestigationId": iid}).encode())["body"])["Indicators"]
    _check("investigation severity + indicators from findings", got["Severity"] == "HIGH" and got["EntityType"] == "IAM_ROLE" and len(ind) == 1
           and ind[0]["IndicatorDetail"]["RelatedFindingDetail"]["Type"] == "Recon:IAMUser/ResourcePermissions")
    print("ALL OK")


if __name__ == "__main__":
    main()
