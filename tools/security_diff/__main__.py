"""CLI:  python3 -m tools.security_diff [--cases DIR|FILE ...] [--vyomi-endpoint URL] [--real] [--out report.json] [--md report.md]

Vyomi creds: AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY (default test/test). Real cloud (opt-in, see safety.py):
--real + VYOMI_DIFF_REAL=1 + VYOMI_DIFF_REAL_AWS_ACCESS_KEY_ID / _SECRET_ACCESS_KEY [/ _SESSION_TOKEN] [/ _REGION]
[+ VYOMI_DIFF_REAL_EXPECT_ACCOUNT to pin the account id, VYOMI_DIFF_ALLOW_ACCOUNT_WIDE=1 for GuardDuty/Security Hub toggles].
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from . import cases as cases_mod, compare, report, runner, safety
from .awsclient import AwsClient

HERE = os.path.dirname(os.path.abspath(__file__))


def real_client(case, env):
    region = env.get("VYOMI_DIFF_REAL_REGION", "us-east-1")
    svc = case.get("endpoint_prefix", case["signing_name"])
    host = case.get("real_host") or ("%s.amazonaws.com" % svc if case.get("global") else "%s.%s.amazonaws.com" % (svc, region))
    return AwsClient("https://" + host, env["VYOMI_DIFF_REAL_AWS_ACCESS_KEY_ID"], env["VYOMI_DIFF_REAL_AWS_SECRET_ACCESS_KEY"],
                     "us-east-1" if case.get("global") else region, env.get("VYOMI_DIFF_REAL_AWS_SESSION_TOKEN", ""))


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


def run(case_list, endpoint, use_real, env=None, vyomi_client_factory=None, real_client_factory=None, account_checker=None):
    env = os.environ if env is None else env
    vy_client = (vyomi_client_factory or (lambda c: AwsClient(endpoint, env.get("AWS_ACCESS_KEY_ID", "test"),
                                                              env.get("AWS_SECRET_ACCESS_KEY", "test"), env.get("AWS_REGION", "us-east-1"))))
    real_on = safety.real_enabled(use_real, env)
    meta = {"endpoint": endpoint, "real": "off"}
    if use_real and not real_on:
        meta["real"] = "requested but NOT enabled (needs VYOMI_DIFF_REAL=1 and real creds); ran Vyomi only"
    if real_on:
        meta["real"] = "account %s" % (account_checker or check_real_account)(env)
    results = []
    for c in case_list:
        if c["cloud"] != "aws":
            results.append({"id": c["id"], "service": c["service"], "cloud": c["cloud"], "description": c.get("description", ""), "vyomi_ok": False,
                            "vyomi_problems": ["executor for cloud %r not implemented yet" % c["cloud"]], "real": "not-run", "diffs": [], "notes": [],
                            "suggested_grade": None, "ceiling": None})
            continue
        vy = runner.run_case(c, vy_client(c), "vyomi", env)
        rl = runner.run_case(c, (real_client_factory or real_client)(c, env), "real", env) if real_on else None
        results.append(compare.compare_case(c, vy, rl))
    return report.build(results, meta)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="security_diff")
    ap.add_argument("--cases", nargs="*", default=[os.path.join(HERE, "cases")])
    ap.add_argument("--vyomi-endpoint", default=os.environ.get("VYOMI_ENDPOINT", "http://localhost:9000"))
    ap.add_argument("--real", action="store_true", help="also run on a real non-prod account (needs VYOMI_DIFF_REAL=1 + creds)")
    ap.add_argument("--out"), ap.add_argument("--md")
    ap.add_argument("--only", nargs="*")
    a = ap.parse_args(argv)
    cl = cases_mod.load(a.cases)
    if a.only:
        cl = [c for c in cl if c["id"] in a.only]
    rep = run(cl, a.vyomi_endpoint, a.real)
    if a.out:
        with open(a.out, "w") as f:
            json.dump(rep, f, indent=2)
    md = report.to_markdown(rep)
    if a.md:
        with open(a.md, "w") as f:
            f.write(md)
    sys.stdout.write(md)
    return 0 if rep["summary"]["vyomi_ok"] == rep["summary"]["cases"] else 1


if __name__ == "__main__":
    sys.exit(main())
