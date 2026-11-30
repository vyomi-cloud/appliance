# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""AWS Backup restore testing + Backup Audit Manager (frameworks, report plans, report jobs) - extension of core/backup_vaults_core.

handle(...) returns (status, json-doc) or None, like backup_vaults_core.handle; state lives in the same ``s3_store.account["backup"]`` dict.

Restore testing (REST paths of the real API):
  * /restore-testing/plans[/{name}] Create (PUT 201) / Get / List / Update (PUT) / Delete (DELETE 204); the plan carries a cron
    ScheduleExpression, StartWindowHours and a RecoveryPointSelection (Algorithm LATEST_WITHIN_WINDOW | RANDOM_WITHIN_WINDOW,
    IncludeVaults / ExcludeVaults, RecoveryPointTypes, SelectionWindowDays);
  * /restore-testing/plans/{name}/selections[/{sel}] (ProtectedResourceType, ProtectedResourceArns, RestoreMetadataOverrides,
    ValidationWindowHours, IamRoleArn);
  * PUT /restore-jobs/{id}/validations = PutRestoreValidationResult.
A plan fires from the shared scheduler seam (core/schedule_core -> tick below), or run_plan() directly. Each fire picks recovery
points per the selection rules and runs a REAL restore (backup_vaults_core._restore) into a temporary resource named
``awsbackup-restoretesting-*``, then validates what was restored against the recovery point's own data (DynamoDB: item count equals
the backup's; S3: same keys and sizes; RDS: instance available + same engine; Aurora: cluster exists, same engine, restored from this
snapshot; EBS: size; EC2: instance exists) and records ValidationStatus on the restore job. The temporary resource is deleted when
the selection's ValidationWindowHours elapses (or as soon as a validation result is submitted) and DeletionStatus is recorded.

Backup Audit Manager:
  * /audit/frameworks[/{name}] Create / Describe / List / Update / Delete with the real control names and input parameters;
  * /audit/report-plans[/{name}] and POST /audit/report-jobs/{reportPlanName} (StartReportJob), GET /audit/report-jobs[/{id}]:
    a report job writes a REAL CSV and/or JSON object into the named simulator S3 bucket, computed from the real backup / copy /
    restore jobs, recovery points, vaults and plans; the compliance templates evaluate each framework control against real state.
    Report plans also auto-run every 24 hours through the scheduler seam, as AWS does.

