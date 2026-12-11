# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""AWS Signer (rest-json, SigV4 signing name `signer`) over the simulator S3 — substrate-independent. NO fastapi/boto3.

Built: signing platforms, PutSigningProfile/GetSigningProfile/ListSigningProfiles/CancelSigningProfile/RevokeSigningProfile,
StartSigningJob over an S3 source object -> signed object written to the destination bucket, DescribeSigningJob/ListSigningJobs,
RevokeSignature, GetRevocationStatus, SignPayload, tags.

THE SIGNATURE IS A STAND-IN. A real Signer signature is a certificate-backed ECDSA/RSA signature that a device or Lambda verifies
against AWS Certificate Manager material. Here each profile owns a random per-profile secret and the "signature" is
HMAC-SHA256(secret, platform || SHA-256(payload)). It proves integrity and profile attribution inside the simulator and supports
revocation checks; it is NOT a PKI signature and will not verify outside the simulator. Every signed artifact and API response says so
(`signatureScheme: "vyomi-hmac-sha256-standin"`).

State: `store.account["signer"]`.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import uuid
from datetime import datetime, timezone, timedelta

ACCOUNT = "123456789012"
REGION = "us-east-1"
SCHEME = "vyomi-hmac-sha256-standin"
MAGIC = b"VYOMI-SIGNER-STANDIN/1\n"
JSON_CT = "application/json"

PLATFORMS = {
    "AWSLambda-SHA384-ECDSA": {"displayName": "AWS Lambda", "partner": "AWSLambda", "target": "SHA384-ECDSA", "category": "AWS", "format": "JSONEmbedded", "maxMb": 250, "rev": True},
    "AmazonFreeRTOS-TI-CC3220SF": {"displayName": "Amazon FreeRTOS SHA1-RSA CC3220SF-Format", "partner": "AmazonFreeRTOS", "target": "TI-CC3220SF", "category": "AWS", "format": "JSON", "maxMb": 16, "rev": False},
    "AmazonFreeRTOS-Default": {"displayName": "Amazon FreeRTOS SHA256-ECDSA", "partner": "AmazonFreeRTOS", "target": "SHA256-ECDSA", "category": "AWS", "format": "JSON", "maxMb": 16, "rev": True},
    "AWSIoTDeviceManagement-SHA256-ECDSA": {"displayName": "AWS IoT Device Management SHA256-ECDSA", "partner": "AWSIoTDeviceManagement", "target": "SHA256-ECDSA", "category": "AWS", "format": "JSONDetached", "maxMb": 4096, "rev": True},
    "Notation-OCI-SHA384-ECDSA": {"displayName": "Notation for OCI SHA384-ECDSA", "partner": "Notation", "target": "OCI-SHA384-ECDSA", "category": "AWS", "format": "JSONDetached", "maxMb": 1, "rev": True},
}


class _Err(Exception):
    def __init__(self, code, msg, status=400):
        self.code, self.msg, self.status = code, msg, status


def _now_dt():
    return datetime.now(timezone.utc)


def _iso(dt=None):
    return (dt or _now_dt()).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _epoch(dt=None):
    return round((dt or _now_dt()).timestamp(), 3)


def _bag(store):
    b = store.account.setdefault("signer", {})
    b.setdefault("profiles", {})
    b.setdefault("jobs", {})
    b.setdefault("tags", {})
    b.setdefault("revoked_profiles", [])
    return b


def _resp(status, doc=None):
    return {"status": status, "headers": {"content-type": JSON_CT, "x-amzn-requestid": "vyomi-signer"}, "body": b"" if doc is None else json.dumps(doc).encode()}


def _err_resp(e):
    return {"status": e.status, "headers": {"content-type": JSON_CT, "x-amzn-errortype": e.code, "x-amzn-requestid": "vyomi-signer"},
            "body": json.dumps({"message": e.msg, "Message": e.msg, "code": e.code}).encode()}


def _s3():
    try:
        from core import s3_object_core as m
    except ImportError:
        import s3_object_core as m  # type: ignore
    return m


def _p_arn(name):
    return f"arn:aws:signer:{REGION}:{ACCOUNT}:/signing-profiles/{name}"


def _pv_arn(name, ver):
    return f"{_p_arn(name)}/{ver}"


