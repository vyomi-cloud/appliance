"""AWS Config custom rules: CUSTOM_LAMBDA (Lambda core invoked on configuration-item change, results only via PutEvaluations) and CUSTOM_POLICY (Guard subset).
Run: CLOUDLEARN_STATE_FILE=/tmp/x.sqlite3 PYTHONPATH=. python3 -m pytest tests/conformance/test_security_gaps_aws_config.py -q"""
import base64
import io
import json
import time
import zipfile

import pytest

from core import aws_config_guard_core as guard
from core import lambda_sdk
from core.aws_wire_router import AwsWireRouter


def _auth(svc):
    return {"authorization": f"AWS4-HMAC-SHA256 Credential=AKIAEXAMPLE/20261204/us-east-1/{svc}/aws4_request, SignedHeaders=host, Signature=x"}


@pytest.fixture(scope="module")
def r():
    router = AwsWireRouter()

    def transport(m, p, q, h, b):
        o = router.handle(m, p, q, h, b)
        body = o.get("body") or b""
        return int(o.get("status") or 200), {str(k): str(v) for k, v in (o.get("headers") or {}).items()}, (body.encode() if isinstance(body, str) else bytes(body))
    lambda_sdk.set_transport(transport)
    yield router
    lambda_sdk.set_transport(None)


def cfg(r, op, **p):
    o = r.handle("POST", "/", {}, {**_auth("config"), "x-amz-target": "StarlingDoveService." + op, "content-type": "application/x-amz-json-1.1"}, json.dumps(p).encode())
    return o["status"], json.loads(o["body"] or b"{}")


def lam(r, method, path, body=None):
    o = r.handle(method, path, {}, {**_auth("lambda"), "content-type": "application/json"}, json.dumps(body).encode() if body is not None else b"")
    return o["status"], (json.loads(o["body"]) if o["body"] else {})


def mk_fn(r, name, src, permit=True):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("index.py", src)
    s, d = lam(r, "POST", "/2015-03-31/functions", {"FunctionName": name, "Runtime": "python3.12", "Role": "arn:aws:iam::123456789012:role/r", "Handler": "index.handler",
                                                    "Code": {"ZipFile": base64.b64encode(buf.getvalue()).decode()}})
    assert s in (200, 201), d
    if permit:
        s, d = lam(r, "POST", f"/2015-03-31/functions/{name}/policy", {"StatementId": "config", "Action": "lambda:InvokeFunction", "Principal": "config.amazonaws.com"})
        assert s in (200, 201), d
    return f"arn:aws:lambda:us-east-1:123456789012:function:{name}"


def s3(r, method, path, body=b""):
    path, _, q = path.partition("?")
    return r.handle(method, path, {k: v for k, _, v in (x.partition("=") for x in q.split("&") if x)}, _auth("s3"), body)


def start_recorder(r):
    cfg(r, "PutConfigurationRecorder", ConfigurationRecorder={"name": "default", "roleARN": "arn:aws:iam::123456789012:role/cfg", "recordingGroup": {"allSupported": True}})
    assert s3(r, "PUT", "/cfg-delivery")["status"] == 200
    cfg(r, "PutDeliveryChannel", DeliveryChannel={"name": "default", "s3BucketName": "cfg-delivery"})
    cfg(r, "StartConfigurationRecorder", ConfigurationRecorderName="default")


HANDLER = '''
import json, boto3
def handler(event, context):
    inv = json.loads(event["invokingEvent"])
    ci = inv["configurationItem"]
    if ci["resourceType"] != "AWS::S3::Bucket":
        return {"ignored": True}          # the return value is ignored by Config: NOT a result
    ok = ci["configuration"].get("versioning") == "Enabled"
    boto3.client("config").put_evaluations(Evaluations=[{
        "ComplianceResourceType": ci["resourceType"], "ComplianceResourceId": ci["resourceId"],
        "ComplianceType": "COMPLIANT" if ok else "NON_COMPLIANT", "Annotation": "versioning " + ("on" if ok else "off"),
        "OrderingTimestamp": ci["configurationItemCaptureTime"]}], ResultToken=event["resultToken"])
'''


def verdicts(r, rule):
    s, d = cfg(r, "GetComplianceDetailsByConfigRule", ConfigRuleName=rule)
    assert s == 200, d
    return {e["EvaluationResultIdentifier"]["EvaluationResultQualifier"]["ResourceId"]: (e["ComplianceType"], e.get("Annotation")) for e in d["EvaluationResults"]}


