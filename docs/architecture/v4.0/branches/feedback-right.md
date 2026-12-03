# v4/feedback-right

Owner: <session / person> - Started: 2026-12-03 - Base: origin/v4-on-main (0d697b5d5) - Status: in progress

## Purpose
Share-feedback floating button back on the right side, higher up (140px) so it clears the create-form primary action bar that caused it to be moved left in d9761f903.

## Architecture
consoles/feedback-widget.js: .vyfb-btn right:16px;bottom:140px, .vyfb-pop right:16px;bottom:186px. wasm/v4/*/feedback.js and index.html hash rebuilt with node build.mjs.

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Right, 140px up | Right at 64px; conditional side switching | 64px overlaps the form action bar; switching would jump around |

## Open issues
- [ ] UI suites that click the form primary action need a re-run on the real stack (owner: owner)

## Testing
<what was run, where (Nano on :8099 / headless Docker), and the result; what was NOT run>
