# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-10T13:43:21+00:00

Tracking 4406 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**7 change(s), 0 actionable.**
- · `announcement` Compute Engine: Feature (December 10, 2026) ([link](https://docs.cloud.google.com/release-notes#December_10_2026))
- · `operation-removed` GCP iam/v1: operation iam.locations.workforcePools.installedApps.create removed
- · `operation-removed` GCP iam/v1: operation iam.locations.workforcePools.installedApps.delete removed
- · `operation-removed` GCP iam/v1: operation iam.locations.workforcePools.installedApps.get removed
- · `operation-removed` GCP iam/v1: operation iam.locations.workforcePools.installedApps.list removed
- · `operation-removed` GCP iam/v1: operation iam.locations.workforcePools.installedApps.patch removed
- · `operation-removed` GCP iam/v1: operation iam.locations.workforcePools.installedApps.undelete removed

Sources that failed this run (11): maven/software.amazon.awssdk:s3: The read operation timed out; maven/software.amazon.awssdk:sqs: The read operation timed out; maven/com.google.cloud:google-cloud-storage: The read operation timed out; maven/com.google.cloud:google-cloud-pubsub: The read operation timed out; maven/com.azure:azure-storage-blob: The read operation timed out; maven/com.azure:azure-security-keyvault-secrets: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-appcontainers: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-appconfiguration: The read operation timed out; maven/com.azure:azure-data-appconfiguration: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-cognitiveservices: The read operation timed out

Filed 0 backlog issue(s) labelled `upstream-drift`; 0 pending.
