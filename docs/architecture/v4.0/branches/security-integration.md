# v4/security-integration

Owner: security-integration session - Started: 2026-12-12 - Base: origin/v4-on-main (20a76de47) - Status: wave 3 merged (11 branches incl. aws-waf-ir), repeatable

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

## Wave 3 (2026-12-12): gcp-behavior, azure-behavior and the new aws-waf-ir
`aws-waf-ir` (WAFv2 single engine + Security Incident Response) is now in the script's branch list (after aws-extras).
Merged origin tips (all ancestors of HEAD): diff-harness 2f70538fa, aws-config 6adb98ad5, aws-acm-shield c9aa5ad7e, aws-data-governance 2edd984f5,
aws-extras 1a1a72cce, **aws-waf-ir 51b5ffd13**, **gcp-behavior 20a4c52e4**, **azure-behavior a3a2abacf**, gcp-azure-data b3a78c55b, azure-purview d94351a2a, layer 06e70b166.
Nothing else moved since wave 2.

Conflicts:
- aws-waf-ir: registry.js, aws_wire_router.py, backends/aws.json, aws_routes_data.py (JSON union, WAF 69 + Security IR 25 operations), gen_iam_aws_routes.py,
  gen_iam_catalog.py (AWS_PREFIXES), SESSION-CLAIMS, nano-boot.js, generated files: all auto-resolved by the resolver.
- gcp-behavior: `core/aws_wire_router.py`, the Binary Authorization dispatch call. Ours added the `gcp-dlp` branch right after it, theirs added
  `clusters=` / `upload_time=` to the binauthz call. Resolved by hand, keeping both. Rest: generated + core lists.
- azure-behavior: generated only (mcp_caps, iam_engine manifest, wasm/v4 azure bundle). Auto.
Integration bugs fixed: `tests/conformance/test_nano_core_lists.py::test_orgpolicy_gate_survives_a_missing_module` asserted the inline `_orgp = None` gate;
gcp-behavior replaced that gate with `gcp_security_enforce.orgpolicy_gate` (which swallows its own errors and returns None), so the test now accepts either form
(the branch itself fails this test; not caused by the merge). `gen_iam_coverage` needed a rerun for the two new AWS services (WAF, Security IR; 35/37 enforceable, no floor bump).

Backends registry: the aws-waf-ir branch brought its own `wafv2` and `securityir` entries, so nothing new was needed; `test_backends_registry` aws and gcp pass.
Azure still fails only for `aisearch`, `foundry`, `waf`: the azure `waf` (Front Door WAF) failure persists and is also on the trunk.

### Wave-3 test numbers
Python 3.13 scratch venv (cryptography cedarpy pyarrow boto3 moto fastapi uvicorn pytest pyjwt; PYTHONPATH=repo root; a fresh CLOUDLEARN_STATE_FILE for the wire-router tests,
otherwise a polluted default state makes test_waf_core / test_identity_core fail with duplicate items).
All green: test_security_diff 30 + rest 19; acm_shield 2, acm_pca_attach_shield_attacks ok; aws_config core 72 / wave2 230 / wire 34; aws_data_governance core + wave2 ok;
aws_security_extras 3; waf_core 13; securityir_core 3; azure_managedhsm 57 + 56; azure_purview 102 + 95; azure_security_behavior ok, azure_security_core PASS,
azure_security_wave3 PASS; gcp_dlp 43 + 57; gcp_security core 104 / wave2 96 / wave3 124 (script count, PASS=124).
Repo suites identical to a git archive of origin/v4-on-main: nano_core_manifest PASS (328 cores vs 301 on the trunk), nano_core_lists 2, relay_cores_parity PASS,
service_inventory 2, iam_catalog 3, iam_engine aws 130 / azure 62 / gcp 75, iam_gate 31, iam_gate_gaps 13, iam_gcp_catalog_complete 5, iam_gcp_coverage 14, iam_map aws 124 / azure 94 / gcp 67,
iam_nano_hook 9, iam_state_nano 11, iam_unification PASS, iam_modes 22, identity_core 21, identity_native 7, azure_identity_core PASS.
`gen_mcp_matrix`, `gen_iam_coverage`, `gen_service_inventory`, `gen_tier_pills`, `gen_nano_usage_routes` all `--check` clean.
test_capabilities full sweep: 1500/1583 claims hold here vs 1415/1498 on the trunk, 83 FAIL ids on both, identical set (the one-id differences in the raw diff,
apigateway.rest.api and wafv2.evaluation, came from a missing PyJWT in the venv and pass otherwise; CAP_ONLY=wafv2,securityir -> 8/8).
Pre-existing on the trunk: test_capabilities 83 ids (s3.*, ec2.*, kms.custom-key-store-keys, rds.exports-to-s3, ...), test_iam_events 1 failure, test_backends_registry azure aisearch/foundry/waf,
test_iam_aws_gaps / test_iam_azure_gaps (need live services), test_gcp_iam_unified (collection error).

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

