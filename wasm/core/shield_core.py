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
  * Attacks: there is no real traffic and no detection. Without a simulated attack ListAttacks / DescribeAttackStatistics return empty/zero
    data and DescribeAttack of an unknown id is AccessDeniedException (the model has no not-found code: AWS reports an unknown or foreign
    AttackId as AccessDenied). The Vyomi-only VyomiSimulateAttack op (needs a subscription and a protected resource) records an attack
    event - clearly labelled simulated: documentation-range (RFC 5737) source addresses, private-use ASNs, a VyomiSimulatedMitigation - and
    ListAttacks / DescribeAttack / DescribeAttackStatistics then return the real structured shapes for it (summaries with vectors,
    SubResources, SummarizedCounters, AttackProperties with TopContributors, AttackVolume maxima). VyomiClearAttacks removes them.
  * DRT / proactive engagement: Associate/DisassociateDRTRole and DRTLogBucket, DescribeDRTAccess, emergency contacts, Enable/Disable
    ProactiveEngagement (needs contacts), all gated on an active subscription like the real service.
  * Tags on protections and protection groups.

Error codes are checked against the botocore service model (test_acm_shield_core.py, run where botocore is installed): every code a
real operation can return is in that operation's modeled error list.

Honest limits: counter names/units of simulated attacks follow the documented shapes but their exact AWS strings are unverified; protected resource ARNs are format-checked, not looked up in the other service models; no DDoS mitigation, attack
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
    s.setdefault("attacks", [])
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


# Operations whose modeled errors do not include InvalidOperationException: without a subscription they answer ResourceNotFoundException.
_NO_INVALID_OP = {"CreateProtectionGroup", "UpdateSubscription"}


def _need_sub(st, op=None):
    if not _sub(st):
        if op in _NO_INVALID_OP:
            raise _Err("ResourceNotFoundException", "The subscription does not exist.")
        raise _Err("InvalidOperationException", "Operation not allowed: this account has no active Shield Advanced subscription.")


def _rtype(arn):
    if not isinstance(arn, str):
        raise _Err("InvalidParameterException", "ResourceArn is required.")
    # application load balancer ARNs also match the classic pattern prefix, so test the most specific first
    for t, rx in reversed(_RES_TYPES):
        if rx.match(arn):
            return t
    raise _Err("InvalidResourceException", f"Resource {arn} is not a supported Shield Advanced resource type.")


def _members_ok(mem):
    for m in mem:
        try:
            _rtype(m)
        except _Err:
            raise _Err("InvalidParameterException", f"Member {m} is not a supported Shield Advanced resource type.")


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


def _paginate(items, p, bad_max_code="InvalidPaginationTokenException"):
    """The List* models allow InvalidParameterException only on ListAttacks; elsewhere an out-of-range MaxResults is reported with the
    pagination error (real servers validate it before the call, SDKs refuse it client-side)."""
    n = p.get("MaxResults") or 20
    if not isinstance(n, int) or not 1 <= n <= 10000:
        raise _Err(bad_max_code, "MaxResults must be between 1 and 10000.")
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


# ── simulated attacks (Vyomi-only hook; no traffic exists) ──────────────────────────
_NET_VECTORS = ["SYN_FLOOD", "UDP_TRAFFIC", "UDP_FRAGMENT", "GENERIC_UDP_REFLECTION", "DNS_REFLECTION", "NTP_REFLECTION", "SSDP_REFLECTION"]
_APP_VECTORS = ["HTTP_REQUEST_FLOOD"]


_CW = [None]   # CloudWatch store the simulated-attack metrics are published to (bound by the router)
_SAMPLES = 24  # data points per attack: the same N the DescribeAttack counters report


def bind_cloudwatch(cw_store):
    _CW[0] = cw_store


