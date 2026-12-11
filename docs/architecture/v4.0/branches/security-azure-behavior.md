# v4/security-azure-behavior

Owner: <session / person> - Started: 2026-12-11 - Base: origin/v4-on-main (20a76de47) - Status: in progress

## Purpose
Behaviour engines (substrate-free cores, grade C) for the Azure security surface that had only route specs / generic ARM storage: Azure Firewall policy evaluation extras, Microsoft Sentinel, DDoS protection state and private endpoint DNS zone groups.

## Architecture
- `core/azure_firewall_eval.py` (extended): threat intelligence (Off/Alert/Deny, allow-list, Basic alert-only), IP Groups (`Microsoft.Network/ipGroups`, catalog entry in `azure_arm_data.py`), FQDN tags table, TLS-inspection flag, `evaluate_policy` (POST `.../firewallPolicies/{p}/evaluate`, routed in `azure_arm_core.py`). Reuses the existing DNAT/network/application matcher.
- `core/azure_sentinel_core.py` (new): `Microsoft.SecurityInsights` under a workspace (onboarding, alertRules, incidents, watchlists(+items), dataConnectors) + a KQL subset engine; rules run lazily on incident listing and via `vyomiRunAnalytics`; tables = ARM audit feed (`azure_security_core.audit_feed`), Defender detector alerts, incidents, watchlists, `vyomiIngest` rows. Routed in `azure_arm_core._arm` before the generic ext route; extension resources hidden from resource lists.
- `core/azure_netsvc_core.py` (extended): DDoS `ddosSettings` on public IPs (validated in `azure_arm_core` because the ext core owns public IPs), plan `publicIPAddresses`, `ddos_protection_state` (GET `.../ddosProtectionPlans/{plan}/vyomiProtectionState`), `privateEndpoints/{pe}/privateDnsZoneGroups` with derived `recordSets`. PE approval state machine already existed (auto/manual, approve/reject/disconnect) and is unchanged.
- Console: `consoles/src/azure/services/sentinel/` (registry id `sentinel`), capabilities `core/capabilities/azure/sentinel.json` + updated `vnets.json`, IAM catalog `Microsoft.SecurityInsights.json` + service_map, MCP knowledge regenerated, `wasm/core` rebuilt, relay CORES lists updated.
- Tests: `tests/conformance/test_azure_security_behavior.py` (offline, 70+ checks).

## Wave 2 (same branch)
- Firewall (`core/azure_firewall_eval.py`, validation in `azure_netsvc_core.py`): web categories (Premium, small built-in table `WEB_CATEGORIES`), IDPS (Premium; Off/Alert/Deny, `signatureOverrides`, `bypassTraffic`, labelled Vyomi signature set 9000001-9000007 over the request `payload`, applied to flows a rule allowed), policy inheritance (effective settings from the nearest ancestor, `policyChain` / `inheritedFrom`, cycle + depth validation), RCG limits (50 groups / 20000 rules per policy, collection type vs action, duplicate rule names, Premium-only features, NAT rule validation) and DNAT `translation` results.
- Sentinel (`core/azure_sentinel_core.py`): KQL gained `let` (scalar + tabular), `union`, `join` (inner/innerunique/leftouter/leftanti/leftsemi on key columns), `parse`, `project-away/-keep/-rename`, `top`, `datetime(...)` literals, `summarize by bin()` named like KQL; unsupported operators fail with a 400 naming them. NRT rules fire on every security-relevant ARM call (`on_event`, hooked after `record_call` in `azure_arm_core`). New: `entityMappings` -> alert entities, `incidents/{id}/entities|comments|tasks|relations|bookmarks`, `bookmarks`, `automationRules` (ModifyProperties / AddIncidentTask executed; RunPlaybook recorded, not executed), hunting (`vyomiHuntingQueries`, six labelled templates + saved searches in category "Hunting Queries"). Console: incident detail, analytics-rule wizard, automation, hunting, bookmarks.
- DDoS: `VirtualNetworkInherited` resolved IP configuration -> subnet -> VNet (`GET .../publicIPAddresses/{ip}/vyomiProtectionState`, plan state lists inheriting IPs).
- WAF (`core/azure_waf_core.py`): had custom-rule evaluation only (APIM gateway path). Added managed rule sets (small labelled CRS approximation, anomaly scoring), bot manager, rule overrides, exclusions (FD levels + AppGW `exclusionManagedRuleSets`), PUT validation, and `POST .../{policy}/vyomiEvaluate`; the gateway path now applies managed rules too.
- IAM: Sentinel catalog gained tasks/relations/entities/bookmarks actions; floor bumped 0 -> 100 with `python3 scripts/gen_iam_coverage.py --bump-floors --only sentinel` (new `--only` flag so no other service drifts).
- Policy (`core/azure_policy_core.py`): `count` expressions (field form with `where`) are now evaluated.

