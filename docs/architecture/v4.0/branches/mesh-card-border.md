# v4/mesh-card-border

Owner: <session / person> - Started: 2026-12-03 - Base: origin/v4-on-main (0d697b5d5) - Status: in progress

## Purpose
Removes the full-width divider line under the buttons when the Mesh card (#vy-bw) is expanded, on all three clouds.

## Architecture
wasm/mesh-widget.js: `#vy-bw .foot` loses its border-top (padding kept).

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Drop the border, keep the spacing | Shorten the line | Owner asked for no line | 

## Open issues
- [ ] Not verified in a browser (owner: owner)

## Testing
<what was run, where (Nano on :8099 / headless Docker), and the result; what was NOT run>
