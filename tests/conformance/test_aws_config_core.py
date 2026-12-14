"""AWS Config rules + conformance packs core (core/aws_config_core.py). Host + Pyodide (no fastapi/boto3).

    PYTHONPATH=. <venv python> tests/conformance/test_aws_config_core.py
"""
import json
import sys

from core import aws_config_core as cfg
from core import kms_core
from core.iam_store import InMemoryIamStore
from core.kms_keystore import InMemoryKeyStore
from core.object_store import InMemoryObjectStore

n = 0


def check(cond, msg):
    global n
    if not cond:
        print("FAIL:", msg)
        sys.exit(1)
    n += 1


s3 = InMemoryObjectStore()
kms = InMemoryKeyStore()
iam = InMemoryIamStore()
vpc = {"sgs": {"sg-open": {"id": "sg-open", "name": "open", "vpc_id": "v", "ingress": [{"protocol": "tcp", "from_port": 22, "to_port": 22, "cidrs": ["0.0.0.0/0"]}]},
               "sg-ok": {"id": "sg-ok", "name": "ok", "vpc_id": "v", "ingress": [{"protocol": "tcp", "from_port": 22, "to_port": 22, "cidrs": ["10.0.0.0/8"]}]}},
       "instances": {"i-1": {"id": "i-1", "state": "running", "public_ip": "3.3.3.3", "sg_ids": ["sg-open"]}},
       "volumes": {"vol-a": {"id": "vol-a", "encrypted": False, "state": "available"}, "vol-b": {"id": "vol-b", "encrypted": True, "state": "available"}}}
s3.create_bucket("open-bkt")
s3.create_bucket("tight-bkt", versioning="Enabled")
s3.buckets["open-bkt"]["cfg"] = {"policy": json.dumps({"Statement": [{"Effect": "Allow", "Principal": "*", "Action": "s3:GetObject", "Resource": "arn:aws:s3:::open-bkt/*"}]})}
s3.buckets["tight-bkt"]["cfg"] = {"encryption": "<x/>", "policy": json.dumps({"Statement": [{"Effect": "Deny", "Principal": "*", "Action": "s3:*", "Resource": "*", "Condition": {"Bool": {"aws:SecureTransport": "false"}}}]}),
                                  "publicAccessBlock": "<PublicAccessBlockConfiguration><BlockPublicAcls>true</BlockPublicAcls><IgnorePublicAcls>true</IgnorePublicAcls><BlockPublicPolicy>true</BlockPublicPolicy><RestrictPublicBuckets>true</RestrictPublicBuckets></PublicAccessBlockConfiguration>"}
k1 = kms_core.dispatch(kms, "TrentService.CreateKey", {}).body["KeyMetadata"]["KeyId"]
k2 = kms_core.dispatch(kms, "TrentService.CreateKey", {}).body["KeyMetadata"]["KeyId"]
kms_core.dispatch(kms, "TrentService.ScheduleKeyDeletion", {"KeyId": k2, "PendingWindowInDays": 7})
kms_core.dispatch(kms, "TrentService.EnableKeyRotation", {"KeyId": k1})
iam.access_keys["AKIAROOT"] = {"access_key_id": "AKIAROOT", "user_name": "root", "status": "Active"}


def inventory():
    return cfg.collect(s3=s3, vpc_model=vpc, iam=iam, kms=kms, trails=0)


def call(op, **p):
    r = cfg.handle(s3, "StarlingDoveService." + op, json.dumps(p).encode(), inventory=inventory)
    return r["status"], json.loads(r["body"] or b"{}"), r


def put_rule(name, ident, **extra):
    return call("PutConfigRule", ConfigRule={"ConfigRuleName": name, "Source": {"Owner": "AWS", "SourceIdentifier": ident}, **extra})