## Docker path fixes
The smoke test of the merged branch on the real Docker appliance (image `vyomi/appliance:tfstudio-local`, this worktree's `core/ providers/ routes/ services/ server.py`
mounted read-only) found engines that Nano and the in-process router reach but the Docker routing layer did not. Root causes and fixes:

| Bug | Root cause | Fix |
|---|---|---|
| B1 GCP Cloud Armor / backendServices 404 | `/compute/v1/*` is claimed by `routes/gcp_firestore_compute_unified.py` (`_compute_native` -> `compute()` -> `dispatch_service("gcp_compute")`), which never runs `gcp_security_core.pre` or the router's `gcp_wire_ext.fallback` | `_compute_native` hands `gcp_security_core.handles(path)` paths to the shared router, and any compute call the compute engine answers with an "unwired" 404/501 (`gcp_wire_ext.looks_unwired`) to the router's gap-filler (backendServices, setSecurityPolicy). Instance / disk / network behaviour is untouched. |
| B1 `/_gclb/`, `/_privateca/` NoSuchBucket | fell to the S3 catch-all (first segment read as a bucket) | `routes/aws_s3._ROUTER_PATH_PROVIDERS`: those prefixes (and `/azure-data/managedhsm/`, `/azure-data/purview/`, same cause) go to the shared router in their cloud's space |
| B2 macie2, detective, auditmanager, signer, securitylake 404/405 | `_ROUTER_REST_SERVICES` (SigV4-scope table for REST services) did not list them; also `security-ir` and `fms` (rpc-v2-cbor `/service/AWSFMS_20180101/`); the table was assigned twice, the second assignment silently dropping `inspector2` | one consolidated tuple with all of them. JSON/Query services (acm, acm-pca, config, wafv2, shield, verifiedpermissions, fms JSON) were already served by the generic `service_of` fallback on `POST /` |
| B3 Macie2 `/findings` | `_register_secscan` registers `/findings` for Security Hub and served any other scope as an S3 bucket | a scope in `_ROUTER_REST_SERVICES` (macie2, inspector2) goes to the shared router |
| B4 Sentinel on a generic store | `providers/azure_services._handle_arm_inner` calls `azure_arm_ext_core.route` first; for `workspaces/{ws}/providers/Microsoft.SecurityInsights/...` it fell into `_generic_ext` (any body stored verbatim, no KQL validation, no kind/etag/lastModifiedUtc), and `azure_operationalinsights_core.handles` swallows every `workspaces/*` chain | `_core_owned_extension`: Sentinel chains and policy states / remediations / exemptions go to `_handle_core_arm` (same order as `AzureArm.handle`) before the generic store |
| B4 NRT rules never fired on Docker | `handle_arm` recorded the audit feed but never called `azure_sentinel_core.on_event` | fire-on-event hook added after `record_call` |
| other Azure bypasses | the catalog PUT/DELETE and the public-IP ext route skipped core hooks | `azure_netsvc_core.validate/after_put/before_delete/on_delete` for catalog types (firewall policies, WAF, DDoS, private endpoints, vnets), public-IP ddosSettings validation before the ext store, `azure_policy_ext_core.delete_denied` (policy denyAction) on DELETE |
| Managed HSM / Purview data planes | `/azure-data/managedhsm|purview/...` were an S3 bucket "azure-data" | see `_ROUTER_PATH_PROVIDERS` above (ARM side already reached the core engine) |

Also: duplicate JSON key `azure.vms.backup` removed from `core/capabilities/azure/vms.json` (the first, shadowed copy; the later one always won, so no
behaviour change; also on the trunk), MCP knowledge regenerated.

Not changed (pre-existing, same on the trunk): the catalog PUT still skips the netcfg / lbcore / diskcore / cfgext / sqlbk validators that `AzureArm.handle` runs
(those predate this branch); the host-header data planes (`*.managedhsm.azure.net`, `*.purview.azure.com`) are routed by the core middleware only, use the
`/azure-data/...` path form on Docker.

