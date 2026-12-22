# v4/k8s-upgrade-link

Owner: claude (portal dashboards session) - Started: 2026-12-22 - Base: origin/v4-on-main (0cd9d3a83) - Status: in review

## Purpose
The K8s "Upgrade to Pro or Max" button in the AKS and GKE consoles opens https://vyomi.cloud/pricing with rel=noreferrer. For a signed-in user the portal
redirects every pre-login view (including /pricing) to /nano/, so the click landed back in the console. The portal now accepts a same-origin Referer
(portal/upgrade-link), but this link sends none, so it carries `?from=console`, which the portal already honours.

## Architecture
One constant: `UPGRADE_URL` in consoles/src/common/k8sTier.jsx. Rebuilt with `cd consoles && node build.mjs` (wasm/v4/azure and wasm/v4/gcp only; EKS has no console).

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Add `?from=console` to the URL | Drop `noreferrer` | noreferrer is deliberate (no referrer leak); the query parameter needs no portal change beyond what is live |

## Open issues
- The portal's other console links (app bar, Mesh widget, Mesh link) rely on the portal's same-origin Referer rule (portal/upgrade-link).
