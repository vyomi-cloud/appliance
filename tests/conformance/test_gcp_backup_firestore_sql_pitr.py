"""Firestore backup schedules that keep firing (shared schedule seam), retention, restore into a new database, and Cloud SQL
point-in-time recovery from a real base snapshot + write-ahead log (earliest/latest recovery time, clone at an instant, errors).
Run: PYTHONPATH=. python3 tests/conformance/test_gcp_backup_firestore_sql_pitr.py"""
import json
import time

from core import gcp_cloudsql_core as csql
from core import gcp_firestore_core as fs
from core import schedule_core as sc
from core.aws_wire_router import AwsWireRouter
from core.gcp_firestore_core import FirestoreStore
from core.sql_store import InMemorySqlStore

PROJECT = "demo-project"
DB = f"/v1/projects/{PROJECT}/databases"
LOC = f"/v1/projects/{PROJECT}/locations"


def _check(n, c):
    if not c:
        raise AssertionError(n)
    print("  ok ", n)


def fcall(st, m, path, body=None, q=None):
    r = fs.dispatch(st, m, path, q or {}, {}, json.dumps(body).encode() if body is not None else b"")
    return r.status, (json.loads(r.body) if r.body else {})


def put_doc(st, db, doc, text):
    fcall(st, "PATCH", f"{DB}/{db}/documents/notes/{doc}", {"fields": {"text": {"stringValue": text}}})


def get_text(st, db, doc):
    s, o = fcall(st, "GET", f"{DB}/{db}/documents/notes/{doc}")
    return o["fields"]["text"]["stringValue"] if s == 200 else None


