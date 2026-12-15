# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-15T02:51:54+00:00

Tracking 4422 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**3 change(s), 0 actionable.**
- · `announcement` Amazon Aurora DSQL now supports multi-Region clusters in three additional regions ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/aurora-dsql-expands-to-three-regions/))
- · `announcement` Amazon MSK Express brokers, including data delivery to streaming tables for Apache Iceberg, are now available in the AWS European Sovereign Cloud (Germany) region ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/amazon-msk-express-streaming-tables-for-apache-iceberg-additional-regions))
- · `announcement` Amazon S3 Express One Zone is now available in 6 additional AWS Regions ([link](https://aws.amazon.com/about-aws/whats-new/2026/12/s3-express-one-zone-6-additional-regions/))

Sources that failed this run (3): maven/software.amazon.awssdk:s3: The read operation timed out; maven/com.google.cloud:google-cloud-firestore: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-dns: The read operation timed out

Filed 0 backlog issue(s) labelled `upstream-drift`; 0 pending.