# ── recorder + channel ──
st, d, _ = call("PutConfigurationRecorder", ConfigurationRecorder={"name": "default", "roleARN": "arn:aws:iam::123456789012:role/cfg"})
check(st == 200, "PutConfigurationRecorder")
check(call("PutConfigurationRecorder", ConfigurationRecorder={"name": "other", "roleARN": "arn:aws:iam::123456789012:role/cfg"})[1]["__type"] == "MaxNumberOfConfigurationRecordersExceededException", "one recorder only")
check(call("StartConfigurationRecorder", ConfigurationRecorderName="default")[1]["__type"] == "NoAvailableDeliveryChannelException", "start needs a channel")
check(call("PutDeliveryChannel", DeliveryChannel={"name": "default", "s3BucketName": "nope"})[1]["__type"] == "NoSuchBucketException", "channel needs a real bucket")
check(call("PutDeliveryChannel", DeliveryChannel={"name": "default", "s3BucketName": "tight-bkt"})[0] == 200, "PutDeliveryChannel")
check(call("StartConfigurationRecorder", ConfigurationRecorderName="default")[0] == 200, "start recorder")
rs = call("DescribeConfigurationRecorderStatus")[1]["ConfigurationRecordersStatus"][0]
check(rs["recording"] is True and rs["lastStatus"] == "SUCCESS", "recorder status recording")
check(call("DescribeConfigurationRecorders")[1]["ConfigurationRecorders"][0]["recordingGroup"]["allSupported"] is True, "default recording group")
check(call("DeleteDeliveryChannel", DeliveryChannelName="default")[1]["__type"] == "LastDeliveryChannelDeleteFailedException", "cannot delete channel while recording")
call("StopConfigurationRecorder", ConfigurationRecorderName="default")

# ── rules ──
check(put_rule("bad", "lower-case")[1]["__type"] == "InvalidParameterValueException", "bad managed identifier rejected")
for name, ident in [("s3-bucket-public-read-prohibited", "S3_BUCKET_PUBLIC_READ_PROHIBITED"), ("s3-bucket-server-side-encryption-enabled", "S3_BUCKET_SERVER_SIDE_ENCRYPTION_ENABLED"),
                    ("iam-root-access-key-check", "IAM_ROOT_ACCESS_KEY_CHECK"), ("restricted-ssh", "INCOMING_SSH_DISABLED"), ("encrypted-volumes", "ENCRYPTED_VOLUMES"),
                    ("cloudtrail-enabled", "CLOUD_TRAIL_ENABLED"), ("kms-cmk-not-scheduled-for-deletion", "KMS_CMK_NOT_SCHEDULED_FOR_DELETION"),
                    ("cmk-rotation", "CMK_BACKING_KEY_ROTATION_ENABLED"), ("ssl-only", "S3_BUCKET_SSL_REQUESTS_ONLY"), ("versioning", "S3_BUCKET_VERSIONING_ENABLED"),
                    ("rds-enc", "RDS_STORAGE_ENCRYPTED"), ("no-public-ip", "EC2_INSTANCE_NO_PUBLIC_IP")]:
    check(put_rule(name, ident)[0] == 200, "put " + name)
d = call("DescribeConfigRules", ConfigRuleNames=["restricted-ssh"])[1]["ConfigRules"][0]
check(d["ConfigRuleState"] == "ACTIVE" and d["ConfigRuleArn"].startswith("arn:aws:config:") and "_created" not in d, "DescribeConfigRules shape, no private fields")
check(call("DescribeConfigRules", ConfigRuleNames=["nope"])[1]["__type"] == "NoSuchConfigRuleException", "NoSuchConfigRule")


def verdicts(rule):
    return {e["EvaluationResultIdentifier"]["EvaluationResultQualifier"]["ResourceId"]: e["ComplianceType"]
            for e in call("GetComplianceDetailsByConfigRule", ConfigRuleName=rule)[1]["EvaluationResults"]}


