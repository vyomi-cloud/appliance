# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""AWS Audit Manager (rest-json, SigV4 signing name `auditmanager`) — substrate-independent. NO fastapi/boto3.

Built: RegisterAccount/GetAccountStatus/DeregisterAccount, five built-in standard frameworks - CIS AWS Foundations, NIST SP 800-53,
PCI DSS, HIPAA Security Rule and SOC 2, every one a small Vyomi subset labelled as such - over fourteen checks named after AWS Config
managed rules, custom controls and frameworks, assessments (create/get/list/update status/delete),
evidence COLLECTED FROM SIMULATOR STATE (S3 encryption/public access/versioning, CloudTrail, IAM console-user MFA, security-group SSH,
RDS encryption/public access), evidence folders, assessment report METADATA, settings, tags.

Wave 2: UpdateAssessment*/UpdateControl/UpdateAssessmentFramework/UpdateAssessmentControlSetStatus, delegations (BatchCreate/Delete,
GetDelegations), manual evidence (BatchImportEvidenceToAssessmentControl: text or an S3 object; GetEvidenceFileUploadUrl), GetEvidence,
and assessment REPORTS that render a real PDF (hand-written, no dependency) plus an HTML twin into the report destination bucket in the
simulator S3 (CreateAssessmentReport / GetAssessmentReportUrl / DeleteAssessmentReport).

Control mapping to AWS Config: every control's evidence source is an AWS Config managed-rule identifier. Evidence comes from the Vyomi
rules over simulator state; when the AWS Config core (branch v4/security-aws-config) is present the router passes `config_eval` and the
SAME rule identifier is evaluated by that core instead (evidence marked `vyomiEvidenceSource: aws-config-core`); six checks (root access
key, EBS encryption, KMS deletion/rotation, ...) exist only through that bridge and carry no evidence without it.

