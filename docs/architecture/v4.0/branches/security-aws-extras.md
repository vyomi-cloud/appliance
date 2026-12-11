# v4/security-aws-extras

Owner: claude (security lane, wave 2) - Started: 2026-12-12 - Base: origin/v4-on-main (20a76de47) - Status: in progress (cores, wire, consoles built and tested offline; browser and real-SDK checks open)

## Purpose
Add three AWS security services that were absent from the trunk: Amazon Verified Permissions (Cedar-evaluated authorization), Amazon Security Lake (data lake with OCSF-normalised CloudTrail / Security Hub data in the simulator S3) and AWS Firewall Manager (admin, policies, compliance over the simulated Organization). Gap check done first: WAFv2 and Network Firewall already exist (see below); nothing for these three existed on origin/v4-on-main or any sibling `v4/security-*` branch (grepped).

## Architecture
- `core/verifiedpermissions_core.py` - JSON 1.0 (`VerifiedPermissions.*`, signing `verifiedpermissions`), state `store.account["avp"]`. Evaluation uses the existing Cedar seam (`core/cedar_wasm_shim.py`: cedarpy on host/Mesh, cedar-wasm on Nano); no evaluator was written. Policy ids of the store are mapped back from Cedar's `policyN` ids.
- `core/securitylake_core.py` - rest-json (signing `securitylake`), state `store.account["securitylake"]`. `ingest()` normalises the CloudTrail ring (`cloudtrail_events_core`) and Security Hub ASFF findings (`secscan_core`) to OCSF and writes `aws/<SOURCE>/<ver>/region=/accountId=/eventDay=/<id>.gz.parquet` into the lake bucket through `s3_object_core.put_object`; Parquet via the `rds_core._resolve_parquet_writer()` hook (pyarrow on the appliance), JSON lines otherwise. Vyomi-only `/vyomi/securitylake/{ingest,records,query}`.
- `core/fms_core.py` - JSON 1.1 `AWSFMS_20180101.*` and rpc-v2-cbor (reuses `cloudwatch_core.cbor_*`), state `store.account["fms"]`; accounts from the simulated Organizations (`iam.extras["org"]`), resources from the secscan inventory.
- Wiring: `core/aws_wire_router.py` (`_SIGNING`, `_TARGET_PREFIX`, FMS CBOR path, 3 dispatches, `_securitylake_source`, `_fms_accounts`, `_fms_resources`); Nano: `wasm/build_cores.py` + the three core lists.
- Console: `consoles/src/aws/services/{verifiedpermissions,securitylake,fms}` registered in `registry.js`. Security Lake labels follow `console-captures/aws/live/A-securitylake`; the Verified Permissions capture (`B-verifiedpermissions`) is a CodeCommit page and Firewall Manager has no capture, so those labels are from the API model.
- Knowledge: `core/capabilities/aws/*.json`, `backends/aws.json`, IAM catalog slices (fetched from the AWS service reference; Verified Permissions publishes no Operations map, so `operations` is hand-written: action = operation name, Batch* map to the single-item action), `service_map.json`, `aws_routes_data.py` (only the three prefixes spliced in, not regenerated), `wasm/service-inventory.json`, `wasm/iam-coverage.json`, `cmd/vyomi/mcp_*`.

## Gap check (WAFv2, Network Firewall, Security IR)
- WAFv2: served by `core/identity_core.py` (moto offline, `identity_native.py` on Nano); 36 of 64 botocore operations are not named in the native engine (rule groups, API keys, managed rule sets, permission policies, logging configuration list, sampled requests, events). No console service folder. Not changed here.
- Network Firewall: wire in `core/netfw*` + console `vpc/NetworkFirewallPages.jsx`; exists. DNS Firewall exists.
- Security IR: not built (not requested; absent).

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Reuse the Cedar seam (cedarpy / cedar-wasm) | A Python Cedar subset evaluator | One real engine, same decisions on both substrates |
| JWT signature not verified for IsAuthorizedWithToken | Fetching JWKS from the simulated Cognito | No trust path; labelled in capability text |
| Security Lake Parquet flat (nested OCSF as JSON strings) | pyarrow struct columns | The shared Parquet writer hook takes flat typed columns and works under Nano's hook |
| FMS evaluates, never deploys | Faking deployed web ACLs / SGs | Nothing would be real; compliance only over simulator SG/instance inventory |
| Splice routes data, not regenerate | Run gen_iam_aws_routes.py | Regeneration rewrites the whole file from another botocore version (merge conflict with every sibling branch) |

## Open issues
- [ ] Console not exercised in a browser (build only); no Nano :8099 run (owner: security lane)
- [ ] No real boto3 / aws-cli run against the wire (tests go through AwsWireRouter) (owner: security lane)
- [ ] AVP / FMS error codes for quota, state conflict and update-token mismatch unverified against AWS (owner: security lane)
- [ ] Nano: the cedar-wasm module must be loaded for Verified Permissions authorization; not run here (owner: security lane)
- [ ] Merge: `wasm/build_cores.py`, `nano-boot.js`, relay lists, `aws_routes_data.py`, `service_map.json`, `registry.js`, `backends/aws.json` and the wire router will conflict textually with the sibling security branches (all add to the same lines); re-run build_cores and gen_mcp_matrix on the merge
- [ ] Macie `/custom-data-identifiers/test` route-order fix requested by the coordinator lives on v4/security-aws-data-governance (file absent here) - not done from this branch

## Testing
- `PYTHONPATH=. <venv with cedarpy,pyarrow,cryptography> python tests/conformance/test_aws_security_extras.py` and `... --parquet`: 134 / 135 checks green (Verified Permissions lifecycle, Cedar decisions, STRICT, token auth; Security Lake lake/sources/OCSF objects read back from the lake bucket as Parquet and JSON lines/subscribers; FMS org, scope, compliance, JSON + CBOR).
- `CAP_ONLY=verifiedpermissions,securitylake,fms test_capabilities.py`: 7/7; `test_nano_core_lists.py`, `test_iam_catalog.py`: pass; `wasm/build_cores.py` import-closed checks pass; `gen_mcp_matrix.py --check` pass; `node consoles/build.mjs` builds.
- The full `test_capabilities.py` sweep shows pre-existing unrelated failures (bedrock / gcp vertex runtimes) on this base.
- NOT run: browser, Nano on :8099, real SDK/CLI, headless Docker stack.
