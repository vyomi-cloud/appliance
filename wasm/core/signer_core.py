# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""AWS Signer (rest-json, SigV4 signing name `signer`) over the simulator S3 — substrate-independent. NO fastapi/boto3.

Built: signing platforms, PutSigningProfile/GetSigningProfile/ListSigningProfiles/CancelSigningProfile/RevokeSigningProfile,
StartSigningJob over an S3 source object -> signed object written to the destination bucket, DescribeSigningJob/ListSigningJobs,
RevokeSignature, GetRevocationStatus, SignPayload, tags.

Wave 2 adds the permissions API (AddProfilePermission / RemoveProfilePermission / ListProfilePermissions with revision ids and
cross-account principals), real asymmetric signing, and Vyomi extension endpoints (`/vyomi/...`, not AWS APIs): profile public key,
Lambda code-signing-config link, signed-object verification.

SIGNATURES. When the `cryptography` library is importable (the Docker appliance; Pyodide on Nano may or may not ship it) each new
profile gets a real key pair and signs the payload with ECDSA P-384/SHA-384, ECDSA P-256/SHA-256 or RSA-2048 PKCS#1 v1.5/SHA-256
(scheme `vyomi-ecdsa-p384-sha384` etc.); a signature verifies OUTSIDE the simulator against the profile public key
(`openssl dgst -sha384 -verify pub.pem -signature sig payload`), but there is NO certificate chain: the key is not an ACM certificate,
nothing chains to a trusted CA, and Lambda/IoT do not verify it. Without `cryptography` (and for profiles created by wave 1) the
signature is the labelled stand-in HMAC-SHA256(secret, platform || SHA-256(payload)), scheme `vyomi-hmac-sha256-standin`: integrity and
profile attribution inside the simulator only. Every signed artifact and API response states its scheme.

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
try:   # real asymmetric signing when available; the HMAC stand-in stays as the labelled fallback
    from cryptography.hazmat.primitives import hashes as _hashes, serialization as _ser
    from cryptography.hazmat.primitives.asymmetric import ec as _ec, padding as _pad, rsa as _rsa
    from cryptography.exceptions import InvalidSignature as _InvalidSig
    HAVE_CRYPTO = True
except Exception:   # noqa: BLE001
    HAVE_CRYPTO = False
ACTIONS = ("signer:StartSigningJob", "signer:GetSigningProfile", "signer:RevokeSignature", "signer:SignPayload")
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


def _alg_for(platform: str) -> str:
    t = PLATFORMS[platform]["target"]
    return "rsa2048-sha256" if ("RSA" in t or "CC3220SF" in t) else "ecdsa-p384-sha384" if "SHA384" in t else "ecdsa-p256-sha256"


def _new_key(platform: str):
    """-> (scheme, private_pem, public_pem) or None without cryptography."""
    if not HAVE_CRYPTO:
        return None
    alg = _alg_for(platform)
    key = _rsa.generate_private_key(65537, 2048) if alg.startswith("rsa") else _ec.generate_private_key(_ec.SECP384R1() if "p384" in alg else _ec.SECP256R1())
    return ("vyomi-" + alg,
            key.private_bytes(_ser.Encoding.PEM, _ser.PrivateFormat.PKCS8, _ser.NoEncryption()).decode(),
            key.public_key().public_bytes(_ser.Encoding.PEM, _ser.PublicFormat.SubjectPublicKeyInfo).decode())


def _hash(scheme):
    return _hashes.SHA384() if scheme.endswith("sha384") else _hashes.SHA256()


def sign_profile(prof: dict, payload: bytes) -> tuple[str, str, str]:
    """-> (sha256 hex, signature hex, scheme). Asymmetric over the raw payload when the profile has a key, else the HMAC stand-in."""
    digest = hashlib.sha256(payload).hexdigest()
    scheme = prof.get("_scheme")
    if scheme and scheme != SCHEME and HAVE_CRYPTO and prof.get("_key_pem"):
        key = _ser.load_pem_private_key(prof["_key_pem"].encode(), None)
        sig = key.sign(payload, _pad.PKCS1v15(), _hash(scheme)) if "rsa" in scheme else key.sign(payload, _ec.ECDSA(_hash(scheme)))
        return digest, sig.hex(), scheme
    return digest, sign_bytes(prof["_secret"], prof["platformId"], payload)[1], SCHEME


