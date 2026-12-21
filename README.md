# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-21T18:46:32+00:00

Tracking 4428 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**3 change(s), 0 actionable.**
- · `announcement` AWS IAM Identity Center now supports disabling and enabling users through the Identity Store API ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/iam-identity-store-disable-enable-users/))
- · `announcement` [Launched] Generally Available: Vector data type support in mssql-python ([link](https://azure.microsoft.com/updates?id=583697))
- · `announcement` [Launched] Generally Available: Vector data type support in tedious for Node.js ([link](https://azure.microsoft.com/updates?id=583702))

Sources that failed this run (6): maven/software.amazon.awssdk:s3: The read operation timed out; maven/software.amazon.awssdk:dynamodb: The read operation timed out; maven/software.amazon.awssdk:sqs: The read operation timed out; maven/com.google.cloud:google-cloud-pubsub: The read operation timed out; maven/com.azure:azure-security-keyvault-secrets: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-loganalytics: The read operation timed out

Filed 0 backlog issue(s) labelled `upstream-drift`; 0 pending.
