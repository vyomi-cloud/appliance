# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-23T05:50:46+00:00

Tracking 4428 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**1 change(s), 1 actionable.**
- 🔧 `spec-commit` Azure network: Release Network API Version 2026-07-01 (#48948) ([link](https://github.com/Azure/azure-rest-api-specs/commit/e4aab311ed3999744c90582b9f6763ec2e656f00))

Sources that failed this run (6): maven/com.google.cloud:google-cloud-storage: The read operation timed out; maven/com.azure:azure-storage-blob: The read operation timed out; maven/com.azure:azure-security-keyvault-secrets: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-appconfiguration: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-dns: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-loganalytics: The read operation timed out

Filed 1 backlog issue(s) labelled `upstream-drift`; 0 pending.