Tests: `tests/conformance/test_security_docker_routing.py` (FastAPI TestClient on the real `server.app`, 88 checks: the route tables, every REST service by SigV4
scope, Cloud Armor + backendServices + `/_gclb` + `/_privateca`, Org Policy evaluateRequest, Binary Authorization, Sentinel validation / metadata / NRT, DDoS,
firewall policy, WAF, denyAction, Managed HSM, Purview). 38 of its checks fail on the pre-fix HEAD (6de15fd3e), all 88 pass now.
Live: `tools/security_diff/run.sh live http://127.0.0.1:9340` on a clean container: 23/23 (before the fixes: 20/23, Macie2 + both Cloud Armor cases failed).

## Final smoke fixes
Bugs found by the final smoke test of the merged branch on the Docker appliance (image `vyomi/appliance:tfstudio-local`, this worktree's `core/ providers/ routes/ services/ server.py`
mounted read-only, port 9360). Root cause and fix per bug:

| # | Bug | Root cause | Fix |
|---|---|---|---|
| 1 | GCP DLP console "Coming soon", `unknown capability id gcp.dlp.inspect` | `consoles/src/gcp/kit/Capability.jsx` imported `cap_dlp` and listed it in `BY_SERVICE` but never spread it into `REGISTRY` | spread added; `tests/conformance/test_console_capability_registry.py` (all three clouds): every imported capability JSON is spread, every id a console page references resolves |
| 2 | Detective `get_investigation` / `list_indicators` rejected client-side | `StartInvestigation` returned a 17-char hex id; the model is exactly 21 digits (`^[0-9]+$`) | `_inv_id()` makes 21 digits |
| 3 | Audit Manager report id | `uuid4().hex` (32 chars); the model is a 36-char UUID | `str(uuid4())` |
| - | other ids | walked: Macie2, Signer, Security Lake, FMS, Security IR, Verified Permissions, ACM PCA, WAFv2, Config ids were already model-valid | `tests/conformance/test_security_model_ids.py` drives real boto3 clients over the in-process router, validates every id-like output member against the botocore min/max/pattern, and replays the returned ids into the next call (the client-side validators); FMS / Security IR / Macie jobs need an org admin, a membership or a bucket and are only checked by their own suites |
| 4 | Security Lake `CLOUD_TRAIL_MGMT` ingest `{}` on Docker | two routers: the front doors and `POST /` CloudTrail LookupEvents record into `appliance_router()`'s ring, while Security Lake (REST, SigV4 scope in `_ROUTER_REST_SERVICES`) is served by `new_services_router()` whose own `trail_events` was empty | `mount_new_services` shares the appliance router's ring list with the new-services router (one CloudTrail ring per appliance) |
| 5 | BigQuery REST not routed | `/bigquery/v2/...` and `/upload/bigquery/v2/...` were not in the catch-all's GCP first-segment list (`routes/aws_s3._serve`), so the first segment was a bucket | `bigquery`, `upload` added; routes to `core/gcp_bigquery_core` through the shared router (`_gcp_service`). VPC-SC (all perimeter forms), Org Policy (dataset create hooks) and DLP BigQuery inspect + risk jobs verified live. First-segment audit of 16 more families in `test_security_docker_routing.py` |
| 6 | VPC-SC project number mismatch | three number schemes: Resource Manager / `gcp_project` (`123456789012`), Cloud Run hash (`project_number`), Resource Manager id-hash; perimeters used only the Cloud Run hash | `core/gcp_project.number_of()/forms()` = the one number of the space's project (id, real number and both pseudo-numbers are one project); `gcp_security_core._pnum`, `gcp_resourcemanager_core._project_number` use it; perimeter resources also accept `projects/{project_id}`; DLP BigQuery table refs resolve a project number to the id |
| 7 | Org Policy not enforced live on Cloud SQL / Cloud Run / Functions / GKE | the gate lived in `wire_ingress.dispatch_service` for six services only | `core/middleware._gcp_orgpolicy_response`: one request-level gate for every GCP create/update that matches `gcp_orgpolicy_core._ROUTES` (the same table `policies:evaluateRequest` uses); the per-service gate skips when it already ran (`ORGPOLICY_DONE`). Functions v1 added to the table (flat body). `policies:evaluateRequest` also sets the gcs context (HTTPS / HMAC hooks). `tests/conformance/test_orgpolicy_live_consistency.py`: for all 39 enforced constraints evaluateRequest says DENY and the live create is 412, and both allow once the policy is removed |
| 8 | Custom constraint `resource.sizeGb > 100` missed `"500"` | REST clients emit int64 as strings; CEL compare raised and the constraint treated that as "no hit" | `_int64ify` coerces numeric strings of int64-named fields (`*Gb`, `*Count`, `*Size`, `*Seconds`, ...) before the CEL runs; never names or ids |
| 9a | ACM PCA audit report unknown op | not implemented | `CreateCertificateAuthorityAuditReport` (JSON / CSV of issued + revoked certificates written to an existing S3 bucket under `audit-report/<caId>/`), `DescribeCertificateAuthorityAuditReport` (CREATING on first describe, SUCCESS afterwards); capability text updated |
| 9b | ELBv2 `create_listener` accepted `.../certificate/nope` | `acm_core.validate_certificate` treated any ARN that is not an ACM certificate id as an IAM server certificate | an `arn:aws:acm:` ARN that is not a certificate id raises notfound, ELBv2 answers `CertificateNotFound` |
| 9c | Binary Authorization decision log empty | `platforms/gke:admissionEvaluate` recorded only with `"record": true` | records by default; `"record": false` is the what-if; documented in `security-controls.json` |
| 9d | Cloud Armor "Evaluate request" / Enforcement "Send request" timed out in click | both buttons were `disabled` until a policy / backend service name was typed | first listed policy / backend service / access policy is preselected, buttons are never disabled; with nothing to choose the click shows what to choose (`Controls.jsx`) |
| 9e | Azure primary-flow buttons "not found" | `Enable JIT` and `Save contact` were disabled until a VM / email existed (all are real labelled Fluent `<button>`s; "Create" in the dialogs is disabled until a name is typed by design) | both enabled, with an inline error when the input is missing. Dialog Create buttons keep the standard disabled-until-valid form behaviour |

