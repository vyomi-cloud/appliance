# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""Microsoft Defender for Cloud behaviour beyond the original plans (substrate-free; extends core/azure_security_core.py).

  * plan-driven recommendations  resource rules for Servers / SQL / App Service / Key Vault registered into ``azure_security_core.RULES`` (labelled
                                 Vyomi approximations), and subscription-level "Microsoft Defender for X should be enabled" recommendations per plan,
                                 all feeding the secure score (new control "Enable enhanced security features")
  * plan-gated alerts            labelled Vyomi alerts raised from simulator resource state (exposed management port on a Servers-protected VM,
                                 SQL server open to every IP, App Service with remote debugging, Key Vault reachable from any network); a plan that is
                                 off raises nothing
  * regulatory compliance        ``regulatoryComplianceStandards/{std}/regulatoryComplianceControls/{ctl}/regulatoryComplianceAssessments`` derived from
                                 the Policy initiatives assigned in the subscription (``metadata.category`` = Regulatory Compliance; the Microsoft cloud
                                 security benchmark Vyomi subset counts as assigned by default, like real Defender)
  * autoProvisioningSettings     ``default`` On / Off; On makes the Vyomi "monitoring agent" recommendation healthy on every machine
  * just-in-time VM access       ``locations/{loc}/jitNetworkAccessPolicies`` (+ ``initiate``): enabling a policy adds Deny rules to the VM's NSG, a
                                 request adds a time-boxed Allow rule for the requested source; expiry is applied when a Security API is next called
  * adaptive network hardening   STUB: recommendations are computed from the NSG's internet-open allow rules; ``enforce`` only records the request

