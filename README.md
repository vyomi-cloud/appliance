# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-10T22:43:51+00:00

Tracking 4415 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**18 change(s), 13 actionable.**
- 🔧 `operation-added` GCP iam/v1: new operation iam.locations.workforcePools.installedApps.create
- 🔧 `operation-added` GCP iam/v1: new operation iam.locations.workforcePools.installedApps.delete
- 🔧 `operation-added` GCP iam/v1: new operation iam.locations.workforcePools.installedApps.get
- 🔧 `operation-added` GCP iam/v1: new operation iam.locations.workforcePools.installedApps.list
- 🔧 `operation-added` GCP iam/v1: new operation iam.locations.workforcePools.installedApps.patch
- 🔧 `operation-added` GCP iam/v1: new operation iam.locations.workforcePools.installedApps.undelete
- 🔧 `operation-added` GCP iam/v1: new operation iam.organizations.locations.workloadIdentityPools.get
- 🔧 `operation-added` GCP iam/v1: new operation iam.organizations.locations.workloadIdentityPools.list
- 🔧 `operation-added` GCP iam/v1: new operation iam.organizations.locations.workloadIdentityPools.patch
- 🔧 `operation-removed` GCP sqladmin/v1beta4: operation sql.instances.executeSqlReadOnly removed
- 🔧 `operation-removed` GCP sqladmin/v1beta4: operation sql.instances.start removed
- 🔧 `operation-removed` GCP sqladmin/v1beta4: operation sql.instances.stop removed
- 🔧 `operation-removed` GCP sqladmin/v1beta4: operation sql.projects.instances.reconcileNetworking removed
- · `announcement` AWS Advanced Rust Driver Wrapper is generally available ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/aws-rust-driver-wrapper-ga/))
- · `announcement` Amazon SES introduces Autonomous Replies to enable AI-powered email conversations ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/amazon-ses-autonomous-replies/))
- · `operation-removed` GCP sqladmin/v1beta4: operation sql.customerManagedCertificates.delete removed
- · `operation-removed` GCP sqladmin/v1beta4: operation sql.customerManagedCertificates.list removed
- · `operation-removed` GCP sqladmin/v1beta4: operation sql.customerManagedCertificates.update removed

Sources that failed this run (10): maven/software.amazon.awssdk:sqs: The read operation timed out; maven/com.google.cloud:google-cloud-pubsub: The read operation timed out; maven/com.google.cloud:google-cloud-firestore: The read operation timed out; maven/com.azure:azure-storage-blob: The read operation timed out; maven/com.azure:azure-cosmos: The read operation timed out; maven/com.azure:azure-security-keyvault-secrets: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-appcontainers: The read operation timed out; maven/com.azure:azure-data-appconfiguration: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-cognitiveservices: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-dns: The read operation timed out

Filed 0 backlog issue(s) labelled `upstream-drift`; 0 pending.
