# v4/security-azure-purview

Owner: Claude session (security data services) - Started: 2026-12-12 - Base: origin/v4-on-main (20a76de47) - Status: Purview core + wave 2 (SQL scans, lineage, insights, policies, private endpoints, IAM catalog) built; offline unit-tested only

## Purpose
Microsoft Purview as a substrate-free core: ARM accounts, collection tree, data sources, scans with rulesets and custom rules, scan runs over the simulator Blob store with classification results, glossary and catalog search. Finishes the remaining item of v4/security-gcp-azure-data.

## Architecture
- `core/azure_purview_core.py` (vendored to `wasm/core/`): `handle_arm` hooked in `core/azure_arm_core.py` `_handle_raw` (Microsoft.Purview/accounts CRUD, lists, checkNameAvailability); data plane `dispatch` routed as `az-purview` in `_azure_service` (host `<acct>.[catalog|scan|guardian.]purview.azure.com`, header `x-vyomi-purview`, or `/azure-data/purview/<acct>/`), handed `az_arm.state` and `az_blob`.
- Data-plane state lives inside the account record (`_dp`, hidden from ARM views, removed with the account).
- Detectors: Vyomi regex + validator (Luhn, SSN area rules, IBAN mod-97, IP octets, context hotwords) in the style of `gcp_dlp_core._scan`, grade C. Custom rules: Regex and a Vyomi Dictionary words list; scan rulesets exclude system classifications and include custom rules; a custom rule with action Delete drops that classification.
- Scan runs finish synchronously; assets are keyed by a uuid5 of the path, so the latest scan of a path owns the asset. A scan lands in its data source's collection unless it names one.
- Console `consoles/src/azure/services/purview/`; capabilities `core/capabilities/azure/purview.json` (wired into `kit/Capability.jsx`).

## Wave 2 (2026-12-12)
- SQL scanning: `AzureSqlDatabase` / `AzurePostgreSql` data sources resolve to the simulator SQL store (`rds` SqlStore passed to `dispatch(sql_store=)`); tables + columns introspected (sqlite or Postgres dialect), up to `vyomiSampleRows` (default 1000) rows sampled per table. A column is classified when matches / non-null sampled values >= threshold: 60 default, custom rule `properties.minimumPercentageMatch`, scan ruleset `properties.minimumPercentageMatch` for system rules; custom `columnPatterns` match the column name. Assets: db, table, column (`azure_sql_*` / `azure_postgresql_*`), column classifications carry matchedRows/sampledRows/percentage.
- Lineage: Atlas `entity` (create, bulk with negative-guid placeholders, get, delete, by unique attribute), `relationship` (`dataset_process_inputs`, `process_dataset_outputs`), `Process` entities derive their edges from inputs/outputs, `lineage/{guid}` with direction + depth (all-or-nothing upserts).
- Insights (`/insights/*`, Vyomi-defined: Microsoft has no public REST) and metadata policies (`/policystore/*`, stored not enforced) added.
- Private endpoints: `Microsoft.Purview/accounts` added to `azure_netsvc_core.PRIVATE_LINK` (groupIds account, portal, blob, queue, namespace) and `OWN_ENGINE_TARGETS`; account ARM routes `privateEndpointConnections` and `privateLinkResources`; data plane honours `publicNetworkAccess` and `x-vyomi-private-endpoint` through `azure_netaccess`.
- IAM catalog `core/iam_catalog/azure/Microsoft.Purview.json` (35 actions, 12 data actions) FETCHED from MicrosoftDocs/azure-docs `analytics.md` with the generator's own parser (network was available); `Microsoft.Purview` added to `AZ_EXTRA` in `scripts/gen_iam_catalog.py`. Not in `service_map.json` (Purview is not in `wasm/service-inventory.json`; add it there when it is inventoried).
- 8 more system rules (Aadhaar with Verhoeff, India PAN, UK NINO, US ITIN, US passport, ABA routing, SWIFT, Azure SQL connection string).
- `wasm/relay/relay-shared-worker.js` CORES list gained `azure_purview_core.py` (wave 1 omitted it; `test_nano_core_lists` was red).

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Classify blob text on scan, store assets in the account | Separate catalog store | One owner, deleted with the account |
| Scan every container unless `properties.vyomiContainers` | Per-account blob partition | The Blob store is one namespace; no account scoping exists |
| Kinds other than Storage/ADLS/SQL/PostgreSQL register but fail with UnsupportedDataSource | Fake results | No false green |
| IAM catalog from Microsoft's published permissions | Hand-written Microsoft.Purview.json | Generated with the generator's parser from the docs source (wave 2) |

## Open issues
- [ ] Azure SDK check (`azure-purview-administration/-scanning/-catalog`, `azure-analytics-purview-*`) against the relay not run; paths follow public docs and `2022-07-01-preview` shapes from memory. System classification names unverified against a real account.
- [ ] `wasm/v4/*` bundles not rebuilt (no `consoles/node_modules` in this worktree; rule 7: integrator rebuilds). Console only syntax-checked with esbuild transform, never rendered.
- [ ] Offline substrate (appliance ARM path), real Nano service worker not exercised.
- [ ] Not built: integration runtimes, scan schedules/triggers, data/DevOps policies, column-level lineage, lineage harvested from ADF/Synapse, typedefs API.
- [ ] Wave 2 unverified: the Atlas/policystore/lineage response shapes, the `minimumPercentageMatch` + `columnPatterns` semantics (both-must-match), the new classification names and the private link groupIds are from public docs/memory, not run against a real account or SDK. Insights shapes are Vyomi's. Console tabs (SQL source, Lineage, Insights, Policies, Private access) only esbuild-parsed, never rendered. Offline appliance + Nano service worker not exercised. PostgreSQL scan is only tested against the in-memory sqlite engine, not a real Postgres/PGlite.

## Testing
`PYTHONPATH=. python3 tests/conformance/test_azure_purview.py` (102 checks) and `test_azure_purview_wave2.py` (95 checks), in-process via AwsWireRouter/AzureArm; `CAP_ONLY=azure.purview test_capabilities.py` 9/9; pytest test_iam_onboarding_gate / test_iam_map_azure / test_nano_core_lists / test_nano_core_manifest pass; test_azure_netsvc_core, test_azure_netaccess; regression test_azure_attackpath, test_azure_cmk_keylookup pass; `scripts/gen_mcp_matrix.py --check` clean.
