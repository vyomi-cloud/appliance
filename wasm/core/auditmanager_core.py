# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""AWS Audit Manager (rest-json, SigV4 signing name `auditmanager`) — substrate-independent. NO fastapi/boto3.

Built: RegisterAccount/GetAccountStatus/DeregisterAccount, two built-in standard frameworks (CIS AWS Foundations subset, NIST SP 800-53
subset) over eight automated checks, custom controls and frameworks, assessments (create/get/list/update status/delete),
evidence COLLECTED FROM SIMULATOR STATE (S3 encryption/public access/versioning, CloudTrail, IAM console-user MFA, security-group SSH,
RDS encryption/public access), evidence folders, assessment report METADATA, settings, tags.

Honest limits (core/capabilities/aws/auditmanager.json): the built-in frameworks are small Vyomi subsets, NOT the full CIS / NIST
catalogues. Evidence is produced by Vyomi rules reading the simulator's own resources (grade C) — there is no AWS Config recorder,
Security Hub standard, CloudTrail lookup or API-call evidence pipeline behind it, and manual evidence upload is not built. Reports are
metadata records: no PDF is rendered and no S3 report object is written.

State: `store.account["auditmanager"]`.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import datetime, timezone

ACCOUNT = "123456789012"
REGION = "us-east-1"
_NS = uuid.UUID("5a1d3c52-7e0b-4f2e-9a56-6f6f6d796f6d")


class _Err(Exception):
    def __init__(self, code, msg, status=400):
        self.code, self.msg, self.status = code, msg, status


def _epoch():
    return round(datetime.now(timezone.utc).timestamp(), 3)


def _day():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _uid(*parts):
    return str(uuid.uuid5(_NS, "|".join(parts)))


def _bag(store):
    b = store.account.setdefault("auditmanager", {})
    b.setdefault("status", "INACTIVE")
    b.setdefault("controls", {})
    b.setdefault("frameworks", {})
    b.setdefault("assessments", {})
    b.setdefault("reports", {})
    b.setdefault("settings", {"isAwsOrgEnabled": False, "defaultAssessmentReportsDestination": {"destinationType": "S3", "destination": ""}, "defaultProcessOwners": []})
    b.setdefault("tags", {})
    return b


def _resp(status, doc=None):
    return {"status": status, "headers": {"content-type": "application/json", "x-amzn-requestid": "vyomi-auditmanager"},
            "body": b"" if doc is None else json.dumps(doc).encode()}


def _err_resp(e):
    return {"status": e.status, "headers": {"content-type": "application/json", "x-amzn-errortype": e.code, "x-amzn-requestid": "vyomi-auditmanager"},
            "body": json.dumps({"message": e.msg, "Message": e.msg}).encode()}


