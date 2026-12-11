"""AWS Config wave 2 (core/aws_config_{rules,adv,packs}_core.py): managed rules over their parameters, configuration items + history,
SQL subset, aggregators, organization rules / packs, remediation, EventBridge events, template Parameters + intrinsics.
Host + Pyodide (no fastapi/boto3).   PYTHONPATH=. <python> tests/conformance/test_aws_config_wave2.py
"""
import json
import sys
import time
import types

from core import aws_config_core as cfg
from core import aws_config_packs_core as packs
from core import aws_config_rules_core as rules
from core import aws_config_adv_core as adv
from core.iam_store import InMemoryIamStore
from core.object_store import InMemoryObjectStore

n = 0


def check(cond, msg):
    global n
    if not cond:
        print("FAIL:", msg)
        sys.exit(1)
    n += 1


NOW = time.time()
OLD = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(NOW - 200 * 86400))
s3 = InMemoryObjectStore()
iam = InMemoryIamStore()
s3.create_bucket("a-bkt", versioning="Enabled")
s3.create_bucket("b-bkt")
s3.buckets["a-bkt"]["logging"] = "<BucketLoggingStatus/>"
s3.buckets["a-bkt"]["cfg"] = {"encryption": '<ServerSideEncryptionConfiguration><Rule><ApplyServerSideEncryptionByDefault><SSEAlgorithm>aws:kms</SSEAlgorithm></ApplyServerSideEncryptionByDefault></Rule></ServerSideEncryptionConfiguration>',
                              "replication": "<x/>", "lifecycle": "<y/>",
                              "policy": json.dumps({"Statement": [{"Effect": "Allow", "Principal": "*", "Action": "s3:PutObject", "Resource": "*"}]})}
s3.buckets["b-bkt"]["cfg"] = {}
iam.users.update({"alice": {"user_name": "alice", "created": OLD, "attached_policies": ["arn:aws:iam::aws:policy/AdministratorAccess"], "inline_policies": {}, "groups": [], "login_profile": {"x": 1}},
                  "bob": {"user_name": "bob", "created": OLD, "attached_policies": [], "inline_policies": {"p": {}}, "groups": ["devs"]}})
iam.groups.update({"devs": {"members": ["bob"], "attached_policies": [], "inline_policies": {}}, "empty": {"members": [], "attached_policies": [], "inline_policies": {}}})
iam.access_keys["AKIAOLD"] = {"access_key_id": "AKIAOLD", "user_name": "alice", "status": "Active", "created": OLD}
iam.access_keys["AKIANEW"] = {"access_key_id": "AKIANEW", "user_name": "bob", "status": "Active", "created": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(NOW - 86400)),
                              "last_used": {"time": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(NOW - 3600))}}
iam.policies["arn:aws:iam::123456789012:policy/admin"] = {"policy_name": "admin", "document": json.dumps({"Statement": [{"Effect": "Allow", "Action": "*", "Resource": "*"}]})}
iam.policies["arn:aws:iam::123456789012:policy/ro"] = {"policy_name": "ro", "document": json.dumps({"Statement": [{"Effect": "Allow", "Action": "s3:Get*", "Resource": "*"}]})}
iam.password_policy = {"MinimumPasswordLength": 8, "RequireNumbers": True}
vpc = {"sgs": {"sg-def": {"id": "sg-def", "is_default": True, "name": "default", "vpc_id": "vpc-1", "ingress": [{"protocol": "-1", "cidrs": [], "sgs": ["sg-def"]}], "egress": [{"protocol": "-1", "cidrs": ["0.0.0.0/0"]}]},
                "sg-web": {"id": "sg-web", "name": "web", "vpc_id": "vpc-1", "ingress": [{"protocol": "tcp", "from_port": 443, "to_port": 443, "cidrs": ["0.0.0.0/0"]}, {"protocol": "tcp", "from_port": 22, "to_port": 22, "cidrs": ["0.0.0.0/0"]}], "egress": []}},
       "instances": {"i-1": {"id": "i-1", "state": "running", "public_ip": "", "sg_ids": ["sg-web"], "metadata_tokens": "optional", "monitoring": False, "instance_type": "t3.large", "ebs_optimized": True, "image_id": "ami-1"},
                     "i-2": {"id": "i-2", "state": "running", "public_ip": "", "sg_ids": [], "metadata_tokens": "required", "monitoring": True, "iam_instance_profile": "p", "instance_type": "t3.micro", "image_id": "ami-2"}},
       "volumes": {"vol-a": {"id": "vol-a", "encrypted": False, "state": "available", "attachments": []}, "vol-b": {"id": "vol-b", "encrypted": True, "state": "in-use", "attachments": [{"instance_id": "i-1"}]}},
       "vpcs": {"vpc-1": {"id": "vpc-1", "igw": "igw-1"}, "vpc-2": {"id": "vpc-2", "igw": None}}, "igws": {"igw-1": {"id": "igw-1", "vpc_id": "vpc-1"}},
       "subnets": {"subnet-1": {"id": "subnet-1", "map_public_ip": True}, "subnet-2": {"id": "subnet-2", "map_public_ip": False}},
       "flow_logs": {"fl-1": {"id": "fl-1", "resource_id": "vpc-1", "resource_type": "VPC", "status": "ACTIVE"}},
       "addresses": {"eipalloc-1": {"allocation_id": "eipalloc-1", "public_ip": "1.1.1.1", "instance_id": "i-1"}, "eipalloc-2": {"allocation_id": "eipalloc-2", "public_ip": "2.2.2.2"}},
       "snapshots": {"snap-1": {"id": "snap-1", "encrypted": True}}, "account": {"ebs_encryption_by_default": False}}


class Rds:
    snapshots = {"rds-snap": {"storage_encrypted": False}}
    DB = {"db1": {"publicly_accessible": False, "storage_encrypted": True, "backup_retention_period": 7, "multi_az": True, "deletion_protection": False, "auto_minor_version_upgrade": True},
          "db2": {"publicly_accessible": True, "storage_encrypted": False, "backup_retention_period": 0, "multi_az": False, "deletion_protection": True, "auto_minor_version_upgrade": False}}

    def instance_ids(self):
        return sorted(self.DB)

    def get_instance(self, i):
        return self.DB[i]


