# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-09T22:41:56+00:00

Tracking 4406 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**8 change(s), 5 actionable.**
- 🔧 `spec-commit` Azure compute: .net customizations for ga-version 2026-10-16 (#48865) ([link](https://github.com/Azure/azure-rest-api-specs/commit/cdd63e29d74ae5f887e0fa430dcd7cd6481bd9f5))
- 🔧 `operation-removed` GCP sqladmin/v1beta4: operation sql.instances.executeSqlReadOnly removed
- 🔧 `operation-removed` GCP sqladmin/v1beta4: operation sql.instances.start removed
- 🔧 `operation-removed` GCP sqladmin/v1beta4: operation sql.instances.stop removed
- 🔧 `operation-removed` GCP sqladmin/v1beta4: operation sql.projects.instances.reconcileNetworking removed
- · `operation-removed` GCP sqladmin/v1beta4: operation sql.customerManagedCertificates.delete removed
- · `operation-removed` GCP sqladmin/v1beta4: operation sql.customerManagedCertificates.list removed
- · `operation-removed` GCP sqladmin/v1beta4: operation sql.customerManagedCertificates.update removed

Sources that failed this run (5): maven/software.amazon.awssdk:sqs: The read operation timed out; maven/com.google.cloud:google-cloud-storage: The read operation timed out; maven/com.google.cloud:google-cloud-firestore: The read operation timed out; maven/com.azure:azure-storage-blob: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-appconfiguration: The read operation timed out

Filed 1 backlog issue(s) labelled `upstream-drift`; 0 pending.
