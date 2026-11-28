# release-4.1.3

Cut from `origin/v4-on-main` (70d748eaf, 2026-11-29): v4/nano-endpoint-origin (service-worker origin, Azure ARM rewrites, endpoint audit, metrics wait) and v4/cli-check-failure-detail.

## Open issues
- Nano CLI `gcp-container` fails in CI on the 4.1.2 re-run (tier Free despite the seeded Max licence); cause not found, not reproduced when this was cut. A local run of the real harness was still in progress.
- 4.1.2 stays red in Release checks: `nano-ui-endpoint-audit` and `nano-ui-aws-endpoint-origin` fail on it by design, `gcp-container` and `gcp-redis` intermittently.
- Full `nano-ui` / `nano-cli` suites had not been run on this code before the cut; 4.1.3's Release checks are that first full run.
