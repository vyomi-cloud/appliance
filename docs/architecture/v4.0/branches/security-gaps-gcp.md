# v4/security-gaps-gcp

Owner: security-gaps session - Started: 2026-12-14 - Base: origin/v4-on-main (20a76de47) + ff origin/v4/security-integration (2b7ab4ec3) - Status: in progress (ready for review)

## Purpose
Close the known GCP security gaps faithfully: Org Policy stored-only constraints, Binary Authorization slsaCheck + Cloud Build hook, DLP infoTypes + AES-SIV.
Where real behaviour cannot be reproduced the real error is returned explicitly and the limit is documented in capability JSON (never a faked success).

## Architecture
- Org Policy (core/gcp_orgpolicy_core.py): catalog 53 = 50 enforced + 3 `NOT_ENFORCEABLE` (each carries `vyomi.limit`). New request-gate hooks (same `_ROUTES`
  table the middleware and `policies:evaluateRequest` share): cross-project SA usage (instances, Cloud Run, functions, GKE node pools, Workbench), WIF provider
  create (`workloadIdentityPoolProviders`, `...AwsAccounts`), `enableXpnResource` (evaluated at the SERVICE project), external IPv6 (subnets + instance interfaces),
  protocol forwarding (forwarding rules to target instances; no longer counted as load balancers), Essential Contacts domains, Cloud Build GitHub triggers,
  Workbench public IP / access mode. `gcp.detailedAuditLoggingMode` is applied in `AwsWireRouter.gcp_audit` (Admin Activity entries gain `request`/`response`).
- Binary Authorization (core/gcp_binauthz_core.py + core/gcp_cloudbuild_core.py): Cloud Build calls `ctx["on_provenance"]` for each pushed image ->
  `record_build_provenance` stores a Container Analysis BUILD occurrence (in-toto SLSA v0.1 statement, DSSE envelope, ECDSA P-256 signature by an appliance-local
  builder key kept in `store.binauthz["builderKey"]`). `slsaCheck` rules verify it (project source, signature, subject digest, builder id, `configBasedBuildRequired`,
  `trustedSourceRepoPatterns`; any rule passes). BUILD occurrences cannot be created through the occurrences API.
- DLP (core/gcp_dlp_core.py): `_X` table of ~35 checksum/format validated infoTypes (by name only; default set unchanged + IPv6), `unsupported_info_type()` for
  ML/country-set names, `_siv()` AES-SIV for `cryptoDeterministicConfig` (deidentify, table cells, reidentify).

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| 3 constraints stay not-enforceable with reasons (`NOT_ENFORCEABLE`, `vyomi.limit`) | Faking enforcement; adding a default VPC / Editor auto-grant | Vyomi has no default network or auto Editor grant to switch off; changing baseline for every project to then "enforce" it would be a behaviour change, not fidelity. `container.restrictNoncompliantDiagnosticDataAccess` governs Google-operator access (no API path) |
| Builder key is appliance-local, not Google's | Accepting any posted BUILD occurrence; trusting real Cloud Build provenance | Google's signing key is unavailable; accepting unsigned/foreign provenance would fake verification. Real Cloud Build provenance is a documented limit |
| New DLP infoTypes only when named | Adding them to the default scan | Real default set is a subset; broad default would add false positives (9-digit ids, dates) and change existing behaviour |
| ML-only infoTypes -> explicit 400 | Silent ignore / invalid-name error | Truthful: the name is real, Vyomi cannot detect it |
| AES-SIV needs `cryptography`; 501 on Nano without it | Pure-Python AES-SIV | Appliance already depends on cryptography; pure-python AES is a large unaudited surface |
| xpn host restriction test uses host == service project | Creating a second project | One project per space in the Docker route table; hook itself evaluates at the service project node |

## Open issues
- [ ] Value vocabularies for `iam.workloadIdentityPoolProviders` (AWS = `https://sts.amazonaws.com`, SAML = entityID), `cloudbuild.allowedIntegrations` (`github.com`) and `ainotebooks.accessMode` (`single-user` / `service-account`) follow public docs from memory; not differential-tested.
- [ ] Cloud Build 2nd-gen connections (GitLab/Bitbucket) are not simulated, so `cloudbuild.allowedIntegrations` only gates GitHub triggers.
- [ ] `gcp.detailedAuditLoggingMode` adds request/response to Admin Activity entries only (Data Access logs unchanged).
- [ ] AES-SIV and DLP surrogate output formats follow the documentation, unverified against a real call; Nano has no `cryptography` (501).
- [ ] Cloud Deploy attestation hooks still not modelled.
- [ ] Docker route table / `security_diff live` not run (see Testing).

## Testing
Python: the portal venv (`portal-run/.venv`, py3.13 with fastapi + cryptography); the system python3.9 cannot import the appliance.
- tests/conformance/test_orgpolicy_live_consistency.py: 157/157 (every constraint enforced with a live-create 412 + evaluateRequest DENY, or listed in NOT_ENFORCEABLE; detailed audit on/off).
- tests/conformance/test_gcp_binauthz_slsa.py: 21/21 (new); test_gcp_binauthz.py 36/36; test_gcp_security_wave2.py 96; wave3 124; test_gcp_cloudbuild_core.py 47; test_gcp_orgpolicy_sim.py 8.
- tests/conformance/test_gcp_dlp_infotypes_siv.py: 77/77 (new); test_gcp_dlp_core.py 43; test_gcp_dlp_wave2.py 57.
- tests/conformance/test_security_docker_routing.py 107/107 (in-process server.app = the Docker route table); test_nano_core_lists.py 2 passed.
- tools/security_diff/run.sh test (49 passed) and `inproc` (all service rows vyomi-ok).
NOT run: a real Docker appliance container (the host Docker is shared with other sessions; no new containers started), Nano on :8099, `security_diff live/real`.
