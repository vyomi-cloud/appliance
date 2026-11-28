# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""The simulator's externally-visible origin for the CURRENT request.

User-facing URLs (SQS QueueUrl, SNS unsubscribe, API Gateway invoke URL, ...) must point at the simulator
the client actually reached (localhost, a LAN host or a tunnel), never at the real cloud's hostname.
The front door (offline middleware / Nano wire router) calls ``set_from_headers`` once per request; cores call ``origin()``.
Pure stdlib so it vendors verbatim into the Nano bundle.
"""
from contextvars import ContextVar

_ORIGIN: ContextVar[str] = ContextVar("vyomi_public_origin", default="")


def set_from_headers(headers) -> str:
    hl = {str(k).lower(): v for k, v in (headers or {}).items()}
    host = hl.get("x-forwarded-host") or hl.get("host") or ""
    if not host:
        return ""
    base = f"{(hl.get('x-forwarded-proto') or 'http').split(',')[0].strip()}://{host.split(',')[0].strip()}"
    _ORIGIN.set(base)
    return base


def origin() -> str:
    """`http(s)://host[:port]` of this request ('' when unknown, e.g. a background task)."""
    return _ORIGIN.get()


def rewrite_app_hosts(text: str, origin: str) -> str:
    """App Service `<app>.azurewebsites.net` -> `<simulator host>/azure-data/site/<app>` (the front door that serves the app on the host the
    client reached). With a scheme (`https://app.azurewebsites.net/api/x`) the origin is used; bare host names get host[:port]/path.
    `<app>.scm.azurewebsites.net` has no route and is left alone."""
    import re
    if not origin or "azurewebsites.net" not in text:
        return text
    hostport = origin.split("://", 1)[-1]
    pat = re.compile(r"(https?://)?(?<![.\w-])([a-z0-9][a-z0-9-]*)\.azurewebsites\.net")
    return pat.sub(lambda m: (origin if m.group(1) else hostport) + "/azure-data/site/" + m.group(2), text)


def patch_arm_response(path: str, status: int, out, base: str):
    """Make the user-facing endpoints in an ARM response point at the simulator host the client reached (`base` = scheme://host[:port]).
    ONE implementation for both front doors: the offline/relay router's `azure-arm` branch and Nano's in-page ARM dispatch
    (wasm/providers/registry.py `_arm_dispatch`, which calls AzureArm directly and so never passes through the router)."""
    import json
    low = (path or "").lower()
    if not base or status >= 300:
        return out
    if isinstance(out, (dict, list)) and "microsoft.web" in low:            # App Service host names -> /azure-data/site/<app> on the request host
        txt = json.dumps(out)
        if "azurewebsites.net" in txt:
            out = json.loads(rewrite_app_hosts(txt, base))
    if isinstance(out, dict) and "databaseaccounts" in low:                  # Cosmos: the SQL API is served at the origin root
        for rec in (out.get("value") if isinstance(out.get("value"), list) else [out]):
            if isinstance(rec, dict) and str(rec.get("type", "")).lower() == "microsoft.documentdb/databaseaccounts":
                rec.setdefault("properties", {})["documentEndpoint"] = base + "/"
    if isinstance(out, dict) and "storageaccounts" in low:                   # primaryEndpoints on the host the client reached
        from core import azure_storage_ext_core as _sx
        _sx.patch_view_endpoints(out, base)
    return out
