# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""AWS Config managed-rule evaluators, wave 2 (substrate-free, stdlib only, Pyodide-safe).

Companion to `core/aws_config_core.py`: that module owns the API surface and the first 15 rules; this one adds the inventory facts
the wider rule set needs (`collect_extra`) and the evaluators themselves (`RULES`, merged into `MANAGED_RULES`). Each evaluator is
a deterministic function of the inventory the host builds from the simulator's own stores, returning
[(ResourceType, ResourceId, ComplianceType, Annotation)]. They are Vyomi's reading of each rule's documented behaviour; NOT AWS's
managed-rule code and not differential-tested against real AWS Config (grade C).

A rule whose subject the simulator does not model has no evaluator (and is not listed): it is stored and reports INSUFFICIENT_DATA.
Where only part of a rule's inputs exist (e.g. a password's last-used time is not tracked), the evaluator uses the part that does and
says so in `PARTIAL`.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone

C, N, I, NA = "COMPLIANT", "NON_COMPLIANT", "INSUFFICIENT_DATA", "NOT_APPLICABLE"
ACCOUNT = "123456789012"

PARTIAL = {
    "IAM_USER_UNUSED_CREDENTIALS_CHECK": "Checks access keys only (the simulator does not track a console password's last sign-in).",
    "ACCESS_KEYS_ROTATED": "Key age is measured from the key's creation time in the IAM store.",
    "S3_BUCKET_LOGGING_ENABLED": "Checks that server access logging is configured; the target-bucket permission check is not done.",
    "EC2_INSTANCE_DETAILED_MONITORING_ENABLED": "Reads the instance's Monitoring.Enabled flag.",
    "EBS_OPTIMIZED_INSTANCE": "The simulator marks every instance EBS-optimized unless the launch says otherwise.",
    "DB_INSTANCE_BACKUP_ENABLED": "Checks BackupRetentionPeriod > 0 (retentionPeriod / preferredBackupWindow parameters are validated only for retentionPeriod).",
    "ELB_LOGGING_ENABLED": "Checks the access_logs.s3.enabled attribute on application, network and gateway load balancers.",
    "LAMBDA_FUNCTION_PUBLIC_ACCESS_PROHIBITED": "Reads the function's resource policy statements (and the Function URL auth type).",
    "GUARDDUTY_ENABLED_CENTRALIZED": "Single-account: checks that an ENABLED detector exists (no delegated-administrator model).",
    "SECURITYHUB_ENABLED": "Checks that Vyomi Security Hub is enabled in the account.",
}


# ───────────────────────────── small helpers ─────────────────────────────
def _row(rtype, rid, ok, ann=""):
    return (rtype, str(rid), C if ok else N, "" if ok else ann)


