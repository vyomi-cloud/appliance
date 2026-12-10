# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-10T15:43:27+00:00

Tracking 4419 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**3 change(s), 3 actionable.**
- 🔧 `operation-removed` GCP iam/v1: operation iam.organizations.locations.workloadIdentityPools.get removed
- 🔧 `operation-removed` GCP iam/v1: operation iam.organizations.locations.workloadIdentityPools.list removed
- 🔧 `operation-removed` GCP iam/v1: operation iam.organizations.locations.workloadIdentityPools.patch removed

Sources that failed this run (21): maven/software.amazon.awssdk:sqs: The read operation timed out; maven/com.azure:azure-cosmos: The read operation timed out; maven/com.azure:azure-security-keyvault-secrets: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-appcontainers: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-appconfiguration: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-loganalytics: The read operation timed out; azure/storage: HTTP Error 503: Service Unavailable; azure/compute: HTTP Error 503: Service Unavailable; azure/apimanagement: HTTP Error 503: Service Unavailable; azure/keyvault: HTTP Error 503: Service Unavailable

Filed 0 backlog issue(s) labelled `upstream-drift`; 0 pending.
