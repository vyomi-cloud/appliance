# v4/cli-check-failure-detail

**Goal:** a red CLI suite in Release checks must say WHY, not only which checks failed.

**Problem:** `tests/release/cli_crosscheck.py` recorded, for a failing suite, only the check names (`.split(" :: ")[0]`), dropping the reason. In the v4.1.2 re-run (run 46179986174) `nano-cli` failed `gcp-container: 0 passed, 14 failed` and neither the log nor the artifact held gcloud's error, so the cause could not be read from CI.

**Change:** the result detail now starts with `first failure: <the first [FAIL] block in full>` (the smoke scripts pass the CLI's whole output as the reason after ` :: `, which can span lines, so the block runs to the next PASS/FAIL/N-A line, whitespace-collapsed, 700 chars), then `| all:` the names of every failed check (cap 1500 chars). Pass/fail logic is unchanged.

**Verified:** syntax + the formatting on a synthetic multi-line failure. NOT run against a real failing CLI suite (the Nano CLI check needs the relay on :8090, which a developer's own tunnel may occupy).
