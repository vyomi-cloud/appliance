"""RDS point-in-time restore that REALLY time-travels, through a real boto3 `rds` client (wire router, no sockets).

Data is written through the RDS data plane (`rds_core.execute_sql` -- what the Data API / query editor / relay use); the
restored instance must hold the rows AS OF RestoreTime (base snapshot + write-ahead-log replay), the window is computed
from the real log, and every validation failure carries the real error code."""
import os
import sys
import time
from datetime import datetime, timezone

import pytest
from botocore.exceptions import ClientError

sys.path.insert(0, os.path.dirname(__file__))
from _wire_boto import make_clients  # noqa: E402

from core import rds_core  # noqa: E402


def _code(e):
    return e.value.response["Error"]["Code"]


def _env():
    router, client = make_clients()
    return router, client("rds")


def _sql(router, db, sql, params=None):
    r = rds_core.execute_sql(router.rds, db, sql, params)
    assert r.get("ok"), r
    return r


def _rows(router, db, sql="SELECT id, v FROM t ORDER BY id"):
    return [tuple(x) for x in _sql(router, db, sql)["rows"]]


def _dt(ts):
    return datetime.fromtimestamp(ts, timezone.utc)


def _mk(rds, ident="src", retention=7, **kw):
    return rds.create_db_instance(DBInstanceIdentifier=ident, DBInstanceClass="db.t3.micro", Engine="postgres", MasterUsername="a",
                                  MasterUserPassword="Passw0rd!", AllocatedStorage=20, BackupRetentionPeriod=retention, **kw)["DBInstance"]


