"""Azure security behaviour engines (grade C, offline, unit level): Firewall policy evaluation extras (threat intel, IP groups, FQDN tags,
TLS inspection, policy-level evaluate), Microsoft Sentinel (onboarding, analytics rules over the audit feed / ingested rows, incidents, watchlists,
connectors, KQL subset), DDoS plan protection state and private endpoint DNS zone groups.
Run: PYTHONPATH=. python3 tests/conformance/test_azure_security_behavior.py"""
import datetime

from core.azure_arm_core import AzureArm, DEFAULT_SUBSCRIPTION as SUB
from core import azure_sentinel_core as sen

RG = f"/subscriptions/{SUB}/resourceGroups/sec-rg"
N = f"{RG}/providers/Microsoft.Network"
WS = f"{RG}/providers/Microsoft.OperationalInsights/workspaces/law1"
SI = f"{WS}/providers/Microsoft.SecurityInsights"
Q = {"api-version": "2023-11-01"}
QS = {"api-version": "2023-02-01"}


def _check(n, c, extra=""):
    if not c:
        raise AssertionError(f"{n} {extra}")
    print("  ok ", n)


def firewall(a):
    put = lambda p, b, q=Q: a.handle("PUT", p, q, b)
    post = lambda p, b: a.handle("POST", p, Q, b)
    vid = f"{N}/virtualNetworks/v1"
    put(vid, {"location": "eastus", "properties": {"addressSpace": {"addressPrefixes": ["10.0.0.0/16"]},
        "subnets": [{"name": "AzureFirewallSubnet", "properties": {"addressPrefix": "10.0.2.0/26"}}]}})
    put(f"{N}/ipGroups/corp", {"location": "eastus", "properties": {"ipAddresses": ["10.9.0.0/16", "192.168.5.4"]}})
    r = put(f"{N}/firewallPolicies/prem", {"location": "eastus", "properties": {"sku": {"tier": "Premium"}, "threatIntelMode": "Deny",
            "transportSecurity": {"certificateAuthority": {"name": "ca", "keyVaultSecretId": "https://kv.vault.azure.net/secrets/ca"}},
            "threatIntelWhitelist": {"fqdns": ["allowed.example.com"], "ipAddresses": []}}})
    _check("premium policy created", r["status"] in (200, 201), r)
    app = lambda name, **kw: {"ruleType": "ApplicationRule", "name": name, "sourceAddresses": ["10.0.0.0/16"], "protocols": [{"protocolType": "Https", "port": 443}], **kw}
    coll = lambda name, prio, act, rules: {"ruleCollectionType": "FirewallPolicyFilterRuleCollection", "name": name, "priority": prio, "action": {"type": act}, "rules": rules}
    r = put(f"{N}/firewallPolicies/prem/ruleCollectionGroups/g", {"properties": {"priority": 100, "ruleCollections": [
        coll("apps", 100, "Allow", [app("wu", fqdnTags=["WindowsUpdate"]), app("tls", targetFqdns=["*.contoso.com"], terminateTLS=True),
                                     app("any", targetFqdns=["*"], sourceAddresses=[], sourceIpGroups=[f"{N}/ipGroups/corp"])]),
        coll("net", 200, "Allow", [{"ruleType": "NetworkRule", "name": "grp", "ipProtocols": ["TCP"], "sourceIpGroups": [f"{N}/ipGroups/corp"],
                                    "destinationAddresses": ["*"], "destinationPorts": ["53"]}])]}})
    _check("rule collection group with IP group / FQDN tag created", r["status"] in (200, 201), r)
    ev = lambda **b: post(f"{N}/firewallPolicies/prem/evaluate", b)["body"]
    o = ev(protocol="Https", sourceAddress="10.0.1.4", destinationFqdn="testmaliciousdomain.eastus.cloudapp.azure.com", destinationPort=443)
    _check("threat intel Deny blocks before any Allow rule", o["action"] == "Deny" and o["ruleType"] == "ThreatIntel" and o["alerts"], o)
    o = ev(protocol="Https", sourceAddress="10.0.1.4", destinationFqdn="download.windowsupdate.com", destinationPort=443)
    _check("FQDN tag rule allows", o["action"] == "Allow" and o["rule"] == "wu", o)
    o = ev(protocol="Https", sourceAddress="10.0.1.4", destinationFqdn="app.contoso.com", destinationPort=443)
    _check("terminateTLS on Premium with a CA reports tlsInspected", o["rule"] == "tls" and o.get("tlsInspected") is True, o)
    o = ev(protocol="Https", sourceAddress="10.9.4.4", destinationFqdn="x.other.org", destinationPort=443)
    _check("source IP group resolved in an application rule", o["action"] == "Allow" and o["rule"] == "any", o)
    o = ev(protocol="TCP", sourceAddress="192.168.5.4", destinationAddress="8.8.8.8", destinationPort=53)
    _check("source IP group resolved in a network rule", o["action"] == "Allow" and o["rule"] == "grp", o)
    o = ev(protocol="TCP", sourceAddress="172.16.0.1", destinationAddress="8.8.8.8", destinationPort=53)
    _check("outside the IP group -> default deny", o["action"] == "Deny" and o["ruleType"] == "Default", o)
    o = ev(protocol="Https", sourceAddress="10.0.1.4", destinationFqdn="testmaliciousdomain.eastus.cloudapp.azure.com", destinationPort=443, threatIntelIndicators=[])
    put(f"{N}/firewallPolicies/alert", {"location": "eastus", "properties": {"sku": {"tier": "Standard"}, "threatIntelMode": "Alert"}})
    put(f"{N}/firewallPolicies/alert/ruleCollectionGroups/g", {"properties": {"priority": 100, "ruleCollections": [
        coll("all", 100, "Allow", [app("any", targetFqdns=["*"])])]}})
    o = post(f"{N}/firewallPolicies/alert/evaluate", dict(protocol="Https", sourceAddress="10.0.1.4", destinationFqdn="testmaliciousdomain.eastus.cloudapp.azure.com", destinationPort=443))["body"]
    _check("Alert mode records the alert and continues to the rules", o["action"] == "Allow" and o["alerts"], o)


