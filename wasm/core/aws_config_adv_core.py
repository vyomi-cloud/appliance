# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""AWS Config, wave 2 control plane (substrate-free, stdlib only, Pyodide-safe): configuration items + history, advanced queries,
aggregators, organization rules / conformance packs, remediation, EventBridge compliance events.

Called from `aws_config_core.handle` for the operations it does not own (`handle_op`). State lives in the same
`store.account["config"]` dict as the rest of Config.

What is real here, and what is not (kept in step with core/capabilities/aws/config.json):
  * Configuration items are DERIVED from the simulator's stores (the same inventory the rules read). History is captured, while a
    recorder is recording, whenever a Config API call observes the inventory (any compliance / history / select / snapshot call or
    StartConfigRulesEvaluation): there is no hook into every service's mutations, so two changes between two calls collapse into
    one item and a delete+recreate between calls is invisible.
  * SelectResourceConfig / SelectAggregateResourceConfig implement a SQL subset: SELECT fields | * | COUNT/SUM/AVG/MIN/MAX [AS], WHERE
    with = != <> < <= > >= IN LIKE BETWEEN IS [NOT] NULL AND OR NOT and parentheses, GROUP BY, ORDER BY, LIMIT. No sub-selects or JOIN.
  * Aggregators and organization rules/packs run over ONE simulated account that holds resources; other organization member accounts
    exist (organizations_core) but have no resources, so they contribute nothing and their deployment status is recorded, not run.
  * Remediation executes a small set of SSM Automation documents the engine implements itself (S3 versioning, S3 default encryption,
    closing world-open admin ports on a security group) or a custom Automation document with steps in the SSM store.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import re
import time
import uuid

ACCOUNT = "123456789012"
REGION = "us-east-1"
C, N, I = "COMPLIANT", "NON_COMPLIANT", "INSUFFICIENT_DATA"
MAX_HISTORY = 100
MAX_AGGREGATORS = 50
ORG_ACCESS = "config-multiaccountsetup.amazonaws.com"


def _cc():
    try:
        from core import aws_config_core as cc
    except ImportError:
        import aws_config_core as cc  # type: ignore
    return cc


def _packs():
    try:
        from core import aws_config_packs_core as pk
    except ImportError:
        import aws_config_packs_core as pk  # type: ignore
    return pk


def _g(store) -> dict:
    g = _cc()._st(store)
    for k in ("history", "aggregators", "authorizations", "org_rules", "org_packs", "remediations", "rem_exec", "rem_exceptions",
              "stored_queries", "last", "rem_attempts", "retention"):
        g.setdefault(k, {} if k not in ("rem_exec",) else [])
    return g


# ───────────────────────────── resources / configuration items ─────────────────────────────
def _arn(svc, tail, region=True):
    return f"arn:aws:{svc}:{REGION if region else ''}:{ACCOUNT}:{tail}"


def resources(inv: dict) -> list:
    """Every resource the simulator can describe as a configuration item: dicts with type,id,name,arn,az,configuration."""
    out = []

    def add(rtype, rid, name, arn, conf, az="Regional", tags=None, rel=None):
        out.append({"type": rtype, "id": str(rid), "name": name or str(rid), "arn": arn, "az": az, "configuration": conf,
                    "tags": tags or {}, "relationships": rel or []})
    acct = inv.get("account", ACCOUNT)
    add("AWS::::Account", acct, acct, f"arn:aws:iam::{acct}:root", {"accountId": acct})
    for n, b in sorted(inv["buckets"].items()):
        bpa = b.get("bpa") or {}
        add("AWS::S3::Bucket", n, n, f"arn:aws:s3:::{n}", {
            "name": n, "versioning": b.get("versioning", "Disabled"), "serverSideEncryptionEnabled": bool(b.get("encrypted")),
            "sseAlgorithm": b.get("sse_algorithm", ""), "publicAccessBlock": {k: bool(bpa.get(k)) for k in ("BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy", "RestrictPublicBuckets")},
            "loggingEnabled": bool(b.get("logging")), "objectLockEnabled": bool(b.get("object_lock")), "replicationEnabled": bool(b.get("replication")),
            "lifecycleEnabled": bool(b.get("lifecycle")), "sslOnlyPolicy": bool(b.get("ssl_only")), "publicReadPolicy": bool(b.get("public_read_policy"))})
    for u in inv["users"]:
        add("AWS::IAM::User", u["name"], u["name"], f"arn:aws:iam::{acct}:user/{u['name']}", {
            "userName": u["name"], "passwordEnabled": bool(u["console"]), "mfaEnabled": bool(u["mfa"]),
            "accessKeys": [{"accessKeyId": k["id"], "status": k["status"]} for k in u.get("keys", [])],
            "attachedManagedPolicies": list(u.get("attached", [])), "inlinePolicyCount": u.get("inline", 0), "groupList": list(u.get("groups", []))})
    for g in inv.get("groups", []):
        add("AWS::IAM::Group", g["name"], g["name"], f"arn:aws:iam::{acct}:group/{g['name']}", {"groupName": g["name"], "memberCount": g["members"], "attachedManagedPolicies": g["attached"]})
    for r in inv.get("roles", []):
        add("AWS::IAM::Role", r["name"], r["name"], f"arn:aws:iam::{acct}:role/{r['name']}", {"roleName": r["name"], "attachedManagedPolicies": r["attached"], "inlinePolicyCount": r["inline"]})
    for p in inv.get("policies", []):
        add("AWS::IAM::Policy", p["arn"], p["name"], p["arn"], {"policyName": p["name"], "policyDocument": p["doc"]})
    for s in inv.get("sgs_full", []):
        add("AWS::EC2::SecurityGroup", s["id"], s["id"], _arn("ec2", f"security-group/{s['id']}"), {
            "groupId": s["id"], "default": s["default"], "ipPermissions": s["ingress_rules"], "ipPermissionsEgressCount": s["egress"]})
    ins = {i["id"]: i for i in inv["instances"]}
    for i in inv.get("instances_full", []):
        base = ins.get(i["id"], {})
        add("AWS::EC2::Instance", i["id"], i["id"], _arn("ec2", f"instance/{i['id']}"), {
            "instanceId": i["id"], "instanceType": i["type"], "state": {"name": i["state"]}, "publicIpAddress": base.get("public_ip", ""),
            "securityGroups": [{"groupId": x} for x in base.get("sg_ids", [])], "metadataOptions": {"httpTokens": i["tokens"]},
            "monitoring": {"state": "enabled" if i["monitoring"] else "disabled"}, "iamInstanceProfile": i["profile"], "ebsOptimized": i["ebs_optimized"], "imageId": i["image"]},
            rel=[{"resourceType": "AWS::EC2::SecurityGroup", "resourceId": x, "relationshipName": "Is associated with SecurityGroup"} for x in base.get("sg_ids", [])])
    for v in inv["volumes"]:
        add("AWS::EC2::Volume", v["id"], v["id"], _arn("ec2", f"volume/{v['id']}"), {"volumeId": v["id"], "encrypted": v["encrypted"], "state": v.get("state", ""), "attached": bool(v.get("attached"))})
    for v in inv.get("vpcs", []):
        add("AWS::EC2::VPC", v["id"], v["id"], _arn("ec2", f"vpc/{v['id']}"), {"vpcId": v["id"], "flowLogsEnabled": v["flow_logs"], "internetGatewayId": v.get("igw")})
    for s in inv.get("subnets", []):
        add("AWS::EC2::Subnet", s["id"], s["id"], _arn("ec2", f"subnet/{s['id']}"), {"subnetId": s["id"], "mapPublicIpOnLaunch": s["public_ip"]})
    for g in inv.get("igws", []):
        add("AWS::EC2::InternetGateway", g["id"], g["id"], _arn("ec2", f"internet-gateway/{g['id']}"), {"internetGatewayId": g["id"], "vpcId": g["vpc_id"]})
    for e in inv.get("eips", []):
        add("AWS::EC2::EIP", e["id"], e["ip"], _arn("ec2", f"eip-allocation/{e['id']}"), {"allocationId": e["id"], "publicIp": e["ip"], "associated": e["assoc"]})
    for d in inv["dbs"]:
        add("AWS::RDS::DBInstance", d["id"], d["id"], _arn("rds", f"db:{d['id']}"), {
            "dBInstanceIdentifier": d["id"], "storageEncrypted": d["encrypted"], "publiclyAccessible": d["public"], "backupRetentionPeriod": d.get("backup"),
            "multiAZ": d.get("multi_az"), "deletionProtection": d.get("deletion_protection"), "autoMinorVersionUpgrade": d.get("minor"), "engine": d.get("engine"), "dBInstanceClass": d.get("cls")})
    for k in inv["keys"]:
        add("AWS::KMS::Key", k["id"], k["id"], _arn("kms", f"key/{k['id']}"), {"keyId": k["id"], "keyState": k["state"], "keyRotationEnabled": k["rotation"]})
    for t in inv.get("trail_list", []):
        add("AWS::CloudTrail::Trail", t["name"], t["name"], _arn("cloudtrail", f"trail/{t['name']}"), {
            "name": t["name"], "logFileValidationEnabled": t["validation"], "kmsKeyId": t["kms"], "isMultiRegionTrail": t["multi"], "isLogging": t["logging"]})
    for f in inv.get("lambda_full", []):
        add("AWS::Lambda::Function", f["name"], f["name"], _arn("lambda", f"function:{f['name']}"), {
            "functionName": f["name"], "runtime": f["runtime"], "timeout": f["timeout"], "memorySize": f["memory"], "inVpc": f["vpc"], "deadLetterConfigured": f["dlq"], "tracingMode": f["tracing"]})
    for t in inv.get("topics", []):
        add("AWS::SNS::Topic", t["arn"], t["name"], t["arn"], {"topicArn": t["arn"], "kmsMasterKeyId": t["kms"]})
    for q in inv.get("queues", []):
        add("AWS::SQS::Queue", q["name"], q["name"], _arn("sqs", q["name"]), {"queueName": q["name"], "kmsMasterKeyId": q["kms"], "sqsManagedSseEnabled": q["sse"]})
    for e in inv.get("elbs", []):
        add("AWS::ElasticLoadBalancingV2::LoadBalancer", e["arn"], e["name"], e["arn"], {
            "loadBalancerName": e["name"], "type": e["type"], "scheme": e["scheme"], "attributes": e["attrs"], "listeners": e["listeners"]})
    return out


def resource_types(inv=None) -> list:
    return sorted({"AWS::::Account", "AWS::S3::Bucket", "AWS::IAM::User", "AWS::IAM::Group", "AWS::IAM::Role", "AWS::IAM::Policy", "AWS::EC2::SecurityGroup",
                   "AWS::EC2::Instance", "AWS::EC2::Volume", "AWS::EC2::VPC", "AWS::EC2::Subnet", "AWS::EC2::InternetGateway", "AWS::EC2::EIP",
                   "AWS::RDS::DBInstance", "AWS::KMS::Key", "AWS::CloudTrail::Trail", "AWS::Lambda::Function", "AWS::SNS::Topic", "AWS::SQS::Queue",
                   "AWS::ElasticLoadBalancingV2::LoadBalancer"})


