"""Cosmos continuous-backup restore WITH DATA: change log -> createMode Restore replays documents into a NEW account's own partition.
Run: PYTHONPATH=. python tests/conformance/test_azure_cosmos_continuous_restore.py"""
import datetime
import json
import time

from core import azure_cosmos_core as cc
from core.azure_arm_core import AzureArm, DEFAULT_SUBSCRIPTION as S


def _check(n, c):
    if not c:
        raise AssertionError(n)
    print("  ok ", n)


def _iso(t):
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def run():
    a = AzureArm()
    a.cosmos_store = store = cc.CosmosStore()
    cv = {"api-version": "2024-05-15"}
    h = lambda m, p, b=None: a.handle(m, p, cv, b)
    R = f"/subscriptions/{S}/resourceGroups/cr"
    a.handle("PUT", R, {"api-version": "2021-04-01"}, {"location": "eastus"})
    COS = f"{R}/providers/Microsoft.DocumentDB/databaseAccounts"
    LOC = f"/subscriptions/{S}/providers/Microsoft.DocumentDB/locations/eastus/restorableDatabaseAccounts"
    cosmos = lambda n, **p: h("PUT", f"{COS}/{n}", {"location": "eastus", "kind": "GlobalDocumentDB", "properties": dict({
        "databaseAccountOfferType": "Standard", "locations": [{"locationName": "eastus", "failoverPriority": 0}],
        "backupPolicy": {"type": "Continuous", "continuousModeProperties": {"tier": "Continuous7Days"}}}, **p)})
    now = time.time()
    base = now - 10 * 86400                          # the account is 10 days old
    clock = [base]
    cc._log_clock = lambda: clock[0]
    try:
        _check("source account", cosmos("src")["status"] in (200, 201))
        a.state[f"{COS}/src".lower()]["_created"] = _iso(base - 3600)
        # ARM database 'orders' + container, back-dated so the restore timeline includes them
        h("PUT", f"{COS}/src/sqlDatabases/orders", {"properties": {"resource": {"id": "orders"}, "options": {}}})
        h("PUT", f"{COS}/src/sqlDatabases/orders/containers/items", {"properties": {"resource": {"id": "items", "partitionKey": {"paths": ["/pk"], "kind": "Hash"}}, "options": {}}})
        for k, r in a.state.items():
            if k.startswith(f"{COS}/src/sqldatabases".lower()):
                r["_created"] = _iso(base - 1800)

        H = {"x-vyomi-account": "src"}
        dp = lambda m, path, body=None, hd=None: cc.dispatch(store, m, path, {}, dict(H, **(hd or {})), json.dumps(body).encode() if body is not None else b"", arm_state=a.state)
        js = lambda r: json.loads(r.body) if r.body else None

        def at(dt):
            clock[0] = base + dt

        # ---- writes over time (the shared data plane, resolved to the Continuous account) ----
        at(0)
        _check("db orders (SDK)", dp("POST", "/dbs", {"id": "orders"}).status == 201)
        _check("container items (SDK)", dp("POST", "/dbs/orders/colls", {"id": "items", "partitionKey": {"paths": ["/pk"], "kind": "Hash"}}).status == 201)
        _check("db app + container (SDK only, no ARM record)", dp("POST", "/dbs", {"id": "app"}).status == 201 and dp("POST", "/dbs/app/colls", {"id": "logs", "partitionKey": {"paths": ["/id"], "kind": "Hash"}}).status == 201)
        at(10)
        for i, v in (("a", "v1"), ("b", "v1")):
            _check(f"write {i}", dp("POST", "/dbs/orders/colls/items/docs", {"id": i, "pk": "p", "v": v}).status == 201)
        dp("POST", "/dbs/app/colls/logs/docs", {"id": "l1", "msg": "hello"})
        _check("changelog tracks the container", len(store.changelog[f"{COS}/src".lower()]["orders/items"]["entries"]) >= 3)
        at(600)                                       # t2: modify, delete, add
        _check("modify a", dp("PUT", "/dbs/orders/colls/items/docs/a", {"id": "a", "pk": "p", "v": "v2"}).status == 200)
        _check("patch a", dp("PATCH", "/dbs/orders/colls/items/docs/a", {"operations": [{"op": "add", "path": "/extra", "value": 1}]}).status == 200)
        _check("delete b", dp("DELETE", "/dbs/orders/colls/items/docs/b").status == 204)
        dp("POST", "/dbs/orders/colls/items/docs", {"id": "c", "pk": "p", "v": "v1"})
        dp("DELETE", "/dbs/app/colls/logs/docs/l1")

        # a failed transactional batch must not leave log entries
        n0 = len(store.changelog[f"{COS}/src".lower()]["orders/items"]["entries"])
        r = dp("POST", "/dbs/orders/colls/items/docs", [{"operationType": "Create", "resourceBody": {"id": "z", "pk": "p"}}, {"operationType": "Create", "resourceBody": {"id": "c", "pk": "p"}}],
               {"x-ms-cosmos-is-batch-request": "true", "x-ms-documentdb-partitionkey": '["p"]'})
        _check("failed batch rolled back (207) and un-logged", r.status == 207 and len(store.changelog[f"{COS}/src".lower()]["orders/items"]["entries"]) == n0)
        at(9 * 86400)                                 # much later: retention compaction (7-day tier) folds the first day of history
        dp("POST", "/dbs/orders/colls/items/docs", {"id": "late", "pk": "p", "v": "v1"})
        ents = store.changelog[f"{COS}/src".lower()]["orders/items"]["entries"]
        _check("log compacted to the tier's retention", all(e["at"] >= clock[0] - 7 * 86400 for e in ents) and len(ents) >= 1)
        # compaction is lossless inside the window: the folded history is still the base
        _check("folded history lives in the base", {"a", "c"} <= set(store.changelog[f"{COS}/src".lower()]["orders/items"]["base"]))

        # ---- restore ----
        accts = h("GET", LOC)["body"]["value"]
        iid = next(x["name"] for x in accts if x["properties"]["accountName"] == "src")
        rest = lambda n, ts, **kw: cosmos(n, createMode="Restore", restoreParameters=dict({"restoreSource": f"{LOC}/{iid}", "restoreTimestampInUtc": _iso(ts)}, **kw))
        _check("window: before the account existed -> 400", rest("rx", base - 7200)["status"] == 400)
        _check("window: before the 7-day horizon -> 400 (real message)", "oldest restorable time" in json.dumps(rest("rx", now - 8 * 86400)["body"]))
        _check("window: future -> 400", rest("rx", now + 3600)["status"] == 400)
        _check("window: unknown source -> 404", cosmos("rx", createMode="Restore", restoreParameters={"restoreSource": f"{LOC}/ghost", "restoreTimestampInUtc": _iso(now - 3600)})["status"] == 404)

        # the account is 10 days old and the clock jumped: restore inside the 7-day window (ts = base + 9d - 1h) sees the CURRENT state
        r = rest("cur", base + 9 * 86400 - 3600)
        _check("restore into a NEW account (current-state instant)", r["status"] in (200, 201))
        RH = {"x-vyomi-account": "cur"}
        rd = lambda acct, path: cc.dispatch(store, "GET", path, {}, {"x-vyomi-account": acct}, b"", arm_state=a.state)
        got = {d["id"]: d for d in js(rd("cur", "/dbs/orders/colls/items/docs"))["Documents"]}
        _check("restored docs as of that instant (v2 + patch, c, no b)", sorted(got) == ["a", "c"] and got["a"]["v"] == "v2" and got["a"]["extra"] == 1)
        _check("the SDK-only database/container came back from the change log", [d["id"] for d in js(rd("cur", "/dbs/app/colls/logs/docs"))["Documents"]] == [])
        _check("restored container keeps its partition key", js(rd("cur", "/dbs/orders/colls/items"))["partitionKey"]["paths"] == ["/pk"])
        _check("restore did not touch the source", sorted(d["id"] for d in js(rd("src", "/dbs/orders/colls/items/docs"))["Documents"]) == ["a", "c", "late"])
        # writes to the restored account stay in ITS partition
        _check("write to restored account", cc.dispatch(store, "POST", "/dbs/orders/colls/items/docs", {}, RH, json.dumps({"id": "n1", "pk": "p"}).encode(), arm_state=a.state).status == 201)
        _check("...is not visible in the source", "n1" not in {d["id"] for d in js(rd("src", "/dbs/orders/colls/items/docs"))["Documents"]})
        _check("...and is visible in the restored account", "n1" in {d["id"] for d in js(rd("cur", "/dbs/orders/colls/items/docs"))["Documents"]})
        _check("restored account has its own change log", f"{COS}/cur".lower() in store.changelog and "orders/items" in store.changelog[f"{COS}/cur".lower()])
        rec = a.state[f"{COS}/cur".lower()]
        _check("restored account is Continuous and records data stats", rec["properties"]["backupPolicy"]["type"] == "Continuous" and rec["_restore"]["data"]["documents"] == 2)

    finally:
        cc._log_clock = time.time
    return history_scenario()


