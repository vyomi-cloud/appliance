# v4/security-aws-config

Owner: claude session (security-aws-config) - Started: 2026-12-11 - Base: origin/v4-on-main (20a76de47) - Status: ready for integration (Nano/Pyodide run not done)

## Purpose
AWS Config in the AWS v4 console and on the wire: recorder and delivery channel basics, config rules with live compliance over the simulator's own resources, and conformance packs with two built-in templates. Grep of origin/v4-on-main found no earlier Config work (only an unrelated GCP "config" slice).

## Architecture
- `core/aws_config_core.py` (stdlib only, Pyodide-safe, vendored to `wasm/core/` via `wasm/build_cores.py` CORES and the three relay/boot lists). `handle(store, target, body, inventory=, read_s3=)` serves JSON 1.1 `StarlingDoveService.*`. State: `store.account["config"]` of the S3 ObjectStore (recorders, channels, rules, packs, tags), so it persists with buckets and rides Nano's store snapshot.
- Inventory: `collect()` = `secscan_core.aws_collect` (buckets, SGs, instances, DBs, users, trails) + EBS volumes, KMS CMKs (state, rotation), root access keys, per-bucket effective Block Public Access, public-read policy, SSL-only policy. The router builds it in `AwsWireRouter.config_inventory()` from `self.s3/vpc/rds/iam/kms/lam`.
- Evaluation is LIVE on every read (no cache, no lag); `StartConfigRulesEvaluation` only stamps the evaluation time. 15 managed rules in `MANAGED_RULES`; anything else (other managed ids, CUSTOM_LAMBDA, CUSTOM_POLICY) is stored and reports INSUFFICIENT_DATA with LastErrorCode `Vyomi.Unsupported`.
- Conformance packs: template (JSON, or the YAML subset AWS sample packs use, parsed by `parse_yaml`) -> one rule per `AWS::Config::ConfigRule`, named `<rule>-conformance-pack-<id>`, pack-owned (cannot be edited/deleted alone). Built-ins `Operational-Best-Practices-for-Amazon-S3`, `CIS-Style-Foundations` via Vyomi-only `VyomiListConformancePackTemplates` / `VyomiGetConformancePackTemplate` (+ `VyomiListManagedRules`).
- Router: signing name `config` and target prefix `StarlingDoveService` -> svc `config` (`core/aws_wire_router.py`).
- Console: `consoles/src/aws/services/config/index.jsx` (Dashboard, Rules + resources-in-scope modal, Resources, Conformance packs + deploy), registry entry in Management & Governance; `wasm/v4/aws` rebuilt.
- Capabilities `core/capabilities/aws/config.json` (config.rules / config.packs / config.recorder, all `limited`) + `backends/aws.json` entry; inventory regenerated.
- IAM (rule 14): `config` added to `AWS_PREFIXES`, `core/iam_catalog/aws/config.json` (+ wasm copy), service_map entry, `config` added to `gen_iam_aws_routes.py` MODELS and spliced into `aws_routes_data.py`; request-map coverage 95.1% (floor 95).
- MCP: `gen_mcp_matrix.py` run; `mcp_matrix.json` and `mcp_caps.json.gz` committed.

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Evaluate live on read from the stores | store results on a schedule / on resource events | no hook into every service's mutations; always correct; Config's lag is not worth simulating |
| Own inventory = secscan `aws_collect` + extras | duplicate the store walking | one place knows the store shapes; Security Hub and Config agree |
| Custom rules stored but INSUFFICIENT_DATA | run Lambda for CUSTOM_LAMBDA | not trivial (needs the rule-evaluation callback `PutEvaluations` loop); labelled unsupported |
| Vyomi-only `Vyomi*` ops for built-in templates | fake an S3 URI for AWS sample packs | AWS sample packs are not redistributable here; the templates are Vyomi subsets, labelled so |
| S3 default encryption counts only when set | treat all buckets as SSE-S3 (real S3 since 2023) | consistent with Security Hub S3.4 in this simulator; documented |
| `config` IAM slice, floor 95 | `catalog: none` | the API is a real IAM service; the wire is mapped from botocore |

## Open issues
- [ ] Not run on Nano (Pyodide + service worker on :8099) or the headless Docker stack; only host Python (3.9 and the portal venv) and the in-process `AwsWireRouter`. The Nano lists were edited and `build_cores.py` import-closure check passed. (owner: next session / integrator)
- [ ] Console page built (esbuild ok) but never rendered in a browser; no Playwright check. (owner: integrator)
- [ ] `aws_routes_data.py`: only the `config` entry was spliced in from botocore 1.42.97 (host Python 3.9 cannot install 1.44.9, the version in the file header); regenerate with botocore 1.44.9 on a newer Python when convenient.
- [ ] `iam_catalog` was fetched from the AWS service reference; the refresh also rewrote ~20 unrelated slices, which were reverted to keep the diff to `config`.
- [ ] Rule fidelity is grade C: no differential test against real AWS Config; S3 public-read ignores ACLs; IAM user resource ids are names; the simulator has no root access key.
- [ ] Not built: aggregators, org rules/packs, remediation, EventBridge evaluation events, history/configuration items, advanced queries, Parameters/intrinsics in pack templates, `GetResourceConfigHistory`.
- [ ] `SESSION-CLAIMS.md` row added on this branch; the trunk copy must be updated by the integrator.

## Testing
- `tests/conformance/test_aws_config_core.py` (72 checks: recorder/channel errors, every managed rule's verdicts, live remediation, scope/parameters, custom rules, paging, tags, JSON + YAML + S3-URI packs, pack filters/summary/delete) and `tests/conformance/test_aws_config_wire.py` (11 checks through the real `AwsWireRouter`: bucket/KMS/SG created over their own wires are evaluated; remediation reflected; pack over the wire) - green.
- Regression: test_secscan_core/wire, test_endurance_aws_observability_core, pytest on test_iam_onboarding_gate, test_service_inventory, test_nano_core_manifest, test_capabilities, test_iam_map_aws, test_iam_engine_aws, test_iam_aws_gaps (278 passed); `gen_mcp_matrix.py --check` and `gen_service_inventory.py --check` clean.
- NOT run: Nano on :8099, headless Docker, a real boto3/aws-cli client, a browser render of the console page.
