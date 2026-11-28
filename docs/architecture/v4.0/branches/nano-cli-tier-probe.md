# v4/nano-cli-tier-probe

**Problem (v4.1.2 re-run, run 46179986174):** Nano CLI `gcp-container` failed 0 of 14 in CI, twice, with `GKE ... requires the Pro, Max or Enterprise tier; the active tier is Free`. The same harness on the same released bundle passes 84/84 locally, and it passed in the first 4.1.2 run. The harness seeds a Max licence into IndexedDB (`nano-spaces/meta license_jwt`) for the relay worker; nothing checked that the seed was there when the CLI suites ran, so the failure had no readable cause.

**Reproduced locally by disabling the seed (`NO_TIER_SEED=1`):** exactly the CI signature, `gcp-container: 0 passed, 14 failed`, 83/84 overall, licence read back as `license_jwt empty`. So the CI failure means the licence is absent when the worker reads it. Why the seed is missing in CI on some runs is NOT known yet.

**Change (`tests/release/nano_cli_check.mjs`):** the seed is a function; before the CLI suites a probe asks the relay for GKE clusters (the tier gate answers before any routing). While it says Free it prints the licence read back from IndexedDB, re-seeds and retries every 8 s for up to `TIER_PROBE_SECS` (default 90; the worker re-reads the licence every 30 s). It always prints one `[tier-probe]` line with the final state and the read-back, and continues either way so the other checks still run. `NO_TIER_SEED=1` is a test hook for the failure path.

**Also (`wasm/ui-tests/validate-gcp-v4-intents.mjs`, redis):** after DELETE the check waits (up to 45 s) for the API to answer 404 before judging the console list. The v4.1.2 failure had the API still answering 200 about 12 s after the delete. Likely a slow-runner race, not reproduced (0 of 6 local failures), so unproven.

**Verified locally:** normal run 84/84 with `[tier-probe] ok ... tier=max`; no-seed run reproduces the CI failure and prints the diagnostics; gcp-redis suite 6/6. A developer's own tunnel on :8090 was untouched (harness uses ports 8191-8194).
**Not verified:** that this clears the CI failure. If the seed is lost for a reason a re-seed cannot fix, the `[tier-probe]` line in the CI log will say so.