def ddos_pe(a):
    put = lambda p, b, q=Q: a.handle("PUT", p, q, b)
    get = lambda p: a.handle("GET", p, Q, None)
    r = put(f"{N}/ddosProtectionPlans/plan1", {"location": "eastus", "properties": {}})
    _check("ddos plan created", r["status"] in (200, 201), r)
    plan = f"{N}/ddosProtectionPlans/plan1"
    vid = f"{N}/virtualNetworks/dv"
    put(vid, {"location": "eastus", "properties": {"addressSpace": {"addressPrefixes": ["10.5.0.0/16"]}, "enableDdosProtection": True, "ddosProtectionPlan": {"id": plan},
              "subnets": [{"name": "s", "properties": {"addressPrefix": "10.5.1.0/24"}}]}})
    r = put(f"{N}/publicIPAddresses/pip1", {"location": "eastus", "sku": {"name": "Standard"}, "properties": {"publicIPAllocationMethod": "Static",
            "ddosSettings": {"protectionMode": "Enabled", "ddosProtectionPlan": {"id": plan}}}})
    _check("public IP with ddosSettings accepted", r["status"] in (200, 201), r)
    r = put(f"{N}/publicIPAddresses/pip2", {"location": "eastus", "sku": {"name": "Standard"}, "properties": {"publicIPAllocationMethod": "Static", "ddosSettings": {"protectionMode": "Bogus"}}})
    _check("bad protectionMode rejected", r["status"] == 400, r)
    r = put(f"{N}/publicIPAddresses/pip3", {"location": "eastus", "sku": {"name": "Standard"}, "properties": {"publicIPAllocationMethod": "Static",
            "ddosSettings": {"protectionMode": "Enabled", "ddosProtectionPlan": {"id": plan + "x"}}}})
    _check("unknown plan on a public IP rejected", r["status"] == 400, r)
    b = get(plan)["body"]
    _check("plan lists protected vnet and public IP", len(b["properties"]["virtualNetworks"]) == 1 and len(b["properties"]["publicIPAddresses"]) == 1, b)
    st = get(f"{plan}/vyomiProtectionState")["body"]
    _check("protection state: both Protected", st["virtualNetworks"][0]["protectionState"] == "Protected" and st["publicIPAddresses"][0]["protectionState"] == "Protected", st)
    put(vid, {"location": "eastus", "properties": {"addressSpace": {"addressPrefixes": ["10.5.0.0/16"]}, "enableDdosProtection": False, "ddosProtectionPlan": {"id": plan},
              "subnets": [{"name": "s", "properties": {"addressPrefix": "10.5.1.0/24"}}]}})
    st = get(f"{plan}/vyomiProtectionState")["body"]
    _check("disabling flips the vnet to NotProtected", st["virtualNetworks"][0]["protectionState"] == "NotProtected", st)
    # private endpoint DNS zone group
    put(f"{N}/virtualNetworks/pv", {"location": "eastus", "properties": {"addressSpace": {"addressPrefixes": ["10.6.0.0/16"]}, "subnets": [{"name": "pe", "properties": {"addressPrefix": "10.6.1.0/24"}}]}})
    sa = f"/subscriptions/{SUB}/resourceGroups/sec-rg/providers/Microsoft.Storage/storageAccounts/secsa1"
    r = a.handle("PUT", sa, {"api-version": "2023-01-01"}, {"location": "eastus", "sku": {"name": "Standard_LRS"}, "kind": "StorageV2"})
    _check("storage account created", r["status"] in (200, 201, 202), r)
    pe = f"{N}/privateEndpoints/pe1"
    r = put(pe, {"location": "eastus", "properties": {"subnet": {"id": f"{N}/virtualNetworks/pv/subnets/pe"},
             "manualPrivateLinkServiceConnections": [{"name": "c", "properties": {"privateLinkServiceId": sa, "groupIds": ["blob"], "requestMessage": "pls"}}]}})
    _check("private endpoint created (manual => Pending)", r["status"] in (200, 201), r)
    conn = r["body"]["properties"]["manualPrivateLinkServiceConnections"][0]["properties"]["privateLinkServiceConnectionState"]["status"]
    _check("manual connection is Pending", conn == "Pending", conn)
    zone = f"{RG}/providers/Microsoft.Network/privateDnsZones/privatelink.blob.core.windows.net"
    r = put(f"{pe}/privateDnsZoneGroups/default", {"properties": {"privateDnsZoneConfigs": [{"name": "blob", "properties": {"privateDnsZoneId": zone}}]}})
    _check("zone group created", r["status"] in (200, 201), r)
    rs = r["body"]["properties"]["privateDnsZoneConfigs"][0]["properties"]["recordSets"]
    _check("zone group derives the A record from customDnsConfigs", rs and rs[0]["recordSetName"] == "secsa1" and rs[0]["ipAddresses"], r["body"])
    r = put(f"{pe}/privateDnsZoneGroups/bad", {"properties": {"privateDnsZoneConfigs": [{"name": "x", "properties": {"privateDnsZoneId": "/subscriptions/x/resourceGroups/g/providers/Microsoft.Storage/storageAccounts/s"}}]}})
    _check("non private-DNS-zone id rejected", r["status"] == 400, r)
    r = a.handle("DELETE", pe, Q, None)
    _check("delete PE also removes its zone groups", a.state.get((pe + "/privateDnsZoneGroups/default").lower()) is None, r)


