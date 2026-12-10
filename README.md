# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-10T14:43:25+00:00

Tracking 4422 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**16 change(s), 16 actionable.**
- 🔧 `operation-added` GCP iam/v1: new operation iam.locations.workforcePools.installedApps.create
- 🔧 `operation-added` GCP iam/v1: new operation iam.locations.workforcePools.installedApps.delete
- 🔧 `operation-added` GCP iam/v1: new operation iam.locations.workforcePools.installedApps.get
- 🔧 `operation-added` GCP iam/v1: new operation iam.locations.workforcePools.installedApps.list
- 🔧 `operation-added` GCP iam/v1: new operation iam.locations.workforcePools.installedApps.patch
- 🔧 `operation-added` GCP iam/v1: new operation iam.locations.workforcePools.installedApps.undelete
- 🔧 `operation-added` GCP iam/v1: new operation iam.organizations.locations.workloadIdentityPools.get
- 🔧 `operation-added` GCP iam/v1: new operation iam.organizations.locations.workloadIdentityPools.list
- 🔧 `operation-added` GCP iam/v1: new operation iam.organizations.locations.workloadIdentityPools.patch
- 🔧 `operation-added` GCP sqladmin/v1beta4: new operation sql.customerManagedCertificates.delete
- 🔧 `operation-added` GCP sqladmin/v1beta4: new operation sql.customerManagedCertificates.list
- 🔧 `operation-added` GCP sqladmin/v1beta4: new operation sql.customerManagedCertificates.update
- 🔧 `operation-added` GCP sqladmin/v1beta4: new operation sql.instances.executeSqlReadOnly
- 🔧 `operation-added` GCP sqladmin/v1beta4: new operation sql.instances.start
- 🔧 `operation-added` GCP sqladmin/v1beta4: new operation sql.instances.stop
- 🔧 `operation-added` GCP sqladmin/v1beta4: new operation sql.projects.instances.reconcileNetworking

Sources that failed this run (8): maven/software.amazon.awssdk:sqs: The read operation timed out; maven/com.google.cloud:google-cloud-pubsub: The read operation timed out; maven/com.azure:azure-storage-blob: The read operation timed out; maven/com.azure:azure-cosmos: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-appconfiguration: The read operation timed out; maven/com.azure:azure-data-appconfiguration: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-cognitiveservices: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-dns: The read operation timed out

Filed 3 backlog issue(s) labelled `upstream-drift`; 0 pending.
