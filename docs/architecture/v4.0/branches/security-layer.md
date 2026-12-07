# v4/security-layer

Owner: owner's Claude session - Started: 2026-12-08 - Base: origin/v4-on-main (20a76de47) - Status: in progress

## Purpose
Close the gaps between Vyomi's security services and the real AWS, GCP and Azure so infosec / CISO teams can design, implement and validate
security controls in Vyomi before production. Design paper: "Vyomi Cybersecurity Layer - Design for AWS, GCP and Azure" (Claude Docs, owner's account).
Faithfulness is graded A (same result as the real cloud, differential-tested) / B (wire-faithful) / C (Vyomi rules) / D (absent).

## Architecture
Nothing is built on this branch yet. First deliverable is a verified inventory (below). Planned build order, by CISO value:
1. Differential test harness (same case on a real account and on Vyomi, report differences).
2. AWS Config rules + conformance packs, ACM, Shield, Macie, Detective, Audit Manager, Signer (all absent today).
3. GCP Sensitive Data Protection; Azure Purview, Managed HSM.
4. Behavior engines for Cloud Armor, VPC Service Controls, IAP, Azure Firewall policy evaluation, Sentinel (route specs / generic ARM only today).

### Verified inventory (search of the trunk at 20a76de47, 2026-12-08; excludes iam_catalog, capabilities and route-spec files)
Found built (earlier draft of the paper wrongly said absent): Azure Conditional Access (`core/azure_graph_ext_core.py`: policies, named locations, rule engine);
AWS Verified Access control plane (`core/vpc_core.py`); GCP Policy Analyzer (`core/iam_engine/analyze_gcp.py`) and Cloud Asset queries (`core/gcp_asset_query_core.py`);
AWS Inspector2-style findings (`core/ecr_core.py`); AWS Network Firewall (`core/netfw_core.py`).
Not found anywhere in core: AWS Config rules, Shield, Macie, ACM API, Detective, Security Lake, Audit Manager, Signer, Verified Permissions; GCP Sensitive Data Protection (DLP); Azure Purview, Managed HSM.
Route specs or generic ARM storage only, no behavior engine found: GCP Cloud Armor, VPC Service Controls, IAP, Private CA; Azure Sentinel, Azure Firewall policies, DDoS plans, private endpoints.
Method limit: a text search, not a behavior test. A service can exist under a name the search missed.

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Verify the inventory by searching code before building | Build from the module-name list | The name list wrongly marked Conditional Access, Policy Analyzer and Verified Access absent |
| Detections stay Vyomi rules (grade C), labelled | Claim parity with GuardDuty / Defender ML | The vendors' ML and threat intel cannot be copied |

## Open issues
- [ ] Differential harness needs real non-production accounts in each cloud (owner: owner)
- [ ] Decide first build target (owner: owner; proposed: AWS Config rules + conformance packs)
- [ ] Add claims row to SESSION-CLAIMS.md on the trunk (integrator)

## Testing
Inventory only: git grep on origin/v4-on-main. No code changed, no tests run.
