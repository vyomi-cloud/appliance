# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""Amazon Macie2 (rest-json, SigV4 signing name `macie2`) over the simulator S3 — substrate-independent. NO fastapi/boto3.

What is built: EnableMacie/GetMacieSession/UpdateMacieSession/DisableMacie, classification jobs that scan the simulator's own S3
objects with managed data identifiers (email, credit card with Luhn, AWS credentials, SSN-like, private keys, JWT) and custom data
identifiers (regex + keywords + proximity + severity thresholds), sensitive-data findings, policy findings derived from bucket
posture (public policy / Block Public Access off / no default encryption), GetFindings/ListFindings/GetFindingStatistics/
CreateSampleFindings, DescribeBuckets / GetBucketStatistics (bucket inventory).

Honest limits (also in core/capabilities/aws/macie.json): detections are Vyomi rules (grade C) — regex + checksum, not Macie's ML /
real managed-identifier engine; jobs run synchronously over text-decodable objects up to 8 MiB (no archives, PDFs or Office files);
no automated sensitive-data discovery, findings filters, suppression rules or multi-account administration.

State: `store.account["macie"]` (persisted with the S3 buckets; Nano's generic store snapshot carries it).
"""
from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from datetime import datetime, timezone

ACCOUNT = "123456789012"
REGION = "us-east-1"
MAX_BYTES = 8 * 1024 * 1024
JSON_CT = "application/json"

# ── managed data identifiers (Vyomi rules, grade C) ───────────────────────────────────
_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_CARD = re.compile(r"(?<![\d-])(?:\d[ -]?){12,18}\d(?![\d-])")
_SSN = re.compile(r"(?<![\d-])(\d{3})-(\d{2})-(\d{4})(?![\d-])")
_AKID = re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")
_SECRET = re.compile(r"(?i)(?:aws_secret_access_key|secret[_ ]?access[_ ]?key|aws_secret)[\"']?\s*[:=]?\s*[\"']?([A-Za-z0-9/+=]{40})(?![A-Za-z0-9/+=])")
_SSH = re.compile(r"-----BEGIN (?:OPENSSH|RSA|EC|DSA) PRIVATE KEY-----")
_PGP = re.compile(r"-----BEGIN PGP PRIVATE KEY BLOCK-----")
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\b")


def luhn_ok(digits: str) -> bool:
    if not 13 <= len(digits) <= 19 or digits[0] not in "2345679" or len(set(digits)) == 1:
        return False
    tot = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2:
            d = d * 2 - 9 if d * 2 > 9 else d * 2
        tot += d
    return tot % 10 == 0


def _find_email(text):
    return [m.start() for m in _EMAIL.finditer(text)]


def _find_card(text):
    out = []
    for m in _CARD.finditer(text):
        digits = re.sub(r"[ -]", "", m.group(0))
        if luhn_ok(digits):
            out.append(m.start())
    return out


def _find_ssn(text):
    out = []
    for m in _SSN.finditer(text):
        a, g, s = m.groups()
        if a in ("000", "666") or a.startswith("9") or g == "00" or s == "0000":
            continue
        out.append(m.start())
    return out


def _find_aws(text):
    # a secret access key is only credentials when labelled; a bare access key id alone is reported too (it identifies a key pair)
    return sorted([m.start() for m in _SECRET.finditer(text)] + [m.start() for m in _AKID.finditer(text)])


MANAGED = {
    "EMAIL_ADDRESS": ("PERSONAL_INFORMATION", _find_email),
    "CREDIT_CARD_NUMBER": ("FINANCIAL_INFORMATION", _find_card),
    "USA_SOCIAL_SECURITY_NUMBER": ("PERSONAL_INFORMATION", _find_ssn),
    "AWS_CREDENTIALS": ("CREDENTIALS", _find_aws),
    "OPENSSH_PRIVATE_KEY": ("CREDENTIALS", lambda t: [m.start() for m in _SSH.finditer(t)]),
    "PGP_PRIVATE_KEY": ("CREDENTIALS", lambda t: [m.start() for m in _PGP.finditer(t)]),
    "JSON_WEB_TOKEN": ("CREDENTIALS", lambda t: [m.start() for m in _JWT.finditer(t)]),
}
_FINDING_TYPE = {"CREDENTIALS": "SensitiveData:S3Object/Credentials", "FINANCIAL_INFORMATION": "SensitiveData:S3Object/Financial",
                 "PERSONAL_INFORMATION": "SensitiveData:S3Object/Personal"}
POLICY_TYPES = ("Policy:IAMUser/S3BucketPublic", "Policy:IAMUser/S3BlockPublicAccessDisabled", "Policy:IAMUser/S3BucketEncryptionDisabled")
SEVERITY = {"Low": 1, "Medium": 2, "High": 3}


class _Err(Exception):
    def __init__(self, code, msg, status=400):
        self.code, self.msg, self.status = code, msg, status


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _bag(store) -> dict:
    b = store.account.setdefault("macie", {})
    b.setdefault("session", None)
    b.setdefault("jobs", {})
    b.setdefault("cdis", {})
    b.setdefault("findings", {})
    b.setdefault("tags", {})
    return b


def _resp(status, doc=None, headers=None):
    h = {"content-type": JSON_CT, "x-amzn-requestid": "vyomi-macie2", **(headers or {})}
    return {"status": status, "headers": h, "body": b"" if doc is None else json.dumps(doc).encode()}


def _err_resp(e: _Err):
    return _resp(e.status, {"message": e.msg}, {"x-amzn-errortype": e.code})


def _need(b):
    if not b["session"] or b["session"]["status"] == "DISABLED":
        raise _Err("AccessDeniedException", "Macie is not enabled.", 403)


# ── S3 access (simulator store) ───────────────────────────────────────────────────────
def _s3():
    try:
        from core import s3_object_core as m
    except ImportError:
        import s3_object_core as m  # type: ignore
    return m


def _keys(store, bucket):
    out = []
    for key, ent in sorted(store.bucket_objects(bucket).items()):
        vs = ent.get("versions", []) if isinstance(ent, dict) else []
        if vs and not vs[0].get("is_delete_marker"):
            out.append((key, vs[0]))
    return out


def _read(store, bucket, key):
    g = _s3().get_object(store, bucket, key, {}, {})
    return g.body if g.status == 200 and isinstance(g.body, (bytes, bytearray)) else None


def _ext(key):
    base = key.rsplit("/", 1)[-1]
    return base.rsplit(".", 1)[-1].lower() if "." in base else ""


def _in_scope(key, ver, scope) -> bool:
    """scoping.includes/excludes with simpleScopeTerm (OBJECT_KEY, OBJECT_EXTENSION, OBJECT_SIZE). tagScopeTerm is ignored."""
    def term_hit(t):
        s = (t or {}).get("simpleScopeTerm")
        if not s:
            return True
        k, c, vals = s.get("key"), s.get("comparator", "EQ"), s.get("values") or []
        if k == "OBJECT_EXTENSION":
            got = [_ext(key)]
        elif k == "OBJECT_KEY":
            got = [key]
        elif k == "OBJECT_SIZE":
            n = int(ver.get("size") or 0)
            try:
                v = int(vals[0])
            except Exception:
                return True
            return {"EQ": n == v, "NE": n != v, "GT": n > v, "GTE": n >= v, "LT": n < v, "LTE": n <= v}.get(c, True)
        else:
            return True
        if c in ("EQ", "CONTAINS"):
            return any((g in v) if c == "CONTAINS" else g == v for g in got for v in vals)
        if c == "NE":
            return all(g != v for g in got for v in vals)
        if c == "STARTS_WITH":
            return any(g.startswith(v) for g in got for v in vals)
        return True
    inc = ((scope or {}).get("includes") or {}).get("and") or []
    exc = ((scope or {}).get("excludes") or {}).get("and") or []
    if inc and not all(term_hit(t) for t in inc):
        return False
    if exc and all(term_hit(t) for t in exc):
        return False
    return True


# ── scanning ──────────────────────────────────────────────────────────────────────────
def scan_text(text: str, managed_ids, cdis) -> dict:
    """-> {"managed": {id: [offsets]}, "custom": {cdi_id: count}}"""
    res = {"managed": {}, "custom": {}}
    for mid in managed_ids:
        offs = MANAGED[mid][1](text)
        if offs:
            res["managed"][mid] = offs
    for c in cdis:
        try:
            rx = re.compile(c["regex"])
        except re.error:
            continue
        kws = [k.lower() for k in c.get("keywords") or []]
        ign = [w.lower() for w in c.get("ignoreWords") or []]
        dist = int(c.get("maximumMatchDistance") or 50)
        low = text.lower() if kws else ""
        n = 0
        for m in rx.finditer(text):
            if m.group(0).lower() in ign:
                continue
            if kws and not any(0 <= m.start() - (i + len(k)) <= dist for k in kws for i in _all(low, k) if i < m.start()):
                continue
            n += 1
        if n:
            res["custom"][c["id"]] = n
    return res


def _all(hay, needle):
    i = hay.find(needle)
    while i != -1:
        yield i
        i = hay.find(needle, i + 1)


def _lines(text, offsets):
    out, cap = [], 10
    for o in offsets[:cap]:
        ln = text.count("\n", 0, o) + 1
        out.append({"start": ln, "end": ln, "startColumn": o - (text.rfind("\n", 0, o) + 1) + 1})
    return out


def _sev_for(category, total):
    if category in ("CREDENTIALS", "FINANCIAL_INFORMATION"):
        return "High"
    return "High" if total >= 100 else "Medium" if total >= 10 else "Low"


def _bucket_arn(n):
    return f"arn:aws:s3:::{n}"


def _fid(*parts):
    return hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:32]


def _finding(ftype, title, desc, sev, category, bucket, key=None, size=None, **extra):
    now = _now()
    f = {"accountId": ACCOUNT, "archived": False, "category": category, "count": 1, "createdAt": now, "description": desc,
         "partition": "aws", "region": REGION, "sample": False, "schemaVersion": "1.0", "title": title, "type": ftype, "updatedAt": now,
         "severity": {"description": sev, "score": SEVERITY[sev]},
         "resourcesAffected": {"s3Bucket": {"arn": _bucket_arn(bucket), "name": bucket, "createdAt": now,
                                            "owner": {"displayName": "vyomi", "id": ACCOUNT},
                                            "defaultServerSideEncryption": {"encryptionType": "NONE"},
                                            "publicAccess": {"effectivePermission": "NOT_PUBLIC"}, "tags": []}},
         "vyomiDetector": "vyomi-rules", "vyomiGrade": "C"}
    if key is not None:
        f["resourcesAffected"]["s3Object"] = {"bucketArn": _bucket_arn(bucket), "key": key, "path": f"{bucket}/{key}", "size": size or 0,
                                              "extension": _ext(key), "storageClass": "STANDARD", "publicAccess": False, "tags": []}
    f.update(extra)
    return f


def run_job(store, b, job, inv=None) -> int:
    """Scan the job's buckets now; add findings; returns the number of objects processed."""
    d = job["s3JobDefinition"]
    selector = job.get("managedDataIdentifierSelector") or "ALL"
    ids = job.get("managedDataIdentifierIds") or []
    if selector in ("ALL", "RECOMMENDED"):
        mids = list(MANAGED)
    elif selector == "INCLUDE":
        mids = [i for i in ids if i in MANAGED]
    elif selector == "EXCLUDE":
        mids = [i for i in MANAGED if i not in ids]
    else:
        mids = []
    cdis = [b["cdis"][i] for i in job.get("customDataIdentifierIds") or [] if i in b["cdis"] and not b["cdis"][i].get("deleted")]
    pct = int(job.get("samplingPercentage") or 100)
    processed = 0
    for bd in d.get("bucketDefinitions") or []:
        for bucket in bd.get("buckets") or []:
            if not store.bucket_exists(bucket):
                continue
            for key, ver in _keys(store, bucket):
                if not _in_scope(key, ver, d.get("scoping")):
                    continue
                if pct < 100 and int(hashlib.md5(f"{bucket}/{key}".encode()).hexdigest(), 16) % 100 >= pct:
                    continue
                processed += 1
                size = int(ver.get("size") or 0)
                data = _read(store, bucket, key) if size <= MAX_BYTES else None
                if data is None:
                    continue
                try:
                    text = bytes(data).decode("utf-8")
                except UnicodeDecodeError:
                    continue
                r = scan_text(text, mids, cdis)
                if not r["managed"] and not r["custom"]:
                    continue
                sd, cats = [], {}
                for mid, offs in r["managed"].items():
                    cat = MANAGED[mid][0]
                    sd_cat = cats.setdefault(cat, {"category": cat, "detections": [], "totalCount": 0})
                    sd_cat["detections"].append({"type": mid, "count": len(offs), "occurrences": {"lineRanges": _lines(text, offs)}})
                    sd_cat["totalCount"] += len(offs)
                sd = list(cats.values())
                custom = {"detections": [{"arn": c_arn(i), "id": i, "name": b["cdis"][i]["name"], "count": n} for i, n in r["custom"].items()],
                          "totalCount": sum(r["custom"].values())}
                title_cat = sorted(cats)[0] if len(cats) == 1 and not r["custom"] else None
                if title_cat:
                    ftype, what = _FINDING_TYPE[title_cat], {"CREDENTIALS": "credentials", "FINANCIAL_INFORMATION": "financial information", "PERSONAL_INFORMATION": "personal information"}[title_cat]
                    sev = _sev_for(title_cat, cats[title_cat]["totalCount"])
                elif r["custom"] and not cats:
                    ftype, what, sev = "SensitiveData:S3Object/CustomIdentifier", "data matching a custom data identifier", "Medium"
                else:
                    ftype, what, sev = "SensitiveData:S3Object/Multiple", "multiple categories of sensitive data", "High"
                result = {"status": {"code": "COMPLETE"}, "sizeClassified": size, "mimeType": ver.get("content_type") or "text/plain",
                          "additionalOccurrences": False, "sensitiveData": sd, "customDataIdentifiers": custom}
                fid = _fid("sd", job["jobId"], bucket, key)
                f = _finding(ftype, f"The S3 object contains {what}.",
                             f"The S3 object contains {what} (Vyomi rule, grade C: regex/checksum detection, not Macie's managed engine).",
                             sev, "CLASSIFICATION", bucket, key, size,
                             classificationDetails={"jobArn": job["jobArn"], "jobId": job["jobId"], "result": result,
                                                    "detailedResultsLocation": f"s3://vyomi-macie-results/{job['jobId']}/{fid}.jsonl.gz"})
                f["id"] = fid
                b["findings"][fid] = f
    return processed


def c_arn(i):
    return f"arn:aws:macie2:{REGION}:{ACCOUNT}:custom-data-identifier/{i}"


def refresh_policy_findings(store, b, inv):
    """Policy findings follow current bucket posture (the Vyomi rules): add what is true now, drop what no longer is."""
    want = {}
    for n, bk in (inv or {}).get("buckets", {}).items():
        pab = str(bk.get("pab") or "")
        if bk.get("policy_public"):
            want[_fid("pol", "public", n)] = ("Policy:IAMUser/S3BucketPublic", "The S3 bucket is publicly accessible.", "High", n,
                                              f"The bucket policy of {n} allows access to Principal '*'.", "PutBucketPolicy")
        if not pab or "false" in pab.lower():
            want[_fid("pol", "pab", n)] = ("Policy:IAMUser/S3BlockPublicAccessDisabled", "Block Public Access settings are disabled for the S3 bucket.", "High", n,
                                           f"S3 Block Public Access is not fully enabled on {n}.", "PutPublicAccessBlock")
        if not bk.get("encrypted"):
            want[_fid("pol", "enc", n)] = ("Policy:IAMUser/S3BucketEncryptionDisabled", "Default encryption is disabled for the S3 bucket.", "Low", n,
                                           f"{n} has no default server-side encryption configuration.", "PutBucketEncryption")
    for fid in [k for k, v in b["findings"].items() if v["category"] == "POLICY" and not v.get("sample") and k not in want]:
        del b["findings"][fid]
    for fid, (ftype, title, sev, bucket, desc, api) in want.items():
        if fid in b["findings"]:
            continue
        now = _now()
        f = _finding(ftype, title, desc + " (Vyomi rule, grade C.)", sev, "POLICY", bucket,
                     policyDetails={"action": {"actionType": "AWS_API_CALL", "apiCallDetails": {"api": api, "apiServiceName": "s3.amazonaws.com", "firstSeen": now, "lastSeen": now}},
                                    "actor": {"ipAddressDetails": {}, "userIdentity": {"type": "Root"}}})
        f["id"] = fid
        b["findings"][fid] = f


# ── filtering ─────────────────────────────────────────────────────────────────────────
def _get(obj, dotted):
    for p in dotted.split("."):
        if isinstance(obj, dict):
            obj = obj.get(p)
        else:
            return None
    return obj


def _match(f, criterion) -> bool:
    for k, cond in (criterion or {}).items():
        v = _get(f, k)
        if "eq" in cond and str(v) not in [str(x) for x in cond["eq"]] and not (isinstance(v, bool) and str(v).lower() in [str(x).lower() for x in cond["eq"]]):
            return False
        if "neq" in cond and str(v) in [str(x) for x in cond["neq"]]:
            return False
        for op, fn in (("gt", lambda a, c: a > c), ("gte", lambda a, c: a >= c), ("lt", lambda a, c: a < c), ("lte", lambda a, c: a <= c)):
            if op in cond:
                try:
                    if not fn(float(v), float(cond[op])):
                        return False
                except (TypeError, ValueError):
                    return False
    return True


def _page(items, p):
    n = int(p.get("maxResults") or 50)
    start = int(p.get("nextToken") or 0)
    chunk = items[start:start + n]
    return chunk, (str(start + n) if start + n < len(items) else None)


# ── bucket inventory ──────────────────────────────────────────────────────────────────
def describe_buckets(store, b, inv, p):
    rows = []
    jobs_by_bucket = {}
    for j in b["jobs"].values():
        for bd in j["s3JobDefinition"].get("bucketDefinitions") or []:
            for n in bd.get("buckets") or []:
                jobs_by_bucket[n] = j
    for name, meta in sorted(store.buckets.items()):
        ib = (inv or {}).get("buckets", {}).get(name, {})
        objs = _keys(store, name)
        size = sum(int(v.get("size") or 0) for _, v in objs)
        classifiable = [(k, v) for k, v in objs if int(v.get("size") or 0) <= MAX_BYTES and _ext(k) in _TEXT_EXT | {""}]
        enc = bool(ib.get("encrypted"))
        public = bool(ib.get("policy_public"))
        j = jobs_by_bucket.get(name)
        pab = str(ib.get("pab") or "")
        rows.append({"accountId": ACCOUNT, "bucketArn": _bucket_arn(name), "bucketCreatedAt": (meta or {}).get("created") or _now(), "bucketName": name,
                     "classifiableObjectCount": len(classifiable), "classifiableSizeInBytes": sum(int(v.get("size") or 0) for _, v in classifiable),
                     "jobDetails": {"isDefinedInJob": "TRUE" if j else "FALSE", "isMonitoredByJob": "TRUE" if j and j["jobType"] == "SCHEDULED" else "FALSE",
                                    **({"lastJobId": j["jobId"], "lastJobRunTime": j.get("lastRunTime")} if j else {})},
                     "objectCount": len(objs), "objectCountByEncryptionType": {"customerManaged": 0, "kmsManaged": 0, "s3Managed": len(objs) if enc else 0,
                                                                                "unencrypted": 0 if enc else len(objs), "unknown": 0},
                     "publicAccess": {"effectivePermission": "PUBLIC" if public else "NOT_PUBLIC",
                                      "permissionConfiguration": {"accountLevelPermissions": {"blockPublicAccess": {}},
                                                                  "bucketLevelPermissions": {"blockPublicAccess": {"blockPublicAcls": "false" not in pab.lower() and bool(pab),
                                                                                                                   "blockPublicPolicy": "false" not in pab.lower() and bool(pab)},
                                                                                            "bucketPolicy": {"allowsPublicReadAccess": public, "allowsPublicWriteAccess": False}}}},
                     "region": REGION, "sensitivityScore": 0, "sharedAccess": "EXTERNAL" if public else "NOT_SHARED", "sizeInBytes": size,
                     "sizeInBytesCompressed": 0, "unclassifiableObjectCount": {"fileType": len(objs) - len(classifiable), "storageClass": 0, "total": len(objs) - len(classifiable)},
                     "unclassifiableObjectSizeInBytes": {"fileType": 0, "storageClass": 0, "total": 0},
                     "versioning": str((meta or {}).get("versioning", "Disabled")) == "Enabled", "tags": []})
    crit = p.get("criteria") or {}
    rows = [r for r in rows if _match(r, {k: v for k, v in crit.items() if k in ("bucketName",)}) and _prefix_ok(r, crit)]
    return rows


_TEXT_EXT = {"txt", "csv", "json", "log", "md", "tsv", "xml", "yaml", "yml", "html", "env", "conf", "ini", "pem", "key", "sql", "py", "js"}


def _prefix_ok(r, crit):
    c = crit.get("bucketName") or {}
    if "prefix" in c and not r["bucketName"].startswith(c["prefix"]):
        return False
    if "eq" in c and r["bucketName"] not in c["eq"]:
        return False
    return True


# ── dispatch ──────────────────────────────────────────────────────────────────────────
def dispatch(store, method: str, path: str, body: bytes, inventory=None, persist=None):
    """rest-json router. `inventory()` -> secscan_core.aws_collect dict (policy-finding rules); `persist()` flushes the store."""
    path = path.split("?", 1)[0].rstrip("/") or "/"
    try:
        p = json.loads(body) if body else {}
    except ValueError:
        return _err_resp(_Err("ValidationException", "invalid JSON body"))
    b = _bag(store)
    try:
        out = _route(store, b, method, path, p, inventory)
    except _Err as e:
        return _err_resp(e)
    if method != "GET" and persist:
        try:
            persist()
        except Exception:
            pass
    return out


def _route(store, b, method, path, p, inventory):
    inv = lambda: (inventory() if inventory else {"buckets": {}})  # noqa: E731
    if path == "/macie":
        if method == "POST":
            if b["session"] and b["session"]["status"] != "DISABLED":
                raise _Err("ConflictException", "Macie is already enabled.", 409)
            now = _now()
            b["session"] = {"createdAt": now, "updatedAt": now, "status": p.get("status") or "ENABLED",
                            "findingPublishingFrequency": p.get("findingPublishingFrequency") or "FIFTEEN_MINUTES",
                            "serviceRole": f"arn:aws:iam::{ACCOUNT}:role/aws-service-role/macie.amazonaws.com/AWSServiceRoleForAmazonMacie"}
            refresh_policy_findings(store, b, inv())
            return _resp(200, {})
        if method == "GET":
            _need(b)
            return _resp(200, dict(b["session"]))
        if method == "PATCH":
            _need(b)
            for k in ("status", "findingPublishingFrequency"):
                if p.get(k):
                    b["session"][k] = p[k]
            b["session"]["updatedAt"] = _now()
            return _resp(200, {})
        if method == "DELETE":
            _need(b)
            b["session"] = None
            return _resp(200, {})
    _need(b)
    # classification jobs
    if path == "/jobs" and method == "POST":
        return _create_job(store, b, p, inv)
    if path == "/jobs/list" and method == "POST":
        items = [{"jobId": j["jobId"], "name": j["name"], "jobStatus": j["jobStatus"], "jobType": j["jobType"], "createdAt": j["createdAt"],
                  "bucketDefinitions": j["s3JobDefinition"].get("bucketDefinitions") or [], "userPausedDetails": j.get("userPausedDetails") or {}}
                 for j in b["jobs"].values()]
        crit = (p.get("filterCriteria") or {}).get("includes") or []
        for c in crit:
            if c.get("key") == "jobStatus":
                items = [i for i in items if i["jobStatus"] in c.get("values", [])]
        chunk, nxt = _page(items, p)
        return _resp(200, {"items": chunk, **({"nextToken": nxt} if nxt else {})})
    m = re.match(r"^/jobs/([^/]+)$", path)
    if m:
        j = b["jobs"].get(m.group(1))
        if not j:
            raise _Err("ResourceNotFoundException", f"Classification job {m.group(1)} not found.", 404)
        if method == "GET":
            return _resp(200, {k: v for k, v in j.items() if not k.startswith("_")})
        if method == "PATCH":
            st = p.get("jobStatus")
            if st not in ("RUNNING", "PAUSED", "CANCELLED"):
                raise _Err("ValidationException", "jobStatus must be RUNNING, PAUSED or CANCELLED")
            if j["jobStatus"] == "CANCELLED":
                raise _Err("ConflictException", "The job is cancelled and cannot be updated.", 409)
            j["jobStatus"] = st
            return _resp(200, {})
    # custom data identifiers
    if path == "/custom-data-identifiers" and method == "POST":
        return _create_cdi(b, p)
    if path == "/custom-data-identifiers/list" and method == "POST":
        items = [{"arn": c_arn(i), "createdAt": c["createdAt"], "description": c.get("description", ""), "id": i, "name": c["name"]}
                 for i, c in b["cdis"].items() if not c.get("deleted")]
        chunk, nxt = _page(items, p)
        return _resp(200, {"items": chunk, **({"nextToken": nxt} if nxt else {})})
    if path == "/custom-data-identifiers/get" and method == "POST":
        ids = p.get("ids") or []
        return _resp(200, {"customDataIdentifiers": [_cdi_out(b["cdis"][i], i) for i in ids if i in b["cdis"] and not b["cdis"][i].get("deleted")],
                           "notFoundIdentifierIds": [i for i in ids if i not in b["cdis"] or b["cdis"][i].get("deleted")]})
    m = re.match(r"^/custom-data-identifiers/([^/]+)$", path)
    if m:
        c = b["cdis"].get(m.group(1))
        if not c or c.get("deleted"):
            raise _Err("ResourceNotFoundException", "Custom data identifier not found.", 404)
        if method == "GET":
            return _resp(200, _cdi_out(c, m.group(1)))
        if method == "DELETE":
            c["deleted"] = True
            return _resp(200, {})
    if path == "/custom-data-identifiers/test" and method == "POST":
        try:
            rx = re.compile(p.get("regex", ""))
        except re.error as e:
            raise _Err("ValidationException", f"invalid regex: {e}")
        return _resp(200, {"matchCount": len(rx.findall(p.get("sampleText", "")))})
    if path == "/managed-data-identifiers/list" and method == "POST":
        return _resp(200, {"items": [{"category": MANAGED[i][0], "id": i} for i in MANAGED]})
    # findings
    if path in ("/findings", "/findings/describe", "/findings/statistics", "/findings/sample"):
        refresh_policy_findings(store, b, inv())
    if path == "/findings/describe" and method == "POST":
        return _resp(200, {"findings": [b["findings"][i] for i in p.get("findingIds") or [] if i in b["findings"]]})
    if path == "/findings" and method == "POST":
        rows = [f for f in b["findings"].values() if _match(f, ((p.get("findingCriteria") or {}).get("criterion")))]
        sc = p.get("sortCriteria") or {}
        rows.sort(key=lambda f: str(_get(f, sc.get("attributeName") or "updatedAt")), reverse=(sc.get("orderBy", "DESC") == "DESC"))
        chunk, nxt = _page([f["id"] for f in rows], p)
        return _resp(200, {"findingIds": chunk, **({"nextToken": nxt} if nxt else {})})
    if path == "/findings/statistics" and method == "POST":
        gb = p.get("groupBy")
        if gb not in ("resourcesAffected.s3Bucket.name", "type", "classificationDetails.jobId", "severity.description"):
            raise _Err("ValidationException", "groupBy must be one of resourcesAffected.s3Bucket.name, type, classificationDetails.jobId, severity.description")
        counts = {}
        for f in b["findings"].values():
            if _match(f, ((p.get("findingCriteria") or {}).get("criterion"))):
                k = _get(f, gb)
                if k is not None:
                    counts[k] = counts.get(k, 0) + 1
        items = [{"groupKey": k, "count": n} for k, n in sorted(counts.items(), key=lambda x: -x[1])]
        if p.get("size"):
            items = items[:int(p["size"])]
        return _resp(200, {"countsByGroup": items})
    if path == "/findings/sample" and method == "POST":
        types = p.get("findingTypes") or ["SensitiveData:S3Object/Credentials", POLICY_TYPES[0]]
        for t in types:
            fid = _fid("sample", t, uuid.uuid4().hex)
            cat = "POLICY" if t.startswith("Policy:") else "CLASSIFICATION"
            f = _finding(t, f"[SAMPLE] {t}", "[SAMPLE] Generated by CreateSampleFindings. Vyomi rule sample, not a detection.", "Medium", cat, "vyomi-sample-bucket",
                         None if cat == "POLICY" else "sample/object.txt", 0)
            f["sample"] = True
            f["id"] = fid
            b["findings"][fid] = f
        return _resp(200, {})
    # bucket inventory
    if path == "/datasources/s3" and method == "POST":
        rows = describe_buckets(store, b, inv(), p)
        chunk, nxt = _page(rows, p)
        return _resp(200, {"buckets": chunk, **({"nextToken": nxt} if nxt else {})})
    if path == "/datasources/s3/statistics" and method == "POST":
        rows = describe_buckets(store, b, inv(), {})
        return _resp(200, {"bucketCount": len(rows), "classifiableObjectCount": sum(r["classifiableObjectCount"] for r in rows),
                           "classifiableSizeInBytes": sum(r["classifiableSizeInBytes"] for r in rows),
                           "bucketCountByEffectivePermission": {"publiclyAccessible": sum(r["publicAccess"]["effectivePermission"] == "PUBLIC" for r in rows),
                                                                "publiclyReadable": 0, "publiclyWritable": 0, "unknown": 0},
                           "bucketCountByEncryptionType": {"kmsManaged": 0, "s3Managed": 0, "unencrypted": len(rows), "unknown": 0},
                           "bucketCountBySharedAccessType": {"external": sum(r["sharedAccess"] == "EXTERNAL" for r in rows), "internal": 0,
                                                             "notShared": sum(r["sharedAccess"] == "NOT_SHARED" for r in rows), "unknown": 0},
                           "objectCount": sum(r["objectCount"] for r in rows), "sizeInBytes": sum(r["sizeInBytes"] for r in rows)})
    m = re.match(r"^/tags/(.+)$", path)
    if m:
        t = b["tags"].setdefault(m.group(1), {})
        if method == "GET":
            return _resp(200, {"tags": dict(t)})
        if method == "POST":
            t.update(p.get("tags") or {})
            return _resp(204)
    raise _Err("ResourceNotFoundException", f"Unknown Macie operation: {method} {path}", 404)


def _cdi_out(c, i):
    return {"arn": c_arn(i), "createdAt": c["createdAt"], "deleted": False, "description": c.get("description", ""), "id": i, "ignoreWords": c.get("ignoreWords") or [],
            "keywords": c.get("keywords") or [], "maximumMatchDistance": c.get("maximumMatchDistance", 50), "name": c["name"], "regex": c["regex"],
            "severityLevels": c.get("severityLevels") or [], "tags": c.get("tags") or {}}


def _create_cdi(b, p):
    name, rx = p.get("name"), p.get("regex")
    if not name or not rx:
        raise _Err("ValidationException", "name and regex are required")
    if len(rx) > 500:
        raise _Err("ValidationException", "regex is limited to 500 characters")
    try:
        re.compile(rx)
    except re.error as e:
        raise _Err("ValidationException", f"regex is not valid: {e}")
    if len(p.get("keywords") or []) > 50:
        raise _Err("ValidationException", "at most 50 keywords")
    if len(b["cdis"]) >= 10000:
        raise _Err("ServiceQuotaExceededException", "custom data identifier quota reached", 402)
    cid = uuid.uuid4().hex[:24]
    b["cdis"][cid] = {"id": cid, "name": name, "regex": rx, "keywords": p.get("keywords") or [], "ignoreWords": p.get("ignoreWords") or [],
                      "maximumMatchDistance": int(p.get("maximumMatchDistance") or 50), "description": p.get("description", ""),
                      "severityLevels": p.get("severityLevels") or [], "tags": p.get("tags") or {}, "createdAt": _now()}
    return _resp(200, {"customDataIdentifierId": cid})


def _create_job(store, b, p, inv):
    name, d = p.get("name"), p.get("s3JobDefinition") or {}
    jt = p.get("jobType") or "ONE_TIME"
    if not name or jt not in ("ONE_TIME", "SCHEDULED"):
        raise _Err("ValidationException", "name and jobType (ONE_TIME|SCHEDULED) are required")
    bds = d.get("bucketDefinitions") or []
    if not bds and not d.get("bucketCriteria"):
        raise _Err("ValidationException", "s3JobDefinition.bucketDefinitions is required")
    for bd in bds:
        for n in bd.get("buckets") or []:
            if not store.bucket_exists(n):
                raise _Err("ValidationException", f"The S3 bucket {n} does not exist.")
    for cid in p.get("customDataIdentifierIds") or []:
        if cid not in b["cdis"] or b["cdis"][cid].get("deleted"):
            raise _Err("ResourceNotFoundException", f"Custom data identifier {cid} not found.", 404)
    tok = p.get("clientToken")
    if tok:
        for j in b["jobs"].values():
            if j.get("_token") == tok:
                return _resp(200, {"jobArn": j["jobArn"], "jobId": j["jobId"]})
    jid = uuid.uuid4().hex
    now = _now()
    job = {"jobId": jid, "jobArn": f"arn:aws:macie2:{REGION}:{ACCOUNT}:classification-job/{jid}", "name": name, "jobType": jt, "jobStatus": "RUNNING",
           "createdAt": now, "description": p.get("description", ""), "s3JobDefinition": d, "customDataIdentifierIds": p.get("customDataIdentifierIds") or [],
           "managedDataIdentifierSelector": p.get("managedDataIdentifierSelector") or "ALL", "managedDataIdentifierIds": p.get("managedDataIdentifierIds") or [],
           "samplingPercentage": int(p.get("samplingPercentage") or 100), "initialRun": bool(p.get("initialRun", True)), "tags": p.get("tags") or {},
           "statistics": {"approximateNumberOfObjectsToProcess": 0.0, "numberOfRuns": 0.0}, "userPausedDetails": {}, "_token": tok}
    b["jobs"][jid] = job
    if jt == "ONE_TIME" or job["initialRun"]:
        n = run_job(store, b, job, inv())
        job["statistics"] = {"approximateNumberOfObjectsToProcess": float(n), "numberOfRuns": 1.0}
        job["lastRunTime"] = _now()
        job["lastRunErrorStatus"] = {"code": "NONE"}
        job["jobStatus"] = "COMPLETE" if jt == "ONE_TIME" else "IDLE"
    else:
        job["jobStatus"] = "IDLE"
    return _resp(200, {"jobArn": job["jobArn"], "jobId": jid})
