# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""AWS Config control plane (JSON 1.1, X-Amz-Target StarlingDoveService.*, signing name `config`) — substrate-free.

Vyomi's own rule engine over the simulator's resources; NOT AWS Config's resource-configuration history and NOT AWS's managed-rule
code. What is built:

  * ConfigurationRecorder + DeliveryChannel basics (state only: no configuration items are delivered to S3 / SNS).
  * PutConfigRule / DescribeConfigRules / DeleteConfigRule, StartConfigRulesEvaluation, compliance APIs.
  * Managed rules (Source.Owner=AWS) from `MANAGED_RULES`, each a deterministic function of the inventory the host builds
    from the stores (`collect`). Evaluation is LIVE on every read: the answer always reflects the current resources, so there
    is no evaluation lag and no stale result. Grade C: not differential-tested against real AWS Config.
  * Conformance packs: PutConformancePack parses a CloudFormation-style template (JSON or the YAML subset AWS's sample packs
    use) for `AWS::Config::ConfigRule` resources and creates one rule per entry, owned by the pack. Two built-in templates
    ship (`PACK_TEMPLATES`, read through the Vyomi-only VyomiListConformancePackTemplates / VyomiGetConformancePackTemplate).
  * Custom rules: CUSTOM_POLICY rules are evaluated by core/aws_config_guard_core (a documented Guard 2.x subset; unsupported syntax is rejected at
    PutConfigRule). CUSTOM_LAMBDA rules invoke the Lambda core on configuration-item changes / StartConfigRulesEvaluation / PutConfigRule and
    store ONLY what the function reports through PutEvaluations / PutExternalEvaluation (the return value is ignored, like real Config).
    A managed identifier without an evaluator here is stored the same way.