# ── built-in controls + frameworks ────────────────────────────────────────────────────
# (check keyword = the AWS Config managed rule name real Audit Manager maps these controls to)
_CHECKS = {
    "S3_BUCKET_SERVER_SIDE_ENCRYPTION_ENABLED": ("Ensure S3 buckets have default encryption", "Default server-side encryption is configured on each bucket."),
    "S3_BUCKET_PUBLIC_READ_PROHIBITED": ("Ensure S3 buckets are not publicly readable", "No bucket policy grants anonymous access and Block Public Access is on."),
    "S3_BUCKET_VERSIONING_ENABLED": ("Ensure S3 bucket versioning is enabled", "Versioning is Enabled on each bucket."),
    "CLOUD_TRAIL_ENABLED": ("Ensure CloudTrail is enabled", "At least one trail is logging."),
    "MFA_ENABLED_FOR_IAM_CONSOLE_ACCESS": ("Ensure MFA for IAM users with console access", "Every IAM user with a console password has an MFA device."),
    "INCOMING_SSH_DISABLED": ("Ensure no security group allows SSH/RDP from 0.0.0.0/0", "No security group opens ports 22 or 3389 to the world."),
    "RDS_STORAGE_ENCRYPTED": ("Ensure RDS storage is encrypted", "Each RDS instance has encrypted storage."),
    "RDS_INSTANCE_PUBLIC_ACCESS_CHECK": ("Ensure RDS instances are not publicly accessible", "No RDS instance is publicly accessible."),
}
_FRAMEWORKS = {
    "CIS AWS Foundations Benchmark (Vyomi subset)": ("CIS", "A small Vyomi subset of CIS AWS Foundations checks the simulator can evaluate.",
                                                    [("1 Identity and Access Management", ["MFA_ENABLED_FOR_IAM_CONSOLE_ACCESS"]),
                                                     ("2 Logging", ["CLOUD_TRAIL_ENABLED"]),
                                                     ("3 Storage", ["S3_BUCKET_SERVER_SIDE_ENCRYPTION_ENABLED", "S3_BUCKET_PUBLIC_READ_PROHIBITED", "S3_BUCKET_VERSIONING_ENABLED"]),
                                                     ("4 Networking", ["INCOMING_SSH_DISABLED"]),
                                                     ("5 Databases", ["RDS_STORAGE_ENCRYPTED", "RDS_INSTANCE_PUBLIC_ACCESS_CHECK"])]),
    "NIST SP 800-53 Rev 5 (Vyomi subset)": ("NIST800-53r5", "A small Vyomi subset of NIST SP 800-53 Rev 5 control families the simulator can evaluate.",
                                            [("AC Access Control", ["MFA_ENABLED_FOR_IAM_CONSOLE_ACCESS", "S3_BUCKET_PUBLIC_READ_PROHIBITED", "INCOMING_SSH_DISABLED", "RDS_INSTANCE_PUBLIC_ACCESS_CHECK"]),
                                             ("AU Audit and Accountability", ["CLOUD_TRAIL_ENABLED"]),
                                             ("SC System and Communications Protection", ["S3_BUCKET_SERVER_SIDE_ENCRYPTION_ENABLED", "RDS_STORAGE_ENCRYPTED"]),
                                             ("CP Contingency Planning", ["S3_BUCKET_VERSIONING_ENABLED"])]),
}


def _ctl_arn(cid):
    return f"arn:aws:auditmanager:{REGION}:{ACCOUNT}:control/{cid}"


def _fw_arn(fid):
    return f"arn:aws:auditmanager:{REGION}:{ACCOUNT}:assessmentFramework/{fid}"


def _builtin_control(kw):
    name, desc = _CHECKS[kw]
    cid = _uid("control", kw)
    return {"arn": _ctl_arn(cid), "id": cid, "type": "Standard", "name": name, "description": desc,
            "testingInformation": "Evaluated by a Vyomi rule over simulator resources (grade C).", "actionPlanTitle": "Remediate", "actionPlanInstructions": "Fix the non-compliant resources listed in the evidence.",
            "controlSources": "AWS Config", "controlMappingSources": [{"sourceId": _uid("src", kw), "sourceName": kw, "sourceDescription": desc, "sourceSetUpOption": "System_Controls_Mapping",
                                                                       "sourceType": "AWS_Config", "sourceKeyword": {"keywordInputType": "SELECT_FROM_LIST", "keywordValue": kw}}],
            "createdAt": 1700000000.0, "lastUpdatedAt": 1700000000.0, "createdBy": "AWS Audit Manager", "lastUpdatedBy": "AWS Audit Manager", "tags": {}}


def _builtin_framework(name):
    ctype, desc, sets = _FRAMEWORKS[name]
    fid = _uid("framework", name)
    return {"arn": _fw_arn(fid), "id": fid, "name": name, "type": "Standard", "complianceType": ctype, "description": desc, "controlSources": "AWS Config",
            "controlSets": [{"id": _uid("set", name, s), "name": s, "controls": [_builtin_control(k) for k in kws]} for s, kws in sets],
            "createdAt": 1700000000.0, "lastUpdatedAt": 1700000000.0, "createdBy": "AWS Audit Manager", "lastUpdatedBy": "AWS Audit Manager", "tags": {}}


def _all_controls(b):
    d = {c["id"]: c for c in (_builtin_control(k) for k in _CHECKS)}
    d.update(b["controls"])
    return d


def _all_frameworks(b):
    d = {f["id"]: f for f in (_builtin_framework(n) for n in _FRAMEWORKS)}
    d.update(b["frameworks"])
    return d


