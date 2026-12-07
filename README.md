# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-07T16:40:31+00:00

Tracking 4397 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**10 change(s), 9 actionable.**
- 🔧 `operation-added` GCP secretmanager/v1: new operation secretmanager.projects.locations.backups.create
- 🔧 `operation-added` GCP secretmanager/v1: new operation secretmanager.projects.locations.backups.delete
- 🔧 `operation-added` GCP secretmanager/v1: new operation secretmanager.projects.locations.backups.get
- 🔧 `operation-added` GCP secretmanager/v1: new operation secretmanager.projects.locations.backups.list
- 🔧 `operation-added` GCP secretmanager/v1: new operation secretmanager.projects.locations.backups.patch
- 🔧 `operation-added` GCP secretmanager/v1: new operation secretmanager.projects.locations.backups.restore
- 🔧 `operation-added` GCP secretmanager/v1: new operation secretmanager.projects.locations.operations.cancel
- 🔧 `operation-added` GCP secretmanager/v1: new operation secretmanager.projects.locations.operations.get
- 🔧 `operation-added` GCP secretmanager/v1: new operation secretmanager.projects.locations.operations.list
- · `spec-commit` Azure compute: Preserve BulkActions deadline kind naming for C# (#48774) ([link](https://github.com/Azure/azure-rest-api-specs/commit/83cbb3c6beee995328fdec47705aba4802e2c734))

Sources that failed this run (5): maven/software.amazon.awssdk:s3: The read operation timed out; maven/com.azure:azure-storage-blob: The read operation timed out; maven/com.azure:azure-cosmos: The read operation timed out; maven/com.azure:azure-security-keyvault-secrets: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-dns: The read operation timed out

Filed 0 backlog issue(s) labelled `upstream-drift`; 0 pending.