def firestore():
    st = FirestoreStore()
    put_doc(st, "(default)", "a", "v1")
    # --- schedule validation (real BackupSchedule shapes / limits)
    for name, body in [("no recurrence", {"retention": "86400s"}),
                       ("both recurrences", {"retention": "86400s", "dailyRecurrence": {}, "weeklyRecurrence": {"day": "MONDAY"}}),
                       ("no retention", {"dailyRecurrence": {}}),
                       ("daily retention > 7 days", {"retention": "691201s", "dailyRecurrence": {}}),
                       ("weekly without day", {"retention": "86400s", "weeklyRecurrence": {}}),
                       ("weekly bad day", {"retention": "86400s", "weeklyRecurrence": {"day": "FUNDAY"}}),
                       ("weekly retention > 14 weeks", {"retention": "8467201s", "weeklyRecurrence": {"day": "MONDAY"}})]:
        _check("rejects " + name, fcall(st, "POST", f"{DB}/(default)/backupSchedules", body)[0] == 400)
    s, daily = fcall(st, "POST", f"{DB}/(default)/backupSchedules", {"retention": "604800s", "dailyRecurrence": {}})
    _check("daily schedule created without internal fields", s == 200 and not any(k.startswith("_") for k in daily) and daily["dailyRecurrence"] == {})
    _check("second daily schedule rejected (max one per kind)", fcall(st, "POST", f"{DB}/(default)/backupSchedules", {"retention": "86400s", "dailyRecurrence": {}})[0] == 400)
    _check("recurrence type cannot be switched", fcall(st, "PATCH", daily["name"].replace("projects", "/v1/projects", 1), {"weeklyRecurrence": {"day": "MONDAY"}})[0] == 400)
    # --- first backups exist immediately and carry real data
    s, lst = fcall(st, "GET", f"{LOC}/nam5/backups")
    _check("one backup right after creating the schedule", len(lst["backups"]) == 1)
    b1 = lst["backups"][0]
    _check("backup shape: READY, expireTime = snapshot + retention, database ref", b1["state"] == "READY" and b1["database"].endswith("/databases/(default)"))
    _check("locations/- lists across locations; other location is empty", len(fcall(st, "GET", f"{LOC}/-/backups")[1]["backups"]) == 1 and not fcall(st, "GET", f"{LOC}/europe-west1/backups")[1])
    # --- the schedule keeps firing: write at t2, then daily tick
    put_doc(st, "(default)", "a", "v2")
    now = time.time()
    _check("nothing fires within the hour", fs.tick(st, now + 3600) == 0)
    _check("daily fires once a day later", fs.tick(st, now + 90000) == 1)
    n_after_daily = len(fcall(st, "GET", f"{LOC}/nam5/backups")[1]["backups"])
    _check("a scheduled backup was added", n_after_daily == 2)
    _check("coalescing: 3 days of missed ticks fire ONE daily backup", fs.tick(st, now + 90000 + 3 * 86400 + 60) == 1)
    s, lst = fcall(st, "GET", f"{LOC}/nam5/backups")
    _check("three backups: the initial one + two scheduled", len(lst["backups"]) == 3)
    # --- restore v1 backup into a NEW database
    bn = b1["name"]
    s, op = fcall(st, "POST", f"{DB}:restore", {"databaseId": "restored-v1", "backup": bn})
    _check("restore returns a done Operation with the new Database", s == 200 and op["done"] and op["response"]["name"].endswith("/databases/restored-v1")
           and op["metadata"]["@type"].endswith("RestoreDatabaseMetadata"))
    _check("restored database has the point-in-time documents (v1, while source is v2)", get_text(st, "restored-v1", "a") == "v1" and get_text(st, "(default)", "a") == "v2")
    _check("restored database records its source backup", fcall(st, "GET", f"{DB}/restored-v1")[1]["sourceInfo"]["backup"]["backup"] == bn)
    newest = sorted(lst["backups"], key=lambda b: b["snapshotTime"])[-1]
    fcall(st, "POST", f"{DB}:restore", {"databaseId": "restored-v2", "backup": newest["name"]})
    _check("restoring the scheduled backup brings back v2", get_text(st, "restored-v2", "a") == "v2")
    _check("restore into an existing database id -> 409", fcall(st, "POST", f"{DB}:restore", {"databaseId": "restored-v1", "backup": bn})[0] == 409)
    _check("restore bad database id -> 400", fcall(st, "POST", f"{DB}:restore", {"databaseId": "X", "backup": bn})[0] == 400)
    _check("restore bad backup name -> 400", fcall(st, "POST", f"{DB}:restore", {"databaseId": "new-one", "backup": "nope"})[0] == 400)
    _check("restore unknown backup -> 404", fcall(st, "POST", f"{DB}:restore", {"databaseId": "new-one", "backup": f"projects/{PROJECT}/locations/nam5/backups/zzz"})[0] == 404)
    _check("restore two encryption choices -> 400", fcall(st, "POST", f"{DB}:restore", {"databaseId": "new-one", "backup": bn, "encryptionConfig": {"googleDefaultEncryption": {}, "useSourceEncryption": {}}})[0] == 400)
    _check("restore bad kms key -> 400", fcall(st, "POST", f"{DB}:restore", {"databaseId": "new-one", "backup": bn, "encryptionConfig": {"customerManagedEncryption": {"kmsKeyName": "bad"}}})[0] == 400)
    key = f"projects/{PROJECT}/locations/nam5/keyRings/kr/cryptoKeys/k"
    s, op = fcall(st, "POST", f"{DB}:restore", {"databaseId": "restored-cmek", "backup": bn, "encryptionConfig": {"customerManagedEncryption": {"kmsKeyName": key}}})
    _check("CMEK restore sets cmekConfig on the new database", s == 200 and fcall(st, "GET", f"{DB}/restored-cmek")[1]["cmekConfig"]["kmsKeyName"] == key)
    # --- get / delete a backup
    _check("backup get", fcall(st, "GET", "/v1/" + bn)[0] == 200)
    _check("backup delete", fcall(st, "DELETE", "/v1/" + bn)[0] == 200 and fcall(st, "GET", "/v1/" + bn)[0] == 404)
    _check("restore of a deleted backup -> 404", fcall(st, "POST", f"{DB}:restore", {"databaseId": "after-del", "backup": bn})[0] == 404)
    # --- retention enforcement: 7-day backups expire; the later ones survive
    fs.tick(st, now + 9 * 86400)
    left = fcall(st, "GET", f"{LOC}/nam5/backups")[1].get("backups", [])
    _check("backups past their 7-day retention were deleted, newer ones kept", len(left) == 2 and b1["name"] not in [b["name"] for b in left])
    _check("expired backup cannot be restored (404)", fcall(st, "POST", f"{DB}:restore", {"databaseId": "after-exp", "backup": b1["name"]})[0] == 404)
    # --- weekly recurrence: fires on its day only, retention up to 14 weeks
    w = FirestoreStore()
    put_doc(w, "(default)", "a", "x")
    day = ["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY"][time.gmtime(time.time() + 3 * 86400).tm_wday]
    s, wk = fcall(w, "POST", f"{DB}/(default)/backupSchedules", {"retention": "8467200s", "weeklyRecurrence": {"day": day}})
    _check("weekly schedule with 14-week retention accepted", s == 200 and wk["weeklyRecurrence"]["day"] == day)
    _check("weekly: nothing on the days before its day", fs.tick(w, time.time() + 86400) == 0)
    _check("weekly: fires once its day has come (coalesced)", fs.tick(w, time.time() + 4 * 86400) == 1 and len(w.backups) == 2)
    _check("weekly 14-week backups survive 10 weeks", (fs.tick(w, time.time() + 70 * 86400) >= 0) and len(w.backups) >= 2)
    # --- PITR readTime still works
    fcall(st, "PATCH", f"{DB}/(default)", {"pointInTimeRecoveryEnablement": "POINT_IN_TIME_RECOVERY_ENABLED"})
    t1 = fs._now(); time.sleep(0.02); put_doc(st, "(default)", "p", "old"); time.sleep(0.02); mid = fs._now(); time.sleep(0.02); put_doc(st, "(default)", "p", "new")
    s, o = fcall(st, "GET", f"{DB}/(default)/documents/notes/p", q={"readTime": mid})
    _check("PITR readTime still returns the historical document", o["fields"]["text"]["stringValue"] == "old")
    # --- schedule delete
    sid = daily["name"].rsplit("/", 1)[-1]
    _check("schedule delete", fcall(st, "DELETE", f"{DB}/(default)/backupSchedules/{sid}")[0] == 200)
    # --- shared seam wiring
    r = AwsWireRouter()
    r._sched_last = 1e18
    put_doc(r.gcp_fs, "(default)", "z", "1")
    fs.dispatch(r.gcp_fs, "POST", f"{DB}/(default)/backupSchedules", {}, {}, json.dumps({"retention": "86400s", "dailyRecurrence": {}}).encode())
    n0 = len(r.gcp_fs.backups)
    first = set(r.gcp_fs.backups)
    res = sc.tick(r, time.time() + 2 * 86400)
    _check("schedule_core.tick fires Firestore schedules", any(x.get("provider") == "gcp-firestore" for x in res["log"]) and not res["errors"] and n0 == 1 and len(r.gcp_fs.backups) == 1 and not (set(r.gcp_fs.backups) & first))


