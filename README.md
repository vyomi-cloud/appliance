# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-15T18:52:15+00:00

Tracking 4422 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**9 change(s), 8 actionable.**
- 🔧 `lifecycle` Cloud Scheduler: Deprecated (December 15, 2026) ([link](https://docs.cloud.google.com/release-notes#December_15_2026))
- 🔧 `operation-added` GCP sqladmin/v1beta4: new operation sql.customerManagedCertificates.delete
- 🔧 `operation-added` GCP sqladmin/v1beta4: new operation sql.customerManagedCertificates.list
- 🔧 `operation-added` GCP sqladmin/v1beta4: new operation sql.customerManagedCertificates.update
- 🔧 `operation-added` GCP sqladmin/v1beta4: new operation sql.instances.executeSqlReadOnly
- 🔧 `operation-added` GCP sqladmin/v1beta4: new operation sql.instances.start
- 🔧 `operation-added` GCP sqladmin/v1beta4: new operation sql.instances.stop
- 🔧 `operation-added` GCP sqladmin/v1beta4: new operation sql.projects.instances.reconcileNetworking
- · `announcement` AWS Marketplace launches Buyer Eligibility Level events for SaaS sellers ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/marketplace-buyer-eligibility-events/))

Sources that failed this run (5): maven/software.amazon.awssdk:sqs: The read operation timed out; maven/com.google.cloud:google-cloud-storage: The read operation timed out; maven/com.google.cloud:google-cloud-pubsub: The read operation timed out; maven/com.azure:azure-security-keyvault-secrets: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-cognitiveservices: The read operation timed out

Filed 1 backlog issue(s) labelled `upstream-drift`; 0 pending.