def _md5(conf) -> str:
    return hashlib.md5(json.dumps(conf, sort_keys=True, default=str).encode()).hexdigest()


def _ci(res, status, now, state_id, with_conf=True) -> dict:
    ci = {"version": "1.3", "accountId": ACCOUNT, "configurationItemCaptureTime": now, "configurationItemStatus": status,
          "configurationStateId": str(state_id), "configurationItemMD5Hash": _md5(res["configuration"]), "arn": res["arn"],
          "resourceType": res["type"], "resourceId": res["id"], "resourceName": res["name"], "awsRegion": REGION,
          "availabilityZone": res["az"], "tags": dict(res["tags"]), "relatedEvents": [], "relationships": list(res["relationships"]),
          "supplementaryConfiguration": {}}
    if with_conf:
        ci["_conf"] = res["configuration"]
    return ci


def _public_ci(ci) -> dict:
    out = {k: v for k, v in ci.items() if not k.startswith("_")}
    out["configuration"] = json.dumps(ci.get("_conf") or {}, sort_keys=True, default=str)
    return out


def _recording_types(g):
    """None = not recording; set() = all; otherwise the allowed resource types."""
    rec = [r for r in g["recorders"].values() if r.get("_recording")]
    if not rec:
        return None
    rg = rec[0].get("recordingGroup") or {}
    if rg.get("allSupported", True) and not rg.get("resourceTypes"):
        return set()
    return set(rg.get("resourceTypes") or [])


def record(store, inv, ctx=None) -> list:
    """Capture configuration items for what changed since the last observation. Returns the new items."""
    g = _g(store)
    allowed = _recording_types(g)
    if allowed is None:
        return []
    now = time.time()
    seen, new = set(), []
    for res in resources(inv):
        if allowed and res["type"] not in allowed:
            continue
        key = res["type"] + "|" + res["id"]
        seen.add(key)
        hist = g["history"].setdefault(key, [])
        last = hist[-1] if hist else None
        h = _md5(res["configuration"])
        if last is None or last["configurationItemStatus"] == "ResourceDeleted":
            status = "ResourceDiscovered"
        elif last["configurationItemMD5Hash"] != h:
            status = "OK"
        else:
            continue
        ci = _ci(res, status, now, int(now * 1000) + len(new))
        hist.append(ci)
        del hist[:-MAX_HISTORY]
        new.append((ci, last))
    for key, hist in g["history"].items():
        if key not in seen and hist and hist[-1]["configurationItemStatus"] != "ResourceDeleted" and (not allowed or key.split("|")[0] in allowed):
            gone = dict(hist[-1])
            gone.update({"configurationItemStatus": "ResourceDeleted", "configurationItemCaptureTime": now, "configurationStateId": str(int(now * 1000) + len(new))})
            hist.append(gone)
            new.append((gone, hist[-2]))
    if new and ctx and ctx.get("emit"):
        for ci, prev in new:
            kind = "CREATE" if ci["configurationItemStatus"] == "ResourceDiscovered" else ("DELETE" if ci["configurationItemStatus"] == "ResourceDeleted" else "UPDATE")
            diff = {}
            if kind == "UPDATE" and prev:
                a, b = prev.get("_conf") or {}, ci.get("_conf") or {}
                for k in sorted(set(a) | set(b)):
                    if a.get(k) != b.get(k):
                        diff[f"Configuration.{k}"] = {"previousValue": a.get(k), "updatedValue": b.get(k), "changeType": "UPDATE"}
            _emit(ctx, "Config Configuration Item Change", [ci["arn"]], {
                "recordVersion": "1.3", "messageType": "ConfigurationItemChangeNotification", "notificationCreationTime": _iso(now),
                "configurationItemDiff": {"changedProperties": diff, "changeType": kind}, "configurationItem": _public_ci(ci) | {"configurationItemCaptureTime": _iso(ci["configurationItemCaptureTime"])}})
    if new:
        store.persist()
        try:
            invoke_lambda_rules(store, ctx, items=[c for c, _ in new], trigger="change")
        except Exception:
            pass
    return [c for c, _ in new]


def _iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(t))


def _emit(ctx, detail_type, resources_, detail):
    try:
        if ctx and ctx.get("emit"):
            ctx["emit"](detail_type, resources_, detail)
    except Exception:
        pass


# ───────────────────────────── compliance change tracking (events + automatic remediation) ─────────────────────────────
def sync_compliance(store, inv, ctx=None):
    """Compare the live evaluation with the last observed one; emit `Config Rules Compliance Change` events for every flip and run
    automatic remediation for resources that turned NON_COMPLIANT. Called whenever Config evaluates (there is no scheduler)."""
    cc = _cc()
    g = _g(store)
    last = g["last"]
    cur = {}
    for n, r in g["rules"].items():
        if r.get("_deleted"):
            continue
        for e in cc._results(r, inv):
            q = e["EvaluationResultIdentifier"]["EvaluationResultQualifier"]
            cur[f"{n}|{q['ResourceType']}|{q['ResourceId']}"] = (e["ComplianceType"], r["ConfigRuleArn"], e)
    changed = False
    first = not last
    for key, (ct, arn, e) in cur.items():
        old = last.get(key)
        if old == ct:
            continue
        changed = True
        n, rt, rid = key.split("|", 2)
        if not first or old is None:
            if not (first and ct == C):                           # do not announce the initial baseline of compliant resources
                now = time.time()
                body = {"resourceId": rid, "awsRegion": REGION, "awsAccountId": ACCOUNT, "configRuleName": n, "recordVersion": "1.0", "configRuleARN": arn,
                        "messageType": "ComplianceChangeNotification", "newEvaluationResult": {
                            "evaluationResultIdentifier": {"evaluationResultQualifier": {"configRuleName": n, "resourceType": rt, "resourceId": rid}, "orderOfExecution": 1},
                            "complianceType": ct, "resultRecordedTime": _iso(now), "configRuleInvokedTime": _iso(now)},
                        "notificationCreationTime": _iso(now), "resourceType": rt}
                if old:
                    body["oldEvaluationResult"] = {"evaluationResultIdentifier": body["newEvaluationResult"]["evaluationResultIdentifier"], "complianceType": old}
                _emit(ctx, "Config Rules Compliance Change", [rid], body)
        if ct == N:
            _auto_remediate(store, n, rt, rid, ctx)
    for key in list(last):
        if key not in cur:
            del last[key]
            changed = True
    for key, (ct, _, _) in cur.items():
        last[key] = ct
    if changed:
        store.persist()


# ───────────────────────────── remediation ─────────────────────────────
def _run_document(ctx, doc, params):
    """-> (ok, message). Built-in Automation documents the engine implements, else a custom Automation document in the SSM store."""
    ctx = ctx or {}
    s3 = ctx.get("s3")
    if doc == "AWS-ConfigureS3BucketVersioning":
        b, st = params.get("BucketName"), params.get("VersioningState", "Enabled")
        if not s3 or b not in getattr(s3, "buckets", {}):
            return False, f"Bucket {b} does not exist."
        if st not in ("Enabled", "Suspended"):
            return False, "VersioningState must be Enabled or Suspended."
        s3.buckets[b]["versioning"] = st
        s3.persist()
        return True, f"Versioning on {b} set to {st}."
    if doc == "AWS-EnableS3BucketEncryption":
        b, alg = params.get("BucketName"), params.get("SSEAlgorithm", "AES256")
        if not s3 or b not in getattr(s3, "buckets", {}):
            return False, f"Bucket {b} does not exist."
        if alg not in ("AES256", "aws:kms"):
            return False, "SSEAlgorithm must be AES256 or aws:kms."
        s3.buckets[b].setdefault("cfg", {})["encryption"] = (
            '<ServerSideEncryptionConfiguration xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><Rule><ApplyServerSideEncryptionByDefault>'
            f"<SSEAlgorithm>{alg}</SSEAlgorithm></ApplyServerSideEncryptionByDefault></Rule></ServerSideEncryptionConfiguration>")
        s3.persist()
        return True, f"Default encryption on {b} set to {alg}."
    if doc == "AWS-DisablePublicAccessForSecurityGroup":
        model = ctx["vpc"]() if ctx.get("vpc") else None
        sg = ((model or {}).get("sgs") or {}).get(params.get("GroupId"))
        if not sg:
            return False, f"Security group {params.get('GroupId')} does not exist."
        for r in sg.get("ingress", []):
            lo, hi = int(r.get("from_port") or 0), int(r.get("to_port") or 0)
            if str(r.get("protocol")) in ("tcp", "6") and ((lo <= 22 <= hi) or (lo <= 3389 <= hi)):
                r["cidrs"] = [c for c in r.get("cidrs", []) if c not in ("0.0.0.0/0", "::/0")]
        sg["ingress"] = [r for r in sg.get("ingress", []) if r.get("cidrs") or r.get("sgs")]
        if ctx.get("persist_vpc"):
            ctx["persist_vpc"]()
        return True, f"World-open SSH/RDP rules removed from {params.get('GroupId')}."
    call = ctx.get("ssm_call")
    if call:
        st, body = call("StartAutomationExecution", {"DocumentName": doc, "Parameters": {k: [str(v)] for k, v in params.items()}})
        if st >= 300:
            return False, str(body.get("message") or body.get("Message") or f"Document {doc} could not be started.")
        eid = body.get("AutomationExecutionId")
        st2, b2 = call("GetAutomationExecution", {"AutomationExecutionId": eid})
        ex = (b2 or {}).get("AutomationExecution") or {}
        status = ex.get("AutomationExecutionStatus", "Failed")
        return status in ("Success", "InProgress"), ex.get("FailureMessage") or f"Automation execution {eid}: {status}."
    return False, f"Document {doc} is not available."


def _params_for(rem, rid):
    out = {}
    for k, v in (rem.get("Parameters") or {}).items():
        if isinstance(v, dict) and "ResourceValue" in v:
            out[k] = rid
        elif isinstance(v, dict) and "StaticValue" in v:
            vals = (v["StaticValue"] or {}).get("Values") or []
            out[k] = vals[0] if len(vals) == 1 else ",".join(vals)
    return out


def _remediate(store, rule, rtype, rid, ctx, automatic=False):
    cc = _cc()
    g = _g(store)
    rem = g["remediations"].get(rule)
    t0 = time.time()
    ex = {"RemediationExecutionStatus": {"ResourceKey": {"resourceType": rtype, "resourceId": rid}, "State": "IN_PROGRESS", "InvocationTime": t0,
                                         "LastUpdatedTime": t0, "StepDetails": []}, "_rule": rule}
    ok, msg = _run_document(ctx, rem["TargetId"], _params_for(rem, rid))
    t1 = time.time()
    step = {"Name": rem["TargetId"], "State": "SUCCEEDED" if ok else "FAILED", "StartTime": t0, "StopTime": t1}
    if not ok:
        step["ErrorMessage"] = msg
    ex["RemediationExecutionStatus"].update({"State": "SUCCEEDED" if ok else "FAILED", "LastUpdatedTime": t1, "StepDetails": [step]})
    g["rem_exec"].append(ex)
    del g["rem_exec"][:-200]
    store.persist()
    return ok, msg