### Audit vs the BACKENDS-AZURE inventory (Defender plans / Policy / PIM / Conditional Access)
- Defender for Cloud: only Containers and Storage plans change behaviour; Arm / KeyVaults / StorageAccounts also gate the detector alerts via `plan_on`, the other plans only read back. Gap (not fixed): VirtualMachines, SqlServers, AppServices, OpenSourceRelationalDatabases, CosmosDbs, Api, AI plans produce no findings; regulatory compliance (MCSB / PCI / ISO) not simulated.
- Azure Policy: effects deny/audit/disabled only; `count` (field form) now evaluated; gaps (not fixed): value-count / `current()`, `auditIfNotExists` / `deployIfNotExists` / `modify` / `append` (reported Unsupported, never block), policy initiatives (policySetDefinitions), exemptions, remediation tasks, template functions beyond `parameters()` / `concat`.
- PIM: eligible/active schedules exist (`core/iam_engine/azure_pim.py`, test_iam_azure_pim.py); the Key Vault inventory row still lists "Entra PIM" under not-simulated, which is stale wording for ARM role PIM (Entra-role PIM / access reviews / approval workflows are the real gap). Not changed here.
- Conditional Access: evaluated on the password grant only; interactive controls (MFA, device compliance, session controls) cannot be satisfied and answer AADSTS53003/5300x; gap, not fixed.

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Sentinel as its own core, KQL subset that rejects unsupported operators | Ignoring unknown KQL; embedding a full KQL engine | Honest: never a silent false green; a full engine is out of scope offline |
| Rule evaluation is lazy (on incident list) + explicit action | Background timer | Works identically in Pyodide and offline, deterministic |
| Dedup incidents by result digest | One incident per run | Re-running over the same events must not spam incidents |
| Firewall threat intel uses Microsoft's documented test FQDN + request/allow-list | Bundling a real feed | No real feed offline; honest labelled limit |
| DDoS state = configured, never "mitigating" | Simulating attacks | No traffic plane |

## Wave 3 (Policy, Conditional Access, Defender)
- Policy: initiatives (policySetDefinitions, groups, parameters), exemptions, policyStates/summarize with reasons, effects append/modify/denyAction/manual/AINE/DINE, remediation tasks (DINE template PUT through ARM), nonComplianceMessages, ~50 labelled built-ins + 3 initiatives (`core/azure_policy_builtins.py`, `core/azure_policy_ext_core.py`), Vyomi `vyomiEvaluate`.
- Conditional Access: all grants (code, device code, refresh, client credentials), caller-supplied `vyomi_*` signals, grant/session controls, report-only, authentication strengths, country locations, What If, sign-in log rows (`core/azure_graph_ext_core.py`, `core/azure_graph_core.py`).
- Defender: plan-gated recommendations/alerts from resource state, secure score control, regulatory compliance from assigned initiatives, auto-provisioning, contacts, JIT (NSG rules, lazy expiry), adaptive hardening stub (`core/azure_defender_ext_core.py`).
- Console: PolicyExtras.jsx tabs, Defender Wave3.jsx pages, Entra CA form. Nano core lists updated; MCP regenerated.
- Tests: `tests/conformance/test_azure_security_wave3.py` (policy, CA, Defender).
- Unverified: built-in GUIDs marked microsoft-recalled; several AADSTS mappings best-effort; DINE not automatic at create; JIT expiry lazy; consoles not browser-tested; no differential tests vs real Azure; no Docker/Nano-browser run; jwt/azure SDK tests not runnable here.

## Open issues
- [ ] Not differential-tested against real Azure (all of it is grade C) (owner: integrator)
- [ ] IP-Group changes do not refresh `ipGroups.firewalls` back-references; URL filtering (`targetUrls`) still not evaluated; IDPS / web categories use Vyomi's small labelled sets, not Microsoft's databases
- [ ] Sentinel blade: no watchlist / data-connector authoring, workbooks, entity pages; RunPlaybook is recorded not executed; console bundle rebuilt locally, NOT browser-tested
- [ ] WAF managed rules are a small Vyomi approximation of the CRS, not the real rule sets (grade C)
- [ ] Audit gaps listed above (Defender plans, Policy initiatives/exemptions/DINE, Entra PIM, Conditional Access beyond password grant)
- [ ] IAM catalog `Microsoft.SecurityInsights.json` is a hand-written subset (permissions page not regenerated offline); floor now 100

## Testing
`PYTHONPATH=. python3 tests/conformance/test_azure_security_behavior.py` passes (157 checks incl. fire-on-event, KQL join/union/let/parse, IDPS, web categories, inheritance, DDoS inheritance, WAF managed rules); test_azure_policy_core gained count checks; existing test_azure_netsvc_core, test_azure_firewall_eval, test_azure_security_core, test_azure_netcfg_core, test_azure_arm_core, test_iam_catalog pass. NOT run: headless Docker stack, Nano in a browser (:8099), the full CI gates, differential tests.