Honest limits (core/capabilities/aws/auditmanager.json): the built-in frameworks are small Vyomi subsets, NOT the full CIS / NIST / PCI /
HIPAA / SOC 2 catalogues and certify nothing. Evidence is produced by Vyomi rules reading the simulator's own resources (grade C) -
no CloudTrail lookup or API-call evidence pipeline, no Security Hub standard. Reports are PDF/HTML summaries of that evidence, not
AWS's report format; the report URL is a simulator S3 path, not a presigned URL.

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
    "S3_BUCKET_SSL_REQUESTS_ONLY": ("Ensure S3 buckets require TLS", "Each bucket policy denies requests where aws:SecureTransport is false."),
    "RESTRICTED_INCOMING_TRAFFIC": ("Ensure common admin/database ports are not open to the world", "No security group opens ports 3389 or 3306 to 0.0.0.0/0."),
    "IAM_ROOT_ACCESS_KEY_CHECK": ("Ensure the root user has no access key", "No active access key exists for the root user."),
    "ENCRYPTED_VOLUMES": ("Ensure EBS volumes are encrypted", "Each EBS volume is encrypted."),
    "KMS_CMK_NOT_SCHEDULED_FOR_DELETION": ("Ensure customer managed keys are not scheduled for deletion", "No CMK is pending deletion."),
    "CMK_BACKING_KEY_ROTATION_ENABLED": ("Ensure customer managed key rotation is enabled", "Annual rotation is on for each symmetric CMK."),
}
# evidence only exists for these when the AWS Config core bridge (config_eval) is wired
_CONFIG_ONLY = {"IAM_ROOT_ACCESS_KEY_CHECK", "ENCRYPTED_VOLUMES", "KMS_CMK_NOT_SCHEDULED_FOR_DELETION", "CMK_BACKING_KEY_ROTATION_ENABLED"}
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
    "PCI DSS v4.0 (Vyomi subset)": ("PCI DSS", "A small Vyomi subset of PCI DSS requirements the simulator can evaluate; not a PCI assessment.",
                                    [("Req 1 Network security controls", ["INCOMING_SSH_DISABLED", "RESTRICTED_INCOMING_TRAFFIC"]),
                                     ("Req 2 Secure configurations", ["RDS_INSTANCE_PUBLIC_ACCESS_CHECK", "S3_BUCKET_PUBLIC_READ_PROHIBITED"]),
                                     ("Req 3 Protect stored account data", ["S3_BUCKET_SERVER_SIDE_ENCRYPTION_ENABLED", "RDS_STORAGE_ENCRYPTED", "ENCRYPTED_VOLUMES", "CMK_BACKING_KEY_ROTATION_ENABLED"]),
                                     ("Req 4 Protect data in transit", ["S3_BUCKET_SSL_REQUESTS_ONLY"]),
                                     ("Req 8 Identify and authenticate", ["MFA_ENABLED_FOR_IAM_CONSOLE_ACCESS", "IAM_ROOT_ACCESS_KEY_CHECK"]),
                                     ("Req 10 Log and monitor", ["CLOUD_TRAIL_ENABLED"])]),
    "HIPAA Security Rule (Vyomi subset)": ("HIPAA", "A small Vyomi subset of 45 CFR 164.312 technical safeguards the simulator can evaluate; not a HIPAA assessment.",
                                           [("164.312(a) Access control", ["MFA_ENABLED_FOR_IAM_CONSOLE_ACCESS", "S3_BUCKET_PUBLIC_READ_PROHIBITED", "INCOMING_SSH_DISABLED"]),
                                            ("164.312(b) Audit controls", ["CLOUD_TRAIL_ENABLED"]),
                                            ("164.312(c) Integrity", ["S3_BUCKET_VERSIONING_ENABLED"]),
                                            ("164.312(e) Transmission security", ["S3_BUCKET_SSL_REQUESTS_ONLY"]),
                                            ("164.312(a)(2)(iv) Encryption at rest", ["S3_BUCKET_SERVER_SIDE_ENCRYPTION_ENABLED", "RDS_STORAGE_ENCRYPTED", "ENCRYPTED_VOLUMES", "KMS_CMK_NOT_SCHEDULED_FOR_DELETION"])]),
    "SOC 2 (Vyomi subset)": ("SOC 2", "A small Vyomi subset of the SOC 2 common criteria the simulator can evaluate; not a SOC 2 report.",
                             [("CC6.1 Logical access", ["MFA_ENABLED_FOR_IAM_CONSOLE_ACCESS", "IAM_ROOT_ACCESS_KEY_CHECK", "S3_BUCKET_PUBLIC_READ_PROHIBITED"]),
                              ("CC6.6 Boundary protection", ["INCOMING_SSH_DISABLED", "RESTRICTED_INCOMING_TRAFFIC", "RDS_INSTANCE_PUBLIC_ACCESS_CHECK"]),
                              ("CC6.7 Data in transit and at rest", ["S3_BUCKET_SSL_REQUESTS_ONLY", "S3_BUCKET_SERVER_SIDE_ENCRYPTION_ENABLED", "RDS_STORAGE_ENCRYPTED"]),
                              ("CC7.2 Monitoring", ["CLOUD_TRAIL_ENABLED"]),
                              ("A1.2 Availability and recovery", ["S3_BUCKET_VERSIONING_ENABLED"])]),
}


def _ctl_arn(cid):
    return f"arn:aws:auditmanager:{REGION}:{ACCOUNT}:control/{cid}"


def _fw_arn(fid):
    return f"arn:aws:auditmanager:{REGION}:{ACCOUNT}:assessmentFramework/{fid}"


