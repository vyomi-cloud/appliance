# v4/native-backup-sim-scope - Simulated scope of native-cloud backup, DR and per-service data protection

Owner: design session - Started: 2026-11-30 - Base: origin/v4-on-main (5c6ee03b5) - Status: DESIGN + AUDIT (no feature code in this branch)

Related: `byos-backup.md` (backing up the *simulator itself* to the user's own storage). This document is about the opposite direction: **simulating the clouds' own backup features** for the user's simulated resources. The two meet in one place, see "Relationship to Bring-your-own-storage".

## 1. Purpose
Define what Vyomi simulates of the backup / disaster-recovery / data-protection features of AWS, Azure and GCP, how faithfully, with which real backend, and what is honestly out of scope. Record the audited current state (from `core/capabilities/**` and the core docstrings) so the remaining work is a gap list, not a guess.

## 2. The three layers (same shape on all three clouds)
| Layer | AWS | Azure | GCP |
|---|---|---|---|
| **Central** backup service (plans/policies, vaults, recovery points, jobs, restore) | AWS Backup | Azure Backup: Recovery Services vault (VM, Files) + Backup vault / Data Protection (AKS, blobs, disks, PostgreSQL) | Backup and DR Service |
| **Disaster recovery** (replicate, fail over) | Elastic Disaster Recovery, cross-region/account copy | Site Recovery, geo-redundancy, SQL geo-replication, Service Bus geo-DR | cross-region copy, disk async replication, Turbo replication |
| **Per-service** data protection | EBS snapshots + DLM + Recycle Bin, RDS snapshots/automated backups/PITR, DynamoDB backups/PITR, S3 versioning/Object Lock/replication | SQL PITR/LTR/copy, Cosmos backup policy + restore, blob soft delete/versioning/PITR, Files backup, Key Vault backup, soft-delete restore | disk snapshots + schedules, Cloud SQL backups/PITR/clone, Firestore backups/PITR, GCS versioning/soft delete/retention/holds, GKE backup |
| Shared vocabulary | plan, vault, recovery point, backup/restore/copy job, Vault Lock | policy, vault, protected item, recovery point, restore, immutability, soft delete | plan, vault, data source, backup, restore, enforced retention |

## 3. Fidelity bar (what "faithful" means here)
A backup feature counts as simulated only when ALL of these hold; otherwise it is labelled `limited` / `config_only` / `not_simulated` with a stated reason (never a false green):
1. **Wire fidelity** - the native SDK, CLI and REST calls run unchanged (same paths, request/response shapes, validation and error codes as the real API).
2. **Real effect** - a backup produces a real artifact in the simulator's own stores (S3 / Blob / GCS object, a compute-core snapshot, a DB snapshot); a restore creates **real new resources with the same data** (checksum-comparable), not a status flag.
3. **Policy semantics enforced** - retention windows, minimum retention, Vault Lock / immutability, soft-delete windows, "policy in use cannot be deleted", name/range validation, as the real service does.
4. **Schedules actually fire** - through the shared schedule seam (`core/schedule_core`): cron/rate and daily/weekly rules run on the scheduler tick (offline) or lazily on API calls / while the Nano page is open; missed fires coalesce into one run (documented).
5. **Native console page** - the cloud's own backup pages (v4 consoles) show the real state; no invented UI.
6. **Substrate-free** - the logic lives in `core/*_core.py` so Nano and Mesh/offline behave the same; anything that can only work with a container (agents, real block I/O) is labelled for the substrate that can run it.
7. **Nothing leaves the machine** - no call to a real cloud; "another region/account" is a destination ARN/record + its own artifact inside the one simulated account.

## 4. Reusable real-backend patterns (already proven in the repo)
| # | Pattern | Example already in code |
|---|---|---|
| P1 | Artifact in the simulator's own object store (JSON/NDJSON of metadata + data) | AWS Backup S3 recovery points in bucket `vyomi-aws-backup`; Azure vault artifacts in Blob account `vyomirsvault` / container `rsv-{vault}`; AKS backups in `vyomidpbackup` |
| P2 | Real snapshot through the compute core | GCP Backup and DR -> Compute disk snapshots (label `vyomi-backupdr`); AWS Backup EBS -> EC2 snapshot |
| P3 | Point-in-time = base snapshot + write-ahead log, replay to the instant | Azure SQL PITR; Firestore PITR (per-document version history); DynamoDB PITR window enforcement |
| P4 | Restore creates new resources (with the data), optionally with mapping/conflict policy | AWS Backup restore (table / DB instance / bucket+objects / volume); AKS restore with namespace mapping and Skip/Patch |
| P5 | Scheduler tick + lazy tick; missed fires coalesce | AWS plans, Azure VM policies, DLM, GCP snapshot schedules |
| P6 | Server-side enforcement of retention / immutability / soft delete | Vault Lock, Azure immutability states, GCP enforced retention, S3 Object Lock, blob soft delete |
| P7 | Synchronous in-simulator replication standing in for async cross-region | S3 replication, Azure object replication, SQL geo-replicas, ECR replication |

## 5. Audited current state
Source: every record in `core/capabilities/{aws,gcp,azure}/*.json` whose key/title matches backup / snapshot / restore / recovery / PITR / replication / versioning / soft delete / retention / DR / Object Lock / immutability (100 records). `level` = capability level on **Nano / offline**: full, limited, config_only, not_simulated. Tier column is the licence tier where one is set.

### 5.1 AWS
| Capability | Nano / offline | Tier | What is real | Known limit |
|---|---|---|---|---|
| AWS Backup: vaults, plans, selections, jobs, recovery points, restore jobs, Vault Lock, copy jobs | limited / limited | Pro | Real recovery points: DynamoDB table (backup artifact), RDS instance (DB snapshot with data), S3 bucket (every object as JSON artifact), EBS volume (EC2 snapshot), EC2 AMI, FSx OpenZFS; restore creates real resources; plan rules run from the scheduler tick | single account/region (cross-Region/account copy = destination ARN + own artifact); no restore testing, no audit/report frameworks; no EFS/Aurora (no such resources) |
| DynamoDB on-demand backups + AWS Backup copy | limited / limited | Pro | CreateBackup writes table definition + every item to the simulator's S3; RestoreTableFromBackup; StartCopyJob copies the artifact | full copies, synchronous; no incremental |
| DynamoDB PITR | limited / limited | - | RestoreTableToPointInTime enforced against the PITR window | see capability record |
| EBS snapshots (create/copy/delete) | full / full | Pro | real EC2 snapshots | completes instantly; incremental sizing not modelled |
| Data Lifecycle Manager | limited / limited | - | an ENABLED policy really creates and prunes (RetainRule.Count) snapshots/AMIs for matching targets | schedule fidelity per record |
| Recycle Bin (rbin) | limited / limited | - | native rbin API; deleted snapshots/AMIs retained per rule | - |
| RDS manual snapshots / restore from snapshot | full / full | Pro (restore) | real snapshots incl. data | - |
| RDS automated backups | limited / limited | Pro | backup window derived from the live instance's retention | cross-region replication of automated backups limited |
| RDS read replicas / Multi-AZ failover | limited / limited | - | real, stateful independent DB instances linked to source | - |
| RDS restore from S3 | limited / limited | - | validates like the real API (MySQL) | - |
| S3 versioning, Object Lock | full / full | - | enforced | Object Lock only at bucket creation (as real) |
| S3 replication (+ metrics) | limited / limited | - | enforced synchronously on PutObject/Copy/MPU; requires versioning | synchronous, same account |
| ECR replication / lifecycle | limited-full | - | lifecycle expiry runs on the scheduler tick; replication stays in the account | destination other than simulator account reports FAILED |
| Secrets Manager replication, scheduled deletion/restore | limited / full | - | real replica regions, promote to standalone | - |
| AWS Backup for EKS | **not_simulated** / limited | - | offline: captures user namespaces/objects from the real k3s API server as a JSON artifact | Nano has no cluster |
| Elastic Disaster Recovery, EFS backup, Redshift snapshots | **no record found** | - | - | audit found no capability record; confirm absent vs named differently |

### 5.2 GCP
| Capability | Nano / offline | Tier | What is real | Known limit |
|---|---|---|---|---|
| Backup and DR (vaults, plans, associations, data sources, backups, restore) | limited / limited | Pro | real Compute snapshots of every disk; restore creates new disks (+ instance); plan rules fire on lazy tick/scheduler; enforced minimum retention | no management server/agent workloads (SAP HANA, Oracle, SQL Server, file systems); no vault cross-region replication; no ransomware analysis; LROs complete inline |
| Persistent disks / snapshots | full / full | - | real | - |
| Snapshot schedules (hourly/daily/weekly + retention) | limited / limited | Pro | evaluated lazily on every Compute API call | fires missed while the appliance is off coalesce |
| Instant snapshots | limited / limited | Pro | zonal metadata | **no block data**: a restored disk is empty |
| Disk async replication | limited / limited | - | pairing, constraints, lifecycle real | **no block data**: nothing is copied |
| Migrate to Virtual Machines | limited / limited | - | vmmigration control plane real | - |
| Cloud SQL backups (backupRuns) / restoreBackup | full / full | Pro | backup snapshots control-plane metadata (databases, users) and restore replays it | - |
| Cloud SQL backup runs with data, restore, clone, PITR | limited / limited | Pro | backup runs capture row data; restoreBackup rewinds data on same/other same-engine instance; clone copies metadata+data | see capability record |
| Firestore backup schedules + backups | limited / limited | Pro | creating a schedule takes one real backup immediately | no background scheduler for later daily/weekly ticks |
| Firestore PITR | limited / limited | - | per-document version history; readTime honoured on get/list/runQuery/batchGet | - |
| Firestore import/export | full / full | Pro | export writes a real GCS object via the simulator's GCS | Vyomi-internal JSON, not real format |
| GCS versioning, soft delete | limited / limited | - | ENFORCED: overwrite/delete archives the prior generation; soft-delete window restores | - |
| GCS retention, object holds, per-object retention lock | full / full | - | enforced | locked-retention subtleties |
| GCS Turbo replication (dual-region RPO) | limited / limited | - | setting validated, operations recorded | single copy; 15-minute RPO not measurable |
| Backup for GKE | limited / limited | Pro | real create/list/get/delete of backupPlans/backups | see record |
| Pub/Sub snapshots + seek | full / full | - | real | - |
| Secret Manager replication | limited / limited | - | policy validated like the real API | - |
| Bigtable / Spanner / AlloyDB / Filestore backups | **no record found** | - | - | confirm absent vs named differently |

### 5.3 Azure
| Capability | Nano / offline | Tier | What is real | Known limit |
|---|---|---|---|---|
| Azure Backup for VMs (RSV, policies, recovery points, restore) | limited / limited | Pro | vault/policy validation, protected items, soft delete (14 d), immutability (Disabled/Unlocked/Locked), recovery point = VM + managed-disk config artifact in Blob; real restore (restore disks, alternate-location VM); Daily/Weekly/Hourly schedules run from the scheduler tick | no in-VM agents (SQL in VM, SAP HANA) |
| Azure Files backup and restore (full share / item level) | full / full | Pro | share contents captured byte-for-byte as a Blob artifact; CreateCopy/Overwrite/Skip/Fail conflict handling | - |
| Azure Backup for AKS (Data Protection) | limited / limited | Pro | vault/policy(4/6/8/12/24 h)/instance validated; real snapshot of the cluster's Kubernetes object store as artifact; restore with namespace mapping | no volume snapshots |
| Azure SQL copy / PITR / restore dropped DB | full / full | - | real table data; PITR = base snapshot + write-ahead log | - |
| Azure SQL short/long-term retention | limited / limited | - | STR 1-35 d bounds PITR; LTR policy validated, LTR backup artifact | - |
| Azure SQL active geo-replication | limited / limited | - | secondaries seeded and synchronously replayed, read-only (3906), failover/terminate | - |
| Cosmos DB backup policy + restore | limited / limited | Pro | backupPolicy enforced at ARM contract level; restorable accounts/databases/containers timeline; restore creates a NEW account | see record |
| Cosmos global replication / failover | limited / limited | - | region list + manual failover enforced | - |
| Key Vault key/secret backup-restore | full / full | - | opaque integrity-tagged blob incl. all versions, restores into any simulator vault | - |
| Key Vault soft delete / recover / purge | limited / limited | - | 90-day scheduled purge date, recover, purge | - |
| Storage data protection (blob/container soft delete, PITR, versioning, change feed) | limited / limited | - | ENFORCED: DELETE becomes recoverable | - |
| Storage object replication | limited / limited | - | policies on both accounts; replication on write | - |
| Storage geo-redundancy + customer-initiated failover | limited / limited | - | paired secondary, RA endpoints, stats, failover swaps primary | - |
| Restore a deleted storage account | limited / limited | - | 14-day record, restore re-creates | - |
| Files share soft delete | limited / limited | - | 1-365 d enforced | - |
| Site Recovery (VM replication, test failover, failover, re-protect) | limited / limited | - | enable replication (validated), test/unplanned failover create a replica VM + NIC in the target network | no continuous block replication |
| Service Bus geo-disaster recovery | limited / limited | - | pairing, roles, FailOver enforced | - |
| ACR geo-replication / retention, APIM soft delete, App Config soft delete + replicas, Cognitive Services soft delete | limited-full | - | enforced | - |
| Backup vault for blobs / disks / PostgreSQL, managed-disk snapshots, MySQL/PostgreSQL flexible-server backups | **no record found** | - | - | confirm absent vs named differently |

### 5.4 Cross-cutting observations
- The **central services and most per-service protections are already real** (artifacts, snapshots, real restores, enforced policy). The remaining work is breadth and data fidelity, not a new foundation.
- Almost everything is `limited` on both substrates, not `full`: the recurring honest limits are one account/region, synchronous "replication", scheduler-tick (not wall-clock) execution, and **no block-level data for disks** (GCP instant snapshots/async replication, EBS "instant" completion).
- Nano differs from offline mainly where a real cluster/VM is needed (EKS backup `not_simulated` on Nano).

## 6. Proposed scope (build order)
**Wave 1 - finish the central services**
- AWS Backup: restore testing plans/jobs, audit frameworks + backup reports (control plane + real report artifacts), cross-account copy semantics within the one account.
- Azure Backup: Backup vault (Data Protection) datasource types blobs / managed disks / PostgreSQL, Resource Guard (multi-user authorisation) as an enforced gate.
- GCP Backup and DR: further protected resource types that exist as real resources in the engine; vault-level enforced-retention and access rules.

**Wave 2 - disaster recovery**
- AWS Elastic Disaster Recovery (source servers, replication, launch of a recovery instance from the last replicated snapshot); reuse P2/P7.
- Azure Site Recovery: complete re-protect and recovery plans; RPO/health computed from the last real sync (not wall-clock theatre).
- GCP: DR via real replicated snapshots (blocked by the block-data gap below).

**Wave 3 - data fidelity for disks and VMs** (the biggest honest gap)
- Today instant snapshots / async replication hold no block data. Define per substrate: Mesh (Docker) = real volume/container filesystem capture; Nano = browser-VM disk state where the VM engine allows it; otherwise stay labelled `limited` with the reason. Needs a decision before build (see section 9).
- EBS: incremental snapshot sizing and non-instant progress (cosmetic, lower value).

**Wave 4 - remaining per-service gaps**
- Firestore backup schedules that keep firing (scheduler tick), RDS automated backups with real PITR using P3 (WAL pattern from Azure SQL), Redshift snapshots, Cloud SQL PITR depth, Azure managed-disk snapshots and MySQL/PostgreSQL flexible-server backups, Cosmos continuous-backup restore with data.
- Each of these only if the underlying service has real data in the engine; otherwise it stays `not_simulated` with a reason.

## 7. Honest limits (always visible in capability records and the UI)
- One simulated account and one data plane: cross-Region / cross-account copy and replication are destination records + their own artifact, not isolated regions.
- No agents or in-guest workloads: SAP HANA, Oracle, SQL Server in a VM, file-system agents, management servers.
- No ransomware/threat analysis, no real malware scanning of backups.
- Replication is synchronous in-simulator, so RPO/RTO metrics are measured on that, not on a network.
- Times are UTC; long-running operations complete inline; missed schedule fires coalesce.
- VM block data is substrate-bound (Mesh vs browser VM); not portable.

## 8. Acceptance criteria per feature (definition of done)
1. The native SDK + CLI round trip passes unchanged (create plan/policy -> run job -> list recovery points -> restore -> verify data checksum on the restored resource).
2. Validation parity: the documented error codes/ranges are enforced (retention bounds, lock states, policy-in-use, name rules).
3. Enforced semantics proven by a negative test (delete before minimum retention is refused; locked vault cannot be relaxed; soft-deleted item recoverable only inside the window).
4. Schedule test with a fake clock: overdue -> exactly one run; missed fires coalesce.
5. Native console page shows the real state on Nano and offline (v4 consoles; no new UI).
6. Capability record updated (level, tier, limitations) and the MCP knowledge regenerated in the same commit (`python3 scripts/gen_mcp_matrix.py`).
7. Added to the hourly conformance suites (both substrates); runner passes before the capability is claimed `full`.

## 9. Open decisions (owner)
- [ ] Block data for disks/VMs (Wave 3): Mesh = capture the Docker filesystem/volume; Nano = browser-VM state or stay `limited`? (owner: owner)
- [ ] Priority order of waves; recommended 1 -> 4 -> 2 -> 3 (cheap breadth first, DR and disk data later). (owner: owner)
- [ ] Items marked "no record found" in the audit: confirm each is genuinely absent (not just named differently) before scoping. (owner: next session)
- [ ] Licence tier for new central-service features: keep the existing pattern (central = Pro, per-service basics = all tiers)? (owner: owner)

## 10. Relationship to Bring-your-own-storage
- The simulated backups store their artifacts in the simulator's **own** buckets (e.g. `vyomi-aws-backup`, `vyomirsvault`, `vyomidpbackup`). A BYOS bundle (`byos-backup.md`) captures those buckets in its `objects` part, so a restored space brings its simulated recovery points back too.
- Naming: BYOS uses `space_backup`; this document's cores stay `backup_core`, `backup_vaults_core`, `azure_backup_core`, `azure_dpbackup_core`, `azure_sqlbackup_core`, `gcp_backupdr_core` (no collision).

## Appendix - how the audit was produced
Script over `core/capabilities/{aws,gcp,azure}/*.json`: keep records whose key or `title` matches `backup|snapshot|restore|recover|pitr|point.in.time|replicat|versioning|soft.?delete|retention|disaster|object.?lock|lifecycle.?polic|immutab`; print `level.nano`, `level.offline`, `tier` and the first `limitations[]` entry. Central-service details come from the module docstrings of `core/backup_core.py`, `backup_vaults_core.py`, `gcp_backupdr_core.py`, `azure_backup_core.py`, `azure_dpbackup_core.py`, `azure_sqlbackup_core.py`. "No record found" means the keyword match found nothing, not that the feature is proven absent.
