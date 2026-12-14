# v4/security-gaps-aws

Owner: claude (security gaps AWS) - Started: 2026-12-14 - Base: origin/v4-on-main (20a76de47) + origin/v4/security-integration (2b7ab4ec3, fast-forward) - Status: ready for review

## Purpose
Close five known AWS security gaps faithfully: WAFv2 CloudWatch metrics + CloudFront edge enforcement, AWS Config custom Lambda / Guard policy rules, Shield simulated-attack consistency,
the missing ACM operations of the current botocore model, and real asymmetric Signer signatures on Nano. Where the real behaviour cannot be reproduced the simulator returns the real
error / limit explicitly (never a fake success) and states it in the capability JSON.

## Architecture
| Gap | Where | Behaviour |
|---|---|---|
| WAF metrics | `core/waf_core.py` `_publish_metrics` (bound to the router's CloudWatch store via `bind_cloudwatch`) | every recorded evaluation (enforced traffic, `VyomiEvaluateRequest Record=true`) publishes `AWS/WAFV2` Allowed/Blocked/Counted/Captcha/ChallengeRequests, dimensions WebACL+Rule+Region (Region=Global for CLOUDFRONT scope), per rule, `Default_Action`, and `Rule=ALL`; honours `CloudWatchMetricsEnabled` |
| CloudFront enforcement | `core/cloudfront_dist_core.edge` | distribution's `WebACLId` ACL is evaluated first on `/_cf/<id>/...` (before method / behavior / origin); Block/CAPTCHA/Challenge answered with the WAF response (stock CloudFront 403 page unless a custom response body is set) |
| Config custom Lambda | `core/aws_config_core.py` (PutEvaluations, PutExternalEvaluation, validation), `core/aws_config_adv_core.py` (`invoke_lambda_rules`), router `config_ctx` seams `lambda_check` / `lambda_invoke` | Lambda core invoked synchronously with the real event on new configuration items, PutConfigRule, StartConfigRulesEvaluation; results only via PutEvaluations (ResultToken); return value ignored; failures surfaced as LastErrorCode |
| Config custom policy | new `core/aws_config_guard_core.py` (registered in `wasm/build_cores.py` + `wasm/nano-boot.js`), `guard_rows` in the adv core | Guard 2.x subset evaluated live over every in-scope resource; unsupported syntax rejected at PutConfigRule |
| Shield | `core/shield_core.py` | attack data only from `VyomiSimulateAttack`; `VyomiSimulated` label on summaries/detail/stats; `AWS/DDoSProtection` metrics derived from the same record (24 samples; max/sum equal the DescribeAttack counters) |
| ACM | `core/acm_core.py` | RevokeCertificate, TagResource/UntagResource/ListTagsForResource (non-certificate resources), ListCertificateDomainValidations, SearchCertificates; ACME / Member / Inventory families answer UnknownOperationException with the reason |
| Signer on Nano | `wasm/nano-boot.js`, `wasm/relay/relay-shared-worker.js`, `wasm/relay/nano-endpoint.html`, `wasm/fetch_pyodide.py` | `py.loadPackage("cryptography")` before the cores import, so `signer_core.HAVE_CRYPTO` is true and profiles use real ECDSA P-384/P-256 or RSA-2048 |

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Config rule results for Lambda rules live on the rule (`_customEvals`) and `evaluate_rule` stays stateless | a separate evaluation store | every read path (`_results`, compliance summaries, conformance packs, aggregators, EventBridge compliance-change events) already goes through `evaluate_rule`, so they all see Lambda/Guard verdicts |
| Lambda invoked synchronously inside the Config API call | background thread / queue | there is no scheduler in the simulator; synchronous keeps results deterministic and testable; documented |
| Guard implemented as a separate subset engine with explicit rejection | embedding cfn-guard (Rust) / accepting anything | cfn-guard is not available in Pyodide; silently passing unsupported rules would be a fake green |
| Shield metrics derived from the simulated attack record only | background generator | no real attack feed exists; the label + consistency requirement means one source of truth |
| ACME/Member/Inventory ops are NOT faked | stub responses | they are in the current botocore model (the brief's "ACME is not an ACM API" does not hold for botocore 1.44.23: CreateAcmeEndpoint etc. exist); building a managed ACME server is out of scope, so they fail with UnknownOperationException and a reason |
| `cryptography` loaded eagerly on Nano (about 7 MB) | lazy loading | `signer_core` (and ACM/KMS cores) probe for it at import time and `loadPackage` is async |

## Open issues
- [ ] Nano browser boot with `loadPackage("cryptography")` is not exercised in a browser (Node Pyodide 0.26.2 proves sign/verify; boot time +7 MB and the effect on the other `cryptography`-aware cores in a tab need a manual check on the localhost portal :8099) (owner: whoever runs Nano UI validation)
- [ ] Config periodic (ScheduledNotification) Lambda rules run only on PutConfigRule / StartConfigRulesEvaluation (no timer)
- [ ] The offline appliance real Lambda runtime calling PutEvaluations over HTTP during the synchronous invoke was verified only with the in-process sandbox transport (Docker appliance not started in this session)
- [ ] WAF rule-group inner rules report metrics under the referencing rule's MetricName (no RuleGroup / RuleGroupRule dimensions); bot / Captcha-response metric families not emitted
- [ ] ACM ACME endpoints, organization member-certificate ops and certificate inventory (about 35 operations) are not implemented
- [ ] `tests/conformance/test_wire_cloudfront_dist.py::test_distribution_lifecycle_and_validation` fails on the base too (DomainName is `localhost:1/_cf/...`, expects `.cloudfront.net`): pre-existing, untouched

## Testing
Run with a venv (boto3, fastapi, uvicorn, pytest, cryptography); `CLOUDLEARN_STATE_FILE=/tmp/x.sqlite3 PYTHONPATH=.`:
- new: `tests/conformance/test_security_gaps_aws_{waf,config,shield,acm,signer}.py` (3 + 8 + 3 + 8 + 5 tests, all pass)
- regression: `test_waf_core` (13), `test_aws_config_core` (72 checks), `_wire` (34), `_wave2` (230), `test_acm_shield_core`, `test_acm_pca_attach_shield_attacks`, `test_aws_data_governance_*`, `test_lambda_core`, `test_cloudwatch_core`, `test_elbv2_*`, `test_cloudfront_keys`: green
- `tests/conformance/test_security_docker_routing.py` (real `server.app` over TestClient): 107/107
- `tools/security_diff/run.sh test` 49 passed; `run.sh inproc` 23/23 vyomi ok (no Docker appliance was running; nothing started on :8099)
- Pyodide 0.26.2 under Node: `cryptography` 42.0.5 loaded, `signer_core` signed with ECDSA P-384 inside Pyodide and the host cryptography library verified it
Not run: a Docker appliance (`run.sh live`), browser Nano boot.
