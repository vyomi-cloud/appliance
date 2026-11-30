# release-4.1.5

Cut from `origin/v4-on-main` (5c6ee03b5): 876ef8195 (endpoint-url tunnel hint), 2d6a3dd67 and 5c6ee03b5 (image-types line).

## Open issues
- Console text only; verified in a local Chromium run, not in a Mesh session.
- `nano-cli` `gcp-container` tier failure may recur in Release checks; the `[tier-probe]` line reports the cause.
- After the tag: sync the Nano bundle to the portal (`python3 wasm/vendor_to_portal.py --apply`, one portal PR).