check(verdicts("s3-bucket-public-read-prohibited") == {"open-bkt": "NON_COMPLIANT", "tight-bkt": "COMPLIANT"}, "public-read verdicts")
check(verdicts("s3-bucket-server-side-encryption-enabled") == {"open-bkt": "NON_COMPLIANT", "tight-bkt": "COMPLIANT"}, "sse verdicts")
check(verdicts("ssl-only") == {"open-bkt": "NON_COMPLIANT", "tight-bkt": "COMPLIANT"}, "ssl-only verdicts")
check(verdicts("versioning") == {"open-bkt": "NON_COMPLIANT", "tight-bkt": "COMPLIANT"}, "versioning verdicts")
check(verdicts("restricted-ssh") == {"sg-open": "NON_COMPLIANT", "sg-ok": "COMPLIANT"}, "restricted-ssh verdicts")
check(verdicts("encrypted-volumes") == {"vol-a": "NON_COMPLIANT", "vol-b": "COMPLIANT"}, "encrypted-volumes verdicts")
check(verdicts("iam-root-access-key-check") == {"123456789012": "NON_COMPLIANT"}, "root key present -> non compliant")
check(verdicts("cloudtrail-enabled") == {"123456789012": "NON_COMPLIANT"}, "no trail -> non compliant")
check(verdicts("kms-cmk-not-scheduled-for-deletion") == {k1: "COMPLIANT", k2: "NON_COMPLIANT"}, "kms pending deletion")
check(verdicts("cmk-rotation") == {k1: "COMPLIANT"}, "rotation: pending-deletion key skipped, rotated key compliant")
check(verdicts("no-public-ip") == {"i-1": "NON_COMPLIANT"}, "instance public ip")
check(verdicts("rds-enc") == {}, "no DBs -> no results")
# live: fixing the world reflects at once, no evaluation lag
iam.access_keys.clear()
check(verdicts("iam-root-access-key-check") == {"123456789012": "COMPLIANT"}, "evaluation is live")
byrule = {r["ConfigRuleName"]: r["Compliance"]["ComplianceType"] for r in call("DescribeComplianceByConfigRule")[1]["ComplianceByConfigRules"]}
check(byrule["rds-enc"] == "INSUFFICIENT_DATA" and byrule["restricted-ssh"] == "NON_COMPLIANT" and byrule["iam-root-access-key-check"] == "COMPLIANT", "DescribeComplianceByConfigRule")
check(all(r["ConfigRuleName"] == "restricted-ssh" for r in call("DescribeComplianceByConfigRule", ConfigRuleNames=["restricted-ssh"], ComplianceTypes=["NON_COMPLIANT"])[1]["ComplianceByConfigRules"]), "filter by rule + type")
res = {(r["ResourceType"], r["ResourceId"]): r["Compliance"]["ComplianceType"] for r in call("DescribeComplianceByResource")[1]["ComplianceByResources"]}
check(res[("AWS::S3::Bucket", "open-bkt")] == "NON_COMPLIANT" and res[("AWS::S3::Bucket", "tight-bkt")] == "COMPLIANT", "DescribeComplianceByResource")
dr = call("GetComplianceDetailsByResource", ResourceType="AWS::EC2::SecurityGroup", ResourceId="sg-open")[1]["EvaluationResults"]
check(any(e["ComplianceType"] == "NON_COMPLIANT" for e in dr), "GetComplianceDetailsByResource")
check(call("GetComplianceSummaryByConfigRule")[1]["ComplianceSummary"]["NonCompliantResourceCount"]["CappedCount"] >= 5, "summary by rule")
check(call("GetComplianceSummaryByResourceType")[1]["ComplianceSummariesByResourceType"], "summary by type")
check(call("StartConfigRulesEvaluation", ConfigRuleNames=["restricted-ssh"])[0] == 200 and call("StartConfigRulesEvaluation", ConfigRuleNames=["zz"])[0] == 400, "StartConfigRulesEvaluation")
# scope + parameters
put_rule("scoped", "S3_BUCKET_VERSIONING_ENABLED", Scope={"ComplianceResourceId": "tight-bkt", "ComplianceResourceTypes": ["AWS::S3::Bucket"]})
check(verdicts("scoped") == {"tight-bkt": "COMPLIANT"}, "scope narrows evaluation")
vpc["sgs"]["sg-db"] = {"id": "sg-db", "name": "db", "vpc_id": "v", "ingress": [{"protocol": "tcp", "from_port": 3306, "to_port": 3306, "cidrs": ["0.0.0.0/0"]}]}
put_rule("ports", "RESTRICTED_INCOMING_TRAFFIC", InputParameters=json.dumps({"blockedPort1": "3306"}))
check(verdicts("ports")["sg-db"] == "NON_COMPLIANT", "blockedPort parameter")
# custom + unknown managed: stored, honest
put_rule("cust", "arn:aws:lambda:us-east-1:123456789012:function:f") if False else None
check(call("PutConfigRule", ConfigRule={"ConfigRuleName": "cust", "Source": {"Owner": "CUSTOM_LAMBDA", "SourceIdentifier": "arn:aws:lambda:us-east-1:123456789012:function:f",
                                                                          "SourceDetails": [{"EventSource": "aws.config", "MessageType": "ScheduledNotification"}]}})[0] == 200, "custom lambda stored")
