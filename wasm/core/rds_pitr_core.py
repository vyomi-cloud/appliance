# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""RDS point-in-time restore that really time-travels (Nano / dev_server / unified-ingress core, substrate-free).

The data plane (``rds_core.execute_sql`` / ``aexecute_sql`` and the Data API transaction calls) feeds this module:

* BASE SNAPSHOT -- before a mutating statement, a full dump of the instance's tables (``sql_store.dump_tables``) is kept when
  the newest base is older than ``BASE_EVERY_S`` (10 min). The first base is stamped with the instance's creation time (no
  tracked write happened before it, so the state is the creation state).
* WRITE-AHEAD LOG -- after every SUCCESSFUL mutating statement ``(ts, sql, params)`` is appended. Statements run inside an
  explicit Data API transaction are held back and enter the log at CommitTransaction (RollbackTransaction discards them).
* RESTORE = the latest base at or before the instant + replay of the log up to it, applied to the new instance's own engine
  (sqlite3 in Nano/offline, PGlite through the async twins, MySQL-family through the sqlite companion + dialect translation).
* WINDOW -- ``EarliestRestorableTime`` / ``LatestRestorableTime`` are computed from the real log, bounded by the instance's
  ``BackupRetentionPeriod`` (1-35 days): old bases beyond the window are compacted away (the newest base older than the window
  start is kept so the window start stays restorable), old bases are thinned (all < 1 h, hourly < 1 d, daily beyond) and a base
  is taken lazily on writes (the scheduler seam is not needed: no wall-clock fire is required for correctness).
* RETAINED AUTOMATED BACKUPS -- ``DeleteDBInstance(DeleteAutomatedBackups=false)`` keeps the WAL under a retained
  ``DBInstanceAutomatedBackup`` (status ``retained``, ``LatestTime`` = deletion); restore from it by ``SourceDbiResourceId`` or
  ``SourceDBInstanceAutomatedBackupsArn``; it expires ``BackupRetentionPeriod`` days after deletion.

