# v4/backup-firestore-sql-pitr

Owner: native-backup agent (Firestore + Cloud SQL) - Started: 2026-11-30 - Base: origin/v4-on-main (5c6ee03b5) - Status: ready for integration

## Purpose
Two GCP per-service protections from `native-backup-sim-scope.md` (P2): Firestore backup schedules that keep firing, and Cloud SQL point-in-time recovery with a real window.

## Architecture
- `core/gcp_firestore_core.py`: schedule validation (one of daily/weekly recurrence, `retention` required, <= 7 d daily / <= 14 w weekly, weekly `day`, max one daily + one weekly per database), internal fire state (`_lastFire`, stripped from views), `tick(store, now)` (fires due schedules via `schedule_core.next_after`, one backup per tick = coalescing; deletes backups past `expireTime`), lazy pulse on every admin dispatch, backup `stats`, location filter (`locations/-`), `databases:restore` returning a done Operation with `encryptionConfig` validation (CMEK -> `cmekConfig`) and `sourceInfo.backup`.
- `core/schedule_core.py`: new `gcp-firestore` provider (router.gcp_fs) and a Cloud SQL WAL retention sweep inside the existing `cloudsql` provider.
- `core/gcp_cloudsql_core.py`: per-instance WAL record `{bases, log, floor}` stored in the SqlStore snapshot map (`cloudsql-wal:project/instance`), only while PITR is on (Postgres `pointInTimeRecoveryEnabled`, MySQL `binaryLogEnabled`); retention pruning + compaction; backup runs add a base; `instances.getLatestRecoveryTime`; `clone` validates against the real window (earliest/latest, retention) and replays; `pitrTimestampMs` accepted; view default `pointInTimeRecoveryEnabled` fixed to False (was True in the view but False in the clone check).
- Test: `tests/conformance/test_gcp_backup_firestore_sql_pitr.py` (suite `nano-gcp-backup-firestore-sql-pitr`).

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Keep the immediate first backup on schedule create | Match real (first backup at next slot) | Existing console/tests rely on it; documented as a limit |
| WAL in the SqlStore snapshot map | Process-memory attribute (before) | Persists with the store, survives restarts wherever backup runs persist |
| Base cadence = max(10 min, retention_days hours) | Fixed 10 min / max 20 bases | Fixed cadence capped the window at ~3 h; this gives ~24 bases per window |
| PITR clone refused on async PGlite engine | Silent empty clone | Honest: row data is not capturable there |
| Weekly field is `day` (real API), not `dayOfWeek` | `dayOfWeek` | The real BackupSchedule/WeeklyRecurrence field is `day` |

## Open issues
- [ ] Firestore `readTime` 7-day PITR window bound and `earliestVersionTime` are not enforced/reported (owner: next Firestore pass)
- [ ] Max-schedules error text is approximated; real text unverified
- [ ] Cloud SQL writes made outside the query endpoint (direct client connection to the container) are not in the WAL
- [ ] UI follow-ups: Firestore Disaster-recovery page could show next fire time / stats; Cloud SQL console could show earliest/latest recovery time and a "clone to point in time" picker (no UI built here)

## Testing
`PYTHONPATH=. python3 tests/conformance/test_gcp_backup_firestore_sql_pitr.py` green; neighbours green: test_gcp_firestore_admin_core, test_gcp_firestore_core, test_gcp_firestore_rules_enforce_core, test_gcp_cloudsql_core, test_gcp_cloudsql_backup, test_gcp_cloudsql_native_rpc_core, test_gcp_sql_config, test_schedule_core, test_gcp_console_tabs. Not run: Nano in-browser (:8099), offline Docker Postgres/MySQL stack, test_gcp_sql_patch_monitoring_api (needs a live server).
