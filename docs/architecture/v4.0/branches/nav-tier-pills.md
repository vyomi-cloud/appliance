# v4/nav-tier-pills

Owner: <session / person> - Started: 2026-12-03 - Base: origin/v4-on-main (0d697b5d5) - Status: in progress

## Purpose
Side-nav items that need a paid plan carry a small superscript pill at the right: "Pro" (a Pro feature: Pro on one cloud, Max on all) or "Mesh" (needs a Mesh: Pro one cloud, Max all clouds). All three clouds.

## Architecture
consoles/src/common/tierPills.jsx (pillForHref + TierPill) and nav-tiers.json (route -> pill per cloud; authored from core/capabilities/_tiers.json, which says WHICH features are gated). Hooks: aws/App.jsx (SideNavigation `info` slot), gcp/App.jsx ProductNav item, azure/kit/ResourceBlade.jsx link. wasm/v4 rebuilt.

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Route-keyed JSON map, reviewed by hand | Name-matching capability ids to nav items | Name matching hit only ~half and mis-hit (Azure AKS "Backups" matched DynamoDB) |

## Open issues
- [ ] Gated features that live INSIDE a page (not as a nav item) get no pill yet, e.g. EBS snapshot restore, GCP snapshot schedules, DynamoDB autoscaling, Firestore backups (owner: owner)
- [ ] No Max-only feature exists in core/capabilities/_tiers.json yet, so no "Max" pill is rendered (owner: owner)
- [ ] Not verified in a signed-in browser on GCP/Azure (owner: owner)

## Testing
<what was run, where (Nano on :8099 / headless Docker), and the result; what was NOT run>
