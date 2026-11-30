# v4/backup-gcp-backupdr-types

Owner: backup-sim session - Started: 2026-11-30 - Base: origin/v4-on-main (5c6ee03b5) - Status: ready for integration

## Purpose
Extend GCP Backup and DR (`core/gcp_backupdr_core.py`) from Compute instances/disks to Cloud SQL instances as a protected data source, and make vault/plan controls follow the real `backupdr.googleapis.com/v1` API (effectiveTime lock, access restriction, updateMask, force delete, fetchUsable, pagination, plan revisions, time zones). Part of the native-backup simulation scope (`native-backup-sim-scope.md`, phase P1).

## Architecture
- `core/gcp_backupdr_core.py` (only file with logic): Cloud SQL branch (`_take_sql_backup`, `_restore_sql`) calls the Cloud SQL core (`_insert_backup`, `_insert_instance`, `_restore_backup`) on the Cloud SQL `SqlStore`, reached through `store._sql_store`. The backup run is moved from the instance's run list into `ext["backupdr"]["sqlbackups"]` (a vault-held copy) so it survives instance deletion and vault retention rules apply.
- `core/aws_wire_router.py`: one line sets `gcp_compute_vm._sql_store = gcp_sql` (used by dispatch and by the `gcp-backupdr` schedule pass in `core/schedule_core.py`, unchanged).
- Vault: `_vault_create/_vault_patch/_vault_delete`, `_locked()` (effectiveTime passed). Plans: patch + `_plan_revise`. Generic `_page`, `_filter_order`, `_mask` helpers. `_spec(rule, now)` converts the rule's timeZone start hour to UTC (DST aware) for the shared `schedule_core` seam.
- Capability record `gcp.backupdr.core` in `core/capabilities/gcp/backupdr.json`; Nano copy `wasm/core/gcp_backupdr_core.py` rebuilt with `wasm/build_cores.py`.

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Hold the Cloud SQL backup inside the vault (copy of the run), delete the instance-side run | Reference the instance's run by id | A real vault backup outlives the instance and is not an instance backupRun; retention applies to the vault copy |
| Restore: existing name = restoreBackup onto it, new name = create same-engine instance then restore | Always create new | Real restores target an existing instance; creating when absent covers "recreate" |
| Cloud SQL restore fields `cloudSqlInstanceRestoreProperties` / `cloudSqlInstanceTargetEnvironment` | none | The public v1 proto has no Cloud SQL restore request fields to copy; names are labelled as the simulator's in the capability record |
| Unlocked vault: force delete drops unexpired backups; locked (effectiveTime passed): never | Always enforce retention | Mirrors the real "before effective time the vault can be changed/deleted" rule |
| Compute behaviour untouched | | Existing `test_gcp_backupdr_core.py` stays green |

## Open issues
- [ ] Nano PGlite engine cannot dump rows, so Cloud SQL backups there carry metadata only (same limit as sqladmin backup runs). (owner: Cloud SQL)
- [ ] Nano needs tzdata for non-UTC plan time zones (rejected, not mis-run, when absent). (owner: Nano)
- [ ] weekDayOfMonth not evaluated; no UI field for Cloud SQL data sources in the Backup and DR console page (follow-up). (owner: console)

## Testing
`PYTHONPATH=. python3 tests/conformance/test_gcp_backupdr_core.py` and `tests/conformance/test_gcp_backupdr_sql_vault.py` (core-level dispatch, real Cloud SQL core + InMemorySqlStore with row data). Not run: Nano in-browser / SDK clients over HTTP.
