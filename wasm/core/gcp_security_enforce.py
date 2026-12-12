# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""Live enforcement + audit/SCC output for the GCP security controls - substrate-free, stdlib only.

* VPC Service Controls: `gate()` is called by the wire router before a call reaches Cloud Storage, BigQuery, Cloud KMS or Secret Manager.
  Enforced perimeters (status) deny with the real 403 body; dry-run perimeters (spec, or status without useExplicitDryRunSpec) only log.
* Cloud Armor + IAP on the load-balancer request path: `lb_request()` serves a request through a backend service the way the Google front
  end does (Cloud Armor policy first, then IAP, then the backend). Vyomi has no GCP LB data plane, so the "backend" answers with an echo.
* Output: Cloud Audit Logs `policy` (VpcServiceControlAuditMetadata) and `data_access` (IAP AuthorizeUser) entries, the HTTP LB `requests` log
  with `enforcedSecurityPolicy`/`previewSecurityPolicy`, and Security Command Center findings (source "Vyomi Security Controls").
"""
from __future__ import annotations

import hashlib
import json
import re
import time
import uuid

try:
    from core import gcp_security_core as sec
except ImportError:  # pragma: no cover - Pyodide flat layout
    import gcp_security_core as sec  # type: ignore

SERVICE_OF_SVC = {"gcp-gcs": "storage.googleapis.com", "gcp-bigquery": "bigquery.googleapis.com", "gcp-kms": "cloudkms.googleapis.com",
                  "gcp-secretmanager": "secretmanager.googleapis.com"}
SCC_SOURCE = "3811549930"
_PROJ_IN_PATH = re.compile(r"/projects/([^/:?]+)")
_STATUS_TEXT = {403: "Forbidden", 404: "Not Found", 429: "Too Many Requests", 502: "Bad Gateway", 401: "Unauthorized"}


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%S.000000Z", time.gmtime())


def _h(headers):
    return {str(k).lower(): v for k, v in (headers or {}).items()}


def _project_default(router):
    try:
        pr = router.gcp_project() if callable(router.gcp_project) else router.gcp_project
        return str((pr or {}).get("projectId") or "")
    except Exception:
        return ""


def _identity(h):
    who = h.get("x-vyomi-principal") or h.get("x-cloudlearn-principal") or "admin@vyomi.local"
    if ":" in who:
        return who
    return ("serviceAccount:" if who.endswith("gserviceaccount.com") else "user:") + who


def _method_name(svc, method, path):
    try:
        from core import gcp_audit_core as au
    except ImportError:  # pragma: no cover
        import gcp_audit_core as au  # type: ignore
    d = au.describe(method, path)
    if d:
        return d[1]
    p = path.split("?", 1)[0]
    verb = {"GET": "get", "HEAD": "get", "POST": "create", "PUT": "update", "PATCH": "update", "DELETE": "delete"}.get(method.upper(), method.lower())
    if svc == "gcp-gcs":
        kind = "objects" if "/o" in p.replace("/storage/v1/b/", "/b/").split("/b/", 1)[-1] or p.startswith("/upload/") else "buckets"
        if verb == "get" and p.rstrip("/").endswith(("/b", "/o")):
            verb = "list"
        return "storage.%s.%s" % (kind, verb)
    if svc == "gcp-bigquery":
        return "google.cloud.bigquery.v2.%s" % verb
    if svc == "gcp-kms":
        return "google.cloud.kms.v1.KeyManagementService.%s" % ("Decrypt" if p.endswith(":decrypt") else "Encrypt" if p.endswith(":encrypt") else verb.capitalize())
    return "google.cloud.secretmanager.v1.SecretManagerService.%s" % ("AccessSecretVersion" if p.endswith(":access") else verb.capitalize())


def _target_project(router, svc, path, query):
    q = query or {}
    m = _PROJ_IN_PATH.search(path.split("?", 1)[0])
    if m and m.group(1) != "_":
        return m.group(1)
    p = q.get("project") or q.get("projectId")
    if isinstance(p, list):
        p = p[0] if p else ""
    if p:
        return str(p)
    mb = re.match(r"^(?:/upload)?/storage/v1/b/([^/?]+)", path)
    if mb:
        try:
            meta = router.gcs.buckets.get(mb.group(1)) or {}
            if meta.get("project") or meta.get("projectNumber"):
                return str(meta.get("project") or meta.get("projectNumber"))
        except Exception:
            pass
    return _project_default(router)


def _views(st):
    """-> (enforced views, dry-run views, levels) across every access policy"""
    perims = [p for _n, p in sorted(st["acm_perimeters"].items())]
    levels = dict(st["acm_levels"])
    enf, dry = sec._perimeter_views(perims)
    return enf, dry, levels


def build_call(router, svc, method, path, query, headers):
    h = _h(headers)
    ip = (h.get("x-vyomi-source-ip") or h.get("x-forwarded-for", "").split(",")[0].strip())
    call = {"service": SERVICE_OF_SVC.get(svc, svc), "method": _method_name(svc, method, path), "identity": _identity(h),
            "targetProject": _target_project(router, svc, path, query), "ip": ip, "regionCode": h.get("x-vyomi-source-region", ""),
            "userAgent": h.get("user-agent", "")}
    call["permission"] = call["method"]
    if h.get("x-vyomi-source-project"):
        call["sourceProject"] = h["x-vyomi-source-project"]
    if h.get("x-vyomi-source-network"):
        call["network"] = h["x-vyomi-source-network"]
    return call


def _org_of(st, perimeter_name):
    pol = "accessPolicies/" + perimeter_name.split("/")[1]
    return str((st["acm_policies"].get(pol) or {}).get("parent", "")).replace("organizations/", "")


def policy_entry(st, call, v, resource, target_project, dry_run):
    uid = v["vpcServiceControlsUniqueIdentifier"]
    meta = {"@type": "type.googleapis.com/google.cloud.audit.VpcServiceControlAuditMetadata", "resourceNames": [resource],
            "violationReason": v["reason"], "vpcServiceControlsUniqueId": uid, "dryRun": bool(dry_run), "deviceState": "Unknown",
            "securityPolicyInfo": {"servicePerimeterName": v["perimeter"], "organizationId": _org_of(st, v["perimeter"])}}
    leg = {"servicePerimeter": v["perimeter"], "targetResource": "projects/" + sec._pnum(call["targetProject"]),
           "targetResourcePermissions": []}
    if v["direction"] == "INGRESS":
        if call.get("sourceProject"):
            leg.update(source="projects/" + sec._pnum(call["sourceProject"]), sourceType="Resource")
        elif call.get("network"):
            leg.update(source=call["network"], sourceType="Network")
        else:
            leg.update(source=(call.get("ip") or "unknown"), sourceType="Unknown")
        meta["ingressViolations"] = [leg]
    else:
        leg.update(source="projects/" + sec._pnum(call["sourceProject"]), sourceType="Resource")
        meta["egressViolations"] = [leg]
    who = call["identity"].split(":", 1)[-1]
    proj = target_project
    return {"logName": "projects/%s/logs/cloudaudit.googleapis.com%%2Fpolicy" % proj,
            "resource": {"type": "audited_resource", "labels": {"service": call["service"], "method": call["method"], "project_id": proj}},
            "severity": "ERROR", "timestamp": _now(), "insertId": uuid.uuid4().hex[:20],
            "protoPayload": {"@type": "type.googleapis.com/google.cloud.audit.AuditLog", "serviceName": call["service"], "methodName": call["method"],
                             "resourceName": resource, "authenticationInfo": {"principalEmail": who},
                             "requestMetadata": {"callerIp": call.get("ip") or "127.0.0.1", "callerSuppliedUserAgent": call.get("userAgent") or "vyomi",
                                                 "requestAttributes": {}, "destinationAttributes": {}},
                             "status": {"code": 7, "message": "PERMISSION_DENIED"} if not dry_run else {},
                             "authorizationInfo": [{"resource": resource, "permission": call["method"], "granted": False}], "metadata": meta},
            "labels": {"vyomi.audit": "vpc-sc-violation"}}


def _write_logs(router, entries):
    try:
        from core import gcp_logging_core as lg
    except ImportError:  # pragma: no cover
        import gcp_logging_core as lg  # type: ignore
    try:
        lg.write_entries(router.gcp_logging, None, {"entries": entries})
    except Exception:
        pass


def _scc_state(router):
    bag = router.s3.account
    st = bag.setdefault("gcp_scc", {})
    for k in ("sources", "custom", "overlay", "mutes", "notifs", "seen"):
        st.setdefault(k, {})
    st.setdefault("sent", [])
    return st


def scc_finding(router, project, category, resource, severity, description, props, key):
    """Record (or refresh) a Security Command Center finding in source 'Vyomi Security Controls' for `project`."""
    try:
        st = _scc_state(router)
        parent = "projects/" + project
        sname = "%s/sources/%s" % (parent, SCC_SOURCE)
        st["sources"].setdefault(sname, {"name": sname, "canonicalName": sname, "displayName": "Vyomi Security Controls",
                                         "description": "Findings from VPC Service Controls, Cloud Armor and IAP enforcement (Vyomi behavior engines)."})
        fid = hashlib.sha1(("%s|%s" % (category, key)).encode()).hexdigest()[:24]
        name = "%s/findings/%s" % (sname, fid)
        now = _now()
        old = st["custom"].get(name)
        f = old or {"name": name, "canonicalName": name, "parent": sname, "securityMarks": {"name": name + "/securityMarks", "marks": {}},
                    "createTime": now, "mute": "UNDEFINED"}
        f.update(resourceName=resource, state="ACTIVE", category=category, externalUri="", severity=severity, eventTime=now, findingClass="THREAT",
                 description=description, sourceProperties=dict(props, count=int((old or {}).get("sourceProperties", {}).get("count", 0)) + 1))
        st["custom"][name] = f
        return name
    except Exception:
        return None


def gate(router, svc, method, path, query, headers, body):
    """VPC Service Controls enforcement point. -> None (call proceeds) or a router response dict (the real 403)."""
    service = SERVICE_OF_SVC.get(svc)
    if not service:
        return None
    try:
        bag = router.s3.account
        st = sec._state(bag)
        if not st["acm_perimeters"]:
            return None
        enf, dry, levels = _views(st)
        if not enf and not dry:
            return None
        call = build_call(router, svc, method, path, query, headers)
        enforced = sec.decide_vpcsc(enf, levels, call)
        dry_v = [v for v in sec.decide_vpcsc(dry, levels, call, dry_run=True) if not any(e["perimeter"] == v["perimeter"] and e["reason"] == v["reason"] for e in enforced)]
        if not enforced and not dry_v:
            return None
        proj = call["targetProject"]
        resource = path.split("?", 1)[0].lstrip("/")
        m = re.match(r"^(?:upload/)?storage/v1/b/([^/]+)", resource)
        if m:
            resource = "projects/_/buckets/" + m.group(1)
        entries = [policy_entry(st, call, v, resource, proj, True) for v in dry_v] + [policy_entry(st, call, v, resource, proj, False) for v in enforced]
        _write_logs(router, entries)
        for v in enforced + dry_v:
            scc_finding(router, proj, "VPC_SERVICE_CONTROLS_VIOLATION" if not v["dryRun"] else "VPC_SERVICE_CONTROLS_DRY_RUN_VIOLATION", resource,
                        "HIGH" if not v["dryRun"] else "LOW",
                        "%s call to %s %s by %s %s by perimeter %s (%s)." % (v["direction"].lower(), call["service"], call["method"], call["identity"],
                                                                         "was denied" if not v["dryRun"] else "would be denied", v["perimeter"], v["reason"]),
                        {"vpcServiceControlsUniqueId": v["vpcServiceControlsUniqueIdentifier"], "servicePerimeter": v["perimeter"], "violationReason": v["reason"],
                         "serviceName": call["service"], "methodName": call["method"], "principalEmail": call["identity"].split(":", 1)[-1], "dryRun": v["dryRun"]},
                        v["vpcServiceControlsUniqueIdentifier"])
        try:
            router.s3.persist()
        except Exception:
            pass
        if not enforced:
            return None
        uid = enforced[0]["vpcServiceControlsUniqueIdentifier"]
        msg = "Request is prohibited by organization's policy. vpcServiceControlsUniqueIdentifier: %s" % uid
        err = {"code": 403, "message": msg, "status": "PERMISSION_DENIED",
               "details": [{"@type": "type.googleapis.com/google.rpc.PreconditionFailure",
                            "violations": [{"type": "VPC_SERVICE_CONTROLS", "subject": "%s:%s" % (v["reason"], uid)} for v in enforced]}]}
        if svc == "gcp-gcs":
            err["errors"] = [{"message": msg, "domain": "global", "reason": "forbidden"}]
        return {"status": 403, "headers": {"content-type": "application/json; charset=UTF-8", "x-goog-vpc-sc-unique-id": uid}, "body": json.dumps({"error": err}).encode()}
    except Exception:
        return None


# ═════════════════════════════════════════════════════════════════════════════════════════
# load balancer request path: Cloud Armor, then IAP, then the backend
# ═════════════════════════════════════════════════════════════════════════════════════════
def _bs_key(project, name):
    return "/compute/v1/projects/%s/global/backendServices/%s" % (project, name)


def _policy_name(ref):
    return str(ref or "").rstrip("/").rsplit("/", 1)[-1]


def _html(code):
    return ('<!doctype html><meta charset="utf-8"><meta name=viewport content="width=device-width, initial-scale=1"><title>%d</title>%d %s' %
            (code, code, _STATUS_TEXT.get(code, "Error"))).encode()


def _lb_log(project, bs, req, status, enforced, preview, remote_ip):
    j = {"@type": "type.googleapis.com/google.cloud.loadbalancing.type.LoadBalancerLogEntry", "statusDetails": "denied_by_security_policy" if enforced and enforced.get("outcome") == "DENY" else "response_sent_by_backend"}
    if enforced:
        j["enforcedSecurityPolicy"] = enforced
    if preview:
        j["previewSecurityPolicy"] = preview
    j["remoteIp"] = remote_ip
    return {"logName": "projects/%s/logs/requests" % project,
            "resource": {"type": "http_load_balancer", "labels": {"project_id": project, "backend_service_name": bs, "url_map_name": bs + "-map",
                                                                      "forwarding_rule_name": bs + "-fr", "target_proxy_name": bs + "-proxy", "zone": "global"}},
            "severity": "WARNING" if status >= 400 else "INFO", "timestamp": _now(), "insertId": uuid.uuid4().hex[:20],
            "httpRequest": {"requestMethod": req["method"], "requestUrl": "https://%s%s" % (req.get("host") or bs + ".lb.vyomi.local", req["path"]),
                            "requestSize": "0", "status": status, "responseSize": "0", "userAgent": req["headers"].get("user-agent", ""),
                            "remoteIp": remote_ip, "serverIp": "34.117.0.1", "latency": "0.001s"},
            "jsonPayload": j, "labels": {"vyomi.audit": "lb-request"}}


def _iap_audit(project, iap_resource, identity, allowed, out, ip):
    who = identity.split(":", 1)[-1] if identity else "anonymous"
    return {"logName": "projects/%s/logs/cloudaudit.googleapis.com%%2Fdata_access" % project,
            "resource": {"type": "audited_resource", "labels": {"service": "iap.googleapis.com", "method": "AuthorizeUser"}},
            "severity": "INFO" if allowed else "ERROR", "timestamp": _now(), "insertId": uuid.uuid4().hex[:20],
            "protoPayload": {"@type": "type.googleapis.com/google.cloud.audit.AuditLog", "serviceName": "iap.googleapis.com", "methodName": "AuthorizeUser",
                             "resourceName": "/" + iap_resource.replace("projects/%s/" % project, "projects/%s/" % sec._pnum(project)),
                             "authenticationInfo": {"principalEmail": who},
                             "requestMetadata": {"callerIp": ip or "127.0.0.1", "callerSuppliedUserAgent": "vyomi"},
                             "authorizationInfo": [{"resource": iap_resource, "permission": "iap.webServiceVersions.accessViaIAP", "granted": bool(allowed)}],
                             "status": {} if allowed else {"code": 7, "message": "PERMISSION_DENIED"},
                             "request": {"@type": "type.googleapis.com/cloud.security.iap.AuthorizeUserRequest"},
                             "metadata": {"@type": "type.googleapis.com/google.cloud.audit.IapAuditMetadata", "decision": out.get("decision"), "reason": out.get("reason", "")}},
            "labels": {"vyomi.audit": "iap-decision"}}


def lb_request(router, project, bs_name, req):
    """Serve `req` ({method, path, headers, query, clientIp, identity, host, body}) through backend service `bs_name`. -> (status, headers, body bytes, trace)"""
    bag = router.s3.account
    g = sec._gx()
    res = g._st(bag)["res"]
    bs = res.get(_bs_key(project, bs_name))
    if bs is None:
        return 404, {"content-type": "application/json"}, json.dumps({"error": {"code": 404, "status": "NOT_FOUND", "message": "The resource 'projects/%s/global/backendServices/%s' was not found" % (project, bs_name)}}).encode(), {}
    req = dict(req)
    req["headers"] = {str(k).lower(): v for k, v in (req.get("headers") or {}).items()}
    req.setdefault("method", "GET")
    req.setdefault("path", "/")
    ip = req.get("clientIp") or req["headers"].get("x-forwarded-for", "").split(",")[0].strip() or "127.0.0.1"
    trace = {"backendService": bs_name}
    entries, out_headers = [], {}
    enforced_info = preview_info = None
    policy_ref = bs.get("securityPolicy") or bs.get("edgeSecurityPolicy")
    if policy_ref:
        pname = _policy_name(policy_ref)
        pol = res.get(sec._armor_key(project, pname))
        if pol is not None:
            pol.setdefault("rules", [sec.default_rule()])
            qs = req.get("query") or ""
            if isinstance(qs, dict):
                from urllib.parse import urlencode
                qs = urlencode(qs)
            areq = {"method": req["method"], "path": req["path"], "headers": req["headers"], "query": qs, "ip": ip,
                    "regionCode": req.get("regionCode", ""), "asn": req.get("asn"), "scheme": req.get("scheme", "https"), "body": req.get("body", "")}
            dec = sec.evaluate_policy(pol, areq, sec._state(bag)["rl"], None, True)
            trace["armor"] = {"policy": pname, "decision": dec["decision"], "matchedRule": dec.get("matchedRule"), "previewMatches": dec.get("previewMatches")}
            mr = dec.get("matchedRule") or {}
            enforced_info = {"name": pname, "priority": mr.get("priority", sec.PRIORITY_MAX), "configuredAction": str(mr.get("action", "allow")).upper(),
                             "outcome": "DENY" if dec["decision"] == "DENY" else "ACCEPT"}
            if dec.get("previewMatches"):
                pm = dec["previewMatches"][0]
                preview_info = {"name": pname, "priority": pm["priority"], "configuredAction": str(pm["action"]).upper(), "outcome": "DENY" if str(pm["action"]).startswith("deny") else "ACCEPT"}
            if dec["decision"] in ("DENY", "REDIRECT"):
                status = dec["httpStatus"]
                entries.append(_lb_log(project, bs_name, req, status, enforced_info, preview_info, ip))
                _write_logs(router, entries)
                if dec["decision"] == "DENY":
                    scc_finding(router, project, "CLOUD_ARMOR_REQUEST_DENIED", "//compute.googleapis.com/projects/%s/global/backendServices/%s" % (project, bs_name),
                                "MEDIUM", "Cloud Armor policy %s denied %s %s from %s (rule %s, %s)." % (pname, req["method"], req["path"], ip, enforced_info["priority"], mr.get("action")),
                                {"securityPolicy": pname, "rulePriority": enforced_info["priority"], "action": mr.get("action"), "clientIp": ip, "wafSignatures": dec.get("wafSignatures") or []},
                                "%s|%s|%s" % (pname, enforced_info["priority"], ip))
                    return status, {"content-type": "text/html; charset=UTF-8"}, _html(status), trace
                loc = (dec.get("redirect") or {}).get("target") or "/"
                return 302, {"location": loc, "content-type": "text/html; charset=UTF-8"}, b"", trace
    iap = bs.get("iap") or {}
    if iap.get("enabled"):
        resource = "projects/%s/iap_web/compute/services/%s" % (project, bs_name)
        st = sec._state(bag)
        try:
            from core import gcp_iam_core as gi
        except ImportError:  # pragma: no cover
            import gcp_iam_core as gi  # type: ignore
        iam = getattr(router, "gcp_iam", None)
        policies = dict(gi._policy_ns(iam)) if iam is not None else {}
        who = req.get("identity") or req["headers"].get("x-vyomi-principal", "")
        out = sec.evaluate_iap(st, policies, {resource: {"enabled": True}}, resource,
                               {"identity": who, "ip": ip, "regionCode": req.get("regionCode", ""), "groups": req.get("groups") or [],
                                "request": {"path": req["path"], "host": req.get("host", ""), "time": _now()}})
        trace["iap"] = {"decision": out["decision"], "reason": out.get("reason")}
        entries.append(_iap_audit(project, resource, who, out["allowed"], out, ip))
        if not out["allowed"]:
            status = 302 if not who else out["httpStatus"]
            entries.append(_lb_log(project, bs_name, req, status, enforced_info, preview_info, ip))
            _write_logs(router, entries)
            if not who:
                return 302, {"location": "https://accounts.google.com/o/oauth2/v2/auth?client_id=%s&redirect_uri=https%%3A%%2F%%2Fiap.googleapis.com%%2Fv1%%2Foauth%%2FclientIds%%2F%s%%3AhandleRedirect" % (iap.get("oauth2ClientId", "iap"), iap.get("oauth2ClientId", "iap"))}, b"", trace
            body = ("<html><head><title>You don't have access</title></head><body><h1>You don't have access</h1><p>%s</p></body></html>" % out.get("reason", "")).encode()
            return status, {"content-type": "text/html; charset=UTF-8"}, body, trace
        out_headers = sec.iap_headers(st, project, resource, who if ":" in who else "user:" + who, out.get("accessLevelsSatisfied", []))
    entries.append(_lb_log(project, bs_name, req, 200, enforced_info, preview_info, ip))
    _write_logs(router, entries)
    echo = {"backendService": bs_name, "method": req["method"], "path": req["path"], "clientIp": ip,
            "headersSeenByBackend": dict(req["headers"], **out_headers),
            "note": "Vyomi has no GCP load-balancer data plane: this is the echo a backend behind Cloud Armor + IAP would receive."}
    trace["backend"] = "echo"
    try:
        router.s3.persist()
    except Exception:
        pass
    return 200, {"content-type": "application/json"}, json.dumps(echo).encode(), trace


# ═════════════════════════════════════════════════════════════════════════════════════════
# Organization Policy: request gate output (Cloud Audit Logs policy log + SCC), dry-run policies, custom constraints
# ═════════════════════════════════════════════════════════════════════════════════════════
try:
    from core import gcp_orgpolicy_core as _op
except ImportError:  # pragma: no cover
    import gcp_orgpolicy_core as _op  # type: ignore

ORG_SERVICE = {"gcp-gcs": "storage.googleapis.com", "gcp-compute-vm": "compute.googleapis.com", "gcp-compute": "compute.googleapis.com",
               "gcp-cloudsql": "sqladmin.googleapis.com", "gcp-bigquery": "bigquery.googleapis.com", "gcp-kms": "cloudkms.googleapis.com",
               "gcp-secretmanager": "secretmanager.googleapis.com", "gcp-container": "container.googleapis.com", "gcp-run": "run.googleapis.com",
               "gcp-iam": "iam.googleapis.com", "gcp-resourcemanager": "cloudresourcemanager.googleapis.com", "gcp-artifactregistry": "artifactregistry.googleapis.com",
               "gcp-pubsub": "pubsub.googleapis.com"}
_FN_V2 = re.compile(r"^/v2/projects/[^/]+/locations/[^/]+/functions")


def _org_service(svc, path):
    if _FN_V2.match(path):
        return "cloudfunctions.googleapis.com"
    if re.match(r"^/v1/projects/[^/]+/services[/:]", path):
        return "serviceusage.googleapis.com"
    return ORG_SERVICE.get(svc, svc or "orgpolicy.googleapis.com")


def orgpolicy_entry(project, svc, method, path, identity, ip, v, res, dry):
    who = identity.split(":", 1)[-1]
    service = _org_service(svc, path)
    resource = res.resource_name or path.split("?", 1)[0].lstrip("/")
    meta = {"@type": "type.googleapis.com/google.cloud.audit.OrgPolicyViolationInfo", "resourceType": res.resource_type or "", "dryRun": bool(dry),
            "violationInfo": [{"constraint": v.constraint, "errorMessage": v.message(), "checkedValue": v.checked or "", "policyType": v.kind}]}
    if res.resource is not None:
        meta["payload"] = res.resource
    return {"logName": "projects/%s/logs/cloudaudit.googleapis.com%%2Fpolicy" % project,
            "resource": {"type": "audited_resource", "labels": {"service": service, "method": _method_name(svc, method, path), "project_id": project}},
            "severity": "WARNING" if dry else "ERROR", "timestamp": _now(), "insertId": uuid.uuid4().hex[:20],
            "protoPayload": {"@type": "type.googleapis.com/google.cloud.audit.AuditLog", "serviceName": service, "methodName": _method_name(svc, method, path),
                             "resourceName": resource, "authenticationInfo": {"principalEmail": who},
                             "requestMetadata": {"callerIp": ip or "127.0.0.1", "callerSuppliedUserAgent": "vyomi", "requestAttributes": {}, "destinationAttributes": {}},
                             "status": {} if dry else {"code": 9, "message": v.message()},
                             "authorizationInfo": [{"resource": resource, "permission": "orgpolicy.policy.get", "granted": bool(dry)}], "metadata": meta},
            "labels": {"vyomi.audit": "orgpolicy-violation"}}


import contextvars as _cv
ORGPOLICY_DONE = _cv.ContextVar("vyomi_orgpolicy_done", default=False)   # the request middleware already ran the gate (core/middleware); the per-service gate must not repeat it


def orgpolicy_gate(router, svc, method, path, query, headers, body):
    """Organization Policy enforcement point for every GCP call: hooks of the catalog, conditional (tag) rules, custom constraints, dry-run policies.
    -> None (the call proceeds; dry-run violations were only logged) or the real FAILED_PRECONDITION response."""
    try:
        rm = getattr(router, "gcp_rm", None)
        if rm is None or not getattr(rm, "org_policies", None):
            return None
        try:
            jb = json.loads(body) if body[:1] == b"{" else {}
        except Exception:
            jb = {}
        gcs = getattr(router, "gcs", None)

        def bucket_project(b):
            meta = (gcs.buckets.get(b) or {}) if gcs is not None else {}
            return meta.get("project") or meta.get("projectNumber")
        ctx = {"svc": svc, "default_project": _project_default(router), "bucket_project": bucket_project}
        res = _op.evaluate_request(rm, method, path, query or {}, jb, headers or {}, ctx)
        if not res:
            return None
        h = _h(headers)
        who = _identity(h)
        ip = h.get("x-vyomi-source-ip") or h.get("x-forwarded-for", "").split(",")[0].strip()
        proj = res.project
        entries = [orgpolicy_entry(proj, svc, method, path, who, ip, v, res, True) for v in res.dry] + \
                  [orgpolicy_entry(proj, svc, method, path, who, ip, v, res, False) for v in res.enforced]
        _write_logs(router, entries)
        for v in res.enforced + res.dry:
            scc_finding(router, proj, "ORG_POLICY_DRY_RUN_VIOLATION" if v.dry else "ORG_POLICY_VIOLATION", res.resource_name or path.split("?", 1)[0],
                        "LOW" if v.dry else "MEDIUM",
                        "%s %s %s by %s: %s" % (method, path.split("?", 1)[0], "would be denied" if v.dry else "was denied", who, v.message()),
                        {"constraint": v.constraint, "policyType": v.kind, "checkedValue": v.checked or "", "principalEmail": who, "dryRun": v.dry, "resourceType": res.resource_type or ""},
                        "%s|%s|%s" % (v.constraint, res.resource_name or path, "dry" if v.dry else "enf"))
        try:
            router.s3.persist()
        except Exception:
            pass
        if res.enforced:
            return _op.violation_response(res.enforced[0])
    except Exception:
        return None
    return None


# ═════════════════════════════════════════════════════════════════════════════════════════
# Binary Authorization: audit log entries (binaryauthorization.googleapis.com), SCC findings, GKE admission + continuous validation glue
# ═════════════════════════════════════════════════════════════════════════════════════════
BA_SERVICE = "binaryauthorization.googleapis.com"


def binauthz_entry(project, event):
    d = event["decision"]
    dec = d.get("decision", "ALLOW")
    res = event.get("resource") or "projects/%s/policy" % project
    sev = {"ALLOW": "INFO", "BREAKGLASS": "NOTICE", "DRYRUN_DENY": "WARNING", "DENY": "ERROR"}.get(dec, "INFO")
    meta = {"@type": "type.googleapis.com/google.cloud.audit.BinaryAuthorizationAdmissionMetadata", "platform": event.get("platform"), "decision": dec,
            "dryRun": dec == "DRYRUN_DENY", "breakglass": dec == "BREAKGLASS", "image": d.get("image"), "imageDigest": d.get("digest", ""), "policy": d.get("policy"),
            "evaluationMode": d.get("mode"), "enforcementMode": d.get("enforcementMode"), "reason": d.get("reason", ""), "exempt": bool(d.get("exempt"))}
    for k in ("cluster", "namespace", "pod"):
        if event.get(k):
            meta[k] = event[k]
    if d.get("ruleSource"):
        meta["ruleSource"] = d["ruleSource"]
    if d.get("missingAttestors"):
        meta["missingAttestors"] = d["missingAttestors"]
    log = "activity" if dec in ("DENY", "DRYRUN_DENY", "BREAKGLASS") else "data_access"
    return {"logName": "projects/%s/logs/cloudaudit.googleapis.com%%2F%s" % (project, log),
            "resource": {"type": "audited_resource", "labels": {"service": BA_SERVICE, "method": "ValidateAdmissionRequest", "project_id": project}},
            "severity": sev, "timestamp": _now(), "insertId": uuid.uuid4().hex[:20],
            "protoPayload": {"@type": "type.googleapis.com/google.cloud.audit.AuditLog", "serviceName": BA_SERVICE,
                             "methodName": "google.cloud.binaryauthorization.v1.ValidateAdmissionRequest", "resourceName": res,
                             "authenticationInfo": {"principalEmail": "admin@vyomi.local"}, "requestMetadata": {"callerIp": "127.0.0.1", "callerSuppliedUserAgent": "vyomi"},
                             "status": {"code": 9, "message": d.get("reason", "")} if dec == "DENY" else {},
                             "authorizationInfo": [{"resource": res, "permission": "binaryauthorization.policy.evaluate", "granted": dec != "DENY"}], "metadata": meta},
            "labels": {"vyomi.audit": "binauthz-decision"}}


def cv_entry(project, rec, image_rec):
    bad = [r for r in image_rec["checkResults"] if r["verdict"] != "CONFORMANT"]
    return {"logName": "projects/%s/logs/binaryauthorization.googleapis.com%%2Fcontinuous_validation" % project,
            "resource": {"type": "k8s_cluster", "labels": {"project_id": project, "location": rec["cluster"].split(".")[0], "cluster_name": rec["cluster"].split(".", 1)[-1]}},
            "severity": "WARNING", "timestamp": _now(), "insertId": uuid.uuid4().hex[:20],
            "jsonPayload": {"podEvent": {"endTime": _now(), "policyName": rec["policy"], "podNamespace": rec["namespace"], "pod": rec["pod"], "verdict": rec["verdict"],
                                         "images": [{"image": image_rec["image"], "result": image_rec["result"], "checkResults": image_rec["checkResults"]}]}},
            "labels": {"vyomi.audit": "binauthz-cv-violation"}}


def binauthz_event(router, event):
    """store._ba_emit: write the audit/CV log entries and SCC findings for one Binary Authorization event."""
    proj = event["project"]
    if event["kind"] == "admission":
        d = event["decision"]
        _write_logs(router, [binauthz_entry(proj, event)])
        if d.get("decision") in ("DENY", "DRYRUN_DENY"):
            scc_finding(router, proj, "BINARY_AUTHORIZATION_DRY_RUN_VIOLATION" if d["decision"] == "DRYRUN_DENY" else "BINARY_AUTHORIZATION_DENIED",
                        event.get("resource") or d.get("image"), "LOW" if d["decision"] == "DRYRUN_DENY" else "MEDIUM",
                        "Image %s %s by Binary Authorization policy %s: %s" % (d.get("image"), "would be denied" if d["decision"] == "DRYRUN_DENY" else "was denied", d.get("policy"), d.get("reason")),
                        {"image": d.get("image"), "policy": d.get("policy"), "platform": event.get("platform"), "dryRun": d["decision"] == "DRYRUN_DENY"},
                        "%s|%s|%s" % (d.get("policy"), d.get("image"), event.get("resource")))
    elif event["kind"] == "continuous_validation":
        rec = event["record"]
        ents = [cv_entry(proj, rec, im) for im in rec["images"] if im["result"] == "DENY"]
        _write_logs(router, ents)
        for im in rec["images"]:
            if im["result"] == "DENY":
                scc_finding(router, proj, "BINARY_AUTHORIZATION_CV_VIOLATION", "//container.googleapis.com/projects/%s/clusters/%s/pods/%s" % (proj, rec["cluster"], rec["pod"]), "HIGH",
                            "Running pod %s/%s violates continuous validation policy %s (image %s)." % (rec["namespace"], rec["pod"], rec["policy"], im["image"]),
                            {"image": im["image"], "policy": rec["policy"], "namespace": rec["namespace"], "pod": rec["pod"],
                             "failedChecks": [r["checkName"] for r in im["checkResults"] if r["verdict"] != "CONFORMANT"]},
                            "%s|%s|%s" % (rec["policy"], rec["pod"], im["image"]))
    try:
        router.s3.persist()
    except Exception:
        pass


def ar_upload_time(router, ref):
    """Upload time of an Artifact Registry image (version createTime), for the imageFreshnessCheck."""
    m = re.match(r"^([a-z0-9-]+)-docker\.pkg\.dev/([^/]+)/([^/]+)/(.+?)(?::([^/:@]+))?(?:@(sha256:[0-9a-f]+))?$", ref or "")
    if not m:
        return None
    loc, proj, rid, img, tag, dg = m.groups()
    repo = router.gcp_ar.repos.get("projects/%s/locations/%s/repositories/%s" % (proj, loc, rid))
    for pkg in ((repo or {}).get("packages") or {}).values():
        if pkg.get("displayName") != img:
            continue
        for d, ver in pkg["versions"].items():
            if dg == d or (not dg and (tag or "latest") in [t["name"].rsplit("/", 1)[-1] for t in ver.get("_tags", [])]):
                return ver.get("createTime")
    return None


def gke_clusters(router, project):
    out = []
    for full, c in sorted(router.gcp_gke.clusters.items()):
        parts = full.split("/")
        if len(parts) >= 6 and parts[1] == project:
            out.append((parts[3], parts[5], c, (router.gcp_gke.k8s or {}).get(full) or {}))
    return out


def install_binauthz(router):
    """Hooks the Binary Authorization core calls (all non-persisted attributes): audit/SCC emit, Cloud KMS access, GKE pod admission, CV on change."""
    try:
        from core import gcp_kms_core as _kms
        from core import gcp_binauthz_core as ba
        from core import gcp_artifactregistry_core as _ar
    except ImportError:  # pragma: no cover
        return

    def kms(method, path, body):
        r = _kms.dispatch(router.gcp_kms, method, path, {}, {}, json.dumps(body).encode() if body is not None else b"")
        try:
            return r.status, json.loads(r.body or b"{}")
        except Exception:
            return r.status, {}

    def resolver(ref):
        return _ar.resolve_image_digest(router.gcp_ar, ref)

    run = router.gcp_run
    run._ba_emit = lambda ev: binauthz_event(router, ev)
    run._ba_kms = kms

    def admit(project, location, cid, cluster, kind, ns, name, spec, ann):
        sa = (spec or {}).get("serviceAccountName") or "default"
        r = ba.gke_admit(run, project, location, cid, cluster, ns, sa, name, spec, ann, resolver=resolver, kms=kms)
        return {"allowed": r["allowed"], "message": r["message"]} if r["subject"] else None

    def post_k8s(project, location, cid, cluster, cs):
        if not ba.cluster_modes(cluster)[1]:
            return
        ba.continuous_validate(run, project, [(location, cid, cluster, cs)], resolver=resolver, kms=kms, vuln=router._ca_vuln_occurrences_all, upload_time=lambda i: ar_upload_time(router, i))
    router.gcp_gke._admit = admit
    router.gcp_gke._post_k8s = post_k8s
