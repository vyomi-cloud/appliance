"""Minimal AWS Signature V4 (stdlib only) so the harness runs without boto3."""
from __future__ import annotations

import datetime
import hashlib
import hmac
from urllib.parse import quote, urlsplit


def _h(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def signing_key(secret: str, date: str, region: str, service: str) -> bytes:
    return _h(_h(_h(_h(("AWS4" + secret).encode("utf-8"), date), region), service), "aws4_request")


def sign(method: str, url: str, headers: dict, body: bytes, access_key: str, secret_key: str, region: str, service: str,
         session_token: str = "", now=None) -> dict:
    """Return headers (copy) with Authorization / x-amz-date (/ x-amz-security-token) added."""
    now = now or datetime.datetime.utcnow()
    amzdate, date = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    u = urlsplit(url)
    out = {k: v for k, v in headers.items()}
    out["host"] = u.netloc
    out["x-amz-date"] = amzdate
    if session_token:
        out["x-amz-security-token"] = session_token
    payload_hash = hashlib.sha256(body or b"").hexdigest()
    lower = {k.lower(): " ".join(str(v).split()) for k, v in out.items()}
    names = sorted(lower)
    canon_headers = "".join("%s:%s\n" % (n, lower[n]) for n in names)
    signed = ";".join(names)
    q = sorted((quote(k, safe="-_.~"), quote(v, safe="-_.~")) for k, v in
               (p.split("=", 1) if "=" in p else (p, "") for p in u.query.split("&") if p))
    canon_q = "&".join("%s=%s" % kv for kv in q)
    canon = "\n".join([method.upper(), quote(u.path or "/", safe="/-_.~%"), canon_q, canon_headers, signed, payload_hash])
    scope = "%s/%s/%s/aws4_request" % (date, region, service)
    sts = "\n".join(["AWS4-HMAC-SHA256", amzdate, scope, hashlib.sha256(canon.encode()).hexdigest()])
    sig = hmac.new(signing_key(secret_key, date, region, service), sts.encode(), hashlib.sha256).hexdigest()
    out["Authorization"] = "AWS4-HMAC-SHA256 Credential=%s/%s, SignedHeaders=%s, Signature=%s" % (access_key, scope, signed, sig)
    return out
