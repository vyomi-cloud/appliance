# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-16T00:52:19+00:00

Tracking 4422 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**2 change(s), 0 actionable.**
- · `announcement` AWS HealthOmics private workflows now support Requester Pays for Amazon S3 buckets ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/aws-healthomics-s3-requester-pays/))
- · `announcement` Amazon VPC Flow Logs adds support for AWS Transit Gateway NAT, routing policy, and firewall context ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/vpc-flow-logs-tgw-nat-routing-firewall/))

Sources that failed this run (3): maven/com.google.cloud:google-cloud-firestore: The read operation timed out; maven/com.azure:azure-security-keyvault-secrets: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-cognitiveservices: The read operation timed out

Filed 0 backlog issue(s) labelled `upstream-drift`; 0 pending.
