# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""Amazon Security Lake (rest-json, SigV4 signing name ``securitylake``, regional) - substrate-independent.

State lives in ``store.account["securitylake"]`` of the S3 ObjectStore (persisted with the buckets, carried by Nano's generic store snapshot).

  * Data lakes per Region (CreateDataLake / UpdateDataLake / ListDataLakes / DeleteDataLake): each CreateDataLake creates a real bucket in the
    simulator S3 (``aws-security-data-lake-<region>-<id>``), with the encryption / lifecycle / replication settings stored and echoed.
  * AWS log sources (CreateAwsLogSource / DeleteAwsLogSource: ROUTE53, VPC_FLOW, SH_FINDINGS, CLOUD_TRAIL_MGMT, LAMBDA_EXECUTION, S3_DATA,
    EKS_AUDIT, WAF), custom log sources (CreateCustomLogSource / DeleteCustomLogSource with the provider location + a Glue-shaped
    crawler/database/table attribute set), ListLogSources and GetDataLakeSources with per-account collection status.
  * Subscribers (S3 / Lake Formation access, source subscriptions, notification config, tags), delegated administrator, organization
    configuration, exception subscription and the (empty) exception list.
  * Normalised data (the part that makes it a lake rather than a registry): ``ingest()`` turns what the simulator really holds into OCSF
    records and writes them to the lake bucket in the real layout
    ``aws/<SOURCE>/<version>/region=<r>/accountId=<a>/eventDay=<YYYYMMDD>/<id>.gz.parquet`` (custom: ``ext/<name>/...``).
      CLOUD_TRAIL_MGMT 2.0  -> OCSF 1.1.0 API Activity (6003) from the CloudTrail LookupEvents ring (core/cloudtrail_events_core)
      SH_FINDINGS      1.0  -> OCSF 1.0.0-rc.2 Security Finding (2001) from the Security Hub ASFF findings (core/secscan_core)
      VPC_FLOW         2.0  -> OCSF 1.1.0 Network Activity (4001) from VPC flow log lines (see below)
    Vyomi-only calls: ``POST /vyomi/securitylake/ingest`` (pull the simulator sources now), ``POST /vyomi/securitylake/records`` (submit
    source-native records: VPC flow lines for VPC_FLOW, OCSF documents for a custom source) and ``POST /vyomi/securitylake/query``
    (read back the stored objects and sample rows).

Honest limits: the simulator generates no network traffic, so VPC_FLOW (and ROUTE53 / LAMBDA_EXECUTION / S3_DATA / EKS_AUDIT / WAF) hold
data only for records submitted through the Vyomi records call. The Parquet bytes come from the platform writer hook (pyarrow on the
appliance); where only an asynchronous or no writer exists (Nano, no pyarrow) the same rows are stored as JSON lines (``.json``). The
Parquet schema is flat: top-level OCSF scalars are typed columns, nested OCSF objects are JSON strings (not Parquet structs). Lake
Formation sharing, Glue crawling, Athena and subscriber notification delivery are not simulated (an SQS/HTTPS notification config is stored and
an endpoint is returned; nothing is delivered). Deleting a data lake leaves its S3 bucket in place. NO fastapi/boto3.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import re
import time
import uuid

_ACCOUNT = "123456789012"
_AWS_SOURCES = {"ROUTE53": "2.0", "VPC_FLOW": "2.0", "SH_FINDINGS": "1.0", "CLOUD_TRAIL_MGMT": "2.0", "LAMBDA_EXECUTION": "2.0", "S3_DATA": "2.0",
                "EKS_AUDIT": "2.0", "WAF": "1.0"}
_REGION_RX = re.compile(r"^[a-z]{2}(?:-gov)?-[a-z]+-\d$")
_ROLE_RX = re.compile(r"^arn:aws(?:-[a-z-]+)?:iam::\d{12}:role/[\w+=,.@/-]+$")
_CLASS_UID = {"SECURITY_FINDING": 2001, "DETECTION_FINDING": 2004, "AUTHENTICATION": 3002, "NETWORK_ACTIVITY": 4001, "HTTP_ACTIVITY": 4002, "DNS_ACTIVITY": 4003,
              "SSH_ACTIVITY": 4007, "FILE_ACTIVITY": 1001, "PROCESS_ACTIVITY": 1007, "API_ACTIVITY": 6003, "ACCOUNT_CHANGE": 3001}
_SAMPLES = 25
_CUR = {"fn": None}   # the router-supplied source provider of the call being served (calls are synchronous)


class _Err(Exception):
    def __init__(self, code, msg, status=400):
        self.code, self.msg, self.status = code, msg, status


def _resp(doc, status=200):
    return {"status": status, "headers": {"content-type": "application/json", "x-amzn-requestid": "vyomi-securitylake"}, "body": json.dumps(doc).encode() if doc is not None else b""}


def _fail(e):
    return {"status": e.status, "headers": {"content-type": "application/json", "x-amzn-errortype": e.code, "x-amzn-requestid": "vyomi-securitylake"},
            "body": json.dumps({"message": e.msg}).encode()}


def _st(store) -> dict:
    s = store.account.setdefault("securitylake", {})
    s.setdefault("lakes", {})        # region -> lake
    s.setdefault("aws", {})          # sourceName -> {"version", "regions": {region: [accounts]}}
    s.setdefault("custom", {})       # name -> record
    s.setdefault("subs", {})         # id -> subscriber
    s.setdefault("tags", {})         # arn -> {k: v}
    s.setdefault("exc_sub", None)
    s.setdefault("org", {"autoEnableNewAccount": []})
    s.setdefault("admin", None)
    s.setdefault("ingest", {"cursor": {}, "stats": {}, "samples": {}, "objects": []})
    return s


def _num(t=None):
    return round(time.time() if t is None else t, 3)


def _lake_arn(region, acct=_ACCOUNT):
    return f"arn:aws:securitylake:{region}:{acct}:data-lake/default"


def _need(p, *names):
    for n in names:
        if p.get(n) in (None, "", [], {}):
            raise _Err("BadRequestException", f"{n} is required.")


def _region_ok(r):
    if not isinstance(r, str) or not _REGION_RX.match(r):
        raise _Err("BadRequestException", f"{r!r} is not a valid AWS Region.")
    return r


def _acct_ok(a):
    if not isinstance(a, str) or not re.fullmatch(r"\d{12}", a):
        raise _Err("BadRequestException", f"{a!r} is not a valid 12-digit account id.")
    return a


def _page(items, p, key):
    mx = int(p.get("maxResults") or 50)
    if mx < 1 or mx > 100:
        raise _Err("BadRequestException", "maxResults must be between 1 and 100.")
    try:
        off = int(p.get("nextToken") or 0)
    except ValueError:
        raise _Err("BadRequestException", "Invalid nextToken.")
    out = {key: items[off:off + mx]}
    if off + mx < len(items):
        out["nextToken"] = str(off + mx)
    return out


# ── Data lakes ────────────────────────────────────────────────────────────────────────────────
def _lake_cfg(c, existing=None):
    _region_ok(c.get("region"))
    out = dict(existing or {})
    enc = c.get("encryptionConfiguration")
    out["encryptionConfiguration"] = {"kmsKeyId": (enc or {}).get("kmsKeyId") or out.get("encryptionConfiguration", {}).get("kmsKeyId") or "S3_MANAGED_KEY"}
    lc = c.get("lifecycleConfiguration")
    if lc is not None:
        for t in lc.get("transitions") or []:
            if t.get("storageClass") not in ("STANDARD_IA", "ONEZONE_IA", "INTELLIGENT_TIERING", "GLACIER", "GLACIER_IR", "DEEP_ARCHIVE", "EXPIRE", None) or int(t.get("days") or 0) < 1:
                raise _Err("BadRequestException", "Each lifecycle transition needs a valid storageClass and days >= 1.")
        if lc.get("expiration") and int(lc["expiration"].get("days") or 0) < 1:
            raise _Err("BadRequestException", "lifecycleConfiguration.expiration.days must be >= 1.")
        out["lifecycleConfiguration"] = lc
    else:
        out.setdefault("lifecycleConfiguration", {"expiration": {"days": 365}, "transitions": [{"days": 31, "storageClass": "ONEZONE_IA"}, {"days": 80, "storageClass": "GLACIER"}]})
    rc = c.get("replicationConfiguration")
    if rc is not None:
        for r in rc.get("regions") or []:
            _region_ok(r)
        if rc.get("regions") and not _ROLE_RX.match(rc.get("roleArn") or ""):
            raise _Err("BadRequestException", "replicationConfiguration.roleArn must be an IAM role ARN when regions are set.")
        out["replicationConfiguration"] = rc
    return out


def _lake_view(rec):
    out = {"createStatus": rec["createStatus"], "dataLakeArn": rec["dataLakeArn"], "region": rec["region"], "s3BucketArn": f"arn:aws:s3:::{rec['bucket']}",
           "encryptionConfiguration": rec["encryptionConfiguration"], "lifecycleConfiguration": rec["lifecycleConfiguration"]}
    if rec.get("replicationConfiguration"):
        out["replicationConfiguration"] = rec["replicationConfiguration"]
    return out


def _create_lake(store, st, p, region):
    _need(p, "configurations", "metaStoreManagerRoleArn")
    if not _ROLE_RX.match(p["metaStoreManagerRoleArn"]):
        raise _Err("BadRequestException", "metaStoreManagerRoleArn must be an IAM role ARN.")
    made = []
    cfgs = p["configurations"]
    regions = [c.get("region") for c in cfgs]
    for c in cfgs:
        _region_ok(c.get("region"))
    for r in regions:
        if r in st["lakes"]:
            raise _Err("ConflictException", f"A data lake already exists in {r}.", 409)
    if len(set(regions)) != len(regions):
        raise _Err("BadRequestException", "Duplicate Region in configurations.")
    for c in cfgs:
        r = c["region"]
        bucket = f"aws-security-data-lake-{r}-{uuid.uuid4().hex[:26]}"
        store.create_bucket(bucket)
        rec = {"region": r, "bucket": bucket, "dataLakeArn": _lake_arn(r), "createStatus": "COMPLETED", "metaStoreManagerRoleArn": p["metaStoreManagerRoleArn"],
               "createdAt": _num(), **_lake_cfg(c)}
        st["lakes"][r] = rec
        if p.get("tags"):
            st["tags"].setdefault(rec["dataLakeArn"], {}).update({t["key"]: t.get("value", "") for t in p["tags"]})
        made.append(_lake_view(rec))
    return {"dataLakes": made}


def _update_lake(store, st, p, region):
    _need(p, "configurations")
    out = []
    for c in p["configurations"]:
        r = _region_ok(c.get("region"))
        rec = st["lakes"].get(r)
        if not rec:
            raise _Err("ResourceNotFoundException", f"No data lake exists in {r}.", 404)
        rec.update(_lake_cfg(c, rec))
        if p.get("metaStoreManagerRoleArn"):
            if not _ROLE_RX.match(p["metaStoreManagerRoleArn"]):
                raise _Err("BadRequestException", "metaStoreManagerRoleArn must be an IAM role ARN.")
            rec["metaStoreManagerRoleArn"] = p["metaStoreManagerRoleArn"]
        out.append(_lake_view(rec))
    return {"dataLakes": out}


def _list_lakes(store, st, p, region):
    rs = p.get("regions") or []
    return {"dataLakes": [_lake_view(l) for r, l in sorted(st["lakes"].items()) if not rs or r in rs]}


def _delete_lake(store, st, p, region):
    _need(p, "regions")
    for r in p["regions"]:
        if r not in st["lakes"]:
            raise _Err("ResourceNotFoundException", f"No data lake exists in {r}.", 404)
    for r in p["regions"]:
        st["lakes"].pop(r)
        for src in st["aws"].values():
            src["regions"].pop(r, None)
        for c in st["custom"].values():
            c["regions"] = [x for x in c["regions"] if x != r]
        for sid in [k for k, v in st["subs"].items() if v.get("region") == r]:
            st["subs"].pop(sid)
    st["aws"] = {k: v for k, v in st["aws"].items() if v["regions"]}
    return {}


# ── Log sources ───────────────────────────────────────────────────────────────────────────────
def _aws_src_check(s):
    n = s.get("sourceName")
    if n not in _AWS_SOURCES:
        raise _Err("BadRequestException", f"sourceName must be one of {sorted(_AWS_SOURCES)}.")
    v = s.get("sourceVersion") or _AWS_SOURCES[n]
    if v not in ("1.0", "2.0"):
        raise _Err("BadRequestException", f"sourceVersion {v!r} is not supported for {n}.")
    regs = s.get("regions") or []
    if not regs:
        raise _Err("BadRequestException", "regions is required for each source.")
    return n, v, [_region_ok(r) for r in regs], [_acct_ok(a) for a in (s.get("accounts") or [_ACCOUNT])]


def _create_aws_source(store, st, p, region):
    _need(p, "sources")
    failed = []
    for s in p["sources"]:
        n, v, regs, accts = _aws_src_check(s)
        for r in regs:
            if r not in st["lakes"]:
                raise _Err("BadRequestException", f"Security Lake is not enabled in {r}; create the data lake first.")
        rec = st["aws"].setdefault(n, {"version": v, "regions": {}})
        if rec["version"] != v and any(rec["regions"].values()):
            raise _Err("ConflictException", f"{n} is already enabled at version {rec['version']}.", 409)
        rec["version"] = v
        for r in regs:
            cur = rec["regions"].setdefault(r, [])
            for a in accts:
                if a not in cur:
                    cur.append(a)
    ingest(store, st, _CUR["fn"], only=[s["sourceName"] for s in p["sources"]])
    return {"failed": failed}


def _delete_aws_source(store, st, p, region):
    _need(p, "sources")
    for s in p["sources"]:
        n, v, regs, accts = _aws_src_check(s)
        rec = st["aws"].get(n)
        if not rec:
            raise _Err("ResourceNotFoundException", f"{n} is not enabled.", 404)
        for r in regs:
            cur = rec["regions"].get(r, [])
            rec["regions"][r] = [a for a in cur if a not in accts]
            if not rec["regions"][r]:
                rec["regions"].pop(r)
        if not rec["regions"]:
            st["aws"].pop(n)
    for sub in st["subs"].values():   # a deleted source drops out of subscriptions
        sub["sources"] = [x for x in sub["sources"] if not (x.get("awsLogSource") and x["awsLogSource"]["sourceName"] not in st["aws"])]
    return {"failed": []}


def _create_custom(store, st, p, region):
    _need(p, "configuration", "sourceName")
    n = p["sourceName"]
    if not re.fullmatch(r"[\w\-:.]{1,64}", n):
        raise _Err("BadRequestException", "sourceName must be 1-64 characters (letters, digits, - _ : .).")
    if n in _AWS_SOURCES or n in st["custom"]:
        raise _Err("ConflictException", f"A source named {n} already exists.", 409)
    if len(st["custom"]) >= 50:
        raise _Err("BadRequestException", "At most 50 custom log sources per account.")
    cfg = p["configuration"]
    role = (cfg.get("crawlerConfiguration") or {}).get("roleArn")
    if not role or not _ROLE_RX.match(role):
        raise _Err("BadRequestException", "configuration.crawlerConfiguration.roleArn must be an IAM role ARN.")
    prov = cfg.get("providerIdentity") or {}
    if not prov.get("externalId") or not re.fullmatch(r"\d{12}", str(prov.get("principal", ""))):
        raise _Err("BadRequestException", "configuration.providerIdentity needs externalId and a 12-digit principal account id.")
    if region not in st["lakes"]:
        raise _Err("BadRequestException", f"Security Lake is not enabled in {region}; create the data lake first.")
    classes = list(p.get("eventClasses") or [])
    ver = p.get("sourceVersion") or "1.0"
    bucket = st["lakes"][region]["bucket"]
    safe = re.sub(r"\W", "_", n)
    rec = {"sourceName": n, "sourceVersion": ver, "eventClasses": classes, "regions": [region], "accounts": [_ACCOUNT], "providerIdentity": prov,
           "crawlerRoleArn": role, "location": f"s3://{bucket}/ext/{n}/", "createdAt": _num(),
           "attributes": {"crawlerArn": f"arn:aws:glue:{region}:{_ACCOUNT}:crawler/{n}", "databaseArn": f"arn:aws:glue:{region}:{_ACCOUNT}:database/amazon_security_lake_glue_db_{region.replace('-', '_')}",
                          "tableArn": f"arn:aws:glue:{region}:{_ACCOUNT}:table/amazon_security_lake_glue_db_{region.replace('-', '_')}/amazon_security_lake_table_{region.replace('-', '_')}_ext_{safe}"},
           "providerRoleArn": f"arn:aws:iam::{_ACCOUNT}:role/AmazonSecurityLake-Provider-{safe}-{region}"}
    st["custom"][n] = rec
    return {"source": {"attributes": rec["attributes"], "provider": {"location": rec["location"], "roleArn": rec["providerRoleArn"]}, "sourceName": n, "sourceVersion": ver}}


def _delete_custom(store, st, p, region):
    n = p["sourceName"]
    if n not in st["custom"]:
        raise _Err("ResourceNotFoundException", f"Custom source {n} does not exist.", 404)
    del st["custom"][n]
    for sub in st["subs"].values():
        sub["sources"] = [x for x in sub["sources"] if not (x.get("customLogSource") and x["customLogSource"]["sourceName"] == n)]
    return {}


def _status(st, name, region, acct):
    cur = st["ingest"]["stats"].get(f"{name}|{region}|{acct}", {}).get("records", 0)
    if region not in st["lakes"]:
        return "MISCONFIGURED"
    return "COLLECTING" if cur else "NOT_COLLECTING"


def _get_sources(store, st, p, region):
    accts = [_acct_ok(a) for a in (p.get("accounts") or [])]
    items = []
    for n, rec in sorted(st["aws"].items()):
        for r, al in sorted(rec["regions"].items()):
            for a in al:
                if accts and a not in accts:
                    continue
                items.append({"account": a, "sourceName": n, "sourceStatuses": [{"resource": r, "status": _status(st, n, r, a)}]})
    for n, c in sorted(st["custom"].items()):
        for a in c["accounts"]:
            if accts and a not in accts:
                continue
            items.append({"account": a, "sourceName": n, "eventClasses": c["eventClasses"],
                          "sourceStatuses": [{"resource": r, "status": _status(st, n, r, a)} for r in c["regions"]]})
    out = _page(items, p, "dataLakeSources")
    out["dataLakeArn"] = _lake_arn(region)
    return out


def _custom_res(c):
    return {"customLogSource": {"attributes": c["attributes"], "provider": {"location": c["location"], "roleArn": c["providerRoleArn"]}, "sourceName": c["sourceName"], "sourceVersion": c["sourceVersion"]}}


def _list_sources(store, st, p, region):
    rs, accts, want = p.get("regions") or [], p.get("accounts") or [], p.get("sources") or []
    wn = {(w.get("awsLogSource") or w.get("customLogSource") or {}).get("sourceName") for w in want}
    by = {}
    for n, rec in st["aws"].items():
        for r, al in rec["regions"].items():
            for a in al:
                by.setdefault((a, r), []).append({"awsLogSource": {"sourceName": n, "sourceVersion": rec["version"]}})
    for n, c in st["custom"].items():
        for r in c["regions"]:
            for a in c["accounts"]:
                by.setdefault((a, r), []).append(_custom_res(c))
    items = []
    for (a, r), srcs in sorted(by.items()):
        if (rs and r not in rs) or (accts and a not in accts):
            continue
        if wn:
            srcs = [s for s in srcs if (s.get("awsLogSource") or s.get("customLogSource"))["sourceName"] in wn]
        if srcs:
            items.append({"account": a, "region": r, "sources": srcs})
    return _page(items, p, "sources")


# ── Subscribers ───────────────────────────────────────────────────────────────────────────────
def _sub_sources(st, srcs):
    out = []
    for s in srcs:
        if "awsLogSource" in s:
            n = s["awsLogSource"].get("sourceName")
            if n not in st["aws"]:
                raise _Err("BadRequestException", f"Source {n} is not enabled; enable it before subscribing.")
            out.append({"awsLogSource": {"sourceName": n, "sourceVersion": s["awsLogSource"].get("sourceVersion") or st["aws"][n]["version"]}})
        elif "customLogSource" in s:
            n = s["customLogSource"].get("sourceName")
            if n not in st["custom"]:
                raise _Err("BadRequestException", f"Custom source {n} does not exist.")
            out.append(_custom_res(st["custom"][n]))
        else:
            raise _Err("BadRequestException", "Each source must be awsLogSource or customLogSource.")
    return out


def _sub_view(st, s):
    out = {"subscriberId": s["subscriberId"], "subscriberArn": s["subscriberArn"], "subscriberName": s["subscriberName"], "sources": s["sources"],
           "subscriberIdentity": s["subscriberIdentity"], "accessTypes": s["accessTypes"], "subscriberStatus": s["status"], "createdAt": s["createdAt"], "updatedAt": s["updatedAt"],
           "roleArn": s["roleArn"], "s3BucketArn": s["s3BucketArn"]}
    for k in ("subscriberDescription", "subscriberEndpoint", "resourceShareArn", "resourceShareName"):
        if s.get(k):
            out[k] = s[k]
    return out


def _create_sub(store, st, p, region):
    _need(p, "sources", "subscriberIdentity", "subscriberName")
    if not st["lakes"]:
        raise _Err("BadRequestException", "Security Lake is not enabled; create a data lake first.")
    ident = p["subscriberIdentity"]
    if not ident.get("externalId") or not re.fullmatch(r"\d{12}", str(ident.get("principal", ""))):
        raise _Err("BadRequestException", "subscriberIdentity needs externalId and a 12-digit principal account id.")
    if any(s["subscriberName"] == p["subscriberName"] for s in st["subs"].values()):
        raise _Err("ConflictException", f"A subscriber named {p['subscriberName']} already exists.", 409)
    access = p.get("accessTypes") or ["S3"]
    if not set(access) <= {"S3", "LAKEFORMATION"}:
        raise _Err("BadRequestException", "accessTypes must be S3 and/or LAKEFORMATION.")
    sid = str(uuid.uuid4())
    lake = st["lakes"].get(region) or next(iter(st["lakes"].values()))
    s = {"subscriberId": sid, "subscriberArn": f"arn:aws:securitylake:{region}:{_ACCOUNT}:subscriber/{sid}", "subscriberName": p["subscriberName"],
         "subscriberDescription": p.get("subscriberDescription", ""), "sources": _sub_sources(st, p["sources"]), "subscriberIdentity": ident, "accessTypes": access,
         "status": "READY", "createdAt": _num(), "updatedAt": _num(), "region": lake["region"], "roleArn": f"arn:aws:iam::{_ACCOUNT}:role/AmazonSecurityLake-{sid}",
         "s3BucketArn": f"arn:aws:s3:::{lake['bucket']}"}
    if "LAKEFORMATION" in access:
        s["resourceShareArn"] = f"arn:aws:ram:{lake['region']}:{_ACCOUNT}:resource-share/{uuid.uuid4()}"
        s["resourceShareName"] = f"LakeFormation-V3-{sid}"
    st["subs"][sid] = s
    if p.get("tags"):
        st["tags"][s["subscriberArn"]] = {t["key"]: t.get("value", "") for t in p["tags"]}
    return {"subscriber": _sub_view(st, s)}


def _sub_of(st, p):
    s = st["subs"].get(p.get("subscriberId"))
    if not s:
        raise _Err("ResourceNotFoundException", f"Subscriber {p.get('subscriberId')} does not exist.", 404)
    return s


def _get_sub(store, st, p, region):
    return {"subscriber": _sub_view(st, _sub_of(st, p))}


def _list_subs(store, st, p, region):
    return _page([_sub_view(st, s) for s in st["subs"].values()], p, "subscribers")


def _update_sub(store, st, p, region):
    s = _sub_of(st, p)
    if p.get("subscriberName") and p["subscriberName"] != s["subscriberName"]:
        if any(x["subscriberName"] == p["subscriberName"] for x in st["subs"].values()):
            raise _Err("ConflictException", f"A subscriber named {p['subscriberName']} already exists.", 409)
        s["subscriberName"] = p["subscriberName"]
    if "subscriberDescription" in p:
        s["subscriberDescription"] = p["subscriberDescription"]
    if p.get("sources"):
        s["sources"] = _sub_sources(st, p["sources"])
    if p.get("subscriberIdentity"):
        ident = p["subscriberIdentity"]
        if not ident.get("externalId") or not re.fullmatch(r"\d{12}", str(ident.get("principal", ""))):
            raise _Err("BadRequestException", "subscriberIdentity needs externalId and a 12-digit principal account id.")
        s["subscriberIdentity"] = ident
    s["updatedAt"] = _num()
    return {"subscriber": _sub_view(st, s)}


def _delete_sub(store, st, p, region):
    s = _sub_of(st, p)
    st["subs"].pop(s["subscriberId"])
    st["tags"].pop(s["subscriberArn"], None)
    return {}


def _notif(store, st, p, region, create):
    s = _sub_of(st, p)
    _need(p, "configuration")
    c = p["configuration"]
    if "httpsNotificationConfiguration" in c:
        h = c["httpsNotificationConfiguration"]
        if not str(h.get("endpoint", "")).startswith("https://") or not _ROLE_RX.match(h.get("targetRoleArn", "")):
            raise _Err("BadRequestException", "httpsNotificationConfiguration needs an https endpoint and a targetRoleArn.")
        s["notification"] = c
        s["subscriberEndpoint"] = h["endpoint"]
    elif "sqsNotificationConfiguration" in c:
        s["notification"] = c
        s["subscriberEndpoint"] = f"arn:aws:sqs:{s['region']}:{_ACCOUNT}:SecurityLake_Subscriber_{s['subscriberId']}"
    else:
        raise _Err("BadRequestException", "configuration must be httpsNotificationConfiguration or sqsNotificationConfiguration.")
    s["updatedAt"] = _num()
    return {"subscriberEndpoint": s["subscriberEndpoint"]}


def _del_notif(store, st, p, region):
    s = _sub_of(st, p)
    s.pop("notification", None)
    s.pop("subscriberEndpoint", None)
    return {}


# ── Admin, org, exceptions, tags ──────────────────────────────────────────────────────────────
def _reg_admin(store, st, p, region):
    _need(p, "accountId")
    st["admin"] = _acct_ok(p["accountId"])
    return {}


def _dereg_admin(store, st, p, region):
    st["admin"] = None
    return {}


def _create_org(store, st, p, region):
    cur = st["org"]["autoEnableNewAccount"]
    for c in p.get("autoEnableNewAccount") or []:
        _region_ok(c.get("region"))
        cur[:] = [x for x in cur if x["region"] != c["region"]]
        cur.append({"region": c["region"], "sources": c.get("sources") or []})
    return {}


def _delete_org(store, st, p, region):
    rs = {c.get("region") for c in p.get("autoEnableNewAccount") or []}
    st["org"]["autoEnableNewAccount"] = [x for x in st["org"]["autoEnableNewAccount"] if x["region"] not in rs]
    return {}


def _exc_sub_put(store, st, p, region, create):
    _need(p, "notificationEndpoint", "subscriptionProtocol")
    if create and st["exc_sub"]:
        raise _Err("ConflictException", "An exception subscription already exists.", 409)
    if not create and not st["exc_sub"]:
        raise _Err("ResourceNotFoundException", "No exception subscription exists.", 404)
    st["exc_sub"] = {"notificationEndpoint": p["notificationEndpoint"], "subscriptionProtocol": p["subscriptionProtocol"], "exceptionTimeToLive": int(p.get("exceptionTimeToLive") or 2592000)}
    return {}


def _tag_target(st, arn):
    if arn not in {l["dataLakeArn"] for l in st["lakes"].values()} | {s["subscriberArn"] for s in st["subs"].values()}:
        raise _Err("ResourceNotFoundException", f"Resource {arn} does not exist.", 404)
    return st["tags"].setdefault(arn, {})


def _add_tags(store, st, p, region):
    _need(p, "tags")
    t = _tag_target(st, p["resourceArn"])
    for x in p["tags"]:
        t[x["key"]] = x.get("value", "")
    return {}


def _rm_tags(store, st, p, region):
    t = _tag_target(st, p["resourceArn"])
    for k in p.get("tagKeys") or []:
        t.pop(k, None)
    return {}


def _list_tags(store, st, p, region):
    return {"tags": [{"key": k, "value": v} for k, v in _tag_target(st, p["resourceArn"]).items()]}


# ── OCSF normalisation + ingestion ────────────────────────────────────────────────────────────
_ACT = (("Create", 1, "Create"), ("Put", 1, "Create"), ("Run", 1, "Create"), ("Start", 1, "Create"), ("Register", 1, "Create"), ("Add", 1, "Create"), ("Attach", 1, "Create"),
        ("Get", 2, "Read"), ("List", 2, "Read"), ("Describe", 2, "Read"), ("Lookup", 2, "Read"), ("Head", 2, "Read"), ("Query", 2, "Read"), ("Scan", 2, "Read"), ("BatchGet", 2, "Read"),
        ("Update", 3, "Update"), ("Modify", 3, "Update"), ("Set", 3, "Update"), ("Tag", 3, "Update"), ("Enable", 3, "Update"), ("Associate", 3, "Update"), ("Invoke", 3, "Update"),
        ("Delete", 4, "Delete"), ("Remove", 4, "Delete"), ("Terminate", 4, "Delete"), ("Detach", 4, "Delete"), ("Disable", 4, "Delete"), ("Untag", 4, "Delete"))


def _ms(t):
    return int(float(t) * 1000)


def _day(ms):
    return time.strftime("%Y%m%d", time.gmtime(ms / 1000.0))


def ocsf_cloudtrail(ev, region="us-east-1"):
    """One CloudTrail LookupEvents item -> an OCSF 1.1.0 API Activity (6003) document."""
    try:
        ct = json.loads(ev.get("CloudTrailEvent") or "{}")
    except ValueError:
        ct = {}
    name = ev.get("EventName", "")
    aid, aname = 99, "Other"
    for pre, i, n in _ACT:
        if name.startswith(pre):
            aid, aname = i, n
            break
    err = ct.get("errorCode")
    ms = _ms(ev["EventTime"])
    ident = ct.get("userIdentity") or {}
    user = ev.get("Username") or ident.get("userName") or "anonymous"
    doc = {"category_uid": 6, "category_name": "Application Activity", "class_uid": 6003, "class_name": "API Activity", "activity_id": aid, "activity_name": aname,
           "type_uid": 6003 * 100 + aid, "type_name": f"API Activity: {aname}", "severity_id": 1, "severity": "Informational", "status_id": 2 if err else 1,
           "status": "Failure" if err else "Success", "time": ms, "message": f"{ev.get('EventSource', '')}:{name}",
           "api": {"operation": name, "service": {"name": ev.get("EventSource", "")}, "request": {"uid": ct.get("requestID") or ev.get("EventId")}},
           "actor": {"user": {"name": user, "uid": ev.get("AccessKeyId") or user, "type": ident.get("type", "IAMUser"), "account": {"uid": ident.get("accountId", _ACCOUNT)}},
                     "session": {"is_mfa": False}},
           "cloud": {"provider": "AWS", "region": ct.get("awsRegion") or region, "account": {"uid": ct.get("recipientAccountId") or _ACCOUNT}},
           "resources": [{"uid": r.get("ResourceName"), "type": r.get("ResourceType")} for r in ev.get("Resources") or []],
           "metadata": {"version": "1.1.0", "product": {"name": "CloudTrail", "vendor_name": "AWS", "version": ct.get("eventVersion", "1.09")}, "uid": ev.get("EventId"),
                        "profiles": ["cloud"]},
           "unmapped": {"readOnly": ev.get("ReadOnly")}}
    if err:
        doc["api"]["response"] = {"error": err, "message": ct.get("errorMessage")}
    return doc


_SEV = {"INFORMATIONAL": (1, "Informational"), "LOW": (2, "Low"), "MEDIUM": (3, "Medium"), "HIGH": (4, "High"), "CRITICAL": (5, "Critical")}


def ocsf_asff(f, region="us-east-1"):
    """One ASFF finding -> an OCSF 1.0.0-rc.2 Security Finding (2001) document (the shape Security Lake's SH_FINDINGS 1.0 uses)."""
    sid, sname = _SEV.get(str((f.get("Severity") or {}).get("Label", "INFORMATIONAL")).upper(), (0, "Unknown"))
    ms = _ms(_iso_to_epoch(f.get("UpdatedAt") or f.get("CreatedAt")))
    comp = (f.get("Compliance") or {}).get("Status")
    wf = (f.get("Workflow") or {}).get("Status", "NEW")
    return {"category_uid": 2, "category_name": "Findings", "class_uid": 2001, "class_name": "Security Finding", "activity_id": 1, "activity_name": "Create",
            "type_uid": 200101, "type_name": "Security Finding: Create", "severity_id": sid, "severity": sname, "status": wf, "time": ms,
            "message": f.get("Title"), "start_time": _ms(_iso_to_epoch(f.get("FirstObservedAt") or f.get("CreatedAt"))),
            "finding": {"title": f.get("Title"), "desc": f.get("Description"), "uid": f.get("Id"), "types": f.get("Types") or [],
                        "created_time": _ms(_iso_to_epoch(f.get("CreatedAt"))), "modified_time": ms,
                        "remediation": {"desc": ((f.get("Remediation") or {}).get("Recommendation") or {}).get("Text")}},
            "resources": [{"uid": r.get("Id"), "type": r.get("Type"), "region": r.get("Region")} for r in f.get("Resources") or []],
            "compliance": {"status": comp} if comp else {},
            "cloud": {"provider": "AWS", "region": f.get("Region") or region, "account": {"uid": f.get("AwsAccountId") or _ACCOUNT}},
            "metadata": {"version": "1.0.0-rc.2", "product": {"name": f.get("ProductName") or "Security Hub", "vendor_name": f.get("CompanyName") or "AWS", "uid": f.get("ProductArn")},
                         "uid": f.get("Id"), "profiles": ["cloud"]}}


def _iso_to_epoch(s):
    if not s:
        return time.time()
    try:
        import datetime
        return datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return time.time()


def ocsf_vpc_flow(line, region="us-east-1"):
    """A default-format (version 2) VPC flow log line -> an OCSF 1.1.0 Network Activity (4001) document."""
    f = line.split() if isinstance(line, str) else list(line)
    if len(f) < 14:
        raise _Err("BadRequestException", "A VPC flow record needs the 14 default fields (version account-id interface-id srcaddr dstaddr srcport dstport protocol packets bytes start end action log-status).")
    _v, acct, eni, src, dst, sp, dp, proto, pk, by, st_, en, act, ls = f[:14]
    toi = lambda x: int(x) if str(x).isdigit() else 0
    ok = act == "ACCEPT"
    return {"category_uid": 4, "category_name": "Network Activity", "class_uid": 4001, "class_name": "Network Activity", "activity_id": 6, "activity_name": "Traffic",
            "type_uid": 400106, "type_name": "Network Activity: Traffic", "severity_id": 1, "severity": "Informational", "status_id": 1, "status": "Success",
            "action_id": 1 if ok else 2, "action": "Allowed" if ok else "Denied", "disposition_id": 1 if ok else 2, "disposition": "Allowed" if ok else "Blocked",
            "time": toi(st_) * 1000, "start_time": toi(st_) * 1000, "end_time": toi(en) * 1000,
            "src_endpoint": {"ip": src, "port": toi(sp), "interface_uid": eni}, "dst_endpoint": {"ip": dst, "port": toi(dp)},
            "connection_info": {"protocol_num": toi(proto), "direction_id": 0}, "traffic": {"bytes": toi(by), "packets": toi(pk)},
            "cloud": {"provider": "AWS", "region": region, "account": {"uid": acct}},
            "metadata": {"version": "1.1.0", "product": {"name": "Amazon VPC", "vendor_name": "AWS", "version": "2"}, "uid": hashlib.sha1(line.encode() if isinstance(line, str) else b"").hexdigest()[:24],
                         "profiles": ["cloud"]},
            "unmapped": {"log_status": ls}}


def _columns(rows):
    keys = []
    for r in rows:
        for k in r:
            if k not in keys:
                keys.append(k)
    schema, cols = [], []
    for k in keys:
        vals = [r.get(k) for r in rows]
        present = [v for v in vals if v is not None]
        if present and all(isinstance(v, bool) for v in present):
            t, conv = "bool", lambda v: v
        elif present and all(isinstance(v, int) and not isinstance(v, bool) for v in present):
            t, conv = "int64", lambda v: v
        elif present and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in present):
            t, conv = "float64", lambda v: None if v is None else float(v)
        else:
            t, conv = "string", lambda v: None if v is None else (v if isinstance(v, str) else json.dumps(v, separators=(",", ":"), sort_keys=True))
        schema.append({"name": k, "type": t})
        cols.append([conv(v) for v in vals])
    return schema, cols