def _auto_remediate(store, rule, rtype, rid, ctx):
    g = _g(store)
    rem = g["remediations"].get(rule)
    if not rem or not rem.get("Automatic") or (rem.get("ResourceType") and rem["ResourceType"] != rtype):
        return
    if any(e["ResourceType"] == rtype and e["ResourceId"] == rid and e["ConfigRuleName"] == rule and _live_exception(e) for e in g["rem_exceptions"].values()):
        return
    key = f"{rule}|{rid}"
    n = g["rem_attempts"].get(key, 0)
    if n >= int(rem.get("MaximumAutomaticAttempts", 5) or 5):
        return
    g["rem_attempts"][key] = n + 1
    _remediate(store, rule, rtype, rid, ctx, automatic=True)


def _live_exception(e):
    exp = e.get("ExpirationTime")
    return not exp or float(exp) > time.time()


def _need_rule(g, name):
    cc = _cc()
    if name not in g["rules"]:
        raise cc._E("NoSuchConfigRuleException", f"The ConfigRule '{name}' provided in the request is invalid. Please check the configRule name")
    return g["rules"][name]


def _put_remediations(store, p):
    cc = _cc()
    g = _g(store)
    batch = p.get("RemediationConfigurations")
    if not batch or len(batch) > 25:
        raise cc._E("ValidationException", "RemediationConfigurations must contain between 1 and 25 entries.")
    failed = []
    for rc in batch:
        try:
            name = rc.get("ConfigRuleName")
            _need_rule(g, name)
            if rc.get("TargetType") != "SSM_DOCUMENT":
                raise cc._E("InvalidParameterValueException", "TargetType must be SSM_DOCUMENT.")
            if not rc.get("TargetId"):
                raise cc._E("InvalidParameterValueException", "TargetId (the SSM document name) is required.")
            for k, v in (rc.get("Parameters") or {}).items():
                if not isinstance(v, dict) or not (("ResourceValue" in v) ^ ("StaticValue" in v)):
                    raise cc._E("InvalidParameterValueException", f"Parameter '{k}' needs exactly one of ResourceValue or StaticValue.")
            if rc.get("Automatic") and not (rc.get("MaximumAutomaticAttempts") and rc.get("RetryAttemptSeconds")):
                raise cc._E("InvalidParameterValueException", "Automatic remediation requires MaximumAutomaticAttempts and RetryAttemptSeconds.")
            if rc.get("MaximumAutomaticAttempts") is not None and not 1 <= int(rc["MaximumAutomaticAttempts"]) <= 25:
                raise cc._E("InvalidParameterValueException", "MaximumAutomaticAttempts must be between 1 and 25.")
            rc = dict(rc)
            rc["Arn"] = f"arn:aws:config:{REGION}:{ACCOUNT}:remediation-configuration/{name}/{uuid.uuid4().hex[:8]}"
            rc["CreatedByService"] = rc.get("CreatedByService") or ""
            g["remediations"][name] = {k: v for k, v in rc.items() if v not in (None, "")}
        except cc._E as e:
            failed.append({"FailureMessage": e.msg, "FailedItems": [rc]})
    store.persist()
    return {"FailedBatches": failed}


def _start_remediation(store, inv, p, ctx):
    cc = _cc()
    g = _g(store)
    name = p.get("ConfigRuleName")
    rule = _need_rule(g, name)
    rem = g["remediations"].get(name)
    if not rem:
        raise cc._E("NoSuchRemediationConfigurationException", f"No remediation configuration for rule {name}.")
    keys = p.get("ResourceKeys") or []
    if not keys or len(keys) > 100:
        raise cc._E("ValidationException", "ResourceKeys must contain between 1 and 100 entries.")
    noncompliant = {(e["EvaluationResultIdentifier"]["EvaluationResultQualifier"]["ResourceType"], e["EvaluationResultIdentifier"]["EvaluationResultQualifier"]["ResourceId"])
                    for e in cc._results(rule, inv) if e["ComplianceType"] == N}
    failed, errs = [], []
    for k in keys:
        rt, rid = k.get("resourceType"), k.get("resourceId")
        if (rt, rid) not in noncompliant:
            failed.append(k)
            errs.append(f"{rt} {rid} is not NON_COMPLIANT for rule {name}.")
            continue
        if any(e["ConfigRuleName"] == name and e["ResourceId"] == rid and _live_exception(e) for e in g["rem_exceptions"].values()):
            failed.append(k)
            errs.append(f"{rid} has a remediation exception.")
            continue
        _remediate(store, name, rt, rid, ctx)
    out = {"FailureMessage": " ".join(errs), "FailedItems": failed}
    return out if failed else {"FailureMessage": "", "FailedItems": []}


def _exc_key(name, k):
    return f"{name}|{k.get('ResourceType')}|{k.get('ResourceId')}"


def _remediation_ops(op, store, inv_fn, p, ctx):
    cc = _cc()
    g = _g(store)
    if op == "PutRemediationConfigurations":
        return _put_remediations(store, p)
    if op == "DescribeRemediationConfigurations":
        names = p.get("ConfigRuleNames") or []
        if not names:
            raise cc._E("ValidationException", "ConfigRuleNames is required.")
        return {"RemediationConfigurations": [g["remediations"][n] for n in names if n in g["remediations"]]}
    if op == "DeleteRemediationConfiguration":
        n = p.get("ConfigRuleName")
        if n not in g["remediations"]:
            raise cc._E("NoSuchRemediationConfigurationException", f"No remediation configuration for rule {n}.")
        del g["remediations"][n]
        store.persist()
        return {}
    if op == "StartRemediationExecution":
        return _start_remediation(store, inv_fn(), p, ctx)
    if op == "DescribeRemediationExecutionStatus":
        n = p.get("ConfigRuleName")
        _need_rule(g, n)
        keys = {(k.get("resourceType"), k.get("resourceId")) for k in p.get("ResourceKeys") or []}
        rows = [e["RemediationExecutionStatus"] for e in g["rem_exec"] if e["_rule"] == n and
                (not keys or (e["RemediationExecutionStatus"]["ResourceKey"]["resourceType"], e["RemediationExecutionStatus"]["ResourceKey"]["resourceId"]) in keys)]
        rows.sort(key=lambda r: r["InvocationTime"], reverse=True)
        chunk, nxt = cc._page(rows, p, 100)
        return cc._with_next({"RemediationExecutionStatuses": chunk}, nxt)
    if op == "PutRemediationExceptions":
        n = p.get("ConfigRuleName")
        _need_rule(g, n)
        if n not in g["remediations"]:
            raise cc._E("NoSuchRemediationConfigurationException", f"No remediation configuration for rule {n}.")
        keys = p.get("ResourceKeys") or []
        if not keys or len(keys) > 25:
            raise cc._E("ValidationException", "ResourceKeys must contain between 1 and 25 entries.")
        for k in keys:
            e = {"ConfigRuleName": n, "ResourceType": k.get("ResourceType"), "ResourceId": k.get("ResourceId")}
            if p.get("Message"):
                e["Message"] = p["Message"]
            if p.get("ExpirationTime") is not None:
                e["ExpirationTime"] = p["ExpirationTime"]
            g["rem_exceptions"][_exc_key(n, k)] = e
        store.persist()
        return {"FailedBatches": []}
    if op == "DescribeRemediationExceptions":
        n = p.get("ConfigRuleName")
        _need_rule(g, n)
        want = {_exc_key(n, k) for k in p.get("ResourceKeys") or []}
        rows = [e for k, e in sorted(g["rem_exceptions"].items()) if e["ConfigRuleName"] == n and (not want or k in want)]
        chunk, nxt = cc._page(rows, p, 25)
        return cc._with_next({"RemediationExceptions": chunk}, nxt)
    if op == "DeleteRemediationExceptions":
        n = p.get("ConfigRuleName")
        _need_rule(g, n)
        failed = []
        for k in p.get("ResourceKeys") or []:
            if g["rem_exceptions"].pop(_exc_key(n, k), None) is None:
                failed.append(k)
        store.persist()
        return {"FailedBatches": [{"FailureMessage": "No exception for the resource.", "FailedItems": failed}]} if failed else {"FailedBatches": []}
    return None


# ───────────────────────────── SQL subset (SelectResourceConfig) ─────────────────────────────
class _Sql(Exception):
    pass


_TOK = re.compile(r"\s*(?:(?P<str>'(?:[^']|'')*')|(?P<num>-?\d+(?:\.\d+)?)|(?P<op><>|!=|<=|>=|=|<|>)|(?P<punct>[(),*])|(?P<id>[A-Za-z_][\w.\-]*))")


def _tokens(sql):
    out, pos = [], 0
    sql = sql.strip().rstrip(";")
    while pos < len(sql):
        m = _TOK.match(sql, pos)
        if not m or m.end() == pos:
            raise _Sql(f"Unexpected character near '{sql[pos:pos + 10]}'.")
        pos = m.end()
        kind = m.lastgroup
        val = m.group(kind)
        if kind == "str":
            out.append(("str", val[1:-1].replace("''", "'")))
        elif kind == "num":
            out.append(("num", float(val) if "." in val else int(val)))
        elif kind == "id":
            out.append(("kw" if val.upper() in _KW else "id", val.upper() if val.upper() in _KW else val))
        else:
            out.append((kind, val))
    return out


_KW = {"SELECT", "WHERE", "GROUP", "BY", "ORDER", "LIMIT", "AND", "OR", "NOT", "IN", "LIKE", "BETWEEN", "IS", "NULL", "AS", "ASC", "DESC", "COUNT", "SUM", "AVG", "MIN", "MAX", "TRUE", "FALSE", "FROM"}