put_rule("future", "SOME_UNIMPLEMENTED_RULE")
check({r["ConfigRuleName"]: r["Compliance"]["ComplianceType"] for r in call("DescribeComplianceByConfigRule")[1]["ComplianceByConfigRules"]}["cust"] == "INSUFFICIENT_DATA", "custom rule -> INSUFFICIENT_DATA")
ev = call("DescribeConfigRuleEvaluationStatus", ConfigRuleNames=["cust", "restricted-ssh"])[1]["ConfigRulesEvaluationStatus"]
check(ev[0]["LastErrorCode"] == "Vyomi.NoLambdaRuntime" and "LastSuccessfulEvaluationTime" in ev[1], "evaluation status marks a custom Lambda rule with no runtime wired")
check(call("DeleteConfigRule", ConfigRuleName="cust")[0] == 200 and call("DeleteConfigRule", ConfigRuleName="cust")[1]["__type"] == "NoSuchConfigRuleException", "DeleteConfigRule")
check(call("ListDiscoveredResources", resourceType="AWS::S3::Bucket")[1]["resourceIdentifiers"][0]["resourceType"] == "AWS::S3::Bucket", "ListDiscoveredResources")
arn = call("DescribeConfigRules", ConfigRuleNames=["ports"])[1]["ConfigRules"][0]["ConfigRuleArn"]
call("TagResource", ResourceArn=arn, Tags=[{"Key": "k", "Value": "v"}])
check(call("ListTagsForResource", ResourceArn=arn)[1]["Tags"] == [{"Key": "k", "Value": "v"}], "tags")
# paging
p1 = call("GetComplianceDetailsByConfigRule", ConfigRuleName="restricted-ssh", Limit=1)[1]
check(len(p1["EvaluationResults"]) == 1 and p1["NextToken"], "paging")

