# v4/native-backup-p0-confirm

Owner: <session / person> - Started: 2026-11-30 - Base: origin/v4-on-main (5c6ee03b5) - Status: in progress

## Purpose
Phase P0 of the native-backup simulation plan (`native-backup-sim-scope.md`): confirm every open "no record found" item against the code, correct the audit, and add a re-runnable audit script so the scope document cannot go stale.

## Architecture
`scripts/backup_scope_audit.py` (read-only: capability audit in two passes + 15 existence probes; `--check` fails when a documented absent/present claim changes). `docs/architecture/v4.0/branches/native-backup-sim-scope.md` updated with the verified results (section 7a), corrected tables and the revised phases. Carries the two scope-document commits from `v4/native-backup-sim-scope`.

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Probes with documented expectations and a `--check` exit code | A one-off audit table | The document stays honest: a feature that lands (or vanishes) fails the check |

## Open issues
- [ ] Owner sign-off on the verified gap list and the dropped (not applicable) services (owner: owner)
- [ ] Wire `--check` into CI once the owner agrees (owner: next session)

## Testing
<what was run, where (Nano on :8099 / headless Docker), and the result; what was NOT run>
