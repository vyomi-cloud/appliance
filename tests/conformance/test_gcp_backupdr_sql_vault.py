"""Backup and DR: Cloud SQL protected data source (REAL backup run + restore with row data) and vault-level controls
(effectiveTime lock, access restriction, updateMask, force delete, fetchUsable, pagination), plan patch + revisions, time zones.
Run: PYTHONPATH=. python tests/conformance/test_gcp_backupdr_sql_vault.py"""
import json
import time
from datetime import datetime, timedelta, timezone

from core import gcp_backupdr_core as bdr
from core import gcp_cloudsql_core as csql
from core import gcp_compute_instances_core as gce
from core.sql_store import InMemorySqlStore

P, L = "demo-proj", "us-central1"
B = "/v1/projects/%s/locations/%s" % (P, L)
store, sqs = gce.ComputeStore(), InMemorySqlStore()
store._sql_store = sqs


def ok(name, cond):
    if not cond:
        raise AssertionError(name)
    print("  ok ", name)


def call(method, path, body=None, q=None, now=None):
    r = bdr.dispatch(store, method, B + path, q or {}, {}, json.dumps(body).encode() if body is not None else b"", now=now)
    return r.status, json.loads(r.body.decode())


def sql(method, path, body=None):
    r = csql.dispatch(sqs, method, "/sql/v1beta4/projects/%s/instances%s" % (P, path), {}, {}, json.dumps(body).encode() if body is not None else b"")
    return r.status, json.loads(r.body)


def q(inst, stmt):
    return sql("POST", "/%s/query" % inst, {"sql": stmt})[1]


def rows(inst):
    return q(inst, "SELECT COUNT(*) FROM t")["rows"][0][0]


iso = lambda dt: dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")
now_dt = datetime.now(timezone.utc)

# ── Cloud SQL as a protected data source ────────────────────────────────────
sql("POST", "", {"name": "orders", "databaseVersion": "POSTGRES_15", "region": L, "settings": {"tier": "db-custom-1-3840"}})
q("orders", "CREATE TABLE t (id INTEGER)")
for i in (1, 2, 3):
    q("orders", "INSERT INTO t VALUES (%d)" % i)
ok("source has 3 rows", rows("orders") == 3)

st, b = call("POST", "/backupVaults", {"backupMinimumEnforcedRetentionDuration": "86400s", "accessRestriction": "WITHIN_PROJECT"}, {"backupVaultId": "dbv"})
ok("vault with WITHIN_PROJECT", st == 200 and b["response"]["accessRestriction"] == "WITHIN_PROJECT")
VAULT = b["response"]["name"]
rule = {"ruleId": "nightly", "backupRetentionDays": 7, "standardSchedule": {"recurrenceType": "DAILY", "backupWindow": {"startHourOfDay": 2, "endHourOfDay": 6}}}
st, b = call("POST", "/backupPlans", {"resourceType": "sqladmin.googleapis.com/Instance", "backupVault": VAULT, "backupRules": [rule]}, {"backupPlanId": "sqlplan"})
ok("Cloud SQL plan created", st == 200 and b["response"]["resourceType"] == "sqladmin.googleapis.com/Instance")
PLAN = b["response"]["name"]
asc = {"resourceType": "sqladmin.googleapis.com/Instance", "resource": "projects/%s/instances/orders" % P, "backupPlan": PLAN}
st, b = call("POST", "/backupPlanAssociations", dict(asc, resource="projects/%s/instances/ghost" % P), {"backupPlanAssociationId": "a-sql"})
ok("missing Cloud SQL instance 404", st == 404)
st, b = call("POST", "/backupPlanAssociations", dict(asc, resource="projects/other/instances/orders"), {"backupPlanAssociationId": "a-sql"})
ok("WITHIN_PROJECT / unknown project rejected", st in (404, 400))
t0 = time.time() - 3 * 86400
st, b = call("POST", "/backupPlanAssociations", asc, {"backupPlanAssociationId": "a-sql"}, now=t0)
ok("Cloud SQL association created", st == 200 and b["response"]["state"] == "ACTIVE")
DS = b["response"]["dataSource"]
st, b = call("GET", "/backupVaults/dbv/dataSources/%s" % DS.rsplit("/", 1)[-1])
dp = b["dataSourceGcpResource"]
ok("data source typed sqladmin Instance", dp["type"] == "sqladmin.googleapis.com/Instance" and dp["cloudSqlInstanceDatasourceProperties"]["databaseInstalledVersion"] == "POSTGRES_15")
st, b = call("POST", "/backupPlanAssociations", asc, {"backupPlanAssociationId": "a-sql2"})
ok("second plan on same instance 409", st == 409)

