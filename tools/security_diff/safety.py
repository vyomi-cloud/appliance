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

READ_VERBS = ("Get", "List", "Describe", "Simulate", "BatchGet", "Lookup", "Batch" + "Describe", "Check", "Validate", "Verify", "Search", "Test")
NAME_PREFIX = "vyomi-diff-"

CREATES = {("kms", "CreateKey"), ("kms", "CreateAlias"), ("secretsmanager", "CreateSecret"),
           ("guardduty", "CreateDetector"), ("securityhub", "EnableSecurityHub"),
           ("config", "PutConfigRule"), ("acm", "RequestCertificate"),
           ("macie2", "EnableMacie"), ("macie2", "CreateCustomDataIdentifier")}
DELETES = {("kms", "ScheduleKeyDeletion"), ("kms", "DeleteAlias"), ("secretsmanager", "DeleteSecret"),
           ("guardduty", "DeleteDetector"), ("securityhub", "DisableSecurityHub"),
           ("config", "DeleteConfigRule"), ("acm", "DeleteCertificate"),
           ("macie2", "DisableMacie"), ("macie2", "DeleteCustomDataIdentifier")}
# NEVER allowlisted, on purpose: ("shield", "CreateSubscription") = Shield Advanced, USD 3000/month with a 1-year commitment.
# non-destructive data-plane calls on resources created by this run
USES = {("kms", "Encrypt"), ("kms", "Decrypt"), ("kms", "GenerateDataKey"), ("kms", "DisableKey"), ("kms", "EnableKey"),
        ("secretsmanager", "PutSecretValue"), ("secretsmanager", "TagResource"), ("kms", "TagResource"),
        ("config", "StartConfigRulesEvaluation")}
WRITE_ALLOWLIST = CREATES | DELETES | USES
ACCOUNT_WIDE = {("guardduty", "CreateDetector"), ("guardduty", "DeleteDetector"), ("securityhub", "EnableSecurityHub"),
                ("securityhub", "DisableSecurityHub"), ("macie2", "EnableMacie"), ("macie2", "DisableMacie")}
NAME_FIELDS = {("kms", "CreateAlias"): "$.AliasName", ("secretsmanager", "CreateSecret"): "$.Name",
               ("config", "PutConfigRule"): "$.ConfigRule.ConfigRuleName", ("acm", "RequestCertificate"): "$.DomainName",
               ("macie2", "CreateCustomDataIdentifier"): "$.name"}


class SafetyError(Exception):
    pass


def is_read(op: str) -> bool:
    return op.startswith(READ_VERBS)


def real_enabled(flag: bool, env=None, cloud: str = "aws") -> bool:
    """--real + VYOMI_DIFF_REAL=1 + that cloud's creds (aws: key pair; gcp: token + project; azure: token + subscription)."""
    env = os.environ if env is None else env
    if not (flag and env.get("VYOMI_DIFF_REAL") == "1"):
        return False
    need = {"aws": ("VYOMI_DIFF_REAL_AWS_ACCESS_KEY_ID", "VYOMI_DIFF_REAL_AWS_SECRET_ACCESS_KEY"),
            "gcp": ("VYOMI_DIFF_REAL_GCP_TOKEN", "VYOMI_DIFF_REAL_GCP_PROJECT"),
            "azure": ("VYOMI_DIFF_REAL_AZURE_TOKEN", "VYOMI_DIFF_REAL_AZURE_SUBSCRIPTION")}[cloud]
    return all(env.get(k) for k in need)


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
                from . import paths as _p
                val = str(_p.first(st.get("params") or {}, nf, ""))
                if not (val.startswith(NAME_PREFIX) or val.startswith("alias/" + NAME_PREFIX)):
                    raise SafetyError("%s.%s %s must start with %r" % (key + (nf, NAME_PREFIX)))
        if st.get("cleanup"):
            check_op(svc, st["cleanup"].get("op", ""), mode, True, env)
            if (svc, st["cleanup"]["op"]) not in DELETES:
                raise SafetyError("cleanup op %s.%s is not an allowlisted delete" % (svc, st["cleanup"]["op"]))


