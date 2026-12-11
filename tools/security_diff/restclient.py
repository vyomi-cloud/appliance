"""GCP / Azure REST client (OAuth bearer). One class, two clouds; returns the same Response as the AWS client.

A step is {op (label), method, path, query?, params? (JSON body), headers?, data_plane?, vault?}.
- GCP: real side talks to https://<case.real_host><path>; Vyomi gets the same path on its endpoint.
- Azure ARM: real side https://management.azure.com<path>; Key Vault data plane (step.data_plane == "keyvault", step.vault)
  goes to https://<vault>.vault.azure.net<path> on the real side, and on Vyomi either to the Host header (default, works on the
  router/Nano) or to /azure-data/keyvault/<vault><path> (VYOMI_DIFF_AZURE_KV_MODE=path, the Docker appliance form).
`ctx` holds the per-side template variables (project / subscription / run) the runner seeds into every case.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

from .awsclient import Response


class RestClient:
    def __init__(self, cloud, base_url, token, ctx=None, real=False, kv_mode="host", timeout=30.0, opener=None):
        self.cloud, self.base_url, self.token, self.ctx = cloud, base_url.rstrip("/") if base_url else "", token, dict(ctx or {})
        self.real, self.kv_mode, self.timeout = real, kv_mode, timeout
        self._open = opener or urllib.request.urlopen

    def url_for(self, case, step):
        path, headers = step["path"], {}
        if self.real:
            if self.cloud == "azure" and step.get("data_plane") == "keyvault":
                host = "%s.vault.azure.net" % step["vault"]
            elif self.cloud == "azure":
                host = "management.azure.com"
            else:
                host = case.get("real_host") or "www.googleapis.com"
            base = "https://" + host
        else:
            base = self.base_url
            if self.cloud == "azure" and step.get("data_plane") == "keyvault":
                if self.kv_mode == "path":
                    path = "/azure-data/keyvault/%s%s" % (step["vault"], path)
                else:
                    headers["Host"] = "%s.vault.azure.net" % step["vault"]
        q = step.get("query") or {}
        qs = ("?" + urllib.parse.urlencode(q)) if q else ""
        return base + path + qs, headers

    def call(self, case, step) -> Response:
        method = step.get("method", "GET").upper()
        url, extra = self.url_for(case, step)
        body = b""
        headers = {"Authorization": "Bearer %s" % self.token, "Accept": "application/json"}
        headers.update(extra)
        headers.update(step.get("headers") or {})
        if method in ("POST", "PUT", "PATCH") and (step.get("params") is not None):
            body = json.dumps(step["params"]).encode()
            headers["Content-Type"] = "application/json"
        elif method in ("POST", "PUT", "PATCH"):
            headers["Content-Length"] = "0"
        req = urllib.request.Request(url, data=body if method not in ("GET", "HEAD", "DELETE") or body else None, method=method, headers=headers)
        try:
            with self._open(req, timeout=self.timeout) as r:
                return self._parse(r.status, r.read().decode("utf-8", "replace"), dict(r.headers))
        except urllib.error.HTTPError as e:
            return self._parse(e.code, e.read().decode("utf-8", "replace"), dict(e.headers or {}))
        except Exception as e:
            return Response(0, None, "ConnectionError", str(e))

    @staticmethod
    def _parse(status, text, headers) -> Response:
        obj = None
        if text.strip():
            try:
                obj = json.loads(text)
            except ValueError:
                obj = None
        code = msg = ""
        if status >= 400:
            err = obj.get("error") if isinstance(obj, dict) else None
            if isinstance(err, dict):
                # GCP: error.status ("NOT_FOUND"); Azure: error.code ("SecretNotFound")
                code = str(err.get("status") or err.get("code") or "")
                msg = str(err.get("message") or "")
            elif isinstance(err, str):
                code = err
            if not code:
                h = {k.lower(): v for k, v in headers.items()}
                code = h.get("x-ms-error-code", "") or "HTTP%d" % status
        return Response(status, obj, code, msg, text, headers)


def check_real_gcp(env, opener=None):
    """Read-only: the token must see exactly VYOMI_DIFF_REAL_GCP_PROJECT. Returns the project id or raises SafetyError."""
    from .safety import SafetyError
    proj = env["VYOMI_DIFF_REAL_GCP_PROJECT"]
    c = RestClient("gcp", "", env["VYOMI_DIFF_REAL_GCP_TOKEN"], real=True, opener=opener)
    r = c.call({"real_host": "cloudresourcemanager.googleapis.com"}, {"method": "GET", "path": "/v1/projects/%s" % proj})
    if r.status != 200 or not isinstance(r.body, dict) or r.body.get("projectId") != proj:
        raise SafetyError("could not verify real GCP project %s (%s %s)" % (proj, r.status, r.code))
    return proj


def check_real_azure(env, opener=None):
    from .safety import SafetyError
    sub = env["VYOMI_DIFF_REAL_AZURE_SUBSCRIPTION"]
    c = RestClient("azure", "", env["VYOMI_DIFF_REAL_AZURE_TOKEN"], real=True, opener=opener)
    r = c.call({}, {"method": "GET", "path": "/subscriptions/%s" % sub, "query": {"api-version": "2022-12-01"}})
    if r.status != 200 or not isinstance(r.body, dict) or r.body.get("subscriptionId") != sub:
        raise SafetyError("could not verify real Azure subscription %s (%s %s)" % (sub, r.status, r.code))
    return sub
