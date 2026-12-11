# v4/security-azure-purview

Owner: Claude session (security data services) - Started: 2026-12-12 - Base: origin/v4-on-main (20a76de47) - Status: Purview core, console and capabilities built; offline unit-tested only

## Purpose
Microsoft Purview as a substrate-free core: ARM accounts, collection tree, data sources, scans with rulesets and custom rules, scan runs over the simulator Blob store with classification results, glossary and catalog search. Finishes the remaining item of v4/security-gcp-azure-data.

## Architecture
- `core/azure_purview_core.py` (vendored to `wasm/core/`): `handle_arm` hooked in `core/azure_arm_core.py` `_handle_raw` (Microsoft.Purview/accounts CRUD, lists, checkNameAvailability); data plane `dispatch` routed as `az-purview` in `_azure_service` (host `<acct>.[catalog|scan|guardian.]purview.azure.com`, header `x-vyomi-purview`, or `/azure-data/purview/<acct>/`), handed `az_arm.state` and `az_blob`.
- Data-plane state lives inside the account record (`_dp`, hidden from ARM views, removed with the account).
- Detectors: Vyomi regex + validator (Luhn, SSN area rules, IBAN mod-97, IP octets, context hotwords) in the style of `gcp_dlp_core._scan`, grade C. Custom rules: Regex and a Vyomi Dictionary words list; scan rulesets exclude system classifications and include custom rules; a custom rule with action Delete drops that classification.
- Scan runs finish synchronously; assets are keyed by a uuid5 of the path, so the latest scan of a path owns the asset. A scan lands in its data source's collection unless it names one.
- Console `consoles/src/azure/services/purview/`; capabilities `core/capabilities/azure/purview.json` (wired into `kit/Capability.jsx`).

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Classify blob text on scan, store assets in the account | Separate catalog store | One owner, deleted with the account |
| Scan every container unless `properties.vyomiContainers` | Per-account blob partition | The Blob store is one namespace; no account scoping exists |
| SQL and other kinds register but fail with UnsupportedDataSource | Fake results | No false green |
| No IAM catalog file | Hand-written Microsoft.Purview.json | Catalogs are generated from Microsoft data; `_roles.json` already carries Purview entries |

## Open issues
- [ ] Azure SDK check (`azure-purview-administration/-scanning/-catalog`, `azure-analytics-purview-*`) against the relay not run; paths follow public docs and `2022-07-01-preview` shapes from memory. System classification names unverified against a real account.
- [ ] `wasm/v4/*` bundles not rebuilt (no `consoles/node_modules` in this worktree; rule 7: integrator rebuilds). Console only syntax-checked with esbuild transform, never rendered.
- [ ] Offline substrate (appliance ARM path), real Nano service worker not exercised.
- [ ] Not built: lineage, insights, access policies, private endpoints, integration runtimes, scan schedules/triggers, per-column percentage thresholds, SQL scanning.

## Testing
`PYTHONPATH=. python3 tests/conformance/test_azure_purview.py` (98 checks, in-process via AwsWireRouter/AzureArm); `CAP_ONLY=azure.purview test_capabilities.py` 6/6; regression test_azure_attackpath, test_azure_cmk_keylookup pass; `scripts/gen_mcp_matrix.py --check` clean.
