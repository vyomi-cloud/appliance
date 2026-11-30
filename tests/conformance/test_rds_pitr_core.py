"""RDS PITR core (base snapshot + write-ahead log): retention window, compaction, explicit transactions, the async engine
path (PGlite shape), MySQL family, WAL cap. Runs on host CPython and Pyodide (no boto3, no network).

Run on host: python3 tests/conformance/test_rds_pitr_core.py"""
import asyncio
import re
import time
from datetime import datetime, timezone

try:
    from core.sql_store import InMemorySqlStore
    from core import rds_core as rds
    from core import rds_pitr_core as pitr
except ImportError:  # pragma: no cover - Pyodide flat layout
    from sql_store import InMemorySqlStore  # type: ignore
    import rds_core as rds  # type: ignore
    import rds_pitr_core as pitr  # type: ignore


def _check(name, cond):
    if not cond:
        raise AssertionError(name)
    print(f"  ok  {name}")


def _iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _mk(st, ident="src", retention=7, engine="postgres"):
    r = rds.dispatch(st, {"Action": "CreateDBInstance", "DBInstanceIdentifier": ident, "Engine": engine, "MasterUsername": "a",
                          "MasterUserPassword": "Passw0rd!", "BackupRetentionPeriod": str(retention)})
    assert r.status == 200, r.body


def _restore(st, src, tgt, **kw):
    p = {"Action": "RestoreDBInstanceToPointInTime", "SourceDBInstanceIdentifier": src, "TargetDBInstanceIdentifier": tgt}
    p.update(kw)
    return rds.dispatch(st, p)


def _code(r):
    m = re.search(r"<Code>([^<]+)</Code>", r.body)
    return m.group(1) if m else None


def _rows(st, db, sql="SELECT id, v FROM t ORDER BY id"):
    r = rds.execute_sql(st, db, sql)
    assert r["ok"], r
    return [tuple(x) for x in r["rows"]]


