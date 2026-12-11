"""Offline tests for tools/security_diff: a fake in-process AWS-ish server stands in for Vyomi (and, in the diff tests, for the real cloud)."""
import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from tools.security_diff import cases as cases_mod, compare, normalize, paths, report, runner, safety, sigv4
from tools.security_diff import __main__ as cli
from tools.security_diff.awsclient import AwsClient, flatten_query

CASES_DIR = cli.os.path.join(cli.HERE, "cases")


class Fake(BaseHTTPRequestHandler):
    """Behaves like a tiny AWS: variant 'faithful' | 'drift' (different values) | 'shape' (missing fields) | 'absent' (404)."""
    variant = "faithful"
    state = None
    log = None

    def log_message(self, *a):
        pass

    def _send(self, status, obj=None, ctype="application/x-amz-json-1.1", err=None, raw=None):
        body = raw if raw is not None else (json.dumps(obj).encode() if obj is not None else b"")
        self.send_response(status)
        self.send_header("content-type", ctype)
        if err:
            self.send_header("x-amzn-errortype", err)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _do(self):
        v, st = type(self).variant, type(self).state
        n = int(self.headers.get("content-length") or 0)
        body = self.rfile.read(n).decode()
        type(self).log.append((self.command, self.path, self.headers.get("x-amz-target", ""), body))
        if v == "absent":
            return self._send(404, {"message": "unknown"}, err="UnknownOperationException")
        if "Authorization" not in self.headers:
            return self._send(403, {"message": "unsigned"}, err="MissingAuthenticationToken")
        tgt = self.headers.get("x-amz-target", "")
        if body.startswith("Action=SimulateCustomPolicy"):
            from urllib.parse import parse_qs
            q = {k: x[0] for k, x in parse_qs(body).items()}
            pol = json.loads(q["PolicyInputList.member.1"])
            act = q["ActionNames.member.1"]
            dec = "implicitDeny"
            for s in pol["Statement"]:
                if s["Action"] in (act, act.split(":")[0] + ":*"):
                    if s["Effect"] == "Deny":
                        dec = "explicitDeny"
                        break
                    dec = "allowed"
            if v == "drift" and dec == "allowed":
                dec = "implicitDeny"
            xml = ("<SimulateCustomPolicyResponse xmlns='https://iam.amazonaws.com/doc/2010-05-08/'><SimulateCustomPolicyResult><EvaluationResults><member>"
                   "<EvalActionName>%s</EvalActionName><EvalResourceName>%s</EvalResourceName><EvalDecision>%s</EvalDecision></member></EvaluationResults>"
                   "<IsTruncated>false</IsTruncated></SimulateCustomPolicyResult><ResponseMetadata><RequestId>%s</RequestId></ResponseMetadata>"
                   "</SimulateCustomPolicyResponse>") % (act, q["ResourceArns.member.1"], dec, uuid.uuid4())
            return self._send(200, ctype="text/xml", raw=xml.encode())
        d = json.loads(body) if body else {}
        if tgt.startswith("TrentService."):
            op = tgt.split(".")[1]
            if op == "CreateKey":
                kid = str(uuid.uuid4())
                st["keys"][kid] = True
                md = {"KeyId": kid, "Arn": "arn:aws:kms:us-east-1:%s:key/%s" % ("123456789012" if v != "drift" else "999999999999", kid),
                      "KeyState": "Enabled", "Enabled": True, "KeyUsage": "ENCRYPT_DECRYPT", "CreationDate": 1700000000.5}
                if v == "shape":
                    md.pop("KeyUsage")
                return self._send(200, {"KeyMetadata": md})
            if op == "DescribeKey":
                if d["KeyId"] not in st["keys"]:
                    return self._send(400, {"__type": "NotFoundException", "message": "x"}, err="NotFoundException")
                return self._send(200, {"KeyMetadata": {"KeyId": d["KeyId"], "KeyState": "Enabled", "KeySpec": "SYMMETRIC_DEFAULT"}})
            if op == "Encrypt":
                return self._send(200, {"CiphertextBlob": "ct-" + d["Plaintext"], "KeyId": d["KeyId"]})
            if op == "Decrypt":
                return self._send(200, {"Plaintext": d["CiphertextBlob"][3:]})
            if op == "ScheduleKeyDeletion":
                st["keys"].pop(d["KeyId"], None)
                return self._send(200, {"KeyId": d["KeyId"]})
        if tgt.startswith("secretsmanager."):
            op = tgt.split(".")[1]
            if op == "CreateSecret":
                st["sec"][d["Name"]] = d["SecretString"]
                return self._send(200, {"ARN": "arn:aws:secretsmanager:us-east-1:123456789012:secret:%s-AbC123" % d["Name"], "Name": d["Name"]})
            if op == "GetSecretValue":
                if d["SecretId"] not in st["sec"]:
                    return self._send(400, {"__type": "ResourceNotFoundException", "message": "x"}, err="ResourceNotFoundException")
                return self._send(200, {"Name": d["SecretId"], "SecretString": st["sec"][d["SecretId"]], "VersionStages": ["AWSCURRENT"]})
            if op == "PutSecretValue":
                st["sec"][d["SecretId"]] = d["SecretString"]
                return self._send(200, {"VersionStages": ["AWSCURRENT"]})
            if op == "DeleteSecret":
                st["sec"].pop(d["SecretId"], None)
                return self._send(200, {"Name": d["SecretId"]})
        p = self.path.split("?")[0]
        if p == "/detector" and self.command == "POST":
            st["det"] = uuid.uuid4().hex
            return self._send(200, {"DetectorId": st["det"]}, "application/json")
        if p == "/detector" and self.command == "GET":
            return self._send(200, {"DetectorIds": [st["det"]] if st.get("det") else []}, "application/json")
        if p.startswith("/detector/") and self.command == "GET":
            return self._send(200, {"Status": "ENABLED", "FindingPublishingFrequency": "SIX_HOURS"}, "application/json")
        if p.startswith("/detector/") and self.command == "DELETE":
            st["det"] = None
            return self._send(200, {}, "application/json")
        if p == "/accounts" and self.command == "POST":
            return self._send(200, {}, "application/json")
        if p == "/accounts" and self.command == "GET":
            return self._send(200, {"HubArn": "arn:aws:securityhub:us-east-1:123456789012:hub/default", "AutoEnableControls": True}, "application/json")
        if p == "/accounts" and self.command == "DELETE":
            return self._send(200, {}, "application/json")
        if p == "/findings":
            return self._send(200, {"Findings": []}, "application/json")
        return self._send(404, {"message": "no route %s" % p}, err="UnknownOperationException")

    do_GET = do_POST = do_DELETE = do_PUT = do_PATCH = _do