def _writer():
    try:
        try:
            from core import rds_core as r
        except ImportError:  # pragma: no cover
            import rds_core as r  # type: ignore
        w = r._resolve_parquet_writer()
        return None if w is None or inspect.iscoroutinefunction(w) else w
    except Exception:  # noqa: BLE001
        return None


def _put(store, bucket, key, body, ctype):
    try:
        from core import s3_object_core as s3c
    except ImportError:  # pragma: no cover
        import s3_object_core as s3c  # type: ignore
    r = s3c.put_object(store, bucket, key, body, {"content-type": ctype})
    if getattr(r, "status", 200) >= 300:
        raise _Err("InternalServerException", f"Could not write {key} to {bucket}.", 500)


def _write_batch(store, st, lake, prefix, rows, region, acct):
    """Group rows by event day, write one object per day; -> list of written keys."""
    by = {}
    for r in rows:
        by.setdefault(_day(r["time"]), []).append(r)
    w = _writer()
    keys = []
    for day, rs in sorted(by.items()):
        base = f"{prefix}/region={region}/accountId={acct}/eventDay={day}/{uuid.uuid4().hex[:16]}"
        if w is not None:
            schema, cols = _columns(rs)
            key, body, ctype, fmt = base + ".gz.parquet", bytes(w(schema, cols)), "application/vnd.apache.parquet", "parquet"
        else:
            key, body, ctype, fmt = base + ".json", ("\n".join(json.dumps(x, separators=(",", ":"), sort_keys=True) for x in rs) + "\n").encode(), "application/x-ndjson", "jsonl"
        _put(store, lake["bucket"], key, body, ctype)
        keys.append(key)
        st["ingest"]["objects"].append({"bucket": lake["bucket"], "key": key, "rows": len(rs), "format": fmt, "bytes": len(body), "time": _num()})
    del st["ingest"]["objects"][:-200]
    return keys


