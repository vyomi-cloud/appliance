# v4/audit-runner-format

**Problem:** Release checks for 4.1.3 and 4.1.4 reported `nano-ui-endpoint-audit` as failed ("NO CHECKS RAN") although the audit itself said "16 pass, 0 fail, 0 not driven" and exited 0. `tests/conformance/hourly/run_suites.py` scores a suite from `PASS`/`FAIL` lines; the audit printed only markdown table rows (`| ✅ PASS | ...`) which its regex does not match, so the suite scored 0 of 0 = red.

**Fix:** the audit also prints one `PASS <probe>: <detail>` / `FAIL <probe>: <detail>` line per probe. Verified: a local run exits 0 and the runner's own `count()` returns (16, 0) on that output.
**Not verified:** a CI run of the suite (effect shows on the next Release checks / nightly run). Test-only, no bundle change.
