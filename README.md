# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-11-30T23:36:52+00:00

Tracking 4333 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**1 change(s), 0 actionable.**
- · `release` cli:azure: azure-cli-2.93.0 → azure-cli-2.94.0

Sources that failed this run (9): maven/software.amazon.awssdk:s3: The read operation timed out; maven/software.amazon.awssdk:dynamodb: The read operation timed out; maven/com.google.cloud:google-cloud-storage: The read operation timed out; maven/com.google.cloud:google-cloud-firestore: The read operation timed out; maven/com.azure:azure-security-keyvault-secrets: The read operation timed out; maven/com.azure:azure-data-appconfiguration: HTTP Error 403: Forbidden; maven/com.azure.resourcemanager:azure-resourcemanager-cognitiveservices: HTTP Error 403: Forbidden; maven/com.azure.resourcemanager:azure-resourcemanager-dns: HTTP Error 403: Forbidden; maven/com.azure.resourcemanager:azure-resourcemanager-loganalytics: HTTP Error 403: Forbidden

Filed 0 backlog issue(s) labelled `upstream-drift`; 0 pending.
