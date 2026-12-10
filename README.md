# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-10T20:44:20+00:00

Tracking 4415 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**9 change(s), 5 actionable.**
- 🔧 `operation-changed` AWS ec2: operation CreateVolume changed
- 🔧 `operation-changed` AWS elbv2: operation CreateTargetGroup changed
- 🔧 `operation-added` GCP iam/v1: new operation iam.organizations.locations.workloadIdentityPools.get
- 🔧 `operation-added` GCP iam/v1: new operation iam.organizations.locations.workloadIdentityPools.list
- 🔧 `operation-added` GCP iam/v1: new operation iam.organizations.locations.workloadIdentityPools.patch
- · `release` go:github.com/aws/aws-sdk-go-v2/service/dynamodb: v1.75.0 → v1.75.1
- · `release` go:github.com/aws/aws-sdk-go-v2/service/s3: v1.118.0 → v1.118.1
- · `release` pypi:boto3: 1.44.22 → 1.44.23
- · `release` pypi:botocore: 1.44.22 → 1.44.23

Sources that failed this run (9): maven/software.amazon.awssdk:s3: The read operation timed out; maven/software.amazon.awssdk:dynamodb: The read operation timed out; maven/com.google.cloud:google-cloud-storage: The read operation timed out; maven/com.google.cloud:google-cloud-firestore: The read operation timed out; maven/com.azure:azure-security-keyvault-secrets: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-appcontainers: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-appconfiguration: The read operation timed out; maven/com.azure:azure-data-appconfiguration: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-cognitiveservices: The read operation timed out

Filed 1 backlog issue(s) labelled `upstream-drift`; 0 pending.