def test_custom_lambda_rule_receives_config_item_and_put_evaluations_are_honoured(r):
    start_recorder(r)
    assert s3(r, "PUT", "/lam-bkt")["status"] == 200
    arn = mk_fn(r, "cfg-versioning", HANDLER)
    s, d = cfg(r, "PutConfigRule", ConfigRule={"ConfigRuleName": "lam-rule", "Source": {"Owner": "CUSTOM_LAMBDA", "SourceIdentifier": arn,
                                              "SourceDetails": [{"EventSource": "aws.config", "MessageType": "ConfigurationItemChangeNotification"}]},
                                              "Scope": {"ComplianceResourceTypes": ["AWS::S3::Bucket"], "ComplianceResourceId": "lam-bkt"}})
    assert s == 200, d
    assert verdicts(r, "lam-rule")["lam-bkt"] == ("NON_COMPLIANT", "versioning off")
    # change the resource: the next observation delivers a new configuration item -> the Lambda re-reports
    assert s3(r, "PUT", "/lam-bkt?versioning", b'<VersioningConfiguration xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><Status>Enabled</Status></VersioningConfiguration>')["status"] == 200
    cfg(r, "StartConfigRulesEvaluation", ConfigRuleNames=["lam-rule"])
    assert verdicts(r, "lam-rule")["lam-bkt"] == ("COMPLIANT", "versioning on")
    s, d = cfg(r, "DescribeComplianceByConfigRule", ConfigRuleNames=["lam-rule"])
    assert d["ComplianceByConfigRules"][0]["Compliance"]["ComplianceType"] == "COMPLIANT"
    s, d = cfg(r, "DescribeConfigRuleEvaluationStatus", ConfigRuleNames=["lam-rule"])
    st = d["ConfigRulesEvaluationStatus"][0]
    assert "LastSuccessfulInvocationTime" in st and "LastSuccessfulEvaluationTime" in st and "LastErrorCode" not in st
    # the function's RETURN value never becomes an evaluation (only PutEvaluations does)
    assert "AWS::EC2::Instance" not in json.dumps(cfg(r, "GetComplianceDetailsByConfigRule", ConfigRuleName="lam-rule")[1])


def test_put_evaluations_validation_and_tokens(r):
    ok = {"ComplianceResourceType": "AWS::S3::Bucket", "ComplianceResourceId": "x", "ComplianceType": "COMPLIANT", "OrderingTimestamp": time.time()}
    assert cfg(r, "PutEvaluations", Evaluations=[ok], ResultToken="nope")[1]["__type"] == "InvalidResultTokenException"
    assert cfg(r, "PutEvaluations", Evaluations=[ok], ResultToken="nope", TestMode=True)[1] == {"FailedEvaluations": []}
    assert cfg(r, "PutEvaluations", Evaluations=[{**ok, "ComplianceType": "INSUFFICIENT_DATA"}], ResultToken="t")[1]["__type"] == "InvalidParameterValueException"
    assert cfg(r, "PutEvaluations", Evaluations=[{k: v for k, v in ok.items() if k != "OrderingTimestamp"}], ResultToken="t")[1]["__type"] == "ValidationException"
    assert cfg(r, "PutEvaluations", Evaluations=[{**ok, "Annotation": "x" * 257}], ResultToken="t")[1]["__type"] == "InvalidParameterValueException"
    assert cfg(r, "PutEvaluations", Evaluations=[ok] * 101, ResultToken="t")[1]["__type"] == "InvalidParameterValueException"
    assert cfg(r, "PutExternalEvaluation", ConfigRuleName="missing", ExternalEvaluation=ok)[1]["__type"] == "NoSuchConfigRuleException"


