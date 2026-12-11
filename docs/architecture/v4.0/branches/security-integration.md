# v4/security-integration

Owner: security-integration session - Started: 2026-12-12 - Base: origin/v4-on-main (20a76de47) - Status: wave 2 merged (10 branches incl. aws-extras), repeatable

## Purpose
Integrates the Vyomi cybersecurity-layer topic branches into one branch that can be reviewed and merged to the trunk. Wave-2 work
keeps landing on the source branches, so the integration is a script that redoes the merges and the regeneration.

## Repeat the integration
```
git fetch origin && git checkout v4/security-integration      # in its worktree
scripts/security_integration_merge.sh                           # merges, resolves, syncs core lists, regenerates, runs gen_mcp_matrix --check
git status; git add <explicit paths>; git commit -m "regenerate outputs after security merges"
git push origin v4/security-integration
```
`scripts/security_integration_resolve.py` does the conflict work: generated files take our side and are regenerated;
hand-written files get a hunk-level union (pure additions on both sides are both kept, one-sided edits take the edited side,
single-line comma lists such as the core lists are merged token by token); `core/iam_engine/aws_routes_data.py` is merged as JSON
(union of prefixes and operations, newest botocore stamp wins); `--sync-lists` adds every core file the branches added to the four
core lists (build_cores.py, nano-boot.js, relay-shared-worker.js, nano-endpoint.html). A hunk it cannot decide is left conflicted.
Regeneration: `wasm/build_cores.py`, `gen_iam_catalog`, `gen_iam_coverage`, `gen_service_inventory`, `gen_tier_pills`,
`gen_nano_usage_routes`, `gen_mcp_matrix.py`, `cd consoles && node build.mjs` (symlink `consoles/node_modules` from another
worktree; git-ignored, never commit).

## Wave 2 (2026-12-12): first real run of the script
Merged origin tips (all ancestors of HEAD, base trunk 20a76de47):
diff-harness 2f70538fa, aws-config 6adb98ad5, aws-acm-shield c9aa5ad7e, aws-data-governance 2edd984f5, aws-extras 1a1a72cce,
gcp-behavior 7b34061b1, azure-behavior f940cf0c6, gcp-azure-data b3a78c55b, azure-purview d94351a2a, layer 06e70b166.
`aws-extras` is now in the script's branch list (after aws-data-governance). If a source branch gets new commits, re-run the script.

Conflicts (generated files take ours and are regenerated; hand-written ones are unioned by the resolver):
- diff-harness: clean. aws-config: clean. layer: already merged (up to date).
- aws-acm-shield: 17 files; one needed a hand edit, `core/aws_wire_router.py` service map: both sides changed the `"acm"` line
  (ours added the wave-1 data-governance line, theirs added `"acm-pca"`). Resolved by keeping both: `"acm": "acm", "acm-pca": "acm-pca", "shield": "shield"`.
- aws-data-governance: generated + core lists only (resolver). aws-extras: 22 files (registry.js, wire router, backends/aws.json, service_map.json,
  aws_routes_data.py JSON union, IAM-COVERAGE, SESSION-CLAIMS, gen_iam_*, core lists, generated) all auto-resolved.
- gcp-behavior: SESSION-CLAIMS (both sides edited the gcp row) -> the resolver now merges markdown claim rows by branch column; core lists, generated.
- azure-behavior, gcp-azure-data: generated + claims only. azure-purview: `core/azure_netsvc_core.py` (+ wasm copy) auto-merged, and the multi-line
  core lists in `relay-shared-worker.js` (ours added azure_managedhsm_core, theirs azure_purview_core) -> resolver now merges multi-line comma lists token by token.
Script fixes: resolver gained keyed table-row merging and multi-line list merging; script requires a clean tree, so commit script edits first.
Still manual if it recurs: both sides changing the same `core/aws_wire_router.py` service-map line.

Backends registry (`core/capabilities/backends/`): added gcp `dlp`, `identity-platform`; azure `managed-hsm`, `purview`, and `sentinel`
(new from azure-behavior; it also had no entry). `test_backends_registry`: gcp now passes; azure still fails only for `aisearch`, `foundry`, `waf`
(also missing on the trunk).

tier-pills: the drop of `aws.vpc.network-firewall-containers` is trunk staleness, not our branches. A git-archive copy of the trunk regenerates
to the same drop: `core/capabilities/_tiers.json` has the rule but the entry in `aws/vpc.json` lacks its `tier` field (`gen_tier_pills.py --apply`
was never run on the trunk). Fixed by running `--apply` (adds `"tier": "pro"` to that one entry) then regenerating; the pill is back (`--check` passes).
The only other tier-pill changes are the new `azure.purview.{insights,lineage,policies}` and `gcp.dlp.profiles` pills.

Also regenerated after the last merge: wasm/iam-coverage.json + IAM-COVERAGE.md (they were stale after the merge order, now `--check` clean), mcp outputs, consoles bundles.