class _Parser:
    def __init__(self, sql):
        self.t, self.i = _tokens(sql), 0

    def peek(self, k=0):
        return self.t[self.i + k] if self.i + k < len(self.t) else (None, None)

    def eat(self, kind=None, val=None):
        tk = self.peek()
        if tk[0] is None or (kind and tk[0] != kind) or (val is not None and tk[1] != val):
            raise _Sql(f"Expected {val or kind} but found {tk[1] if tk[0] else 'end of query'}.")
        self.i += 1
        return tk

    def accept(self, kind, val=None):
        tk = self.peek()
        if tk[0] == kind and (val is None or tk[1] == val):
            self.i += 1
            return True
        return False

    def query(self):
        self.eat("kw", "SELECT")
        sel = []
        while True:
            sel.append(self.item())
            if not self.accept("punct", ","):
                break
        if self.accept("kw", "FROM"):
            self.eat("id")                                  # `FROM resources` tolerated, real API takes no FROM
        where = self.cond() if self.accept("kw", "WHERE") else None
        group = []
        if self.accept("kw", "GROUP"):
            self.eat("kw", "BY")
            while True:
                group.append(self.eat("id")[1])
                if not self.accept("punct", ","):
                    break
        order = []
        if self.accept("kw", "ORDER"):
            self.eat("kw", "BY")
            while True:
                f = self.eat("id")[1]
                desc = self.accept("kw", "DESC")
                self.accept("kw", "ASC")
                order.append((f, desc))
                if not self.accept("punct", ","):
                    break
        limit = None
        if self.accept("kw", "LIMIT"):
            limit = int(self.eat("num")[1])
        if self.peek()[0] is not None:
            raise _Sql(f"Unexpected token {self.peek()[1]}.")
        return {"select": sel, "where": where, "group": group, "order": order, "limit": limit}

    def item(self):
        tk = self.peek()
        if tk == ("punct", "*"):
            self.i += 1
            return {"star": True}
        if tk[0] == "kw" and tk[1] in ("COUNT", "SUM", "AVG", "MIN", "MAX"):
            self.i += 1
            self.eat("punct", "(")
            arg = "*" if self.accept("punct", "*") else self.eat("id")[1]
            self.eat("punct", ")")
            name = f"{tk[1]}({arg})"
            alias = self.eat("id")[1] if self.accept("kw", "AS") else name
            return {"agg": tk[1], "arg": arg, "name": alias}
        f = self.eat("id")[1]
        alias = self.eat("id")[1] if self.accept("kw", "AS") else f
        return {"field": f, "name": alias}

    def cond(self):
        node = self.and_()
        while self.accept("kw", "OR"):
            node = ("or", node, self.and_())
        return node

    def and_(self):
        node = self.not_()
        while self.accept("kw", "AND"):
            node = ("and", node, self.not_())
        return node

    def not_(self):
        if self.accept("kw", "NOT"):
            return ("not", self.not_())
        return self.pred()

    def lit(self):
        tk = self.peek()
        if tk[0] in ("str", "num"):
            self.i += 1
            return tk[1]
        if tk == ("kw", "TRUE") or tk == ("kw", "FALSE"):
            self.i += 1
            return tk[1] == "TRUE"
        raise _Sql(f"Expected a literal but found {tk[1] if tk[0] else 'end of query'}.")

    def pred(self):
        if self.accept("punct", "("):
            n = self.cond()
            self.eat("punct", ")")
            return n
        f = self.eat("id")[1]
        if self.accept("kw", "IS"):
            neg = self.accept("kw", "NOT")
            self.eat("kw", "NULL")
            return ("null", f, neg)
        neg = self.accept("kw", "NOT")
        if self.accept("kw", "IN"):
            self.eat("punct", "(")
            vals = [self.lit()]
            while self.accept("punct", ","):
                vals.append(self.lit())
            self.eat("punct", ")")
            return ("in", f, vals, neg)
        if self.accept("kw", "LIKE"):
            return ("like", f, str(self.lit()), neg)
        if self.accept("kw", "BETWEEN"):
            a = self.lit()
            self.eat("kw", "AND")
            return ("between", f, a, self.lit(), neg)
        if neg:
            raise _Sql("Expected IN, LIKE or BETWEEN after NOT.")
        op = self.eat("op")[1]
        return ("cmp", f, op, self.lit())


def _flatten(res) -> dict:
    return {"resourceId": res["id"], "resourceName": res["name"], "resourceType": res["type"], "accountId": ACCOUNT, "awsRegion": REGION,
            "arn": res["arn"], "availabilityZone": res["az"], "configuration": res["configuration"],
            "tags": {"tag": [f"{k}={v}" for k, v in sorted(res["tags"].items())]},
            "relationships": {"resourceId": [r["resourceId"] for r in res["relationships"]], "resourceType": [r["resourceType"] for r in res["relationships"]]},
            "configurationItemStatus": "OK"}


def _get(doc, path):
    cur = [doc]
    for part in path.split("."):
        nxt = []
        for c in cur:
            if isinstance(c, dict) and part in c:
                nxt.append(c[part])
            elif isinstance(c, list):
                nxt.extend(x[part] for x in c if isinstance(x, dict) and part in x)
        cur = nxt
        if not cur:
            return []
    out = []
    for c in cur:
        out.extend(c if isinstance(c, list) else [c])
    return out


