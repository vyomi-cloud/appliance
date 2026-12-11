"""CLI:  python3 -m tools.security_diff [--cases DIR|FILE ...] [--vyomi-endpoint URL] [--real] [--out report.json] [--md report.md]

Vyomi creds: AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY (default test/test). Real cloud (opt-in, see safety.py):
--real + VYOMI_DIFF_REAL=1 + VYOMI_DIFF_REAL_AWS_ACCESS_KEY_ID / _SECRET_ACCESS_KEY [/ _SESSION_TOKEN] [/ _REGION]
GCP: VYOMI_DIFF_REAL_GCP_TOKEN (gcloud auth print-access-token) + VYOMI_DIFF_REAL_GCP_PROJECT; Azure: VYOMI_DIFF_REAL_AZURE_TOKEN
(az account get-access-token --query accessToken -o tsv) + VYOMI_DIFF_REAL_AZURE_SUBSCRIPTION. VYOMI_DIFF_ALLOW_PERMANENT=1 allows GCP KMS key rings (cannot be deleted).
Vyomi side: VYOMI_DIFF_GCP_PROJECT (default nano-project), VYOMI_DIFF_AZURE_SUBSCRIPTION, VYOMI_DIFF_AZURE_KV_MODE=host|path.
[+ VYOMI_DIFF_REAL_EXPECT_ACCOUNT to pin the account id, VYOMI_DIFF_ALLOW_ACCOUNT_WIDE=1 for GuardDuty/Security Hub toggles].
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import uuid

from . import cases as cases_mod, compare, report, runner, safety
from .awsclient import AwsClient
from .restclient import RestClient, check_real_azure, check_real_gcp

HERE = os.path.dirname(os.path.abspath(__file__))


def new_run_id():
    return uuid.uuid4().hex[:6]


def vyomi_ctx(cloud, env, run_id):
    ctx = {"run": run_id}
    if cloud == "gcp":
        ctx["project"] = env.get("VYOMI_DIFF_GCP_PROJECT", "nano-project")
    if cloud == "azure":
        ctx["subscription"] = env.get("VYOMI_DIFF_AZURE_SUBSCRIPTION", "00000000-0000-0000-0000-cloudlearn01")
        ctx["tenant"] = env.get("VYOMI_DIFF_AZURE_TENANT", "00000000-0000-0000-0000-000000000000")
        ctx["object_id"] = env.get("VYOMI_DIFF_AZURE_OBJECT_ID", "00000000-0000-0000-0000-000000000001")
    return ctx


def real_ctx(cloud, env, run_id):
    ctx = {"run": run_id}
    if cloud == "gcp":
        ctx["project"] = env["VYOMI_DIFF_REAL_GCP_PROJECT"]
    if cloud == "azure":
        ctx["subscription"] = env["VYOMI_DIFF_REAL_AZURE_SUBSCRIPTION"]
        ctx["tenant"] = env.get("VYOMI_DIFF_REAL_AZURE_TENANT", "")
        ctx["object_id"] = env.get("VYOMI_DIFF_REAL_AZURE_OBJECT_ID", "")
    return ctx


def real_client(case, env, run_id=None):
    run_id = run_id or new_run_id()
    cloud = case["cloud"]
    if cloud == "gcp":
        return RestClient("gcp", "", env["VYOMI_DIFF_REAL_GCP_TOKEN"], real_ctx(cloud, env, run_id), real=True)
    if cloud == "azure":
        return RestClient("azure", "", env["VYOMI_DIFF_REAL_AZURE_TOKEN"], real_ctx(cloud, env, run_id), real=True)
    region = env.get("VYOMI_DIFF_REAL_REGION", "us-east-1")
    svc = case.get("endpoint_prefix", case["signing_name"])
    host = case.get("real_host") or ("%s.amazonaws.com" % svc if case.get("global") else "%s.%s.amazonaws.com" % (svc, region))
    return AwsClient("https://" + host, env["VYOMI_DIFF_REAL_AWS_ACCESS_KEY_ID"], env["VYOMI_DIFF_REAL_AWS_SECRET_ACCESS_KEY"],
                     "us-east-1" if case.get("global") else region, env.get("VYOMI_DIFF_REAL_AWS_SESSION_TOKEN", ""), ctx=real_ctx("aws", env, run_id))


def check_real_account(env, opener=None):
    """Read-only sts:GetCallerIdentity; honours VYOMI_DIFF_REAL_EXPECT_ACCOUNT. Returns account id or raises SafetyError."""
    c = AwsClient("https://sts.amazonaws.com", env["VYOMI_DIFF_REAL_AWS_ACCESS_KEY_ID"], env["VYOMI_DIFF_REAL_AWS_SECRET_ACCESS_KEY"],
                  "us-east-1", env.get("VYOMI_DIFF_REAL_AWS_SESSION_TOKEN", ""), opener=opener)
    r = c.call({"signing_name": "sts", "protocol": "query", "api_version": "2011-06-15"}, {"op": "GetCallerIdentity"})
    acct = (r.body or {}).get("Account") if isinstance(r.body, dict) else None
    if not acct:
        raise safety.SafetyError("could not verify real account via sts:GetCallerIdentity (%s %s)" % (r.status, r.code))
    want = env.get("VYOMI_DIFF_REAL_EXPECT_ACCOUNT")
    if want and want != acct:
        raise safety.SafetyError("real account %s != VYOMI_DIFF_REAL_EXPECT_ACCOUNT %s" % (acct, want))
    return acct


def run(case_list, endpoint, use_real, env=None, vyomi_client_factory=None, real_client_factory=None, account_checker=None,
        account_checkers=None):
    """account_checker: AWS (back-compat); account_checkers: {'gcp': fn, 'azure': fn} overrides for tests."""
    env = os.environ if env is None else env
    run_id = new_run_id()
    kv_mode = env.get("VYOMI_DIFF_AZURE_KV_MODE", "host")

    def default_vyomi(c):
        if c["cloud"] == "aws":
            return AwsClient(endpoint, env.get("AWS_ACCESS_KEY_ID", "test"), env.get("AWS_SECRET_ACCESS_KEY", "test"),
                             env.get("AWS_REGION", "us-east-1"), ctx=vyomi_ctx("aws", env, run_id))
        return RestClient(c["cloud"], endpoint, env.get("VYOMI_DIFF_VYOMI_TOKEN", "vyomi-diff-token"), vyomi_ctx(c["cloud"], env, run_id), kv_mode=kv_mode)

    vy_client = vyomi_client_factory or default_vyomi
    checkers = {"aws": account_checker or check_real_account, "gcp": check_real_gcp, "azure": check_real_azure}
    checkers.update(account_checkers or {})
    clouds = sorted({c["cloud"] for c in case_list})
    real_on, meta = {}, {"endpoint": endpoint, "real": "off", "run_id": run_id}
    notes = []
    for cl in clouds:
        real_on[cl] = safety.real_enabled(use_real, env, cl)
        if use_real and not real_on[cl]:
            notes.append("%s: requested but NOT enabled (needs VYOMI_DIFF_REAL=1 and that cloud's real creds); ran Vyomi only" % cl)
        if real_on[cl]:
            try:
                acct = checkers[cl](env)
                notes.append("account %s" % acct if clouds == ["aws"] else "%s: account %s" % (cl, acct))
            except safety.SafetyError as e:
                real_on[cl] = False
                notes.append("%s: real side REFUSED: %s" % (cl, e))
    if notes:
        meta["real"] = "; ".join(notes)
    results = []
    for c in sorted(case_list, key=lambda c: bool(c.get("runs_last"))):   # stable: cases that leave Vyomi state behind go last
        vy = runner.run_case(c, vy_client(c), "vyomi", env)
        rl = runner.run_case(c, (real_client_factory or real_client)(c, env), "real", env) if real_on.get(c["cloud"]) else None
        results.append(compare.compare_case(c, vy, rl))
    return report.build(results, meta)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="security_diff")
    ap.add_argument("--cases", nargs="*", default=[os.path.join(HERE, "cases")])
    ap.add_argument("--vyomi-endpoint", default=os.environ.get("VYOMI_ENDPOINT", "http://localhost:9000"))
    ap.add_argument("--real", action="store_true", help="also run on a real non-prod account (needs VYOMI_DIFF_REAL=1 + creds)")
    ap.add_argument("--out"), ap.add_argument("--md")
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--template", help="markdown template file (string.Template: $generated $endpoint $real $summary $service_grades $cases $details)")
    a = ap.parse_args(argv)
    cl = cases_mod.load(a.cases)
    if a.only:
        cl = [c for c in cl if c["id"] in a.only]
    rep = run(cl, a.vyomi_endpoint, a.real)
    if a.out:
        with open(a.out, "w") as f:
            json.dump(rep, f, indent=2)
    md = report.to_markdown(rep, open(a.template).read() if a.template else None)
    if a.md:
        with open(a.md, "w") as f:
            f.write(md)
    sys.stdout.write(md)
    return 0 if rep["summary"]["vyomi_ok"] == rep["summary"]["cases"] else 1


if __name__ == "__main__":
    sys.exit(main())
