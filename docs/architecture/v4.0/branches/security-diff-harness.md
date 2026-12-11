# v4/security-diff-harness

Owner: security-layer session - Started: 2026-12-11 - Base: origin/v4-on-main (20a76de47) - Status: wave 2 done (ran live on Vyomi, GCP/Azure executors, wave-1 cases); real-account runs still pending owner approval

## Purpose
Step 1 of the security layer build order (see `branches/security-layer.md`): a differential test harness that runs the same declarative case on Vyomi and,
only when explicitly enabled, on a real non-production cloud account, normalizes volatile values, and reports differences with a suggested faithfulness
grade (A same result, B wire-faithful, C rules-only, D absent). Grades stay suggestions; a human confirms.

## Architecture
`tools/security_diff/` (stdlib only, Python 3.9+; YAML cases need PyYAML, JSON needs nothing):
- `cases.py` loads/validates cases (JSON or YAML, file or dir). A case = cloud, service, protocol (query | json | rest-json), steps. A step = op, params (`{var}` substitution),
  `capture` (var -> path), `observe` (paths compared across sides), `expect` (status / error / field values, always checked on Vyomi), optional `cleanup`.
- `sigv4.py`, `awsclient.py`: SigV4 + wire client for the three AWS protocols (no boto3 needed; XML and JSON responses parsed to one dict form).
- `runner.py`: runs one side; captures feed later steps; cleanups always run in reverse, even after failures.
- `normalize.py`: account ids in ARNs, UUIDs, 32-hex ids, ISO/epoch timestamps, secret ARN suffixes, regions, request ids, plus captured ids -> `<var>`; also a structural `shape`.
- `compare.py`: per-step diff (status, error code, observed values, response shape) and grade suggestion. Detection capabilities (`"detection": true`) are capped at C. No real run => "unverified", never A/B.
- `safety.py`: real-cloud guard (below). `report.py`: JSON + Markdown. `__main__.py`: CLI `python3 -m tools.security_diff --vyomi-endpoint http://localhost:9000 [--real] --out r.json --md r.md`.
- `cases/`: 23 cases. 10 AWS samples: IAM SimulateCustomPolicy (allow, explicit deny, implicit deny), KMS (key lifecycle + encrypt/decrypt, missing-key error), Secrets Manager (lifecycle, missing secret),
  GuardDuty detector, Security Hub (enable/describe, findings filter).
- Tests: `tests/test_security_diff.py` + `tests/test_security_diff_rest.py` (49 offline tests; an in-process fake AWS server plays Vyomi and the "real" cloud).

Real-cloud safety (all enforced before the first request of a case; violation refuses the real side, Vyomi still runs):
1. needs `--real` AND `VYOMI_DIFF_REAL=1` AND `VYOMI_DIFF_REAL_AWS_ACCESS_KEY_ID/_SECRET_ACCESS_KEY` (separate from the Vyomi `AWS_*` creds); `sts:GetCallerIdentity` runs first, pinned by `VYOMI_DIFF_REAL_EXPECT_ACCOUNT` if set.
2. Read verbs (Get/List/Describe/Simulate/...) allowed; every other call must be in a hard `WRITE_ALLOWLIST` and the case must declare `real.mode = "lifecycle"`.
3. Every create needs a cleanup; deletes are allowed only as cleanup of what this run created; created names must start `vyomi-diff-`.
4. Account-wide toggles (GuardDuty detector, Security Hub) also need `VYOMI_DIFF_ALLOW_ACCOUNT_WIDE=1`.

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Own tiny SigV4/wire client | boto3 | Not installed in the dev env; keeps the harness dependency-free and lets it speak raw wire for grade B |
| No real run => "unverified", not a grade | Grade from Vyomi expectations alone | A and B are claims about the real cloud; Vyomi-only runs cannot prove them |
| Hard allowlist + lifecycle opt-in + cleanup-only deletes | Trust case authors | A typo in a case must never touch a real resource |

## Open issues
- [x] Run the sample cases against a live Vyomi: done 2026-12-12 (see Wave 2)
- [ ] First real-account run needs a non-prod account and owner approval (owner: owner)
- [x] GCP and Azure executors: done 2026-12-12
- [ ] The cleanup of a real run that crashes the process hard (kill -9) is not recoverable by the harness; resources are prefixed `vyomi-diff-` for manual sweep

