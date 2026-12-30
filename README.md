# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-30T21:11:35+00:00

Tracking 4428 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**4 change(s), 0 actionable.**
- · `release` go:github.com/aws/aws-sdk-go-v2/service/dynamodb: v1.76.5 → v1.76.6
- · `release` go:github.com/aws/aws-sdk-go-v2/service/sqs: v1.55.5 → v1.55.6
- · `release` pypi:boto3: 1.45.10 → 1.45.11
- · `release` pypi:botocore: 1.45.10 → 1.45.11

Sources that failed this run (2): maven/com.google.cloud:google-cloud-firestore: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-dns: The read operation timed out

Filed 0 backlog issue(s) labelled `upstream-drift`; 0 pending.