# ---- GCP / Azure REST: allowlist of (cloud, method, path regex). Everything else that is not GET/HEAD is refused. ----
# kind: create | use | delete | read (a POST that only reads) ; perm = leaves a resource that cannot be deleted (needs ALLOW_PERMANENT)
import re as _re

_P = r"vyomi-diff-[A-Za-z0-9-]+"
REST_ALLOW = [
    # GCP Secret Manager
    ("gcp", "POST", r"^/v1/projects/[^/]+/secrets$", "create", False),
    ("gcp", "POST", r"^/v1/projects/[^/]+/secrets/%s:addVersion$" % _P, "use", False),
    ("gcp", "POST", r"^/v1/projects/[^/]+/secrets/%s/versions/[^/:]+:access$" % _P, "use", False),
    ("gcp", "DELETE", r"^/v1/projects/[^/]+/secrets/%s$" % _P, "delete", False),
    # GCP KMS (key rings and keys can never be deleted, only their versions destroyed)
    ("gcp", "POST", r"^/v1/projects/[^/]+/locations/[^/]+/keyRings$", "create", True),
    ("gcp", "POST", r"^/v1/projects/[^/]+/locations/[^/]+/keyRings/%s/cryptoKeys$" % _P, "create", True),
    ("gcp", "POST", r"^/v1/projects/[^/]+/locations/[^/]+/keyRings/%s/cryptoKeys/[^/:]+:(encrypt|decrypt)$" % _P, "use", False),
    ("gcp", "POST", r"^/v1/projects/[^/]+/locations/[^/]+/keyRings/%s/cryptoKeys/[^/]+/cryptoKeyVersions/[^/:]+:destroy$" % _P, "delete", False),
    # GCP Cloud Armor (compute securityPolicies)
    ("gcp", "POST", r"^/compute/v1/projects/[^/]+/global/securityPolicies$", "create", False),
    ("gcp", "POST", r"^/compute/v1/projects/[^/]+/global/securityPolicies/%s/(addRule|patchRule|removeRule)$" % _P, "use", False),
    ("gcp", "DELETE", r"^/compute/v1/projects/[^/]+/global/securityPolicies/%s$" % _P, "delete", False),
    # GCP IAM evaluation: POST but read-only
    ("gcp", "POST", r"^/v1/projects/[^/]+:(testIamPermissions|getIamPolicy)$", "read", False),
    ("gcp", "POST", r"^/v1/projects/[^/]+/serviceAccounts/[^/:]+:testIamPermissions$", "read", False),
    # Azure ARM
    ("azure", "PUT", r"^/subscriptions/[^/]+/resourceGroups/%s$" % _P, "create", False),
    ("azure", "DELETE", r"^/subscriptions/[^/]+/resourceGroups/%s$" % _P, "delete", False),
    ("azure", "PUT", r"^/subscriptions/[^/]+/resourceGroups/%s/providers/Microsoft\.KeyVault/vaults/%s$" % (_P, _P), "create", False),
    ("azure", "DELETE", r"^/subscriptions/[^/]+/resourceGroups/%s/providers/Microsoft\.KeyVault/vaults/%s$" % (_P, _P), "delete", False),
    ("azure", "PUT", r"^/subscriptions/[^/]+/(resourceGroups/%s/)?providers/Microsoft\.Authorization/policy(Definitions|Assignments)/%s$" % (_P, _P), "create", False),
    ("azure", "DELETE", r"^/subscriptions/[^/]+/(resourceGroups/%s/)?providers/Microsoft\.Authorization/policy(Definitions|Assignments)/%s$" % (_P, _P), "delete", False),
    ("azure", "POST", r"^/subscriptions/[^/]+/(resourceGroups/[^/]+/)?providers/Microsoft\.PolicyInsights/policyStates/latest/queryResults$", "read", False),
    # Azure Key Vault data plane (vault host must be vyomi-diff-*)
    ("azure", "PUT", r"^/secrets/%s$" % _P, "use", False),
    ("azure", "DELETE", r"^/secrets/%s$" % _P, "delete", False),
]
REST_ACCOUNT_WIDE_NOTE = "none: every REST create is name-prefixed and cleaned up"