runs_before = len(csql._list_backup_ids(sqs, P, "orders"))
st, b = call("POST", "/backupPlanAssociations/a-sql:triggerBackup", {"ruleId": "nightly"})
ok("triggerBackup on Cloud SQL", st == 200 and b["response"]["backupType"] == "ON_DEMAND" and b["response"]["cloudSqlInstanceBackupProperties"]["sourceInstance"] == "projects/%s/instances/orders" % P)
BK = b["response"]["name"]
ok("backup holds real data, not an instance backup run", int(b["response"]["resourceSizeBytes"]) > 0 and len(csql._list_backup_ids(sqs, P, "orders")) == runs_before)
q("orders", "INSERT INTO t VALUES (4)")
q("orders", "INSERT INTO t VALUES (5)")
ok("source mutated after backup", rows("orders") == 5)

bn, ds = BK.rsplit("/", 1)[-1], DS.rsplit("/", 1)[-1]
st, b = call("POST", "/backupVaults/dbv/dataSources/%s/backups/%s:restore" % (ds, bn), {"cloudSqlInstanceRestoreProperties": {"name": "orders-restored"}})
ok("restore creates a NEW instance", st == 200 and b["response"]["targetResource"]["gcpResource"]["gcpResourcename"].endswith("/instances/orders-restored"))
ok("new instance exists, same engine, same data as at backup time", sql("GET", "/orders-restored")[1]["databaseVersion"] == "POSTGRES_15" and rows("orders-restored") == 3)
st, b = call("POST", "/backupVaults/dbv/dataSources/%s/backups/%s:restore" % (ds, bn), {})
ok("restore onto the source rewinds it", st == 200 and rows("orders") == 3)
sql("POST", "", {"name": "mysqlx", "databaseVersion": "MYSQL_8_0", "region": L, "settings": {"tier": "db-custom-1-3840"}})
st, b = call("POST", "/backupVaults/dbv/dataSources/%s/backups/%s:restore" % (ds, bn), {"cloudSqlInstanceRestoreProperties": {"name": "mysqlx"}})
ok("cross-engine restore rejected", st == 400 and b["error"]["status"] == "FAILED_PRECONDITION")
st, b = call("DELETE", "/backupVaults/dbv/dataSources/%s/backups/%s" % (ds, bn))
ok("enforced retention blocks backup delete", st == 400)

# backup outlives its instance
sql("DELETE", "/orders-restored")
st, b = call("POST", "/backupVaults/dbv/dataSources/%s/backups/%s:restore" % (ds, bn), {"cloudSqlInstanceRestoreProperties": {"name": "orders-again"}})
ok("backup restorable after instance deletion path (other name)", st == 200 and rows("orders-again") == 3)

# scheduled backup (association baseline 3 days ago -> one coalesced run)
st, b = call("GET", "/backupVaults/dbv/dataSources/%s/backups" % ds)
ok("scheduled Cloud SQL backup fired once", sum(1 for x in b["backups"] if x["backupType"] == "SCHEDULED") == 1)
ok("two backups listed", len(b["backups"]) == 2)

# ── vault controls ─────────────────────────────────────────────────────────
def mkvault(vid, **kw):
    body = {"backupMinimumEnforcedRetentionDuration": "86400s"}
    body.update(kw)
    return call("POST", "/backupVaults", body, {"backupVaultId": vid})