elbv2 = types.SimpleNamespace(
    load_balancers={"arn:lb/app": {"LoadBalancerName": "app", "Type": "application", "Scheme": "internet-facing",
                                   "_attrs": {"deletion_protection.enabled": "false", "access_logs.s3.enabled": "true", "routing.http.drop_invalid_header_fields.enabled": "false"}},
                    "arn:lb/net": {"LoadBalancerName": "net", "Type": "network", "Scheme": "internal",
                                   "_attrs": {"deletion_protection.enabled": "true", "access_logs.s3.enabled": "false", "load_balancing.cross_zone.enabled": "true"}}},
    listeners={"l1": {"LoadBalancerArn": "arn:lb/app", "Protocol": "HTTP", "DefaultActions": [{"Type": "forward"}]},
               "l2": {"LoadBalancerArn": "arn:lb/app", "Protocol": "HTTPS", "DefaultActions": [{"Type": "forward"}]}})
msg = types.SimpleNamespace(topics={"arn:aws:sns:us-east-1:123456789012:t1": {"attributes": {"KmsMasterKeyId": "k"}}, "arn:aws:sns:us-east-1:123456789012:t2": {"attributes": {}}}, queues={})
lam = types.SimpleNamespace(_lambda_functions={
    "f1": {"name": "f1", "runtime": "python3.12", "timeout": 30, "memory_size": 128, "vpc_config": None, "dead_letter_config": None, "policy_statements": [{"Effect": "Allow", "Principal": "*", "Action": "lambda:InvokeFunction"}]},
    "f2": {"name": "f2", "runtime": "nodejs20.x", "timeout": 3, "memory_size": 128, "vpc_config": {"SubnetIds": ["s"]}, "dead_letter_config": {"TargetArn": "arn:x"}, "policy_statements": []}})
s3.account.setdefault("s3ext", {"trails": {"t": {"Name": "t", "LogFileValidationEnabled": True, "IsMultiRegionTrail": True, "_logging": True, "KmsKeyId": "k"},
                                         "u": {"Name": "u", "LogFileValidationEnabled": False, "_logging": True}}})
s3.account["secscan_root"] = {"secscan": {"gd": {"detectors": {"d": {"status": "ENABLED"}}}, "hub": {"enabled": False}}}
CTX = {"org": lambda: ORG, "emit": lambda t, r, d: EVENTS.append((t, r, d)), "s3": s3, "vpc": lambda: vpc, "ssm_call": lambda op, p: (400, {"message": "no ssm"})}
ORG = None
EVENTS = []


def inventory():
    inv = cfg.collect(s3=s3, vpc_model=vpc, iam=iam, rds=Rds(), kms=None, trails=1, lam=lam, elbv2=elbv2, msg=msg)
    inv["now"] = NOW
    return inv


def call(op, **p):
    r = cfg.handle(s3, "StarlingDoveService." + op, json.dumps(p).encode(), inventory=inventory, ctx=CTX)
    return r["status"], json.loads(r["body"] or b"{}")


def verdicts(ident, params=None, name=None):
    name = name or "r-" + ident.lower().replace("_", "-")[:100]
    cfg_ = {"ConfigRuleName": name, "Source": {"Owner": "AWS", "SourceIdentifier": ident}}
    if params is not None:
        cfg_["InputParameters"] = json.dumps(params)
    st, d = call("PutConfigRule", ConfigRule=cfg_)
    check(st == 200, f"put {ident}: {d}")
    st, d = call("GetComplianceDetailsByConfigRule", ConfigRuleName=name)
    return {e["EvaluationResultIdentifier"]["EvaluationResultQualifier"]["ResourceId"]: e["ComplianceType"] for e in d["EvaluationResults"]}


C, NC = "COMPLIANT", "NON_COMPLIANT"

# ── breadth: 60+ managed rules, every one with a verdict function
check(len(cfg.MANAGED_RULES) >= 60, f"{len(cfg.MANAGED_RULES)} managed rules")
listed = call("VyomiListManagedRules")[1]["ManagedRules"]
check(len(listed) == len(cfg.MANAGED_RULES) and any(r.get("Note") for r in listed), "VyomiListManagedRules lists every engine rule, with partial notes")

# ── IAM
v = verdicts("IAM_PASSWORD_POLICY")
check(v == {"123456789012": NC}, "password policy too weak under defaults")
v = verdicts("IAM_PASSWORD_POLICY", {"RequireUppercaseCharacters": "false", "RequireLowercaseCharacters": "false", "RequireSymbols": "false", "MinimumPasswordLength": "8",
                                     "PasswordReusePrevention": "0", "MaxPasswordAge": "0"}, "pw2")
check(v["123456789012"] == NC, "MaxPasswordAge=0 in policy still non-compliant (expiry required)")
iam.password_policy = {"MinimumPasswordLength": 14, "RequireNumbers": True, "RequireSymbols": True, "RequireUppercaseCharacters": True, "RequireLowercaseCharacters": True,
                       "PasswordReusePrevention": 24, "MaxPasswordAge": 90}
check(verdicts("IAM_PASSWORD_POLICY")["123456789012"] == C, "strong policy compliant")
iam.password_policy = None
check(verdicts("IAM_PASSWORD_POLICY")["123456789012"] == NC, "no policy at all")
check(call("PutConfigRule", ConfigRule={"ConfigRuleName": "bad-p", "Source": {"Owner": "AWS", "SourceIdentifier": "IAM_PASSWORD_POLICY"}, "InputParameters": '{"MinimumPasswordLength": "x"}'})[1]["__type"] == "InvalidParameterValueException", "param type validated")
check(call("PutConfigRule", ConfigRule={"ConfigRuleName": "bad-q", "Source": {"Owner": "AWS", "SourceIdentifier": "DESIRED_INSTANCE_TYPE"}})[1]["__type"] == "InvalidParameterValueException", "required param validated")
v = verdicts("ACCESS_KEYS_ROTATED")
check(v == {"alice": NC, "bob": C}, f"keys rotated: {v}")
check(verdicts("ACCESS_KEYS_ROTATED", {"maxAccessKeyAge": "365"}, "ak365")["alice"] == C, "maxAccessKeyAge parameter")
v = verdicts("IAM_USER_UNUSED_CREDENTIALS_CHECK")
check(v == {"alice": NC, "bob": C}, f"unused creds: {v}")
v = verdicts("IAM_POLICY_NO_STATEMENTS_WITH_ADMIN_ACCESS")
check(v["arn:aws:iam::123456789012:policy/admin"] == NC and v["arn:aws:iam::123456789012:policy/ro"] == C, "admin policy")
check(verdicts("IAM_POLICY_NO_STATEMENTS_WITH_FULL_ACCESS")["arn:aws:iam::123456789012:policy/ro"] == C, "full-access policy")
check(verdicts("IAM_USER_NO_POLICIES_CHECK") == {"alice": NC, "bob": NC}, "user no policies")
check(verdicts("IAM_USER_GROUP_MEMBERSHIP_CHECK") == {"alice": NC, "bob": C}, "group membership")
check(verdicts("IAM_USER_GROUP_MEMBERSHIP_CHECK", {"groupList": "ops"}, "gm-ops") == {"alice": NC, "bob": NC}, "groupList parameter")
check(verdicts("IAM_GROUP_HAS_USERS_CHECK") == {"devs": C, "empty": NC}, "group has users")
check(verdicts("IAM_NO_INLINE_POLICY_CHECK")["bob"] == NC, "inline policy")
check(verdicts("MFA_ENABLED_FOR_IAM_CONSOLE_ACCESS") == {"alice": NC}, "console MFA only for console users")
check(verdicts("IAM_POLICY_BLACKLISTED_CHECK", {"policyArns": "arn:aws:iam::aws:policy/AdministratorAccess"}, "bl")["alice"] == NC, "blacklisted policy")

