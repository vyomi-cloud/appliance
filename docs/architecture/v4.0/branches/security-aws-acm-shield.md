# v4/security-aws-acm-shield

Owner: claude (security lane) - Started: 2026-12-11 - Base: origin/v4-on-main (20a76de47) - Status: in progress (core + console built, pushed; real-client and browser checks open)

## Purpose
Add AWS Certificate Manager and AWS Shield as substrate-free control planes (offline appliance and Nano share one core each), with console entries, capability text, IAM catalogs and regenerated MCP knowledge. Neither service existed on the trunk (grepped origin/v4-on-main: no acm/shield core; no ACM PCA either).

## Architecture
- `core/acm_core.py` - ACM JSON 1.1 (`CertificateManager.*`, signing name `acm`), state in `store.account["acm"]`, regional by the SigV4 credential scope. RequestCertificate with the DNS/EMAIL validation state machine (PENDING_VALIDATION -> ISSUED / VALIDATION_TIMED_OUT at 72 h), real-looking CNAME ResourceRecord, issued certificates are real X.509 signed by a per-account simulator CA (`cryptography`), Import (parsed, key-matched, re-import by ARN), Export (passphrase-encrypted PKCS#8), Describe/List/Get/Delete, tags, UpdateCertificateOptions, RenewCertificate (private), renewal eligibility + 60-day auto-renewal, Get/PutAccountConfiguration, InUseBy associations. Vyomi-only ops (clearly namespaced `Vyomi*`): VyomiApproveCertificate, VyomiAdvanceTime, VyomiAssociateCertificate/Disassociate, VyomiSetAutoValidateSeconds. Without `cryptography` (Nano) only RSA-2048 issues, self-signed, via the stdlib builder in `azure_keyvault_x509_core`.
- `core/shield_core.py` - Shield JSON 1.1 (`AWSShield_20160616.*`, signing name `shield`), state in `store.account["shield"]`: implicit Standard, Advanced subscription (1-year lock, auto-renew), protections + groups with per-type ARN validation, health checks, application-layer auto response, DRT role/log bucket, emergency contacts, proactive engagement, tags, empty attack data.
- Wiring: `core/aws_wire_router.py` (`_SIGNING`, `_TARGET_PREFIX`, dispatch), vendored to Nano by `wasm/build_cores.py` (+ nano-boot.js, nano-endpoint.html, relay-shared-worker.js lists).
- Console: `consoles/src/aws/services/acm` (Dashboard, Certificates incl. request/import/detail, Settings) and `shield` (Overview/subscribe, Protected resources, Events), registered in `registry.js`; labels follow `console-captures/aws/live/A-acm` (Shield has no capture, so Shield labels are from the real console's general layout and are unverified).
- Knowledge: `core/capabilities/aws/{acm,shield}.json`, `backends/aws.json`, `core/iam_catalog/aws/{acm,shield}.json` (+ routes data regenerated), `cmd/vyomi/mcp_*` regenerated.

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| DNS validation = simulated propagation delay (5 s) or explicit approve | Querying real DNS; Route 53 lookup | No Route 53 core on the trunk; real DNS would make offline tests flaky |
| Virtual clock (`VyomiAdvanceTime`) | Waiting real time / mocking time in tests | Renewal, expiry, timeout and commitment lock need to be exercisable |
| Per-account simulator root CA | Self-signed leaf per cert | Gives a real chain; honest that it is not publicly trusted |
| Usage via `VyomiAssociateCertificate` | Hooking ELB/CloudFront/API Gateway now | Those cores do not take certificate ARNs yet; the hook `associate_usage()` exists for them |
| ACME endpoints, Private CA, org lifecycle management not built | Stub pages | Not simulated; the console says so instead of showing fake UI |

## Open issues
- [ ] Shield CreateProtection without a subscription returns InvalidOperationException; the real error code is unverified against AWS (owner: security lane)
- [ ] No real boto3/aws-cli run against the wire yet (the test goes through AwsWireRouter) (owner: security lane)
- [ ] Console not exercised in a browser (build only); Shield console labels have no capture (owner: security lane)
- [ ] ELB/CloudFront/API Gateway should call `acm_core.associate_usage` and validate CertificateArn (owner: networking lane)
- [ ] `tests/conformance/test_capabilities.py` result: see Testing

## Testing
- `PYTHONPATH=. python tests/conformance/test_acm_shield_core.py` (python 3.13 venv with `cryptography`): all ok (ACM state machine, import/export, renewal, Shield subscription/protections/groups/DRT). Also ran the no-`cryptography` fallback by hand (RSA-2048 issues).
- `test_iam_catalog.py`, `test_nano_core_lists.py`, `wasm/build_cores.py` (import-closed checks), `gen_mcp_matrix.py --check`: pass. `node consoles/build.mjs`: builds.
- NOT run: browser smoke, Nano on :8099, real SDK/CLI client, headless Docker stack.
