# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-10T19:43:30+00:00

Tracking 4412 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**8 change(s), 6 actionable.**
- 🔧 `operation-added` GCP iam/v1: new operation iam.locations.workforcePools.installedApps.create
- 🔧 `operation-added` GCP iam/v1: new operation iam.locations.workforcePools.installedApps.delete
- 🔧 `operation-added` GCP iam/v1: new operation iam.locations.workforcePools.installedApps.get
- 🔧 `operation-added` GCP iam/v1: new operation iam.locations.workforcePools.installedApps.list
- 🔧 `operation-added` GCP iam/v1: new operation iam.locations.workforcePools.installedApps.patch
- 🔧 `operation-added` GCP iam/v1: new operation iam.locations.workforcePools.installedApps.undelete
- · `release` cli:aws: 2.43.6 → 2.43.7
- · `release` go:github.com/aws/aws-sdk-go-v2/service/sqs: v1.54.0 → v1.54.1

Sources that failed this run (11): maven/software.amazon.awssdk:s3: The read operation timed out; maven/software.amazon.awssdk:dynamodb: The read operation timed out; maven/software.amazon.awssdk:sqs: The read operation timed out; maven/com.google.cloud:google-cloud-storage: The read operation timed out; maven/com.google.cloud:google-cloud-firestore: The read operation timed out; maven/com.azure:azure-cosmos: The read operation timed out; maven/com.azure:azure-security-keyvault-secrets: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-appcontainers: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-appconfiguration: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-cognitiveservices: The read operation timed out

Filed 0 backlog issue(s) labelled `upstream-drift`; 0 pending.
