# v4/security-gcp-behavior

Owner: claude session (security GCP behavior) - Started: 2026-12-11 - Base: origin/v4-on-main (20a76de47) - Status: in progress, pushed

## Purpose
Give GCP Cloud Armor, VPC Service Controls (Access Context Manager) and Identity-Aware Proxy real, substrate-free behavior engines. Before this
branch Cloud Armor and the compute securityPolicies had only route specs plus generic schema-driven storage, Access Context Manager had no
routes at all, and IAP had a resource toggle plus a role check.

## Architecture
- `core/gcp_cel_core.py`: CEL-subset evaluator (no eval), shared by Armor expressions, custom access levels and IAP IAM conditions.
- `core/gcp_security_core.py`: three engines and one router hook (`pre`, called before `gcp_wire_ext.pre`; `gcp_wire_ext.owns` includes it).
  - Cloud Armor: validation and rule verbs on compute securityPolicies (priority, action, CEL, WAF set names), priority-ordered evaluation,
    SRC_IPS_V1 and CEL matches (origin.ip/region_code/asn, request.headers/method/path/query/scheme, inIpRange, evaluatePreconfiguredExpr/Waf),
    allow/deny(403|404|502)/redirect/throttle/rate_based_ban, preview mode. Vyomi extension `POST .../securityPolicies/{n}/evaluate`.
    Policies stay in the schema-driven store (`bag.gcp_ext.res`), so get/list/delete/patch are unchanged.
  - Access Context Manager / VPC-SC: accessPolicies, accessLevels (basic + custom CEL, nested requiredAccessLevels), servicePerimeters
    (regular/bridge, ingress/egress rules, vpcAccessibleServices, dry-run spec vs enforced status, `:commit`), operations. Vyomi extension
    `POST /v1/accessPolicies/{id}:evaluateAccess` returns allowed or a VPC_SERVICE_CONTROLS violation with the reason and unique id.
  - IAP: `{resource}:iapSettings` get/patch (updateMask), brands, OAuth clients, secret reset, Vyomi extension `{resource}:evaluate`
    (IAM roles/iap.httpsResourceAccessor read from the gcp_iam_core policy store with ancestors, group/domain members, CEL conditions over
    request.auth.access_levels, allowedDomainsSettings) returning x-goog-iap-jwt-assertion + x-goog-authenticated-user-*; JWKS at `/v1/vyomi/iap/jwks`.
- Console: `consoles/src/gcp/services/security/controls` (Security controls product, three tabs with evaluators). Capability file
  `core/capabilities/gcp/security-controls.json`, backends entry, MCP knowledge regenerated.

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Evaluate endpoints, no enforcement on live traffic | Hook every simulated GCP call into perimeters | Enforcement across 30 cores is a separate, risky change; teams can validate policies today |
| Keep Armor policies in the generic compute store, hook only the rule verbs | New policy store | get/list/delete/IAM/labels keep working and Terraform/gcloud see one resource |
| One CEL subset module | Per-engine ad hoc parsing | Same grammar for Armor, custom levels, IAP conditions |
| ES256 JWT when `cryptography` exists, HS256 otherwise | Always HS256 | Real clients verify ES256; Pyodide may lack the module |
| Grade C labelling, capabilities `limited` | `full` | Deterministic rules, no differential tests against Google |

## Open issues
- [ ] `consoles` bundles (`wasm/v4`, `static/v4`) NOT rebuilt: `consoles/node_modules` absent in this worktree; integrator runs `cd consoles && node build.mjs`.
- [ ] `core/iam_catalog/gcp/_methods.json` has no accesscontextmanager methods: `scripts/gen_iam_gcp_methods.py` needs `accesscontextmanager:v1` in APIS and a network run, which also pulls unrelated Discovery drift (57 added, 77 changed methods); not mixed into this branch.
- [ ] No differential test against real Cloud Armor / VPC-SC / IAP; WAF signatures are Vyomi patterns.
- [ ] No enforcement of perimeters on calls between Vyomi services; no Cloud Audit Log entry for violations.
- [ ] Not exercised on Nano :8099 or the Docker stack.

## Testing
`PYTHONPATH=. python3 tests/conformance/test_gcp_security_core.py` (104 checks, in-process router), `CAP_ONLY=security-controls tests/conformance/test_capabilities.py`,
`test_gcp_posture.py`, `test_gcp_iam_core.py`, `test_gcp_scc_core.py`, `test_iam_catalog.py` green; `wasm/build_cores.py` import-closed; `gen_mcp_matrix.py --check` clean.
Not run: Nano browser, Docker stack, gcloud/SDK clients against the new routes, console UI.
