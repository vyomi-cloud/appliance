# v4/tunnel-sandbox-mode

Owner: security-pack session - Started: 2026-12-21 - Base: origin/v4-on-main (0cd9d3a83) - Status: built, tested on a hosted runner, not merged

## Purpose
Close the two holes found while testing the security pack's lockdown (design paper section 17.7). With the real tunnel as the sandbox's only exit, code
inside the sandbox could (1) fetch the internet through `/egress`, (2) re-pair the tunnel through `/reset` (Origin and Host are plain headers a non-browser
client can forge) and (3) register as the Nano tab and answer its own requests. Separately, any web page open on the user's laptop could do (3) too:
the WebSocket upgrade on `/register`, `/vm` and `/db` had no Origin check.

## Architecture
`packaging/tunnel/bin/vyomi-tunnel.mjs`:
- `forwardToTab()` is the old "send the request to the tab, relay the answer" block, extracted unchanged.
- Sandbox mode: `VYOMI_WORKLOAD_PORT` (+ `VYOMI_WORKLOAD_HOST`, default 127.0.0.1) starts a second HTTP server that only calls `forwardToTab()`. No `/health`, `/egress`,
  `/reload`, `/reset`, gateway or Mesh routes, no `upgrade` listener, 64 MiB body cap. Start-up refuses a non-loopback `RELAY_HOST` or equal ports (exit 2).
- Origin check on the `/register`, `/vm`, `/db` upgrades: a present Origin must be vyomi.cloud / localhost / 127.0.0.1 (or listed in `VYOMI_TUNNEL_ORIGINS`); no Origin passes.
`wasm/relay/local-relay.mjs` (the dev relay copy) gets the same origin check. Tests: `wasm/relay/test-tunnel-sandbox.mjs` (8 tests).

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| A second listener for the workload | One port with a path deny-list (the filter used in the first test) | A deny-list must mirror the tunnel's own URL parsing (dot segments, absolute-form targets) and every new control route; a separate listener has no control routes to forget |
| Origin check lets "no Origin" through | Require an Origin | Command-line clients and every existing relay test send none; browsers always send one, which is what closes the web-page hole |
| Origin check does NOT protect against local non-browser code | - | A local process can forge any header; that case is what the workload port is for |
| Mesh routes are not on the workload port | Serve them too | The Mesh plane needs a session token and the user's ssh link; a sandbox has no business there. Revisit for Mesh enterprise compute |

## Open issues
- [ ] `/egress` still answers any web page that passes CORS (it is allow-listed to package hosts, so low impact). Restricting it to the Vyomi origins needs a check that no Nano host runs on another origin.
- [ ] Any web page can still send simulator API calls to the control port's HTTP side (CORS `*` and private-network allow are deliberate for the SDK/health beacon).
- [ ] The tunnel version is not bumped and nothing is published to npm (owner decision).
- [ ] The runner-to-browser link (how a GitHub runner reaches a simulator in the user's browser) is still undesigned.

## Testing
`WS_PKG=<ws> node --test wasm/relay/test-tunnel-sandbox.mjs`: 8 pass. Existing tunnel, Mesh, gateway-egress, keeper and launcher tests (16 files) pass; `scripts/sync_tunnel_bin.py` in sync.
GitHub-hosted runner (private test repo, no secrets), namespace + nftables lockdown, stand-in tab, tunnel from this branch with no filter in front: `/egress` answered by the tab (9 bytes) instead of
github.com (30,211 bytes before), `/reset` forwarded not executed, no WebSocket registration (200, not 101), foreign-origin registration refused (403), tunnel killed = every call fails.
Not run: a real Nano tab in a browser, Windows.
