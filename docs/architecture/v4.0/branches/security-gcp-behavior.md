# v4/security-gcp-behavior

Owner: claude session (security GCP behavior) - Started: 2026-12-11 - Base: origin/v4-on-main (20a76de47) - Status: wave 3 done (audit gaps fixed), pushed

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

### Org Policy / Binary Authorization audit (wave 2 gaps, all addressed in wave 3, see below)
- [x] Org Policy catalog constraints without a hook: 39 of 53 are now enforced (was 12). Still not enforced: iam.automaticIamGrantsForDefaultServiceAccounts, iam.disableCrossProjectServiceAccountUsage, iam.workloadIdentityPool*, gcp.detailedAuditLoggingMode, compute.skipDefaultNetworkCreation (Vyomi never creates a default network), compute.disableVpcExternalIpv6, compute.restrictSharedVpcHostProjects, compute.restrictProtocolForwardingCreationForTypes, essentialcontacts.allowedContactDomains, cloudbuild.allowedIntegrations, ainotebooks.*, container.restrictNoncompliantDiagnosticDataAccess.
- [x] Conditional (tag) rules evaluated; custom constraints added; compute/SQL hooks now also run on the wire_ingress direct dispatch (gcs, secrets, kms, bigquery, iam, compute) through the same `gcp_security_enforce.orgpolicy_gate`; violations written to the policy audit log and SCC.
- [x] Binary Authorization: GKE admission (simulated data plane), continuous validation, audit entries, breakglass, Cloud Build / Cloud Deploy hooks still NOT modelled.

## Wave 3 (2026-12-12): Org Policy enforcement + Binary Authorization depth
- `core/gcp_orgpolicy_core.py`: `evaluate_request(store, method, path, query, body, headers, ctx) -> Result(enforced, dry)` is the one evaluator; `request_gate` (kept) raises the first enforced violation. Table of routes -> hook handlers
  (storage, iam, compute, sql, bigquery, kms, run, functions, gke, serviceusage). Every hook evaluates spec (enforced) and dryRunSpec (logged only) through `_Ev.boolean/value`.
  Tag conditions: `condition.expression` over `resource.matchTag/matchTagId/hasTagKey/hasTagKeyId` (CEL subset core got a registered-method hook `fns[".name"]`), first true conditional rule wins else the unconditional rule.
  Custom constraints: `store.custom_constraints` (RM store), CRUD at `organizations/N/customConstraints`, CEL `condition` over the request body as `resource`, CREATE/UPDATE, ALLOW/DENY, ten resource types; policies enforce them through `custom.X`.
- `core/gcp_security_enforce.py`: `orgpolicy_gate` (policy audit log `OrgPolicyViolationInfo`, status 9, dry-run entries, SCC ORG_POLICY_VIOLATION / ORG_POLICY_DRY_RUN_VIOLATION), `binauthz_event` (binaryauthorization.googleapis.com audit entries,
  continuous_validation log, SCC BINARY_AUTHORIZATION_DENIED / _DRY_RUN_VIOLATION / _CV_VIOLATION), `install_binauthz` (non-persisted hooks `_ba_emit`, `_ba_kms` on the Run store, `_admit`, `_post_k8s` on the GKE store).
  The router calls the Org Policy gate before `gcp_security.pre` (so Functions v2 / Service Usage, answered by gcp_wire_ext, are gated too); wire_ingress calls it for its GCP services.
- `core/gcp_binauthz_core.py`: `gke_admit` (rule precedence service account > namespace > cluster > default; allowlist/global images; breakglass pod annotation; dry-run), `continuous_validate` + `validate_pod` (gkePolicy checkSets:
  imageFreshness, trustedDirectory, simpleSigningAttestation, vulnerability; scopes; allowlists), KMS-backed attestor keys (`kms_version`, re-resolved at verification), `attestations:signAndCreate`, `platforms/gke:admissionEvaluate`,
  `continuousValidation[:run]`, `platforms/gke/policies/{id}:runContinuousValidation`, Cloud Run breakglass (annotation + `breakglassJustification`). Decisions carry `decision` ALLOW / DENY / DRYRUN_DENY / BREAKGLASS.