### Side effect check: the "Start tunnel" button (relay bar of the consoles served by `consoles/nano_preview.mjs`)
`consoles/src/common/nano-foot.html` -> the button only talks to a browser SharedWorker (`wasm/relay/relay-shared-worker.js`); it runs no shell command and
installs/starts/stops no process. On click it sets `localStorage.nano_tunnel_on=1` (so every later view of that origin in that browser profile resumes the tunnel),
probes `http://127.0.0.1:8090/health` and, when the local `vyomi-tunnel` answers, opens `ws://127.0.0.1:8090/register` as a relay client for the in-browser Nano
engine (session id `nano-<random>` from localStorage, no tunnel key sent); only a non-localhost origin falls back to `wss://relay.vyomi.cloud/register`. It cannot
have started or changed the tunnel process; at most a WebSocket registration from the test browser was added to the tunnel's connection table and ends when that browser
closes. To check: `lsof -nP -iTCP:8090` lists the live connections; the browser profile used by the crawl holds `nano_tunnel_on`. Undo: close the crawl browser (drops the
socket), clear that profile's localStorage keys `nano_tunnel_on`, `nano_session`.

### Verification
Live on a clean Docker container (port 9360): Detective start/get/list-indicators round trip with the 21-digit id, Audit Manager report id (36 chars) + report URL, Security
Lake ingest returns the CloudTrail events, BigQuery REST + VPC-SC perimeters written with the Resource Manager number, the legacy hash and the project id (all enforce, 403),
DLP BigQuery inspect job and k-anonymity risk job (project number accepted), Org Policy 412 on Cloud SQL / Cloud Run (both with the project id and the project number in
the path), ACM PCA audit report CREATING -> SUCCESS. `tools/security_diff/run.sh live http://127.0.0.1:9360` on a clean container: 23/23.
Tests added: `test_console_capability_registry.py` (6), `test_security_model_ids.py` (6), `test_orgpolicy_live_consistency.py` (123 checks), 19 more in
`test_security_docker_routing.py` (107 total). Suites compared with a git archive of origin/v4-on-main (same suite, same python): identical except as follows. `test_elbv2_gap_sweep_core`
attached a made-up ACM ARN (`.../certificate/dummy`); real ELBv2 answers CertificateNotFound, the test now uses an IAM server certificate ARN.
Failing on the branch HEAD before this work and on the trunk: `test_backends_registry` (azure, 1 test), `test_acm_pca_attach_shield_attacks` (DeleteCertificateAuthority
ResourceInUseException is not in the installed botocore model).

## Open issues
- [x] backends entries added (wave 2)
- [ ] Re-run scripts/security_integration_merge.sh whenever a source branch lands new commits