# ── evidence collection from simulator state ─────────────────────────────────────────
def collect(inv: dict) -> dict:
    """check keyword -> list of {resource, compliant, detail}. `inv` is secscan_core.aws_collect()."""
    out = {k: [] for k in _CHECKS}
    for n, bk in (inv.get("buckets") or {}).items():
        arn = f"arn:aws:s3:::{n}"
        out["S3_BUCKET_SERVER_SIDE_ENCRYPTION_ENABLED"].append({"resource": arn, "compliant": bool(bk.get("encrypted")), "detail": "default encryption " + ("configured" if bk.get("encrypted") else "not configured")})
        pab = str(bk.get("pab") or "")
        pub = bool(bk.get("policy_public")) or not pab or "false" in pab.lower()
        out["S3_BUCKET_PUBLIC_READ_PROHIBITED"].append({"resource": arn, "compliant": not pub, "detail": "public access possible" if pub else "public access blocked"})
        out["S3_BUCKET_VERSIONING_ENABLED"].append({"resource": arn, "compliant": str(bk.get("versioning")) == "Enabled", "detail": f"versioning {bk.get('versioning', 'Disabled')}"})
    out["CLOUD_TRAIL_ENABLED"].append({"resource": f"arn:aws:cloudtrail:{REGION}:{ACCOUNT}:trail/*", "compliant": int(inv.get("trails") or 0) > 0, "detail": f"{int(inv.get('trails') or 0)} logging trail(s)"})
    for u in inv.get("users") or []:
        if u.get("console"):
            out["MFA_ENABLED_FOR_IAM_CONSOLE_ACCESS"].append({"resource": f"arn:aws:iam::{ACCOUNT}:user/{u['name']}", "compliant": bool(u.get("mfa")), "detail": "MFA " + ("enabled" if u.get("mfa") else "missing")})
    try:
        from core import secscan_core as sc
    except ImportError:
        sc = None
    for sg in inv.get("sgs") or []:
        world = sc._sg_world(sg, [22, 3389]) if sc else None
        out["INCOMING_SSH_DISABLED"].append({"resource": f"arn:aws:ec2:{REGION}:{ACCOUNT}:security-group/{sg['id']}", "compliant": not world,
                                             "detail": "SSH/RDP open to the world" if world else "no world-open SSH/RDP"})
    for d in inv.get("dbs") or []:
        arn = f"arn:aws:rds:{REGION}:{ACCOUNT}:db:{d['id']}"
        out["RDS_STORAGE_ENCRYPTED"].append({"resource": arn, "compliant": bool(d.get("encrypted")), "detail": "storage encrypted" if d.get("encrypted") else "storage not encrypted"})
        out["RDS_INSTANCE_PUBLIC_ACCESS_CHECK"].append({"resource": arn, "compliant": not d.get("public"), "detail": "publicly accessible" if d.get("public") else "not publicly accessible"})
    return out


def _refresh_evidence(a, inv):
    """Append today's evidence for any resource whose result changed since its last record (dedupe by control+resource+result)."""
    res = collect(inv or {})
    ev = a["_evidence"]
    last = {}
    for e in ev:
        last[(e["controlId"], e["resource"])] = e["compliant"]
    now = _epoch()
    for cs in a["framework"]["controlSets"]:
        for c in cs["controls"]:
            kw = ((c.get("_mapping") or [{}])[0].get("sourceKeyword") or {}).get("keywordValue")
            for r in res.get(kw, []):
                if last.get((c["id"], r["resource"])) == r["compliant"]:
                    continue
                eid = hashlib.sha1(f"{a['id']}{c['id']}{r['resource']}{now}".encode()).hexdigest()[:24]
                ev.append({"id": eid, "assessmentId": a["id"], "controlSetId": cs["id"], "controlId": c["id"], "folder": _uid("folder", a["id"], cs["id"], c["id"], _day()),
                           "resource": r["resource"], "compliant": r["compliant"], "detail": r["detail"], "time": now, "keyword": kw})
    del ev[:-2000]
    _recount(a)


def _recount(a):
    for cs in a["framework"]["controlSets"]:
        tot = 0
        for c in cs["controls"]:
            n = sum(1 for e in a["_evidence"] if e["controlId"] == c["id"] and e["controlSetId"] == cs["id"])
            c["evidenceCount"] = n
            c["assessmentReportEvidenceCount"] = 0
            tot += n
        cs["systemEvidenceCount"] = tot
        cs["manualEvidenceCount"] = 0