def test_put_external_evaluation_and_ordering_timestamp(r):
    arn = mk_fn(r, "cfg-noop", "def handler(e, c):\n    return None\n")
    assert cfg(r, "PutConfigRule", ConfigRule={"ConfigRuleName": "ext-rule", "Source": {"Owner": "CUSTOM_LAMBDA", "SourceIdentifier": arn,
                                              "SourceDetails": [{"EventSource": "aws.config", "MessageType": "ScheduledNotification"}]}})[0] == 200
    base = {"ComplianceResourceType": "AWS::::Account", "ComplianceResourceId": "123456789012", "OrderingTimestamp": 2000.0}
    assert cfg(r, "PutExternalEvaluation", ConfigRuleName="ext-rule", ExternalEvaluation={**base, "ComplianceType": "NON_COMPLIANT", "Annotation": "manual"})[0] == 200
    assert verdicts(r, "ext-rule")["123456789012"] == ("NON_COMPLIANT", "manual")
    # an older OrderingTimestamp never overwrites a newer evaluation; a newer one does
    cfg(r, "PutExternalEvaluation", ConfigRuleName="ext-rule", ExternalEvaluation={**base, "OrderingTimestamp": 1000.0, "ComplianceType": "COMPLIANT"})
    assert verdicts(r, "ext-rule")["123456789012"][0] == "NON_COMPLIANT"
    cfg(r, "PutExternalEvaluation", ConfigRuleName="ext-rule", ExternalEvaluation={**base, "OrderingTimestamp": 3000.0, "ComplianceType": "COMPLIANT"})
    assert verdicts(r, "ext-rule")["123456789012"][0] == "COMPLIANT"
    # only custom Lambda rules accept external evaluations
    cfg(r, "PutConfigRule", ConfigRule={"ConfigRuleName": "managed", "Source": {"Owner": "AWS", "SourceIdentifier": "S3_BUCKET_VERSIONING_ENABLED"}})
    assert cfg(r, "PutExternalEvaluation", ConfigRuleName="managed", ExternalEvaluation={**base, "ComplianceType": "COMPLIANT"})[1]["__type"] == "InvalidParameterValueException"


def test_custom_lambda_rule_requires_function_and_permission(r):
    src = {"Owner": "CUSTOM_LAMBDA", "SourceIdentifier": "arn:aws:lambda:us-east-1:123456789012:function:ghost",
           "SourceDetails": [{"EventSource": "aws.config", "MessageType": "ConfigurationItemChangeNotification"}]}
    assert cfg(r, "PutConfigRule", ConfigRule={"ConfigRuleName": "ghost", "Source": src})[1]["__type"] == "InvalidParameterValueException"
    arn = mk_fn(r, "cfg-nopermit", "def handler(e, c):\n    return None\n", permit=False)
    assert cfg(r, "PutConfigRule", ConfigRule={"ConfigRuleName": "np", "Source": {**src, "SourceIdentifier": arn}})[1]["__type"] == "InsufficientPermissionsException"
    assert cfg(r, "PutConfigRule", ConfigRule={"ConfigRuleName": "bad", "Source": {**src, "SourceIdentifier": "not-an-arn"}})[1]["__type"] == "InvalidParameterValueException"


def test_failing_lambda_is_reported_not_hidden(r):
    arn = mk_fn(r, "cfg-boom", "def handler(e, c):\n    raise RuntimeError('boom')\n")
    assert s3(r, "PUT", "/boom-bkt")["status"] == 200
    cfg(r, "PutConfigRule", ConfigRule={"ConfigRuleName": "boom-rule", "Source": {"Owner": "CUSTOM_LAMBDA", "SourceIdentifier": arn,
                                              "SourceDetails": [{"EventSource": "aws.config", "MessageType": "ConfigurationItemChangeNotification"}]}})
    st = cfg(r, "DescribeConfigRuleEvaluationStatus", ConfigRuleNames=["boom-rule"])[1]["ConfigRulesEvaluationStatus"][0]
    assert st["LastErrorCode"] == "Lambda.InvocationFailed" and "boom" in st["LastErrorMessage"]
    assert cfg(r, "DescribeComplianceByConfigRule", ConfigRuleNames=["boom-rule"])[1]["ComplianceByConfigRules"][0]["Compliance"]["ComplianceType"] == "INSUFFICIENT_DATA"


GUARD_POLICY = '''
rule s3_versioned when resourceType == "AWS::S3::Bucket" {
    configuration.versioning == "Enabled" <<bucket versioning must be Enabled>>
}
'''