def serve(variant="faithful"):
    h = type("H", (Fake,), {"variant": variant, "state": {"keys": {}, "sec": {}}, "log": []})
    srv = HTTPServer(("127.0.0.1", 0), h)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, h


@pytest.fixture
def vyomi():
    srv, h = serve()
    yield "http://127.0.0.1:%d" % srv.server_port, h
    srv.shutdown()


# ---------------------------------------------------------------- units
def test_sigv4_signing_key_matches_aws_documented_vector():
    k = sigv4.signing_key("wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY", "20150830", "us-east-1", "iam")
    assert k.hex() == "c4afb1cc5771d871763a393e44b703571b55cc28424d1a5e86da6ed3c154a4b9"


def test_sigv4_header_shape():
    h = sigv4.sign("POST", "http://x:1/", {"content-type": "a"}, b"{}", "AK", "SK", "us-east-1", "kms")
    assert h["Authorization"].startswith("AWS4-HMAC-SHA256 Credential=AK/") and "/us-east-1/kms/aws4_request" in h["Authorization"]


def test_flatten_query_lists_and_dicts():
    assert flatten_query({"A": ["x", "y"], "B": {"C": True}}) == [("A.member.1", "x"), ("A.member.2", "y"), ("B.C", "true")]


def test_paths():
    o = {"a": [{"b": 1}, {"b": 2}], "c": {"d": "x"}}
    assert paths.get(o, "$.a[*].b") == [1, 2] and paths.first(o, "$.c.d") == "x" and paths.get(o, "$.zz") == []


