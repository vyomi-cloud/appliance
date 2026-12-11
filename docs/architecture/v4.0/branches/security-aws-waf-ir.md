# v4/security-aws-waf-ir

Owner: claude (security layer, wave 3) - Started: 2026-12-12 - Base: origin/v4-on-main (20a76de47) - Status: in progress (pushed, unmerged)

## Purpose
Close the AWS WAFv2 gap (a large part of the botocore operations was missing on one engine or the other, and there was no console) and add AWS Security Incident Response (service was absent), on both the offline appliance and Nano, with v4 consoles.

## Architecture
- Who served WAFv2 before: `core/identity_core.py` routed `AWSWAF_20190729.*` to moto's wafv2 backend on the appliance and to `core/identity_native.py` (pure Python, Nano) elsewhere. The native engine implemented about 28 ops and moto covered a different set; they disagreed on behaviour (managed groups, validation, labels).
- Now ONE engine: `core/waf_core.py` (stdlib only, loads in Pyodide) serves all 64 botocore ops plus Vyomi ops on both substrates. `AwsWireRouter` routes `wafv2` to `waf_core.handle(self.s3, ...)`; `identity_core.dispatch` and `identity_native.dispatch` delegate to it; identity_core keeps only Cognito. State: `store.account["wafv2"]` (persisted, carried by Nano's snapshot); rate counters, sampled requests and the log ring are in memory.
- Evaluation: priority order; byte match, geo, IP set, size, SQLi, XSS, regex, regex set, label match, rate-based (IP, forwarded IP, constant, custom keys, scope-down), And/Or/Not, managed group and rule group reference; Allow/Block/Count/CAPTCHA/Challenge, rule labels, overrides, custom responses. Enforcement: API Gateway stages (existing `identity_core.waf_check` now calls `waf_core.check_stage`) and the local ALB forward path `/elb/<name>/` (`routes/aws_elbv2.py` calls `waf_core.check_resource`). `VyomiEvaluateRequest` is the Vyomi-only evaluator (terminating rule, action, labels, response). Logging delivers to an S3 destination (one object per request) plus a ring (`VyomiListLogRecords`), with redaction and filter.
- Managed rule groups: small labelled Vyomi approximations of Common, SQLi, KnownBadInputs, AmazonIpReputationList (plus AdminProtection, Linux, AnonymousIp) with the real label names.
- Security IR: `core/securityir_core.py` (rest-json `/v1`, all 24 ops) over `store.account["security_ir"]`; router service `security-ir`; Vyomi-only `POST /v1/vyomi/cases/{id}/acknowledge`.
- Consoles: `consoles/src/aws/services/wafv2/**` (web ACLs with rule builder and JSON editor, associations, logging, test request, sampled requests; IP sets, regex sets, rule groups, managed groups, API keys) and `consoles/src/aws/services/securityir/**` (overview and membership, cases, case detail with status workflow, comments, attachments, activity log, settings). Registry ids `wafv2`, `securityir`.
- Onboarding: capability JSON `wafv2.json`, `securityir.json`; `backends/aws.json`; IAM catalog `security-ir.json` (fetched with `scripts/gen_iam_catalog.py`'s own `aws_service` from the AWS Service Reference) and refreshed `wafv2.json`; `aws_routes_data.py` hand-spliced for `security-ir` and `wafv2` only (botocore 1.44.23, no broad regeneration); `service_map.json` plus `gen_iam_coverage.py --bump-floors` (both 100%); `wasm/build_cores.py` and the Nano CORES lists; inventory and MCP outputs regenerated.

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| One new engine for both substrates, moto not used for wafv2 | Fill the gaps in identity_native and keep moto offline; wrap moto for the missing ops | Two engines already disagreed; moto cannot do labels, managed references or evaluation; a single core is the only way offline and Nano agree |
| Blob `SearchString` is base64 on the wire (decoded, raw fallback) | Treat as plain text | Matches boto3, the CLI and Terraform JSON |
| CloudFront ACL association is read from the distribution's `WebACLId`; `AssociateWebACL` rejects CLOUDFRONT scope | Accept distribution ARNs in AssociateWebACL | That is how real AWS associates CloudFront; evaluation resolves it through `VyomiEvaluateRequest` |
| UpdateCaseStatus only for Self cases and only the 4 modeled values; AWS cases are acknowledged by a Vyomi-labelled op | Auto-advance AWS cases | No AWS responders exist; never fake one |
| Attachments are metadata only and Verified at once | Pending state plus byte upload | No byte store; keeps the workflow usable |

## Open issues
- [ ] Console UI not exercised in a browser (the esbuild bundle builds; no Playwright run) (owner: next session)
- [ ] Nano-in-browser (Pyodide) run of waf_core / securityir_core not performed; the same stdlib-only module is vendored to `wasm/core` (owner: next session)
- [ ] Nano service-worker host routing for `security-ir` and `wafv2` not verified in a browser (owner: next session)
- [ ] CloudWatch WAF metrics (AllowedRequests / BlockedRequests) not emitted; no CloudFront data-plane enforcement; ALB enforcement only on the local `/elb/` path
- [ ] `scripts/gen_iam_catalog.py` AWS_PREFIXES line conflicts textually with `v4/security-aws-acm-shield` (both append a prefix): resolve at merge
- [ ] Capture `console-captures/aws/live/B-security-ir` is a CodeCommit page (wrong capture): the IR console follows the API model, not a capture

## Testing
Run in a venv (boto3 1.44.23, moto 5.2.7, fastapi, uvicorn): `tests/conformance/test_waf_core.py` (13 tests: every botocore op implemented, modeled error codes, CRUD, lock tokens and validation, WCU, managed catalogue, evaluation semantics including labels, groups, overrides and CAPTCHA, rate-based custom keys and managed keys, associations, logging with redaction and filter, sampled requests, API keys, CloudFront association, ALB hook, in-process dispatch), `tests/conformance/test_securityir_core.py` (3 tests: routing of all 24 ops, full lifecycle through real boto3, in-process dispatch), `tests/test_identity_native.py` (7), `tests/conformance/test_identity_core.py` (21, with and without `VYOMI_IDENTITY_NATIVE=1`), `test_service_inventory`, `test_iam_onboarding_gate`, `test_capabilities` (`CAP_ONLY=wafv2,securityir`). Not run: browser / Playwright, Nano Pyodide, the full capability sweep.
