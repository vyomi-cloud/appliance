# v4/security-aws-data-governance

Owner: claude (session security-aws-data-governance) - Started: 2026-12-11 - Base: origin/v4-on-main (20a76de47) - Status: wave 2 done, ready for review

## Purpose
Four AWS security/governance services as substrate-free cores on the simulator S3 and the existing Vyomi security rule engine: Macie2 (sensitive-data discovery + policy findings), Detective (graphs + investigations derived from GuardDuty-style findings), Audit Manager (frameworks, assessments, evidence from simulator state) and Signer (profiles + signing jobs over S3 with a labelled HMAC stand-in). Each has a v4 AWS console module, capability JSON, backends entry and IAM catalog slice.

## Architecture
- `core/macie_core.py`, `core/detective_core.py`, `core/auditmanager_core.py`, `core/signer_core.py`: rest-json dispatchers `dispatch(store, method, path, body, ...)` returning `{status, headers, body}`. State lives in `store.account["macie" | "detective" | "auditmanager" | "signer"]` (persisted with the S3 buckets, carried by Nano's snapshot).
- Wiring: `core/aws_wire_router.py` signing names `macie2`, `detective`, `auditmanager`, `signer` -> `_data_governance_serve`. Macie policy findings and Audit Manager evidence read `secscan_inventory()`; Detective reads `secscan_threats()` (Vyomi rules, grade C).
- Nano: cores added to `wasm/build_cores.py` and `wasm/nano-boot.js`; `python3 wasm/build_cores.py` regenerated `wasm/core`.
- Console: `consoles/src/aws/services/{macie,detective,auditmanager,signer}` + registry entries. Captures in console-captures/aws/live/A-* only show the pre-enable landing/get-started pages, so the "Get started / Enable" gate matches them and the inner pages follow the real console nav (Summary, S3 buckets, Jobs, Findings, Custom data identifiers; Investigations; Dashboard, Assessments, Framework/Control library, Reports; Signing profiles, Signing jobs).
- IAM: catalog slices `macie2`, `detective`, `auditmanager`, `signer` (fetched from the AWS Service Reference), routes merged into `core/iam_engine/aws_routes_data.py`, service_map entries, coverage regenerated (all 100%).
- Capability JSON `core/capabilities/aws/{macie,detective,auditmanager,signer}.json` + backends entries; MCP files regenerated.

## Wave 2 (2026-12-12)
- Macie: jobs are asynchronous (RUNNING until `POST /vyomi/clock/advance {seconds}`; 30 virtual s per job, scan at completion, scheduled jobs re-run per period, pause/resume/cancel honoured); findings filters = archive rules (ARCHIVE archives now and for new findings; NOOP/edit/delete unarchives; `POST /vyomi/findings/archive` manual); automated discovery (configuration, classification scope, inspection template, resource profiles, per-bucket sensitivity score by a Vyomi formula, runs on the same clock); TestCustomDataIdentifier honours keywords/ignore words/distance (the route was shadowed by `/custom-data-identifiers/{id}` in wave 1 and is fixed); object formats CSV/TSV (cell occurrences), JSON/JSONL (jsonPath records), zip, tar/tgz, gzip (members, 200 / 32 MiB / 2 levels).
- Detective: UntagResource; indicators enriched (TTP_OBSERVED from a fixed rule->MITRE table, RELATED_FINDING_GROUP); Vyomi extensions `/vyomi/finding-groups`, `/vyomi/entity-profile`, `/vyomi/investigate` (IP or any ARN).
- Audit Manager: UpdateControl/UpdateAssessmentFramework/UpdateAssessmentControlSetStatus/UpdateSettings (wave 1 had `PUT /settings` unrouted), delegations, manual evidence (text or simulator S3 object) + GetEvidence/GetEvidenceFolder/GetEvidenceFileUploadUrl, reports = real PDF + HTML twin in the destination bucket (GetAssessmentReportUrl, DeleteAssessmentReport), PCI DSS / HIPAA / SOC 2 Vyomi subsets, 14 checks named after AWS Config rules; `config_eval` bridge: when `core/aws_config_core` (branch v4/security-aws-config) and `AwsWireRouter.config_inventory` exist, the same rule identifier is evaluated there (4 checks have evidence only through it).
- Signer: Add/Remove/ListProfilePermissions (revision ids, `vyomiCallerAccount` extension drives cross-account checks), real ECDSA P-384/P-256 and RSA-2048 signatures via `cryptography` (public key + `openssl dgst` verified), HMAC stand-in kept and labelled when the library is missing, Lambda code-signing-config link (read side) and `/vyomi/verify`.
- Tests: `tests/conformance/test_aws_data_governance_wave2.py` (run under a Python with and without `cryptography`).

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Detections are regex + checksum rules labelled Vyomi rules (grade C), findings carry `vyomiDetector`/`vyomiGrade` | Pretend to be Macie's managed engine | Honesty rule; the simulator has no ML |
| Macie jobs are RUNNING until the Vyomi clock is advanced (explicit extension call), scan at completion | Wall-clock thread / timer | Deterministic tests, Nano has no background threads; the job scans the objects present at completion |
| Macie policy findings recomputed from bucket posture, cleared when fixed | Persist forever | Mirrors the posture, simple |
| Signer: real ECDSA/RSA over the payload when `cryptography` imports, no certificate chain, scheme in every response; HMAC stand-in (`vyomi-hmac-sha256-standin`) fallback | Fake ACM/PKI certificates | A real signature verifiable outside with the public key, but never claim a trusted chain; Nano may lack the library |
| Audit Manager frameworks are two small subsets over 8 checks; control mappings use AWS Config rule names as keywords | Embed full CIS/NIST | Only what the simulator can evaluate |
| Detective investigation = join over secscan findings for the entity | Fabricate a behavior graph | No log ingestion exists |
| IAM routes merged for the four prefixes only (botocore 1.42.97 available locally, committed file is 1.44.9) | Regenerate the whole file | Avoids a whole-file diff from a version skew |

## Open issues
- [ ] Console modules compile (esbuild) but were not rendered in a browser on :8099 (owner: next session)
- [ ] Not exercised against real boto3/AWS CLI; tests drive the wire with SigV4-scoped raw requests
- [x] Wave 2 built: Detective UntagResource, Audit Manager update ops/delegations/manual evidence/PDF reports, Macie filters/discovery/async jobs, Signer permissions + real signing + Lambda link (read side)
- [ ] Wave 2 consoles compile (esbuild, packages external) but were not rendered in a browser; `wasm/v4`/`static/v4` bundles not rebuilt on this branch (trunk integrator)
- [ ] `config_eval` bridge to `core/aws_config_core` is written against that branch's `evaluate_rule`/`MANAGED_RULES`/`config_inventory` names and only tested with a fake; verify after both branches meet on the trunk (the router must define `config_inventory`)
- [ ] Vyomi extension paths (`/vyomi/...`, `vyomiCallerAccount`) have no IAM mapping: under enforce mode they need `allowUnmapped`
- [ ] Pyodide package list for Nano does not include `cryptography` (signing falls back to HMAC there); Nano wave-2 not run in a browser
- [ ] Lambda does not verify signature bytes or revocation (core/lambda_core only checks the declared profile version ARN)
- [ ] Headless Docker substrate not run (core is shared through AwsWireRouter; no container dependency)
- [ ] Pre-existing failures: test_backends_registry gcp/azure (aisearch, foundry, waf missing entries) are not from this branch

## Testing
`PYTHONPATH=. python3 tests/conformance/test_aws_data_governance_core.py` (offline, in-memory AwsWireRouter, 100+ checks), `CAP_ONLY=macie.,detective.,auditmanager.,signer. python3 tests/conformance/test_capabilities.py` (14/14), `test_iam_onboarding_gate`, `test_service_inventory`, `gen_iam_coverage.py --check`, `gen_mcp_matrix.py --check`, `test_malware_scan_core`, `test_secscan_wire` (regression). Wave 2: `PYTHONPATH=. python3 tests/conformance/test_aws_data_governance_wave2.py` (HMAC mode on system python, full asymmetric + openssl checks under a venv with `cryptography`). NOT run: browser UI, real SDKs, Docker stack, Nano.
