"""Sentinel gap closure: scheduled rules advance on a rule-list read, run history, watchlist search / re-upload, data connector connect / disconnect.
Run: PYTHONPATH=. python3 tests/conformance/test_azure_sentinel_gaps.py"""
import datetime

from core.azure_arm_core import AzureArm, DEFAULT_SUBSCRIPTION as SUB

RG = f"/subscriptions/{SUB}/resourceGroups/sg-rg"
WS = f"{RG}/providers/Microsoft.OperationalInsights/workspaces/law-sg"
SI = f"{WS}/providers/Microsoft.SecurityInsights"
QS = {"api-version": "2023-02-01"}


def _check(n, c, extra=""):
    if not c:
        raise AssertionError(f"{n} {extra}")
    print("  ok ", n)


def run():
    a = AzureArm()
    put = lambda p, b: a.handle("PUT", p, QS, b)
    get = lambda p: a.handle("GET", p, QS, None)
    post = lambda p, b=None: a.handle("POST", p, QS, b or {})
    a.handle("PUT", RG, {"api-version": "2021-04-01"}, {"location": "eastus"})
    a.handle("PUT", WS, {"api-version": "2022-10-01"}, {"location": "eastus", "properties": {"sku": {"name": "PerGB2018"}}})
    put(f"{SI}/onboardingStates/default", {"properties": {}})
    now = datetime.datetime.now(datetime.timezone.utc)
    row = lambda i, u: {"TimeGenerated": (now - datetime.timedelta(seconds=i)).isoformat(), "UserPrincipalName": u, "ResultType": "50126"}
    post(f"{SI}/vyomiIngest", {"table": "SigninLogs", "rows": [row(i, "eve@c.com") for i in range(1, 4)]})
    r = put(f"{SI}/alertRules/burst", {"kind": "Scheduled", "properties": {"displayName": "Burst", "enabled": True, "severity": "High", "queryFrequency": "PT5M", "queryPeriod": "PT1H",
        "triggerOperator": "GreaterThan", "triggerThreshold": 0, "query": 'SigninLogs | where ResultType == "50126" | summarize n = count() by UserPrincipalName | where n > 2'}})
    _check("scheduled rule created", r["status"] == 201, r)
    rules = get(f"{SI}/alertRules")["body"]["value"]       # a rule-list read advances the schedule
    _check("rule list ran the due rule and shows vyomiLastRunUtc", rules[0]["properties"]["vyomiLastRunUtc"], rules)
    incs = get(f"{SI}/incidents")["body"]["value"]
    _check("the run created an incident", len(incs) == 1 and incs[0]["properties"]["title"] == "Burst", incs)
    rules = get(f"{SI}/alertRules")["body"]["value"]
    first = rules[0]["properties"]["vyomiLastRunUtc"]
    get(f"{SI}/incidents")
    _check("not due again within queryFrequency", get(f"{SI}/alertRules/burst")["body"]["properties"]["vyomiLastRunUtc"] == first)
    # age the rule past its frequency, add different events -> a second incident
    rec = next(v for k, v in a.state.items() if k.endswith("/alertrules/burst"))
    rec["_last_run"] = (now - datetime.timedelta(minutes=6)).isoformat()
    post(f"{SI}/vyomiIngest", {"table": "SigninLogs", "rows": [row(i, "mal@c.com") for i in range(1, 4)]})
    get(f"{SI}/alertRules")
    _check("a due scheduled rule opens a new incident on the next read", len(get(f"{SI}/incidents")["body"]["value"]) >= 1
           and get(f"{SI}/alertRules/burst")["body"]["properties"]["vyomiLastRunUtc"] != first)

    # watchlists
    csv_ = "ip,owner,note\n10.0.0.1,alice,Primary DC\n10.0.0.2,bob,Backup\n10.0.0.3,carol,Lab"
    r = put(f"{SI}/watchlists/hosts", {"properties": {"displayName": "Hosts", "provider": "me", "source": "Local file", "itemsSearchKey": "ip", "rawContent": csv_}})
    _check("watchlist upload", r["status"] == 201, r)
    r = post(f"{SI}/watchlists/hosts/vyomiSearch", {"text": "DC"})["body"]
    _check("search any column, case-insensitive", r["count"] == 1 and r["value"][0]["properties"]["itemsKeyValue"]["owner"] == "alice", r)
    r = post(f"{SI}/watchlists/hosts/vyomiSearch", {"text": "bob", "column": "note"})["body"]
    _check("search restricted to a column", r["count"] == 0, r)
    _check("search unknown watchlist 404", post(f"{SI}/watchlists/ghost/vyomiSearch", {"text": "x"})["status"] == 404)
    put(f"{SI}/watchlists/hosts", {"properties": {"displayName": "Hosts", "provider": "me", "source": "Local file", "itemsSearchKey": "ip", "rawContent": "ip,owner\n10.9.9.9,zed"}})
    items = get(f"{SI}/watchlists/hosts/watchlistItems")["body"]["value"]
    _check("re-upload replaces the items", len(items) == 1 and items[0]["properties"]["itemsKeyValue"]["owner"] == "zed", items)
    r = post(f"{SI}/vyomiQuery", {"query": "_GetWatchlist('hosts') | project ip, owner"})["body"]
    _check("KQL _GetWatchlist sees the re-uploaded items", r["rows"] == [{"ip": "10.9.9.9", "owner": "zed"}], r)

    # data connectors
    r = put(f"{SI}/dataConnectors/aad", {"kind": "AzureActiveDirectory", "properties": {"tenantId": "t", "dataTypes": {"alerts": {"state": "Disabled"}, "signinLogs": {"state": "Disabled"}}}})
    _check("connector created Disconnected", r["body"]["properties"]["vyomiConnectionState"] == "Disconnected", r)
    _check("connect action", post(f"{SI}/dataConnectors/aad/connect", {})["status"] == 200)
    st = get(f"{SI}/dataConnectors/aad/vyomiStatus")["body"]
    _check("status Connected after connect", st["vyomiConnectionState"] == "Connected", st)
    _check("disconnect action", post(f"{SI}/dataConnectors/aad/disconnect", {})["status"] == 200)
    _check("status Disconnected after disconnect", get(f"{SI}/dataConnectors/aad")["body"]["properties"]["vyomiConnectionState"] == "Disconnected")
    put(f"{SI}/dataConnectors/poll", {"kind": "APIPolling", "properties": {"dataTypes": {}}})
    r = post(f"{SI}/dataConnectors/poll/connect", {})
    _check("APIPolling connector without credentials cannot connect (real error)", r["status"] == 400, r)
    _check("connect unknown connector 404", post(f"{SI}/dataConnectors/ghost/connect", {})["status"] == 404)
    print("sentinel gaps: all checks passed")


if __name__ == "__main__":
    run()