def _folders(a, cs_id=None, control_id=None):
    by = {}
    for e in a["_evidence"]:
        if cs_id and e["controlSetId"] != cs_id or control_id and e["controlId"] != control_id:
            continue
        by.setdefault(e["folder"], []).append(e)
    out = []
    for fid, es in by.items():
        c = next(c for cs in a["framework"]["controlSets"] for c in cs["controls"] if c["id"] == es[0]["controlId"])
        out.append({"id": fid, "name": _day(), "date": es[0]["time"], "assessmentId": a["id"], "controlSetId": es[0]["controlSetId"], "controlId": es[0]["controlId"],
                    "dataSource": "AWS Config", "author": "AWS Audit Manager (Vyomi rules)", "totalEvidence": len(es), "assessmentReportSelectionCount": 0, "controlName": c["name"],
                    "evidenceResourcesIncludedCount": len({e["resource"] for e in es}), "evidenceByTypeConfigurationDataCount": 0, "evidenceByTypeManualCount": 0,
                    "evidenceByTypeComplianceCheckCount": len(es), "evidenceByTypeComplianceCheckIssuesCount": sum(1 for e in es if not e["compliant"]),
                    "evidenceByTypeUserActivityCount": 0, "evidenceAwsServiceSourceCount": 1})
    return out


def _evidence_out(e):
    return {"dataSource": "AWS Config", "evidenceAwsAccountId": ACCOUNT, "time": e["time"], "eventSource": "config.amazonaws.com", "eventName": e["keyword"],
            "evidenceByType": "Compliance check", "resourcesIncluded": [{"arn": e["resource"], "value": e["detail"], "complianceCheck": "COMPLIANT" if e["compliant"] else "NON_COMPLIANT"}],
            "attributes": {"complianceCheck": "COMPLIANT" if e["compliant"] else "NON_COMPLIANT", "vyomiDetector": "vyomi-rules", "vyomiGrade": "C"},
            "iamId": f"arn:aws:iam::{ACCOUNT}:root", "complianceCheck": "COMPLIANT" if e["compliant"] else "NON_COMPLIANT", "awsOrganization": "", "awsAccountId": ACCOUNT,
            "evidenceFolderId": e["folder"], "id": e["id"], "assessmentReportSelection": ""}


# ── dispatch ──────────────────────────────────────────────────────────────────────────
def dispatch(store, method: str, path: str, body: bytes, query: dict | None = None, inventory=None, persist=None):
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
        out = _route(store, b, method, path, p, q, inventory)
    except _Err as e:
        return _err_resp(e)
    if method != "GET" and persist:
        try:
            persist()
        except Exception:
            pass
    return out


def _need(b):
    if b["status"] != "ACTIVE":
        raise _Err("AccessDeniedException", "Please complete AWS Audit Manager setup from home page to enable this action in this account.", 403)


def _page(items, q):
    n = int(q.get("maxResults") or 50)
    start = int(q.get("nextToken") or 0)
    return items[start:start + n], (str(start + n) if start + n < len(items) else None)


def _asm(a):
    return a["metadata"]


def _strip(o):
    if isinstance(o, dict):
        return {k: _strip(v) for k, v in o.items() if not k.startswith("_")}
    if isinstance(o, list):
        return [_strip(x) for x in o]
    return o


def _a_out(a):
    return _strip(a)