- `core/gcp_gke_dataplane_core.py`: admission hook `ADMISSION` (per request, set by `gcp_container_core` from `store._admit`), bare Pod create, controller pods blocked with ReplicaFailure + FailedCreate event, namespace events; `core/gcp_container_core.py` keeps/validates `binaryAuthorization`, `workloadIdentityConfig`, `shieldedNodes` and `desiredBinaryAuthorization`.
- `core/gcp_kms_core.py`: ASYMMETRIC_SIGN keys with EC_SIGN_P256_SHA256 (real P-256 material), `cryptoKeyVersions/{v}:asymmetricSign` and `:getPublicKey`; encrypt on such a key is refused.
- Console: Security controls got tabs "Org Policy" (constraint catalog with enforced flag, custom constraints, request evaluator via the Vyomi extension `POST /v2/projects/{p}/policies:evaluateRequest`, violations) and "Binary Authorization" (project policy, admission evaluator, decisions, continuous validation run + results). The Enforcement tab now filters the policy log to VPC-SC entries.
- Honest limits: container.managed.* constraint names are from documentation memory and unverified; no KMS-specific constraint; a custom-constraint field missing from the request body is a CEL error (no proto defaults); GKE admission does not wrap a real k3s API server;
  the audit `methodName`/metadata type for Binary Authorization decisions are Vyomi's; slsaCheck refused; Cloud Build / Cloud Deploy attestation hooks absent; CV runs on change and on demand, not every 24 h.

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Evaluate endpoints plus a gate on four services (wave 2) | Hook every simulated GCP call into perimeters | Storage, BigQuery, KMS and Secret Manager are the services perimeters protect first; one gate per entry path, not per core |
| Keep Armor policies in the generic compute store, hook only the rule verbs | New policy store | get/list/delete/IAM/labels keep working and Terraform/gcloud see one resource |
| One CEL subset module | Per-engine ad hoc parsing | Same grammar for Armor, custom levels, IAP conditions |
| ES256 JWT when `cryptography` exists, HS256 otherwise | Always HS256 | Real clients verify ES256; Pyodide may lack the module |
| Grade C labelling, capabilities `limited` | `full` | Deterministic rules, no differential tests against Google |

## Open issues
- [ ] `consoles` bundles (`wasm/v4`, `static/v4`) NOT rebuilt (waves 2 and 3 source changes in Controls.jsx / api.js): `consoles/node_modules` absent in this worktree; integrator runs `cd consoles && node build.mjs`.
- [x] accesscontextmanager methods in the IAM catalog (wave 2, spliced without drift).
- [ ] No differential test against real Cloud Armor / VPC-SC / IAP; WAF signatures are Vyomi patterns.
- [x] Enforcement on Storage/BigQuery/KMS/Secret Manager + audit log + SCC (wave 2). Other services (Pub/Sub, Spanner, Cloud Run ...) and gRPC-only paths are not gated; internal service-to-service calls carry no source headers.
- [ ] Cloud IDS has no finding source; the LB path is an echo, not a real data plane; Private CA has no KMS-backed keys.
- [ ] Not exercised on Nano :8099 or the Docker stack (wire_ingress gate tested in-process only; consoles bundle not rebuilt: wave 2 added tabs Enforcement and Private CA in source).

## Testing
Wave 3: `tests/conformance/test_gcp_security_wave3.py` (124 checks: 39-constraint hook sweep, tag conditions, custom constraints, dry-run, audit + SCC, KMS asymmetric signing, GKE admission through the data plane, continuous validation, breakglass, Cloud Run preserved); `CAP_ONLY=security-controls tests/conformance/test_capabilities.py`; `gen_mcp_matrix.py --check` clean; `wasm/build_cores.py` import-closed.
`PYTHONPATH=. python3 tests/conformance/test_gcp_security_core.py` (104 checks, in-process router), `CAP_ONLY=security-controls tests/conformance/test_capabilities.py`,
`test_gcp_posture.py`, `test_gcp_iam_core.py`, `test_gcp_scc_core.py`, `test_iam_catalog.py` green; wave 2: `tests/conformance/test_gcp_security_wave2.py` (94 checks; 96 with `cryptography` on the path, RSA/P-384 + openssl), `test_gcp_logging_core.py`, `test_gcp_orgpolicy_sim.py`, `test_gcp_binauthz.py` green; `wasm/build_cores.py` import-closed; `gen_mcp_matrix.py --check` clean.
Not run: Nano browser, Docker stack, gcloud/SDK clients against the new routes, console UI.
