# v4/security-diff-harness

Owner: security-layer session - Started: 2026-12-11 - Base: origin/v4-on-main (20a76de47) - Status: in progress (harness built, not yet run against a live Vyomi or a real account)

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
- `cases/`: 10 AWS samples: IAM SimulateCustomPolicy (allow, explicit deny, implicit deny), KMS (key lifecycle + encrypt/decrypt, missing-key error), Secrets Manager (lifecycle, missing secret),
  GuardDuty detector, Security Hub (enable/describe, findings filter).
- Tests: `tests/test_security_diff.py` (31 offline tests; an in-process fake AWS server plays Vyomi and the "real" cloud).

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
| AWS only for now | All three clouds at once | `cloud` field and per-cloud executor seam exist; GCP/Azure cases report "executor not implemented" rather than pass |

## Open issues
- [ ] Run the sample cases against a live Vyomi (:9000) and fix the expectations that disagree (owner: security-layer session)
- [ ] First real-account run needs a non-prod account and owner approval (owner: owner)
- [ ] GCP and Azure executors (REST + OAuth / ARM token) (owner: security-layer session)
- [ ] The cleanup of a real run that crashes the process hard (kill -9) is not recoverable by the harness; resources are prefixed `vyomi-diff-` for manual sweep

## Testing
`python3 -m pytest tests/test_security_diff.py` offline: all pass. NOT run: against a live Vyomi appliance, against any real cloud account, SigV4 against real AWS (only the documented signing-key vector is checked).
