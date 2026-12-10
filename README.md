# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-10T12:43:18+00:00

Tracking 4412 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**13 change(s), 10 actionable.**
- 🔧 `operation-added` GCP iam/v1: new operation iam.locations.workforcePools.installedApps.create
- 🔧 `operation-added` GCP iam/v1: new operation iam.locations.workforcePools.installedApps.delete
- 🔧 `operation-added` GCP iam/v1: new operation iam.locations.workforcePools.installedApps.get
- 🔧 `operation-added` GCP iam/v1: new operation iam.locations.workforcePools.installedApps.list
- 🔧 `operation-added` GCP iam/v1: new operation iam.locations.workforcePools.installedApps.patch
- 🔧 `operation-added` GCP iam/v1: new operation iam.locations.workforcePools.installedApps.undelete
- 🔧 `operation-removed` GCP sqladmin/v1beta4: operation sql.instances.executeSqlReadOnly removed
- 🔧 `operation-removed` GCP sqladmin/v1beta4: operation sql.instances.start removed
- 🔧 `operation-removed` GCP sqladmin/v1beta4: operation sql.instances.stop removed
- 🔧 `operation-removed` GCP sqladmin/v1beta4: operation sql.projects.instances.reconcileNetworking removed
- · `operation-removed` GCP sqladmin/v1beta4: operation sql.customerManagedCertificates.delete removed
- · `operation-removed` GCP sqladmin/v1beta4: operation sql.customerManagedCertificates.list removed
- · `operation-removed` GCP sqladmin/v1beta4: operation sql.customerManagedCertificates.update removed

Sources that failed this run (7): maven/software.amazon.awssdk:dynamodb: The read operation timed out; maven/software.amazon.awssdk:sqs: The read operation timed out; maven/com.google.cloud:google-cloud-storage: The read operation timed out; maven/com.azure:azure-cosmos: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-appcontainers: The read operation timed out; maven/com.azure:azure-data-appconfiguration: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-dns: The read operation timed out

Filed 0 backlog issue(s) labelled `upstream-drift`; 0 pending.
