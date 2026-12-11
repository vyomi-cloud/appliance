# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""AWS Config conformance-pack templates, wave 2 (substrate-free, stdlib only, Pyodide-safe).

Two things live here:

  * `resolve_template(doc, input_params, ...)`: the CloudFormation subset conformance-pack templates use. `Parameters` (Type String /
    Number / CommaDelimitedList / List<..>, Default, AllowedValues, AllowedPattern, Min/MaxLength, Min/MaxValue), `Conditions`
    (Fn::Equals / Not / And / Or / Condition), resource `Condition`, and the intrinsic functions Ref, Fn::Sub (string and
    [string, map]), Fn::Join, Fn::Select, Fn::Split, Fn::If, Fn::FindInMap, plus the pseudo parameters AWS::AccountId, AWS::Region,
    AWS::Partition, AWS::StackName, AWS::NoValue. Fn::GetAtt / Fn::ImportValue / Fn::Transform are rejected (no stack to read from).
  * `PACK_TEMPLATES`: the built-in templates the console and the Vyomi-only VyomiGetConformancePackTemplate serve. Every one is a
    Vyomi-written SUBSET (rules the engine evaluates), named after the framework it follows in spirit; none is the official or
    certified AWS sample pack, and a control mapping in a description is approximate.
"""
from __future__ import annotations

import json
import re

PSEUDO = {"AWS::AccountId": "123456789012", "AWS::Region": "us-east-1", "AWS::Partition": "aws", "AWS::URLSuffix": "amazonaws.com"}


class TemplateError(ValueError):
    pass


# ───────────────────────────── YAML flow style + short-form tags ─────────────────────────────
_TAGS = {"Ref": "Ref", "Sub": "Fn::Sub", "Join": "Fn::Join", "Select": "Fn::Select", "Split": "Fn::Split", "If": "Fn::If",
         "Equals": "Fn::Equals", "Not": "Fn::Not", "And": "Fn::And", "Or": "Fn::Or", "FindInMap": "Fn::FindInMap", "GetAtt": "Fn::GetAtt",
         "Condition": "Condition", "ImportValue": "Fn::ImportValue", "Base64": "Fn::Base64", "Transform": "Fn::Transform"}


def tag_wrap(tag: str, value):
    """`!Ref x` / `!Sub "..."` / `!GetAtt a.b` -> the long-form mapping."""
    name = _TAGS.get(tag)
    if name is None:
        return value
    if name == "Fn::GetAtt" and isinstance(value, str):
        value = value.split(".", 1)
    return {name: value}


def flow(text: str, scalar):
    """Parse a YAML flow sequence/mapping (nested, quoted, with !Tags). `scalar(str)` converts a bare scalar."""
    s = text.strip()
    pos = [0]

    def ws():
        while pos[0] < len(s) and s[pos[0]] in " \n":
            pos[0] += 1

    def quoted(q):
        pos[0] += 1
        out = []
        while pos[0] < len(s) and s[pos[0]] != q:
            if s[pos[0]] == "\\" and q == '"' and pos[0] + 1 < len(s):
                pos[0] += 1
            out.append(s[pos[0]])
            pos[0] += 1
        pos[0] += 1
        return "".join(out)

    def value(stops):
        ws()
        if pos[0] >= len(s):
            return None
        c = s[pos[0]]
        if c == "!":
            m = re.match(r"!(\w+(?::\w+)?)\s*", s[pos[0]:])
            pos[0] += m.end()
            return tag_wrap(m.group(1), value(stops))
        if c == "[":
            pos[0] += 1
            out = []
            ws()
            while pos[0] < len(s) and s[pos[0]] != "]":
                out.append(value(",]"))
                ws()
                if pos[0] < len(s) and s[pos[0]] == ",":
                    pos[0] += 1
                ws()
            pos[0] += 1
            return out
        if c == "{":
            pos[0] += 1
            d = {}
            ws()
            while pos[0] < len(s) and s[pos[0]] != "}":
                k = value(":}")
                ws()
                if pos[0] < len(s) and s[pos[0]] == ":":
                    pos[0] += 1
                v = value(",}")
                d[str(k)] = v
                ws()
                if pos[0] < len(s) and s[pos[0]] == ",":
                    pos[0] += 1
                ws()
            pos[0] += 1
            return d
        if c in "\"'":
            return quoted(c)
        start = pos[0]
        while pos[0] < len(s) and s[pos[0]] not in stops:
            pos[0] += 1
        return scalar(s[start:pos[0]].strip())

    return value("")


# ───────────────────────────── resolver ─────────────────────────────
def _to_s(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, list):
        return ",".join(_to_s(x) for x in v)
    return "" if v is None else str(v)


def _param_values(doc, supplied, stack_name):
    decl = doc.get("Parameters") or {}
    if not isinstance(decl, dict):
        raise TemplateError("Parameters must be a mapping.")
    sup = {}
    for item in supplied or []:
        n = item.get("ParameterName")
        if n not in decl:
            raise TemplateError(f"Parameter '{n}' is not declared in the template.")
        sup[n] = item.get("ParameterValue", "")
    out = {}
    for name, d in decl.items():
        d = d or {}
        typ = str(d.get("Type", "String"))
        if name in sup:
            raw = sup[name]
        elif "Default" in d:
            raw = d["Default"]
        else:
            raise TemplateError(f"Parameter '{name}' has no value and no Default.")
        if typ == "Number":
            try:
                v = float(raw) if "." in str(raw) else int(str(raw))
            except ValueError:
                raise TemplateError(f"Parameter '{name}' must be a number.")
            if "MinValue" in d and v < float(d["MinValue"]) or "MaxValue" in d and v > float(d["MaxValue"]):
                raise TemplateError(f"Parameter '{name}' is outside MinValue/MaxValue.")
            out[name] = str(raw)
        elif typ == "CommaDelimitedList" or typ.startswith("List<"):
            out[name] = [x.strip() for x in str(raw).split(",")] if not isinstance(raw, list) else list(raw)
        else:
            sv = _to_s(raw)
            if "MinLength" in d and len(sv) < int(d["MinLength"]) or "MaxLength" in d and len(sv) > int(d["MaxLength"]):
                raise TemplateError(f"Parameter '{name}' violates MinLength/MaxLength.")
            if d.get("AllowedPattern") and not re.fullmatch(str(d["AllowedPattern"]), sv):
                raise TemplateError(f"Parameter '{name}' does not match AllowedPattern.")
            out[name] = sv
        if d.get("AllowedValues") and _to_s(out[name]) not in [_to_s(x) for x in d["AllowedValues"]]:
            raise TemplateError(f"Parameter '{name}' must be one of: {', '.join(_to_s(x) for x in d['AllowedValues'])}.")
    return out


class _Env:
    def __init__(self, doc, params, stack):
        self.doc, self.params, self.stack = doc, params, stack
        self.cond_cache: dict = {}
        self.depth = 0

    def ref(self, name, local=None):
        if local and name in local:
            return local[name]
        if name in self.params:
            return self.params[name]
        if name == "AWS::StackName":
            return self.stack
        if name in PSEUDO:
            return PSEUDO[name]
        if name in (self.doc.get("Resources") or {}):
            return name
        raise TemplateError(f"Unresolved Ref '{name}'.")

    def cond(self, name):
        if name not in self.cond_cache:
            c = (self.doc.get("Conditions") or {}).get(name)
            if c is None:
                raise TemplateError(f"Condition '{name}' is not declared.")
            self.cond_cache[name] = False      # guard against cycles
            self.cond_cache[name] = bool(self.value(c))
        return self.cond_cache[name]

    def value(self, v, local=None):
        self.depth += 1
        if self.depth > 60:
            raise TemplateError("The template nests intrinsic functions too deeply.")
        try:
            return self._value(v, local)
        finally:
            self.depth -= 1

    def _value(self, v, local):
        if isinstance(v, list):
            return [self.value(x, local) for x in v]
        if not isinstance(v, dict):
            return v
        if len(v) == 1:
            k, a = next(iter(v.items()))
            if k == "Ref":
                return self.ref(a, local)
            if k == "Condition":
                return self.cond(a)
            if k == "Fn::Sub":
                text, mp = (a, {}) if isinstance(a, str) else (a[0], {x: self.value(y, local) for x, y in (a[1] or {}).items()})
                loc = dict(local or {}, **mp)

                def sub(m):
                    n = m.group(1)
                    if n.startswith("!"):
                        return "${" + n[1:] + "}"
                    if "." in n and n.split(".", 1)[0] in (self.doc.get("Resources") or {}):
                        raise TemplateError("Fn::GetAtt in Fn::Sub is not supported.")
                    return _to_s(self.ref(n, loc))
                return re.sub(r"\$\{([^}]+)\}", sub, str(text))
            if k == "Fn::Join":
                if not (isinstance(a, list) and len(a) == 2):
                    raise TemplateError("Fn::Join takes [delimiter, list].")
                items = self.value(a[1], local)
                if not isinstance(items, list):
                    raise TemplateError("Fn::Join needs a list.")
                return str(a[0]).join(_to_s(x) for x in items)
            if k == "Fn::Select":
                idx, items = self.value(a[0], local), self.value(a[1], local)
                try:
                    return items[int(idx)]
                except Exception:
                    raise TemplateError("Fn::Select index out of range.")
            if k == "Fn::Split":
                return str(self.value(a[1], local)).split(str(a[0]))
            if k == "Fn::If":
                return self.value(a[1] if self.cond(a[0]) else a[2], local)
            if k == "Fn::Equals":
                return _to_s(self.value(a[0], local)) == _to_s(self.value(a[1], local))
            if k == "Fn::Not":
                return not self.value(a[0], local)
            if k == "Fn::And":
                return all(self.value(x, local) for x in a)
            if k == "Fn::Or":
                return any(self.value(x, local) for x in a)
            if k == "Fn::FindInMap":
                mp = (self.doc.get("Mappings") or {})
                try:
                    return mp[self.value(a[0], local)][_to_s(self.value(a[1], local))][_to_s(self.value(a[2], local))]
                except Exception:
                    raise TemplateError("Fn::FindInMap lookup failed.")
            if k in ("Fn::GetAtt", "Fn::ImportValue", "Fn::Transform", "Fn::Base64"):
                raise TemplateError(f"{k} is not supported in a conformance pack template.")
        return {kk: self.value(vv, local) for kk, vv in v.items()}


def resolve_template(doc: dict, supplied=None, stack_name="conformance-pack") -> dict:
    """Return a copy of `doc` with Parameters bound, Conditions applied (resources whose Condition is false are dropped) and every
    intrinsic function resolved. Raises TemplateError."""
    params = _param_values(doc, supplied, stack_name)
    env = _Env(doc, params, stack_name)
    res = {}
    for lid, r in (doc.get("Resources") or {}).items():
        if isinstance(r, dict) and r.get("Condition") is not None and not env.cond(r["Condition"]):
            continue
        res[lid] = env.value({k: v for k, v in r.items() if k != "Condition"}) if isinstance(r, dict) else r
    return {"Resources": res, "Parameters": params}


def declared_parameters(doc: dict) -> list:
    out = []
    for n, d in (doc.get("Parameters") or {}).items():
        d = d or {}
        out.append({"Name": n, "Type": d.get("Type", "String"), "Default": d.get("Default"), "AllowedValues": d.get("AllowedValues"),
                    "Description": d.get("Description", "")})
    return out


# ───────────────────────────── built-in templates ─────────────────────────────
def _rule(name, ident, desc, params=None, rtypes=None):
    props = {"ConfigRuleName": name, "Description": desc, "Source": {"Owner": "AWS", "SourceIdentifier": ident}}
    if params:
        props["InputParameters"] = params
    if rtypes:
        props["Scope"] = {"ComplianceResourceTypes": rtypes}
    return {"Type": "AWS::Config::ConfigRule", "Properties": props}


def _pack(desc, rules, parameters=None, conditions=None):
    t = {"description": desc, "Resources": rules}
    if parameters:
        t["Parameters"] = parameters
    if conditions:
        t["Conditions"] = conditions
    return t


_LABEL = " Vyomi-written subset (rules this engine evaluates); not the official or certified pack, control mapping approximate."

PACK_TEMPLATES = {
    "Operational-Best-Practices-for-Amazon-S3": _pack(
        "Vyomi subset modelled on the AWS 'Operational Best Practices for Amazon S3' sample pack (S3 rules the engine evaluates).", {
            "S3BucketPublicReadProhibited": _rule("s3-bucket-public-read-prohibited", "S3_BUCKET_PUBLIC_READ_PROHIBITED", "Checks that buckets do not allow public read access."),
            "S3BucketPublicWriteProhibited": _rule("s3-bucket-public-write-prohibited", "S3_BUCKET_PUBLIC_WRITE_PROHIBITED", "Checks that buckets do not allow public write access."),
            "S3BucketLevelPublicAccessProhibited": _rule("s3-bucket-level-public-access-prohibited", "S3_BUCKET_LEVEL_PUBLIC_ACCESS_PROHIBITED", "Checks that Block Public Access is on for each bucket."),
            "S3BucketServerSideEncryptionEnabled": _rule("s3-bucket-server-side-encryption-enabled", "S3_BUCKET_SERVER_SIDE_ENCRYPTION_ENABLED", "Checks that buckets have default encryption."),
            "S3BucketVersioningEnabled": _rule("s3-bucket-versioning-enabled", "S3_BUCKET_VERSIONING_ENABLED", "Checks that buckets have versioning enabled."),
            "S3BucketSslRequestsOnly": _rule("s3-bucket-ssl-requests-only", "S3_BUCKET_SSL_REQUESTS_ONLY", "Checks that bucket policies deny requests that do not use TLS."),
            "S3BucketLoggingEnabled": _rule("s3-bucket-logging-enabled", "S3_BUCKET_LOGGING_ENABLED", "Checks that server access logging is enabled."),
        }),
    "CIS-Style-Foundations": _pack(
        "Vyomi subset in the spirit of the CIS AWS Foundations benchmark (rules the engine evaluates; not the certified CIS pack).", {
            "IamRootAccessKeyCheck": _rule("iam-root-access-key-check", "IAM_ROOT_ACCESS_KEY_CHECK", "No active root access key (CIS 1.4)."),
            "IamUserMfaEnabled": _rule("iam-user-mfa-enabled", "IAM_USER_MFA_ENABLED", "Console users have MFA (CIS 1.10)."),
            "CloudTrailEnabled": _rule("cloudtrail-enabled", "CLOUD_TRAIL_ENABLED", "A trail is enabled (CIS 3.1)."),
            "RestrictedSsh": _rule("restricted-ssh", "INCOMING_SSH_DISABLED", "Security groups do not allow SSH from 0.0.0.0/0 (CIS 5.2)."),
            "RestrictedCommonPorts": _rule("restricted-common-ports", "RESTRICTED_INCOMING_TRAFFIC", "Common admin ports are not open to the world (CIS 5.2).", {"blockedPort1": "3389", "blockedPort2": "3306"}),
            "EncryptedVolumes": _rule("encrypted-volumes", "ENCRYPTED_VOLUMES", "EBS volumes are encrypted."),
            "RdsStorageEncrypted": _rule("rds-storage-encrypted", "RDS_STORAGE_ENCRYPTED", "RDS storage is encrypted."),
            "KmsCmkNotScheduledForDeletion": _rule("kms-cmk-not-scheduled-for-deletion", "KMS_CMK_NOT_SCHEDULED_FOR_DELETION", "CMKs are not pending deletion."),
            "CmkRotation": _rule("cmk-backing-key-rotation-enabled", "CMK_BACKING_KEY_ROTATION_ENABLED", "CMK rotation is enabled (CIS 3.8)."),
        }),
    "Vyomi-CIS-AWS-Foundations-Subset": _pack(
        "Parameterized subset following the CIS AWS Foundations benchmark sections (IAM, storage, logging, networking)." + _LABEL, {
            "IamPasswordPolicy": _rule("iam-password-policy", "IAM_PASSWORD_POLICY", {"Fn::Sub": "Account password policy: length >= ${MinPasswordLength}, reuse prevention ${PasswordReuse}, max age ${MaxPasswordAge} days (CIS 1.8-1.9)."},
                                       {"MinimumPasswordLength": {"Ref": "MinPasswordLength"}, "PasswordReusePrevention": {"Ref": "PasswordReuse"}, "MaxPasswordAge": {"Ref": "MaxPasswordAge"}}),
            "AccessKeysRotated": _rule("access-keys-rotated", "ACCESS_KEYS_ROTATED", {"Fn::Sub": "Access keys are rotated every ${MaxAccessKeyAge} days (CIS 1.14)."}, {"maxAccessKeyAge": {"Ref": "MaxAccessKeyAge"}}),
            "UnusedCredentials": _rule("iam-user-unused-credentials-check", "IAM_USER_UNUSED_CREDENTIALS_CHECK", "Credentials unused for 45 days are flagged (CIS 1.12).", {"maxCredentialUsageAge": "45"}),
            "IamRootAccessKeyCheck": _rule("iam-root-access-key-check", "IAM_ROOT_ACCESS_KEY_CHECK", "No root access key (CIS 1.4)."),
            "MfaConsole": _rule("mfa-enabled-for-iam-console-access", "MFA_ENABLED_FOR_IAM_CONSOLE_ACCESS", "Console users have MFA (CIS 1.10)."),
            "IamUserNoPolicies": _rule("iam-user-no-policies-check", "IAM_USER_NO_POLICIES_CHECK", "Permissions come from groups or roles (CIS 1.15)."),
            "S3Ssl": _rule("s3-bucket-ssl-requests-only", "S3_BUCKET_SSL_REQUESTS_ONLY", "S3 requires TLS (CIS 2.1.2)."),
            "S3Encryption": _rule("s3-bucket-server-side-encryption-enabled", "S3_BUCKET_SERVER_SIDE_ENCRYPTION_ENABLED", "S3 default encryption (CIS 2.1.1)."),
            "EbsEncryptionDefault": _rule("ec2-ebs-encryption-by-default", "EC2_EBS_ENCRYPTION_BY_DEFAULT", "EBS encryption by default (CIS 2.2.1)."),
            "RdsEncrypted": _rule("rds-storage-encrypted", "RDS_STORAGE_ENCRYPTED", "RDS encryption at rest (CIS 2.3.1)."),
            "MultiRegionTrail": _rule("multi-region-cloudtrail-enabled", "MULTI_REGION_CLOUD_TRAIL_ENABLED", "A multi-Region trail is logging (CIS 3.1)."),
            "TrailValidation": _rule("cloud-trail-log-file-validation-enabled", "CLOUD_TRAIL_LOG_FILE_VALIDATION_ENABLED", "Trail log validation (CIS 3.2)."),
            "TrailEncrypted": _rule("cloud-trail-encryption-enabled", "CLOUD_TRAIL_ENCRYPTION_ENABLED", "Trail logs encrypted with KMS (CIS 3.7)."),
            "CmkRotation": _rule("cmk-backing-key-rotation-enabled", "CMK_BACKING_KEY_ROTATION_ENABLED", "CMK rotation (CIS 3.8)."),
            "VpcFlowLogs": _rule("vpc-flow-logs-enabled", "VPC_FLOW_LOGS_ENABLED", "VPC flow logs (CIS 3.9)."),
            "RestrictedSsh": _rule("restricted-ssh", "INCOMING_SSH_DISABLED", "No world-open SSH (CIS 5.2)."),
            "DefaultSgClosed": _rule("vpc-default-security-group-closed", "VPC_DEFAULT_SECURITY_GROUP_CLOSED", "Default security groups are closed (CIS 5.3)."),
        },
        parameters={"MinPasswordLength": {"Type": "Number", "Default": 14, "MinValue": 6, "MaxValue": 128, "Description": "Minimum password length"},
                    "PasswordReuse": {"Type": "Number", "Default": 24, "MinValue": 1, "MaxValue": 24},
                    "MaxPasswordAge": {"Type": "Number", "Default": 90, "MinValue": 1, "MaxValue": 1095},
                    "MaxAccessKeyAge": {"Type": "Number", "Default": 90, "MinValue": 1, "MaxValue": 3650}}),
    "Vyomi-PCI-DSS-Subset": _pack(
        "Subset organised by PCI DSS requirement areas (network controls, data protection, access, logging)." + _LABEL, {
            "Req1RestrictedSsh": _rule("pci-restricted-ssh", "INCOMING_SSH_DISABLED", "Req 1: no world-open SSH."),
            "Req1RestrictedPorts": _rule("pci-restricted-common-ports", "RESTRICTED_INCOMING_TRAFFIC", "Req 1: no world-open database/admin ports.", {"blockedPort1": "3389", "blockedPort2": "3306", "blockedPort3": "5432"}),
            "Req1DefaultSg": _rule("pci-default-sg-closed", "VPC_DEFAULT_SECURITY_GROUP_CLOSED", "Req 1: default security groups carry no rules."),
            "Req1RdsPublic": _rule("pci-rds-public-access", "RDS_INSTANCE_PUBLIC_ACCESS_CHECK", "Req 1: databases are not publicly accessible."),
            "Req1S3Public": _rule("pci-s3-public-read", "S3_BUCKET_PUBLIC_READ_PROHIBITED", "Req 1/7: buckets are not public."),
            "Req2Imdsv2": _rule("pci-ec2-imdsv2", "EC2_IMDSV2_CHECK", "Req 2: IMDSv2 is required."),
            "Req3S3Encryption": _rule("pci-s3-encryption", "S3_BUCKET_SERVER_SIDE_ENCRYPTION_ENABLED", "Req 3: stored data is encrypted (S3)."),
            "Req3EbsEncryption": _rule("pci-encrypted-volumes", "ENCRYPTED_VOLUMES", "Req 3: stored data is encrypted (EBS)."),
            "Req3RdsEncryption": _rule("pci-rds-encrypted", "RDS_STORAGE_ENCRYPTED", "Req 3: stored data is encrypted (RDS)."),
            "Req3CmkRotation": _rule("pci-cmk-rotation", "CMK_BACKING_KEY_ROTATION_ENABLED", "Req 3: keys rotate."),
            "Req3SnsKms": _rule("pci-sns-encrypted-kms", "SNS_ENCRYPTED_KMS", "Req 3: topics are KMS-encrypted."),
            "Req4S3Ssl": _rule("pci-s3-ssl-only", "S3_BUCKET_SSL_REQUESTS_ONLY", "Req 4: data in transit uses TLS."),
            "Req4AlbRedirect": _rule("pci-alb-https-redirect", "ALB_HTTP_TO_HTTPS_REDIRECTION_CHECK", "Req 4: HTTP redirects to HTTPS."),
            "Req7NoAdminPolicy": _rule("pci-iam-no-admin-policy", "IAM_POLICY_NO_STATEMENTS_WITH_ADMIN_ACCESS", "Req 7: least privilege."),
            "Req7UserNoPolicies": _rule("pci-iam-user-no-policies", "IAM_USER_NO_POLICIES_CHECK", "Req 7: permissions via groups/roles."),
            "Req8Mfa": _rule("pci-mfa-console", "MFA_ENABLED_FOR_IAM_CONSOLE_ACCESS", "Req 8: MFA for console users."),
            "Req8PasswordPolicy": _rule("pci-iam-password-policy", "IAM_PASSWORD_POLICY", "Req 8: password policy.", {"MinimumPasswordLength": "12", "PasswordReusePrevention": "4", "MaxPasswordAge": "90"}),
            "Req8UnusedCreds": _rule("pci-unused-credentials", "IAM_USER_UNUSED_CREDENTIALS_CHECK", "Req 8: inactive accounts removed within 90 days.", {"maxCredentialUsageAge": "90"}),
            "Req10Trail": _rule("pci-cloudtrail-enabled", "CLOUD_TRAIL_ENABLED", "Req 10: audit logging."),
            "Req10TrailValidation": _rule("pci-trail-validation", "CLOUD_TRAIL_LOG_FILE_VALIDATION_ENABLED", "Req 10: log integrity."),
            "Req10FlowLogs": _rule("pci-vpc-flow-logs", "VPC_FLOW_LOGS_ENABLED", "Req 10: network logging."),
            "Req10S3Logging": _rule("pci-s3-logging", "S3_BUCKET_LOGGING_ENABLED", "Req 10: access logging."),
            "Req11GuardDuty": _rule("pci-guardduty-enabled", "GUARDDUTY_ENABLED_CENTRALIZED", "Req 11: threat detection."),
        }),
    "Vyomi-NIST-800-53-Subset": _pack(
        "Subset organised by NIST SP 800-53 control families (AC, AU, CM, CP, IA, SC, SI)." + _LABEL, {
            "AC2UnusedCreds": _rule("nist-ac-2-unused-credentials", "IAM_USER_UNUSED_CREDENTIALS_CHECK", "AC-2: disable inactive accounts.", {"maxCredentialUsageAge": "90"}),
            "AC2GroupMembership": _rule("nist-ac-2-user-group-membership", "IAM_USER_GROUP_MEMBERSHIP_CHECK", "AC-2: users belong to groups."),
            "AC3S3Public": _rule("nist-ac-3-s3-public-read", "S3_BUCKET_PUBLIC_READ_PROHIBITED", "AC-3: no public read."),
            "AC3S3PublicWrite": _rule("nist-ac-3-s3-public-write", "S3_BUCKET_PUBLIC_WRITE_PROHIBITED", "AC-3: no public write."),
            "AC3LambdaPublic": _rule("nist-ac-3-lambda-public", "LAMBDA_FUNCTION_PUBLIC_ACCESS_PROHIBITED", "AC-3: functions are not publicly invokable."),
            "AC6NoAdmin": _rule("nist-ac-6-no-admin-policy", "IAM_POLICY_NO_STATEMENTS_WITH_ADMIN_ACCESS", "AC-6: least privilege."),
            "AC6NoFull": _rule("nist-ac-6-no-full-access", "IAM_POLICY_NO_STATEMENTS_WITH_FULL_ACCESS", "AC-6: no service-wide wildcards."),
            "AC6RootKey": _rule("nist-ac-6-root-access-key", "IAM_ROOT_ACCESS_KEY_CHECK", "AC-6: no root key."),
            "AC17Ssh": _rule("nist-ac-17-restricted-ssh", "INCOMING_SSH_DISABLED", "AC-17: no world-open SSH."),
            "AU2Trail": _rule("nist-au-2-cloudtrail", "CLOUD_TRAIL_ENABLED", "AU-2: audit events."),
            "AU2MultiRegion": _rule("nist-au-2-multi-region-trail", "MULTI_REGION_CLOUD_TRAIL_ENABLED", "AU-2: multi-Region coverage."),
            "AU9TrailValidation": _rule("nist-au-9-trail-validation", "CLOUD_TRAIL_LOG_FILE_VALIDATION_ENABLED", "AU-9: protect audit information."),
            "AU12FlowLogs": _rule("nist-au-12-vpc-flow-logs", "VPC_FLOW_LOGS_ENABLED", "AU-12: audit generation."),
            "CM6Imdsv2": _rule("nist-cm-6-imdsv2", "EC2_IMDSV2_CHECK", "CM-6: secure configuration."),
            "CM7LambdaVpc": _rule("nist-cm-7-lambda-in-vpc", "LAMBDA_INSIDE_VPC", "CM-7: least functionality / isolation."),
            "CP9RdsBackup": _rule("nist-cp-9-rds-backup", "DB_INSTANCE_BACKUP_ENABLED", "CP-9: backups."),
            "CP9S3Versioning": _rule("nist-cp-9-s3-versioning", "S3_BUCKET_VERSIONING_ENABLED", "CP-9: recoverable storage."),
            "CP10RdsMultiAz": _rule("nist-cp-10-rds-multi-az", "RDS_MULTI_AZ_SUPPORT", "CP-10: recovery and reconstitution."),
            "IA2Mfa": _rule("nist-ia-2-mfa", "MFA_ENABLED_FOR_IAM_CONSOLE_ACCESS", "IA-2: multi-factor authentication."),
            "IA5PasswordPolicy": _rule("nist-ia-5-password-policy", "IAM_PASSWORD_POLICY", "IA-5: authenticator management.", {"MinimumPasswordLength": "14", "MaxPasswordAge": "90"}),
            "IA5KeyRotation": _rule("nist-ia-5-access-keys-rotated", "ACCESS_KEYS_ROTATED", "IA-5: rotate authenticators.", {"maxAccessKeyAge": "90"}),
            "SC7DefaultSg": _rule("nist-sc-7-default-sg-closed", "VPC_DEFAULT_SECURITY_GROUP_CLOSED", "SC-7: boundary protection."),
            "SC7RdsPublic": _rule("nist-sc-7-rds-public", "RDS_INSTANCE_PUBLIC_ACCESS_CHECK", "SC-7: no public databases."),
            "SC8S3Ssl": _rule("nist-sc-8-s3-ssl", "S3_BUCKET_SSL_REQUESTS_ONLY", "SC-8: transmission confidentiality."),
            "SC12CmkRotation": _rule("nist-sc-12-cmk-rotation", "CMK_BACKING_KEY_ROTATION_ENABLED", "SC-12: cryptographic key management."),
            "SC28S3Encryption": _rule("nist-sc-28-s3-encryption", "S3_BUCKET_SERVER_SIDE_ENCRYPTION_ENABLED", "SC-28: protection at rest (S3)."),
            "SC28Ebs": _rule("nist-sc-28-encrypted-volumes", "ENCRYPTED_VOLUMES", "SC-28: protection at rest (EBS)."),
            "SC28Rds": _rule("nist-sc-28-rds-encrypted", "RDS_STORAGE_ENCRYPTED", "SC-28: protection at rest (RDS)."),
            "SI4GuardDuty": _rule("nist-si-4-guardduty", "GUARDDUTY_ENABLED_CENTRALIZED", "SI-4: system monitoring."),
            "SI4SecurityHub": _rule("nist-si-4-securityhub", "SECURITYHUB_ENABLED", "SI-4: aggregated findings."),
        }),
    "Vyomi-Security-Baseline-Parameterized": _pack(
        "Demonstrates Parameters, Conditions and the intrinsic functions Ref / Fn::Sub / Fn::Join / Fn::If / Fn::Select / Fn::Split. Production-only rules appear when EnvType=prod." + _LABEL, {
            "S3Encryption": _rule({"Fn::Join": ["-", [{"Ref": "NamePrefix"}, "s3-encryption"]]}, "S3_BUCKET_SERVER_SIDE_ENCRYPTION_ENABLED",
                                  {"Fn::Sub": "Buckets are encrypted (${EnvType} baseline, account ${AWS::AccountId})."}),
            "InstanceTypes": _rule({"Fn::Join": ["-", [{"Ref": "NamePrefix"}, "desired-instance-type"]]}, "DESIRED_INSTANCE_TYPE",
                                   "Only the approved instance types are used.", {"instanceType": {"Fn::Join": [",", {"Ref": "ApprovedTypes"}]}}),
            "FirstType": _rule({"Fn::Join": ["-", [{"Ref": "NamePrefix"}, "primary-type"]]}, "DESIRED_INSTANCE_TYPE",
                               {"Fn::Sub": "Primary approved type is ${Primary}.", }, {"instanceType": {"Fn::Select": [0, {"Ref": "ApprovedTypes"}]}}),
            "ProdOnlyDeletionProtection": {**_rule({"Fn::Join": ["-", [{"Ref": "NamePrefix"}, "rds-deletion-protection"]]}, "RDS_INSTANCE_DELETION_PROTECTION_ENABLED",
                                                   "Production databases have deletion protection."), "Condition": "IsProd"},
            "RdsBackupRetention": _rule({"Fn::Join": ["-", [{"Ref": "NamePrefix"}, "rds-backup"]]}, "DB_INSTANCE_BACKUP_ENABLED",
                                        "Automated backups are on.", {"backupRetentionMinimum": {"Fn::If": ["IsProd", "7", "1"]}}),
        },
        parameters={"NamePrefix": {"Type": "String", "Default": "vyomi", "AllowedPattern": "[a-z][a-z0-9-]{1,20}"},
                    "EnvType": {"Type": "String", "Default": "dev", "AllowedValues": ["dev", "prod"]},
                    "ApprovedTypes": {"Type": "CommaDelimitedList", "Default": "t3.micro,t3.small"}},
        conditions={"IsProd": {"Fn::Equals": [{"Ref": "EnvType"}, "prod"]}}),
}
# the FirstType rule's description references ${Primary}; bind it through Fn::Sub's map so the template is self-contained
PACK_TEMPLATES["Vyomi-Security-Baseline-Parameterized"]["Resources"]["FirstType"]["Properties"]["Description"] = {
    "Fn::Sub": ["Primary approved type is ${Primary}.", {"Primary": {"Fn::Select": [0, {"Ref": "ApprovedTypes"}]}}]}


def template_doc(name: str) -> dict:
    t = PACK_TEMPLATES[name]
    d = {"AWSTemplateFormatVersion": "2010-09-09", "Description": t["description"]}
    for k in ("Parameters", "Conditions"):
        if t.get(k):
            d[k] = t[k]
    d["Resources"] = t["Resources"]
    return d


def template_body(name: str) -> str:
    return json.dumps(template_doc(name), indent=1)
