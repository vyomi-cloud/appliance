# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""AWS Shield (JSON 1.1, X-Amz-Target ``AWSShield_20160616.*``, SigV4 signing name ``shield``, global - us-east-1) - substrate-independent.

State lives in ``store.account["shield"]`` of the S3 ObjectStore (persisted with the buckets, carried by Nano's generic store snapshot).

  * Shield Standard is implicit and free: GetSubscriptionState is INACTIVE and DescribeSubscription answers ResourceNotFoundException
    until Shield Advanced is subscribed, exactly like an account that never subscribed.
  * Shield Advanced: CreateSubscription (1-year commitment, AutoRenew ENABLED), DescribeSubscription (limits, ProactiveEngagementStatus),
    GetSubscriptionState, UpdateSubscription (AutoRenew), DeleteSubscription (LockedSubscriptionException inside the commitment; the
    VyomiAdvanceTime op moves the clock to exercise it).
  * Protections: Create/Describe/List/DeleteProtection with the real ARN-per-type validation (CloudFront distribution, Route 53 hosted
    zone, Elastic IP, classic/application load balancer, Global Accelerator), one protection per resource, health check association,
    application-layer automatic response toggles. Protection groups (ALL / ARBITRARY / BY_RESOURCE_TYPE; SUM/MEAN/MAX).
  * Attacks: there is no traffic, so ListAttacks / DescribeAttackStatistics honestly return empty/zero data and DescribeAttack of any id is
    ResourceNotFoundException.
  * DRT / proactive engagement: Associate/DisassociateDRTRole and DRTLogBucket, DescribeDRTAccess, emergency contacts, Enable/Disable
    ProactiveEngagement (needs contacts), all gated on an active subscription like the real service.
  * Tags on protections and protection groups.

Honest limits: protected resource ARNs are format-checked, not looked up in the other service models; no DDoS mitigation, attack
detection, cost protection credits, or SRT human engagement is simulated; the DRT role is checked for ARN shape only.
NO fastapi/boto3.
"""
from __future__ import annotations

import json
import re
import time
import uuid

_ACCOUNT = "123456789012"
_DAY = 86400
_YEAR = 365 * _DAY
_RES_TYPES = [
    ("CLOUDFRONT_DISTRIBUTION", re.compile(r"^arn:aws:cloudfront::\d{12}:distribution/[A-Z0-9]+$")),
    ("ROUTE_53_HOSTED_ZONE", re.compile(r"^arn:aws:route53:::hostedzone/[A-Z0-9]+$")),
    ("ELASTIC_IP_ALLOCATION", re.compile(r"^arn:aws:ec2:[a-z0-9-]+:\d{12}:eip-allocation/eipalloc-[0-9a-f]+$")),
    ("CLASSIC_LOAD_BALANCER", re.compile(r"^arn:aws:elasticloadbalancing:[a-z0-9-]+:\d{12}:loadbalancer/[A-Za-z0-9-]+$")),
    ("APPLICATION_LOAD_BALANCER", re.compile(r"^arn:aws:elasticloadbalancing:[a-z0-9-]+:\d{12}:loadbalancer/app/[A-Za-z0-9-]+/[0-9a-f]+$")),
    ("GLOBAL_ACCELERATOR", re.compile(r"^arn:aws:globalaccelerator::\d{12}:accelerator/[0-9a-f-]+$")),
]
_ROLE_RE = re.compile(r"^arn:aws:iam::\d{12}:role/[\w+=,.@/-]+$")
_HC_RE = re.compile(r"^arn:aws:route53:::healthcheck/[0-9a-f-]+$")
_LIMIT = 1000


class _Err(Exception):
    def __init__(self, code, msg, status=400):
        self.code, self.msg, self.status = code, msg, status


def _json(doc):
    return {"status": 200, "headers": {"content-type": "application/x-amz-json-1.1", "x-amzn-requestid": "vyomi-shield"}, "body": json.dumps(doc).encode()}


def _fail(code, msg, status=400):
    return {"status": status, "headers": {"content-type": "application/x-amz-json-1.1", "x-amzn-errortype": code, "x-amzn-requestid": "vyomi-shield"},
            "body": json.dumps({"__type": code, "message": msg, "Message": msg}).encode()}


def _st(store) -> dict:
    s = store.account.setdefault("shield", {})
    s.setdefault("prot", {})
    s.setdefault("groups", {})
    s.setdefault("tags", {})
    s.setdefault("contacts", [])
    s.setdefault("drt", {"RoleArn": None, "LogBucketList": []})
    s.setdefault("offset", 0)
    return s


def _now(st):
    return time.time() + st["offset"]


def _sub(st):
    """The subscription record, with the lazy end-of-term AutoRenew roll."""
    s = st.get("sub")
    if s and _now(st) >= s["EndTime"]:
        if s["AutoRenew"] == "ENABLED":
            s["StartTime"], s["EndTime"] = s["EndTime"], s["EndTime"] + s["TimeCommitmentInSeconds"]
        else:
            st["sub"] = s = None
    return s


def _need_sub(st):
    if not _sub(st):
        raise _Err("InvalidOperationException", "Operation not allowed: this account has no active Shield Advanced subscription.")


def _rtype(arn):
    if not isinstance(arn, str):
        raise _Err("InvalidParameterException", "ResourceArn is required.")
    # application load balancer ARNs also match the classic pattern prefix, so test the most specific first
    for t, rx in reversed(_RES_TYPES):
        if rx.match(arn):
            return t
    raise _Err("InvalidResourceException", f"Resource {arn} is not a supported Shield Advanced resource type.")


def _tag_in(raw):
    out = {}
    for t in raw or []:
        k = t.get("Key")
        if not isinstance(k, str) or not k or len(k) > 128 or (t.get("Value") is not None and len(str(t["Value"])) > 256):
            raise _Err("InvalidParameterException", "Tag keys are 1-128 characters and values at most 256.")
        out[k] = t.get("Value", "")
    return out


def _tags_out(st, arn):
    return [{"Key": k, "Value": v} for k, v in st["tags"].get(arn, {}).items()]


def _limits():
    return {"ProtectionLimits": {"ProtectedResourceTypeLimits": [{"Type": t, "Max": _LIMIT} for t, _ in _RES_TYPES]},
            "ProtectionGroupLimits": {"MaxProtectionGroups": 100, "PatternTypeLimits": {"ArbitraryPatternLimits": {"MaxMembers": 10000}}}}


def _sub_view(st, s):
    return {"StartTime": s["StartTime"], "EndTime": s["EndTime"], "TimeCommitmentInSeconds": s["TimeCommitmentInSeconds"], "AutoRenew": s["AutoRenew"],
            "Limits": [{"Type": t, "Max": _LIMIT} for t, _ in _RES_TYPES], "ProactiveEngagementStatus": s["ProactiveEngagementStatus"],
            "SubscriptionLimits": _limits(), "SubscriptionArn": f"arn:aws:shield::{_ACCOUNT}:subscription/{s['id']}"}


def _prot_view(pr):
    d = {"Id": pr["Id"], "Name": pr["Name"], "ResourceArn": pr["ResourceArn"], "HealthCheckIds": pr["HealthCheckIds"],
         "ProtectionArn": f"arn:aws:shield::{_ACCOUNT}:protection/{pr['Id']}"}
    if pr.get("AppLayer"):
        d["ApplicationLayerAutomaticResponseConfiguration"] = pr["AppLayer"]
    return d


def _group_view(g):
    d = {"ProtectionGroupId": g["ProtectionGroupId"], "Aggregation": g["Aggregation"], "Pattern": g["Pattern"], "Members": g["Members"],
         "ProtectionGroupArn": f"arn:aws:shield::{_ACCOUNT}:protection-group/{g['ProtectionGroupId']}"}
    if g.get("ResourceType"):
        d["ResourceType"] = g["ResourceType"]
    return d


def _paginate(items, p):
    n = p.get("MaxResults") or 20
    if not isinstance(n, int) or not 1 <= n <= 10000:
        raise _Err("InvalidParameterException", "MaxResults must be between 1 and 10000.")
    try:
        start = int(p.get("NextToken") or 0)
    except ValueError:
        raise _Err("InvalidPaginationTokenException", "NextToken is not valid.")
    return items[start:start + n], (str(start + n) if start + n < len(items) else None)


def _get_prot(st, p):
    if p.get("ProtectionId"):
        pr = st["prot"].get(p["ProtectionId"])
    elif p.get("ResourceArn"):
        pr = next((x for x in st["prot"].values() if x["ResourceArn"] == p["ResourceArn"]), None)
    else:
        raise _Err("InvalidParameterException", "Either ProtectionId or ResourceArn is required.")
    if not pr:
        raise _Err("ResourceNotFoundException", "The protection does not exist.")
    return pr


def _arn_target(st, arn):
    for pr in st["prot"].values():
        if arn == f"arn:aws:shield::{_ACCOUNT}:protection/{pr['Id']}":
            return arn
    for g in st["groups"].values():
        if arn == _group_view(g)["ProtectionGroupArn"]:
            return arn
    raise _Err("ResourceNotFoundException", f"Resource {arn} does not exist.")


def handle_op(st, op, p):
    now = _now(st)
    if op == "GetSubscriptionState":
        return {"SubscriptionState": "ACTIVE" if _sub(st) else "INACTIVE"}
    if op == "CreateSubscription":
        if _sub(st):
            raise _Err("ResourceAlreadyExistsException", "The account already has a Shield Advanced subscription.")
        st["sub"] = {"id": str(uuid.uuid4()), "StartTime": now, "EndTime": now + _YEAR, "TimeCommitmentInSeconds": int(_YEAR), "AutoRenew": "ENABLED",
                     "ProactiveEngagementStatus": "DISABLED"}
        return {}
    if op == "DescribeSubscription":
        s = _sub(st)
        if not s:
            raise _Err("ResourceNotFoundException", "The subscription does not exist.")
        return {"Subscription": _sub_view(st, s)}
    if op == "UpdateSubscription":
        _need_sub(st)
        ar = p.get("AutoRenew")
        if ar is not None:
            if ar not in ("ENABLED", "DISABLED"):
                raise _Err("InvalidParameterException", "AutoRenew must be ENABLED or DISABLED.")
            st["sub"]["AutoRenew"] = ar
        return {}
    if op == "DeleteSubscription":
        s = _sub(st)
        if not s:
            raise _Err("ResourceNotFoundException", "The subscription does not exist.")
        raise _Err("LockedSubscriptionException", "You cannot delete the subscription during its commitment period.")
    if op == "VyomiAdvanceTime":      # Vyomi-only: move the account clock (commitment end, auto-renew)
        d = p.get("Days")
        if not isinstance(d, (int, float)) or d < 0:
            raise _Err("InvalidParameterException", "Days must be a non-negative number.")
        st["offset"] += d * _DAY
        _sub(st)
        return {}
    if op == "VyomiEndSubscription":       # Vyomi-only: lapse the subscription (AutoRenew disabled + term elapsed) for tests
        s = st.get("sub")
        if not s:
            raise _Err("ResourceNotFoundException", "The subscription does not exist.")
        st["sub"] = None
        return {}
    if op == "CreateProtection":
        _need_sub(st)
        name, arn = p.get("Name"), p.get("ResourceArn")
        if not isinstance(name, str) or not 1 <= len(name) <= 128 or not re.match(r"^[ \w.=+@/-]+$", name):
            raise _Err("InvalidParameterException", "Name is required (1-128 characters).")
        _rtype(arn)
        if any(x["ResourceArn"] == arn for x in st["prot"].values()):
            raise _Err("ResourceAlreadyExistsException", "The resource is already protected.")
        if len(st["prot"]) >= _LIMIT:
            raise _Err("LimitsExceededException", "The protection limit has been reached.")
        tags = _tag_in(p.get("Tags"))
        pid = str(uuid.uuid4())
        st["prot"][pid] = {"Id": pid, "Name": name, "ResourceArn": arn, "HealthCheckIds": []}
        if tags:
            st["tags"][f"arn:aws:shield::{_ACCOUNT}:protection/{pid}"] = tags
        return {"ProtectionId": pid}
    if op == "DescribeProtection":
        return {"Protection": _prot_view(_get_prot(st, p))}
    if op == "ListProtections":
        f = p.get("InclusionFilters") or {}
        items = list(st["prot"].values())
        if f.get("ResourceArns"):
            items = [x for x in items if x["ResourceArn"] in f["ResourceArns"]]
        if f.get("ProtectionNames"):
            items = [x for x in items if x["Name"] in f["ProtectionNames"]]
        if f.get("ResourceTypes"):
            items = [x for x in items if _rtype(x["ResourceArn"]) in f["ResourceTypes"]]
        page, nxt = _paginate(items, p)
        out = {"Protections": [_prot_view(x) for x in page]}
        if nxt:
            out["NextToken"] = nxt
        return out
    if op == "DeleteProtection":
        pr = st["prot"].get(p.get("ProtectionId"))
        if not pr:
            raise _Err("ResourceNotFoundException", "The protection does not exist.")
        del st["prot"][pr["Id"]]
        st["tags"].pop(f"arn:aws:shield::{_ACCOUNT}:protection/{pr['Id']}", None)
        for g in st["groups"].values():
            if pr["ResourceArn"] in g["Members"]:
                g["Members"].remove(pr["ResourceArn"])
        return {}
    if op in ("AssociateHealthCheck", "DisassociateHealthCheck"):
        pr = st["prot"].get(p.get("ProtectionId"))
        if not pr:
            raise _Err("ResourceNotFoundException", "The protection does not exist.")
        hc = p.get("HealthCheckArn")
        if not isinstance(hc, str) or not _HC_RE.match(hc):
            raise _Err("InvalidParameterException", "HealthCheckArn must be a Route 53 health check ARN.")
        hid = hc.rsplit("/", 1)[1]
        if op == "AssociateHealthCheck":
            if len(pr["HealthCheckIds"]) >= 1 and hid not in pr["HealthCheckIds"]:
                raise _Err("LimitsExceededException", "A protection supports one associated health check.")
            if hid not in pr["HealthCheckIds"]:
                pr["HealthCheckIds"].append(hid)
        elif hid in pr["HealthCheckIds"]:
            pr["HealthCheckIds"].remove(hid)
        else:
            raise _Err("ResourceNotFoundException", "The health check is not associated with the protection.")
        return {}
    if op in ("EnableApplicationLayerAutomaticResponse", "DisableApplicationLayerAutomaticResponse", "UpdateApplicationLayerAutomaticResponse"):
        arn = p.get("ResourceArn")
        pr = next((x for x in st["prot"].values() if x["ResourceArn"] == arn), None)
        if not pr:
            raise _Err("ResourceNotFoundException", "The resource is not protected.")
        if _rtype(arn) not in ("CLOUDFRONT_DISTRIBUTION", "APPLICATION_LOAD_BALANCER"):
            raise _Err("InvalidResourceException", "Automatic application layer response needs a CloudFront distribution or application load balancer.")
        if op.startswith("Disable"):
            pr.pop("AppLayer", None)
        else:
            act = (p.get("Action") or {})
            if not (("Block" in act) ^ ("Count" in act)):
                raise _Err("InvalidParameterException", "Action must contain exactly one of Block or Count.")
            if op.startswith("Update") and not pr.get("AppLayer"):
                raise _Err("InvalidOperationException", "Automatic application layer response is not enabled for the resource.")
            pr["AppLayer"] = {"Status": "ENABLED", "Action": act}
        return {}
    if op == "CreateProtectionGroup":
        _need_sub(st)
        gid, agg, pat = p.get("ProtectionGroupId"), p.get("Aggregation"), p.get("Pattern")
        if not isinstance(gid, str) or not re.match(r"^[\w-]{1,36}$", gid):
            raise _Err("InvalidParameterException", "ProtectionGroupId must be 1-36 word characters or dashes.")
        if agg not in ("SUM", "MEAN", "MAX") or pat not in ("ALL", "ARBITRARY", "BY_RESOURCE_TYPE"):
            raise _Err("InvalidParameterException", "Aggregation must be SUM/MEAN/MAX and Pattern ALL/ARBITRARY/BY_RESOURCE_TYPE.")
        if gid in st["groups"]:
            raise _Err("ResourceAlreadyExistsException", "A protection group with this id exists.")
        rt = p.get("ResourceType")
        mem = list(p.get("Members") or [])
        if pat == "BY_RESOURCE_TYPE" and rt not in [t for t, _ in _RES_TYPES]:
            raise _Err("InvalidParameterException", "ResourceType is required for BY_RESOURCE_TYPE.")
        if pat == "ARBITRARY" and not mem:
            raise _Err("InvalidParameterException", "Members is required for ARBITRARY.")
        if pat != "ARBITRARY" and mem:
            raise _Err("InvalidParameterException", "Members is only valid for ARBITRARY.")
        for m in mem:
            _rtype(m)
        st["groups"][gid] = {"ProtectionGroupId": gid, "Aggregation": agg, "Pattern": pat, "Members": mem, **({"ResourceType": rt} if pat == "BY_RESOURCE_TYPE" else {})}
        tags = _tag_in(p.get("Tags"))
        if tags:
            st["tags"][_group_view(st["groups"][gid])["ProtectionGroupArn"]] = tags
        return {}
    if op in ("DescribeProtectionGroup", "UpdateProtectionGroup", "DeleteProtectionGroup", "ListResourcesInProtectionGroup"):
        g = st["groups"].get(p.get("ProtectionGroupId"))
        if not g:
            raise _Err("ResourceNotFoundException", "The protection group does not exist.")
        if op == "DescribeProtectionGroup":
            return {"ProtectionGroup": _group_view(g)}
        if op == "DeleteProtectionGroup":
            del st["groups"][g["ProtectionGroupId"]]
            st["tags"].pop(_group_view(g)["ProtectionGroupArn"], None)
            return {}
        if op == "ListResourcesInProtectionGroup":
            if g["Pattern"] == "ARBITRARY":
                ids = list(g["Members"])
            else:
                ids = [x["ResourceArn"] for x in st["prot"].values() if g["Pattern"] == "ALL" or _rtype(x["ResourceArn"]) == g.get("ResourceType")]
            page, nxt = _paginate(ids, p)
            return {"ResourceArns": page, **({"NextToken": nxt} if nxt else {})}
        agg, pat = p.get("Aggregation"), p.get("Pattern")
        if agg not in ("SUM", "MEAN", "MAX") or pat not in ("ALL", "ARBITRARY", "BY_RESOURCE_TYPE"):
            raise _Err("InvalidParameterException", "Aggregation and Pattern are required.")
        g.update({"Aggregation": agg, "Pattern": pat, "Members": list(p.get("Members") or [])})
        if pat == "BY_RESOURCE_TYPE":
            g["ResourceType"] = p.get("ResourceType")
        else:
            g.pop("ResourceType", None)
        return {}
    if op == "ListProtectionGroups":
        f = p.get("InclusionFilters") or {}
        items = list(st["groups"].values())
        if f.get("Patterns"):
            items = [g for g in items if g["Pattern"] in f["Patterns"]]
        if f.get("ResourceTypes"):
            items = [g for g in items if g.get("ResourceType") in f["ResourceTypes"]]
        if f.get("Aggregations"):
            items = [g for g in items if g["Aggregation"] in f["Aggregations"]]
        page, nxt = _paginate(items, p)
        return {"ProtectionGroups": [_group_view(g) for g in page], **({"NextToken": nxt} if nxt else {})}
    if op == "ListAttacks":
        return {"AttackSummaries": []}
    if op == "DescribeAttack":
        if not p.get("AttackId"):
            raise _Err("InvalidParameterException", "AttackId is required.")
        raise _Err("ResourceNotFoundException", f"Attack {p['AttackId']} does not exist.")
    if op == "DescribeAttackStatistics":
        return {"TimeRange": {"FromInclusive": now - 365 * _DAY, "ToExclusive": now}, "DataItems": [{"AttackVolume": {}, "AttackCount": 0}]}
    if op == "AssociateDRTRole":
        _need_sub(st)
        if not isinstance(p.get("RoleArn"), str) or not _ROLE_RE.match(p["RoleArn"]):
            raise _Err("InvalidParameterException", "RoleArn must be an IAM role ARN.")
        st["drt"]["RoleArn"] = p["RoleArn"]
        return {}
    if op == "DisassociateDRTRole":
        _need_sub(st)
        st["drt"]["RoleArn"] = None
        return {}
    if op == "AssociateDRTLogBucket":
        _need_sub(st)
        b = p.get("LogBucket")
        if not isinstance(b, str) or not re.match(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$", b):
            raise _Err("InvalidParameterException", "LogBucket must be a valid S3 bucket name.")
        if len(st["drt"]["LogBucketList"]) >= 10:
            raise _Err("LimitsExceededException", "At most 10 log buckets can be associated.")
        if b not in st["drt"]["LogBucketList"]:
            st["drt"]["LogBucketList"].append(b)
        return {}
    if op == "DisassociateDRTLogBucket":
        _need_sub(st)
        b = p.get("LogBucket")
        if b not in st["drt"]["LogBucketList"]:
            raise _Err("ResourceNotFoundException", "The log bucket is not associated.")
        st["drt"]["LogBucketList"].remove(b)
        return {}
    if op == "DescribeDRTAccess":
        d = {k: v for k, v in st["drt"].items() if v}
        return d
    if op in ("AssociateProactiveEngagementDetails", "UpdateEmergencyContactSettings"):
        if op.startswith("Associate"):
            _need_sub(st)
        lst = p.get("EmergencyContactList")
        if not isinstance(lst, list) or not 1 <= len(lst) <= 10:
            raise _Err("InvalidParameterException", "EmergencyContactList must have 1-10 contacts.")
        for c in lst:
            if not isinstance(c.get("EmailAddress"), str) or not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", c["EmailAddress"]):
                raise _Err("InvalidParameterException", "Each contact needs a valid EmailAddress.")
        st["contacts"] = [{k: v for k, v in c.items() if k in ("EmailAddress", "PhoneNumber", "ContactNotes")} for c in lst]
        return {}
    if op == "DescribeEmergencyContactSettings":
        return {"EmergencyContactList": st["contacts"]}
    if op in ("EnableProactiveEngagement", "DisableProactiveEngagement"):
        _need_sub(st)
        if op.startswith("Enable"):
            if not st["contacts"]:
                raise _Err("InvalidOperationException", "Emergency contacts are required to enable proactive engagement.")
            st["sub"]["ProactiveEngagementStatus"] = "ENABLED"
        else:
            st["sub"]["ProactiveEngagementStatus"] = "DISABLED"
        return {}
    if op in ("TagResource", "UntagResource", "ListTagsForResource"):
        arn = _arn_target(st, p.get("ResourceARN"))
        if op == "ListTagsForResource":
            return {"Tags": _tags_out(st, arn)}
        if op == "TagResource":
            new = _tag_in(p.get("Tags"))
            cur = {**st["tags"].get(arn, {}), **new}
            if len(cur) > 50:
                raise _Err("InvalidParameterException", "A resource can have at most 50 tags.")
            st["tags"][arn] = cur
        else:
            for k in p.get("TagKeys") or []:
                st["tags"].get(arn, {}).pop(k, None)
        return {}
    raise _Err("InvalidOperationException", f"Unknown operation {op}.")


def handle(store, target: str, body: bytes):
    op = (target or "").split(".", 1)[-1]
    try:
        p = json.loads(body) if body else {}
        if not isinstance(p, dict):
            raise ValueError
    except ValueError:
        return _fail("InvalidParameterException", "The request body must be a JSON object.")
    st = _st(store)
    try:
        out = handle_op(st, op, p)
    except _Err as e:
        return _fail(e.code, e.msg, e.status)
    store.persist()
    return _json(out)