def test_custom_policy_rule_guard_evaluation(r):
    assert s3(r, "PUT", "/guard-off")["status"] == 200
    assert s3(r, "PUT", "/guard-on")["status"] == 200
    s3(r, "PUT", "/guard-on?versioning", b'<VersioningConfiguration xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><Status>Enabled</Status></VersioningConfiguration>')
    s, d = cfg(r, "PutConfigRule", ConfigRule={"ConfigRuleName": "guard-rule", "Source": {"Owner": "CUSTOM_POLICY", "SourceDetails": [{"EventSource": "aws.config", "MessageType": "ConfigurationItemChangeNotification"}],
                                                "CustomPolicyDetails": {"PolicyRuntime": "guard-2.x.x", "PolicyText": GUARD_POLICY}}})
    assert s == 200, d
    v = verdicts(r, "guard-rule")
    assert v["guard-off"] == ("NON_COMPLIANT", "bucket versioning must be Enabled") and v["guard-on"][0] == "COMPLIANT"
    assert v["123456789012"][0] == "NOT_APPLICABLE"          # the account resource: the rule's `when` guard skips it
    s, d = cfg(r, "GetComplianceDetailsByConfigRule", ConfigRuleName="guard-rule", ComplianceTypes=["NON_COMPLIANT"])
    assert "guard-off" in [e["EvaluationResultIdentifier"]["EvaluationResultQualifier"]["ResourceId"] for e in d["EvaluationResults"]] and all(e["ComplianceType"] == "NON_COMPLIANT" for e in d["EvaluationResults"])
    assert cfg(r, "DescribeComplianceByConfigRule", ConfigRuleNames=["guard-rule"])[1]["ComplianceByConfigRules"][0]["Compliance"]["ComplianceType"] == "NON_COMPLIANT"


def test_custom_policy_rejects_unsupported_and_invalid_guard(r):
    def put(text, runtime="guard-2.x.x"):
        return cfg(r, "PutConfigRule", ConfigRule={"ConfigRuleName": "g-bad", "Source": {"Owner": "CUSTOM_POLICY", "SourceDetails": [{"EventSource": "aws.config", "MessageType": "ConfigurationItemChangeNotification"}],
                                                   "CustomPolicyDetails": {"PolicyRuntime": runtime, "PolicyText": text}}})[1]
    for bad in ("rule a { count(configuration.x) > 1 }", "rule a(p) { p == 1 }", "rule a { configuration.x == }", "", "rule a { configuration.keys == 'x' }"):
        d = put(bad)
        assert d.get("__type") == "InvalidParameterValueException", (bad, d)
    assert "unsupported Guard syntax" in put("rule a { count(configuration.x) > 1 }")["message"]
    assert put(GUARD_POLICY, runtime="guard-3.0")["__type"] == "InvalidParameterValueException"


def test_guard_subset_semantics():
    doc = {"resourceType": "AWS::S3::Bucket", "configuration": {"versioning": "Enabled", "tags": [{"k": "a", "v": "1"}, {"k": "b", "v": "2"}], "port": 22, "cidrs": ["10.0.0.0/8"], "enc": True}}
    run = lambda t: guard.evaluate(guard.parse(t), doc)
    res = run('''
let allowed = ["Enabled", "MFADelete"]
rule a { configuration.versioning in %allowed
         configuration.enc == true
         configuration.port >= 20  configuration.port <= r[20,30]
         configuration.tags[*].k == /^[ab]$/ }
rule b when a { configuration.cidrs[*] != "0.0.0.0/0" }
rule c { configuration.missing exists or configuration.enc == true }
rule d { some configuration.tags[ k == "b" ].v == "2" }
rule e { configuration.tags[ k == "zzz" ] { v == "9" } }
rule f { configuration.port == 22  configuration.port in [22, 80]  nokey !exists }
rule g { configuration.versioning == "Suspended" }
rule h { !g }
rule i when g { configuration.enc == false }''')
    assert res["rules"] == {"a": "PASS", "b": "PASS", "c": "PASS", "d": "PASS", "e": "SKIP", "f": "PASS", "g": "FAIL", "h": "PASS", "i": "SKIP"}, res
    assert res["status"] == "FAIL"
    assert guard.compliance(guard.parse('rule a { configuration.cidrs[*] == "0.0.0.0/0" <<open to the world>> }'), doc) == ("NON_COMPLIANT", "open to the world")
    assert guard.compliance(guard.parse('rule a when resourceType == "AWS::EC2::VPC" { configuration.x == 1 }'), doc) == ("NOT_APPLICABLE", "")
    for bad in ("rule a { count(x) > 1 }", "rule a(p) { p == 1 }", "rule a { x.keys == 1 }", "rule a { regex_replace(x, 'a', 'b') == 'b' }"):
        with pytest.raises(guard.GuardError):
            guard.parse(bad)