def _job_arn(jid):
    return f"arn:aws:signer:{REGION}:{ACCOUNT}:/signing-jobs/{jid}"


def sign_bytes(secret_hex: str, platform: str, payload: bytes) -> tuple[str, str]:
    digest = hashlib.sha256(payload).hexdigest()
    sig = hmac.new(bytes.fromhex(secret_hex), f"{platform}|{digest}".encode(), hashlib.sha256).hexdigest()
    return digest, sig


def verify_signed_object(store, data: bytes) -> dict:
    """Verify a signed artifact produced by StartSigningJob: integrity + profile + revocation. Stand-in scheme only."""
    if not data.startswith(MAGIC):
        return {"valid": False, "reason": "not a Vyomi stand-in signed artifact"}
    try:
        hdr_line, payload = data[len(MAGIC):].split(b"\n", 1)
        hdr = json.loads(hdr_line)
    except Exception:
        return {"valid": False, "reason": "malformed envelope"}
    b = _bag(store)
    prof = b["profiles"].get(hdr.get("profileName"))
    if not prof:
        return {"valid": False, "reason": "signing profile no longer exists"}
    digest, sig = sign_bytes(prof["_secret"], hdr["platformId"], payload)
    job = b["jobs"].get(hdr.get("jobId")) or {}
    if digest != hdr.get("sha256") or not hmac.compare_digest(sig, hdr.get("signature", "")):
        return {"valid": False, "reason": "signature does not match the payload"}
    if job.get("isRevoked") or prof["status"] == "Revoked":
        return {"valid": False, "reason": "signature or signing profile is revoked", "revoked": True}
    return {"valid": True, "jobId": hdr["jobId"], "profileName": hdr["profileName"], "scheme": SCHEME}


def _profile_out(p, full=True):
    d = {"profileName": p["profileName"], "profileVersion": p["profileVersion"], "profileVersionArn": _pv_arn(p["profileName"], p["profileVersion"]),
         "platformId": p["platformId"], "platformDisplayName": PLATFORMS[p["platformId"]]["displayName"], "signatureValidityPeriod": p["signatureValidityPeriod"],
         "status": p["status"], "arn": _p_arn(p["profileName"]), "tags": p.get("tags") or {}, "signingMaterial": p.get("signingMaterial") or {},
         "signingParameters": p.get("signingParameters") or {}}
    if p.get("overrides"):
        d["overrides"] = p["overrides"]
    if p.get("statusReason"):
        d["statusReason"] = p["statusReason"]
    if p.get("revocationRecord"):
        d["revocationRecord"] = p["revocationRecord"]
    return d


def _job_out(j, full=True):
    d = {"jobId": j["jobId"], "source": j["source"], "signedObject": j.get("signedObject") or {}, "signingMaterial": j.get("signingMaterial") or {},
         "createdAt": j["createdAt"], "status": j["status"], "isRevoked": bool(j.get("isRevoked")), "profileName": j["profileName"],
         "profileVersion": j["profileVersion"], "platformId": j["platformId"], "platformDisplayName": PLATFORMS[j["platformId"]]["displayName"],
         "signatureExpiresAt": j.get("signatureExpiresAt"), "jobOwner": ACCOUNT, "jobInvoker": j.get("jobInvoker", ACCOUNT)}
    if full:
        d["completedAt"] = j.get("completedAt")
        d["requestedBy"] = f"arn:aws:iam::{ACCOUNT}:root"
        d["statusReason"] = j.get("statusReason", "")
        d["overrides"] = {}
        d["signingParameters"] = {}
        d["signatureScheme"] = SCHEME
        if j.get("revocationRecord"):
            d["revocationRecord"] = j["revocationRecord"]
    return {k: v for k, v in d.items() if v is not None}


def _page(items, query):
    n = int(query.get("maxResults") or 25)
    start = int(query.get("nextToken") or 0)
    return items[start:start + n], (str(start + n) if start + n < len(items) else None)


