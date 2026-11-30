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
| Capability | Nano / offline | Tier | Backend used | What is real | Known limit |
|---|---|---|---|---|---|
| AWS Backup: vaults, plans, selections, jobs, recovery points, restore jobs, Vault Lock, copy jobs | limited / limited | Pro | `core/backup_core.py` + `backup_vaults_core.py`; artifacts in the simulator S3 (bucket `vyomi-aws-backup`; S3 core: Nano in-memory store + IndexedDB snapshot; offline SQLite state + MinIO byte mirror); RDS/EBS/DynamoDB through their own cores; schedules via `core/schedule_core` | DynamoDB table (backup artifact), RDS instance (DB snapshot with data), S3 bucket (every object as JSON artifact), EBS volume (EC2 snapshot), EC2 AMI, FSx OpenZFS recovery points; restore creates real resources; plan rules run from the scheduler tick | single account/region (cross-Region/account copy = destination ARN + own artifact); no restore testing, no audit/report frameworks; no EFS/Aurora (no such resources) |
| DynamoDB on-demand backups + AWS Backup copy | limited / limited | Pro | DynamoDB core: Nano in-memory NoSqlStore + IndexedDB; offline SQLite kernel store; artifact (table definition + items as DynamoDB-JSON) in the simulator S3 | CreateBackup, RestoreTableFromBackup, StartCopyJob copies the artifact | full copies, synchronous; no incremental |
| DynamoDB PITR | limited / limited | - | DynamoDB core: Nano in-memory NoSqlStore + IndexedDB; offline SQLite kernel store | RestoreTableToPointInTime enforced against the PITR window | see capability record |
| EBS snapshots (create/copy/delete) | full / full | Pro | EC2/VPC Python model (Nano Pyodide, optional v86 VM; offline Docker `vyomi/instance`); snapshot records in the EC2 model | real EC2 snapshots | completes instantly; incremental sizing not modelled |
| Data Lifecycle Manager | limited / limited | - | EC2 model + shared scheduler tick (`core/schedule_core`) | an ENABLED policy really creates and prunes (RetainRule.Count) snapshots/AMIs for matching targets | schedule fidelity per record |
| Recycle Bin (rbin) | limited / limited | - | EC2 model (retained snapshot/AMI records) | native rbin API; deleted snapshots/AMIs retained per rule | - |
| RDS manual snapshots / restore from snapshot | full / full | Pro (restore) | RDS core: Nano PGlite (WASM Postgres) + sqlite3; offline SQLite file per DB instance | real snapshots incl. data | - |
| RDS automated backups | limited / limited | Pro | RDS core: Nano PGlite (WASM Postgres) + sqlite3; offline SQLite file per DB instance; window derived from instance retention | DescribeDBInstanceAutomatedBackups from live instance state | cross-region replication of automated backups limited |
| RDS read replicas / Multi-AZ failover | limited / limited | - | RDS core: Nano PGlite (WASM Postgres) + sqlite3; offline SQLite file per DB instance (replica = independent DB instance) | real, stateful, linked both ways | - |
| RDS restore from S3 | limited / limited | - | RDS core: Nano PGlite (WASM Postgres) + sqlite3; offline SQLite file per DB instance + simulator S3 | validates like the real API (MySQL) | - |
| S3 versioning, Object Lock | full / full | - | S3 core: Nano in-memory store + IndexedDB snapshot; offline SQLite state + MinIO byte mirror | enforced | Object Lock only at bucket creation (as real) |
| S3 replication (+ metrics) | limited / limited | - | S3 core: Nano in-memory store + IndexedDB snapshot; offline SQLite state + MinIO byte mirror | enforced synchronously on PutObject/Copy/MPU; requires versioning | synchronous, same account |
| ECR replication / lifecycle | limited-full | - | ECR core + scheduler tick (Nano: while the page is open) | lifecycle expiry runs on the tick; replication stays in the account | other destination registry reports FAILED |
| Secrets Manager replication, scheduled deletion/restore | limited / full | - | Secrets core (Nano in-memory; offline SQLite kernel store) | real replica regions, promote to standalone | - |
| AWS Backup for EKS | **not_simulated** / limited | - | offline: k3s API server (Docker) -> JSON artifact; Nano: none (no control plane) | captures user namespaces/objects from the real k3s API server | Nano has no cluster |
| Elastic Disaster Recovery, EFS backup, Redshift snapshots | **no record found** | - | - | - | audit found no capability record; confirm absent vs named differently |