Honest limits: restore testing has no user-supplied validation hook, so the simulator's own data check above is the validation (a
caller can still override the result with PutRestoreValidationResult); ProtectedResourceConditions (tag conditions) and plan
selections by tag are not expanded because simulated resources carry no AWS Backup tag index; FSx and EKS recovery points cannot be
restore-tested (their restore needs an existing target) and produce a FAILED restore job saying so; cross-account / organization
report settings are accepted but only this one account is reported; compliance is evaluated on demand when a report job runs
(there is no AWS Config recorder behind it); ScheduleExpressionTimezone is stored but schedules evaluate in UTC.
"""
from __future__ import annotations

import csv
import fnmatch
import io
import json
import random
import re
import uuid
from datetime import datetime, timedelta, timezone

ACCT = "123456789012"
REGION = "us-east-1"
NAME_RE = re.compile(r"^[a-zA-Z0-9_]{1,50}$")
AUDIT_NAME_RE = re.compile(r"^[a-zA-Z][_a-zA-Z0-9]{0,255}$")
TESTABLE = ("Aurora", "DynamoDB", "EBS", "EC2", "RDS", "S3")
AWS_TESTABLE_TYPES = ("Aurora", "CloudFormation", "DocumentDB", "DynamoDB", "EBS", "EC2", "EFS", "FSx", "Neptune", "RDS", "S3", "Storage Gateway")
ALGORITHMS = ("LATEST_WITHIN_WINDOW", "RANDOM_WITHIN_WINDOW")
CONTROLS = ("BACKUP_RESOURCES_PROTECTED_BY_BACKUP_PLAN", "BACKUP_PLAN_MIN_FREQUENCY_AND_MIN_RETENTION_CHECK", "BACKUP_RECOVERY_POINT_ENCRYPTED",
            "BACKUP_RECOVERY_POINT_MANUAL_DELETION_DISABLED", "BACKUP_RECOVERY_POINT_MINIMUM_RETENTION_CHECK",
            "BACKUP_RESOURCES_PROTECTED_BY_BACKUP_VAULT_LOCK", "BACKUP_LAST_RECOVERY_POINT_CREATED")
TEMPLATES = ("BACKUP_JOB_REPORT", "COPY_JOB_REPORT", "RESTORE_JOB_REPORT", "RESOURCE_COMPLIANCE_REPORT", "CONTROL_COMPLIANCE_REPORT")


def _lazy(n):
    import importlib
    try:
        return importlib.import_module("core." + n)
    except ImportError:
        return importlib.import_module(n)


def _bv():
    return _lazy("backup_vaults_core")


def _e(status, code, msg):
    return status, {"Code": code, "Message": msg, "Type": code}


def _ts(dt=None):
    return round((dt or datetime.now(timezone.utc)).timestamp(), 3)


def _init(st):
    for k in ("rt_plans", "rt_sels", "rt_meta", "frameworks", "report_plans", "report_jobs"):
        st.setdefault(k, {})


def _arn(kind, name):
    return f"arn:aws:backup:{REGION}:{ACCT}:{kind}:{name}"


# ═════════════════════════════ restore testing ═════════════════════════════
def _check_selection_rules(sel):
    if not isinstance(sel, dict):
        return "RecoveryPointSelection is required."
    if sel.get("Algorithm") not in ALGORITHMS:
        return f"RecoveryPointSelection.Algorithm must be one of {', '.join(ALGORITHMS)}."
    if not isinstance(sel.get("IncludeVaults"), list) or not sel["IncludeVaults"]:
        return "RecoveryPointSelection.IncludeVaults is required (use [\"*\"] for all vaults)."
    if "ExcludeVaults" in sel and not isinstance(sel["ExcludeVaults"], list):
        return "RecoveryPointSelection.ExcludeVaults must be a list."
    types = sel.get("RecoveryPointTypes", ["SNAPSHOT"])
    if not isinstance(types, list) or not types or any(t not in ("CONTINUOUS", "SNAPSHOT") for t in types):
        return "RecoveryPointSelection.RecoveryPointTypes must contain CONTINUOUS and/or SNAPSHOT."
    w = sel.get("SelectionWindowDays", 30)
    if not isinstance(w, int) or not 1 <= w <= 365:
        return "RecoveryPointSelection.SelectionWindowDays must be between 1 and 365."
    return None


def _check_plan_fields(plan, creating):
    sch = plan.get("ScheduleExpression")
    if creating and not sch:
        return "RestoreTestingPlan.ScheduleExpression is required."
    if sch is not None:
        sc = _lazy("schedule_core")
        if not sch.startswith("cron(") or not sc.valid(sch):
            return f"ScheduleExpression '{sch}' is not a valid cron(...) expression."
    sw = plan.get("StartWindowHours", 24)
    if not isinstance(sw, int) or not 1 <= sw <= 168:
        return "StartWindowHours must be between 1 and 168."
    if creating or "RecoveryPointSelection" in plan:
        return _check_selection_rules(plan.get("RecoveryPointSelection"))
    return None


def _plan_summary(p):
    return {k: p[k] for k in ("CreationTime", "LastExecutionTime", "LastUpdateTime", "RestoreTestingPlanArn", "RestoreTestingPlanName", "ScheduleExpression",
                              "ScheduleExpressionTimezone", "StartWindowHours") if p.get(k) is not None}


def _rt_handle(st, segs, method, p, query):
    plans, sels = st["rt_plans"], st["rt_sels"]
    if len(segs) == 2:                                   # /restore-testing/plans
        if method == "PUT":
            plan = p.get("RestoreTestingPlan")
            if not isinstance(plan, dict) or not plan.get("RestoreTestingPlanName"):
                return _e(400, "MissingParameterValueException", "RestoreTestingPlan.RestoreTestingPlanName is required.")
            name = plan["RestoreTestingPlanName"]
            if not NAME_RE.match(name):
                return _e(400, "InvalidParameterValueException", "RestoreTestingPlanName must be 1-50 characters: letters, digits and '_'.")
            bad = _check_plan_fields(plan, True)
            if bad:
                return _e(400, "InvalidParameterValueException", bad)
            if name in plans:
                return _e(400, "AlreadyExistsException", f"A restore testing plan with name {name} already exists.")
            now = _ts()
            rec = {"RestoreTestingPlanName": name, "RestoreTestingPlanArn": _arn("restore-testing-plan", name), "CreationTime": now, "LastUpdateTime": now,
                   "ScheduleExpression": plan["ScheduleExpression"], "ScheduleExpressionTimezone": plan.get("ScheduleExpressionTimezone", "UTC"),
                   "StartWindowHours": plan.get("StartWindowHours", 24), "CreatorRequestId": p.get("CreatorRequestId"),
                   "RecoveryPointSelection": dict(plan["RecoveryPointSelection"], RecoveryPointTypes=plan["RecoveryPointSelection"].get("RecoveryPointTypes", ["SNAPSHOT"]),
                                                  SelectionWindowDays=plan["RecoveryPointSelection"].get("SelectionWindowDays", 30), ExcludeVaults=plan["RecoveryPointSelection"].get("ExcludeVaults", []))}
            plans[name] = rec
            if p.get("Tags"):
                st["tags"][rec["RestoreTestingPlanArn"]] = dict(p["Tags"])
            return 201, {"CreationTime": now, "RestoreTestingPlanArn": rec["RestoreTestingPlanArn"], "RestoreTestingPlanName": name}
        if method == "GET":
            return 200, {"RestoreTestingPlans": [_plan_summary(x) for x in plans.values()]}
        return None
    name = segs[2]
    plan = plans.get(name)
    if plan is None:
        return _e(404, "ResourceNotFoundException", f"Restore testing plan {name} does not exist.")
    if len(segs) == 3:
        if method == "GET":
            return 200, {"RestoreTestingPlan": {k: v for k, v in plan.items() if v is not None}}
        if method == "PUT":
            upd = p.get("RestoreTestingPlan")
            if not isinstance(upd, dict):
                return _e(400, "MissingParameterValueException", "RestoreTestingPlan is required.")
            bad = _check_plan_fields(dict(plan, **upd), False)
            if bad:
                return _e(400, "InvalidParameterValueException", bad)
            for k in ("ScheduleExpression", "ScheduleExpressionTimezone", "StartWindowHours", "RecoveryPointSelection"):
                if k in upd:
                    plan[k] = upd[k]
            plan["LastUpdateTime"] = _ts()
            return 200, {"CreationTime": plan["CreationTime"], "RestoreTestingPlanArn": plan["RestoreTestingPlanArn"], "RestoreTestingPlanName": name, "UpdateTime": plan["LastUpdateTime"]}
        if method == "DELETE":
            if any(s["RestoreTestingPlanName"] == name for s in sels.values()):
                return _e(409, "ConflictException", f"Restore testing plan {name} has restore testing selections; delete them first.")
            plans.pop(name)
            return 204, None
        return None
    if segs[3] != "selections":
        return None
    mine = {s["RestoreTestingSelectionName"]: s for s in sels.values() if s["RestoreTestingPlanName"] == name}
    if len(segs) == 4:
        if method == "PUT":
            sel = p.get("RestoreTestingSelection")
            if not isinstance(sel, dict):
                return _e(400, "MissingParameterValueException", "RestoreTestingSelection is required.")
            for need in ("RestoreTestingSelectionName", "IamRoleArn", "ProtectedResourceType"):
                if not sel.get(need):
                    return _e(400, "MissingParameterValueException", f"RestoreTestingSelection.{need} is required.")
            if not NAME_RE.match(sel["RestoreTestingSelectionName"]):
                return _e(400, "InvalidParameterValueException", "RestoreTestingSelectionName must be 1-50 characters: letters, digits and '_'.")
            if not re.match(r"^arn:aws[a-z-]*:iam::\d{12}:role/.+$", sel["IamRoleArn"]):
                return _e(400, "InvalidParameterValueException", "IamRoleArn is not a valid IAM role ARN.")
            if sel["ProtectedResourceType"] not in AWS_TESTABLE_TYPES:
                return _e(400, "InvalidParameterValueException", f"ProtectedResourceType {sel['ProtectedResourceType']} does not support restore testing.")
            vw = sel.get("ValidationWindowHours", 24)
            if not isinstance(vw, int) or not 1 <= vw <= 168:
                return _e(400, "InvalidParameterValueException", "ValidationWindowHours must be between 1 and 168.")
            if sel.get("ProtectedResourceArns") and sel.get("ProtectedResourceConditions"):
                return _e(400, "InvalidParameterValueException", "ProtectedResourceArns and ProtectedResourceConditions cannot both be set.")
            if sel["RestoreTestingSelectionName"] in mine:
                return _e(400, "AlreadyExistsException", f"A restore testing selection named {sel['RestoreTestingSelectionName']} already exists in plan {name}.")
            now = _ts()
            rec = {"RestoreTestingSelectionName": sel["RestoreTestingSelectionName"], "RestoreTestingPlanName": name, "RestoreTestingPlanArn": plan["RestoreTestingPlanArn"],
                   "CreationTime": now, "CreatorRequestId": p.get("CreatorRequestId"), "IamRoleArn": sel["IamRoleArn"], "ProtectedResourceType": sel["ProtectedResourceType"],
                   "ProtectedResourceArns": sel.get("ProtectedResourceArns") or [], "ProtectedResourceConditions": sel.get("ProtectedResourceConditions"),
                   "RestoreMetadataOverrides": sel.get("RestoreMetadataOverrides") or {}, "ValidationWindowHours": vw}
            sels[f"{name}/{rec['RestoreTestingSelectionName']}"] = rec
            return 201, {"CreationTime": now, "RestoreTestingPlanArn": plan["RestoreTestingPlanArn"], "RestoreTestingPlanName": name,
                         "RestoreTestingSelectionName": rec["RestoreTestingSelectionName"]}
        if method == "GET":
            return 200, {"RestoreTestingSelections": [{k: s[k] for k in ("CreationTime", "IamRoleArn", "ProtectedResourceType", "RestoreTestingPlanName", "RestoreTestingSelectionName",
                                                                          "ValidationWindowHours")} for s in mine.values()]}
        return None
    sname = segs[4]
    s = mine.get(sname)
    if s is None:
        return _e(404, "ResourceNotFoundException", f"Restore testing selection {sname} does not exist in plan {name}.")
    if method == "GET":
        body = {k: v for k, v in s.items() if k not in ("CreationTime", "CreatorRequestId", "RestoreTestingPlanArn", "RestoreTestingPlanName") and v not in (None, [], {})}
        return 200, {"CreationTime": s["CreationTime"], "CreatorRequestId": s.get("CreatorRequestId"), "RestoreTestingPlanArn": s["RestoreTestingPlanArn"],
                     "RestoreTestingPlanName": name, "RestoreTestingSelection": body}
    if method == "PUT":
        upd = p.get("RestoreTestingSelection") or {}
        if "ValidationWindowHours" in upd:
            vw = upd["ValidationWindowHours"]
            if not isinstance(vw, int) or not 1 <= vw <= 168:
                return _e(400, "InvalidParameterValueException", "ValidationWindowHours must be between 1 and 168.")
        for k in ("IamRoleArn", "ProtectedResourceArns", "ProtectedResourceConditions", "RestoreMetadataOverrides", "ValidationWindowHours"):
            if k in upd:
                s[k] = upd[k]
        return 200, {"CreationTime": s["CreationTime"], "RestoreTestingPlanArn": s["RestoreTestingPlanArn"], "RestoreTestingPlanName": name,
                     "RestoreTestingSelectionName": sname, "UpdateTime": _ts()}
    if method == "DELETE":
        sels.pop(f"{name}/{sname}")
        return 204, None
    return None


def _pick_recovery_points(st, plan, sel, now):
    rules = plan["RecoveryPointSelection"]
    floor = now - rules.get("SelectionWindowDays", 30) * 86400
    inc, exc = rules.get("IncludeVaults") or ["*"], rules.get("ExcludeVaults") or []
    by_res = {}
    for rp in st["rps"].values():
        if rp["ResourceType"] != sel["ProtectedResourceType"] or rp.get("Status") != "COMPLETED" or rp["CreationDate"] < floor:
            continue
        v = rp["BackupVaultArn"]
        if not any(fnmatch.fnmatch(v, i) or i == "*" for i in inc) or any(fnmatch.fnmatch(v, x) for x in exc):
            continue
        if sel.get("ProtectedResourceArns") and not any(fnmatch.fnmatch(rp["ResourceArn"], a) for a in sel["ProtectedResourceArns"]):
            continue
        if not sel.get("ProtectedResourceArns") and sel.get("ProtectedResourceConditions"):
            continue                                     # tag conditions are not expanded (see docstring)
        by_res.setdefault(rp["ResourceArn"], []).append(rp)
    chosen = []
    for arns, rps in by_res.items():
        rps.sort(key=lambda r: r["CreationDate"], reverse=True)
        chosen.append(rps[0] if rules["Algorithm"] == "LATEST_WITHIN_WINDOW" else random.choice(rps))
    return chosen


def _temp_metadata(rp, sel):
    t = rp["ResourceType"]
    tag = uuid.uuid4().hex[:10]
    md = {"DynamoDB": {"targetTableName": f"awsbackup-restoretesting-{tag}"},
          "RDS": {"DBInstanceIdentifier": f"awsbackup-restoretesting-{tag}", "DBInstanceClass": "db.t3.micro"},
          "Aurora": {"DBClusterIdentifier": f"awsbackup-restoretesting-{tag}"},
          "S3": {"DestinationBucketName": f"awsbackup-restoretesting-{tag}", "NewBucket": "true"},
          "EBS": {"availabilityZone": f"{REGION}a", "volumeType": "gp3"}, "EC2": {"InstanceType": "t3.micro"}}.get(t)
    if md is None:
        return None
    md.update(sel.get("RestoreMetadataOverrides") or {})
    return md


def _created_name(arn):
    return re.split(r"[:/]", arn)[-1]


def _validate(ddb, s3, rds, vpc, st, rp, created):
    """Check the restored resource against the recovery point's own data. Returns (SUCCESSFUL|FAILED, message)."""
    t, name = rp["ResourceType"], _created_name(created)
    bv = _bv()
    try:
        if t == "DynamoDB":
            b = ddb.get_backup(rp["RecoveryPointArn"])
            meta, _data = bv._ddb().backup_read_artifact(s3, b)
            tbl = ddb.get_table(name)
            if not tbl:
                return "FAILED", f"Restored table {name} does not exist."
            n = len(tbl.get("items") or {})
            if n != meta.get("item_count"):
                return "FAILED", f"Restored table has {n} items but the recovery point holds {meta.get('item_count')}."
            return "SUCCESSFUL", f"Restored table {name} has all {n} backed-up items."
        if t == "S3":
            rid = rp["RecoveryPointArn"].rsplit(":", 1)[1]
            g = bv._s3c().get_object(s3, bv.ART_BUCKET, f"{rp['BackupVaultName']}/{rid}.json", {}, {})
            want = {k: len(__import__("base64").b64decode(v)) for k, v in json.loads(g.body)["objects"].items()}
            got = {}
            for k in list(s3.bucket_objects(name)):
                o = bv._s3c().get_object(s3, name, k, {}, {})
                if o.status == 200 and isinstance(o.body, bytes):
                    got[k] = len(o.body)
            if got != want:
                return "FAILED", f"Restored bucket has {len(got)} objects but the recovery point holds {len(want)} (or their sizes differ)."
            return "SUCCESSFUL", f"Restored bucket {name} has all {len(want)} backed-up objects with identical sizes."
        if t == "RDS":
            inst = rds.get_instance(name)
            snap = rds.get_snapshot(rp["RecoveryPointArn"].split(":snapshot:", 1)[1]) or {}
            if not inst:
                return "FAILED", f"Restored DB instance {name} does not exist."
            if inst.get("db_instance_status") not in ("available", "creating"):
                return "FAILED", f"Restored DB instance is {inst.get('db_instance_status')}."
            if snap.get("engine") and inst.get("engine") != snap.get("engine"):
                return "FAILED", "Restored DB instance engine differs from the recovery point."
            return "SUCCESSFUL", f"Restored DB instance {name} is {inst.get('db_instance_status')} on engine {inst.get('engine')}."
        if t == "Aurora":
            g = _lazy("rds_gap_core")
            c = g._g(rds)["clusters"].get(name.lower())
            sid = rp["RecoveryPointArn"].split(":cluster-snapshot:", 1)[1]
            snap = g._g(rds)["csnaps"].get(sid) or {}
            if not c:
                return "FAILED", f"Restored DB cluster {name} does not exist."
            if c.get("Engine") != snap.get("Engine") or c.get("RestoredFrom") != sid:
                return "FAILED", "Restored DB cluster is not a restore of this cluster snapshot."
            return "SUCCESSFUL", f"Restored DB cluster {name} ({c['Engine']}) was restored from {sid}."
        if t == "EBS":
            vid = name
            vol = bv._vpc()._model(vpc)["volumes"].get(vid)
            return ("SUCCESSFUL", f"Restored volume {vid} is {vol.get('size')} GiB.") if vol else ("FAILED", f"Restored volume {vid} does not exist.")
        if t == "EC2":
            inst = bv._vpc()._model(vpc)["instances"].get(name)
            return ("SUCCESSFUL", f"Restored instance {name} is {inst.get('state')}.") if inst else ("FAILED", f"Restored instance {name} does not exist.")
    except Exception as e:  # noqa: BLE001
        return "FAILED", f"Validation error: {str(e)[:200]}"
    return "FAILED", "Unsupported resource type."