def _hay(st: dict) -> str:
    import json as _j
    return "%s %s %s %s" % (st.get("path", ""), _j.dumps(st.get("query") or {}, sort_keys=True), _j.dumps(st.get("params") or {}, sort_keys=True), st.get("vault", ""))


def rest_match(cloud: str, method: str, path: str):
    for c, m, rx, kind, perm in REST_ALLOW:
        if c == cloud and m == method.upper() and _re.match(rx, path):
            return kind, perm
    return None


def check_rest(case: dict, st: dict, mode: str, in_cleanup: bool, env=None) -> None:
    """Gate for one GCP/Azure REST step on the REAL side. Raises SafetyError before anything is sent."""
    env = os.environ if env is None else env
    cloud, method, path = case["cloud"], st.get("method", "GET").upper(), st.get("path", "")
    if st.get("data_plane") and path and not path.startswith("/"):
        raise SafetyError("path must start with /")
    if method in ("GET", "HEAD"):
        return
    hit = rest_match(cloud, method, path.split("?", 1)[0])
    if not hit:
        raise SafetyError("%s %s is not in the real-cloud %s write allowlist" % (method, path, cloud))
    kind, perm = hit
    if kind != "read":
        if st.get("vault") and not str(st["vault"]).startswith(NAME_PREFIX):
            raise SafetyError("%s %s: vault %r must start with %r" % (method, path, st["vault"], NAME_PREFIX))
        if mode != "lifecycle":
            raise SafetyError("%s %s mutates; case real.mode must be 'lifecycle'" % (method, path))
        if NAME_PREFIX not in _hay(st):
            raise SafetyError("%s %s: created/used names must contain %r" % (method, path, NAME_PREFIX))
    if kind == "delete" and not in_cleanup:
        raise SafetyError("%s %s is a delete; allowed only as a cleanup of a resource this run created" % (method, path))
    if perm and env.get("VYOMI_DIFF_ALLOW_PERMANENT") != "1":
        raise SafetyError("%s %s leaves a resource that cannot be deleted; set VYOMI_DIFF_ALLOW_PERMANENT=1" % (method, path))


def validate_rest_case_for_real(case: dict, env=None) -> None:
    import json as _j
    mode = (case.get("real") or {}).get("mode", "readonly")
    if (case.get("real") or {}).get("skip"):
        raise SafetyError("case marked real.skip: %s" % (case["real"].get("reason") or ""))
    # templates still hold {var} placeholders at this point; give them a harmless value so the allowlist regexes can match
    steps = _j.loads(_re.sub(r"\{[A-Za-z_]+\}", "x1", _j.dumps(case["steps"])))
    for st in steps:
        if st.get("vyomi_only"):
            continue
        check_rest(case, st, mode, False, env)
        hit = rest_match(case["cloud"], st.get("method", "GET"), st.get("path", "").split("?", 1)[0]) if st.get("method", "GET").upper() not in ("GET", "HEAD") else None
        if hit and hit[0] == "create" and not hit[1] and not st.get("cleanup"):
            raise SafetyError("%s %s creates but has no cleanup" % (st.get("method"), st.get("path")))
        if st.get("cleanup"):
            c = st["cleanup"]
            check_rest(case, c, mode, True, env)
            h2 = rest_match(case["cloud"], c.get("method", "GET"), c.get("path", "").split("?", 1)[0])
            if not h2 or h2[0] != "delete":
                raise SafetyError("cleanup %s %s is not an allowlisted delete" % (c.get("method"), c.get("path")))
