# v4/byos-backup — "Bring your own storage" backups for Nano and Mesh

Owner: design session - Started: 2026-11-30 - Base: origin/v4-on-main (5c6ee03b5) - Status: DESIGN (no code yet; decisions in "Open decisions" need the owner)

## Purpose
Users lose work when their browser profile is cleared/corrupted (Nano) or their Codespace is deleted/expired (Mesh). Let them point Vyomi at **storage they own**, take **daily / weekly / fortnightly** backups of their spaces automatically, and **restore** after a disaster, in a new browser or a new Codespace. Vyomi never holds their data or credentials (cost to us: $0; privacy: zero-knowledge).

## What is protected (state inventory)
| Substrate | Where state lives today | Loss event |
|---|---|---|
| Nano | IndexedDB `nano-spaces` (`spaces` store: per-space registries/resources; `meta` store: settings, IAM enforcement docs), Pyodide-core snapshots after each mutation (`nano-boot.js`, `relay-shared-worker.js`, `sw.js`), object bytes (S3/GCS/Blob), PGlite DBs, per-(image,RAM) VM golden snapshots (large) | cleared site data, new browser/device, profile corruption, quota eviction |
| Mesh | Codespace `/data` (`CLOUDLEARN_STATE_DIR`): space-scoped `service_states`, `VYOMI_APPS_DB` sqlite, Docker volumes of instance/RDS containers | Codespace deleted / retention expiry, rebuild |
| Not backed up (re-fetchable) | AI models, base images, Pyodide/wasm assets, caches | - |

Because v4 runs the same conformance cores on both substrates (C0 "one engine"), the **resource/state layer is the same shape on Nano and Mesh**, so one bundle format serves both. VM disks are NOT portable (browser v86 vs Docker), so they are an opt-in, same-substrate-only part.

## Architecture
```
 Space(s) ──export──▶ Backup bundle (.vybak) ──[encrypt]──▶ Target adapter ──▶ user's storage
                      manifest.json + parts/*.zst                 (put/list/get/delete under a prefix)
 user's storage ──▶ list ▶ pick ▶ [decrypt] ▶ verify checksums ▶ dry-run diff ▶ restore into NEW space (default) | replace
```
1. **Bundle format (`.vybak`)** - a tar of `manifest.json` + zstd/gzip parts. Manifest: `format_version`, `vyomi_version`, `substrate`, `cloud`, `space_id/name`, `created_at`, `scopes[]`, per-part `{name,size,sha256}`, `encryption{alg,kdf,salt,iters}`. Parts: `state` (registries, IAM, settings), `objects` (S3/GCS/Blob bytes; hash-skip unchanged), `databases` (PGlite/SQLite dumps), `vm-disks` (opt-in). Versioned with a migration hook so old backups restore on newer releases.
2. **Export/import engine (one contract, two implementations)** - Nano: `wasm/nano-backup.js` (reads IDB + Pyodide registries). Mesh: `core/space_backup.py` (reads `/data` service_states + dumps). Named `space_backup`, NOT `backup_core` (that is the AWS Backup *simulation*, unrelated).
3. **Target adapters** (browser: `fetch`; Mesh: server-side). Interface: `test()`, `put(key, stream)`, `get(key)`, `list(prefix)`, `delete(key)`. Backups live under `vyomi-backups/<space-id>/<timestamp>.vybak` plus a small `index.json`; pruning only ever touches keys under that prefix.
4. **UI** - one shared `consoles/src/common/BackupPanel.jsx` (all 3 clouds, Nano + Mesh): footer-menu entry + status chip ("Last backup: 2 days ago", amber when overdue, red on failures). Wizard: target -> test connection -> passphrase -> schedule -> scopes -> first backup. Backup list (date, size, verified tick) with Restore / Download / Delete.
5. **Restore** - pick backup -> decrypt -> verify sha256 -> **dry-run diff** (what will be created/overwritten) -> restore into a **new space** by default; "replace current space" requires typing the space name and first takes an automatic pre-restore backup. Cross-substrate (Nano <-> Mesh) allowed for state/objects/databases.

## Targets ("bring your own storage")
| Target | v1? | Notes |
|---|---|---|
| Download / upload a `.vybak` file | Phase 0 | zero-config; also the manual disaster fallback |
| Local folder (File System Access API) | Phase 1, Chromium only | Nano; handle persisted in IDB, permission re-prompt on revisit |
| S3-compatible (AWS S3, Cloudflare R2, Backblaze B2, MinIO, GCS interop) | Phase 1 | endpoint + bucket + key/secret; "Test connection" also checks CORS and shows a copy-paste CORS snippet (browser needs it; Mesh does not) |
| GitHub private repo (Contents/Releases API) | Phase 3 | fits our BYO-PAT users; 100 MB/file, repo size soft limits -> chunk or use Releases |
| Google Drive / OneDrive / Dropbox | later | OAuth app review needed |

