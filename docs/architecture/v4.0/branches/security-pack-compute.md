# v4/security-pack-compute

Owner: architect (spec) - Started: 2026-12-14 - Base: origin/v4-on-main (20a76de47) - Status: spec ready, builders pending. Shared with portal branch portal/security-pack-portal; keep both copies identical below this line.

## Purpose
Let a non-enterprise security expert (the marketplace pack, design paper section 17, decision D1/D6/D7) run a real workload on their own GitHub Actions runner (or paste a command in Google Cloud Shell) while the simulator is Nano in their browser tab, with guardrails enforced on all traffic from that workload. The workload runs in the lockdown sandbox whose only exit is `vyomi-tunnel` sandbox mode (`VYOMI_WORKLOAD_PORT`). The piece that does not exist is the runner-to-tab link: a runner cannot be dialled and a tab cannot be dialled, so both dial OUT to a rendezvous relay hosted by the portal. This spec fixes that relay, the runner agent, the tab connector, and the user/partner/admin flows around it, and splits them into seven slices that parallel builders can build without touching the same file.

Wording rule (paper 17.3): the only allowed claim is "guardrails are enforced on all traffic from this workload". Never "behaves like AWS/GCP/Azure". Cloud Shell has no lockdown claim until it is tested (paper 17.7 open check).