def _cmp(a, op, b):
    if isinstance(b, bool):
        a = a if isinstance(a, bool) else str(a).lower() == "true"
    elif isinstance(b, (int, float)) and not isinstance(a, (int, float)):
        try:
            a = float(a)
        except Exception:
            return False
    elif isinstance(b, str) and not isinstance(a, str):
        a = json.dumps(a) if isinstance(a, (dict, list)) else str(a)
    try:
        return {"=": a == b, "!=": a != b, "<>": a != b, "<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]
    except TypeError:
        return False


def _like(a, pat):
    return re.fullmatch(".*".join(re.escape(x) for x in str(pat).replace("%", "\0").split("\0")) if "%" in str(pat) else re.escape(str(pat)), str(a), re.S) is not None


def _eval(node, doc):
    k = node[0]
    if k == "and":
        return _eval(node[1], doc) and _eval(node[2], doc)
    if k == "or":
        return _eval(node[1], doc) or _eval(node[2], doc)
    if k == "not":
        return not _eval(node[1], doc)
    vals = _get(doc, node[1])
    if k == "null":
        return (not vals) != node[2]
    if k == "cmp":
        return any(_cmp(v, node[2], node[3]) for v in vals)
    if k == "in":
        hit = any(any(_cmp(v, "=", x) for x in node[2]) for v in vals)
        return hit != node[3]
    if k == "like":
        return any(_like(v, node[2]) for v in vals) != node[3]
    if k == "between":
        return any(_cmp(v, ">=", node[2]) and _cmp(v, "<=", node[3]) for v in vals) != node[4]
    raise _Sql("Bad expression.")


def _nest(d, path, val):
    parts = path.split(".")
    for p in parts[:-1]:
        d = d.setdefault(p, {})
    d[parts[-1]] = val


def run_select(sql, docs, limit_cap=100):
    """-> (rows as dicts, field names). Raises _Sql."""
    q = _Parser(sql).query()
    rows = [d for d in docs if q["where"] is None or _eval(q["where"], d)]
    sel = q["select"]
    aggs = [s for s in sel if s.get("agg")]
    if sel and sel[0].get("star"):
        names = ["resourceId", "resourceName", "resourceType", "accountId", "awsRegion", "arn"]
        sel = [{"field": n, "name": n} for n in names]
    if aggs or q["group"]:
        for s in sel:
            if s.get("field") and s["field"] not in q["group"]:
                raise _Sql(f"Field {s['field']} must appear in GROUP BY or inside an aggregate function.")
        groups: dict = {}
        for d in rows:
            gk = tuple(json.dumps(_get(d, f), default=str) for f in q["group"])
            groups.setdefault(gk, []).append(d)
        if not q["group"] and not groups:
            groups[()] = []
        out = []
        for gk, members in groups.items():
            r: dict = {}
            for s in sel:
                if s.get("field"):
                    v = _get(members[0], s["field"])
                    _nest(r, s["name"], v[0] if len(v) == 1 else (v or None))
                else:
                    vals = [x for m in members for x in ([1] if s["arg"] == "*" else _get(m, s["arg"]))]
                    nums = [float(x) for x in vals if isinstance(x, (int, float)) and not isinstance(x, bool)]
                    if s["agg"] == "COUNT":
                        v = len(vals)
                    elif not nums:
                        v = None
                    else:
                        v = {"SUM": sum(nums), "AVG": sum(nums) / len(nums), "MIN": min(nums), "MAX": max(nums)}[s["agg"]]
                        v = int(v) if isinstance(v, float) and v == int(v) and s["agg"] != "AVG" else v
                    r[s["name"]] = v
            out.append(r)
    else:
        out = []
        for d in rows:
            r = {}
            for s in sel:
                v = _get(d, s["field"])
                if v:
                    _nest(r, s["name"], v[0] if len(v) == 1 else v)
            out.append(r)
    for f, desc in reversed(q["order"]):
        out.sort(key=lambda r: (lambda v: (v is None, str(v) if not isinstance(v, (int, float)) else v))(_dig(r, f)), reverse=desc)
    if q["limit"] is not None:
        out = out[:q["limit"]]
    return out, [s["name"] for s in sel]


def _dig(r, path):
    cur = r
    for p in path.split("."):
        if not isinstance(cur, dict) or p not in cur:
            return None
        cur = cur[p]
    return cur


def _select(p, docs):
    cc = _cc()
    sql = p.get("Expression")
    if not sql:
        raise cc._E("ValidationException", "Expression is required.")
    try:
        rows, names = run_select(sql, docs)
    except _Sql as e:
        raise cc._E("InvalidExpressionException", f"The syntax of the query is incorrect: {e}")
    lim = int(p.get("Limit") or 100)
    if not 1 <= lim <= 100:
        raise cc._E("InvalidLimitException", "Limit must be between 1 and 100.")
    chunk, nxt = cc._page([json.dumps(r, default=str, sort_keys=False) for r in rows], p, lim)
    out = {"Results": chunk, "QueryInfo": {"SelectFields": [{"Name": n} for n in names]}}
    return cc._with_next(out, nxt)


# ───────────────────────────── aggregators ─────────────────────────────
def _org(ctx):
    try:
        return ctx["org"]() if ctx and ctx.get("org") else None
    except Exception:
        return None


def _agg(g, name):
    cc = _cc()
    a = g["aggregators"].get(name)
    if not a:
        raise cc._E("NoSuchConfigurationAggregatorException", f"The configuration aggregator '{name}' does not exist. Check the configuration aggregator name and try again.")
    return a


def _agg_sources(a, ctx):
    """[(account_id, region)] the aggregator covers. Only ACCOUNT holds data."""
    regions_all = [REGION]
    out = []
    for s in a.get("AccountAggregationSources") or []:
        regs = regions_all if s.get("AllAwsRegions") else (s.get("AwsRegions") or [])
        for acct in s.get("AccountIds") or []:
            out += [(acct, r) for r in regs]
    o = a.get("OrganizationAggregationSource")
    if o:
        regs = regions_all if o.get("AllAwsRegions") else (o.get("AwsRegions") or [])
        org = _org(ctx) or {}
        for acct, rec in (org.get("accounts") or {}).items():
            if rec.get("status", "ACTIVE") == "ACTIVE":
                out += [(acct, r) for r in regs]
    return sorted(set(out))


def _agg_has_data(a, ctx):
    return [(acct, reg) for acct, reg in _agg_sources(a, ctx) if acct == ACCOUNT and reg == REGION]


def _put_aggregator(store, p, ctx):
    cc = _cc()
    g = _g(store)
    name = p.get("ConfigurationAggregatorName")
    if not name or not re.fullmatch(r"[\w\-]{1,256}", name):
        raise cc._E("ValidationException", "ConfigurationAggregatorName must be 1-256 characters of letters, digits, '_' and '-'.")
    acc, org = p.get("AccountAggregationSources"), p.get("OrganizationAggregationSource")
    if bool(acc) == bool(org):
        raise cc._E("InvalidParameterValueException", "Provide exactly one of AccountAggregationSources and OrganizationAggregationSource.")
    if acc:
        if len(acc) > 1:
            raise cc._E("InvalidParameterValueException", "AccountAggregationSources can contain only one entry.")
        for s in acc:
            ids = s.get("AccountIds") or []
            if not ids or len(ids) > 10000 or any(not re.fullmatch(r"\d{12}", str(i)) for i in ids):
                raise cc._E("InvalidParameterValueException", "AccountIds must be 1-10000 twelve-digit account IDs.")
            if bool(s.get("AllAwsRegions")) == bool(s.get("AwsRegions")):
                raise cc._E("InvalidParameterValueException", "Provide exactly one of AllAwsRegions and AwsRegions.")
    else:
        if not org.get("RoleArn") or not re.match(r"^arn:aws[a-z-]*:iam::\d{12}:role/.+", str(org["RoleArn"])):
            raise cc._E("InvalidRoleException", "OrganizationAggregationSource.RoleArn must be an IAM role ARN.")
        o = _org(ctx)
        if o is None:
            raise cc._E("NoAvailableOrganizationException", "Organization is not available. Create an organization first.")
        if o.get("feature_set") != "ALL":
            raise cc._E("OrganizationAllFeaturesNotEnabledException", "Organization does not have all features enabled.")
        if bool(org.get("AllAwsRegions")) == bool(org.get("AwsRegions")):
            raise cc._E("InvalidParameterValueException", "Provide exactly one of AllAwsRegions and AwsRegions.")
    old = g["aggregators"].get(name)
    if not old and len(g["aggregators"]) >= MAX_AGGREGATORS:
        raise cc._E("LimitExceededException", "Maximum number of configuration aggregators reached.")
    now = time.time()
    rec = {"ConfigurationAggregatorName": name, "ConfigurationAggregatorArn": f"arn:aws:config:{REGION}:{ACCOUNT}:config-aggregator/config-aggregator-{uuid.uuid4().hex[:8]}" if not old else old["ConfigurationAggregatorArn"],
           "CreationTime": old["CreationTime"] if old else now, "LastUpdatedTime": now}
    if acc:
        rec["AccountAggregationSources"] = acc
    else:
        rec["OrganizationAggregationSource"] = org
    g["aggregators"][name] = rec
    if p.get("Tags"):
        g["tags"][rec["ConfigurationAggregatorArn"]] = {t["Key"]: t.get("Value", "") for t in p["Tags"]}
    store.persist()
    return {"ConfigurationAggregator": rec}


def _aggregator_ops(op, store, inv_fn, p, ctx):
    cc = _cc()
    g = _g(store)
    if op == "PutConfigurationAggregator":
        return _put_aggregator(store, p, ctx)
    if op == "DescribeConfigurationAggregators":
        names = p.get("ConfigurationAggregatorNames") or sorted(g["aggregators"])
        rows = [_agg(g, n) for n in names]
        chunk, nxt = cc._page(rows, p, 10)
        return cc._with_next({"ConfigurationAggregators": chunk}, nxt)
    if op == "DeleteConfigurationAggregator":
        n = p.get("ConfigurationAggregatorName")
        a = _agg(g, n)
        g["tags"].pop(a["ConfigurationAggregatorArn"], None)
        del g["aggregators"][n]
        store.persist()
        return {}
    if op == "DescribeConfigurationAggregatorSourcesStatus":
        a = _agg(g, p.get("ConfigurationAggregatorName"))
        want = p.get("UpdateStatus")
        rows = []
        for acct, reg in _agg_sources(a, ctx):
            has = acct == ACCOUNT
            st = {"SourceId": acct, "SourceType": "ORGANIZATION" if a.get("OrganizationAggregationSource") else "ACCOUNT", "AwsRegion": reg,
                  "LastUpdateStatus": "SUCCEEDED" if has else "FAILED", "LastUpdateTime": a["LastUpdatedTime"]}
            if not has:
                st.update({"LastErrorCode": "Vyomi.NoData", "LastErrorMessage": "This account is not the simulated account; Vyomi holds resources for one account only."})
            if not want or st["LastUpdateStatus"] in want:
                rows.append(st)
        chunk, nxt = cc._page(rows, p, 100)
        return cc._with_next({"AggregatedSourceStatusList": chunk}, nxt)
    if op == "PutAggregationAuthorization":
        acct, reg = p.get("AuthorizedAccountId"), p.get("AuthorizedAwsRegion")
        if not re.fullmatch(r"\d{12}", str(acct or "")) or not reg:
            raise cc._E("ValidationException", "AuthorizedAccountId (12 digits) and AuthorizedAwsRegion are required.")
        key = f"{acct}|{reg}"
        old = g["authorizations"].get(key)
        g["authorizations"][key] = {"AggregationAuthorizationArn": f"arn:aws:config:{REGION}:{ACCOUNT}:aggregation-authorization/{acct}/{reg}",
                                    "AuthorizedAccountId": acct, "AuthorizedAwsRegion": reg, "CreationTime": old["CreationTime"] if old else time.time()}
        if p.get("Tags"):
            g["tags"][g["authorizations"][key]["AggregationAuthorizationArn"]] = {t["Key"]: t.get("Value", "") for t in p["Tags"]}
        store.persist()
        return {"AggregationAuthorization": g["authorizations"][key]}
    if op == "DescribeAggregationAuthorizations":
        rows = [g["authorizations"][k] for k in sorted(g["authorizations"])]
        chunk, nxt = cc._page(rows, p, 100)
        return cc._with_next({"AggregationAuthorizations": chunk}, nxt)
    if op == "DeleteAggregationAuthorization":
        key = f"{p.get('AuthorizedAccountId')}|{p.get('AuthorizedAwsRegion')}"
        g["authorizations"].pop(key, None)
        store.persist()
        return {}
    if op == "DescribePendingAggregationRequests":
        return {"PendingAggregationRequests": []}
    if op == "DeletePendingAggregationRequest":
        return {}
    # data operations over the aggregator
    a = _agg(g, p.get("ConfigurationAggregatorName"))
    live = bool(_agg_has_data(a, ctx))
    filt = p.get("Filters") or {}

    def acct_ok(acct, reg):
        return (not filt.get("AccountId") or filt["AccountId"] == acct) and (not filt.get("AwsRegion") and not filt.get("Region") or (filt.get("AwsRegion") or filt.get("Region")) == reg)
    if op == "DescribeAggregateComplianceByConfigRules":
        rows = []
        if live and acct_ok(ACCOUNT, REGION):
            inv = inv_fn()
            for n in sorted(g["rules"]):
                r = g["rules"][n]
                if filt.get("ConfigRuleName") and filt["ConfigRuleName"] != n:
                    continue
                ct = cc._rule_compliance(r, inv)
                if filt.get("ComplianceType") and filt["ComplianceType"] != ct:
                    continue
                nc = sum(1 for e in cc._results(r, inv) if e["ComplianceType"] == N)
                comp = {"ComplianceType": ct, "ComplianceContributorCount": cc._capped(nc)} if ct == N else {"ComplianceType": ct}
                rows.append({"ConfigRuleName": n, "Compliance": comp, "AccountId": ACCOUNT, "AwsRegion": REGION})
        chunk, nxt = cc._page(rows, p, 100)
        return cc._with_next({"AggregateComplianceByConfigRules": chunk}, nxt)
    if op == "GetAggregateComplianceDetailsByConfigRule":
        n, acct, reg = p.get("ConfigRuleName"), p.get("AccountId"), p.get("AwsRegion")
        if not (n and acct and reg):
            raise cc._E("ValidationException", "ConfigRuleName, AccountId and AwsRegion are required.")
        rows = []
        if live and (acct, reg) == (ACCOUNT, REGION) and n in g["rules"]:
            for e in cc._results(g["rules"][n], inv_fn()):
                if p.get("ComplianceType") and e["ComplianceType"] != p["ComplianceType"]:
                    continue
                rows.append({"EvaluationResultIdentifier": e["EvaluationResultIdentifier"], "ComplianceType": e["ComplianceType"], "ResultRecordedTime": e["ResultRecordedTime"],
                             "ConfigRuleInvokedTime": e["ConfigRuleInvokedTime"], "AccountId": acct, "AwsRegion": reg, **({"Annotation": e["Annotation"]} if e.get("Annotation") else {})})
        chunk, nxt = cc._page(rows, p, 100)
        return cc._with_next({"AggregateEvaluationResults": chunk}, nxt)
    if op == "GetAggregateConfigRuleComplianceSummary":
        key = p.get("GroupByKey")
        if key and key not in ("ACCOUNT_ID", "AWS_REGION"):
            raise cc._E("ValidationException", "GroupByKey must be ACCOUNT_ID or AWS_REGION.")
        c = n_ = 0
        if live and acct_ok(ACCOUNT, REGION):
            inv = inv_fn()
            for r in g["rules"].values():
                ct = cc._rule_compliance(r, inv)
                c += ct == C
                n_ += ct == N
        summ = {"CompliantResourceCount": cc._capped(c), "NonCompliantResourceCount": cc._capped(n_), "ComplianceSummaryTimestamp": time.time()}
        out = {}
        if key:
            out["GroupByKey"] = key
            out["AggregateComplianceCounts"] = [{"GroupName": ACCOUNT if key == "ACCOUNT_ID" else REGION, "ComplianceSummary": summ}] if live else []
        else:
            out["AggregateComplianceCounts"] = [{"GroupName": ACCOUNT, "ComplianceSummary": summ}] if live else []
        return out
    if op in ("DescribeAggregateComplianceByConformancePacks", "GetAggregateConformancePackComplianceSummary"):
        rows = []
        if live:
            inv = inv_fn()
            for n in sorted(g["packs"]):
                cts = {cc._rule_compliance(r, inv) for r in cc._pack_rules(g, n)}
                st = N if N in cts else (C if C in cts else I)
                rows.append({"ConformancePackName": n, "Compliance": {"ComplianceType": st, "CompliantRuleCount": sum(1 for r in cc._pack_rules(g, n) if cc._rule_compliance(r, inv) == C),
                                                                      "NonCompliantRuleCount": sum(1 for r in cc._pack_rules(g, n) if cc._rule_compliance(r, inv) == N), "TotalRuleCount": len(cc._pack_rules(g, n))},
                             "AccountId": ACCOUNT, "AwsRegion": REGION})
        if op == "DescribeAggregateComplianceByConformancePacks":
            chunk, nxt = cc._page(rows, p, 100)
            return cc._with_next({"AggregateComplianceByConformancePacks": chunk}, nxt)
        cs = {"CompliantConformancePackCount": sum(1 for r in rows if r["Compliance"]["ComplianceType"] == C),
              "NonCompliantConformancePackCount": sum(1 for r in rows if r["Compliance"]["ComplianceType"] == N)}
        return {"AggregateConformancePackComplianceSummaries": [{"ComplianceSummary": cs, "GroupName": ACCOUNT}] if live else []}
    # resource-based aggregate ops
    res = resources(inv_fn()) if live else []
    if op == "GetAggregateDiscoveredResourceCounts":
        key = p.get("GroupByKey")
        if key and key not in ("RESOURCE_TYPE", "ACCOUNT_ID", "AWS_REGION"):
            raise cc._E("ValidationException", "GroupByKey must be RESOURCE_TYPE, ACCOUNT_ID or AWS_REGION.")
        if filt.get("ResourceType"):
            res = [r for r in res if r["type"] == filt["ResourceType"]]
        if not acct_ok(ACCOUNT, REGION):
            res = []
        out = {"TotalDiscoveredResources": len(res)}
        if key:
            gk = {"RESOURCE_TYPE": lambda r: r["type"], "ACCOUNT_ID": lambda r: ACCOUNT, "AWS_REGION": lambda r: REGION}[key]
            counts: dict = {}
            for r in res:
                counts[gk(r)] = counts.get(gk(r), 0) + 1
            out["GroupByKey"] = key
            out["GroupedResourceCounts"] = [{"GroupName": k, "ResourceCount": v} for k, v in sorted(counts.items())]
        return out
    if op == "ListAggregateDiscoveredResources":
        rt = p.get("ResourceType")
        if not rt:
            raise cc._E("ValidationException", "ResourceType is required.")
        rows = [{"SourceAccountId": ACCOUNT, "SourceRegion": REGION, "ResourceId": r["id"], "ResourceType": r["type"], "ResourceName": r["name"]}
                for r in res if r["type"] == rt and acct_ok(ACCOUNT, REGION) and (not filt.get("ResourceId") or filt["ResourceId"] == r["id"])]
        chunk, nxt = cc._page(rows, p, 100)
        return cc._with_next({"ResourceIdentifiers": chunk}, nxt)
    if op in ("GetAggregateResourceConfig", "BatchGetAggregateResourceConfig"):
        ids = [p.get("ResourceIdentifier")] if op == "GetAggregateResourceConfig" else (p.get("ResourceIdentifiers") or [])
        if not ids or any(not i for i in ids):
            raise cc._E("ValidationException", "ResourceIdentifier is required.")
        by = {(r["type"], r["id"]): r for r in res}
        found, missing = [], []
        for i in ids:
            r = by.get((i.get("ResourceType"), i.get("ResourceId")))
            if r and i.get("SourceAccountId") == ACCOUNT and i.get("SourceRegion") == REGION:
                found.append(_base_item(r))
            else:
                missing.append(i)
        if op == "GetAggregateResourceConfig":
            if not found:
                raise cc._E("ResourceNotDiscoveredException", "Resource not discovered by the aggregator.")
            return {"ConfigurationItem": found[0] | {"sourceAccountId": ACCOUNT, "awsRegion": REGION}}
        return {"BaseConfigurationItems": found, "UnprocessedResourceIdentifiers": missing}
    if op == "SelectAggregateResourceConfig":
        docs = [_flatten(r) for r in res]
        return _select(p, docs)
    return None


def _base_item(res) -> dict:
    now = time.time()
    return {"version": "1.3", "accountId": ACCOUNT, "configurationItemCaptureTime": now, "configurationItemStatus": "OK",
            "configurationStateId": str(int(now * 1000)), "arn": res["arn"], "resourceType": res["type"], "resourceId": res["id"], "resourceName": res["name"],
            "awsRegion": REGION, "availabilityZone": res["az"], "configuration": json.dumps(res["configuration"], sort_keys=True, default=str), "supplementaryConfiguration": {}}


# ───────────────────────────── organization config rules / conformance packs ─────────────────────────────
def _need_org(ctx):
    cc = _cc()
    o = _org(ctx)
    if o is None:
        raise cc._E("NoOrganizationException", "No organization exists. Create an organization before deploying organization Config rules.")
    if o.get("master_account_id") != ACCOUNT:
        raise cc._E("OrganizationAccessDeniedException", "This account is not the organization's management account or a delegated administrator.")
    if o.get("feature_set") != "ALL":
        raise cc._E("OrganizationAllFeaturesNotEnabledException", "Organization does not have all features enabled.")
    if ORG_ACCESS not in (o.get("service_access") or {}):
        raise cc._E("OrganizationAccessDeniedException", f"AWS Config is not a trusted service of the organization. Enable service access for {ORG_ACCESS}.")
    return o


def _member_accounts(o, excluded):
    return [a for a, rec in sorted((o.get("accounts") or {}).items()) if rec.get("status", "ACTIVE") == "ACTIVE" and a not in (excluded or [])]


def _org_item_status(g, kind, name, ctx, excluded):
    o = _org(ctx) or {}
    return [{"AccountId": a, "ConfigRuleName" if kind == "rule" else "ConformancePackName": name, "MemberAccountRuleStatus" if kind == "rule" else "Status": "CREATE_SUCCESSFUL",
             "LastUpdateTime": time.time()} for a in _member_accounts(o, excluded)]


def _org_rule_cfg(p):
    cc = _cc()
    for k in ("OrganizationManagedRuleMetadata", "OrganizationCustomRuleMetadata", "OrganizationCustomPolicyRuleMetadata"):
        if p.get(k):
            md = p[k]
            break
    else:
        raise cc._E("ValidationException", "One of OrganizationManagedRuleMetadata, OrganizationCustomRuleMetadata or OrganizationCustomPolicyRuleMetadata is required.")
    name = p["OrganizationConfigRuleName"]
    cfg = {"ConfigRuleName": name}
    if md.get("Description"):
        cfg["Description"] = md["Description"]
    if md.get("InputParameters"):
        cfg["InputParameters"] = md["InputParameters"]
    scope = {}
    if md.get("ResourceTypesScope"):
        scope["ComplianceResourceTypes"] = md["ResourceTypesScope"]
    if md.get("ResourceIdScope"):
        scope["ComplianceResourceId"] = md["ResourceIdScope"]
    if md.get("TagKeyScope"):
        scope["TagKey"] = md["TagKeyScope"]
    if md.get("TagValueScope"):
        scope["TagValue"] = md["TagValueScope"]
    if scope:
        cfg["Scope"] = scope
    if md.get("MaximumExecutionFrequency"):
        cfg["MaximumExecutionFrequency"] = md["MaximumExecutionFrequency"]
    if p.get("OrganizationManagedRuleMetadata"):
        cfg["Source"] = {"Owner": "AWS", "SourceIdentifier": md.get("RuleIdentifier")}
    elif p.get("OrganizationCustomRuleMetadata"):
        cfg["Source"] = {"Owner": "CUSTOM_LAMBDA", "SourceIdentifier": md.get("LambdaFunctionArn"),
                         "SourceDetails": [{"EventSource": "aws.config", "MessageType": t} for t in md.get("OrganizationConfigRuleTriggerTypes") or ["ConfigurationItemChangeNotification"]]}
    else:
        cfg["Source"] = {"Owner": "CUSTOM_POLICY", "CustomPolicyDetails": {"PolicyRuntime": md.get("PolicyRuntime"), "PolicyText": md.get("PolicyText")}}
    return cfg


def _org_ops(op, store, inv_fn, p, ctx):
    cc = _cc()
    g = _g(store)
    if op == "PutOrganizationConfigRule":
        name = p.get("OrganizationConfigRuleName")
        if not name or not re.fullmatch(r"[\w\-]{1,64}", name):
            raise cc._E("ValidationException", "OrganizationConfigRuleName must be 1-64 characters of letters, digits, '_' and '-'.")
        _need_org(ctx)
        cfg = _org_rule_cfg(p)
        cc._validate_rule(cfg)
        excluded = list(p.get("ExcludedAccounts") or [])
        old = g["org_rules"].get(name)
        if not old and len(g["org_rules"]) >= 150:
            raise cc._E("MaxNumberOfOrganizationConfigRulesExceededException", "Maximum number of organization config rules reached.")
        if old:
            for rn in [rn for rn, r in g["rules"].items() if r.get("_pack") == f"org-rule:{name}"]:
                del g["rules"][rn]
        rid = old["_id"] if old else uuid.uuid4().hex[:8]
        rec = {"OrganizationConfigRuleName": name, "OrganizationConfigRuleArn": f"arn:aws:config:{REGION}:{ACCOUNT}:organization-config-rule/{name}-{rid}", "_id": rid,
               "ExcludedAccounts": excluded, "LastUpdateTime": time.time()}
        for k in ("OrganizationManagedRuleMetadata", "OrganizationCustomRuleMetadata", "OrganizationCustomPolicyRuleMetadata"):
            if p.get(k):
                rec[k] = p[k]
        g["org_rules"][name] = rec
        if ACCOUNT not in excluded:
            member = dict(cfg)
            member["ConfigRuleName"] = f"OrgConfigRule-{name}-{rid}"[:128]
            g["rules"][member["ConfigRuleName"]] = cc._new_rule(member, created_by="config-multiaccountsetup.amazonaws.com", pack=f"org-rule:{name}")
        store.persist()
        return {"OrganizationConfigRuleArn": rec["OrganizationConfigRuleArn"]}
    if op == "DescribeOrganizationConfigRules":
        names = p.get("OrganizationConfigRuleNames") or sorted(g["org_rules"])
        rows = []
        for n in names:
            if n not in g["org_rules"]:
                raise cc._E("NoSuchOrganizationConfigRuleException", f"The organization config rule '{n}' does not exist.")
            rows.append({k: v for k, v in g["org_rules"][n].items() if not k.startswith("_")})
        chunk, nxt = cc._page(rows, p, 100)
        return cc._with_next({"OrganizationConfigRules": chunk}, nxt)
    if op == "DeleteOrganizationConfigRule":
        _need_org(ctx)
        n = p.get("OrganizationConfigRuleName")
        if n not in g["org_rules"]:
            raise cc._E("NoSuchOrganizationConfigRuleException", f"The organization config rule '{n}' does not exist.")
        for rn in [rn for rn, r in g["rules"].items() if r.get("_pack") == f"org-rule:{n}"]:
            g["tags"].pop(g["rules"][rn]["ConfigRuleArn"], None)
            del g["rules"][rn]
        del g["org_rules"][n]
        store.persist()
        return {}
    if op == "DescribeOrganizationConfigRuleStatuses":
        names = p.get("OrganizationConfigRuleNames") or sorted(g["org_rules"])
        rows = []
        for n in names:
            if n not in g["org_rules"]:
                raise cc._E("NoSuchOrganizationConfigRuleException", f"The organization config rule '{n}' does not exist.")
            rows.append({"OrganizationConfigRuleName": n, "OrganizationRuleStatus": "CREATE_SUCCESSFUL", "LastUpdateTime": g["org_rules"][n]["LastUpdateTime"]})
        chunk, nxt = cc._page(rows, p, 100)
        return cc._with_next({"OrganizationConfigRuleStatuses": chunk}, nxt)
    if op == "GetOrganizationConfigRuleDetailedStatus":
        n = p.get("OrganizationConfigRuleName")
        if n not in g["org_rules"]:
            raise cc._E("NoSuchOrganizationConfigRuleException", f"The organization config rule '{n}' does not exist.")
        rows = _org_item_status(g, "rule", n, ctx, g["org_rules"][n]["ExcludedAccounts"])
        for r in rows:
            r["ConfigRuleName"] = f"OrgConfigRule-{n}-{g['org_rules'][n]['_id']}"
        f = p.get("Filters") or {}
        rows = [r for r in rows if (not f.get("AccountId") or f["AccountId"] == r["AccountId"]) and (not f.get("MemberAccountRuleStatus") or f["MemberAccountRuleStatus"] == r["MemberAccountRuleStatus"])]
        chunk, nxt = cc._page(rows, p, 100)
        return cc._with_next({"OrganizationConfigRuleDetailedStatus": chunk}, nxt)
    if op == "GetOrganizationCustomRulePolicy":
        n = p.get("OrganizationConfigRuleName")
        r = g["org_rules"].get(n)
        if not r:
            raise cc._E("NoSuchOrganizationConfigRuleException", f"The organization config rule '{n}' does not exist.")
        md = r.get("OrganizationCustomPolicyRuleMetadata")
        if not md:
            raise cc._E("NoSuchOrganizationConfigRuleException", f"'{n}' is not a custom policy rule.")
        return {"PolicyText": md.get("PolicyText", "")}
    if op == "PutOrganizationConformancePack":
        name = p.get("OrganizationConformancePackName")
        if not name or not re.fullmatch(r"[a-zA-Z][-a-zA-Z0-9]{0,127}", name):
            raise cc._E("ValidationException", "OrganizationConformancePackName must start with a letter and use letters, digits and hyphens.")
        _need_org(ctx)
        excluded = list(p.get("ExcludedAccounts") or [])
        old = g["org_packs"].get(name)
        if not old and len(g["org_packs"]) >= 50:
            raise cc._E("MaxNumberOfOrganizationConformancePacksExceededException", "Maximum number of organization conformance packs reached.")
        rid = old["_id"] if old else uuid.uuid4().hex[:9]
        member_name = f"OrgConformsPack-{name}-{rid}"[:256]
        body = {k: p[k] for k in ("TemplateBody", "TemplateS3Uri") if p.get(k)}
        if ACCOUNT not in excluded:
            try:
                cc._put_pack(store, {"ConformancePackName": member_name, "ConformancePackInputParameters": p.get("ConformancePackInputParameters") or [],
                                     "DeliveryS3Bucket": p.get("DeliveryS3Bucket"), "DeliveryS3KeyPrefix": p.get("DeliveryS3KeyPrefix"), **body}, ctx.get("read_s3") if ctx else None)
            except cc._E as e:
                if e.code in ("InvalidParameterValueException",) and not body:
                    raise cc._E("InvalidParameterValueException", "Either TemplateBody or TemplateS3Uri is required.")
                raise
            g["packs"][member_name]["CreatedBy"] = "config-multiaccountsetup.amazonaws.com"
        elif not body:
            raise cc._E("InvalidParameterValueException", "Either TemplateBody or TemplateS3Uri is required.")
        rec = {"OrganizationConformancePackName": name, "OrganizationConformancePackArn": f"arn:aws:config:{REGION}:{ACCOUNT}:organization-conformance-pack/{name}-{rid}",
               "_id": rid, "_member": member_name, "DeliveryS3Bucket": p.get("DeliveryS3Bucket"), "DeliveryS3KeyPrefix": p.get("DeliveryS3KeyPrefix"),
               "ConformancePackInputParameters": p.get("ConformancePackInputParameters") or [], "ExcludedAccounts": excluded, "LastUpdateTime": time.time()}
        g["org_packs"][name] = {k: v for k, v in rec.items() if v is not None}
        store.persist()
        return {"OrganizationConformancePackArn": rec["OrganizationConformancePackArn"]}
    if op == "DescribeOrganizationConformancePacks":
        names = p.get("OrganizationConformancePackNames") or sorted(g["org_packs"])
        rows = []
        for n in names:
            if n not in g["org_packs"]:
                raise cc._E("NoSuchOrganizationConformancePackException", f"The organization conformance pack '{n}' does not exist.")
            rows.append({k: v for k, v in g["org_packs"][n].items() if not k.startswith("_")})
        chunk, nxt = cc._page(rows, p, 10)
        return cc._with_next({"OrganizationConformancePacks": chunk}, nxt)
    if op == "DeleteOrganizationConformancePack":
        _need_org(ctx)
        n = p.get("OrganizationConformancePackName")
        if n not in g["org_packs"]:
            raise cc._E("NoSuchOrganizationConformancePackException", f"The organization conformance pack '{n}' does not exist.")
        mem = g["org_packs"][n]["_member"]
        if mem in g["packs"]:
            for rn in [rn for rn, r in g["rules"].items() if r.get("_pack") == mem]:
                g["tags"].pop(g["rules"][rn]["ConfigRuleArn"], None)
                del g["rules"][rn]
            del g["packs"][mem]
        del g["org_packs"][n]
        store.persist()
        return {}
    if op == "DescribeOrganizationConformancePackStatuses":
        names = p.get("OrganizationConformancePackNames") or sorted(g["org_packs"])
        rows = []
        for n in names:
            if n not in g["org_packs"]:
                raise cc._E("NoSuchOrganizationConformancePackException", f"The organization conformance pack '{n}' does not exist.")
            rows.append({"OrganizationConformancePackName": n, "Status": "CREATE_SUCCESSFUL", "LastUpdateTime": g["org_packs"][n]["LastUpdateTime"]})
        chunk, nxt = cc._page(rows, p, 100)
        return cc._with_next({"OrganizationConformancePackStatuses": chunk}, nxt)
    if op == "GetOrganizationConformancePackDetailedStatus":
        n = p.get("OrganizationConformancePackName")
        if n not in g["org_packs"]:
            raise cc._E("NoSuchOrganizationConformancePackException", f"The organization conformance pack '{n}' does not exist.")
        rows = _org_item_status(g, "pack", g["org_packs"][n]["_member"], ctx, g["org_packs"][n]["ExcludedAccounts"])
        f = p.get("Filters") or {}
        rows = [r for r in rows if (not f.get("AccountId") or f["AccountId"] == r["AccountId"]) and (not f.get("Status") or f["Status"] == r["Status"])]
        chunk, nxt = cc._page(rows, p, 100)
        return cc._with_next({"OrganizationConformancePackDetailedStatuses": chunk}, nxt)
    return None


# ───────────────────────────── history, batch get, stored queries ─────────────────────────────
def _history_ops(op, store, inv_fn, p, ctx):
    cc = _cc()
    g = _g(store)
    if op == "GetResourceConfigHistory":
        rt, rid = p.get("resourceType"), p.get("resourceId")
        if not rt or not rid:
            raise cc._E("ValidationException", "resourceType and resourceId are required.")
        if rt not in resource_types():
            raise cc._E("ValidationException", f"Value '{rt}' at 'resourceType' failed to satisfy constraint: not a supported resource type.")
        record(store, inv_fn(), ctx)
        hist = g["history"].get(f"{rt}|{rid}")
        if not hist:
            raise cc._E("ResourceNotDiscoveredException", f"Resource {rid} of resourceType:{rt} is unknown or has not been discovered")
        rows = list(hist)
        if p.get("laterTime") is not None:
            rows = [c for c in rows if c["configurationItemCaptureTime"] <= float(p["laterTime"])]
        if p.get("earlierTime") is not None:
            rows = [c for c in rows if c["configurationItemCaptureTime"] >= float(p["earlierTime"])]
        if p.get("chronologicalOrder", "Reverse") not in ("Forward", "Reverse"):
            raise cc._E("ValidationException", "chronologicalOrder must be Forward or Reverse.")
        if p.get("chronologicalOrder", "Reverse") == "Reverse":
            rows.reverse()
        lim = int(p.get("limit") or 10)
        chunk, nxt = cc._page(rows, {"Limit": lim, "NextToken": p.get("nextToken")}, 10)
        out = {"configurationItems": [_public_ci(c) for c in chunk]}
        if nxt:
            out["nextToken"] = nxt
        return out
    if op == "BatchGetResourceConfig":
        keys = p.get("resourceKeys") or []
        if not keys or len(keys) > 100:
            raise cc._E("ValidationException", "resourceKeys must contain between 1 and 100 entries.")
        by = {(r["type"], r["id"]): r for r in resources(inv_fn())}
        found, missing = [], []
        for k in keys:
            r = by.get((k.get("resourceType"), k.get("resourceId")))
            (found if r else missing).append(_base_item(r) if r else k)
        return {"baseConfigurationItems": found, "unprocessedResourceKeys": missing}
    if op == "SelectResourceConfig":
        return _select(p, [_flatten(r) for r in resources(inv_fn())])
    if op == "GetDiscoveredResourceCounts":
        inv = inv_fn()
        counts: dict = {}
        for r in resources(inv):
            counts[r["type"]] = counts.get(r["type"], 0) + 1
        want = p.get("resourceTypes")
        rows = [{"resourceType": k, "count": v} for k, v in sorted(counts.items()) if not want or k in want]
        chunk, nxt = cc._page(rows, {"Limit": p.get("limit"), "NextToken": p.get("nextToken")}, 100)
        out = {"totalDiscoveredResources": sum(r["count"] for r in rows), "resourceCounts": chunk}
        if nxt:
            out["nextToken"] = nxt
        return out
    if op == "DeliverConfigSnapshot":
        n = p.get("deliveryChannelName")
        ch = g["channels"].get(n)
        if not ch:
            raise cc._E("NoSuchDeliveryChannelException", f"Cannot find delivery channel with specified name '{n}'.")
        if not g["recorders"]:
            raise cc._E("NoAvailableConfigurationRecorderException", "Configuration recorder is not available to deliver a snapshot.")
        inv = inv_fn()
        record(store, inv, ctx)
        sid = str(uuid.uuid4())
        now = time.time()
        snap = {"fileVersion": "1.0", "configSnapshotId": sid, "configurationItems": [_public_ci(_ci(r, "OK", now, int(now * 1000))) for r in resources(inv)]}
        key = f"{(ch.get('s3KeyPrefix') + '/') if ch.get('s3KeyPrefix') else ''}AWSLogs/{ACCOUNT}/Config/{REGION}/{time.strftime('%Y/%m/%d', time.gmtime(now))}/ConfigSnapshot/{ACCOUNT}_Config_{REGION}_ConfigSnapshot_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime(now))}_{sid}.json"
        try:
            try:
                from core import s3_object_core as so
            except ImportError:
                import s3_object_core as so  # type: ignore
            so.put_object(store, ch["s3BucketName"], key, json.dumps(snap, default=str).encode(), {"content-type": "application/json"})
        except Exception:
            raise cc._E("NoSuchBucketException", "Could not write the snapshot to the delivery bucket.")
        return {"configSnapshotId": sid}
    if op == "PutStoredQuery":
        q = p.get("StoredQuery") or {}
        name = q.get("QueryName")
        if not name or not re.fullmatch(r"[a-zA-Z0-9-_]{1,64}", name) or not q.get("Expression"):
            raise cc._E("ValidationException", "StoredQuery needs a QueryName (1-64 letters, digits, '-' or '_') and an Expression.")
        try:
            _Parser(q["Expression"]).query()
        except _Sql as e:
            raise cc._E("InvalidExpressionException", f"The syntax of the query is incorrect: {e}")
        old = g["stored_queries"].get(name)
        if not old and len(g["stored_queries"]) >= 300:
            raise cc._E("ResourceConcurrentModificationException", "Maximum number of stored queries reached.")
        g["stored_queries"][name] = {"QueryId": old["QueryId"] if old else "Q-" + uuid.uuid4().hex[:12], "QueryArn": f"arn:aws:config:{REGION}:{ACCOUNT}:stored-query/{name}/{uuid.uuid4().hex[:8]}",
                                     "QueryName": name, "Description": q.get("Description", ""), "Expression": q["Expression"]}
        store.persist()
        return {"QueryArn": g["stored_queries"][name]["QueryArn"]}
    if op == "GetStoredQuery":
        n = p.get("QueryName")
        if n not in g["stored_queries"]:
            raise cc._E("ResourceNotFoundException", f"Stored query {n} does not exist.")
        return {"StoredQuery": g["stored_queries"][n]}
    if op == "ListStoredQueries":
        rows = [{k: v for k, v in q.items() if k != "Expression"} | {"QueryName": q["QueryName"]} for q in (g["stored_queries"][k] for k in sorted(g["stored_queries"]))]
        chunk, nxt = cc._page([{"QueryId": r["QueryId"], "QueryArn": r["QueryArn"], "QueryName": r["QueryName"], "Description": r.get("Description", "")} for r in rows], {"Limit": p.get("MaxResults"), "NextToken": p.get("NextToken")}, 100)
        return cc._with_next({"StoredQueryMetadata": chunk}, nxt)
    if op == "DeleteStoredQuery":
        n = p.get("QueryName")
        if n not in g["stored_queries"]:
            raise cc._E("ResourceNotFoundException", f"Stored query {n} does not exist.")
        del g["stored_queries"][n]
        store.persist()
        return {}
    if op == "PutRetentionConfiguration":
        d = p.get("RetentionPeriodInDays")
        if not isinstance(d, int) or not 30 <= d <= 2557:
            raise cc._E("ValidationException", "RetentionPeriodInDays must be between 30 and 2557.")
        g["retention"]["default"] = {"Name": "default", "RetentionPeriodInDays": d}
        store.persist()
        return {"RetentionConfiguration": g["retention"]["default"]}
    if op == "DescribeRetentionConfigurations":
        return {"RetentionConfigurations": list(g["retention"].values())}
    if op == "DeleteRetentionConfiguration":
        if p.get("RetentionConfigurationName") not in g["retention"]:
            raise cc._E("NoSuchRetentionConfigurationException", "Cannot find retention configuration.")
        g["retention"].clear()
        store.persist()
        return {}
    return None


_HISTORY_OPS = {"GetResourceConfigHistory", "BatchGetResourceConfig", "SelectResourceConfig", "GetDiscoveredResourceCounts", "DeliverConfigSnapshot",
                "PutStoredQuery", "GetStoredQuery", "ListStoredQueries", "DeleteStoredQuery", "PutRetentionConfiguration", "DescribeRetentionConfigurations",
                "DeleteRetentionConfiguration"}
_REM_OPS = {"PutRemediationConfigurations", "DescribeRemediationConfigurations", "DeleteRemediationConfiguration", "StartRemediationExecution",
            "DescribeRemediationExecutionStatus", "PutRemediationExceptions", "DescribeRemediationExceptions", "DeleteRemediationExceptions"}
_AGG_OPS = {"PutConfigurationAggregator", "DescribeConfigurationAggregators", "DeleteConfigurationAggregator", "DescribeConfigurationAggregatorSourcesStatus",
            "PutAggregationAuthorization", "DescribeAggregationAuthorizations", "DeleteAggregationAuthorization", "DescribePendingAggregationRequests",
            "DeletePendingAggregationRequest", "DescribeAggregateComplianceByConfigRules", "GetAggregateComplianceDetailsByConfigRule",
            "GetAggregateConfigRuleComplianceSummary", "DescribeAggregateComplianceByConformancePacks", "GetAggregateConformancePackComplianceSummary",
            "GetAggregateDiscoveredResourceCounts", "ListAggregateDiscoveredResources", "GetAggregateResourceConfig", "BatchGetAggregateResourceConfig",
            "SelectAggregateResourceConfig"}
_ORG_OPS = {"PutOrganizationConfigRule", "DescribeOrganizationConfigRules", "DeleteOrganizationConfigRule", "DescribeOrganizationConfigRuleStatuses",
            "GetOrganizationConfigRuleDetailedStatus", "GetOrganizationCustomRulePolicy", "PutOrganizationConformancePack", "DescribeOrganizationConformancePacks",
            "DeleteOrganizationConformancePack", "DescribeOrganizationConformancePackStatuses", "GetOrganizationConformancePackDetailedStatus"}
OPS = _HISTORY_OPS | _REM_OPS | _AGG_OPS | _ORG_OPS


def handle_op(op, store, inv_fn, p, ctx):
    """-> response doc for a wave-2 operation, or None when `op` is not one of OPS. Raises aws_config_core._E."""
    if op in _HISTORY_OPS:
        return _history_ops(op, store, inv_fn, p, ctx)
    if op in _REM_OPS:
        return _remediation_ops(op, store, inv_fn, p, ctx)
    if op in _AGG_OPS:
        return _aggregator_ops(op, store, inv_fn, p, ctx)
    if op in _ORG_OPS:
        return _org_ops(op, store, inv_fn, p, ctx)
    return None


# ───────────────────────────── custom rules: Guard policies + Lambda ─────────────────────────────
def _guard():
    try:
        from core import aws_config_guard_core as m
    except ImportError:
        import aws_config_guard_core as m                    # type: ignore
    return m


_GUARD_CACHE: dict = {}


def guard_parse(text):
    """Parse (and cache) a Guard policy; raises GuardError for anything outside the supported subset."""
    ast = _GUARD_CACHE.get(text)
    if ast is None:
        ast = _guard().parse(text)
        if len(_GUARD_CACHE) > 64:
            _GUARD_CACHE.clear()
        _GUARD_CACHE[text] = ast
    return ast


def _in_scope(rule, res_type, res_id, tags):
    sc = rule.get("Scope") or {}
    if sc.get("ComplianceResourceTypes") and res_type not in sc["ComplianceResourceTypes"]:
        return False
    if sc.get("ComplianceResourceId") and res_id != sc["ComplianceResourceId"]:
        return False
    if sc.get("TagKey") and (sc["TagKey"] not in tags or (sc.get("TagValue") and tags[sc["TagKey"]] != sc["TagValue"])):
        return False
    return True


def guard_rows(rule, inv):
    """[(ResourceType, ResourceId, ComplianceType, Annotation)] of a CUSTOM_POLICY rule over every in-scope resource's configuration item."""
    ast = guard_parse(rule["Source"]["CustomPolicyDetails"]["PolicyText"])
    g = _guard()
    out = []
    for res in resources(inv):
        if not _in_scope(rule, res["type"], res["id"], res["tags"]):
            continue
        doc = {"resourceType": res["type"], "resourceId": res["id"], "resourceName": res["name"], "arn": res["arn"], "awsRegion": REGION, "accountId": ACCOUNT,
               "configurationItemStatus": "OK", "configuration": res["configuration"], "supplementaryConfiguration": {}, "tags": dict(res["tags"]),
               "relationships": list(res["relationships"])}
        try:
            ct, ann = g.compliance(ast, doc)
        except g.GuardError as e:                            # evaluation-time error (e.g. an undefined variable): reported, never a silent pass
            ct, ann = "NON_COMPLIANT", ("Guard evaluation error: %s" % e)[:256]
        out.append((res["type"], res["id"], ct, ann))
    return out


def _lambda_event(rule, ci, trigger, token):
    now = time.time()
    if ci is not None:
        invoking = {"configurationItemDiff": {"changedProperties": {}, "changeType": "UPDATE" if ci["configurationItemStatus"] == "OK" else
                                                                            "DELETE" if ci["configurationItemStatus"] == "ResourceDeleted" else "CREATE"},
                    "configurationItem": {**{k: v for k, v in ci.items() if not k.startswith("_")}, "configuration": ci.get("_conf") or {},
                                          "configurationItemCaptureTime": _iso(ci["configurationItemCaptureTime"])},
                    "notificationCreationTime": _iso(now), "messageType": "ConfigurationItemChangeNotification", "recordVersion": "1.3"}
    else:
        invoking = {"awsAccountId": ACCOUNT, "notificationCreationTime": _iso(now), "messageType": "ScheduledNotification", "recordVersion": "1.0"}
    return {"version": "1.0", "invokingEvent": json.dumps(invoking), "ruleParameters": rule.get("InputParameters") or "{}", "resultToken": token,
            "eventLeftScope": False, "executionRoleArn": "arn:aws:iam::%s:role/aws-service-role/config.amazonaws.com/AWSServiceRoleForConfig" % ACCOUNT,
            "configRuleArn": rule["ConfigRuleArn"], "configRuleName": rule["ConfigRuleName"], "configRuleId": rule["ConfigRuleId"], "accountId": ACCOUNT}


def _invoke_one(store, ctx, rule, event_builder):
    g = _g(store)
    token = "vyomi-" + uuid.uuid4().hex
    tokens = g.setdefault("tokens", {})
    tokens[token] = {"rule": rule["ConfigRuleName"], "at": time.time()}
    if len(tokens) > 500:                                    # bounded: keep the newest
        for k in sorted(tokens, key=lambda k: tokens[k]["at"])[:100]:
            del tokens[k]
    call = (ctx or {}).get("lambda_invoke")
    if not call:
        rule["_lastError"] = {"at": time.time(), "code": "Vyomi.NoLambdaRuntime", "msg": "No Lambda runtime is wired to this Config engine; the rule is stored but cannot run."}
        return
    try:
        ok, err = call(rule["Source"]["SourceIdentifier"], event_builder(token))
    except Exception as e:
        ok, err = False, str(e)
    if ok:
        rule["_lastInvoke"] = time.time()
        rule.pop("_lastError", None)
    else:
        rule["_lastError"] = {"at": time.time(), "code": "Lambda.InvocationFailed", "msg": str(err)[:512]}


def invoke_lambda_rules(store, ctx, items=None, only=None, trigger="change"):
    """Invoke the Lambda of every CUSTOM_LAMBDA rule. trigger="change": once per new configuration item `items` for rules subscribed to
    ConfigurationItemChangeNotification; trigger="initial": every recorded resource (config-item rules) / a ScheduledNotification (periodic rules).
    The function reports results through PutEvaluations (ResultToken); its return value is ignored. Invocation is synchronous."""
    g = _g(store)
    rules = [r for n, r in sorted(g["rules"].items()) if r.get("Source", {}).get("Owner") == "CUSTOM_LAMBDA" and not r.get("_deleted") and (not only or n in only)]
    if not rules:
        return
    if trigger == "initial":
        items = [h[-1] for h in g["history"].values() if h and h[-1]["configurationItemStatus"] != "ResourceDeleted"]
    for r in rules:
        types = {d.get("MessageType") for d in r["Source"].get("SourceDetails") or []}
        if types & {"ConfigurationItemChangeNotification", "OversizedConfigurationItemChangeNotification"}:
            seen = (ctx if ctx is not None else {}).setdefault("_seen", set())   # one invocation per rule and configuration item per API call
            for ci in items or []:
                k = (r["ConfigRuleName"], ci["resourceType"], ci["resourceId"], ci["configurationStateId"])
                if k not in seen and _in_scope(r, ci["resourceType"], ci["resourceId"], ci.get("tags") or {}):
                    seen.add(k)
                    _invoke_one(store, ctx, r, lambda tok, ci=ci, r=r: _lambda_event(r, ci, "change", tok))
        elif trigger == "initial" and "ScheduledNotification" in types:
            _invoke_one(store, ctx, r, lambda tok, r=r: _lambda_event(r, None, "scheduled", tok))
    store.persist()