def _delete_created(ddb, s3, rds, vpc, rtype, created):
    """Remove the temporary resource a restore test created. Raises on failure."""
    name = _created_name(created)
    bv = _bv()
    if rtype == "DynamoDB":
        bv._ddb()._delete_table_record(ddb, name)
    elif rtype == "S3":
        for k in list(s3.bucket_objects(name)):
            s3.bucket_objects(name).pop(k, None)
            s3.mirror_delete(name, k)
        s3.objects.pop(name, None)
        s3.buckets.pop(name, None)
        s3.persist()
    elif rtype == "RDS":
        r = bv._rds()
        resp = r.dispatch(rds, {"Action": "DeleteDBInstance", "DBInstanceIdentifier": name, "SkipFinalSnapshot": "true"}, s3_store=s3)
        if resp.status >= 300:
            raise RuntimeError(re.sub(r"<[^>]+>", " ", resp.body.decode() if isinstance(resp.body, bytes) else str(resp.body)).strip())
    elif rtype == "Aurora":
        g = _lazy("rds_gap_core")
        g.op_DeleteDBCluster(rds, {"DBClusterIdentifier": name, "SkipFinalSnapshot": "true"})
    elif rtype == "EBS":
        bv._vpc()._model(vpc)["volumes"].pop(name, None)
    elif rtype == "EC2":
        bv._vpc()._instance_state_change(vpc, {"InstanceId.1": name}, "terminate", "terminated")
    else:
        raise RuntimeError("Unsupported resource type.")