Honest limits: WAL/bases live in process memory beside the SqlStore (like the engine data) so they do not survive an
appliance restart (the window then restarts at the next write); writes that bypass ``rds_core`` (a native Postgres/MySQL wire
connection straight to the engine, ``db_endpoints``) are not logged; WAL hard cap ``MAX_LOG`` statements -- beyond it the
window is shortened (a fresh base is taken and older history dropped); table dumps carry tables + rows, not sequences,
indexes beyond the stored DDL, or users.
"""
from __future__ import annotations

import re
import time
import uuid
from datetime import datetime, timezone

BASE_EVERY_S = 600
MAX_LOG = 20000
MAX_BASES = 200
DAY = 86400
MAX_RETENTION_DAYS = 35

_READ_RE = re.compile(r"^\s*\(?\s*(select|show|explain|describe|desc|values|set|use|begin|commit|rollback|start|pragma|savepoint|release)\b", re.I)
_CTE_WRITE_RE = re.compile(r"\b(insert|update|delete|replace|create|drop|alter|truncate)\b", re.I)


def _R():
    try:
        from core import rds_core as r
    except ImportError:  # pragma: no cover - Pyodide flat layout
        import rds_core as r  # type: ignore
    return r


def _sq():
    try:
        from core import sql_store as s
    except ImportError:  # pragma: no cover - Pyodide flat layout
        import sql_store as s  # type: ignore
    return s


def _state(store):
    st = store.__dict__.get("_pitr")
    if st is None:
        st = {"bases": {}, "log": {}, "dirty": set(), "tx": {}, "pending": {}, "seeds": {}, "retained": {}, "suppress": 0}
        store.__dict__["_pitr"] = st
    return st


def _err(code, msg, status=400):
    raise _R().RdsError(code, msg, status)


def _iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{int((ts % 1) * 1000):03d}Z"


def parse_time(v, what="RestoreTime"):
    """ISO-8601 string or epoch number -> epoch seconds (naive = UTC)."""
    try:
        if isinstance(v, (int, float)):
            return float(v)
        s = str(v).strip()
        if re.fullmatch(r"-?\d+(\.\d+)?", s):
            return float(s)
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.timestamp()
    except Exception:  # noqa: BLE001
        _err("InvalidParameterValue", f"Invalid {what}: {v}")


def _created_ts(db):
    try:
        return parse_time(db.get("created") or db.get("ClusterCreateTime"))
    except Exception:  # noqa: BLE001
        return time.time()


def retention_days(db):
    try:
        return max(0, min(MAX_RETENTION_DAYS, int(db.get("backup_retention_period", 0))))
    except (TypeError, ValueError):
        return 0


def is_mutating(sql):
    s = str(sql or "")
    if not s.strip():
        return False
    if s.lstrip().lower().startswith("with"):
        return bool(_CTE_WRITE_RE.search(s))
    return not _READ_RE.match(s)


# ── recording (called by the rds_core data plane) ───────────────────────────────────────
def _drop_wal(st, db_id):
    st["bases"].pop(db_id, None)
    st["log"].pop(db_id, None)


def _prep(store, db_id, sql):
    """-> (db, st, need_base) or None when this statement is not tracked."""
    if not is_mutating(sql):
        return None
    st = _state(store)
    if st["suppress"]:
        return None
    db = store.get_instance(db_id)
    if not db:
        return None
    if retention_days(db) < 1:           # automated backups off: the history is no longer continuous
        _drop_wal(st, db_id)
        st["dirty"].add(db_id)
        return None
    log = st["log"].get(db_id, [])
    bases = st["bases"].get(db_id) or []
    now = time.time()
    need = (not bases) or now - bases[-1][0] > BASE_EVERY_S or len(log) >= MAX_LOG
    return db, st, need


def _add_base(st, db, db_id, tables, now):
    bases = st["bases"].setdefault(db_id, [])
    ts = now
    if not bases and db_id not in st["dirty"]:
        ts = min(now, _created_ts(db))   # nothing tracked happened before: this IS the creation state
    bases.append((ts, tables))
    st["dirty"].discard(db_id)
    _compact(st, db, db_id, now)


def _compact(st, db, db_id, now):
    bases, log = st["bases"].get(db_id) or [], st["log"].get(db_id) or []
    if not bases:
        return
    start = now - retention_days(db) * DAY
    older = [b for b in bases if b[0] < start]
    keep = [b for b in bases if b[0] >= start]
    if older:
        keep.insert(0, older[-1])
    thinned, last_ts = [], None
    for i, b in enumerate(keep):
        age = now - b[0]
        gap = 0 if age < 3600 else (3600 if age < DAY else DAY)
        if i == 0 or i == len(keep) - 1 or last_ts is None or b[0] - last_ts >= gap:
            thinned.append(b)
            last_ts = b[0]
    st["bases"][db_id] = thinned[-MAX_BASES:]
    first = st["bases"][db_id][0][0]
    st["log"][db_id] = [e for e in log if e[0] > first]


def pre_write(store, db_id, sql):
    """Sync: before a mutating statement. -> True when the statement must be logged afterwards."""
    p = _prep(store, db_id, sql)
    if p is None:
        return False
    db, st, need = p
    if need:
        try:
            tables = _sq().dump_tables(store, db_id)
        except Exception:  # noqa: BLE001 - no engine to dump (e.g. async-only store on the sync path): not trackable
            st["dirty"].add(db_id)
            return False
        _finish_base(st, db, db_id, tables)
    return True


async def apre_write(store, db_id, sql):
    p = _prep(store, db_id, sql)
    if p is None:
        return False
    db, st, need = p
    if need:
        try:
            tables = await _sq().adump_tables(store, db_id)
        except Exception:  # noqa: BLE001
            st["dirty"].add(db_id)
            return False
        _finish_base(st, db, db_id, tables)
    return True


def _finish_base(st, db, db_id, tables):
    now = time.time()
    if len(st["log"].get(db_id, [])) >= MAX_LOG:
        st["bases"][db_id] = []
        st["log"][db_id] = []
        st["dirty"].add(db_id)           # window restarts at the fresh base (stamped now)
    _add_base(st, db, db_id, tables, now)


def post_write(store, db_id, sql, params):
    st = _state(store)
    st["log"].setdefault(db_id, []).append((time.time(), sql, list(params) if params else None))


# explicit Data API transactions ------------------------------------------------------------
async def abegin(store, db_id):
    """Keep a base BEFORE the transaction's first statement (a pure no-op when one is fresh)."""
    await apre_write(store, db_id, "INSERT")   # a write is about to happen on this connection