### 5.2 GCP
| Capability | Nano / offline | Tier | Backend used | What is real | Known limit |
|---|---|---|---|---|---|
| Backup and DR (vaults, plans, associations, data sources, backups, restore) | limited / limited | Pro | `core/gcp_backupdr_core.py` (substrate-free Python) on the Compute core (Python; Nano Pyodide + optional v86 VM; offline Docker guest container); state in Compute store `ext["backupdr"]`; plan rules on lazy tick / `core/schedule_core` | real Compute snapshots of every disk; restore creates new disks (+ instance); enforced minimum retention | no management server/agent workloads (SAP HANA, Oracle, SQL Server, file systems); no vault cross-region replication; no ransomware analysis; LROs complete inline |
| Persistent disks / snapshots | full / full | - | Compute core (Python; Nano Pyodide + optional v86 VM; offline Docker guest container) | real records and lifecycle | disks hold no block data |
| Snapshot schedules (hourly/daily/weekly + retention) | limited / limited | Pro | Compute core, evaluated lazily on every Compute API call | real schedules with retention pruning | fires missed while the appliance is off coalesce |
| Instant snapshots | limited / limited | Pro | Compute core (zonal metadata record) | metadata only | **no block data**: a restored disk is empty |
| Disk async replication | limited / limited | - | Compute core (pairing metadata) | pairing, constraints, lifecycle real | **no block data**: nothing is copied |
| Migrate to Virtual Machines | limited / limited | - | Compute core (vmmigration control plane) | control plane real | - |
| Cloud SQL backups (backupRuns) / restoreBackup | full / full | Pro | Cloud SQL core: Nano sqlite3 + PGlite; offline PostgreSQL 16 / MySQL 8 containers | backup snapshots control-plane metadata (databases, users); restore replays it | - |
| Cloud SQL backup runs with data, restore, clone, PITR | limited / limited | Pro | Cloud SQL core + the engine above | backup runs capture row data; restoreBackup rewinds data on same/other same-engine instance; clone copies metadata+data | see capability record |
| Firestore backup schedules + backups | limited / limited | Pro | Firestore core: Nano in-memory; offline SQLite state store (optional emulator with `VYOMI_GCP_REAL_BACKENDS=1`) | creating a schedule takes one real backup immediately | no background scheduler for later daily/weekly ticks |
| Firestore PITR | limited / limited | - | Firestore core (per-document version history) | readTime honoured on get/list/runQuery/batchGet | - |
| Firestore import/export | full / full | Pro | Firestore core -> simulator GCS | export writes a real GCS object, import reads it back | Vyomi-internal JSON, not real format |
| GCS versioning, soft delete | limited / limited | - | GCS core: Nano in-memory + IndexedDB; offline fake-gcs-server + SQLite | ENFORCED: overwrite/delete archives the prior generation; soft-delete window restores | - |
| GCS retention, object holds, per-object retention lock | full / full | - | GCS core (as above) | enforced | locked-retention subtleties |
| GCS Turbo replication (dual-region RPO) | limited / limited | - | GCS core (operations recorded) | setting validated, operations recorded | single copy; 15-minute RPO not measurable |
| Backup for GKE | limited / limited | Pro | Kubernetes core (Python; offline optional k3s) | real create/list/get/delete of backupPlans/backups | see record |
| Pub/Sub snapshots + seek | full / full | - | Pub/Sub core: Nano in-memory; offline SQLite (optional emulator) | real | - |
| Secret Manager replication | limited / limited | - | Secret Manager core (SQLite offline) | policy validated like the real API | - |
| Bigtable / Spanner / AlloyDB / Filestore backups | **no record found** | - | - | - | confirm absent vs named differently |