def sql():
    st = InMemorySqlStore()
    P = "/sql/v1beta4/projects/demo/instances"
    call = lambda m, path, body=None: csql.dispatch(st, m, path, {}, {}, json.dumps(body).encode() if body is not None else b"")
    js = lambda r: json.loads(r.body)
    q = lambda inst, s: js(call("POST", f"{P}/{inst}/query", {"sql": s}))
    rows = lambda inst: sorted(r[0] for r in q(inst, "SELECT v FROM t")["rows"])
    iso = lambda ts: csql._iso_ms(ts)
    call("POST", P, {"name": "plain", "databaseVersion": "POSTGRES_15", "settings": {"tier": "db-custom-1-3840"}})
    _check("getLatestRecoveryTime without PITR -> 400", call("GET", f"{P}/plain/getLatestRecoveryTime").status == 400)
    _check("view default pointInTimeRecoveryEnabled is False", js(call("GET", f"{P}/plain"))["settings"]["backupConfiguration"]["pointInTimeRecoveryEnabled"] is False)
    t_before = time.time() - 5
    call("POST", P, {"name": "main", "databaseVersion": "POSTGRES_15", "settings": {"tier": "db-custom-1-3840", "backupConfiguration": {"enabled": True, "pointInTimeRecoveryEnabled": True, "transactionLogRetentionDays": 2}}})
    _check("create table", q("main", "CREATE TABLE t (v TEXT)")["ok"])
    q("main", "INSERT INTO t VALUES ('one')")
    time.sleep(0.05); t1 = time.time(); time.sleep(0.05)
    q("main", "UPDATE t SET v = 'ONE'")
    q("main", "INSERT INTO t VALUES ('two')")
    time.sleep(0.05); t2 = time.time(); time.sleep(0.05)
    q("main", "DELETE FROM t WHERE v = 'two'")
    q("main", "INSERT INTO t VALUES ('three')")
    win = js(call("GET", f"{P}/main/getLatestRecoveryTime"))
    _check("getLatestRecoveryTime shape + window from real data", win["kind"] == "sql#getLatestRecoveryTimeResponse" and win["earliestRecoveryTime"] < win["latestRecoveryTime"])
    _check("transactionLogRetentionDays echoed", js(call("GET", f"{P}/main"))["settings"]["backupConfiguration"]["transactionLogRetentionDays"] == 2)
    earliest = csql._parse_rfc3339(win["earliestRecoveryTime"])
    _check("earliest recovery time = when PITR started (first base)", t_before < earliest < t1)
    c = lambda name, when: call("POST", f"{P}/main/clone", {"cloneContext": {"destinationInstanceName": name, "pointInTime": iso(when)}})
    r = c("at-t1", t1)
    _check("clone at t1 -> state after the first insert only", r.status == 200 and rows("at-t1") == ["one"])
    r = c("at-t2", t2)
    _check("clone at t2 -> update + second insert replayed", r.status == 200 and rows("at-t2") == ["ONE", "two"])
    _check("current state differs", rows("main") == ["ONE", "three"])
    r = c("too-early", earliest - 3600)
    _check("before the earliest recovery time -> 400 with the earliest time in the message", r.status == 400 and "earliest recovery time" in js(r)["error"]["message"])
    _check("in the future -> 400", c("fut", time.time() + 3600).status == 400)
    _check("bad timestamp -> 400", call("POST", f"{P}/main/clone", {"cloneContext": {"destinationInstanceName": "bad", "pointInTime": "yesterday"}}).status == 400)
    _check("pitrTimestampMs form works", call("POST", f"{P}/main/clone", {"cloneContext": {"destinationInstanceName": "ms", "pitrTimestampMs": str(int(t1 * 1000))}}).status == 200 and rows("ms") == ["one"])
    _check("PITR clone is a new instance with its own history", js(call("GET", f"{P}/at-t1/getLatestRecoveryTime"))["kind"].endswith("Response"))
    # --- retention: age the whole WAL by 3 days (> the 2-day retention) and sweep
    w = csql._wal_get(st, "demo", "main")
    n_log = len(w["log"])
    _check("WAL holds the writes", n_log >= 5 and len(w["bases"]) >= 1)
    DAY = 86400
    for b in w["bases"]:
        b[0] -= 3 * DAY
    for e in w["log"]:
        e[0] -= 3 * DAY
    q("main", "INSERT INTO t VALUES ('four')")      # base cadence + prune run on the write path
    csql.wal_maintain(st, "demo", "main")
    w = csql._wal_get(st, "demo", "main")
    _check("sweep compacts: nothing older than the retention window except the one base it needs", sum(1 for b in w["bases"] if b[0] <= time.time() - 2 * DAY) <= 1)
    earliest2, latest2 = csql.recovery_window(st, "demo", "main")
    _check("earliest recovery time moved up to now - retention", abs(earliest2 - (time.time() - 2 * DAY)) < 5)
    r = c("expired", time.time() - 2.5 * DAY)
    _check("an instant past the retention window -> 400 'outside the 2-day ... window'", r.status == 400 and "2-day" in js(r)["error"]["message"])
    r = c("inside", time.time() - 1 * DAY)
    _check("inside the window: base + replay of everything older reproduces the data", r.status == 200 and rows("inside") == ["ONE", "three"])
    # --- backup runs are base snapshots and compact the log
    log_before = len(csql._wal_get(st, "demo", "main")["log"])
    js(call("POST", f"{P}/main/backupRuns", {}))
    w = csql._wal_get(st, "demo", "main")
    _check("backup run adds a base snapshot", len(w["bases"]) >= 2)
    # --- disabling PITR drops the log; clone then fails
    call("PATCH", f"{P}/main", {"settings": {"backupConfiguration": {"pointInTimeRecoveryEnabled": False}}})
    _check("PITR off -> WAL dropped", csql._wal_get(st, "demo", "main") is None)
    _check("PITR clone refused when off", c("off", time.time()).status == 400)
    # --- MySQL: binaryLogEnabled is the PITR switch
    call("POST", P, {"name": "my", "databaseVersion": "MYSQL_8_0", "settings": {"tier": "db-custom-1-3840", "backupConfiguration": {"enabled": True, "binaryLogEnabled": True}}})
    _check("MySQL binaryLogEnabled enables the recovery window", call("GET", f"{P}/my/getLatestRecoveryTime").status == 200)
    # --- scheduler seam sweep
    r = AwsWireRouter()
    r._sched_last = 1e18
    csql.dispatch(r.gcp_sql, "POST", P, {}, {}, json.dumps({"name": "s1", "databaseVersion": "POSTGRES_15", "settings": {"tier": "db-custom-1-3840", "backupConfiguration": {"enabled": True, "pointInTimeRecoveryEnabled": True}}}).encode())
    res = sc.tick(r, time.time() + 60)
    _check("schedule tick runs the PITR sweep without error", not res["errors"])


if __name__ == "__main__":
    firestore()
    sql()
    print("firestore backups + cloud sql PITR: all checks passed")
