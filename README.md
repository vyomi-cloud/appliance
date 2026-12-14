# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-14T20:51:49+00:00

Tracking 4422 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**6 change(s), 0 actionable.**
- · `announcement` The AWS assistant now provides general guidance to AWS Management Console users without IAM permissions ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/aws-assistant-without-iam-permissions/))
- · `announcement` Virtual Private Cloud: Feature (December 14, 2026) ([link](https://docs.cloud.google.com/release-notes#December_14_2026))
- · `release` go:github.com/aws/aws-sdk-go-v2/service/dynamodb: v1.75.1 → v1.76.0
- · `release` go:github.com/aws/aws-sdk-go-v2/service/s3: v1.118.1 → v1.119.0
- · `release` pypi:boto3: 1.44.23 → 1.45.0
- · `release` pypi:botocore: 1.44.23 → 1.45.0

Sources that failed this run (3): maven/software.amazon.awssdk:dynamodb: The read operation timed out; maven/com.azure:azure-storage-blob: The read operation timed out; maven/com.azure:azure-security-keyvault-secrets: The read operation timed out

Filed 0 backlog issue(s) labelled `upstream-drift`; 0 pending.