# ── S3
check(verdicts("S3_BUCKET_PUBLIC_WRITE_PROHIBITED") == {"a-bkt": NC, "b-bkt": C}, "public write")
check(verdicts("S3_BUCKET_LOGGING_ENABLED") == {"a-bkt": C, "b-bkt": NC}, "logging")
check(verdicts("S3_DEFAULT_ENCRYPTION_KMS") == {"a-bkt": C, "b-bkt": NC}, "KMS default encryption")
check(verdicts("S3_BUCKET_REPLICATION_ENABLED") == {"a-bkt": C, "b-bkt": NC}, "replication")
check(verdicts("S3_LIFECYCLE_POLICY_CHECK") == {"a-bkt": C, "b-bkt": NC}, "lifecycle")
check(set(verdicts("S3_BUCKET_LEVEL_PUBLIC_ACCESS_PROHIBITED").values()) == {NC}, "BPA off")
check(set(verdicts("S3_BUCKET_MFA_DELETE_ENABLED").values()) == {NC}, "MFA delete")

# ── EC2 / VPC
check(verdicts("VPC_FLOW_LOGS_ENABLED") == {"vpc-1": C, "vpc-2": NC}, "flow logs")
check(verdicts("VPC_DEFAULT_SECURITY_GROUP_CLOSED") == {"sg-def": NC}, "default sg closed")
check(verdicts("EC2_IMDSV2_CHECK") == {"i-1": NC, "i-2": C}, "IMDSv2")
check(verdicts("EC2_INSTANCE_DETAILED_MONITORING_ENABLED") == {"i-1": NC, "i-2": C}, "detailed monitoring")
check(verdicts("EC2_INSTANCE_PROFILE_ATTACHED") == {"i-1": NC, "i-2": C}, "instance profile")
check(verdicts("EC2_EBS_ENCRYPTION_BY_DEFAULT") == {"123456789012": NC}, "ebs default encryption")
check(verdicts("EC2_VOLUME_INUSE_CHECK") == {"vol-a": NC, "vol-b": C}, "volume in use")
check(verdicts("DESIRED_INSTANCE_TYPE", {"instanceType": "t3.micro,t3.small"}, "dit") == {"i-1": NC, "i-2": C}, "desired instance type")
check(verdicts("APPROVED_AMIS_BY_ID", {"amiIds": "ami-2"}, "ami") == {"i-1": NC, "i-2": C}, "approved AMIs")
check(verdicts("EIP_ATTACHED") == {"eipalloc-1": C, "eipalloc-2": NC}, "EIP attached")
check(verdicts("INTERNET_GATEWAY_AUTHORIZED_VPC_ONLY", {"AuthorizedVpcIds": "vpc-2"}, "igw") == {"igw-1": NC}, "igw vpc")
check(verdicts("SUBNET_AUTO_ASSIGN_PUBLIC_IP_DISABLED") == {"subnet-1": NC, "subnet-2": C}, "subnet public ip")
v = verdicts("VPC_SG_OPEN_ONLY_TO_AUTHORIZED_PORTS", {"authorizedTcpPorts": "443"}, "sgports")
check(v["sg-web"] == NC and v["sg-def"] == C, f"authorized ports: {v}")
check(verdicts("VPC_SG_OPEN_ONLY_TO_AUTHORIZED_PORTS", {"authorizedTcpPorts": "22,443"}, "sgports2")["sg-web"] == C, "authorized ports list")
check(verdicts("EBS_SNAPSHOT_PUBLIC_RESTORABLE_CHECK") == {"snap-1": C}, "snapshot public")

# ── RDS / ELB / detective / Lambda / SNS
check(verdicts("DB_INSTANCE_BACKUP_ENABLED") == {"db1": C, "db2": NC}, "rds backup")
check(verdicts("DB_INSTANCE_BACKUP_ENABLED", {"backupRetentionMinimum": "14"}, "bk14")["db1"] == NC, "rds backup minimum")
check(verdicts("RDS_MULTI_AZ_SUPPORT") == {"db1": C, "db2": NC}, "multi-az")
check(verdicts("RDS_INSTANCE_DELETION_PROTECTION_ENABLED") == {"db1": NC, "db2": C}, "deletion protection")
check(verdicts("RDS_AUTOMATIC_MINOR_VERSION_UPGRADE_ENABLED") == {"db1": C, "db2": NC}, "minor upgrade")
check(verdicts("RDS_SNAPSHOT_ENCRYPTED") == {"rds-snap": NC}, "rds snapshot")
check(verdicts("ELB_DELETION_PROTECTION_ENABLED") == {"arn:lb/app": NC, "arn:lb/net": C}, "elb deletion protection")
check(verdicts("ELB_LOGGING_ENABLED") == {"arn:lb/app": C, "arn:lb/net": NC}, "elb logging")
check(verdicts("ALB_HTTP_DROP_INVALID_HEADER_ENABLED") == {"arn:lb/app": NC}, "alb drop headers")
check(verdicts("ALB_HTTP_TO_HTTPS_REDIRECTION_CHECK") == {"arn:lb/app": NC}, "alb redirect")
check(verdicts("CLOUD_TRAIL_LOG_FILE_VALIDATION_ENABLED") == {"t": C, "u": NC}, "trail validation")
check(verdicts("CLOUD_TRAIL_ENCRYPTION_ENABLED") == {"t": C, "u": NC}, "trail encryption")
check(verdicts("MULTI_REGION_CLOUD_TRAIL_ENABLED") == {"123456789012": C}, "multi-region trail")
check(verdicts("GUARDDUTY_ENABLED_CENTRALIZED") == {"123456789012": C}, "guardduty")
check(verdicts("SECURITYHUB_ENABLED") == {"123456789012": NC}, "security hub")
check(verdicts("LAMBDA_FUNCTION_PUBLIC_ACCESS_PROHIBITED") == {"f1": NC, "f2": C}, "lambda public")
check(verdicts("LAMBDA_INSIDE_VPC") == {"f1": NC, "f2": C}, "lambda vpc")
check(verdicts("LAMBDA_DLQ_CHECK") == {"f1": NC, "f2": C}, "lambda dlq")
check(verdicts("LAMBDA_FUNCTION_SETTINGS_CHECK", {"runtime": "python3.12", "timeout": "10"}, "ls") == {"f1": NC, "f2": NC}, "lambda settings")
check(verdicts("SNS_ENCRYPTED_KMS") == {"arn:aws:sns:us-east-1:123456789012:t1": C, "arn:aws:sns:us-east-1:123456789012:t2": NC}, "sns kms")