def dispatch(store, method: str, path: str, body: bytes, query: dict | None = None, persist=None):
    raw = path
    path = raw.split("?", 1)[0].rstrip("/") or "/"
    q = dict(query or {})
    if "?" in raw:
        for kv in raw.split("?", 1)[1].split("&"):
            k, _, v = kv.partition("=")
            q.setdefault(k, v)
    try:
        p = json.loads(body) if body else {}
    except ValueError:
        return _err_resp(_Err("ValidationException", "invalid JSON body"))
    b = _bag(store)
    try:
        out = _route(store, b, method, path, p, q)
    except _Err as e:
        return _err_resp(e)
    if method != "GET" and persist:
        try:
            persist()
        except Exception:
            pass
    return out


def _route(store, b, method, path, p, q):
    if path == "/signing-platforms" and method == "GET":
        items = [_plat_out(i) for i in PLATFORMS]
        return _resp(200, {"platforms": items})
    m = re.match(r"^/signing-platforms/([^/]+)$", path)
    if m and method == "GET":
        if m.group(1) not in PLATFORMS:
            raise _Err("ResourceNotFoundException", f"Signing platform {m.group(1)} not found.", 404)
        return _resp(200, _plat_out(m.group(1)))
    # profiles
    if path == "/signing-profiles" and method == "GET":
        items = [_profile_out(x) for x in b["profiles"].values() if q.get("includeCanceled") == "true" or x["status"] == "Active"]
        if q.get("platformId"):
            items = [i for i in items if i["platformId"] == q["platformId"]]
        chunk, nxt = _page(items, q)
        return _resp(200, {"profiles": chunk, **({"nextToken": nxt} if nxt else {})})
    m = re.match(r"^/signing-profiles/([^/]+)(/revoke)?$", path)
    if m:
        name, rev = m.group(1), m.group(2)
        if method == "PUT" and not rev:
            return _put_profile(b, name, p)
        prof = b["profiles"].get(name)
        if not prof:
            raise _Err("ResourceNotFoundException", f"Signing profile {name} not found.", 404)
        if method == "GET" and not rev:
            return _resp(200, _profile_out(prof))
        if method == "DELETE" and not rev:
            if prof["status"] == "Revoked":
                raise _Err("ConflictException", "A revoked profile cannot be canceled.", 409)
            prof["status"] = "Canceled"
            return _resp(200)
        if method == "PUT" and rev:
            if not p.get("reason") or not p.get("effectiveTime"):
                raise _Err("ValidationException", "reason and effectiveTime are required")
            if p.get("profileVersion") and p["profileVersion"] != prof["profileVersion"]:
                raise _Err("ResourceNotFoundException", "profileVersion not found.", 404)
            prof["status"] = "Revoked"
            prof["statusReason"] = p["reason"]
            prof["revocationRecord"] = {"revokedAt": _epoch(), "revokedBy": f"arn:aws:iam::{ACCOUNT}:root", "reason": p["reason"]}
            b["revoked_profiles"].append({"profileVersionArn": _pv_arn(name, prof["profileVersion"]), "effectiveTime": p["effectiveTime"]})
            return _resp(200)
    # jobs
    if path == "/signing-jobs" and method == "POST":
        return _start_job(store, b, p)
    if path == "/signing-jobs" and method == "GET":
        items = [_job_out(j, full=False) for j in sorted(b["jobs"].values(), key=lambda j: j["createdAt"], reverse=True)]
        for qk, jk in (("status", "status"), ("platformId", "platformId")):
            if q.get(qk):
                items = [i for i in items if i[jk] == q[qk]]
        if q.get("isRevoked") in ("true", "false"):
            items = [i for i in items if i["isRevoked"] == (q["isRevoked"] == "true")]
        chunk, nxt = _page(items, q)
        return _resp(200, {"jobs": chunk, **({"nextToken": nxt} if nxt else {})})
    if path == "/signing-jobs/with-payload" and method == "POST":
        return _sign_payload(b, p)
    m = re.match(r"^/signing-jobs/([^/]+)(/revoke)?$", path)
    if m:
        j = b["jobs"].get(m.group(1))
        if not j:
            raise _Err("ResourceNotFoundException", f"Signing job {m.group(1)} not found.", 404)
        if method == "GET" and not m.group(2):
            return _resp(200, _job_out(j))
        if method == "PUT" and m.group(2):
            if not p.get("reason"):
                raise _Err("ValidationException", "reason is required")
            if not PLATFORMS[j["platformId"]]["rev"]:
                raise _Err("ValidationException", f"Platform {j['platformId']} does not support revocation.")
            if j.get("isRevoked"):
                raise _Err("ConflictException", "The signature is already revoked.", 409)
            j["isRevoked"] = True
            j["revocationRecord"] = {"reason": p["reason"], "revokedAt": _epoch(), "revokedBy": f"arn:aws:iam::{ACCOUNT}:root"}
            return _resp(200)
    if path == "/revocations" and method == "GET":
        revoked = []
        ja = q.get("jobArn")
        for j in b["jobs"].values():
            if j.get("isRevoked") and (not ja or _job_arn(j["jobId"]) == ja):
                revoked.append(_job_arn(j["jobId"]))
        pva = q.get("profileVersionArn")
        for r in b["revoked_profiles"]:
            if not pva or r["profileVersionArn"] == pva:
                revoked.append(r["profileVersionArn"])
        return _resp(200, {"revokedEntities": revoked})
    m = re.match(r"^/tags/(.+)$", path)
    if m:
        arn = m.group(1)
        t = b["tags"].setdefault(arn, {})
        if method == "GET":
            return _resp(200, {"tags": {**_arn_tags(b, arn), **t}})
        if method == "POST":
            t.update(p.get("tags") or {})
            return _resp(200)
        if method == "DELETE":
            for k in (q.get("tagKeys") or "").split(","):
                t.pop(k, None)
            return _resp(200)
    raise _Err("ResourceNotFoundException", f"Unknown Signer operation: {method} {path}", 404)