def _record(st, name, region, acct, rows):
    s = st["ingest"]["stats"].setdefault(f"{name}|{region}|{acct}", {"records": 0})
    s["records"] += len(rows)
    s["lastIngest"] = _num()
    smp = st["ingest"]["samples"].setdefault(name, [])
    smp.extend(rows[-_SAMPLES:])
    del smp[:-_SAMPLES]


def _pull(name, sources_fn):
    if not sources_fn:
        return []
    try:
        return list(sources_fn(name) or [])
    except Exception:  # noqa: BLE001
        return []


def ingest(store, st, sources_fn, only=None):
    """Normalise the simulator's CloudTrail ring and Security Hub findings into the enabled sources' lake buckets."""
    done = {}
    cur = st["ingest"]["cursor"]
    for name, rec in st["aws"].items():
        if only and name not in only:
            continue
        if name == "CLOUD_TRAIL_MGMT":
            items = _pull(name, sources_fn)
            seen = set(cur.get(name, []))
            fresh = [e for e in items if e.get("EventId") not in seen]
            conv = [(ocsf_cloudtrail(e), e["EventId"]) for e in fresh]
        elif name == "SH_FINDINGS":
            items = _pull(name, sources_fn)
            seen = set(cur.get(name, []))
            fresh = []
            for f in items:
                key = hashlib.sha1(json.dumps([f.get("Id"), (f.get("Severity") or {}).get("Label"), (f.get("Compliance") or {}).get("Status"),
                                               (f.get("Workflow") or {}).get("Status")]).encode()).hexdigest()[:20]
                if key not in seen:
                    fresh.append((f, key))
            conv = [(ocsf_asff(f), k) for f, k in fresh]
        else:
            continue
        if not conv:
            continue
        n = 0
        for r, al in rec["regions"].items():
            lake = st["lakes"].get(r)
            if not lake:
                continue
            for a in al:
                rows = [dict(d, **{"cloud": {**d["cloud"], "region": r, "account": {"uid": a}}}) for d, _ in conv]
                _write_batch(store, st, lake, f"aws/{name}/{rec['version']}", rows, r, a)
                _record(st, name, r, a, rows)
                n += len(rows)
        cur[name] = (list(cur.get(name, [])) + [k for _, k in conv])[-20000:]
        done[name] = n
    return done


