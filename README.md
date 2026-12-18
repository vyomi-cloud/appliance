# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-18T17:53:49+00:00

Tracking 4428 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**2 change(s), 0 actionable.**
- · `announcement` Amazon RDS for Oracle now supports the December 2026 Monthly Recommended Patch ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/rds-oracle-december-2026-mrp/))
- · `spec-commit` Azure compute: [BulkActions] client tsp changes for dot NET sdk customizations for 1.2.0 (#48960) ([link](https://github.com/Azure/azure-rest-api-specs/commit/2293cdf4146b06b57f9038aa93d17c67d25023d7))

Sources that failed this run (3): maven/software.amazon.awssdk:dynamodb: The read operation timed out; maven/com.azure:azure-security-keyvault-secrets: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-appcontainers: The read operation timed out

Filed 0 backlog issue(s) labelled `upstream-drift`; 0 pending.