def _route(store, b, method, path, p, q, inventory):
    inv = (lambda: inventory() if inventory else {})
    if path == "/account/status" and method == "GET":
        return _resp(200, {"status": b["status"]})
    if path == "/account/registerAccount" and method == "POST":
        b["status"] = "ACTIVE"
        if p.get("kmsKey"):
            b["settings"]["kmsKey"] = p["kmsKey"]
        return _resp(200, {"status": "ACTIVE"})
    if path == "/account/deregisterAccount" and method == "POST":
        b["status"] = "INACTIVE"
        return _resp(200, {"status": "INACTIVE"})
    m = re.match(r"^/settings/([^/]+)$", path)
    if m:
        if method == "GET":
            return _resp(200, {"settings": b["settings"]})
        if method == "PUT":
            b["settings"].update({k: v for k, v in p.items() if k in ("snsTopic", "defaultAssessmentReportsDestination", "defaultProcessOwners", "kmsKey")})
            return _resp(200, {"settings": b["settings"]})
    _need(b)
    # controls
    if path == "/controls" and method == "GET":
        want = q.get("controlType")
        items = [{"arn": c["arn"], "id": c["id"], "name": c["name"], "controlSources": c.get("controlSources", ""), "createdAt": c["createdAt"], "lastUpdatedAt": c["lastUpdatedAt"]}
                 for c in _all_controls(b).values() if want in (None, "", c["type"])]
        chunk, nxt = _page(items, q)
        return _resp(200, {"controlMetadataList": chunk, **({"nextToken": nxt} if nxt else {})})
    if path == "/controls" and method == "POST":
        if not p.get("name"):
            raise _Err("ValidationException", "name is required")
        cid = str(uuid.uuid4())
        srcs = p.get("controlMappingSources") or []
        b["controls"][cid] = {"arn": _ctl_arn(cid), "id": cid, "type": "Custom", "name": p["name"], "description": p.get("description", ""), "testingInformation": p.get("testingInformation", ""),
                              "actionPlanTitle": p.get("actionPlanTitle", ""), "actionPlanInstructions": p.get("actionPlanInstructions", ""), "controlSources": "Custom",
                              "controlMappingSources": [{**s, "sourceId": s.get("sourceId") or str(uuid.uuid4())} for s in srcs], "createdAt": _epoch(), "lastUpdatedAt": _epoch(),
                              "createdBy": f"arn:aws:iam::{ACCOUNT}:root", "lastUpdatedBy": f"arn:aws:iam::{ACCOUNT}:root", "tags": p.get("tags") or {}}
        return _resp(200, {"control": b["controls"][cid]})
    m = re.match(r"^/controls/([^/]+)$", path)
    if m:
        c = _all_controls(b).get(m.group(1))
        if not c:
            raise _Err("ResourceNotFoundException", f"Control {m.group(1)} not found.", 404)
        if method == "GET":
            return _resp(200, {"control": c})
        if method == "DELETE":
            if c["type"] != "Custom":
                raise _Err("ValidationException", "Standard controls cannot be deleted.")
            del b["controls"][c["id"]]
            return _resp(200)
    # frameworks
    if path == "/assessmentFrameworks" and method == "GET":
        want = q.get("frameworkType")
        items = [{"arn": f["arn"], "id": f["id"], "type": f["type"], "name": f["name"], "description": f.get("description", ""), "complianceType": f.get("complianceType", ""),
                  "controlsCount": sum(len(s["controls"]) for s in f["controlSets"]), "controlSetsCount": len(f["controlSets"]), "createdAt": f["createdAt"], "lastUpdatedAt": f["lastUpdatedAt"]}
                 for f in _all_frameworks(b).values() if want in (None, "", f["type"])]
        chunk, nxt = _page(items, q)
        return _resp(200, {"frameworkMetadataList": chunk, **({"nextToken": nxt} if nxt else {})})
    if path == "/assessmentFrameworks" and method == "POST":
        if not p.get("name") or not p.get("controlSets"):
            raise _Err("ValidationException", "name and controlSets are required")
        allc = _all_controls(b)
        sets = []
        for cs in p["controlSets"]:
            ctls = []
            for c in cs.get("controls") or []:
                if c.get("id") not in allc:
                    raise _Err("ResourceNotFoundException", f"Control {c.get('id')} not found.", 404)
                ctls.append(allc[c["id"]])
            sets.append({"id": str(uuid.uuid4()), "name": cs.get("name", ""), "controls": ctls})
        fid = str(uuid.uuid4())
        b["frameworks"][fid] = {"arn": _fw_arn(fid), "id": fid, "name": p["name"], "type": "Custom", "complianceType": p.get("complianceType", ""), "description": p.get("description", ""),
                                "controlSources": "Custom", "controlSets": sets, "createdAt": _epoch(), "lastUpdatedAt": _epoch(), "createdBy": f"arn:aws:iam::{ACCOUNT}:root",
                                "lastUpdatedBy": f"arn:aws:iam::{ACCOUNT}:root", "tags": p.get("tags") or {}}
        return _resp(200, {"framework": b["frameworks"][fid]})
    m = re.match(r"^/assessmentFrameworks/([^/]+)$", path)
    if m:
        f = _all_frameworks(b).get(m.group(1))
        if not f:
            raise _Err("ResourceNotFoundException", f"Framework {m.group(1)} not found.", 404)
        if method == "GET":
            return _resp(200, {"framework": f})
        if method == "DELETE":
            if f["type"] != "Custom":
                raise _Err("ValidationException", "Standard frameworks cannot be deleted.")
            if any(a["framework"]["id"] == f["id"] for a in b["assessments"].values()):
                raise _Err("ValidationException", "The framework is used by an assessment.")
            del b["frameworks"][f["id"]]
            return _resp(200)
    # assessments
    if path == "/assessments" and method == "POST":
        return _create_assessment(b, p, inv)
    if path == "/assessments" and method == "GET":
        items = [{"name": a["metadata"]["name"], "id": a["metadata"]["id"], "complianceType": a["metadata"].get("complianceType", ""), "status": a["metadata"]["status"],
                  "roles": a["metadata"]["roles"], "delegations": [], "creationTime": a["metadata"]["creationTime"], "lastUpdated": a["metadata"]["lastUpdated"]}
                 for a in b["assessments"].values() if q.get("status") in (None, "", a["metadata"]["status"])]
        chunk, nxt = _page(items, q)
        return _resp(200, {"assessmentMetadata": chunk, **({"nextToken": nxt} if nxt else {})})
    if path == "/assessmentReports" and method == "GET":
        chunk, nxt = _page([{k: v for k, v in r.items()} for r in b["reports"].values()], q)
        return _resp(200, {"assessmentReports": chunk, **({"nextToken": nxt} if nxt else {})})
    m = re.match(r"^/assessments/([^/]+)(/.*)?$", path)
    if m:
        a = b["assessments"].get(m.group(1))
        if not a:
            raise _Err("ResourceNotFoundException", f"Assessment {m.group(1)} not found.", 404)
        sub = m.group(2) or ""
        if not sub and method == "GET":
            _recount(a)
            return _resp(200, {"assessment": _a_out(a), "userRole": {"roleType": "PROCESS_OWNER", "roleArn": (a["metadata"]["roles"] or [{"roleArn": f"arn:aws:iam::{ACCOUNT}:root"}])[0]["roleArn"]}})
        if not sub and method == "DELETE":
            del b["assessments"][a["id"]]
            return _resp(200)
        if not sub and method == "PUT":
            md = a["metadata"]
            for k in ("assessmentName", "assessmentDescription", "scope", "assessmentReportsDestination", "roles"):
                if k in p:
                    md[{"assessmentName": "name", "assessmentDescription": "description"}.get(k, k)] = p[k]
            md["lastUpdated"] = _epoch()
            return _resp(200, {"assessment": _a_out(a)})
        if sub == "/status" and method == "PUT":
            if p.get("status") not in ("ACTIVE", "INACTIVE"):
                raise _Err("ValidationException", "status must be ACTIVE or INACTIVE")
            a["metadata"]["status"] = p["status"]
            a["metadata"]["lastUpdated"] = _epoch()
            return _resp(200, {"assessment": _a_out(a)})
        if sub == "/evidenceFolders" and method == "GET":
            if a["metadata"]["status"] == "ACTIVE":
                _refresh_evidence(a, inv())
            chunk, nxt = _page(_folders(a), q)
            return _resp(200, {"evidenceFolders": chunk, **({"nextToken": nxt} if nxt else {})})
        mm = re.match(r"^/controlSets/([^/]+)/evidenceFolders$", sub)
        if mm and method == "GET":
            return _resp(200, {"evidenceFolders": _folders(a, cs_id=mm.group(1))})
        mm = re.match(r"^/evidenceFolders-by-assessment-control/([^/]+)/([^/]+)$", sub)
        if mm and method == "GET":
            return _resp(200, {"evidenceFolders": _folders(a, mm.group(1), mm.group(2))})
        mm = re.match(r"^/controlSets/([^/]+)/evidenceFolders/([^/]+)/evidence$", sub)
        if mm and method == "GET":
            ev = [_evidence_out(e) for e in a["_evidence"] if e["folder"] == mm.group(2)]
            chunk, nxt = _page(ev, q)
            return _resp(200, {"evidence": chunk, **({"nextToken": nxt} if nxt else {})})
        mm = re.match(r"^/controlSets/([^/]+)/controls/([^/]+)$", sub)
        if mm and method == "PUT":
            for cs in a["framework"]["controlSets"]:
                for c in cs["controls"]:
                    if cs["id"] == mm.group(1) and c["id"] == mm.group(2):
                        if p.get("controlStatus"):
                            c["status"] = p["controlStatus"]
                        if p.get("commentBody"):
                            c.setdefault("comments", []).append({"authorName": "root", "commentBody": p["commentBody"], "postedDate": _epoch()})
                        return _resp(200, {"control": _strip(c)})
            raise _Err("ResourceNotFoundException", "Control not found in the assessment.", 404)
        if sub == "/reports" and method == "POST":
            if not p.get("name"):
                raise _Err("ValidationException", "name is required")
            rid = uuid.uuid4().hex
            dest = (a["metadata"].get("assessmentReportsDestination") or {}).get("destination", "")
            b["reports"][rid] = {"id": rid, "name": p["name"], "description": p.get("description", ""), "awsAccountId": ACCOUNT, "assessmentId": a["id"],
                                 "assessmentName": a["metadata"]["name"], "author": f"arn:aws:iam::{ACCOUNT}:root", "status": "COMPLETE", "creationTime": _epoch(),
                                 "vyomiNote": "metadata only: no PDF is rendered and nothing is written to " + (dest or "S3")}
            return _resp(200, {"assessmentReport": b["reports"][rid]})
    m = re.match(r"^/tags/(.+)$", path)
    if m:
        t = b["tags"].setdefault(m.group(1), {})
        if method == "GET":
            return _resp(200, {"tags": dict(t)})
        if method == "POST":
            t.update(p.get("tags") or {})
            return _resp(200)
    raise _Err("ResourceNotFoundException", f"Unknown Audit Manager operation: {method} {path}", 404)