## Scheduling - the honest part
Nothing runs when the substrate is not running, so "daily" means **"at least once per interval while the environment is alive, and caught up at the next start"**.
- **Nano (browser):** runs only while a tab is open (Periodic Background Sync is Chromium-only and unreliable; Safari/Firefox none). Model = **catch-up**: on console open, if `now - last_success > interval` -> run (silently if the target is already authorised, else a one-click banner). Plus "Back up now", and a "leaving? back up first" nudge when overdue. Use the Web Locks API so multiple tabs don't double-run.
- **Mesh (Codespace):** an in-appliance scheduler (cron-like thread in the appliance) runs while the Codespace is up, plus catch-up at boot. The Codespace stops after ~30 min idle (only a connected SSH session with traffic resets it - see `mesh-codespace-idle-timer-findings`), so the existing **keep-alive toggle** (`mesh-keep-alive-toggle-design`) is what makes "daily while I'm away" real. On user-initiated stop/delete: offer "back up now" first.
- Intervals: **daily / weekly / fortnightly** + manual. Default weekly. Retention: keep last N (default 4) per space; prune only own prefix.
- Failure handling: retry with backoff; after 3 consecutive failures raise a banner and turn the chip red; never block normal use.

## Security and privacy
- **Client-side encryption, default ON** (AES-256-GCM; key from passphrase via PBKDF2/Argon2id in WebCrypto/`cryptography`). Backups contain secrets (access keys, KMS material, Secrets Manager values), so encryption is **mandatory whenever the `state` part is included**; plaintext only for an explicit "I understand" export. Passphrase is never stored by us; offer a downloadable **recovery key**. Lost passphrase = unrecoverable (said plainly in the wizard).
- **Credentials for the target** never leave the user's machine: Nano keeps them in IDB encrypted under the passphrase-derived key; Mesh keeps them in `/data` encrypted, and the user supplies them as a Codespaces user secret. They are never sent to vyomi.cloud (portal), logs, or the issue reporter. Recommend a **prefix-scoped, write/list/get-only key**.
- Integrity: per-part sha256 in the manifest + manifest hash in `index.json`; restore refuses a mismatch.
- Restore of an untrusted `.vybak` is parsed as data only (no code execution), size/zip-bomb limits.

## Entitlement
BYO storage costs Vyomi nothing, so manual export/import can be **all tiers**; scheduled backups and Mesh scheduler fit **Pro/Max** (Mesh is Pro/Max already). (Owner decision below.)

## Phasing
| Phase | Delivers | Exit test |
|---|---|---|
| 0 | `.vybak` export/import of one space (state + objects + databases), manifest, checksums, optional encryption; Nano + Mesh | create resources via UI/CLI -> export -> wipe IDB / new Codespace -> import -> `aws`/`az`/`gcloud` CLI shows identical resources |
| 1 | Target adapters: local folder, S3-compatible; connection test + CORS helper; backup list | round-trip against MinIO in CI; list/prune only own prefix |
| 2 | Scheduler (Nano catch-up + Web Locks; Mesh in-appliance cron + boot catch-up), retention, status chip, failure banner | fake clock: overdue -> exactly one run; 3 failures -> banner; two tabs -> one run |
| 3 | Restore wizard with dry-run diff, new-space/replace, cross-substrate; GitHub target; recovery key | restore Nano bundle on Mesh and back; replace flow auto-takes pre-restore backup |
| 4 | VM disks (same-substrate), incremental/dedup chunks, more targets | big-VM backup resumes after interruption |

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| One `.vybak` bundle for Nano and Mesh | Separate formats per substrate | C0 one-engine means state is the same shape; enables Nano <-> Mesh restore |
| Catch-up scheduling, stated honestly | Promising wall-clock daily backups | A closed tab / stopped Codespace cannot run anything; false promises would be a false green |
| Client-side encryption, key never ours | Server-side or portal-held keys | Zero-knowledge; $0 cost; secrets are inside the state |
| Restore into a NEW space by default | Overwrite in place | A bad restore must never destroy current work |
| Full backups of small state first; incremental later | Chunk-dedup from day one | State is typically MBs; ship the safe thing, optimise the big parts (VM disks, objects) in Phase 4 |
| Name `space_backup` | `backup_core` | `core/backup_core.py` is the AWS Backup simulation |

## Open decisions (owner)
- [ ] v1 targets: confirm **file download + local folder + S3-compatible** first, GitHub in Phase 3? (owner: owner)
- [ ] Tier gating: manual export free for all, scheduled = Pro/Max? (owner: owner)
- [ ] Encryption mandatory for the `state` part (recommended) or optional? (owner: owner)
- [ ] VM disks in v1? Recommended: no - state/objects/databases first (owner: owner)
- [ ] Mesh with a stopped Codespace: accept catch-up + keep-alive, or also let the user's **open Nano tab drive a Mesh backup through the tunnel**? (owner: owner)
- [ ] Verify before build: where Nano object bytes and PGlite live exactly (IDB vs OPFS) and the real size envelope per space; confirm File System Access / Web Locks behaviour on the supported browsers (owner: next session)