def test_normalize_volatile_fields():
    o = {"Arn": "arn:aws:kms:us-east-1:123456789012:key/0f1e2d3c-1111-2222-3333-444455556666", "CreationDate": 1700000000.5,
         "At": "2026-01-02T03:04:05Z", "ResponseMetadata": {"RequestId": "r"}, "Id": "a" * 32,
         "Sec": "arn:aws:secretsmanager:us-west-2:111122223333:secret:name-AbCdEf"}
    n = normalize.normalize(o)
    assert n["Arn"] == "arn:aws:kms:<REGION>:<ACCT>:key/<UUID>" and n["CreationDate"] == "<TS>" and n["At"] == "<TS>"
    assert "ResponseMetadata" not in n and n["Id"] == "<ID32>" and n["Sec"].endswith("secret:name-<SFX>")


def test_normalize_bindings_replace_captured_ids():
    assert normalize.normalize({"x": "key-abc-123"}, {"abc-123": "key_id"}) == {"x": "key-<key_id>"}


def test_shape_collapses_lists():
    assert normalize.shape({"a": [1, 2], "b": {"c": "s"}, "d": None}) == {"a": ["number"], "b": {"c": "string"}, "d": "null"}


def test_case_loader_validates(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"id": "x", "cloud": "aws", "service": "kms", "steps": []}))
    with pytest.raises(cases_mod.CaseError):
        cases_mod.load([str(bad)])
    cl = cases_mod.load([CASES_DIR])
    assert len(cl) >= 6 and len({c["id"] for c in cl}) == len(cl)


def test_sample_cases_cover_required_services():
    svcs = {c["service"] for c in cases_mod.load([CASES_DIR])}
    assert {"iam", "kms", "secretsmanager", "guardduty", "securityhub"} <= svcs


# ---------------------------------------------------------------- safety
ENV_OK = {"VYOMI_DIFF_REAL": "1", "VYOMI_DIFF_REAL_AWS_ACCESS_KEY_ID": "a", "VYOMI_DIFF_REAL_AWS_SECRET_ACCESS_KEY": "b"}


def test_real_requires_flag_env_and_creds():
    assert not safety.real_enabled(False, ENV_OK)
    assert not safety.real_enabled(True, {})
    assert not safety.real_enabled(True, {"VYOMI_DIFF_REAL": "1"})
    assert safety.real_enabled(True, ENV_OK)


def test_reads_allowed_unknown_writes_refused():
    safety.check_op("kms", "DescribeKey", "readonly", False, {})
    with pytest.raises(safety.SafetyError):
        safety.check_op("kms", "PutKeyPolicy", "lifecycle", False, {})
    with pytest.raises(safety.SafetyError):
        safety.check_op("kms", "CreateKey", "readonly", False, {})


def test_delete_only_as_cleanup_and_account_wide_needs_extra_env():
    with pytest.raises(safety.SafetyError):
        safety.check_op("kms", "ScheduleKeyDeletion", "lifecycle", False, {})
    safety.check_op("kms", "ScheduleKeyDeletion", "lifecycle", True, {})
    with pytest.raises(safety.SafetyError):
        safety.check_op("guardduty", "CreateDetector", "lifecycle", False, {})
    safety.check_op("guardduty", "CreateDetector", "lifecycle", False, {"VYOMI_DIFF_ALLOW_ACCOUNT_WIDE": "1"})


def test_create_without_cleanup_or_bad_name_refused():
    base = {"id": "t", "cloud": "aws", "service": "secretsmanager", "real": {"mode": "lifecycle"},
            "steps": [{"op": "CreateSecret", "params": {"Name": "prod-db"}, "cleanup": {"op": "DeleteSecret"}}]}
    with pytest.raises(safety.SafetyError):
        safety.validate_case_for_real(base, {})
    base["steps"][0]["params"]["Name"] = "vyomi-diff-x"
    safety.validate_case_for_real(base, {})
    del base["steps"][0]["cleanup"]
    with pytest.raises(safety.SafetyError):
        safety.validate_case_for_real(base, {})