def _builtin_control(kw):
    name, desc = _CHECKS[kw]
    cid = _uid("control", kw)
    return {"arn": _ctl_arn(cid), "id": cid, "type": "Standard", "name": name, "description": desc,
            "testingInformation": ("Evidence only when the AWS Config core is present (no Vyomi rule evaluates this check)." if kw in _CONFIG_ONLY
                                   else "Evaluated by a Vyomi rule over simulator resources (grade C)."), "actionPlanTitle": "Remediate", "actionPlanInstructions": "Fix the non-compliant resources listed in the evidence.",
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
def _cfg_arn(rtype, rid):
    return {"AWS::S3::Bucket": f"arn:aws:s3:::{rid}", "AWS::IAM::User": f"arn:aws:iam::{ACCOUNT}:user/{rid}",
            "AWS::EC2::SecurityGroup": f"arn:aws:ec2:{REGION}:{ACCOUNT}:security-group/{rid}", "AWS::EC2::Volume": f"arn:aws:ec2:{REGION}:{ACCOUNT}:volume/{rid}",
            "AWS::RDS::DBInstance": f"arn:aws:rds:{REGION}:{ACCOUNT}:db:{rid}", "AWS::KMS::Key": f"arn:aws:kms:{REGION}:{ACCOUNT}:key/{rid}",
            "AWS::::Account": f"arn:aws:iam::{ACCOUNT}:root"}.get(rtype, f"{rtype}/{rid}")


def _ssl_only(pol) -> bool:
    for st in (pol.get("Statement") or []) if isinstance(pol, dict) else []:
        c = json.dumps(st.get("Condition") or {}).lower()
        if st.get("Effect") == "Deny" and "securetransport" in c and "false" in c:
            return True
    return False


def collect(inv: dict, store=None, config_eval=None) -> dict:
    """check keyword -> list of {resource, compliant, detail, source}. `inv` is secscan_core.aws_collect(); `store` the S3 store (bucket
    policies); `config_eval(identifier)` -> [(resourceType, resourceId, complianceType, annotation)] | None is the AWS Config core bridge."""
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
    for sg in inv.get("sgs") or []:
        world = sc._sg_world(sg, [3389, 3306]) if sc else None
        out["RESTRICTED_INCOMING_TRAFFIC"].append({"resource": f"arn:aws:ec2:{REGION}:{ACCOUNT}:security-group/{sg['id']}", "compliant": not world,
                                                   "detail": "3389/3306 open to the world" if world else "no world-open 3389/3306"})
    for d in inv.get("dbs") or []:
        arn = f"arn:aws:rds:{REGION}:{ACCOUNT}:db:{d['id']}"
        out["RDS_STORAGE_ENCRYPTED"].append({"resource": arn, "compliant": bool(d.get("encrypted")), "detail": "storage encrypted" if d.get("encrypted") else "storage not encrypted"})
        out["RDS_INSTANCE_PUBLIC_ACCESS_CHECK"].append({"resource": arn, "compliant": not d.get("public"), "detail": "publicly accessible" if d.get("public") else "not publicly accessible"})
    for n in (inv.get("buckets") or {}):
        pol = {}
        try:
            pol = json.loads((((getattr(store, "buckets", None) or {}).get(n) or {}).get("cfg") or {}).get("policy") or "{}")
        except Exception:
            pass
        ok = _ssl_only(pol)
        out["S3_BUCKET_SSL_REQUESTS_ONLY"].append({"resource": f"arn:aws:s3:::{n}", "compliant": ok, "detail": "policy denies non-TLS requests" if ok else "no deny-insecure-transport statement"})
    for rows in out.values():
        for r in rows:
            r.setdefault("source", "vyomi-rules")
    if config_eval:
        for kw in _CHECKS:
            try:
                got = config_eval(kw)
            except Exception:
                got = None
            rows = [{"resource": _cfg_arn(rt, rid), "compliant": ct == "COMPLIANT", "detail": ann or ct.lower().replace("_", " "), "source": "aws-config-core"}
                    for rt, rid, ct, ann in (got or []) if ct in ("COMPLIANT", "NON_COMPLIANT")]
            if rows:
                out[kw] = rows
    return out


def _refresh_evidence(a, inv, store=None, config_eval=None):
    """Append today's evidence for any resource whose result changed since its last record (dedupe by control+resource+result)."""
    res = collect(inv or {}, store, config_eval)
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
                           "resource": r["resource"], "compliant": r["compliant"], "detail": r["detail"], "time": now, "keyword": kw, "source": r.get("source", "vyomi-rules")})
    del ev[:-2000]
    _recount(a)


