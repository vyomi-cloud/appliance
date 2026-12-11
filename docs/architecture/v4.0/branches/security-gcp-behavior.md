# v4/security-gcp-behavior

Owner: claude session (security GCP behavior) - Started: 2026-12-11 - Base: origin/v4-on-main (20a76de47) - Status: wave 2 in progress, pushed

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

## Wave 2 (2026-12-12)
- `core/gcp_security_enforce.py`: VPC-SC gate `gate()` called from `core/aws_wire_router.py` (services gcp-gcs, gcp-bigquery, gcp-kms, gcp-secretmanager, next to the org-policy gate) and from
  `core/wire_ingress.py` `dispatch_service` (appliance direct path: gcs, gcp_secrets, gcp_kms, gcp_bigquery). Enforced perimeters (status) deny with the real 403 body
  (PERMISSION_DENIED + PreconditionFailure VPC_SERVICE_CONTROLS + `vpcServiceControlsUniqueIdentifier`, plus `errors[].reason=forbidden` for GCS); dry-run (spec) only logs.
  Caller identity/origin come from headers: `x-vyomi-principal`, `x-vyomi-source-ip`/`x-forwarded-for`, `x-vyomi-source-project`, `x-vyomi-source-network`, `x-vyomi-source-region`.
- Load-balancer path: `/_gclb/{project}/{backendService}/{path}` (real HTTP shape) and `POST /v1/vyomi/lb/projects/{p}/backendServices/{n}:request` (JSON). Order: Cloud Armor policy
  (`backendService.securityPolicy`, attached with setSecurityPolicy through the schema-driven store; preview rules logged, deny pages 403/404/502/429 as HTML, redirect 302), then IAP
  (`backendService.iap.enabled`: anonymous 302 to accounts.google.com, no role 403, allowed -> echo backend with IAP headers). There is no LB data plane in Vyomi, the backend is an echo.
- Output: `cloudaudit.googleapis.com/policy` (VpcServiceControlAuditMetadata, ingress/egressViolations, securityPolicyInfo, dryRun), `requests` (http_load_balancer,
  `enforcedSecurityPolicy`/`previewSecurityPolicy`), `cloudaudit.googleapis.com/data_access` (iap.googleapis.com AuthorizeUser). `gcp_logging_core._field` learned `protoPayload.*` and
  `httpRequest.*` filter paths (gcloud logging read parity). SCC: source 3811549930 "Vyomi Security Controls", categories VPC_SERVICE_CONTROLS_VIOLATION (HIGH), VPC_SERVICE_CONTROLS_DRY_RUN_VIOLATION (LOW),
  CLOUD_ARMOR_REQUEST_DENIED (MEDIUM), written into the `gcp_scc` custom findings so the existing v2 list/group/notification paths see them. Cloud IDS is not modelled in Vyomi: no finding source for it.
- `core/gcp_privateca_core.py`: CA Service v1 (caPools ENTERPRISE/DEVOPS with issuancePolicy maximumLifetime/allowedKeyTypes/allowedIssuanceModes/identityConstraints, certificateAuthorities
  SELF_SIGNED + SUBORDINATE with :fetch CSR / :activate chain verification / :enable / :disable / :undelete / delete, certificates from `pemCsr` (extensions honoured) or `config.publicKey`,
  :revoke, certificateRevocationLists, certificateTemplates CRUD, :fetchCaCerts, LROs done immediately, published `/_privateca/{p}/{pool}/{ca}/ca.crt|crl.crl`). X.509/CRL DER is assembled in-module and signed with the pure-Python ECDSA P-256 of
  gcp_binauthz_core (works in Pyodide); RSA 2048/3072/4096 and P-384 use `cryptography` when importable. `openssl verify -crl_check` accepts the output.
- IAM method catalog: `accesscontextmanager:v1` (33 methods) spliced into `core/iam_catalog/gcp/_methods.json` (and its wasm copy) from a temp generation: apis +1, methods +33 appended, 9 unmatched
  (operations.*, permissions.list, services.*, lookupConfiguredServicePerimeter: no documented IAM permission), 7 overrides (accessPolicies.* -> policies.*). Existing 4138 methods byte-identical.
  `scripts/gen_iam_gcp_methods.py` got the API and overrides so a full regeneration reproduces them.
- Org Policy request gate extended to Compute instance insert (compute.vmExternalIpAccess, compute.vmCanIpForward, compute.disableSerialPortAccess) and Cloud SQL insert (sql.restrictPublicIp,
  sql.restrictAuthorizedNetworks); catalog `enforcedBy` flags updated.

