# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-10T05:42:15+00:00

Tracking 4406 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**16 change(s), 0 actionable.**
- · `spec-commit` Azure cognitiveservices: Remove pinned JavaScript provisioning emitter configurations (#48888) ([link](https://github.com/Azure/azure-rest-api-specs/commit/b44c2d0eb0e588e5e663a2f445557c6186e3810c))
- · `spec-commit` Azure cosmos-db: Remove pinned JavaScript provisioning emitter configurations (#48888) ([link](https://github.com/Azure/azure-rest-api-specs/commit/b44c2d0eb0e588e5e663a2f445557c6186e3810c))
- · `spec-commit` Azure keyvault: Enable `@azure-tools/typespec-azure-resource-manager/lro-missing-polling-metadata` linter rule (#48638) ([link](https://github.com/Azure/azure-rest-api-specs/commit/33a6a4ce82b40952c925ab88524e5d48235ebb7d))
- · `spec-commit` Azure keyvault: Remove pinned JavaScript provisioning emitter configurations (#48888) ([link](https://github.com/Azure/azure-rest-api-specs/commit/b44c2d0eb0e588e5e663a2f445557c6186e3810c))
- · `spec-commit` Azure operationalinsights: Remove pinned JavaScript provisioning emitter configurations (#48888) ([link](https://github.com/Azure/azure-rest-api-specs/commit/b44c2d0eb0e588e5e663a2f445557c6186e3810c))
- · `spec-commit` Azure servicebus: Enable `@azure-tools/typespec-azure-resource-manager/lro-missing-polling-metadata` linter rule (#48638) ([link](https://github.com/Azure/azure-rest-api-specs/commit/33a6a4ce82b40952c925ab88524e5d48235ebb7d))
- · `spec-commit` Azure servicebus: Remove pinned JavaScript provisioning emitter configurations (#48888) ([link](https://github.com/Azure/azure-rest-api-specs/commit/b44c2d0eb0e588e5e663a2f445557c6186e3810c))
- · `spec-commit` Azure sql: Remove pinned JavaScript provisioning emitter configurations (#48888) ([link](https://github.com/Azure/azure-rest-api-specs/commit/b44c2d0eb0e588e5e663a2f445557c6186e3810c))
- · `spec-commit` Azure storage: Remove pinned JavaScript provisioning emitter configurations (#48888) ([link](https://github.com/Azure/azure-rest-api-specs/commit/b44c2d0eb0e588e5e663a2f445557c6186e3810c))
- · `spec-commit` Azure web: Enable `@azure-tools/typespec-azure-resource-manager/lro-missing-polling-metadata` linter rule (#48638) ([link](https://github.com/Azure/azure-rest-api-specs/commit/33a6a4ce82b40952c925ab88524e5d48235ebb7d))
- · `operation-removed` GCP iam/v1: operation iam.locations.workforcePools.installedApps.create removed
- · `operation-removed` GCP iam/v1: operation iam.locations.workforcePools.installedApps.delete removed
- · `operation-removed` GCP iam/v1: operation iam.locations.workforcePools.installedApps.get removed
- · `operation-removed` GCP iam/v1: operation iam.locations.workforcePools.installedApps.list removed
- · `operation-removed` GCP iam/v1: operation iam.locations.workforcePools.installedApps.patch removed
- · `operation-removed` GCP iam/v1: operation iam.locations.workforcePools.installedApps.undelete removed

Sources that failed this run (4): maven/software.amazon.awssdk:s3: The read operation timed out; maven/com.google.cloud:google-cloud-pubsub: The read operation timed out; maven/com.azure:azure-security-keyvault-secrets: The read operation timed out; maven/com.azure.resourcemanager:azure-resourcemanager-loganalytics: The read operation timed out

Filed 0 backlog issue(s) labelled `upstream-drift`; 0 pending.
