# v4/ir-link-overlap

Owner: <session / person> - Started: 2026-12-03 - Base: origin/v4-on-main (87f3d31df) - Status: in progress

## Purpose
The fixed "Issue reporting" link (bottom-right, bottom:6px) sat on top of the Nano footer bar's Start/Stop tunnel button, so clicking Start tunnel opened the issue-reporting dialog instead. The link now sits above the footer bar.

## Architecture
wasm/issue-reporter.js (single source): boot() injects `body:has(#nano-foot) #vyomi-ir-link{bottom:42px !important}`. wasm/v4/*/issue-reporter.js and the ?v= hash in wasm/v4/*/index.html regenerated with `cd consoles && node build.mjs`.

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Lift the link above #nano-foot with a :has() rule | Move it into Settings; hide it in Nano | Keeps the entry point, no layout JS, no change when there is no footer |

## Open issues
- [ ] Portal copy (app/nano) needs `python3 wasm/vendor_to_portal.py --apply` on a portal topic branch (owner: owner)

## Testing
<what was run, where (Nano on :8099 / headless Docker), and the result; what was NOT run>