def run_plan(ddb, s3, rds, vpc, st, plan_name, now=None):
    """Fire one restore testing plan now: restore + validate one recovery point per protected resource. Returns the restore job ids."""
    _init(st)
    now = now if now is not None else _ts()
    plan = st["rt_plans"].get(plan_name)
    if plan is None:
        return []
    bv = _bv()
    out = []
    for sel in [s for s in st["rt_sels"].values() if s["RestoreTestingPlanName"] == plan_name]:
        for rp in _pick_recovery_points(st, plan, sel, now):
            md = _temp_metadata(rp, sel)
            if md is None:
                jid = uuid.uuid4().hex.upper()
                st["rjobs"][jid] = {"RestoreJobId": jid, "RecoveryPointArn": rp["RecoveryPointArn"], "CreationDate": _ts(), "Status": "FAILED", "ResourceType": rp["ResourceType"],
                                    "IamRoleArn": sel["IamRoleArn"], "AccountId": ACCT, "CompletionDate": _ts(),
                                    "StatusMessage": f"Restore testing is not supported for {rp['ResourceType']} recovery points in Vyomi (the restore needs an existing target).",
                                    "CreatedBy": {"RestoreTestingPlanArn": plan["RestoreTestingPlanArn"]}}
                out.append(jid)
                continue
            status, doc = bv._restore(ddb, s3, rds, vpc, st, {"RecoveryPointArn": rp["RecoveryPointArn"], "IamRoleArn": sel["IamRoleArn"], "Metadata": md})
            if status != 200:
                continue
            jid = doc["RestoreJobId"]
            job = st["rjobs"][jid]
            job["CreatedBy"] = {"RestoreTestingPlanArn": plan["RestoreTestingPlanArn"]}
            job["RecoveryPointCreationDate"] = rp["CreationDate"]
            job["SourceResourceArn"] = rp["ResourceArn"]
            if job["Status"] == "COMPLETED":
                vs, vm = _validate(ddb, s3, rds, vpc, st, rp, job["CreatedResourceArn"])
                job["ValidationStatus"], job["ValidationStatusMessage"] = vs, vm
                st["rt_meta"][jid] = {"delete_at": now + sel["ValidationWindowHours"] * 3600, "rtype": rp["ResourceType"]}
            out.append(jid)
    plan["LastExecutionTime"] = now
    return out


def cleanup(ddb, s3, rds, vpc, st, now=None):
    """Delete the temporary resources of restore tests whose validation window has elapsed. Returns the restore job ids cleaned."""
    _init(st)
    now = now if now is not None else _ts()
    done = []
    for jid, m in list(st["rt_meta"].items()):
        job = st["rjobs"].get(jid)
        if job is None:
            st["rt_meta"].pop(jid, None)
            continue
        if m.get("deleted") or m["delete_at"] > now:
            continue
        try:
            _delete_created(ddb, s3, rds, vpc, m["rtype"], job["CreatedResourceArn"])
            job["DeletionStatus"], job["DeletionStatusMessage"] = "SUCCESSFUL", f"Deleted {job['CreatedResourceArn']} after the validation window."
        except Exception as e:  # noqa: BLE001
            job["DeletionStatus"], job["DeletionStatusMessage"] = "FAILED", str(e)[:300]
        m["deleted"] = True
        done.append(jid)
    return done


