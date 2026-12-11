# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-11T20:44:08+00:00

Tracking 4415 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**8 change(s), 4 actionable.**
- 🔧 `operation-removed` GCP sqladmin/v1beta4: operation sql.instances.executeSqlReadOnly removed
- 🔧 `operation-removed` GCP sqladmin/v1beta4: operation sql.instances.start removed
- 🔧 `operation-removed` GCP sqladmin/v1beta4: operation sql.instances.stop removed
- 🔧 `operation-removed` GCP sqladmin/v1beta4: operation sql.projects.instances.reconcileNetworking removed
- · `announcement` AWS Sign-In now supports interface VPC endpoints in AWS GovCloud (US) Regions ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/aws-sign-in-vpc-govcloud-us/))
- · `operation-removed` GCP sqladmin/v1beta4: operation sql.customerManagedCertificates.delete removed
- · `operation-removed` GCP sqladmin/v1beta4: operation sql.customerManagedCertificates.list removed
- · `operation-removed` GCP sqladmin/v1beta4: operation sql.customerManagedCertificates.update removed

Sources that failed this run (3): maven/software.amazon.awssdk:dynamodb: The read operation timed out; maven/software.amazon.awssdk:sqs: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-cognitiveservices: The read operation timed out

Filed 0 backlog issue(s) labelled `upstream-drift`; 0 pending.