def _create_assessment(b, p, inv):
    if not p.get("name") or not p.get("frameworkId"):
        raise _Err("ValidationException", "name and frameworkId are required")
    fw = _all_frameworks(b).get(p["frameworkId"])
    if not fw:
        raise _Err("ResourceNotFoundException", f"Framework {p['frameworkId']} not found.", 404)
    roles = p.get("roles") or []
    if not roles or not (p.get("scope") or {}).get("awsAccounts"):
        raise _Err("ValidationException", "roles and scope.awsAccounts are required")
    if not (p.get("assessmentReportsDestination") or {}).get("destination"):
        raise _Err("ValidationException", "assessmentReportsDestination is required")
    aid = str(uuid.uuid4())
    sets = []
    for cs in fw["controlSets"]:
        sid = _uid("aset", aid, cs["id"])
        ctls = []
        for c in cs["controls"]:
            ctls.append({"id": c["id"], "name": c["name"], "description": c.get("description", ""), "status": "UNDER_REVIEW", "response": "MANUAL", "comments": [],
                         "evidenceSources": [s.get("sourceName", "") for s in c.get("controlMappingSources") or []], "evidenceCount": 0, "assessmentReportEvidenceCount": 0,
                         "_mapping": c.get("controlMappingSources") or []})
        sets.append({"id": sid, "name": cs["name"], "description": "", "status": "ACTIVE", "roles": roles, "controls": ctls, "delegations": [], "systemEvidenceCount": 0, "manualEvidenceCount": 0})
    now = _epoch()
    a = {"arn": f"arn:aws:auditmanager:{REGION}:{ACCOUNT}:assessment/{aid}", "id": aid, "awsAccount": {"id": ACCOUNT, "name": "vyomi"},
         "metadata": {"name": p["name"], "id": aid, "description": p.get("description", ""), "complianceType": fw.get("complianceType", ""), "status": "ACTIVE",
                      "assessmentReportsDestination": p["assessmentReportsDestination"], "scope": p["scope"], "roles": roles, "delegations": [], "creationTime": now, "lastUpdated": now},
         "framework": {"id": fw["id"], "arn": fw["arn"], "metadata": {"name": fw["name"], "description": fw.get("description", ""), "logo": "", "complianceType": fw.get("complianceType", "")},
                       "controlSets": sets},
         "tags": p.get("tags") or {}, "_evidence": []}
    # the same stand-in for the real service: evidence is collected from simulator state when the assessment starts
    _refresh_evidence(a, inv())
    b["assessments"][aid] = a
    return _resp(200, {"assessment": _a_out(a)})
