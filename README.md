# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-14T02:51:16+00:00

Tracking 4415 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**2 change(s), 0 actionable.**
- · `spec-commit` Azure monitor: Enable `@azure-tools/typespec-azure-resource-manager/scope-path-segment-casing` linter rule (#48575) ([link](https://github.com/Azure/azure-rest-api-specs/commit/2b325aab87016eb19c2a8b88466b32c9baef6403))
- · `spec-commit` Azure resources: Enable `@azure-tools/typespec-azure-resource-manager/scope-path-segment-casing` linter rule (#48575) ([link](https://github.com/Azure/azure-rest-api-specs/commit/2b325aab87016eb19c2a8b88466b32c9baef6403))

Sources that failed this run (6): maven/software.amazon.awssdk:s3: The read operation timed out; maven/software.amazon.awssdk:sqs: The read operation timed out; maven/com.google.cloud:google-cloud-firestore: The read operation timed out; maven/com.azure:azure-storage-blob: The read operation timed out; maven/com.azure:azure-cosmos: The read operation timed out; maven/com.azure:azure-data-appconfiguration: The read operation timed out

Filed 0 backlog issue(s) labelled `upstream-drift`; 0 pending.
