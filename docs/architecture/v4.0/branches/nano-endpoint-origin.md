# v4/nano-endpoint-origin

**Goal:** the in-browser Nano console must show simulator URLs (the local relay), never the real cloud host.

**Bug (reported on v4.1.2):** SQS queue detail showed `https://sqs.us-east-1.amazonaws.com/123456789012/<queue>`. Reproduced on the 4.1.2 Nano bundle: `CreateQueue`, `GetQueueUrl` and `ListQueues` all returned the AWS host.

**Cause:** `wasm/sw.js` `handleWire` forwards the request headers to the router, but a service worker never sees `Host`, so `core/public_origin.origin()` was empty and `core/sqs_core.py` (and every other `origin() or <real host>` site) fell back to the real host. `scripts/check_endpoint_urls.py` probes the router directly with a Host header, so it could not catch this path.

**Fix:** `handleWire` sets `x-forwarded-host: 127.0.0.1:8090` / `x-forwarded-proto: http` when absent (the same address `consoles/src/common/connect.js` `sdkEndpoint()` gives for Nano). Requests that already carry `x-forwarded-host` are untouched.

**Test:** `wasm/ui-tests/nano-endpoint-origin.mjs` (suite `nano-ui-aws-endpoint-origin`): QueueUrl is not `amazonaws.com`, is on the relay, matches across Create/Get/List, and round-trips into `GetQueueAttributes` and `SendMessage`.

## Round 2: audit through the service worker (16 probes, all drivers verified to return 2xx)
`wasm/ui-tests/nano-endpoint-audit.mjs` (suite `nano-ui-endpoint-audit`, STRICT: a probe that cannot be driven fails the suite - no silent skips) creates one resource per
URL-emitting service through `/_wire` exactly like the console and scans the URL it hands out. Verdicts: PASS = relay host; FAIL = real cloud host or empty; NOT-DRIVEN = call errored.

| | released v4.1.2 | this branch |
|---|---|---|
| SQS QueueUrl (create/list), SNS Unsubscribe/SigningCert URL, API Gateway invokeUrl + OpenAPI, ECR, OpenSearch, CloudFront, ALB, GCS selfLink/mediaLink, Cloud Run uri | all FAIL (real host) | PASS |
| Azure Storage primaryEndpoints, Cosmos documentEndpoint, App Service host | FAIL (empty / real host) | PASS |
| total | 0 / 16 | 16 / 16 |

Second cause (Azure): Nano's ARM requests do not pass through `AwsWireRouter` - `nano-boot.js armGuarded` drops the headers and `wasm/providers/registry.py _arm_dispatch` calls `AzureArm` directly - so the router's `azure-arm` response rewrites (App Service host, Cosmos documentEndpoint, storage primaryEndpoints) never ran on Nano.
Fix: those rewrites moved into ONE helper, `core/public_origin.patch_arm_response`, called by the router (unchanged behaviour, `scripts/check_endpoint_urls.py` still green) and by `_arm_dispatch` with the relay origin the service worker passes. `arm._base` is deliberately NOT changed (the console polls LRO URLs from the page).

## Verified
- Audit 16/16 on this branch (0/16 on a clean 4.1.2 worktree). `scripts/check_endpoint_urls.py` router probe unchanged. SQS+SNS UI<->SDK round trips 8/8; Azure storage and home/resource-group UI suites 0 failures; real queue detail page shows the relay URL.

## Not verified / known gaps
- Services outside the 16 probes (Service Bus, Key Vault, Azure SQL `tcp:` strings, DAX, Redshift, ElastiCache, Monitor DCE, scm/Kudu - see real-endpoint-urls.md "Left") were not audited.
- Console features that fetch such a URL from the page (cross-origin to the relay) were not exercised.
- Not run on vyomi.cloud / a Mesh; headless Chromium against the local Nano bundle only. Full nano-ui / nano-cli suites not run on this branch.

## Round 3: the `nano-ui-azure-metrics` failure in the v4.1.2 Release checks (run 46168214393)
- The failing check was exactly one: `Key vault Metrics tab opens a real chart page`; the captured page text was the Azure Home welcome screen, i.e. the test read the page before the Metrics route rendered.
- The test did `go(...)`, a fixed `sleep(2500)`, then one `body()` read. It passes 7/7 locally on both the released 4.1.2 bundle and this branch, so this is consistent with a slow-runner timing race; it was NOT reproduced, so that cause is likely but unproven.
- Fix (test only, `wasm/ui-tests/azure-actions/shell.mjs`): wait up to 30 s for the Metrics page content (`poll`) before asserting. The assertion itself is unchanged.
- The ten `no driver <svc>` lines in that CI log are normal (printed locally too) and not the cause.
- Not run: the full Nano suites on this branch. The runner machine had a live `vyomi-tunnel` on 127.0.0.1:8090 and the Nano page code hardcodes that address, so a local full run could register test pages with a real relay. Run them on CI (or in a container) instead.
