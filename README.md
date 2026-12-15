# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-15T20:52:17+00:00

Tracking 4422 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**9 change(s), 2 actionable.**
- 🔧 `operation-changed` AWS rds: operation RestoreDBInstanceFromDBSnapshot changed
- 🔧 `operation-changed` AWS rds: operation RestoreDBInstanceToPointInTime changed
- · `announcement` AWS Resilience Hub adds three new capabilities ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/aws-resilience-hub-adds-three-new-capabilities/))
- · `announcement` Amazon Connect Customer now provides an event stream for agent time-off events ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/amazon-connect-customer-time-off-event-stream/))
- · `release` go:github.com/aws/aws-sdk-go-v2/service/dynamodb: v1.76.0 → v1.76.1
- · `release` go:github.com/aws/aws-sdk-go-v2/service/s3: v1.119.0 → v1.119.1
- · `release` go:github.com/aws/aws-sdk-go-v2/service/sqs: v1.55.0 → v1.55.1
- · `release` pypi:boto3: 1.45.0 → 1.45.1
- · `release` pypi:botocore: 1.45.0 → 1.45.1

Sources that failed this run (5): maven/software.amazon.awssdk:sqs: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-appcontainers: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-appconfiguration: The read operation timed out; maven/com.azure:azure-data-appconfiguration: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-dns: The read operation timed out

Filed 2 backlog issue(s) labelled `upstream-drift`; 0 pending.