def _recount(a):
    for cs in a["framework"]["controlSets"]:
        tot = man = 0
        for c in cs["controls"]:
            mine = [e for e in a["_evidence"] if e["controlId"] == c["id"] and e["controlSetId"] == cs["id"]]
            c["evidenceCount"] = len(mine)
            c["assessmentReportEvidenceCount"] = 0
            tot += sum(1 for e in mine if not e.get("manual"))
            man += sum(1 for e in mine if e.get("manual"))
        cs["systemEvidenceCount"] = tot
        cs["manualEvidenceCount"] = man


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
                    "dataSource": "Manual" if all(e.get("manual") for e in es) else "AWS Config", "author": "AWS Audit Manager (Vyomi rules)", "totalEvidence": len(es), "assessmentReportSelectionCount": 0, "controlName": c["name"],
                    "evidenceResourcesIncludedCount": len({e["resource"] for e in es}), "evidenceByTypeConfigurationDataCount": 0,
                    "evidenceByTypeManualCount": sum(1 for e in es if e.get("manual")),
                    "evidenceByTypeComplianceCheckCount": sum(1 for e in es if not e.get("manual")),
                    "evidenceByTypeComplianceCheckIssuesCount": sum(1 for e in es if not e.get("manual") and not e["compliant"]),
                    "evidenceByTypeUserActivityCount": 0, "evidenceAwsServiceSourceCount": 1})
    return out


def _evidence_out(e):
    if e.get("manual"):
        return {"dataSource": "Manual", "evidenceAwsAccountId": ACCOUNT, "time": e["time"], "eventSource": "manual", "eventName": "ManualEvidence", "evidenceByType": "Manual",
                "resourcesIncluded": [{"arn": e["resource"], "value": e["detail"]}], "attributes": {"vyomiEvidenceSource": "manual-upload"},
                "iamId": f"arn:aws:iam::{ACCOUNT}:root", "complianceCheck": "", "awsOrganization": "", "awsAccountId": ACCOUNT, "evidenceFolderId": e["folder"], "id": e["id"],
                "assessmentReportSelection": ""}
    return {"dataSource": "AWS Config", "evidenceAwsAccountId": ACCOUNT, "time": e["time"], "eventSource": "config.amazonaws.com", "eventName": e["keyword"],
            "evidenceByType": "Compliance check", "resourcesIncluded": [{"arn": e["resource"], "value": e["detail"], "complianceCheck": "COMPLIANT" if e["compliant"] else "NON_COMPLIANT"}],
            "attributes": {"complianceCheck": "COMPLIANT" if e["compliant"] else "NON_COMPLIANT", "vyomiDetector": "vyomi-rules", "vyomiGrade": "C",
                                                   "vyomiEvidenceSource": e.get("source", "vyomi-rules")},
            "iamId": f"arn:aws:iam::{ACCOUNT}:root", "complianceCheck": "COMPLIANT" if e["compliant"] else "NON_COMPLIANT", "awsOrganization": "", "awsAccountId": ACCOUNT,
            "evidenceFolderId": e["folder"], "id": e["id"], "assessmentReportSelection": ""}


# ── dispatch ──────────────────────────────────────────────────────────────────────────
def dispatch(store, method: str, path: str, body: bytes, query: dict | None = None, inventory=None, persist=None, config_eval=None):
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
        out = _route(store, b, method, path, p, q, inventory, config_eval)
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


