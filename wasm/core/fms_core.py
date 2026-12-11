# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""AWS Firewall Manager (FMS) - JSON 1.1 (X-Amz-Target ``AWSFMS_20180101.*``) and smithy-rpc-v2-cbor (``/service/AWSFMS_20180101/operation/<Op>``,
the default of current SDKs), SigV4 signing name ``fms`` - substrate-independent.

State lives in ``store.account["fms"]`` of the S3 ObjectStore (persisted with the buckets, carried by Nano's generic store snapshot).

  * Administration: Associate/Disassociate/Get/PutAdminAccount, GetAdminScope, ListAdminAccountsForOrganization, ListAdminsManagingAccount.
    Firewall Manager needs an AWS Organization, as in AWS: it is read from the simulated Organizations (core/organizations_core); the admin
    account must be an active member of it. ListMemberAccounts = the organization's active accounts.
  * Security policies: PutPolicy / GetPolicy / DeletePolicy / ListPolicies for every policy type (WAF, WAFV2, SHIELD_ADVANCED, SECURITY_GROUPS_*,
    NETWORK_FIREWALL, DNS_FIREWALL, THIRD_PARTY_FIREWALL, IMPORT_NETWORK_FIREWALL, NETWORK_ACL_COMMON): required-field and enum validation,
    ManagedServiceData must be JSON whose ``type`` matches, optimistic-concurrency PolicyUpdateToken, account / organizational-unit scope
    (IncludeMap / ExcludeMap), resource type or list, tag scope, remediation flag.
  * Compliance across the simulated accounts: ListComplianceStatus / GetComplianceDetail / GetViolationDetails / GetProtectionStatus /
    ListDiscoveredResources. Scope is resolved over the organization's accounts. For the in-scope resource types the simulator actually holds
    (EC2 security groups and instances of the management account) a resource is a violator until the policy has remediation enabled; every
    other type, and every member account, has no simulated resources, so it is COMPLIANT with zero violators.
  * Applications and protocols lists, resource sets (items), notification channel, third-party firewall association status, tags.

Honest limits: Firewall Manager deploys NOTHING. Policies are stored and evaluated, not enforced: no web ACL, Shield protection, security
group, firewall or DNS firewall is created or changed in a member account, and RemediationEnabled only flips the stored compliance verdict.
Resources outside the management account, and resources of types the simulator does not model (CloudFront, API Gateway, ALB, ...), are not
discovered. ManagedServiceData is checked for JSON well-formedness and ``type`` only, not against each service's rule schema. NO fastapi/boto3.
"""
from __future__ import annotations

import json
import re
import time
import uuid

try:
    from core import cloudwatch_core as _cw
except ImportError:  # pragma: no cover
    try:
        import cloudwatch_core as _cw  # type: ignore
    except ImportError:
        _cw = None  # type: ignore

PREFIX = "AWSFMS_20180101"
_REGION = "us-east-1"
_TYPES = ["WAF", "WAFV2", "SHIELD_ADVANCED", "SECURITY_GROUPS_COMMON", "SECURITY_GROUPS_CONTENT_AUDIT", "SECURITY_GROUPS_USAGE_AUDIT", "NETWORK_FIREWALL",
          "DNS_FIREWALL", "THIRD_PARTY_FIREWALL", "IMPORT_NETWORK_FIREWALL", "NETWORK_ACL_COMMON"]
_REASON = {"WAF": "RESOURCE_MISSING_WEB_ACL", "WAFV2": "RESOURCE_MISSING_WEB_ACL", "SHIELD_ADVANCED": "RESOURCE_MISSING_SHIELD_PROTECTION",
           "SECURITY_GROUPS_COMMON": "RESOURCE_MISSING_SECURITY_GROUP", "SECURITY_GROUPS_CONTENT_AUDIT": "RESOURCE_VIOLATES_AUDIT_SECURITY_GROUP",
           "SECURITY_GROUPS_USAGE_AUDIT": "SECURITY_GROUP_UNUSED", "NETWORK_FIREWALL": "MISSING_FIREWALL", "IMPORT_NETWORK_FIREWALL": "MISSING_FIREWALL",
           "DNS_FIREWALL": "RESOURCE_MISSING_DNS_FIREWALL", "THIRD_PARTY_FIREWALL": "MISSING_FIREWALL", "NETWORK_ACL_COMMON": "INVALID_NETWORK_ACL_ENTRY"}
_ARN_URI = {"AWS::EC2::SecurityGroup": "arn:aws:ec2:{r}:{a}:security-group/{i}", "AWS::EC2::Instance": "arn:aws:ec2:{r}:{a}:instance/{i}", "AWS::EC2::VPC": "arn:aws:ec2:{r}:{a}:vpc/{i}"}


class _Err(Exception):
    def __init__(self, code, msg, status=400):
        self.code, self.msg, self.status = code, msg, status


def _ts(t=None):
    v = time.time() if t is None else t
    return _cw.Ts(v) if _cw is not None and hasattr(_cw, "Ts") else v


def _st(store) -> dict:
    s = store.account.setdefault("fms", {})
    s.setdefault("admin", None)          # {"AdminAccount", "scope", "status"}
    s.setdefault("policies", {})
    s.setdefault("apps", {})
    s.setdefault("protocols", {})
    s.setdefault("rsets", {})
    s.setdefault("channel", None)
    s.setdefault("tags", {})
    s.setdefault("tpf", {})              # third-party firewall -> status
    return s


# ── Organization / scope ──────────────────────────────────────────────────────────────────────
def _org_accounts(ctx):
    fn = ctx.get("accounts_fn")
    accts = fn() if fn else None
    if accts is None:
        raise _Err("InvalidOperationException", "AWS Firewall Manager requires an AWS Organization with all features enabled; create one first (AWSOrganizationsNotInUseException).")
    return accts


def _need_admin(st):
    if not st["admin"]:
        raise _Err("InvalidOperationException", "No Firewall Manager administrator account is set for this organization (AssociateAdminAccount first).")


def _need(p, *names):
    for n in names:
        if p.get(n) in (None, ""):
            raise _Err("InvalidInputException", f"{n} is required.")


def _acct(a):
    if not isinstance(a, str) or not re.fullmatch(r"\d{12}", a):
        raise _Err("InvalidInputException", f"{a!r} is not a valid 12-digit account id.")
    return a


def _paged(items, p, key):
    mx = p.get("MaxResults")
    if mx is not None and not 1 <= int(mx) <= 100:
        raise _Err("InvalidInputException", "MaxResults must be between 1 and 100.")
    mx = int(mx or 100)
    try:
        off = int(p.get("NextToken") or 0)
    except ValueError:
        raise _Err("InvalidInputException", "Invalid NextToken.")
    out = {key: items[off:off + mx]}
    if off + mx < len(items):
        out["NextToken"] = str(off + mx)
    return out


def _associate_admin(st, ctx, p):
    _need(p, "AdminAccount")
    a = _acct(p["AdminAccount"])
    if not any(x["id"] == a for x in _org_accounts(ctx)):
        raise _Err("InvalidInputException", f"Account {a} is not an active member of the organization.")
    st["admin"] = {"AdminAccount": a, "scope": {"AccountScope": {"AllAccountsEnabled": True}, "OrganizationalUnitScope": {"AllOrganizationalUnitsEnabled": True},
                                                 "RegionScope": {"AllRegionsEnabled": True}, "PolicyTypeScope": {"AllPolicyTypesEnabled": True}}, "status": "ONBOARDING_COMPLETE"}
    return {}


def _put_admin(st, ctx, p):
    _need(p, "AdminAccount")
    _associate_admin(st, ctx, p)
    if p.get("AdminScope"):
        st["admin"]["scope"] = p["AdminScope"]
    return {}


def _disassociate_admin(st, ctx, p):
    if not st["admin"]:
        raise _Err("ResourceNotFoundException", "No Firewall Manager administrator account is associated.", 400)
    if st["policies"]:
        raise _Err("InvalidOperationException", "Delete the Firewall Manager policies before removing the administrator account.")
    st["admin"] = None
    return {}


def _get_admin(st, ctx, p):
    if not st["admin"]:
        return {"RoleStatus": "DELETED"}
    return {"AdminAccount": st["admin"]["AdminAccount"], "RoleStatus": "READY"}


def _get_admin_scope(st, ctx, p):
    _need(p, "AdminAccount")
    if not st["admin"] or st["admin"]["AdminAccount"] != p["AdminAccount"]:
        raise _Err("ResourceNotFoundException", f"{p['AdminAccount']} is not a Firewall Manager administrator.")
    return {"AdminScope": st["admin"]["scope"], "Status": "ONBOARDING_COMPLETE"}


def _list_admins(st, ctx, p):
    _org_accounts(ctx)
    items = [{"AdminAccount": st["admin"]["AdminAccount"], "DefaultAdmin": True, "Status": "ENABLED"}] if st["admin"] else []
    return _paged(items, p, "AdminAccounts")


def _list_members(st, ctx, p):
    return _paged([x["id"] for x in _org_accounts(ctx) if x.get("active", True)], p, "MemberAccounts")


# ── Policies ──────────────────────────────────────────────────────────────────────────────────
def _policy_check(pol):
    for n in ("PolicyName", "SecurityServicePolicyData", "ResourceType", "ExcludeResourceTags", "RemediationEnabled"):
        if pol.get(n) is None or pol.get(n) == "":
            raise _Err("InvalidInputException", f"Policy.{n} is required.")
    if not re.fullmatch(r"[\w:.-]{1,1024}", pol["PolicyName"]):
        raise _Err("InvalidInputException", "PolicyName must be 1-1024 characters (letters, digits, _ : . -).")
    sd = pol["SecurityServicePolicyData"]
    if sd.get("Type") not in _TYPES:
        raise _Err("InvalidTypeException", f"SecurityServicePolicyData.Type must be one of {_TYPES}.")
    msd = sd.get("ManagedServiceData")
    if msd:
        try:
            doc = json.loads(msd)
        except ValueError:
            raise _Err("InvalidInputException", "ManagedServiceData is not valid JSON.")
        if isinstance(doc, dict) and doc.get("type") and doc["type"] != sd["Type"] and not (sd["Type"].startswith("SECURITY_GROUPS") and str(doc["type"]).startswith("SECURITY_GROUPS")):
            raise _Err("InvalidInputException", f"ManagedServiceData.type {doc['type']!r} does not match SecurityServicePolicyData.Type {sd['Type']!r}.")
    elif sd["Type"] in ("WAFV2", "WAF", "SECURITY_GROUPS_COMMON", "SECURITY_GROUPS_CONTENT_AUDIT", "SECURITY_GROUPS_USAGE_AUDIT", "NETWORK_FIREWALL", "DNS_FIREWALL"):
        raise _Err("InvalidInputException", f"ManagedServiceData is required for a {sd['Type']} policy.")
    if pol["ResourceType"] == "ResourceTypeList" and not pol.get("ResourceTypeList"):
        raise _Err("InvalidInputException", "ResourceTypeList must be set when ResourceType is ResourceTypeList.")
    for m in ("IncludeMap", "ExcludeMap"):
        for k, v in (pol.get(m) or {}).items():
            if k not in ("ACCOUNT", "ORG_UNIT") or not isinstance(v, list):
                raise _Err("InvalidInputException", f"{m} keys must be ACCOUNT or ORG_UNIT with list values.")
    if pol.get("IncludeMap") and pol.get("ExcludeMap"):
        raise _Err("InvalidInputException", "IncludeMap and ExcludeMap cannot both be set.")
    if pol.get("ResourceTags") and len(pol["ResourceTags"]) > 8:
        raise _Err("InvalidInputException", "At most 8 resource tags.")


def _arn(st, kind, ident):
    return f"arn:aws:fms:{_REGION}:{st['admin']['AdminAccount']}:{kind}/{ident}"


def _put_policy(st, ctx, p):
    _need(p, "Policy")
    _need_admin(st)
    pol = dict(p["Policy"])
    _policy_check(pol)
    pid = pol.get("PolicyId")
    if pid:
        cur = st["policies"].get(pid)
        if not cur:
            raise _Err("ResourceNotFoundException", f"Policy {pid} does not exist.")
        if pol.get("PolicyUpdateToken") != cur["Policy"]["PolicyUpdateToken"]:
            raise _Err("InvalidInputException", "PolicyUpdateToken does not match the current policy version (re-read the policy).")
    else:
        if len(st["policies"]) >= 100:
            raise _Err("LimitExceededException", "At most 100 policies per administrator account.")
        pid = str(uuid.uuid4())
        pol["PolicyId"] = pid
    pol["PolicyUpdateToken"] = f"{int(time.time() * 1000)}-{uuid.uuid4().hex[:8]}"
    pol.setdefault("DeleteUnusedFMManagedResources", False)
    pol.setdefault("PolicyStatus", "ACTIVE")
    rec = {"Policy": pol, "arn": _arn(st, "policy", pid), "updated": time.time()}
    st["policies"][pid] = rec
    if p.get("TagList"):
        st["tags"][rec["arn"]] = {t["Key"]: t.get("Value", "") for t in p["TagList"]}
    return {"Policy": pol, "PolicyArn": rec["arn"]}


def _pol(st, pid):
    _need_admin(st)
    rec = st["policies"].get(pid)
    if not rec:
        raise _Err("ResourceNotFoundException", f"Policy {pid} does not exist.")
    return rec


def _get_policy(st, ctx, p):
    _need(p, "PolicyId")
    rec = _pol(st, p["PolicyId"])
    return {"Policy": rec["Policy"], "PolicyArn": rec["arn"]}


def _delete_policy(st, ctx, p):
    _need(p, "PolicyId")
    rec = _pol(st, p["PolicyId"])
    del st["policies"][p["PolicyId"]]
    st["tags"].pop(rec["arn"], None)
    return {}


def _list_policies(st, ctx, p):
    _need_admin(st)
    return _paged([{"PolicyArn": r["arn"], "PolicyId": r["Policy"]["PolicyId"], "PolicyName": r["Policy"]["PolicyName"], "ResourceType": r["Policy"]["ResourceType"],
                    "SecurityServiceType": r["Policy"]["SecurityServicePolicyData"]["Type"], "RemediationEnabled": r["Policy"]["RemediationEnabled"],
                    "DeleteUnusedFMManagedResources": r["Policy"]["DeleteUnusedFMManagedResources"], "PolicyStatus": r["Policy"]["PolicyStatus"]}
                   for r in st["policies"].values()], p, "PolicyList")


# ── Compliance ────────────────────────────────────────────────────────────────────────────────
def _in_scope(pol, accts):
    inc, exc = pol.get("IncludeMap") or {}, pol.get("ExcludeMap") or {}
    out = []
    for a in accts:
        hit = a["id"] in (inc.get("ACCOUNT") or []) or a.get("parent") in (inc.get("ORG_UNIT") or [])
        miss = a["id"] in (exc.get("ACCOUNT") or []) or a.get("parent") in (exc.get("ORG_UNIT") or [])
        if (inc and not hit) or (exc and miss):
            continue
        out.append(a)
    return out


def _types_of(pol):
    return list(pol.get("ResourceTypeList") or []) if pol["ResourceType"] == "ResourceTypeList" else [pol["ResourceType"]]


def _violators(ctx, rec, acct):
    pol = rec["Policy"]
    if pol["RemediationEnabled"] or not acct.get("mgmt"):
        return []
    fn = ctx.get("resources_fn")
    out = []
    for t in _types_of(pol):
        for rid in (fn(t) if fn else []) or []:
            out.append({"ResourceId": rid, "ViolationReason": _REASON[pol["SecurityServicePolicyData"]["Type"]], "ResourceType": t, "Metadata": {}})
    return out


def _list_compliance(st, ctx, p):
    _need(p, "PolicyId")
    rec = _pol(st, p["PolicyId"])
    out = []
    for a in _in_scope(rec["Policy"], _org_accounts(ctx)):
        v = _violators(ctx, rec, a)
        out.append({"PolicyOwner": st["admin"]["AdminAccount"], "PolicyId": p["PolicyId"], "PolicyName": rec["Policy"]["PolicyName"], "MemberAccount": a["id"],
                    "EvaluationResults": [{"ComplianceStatus": "NON_COMPLIANT" if v else "COMPLIANT", "ViolatorCount": len(v), "EvaluationLimitExceeded": False}],
                    "LastUpdated": _ts(), "IssueInfoMap": {}})
    return _paged(out, p, "PolicyComplianceStatusList")


def _get_detail(st, ctx, p):
    _need(p, "PolicyId", "MemberAccount")
    rec = _pol(st, p["PolicyId"])
    scope = {a["id"]: a for a in _in_scope(rec["Policy"], _org_accounts(ctx))}
    if p["MemberAccount"] not in scope:
        raise _Err("ResourceNotFoundException", f"Account {p['MemberAccount']} is not in the scope of policy {p['PolicyId']}.")
    return {"PolicyComplianceDetail": {"PolicyOwner": st["admin"]["AdminAccount"], "PolicyId": p["PolicyId"], "MemberAccount": p["MemberAccount"],
                                       "Violators": _violators(ctx, rec, scope[p["MemberAccount"]]), "EvaluationLimitExceeded": False, "ExpiredAt": _ts(time.time() + 3600), "IssueInfoMap": {}}}


def _get_violation(st, ctx, p):
    _need(p, "PolicyId", "MemberAccount", "ResourceId", "ResourceType")
    rec = _pol(st, p["PolicyId"])
    scope = {a["id"]: a for a in _in_scope(rec["Policy"], _org_accounts(ctx))}
    if p["MemberAccount"] not in scope:
        raise _Err("ResourceNotFoundException", f"Account {p['MemberAccount']} is not in the scope of policy {p['PolicyId']}.")
    v = [x for x in _violators(ctx, rec, scope[p["MemberAccount"]]) if x["ResourceId"] == p["ResourceId"] and x["ResourceType"] == p["ResourceType"]]
    if not v:
        raise _Err("ResourceNotFoundException", f"{p['ResourceId']} is not a violator of policy {p['PolicyId']}.")
    return {"ViolationDetail": {"PolicyId": p["PolicyId"], "MemberAccount": p["MemberAccount"], "ResourceId": p["ResourceId"], "ResourceType": p["ResourceType"],
                                "ResourceViolations": [{"AwsVPCSecurityGroupViolation": {"ViolationTarget": p["ResourceId"], "ViolationTargetDescription": v[0]["ViolationReason"]}}
                                                       if p["ResourceType"].endswith("SecurityGroup") else {"PossibleRemediationActions": {"Description": v[0]["ViolationReason"], "Actions": []}}],
                                "ResourceTags": [], "ResourceDescription": f"{p['ResourceType']} {p['ResourceId']}"}}


def _protection_status(st, ctx, p):
    _need(p, "PolicyId")
    rec = _pol(st, p["PolicyId"])
    return {"AdminAccountId": st["admin"]["AdminAccount"], "ServiceType": rec["Policy"]["SecurityServicePolicyData"]["Type"] if rec["Policy"]["SecurityServicePolicyData"]["Type"] in ("WAF", "WAFV2", "SHIELD_ADVANCED", "DNS_FIREWALL", "NETWORK_FIREWALL") else "WAF",
            "Data": json.dumps({"note": "Firewall Manager deploys nothing in the simulator; there is no protection data."})}


def _discovered(st, ctx, p):
    _need(p, "MemberAccountIds", "ResourceType")
    fn = ctx.get("resources_fn")
    accts = {a["id"]: a for a in _org_accounts(ctx)}
    items = []
    for m in p["MemberAccountIds"]:
        _acct(m)
        if m not in accts:
            raise _Err("InvalidInputException", f"Account {m} is not a member of the organization.")
        if accts[m].get("mgmt") and fn:
            for rid in fn(p["ResourceType"]) or []:
                items.append({"URI": _ARN_URI.get(p["ResourceType"], "arn:aws:::{i}").format(r=_REGION, a=m, i=rid), "AccountId": m, "Type": p["ResourceType"], "Name": rid})
    return _paged(items, p, "Items")


# ── Lists, resource sets, channel, tags, third party ─────────────────────────────────────────
def _put_list(kind, key, items_key):
    def fn(st, ctx, p):
        _need(p, key)
        _need_admin(st)
        d = dict(p[key])
        for n in ("ListName", items_key):
            if not d.get(n):
                raise _Err("InvalidInputException", f"{key}.{n} is required.")
        if kind == "apps":
            for a in d["AppsList"]:
                if not a.get("AppName") or a.get("Protocol") not in ("TCP", "UDP", "ICMP", "tcp", "udp", "icmp") or not isinstance(a.get("Port"), int) or not 0 <= a["Port"] <= 65535:
                    raise _Err("InvalidInputException", "Each app needs AppName, a Protocol and a Port between 0 and 65535.")
        lid = d.get("ListId")
        cur = st[kind].get(lid) if lid else None
        if lid and not cur:
            raise _Err("ResourceNotFoundException", f"List {lid} does not exist.")
        if cur and d.get("ListUpdateToken") != cur["data"]["ListUpdateToken"]:
            raise _Err("InvalidInputException", "ListUpdateToken does not match the current version.")
        now = _ts()
        if not cur:
            lid = str(uuid.uuid4())
            d["ListId"], d["CreateTime"] = lid, now
        else:
            d["CreateTime"] = cur["data"]["CreateTime"]
            d["PreviousAppsList" if kind == "apps" else "PreviousProtocolsList"] = {"1": cur["data"][items_key]}
        d["LastUpdateTime"] = now
        d["ListUpdateToken"] = f"{int(time.time() * 1000)}-{uuid.uuid4().hex[:6]}"
        arn = _arn(st, "applications-list" if kind == "apps" else "protocols-list", lid)
        st[kind][lid] = {"data": d, "arn": arn}
        if p.get("TagList"):
            st["tags"][arn] = {t["Key"]: t.get("Value", "") for t in p["TagList"]}
        return {key: d, ("AppsListArn" if kind == "apps" else "ProtocolsListArn"): arn}
    return fn


def _get_list(kind, key):
    def fn(st, ctx, p):
        _need(p, "ListId")
        _need_admin(st)
        r = st[kind].get(p["ListId"])
        if not r:
            raise _Err("ResourceNotFoundException", f"List {p['ListId']} does not exist.")
        return {key: r["data"], ("AppsListArn" if kind == "apps" else "ProtocolsListArn"): r["arn"]}
    return fn


def _del_list(kind):
    def fn(st, ctx, p):
        _need(p, "ListId")
        _need_admin(st)
        r = st[kind].pop(p["ListId"], None)
        if not r:
            raise _Err("ResourceNotFoundException", f"List {p['ListId']} does not exist.")
        st["tags"].pop(r["arn"], None)
        return {}
    return fn


def _list_lists(kind, out_key, items_key):
    def fn(st, ctx, p):
        _need(p, "MaxResults")
        _need_admin(st)
        return _paged([{"ListArn": r["arn"], "ListId": r["data"]["ListId"], "ListName": r["data"]["ListName"], items_key: r["data"][items_key]} for r in st[kind].values()], p, out_key)
    return fn


def _put_rset(st, ctx, p):
    _need(p, "ResourceSet")
    _need_admin(st)
    d = dict(p["ResourceSet"])
    if not d.get("Name") or not d.get("ResourceTypeList"):
        raise _Err("InvalidInputException", "ResourceSet.Name and ResourceTypeList are required.")
    rid = d.get("Id")
    cur = st["rsets"].get(rid) if rid else None
    if rid and not cur:
        raise _Err("ResourceNotFoundException", f"Resource set {rid} does not exist.")
    if cur and d.get("UpdateToken") != cur["data"]["UpdateToken"]:
        raise _Err("InvalidInputException", "UpdateToken does not match the current version.")
    if not cur:
        rid = str(uuid.uuid4())
        d["Id"] = rid
    d["LastUpdateTime"], d["ResourceSetStatus"] = _ts(), "ACTIVE"
    d["UpdateToken"] = f"{int(time.time() * 1000)}-{uuid.uuid4().hex[:6]}"
    arn = _arn(st, "resource-set", rid)
    st["rsets"][rid] = {"data": d, "arn": arn, "items": cur["items"] if cur else []}
    return {"ResourceSet": d, "ResourceSetArn": arn}


def _rs(st, ident):
    _need_admin(st)
    r = st["rsets"].get(ident)
    if not r:
        raise _Err("ResourceNotFoundException", f"Resource set {ident} does not exist.")
    return r


def _items_op(add):
    def fn(st, ctx, p):
        _need(p, "ResourceSetIdentifier", "Items")
        r = _rs(st, p["ResourceSetIdentifier"])
        for it in p["Items"]:
            if not it.get("URI"):
                raise _Err("InvalidInputException", "Each item needs a URI.")
        if add:
            have = {i["URI"] for i in r["items"]}
            r["items"] += [{"URI": i["URI"], **({"AccountId": i["AccountId"]} if i.get("AccountId") else {})} for i in p["Items"] if i["URI"] not in have]
            return {"ResourceSetIdentifier": p["ResourceSetIdentifier"], "FailedItems": []}
        gone = {i["URI"] for i in p["Items"]}
        r["items"] = [i for i in r["items"] if i["URI"] not in gone]
        return {"ResourceSetIdentifier": p["ResourceSetIdentifier"], "FailedItems": []}
    return fn


def _put_channel(st, ctx, p):
    _need(p, "SnsTopicArn", "SnsRoleName")
    _need_admin(st)
    if not re.fullmatch(r"arn:aws:sns:[a-z0-9-]+:\d{12}:[\w-]{1,256}", p["SnsTopicArn"]):
        raise _Err("InvalidInputException", "SnsTopicArn must be an SNS topic ARN.")
    st["channel"] = {"SnsTopicArn": p["SnsTopicArn"], "SnsRoleName": p["SnsRoleName"]}
    return {}


def _get_channel(st, ctx, p):
    _need_admin(st)
    if not st["channel"]:
        raise _Err("ResourceNotFoundException", "No notification channel is set.")
    return dict(st["channel"])


def _del_channel(st, ctx, p):
    _need_admin(st)
    if not st["channel"]:
        raise _Err("ResourceNotFoundException", "No notification channel is set.")
    st["channel"] = None
    return {}


def _tag_arn(st, arn):
    known = {r["arn"] for r in st["policies"].values()} | {r["arn"] for r in st["apps"].values()} | {r["arn"] for r in st["protocols"].values()} | {r["arn"] for r in st["rsets"].values()}
    if arn not in known:
        raise _Err("ResourceNotFoundException", f"Resource {arn} does not exist.")
    return st["tags"].setdefault(arn, {})


def _tag(st, ctx, p):
    _need(p, "ResourceArn", "TagList")
    t = _tag_arn(st, p["ResourceArn"])
    t.update({x["Key"]: x.get("Value", "") for x in p["TagList"]})
    return {}


def _untag(st, ctx, p):
    _need(p, "ResourceArn", "TagKeys")
    t = _tag_arn(st, p["ResourceArn"])
    for k in p["TagKeys"]:
        t.pop(k, None)
    return {}


def _list_tags(st, ctx, p):
    _need(p, "ResourceArn")
    return {"TagList": [{"Key": k, "Value": v} for k, v in _tag_arn(st, p["ResourceArn"]).items()]}


def _tpf_assoc(st, ctx, p):
    _need(p, "ThirdPartyFirewall")
    _need_admin(st)
    if p["ThirdPartyFirewall"] not in ("PALO_ALTO_NETWORKS_CLOUD_NGFW", "FORTIGATE_CLOUD_NATIVE_FIREWALL"):
        raise _Err("InvalidInputException", "Unknown ThirdPartyFirewall.")
    st["tpf"][p["ThirdPartyFirewall"]] = "ONBOARD_COMPLETE"
    return {"ThirdPartyFirewallStatus": "ONBOARD_COMPLETE"}


def _tpf_disassoc(st, ctx, p):
    _need(p, "ThirdPartyFirewall")
    _need_admin(st)
    st["tpf"][p["ThirdPartyFirewall"]] = "OFFBOARD_COMPLETE"
    return {"ThirdPartyFirewallStatus": "OFFBOARD_COMPLETE"}


def _tpf_status(st, ctx, p):
    _need(p, "ThirdPartyFirewall")
    _need_admin(st)
    return {"ThirdPartyFirewallStatus": st["tpf"].get(p["ThirdPartyFirewall"], "NOT_EXIST"), "MarketplaceOnboardingStatus": "NO_ASSOCIATED_ADMIN_ACCOUNT" if not st["admin"] else "COMPLETE"}


_OPS = {
    "AssociateAdminAccount": _associate_admin, "PutAdminAccount": _put_admin, "DisassociateAdminAccount": _disassociate_admin, "GetAdminAccount": _get_admin,
    "GetAdminScope": _get_admin_scope, "ListAdminAccountsForOrganization": _list_admins, "ListAdminsManagingAccount": _list_admins, "ListMemberAccounts": _list_members,
    "PutPolicy": _put_policy, "GetPolicy": _get_policy, "DeletePolicy": _delete_policy, "ListPolicies": _list_policies,
    "ListComplianceStatus": _list_compliance, "GetComplianceDetail": _get_detail, "GetViolationDetails": _get_violation, "GetProtectionStatus": _protection_status,
    "ListDiscoveredResources": _discovered,
    "PutAppsList": _put_list("apps", "AppsList", "AppsList"), "GetAppsList": _get_list("apps", "AppsList"), "DeleteAppsList": _del_list("apps"),
    "ListAppsLists": _list_lists("apps", "AppsLists", "AppsList"),
    "PutProtocolsList": _put_list("protocols", "ProtocolsList", "ProtocolsList"), "GetProtocolsList": _get_list("protocols", "ProtocolsList"),
    "DeleteProtocolsList": _del_list("protocols"), "ListProtocolsLists": _list_lists("protocols", "ProtocolsLists", "ProtocolsList"),
    "PutResourceSet": _put_rset,
    "GetResourceSet": lambda st, ctx, p: {"ResourceSet": _rs(st, p.get("Identifier"))["data"], "ResourceSetArn": _rs(st, p.get("Identifier"))["arn"]},
    "DeleteResourceSet": lambda st, ctx, p: (_rs(st, p.get("Identifier")), st["rsets"].pop(p["Identifier"]), {})[2],
    "ListResourceSets": lambda st, ctx, p: (_need_admin(st), _paged([{"Id": r["data"]["Id"], "Name": r["data"]["Name"], "Description": r["data"].get("Description", ""), "LastUpdateTime": r["data"]["LastUpdateTime"],
                                                                      "ResourceSetStatus": r["data"]["ResourceSetStatus"]} for r in st["rsets"].values()], p, "ResourceSets"))[1],
    "ListResourceSetResources": lambda st, ctx, p: _paged(list(_rs(st, p.get("Identifier"))["items"]), p, "Items"),
    "BatchAssociateResource": _items_op(True), "BatchDisassociateResource": _items_op(False),
    "PutNotificationChannel": _put_channel, "GetNotificationChannel": _get_channel, "DeleteNotificationChannel": _del_channel,
    "TagResource": _tag, "UntagResource": _untag, "ListTagsForResource": _list_tags,
    "AssociateThirdPartyFirewall": _tpf_assoc, "DisassociateThirdPartyFirewall": _tpf_disassoc, "GetThirdPartyFirewallAssociationStatus": _tpf_status,
    "ListThirdPartyFirewallFirewallPolicies": lambda st, ctx, p: (_need(p, "ThirdPartyFirewall", "MaxResults"), {"ThirdPartyFirewallFirewallPolicies": []})[1],
}
_MUTATING = {n for n in _OPS if n.startswith(("Put", "Delete", "Associate", "Disassociate", "Batch", "Tag", "Untag"))}


def handle(store, method: str, path: str, headers: dict, body: bytes, accounts_fn=None, resources_fn=None) -> dict:
    """Serve one FMS call arriving as JSON 1.1 (X-Amz-Target) or rpc-v2-cbor -> router response dict."""
    lh = {str(k).lower(): v for k, v in (headers or {}).items()}
    m = re.fullmatch(rf"/service/{PREFIX}/operation/([A-Za-z]+)", (path or "").split("?", 1)[0])
    cbor = bool(m) or lh.get("smithy-protocol") == "rpc-v2-cbor"
    op = m.group(1) if m else ((path or "").rsplit("/", 1)[-1] if cbor else (lh.get("x-amz-target", "").rsplit(".", 1)[-1]))

    def reply(status, payload, err=None):
        if cbor:
            if _cw is None:
                return {"status": 501, "headers": {"content-type": "application/json"}, "body": b'{"message":"CBOR codec unavailable"}'}
            h = {"content-type": "application/cbor", "smithy-protocol": "rpc-v2-cbor"}
            if err:
                payload = {"__type": f"com.amazonaws.fms#{err}", **payload}
            return {"status": status, "headers": h, "body": _cw.cbor_encode(payload)}
        h = {"content-type": "application/x-amz-json-1.1", "x-amzn-requestid": "vyomi-fms"}
        if err:
            h["x-amzn-errortype"] = err
            payload = {"__type": err, **payload}
        return {"status": status, "headers": h, "body": json.dumps(payload, default=float).encode()}

    try:
        if cbor:
            if _cw is None:
                return reply(501, {})
            p = _cw.cbor_decode(body) if body else {}
        else:
            p = json.loads(body) if body else {}
        if not isinstance(p, dict):
            raise ValueError
    except Exception:  # noqa: BLE001
        return reply(400, {"Message": "Could not parse the request body."}, "InvalidInputException")
    fn = _OPS.get(op)
    if fn is None:
        return reply(400, {"Message": f"Unknown operation {op!r}."}, "InvalidOperationException")
    try:
        out = fn(_st(store), {"accounts_fn": accounts_fn, "resources_fn": resources_fn}, p)
    except _Err as e:
        return reply(e.status, {"Message": e.msg}, e.code)
    if op in _MUTATING:
        try:
            store.persist()
        except Exception:  # noqa: BLE001
            pass
    return reply(200, out)
