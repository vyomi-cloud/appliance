"""Tiny AWS wire client (query / json / rest-json) over urllib. Returns Response(status, code, body)."""
from __future__ import annotations

import json
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from urllib.parse import quote

from . import sigv4


@dataclass
class Response:
    status: int
    body: object = None
    code: str = ""          # error code ("" on success)
    message: str = ""
    raw: str = ""
    headers: dict = field(default_factory=dict)


def flatten_query(params, prefix=""):
    """Query-protocol parameter flattening: lists -> Name.member.N, dicts -> Name.Key."""
    out = []
    if isinstance(params, dict):
        for k, v in params.items():
            out += flatten_query(v, "%s.%s" % (prefix, k) if prefix else k)
    elif isinstance(params, (list, tuple)):
        for i, v in enumerate(params, 1):
            out += flatten_query(v, "%s.member.%d" % (prefix, i))
    elif isinstance(params, bool):
        out.append((prefix, "true" if params else "false"))
    elif params is not None:
        out.append((prefix, str(params)))
    return out


def _strip(tag):
    return tag.rsplit("}", 1)[-1]


def xml_to_obj(el):
    kids = list(el)
    if not kids:
        return (el.text or "").strip()
    if all(_strip(k.tag) == "member" for k in kids):
        return [xml_to_obj(k) for k in kids]
    return {_strip(k.tag): xml_to_obj(k) for k in kids}


class AwsClient:
    def __init__(self, base_url, access_key, secret_key, region="us-east-1", session_token="", timeout=30.0, opener=None, ctx=None):
        self.ctx = dict(ctx or {})
        self.base_url, self.ak, self.sk, self.region, self.token, self.timeout = base_url.rstrip("/"), access_key, secret_key, region, session_token, timeout
        self._open = opener or urllib.request.urlopen

    def call(self, case: dict, step: dict) -> Response:
        proto, svc = case.get("protocol", "json"), case["signing_name"]
        op, params = step.get("op", ""), step.get("params") or {}
        headers, method, path, body = {}, "POST", "/", b""
        if proto == "query":
            form = [("Action", op), ("Version", case["api_version"])] + flatten_query(params)
            body = "&".join("%s=%s" % (quote(k, safe=""), quote(v, safe="")) for k, v in form).encode()
            headers["content-type"] = "application/x-www-form-urlencoded; charset=utf-8"
        elif proto == "json":
            body = json.dumps(params).encode()
            headers["content-type"] = "application/x-amz-json-%s" % case.get("json_version", "1.1")
            headers["x-amz-target"] = "%s.%s" % (case["target_prefix"], op)
        else:  # rest-json
            method, path = step.get("method", "GET").upper(), step["path"]
            if method != "GET" and params:
                body = json.dumps(params).encode()
                headers["content-type"] = "application/json"
        url = self.base_url + path
        h = sigv4.sign(method, url, headers, body, self.ak, self.sk, self.region, svc, self.token)
        return self._send(url, method, h, body, proto)

    def _send(self, url, method, headers, body, proto) -> Response:
        req = urllib.request.Request(url, data=body if method != "GET" else None, method=method, headers=headers)
        try:
            with self._open(req, timeout=self.timeout) as r:
                return self._parse(r.status, r.read().decode("utf-8", "replace"), dict(r.headers), proto)
        except urllib.error.HTTPError as e:
            return self._parse(e.code, e.read().decode("utf-8", "replace"), dict(e.headers or {}), proto)
        except Exception as e:  # connection refused etc.
            return Response(0, None, "ConnectionError", str(e))

    @staticmethod
    def _parse(status, text, headers, proto) -> Response:
        obj, code, msg = None, "", ""
        if text.strip().startswith("<"):
            try:
                root = ET.fromstring(text)
                obj = xml_to_obj(root)
                if isinstance(obj, dict) and "Error" in obj:
                    code, msg = obj["Error"].get("Code", ""), obj["Error"].get("Message", "")
                elif isinstance(obj, dict) and obj.get("Code"):
                    code, msg = obj.get("Code", ""), obj.get("Message", "")
                # unwrap <XResponse><XResult>..</XResult><ResponseMetadata/></XResponse>
                if isinstance(obj, dict) and not code:
                    res = [k for k in obj if k.endswith("Result")]
                    if res:
                        obj = obj[res[0]]
            except ET.ParseError:
                pass
        elif text.strip():
            try:
                obj = json.loads(text)
            except ValueError:
                obj = None
        if status >= 400 and not code:
            h = {k.lower(): v for k, v in headers.items()}
            t = h.get("x-amzn-errortype") or (obj.get("__type") if isinstance(obj, dict) else "") or (obj.get("Code") if isinstance(obj, dict) else "") or ""
            code = str(t).split("#")[-1].split(":")[0]
            if isinstance(obj, dict):
                msg = obj.get("message") or obj.get("Message") or ""
        return Response(status, obj, code, msg, text, headers)