# ── configuration items + history (needs a recorder)
check(call("GetResourceConfigHistory", resourceType="AWS::S3::Bucket", resourceId="b-bkt")[1]["__type"] == "ResourceNotDiscoveredException", "no history before recording")
call("PutConfigurationRecorder", ConfigurationRecorder={"name": "default", "roleARN": "arn:aws:iam::123456789012:role/cfg"})
call("PutDeliveryChannel", DeliveryChannel={"name": "default", "s3BucketName": "a-bkt", "s3KeyPrefix": "cfg"})
call("StartConfigurationRecorder", ConfigurationRecorderName="default")
h = call("GetResourceConfigHistory", resourceType="AWS::S3::Bucket", resourceId="b-bkt")[1]["configurationItems"]
check(len(h) == 1 and h[0]["configurationItemStatus"] == "ResourceDiscovered" and json.loads(h[0]["configuration"])["versioning"] == "Disabled", "baseline item")
s3.buckets["b-bkt"]["versioning"] = "Enabled"
h = call("GetResourceConfigHistory", resourceType="AWS::S3::Bucket", resourceId="b-bkt")[1]["configurationItems"]
check(len(h) == 2 and h[0]["configurationItemStatus"] == "OK" and json.loads(h[0]["configuration"])["versioning"] == "Enabled", "change captured, newest first")
fw = call("GetResourceConfigHistory", resourceType="AWS::S3::Bucket", resourceId="b-bkt", chronologicalOrder="Forward")[1]["configurationItems"]
check(fw[0]["configurationItemStatus"] == "ResourceDiscovered" and fw[0]["configurationItemMD5Hash"] != fw[1]["configurationItemMD5Hash"], "forward order + MD5 differs")
check(len(call("GetResourceConfigHistory", resourceType="AWS::S3::Bucket", resourceId="b-bkt", limit=1)[1]["configurationItems"]) == 1, "limit")
s3.create_bucket("c-bkt")
call("GetDiscoveredResourceCounts")
s3.delete_bucket("c-bkt") if hasattr(s3, "delete_bucket") else s3.buckets.pop("c-bkt")
h = call("GetResourceConfigHistory", resourceType="AWS::S3::Bucket", resourceId="c-bkt")[1]["configurationItems"]
check(h and h[0]["configurationItemStatus"] == "ResourceDeleted", "delete recorded")
check(call("GetResourceConfigHistory", resourceType="AWS::Bogus::Thing", resourceId="x")[1]["__type"] == "ValidationException", "unknown type")
st, d = call("BatchGetResourceConfig", resourceKeys=[{"resourceType": "AWS::S3::Bucket", "resourceId": "a-bkt"}, {"resourceType": "AWS::S3::Bucket", "resourceId": "nope"}])
check(len(d["baseConfigurationItems"]) == 1 and len(d["unprocessedResourceKeys"]) == 1, "BatchGetResourceConfig")
cnt = call("GetDiscoveredResourceCounts", resourceTypes=["AWS::S3::Bucket", "AWS::EC2::Instance"])[1]
check({c["resourceType"]: c["count"] for c in cnt["resourceCounts"]} == {"AWS::EC2::Instance": 2, "AWS::S3::Bucket": 2}, "discovered counts")
ld = call("ListDiscoveredResources", resourceType="AWS::EC2::VPC")[1]["resourceIdentifiers"]
check({x["resourceId"] for x in ld} == {"vpc-1", "vpc-2"}, "ListDiscoveredResources new types")
snap = call("DeliverConfigSnapshot", deliveryChannelName="default")
check(snap[0] == 200 and snap[1]["configSnapshotId"], "DeliverConfigSnapshot")
check(any("ConfigSnapshot" in k for k in (s3.objects.get("a-bkt") or {})), "snapshot object written to the delivery bucket")

# ── SQL subset
def sel(q, agg=False, **kw):
    st, d = call("SelectAggregateResourceConfig" if agg else "SelectResourceConfig", Expression=q, **kw)
    return st, d