def _route(store, b, method, path, p, q, inventory, config_eval=None):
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
    if path == "/settings" and method == "PUT":
        b["settings"].update({k: v for k, v in p.items() if k in ("snsTopic", "defaultAssessmentReportsDestination", "defaultProcessOwners", "kmsKey", "evidenceFinderEnablement", "deregistrationPolicy")})
        return _resp(200, {"settings": b["settings"]})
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
        if method == "PUT":
            if c["type"] != "Custom":
                raise _Err("ValidationException", "Standard controls cannot be updated.")
            for k in ("name", "description", "testingInformation", "actionPlanTitle", "actionPlanInstructions"):
                if k in p:
                    c[k] = p[k]
            if "controlMappingSources" in p:
                c["controlMappingSources"] = [{**x, "sourceId": x.get("sourceId") or str(uuid.uuid4())} for x in p["controlMappingSources"]]
            c["lastUpdatedAt"] = _epoch()
            c["lastUpdatedBy"] = f"arn:aws:iam::{ACCOUNT}:root"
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
        if method == "PUT":
            if f["type"] != "Custom":
                raise _Err("ValidationException", "Standard frameworks cannot be updated.")
            allc = _all_controls(b)
            if "controlSets" in p:
                sets = []
                for cs in p["controlSets"]:
                    ctls = []
                    for c in cs.get("controls") or []:
                        if c.get("id") not in allc:
                            raise _Err("ResourceNotFoundException", f"Control {c.get('id')} not found.", 404)
                        ctls.append(allc[c["id"]])
                    sets.append({"id": cs.get("id") or str(uuid.uuid4()), "name": cs.get("name", ""), "controls": ctls})
                f["controlSets"] = sets
            for k in ("name", "description", "complianceType"):
                if k in p:
                    f[k] = p[k]
            f["lastUpdatedAt"] = _epoch()
            return _resp(200, {"framework": f})
        if method == "DELETE":
            if f["type"] != "Custom":
                raise _Err("ValidationException", "Standard frameworks cannot be deleted.")
            if any(a["framework"]["id"] == f["id"] for a in b["assessments"].values()):
                raise _Err("ValidationException", "The framework is used by an assessment.")
            del b["frameworks"][f["id"]]
            return _resp(200)
    if path == "/delegations" and method == "GET":
        items = [{"id": d["id"], "assessmentName": a["metadata"]["name"], "assessmentId": a["id"], "status": d["status"], "roleArn": d["roleArn"],
                  "creationTime": d["creationTime"], "lastUpdated": d["lastUpdated"], "controlSetName": d.get("controlSetId", "")}
                 for a in b["assessments"].values() for d in a["metadata"]["delegations"]]
        chunk, nxt = _page(items, q)
        return _resp(200, {"delegations": chunk, **({"nextToken": nxt} if nxt else {})})
    if path == "/evidenceFileUploadUrl" and method == "GET":
        if not q.get("fileName"):
            raise _Err("ValidationException", "fileName is required")
        name = f"{_day()}/{uuid.uuid4().hex[:12]}-{q['fileName']}"
        return _resp(200, {"evidenceFileName": name, "uploadUrl": f"/{EVIDENCE_BUCKET}/{name}",
                           "vyomiNote": "A simulator S3 path, not a presigned URL: PUT the file to this bucket/key, then import it by s3ResourcePath."})
    # assessments
    if path == "/assessments" and method == "POST":
        return _create_assessment(store, b, p, inv, config_eval)
    if path == "/assessments" and method == "GET":
        items = [{"name": a["metadata"]["name"], "id": a["metadata"]["id"], "complianceType": a["metadata"].get("complianceType", ""), "status": a["metadata"]["status"],
                  "roles": a["metadata"]["roles"], "delegations": [], "creationTime": a["metadata"]["creationTime"], "lastUpdated": a["metadata"]["lastUpdated"]}
                 for a in b["assessments"].values() if q.get("status") in (None, "", a["metadata"]["status"])]
        chunk, nxt = _page(items, q)
        return _resp(200, {"assessmentMetadata": chunk, **({"nextToken": nxt} if nxt else {})})
    if path == "/assessmentReports" and method == "GET":
        chunk, nxt = _page([_strip(r) for r in b["reports"].values()], q)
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
                _refresh_evidence(a, inv(), store, config_eval)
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
            if a["metadata"]["status"] == "ACTIVE":
                _refresh_evidence(a, inv(), store, config_eval)
            return _resp(200, {"assessmentReport": _make_report(store, b, a, p["name"], p.get("description", ""))})
        mm = re.match(r"^/reports/([^/]+)(/url)?$", sub)
        if mm:
            rep_ = b["reports"].get(mm.group(1))
            if not rep_ or rep_["assessmentId"] != a["id"]:
                raise _Err("ResourceNotFoundException", f"Assessment report {mm.group(1)} not found.", 404)
            if method == "GET" and mm.group(2):
                if rep_["status"] != "COMPLETE":
                    raise _Err("ValidationException", "The report is not complete.")
                return _resp(200, {"preSignedUrl": {"hyperlinkName": rep_["name"] + ".pdf", "link": "/" + rep_["_pdf"][len("s3://"):]},
                                   "vyomiNote": "A simulator S3 path (GET it through the S3 API), not a presigned URL."})
            if method == "DELETE" and not mm.group(2):
                for k in ("_pdf", "_html"):
                    if rep_.get(k):
                        bk, _, key = rep_[k][len("s3://"):].partition("/")
                        try:
                            _s3().delete_object(store, bk, key, {}, {})
                        except Exception:
                            pass
                del b["reports"][rep_["id"]]
                return _resp(200)
        if sub == "/delegations" and method == "POST":
            made, errs = [], []
            for r in p.get("createDelegationRequests") or []:
                if r.get("roleType") not in ("PROCESS_OWNER", "RESOURCE_OWNER") or not r.get("roleArn") or not r.get("controlSetId"):
                    errs.append({"delegationId": "", "errorCode": "ValidationException", "errorMessage": "roleType, roleArn and controlSetId are required"})
                    continue
                if not any(cs["id"] == r["controlSetId"] for cs in a["framework"]["controlSets"]):
                    errs.append({"delegationId": "", "errorCode": "ResourceNotFoundException", "errorMessage": f"Control set {r['controlSetId']} not found."})
                    continue
                d = {"id": str(uuid.uuid4()), "assessmentName": a["metadata"]["name"], "assessmentId": a["id"], "status": "IN_PROGRESS", "roleArn": r["roleArn"],
                     "roleType": r["roleType"], "creationTime": _epoch(), "lastUpdated": _epoch(), "controlSetId": r["controlSetId"], "comment": r.get("comment", ""),
                     "createdBy": f"arn:aws:iam::{ACCOUNT}:root"}
                a["metadata"]["delegations"].append(d)
                made.append(d)
            a["metadata"]["lastUpdated"] = _epoch()
            return _resp(200, {"delegations": made, "errors": errs})
        if sub == "/delegations" and method == "PUT":
            ids = set(p.get("delegationIds") or [])
            have = {d["id"] for d in a["metadata"]["delegations"]}
            a["metadata"]["delegations"] = [d for d in a["metadata"]["delegations"] if d["id"] not in ids]
            return _resp(200, {"errors": [{"delegationId": i, "errorCode": "ResourceNotFoundException", "errorMessage": "Delegation not found."} for i in ids - have]})
        mm = re.match(r"^/controlSets/([^/]+)/status$", sub)
        if mm and method == "PUT":
            if p.get("status") not in ("ACTIVE", "UNDER_REVIEW", "REVIEWED"):
                raise _Err("ValidationException", "status must be ACTIVE, UNDER_REVIEW or REVIEWED")
            for cs in a["framework"]["controlSets"]:
                if cs["id"] == mm.group(1):
                    cs["status"] = p["status"]
                    a["metadata"]["lastUpdated"] = _epoch()
                    return _resp(200, {"controlSet": _strip(cs)})
            raise _Err("ResourceNotFoundException", "Control set not found in the assessment.", 404)
        mm = re.match(r"^/controlSets/([^/]+)/controls/([^/]+)/evidence$", sub)
        if mm and method == "POST":
            return _import_manual(store, b, a, mm.group(1), mm.group(2), p)
        mm = re.match(r"^/controlSets/([^/]+)/evidenceFolders/([^/]+)/evidence/([^/]+)$", sub)
        if mm and method == "GET":
            e = next((x for x in a["_evidence"] if x["id"] == mm.group(3) and x["folder"] == mm.group(2)), None)
            if not e:
                raise _Err("ResourceNotFoundException", "Evidence not found.", 404)
            return _resp(200, {"evidence": _evidence_out(e)})
        mm = re.match(r"^/controlSets/([^/]+)/evidenceFolders/([^/]+)$", sub)
        if mm and method == "GET":
            fo = next((f for f in _folders(a, cs_id=mm.group(1)) if f["id"] == mm.group(2)), None)
            if not fo:
                raise _Err("ResourceNotFoundException", "Evidence folder not found.", 404)
            return _resp(200, {"evidenceFolder": fo})
    m = re.match(r"^/tags/(.+)$", path)
    if m:
        t = b["tags"].setdefault(m.group(1), {})
        if method == "GET":
            return _resp(200, {"tags": dict(t)})
        if method == "POST":
            t.update(p.get("tags") or {})
            return _resp(200)
        if method == "DELETE":
            v = q.get("tagKeys") or ""
            for k in [x for y in (v if isinstance(v, list) else [v]) for x in str(y).split(",") if x]:
                t.pop(k, None)
            return _resp(200)
    raise _Err("ResourceNotFoundException", f"Unknown Audit Manager operation: {method} {path}", 404)