def _ingest_op(store, st, p, region, sources_fn=None):
    only = p.get("sources")
    return {"ingested": ingest(store, st, sources_fn, only=only), "objects": len(st["ingest"]["objects"])}


def _records_op(store, st, p, region, sources_fn=None):
    """Vyomi: submit source-native records. VPC_FLOW -> flow log lines; a custom source -> OCSF documents."""
    _need(p, "sourceName", "records")
    n = p["sourceName"]
    rows, prefix, accts, regs = [], None, [_ACCOUNT], [region]
    if n == "VPC_FLOW" and n in st["aws"]:
        rec = st["aws"][n]
        rows = [ocsf_vpc_flow(x, region) for x in p["records"]]
        prefix, regs = f"aws/{n}/{rec['version']}", list(rec["regions"])
        accts = sorted({a for al in rec["regions"].values() for a in al})
    elif n in st["custom"]:
        c = st["custom"][n]
        for d in p["records"]:
            if not isinstance(d, dict) or not isinstance(d.get("class_uid"), int) or not isinstance(d.get("time"), (int, float)):
                raise _Err("BadRequestException", "A custom-source record must be an OCSF document with an integer class_uid and a time (epoch milliseconds).")
            if c["eventClasses"]:
                allowed = {_CLASS_UID[x] for x in c["eventClasses"] if x in _CLASS_UID}
                if allowed and d["class_uid"] not in allowed:
                    raise _Err("BadRequestException", f"class_uid {d['class_uid']} is not one of the source's eventClasses {c['eventClasses']}.")
            rows.append(dict(d, time=int(d["time"])))
        prefix, regs = f"ext/{n}", c["regions"]
    elif n in _AWS_SOURCES and n in st["aws"]:
        raise _Err("BadRequestException", f"{n} has no submit path in the simulator (only VPC_FLOW flow lines and custom-source OCSF documents).")
    else:
        raise _Err("ResourceNotFoundException", f"Source {n} is not enabled.", 404)
    count = 0
    for r in regs:
        lake = st["lakes"].get(r)
        if not lake:
            continue
        for a in accts:
            _write_batch(store, st, lake, prefix, rows, r, a)
            _record(st, n, r, a, rows)
            count += len(rows)
    return {"records": len(rows), "written": count}


