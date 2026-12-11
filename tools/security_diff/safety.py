"""Real-cloud safety: strictly opt-in, read-only by default, hard allowlist of the only mutating calls ever allowed.

Rules enforced BEFORE any real request is sent (violation => the whole case is refused for the real side, nothing is sent):
  1. Real mode needs the --real flag AND VYOMI_DIFF_REAL=1 AND VYOMI_DIFF_REAL_AWS_ACCESS_KEY_ID/SECRET_ACCESS_KEY.
  2. A call whose operation starts with a read verb (Get/List/Describe/Simulate/...) is allowed.
  3. Any other call must be in WRITE_ALLOWLIST (service, op) AND the case must declare real.mode == "lifecycle".
  4. Every allowlisted create must have a cleanup step; every delete is allowed only as a registered cleanup of a resource this run created.
  5. Names given to created resources must start with the NAME_PREFIX.
  6. Account-wide toggles (ACCOUNT_WIDE) additionally need VYOMI_DIFF_ALLOW_ACCOUNT_WIDE=1.
"""
from __future__ import annotations

import os

READ_VERBS = ("Get", "List", "Describe", "Simulate", "BatchGet", "Lookup", "Batch" + "Describe", "Check", "Validate", "Verify", "Search")
NAME_PREFIX = "vyomi-diff-"

CREATES = {("kms", "CreateKey"), ("kms", "CreateAlias"), ("secretsmanager", "CreateSecret"),
           ("guardduty", "CreateDetector"), ("securityhub", "EnableSecurityHub")}
DELETES = {("kms", "ScheduleKeyDeletion"), ("kms", "DeleteAlias"), ("secretsmanager", "DeleteSecret"),
           ("guardduty", "DeleteDetector"), ("securityhub", "DisableSecurityHub")}
# non-destructive data-plane calls on resources created by this run
USES = {("kms", "Encrypt"), ("kms", "Decrypt"), ("kms", "GenerateDataKey"), ("kms", "DisableKey"), ("kms", "EnableKey"),
        ("secretsmanager", "PutSecretValue"), ("secretsmanager", "TagResource"), ("kms", "TagResource")}
WRITE_ALLOWLIST = CREATES | DELETES | USES
ACCOUNT_WIDE = {("guardduty", "CreateDetector"), ("guardduty", "DeleteDetector"), ("securityhub", "EnableSecurityHub"),
                ("securityhub", "DisableSecurityHub")}
NAME_FIELDS = {("kms", "CreateAlias"): "AliasName", ("secretsmanager", "CreateSecret"): "Name"}


class SafetyError(Exception):
    pass


def is_read(op: str) -> bool:
    return op.startswith(READ_VERBS)


def real_enabled(flag: bool, env=None) -> bool:
    env = os.environ if env is None else env
    return bool(flag and env.get("VYOMI_DIFF_REAL") == "1" and env.get("VYOMI_DIFF_REAL_AWS_ACCESS_KEY_ID")
                and env.get("VYOMI_DIFF_REAL_AWS_SECRET_ACCESS_KEY"))


def check_op(service: str, op: str, mode: str, in_cleanup: bool, env=None) -> None:
    env = os.environ if env is None else env
    if is_read(op):
        return
    key = (service, op)
    if key not in WRITE_ALLOWLIST:
        raise SafetyError("%s.%s is not in the real-cloud write allowlist" % key)
    if mode != "lifecycle":
        raise SafetyError("%s.%s mutates; case real.mode must be 'lifecycle'" % key)
    if key in DELETES and not in_cleanup:
        raise SafetyError("%s.%s is a delete; allowed only as a cleanup of a resource this run created" % key)
    if key in ACCOUNT_WIDE and env.get("VYOMI_DIFF_ALLOW_ACCOUNT_WIDE") != "1":
        raise SafetyError("%s.%s is account-wide; set VYOMI_DIFF_ALLOW_ACCOUNT_WIDE=1 to allow" % key)


def validate_case_for_real(case: dict, env=None) -> None:
    """Static check of a whole case. Raises SafetyError; nothing has been sent yet."""
    svc, mode = case["service"], (case.get("real") or {}).get("mode", "readonly")
    if (case.get("real") or {}).get("skip"):
        raise SafetyError("case marked real.skip")
    for st in case["steps"]:
        check_op(svc, st.get("op", ""), mode, False, env)
        key = (svc, st.get("op", ""))
        if key in CREATES:
            if not st.get("cleanup"):
                raise SafetyError("%s.%s creates but has no cleanup" % key)
            nf = NAME_FIELDS.get(key)
            if nf:
                val = str((st.get("params") or {}).get(nf, ""))
                if not (val.startswith(NAME_PREFIX) or val.startswith("alias/" + NAME_PREFIX)):
                    raise SafetyError("%s.%s %s must start with %r" % (key + (nf, NAME_PREFIX)))
        if st.get("cleanup"):
            check_op(svc, st["cleanup"].get("op", ""), mode, True, env)
            if (svc, st["cleanup"]["op"]) not in DELETES:
                raise SafetyError("cleanup op %s.%s is not an allowlisted delete" % (svc, st["cleanup"]["op"]))
