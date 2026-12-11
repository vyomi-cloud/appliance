# v4/security-aws-data-governance

Owner: claude (session security-aws-data-governance) - Started: 2026-12-11 - Base: origin/v4-on-main (20a76de47) - Status: in progress, ready for review

## Purpose
Four AWS security/governance services as substrate-free cores on the simulator S3 and the existing Vyomi security rule engine: Macie2 (sensitive-data discovery + policy findings), Detective (graphs + investigations derived from GuardDuty-style findings), Audit Manager (frameworks, assessments, evidence from simulator state) and Signer (profiles + signing jobs over S3 with a labelled HMAC stand-in). Each has a v4 AWS console module, capability JSON, backends entry and IAM catalog slice.

## Architecture
- `core/macie_core.py`, `core/detective_core.py`, `core/auditmanager_core.py`, `core/signer_core.py`: rest-json dispatchers `dispatch(store, method, path, body, ...)` returning `{status, headers, body}`. State lives in `store.account["macie" | "detective" | "auditmanager" | "signer"]` (persisted with the S3 buckets, carried by Nano's snapshot).
- Wiring: `core/aws_wire_router.py` signing names `macie2`, `detective`, `auditmanager`, `signer` -> `_data_governance_serve`. Macie policy findings and Audit Manager evidence read `secscan_inventory()`; Detective reads `secscan_threats()` (Vyomi rules, grade C).
- Nano: cores added to `wasm/build_cores.py` and `wasm/nano-boot.js`; `python3 wasm/build_cores.py` regenerated `wasm/core`.
- Console: `consoles/src/aws/services/{macie,detective,auditmanager,signer}` + registry entries. Captures in console-captures/aws/live/A-* only show the pre-enable landing/get-started pages, so the "Get started / Enable" gate matches them and the inner pages follow the real console nav (Summary, S3 buckets, Jobs, Findings, Custom data identifiers; Investigations; Dashboard, Assessments, Framework/Control library, Reports; Signing profiles, Signing jobs).
- IAM: catalog slices `macie2`, `detective`, `auditmanager`, `signer` (fetched from the AWS Service Reference), routes merged into `core/iam_engine/aws_routes_data.py`, service_map entries, coverage regenerated (all 100%).
- Capability JSON `core/capabilities/aws/{macie,detective,auditmanager,signer}.json` + backends entries; MCP files regenerated.

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Detections are regex + checksum rules labelled Vyomi rules (grade C), findings carry `vyomiDetector`/`vyomiGrade` | Pretend to be Macie's managed engine | Honesty rule; the simulator has no ML |
| Macie jobs run synchronously at creation | Async job runner | Deterministic, no scheduler in Nano |
| Macie policy findings recomputed from bucket posture, cleared when fixed | Persist forever | Mirrors the posture, simple |
| Signer signature = HMAC-SHA256 stand-in, scheme `vyomi-hmac-sha256-standin`, labelled in the object envelope and every API response | Real RSA/ECDSA with ACM certificates | No PKI backing; a fake PKI signature would be a false green |
| Audit Manager frameworks are two small subsets over 8 checks; control mappings use AWS Config rule names as keywords | Embed full CIS/NIST | Only what the simulator can evaluate |
| Detective investigation = join over secscan findings for the entity | Fabricate a behavior graph | No log ingestion exists |
| IAM routes merged for the four prefixes only (botocore 1.42.97 available locally, committed file is 1.44.9) | Regenerate the whole file | Avoids a whole-file diff from a version skew |

## Open issues
- [ ] Console modules compile (esbuild) but were not rendered in a browser on :8099 (owner: next session)
- [ ] Not exercised against real boto3/AWS CLI; tests drive the wire with SigV4-scoped raw requests
- [ ] Detective UntagResource, Audit Manager update ops, Macie findings filters/archive, Signer permissions + Lambda code-signing integration not built
- [ ] Headless Docker substrate not run (core is shared through AwsWireRouter; no container dependency)
- [ ] Pre-existing failures: test_backends_registry gcp/azure (aisearch, foundry, waf missing entries) are not from this branch

## Testing
`PYTHONPATH=. python3 tests/conformance/test_aws_data_governance_core.py` (offline, in-memory AwsWireRouter, 100+ checks), `CAP_ONLY=macie.,detective.,auditmanager.,signer. python3 tests/conformance/test_capabilities.py` (14/14), `test_iam_onboarding_gate`, `test_service_inventory`, `gen_iam_coverage.py --check`, `gen_mcp_matrix.py --check`, `test_malware_scan_core`, `test_secscan_wire` (regression). NOT run: browser UI, real SDKs, Docker stack.