### 5.3 Azure
| Capability | Nano / offline | Tier | Backend used | What is real | Known limit |
|---|---|---|---|---|---|
| Azure Backup for VMs (RSV, policies, recovery points, restore) | limited / limited | Pro | `core/azure_backup_core.py` over the flat ARM state map (`azure_arm_core`); artifacts in the simulator Blob store (account `vyomirsvault`, container `rsv-{vault}`; Azure Blob: Nano in-memory blob store; offline Azurite + Python blob cores); schedules via `core/schedule_core` | vault/policy validation, protected items, soft delete (14 d), immutability (Disabled/Unlocked/Locked), recovery point = VM + managed-disk config artifact; real restore (restore disks, alternate-location VM) | no in-VM agents (SQL in VM, SAP HANA) |
| Azure Files backup and restore (full share / item level) | full / full | Pro | `azure_files_core` + Blob artifact (Azure Blob: Nano in-memory blob store; offline Azurite + Python blob cores) | share contents captured byte-for-byte; CreateCopy/Overwrite/Skip/Fail conflict handling | - |
| Azure Backup for AKS (Data Protection) | limited / limited | Pro | `core/azure_dpbackup_core.py` + `azure_aks_k8s_core` object store (Nano in-memory; offline k3s optional); artifact in Blob account `vyomidpbackup` | vault/policy(4/6/8/12/24 h)/instance validated; real snapshot of the cluster's Kubernetes objects; restore with namespace mapping and Skip/Patch | no volume snapshots |
| Azure SQL copy / PITR / restore dropped DB | full / full | - | `azure_sqlbackup_core` + `SqlStore` data plane: SQLite (Nano sqlite3 in Pyodide; offline SQLite); base snapshot + write-ahead log; dropped-DB snapshot in Blob | real table data; PITR replays the log to the instant | - |
| Azure SQL short/long-term retention | limited / limited | - | same SQLite store + LTR artifact in Blob | STR 1-35 d bounds PITR; LTR policy validated | - |
| Azure SQL active geo-replication | limited / limited | - | same SQLite store; secondaries replayed synchronously | read-only secondaries (error 3906), failover/terminate | - |
| Cosmos DB backup policy + restore | limited / limited | Pro | `azure_cosmos_core` (Python, both substrates); restorable timeline on the ARM state; `azure_dpbackup_core` restore | backupPolicy enforced at ARM contract level; restore creates a NEW account | see record |
| Cosmos global replication / failover | limited / limited | - | `azure_cosmos_core` | region list + manual failover enforced | - |
| Key Vault key/secret backup-restore | full / full | - | Key Vault cores (Python) + `cryptography` for real RSA | opaque integrity-tagged blob incl. all versions, restores into any simulator vault | - |
| Key Vault soft delete / recover / purge | limited / limited | - | Key Vault cores | 90-day scheduled purge date, recover, purge | - |
| Storage data protection (blob/container soft delete, PITR, versioning, change feed) | limited / limited | - | Azure Blob: Nano in-memory blob store; offline Azurite + Python blob cores | ENFORCED: DELETE becomes recoverable | - |
| Storage object replication | limited / limited | - | Azure Blob: Nano in-memory blob store; offline Azurite + Python blob cores | policies on both accounts; replication on write | - |
| Storage geo-redundancy + customer-initiated failover | limited / limited | - | Azure Blob: Nano in-memory blob store; offline Azurite + Python blob cores (RA secondary endpoint serves the account's own data) | paired secondary, stats, failover swaps primary | - |
| Restore a deleted storage account | limited / limited | - | ARM state + Blob | 14-day record, restore re-creates | - |
| Files share soft delete | limited / limited | - | `azure_files_core` | 1-365 d enforced | - |
| Site Recovery (VM replication, test failover, failover, re-protect) | limited / limited | - | `azure_backup_core` + VM model (Nano Pyodide, optional v86; offline Docker / LXD) | enable replication (validated); test/unplanned failover create a replica VM + NIC in the target network | no continuous block replication |
| Service Bus geo-disaster recovery | limited / limited | - | Service Bus core (Python AMQP 1.0 engine + ARM) | pairing, roles, FailOver enforced | - |
| ACR geo-replication / retention, APIM soft delete, App Config soft delete + replicas, Cognitive Services soft delete | limited-full | - | respective Python cores (ARM state) | enforced | - |
| Backup vault for blobs / disks / PostgreSQL, managed-disk snapshots, MySQL/PostgreSQL flexible-server backups | **no record found** | - | - | - | confirm absent vs named differently |

### 5.4 Cross-cutting observations
- The **central services and most per-service protections are already real** (artifacts, snapshots, real restores, enforced policy). The remaining work is breadth and data fidelity, not a new foundation.
- Almost everything is `limited` on both substrates, not `full`: the recurring honest limits are one account/region, synchronous "replication", scheduler-tick (not wall-clock) execution, and **no block-level data for disks** (GCP instant snapshots/async replication, EBS "instant" completion).
- Nano differs from offline mainly where a real cluster/VM is needed (EKS backup `not_simulated` on Nano).

## 6. Proposed scope by wave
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

## 7. Phased plan
Sizing is relative (S = days, M = 1-2 weeks, L = several weeks), not a commitment; each phase ships behind the acceptance criteria in section 9 and lands on the trunk only through the normal topic-branch flow. Within a phase, work is split into waves of about ten capabilities, as in the v4 depth-pass plan.

| Phase | Goal | Deliverables | Backend used | Depends on | Size | Exit gate |
|---|---|---|---|---|---|---|
| **P0 - Confirm** | Turn "no record found" into facts and freeze the gap list | Per-item check of: Elastic Disaster Recovery, EFS, Redshift snapshots, GCP Bigtable/Spanner/AlloyDB/Filestore backups, Azure Backup vault (blobs/disks/PostgreSQL), managed-disk snapshots, MySQL/PostgreSQL flexible backups; each marked absent / present-under-another-name / not applicable; generate the audit as a script in `scripts/` so it re-runs | none (read-only audit of `core/capabilities/**`) | - | S | gap list signed off by the owner |
| **P1 - Central services** | Close the control-plane gaps of the three central services | AWS Backup: restore testing plans/jobs, audit frameworks + backup reports (real report artifact in S3), cross-account copy semantics; Azure: Backup vault datasource types blobs / managed disks / PostgreSQL, Resource Guard (multi-user authorisation) enforced gate; GCP Backup and DR: further protected resource types that already exist as real resources, vault enforced-retention and access rules | existing artifact stores (simulator S3 / Blob / GCS) + compute-core snapshots + `core/schedule_core` | P0 | M-L | native SDK/CLI round trips green on Nano and offline for every new operation |
| **P2 - Per-service gaps** | Finish per-service protections where the service already has real data | Firestore backup schedules that keep firing (scheduler tick); RDS automated backups with real PITR using the base-snapshot + WAL pattern proven in Azure SQL; Cloud SQL PITR depth; Cosmos continuous-backup restore with data; Azure managed-disk snapshots and MySQL/PostgreSQL flexible-server backups; Redshift snapshots if the service exists | RDS/SQL cores (Nano PGlite/sqlite3; offline SQLite / Postgres / MySQL), Firestore core, Cosmos core, Blob store for artifacts | P0 (P1 not required) | M-L | each capability record moves to `full` or has a stated, tested limit |
| **P3 - Disk and VM data fidelity** | Make disk/VM snapshots carry data | Decision first (section 10): Mesh = capture of the Docker instance filesystem/volume; Nano = browser-VM disk state where the VM engine allows it, otherwise stay `limited` with the reason. Then: GCP instant snapshots and async replication copy real data; EBS snapshot progress and incremental sizing (cosmetic, last) | Mesh/offline: Docker (`vyomi/instance`) volumes and layers; Nano: v86 VM state in IndexedDB | owner decision; P1 for the snapshot consumers | L | restored disk/VM boots with the original files (checksum test) on Mesh; Nano limit documented |
| **P4 - Disaster recovery** | Real DR flows on top of real replicated data | AWS Elastic Disaster Recovery (source servers, replication, recovery launch from the last replicated snapshot); Azure Site Recovery re-protect + recovery plans; GCP DR via real replicated snapshots; RPO/health computed from the last real sync | replicated snapshot artifacts (P3) in the simulator stores + compute/VM model for the recovery instance | P3 | L | failover creates a runnable instance from replicated data; RPO reflects the real last sync |
| **P5 - Hardening** | Keep it honest over time | all new capabilities added to the hourly conformance suites on both substrates; MCP knowledge regenerated with each change; console pages verified by the Playwright harness; limits text reviewed per release | existing runner + `scripts/gen_mcp_matrix.py` | each phase as it lands | S, continuous | runner green; no capability claims `full` without a passing suite |

**Sequencing.** P0 first (cheap, decides scope). P1 and P2 are independent and can run in parallel in separate worktrees (different cores). P3 is the one that needs an owner decision and carries the technical risk, so P4 waits for it. P5 is not a phase at the end: it runs with every phase.

**Per-phase working rules**
- One topic branch per wave from a fresh `origin/v4-on-main`, pushed at once; shared files only on the trunk (rule 5); capability text describes only what the code on that branch does.
- Do not build CLI/UI parity suites during the build phase; the runner already parity-checks the consoles against the CLI.
- A phase is done when its exit gate passes on **both** substrates, not on one.

**Risks and mitigations**
| Risk | Mitigation |
|---|---|
| Disk/VM data capture is substrate-bound and may not be possible in the browser VM | decide per substrate up front (P3); Nano stays `limited` with a visible reason rather than faking it |
| Large artifacts (S3 bucket backups, share contents) bloat the simulator stores and, later, BYOS bundles | size caps and a per-space artifact budget; surface backup storage use on the Disk widget |
| Scheduler runs only when the page/appliance is alive | keep the documented catch-up semantics (coalesce); never claim wall-clock execution |
| New operations drift from the real API | validation-parity tests against the documented ranges/errors; runner on every release |

## 8. Honest limits (always visible in capability records and the UI)
- One simulated account and one data plane: cross-Region / cross-account copy and replication are destination records + their own artifact, not isolated regions.
- No agents or in-guest workloads: SAP HANA, Oracle, SQL Server in a VM, file-system agents, management servers.
- No ransomware/threat analysis, no real malware scanning of backups.
- Replication is synchronous in-simulator, so RPO/RTO metrics are measured on that, not on a network.
- Times are UTC; long-running operations complete inline; missed schedule fires coalesce.
- VM block data is substrate-bound (Mesh vs browser VM); not portable.

## 9. Acceptance criteria per feature (definition of done)
1. The native SDK + CLI round trip passes unchanged (create plan/policy -> run job -> list recovery points -> restore -> verify data checksum on the restored resource).
2. Validation parity: the documented error codes/ranges are enforced (retention bounds, lock states, policy-in-use, name rules).
3. Enforced semantics proven by a negative test (delete before minimum retention is refused; locked vault cannot be relaxed; soft-deleted item recoverable only inside the window).
4. Schedule test with a fake clock: overdue -> exactly one run; missed fires coalesce.
5. Native console page shows the real state on Nano and offline (v4 consoles; no new UI).
6. Capability record updated (level, tier, limitations) and the MCP knowledge regenerated in the same commit (`python3 scripts/gen_mcp_matrix.py`).
7. Added to the hourly conformance suites (both substrates); runner passes before the capability is claimed `full`.

## 10. Open decisions (owner)
- [ ] Block data for disks/VMs (Phase P3): Mesh = capture the Docker filesystem/volume; Nano = browser-VM state or stay `limited`? (owner: owner)
- [ ] Phase order; recommended P0 -> P1 and P2 in parallel -> P3 -> P4, with P5 continuous. (owner: owner)
- [ ] Items marked "no record found" in the audit: confirm each is genuinely absent (not just named differently) before scoping. (owner: next session)
- [ ] Licence tier for new central-service features: keep the existing pattern (central = Pro, per-service basics = all tiers)? (owner: owner)

## 11. Relationship to Bring-your-own-storage
- The simulated backups store their artifacts in the simulator's **own** buckets (e.g. `vyomi-aws-backup`, `vyomirsvault`, `vyomidpbackup`). A BYOS bundle (`byos-backup.md`) captures those buckets in its `objects` part, so a restored space brings its simulated recovery points back too.
- Naming: BYOS uses `space_backup`; this document's cores stay `backup_core`, `backup_vaults_core`, `azure_backup_core`, `azure_dpbackup_core`, `azure_sqlbackup_core`, `gcp_backupdr_core` (no collision).

## Appendix - how the audit was produced
Script over `core/capabilities/{aws,gcp,azure}/*.json`: keep records whose key or `title` matches `backup|snapshot|restore|recover|pitr|point.in.time|replicat|versioning|soft.?delete|retention|disaster|object.?lock|lifecycle.?polic|immutab`; print `level.nano`, `level.offline`, `tier` and the first `limitations[]` entry. Central-service details come from the module docstrings of `core/backup_core.py`, `backup_vaults_core.py`, `gcp_backupdr_core.py`, `azure_backup_core.py`, `azure_dpbackup_core.py`, `azure_sqlbackup_core.py`. "No record found" means the keyword match found nothing, not that the feature is proven absent.
"Backend used" comes from `core/capabilities/backends/{aws,gcp,azure}.json` (per-service Nano / offline `tech` lists) plus the module docstrings above; where a row has no backend record of its own it names the core that implements it.
