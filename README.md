# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-08T20:41:17+00:00

Tracking 4397 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**11 change(s), 0 actionable.**
- · `operation-removed` GCP iam/v1: operation iam.locations.workforcePools.installedApps.create removed
- · `operation-removed` GCP iam/v1: operation iam.locations.workforcePools.installedApps.delete removed
- · `operation-removed` GCP iam/v1: operation iam.locations.workforcePools.installedApps.get removed
- · `operation-removed` GCP iam/v1: operation iam.locations.workforcePools.installedApps.list removed
- · `operation-removed` GCP iam/v1: operation iam.locations.workforcePools.installedApps.patch removed
- · `operation-removed` GCP iam/v1: operation iam.locations.workforcePools.installedApps.undelete removed
- · `release` go:github.com/aws/aws-sdk-go-v2/service/dynamodb: v1.74.4 → v1.74.5
- · `release` go:github.com/aws/aws-sdk-go-v2/service/s3: v1.117.1 → v1.117.2
- · `release` go:github.com/aws/aws-sdk-go-v2/service/sqs: v1.53.3 → v1.53.4
- · `release` pypi:boto3: 1.44.20 → 1.44.21
- · `release` pypi:botocore: 1.44.20 → 1.44.21

Filed 0 backlog issue(s) labelled `upstream-drift`; 0 pending.
