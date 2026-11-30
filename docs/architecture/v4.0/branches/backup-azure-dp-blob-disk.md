# v4/backup-azure-dp-blob-disk

Owner: native-backup-sim agent (Azure Data Protection) - Started: 2026-11-30 - Base: origin/v4-on-main (5c6ee03b5) - Status: built, tests green, awaiting integrator

## Purpose
Extend the Azure Backup vault (`Microsoft.DataProtection`, `core/azure_dpbackup_core.py`, AKS-only until now) with two more datasource types, Azure Blobs and Azure Managed Disks, and a Resource Guard (multi-user authorisation) gate, per `native-backup-sim-scope.md` P1. PostgreSQL stays rejected (no server model).

## Architecture
- All logic is in `core/azure_dpbackup_core.py` (substrate-free; Nano copy built by `wasm/build_cores.py`). State is the flat ARM state map; artifacts are objects in the simulator Blob store, account `vyomidpbackup`, container `dp-{vault}`.
- Blobs: operational (continuous, Default retention 1-360 d) and vaulted (Discrete rule, daily/weekly, VaultStore retention) policies. Instance needs same-region StorageV2/BlockBlobStorage account, vault identity role `Storage Account Backup Contributor` (checked against ARM role assignments), containersList for vaulted, operational prerequisites on `blobServices/default`. Vaulted backup writes manifest + one object per blob (real bytes). Restore: whole point, container-range, container+prefix; same/other account; FailIfExists conflicts. Operational: checkpoints at configure + scheduler tick, in-place point-in-time restore (reverts scope, removes later blobs).
- Disks: snapshot policy (1/2/4/6/8/12/24 h, 1-450 d), instance (same region, not Ultra/PremiumV2, snapshot RG required + roles), backup = disk ARM record artifact, restore = NEW disk via `arm_put` through `azure_disks_core` (Copy while source exists, else Empty).
- Resource Guard: `resourceGuards` CRUD, `{op}Requests/default`, `backupResourceGuardProxies/DppResourceGuardProxy`; `_mua()` gates delete instance, modify/stop protection, modify/delete policy, disable soft delete, unlink.
- Scheduler: `azure_dpbackup_core.tick()` registered in `core/schedule_core.py` PROVIDERS as `azure-dpbackup`.

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Guard authorisation = naming `resourceGuardOperationRequests` (body, properties or query) | Verify `x-ms-authorization-auxiliary` | headers do not reach the core and `azure_arm_core` is shared; limit stated in the capability record |
| Operational blobs = checkpoints + in-place restore | Replay blob versions / change feed | far larger; checkpoint resolution is stated as a limit |
| Disk artifact = ARM record, no `Microsoft.Compute/snapshots` | Create snapshots | that resource is another agent's build; disk blocks are not modelled |
| One object per blob in the artifact account | One base64 JSON | no 33 % inflation, byte-exact |

## Open issues
- [ ] Real snapshot resource in the snapshot RG once `Microsoft.Compute/snapshots` lands (restore could then use createOption Restore).
- [ ] Guard error code names are best-effort; verify against the real RP if a reference becomes available.
- [ ] No UI: the Backup center consoles do not list blob/disk instances or guards yet.

## Testing
`tests/conformance/test_azure_dpbackup_blob_disk_core.py` (new, picked up by the nano-cores glob), `test_azure_dpbackup_core.py` (AKS unchanged; one assertion changed from a Compute/disks to a PostgreSQL rejection), plus `test_azure_blob_core`, `test_azure_disks_core`, `test_schedule_core`, `test_azure_backup_core` run green. Not run: live Nano :8099 / SDK round trips.
