# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-17T20:53:17+00:00

Tracking 4428 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**18 change(s), 2 actionable.**
- 🔧 `spec-commit` Azure compute: CRS add stable 2026-12-05 API version - Spot priority property, promote compute placement scores API to stable (#48617) ([link](https://github.com/Azure/azure-rest-api-specs/commit/07dc4c52e66a1fea817e2a96a0f3281eab8f7d12))
- 🔧 `lifecycle` Google Kubernetes Engine: No channel (deprecated) (December 16, 2026) ([link](https://docs.cloud.google.com/release-notes#December_16_2026))
- · `announcement` AWS Lambda now supports layers with tag-based access control for all layer versions ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/aws-lambda-layers-resource-tags-abac/))
- · `announcement` Google Kubernetes Engine: Change (December 16, 2026) ([link](https://docs.cloud.google.com/release-notes#December_16_2026))
- · `announcement` Google Kubernetes Engine: Change (December 16, 2026) ([link](https://docs.cloud.google.com/release-notes#December_16_2026))
- · `announcement` Google Kubernetes Engine: Change (December 16, 2026) ([link](https://docs.cloud.google.com/release-notes#December_16_2026))
- · `announcement` Google Kubernetes Engine: Change (December 16, 2026) ([link](https://docs.cloud.google.com/release-notes#December_16_2026))
- · `announcement` Google Kubernetes Engine: Change (December 16, 2026) ([link](https://docs.cloud.google.com/release-notes#December_16_2026))
- · `announcement` Google Kubernetes Engine: Change (December 16, 2026) ([link](https://docs.cloud.google.com/release-notes#December_16_2026))
- · `announcement` Google Kubernetes Engine: Extended channel (December 16, 2026) ([link](https://docs.cloud.google.com/release-notes#December_16_2026))
- · `announcement` Google Kubernetes Engine: Rapid channel (December 16, 2026) ([link](https://docs.cloud.google.com/release-notes#December_16_2026))
- · `announcement` Google Kubernetes Engine: Regular channel (December 16, 2026) ([link](https://docs.cloud.google.com/release-notes#December_16_2026))
- · `announcement` Google Kubernetes Engine: Security (December 16, 2026) ([link](https://docs.cloud.google.com/release-notes#December_16_2026))
- · `announcement` Google Kubernetes Engine: Stable channel (December 16, 2026) ([link](https://docs.cloud.google.com/release-notes#December_16_2026))
- · `release` go:github.com/aws/aws-sdk-go-v2/service/dynamodb: v1.76.1 → v1.76.2
- · `release` go:github.com/aws/aws-sdk-go-v2/service/sqs: v1.55.1 → v1.55.2
- · `release` pypi:boto3: 1.45.2 → 1.45.3
- · `release` pypi:botocore: 1.45.2 → 1.45.3

Sources that failed this run (1): maven/com.azure:azure-cosmos: The read operation timed out

Filed 2 backlog issue(s) labelled `upstream-drift`; 0 pending.