def _history(router, db="src"):
    """create table + 3 rows (t1), then update + delete + new row (t2). -> (t_before_anything, t1, t2)"""
    t0 = time.time()
    time.sleep(0.03)
    _sql(router, db, "CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
    _sql(router, db, "INSERT INTO t VALUES (1, 'a')")
    _sql(router, db, "INSERT INTO t VALUES (2, 'b')")
    _sql(router, db, "INSERT INTO t VALUES (?, ?)", [3, "c"])
    time.sleep(0.03)
    t1 = time.time()
    time.sleep(0.03)
    _sql(router, db, "UPDATE t SET v = 'B2' WHERE id = 2")
    _sql(router, db, "DELETE FROM t WHERE id = 1")
    _sql(router, db, "INSERT INTO t VALUES (4, 'd')")
    time.sleep(0.03)
    return t0, t1, time.time()


def test_instance_pitr_restores_data_as_of_the_instant():
    router, rds = _env()
    _mk(rds)
    t0, t1, t2 = _history(router)
    assert _rows(router, "src") == [(2, "B2"), (3, "c"), (4, "d")]

    r = rds.restore_db_instance_to_point_in_time(SourceDBInstanceIdentifier="src", TargetDBInstanceIdentifier="at-t1", RestoreTime=_dt(t1))["DBInstance"]
    assert r["DBInstanceIdentifier"] == "at-t1" and r["DbiResourceId"] != rds.describe_db_instances(DBInstanceIdentifier="src")["DBInstances"][0]["DbiResourceId"]
    assert _rows(router, "at-t1") == [(1, "a"), (2, "b"), (3, "c")]          # the historical rows

    rds.restore_db_instance_to_point_in_time(SourceDBInstanceIdentifier="src", TargetDBInstanceIdentifier="latest", UseLatestRestorableTime=True)
    assert _rows(router, "latest") == [(2, "B2"), (3, "c"), (4, "d")]       # the current rows

    rds.restore_db_instance_to_point_in_time(SourceDBInstanceIdentifier="src", TargetDBInstanceIdentifier="at-t2", RestoreTime=_dt(t2))
    assert _rows(router, "at-t2") == [(2, "B2"), (3, "c"), (4, "d")]
    # the restored copy is independent: writing to it does not touch the source
    _sql(router, "at-t1", "INSERT INTO t VALUES (9, 'z')")
    assert _rows(router, "src") == [(2, "B2"), (3, "c"), (4, "d")]
    # ... and it is itself a backed-up instance (its own history starts at the restore)
    assert rds.describe_db_instances(DBInstanceIdentifier="at-t1")["DBInstances"][0]["BackupRetentionPeriod"] == 7


def test_restore_before_any_write_is_the_creation_state():
    router, rds = _env()
    _mk(rds)
    time.sleep(1.1)   # InstanceCreateTime has 1 s resolution
    t_pre = time.time()
    time.sleep(0.03)
    _history(router)
    rds.restore_db_instance_to_point_in_time(SourceDBInstanceIdentifier="src", TargetDBInstanceIdentifier="empty", RestoreTime=_dt(t_pre))
    assert _sql(router, "empty", "SELECT name FROM sqlite_master WHERE type='table'")["rows"] == []


def test_window_validation_and_error_codes():
    router, rds = _env()
    _mk(rds)
    _history(router)
    d = rds.describe_db_instances(DBInstanceIdentifier="src")["DBInstances"][0]
    assert d["LatestRestorableTime"]
    ab = rds.describe_db_instance_automated_backups(DBInstanceIdentifier="src")["DBInstanceAutomatedBackups"][0]
    assert ab["RestoreWindow"]["EarliestTime"] < ab["RestoreWindow"]["LatestTime"]
    assert ab["Status"] == "active" and ab["BackupRetentionPeriod"] == 7 and ab["DBInstanceAutomatedBackupsArn"].startswith("arn:aws:rds:")

    def restore(tgt, **kw):
        return rds.restore_db_instance_to_point_in_time(SourceDBInstanceIdentifier="src", TargetDBInstanceIdentifier=tgt, **kw)

    with pytest.raises(ClientError) as e:
        restore("x1", RestoreTime=_dt(time.time() - 40 * 86400))
    assert _code(e) == "InvalidRestoreFault" and "earliest restorable time" in str(e.value)
    with pytest.raises(ClientError) as e:
        restore("x2", RestoreTime=_dt(time.time() + 3600))
    assert _code(e) == "InvalidRestoreFault"
    with pytest.raises(ClientError) as e:
        restore("x3", RestoreTime=_dt(time.time() - 5), UseLatestRestorableTime=True)
    assert _code(e) == "InvalidParameterCombination"
    with pytest.raises(ClientError) as e:
        restore("x4")
    assert _code(e) == "InvalidParameterCombination"
    restore("ok1", UseLatestRestorableTime=True)
    with pytest.raises(ClientError) as e:
        restore("ok1", UseLatestRestorableTime=True)
    assert _code(e) == "DBInstanceAlreadyExists"
    with pytest.raises(ClientError) as e:
        rds.restore_db_instance_to_point_in_time(SourceDBInstanceIdentifier="nope", TargetDBInstanceIdentifier="x5", UseLatestRestorableTime=True)
    assert _code(e) == "DBInstanceNotFound"
    with pytest.raises(ClientError) as e:
        rds.restore_db_instance_to_point_in_time(TargetDBInstanceIdentifier="x6", UseLatestRestorableTime=True)
    assert _code(e) == "InvalidParameterCombination"
    with pytest.raises(ClientError) as e:
        rds.restore_db_instance_to_point_in_time(SourceDBInstanceIdentifier="src", SourceDbiResourceId="db-X", TargetDBInstanceIdentifier="x7", UseLatestRestorableTime=True)
    assert _code(e) == "InvalidParameterCombination"
    _mk(rds, "noback", retention=0)
    with pytest.raises(ClientError) as e:
        rds.restore_db_instance_to_point_in_time(SourceDBInstanceIdentifier="noback", TargetDBInstanceIdentifier="x8", UseLatestRestorableTime=True)
    assert _code(e) == "PointInTimeRestoreNotEnabled"
    assert rds.describe_db_instance_automated_backups(DBInstanceIdentifier="noback")["DBInstanceAutomatedBackups"] == []


def test_source_by_resource_id_and_automated_backups_arn():
    router, rds = _env()
    _mk(rds)
    _t0, t1, _t2 = _history(router)
    rid = rds.describe_db_instances(DBInstanceIdentifier="src")["DBInstances"][0]["DbiResourceId"]
    rds.restore_db_instance_to_point_in_time(SourceDbiResourceId=rid, TargetDBInstanceIdentifier="by-rid", RestoreTime=_dt(t1))
    assert _rows(router, "by-rid") == [(1, "a"), (2, "b"), (3, "c")]
    arn = rds.describe_db_instance_automated_backups(DbiResourceId=rid)["DBInstanceAutomatedBackups"][0]["DBInstanceAutomatedBackupsArn"]
    rds.restore_db_instance_to_point_in_time(SourceDBInstanceAutomatedBackupsArn=arn, TargetDBInstanceIdentifier="by-arn", RestoreTime=_dt(t1))
    assert _rows(router, "by-arn") == [(1, "a"), (2, "b"), (3, "c")]
    with pytest.raises(ClientError) as e:
        rds.restore_db_instance_to_point_in_time(SourceDbiResourceId="db-NOPE", TargetDBInstanceIdentifier="x", UseLatestRestorableTime=True)
    assert _code(e) == "DBInstanceAutomatedBackupNotFound"


def test_deleted_instance_retained_automated_backup_can_still_be_restored():
    router, rds = _env()
    _mk(rds)
    _t0, t1, t2 = _history(router)
    rid = rds.describe_db_instances(DBInstanceIdentifier="src")["DBInstances"][0]["DbiResourceId"]
    rds.delete_db_instance(DBInstanceIdentifier="src", SkipFinalSnapshot=True, DeleteAutomatedBackups=False)
    ab = rds.describe_db_instance_automated_backups(DbiResourceId=rid)["DBInstanceAutomatedBackups"][0]
    assert ab["Status"] == "retained" and ab["DBInstanceIdentifier"] == "src"
    rds.restore_db_instance_to_point_in_time(SourceDbiResourceId=rid, TargetDBInstanceIdentifier="from-dead", RestoreTime=_dt(t1))
    assert _rows(router, "from-dead") == [(1, "a"), (2, "b"), (3, "c")]
    rds.restore_db_instance_to_point_in_time(SourceDbiResourceId=rid, TargetDBInstanceIdentifier="dead-latest", UseLatestRestorableTime=True)
    assert _rows(router, "dead-latest") == [(2, "B2"), (3, "c"), (4, "d")]       # LatestRestorableTime = the deletion
    rds.delete_db_instance_automated_backup(DbiResourceId=rid)
    with pytest.raises(ClientError) as e:
        rds.restore_db_instance_to_point_in_time(SourceDbiResourceId=rid, TargetDBInstanceIdentifier="again", UseLatestRestorableTime=True)
    assert _code(e) == "DBInstanceAutomatedBackupNotFound"
    # the default (DeleteAutomatedBackups=true) removes the backups with the instance
    _mk(rds, "gone")
    rid2 = rds.describe_db_instances(DBInstanceIdentifier="gone")["DBInstances"][0]["DbiResourceId"]
    rds.delete_db_instance(DBInstanceIdentifier="gone", SkipFinalSnapshot=True)
    with pytest.raises(ClientError) as e:
        rds.describe_db_instance_automated_backups(DbiResourceId=rid2)
    assert _code(e) == "DBInstanceAutomatedBackupNotFound"


def test_aurora_cluster_pitr_seeds_the_restored_writer_with_historical_rows():
    router, rds = _env()
    rds.create_db_cluster(DBClusterIdentifier="c1", Engine="aurora-postgresql", MasterUsername="admin", MasterUserPassword="Passw0rd!", BackupRetentionPeriod=5)
    rds.create_db_instance(DBInstanceIdentifier="w", DBInstanceClass="db.r5.large", Engine="aurora-postgresql", DBClusterIdentifier="c1")
    _t0, t1, t2 = _history(router, "w")
    c = rds.describe_db_clusters(DBClusterIdentifier="c1")["DBClusters"][0]
    assert c["EarliestRestorableTime"] < c["LatestRestorableTime"]

    with pytest.raises(ClientError) as e:
        rds.restore_db_cluster_to_point_in_time(DBClusterIdentifier="c-bad", SourceDBClusterIdentifier="c1", RestoreToTime=_dt(time.time() - 30 * 86400))
    assert _code(e) == "InvalidRestoreFault"
    with pytest.raises(ClientError) as e:
        rds.restore_db_cluster_to_point_in_time(DBClusterIdentifier="c-bad", SourceDBClusterIdentifier="c1", RestoreToTime=_dt(t1), UseLatestRestorableTime=True)
    assert _code(e) == "InvalidParameterCombination"
    with pytest.raises(ClientError) as e:
        rds.restore_db_cluster_to_point_in_time(DBClusterIdentifier="c1", SourceDBClusterIdentifier="c1", UseLatestRestorableTime=True)
    assert _code(e) == "DBClusterAlreadyExistsFault"

    r = rds.restore_db_cluster_to_point_in_time(DBClusterIdentifier="c-t1", SourceDBClusterIdentifier="c1", RestoreToTime=_dt(t1))["DBCluster"]
    assert r["DBClusterIdentifier"] == "c-t1" and r["DBClusterMembers"] == []
    rds.create_db_instance(DBInstanceIdentifier="w2", DBInstanceClass="db.r5.large", Engine="aurora-postgresql", DBClusterIdentifier="c-t1")
    assert _rows(router, "w2") == [(1, "a"), (2, "b"), (3, "c")]
    rds.restore_db_cluster_to_point_in_time(DBClusterIdentifier="c-now", SourceDBClusterIdentifier="c1", UseLatestRestorableTime=True)
    rds.create_db_instance(DBInstanceIdentifier="w3", DBInstanceClass="db.r5.large", Engine="aurora-postgresql", DBClusterIdentifier="c-now")
    assert _rows(router, "w3") == [(2, "B2"), (3, "c"), (4, "d")]