# ── conformance packs ──
tpls = call("VyomiListConformancePackTemplates")[1]["Templates"]
check({t["Name"] for t in tpls} == set(cfg.PACK_TEMPLATES), "built-in templates listed")
body = call("VyomiGetConformancePackTemplate", Name="Operational-Best-Practices-for-Amazon-S3")[1]["TemplateBody"]
check(call("PutConformancePack", ConformancePackName="s3-pack", TemplateBody=body)[0] == 200, "PutConformancePack (JSON built-in)")
pk = call("DescribeConformancePacks")[1]["ConformancePackDetails"][0]
check(pk["ConformancePackName"] == "s3-pack" and pk["ConformancePackArn"].startswith("arn:aws:config:"), "DescribeConformancePacks")
check(call("DescribeConformancePackStatus")[1]["ConformancePackStatusDetails"][0]["ConformancePackState"] == "CREATE_COMPLETE", "pack status")
det = call("GetConformancePackComplianceDetails", ConformancePackName="s3-pack")[1]["ConformancePackRuleEvaluationResults"]
bad = sorted((e["EvaluationResultIdentifier"]["EvaluationResultQualifier"]["ConfigRuleName"].split("-conformance")[0], e["EvaluationResultIdentifier"]["EvaluationResultQualifier"]["ResourceId"]) for e in det if e["ComplianceType"] == "NON_COMPLIANT")
check(len(det) == 14 and len(bad) == 7, "pack details: 7 rules x 2 buckets, NC counted")
check(all(e["EvaluationResultIdentifier"]["EvaluationResultQualifier"]["ConfigRuleName"].startswith("s3-bucket-") and "-conformance-pack-" in e["EvaluationResultIdentifier"]["EvaluationResultQualifier"]["ConfigRuleName"] for e in det), "pack rule naming")
f = call("GetConformancePackComplianceDetails", ConformancePackName="s3-pack", Filters={"ComplianceType": "COMPLIANT", "ResourceId": "tight-bkt"})[1]["ConformancePackRuleEvaluationResults"]
check(len(f) == 6, "pack filters")
check(call("GetConformancePackComplianceSummary", ConformancePackNames=["s3-pack"])[1]["ConformancePackComplianceSummaryList"][0]["ConformancePackComplianceStatus"] == "NON_COMPLIANT", "pack summary")
pc = call("DescribeConformancePackCompliance", ConformancePackName="s3-pack")[1]["ConformancePackRuleComplianceList"]
check(len(pc) == 7, "pack rule compliance")
check(call("DeleteConfigRule", ConfigRuleName=pc[0]["ConfigRuleName"])[1]["__type"] == "ResourceInUseException", "pack-owned rule cannot be deleted alone")
# YAML (the shape AWS sample packs use)
yaml_t = """Parameters:
  Thing:
    Default: x
    Type: String
Resources:
  RestrictedSsh:
    Properties:
      ConfigRuleName: restricted-ssh
      Description: "No SSH from the world."
      Source:
        Owner: AWS
        SourceIdentifier: INCOMING_SSH_DISABLED
    Type: AWS::Config::ConfigRule
  Ports:
    Properties:
      ConfigRuleName: ports
      InputParameters:
        blockedPort1: '3306'
      Source:
        Owner: AWS
        SourceIdentifier: RESTRICTED_INCOMING_TRAFFIC
      Scope:
        ComplianceResourceTypes:
        - AWS::EC2::SecurityGroup
    Type: AWS::Config::ConfigRule
"""
check(call("PutConformancePack", ConformancePackName="yaml-pack", TemplateBody=yaml_t)[0] == 200, "PutConformancePack (YAML)")
yd = call("GetConformancePackComplianceDetails", ConformancePackName="yaml-pack", Filters={"ComplianceType": "NON_COMPLIANT"})[1]["ConformancePackRuleEvaluationResults"]
check({e["EvaluationResultIdentifier"]["EvaluationResultQualifier"]["ResourceId"] for e in yd} == {"sg-open", "sg-db"}, "YAML pack evaluates (parameters + scope parsed)")
check(call("PutConformancePack", ConformancePackName="bad", TemplateBody="Resources: {}")[1]["__type"] == "ConformancePackTemplateValidationException", "template without rules rejected")
check(call("PutConformancePack", ConformancePackName="bad", TemplateS3Uri="s3://tight-bkt/missing.yaml")[1]["__type"] == "ConformancePackTemplateValidationException", "S3 template unreadable")
r = cfg.handle(s3, "StarlingDoveService.PutConformancePack", json.dumps({"ConformancePackName": "from-s3", "TemplateS3Uri": "s3://b/k.json"}).encode(), inventory=inventory,
               read_s3=lambda b, k: body.encode())
check(r["status"] == 200, "TemplateS3Uri via the host reader")
before = len(call("DescribeConfigRules")[1]["ConfigRules"])
check(call("DeleteConformancePack", ConformancePackName="yaml-pack")[0] == 200 and len(call("DescribeConfigRules")[1]["ConfigRules"]) == before - 2, "DeleteConformancePack removes its rules")
check(call("DeleteConformancePack", ConformancePackName="yaml-pack")[1]["__type"] == "NoSuchConformancePackException", "NoSuchConformancePack")
check(call("Bogus")[1]["__type"] == "UnknownOperationException", "unknown op")
check(cfg.handle(s3, "StarlingDoveService.PutConfigRule", b"{")["status"] == 400, "bad json")
print(f"AWS Config core: {n} checks ALL GREEN")