def tx_statement(store, tx_id, db_id, sql, params):
    if is_mutating(sql) and not _state(store)["suppress"]:
        _state(store)["tx"].setdefault(tx_id, []).append((db_id, sql, list(params) if params else None))


def tx_commit(store, tx_id):
    st = _state(store)
    for db_id, sql, params in st["tx"].pop(tx_id, []):
        db = store.get_instance(db_id)
        if db and retention_days(db) >= 1:
            st["log"].setdefault(db_id, []).append((time.time(), sql, params))
        elif db:
            st["dirty"].add(db_id)


def tx_rollback(store, tx_id):
    _state(store)["tx"].pop(tx_id, None)


# ── the restorable window ───────────────────────────────────────────────────────────────
def window(store, db):
    """(earliest, latest) epoch seconds for a LIVE instance record, or None without automated backups."""
    days = retention_days(db)
    if days < 1:
        return None
    st = _state(store)
    db_id = db["db_instance_identifier"]
    now = time.time()
    bases = st["bases"].get(db_id) or []
    lo = bases[0][0] if bases else (now if db_id in st["dirty"] else _created_ts(db))
    lo = max(lo, now - days * DAY)
    hi = now if db.get("db_instance_status") == "available" else min(now, parse_time(db.get("updated") or db.get("created")))
    return min(lo, hi), hi


def window_iso(store, db):
    w = window(store, db)
    return (_iso(w[0]), _iso(w[1])) if w else (None, None)


def validate_instant(when, lo, hi):
    if when < lo - 0.001 or when > hi + 0.001:   # 1 ms of clock/format slack (timestamps travel as microsecond strings)
        _err("InvalidRestoreFault",
             f"Cannot restore to {_iso(when)}: the time must be between the earliest restorable time {_iso(lo)} and the latest "
             f"restorable time {_iso(hi)}.")


# ── restore plan + apply ────────────────────────────────────────────────────────────────
def plan(store, key, when, captured=None, retained=None, db=None):
    """The data AS OF `when`: {'tables': [...], 'replay': [(sql, params)...]}."""
    st = retained if retained is not None else _state(store)
    bases = (st["bases"].get(key) if retained is None else retained.get("bases")) or []
    log = (st["log"].get(key) if retained is None else retained.get("log")) or []
    if not bases:
        if captured is not None:
            return {"tables": captured, "replay": []}
        try:
            return {"tables": _sq().dump_tables(store, key), "replay": []}
        except Exception:  # noqa: BLE001
            return {"tables": [], "replay": []}
    pick = None
    for b in bases:
        if b[0] <= when:
            pick = b
    if pick is None:
        pick = bases[0]
    return {"tables": pick[1] or [], "replay": [(e[1], e[2]) for e in log if pick[0] < e[0] <= when + 1e-6]}


def _dump_script(store, db_id, tables):
    sq = _sq()
    es = sq.engine_store_for(store, db_id)
    return es, sq.split_sql(sq.sql_dump(tables or [], sq.engine_dialect(es), "RDS point-in-time restore base"))