def _publish_attack(st, a, upto):
    """AWS/DDoSProtection DDoSDetected + DDoSAttackBitsPerSecond / PacketsPerSecond / RequestsPerSecond (dimension ResourceArn) for a SIMULATED attack, derived
    from the attack record only (the same peaks the DescribeAttack counters report: first sample = peak, the rest sized so the average is 62 percent of the
    peak). Points are published up to ``upto`` (an ongoing attack publishes the remainder when it ends)."""
    cw_store = _CW[0]
    if cw_store is None:
        return
    try:
        from core import cloudwatch_core as _cw
        start = float(a["StartTime"])
        end = float(a.get("EndTime") if a.get("EndTime") is not None else a.get("_endsAt", start))
        dims = [{"Name": "ResourceArn", "Value": a["ResourceArn"]}]
        rest = (0.62 * _SAMPLES - 1) / (_SAMPLES - 1)
        for i in range(a.get("_pub", 0), _SAMPLES):
            t = start + (end - start) * i / _SAMPLES
            if t > upto:
                break
            f = 1.0 if i == 0 else rest
            _cw.ingest_internal_metric(cw_store, "AWS/DDoSProtection", "DDoSDetected", dims, 1.0, unit="Count", ts=t)
            for name, key, unit in (("DDoSAttackBitsPerSecond", "bps", "Bits/Second"), ("DDoSAttackPacketsPerSecond", "pps", "Count/Second"),
                                    ("DDoSAttackRequestsPerSecond", "rps", "Count/Second")):
                if a["Peak"][key]:
                    _cw.ingest_internal_metric(cw_store, "AWS/DDoSProtection", name, dims, a["Peak"][key] * f, unit=unit, ts=t)
            a["_pub"] = i + 1
    except Exception:
        pass


def _attack_tick(st, a):
    if a.get("Ongoing") and _now(st) >= a["_endsAt"]:
        a["Ongoing"] = False
        a["EndTime"] = a["_endsAt"]
    _publish_attack(st, a, min(_now(st), a["EndTime"] if a.get("EndTime") is not None else a.get("_endsAt", _now(st))))
    return a


def _simulate_attack(st, p, now):
    _need_sub(st)
    arn = p.get("ResourceArn")
    if not isinstance(arn, str):
        raise _Err("InvalidParameterException", "ResourceArn is required.")
    pr = next((x for x in st["prot"].values() if x["ResourceArn"] == arn), None)
    if not pr:
        raise _Err("ResourceNotFoundException", "Shield Advanced reports attacks only for protected resources: the resource is not protected.")
    rtype = _rtype(arn)
    app_layer = rtype in ("CLOUDFRONT_DISTRIBUTION", "APPLICATION_LOAD_BALANCER")
    vec = p.get("Vector") or ("HTTP_REQUEST_FLOOD" if app_layer else "SYN_FLOOD")
    if vec not in _NET_VECTORS + _APP_VECTORS or (vec in _APP_VECTORS and not app_layer):
        raise _Err("InvalidParameterException", f"Vector {vec} is not valid for {rtype}.")
    dur = p.get("DurationSeconds", 1800)
    if not isinstance(dur, (int, float)) or dur < 0:
        raise _Err("InvalidParameterException", "DurationSeconds must be a non-negative number.")
    ongoing = bool(p.get("Ongoing"))
    start = p.get("StartTime") if isinstance(p.get("StartTime"), (int, float)) else (now - 120 if ongoing else now - dur - 60)
    peaks = {"bps": float(p.get("PeakBitsPerSecond", 0 if vec in _APP_VECTORS else 2.4e9)),
             "pps": float(p.get("PeakPacketsPerSecond", 0 if vec in _APP_VECTORS else 1.2e6)),
             "rps": float(p.get("PeakRequestsPerSecond", 52000 if vec in _APP_VECTORS else 0))}
    if any(v < 0 for v in peaks.values()):
        raise _Err("InvalidParameterException", "Peak values must be non-negative.")
    aid = str(uuid.uuid4())
    seed = int(uuid.UUID(aid).int % 200) + 1
    a = {"AttackId": aid, "ResourceArn": arn, "ResourceType": rtype, "Vector": vec, "StartTime": start, "Peak": peaks, "Ongoing": ongoing,
         "Layer": "APPLICATION" if vec in _APP_VECTORS else "NETWORK", "Seed": seed, "Duration": dur, "Simulated": True}
    if ongoing:
        a["_endsAt"] = start + max(dur, 1)
        if a["_endsAt"] <= now:
            a["_endsAt"] = now + 600
    else:
        a["EndTime"] = start + dur
    st["attacks"].append(a)
    del st["attacks"][:-500]
    _attack_tick(st, a)
    return {"AttackId": aid, "Simulated": True, "Note": "Vyomi-simulated attack event: no traffic was observed or mitigated."}


