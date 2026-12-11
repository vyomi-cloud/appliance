# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""AWS Security Incident Response (service ``security-ir``, SigV4 signing name ``security-ir``, rest-json ``/v1/...``) - substrate-independent.

All 24 botocore operations: memberships (create / get / list / update / cancel, BatchGetMemberAccountDetails, GetFindingMetrics), cases
(create / get / list / update / close, UpdateCaseStatus with the self-managed transition rules, UpdateResolverType), comments, attachment
METADATA (upload / download URL), the case edit history (ListCaseEdits), investigations, feedback and tags. State lives in
``s3_store.account["security_ir"]`` (persisted with the buckets, carried by Nano's store snapshot). No fastapi / boto3.

Behaviour kept from the real service model:
  * Every case operation needs an ACTIVE membership; without one the answer is SecurityIncidentResponseNotActiveException.
  * Case ids are 10+ digit numerics, comment ids 6 digits, attachment ids UUIDs, membership ids ``m-<10-32 [a-z0-9]>``; one active membership per account.
  * UpdateCaseStatus is for self-managed cases only and accepts Submitted / Detection and Analysis / Containment, Eradication and
    Recovery / Post-incident Activities; a closed case is immutable (ConflictException); Acknowledged / Ready to Close are set by AWS.
  * CloseCase works on any open case; every mutation appends a CaseEdit (communication-type action names from the model).

Vyomi labels / honest limits: there are NO AWS incident responders and no triage / investigation engine. A case with resolverType AWS
stays "Submitted" until the Vyomi-only POST /v1/vyomi/cases/{caseId}/acknowledge records a clearly labelled simulated acknowledgement
(status Acknowledged, pendingAction Customer, a comment by "Vyomi simulator (no AWS responders)"). ListInvestigations is always empty,
SendFeedback targets an investigation and so answers ResourceNotFoundException, GetFindingMetrics is all zero, attachments are metadata
only (the presigned URLs are Vyomi placeholders, no bytes are stored; an upload is marked Verified at once), and member account details
cover the caller account only. Every case carries ``caseMetadata`` key ``vyomi:simulated``.
"""
from __future__ import annotations

import json
import re
import time
import uuid
from urllib.parse import unquote

ACCT = "123456789012"
DEFAULT_REGION = "us-east-1"
REGIONS = ["af-south-1", "ap-east-1", "ap-east-2", "ap-northeast-1", "ap-northeast-2", "ap-northeast-3", "ap-south-1", "ap-south-2", "ap-southeast-1", "ap-southeast-2",
           "ap-southeast-3", "ap-southeast-4", "ap-southeast-5", "ap-southeast-6", "ap-southeast-7", "ca-central-1", "ca-west-1", "cn-north-1", "cn-northwest-1",
           "eu-central-1", "eu-central-2", "eu-north-1", "eu-south-1", "eu-south-2", "eu-west-1", "eu-west-2", "eu-west-3", "il-central-1", "me-central-1", "me-south-1",
           "mx-central-1", "sa-east-1", "us-east-1", "us-east-2", "us-west-1", "us-west-2"]
STATUSES = ["Submitted", "Acknowledged", "Detection and Analysis", "Containment, Eradication and Recovery", "Post-incident Activities", "Ready to Close", "Closed"]
SELF_STATUSES = ["Submitted", "Detection and Analysis", "Containment, Eradication and Recovery", "Post-incident Activities"]
VYOMI = "Vyomi simulator (no AWS responders)"
MAX_CASES = 500
_EMAIL = re.compile(r"^[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*$")
_IP4 = re.compile(r"^(?:(?:25[0-5]|2[0-4]\d|[01]?\d\d?)\.){3}(?:25[0-5]|2[0-4]\d|[01]?\d\d?)$")
_IP6 = re.compile(r"^(?:[0-9A-Fa-f]{1,4}:){7}[0-9A-Fa-f]{1,4}$")


class _Err(Exception):
    def __init__(self, code, message, status=400, **extra):
        super().__init__(message)
        self.code, self.message, self.status, self.extra = code, message, status, extra


def _val(msg, field=None):
    return _Err("ValidationException", msg, 400, reason="FIELD_VALIDATION_FAILED", **({"fieldList": [{"name": field, "message": msg}]} if field else {}))


def _nf(msg):
    return _Err("ResourceNotFoundException", msg, 404)


def _conflict(msg, rid="", rtype="Case"):
    return _Err("ConflictException", msg, 409, resourceId=rid, resourceType=rtype)


def _state(store) -> dict:
    s = store.account.setdefault("security_ir", {})
    s.setdefault("cases", {})
    s.setdefault("memberships", {})
    s.setdefault("tags", {})
    s.setdefault("seq", 0)
    s.setdefault("tokens", {})
    return s


def _now():
    return round(time.time(), 3)


def _region(lheaders):
    m = re.search(r"Credential=[^/]+/\d+/([a-z0-9-]+)/", (lheaders or {}).get("authorization", "") or "")
    return m.group(1) if m and m.group(1) in REGIONS else DEFAULT_REGION


def _page(items, p, key):
    n = int(p.get("maxResults") or 25)
    if n < 1 or n > 100:
        raise _val("maxResults is out of range", "maxResults")
    tok = p.get("nextToken")
    if tok is not None and not str(tok).isdigit():
        raise _Err("InvalidTokenException", "The nextToken is not valid.", 423)
    start = int(tok or 0)
    out = {key: items[start:start + n], "total": len(items)}
    if start + n < len(items):
        out["nextToken"] = str(start + n)
    return out


def _edit(case, action, message, principal="arn:aws:iam::%s:user/vyomi-admin" % ACCT):
    case["_edits"].append({"eventTimestamp": _now(), "principal": principal, "action": action, "message": message if len(message) >= 10 else message + " (Vyomi)"})
    case["lastUpdatedDate"] = _now()


def _need_membership(st):
    if not any(m["membershipStatus"] == "Active" for m in st["memberships"].values()):
        raise _Err("SecurityIncidentResponseNotActiveException", "Security Incident Response is not active in this account: create a membership first.", 400)


def _case(st, cid):
    if not isinstance(cid, str) or not re.fullmatch(r"\d{10,32}.*", cid):
        raise _val("caseId must match \\d{10,32}.*", "caseId")
    c = st["cases"].get(cid)
    if not c:
        raise _nf("Case %s does not exist." % cid)
    return c


def _member(st, mid):
    if not isinstance(mid, str) or not re.fullmatch(r"m-[a-z0-9]{10,32}", mid):
        raise _val("membershipId must match m-[a-z0-9]{10,32}", "membershipId")
    m = st["memberships"].get(mid)
    if not m:
        raise _nf("Membership %s does not exist." % mid)
    return m


def _open(c):
    if c["caseStatus"] == "Closed":
        raise _conflict("Case %s is closed and can no longer be changed." % c["caseId"], c["caseId"])


def _watchers(xs):
    out = []
    for w in xs or []:
        if not _EMAIL.match(w.get("email", "")) or not (6 <= len(w["email"]) <= 254):
            raise _val("Invalid watcher email: %r" % w.get("email"), "watchers")
        out.append({k: w[k] for k in ("email", "name", "jobTitle") if w.get(k)})
    return out


def _ips(xs):
    out = []
    for x in xs or []:
        ip = x.get("ipAddress", "")
        if not (_IP4.match(ip) or _IP6.match(ip.upper())):
            raise _val("Invalid threat actor IP address: %r" % ip, "threatActorIpAddresses")
        out.append({k: x[k] for k in ("ipAddress", "userAgent") if x.get(k)})
    return out


def _regions(xs):
    for x in xs or []:
        if x.get("region") not in REGIONS:
            raise _val("Invalid AWS Region: %r" % x.get("region"), "impactedAwsRegions")
    return [{"region": x["region"]} for x in xs or []]


def _accounts(xs):
    for a in xs or []:
        if not re.fullmatch(r"\d{12}", str(a)):
            raise _val("Invalid account id: %r" % a, "impactedAccounts")
    return list(xs or [])


def _case_summary(c):
    keys = ("caseId", "lastUpdatedDate", "title", "caseArn", "engagementType", "caseStatus", "createdDate", "closedDate", "resolverType", "pendingAction")
    return {k: c[k] for k in keys if k in c}


def _case_view(c):
    keys = ("title", "caseArn", "description", "caseStatus", "engagementType", "reportedIncidentStartDate", "actualIncidentStartDate", "impactedAwsRegions", "threatActorIpAddresses",
            "pendingAction", "impactedAccounts", "watchers", "createdDate", "lastUpdatedDate", "closureCode", "resolverType", "impactedServices", "caseAttachments", "closedDate", "caseMetadata")
    return {k: c[k] for k in keys if k in c}


def _tags(raw):
    if raw is None:
        return {}
    if not isinstance(raw, dict) or len(raw) > 200 or any(not isinstance(k, str) or not 1 <= len(k) <= 128 for k in raw):
        raise _val("tags must be a map of up to 200 entries with 1-128 character keys", "tags")
    return {k: str(v) for k, v in raw.items()}


# ── memberships ─────────────────────────────────────────────────────────────────────────────────────────────────────
def _team(xs):
    if not isinstance(xs, list) or not 2 <= len(xs) <= 10:
        raise _val("incidentResponseTeam needs 2 to 10 responders", "incidentResponseTeam")
    for r in xs:
        if not _EMAIL.match(r.get("email", "")) or not 3 <= len(r.get("name", "")) <= 50:
            raise _val("Each responder needs a name (3-50 characters) and a valid email", "incidentResponseTeam")
    return xs


def create_membership(st, p, ctx):
    name = p.get("membershipName")
    if not isinstance(name, str) or not 3 <= len(name) <= 50:
        raise _val("membershipName must be 3-50 characters", "membershipName")
    team = _team(p.get("incidentResponseTeam"))
    feats = p.get("optInFeatures") or [{"featureName": "Triage", "isEnabled": False}]
    for f in feats:
        if f.get("featureName") != "Triage":
            raise _val("Unknown opt-in feature %r" % f.get("featureName"), "optInFeatures")
    tok = p.get("clientToken")
    if tok and tok in st["tokens"]:
        return {"membershipId": st["tokens"][tok]}
    if any(m["membershipStatus"] == "Active" and m["region"] == ctx["region"] for m in st["memberships"].values()):
        raise _conflict("An active Security Incident Response membership already exists in this account and Region.", "", "Membership")
    mid = "m-" + uuid.uuid4().hex[:12]
    org = bool(p.get("coverEntireOrganization"))
    st["memberships"][mid] = {"membershipId": mid, "accountId": ACCT, "region": ctx["region"], "membershipName": name,
                              "membershipArn": "arn:aws:security-ir:%s:%s:membership/%s" % (ctx["region"], ACCT, mid), "membershipStatus": "Active",
                              "membershipActivationTimestamp": _now(), "customerType": "Organization" if org else "Standalone", "numberOfAccountsCovered": 1,
                              "incidentResponseTeam": team, "optInFeatures": feats,
                              "membershipAccountsConfigurations": {"coverEntireOrganization": org, "organizationalUnits": []}}
    st["tags"][st["memberships"][mid]["membershipArn"]] = _tags(p.get("tags"))
    if tok:
        st["tokens"][tok] = mid
    return {"membershipId": mid}


def get_membership(st, p, ctx, membershipId):
    return {k: v for k, v in _member(st, membershipId).items()}


def list_memberships(st, p, ctx):
    items = [{k: m[k] for k in ("membershipId", "accountId", "region", "membershipArn", "membershipStatus")} for m in st["memberships"].values()]
    out = _page(items, p, "items")
    out.pop("total", None)
    return out


def update_membership(st, p, ctx, membershipId):
    m = _member(st, membershipId)
    if m["membershipStatus"] == "Cancelled":
        if not p.get("undoMembershipCancellation"):
            raise _conflict("The membership is cancelled; set undoMembershipCancellation to reactivate it.", membershipId, "Membership")
        m["membershipStatus"] = "Active"
        m.pop("membershipDeactivationTimestamp", None)
    elif p.get("undoMembershipCancellation"):
        raise _conflict("The membership is not cancelled.", membershipId, "Membership")
    if p.get("membershipName") is not None:
        if not 3 <= len(p["membershipName"]) <= 50:
            raise _val("membershipName must be 3-50 characters", "membershipName")
        m["membershipName"] = p["membershipName"]
    if p.get("incidentResponseTeam") is not None:
        m["incidentResponseTeam"] = _team(p["incidentResponseTeam"])
    if p.get("optInFeatures") is not None:
        m["optInFeatures"] = p["optInFeatures"]
    u = p.get("membershipAccountsConfigurationsUpdate")
    if u:
        cfg = m["membershipAccountsConfigurations"]
        if u.get("coverEntireOrganization") is not None:
            cfg["coverEntireOrganization"] = bool(u["coverEntireOrganization"])
        ous = [o for o in cfg["organizationalUnits"] if o not in (u.get("organizationalUnitsToRemove") or [])]
        cfg["organizationalUnits"] = ous + [o for o in u.get("organizationalUnitsToAdd") or [] if o not in ous]
    return {}


def cancel_membership(st, p, ctx, membershipId):
    m = _member(st, membershipId)
    if m["membershipStatus"] != "Active":
        raise _conflict("Only an active membership can be cancelled.", membershipId, "Membership")
    if any(c["caseStatus"] != "Closed" for c in st["cases"].values()):
        raise _conflict("Close all open cases before cancelling the membership.", membershipId, "Membership")
    m["membershipStatus"] = "Cancelled"
    m["membershipDeactivationTimestamp"] = _now()
    return {"membershipId": membershipId}


def batch_member_details(st, p, ctx, membershipId):
    m = _member(st, membershipId)
    items, errors = [], []
    for a in p.get("accountIds") or []:
        if not re.fullmatch(r"\d{12}", str(a)):
            raise _val("accountIds must be 12-digit account ids", "accountIds")
        if a == m["accountId"]:
            items.append({"accountId": a, "relationshipStatus": "Associated", "relationshipType": "Organization" if m["customerType"] == "Organization" else "Unrelated"})
        else:
            errors.append({"accountId": a, "error": "AccountNotCovered", "message": "Vyomi simulates the caller account only; %s is not part of this membership." % a})
    return {"items": items, "errors": errors}


def finding_metrics(st, p, ctx, membershipId):
    _member(st, membershipId)
    return {k: 0 for k in ("findingsIngestedSecurityHub", "findingsIngestedGuardDuty", "findingsTriaged", "findingsTriagedFalsePositive", "totalFindingsInvestigated", "findingsInvestigated",
                           "findingsInvestigatedFalsePositive", "findingsEscalated", "findingsEscalatedFalsePositive", "findingsTruePositive", "findingsTriagedInProgress",
                           "findingsInvestigatedInProgress", "findingsEscalatedInProgress", "postureFindings")}


# ── cases ───────────────────────────────────────────────────────────────────────────────────────────────────────────
def create_case(st, p, ctx):
    _need_membership(st)
    tok = p.get("clientToken")
    if tok and tok in st["tokens"]:
        return {"caseId": st["tokens"][tok]}
    title, desc = p.get("title"), p.get("description")
    if not isinstance(title, str) or not 1 <= len(title) <= 300:
        raise _val("title must be 1-300 characters", "title")
    if not isinstance(desc, str) or not 1 <= len(desc) <= 8000:
        raise _val("description must be 1-8000 characters", "description")
    if p.get("engagementType") not in ("Security Incident", "Investigation"):
        raise _val("engagementType must be Security Incident or Investigation", "engagementType")
    rt = p.get("resolverType", "Self")
    if rt not in ("AWS", "Self"):
        raise _val("resolverType must be AWS or Self", "resolverType")
    if p.get("reportedIncidentStartDate") is None:
        raise _val("reportedIncidentStartDate is required", "reportedIncidentStartDate")
    if len(st["cases"]) >= MAX_CASES:
        raise _Err("ServiceQuotaExceededException", "The case quota (%d) is reached." % MAX_CASES, 402, resourceId="cases", resourceType="Case", serviceCode="security-ir", quotaCode="L-VYOMI-CASES")
    st["seq"] += 1
    cid = "%010d" % (st["seq"] + 1000)
    now = _now()
    c = {"caseId": cid, "caseArn": "arn:aws:security-ir:%s:%s:case/%s" % (ctx["region"], ACCT, cid), "title": title, "description": desc, "caseStatus": "Submitted",
         "engagementType": p["engagementType"], "reportedIncidentStartDate": p["reportedIncidentStartDate"], "impactedAwsRegions": _regions(p.get("impactedAwsRegions")),
         "threatActorIpAddresses": _ips(p.get("threatActorIpAddresses")), "pendingAction": "None", "impactedAccounts": _accounts(p.get("impactedAccounts")),
         "watchers": _watchers(p.get("watchers")), "createdDate": now, "lastUpdatedDate": now, "resolverType": rt, "impactedServices": list(p.get("impactedServices") or []),
         "caseAttachments": [], "caseMetadata": [{"key": "vyomi:simulated", "value": "true"}],
         "_comments": [], "_edits": [], "_att": {}}
    _edit(c, "Case Created", "Case %s created (%s, %s resolver)." % (cid, p["engagementType"], rt))
    st["cases"][cid] = c
    st["tags"][c["caseArn"]] = _tags(p.get("tags"))
    if tok:
        st["tokens"][tok] = cid
    return {"caseId": cid}


def get_case(st, p, ctx, caseId):
    _need_membership(st)
    return _case_view(_case(st, caseId))


def list_cases(st, p, ctx):
    _need_membership(st)
    items = [_case_summary(c) for c in sorted(st["cases"].values(), key=lambda x: -x["createdDate"])]
    return _page(items, p, "items")


def _apply_list(cur, add, delete, key, label):
    k = (lambda x: json.dumps(x, sort_keys=True)) if key else (lambda x: x)
    gone = {k(x) for x in delete or []}
    out = [x for x in cur if k(x) not in gone]
    have = {k(x) for x in out}
    for x in add or []:
        if k(x) not in have:
            out.append(x)
            have.add(k(x))
    return out


def update_case(st, p, ctx, caseId):
    _need_membership(st)
    c = _case(st, caseId)
    _open(c)
    changed = []
    for f, lo, hi in (("title", 1, 300), ("description", 1, 8000)):
        if p.get(f) is not None:
            if not lo <= len(p[f]) <= hi:
                raise _val("%s must be %d-%d characters" % (f, lo, hi), f)
            c[f] = p[f]
            changed.append(f)
    for f in ("reportedIncidentStartDate", "actualIncidentStartDate"):
        if p.get(f) is not None:
            c[f] = p[f]
            changed.append(f)
    if p.get("engagementType") is not None:
        if p["engagementType"] not in ("Security Incident", "Investigation"):
            raise _val("engagementType must be Security Incident or Investigation", "engagementType")
        c["engagementType"] = p["engagementType"]
        changed.append("engagementType")
    c["watchers"] = _apply_list(c["watchers"], _watchers(p.get("watchersToAdd")), p.get("watchersToDelete"), True, "watchers")
    c["threatActorIpAddresses"] = _apply_list(c["threatActorIpAddresses"], _ips(p.get("threatActorIpAddressesToAdd")), p.get("threatActorIpAddressesToDelete"), True, "ips")
    c["impactedServices"] = _apply_list(c["impactedServices"], p.get("impactedServicesToAdd"), p.get("impactedServicesToDelete"), False, "services")
    c["impactedAwsRegions"] = _apply_list(c["impactedAwsRegions"], _regions(p.get("impactedAwsRegionsToAdd")), p.get("impactedAwsRegionsToDelete"), True, "regions")
    c["impactedAccounts"] = _apply_list(c["impactedAccounts"], _accounts(p.get("impactedAccountsToAdd")), p.get("impactedAccountsToDelete"), False, "accounts")
    if p.get("caseMetadata") is not None:
        meta = {e["key"]: e["value"] for e in c["caseMetadata"]}
        for e in p["caseMetadata"]:
            if not e.get("key") or not e.get("value"):
                raise _val("caseMetadata entries need a key and a value", "caseMetadata")
            meta[e["key"]] = e["value"]
        c["caseMetadata"] = [{"key": k, "value": v} for k, v in meta.items()]
    _edit(c, "Case Updated", "Case %s updated: %s." % (caseId, ", ".join(changed + [k[:-5] if k.endswith(("ToAdd",)) else k for k in p if k.endswith(("ToAdd", "ToDelete"))]) or "no field changed"))
    return {}


def update_case_status(st, p, ctx, caseId):
    _need_membership(st)
    c = _case(st, caseId)
    new = p.get("caseStatus")
    if new not in SELF_STATUSES:
        raise _val("caseStatus must be one of %s" % ", ".join(SELF_STATUSES), "caseStatus")
    _open(c)
    if c["resolverType"] != "Self":
        raise _val("Only the status of a self-managed case can be changed; this case is resolved by AWS.", "caseId")
    if c["caseStatus"] == new:
        raise _conflict("Case %s is already in status %s." % (caseId, new), caseId)
    old = c["caseStatus"]
    c["caseStatus"] = new
    _edit(c, "Case Status Updated", "Case status changed from %s to %s." % (old, new))
    return {"caseStatus": new}


def close_case(st, p, ctx, caseId):
    _need_membership(st)
    c = _case(st, caseId)
    _open(c)
    c.update(caseStatus="Closed", closedDate=_now(), closureCode="Investigation Completed", pendingAction="None")
    _edit(c, "Case Closed", "Case %s closed." % caseId)
    return {"caseStatus": "Closed", "closedDate": c["closedDate"]}


def update_resolver_type(st, p, ctx, caseId):
    _need_membership(st)
    c = _case(st, caseId)
    rt = p.get("resolverType")
    if rt not in ("AWS", "Self"):
        raise _val("resolverType must be AWS or Self", "resolverType")
    _open(c)
    if c["resolverType"] == rt:
        raise _conflict("Case %s already has resolverType %s." % (caseId, rt), caseId)
    c["resolverType"] = rt
    if rt == "Self" and c["caseStatus"] in ("Acknowledged", "Ready to Close"):
        c["caseStatus"] = "Submitted"
    c["pendingAction"] = "None"
    _edit(c, "Case Updated To Service Managed" if rt == "AWS" else "Case Updated", "Case resolver changed to %s." % rt)
    return {"caseId": caseId, "caseStatus": c["caseStatus"], "resolverType": rt}


def acknowledge(st, p, ctx, caseId):
    """Vyomi only: stand in for the AWS CIRT acknowledging an AWS-resolved case."""
    _need_membership(st)
    c = _case(st, caseId)
    _open(c)
    if c["resolverType"] != "AWS":
        raise _val("Only an AWS-resolved case is acknowledged by the (simulated) AWS responders.", "caseId")
    if c["caseStatus"] != "Submitted":
        raise _conflict("Case %s is already %s." % (caseId, c["caseStatus"]), caseId)
    c.update(caseStatus="Acknowledged", pendingAction="Customer")
    _comment(c, "Vyomi simulation: there are no AWS Security Incident Response responders in this simulator. This case was acknowledged on request.", VYOMI)
    _edit(c, "Case Acknowledged", "Case %s acknowledged by the Vyomi simulator." % caseId, VYOMI)
    return {"caseId": caseId, "caseStatus": "Acknowledged", "pendingAction": "Customer", "vyomi": {"simulated": True}}


# ── comments / attachments / investigations ─────────────────────────────────────────────────────────────────────────
def _comment(c, body, who="arn:aws:iam::%s:user/vyomi-admin" % ACCT):
    cid = "%06d" % (len(c["_comments"]) + 1)
    now = _now()
    c["_comments"].append({"commentId": cid, "createdDate": now, "lastUpdatedDate": now, "creator": who, "lastUpdatedBy": who, "body": body})
    return cid


def create_comment(st, p, ctx, caseId):
    _need_membership(st)
    c = _case(st, caseId)
    _open(c)
    b = p.get("body")
    if not isinstance(b, str) or not 1 <= len(b) <= 8000:
        raise _val("body must be 1-8000 characters", "body")
    tok = p.get("clientToken")
    if tok and tok in st["tokens"]:
        return {"commentId": st["tokens"][tok]}
    cid = _comment(c, b)
    _edit(c, "Case Comment Added", "A comment was added to case %s." % caseId)
    if tok:
        st["tokens"][tok] = cid
    return {"commentId": cid}


def update_comment(st, p, ctx, caseId, commentId):
    _need_membership(st)
    c = _case(st, caseId)
    _open(c)
    cm = next((x for x in c["_comments"] if x["commentId"] == commentId), None)
    if not cm:
        raise _nf("Comment %s does not exist on case %s." % (commentId, caseId))
    if cm["creator"] == VYOMI:
        raise _Err("AccessDeniedException", "A comment written by the (simulated) AWS responders cannot be edited.", 403)
    b = p.get("body")
    if not isinstance(b, str) or not 1 <= len(b) <= 8000:
        raise _val("body must be 1-8000 characters", "body")
    cm.update(body=b, lastUpdatedDate=_now())
    _edit(c, "Case Comment Updated", "Comment %s on case %s was updated." % (commentId, caseId))
    return {"commentId": commentId, "body": b}


def list_comments(st, p, ctx, caseId):
    _need_membership(st)
    return _page(list(_case(st, caseId)["_comments"]), p, "items")


def list_edits(st, p, ctx, caseId):
    _need_membership(st)
    return _page(list(_case(st, caseId)["_edits"]), p, "items")


def upload_url(st, p, ctx, caseId):
    _need_membership(st)
    c = _case(st, caseId)
    _open(c)
    fn, ln = p.get("fileName"), p.get("contentLength")
    if not isinstance(fn, str) or not re.fullmatch(r"[\w .\-()]{1,255}", fn):
        raise _val("fileName must be 1-255 characters (letters, digits, space, . _ - ( ))", "fileName")
    if not isinstance(ln, int) or not 1 <= ln <= 104857600:
        raise _val("contentLength must be between 1 byte and 100 MiB", "contentLength")
    if len(c["caseAttachments"]) >= 100:
        raise _Err("ServiceQuotaExceededException", "A case holds at most 100 attachments.", 402, resourceId=caseId, resourceType="Case", serviceCode="security-ir", quotaCode="L-VYOMI-ATT")
    aid = str(uuid.uuid4())
    c["caseAttachments"].append({"attachmentId": aid, "fileName": fn, "attachmentStatus": "Verified", "creator": "arn:aws:iam::%s:user/vyomi-admin" % ACCT, "createdDate": _now()})
    c["_att"][aid] = ln
    _edit(c, "Case Attachment Url Uploaded", "Attachment %s (%s, %d bytes) was registered on case %s." % (aid, fn, ln, caseId))
    return {"attachmentPresignedUrl": "https://vyomi-security-ir.s3.%s.amazonaws.com/%s/%s?X-Amz-Expires=300&X-Vyomi-Note=metadata-only" % (ctx["region"], caseId, aid)}


def download_url(st, p, ctx, caseId, attachmentId):
    _need_membership(st)
    c = _case(st, caseId)
    if attachmentId not in c["_att"]:
        raise _nf("Attachment %s does not exist on case %s." % (attachmentId, caseId))
    return {"attachmentPresignedUrl": "https://vyomi-security-ir.s3.%s.amazonaws.com/%s/%s?X-Amz-Expires=300&X-Vyomi-Note=metadata-only" % (ctx["region"], caseId, attachmentId)}


def list_investigations(st, p, ctx, caseId):
    _need_membership(st)
    _case(st, caseId)
    return {"investigationActions": []}


def send_feedback(st, p, ctx, caseId, resultId):
    _need_membership(st)
    _case(st, caseId)
    if p.get("usefulness") not in ("USEFUL", "NOT_USEFUL"):
        raise _val("usefulness must be USEFUL or NOT_USEFUL", "usefulness")
    raise _nf("Investigation result %s does not exist: this simulator runs no investigations." % resultId)


# ── tags ────────────────────────────────────────────────────────────────────────────────────────────────────────────
def _tag_target(st, arn):
    if arn not in st["tags"]:
        raise _nf("Resource %s does not exist." % arn)
    return st["tags"][arn]


def tag_ops(st, method, arn, p, q):
    t = _tag_target(st, arn)
    if method == "GET":
        return {"tags": dict(t)}
    if method == "POST":
        new = _tags(p.get("tags"))
        if len(t) + len([k for k in new if k not in t]) > 200:
            raise _Err("ServiceQuotaExceededException", "A resource holds at most 200 tags.", 402, resourceId=arn, resourceType="Tag", serviceCode="security-ir", quotaCode="L-VYOMI-TAGS")
        t.update(new)
        return {}
    keys = q.get("tagKeys") or []
    for k in [keys] if isinstance(keys, str) else keys:
        t.pop(k, None)
    return {}


# ── routing ─────────────────────────────────────────────────────────────────────────────────────────────────────────
_ID = r"(?P<caseId>[^/]+)"
_MID = r"(?P<membershipId>[^/]+)"
_ROUTES = [
    ("POST", r"^/v1/create-case$", create_case),
    ("POST", r"^/v1/list-cases$", list_cases),
    ("GET", r"^/v1/cases/%s/get-case$" % _ID, get_case),
    ("POST", r"^/v1/cases/%s/update-case$" % _ID, update_case),
    ("POST", r"^/v1/cases/%s/update-case-status$" % _ID, update_case_status),
    ("POST", r"^/v1/cases/%s/close-case$" % _ID, close_case),
    ("POST", r"^/v1/cases/%s/update-resolver-type$" % _ID, update_resolver_type),
    ("POST", r"^/v1/cases/%s/create-comment$" % _ID, create_comment),
    ("PUT", r"^/v1/cases/%s/update-case-comment/(?P<commentId>[^/]+)$" % _ID, update_comment),
    ("POST", r"^/v1/cases/%s/list-comments$" % _ID, list_comments),
    ("POST", r"^/v1/cases/%s/list-case-edits$" % _ID, list_edits),
    ("POST", r"^/v1/cases/%s/get-presigned-url$" % _ID, upload_url),
    ("GET", r"^/v1/cases/%s/get-presigned-url/(?P<attachmentId>[^/]+)$" % _ID, download_url),
    ("GET", r"^/v1/cases/%s/list-investigations$" % _ID, list_investigations),
    ("POST", r"^/v1/cases/%s/feedback/(?P<resultId>[^/]+)/send-feedback$" % _ID, send_feedback),
    ("POST", r"^/v1/membership$", create_membership),
    ("POST", r"^/v1/memberships$", list_memberships),
    ("GET", r"^/v1/membership/%s$" % _MID, get_membership),
    ("PUT", r"^/v1/membership/%s$" % _MID, cancel_membership),
    ("PUT", r"^/v1/membership/%s/update-membership$" % _MID, update_membership),
    ("POST", r"^/v1/membership/%s/batch-member-details$" % _MID, batch_member_details),
    ("GET", r"^/v1/membership/%s/finding-metrics$" % _MID, finding_metrics),
    ("POST", r"^/v1/vyomi/cases/%s/acknowledge$" % _ID, acknowledge),
]
_COMPILED = [(m, re.compile(rx), fn) for m, rx, fn in _ROUTES]
_STATUS = {"create_case": 201, "create_comment": 201, "create_membership": 201, "upload_url": 201, "download_url": 201, "update_case_status": 201}


def dispatch(store, method, path, query, lheaders, body):
    method = method.upper()
    path = "/" + (path or "").split("?", 1)[0].strip("/")
    q = {k: (v[0] if isinstance(v, list) and len(v) == 1 else v) for k, v in (query or {}).items()}

    def resp(status, doc, err=None):
        h = {"content-type": "application/json"}
        if err:
            h["x-amzn-errortype"] = err
        return {"status": status, "headers": h, "body": json.dumps(doc).encode()}
    try:
        p = json.loads(body) if body else {}
        if not isinstance(p, dict):
            raise ValueError
    except ValueError:
        return resp(400, {"message": "The request body must be a JSON object.", "reason": "CANNOT_PARSE"}, "ValidationException")
    st = _state(store)
    ctx = {"region": _region(lheaders)}
    try:
        if path.startswith("/v1/tags/"):
            out, code = tag_ops(st, method, unquote(path[len("/v1/tags/"):]), p, q), (204 if method == "POST" else 200)
        else:
            for m, rx, fn in _COMPILED:
                mt = rx.match(path) if m == method else None
                if mt:
                    out, code = fn(st, p, ctx, **{k: unquote(v) for k, v in mt.groupdict().items()}), _STATUS.get(fn.__name__, 200)
                    break
            else:
                return resp(404, {"message": "Unknown operation %s %s" % (method, path)}, "UnknownOperationException")
        if method != "GET":
            try:
                store.persist()
            except Exception:
                pass
        return resp(code, out) if code != 204 else {"status": 204, "headers": {}, "body": b""}
    except _Err as e:
        return resp(e.status, {"message": e.message, **e.extra}, e.code)
