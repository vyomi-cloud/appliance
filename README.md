# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-21T21:46:33+00:00

Tracking 4428 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**2 change(s), 0 actionable.**
- · `announcement` AWS Storage Gateway now supports LDAPS for Active Directory on S3 File Gateway ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/storage-gateway-ldaps-s3-file-gateway/))
- · `announcement` Amazon SQS now supports up to 100 message attributes ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/amazon-sqs-100-message-attributes/))

Sources that failed this run (5): maven/software.amazon.awssdk:sqs: The read operation timed out; maven/com.google.cloud:google-cloud-firestore: The read operation timed out; maven/com.azure:azure-cosmos: The read operation timed out; maven/com.azure:azure-security-keyvault-secrets: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-appcontainers: The read operation timed out

Filed 0 backlog issue(s) labelled `upstream-drift`; 0 pending.
