# v4/backup-azure-snapshots-cosmos

Owner: backup-sim session (Azure per-service protections) - Started: 2026-11-30 - Base: origin/v4-on-main (5c6ee03b5) - Status: ready for integration

## Purpose
Two Azure per-service protections from `native-backup-sim-scope.md` (P2): the managed-disk snapshot resource (`Microsoft.Compute/snapshots`, was absent) and Cosmos DB continuous-backup restore WITH DATA (was metadata only).

## Architecture
- `core/azure_disks_core.py`: snapshot validate / after_put / before_delete hooks + `access_action` (beginGetAccess / endGetAccess). Type registered via a catalog row in `core/azure_arm_data.py`; the POST action is routed in `AzureArm._arm_action`. Creating a snapshot freezes the source disk's ARM record in the snapshot (`_capture`, hidden from the wire) so restores do not depend on the live source. Disk createOption Copy/Restore from a snapshot: region check, size floor, inherits sku/zones/osType from the capture.
- `core/azure_cosmos_core.py`: per-container change log `store.changelog[account id]["db/container"] = {base, since, days, existed, pk, entries[]}` written from the data-plane write paths (a ContextVar set in `_dispatch_plain` only when the resolved account is Continuous and no CMK is in play); retention compaction (relative to the newest entry) + hard cap 5000 entries; `container_state_at` replays to an instant; `restore_account_data` builds the NEW account's own partition `store.partitions[account id]` (served by `_partition_view` in `_dispatch_data`); `drop_account_partition` on account delete.
- `core/azure_arm_core.py`: `cosmos_store` attribute, `_cosmos_restore_data` runs right after `dpb.cosmos_after_restore` (window validation and metadata recreation stay in `azure_dpbackup_core`, untouched). `cosmos_store` is bound in `nano_registry`, `aws_wire_router`, `providers/azure_services.core_arm`; `PersistentCosmosStore` persists the two new attrs. Nano copies rebuilt with `wasm/build_cores.py`.

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Account-scoped change log + separate data partition for restored accounts | One global log; restoring into the shared store | The data plane keyspace is shared by all accounts; a restore into the shared store would collide with the live source |
| Containers known only to the log (SDK-created) are restored too | Restore only ARM-recorded containers | Native SDK users create databases through the data plane, which has no ARM record |
| Seed base at first tracked write | Log from account creation | The data plane never sees the account PUT; honest limit documented |
| No log under CMK | Encrypt the log | Plaintext history would defeat the sealed store |
| Snapshot capture of the ARM record, no block data | Fake block copy | The simulator models no disk blocks; stated in docstring and capability |

## Open issues
- [ ] Nano (browser service worker) path not exercised in a browser; Python cores are the same files, wasm copies rebuilt. (owner: integrator)
- [ ] UI follow-ups: Snapshots blade (list/create/grant access), "Create disk from snapshot" source picker, Cosmos "Point in time restore" blade showing documents restored count. (owner: UI stream)
- [ ] `azure_dpbackup_core` docstring still says restore has no documents; owned by another agent, update with this merge.

## Testing
`tests/conformance/test_azure_disk_snapshots.py`, `test_azure_cosmos_continuous_restore.py` (new); regression: `test_azure_disks_core`, `test_azure_dpbackup_core`, `test_azure_arm_core`, `test_azure_cosmos_*`, `test_azure_cmk_enforced`. All pass offline-core (Python). Not run: browser Nano, Docker offline stack.