st, d = sel("SELECT resourceId, configuration.versioning WHERE resourceType = 'AWS::S3::Bucket' ORDER BY resourceId")
rows = [json.loads(x) for x in d["Results"]]
check(st == 200 and rows == [{"resourceId": "a-bkt", "configuration": {"versioning": "Enabled"}}, {"resourceId": "b-bkt", "configuration": {"versioning": "Enabled"}}], f"select: {d}")
check(d["QueryInfo"]["SelectFields"][0]["Name"] == "resourceId", "QueryInfo")
st, d = sel("SELECT COUNT(*) WHERE resourceType = 'AWS::EC2::Instance'")
check(json.loads(d["Results"][0]) == {"COUNT(*)": 2}, "count")
st, d = sel("SELECT resourceType, COUNT(*) GROUP BY resourceType ORDER BY resourceType LIMIT 3")
check(len(d["Results"]) == 3 and json.loads(d["Results"][0])["resourceType"] == "AWS::::Account", "group by + limit")
st, d = sel("SELECT resourceId WHERE resourceType = 'AWS::EC2::Instance' AND configuration.metadataOptions.httpTokens = 'optional'")
check([json.loads(x)["resourceId"] for x in d["Results"]] == ["i-1"], "nested AND")
st, d = sel("SELECT resourceId WHERE resourceType IN ('AWS::EC2::VPC', 'AWS::EC2::Subnet') AND NOT resourceId LIKE 'subnet-%'")
check(sorted(json.loads(x)["resourceId"] for x in d["Results"]) == ["vpc-1", "vpc-2"], "IN / NOT LIKE")
st, d = sel("SELECT resourceId WHERE configuration.timeout BETWEEN 10 AND 60")
check([json.loads(x)["resourceId"] for x in d["Results"]] == ["f1"], "BETWEEN on numbers")
st, d = sel("SELECT resourceId WHERE resourceType = 'AWS::EC2::Volume' AND configuration.encrypted = false")
check([json.loads(x)["resourceId"] for x in d["Results"]] == ["vol-a"], "boolean compare")
st, d = sel("SELECT MAX(configuration.timeout), SUM(configuration.memorySize) WHERE resourceType = 'AWS::Lambda::Function'")
check(json.loads(d["Results"][0]) == {"MAX(configuration.timeout)": 30, "SUM(configuration.memorySize)": 256}, "MAX/SUM")
check(sel("SELECT FROM WHERE")[1]["__type"] == "InvalidExpressionException", "syntax error")
check(sel("SELECT resourceId, COUNT(*)")[1]["__type"] == "InvalidExpressionException", "ungrouped field with aggregate")
st, d = sel("SELECT resourceId WHERE resourceType = 'AWS::S3::Bucket'", Limit=1)
check(len(d["Results"]) == 1 and d["NextToken"], "paging of results")
check(call("PutStoredQuery", StoredQuery={"QueryName": "buckets", "Expression": "SELECT resourceId WHERE resourceType = 'AWS::S3::Bucket'"})[0] == 200, "PutStoredQuery")
check(call("GetStoredQuery", QueryName="buckets")[1]["StoredQuery"]["QueryName"] == "buckets", "GetStoredQuery")
check(call("PutStoredQuery", StoredQuery={"QueryName": "bad", "Expression": "SELECT WHERE ="})[1]["__type"] == "InvalidExpressionException", "stored query validated")
check(call("ListStoredQueries")[1]["StoredQueryMetadata"][0]["QueryName"] == "buckets", "ListStoredQueries")
call("DeleteStoredQuery", QueryName="buckets")

# ── aggregators
ORG = None
acc = [{"AccountIds": ["123456789012", "222222222222"], "AllAwsRegions": True}]
check(call("PutConfigurationAggregator", ConfigurationAggregatorName="agg", AccountAggregationSources=acc)[0] == 200, "PutConfigurationAggregator")
check(call("PutConfigurationAggregator", ConfigurationAggregatorName="agg2", AccountAggregationSources=[{"AccountIds": ["bad"], "AllAwsRegions": True}])[1]["__type"] == "InvalidParameterValueException", "account ids validated")
check(call("PutConfigurationAggregator", ConfigurationAggregatorName="orgagg", OrganizationAggregationSource={"RoleArn": "arn:aws:iam::123456789012:role/r", "AllAwsRegions": True})[1]["__type"] == "NoAvailableOrganizationException", "org aggregator needs an organization")
check(call("DescribeConfigurationAggregators")[1]["ConfigurationAggregators"][0]["ConfigurationAggregatorName"] == "agg", "DescribeConfigurationAggregators")
src = call("DescribeConfigurationAggregatorSourcesStatus", ConfigurationAggregatorName="agg")[1]["AggregatedSourceStatusList"]
check({(s["SourceId"], s["LastUpdateStatus"]) for s in src} == {("123456789012", "SUCCEEDED"), ("222222222222", "FAILED")}, "source status: one account holds data")
cr = call("DescribeAggregateComplianceByConfigRules", ConfigurationAggregatorName="agg", Filters={"ConfigRuleName": "r-cloud-trail-log-file-validation-enabled"})[1]["AggregateComplianceByConfigRules"]
check(len(cr) == 1 and cr[0]["AccountId"] == "123456789012" and cr[0]["Compliance"]["ComplianceType"] == NC, "aggregate compliance by rule")
dd = call("GetAggregateComplianceDetailsByConfigRule", ConfigurationAggregatorName="agg", ConfigRuleName="r-cloud-trail-log-file-validation-enabled", AccountId="123456789012", AwsRegion="us-east-1")[1]
check(len(dd["AggregateEvaluationResults"]) == 2, "aggregate details")
check(call("GetAggregateComplianceDetailsByConfigRule", ConfigurationAggregatorName="agg", ConfigRuleName="r-cloud-trail-log-file-validation-enabled", AccountId="222222222222", AwsRegion="us-east-1")[1]["AggregateEvaluationResults"] == [], "other accounts have no data")
sm = call("GetAggregateConfigRuleComplianceSummary", ConfigurationAggregatorName="agg", GroupByKey="ACCOUNT_ID")[1]
check(sm["AggregateComplianceCounts"][0]["GroupName"] == "123456789012" and sm["AggregateComplianceCounts"][0]["ComplianceSummary"]["NonCompliantResourceCount"]["CappedCount"] > 0, "aggregate summary")
gc = call("GetAggregateDiscoveredResourceCounts", ConfigurationAggregatorName="agg", GroupByKey="RESOURCE_TYPE")[1]
check(gc["TotalDiscoveredResources"] > 10 and any(g["GroupName"] == "AWS::EC2::VPC" for g in gc["GroupedResourceCounts"]), "aggregate counts")
la = call("ListAggregateDiscoveredResources", ConfigurationAggregatorName="agg", ResourceType="AWS::S3::Bucket")[1]["ResourceIdentifiers"]
check({x["ResourceId"] for x in la} == {"a-bkt", "b-bkt"} and la[0]["SourceAccountId"] == "123456789012", "ListAggregateDiscoveredResources")
check(call("GetAggregateResourceConfig", ConfigurationAggregatorName="agg", ResourceIdentifier={"SourceAccountId": "123456789012", "SourceRegion": "us-east-1", "ResourceId": "a-bkt", "ResourceType": "AWS::S3::Bucket"})[1]["ConfigurationItem"]["resourceId"] == "a-bkt", "GetAggregateResourceConfig")
bg = call("BatchGetAggregateResourceConfig", ConfigurationAggregatorName="agg", ResourceIdentifiers=[{"SourceAccountId": "222222222222", "SourceRegion": "us-east-1", "ResourceId": "a-bkt", "ResourceType": "AWS::S3::Bucket"}])[1]
check(len(bg["UnprocessedResourceIdentifiers"]) == 1, "other-account resource unprocessed")
st, d = sel("SELECT resourceId WHERE resourceType = 'AWS::S3::Bucket'", agg=True, ConfigurationAggregatorName="agg")
check(len(d["Results"]) == 2, "SelectAggregateResourceConfig")
check(call("SelectAggregateResourceConfig", Expression="SELECT resourceId", ConfigurationAggregatorName="ghost")[1]["__type"] == "NoSuchConfigurationAggregatorException", "unknown aggregator")
check(call("PutAggregationAuthorization", AuthorizedAccountId="222222222222", AuthorizedAwsRegion="us-east-1")[0] == 200 and
      call("DescribeAggregationAuthorizations")[1]["AggregationAuthorizations"][0]["AuthorizedAccountId"] == "222222222222", "aggregation authorization")
