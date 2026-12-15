# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-15T19:52:15+00:00

Tracking 4422 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**3 change(s), 0 actionable.**
- · `announcement` AWS Billing and Cost Management now delivers your cost and usage data sooner ([link](https://aws.amazon.com/about-aws/whats-new/2026/14/cost-data-delivery-preference/))
- · `announcement` [Launched] Generally Available: Measure Synchronization Lag for Azure SQL Database Geo Replicas in the Azure Portal ([link](https://azure.microsoft.com/updates?id=583252))
- · `release` cli:aws: 2.44.0 → 2.44.1

Sources that failed this run (3): maven/software.amazon.awssdk:sqs: The read operation timed out; maven/com.google.cloud:google-cloud-storage: The read operation timed out; maven/com.azure:azure-data-appconfiguration: The read operation timed out

Filed 0 backlog issue(s) labelled `upstream-drift`; 0 pending.