def _create_assessment(store, b, p, inv, config_eval=None):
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
    _refresh_evidence(a, inv(), store, config_eval)
    b["assessments"][aid] = a
    return _resp(200, {"assessment": _a_out(a)})


# ── manual evidence ───────────────────────────────────────────────────────────────────────
EVIDENCE_BUCKET = "vyomi-auditmanager-evidence"


def _s3():
    try:
        from core import s3_object_core as m
    except ImportError:
        import s3_object_core as m  # type: ignore
    return m


def _import_manual(store, b, a, cs_id, control_id, p):
    ctl = None
    for cs in a["framework"]["controlSets"]:
        for c in cs["controls"]:
            if cs["id"] == cs_id and c["id"] == control_id:
                ctl = c
    if not ctl:
        raise _Err("ResourceNotFoundException", "Control not found in the assessment.", 404)
    items = p.get("manualEvidence") or []
    if not items or len(items) > 50:
        raise _Err("ValidationException", "manualEvidence must hold 1 to 50 items")
    errs, now = [], _epoch()
    for i, it in enumerate(items):
        path, text = it.get("s3ResourcePath"), it.get("textResponse")
        if bool(path) == bool(text) and not it.get("evidenceFileName"):
            errs.append({"manualEvidence": it, "errorCode": "ValidationException", "errorMessage": "give exactly one of s3ResourcePath or textResponse"})
            continue
        if path:
            bk, _, key = str(path)[len("s3://"):].partition("/") if str(path).startswith("s3://") else ("", "", "")
            g = _s3().get_object(store, bk, key, {}, {}) if bk and key and store.bucket_exists(bk) else None
            if not g or g.status != 200:
                errs.append({"manualEvidence": it, "errorCode": "ResourceNotFoundException", "errorMessage": f"{path} is not an object in the simulator S3."})
                continue
        day = _day()
        eid = hashlib.sha1(f"{a['id']}{control_id}{i}{now}{path or text}".encode()).hexdigest()[:24]
        a["_evidence"].append({"id": eid, "assessmentId": a["id"], "controlSetId": cs_id, "controlId": control_id, "folder": _uid("folder", a["id"], cs_id, control_id, "manual", day),
                               "resource": path or "text-response", "compliant": None, "detail": text or f"uploaded file {path}", "time": now, "keyword": "manual",
                               "source": "manual-upload", "manual": True})
    _recount(a)
    return _resp(200, {"errors": errs})