def _epoch(s):
    if isinstance(s, (int, float)):
        return float(s)
    try:
        return datetime.strptime(str(s)[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
    except Exception:
        return None


def _now(inv):
    return float(inv.get("now") or time.time())


def _int(p, k, d):
    v = (p or {}).get(k)
    try:
        return int(str(v).strip()) if v not in (None, "") else d
    except ValueError:
        return d


def _bool(p, k, d=False):
    v = (p or {}).get(k)
    return d if v in (None, "") else str(v).strip().lower() == "true"


def _csv(p, k):
    return [x.strip() for x in str(((p or {}).get(k) or "")).split(",") if x.strip()]


def _statements(doc):
    st = (doc or {}).get("Statement") or []
    return [st] if isinstance(st, dict) else [s for s in st if isinstance(s, dict)]


def _list(v):
    return [] if v is None else (v if isinstance(v, list) else [v])


def _anon(pr):
    return pr == "*" or (isinstance(pr, dict) and "*" in _list(pr.get("AWS")))


# ───────────────────────────── inventory (extra facts) ─────────────────────────────
def _safe(fn, default):
    try:
        return fn()
    except Exception:
        return default


def collect_extra(inv, s3=None, vpc_model=None, rds=None, iam=None, lam=None, elbv2=None, msg=None) -> None:
    """Add the wave-2 facts to `inv` in place. Every store access is defensive (a substrate that lacks a store reports none)."""
    # ── S3 per-bucket
    try:
        from core import s3_object_core as so
    except Exception:
        so = None
    for name, meta in sorted((getattr(s3, "buckets", None) or {}).items()):
        b = inv["buckets"].setdefault(name, {})
        meta = meta or {}
        cfg = meta.get("cfg") or {}
        pol = _safe(lambda: json.loads(cfg.get("policy") or "{}"), {})
        b["public_write_policy"] = any(
            s.get("Effect") == "Allow" and not s.get("Condition") and _anon(s.get("Principal"))
            and any(re.match(r"^s3:(\*|put|delete|replicate|restore|abort)", str(a).lower()) or a == "*" for a in _list(s.get("Action")))
            for s in _statements(pol))
        b["logging"] = bool(meta.get("logging"))
        b["object_lock"] = bool(meta.get("object_lock"))
        b["lock_retention"] = bool(meta.get("object_lock_default_retention"))
        b["replication"] = bool(cfg.get("replication"))
        b["lifecycle"] = bool(cfg.get("lifecycle"))
        b["notifications"] = bool(_safe(lambda: any((meta.get("notifications") or {}).get(k) for k in
                                                    ("topicConfigurations", "queueConfigurations", "cloudFunctionConfigurations", "eventBridgeEnabled")), False))
        b["mfa_delete"] = str(meta.get("mfa_delete", "")).lower() in ("enabled", "true")
        enc = _safe(lambda: so._bucket_encryption(s3, name), {}) if so else {}
        b["sse_algorithm"] = enc.get("algorithm", "") if b.get("encrypted") else ""
        b["sse_kms_key"] = enc.get("kms_key") or ""
    # ── IAM
    pol = getattr(iam, "password_policy", None)
    inv["password_policy"] = dict(pol) if isinstance(pol, dict) and pol else None
    keys_by_user: dict = {}
    for k in (getattr(iam, "access_keys", None) or {}).values():
        if isinstance(k, dict):
            keys_by_user.setdefault(k.get("user_name"), []).append(
                {"id": k.get("access_key_id"), "status": k.get("status", "Active"), "created": _epoch(k.get("created")),
                 "last_used": _epoch((k.get("last_used") or {}).get("time")) if isinstance(k.get("last_used"), dict) else None})
    for u in inv["users"]:
        rec = (getattr(iam, "users", None) or {}).get(u["name"]) or {}
        u["created"] = _epoch(rec.get("created"))
        u["keys"] = keys_by_user.get(u["name"], [])
        u["attached"] = list(rec.get("attached_policies") or [])
        u["inline"] = len(rec.get("inline_policies") or {})
        u["groups"] = list(rec.get("groups") or [])
    inv["groups"] = [{"name": n, "members": len(g.get("members") or []), "attached": list(g.get("attached_policies") or []),
                      "inline": len(g.get("inline_policies") or {})} for n, g in sorted((getattr(iam, "groups", None) or {}).items())]
    inv["roles"] = [{"name": n, "attached": list(r.get("attached_policies") or []), "inline": len(r.get("inline_policies") or {})}
                    for n, r in sorted((getattr(iam, "roles", None) or {}).items())]
    pols = []
    for arn, p in sorted((getattr(iam, "policies", None) or {}).items()):
        if isinstance(p, dict) and not p.get("aws_managed"):
            doc = p.get("document")
            if isinstance(doc, str):
                doc = _safe(lambda: json.loads(doc), {})
            pols.append({"arn": arn, "name": p.get("policy_name", arn), "doc": doc if isinstance(doc, dict) else {}})
    inv["policies"] = pols
    # ── EC2 / VPC
    m = vpc_model if isinstance(vpc_model, dict) else {}
    inv["sgs_full"] = [{"id": s.get("id"), "default": bool(s.get("is_default")), "ingress": len(s.get("ingress") or []),
                        "egress": len(s.get("egress") or []), "ingress_rules": list(s.get("ingress") or [])} for s in (m.get("sgs") or {}).values()]
    flow = [f for f in (m.get("flow_logs") or {}).values() if isinstance(f, dict) and f.get("status", "ACTIVE") == "ACTIVE"]
    inv["vpcs"] = [{"id": v.get("id"), "flow_logs": any(f.get("resource_id") == v.get("id") and f.get("resource_type", "VPC") == "VPC" for f in flow),
                    "igw": v.get("igw")} for v in (m.get("vpcs") or {}).values()]
    inv["igws"] = [{"id": g.get("id"), "vpc_id": g.get("vpc_id")} for g in (m.get("igws") or {}).values()]
    inv["subnets"] = [{"id": s.get("id"), "public_ip": bool(s.get("map_public_ip"))} for s in (m.get("subnets") or {}).values()]
    inv["eips"] = [{"id": a.get("allocation_id") or a.get("id"), "ip": a.get("public_ip"), "assoc": bool(a.get("instance_id") or a.get("association_id") or a.get("eni_id"))}
                   for a in (m.get("addresses") or {}).values() if isinstance(a, dict)]
    ins_full = []
    for i in (m.get("instances") or {}).values():
        if i.get("state") not in ("terminated", "shutting-down"):
            ins_full.append({"id": i.get("id"), "tokens": i.get("metadata_tokens", "required"), "monitoring": bool(i.get("monitoring")),
                             "profile": i.get("iam_instance_profile") or "", "ebs_optimized": bool(i.get("ebs_optimized")),
                             "type": i.get("instance_type", ""), "state": i.get("state"), "term_protect": bool(i.get("termination_protection")),
                             "tenancy": i.get("tenancy", "default"), "image": i.get("image_id", "")})
    inv["instances_full"] = ins_full
    for v in inv["volumes"]:
        raw = (m.get("volumes") or {}).get(v["id"]) or {}
        v["attached"] = bool(raw.get("attachments"))
        v["type"] = raw.get("type", "")
    inv["snapshots"] = [{"id": s.get("id"), "encrypted": bool(s.get("encrypted")), "public": bool(s.get("public") or s.get("create_volume_permissions"))}
                        for s in (m.get("snapshots") or {}).values() if isinstance(s, dict)]
    inv["ebs_default_encryption"] = bool((m.get("account") or {}).get("ebs_encryption_by_default"))
    # ── RDS
    full = {}
    for dbid in _safe(lambda: rds.instance_ids(), []):
        d = _safe(lambda: rds.get_instance(dbid), None) or {}
        full[dbid] = d
    for d in inv["dbs"]:
        r = full.get(d["id"]) or {}
        d.update({"backup": int(r.get("backup_retention_period", 7) or 0), "multi_az": bool(r.get("multi_az")),
                  "deletion_protection": bool(r.get("deletion_protection")), "minor": bool(r.get("auto_minor_version_upgrade", True)),
                  "engine": r.get("engine", ""), "cls": r.get("db_instance_class", ""), "copy_tags": bool(r.get("copy_tags_to_snapshot")),
                  "replica": bool(r.get("read_replica_source_db_instance_identifier"))})
    inv["rds_snaps"] = [{"id": k, "encrypted": bool((v or {}).get("storage_encrypted") or (v or {}).get("encrypted"))}
                        for k, v in sorted((getattr(rds, "snapshots", None) or {}).items()) if isinstance(v, dict)]
    # ── ELB (v2)
    elbs = []
    for arn, lb in sorted((getattr(elbv2, "load_balancers", None) or {}).items()):
        attrs = lb.get("_attrs") or {}
        lis = [{"protocol": l.get("Protocol", ""), "redirect": any(a.get("Type") == "redirect" for a in (l.get("DefaultActions") or []))}
               for l in (getattr(elbv2, "listeners", None) or {}).values() if l.get("LoadBalancerArn") == arn]
        elbs.append({"arn": arn, "name": lb.get("LoadBalancerName", arn), "type": lb.get("Type", "application"), "scheme": lb.get("Scheme", ""),
                     "attrs": dict(attrs), "listeners": lis})
    inv["elbs"] = elbs
    # ── CloudTrail
    trails = []
    for n, t in sorted(((getattr(s3, "account", None) or {}).get("s3ext", {}).get("trails", {}) or {}).items()):
        trails.append({"name": n, "validation": bool(t.get("LogFileValidationEnabled")), "kms": t.get("KmsKeyId") or "",
                       "multi": bool(t.get("IsMultiRegionTrail")), "logging": bool(t.get("_logging", True)) and not t.get("_stopped"),
                       "data_events": bool(t.get("_eventSelectors") or t.get("_advanced")), "global": bool(t.get("IncludeGlobalServiceEvents", True))})
    inv["trail_list"] = trails
    # ── GuardDuty / Security Hub
    sec = ((getattr(s3, "account", None) or {}).get("secscan_root") or {}).get("secscan") or {}
    inv["guardduty"] = any(d.get("status") == "ENABLED" for d in ((sec.get("gd") or {}).get("detectors") or {}).values())
    inv["securityhub"] = bool((sec.get("hub") or {}).get("enabled"))
    # ── Lambda
    fns = []
    for fn in (getattr(lam, "_lambda_functions", None) or {}).values() if lam is not None else []:
        if isinstance(fn, dict):
            fns.append({"name": fn.get("name") or fn.get("FunctionName"), "runtime": fn.get("runtime") or "", "timeout": int(fn.get("timeout", 3) or 3),
                        "memory": int(fn.get("memory_size", 128) or 128), "vpc": bool((fn.get("vpc_config") or {}).get("VpcId") or (fn.get("vpc_config") or {}).get("SubnetIds")),
                        "dlq": bool((fn.get("dead_letter_config") or {}).get("TargetArn")), "tracing": fn.get("tracing_mode", "PassThrough"),
                        "public": any(s.get("Effect", "Allow") == "Allow" and not s.get("Condition") and _anon(s.get("Principal"))
                                      for s in (fn.get("policy_statements") or []) if isinstance(s, dict))
                        or str(((fn.get("function_url") or {}).get("AuthType") if isinstance(fn.get("function_url"), dict) else "")) == "NONE"})
    inv["lambda_full"] = fns
    # ── SNS / SQS
    inv["topics"] = [{"arn": a, "name": a.rsplit(":", 1)[-1], "kms": ((t or {}).get("attributes") or {}).get("KmsMasterKeyId", "")}
                     for a, t in sorted((_safe(lambda: msg.topics, {}) or {}).items()) if isinstance(t, dict)]
    inv["queues"] = [{"name": n, "kms": ((q or {}).get("attributes") or {}).get("KmsMasterKeyId", ""),
                      "sse": str(((q or {}).get("attributes") or {}).get("SqsManagedSseEnabled", "")).lower() == "true"}
                     for n, q in sorted((_safe(lambda: msg.queues, {}) or {}).items()) if isinstance(q, dict)]


# ───────────────────────────── evaluators ─────────────────────────────
# ── IAM
def _iam_password_policy(inv, p):
    pol = inv.get("password_policy")
    rid = inv.get("account", ACCOUNT)
    if pol is None:
        return [_row("AWS::::Account", rid, False, "The account has no IAM password policy.")]
    bad = []
    for k in ("RequireUppercaseCharacters", "RequireLowercaseCharacters", "RequireSymbols", "RequireNumbers"):
        if _bool(p, k, True) and not pol.get(k):
            bad.append(k)
    if int(pol.get("MinimumPasswordLength", 0) or 0) < _int(p, "MinimumPasswordLength", 14):
        bad.append("MinimumPasswordLength")
    want_reuse = _int(p, "PasswordReusePrevention", 24)
    if int(pol.get("PasswordReusePrevention", 0) or 0) < want_reuse:
        bad.append("PasswordReusePrevention")
    maxage = _int(p, "MaxPasswordAge", 90)
    age = int(pol.get("MaxPasswordAge", 0) or 0)
    if age == 0 or age > maxage:
        bad.append("MaxPasswordAge")
    return [_row("AWS::::Account", rid, not bad, "The password policy does not meet: " + ", ".join(bad) + ".")]


def _access_keys_rotated(inv, p):
    limit, now, out = _int(p, "maxAccessKeyAge", 90), _now(inv), []
    for u in inv["users"]:
        for k in u.get("keys", []):
            if k["status"] != "Active":
                continue
            age = (now - k["created"]) / 86400 if k.get("created") else 0
            out.append(_row("AWS::IAM::User", u["name"], age <= limit, f"Access key {k['id']} is {int(age)} days old (maximum {limit})."))
    return out


def _unused_creds(inv, p):
    limit, now, out = _int(p, "maxCredentialUsageAge", 90), _now(inv), []
    for u in inv["users"]:
        stale = []
        for k in u.get("keys", []):
            if k["status"] != "Active":
                continue
            ref = k.get("last_used") or k.get("created") or now
            if (now - ref) / 86400 > limit:
                stale.append(k["id"])
        out.append(_row("AWS::IAM::User", u["name"], not stale, "Access key(s) unused for more than %d days: %s." % (limit, ", ".join(stale))))
    return out


def _stmt_hits(doc, pred):
    return any(s.get("Effect") == "Allow" and pred(s) for s in _statements(doc))


def _is_admin(s):
    return "*" in _list(s.get("Action")) and "*" in _list(s.get("Resource"))


def _is_full(s):
    return any(str(a).endswith(":*") or a == "*" for a in _list(s.get("Action")))


def _policy_no_admin(inv, p):
    return [_row("AWS::IAM::Policy", x["arn"], not _stmt_hits(x["doc"], _is_admin), "The policy has an Allow statement with Action * on Resource *.") for x in inv.get("policies", [])]


def _policy_no_full(inv, p):
    return [_row("AWS::IAM::Policy", x["arn"], not _stmt_hits(x["doc"], _is_full), "The policy has an Allow statement granting a full-access action (service:*).") for x in inv.get("policies", [])]


def _user_no_policies(inv, p):
    return [_row("AWS::IAM::User", u["name"], not u.get("attached") and not u.get("inline"), "The user has policies attached or embedded directly.") for u in inv["users"]]


def _user_in_group(inv, p):
    want = set(_csv(p, "groupList"))
    out = []
    for u in inv["users"]:
        ok = bool(u.get("groups")) if not want else bool(want & set(u.get("groups", [])))
        out.append(_row("AWS::IAM::User", u["name"], ok, "The user is not a member of any group." if not want else "The user is not in any of: " + ", ".join(sorted(want)) + "."))
    return out


def _group_has_users(inv, p):
    return [_row("AWS::IAM::Group", g["name"], g["members"] > 0, "The group has no users.") for g in inv.get("groups", [])]


def _no_inline(inv, p):
    out = [_row("AWS::IAM::User", u["name"], not u.get("inline"), "The user has an inline policy.") for u in inv["users"]]
    out += [_row("AWS::IAM::Group", g["name"], not g["inline"], "The group has an inline policy.") for g in inv.get("groups", [])]
    out += [_row("AWS::IAM::Role", r["name"], not r["inline"], "The role has an inline policy.") for r in inv.get("roles", [])]
    return out


def _mfa_console(inv, p):
    return [_row("AWS::IAM::User", u["name"], u["mfa"], "The user can sign in to the console and has no MFA device.") for u in inv["users"] if u["console"]]


def _policy_blacklisted(inv, p):
    bad = set(_csv(p, "policyArns"))
    out = []
    for u in inv["users"]:
        out.append(_row("AWS::IAM::User", u["name"], not (bad & set(u.get("attached", []))), "A prohibited managed policy is attached."))
    for g in inv.get("groups", []):
        out.append(_row("AWS::IAM::Group", g["name"], not (bad & set(g["attached"])), "A prohibited managed policy is attached."))
    for r in inv.get("roles", []):
        out.append(_row("AWS::IAM::Role", r["name"], not (bad & set(r["attached"])), "A prohibited managed policy is attached."))
    return out




# ── S3
def _s3(field, ann, rid_ok=None):
    def run(inv, p):
        return [_row("AWS::S3::Bucket", n, bool(b.get(field)) if rid_ok is None else rid_ok(b, p), ann) for n, b in sorted(inv["buckets"].items())]
    return run


def _s3_public_write(inv, p):
    out = []
    for n, b in sorted(inv["buckets"].items()):
        bpa = b.get("bpa") or {}
        shielded = bpa.get("BlockPublicPolicy") and bpa.get("RestrictPublicBuckets")
        out.append(_row("AWS::S3::Bucket", n, shielded or not b.get("public_write_policy"), "The bucket policy allows anonymous write access and Block Public Access does not prevent it."))
    return out


def _s3_level_bpa(inv, p):
    want = {"IgnorePublicAcls": _bool(p, "ignorePublicAcls", True), "BlockPublicAcls": _bool(p, "blockPublicAcls", True),
            "BlockPublicPolicy": _bool(p, "blockPublicPolicy", True), "RestrictPublicBuckets": _bool(p, "restrictPublicBuckets", True)}
    return [_row("AWS::S3::Bucket", n, all((b.get("bpa") or {}).get(k) for k, w in want.items() if w), "Block Public Access is not fully enabled on the bucket.")
            for n, b in sorted(inv["buckets"].items())]


def _s3_kms(inv, p):
    out = []
    for n, b in sorted(inv["buckets"].items()):
        alg = b.get("sse_algorithm")
        out.append(_row("AWS::S3::Bucket", n, alg in ("aws:kms", "aws:kms:dsse"), "The bucket's default encryption is not SSE-KMS."))
    return out




# ── EC2 / VPC
def _vpc_flow_logs(inv, p):
    return [_row("AWS::EC2::VPC", v["id"], v["flow_logs"], "The VPC has no active flow log.") for v in inv.get("vpcs", [])]


def _default_sg_closed(inv, p):
    return [_row("AWS::EC2::SecurityGroup", s["id"], not s["ingress"] and not s["egress"], "The default security group has inbound or outbound rules.") for s in inv.get("sgs_full", []) if s["default"]]


def _imdsv2(inv, p):
    return [_row("AWS::EC2::Instance", i["id"], i["tokens"] == "required", "The instance allows IMDSv1 (HttpTokens is not 'required').") for i in inv.get("instances_full", [])]


def _ec2_monitoring(inv, p):
    return [_row("AWS::EC2::Instance", i["id"], i["monitoring"], "Detailed monitoring is not enabled.") for i in inv.get("instances_full", [])]


def _ebs_default_enc(inv, p):
    return [_row("AWS::::Account", inv.get("account", ACCOUNT), inv.get("ebs_default_encryption"), "EBS encryption by default is not enabled.")]


def _profile_attached(inv, p):
    return [_row("AWS::EC2::Instance", i["id"], bool(i["profile"]), "The instance has no IAM instance profile.") for i in inv.get("instances_full", [])]


def _volume_inuse(inv, p):
    return [_row("AWS::EC2::Volume", v["id"], v.get("attached"), "The volume is not attached to an instance.") for v in inv["volumes"]]


def _ebs_optimized(inv, p):
    return [_row("AWS::EC2::Instance", i["id"], i["ebs_optimized"], "The instance is not EBS-optimized.") for i in inv.get("instances_full", [])]


def _desired_type(inv, p):
    want = set(_csv(p, "instanceType"))
    return [_row("AWS::EC2::Instance", i["id"], i["type"] in want, "Instance type %s is not one of: %s." % (i["type"], ", ".join(sorted(want)))) for i in inv.get("instances_full", [])]


def _approved_ami(inv, p):
    want = set(_csv(p, "amiIds"))
    return [_row("AWS::EC2::Instance", i["id"], i["image"] in want, "The instance image %s is not in the approved list." % i["image"]) for i in inv.get("instances_full", [])]


def _eip_attached(inv, p):
    return [_row("AWS::EC2::EIP", e["id"], e["assoc"], "The Elastic IP is not associated with an instance or network interface.") for e in inv.get("eips", [])]


def _igw_authorized(inv, p):
    ok = set(_csv(p, "AuthorizedVpcIds"))
    return [_row("AWS::EC2::InternetGateway", g["id"], g["vpc_id"] in ok, "The internet gateway is attached to an unauthorized VPC.") for g in inv.get("igws", []) if g["vpc_id"]]


def _subnet_no_public_ip(inv, p):
    return [_row("AWS::EC2::Subnet", s["id"], not s["public_ip"], "The subnet auto-assigns public IPv4 addresses.") for s in inv.get("subnets", [])]


def _sg_authorized_ports(inv, p):
    tcp = set()
    for part in _csv(p, "authorizedTcpPorts"):
        a, _, b = part.partition("-")
        if a.isdigit():
            tcp.update(range(int(a), int(b or a) + 1)) if (not b or b.isdigit()) else None
    out = []
    for s in inv.get("sgs_full", []):
        bad = []
        for r in s["ingress_rules"]:
            if not ({"0.0.0.0/0", "::/0"} & set(r.get("cidrs") or [])):
                continue
            proto = str(r.get("protocol", ""))
            if proto in ("-1", "all"):
                bad.append("all traffic")
            elif proto in ("tcp", "6"):
                lo, hi = int(r.get("from_port") or 0), int(r.get("to_port") or 0)
                if any(x not in tcp for x in range(lo, min(hi, lo + 65535) + 1)) and not (lo in tcp and hi in tcp and all(x in tcp for x in range(lo, hi + 1))):
                    bad.append(f"tcp {lo}-{hi}")
        out.append(_row("AWS::EC2::SecurityGroup", s["id"], not bad, "Unauthorized world-open ingress: " + ", ".join(bad) + "."))
    return out


def _ebs_snapshot_public(inv, p):
    return [_row("AWS::EC2::Snapshot", s["id"], not s["public"], "The snapshot is restorable by all accounts.") for s in inv.get("snapshots", [])]








# ── RDS
def _rds(field_ok, ann):
    def run(inv, p):
        return [_row("AWS::RDS::DBInstance", d["id"], field_ok(d, p), ann) for d in inv["dbs"]]
    return run


def _rds_snap_enc(inv, p):
    return [_row("AWS::RDS::DBSnapshot", s["id"], s["encrypted"], "The DB snapshot is not encrypted.") for s in inv.get("rds_snaps", [])]


# ── ELB


def _elb(types, field_ok, ann, rtype="AWS::ElasticLoadBalancingV2::LoadBalancer"):
    def run(inv, p):
        return [_row(rtype, e["arn"], field_ok(e, p), ann) for e in inv.get("elbs", []) if types is None or e["type"] in types]
    return run


def _alb_http_redirect(inv, p):
    out = []
    for e in inv.get("elbs", []):
        if e["type"] != "application":
            continue
        http = [l for l in e["listeners"] if l["protocol"] == "HTTP"]
        out.append(_row("AWS::ElasticLoadBalancingV2::LoadBalancer", e["arn"], all(l["redirect"] for l in http), "An HTTP listener does not redirect to HTTPS."))
    return out


def _elb_https_only(inv, p):
    return [_row("AWS::ElasticLoadBalancingV2::LoadBalancer", e["arn"], not any(l["protocol"] == "HTTP" for l in e["listeners"]), "The load balancer has a plain HTTP listener.")
            for e in inv.get("elbs", []) if e["type"] == "application"]




# ── CloudTrail / GuardDuty / Security Hub
def _trail(field_ok, ann):
    def run(inv, p):
        return [_row("AWS::CloudTrail::Trail", t["name"], field_ok(t), ann) for t in inv.get("trail_list", [])]
    return run


def _multi_region_trail(inv, p):
    ok = any(t["multi"] and t["logging"] for t in inv.get("trail_list", []))
    return [_row("AWS::::Account", inv.get("account", ACCOUNT), ok, "No multi-Region trail is logging.")]


def _guardduty(inv, p):
    return [_row("AWS::::Account", inv.get("account", ACCOUNT), inv.get("guardduty"), "GuardDuty has no enabled detector.")]


def _securityhub(inv, p):
    return [_row("AWS::::Account", inv.get("account", ACCOUNT), inv.get("securityhub"), "Security Hub is not enabled.")]


# ── Lambda / SNS / SQS
def _lam(field_ok, ann):
    def run(inv, p):
        return [_row("AWS::Lambda::Function", f["name"], field_ok(f, p), ann) for f in inv.get("lambda_full", [])]
    return run


def _lambda_settings(inv, p):
    out = []
    for f in inv.get("lambda_full", []):
        bad = []
        if (p or {}).get("runtime") and f["runtime"] not in _csv(p, "runtime"):
            bad.append("runtime " + f["runtime"])
        if (p or {}).get("timeout") and f["timeout"] > _int(p, "timeout", 3):
            bad.append("timeout %ds" % f["timeout"])
        if (p or {}).get("memorySize") and f["memory"] > _int(p, "memorySize", 128):
            bad.append("memory %dMB" % f["memory"])
        out.append(_row("AWS::Lambda::Function", f["name"], not bad, "Settings out of range: " + ", ".join(bad) + "."))
    return out


def _sns_kms(inv, p):
    want = (p or {}).get("kmsKeyIds")
    return [_row("AWS::SNS::Topic", t["arn"], bool(t["kms"]) and (not want or t["kms"] in _csv(p, "kmsKeyIds")), "The topic is not encrypted with a KMS key.") for t in inv.get("topics", [])]




RULES = {
    # IAM
    "IAM_PASSWORD_POLICY": ("AWS::::Account", _iam_password_policy),
    "ACCESS_KEYS_ROTATED": ("AWS::IAM::User", _access_keys_rotated),
    "IAM_USER_UNUSED_CREDENTIALS_CHECK": ("AWS::IAM::User", _unused_creds),
    "IAM_POLICY_NO_STATEMENTS_WITH_ADMIN_ACCESS": ("AWS::IAM::Policy", _policy_no_admin),
    "IAM_POLICY_NO_STATEMENTS_WITH_FULL_ACCESS": ("AWS::IAM::Policy", _policy_no_full),
    "IAM_USER_NO_POLICIES_CHECK": ("AWS::IAM::User", _user_no_policies),
    "IAM_USER_GROUP_MEMBERSHIP_CHECK": ("AWS::IAM::User", _user_in_group),
    "IAM_GROUP_HAS_USERS_CHECK": ("AWS::IAM::Group", _group_has_users),
    "IAM_NO_INLINE_POLICY_CHECK": ("AWS::IAM::User", _no_inline),
    "MFA_ENABLED_FOR_IAM_CONSOLE_ACCESS": ("AWS::IAM::User", _mfa_console),
    "IAM_POLICY_BLACKLISTED_CHECK": ("AWS::IAM::User", _policy_blacklisted),
    # S3
    "S3_BUCKET_PUBLIC_WRITE_PROHIBITED": ("AWS::S3::Bucket", _s3_public_write),
    "S3_BUCKET_LEVEL_PUBLIC_ACCESS_PROHIBITED": ("AWS::S3::Bucket", _s3_level_bpa),
    "S3_BUCKET_LOGGING_ENABLED": ("AWS::S3::Bucket", _s3("logging", "Server access logging is not enabled on the bucket.")),
    "S3_BUCKET_DEFAULT_LOCK_ENABLED": ("AWS::S3::Bucket", _s3("lock_retention", "S3 Object Lock has no default retention on the bucket.")),
    "S3_BUCKET_REPLICATION_ENABLED": ("AWS::S3::Bucket", _s3("replication", "The bucket has no replication configuration.")),
    "S3_LIFECYCLE_POLICY_CHECK": ("AWS::S3::Bucket", _s3("lifecycle", "The bucket has no lifecycle configuration.")),
    "S3_BUCKET_MFA_DELETE_ENABLED": ("AWS::S3::Bucket", _s3("mfa_delete", "MFA Delete is not enabled on the bucket.")),
    "S3_DEFAULT_ENCRYPTION_KMS": ("AWS::S3::Bucket", _s3_kms),
    "S3_EVENT_NOTIFICATIONS_ENABLED": ("AWS::S3::Bucket", _s3("notifications", "The bucket has no event notification configured.")),
    # EC2 / VPC
    "VPC_FLOW_LOGS_ENABLED": ("AWS::EC2::VPC", _vpc_flow_logs),
    "VPC_DEFAULT_SECURITY_GROUP_CLOSED": ("AWS::EC2::SecurityGroup", _default_sg_closed),
    "EC2_IMDSV2_CHECK": ("AWS::EC2::Instance", _imdsv2),
    "EC2_INSTANCE_DETAILED_MONITORING_ENABLED": ("AWS::EC2::Instance", _ec2_monitoring),
    "EC2_EBS_ENCRYPTION_BY_DEFAULT": ("AWS::::Account", _ebs_default_enc),
    "EC2_INSTANCE_PROFILE_ATTACHED": ("AWS::EC2::Instance", _profile_attached),
    "EC2_VOLUME_INUSE_CHECK": ("AWS::EC2::Volume", _volume_inuse),
    "EBS_OPTIMIZED_INSTANCE": ("AWS::EC2::Instance", _ebs_optimized),
    "DESIRED_INSTANCE_TYPE": ("AWS::EC2::Instance", _desired_type),
    "APPROVED_AMIS_BY_ID": ("AWS::EC2::Instance", _approved_ami),
    "EIP_ATTACHED": ("AWS::EC2::EIP", _eip_attached),
    "INTERNET_GATEWAY_AUTHORIZED_VPC_ONLY": ("AWS::EC2::InternetGateway", _igw_authorized),
    "SUBNET_AUTO_ASSIGN_PUBLIC_IP_DISABLED": ("AWS::EC2::Subnet", _subnet_no_public_ip),
    "VPC_SG_OPEN_ONLY_TO_AUTHORIZED_PORTS": ("AWS::EC2::SecurityGroup", _sg_authorized_ports),
    "EBS_SNAPSHOT_PUBLIC_RESTORABLE_CHECK": ("AWS::EC2::Snapshot", _ebs_snapshot_public),
    # RDS
    "DB_INSTANCE_BACKUP_ENABLED": ("AWS::RDS::DBInstance", _rds(lambda d, p: d["backup"] >= max(1, _int(p, "backupRetentionMinimum", 1)), "Automated backups are disabled or retention is below the minimum.")),
    "RDS_MULTI_AZ_SUPPORT": ("AWS::RDS::DBInstance", _rds(lambda d, p: d["multi_az"], "The DB instance is not Multi-AZ.")),
    "RDS_INSTANCE_DELETION_PROTECTION_ENABLED": ("AWS::RDS::DBInstance", _rds(lambda d, p: d["deletion_protection"], "Deletion protection is not enabled.")),
    "RDS_AUTOMATIC_MINOR_VERSION_UPGRADE_ENABLED": ("AWS::RDS::DBInstance", _rds(lambda d, p: d["minor"], "Automatic minor version upgrade is disabled.")),
    "RDS_SNAPSHOT_ENCRYPTED": ("AWS::RDS::DBSnapshot", _rds_snap_enc),
    # ELB
    "ELB_DELETION_PROTECTION_ENABLED": ("AWS::ElasticLoadBalancingV2::LoadBalancer", _elb(("application", "network", "gateway"), lambda e, p: e["attrs"].get("deletion_protection.enabled") == "true", "Deletion protection is not enabled.")),
    "ELB_LOGGING_ENABLED": ("AWS::ElasticLoadBalancingV2::LoadBalancer", _elb(("application", "network", "gateway"), lambda e, p: e["attrs"].get("access_logs.s3.enabled") == "true", "Access logging is not enabled.")),
    "ALB_HTTP_DROP_INVALID_HEADER_ENABLED": ("AWS::ElasticLoadBalancingV2::LoadBalancer", _elb(("application",), lambda e, p: e["attrs"].get("routing.http.drop_invalid_header_fields.enabled") == "true", "Dropping invalid header fields is not enabled.")),
    "ALB_HTTP_TO_HTTPS_REDIRECTION_CHECK": ("AWS::ElasticLoadBalancingV2::LoadBalancer", _alb_http_redirect),
    "ELB_TLS_HTTPS_LISTENERS_ONLY": ("AWS::ElasticLoadBalancingV2::LoadBalancer", _elb_https_only),
    "ELB_CROSS_ZONE_LOAD_BALANCING_ENABLED": ("AWS::ElasticLoadBalancingV2::LoadBalancer", _elb(("network", "gateway"), lambda e, p: e["attrs"].get("load_balancing.cross_zone.enabled") == "true", "Cross-zone load balancing is not enabled.")),
    # CloudTrail / detective services
    "CLOUD_TRAIL_LOG_FILE_VALIDATION_ENABLED": ("AWS::CloudTrail::Trail", _trail(lambda t: t["validation"], "Log file validation is not enabled.")),
    "CLOUD_TRAIL_ENCRYPTION_ENABLED": ("AWS::CloudTrail::Trail", _trail(lambda t: bool(t["kms"]), "The trail's log files are not encrypted with a KMS key.")),
    "MULTI_REGION_CLOUD_TRAIL_ENABLED": ("AWS::::Account", _multi_region_trail),
    "CLOUDTRAIL_S3_DATAEVENTS_ENABLED": ("AWS::::Account", lambda inv, p: [_row("AWS::::Account", inv.get("account", ACCOUNT), any(t["data_events"] and t["logging"] for t in inv.get("trail_list", [])), "No logging trail records S3 data events.")]),
    "GUARDDUTY_ENABLED_CENTRALIZED": ("AWS::::Account", _guardduty),
    "SECURITYHUB_ENABLED": ("AWS::::Account", _securityhub),
    # Lambda / SNS / SQS
    "LAMBDA_FUNCTION_PUBLIC_ACCESS_PROHIBITED": ("AWS::Lambda::Function", _lam(lambda f, p: not f["public"], "The function's resource policy or URL allows public access.")),
    "LAMBDA_INSIDE_VPC": ("AWS::Lambda::Function", _lam(lambda f, p: f["vpc"], "The function is not attached to a VPC.")),
    "LAMBDA_DLQ_CHECK": ("AWS::Lambda::Function", _lam(lambda f, p: f["dlq"], "The function has no dead-letter queue.")),
    "LAMBDA_FUNCTION_SETTINGS_CHECK": ("AWS::Lambda::Function", _lambda_settings),
    "SNS_ENCRYPTED_KMS": ("AWS::SNS::Topic", _sns_kms),
}
# Parameter schema: name -> (type, default or None, required). Validated at PutConfigRule / PutConformancePack for rules in RULES.
PARAM_SCHEMA = {
    "IAM_PASSWORD_POLICY": {"RequireUppercaseCharacters": ("bool", "true"), "RequireLowercaseCharacters": ("bool", "true"), "RequireSymbols": ("bool", "true"),
                            "RequireNumbers": ("bool", "true"), "MinimumPasswordLength": ("int", "14"), "PasswordReusePrevention": ("int", "24"), "MaxPasswordAge": ("int", "90")},
    "ACCESS_KEYS_ROTATED": {"maxAccessKeyAge": ("int", "90")},
    "IAM_USER_UNUSED_CREDENTIALS_CHECK": {"maxCredentialUsageAge": ("int", "90")},
    "IAM_USER_GROUP_MEMBERSHIP_CHECK": {"groupList": ("csv", None)},
    "IAM_POLICY_BLACKLISTED_CHECK": {"policyArns": ("csv", "required")},
    "S3_BUCKET_LEVEL_PUBLIC_ACCESS_PROHIBITED": {"ignorePublicAcls": ("bool", "true"), "blockPublicAcls": ("bool", "true"), "blockPublicPolicy": ("bool", "true"), "restrictPublicBuckets": ("bool", "true")},
    "DESIRED_INSTANCE_TYPE": {"instanceType": ("csv", "required")},
    "APPROVED_AMIS_BY_ID": {"amiIds": ("csv", "required")},
    "INTERNET_GATEWAY_AUTHORIZED_VPC_ONLY": {"AuthorizedVpcIds": ("csv", "required")},
    "VPC_SG_OPEN_ONLY_TO_AUTHORIZED_PORTS": {"authorizedTcpPorts": ("csv", None), "authorizedUdpPorts": ("csv", None)},
    "DB_INSTANCE_BACKUP_ENABLED": {"backupRetentionMinimum": ("int", "1")},
    "LAMBDA_FUNCTION_SETTINGS_CHECK": {"runtime": ("csv", None), "timeout": ("int", None), "memorySize": ("int", None)},
    "SNS_ENCRYPTED_KMS": {"kmsKeyIds": ("csv", None)},
}


def validate_params(ident, params) -> str | None:
    """Return an error message for a managed rule's InputParameters (type or required-parameter problem), else None."""
    schema = PARAM_SCHEMA.get(ident)
    if not schema:
        return None
    for name, (typ, dflt) in schema.items():
        v = (params or {}).get(name)
        if v in (None, ""):
            if dflt == "required":
                return f"The required parameter '{name}' is missing for {ident}."
            continue
        if typ == "int" and not re.fullmatch(r"\d+", str(v).strip()):
            return f"Parameter '{name}' must be an integer for {ident}."
        if typ == "bool" and str(v).strip().lower() not in ("true", "false"):
            return f"Parameter '{name}' must be true or false for {ident}."
    return None
