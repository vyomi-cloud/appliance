# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""Microsoft Graph / Entra ID extensions on top of core/azure_graph_core.GraphStore (pure Python, Nano + offline).

Real engines, not records:
  * Licenses            subscribedSkus with prepaid units; users/{id}/assignLicense consumes them (usageLocation required,
                        no free units -> 400), consumedUnits is COMPUTED from the users' assignedLicenses; licenseDetails.
  * Conditional Access  identity/conditionalAccess/policies + namedLocations (CIDR + country) + authentication strengths + a rule engine
                        (`evaluate`, the "What If" tool) that every token grant ENFORCES (password, authorization code, device code,
                        refresh, client credentials for workload-identity policies): block -> AADSTS53003; grant controls (MFA, compliant /
                        domain-joined device, approved app, app protection, password change, terms of use, authentication strength) are
                        satisfied only by caller-supplied `vyomi_*` signals; sign-in risk / user risk are caller-supplied levels; session
                        controls (sign-in frequency -> refresh-token age check AADSTS70043, persistent browser) are returned and enforced;
                        report-only policies are evaluated and logged but never enforced; each sign-in log row carries
                        appliedConditionalAccessPolicies and the real conditionalAccessStatus.
  * Custom security attributes   attributeSets + definitions (type, collection, predefined values); user assignments
                        are validated against the definitions.
  * BitLocker keys      informationProtection/bitlocker/recoveryKeys escrow store: keys are generated in the real BitLocker
                        recovery-password format (8 groups of 6 digits, each divisible by 11); every key READ is audited.
                        There is NO disk encryption behind it -- the key is escrowed, it unlocks nothing.
  * Administrative units  members (users/groups/devices) add/list/remove.
  * Per-user MFA        users/{id}/authentication/requirements perUserMfaState, enforced by the ROPC grant.
  * $batch              the Graph JSON batch endpoint (what the portal's bulk create/delete/invite uses).
Handlers return (status, obj|None); core/azure_graph_core wraps them in its Response.
"""
from __future__ import annotations

import ipaddress
import random
import uuid

SKUS = [
    {"skuId": "078d2b04-f1bd-4111-bbd4-b4b1b354cef4", "skuPartNumber": "AAD_PREMIUM", "prepaid": 100,
     "servicePlans": ["AAD_PREMIUM", "MFA_PREMIUM", "ADALLOM_S_DISCOVERY"]},
    {"skuId": "84a661c4-e949-4bd2-a560-ed7766fcaf2b", "skuPartNumber": "AAD_PREMIUM_P2", "prepaid": 25,
     "servicePlans": ["AAD_PREMIUM", "AAD_PREMIUM_P2", "MFA_PREMIUM"]},
    {"skuId": "6fd2c87f-b296-42f0-b197-1e91e994b900", "skuPartNumber": "ENTERPRISEPACK", "prepaid": 50,
     "servicePlans": ["EXCHANGE_S_ENTERPRISE", "SHAREPOINTENTERPRISE", "TEAMS1"]},
]
CA_STATES = ("enabled", "disabled", "enabledForReportingButNotEnforced")
GRANTS = ("block", "mfa", "compliantDevice", "domainJoinedDevice", "approvedApplication", "compliantApplication", "passwordChange")


def _guid():
    return str(uuid.uuid4())


def _now():
    import datetime
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _err(status, code, msg):
    return status, {"error": {"code": code, "message": msg}}


def _bucket(store, name, default):
    if not hasattr(store, name):
        setattr(store, name, default)
    return getattr(store, name)


# ── licenses ────────────────────────────────────────────────────────────────
def _consumed(store, sku_id):
    return sum(1 for u in store.users.values() for l in u.get("assignedLicenses") or [] if l.get("skuId") == sku_id)


def sku_view(store, s):
    n = _consumed(store, s["skuId"])
    return {"id": f"{store.organization['id']}_{s['skuId']}", "skuId": s["skuId"], "skuPartNumber": s["skuPartNumber"],
            "appliesTo": "User", "capabilityStatus": "Enabled", "consumedUnits": n,
            "prepaidUnits": {"enabled": s["prepaid"], "suspended": 0, "warning": 0},
            "servicePlans": [{"servicePlanName": p, "provisioningStatus": "Success", "appliesTo": "User"} for p in s["servicePlans"]]}


def assign_license(store, uid, body):
    u = store.users.get(uid)
    if not u:
        return _err(404, "Request_ResourceNotFound", f"Resource '{uid}' does not exist.")
    adds = [a.get("skuId") for a in body.get("addLicenses") or []]
    rems = list(body.get("removeLicenses") or [])
    known = {s["skuId"]: s for s in SKUS}
    for sid in adds + rems:
        if sid not in known:
            return _err(400, "Request_BadRequest", f"License {sid} does not correspond to a valid company SKU.")
    have = {l["skuId"] for l in u.get("assignedLicenses") or []}
    new_adds = [s for s in adds if s not in have]
    if new_adds and not u.get("usageLocation"):
        return _err(400, "Request_BadRequest", "License assignment failed because the user's usageLocation is not set. A usage location is required.")
    for sid in new_adds:
        if _consumed(store, sid) >= known[sid]["prepaid"]:
            return _err(400, "Request_BadRequest", f"License assignment failed because there are no available licenses for SKU {known[sid]['skuPartNumber']}.")
    cur = [l for l in u.get("assignedLicenses") or [] if l["skuId"] not in rems]
    for sid in new_adds:
        cur.append({"skuId": sid, "disabledPlans": []})
    u["assignedLicenses"] = cur
    store.audit("Change user license", "UserManagement", u["displayName"])
    return 200, {k: v for k, v in u.items() if not k.startswith("_")}


def license_details(store, uid):
    u = store.users.get(uid)
    if not u:
        return _err(404, "Request_ResourceNotFound", f"Resource '{uid}' does not exist.")
    by = {s["skuId"]: s for s in SKUS}
    return 200, {"value": [{"id": _guid(), "skuId": l["skuId"], "skuPartNumber": by[l["skuId"]]["skuPartNumber"],
                            "servicePlans": [{"servicePlanName": p, "provisioningStatus": "Success"} for p in by[l["skuId"]]["servicePlans"]]}
                           for l in u.get("assignedLicenses") or [] if l["skuId"] in by]}


# ── conditional access ─────────────────────────────────────────────────────
CA_CLIENT_TYPES = ("all", "browser", "mobileAppsAndDesktopClients", "exchangeActiveSync", "other")
CA_RISK = ("low", "medium", "high", "none", "hidden", "unknownFutureValue")
# Authentication strength: the sign-in method combinations Entra knows (a labelled subset); built-in strengths use fixed ids.
AUTH_COMBOS = ("password", "voice", "hardwareOath", "softwareOath", "sms", "fido2", "windowsHelloForBusiness", "microsoftAuthenticatorPush", "deviceBasedPush",
               "temporaryAccessPassOneTime", "temporaryAccessPassMultiUse", "email", "x509CertificateSingleFactor", "x509CertificateMultiFactor",
               "federatedSingleFactor", "federatedMultiFactor",
               "password,microsoftAuthenticatorPush", "password,softwareOath", "password,hardwareOath", "password,sms", "password,voice",
               "federatedSingleFactor,microsoftAuthenticatorPush", "federatedSingleFactor,softwareOath", "federatedSingleFactor,hardwareOath",
               "federatedSingleFactor,sms", "federatedSingleFactor,voice")
_MFA_STRENGTH = ["windowsHelloForBusiness", "fido2", "x509CertificateMultiFactor", "deviceBasedPush", "temporaryAccessPassOneTime", "temporaryAccessPassMultiUse",
                 "password,microsoftAuthenticatorPush", "password,softwareOath", "password,hardwareOath", "password,sms", "password,voice",
                 "federatedMultiFactor", "microsoftAuthenticatorPush", "federatedSingleFactor,microsoftAuthenticatorPush", "federatedSingleFactor,softwareOath",
                 "federatedSingleFactor,hardwareOath", "federatedSingleFactor,sms", "federatedSingleFactor,voice"]
BUILTIN_STRENGTHS = {
    "00000000-0000-0000-0000-000000000002": ("Multifactor authentication", "Combinations of methods that satisfy strong authentication, such as a password + SMS", _MFA_STRENGTH),
    "00000000-0000-0000-0000-000000000003": ("Passwordless MFA", "Passwordless methods that satisfy strong authentication, such as Microsoft Authenticator",
                                            ["windowsHelloForBusiness", "fido2", "x509CertificateMultiFactor", "deviceBasedPush", "microsoftAuthenticatorPush"]),
    "00000000-0000-0000-0000-000000000004": ("Phishing-resistant MFA", "Phishing-resistant, Passwordless methods for the strongest authentication, such as a FIDO2 security key",
                                            ["windowsHelloForBusiness", "fido2", "x509CertificateMultiFactor"]),
}
GRANTS = GRANTS + ("termsOfUse",)


def _policies(store):
    return _bucket(store, "ca_policies", {})


def _locations(store):
    return _bucket(store, "ca_locations", {})


def _strengths(store):
    return _bucket(store, "ca_strengths", {})


def _strength(store, sid):
    if sid in BUILTIN_STRENGTHS:
        n, d, combos = BUILTIN_STRENGTHS[sid]
        return {"id": sid, "createdDateTime": "2021-12-01T00:00:00Z", "modifiedDateTime": "2021-12-01T00:00:00Z", "displayName": n, "description": d,
                "policyType": "builtIn", "requirementsSatisfied": "mfa", "allowedCombinations": list(combos)}
    return _strengths(store).get(sid)


def _norm_combo(c):
    return ",".join(sorted(x.strip() for x in str(c).split(",") if x.strip()))


def auth_strength(store, method, rest, body):
    """/policies/authenticationStrengthPolicies: three built-in strengths + custom ones (allowedCombinations validated)."""
    custom = _strengths(store)
    if not rest:
        if method == "GET":
            return 200, {"value": [_strength(store, i) for i in BUILTIN_STRENGTHS] + list(custom.values())}
        if method == "POST":
            bad = _validate_strength(body)
            if bad:
                return _err(400, "Request_BadRequest", bad)
            if any(s["displayName"].lower() == body["displayName"].lower() for s in [_strength(store, i) for i in BUILTIN_STRENGTHS] + list(custom.values())):
                return _err(400, "Request_BadRequest", "An authentication strength with this displayName already exists.")
            sid = _guid()
            custom[sid] = {"id": sid, "createdDateTime": _now(), "modifiedDateTime": _now(), "displayName": body["displayName"], "description": body.get("description") or "",
                           "policyType": "custom", "requirementsSatisfied": "mfa" if any(c not in ("password", "voice", "sms", "email") for c in body["allowedCombinations"]) else "none",
                           "allowedCombinations": list(body["allowedCombinations"])}
            store.audit("Create authentication strength", "Policy", body["displayName"])
            return 201, custom[sid]
    else:
        sid = rest[0]
        s = _strength(store, sid)
        if s is None:
            return _err(404, "Request_ResourceNotFound", f"Resource '{sid}' does not exist.")
        if len(rest) == 2 and rest[1].lower() == "usage" and method in ("GET", "POST"):
            used = [p["id"] for p in _policies(store).values() if ((p.get("grantControls") or {}).get("authenticationStrength") or {}).get("id") == sid]
            return 200, {"inUse": used, "notInUse": [] if used else [sid]}
        if len(rest) == 1:
            if method == "GET":
                return 200, s
            if s["policyType"] == "builtIn":
                return _err(400, "Request_BadRequest", "Built-in authentication strengths cannot be changed or deleted.")
            if method == "PATCH":
                merged = {**s, **{k: v for k, v in body.items() if k in ("displayName", "description", "allowedCombinations")}}
                bad = _validate_strength(merged)
                if bad:
                    return _err(400, "Request_BadRequest", bad)
                s.update(merged, modifiedDateTime=_now())
                return 200, s
            if method == "DELETE":
                if any(((p.get("grantControls") or {}).get("authenticationStrength") or {}).get("id") == sid for p in _policies(store).values()):
                    return _err(400, "Request_BadRequest", "The authentication strength is referenced by a Conditional Access policy.")
                custom.pop(sid)
                return 204, None
    return _err(405, "Request_UnsupportedQuery", method)


def _validate_strength(b):
    if not str(b.get("displayName") or "").strip():
        return "displayName is required."
    combos = b.get("allowedCombinations")
    if not isinstance(combos, list) or not combos:
        return "allowedCombinations must be a non-empty array."
    bad = [c for c in combos if _norm_combo(c) not in {_norm_combo(x) for x in AUTH_COMBOS}]
    if bad:
        return f"Unknown authentication method combination '{bad[0]}'."
    return None


def _validate_policy(body, store=None):
    st = body.get("state", "disabled")
    if st not in CA_STATES:
        return f"state must be one of {', '.join(CA_STATES)}."
    if not body.get("displayName"):
        return "displayName is required."
    gc = body.get("grantControls") or {}
    for c in gc.get("builtInControls") or []:
        if c not in GRANTS:
            return f"Unknown grant control '{c}'."
    if "block" in (gc.get("builtInControls") or []) and (len(gc.get("builtInControls") or []) > 1 or gc.get("authenticationStrength") or gc.get("termsOfUse")):
        return "'block' cannot be combined with other grant controls."
    if gc.get("operator") not in (None, "AND", "OR"):
        return "grantControls.operator must be AND or OR."
    if gc.get("authenticationStrength"):
        if gc.get("builtInControls") and "mfa" in gc["builtInControls"]:
            return "An authentication strength cannot be combined with the 'mfa' grant control."
        if store is not None and _strength(store, (gc["authenticationStrength"] or {}).get("id")) is None:
            return f"authenticationStrength '{(gc['authenticationStrength'] or {}).get('id')}' does not exist."
    if gc.get("termsOfUse") is not None and not isinstance(gc["termsOfUse"], list):
        return "grantControls.termsOfUse must be an array of agreement ids."
    c = body.get("conditions") or {}
    for key in ("userRiskLevels", "signInRiskLevels", "servicePrincipalRiskLevels"):
        bad = [x for x in c.get(key) or [] if x not in CA_RISK]
        if bad:
            return f"conditions.{key}: '{bad[0]}' is not a valid risk level."
    bad = [x for x in c.get("clientAppTypes") or [] if x not in CA_CLIENT_TYPES]
    if bad:
        return f"conditions.clientAppTypes: '{bad[0]}' is not valid."
    sc = body.get("sessionControls") or {}
    sif = sc.get("signInFrequency")
    if sif:
        if sif.get("frequencyInterval") not in (None, "timeBased", "everyTime"):
            return "sessionControls.signInFrequency.frequencyInterval must be timeBased or everyTime."
        if sif.get("frequencyInterval") != "everyTime" and sif.get("isEnabled", True) and (sif.get("type") not in ("hours", "days") or not isinstance(sif.get("value"), int) or sif["value"] < 1):
            return "sessionControls.signInFrequency needs type hours|days and a positive integer value."
    pb = sc.get("persistentBrowser")
    if pb and pb.get("mode") not in ("always", "never"):
        return "sessionControls.persistentBrowser.mode must be always or never."
    if pb and pb.get("isEnabled", True) and not (c.get("applications") or {}).get("includeApplications") == ["All"] and not (c.get("applications") or {}).get("includeApplications"):
        return "persistentBrowser requires target applications."
    ca = c.get("clientApplications")
    if ca and (c.get("users") or {}).get("includeUsers"):
        return "A workload-identity policy (conditions.clientApplications) cannot also target users."
    if ca and (gc.get("builtInControls") or []) not in ([], ["block"]):
        return "Policies for workload identities support only the 'block' grant control."
    tm = ((c.get("authenticationFlows") or {}).get("transferMethods"))
    if tm and tm not in ("deviceCodeFlow", "authenticationTransfer", "deviceCodeFlow,authenticationTransfer", "authenticationTransfer,deviceCodeFlow"):
        return "conditions.authenticationFlows.transferMethods must be deviceCodeFlow and/or authenticationTransfer."
    return None


def ca_policy(store, method, rest, body):
    pol = _policies(store)
    if not rest:
        if method == "GET":
            return 200, {"value": list(pol.values())}
        if method == "POST":
            bad = _validate_policy(body, store)
            if bad:
                return _err(400, "Request_BadRequest", bad)
            pid = _guid()
            pol[pid] = {"id": pid, "createdDateTime": _now(), "modifiedDateTime": None, "state": "disabled", "conditions": {},
                        "grantControls": None, "sessionControls": None, **{k: v for k, v in body.items() if k != "id"}}
            store.audit("Add conditional access policy", "Policy", body["displayName"])
            return 201, pol[pid]
    elif len(rest) == 1:
        p = pol.get(rest[0])
        if p is None:
            return _err(404, "Request_ResourceNotFound", f"Resource '{rest[0]}' does not exist.")
        if method == "GET":
            return 200, p
        if method == "PATCH":
            merged = {**p, **{k: v for k, v in body.items() if k != "id"}}
            bad = _validate_policy(merged, store)
            if bad:
                return _err(400, "Request_BadRequest", bad)
            p.update(merged, modifiedDateTime=_now())
            store.audit("Update conditional access policy", "Policy", p["displayName"])
            return 204, None
        if method == "DELETE":
            pol.pop(rest[0])
            store.audit("Delete conditional access policy", "Policy", p["displayName"])
            return 204, None
    return _err(405, "Request_UnsupportedQuery", method)


def _validate_location(body, merged_kind=None):
    kind = body.get("@odata.type", merged_kind or "#microsoft.graph.ipNamedLocation")
    if kind.endswith("ipNamedLocation"):
        for r in body.get("ipRanges") or []:
            try:
                ipaddress.ip_network(r.get("cidrAddress", ""), strict=False)
            except ValueError:
                return f"'{r.get('cidrAddress')}' is not a valid CIDR range."
    elif kind.endswith("countryNamedLocation"):
        cs = body.get("countriesAndRegions")
        if not isinstance(cs, list) or not cs or any(not (isinstance(c, str) and len(c) == 2 and c.isalpha() and c.isupper()) for c in cs):
            return "countriesAndRegions must be a non-empty array of ISO 3166 two-letter codes (upper case)."
    else:
        return f"Unsupported named location type '{kind}'."
    return None


def named_location(store, method, rest, body):
    locs = _locations(store)
    if not rest:
        if method == "GET":
            return 200, {"value": list(locs.values())}
        if method == "POST":
            if not body.get("displayName"):
                return _err(400, "Request_BadRequest", "displayName is required.")
            bad = _validate_location(body)
            if bad:
                return _err(400, "Request_BadRequest", bad)
            kind = body.get("@odata.type", "#microsoft.graph.ipNamedLocation")
            lid = _guid()
            locs[lid] = {"id": lid, "@odata.type": kind, "createdDateTime": _now(), "modifiedDateTime": _now(), **{k: v for k, v in body.items() if k != "id"}}
            return 201, locs[lid]
    elif len(rest) == 1:
        if rest[0] not in locs:
            return _err(404, "Request_ResourceNotFound", f"Resource '{rest[0]}' does not exist.")
        if method == "GET":
            return 200, locs[rest[0]]
        if method == "PATCH":
            merged = {**locs[rest[0]], **{k: v for k, v in body.items() if k != "id"}}
            bad = _validate_location(merged)
            if bad:
                return _err(400, "Request_BadRequest", bad)
            locs[rest[0]].update(merged, modifiedDateTime=_now())
            return 204, None
        if method == "DELETE":
            used = [p["displayName"] for p in _policies(store).values()
                    if rest[0] in ((p.get("conditions") or {}).get("locations") or {}).get("includeLocations", [])
                    + ((p.get("conditions") or {}).get("locations") or {}).get("excludeLocations", [])]
            if used:
                return _err(400, "Request_BadRequest", f"The named location is referenced by policy '{used[0]}'.")
            locs.pop(rest[0])
            return 204, None
    return _err(405, "Request_UnsupportedQuery", method)


def _in_location(store, ip, loc_id, country=None):
    if loc_id == "All":
        return True
    if loc_id == "AllTrusted":
        return any(_in_location(store, ip, i, country) for i, l in _locations(store).items() if l.get("isTrusted"))
    loc = _locations(store).get(loc_id)
    if not loc:
        return False
    if str(loc.get("@odata.type", "")).endswith("countryNamedLocation"):
        if not country:
            return bool(loc.get("includeUnknownCountriesAndRegions"))
        return str(country).upper() in [c.upper() for c in loc.get("countriesAndRegions") or []]
    if not ip:
        return False
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(addr in ipaddress.ip_network(r["cidrAddress"], strict=False) for r in loc.get("ipRanges") or [])


def _user_in(store, user, sel, which):
    inc, exc = sel.get("include" + which) or [], sel.get("exclude" + which) or []
    return inc, exc


def _match_workload(store, pol, ctx):
    c = pol.get("conditions") or {}
    ca = c.get("clientApplications") or {}
    inc, exc = ca.get("includeServicePrincipals") or [], ca.get("excludeServicePrincipals") or []
    sp = ctx.get("spId")
    if not ("ServicePrincipalsInMyTenant" in inc or sp in inc):
        return False, ["service principal is not in the policy's included service principals"]
    if sp in exc:
        return False, ["service principal is excluded by the policy"]
    loc = c.get("locations") or {}
    if loc.get("includeLocations"):
        if not any(_in_location(store, ctx.get("ip"), l, ctx.get("country")) for l in loc["includeLocations"]):
            return False, [f"IP {ctx.get('ip')} is not in an included location"]
        if any(_in_location(store, ctx.get("ip"), l, ctx.get("country")) for l in loc.get("excludeLocations") or []):
            return False, [f"IP {ctx.get('ip')} is in an excluded location"]
    return True, ["service principal matched"]


def _match_policy(store, pol, ctx):
    """-> (applies: bool, reasons: [str]).  Each condition explains why it did/did not match."""
    c = pol.get("conditions") or {}
    if c.get("clientApplications"):                     # workload-identity policy: only client_credentials flows
        return _match_workload(store, pol, ctx) if ctx.get("workload") else (False, ["policy targets workload identities"])
    if ctx.get("workload"):
        return False, ["user policies do not apply to service principals"]
    why = []
    users = c.get("users") or {}
    uid = ctx["user"]["id"] if ctx.get("user") else None
    groups = {gid for gid, m in store.group_members.items() if uid in m}
    is_guest = bool(ctx.get("user")) and ctx["user"].get("userType") == "Guest"
    inc_u, exc_u = users.get("includeUsers") or [], users.get("excludeUsers") or []
    inc_g, exc_g = users.get("includeGroups") or [], users.get("excludeGroups") or []
    included = ("All" in inc_u or uid in inc_u or (is_guest and "GuestsOrExternalUsers" in inc_u) or bool(groups & set(inc_g)))
    if not (inc_u or inc_g):
        included = False
    excluded = (uid in exc_u or bool(groups & set(exc_g)) or (is_guest and "GuestsOrExternalUsers" in exc_u))
    if not included:
        return False, ["user is not in the policy's included users/groups"]
    if excluded:
        return False, ["user is excluded by the policy"]
    why.append("user matched")
    apps = c.get("applications") or {}
    inc_a, exc_a = apps.get("includeApplications") or [], apps.get("excludeApplications") or []
    if inc_a and not ("All" in inc_a or ctx.get("appId") in inc_a):
        return False, ["target application not included"]
    if ctx.get("appId") in exc_a:
        return False, ["target application is excluded"]
    why.append("application matched")
    loc = c.get("locations") or {}
    if loc.get("includeLocations"):
        if not any(_in_location(store, ctx.get("ip"), l, ctx.get("country")) for l in loc["includeLocations"]):
            return False, [f"IP {ctx.get('ip')} is not in an included location"]
        if any(_in_location(store, ctx.get("ip"), l, ctx.get("country")) for l in loc.get("excludeLocations") or []):
            return False, [f"IP {ctx.get('ip')} is in an excluded location"]
        why.append("location matched")
    plat = c.get("platforms") or {}
    if plat.get("includePlatforms"):
        p = ctx.get("platform") or "unknown"
        if not ("all" in plat["includePlatforms"] or p in plat["includePlatforms"]) or p in (plat.get("excludePlatforms") or []):
            return False, [f"platform '{p}' not targeted"]
        why.append("platform matched")
    for key, cx in (("userRiskLevels", "userRisk"), ("signInRiskLevels", "signInRisk")):
        if c.get(key) and (ctx.get(cx) or "none") not in c[key]:
            return False, [f"{key} does not include '{ctx.get(cx) or 'none'}'"]
        if c.get(key):
            why.append(f"{key} matched")
    if c.get("clientAppTypes") and "all" not in c["clientAppTypes"] and (ctx.get("clientAppType") or "browser") not in c["clientAppTypes"]:
        return False, ["client app type not targeted"]
    tm = ((c.get("authenticationFlows") or {}).get("transferMethods"))
    if tm and ctx.get("flow") != "deviceCode" and "authenticationTransfer" not in str(tm):
        return False, ["authentication flow is not the device code flow"]
    if tm:
        why.append("authentication flow matched")
    return True, why


def _approved_apps():
    return {"00000003-0000-0ff1-ce00-000000000000", "d3590ed6-52b3-4102-aeff-aad2292ab01c", "4813382a-8fa7-425e-ab75-3b753aab3abb"}   # SharePoint, Office, Authenticator


def _satisfied(ctl, ctx):
    """Is one built-in grant control satisfied by the caller-supplied signals?"""
    if ctl == "mfa":
        return bool(ctx.get("mfa"))
    if ctl == "compliantDevice":
        return bool(ctx.get("deviceCompliant"))
    if ctl == "domainJoinedDevice":
        return bool(ctx.get("deviceDomainJoined"))
    if ctl == "approvedApplication":
        return bool(ctx.get("appApproved")) or ctx.get("appId") in _approved_apps()
    if ctl == "compliantApplication":
        return bool(ctx.get("appProtected"))
    if ctl == "passwordChange":
        return bool(ctx.get("passwordChanged"))
    return False


_CODE = {"mfa": 50076, "compliantDevice": 53000, "domainJoinedDevice": 53001, "approvedApplication": 53002, "compliantApplication": 53005,
         "passwordChange": 50133, "termsOfUse": 53010, "authenticationStrength": 50074}


def _grant_eval(store, pol, ctx):
    """-> (required [str], unsatisfied [str], satisfied_overall bool, blocked bool)."""
    gc = pol.get("grantControls")
    if not gc:
        return [], [], True, False
    ctl = list(gc.get("builtInControls") or [])
    if "block" in ctl:
        return ["block"], ["block"], False, True
    checks = {c: _satisfied(c, ctx) for c in ctl}
    if gc.get("termsOfUse"):
        acc = ctx.get("termsAccepted") or []
        checks["termsOfUse"] = "all" in acc or all(t in acc for t in gc["termsOfUse"])
    st = gc.get("authenticationStrength")
    if st:
        s = _strength(store, st.get("id"))
        allowed = {_norm_combo(x) for x in (s or {}).get("allowedCombinations") or []}
        used = ctx.get("authMethods") or []
        checks["authenticationStrength"] = bool(used) and _norm_combo(",".join(used)) in allowed
    if not checks:
        return [], [], True, False
    ok = any(checks.values()) if gc.get("operator") == "OR" else all(checks.values())
    return sorted(checks), ([] if ok else sorted(c for c, v in checks.items() if not v)), ok, False


def _merge_session(acc, sc):
    sif = (sc or {}).get("signInFrequency")
    if sif and sif.get("isEnabled", True):
        sec = 0 if sif.get("frequencyInterval") == "everyTime" else int(sif["value"]) * (3600 if sif["type"] == "hours" else 86400)
        acc["signInFrequencySeconds"] = sec if acc.get("signInFrequencySeconds") is None else min(acc["signInFrequencySeconds"], sec)
        acc["signInFrequency"] = {"type": sif.get("type"), "value": sif.get("value"), "frequencyInterval": sif.get("frequencyInterval") or "timeBased"}
    pb = (sc or {}).get("persistentBrowser")
    if pb and pb.get("isEnabled", True):
        if acc.get("persistentBrowser") != "never":
            acc["persistentBrowser"] = pb["mode"]
    for k in ("applicationEnforcedRestrictions", "cloudAppSecurity"):
        if (sc or {}).get(k, {}) and (sc[k] or {}).get("isEnabled"):
            acc[k] = True
    return acc


def evaluate(store, ctx):
    """Conditional Access 'What If' / enforcement.  ctx: user (record), appId, ip, country, platform, userRisk, signInRisk, clientAppType, flow,
    workload (+ spId) and the caller-supplied signals mfa / deviceCompliant / deviceDomainJoined / appApproved / appProtected / passwordChanged /
    termsAccepted / authMethods."""
    results, controls, unsat, blocked = [], set(), set(), False
    session = {}
    applied = []
    for pol in _policies(store).values():
        state = pol.get("state", "disabled")
        if state == "disabled":
            results.append({"id": pol["id"], "displayName": pol["displayName"], "state": state, "applied": False, "result": "notApplied", "reasons": ["policy is disabled"]})
            continue
        ok, why = _match_policy(store, pol, ctx)
        report = state == "enabledForReportingButNotEnforced"
        enforced = ok and not report
        req, bad, satisfied, is_block = (_grant_eval(store, pol, ctx) if ok else ([], [], True, False))
        if not ok:
            res = "reportOnlyNotApplied" if report else "notApplied"
        elif report:
            res = "reportOnlySuccess" if satisfied else "reportOnlyFailure"
        else:
            res = "success" if satisfied else "failure"
        row = {"id": pol["id"], "displayName": pol["displayName"], "state": state, "applied": enforced, "reportOnly": ok and report, "result": res, "reasons": why,
               "grantControls": (pol.get("grantControls") or {}).get("builtInControls") if ok else None,
               "unsatisfiedControls": bad if ok else []}
        if ok and (pol.get("grantControls") or {}).get("authenticationStrength"):
            row["authenticationStrength"] = pol["grantControls"]["authenticationStrength"].get("id")
        results.append(row)
        if enforced:
            applied.append(pol)
            if is_block:
                blocked = True
            controls.update(c for c in req if c != "block")
            unsat.update(bad if not is_block else [])
            _merge_session(session, pol.get("sessionControls"))
    ar = [r for r in results if r["applied"]]
    out = {"policies": results, "result": "block" if blocked else ("requireControls" if unsat else "allow"),
           "requiredControls": sorted(controls), "unsatisfiedControls": sorted(unsat), "appliedPolicies": [r["displayName"] for r in ar]}
    if session:
        out["sessionControls"] = session
    out["appliedConditionalAccessPolicies"] = [
        {"id": r["id"], "displayName": r["displayName"], "result": r["result"], "enforcedGrantControls": r["grantControls"] or [],
         "enforcedSessionControls": [k for k in ("signInFrequency", "persistentBrowser") if k in session] if r["applied"] else [],
         "conditionsSatisfied": 3 if r["result"] not in ("notApplied", "reportOnlyNotApplied") else 0,
         "conditionsNotSatisfied": 0 if r["result"] not in ("notApplied", "reportOnlyNotApplied") else 1} for r in results if r["state"] != "disabled"]
    return out


def _flag(v):
    return str(v).lower() in ("1", "true", "yes", "on") if v is not None else None


def signals_from(form, headers=None, flow=None):
    """Caller-supplied Conditional Access signals from the ``vyomi_*`` token / authorize form fields (and X-Forwarded-For)."""
    h = {str(k).lower(): v for k, v in (headers or {}).items()}
    xff = str(h.get("x-forwarded-for") or "").split(",")[0].strip()
    g = lambda k: form.get("vyomi_" + k)
    lst = lambda v: [x.strip() for x in str(v).split(",") if x.strip()] if v else []
    methods = lst(g("auth_methods"))
    mfa = _flag(g("mfa"))
    return {"ip": g("ip") or xff or "127.0.0.1", "country": g("country"), "platform": g("platform"), "clientAppType": g("client_app_type") or "other",
            "userRisk": g("user_risk"), "signInRisk": g("sign_in_risk"), "deviceCompliant": _flag(g("device_compliant")),
            "deviceDomainJoined": _flag(g("device_domain_joined")), "appApproved": _flag(g("app_approved")), "appProtected": _flag(g("app_protected")),
            "passwordChanged": _flag(g("password_changed")), "termsAccepted": lst(g("terms_accepted")), "authMethods": methods,
            "mfa": bool(mfa) or _mfa_methods(methods),
            "flow": flow}


def what_if(store, body):
    flow = body.get("flow")
    if body.get("servicePrincipalId") or body.get("workload"):
        ctx = {"workload": True, "spId": body.get("servicePrincipalId"), "appId": body.get("appId"), "ip": body.get("ipAddress"), "country": body.get("country"), "flow": "clientCredentials"}
        return 200, evaluate(store, ctx)
    u = store.users.get(body.get("userId") or "") or next((x for x in store.users.values() if x["userPrincipalName"].lower() == str(body.get("userPrincipalName", "")).lower()), None)
    if u is None:
        return _err(404, "Request_ResourceNotFound", "The user was not found.")
    methods = body.get("authenticationMethods") or []
    ctx = {"user": u, "appId": body.get("appId") or "All", "ip": body.get("ipAddress"), "country": body.get("country"),
           "platform": body.get("devicePlatform"), "userRisk": body.get("userRiskLevel"), "signInRisk": body.get("signInRiskLevel"),
           "clientAppType": body.get("clientAppType"), "flow": flow, "deviceCompliant": body.get("deviceCompliant"),
           "deviceDomainJoined": body.get("deviceDomainJoined"), "appApproved": body.get("appApproved"), "appProtected": body.get("appProtected"),
           "passwordChanged": body.get("passwordChanged"), "termsAccepted": body.get("termsAccepted") or [], "authMethods": methods,
           "mfa": bool(body.get("mfaSatisfied")) or _mfa_methods(methods)}
    return 200, evaluate(store, ctx)


def _mfa_methods(methods):
    return any("," in m or m not in ("password", "sms", "voice", "email") for m in methods)


_CODE_MSG = {"mfa": "multi-factor authentication", "compliantDevice": "a compliant device", "domainJoinedDevice": "a domain-joined device",
             "approvedApplication": "an approved client app", "compliantApplication": "an app protection policy", "passwordChange": "a password change",
             "termsOfUse": "acceptance of the terms of use", "authenticationStrength": "a stronger authentication method combination"}


def decide(store, user, app_id, sig=None, workload=False, sp_id=None):
    """Sign-in decision for a token grant. -> {"blocked": None | (aadsts_code, message, label), "session": {...}, "status", "applied": [...], "mfa": bool, "sig": {...}}."""
    sig = dict(sig or {})
    sig.setdefault("ip", "127.0.0.1")
    out = {"blocked": None, "session": {}, "status": "notApplied", "applied": [], "sig": sig, "mfa": bool(sig.get("mfa"))}
    if not workload and (user.get("_mfa_state") or "disabled") == "enforced" and not sig.get("mfa"):
        out["blocked"] = (50076, "AADSTS50076: Due to a configuration change made by your administrator, you must use multi-factor authentication to access this resource (per-user MFA is enforced).", "failure")
        out["status"] = "failure"
        return out
    if not _policies(store):
        return out
    ctx = {**sig, "user": user, "appId": app_id, "workload": workload, "spId": sp_id}
    r = evaluate(store, ctx)
    out["applied"] = r["appliedConditionalAccessPolicies"]
    out["session"] = r.get("sessionControls") or {}
    out["status"] = "failure" if r["result"] != "allow" else ("success" if r["appliedPolicies"] else "notApplied")
    if r["result"] == "block":
        out["blocked"] = (53003, f"AADSTS53003: Access has been blocked by Conditional Access policies ({', '.join(r['appliedPolicies'])}).", "failure")
    elif r["result"] == "requireControls":
        first = next((c for c in ("mfa", "compliantDevice", "domainJoinedDevice", "approvedApplication", "compliantApplication", "passwordChange", "termsOfUse", "authenticationStrength")
                      if c in r["unsatisfiedControls"]), r["unsatisfiedControls"][0])
        code = _CODE.get(first, 53000)
        need = ", ".join(_CODE_MSG.get(c, c) for c in r["unsatisfiedControls"])
        out["blocked"] = (code, f"AADSTS{code}: Conditional Access requires {need}; none of it was satisfied by the request signals "
                                 f"(pass vyomi_mfa / vyomi_device_compliant / vyomi_auth_methods ... to satisfy them).", "failure")
    return out


def enforce_signin(store, user, app_id, ip="127.0.0.1", sig=None):
    """-> None (proceed) or (aadsts_code, message, status_label). Back-compatible wrapper over :func:`decide` (ROPC callers without signals)."""
    s = dict(sig or {})
    s.setdefault("ip", ip)
    s.setdefault("clientAppType", "other")
    return decide(store, user, app_id, s)["blocked"]


# ── device code flow (the part with no browser: Vyomi's approval action) ───────────────────────────
DEVICE_CODE_TTL = 900


def device_codes(store):
    return _bucket(store, "device_codes", {})


def new_device_code(store, client_id, scope, base):
    import time
    dc = "vyomi.dc." + uuid.uuid4().hex
    uc = "".join(random.SystemRandom().choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(9))
    device_codes(store)[dc] = {"user_code": uc, "client_id": client_id, "scope": scope, "at": time.time(), "state": "pending", "sig": {}}
    return {"device_code": dc, "user_code": uc, "verification_uri": f"{base}/common/oauth2/deviceauth", "expires_in": DEVICE_CODE_TTL, "interval": 1,
            "message": f"To sign in, POST user_code {uc} with username/password to {base}/common/oauth2/deviceauth (Vyomi approval action; there is no browser page)."}


def find_by_user_code(store, user_code):
    return next(((k, v) for k, v in device_codes(store).items() if v["user_code"] == str(user_code or "").upper()), (None, None))



# ── custom security attributes ─────────────────────────────────────────────
def csa_sets(store, method, rest, body):
    sets = _bucket(store, "csa_sets", {})
    if not rest:
        if method == "GET":
            return 200, {"value": list(sets.values())}
        if method == "POST":
            sid = body.get("id") or ""
            if not sid.replace("_", "").isalnum() or len(sid) > 32:
                return _err(400, "Request_BadRequest", "Attribute set name must be alphanumeric/underscore, up to 32 characters.")
            if sid in sets:
                return _err(409, "Request_Conflict", f"Attribute set '{sid}' already exists.")
            sets[sid] = {"id": sid, "description": body.get("description"), "maxAttributesPerSet": int(body.get("maxAttributesPerSet") or 25)}
            return 201, sets[sid]
    elif len(rest) == 1:
        if rest[0] not in sets:
            return _err(404, "Request_ResourceNotFound", f"Attribute set '{rest[0]}' does not exist.")
        if method == "GET":
            return 200, sets[rest[0]]
        if method == "PATCH":
            sets[rest[0]].update({k: v for k, v in body.items() if k in ("description", "maxAttributesPerSet")})
            return 204, None
    return _err(405, "Request_UnsupportedQuery", method)


def csa_defs(store, method, rest, body):
    defs = _bucket(store, "csa_defs", {})
    sets = _bucket(store, "csa_sets", {})
    if not rest:
        if method == "GET":
            return 200, {"value": list(defs.values())}
        if method == "POST":
            s, n = body.get("attributeSet"), body.get("name")
            if s not in sets:
                return _err(400, "Request_BadRequest", f"Attribute set '{s}' does not exist.")
            if not n or body.get("type") not in ("String", "Integer", "Boolean"):
                return _err(400, "Request_BadRequest", "name and type (String, Integer, Boolean) are required.")
            if sum(1 for d in defs.values() if d["attributeSet"] == s) >= sets[s]["maxAttributesPerSet"]:
                return _err(400, "Request_BadRequest", f"Attribute set '{s}' is full.")
            did = f"{s}_{n}"
            if did in defs:
                return _err(409, "Request_Conflict", f"Attribute definition '{did}' already exists.")
            defs[did] = {"id": did, "attributeSet": s, "name": n, "description": body.get("description"), "type": body["type"],
                         "isCollection": bool(body.get("isCollection")), "isSearchable": body.get("isSearchable", True),
                         "status": body.get("status", "Available"), "usePreDefinedValuesOnly": bool(body.get("usePreDefinedValuesOnly")),
                         "allowedValues": [{"id": v if isinstance(v, str) else v.get("id"), "isActive": True} for v in body.get("allowedValues") or []]}
            return 201, defs[did]
    elif len(rest) == 1:
        d = defs.get(rest[0])
        if d is None:
            return _err(404, "Request_ResourceNotFound", f"Attribute definition '{rest[0]}' does not exist.")
        if method == "GET":
            return 200, d
        if method == "PATCH":
            d.update({k: v for k, v in body.items() if k in ("description", "status", "usePreDefinedValuesOnly")})
            return 204, None
    return _err(405, "Request_UnsupportedQuery", method)


def csa_apply(store, user, csa):
    """Validate + merge a PATCH users/{id} customSecurityAttributes payload.  -> error tuple or None."""
    defs = _bucket(store, "csa_defs", {})
    cur = user.setdefault("_csa", {})
    for sname, vals in (csa or {}).items():
        for aname, v in (vals or {}).items():
            if aname.startswith("@") or aname.endswith("@odata.type"):
                continue
            d = defs.get(f"{sname}_{aname}")
            if d is None:
                return _err(400, "Request_BadRequest", f"Custom security attribute '{sname}_{aname}' is not defined.")
            if d["status"] != "Available":
                return _err(400, "Request_BadRequest", f"Attribute '{d['id']}' is deprecated and cannot be assigned.")
            if v is None:
                cur.get(sname, {}).pop(aname, None)
                continue
            items = v if isinstance(v, list) else [v]
            if isinstance(v, list) != d["isCollection"]:
                return _err(400, "Request_BadRequest", f"Attribute '{d['id']}' {'requires' if d['isCollection'] else 'does not accept'} a collection value.")
            pyt = {"String": str, "Integer": int, "Boolean": bool}[d["type"]]
            for it in items:
                if not isinstance(it, pyt) or (d["type"] == "Integer" and isinstance(it, bool)):
                    return _err(400, "Request_BadRequest", f"Attribute '{d['id']}' expects {d['type']} values.")
                if d["usePreDefinedValuesOnly"] and it not in [a["id"] for a in d["allowedValues"] if a["isActive"]]:
                    return _err(400, "Request_BadRequest", f"'{it}' is not an allowed value for '{d['id']}'.")
            cur.setdefault(sname, {})[aname] = v
    for s in [s for s, m in cur.items() if not m]:
        cur.pop(s)
    return None


def csa_view(user):
    return {s: {"@odata.type": "#microsoft.graph.customSecurityAttributeValue", **m} for s, m in (user.get("_csa") or {}).items()}


# ── BitLocker recovery keys ───────────────────────────────────────────────
def new_recovery_password(rng=random.SystemRandom()):
    """48 digits as 8 groups of 6; each group is a multiple of 11 below 720896 (the real BitLocker recovery-password rule)."""
    return "-".join(f"{rng.randrange(0, 65536) * 11:06d}" for _ in range(8))


def valid_recovery_password(p):
    g = str(p).split("-")
    return len(g) == 8 and all(len(x) == 6 and x.isdigit() and int(x) % 11 == 0 and int(x) < 720896 for x in g)


def bitlocker(store, method, rest, body, query):
    keys = _bucket(store, "bitlocker_keys", {})
    view = lambda k: {x: v for x, v in k.items() if x != "key"}
    if not rest:
        if method == "GET":
            flt = (query or {}).get("$filter", "")
            did = flt.split("eq")[-1].strip().strip("'") if "deviceId" in flt else None
            return 200, {"value": [view(k) for k in keys.values() if not did or k["deviceId"] == did]}
        if method == "POST":   # Vyomi escrow action: what a joined/encrypted device's OS client does (no real disk behind it)
            dev = store.devices.get(body.get("deviceObjectId") or "") or next((d for d in store.devices.values() if d["deviceId"] == body.get("deviceId")), None)
            if dev is None:
                return _err(404, "Request_ResourceNotFound", "The device does not exist; register it first.")
            pw = body.get("key") or new_recovery_password()
            if not valid_recovery_password(pw):
                return _err(400, "Request_BadRequest", "key is not a valid BitLocker recovery password (8 groups of 6 digits, each divisible by 11).")
            kid = _guid()
            keys[kid] = {"id": kid, "createdDateTime": _now(), "volumeType": body.get("volumeType", "operatingSystemVolume"),
                         "deviceId": dev["deviceId"], "deviceObjectId": dev["id"], "key": pw}
            store.audit("Escrow BitLocker recovery key", "Device", dev["displayName"])
            return 201, view(keys[kid])
    elif len(rest) == 1:
        k = keys.get(rest[0])
        if k is None:
            return _err(404, "Request_ResourceNotFound", f"Resource '{rest[0]}' does not exist.")
        if method == "GET":
            if "key" in str((query or {}).get("$select", "")):
                store.audit("Read BitLocker key", "KeyManagement", next((d["displayName"] for d in store.devices.values() if d["deviceId"] == k["deviceId"]), k["deviceId"]))
                return 200, dict(k)
            return 200, view(k)
        if method == "DELETE":
            keys.pop(rest[0])
            store.audit("Delete BitLocker key", "KeyManagement", k["deviceId"])
            return 204, None
    return _err(405, "Request_UnsupportedQuery", method)


# ── administrative unit members ───────────────────────────────────────────
def au_members(store, auid, method, rest, body):
    au = store.administrative_units.get(auid)
    if au is None:
        return _err(404, "Request_ResourceNotFound", f"Resource '{auid}' does not exist.")
    mem = au.setdefault("_members", [])
    if method == "GET" and not rest:
        out = []
        for mid in mem:
            o = store.users.get(mid) or store.groups.get(mid) or store.devices.get(mid)
            if o:
                t = "user" if mid in store.users else "group" if mid in store.groups else "device"
                out.append({"@odata.type": f"#microsoft.graph.{t}", "id": mid, "displayName": o.get("displayName")})
        return 200, {"value": out}
    if method == "POST" and rest == ["$ref"]:
        mid = str(body.get("@odata.id", "")).rstrip("/").rsplit("/", 1)[-1]
        if not (mid in store.users or mid in store.groups or mid in store.devices):
            return _err(404, "Request_ResourceNotFound", f"Resource '{mid}' does not exist.")
        if mid not in mem:
            mem.append(mid)
        store.audit("Add member to administrative unit", "AdministrativeUnit", au["displayName"])
        return 204, None
    if method == "DELETE" and len(rest) == 2 and rest[1] == "$ref":
        if rest[0] in mem:
            mem.remove(rest[0])
        store.audit("Remove member from administrative unit", "AdministrativeUnit", au["displayName"])
        return 204, None
    return _err(405, "Request_UnsupportedQuery", method)


# ── per-user MFA ─────────────────────────────────────────────────────────
def mfa_requirements(store, uid, method, body):
    u = store.users.get(uid)
    if u is None:
        return _err(404, "Request_ResourceNotFound", f"Resource '{uid}' does not exist.")
    if method == "GET":
        return 200, {"perUserMfaState": u.get("_mfa_state", "disabled")}
    if method == "PATCH":
        s = body.get("perUserMfaState")
        if s not in ("disabled", "enabled", "enforced"):
            return _err(400, "Request_BadRequest", "perUserMfaState must be disabled, enabled or enforced.")
        u["_mfa_state"] = s
        store.audit("Update per-user MFA", "UserManagement", u["displayName"])
        return 204, None
    return _err(405, "Request_UnsupportedQuery", method)
