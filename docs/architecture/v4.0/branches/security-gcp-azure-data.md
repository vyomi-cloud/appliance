# v4/security-gcp-azure-data

Owner: Claude session (security data services) - Started: 2026-12-11 - Base: origin/v4-on-main (20a76de47) - Status: DLP and Managed HSM built; Purview NOT started

## Purpose
GCP Sensitive Data Protection (Cloud DLP v2) and Azure Key Vault Managed HSM as substrate-free cores with console entries. Microsoft Purview (accounts, collections, scans, classification, glossary) is the remaining item.

## Architecture
- `core/gcp_dlp_core.py` (vendored to `wasm/core/`): dlp v2 wire. `content:inspect|deidentify|reidentify`, `infoTypes`, inspect/deidentify templates, job triggers (`:activate`), dlpJobs over Cloud Storage objects read through the GCS core. State on the Monitoring store `ext["dlp"]`. Router: `_gcp_service` -> `gcp-dlp` (store `gcp_mon`, `gcs=self.gcs`).
- `core/azure_managedhsm_core.py` (vendored): ARM plane `handle_arm` hooked in `core/azure_arm_core.py` `_handle_raw` (managedHSMs CRUD, soft delete/recover/purge, name check); data plane `dispatch` routed as `az-mhsm` in `_azure_service` (host `<pool>.managedhsm.azure.net`, header `x-vyomi-hsm` or `/azure-data/managedhsm/<pool>/`). Security domain download activates the pool; keys reuse `core/azure_keyvault_keys_core.py` through a per-pool, per-generation scoped key view (kty reported `-HSM`); local RBAC role definitions/assignments enforced per key request.
- Consoles: GCP `consoles/src/gcp/services/security/dlp/`, Azure `consoles/src/azure/services/managedhsm/`; capability registries `core/capabilities/gcp/dlp.json`, `core/capabilities/azure/managed-hsm.json` (wired into both `kit/Capability.jsx`).
- IAM catalogs already carry `dlp.*` (gcp/dlp.json) and `Microsoft.KeyVault/managedHSMs/*` data actions; no catalog change was needed.

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Regex + validator + hotword detectors, honest limits | Fake ML detectors for names/addresses | Native-SDK-conformance principle: wire is real, engine is ours; no false green |
| FPE as a Feistel over the chosen alphabet | NIST FF1 / Google-compatible ciphertext | Reversible and format-preserving without a crypto dependency; documented as not FF1 |
| Jobs finish synchronously, triggers run on `:activate` | Timer-driven schedules | Substrate-free cores have no scheduler |
| Findings read via `dlpJobs/{id}/vyomiFindings` | BigQuery saveFindings | Avoids coupling to the BigQuery core; extension is labelled Vyomi |
| Managed HSM keys through the Key Vault key engine, per-generation scope | Separate key store | Reuse; generation id avoids resurrecting keys of a purged pool without cross-store purge |
| Pool starts NotActivated; keys 403 until security-domain download | Always active | Matches the real activation workflow |

## Open issues
- [ ] Microsoft Purview (accounts, collections, scans of simulator storage with classification rules, glossary, classification results) not built (owner: next session).
- [ ] Offline substrate (`CAP_BASE` capability sweep, appliance ARM path) and the real Nano service worker + console UI were not exercised; consoles compile (esbuild) but were not rendered.
- [ ] `wasm/v4/*` bundles not rebuilt/committed (rule 7: integrator rebuilds with `cd consoles && node build.mjs`).
- [ ] Azure SDK check (azure-keyvault-administration security-domain LRO, azure-keyvault-keys against a `*.managedhsm.azure.net` URL) and google-cloud-dlp client check not run; built-in Managed HSM role GUIDs unverified against a real pool.
- [ ] Real-console captures (appliance-security-layer/tools/security-captures) not available; shapes follow public API docs.

## Testing
Offline, in-process via `AwsWireRouter`/`AzureArm`: `tests/conformance/test_gcp_dlp_core.py` (43 checks), `tests/conformance/test_azure_managedhsm.py` (46 checks), `CAP_ONLY=gcp.dlp,azure.managedhsm test_capabilities.py` (8/8). Regression: test_azure_attackpath, test_gcp_servicehealth, test_secscan_wire, test_azure_cmk_keylookup, test_gcp_scc_core pass. `scripts/gen_mcp_matrix.py --check` clean.

## Wave 2
- DLP (`core/gcp_dlp_core.py`): dlpJobs over BigQuery tables (`storageConfig.bigQueryOptions`: tableReference, rowsLimit/Percent, sampleMethod, identifyingFields, included/excluded fields; read from `core/gcp_bigquery_core.py` on the GCS store); `saveFindings` writes a flat Vyomi table; dateShift (fixed and context+key), fixedSizeBucketing, bucketing, timePart on table cells; `kmsWrapped` keys unwrapped through `gcp_kms` (router callback `_dlp_kms_unwrap`); `riskJob` k-anonymity and l-diversity; `discoveryConfigs` generating table, column and Cloud Storage data profiles (heuristic, 50% share rule); hybrid jobs/triggers with `:hybridInspect` and `:finish`.
- Managed HSM (`core/azure_managedhsm_core.py`), corrected against the Key Vault 7.6 spec and Microsoft Learn: nine built-in roles with Learn GUIDs and data actions; initial admins are Administrators only (no key access); security-domain download answers 202 `{value}` with Azure-AsyncOperation, top-level `{certificates, required}` body (legacy `CertificateInfo` still accepted), `/download/pending`, `GET /upload` transfer key, `/upload/pending`; BYOK import (`PUT /keys/{name}` with `key_hsm`, via `make_byok_blob`), oct import; single-key backup/restore bound to the security-domain id; soft-delete facts (`recoverableDays`, `recoveryLevel`, `scheduledPurgeDate`), lazy purge after retention, 403 purge under purge protection; private endpoint connections and network gate through `azure_netsvc_core`/`azure_netaccess`.
- Consoles: Dlp.jsx (Data profiles tab, BigQuery source, risk job, hybrid Finish), ManagedHsm.jsx (key-exchange key, backup, deleted keys recover/purge, grant Crypto User). esbuild-parsed only.
- Tests: `test_gcp_dlp_wave2.py` (57), `test_azure_managedhsm_wave2.py` (56), existing suites updated/passing. MCP knowledge regenerated.

### Wave 2 unverified
- Bucket label strings, risk histogram bucket boundaries and l-diversity semantics follow documentation text, not a real call.
- BYOK blob is a Vyomi package (MAC, not encrypted); not compatible with a real HSM vendor transfer tool. Security-domain token is not real secret sharing.
- Data profile field values (scores, null/uniqueness levels) are Vyomi heuristics; no scheduling.
- No google-cloud-dlp or azure-keyvault-* SDK run; consoles not rendered; offline substrate not exercised; `wasm/v4` not rebuilt.