def _attack_summary(a):
    d = {"AttackId": a["AttackId"], "ResourceArn": a["ResourceArn"], "StartTime": a["StartTime"], "AttackVectors": [{"VectorType": a["Vector"]}],
         "VyomiSimulated": True}
    if a.get("EndTime") is not None and not a.get("Ongoing"):
        d["EndTime"] = a["EndTime"]
    return d


def _counter(name, unit, peak, n=24):
    return {"Name": name, "Max": peak, "Average": round(peak * 0.62, 2), "Sum": round(peak * 0.62 * n, 2), "N": n, "Unit": unit}


def _attack_detail(a):
    pk, seed = a["Peak"], a["Seed"]
    counters = []
    if pk["bps"]:
        counters.append(_counter("ATTACK_BPS", "BPS", pk["bps"]))
    if pk["pps"]:
        counters.append(_counter("ATTACK_PPS", "PPS", pk["pps"]))
    if pk["rps"]:
        counters.append(_counter("ATTACK_REQUESTS_PER_SECOND", "RPS", pk["rps"]))
    srcs = [{"Name": f"192.0.2.{(seed + i) % 250 + 1}", "Value": 40 - i * 7} for i in range(3)] + [{"Name": f"198.51.100.{(seed * 3 + i) % 250 + 1}", "Value": 9 - i} for i in range(2)]
    props = [{"AttackLayer": a["Layer"], "AttackPropertyIdentifier": "SOURCE_IP_ADDRESS", "TopContributors": srcs,
              "Unit": "REQUESTS" if a["Layer"] == "APPLICATION" else "PACKETS", "Total": int(sum(c["Value"] for c in srcs) * 1000)},
             {"AttackLayer": a["Layer"], "AttackPropertyIdentifier": "SOURCE_ASN",
              "TopContributors": [{"Name": str(64496 + (seed + i) % 16), "Value": 50 - i * 15} for i in range(3)],
              "Unit": "REQUESTS" if a["Layer"] == "APPLICATION" else "PACKETS", "Total": 100000}]
    if a["Layer"] == "APPLICATION":
        props += [{"AttackLayer": "APPLICATION", "AttackPropertyIdentifier": "DESTINATION_URL", "TopContributors": [{"Name": "/", "Value": 80}, {"Name": "/login", "Value": 20}],
                   "Unit": "REQUESTS", "Total": 100000},
                  {"AttackLayer": "APPLICATION", "AttackPropertyIdentifier": "SOURCE_USER_AGENT", "TopContributors": [{"Name": "vyomi-simulated-agent/1.0", "Value": 100}],
                   "Unit": "REQUESTS", "Total": 100000}]
        sub = {"Type": "URL", "Id": "/", "AttackVectors": [{"VectorType": a["Vector"], "VectorCounters": [c for c in counters]}], "Counters": counters}
    else:
        sub = {"Type": "IP", "Id": f"203.0.113.{seed}", "AttackVectors": [{"VectorType": a["Vector"], "VectorCounters": [c for c in counters]}], "Counters": counters}
    d = {"AttackId": a["AttackId"], "ResourceArn": a["ResourceArn"], "SubResources": [sub], "StartTime": a["StartTime"], "AttackCounters": counters,
         "AttackProperties": props, "Mitigations": [{"MitigationName": "VyomiSimulatedMitigation"}], "VyomiSimulated": True,
         "VyomiNote": "Simulated attack event created by VyomiSimulateAttack: Vyomi observes no traffic and has no attack feed."}
    if a.get("EndTime") is not None and not a.get("Ongoing"):
        d["EndTime"] = a["EndTime"]
    return d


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
        _need_sub(st, op)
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
            raise _Err("InvalidOperationException", "Automatic application layer response needs a CloudFront distribution or application load balancer.")
        if op.startswith("Disable"):
            if not pr.get("AppLayer"):
                raise _Err("InvalidOperationException", "Automatic application layer response is not enabled for the resource.")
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
        _need_sub(st, op)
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
        _members_ok(mem)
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
        mem = list(p.get("Members") or [])
        if pat == "BY_RESOURCE_TYPE" and p.get("ResourceType") not in [t for t, _ in _RES_TYPES]:
            raise _Err("InvalidParameterException", "ResourceType is required for BY_RESOURCE_TYPE.")
        if pat == "ARBITRARY" and not mem:
            raise _Err("InvalidParameterException", "Members is required for ARBITRARY.")
        if pat != "ARBITRARY" and mem:
            raise _Err("InvalidParameterException", "Members is only valid for ARBITRARY.")
        _members_ok(mem)
        g.update({"Aggregation": agg, "Pattern": pat, "Members": mem})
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
        f_res = p.get("ResourceArns") or []
        items = sorted((_attack_tick(st, a) for a in st["attacks"]), key=lambda a: -a["StartTime"])
        if f_res:
            items = [a for a in items if a["ResourceArn"] in f_res]
        for fld, key in (("StartTime", "StartTime"), ("EndTime", "EndTime")):
            r = p.get(fld) or {}
            if r.get("FromInclusive") is not None:
                items = [a for a in items if a.get(key) is not None and a[key] >= r["FromInclusive"]]
            if r.get("ToExclusive") is not None:
                items = [a for a in items if a.get(key) is not None and a[key] < r["ToExclusive"]]
        page, nxt = _paginate(items, p, "InvalidParameterException")
        return {"AttackSummaries": [_attack_summary(a) for a in page], "VyomiSimulated": True, **({"NextToken": nxt} if nxt else {})}
    if op == "DescribeAttack":
        a = next((x for x in st["attacks"] if x["AttackId"] == p.get("AttackId")), None)
        if not a:
            raise _Err("AccessDeniedException", f"Attack {p.get('AttackId')} does not exist or you do not have access to it.")
        return {"Attack": _attack_detail(_attack_tick(st, a))}
    if op == "DescribeAttackStatistics":
        items = [_attack_tick(st, a) for a in st["attacks"]]
        vol = {"BitsPerSecond": {"Max": max([a["Peak"]["bps"] for a in items], default=0.0)},
               "PacketsPerSecond": {"Max": max([a["Peak"]["pps"] for a in items], default=0.0)},
               "RequestsPerSecond": {"Max": max([a["Peak"]["rps"] for a in items], default=0.0)}}
        return {"TimeRange": {"FromInclusive": now - 365 * _DAY, "ToExclusive": now},
                "DataItems": [{"AttackVolume": vol, "AttackCount": len(items)}], "VyomiSimulated": True}
    if op == "VyomiSimulateAttack":
        return _simulate_attack(st, p, now)
    if op == "VyomiClearAttacks":
        n = len(st["attacks"])
        st["attacks"] = []
        return {"Removed": n}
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
        if not st["drt"]["RoleArn"]:
            raise _Err("NoAssociatedRoleException", "Associate a DRT role before associating log buckets.")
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
        if not st["drt"]["RoleArn"]:
            raise _Err("NoAssociatedRoleException", "There is no DRT role associated with the account.")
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
    raise _Err("UnknownOperationException", f"Unknown operation {op}.")


def handle(store, target: str, body: bytes):
    op = (target or "").split(".", 1)[-1]
    try:
        p = json.loads(body) if body else {}
        if not isinstance(p, dict):
            raise ValueError
    except ValueError:
        return _fail("SerializationException", "The request body must be a JSON object.")
    st = _st(store)
    try:
        out = handle_op(st, op, p)
    except _Err as e:
        return _fail(e.code, e.msg, e.status)
    store.persist()
    return _json(out)