### Org Policy / Binary Authorization audit (gaps, not fixed unless noted)
Org Policy (`core/gcp_orgpolicy_core.py`; BACKENDS-GCP.md still says only two constraints are enforced: stale, now iam x2, storage x3 + gcp.resourceLocations, compute x3, sql x2):
- [ ] Catalog constraints with `enforcedBy: null` have no hook: iam.allowedPolicyMemberDomains (needs customer-id to domain model), iam.disableServiceAccountKeyUpload, storage.secureHttpTransport, storage.restrictAuthTypes,
  gcp.restrictServiceUsage, gcp.restrictCmekCryptoKeyProjects/restrictNonCmekServices, compute.requireShieldedVm / requireOsLogin / trustedImageProjects / restrictLoadBalancerCreationForTypes / restrictVpnPeerIPs / restrictSharedVpc*,
  run.allowedIngress / requireInvokerIam, cloudfunctions.allowedIngressSettings / requireVPCConnector, ainotebooks.*, container.*.
- [ ] Conditional (tag) rules are stored, never evaluated (documented in the core). Custom constraints (customConstraints) absent. Compute/SQL hooks run on the Mesh/Nano router path only, not wire_ingress direct dispatch.
- [ ] Violations are not written to Cloud Audit Logs (real Org Policy denials appear as policy-denied audit entries).
Binary Authorization (`core/gcp_binauthz_core.py`):
- [ ] Enforced at Cloud Run revision create only; GKE policies and cluster `binaryAuthorization.evaluationMode` are stored, never admitted; continuous validation absent.
- [ ] No Cloud Audit Log entry for DRYRUN_AUDIT_LOG_ONLY or enforced denials (decisions kept in state only); no `run.googleapis.com/binary-authorization-breakglass` annotation; no Cloud Build / Cloud Deploy attestation hooks.

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Evaluate endpoints plus a gate on four services (wave 2) | Hook every simulated GCP call into perimeters | Storage, BigQuery, KMS and Secret Manager are the services perimeters protect first; one gate per entry path, not per core |
| Keep Armor policies in the generic compute store, hook only the rule verbs | New policy store | get/list/delete/IAM/labels keep working and Terraform/gcloud see one resource |
| One CEL subset module | Per-engine ad hoc parsing | Same grammar for Armor, custom levels, IAP conditions |
| ES256 JWT when `cryptography` exists, HS256 otherwise | Always HS256 | Real clients verify ES256; Pyodide may lack the module |
| Grade C labelling, capabilities `limited` | `full` | Deterministic rules, no differential tests against Google |

## Open issues
- [ ] `consoles` bundles (`wasm/v4`, `static/v4`) NOT rebuilt: `consoles/node_modules` absent in this worktree; integrator runs `cd consoles && node build.mjs`.
- [x] accesscontextmanager methods in the IAM catalog (wave 2, spliced without drift).
- [ ] No differential test against real Cloud Armor / VPC-SC / IAP; WAF signatures are Vyomi patterns.
- [x] Enforcement on Storage/BigQuery/KMS/Secret Manager + audit log + SCC (wave 2). Other services (Pub/Sub, Spanner, Cloud Run ...) and gRPC-only paths are not gated; internal service-to-service calls carry no source headers.
- [ ] Cloud IDS has no finding source; the LB path is an echo, not a real data plane; Private CA has no KMS-backed keys.
- [ ] Not exercised on Nano :8099 or the Docker stack (wire_ingress gate tested in-process only; consoles bundle not rebuilt: wave 2 added tabs Enforcement and Private CA in source).

## Testing
`PYTHONPATH=. python3 tests/conformance/test_gcp_security_core.py` (104 checks, in-process router), `CAP_ONLY=security-controls tests/conformance/test_capabilities.py`,
`test_gcp_posture.py`, `test_gcp_iam_core.py`, `test_gcp_scc_core.py`, `test_iam_catalog.py` green; wave 2: `tests/conformance/test_gcp_security_wave2.py` (94 checks; 96 with `cryptography` on the path, RSA/P-384 + openssl), `test_gcp_logging_core.py`, `test_gcp_orgpolicy_sim.py`, `test_gcp_binauthz.py` green; `wasm/build_cores.py` import-closed; `gen_mcp_matrix.py --check` clean.
Not run: Nano browser, Docker stack, gcloud/SDK clients against the new routes, console UI.
