# v4/backup-aws-central

Owner: backup-aws-central session - Started: 2026-11-30 - Base: origin/v4-on-main (5c6ee03b5) - Status: built, tested, pushed

## Purpose
AWS Backup central service of the native-backup simulation (scope doc: `native-backup-sim-scope.md`): Aurora cluster protection, restore testing, Backup Audit Manager.

## Architecture
- `core/backup_vaults_core.py`: `Aurora` resource type. `_capture` takes a real cluster snapshot (`rds_gap_core._snapshot_cluster`, id `awsbackup:job-*`), restore calls `RestoreDBClusterFromSnapshot`, delete drops the snapshot. Stale "RDS models instances only" message removed.
- `core/backup_extras_core.py` (new, substrate-free, lazy-imported from `backup_vaults_core.handle`): restore testing plans/selections/jobs (`run_plan`, `cleanup`, `put_validation_result`), audit frameworks, report plans/jobs (`generate_report`, `evaluate_framework`), and `tick()` called from `core/schedule_core._aws_backup`.
- `core/rds_gap_core.py`: `RestoreDBClusterFromSnapshot` accepts a cluster-snapshot ARN whose id contains ':' (one-line fix).
- Nano: `wasm/core/*` rebuilt with `wasm/build_cores.py`; `backup_extras_core.py` added to the three core lists (nano-boot.js, relay-shared-worker.js, nano-endpoint.html) and build_cores.py.
- Capability records: `dynamodb.aws_backup_vaults` (updated), `dynamodb.aws_backup_restore_testing`, `dynamodb.aws_backup_audit` in `core/capabilities/aws/dynamodb.json`.

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| New module for restore testing + audit | grow backup_vaults_core | file already 750 lines; clear seam |
| Built-in data validation of the temp restore, overridable via PutRestoreValidationResult | wait for a user Lambda | no Lambda hook; validation must be real, not green by default |
| Report = real S3 CSV/JSON object computed on demand | static sample | fidelity bar |
| Compliance evaluated when a report runs | AWS Config recorder | no Config backing in the sim |

## Open issues
- [ ] Tag-based plan selections / restore-testing conditions are not expanded (no tag index on resources).
- [ ] No console page for restore testing / audit (UI follow-up).
- [ ] Add `tests/conformance/test_aws_backup_central.py` to hourly suites if the integrator wants it (pattern for core tests not clear).
- [ ] `cmd/vyomi/mcp_*` regenerated here; integrator must regenerate after merging parallel branches.