def _arn_tags(b, arn):
    for p in b["profiles"].values():
        if _p_arn(p["profileName"]) == arn:
            return p.get("tags") or {}
    return {}


def _plat_out(pid):
    x = PLATFORMS[pid]
    return {"platformId": pid, "displayName": x["displayName"], "partner": x["partner"], "target": x["target"], "category": x["category"],
            "signingConfiguration": {"encryptionAlgorithmOptions": {"allowedValues": ["ECDSA"], "defaultValue": "ECDSA"},
                                     "hashAlgorithmOptions": {"allowedValues": [x["target"].split("-")[0] if x["target"].startswith("SHA") else "SHA256"], "defaultValue": "SHA256"}},
            "signingImageFormat": {"supportedFormats": [x["format"]], "defaultFormat": x["format"]}, "maxSizeInMB": x["maxMb"], "revocationSupported": x["rev"]}


def _put_profile(b, name, p):
    if not re.match(r"^[a-zA-Z0-9_]{2,64}$", name):
        raise _Err("ValidationException", "profileName must match ^[a-zA-Z0-9_]{2,}$")
    pid = p.get("platformId")
    if pid not in PLATFORMS:
        raise _Err("ValidationException", f"platformId {pid} is not a supported signing platform.")
    if name in b["profiles"] and b["profiles"][name]["status"] != "Canceled":
        raise _Err("ConflictException", f"Signing profile {name} already exists.", 409)
    vp = p.get("signatureValidityPeriod") or {"type": "MONTHS", "value": 135}
    if vp.get("type") not in ("DAYS", "MONTHS", "YEARS", "BYTE_COUNT"):
        raise _Err("ValidationException", "signatureValidityPeriod.type must be DAYS, MONTHS or YEARS")
    ver = uuid.uuid4().hex[:10].upper()
    b["profiles"][name] = {"profileName": name, "profileVersion": ver, "platformId": pid, "signatureValidityPeriod": vp, "status": "Active",
                           "signingMaterial": p.get("signingMaterial") or {}, "signingParameters": p.get("signingParameters") or {},
                           "overrides": p.get("overrides"), "tags": p.get("tags") or {}, "_secret": secrets.token_hex(32), "createdAt": _iso()}
    return _resp(200, {"arn": _p_arn(name), "profileVersion": ver, "profileVersionArn": _pv_arn(name, ver)})


def _validity_end(vp):
    now = _now_dt()
    v = int(vp.get("value") or 135)
    t = vp.get("type")
    if t == "DAYS":
        return now + timedelta(days=v)
    if t == "YEARS":
        return now + timedelta(days=365 * v)
    return now + timedelta(days=30 * v)