def history_scenario():
    """t1 write, t2 modify, restore at t1.5 -> historical documents; selective restore; deleted-account restore; Periodic is not tracked."""
    a = AzureArm()
    a.cosmos_store = store = cc.CosmosStore()
    cv = {"api-version": "2024-05-15"}
    h = lambda m, p, b=None: a.handle(m, p, cv, b)
    R = f"/subscriptions/{S}/resourceGroups/h"
    a.handle("PUT", R, {"api-version": "2021-04-01"}, {"location": "eastus"})
    COS = f"{R}/providers/Microsoft.DocumentDB/databaseAccounts"
    LOC = f"/subscriptions/{S}/providers/Microsoft.DocumentDB/locations/eastus/restorableDatabaseAccounts"
    cosmos = lambda n, **p: h("PUT", f"{COS}/{n}", {"location": "eastus", "kind": "GlobalDocumentDB", "properties": dict({
        "databaseAccountOfferType": "Standard", "locations": [{"locationName": "eastus", "failoverPriority": 0}],
        "backupPolicy": {"type": "Continuous", "continuousModeProperties": {"tier": "Continuous30Days"}}}, **p)})
    now = time.time()
    t0 = now - 3 * 3600
    clock = [t0]
    cc._log_clock = lambda: clock[0]
    try:
        cosmos("hist")
        a.state[f"{COS}/hist".lower()]["_created"] = _iso(t0 - 600)
        dp = lambda m, path, body=None, acct="hist": cc.dispatch(store, m, path, {}, {"x-vyomi-account": acct}, json.dumps(body).encode() if body is not None else b"", arm_state=a.state)
        rd = lambda acct, path: json.loads(cc.dispatch(store, "GET", path, {}, {"x-vyomi-account": acct}, b"", arm_state=a.state).body)
        cosmos("other")          # a second account: requests must now name the account explicitly
        # Periodic account: no tracking, no restore source
        cosmos("per", backupPolicy={"type": "Periodic", "periodicModeProperties": {"backupIntervalInMinutes": 240, "backupRetentionIntervalInHours": 8}})
        clock[0] = t0
        dp("POST", "/dbs", {"id": "shop"}); dp("POST", "/dbs/shop/colls", {"id": "o", "partitionKey": {"paths": ["/id"], "kind": "Hash"}})
        dp("POST", "/dbs/shop/colls", {"id": "keep", "partitionKey": {"paths": ["/id"], "kind": "Hash"}})
        clock[0] = t0 + 100                                                          # t1
        dp("POST", "/dbs/shop/colls/o/docs", {"id": "d1", "qty": 1}); dp("POST", "/dbs/shop/colls/o/docs", {"id": "d2", "qty": 5})
        dp("POST", "/dbs/shop/colls/keep/docs", {"id": "k1"})
        clock[0] = t0 + 300                                                          # t2
        dp("PUT", "/dbs/shop/colls/o/docs/d1", {"id": "d1", "qty": 99}); dp("DELETE", "/dbs/shop/colls/o/docs/d2"); dp("POST", "/dbs/shop/colls/o/docs", {"id": "d3", "qty": 3})
        clock[0] = t0 + 500
        dp("DELETE", "/dbs/shop/colls/o")                                              # container dropped after t2
        _check("Periodic account keeps no change log", f"{COS}/per".lower() not in store.changelog)
        iid = next(x["name"] for x in h("GET", LOC)["body"]["value"] if x["properties"]["accountName"] == "hist")
        _check("Periodic account is not a restore source", not any(x["properties"]["accountName"] == "per" for x in h("GET", LOC)["body"]["value"]))
        rest = lambda n, ts, **kw: cosmos(n, createMode="Restore", restoreParameters=dict({"restoreSource": f"{LOC}/{iid}", "restoreTimestampInUtc": _iso(ts)}, **kw))
        # t1.5 = between t1 and t2 (container 'o' was dropped later but existed then)
        _check("restore at t1.5", rest("r15", t0 + 200)["status"] in (200, 201))
        got = {d["id"]: d for d in rd("r15", "/dbs/shop/colls/o/docs")["Documents"]}
        _check("t1.5 -> the HISTORICAL documents (d1 qty 1, d2 present, no d3)", sorted(got) == ["d1", "d2"] and got["d1"]["qty"] == 1 and got["d2"]["qty"] == 5)
        _check("a container dropped later is restored with its documents", rd("r15", "/dbs/shop/colls/o")["id"] == "o")
        _check("other containers restored too", [d["id"] for d in rd("r15", "/dbs/shop/colls/keep/docs")["Documents"]] == ["k1"])
        # t2.5: the modifications are visible
        _check("restore at t2.5", rest("r25", t0 + 400)["status"] in (200, 201))
        got = {d["id"]: d for d in rd("r25", "/dbs/shop/colls/o/docs")["Documents"]}
        _check("t2.5 -> modified state (d1 qty 99, no d2, d3)", sorted(got) == ["d1", "d3"] and got["d1"]["qty"] == 99)
        # after the container drop: it does not exist, the other one does
        _check("restore after the drop", rest("r50", t0 + 600)["status"] in (200, 201))
        r = cc.dispatch(store, "GET", "/dbs/shop/colls/o", {}, {"x-vyomi-account": "r50"}, b"", arm_state=a.state)
        _check("container dropped before the instant is absent", r.status == 404 and rd("r50", "/dbs/shop/colls/keep")["id"] == "keep")
        # selective
        _check("selective restore (collectionNames)", rest("rsel", t0 + 200, databasesToRestore=[{"databaseName": "shop", "collectionNames": ["keep"]}])["status"] in (200, 201))
        r = cc.dispatch(store, "GET", "/dbs/shop/colls", {}, {"x-vyomi-account": "rsel"}, b"", arm_state=a.state)
        _check("only the requested collection came back", [c["id"] for c in json.loads(r.body)["DocumentCollections"]] == ["keep"])
        _check("selective database filter excludes others", rest("rnone", t0 + 200, databasesToRestore=[{"databaseName": "nope"}])["status"] in (200, 201)
               and json.loads(cc.dispatch(store, "GET", "/dbs", {}, {"x-vyomi-account": "rnone"}, b"", arm_state=a.state).body)["_count"] == 0)
        # deleted source account stays restorable, with its data
        _check("delete source", h("DELETE", f"{COS}/hist")["status"] in (200, 204))
        clock[0] = t0 + 700
        _check("deleted account restorable", rest("rdead", t0 + 200)["status"] in (200, 201))
        _check("deleted account: data restored from its retained log", sorted(d["id"] for d in rd("rdead", "/dbs/shop/colls/o/docs")["Documents"]) == ["d1", "d2"])
        # deleting a restored account removes its partition, not its history
        _check("delete restored account", h("DELETE", f"{COS}/rdead")["status"] in (200, 204))
        _check("partition dropped with the account", f"{COS}/rdead".lower() not in store.partitions and f"{COS}/rdead".lower() in store.changelog)
    finally:
        cc._log_clock = time.time
    print("cosmos continuous restore: all checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
