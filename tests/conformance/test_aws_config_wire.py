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

# ───────────── wave 2 over the wire ─────────────
def form(svc, **p):
    body = "&".join(f"{k}={v}" for k, v in {"Version": {"iam": "2010-05-08", "ec2": "2016-11-15", "sns": "2010-03-31"}[svc], **p}.items()).encode()
    out = r.handle("POST", "/", {}, {**auth(svc), "content-type": "application/x-www-form-urlencoded"}, body)
    return out["status"], out["body"].decode() if isinstance(out["body"], (bytes, bytearray)) else str(out["body"])


def js(svc, target, **p):
    out = r.handle("POST", "/", {}, {**auth(svc), "x-amz-target": target, "content-type": "application/x-amz-json-1.1"}, json.dumps(p).encode())
    return out["status"], json.loads(out["body"] or b"{}")


def verdict(rule, rid):
    st, d = cfg("GetComplianceDetailsByConfigRule", ConfigRuleName=rule)
    return {e["EvaluationResultIdentifier"]["EvaluationResultQualifier"]["ResourceId"]: e["ComplianceType"] for e in d["EvaluationResults"]}.get(rid)


check(len(json.loads(r.handle("POST", "/", {}, {**auth("config"), "x-amz-target": "StarlingDoveService.VyomiListManagedRules", "content-type": "application/x-amz-json-1.1"}, b"{}")["body"])["ManagedRules"]) >= 60, "60+ managed rules over the wire")
# IAM password policy
cfg("PutConfigRule", ConfigRule={"ConfigRuleName": "pw", "Source": {"Owner": "AWS", "SourceIdentifier": "IAM_PASSWORD_POLICY"}})
check(verdict("pw", "123456789012") == "NON_COMPLIANT", "no password policy")
check(form("iam", Action="UpdateAccountPasswordPolicy", MinimumPasswordLength="14", RequireSymbols="true", RequireNumbers="true", RequireUppercaseCharacters="true",
           RequireLowercaseCharacters="true", PasswordReusePrevention="24", MaxPasswordAge="90")[0] == 200, "iam password policy")