call("DeleteAggregationAuthorization", AuthorizedAccountId="222222222222", AuthorizedAwsRegion="us-east-1")
arn = call("DescribeConfigurationAggregators")[1]["ConfigurationAggregators"][0]["ConfigurationAggregatorArn"]
call("TagResource", ResourceArn=arn, Tags=[{"Key": "k", "Value": "v"}])
check(call("ListTagsForResource", ResourceArn=arn)[1]["Tags"] == [{"Key": "k", "Value": "v"}], "aggregator tags")
check(call("DeleteConfigurationAggregator", ConfigurationAggregatorName="agg")[0] == 200, "DeleteConfigurationAggregator")

# ── organization rules / packs
check(call("PutOrganizationConfigRule", OrganizationConfigRuleName="org-s3", OrganizationManagedRuleMetadata={"RuleIdentifier": "S3_BUCKET_VERSIONING_ENABLED"})[1]["__type"] == "NoOrganizationException", "org rule needs an organization")
ORG = {"id": "o-1", "feature_set": "ALL", "master_account_id": "123456789012", "service_access": {}, "accounts": {"123456789012": {"status": "ACTIVE"}, "333333333333": {"status": "ACTIVE"}}}
check(call("PutOrganizationConfigRule", OrganizationConfigRuleName="org-s3", OrganizationManagedRuleMetadata={"RuleIdentifier": "S3_BUCKET_VERSIONING_ENABLED"})[1]["__type"] == "OrganizationAccessDeniedException", "trusted access required")
ORG["service_access"]["config-multiaccountsetup.amazonaws.com"] = 1
st, d = call("PutOrganizationConfigRule", OrganizationConfigRuleName="org-s3", OrganizationManagedRuleMetadata={"RuleIdentifier": "S3_BUCKET_VERSIONING_ENABLED", "Description": "d"}, ExcludedAccounts=[])
check(st == 200 and d["OrganizationConfigRuleArn"].startswith("arn:aws:config:"), f"PutOrganizationConfigRule {d}")
check(call("DescribeOrganizationConfigRules")[1]["OrganizationConfigRules"][0]["OrganizationConfigRuleName"] == "org-s3", "DescribeOrganizationConfigRules")
check(call("DescribeOrganizationConfigRuleStatuses")[1]["OrganizationConfigRuleStatuses"][0]["OrganizationRuleStatus"] == "CREATE_SUCCESSFUL", "org rule status")
ds = call("GetOrganizationConfigRuleDetailedStatus", OrganizationConfigRuleName="org-s3")[1]["OrganizationConfigRuleDetailedStatus"]
check({x["AccountId"] for x in ds} == {"123456789012", "333333333333"}, "detailed status per member account")
mine = [r["ConfigRuleName"] for r in call("DescribeConfigRules")[1]["ConfigRules"] if r["ConfigRuleName"].startswith("OrgConfigRule-org-s3-")]
check(len(mine) == 1, "member rule deployed in this account")
check(call("DeleteConfigRule", ConfigRuleName=mine[0])[1]["__type"] == "ResourceInUseException", "org-owned rule is protected")
tb = packs.template_body("Vyomi-CIS-AWS-Foundations-Subset")
st, d = call("PutOrganizationConformancePack", OrganizationConformancePackName="org-cis", TemplateBody=tb, ConformancePackInputParameters=[{"ParameterName": "MaxAccessKeyAge", "ParameterValue": "30"}])
check(st == 200, f"PutOrganizationConformancePack {d}")
check(call("DescribeOrganizationConformancePackStatuses")[1]["OrganizationConformancePackStatuses"][0]["Status"] == "CREATE_SUCCESSFUL", "org pack status")
check(any(p["ConformancePackName"].startswith("OrgConformsPack-org-cis-") for p in call("DescribeConformancePacks")[1]["ConformancePackDetails"]), "member pack visible")
check(len(call("GetOrganizationConformancePackDetailedStatus", OrganizationConformancePackName="org-cis")[1]["OrganizationConformancePackDetailedStatuses"]) == 2, "org pack detailed status")
check(call("DeleteOrganizationConformancePack", OrganizationConformancePackName="org-cis")[0] == 200 and not any(p["ConformancePackName"].startswith("OrgConformsPack") for p in call("DescribeConformancePacks")[1]["ConformancePackDetails"]), "org pack delete removes member pack")
check(call("DeleteOrganizationConfigRule", OrganizationConfigRuleName="org-s3")[0] == 200 and not [r for r in call("DescribeConfigRules")[1]["ConfigRules"] if r["ConfigRuleName"].startswith("OrgConfigRule-")], "org rule delete removes member rule")
ORG["feature_set"] = "CONSOLIDATED_BILLING"
check(call("PutOrganizationConfigRule", OrganizationConfigRuleName="x", OrganizationManagedRuleMetadata={"RuleIdentifier": "S3_BUCKET_VERSIONING_ENABLED"})[1]["__type"] == "OrganizationAllFeaturesNotEnabledException", "all features required")
ORG["feature_set"] = "ALL"
check(call("PutConfigurationAggregator", ConfigurationAggregatorName="orgagg", OrganizationAggregationSource={"RoleArn": "arn:aws:iam::123456789012:role/r", "AllAwsRegions": True})[0] == 200, "org aggregator with an organization")
ss = call("DescribeConfigurationAggregatorSourcesStatus", ConfigurationAggregatorName="orgagg")[1]["AggregatedSourceStatusList"]
check({s["SourceId"] for s in ss} == {"123456789012", "333333333333"}, "org aggregator covers member accounts")