st, b = mkvault("bad1", accessRestriction="NOPE")
ok("invalid accessRestriction", st == 400)
st, b = mkvault("bad2", effectiveTime=iso(now_dt - timedelta(days=1)))
ok("past effectiveTime rejected", st == 400)
st, b = mkvault("lockv", effectiveTime=iso(now_dt + timedelta(days=1)), backupMinimumEnforcedRetentionDuration="259200s")
ok("vault with future effectiveTime", st == 200 and b["response"]["effectiveTime"])
st, b = call("PATCH", "/backupVaults/lockv", {"backupMinimumEnforcedRetentionDuration": "172800s"}, {"updateMask": "backupMinimumEnforcedRetentionDuration"})
ok("before effectiveTime the retention can be shortened", st == 200 and b["response"]["backupMinimumEnforcedRetentionDuration"] == "172800s")
st, b = call("PATCH", "/backupVaults/lockv", {"backupMinimumEnforcedRetentionDuration": "60s"}, {"updateMask": "backup_minimum_enforced_retention_duration"})
ok("below 1 day rejected (snake_case mask accepted)", st == 400 and "1 day" in b["error"]["message"])
st, b = call("PATCH", "/backupVaults/lockv", {"description": "x"}, {"updateMask": "name"})
ok("immutable field in updateMask rejected", st == 400)
st, b = call("PATCH", "/backupVaults/lockv", {"description": "ignored", "labels": {"a": "b"}}, {"updateMask": "labels"})
ok("updateMask limits the fields applied", st == 200 and b["response"]["labels"] == {"a": "b"} and b["response"]["description"] == "")
st, b = call("PATCH", "/backupVaults/lockv", {"description": "x", "etag": "stale"}, {"updateMask": "description"})
ok("stale etag ABORTED 409", st == 409 and b["error"]["status"] == "ABORTED")
st, b = call("PATCH", "/backupVaults/lockv", {"description": "dry"}, {"updateMask": "description", "validateOnly": "true"})
ok("validateOnly changes nothing", st == 200 and call("GET", "/backupVaults/lockv")[1]["description"] == "")
# lock it: effectiveTime in the past relative to a later clock
later = time.time() + 2 * 86400
st, b = call("PATCH", "/backupVaults/lockv", {"backupMinimumEnforcedRetentionDuration": "86400s"}, {"updateMask": "backupMinimumEnforcedRetentionDuration"}, now=later)
ok("after effectiveTime the retention can NOT be shortened", st == 400 and b["error"]["status"] == "FAILED_PRECONDITION" and "locked" in b["error"]["message"])
st, b = call("PATCH", "/backupVaults/lockv", {"backupMinimumEnforcedRetentionDuration": "345600s"}, {"updateMask": "backupMinimumEnforcedRetentionDuration"}, now=later)
ok("after effectiveTime it can be increased", st == 200 and b["response"]["backupMinimumEnforcedRetentionDuration"] == "345600s")
st, b = call("PATCH", "/backupVaults/lockv", {"effectiveTime": iso(now_dt + timedelta(days=30))}, {"updateMask": "effectiveTime"}, now=later)
ok("a locked vault's effectiveTime is fixed", st == 400)

# plan-vs-vault retention: raising the vault minimum above a plan rule is refused unless forced
st, b = call("PATCH", "/backupVaults/dbv", {"backupMinimumEnforcedRetentionDuration": "1209600s"}, {"updateMask": "backupMinimumEnforcedRetentionDuration"})
ok("raise above a plan's retention refused", st == 400 and "force" in b["error"]["message"])
st, b = call("PATCH", "/backupVaults/dbv", {"backupMinimumEnforcedRetentionDuration": "1209600s"}, {"updateMask": "backupMinimumEnforcedRetentionDuration", "force": "true"})
ok("force=true overrides the plan check", st == 200)

