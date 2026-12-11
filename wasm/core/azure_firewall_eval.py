# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""Azure Firewall rule EVALUATION (substrate-independent, pure Python, Pyodide-loadable).

Answers what an Azure Firewall would do with one connection, from the ARM state of the firewall, its Firewall
Policy (+ base-policy chain) and rule collection groups (or the firewall's classic rule collections):

  processing order  DNAT  ->  Network  ->  Application   (each by rule-collection-group priority, then rule-
                    collection priority; first matching rule decides; no match = implicit Deny)
  network rule      ipProtocols (TCP/UDP/ICMP/Any), sourceAddresses (IP/CIDR/range/*), destinationAddresses (IP/CIDR/*),
                    destinationFqdns, destinationPorts (n, a-b, *)
  application rule  protocols (Http/Https/Mssql + port), targetFqdns (exact / leading wildcard / *), sourceAddresses;
                    FQDN tags / web categories / URL filtering are not evaluated (rule is skipped and reported)
  DNAT rule         matches destination (the firewall public IP) + port -> reports the translated address/port

Also modelled (grade C: built from the documented semantics, not differential-tested against a real firewall):
  threat intelligence  mode Off / Alert / Deny from the policy (else the firewall) ``threatIntelMode``; checked BEFORE every rule;
                    indicators = Microsoft's documented test FQDN + the request's ``threatIntelIndicators`` + any
                    ``Microsoft.Network/firewallPolicies`` ``properties.threatIntelWhitelist`` (fqdns / ipAddresses) is honoured as an
                    allow-list; Alert records an alert and continues, Deny stops (Basic tier is alert-only)
  IP Groups         source/destinationIpGroups resolve to ``Microsoft.Network/ipGroups`` ``properties.ipAddresses``
  FQDN tags         a built-in table of the common tags (WindowsUpdate, AzureBackup, AzureKubernetesService, Windows365, ...)
  TLS inspection    an application rule with ``terminateTLS`` on a Premium policy that has ``transportSecurity.certificateAuthority``
                    reports ``tlsInspected`` (no decryption happens; there is no packet)
Not modelled: IDPS signatures, web categories / URL filtering (rule skipped and reported), forced-tunnelling, SNAT. The firewall is
NOT inserted into UDR/netsim routing: this is an evaluator over the rule base, exposed as the simulator actions
POST .../azureFirewalls/{fw}/evaluate and POST .../firewallPolicies/{policy}/evaluate.
"""
from __future__ import annotations

import ipaddress

POLICY = "microsoft.network/firewallpolicies"
RCG = "microsoft.network/firewallpolicies/rulecollectiongroups"


def _addr_match(rule_list, ip: str) -> bool:
    for r in rule_list or []:
        r = str(r).strip()
        if r == "*":
            return True
        try:
            a = ipaddress.ip_address(ip)
            if "/" in r:
                if a in ipaddress.ip_network(r, strict=False):
                    return True
            elif "-" in r:
                lo, hi = (ipaddress.ip_address(x.strip()) for x in r.split("-", 1))
                if lo <= a <= hi:
                    return True
            elif a == ipaddress.ip_address(r):
                return True
        except ValueError:
            continue
    return False


def _port_match(ports, port) -> bool:
    for p in ports or []:
        p = str(p).strip()
        if p == "*":
            return True
        if port is None:
            continue
        if "-" in p:
            lo, hi = p.split("-", 1)
            if lo.isdigit() and hi.isdigit() and int(lo) <= int(port) <= int(hi):
                return True
        elif p.isdigit() and int(p) == int(port):
            return True
    return False


def _fqdn_match(patterns, fqdn: str) -> bool:
    f = (fqdn or "").lower().rstrip(".")
    for p in patterns or []:
        p = str(p).lower()
        if p == "*" or (f and (p == f or (p.startswith("*.") and f.endswith(p[1:])) or (p.startswith("*") and f.endswith(p[1:])))):
            return True
    return False


# Representative members only (the real tags list hundreds of FQDNs and Microsoft changes them); grade C.
FQDN_TAGS = {
    "windowsupdate": ["*.windowsupdate.com", "*.update.microsoft.com", "*.delivery.mp.microsoft.com", "download.windowsupdate.com"],
    "windowsvirtualdesktop": ["*.wvd.microsoft.com", "rdweb.wvd.microsoft.com", "*.servicebus.windows.net", "gcs.prod.monitoring.core.windows.net"],
    "azurebackup": ["*.backup.windowsazure.com", "*.blob.core.windows.net", "*.queue.core.windows.net"],
    "azurekubernetesservice": ["*.hcp.*.azmk8s.io", "mcr.microsoft.com", "*.data.mcr.microsoft.com", "management.azure.com", "login.microsoftonline.com", "packages.microsoft.com", "acs-mirror.azureedge.net"],
    "windows365": ["*.manage.microsoft.com", "*.cloudpc.microsoft.com", "login.microsoftonline.com"],
    "microsoftactiveprotectionservice": ["*.wdcp.microsoft.com", "*.wdcpalt.microsoft.com", "*.wd.microsoft.com"],
    "hdinsight": ["*.hdinsight.net", "login.windows.net", "management.azure.com"],
    "appserviceenvironment": ["*.management.azure.com", "*.update.microsoft.com", "*.blob.core.windows.net"],
    "office365": ["*.office.com", "*.office365.com", "outlook.office365.com", "*.microsoftonline.com"],
}
# Microsoft's documented threat-intelligence test indicator (Azure Firewall threat intelligence how-to).
TI_TEST_FQDNS = ["testmaliciousdomain.eastus.cloudapp.azure.com"]


def _fqdn_tag_match(tags, fqdn: str) -> bool:
    for t in tags or []:
        pats = FQDN_TAGS.get(str(t).lower())
        if pats and _fqdn_match(pats, fqdn):
            return True
    return False


def _ip_group_addrs(state: dict, group_ids) -> list:
    out: list = []
    for gid in group_ids or []:
        g = state.get(str(gid).lower()) or {}
        out += list((g.get("properties") or {}).get("ipAddresses") or [])
    return out


def _fw_props(state: dict, fw: dict):
    """(policy chain head properties, tier, threat-intel mode, allow-list, TLS CA configured)."""
    props = fw.get("properties") or {}
    ref = props.get("firewallPolicy")
    pid = (ref.get("id") if isinstance(ref, dict) else ref) or ""
    pol = state.get(pid.lower()) if pid else None
    pp = (pol or {}).get("properties") or {}
    tier = str((pp.get("sku") or {}).get("tier") or (props.get("sku") or {}).get("tier") or "Standard")
    mode = str(pp.get("threatIntelMode") or props.get("threatIntelMode") or "Alert")
    return pp, tier, mode


def _collect(state: dict, fw: dict):
    """-> (list of (rcg_priority, rcg_name, collection dict), skipped notes). Classic rules become one pseudo group."""
    props = fw.get("properties") or {}
    out, notes = [], []
    pol_ref = (props.get("firewallPolicy") or {}).get("id") if isinstance(props.get("firewallPolicy"), dict) else props.get("firewallPolicy")
    seen = set()
    chain = []
    while pol_ref and pol_ref.lower() not in seen:
        seen.add(pol_ref.lower())
        pol = state.get(pol_ref.lower())
        if pol is None or (pol.get("_type") or "").lower() != POLICY:
            break
        chain.append(pol)
        bp = (pol.get("properties") or {}).get("basePolicy")
        pol_ref = (bp.get("id") if isinstance(bp, dict) else bp) or ""
    for depth, pol in enumerate(reversed(chain)):          # base policy first: its rules are evaluated before the child's
        for g in state.values():
            if (g.get("_type") or "").lower() == RCG and (g.get("id") or "").lower().startswith(pol["id"].lower() + "/"):
                gp = g.get("properties") or {}
                for c in gp.get("ruleCollections") or []:
                    out.append(((depth, gp.get("priority", 65000)), g.get("name", ""), c))
    for kind, key in (("FirewallPolicyNatRuleCollection", "natRuleCollections"), ("FirewallPolicyFilterRuleCollection:network", "networkRuleCollections"),
                      ("FirewallPolicyFilterRuleCollection:application", "applicationRuleCollections")):
        for c in props.get(key) or []:
            cp = c.get("properties") or c
            action = (cp.get("action") or {}).get("type", "Deny")
            if key == "natRuleCollections":
                out.append(((-1, 0), "classic", {"ruleCollectionType": "FirewallPolicyNatRuleCollection", "name": c.get("name"), "priority": cp.get("priority", 65000),
                                                  "action": {"type": "Dnat"}, "rules": [{"ruleType": "NatRule", "name": r.get("name"), "ipProtocols": r.get("protocols"),
                                                  "sourceAddresses": r.get("sourceAddresses"), "destinationAddresses": r.get("destinationAddresses"),
                                                  "destinationPorts": r.get("destinationPorts"), "translatedAddress": r.get("translatedAddress"),
                                                  "translatedPort": r.get("translatedPort")} for r in cp.get("rules") or []]}))
            elif key == "networkRuleCollections":
                out.append(((-1, 0), "classic", {"ruleCollectionType": "FirewallPolicyFilterRuleCollection", "name": c.get("name"), "priority": cp.get("priority", 65000),
                                                  "action": {"type": action}, "rules": [dict(r, ruleType="NetworkRule", ipProtocols=r.get("protocols")) for r in cp.get("rules") or []]}))
            else:
                out.append(((-1, 0), "classic", {"ruleCollectionType": "FirewallPolicyFilterRuleCollection", "name": c.get("name"), "priority": cp.get("priority", 65000),
                                                  "action": {"type": action}, "rules": [dict(r, ruleType="ApplicationRule", protocols=[{"protocolType": p.get("protocolType"), "port": p.get("port")} for p in r.get("protocols") or []])
                                                                                          for r in cp.get("rules") or []]}))
    return out, notes


def _proto_ok(rule_protos, proto: str) -> bool:
    ps = {str(p).lower() for p in rule_protos or []}
    return not ps or "any" in ps or proto.lower() in ps


def evaluate(state: dict, firewall_id: str, req: dict) -> dict:
    fw = state.get(firewall_id.lower())
    if fw is None:
        return {"error": "firewall not found"}
    proto = str(req.get("protocol") or "TCP")
    src = str(req.get("sourceAddress") or "")
    dst = str(req.get("destinationAddress") or "")
    fqdn = str(req.get("destinationFqdn") or "")
    port = req.get("destinationPort")
    port = int(port) if str(port).isdigit() else None
    colls, notes = _collect(state, fw)
    colls.sort(key=lambda x: (x[0][0], x[0][1], x[2].get("priority", 65000)))
    pp, tier, ti_mode = _fw_props(state, fw)
    alerts: list = []

    def done(action, group, coll, rule, typ, **kw):
        return {"action": action, "ruleType": typ, "ruleCollectionGroup": group, "ruleCollection": coll, "rule": rule, "notes": notes, "alerts": alerts, **kw}

    # 0. threat intelligence runs before every rule
    mode = ti_mode.lower()
    if mode in ("alert", "deny"):
        wl = pp.get("threatIntelWhitelist") or {}
        allowed = _fqdn_match(wl.get("fqdns"), fqdn) if fqdn and wl.get("fqdns") else False
        allowed = allowed or (bool(dst) and _addr_match(wl.get("ipAddresses"), dst))
        hits = [i for i in list(TI_TEST_FQDNS) + [str(x) for x in req.get("threatIntelIndicators") or []]
                if (fqdn and _fqdn_match([i], fqdn)) or (dst and _addr_match([i], dst))]
        if hits and not allowed:
            alerts.append({"type": "ThreatIntel", "indicator": hits[0], "mode": ti_mode})
            if mode == "deny" and tier.lower() != "basic":
                return done("Deny", None, None, None, "ThreatIntel", reason=f"destination matches threat-intelligence indicator {hits[0]}")
            if mode == "deny":
                notes.append("Basic tier threat intelligence is alert-only; Deny mode is not applied")

    # 1. DNAT
    for _prio, g, c in colls:
        if c.get("ruleCollectionType") != "FirewallPolicyNatRuleCollection":
            continue
        for r in c.get("rules") or []:
            if _proto_ok(r.get("ipProtocols"), proto) and _addr_match(r.get("sourceAddresses"), src) and _addr_match(r.get("destinationAddresses"), dst) and _port_match(r.get("destinationPorts"), port):
                return done("Dnat", g, c.get("name"), r.get("name"), "NatRule", translatedAddress=r.get("translatedAddress"), translatedPort=r.get("translatedPort"))
    # 2. network rules, 3. application rules
    for want in ("NetworkRule", "ApplicationRule"):
        for _prio, g, c in colls:
            if c.get("ruleCollectionType") != "FirewallPolicyFilterRuleCollection":
                continue
            act = (c.get("action") or {}).get("type", "Deny")
            for r in c.get("rules") or []:
                if r.get("ruleType") != want:
                    continue
                srcs = list(r.get("sourceAddresses") or []) + _ip_group_addrs(state, r.get("sourceIpGroups"))
                if want == "NetworkRule":
                    if not (_proto_ok(r.get("ipProtocols"), proto) and _addr_match(srcs, src) and _port_match(r.get("destinationPorts"), port)):
                        continue
                    if r.get("destinationFqdns"):
                        if not _fqdn_match(r["destinationFqdns"], fqdn):
                            continue
                    elif not _addr_match(list(r.get("destinationAddresses") or []) + _ip_group_addrs(state, r.get("destinationIpGroups")), dst):
                        continue
                    return done(act, g, c.get("name"), r.get("name"), "NetworkRule")
                if r.get("webCategories"):
                    notes.append(f"rule {r.get('name')}: web categories / URL filtering are not evaluated; skipped")
                    continue
                if proto.lower() not in ("http", "https", "mssql") or not _addr_match(srcs, src):
                    continue
                if not any(str(p.get("protocolType", "")).lower() == proto.lower() and (p.get("port") in (None, port)) for p in r.get("protocols") or []):
                    continue
                if _fqdn_match(r.get("targetFqdns"), fqdn) or _fqdn_tag_match(r.get("fqdnTags"), fqdn):
                    extra = {}
                    if r.get("terminateTLS") and proto.lower() == "https":
                        ca = (pp.get("transportSecurity") or {}).get("certificateAuthority")
                        extra["tlsInspected"] = bool(ca) and tier.lower() == "premium"
                        if not extra["tlsInspected"]:
                            notes.append(f"rule {r.get('name')}: terminateTLS needs a Premium policy with transportSecurity.certificateAuthority; traffic is not inspected")
                    return done(act, g, c.get("name"), r.get("name"), "ApplicationRule", **extra)
    return done("Deny", None, None, None, "Default", reason="no rule matched: Azure Firewall denies by default")


def evaluate_policy(state: dict, policy_id: str, req: dict) -> dict:
    """Vyomi extension: evaluate a sample flow against a firewall POLICY (and its base-policy chain) without a firewall."""
    pol = state.get(policy_id.lower())
    if pol is None or (pol.get("_type") or "").lower() != POLICY:
        return {"error": "firewall policy not found"}
    probe = {"id": "(policy-probe)", "properties": {"firewallPolicy": {"id": pol["id"]}}}
    key = "\x00probe"
    state[key] = probe
    try:
        return evaluate(state, key, req)
    finally:
        state.pop(key, None)