def _query_op(store, st, p, region, sources_fn=None):
    objs = st["ingest"]["objects"]
    if p.get("sourceName"):
        n = p["sourceName"]
        objs = [o for o in objs if o["key"].startswith((f"aws/{n}/", f"ext/{n}/"))]
    lim = int(p.get("limit") or 20)
    smp = st["ingest"]["samples"].get(p.get("sourceName"), []) if p.get("sourceName") else [r for v in st["ingest"]["samples"].values() for r in v]
    st_ = {k.split("|")[0]: 0 for k in st["ingest"]["stats"]}
    for k, v in st["ingest"]["stats"].items():
        st_[k.split("|")[0]] += v["records"]
    return {"objects": objs[-lim:][::-1], "sampleRecords": smp[-lim:][::-1], "recordsBySource": st_, "writer": "parquet" if _writer() else "jsonl"}


_ROUTES = [
    ("POST", r"/v1/datalake", "CreateDataLake", _create_lake), ("PUT", r"/v1/datalake", "UpdateDataLake", _update_lake),
    ("POST", r"/v1/datalake/delete", "DeleteDataLake", _delete_lake), ("GET", r"/v1/datalakes", "ListDataLakes", _list_lakes),
    ("POST", r"/v1/datalake/logsources/aws", "CreateAwsLogSource", _create_aws_source), ("POST", r"/v1/datalake/logsources/aws/delete", "DeleteAwsLogSource", _delete_aws_source),
    ("POST", r"/v1/datalake/logsources/custom", "CreateCustomLogSource", _create_custom),
    ("DELETE", r"/v1/datalake/logsources/custom/(?P<sourceName>[^/]+)", "DeleteCustomLogSource", _delete_custom),
    ("POST", r"/v1/datalake/logsources/list", "ListLogSources", _list_sources), ("POST", r"/v1/datalake/sources", "GetDataLakeSources", _get_sources),
    ("POST", r"/v1/subscribers", "CreateSubscriber", _create_sub), ("GET", r"/v1/subscribers", "ListSubscribers", _list_subs),
    ("GET", r"/v1/subscribers/(?P<subscriberId>[^/]+)", "GetSubscriber", _get_sub), ("PUT", r"/v1/subscribers/(?P<subscriberId>[^/]+)", "UpdateSubscriber", _update_sub),
    ("DELETE", r"/v1/subscribers/(?P<subscriberId>[^/]+)", "DeleteSubscriber", _delete_sub),
    ("POST", r"/v1/subscribers/(?P<subscriberId>[^/]+)/notification", "CreateSubscriberNotification", lambda a, b, c, d: _notif(a, b, c, d, True)),
    ("PUT", r"/v1/subscribers/(?P<subscriberId>[^/]+)/notification", "UpdateSubscriberNotification", lambda a, b, c, d: _notif(a, b, c, d, False)),
    ("DELETE", r"/v1/subscribers/(?P<subscriberId>[^/]+)/notification", "DeleteSubscriberNotification", _del_notif),
    ("POST", r"/v1/datalake/delegate", "RegisterDataLakeDelegatedAdministrator", _reg_admin), ("DELETE", r"/v1/datalake/delegate", "DeregisterDataLakeDelegatedAdministrator", _dereg_admin),
    ("POST", r"/v1/datalake/organization/configuration", "CreateDataLakeOrganizationConfiguration", _create_org),
    ("POST", r"/v1/datalake/organization/configuration/delete", "DeleteDataLakeOrganizationConfiguration", _delete_org),
    ("GET", r"/v1/datalake/organization/configuration", "GetDataLakeOrganizationConfiguration", lambda s, st, p, r: {"autoEnableNewAccount": st["org"]["autoEnableNewAccount"]}),
    ("POST", r"/v1/datalake/exceptions/subscription", "CreateDataLakeExceptionSubscription", lambda a, b, c, d: _exc_sub_put(a, b, c, d, True)),
    ("PUT", r"/v1/datalake/exceptions/subscription", "UpdateDataLakeExceptionSubscription", lambda a, b, c, d: _exc_sub_put(a, b, c, d, False)),
    ("GET", r"/v1/datalake/exceptions/subscription", "GetDataLakeExceptionSubscription", None),
    ("DELETE", r"/v1/datalake/exceptions/subscription", "DeleteDataLakeExceptionSubscription", None),
    ("POST", r"/v1/datalake/exceptions", "ListDataLakeExceptions", lambda s, st, p, r: {"exceptions": []}),
    ("POST", r"/v1/tags/(?P<resourceArn>.+)", "TagResource", _add_tags), ("DELETE", r"/v1/tags/(?P<resourceArn>.+)", "UntagResource", _rm_tags),
    ("GET", r"/v1/tags/(?P<resourceArn>.+)", "ListTagsForResource", _list_tags),
]
_VYOMI = {"/vyomi/securitylake/ingest": _ingest_op, "/vyomi/securitylake/records": _records_op, "/vyomi/securitylake/query": _query_op}
_COMPILED = [(m, re.compile("^" + rx + "$"), op, fn) for m, rx, op, fn in _ROUTES]


