# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-09T23:41:57+00:00

Tracking 4412 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**8 change(s), 6 actionable.**
- 🔧 `operation-added` GCP iam/v1: new operation iam.locations.workforcePools.installedApps.create
- 🔧 `operation-added` GCP iam/v1: new operation iam.locations.workforcePools.installedApps.delete
- 🔧 `operation-added` GCP iam/v1: new operation iam.locations.workforcePools.installedApps.get
- 🔧 `operation-added` GCP iam/v1: new operation iam.locations.workforcePools.installedApps.list
- 🔧 `operation-added` GCP iam/v1: new operation iam.locations.workforcePools.installedApps.patch
- 🔧 `operation-added` GCP iam/v1: new operation iam.locations.workforcePools.installedApps.undelete
- · `announcement` AWS Workload Credentials Provider now supports Region failover for AWS Secrets Manager ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/aws-workload-credentials-provider-failover/))
- · `announcement` Amazon RDS for SQL Server supports BYOM major version upgrade and Developer Edition snapshot restore ([link](https://aws.amazon.com/about-aws/whats-new/2026/11/rds-sql-server-byom-and-developer-edition-enhancements/))

Sources that failed this run (3): maven/software.amazon.awssdk:sqs: The read operation timed out; maven/com.azure:azure-security-keyvault-secrets: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-cognitiveservices: The read operation timed out

Filed 0 backlog issue(s) labelled `upstream-drift`; 0 pending.
