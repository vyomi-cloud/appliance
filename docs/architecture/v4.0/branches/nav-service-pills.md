# v4/nav-service-pills

Owner: <session / person> - Started: 2026-12-04 - Base: origin/v4-on-main (0d697b5d5) - Status: in progress

## Purpose
Pro / Mesh pills on the paid-only SERVICES in the services menus (AWS Services panel, GCP Products menu + All products, Azure portal menu + All services): DynamoDB, EventBridge (Pro); EKS (Mesh); Firestore, Eventarc (Pro); GKE (Mesh); Cosmos DB, Event Grid (Pro); AKS (Mesh). Builds on v4/nav-tier-pills.

## Architecture
consoles/src/common/nav-tiers.json "services" map + pillForService() in tierPills.jsx; hooks in aws/pages/ServicesMenu.jsx, gcp/pages/ProductMenu.jsx + AllProducts.jsx, azure/kit/PortalMenu.jsx + azure/pages/AllServices.jsx. wasm/v4 rebuilt.

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Flag only services that are wholly paid-only (core/tier_policy.py FREE_LOCKED_CATEGORIES) | Flag every service that has some Pro feature | EC2 etc. are free; a Pro pill on them would mislead |

## Open issues
- [ ] Not verified in a signed-in browser (owner: owner)

## Testing
<what was run, where (Nano on :8099 / headless Docker), and the result; what was NOT run>