def _start_job(store, b, p):
    name = p.get("profileName")
    prof = b["profiles"].get(name)
    if not prof:
        raise _Err("ResourceNotFoundException", f"Signing profile {name} not found.", 404)
    if prof["status"] != "Active":
        raise _Err("ValidationException", f"Signing profile {name} is {prof['status']} and cannot sign.")
    tok = p.get("clientRequestToken")
    if not tok:
        raise _Err("ValidationException", "clientRequestToken is required")
    for j in b["jobs"].values():
        if j.get("_token") == tok:
            return _resp(200, {"jobId": j["jobId"], "jobOwner": ACCOUNT})
    src = ((p.get("source") or {}).get("s3") or {})
    dst = ((p.get("destination") or {}).get("s3") or {})
    if not src.get("bucketName") or not src.get("key") or not dst.get("bucketName"):
        raise _Err("ValidationException", "source.s3.bucketName/key and destination.s3.bucketName are required")
    for bk in (src["bucketName"], dst["bucketName"]):
        if not store.bucket_exists(bk):
            raise _Err("ValidationException", f"The S3 bucket {bk} does not exist.")
    g = _s3().get_object(store, src["bucketName"], src["key"], {}, {})
    if g.status != 200 or not isinstance(g.body, (bytes, bytearray)):
        raise _Err("ResourceNotFoundException", f"Source object s3://{src['bucketName']}/{src['key']} not found.", 404)
    payload = bytes(g.body)
    if len(payload) > PLATFORMS[prof["platformId"]]["maxMb"] * 1024 * 1024:
        raise _Err("ValidationException", "Source object exceeds the platform size limit.")
    jid = uuid.uuid4().hex
    digest, sig = sign_bytes(prof["_secret"], prof["platformId"], payload)
    hdr = {"jobId": jid, "profileName": name, "profileVersion": prof["profileVersion"], "platformId": prof["platformId"], "sha256": digest,
           "signature": sig, "signatureScheme": SCHEME, "notice": "Vyomi stand-in: HMAC-SHA256, not a certificate-backed signature."}
    out_key = f"{dst.get('prefix') or ''}{jid}"
    _s3().put_object(store, dst["bucketName"], out_key, MAGIC + json.dumps(hdr, sort_keys=True).encode() + b"\n" + payload,
                     {"content-type": "application/octet-stream"})
    now = _now_dt()
    b["jobs"][jid] = {"jobId": jid, "source": {"s3": {"bucketName": src["bucketName"], "key": src["key"], "version": src.get("version") or "null"}},
                      "signedObject": {"s3": {"bucketName": dst["bucketName"], "key": out_key}}, "signingMaterial": prof.get("signingMaterial") or {},
                      "createdAt": _epoch(now), "completedAt": _epoch(now), "status": "Succeeded", "profileName": name, "profileVersion": prof["profileVersion"],
                      "platformId": prof["platformId"], "signatureExpiresAt": _epoch(_validity_end(prof["signatureValidityPeriod"])), "_token": tok,
                      "isRevoked": False}
    return _resp(200, {"jobId": jid, "jobOwner": ACCOUNT})


def _sign_payload(b, p):
    name = p.get("profileName")
    prof = b["profiles"].get(name)
    if not prof or prof["status"] != "Active":
        raise _Err("ResourceNotFoundException", f"Active signing profile {name} not found.", 404)
    try:
        payload = base64.b64decode(p.get("payload") or "", validate=True)
    except Exception:
        raise _Err("ValidationException", "payload must be base64")
    digest, sig = sign_bytes(prof["_secret"], prof["platformId"], payload)
    jid = uuid.uuid4().hex
    b["jobs"][jid] = {"jobId": jid, "source": {"s3": {}}, "signedObject": {}, "createdAt": _epoch(), "completedAt": _epoch(), "status": "Succeeded", "profileName": name,
                      "profileVersion": prof["profileVersion"], "platformId": prof["platformId"], "isRevoked": False,
                      "signatureExpiresAt": _epoch(_validity_end(prof["signatureValidityPeriod"]))}
    return _resp(200, {"jobId": jid, "jobOwner": ACCOUNT, "metadata": {"signatureScheme": SCHEME, "sha256": digest}, "signature": base64.b64encode(bytes.fromhex(sig)).decode()})