# delete rules
st, b = call("DELETE", "/backupVaults/dbv", q={"force": "true"})
ok("vault referenced by a plan cannot be deleted", st == 400 and "BackupPlan" in b["error"]["message"])
st, b = call("DELETE", "/backupVaults/dbv", q={"force": "true", "ignoreBackupPlanReferences": "true", "validateOnly": "true"})
ok("validateOnly delete keeps the vault", st == 200 and call("GET", "/backupVaults/dbv")[0] == 200)
st, b = call("DELETE", "/backupVaults/nope")
ok("delete missing 404", st == 404)
st, b = call("DELETE", "/backupVaults/nope", q={"allowMissing": "true"})
ok("allowMissing delete is a no-op", st == 200 and b["done"])
st, b = call("DELETE", "/backupVaults/dbv", q={"ignoreBackupPlanReferences": "true"})
ok("backups present need force", st == 400 and "force" in b["error"]["message"])
# unlocked vault: force overrides unexpired enforced retention; locked vault: never
st, b = call("DELETE", "/backupVaults/dbv", q={"force": "true", "ignoreBackupPlanReferences": "true"})
ok("force delete on an unlocked vault drops unexpired backups", st == 200 and "dbv" not in json.dumps(call("GET", "/backupVaults")[1]))
ok("backup data gone with the vault", not bdr._x(store)["backups"] and not bdr._x(store)["sqlbackups"])

# a LOCKED vault with a held backup cannot be deleted, even forced
st, b = call("POST", "/backupPlans", {"resourceType": "compute.googleapis.com/Disk", "backupVault": call("GET", "/backupVaults/lockv")[1]["name"], "backupRules": [dict(rule, backupRetentionDays=3)]}, {"backupPlanId": "lp"}, now=None)
ok("plan below the vault minimum refused", st == 400)
gce.dispatch(store, "POST", "/compute/v1/projects/%s/zones/us-central1-a/disks" % P, {}, {}, json.dumps({"name": "d1", "sizeGb": 10}).encode())
st, b = call("POST", "/backupPlans", {"resourceType": "compute.googleapis.com/Disk", "backupVault": call("GET", "/backupVaults/lockv")[1]["name"], "backupRules": [dict(rule, backupRetentionDays=10)]}, {"backupPlanId": "lp"})
ok("plan at/above vault minimum ok", st == 200)
st, b = call("POST", "/backupPlanAssociations", {"resourceType": "compute.googleapis.com/Disk", "resource": "projects/%s/zones/us-central1-a/disks/d1" % P, "backupPlan": b["response"]["name"]}, {"backupPlanAssociationId": "ad"})
ok("disk association", st == 200)
st, b = call("POST", "/backupPlanAssociations/ad:triggerBackup", {"ruleId": "nightly"})
ok("disk backup (compute path unchanged)", st == 200)
st, b = call("DELETE", "/backupVaults/lockv", q={"force": "true", "ignoreBackupPlanReferences": "true"}, now=later)
ok("locked vault + held backup: delete refused even with force", st == 400 and "locked" in b["error"]["message"])

# list / fetchUsable / pagination
for i in range(5):
    mkvault("pg%d" % i)
st, b = call("GET", "/backupVaults", q={"pageSize": "2"})
ok("page 1 has a token", len(b["backupVaults"]) == 2 and b["nextPageToken"])
seen, tok = [v["name"] for v in b["backupVaults"]], b["nextPageToken"]
while tok:
    st, b = call("GET", "/backupVaults", q={"pageSize": "2", "pageToken": tok})
    seen += [v["name"] for v in b["backupVaults"]]
    tok = b.get("nextPageToken")
ok("pagination walks every vault once", len(seen) == len(set(seen)) == len(call("GET", "/backupVaults")[1]["backupVaults"]))
st, b = call("GET", "/backupVaults", q={"pageToken": "garbage"})
ok("bad pageToken rejected", st == 400)
st, b = call("GET", "/backupVaults", q={"pageSize": "-1"})
ok("negative pageSize rejected", st == 400)
st, b = call("GET", "/backupVaults:fetchUsable")
ok("fetchUsable lists ACTIVE vaults", st == 200 and all(v["state"] == "ACTIVE" for v in b["backupVaults"]) and len(b["backupVaults"]) >= 6)
st, b = call("GET", "/backupVaults", q={"filter": 'labels.a="b"'})
ok("filter by label", [v["name"].rsplit("/", 1)[-1] for v in b["backupVaults"]] == ["lockv"])
st, b = call("GET", "/backupVaults", q={"orderBy": "name desc", "pageSize": "1"})
ok("orderBy name desc", b["backupVaults"][0]["name"].endswith("pg4"))
st, b = call("GET", "/backupVaults", q={"filter": "x ~ y"})
ok("unsupported filter rejected", st == 400)