def test_cleanup_must_be_allowlisted_delete():
    c = {"id": "t", "cloud": "aws", "service": "kms", "real": {"mode": "lifecycle"},
         "steps": [{"op": "CreateKey", "cleanup": {"op": "DisableKey"}}]}
    with pytest.raises(safety.SafetyError):
        safety.validate_case_for_real(c, {})


BASE_IDS = {"aws-guardduty-detector", "aws-iam-simulate-allow", "aws-iam-simulate-explicit-deny", "aws-iam-simulate-implicit-deny",
            "aws-kms-describe-missing-key", "aws-kms-key-lifecycle", "aws-secrets-get-missing", "aws-secrets-lifecycle",
            "aws-securityhub-enable-describe", "aws-securityhub-findings-filter"}   # the wave-1 sample set the in-file fake AWS serves


def test_all_sample_cases_pass_static_safety_check():
    env = {"VYOMI_DIFF_ALLOW_ACCOUNT_WIDE": "1"}
    for c in cases_mod.load([CASES_DIR]):
        if c["cloud"] == "aws" and not (c.get("real") or {}).get("skip"):
            safety.validate_case_for_real(c, env)


def test_account_wide_sample_cases_refused_without_extra_env():
    by = {c["id"]: c for c in cases_mod.load([CASES_DIR])}
    for cid in ("aws-guardduty-detector", "aws-securityhub-enable-describe"):
        with pytest.raises(safety.SafetyError):
            safety.validate_case_for_real(by[cid], {})


def test_real_refusal_sends_nothing():
    class Boom:
        def call(self, *a):
            raise AssertionError("must not send")
    c = {"id": "t", "cloud": "aws", "service": "kms", "real": {"mode": "readonly"}, "steps": [{"op": "CreateKey"}]}
    r = runner.run_case(c, Boom(), "real", {})
    assert r["refused"] and not r["steps"]


# ---------------------------------------------------------------- vyomi-alone end to end
def test_all_samples_pass_against_fake_vyomi(vyomi):
    url, h = vyomi
    rep = cli.run([c for c in cases_mod.load([CASES_DIR]) if c["id"] in BASE_IDS], url, False, env={})
    bad = [(r["id"], r["vyomi_problems"]) for r in rep["results"] if not r["vyomi_ok"]]
    assert not bad, bad
    assert rep["summary"]["real_ran"] == 0 and all(r["suggested_grade"] == "unverified" for r in rep["results"])
    assert not h.state["keys"] and not h.state["sec"], "cleanup left resources behind"
    assert any(x[1] == "/detector" for x in h.log)


def test_cleanup_runs_even_when_a_later_step_fails(vyomi):
    url, h = vyomi
    c = {"id": "t", "cloud": "aws", "service": "kms", "signing_name": "kms", "protocol": "json", "target_prefix": "TrentService",
         "steps": [{"op": "CreateKey", "capture": {"key_id": "$.KeyMetadata.KeyId"}, "cleanup": {"op": "ScheduleKeyDeletion", "params": {"KeyId": "{key_id}"}}},
                   {"op": "DescribeKey", "params": {"KeyId": "nope"}}]}
    r = runner.run_case(c, AwsClient(url, "t", "t"), "vyomi")
    assert r["aborted"] and r["cleanup"] and r["cleanup"][0]["status"] == 200 and not h.state["keys"]


def test_vyomi_expectation_failure_is_reported(vyomi):
    url, _ = vyomi
    c = cases_mod.load([CASES_DIR + "/aws-iam-simulate-allow.json"])[0]
    c["steps"][0]["expect"]["fields"]["$.EvaluationResults[0].EvalDecision"] = "explicitDeny"
    rep = cli.run([c], url, False, env={})
    assert not rep["results"][0]["vyomi_ok"] and rep["results"][0]["vyomi_problems"]


def test_unreachable_vyomi_reports_problem():
    c = cases_mod.load([CASES_DIR + "/aws-kms-describe-missing-key.json"])[0]
    rep = cli.run([c], "http://127.0.0.1:1", False, env={})
    assert not rep["results"][0]["vyomi_ok"]