### Wave-2 test numbers
Python 3.13 scratch venv with cryptography and cedarpy (cedarpy is needed by test_aws_security_extras; without it AVP IsAuthorized returns 500).
New tests, all green: test_security_diff 30 + test_security_diff_rest 19 passed; test_acm_shield_core 2; test_acm_pca_attach_shield_attacks ok;
test_aws_config_core 72, wave2 230, wire 34 checks; test_aws_data_governance_core + wave2 ok; test_aws_security_extras 3 passed;
test_azure_managedhsm 57 + wave2 56; test_azure_purview 102 + wave2 95; test_azure_security_behavior ok; test_gcp_dlp_core 43 + wave2 57;
test_gcp_security_core 104 + wave2 96.
Repo suites identical to the trunk (git archive of origin/v4-on-main): nano_core_manifest PASS (323 cores), nano_core_lists 2, relay_cores_parity PASS,
service_inventory 2, iam_catalog 3, iam_engine aws 130 / azure 62 / gcp 75, iam_gate 31, iam_gcp_catalog_complete 5, iam_gcp_coverage 14,
iam_map aws 124 / azure 94 / gcp 67, iam_nano_hook 9, iam_unification PASS; `gen_mcp_matrix --check`, `gen_iam_coverage --check`,
`gen_tier_pills --check`, `gen_service_inventory --check` clean.
test_capabilities: CAP_ONLY for the new services (acm, shield, config, macie, detective, auditmanager, signer, verifiedpermissions, securitylake, fms,
dlp, identityplatform, managedhsm, purview, sentinel, scc, iap, cloud armor) all pass except two that also fail on the trunk. Full sweep: 121 FAIL ids here vs 121
on the trunk, identical set (1451/1572 claims here, 1377/1498 on the trunk, so 74 new claims all hold).

### Pre-existing on the trunk (unchanged)
test_capabilities 121 ids (bedrock*, azure.appconfiguration.encryption, azure.appservices.webapp.siteconfigpanels, dynamodb.account.update-settings ...);
test_backends_registry azure aisearch/foundry/waf; test_iam_aws_gaps and test_iam_azure_gaps need live services; test_gcp_iam_unified errors at collection.

## Merge order and result
| # | Branch | Result |
|---|---|---|
| 1 | security-diff-harness | clean (tools/security_diff, tests/test_security_diff.py) |
| 2 | security-aws-config | clean |
| 3 | security-aws-acm-shield | 16 conflicts: aws_wire_router, registry.js, backends/aws.json, aws_routes_data (+wasm copy), build_cores, nano-boot, relay lists, gen_iam_catalog, SESSION-CLAIMS, generated wasm/v4, manifest, mcp_caps |
| 4 | security-aws-data-governance | 15 conflicts: same families + gen_iam_aws_routes.py, IAM-COVERAGE, iam-coverage.json, service-inventory |
| 5 | security-gcp-behavior | 5: SESSION-CLAIMS, nano-boot, relay lists, mcp_caps |
| 6 | security-azure-behavior | 7: SESSION-CLAIMS + generated (wasm/v4 index.html x3, manifest, service-inventory, mcp_caps) |
| 7 | security-gcp-azure-data | 6: gcp App.jsx, gcp Capability.jsx, SESSION-CLAIMS, nano-boot, relay-shared-worker, mcp_caps |
| 8 | security-azure-purview | 10: azure Capability.jsx, azure registry.js, aws_wire_router (az-purview route), azure_arm_core, build_cores, nano-boot, SESSION-CLAIMS, generated |
| 9 | security-layer | clean (docs/tools only) |

Resolutions kept the union of both sides everywhere (routes, service-map entries, registry rows, backends entries, core lists, claims rows).
Generated outputs were not merged by hand; they were regenerated after the last merge.

## Integration bugs found and fixed
- The relay lists (relay-shared-worker.js, nano-endpoint.html) lacked cores the branches added to nano-boot.js
  (auditmanager, detective, macie, signer, azure_purview, azure_managedhsm, gcp_dlp); `test_relay_cores_parity` and
  `test_nano_core_lists` failed. Fixed by `--sync-lists` (now part of the script).
- aws_routes_data.py: source branches stamped botocore 1.44.9 and 1.44.23; merged result is 1.44.23 with the `config` prefix
  from aws-config added. The botocore bump regenerated about 20 `core/iam_catalog/aws/*.json` files (more operations, no removals expected).
- `wasm/tier-pills.json` regeneration also dropped `aws.vpc.network-firewall-containers` (pill source is `_tiers.json`; not from the
  security branches) - check whether the trunk file is simply stale.

## Testing (python 3.9 system python; cryptography in a scratch venv for ACM)
New tests, all green: test_security_diff 31 passed; test_aws_config_core 72 checks; test_aws_config_wire 11; test_acm_shield_core all ok;
test_aws_data_governance_core all ok; test_azure_managedhsm 46; test_azure_purview 98; test_azure_security_behavior all ok;
test_gcp_dlp_core 43; test_gcp_security_core 104. Repo tests: nano_core_manifest (314 cores) PASS, nano_core_lists 2 passed,
relay_cores_parity PASS, service_inventory 2 passed, iam_catalog 3, iam_map_aws 124, iam_engine_aws 130, iam_gcp_coverage 14,
iam_nano_hook 9, iam_unification PASS, iam_gate 31, iam_gcp_catalog_complete 5; `gen_mcp_matrix.py --check` up to date.

## Pre-existing failures (same on origin/v4-on-main, checked from a git archive of the trunk)
- test_capabilities: 122 FAIL ids on this branch vs 123 on the trunk, no id fails only here (bedrock*, azure.*, gcp.* probes).
- test_backends_registry: 2 failed on both (gcp, azure). On this branch the lists also name the new services without a backends entry
  (gcp: dlp, identity-platform; azure: managed-hsm, purview) - owner of those branches should add entries.
- test_iam_aws_gaps (1 error) and test_iam_azure_gaps (6 errors): need live services, error on the trunk too.

## Open issues
- [x] backends entries added (wave 2)
- [ ] Re-run scripts/security_integration_merge.sh whenever a source branch lands new commits
