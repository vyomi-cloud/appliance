# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-18T23:54:14+00:00

Tracking 4428 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**6 change(s), 0 actionable.**
- · `announcement` Amazon Aurora DSQL now supports PostgreSQL triggers ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/aurora-dsql-triggers/))
- · `announcement` Amazon Aurora DSQL now supports three-active multi-Region cluster peering ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/aurora-dsql-three-active-multi-region-cluster-peering/))
- · `announcement` Amazon RDS for Db2 now supports major version upgrades to Db2 12.1  ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/amazon-rds-db2-major-version-upgrade))
- · `announcement` Amazon VPC IPAM policies now support Network Load Balancers ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/vpc-ipam-policies-support-nlb/))
- · `release` pypi:boto3: 1.45.4 → 1.45.5
- · `release` pypi:botocore: 1.45.4 → 1.45.5

Sources that failed this run (5): maven/software.amazon.awssdk:s3: The read operation timed out; maven/com.google.cloud:google-cloud-pubsub: The read operation timed out; maven/com.azure:azure-storage-blob: The read operation timed out; maven/com.azure:azure-cosmos: The read operation timed out; maven/com.azure:azure-security-keyvault-secrets: The read operation timed out

Filed 0 backlog issue(s) labelled `upstream-drift`; 0 pending.