def run() -> int:
    # 1. retention bounds the window; old bases are compacted but the window start stays restorable
    st = InMemorySqlStore()
    _mk(st, retention=1)
    rds.execute_sql(st, "src", "CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
    rds.execute_sql(st, "src", "INSERT INTO t VALUES (1, 'old')")
    s = pitr._state(st)
    shift = 3 * 86400                                     # age the recorded history by 3 days
    s["bases"]["src"] = [(b[0] - shift, b[1]) for b in s["bases"]["src"]]
    s["log"]["src"] = [(e[0] - shift, e[1], e[2]) for e in s["log"]["src"]]
    db = st.get_instance("src")
    db["created"] = _iso(time.time() - 4 * 86400)[:19] + ".000Z"
    lo, hi = pitr.window(st, db)
    _check("window start is bounded by BackupRetentionPeriod (1 day)", abs((hi - lo) - 86400) < 5)
    _check("restore older than the window -> InvalidRestoreFault", _code(_restore(st, "src", "z", RestoreTime=_iso(time.time() - 2 * 86400))) == "InvalidRestoreFault")
    rds.execute_sql(st, "src", "INSERT INTO t VALUES (2, 'new')")      # new write -> a fresh base; compaction keeps one old base
    _check("old base kept only once (window start restorable)", len(s["bases"]["src"]) == 2)
    _check("log entries older than the oldest kept base dropped", all(e[0] > s["bases"]["src"][0][0] for e in s["log"]["src"]))
    r = _restore(st, "src", "mid", RestoreTime=_iso(time.time() - 3600))
    _check("restore inside the (compacted) window works", r.status == 200)
    _check("... and holds the row written 3 days ago, not the later one", _rows(st, "mid") == [(1, "old")])

    # 2. base thinning keeps history restorable
    st = InMemorySqlStore()
    _mk(st, retention=35)
    rds.execute_sql(st, "src", "CREATE TABLE t (id INTEGER, v TEXT)")
    s = pitr._state(st)
    now = time.time()
    s["bases"]["src"] = [(now - 30 * 86400 + i * 600, []) for i in range(400)] + [(now - 100, [])]
    pitr._compact(s, st.get_instance("src"), "src", now)
    _check("old bases thinned (hourly < 1d, daily beyond)", len(s["bases"]["src"]) < 60)

    # 3. WAL hard cap shortens the window instead of growing
    st = InMemorySqlStore()
    _mk(st)
    rds.execute_sql(st, "src", "CREATE TABLE t (id INTEGER, v TEXT)")
    s = pitr._state(st)
    old_cap, pitr.MAX_LOG = pitr.MAX_LOG, 5
    try:
        for i in range(12):
            rds.execute_sql(st, "src", f"INSERT INTO t VALUES ({i}, 'x')")
        _check("WAL never exceeds the cap", len(s["log"]["src"]) <= 5)
        t = time.time()
        _check("restore after the cap is still exact", (_restore(st, "src", "cap", RestoreTime=_iso(t)).status == 200) and len(_rows(st, "cap")) == 12)
    finally:
        pitr.MAX_LOG = old_cap

    # 4. retention 0 breaks continuity honestly: the window restarts at the next tracked write
    st = InMemorySqlStore()
    _mk(st)
    rds.execute_sql(st, "src", "CREATE TABLE t (id INTEGER, v TEXT)")
    rds.dispatch(st, {"Action": "ModifyDBInstance", "DBInstanceIdentifier": "src", "BackupRetentionPeriod": "0"})
    t_gap = time.time()
    rds.execute_sql(st, "src", "INSERT INTO t VALUES (1, 'untracked')")
    time.sleep(0.02)
    rds.dispatch(st, {"Action": "ModifyDBInstance", "DBInstanceIdentifier": "src", "BackupRetentionPeriod": "3"})
    rds.execute_sql(st, "src", "INSERT INTO t VALUES (2, 'tracked')")
    lo, _hi = pitr.window(st, st.get_instance("src"))
    _check("window restarts after the untracked period", lo > t_gap)
    _check("restore before the gap rejected", _code(_restore(st, "src", "g", RestoreTime=_iso(t_gap))) == "InvalidRestoreFault")

    # 5. explicit Data API transactions: committed statements enter the log at commit, rolled-back ones never do
    async def tx_case():
        st = InMemorySqlStore()
        _mk(st)
        await rds.aexecute_sql(st, "src", "CREATE TABLE t (id INTEGER, v TEXT)")
        b = await rds.abegin_transaction(st, "src")
        await rds.aexecute_in_transaction(st, b["transactionId"], "INSERT INTO t VALUES (1, 'rolled')")
        await rds.arollback_transaction(st, b["transactionId"])
        b = await rds.abegin_transaction(st, "src")
        await rds.aexecute_in_transaction(st, b["transactionId"], "INSERT INTO t VALUES (2, 'kept')")
        await rds.acommit_transaction(st, b["transactionId"])
        t = time.time()
        r = await rds.adispatch(st, {"Action": "RestoreDBInstanceToPointInTime", "SourceDBInstanceIdentifier": "src",
                                     "TargetDBInstanceIdentifier": "tx", "RestoreTime": _iso(t)})
        return r.status, _rows(st, "tx")
    status, rows = asyncio.run(tx_case())
    _check("transactions: only the committed statement is replayed", status == 200 and rows == [(2, "kept")])

    # 6. the async engine path (PGlite shape: only aexecute_sql answers) restores through adispatch + aflush
    class AsyncStore(InMemorySqlStore):
        async def aexecute_sql(self, db_id, sql, params=None):
            return self.execute_sql(db_id, sql, params)

    async def async_case():
        st = AsyncStore()
        _mk(st)
        await rds.aexecute_sql(st, "src", "CREATE TABLE t (id INTEGER, v TEXT)")
        await rds.aexecute_sql(st, "src", "INSERT INTO t VALUES (1, 'a')")
        t1 = time.time()
        await asyncio.sleep(0.03)
        await rds.aexecute_sql(st, "src", "DELETE FROM t")
        r = await rds.adispatch(st, {"Action": "RestoreDBInstanceToPointInTime", "SourceDBInstanceIdentifier": "src",
                                     "TargetDBInstanceIdentifier": "pg-t1", "RestoreTime": _iso(t1)})
        return r.status, _rows(st, "pg-t1"), _rows(st, "src")
    status, rows, src_rows = asyncio.run(async_case())
    _check("async engine: restored instance holds the historical rows", status == 200 and rows == [(1, "a")] and src_rows == [])

    # 7. MySQL family (sqlite companion + dialect translation) time-travels too
    st = InMemorySqlStore()
    _mk(st, engine="mysql")
    for q in ("CREATE TABLE t (id INT AUTO_INCREMENT PRIMARY KEY, v VARCHAR(10))", "INSERT INTO t (v) VALUES ('one')"):
        assert rds.execute_sql(st, "src", q)["ok"]
    time.sleep(0.03)
    t1 = time.time()
    time.sleep(0.03)
    assert rds.execute_sql(st, "src", "INSERT INTO t (v) VALUES ('two')")["ok"]
    r = _restore(st, "src", "my", RestoreTime=_iso(t1))
    _check("mysql restore ok", r.status == 200)
    _check("mysql restored rows as of the instant", _rows(st, "my", "SELECT v FROM t ORDER BY id") == [("one",)])

    # 8. retained automated backups expire BackupRetentionPeriod days after deletion
    st = InMemorySqlStore()
    _mk(st, retention=2)
    rds.dispatch(st, {"Action": "DeleteDBInstance", "DBInstanceIdentifier": "src", "DeleteAutomatedBackups": "false"})
    _check("retained backup listed", len(pitr.retained_list(st)) == 1)
    pitr._state(st)["retained"][next(iter(pitr._state(st)["retained"]))]["deleted"] -= 3 * 86400
    _check("retained backup expired after retention days", pitr.retained_list(st) == [])

    # 9. read-only statements are never logged
    st = InMemorySqlStore()
    _mk(st)
    rds.execute_sql(st, "src", "CREATE TABLE t (id INTEGER, v TEXT)")
    n = len(pitr._state(st)["log"]["src"])
    rds.execute_sql(st, "src", "SELECT * FROM t")
    _check("SELECT not logged", len(pitr._state(st)["log"]["src"]) == n)
    print("rds pitr core: all green")
    return 0


def test_rds_pitr_core():
    assert run() == 0


if __name__ == "__main__":
    raise SystemExit(run())