def sentinel(a):
    put = lambda p, b, q=QS: a.handle("PUT", p, q, b)
    get = lambda p, q=QS: a.handle("GET", p, q, None)
    post = lambda p, b=None, q=QS: a.handle("POST", p, q, b or {})
    a.handle("PUT", WS, {"api-version": "2022-10-01"}, {"location": "eastus", "properties": {"sku": {"name": "PerGB2018"}}})
    r = put(f"{SI}/alertRules/r0", {"kind": "Scheduled", "properties": {}})
    _check("rule before onboarding -> WorkspaceNotOnboarded", r["status"] == 400 and r["body"]["error"]["code"] == "WorkspaceNotOnboarded", r)
    r = put(f"{SI}/onboardingStates/default", {"properties": {}})
    _check("onboarding PUT", r["status"] in (200, 201), r)
    _check("onboarding GET", get(f"{SI}/onboardingStates/default")["status"] == 200)
    rule = lambda q, **kw: {"kind": "Scheduled", "properties": dict({"displayName": "Burst of failures", "enabled": True, "severity": "High", "query": q,
        "queryFrequency": "PT5M", "queryPeriod": "PT1H", "triggerOperator": "GreaterThan", "triggerThreshold": 2, "tactics": ["CredentialAccess"],
        "incidentConfiguration": {"createIncident": True}}, **kw)}
    r = put(f"{SI}/alertRules/bad", rule("Heartbeat | join (X) on A"))
    _check("unsupported KQL operator rejected", r["status"] == 400 and "join" in r["body"]["error"]["message"], r)
    r = put(f"{SI}/alertRules/bad2", rule("Heartbeat | where", ))
    _check("malformed KQL rejected", r["status"] == 400, r)
    r = put(f"{SI}/alertRules/bad3", rule("T | where a == 1", queryFrequency="5 minutes"))
    _check("non-ISO frequency rejected", r["status"] == 400, r)
    r = put(f"{SI}/alertRules/fail", rule('SigninLogs | where ResultType != "0" and UserPrincipalName !in (_GetWatchlist("vip") | project 1) | summarize n = count() by UserPrincipalName | where n > 2'))
    _check("nested watchlist subquery is not in the subset", r["status"] == 400, r)
    q = 'SigninLogs | where ResultType != "0" | summarize FailCount = count() by UserPrincipalName | where FailCount >= 3'
    r = put(f"{SI}/alertRules/fail", rule(q, triggerThreshold=0))
    _check("scheduled rule created", r["status"] in (200, 201) and r["body"]["kind"] == "Scheduled", r)
    now = datetime.datetime.now(datetime.timezone.utc)
    rows = [{"TimeGenerated": (now - datetime.timedelta(minutes=i)).isoformat(), "UserPrincipalName": "eve@contoso.com", "ResultType": "50126"} for i in range(1, 4)]
    rows.append({"TimeGenerated": (now - datetime.timedelta(minutes=2)).isoformat(), "UserPrincipalName": "ann@contoso.com", "ResultType": "0"})
    rows.append({"TimeGenerated": (now - datetime.timedelta(hours=3)).isoformat(), "UserPrincipalName": "old@contoso.com", "ResultType": "50126"})
    r = post(f"{SI}/vyomiIngest", {"table": "SigninLogs", "rows": rows})
    _check("ingest rows", r["status"] == 200 and r["body"]["ingested"] == 5, r)
    r = post(f"{SI}/vyomiQuery", {"query": 'SigninLogs | where ResultType == "50126" | summarize c = count() by UserPrincipalName | sort by c desc'})
    _check("ad-hoc KQL: summarize by", r["status"] == 200 and r["body"]["rows"][0] == {"UserPrincipalName": "eve@contoso.com", "c": 3}, r)
    r = post(f"{SI}/vyomiQuery", {"query": 'SigninLogs | where TimeGenerated > ago(1h) and UserPrincipalName has "ann" | project UserPrincipalName'})
    _check("ago() window + has + project", r["body"]["rows"] == [{"UserPrincipalName": "ann@contoso.com"}], r)
    r = get(f"{SI}/incidents")
    incs = r["body"]["value"]
    _check("listing incidents runs the due rule: one incident (old row outside queryPeriod)", len(incs) == 1 and incs[0]["properties"]["severity"] == "High"
           and incs[0]["properties"]["status"] == "New" and incs[0]["properties"]["incidentNumber"] == 1, r)
    _check("second listing does not duplicate (rule not due / digest)", len(get(f"{SI}/incidents")["body"]["value"]) == 1)
    r = post(f"{SI}/vyomiRunAnalytics")
    _check("forced rerun is deduplicated by content digest", r["body"]["results"][0].get("deduplicated") and len(get(f"{SI}/incidents")["body"]["value"]) == 1, r)
    inc = incs[0]["name"]
    ipath = f"{SI}/incidents/{inc}"
    al = post(f"{ipath}/alerts")["body"]["value"]
    _check("incident alerts", len(al) == 1 and al[0]["properties"]["alertDisplayName"] == "Burst of failures", al)
    r = put(ipath, {"properties": {"title": "Burst of failures", "severity": "High", "status": "Closed"}})
    _check("closing without classification rejected", r["status"] == 400, r)
    r = put(ipath, {"properties": {"title": "Burst of failures", "severity": "High", "status": "Closed", "classification": "FalsePositive"}})
    _check("FalsePositive needs a reason", r["status"] == 400, r)
    r = put(ipath, {"properties": {"title": "Burst of failures", "severity": "High", "status": "Active", "owner": {"assignedTo": "soc@contoso.com"}}})
    _check("status -> Active + owner", r["status"] == 200 and r["body"]["properties"]["status"] == "Active" and r["body"]["properties"]["owner"]["assignedTo"] == "soc@contoso.com", r)
    r = put(ipath, {"properties": {"title": "Burst of failures", "severity": "High", "status": "Closed", "classification": "FalsePositive", "classificationReason": "InaccurateData"}})
    _check("closed with classification", r["status"] == 200 and r["body"]["properties"]["classification"] == "FalsePositive", r)
    r = put(f"{SI}/incidents/manual1", {"properties": {"title": "Manual", "severity": "Low"}})
    _check("manual incident created", r["status"] == 201 and r["body"]["properties"]["incidentNumber"] == 2, r)
    # audit feed rule: the simulator's own control-plane events
    r = put(f"{SI}/alertRules/audit", rule("VyomiAuditEvents | where Tags has \"credential-created\" | summarize n=count() by Caller", triggerThreshold=0, queryPeriod="P1D"))
    _check("audit-feed rule created", r["status"] in (200, 201), r)
    r = post(f"{SI}/vyomiQuery", {"query": "AzureActivity | count"})
    _check("audit table resolvable", r["status"] == 200, r)
    r = post(f"{SI}/vyomiQuery", {"query": "NoSuchTable | take 1"})
    _check("unknown table -> SemanticError", r["status"] == 400, r)
    # grouping + suppression
    r = put(f"{SI}/alertRules/grp", rule("Probe | where Hit == 1 | summarize n=count()", triggerThreshold=0, incidentConfiguration={"createIncident": True, "groupingConfiguration": {"enabled": True, "lookbackDuration": "PT5H", "matchingMethod": "AllEntities"}}))
    post(f"{SI}/vyomiIngest", {"table": "Probe", "rows": [{"Hit": 1}]})
    r1 = post(f"{SI}/vyomiRunAnalytics", {"rule": "grp"})["body"]["results"][0]
    post(f"{SI}/vyomiIngest", {"table": "Probe", "rows": [{"Hit": 1}]})
    r2 = post(f"{SI}/vyomiRunAnalytics", {"rule": "grp"})["body"]["results"][0]
    _check("grouping: second alert joins the open incident", r1["incident"] and r2.get("grouped") and r1["incident"] == r2["incident"], (r1, r2))
    ia = get(f"{SI}/incidents/{r1['incident']}")["body"]
    _check("grouped incident counts 2 alerts", ia["properties"]["additionalData"]["alertsCount"] == 2, ia)
    put(f"{SI}/alertRules/sup", rule("Probe | where Hit == 1 | summarize n=count()", triggerThreshold=0, suppressionEnabled=True, suppressionDuration="PT5H"))
    post(f"{SI}/vyomiRunAnalytics", {"rule": "sup"})
    post(f"{SI}/vyomiIngest", {"table": "Probe", "rows": [{"Hit": 1}]})
    s2 = post(f"{SI}/vyomiRunAnalytics", {"rule": "sup"})["body"]["results"][0]
    _check("suppression window blocks the second incident", s2.get("suppressed"), s2)
    # watchlists
    csv_ = "ip,owner\n10.0.0.1,alice\n10.0.0.2,bob\n"
    r = put(f"{SI}/watchlists/vips", {"properties": {"displayName": "VIPs", "provider": "me", "source": "Local file", "itemsSearchKey": "ip", "rawContent": csv_, "contentType": "text/csv"}})
    _check("watchlist from CSV", r["status"] in (200, 201), r)
    items = get(f"{SI}/watchlists/vips/watchlistItems")["body"]["value"]
    _check("watchlist items parsed", len(items) == 2 and items[0]["properties"]["itemsKeyValue"].get("ip"), items)
    r = post(f"{SI}/vyomiQuery", {"query": "_GetWatchlist('vips') | where owner == 'bob' | project ip"})
    _check("_GetWatchlist() in KQL", r["body"]["rows"] == [{"ip": "10.0.0.2"}], r)
    r = put(f"{SI}/watchlists/badwl", {"properties": {"displayName": "x", "provider": "me", "source": "Local file", "itemsSearchKey": "nope", "rawContent": csv_}})
    _check("watchlist search key must be in the header", r["status"] == 400, r)
    # data connectors
    r = put(f"{SI}/dataConnectors/aad", {"kind": "AzureActiveDirectory", "properties": {"tenantId": "t", "dataTypes": {"alerts": {"state": "Enabled"}}}})
    _check("data connector Connected", r["status"] in (200, 201) and r["body"]["properties"]["vyomiConnectionState"] == "Connected", r)
    r = put(f"{SI}/dataConnectors/bad", {"kind": "NotAThing", "properties": {}})
    _check("unknown connector kind rejected", r["status"] == 400, r)
    # not in resource lists
    lst = a.handle("GET", f"{RG}/resources", {"api-version": "2021-04-01"}, None)["body"]["value"]
    _check("Sentinel extension resources are hidden from resource lists", not any("securityinsights" in x["type"].lower() for x in lst), [x["type"] for x in lst][:10])
    r = a.handle("DELETE", f"{SI}/onboardingStates/default", QS, None)
    _check("offboarding deletes the workspace's Sentinel resources", r["status"] == 200 and get(f"{SI}/incidents")["status"] == 400, r)


def run():
    a = AzureArm()
    a.handle("PUT", RG, {"api-version": "2021-04-01"}, {"location": "eastus"})
    firewall(a)
    ddos_pe(a)
    sentinel(a)
    print("azure security behaviour: all checks passed")


if __name__ == "__main__":
    run()
