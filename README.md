# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-07T07:40:12+00:00

Tracking 4388 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**10 change(s), 9 actionable.**
- 🔧 `operation-removed` GCP secretmanager/v1: operation secretmanager.projects.locations.backups.create removed
- 🔧 `operation-removed` GCP secretmanager/v1: operation secretmanager.projects.locations.backups.delete removed
- 🔧 `operation-removed` GCP secretmanager/v1: operation secretmanager.projects.locations.backups.get removed
- 🔧 `operation-removed` GCP secretmanager/v1: operation secretmanager.projects.locations.backups.list removed
- 🔧 `operation-removed` GCP secretmanager/v1: operation secretmanager.projects.locations.backups.patch removed
- 🔧 `operation-removed` GCP secretmanager/v1: operation secretmanager.projects.locations.backups.restore removed
- 🔧 `operation-removed` GCP secretmanager/v1: operation secretmanager.projects.locations.operations.cancel removed
- 🔧 `operation-removed` GCP secretmanager/v1: operation secretmanager.projects.locations.operations.get removed
- 🔧 `operation-removed` GCP secretmanager/v1: operation secretmanager.projects.locations.operations.list removed
- · `spec-commit` Azure cosmos-db: Ensure one tag per Cosmos DB operation (#48657) ([link](https://github.com/Azure/azure-rest-api-specs/commit/fdcafe9a796d2871351c4fa09c63771860f28832))

Sources that failed this run (2): maven/com.azure:azure-cosmos: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-appconfiguration: The read operation timed out

Filed 0 backlog issue(s) labelled `upstream-drift`; 0 pending.
