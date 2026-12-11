"""AWS Config over the real AwsWireRouter: rules evaluate the resources the SAME router serves (S3, EC2, KMS, IAM).
Run: PYTHONPATH=. <venv python> tests/conformance/test_aws_config_wire.py"""
import json
import sys

from core.aws_wire_router import AwsWireRouter

ok = 0


def check(c, m):
    global ok
    if not c:
        print("FAIL:", m)
        sys.exit(1)
    ok += 1


r = AwsWireRouter()


def auth(svc):
    return {"authorization": f"AWS4-HMAC-SHA256 Credential=AKIAEXAMPLE/20261204/us-east-1/{svc}/aws4_request, SignedHeaders=host, Signature=x"}


def cfg(op, **p):
    out = r.handle("POST", "/", {}, {**auth("config"), "x-amz-target": "StarlingDoveService." + op, "content-type": "application/x-amz-json-1.1"}, json.dumps(p).encode())
    return out["status"], json.loads(out["body"] or b"{}")


def kms(op, **p):
    out = r.handle("POST", "/", {}, {**auth("kms"), "x-amz-target": "TrentService." + op, "content-type": "application/x-amz-json-1.1"}, json.dumps(p).encode())
    return json.loads(out["body"] or b"{}")


# real resources through the same router
check(r.handle("PUT", "/cfg-open", {}, auth("s3"), b"")["status"] == 200, "create bucket")
key = kms("CreateKey")["KeyMetadata"]["KeyId"]
kms("ScheduleKeyDeletion", KeyId=key, PendingWindowInDays=7)
ec2 = r.handle("POST", "/", {}, auth("ec2"), b"Action=CreateSecurityGroup&Version=2016-11-15&GroupName=cfg-open&GroupDescription=d")
check(ec2["status"] == 200, "create SG")

st, d = cfg("PutConfigRule", ConfigRule={"ConfigRuleName": "enc", "Source": {"Owner": "AWS", "SourceIdentifier": "S3_BUCKET_SERVER_SIDE_ENCRYPTION_ENABLED"}})
check(st == 200, f"PutConfigRule over the wire: {d}")
cfg("PutConfigRule", ConfigRule={"ConfigRuleName": "kms", "Source": {"Owner": "AWS", "SourceIdentifier": "KMS_CMK_NOT_SCHEDULED_FOR_DELETION"}})
cfg("PutConfigRule", ConfigRule={"ConfigRuleName": "trail", "Source": {"Owner": "AWS", "SourceIdentifier": "CLOUD_TRAIL_ENABLED"}})
st, d = cfg("GetComplianceDetailsByConfigRule", ConfigRuleName="enc")
check(st == 200 and {e["EvaluationResultIdentifier"]["EvaluationResultQualifier"]["ResourceId"]: e["ComplianceType"] for e in d["EvaluationResults"]}.get("cfg-open") == "NON_COMPLIANT", f"bucket evaluated: {d}")
st, d = cfg("GetComplianceDetailsByConfigRule", ConfigRuleName="kms")
check({e["EvaluationResultIdentifier"]["EvaluationResultQualifier"]["ResourceId"] for e in d["EvaluationResults"] if e["ComplianceType"] == "NON_COMPLIANT"} == {key}, "pending-deletion key evaluated")
st, d = cfg("DescribeComplianceByConfigRule", ConfigRuleNames=["trail"])
check(d["ComplianceByConfigRules"][0]["Compliance"]["ComplianceType"] == "NON_COMPLIANT", "no trail -> non compliant")
# remediate the bucket: add default encryption -> compliant at once
enc = b'<ServerSideEncryptionConfiguration><Rule><ApplyServerSideEncryptionByDefault><SSEAlgorithm>AES256</SSEAlgorithm></ApplyServerSideEncryptionByDefault></Rule></ServerSideEncryptionConfiguration>'
check(r.handle("PUT", "/cfg-open", {"encryption": ""}, auth("s3"), enc)["status"] < 300, "put encryption")
st, d = cfg("GetComplianceDetailsByConfigRule", ConfigRuleName="enc")
check({e["EvaluationResultIdentifier"]["EvaluationResultQualifier"]["ResourceId"]: e["ComplianceType"] for e in d["EvaluationResults"]}["cfg-open"] == "COMPLIANT", "remediation reflected live")
# state persists in the S3 account bag (Nano snapshot carries it)
check("enc" in r.s3.account["config"]["rules"], "state in the S3 account bag")
body = cfg("VyomiGetConformancePackTemplate", Name="CIS-Style-Foundations")[1]["TemplateBody"]
check(cfg("PutConformancePack", ConformancePackName="cis", TemplateBody=body)[0] == 200, "CIS-style pack over the wire")
st, d = cfg("GetConformancePackComplianceSummary", ConformancePackNames=["cis"])
check(d["ConformancePackComplianceSummaryList"][0]["ConformancePackComplianceStatus"] == "NON_COMPLIANT", "pack summary")
print(f"AWS Config wire: {ok} checks ALL GREEN")