def test_real_requested_but_not_enabled_runs_vyomi_only(vyomi):
    url, _ = vyomi
    rep = cli.run(cases_mod.load([CASES_DIR + "/aws-iam-simulate-allow.json"]), url, True, env={})
    assert "NOT enabled" in rep["meta"]["real"] and rep["summary"]["real_ran"] == 0


# ---------------------------------------------------------------- differential
def diff_run(real_variant, case_ids):
    vsrv, _ = serve("faithful")
    rsrv, rh = serve(real_variant)
    try:
        env = dict(ENV_OK, VYOMI_DIFF_ALLOW_ACCOUNT_WIDE="1")
        cl = [c for c in cases_mod.load([CASES_DIR]) if c["id"] in case_ids]
        rep = cli.run(cl, "http://127.0.0.1:%d" % vsrv.server_port, True, env=env,
                      real_client_factory=lambda c, e: AwsClient("http://127.0.0.1:%d" % rsrv.server_port, "r", "r"),
                      account_checker=lambda e: "123456789012")
        return rep, rh
    finally:
        vsrv.shutdown()
        rsrv.shutdown()


def test_identical_behaviour_grades_a_and_real_cleanup_ran():
    rep, rh = diff_run("faithful", {"aws-kms-key-lifecycle", "aws-iam-simulate-allow", "aws-secrets-lifecycle"})
    assert {r["suggested_grade"] for r in rep["results"]} == {"A"}, rep["results"]
    assert not rh.state["keys"] and not rh.state["sec"]
    assert rep["meta"]["real"] == "account 123456789012"


def test_value_drift_is_reported_and_grades_down():
    rep, _ = diff_run("drift", {"aws-iam-simulate-allow"})
    r = rep["results"][0]
    assert r["suggested_grade"] == "B" and any(d["kind"] == "value" for d in r["diffs"])


def test_extra_vyomi_field_is_noted_not_failed():
    rep, _ = diff_run("shape", {"aws-kms-key-lifecycle"})
    # real is the shape-dropping side here, so Vyomi has an EXTRA field (not a failure) but values differ => B at worst
    r = rep["results"][0]
    assert any(d["kind"] == "extra-in-vyomi" for d in r["diffs"]) and r["suggested_grade"] in ("A", "B")


def test_detection_cases_never_exceed_grade_c():
    rep, _ = diff_run("faithful", {"aws-guardduty-detector"})
    r = rep["results"][0]
    assert r["suggested_grade"] == "C" and not r["diffs"]


def test_absent_real_side_vs_present_vyomi_is_flagged():
    rep, _ = diff_run("absent", {"aws-iam-simulate-allow"})
    r = rep["results"][0]
    assert r["suggested_grade"] in ("B", "C", "D") and any(d["kind"] == "status" for d in r["diffs"])


def test_compare_vyomi_absent_grades_d():
    c = {"id": "x", "service": "s", "cloud": "aws"}
    st = lambda status, err: {"name": "n", "status": status, "error": err, "observed": {}, "shape": {"a": "string"}, "expect_failures": []}
    vy = {"steps": [st(404, "UnknownOperationException")], "aborted": None, "cleanup": []}
    real = {"steps": [st(200, "")], "aborted": None, "cleanup": [], "refused": None}
    assert compare.compare_case(c, vy, real)["suggested_grade"] == "D"
    assert compare.compare_case(c, vy, None)["suggested_grade"] == "D?"


def test_report_markdown_and_json_roundtrip():
    rep, _ = diff_run("drift", {"aws-iam-simulate-allow"})
    md = report.to_markdown(rep)
    assert "aws-iam-simulate-allow" in md and "value" in md
    json.dumps(rep)


def test_field_missing_in_vyomi_grades_c():
    c = {"id": "x", "service": "s", "cloud": "aws"}
    mk = lambda shp: {"steps": [{"name": "n", "status": 200, "error": "", "observed": {}, "shape": shp, "expect_failures": []}], "aborted": None, "cleanup": [], "refused": None}
    r = compare.compare_case(c, mk({"a": "string"}), mk({"a": "string", "b": "number"}))
    assert r["suggested_grade"] == "C" and r["diffs"][0]["kind"] == "missing-in-vyomi"
