"""AWS Backup: Aurora clusters, restore testing, Backup Audit Manager (frameworks, report plans, report jobs) via signed REST on the wire router.
Run: PYTHONPATH=. python3 tests/conformance/test_aws_backup_central.py"""
import json
import re

from core.aws_wire_router import AwsWireRouter

r = AwsWireRouter()
r._sched_last = 1e18
ROLE = "arn:aws:iam::123456789012:role/backup"
ACCT = "123456789012"


def _check(n, c):
    if not c:
        raise AssertionError(n)
    print("  ok ", n)


def H(svc, extra=None):
    return dict({"authorization": f"AWS4-HMAC-SHA256 Credential=T/20261130/us-east-1/{svc}/aws4_request, SignedHeaders=host, Signature=0"}, **(extra or {}))


def bk(m, path, body=None, q=None):
    o = r.handle(m, path, q or {}, H("backup", {"content-type": "application/json"}), json.dumps(body).encode() if body is not None else b"")
    return o["status"], (json.loads(o["body"]) if o["body"] else {})


def rds(**p):
    o = r.handle("POST", "/", {}, H("rds", {"content-type": "application/x-www-form-urlencoded"}), "&".join(f"{k}={v}" for k, v in p.items()).encode())
    return o["status"], o["body"].decode()


def ddb(a, body):
    o = r.handle("POST", "/", {}, H("dynamodb", {"x-amz-target": f"DynamoDB_20120810.{a}", "content-type": "application/x-amz-json-1.0"}), json.dumps(body).encode())
    return o["status"], (json.loads(o["body"]) if o["body"] else {})


def s3(m, path, body=b""):
    o = r.handle(m, path, {}, H("s3"), body)
    return o["status"], o["body"]


def backup_now(arn, vault="v1"):
    s, d = bk("PUT", "/backup-jobs", {"BackupVaultName": vault, "ResourceArn": arn, "IamRoleArn": ROLE})
    j = bk("GET", f"/backup-jobs/{d['BackupJobId']}")[1]
    return j