def put_validation_result(ddb, s3, rds, vpc, st, jid, p):
    job = st["rjobs"].get(jid)
    if job is None:
        return _e(404, "ResourceNotFoundException", f"Restore job {jid} does not exist.")
    if not (job.get("CreatedBy") or {}).get("RestoreTestingPlanArn") or jid not in st["rt_meta"]:
        return _e(400, "InvalidRequestException", "Validation results can only be submitted for restore jobs created by a restore testing plan.")
    vs = p.get("ValidationStatus")
    if vs not in ("FAILED", "SUCCESSFUL", "TIMED_OUT"):
        return _e(400, "InvalidParameterValueException", "ValidationStatus must be FAILED, SUCCESSFUL or TIMED_OUT.")
    if job.get("DeletionStatus"):
        return _e(400, "InvalidRequestException", "The restore testing validation window has ended; the restored resource was already deleted.")
    msg = p.get("ValidationStatusMessage")
    if msg is not None and (not isinstance(msg, str) or len(msg) > 4096):
        return _e(400, "InvalidParameterValueException", "ValidationStatusMessage must be at most 4096 characters.")
    job["ValidationStatus"] = vs
    if msg is not None:
        job["ValidationStatusMessage"] = msg
    st["rt_meta"][jid]["delete_at"] = 0                  # a submitted result ends the validation window: clean up now
    cleanup(ddb, s3, rds, vpc, st)
    return 200, {"RestoreJobId": jid}


# ═════════════════════════════ audit manager ═════════════════════════════
def _check_controls(controls):
    if not isinstance(controls, list) or not controls:
        return "FrameworkControls must contain at least one control."
    seen = set()
    for c in controls:
        n = (c or {}).get("ControlName")
        if n not in CONTROLS:
            return f"ControlName {n} is not a valid AWS Backup Audit Manager control."
        if n in seen:
            return f"Control {n} is listed more than once."
        seen.add(n)
        for ip in c.get("ControlInputParameters") or []:
            if not ip.get("ParameterName") or ip.get("ParameterValue") is None:
                return f"Control {n}: every ControlInputParameter needs ParameterName and ParameterValue."
            if ip["ParameterName"] in ("requiredFrequencyUnit",) and ip["ParameterValue"] not in ("hours", "days"):
                return f"Control {n}: requiredFrequencyUnit must be hours or days."
            if ip["ParameterName"] in ("requiredFrequencyValue", "requiredRetentionDays") and not str(ip["ParameterValue"]).isdigit():
                return f"Control {n}: {ip['ParameterName']} must be a positive integer."
        sc = c.get("ControlScope")
        if sc is not None and not isinstance(sc, dict):
            return f"Control {n}: ControlScope must be an object."
    return None


def _fw_view(f):
    return {k: v for k, v in f.items() if not k.startswith("_") and v is not None}


def _audit_handle(ddb, s3, rds, vpc, st, segs, method, p, query):
    fws, rps, rjs = st["frameworks"], st["report_plans"], st["report_jobs"]
    sub = segs[1] if len(segs) > 1 else ""
    if sub == "frameworks":
        if len(segs) == 2:
            if method == "POST":
                name = p.get("FrameworkName")
                if not name:
                    return _e(400, "MissingParameterValueException", "FrameworkName is required.")
                if not AUDIT_NAME_RE.match(name):
                    return _e(400, "InvalidParameterValueException", "FrameworkName must start with a letter and contain only letters, digits and '_'.")
                bad = _check_controls(p.get("FrameworkControls"))
                if bad:
                    return _e(400, "InvalidParameterValueException", bad)
                if name in fws:
                    if fws[name].get("IdempotencyToken") and fws[name]["IdempotencyToken"] == p.get("IdempotencyToken"):
                        return 200, {"FrameworkName": name, "FrameworkArn": fws[name]["FrameworkArn"]}
                    return _e(400, "AlreadyExistsException", f"A framework with name {name} already exists.")
                rec = {"FrameworkName": name, "FrameworkArn": _arn("framework", f"{name}-{uuid.uuid4().hex[:5]}"), "FrameworkDescription": p.get("FrameworkDescription", ""),
                       "FrameworkControls": p["FrameworkControls"], "CreationTime": _ts(), "DeploymentStatus": "COMPLETED", "FrameworkStatus": "ACTIVE",
                       "IdempotencyToken": p.get("IdempotencyToken")}
                fws[name] = rec
                if p.get("FrameworkTags"):
                    st["tags"][rec["FrameworkArn"]] = dict(p["FrameworkTags"])
                return 200, {"FrameworkName": name, "FrameworkArn": rec["FrameworkArn"]}
            if method == "GET":
                return 200, {"Frameworks": [{"FrameworkName": f["FrameworkName"], "FrameworkArn": f["FrameworkArn"], "FrameworkDescription": f["FrameworkDescription"],
                                             "NumberOfControls": len(f["FrameworkControls"]), "CreationTime": f["CreationTime"], "DeploymentStatus": f["DeploymentStatus"]}
                                            for f in fws.values()]}
            return None
        f = fws.get(segs[2])
        if f is None:
            return _e(404, "ResourceNotFoundException", f"Framework {segs[2]} does not exist.")
        if method == "GET":
            return 200, _fw_view(f)
        if method == "PUT":
            if "FrameworkControls" in p:
                bad = _check_controls(p["FrameworkControls"])
                if bad:
                    return _e(400, "InvalidParameterValueException", bad)
                f["FrameworkControls"] = p["FrameworkControls"]
            if "FrameworkDescription" in p:
                f["FrameworkDescription"] = p["FrameworkDescription"]
            return 200, {"FrameworkName": f["FrameworkName"], "FrameworkArn": f["FrameworkArn"], "CreationTime": f["CreationTime"]}
        if method == "DELETE":
            if any(f["FrameworkArn"] in (r["ReportSetting"].get("FrameworkArns") or []) for r in rps.values()):
                return _e(409, "ConflictException", f"Framework {f['FrameworkName']} is used by a report plan; delete or change the report plan first.")
            fws.pop(segs[2])
            return 204, None
        return None
    if sub == "report-plans":
        if len(segs) == 2:
            if method == "POST":
                name = p.get("ReportPlanName")
                if not name:
                    return _e(400, "MissingParameterValueException", "ReportPlanName is required.")
                if not AUDIT_NAME_RE.match(name):
                    return _e(400, "InvalidParameterValueException", "ReportPlanName must start with a letter and contain only letters, digits and '_'.")
                bad = _check_report_plan(st, p)
                if bad:
                    return _e(400, "InvalidParameterValueException", bad)
                if name in rps:
                    return _e(400, "AlreadyExistsException", f"A report plan with name {name} already exists.")
                ch = p["ReportDeliveryChannel"]
                rec = {"ReportPlanName": name, "ReportPlanArn": _arn("report-plan", f"{name}-{uuid.uuid4().hex[:5]}"), "ReportPlanDescription": p.get("ReportPlanDescription", ""),
                       "ReportSetting": p["ReportSetting"], "ReportDeliveryChannel": dict(ch, Formats=ch.get("Formats") or ["CSV"]), "CreationTime": _ts(),
                       "DeploymentStatus": "COMPLETED"}
                rps[name] = rec
                if p.get("ReportPlanTags"):
                    st["tags"][rec["ReportPlanArn"]] = dict(p["ReportPlanTags"])
                return 200, {"ReportPlanName": name, "ReportPlanArn": rec["ReportPlanArn"], "CreationTime": rec["CreationTime"]}
            if method == "GET":
                return 200, {"ReportPlans": [{k: v for k, v in r.items() if v is not None} for r in rps.values()]}
            return None
        r = rps.get(segs[2])
        if r is None:
            return _e(404, "ResourceNotFoundException", f"Report plan {segs[2]} does not exist.")
        if method == "GET":
            return 200, {"ReportPlan": {k: v for k, v in r.items() if v is not None}}
        if method == "PUT":
            merged = {"ReportDeliveryChannel": p.get("ReportDeliveryChannel", r["ReportDeliveryChannel"]), "ReportSetting": p.get("ReportSetting", r["ReportSetting"])}
            bad = _check_report_plan(st, merged)
            if bad:
                return _e(400, "InvalidParameterValueException", bad)
            r["ReportDeliveryChannel"] = dict(merged["ReportDeliveryChannel"], Formats=merged["ReportDeliveryChannel"].get("Formats") or ["CSV"])
            r["ReportSetting"] = merged["ReportSetting"]
            if "ReportPlanDescription" in p:
                r["ReportPlanDescription"] = p["ReportPlanDescription"]
            return 200, {"ReportPlanName": r["ReportPlanName"], "ReportPlanArn": r["ReportPlanArn"], "CreationTime": r["CreationTime"]}
        if method == "DELETE":
            rps.pop(segs[2])
            return 204, None
        return None
    if sub == "report-jobs":
        if len(segs) == 3 and method == "POST":
            r = rps.get(segs[2])
            if r is None:
                return _e(404, "ResourceNotFoundException", f"Report plan {segs[2]} does not exist.")
            return 200, {"ReportJobId": generate_report(ddb, s3, rds, vpc, st, r)}
        if len(segs) == 2 and method == "GET":
            rows = list(rjs.values())
            for qk, f in (("ReportPlanName", "_plan"), ("Status", "Status")):
                if query.get(qk):
                    rows = [j for j in rows if j.get(f) == query[qk]]
            return 200, {"ReportJobs": [_job_view(j) for j in rows]}
        if len(segs) == 3 and method == "GET":
            j = rjs.get(segs[2])
            if j is None:
                return _e(404, "ResourceNotFoundException", f"Report job {segs[2]} does not exist.")
            return 200, {"ReportJob": _job_view(j)}
    return None


