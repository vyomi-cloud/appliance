# v4/cloudshell-compute

Owner: owner session - Started: 2026-12-31 - Base: origin/v4-on-main (3e7bbb65e) - Status: design, nothing built

## Purpose
Free-tier Nano users who sign in with Google get one more image choice in the EC2 / Compute Engine / Azure VM launch wizards:
"Google Cloud Shell (real Linux, x86_64)", next to the in-browser v86 images (Alpine, Debian, Buildroot). Compute only. Mesh is unchanged
and keeps its own catalog. Non-Google users, and Nano users who are not signed in, never see the option.

## Architecture (planned)
- Catalog: a new entry `cloudshell` in `core/compute_sizes.py` NANO_CATALOG and `consoles/src/common/computeSizes.js` NANO_CATALOG,
  `kind: "remote"`, `requires: "google"`, `arch: x86_64`, honest summary (Debian-based Cloud Shell VM: Python, git, docker, gcloud).
  `wasm/vm/images.json` gets a twin row. The size picker offers the sizes Cloud Shell can honestly run (one fixed size, no per-size memory claim).
- Gate: the portal `/api/auth/me` already identifies the session; add `auth_provider` ("google" | "github" | "email"). The consoles show the row only when it is "google"; the row is otherwise absent, not disabled.
- Launch: starting an instance of that image asks the portal for a one-time pairing code (reuse `/api/pack/relay/*`, runner_kind `cloudshell`), shows an
  "Open Cloud Shell" button (`https://shell.cloud.google.com/?show=terminal`) and the paste command from `packaging/tunnel/pack/cloudshell.sh`.
  The script redeems the code and dials OUT to the relay; the tab gets a pty over it. `nano-vm-host.js` renders it like a v86 VM
  (pending -> running when the runner pairs, xterm shell, stop = end session).
- No new Google OAuth scopes. The portal cannot start Cloud Shell; the user's own click and paste does it.

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Paste-based pairing, user starts their own Cloud Shell | Cloud Shell API with `cloud-platform` scope | Needs Google OAuth app verification (restricted scope) and puts a broad token in the portal |
| Row hidden unless Google sign-in | Show disabled with reason | Request: "additional option for Google users" |
| Reuse the pack relay and cloudshell.sh | New relay | Already specified in docs/branches/security-pack-portal.md (portal repo) |
| One fixed Cloud Shell size | Map EC2/GCE/Azure sizes to it | Cloud Shell cannot resize; claiming memory would be false |

## Open issues
- [ ] Google terms for running a relay agent in Cloud Shell, and the idle timeout (about 20 min) and weekly quota: verify before any claim (owner: owner)
- [ ] The pack relay is built for the security pack (GitHub sign-in); needs a Google-user path and a `compute` purpose, in the portal repo (branch portal/cloudshell-compute)
- [ ] Billing/limits: free tier session count and max duration per Google user
- [ ] Is the shell enough, or must SSH/port-forward to the workload also work? (v86 VMs get the vyomi-tunnel ssh string)
- [ ] Persistence: Cloud Shell home survives, the instance record does not; what stop/start/terminate mean
