# v4/mesh-collapsed-tunnel

Owner: AI session - Started: 2026-12-14 - Base: origin/v4-on-main (20a76de47) - Status: ready for review, not merged

## Purpose
With the Vyomi Mesh drawer collapsed, all three Nano consoles show the tunnel status, or a bar to set the tunnel up.

## Architecture
`wasm/mesh-widget.js` (`tcShown()` + the existing `#vy-tc` banner parked in the drawer's `.md-tchost`). `wasm/nano-mesh-drawer.js`: on service pages the drawer sits beside the left nav (AWS/GCP: offset + negative margin; Azure blades: inside `.vy-bcontent`). `wasm/v4/*/index.html` rebuilt for the script hash.

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Fallback bar only while collapsed | also when expanded | the expanded Mesh card already offers setup |
| `tcDecide` unchanged | new kinds inside it | it is exposed for callers and keeps its meaning |

## Open issues
- [ ] Not merged, not vendored to the portal.
- [ ] Not tried against a running tunnel.

## Testing
Service pages with a left nav (S3, Cloud Storage, Azure Monitor) collapsed and expanded, a simulated wrong-account tunnel, and page-to-page navigation. Width 1440 only.
Static serve of `wasm/`, headless Chrome, aws/gcp/azure with port 8090 blocked: collapsed shows the bar and opens the setup dialog; expanded shows none.