def _job_view(j):
    return {k: v for k, v in j.items() if not k.startswith("_") and v is not None}


def _check_report_plan(st, p):
    ch, rs = p.get("ReportDeliveryChannel"), p.get("ReportSetting")
    if not isinstance(ch, dict) or not ch.get("S3BucketName"):
        return "ReportDeliveryChannel.S3BucketName is required."
    fm = ch.get("Formats")
    if fm is not None and (not isinstance(fm, list) or not fm or any(x not in ("CSV", "JSON") for x in fm)):
        return "ReportDeliveryChannel.Formats must contain CSV and/or JSON."
    if not isinstance(rs, dict) or rs.get("ReportTemplate") not in TEMPLATES:
        return f"ReportSetting.ReportTemplate must be one of {', '.join(TEMPLATES)}."
    if rs["ReportTemplate"] in ("RESOURCE_COMPLIANCE_REPORT", "CONTROL_COMPLIANCE_REPORT"):
        arns = rs.get("FrameworkArns")
        if not arns:
            return f"ReportSetting.FrameworkArns is required for {rs['ReportTemplate']}."
        known = {f["FrameworkArn"] for f in st["frameworks"].values()}
        for a in arns:
            if a not in known:
                return f"Framework {a} does not exist."
    return None


# ── compliance evaluation (real state) ──────────────────────────────────────────────
def _params(control):
    return {x["ParameterName"]: x["ParameterValue"] for x in control.get("ControlInputParameters") or []}


def _in_scope_resources(ddb, s3, rds, vpc, st):
    """(arn, type) of every protectable resource that exists, plus anything a plan selection or recovery point names."""
    bv = _bv()
    seen = {}
    try:
        for t in ddb.table_names():
            seen[f"arn:aws:dynamodb:{REGION}:{ACCT}:table/{t}"] = "DynamoDB"
    except Exception:  # noqa: BLE001
        pass
    for b in list(getattr(s3, "buckets", {})):
        if b != bv.ART_BUCKET:
            seen[f"arn:aws:s3:::{b}"] = "S3"
    if rds is not None:
        for i in rds.instance_ids():
            seen[f"arn:aws:rds:{REGION}:{ACCT}:db:{i}"] = "RDS"
        for c in _lazy("rds_gap_core")._g(rds)["clusters"].values():
            seen[c["DBClusterArn"]] = "Aurora"
    if vpc is not None:
        try:
            for vid in bv._vpc()._model(vpc)["volumes"]:
                seen[f"arn:aws:ec2:{REGION}:{ACCT}:volume/{vid}"] = "EBS"
        except Exception:  # noqa: BLE001
            pass
    for rp in st["rps"].values():
        seen.setdefault(rp["ResourceArn"], rp["ResourceType"])
    return seen


def _plan_rules_for(st, arn):
    out = []
    for sel in st["selections"].values():
        if any(fnmatch.fnmatch(arn, a) for a in sel["BackupSelection"].get("Resources") or []):
            plan = st["plans"].get(sel["BackupPlanId"])
            if plan:
                out += plan["BackupPlan"].get("Rules") or []
    return out


def _freq_seconds(spec):
    sc = _lazy("schedule_core")
    a = sc.next_after(spec, 1_700_000_000.0)
    b = sc.next_after(spec, a) if a else None
    return (b - a) if a and b else None


