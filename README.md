# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-07T20:40:33+00:00

Tracking 4388 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**20 change(s), 9 actionable.**
- 🔧 `operation-removed` GCP secretmanager/v1: operation secretmanager.projects.locations.backups.create removed
- 🔧 `operation-removed` GCP secretmanager/v1: operation secretmanager.projects.locations.backups.delete removed
- 🔧 `operation-removed` GCP secretmanager/v1: operation secretmanager.projects.locations.backups.get removed
- 🔧 `operation-removed` GCP secretmanager/v1: operation secretmanager.projects.locations.backups.list removed
- 🔧 `operation-removed` GCP secretmanager/v1: operation secretmanager.projects.locations.backups.patch removed
- 🔧 `operation-removed` GCP secretmanager/v1: operation secretmanager.projects.locations.backups.restore removed
- 🔧 `operation-removed` GCP secretmanager/v1: operation secretmanager.projects.locations.operations.cancel removed
- 🔧 `operation-removed` GCP secretmanager/v1: operation secretmanager.projects.locations.operations.get removed
- 🔧 `operation-removed` GCP secretmanager/v1: operation secretmanager.projects.locations.operations.list removed
- · `announcement` AWS Quick introduces usage datasets for organization-wide observability ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/aws-quick-introduces-usage-datasets-organization-wide-observability/))
- · `announcement` Cloud Monitoring: Feature (December 07, 2026) ([link](https://docs.cloud.google.com/release-notes#December_07_2026))
- · `operation-removed` GCP iam/v1: operation iam.locations.workforcePools.installedApps.create removed
- · `operation-removed` GCP iam/v1: operation iam.locations.workforcePools.installedApps.delete removed
- · `operation-removed` GCP iam/v1: operation iam.locations.workforcePools.installedApps.get removed
- · `operation-removed` GCP iam/v1: operation iam.locations.workforcePools.installedApps.list removed
- · `operation-removed` GCP iam/v1: operation iam.locations.workforcePools.installedApps.patch removed
- · `operation-removed` GCP iam/v1: operation iam.locations.workforcePools.installedApps.undelete removed
- · `release` pypi:boto3: 1.44.19 → 1.44.20
- · `release` pypi:botocore: 1.44.19 → 1.44.20
- · `release` pypi:google-cloud-secret-manager: 2.33.0 → 2.34.0

Sources that failed this run (3): maven/com.azure:azure-storage-blob: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-dns: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-loganalytics: The read operation timed out

Filed 0 backlog issue(s) labelled `upstream-drift`; 0 pending.