check(verdict("pw", "123456789012") == "COMPLIANT", "password policy read from the IAM store")
# VPC flow logs + IMDSv2 over the EC2 wire
st, b = form("ec2", Action="CreateVpc", CidrBlock="10.7.0.0/16")
vpc_id = b.split("<vpcId>")[1].split("</vpcId>")[0]
cfg("PutConfigRule", ConfigRule={"ConfigRuleName": "fl", "Source": {"Owner": "AWS", "SourceIdentifier": "VPC_FLOW_LOGS_ENABLED"}})
check(verdict("fl", vpc_id) == "NON_COMPLIANT", "VPC without flow logs")
check(form("ec2", Action="CreateFlowLogs", **{"ResourceId.1": vpc_id, "ResourceType": "VPC", "TrafficType": "ALL", "LogDestinationType": "s3", "LogDestination": "arn:aws:s3:::cfg-open"})[0] == 200, "create flow log")
check(verdict("fl", vpc_id) == "COMPLIANT", "flow log seen by the rule")
cfg("PutConfigRule", ConfigRule={"ConfigRuleName": "dsg", "Source": {"Owner": "AWS", "SourceIdentifier": "VPC_DEFAULT_SECURITY_GROUP_CLOSED"}})
# SNS topic encryption
form("sns", Action="CreateTopic", Name="plain-topic")
cfg("PutConfigRule", ConfigRule={"ConfigRuleName": "snsk", "Source": {"Owner": "AWS", "SourceIdentifier": "SNS_ENCRYPTED_KMS"}})
check(verdict("snsk", "arn:aws:sns:us-east-1:123456789012:plain-topic") == "NON_COMPLIANT", "SNS topic without a KMS key")
# recorder + history of a real bucket change
cfg("PutConfigurationRecorder", ConfigurationRecorder={"name": "default", "roleARN": "arn:aws:iam::123456789012:role/cfg"})
cfg("PutDeliveryChannel", DeliveryChannel={"name": "default", "s3BucketName": "cfg-open"})
check(cfg("StartConfigurationRecorder", ConfigurationRecorderName="default")[0] == 200, "start recorder")
check(r.handle("PUT", "/cfg-open", {"versioning": ""}, auth("s3"), b'<VersioningConfiguration><Status>Enabled</Status></VersioningConfiguration>')["status"] < 300, "enable versioning")
st, d = cfg("GetResourceConfigHistory", resourceType="AWS::S3::Bucket", resourceId="cfg-open")
check(st == 200 and len(d["configurationItems"]) >= 1 and json.loads(d["configurationItems"][0]["configuration"])["versioning"] == "Enabled", f"history reflects the S3 wire change: {d}")
st, d = cfg("SelectResourceConfig", Expression="SELECT resourceId WHERE resourceType = 'AWS::EC2::VPC' AND configuration.flowLogsEnabled = true")
check([json.loads(x)["resourceId"] for x in d["Results"]] == [vpc_id], "SQL over live EC2 state")
# compliance-change events reach an SQS queue through the real EventBridge core
check(js("sqs", "AmazonSQS.CreateQueue", QueueName="cfg-events")[0] == 200, "queue")
qurl = js("sqs", "AmazonSQS.GetQueueUrl", QueueName="cfg-events")[1]["QueueUrl"]
qarn = "arn:aws:sqs:us-east-1:123456789012:cfg-events"
check(js("events", "AWSEvents.PutRule", Name="cfg-changes", EventPattern=json.dumps({"source": ["aws.config"], "detail-type": ["Config Rules Compliance Change"]}))[0] == 200, "events rule")
check(js("events", "AWSEvents.PutTargets", Rule="cfg-changes", Targets=[{"Id": "q", "Arn": qarn}])[0] == 200, "events target")
cfg("PutConfigRule", ConfigRule={"ConfigRuleName": "ver-live", "Source": {"Owner": "AWS", "SourceIdentifier": "S3_BUCKET_LOGGING_ENABLED"}})
cfg("DescribeComplianceByConfigRule")
st, d = js("sqs", "AmazonSQS.ReceiveMessage", QueueUrl=qurl, MaxNumberOfMessages=10)
bodies = [json.loads(m["Body"]) for m in d.get("Messages", [])]
check(any(b.get("source") == "aws.config" and b["detail"]["configRuleName"] == "ver-live" for b in bodies), f"compliance-change event delivered to SQS: {len(bodies)} messages")
# organization rule over the real Organizations + Config wires
org = lambda op, **p: js("organizations", "AWSOrganizationsV20161128." + op, **p)
org("CreateOrganization", FeatureSet="ALL")
check(cfg("PutOrganizationConfigRule", OrganizationConfigRuleName="org-v", OrganizationManagedRuleMetadata={"RuleIdentifier": "S3_BUCKET_VERSIONING_ENABLED"})[1]["__type"] == "OrganizationAccessDeniedException", "trusted access needed")
org("EnableAWSServiceAccess", ServicePrincipal="config-multiaccountsetup.amazonaws.com")
check(cfg("PutOrganizationConfigRule", OrganizationConfigRuleName="org-v", OrganizationManagedRuleMetadata={"RuleIdentifier": "S3_BUCKET_VERSIONING_ENABLED"})[0] == 200, "org rule over the wire")
check(len(cfg("GetOrganizationConfigRuleDetailedStatus", OrganizationConfigRuleName="org-v")[1]["OrganizationConfigRuleDetailedStatus"]) >= 1, "org status from the organizations core")
# remediation through the router
check(cfg("PutConfigRule", ConfigRule={"ConfigRuleName": "enc2", "Source": {"Owner": "AWS", "SourceIdentifier": "S3_BUCKET_SERVER_SIDE_ENCRYPTION_ENABLED"}})[0] == 200, "rule")
r.handle("PUT", "/cfg-rem", {}, auth("s3"), b"")
check(verdict("enc2", "cfg-rem") == "NON_COMPLIANT", "unencrypted bucket")
cfg("PutRemediationConfigurations", RemediationConfigurations=[{"ConfigRuleName": "enc2", "TargetType": "SSM_DOCUMENT", "TargetId": "AWS-EnableS3BucketEncryption",
                                                                 "Parameters": {"BucketName": {"ResourceValue": {"Value": "RESOURCE_ID"}}, "SSEAlgorithm": {"StaticValue": {"Values": ["AES256"]}}}}])
check(cfg("StartRemediationExecution", ConfigRuleName="enc2", ResourceKeys=[{"resourceType": "AWS::S3::Bucket", "resourceId": "cfg-rem"}])[1]["FailedItems"] == [], "remediation executed")
check(verdict("enc2", "cfg-rem") == "COMPLIANT", "bucket compliant after the remediation document ran against the real S3 store")
print(f"AWS Config wire: {ok} checks ALL GREEN")