def apply_plan(store, db_id, pl):
    """Sync: load the base tables then replay the log into `db_id`'s own engine. -> replay error count."""
    st = _state(store)
    es, stmts = _dump_script(store, db_id, pl["tables"])
    for s in stmts:
        es.execute_sql(db_id, s)
    errs = 0
    st["suppress"] += 1
    try:
        for sql, params in pl["replay"]:
            if not _R().execute_sql(store, db_id, sql, params).get("ok"):
                errs += 1
    finally:
        st["suppress"] -= 1
    return errs


async def aapply_plan(store, db_id, pl):
    st = _state(store)
    es, stmts = _dump_script(store, db_id, pl["tables"])
    for s in stmts:
        await es.aexecute_sql(db_id, s)
    errs = 0
    st["suppress"] += 1
    try:
        for sql, params in pl["replay"]:
            if not (await _R().aexecute_sql(store, db_id, sql, params)).get("ok"):
                errs += 1
    finally:
        st["suppress"] -= 1
    return errs


def deliver(store, db_id, pl):
    """Apply now on a synchronous engine; an async engine (PGlite) is flushed by adispatch (`aflush`)."""
    if _sq().is_async_engine(store):
        _state(store)["pending"][db_id] = pl
        return
    errs = apply_plan(store, db_id, pl)
    rec = store.get_instance(db_id)
    if rec is not None and errs:
        rec["pitr_replay_errors"] = errs


async def aflush(store):
    st = _state(store)
    for db_id, pl in list(st["pending"].items()):
        st["pending"].pop(db_id, None)
        if store.get_instance(db_id) is None:
            continue
        errs = await aapply_plan(store, db_id, pl)
        if errs:
            store.get_instance(db_id)["pitr_replay_errors"] = errs


# ── deleted instances: retained automated backups ───────────────────────────────────────
def pre_delete(store, db, params):
    """Before DeleteDBInstance drops the engine: stage the retained backup when DeleteAutomatedBackups=false."""
    st = _state(store)
    db_id = db["db_instance_identifier"]
    if str(params.get("DeleteAutomatedBackups", "true")).lower() != "false" or retention_days(db) < 1:
        return None
    bases = list(st["bases"].get(db_id) or [])
    if not bases:       # never written through the tracked plane: the creation state IS the final state
        try:
            bases = [(_created_ts(db), _sq().dump_tables(store, db_id))]
        except Exception:  # noqa: BLE001
            bases = [(_created_ts(db), [])]
    arn = f"arn:aws:rds:us-east-1:{store.account_id}:auto-backup:ab-{uuid.uuid4().hex[:26].upper()}"
    return {"arn": arn, "record": dict(db), "bases": bases, "log": list(st["log"].get(db_id) or []), "deleted": time.time()}


def commit_delete(store, db, staged):
    """The delete succeeded: keep the staged backup (if any) and drop the live WAL."""
    st = _state(store)
    db_id = db["db_instance_identifier"]
    if staged:
        staged["deleted"] = time.time()
        st["retained"][staged["arn"]] = staged
    _drop_wal(st, db_id)
    st["dirty"].discard(db_id)


def _expire(store):
    st = _state(store)
    now = time.time()
    for arn, r in list(st["retained"].items()):
        if now > r["deleted"] + retention_days(r["record"]) * DAY:
            st["retained"].pop(arn, None)


def retained_list(store):
    _expire(store)
    return list(_state(store)["retained"].values())


def retained_find(store, resource_id=None, arn=None, db_id=None):
    for r in sorted(retained_list(store), key=lambda x: -x["deleted"]):
        rec = r["record"]
        if arn and r["arn"] == arn or resource_id and rec.get("dbi_resource_id") == resource_id or db_id and rec["db_instance_identifier"] == db_id:
            return r
    return None


def retained_window(r):
    lo = r["bases"][0][0] if r["bases"] else _created_ts(r["record"])
    return max(lo, r["deleted"] - retention_days(r["record"]) * DAY), r["deleted"]


