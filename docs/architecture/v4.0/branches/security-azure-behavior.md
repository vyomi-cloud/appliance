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

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Sentinel as its own core, KQL subset that rejects unsupported operators | Ignoring unknown KQL; embedding a full KQL engine | Honest: never a silent false green; a full engine is out of scope offline |
| Rule evaluation is lazy (on incident list) + explicit action | Background timer | Works identically in Pyodide and offline, deterministic |
| Dedup incidents by result digest | One incident per run | Re-running over the same events must not spam incidents |
| Firewall threat intel uses Microsoft's documented test FQDN + request/allow-list | Bundling a real feed | No real feed offline; honest labelled limit |
| DDoS state = configured, never "mitigating" | Simulating attacks | No traffic plane |

## Open issues
- [ ] Not differential-tested against real Azure (all of it is grade C) (owner: integrator)
- [ ] IP-Group changes do not refresh `ipGroups.firewalls` back-references; web categories / IDPS not modelled
- [ ] `VirtualNetworkInherited` public IP protection is not resolved through NIC/subnet association
- [ ] Sentinel blade is read-mostly (no authoring wizards, hunting, workbooks, automation); console bundle rebuilt locally, not browser-tested
- [ ] IAM catalog `Microsoft.SecurityInsights.json` is a hand-written subset (permissions page not regenerated offline)

## Testing
`PYTHONPATH=. python3 tests/conformance/test_azure_security_behavior.py` passes; existing test_azure_netsvc_core, test_azure_firewall_eval, test_azure_security_core, test_azure_netcfg_core, test_azure_arm_core, test_iam_catalog pass. NOT run: headless Docker stack, Nano in a browser (:8099), the full CI gates, differential tests.
