"""Offline tests for the GCP / Azure REST executors, the wave-1 AWS cases' safety, vyomi-only steps, ordering and per-service grades."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from tools.security_diff import cases as cases_mod, compare, report, runner, safety
from tools.security_diff import __main__ as cli
from tools.security_diff.restclient import RestClient

CASES_DIR = cli.os.path.join(cli.HERE, "cases")
BY = {c["id"]: c for c in cases_mod.load([CASES_DIR])}


class FakeRest(BaseHTTPRequestHandler):
    """A tiny GCP Secret Manager + Azure Key Vault/ARM fake. `drift` changes the stored value the data plane returns."""
    state = None
    log = None
    drift = False

    def log_message(self, *a):
        pass

    def _send(self, status, obj=None):
        body = json.dumps(obj).encode() if obj is not None else b""
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _do(self):
        n = int(self.headers.get("content-length") or 0)
        raw = self.rfile.read(n).decode()
        body = json.loads(raw) if raw else {}
        cls = type(self)
        cls.log.append((self.command, self.path, self.headers.get("Authorization"), self.headers.get("Host")))
        if not (self.headers.get("Authorization") or "").startswith("Bearer "):
            return self._send(401, {"error": {"code": 401, "status": "UNAUTHENTICATED", "message": "no bearer"}})
        path, _, qs = self.path.partition("?")
        q = dict(x.split("=", 1) for x in qs.split("&") if "=" in x)
        st = cls.state
        if path.endswith("/secrets") and self.command == "POST":
            st["secrets"][q["secretId"]] = []
            return self._send(200, {"name": "projects/p/secrets/" + q["secretId"], "replication": {"automatic": {}}})
        if ":addVersion" in path:
            sid = path.split("/secrets/")[1].split(":")[0]
            st["secrets"][sid].append(body["payload"]["data"])
            return self._send(200, {"name": "projects/p/secrets/%s/versions/%d" % (sid, len(st["secrets"][sid])), "state": "ENABLED"})
        if ":access" in path:
            sid = path.split("/secrets/")[1].split("/")[0]
            return self._send(200, {"payload": {"data": st["secrets"][sid][-1] + ("x" if cls.drift else "")}})
        if "/secrets/" in path and self.command == "DELETE":
            st["secrets"].pop(path.rsplit("/", 1)[1], None)
            return self._send(200, {})
        if "/secrets/" in path and self.command == "GET":
            return self._send(404, {"error": {"code": 404, "status": "NOT_FOUND", "message": "nope"}})
        return self._send(404, {"error": {"code": 404, "status": "NOT_FOUND", "message": "no route " + path}})

    do_GET = do_POST = do_DELETE = do_PUT = do_PATCH = _do


def serve(drift=False):
    h = type("H", (FakeRest,), {"state": {"secrets": {}}, "log": [], "drift": drift})
    srv = HTTPServer(("127.0.0.1", 0), h)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, h


@pytest.fixture
def rest():
    srv, h = serve()
    yield "http://127.0.0.1:%d" % srv.server_port, h
    srv.shutdown()


GCP_ENV = {"VYOMI_DIFF_REAL": "1", "VYOMI_DIFF_REAL_GCP_TOKEN": "t", "VYOMI_DIFF_REAL_GCP_PROJECT": "real-proj"}
AZ_ENV = {"VYOMI_DIFF_REAL": "1", "VYOMI_DIFF_REAL_AZURE_TOKEN": "t", "VYOMI_DIFF_REAL_AZURE_SUBSCRIPTION": "sub-1"}


# ---------------------------------------------------------------- loader
def test_loader_rejects_bad_rest_cases(tmp_path):
    for case in ({"id": "a", "cloud": "gcp", "service": "s", "steps": [{"op": "x", "path": "/v1/x"}]},                      # no real_host
                 {"id": "b", "cloud": "gcp", "service": "s", "real_host": "h", "steps": [{"op": "x", "path": "v1/x"}]},     # path without /
                 {"id": "c", "cloud": "azure", "service": "s", "steps": [{"op": "x", "path": "/s", "data_plane": "keyvault"}]},   # no vault
                 {"id": "d", "cloud": "oracle", "service": "s", "steps": [{"op": "x"}]}):
        f = tmp_path / (case["id"] + ".json")
        f.write_text(json.dumps(case))
        with pytest.raises(cases_mod.CaseError):
            cases_mod.load([str(f)])


def test_all_clouds_have_cases():
    assert {"gcp", "azure"} <= {c["cloud"] for c in BY.values()}
    wave1 = {c["service"] for c in BY.values() if c["cloud"] == "aws"}
    assert {"config", "acm", "macie2", "shield"} <= wave1
    gcp = {c["service"] for c in BY.values() if c["cloud"] == "gcp"}
    assert {"iam", "kms", "secretmanager", "cloud-armor"} <= gcp
    assert {"keyvault", "policy"} <= {c["service"] for c in BY.values() if c["cloud"] == "azure"}


# ---------------------------------------------------------------- safety (REST)
def test_rest_real_enabled_needs_that_clouds_creds():
    assert safety.real_enabled(True, GCP_ENV, "gcp") and not safety.real_enabled(True, GCP_ENV, "azure")
    assert safety.real_enabled(True, AZ_ENV, "azure") and not safety.real_enabled(True, {"VYOMI_DIFF_REAL": "1"}, "gcp")


def test_every_rest_case_passes_static_safety_with_extra_env():
    env = {"VYOMI_DIFF_ALLOW_PERMANENT": "1", "VYOMI_DIFF_ALLOW_ACCOUNT_WIDE": "1"}
    for c in BY.values():
        if c["cloud"] == "aws" or (c.get("real") or {}).get("skip"):
            continue
        (safety.validate_case_for_real if c["cloud"] == "aws" else safety.validate_rest_case_for_real)(c, env)


def test_kms_needs_permanent_opt_in():
    with pytest.raises(safety.SafetyError, match="PERMANENT"):
        safety.validate_rest_case_for_real(BY["gcp-kms-encrypt-decrypt"], {})


def test_shield_advanced_is_never_runnable_on_real():
    with pytest.raises(safety.SafetyError, match="3000|skip"):
        safety.validate_case_for_real(BY["aws-shield-advanced-lifecycle"], {"VYOMI_DIFF_ALLOW_ACCOUNT_WIDE": "1"})
    assert ("shield", "CreateSubscription") not in safety.WRITE_ALLOWLIST
    with pytest.raises(safety.SafetyError, match="allowlist"):
        safety.check_op("shield", "CreateSubscription", "lifecycle", False, {})


def test_wave1_aws_cases_pass_static_safety():
    env = {"VYOMI_DIFF_ALLOW_ACCOUNT_WIDE": "1"}
    for cid in ("aws-config-rule-compliance", "aws-config-rule-invalid-source", "aws-acm-request-describe", "aws-macie-custom-identifier-test", "aws-shield-subscription-state"):
        safety.validate_case_for_real(BY[cid], env)
    with pytest.raises(safety.SafetyError, match="account-wide"):
        safety.validate_case_for_real(BY["aws-macie-custom-identifier-test"], {})


def _gcp(steps, mode="lifecycle"):
    return {"id": "t", "cloud": "gcp", "service": "s", "real_host": "h", "real": {"mode": mode}, "steps": steps}


def test_rest_unlisted_writes_and_unprefixed_names_refused():
    with pytest.raises(safety.SafetyError, match="allowlist"):
        safety.validate_rest_case_for_real(_gcp([{"op": "x", "method": "DELETE", "path": "/v1/projects/p/secrets/prod-secret"}]), {})
    with pytest.raises(safety.SafetyError, match="vyomi-diff-"):
        safety.validate_rest_case_for_real(_gcp([{"op": "x", "method": "POST", "path": "/v1/projects/p/secrets", "query": {"secretId": "prod"},
                                                  "cleanup": {"op": "d", "method": "DELETE", "path": "/v1/projects/p/secrets/vyomi-diff-x"}}]), {})
    with pytest.raises(safety.SafetyError, match="no cleanup"):
        safety.validate_rest_case_for_real(_gcp([{"op": "x", "method": "POST", "path": "/v1/projects/p/secrets", "query": {"secretId": "vyomi-diff-a"}}]), {})
    with pytest.raises(safety.SafetyError, match="lifecycle"):
        safety.check_rest(_gcp([]), {"method": "POST", "path": "/v1/projects/p/secrets", "query": {"secretId": "vyomi-diff-a"}}, "readonly", False, {})


def test_rest_delete_only_as_cleanup_and_reads_always_allowed():
    c = _gcp([])
    safety.check_rest(c, {"method": "GET", "path": "/anything"}, "readonly", False, {})
    safety.check_rest(c, {"method": "POST", "path": "/v1/projects/p:testIamPermissions", "params": {}}, "readonly", False, {})
    d = {"method": "DELETE", "path": "/v1/projects/p/secrets/vyomi-diff-a"}
    with pytest.raises(safety.SafetyError, match="cleanup"):
        safety.check_rest(c, d, "lifecycle", False, {})
    safety.check_rest(c, d, "lifecycle", True, {})


def test_azure_data_plane_vault_must_be_prefixed():
    c = {"id": "t", "cloud": "azure", "service": "s", "steps": []}
    ok = {"method": "PUT", "path": "/secrets/vyomi-diff-s1", "vault": "vyomi-diff-kv-1", "data_plane": "keyvault", "params": {"value": "A"}}
    safety.check_rest(c, ok, "lifecycle", False, {})
    with pytest.raises(safety.SafetyError, match="vyomi-diff-"):
        safety.check_rest(c, dict(ok, vault="prod-vault"), "lifecycle", False, {})


# ---------------------------------------------------------------- executor
def test_gcp_secret_case_runs_on_fake_and_cleans_up(rest):
    url, h = rest
    case = BY["gcp-secretmanager-lifecycle"]
    client = RestClient("gcp", url, "tok", {"project": "p", "run": "abc123"})
    r = runner.run_case(case, client, "vyomi")
    assert not r["aborted"], r
    assert all(not s["expect_failures"] for s in r["steps"]), r["steps"]
    assert not h.state["secrets"], "cleanup must delete the secret"
    assert all(x[2] == "Bearer tok" for x in h.log)


def test_azure_keyvault_step_url_forms():
    c = BY["azure-keyvault-secret-lifecycle"]
    st = {"method": "PUT", "path": "/secrets/vyomi-diff-s1", "data_plane": "keyvault", "vault": "vyomi-diff-kv-1", "query": {"api-version": "7.4"}}
    u, h = RestClient("azure", "http://127.0.0.1:9", "t").url_for(c, st)
    assert u == "http://127.0.0.1:9/secrets/vyomi-diff-s1?api-version=7.4" and h["Host"] == "vyomi-diff-kv-1.vault.azure.net"
    u, h = RestClient("azure", "http://127.0.0.1:9", "t", kv_mode="path").url_for(c, st)
    assert u.startswith("http://127.0.0.1:9/azure-data/keyvault/vyomi-diff-kv-1/secrets/") and "Host" not in h
    u, _ = RestClient("azure", "", "t", real=True).url_for(c, st)
    assert u.startswith("https://vyomi-diff-kv-1.vault.azure.net/secrets/")
    u, _ = RestClient("azure", "", "t", real=True).url_for(c, {"method": "GET", "path": "/subscriptions/s", "query": {}})
    assert u == "https://management.azure.com/subscriptions/s"
    u, _ = RestClient("gcp", "", "t", real=True).url_for(c | {"real_host": "secretmanager.googleapis.com"}, {"method": "GET", "path": "/v1/x"}) if hasattr(dict, "__or__") else ("https://secretmanager.googleapis.com/v1/x", {})
    assert u == "https://secretmanager.googleapis.com/v1/x"


def test_rest_error_parsing_gcp_and_azure():
    r = RestClient._parse(404, json.dumps({"error": {"code": 404, "status": "NOT_FOUND", "message": "m"}}), {})
    assert (r.status, r.code, r.message) == (404, "NOT_FOUND", "m")
    r = RestClient._parse(404, json.dumps({"error": {"code": "SecretNotFound", "message": "m"}}), {})
    assert r.code == "SecretNotFound"
    r = RestClient._parse(500, "boom", {"x-ms-error-code": "Weird"})
    assert r.code == "Weird"


def test_real_rest_diff_faithful_grades_a_and_drift_grades_b():
    for drift, want in ((False, "A"), (True, "B")):
        vs, vh = serve()
        rs, rh = serve(drift=drift)
        try:
            env = dict(GCP_ENV)
            case = BY["gcp-secretmanager-lifecycle"]
            rep = cli.run([case], "http://127.0.0.1:%d" % vs.server_port, True, env=env,
                          real_client_factory=lambda c, e: RestClient("gcp", "http://127.0.0.1:%d" % rs.server_port, "t", {"project": "real-proj", "run": "zzz999"}),
                          account_checkers={"gcp": lambda e: "real-proj"})
            r = rep["results"][0]
            assert r["real"] == "ran" and r["suggested_grade"] == want, r
            assert not rh.state["secrets"] and not vh.state["secrets"]
            assert rep["service_grades"][0]["grade"] == want
        finally:
            vs.shutdown()
            rs.shutdown()


def test_vyomi_only_steps_are_skipped_on_real_and_never_sent(rest):
    url, h = rest
    case = {"id": "vo", "cloud": "gcp", "service": "iam", "real_host": "h", "steps": [
        {"op": "a", "allow_error": True, "method": "POST", "path": "/v1/projects/p:testIamPermissions", "params": {}},
        {"op": "ext", "vyomi_only": True, "method": "POST", "path": "/v1/projects/p/anything/evaluate", "params": {}}]}
    r = runner.run_case(case, RestClient("gcp", url, "t", {}), "real", {})
    assert r["steps"][1].get("skipped") and not any("evaluate" in x[1] for x in h.log)
    v = runner.run_case(case, RestClient("gcp", url, "t", {}), "vyomi", {})
    assert not v["steps"][1].get("skipped") and any("evaluate" in x[1] for x in h.log)
    rep = compare.compare_case(case, v, r)
    assert any("Vyomi only" in n for n in rep["notes"])


def test_real_refuses_when_account_check_fails():
    def boom(e):
        raise safety.SafetyError("wrong project")
    srv, _ = serve()
    try:
        rep = cli.run([BY["gcp-secretmanager-lifecycle"]], "http://127.0.0.1:%d" % srv.server_port, True, env=GCP_ENV, account_checkers={"gcp": boom})
        assert "REFUSED" in rep["meta"]["real"] and rep["results"][0]["real"] == "not-run"
    finally:
        srv.shutdown()


def test_runs_last_cases_execute_after_others(rest):
    url, h = rest
    a = {"id": "a", "cloud": "gcp", "service": "s", "real_host": "h", "runs_last": True, "steps": [{"op": "x", "method": "GET", "path": "/first-a"}]}
    b = {"id": "b", "cloud": "gcp", "service": "s", "real_host": "h", "steps": [{"op": "x", "method": "GET", "path": "/second-b"}]}
    cli.run([a, b], url, False, env={})
    paths = [x[1] for x in h.log]
    assert paths.index("/second-b") < paths.index("/first-a")


# ---------------------------------------------------------------- per-service grades
def _res(cid, svc, ok=True, real="not-run", grade="unverified", ceiling=None, cloud="aws"):
    return {"id": cid, "service": svc, "cloud": cloud, "vyomi_ok": ok, "real": real, "suggested_grade": grade, "ceiling": ceiling, "diffs": [], "notes": [], "vyomi_problems": []}


def test_service_grades_worst_real_case_wins_and_unverified_is_explicit():
    g = {(x["cloud"], x["service"]): x for x in report.service_grades([
        _res("a", "kms", real="ran", grade="A"), _res("b", "kms", real="ran", grade="B"),
        _res("c", "iam", ok=True), _res("d", "guardduty", ceiling="C"), _res("e", "config", ok=False, grade="D?"),
        _res("f", "sm", real="ran", grade="A"), _res("g", "sm", real="refused")])}
    assert g[("aws", "kms")]["grade"] == "B" and "real-cloud run of all 2" in g[("aws", "kms")]["basis"]
    assert g[("aws", "iam")]["grade"] == "unverified" and "real-account run is needed" in g[("aws", "iam")]["basis"]
    assert "ceiling is C" in g[("aws", "guardduty")]["basis"]
    assert g[("aws", "config")]["grade"] == "D?"
    assert g[("aws", "sm")]["grade"] == "A" and "1 of 2" in g[("aws", "sm")]["basis"]


def test_markdown_has_service_grade_section():
    rep = report.build([_res("a", "kms")], {"endpoint": "x", "real": "off"})
    md = report.to_markdown(rep)
    assert "## Per-service grade suggestions" in md and "| aws | kms |" in md
