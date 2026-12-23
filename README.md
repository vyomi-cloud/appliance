# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-23T03:50:42+00:00

Tracking 4428 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**2 change(s), 2 actionable.**
- 🔧 `spec-commit` Azure eventgrid: [java] add java sdk breaking changes into sdk-suppressions (#49085) ([link](https://github.com/Azure/azure-rest-api-specs/commit/0ae7cb2c6013edbd53081221ce24f1435da245a2))
- 🔧 `spec-commit` Azure network: [java] add java sdk breaking changes into sdk-suppressions (#49085) ([link](https://github.com/Azure/azure-rest-api-specs/commit/0ae7cb2c6013edbd53081221ce24f1435da245a2))

Sources that failed this run (5): maven/software.amazon.awssdk:sqs: The read operation timed out; maven/com.google.cloud:google-cloud-firestore: The read operation timed out; maven/com.azure:azure-cosmos: The read operation timed out; maven/com.azure:azure-security-keyvault-secrets: The read operation timed out; maven/com.azure:azure-data-appconfiguration: The read operation timed out

Filed 2 backlog issue(s) labelled `upstream-drift`; 0 pending.