def main():
    bk("PUT", "/backup-vaults/v1", {})
    st = r.s3.account["backup"]

    # ── (a) Aurora ──
    s, b = rds(Action="CreateDBCluster", DBClusterIdentifier="aur1", Engine="aurora-mysql", MasterUsername="admin", MasterUserPassword="pw123456")
    _check("create Aurora cluster", s == 200)
    carn = f"arn:aws:rds:us-east-1:{ACCT}:cluster:aur1"
    j = backup_now(carn)
    _check("Aurora backup job completes", j["State"] == "COMPLETED" and j["ResourceType"] == "Aurora")
    rp = j["RecoveryPointArn"]
    _check("recovery point is a real cluster snapshot", ":cluster-snapshot:awsbackup:job-" in rp and "awsbackup:job-" in rds(Action="DescribeDBClusterSnapshots")[1])
    _check("recovery point listed with type Aurora", bk("GET", "/backup-vaults/v1/recovery-points/")[1]["RecoveryPoints"][0]["ResourceType"] == "Aurora")
    _check("restore metadata default", "DBClusterIdentifier" in bk("GET", f"/recovery-points/{rp}/restore-metadata")[1]["RestoreMetadata"])
    s, d = bk("PUT", "/restore-jobs", {"RecoveryPointArn": rp, "IamRoleArn": ROLE, "Metadata": {}})
    _check("restore needs target cluster id", s == 400)
    s, d = bk("PUT", "/restore-jobs", {"RecoveryPointArn": rp, "IamRoleArn": ROLE, "Metadata": {"DBClusterIdentifier": "aur1-restored"}})
    rj = bk("GET", f"/restore-jobs/{d['RestoreJobId']}")[1]
    _check("restore job creates a real cluster", rj["Status"] == "COMPLETED" and rj["CreatedResourceArn"].endswith(":cluster:aur1-restored")
           and "aur1-restored" in rds(Action="DescribeDBClusters", DBClusterIdentifier="aur1-restored")[1])
    s, d = bk("PUT", "/restore-jobs", {"RecoveryPointArn": rp, "IamRoleArn": ROLE, "Metadata": {"DBClusterIdentifier": "aur1-restored"}})
    _check("restore onto existing cluster fails", bk("GET", f"/restore-jobs/{d['RestoreJobId']}")[1]["Status"] == "FAILED")
    j = backup_now(f"arn:aws:rds:us-east-1:{ACCT}:cluster:ghost")
    _check("missing cluster fails the job", j["State"] == "FAILED" and "does not exist" in j["StatusMessage"])
    s, d = bk("DELETE", f"/backup-vaults/v1/recovery-points/{rp}")
    _check("deleting the recovery point drops the cluster snapshot", s == 200 and "awsbackup:job-" not in rds(Action="DescribeDBClusterSnapshots")[1])

    # ── (b) restore testing ──
    ddb("CreateTable", {"TableName": "orders", "KeySchema": [{"AttributeName": "id", "KeyType": "HASH"}], "AttributeDefinitions": [{"AttributeName": "id", "AttributeType": "S"}], "BillingMode": "PAY_PER_REQUEST"})
    for i in "123":
        ddb("PutItem", {"TableName": "orders", "Item": {"id": {"S": i}}})
    s3("PUT", "/rt-src")
    s3("PUT", "/rt-src/a.txt", b"hello")
    s3("PUT", "/rt-src/b.txt", b"world!")
    j_ddb = backup_now(f"arn:aws:dynamodb:us-east-1:{ACCT}:table/orders")
    j_s3 = backup_now("arn:aws:s3:::rt-src")
    j_aur = backup_now(carn)
    plan = {"RestoreTestingPlanName": "weekly_test", "ScheduleExpression": "cron(0 5 ? * * *)", "StartWindowHours": 12,
            "RecoveryPointSelection": {"Algorithm": "LATEST_WITHIN_WINDOW", "IncludeVaults": ["*"], "RecoveryPointTypes": ["SNAPSHOT"], "SelectionWindowDays": 7}}
    for bad, why in ((dict(plan, ScheduleExpression="rate(1 day)"), "rate schedule"), (dict(plan, StartWindowHours=0), "start window"),
                     (dict(plan, RestoreTestingPlanName="bad name!"), "name"), (dict(plan, RecoveryPointSelection=dict(plan["RecoveryPointSelection"], Algorithm="NEWEST")), "algorithm"),
                     (dict(plan, RecoveryPointSelection=dict(plan["RecoveryPointSelection"], SelectionWindowDays=400)), "window days")):
        _check(f"plan validation: {why}", bk("PUT", "/restore-testing/plans", {"RestoreTestingPlan": bad})[0] == 400)
    s, d = bk("PUT", "/restore-testing/plans", {"RestoreTestingPlan": plan})
    _check("create restore testing plan (201)", s == 201 and d["RestoreTestingPlanArn"].endswith(":restore-testing-plan:weekly_test"))
    _check("duplicate plan", bk("PUT", "/restore-testing/plans", {"RestoreTestingPlan": plan})[1]["Code"] == "AlreadyExistsException")
    _check("get plan", bk("GET", "/restore-testing/plans/weekly_test")[1]["RestoreTestingPlan"]["StartWindowHours"] == 12)
    _check("list plans", [p["RestoreTestingPlanName"] for p in bk("GET", "/restore-testing/plans")[1]["RestoreTestingPlans"]] == ["weekly_test"])
    s, d = bk("PUT", "/restore-testing/plans/weekly_test", {"RestoreTestingPlan": {"StartWindowHours": 6}})
    _check("update plan", s == 200 and bk("GET", "/restore-testing/plans/weekly_test")[1]["RestoreTestingPlan"]["StartWindowHours"] == 6)
    _check("get missing plan", bk("GET", "/restore-testing/plans/nope")[0] == 404)
    sel = lambda n, t, arns: {"RestoreTestingSelection": {"RestoreTestingSelectionName": n, "IamRoleArn": ROLE, "ProtectedResourceType": t, "ProtectedResourceArns": arns, "ValidationWindowHours": 2}}
    _check("selection bad type", bk("PUT", "/restore-testing/plans/weekly_test/selections", sel("s_bad", "Lambda", []))[0] == 400)
    for n, t, a in (("sel_ddb", "DynamoDB", ["*"]), ("sel_s3", "S3", ["*"]), ("sel_aur", "Aurora", [carn])):
        s, d = bk("PUT", "/restore-testing/plans/weekly_test/selections", sel(n, t, a))
        _check(f"create selection {n}", s == 201 and d["RestoreTestingSelectionName"] == n)
    _check("get selection", bk("GET", "/restore-testing/plans/weekly_test/selections/sel_ddb")[1]["RestoreTestingSelection"]["ValidationWindowHours"] == 2)
    _check("list selections", len(bk("GET", "/restore-testing/plans/weekly_test/selections")[1]["RestoreTestingSelections"]) == 3)
    _check("plan with selections not deletable", bk("DELETE", "/restore-testing/plans/weekly_test")[0] == 409)

    from core import backup_extras_core as ex
    jobs = ex.run_plan(r.ddb, r.s3, r.rds, r.vpc, st, "weekly_test")
    _check("plan run made three restore jobs", len(jobs) == 3)
    rows = {j["ResourceType"]: j for j in bk("GET", "/restore-jobs", q={"restoreTestingPlanArn": d["RestoreTestingPlanArn"]})[1]["RestoreJobs"]}
    _check("restore jobs carry the plan arn", set(rows) == {"DynamoDB", "S3", "Aurora"})
    for t, j in rows.items():
        _check(f"{t}: restored into a temporary real resource", j["Status"] == "COMPLETED" and "awsbackup-restoretesting-" in j["CreatedResourceArn"])
        _check(f"{t}: validation SUCCESSFUL", j["ValidationStatus"] == "SUCCESSFUL" and j["ValidationStatusMessage"])
    tmp_table = rows["DynamoDB"]["CreatedResourceArn"].rsplit("/", 1)[1]
    tmp_bucket = rows["S3"]["CreatedResourceArn"].rsplit(":", 1)[1]
    _check("temporary table holds the data", ddb("Scan", {"TableName": tmp_table})[1]["Count"] == 3)
    _check("temporary bucket holds the data", s3("GET", f"/{tmp_bucket}/b.txt")[1] == b"world!")
    _check("not deleted before the validation window ends", not ex.cleanup(r.ddb, r.s3, r.rds, r.vpc, st))
    # a result submitted by the caller overrides the built-in check and ends the window (cleanup now)
    ddb_job = rows["DynamoDB"]["RestoreJobId"]
    _check("bad validation status rejected", bk("PUT", f"/restore-jobs/{ddb_job}/validations", {"ValidationStatus": "MAYBE"})[0] == 400)
    s, d = bk("PUT", f"/restore-jobs/{ddb_job}/validations", {"ValidationStatus": "FAILED", "ValidationStatusMessage": "row checksum mismatch"})
    j = bk("GET", f"/restore-jobs/{ddb_job}")[1]
    _check("PutRestoreValidationResult recorded", s == 200 and j["ValidationStatus"] == "FAILED" and j["ValidationStatusMessage"] == "row checksum mismatch")
    _check("...and the temp table was deleted", j["DeletionStatus"] == "SUCCESSFUL" and ddb("DescribeTable", {"TableName": tmp_table})[0] == 400)
    _check("no validation result after cleanup", bk("PUT", f"/restore-jobs/{ddb_job}/validations", {"ValidationStatus": "SUCCESSFUL"})[0] == 400)
    _check("validation result needs a restore-testing job", bk("PUT", f"/restore-jobs/{bk('PUT', '/restore-jobs', {'RecoveryPointArn': j_aur['RecoveryPointArn'], 'IamRoleArn': ROLE, 'Metadata': {'DBClusterIdentifier': 'zz'}})[1]['RestoreJobId']}/validations", {"ValidationStatus": "SUCCESSFUL"})[0] == 400)
    # the window elapses for the rest: cleanup per the selection's ValidationWindowHours
    for m in st["rt_meta"].values():
        m["delete_at"] = 0
    done = ex.cleanup(r.ddb, r.s3, r.rds, r.vpc, st)
    _check("window elapsed: remaining temporary resources cleaned", len(done) == 2)
    rj = {j["ResourceType"]: j for j in bk("GET", "/restore-jobs")[1]["RestoreJobs"] if (j.get("CreatedBy") or {}).get("RestoreTestingPlanArn")}
    _check("S3 + Aurora DeletionStatus SUCCESSFUL", rj["S3"]["DeletionStatus"] == "SUCCESSFUL" and rj["Aurora"]["DeletionStatus"] == "SUCCESSFUL")
    _check("temp bucket and cluster are gone", not r.s3.bucket_exists(tmp_bucket) and "DBClusterNotFound" in rds(Action="DescribeDBClusters", DBClusterIdentifier=rj["Aurora"]["CreatedResourceArn"].rsplit(":", 1)[1])[1])
    # a broken recovery point makes validation FAIL (not a false green)
    r.s3.bucket_objects("vyomi-aws-backup").pop(f"v1/{j_s3['RecoveryPointArn'].rsplit(':', 1)[1]}.json")
    jid = ex.run_plan(r.ddb, r.s3, r.rds, r.vpc, st, "weekly_test")
    _check("missing artifact -> restore job FAILED, no validation", any(st["rjobs"][i]["Status"] == "FAILED" and "ValidationStatus" not in st["rjobs"][i] for i in jid))
    # the scheduler seam fires plans
    class _T:                                       # always-due ticker
        def due(self, k, spec, now): return k.startswith("awsrestoretest")
        def forget_missing(self, *a): pass
    log = []
    n = ex.tick(r, __import__("time").time() + 5, _T(), log)
    _check("scheduler seam runs the plan", n >= 1 and any(x.get("plan") == "weekly_test" for x in log))
    for m in st["rt_meta"].values():
        m["delete_at"] = 0
    ex.cleanup(r.ddb, r.s3, r.rds, r.vpc, st)
    for sn in list(st["rt_sels"]):
        bk("DELETE", "/restore-testing/plans/weekly_test/selections/" + sn.split("/")[1])
    _check("delete plan (204)", bk("DELETE", "/restore-testing/plans/weekly_test")[0] == 204 and bk("GET", "/restore-testing/plans")[1]["RestoreTestingPlans"] == [])

    # ── (c) audit ──
    ctl = lambda n, **ps: {"ControlName": n, "ControlInputParameters": [{"ParameterName": k, "ParameterValue": str(v)} for k, v in ps.items()]}
    fw = {"FrameworkName": "prod_fw", "FrameworkDescription": "prod", "FrameworkControls": [
        ctl("BACKUP_RESOURCES_PROTECTED_BY_BACKUP_PLAN", ), ctl("BACKUP_RECOVERY_POINT_ENCRYPTED"),
        ctl("BACKUP_RECOVERY_POINT_MINIMUM_RETENTION_CHECK", requiredRetentionDays=35), ctl("BACKUP_RESOURCES_PROTECTED_BY_BACKUP_VAULT_LOCK")]}
    _check("framework needs controls", bk("POST", "/audit/frameworks", {"FrameworkName": "x", "FrameworkControls": []})[0] == 400)
    _check("unknown control", bk("POST", "/audit/frameworks", {"FrameworkName": "x", "FrameworkControls": [{"ControlName": "NOPE"}]})[0] == 400)
    _check("bad parameter", bk("POST", "/audit/frameworks", {"FrameworkName": "x", "FrameworkControls": [ctl("BACKUP_PLAN_MIN_FREQUENCY_AND_MIN_RETENTION_CHECK", requiredFrequencyUnit="weeks")]})[0] == 400)
    s, d = bk("POST", "/audit/frameworks", fw)
    _check("create framework", s == 200 and ":framework:prod_fw-" in d["FrameworkArn"])
    fwarn = d["FrameworkArn"]
    _check("duplicate framework", bk("POST", "/audit/frameworks", fw)[1]["Code"] == "AlreadyExistsException")
    dd = bk("GET", "/audit/frameworks/prod_fw")[1]
    _check("describe framework", dd["DeploymentStatus"] == "COMPLETED" and len(dd["FrameworkControls"]) == 4)
    _check("list frameworks", bk("GET", "/audit/frameworks")[1]["Frameworks"][0]["NumberOfControls"] == 4)
    _check("update framework", bk("PUT", "/audit/frameworks/prod_fw", {"FrameworkDescription": "prod v2"})[0] == 200 and bk("GET", "/audit/frameworks/prod_fw")[1]["FrameworkDescription"] == "prod v2")
    s3("PUT", "/reports")
    rpl = lambda n, tpl, **kw: {"ReportPlanName": n, "ReportDeliveryChannel": {"S3BucketName": "reports", "S3KeyPrefix": "audit", "Formats": kw.get("fmt", ["CSV", "JSON"])},
                                "ReportSetting": dict({"ReportTemplate": tpl}, **({"FrameworkArns": [fwarn]} if "COMPLIANCE" in tpl else {}))}
    _check("report plan bad template", bk("POST", "/audit/report-plans", rpl("rp", "NOPE_REPORT"))[0] == 400)
    _check("compliance template needs a real framework", bk("POST", "/audit/report-plans", dict(rpl("rp", "RESOURCE_COMPLIANCE_REPORT"), ReportSetting={"ReportTemplate": "RESOURCE_COMPLIANCE_REPORT", "FrameworkArns": ["arn:aws:backup:us-east-1:123456789012:framework:zz"]}))[0] == 400)
    _check("report plan bad format", bk("POST", "/audit/report-plans", rpl("rp", "BACKUP_JOB_REPORT", fmt=["XML"]))[0] == 400)
    for n, t in (("bj", "BACKUP_JOB_REPORT"), ("rj", "RESTORE_JOB_REPORT"), ("rc", "RESOURCE_COMPLIANCE_REPORT"), ("cc", "CONTROL_COMPLIANCE_REPORT")):
        s, d = bk("POST", "/audit/report-plans", rpl(n, t))
        _check(f"create report plan {n}", s == 200 and ":report-plan:" in d["ReportPlanArn"])
    _check("describe + list report plans", bk("GET", "/audit/report-plans/bj")[1]["ReportPlan"]["ReportSetting"]["ReportTemplate"] == "BACKUP_JOB_REPORT" and len(bk("GET", "/audit/report-plans")[1]["ReportPlans"]) == 4)
    _check("framework in use cannot be deleted", bk("DELETE", "/audit/frameworks/prod_fw")[0] == 409)

    def report(name):
        s, d = bk("POST", f"/audit/report-jobs/{name}", {})
        assert s == 200, d
        job = bk("GET", f"/audit/report-jobs/{d['ReportJobId']}")[1]["ReportJob"]
        assert job["Status"] == "COMPLETED", job
        out = {}
        for k in job["ReportDestination"]["S3Keys"]:
            out[k.rsplit(".", 1)[1]] = s3("GET", f"/reports/{k}")[1].decode()
        return job, out
    job, out = report("bj")
    _check("report job destination", job["ReportDestination"]["S3BucketName"] == "reports" and all(k.startswith("audit/Backup/") for k in job["ReportDestination"]["S3Keys"]))
    lines = out["csv"].strip().split("\n")
    nbj = len(st["bjobs"])
    _check("backup job CSV has one row per real backup job", len(lines) == nbj + 1 and lines[0].startswith("BackupJobId,ResourceArn") and "COMPLETED" in out["csv"] and "FAILED" in out["csv"])
    _check("JSON report matches", len(json.loads(out["json"])["Rows"]) == nbj)
    job, out = report("rj")
    _check("restore job report lists restore-testing validation", "SUCCESSFUL" in out["csv"] and "FAILED" in out["csv"] and "DeletionStatus" in out["csv"])
    # compliance against real state: orders is in no plan selection; the locked vault controls
    job, out = report("rc")
    rowsc = {(x["ControlName"], x["ResourceArn"]): x for x in json.loads(out["json"])["Rows"]}
    ordk = f"arn:aws:dynamodb:us-east-1:{ACCT}:table/orders"
    _check("unprotected resource NON_COMPLIANT", rowsc[("BACKUP_RESOURCES_PROTECTED_BY_BACKUP_PLAN", ordk)]["ComplianceStatus"] == "NON_COMPLIANT")
    _check("encrypted recovery points COMPLIANT", rowsc[("BACKUP_RECOVERY_POINT_ENCRYPTED", ordk)]["ComplianceStatus"] == "COMPLIANT")
    _check("unlocked vault NON_COMPLIANT", rowsc[("BACKUP_RESOURCES_PROTECTED_BY_BACKUP_VAULT_LOCK", ordk)]["ComplianceStatus"] == "NON_COMPLIANT")
    _check("no recovery point -> INSUFFICIENT_DATA", rowsc[("BACKUP_RECOVERY_POINT_ENCRYPTED", f"arn:aws:s3:::reports")]["ComplianceStatus"] == "INSUFFICIENT_DATA")
    # fix the state, re-report: a plan covers orders, retention is long, vault is locked
    s, d = bk("PUT", "/backup/plans/", {"BackupPlan": {"BackupPlanName": "p", "Rules": [{"RuleName": "daily", "TargetBackupVaultName": "v1", "ScheduleExpression": "cron(0 5 ? * * *)", "Lifecycle": {"DeleteAfterDays": 400}}]}})
    bk("PUT", f"/backup/plans/{d['BackupPlanId']}/selections/", {"BackupSelection": {"SelectionName": "s", "IamRoleArn": ROLE, "Resources": [ordk]}})
    bk("PUT", "/backup-vaults/v1/vault-lock", {"MinRetentionDays": 1, "MaxRetentionDays": 1000})
    job, out = report("rc")
    rowsc = {(x["ControlName"], x["ResourceArn"]): x for x in json.loads(out["json"])["Rows"]}
    _check("covered resource now COMPLIANT", rowsc[("BACKUP_RESOURCES_PROTECTED_BY_BACKUP_PLAN", ordk)]["ComplianceStatus"] == "COMPLIANT")
    _check("locked vault now COMPLIANT", rowsc[("BACKUP_RESOURCES_PROTECTED_BY_BACKUP_VAULT_LOCK", ordk)]["ComplianceStatus"] == "COMPLIANT")
    job, out = report("cc")
    ctrl = {x["ControlName"]: x for x in json.loads(out["json"])["Rows"]}
    _check("control compliance summary counts resources", ctrl["BACKUP_RESOURCES_PROTECTED_BY_BACKUP_PLAN"]["CompliantResources"] >= 1 and ctrl["BACKUP_RESOURCES_PROTECTED_BY_BACKUP_PLAN"]["NonCompliantResources"] >= 1
           and ctrl["BACKUP_RESOURCES_PROTECTED_BY_BACKUP_PLAN"]["ComplianceStatus"] == "NON_COMPLIANT")
    _check("report jobs listed", len(bk("GET", "/audit/report-jobs")[1]["ReportJobs"]) >= 5 and bk("GET", "/audit/report-jobs/nope")[0] == 404)
    bad = bk("POST", "/audit/report-plans", dict(rpl("nob", "BACKUP_JOB_REPORT"), ReportDeliveryChannel={"S3BucketName": "no-such-bucket"}))
    s, d = bk("POST", "/audit/report-jobs/nob", {})
    _check("missing bucket -> report job FAILED honestly", bk("GET", f"/audit/report-jobs/{d['ReportJobId']}")[1]["ReportJob"]["Status"] == "FAILED")
    log = []
    ex.tick(r, 9e12, type("T", (), {"due": lambda s, k, sp, n: k.startswith("awsreport"), "forget_missing": lambda s, *a: None})(), log)
    _check("scheduler seam auto-runs report plans", sum(1 for x in log if x.get("provider") == "aws-backup-report") == 5)
    _check("update framework controls", bk("PUT", "/audit/frameworks/prod_fw", {"FrameworkControls": [ctl("BACKUP_LAST_RECOVERY_POINT_CREATED", recoveryPointAgeUnit="days", recoveryPointAgeValue=1)]})[0] == 200)
    for n in ("bj", "rj", "rc", "cc", "nob"):
        bk("DELETE", f"/audit/report-plans/{n}")
    _check("delete framework (204)", bk("DELETE", "/audit/frameworks/prod_fw")[0] == 204 and bk("GET", "/audit/frameworks/prod_fw")[0] == 404)
    print("ALL OK")


if __name__ == "__main__":
    main()
