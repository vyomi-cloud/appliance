"""Azure Firewall Premium URL filtering (application rule targetUrls) + FQDN tags + web categories, via POST .../firewallPolicies/{p}/evaluate.
Run: PYTHONPATH=. python3 tests/conformance/test_azure_firewall_urlfilter.py"""
from core.azure_arm_core import AzureArm, DEFAULT_SUBSCRIPTION as SUB

RG = f"/subscriptions/{SUB}/resourceGroups/uf-rg"
N = f"{RG}/providers/Microsoft.Network"
Q = {"api-version": "2023-11-01"}


def _check(n, c, extra=""):
    if not c:
        raise AssertionError(f"{n} {extra}")
    print("  ok ", n)


def run():
    a = AzureArm()
    put = lambda p, b, q=Q: a.handle("PUT", p, q, b)
    post = lambda p, b: a.handle("POST", p, Q, b)
    put(RG, {"location": "eastus"}, {"api-version": "2021-04-01"})
    coll = lambda rules: {"properties": {"priority": 100, "ruleCollections": [{"ruleCollectionType": "FirewallPolicyFilterRuleCollection", "name": "c", "priority": 100,
                                                                              "action": {"type": "Allow"}, "rules": rules}]}}
    app = lambda name, proto, **kw: {"ruleType": "ApplicationRule", "name": name, "sourceAddresses": ["*"], "protocols": [{"protocolType": proto, "port": 443 if proto == "Https" else 80}], **kw}
    for tier in ("Premium", "Standard"):
        p = f"{N}/firewallPolicies/{tier.lower()}"
        sec = {"transportSecurity": {"certificateAuthority": {"name": "ca", "keyVaultSecretId": "https://kv/secrets/ca"}}} if tier == "Premium" else {}
        put(p, {"location": "eastus", "properties": {"sku": {"tier": tier}, **sec}})
        r = put(f"{p}/ruleCollectionGroups/g", coll([
            app("docs-http", "Http", targetUrls=["www.contoso.com/docs/*", "www.contoso.com/health"]),
            app("docs-https", "Https", terminateTLS=True, targetUrls=["*.fabrikam.com/api/v1/*"]),
            app("tls-off", "Https", targetUrls=["www.plain.com/x"]),
            app("tag", "Https", fqdnTags=["WindowsUpdate"])]))
        if tier == "Standard":
            _check("Standard policy rejects URL filtering at PUT (FirewallPolicyPremiumFeature)", r["status"] == 400 and r["body"]["error"]["code"] == "FirewallPolicyPremiumFeature", r)
        else:
            _check("Premium policy accepts targetUrls", r["status"] in (200, 201), r)
    ev = lambda pol, **b: post(f"{N}/firewallPolicies/{pol}/evaluate", dict({"sourceAddress": "10.0.0.4"}, **b))["body"]

    o = ev("premium", protocol="Http", destinationUrl="http://www.contoso.com/docs/a/b.html", destinationPort=80)
    _check("http URL prefix (trailing *) allows", o["action"] == "Allow" and o["rule"] == "docs-http" and o.get("urlFiltered"), o)
    o = ev("premium", protocol="Http", destinationUrl="http://www.contoso.com/other", destinationPort=80)
    _check("http URL outside the path -> implicit Deny", o["action"] == "Deny" and o["ruleType"] == "Default", o)
    o = ev("premium", protocol="Http", destinationUrl="http://www.contoso.com/health/", destinationPort=80)
    _check("exact path (trailing slash tolerated)", o["action"] == "Allow", o)
    o = ev("premium", protocol="Http", destinationUrl="http://www.contoso.com/health?x=1", destinationPort=80)
    _check("exact pattern ignores nothing it cannot see: query-less pattern matches path part", o["action"] == "Allow", o)
    o = ev("premium", protocol="Http", destinationFqdn="www.contoso.com", destinationPath="docs/x", destinationPort=80)
    _check("destinationFqdn + destinationPath form", o["action"] == "Allow", o)
    o = ev("premium", protocol="Http", destinationUrl="http://WWW.CONTOSO.COM/DOCS/Z", destinationPort=80)
    _check("host and path are case-insensitive", o["action"] == "Allow", o)
    o = ev("premium", protocol="Https", destinationUrl="https://eu.fabrikam.com/api/v1/users", destinationPort=443)
    _check("https URL + wildcard host with TLS inspection allows", o["action"] == "Allow" and o["rule"] == "docs-https", o)
    o = ev("premium", protocol="Https", destinationUrl="https://eu.fabrikam.com/admin", destinationPort=443)
    _check("https URL path mismatch -> Deny", o["action"] == "Deny", o)
    o = ev("premium", protocol="Https", destinationUrl="https://www.plain.com/x", destinationPort=443)
    _check("https URL rule without terminateTLS cannot match, reason reported", o["action"] == "Deny" and any("TLS inspection" in n for n in o["notes"]), o)
    o = ev("premium", protocol="Https", destinationFqdn="download.windowsupdate.com", destinationPort=443)
    _check("FQDN tag rule still matches", o["action"] == "Allow" and o["rule"] == "tag", o)
    print("azure firewall URL filtering: all checks passed")


if __name__ == "__main__":
    run()