State lives in `store.account["config"]` of the S3 ObjectStore (persisted with the buckets, carried by Nano's store snapshot).
Timestamps are epoch NUMBERS (json-1.1). NO fastapi/boto3.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
import uuid

ACCOUNT = "123456789012"
REGION = "us-east-1"
_CT = "application/x-amz-json-1.1"
COMPLIANT, NONCOMPLIANT, INSUFFICIENT, NA = "COMPLIANT", "NON_COMPLIANT", "INSUFFICIENT_DATA", "NOT_APPLICABLE"
MAX_RULES = 1000
MAX_PACKS = 50


# ───────────────────────────── inventory (what the rules look at) ─────────────────────────────
def collect(s3=None, vpc_model=None, rds=None, iam=None, kms=None, trails=0, lam=None, elbv2=None, msg=None) -> dict:
    """Inventory = the Security Hub inventory (buckets, SGs, instances, DBs, users) + volumes, KMS keys, root keys and the
    per-bucket facts Config rules need. Every store access is defensive: a substrate that lacks a store reports none."""
    try:
        from core import secscan_core as sc
    except ImportError:                                   # flat layout
        import secscan_core as sc                         # type: ignore
    inv = sc.aws_collect(s3=s3, vpc_model=vpc_model, rds=rds, iam=iam, trails=trails, lam=lam)
    # per-bucket: effective public-access-block flags + explicit public-read via policy + SSL-only policy
    try:
        from core import s3_object_core as so
    except Exception:
        so = None
    for name, meta in sorted((getattr(s3, "buckets", None) or {}).items()):
        b = inv["buckets"].setdefault(name, {})
        pol = {}
        try:
            pol = json.loads(((meta or {}).get("cfg") or {}).get("policy") or "{}")
        except Exception:
            pass
        flags = {}
        if so is not None:
            try:
                flags = so._public_access_block(s3, name)
            except Exception:
                flags = {}
        b["bpa"] = flags
        b["public_read_policy"] = _policy_public_read(pol)
        b["ssl_only"] = _policy_ssl_only(pol)
    inv["volumes"] = []
    if isinstance(vpc_model, dict):
        for v in (vpc_model.get("volumes") or {}).values():
            if isinstance(v, dict) and v.get("state") != "deleted":
                inv["volumes"].append({"id": v.get("id") or v.get("volume_id"), "encrypted": bool(v.get("encrypted")),
                                       "state": v.get("state", "")})
    inv["keys"] = []
    try:
        for kid in kms.key_ids():
            k = kms.get_key(kid) or {}
            if k.get("KeyManager", "CUSTOMER") == "AWS":
                continue
            inv["keys"].append({"id": kid, "state": k.get("KeyState", "Enabled"), "rotation": bool(k.get("KeyRotationEnabled")),
                                "symmetric": k.get("KeySpec", "SYMMETRIC_DEFAULT") == "SYMMETRIC_DEFAULT",
                                "origin": k.get("Origin", "AWS_KMS")})
    except Exception:
        pass
    inv["root_keys"] = sum(1 for k in (getattr(iam, "access_keys", None) or {}).values()
                           if isinstance(k, dict) and str(k.get("user_name", "")).lower() in ("root", "<root_account>")
                           and k.get("status", "Active") == "Active")
    for d in inv["dbs"]:
        d.setdefault("encrypted", False)
    inv["account"] = ACCOUNT
    _rules_mod().collect_extra(inv, s3=s3, vpc_model=vpc_model, rds=rds, iam=iam, lam=lam, elbv2=elbv2, msg=msg)
    return inv


def _statements(pol):
    st = (pol or {}).get("Statement") or []
    return [st] if isinstance(st, dict) else [s for s in st if isinstance(s, dict)]


def _as_list(v):
    return [] if v is None else (v if isinstance(v, list) else [v])


def _policy_public_read(pol) -> bool:
    for s in _statements(pol):
        if s.get("Effect") != "Allow" or s.get("Condition"):
            continue
        pr = s.get("Principal")
        anon = pr == "*" or (isinstance(pr, dict) and "*" in _as_list(pr.get("AWS")))
        if anon and any(re.match(r"^s3:(\*|get|list)", str(a).lower()) or a == "*" for a in _as_list(s.get("Action"))):
            return True
    return False


def _policy_ssl_only(pol) -> bool:
    for s in _statements(pol):
        if s.get("Effect") == "Deny":
            cond = json.dumps(s.get("Condition") or {}).lower()
            if "securetransport" in cond and "false" in cond:
                return True
    return False


# ───────────────────────────── managed rule evaluators ─────────────────────────────
# Each returns [(resource_type, resource_id, compliance, annotation)] for the resources it covers. `p` = parsed InputParameters.
def _s3_public_read(inv, p):
    out = []
    for n, b in sorted(inv["buckets"].items()):
        bpa = b.get("bpa") or {}
        if bpa.get("BlockPublicPolicy") and bpa.get("RestrictPublicBuckets"):
            out.append(("AWS::S3::Bucket", n, COMPLIANT, ""))
        elif b.get("public_read_policy"):
            out.append(("AWS::S3::Bucket", n, NONCOMPLIANT, "The bucket policy allows anonymous read access and Block Public Access does not prevent it."))
        else:
            out.append(("AWS::S3::Bucket", n, COMPLIANT, ""))
    return out


def _s3_sse(inv, p):
    return [("AWS::S3::Bucket", n, COMPLIANT if b.get("encrypted") else NONCOMPLIANT,
             "" if b.get("encrypted") else "No default server-side encryption configuration is set on the bucket.")
            for n, b in sorted(inv["buckets"].items())]


def _s3_versioning(inv, p):
    return [("AWS::S3::Bucket", n, COMPLIANT if b.get("versioning") == "Enabled" else NONCOMPLIANT,
             "" if b.get("versioning") == "Enabled" else "Versioning is not enabled on the bucket.")
            for n, b in sorted(inv["buckets"].items())]


def _s3_ssl(inv, p):
    return [("AWS::S3::Bucket", n, COMPLIANT if b.get("ssl_only") else NONCOMPLIANT,
             "" if b.get("ssl_only") else "The bucket policy has no statement denying requests made without TLS (aws:SecureTransport=false).")
            for n, b in sorted(inv["buckets"].items())]


def _root_key(inv, p):
    n = int(inv.get("root_keys") or 0)
    return [("AWS::::Account", inv.get("account", ACCOUNT), NONCOMPLIANT if n else COMPLIANT,
             "The root user has an active access key." if n else "")]


def _user_mfa(inv, p):
    return [("AWS::IAM::User", u["name"], COMPLIANT if (u["mfa"] or not u["console"]) else NONCOMPLIANT,
             "" if (u["mfa"] or not u["console"]) else "The user has a console password and no MFA device.")
            for u in inv["users"]]


def _sg_check(ports):
    def run(inv, p):
        from_ports = ports(p) if callable(ports) else ports
        try:
            from core import secscan_core as sc
        except ImportError:
            import secscan_core as sc                      # type: ignore
        out = []
        for sg in inv["sgs"]:
            hit = sc._sg_world(sg, from_ports)
            out.append(("AWS::EC2::SecurityGroup", sg["id"], NONCOMPLIANT if hit else COMPLIANT,
                        f"The security group allows {hit} from 0.0.0.0/0." if hit else ""))
        return out
    return run


def _blocked_ports(p):
    ports = []
    for k, v in (p or {}).items():
        if re.match(r"blockedPort\d+$", k) and str(v).isdigit():
            ports.append(int(v))
    return ports or [20, 21, 3389, 3306, 4333]


def _enc_volumes(inv, p):
    return [("AWS::EC2::Volume", v["id"], COMPLIANT if v["encrypted"] else NONCOMPLIANT,
             "" if v["encrypted"] else "The EBS volume is not encrypted.") for v in inv["volumes"]]


def _cloudtrail(inv, p):
    ok = bool(inv.get("trails"))
    return [("AWS::::Account", inv.get("account", ACCOUNT), COMPLIANT if ok else NONCOMPLIANT,
             "" if ok else "No CloudTrail trail is logging in the account.")]


def _rds_enc(inv, p):
    return [("AWS::RDS::DBInstance", d["id"], COMPLIANT if d["encrypted"] else NONCOMPLIANT,
             "" if d["encrypted"] else "Storage encryption is not enabled on the DB instance.") for d in inv["dbs"]]


def _rds_public(inv, p):
    return [("AWS::RDS::DBInstance", d["id"], NONCOMPLIANT if d["public"] else COMPLIANT,
             "The DB instance is publicly accessible." if d["public"] else "") for d in inv["dbs"]]


def _kms_not_deleting(inv, p):
    return [("AWS::KMS::Key", k["id"], NONCOMPLIANT if k["state"] == "PendingDeletion" else COMPLIANT,
             "The key is scheduled for deletion." if k["state"] == "PendingDeletion" else "") for k in inv["keys"]]


def _kms_rotation(inv, p):
    out = []
    for k in inv["keys"]:
        if k["state"] == "PendingDeletion" or not k["symmetric"] or k["origin"] != "AWS_KMS":
            continue            # AWS skips keys that cannot rotate
        out.append(("AWS::KMS::Key", k["id"], COMPLIANT if k["rotation"] else NONCOMPLIANT,
                    "" if k["rotation"] else "Automatic key rotation is not enabled."))
    return out


def _ec2_no_public_ip(inv, p):
    return [("AWS::EC2::Instance", i["id"], NONCOMPLIANT if i["public_ip"] else COMPLIANT,
             f"The instance has public IP {i['public_ip']}." if i["public_ip"] else "") for i in inv["instances"]]


MANAGED_RULES = {
    "S3_BUCKET_PUBLIC_READ_PROHIBITED": ("AWS::S3::Bucket", _s3_public_read),
    "S3_BUCKET_SERVER_SIDE_ENCRYPTION_ENABLED": ("AWS::S3::Bucket", _s3_sse),
    "S3_BUCKET_VERSIONING_ENABLED": ("AWS::S3::Bucket", _s3_versioning),
    "S3_BUCKET_SSL_REQUESTS_ONLY": ("AWS::S3::Bucket", _s3_ssl),
    "IAM_ROOT_ACCESS_KEY_CHECK": ("AWS::::Account", _root_key),
    "IAM_USER_MFA_ENABLED": ("AWS::IAM::User", _user_mfa),
    "INCOMING_SSH_DISABLED": ("AWS::EC2::SecurityGroup", _sg_check([22])),
    "RESTRICTED_INCOMING_TRAFFIC": ("AWS::EC2::SecurityGroup", _sg_check(_blocked_ports)),
    "ENCRYPTED_VOLUMES": ("AWS::EC2::Volume", _enc_volumes),
    "CLOUD_TRAIL_ENABLED": ("AWS::::Account", _cloudtrail),
    "RDS_STORAGE_ENCRYPTED": ("AWS::RDS::DBInstance", _rds_enc),
    "RDS_INSTANCE_PUBLIC_ACCESS_CHECK": ("AWS::RDS::DBInstance", _rds_public),
    "KMS_CMK_NOT_SCHEDULED_FOR_DELETION": ("AWS::KMS::Key", _kms_not_deleting),
    "CMK_BACKING_KEY_ROTATION_ENABLED": ("AWS::KMS::Key", _kms_rotation),
    "EC2_INSTANCE_NO_PUBLIC_IP": ("AWS::EC2::Instance", _ec2_no_public_ip),
}

def _rules_mod():
    try:
        from core import aws_config_rules_core as m
    except ImportError:                                   # flat layout
        import aws_config_rules_core as m                 # type: ignore
    return m


def _packs_mod():
    try:
        from core import aws_config_packs_core as m
    except ImportError:
        import aws_config_packs_core as m                 # type: ignore
    return m


def _adv_mod():
    try:
        from core import aws_config_adv_core as m
    except ImportError:
        import aws_config_adv_core as m                   # type: ignore
    return m


MANAGED_RULES.update(_rules_mod().RULES)

def _resources(inv, rtype):
    return [r["id"] for r in _adv_mod().resources(inv) if r["type"] == rtype]


# ───────────────────────────── built-in conformance pack templates ─────────────────────────────
PACK_TEMPLATES = _packs_mod().PACK_TEMPLATES


def template_body(name: str) -> str:
    return _packs_mod().template_body(name)


# ───────────────────────────── YAML subset (AWS sample conformance packs) ─────────────────────────────
def _scalar(s: str):
    s = s.strip()
    if s == "":
        return None
    m = re.match(r"^!(\w+(?::\w+)?)\s*(.*)$", s)
    if m and m.group(1) in _packs_mod()._TAGS:                # !Ref / !Sub / !Join ... -> the long-form mapping
        return _packs_mod().tag_wrap(m.group(1), _scalar(m.group(2)) if m.group(2) else None)
    if s[0] in "[{":
        try:
            return _packs_mod().flow(s, _scalar)
        except Exception:
            return [] if s[0] == "[" else {}
    if s[0] in "\"'" and s[-1] == s[0] and len(s) >= 2:
        return s[1:-1]
    low = s.lower()
    if low in ("true", "false"):
        return low == "true"
    if low in ("null", "~"):
        return None
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    return s


def parse_yaml(text: str):
    """Block mappings / sequences / quoted + plain scalars / flow [] {} / `|` and `>` blocks. Enough for CFN conformance packs."""
    lines = []
    for raw in text.replace("\t", "  ").splitlines():
        if raw.strip().startswith("#") or raw.strip() in ("---", ""):
            continue
        lines.append((len(raw) - len(raw.lstrip(" ")), raw.strip()))
    pos = [0]

    def block(indent):
        if pos[0] >= len(lines):
            return None
        if lines[pos[0]][1].startswith("- "):
            return seq(lines[pos[0]][0])
        return mapping(indent)

    def blockscalar(parent_indent):
        parts = []
        while pos[0] < len(lines) and lines[pos[0]][0] > parent_indent:
            parts.append(lines[pos[0]][1])
            pos[0] += 1
        return "\n".join(parts)

    def kv(item, indent, d):
        m = re.match(r'^("[^"]*"|\'[^\']*\'|(?:[^:]|::)+?):(?:\s+(.*))?$', item)
        if not m:
            raise ValueError("unparseable line: " + item)
        key = m.group(1).strip().strip("\"'")
        val = (m.group(2) or "").strip()
        if val in ("|", ">", "|-", ">-"):
            d[key] = blockscalar(indent)
        elif re.fullmatch(r"!\w+(?::\w+)?", val) and val[1:] in _packs_mod()._TAGS:     # `Key: !Join` followed by a nested block
            child = block(lines[pos[0]][0]) if pos[0] < len(lines) and (lines[pos[0]][0] > indent or (lines[pos[0]][0] == indent and lines[pos[0]][1].startswith("- "))) else None
            d[key] = _packs_mod().tag_wrap(val[1:], child)
        elif val == "":
            if pos[0] < len(lines) and (lines[pos[0]][0] > indent or (lines[pos[0]][0] == indent and lines[pos[0]][1].startswith("- "))):
                d[key] = block(lines[pos[0]][0])
            else:
                d[key] = None
        else:
            d[key] = _scalar(val)

    def mapping(indent):
        d = {}
        while pos[0] < len(lines) and lines[pos[0]][0] == indent and not lines[pos[0]][1].startswith("- "):
            item = lines[pos[0]][1]
            pos[0] += 1
            kv(item, indent, d)
        return d

    def seq(indent):
        out = []
        while pos[0] < len(lines) and lines[pos[0]][0] == indent and lines[pos[0]][1].startswith("- "):
            item = lines[pos[0]][1][2:].strip()
            if item.startswith("- "):                  # `- - a` : a nested sequence on the same line
                lines[pos[0]] = (indent + 2, item)
                out.append(seq(indent + 2))
                continue
            if re.match(r'^("[^"]*"|\'[^\']*\'|[^:\s][^:]*?):(\s|$)', item) and not item.startswith(("[", "{", '"', "'")) or \
                    re.match(r'^("[^"]*"|\'[^\']*\'):(\s|$)', item):
                inner = indent + 2
                pos[0] += 1
                d = {}
                kv(item, inner, d)
                d.update(mapping(inner) if pos[0] < len(lines) and lines[pos[0]][0] == inner else {})
                out.append(d)
            else:
                pos[0] += 1
                out.append(_scalar(item))
        return out

    return block(lines[0][0]) if lines else {}


def parse_template(body: str) -> dict:
    body = (body or "").strip()
    if not body:
        raise ValueError("TemplateBody is empty.")
    try:
        doc = json.loads(body)
    except Exception:
        doc = parse_yaml(body)
    if not isinstance(doc, dict) or not isinstance(doc.get("Resources"), dict):
        raise ValueError("The template has no Resources section.")
    return doc


# ───────────────────────────── state + helpers ─────────────────────────────
def _st(store) -> dict:
    return store.account.setdefault("config", {"recorders": {}, "channels": {}, "rules": {}, "packs": {}, "tags": {}})


def _ok(doc=None):
    return {"status": 200, "headers": {"content-type": _CT, "x-amzn-requestid": "vyomi-config"}, "body": json.dumps(doc if doc is not None else {}).encode()}


def _err(code, msg, status=400):
    return {"status": status, "headers": {"content-type": _CT, "x-amzn-errortype": code, "x-amzn-requestid": "vyomi-config"},
            "body": json.dumps({"__type": code, "message": msg}).encode()}


class _E(Exception):
    def __init__(self, code, msg, status=400):
        super().__init__(msg)
        self.code, self.msg, self.status = code, msg, status


def _rid(n=6):
    return uuid.uuid4().hex[:n]


def _arn_rule(rid):
    return f"arn:aws:config:{REGION}:{ACCOUNT}:config-rule/config-rule-{rid}"


def _page(items, p, default=100):
    limit = int(p.get("Limit") or default)
    start = int(p.get("NextToken") or 0) if str(p.get("NextToken") or "0").isdigit() else 0
    chunk = items[start:start + limit]
    nxt = str(start + limit) if start + limit < len(items) else None
    return chunk, nxt


def _with_next(doc, nxt):
    if nxt:
        doc["NextToken"] = nxt
    return doc


# ───────────────────────────── evaluation ─────────────────────────────
def _params(rule) -> dict:
    ip = rule.get("InputParameters")
    if isinstance(ip, dict):
        return ip
    try:
        v = json.loads(ip) if ip else {}
        return v if isinstance(v, dict) else {}
    except Exception:
        return {}


def evaluate_rule(rule: dict, inv: dict) -> list:
    """[(ResourceType, ResourceId, ComplianceType, Annotation)] for one rule over the inventory ([] if not evaluable)."""
    src = rule.get("Source") or {}
    owner = src.get("Owner")
    if owner == "CUSTOM_LAMBDA":
        rows = [(e["rt"], e["rid"], e["ct"], e.get("ann", "")) for _k, e in sorted((rule.get("_customEvals") or {}).items())]
    elif owner == "CUSTOM_POLICY":
        rows = _adv_mod().guard_rows(rule, inv)
    elif owner != "AWS":
        return []
    else:
        spec = MANAGED_RULES.get(src.get("SourceIdentifier"))
        if not spec:
            return []
        rows = spec[1](inv, _params(rule))
    sc = rule.get("Scope") or {}
    types = sc.get("ComplianceResourceTypes")
    if types:
        rows = [r for r in rows if r[0] in types]
    if sc.get("ComplianceResourceId"):
        rows = [r for r in rows if r[1] == sc["ComplianceResourceId"]]
    return rows


def evaluable(rule) -> bool:
    src = rule.get("Source") or {}
    if src.get("Owner") == "CUSTOM_POLICY":
        return True
    if src.get("Owner") == "CUSTOM_LAMBDA":
        return bool(rule.get("_customEvals") or rule.get("_lastInvoke"))
    return src.get("Owner") == "AWS" and src.get("SourceIdentifier") in MANAGED_RULES


def _results(rule, inv) -> list:
    now = float(rule.get("_evalAt") or time.time())
    out = []
    for i, (rt, rid, ct, ann) in enumerate(evaluate_rule(rule, inv)):
        e = {"EvaluationResultIdentifier": {"EvaluationResultQualifier": {"ConfigRuleName": rule["ConfigRuleName"], "ResourceType": rt, "ResourceId": rid},
                                            "OrderOfExecution": i + 1},
             "ComplianceType": ct, "ResultRecordedTime": now, "ConfigRuleInvokedTime": now,
             "ResultToken": hashlib.sha1(f"{rule['ConfigRuleName']}|{rid}".encode()).hexdigest()[:16]}
        if ann:
            e["Annotation"] = ann
        out.append(e)
    return out


def _rule_compliance(rule, inv) -> str:
    cts = {e["ComplianceType"] for e in _results(rule, inv)}
    if NONCOMPLIANT in cts:
        return NONCOMPLIANT
    if COMPLIANT in cts:
        return COMPLIANT
    return NA if cts == {NA} else INSUFFICIENT


def _capped(n):
    return {"CappedCount": min(n, 25), "CapExceeded": n > 25}


def _pub_rule(r):
    return {k: v for k, v in r.items() if not k.startswith("_") and v is not None}


# ───────────────────────────── handlers ─────────────────────────────
def _recorder_out(r):
    return {k: v for k, v in r.items() if not k.startswith("_")}


def _require_recorder(g, name=None):
    if not g["recorders"]:
        raise _E("NoSuchConfigurationRecorderException", "Cannot find configuration recorder.")
    if name and name not in g["recorders"]:
        raise _E("NoSuchConfigurationRecorderException", f"Cannot find configuration recorder with the specified name '{name}'.")


def _put_recorder(store, p):
    g = _st(store)
    cr = p.get("ConfigurationRecorder") or {}
    name = cr.get("name") or "default"
    if not cr.get("roleARN"):
        raise _E("ValidationException", "Value null at 'configurationRecorder.roleARN' failed to satisfy constraint: Member must not be null")
    if not re.match(r"^arn:aws[a-z-]*:iam::\d{12}:role/.+", str(cr["roleARN"])):
        raise _E("InvalidRoleException", "Invalid IAM role ARN.")
    if g["recorders"] and name not in g["recorders"]:
        raise _E("MaxNumberOfConfigurationRecordersExceededException", "Failed to put configuration recorder because you have reached the limit for the maximum number of configuration recorders: 1.")
    rg = dict(cr.get("recordingGroup") or {})
    if rg.get("allSupported") and rg.get("resourceTypes"):
        raise _E("InvalidRecordingGroupException", "The recording group is not valid: allSupported and resourceTypes cannot both be set.")
    rg.setdefault("allSupported", not rg.get("resourceTypes"))
    rg.setdefault("includeGlobalResourceTypes", False)
    rg.setdefault("resourceTypes", [])
    old = g["recorders"].get(name) or {}
    g["recorders"][name] = {"name": name, "roleARN": cr["roleARN"], "recordingGroup": rg,
                            "_recording": old.get("_recording", False), "_lastStart": old.get("_lastStart"), "_lastStop": old.get("_lastStop")}
    store.persist()
    return {}


def _put_channel(store, p):
    g = _st(store)
    ch = p.get("DeliveryChannel") or {}
    name = ch.get("name") or "default"
    bucket = ch.get("s3BucketName")
    if not bucket:
        raise _E("ValidationException", "Value null at 'deliveryChannel.s3BucketName' failed to satisfy constraint: Member must not be null")
    if not _require_recorder_exists(g):
        raise _E("NoAvailableConfigurationRecorderException", "Configuration recorder is not available to put delivery channel.")
    if g["channels"] and name not in g["channels"]:
        raise _E("MaxNumberOfDeliveryChannelsExceededException", "Failed to put delivery channel because the maximum number of delivery channels: 1 is reached.")
    if not store.bucket_exists(bucket):
        raise _E("NoSuchBucketException", "Cannot find a S3 bucket with an associated policy that grants permissions to AWS Config.")
    pre = ch.get("s3KeyPrefix")
    if pre and (len(pre) > 1024 or pre.startswith("/")):
        raise _E("InvalidS3KeyPrefixException", "The specified Amazon S3 key prefix is not valid.")
    g["channels"][name] = {k: v for k, v in ch.items() if v is not None} | {"name": name}
    store.persist()
    return {}


def _require_recorder_exists(g):
    return bool(g["recorders"])


def _start_stop(store, p, start):
    g = _st(store)
    name = p.get("ConfigurationRecorderName") or ""
    _require_recorder(g, name)
    if start and not g["channels"]:
        raise _E("NoAvailableDeliveryChannelException", "Delivery channel is not available to start configuration recorder.")
    r = g["recorders"][name]
    r["_recording"] = start
    r["_lastStart" if start else "_lastStop"] = time.time()
    store.persist()
    return {}


def _rec_status(r):
    d = {"name": r["name"], "recording": bool(r["_recording"]), "lastStatus": "SUCCESS" if r["_recording"] else "PENDING"}
    if r.get("_lastStart"):
        d["lastStartTime"] = r["_lastStart"]
        d["lastStatusChangeTime"] = r["_lastStart"]
    if r.get("_lastStop"):
        d["lastStopTime"] = r["_lastStop"]
        d["lastStatusChangeTime"] = r["_lastStop"]
    return d


def _rule_view(rule):
    return _pub_rule(rule)


_GUARD_RUNTIME = re.compile(r"^guard-2\.x\.x$")
_LAMBDA_ARN = re.compile(r"^arn:aws[\w-]*:lambda:[a-z0-9-]+:\d{12}:function:[\w\-]+(:[\w$\-]+)?$")
_MSG_TYPES = ("ConfigurationItemChangeNotification", "OversizedConfigurationItemChangeNotification", "ScheduledNotification", "ConfigurationSnapshotDeliveryCompleted")


def _validate_rule(cfg, ctx=None):
    name = cfg.get("ConfigRuleName")
    if not name or len(name) > 128:
        raise _E("ValidationException", "ConfigRuleName is required and must be at most 128 characters.")
    src = cfg.get("Source") or {}
    owner = src.get("Owner")
    if owner not in ("AWS", "CUSTOM_LAMBDA", "CUSTOM_POLICY"):
        raise _E("ValidationException", "Source.Owner must be one of AWS, CUSTOM_LAMBDA, CUSTOM_POLICY.")
    if owner == "AWS":
        ident = src.get("SourceIdentifier") or ""
        if not re.fullmatch(r"[A-Z][A-Z0-9_]*", ident):
            raise _E("InvalidParameterValueException", f"The AWS managed rule identifier '{ident}' is not valid.")
        if src.get("SourceDetails"):
            raise _E("InvalidParameterValueException", "SourceDetails is not allowed for AWS managed rules.")
    elif owner == "CUSTOM_LAMBDA":
        if not src.get("SourceIdentifier") or not src.get("SourceDetails"):
            raise _E("InvalidParameterValueException", "A custom Lambda rule needs SourceIdentifier (the function ARN) and SourceDetails.")
        if not _LAMBDA_ARN.match(str(src["SourceIdentifier"])):
            raise _E("InvalidParameterValueException", f"SourceIdentifier '{src['SourceIdentifier']}' is not a valid Lambda function ARN.")
        for d in src["SourceDetails"]:
            if d.get("EventSource") != "aws.config" or d.get("MessageType") not in _MSG_TYPES:
                raise _E("InvalidParameterValueException", "SourceDetails needs EventSource aws.config and a MessageType of " + ", ".join(_MSG_TYPES) + ".")
        chk = (ctx or {}).get("lambda_check")
        if chk:
            bad = chk(src["SourceIdentifier"])
            if bad == "missing":
                raise _E("InvalidParameterValueException", f"The Lambda function {src['SourceIdentifier']} does not exist.")
            if bad == "permission":
                raise _E("InsufficientPermissionsException", f"AWS Config does not have permission to invoke {src['SourceIdentifier']}. "
                         "Add a resource policy statement for the principal config.amazonaws.com (lambda add-permission).")
    else:
        cp = src.get("CustomPolicyDetails")
        if not cp:
            raise _E("InvalidParameterValueException", "A custom policy rule needs Source.CustomPolicyDetails.")
        if not _GUARD_RUNTIME.match(str(cp.get("PolicyRuntime") or "")):
            raise _E("InvalidParameterValueException", "CustomPolicyDetails.PolicyRuntime must be guard-2.x.x.")
        try:
            _adv_mod().guard_parse(cp.get("PolicyText"))
        except Exception as e:
            raise _E("InvalidParameterValueException", f"CustomPolicyDetails.PolicyText is not valid: {e}")
    ip = cfg.get("InputParameters")
    if ip:
        try:
            json.loads(ip) if isinstance(ip, str) else None
        except Exception:
            raise _E("InvalidParameterValueException", "InputParameters is not valid JSON.")
    if owner == "AWS":
        bad = _rules_mod().validate_params(src.get("SourceIdentifier"), _params({"InputParameters": ip}))
        if bad:
            raise _E("InvalidParameterValueException", bad)


def _new_rule(cfg, created_by=None, pack=None) -> dict:
    rid = _rid(6)
    r = {k: v for k, v in cfg.items() if v is not None}
    r.update({"ConfigRuleArn": _arn_rule(rid), "ConfigRuleId": "config-rule-" + rid, "ConfigRuleState": "ACTIVE"})
    if created_by:
        r["CreatedBy"] = created_by
    if pack:
        r["_pack"] = pack
    r["_created"] = time.time()
    r["_firstEval"] = r["_created"]
    r["_evalAt"] = r["_created"]
    return r


def _put_rule(store, p, ctx=None):
    g = _st(store)
    cfg = dict(p.get("ConfigRule") or {})
    _validate_rule(cfg, ctx)
    name = cfg["ConfigRuleName"]
    old = g["rules"].get(name)
    if old and old.get("_pack"):
        raise _E("InsufficientPermissionsException", f"The rule '{name}' is owned by a conformance pack and cannot be modified directly.")
    if not old and len(g["rules"]) >= MAX_RULES:
        raise _E("MaxNumberOfConfigRulesExceededException", "Maximum number of config rules reached.")
    cfg.pop("ConfigRuleArn", None), cfg.pop("ConfigRuleId", None), cfg.pop("ConfigRuleState", None)
    if old:
        new = dict(old)
        new.update(cfg)
        new["_evalAt"] = time.time()
        g["rules"][name] = new
    else:
        g["rules"][name] = _new_rule(cfg)
    if p.get("Tags"):
        g["tags"][g["rules"][name]["ConfigRuleArn"]] = {t["Key"]: t.get("Value", "") for t in p["Tags"]}
    store.persist()
    return {}


_COMPLIANCE_PUT = (COMPLIANT, NONCOMPLIANT, NA)


def _check_evaluation(e, where):
    for k in ("ComplianceResourceType", "ComplianceResourceId", "ComplianceType", "OrderingTimestamp"):
        if e.get(k) in (None, ""):
            raise _E("ValidationException", f"{where}.{k} is required.")
    if e["ComplianceType"] not in _COMPLIANCE_PUT:
        raise _E("InvalidParameterValueException", f"{where}.ComplianceType must be one of COMPLIANT, NON_COMPLIANT, NOT_APPLICABLE (INSUFFICIENT_DATA cannot be reported).")
    if len(str(e.get("Annotation") or "")) > 256:
        raise _E("InvalidParameterValueException", f"{where}.Annotation must be at most 256 characters.")
    try:
        float(e["OrderingTimestamp"])
    except (TypeError, ValueError):
        raise _E("InvalidParameterValueException", f"{where}.OrderingTimestamp is not a valid timestamp.")


def _store_evaluation(rule, e):
    key = f"{e['ComplianceResourceType']}|{e['ComplianceResourceId']}"
    old = (rule.setdefault("_customEvals", {})).get(key)
    order = float(e["OrderingTimestamp"])
    if old and old["order"] > order:                  # an evaluation older than the stored one never overwrites it
        return
    rule["_customEvals"][key] = {"rt": e["ComplianceResourceType"], "rid": e["ComplianceResourceId"], "ct": e["ComplianceType"],
                                 "ann": e.get("Annotation") or "", "order": order, "at": time.time()}


def _put_evaluations(store, p):
    g = _st(store)
    ev = p.get("Evaluations") or []
    if not isinstance(ev, list):
        raise _E("ValidationException", "Evaluations must be a list.")
    if len(ev) > 100:
        raise _E("InvalidParameterValueException", "Evaluations must contain at most 100 items.")
    if not p.get("ResultToken"):
        raise _E("ValidationException", "ResultToken is required.")
    for i, e in enumerate(ev):
        _check_evaluation(e, f"Evaluations[{i}]")
    if p.get("TestMode"):                             # verifies the call shape; nothing is stored
        return {"FailedEvaluations": []}
    tok = g.setdefault("tokens", {}).get(p["ResultToken"])
    if not tok or tok["rule"] not in g["rules"]:
        raise _E("InvalidResultTokenException", "The specified ResultToken is invalid.")
    rule = g["rules"][tok["rule"]]
    for e in ev:
        _store_evaluation(rule, e)
    store.persist()
    return {"FailedEvaluations": []}


def _put_external(store, p):
    g = _st(store)
    n = p.get("ConfigRuleName")
    r = g["rules"].get(n)
    if not r:
        raise _E("NoSuchConfigRuleException", f"The ConfigRule '{n}' provided in the request is invalid. Please check the configRule name")
    if r["Source"].get("Owner") != "CUSTOM_LAMBDA":
        raise _E("InvalidParameterValueException", "PutExternalEvaluation is only supported for custom (CUSTOM_LAMBDA) rules.")
    e = p.get("ExternalEvaluation") or {}
    _check_evaluation(e, "ExternalEvaluation")
    _store_evaluation(r, e)
    store.persist()
    return {}


def _describe_rules(store, p):
    g = _st(store)
    names = p.get("ConfigRuleNames")
    if names:
        for n in names:
            if n not in g["rules"]:
                raise _E("NoSuchConfigRuleException", f"The ConfigRule '{n}' provided in the request is invalid. Please check the configRule name")
        rows = [g["rules"][n] for n in names]
    else:
        rows = [g["rules"][n] for n in sorted(g["rules"])]
    chunk, nxt = _page(rows, p, 100)
    return _with_next({"ConfigRules": [_rule_view(r) for r in chunk]}, nxt)


def _delete_rule(store, p):
    g = _st(store)
    n = p.get("ConfigRuleName")
    r = g["rules"].get(n)
    if not r:
        raise _E("NoSuchConfigRuleException", f"The ConfigRule '{n}' provided in the request is invalid. Please check the configRule name")
    if r.get("_pack"):
        raise _E("ResourceInUseException", f"The rule '{n}' belongs to conformance pack '{r['_pack']}'. Delete the pack instead.")
    g["tags"].pop(r["ConfigRuleArn"], None)
    del g["rules"][n]
    store.persist()
    return {}


def _start_eval(store, p):
    g = _st(store)
    names = p.get("ConfigRuleNames") or []
    if not names:
        raise _E("InvalidParameterValueException", "ConfigRuleNames is required.")
    for n in names:
        if n not in g["rules"]:
            raise _E("NoSuchConfigRuleException", f"The ConfigRule '{n}' provided in the request is invalid. Please check the configRule name")
    now = time.time()
    for n in names:
        g["rules"][n]["_evalAt"] = now
    store.persist()
    return {}


def _eval_status(store, p):
    g = _st(store)
    names = p.get("ConfigRuleNames") or sorted(g["rules"])
    rows = []
    for n in names:
        r = g["rules"].get(n)
        if not r:
            raise _E("NoSuchConfigRuleException", f"The ConfigRule '{n}' provided in the request is invalid. Please check the configRule name")
        st = {"ConfigRuleName": n, "ConfigRuleArn": r["ConfigRuleArn"], "ConfigRuleId": r["ConfigRuleId"],
              "FirstActivatedTime": r["_created"], "FirstEvaluationStarted": True}
        if r["Source"].get("Owner") == "CUSTOM_LAMBDA":
            if r.get("_lastInvoke"):
                st["LastSuccessfulInvocationTime"] = r["_lastInvoke"]
            if r.get("_customEvals"):
                st["LastSuccessfulEvaluationTime"] = max(e["at"] for e in r["_customEvals"].values())
            if r.get("_lastError"):
                st.update({"LastFailedInvocationTime": r["_lastError"]["at"], "LastErrorCode": r["_lastError"]["code"], "LastErrorMessage": r["_lastError"]["msg"]})
        elif evaluable(r):
            st.update({"LastSuccessfulInvocationTime": r["_evalAt"], "LastSuccessfulEvaluationTime": r["_evalAt"]})
        else:
            st.update({"LastErrorCode": "Vyomi.Unsupported", "LastErrorMessage": "Vyomi does not evaluate this rule (custom rule or managed identifier without an engine); it reports INSUFFICIENT_DATA."})
        rows.append(st)
    chunk, nxt = _page(rows, p, 100)
    return _with_next({"ConfigRulesEvaluationStatus": chunk}, nxt)


def _filter_ct(rows, p, key="ComplianceTypes"):
    cts = p.get(key)
    return [r for r in rows if r["ComplianceType"] in cts] if cts else rows


def _details_by_rule(store, inv, p):
    g = _st(store)
    n = p.get("ConfigRuleName")
    r = g["rules"].get(n)
    if not r:
        raise _E("NoSuchConfigRuleException", f"The ConfigRule '{n}' provided in the request is invalid. Please check the configRule name")
    chunk, nxt = _page(_filter_ct(_results(r, inv), p), p, 100)
    return _with_next({"EvaluationResults": chunk}, nxt)


def _details_by_resource(store, inv, p):
    g = _st(store)
    rt, rid = p.get("ResourceType"), p.get("ResourceId")
    if not rt or not rid:
        raise _E("ValidationException", "ResourceType and ResourceId are required.")
    rows = []
    for n in sorted(g["rules"]):
        rows += [e for e in _results(g["rules"][n], inv)
                 if e["EvaluationResultIdentifier"]["EvaluationResultQualifier"]["ResourceType"] == rt
                 and e["EvaluationResultIdentifier"]["EvaluationResultQualifier"]["ResourceId"] == rid]
    chunk, nxt = _page(_filter_ct(rows, p), p, 100)
    return _with_next({"EvaluationResults": chunk}, nxt)


def _compliance_by_rule(store, inv, p):
    g = _st(store)
    names = p.get("ConfigRuleNames") or sorted(g["rules"])
    rows = []
    for n in names:
        r = g["rules"].get(n)
        if not r:
            raise _E("NoSuchConfigRuleException", f"The ConfigRule '{n}' provided in the request is invalid. Please check the configRule name")
        res = _results(r, inv)
        ct = _rule_compliance(r, inv)
        rows.append({"ConfigRuleName": n, "Compliance": {"ComplianceType": ct, "ComplianceContributorCount": _capped(sum(1 for e in res if e["ComplianceType"] == NONCOMPLIANT))}
                     if ct == NONCOMPLIANT else {"ComplianceType": ct}})
    rows = [r for r in rows if not p.get("ComplianceTypes") or r["Compliance"]["ComplianceType"] in p["ComplianceTypes"]]
    chunk, nxt = _page(rows, p, 100)
    return _with_next({"ComplianceByConfigRules": chunk}, nxt)


def _compliance_by_resource(store, inv, p):
    g = _st(store)
    agg: dict = {}
    for n in sorted(g["rules"]):
        for e in _results(g["rules"][n], inv):
            q = e["EvaluationResultIdentifier"]["EvaluationResultQualifier"]
            if p.get("ResourceType") and q["ResourceType"] != p["ResourceType"]:
                continue
            if p.get("ResourceId") and q["ResourceId"] != p["ResourceId"]:
                continue
            a = agg.setdefault((q["ResourceType"], q["ResourceId"]), [0, 0])
            a[0 if e["ComplianceType"] == NONCOMPLIANT else 1] += 1
    rows = []
    for (rt, rid), (nc, c) in sorted(agg.items()):
        comp = {"ComplianceType": NONCOMPLIANT, "ComplianceContributorCount": _capped(nc)} if nc else {"ComplianceType": COMPLIANT}
        rows.append({"ResourceType": rt, "ResourceId": rid, "Compliance": comp})
    rows = [r for r in rows if not p.get("ComplianceTypes") or r["Compliance"]["ComplianceType"] in p["ComplianceTypes"]]
    chunk, nxt = _page(rows, p, 100)
    return _with_next({"ComplianceByResources": chunk}, nxt)


def _summary_by_rule(store, inv, p):
    g = _st(store)
    nc = sum(1 for r in g["rules"].values() if _rule_compliance(r, inv) == NONCOMPLIANT)
    c = sum(1 for r in g["rules"].values() if _rule_compliance(r, inv) == COMPLIANT)
    return {"ComplianceSummary": {"CompliantResourceCount": _capped(c), "NonCompliantResourceCount": _capped(nc), "ComplianceSummaryTimestamp": time.time()}}


def _summary_by_type(store, inv, p):
    g = _st(store)
    per: dict = {}
    for r in g["rules"].values():
        for e in _results(r, inv):
            q = e["EvaluationResultIdentifier"]["EvaluationResultQualifier"]
            per.setdefault(q["ResourceType"], {})[q["ResourceId"]] = per.get(q["ResourceType"], {}).get(q["ResourceId"], True) and e["ComplianceType"] != NONCOMPLIANT
    want = p.get("ResourceTypes")
    out = []
    for rt, m in sorted(per.items()):
        if want and rt not in want:
            continue
        out.append({"ResourceType": rt, "ComplianceSummary": {"CompliantResourceCount": _capped(sum(1 for v in m.values() if v)),
                                                             "NonCompliantResourceCount": _capped(sum(1 for v in m.values() if not v)),
                                                             "ComplianceSummaryTimestamp": time.time()}})
    return {"ComplianceSummariesByResourceType": out}


def _list_discovered(inv, p):
    rt = p.get("resourceType")
    types = _adv_mod().resource_types()
    if rt not in types:
        raise _E("ValidationException", f"resourceType must be one of {', '.join(types)}.")
    ids = [{"resourceType": rt, "resourceId": r["id"], "resourceName": r["name"]} for r in _adv_mod().resources(inv) if r["type"] == rt]
    if p.get("resourceIds"):
        ids = [x for x in ids if x["resourceId"] in p["resourceIds"]]
    chunk, nxt = _page(ids, {"Limit": p.get("limit"), "NextToken": p.get("nextToken")}, 100)
    out = {"resourceIdentifiers": chunk}
    if nxt:
        out["nextToken"] = nxt
    return out


# ── conformance packs ──
def _pack_rule_name(rule_name, suffix):
    return f"{rule_name}-conformance-pack-{suffix}"[:128]


def _put_pack(store, p, read_s3=None):
    g = _st(store)
    name = p.get("ConformancePackName")
    if not name or not re.fullmatch(r"[a-zA-Z][-a-zA-Z0-9]*", name) or len(name) > 256:
        raise _E("ValidationException", "ConformancePackName must start with a letter and contain only letters, digits and hyphens.")
    body = p.get("TemplateBody")
    uri = p.get("TemplateS3Uri")
    if not body and not uri:
        raise _E("InvalidParameterValueException", "Either TemplateBody or TemplateS3Uri is required.")
    if body and uri:
        raise _E("InvalidParameterValueException", "Provide only one of TemplateBody and TemplateS3Uri.")
    if uri:
        m = re.match(r"^s3://([^/]+)/(.+)$", uri)
        if not m:
            raise _E("InvalidParameterValueException", "TemplateS3Uri must look like s3://bucket/key.")
        raw = read_s3(m.group(1), m.group(2)) if read_s3 else None
        if raw is None:
            raise _E("ConformancePackTemplateValidationException", f"Could not read the template from {uri}.")
        body = raw.decode("utf-8", "replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
    old = g["packs"].get(name)
    if not old and len(g["packs"]) >= MAX_PACKS:
        raise _E("MaxNumberOfConformancePacksExceededException", "Maximum number of conformance packs reached.")
    try:
        doc = parse_template(body)
    except Exception as e:
        raise _E("ConformancePackTemplateValidationException", f"Template validation failed: {e}")
    try:                                                # Parameters, Conditions and Ref / Fn::Sub / Fn::Join / ... are resolved here
        doc = _packs_mod().resolve_template(doc, p.get("ConformancePackInputParameters"), name)
    except _packs_mod().TemplateError as e:
        raise _E("ConformancePackTemplateValidationException", f"Template validation failed: {e}")
    rules = [(lid, r) for lid, r in doc["Resources"].items() if isinstance(r, dict) and r.get("Type") == "AWS::Config::ConfigRule"]
    if not rules:
        raise _E("ConformancePackTemplateValidationException", "The template contains no AWS::Config::ConfigRule resources.")
    prepared = []
    for lid, r in rules:
        props = dict(r.get("Properties") or {})
        cfg = {"ConfigRuleName": props.get("ConfigRuleName") or lid, "Source": props.get("Source") or {}}
        if props.get("Description"):
            cfg["Description"] = str(props["Description"])
        if props.get("InputParameters") is not None:
            ip = props["InputParameters"]
            cfg["InputParameters"] = ip if isinstance(ip, str) else json.dumps({k: (v if isinstance(v, str) else _packs_mod()._to_s(v)) for k, v in ip.items()})
        if props.get("Scope"):
            cfg["Scope"] = props["Scope"]
        if props.get("MaximumExecutionFrequency"):
            cfg["MaximumExecutionFrequency"] = props["MaximumExecutionFrequency"]
        try:
            _validate_rule(cfg)
        except _E as e:
            raise _E("ConformancePackTemplateValidationException", f"Rule '{lid}': {e.msg}")
        prepared.append(cfg)
    pid = old["ConformancePackId"] if old else "conformance-pack-" + _rid(9)
    suffix = pid.rsplit("-", 1)[-1]
    if old:                                            # an update replaces the pack's rule set
        for n in [n for n, r in g["rules"].items() if r.get("_pack") == name]:
            del g["rules"][n]
    for cfg in prepared:
        cfg["ConfigRuleName"] = _pack_rule_name(cfg["ConfigRuleName"], suffix)
        if cfg["ConfigRuleName"] in g["rules"]:
            raise _E("ConformancePackTemplateValidationException", f"Rule '{cfg['ConfigRuleName']}' already exists.")
        g["rules"][cfg["ConfigRuleName"]] = _new_rule(cfg, created_by="config-conforms.amazonaws.com", pack=name)
    g["packs"][name] = {"ConformancePackName": name, "ConformancePackArn": f"arn:aws:config:{REGION}:{ACCOUNT}:conformance-pack/{name}/{pid}",
                        "ConformancePackId": pid, "DeliveryS3Bucket": p.get("DeliveryS3Bucket"), "DeliveryS3KeyPrefix": p.get("DeliveryS3KeyPrefix"),
                        "ConformancePackInputParameters": p.get("ConformancePackInputParameters") or [],
                        "CreatedBy": None, "LastUpdateRequestedTime": time.time(), "_template": body}
    g["packs"][name] = {k: v for k, v in g["packs"][name].items() if v is not None}
    store.persist()
    return {"ConformancePackArn": g["packs"][name]["ConformancePackArn"]}


def _need_pack(g, name):
    if name not in g["packs"]:
        raise _E("NoSuchConformancePackException", f"Cannot find conformance pack with the specified name '{name}'.")
    return g["packs"][name]


def _pack_rules(g, name):
    return [g["rules"][n] for n in sorted(g["rules"]) if g["rules"][n].get("_pack") == name]


def _describe_packs(store, p):
    g = _st(store)
    names = p.get("ConformancePackNames") or sorted(g["packs"])
    rows = [{k: v for k, v in _need_pack(g, n).items() if not k.startswith("_")} for n in names]
    chunk, nxt = _page(rows, p, 20)
    return _with_next({"ConformancePackDetails": chunk}, nxt)


def _pack_status(store, p):
    g = _st(store)
    names = p.get("ConformancePackNames") or sorted(g["packs"])
    rows = []
    for n in names:
        pk = _need_pack(g, n)
        rows.append({"ConformancePackName": n, "ConformancePackId": pk["ConformancePackId"], "ConformancePackArn": pk["ConformancePackArn"],
                     "ConformancePackState": "CREATE_COMPLETE", "StackArn": f"arn:aws:cloudformation:{REGION}:{ACCOUNT}:stack/awsconfigconforms-{n}/{pk['ConformancePackId']}",
                     "LastUpdateRequestedTime": pk["LastUpdateRequestedTime"], "LastUpdateCompletedTime": pk["LastUpdateRequestedTime"]})
    chunk, nxt = _page(rows, p, 20)
    return _with_next({"ConformancePackStatusDetails": chunk}, nxt)


def _delete_pack(store, p):
    g = _st(store)
    n = p.get("ConformancePackName")
    _need_pack(g, n)
    for rn in [rn for rn, r in g["rules"].items() if r.get("_pack") == n]:
        g["tags"].pop(g["rules"][rn]["ConfigRuleArn"], None)
        del g["rules"][rn]
    del g["packs"][n]
    store.persist()
    return {}


def _pack_details(store, inv, p):
    g = _st(store)
    n = p.get("ConformancePackName")
    _need_pack(g, n)
    f = p.get("Filters") or {}
    rows = []
    for r in _pack_rules(g, n):
        if f.get("ConfigRuleNames") and r["ConfigRuleName"] not in f["ConfigRuleNames"]:
            continue
        for e in _results(r, inv):
            q = e["EvaluationResultIdentifier"]["EvaluationResultQualifier"]
            if f.get("ComplianceType") and e["ComplianceType"] != f["ComplianceType"]:
                continue
            if f.get("ResourceType") and q["ResourceType"] != f["ResourceType"]:
                continue
            if f.get("ResourceId") and q["ResourceId"] != f["ResourceId"]:
                continue
            ev = {"ComplianceType": e["ComplianceType"], "EvaluationResultIdentifier": e["EvaluationResultIdentifier"],
                  "ConfigRuleInvokedTime": e["ConfigRuleInvokedTime"], "ResultRecordedTime": e["ResultRecordedTime"]}
            if e.get("Annotation"):
                ev["Annotation"] = e["Annotation"]
            rows.append(ev)
    chunk, nxt = _page(rows, p, 100)
    return _with_next({"ConformancePackName": n, "ConformancePackRuleEvaluationResults": chunk}, nxt)


def _pack_compliance(store, inv, p):
    g = _st(store)
    n = p.get("ConformancePackName")
    _need_pack(g, n)
    f = p.get("Filters") or {}
    rows = []
    for r in _pack_rules(g, n):
        if f.get("ConfigRuleNames") and r["ConfigRuleName"] not in f["ConfigRuleNames"]:
            continue
        ct = _rule_compliance(r, inv)
        if f.get("ComplianceType") and ct != f["ComplianceType"]:
            continue
        rows.append({"ConfigRuleName": r["ConfigRuleName"], "ComplianceType": ct,
                     "Controls": []})
    chunk, nxt = _page(rows, p, 100)
    return _with_next({"ConformancePackName": n, "ConformancePackRuleComplianceList": chunk}, nxt)


def _pack_summary(store, inv, p):
    g = _st(store)
    names = p.get("ConformancePackNames") or []
    if not names:
        raise _E("InvalidParameterValueException", "ConformancePackNames is required.")
    rows = []
    for n in names:
        _need_pack(g, n)
        cts = {_rule_compliance(r, inv) for r in _pack_rules(g, n)}
        rows.append({"ConformancePackName": n, "ConformancePackComplianceStatus": NONCOMPLIANT if NONCOMPLIANT in cts else (COMPLIANT if COMPLIANT in cts else INSUFFICIENT)})
    chunk, nxt = _page(rows, p, 20)
    return _with_next({"ConformancePackComplianceSummaryList": chunk}, nxt)


def _tags(store, p, op):
    g = _st(store)
    arn = p.get("ResourceArn")
    known = {r["ConfigRuleArn"] for r in g["rules"].values()}
    known |= {a["ConfigurationAggregatorArn"] for a in g.get("aggregators", {}).values()}
    known |= {a["AggregationAuthorizationArn"] for a in g.get("authorizations", {}).values()}
    known |= {q["QueryArn"] for q in g.get("stored_queries", {}).values()}
    if arn not in known:
        raise _E("ResourceNotFoundException", f"ResourceArn '{arn}' does not exist.")
    t = g["tags"].setdefault(arn, {})
    if op == "TagResource":
        t.update({x["Key"]: x.get("Value", "") for x in p.get("Tags") or []})
        store.persist()
        return {}
    if op == "UntagResource":
        for k in p.get("TagKeys") or []:
            t.pop(k, None)
        store.persist()
        return {}
    return {"Tags": [{"Key": k, "Value": v} for k, v in sorted(t.items())]}


# ───────────────────────────── dispatch ─────────────────────────────
def handle(store, target: str, body: bytes, inventory=None, read_s3=None, ctx=None) -> dict:
    """`inventory` is a zero-arg callable returning `collect(...)` for the current stores (called only by operations that evaluate)."""
    op = (target or "").split(".")[-1]
    try:
        p = json.loads(body) if body else {}
        if not isinstance(p, dict):
            raise ValueError
    except Exception:
        return _err("SerializationException", "Invalid JSON body.")
    g = _st(store)
    inv_cache: list = []
    ctx = dict(ctx or {})
    ctx.setdefault("read_s3", read_s3)

    def inv():
        if not inv_cache:
            inv_cache.append(inventory() if inventory else collect(s3=store))
            try:                                           # observe: capture configuration items, emit compliance / change events, auto-remediate
                adv = _adv_mod()
                adv.record(store, inv_cache[0], ctx)
                adv.sync_compliance(store, inv_cache[0], ctx)
            except Exception:
                pass
        return inv_cache[0]
    try:
        if op in _adv_mod().OPS:
            doc = _adv_mod().handle_op(op, store, inv, p, ctx)
            if doc is not None:
                return _ok(doc)
        if op == "PutConfigurationRecorder":
            return _ok(_put_recorder(store, p))
        if op == "DescribeConfigurationRecorders":
            names = p.get("ConfigurationRecorderNames") or sorted(g["recorders"])
            for n in names:
                _require_recorder(g, n) if n not in g["recorders"] else None
            return _ok({"ConfigurationRecorders": [_recorder_out(g["recorders"][n]) for n in names if n in g["recorders"]]})
        if op == "DescribeConfigurationRecorderStatus":
            names = p.get("ConfigurationRecorderNames") or sorted(g["recorders"])
            for n in names:
                if n not in g["recorders"]:
                    _require_recorder(g, n)
            return _ok({"ConfigurationRecordersStatus": [_rec_status(g["recorders"][n]) for n in names]})
        if op in ("StartConfigurationRecorder", "StopConfigurationRecorder"):
            r = _ok(_start_stop(store, p, op.startswith("Start")))
            if op.startswith("Start"):
                inv()                                      # baseline configuration items
            return r
        if op == "DeleteConfigurationRecorder":
            n = p.get("ConfigurationRecorderName")
            _require_recorder(g, n)
            del g["recorders"][n]
            store.persist()
            return _ok()
        if op == "PutDeliveryChannel":
            return _ok(_put_channel(store, p))
        if op == "DescribeDeliveryChannels":
            names = p.get("DeliveryChannelNames") or sorted(g["channels"])
            for n in names:
                if n not in g["channels"]:
                    raise _E("NoSuchDeliveryChannelException", f"Cannot find delivery channel with specified name '{n}'.")
            return _ok({"DeliveryChannels": [g["channels"][n] for n in names]})
        if op == "DescribeDeliveryChannelStatus":
            names = p.get("DeliveryChannelNames") or sorted(g["channels"])
            for n in names:
                if n not in g["channels"]:
                    raise _E("NoSuchDeliveryChannelException", f"Cannot find delivery channel with specified name '{n}'.")
            return _ok({"DeliveryChannelsStatus": [{"name": n, "configSnapshotDeliveryInfo": {}, "configHistoryDeliveryInfo": {}, "configStreamDeliveryInfo": {"lastStatus": "NOT_APPLICABLE"}} for n in names]})
        if op == "DeleteDeliveryChannel":
            n = p.get("DeliveryChannelName")
            if n not in g["channels"]:
                raise _E("NoSuchDeliveryChannelException", f"Cannot find delivery channel with specified name '{n}'.")
            if any(r["_recording"] for r in g["recorders"].values()):
                raise _E("LastDeliveryChannelDeleteFailedException", "Failed to delete last specified delivery channel with name '%s', because there," % n + " the ConfigurationRecorder is still recording.")
            del g["channels"][n]
            store.persist()
            return _ok()
        if op == "PutEvaluations":
            return _ok(_put_evaluations(store, p))
        if op == "PutExternalEvaluation":
            return _ok(_put_external(store, p))
        if op == "PutConfigRule":
            out = _ok(_put_rule(store, p, ctx))
            if (p.get("ConfigRule") or {}).get("Source", {}).get("Owner") == "CUSTOM_LAMBDA":
                inv()                                      # baseline items, then the initial evaluation of the rule (real Config evaluates on creation)
                _adv_mod().invoke_lambda_rules(store, ctx, only=[p["ConfigRule"]["ConfigRuleName"]], trigger="initial")
            return out
        if op == "DescribeConfigRules":
            return _ok(_describe_rules(store, p))
        if op == "DeleteConfigRule":
            return _ok(_delete_rule(store, p))
        if op == "StartConfigRulesEvaluation":
            r = _ok(_start_eval(store, p))
            inv()
            _adv_mod().invoke_lambda_rules(store, ctx, only=p.get("ConfigRuleNames"), trigger="initial")
            return r
        if op == "DescribeConfigRuleEvaluationStatus":
            return _ok(_eval_status(store, p))
        if op == "GetComplianceDetailsByConfigRule":
            return _ok(_details_by_rule(store, inv(), p))
        if op == "GetComplianceDetailsByResource":
            return _ok(_details_by_resource(store, inv(), p))
        if op == "DescribeComplianceByConfigRule":
            return _ok(_compliance_by_rule(store, inv(), p))
        if op == "DescribeComplianceByResource":
            return _ok(_compliance_by_resource(store, inv(), p))
        if op == "GetComplianceSummaryByConfigRule":
            return _ok(_summary_by_rule(store, inv(), p))
        if op == "GetComplianceSummaryByResourceType":
            return _ok(_summary_by_type(store, inv(), p))
        if op == "ListDiscoveredResources":
            return _ok(_list_discovered(inv(), p))
        if op == "PutConformancePack":
            return _ok(_put_pack(store, p, read_s3))
        if op == "DescribeConformancePacks":
            return _ok(_describe_packs(store, p))
        if op == "DescribeConformancePackStatus":
            return _ok(_pack_status(store, p))
        if op == "DeleteConformancePack":
            return _ok(_delete_pack(store, p))
        if op == "GetConformancePackComplianceDetails":
            return _ok(_pack_details(store, inv(), p))
        if op == "DescribeConformancePackCompliance":
            return _ok(_pack_compliance(store, inv(), p))
        if op == "GetConformancePackComplianceSummary":
            return _ok(_pack_summary(store, inv(), p))
        if op in ("TagResource", "UntagResource", "ListTagsForResource"):
            return _ok(_tags(store, p, op))
        if op == "VyomiListConformancePackTemplates":      # Vyomi-only: the built-in templates (console + CLI discovery)
            return _ok({"Templates": [{"Name": n, "Description": t["description"], "RuleCount": len(t["Resources"]),
                                       "Parameters": _packs_mod().declared_parameters(_packs_mod().template_doc(n))} for n, t in sorted(PACK_TEMPLATES.items())]})
        if op == "VyomiGetConformancePackTemplate":
            n = p.get("Name")
            if n not in PACK_TEMPLATES:
                raise _E("ResourceNotFoundException", f"No built-in template '{n}'.")
            return _ok({"Name": n, "TemplateBody": template_body(n)})
        if op == "VyomiListManagedRules":                  # Vyomi-only: identifiers this engine evaluates
            rm = _rules_mod()
            return _ok({"ManagedRules": [{"SourceIdentifier": k, "ResourceType": v[0],
                                          "Parameters": sorted(rm.PARAM_SCHEMA.get(k, {})) if k in rm.PARAM_SCHEMA else (["blockedPort1..5"] if k == "RESTRICTED_INCOMING_TRAFFIC" else []),
                                          **({"Note": rm.PARTIAL[k]} if k in rm.PARTIAL else {})} for k, v in sorted(MANAGED_RULES.items())]})
    except _E as e:
        return _err(e.code, e.msg, e.status)
    return _err("UnknownOperationException", f"Operation {op or '(none)'} is not implemented by Vyomi AWS Config.", 400)
