# v4/endpoint-url-tunnel-hint

Owner: <session / person> - Started: 2026-11-30 - Base: origin/v4-on-main (57f205343) - Status: in progress

## Purpose
Nano consoles show live endpoint URLs (127.0.0.1:8090 / relay.vyomi.cloud) that only work while `vyomi-tunnel` runs. Each such URL now gets an (i) icon; hovering says to start `npx vyomi-tunnel` and use the URL in the SDK/CLI/app.

## Architecture
`wasm/nano-url-hint.js` (classic script, MutationObserver) inserts a `.vy-urlhint` span after any text node containing a relay URL. Loaded only through `nanoChrome` in `consoles/build.mjs` (so Nano only); `wasm/v4/{aws,gcp,azure}/index.html` regenerated. Test: `wasm/ui-tests/nano-url-hint.mjs`.

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| One DOM-level script for all consoles | Per-component icons in ~100 URL fields across 3 UI toolkits | Covers every live URL at once, no per-service edits, Nano-only by load site |

## Open issues
- [ ] Only plain-text URLs get the icon; URLs inside inputs, <pre>/<code> are skipped on purpose (owner: next session)

## Testing
<what was run, where (Nano on :8099 / headless Docker), and the result; what was NOT run>
