# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""Amazon Detective (rest-json, SigV4 signing name `detective`) — substrate-independent. NO fastapi/boto3.

Built: CreateGraph/ListGraphs/DeleteGraph, members (CreateMembers/GetMembers/ListMembers/DeleteMembers), ListDatasourcePackages,
investigations (StartInvestigation/GetInvestigation/ListInvestigations/ListIndicators/UpdateInvestigationState) and tags
(TagResource/UntagResource/ListTagsForResource).

Wave 2: indicator enrichment (each finding -> RELATED_FINDING + a TTP_OBSERVED indicator whose Tactic/Technique come from a fixed Vyomi
rule->MITRE table; RELATED_FINDING_GROUP when an actor has two or more findings), and Vyomi EXTENSION endpoints (not AWS APIs; no IAM
mapping): POST /vyomi/finding-groups, POST /vyomi/entity-profile, POST /vyomi/investigate (investigate any ARN or an IP address).

Honest limits (core/capabilities/aws/detective.json): there is NO behaviour graph, entity profile, ML baseline or log ingestion.
An investigation over an IAM user/role is a deterministic join over the GuardDuty-style findings the Vyomi rule engine
(core/secscan_core.py, detector=vyomi-rules, grade C) already holds for that actor: each matching finding becomes a RELATED_FINDING
indicator and the highest finding severity becomes the investigation severity. Entity profiles / finding groups / IP investigations are joins over the same rows (an IP "matches" only when the finding text
mentions it; the rule engine records no source IPs). Invited members stay INVITED (there is no second
account to accept); the graph owner account is always ENABLED.

State: `store.account["detective"]`.
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone

ACCOUNT = "123456789012"
REGION = "us-east-1"
SEV = {"CRITICAL": "CRITICAL", "HIGH": "HIGH", "MEDIUM": "MEDIUM", "LOW": "LOW", "INFORMATIONAL": "INFORMATIONAL"}
_RANK = ["INFORMATIONAL", "LOW", "MEDIUM", "HIGH", "CRITICAL"]


def _inv_id():
    """Detective InvestigationId is exactly 21 digits (botocore: min 21, max 21, ^[0-9]+$)."""
    return "%021d" % (uuid.uuid4().int % 10 ** 21)


class _Err(Exception):
    def __init__(self, code, msg, status=400):
        self.code, self.msg, self.status = code, msg, status


def _iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _bag(store):
    b = store.account.setdefault("detective", {})
    b.setdefault("graphs", {})
    b.setdefault("tags", {})
    return b


def _resp(status, doc=None):
    return {"status": status, "headers": {"content-type": "application/json", "x-amzn-requestid": "vyomi-detective"},
            "body": b"" if doc is None else json.dumps(doc).encode()}


def _err_resp(e):
    return {"status": e.status, "headers": {"content-type": "application/json", "x-amzn-errortype": e.code, "x-amzn-requestid": "vyomi-detective"},
            "body": json.dumps({"Message": e.msg, "message": e.msg}).encode()}


def _graph_arn(gid):
    return f"arn:aws:detective:{REGION}:{ACCOUNT}:graph:{gid}"


def _page(items, p):
    n = int(p.get("MaxResults") or 100)
    start = int(p.get("NextToken") or 0)
    return items[start:start + n], (str(start + n) if start + n < len(items) else None)


def dispatch(store, method: str, path: str, body: bytes, threats=None, persist=None, query=None):
    """`threats()` -> secscan_core.detect() rows (the GuardDuty-style findings investigations are derived from)."""
    raw = path
    q = dict(query or {})
    if "?" in raw:
        for kv in raw.split("?", 1)[1].split("&"):
            k, _, v = kv.partition("=")
            q.setdefault(k, v)
    path = raw.split("?", 1)[0].rstrip("/") or "/"
    try:
        p = json.loads(body) if body else {}
    except ValueError:
        return _err_resp(_Err("ValidationException", "invalid JSON body"))
    b = _bag(store)
    try:
        out = _route(b, method, path, p, threats, q)
    except _Err as e:
        return _err_resp(e)
    if method != "GET" and persist:
        try:
            persist()
        except Exception:
            pass
    return out


def _graph(b, p):
    g = b["graphs"].get(p.get("GraphArn") or "")
    if not g:
        raise _Err("ResourceNotFoundException", f"Graph {p.get('GraphArn')} not found.", 404)
    return g