Honest limits: there is no agent, no traffic and no vulnerability scanner behind any of it; everything is derived from stored resource properties.
"""
from __future__ import annotations

import datetime
import re
import uuid

try:
    from core import azure_security_core as sec
except ImportError:                                     # Pyodide flat layout
    import azure_security_core as sec                   # type: ignore

NS = sec.NS
ENHANCED = "Enable enhanced security features"
sec.CONTROLS.setdefault(ENHANCED, 4)
sec.CONTROLS.setdefault("Manage access and permissions", 4)
if ("Dns", "DNS") not in sec.PLANS:
    sec.PLANS.append(("Dns", "DNS"))
    sec.PLAN_NAMES["dns"] = "Dns"
_VM, _NSG, _NIC = "microsoft.compute/virtualmachines", "microsoft.network/networksecuritygroups", "microsoft.network/networkinterfaces"

_ok, _err, _now, _id = sec._ok, sec._err, sec._now, sec._id


def _props(r):
    return r.get("properties") or {}


# ── plan-driven recommendations ────────────────────────────────────────────────────────────────
def _vm_nsg(state, vm):
    """The NSG record protecting a VM: via its first NIC's NSG, else the NIC's subnet NSG. -> (key, record) | (None, None)."""
    for ref in (_props(vm).get("networkProfile") or {}).get("networkInterfaces") or []:
        nic = state.get(str(ref.get("id") or "").lower())
        if not nic:
            continue
        nid = ((_props(nic).get("networkSecurityGroup")) or {}).get("id")
        if nid and state.get(nid.lower()):
            return nid.lower(), state[nid.lower()]
        for ic in _props(nic).get("ipConfigurations") or []:
            sid = (((ic.get("properties") or ic).get("subnet")) or {}).get("id")
            if sid:
                vnet_id, _, sname = sid.rpartition("/subnets/")
                vn = state.get(vnet_id.lower())
                for sn in _props(vn or {}).get("subnets") or []:
                    if str(sn.get("name")).lower() == sname.lower():
                        nid = (((sn.get("properties") or sn).get("networkSecurityGroup")) or {}).get("id")
                        if nid and state.get(nid.lower()):
                            return nid.lower(), state[nid.lower()]
    return None, None


def _mgmt_exposed(state, vm):
    k, nsg = _vm_nsg(state, vm)
    return sec._exposed_ports(state, k, nsg) if nsg is not None else []


def _jit_covers(state, sub, vm_id):
    for p in jit_policies(state, sub):
        for v in _props(p).get("virtualMachines") or []:
            if str(v.get("id")).lower() == str(vm_id).lower():
                return True
    return False


def auto_provision_on(state, sub):
    rec = state.get(f"/subscriptions/{sub}/providers/microsoft.security/autoprovisioningsettings/default".lower())
    return bool(rec) and (rec.get("properties") or {}).get("autoProvision") == "On"


@sec.rule("vm-jit", display="Management ports of virtual machines should be protected with just-in-time network access control", severity="High",
          control="Secure management ports", rtype=_VM, categories=["Compute"],
          description="Possible network Just-In-Time (JIT) access will be monitored by Microsoft Defender for Cloud as recommendations (Vyomi: shown only when the Servers plan is Standard).",
          remediation="Create a just-in-time policy for the VM (Microsoft.Security/locations/{loc}/jitNetworkAccessPolicies) covering its management ports.",
          threats=["accountBreach", "threatResistance"], effort="Moderate", impact="Low")
def _r_vm_jit(state, key, r):
    sub = r.get("_sub")
    if not sec.plan_on(state, sub, "VirtualMachines"):
        return None
    exposed = _mgmt_exposed(state, r)
    if not exposed:
        return "Healthy", ""
    if _jit_covers(state, sub, r.get("id") or key):
        return "Healthy", ""
    return "Unhealthy", "; ".join(f"port {p} is reachable from the internet (rule '{n}') and the VM has no JIT policy" for p, n, _ in exposed)


@sec.rule("vm-agent", display="Log Analytics agent should be installed on virtual machines (Vyomi monitoring agent)", severity="Medium",
          control="Implement security best practices", rtype=_VM, categories=["Compute"],
          description="Defender for Servers collects security data through a monitoring agent. Vyomi has no agent: the recommendation is healthy when auto-provisioning is On or a monitoring extension is attached.",
          remediation="Turn autoProvisioningSettings/default to On, or install the AzureMonitorAgent / MicrosoftMonitoringAgent extension.",
          threats=["threatResistance"], effort="Low")
def _r_vm_agent(state, key, r):
    sub = r.get("_sub")
    if not sec.plan_on(state, sub, "VirtualMachines"):
        return None
    if auto_provision_on(state, sub):
        return "Healthy", ""
    pfx = str(r.get("id") or key).lower() + "/extensions/"
    for k, e in state.items():
        if k.startswith(pfx) and re.search(r"monitoringagent|omsagent|azuremonitor", str(e.get("name") or k), re.I):
            return "Healthy", ""
    return "Unhealthy", "no monitoring agent extension and auto-provisioning is Off"


@sec.rule("sql-defender", display="Azure Defender for SQL should be enabled for unprotected Azure SQL servers", severity="High",
          control=ENHANCED, rtype="microsoft.sql/servers", categories=["Data"],
          description="Microsoft Defender for SQL provides threat detection and vulnerability assessment for the server.",
          remediation="Enable the Defender for SQL plan (pricings/SqlServers = Standard) or set advancedThreatProtectionSettings/current.isEnabled on the server.",
          threats=["dataExfiltration"], effort="Low")
def _r_sql_def(state, key, r):
    if sec.plan_on(state, r.get("_sub"), "SqlServers"):
        return "Healthy", ""
    atp = state.get(str(r.get("id") or key).lower() + "/providers/microsoft.security/advancedthreatprotectionsettings/current")
    return ("Healthy", "") if atp and (atp.get("properties") or {}).get("isEnabled") else ("Unhealthy", "Defender for SQL is off for this server")


@sec.rule("sql-tls", display="SQL servers should require TLS 1.2 or later (Vyomi)", severity="Medium", control="Encrypt data in transit",
          rtype="microsoft.sql/servers", categories=["Data"],
          description="Older TLS versions have known weaknesses; set the server's minimal TLS version to 1.2.",
          remediation="Set properties.minimalTlsVersion = '1.2' on the logical server.", threats=["dataExfiltration"])
def _r_sql_tls(state, key, r):
    v = str(_props(r).get("minimalTlsVersion") or "1.2")
    return ("Healthy", "") if v >= "1.2" else ("Unhealthy", f"minimalTlsVersion is {v}")


@sec.rule("sql-aad-admin", display="An Azure Active Directory administrator should be provisioned for SQL servers", severity="Medium",
          control="Manage access and permissions", rtype="microsoft.sql/servers", categories=["IdentityAndAccess"],
          description="Provision an Azure AD administrator for the SQL server to enable Azure AD authentication.",
          remediation="Set properties.administrators = {administratorType: 'ActiveDirectory', login, sid, tenantId}.", threats=["accountBreach"])
def _r_sql_aad(state, key, r):
    a = _props(r).get("administrators") or {}
    return ("Healthy", "") if a.get("administratorType") == "ActiveDirectory" and a.get("login") else ("Unhealthy", "no Azure AD administrator")


def _site_cfg(r):
    p = _props(r)
    return {**(p.get("siteConfig") or {}), **{k: p[k] for k in ("remoteDebuggingEnabled", "ftpsState", "minTlsVersion") if k in p}}


@sec.rule("web-remote-debug", display="Remote debugging should be turned off for Web Applications", severity="Low", control="Remediate security configurations",
          rtype="microsoft.web/sites", categories=["AppServices"],
          description="Remote debugging requires inbound ports to be opened on a web application. Remote debugging should be turned off.",
          remediation="On the app's Configuration > General settings set Remote debugging to Off (siteConfig.remoteDebuggingEnabled = false).", threats=["accountBreach"])
def _r_web_debug(state, key, r):
    return ("Unhealthy", "remoteDebuggingEnabled is true") if _site_cfg(r).get("remoteDebuggingEnabled") is True else ("Healthy", "")


@sec.rule("web-ftps", display="FTPS should be required in your Web App", severity="Medium", control="Encrypt data in transit",
          rtype="microsoft.web/sites", categories=["AppServices"],
          description="Enable FTPS enforcement for enhanced security.", remediation="Set siteConfig.ftpsState to FtpsOnly (or Disabled).", threats=["dataExfiltration"])
def _r_web_ftps(state, key, r):
    v = _site_cfg(r).get("ftpsState")
    return ("Unhealthy", "ftpsState is AllAllowed") if v == "AllAllowed" else ("Healthy", "")


@sec.rule("web-tls", display="TLS should be updated to the latest version for your web apps", severity="High", control="Encrypt data in transit",
          rtype="microsoft.web/sites", categories=["AppServices"],
          description="Upgrade to the latest TLS version.", remediation="Set siteConfig.minTlsVersion to 1.2.", threats=["dataExfiltration"])
def _r_web_tls(state, key, r):
    v = str(_site_cfg(r).get("minTlsVersion") or "1.2")
    return ("Healthy", "") if v >= "1.2" else ("Unhealthy", f"minTlsVersion is {v}")


@sec.rule("kv-firewall", display="Azure Key Vault should have firewall enabled", severity="Medium", control="Restrict unauthorized network access",
          rtype="microsoft.keyvault/vaults", categories=["Data"],
          description="Enable the key vault firewall so that the key vault is not accessible by default to any public IPs.",
          remediation="Set properties.networkAcls.defaultAction = 'Deny' with the allowed IP rules / virtual networks.", threats=["dataExfiltration"])
def _r_kv_fw(state, key, r):
    d = str((_props(r).get("networkAcls") or {}).get("defaultAction") or "Allow")
    return ("Healthy", "") if d == "Deny" or _props(r).get("publicNetworkAccess") == "Disabled" else ("Unhealthy", "network ACL default action is Allow")


# subscription-level: "Microsoft Defender for X should be enabled", gated on a resource of that kind existing (Arm and CSPM always)
SUB_PLANS = [  # plan, label, resource types that make the plan relevant (None = always)
    ("VirtualMachines", "servers", (_VM,)), ("SqlServers", "Azure SQL Databases", ("microsoft.sql/servers",)), ("AppServices", "App Service", ("microsoft.web/sites",)),
    ("StorageAccounts", "Storage", ("microsoft.storage/storageaccounts",)), ("KeyVaults", "Key Vault", ("microsoft.keyvault/vaults",)),
    ("Containers", "Containers", ("microsoft.containerservice/managedclusters", "microsoft.containerregistry/registries")),
    ("CosmosDbs", "Azure Cosmos DB", ("microsoft.documentdb/databaseaccounts",)), ("Dns", "DNS", ("microsoft.network/dnszones", "microsoft.network/privatednszones")),
    ("Arm", "Resource Manager", None), ("CloudPosture", "Cloud Security Posture Management (CSPM)", None)]


def _sub_meta(plan, label):
    return {"key": f"plan-{plan.lower()}", "name": _id("rule", f"plan-{plan.lower()}"), "displayName": f"Microsoft Defender for {label} should be enabled",
            "severity": "High" if plan in ("VirtualMachines", "SqlServers", "KeyVaults", "StorageAccounts", "Containers") else "Medium",
            "control": ENHANCED, "description": f"Microsoft Defender for {label} provides threat protection and security recommendations for those resources.",
            "remediation": f"Set Microsoft.Security/pricings/{plan} pricingTier to Standard (Defender plans page).", "categories": ["Compute" if plan == "VirtualMachines" else "Data"],
            "rtype": "subscription", "effort": "Low", "impact": "Low", "threats": ["threatResistance"], "fn": None}


SUB_METAS = [_sub_meta(p, l) for p, l, _ in SUB_PLANS]
CONTACT_META = {"key": "contact-email", "name": _id("rule", "contact-email"), "displayName": "Subscriptions should have a contact email address for security issues",
                "severity": "Low", "control": "Implement security best practices", "description": "To ensure the relevant people in your organization are notified when there is a potential security breach, set a security contact to receive email notifications.",
                "remediation": "Create a Microsoft.Security/securityContacts entry with an email address.", "categories": ["Compute"], "rtype": "subscription", "effort": "Low", "impact": "Low",
                "threats": ["accountBreach"], "fn": None}
CONTACT_ALERTS_META = {**CONTACT_META, "key": "contact-alerts", "name": _id("rule", "contact-alerts"),
                       "displayName": "Email notification for high severity alerts should be enabled", "severity": "Low",
                       "description": "To ensure the relevant people in your organization are notified when there is a potential security breach in one of your subscriptions, enable email notifications for high severity alerts.",
                       "remediation": "On the security contact set alertNotifications.state = On with minimalSeverity High (or lower)."}
SUB_METAS += [CONTACT_META, CONTACT_ALERTS_META]


def subscription_assessments(state, sub):
    out = []
    for (plan, label, types), meta in zip(SUB_PLANS, SUB_METAS):
        if types is not None and not any(True for t in types for _ in sec._resources(state, sub, t)):
            continue
        on = sec.plan_on(state, sub, plan)
        out.append({"meta": meta, "rid": f"/subscriptions/{sub}/providers/{NS}/pricings/{plan}", "status": "Healthy" if on else "Unhealthy",
                    "cause": "" if on else f"the {plan} plan is Free", "sub": None})
    contacts = [v for k, v in state.items() if isinstance(v, dict) and k.startswith(f"/subscriptions/{sub}/providers/microsoft.security/securitycontacts/".lower())]
    has_mail = any((c.get("properties") or {}).get("email") or (c.get("properties") or {}).get("emails") for c in contacts)
    out.append({"meta": CONTACT_META, "rid": f"/subscriptions/{sub}", "status": "Healthy" if has_mail else "Unhealthy", "cause": "" if has_mail else "no security contact with an email address", "sub": None})
    rank = {"high": 3, "medium": 2, "low": 1}
    good = False
    for c in contacts:
        p = c.get("properties") or {}
        an = p.get("alertNotifications")
        if isinstance(an, dict):
            good = good or (an.get("state") == "On" and rank.get(str(an.get("minimalSeverity", "High")).lower(), 3) <= 3)
        else:
            good = good or an == "On"
    out.append({"meta": CONTACT_ALERTS_META, "rid": f"/subscriptions/{sub}", "status": "Healthy" if good else "Unhealthy", "cause": "" if good else "no contact receives high severity alert emails", "sub": None})
    return out


# ── plan-gated alerts from resource state ──────────────────────────────────────────────────────
def _threat(state, sub, rule, typ, title, desc, sev, resource):
    fr = sec.audit_feed(state, sub)            # ensures the feed record exists
    rec = state[sec._feed_key(sub)]
    tid = str(uuid.uuid5(sec._UUID_NS, f"state-alert/{rule}/{resource}".lower()))
    first = rec.setdefault("state_alert_first", {}).setdefault(tid, _now())
    return {"id": tid, "rule": rule, "type": typ, "title": title, "description": desc, "severity": sev, "firstSeen": first, "lastSeen": _now(),
            "resource": resource, "actor": "vyomi-state-detector", "count": 1}


def state_alerts(state, sub):
    out = []
    if sec.plan_on(state, sub, "VirtualMachines"):
        for k, vm in sec._resources(state, sub, _VM):
            ex = _mgmt_exposed(state, vm)
            if ex:
                out.append(_threat(state, sub, "vm-mgmt-port", "Vyomi_VM_ManagementPortExposed", "Vyomi: management port exposed on a Defender-protected machine",
                                   "Machine " + str(vm.get("name")) + " allows " + ", ".join(f"port {p}" for p, _, _ in ex) + " from the internet through its NSG (labelled Vyomi state-based alert).",
                                   "HIGH", vm.get("id") or k))
    if sec.plan_on(state, sub, "SqlServers"):
        for k, srv in sec._resources(state, sub, "microsoft.sql/servers"):
            sid = str(srv.get("id") or k).lower()
            for fk, fr in state.items():
                if isinstance(fr, dict) and _id_type(fr) == "microsoft.sql/servers/firewallrules" and fk.startswith(sid + "/"):
                    p = _props(fr) if "startIpAddress" not in fr else fr
                    if str(p.get("startIpAddress")) == "0.0.0.0" and str(p.get("endIpAddress")) in ("255.255.255.255",):
                        out.append(_threat(state, sub, "sql-open-firewall", "Vyomi_SQL_FirewallAllowsAllIPs", "Vyomi: SQL server firewall allows every IP address",
                                           f"Firewall rule '{fr.get('name')}' on server {srv.get('name')} allows 0.0.0.0-255.255.255.255 (labelled Vyomi state-based alert).", "HIGH", srv.get("id") or k))
    if sec.plan_on(state, sub, "AppServices"):
        for k, site in sec._resources(state, sub, "microsoft.web/sites"):
            if _site_cfg(site).get("remoteDebuggingEnabled") is True:
                out.append(_threat(state, sub, "web-remote-debug-open", "Vyomi_AppService_RemoteDebuggingOn", "Vyomi: remote debugging is enabled on a protected App Service app",
                                   f"App {site.get('name')} has remote debugging on (labelled Vyomi state-based alert).", "MEDIUM", site.get("id") or k))
    if sec.plan_on(state, sub, "KeyVaults"):
        for k, kv in sec._resources(state, sub, "microsoft.keyvault/vaults"):
            if _r_kv_fw(state, k, kv)[0] == "Unhealthy" and not _props(kv).get("enableSoftDelete", True):
                out.append(_threat(state, sub, "kv-open-unprotected", "Vyomi_KeyVault_OpenAndUnrecoverable", "Vyomi: Key Vault is reachable from any network and has no soft delete",
                                   f"Vault {kv.get('name')} accepts traffic from any network and has soft delete off (labelled Vyomi state-based alert).", "MEDIUM", kv.get("id") or k))
    return out


def _id_type(r):
    return str(r.get("_type") or r.get("type") or "").lower()


def remediate(state, t):
    """Automated fixes for the state alerts. -> summary dict, or an error response, or None when the rule is not ours."""
    rule, key = t["rule"], str(t["resource"]).lower()
    rec = state.get(key)
    if rule not in ("vm-mgmt-port", "sql-open-firewall", "web-remote-debug-open", "kv-open-unprotected"):
        return None
    if rec is None:
        return _err(409, "ResourceGone", "The affected resource no longer exists; resolve the alert instead.")
    if rule == "vm-mgmt-port":
        k, nsg = _vm_nsg(state, rec)
        if nsg is None:
            return _err(409, "ResourceGone", "The VM no longer has a network security group.")
        return sec._remediate(state, {"rule": "network-exposed", "resource": nsg.get("id") or k})
    if rule == "sql-open-firewall":
        gone = [k for k, v in list(state.items()) if isinstance(v, dict) and _id_type(v) == "microsoft.sql/servers/firewallrules" and k.startswith(key + "/")
                and str(v.get("startIpAddress") or _props(v).get("startIpAddress")) == "0.0.0.0" and str(v.get("endIpAddress") or _props(v).get("endIpAddress")) == "255.255.255.255"]
        for k in gone:
            state.pop(k, None)
        return {"action": f"deleted {len(gone)} allow-all firewall rule(s)", "resource": t["resource"]}
    if rule == "web-remote-debug-open":
        p = _props(rec)
        p.setdefault("siteConfig", {})["remoteDebuggingEnabled"] = False
        p["remoteDebuggingEnabled"] = False
        return {"action": "set remoteDebuggingEnabled=false", "resource": t["resource"]}
    p = _props(rec)
    p["enableSoftDelete"] = True
    p.setdefault("networkAcls", {})["defaultAction"] = "Deny"
    return {"action": "enabled soft delete and set the network ACL default action to Deny", "resource": t["resource"]}


# ── regulatory compliance ──────────────────────────────────────────────────────────────────────
def _slug(name):
    return re.sub(r"[^A-Za-z0-9.]+", "-", re.sub(r"\s*\(Vyomi[^)]*\)", "", name)).strip("-")


def standards(state, sub, ctx):
    """[{name, display, rows, groups{name: display}, assignment, default}] from the assigned regulatory initiatives (+ the default MCSB subset)."""
    rows_fn = (ctx or {}).get("policy_compute")
    if rows_fn is None:
        return []
    out, seen = [], set()
    assigns = (ctx or {}).get("policy_assignments") or []
    for a in assigns:
        pr = a.get("properties") or {}
        sid = pr.get("policyDefinitionId") or ""
        if "/policysetdefinitions/" not in sid.lower():
            continue
        st = (ctx or {}).get("find_set")(sid)
        if not st or (st.get("properties", {}).get("metadata") or {}).get("category") != "Regulatory Compliance":
            continue
        disp = st["properties"]["displayName"]
        if disp in seen:
            continue
        seen.add(disp)
        out.append({"name": _slug(disp), "display": disp, "set": st, "assignments": [a], "default": False})
    mcsb = (ctx or {}).get("find_set")("/providers/Microsoft.Authorization/policySetDefinitions/1f3afdf9-d0c9-4c3d-847f-89da613e70a8")
    if mcsb and mcsb["properties"]["displayName"] not in seen:
        out.insert(0, {"name": _slug(mcsb["properties"]["displayName"]), "display": mcsb["properties"]["displayName"], "set": mcsb, "default": True,
                       "assignments": [{"id": f"/subscriptions/{sub}/providers/Microsoft.Authorization/policyAssignments/vyomi-default-mcsb", "name": "vyomi-default-mcsb",
                                        "properties": {"policyDefinitionId": mcsb["id"], "displayName": "Vyomi default assignment"}}]})
    for s in out:
        s["rows"] = rows_fn(s["assignments"])
        s["groups"] = {g["name"]: g.get("displayName") or g["name"] for g in s["set"]["properties"].get("policyDefinitionGroups") or []}
    return out


def _state(passed, failed, skipped):
    return "Failed" if failed else ("Passed" if passed else "Skipped")


def _control_tree(std):
    ctl = {}
    for ref in std["set"]["properties"].get("policyDefinitions") or []:
        for g in ref.get("groupNames") or []:
            ctl.setdefault(g, []).append(ref)
    out = []
    for gname, refs in ctl.items():
        assess = []
        for ref in refs:
            rr = [r for r in std["rows"] if r["policyDefinitionReferenceId"] == ref["policyDefinitionReferenceId"]]
            failed = len({r["resourceId"] for r in rr if r["complianceState"] == "NonCompliant"})
            passed = len({r["resourceId"] for r in rr if r["complianceState"] == "Compliant"})
            skipped = len({r["resourceId"] for r in rr if r["complianceState"] in ("Exempt", "Unknown", "NotStarted")})
            assess.append({"ref": ref, "failed": failed, "passed": passed, "skipped": skipped, "state": _state(passed, failed, skipped)})
        f = sum(1 for a in assess if a["state"] == "Failed")
        p = sum(1 for a in assess if a["state"] == "Passed")
        out.append({"name": gname, "display": std["groups"].get(gname, gname), "assess": assess,
                    "failed": f, "passed": p, "skipped": len(assess) - f - p, "state": _state(p, f, 0)})
    return sorted(out, key=lambda c: c["name"])


def regulatory(state, sub, method, chain, ctx, defs_fn):
    if method != "GET":
        return _err(405, "MethodNotAllowed", "Regulatory compliance is read-only (it is derived from the assigned Policy initiatives).")
    base = f"/subscriptions/{sub}/providers/{NS}/regulatoryComplianceStandards"
    stds = standards(state, sub, ctx)

    def sview(s):
        tree = _control_tree(s)
        f = sum(1 for c in tree if c["state"] == "Failed")
        p = sum(1 for c in tree if c["state"] == "Passed")
        return {"id": f"{base}/{s['name']}", "name": s["name"], "type": f"{NS}/regulatoryComplianceStandards",
                "properties": {"state": _state(p, f, 0), "passedControls": p, "failedControls": f, "skippedControls": len(tree) - p - f, "unsupportedControls": 0,
                               "vyomiDisplayName": s["display"], "vyomiPolicyInitiativeId": s["set"]["id"], "vyomiDefaultAssignment": s["default"]}}
    if len(chain) == 1:
        return _ok({"value": [sview(s) for s in stds]})
    std = next((s for s in stds if s["name"].lower() == chain[1].lower()), None)
    if std is None:
        return _err(404, "NotFound", f"Regulatory compliance standard '{chain[1]}' is not assigned (assign a Regulatory Compliance policy initiative).")
    if len(chain) == 2:
        return _ok(sview(std))
    if chain[2].lower() != "regulatorycompliancecontrols":
        return _err(404, "NotFound", "Use .../regulatoryComplianceControls.")
    tree = _control_tree(std)

    def cview(c):
        return {"id": f"{base}/{std['name']}/regulatoryComplianceControls/{c['name']}", "name": c["name"], "type": f"{NS}/regulatoryComplianceStandards/regulatoryComplianceControls",
                "properties": {"description": c["display"], "state": c["state"], "passedAssessments": c["passed"], "failedAssessments": c["failed"], "skippedAssessments": c["skipped"]}}
    if len(chain) == 3:
        return _ok({"value": [cview(c) for c in tree]})
    ctl = next((c for c in tree if c["name"].lower() == chain[3].lower()), None)
    if ctl is None:
        return _err(404, "NotFound", f"Control '{chain[3]}' not found in '{std['name']}'.")
    if len(chain) == 4:
        return _ok(cview(ctl))
    if chain[4].lower() != "regulatorycomplianceassessments":
        return _err(404, "NotFound", "Use .../regulatoryComplianceAssessments.")

    def aview(a):
        d = defs_fn(a["ref"]["policyDefinitionId"]) or {}
        dn = (d.get("properties") or {}).get("displayName") or a["ref"]["policyDefinitionReferenceId"]
        nm = a["ref"]["policyDefinitionReferenceId"]
        return {"id": f"{cview(ctl)['id']}/regulatoryComplianceAssessments/{nm}", "name": nm, "type": f"{NS}/regulatoryComplianceStandards/regulatoryComplianceControls/regulatoryComplianceAssessments",
                "properties": {"description": dn, "assessmentType": "BuiltIn", "assessmentDetailsLink": f"#/policy/definitions/{a['ref']['policyDefinitionId'].rsplit('/', 1)[-1]}",
                               "state": a["state"], "passedResources": a["passed"], "failedResources": a["failed"], "skippedResources": a["skipped"], "vyomiPolicyDefinitionId": a["ref"]["policyDefinitionId"]}}
    if len(chain) == 5:
        return _ok({"value": [aview(a) for a in ctl["assess"]]})
    a = next((a for a in ctl["assess"] if a["ref"]["policyDefinitionReferenceId"].lower() == chain[5].lower()), None)
    return _ok(aview(a)) if a else _err(404, "NotFound", f"Assessment '{chain[5]}' not found.")


# ── auto-provisioning ──────────────────────────────────────────────────────────────────────────
def auto_provisioning(state, method, sub, rest, payload):
    base = f"/subscriptions/{sub}/providers/{NS}/autoProvisioningSettings"
    key = f"{base}/default".lower()

    def view():
        cur = (state.get(key) or {}).get("properties") or {}
        vms = [r for _, r in sec._resources(state, sub, _VM)]
        on = cur.get("autoProvision") == "On"
        return {"id": f"{base}/default", "name": "default", "type": f"{NS}/autoProvisioningSettings",
                "properties": {"autoProvision": "On" if on else "Off", "vyomiCoverage": {"machines": len(vms), "agentCovered": len(vms) if on else 0,
                                                                                         "note": "Vyomi installs no agent; On only satisfies the monitoring-agent recommendation."}}}
    if not rest:
        return _ok({"value": [view()]}) if method == "GET" else _err(405, "MethodNotAllowed", "Use GET to list, PUT .../default to change.")
    if rest[0].lower() != "default":
        return _err(404, "NotFound", "The only autoProvisioningSettings name is 'default'.")
    if method == "GET":
        return _ok(view())
    if method in ("PUT", "PATCH"):
        v = ((payload or {}).get("properties") or {}).get("autoProvision")
        if v not in ("On", "Off"):
            return _err(400, "InvalidInputJson", "properties.autoProvision must be 'On' or 'Off'.")
        state[key] = {"_type": "microsoft.security/autoprovisioningsettings", "_sub": sub, "properties": {"autoProvision": v}}
        return _ok(view())
    return _err(405, "MethodNotAllowed", f"{method} not allowed.")


# ── just-in-time VM access ─────────────────────────────────────────────────────────────────────
JIT_TYPE = "microsoft.security/jitnetworkaccesspolicies"
_DUR = re.compile(r"^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?)?$")


def _dur_seconds(s):
    m = _DUR.match(str(s or ""))
    if not m or not any(m.groups()):
        return None
    d, h, mi = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60


def jit_policies(state, sub):
    return [r for r in state.values() if isinstance(r, dict) and r.get("_type") == JIT_TYPE and r.get("_sub") == sub]


def _jit_rule_name(policy, vm_id, port, kind):
    return f"SecurityCenter-JITRule-{uuid.uuid5(sec._UUID_NS, policy + vm_id.lower())!s:.8}-{port}-{kind}"


def _nsg_add(nsg, rule):
    rules = nsg.setdefault("properties", {}).setdefault("securityRules", [])
    rules[:] = [r for r in rules if r.get("name") != rule["name"]]
    rules.append(rule)


def _nsg_drop(state, nsg, prefix_or_name, exact=False):
    rules = _props(nsg).get("securityRules")
    if isinstance(rules, list):
        rules[:] = [r for r in rules if not ((r.get("name") == prefix_or_name) if exact else str(r.get("name", "")).startswith(prefix_or_name))]


def _port_spec(p):
    return {"number": int(p["number"]), "protocol": p.get("protocol") or "*", "allowedSourceAddressPrefix": p.get("allowedSourceAddressPrefix"),
            "allowedSourceAddressPrefixes": p.get("allowedSourceAddressPrefixes") or [], "maxRequestAccessDuration": p.get("maxRequestAccessDuration") or "PT3H"}


def sweep(state, sub):
    """Apply JIT request expiry: drop the Allow rule of every elapsed request."""
    now = datetime.datetime.now(datetime.timezone.utc)
    for pol in jit_policies(state, sub):
        for rq in pol.get("_requests") or []:
            for v in rq["virtualMachines"]:
                for pt in v["ports"]:
                    if pt["status"] == "Initiated" and datetime.datetime.fromisoformat(pt["endTimeUtc"].replace("Z", "+00:00")) <= now:
                        vm = state.get(str(v["id"]).lower())
                        _k, nsg = _vm_nsg(state, vm) if vm else (None, None)
                        if nsg is not None:
                            _nsg_drop(state, nsg, pt["_rule"], exact=True)
                        pt["status"], pt["statusReason"] = "Revoked", "Expired"


def _jit_view(sub, rg, loc, rec):
    p = rec["properties"]
    return {"id": rec["id"], "name": rec["name"], "type": f"{NS}/locations/jitNetworkAccessPolicies", "kind": rec.get("kind") or "Basic", "location": loc,
            "properties": {"virtualMachines": p["virtualMachines"], "requests": [{"virtualMachines": [{"id": v["id"], "ports": [{k: x for k, x in pt.items() if not k.startswith("_")} for pt in v["ports"]]}
                                                                                                     for v in rq["virtualMachines"]], "startTimeUtc": rq["startTimeUtc"], "requestor": rq["requestor"],
                                                           "justification": rq.get("justification")} for rq in rec.get("_requests") or []],
                           "provisioningState": "Succeeded"}}


def jit(state, method, sub, rg, chain, payload):
    """``chain`` after providers/Microsoft.Security: jitNetworkAccessPolicies[/name[/initiate]] or locations/{loc}/jitNetworkAccessPolicies[/name[/initiate]]."""
    low = [c.lower() for c in chain]
    loc = "centralus"
    if low[0] == "locations":
        loc, rest = chain[1], chain[3:]
    else:
        rest = chain[1:]
    sweep(state, sub)
    scope = f"/subscriptions/{sub}" + (f"/resourceGroups/{rg}" if rg else "")
    if not rest:
        if method != "GET":
            return _err(405, "MethodNotAllowed", "Use GET to list, PUT .../jitNetworkAccessPolicies/{name} to create.")
        pols = [p for p in jit_policies(state, sub) if rg is None or (p.get("_rg") or "").lower() == rg.lower()]
        if low[0] == "locations":
            pols = [p for p in pols if str(p.get("location")).lower() == loc.lower()]
        return _ok({"value": [_jit_view(sub, p.get("_rg"), p.get("location"), p) for p in pols]})
    name = rest[0]
    if rg is None:
        return _err(400, "InvalidRequest", "A JIT policy lives under a resource group: .../resourceGroups/{rg}/providers/Microsoft.Security/locations/{loc}/jitNetworkAccessPolicies/{name}.")
    key = f"{scope}/providers/{NS}/locations/{loc}/jitNetworkAccessPolicies/{name}".lower()
    rec = state.get(key)
    if len(rest) == 2:
        if rest[1].lower() != "initiate" or method != "POST":
            return _err(404, "NotFound", "Use POST .../initiate.")
        return _initiate(state, sub, rec, payload)
    if method == "GET":
        return _ok(_jit_view(sub, rg, loc, rec)) if rec else _err(404, "ResourceNotFound", f"JIT policy '{name}' was not found.")
    if method == "DELETE":
        if rec:
            _jit_teardown(state, rec)
            state.pop(key)
        return _ok(None, 200 if rec else 204)
    if method not in ("PUT", "PATCH"):
        return _err(405, "MethodNotAllowed", f"{method} not allowed.")
    if not sec.plan_on(state, sub, "VirtualMachines"):
        return _err(403, "JitNetworkAccessPolicyNotAllowed", "Just-in-time VM access requires the Defender for Servers plan (pricings/VirtualMachines = Standard).")
    vms = ((payload or {}).get("properties") or {}).get("virtualMachines")
    if not isinstance(vms, list) or not vms:
        return _err(400, "InvalidInputJson", "properties.virtualMachines must be a non-empty array.")
    new_vms, seen = [], set()
    for v in vms:
        vm = state.get(str(v.get("id") or "").lower())
        if vm is None or _id_type(vm) != _VM:
            return _err(404, "ResourceNotFound", f"The virtual machine '{v.get('id')}' was not found.")
        if str(v["id"]).lower() in seen:
            return _err(400, "InvalidInputJson", f"The virtual machine '{v['id']}' is listed twice.")
        seen.add(str(v["id"]).lower())
        if _vm_nsg(state, vm)[1] is None:
            return _err(400, "JitNoNetworkSecurityGroup", f"The VM '{vm.get('name')}' has no network security group on its NIC or subnet; JIT needs one to place its rules.")
        ports = []
        for pt in v.get("ports") or []:
            n = pt.get("number")
            if not isinstance(n, int) or not 1 <= n <= 65535:
                return _err(400, "InvalidInputJson", "ports[].number must be an integer 1-65535.")
            if pt.get("protocol", "*") not in ("TCP", "UDP", "*"):
                return _err(400, "InvalidInputJson", "ports[].protocol must be TCP, UDP or *.")
            d = _dur_seconds(pt.get("maxRequestAccessDuration") or "PT3H")
            if d is None or not 300 <= d <= 86400:
                return _err(400, "InvalidInputJson", "ports[].maxRequestAccessDuration must be an ISO 8601 duration between PT5M and P1D.")
            if not (pt.get("allowedSourceAddressPrefix") or pt.get("allowedSourceAddressPrefixes")):
                return _err(400, "InvalidInputJson", "ports[] needs allowedSourceAddressPrefix ('*' or an address / CIDR) or allowedSourceAddressPrefixes.")
            ports.append(_port_spec(pt))
        if not ports:
            return _err(400, "InvalidInputJson", "Every virtualMachines[] entry needs at least one port.")
        new_vms.append({"id": v["id"], "ports": ports})
    if rec:
        _jit_teardown(state, rec)
    rec = {"id": f"{scope}/providers/{NS}/locations/{loc}/jitNetworkAccessPolicies/{name}", "name": name, "location": loc, "kind": (payload or {}).get("kind") or "Basic",
           "properties": {"virtualMachines": new_vms}, "_type": JIT_TYPE, "_sub": sub, "_rg": rg, "_requests": (rec or {}).get("_requests") or []}
    state[key] = rec
    for v in new_vms:                     # enabling JIT: a Deny rule per port on the VM's NSG
        _k, nsg = _vm_nsg(state, state[v["id"].lower()])
        for pt in v["ports"]:
            _nsg_add(nsg, {"name": _jit_rule_name(name, v["id"], pt["number"], "deny"), "properties": {
                "direction": "Inbound", "access": "Deny", "priority": 100 + (pt["number"] % 50), "protocol": "*", "sourceAddressPrefix": "*", "sourcePortRange": "*",
                "destinationAddressPrefix": "*", "destinationPortRange": str(pt["number"]), "description": "Vyomi JIT: closed until a request is approved"}})
    return _ok(_jit_view(sub, rg, loc, rec), 200)


def _jit_teardown(state, rec):
    for v in rec["properties"]["virtualMachines"]:
        vm = state.get(str(v["id"]).lower())
        _k, nsg = _vm_nsg(state, vm) if vm else (None, None)
        if nsg is not None:
            _nsg_drop(state, nsg, f"SecurityCenter-JITRule-{uuid.uuid5(sec._UUID_NS, rec['name'] + str(v['id']).lower())!s:.8}-")


def _src_ok(src, allowed):
    import ipaddress
    try:
        return ipaddress.ip_network(src, strict=False).subnet_of(ipaddress.ip_network(allowed, strict=False))
    except (ValueError, TypeError):
        return src == allowed


def _initiate(state, sub, rec, payload):
    if rec is None:
        return _err(404, "ResourceNotFound", "The JIT policy was not found.")
    body = payload or {}
    reqs = body.get("virtualMachines")
    if not isinstance(reqs, list) or not reqs:
        return _err(400, "InvalidInputJson", "virtualMachines must be a non-empty array of {id, ports:[{number, duration?, allowedSourceAddressPrefix}]}.")
    now = datetime.datetime.now(datetime.timezone.utc)
    result, pending = [], []
    for rv in reqs:
        pv = next((v for v in rec["properties"]["virtualMachines"] if str(v["id"]).lower() == str(rv.get("id")).lower()), None)
        if pv is None:
            return _err(400, "InvalidInputJson", f"The VM '{rv.get('id')}' is not part of this JIT policy.")
        ports = []
        for pt in rv.get("ports") or []:
            pol = next((x for x in pv["ports"] if x["number"] == pt.get("number")), None)
            if pol is None:
                return _err(400, "InvalidInputJson", f"Port {pt.get('number')} is not allowed by the JIT policy.")
            max_s = _dur_seconds(pol["maxRequestAccessDuration"])
            want = _dur_seconds(pt.get("duration")) if pt.get("duration") else max_s
            if want is None or want > max_s:
                return _err(400, "InvalidInputJson", f"Requested duration exceeds maxRequestAccessDuration {pol['maxRequestAccessDuration']}.")
            src = pt.get("allowedSourceAddressPrefix") or (pt.get("allowedSourceAddressPrefixes") or [None])[0]
            allowed = [pol.get("allowedSourceAddressPrefix")] + list(pol.get("allowedSourceAddressPrefixes") or [])
            if not src or ("*" not in allowed and not any(_src_ok(src, a) for a in allowed if a)):
                return _err(400, "InvalidInputJson", f"Source '{src}' is not permitted by the policy for port {pt['number']} (allowed: {', '.join(str(a) for a in allowed if a)}).")
            end = (now + datetime.timedelta(seconds=want)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            rname = _jit_rule_name(rec["name"], str(rv["id"]), pt["number"], "allow-" + uuid.uuid4().hex[:4])
            ports.append({"number": pt["number"], "allowedSourceAddressPrefix": src, "endTimeUtc": end, "status": "Initiated", "statusReason": "UserRequested",
                          "mappedPort": pt["number"], "_rule": rname})
            pending.append((rv["id"], pt["number"], src, rname))
        result.append({"id": rv["id"], "ports": ports})
    for vid, port, src, rname in pending:
        _k, nsg = _vm_nsg(state, state[str(vid).lower()])
        _nsg_add(nsg, {"name": rname, "properties": {"direction": "Inbound", "access": "Allow", "priority": 90 + (port % 10), "protocol": "*", "sourceAddressPrefix": src,
                                                     "sourcePortRange": "*", "destinationAddressPrefix": "*", "destinationPortRange": str(port),
                                                     "description": "Vyomi JIT: time-boxed access"}})
    rec.setdefault("_requests", []).append({"virtualMachines": result, "startTimeUtc": now.strftime("%Y-%m-%dT%H:%M:%S.%fZ"), "requestor": "admin@vyomi.local",
                                            "justification": body.get("justification")})
    return _ok({"id": rec["id"] + "/initiate", "name": "initiate", "startTimeUtc": rec["_requests"][-1]["startTimeUtc"], "requestor": "admin@vyomi.local",
                "virtualMachines": [{"id": v["id"], "ports": [{k: x for k, x in p.items() if not k.startswith("_")} for p in v["ports"]]} for v in result],
                "vyomiNote": "Expiry is applied the next time a Microsoft.Security API is called (no timer)."}, 202)


# ── adaptive network hardening (STUB) ──────────────────────────────────────────────────────────
def adaptive(state, method, sub, chain, payload, scope_rid):
    vm = state.get(str(scope_rid or "").lower())
    if vm is None or _id_type(vm) != _VM:
        return _err(400, "InvalidResourceType", "adaptiveNetworkHardenings is a child of a virtual machine.")
    k, nsg = _vm_nsg(state, vm)
    ex = _mgmt_exposed(state, vm) if nsg is not None else []
    rules = [{"name": f"vyomi-restrict-{p}", "direction": "Inbound", "destinationPort": p, "protocols": ["TCP"], "ipAddresses": []} for p, _, _ in ex]
    base = f"{scope_rid}/providers/{NS}/adaptiveNetworkHardenings/default"
    enforced = (vm.get("_anh") or {}).get("enforced")
    view = {"id": base, "name": "default", "type": f"{NS}/adaptiveNetworkHardenings", "properties": {
        "rulesStatus": "Enforced" if enforced else ("Recommended" if rules else "NotRecommended"), "rules": rules,
        "effectiveNetworkSecurityGroups": [{"networkInterface": None, "networkSecurityGroups": [nsg.get("id") or k] if nsg else []}],
        "vyomiNote": "STUB: Vyomi has no flow-log traffic, so no allowed ranges are learned; the recommended rules list the internet-open management ports to restrict."}}
    if len(chain) == 1:
        return _ok({"value": [view]}) if method == "GET" else _err(405, "MethodNotAllowed", "Use GET.")
    if chain[1].lower() != "default":
        return _err(404, "NotFound", "The only adaptiveNetworkHardenings name is 'default'.")
    if len(chain) == 2:
        return _ok(view) if method == "GET" else _err(405, "MethodNotAllowed", "Use GET or POST .../enforce.")
    if chain[2].lower() == "enforce" and method == "POST":
        if not rules:
            return _err(400, "NoRecommendation", "There is no adaptive network hardening recommendation for this VM.")
        vm["_anh"] = {"enforced": True, "request": payload or {}, "at": _now()}
        return _ok(None, 202)
    return _err(404, "NotFound", "Use POST .../enforce.")


# ── dispatch hook ──────────────────────────────────────────────────────────────────────────────
def dispatch(state, method, sub, rg, chain, payload, query, scope_rid, ctx):
    """-> response or None when the path is not owned by this module."""
    low = [c.lower() for c in chain]
    head = low[0]
    if head == "autoprovisioningsettings":
        return auto_provisioning(state, method, sub, chain[1:], payload)
    if head == "jitnetworkaccesspolicies" or (head == "locations" and len(low) >= 3 and low[2] == "jitnetworkaccesspolicies"):
        return jit(state, method, sub, rg, chain, payload)
    if head == "regulatorycompliancestandards":
        return regulatory(state, sub, method, chain, ctx or {}, (ctx or {}).get("find_def") or (lambda i: None))
    if head == "adaptivenetworkhardenings":
        return adaptive(state, method, sub, chain, payload, scope_rid)
    return None
