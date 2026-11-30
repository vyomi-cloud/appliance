# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-11-30T22:36:32+00:00

Tracking 4333 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**2 change(s), 0 actionable.**
- · `spec-commit` Azure app: [Microsoft.App] Rename SRE Agent supported model fields to match service (#48322) ([link](https://github.com/Azure/azure-rest-api-specs/commit/0b176a3e8d99db61d1054d434a32bdda21d72dce))
- · `announcement` [Launched] Generally Available: Support for Up to Four Geo-Replicas with Hyperscale ([link](https://azure.microsoft.com/updates?id=582195))

Sources that failed this run (7): maven/software.amazon.awssdk:sqs: The read operation timed out; maven/com.google.cloud:google-cloud-pubsub: The read operation timed out; maven/com.azure:azure-security-keyvault-secrets: The read operation timed out; maven/com.azure:azure-data-appconfiguration: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-cognitiveservices: HTTP Error 403: Forbidden; maven/com.azure.resourcemanager:azure-resourcemanager-dns: HTTP Error 403: Forbidden; maven/com.azure.resourcemanager:azure-resourcemanager-loganalytics: HTTP Error 403: Forbidden

Filed 0 backlog issue(s) labelled `upstream-drift`; 0 pending.