def _member_out(g, m):
    return {"AccountId": m["AccountId"], "EmailAddress": m.get("EmailAddress", ""), "GraphArn": g["Arn"], "AdministratorId": ACCOUNT, "MasterId": ACCOUNT,
            "Status": m["Status"], "InvitedTime": m["InvitedTime"], "UpdatedTime": m["UpdatedTime"], "VolumeUsageInBytes": 0,
            "DatasourcePackageIngestStates": {"DETECTIVE_CORE": "STARTED"}}


def _entity(arn):
    m = re.match(r"^arn:aws:iam::\d{12}:(user|role)/(.+)$", arn or "")
    if not m:
        raise _Err("ValidationException", "EntityArn must be an IAM user or role ARN.")
    return ("IAM_USER" if m.group(1) == "user" else "IAM_ROLE"), m.group(2).rsplit("/", 1)[-1]


# fixed Vyomi mapping of rule-engine rules to MITRE ATT&CK tactic/technique (a label, not a detection model)
_TTP = {"audit-log-disabled": ("Defense Evasion", "T1562.008 Disable Cloud Logs"), "priv-escalation": ("Privilege Escalation", "T1098 Account Manipulation"),
        "credential-persistence": ("Persistence", "T1098.001 Additional Cloud Credentials"), "recon-burst": ("Discovery", "T1580 Cloud Infrastructure Discovery"),
        "auth-failure-burst": ("Credential Access", "T1110 Brute Force"), "key-destruction": ("Impact", "T1485 Data Destruction"),
        "storage-public": ("Collection", "T1530 Data from Cloud Storage"), "block-public-access-disabled": ("Defense Evasion", "T1562 Impair Defenses"),
        "network-exposed": ("Initial Access", "T1190 Exploit Public-Facing Application")}
_IP = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")


def _group_id(actor):
    import hashlib
    return "fg-" + hashlib.sha1(str(actor).encode()).hexdigest()[:16]


def _indicators(rel):
    out = []
    for t in rel:
        out.append({"IndicatorType": "RELATED_FINDING", "IndicatorDetail": {"RelatedFindingDetail": {
            "Arn": f"arn:aws:guardduty:{REGION}:{ACCOUNT}:detector/vyomi/finding/{t['id']}", "Type": t["type"]}}})
        tac = _TTP.get(t.get("rule"))
        if tac:
            out.append({"IndicatorType": "TTP_OBSERVED", "IndicatorDetail": {"TTPsObservedDetail": {
                "Tactic": tac[0], "Technique": tac[1], "Procedure": t.get("title", ""), "ProcedureCount": int(t.get("count") or 1)}}})
    by = {}
    for t in rel:
        by.setdefault(t.get("actor"), []).append(t)
    for actor, ts in by.items():
        if actor and len(ts) >= 2:
            out.append({"IndicatorType": "RELATED_FINDING_GROUP", "IndicatorDetail": {"RelatedFindingGroupDetail": {"Id": _group_id(actor)}}})
    return out


def _match_entity(t, arn, name):
    low = str(arn).lower()
    return t.get("actor") == name or name in str(t.get("resource", "")) or (low and low in (str(t.get("description", "")) + str(t.get("resource", ""))).lower())


def _sev_of(rel):
    return max((SEV.get(t["severity"], "LOW") for t in rel), key=_RANK.index, default="INFORMATIONAL")


def _untag_keys(q):
    v = q.get("tagKeys") or q.get("TagKeys") or ""
    return [k for x in (v if isinstance(v, list) else [v]) for k in str(x).split(",") if k]