def retained_delete(store, key):
    st = _state(store)
    r = next((x for x in retained_list(store) if x["arn"] == key or x["record"].get("dbi_resource_id") == key), None)
    if r:
        st["retained"].pop(r["arn"], None)
    return r


# ── XML helpers ─────────────────────────────────────────────────────────────────────────
def backup_dict(store, db):
    """A DBInstanceAutomatedBackup view of a LIVE instance."""
    lo, hi = window_iso(store, db)
    return {"db": db, "earliest": lo or db.get("created", ""), "latest": hi or db.get("updated", db.get("created", "")),
            "status": "active", "arn": automated_arn(store, db)}


def automated_arn(store, db):
    rid = db.get("dbi_resource_id") or db["db_instance_identifier"]
    return f"arn:aws:rds:us-east-1:{store.account_id}:auto-backup:ab-{re.sub(r'[^A-Za-z0-9]', '', str(rid)).upper()[:26]}"


def backup_xml(view):
    R = _R()
    db, el = view["db"], R._el
    return "".join([
        "<DBInstanceAutomatedBackup>",
        el("DBInstanceArn", db.get("db_instance_arn", "")),
        el("DbiResourceId", db.get("dbi_resource_id") or db["db_instance_identifier"]),
        el("Region", "us-east-1"),
        el("DBInstanceIdentifier", db["db_instance_identifier"]),
        "<RestoreWindow>", el("EarliestTime", view["earliest"]), el("LatestTime", view["latest"]), "</RestoreWindow>",
        el("AllocatedStorage", db.get("allocated_storage", 20)),
        el("Status", view["status"]),
        el("Port", db.get("endpoint_port", 5432)),
        el("AvailabilityZone", db.get("availability_zone", "us-east-1a")),
        el("InstanceCreateTime", db.get("created", "")),
        el("MasterUsername", db.get("master_username", "admin")),
        el("Engine", db.get("engine", "postgres")),
        el("EngineVersion", db.get("engine_version", "16.4")),
        el("Encrypted", str(bool(db.get("storage_encrypted"))).lower()),
        el("StorageType", db.get("storage_type", "gp3")),
        el("BackupRetentionPeriod", db.get("backup_retention_period", 0)),
        el("DBInstanceAutomatedBackupsArn", view["arn"]),
        # kept for the v4 console list (reads these two names)
        el("EarliestRestorableTime", view["earliest"]), el("LatestRestorableTime", view["latest"]),
        "</DBInstanceAutomatedBackup>",
    ])


def retained_view(r):
    lo, hi = retained_window(r)
    return {"db": r["record"], "earliest": _iso(lo), "latest": _iso(hi), "status": "retained", "arn": r["arn"]}


def describe_backups(store, params):
    """DescribeDBInstanceAutomatedBackups: live instances with retention >= 1 + retained backups of deleted ones."""
    db_id = str(params.get("DBInstanceIdentifier", "")).strip()
    rid = str(params.get("DbiResourceId", "")).strip()
    arn = str(params.get("DBInstanceAutomatedBackupsArn", "")).strip()
    views = []
    for i in store.instance_ids():
        d = store.get_instance(i)
        if d and retention_days(d) >= 1:
            views.append(backup_dict(store, d))
    views += [retained_view(r) for r in retained_list(store)]

    def keep(v):
        d = v["db"]
        return ((not db_id or d["db_instance_identifier"] == db_id) and (not rid or (d.get("dbi_resource_id") or d["db_instance_identifier"]) == rid)
                and (not arn or v["arn"] == arn))
    out = [v for v in views if keep(v)]
    if (rid or arn) and not out:
        _err("DBInstanceAutomatedBackupNotFound", "No automated backup matches the given identifier.", 404)
    return "<DBInstanceAutomatedBackups>" + "".join(backup_xml(v) for v in out) + "</DBInstanceAutomatedBackups>"