def evaluate_control(st, control, arn, rtype, now):
    """COMPLIANT | NON_COMPLIANT | NOT_APPLICABLE | INSUFFICIENT_DATA for one control on one resource, from real state."""
    n, prm = control["ControlName"], _params(control)
    sc = control.get("ControlScope") or {}
    if sc.get("ComplianceResourceTypes") and rtype not in sc["ComplianceResourceTypes"]:
        return "NOT_APPLICABLE", "Resource type is outside the control scope."
    if sc.get("ComplianceResourceIds") and arn.rsplit("/", 1)[-1].rsplit(":", 1)[-1] not in sc["ComplianceResourceIds"] and arn not in sc["ComplianceResourceIds"]:
        return "NOT_APPLICABLE", "Resource is outside the control scope."
    rps = [r for r in st["rps"].values() if r["ResourceArn"] == arn]
    vaults = st["vaults"]
    if n == "BACKUP_RESOURCES_PROTECTED_BY_BACKUP_PLAN":
        ok = bool(_plan_rules_for(st, arn))
        return ("COMPLIANT", "Covered by a backup plan selection.") if ok else ("NON_COMPLIANT", "No backup plan selection covers this resource.")
    if n == "BACKUP_PLAN_MIN_FREQUENCY_AND_MIN_RETENTION_CHECK":
        rules = _plan_rules_for(st, arn)
        if not rules:
            return "NON_COMPLIANT", "No backup plan covers this resource."
        need_freq = int(prm.get("requiredFrequencyValue", 1)) * (3600 if prm.get("requiredFrequencyUnit", "days") == "hours" else 86400)
        need_ret = int(prm.get("requiredRetentionDays", 1))
        for r in rules:
            f = _freq_seconds(r.get("ScheduleExpression") or "")
            ret = (r.get("Lifecycle") or {}).get("DeleteAfterDays")
            if f is not None and f <= need_freq and (ret is None or ret >= need_ret):
                return "COMPLIANT", "A plan rule meets the required frequency and retention."
        return "NON_COMPLIANT", "No plan rule meets the required frequency and retention."
    if not rps:
        return "INSUFFICIENT_DATA", "The resource has no recovery points yet."
    if n == "BACKUP_RECOVERY_POINT_ENCRYPTED":
        bad = [r["RecoveryPointArn"] for r in rps if not r.get("IsEncrypted")]
        return ("COMPLIANT", "All recovery points are encrypted.") if not bad else ("NON_COMPLIANT", f"{len(bad)} recovery point(s) are not encrypted.")
    if n == "BACKUP_RECOVERY_POINT_MINIMUM_RETENTION_CHECK":
        need = int(prm.get("requiredRetentionDays", 1))
        bad = [r for r in rps if (r.get("Lifecycle") or {}).get("DeleteAfterDays") is not None and r["Lifecycle"]["DeleteAfterDays"] < need]
        return ("COMPLIANT", f"All recovery points are kept at least {need} days.") if not bad else ("NON_COMPLIANT", f"{len(bad)} recovery point(s) are kept fewer than {need} days.")
    if n == "BACKUP_RECOVERY_POINT_MANUAL_DELETION_DISABLED":
        def protected(r):
            v = vaults.get(r["BackupVaultName"]) or {}
            pol = v.get("_policy")
            txt = json.dumps(json.loads(pol) if isinstance(pol, str) else pol or {})
            return bool(v.get("Locked")) or ('"Deny"' in txt and "backup:DeleteRecoveryPoint" in txt)
        bad = [r for r in rps if not protected(r)]
        return ("COMPLIANT", "Every vault denies manual deletion (vault lock or deny policy).") if not bad else ("NON_COMPLIANT", f"{len(bad)} recovery point(s) sit in a vault that allows manual deletion.")
    if n == "BACKUP_RESOURCES_PROTECTED_BY_BACKUP_VAULT_LOCK":
        bad = [r for r in rps if not (vaults.get(r["BackupVaultName"]) or {}).get("Locked")]
        return ("COMPLIANT", "All recovery points are in locked vaults.") if not bad else ("NON_COMPLIANT", f"{len(bad)} recovery point(s) are in an unlocked vault.")
    if n == "BACKUP_LAST_RECOVERY_POINT_CREATED":
        win = int(prm.get("recoveryPointAgeValue", prm.get("requiredFrequencyValue", 1))) * (3600 if prm.get("recoveryPointAgeUnit", prm.get("requiredFrequencyUnit", "days")) == "hours" else 86400)
        last = max(r["CreationDate"] for r in rps)
        return ("COMPLIANT", "The last recovery point is recent enough.") if now - last <= win else ("NON_COMPLIANT", "The last recovery point is older than the required window.")
    return "INSUFFICIENT_DATA", "Control is not evaluated."


def evaluate_framework(ddb, s3, rds, vpc, st, fw, now=None):
    """[{ControlName, ResourceArn, ResourceType, ComplianceStatus, Reason}] for a framework against real state."""
    now = now if now is not None else _ts()
    rows = []
    res = _in_scope_resources(ddb, s3, rds, vpc, st)
    for c in fw["FrameworkControls"]:
        for arn, t in sorted(res.items()):
            status, why = evaluate_control(st, c, arn, t, now)
            rows.append({"ControlName": c["ControlName"], "ResourceArn": arn, "ResourceType": t, "ComplianceStatus": status, "Reason": why})
    return rows


# ── report jobs ───────────────────────────────────────────────────────────────────────
def _report_rows(ddb, s3, rds, vpc, st, rplan):
    tpl = rplan["ReportSetting"]["ReportTemplate"]
    if tpl == "BACKUP_JOB_REPORT":
        return [{"BackupJobId": j["BackupJobId"], "ResourceArn": j["ResourceArn"], "ResourceType": j["ResourceType"], "BackupVaultName": j["BackupVaultName"], "State": j["State"],
                 "CreationDate": j["CreationDate"], "CompletionDate": j.get("CompletionDate"), "RecoveryPointArn": j.get("RecoveryPointArn"), "StatusMessage": j.get("StatusMessage")}
                for j in st["bjobs"].values()]
    if tpl == "COPY_JOB_REPORT":
        return [{"CopyJobId": j["CopyJobId"], "ResourceArn": j.get("ResourceArn"), "ResourceType": j.get("ResourceType"), "State": j["State"],
                 "SourceRecoveryPointArn": j.get("RecoveryPointArn"), "DestinationBackupVaultArn": j.get("DestinationBackupVaultArn"),
                 "DestinationRecoveryPointArn": j.get("DestinationRecoveryPointArn"), "CreationDate": j["CreationDate"], "CompletionDate": j.get("CompletionDate"),
                 "StatusMessage": j.get("StatusMessage")} for j in (st.get("jobs") or {}).values()]
    if tpl == "RESTORE_JOB_REPORT":
        return [{"RestoreJobId": j["RestoreJobId"], "ResourceType": j.get("ResourceType"), "RecoveryPointArn": j["RecoveryPointArn"], "Status": j["Status"],
                 "CreatedResourceArn": j.get("CreatedResourceArn"), "ValidationStatus": j.get("ValidationStatus"), "DeletionStatus": j.get("DeletionStatus"),
                 "RestoreTestingPlanArn": (j.get("CreatedBy") or {}).get("RestoreTestingPlanArn"), "CreationDate": j["CreationDate"], "CompletionDate": j.get("CompletionDate"),
                 "StatusMessage": j.get("StatusMessage")} for j in st["rjobs"].values()]
    rows = []
    for arn in rplan["ReportSetting"].get("FrameworkArns") or []:
        fw = next((f for f in st["frameworks"].values() if f["FrameworkArn"] == arn), None)
        if fw is None:
            continue
        ev = evaluate_framework(ddb, s3, rds, vpc, st, fw)
        if tpl == "RESOURCE_COMPLIANCE_REPORT":
            rows += [dict(FrameworkArn=arn, **r) for r in ev]
        else:
            for c in fw["FrameworkControls"]:
                mine = [r for r in ev if r["ControlName"] == c["ControlName"]]
                cnt = lambda s: sum(1 for r in mine if r["ComplianceStatus"] == s)
                rows.append({"FrameworkArn": arn, "ControlName": c["ControlName"], "CompliantResources": cnt("COMPLIANT"), "NonCompliantResources": cnt("NON_COMPLIANT"),
                             "NotApplicableResources": cnt("NOT_APPLICABLE"), "InsufficientDataResources": cnt("INSUFFICIENT_DATA"),
                             "ComplianceStatus": "NON_COMPLIANT" if cnt("NON_COMPLIANT") else ("COMPLIANT" if cnt("COMPLIANT") else "INSUFFICIENT_DATA")})
    return rows