## Testing
`python3 -m pytest tests/test_security_diff.py` offline: all pass. NOT run: against a live Vyomi appliance, against any real cloud account, SigV4 against real AWS (only the documented signing-key vector is checked).

## Wave 2 (2026-12-12)
- `restclient.py`: GCP and Azure ARM executor (OAuth bearer, JSON). GCP real host from `case.real_host`; Azure ARM on management.azure.com, Key Vault data plane on `{vault}.vault.azure.net` (Vyomi: Host header, or `/azure-data/keyvault/{vault}` with `VYOMI_DIFF_AZURE_KV_MODE=path` for the Docker appliance). Template vars per side: `{run}` (6 hex, unique names), `{project}`, `{subscription}`, `{tenant}`, `{object_id}`.
- GCP/Azure real safety (`safety.REST_ALLOW`): GET/HEAD always; every other call must match a (cloud, method, path-regex) allowlist entry, case `real.mode = lifecycle`, name/vault contain `vyomi-diff-`, deletes only as cleanup of a create from this run, creates need a cleanup. GCP KMS key rings/keys cannot be deleted, so they need `VYOMI_DIFF_ALLOW_PERMANENT=1`. Real needs `--real` + `VYOMI_DIFF_REAL=1` + `VYOMI_DIFF_REAL_GCP_TOKEN/_PROJECT` or `VYOMI_DIFF_REAL_AZURE_TOKEN/_SUBSCRIPTION` (optional `_TENANT`, `_OBJECT_ID` for Key Vault access policy); the project/subscription is verified read-only first.
- `vyomi_only` steps (Vyomi extensions with no real equivalent: Cloud Armor evaluate, IAM member evaluation, Policy deny-effect probe) are skipped on the real side and noted. `runs_last` orders cases that leave Vyomi state behind (Shield Advanced).
- New cases: GCP Secret Manager, KMS, IAM testIamPermissions, Cloud Armor (policy rules, evaluate); Azure Key Vault, Policy; AWS wave-1: Config rule compliance + invalid source, ACM request/describe, Macie custom identifier, Shield state + Advanced lifecycle. Shield Advanced `CreateSubscription` (USD 3000/month, 1-year commitment) is deliberately not in the allowlist and the case is `real.skip`.
- `inproc_server.py`: stdlib HTTP shim over `AwsWireRouter` (`--repo DIR` serves another checkout's core). `run.sh test|inproc|live|real|cases`. `report.py` renders a `string.Template` (`--template FILE`) with a per-service grade table (grade only from real runs; else `unverified` + why).

### Live results (Vyomi only, no real account), 2026-12-12
- In-process router on this trunk (20a76de47): 15/23 expectations met. Fail (absent on trunk, exist only on unmerged wave-1 branches): ACM, Config x2, Macie, Shield x2, Cloud Armor x2.
- Wave-1 branch cores exported read-only to scratch and served by the shim: Config 2/2, ACM 1/1, Shield 2/2, Cloud Armor 2/2 pass; Macie 0/1 (see issues).
- Docker appliance (image `vyomi/appliance:tfstudio-local` with this trunk `core/ providers/ routes/ services/ server.py` mounted read-only, own container, port 9321, removed afterwards): 15/23. Same wave-1 gaps, plus Cloud Armor `POST /compute/v1/projects/{p}/global/securityPolicies` is 404 in Docker while the router serves it (Docker compute path lacks securityPolicies).
- Wrong expectations found and fixed: `absent` (D?) grade fired on expected 404s; ordering leak between Shield cases; none of the 10 wave-1 AWS samples needed changes (10/10 pass live). Vyomi fidelity notes: SimulateCustomPolicy omits `EvalResourceName` when no resource is given (real AWS returns `*`); Security Hub findings filter case only sees an empty list.

## Open issues (wave 2)
- [ ] Macie on `v4/security-aws-data-governance`: `POST /custom-data-identifiers/test` is shadowed by the generic `/custom-data-identifiers/{id}` route and returns 404 (core/macie_core.py `_route`, the `test` check must precede the `{id}` match). Not fixed here: not this branch's file (owner: data-governance session).
- [ ] Docker appliance 404 for compute securityPolicies (Cloud Armor), owner: GCP compute session.
- [ ] No real-account run of any case yet (owner approval + non-prod accounts); GCP/Azure/real REST signing never exercised against real endpoints.
- [ ] Azure Key Vault data plane on the Docker appliance verified with `VYOMI_DIFF_AZURE_KV_MODE=path`; the Host-header form is only verified on the in-process router.