# ── assessment reports: a real PDF + HTML twin written into the report destination bucket ──
def _report_lines(a, name, desc):
    md = a["metadata"]
    L = [f"Vyomi Audit Manager assessment report: {name}", "", f"Assessment: {md['name']} ({a['id']})", f"Framework: {a['framework']['metadata']['name']}",
         f"Account: {ACCOUNT}   Region: {REGION}   Generated: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}"]
    if desc:
        L.append(f"Description: {desc}")
    L += ["", "NOTICE: generated by the Vyomi simulator. Evidence comes from Vyomi rules over simulator resources (grade C); the framework is a", "small Vyomi subset and certifies nothing.", ""]
    ev = a["_evidence"]
    # latest result per (control, resource)
    latest = {}
    for e in ev:
        latest[(e["controlId"], e["resource"])] = e
    ok = sum(1 for e in latest.values() if e["compliant"] is True)
    bad = sum(1 for e in latest.values() if e["compliant"] is False)
    L += [f"Summary: {ok} compliant, {bad} non-compliant, {sum(1 for e in ev if e.get('manual'))} manual evidence item(s), {len(md['delegations'])} delegation(s).", ""]
    for cs in a["framework"]["controlSets"]:
        L.append(f"== {cs['name']} (status {cs.get('status', 'ACTIVE')})")
        for c in cs["controls"]:
            rows = [e for (cid, _), e in latest.items() if cid == c["id"]]
            state = "NON-COMPLIANT" if any(e["compliant"] is False for e in rows) else "COMPLIANT" if rows and all(e["compliant"] is not False for e in rows) else "NO EVIDENCE"
            L.append(f"  [{state}] {c['name']}  (control status {c.get('status', 'UNDER_REVIEW')})")
            for e in rows[:25]:
                tag = "manual" if e.get("manual") else ("PASS" if e["compliant"] else "FAIL")
                L.append(f"      {tag}: {e['resource']} - {e['detail']}  [{e.get('source', 'vyomi-rules')}]")
            if len(rows) > 25:
                L.append(f"      ... {len(rows) - 25} more")
            for cm in c.get("comments") or []:
                L.append(f"      comment: {cm.get('commentBody', '')}")
        L.append("")
    return L