# ── plan patch + revisions + time zones ──────────────────────────────────────
vname = call("GET", "/backupVaults/pg0")[1]["name"]
st, b = call("POST", "/backupPlans", {"resourceType": "compute.googleapis.com/Disk", "backupVault": vname, "backupRules": [dict(rule)]}, {"backupPlanId": "rev"})
PL = b["response"]["name"]
st, b = call("GET", "/backupPlans/rev/revisions")
ok("revision 1 on create", st == 200 and len(b["backupPlanRevisions"]) == 1 and b["backupPlanRevisions"][0]["state"] == "ACTIVE")
newrule = {"ruleId": "weekly", "backupRetentionDays": 30, "standardSchedule": {"recurrenceType": "WEEKLY", "daysOfWeek": ["MONDAY"], "timeZone": "America/Los_Angeles", "backupWindow": {"startHourOfDay": 1, "endHourOfDay": 5}}}
st, b = call("PATCH", "/backupPlans/rev", {"backupRules": [newrule], "description": "v2"}, {"updateMask": "backupRules"})
ok("patch plan rules", st == 200 and b["response"]["backupRules"][0]["ruleId"] == "weekly" and b["response"]["description"] == "")
st, b = call("PATCH", "/backupPlans/rev", {"resourceType": "compute.googleapis.com/Instance"}, {"updateMask": "resourceType"})
ok("resourceType immutable", st == 400)
st, b = call("GET", "/backupPlans/rev/revisions")
ok("revision 2 active, 1 inactive, newest first", [r["revisionId"] for r in b["backupPlanRevisions"]] == ["revision-2", "revision-1"] and b["backupPlanRevisions"][1]["state"] == "INACTIVE")
st, b = call("GET", "/backupPlans/rev/revisions/revision-1")
ok("old revision snapshot keeps the old rule", b["backupPlanSnapshot"]["backupRules"][0]["ruleId"] == "nightly")
st, b = call("GET", "/backupPlans/rev/revisions/nope")
ok("unknown revision 404", st == 404)
st, b = call("GET", "/backupPlans", q={"pageSize": "1"})
ok("plans paginate", len(b["backupPlans"]) == 1 and b["nextPageToken"])
bad = dict(newrule, ruleId="tz", standardSchedule=dict(newrule["standardSchedule"], timeZone="Mars/Base"))
st, b = call("PATCH", "/backupPlans/rev", {"backupRules": [bad]}, {"updateMask": "backupRules"})
ok("unknown timeZone rejected", st == 400 and "timeZone" in b["error"]["message"])
st, b = call("PATCH", "/backupPlans/rev", {"backupRules": [dict(newrule, ruleId="m", standardSchedule={"recurrenceType": "MONTHLY", "daysOfMonth": [40], "backupWindow": {"startHourOfDay": 1, "endHourOfDay": 5}})]}, {"updateMask": "backupRules"})
ok("daysOfMonth range enforced", st == 400)
# 01:00 Pacific on Monday = 08/09:00 UTC Monday (same day) ; 20:00 Pacific Monday crosses to Tuesday UTC
w = bdr._spec(newrule, datetime(2026, 7, 1, tzinfo=timezone.utc).timestamp())
ok("PDT start hour converted to UTC (summer)", w == "weekly@08:00@MON")
w = bdr._spec(newrule, datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp())
ok("PST start hour converted to UTC (winter, DST aware)", w == "weekly@09:00@MON")
late = dict(newrule, standardSchedule=dict(newrule["standardSchedule"], backupWindow={"startHourOfDay": 20, "endHourOfDay": 24}))
ok("conversion crossing midnight moves the weekday", bdr._spec(late, datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp()) == "weekly@04:00@TUE")
print("PASS test_gcp_backupdr_sql_vault")