# ── remediation
call("PutConfigRule", ConfigRule={"ConfigRuleName": "ver", "Source": {"Owner": "AWS", "SourceIdentifier": "S3_BUCKET_VERSIONING_ENABLED"}})
s3.buckets["a-bkt"]["versioning"] = "Disabled"
rc = {"ConfigRuleName": "ver", "TargetType": "SSM_DOCUMENT", "TargetId": "AWS-ConfigureS3BucketVersioning", "Parameters": {"BucketName": {"ResourceValue": {"Value": "RESOURCE_ID"}}, "VersioningState": {"StaticValue": {"Values": ["Enabled"]}}}}
check(call("PutRemediationConfigurations", RemediationConfigurations=[{**rc, "TargetType": "LAMBDA"}])[1]["FailedBatches"], "TargetType validated")
check(call("PutRemediationConfigurations", RemediationConfigurations=[{**rc, "ConfigRuleName": "ghost"}])[1]["FailedBatches"], "unknown rule fails the batch item")
check(call("PutRemediationConfigurations", RemediationConfigurations=[rc])[1]["FailedBatches"] == [], "PutRemediationConfigurations")
check(call("DescribeRemediationConfigurations", ConfigRuleNames=["ver"])[1]["RemediationConfigurations"][0]["TargetId"] == "AWS-ConfigureS3BucketVersioning", "DescribeRemediationConfigurations")
check(call("StartRemediationExecution", ConfigRuleName="ver", ResourceKeys=[{"resourceType": "AWS::S3::Bucket", "resourceId": "ghost"}])[1]["FailedItems"], "only NON_COMPLIANT resources are remediated")
call("PutRemediationExceptions", ConfigRuleName="ver", ResourceKeys=[{"ResourceType": "AWS::S3::Bucket", "ResourceId": "a-bkt"}], Message="legacy")
check(call("StartRemediationExecution", ConfigRuleName="ver", ResourceKeys=[{"resourceType": "AWS::S3::Bucket", "resourceId": "a-bkt"}])[1]["FailedItems"], "exception blocks remediation")
check(call("DescribeRemediationExceptions", ConfigRuleName="ver")[1]["RemediationExceptions"][0]["Message"] == "legacy", "DescribeRemediationExceptions")
call("DeleteRemediationExceptions", ConfigRuleName="ver", ResourceKeys=[{"ResourceType": "AWS::S3::Bucket", "ResourceId": "a-bkt"}])
check(call("StartRemediationExecution", ConfigRuleName="ver", ResourceKeys=[{"resourceType": "AWS::S3::Bucket", "resourceId": "a-bkt"}])[1]["FailedItems"] == [], "StartRemediationExecution")
check(s3.buckets["a-bkt"]["versioning"] == "Enabled", "the document really changed the bucket")
ex = call("DescribeRemediationExecutionStatus", ConfigRuleName="ver")[1]["RemediationExecutionStatuses"]
check(ex[0]["State"] == "SUCCEEDED" and ex[0]["StepDetails"][0]["Name"] == "AWS-ConfigureS3BucketVersioning", "execution status")
check(verdicts("S3_BUCKET_VERSIONING_ENABLED", None, "ver")["a-bkt"] == C, "compliant after remediation")
call("PutRemediationConfigurations", RemediationConfigurations=[{**rc, "ConfigRuleName": "ver", "TargetId": "No-Such-Doc"}])
s3.buckets["a-bkt"]["versioning"] = "Disabled"
call("StartRemediationExecution", ConfigRuleName="ver", ResourceKeys=[{"resourceType": "AWS::S3::Bucket", "resourceId": "a-bkt"}])
ex = call("DescribeRemediationExecutionStatus", ConfigRuleName="ver")[1]["RemediationExecutionStatuses"]
check(ex[0]["State"] == "FAILED" and ex[0]["StepDetails"][0]["ErrorMessage"], "unknown document fails with a message")
# SG remediation
call("PutConfigRule", ConfigRule={"ConfigRuleName": "ssh", "Source": {"Owner": "AWS", "SourceIdentifier": "INCOMING_SSH_DISABLED"}})
call("PutRemediationConfigurations", RemediationConfigurations=[{"ConfigRuleName": "ssh", "TargetType": "SSM_DOCUMENT", "TargetId": "AWS-DisablePublicAccessForSecurityGroup", "Parameters": {"GroupId": {"ResourceValue": {"Value": "RESOURCE_ID"}}}}])
call("StartRemediationExecution", ConfigRuleName="ssh", ResourceKeys=[{"resourceType": "AWS::EC2::SecurityGroup", "resourceId": "sg-web"}])
check(not any("0.0.0.0/0" in r.get("cidrs", []) and r["from_port"] == 22 for r in vpc["sgs"]["sg-web"]["ingress"]), "SG remediation removed world-open SSH")
check(any(r["from_port"] == 443 for r in vpc["sgs"]["sg-web"]["ingress"]), "other rules kept")
# automatic remediation
call("PutConfigRule", ConfigRule={"ConfigRuleName": "enc-auto", "Source": {"Owner": "AWS", "SourceIdentifier": "S3_BUCKET_SERVER_SIDE_ENCRYPTION_ENABLED"}})
call("PutRemediationConfigurations", RemediationConfigurations=[{"ConfigRuleName": "enc-auto", "TargetType": "SSM_DOCUMENT", "TargetId": "AWS-EnableS3BucketEncryption", "Automatic": True,
                                                                    "MaximumAutomaticAttempts": 2, "RetryAttemptSeconds": 60,
                                                                    "Parameters": {"BucketName": {"ResourceValue": {"Value": "RESOURCE_ID"}}, "SSEAlgorithm": {"StaticValue": {"Values": ["AES256"]}}}}])
call("DescribeComplianceByConfigRule")                     # observing the evaluation triggers the automatic remediation
check("AES256" in (s3.buckets["b-bkt"]["cfg"].get("encryption") or ""), "automatic remediation ran when the resource turned NON_COMPLIANT")

# ── EventBridge events
EVENTS.clear()
s3.buckets["a-bkt"]["versioning"] = "Enabled"
call("DescribeComplianceByConfigRule")
s3.buckets["a-bkt"]["versioning"] = "Suspended"
call("DescribeComplianceByConfigRule")
ev = [e for e in EVENTS if e[0] == "Config Rules Compliance Change" and e[2]["configRuleName"] == "ver" and e[2]["resourceId"] == "a-bkt"]
check(ev and ev[-1][2]["newEvaluationResult"]["complianceType"] == NC and ev[-1][2]["oldEvaluationResult"]["complianceType"] == C, "compliance-change event with old and new result")
check(ev[-1][2]["messageType"] == "ComplianceChangeNotification" and ev[-1][2]["awsAccountId"] == "123456789012", "event shape")
check(any(e[0] == "Config Configuration Item Change" and e[2]["configurationItemDiff"]["changeType"] == "UPDATE" for e in EVENTS), "configuration-item change event")