def _exc_get(st):
    if not st["exc_sub"]:
        raise _Err("ResourceNotFoundException", "No exception subscription exists.", 404)
    return dict(st["exc_sub"])


def _exc_del(st):
    if not st["exc_sub"]:
        raise _Err("ResourceNotFoundException", "No exception subscription exists.", 404)
    st["exc_sub"] = None
    return {}


def handle(store, method: str, path: str, query: dict, body: bytes, region: str = "us-east-1", sources_fn=None) -> dict:
    """Serve one Security Lake REST call (and the Vyomi-only /vyomi/securitylake/* calls) -> router response dict."""
    path = (path or "/").split("?", 1)[0]
    method = (method or "GET").upper()
    try:
        p = json.loads(body) if body else {}
        if not isinstance(p, dict):
            raise ValueError
    except ValueError:
        return _fail(_Err("BadRequestException", "The request body is not a valid JSON object."))
    from urllib.parse import unquote
    for k, v in (query or {}).items():   # querystring members (regions=..., maxResults, nextToken, sourceVersion)
        if k == "regions":
            p["regions"] = v if isinstance(v, list) else [x for x in str(v).split(",") if x]
        elif k in ("maxResults", "nextToken", "sourceVersion"):
            p[k] = v
    st = _st(store)
    _CUR["fn"] = sources_fn
    try:
        if path in _VYOMI:
            out = _VYOMI[path](store, st, p, region, sources_fn)
            mut = True
        else:
            for m, rx, op, fn in _COMPILED:
                mm = rx.match(path) if m == method else None
                if mm:
                    p.update({k: unquote(v) for k, v in mm.groupdict().items()})
                    if fn is None:
                        out = _exc_get(st) if op.startswith("Get") else _exc_del(st)
                    else:
                        out = fn(store, st, p, region)
                    mut = method != "GET" and op not in ("ListLogSources", "GetDataLakeSources", "ListDataLakeExceptions")
                    break
            else:
                return _fail(_Err("UnknownOperationException", f"No Security Lake operation for {method} {path}.", 404))
    except _Err as e:
        return _fail(e)
    if mut:
        try:
            store.persist()
        except Exception:  # noqa: BLE001
            pass
    return _resp(out)