def _pdf(lines, per_page=52, width=96):
    """A small valid PDF 1.4 (Helvetica, A4, wrapped monospace-ish text). No dependencies."""
    import textwrap
    wrapped = []
    for ln in lines:
        wrapped += textwrap.wrap(ln, width, subsequent_indent="      ", replace_whitespace=False) or [""]
    pages = [wrapped[i:i + per_page] for i in range(0, len(wrapped), per_page)] or [[]]
    objs = [None] * (3 + 2 * len(pages))
    objs[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objs[2] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
    kids = []
    for i, pg in enumerate(pages):
        pid, cid = 4 + 2 * i, 5 + 2 * i
        kids.append(f"{pid} 0 R")
        txt = ["BT", "/F1 9 Tf", "12 TL", "40 800 Td"]
        for ln in pg:
            esc = ln.encode("latin-1", "replace").decode("latin-1").replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            txt.append(f"({esc}) '")
        txt.append("ET")
        stream = "\n".join(txt).encode("latin-1", "replace")
        objs[pid - 1] = f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R >> >> /Contents {cid} 0 R >>".encode()
        objs[cid - 1] = b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream"
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(pages)} >>".encode()
    out, offs = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    x = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for o in offs:
        out += f"{o:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF\n".encode()
    return bytes(out)


def _report_html(lines):
    import html
    return ("<!doctype html><html><head><meta charset=\"utf-8\"><title>" + html.escape(lines[0]) + "</title></head><body><pre style=\"font:13px/1.4 monospace\">"
            + html.escape("\n".join(lines)) + "</pre></body></html>").encode()


def _make_report(store, b, a, name, desc):
    rid = str(uuid.uuid4())
    dest = (a["metadata"].get("assessmentReportsDestination") or {}).get("destination", "")
    bk, _, prefix = dest[len("s3://"):].partition("/") if dest.startswith("s3://") else dest.partition("/")
    rec = {"id": rid, "name": name, "description": desc, "awsAccountId": ACCOUNT, "assessmentId": a["id"], "assessmentName": a["metadata"]["name"],
           "author": f"arn:aws:iam::{ACCOUNT}:root", "status": "COMPLETE", "creationTime": _epoch()}
    if not bk or not store.bucket_exists(bk):
        rec["status"] = "FAILED"
        rec["vyomiNote"] = f"report destination bucket '{bk}' does not exist in the simulator S3; create it and generate the report again"
        b["reports"][rid] = rec
        return _strip(rec)
    lines = _report_lines(a, name, desc)
    base = f"{prefix.strip('/') + '/' if prefix.strip('/') else ''}{a['id']}/{rid}"
    _s3().put_object(store, bk, base + ".pdf", _pdf(lines), {"content-type": "application/pdf"})
    _s3().put_object(store, bk, base + ".html", _report_html(lines), {"content-type": "text/html"})
    rec["_pdf"], rec["_html"] = f"s3://{bk}/{base}.pdf", f"s3://{bk}/{base}.html"
    b["reports"][rid] = rec
    return {**_strip(rec), "vyomiObjects": {"pdf": rec["_pdf"], "html": rec["_html"]}}