def _route(b, method, path, p, threats, q=None):
    q = q or {}
    if path == "/graph" and method == "POST":
        gid = uuid.uuid4().hex
        arn = _graph_arn(gid)
        b["graphs"][arn] = {"Arn": arn, "CreatedTime": _iso(), "members": {ACCOUNT: {"AccountId": ACCOUNT, "Status": "ENABLED", "InvitedTime": _iso(), "UpdatedTime": _iso()}},
                            "investigations": {}}
        if p.get("Tags"):
            b["tags"][arn] = dict(p["Tags"])
        return _resp(200, {"GraphArn": arn})
    if path == "/graphs/list" and method == "POST":
        chunk, nxt = _page([{"Arn": g["Arn"], "CreatedTime": g["CreatedTime"]} for g in b["graphs"].values()], p)
        return _resp(200, {"GraphList": chunk, **({"NextToken": nxt} if nxt else {})})
    if path == "/graph/removal" and method == "POST":
        g = _graph(b, p)
        del b["graphs"][g["Arn"]]
        return _resp(200)
    if path == "/graph/members" and method == "POST":
        g = _graph(b, p)
        done, bad = [], []
        for a in p.get("Accounts") or []:
            aid = str(a.get("AccountId", ""))
            if not re.match(r"^\d{12}$", aid):
                bad.append({"AccountId": aid, "Reason": "Invalid account id"})
                continue
            if aid in g["members"]:
                bad.append({"AccountId": aid, "Reason": "Account is already a member of the graph"})
                continue
            g["members"][aid] = {"AccountId": aid, "EmailAddress": a.get("EmailAddress", ""), "Status": "INVITED", "InvitedTime": _iso(), "UpdatedTime": _iso()}
            done.append(_member_out(g, g["members"][aid]))
        return _resp(200, {"Members": done, "UnprocessedAccounts": bad})
    if path == "/graph/members/list" and method == "POST":
        g = _graph(b, p)
        chunk, nxt = _page([_member_out(g, m) for m in g["members"].values()], p)
        return _resp(200, {"MemberDetails": chunk, **({"NextToken": nxt} if nxt else {})})
    if path == "/graph/members/get" and method == "POST":
        g = _graph(b, p)
        ids = p.get("AccountIds") or []
        return _resp(200, {"MemberDetails": [_member_out(g, g["members"][i]) for i in ids if i in g["members"]],
                           "UnprocessedAccounts": [{"AccountId": i, "Reason": "Account is not a member of the graph"} for i in ids if i not in g["members"]]})
    if path == "/graph/members/removal" and method == "POST":
        g = _graph(b, p)
        ok, bad = [], []
        for i in p.get("AccountIds") or []:
            if i == ACCOUNT:
                bad.append({"AccountId": i, "Reason": "The administrator account cannot be removed from its own graph"})
            elif i in g["members"]:
                del g["members"][i]
                ok.append(i)
            else:
                bad.append({"AccountId": i, "Reason": "Account is not a member of the graph"})
        return _resp(200, {"AccountIds": ok, "UnprocessedAccounts": bad})
    if path == "/graph/datasources/list" and method == "POST":
        _graph(b, p)
        return _resp(200, {"DatasourcePackages": {"DETECTIVE_CORE": {"DatasourcePackageIngestState": "STARTED", "LastIngestStateChange": {}},
                                                  "EKS_AUDIT": {"DatasourcePackageIngestState": "DISABLED", "LastIngestStateChange": {}}}})
    if path == "/investigations/startInvestigation" and method == "POST":
        g = _graph(b, p)
        etype, name = _entity(p.get("EntityArn"))
        rel = [t for t in (threats() if threats else []) if t.get("actor") == name or name in str(t.get("resource", ""))]
        sev = _sev_of(rel)
        iid = _inv_id()
        now = _iso()
        g["investigations"][iid] = {"InvestigationId": iid, "GraphArn": g["Arn"], "EntityArn": p["EntityArn"], "EntityType": etype, "CreatedTime": now,
                                    "ScopeStartTime": p.get("ScopeStartTime") or now, "ScopeEndTime": p.get("ScopeEndTime") or now, "Status": "SUCCESSFUL",
                                    "Severity": sev, "State": "ACTIVE",
                                    "indicators": _indicators(rel)}
        return _resp(200, {"InvestigationId": iid})
    if path in ("/investigations/getInvestigation", "/investigations/listIndicators", "/investigations/updateInvestigationState") and method == "POST":
        g = _graph(b, p)
        inv = g["investigations"].get(p.get("InvestigationId") or "")
        if not inv:
            raise _Err("ResourceNotFoundException", f"Investigation {p.get('InvestigationId')} not found.", 404)
        if path.endswith("getInvestigation"):
            return _resp(200, {k: v for k, v in inv.items() if k != "indicators"})
        if path.endswith("listIndicators"):
            it = p.get("IndicatorType")
            items = [i for i in inv["indicators"] if not it or i["IndicatorType"] == it]
            chunk, nxt = _page(items, p)
            return _resp(200, {"GraphArn": g["Arn"], "InvestigationId": inv["InvestigationId"], "Indicators": chunk, **({"NextToken": nxt} if nxt else {})})
        if p.get("State") not in ("ACTIVE", "ARCHIVED"):
            raise _Err("ValidationException", "State must be ACTIVE or ARCHIVED")
        inv["State"] = p["State"]
        return _resp(200)
    if path == "/investigations/listInvestigations" and method == "POST":
        g = _graph(b, p)
        items = sorted(g["investigations"].values(), key=lambda i: i["CreatedTime"], reverse=True)
        fc = p.get("FilterCriteria") or {}
        if (fc.get("Severity") or {}).get("Value"):
            items = [i for i in items if i["Severity"] == fc["Severity"]["Value"]]
        if (fc.get("Status") or {}).get("Value"):
            items = [i for i in items if i["Status"] == fc["Status"]["Value"]]
        if (fc.get("State") or {}).get("Value"):
            items = [i for i in items if i["State"] == fc["State"]["Value"]]
        rows = [{k: i[k] for k in ("InvestigationId", "Severity", "Status", "State", "CreatedTime", "EntityArn", "EntityType")} for i in items]
        chunk, nxt = _page(rows, p)
        return _resp(200, {"InvestigationDetails": chunk, **({"NextToken": nxt} if nxt else {})})
    # ── Vyomi extensions (not AWS APIs)
    if path == "/vyomi/finding-groups" and method == "POST":
        _graph(b, p)
        by = {}
        for t in (threats() if threats else []):
            by.setdefault(t.get("actor") or "unknown", []).append(t)
        groups = [{"GroupId": _group_id(a), "Actor": a, "FindingCount": len(ts), "Severity": _sev_of(ts), "FindingTypes": sorted({t["type"] for t in ts}),
                   "Tactics": sorted({_TTP[t["rule"]][0] for t in ts if t.get("rule") in _TTP}), "FirstSeen": min(t["firstSeen"] for t in ts),
                   "LastSeen": max(t["lastSeen"] for t in ts), "FindingIds": [t["id"] for t in ts]} for a, ts in sorted(by.items())]
        return _resp(200, {"FindingGroups": groups, "vyomiNote": "Vyomi extension: groups the rule-engine findings by actor; not an AWS API."})
    if path == "/vyomi/entity-profile" and method == "POST":
        g = _graph(b, p)
        arn = p.get("EntityArn") or ""
        etype, name = _entity(arn)
        rel = [t for t in (threats() if threats else []) if _match_entity(t, "", name)]
        ts = [t for t in rel]
        return _resp(200, {"EntityArn": arn, "EntityType": etype, "EntityName": name, "Severity": _sev_of(rel), "FindingCount": len(rel),
                           "FindingsByType": {ty: sum(1 for t in rel if t["type"] == ty) for ty in sorted({t["type"] for t in rel})},
                           "Tactics": sorted({_TTP[t["rule"]][0] for t in ts if t.get("rule") in _TTP}),
                           "RelatedResources": sorted({str(t.get("resource")) for t in rel if t.get("resource")}),
                           "FirstSeen": min((t["firstSeen"] for t in rel), default=None), "LastSeen": max((t["lastSeen"] for t in rel), default=None),
                           "InvestigationIds": [i["InvestigationId"] for i in g["investigations"].values() if i["EntityArn"] == arn],
                           "vyomiNote": "Vyomi extension: a profile joined from rule-engine findings, no behaviour baseline."})
    if path == "/vyomi/investigate" and method == "POST":
        g = _graph(b, p)
        ip, arn = p.get("IpAddress"), p.get("EntityArn")
        if bool(ip) == bool(arn):
            raise _Err("ValidationException", "give exactly one of IpAddress or EntityArn")
        if ip:
            if not _IP.fullmatch(str(ip)) or any(int(x) > 255 for x in str(ip).split(".")):
                raise _Err("ValidationException", "IpAddress must be a dotted IPv4 address")
            rel = [t for t in (threats() if threats else []) if str(ip) in (str(t.get("description", "")) + str(t.get("resource", "")))]
            etype, subject = "IP_ADDRESS", str(ip)
        else:
            name = str(arn).rsplit("/", 1)[-1].rsplit(":", 1)[-1]
            rel = [t for t in (threats() if threats else []) if _match_entity(t, arn, name)]
            etype, subject = "ARN", arn
        iid = _inv_id()
        now = _iso()
        g["investigations"][iid] = {"InvestigationId": iid, "GraphArn": g["Arn"], "EntityArn": subject, "EntityType": etype, "CreatedTime": now, "ScopeStartTime": now,
                                    "ScopeEndTime": now, "Status": "SUCCESSFUL", "Severity": _sev_of(rel), "State": "ACTIVE", "indicators": _indicators(rel)}
        return _resp(200, {"InvestigationId": iid, "EntityType": etype, "FindingCount": len(rel)})
    m = re.match(r"^/tags/(.+)$", path)
    if m:
        t = b["tags"].setdefault(m.group(1), {})
        if method == "GET":
            return _resp(200, {"Tags": dict(t)})
        if method == "POST":
            t.update(p.get("Tags") or {})
            return _resp(204)
        if method == "DELETE":
            for k in _untag_keys(q):
                t.pop(k, None)
            return _resp(204)
    raise _Err("ResourceNotFoundException", f"Unknown Detective operation: {method} {path}", 404)
