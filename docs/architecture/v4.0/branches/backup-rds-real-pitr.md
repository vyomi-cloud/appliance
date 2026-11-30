# v4/backup-rds-real-pitr

Owner: native-backup-sim session (backup-rds-real-pitr) - Started: 2026-11-30 - Base: origin/v4-on-main (5c6ee03b5) - Status: ready for integration

## Purpose
Make AWS RDS point-in-time restore actually time-travel (audit finding P2 in native-backup-sim-scope.md): `RestoreDBInstanceToPointInTime` and `RestoreDBClusterToPointInTime` used to clone the source's CURRENT state and only validate RestoreTime. Now the restored instance/cluster holds the rows as of the requested instant.

## Architecture
- `core/rds_pitr_core.py` (new, substrate-free; registered in `wasm/build_cores.py`, `wasm/nano-boot.js`, `wasm/relay/*`): per-store state with, per DB instance, base snapshots (`sql_store.dump_tables`) + a write-ahead log `(ts, sql, params)` (the Azure SQL pattern, `azure_sqlbackup_core`).
- Hooks in `core/rds_core.py` (minimal): `execute_sql`/`aexecute_sql` (base before a write, log after a successful one), Data API transactions (logged at commit, dropped at rollback; base before BeginTransaction), `DeleteDBInstance` (retained automated backup with `DeleteAutomatedBackups=false`), `DescribeDBInstanceAutomatedBackups` (real `RestoreWindow`), `LatestRestorableTime` on DescribeDBInstances, `adispatch` (async engine/PGlite: source dumped up-front, restored data applied by `aflush`).
- `core/rds_gap_core.py` (owned): `op_RestoreDBInstanceToPointInTime` (source selectors, validation, window check, data restore), `op_RestoreDBClusterToPointInTime` (seed loaded into the first instance created in the restored cluster), `op_DeleteDBInstanceAutomatedBackup` (retained backups), cluster `Earliest/LatestRestorableTime`.
- Restore = latest base at or before the instant + replay of the log (through `rds_core.execute_sql`, so MySQL translation and PGlite apply) into the new instance's own engine.
- Window: earliest = max(first base, now - BackupRetentionPeriod days), latest = now. Compaction on each new base keeps the newest base older than the window start; older bases are thinned (all < 1 h, hourly < 1 d, daily beyond); WAL hard cap 20000 statements (window shortens, never wrong).

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Hook `rds_core.execute_sql` / Data API, not `SqlStore.execute_sql` | log in the store | MySQL runs on a sqlite companion store with no instance record (no retention to read); translated SQL would also be logged instead of the client's SQL |
| In-memory WAL beside the store (like Azure SQL) | persist the WAL | engine data itself is in-memory on both substrates; persisting a log without the base engine state would diverge |
| Lazy base on writes (>= 10 min old) instead of a scheduler job | `core/schedule_core` job | correctness needs no wall-clock fire; avoids a dump of idle databases |
| Cluster PITR seeds the first member | replay into every member | members are independent engines in the existing Aurora model; shared cluster storage is not modelled |
| Out-of-window / future -> `InvalidRestoreFault` | InvalidParameterValue | the real API rejects an unrestorable time with this fault |

## Open issues
- [ ] Writes over a native Postgres/MySQL wire connection that bypass `rds_core` (`core/db_endpoints.py`, PGlite `execProtocolRaw`) are not logged (hook `db_endpoints.exec_json` for the HTTP path; the raw pg protocol cannot be intercepted).
- [ ] History does not survive an appliance restart (in-memory, like the engine data).
- [ ] Reader instances added to a restored cluster start empty.
- [ ] RestoreDBInstanceFromDBSnapshot still creates the instance record without replaying the snapshot's data (out of scope here; AWS Backup RDS restore replays it itself).
- [ ] UI follow-up: v4 console "Automated backups" list should read `RestoreWindow` (still reads the legacy `EarliestRestorableTime`/`LatestRestorableTime`, which are kept); a PITR restore dialog with the window bounds; show retained backups.
- [ ] PGlite path is exercised on host through an async-only store double, not on Pyodide+PGlite.

## Testing
- `tests/conformance/test_wire_rds_pitr.py` (real boto3 `rds` client over the wire router): history t1/t2 restore, window/error codes, resource-id and automated-backups-ARN sources, retained backups, Aurora cluster PITR.
- `tests/conformance/test_rds_pitr_core.py` (suite `aws-rds-pitr-core`): retention bound + compaction, base thinning, WAL cap, retention-0 gap, Data API transactions, async engine, MySQL family, retained expiry.
- Regression: test_rds_core, test_rds_console_v4_core, test_rds_data_core, test_rds_sweep_core, test_wire_rds_gap_ops, test_aws_backup_vaults, test_mysql_dialect, test_db_exports_local, test_endurance_f1_f2_f4_core (all pass). `test_no_cloud_egress` fails on `lambda_sdk.py` - pre-existing, unrelated.
- NOT run: Nano in-browser (Pyodide+PGlite) and Playwright.
