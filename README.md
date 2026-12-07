# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-07T09:40:18+00:00

Tracking 4388 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**9 change(s), 9 actionable.**
- 🔧 `operation-removed` GCP secretmanager/v1: operation secretmanager.projects.locations.backups.create removed
- 🔧 `operation-removed` GCP secretmanager/v1: operation secretmanager.projects.locations.backups.delete removed
- 🔧 `operation-removed` GCP secretmanager/v1: operation secretmanager.projects.locations.backups.get removed
- 🔧 `operation-removed` GCP secretmanager/v1: operation secretmanager.projects.locations.backups.list removed
- 🔧 `operation-removed` GCP secretmanager/v1: operation secretmanager.projects.locations.backups.patch removed
- 🔧 `operation-removed` GCP secretmanager/v1: operation secretmanager.projects.locations.backups.restore removed
- 🔧 `operation-removed` GCP secretmanager/v1: operation secretmanager.projects.locations.operations.cancel removed
- 🔧 `operation-removed` GCP secretmanager/v1: operation secretmanager.projects.locations.operations.get removed
- 🔧 `operation-removed` GCP secretmanager/v1: operation secretmanager.projects.locations.operations.list removed

Sources that failed this run (8): maven/software.amazon.awssdk:s3: The read operation timed out; maven/software.amazon.awssdk:sqs: The read operation timed out; maven/com.google.cloud:google-cloud-storage: The read operation timed out; maven/com.azure:azure-storage-blob: The read operation timed out; maven/com.azure:azure-cosmos: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-appconfiguration: The read operation timed out; maven/com.azure:azure-data-appconfiguration: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-cognitiveservices: The read operation timed out

Filed 0 backlog issue(s) labelled `upstream-drift`; 0 pending.