def verify_signature(prof: dict, scheme: str, payload: bytes, sig_hex: str) -> bool:
    if scheme == SCHEME:
        return hmac.compare_digest(sign_bytes(prof["_secret"], prof["platformId"], payload)[1], sig_hex)
    if not (HAVE_CRYPTO and prof.get("_pub_pem")):
        return False
    pub = _ser.load_pem_public_key(prof["_pub_pem"].encode())
    try:
        if "rsa" in scheme:
            pub.verify(bytes.fromhex(sig_hex), payload, _pad.PKCS1v15(), _hash(scheme))
        else:
            pub.verify(bytes.fromhex(sig_hex), payload, _ec.ECDSA(_hash(scheme)))
        return True
    except (_InvalidSig, ValueError):
        return False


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
    scheme = hdr.get("signatureScheme") or SCHEME
    digest = hashlib.sha256(payload).hexdigest()
    job = b["jobs"].get(hdr.get("jobId")) or {}
    if scheme != SCHEME and not HAVE_CRYPTO:
        return {"valid": False, "reason": "this runtime has no cryptography library to verify an asymmetric signature"}
    if digest != hdr.get("sha256") or not verify_signature(prof, scheme, payload, hdr.get("signature", "")):
        return {"valid": False, "reason": "signature does not match the payload"}
    if job.get("isRevoked") or prof["status"] == "Revoked":
        return {"valid": False, "reason": "signature or signing profile is revoked", "revoked": True}
    return {"valid": True, "jobId": hdr["jobId"], "profileName": hdr["profileName"], "scheme": scheme}


def _profile_out(p, full=True):
    d = {"profileName": p["profileName"], "profileVersion": p["profileVersion"], "profileVersionArn": _pv_arn(p["profileName"], p["profileVersion"]),
         "platformId": p["platformId"], "platformDisplayName": PLATFORMS[p["platformId"]]["displayName"], "signatureValidityPeriod": p["signatureValidityPeriod"],
         "status": p["status"], "arn": _p_arn(p["profileName"]), "tags": p.get("tags") or {}, "signingMaterial": p.get("signingMaterial") or {},
         "signingParameters": p.get("signingParameters") or {}, "vyomiSignatureScheme": p.get("_scheme") or SCHEME}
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
        d["signatureScheme"] = j.get("_scheme") or SCHEME
        if j.get("revocationRecord"):
            d["revocationRecord"] = j["revocationRecord"]
    return {k: v for k, v in d.items() if v is not None}


def _page(items, query):
    n = int(query.get("maxResults") or 25)
    start = int(query.get("nextToken") or 0)
    return items[start:start + n], (str(start + n) if start + n < len(items) else None)


def dispatch(store, method: str, path: str, body: bytes, query: dict | None = None, persist=None, lambda_cscs=None):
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
        out = _route(store, b, method, path, p, q, lambda_cscs)
    except _Err as e:
        return _err_resp(e)
    if method != "GET" and persist:
        try:
            persist()
        except Exception:
            pass
    return out


