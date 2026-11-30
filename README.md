# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-11-30T00:36:03+00:00

Tracking 4333 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**3 change(s), 0 actionable.**
- · `announcement` Amazon CloudWatch now supports profiles (preview) ([link](https://aws.amazon.com/about-aws/whats-new/2026/11/amazon-cloudwatch-profiles-preview/))
- · `announcement` Amazon S3 Files now supports mounting from agents outside your VPC   ([link](https://aws.amazon.com/about-aws/whats-new/2026/11/amazon-s3-files-mount-agents-outside-vpc/))
- · `announcement` Announcing Amazon EC2 High Memory U8inh instances ([link](https://aws.amazon.com/about-aws/whats-new/2026/11/amazon-ec2-high-memory-u8inh-instances/))

Sources that failed this run (5): maven/com.google.cloud:google-cloud-pubsub: The read operation timed out; maven/com.azure:azure-security-keyvault-secrets: The read operation timed out; maven/com.azure:azure-data-appconfiguration: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-cognitiveservices: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-dns: The read operation timed out

Filed 0 backlog issue(s) labelled `upstream-drift`; 0 pending.