## Assumptions (plain)
1. PARTNER (paper never defines it): a security vendor or consultancy that publishes "offerings" (a template repo reference + version + description: Terraform foundation, ~20-violation validation suite, detection pack) and invites users to them. A partner uses the same developer path as any user, has NO simulator controls and NO platform-admin rights, and sees only its own offerings, invitees and usage. Partners are created by the platform admin (not self-serve). Needs owner confirmation (Open issues).
2. ADMIN = the Vyomi platform owner/operator of the pack service (portal `user.is_admin`). It is NOT the paper's "separate admin path for simulator controls" (17.6); no Vyomi-only simulator calls are added here.
3. Portal runs as ONE process/instance (in-memory socket registry). Scale-out needs sticky routing or a shared bus (Open issues).
4. v1 sign-in is the portal's existing GitHub login (`cl_session` cookie). Google login and a Google-only reduced pack are deferred (paper 17.9). Cloud Shell is supported only as a pairing-code paste, with no lockdown guarantee.
5. The existing `vyomi-mesh` GitHub App is reused (user-to-server tokens via `app.mesh_session.valid_access_token`). It needs Actions: read and write plus Metadata: read plus Contents: read, granted on ONE repo (the user's copy of the template repo). That is a GitHub-side App settings change and re-consent the owner must do; code cannot do it.
6. The relay is HTTP-request/response only (same JSON frames as the Nano tab protocol). No AMQP/TCP bridging, no streaming bodies, no binary frames in v1.
7. The Docker appliance never runs on the runner (paper D7). The tab must stay open; no unattended CI/CD.

## Architecture

```
 user's browser tab (Nano + shared worker)          portal (FastAPI, single instance)          GitHub Actions runner (root, ubuntu)
   |  WSS /pack/relay/tab?session=ID                  |   pack_relay.py: pairs 1 tab + 1 runner    |
   |  first msg {type:"auth",secret:<tab_secret>}     |   per session, forwards text frames        |
   |<============ request frames <=====================|<=========== request frames <===============|  vyomi-tunnel (pack mode)
   |============> response frames =====================|============> response frames ============>|   WSS /pack/relay/runner
                                                                                                    |   Authorization: Bearer <runner_secret>
                                                                                                    |   workload port 10.200.0.1:PORT (veth)
                                                                                                    v
                                                                              netns "wl": untrusted workload, only exit = that port (nftables)
```

### 1. Rendezvous protocol (slice RELAY, portal)

Identities. A session is a row `pack_session` (below) with two independent secrets, both 32 random bytes, base64url, stored only as sha256 hex, compared with `hmac.compare_digest`: `tab_secret` (returned once to the browser at session creation) and `runner_secret` (returned once to the runner at pairing-code redemption). A role can only drive its own endpoint, so a runner secret cannot act as the tab and the reverse. Secrets are never logged.

Session creation (called by USERFLOW through `pack_core.create_session`, not an HTTP endpoint of RELAY): checks kill switch, quotas, one live session per user; inserts the row (state `created`, `expires_at = now + ttl`, ttl default 120 min, max 360 = the 6 h Actions cap); mints `tab_secret` and a pairing code (10 chars Crockford base32, single use, 15 min TTL, stored as sha256 in `pack_pairing`). Returns `(PackSession, tab_secret, pairing_code)`.

Endpoints (all in `app/pack_relay.py`, router `router`):

| Endpoint | Caller | Auth | Behaviour |
|---|---|---|---|
| `POST /api/pack/relay/redeem` body `{"code":"ABCDE23456"}` | runner agent or Cloud Shell script | the code | Single use. 200 `{"session_id","runner_secret","relay_url":"wss://<host>/pack/relay/runner","expires_at"}`; 404 `{"error":"invalid_code"}` (also for used/expired, no oracle); 403 `{"error":"kill_switch"}`; 429 `{"error":"throttled"}` (per client address, 10 attempts per 5 min, in-memory deque like `tunnel_pair`). Moves session to `paired`. |
| `WS /pack/relay/tab?session=<id>` | Nano shared worker | Origin in `PACK_TAB_ORIGINS` (default `https://vyomi.cloud,https://www.vyomi.cloud,http://localhost:8099`) AND first message `{"type":"auth","secret":"<tab_secret>"}` within 5 s | Browsers cannot set headers, so auth is the first message. Wrong/missing: close 4001. A newer tab for the same session replaces the old one (old gets close 4002 `superseded`). |
| `WS /pack/relay/runner?session=<id>` | `vyomi-tunnel` pack mode | `Authorization: Bearer <runner_secret>`; no Origin allowed (a browser Origin header is refused 403) | Wrong: close 4001. A newer runner dial replaces the old (old gets 4002), which also covers reconnect after a network blip. |
| `GET /pack/relay/health` | anyone | none | `{"ok":true,"kill_switch":bool,"live_sessions":n}` (n only, no ids). |

Control messages (JSON text, relay to either side, `type` key): `{"type":"hello","role":"tab|runner","session_id","expires_at"}` sent right after auth; `{"type":"peer","role":"tab|runner","state":"up|down"}` whenever the other side connects or drops; `{"type":"ping"}` every 25 s answered by `{"type":"pong"}` (no pong within 60 s: close 1011); `{"type":"close","code":<n>,"reason":"..."}` sent just before the relay closes the socket.

Data frames are the EXISTING Nano tab frames, forwarded byte-for-byte as text; the relay only validates that they are JSON objects under the size limit:
- runner to tab (request): `{"id":<int>,"method":"GET","path":"/","query":"a=b","headers":{...},"body":"<base64>"}`.
- tab to runner (response): `{"id":<int>,"status":200,"headers":{...},"body":"<base64>"}`.
- relay-generated error, sent to the runner in place of a response, always with header `x-vyomi-hub: 1`, body base64 of `{"error":"<code>"}`: 503 `no_tab` (no tab connected), 504 `tab_timeout` (no reply in 20 s), 429 `too_many_in_flight`, 413 `too_large`. The relay never forwards to a stale tab and never queues: fail closed.
- Binary frames are refused (close 1003). Text frames with unknown `type` are dropped.

Limits (constants at top of `pack_relay.py`): max frame 8 MiB (body 6 MiB), 64 in-flight request ids per session, 20 s per request, 1 tab + 1 runner per session, 5 s auth window, 30 sessions live per process (503 over that).

Expiry and close semantics. A sweeper (`pack_core.sweep_once(now)`, run every 30 s by `pack_core.start_sweeper()`) moves sessions to `expired` when `expires_at` passes (close 4003 `expired`), when no runner has redeemed within 15 min of creation, or when no tab has been connected for 10 min while the session is live (end reason `tab_gone`). Close codes sent to both sockets: 4001 bad auth, 4002 superseded, 4003 expired, 4004 revoked (admin or user stop), 4005 kill switch, 4006 quota, 1012 server restart. Clients must NOT auto-reconnect on 4001, 4003, 4004, 4005, 4006. When one side drops, the other gets `peer down`; the runner then answers every workload call with 503 (fail closed). A session ends when the tab says `{"type":"end"}`, the user presses Stop, the runner closes with 1000, or any expiry rule fires; on end the row gets `ended_at`, `end_reason`, byte and request counters, and `minutes`.

### 2. Runner agent (slice RUNNER, appliance packaging; netns/nft text from slice NETSIM)

New directory `packaging/tunnel/pack/`:
- `lockdown.sh up <port> | selfcheck | exec -- <cmd...> | down | print`. Requires root (GitHub-hosted Ubuntu). `up`: create netns `wl`, veth `vh`(10.200.0.1/30, host) / `vw`(10.200.0.2/30, in `wl`, default route via 10.200.0.1), disable IPv6 inside `wl` via sysctl, apply nft text from `lockdown_nft.py --port <port>` (table `inet vyomi`, input and forward at priority -10: from `vh` only `tcp dport <port>` accepted, everything else dropped with counters; first `nft delete table inet vyomi` so it is re-runnable). `exec`: `ip netns exec wl setpriv --reuid=65534 --regid=65534 --clear-groups --no-new-privs env -i <allowlist> <cmd>`; allowlist sets `AWS_ENDPOINT_URL`/`CLOUDSDK_*`/`AZURE_*` endpoint pins to `http://10.200.0.1:<port>`, dummy credentials, PATH, HOME; it never passes `GITHUB_TOKEN`, runner secret, or real cloud credentials. `down`: kill tunnel, delete table, delete netns (idempotent, safe under `if: always()`). `print`: dry-run, prints the commands and nft text without executing (this is what local tests exercise).
- `selfcheck.sh`: run inside `wl` as the workload uid before user code; exit non-zero if ANY of these is open: TCP 1.1.1.1:443 and 8.8.8.8:53, UDP DNS, system DNS, 169.254.169.254, 168.63.129.16, a host service on the runner's own IP, IPv6 any, `/var/run/docker.sock`, `sudo -n true`. Prints `RESULT|<name>|open|blocked` lines (the format of the proven `probe.py`/`attack.py`). Then it must also confirm the workload port answers (tunnel up).
- `agent.sh <code> <relay_base>`: `npm i -g vyomi-tunnel@<pinned> ws@8` (pin = first version containing pack mode, set in the file as `TUNNEL_VERSION`); `::add-mask::` the code; `curl -fsS -X POST <relay_base>/api/pack/relay/redeem -d {"code":...}`; writes `runner_secret` to `/run/vyomi-pack/secret` (root, 0600; the workload uid cannot read it); `lockdown.sh up`; starts the tunnel OUTSIDE the netns as root with `VYOMI_WORKLOAD_HOST=10.200.0.1 VYOMI_WORKLOAD_PORT=<port> RELAY_PORT=8090 VYOMI_PACK_RELAY=<relay_url> VYOMI_PACK_SESSION=<id> VYOMI_PACK_SECRET_FILE=/run/vyomi-pack/secret`; waits for `peer up`; runs `selfcheck.sh`.
- `vyomi-pack-runner.yml.template`: copy-paste workflow for the user's template repo (NOT under `.github/workflows` of the appliance repo, so it never runs on appliance CI). `on: workflow_dispatch` inputs `code`, `relay_url`, `ttl_minutes`; `permissions: contents: read`; `timeout-minutes: 355` (fits the 6 h cap); steps: checkout, setup-node, `agent.sh`, `lockdown.sh exec -- bash pack/workload.sh`, and `if: always()` `lockdown.sh down`.
- `cloudshell.sh <code> <relay_base>`: redeems the code, pins `gcloud`/SDK endpoints to the tunnel, refuses to continue if `GOOGLE_APPLICATION_CREDENTIALS` or a real `gcloud` account is set. Prints "no network lockdown on Cloud Shell: guardrails apply to calls that use this endpoint only". It makes NO enforcement claim.

Tunnel changes (`packaging/tunnel/bin/vyomi-tunnel.mjs`, new `sandbox-dial.mjs`, mirrored to `wasm/relay/` through `scripts/sync_tunnel_bin.py` after RUNNER checks what that script covers): in pack mode (`VYOMI_PACK_RELAY` set) `forwardToTab` sends the JSON frame over the dialled runner WebSocket to the relay instead of the local `tabs` Set, and matches replies by `id`. If the relay link is down it answers 503 and NEVER falls back to a local tab. The pack dialler reads the secret from the file once at start, reconnects with backoff 1,2,4,...,30 s, stops on close codes 4001/4003/4004/4005/4006, and exits the process on those so the workload port goes dead (fail closed). The workload listener keeps its no-control-routes, no-upgrade rule; the dial route is not reachable from the workload.

### 3. Tab connector (slice TAB, appliance wasm)
- `wasm/relay/relay-shared-worker.js`: third mode `pack` beside local/cloud. Entered by `postMessage({type:"pack-connect", relay_ws, session_id, secret, expires_at})` and left by `pack-disconnect`. In pack mode the register socket is `relay_ws + "?session=" + session_id` (not 127.0.0.1:8090 and not relay.vyomi.cloud), the first message is `{type:"auth",secret}`, then the existing `onmessage` frame handler runs UNCHANGED (request frame in, response frame out). It handles `hello`, `peer`, `ping` (reply `pong`), `close`. Reconnect with backoff 1..30 s until `expires_at`, except on close 4001/4003/4004/4005/4006. 4002 means another tab took over: show "taken over by another tab" and do not reconnect. The 30 min idle pause is disabled in pack mode (session TTL governs). Local and pack mode are mutually exclusive.
- `wasm/pack-link.js` (new, `window.VyomiPack`): `start({runner_kind, offering_id})` calls `POST /api/pack/sessions` with cookies, forwards `{relay_ws, session_id, secret, expires_at}` to the shared worker, and exposes `status()`, `stop()`, `onchange(cb)`; state machine `idle -> creating -> waiting_runner -> live -> ending -> ended|error`, published on `BroadcastChannel("vyomi-pack")` as `{state, session_id, peer_runner, code, expires_at}`. The tab secret lives in memory only (not localStorage).
- `wasm/pack-panel.js` (new): small panel (start, stop, state, countdown, Cloud Shell command with the code when `runner_kind=cloudshell`). Mounting it into `wasm/labs/labs.js` or any HTML page is NOT done by TAB; the lead wires one `<script>` line (reported).

### 4. Flows (portal)

USER flow (slice USERFLOW, `app/pack_user.py`, page `/pack`, template `app/templates/pack_user.html`):
1. Sign in with GitHub (existing portal login; no new code).
2. Install the GitHub App on ONE repo: `GET /api/pack/github/install-url` returns the App install URL (reuse `mesh_session` helpers where their signatures fit, else small own function) with permissions Actions R/W, Contents R, Metadata R. `POST /api/pack/repo` body `{"repo":"owner/name"}` verifies with the user token that the repo exists, the App is installed on it, and the workflow file `.github/workflows/vyomi-pack-runner.yml` exists; stores it in `pack_user_setting`. Errors: `not_connected`, `not_installed`, `workflow_missing`, `permission_missing`.
3. Start: `POST /api/pack/sessions` body `{"runner_kind":"actions|cloudshell","offering_id":null|int,"ttl_minutes":120}`. Calls `pack_core.create_session`; for `actions` dispatches the workflow with inputs `{code, relay_url, ttl_minutes}` via the `GitHubClient.dispatch_workflow` pattern of `mesh_session` (the code is passed only to GitHub, never returned to the browser); for `cloudshell` returns the paste command `curl -fsSL <portal>/pack/cloudshell.sh | sh -s -- <code>`. 201 `{"session_id","state":"created","tab_secret","relay_ws":"wss://<host>/pack/relay/tab","expires_at","pairing_command"|null}`. Errors: 403 `kill_switch`, 402/429 `quota_exceeded` (with `which`), 409 `session_live`, 502 `dispatch_failed`.
4. Status: `GET /api/pack/sessions/{id}` returns `{session_id,state,runner_kind,tab_connected,runner_connected,expires_at,minutes_used,run_url}`; `GET /api/pack/sessions` lists mine (last 20); `GET /api/pack/me` returns `{email, github:{connected,installed,repo,login}, entitlements:[offering], active_session, quotas, kill_switch}`.
5. Stop: `POST /api/pack/sessions/{id}/stop` ends the session (close 4004), cancels the workflow run through `GitHubClient.cancel_run` when `run_id` is known (best effort), audits `session.stop`.
Cookie-authenticated mutating routes require header `X-Requested-With: vyomi-pack` (cheap CSRF guard).

PARTNER flow (slice PARTNERFLOW, `app/pack_partner.py`, page `/partner/pack`, template `app/templates/pack_partner.html`; caller must be a `pack_partner_member` of the partner in the path, else 403):
- `GET /api/pack/partner/me` partners I belong to.
- Offerings: `GET|POST /api/pack/partner/{pid}/offerings` (body `{slug,title,description,template_repo,workflow,version}`), `PATCH .../offerings/{oid}`, `POST .../offerings/{oid}/publish`, `.../retire`. Only `published` offerings can be started.
- Invite users: `POST /api/pack/partner/{pid}/invites` body `{"email","offering_id"}` returns `{invite_id, accept_url:"<portal>/pack/invite/<token>"}` (token shown once, stored hashed, 7 day expiry); `GET .../invites` lists with status `pending|accepted|revoked|expired`; `DELETE .../invites/{id}` revokes. `POST /api/pack/invites/accept` body `{"token"}` (any signed-in user; the signed-in email must match the invited email, else 403 `email_mismatch`) creates a `pack_entitlement` and marks accepted. The partner page re-fetches the invite and member lists every 5 s and on `BroadcastChannel("vyomi-pack-invites")` messages posted by the accept page, so an accepted invite appears at once in the partner's original tab (owner rule).
- Quotas (read-only for the partner; set by admin): `GET /api/pack/partner/{pid}/quotas` returns `{max_concurrent, sessions_per_month, minutes_per_month, used_sessions, used_minutes}`. Enforced in `pack_core.check_quota` for every session started under that partner's offerings.
- Usage: `GET /api/pack/partner/{pid}/usage?from=YYYY-MM-DD&to=YYYY-MM-DD` returns `{sessions, minutes, active_now, per_user:[{email,sessions,minutes}], per_offering:[{offering_id,sessions,minutes}]}` aggregated from `pack_session`.
Direct users without a partner get platform defaults (`pack_setting` keys `default_max_concurrent=1`, `default_sessions_per_day=20`, `default_minutes_per_month=3000`).

ADMIN flow (slice ADMINFLOW, `app/pack_admin.py`, page `/admin/pack`, template `app/templates/pack_admin.html` extending `_admin_shell.html` with `nav='pack'`; every route requires `user.is_admin`, not org admins; API returns 401/403 JSON, page redirects like `admin_console._gate`):
- Kill switch: `GET /api/admin/pack/kill-switch` returns `{on, reason, since, by}`; `PUT` body `{"on":true,"reason":"..."}`. When turned on: stores in `pack_setting` (`kill_switch`, `kill_switch_reason`), calls `pack_core.kick_all(4005)`, and `create_session`/`redeem`/relay auth all refuse (403 `kill_switch`). Turning it off does not resume ended sessions.
- Sessions: `GET /api/admin/pack/sessions?state=&user=&partner_id=&limit=50&cursor=` returns `{items:[session summary], next_cursor}`; `POST /api/admin/pack/sessions/{id}/revoke` body `{"reason"}` ends it (4004); `POST /api/admin/pack/users/{email}/revoke` revokes all that user's live sessions.
- Partners: `GET|POST /api/admin/pack/partners` (body `{name,slug,owner_email,max_concurrent,sessions_per_month,minutes_per_month}`), `PATCH /api/admin/pack/partners/{pid}` (quotas, `status: active|suspended`; suspending kicks its live sessions).
- Audit log: `GET /api/admin/pack/audit?actor=&action=&target=&from=&to=&limit=100&cursor=`. Append-only; no update/delete route exists.
- `GET /api/admin/pack/stats` returns `{live, created_24h, minutes_30d, by_partner}`.
Audit actions (written through `pack_core.audit`, exact strings): `session.create`, `session.pair`, `session.end`, `session.stop`, `session.revoke`, `session.expire`, `killswitch.on`, `killswitch.off`, `partner.create`, `partner.update`, `offering.create`, `offering.publish`, `offering.retire`, `invite.create`, `invite.accept`, `invite.revoke`, `quota.deny`.

### 5. Exact file ownership (no file appears twice; a slice that needs another file reports it)

| Slice | Repo | Owns (create or edit) |
|---|---|---|
| RELAY | portal | `app/pack_models.py`, `app/pack_core.py`, `app/pack_relay.py`, `tests/test_pack_relay.py` |
| USERFLOW | portal | `app/pack_user.py`, `app/templates/pack_user.html`, `tests/test_pack_user.py` |
| PARTNERFLOW | portal | `app/pack_partner.py`, `app/templates/pack_partner.html`, `tests/test_pack_partner.py` |
| ADMINFLOW | portal | `app/pack_admin.py`, `app/templates/pack_admin.html`, `tests/test_pack_admin.py` |
| RUNNER | appliance | `packaging/tunnel/bin/vyomi-tunnel.mjs`, `packaging/tunnel/bin/sandbox-dial.mjs` (+ `wasm/relay/` mirror via the sync script), `packaging/tunnel/pack/{lockdown.sh,selfcheck.sh,agent.sh,cloudshell.sh,vyomi-pack-runner.yml.template,README.md}`, `wasm/relay/pack-relay-stub.mjs` (in-process Node relay speaking section 1, used by RUNNER and TAB tests), `wasm/relay/test-sandbox-dial.mjs`, `packaging/tunnel/README.md` (pack section) |
| TAB | appliance | `wasm/relay/relay-shared-worker.js`, `wasm/pack-link.js`, `wasm/pack-panel.js`, `wasm/relay/test-pack-link.mjs` |
| NETSIM | appliance | `core/netsim/lockdown.py` (pure, stdlib only, also runnable as a script: `--port N [--host-if vh --host-ip 10.200.0.1 --ns-ip 10.200.0.2]` prints the nft text), `packaging/tunnel/pack/lockdown_nft.py` (byte-identical copy used on the runner, test asserts equality), `tests/netsim/test_lockdown_compile.py` |

Not owned by any slice (the lead does these, nobody else): portal `app/main.py` (add the four routers and `pack_core.start_sweeper()`), `app/db.py` `init_db()` (import `app.pack_models`), `app/templates/_admin_shell.html` (nav item `/admin/pack`), the PARTNER nav entry; appliance `wasm/labs/labs.js` mount of the panel; `wasm/v4`, `static/v4`, `wasm/core` built outputs (not touched); `cmd/vyomi/mcp_*` (no MCP input is changed by this spec; if any slice touches an MCP input it reports it, rule 10).
Main.py block the lead adds (one line each, same style as `tunnel_pair`): `from app import pack_relay as _pk_relay, pack_user as _pk_user, pack_partner as _pk_partner, pack_admin as _pk_admin  # noqa: E402` then `app.include_router(_pk_relay.router)` and the other three.
Order: RELAY writes `pack_models.py` and `pack_core.py` FIRST (signatures below are fixed by this spec) so the other three portal slices can import them; the other slices code against the signatures and may stub the import in tests until it lands. NETSIM delivers `lockdown_nft.py` before RUNNER's `lockdown.sh` is finalised; RUNNER delivers `pack-relay-stub.mjs` first.

### 6. Shared DB tables (all defined in `app/pack_models.py`, SQLModel `table=True`, `user_email` strings not foreign keys, `datetime.utcnow()`, picked up by `init_db()` create_all; new tables only, no changes to existing ones)

| Table | Columns |
|---|---|
| `pack_session` | `id` str uuid4 pk; `user_email` idx; `partner_id` int null idx; `offering_id` int null; `runner_kind` ("actions"/"cloudshell"); `state` idx ("created","paired","live","ended","expired","revoked"); `repo` null; `run_id` null; `tab_secret_hash`; `runner_secret_hash` null; `created_at`; `expires_at`; `paired_at` null; `tab_last_seen` null; `ended_at` null; `end_reason` null; `ended_by` null; `requests` int 0; `bytes_up` int 0; `bytes_down` int 0; `minutes` int 0 |
| `pack_pairing` | `code_hash` pk; `session_id` idx; `expires_at`; `used_at` null; `client_addr` null |
| `pack_user_setting` | `user_email` pk; `repo`; `installation_id` null; `workflow` default "vyomi-pack-runner.yml"; `updated_at` |
| `pack_partner` | `id` int pk; `slug` unique; `name`; `status` ("active","suspended"); `max_concurrent` int; `sessions_per_month` int; `minutes_per_month` int; `created_at` |
| `pack_partner_member` | `id` pk; `partner_id` idx; `user_email` idx; `role` ("owner","member"); UNIQUE(`partner_id`,`user_email`) |
| `pack_offering` | `id` pk; `partner_id` idx; `slug`; `title`; `description`; `template_repo`; `workflow`; `version`; `status` ("draft","published","retired"); `created_at`; UNIQUE(`partner_id`,`slug`) |
| `pack_invite` | `id` pk; `partner_id` idx; `offering_id`; `email` idx; `token_hash` unique; `status`; `expires_at`; `created_by`; `accepted_at` null |
| `pack_entitlement` | `id` pk; `user_email` idx; `offering_id` idx; `partner_id`; `granted_at`; `revoked_at` null; UNIQUE(`user_email`,`offering_id`) |
| `pack_setting` | `key` pk; `value`; `updated_at`; `updated_by` |
| `pack_audit` | `id` pk; `ts` idx; `actor_email` idx; `actor_role` ("user","partner","admin","system"); `action` idx; `target_type`; `target_id`; `detail_json`; `client_addr` null |

Fixed `app/pack_core.py` signatures (db is a SQLModel `Session`):
`create_session(db, *, user_email, runner_kind, offering_id=None, ttl_minutes=120, repo=None, client_addr=None) -> tuple[PackSession, str, str]` (raises `PackError(code, http_status)` with codes `kill_switch`, `quota_exceeded`, `session_live`, `offering_unavailable`);
`redeem_code(db, code, client_addr) -> dict`; `end_session(db, session_id, *, reason, actor_email, actor_role, close_code=4004) -> bool`;
`check_quota(db, user_email, offering_id) -> None | PackError`; `kill_switch(db) -> dict`; `set_kill_switch(db, on, reason, actor_email) -> None`;
`audit(db, actor_email, actor_role, action, target_type, target_id, detail=None, client_addr=None) -> None`;
`register_kicker(fn)` where `fn(session_id | None, code, reason)` closes live sockets (None = all); `kick(session_id, code, reason)` and `kick_all(code)` call it; `sweep_once(now) -> int`; `start_sweeper() -> None`; `hash_secret(s) -> str`; `new_secret() -> str`.

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Relay lives in the portal (FastAPI WebSocket), per-session secrets in the portal DB | Reuse `relay.vyomi.cloud` Worker/DO; reuse `mesh-hub` | `worker.js` uses the bare session id as the only capability (anyone with the id can call the tab). Portal already owns accounts, quotas, audit and kill switch, so enforcement is one place. Worker/DO twin is future scale-out. |
| Opaque random secrets hashed in DB, one per role | Ed25519 role tokens (`mesh-session`) | Sessions are stateful and revocable anyway; no key pinning or v1/v2 token handling needed; smaller to build and test. |
| Runner redeems a single-use pairing code over HTTPS to get its secret | Put the runner secret in the workflow dispatch input; GitHub Actions secret per session | Dispatch inputs show in the run UI and API; the code is worthless after redemption and masked. Needs no extra GitHub permission (no Secrets write). Same shape as `tunnel_pair`. |
| Relay forwards the EXISTING Nano tab JSON frames unchanged | New binary or streaming protocol | Tab `onmessage` code stays as is; req/resp is all the workload SDK/CLI/Terraform calls need. |
| Fail closed everywhere: relay down, tab down, or secret rejected means 503 or process exit, never a local fallback | Queue requests until the tab returns | Paper D3/17.3: nothing may reach a non-enforcing path. |
| Network lock = netns + veth + nftables (proven on a hosted runner) packaged as `lockdown.sh`; NETSIM compiles the nft text in `core/netsim/lockdown.py` | Docker `--internal` network; reuse `guard.py` | The netns route also blocks runner-local services; `guard.py` was a stopgap replaced by the tunnel workload port. |
| Tunnel runs outside the netns as root and holds the secret; workload is uid 65534 in the netns | Tunnel inside the netns | Workload must not reach the control port or the secret. |
| One tab per session, newest wins; one runner per session, newest wins | Refuse the second | Matches `worker.js` supersede behaviour and covers reconnect after a drop. |
| Partner = vendor publishing offerings, created by admin, scoped to own data | Self-serve partner signup; partners with simulator controls | Smallest definition consistent with the paper's "security partner builds on the layer"; no new trust surface. |
| Admin = portal super-admin only | Org admins allowed | Kill switch and cross-user revoke are platform-level. |
| Reuse existing GitHub App and user token | New dedicated App | No new App to register; trade-off is the owner must add the permission and users re-consent. |

## Open issues
- [ ] Owner to confirm the PARTNER definition and that partners are admin-created (owner: owner)
- [ ] Owner to add Actions R/W, Contents R, Metadata R to the vyomi-mesh GitHub App settings; permissions cannot be verified from code (owner: owner)
- [ ] GitHub terms for a simulator agent on a user's own runner; Google terms and OAuth verification for Cloud Shell (paper 17.7) (owner: owner)
- [ ] Cloud Shell: egress lockdown with fail-closed behaviour is untested; `cloudshell.sh` makes no enforcement claim (owner: RUNNER, later)
- [ ] The lockdown holds against code inside the sandbox, not against the workflow author (sudo, open internet). Protect `.github/` of the template repo with branch protection/CODEOWNERS so developers cannot edit the workflow (paper 17.7); not enforced by this branch (owner: USERFLOW follow-up)
- [ ] IPv6, ping and file access in the lockdown are untested on a real runner; `selfcheck.sh` includes IPv6 and ping probes but they have not been run on a runner (owner: RUNNER)
- [ ] `v4/tunnel-sandbox-mode` (second workload port, tab origin refusal) is not merged or published; the pack tunnel needs it, so pin `TUNNEL_VERSION` only after it is published (owner: integrator)
- [ ] Single portal instance assumption; scale-out needs sticky routing or a shared bus (owner: RELAY, later)
- [ ] Google sign-in and the Google-only reduced pack; marketplace pricing and packaging (paper 17.9) (owner: owner)
- [ ] Instance identity (role credentials from a metadata service) reachable from the in-browser VM and runner is unverified (owner: later)
- [ ] Full end-to-end run on each of AWS, GCP, Azure with a real runner and real Nano tab (owner: lead after slices land)
- [ ] Reconcile link direction in `tunnel-sandbox-mode.md` (its "runner-to-browser link undesigned" item) once built (owner: RUNNER)

## Testing
Nothing is built by this document; it is a spec. Each slice must run and report exactly what it ran. Required per slice:
- RELAY, USERFLOW, PARTNERFLOW, ADMINFLOW (portal): pytest with a COPY or empty sqlite, never the real DB, never :8099: `cd /Users/sudhirganti/Applications/simulator/portal-security-pack-portal && DATABASE_URL=sqlite:////private/tmp/claude-501/s/482015184453/scratchpad/pack-test-<slice>.sqlite3 MESH_WORKER=0 /Users/sudhirganti/Applications/simulator/portal-v4nano/.venv/bin/python -m pytest tests/test_pack_<slice>.py -q`, then confirm `git status` shows no new `data/` files. Env set at the top before `from app.main import app`; use `dependency_overrides[current_user]`, unique emails, delete rows in teardown; GitHub through an injected fake transport. RELAY tests drive real WebSockets with `TestClient.websocket_connect`: auth failures, supersede, request/response relay, 503 no tab, 504 timeout (patched), 413, 429 in flight, expiry sweep, kick codes, redeem single use and throttle. USERFLOW: dispatch call shape, quota/kill-switch errors, stop. PARTNERFLOW: cross-partner access is 403, invite accept email mismatch, usage aggregation. ADMINFLOW: non-admin 403, kill switch kicks live sockets, revoke, audit append-only.
- RUNNER: `WS_PKG=<path to ws> node --test wasm/relay/test-sandbox-dial.mjs` against `pack-relay-stub.mjs`: relay link up and down, 503 when down, no local-tab fallback, exit on 4001/4003/4004/4005/4006, reconnect backoff; `bash -n` and `lockdown.sh print` for shell; real netns/nft cannot run on macOS and must be reported as NOT run unless executed on a Linux runner.
- TAB: `node --test wasm/relay/test-pack-link.mjs` with the stub: auth first message, frame round trip, reconnect rules, supersede 4002. A real Nano tab in a browser is NOT run by this slice.
- NETSIM: `python3 -m pytest tests/netsim/test_lockdown_compile.py -q` (no Docker): rules text, only the port accepted, IPv6 covered, re-runnable header, copy equality. Applying the rules to a real kernel is NOT run on macOS.
- Lead after merge: one real GitHub-hosted runner run with real vyomi-tunnel and a real Nano tab (including `selfcheck.sh` all blocked and tunnel-kill fail closed), then the three-cloud matrix. Not run yet.