def _route(store, b, method, path, p, q, lambda_cscs=None):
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
    m = re.match(r"^/signing-profiles/([^/]+)/permissions(?:/([^/]+))?$", path)
    if m:
        return _permissions(b, m.group(1), m.group(2), method, p, q)
    m = re.match(r"^/vyomi/signing-profiles/([^/]+)/(public-key|code-signing-configs)$", path)
    if m and method == "GET":
        prof = b["profiles"].get(m.group(1))
        if not prof:
            raise _Err("ResourceNotFoundException", f"Signing profile {m.group(1)} not found.", 404)
        if m.group(2) == "public-key":
            if not prof.get("_pub_pem"):
                raise _Err("ResourceNotFoundException", "This profile uses the HMAC stand-in (no cryptography library when it was created); it has no public key.", 404)
            return _resp(200, {"profileName": m.group(1), "scheme": prof["_scheme"], "publicKeyPem": prof["_pub_pem"],
                               "vyomiNote": "Not an ACM certificate: verifies signatures made by this simulator profile only."})
        arn = _pv_arn(prof["profileName"], prof["profileVersion"])
        cfgs = [c for c in (lambda_cscs() if lambda_cscs else []) if arn in ((c.get("AllowedPublishers") or {}).get("SigningProfileVersionArns") or [])]
        return _resp(200, {"profileVersionArn": arn, "codeSigningConfigs": cfgs, "profileUsable": prof["status"] == "Active",
                           "vyomiNote": "Lambda trusts a deployment that declares this profile version ARN (core/lambda_core); the signature itself is not verified by Lambda."})
    if path == "/vyomi/verify" and method == "POST":
        g = _s3().get_object(store, p.get("bucketName", ""), p.get("key", ""), {}, {})
        if g.status != 200 or not isinstance(g.body, (bytes, bytearray)):
            raise _Err("ResourceNotFoundException", "signed object not found", 404)
        return _resp(200, verify_signed_object(store, bytes(g.body)))
    m = re.match(r"^/signing-profiles/([^/]+)(/revoke)?$", path)
    if m:
        name, rev = m.group(1), m.group(2)
        if method == "PUT" and not rev:
            return _put_profile(b, name, p)
        prof = b["profiles"].get(name)
        if not prof:
            raise _Err("ResourceNotFoundException", f"Signing profile {name} not found.", 404)
        if method == "GET" and not rev:
            if q.get("profileOwner") not in (None, "", ACCOUNT):
                raise _Err("ResourceNotFoundException", f"Signing profile {name} not found in account {q['profileOwner']} (only account {ACCOUNT} is simulated).", 404)
            _authorize(prof, q.get("vyomiCallerAccount"), "signer:GetSigningProfile")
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
                           "overrides": p.get("overrides"), "tags": p.get("tags") or {}, "_secret": secrets.token_hex(32), "createdAt": _iso(),
                           "permissions": [], "revisionId": uuid.uuid4().hex[:16]}
    k = _new_key(pid)
    if k:
        b["profiles"][name].update({"_scheme": k[0], "_key_pem": k[1], "_pub_pem": k[2]})
    else:
        b["profiles"][name]["_scheme"] = SCHEME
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
    if p.get("profileOwner") not in (None, "", ACCOUNT):
        raise _Err("ResourceNotFoundException", f"Signing profile {name} not found in account {p['profileOwner']} (only account {ACCOUNT} is simulated).", 404)
    caller = p.get("vyomiCallerAccount") or ACCOUNT
    _authorize(prof, caller, "signer:StartSigningJob")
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
    digest, sig, scheme = sign_profile(prof, payload)
    hdr = {"jobId": jid, "profileName": name, "profileVersion": prof["profileVersion"], "platformId": prof["platformId"], "sha256": digest,
           "signature": sig, "signatureScheme": scheme,
           "notice": ("Vyomi stand-in: HMAC-SHA256, not a certificate-backed signature." if scheme == SCHEME
                      else "Vyomi simulator key: a real asymmetric signature, but no certificate chain (not an ACM certificate).")}
    out_key = f"{dst.get('prefix') or ''}{jid}"
    _s3().put_object(store, dst["bucketName"], out_key, MAGIC + json.dumps(hdr, sort_keys=True).encode() + b"\n" + payload,
                     {"content-type": "application/octet-stream"})
    now = _now_dt()
    b["jobs"][jid] = {"jobId": jid, "source": {"s3": {"bucketName": src["bucketName"], "key": src["key"], "version": src.get("version") or "null"}},
                      "signedObject": {"s3": {"bucketName": dst["bucketName"], "key": out_key}}, "signingMaterial": prof.get("signingMaterial") or {},
                      "createdAt": _epoch(now), "completedAt": _epoch(now), "status": "Succeeded", "profileName": name, "profileVersion": prof["profileVersion"],
                      "platformId": prof["platformId"], "signatureExpiresAt": _epoch(_validity_end(prof["signatureValidityPeriod"])), "_token": tok,
                      "isRevoked": False, "_scheme": scheme, "jobInvoker": caller if caller == ACCOUNT else f"arn:aws:iam::{caller}:root"}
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
    _authorize(prof, p.get("vyomiCallerAccount"), "signer:SignPayload")
    digest, sig, scheme = sign_profile(prof, payload)
    jid = uuid.uuid4().hex
    b["jobs"][jid] = {"jobId": jid, "source": {"s3": {}}, "signedObject": {}, "createdAt": _epoch(), "completedAt": _epoch(), "status": "Succeeded", "profileName": name,
                      "profileVersion": prof["profileVersion"], "platformId": prof["platformId"], "isRevoked": False, "_scheme": scheme,
                      "signatureExpiresAt": _epoch(_validity_end(prof["signatureValidityPeriod"]))}
    return _resp(200, {"jobId": jid, "jobOwner": ACCOUNT, "metadata": {"signatureScheme": scheme, "sha256": digest}, "signature": base64.b64encode(bytes.fromhex(sig)).decode()})


