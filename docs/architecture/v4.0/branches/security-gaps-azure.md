# v4/security-gaps-azure

Owner: security-gaps-azure session - Started: 2026-12-14 - Base: origin/v4-on-main (20a76de47) + ff-merge of origin/v4/security-integration (2b7ab4ec3) - Status: in progress (ready for integrator review)

## Purpose
Close the known Azure security gaps faithfully: Azure Firewall URL filtering, Sentinel scheduled-rule execution / watchlists / connector wizards, and Purview
access policies enforced where the simulator has a data plane. Where real behaviour cannot be reproduced the real error is returned and the limit documented.

## Architecture
- Firewall: `core/azure_firewall_eval.py` `_url_rule_match` (targetUrls `host[/path][*]` against `destinationUrl` or `destinationFqdn`+`destinationPath`; HTTPS needs
  terminateTLS + policy certificateAuthority; Standard policies are already rejected at PUT with FirewallPolicyPremiumFeature). Console: Evaluate dialog has a Destination URL field
  (`consoles/src/azure/services/vnets/NetworkServices.jsx`).
- Sentinel: `core/azure_sentinel_core.py`. Scheduled rules already ran their KQL (lazily on incident list / `vyomiRunAnalytics`, NRT on every control-plane event) with automation
  rules reacting; now also advance on an analytics-rule list and expose `vyomiLastRunUtc`. New: `watchlists/{a}/vyomiSearch`, `dataConnectors/{id}/connect|disconnect|vyomiStatus`.
  Console (`consoles/src/azure/services/sentinel/Sentinel.jsx`): Watchlists tab (add from CSV upload/paste, item view, search), Data connectors tab (add, Connect/Disconnect).
- Purview: `core/azure_purview_core.py` `/policystore/dataPolicies` (Vyomi model; Microsoft publishes no public REST) and `blob_access_denied`, called from
  `core/azure_blob_core.py` for Bearer requests to storage accounts registered with `dataUseGovernance: Enabled`.
- Registry: backends entries added for aisearch, foundry, waf (simple omission; fixes `test_backends_registry`), purview entry updated; capability JSONs updated; MCP files regenerated.

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| HTTPS URL rule without TLS inspection does not match, with a reason note | Match on FQDN only | Real firewall only sees the SNI without TLS inspection; matching would be a false allow |
| Purview policies are additive grants on top of Azure RBAC; no Deny effect | Deny policies | Real Purview policies only permit; PUT with effect Deny is a 400 |
| Enforcement only for Entra bearer requests, SharedKey/SAS bypass | Enforce on every request | Same as real Azure; the Blob plane has no other principal |
| SQL/PostgreSQL DevOps and data-owner policies are stored-only (`vyomiEnforcement: stored-only`) | Fake enforcement | The simulator SQL data plane has no Entra principal on a connection |
| Scheduled rules advance on reads, no background timer | Timer thread | The engine is request-driven on both substrates (Nano has no daemon) |

## Open issues
- [ ] Purview console screen for data policies (API only for now) (owner: next session)
- [ ] SQL policy enforcement needs an Entra-authenticated SQL login path (documented limit)
- [ ] Web categories remain a small built-in table, not Microsoft's categorisation service
- [ ] Console changes built (`node build.mjs`) but not exercised in a headless browser in this session

## Testing
Offline (Python 3.9 / 3.13): test_azure_firewall_urlfilter (10 checks), test_azure_sentinel_gaps, test_azure_purview_access_policies (22), plus existing
test_azure_firewall_eval, test_azure_security_behavior, test_azure_purview, test_azure_purview_wave2, test_azure_security_core, test_azure_sql_security_enforced,
test_azure_search_core, test_backends_registry, tests/conformance/test_security_docker_routing.py (107/107, needs fastapi+httpx). Not run: tools/security_diff/run.sh, Docker appliance.