# ── template Parameters + intrinsics
yaml_t = """AWSTemplateFormatVersion: '2010-09-09'
Parameters:
  Prefix:
    Type: String
    Default: demo
  MaxAge:
    Type: Number
    Default: 45
  Env:
    Type: String
    AllowedValues: [dev, prod]
    Default: dev
Conditions:
  IsProd: !Equals [!Ref Env, prod]
Resources:
  Keys:
    Type: AWS::Config::ConfigRule
    Properties:
      ConfigRuleName: !Join ['-', [!Ref Prefix, keys]]
      Description: !Sub 'rotate within ${MaxAge} days in ${AWS::Region}'
      InputParameters:
        maxAccessKeyAge: !Ref MaxAge
      Source:
        Owner: AWS
        SourceIdentifier: ACCESS_KEYS_ROTATED
  ProdOnly:
    Type: AWS::Config::ConfigRule
    Condition: IsProd
    Properties:
      ConfigRuleName: prod-only
      Source:
        Owner: AWS
        SourceIdentifier: SECURITYHUB_ENABLED
"""
st, d = call("PutConformancePack", ConformancePackName="yp", TemplateBody=yaml_t, ConformancePackInputParameters=[{"ParameterName": "MaxAge", "ParameterValue": "30"}, {"ParameterName": "Prefix", "ParameterValue": "acme"}])
check(st == 200, f"YAML pack with intrinsics: {d}")
rl = {r["ConfigRuleName"]: r for r in call("DescribeConfigRules")[1]["ConfigRules"] if "-conformance-pack-" in r["ConfigRuleName"] and r.get("ConfigRuleName", "").startswith("acme")}
kr = next(iter(rl.values()))
check(len(rl) == 1 and kr["Description"] == "rotate within 30 days in us-east-1" and json.loads(kr["InputParameters"]) == {"maxAccessKeyAge": "30"}, f"Ref/Sub/Join resolved, condition dropped the prod rule: {kr}")
check(call("DescribeConformancePacks", ConformancePackNames=["yp"])[1]["ConformancePackDetails"][0]["ConformancePackInputParameters"][0]["ParameterName"] == "MaxAge", "input parameters echoed")
st, d = call("PutConformancePack", ConformancePackName="yp", TemplateBody=yaml_t, ConformancePackInputParameters=[{"ParameterName": "Env", "ParameterValue": "prod"}])
check(st == 200 and any(r["ConfigRuleName"].startswith("prod-only") for r in call("DescribeConfigRules")[1]["ConfigRules"]), "update with Env=prod adds the conditional rule")
check(call("PutConformancePack", ConformancePackName="yp", TemplateBody=yaml_t, ConformancePackInputParameters=[{"ParameterName": "Env", "ParameterValue": "stage"}])[1]["__type"] == "ConformancePackTemplateValidationException", "AllowedValues enforced")
check(call("PutConformancePack", ConformancePackName="yp", TemplateBody=yaml_t, ConformancePackInputParameters=[{"ParameterName": "Nope", "ParameterValue": "1"}])[1]["__type"] == "ConformancePackTemplateValidationException", "undeclared parameter rejected")
check(call("PutConformancePack", ConformancePackName="yp2", TemplateBody=yaml_t.replace("Default: 45", "") )[1]["__type"] == "ConformancePackTemplateValidationException", "parameter without default or value rejected")
bad = yaml_t.replace("!Ref Prefix", "!GetAtt Keys.Arn")
check(call("PutConformancePack", ConformancePackName="yp3", TemplateBody=bad)[1]["__type"] == "ConformancePackTemplateValidationException", "GetAtt rejected")
call("DeleteConformancePack", ConformancePackName="yp")
# block-style tags + Sub with a map
blk = """Parameters:
  N:
    Type: String
    Default: z
Resources:
  R:
    Type: AWS::Config::ConfigRule
    Properties:
      ConfigRuleName:
        Fn::Join:
          - '-'
          - - a
            - !Ref N
      Description: !Sub
        - 'hello ${X}'
        - X: !Select [1, [p, q]]
      Source:
        Owner: AWS
        SourceIdentifier: SECURITYHUB_ENABLED
"""
doc = cfg.parse_template(blk)
res = packs.resolve_template(doc, [])["Resources"]["R"]["Properties"]
check(res["ConfigRuleName"] == "a-z" and res["Description"] == "hello q", f"block-style Join + Sub map + Select: {res}")

# ── built-in packs
names = {t["Name"] for t in call("VyomiListConformancePackTemplates")[1]["Templates"]}
check({"Vyomi-CIS-AWS-Foundations-Subset", "Vyomi-PCI-DSS-Subset", "Vyomi-NIST-800-53-Subset", "Vyomi-Security-Baseline-Parameterized"} <= names, "new built-in packs listed")
for nm in sorted(packs.PACK_TEMPLATES):
    idents = {r["Properties"]["Source"]["SourceIdentifier"] for r in packs.PACK_TEMPLATES[nm]["Resources"].values()}
    check(idents <= set(cfg.MANAGED_RULES), f"every rule of {nm} has an evaluator: {idents - set(cfg.MANAGED_RULES)}")
    if nm.startswith("Vyomi-"):
        check("Vyomi-written subset" in packs.PACK_TEMPLATES[nm]["description"], f"{nm} is labelled as a Vyomi subset")
    body = call("VyomiGetConformancePackTemplate", Name=nm)[1]["TemplateBody"]
    st, d = call("PutConformancePack", ConformancePackName="bi-" + nm[:40].replace("_", "-"), TemplateBody=body)
    check(st == 200, f"built-in {nm} deploys: {d}")
    call("DeleteConformancePack", ConformancePackName="bi-" + nm[:40].replace("_", "-"))
tpl = next(t for t in call("VyomiListConformancePackTemplates")[1]["Templates"] if t["Name"] == "Vyomi-Security-Baseline-Parameterized")
check({p["Name"] for p in tpl["Parameters"]} == {"NamePrefix", "EnvType", "ApprovedTypes"}, "template parameters discoverable")
call("PutConformancePack", ConformancePackName="base", TemplateBody=call("VyomiGetConformancePackTemplate", Name="Vyomi-Security-Baseline-Parameterized")[1]["TemplateBody"],
     ConformancePackInputParameters=[{"ParameterName": "EnvType", "ParameterValue": "prod"}, {"ParameterName": "ApprovedTypes", "ParameterValue": "t3.micro"}])
bn = [r for r in call("DescribeConfigRules")[1]["ConfigRules"] if r["ConfigRuleName"].startswith("vyomi-")]
check(any("rds-deletion-protection" in r["ConfigRuleName"] for r in bn) and any(json.loads(r.get("InputParameters", "{}")).get("backupRetentionMinimum") == "7" for r in bn), "Fn::If / condition driven by EnvType=prod")

print(f"AWS Config wave 2: {n} checks ALL GREEN")