# ── profile permissions (cross-account sharing) ──────────────────────────────────────────
def _authorize(prof, caller, action):
    """The owner account always may; another account needs a permission statement for the action (principal = its account id or '*')."""
    if not caller or caller == ACCOUNT:
        return
    for st in prof.get("permissions") or []:
        if st["action"] == action and st["principal"] in (caller, "*"):
            return
    raise _Err("AccessDeniedException", f"Account {caller} is not permitted to perform {action} on signing profile {prof['profileName']}.", 403)


def _permissions(b, name, statement_id, method, p, q):
    prof = b["profiles"].get(name)
    if not prof:
        raise _Err("ResourceNotFoundException", f"Signing profile {name} not found.", 404)
    perms = prof.setdefault("permissions", [])
    prof.setdefault("revisionId", uuid.uuid4().hex[:16])

    def check_rev(rev):
        if rev and rev != prof["revisionId"]:
            raise _Err("ConflictException", "The revisionId does not match the current revision of the profile permissions.", 409)

    if method == "GET" and not statement_id:
        return _resp(200, {"revisionId": prof["revisionId"], "policySizeBytes": len(json.dumps(perms)), "permissions": [dict(x) for x in perms]})
    if method == "POST" and not statement_id:
        act, pr, sid = p.get("action"), str(p.get("principal") or ""), p.get("statementId")
        if act not in ACTIONS or not sid or not (pr == "*" or re.match(r"^\d{12}$", pr)):
            raise _Err("ValidationException", f"action must be one of {', '.join(ACTIONS)}, statementId is required and principal must be a 12-digit account id")
        check_rev(p.get("revisionId"))
        if any(x["statementId"] == sid for x in perms):
            raise _Err("ConflictException", f"Statement {sid} already exists.", 409)
        perms.append({"action": act, "principal": pr, "statementId": sid, "profileVersion": p.get("profileVersion") or prof["profileVersion"]})
        prof["revisionId"] = uuid.uuid4().hex[:16]
        return _resp(200, {"revisionId": prof["revisionId"]})
    if method == "DELETE" and statement_id:
        check_rev(q.get("revisionId"))
        n = len(perms)
        perms[:] = [x for x in perms if x["statementId"] != statement_id]
        if len(perms) == n:
            raise _Err("ResourceNotFoundException", f"Statement {statement_id} not found.", 404)
        prof["revisionId"] = uuid.uuid4().hex[:16]
        return _resp(200, {"revisionId": prof["revisionId"]})
    raise _Err("ResourceNotFoundException", f"Unknown Signer operation: {method} permissions", 404)