def generate_report(ddb, s3, rds, vpc, st, rplan, now=None):
    """Run one report job: compute the rows from real state and write the CSV / JSON object(s) into the S3 bucket. Returns the job id."""
    jid = uuid.uuid4().hex
    tpl = rplan["ReportSetting"]["ReportTemplate"]
    ch = rplan["ReportDeliveryChannel"]
    job = {"ReportJobId": jid, "ReportPlanArn": rplan["ReportPlanArn"], "ReportTemplate": tpl, "CreationTime": _ts(), "Status": "RUNNING", "_plan": rplan["ReportPlanName"]}
    st["report_jobs"][jid] = job
    if not s3.bucket_exists(ch["S3BucketName"]):
        job.update({"Status": "FAILED", "StatusMessage": f"The report delivery bucket {ch['S3BucketName']} does not exist.", "CompletionTime": _ts()})
        return jid
    rows = _report_rows(ddb, s3, rds, vpc, st, rplan)
    stamp = datetime.now(timezone.utc)
    prefix = (ch.get("S3KeyPrefix") or "").strip("/")
    base = "/".join(x for x in (prefix, "Backup", ACCT, REGION, tpl, stamp.strftime("%Y/%m/%d"), jid) if x)
    keys = []
    c = _bv()._s3c()
    for fmt in ch["Formats"]:
        if fmt == "CSV":
            buf = io.StringIO()
            cols = list(rows[0].keys()) if rows else _default_cols(tpl)
            w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore", lineterminator="\n")
            w.writeheader()
            for r in rows:
                w.writerow({k: ("" if v is None else v) for k, v in r.items()})
            key, body, ctype = f"{base}.csv", buf.getvalue().encode(), "text/csv"
        else:
            key, body, ctype = f"{base}.json", json.dumps({"ReportJobId": jid, "ReportTemplate": tpl, "GeneratedAt": _ts(), "Rows": rows}, default=str).encode(), "application/json"
        c.put_object(s3, ch["S3BucketName"], key, body, {"content-type": ctype})
        keys.append(key)
    job.update({"Status": "COMPLETED", "CompletionTime": _ts(), "ReportDestination": {"S3BucketName": ch["S3BucketName"], "S3Keys": keys}})
    return jid


def _default_cols(tpl):
    return {"BACKUP_JOB_REPORT": ["BackupJobId", "ResourceArn", "ResourceType", "BackupVaultName", "State", "CreationDate", "CompletionDate", "RecoveryPointArn", "StatusMessage"],
            "COPY_JOB_REPORT": ["CopyJobId", "ResourceArn", "ResourceType", "State", "SourceRecoveryPointArn", "DestinationBackupVaultArn", "DestinationRecoveryPointArn", "CreationDate", "CompletionDate", "StatusMessage"],
            "RESTORE_JOB_REPORT": ["RestoreJobId", "ResourceType", "RecoveryPointArn", "Status", "CreatedResourceArn", "ValidationStatus", "DeletionStatus", "RestoreTestingPlanArn", "CreationDate", "CompletionDate", "StatusMessage"],
            "RESOURCE_COMPLIANCE_REPORT": ["FrameworkArn", "ControlName", "ResourceArn", "ResourceType", "ComplianceStatus", "Reason"],
            "CONTROL_COMPLIANCE_REPORT": ["FrameworkArn", "ControlName", "CompliantResources", "NonCompliantResources", "NotApplicableResources", "InsufficientDataResources", "ComplianceStatus"]}[tpl]


# ═════════════════════════════ dispatch + scheduler ═════════════════════════════
def handle(ddb, s3, rds, vpc, st, method, segs, query, p):
    _init(st)
    k = segs[0]
    if k == "restore-testing" and len(segs) >= 2 and segs[1] == "plans":
        return _rt_handle(st, segs, method, p, query)
    if k == "audit":
        return _audit_handle(ddb, s3, rds, vpc, st, segs, method, p, query)
    if k == "restore-jobs" and len(segs) == 3 and segs[2] == "validations" and method == "PUT":
        return put_validation_result(ddb, s3, rds, vpc, st, segs[1], p)
    return None


def tick(router, now, tk, log):
    """Scheduler seam hook (core/schedule_core._aws_backup): fire restore testing plans, auto-run report plans every 24h, clean up due restore tests."""
    bc = _lazy("backup_core")
    st = bc._state(router.s3)
    _bv()._init(st)
    _init(st)
    ran = 0
    live = set()
    for name, plan in list(st["rt_plans"].items()):
        key = f"awsrestoretest:{name}"
        live.add(key)
        if tk.due(key, plan["ScheduleExpression"], now):
            jobs = run_plan(router.ddb, router.s3, router.rds, router.vpc, st, name, now)
            ran += len(jobs)
            log.append({"provider": "aws-backup-restore-testing", "plan": name, "restore_jobs": jobs})
    tk.forget_missing("awsrestoretest:", live)
    live = set()
    for name, rp in list(st["report_plans"].items()):
        key = f"awsreport:{name}"
        live.add(key)
        if tk.due(key, "rate(1 day)", now):
            jid = generate_report(router.ddb, router.s3, router.rds, router.vpc, st, rp, now)
            ran += 1
            log.append({"provider": "aws-backup-report", "plan": name, "report_job": jid})
    tk.forget_missing("awsreport:", live)
    for jid in cleanup(router.ddb, router.s3, router.rds, router.vpc, st, now):
        log.append({"provider": "aws-backup-restore-testing", "cleaned": jid})
    return ran
